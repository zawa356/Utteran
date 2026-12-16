"""Metadata-only runtime/hardware identities for B4 smoke evidence (0.1.50).

These values bind a smoke result to the runtime and host it ran on. They are computed
identically by the explicit smoke child and by every later metadata-only refresh, in the
same profile interpreter and with the same bridge environment, so an upgrade or a
different host yields a different evidence scope.

Deliberately limited (see docs/architecture/b4/smoke.md §1.2):

- ``cpu``: package metadata + interpreter/OS, and the CPU model.
- ``cuda`` (F-B, 0.1.71): CTranslate2 exposes neither the driver version nor a GPU
  identity, so both come from the driver's NVML library (read-only ctypes, no CUDA
  context): driver + CUDA driver API version, the CUDA wheel versions, and the *set* of
  GPUs by UUID/name/total memory, plus ``CUDA_VISIBLE_DEVICES``/``CUDA_DEVICE_ORDER``.
  The ordinal -> UUID link is attested by the smoke child itself (``nvml.cuda_ordinal_uuid``).
  Without NVML (or with no GPU) both stay ``None`` (unknown).
- No inference import, no subprocess (``platform.processor()`` runs ``uname -p`` on
  POSIX), no network, no writes.
"""

from __future__ import annotations

import contextlib
import contextvars
import importlib.metadata
import os
import platform
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from utteran.capabilities import nvml
from utteran.capabilities.evaluator import digest

# Packages whose code runs during a faster-whisper CPU transcription.
RUNTIME_PACKAGES = (
    "ctranslate2",
    "faster-whisper",
    "tokenizers",
    "av",
    "onnxruntime",
    "numpy",
    "huggingface-hub",
)
_REQUIRED = ("ctranslate2", "faster-whisper")
# CUDA user-space libraries CTranslate2 loads from the profile (pip wheels), when present.
CUDA_PACKAGES = ("nvidia-cublas-cu12", "nvidia-cudnn-cu12", "nvidia-cuda-runtime-cu12")
CUDA_ENVIRONMENT = ("CUDA_VISIBLE_DEVICES", "CUDA_DEVICE_ORDER")


def _cuda_environment() -> dict[str, str | None]:
    return {name: os.environ.get(name) for name in CUDA_ENVIRONMENT}


def _cuda_runtime(versions: dict[str, str | None]) -> str | None:
    info = nvml.snapshot()
    if info is None or not info.gpus:
        return None
    extra: dict[str, str | None] = {}
    for name in CUDA_PACKAGES:
        try:
            extra[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            extra[name] = None
    return digest(
        {
            "kind": "faster-whisper-cuda-runtime",
            "version": 1,
            "python": platform.python_version(),
            "abi": sys.implementation.cache_tag,
            "os": (platform.system(), platform.release(), platform.machine()),
            "packages": versions,
            "cuda_packages": extra,
            "driver": info.driver_version,
            "cuda_driver_api": info.cuda_driver_version,
            "environment": _cuda_environment(),
        }
    )


_CPUINFO_LIMIT = 4 * 1024 * 1024


def package_versions() -> dict[str, str | None]:
    versions: dict[str, str | None] = {}
    for name in RUNTIME_PACKAGES:
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            versions[name] = None
    return versions


def runtime_fingerprint(device: str) -> str | None:
    if device not in {"cpu", "cuda"}:
        return None
    versions = package_versions()
    if any(versions[name] is None for name in _REQUIRED):
        return None
    if device == "cuda":
        return _cuda_runtime(versions)
    return digest(
        {
            "kind": "faster-whisper-cpu-runtime",
            "version": 1,
            "python": platform.python_version(),
            "abi": sys.implementation.cache_tag,
            "os": (platform.system(), platform.release(), platform.machine()),
            "packages": versions,
        }
    )


def _linux_cpu_model() -> str | None:
    try:
        with Path("/proc/cpuinfo").open("rb") as source:
            text = source.read(_CPUINFO_LIMIT).decode("utf-8", "replace")
    except OSError:
        return None
    for key in ("model name", "Hardware", "Processor", "cpu model"):
        for line in text.splitlines():
            name, _, value = line.partition(":")
            if name.strip() == key and value.strip():
                return value.strip()
    return None


def _windows_cpu_model() -> str | None:
    if sys.platform != "win32":
        return None
    import winreg

    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
        ) as key:
            value, _kind = winreg.QueryValueEx(key, "ProcessorNameString")
    except OSError:
        return None
    return value.strip() if isinstance(value, str) and value.strip() else None


def cpu_model() -> str | None:
    if sys.platform == "win32":
        return _windows_cpu_model()
    if sys.platform.startswith("linux"):
        return _linux_cpu_model()
    return None


@dataclass(frozen=True)
class CudaTarget:
    """The one GPU a CUDA run must use and its CUDA ordinal in this process."""

    gpu: nvml.NvmlGpu
    ordinal: int


@dataclass
class _Selection:
    ref: str | None
    resolved: bool = False
    target: CudaTarget | None = None


_SELECTION: contextvars.ContextVar[_Selection | None] = contextvars.ContextVar(
    "utteran_cuda_selection", default=None
)


@contextlib.contextmanager
def cuda_selection(ref: str | None) -> Iterator[None]:
    """Bind the chosen GPU (#126 opaque ``cuda_device_ref``) for one refresh or smoke.

    The target is resolved once per binding (NVML + CUDA driver API are slow on Windows) and
    reused by every fingerprint/memory read inside it. ``None`` keeps the single-GPU rule.
    """
    token = _SELECTION.set(_Selection(ref))
    try:
        yield
    finally:
        _SELECTION.reset(token)


def selected_cuda_ref() -> str | None:
    selection = _SELECTION.get()
    return None if selection is None else selection.ref


def cuda_selection_state() -> Literal["single", "selected", "required", "unavailable"]:
    """Why CUDA has (no) target: fixed codes only, never an identity.

    ``required``: several NVIDIA GPUs and no choice. ``unavailable``: the chosen GPU is not
    identifiable now (removed, reordered beyond proof, visibility variables, no NVML).
    """
    if cuda_target() is not None:
        return "single" if selected_cuda_ref() is None else "selected"
    if selected_cuda_ref() is not None or any(name in os.environ for name in CUDA_ENVIRONMENT):
        return "unavailable"
    info = nvml.snapshot()
    return "required" if info is not None and len(info.gpus) > 1 else "unavailable"


def _resolve_target(ref: str | None) -> CudaTarget | None:
    # Present at all (even empty: CUDA_VISIBLE_DEVICES="" hides every GPU) -> not provable.
    if any(name in os.environ for name in CUDA_ENVIRONMENT):
        return None
    info = nvml.snapshot()
    if info is None or not info.gpus:
        return None
    if ref is None:
        # PR #91 P2-2: without a choice only one NVIDIA GPU is accepted: ordinal 0 is it.
        return CudaTarget(info.gpus[0], 0) if len(info.gpus) == 1 else None
    from utteran.devices import cuda_identity_digest
    from utteran_contracts.settings import cuda_device_ref

    matches = [g for g in info.gpus if cuda_device_ref(cuda_identity_digest(g.uuid)) == ref]
    if len(matches) != 1 or len({g.uuid for g in info.gpus}) != len(info.gpus):
        return None
    if len(info.gpus) == 1:
        return CudaTarget(matches[0], 0)
    # NVML enumeration order is not the CUDA ordinal: every ordinal is resolved through the
    # CUDA driver API in this process and must map 1:1 onto the NVML set, else unknown.
    uuids = [nvml.cuda_ordinal_uuid(index) for index in range(len(info.gpus))]
    if None in uuids or set(uuids) != {g.uuid for g in info.gpus}:
        return None
    return CudaTarget(matches[0], uuids.index(matches[0].uuid))


def cuda_target() -> CudaTarget | None:
    """The GPU (and ordinal) CUDA evidence and runs are bound to, or ``None`` (unknown).

    Without a selection: exactly one NVIDIA GPU and neither ``CUDA_VISIBLE_DEVICES`` nor
    ``CUDA_DEVICE_ORDER`` set (PR #91 P2-2). With a selection (#126): the one GPU whose
    opaque reference matches, at the CUDA ordinal the driver API reports for it now; the
    visibility variables are still refused. Never a guess and never another GPU.
    """
    selection = _SELECTION.get()
    if selection is None:
        return _resolve_target(None)
    if not selection.resolved:
        selection.target = _resolve_target(selection.ref)
        selection.resolved = True
    return selection.target


def single_cuda_gpu() -> nvml.NvmlGpu | None:
    """The GPU of ``cuda_target`` (kept for the single-GPU callers)."""
    target = cuda_target()
    return None if target is None else target.gpu


def cuda_hardware_fingerprint() -> str | None:
    target = cuda_target()
    if target is None:
        return None
    return digest(
        {
            "kind": "cuda-host",
            "version": 2,
            "machine": platform.machine(),
            # Bound to the one GPU by UUID: a replaced or added GPU is a different scope,
            # and so is the same GPU at another CUDA ordinal (#126).
            "gpu": [target.gpu.uuid, target.gpu.name],
            "ordinal": target.ordinal,
        }
    )


def hardware_fingerprint(device: str) -> str | None:
    if device == "cuda":
        return cuda_hardware_fingerprint()
    if device != "cpu":
        return None
    model = cpu_model()
    count = os.cpu_count()
    if model is None or count is None:
        return None
    return digest(
        {
            "kind": "cpu-host",
            "version": 1,
            "machine": platform.machine(),
            "cpu": model,
            "logical_cpus": count,
        }
    )


def current_fingerprints(device: str) -> tuple[str | None, str | None]:
    return runtime_fingerprint(device), hardware_fingerprint(device)


def windows_display_adapter() -> tuple[str, str, str] | None:
    """Only one OS-visible PCI display adapter is supported for native GPU evidence."""
    import json
    import subprocess

    if sys.platform != "win32":
        return None
    try:
        result = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; "
                "Get-CimInstance Win32_VideoController | "
                "Select-Object Name,PNPDeviceID,DriverVersion | ConvertTo-Json -Compress",
            ],
            capture_output=True,
            check=True,
            timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
        )
        payload = json.loads(result.stdout.decode("utf-8-sig"))
        rows = [payload] if isinstance(payload, dict) else payload
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            return None
        if any(
            not isinstance(row.get("PNPDeviceID"), str) or not row["PNPDeviceID"].strip()
            for row in rows
        ):
            return None
        # Virtual/remote displays are not PCI inference devices. Keep the single
        # physical adapter gate, even when Windows also exposes a ROOT display.
        pci_rows = [
            row
            for row in rows
            if isinstance(row.get("PNPDeviceID"), str)
            and row["PNPDeviceID"].upper().startswith("PCI\\VEN_")
        ]
        if len(pci_rows) != 1:
            return None
        row = pci_rows[0]
        name, pnp, driver = (row.get(key) for key in ("Name", "PNPDeviceID", "DriverVersion"))
        if not (
            isinstance(name, str)
            and name.strip()
            and isinstance(pnp, str)
            and pnp.upper().startswith("PCI\\VEN_")
            and isinstance(driver, str)
            and driver.strip()
        ):
            return None
        return name, pnp, driver
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


NATIVE_GPU_OVERRIDES = (
    "GGML_VK_VISIBLE_DEVICES",
    "WHISPER_DEVICE",
    "GGML_BACKEND_PATH",
    "VK_DRIVER_FILES",
    "VK_ICD_FILENAMES",
    "VK_ADD_DRIVER_FILES",
    "VK_INSTANCE_LAYERS",
    "ZE_AFFINITY_MASK",
    "ONEAPI_DEVICE_SELECTOR",
    "SYCL_DEVICE_FILTER",
)


def native_fingerprints(variant: str, profile: str) -> tuple[str | None, str | None]:
    if any(name in os.environ for name in NATIVE_GPU_OVERRIDES):
        return None, None
    adapter = windows_display_adapter()
    if adapter is None or (profile == "intel" and "VEN_8086" not in adapter[1].upper()):
        return None, None
    ov = None
    if variant in {"openvino", "openvino_vulkan"}:
        try:
            ov = importlib.metadata.version("openvino")
        except importlib.metadata.PackageNotFoundError:
            return None, None
    return digest((variant, platform.version(), ov, adapter[2])), digest(adapter)


def available_memory(device: str) -> int | None:
    if device == "cuda":
        target = cuda_target()
        return nvml.free_memory(target.gpu.uuid) if target is not None else None
    if device == "cpu":
        from utteran.memory import read_memory

        return read_memory("cpu").system_available_bytes
    return None
