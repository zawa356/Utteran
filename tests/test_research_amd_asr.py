"""R-AMD (#114) research tools: synthetic cases only, no GPU and no model needed."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "tools" / "research" / "amd_asr"))
from vulkan_gate import evaluate, parse_vulkaninfo_summary
from whisper_cli_compare import classify_backend, segment_summary, summarize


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


LLVMPIPE = "ggml_vulkan: 0 = llvmpipe (LLVM 20.1.2, 256 bits) (llvmpipe) | uma: 0 | fp16: 1\n"
RADV = f"ggml_vulkan: 0 = {DGPU} (RADV NAVI32) (radv) | uma: 0 | fp16: 1\n"
IGPU_LINE = f"ggml_vulkan: 1 = {IGPU} (AMD proprietary driver) | uma: 1 | fp16: 1\n"


def _selected(dev: str) -> str:
    return (
        f"whisper_model_load:      {dev} total size =    59.12 MB\n"
        f"whisper_backend_init_gpu: using {dev} backend\n"
    )


CPU_RUN = (
    "whisper_model_load:          CPU total size =    59.12 MB\n"
    "whisper_backend_init_gpu: no GPU found\n"
)


def test_backend_comes_from_selection_not_enumeration() -> None:
    evidence = classify_backend(RADV + _selected("Vulkan0"))
    assert evidence.device_kind == "vulkan"
    assert evidence.selected_description == f"{DGPU} (RADV NAVI32) (radv)"
    assert evidence.physical_identity == "unverified"


def test_software_vulkan_is_not_a_gpu_result() -> None:
    assert classify_backend(LLVMPIPE + _selected("Vulkan0")).device_kind == "vulkan-software"


def test_enumerated_gpu_with_cpu_fallback_is_cpu() -> None:
    evidence = classify_backend(RADV + CPU_RUN)
    assert evidence.device_kind == "cpu"
    assert evidence.enumerated == [f"Vulkan0: {DGPU} (RADV NAVI32) (radv)"]


def test_cpu_extra_buffer_types_are_still_cpu() -> None:
    extra = "whisper_model_load:          AMX total size =    88.08 MB\n" + CPU_RUN
    evidence = classify_backend(extra)
    assert evidence.device_kind == "cpu"
    assert evidence.weights_buffer == "AMX+CPU"
    split = RADV + extra.replace("whisper_backend_init_gpu: no GPU found\n", "")
    split += "whisper_backend_init_gpu: using Vulkan0 backend\n"
    assert classify_backend(split).device_kind == "unknown"  # weights not on the GPU


def test_multiple_gpus_report_the_selected_index_only() -> None:
    evidence = classify_backend(RADV + IGPU_LINE + _selected("Vulkan1"))
    assert evidence.device_kind == "vulkan"
    assert evidence.selected_description == f"{IGPU} (AMD proprietary driver)"
    assert len(evidence.enumerated) == 2


def test_unprovable_selection_is_unknown() -> None:
    no_lines = classify_backend(RADV)  # enumeration alone proves nothing
    assert no_lines.device_kind == "unknown"
    mismatch = RADV + "whisper_model_load: CPU total size = 1 MB\n"
    mismatch += "whisper_backend_init_gpu: using Vulkan0 backend\n"
    assert classify_backend(mismatch).device_kind == "unknown"
    failed = RADV + _selected("Vulkan0") + "whisper_backend_init_gpu: failed to initialize x\n"
    assert classify_backend(failed).device_kind == "unknown"
    missing = _selected("Vulkan0")  # selected index absent from the enumeration
    assert classify_backend(missing).device_kind == "unknown"


def _payload(text: str) -> dict[str, object]:
    return {"transcription": [{"offsets": {"from": 0, "to": 500}, "text": text}]}


def test_failed_or_empty_run_has_no_metrics() -> None:
    failed = summarize("x", 1, CPU_RUN, _payload("本日は"), 2.0, 10.0, 1024, "本日は")
    assert not failed.valid
    assert failed.rtf is None and failed.cer is None and failed.text_sha256 is None
    empty = summarize("x", 0, CPU_RUN, {}, 2.0, 10.0, 1024, "本日は")
    assert not empty.valid and empty.cer is None


def test_transcript_is_not_in_the_summary() -> None:
    summary = summarize("x", 0, CPU_RUN, _payload("本日は"), 2.0, 10.0, 1024, None)
    assert summary.valid and summary.cer is None  # no reference: CER stays unknown
    assert "本日は" not in repr(summary)


def test_missing_cer_implementation_stays_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    import whisper_cli_compare

    monkeypatch.setattr(whisper_cli_compare, "_cer", lambda _r, _h: None)
    summary = summarize("x", 0, CPU_RUN, _payload("本日は"), 2.0, 10.0, 1024, "本日は")
    assert summary.valid and summary.cer is None


def test_segment_summary_checks_order() -> None:
    first = {"offsets": {"from": 0, "to": 500}, "text": "本日は"}
    second = {"offsets": {"from": 500, "to": 900}, "text": "晴れ"}
    assert segment_summary({"transcription": [first, second]}) == (2, True, "本日は晴れ")
    backwards = {"offsets": {"from": 400, "to": 300}, "text": "晴れ"}
    assert segment_summary({"transcription": [first, backwards]})[1] is False
