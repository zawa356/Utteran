"""Shared helpers for the NVIDIA ASR research benchmarks: VRAM sampling and result checks."""

from __future__ import annotations

import json
import platform
import shutil
import subprocess
import threading
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType


@dataclass(frozen=True)
class VramSample:
    seconds: float
    used_mib: int


def nvidia_smi_query(fields: Sequence[str], select: str | None = None) -> list[list[str]] | None:
    """Run ``nvidia-smi --query-gpu`` and return CSV rows, or None when unavailable."""
    exe = shutil.which("nvidia-smi")
    if exe is None:
        return None
    command = [exe, f"--query-gpu={','.join(fields)}", "--format=csv,noheader,nounits"]
    if select is not None:
        command += ["-i", select]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=15, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    return [[cell.strip() for cell in line.split(",")] for line in result.stdout.splitlines()]


SMI_IDENTITY_FIELDS = ("uuid", "name", "compute_cap", "memory.total")


@dataclass(frozen=True)
class GpuIdentity:
    """Physical GPU behind a CUDA ordinal, or ``verified=False`` with everything unknown.

    The UUID is kept in memory only to address ``nvidia-smi``; it is never serialized.
    """

    verified: bool
    reason: str
    uuid: str | None = None
    name: str | None = None
    compute_cap: tuple[int, int] | None = None
    memory_total_mib: int | None = None

    def public(self) -> dict[str, object]:
        return {
            "identity": "verified" if self.verified else "unknown",
            "identity_reason": self.reason,
            "name": self.name,
            "compute_capability": (
                None if self.compute_cap is None else f"{self.compute_cap[0]}.{self.compute_cap[1]}"
            ),
            "memory_total_mib": self.memory_total_mib,
        }


def match_identity(
    ordinal_uuid: str | None, smi_rows: Sequence[Sequence[str]] | None
) -> GpuIdentity:
    """Join a CUDA ordinal's driver-API UUID with ``nvidia-smi`` rows by UUID, never by index.

    CUDA ordinals follow ``CUDA_VISIBLE_DEVICES``/``CUDA_DEVICE_ORDER`` while nvidia-smi
    indices follow PCI order, so equal numbers do not imply the same GPU. Anything short of
    exactly one row with the same UUID (and distinct UUIDs overall) is unknown.
    """
    if not smi_rows:
        return GpuIdentity(False, "nvidia_smi_unavailable")
    if ordinal_uuid is None:
        return GpuIdentity(False, "cuda_ordinal_uuid_unavailable")
    uuids = [row[0].strip().lower() for row in smi_rows if row]
    if len(set(uuids)) != len(uuids):
        return GpuIdentity(False, "duplicate_nvidia_smi_uuid")
    matches = [row for row in smi_rows if row and row[0].strip().lower() == ordinal_uuid.lower()]
    if len(matches) != 1:
        return GpuIdentity(False, "uuid_not_in_nvidia_smi")
    row = dict(zip(SMI_IDENTITY_FIELDS, matches[0], strict=False))
    major, _, minor = row.get("compute_cap", "").partition(".")
    memory = row.get("memory.total", "")
    return GpuIdentity(
        True,
        "uuid_match",
        uuid=row["uuid"],
        name=row.get("name") or None,
        compute_cap=(int(major), int(minor)) if major.isdigit() and minor.isdigit() else None,
        memory_total_mib=int(memory) if memory.isdigit() else None,
    )


def resolve_cuda_ordinal(ordinal: int) -> GpuIdentity:
    """Resolve a CUDA ordinal in *this* process environment (read-only reuse of Utteran NVML)."""
    try:
        from utteran.capabilities.nvml import cuda_ordinal_uuid

        uuid = cuda_ordinal_uuid(ordinal)
    except Exception:
        uuid = None
    return match_identity(uuid, nvidia_smi_query(SMI_IDENTITY_FIELDS))


class VramSampler:
    """Sample device-wide used VRAM with ``nvidia-smi -lms`` in a background thread.

    Device-wide (not per-process) because Windows WDDM reports per-process usage as N/A.
    Close other GPU applications for meaningful deltas; the baseline is recorded at start.
    The GPU is addressed by UUID; without a verified identity nothing is sampled (unknown).
    """

    def __init__(self, identity: GpuIdentity, interval_ms: int = 100) -> None:
        self.uuid = identity.uuid if identity.verified else None
        self.interval_ms = interval_ms
        self.baseline_mib: int | None = None
        self.samples: list[VramSample] = []
        self._process: subprocess.Popen[str] | None = None
        self._thread: threading.Thread | None = None
        self._started = 0.0

    def __enter__(self) -> VramSampler:
        if self.uuid is None:
            return self
        rows = nvidia_smi_query(["memory.used"], self.uuid)
        self.baseline_mib = int(rows[0][0]) if rows and rows[0][0].isdigit() else None
        exe = shutil.which("nvidia-smi")
        if exe is not None and self.baseline_mib is not None:
            self._started = time.perf_counter()
            self._process = subprocess.Popen(
                [
                    exe,
                    "--query-gpu=memory.used",
                    "--format=csv,noheader,nounits",
                    "-i",
                    self.uuid,
                    f"-lms={self.interval_ms}",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
            )
            self._thread = threading.Thread(target=self._read, daemon=True)
            self._thread.start()
        return self

    def _read(self) -> None:
        assert self._process is not None and self._process.stdout is not None
        for line in self._process.stdout:
            value = line.strip()
            if value.isdigit():
                self.samples.append(VramSample(time.perf_counter() - self._started, int(value)))

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if self._process is not None:
            time.sleep(self.interval_ms / 1000 * 2)
            self._process.terminate()
            try:
                self._process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._process.kill()
        if self._thread is not None:
            self._thread.join(timeout=5)

    @property
    def peak_delta_mib(self) -> int | None:
        return peak_delta_mib(self.baseline_mib, self.samples)


def peak_delta_mib(baseline: int | None, samples: Iterable[VramSample]) -> int | None:
    """Peak used VRAM above the baseline; None when nothing was observed (unknown, not 0)."""
    values = [sample.used_mib for sample in samples]
    if baseline is None or not values:
        return None
    return max(values) - baseline


def timestamp_checks(words: Sequence[tuple[float, float]], duration: float) -> dict[str, object]:
    """Sanity checks for word timestamps: no overlap (10 ms tolerance), range, zero length."""
    monotonic = all(
        start <= end and (index == 0 or start >= words[index - 1][1] - 0.01)
        for index, (start, end) in enumerate(words)
    )
    within = all(start >= 0.0 and end <= duration + 0.05 for start, end in words)
    return {
        "word_count": len(words),
        "monotonic": monotonic,
        "within_audio": within,
        "zero_length": sum(1 for start, end in words if end <= start),
    }


def host_identity() -> dict[str, str]:
    return {
        "os": platform.system(),
        "os_release": platform.release(),
        "python": platform.python_version(),
        "machine": platform.machine(),
    }


def append_jsonl(path: Path, record: Mapping[str, object]) -> None:
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
