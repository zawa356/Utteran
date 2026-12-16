"""whisper.cpp CUDA benchmark wrapper for the #113 NVIDIA research.

Runs an already-built ``whisper-cli`` (CUDA build; see README for the pinned build) on a
local GGML model and records the CUDA device identity printed by ggml, whisper.cpp's own
timings, wall time, peak device VRAM delta, CER and word-timestamp sanity. Runs the same
command ``1 + repeat`` times; the first run includes any PTX JIT compilation.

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
    VramSampler,
    append_jsonl,
    host_identity,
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cli", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--audio", type=Path, required=True)
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--gpu-index", type=int, default=0)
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
        with tempfile.TemporaryDirectory() as scratch:
            prefix = Path(scratch) / "out"
            command = [
                str(args.cli), "-m", str(args.model), "-f", str(args.audio), "-l", "ja",
                "-t", str(args.threads), "-bs", str(beam), "-bo", str(max(beam, 1)),
                "-fa" if fa == "on" else "-nfa", "-ojf", "-of", str(prefix),
                "-dev", str(args.gpu_index),
            ]  # fmt: skip
            runs: list[dict[str, Any]] = []
            with VramSampler(args.gpu_index) as sampler:
                for _ in range(1 + args.repeat):
                    t0 = time.perf_counter()
                    done = subprocess.run(command, capture_output=True, text=True, check=False)
                    wall = time.perf_counter() - t0
                    runs.append({"wall_s": round(wall, 3), "rc": done.returncode,
                                 **parse_whispercpp_log(done.stderr)})  # fmt: skip
            output = prefix.with_suffix(".json")
            text = ""
            words: list[tuple[float, float]] = []
            if output.is_file():
                text, words = _words_from_json(json.loads(output.read_text("utf-8")))
        cer = None
        if reference_text is not None and text:
            from utteran.benchmark import character_error_rate

            cer = round(character_error_rate(reference_text, text), 4)

        # Inference time excludes model load (whisper.cpp reloads per process).
        def infer_s(run: dict[str, Any]) -> float:
            if "total_ms" in run and "load_ms" in run:
                return float(run["total_ms"] - run["load_ms"]) / 1000
            return float(run["wall_s"])

        warm = sorted(infer_s(r) for r in runs[1:]) or [infer_s(runs[0])]
        warm_s = round(warm[len(warm) // 2], 3)
        record = {
            "engine": "whisper.cpp",
            "host": host_identity(),
            "model": args.model.name,
            "audio": args.audio.name,
            "beam": beam,
            "flash_attn": fa,
            "first_run": runs[0],
            "warm_median_infer_s": warm_s,
            "audio_s": round(audio_s, 3),
            "speed_x": round(audio_s / warm_s, 2) if warm_s else None,
            "peak_vram_delta_mib": sampler.peak_delta_mib,
            "cer": cer,
            "timestamps": timestamp_checks(words, audio_s) if words else None,
            "status": "OBSERVED" if all(r["rc"] == 0 for r in runs) else "FAILED",
        }
        append_jsonl(args.out, record)
        print(json.dumps(record, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
