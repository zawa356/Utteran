"""R-AMD (#114) research tools: synthetic cases only, no GPU and no model needed."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "tools" / "research" / "amd_asr"))
from vulkan_gate import evaluate, parse_vulkaninfo_summary
from whisper_cli_compare import classify_devices, segment_summary


def _gpu(index: int, name: str, kind: str, vendor: str, driver: str, uuid: str) -> str:
    return (
        f"GPU{index}:\n\tvendorID = {vendor}\n\tdeviceType = PHYSICAL_DEVICE_TYPE_{kind}\n"
        f"\tdeviceName = {name}\n\tdriverID = {driver}\n\tdeviceUUID = {uuid}\n"
    )


def _pci(name: str, ven: str = "1002") -> dict[str, str]:
    return {"Name": name, "PNPDeviceID": f"PCI\\VEN_{ven}&DEV_0000", "DriverVersion": "1"}


DGPU = "AMD Radeon RX 7800 XT"
IGPU = "AMD Radeon(TM) Graphics"


def test_single_radeon_on_windows_is_admitted() -> None:
    summary = "Devices:\n" + _gpu(
        0, DGPU, "DISCRETE_GPU", "0x1002", "DRIVER_ID_AMD_PROPRIETARY", "a"
    )
    verdict = evaluate("win32", summary, [_pci(DGPU)])
    assert verdict.admitted
    assert verdict.amd_devices == [f"{DGPU} [DRIVER_ID_AMD_PROPRIETARY]"]


def test_ryzen_igpu_plus_radeon_dgpu_is_refused() -> None:
    summary = (
        "Devices:\n"
        + _gpu(0, DGPU, "DISCRETE_GPU", "0x1002", "DRIVER_ID_AMD_PROPRIETARY", "a")
        + _gpu(1, IGPU, "INTEGRATED_GPU", "0x1002", "DRIVER_ID_AMD_PROPRIETARY", "b")
    )
    verdict = evaluate("win32", summary, [_pci(DGPU), _pci(IGPU)])
    assert not verdict.admitted
    assert verdict.ggml_gpu_count == 2
    assert verdict.pci_adapters == 2


def test_linux_radv_is_never_admitted_and_duplicate_driver_is_merged() -> None:
    summary = (
        "Devices:\n"
        + _gpu(0, f"{DGPU} (RADV NAVI32)", "DISCRETE_GPU", "0x1002", "DRIVER_ID_MESA_RADV", "a")
        + _gpu(1, DGPU, "DISCRETE_GPU", "0x1002", "DRIVER_ID_AMD_OPEN_SOURCE", "a")
        + _gpu(
            2, "llvmpipe (LLVM 20.1.2, 256 bits)", "CPU", "0x10005", "DRIVER_ID_MESA_LLVMPIPE", "c"
        )
    )
    verdict = evaluate("linux", summary, [])
    assert verdict.ggml_gpu_count == 1
    assert not verdict.admitted
    assert any("Windows-only" in reason for reason in verdict.reasons)


def test_name_mismatch_is_refused() -> None:
    summary = "Devices:\n" + _gpu(
        0, DGPU, "DISCRETE_GPU", "0x1002", "DRIVER_ID_AMD_PROPRIETARY", "a"
    )
    verdict = evaluate("win32", summary, [_pci("AMD Radeon RX 7800 XT Series")])
    assert not verdict.admitted
    assert not verdict.name_match


def test_parser_skips_empty_records() -> None:
    assert parse_vulkaninfo_summary("Devices:\nGPU0:\n") == []


def test_device_kind_comes_from_ggml_output_not_build_name() -> None:
    software = "ggml_vulkan: 0 = llvmpipe (LLVM 20.1.2, 256 bits) (llvmpipe) | uma: 0 | fp16: 1\n"
    assert classify_devices(software)[0] == "vulkan-software"
    radv = f"ggml_vulkan: 0 = {DGPU} (RADV NAVI32) (radv) | uma: 0 | fp16: 1\n"
    assert classify_devices(radv) == ("vulkan-gpu", [f"{DGPU} (RADV NAVI32) (radv)"])
    assert classify_devices("ggml_vulkan: No devices found.\n")[0] == "vulkan-no-device"
    assert classify_devices("")[0] == "no-gpu-marker"


def test_segment_summary_checks_order() -> None:
    first = {"offsets": {"from": 0, "to": 500}, "text": "本日は"}
    second = {"offsets": {"from": 500, "to": 900}, "text": "晴れ"}
    assert segment_summary({"transcription": [first, second]}) == (2, True, "本日は晴れ")
    backwards = {"offsets": {"from": 400, "to": 300}, "text": "晴れ"}
    assert segment_summary({"transcription": [first, backwards]})[1] is False
