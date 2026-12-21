"""B3 execution boundary. No CLI imports, setup, or ambient Config.load."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import math
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, cast, get_args

from pydantic import BaseModel, ValidationError

from utteran import application
from utteran.asr.registry import create_asr_backend
from utteran.config import Config, EnvironmentTokenProvider
from utteran.config_adapter import ConfigAdaptationError, ExecutionContext, adapt_settings
from utteran.diagnostics import record_diagnostic
from utteran.errors import (
    AudioDecodeError,
    BackendUnavailableError,
    CancelledError,
    ChildExitUnconfirmedError,
    ConfigurationError,
    DependencyError,
    InputError,
    JobError,
    MemoryBudgetError,
    ModelNotFoundError,
    OutputNotIgnoredError,
    VramExhaustedError,
)
from utteran.models.catalog import list_models
from utteran.pipeline import BackendPool
from utteran.types import CancelToken, ProgressEvent
from utteran_contracts.diagnostics import (
    WorkerConfigurationDiagnostic,
    WorkerFailureClass,
    WorkerPhase,
    WorkerPhaseDiagnostic,
)
from utteran_contracts.engines import get_engine
from utteran_contracts.worker import WorkerArtifact, WorkerErrorCode, WorkerRequest
from utteran_contracts.worker_framing import ProtocolError


def _keys(model: type[BaseModel], data: Any) -> None:
    if not isinstance(data, dict) or data.keys() - model.model_fields.keys():
        raise ProtocolError(WorkerErrorCode.INVALID_CONTEXT)
    for key, value in data.items():
        annotation = model.model_fields[key].annotation
        candidates = (annotation, *get_args(annotation))
        nested = next(
            (t for t in candidates if isinstance(t, type) and issubclass(t, BaseModel)), None
        )
        if nested is not None:
            _keys(nested, value)


def _catalogue_id(backend: str, model: str) -> bool:
    """True only for an exact canonical catalogue ID of that backend (static table)."""
    return any(entry.model_id == model for entry in list_models(backend=backend))


def _local_model_dir(value: str) -> Path:
    """Structural check of the B7-frozen directory; existence/files are offline_preflight's.

    No expanduser, resolve, cwd or environment lookup: the value must already be the
    explicit absolute, normalized local path B7 recorded for the resolved model ID.
    """
    path = Path(value)
    if (
        value != value.strip()
        or "\0" in value
        or not path.is_absolute()
        or any(part == ".." for part in path.parts)
        or str(path) != value
    ):
        raise ProtocolError(WorkerErrorCode.INVALID_CONTEXT)
    return path


def bind_local_model(config: Config, model_dir: Path) -> Config:
    """Explicit execution boundary: load the verified local directory for the checked ID.

    Called only after adapt_settings compared the catalogue ID with the preset; the
    adapter itself stays pure and never sees a path.
    """
    payload = config.model_dump(mode="json")
    payload["asr"]["model"] = str(model_dir)
    bound = Config.model_validate(payload)
    if bound.asr.model != str(model_dir):
        raise ProtocolError(WorkerErrorCode.INVALID_CONTEXT)
    return bound


def explicit_config(request: WorkerRequest) -> Config:
    data = request.context.base_config
    _keys(Config, data)
    ctx = request.context
    for value in (ctx.asr_backend, ctx.asr_model, ctx.asr_device, ctx.compute_type):
        if value != value.strip() or not value.strip() or value.casefold() == "auto":
            raise ProtocolError(WorkerErrorCode.INVALID_CONTEXT)
    # The ID field carries only the resolved catalogue ID; a path, Hub repository or
    # unknown name here is a malformed request, not a preset conflict.
    if not _catalogue_id(ctx.asr_backend, ctx.asr_model):
        raise ProtocolError(WorkerErrorCode.INVALID_CONTEXT)
    model_dir = _local_model_dir(ctx.asr_model_dir)
    try:
        base = Config.model_validate(data)
        cfg = adapt_settings(
            request.settings,
            ExecutionContext(
                base,
                ctx.asr_backend,
                ctx.asr_model,
                ctx.asr_device,
                ctx.diarization_device,
                ctx.compute_type,
                ctx.native_variant,
                ctx.prompt_compiler,
            ),
        ).config
    except (ValidationError, ConfigAdaptationError, ValueError):
        raise ProtocolError(WorkerErrorCode.UNSUPPORTED_SETTING) from None
    # Runtime directories are explicit. External requests cannot select executables,
    # native plugins, an alternative environment, or opt in to raw diagnostics.
    if (
        cfg.ffmpeg.path is not None
        or cfg.general.native_dir is not None
        or cfg.general.venv_dir is not None
        or cfg.asr.whisper_cpp.vad_model is not None
        or cfg.general.raw_subprocess_logs
        or cfg.general.default_profile not in {None, request.profile}
    ):
        raise ProtocolError(WorkerErrorCode.INVALID_CONTEXT)
    for path in (Path(request.input_path), cfg.general.output_dir, cfg.general.job_dir):
        if path is None or not path.is_absolute():
            raise ProtocolError(WorkerErrorCode.INVALID_CONTEXT)
    # A named output is only ever the job's own directory of that exact name, so an
    # explicit stem can never be used to overwrite files in a shared directory.
    stem = ctx.output_stem
    if stem is not None and (stem != stem.strip(" .") or cfg.general.output_dir.name != stem):
        raise ProtocolError(WorkerErrorCode.INVALID_CONTEXT)
    # adapt_settings normalized cfg.asr.model to the checked ID; execution loads only the
    # frozen local directory (offline_preflight then verifies it on disk).
    cfg = bind_local_model(cfg, model_dir)
    if cfg.diarization.enabled:
        from utteran.diarization.community import MODEL
        from utteran.models.catalog import get_model
        from utteran.models.manager import ModelManager

        if cfg.diarization.model != MODEL or cfg.diarization.device not in {"cpu", "cuda", "xpu"}:
            raise ProtocolError(WorkerErrorCode.UNSUPPORTED_SETTING)
        from utteran_paths import resolve_data_paths

        diar_model = ModelManager(resolve_data_paths().models).managed_path(
            get_model(MODEL, backend="pyannote")
        )
        if not diar_model.is_dir():
            raise ProtocolError(WorkerErrorCode.MODEL_MISSING)
        cfg.diarization.model = str(diar_model)
        if cfg.diarization.device in {"cuda", "xpu"}:
            cfg.diarization.device += ":0"
        cfg.diarization.memory_guard = "auto"
    if ctx.cuda_device_ref is not None:
        _bind_chosen_gpu(request, cfg)
    return cfg


def _chosen_gpu(ref: str) -> tuple[int, str]:
    """#126: current ``(ordinal, private identity digest)`` of the chosen GPU, else refuse."""
    from utteran.capabilities.fingerprints import cuda_selection, cuda_target
    from utteran.devices import cuda_identity_digest

    with cuda_selection(ref):
        target = cuda_target()
    if target is None:
        raise BackendUnavailableError(
            "選択した GPU を確認できません (取り外し・構成変更・可視性設定の可能性)。"
            "設定画面で GPU を選び直してから再実行してください。"
            "別の GPU や CPU への自動切替は行いません。"
        )
    return target.ordinal, cuda_identity_digest(target.gpu.uuid)


def _bind_chosen_gpu(request: WorkerRequest, cfg: Config) -> None:
    """Move every CUDA component onto the chosen GPU's ordinal *as resolved now*.

    The ASR ordinal frozen at admission must still be that GPU's ordinal (a reorder after
    the pre-start check is refused, never followed); speaker separation uses the same GPU.
    """
    if request.profile != "cuda":
        raise ProtocolError(WorkerErrorCode.INVALID_CONTEXT)
    ordinal, _digest = _chosen_gpu(cast(str, request.context.cuda_device_ref))
    device = f"cuda:{ordinal}"
    if cfg.asr.device.startswith("cuda") and cfg.asr.device != device:
        raise BackendUnavailableError(
            "GPU の並び順が変わったため、選択した GPU で実行できません。"
            "設定画面で GPU を確認してから再実行してください。"
        )
    if cfg.diarization.enabled and cfg.diarization.device.startswith("cuda"):
        cfg.diarization.device = device


@contextmanager
def _expected_gpu(request: WorkerRequest, config: Config) -> Iterator[None]:
    """Bind the chosen GPU identity so each CUDA load re-checks it first (P1-2 mechanism)."""
    ref = request.context.cuda_device_ref
    if ref is None:
        yield
        return
    from utteran.devices import expect_cuda_identities

    ordinal, digest = _chosen_gpu(ref)
    binding = (f"cuda:{ordinal}", digest)
    with expect_cuda_identities(
        asr=binding if config.asr.device.startswith("cuda") else None,
        diarization=binding
        if config.diarization.enabled and config.diarization.device.startswith("cuda")
        else None,
    ):
        yield


def offline_preflight(config: Config) -> None:
    """Refuse anything the engine declaration does not let the worker execute.

    The declaration is the list of implemented worker routes. Adapter load
    verifies the local asset and execution device before inference.
    """
    try:
        engine = get_engine(config.asr.backend)
    except ValueError:
        raise ProtocolError(WorkerErrorCode.UNSUPPORTED_SETTING) from None
    worker = engine.worker
    if worker.status != "implemented" or (
        config.diarization.enabled
        and (not worker.diarization or not Path(config.diarization.model).is_absolute())
    ):
        raise ProtocolError(WorkerErrorCode.UNSUPPORTED_SETTING)
    if engine.native_variants:
        from utteran.capabilities.recipes import get_recipe

        allowed = {get_recipe(recipe).requested_route.native_variant for recipe in worker.recipes}
        if config.asr.whisper_cpp.variant not in allowed:
            raise ProtocolError(WorkerErrorCode.UNSUPPORTED_SETTING)
    if (
        engine.runtime_module is not None
        and importlib.util.find_spec(engine.runtime_module) is None
    ):
        raise ProtocolError(WorkerErrorCode.DEPENDENCY_MISSING)
    # Only an explicit absolute local model directory: no catalog/cache lookup,
    # Hub ID, tokenizer fallback, or auto device selection at this boundary.
    # These files are a necessary pre-check, not a load guarantee: the runtime and the
    # model's own files (e.g. vocabulary) are only proven by the real load in core.
    model = Path(config.asr.model)
    if (
        not model.is_absolute()
        or not model.is_dir()
        or any(not (model / name).is_file() for name in worker.required_model_files)
    ):
        raise ProtocolError(WorkerErrorCode.MODEL_MISSING)
    application.preflight_dependencies(config, EnvironmentTokenProvider())


def artifact(path: Path) -> WorkerArtifact:
    path = path.resolve(strict=True)
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return WorkerArtifact(path=str(path), size=path.stat().st_size, sha256=digest.hexdigest())


@contextmanager
def _close_pool(pool: BackendPool) -> Iterator[None]:
    try:
        yield
    finally:
        pool.close()


def execute(
    request: WorkerRequest, cancel: CancelToken, emit: Callable[..., None]
) -> dict[str, Any]:
    cancel.raise_if_cancelled()
    record_diagnostic(WorkerPhaseDiagnostic(phase="configuration"))
    config = explicit_config(request)
    record_diagnostic(
        WorkerConfigurationDiagnostic(
            model_id_sha256=hashlib.sha256(request.context.asr_model.encode("utf-8")).hexdigest(),
            vad_enabled=(
                config.asr.whisper_cpp.vad
                if request.context.native_variant is not None
                else config.asr.vad_filter
            ),
            word_timestamps=config.asr.word_timestamps,
            beam_size=config.asr.beam_size,
            diarization_enabled=config.diarization.enabled,
        )
    )
    record_diagnostic(WorkerPhaseDiagnostic(phase="input"))
    prepared = application.prepare_request(Path(request.input_path), config)
    record_diagnostic(WorkerPhaseDiagnostic(phase="preflight"))
    offline_preflight(config)
    cancel.raise_if_cancelled()
    emit("progress", stage="job", state="validated", fraction=None)

    recorded_stage: str | None = None

    def progress(event: ProgressEvent) -> None:
        nonlocal recorded_stage
        cancel.raise_if_cancelled()
        stage = (
            event.stage
            if event.stage in {"audio", "asr", "diarization", "merge", "export"}
            else "job"
        )
        if stage != "job" and stage != recorded_stage:
            record_diagnostic(WorkerPhaseDiagnostic(phase=cast(WorkerPhase, stage)))
            recorded_stage = stage
        fraction = None
        if event.total is not None and event.total > 0:
            value = event.completed / event.total
            if math.isfinite(value):
                fraction = max(0.0, min(1.0, value))
        emit(
            "progress",
            stage=stage,
            state="skipped" if event.skipped else "running",
            fraction=fraction,
        )

    record_diagnostic(WorkerPhaseDiagnostic(phase="backend_init"))
    token_provider = EnvironmentTokenProvider()
    asr = create_asr_backend(
        config.asr.backend,
        config,
        private_model=(request.context.asr_model, Path(config.asr.model)),
    )
    diarization = None
    if config.diarization.enabled:
        from utteran.diarization.pyannote import PyannoteBackend

        diarization = PyannoteBackend(offline=True)
    pool = BackendPool(
        token_provider, asr_backend=asr, diarization_backend=diarization, sequential_models=True
    )
    with _close_pool(pool), _expected_gpu(request, config):
        outcome = application.execute_single(
            prepared.input_path,
            prepared.config,
            progress=progress,
            cancel=cancel,
            token_provider=token_provider,
            resume=request.resume,
            force=request.force,
            output_stem=request.context.output_stem,
            backend_pool=pool,
        )
    # Execution finished and core's finally blocks released locks before completion.
    record_diagnostic(WorkerPhaseDiagnostic(phase="artifact"))
    if not outcome.job_id or not outcome.output_paths:
        raise ProtocolError(WorkerErrorCode.ARTIFACT_INVALID)
    manifest_path = config.effective_job_dir / outcome.job_id / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if (
        manifest.get("job_id") != outcome.job_id
        or manifest.get("version") != 1
        or any(
            manifest.get("stages", {}).get(s, {}).get("status") != "done"
            for s in ("audio", "asr", "diarization", "merge", "export")
        )
    ):
        raise ProtocolError(WorkerErrorCode.ARTIFACT_INVALID)
    return {
        "core_job_id": outcome.job_id,
        "artifacts": tuple(artifact(p) for p in outcome.output_paths),
        "manifest": artifact(manifest_path),
    }


def error_code(error: Exception) -> WorkerErrorCode:
    if isinstance(error, ProtocolError):
        return error.code
    if isinstance(error, CancelledError):
        return WorkerErrorCode.CANCELLED
    if isinstance(error, (VramExhaustedError, MemoryBudgetError, MemoryError)):
        return WorkerErrorCode.OUT_OF_MEMORY
    if isinstance(error, ModelNotFoundError):
        return WorkerErrorCode.MODEL_MISSING
    if isinstance(error, DependencyError):
        return WorkerErrorCode.DEPENDENCY_MISSING
    if isinstance(error, OutputNotIgnoredError):
        return WorkerErrorCode.OUTPUT_GIT_UNIGNORED
    return WorkerErrorCode.CORE_FAILURE


def failure_class(error: Exception) -> WorkerFailureClass:
    """Interpret fixed error classes without copying class names/messages from dependencies."""
    if isinstance(error, ChildExitUnconfirmedError):
        return "child_exit_unconfirmed"
    if isinstance(error, (VramExhaustedError, MemoryBudgetError, MemoryError)):
        return "memory"
    if isinstance(error, ModelNotFoundError):
        return "model"
    if isinstance(error, DependencyError):
        return "dependency"
    if isinstance(error, ProtocolError):
        return "protocol"
    if isinstance(error, CancelledError):
        return "cancelled"
    if isinstance(error, ConfigurationError):
        return "configuration"
    if isinstance(error, AudioDecodeError):
        return "decode"
    if isinstance(error, InputError):
        return "input"
    if isinstance(error, OSError):
        return "filesystem"
    if isinstance(error, JobError):
        return "job"
    if isinstance(error, ValidationError):
        return "validation"
    if isinstance(error, RuntimeError):
        return "runtime"
    return "unknown"
