"""One rule for which effective CTranslate2 compute type satisfies a requested one (#128).

CTranslate2 reports the compute type a model replica *actually* runs with. For the generic
request ``int8`` the pinned CTranslate2 4.8.1 (docs/quantization.md, "Supported types")
concretises the precision of the non-quantized layers itself: the replica then reports a
specific ``int8_*`` type. Observed on hardware (H6-C, 0.1.78): CUDA compute capability 6.1
supports ``float32``/``int8``/``int8_float32`` and a requested ``int8`` loads as
``int8_float32``; on CPU a requested ``int8`` loads as ``int8_float32`` as well.

Accepted, and nothing else (fail closed):

* the requested type itself;
* CPU ``int8`` -> ``int8_float32`` (the earlier documented CPU alias, kept unchanged);
* CUDA ``int8`` -> ``int8_float32`` or ``int8_float16``, but only when that concrete type is
  in the compute types the same runtime reports as supported for the same GPU ordinal.
  Unknown support accepts no concretisation.

An explicitly requested concrete type (``int8_float16``, ``float32``...) must come back
unchanged; a non-quantized type (``float32``/``float16``) never satisfies ``int8``. Device,
ordinal and GPU identity are checked elsewhere and are not relaxed by this rule.

Imports nothing heavy: used by the backend load check and by the B4 smoke compute check.
"""

from __future__ import annotations

from collections.abc import Collection

_CPU_INT8 = frozenset({"int8", "int8_float32"})
_CUDA_INT8_CONCRETE = frozenset({"int8_float32", "int8_float16"})


def accepted_compute_types(
    device: str, requested: str, supported: Collection[str] | None
) -> frozenset[str]:
    """Return the effective compute types that satisfy ``requested`` on ``device``.

    ``supported`` is what CTranslate2 reports for this device (``get_supported_compute_types``),
    ``None`` when it is not known. It is only consulted for the CUDA ``int8`` concretisation.
    """
    if device == "cpu" and requested == "int8":
        return _CPU_INT8
    if device == "cuda" and requested == "int8" and supported is not None:
        return frozenset({"int8"}) | (_CUDA_INT8_CONCRETE & frozenset(supported))
    return frozenset({requested})


def compute_type_accepted(
    device: str, requested: str, observed: object, supported: Collection[str] | None
) -> bool:
    """True when the observed replica compute type satisfies the request (see module doc)."""
    return isinstance(observed, str) and observed in accepted_compute_types(
        device, requested, supported
    )
