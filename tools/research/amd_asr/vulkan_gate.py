"""R-AMD research: predict whether Utteran's current Vulkan B4 gate would admit a machine.

A prediction from inventory data only: it never proves that a real B4 run passes.

Research-only (Issue #114), not imported by the product. It mirrors, as plain data, the
three checks that ``utteran.asr.whisper_cpp`` (``_verify_native_route``) and
``utteran.capabilities.fingerprints.windows_display_adapter`` apply at c575276:

1. Windows only: ``windows_display_adapter()`` returns ``None`` off Windows.
2. Exactly one ``PCI\\VEN_*`` row in ``Win32_VideoController`` (virtual/ROOT rows ignored).
3. ggml must report exactly one GPU/IGPU device (``utteran gpu count 1``) and its
   description must equal the adapter ``Name`` (casefold, strip).

ggml v1.9.2 (``ggml_vk_instance_init``) keeps discrete *and* integrated Vulkan devices,
drops CPU-type devices and de-duplicates the same GPU exposed by two drivers via
deviceUUID. This tool approximates that from ``vulkaninfo --summary`` text. It cannot see
``storageBuffer16BitAccess`` (an extra ggml filter), so ``ggml_gpu_count`` is an upper bound.

Input: a JSON file with ``platform`` ("win32" | "linux"), ``vulkaninfo_summary`` (text) and
``video_controllers`` (list of {Name, PNPDeviceID, DriverVersion}). Output: JSON verdict.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

_GPU_TYPES = ("PHYSICAL_DEVICE_TYPE_DISCRETE_GPU", "PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU")
_AMD_VENDOR = "0x1002"


@dataclass(frozen=True)
class VulkanDevice:
    name: str
    device_type: str
    vendor_id: str = ""
    driver_id: str = ""
    uuid: str = ""


@dataclass
class GateVerdict:
    admitted: bool
    ggml_gpu_count: int
    pci_adapters: int
    name_match: bool
    amd_devices: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    workaround_hints: list[str] = field(default_factory=list)


def parse_vulkaninfo_summary(text: str) -> list[VulkanDevice]:
    """Parse the ``Devices:`` section of ``vulkaninfo --summary`` (one record per GPUn:)."""
    records: list[dict[str, str]] = []
    for line in text.splitlines():
        if re.match(r"^\s*GPU\d+\s*:\s*$", line):
            records.append({})
            continue
        key, separator, value = line.partition("=")
        if separator and records:
            records[-1][key.strip()] = value.strip()
    return [
        VulkanDevice(
            name=r.get("deviceName", ""),
            device_type=r.get("deviceType", ""),
            vendor_id=r.get("vendorID", "").lower(),
            driver_id=r.get("driverID", ""),
            uuid=r.get("deviceUUID", ""),
        )
        for r in records
        if r
    ]


def ggml_visible_gpus(devices: list[VulkanDevice]) -> list[VulkanDevice]:
    """ggml v1.9.2 default selection: discrete+integrated, CPU-type dropped, UUID de-dup."""
    kept: list[VulkanDevice] = []
    seen: set[str] = set()
    for device in devices:
        if device.device_type not in _GPU_TYPES:
            continue
        if device.uuid and device.uuid in seen:
            continue  # same GPU via a second driver (e.g. RADV + AMDVLK); ggml keeps one
        if device.uuid:
            seen.add(device.uuid)
        kept.append(device)
    return kept


def pci_adapters(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        row
        for row in rows
        if isinstance(row.get("PNPDeviceID"), str)
        and row["PNPDeviceID"].upper().startswith("PCI\\VEN_")
    ]


def evaluate(platform: str, summary: str, controllers: list[dict[str, Any]]) -> GateVerdict:
    gpus = ggml_visible_gpus(parse_vulkaninfo_summary(summary))
    pci = pci_adapters(controllers)
    adapter = pci[0] if len(pci) == 1 else None
    name_match = (
        len(gpus) == 1
        and adapter is not None
        and gpus[0].name.casefold().strip() == str(adapter.get("Name", "")).casefold().strip()
    )
    verdict = GateVerdict(
        admitted=False,
        ggml_gpu_count=len(gpus),
        pci_adapters=len(pci),
        name_match=name_match,
        amd_devices=[
            f"{g.name} [{g.driver_id or 'driver?'}]" for g in gpus if g.vendor_id == _AMD_VENDOR
        ],
    )
    if platform != "win32":
        verdict.reasons.append("windows_display_adapter() is Windows-only: Linux is never admitted")
    if len(pci) != 1:
        verdict.reasons.append(f"{len(pci)} PCI display adapters (gate needs exactly 1)")
        if len(pci) > 1:
            verdict.workaround_hints.append(
                "iGPU+dGPU: the current gate has no device selection; any workaround (e.g."
                " disabling the iGPU) is an optional test condition needing owner approval"
            )
    if len(gpus) != 1:
        verdict.reasons.append(f"ggml would see {len(gpus)} Vulkan GPU devices (gate needs 1)")
        if len(gpus) > 1:
            verdict.workaround_hints.append(
                "GGML_VK_VISIBLE_DEVICES could pin one device, but the gate still counts PCI rows"
            )
    elif adapter is not None and not name_match:
        verdict.reasons.append("Vulkan deviceName differs from Win32_VideoController Name")
    verdict.admitted = platform == "win32" and not verdict.reasons
    return verdict


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("case", type=Path, help="JSON case file (see module docstring)")
    case = json.loads(parser.parse_args(argv).case.read_text(encoding="utf-8"))
    verdict = evaluate(
        str(case["platform"]), str(case["vulkaninfo_summary"]), list(case["video_controllers"])
    )
    json.dump(asdict(verdict), sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
