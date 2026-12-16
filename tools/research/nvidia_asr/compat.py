"""NVIDIA GPU compatibility rules used by the research probe and wheel audit.

Pure functions only: no CUDA, no model, no network. The rules mirror upstream sources
recorded in ``README.md`` (CUDA binary compatibility, CTranslate2 ``src/cuda/utils.cc`` and
``src/types.cc``, and Utteran's ``utteran.devices._choose_compute_type`` preference order).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Literal

Compatibility = Literal["native", "ptx_jit", "unsupported"]

_ELF = re.compile(r"^ELF file\s+\d+:.*?\bsm_(\d+)a?\b", re.MULTILINE)
_PTX = re.compile(r"^PTX file\s+\d+:.*?\bsm_(\d+)a?\b", re.MULTILINE)

# Copied from utteran.devices._choose_compute_type (c575276) so the research tool reports
# what the current product route would pick without importing GPU-dependent code.
UTTERAN_CUDA_AUTO_PREFERENCE = ("float16", "int8_float16", "int8", "float32", "int8_float32")


def sm_number(cc: tuple[int, int]) -> int:
    """Return the ``sm_XY`` integer for a compute capability (12.0 -> 120)."""
    major, minor = cc
    return major * 10 + minor


def parse_cuobjdump_listing(text: str) -> tuple[set[int], set[int]]:
    """Return (SASS architectures, PTX architectures) from ``cuobjdump -lelf -lptx`` output."""
    return {int(m) for m in _ELF.findall(text)}, {int(m) for m in _PTX.findall(text)}


def binary_compatibility(cc: tuple[int, int], sass: Iterable[int], ptx: Iterable[int]) -> str:
    """Classify whether a fat binary can run kernels on a device of compute capability ``cc``.

    SASS for ``sm_XY`` runs on the same major with minor >= Y. PTX for ``compute_XY`` is
    JIT-compiled by the driver on any device with capability >= XY (first-run delay, cache).
    Arch-specific ``sm_XYa`` targets are treated like plain SASS of the same major/minor;
    this only matters for exact-device matches and is noted in the README.
    """
    major, minor = cc
    device = sm_number(cc)
    if any(arch // 10 == major and arch % 10 <= minor for arch in sass):
        return "native"
    if any(arch <= device for arch in ptx):
        return "ptx_jit"
    return "unsupported"


def ct2_expected_compute_types(cc: tuple[int, int]) -> set[str]:
    """Compute types CTranslate2 should report for a CUDA device (no CT2_CUDA_ALLOW_* overrides).

    int8: CC > 6 or exactly 6.1; float16: CC >= 7 (FP16 tensor cores); bfloat16: CC >= 8.
    """
    major, minor = cc
    int8 = major > 6 or (major == 6 and minor == 1)
    fp16 = major >= 7
    bf16 = major >= 8
    types = {"float32"}
    if fp16:
        types.add("float16")
    if bf16:
        types.add("bfloat16")
    if int8:
        types.update({"int8", "int8_float32"})
        if fp16:
            types.add("int8_float16")
        if bf16:
            types.add("int8_bfloat16")
    return types


def utteran_auto_compute_type(supported: Iterable[str]) -> str | None:
    """Return what Utteran's current CUDA ``compute_type=auto`` would choose."""
    available = set(supported)
    return next((item for item in UTTERAN_CUDA_AUTO_PREFERENCE if item in available), None)
