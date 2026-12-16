"""R-AMD research harness: run upstream whisper-cli on one fixture and summarize the run.

Research-only (Issue #114). Not imported by the product. It runs an already built
``whisper-cli`` binary (CPU, Vulkan or HIP build) on a WAV, then reports wall time,
real-time factor, peak child RSS, CER against a reference text (Utteran's own
``character_error_rate``), timestamp sanity and the ggml device lines printed on stderr.

The device lines matter: a "Vulkan" build that ran on a software Vulkan driver
(llvmpipe/lavapipe) or silently on the CPU must never be reported as a GPU result, so
``device_kind`` is derived from what ggml printed, not from the build name.

Usage (paths are examples)::

    python -I tools/research/amd_asr/whisper_cli_compare.py \
        --cli build-vk/bin/whisper-cli --model ggml-base.bin \
        --wav tests/fixtures/benchmark/japanese_reference.wav \
        --reference tests/fixtures/benchmark/japanese_reference.txt --label vk-base
"""

from __future__ import annotations

import argparse
import itertools
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import wave
from dataclasses import asdict, dataclass, field
from pathlib import Path

# Device lines printed by ggml v1.9.x backends on stderr (bounded, fixed vocabulary).
_VK_DEVICE = re.compile(
    r"^ggml_vulkan: \d+ = (?P<name>.+) \((?P<driver>[^()]*)\) \| ", re.MULTILINE
)
_HIP_DEVICE = re.compile(r"^\s*Device \d+: (?P<name>.+?), (?P<arch>gfx\w+)", re.MULTILINE)
_SOFTWARE_VK = ("llvmpipe", "lavapipe", "swiftshader")


@dataclass
class RunSummary:
    label: str
    returncode: int
    wall_seconds: float
    audio_seconds: float
    rtf: float
    peak_rss_mib: float | None  # POSIX only (ru_maxrss of children); None on Windows
    # vulkan-gpu | vulkan-software | vulkan-no-device | hip-gpu | no-gpu-marker
    device_kind: str
    devices: list[str] = field(default_factory=list)
    segments: int = 0
    timestamps_monotonic: bool | None = None
    text: str = ""
    cer: float | None = None


def classify_devices(stderr: str) -> tuple[str, list[str]]:
    """Return (device_kind, device lines) from ggml's own stderr, never from the build name."""
    vk = [f"{m['name']} ({m['driver']})" for m in _VK_DEVICE.finditer(stderr)]
    if vk:
        software = all(any(s in line.casefold() for s in _SOFTWARE_VK) for line in vk)
        return ("vulkan-software" if software else "vulkan-gpu"), vk
    hip = [f"{m['name']} ({m['arch']})" for m in _HIP_DEVICE.finditer(stderr)]
    if hip:
        return "hip-gpu", hip
    if "ggml_vulkan: No devices found." in stderr:
        return "vulkan-no-device", []  # a Vulkan build that silently ran on the CPU
    return "no-gpu-marker", []


def segment_summary(payload: dict[str, object]) -> tuple[int, bool | None, str]:
    rows = payload.get("transcription")
    if not isinstance(rows, list):
        return 0, None, ""
    starts: list[int] = []
    ends: list[int] = []
    text: list[str] = []
    for row in rows:
        if not isinstance(row, dict):
            return 0, None, ""
        offsets = row.get("offsets")
        if not isinstance(offsets, dict):
            return 0, None, ""
        starts.append(int(offsets.get("from", -1)))
        ends.append(int(offsets.get("to", -1)))
        text.append(str(row.get("text", "")))
    monotonic = all(s <= e for s, e in zip(starts, ends, strict=True)) and all(
        a <= b for a, b in itertools.pairwise(starts)
    )
    return len(rows), monotonic, "".join(text).strip()


def _wav_seconds(path: Path) -> float:
    with wave.open(str(path), "rb") as handle:
        return handle.getnframes() / float(handle.getframerate())


def _children_peak_kib() -> int | None:
    if sys.platform == "win32":
        return None
    import resource

    return resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss


def _cer(reference: str, hypothesis: str) -> float | None:
    try:
        from utteran.benchmark import character_error_rate
    except ImportError:  # harness can run without the project venv
        return None
    return character_error_rate(reference, hypothesis)


def run(args: argparse.Namespace) -> RunSummary:
    audio = _wav_seconds(args.wav)
    with tempfile.TemporaryDirectory(prefix="ramd-") as tmp:
        stem = Path(tmp) / "out"
        command = [
            str(args.cli),
            "-m",
            str(args.model),
            "-f",
            str(args.wav),
            "-l",
            args.language,
            "-t",
            str(args.threads),
            "-ojf",
            "-of",
            str(stem),
            "-np",
            *args.extra,
        ]
        env = dict(os.environ)
        started = time.perf_counter()
        completed = subprocess.run(command, capture_output=True, text=True, env=env, check=False)
        wall = time.perf_counter() - started
        # One whisper-cli child per harness process, so the children high-water mark is it.
        peak_kib = _children_peak_kib()
        json_path = stem.with_suffix(".json")
        payload: dict[str, object] = {}
        if json_path.exists():
            payload = json.loads(json_path.read_text(encoding="utf-8"))
    kind, devices = classify_devices(completed.stderr)
    segments, monotonic, text = segment_summary(payload)
    reference = args.reference.read_text(encoding="utf-8").strip() if args.reference else None
    return RunSummary(
        label=args.label,
        returncode=completed.returncode,
        wall_seconds=round(wall, 3),
        audio_seconds=round(audio, 3),
        rtf=round(wall / audio, 4) if audio else 0.0,
        peak_rss_mib=None if peak_kib is None else round(peak_kib / 1024, 1),
        device_kind=kind,
        devices=devices,
        segments=segments,
        timestamps_monotonic=monotonic,
        text=text,
        cer=None if reference is None or not text else round(_cer(reference, text) or 0.0, 4),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cli", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--wav", type=Path, required=True)
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--label", default="run")
    parser.add_argument("--language", default="ja")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("extra", nargs="*", help="extra whisper-cli arguments after --")
    summary = run(parser.parse_args(argv))
    json.dump(asdict(summary), sys.stdout, ensure_ascii=False)
    sys.stdout.write("\n")
    return 0 if summary.returncode == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
