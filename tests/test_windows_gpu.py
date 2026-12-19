from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from utteran.capabilities import windows_gpu

NAME = "Intel Synthetic GPU"
ADAPTER = (NAME, "PCI\\VEN_8086&DEV_1234&SUBSYS_00000000&REV_01\\instance", "1.0")
LUID = "1234567800000000"


def record(**changes):
    values = dict(
        name=NAME,
        vendor=0x8086,
        device=0x1234,
        subsystem=0,
        revision=1,
        luid=LUID,
        software=False,
    )
    values.update(changes)
    return windows_gpu.AdapterIdentity(**values)


@pytest.mark.parametrize(
    "case", ["name", "vendor", "device", "subsystem", "revision", "luid", "software", "duplicate"]
)
def test_dxgi_requires_exact_os_name_pci_and_unique_nonzero_luid(monkeypatch, case):
    changes = {
        "name": {"name": NAME + " other"},
        "vendor": {"vendor": 0x9999},
        "device": {"device": 0x9999},
        "subsystem": {"subsystem": 1},
        "revision": {"revision": 2},
        "luid": {"luid": "0" * 16},
        "software": {"software": True},
        "duplicate": {},
    }[case]
    values = dict(
        name=NAME, vendor=0x8086, device=0x1234, subsystem=0, revision=1, luid=LUID, software=False
    )
    values.update(changes)
    rows = (windows_gpu.AdapterIdentity(**values),)
    if case == "duplicate":
        rows *= 2
    monkeypatch.setattr(windows_gpu, "_dxgi_adapters", lambda: rows)
    assert windows_gpu.windows_adapter_luids(ADAPTER) == ()


def test_openvino_alias_requires_luid_match_not_name_similarity(monkeypatch):
    monkeypatch.setattr(windows_gpu, "_dxgi_adapters", lambda: (record(),))
    properties = {"DEVICE_LUID": LUID, "FULL_DEVICE_NAME": NAME + " (iGPU)"}
    core = SimpleNamespace(available_devices=["CPU", "GPU", "NPU"])
    core.get_property = lambda device, key: properties[key]
    monkeypatch.setitem(sys.modules, "openvino", SimpleNamespace(Core=lambda: core))
    assert windows_gpu.openvino_gpu_identity(ADAPTER) == (NAME + " (iGPU)", LUID)
    properties["DEVICE_LUID"] = "a" * 16
    properties["FULL_DEVICE_NAME"] = NAME
    assert windows_gpu.openvino_gpu_identity(ADAPTER) is None
    properties["DEVICE_LUID"] = LUID
    core.available_devices = ["GPU.0", "GPU.1"]
    assert windows_gpu.openvino_gpu_identity(ADAPTER) is None


def test_unavailable_dxgi_or_openvino_stays_unverified(monkeypatch):
    monkeypatch.setattr(windows_gpu, "_dxgi_adapters", lambda: ())
    assert windows_gpu.openvino_gpu_identity(ADAPTER) is None
    monkeypatch.setattr(windows_gpu, "_dxgi_adapters", lambda: (record(),))
    monkeypatch.setitem(sys.modules, "openvino", None)
    assert windows_gpu.openvino_gpu_identity(ADAPTER) is None


def test_openvino_matches_one_exact_luid_among_logical_instances(monkeypatch):
    monkeypatch.setattr(windows_gpu, "_dxgi_adapters", lambda: (record(), record(luid="a" * 16)))
    properties = {"DEVICE_LUID": LUID, "FULL_DEVICE_NAME": NAME + " (iGPU)"}
    core = SimpleNamespace(available_devices=["GPU"])
    core.get_property = lambda device, key: properties[key]
    monkeypatch.setitem(sys.modules, "openvino", SimpleNamespace(Core=lambda: core))
    assert windows_gpu.openvino_gpu_identity(ADAPTER) == (NAME + " (iGPU)", LUID)
