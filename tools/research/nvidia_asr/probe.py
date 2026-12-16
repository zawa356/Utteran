"""Minimal read-only NVIDIA/CTranslate2 probe for the #113 research.

Reports per-GPU identity (name, compute capability, VRAM, driver), the CTranslate2 build,
the compute types CTranslate2 actually exposes, what upstream rules predict, and what
Utteran's current ``compute_type=auto`` would choose. Loads no model and writes nothing
except the optional JSON. On a machine without an NVIDIA driver it reports ``NOT_RUN``.

Usage (inside the CUDA profile venv, e.g. ``uv run --extra cuda``)::

    python -m tools.research.nvidia_asr.probe [--json probe.json]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from tools.research.nvidia_asr.common import host_identity, nvidia_smi_query
from tools.research.nvidia_asr.compat import (
    ct2_expected_compute_types,
    utteran_auto_compute_type,
)

SMI_FIELDS = ("index", "name", "compute_cap", "memory.total", "driver_version", "pci.bus_id")


def _ct2_snapshot() -> dict[str, Any] | None:
    try:
        import ctranslate2
    except Exception as exc:  # report, never raise: this is a probe
        return {"import_error": type(exc).__name__}
    snapshot: dict[str, Any] = {"version": ctranslate2.__version__, "devices": []}
    try:
        count = int(ctranslate2.get_cuda_device_count())
    except Exception as exc:
        snapshot["cuda_error"] = f"{type(exc).__name__}: {exc}"
        return snapshot
    snapshot["cuda_device_count"] = count
    for index in range(count):
        try:
            types = sorted(ctranslate2.get_supported_compute_types("cuda", index))
            snapshot["devices"].append({"index": index, "compute_types": types})
        except Exception as exc:
            snapshot["devices"].append({"index": index, "error": f"{type(exc).__name__}: {exc}"})
    return snapshot


def build_report(nvidia_smi: list[list[str]] | None, ct2: dict[str, Any] | None) -> dict[str, Any]:
    """Combine raw observations into a JSON-serializable report (pure, testable)."""
    report: dict[str, Any] = {"host": host_identity(), "ctranslate2": ct2}
    if not nvidia_smi:
        report["status"] = "NOT_RUN"
        report["reason"] = "nvidia-smi unavailable: no NVIDIA driver/GPU on this host"
        return report
    ct2_devices = {d["index"]: d for d in (ct2 or {}).get("devices", []) if "index" in d}
    gpus = []
    for row in nvidia_smi:
        info = dict(zip(SMI_FIELDS, row, strict=False))
        index = int(info["index"])
        major, _, minor = info.get("compute_cap", "").partition(".")
        gpu: dict[str, Any] = {**info, "memory_total_mib": int(info.get("memory.total", 0) or 0)}
        gpu.pop("memory.total", None)
        if major.isdigit() and minor.isdigit():
            cc = (int(major), int(minor))
            expected = ct2_expected_compute_types(cc)
            gpu["ct2_expected_compute_types"] = sorted(expected)
            # NOTE: CUDA ordinals in CTranslate2 follow CUDA_DEVICE_ORDER; nvidia-smi uses PCI
            # order. Set CUDA_DEVICE_ORDER=PCI_BUS_ID before running so they line up.
            observed = ct2_devices.get(index, {}).get("compute_types")
            if observed is not None:
                gpu["ct2_observed_compute_types"] = observed
                gpu["ct2_matches_upstream_rules"] = set(observed) == expected
                gpu["utteran_auto_compute_type"] = utteran_auto_compute_type(observed)
        gpus.append(gpu)
    report["gpus"] = gpus
    report["status"] = "OBSERVED"
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", type=Path)
    args = parser.parse_args(argv)
    report = build_report(nvidia_smi_query(SMI_FIELDS), _ct2_snapshot())
    text = json.dumps(report, indent=2, ensure_ascii=False)
    print(text)
    if args.json:
        args.json.write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
