"""Explicit native-child GPU identity checks; never imported by GUI startup.

OpenVINO may append a device-type suffix to its name. Bind that exact runtime
name to the OS adapter through DXGI's LUID, PCI IDs and exact OS description.
No name substring, ordinal alone, or missing/zero identity establishes a match.
"""

from __future__ import annotations

import ctypes
import re
import sys
import uuid
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class AdapterIdentity:
    name: str
    vendor: int
    device: int
    subsystem: int
    revision: int
    luid: str
    software: bool


def _dxgi_adapters() -> tuple[AdapterIdentity, ...]:
    if sys.platform != "win32":
        return ()

    class Luid(ctypes.Structure):
        _fields_ = [("low", ctypes.c_uint32), ("high", ctypes.c_uint32)]

    class Description(ctypes.Structure):
        _fields_ = [
            ("name", ctypes.c_wchar * 128),
            ("vendor", ctypes.c_uint32),
            ("device", ctypes.c_uint32),
            ("subsystem", ctypes.c_uint32),
            ("revision", ctypes.c_uint32),
            ("video_memory", ctypes.c_size_t),
            ("system_memory", ctypes.c_size_t),
            ("shared_memory", ctypes.c_size_t),
            ("luid", Luid),
            ("flags", ctypes.c_uint32),
        ]

    def method(pointer: Any, index: int, result: Any, *args: Any) -> Any:
        table = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))
        return ctypes.WINFUNCTYPE(result, ctypes.c_void_p, *args)(table.contents[index])

    factory = ctypes.c_void_p()
    try:
        dxgi = ctypes.WinDLL("dxgi")
        create = dxgi.CreateDXGIFactory1
        create.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        create.restype = ctypes.c_int32
        # IID_IDXGIFactory1, with the GUID's Windows in-memory byte order.
        iid = (ctypes.c_ubyte * 16).from_buffer_copy(
            uuid.UUID("770aae78-f26f-4dba-a829-253c83d1b387").bytes_le
        )
        if create(ctypes.byref(iid), ctypes.byref(factory)) != 0 or not factory.value:
            return ()
        enumerate_adapter = method(
            factory, 12, ctypes.c_int32, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)
        )
        adapters: list[AdapterIdentity] = []
        for index in range(32):
            adapter = ctypes.c_void_p()
            status = enumerate_adapter(factory, index, ctypes.byref(adapter))
            if status & 0xFFFFFFFF == 0x887A0002:  # DXGI_ERROR_NOT_FOUND
                return tuple(adapters)
            if status != 0 or not adapter.value:
                return ()
            try:
                description = Description()
                get_description = method(adapter, 10, ctypes.c_int32, ctypes.POINTER(Description))
                if get_description(adapter, ctypes.byref(description)) != 0:
                    return ()
                luid = description.luid
                adapters.append(
                    AdapterIdentity(
                        description.name,
                        description.vendor,
                        description.device,
                        description.subsystem,
                        description.revision,
                        (luid.low.to_bytes(4, "little") + luid.high.to_bytes(4, "little")).hex(),
                        bool(description.flags & 2),  # DXGI_ADAPTER_FLAG_SOFTWARE
                    )
                )
            finally:
                method(adapter, 2, ctypes.c_uint32)(adapter)  # IUnknown::Release
        return ()  # never accept a truncated inventory
    except (AttributeError, OSError, ValueError, TypeError, ctypes.ArgumentError):
        return ()
    finally:
        if factory.value:
            method(factory, 2, ctypes.c_uint32)(factory)


def windows_adapter_luids(adapter: tuple[str, str, str]) -> tuple[str, ...]:
    # A single physical PCI adapter may expose several logical DXGI instances.
    # Only exact OS name + all PCI identity fields may contribute their LUIDs;
    # the runtime must then select exactly one of those nonzero identities.
    pci = re.match(
        r"PCI\\VEN_([0-9A-F]{4})&DEV_([0-9A-F]{4})&SUBSYS_([0-9A-F]{8})&REV_([0-9A-F]{2})(?:&|\\)",
        adapter[1],
        re.I,
    )
    if pci is None:
        return ()
    rows = [
        row
        for row in _dxgi_adapters()
        if not row.software
        and row.name.strip().casefold() == adapter[0].strip().casefold()
        and (row.vendor, row.device, row.subsystem, row.revision)
        == tuple(int(pci[i], 16) for i in range(1, 5))
    ]
    luids = tuple(row.luid for row in rows)
    if (
        not luids
        or len(set(luids)) != len(luids)
        or any(not re.fullmatch(r"[0-9a-f]{16}", luid) or luid == "0" * 16 for luid in luids)
    ):
        return ()
    return luids


def openvino_gpu_identity(adapter: tuple[str, str, str]) -> tuple[str, str] | None:
    luids = windows_adapter_luids(adapter)
    if not luids:
        return None
    try:
        import openvino

        core = openvino.Core()
        devices = [d for d in core.available_devices if d == "GPU" or d.startswith("GPU.")]
        if len(devices) != 1:
            return None
        luid = str(core.get_property(devices[0], "DEVICE_LUID"))
        if luid not in luids:
            return None
        name = core.get_property(devices[0], "FULL_DEVICE_NAME")
        if isinstance(name, str) and 0 < len(name) <= 256 and not any(c in name for c in "\0\r\n"):
            return name, luid
    except Exception:
        return None
    return None
