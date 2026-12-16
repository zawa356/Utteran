"""faster-whisper / CTranslate2 matrix benchmark for the #113 NVIDIA research.

Runs each configuration (compute type x beam x batch) in a fresh child process so that
load time, peak VRAM and out-of-memory failures are isolated. Records load seconds,
cold and warm transcription seconds, speed (audio seconds / transcription seconds), peak
device VRAM delta, CER against a reference text, and word-timestamp sanity checks.

The model must already be a complete local CTranslate2 directory (``model.bin``,
``tokenizer.json``, ``config.json``, ``preprocessor_config.json``); children run with
Hugging Face offline mode so nothing is downloaded. The CUDA ordinal is joined to the
physical GPU by UUID in both parent and child; otherwise GPU identity and VRAM are unknown.
Results are JSON lines; transcripts, paths and raw stderr are not written.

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
import os
import re
import subprocess
import sys
import time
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

# Same completeness rule as the product's managed (local_only) faster-whisper load.
REQUIRED_MODEL_FILES = ("model.bin", "tokenizer.json", "config.json", "preprocessor_config.json")
# faster-whisper falls back to Tokenizer.from_pretrained when tokenizer.json is absent;
# offline mode makes any such attempt fail instead of downloading.
OFFLINE_ENV = {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "HF_HUB_DISABLE_TELEMETRY": "1"}
_EXCEPTION = re.compile(r"^(?:[\w.]+\.)?([A-Za-z_]\w*(?:Error|Exception))\b")


def missing_model_files(model_dir: Path) -> list[str]:
    """Names (never paths) of required CTranslate2 files absent from ``model_dir``."""
    return [name for name in REQUIRED_MODEL_FILES if not (model_dir / name).is_file()]


def classify_failure(stderr: str) -> dict[str, str | None]:
    """Fixed, publishable failure classification; raw stderr (paths, text) is dropped."""
    lines = stderr.strip().splitlines()
    exception = next(
        (m.group(1) for line in reversed(lines) if (m := _EXCEPTION.match(line.strip()))), None
    )
    lowered = stderr.casefold()
    if "out of memory" in lowered:
        kind = "out_of_memory"
    elif "model_incomplete" in lowered:
        kind = "model_incomplete"
    else:
        kind = "failed"
    return {"error": kind, "exception": exception}


def _cer(reference: Path | None, hypothesis: str) -> float | None:
    if reference is None:
        return None
    from utteran.benchmark import character_error_rate

    return round(character_error_rate(reference.read_text("utf-8"), hypothesis), 4)


def run_one(config: dict[str, Any]) -> dict[str, Any]:
    """Child-process body: load, transcribe once cold and ``repeat`` times warm."""
    if missing_model_files(Path(config["model_dir"])):
        raise SystemExit("model_incomplete")
    import ctranslate2
    from faster_whisper import BatchedInferencePipeline, WhisperModel

    device, _, index = str(config["device"]).partition(":")
    cuda_uuid = None
    if device == "cuda":
        from utteran.capabilities.nvml import cuda_ordinal_uuid

        cuda_uuid = cuda_ordinal_uuid(int(index or 0))  # resolved in the runtime's process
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
        "cuda_uuid": cuda_uuid,  # compared and stripped by the parent
    }


def _child(config: dict[str, Any]) -> dict[str, Any]:
    process = subprocess.run(
        [sys.executable, "-m", "tools.research.nvidia_asr.bench_fw", "--child", json.dumps(config)],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, **OFFLINE_ENV},
    )
    lines = [line for line in process.stdout.splitlines() if line.startswith("{")]
    if process.returncode == 0 and lines:
        result: dict[str, Any] = json.loads(lines[-1])
        return result
    return dict(classify_failure(process.stderr))


def confirm_identity(parent: GpuIdentity, child_uuid: object) -> GpuIdentity:
    """Keep the parent's identity only if the child's runtime saw the same UUID."""
    if not parent.verified:
        return parent
    if not isinstance(child_uuid, str) or child_uuid.lower() != (parent.uuid or "").lower():
        return GpuIdentity(False, "child_uuid_mismatch")
    return parent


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
    missing = missing_model_files(args.model_dir)
    if missing:
        parser.error(f"model directory incomplete, missing: {', '.join(missing)}")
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
        gpu: dict[str, object] | None = None
        peak = None
        if gpu_index is None:
            result = _child(config)
        else:
            identity = resolve_cuda_ordinal(gpu_index)
            with VramSampler(identity) as sampler:
                result = _child(config)
            identity = confirm_identity(identity, result.get("cuda_uuid"))
            peak = sampler.peak_delta_mib if identity.verified else None
            gpu = identity.public()
        result.pop("cuda_uuid", None)
        hypothesis = result.pop("hypothesis", None)
        record = {
            "engine": "faster-whisper",
            "host": host_identity(),
            "model": args.model_dir.name,
            **{k: v for k, v in config.items() if k not in {"model_dir", "audio"}},
            "audio": args.audio.name,
            "gpu": gpu,
            "peak_vram_delta_mib": peak,
            "cer": _cer(reference, hypothesis) if isinstance(hypothesis, str) else None,
            **result,
        }
        append_jsonl(args.out, record)
        print(json.dumps(record, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
