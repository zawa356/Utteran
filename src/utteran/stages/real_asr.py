"""D1-B (limited, #99/#112): bind a D1-A ``StageRequest`` to a real ASR adapter in the child.

``prepare_asr_stage`` runs only inside a stage child. It checks the typed D1-A request
against the explicit, already-validated ``Config`` the child holds (the same frozen values
B3 ``worker_runtime.explicit_config`` produces), refuses everything else *before* an
adapter is built or loaded, and yields an :class:`ASRBackend` for the existing
``runner._run`` sequence (load -> transcribe -> unload). It never loads the model itself.

Fixed table, nothing discovered: faster-whisper (``local_only``) and whisper.cpp (private
model, fixed variant, pinned native entry). No ``Config.load``, no ``auto`` backend, device,
compute type or variant, no Hub ID, cache, token or ``find_installed`` lookup, no fallback
to another device or native variant. Refusals are existing ``WorkerErrorCode`` values only;
no exception text crosses the boundary. The child reads only the normalized WAV, the model
and the approved runtime; the parent owns job, manifest, DB, calibration, export and resume.

Not wired: ``runner.resolve_backend`` still serves only the synthetic PoC backends. Real
dispatch, the wire for the private context and the B3 stage-session proof are later steps
(docs/architecture/backend/d1b-asr-integration.md).
"""

from __future__ import annotations

import dataclasses
import importlib.util
import os
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager, nullcontext, suppress
from pathlib import Path
from typing import ClassVar

from utteran.asr.base import ASRBackend
from utteran.config import Config
from utteran.diagnostics import capture_diagnostics
from utteran.errors import ConfigurationError
from utteran.models.catalog import ModelEntry, get_model
from utteran.stages.contract import StageRequest
from utteran.types import (
    ASROptions,
    CancelToken,
    DeviceInfo,
    ProgressCallback,
    TranscriptionResult,
)
from utteran_contracts.diagnostics import JobDiagnostic
from utteran_contracts.engines import EngineDeclaration, get_engine
from utteran_contracts.worker import WorkerErrorCode
from utteran_contracts.worker_framing import ProtocolError

# The only real ASR adapters a stage child may build (fixed table, no plugin import).
STAGE_ASR_BACKENDS = frozenset({"faster-whisper", "whisper-cpp"})
_VAD_MODEL = "whisper-cpp-vad:silero-v6.2.0"


def _refuse(code: WorkerErrorCode) -> ProtocolError:
    return ProtocolError(code)


def _absolute_local_dir(value: str) -> Path:
    """Structural check only (as worker_runtime._local_model_dir): explicit and normalized."""
    path = Path(value)
    if (
        value != value.strip()
        or "\0" in value
        or not path.is_absolute()
        or any(part == ".." for part in path.parts)
        or str(path) != value
    ):
        raise _refuse(WorkerErrorCode.INVALID_CONTEXT)
    return path


def _explicit_root(root: Path | None) -> Path | None:
    if root is None:
        return None
    if not isinstance(root, Path):
        raise _refuse(WorkerErrorCode.INVALID_CONTEXT)
    _absolute_local_dir(str(root))
    if not root.is_dir():
        raise _refuse(WorkerErrorCode.INVALID_CONTEXT)
    return root


def _canonical_entry(backend: str, model_id: str) -> ModelEntry:
    """The exact canonical catalogue entry of ``backend`` (no alias, key or path)."""
    if not isinstance(model_id, str) or model_id != model_id.strip() or not model_id:
        raise _refuse(WorkerErrorCode.INVALID_CONTEXT)
    try:
        entry = get_model(model_id, backend=backend)
    except ConfigurationError:
        raise _refuse(WorkerErrorCode.INVALID_CONTEXT) from None
    if entry.backend != backend or entry.model_id != model_id:
        raise _refuse(WorkerErrorCode.INVALID_CONTEXT)
    return entry


def _route(engine: EngineDeclaration, device: str, compute_type: str) -> None:
    """The device and compute type must form one implemented worker recipe."""
    from utteran.capabilities.recipes import get_recipe

    kind, _, ordinal = device.partition(":")
    for recipe_id in engine.worker.recipes:
        recipe = get_recipe(recipe_id)
        if engine.native_variants:
            matches = recipe.requested_route.native_variant == device and not ordinal
        else:
            # faster-whisper: ``cpu`` or an explicit ``cuda:N`` (a bare ``cuda`` is ambiguous).
            matches = kind in recipe.devices and (bool(ordinal) == (kind == "cuda"))
        if matches:
            if compute_type not in recipe.compute_types:
                raise _refuse(WorkerErrorCode.UNSUPPORTED_SETTING)
            return
    raise _refuse(WorkerErrorCode.UNSUPPORTED_SETTING)


def _frozen_config(request: StageRequest, config: Config) -> None:
    """The request is exactly the child's explicit, B3-checked configuration."""
    assert request.asr is not None
    asr = config.asr
    if (
        asr.backend != request.backend
        or asr.model != request.model
        or asr.device != request.device
        or asr.compute_type != request.asr.compute_type
    ):
        raise _refuse(WorkerErrorCode.INVALID_CONTEXT)
    # Runtime directories stay explicit: no caller executable, plugin, venv or raw logs.
    if (
        config.general.native_dir is not None
        or config.general.venv_dir is not None
        or asr.whisper_cpp.vad_model is not None
        or config.general.raw_subprocess_logs
    ):
        raise _refuse(WorkerErrorCode.INVALID_CONTEXT)
    # The parent pipeline builds the options with this one rule; anything else is refused.
    from utteran.pipeline import _asr_options

    expected = dataclasses.asdict(_asr_options(config, request.backend))
    if request.asr.model_dump(exclude={"compute_type"}) != expected:
        raise _refuse(WorkerErrorCode.UNSUPPORTED_SETTING)


def _model_files(engine: EngineDeclaration, entry: ModelEntry, model_dir: Path) -> None:
    required = list(engine.worker.required_model_files)
    if engine.native_variants:
        if not entry.artifact_filename:
            raise _refuse(WorkerErrorCode.MODEL_MISSING)
        required.append(entry.artifact_filename)
    if not model_dir.is_dir() or any(not (model_dir / name).is_file() for name in required):
        raise _refuse(WorkerErrorCode.MODEL_MISSING)


def _managed(model_root: Path | None, entry: ModelEntry, model_dir: Path) -> None:
    """With a managed model root, the directory must be that entry's managed copy."""
    if model_root is None:
        return
    from utteran.models.manager import ModelManager

    if ModelManager(model_root).managed_path(entry) != model_dir:
        raise _refuse(WorkerErrorCode.INVALID_CONTEXT)


def _cuda_binding(
    request: StageRequest, cuda_identity: tuple[str, str] | None
) -> tuple[str, str] | None:
    """The private ``(cuda:N, digest)`` the load must match, or ``None`` for CPU / one GPU.

    Several NVIDIA GPUs need the binding. ``CUDA_VISIBLE_DEVICES``/``CUDA_DEVICE_ORDER``
    make the ordinal unprovable, so they are refused rather than trusted. The binding is
    never copied into the environment; it is checked again at ``load`` in this process.
    """
    if not request.device.startswith("cuda"):
        if cuda_identity is not None:
            raise _refuse(WorkerErrorCode.INVALID_CONTEXT)
        return None
    from utteran.capabilities.fingerprints import CUDA_ENVIRONMENT, cuda_target
    from utteran.devices import parse_cuda_identity_binding

    if any(name in os.environ for name in CUDA_ENVIRONMENT):
        raise _refuse(WorkerErrorCode.INVALID_CONTEXT)
    if cuda_identity is None:
        target = cuda_target()  # no selection: exactly one NVIDIA GPU, ordinal proven
        if target is None or request.device != f"cuda:{target.ordinal}":
            raise _refuse(WorkerErrorCode.INVALID_CONTEXT)
        return None
    if (
        not isinstance(cuda_identity, tuple)
        or len(cuda_identity) != 2
        or not all(isinstance(value, str) for value in cuda_identity)
    ):
        raise _refuse(WorkerErrorCode.INVALID_CONTEXT)
    try:
        binding = parse_cuda_identity_binding(*cuda_identity)
    except ConfigurationError:
        raise _refuse(WorkerErrorCode.INVALID_CONTEXT) from None
    if binding[0] != request.device:
        raise _refuse(WorkerErrorCode.INVALID_CONTEXT)
    return binding


def _native(native_root: Path | None, variant: str) -> None:
    """whisper.cpp: the pinned, runnable native entry under the explicit managed root."""
    from utteran.native import NativeBuilder

    if native_root is None:
        raise _refuse(WorkerErrorCode.INVALID_CONTEXT)
    builder = NativeBuilder(native_root)
    if builder.worker_executable(builder.load_manifest(), variant) is None:
        raise _refuse(WorkerErrorCode.DEPENDENCY_MISSING)


def _whisper_cpp_assets(
    config: Config, entry: ModelEntry, model_dir: Path, model_root: Path
) -> None:
    from utteran.models.manager import ModelManager

    assert entry.artifact_filename
    variant = config.asr.whisper_cpp.variant
    if variant in {"openvino", "openvino_vulkan"}:
        stem = Path(entry.artifact_filename).stem
        if not all(
            (model_dir / f"{stem}-encoder-openvino.{ext}").is_file() for ext in ("xml", "bin")
        ):
            raise _refuse(WorkerErrorCode.MODEL_MISSING)
    if config.asr.whisper_cpp.vad:
        # Silero VAD is never switched off silently: a missing model is refused here.
        vad = get_model(_VAD_MODEL)
        if not (
            ModelManager(model_root).managed_path(vad) / (vad.artifact_filename or "")
        ).is_file():
            raise _refuse(WorkerErrorCode.MODEL_MISSING)


class StageASR(ASRBackend):
    """The yielded backend: the real adapter behind the frozen request.

    ``load`` accepts only the request's own model, device and compute type, re-checks the
    bound GPU identity in this process first, and loads once. The result is checked, never
    rewritten: backend, device and model must be what the adapter itself reports.
    """

    name: ClassVar[str] = "stage-asr"

    def __init__(self, adapter: ASRBackend, request: StageRequest, model_id: str) -> None:
        self.adapter = adapter
        self._request = request
        self._model_id = model_id
        self._loaded = False
        self._records: list[JobDiagnostic] = []

    @classmethod
    def is_available(cls) -> bool:
        return True

    @classmethod
    def available_devices(cls) -> list[DeviceInfo]:
        return []

    @property
    def diagnostics(self) -> tuple[JobDiagnostic, ...]:
        """Typed observations recorded between factory entry and exit (not yet transported)."""
        return tuple(self._records)

    def load(self, model_id: str, device: str, compute_type: str) -> None:
        request = self._request
        assert request.asr is not None
        if self._loaded or (model_id, device, compute_type) != (
            request.model,
            request.device,
            request.asr.compute_type,
        ):
            raise _refuse(WorkerErrorCode.INVALID_CONTEXT)
        if device.startswith("cuda"):
            from utteran.devices import verify_expected_cuda_identity

            verify_expected_cuda_identity("asr", device)
        self._loaded = True
        self.adapter.load(model_id, device, compute_type)

    def transcribe(
        self,
        audio_path: Path,
        options: ASROptions,
        progress: ProgressCallback | None = None,
        cancel: CancelToken | None = None,
    ) -> TranscriptionResult:
        if not self._loaded:
            raise _refuse(WorkerErrorCode.INVALID_CONTEXT)
        result = self.adapter.transcribe(audio_path, options, progress, cancel)
        request = self._request
        if (
            result.backend != request.backend
            or result.device != request.device
            or result.model_id not in {request.model, self._model_id}
        ):
            raise _refuse(WorkerErrorCode.ARTIFACT_INVALID)
        return result

    def unload(self) -> None:
        self._loaded = False
        self.adapter.unload()


def _build(
    request: StageRequest,
    config: Config,
    model_id: str,
    model_dir: Path,
    native_root: Path | None,
    model_root: Path | None,
) -> ASRBackend:
    if request.backend == "faster-whisper":
        from utteran.asr.faster_whisper import FasterWhisperBackend

        return FasterWhisperBackend(local_only=True)
    from utteran.asr.whisper_cpp import WhisperCppBackend

    assert native_root is not None and model_root is not None
    return WhisperCppBackend(
        config.asr.whisper_cpp,
        private_model=(model_id, model_dir),
        private_roots=(native_root, model_root),
    )


@contextmanager
def prepare_asr_stage(
    request: StageRequest,
    *,
    config: Config,
    model_id: str,
    native_root: Path | None = None,
    model_root: Path | None = None,
    cuda_identity: tuple[str, str] | None = None,
) -> Iterator[ASRBackend]:
    """Yield the real ASR adapter for one validated ``asr`` stage request (child only).

    ``config`` is the child's explicit Config that already passed the B3 checks (never
    ``Config.load``); ``model_id`` is the canonical catalogue ID and ``request.model`` its
    verified absolute local directory. ``native_root``/``model_root`` are the managed
    roots (whisper.cpp needs both: native entry and Silero VAD). ``cuda_identity`` is the
    private ``(cuda:N, digest)`` binding; it is active from load to unload and is never
    logged, put in the environment or in argv.
    """
    if (
        request.stage != "asr"
        or request.asr is None
        or request.diarization is not None
        or not isinstance(config, Config)
    ):
        raise _refuse(WorkerErrorCode.INVALID_CONTEXT)
    if request.backend not in STAGE_ASR_BACKENDS:
        raise _refuse(WorkerErrorCode.UNSUPPORTED_SETTING)
    try:
        engine = get_engine(request.backend)
    except ValueError:
        raise _refuse(WorkerErrorCode.UNSUPPORTED_SETTING) from None
    if engine.worker.status != "implemented" or not engine.structured_adapter:
        raise _refuse(WorkerErrorCode.UNSUPPORTED_SETTING)
    entry = _canonical_entry(request.backend, model_id)
    model_dir = _absolute_local_dir(request.model)
    native = _explicit_root(native_root)
    models = _explicit_root(model_root)
    _frozen_config(request, config)
    if engine.native_variants and config.asr.whisper_cpp.variant != request.device:
        raise _refuse(WorkerErrorCode.INVALID_CONTEXT)
    _route(engine, request.device, request.asr.compute_type)
    binding = _cuda_binding(request, cuda_identity)
    _managed(models, entry, model_dir)
    _model_files(engine, entry, model_dir)
    if (
        engine.runtime_module is not None
        and importlib.util.find_spec(engine.runtime_module) is None
    ):
        raise _refuse(WorkerErrorCode.DEPENDENCY_MISSING)
    if engine.native_variants:
        # The adapter reads the profile for its native GPU fingerprint; the D1-A child
        # environment carries no UTTERAN_* value, so without it the run is refused rather
        # than checked with a weaker rule (typed profile: later integration step).
        if not os.environ.get("UTTERAN_PROFILE"):
            raise _refuse(WorkerErrorCode.INVALID_CONTEXT)
        if models is None:
            raise _refuse(WorkerErrorCode.INVALID_CONTEXT)
        _whisper_cpp_assets(config, entry, model_dir, models)
        _native(native, request.device)

    backend = StageASR(
        _build(request, config, model_id, model_dir, native, models), request, model_id
    )
    expected: AbstractContextManager[None] = nullcontext()
    if binding is not None:
        from utteran.devices import expect_cuda_identities

        expected = expect_cuda_identities(asr=binding)
    with capture_diagnostics(backend._records.append), expected:
        try:
            yield backend
        except BaseException:
            # A consumer that failed between load and unload still releases the model; the
            # original error stays the one reported.
            if backend._loaded:
                with suppress(Exception):
                    backend.unload()
            raise
        if backend._loaded:
            backend.unload()
