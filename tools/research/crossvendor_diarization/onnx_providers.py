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
* The Python wrapper's own CPU retry is switched off twice: ``enable_fallback=0`` at
  construction (otherwise a failed GPU EP session is silently rebuilt on CPU) and
  ``disable_fallback()`` on the created session (otherwise an ``EPFail`` during ``run`` makes
  the wrapper switch to CPU and retry). ``session.disable_cpu_ep_fallback`` only governs graph
  partitioning, not these Python-side retries. A runtime error is refused, never retried.
* One profiled session is created and returned (:class:`GuardedSession`). A probe run proves
  placement before real data, and :meth:`GuardedSession.finish` reads the profile of the same
  session after the real runs. Kernel events are split per ``model_run``; the probe run and the
  data runs are reported separately. A kernel event without a provider, or outside any run, or
  a run count that does not match, is refused (``placement_incomplete``); any node outside the
  requested EP is refused (``placement_mismatch``). This is EP-level operator placement; it
  does not identify the physical device, so :attr:`ProviderEvidence.device_identity` stays
  ``"unverified"`` for non-CPU providers.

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
    probe_placement: dict[str, int]
    cpu_fallback_disabled: bool
    python_fallback_disabled: bool
    device_identity: str
    runtime_module: str
    runtime_version: str
    # Filled by GuardedSession.finish() from the data runs of the same session; None until then.
    execution_placement: dict[str, int] | None = None
    execution_runs: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "requested": self.requested,
            "requested_options": dict(self.requested_options),
            "available": list(self.available),
            "session_providers": list(self.session_providers),
            "probe_placement": dict(self.probe_placement),
            "execution_placement": (
                None if self.execution_placement is None else dict(self.execution_placement)
            ),
            "execution_runs": self.execution_runs,
            "cpu_fallback_disabled": self.cpu_fallback_disabled,
            "python_fallback_disabled": self.python_fallback_disabled,
            "device_identity": self.device_identity,
            "runtime_module": self.runtime_module,
            "runtime_version": self.runtime_version,
        }


def _ort(module: Any | None) -> Any:
    if module is not None:
        return module
    import onnxruntime  # type: ignore[import-not-found]

    return onnxruntime


def _session_options(ort: Any, request: ProviderRequest, profile_prefix: str) -> Any:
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
    options.enable_profiling = True
    options.profile_file_prefix = profile_prefix
    return options


def _create(ort: Any, model: Path, request: ProviderRequest, profile_prefix: str) -> Any:
    providers = [(request.ort_name, dict(request.options))]
    try:
        session = ort.InferenceSession(
            str(model),
            sess_options=_session_options(ort, request, profile_prefix),
            providers=providers,
            enable_fallback=0,
        )
    except Exception as error:  # ORT raises several runtime/fail types; keep only the class
        raise ProviderRefused("provider_init_failed", type(error).__name__) from error
    disable = getattr(session, "disable_fallback", None)
    if not callable(disable):
        raise ProviderRefused("fallback_control_unavailable", "disable_fallback missing")
    disable()
    # The wrapper keeps the switch in a private attribute; if it exists it must now be off.
    if getattr(session, "_enable_fallback", False) is not False:
        raise ProviderRefused("fallback_control_unavailable", "fallback still enabled")
    return session


@dataclass(frozen=True)
class Placement:
    """Kernel events of one or more runs: count per EP plus events that cannot be attributed."""

    counts: dict[str, int]
    unattributed: int = 0


def _is_kernel(event: Mapping[str, Any]) -> bool:
    return event.get("cat") == "Node" and str(event.get("name", "")).endswith("_kernel_time")


def _provider(event: Mapping[str, Any]) -> str:
    args = event.get("args")
    provider = args.get("provider") if isinstance(args, Mapping) else None
    return str(provider) if provider else ""


def node_placement(profile_events: list[dict[str, Any]]) -> Placement:
    """Count executed kernels per EP; a kernel event without a provider counts as unattributed."""
    counts: Counter[str] = Counter()
    unattributed = 0
    for event in profile_events:
        if not _is_kernel(event):
            continue
        provider = _provider(event)
        if provider:
            counts[provider] += 1
        else:
            unattributed += 1
    return Placement(dict(sorted(counts.items())), unattributed)


def placement_per_run(profile_events: list[dict[str, Any]]) -> tuple[list[Placement], int]:
    """Split kernel events by the ``model_run`` session event that contains them.

    Returns one :class:`Placement` per run in time order, plus the number of kernel events that
    fall inside no run (those cannot be credited to either the probe or the data runs).
    """
    runs = sorted(
        (
            (float(event.get("ts", 0)), float(event.get("ts", 0)) + float(event.get("dur", 0)))
            for event in profile_events
            if event.get("cat") == "Session" and event.get("name") == "model_run"
        ),
        key=lambda span: span[0],
    )
    buckets: list[list[dict[str, Any]]] = [[] for _ in runs]
    outside = 0
    for event in profile_events:
        if not _is_kernel(event):
            continue
        ts = float(event.get("ts", -1))
        index = next((i for i, (lo, hi) in enumerate(runs) if lo <= ts <= hi), None)
        if index is None:
            outside += 1
        else:
            buckets[index].append(event)
    return [node_placement(bucket) for bucket in buckets], outside


def merge_placements(placements: list[Placement]) -> Placement:
    counts: Counter[str] = Counter()
    for placement in placements:
        counts.update(placement.counts)
    return Placement(
        dict(sorted(counts.items())), sum(placement.unattributed for placement in placements)
    )


def check_placement(request: ProviderRequest, placement: Placement) -> None:
    if placement.unattributed:
        raise ProviderRefused("placement_incomplete", f"{placement.unattributed} kernel(s)")
    if not placement.counts:
        raise ProviderRefused("placement_unknown", "no node attributable to an EP")
    others = sorted(name for name in placement.counts if name != request.ort_name)
    if others:
        raise ProviderRefused("placement_mismatch", ",".join(others))


def _read_profile(path: str) -> list[dict[str, Any]]:
    try:
        events = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ProviderRefused("placement_unknown", "profile unreadable") from error
    if not isinstance(events, list):
        raise ProviderRefused("placement_unknown", "profile is not an event list")
    return [event for event in events if isinstance(event, dict)]


class GuardedSession:
    """One profiled ORT session on exactly one EP; its own profile is the placement evidence.

    Created by :func:`create_session`, which also runs the probe. ``run`` has the
    ``InferenceSession.run(output_names, feeds)`` shape; a failing run is refused
    (``run_failed``) and never retried, and the registered providers are re-checked after every
    run (``provider_changed``). :meth:`finish` ends profiling (ORT allows that once per session)
    and returns the evidence for the probe run and the data runs separately, so one
    ``GuardedSession`` backs exactly one batch of data runs and cannot run afterwards.
    """

    def __init__(self, ort: Any, model: Path, request: ProviderRequest, available: list[str]):
        self.request = request
        self._available = available
        self._runtime = (
            str(getattr(ort, "__name__", type(ort).__name__)),
            str(getattr(ort, "__version__", "unknown")),
        )
        self.data_runs = 0
        self._probed = False
        self._finished = False
        self._tmp: tempfile.TemporaryDirectory[str] | None = tempfile.TemporaryDirectory(
            prefix="onnx-ep-profile-"
        )
        try:
            self._session = _create(ort, model, request, os.path.join(self._tmp.name, "run"))
            self.providers = list(self._session.get_providers())
            _check_session_providers(request, self.providers)
        except BaseException:
            self.close()
            raise

    def probe(self, feeds: Mapping[str, Any]) -> None:
        if self._probed or self.data_runs:
            raise ProviderRefused("probe_out_of_order")
        self._invoke(None, feeds, "probe_run_failed")
        self._probed = True

    def run(self, output_names: list[str] | None, feeds: Mapping[str, Any]) -> Any:
        if not self._probed:
            raise ProviderRefused("probe_missing")
        result = self._invoke(output_names, feeds, "run_failed")
        self.data_runs += 1
        return result

    def _invoke(self, output_names: list[str] | None, feeds: Mapping[str, Any], code: str) -> Any:
        if self._finished:
            raise ProviderRefused("session_finished")
        try:
            result = self._session.run(output_names, dict(feeds))
        except Exception as error:
            raise ProviderRefused(code, type(error).__name__) from error
        providers = list(self._session.get_providers())
        if providers != self.providers:
            raise ProviderRefused("provider_changed", ",".join(providers))
        return result

    def finish(self) -> ProviderEvidence:
        """End profiling, check the probe run and every data run, clean up, return evidence."""
        if self._finished or not self._probed:
            self.close()
            raise ProviderRefused("session_finished" if self._finished else "probe_missing")
        self._finished = True
        try:
            events = _read_profile(self._session.end_profiling())
            per_run, outside = placement_per_run(events)
            if outside:
                raise ProviderRefused("placement_incomplete", f"{outside} kernel(s) outside runs")
            made = 1 + self.data_runs
            if len(per_run) != made:
                raise ProviderRefused(
                    "placement_incomplete", f"{len(per_run)} runs profiled, {made} made"
                )
            for placement in per_run:
                check_placement(self.request, placement)
        finally:
            self.close()
        execution = merge_placements(per_run[1:]).counts if self.data_runs else None
        return ProviderEvidence(
            requested=self.request.ort_name,
            requested_options=dict(self.request.options),
            available=list(self._available),
            session_providers=list(self.providers),
            probe_placement=per_run[0].counts,
            cpu_fallback_disabled=not self.request.is_cpu,
            python_fallback_disabled=True,
            device_identity="host-cpu" if self.request.is_cpu else "unverified",
            runtime_module=self._runtime[0],
            runtime_version=self._runtime[1],
            execution_placement=execution,
            execution_runs=self.data_runs,
        )

    def close(self) -> None:
        """Drop the profile directory; the session can no longer run."""
        self._finished = True
        tmp, self._tmp = self._tmp, None
        if tmp is not None:
            tmp.cleanup()


def create_session(
    model: Path,
    request: ProviderRequest,
    probe_feeds: Mapping[str, Any],
    ort_module: Any | None = None,
) -> GuardedSession:
    """Create one guarded session on exactly the requested EP and run the probe on it.

    Placement is not known until :meth:`GuardedSession.finish` reads this session's profile;
    :func:`probe_provider` is the early check that finishes a session right after its probe.
    """
    ort = _ort(ort_module)
    ort_name = request.ort_name
    available = list(ort.get_available_providers())
    if ort_name not in available:
        raise ProviderRefused("provider_not_available", ort_name)
    session = GuardedSession(ort, model, request, available)
    try:
        session.probe(probe_feeds)
    except BaseException:
        session.close()
        raise
    return session


def probe_provider(
    model: Path,
    request: ProviderRequest,
    probe_feeds: Mapping[str, Any],
    ort_module: Any | None = None,
) -> ProviderEvidence:
    """Preflight: create, probe and finish one session; evidence has no data runs."""
    return create_session(model, request, probe_feeds, ort_module).finish()


def _check_session_providers(request: ProviderRequest, providers: list[str]) -> None:
    """The requested EP must be registered first. A CPU EP listed after a GPU EP is tolerated
    here only because node placement is checked separately; it is never the evidence."""
    if not providers or providers[0] != request.ort_name:
        raise ProviderRefused("provider_not_registered", ",".join(providers))
