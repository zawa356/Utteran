"""Run one OpenVINO GenAI WhisperPipeline transcription and write a normalized result.

Research-only (#14 R-Intel).  Run it from an isolated venv that has only
``openvino-genai`` installed, so the product lock stays untouched, for example::

    uv venv .venv-ov -p 3.12
    uv pip install --python .venv-ov "openvino-genai==2026.5.1.0"
    .venv-ov/bin/python -I tools/research/intel_asr/run_openvino_genai.py \
        --model-dir <OpenVINO whisper IR dir> --device CPU --language ja \
        --audio tests/fixtures/benchmark/japanese_reference.wav --out result.json

Only the standard library and openvino_genai are imported, so this script does not
need the Utteran package.  The device list and versions are recorded so that a CPU
result is never mistaken for a GPU/NPU one.
"""

from __future__ import annotations

import argparse
import json
import platform
import sys
import time
import wave
from pathlib import Path
from typing import Any

SCHEMA = "utteran-research-asr-result/1"


def read_wav(path: Path) -> tuple[list[float], float]:
    with wave.open(str(path), "rb") as reader:
        if (reader.getnchannels(), reader.getsampwidth(), reader.getframerate()) != (1, 2, 16000):
            raise SystemExit("audio must be 16 kHz mono PCM16 WAV")
        frames = reader.readframes(reader.getnframes())
        seconds = reader.getnframes() / reader.getframerate()
    return [sample / 32768.0 for sample in memoryview(frames).cast("h")], seconds


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("--audio", type=Path, required=True)
    parser.add_argument("--device", default="CPU", help="CPU, GPU, GPU.1, NPU ...")
    parser.add_argument("--language", default="ja", help="ISO code, or 'auto'")
    parser.add_argument("--no-word-timestamps", action="store_true")
    parser.add_argument("--cache-dir", type=Path, help="OpenVINO CACHE_DIR for compiled blobs")
    parser.add_argument("--repeat", type=int, default=1, help="extra warm runs (timing only)")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)

    import openvino
    import openvino_genai

    core = openvino.Core()
    devices = {
        name: str(core.get_property(name, "FULL_DEVICE_NAME")) for name in core.available_devices
    }
    word_timestamps = not args.no_word_timestamps
    properties: dict[str, Any] = {"word_timestamps": word_timestamps}
    if args.cache_dir is not None:
        properties["CACHE_DIR"] = str(args.cache_dir)
    samples, seconds = read_wav(args.audio)

    started = time.perf_counter()
    pipeline = openvino_genai.WhisperPipeline(str(args.model_dir), args.device, **properties)
    load_seconds = time.perf_counter() - started

    generation: dict[str, Any] = {"return_timestamps": True, "word_timestamps": word_timestamps}
    if args.language != "auto":
        generation["language"] = f"<|{args.language}|>"
    runs: list[float] = []
    result: Any = None
    for _ in range(1 + max(0, args.repeat)):
        started = time.perf_counter()
        result = pipeline.generate(samples, **generation)
        runs.append(time.perf_counter() - started)

    words = [
        {"start": float(w.start_ts), "end": float(w.end_ts), "text": str(w.word)}
        for w in (getattr(result, "words", None) or [])
    ]
    segments = [
        {"start": float(c.start_ts), "end": float(c.end_ts), "text": str(c.text)}
        for c in (getattr(result, "chunks", None) or [])
    ]
    texts = list(getattr(result, "texts", None) or [])
    output = {
        "schema": SCHEMA,
        "backend": "openvino-genai",
        "audio": args.audio.name,
        "audio_seconds": round(seconds, 3),
        "language": args.language,
        "detected_language": str(getattr(result, "language", "") or ""),
        "word_timestamps_requested": word_timestamps,
        "text": str(texts[0]) if texts else "".join(s["text"] for s in segments),
        "words": words,
        "segments": segments,
        "timing": {
            "load_seconds": round(load_seconds, 3),
            "first_transcribe_seconds": round(runs[0], 3),
            "warm_transcribe_seconds": [round(value, 3) for value in runs[1:]],
            "rtf_first": round(runs[0] / seconds, 4) if seconds else None,
        },
        "environment": {
            "openvino": openvino.__version__,
            "openvino_genai": openvino_genai.__version__,
            "requested_device": args.device,
            "available_devices": devices,
            "model_dir_name": args.model_dir.name,
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "processor": platform.processor() or platform.machine(),
        },
    }
    args.out.write_text(json.dumps(output, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"wrote {args.out} words={len(words)} load={load_seconds:.2f}s run={runs[0]:.2f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
