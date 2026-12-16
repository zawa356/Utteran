"""R-AMD research harness: run upstream whisper-cli on one fixture and summarize the run.

Research-only (Issue #114). Not imported by the product. It runs an already built
``whisper-cli`` binary (CPU, Vulkan or HIP build) on a WAV, then reports wall time,
real-time factor, peak child RSS, CER against a reference text (Utteran's own
``character_error_rate``) and segment timestamp order.

Which backend ran is taken from whisper.cpp's *selection* log, not from the build name or
from ggml's device enumeration (several enumerated GPUs, a software driver or a CPU
fallback would otherwise be misreported):

* ``whisper_backend_init_gpu: using <Dev> backend`` / ``no GPU found`` (selection), and
* ``whisper_model_load: <Buf> total size`` (where the weights were placed).

Both must agree, or ``device_kind`` is ``unknown``. Enumerated devices are a separate,
informational field. Even a consistent selection only names a ggml device index
(``Vulkan0``/``ROCm0``); the physical GPU behind it is never attested here, so
``physical_identity`` is always ``unverified``. Ops that a GPU backend does not support
may still be scheduled on the CPU; this harness does not prove per-op placement.

The transcript text is used only to compute CER and is never written to the output.

Usage (paths are examples)::

    python -I tools/research/amd_asr/whisper_cli_compare.py \
        --cli build-vk/bin/whisper-cli --model ggml-base.bin \
        --wav tests/fixtures/benchmark/japanese_reference.wav \
        --reference tests/fixtures/benchmark/japanese_reference.txt --label vk-base
"""

from __future__ import annotations

import argparse
import hashlib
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

# ggml v1.9.x enumeration lines (informational only).
_VK_DEVICE = re.compile(
    r"^ggml_vulkan: (?P<index>\d+) = (?P<name>.+) \((?P<driver>[^()]*)\) \| ", re.MULTILINE
)
_HIP_DEVICE = re.compile(
    r"^\s*Device (?P<index>\d+): (?P<name>.+?), (?P<arch>gfx\w+)", re.MULTILINE
)
# whisper.cpp v1.9.2 selection and placement lines (src/whisper.cpp).
_SELECTED = re.compile(r"^whisper_backend_init_gpu: using (?P<dev>\S+) backend$", re.MULTILINE)
_NO_GPU = re.compile(r"^whisper_backend_init_gpu: no GPU found$", re.MULTILINE)
_INIT_FAILED = re.compile(r"^whisper_backend_init_gpu: failed to initialize", re.MULTILINE)
_WEIGHTS = re.compile(r"^whisper_model_load:\s+(?P<buf>\S+) total size =", re.MULTILINE)
_SOFTWARE_VK = ("llvmpipe", "lavapipe", "swiftshader")
# CPU-side weight buffer types (extra CPU buffer types such as AMX or repacked layouts).
_CPU_BUFFERS = ("CPU", "AMX")


@dataclass(frozen=True)
class BackendEvidence:
    # cpu | vulkan | vulkan-software | hip | unknown
    device_kind: str
    selected_backend: str | None
    weights_buffer: str | None
    selected_description: str | None
    enumerated: list[str] = field(default_factory=list)
    physical_identity: str = "unverified"
    reason: str = ""


@dataclass
class RunSummary:
    label: str
    returncode: int
    # True only for exit 0 with a parsed, non-empty transcript; otherwise no metric is valid.
    valid: bool
    wall_seconds: float
    audio_seconds: float
    rtf: float | None
    peak_rss_mib: float | None  # POSIX only (wait4 ru_maxrss of the child); None on Windows
    backend: BackendEvidence
    segments: int = 0
    timestamps_monotonic: bool | None = None
    # Equality check across runs without publishing the transcript.
    text_sha256: str | None = None
    cer: float | None = None  # None: no reference, invalid run, or CER unavailable


def _enumerated(stderr: str) -> dict[str, str]:
    devices: dict[str, str] = {}
    for m in _VK_DEVICE.finditer(stderr):
        devices[f"Vulkan{m['index']}"] = f"{m['name']} ({m['driver']})"
    for m in _HIP_DEVICE.finditer(stderr):
        devices[f"ROCm{m['index']}"] = f"{m['name']} ({m['arch']})"
    return devices


def classify_backend(stderr: str) -> BackendEvidence:
    """Selected backend from whisper.cpp's own selection and weight placement lines."""
    enumerated = _enumerated(stderr)
    listing = [f"{dev}: {text}" for dev, text in enumerated.items()]
    selected = {m["dev"] for m in _SELECTED.finditer(stderr)}
    weights = {m["buf"] for m in _WEIGHTS.finditer(stderr)}
    no_gpu = bool(_NO_GPU.search(stderr))

    def unknown(reason: str) -> BackendEvidence:
        return BackendEvidence(
            "unknown",
            next(iter(selected)) if len(selected) == 1 else None,
            next(iter(weights)) if len(weights) == 1 else None,
            None,
            listing,
            reason=reason,
        )

    if _INIT_FAILED.search(stderr):
        return unknown("GPU backend initialization failed")
    if not weights:
        return unknown("no weight buffer reported")
    if no_gpu:
        if selected or not all(b.startswith(_CPU_BUFFERS) for b in weights):
            return unknown("no-GPU selection contradicts other lines")
        return BackendEvidence("cpu", None, "+".join(sorted(weights)), None, listing)
    if len(selected) != 1:
        return unknown(f"{len(selected)} distinct GPU selections")
    device = next(iter(selected))
    if weights != {device}:
        return unknown("weights not placed only on the selected backend")
    buffer = device
    description = enumerated.get(device)
    if device.startswith("Vulkan"):
        if description is None:
            return unknown("selected Vulkan device not in enumeration")
        software = any(s in description.casefold() for s in _SOFTWARE_VK)
        kind = "vulkan-software" if software else "vulkan"
        return BackendEvidence(kind, device, buffer, description, listing)
    if device.startswith("ROCm"):
        return BackendEvidence("hip", device, buffer, description, listing)
    return unknown("unrecognized backend name")


def segment_summary(payload: dict[str, object]) -> tuple[int, bool | None, str]:
    """Segment count, segment-level timestamp order and joined text (no token/DTW check)."""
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


def _execute(command: list[str]) -> tuple[int, str, int | None]:
    """Run one child; peak RSS (KiB) comes from wait4 on that exact pid (POSIX only)."""
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        process = subprocess.Popen(command, stdout=out, stderr=err, env=dict(os.environ))
        peak_kib: int | None = None
        if sys.platform == "win32":
            returncode = process.wait()
        else:
            _pid, status, usage = os.wait4(process.pid, 0)
            returncode = os.waitstatus_to_exitcode(status)
            process.returncode = returncode
            peak_kib = usage.ru_maxrss
        err.seek(0)
        return returncode, err.read().decode("utf-8", "replace"), peak_kib


def _cer(reference: str, hypothesis: str) -> float | None:
    try:
        from utteran.benchmark import character_error_rate
    except ImportError:  # harness can run without the project venv: CER stays unknown
        return None
    return character_error_rate(reference, hypothesis)


def summarize(
    label: str,
    returncode: int,
    stderr: str,
    payload: dict[str, object],
    wall: float,
    audio: float,
    peak_kib: int | None,
    reference: str | None,
) -> RunSummary:
    segments, monotonic, text = segment_summary(payload)
    valid = returncode == 0 and bool(text)
    cer: float | None = None
    if valid and reference is not None:
        value = _cer(reference, text)
        cer = None if value is None else round(value, 4)
    return RunSummary(
        label=label,
        returncode=returncode,
        valid=valid,
        wall_seconds=round(wall, 3),
        audio_seconds=round(audio, 3),
        rtf=round(wall / audio, 4) if valid and audio else None,
        peak_rss_mib=None if peak_kib is None or not valid else round(peak_kib / 1024, 1),
        backend=classify_backend(stderr),
        segments=segments,
        timestamps_monotonic=monotonic if valid else None,
        text_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest() if valid else None,
        cer=cer,
    )


def run(args: argparse.Namespace) -> RunSummary:
    audio = _wav_seconds(args.wav)
    with tempfile.TemporaryDirectory(prefix="ramd-") as tmp:
        stem = Path(tmp) / "out"
        # No -np: the selection/placement log lines are the backend evidence.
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
            *args.extra,
        ]
        started = time.perf_counter()
        returncode, stderr, peak_kib = _execute(command)
        wall = time.perf_counter() - started
        json_path = stem.with_suffix(".json")
        payload: dict[str, object] = {}
        if json_path.exists():
            payload = json.loads(json_path.read_text(encoding="utf-8"))
    reference = args.reference.read_text(encoding="utf-8").strip() if args.reference else None
    return summarize(
        args.label,
        returncode,
        stderr,
        payload,
        wall,
        audio,
        peak_kib,
        reference,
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
    return 0 if summary.valid else 1


if __name__ == "__main__":
    raise SystemExit(main())
