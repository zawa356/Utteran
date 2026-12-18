"""Explicit ONNX Runtime execution-provider selection for the F research adapter (#63/#112).

Research only: not imported by any product path and not registered in the diarization registry.

Rules this module enforces (fail closed):

* Only the providers in :data:`PROVIDERS` can be requested, by a short name. The session gets
  exactly one provider entry (the requested one, with its options); the CPU EP is never added
  next to a GPU EP by this code.
* A provider that ``get_available_providers()`` does not list is refused before any session is
  created. Being listed proves only that the installed package was built with it, not that a
  device exists or that inference runs there.
* For every non-CPU provider the session config ``session.disable_cpu_ep_fallback = "1"`` is
  set, so ORT fails session creation instead of silently assigning unsupported nodes to the
  CPU EP (documented in ``onnxruntime_session_options_config_keys.h``, ORT v1.32.0).
* After creation, a probe run with ORT profiling enabled attributes every executed node to an
  EP. Any node outside the requested EP, or no attributable node at all, is refused. This is
  EP-level operator placement; it does not identify the physical device, so
  :attr:`ProviderEvidence.device_identity` stays ``"unverified"`` for non-CPU providers.

``onnxruntime`` is imported lazily (or injected for tests) so mocks never count as evidence:
:attr:`ProviderEvidence.runtime_module` records where the session came from.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DISABLE_CPU_EP_FALLBACK = "session.disable_cpu_ep_fallback"

# short name -> ORT provider name. WinML is a separate runtime (onnxruntime-windowsml with
# OS-delivered EPs); requesting DmlExecutionProvider here is *not* a WinML run.
PROVIDERS: dict[str, str] = {
    "cpu": "CPUExecutionProvider",
    "cuda": "CUDAExecutionProvider",
    "directml": "DmlExecutionProvider",
    "openvino": "OpenVINOExecutionProvider",
}
CPU_EP = PROVIDERS["cpu"]


class ProviderRefused(RuntimeError):
    """The requested provider cannot be used as requested; ``code`` is a fixed identifier."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


@dataclass(frozen=True)
class ProviderRequest:
    name: str
    options: Mapping[str, str] = field(default_factory=dict)
    threads: int = 1

    @property
    def ort_name(self) -> str:
        try:
            return PROVIDERS[self.name]
        except KeyError:
            raise ProviderRefused("provider_unknown", self.name) from None

    @property
    def is_cpu(self) -> bool:
        return self.ort_name == CPU_EP


@dataclass(frozen=True)
class ProviderEvidence:
    requested: str
    requested_options: dict[str, str]
    available: list[str]
    session_providers: list[str]
    node_placement: dict[str, int]
    cpu_fallback_disabled: bool
    device_identity: str
    runtime_module: str
    runtime_version: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "requested": self.requested,
            "requested_options": dict(self.requested_options),
            "available": list(self.available),
            "session_providers": list(self.session_providers),
            "node_placement": dict(self.node_placement),
            "cpu_fallback_disabled": self.cpu_fallback_disabled,
            "device_identity": self.device_identity,
            "runtime_module": self.runtime_module,
            "runtime_version": self.runtime_version,
        }


def _ort(module: Any | None) -> Any:
    if module is not None:
        return module
    import onnxruntime  # type: ignore[import-not-found]

    return onnxruntime


def _session_options(ort: Any, request: ProviderRequest, profile_prefix: str | None) -> Any:
    options = ort.SessionOptions()
    options.intra_op_num_threads = request.threads
    options.inter_op_num_threads = 1
    options.log_severity_level = 3
    if not request.is_cpu:
        options.add_session_config_entry(DISABLE_CPU_EP_FALLBACK, "1")
    if request.name == "directml":
        # DirectML EP does not support memory patterns or parallel execution (ORT docs).
        options.enable_mem_pattern = False
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    if profile_prefix is not None:
        options.enable_profiling = True
        options.profile_file_prefix = profile_prefix
    return options


def _create(ort: Any, model: Path, request: ProviderRequest, profile_prefix: str | None) -> Any:
    providers = [(request.ort_name, dict(request.options))]
    try:
        return ort.InferenceSession(
            str(model),
            sess_options=_session_options(ort, request, profile_prefix),
            providers=providers,
        )
    except Exception as error:  # ORT raises several runtime/fail types; keep only the class
        raise ProviderRefused("provider_init_failed", type(error).__name__) from error


def node_placement(profile_events: list[dict[str, Any]]) -> dict[str, int]:
    """Count executed graph nodes per EP from an ORT profile (``cat == "Node"`` events)."""
    counts: Counter[str] = Counter()
    for event in profile_events:
        if event.get("cat") != "Node":
            continue
        provider = (event.get("args") or {}).get("provider")
        if provider and str(event.get("name", "")).endswith("_kernel_time"):
            counts[str(provider)] += 1
    return dict(sorted(counts.items()))


def check_placement(request: ProviderRequest, placement: Mapping[str, int]) -> None:
    if not placement:
        raise ProviderRefused("placement_unknown", "no node attributable to an EP")
    others = sorted(name for name in placement if name != request.ort_name)
    if others:
        raise ProviderRefused("placement_mismatch", ",".join(others))


def create_session(
    model: Path,
    request: ProviderRequest,
    probe_feeds: Mapping[str, Any],
    ort_module: Any | None = None,
) -> tuple[Any, ProviderEvidence]:
    """Create a session on exactly the requested EP and prove node placement with a probe run.

    The probe session runs with profiling into a private temporary directory that is removed
    afterwards; the returned session is a second, identical session without profiling.
    """
    ort = _ort(ort_module)
    ort_name = request.ort_name
    available = list(ort.get_available_providers())
    if ort_name not in available:
        raise ProviderRefused("provider_not_available", ort_name)

    with tempfile.TemporaryDirectory(prefix="onnx-ep-probe-") as tmp:
        probe = _create(ort, model, request, os.path.join(tmp, "probe"))
        _check_session_providers(request, list(probe.get_providers()))
        try:
            probe.run(None, dict(probe_feeds))
        except Exception as error:
            raise ProviderRefused("probe_run_failed", type(error).__name__) from error
        profile = Path(probe.end_profiling())
        try:
            events = json.loads(profile.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise ProviderRefused("placement_unknown", "profile unreadable") from error
    placement = node_placement(events if isinstance(events, list) else [])
    check_placement(request, placement)

    session = _create(ort, model, request, None)
    session_providers = list(session.get_providers())
    _check_session_providers(request, session_providers)
    evidence = ProviderEvidence(
        requested=ort_name,
        requested_options=dict(request.options),
        available=available,
        session_providers=session_providers,
        node_placement=placement,
        cpu_fallback_disabled=not request.is_cpu,
        device_identity="host-cpu" if request.is_cpu else "unverified",
        runtime_module=str(getattr(ort, "__name__", type(ort).__name__)),
        runtime_version=str(getattr(ort, "__version__", "unknown")),
    )
    return session, evidence


def _check_session_providers(request: ProviderRequest, providers: list[str]) -> None:
    """The requested EP must be registered first. A CPU EP listed after a GPU EP is tolerated
    here only because node placement is checked separately; it is never the evidence."""
    if not providers or providers[0] != request.ort_name:
        raise ProviderRefused("provider_not_registered", ",".join(providers))
