"""whisper.cpp CUDA benchmark wrapper for the #113 NVIDIA research.

Runs an already-built ``whisper-cli`` (CUDA build; see README for the pinned build) on a
local GGML model and records the CUDA device identity printed by ggml, whisper.cpp's own
timings, wall time, peak device VRAM delta, CER and word-timestamp sanity. Runs the same
command ``1 + repeat`` times; the first run includes any PTX JIT compilation. Each run has
its own output directory; only runs with exit 0, fresh output and the ggml ``CUDA<n>``
backend count, and GPU identity/VRAM are reported only when ggml's device line matches the
UUID-joined physical GPU (Vulkan ordinals are never mapped to CUDA indices).

Usage::

    python -m tools.research.nvidia_asr.bench_whispercpp --cli PATH/whisper-cli \
        --model PATH/ggml-large-v3-turbo.bin \
        --audio tests/fixtures/benchmark/japanese_reference.wav \
        --beams 1,5 --flash-attn on,off --out cpp.jsonl
"""

from __future__ import annotations

import argparse
import itertools
import json
import re
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path
from typing import Any

from tools.research.nvidia_asr.common import (
    GpuIdentity,
    VramSampler,
    append_jsonl,
    host_identity,
    resolve_cuda_ordinal,
    timestamp_checks,
)

_DEVICE = re.compile(
    r"Device (\d+): (.+?), compute capability (\d+\.\d+)",
)
_BACKEND = re.compile(r"using (CUDA\d+|Vulkan\d+) backend")
_TIMING = re.compile(r"whisper_print_timings:\s+(\w+) time =\s+([0-9.]+) ms")


def parse_whispercpp_log(text: str) -> dict[str, Any]:
    """Extract CUDA devices, the selected GPU backend and ``*_ms`` timings from stderr."""
    devices = [
        {"index": int(index), "name": name.strip(), "compute_capability": cc}
        for index, name, cc in _DEVICE.findall(text)
    ]
    backend = _BACKEND.search(text)
    parsed: dict[str, Any] = {
        "cuda_devices": devices,
        "gpu_backend": backend.group(1) if backend else None,
    }
    for name, value in _TIMING.findall(text):
        parsed[f"{name}_ms"] = float(value)
    return parsed


def _words_from_json(document: dict[str, Any]) -> tuple[str, list[tuple[float, float]]]:
    text = ""
    words: list[tuple[float, float]] = []
    for segment in document.get("transcription", []):
        text += str(segment.get("text", ""))
        for token in segment.get("tokens", []):
            offsets = token.get("offsets") or {}
            if str(token.get("text", "")).startswith("[_"):
                continue  # special tokens
            if "from" in offsets and "to" in offsets:
                words.append((offsets["from"] / 1000, offsets["to"] / 1000))
    return text, words


def assess_run(
    returncode: int, has_output: bool, parsed: dict[str, Any], gpu_index: int, identity: GpuIdentity
) -> dict[str, Any]:
    """Decide whether one whisper-cli run counts as a CUDA measurement on a proven GPU.

    A run is ``ok`` only with exit 0, its own fresh JSON output and ggml reporting the
    requested ``CUDA<n>`` backend (a Vulkan/CPU run is never counted as CUDA). The device is
    ``verified`` only if ggml's ``Device <n>`` line matches the UUID-joined GPU's name and
    compute capability; otherwise physical identity and VRAM stay unknown.
    """
    if returncode != 0:
        return {"ok": False, "reason": "exit_nonzero", "device_verified": False}
    if not has_output:
        return {"ok": False, "reason": "no_output", "device_verified": False}
    if parsed.get("gpu_backend") != f"CUDA{gpu_index}":
        return {"ok": False, "reason": "gpu_backend_unconfirmed", "device_verified": False}
    reported = [d for d in parsed.get("cuda_devices", []) if d["index"] == gpu_index]
    expected_cc = None if identity.compute_cap is None else "{}.{}".format(*identity.compute_cap)
    verified = (
        identity.verified
        and len(reported) == 1
        and identity.name is not None
        and reported[0]["name"].casefold() == identity.name.casefold()
        and reported[0]["compute_capability"] == expected_cc
    )
    return {"ok": True, "reason": "ok", "device_verified": verified}


def _infer_s(run: dict[str, Any]) -> float:
    """Inference time excluding model load (whisper.cpp reloads per process)."""
    if "total_ms" in run and "load_ms" in run:
        return float(run["total_ms"] - run["load_ms"]) / 1000
    return float(run["wall_s"])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cli", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--audio", type=Path, required=True)
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--gpu-index", type=int, default=0, help="CUDA ordinal (ggml CUDA<n>)")
    parser.add_argument("--beams", default="1,5")
    parser.add_argument("--flash-attn", default="on", help="comma list of on/off")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--repeat", type=int, default=2)
    parser.add_argument("--out", type=Path, default=Path("cpp_bench.jsonl"))
    args = parser.parse_args(argv)

    reference = args.reference or args.audio.with_suffix(".txt")
    reference_text = reference.read_text("utf-8") if reference.is_file() else None
    with wave.open(str(args.audio)) as handle:
        audio_s = handle.getnframes() / handle.getframerate()
    for beam, fa in itertools.product(
        [int(v) for v in args.beams.split(",")], args.flash_attn.split(",")
    ):
        identity = resolve_cuda_ordinal(args.gpu_index)
        runs: list[dict[str, Any]] = []
        texts: list[tuple[str, list[tuple[float, float]]]] = []
        with VramSampler(identity) as sampler:
            for _ in range(1 + args.repeat):
                # A fresh directory per run: a stale JSON from an earlier run is never read.
                with tempfile.TemporaryDirectory() as scratch:
                    prefix = Path(scratch) / "out"
                    command = [
                        str(args.cli), "-m", str(args.model), "-f", str(args.audio), "-l", "ja",
                        "-t", str(args.threads), "-bs", str(beam), "-bo", str(max(beam, 1)),
                        "-fa" if fa == "on" else "-nfa", "-ojf", "-of", str(prefix),
                        "-dev", str(args.gpu_index),
                    ]  # fmt: skip
                    t0 = time.perf_counter()
                    done = subprocess.run(command, capture_output=True, text=True, check=False)
                    wall = time.perf_counter() - t0
                    output = prefix.with_suffix(".json")
                    parsed = parse_whispercpp_log(done.stderr)
                    verdict = assess_run(
                        done.returncode, output.is_file(), parsed, args.gpu_index, identity
                    )
                    run = {"wall_s": round(wall, 3), **parsed, **verdict}
                    runs.append(run)
                    if verdict["ok"]:
                        texts.append(_words_from_json(json.loads(output.read_text("utf-8"))))
        ok_runs = [run for run in runs if run["ok"]]
        device_verified = bool(ok_runs) and all(run["device_verified"] for run in ok_runs)
        text, words = texts[-1] if texts else ("", [])
        cer = None
        if reference_text is not None and texts:
            from utteran.benchmark import character_error_rate

            cer = round(character_error_rate(reference_text, text), 4)
        warm_pool = [run for run in runs[1:] if run["ok"]]
        warm = sorted(_infer_s(r) for r in warm_pool)
        warm_s = round(warm[len(warm) // 2], 3) if warm else None
        record = {
            "engine": "whisper.cpp",
            "host": host_identity(),
            "model": args.model.name,
            "audio": args.audio.name,
            "beam": beam,
            "flash_attn": fa,
            "gpu": identity.public()
            if device_verified
            else GpuIdentity(
                False, identity.reason if not identity.verified else "ggml_device_mismatch"
            ).public(),
            "first_run": runs[0],
            "runs_ok": len(ok_runs),
            "runs_failed": [run["reason"] for run in runs if not run["ok"]],
            "warm_median_infer_s": warm_s,
            "audio_s": round(audio_s, 3),
            "speed_x": round(audio_s / warm_s, 2) if warm_s else None,
            "peak_vram_delta_mib": sampler.peak_delta_mib if device_verified else None,
            "cer": cer,
            "timestamps": timestamp_checks(words, audio_s) if words else None,
            "status": "OBSERVED" if len(ok_runs) == len(runs) else "FAILED",
        }
        append_jsonl(args.out, record)
        print(json.dumps(record, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
