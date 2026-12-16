"""whisper.cpp CLI probe for the R-Intel research (#14).

Research-only. Runs one ``whisper-cli`` build (any backend: CPU, Vulkan, SYCL, OpenVINO
encoder) in the flag modes Utteran cares about and writes one result JSON per mode::

    uv run python tools/research/intel_asr/whisper_cpp_probe.py \
        --cli <build>/bin/whisper-cli --model ggml-base.bin --dtw base \
        --audio tests/fixtures/benchmark/japanese_reference.wav \
        --label cpu-v1.9.2 --out-dir /tmp/res

Modes:
  ``fa``      flash attention on, no DTW  (Utteran when word timestamps are off)
  ``nofa``    ``--no-flash-attn``, no DTW (cost of FA alone)
  ``dtw``     ``--dtw <preset> --no-flash-attn`` (Utteran's current word-timestamp command)
  ``dtw_fa``  ``--dtw <preset>`` with FA left on (upstream disables DTW; verifies the warning)

Words are produced twice: with Utteran's product converter (``tokens_to_words``, which prefers the
token ``offsets``) and from DTW times only (offsets removed), so the value DTW actually adds is
visible. Only a content-free summary is printed.

Each run writes to its own temporary output prefix. A mode is ``valid`` only when every run exits
with exactly 0 and writes fresh, well-formed JSON; otherwise its comparison values are null and
the script exits non-zero. ``--label`` is free text and is never evidence of the device: use
``execution_evidence`` (what the run reported), which is ``unknown`` when it proves nothing.
The result JSON contains recognized text and words: keep it local, share only the content-free
summary from ``timestamp_metrics.py``.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import wave
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from utteran.asr.whisper_cpp import parse_openvino_ir_status
from utteran.asr.whisper_cpp_words import has_dtw_timestamps, tokens_to_words

MODES: dict[str, tuple[bool, bool]] = {
    # name: (flash_attention, dtw)
    "fa": (True, False),
    "nofa": (False, False),
    "dtw": (False, True),
    "dtw_fa": (True, True),
}
_TIMING = re.compile(r"whisper_print_timings:\s+(\w+(?: \w+)?) time =\s+([0-9.]+) ms")


def build_command(
    cli: Path,
    model: Path,
    audio: Path,
    output_base: Path,
    *,
    mode: str,
    dtw_preset: str | None,
    language: str,
    threads: int,
    extra: Sequence[str] = (),
) -> list[str]:
    flash_attention, dtw = MODES[mode]
    command = [
        str(cli),
        "-m",
        str(model),
        "-f",
        str(audio),
        "-l",
        language,
        "-t",
        str(threads),
        "-ojf",
        "-of",
        str(output_base),
    ]
    if dtw:
        if not dtw_preset:
            raise ValueError("DTW mode needs --dtw")
        command.extend(["--dtw", dtw_preset])
    if not flash_attention:
        command.append("--no-flash-attn")
    command.extend(extra)
    return command


def parse_timings(stderr: str) -> dict[str, float]:
    return {
        match.group(1).replace(" ", "_") + "_ms": float(match.group(2))
        for match in _TIMING.finditer(stderr)
    }


def words_from_full_json(data: Mapping[str, Any], *, dtw_only: bool) -> list[dict[str, Any]]:
    words: list[dict[str, Any]] = []
    for segment in data.get("transcription", []):
        offsets = segment.get("offsets", {})
        start = float(offsets.get("from", 0)) / 1000.0
        end = float(offsets.get("to", 0)) / 1000.0
        tokens = list(segment.get("tokens", []))
        if dtw_only:
            tokens = [
                {key: value for key, value in token.items() if key != "offsets"} for token in tokens
            ]
        for word in tokens_to_words(tokens, segment_start=start, segment_end=end):
            words.append({"start": word.start, "end": word.end, "text": word.text})
    return words


@dataclass(frozen=True)
class RunOutcome:
    """One whisper-cli run with its own output prefix (never shared between runs)."""

    exit_code: int
    stderr: str
    wall_s: float
    peak_rss_mb: float | None
    data: dict[str, Any] | None
    problem: str | None = None


def _run(command: list[str], output_base: Path) -> RunOutcome:
    started = time.perf_counter()
    process = subprocess.Popen(
        command,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    peak: float | None = None
    if hasattr(os, "wait4"):
        assert process.stderr is not None
        stderr = process.stderr.read()
        _pid, status, usage = os.wait4(process.pid, 0)
        process.returncode = os.waitstatus_to_exitcode(status)
        peak = round(usage.ru_maxrss / (1024 * 1024 if sys.platform == "darwin" else 1024), 1)
    else:
        _stdout, stderr = process.communicate()
    wall = time.perf_counter() - started
    data, problem = read_output_json(output_base.with_suffix(".json"))
    return RunOutcome(process.returncode, stderr, wall, peak, data, problem)


def read_output_json(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    """Read one run's full JSON; a missing or malformed file is a problem, not empty data."""
    if not path.is_file():
        return None, "missing_json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None, "invalid_json"
    if not isinstance(data, dict) or not isinstance(data.get("transcription"), list):
        return None, "invalid_json"
    return data, None


def evaluate_runs(outcomes: Sequence[RunOutcome]) -> list[str]:
    """Return problems; comparison values are valid only when this list is empty.

    Every run must exit with exactly 0 (POSIX signal deaths are negative, so ``max`` of the
    codes would hide them) and must have written its own fresh, well-formed JSON.
    """
    problems: list[str] = []
    if not outcomes:
        return ["no_runs"]
    for index, outcome in enumerate(outcomes, start=1):
        if outcome.exit_code != 0:
            problems.append(f"run{index}:exit_code={outcome.exit_code}")
        if outcome.problem is not None:
            problems.append(f"run{index}:{outcome.problem}")
    return problems


_VK_DEVICE = re.compile(r"ggml_vulkan: 0 = (.+?) \(")
_BACKEND = re.compile(r"whisper_backend_init_gpu: using (\S+) backend")


def execution_evidence(stderr: str) -> dict[str, Any]:
    """What the run itself reported about where it executed; ``unknown`` when unproven."""
    backend = _BACKEND.search(stderr)
    vulkan = _VK_DEVICE.search(stderr)
    openvino = parse_openvino_ir_status(stderr)
    return {
        "gpu_backend": backend.group(1) if backend else "unknown",
        "vulkan_device0": vulkan.group(1) if vulkan else None,
        # Utteran's own parser: True/False only when the log proves it.
        "openvino_encoder_loaded": "unknown" if openvino is None else openvino,
    }


def _audio_seconds(path: Path) -> float:
    with wave.open(str(path), "rb") as handle:
        return handle.getnframes() / float(handle.getframerate())


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--cli", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--audio", type=Path, required=True)
    parser.add_argument("--dtw", help="DTW alignment-head preset, e.g. tiny, base, large.v3.turbo")
    parser.add_argument("--language", default="ja")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--modes", default=",".join(MODES))
    parser.add_argument("--repeat", type=int, default=3, help="runs per mode; median wall time")
    parser.add_argument(
        "--label", required=True, help="free text you choose, e.g. cpu-v1.9.2 (not evidence)"
    )
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument(
        "extra", nargs="*", help="extra whisper-cli args after --, e.g. -- --device 0"
    )
    args = parser.parse_args(argv)
    audio_seconds = _audio_seconds(args.audio)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    failed = False
    for mode in [item for item in args.modes.split(",") if item]:
        outcomes: list[RunOutcome] = []
        for _ in range(max(1, args.repeat)):
            with tempfile.TemporaryDirectory() as scratch:
                base = Path(scratch) / "out"
                command = build_command(
                    args.cli,
                    args.model,
                    args.audio,
                    base,
                    mode=mode,
                    dtw_preset=args.dtw,
                    language=args.language,
                    threads=args.threads,
                    extra=args.extra,
                )
                outcomes.append(_run(command, base))
        problems = evaluate_runs(outcomes)
        valid = not problems
        failed = failed or not valid
        last = outcomes[-1]
        data: dict[str, Any] = (last.data or {}) if valid else {}
        stderr = last.stderr
        tokens = [
            token
            for segment in data.get("transcription", [])
            for token in segment.get("tokens", [])
        ]
        walls = sorted(outcome.wall_s for outcome in outcomes)
        wall = walls[len(walls) // 2]
        peaks = [outcome.peak_rss_mb for outcome in outcomes if outcome.peak_rss_mb is not None]
        timings = parse_timings(stderr) if valid else {}
        payload = {
            "engine": "whisper.cpp",
            "label": args.label,
            "engine_version": args.label,
            "variant": mode,
            "model": args.model.name,
            "language": args.language,
            "valid": valid,
            "problems": problems,
            "exit_codes": [outcome.exit_code for outcome in outcomes],
            "execution_evidence": execution_evidence(stderr),
            "flash_attn_reported": _flag(stderr, r"flash attn\s*=\s*(\d)"),
            "dtw_disabled_warning": "dtw_token_timestamps is not supported with flash_attn"
            in stderr,
            "dtw_present": has_dtw_timestamps(tokens),
            "audio_s": round(audio_seconds, 3),
            "wall_s": round(wall, 3) if valid else None,
            "wall_runs_s": [round(value, 3) for value in walls],
            "load_s": round(timings["load_ms"] / 1000.0, 3) if "load_ms" in timings else None,
            "infer_s": round(timings["total_ms"] / 1000.0, 3) if "total_ms" in timings else None,
            "rtf": round(wall / audio_seconds, 4) if valid else None,
            "peak_rss_mb": max(peaks) if peaks and valid else None,
            "timings_ms": timings,
            "text": "".join(
                str(segment.get("text", "")) for segment in data.get("transcription", [])
            ),
            "words": words_from_full_json(data, dtw_only=False),
            "words_dtw_only": words_from_full_json(data, dtw_only=True)
            if has_dtw_timestamps(tokens)
            else [],
        }
        out = args.out_dir / f"whispercpp-{args.label}-{args.model.stem}-{mode}.json"
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        keys = (
            "label",
            "variant",
            "valid",
            "problems",
            "execution_evidence",
            "flash_attn_reported",
            "dtw_disabled_warning",
            "dtw_present",
            "wall_s",
            "load_s",
            "rtf",
            "peak_rss_mb",
        )
        print(json.dumps({key: payload[key] for key in keys} | {"words": len(payload["words"])}))
    if failed:
        print("one or more modes failed; their comparison values are null", file=sys.stderr)
        return 1
    return 0


def _flag(stderr: str, pattern: str) -> int | None:
    match = re.search(pattern, stderr)
    return int(match.group(1)) if match else None


if __name__ == "__main__":
    raise SystemExit(main())
