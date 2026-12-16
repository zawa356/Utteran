"""OpenVINO GenAI WhisperPipeline probe for the R-Intel research (#14).

Research-only and standalone: run it with the interpreter of an *isolated* venv that has the
OpenVINO GenAI version under test (never the product profile venv), e.g.::

    uv venv /tmp/ovg-2026.5.1
    VIRTUAL_ENV=/tmp/ovg-2026.5.1 uv pip install openvino-genai==2026.5.1.0
    /tmp/ovg-2026.5.1/bin/python -I tools/research/intel_asr/genai_probe.py \
        --model <OpenVINO IR dir> --audio tests/fixtures/benchmark/japanese_reference.wav \
        --device CPU --language ja --out /tmp/genai.json

It mirrors the product call (``word_timestamps=True`` at construction, ``return_timestamps`` and
``word_timestamps`` at generate, ``STATIC_PIPELINE`` on NPU) and writes words/chunks, timings and
the enumerated device list to ``--out``. ``device_executed`` stays ``unknown``: the enumeration
does not prove the execution device. Any exception exits non-zero without writing a result.
The result JSON contains recognized text and words: keep it local, share only the content-free
summary from ``timestamp_metrics.py``. Nothing is printed except a content-free summary.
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


def read_wav_16k_mono(path: Path) -> list[float]:
    with wave.open(str(path), "rb") as handle:
        layout = (handle.getframerate(), handle.getnchannels(), handle.getsampwidth())
        if layout != (16000, 1, 2):
            raise SystemExit("audio must be 16 kHz mono 16-bit PCM WAV")
        frames = handle.readframes(handle.getnframes())
    count = len(frames) // 2
    values = memoryview(frames).cast("h")
    return [values[index] / 32768.0 for index in range(count)]


def peak_rss_mb() -> float | None:
    try:
        import resource
    except ImportError:  # Windows: use the OS tools listed in README instead
        return None
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(peak / (1024 * 1024 if sys.platform == "darwin" else 1024), 1)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--audio", type=Path, required=True)
    parser.add_argument("--device", default="CPU", help="CPU, GPU, GPU.1, NPU")
    parser.add_argument("--language", default="ja")
    parser.add_argument("--no-word-timestamps", action="store_true")
    parser.add_argument("--cache-dir", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)

    import openvino as ov
    import openvino_genai

    word_timestamps = not args.no_word_timestamps
    properties: dict[str, Any] = {"word_timestamps": word_timestamps}
    if args.cache_dir is not None:
        properties["CACHE_DIR"] = str(args.cache_dir)
    if args.device.upper().startswith("NPU"):
        properties["STATIC_PIPELINE"] = True
    samples = read_wav_16k_mono(args.audio)
    audio_seconds = len(samples) / 16000.0

    started = time.perf_counter()
    pipeline = openvino_genai.WhisperPipeline(str(args.model), args.device.upper(), **properties)
    load_s = time.perf_counter() - started
    generation: dict[str, Any] = {
        "return_timestamps": True,
        "word_timestamps": word_timestamps,
        "language": f"<|{args.language}|>",
        "task": "transcribe",
    }
    started = time.perf_counter()
    result = pipeline.generate(samples, **generation)
    infer_s = time.perf_counter() - started

    core = ov.Core()
    devices = {
        name: str(core.get_property(name, "FULL_DEVICE_NAME")) for name in core.available_devices
    }
    words = [
        {"start": float(item.start_ts), "end": float(item.end_ts), "text": str(item.word)}
        for item in (getattr(result, "words", None) or [])
    ]
    chunks = [
        {"start": float(item.start_ts), "end": float(item.end_ts), "text": str(item.text)}
        for item in (getattr(result, "chunks", None) or [])
    ]
    payload = {
        "engine": "openvino-genai",
        "valid": True,  # written only after generate() returned
        "problems": [],
        "engine_version": openvino_genai.__version__,
        "openvino_version": ov.__version__,
        "model": args.model.name,
        "label": args.device.upper(),
        "device_requested": args.device.upper(),
        # Enumeration only: OpenVINO lists available devices, which does not prove where the
        # pipeline ran. GenAI exposes no execution-device evidence, so it stays unknown.
        "devices_enumerated": devices,
        "device_executed": "unknown",
        "platform": platform.platform(),
        "language": args.language,
        "word_timestamps": word_timestamps,
        "audio_s": round(audio_seconds, 3),
        "load_s": round(load_s, 3),
        "infer_s": round(infer_s, 3),
        "rtf": round(infer_s / audio_seconds, 4),
        "peak_rss_mb": peak_rss_mb(),
        "text": "".join(result.texts) if getattr(result, "texts", None) else "",
        "chunks": chunks,
        "words": words,
    }
    args.out.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    print(
        json.dumps(
            {
                key: payload[key]
                for key in (
                    "engine_version",
                    "device_requested",
                    "device_executed",
                    "load_s",
                    "infer_s",
                    "rtf",
                    "peak_rss_mb",
                )
            }
            | {"words": len(words), "chunks": len(chunks)}
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
