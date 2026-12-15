"""H2C-ADD-02: CUDA ordinal identity attestation and honest multi-GPU labels.

Everything here is synthetic: fake NVML/CUDA lookups, fake ctranslate2/torch modules and
runtime-assembled UUID strings. No real GPU, driver or user value is involved.
"""

from __future__ import annotations

import json
import sys
import types
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pytest

from utteran import _device_probe as probe_module
from utteran import devices as device_module
from utteran.capabilities import nvml
from utteran.devices import (
    CTranslate2Report,
    OptionalRuntimeReport,
    TorchReport,
    VulkanReport,
    select_faster_whisper_device,
)
from utteran_gui.environment import derive_options

GIB = 2**30
_PREFIX = "GPU" + "-"
UUID_A = _PREFIX + "aaaaaaaa-0000-1111-2222-333333333333"
UUID_B = _PREFIX + "bbbbbbbb-0000-1111-2222-333333333333"
PCI_BUS = "0000" + "0000:01:00.0"


def _install_nvml(
    monkeypatch: pytest.MonkeyPatch,
    gpus: list[nvml.NvmlGpu] | None,
    ordinals: dict[int, str | None],
) -> None:
    snap = (
        None
        if gpus is None
        else nvml.NvmlSnapshot("999.99", 12000, tuple(sorted(gpus, key=lambda g: g.uuid)))
    )
    monkeypatch.setattr(nvml, "snapshot", lambda lib=None: snap)
    monkeypatch.setattr(nvml, "cuda_ordinal_uuid", lambda ordinal, lib=None: ordinals.get(ordinal))


def _inverted(monkeypatch: pytest.MonkeyPatch) -> None:
    # The snapshot lists A (1050) then B (1070 Ti); CUDA's FASTEST_FIRST ordinal 0 is B.
    _install_nvml(
        monkeypatch,
        [
            nvml.NvmlGpu(UUID_A, "GeForce GTX 1050", 2 * GIB),
            nvml.NvmlGpu(UUID_B, "GTX 1070 Ti", 8 * GIB),
        ],
        {0: UUID_B, 1: UUID_A},
    )


def _install_fake_ctranslate2(monkeypatch: pytest.MonkeyPatch, count: int) -> None:
    module = types.ModuleType("ctranslate2")
    module.__version__ = "4.9.9"  # type: ignore[attr-defined]
    module.get_cuda_device_count = lambda: count  # type: ignore[attr-defined]
    module.get_supported_compute_types = (  # type: ignore[attr-defined]
        lambda device, index=0: {"float16", "int8"}
    )
    monkeypatch.setitem(sys.modules, "ctranslate2", module)


class _Tensor:
    def __init__(self, value: float) -> None:
        self.value = value

    def __add__(self, other: float) -> _Tensor:
        return _Tensor(self.value + other)

    def cpu(self) -> _Tensor:
        return self

    def item(self) -> float:
        return self.value


def _install_fake_torch(monkeypatch: pytest.MonkeyPatch, names: list[str]) -> None:
    module = types.ModuleType("torch")
    module.__version__ = "2.9.9"  # type: ignore[attr-defined]

    class _Cuda:
        @staticmethod
        def is_available() -> bool:
            return True

        @staticmethod
        def device_count() -> int:
            return len(names)

        @staticmethod
        def get_device_properties(index: int) -> Any:
            return types.SimpleNamespace(name=names[index], total_memory=1 * GIB)

        @staticmethod
        def get_device_name(index: int) -> str:
            return names[index]

        @staticmethod
        def synchronize(index: int) -> None:
            return None

    module.cuda = _Cuda()  # type: ignore[attr-defined]
    module.ones = lambda size, device=None: _Tensor(1.0)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "torch", module)


def _ct2_report(monkeypatch: pytest.MonkeyPatch, count: int) -> CTranslate2Report:
    """Run the real probe-child functions in-process and combine like the parent does."""
    _install_fake_ctranslate2(monkeypatch, count)
    count_result = json.loads(json.dumps(probe_module._ctranslate2_cuda_count()))
    cpu_run = device_module._ProbeRun(
        device_module.ProbeOutcome("ctranslate2_cpu", "x", "completed", 0.1),
        {"version": "4.9.9", "compute_types": ["int8"]},
    )
    count_run = device_module._ProbeRun(
        device_module.ProbeOutcome("ctranslate2_cuda_count", "x", "completed", 0.1), count_result
    )
    cuda_runs = [
        device_module._ProbeRun(
            device_module.ProbeOutcome("ctranslate2_cuda", "x", "completed", 0.1),
            json.loads(json.dumps(probe_module._ctranslate2_cuda(index))),
        )
        for index in range(count)
    ]
    # nvidia-smi rows (PCI order) must not be used for a multi-GPU label.
    metadata = {0: ("GeForce GTX 1050", 2 * GIB), 1: ("GTX 1070 Ti", 8 * GIB)}
    return device_module._combine_ctranslate2(True, cpu_run, count_run, cuda_runs, metadata)


def _torch_report(monkeypatch: pytest.MonkeyPatch, names: list[str]) -> TorchReport:
    _install_fake_torch(monkeypatch, names)
    result = json.loads(json.dumps(probe_module._torch("cuda")))
    run = device_module._ProbeRun(
        device_module.ProbeOutcome("torch_cuda", "x", "completed", 0.1), result
    )
    xpu = device_module._ProbeRun(
        device_module.ProbeOutcome("torch_xpu", "x", "completed", 0.1),
        {"version": "2.9.9", "devices": []},
    )
    return device_module._combine_torch(True, run, xpu)


# ---------------------------------------------------------------- attestation


def test_order_inversion_labels_ct2_and_torch_by_attested_uuid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _inverted(monkeypatch)
    ct2 = _ct2_report(monkeypatch, 2)
    assert [(d.index, d.name, d.memory_bytes, d.identity_verified) for d in ct2.cuda_devices] == [
        (0, "GTX 1070 Ti", 8 * GIB, True),
        (1, "GeForce GTX 1050", 2 * GIB, True),
    ]
    torch = _torch_report(monkeypatch, ["torch-name-0", "torch-name-1"])
    assert [(d.index, d.name, d.memory_bytes, d.identity_verified) for d in torch.cuda_devices] == [
        (0, "GTX 1070 Ti", 8 * GIB, True),
        (1, "GeForce GTX 1050", 2 * GIB, True),
    ]


def test_same_name_gpus_stay_distinct_with_per_uuid_memory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_nvml(
        monkeypatch,
        [nvml.NvmlGpu(UUID_A, "RTX Same", 12 * GIB), nvml.NvmlGpu(UUID_B, "RTX Same", 8 * GIB)],
        {0: UUID_B, 1: UUID_A},
    )
    ct2 = _ct2_report(monkeypatch, 2)
    assert [(d.name, d.memory_bytes) for d in ct2.cuda_devices] == [
        ("RTX Same", 8 * GIB),
        ("RTX Same", 12 * GIB),
    ]
    assert all(d.identity_verified for d in ct2.cuda_devices)


@pytest.mark.parametrize(
    ("gpus", "ordinals"),
    [
        (None, {0: UUID_B, 1: UUID_A}),  # NVML unavailable
        ([nvml.NvmlGpu(UUID_A, "A", GIB), nvml.NvmlGpu(UUID_B, "B", GIB)], {0: UUID_B, 1: None}),
        ([nvml.NvmlGpu(UUID_A, "A", GIB), nvml.NvmlGpu(UUID_B, "B", GIB)], {0: UUID_A, 1: UUID_A}),
        ([nvml.NvmlGpu(UUID_A, "A", GIB)], {0: UUID_A, 1: UUID_B}),  # B missing in snapshot
        ([nvml.NvmlGpu(UUID_A, "A", GIB), nvml.NvmlGpu(UUID_A, "A2", GIB)], {0: UUID_A, 1: UUID_B}),
    ],
    ids=["no-nvml", "uuid-none", "duplicate-ordinal-uuid", "missing-uuid", "duplicate-snapshot"],
)
def test_unverifiable_identity_keeps_conservative_unknown_labels(
    monkeypatch: pytest.MonkeyPatch,
    gpus: list[nvml.NvmlGpu] | None,
    ordinals: dict[int, str | None],
) -> None:
    _install_nvml(monkeypatch, gpus, ordinals)
    ct2 = _ct2_report(monkeypatch, 2)
    assert [(d.name, d.memory_bytes, d.identity_verified) for d in ct2.cuda_devices] == [
        ("NVIDIA CUDA 0", None, False),
        ("NVIDIA CUDA 1", None, False),
    ]
    torch = _torch_report(monkeypatch, ["torch-name-0", "torch-name-1"])
    # torch names its own ordinals in its own process; it is just not attested.
    assert [(d.name, d.identity_verified) for d in torch.cuda_devices] == [
        ("torch-name-0", False),
        ("torch-name-1", False),
    ]


def test_attestation_failure_raising_is_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(lib: object = None) -> None:
        raise OSError("synthetic")

    monkeypatch.setattr(nvml, "snapshot", boom)
    assert device_module.attest_cuda_identities(2) is None
    assert device_module.attest_cuda_identities(0) is None


# ---------------------------------------------------------------- selection


def test_explicit_and_auto_selection_keep_ordinals(monkeypatch: pytest.MonkeyPatch) -> None:
    _inverted(monkeypatch)
    ct2 = _ct2_report(monkeypatch, 2)
    assert select_faster_whisper_device("cuda:1", "auto", report=ct2).device_index == 1
    assert select_faster_whisper_device("cuda:0", "auto", report=ct2).device_index == 0
    assert select_faster_whisper_device("auto", "auto", report=ct2).device_index == 0
    first_unusable = CTranslate2Report(
        True,
        "x",
        ("int8",),
        2,
        (
            device_module.AcceleratorDevice(0, "NVIDIA CUDA 0", None, ("float16",), False),
            device_module.AcceleratorDevice(1, "NVIDIA CUDA 1", None, ("float16",), True),
        ),
    )
    assert select_faster_whisper_device("auto", "auto", report=first_unusable).device_index == 1


def test_gui_options_use_verified_names_and_unchanged_ordinals(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_nvml(
        monkeypatch,
        [nvml.NvmlGpu(UUID_A, "RTX Same", 12 * GIB), nvml.NvmlGpu(UUID_B, "RTX Same", 8 * GIB)],
        {0: UUID_B, 1: UUID_A},
    )
    ct2 = _ct2_report(monkeypatch, 2)
    torch = _torch_report(monkeypatch, ["t0", "t1"])
    payload = json.loads(
        json.dumps(
            {
                "backends": {"faster-whisper": True, "pyannote": True},
                "ctranslate2": asdict(ct2),
                "pytorch": asdict(torch),
            }
        )
    )
    models = [
        {"backend": "faster-whisper", "model_id": "m", "key": "k", "installed": True},
        {"backend": "pyannote", "model_id": "p", "key": "pk", "installed": True},
    ]
    options = derive_options(payload, models, {})
    asr = next(item for item in options["asr"] if item["id"] == "faster-whisper")  # type: ignore[attr-defined]
    ids = [device["id"] for device in asr["devices"]]
    labels = [device["label"] for device in asr["devices"]]
    assert ids == ["cpu", "cuda:0", "cuda:1"]
    assert len(set(labels)) == 3  # same-name GPUs are not collapsed into one label
    assert all("RTX Same" in label for label in labels[1:])
    diar = options["diarization"][0]  # type: ignore[index]
    assert [device["id"] for device in diar["devices"]] == ["cpu", "cuda:0", "cuda:1"]


# ---------------------------------------------------------------- cache key


@pytest.mark.parametrize(
    "variable",
    [
        "CUDA_VISIBLE_DEVICES",
        "CUDA_DEVICE_ORDER",
        "GGML_VK_VISIBLE_DEVICES",
        "ZE_AFFINITY_MASK",
        "ONEAPI_DEVICE_SELECTOR",
    ],
)
def test_visibility_and_order_env_change_the_probe_cache_key(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, variable: str
) -> None:
    monkeypatch.delenv(variable, raising=False)
    unset = device_module.device_probe_fingerprint()
    monkeypatch.setenv(variable, "1")
    one = device_module.device_probe_fingerprint()
    monkeypatch.setenv(variable, "0,1")
    both = device_module.device_probe_fingerprint()
    assert len({unset, one, both}) == 3

    reports = device_module._IsolatedReports(
        CTranslate2Report(True, "test", ("int8",), 0, ()),
        TorchReport(True, "test", False, ()),
        OptionalRuntimeReport(True, ()),
        OptionalRuntimeReport(True, ()),
        VulkanReport(False, "missing", False, None, "missing"),
        (device_module.ProbeOutcome("torch_xpu", "PyTorch XPU", "completed", 0.2),),
    )
    path = tmp_path / "devices.json"
    device_module._save_probe_cache(path, one, reports)
    assert device_module._load_probe_cache(path, one) is not None
    assert device_module._load_probe_cache(path, both) is None  # no stale ordinal reuse


def test_nvml_presence_changes_the_probe_cache_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(device_module, "_nvml_attestation_present", lambda: False)
    absent = device_module.device_probe_fingerprint()
    monkeypatch.setattr(device_module, "_nvml_attestation_present", lambda: True)
    assert device_module.device_probe_fingerprint() != absent


# ---------------------------------------------------------------- Vulkan


class _Completed:
    def __init__(self, stdout: str) -> None:
        self.returncode = 0
        self.stdout = stdout
        self.stderr = ""


class _Runner:
    def __init__(self, stdout: str) -> None:
        self.stdout = stdout

    def run(self, command: list[str], **_kwargs: object) -> _Completed:
        return _Completed(self.stdout)


def _vulkan(monkeypatch: pytest.MonkeyPatch, stdout: str) -> tuple[bool, str | None, int]:
    from utteran import native

    monkeypatch.setattr(
        "shutil.which", lambda name: "/usr/bin/vulkaninfo" if "vulkaninfo" in name else None
    )
    check, device, count = native.probe_vulkan_runtime_devices(_Runner(stdout))  # type: ignore[arg-type]
    legacy_check, legacy_device = native.probe_vulkan_runtime(_Runner(stdout))  # type: ignore[arg-type]
    assert (legacy_check.available, legacy_device) == (check.available, device)
    return check.available, device, count


def test_two_vulkan_devices_never_claim_a_specific_gpu(monkeypatch: pytest.MonkeyPatch) -> None:
    available, device, count = _vulkan(
        monkeypatch,
        "GPU0:\n\tdeviceName = Synthetic Arc\nGPU1:\n\tdeviceName        = Synthetic Iris\n",
    )
    assert available is True and count == 2
    assert device is not None
    assert "Synthetic" not in device and "個体未確認" in device


def test_single_vulkan_device_is_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _vulkan(monkeypatch, "deviceName        = Synthetic Arc\nother = 1\n") == (
        True,
        "Synthetic Arc",
        1,
    )


def test_vulkan_type_precedes_name_and_software_device_is_not_counted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Real vulkaninfo --summary order: deviceType comes before deviceName in each block.
    listing = (
        "Devices:\n========\n"
        "GPU0:\n\tapiVersion = 1.3\n\tdeviceType = PHYSICAL_DEVICE_TYPE_DISCRETE_GPU\n"
        "\tdeviceName = Synthetic Discrete\n"
        "GPU1:\n\tapiVersion = 1.3\n\tdeviceType = PHYSICAL_DEVICE_TYPE_CPU\n"
        "\tdeviceName = llvmpipe (synthetic)\n"
    )
    assert _vulkan(monkeypatch, listing) == (True, "Synthetic Discrete", 1)
    software_only = "GPU0:\n\tdeviceType = PHYSICAL_DEVICE_TYPE_CPU\n\tdeviceName = llvmpipe\n"
    assert _vulkan(monkeypatch, software_only) == (True, "llvmpipe", 0)
    nameless = "GPU0:\n\tdeviceType = PHYSICAL_DEVICE_TYPE_DISCRETE_GPU\n"
    assert _vulkan(monkeypatch, nameless)[1:] == (None, None)


def test_vulkan_report_carries_count_and_unverified_identity() -> None:
    run = device_module._ProbeRun(
        device_module.ProbeOutcome("vulkan", "x", "completed", 0.1),
        {
            "build_available": True,
            "runtime_available": True,
            "runtime_device": "Vulkan GPU 0 (個体未確認)",
            "runtime_device_count": 2,
        },
    )
    report = device_module._vulkan_report(run)
    assert report.runtime_device_count == 2
    assert report.runtime_device_unambiguous is False
    single = device_module._vulkan_report(
        device_module._ProbeRun(
            run.outcome,
            {"runtime_available": True, "runtime_device": "Arc", "runtime_device_count": 1},
        )
    )
    assert single.runtime_device_unambiguous is True


# ---------------------------------------------------------------- privacy


def test_no_uuid_or_pci_value_reaches_payloads_or_cache(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _inverted(monkeypatch)
    _install_fake_ctranslate2(monkeypatch, 2)
    child_ct2 = json.dumps(probe_module._ctranslate2_cuda_count())
    ct2 = _ct2_report(monkeypatch, 2)
    _install_fake_torch(monkeypatch, ["t0", "t1"])
    child_torch = json.dumps(probe_module._torch("cuda"))
    torch = _torch_report(monkeypatch, ["t0", "t1"])
    reports = device_module._IsolatedReports(
        ct2,
        torch,
        OptionalRuntimeReport(True, ()),
        OptionalRuntimeReport(True, ()),
        VulkanReport(False, "missing", False, None, "missing"),
        (device_module.ProbeOutcome("torch_xpu", "PyTorch XPU", "completed", 0.2),),
    )
    path = tmp_path / "devices.json"
    device_module._save_probe_cache(path, "fp", reports)
    loaded = device_module._load_probe_cache(path, "fp")
    assert loaded is not None
    assert loaded.ctranslate2.cuda_devices[0].identity_verified is True
    blobs = [
        child_ct2,
        child_torch,
        json.dumps(asdict(ct2)),
        json.dumps(asdict(torch)),
        path.read_text(encoding="utf-8"),
    ]
    for blob in blobs:
        assert _PREFIX not in blob
        assert "aaaaaaaa" not in blob and "bbbbbbbb" not in blob
        assert PCI_BUS not in blob
