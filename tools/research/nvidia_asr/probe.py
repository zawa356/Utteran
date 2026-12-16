"""Minimal read-only NVIDIA/CTranslate2 probe for the #113 research.

Reports, per CUDA ordinal, the physical GPU joined by UUID (name, compute capability, VRAM;
unknown when it cannot be proven), the CTranslate2 build,
the compute types CTranslate2 actually exposes, what upstream rules predict, and what
Utteran's current ``compute_type=auto`` would choose. Loads no model and writes nothing
except the optional JSON. On a machine without an NVIDIA driver it reports ``NOT_RUN``.

Usage (inside the CUDA profile venv, e.g. ``uv run --extra cuda``)::

    python -m tools.research.nvidia_asr.probe [--json probe.json]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from tools.research.nvidia_asr.common import (
    SMI_IDENTITY_FIELDS,
    host_identity,
    match_identity,
    nvidia_smi_query,
)
from tools.research.nvidia_asr.compat import (
    ct2_expected_compute_types,
    utteran_auto_compute_type,
)


def _ct2_snapshot() -> dict[str, Any] | None:
    try:
        import ctranslate2
    except Exception as exc:  # report, never raise: this is a probe
        return {"import_error": type(exc).__name__}
    snapshot: dict[str, Any] = {"version": ctranslate2.__version__, "devices": []}
    try:
        count = int(ctranslate2.get_cuda_device_count())
    except Exception as exc:
        snapshot["cuda_error"] = type(exc).__name__
        return snapshot
    snapshot["cuda_device_count"] = count
    for index in range(count):
        try:
            types = sorted(ctranslate2.get_supported_compute_types("cuda", index))
            snapshot["devices"].append({"index": index, "compute_types": types})
        except Exception as exc:
            snapshot["devices"].append({"index": index, "error": type(exc).__name__})
    return snapshot


def _ordinal_uuids(count: int) -> dict[int, str | None]:
    try:
        from utteran.capabilities.nvml import cuda_ordinal_uuid
    except Exception:
        return dict.fromkeys(range(count))
    return {index: cuda_ordinal_uuid(index) for index in range(count)}


def build_report(
    nvidia_smi: list[list[str]] | None,
    ct2: dict[str, Any] | None,
    ordinal_uuids: dict[int, str | None] | None = None,
) -> dict[str, Any]:
    """Combine raw observations into a JSON-serializable report (pure, testable).

    ``nvidia_smi`` rows use :data:`SMI_IDENTITY_FIELDS` (UUID first). Each CTranslate2 CUDA
    ordinal is joined to a physical GPU only through its driver-API UUID; an ordinal that
    cannot be joined reports name/capability/VRAM as unknown. UUIDs are not emitted.
    """
    report: dict[str, Any] = {"host": host_identity(), "ctranslate2": ct2}
    if not nvidia_smi:
        report["status"] = "NOT_RUN"
        report["reason"] = "nvidia-smi unavailable: no NVIDIA driver/GPU on this host"
        return report
    report["nvidia_smi_gpu_count"] = len(nvidia_smi)
    report["cuda_visible_devices_set"] = "CUDA_VISIBLE_DEVICES" in os.environ
    ordinals = []
    for device in (ct2 or {}).get("devices", []):
        index = int(device["index"])
        identity = match_identity((ordinal_uuids or {}).get(index), nvidia_smi)
        entry: dict[str, Any] = {"cuda_ordinal": index, **identity.public()}
        observed = device.get("compute_types")
        if observed is not None:
            entry["ct2_observed_compute_types"] = observed
            entry["utteran_auto_compute_type"] = utteran_auto_compute_type(observed)
        if identity.compute_cap is not None:
            expected = ct2_expected_compute_types(identity.compute_cap)
            entry["ct2_expected_compute_types"] = sorted(expected)
            if observed is not None:
                entry["ct2_matches_upstream_rules"] = set(observed) == expected
        ordinals.append(entry)
    report["cuda_ordinals"] = ordinals
    verified = bool(ordinals) and all(item["identity"] == "verified" for item in ordinals)
    report["status"] = "OBSERVED" if verified else "UNVERIFIED"
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", type=Path)
    args = parser.parse_args(argv)
    ct2 = _ct2_snapshot()
    count = int((ct2 or {}).get("cuda_device_count", 0) or 0)
    report = build_report(nvidia_smi_query(SMI_IDENTITY_FIELDS), ct2, _ordinal_uuids(count))
    text = json.dumps(report, indent=2, ensure_ascii=False)
    print(text)
    if args.json:
        args.json.write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
