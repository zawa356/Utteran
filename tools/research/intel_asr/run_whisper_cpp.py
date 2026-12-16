"""Run one whisper.cpp ``whisper-cli`` transcription and write a normalized result.

Research-only (#14 R-Intel).  Works with any whisper-cli build (CPU, Vulkan, SYCL,
OpenVINO encoder), so one command compares upstream versions and Flash Attention /
DTW settings on the same audio::

    uv run python tools/research/intel_asr/run_whisper_cpp.py \
        --cli <build>/bin/whisper-cli --model <ggml-base.bin> --dtw base --flash-attn off \
        --audio tests/fixtures/benchmark/japanese_reference.wav --out result.json

Word conversion:

* ``--converter utteran`` (default when the Utteran package is importable) uses the
  product's ``utteran.asr.whisper_cpp_words.tokens_to_words`` per segment, without the
  product's later safety filtering, so raw timing quality stays visible.
* ``--converter raw`` makes one word per merged token from DTW times.  It understands
  both the v1.9.x JSON (``t_dtw`` = one DTW point) and the post-v1.9.6 master JSON
  (``t_dtw_start`` + ``t_dtw`` = start/end, whisper.cpp #4170/#4217).

The tool never enables a GPU on its own: GPU use follows the build and ``--extra``.
"""

from __future__ import annotations

import argparse
import json
import platform
import re
import statistics
import subprocess
import tempfile
import time
import wave
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

SCHEMA = "utteran-research-asr-result/1"
TICK_SECONDS = 0.01
_TIMING = re.compile(r"whisper_print_timings:\s+(\w+) time =\s+([\d.]+) ms")
_STDERR_FACTS = (
    re.compile(r"flash attn\s*=\s*\d"),
    re.compile(r"dtw_token_timestamps is not supported.*"),
    re.compile(r"flash_attn with dtw.*"),
    re.compile(r"system_info: .*"),
    re.compile(r"(?:ggml_vulkan|ggml_sycl|whisper_backend_init_gpu|using \w+ backend).*"),
    re.compile(r"(?:Found \d+ SYCL devices|Vulkan\d+.*|.*OpenVINO.*)"),
)


def build_command(args: argparse.Namespace, prefix: Path) -> list[str]:
    command = [
        str(args.cli), "-m", str(args.model), "-f", str(args.audio),
        "-l", args.language, "-bs", str(args.beam_size), "-ojf", "-of", str(prefix),
        "-t", str(args.threads),
    ]  # fmt: skip
    if args.dtw:
        command += ["--dtw", args.dtw]
    if args.flash_attn == "on":
        command.append("--flash-attn")
    elif args.flash_attn == "off":
        command.append("--no-flash-attn")
    command += args.extra
    return command


def is_special(text: str) -> bool:
    stripped = text.lstrip()
    return stripped.startswith("[_") or stripped.startswith("<|")


def raw_words(data: Mapping[str, Any]) -> list[dict[str, Any]]:
    """One word per merged, non-special token, timed by DTW when present."""
    pieces: list[tuple[str, float | None, float | None, float, float]] = []
    for segment in data.get("transcription", []):
        offsets = segment.get("offsets", {})
        seg_start = float(offsets.get("from", 0)) / 1000.0
        seg_end = float(offsets.get("to", 0)) / 1000.0
        for token in segment.get("tokens", []):
            text = str(token.get("text", ""))
            if not text or is_special(text):
                continue
            dtw_end = _tick(token.get("t_dtw"))
            dtw_start = _tick(token.get("t_dtw_start"))
            token_offsets = token.get("offsets", {})
            start = float(token_offsets.get("from", seg_start * 1000)) / 1000.0
            end = float(token_offsets.get("to", seg_end * 1000)) / 1000.0
            pieces.append((_decode(text), dtw_start, dtw_end, start, end))
    words: list[dict[str, Any]] = []
    has_dtw_start = any(piece[1] is not None for piece in pieces)
    for index, (text, dtw_start, dtw_point, start, end) in enumerate(pieces):
        if has_dtw_start and dtw_start is not None and dtw_point is not None:
            start, end = dtw_start, dtw_point
        elif dtw_point is not None:
            following = pieces[index + 1][2] if index + 1 < len(pieces) else None
            start = dtw_point
            end = following if following is not None and following > start else max(end, start)
        words.append({"start": round(start, 3), "end": round(end, 3), "text": text})
    return words


def utteran_words(data: Mapping[str, Any]) -> list[dict[str, Any]]:
    from utteran.asr.whisper_cpp_words import tokens_to_words

    words: list[dict[str, Any]] = []
    for segment in data.get("transcription", []):
        offsets = segment.get("offsets", {})
        start = float(offsets.get("from", 0)) / 1000.0
        end = float(offsets.get("to", 0)) / 1000.0
        if end <= start:
            continue
        for word in tokens_to_words(
            segment.get("tokens", []), segment_start=start, segment_end=end
        ):
            words.append({"start": word.start, "end": word.end, "text": word.text})
    return words


def json_schema_kind(data: Mapping[str, Any]) -> str:
    tokens = [t for s in data.get("transcription", []) for t in s.get("tokens", [])]
    if any("t_dtw_start" in token for token in tokens):
        return "dtw-start-end (master after #4170)"
    if any(int(token.get("t_dtw", -1)) >= 0 for token in tokens):
        return "dtw-point (v1.9.x)"
    return "no-dtw"


def _tick(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number * TICK_SECONDS if number >= 0 else None


def _decode(text: str) -> str:
    try:
        return text.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return text


def stderr_facts(stderr: str) -> dict[str, Any]:
    timings = {name: float(ms) / 1000.0 for name, ms in _TIMING.findall(stderr)}
    lines: list[str] = []
    for line in stderr.splitlines():
        if any(pattern.search(line) for pattern in _STDERR_FACTS) and line not in lines:
            lines.append(line.strip()[:240])
    return {"whisper_timings_seconds": timings, "diagnostic_lines": lines[:20]}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--cli", type=Path, required=True, help="whisper-cli executable")
    parser.add_argument("--model", type=Path, required=True, help="ggml model file")
    parser.add_argument("--audio", type=Path, required=True, help="16 kHz mono WAV")
    parser.add_argument("--language", default="ja")
    parser.add_argument("--beam-size", type=int, default=5)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--dtw", default="", help="DTW preset such as base, large.v3; empty=off")
    parser.add_argument("--flash-attn", choices=("on", "off", "default"), default="default")
    parser.add_argument("--converter", choices=("utteran", "raw"), default="utteran")
    parser.add_argument("--label", default="", help="free-form build label, e.g. v1.9.2-cpu")
    parser.add_argument("--repeat", type=int, default=1, help="runs; timings of each are kept")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("extra", nargs="*", help="extra whisper-cli args after --")
    args = parser.parse_args(argv)

    with wave.open(str(args.audio), "rb") as reader:
        seconds = reader.getnframes() / reader.getframerate()
    with tempfile.TemporaryDirectory() as scratch:
        prefix = Path(scratch) / "out"
        command = build_command(args, prefix)
        walls: list[float] = []
        encodes: list[float] = []
        for _ in range(max(1, args.repeat)):
            started = time.perf_counter()
            completed = subprocess.run(command, capture_output=True, text=True, check=False)
            walls.append(time.perf_counter() - started)
            if completed.returncode != 0:
                print(completed.stderr[-4000:])
                raise SystemExit(f"whisper-cli failed with exit code {completed.returncode}")
            encodes.append(
                stderr_facts(completed.stderr)["whisper_timings_seconds"].get("encode", 0)
            )
        wall = statistics.median(walls)
        data = json.loads(prefix.with_suffix(".json").read_text(encoding="utf-8"))
    words = utteran_words(data) if args.converter == "utteran" else raw_words(data)
    segments = [
        {
            "start": float(s.get("offsets", {}).get("from", 0)) / 1000.0,
            "end": float(s.get("offsets", {}).get("to", 0)) / 1000.0,
            "text": str(s.get("text", "")),
        }
        for s in data.get("transcription", [])
    ]
    facts = stderr_facts(completed.stderr)
    output = {
        "schema": SCHEMA,
        "backend": "whisper.cpp",
        "audio": args.audio.name,
        "audio_seconds": round(seconds, 3),
        "language": args.language,
        "detected_language": str(data.get("result", {}).get("language", "")),
        "word_timestamps_requested": bool(args.dtw),
        "text": "".join(s["text"] for s in segments),
        "words": words,
        "segments": segments,
        "timing": {
            "wall_seconds": round(wall, 3),  # median of --repeat runs
            "rtf_wall": round(wall / seconds, 4) if seconds else None,
            "wall_runs_seconds": [round(value, 3) for value in walls],
            "encode_runs_seconds": [round(value, 3) for value in encodes],
            **facts["whisper_timings_seconds"],
        },
        "environment": {
            "label": args.label,
            "model_name": args.model.name,
            "dtw": args.dtw or None,
            "flash_attn_flag": args.flash_attn,
            "converter": args.converter,
            "json_schema": json_schema_kind(data),
            "whisper_cpp_model_type": data.get("model", {}).get("type"),
            "diagnostic_lines": facts["diagnostic_lines"],
            "platform": platform.platform(),
            "extra_args": args.extra,
        },
    }
    args.out.write_text(json.dumps(output, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"wrote {args.out} words={len(words)} wall={wall:.2f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
