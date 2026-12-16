"""faster-whisper / CTranslate2 matrix benchmark for the #113 NVIDIA research.

Runs each configuration (compute type x beam x batch) in a fresh child process so that
load time, peak VRAM and out-of-memory failures are isolated. Records load seconds,
cold and warm transcription seconds, speed (audio seconds / transcription seconds), peak
device VRAM delta, CER against a reference text, and word-timestamp sanity checks.

The model must already be a local CTranslate2 directory (no download is attempted).
Results are JSON lines; transcripts are not written (only CER and counts).

Usage (CUDA profile venv)::

    python -m tools.research.nvidia_asr.bench_fw --model-dir MODEL_DIR \
        --audio tests/fixtures/benchmark/japanese_reference.wav \
        --device cuda:0 --compute-types float16,int8_float16,int8 \
        --beams 1,5 --batches 0,8 --word-timestamps --out fw.jsonl

``--batches 0`` is the current Utteran route (sequential ``WhisperModel.transcribe``);
``N>0`` uses ``BatchedInferencePipeline`` (VAD-chunked, not used by Utteran today).
CPU runs (``--device cpu``) are allowed for a common-fixture comparison but never stand in
for GPU numbers.
"""

from __future__ import annotations

import argparse
import itertools
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from tools.research.nvidia_asr.common import (
    VramSampler,
    append_jsonl,
    host_identity,
    timestamp_checks,
)


def _cer(reference: Path | None, hypothesis: str) -> float | None:
    if reference is None:
        return None
    from utteran.benchmark import character_error_rate

    return round(character_error_rate(reference.read_text("utf-8"), hypothesis), 4)


def run_one(config: dict[str, Any]) -> dict[str, Any]:
    """Child-process body: load, transcribe once cold and ``repeat`` times warm."""
    import ctranslate2
    from faster_whisper import BatchedInferencePipeline, WhisperModel

    device, _, index = str(config["device"]).partition(":")
    started = time.perf_counter()
    model = WhisperModel(
        config["model_dir"],
        device=device,
        device_index=int(index or 0),
        compute_type=config["compute_type"],
        local_files_only=True,
    )
    load_s = time.perf_counter() - started
    runner: Any = model if config["batch"] == 0 else BatchedInferencePipeline(model=model)
    kwargs: dict[str, Any] = {
        "language": "ja",
        "beam_size": config["beam"],
        "vad_filter": config["vad"] or config["batch"] > 0,
        "word_timestamps": config["word_timestamps"],
        "condition_on_previous_text": False,
    }
    if config["batch"] > 0:
        kwargs["batch_size"] = config["batch"]
    timings: list[float] = []
    text = ""
    words: list[tuple[float, float]] = []
    duration = 0.0
    for _ in range(1 + config["repeat"]):
        t0 = time.perf_counter()
        segments, info = runner.transcribe(config["audio"], **kwargs)
        collected = list(segments)  # generator: decoding happens here
        timings.append(time.perf_counter() - t0)
        duration = float(info.duration)
        text = "".join(segment.text for segment in collected)
        words = [(w.start, w.end) for s in collected for w in (s.words or [])]
    warm = timings[1:] or timings
    warm_s = sorted(warm)[len(warm) // 2]
    return {
        "ctranslate2": ctranslate2.__version__,
        "resolved_compute_type": model.model.compute_type,
        "load_s": round(load_s, 3),
        "cold_s": round(timings[0], 3),
        "warm_median_s": round(warm_s, 3),
        "audio_s": round(duration, 3),
        "speed_x": round(duration / warm_s, 2) if warm_s else None,
        "chars": len(text),
        "timestamps": timestamp_checks(words, duration) if config["word_timestamps"] else None,
        "hypothesis": text,  # stripped by the parent before writing
    }


def _child(config: dict[str, Any]) -> dict[str, Any]:
    process = subprocess.run(
        [sys.executable, "-m", "tools.research.nvidia_asr.bench_fw", "--child", json.dumps(config)],
        capture_output=True,
        text=True,
        check=False,
    )
    lines = [line for line in process.stdout.splitlines() if line.startswith("{")]
    if process.returncode == 0 and lines:
        result: dict[str, Any] = json.loads(lines[-1])
        return result
    tail = process.stderr.strip().splitlines()[-3:]
    oom = any("out of memory" in line.casefold() for line in tail)
    return {"error": "out_of_memory" if oom else "failed", "stderr_tail": tail}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--child", help=argparse.SUPPRESS)
    parser.add_argument("--model-dir", type=Path)
    parser.add_argument("--audio", type=Path)
    parser.add_argument("--reference", type=Path, help="defaults to AUDIO with .txt suffix")
    parser.add_argument("--device", default="cuda:0")
    parser.add_argument("--compute-types", default="float16,int8_float16,int8")
    parser.add_argument("--beams", default="1,5")
    parser.add_argument("--batches", default="0")
    parser.add_argument("--vad", action="store_true")
    parser.add_argument("--word-timestamps", action="store_true")
    parser.add_argument("--repeat", type=int, default=2)
    parser.add_argument("--out", type=Path, default=Path("fw_bench.jsonl"))
    args = parser.parse_args(argv)

    if args.child:
        print(json.dumps(run_one(json.loads(args.child)), ensure_ascii=False))
        return 0
    if args.model_dir is None or args.audio is None:
        parser.error("--model-dir and --audio are required")
    reference = args.reference or args.audio.with_suffix(".txt")
    reference = reference if reference.is_file() else None
    gpu_index = int(args.device.partition(":")[2] or 0) if args.device.startswith("cuda") else None
    matrix = itertools.product(
        args.compute_types.split(","),
        [int(v) for v in args.beams.split(",")],
        [int(v) for v in args.batches.split(",")],
    )
    for compute_type, beam, batch in matrix:
        config = {
            "model_dir": str(args.model_dir),
            "audio": str(args.audio),
            "device": args.device,
            "compute_type": compute_type,
            "beam": beam,
            "batch": batch,
            "vad": args.vad,
            "word_timestamps": args.word_timestamps,
            "repeat": args.repeat,
        }
        if gpu_index is None:
            result = _child(config)
            peak = None
        else:
            with VramSampler(gpu_index) as sampler:
                result = _child(config)
            peak = sampler.peak_delta_mib
        hypothesis = result.pop("hypothesis", None)
        record = {
            "engine": "faster-whisper",
            "host": host_identity(),
            "model": args.model_dir.name,
            **{k: v for k, v in config.items() if k not in {"model_dir", "audio"}},
            "audio": args.audio.name,
            "peak_vram_delta_mib": peak,
            "cer": _cer(reference, hypothesis) if isinstance(hypothesis, str) else None,
            **result,
        }
        append_jsonl(args.out, record)
        print(json.dumps(record, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
