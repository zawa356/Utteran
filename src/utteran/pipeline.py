"""Resumable single-file orchestration over persistent job stages."""

from __future__ import annotations

import logging
import time
import wave
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any, cast

from pydantic import ValidationError

from utteran.align import align_transcription_with_statistics, speaker_turn_statistics
from utteran.asr.base import ASRBackend
from utteran.asr.registry import create_asr_backend, validate_asr_configuration
from utteran.audio import normalize_audio
from utteran.config import Config, TokenProvider, default_token_provider
from utteran.devices import verify_expected_cuda_identity
from utteran.diagnostics import diagnostics_enabled, record_diagnostic
from utteran.diarization.base import DiarizationBackend
from utteran.diarization.registry import (
    create_diarization_backend,
    preflight_diarization_backend,
)
from utteran.errors import (
    CancelledError,
    InputFileNotFoundError,
    UnsupportedInputError,
    VramExhaustedError,
)
from utteran.exporters import export_all
from utteran.jobs import STAGES, Job, JobStore, StageName, stage_config_hashes
from utteran.logging import execution_context, job_log, mask_secrets, structured_event
from utteran.memory import (
    GIB,
    CalibrationStore,
    MemoryAssessment,
    MemoryDecision,
    calibration_scope,
    device_kind,
    measure_device_peak,
    measure_peak,
    plan_diarization_memory,
)
from utteran.types import (
    AlignmentOptions,
    ASROptions,
    CancelToken,
    DiarizationOptions,
    DiarizationResult,
    ExportOptions,
    PipelineOutcome,
    PipelineResult,
    ProgressCallback,
    ProgressEvent,
    Segment,
    TranscriptionResult,
)
from utteran_contracts.diagnostics import (
    MemoryAssessmentDiagnostic,
    StageOutcome,
    StageOutcomeDiagnostic,
    device_kind_class,
)


class BackendPool:
    """Load each configured backend once and reuse it across a sequential batch."""

    def __init__(
        self,
        token_provider: TokenProvider,
        *,
        asr_backend: ASRBackend | None = None,
        diarization_backend: DiarizationBackend | None = None,
        sequential_models: bool = False,
    ) -> None:
        self._token_provider = token_provider
        self._sequential_models = sequential_models
        self._asr = asr_backend
        self._diarization = diarization_backend
        self._provided_diarization = diarization_backend
        self._asr_key: tuple[str, str, str, str] | None = None
        self._diarization_key: tuple[str, str, str] | None = None

    def asr(self, config: Config) -> ASRBackend:
        """Return a loaded ASR backend matching the effective settings."""
        key = (
            config.asr.backend,
            config.asr.model,
            config.asr.device,
            config.asr.compute_type,
        )
        if self._asr_key == key and self._asr is not None:
            logging.getLogger(__name__).info("ASRバックエンドを再利用: %s/%s/%s/%s", *key)
            return self._asr
        if self._asr is not None and self._asr_key is not None:
            self._asr.unload()
            self._asr = None
        self._asr = self._asr or create_asr_backend(config.asr.backend, config)
        # P1-2: a GUI-bound GPU identity is re-checked in this process before the load.
        verify_expected_cuda_identity("asr", config.asr.device)
        self._asr.load(config.asr.model, config.asr.device, config.asr.compute_type)
        self._asr_key = key
        logging.getLogger(__name__).info("ASRバックエンドをロード: %s/%s/%s/%s", *key)
        return self._asr

    def release_asr_for_diarization(self) -> None:
        if self._sequential_models and self._asr is not None:
            self._asr.unload()
            self._asr = None
            self._asr_key = None

    def diarization(self, config: Config) -> DiarizationBackend:
        """Return a loaded diarization backend matching the effective settings."""
        key = (
            config.diarization.backend,
            config.diarization.model,
            config.diarization.device,
        )
        if self._diarization_key == key and self._diarization is not None:
            logging.getLogger(__name__).info("話者分離バックエンドを再利用: %s/%s/%s", *key)
            return self._diarization
        if self._diarization is not None and self._diarization_key is not None:
            self._diarization.unload()
            self._diarization = None
        self._diarization = self._diarization or self._provided_diarization
        self._diarization = self._diarization or create_diarization_backend(
            config.diarization.backend, self._token_provider
        )
        verify_expected_cuda_identity("diarization", config.diarization.device)
        self._diarization.load(config.diarization.model, config.diarization.device)
        self._diarization_key = key
        logging.getLogger(__name__).info("話者分離バックエンドをロード: %s/%s/%s", *key)
        return self._diarization

    def reset_diarization(self) -> None:
        """Unload a failed attempt while allowing an injected backend to be reloaded."""
        if self._diarization is not None:
            self._diarization.unload()
        self._diarization = None
        self._diarization_key = None

    @property
    def provided_diarization_name(self) -> str | None:
        """Expose the injected backend identity for dependency-isolated execution."""
        return None if self._provided_diarization is None else self._provided_diarization.name

    def close(self) -> None:
        """Release all loaded model resources."""
        if self._asr is not None:
            self._asr.unload()
            self._asr = None
            self._asr_key = None
        if self._diarization is not None:
            self._diarization.unload()
            self._diarization = None
            self._diarization_key = None


def run_pipeline(
    input_path: Path,
    config: Config,
    *,
    progress: ProgressCallback | None = None,
    cancel: CancelToken | None = None,
    token_provider: TokenProvider | None = None,
    asr_backend: ASRBackend | None = None,
    diarization_backend: DiarizationBackend | None = None,
    backend_pool: BackendPool | None = None,
    job_store: JobStore | None = None,
    calibration_store: CalibrationStore | None = None,
    resume: bool = True,
    force: bool = False,
    force_unlock: bool = False,
    output_stem: str | None = None,
) -> PipelineOutcome:
    """Run or resume all stages for one audio/video input.

    ``output_stem`` is not a setting (it is deliberately outside Config and the stage
    hashes): the v1 worker passes the exact artifact stem of a per-job output directory.
    """
    validate_asr_configuration(config)
    _validate_input(input_path)
    if backend_pool is not None and (asr_backend is not None or diarization_backend is not None):
        raise ValueError("backend_pool と個別 backend は同時に指定できません。")

    selected_token_provider = token_provider or default_token_provider()
    selected_store = job_store or JobStore(config.effective_job_dir)
    job = selected_store.open(input_path)
    hashes = stage_config_hashes(config, job.manifest.input.hash)
    owns_pool = backend_pool is None
    pool = backend_pool or BackendPool(
        selected_token_provider,
        asr_backend=asr_backend,
        diarization_backend=diarization_backend,
    )
    executed_stages: list[str] = []
    stage_durations: dict[str, float] = {}
    selected_calibration_store = calibration_store or CalibrationStore()
    try:
        job_log_level = "debug" if config.general.log_level == "debug" else "info"
        with (
            job.lock(force=force_unlock),
            job_log(job.root / "utteran.log", job_log_level),
            execution_context(job.manifest.job_id),
        ):
            logging.getLogger(__name__).info("ジョブ開始: %s", job.manifest.job_id)
            structured_event("job_started", job_id=job.manifest.job_id)
            job.reconcile(hashes, force=force or not resume)
            if progress is not None:
                planned = [stage for stage in STAGES if not job.is_done(stage, hashes[stage])]
                progress(
                    ProgressEvent(
                        "job",
                        0.0,
                        event_type="job_resolved",
                        details={
                            "job_id": job.manifest.job_id,
                            "resumed": bool(resume and len(planned) < len(STAGES)),
                            "stages": planned,
                        },
                    )
                )
            result = _run_stages(
                job,
                input_path,
                config,
                hashes,
                pool,
                selected_token_provider,
                executed_stages,
                stage_durations,
                selected_calibration_store,
                progress,
                cancel,
                output_stem,
            )
            output_paths = [Path(path) for path in job.manifest.stages["export"].artifacts]
            logging.getLogger(__name__).info("ジョブ完了: %s", job.manifest.job_id)
            structured_event("job_completed", job_id=job.manifest.job_id)
            return PipelineOutcome(
                result=result,
                output_paths=output_paths,
                job_id=job.manifest.job_id,
                executed_stages=tuple(executed_stages),
                stage_durations=stage_durations,
            )
    finally:
        if owns_pool:
            pool.close()


def _run_stages(
    job: Job,
    input_path: Path,
    config: Config,
    hashes: dict[StageName, str],
    pool: BackendPool,
    token_provider: TokenProvider,
    executed_stages: list[str],
    stage_durations: dict[str, float],
    calibration_store: CalibrationStore,
    progress: ProgressCallback | None,
    cancel: CancelToken | None,
    output_stem: str | None = None,
) -> PipelineResult:
    """Execute pending stages, persisting every transition and artifact."""
    transcription: TranscriptionResult | None = None
    diarization: DiarizationResult | None = None
    result: PipelineResult | None = None
    outcomes: dict[str, StageOutcome] = {
        "audio": "not_reached",
        "asr": "not_reached",
        "diarization": "not_reached",
    }
    try:
        if not job.is_done("audio", hashes["audio"]):
            _staged(
                outcomes,
                cancel,
                "audio",
                "executed",
                lambda: _execute_stage(
                    job,
                    "audio",
                    hashes["audio"],
                    executed_stages,
                    stage_durations,
                    cancel,
                    progress,
                    lambda: normalize_audio(
                        input_path,
                        job.audio_path,
                        ffmpeg_path=config.ffmpeg.path,
                        progress=progress,
                        cancel=cancel,
                    ),
                    lambda path: [cast(Path, path)],
                ),
            )
        else:
            # The existing WAV is trusted through the manifest; it is not re-verified here.
            outcomes["audio"] = "reused"
            _report_skip(progress, "audio")

        asr_reload_failed = False
        if job.is_done("asr", hashes["asr"]):
            transcription = _load_transcription(job)
            if transcription is not None:
                outcomes["asr"] = "reused"
                _report_skip(progress, "asr")
            else:
                asr_reload_failed = True
        if transcription is None:
            transcription = cast(
                TranscriptionResult,
                _staged(
                    outcomes,
                    cancel,
                    "asr",
                    "rerun_after_load_failure" if asr_reload_failed else "executed",
                    lambda: _execute_stage(
                        job,
                        "asr",
                        hashes["asr"],
                        executed_stages,
                        stage_durations,
                        cancel,
                        progress,
                        lambda: _transcribe_asr_measured(
                            pool,
                            config,
                            job.audio_path,
                            progress,
                            cancel,
                            calibration_store,
                        ),
                        lambda value: [
                            job.write_intermediate(
                                "asr", cast(TranscriptionResult, value).to_dict()
                            )
                        ],
                    ),
                ),
            )

        diarization_reload_failed = False
        if not config.diarization.enabled:
            # The disabled null payload is the expected cached value, not a load failure.
            if not job.is_done("diarization", hashes["diarization"]):
                _staged(
                    outcomes,
                    cancel,
                    "diarization",
                    "disabled",
                    lambda: _execute_stage(
                        job,
                        "diarization",
                        hashes["diarization"],
                        executed_stages,
                        stage_durations,
                        cancel,
                        progress,
                        lambda: None,
                        lambda _value: [job.write_intermediate("diarization", None)],
                    ),
                )
            else:
                outcomes["diarization"] = "disabled"
                _report_skip(progress, "diarization")
        else:
            if job.is_done("diarization", hashes["diarization"]):
                diarization = _load_diarization(job)
                if diarization is not None:
                    outcomes["diarization"] = "reused"
                    _report_skip(progress, "diarization")
                else:
                    diarization_reload_failed = True
            if diarization is None:
                diarization = cast(
                    DiarizationResult,
                    _staged(
                        outcomes,
                        cancel,
                        "diarization",
                        "rerun_after_load_failure" if diarization_reload_failed else "executed",
                        lambda: _run_diarization_stage(
                            job,
                            config,
                            hashes,
                            pool,
                            token_provider,
                            executed_stages,
                            stage_durations,
                            calibration_store,
                            progress,
                            cancel,
                        ),
                    ),
                )

        if job.is_done("merge", hashes["merge"]):
            result = _load_merged(job)
            _report_skip(progress, "merge")
        if result is None:
            result = cast(
                PipelineResult,
                _execute_stage(
                    job,
                    "merge",
                    hashes["merge"],
                    executed_stages,
                    stage_durations,
                    cancel,
                    progress,
                    lambda: _merge_result(input_path, transcription, diarization, config, progress),
                    lambda value: [
                        job.write_intermediate("merge", cast(PipelineResult, value).to_dict())
                    ],
                ),
            )

        if not job.is_done("export", hashes["export"]):
            exported = cast(
                list[Path],
                _execute_stage(
                    job,
                    "export",
                    hashes["export"],
                    executed_stages,
                    stage_durations,
                    cancel,
                    progress,
                    lambda: _export_result(result, config, progress, output_stem),
                    lambda value: cast(list[Path], value),
                ),
            )
            job.write_presentation(
                output_dir=config.general.output_dir,
                formats=config.output.formats,
                speaker_labels=config.output.speaker_labels,
                outputs=exported,
            )
        else:
            _report_skip(progress, "export")
            _report_outputs(progress, job.manifest.stages["export"].artifacts)
        return result
    finally:
        # One record per attempt, also on failure or cancellation. Sinks decide whether
        # the parent advertised wire revision 2; without a sink this is a no-op.
        if diagnostics_enabled():
            record_diagnostic(
                StageOutcomeDiagnostic(
                    audio=outcomes["audio"],
                    asr=outcomes["asr"],
                    diarization=outcomes["diarization"],
                )
            )


def _staged(
    outcomes: dict[str, StageOutcome],
    cancel: CancelToken | None,
    stage: str,
    success: StageOutcome,
    call: Callable[[], object],
) -> object:
    """Record how one stage ended: success label, failed, or unobservable on cancel.

    A cancel already pending before the stage starts leaves it ``not_reached``.
    """
    _check_cancel(cancel)
    try:
        value = call()
    except (CancelledError, KeyboardInterrupt):
        # An interrupted stage is neither proven executed nor proven failed.
        outcomes[stage] = "unobservable"
        raise
    except BaseException:
        outcomes[stage] = "failed"
        raise
    outcomes[stage] = success
    return value


def _run_diarization_stage(
    job: Job,
    config: Config,
    hashes: dict[StageName, str],
    pool: BackendPool,
    token_provider: TokenProvider,
    executed_stages: list[str],
    stage_durations: dict[str, float],
    calibration_store: CalibrationStore,
    progress: ProgressCallback | None,
    cancel: CancelToken | None,
) -> object:
    """Preflight and execute an enabled diarization stage."""
    preflight_diarization_backend(
        config.diarization.backend,
        config.diarization.model,
        token_provider,
    )
    return _execute_stage(
        job,
        "diarization",
        hashes["diarization"],
        executed_stages,
        stage_durations,
        cancel,
        progress,
        lambda: _diarize_with_memory_guard(
            pool,
            config,
            job.audio_path,
            progress,
            cancel,
            calibration_store,
        ),
        lambda value: [
            job.write_intermediate("diarization", cast(DiarizationResult, value).to_dict())
        ],
    )


def _execute_stage(
    job: Job,
    stage: StageName,
    config_hash: str,
    executed_stages: list[str],
    stage_durations: dict[str, float],
    cancel: CancelToken | None,
    progress: ProgressCallback | None,
    operation: Callable[[], object],
    artifacts: Callable[[object], list[Path]],
) -> object:
    """Persist one pending/running/done/failed state machine transition."""
    _check_cancel(cancel)
    job.start_stage(stage, config_hash)
    executed_stages.append(stage)
    logging.getLogger(__name__).info("ステージ開始: %s", stage)
    if progress is not None:
        progress(ProgressEvent(stage, 0.0, event_type="stage_start"))
    started = time.perf_counter()
    try:
        value = operation()
        _check_cancel(cancel)
        paths = artifacts(value)
        job.complete_stage(stage, config_hash, paths)
        elapsed = time.perf_counter() - started
        stage_durations[stage] = elapsed
        logging.getLogger(__name__).info("ステージ完了: %s (%.3f秒)", stage, elapsed)
        structured_event("stage_completed", stage=stage, duration_seconds=elapsed)
        if progress is not None:
            progress(
                ProgressEvent(
                    stage,
                    1.0,
                    1.0,
                    event_type="stage_done",
                    duration_seconds=elapsed,
                )
            )
            if stage == "export":
                for path in paths:
                    progress(
                        ProgressEvent(
                            stage,
                            1.0,
                            1.0,
                            event_type="output_written",
                            details={"path": str(path), "format": path.suffix.lstrip(".")},
                        )
                    )
        return value
    except (CancelledError, KeyboardInterrupt):
        job.interrupt_stage(stage)
        logging.getLogger(__name__).info("ステージ中断: %s", stage)
        structured_event("stage_interrupted", stage=stage)
        raise
    except Exception as exc:
        job.fail_stage(stage, config_hash, mask_secrets(str(exc)))
        logging.getLogger(__name__).error("ステージ失敗: %s: %s", stage, exc)
        structured_event(
            "stage_error",
            level=logging.ERROR,
            stage=stage,
            error_class=type(exc).__name__,
            cause_class=type(exc.__cause__).__name__ if exc.__cause__ is not None else None,
        )
        raise


def _load_transcription(job: Job) -> TranscriptionResult | None:
    """Restore compatible ASR data or request recomputation."""
    payload = job.read_intermediate("asr")
    return (
        TranscriptionResult.from_dict(cast(dict[str, object], payload))
        if isinstance(payload, dict)
        else None
    )


def _load_diarization(job: Job) -> DiarizationResult | None:
    """Restore compatible diarization data, including the disabled null value."""
    payload = job.read_intermediate("diarization")
    return (
        DiarizationResult.from_dict(cast(dict[str, object], payload))
        if isinstance(payload, dict)
        else None
    )


def _load_merged(job: Job) -> PipelineResult | None:
    """Restore a compatible merged result."""
    payload = job.read_intermediate("merge")
    return (
        PipelineResult.from_dict(cast(dict[str, object], payload))
        if isinstance(payload, dict)
        else None
    )


def _merge_result(
    input_path: Path,
    transcription: TranscriptionResult,
    diarization: DiarizationResult | None,
    config: Config,
    progress: ProgressCallback | None,
) -> PipelineResult:
    """Align speaker turns and create the persistent merged result."""
    if progress is not None:
        progress(ProgressEvent("merge", 0.0, 1.0, "話者を割り当てています"))
    if diarization is None:
        segments = [_copy_segment(segment) for segment in transcription.segments]
    else:
        structured_event(
            "diarization_statistics",
            regular=speaker_turn_statistics(diarization.turns),
            exclusive=(
                None
                if diarization.exclusive_turns is None
                else speaker_turn_statistics(diarization.exclusive_turns)
            ),
        )
        segments, alignment_statistics = align_transcription_with_statistics(
            transcription,
            diarization,
            AlignmentOptions(
                max_nearest_distance=config.alignment.max_nearest_distance,
                min_segment_duration=config.alignment.min_segment_duration,
                min_segment_words=config.alignment.min_segment_words,
                speaker_switch_penalty=config.alignment.speaker_switch_penalty,
                silence_switch_threshold=config.alignment.silence_switch_threshold,
                min_clear_turn_duration=config.alignment.min_clear_turn_duration,
                max_same_speaker_bridge_gap=config.alignment.max_same_speaker_bridge_gap,
                unknown_emission_score=config.alignment.unknown_emission_score,
                min_unknown_duration=config.alignment.min_unknown_duration,
                min_unknown_characters=config.alignment.min_unknown_characters,
                max_unsupported_fragment_duration=(
                    config.alignment.max_unsupported_fragment_duration
                ),
                max_unsupported_fragment_characters=(
                    config.alignment.max_unsupported_fragment_characters
                ),
                min_fragment_speaker_overlap=config.alignment.min_fragment_speaker_overlap,
                merge_gap=config.alignment.merge_gap,
                renumber_speakers=config.alignment.renumber_speakers,
                boundary_snap_enabled=config.alignment.boundary_snap_enabled,
                boundary_snap_unit=config.alignment.boundary_snap_unit,
                boundary_snap_max_characters=config.alignment.boundary_snap_max_characters,
                boundary_snap_max_gap=config.alignment.boundary_snap_max_gap,
                fallback_characters_per_second=(config.alignment.fallback_characters_per_second),
                fallback_duration_padding=config.alignment.fallback_duration_padding,
                fallback_min_duration=config.alignment.fallback_min_duration,
            ),
        )
        structured_event("alignment_statistics", **alignment_statistics)
    if progress is not None:
        progress(ProgressEvent("merge", 1.0, 1.0, "話者割当が完了しました"))
    return PipelineResult(
        input_path=input_path.resolve(),
        transcription=transcription,
        diarization=diarization,
        segments=segments,
        created_at=datetime.now().astimezone().isoformat(),
    )


def _export_result(
    result: PipelineResult,
    config: Config,
    progress: ProgressCallback | None,
    output_stem: str | None = None,
) -> list[Path]:
    """Export a merged result using only backend-neutral common models."""
    if progress is not None:
        progress(ProgressEvent("export", 0.0, 1.0, "出力ファイルを生成しています"))
    output_paths = export_all(
        result,
        config.general.output_dir,
        config.output.formats,
        ExportOptions(
            speaker_labels=config.output.speaker_labels,
            show_speaker=config.output.show_speaker,
            srt_bom=config.output.srt_bom,
            newline=config.output.newline,
        ),
        stem=output_stem,
    )
    if progress is not None:
        progress(ProgressEvent("export", 1.0, 1.0, "出力が完了しました"))
    return output_paths


def _asr_options(config: Config, backend_name: str | None = None) -> ASROptions:
    """Build backend-neutral ASR options from effective settings."""
    word_timestamps = True
    if (backend_name or config.asr.backend) == "whisper-cpp":
        word_timestamps = config.asr.word_timestamps == "always" or (
            config.asr.word_timestamps == "auto" and config.diarization.enabled
        )
    return ASROptions(
        language=config.asr.language,
        initial_prompt=config.asr.initial_prompt,
        vad_filter=config.asr.vad_filter,
        beam_size=config.asr.beam_size,
        condition_on_previous_text=config.asr.condition_on_previous_text,
        word_timestamps=word_timestamps,
    )


def _transcribe_asr(
    pool: BackendPool,
    config: Config,
    audio_path: Path,
    progress: ProgressCallback | None,
    cancel: CancelToken | None,
) -> TranscriptionResult:
    """Resolve the pooled backend once so reuse logging and options stay accurate."""
    backend = pool.asr(config)
    return backend.transcribe(
        audio_path,
        _asr_options(config, backend.name),
        progress,
        cancel,
    )


def _transcribe_asr_measured(
    pool: BackendPool,
    config: Config,
    audio_path: Path,
    progress: ProgressCallback | None,
    cancel: CancelToken | None,
    calibration_store: CalibrationStore,
) -> TranscriptionResult:
    """Record a successful ASR stage separately from diarization."""
    started = time.perf_counter()
    with measure_peak() as monitor:
        result = _transcribe_asr(pool, config, audio_path, progress, cancel)
    elapsed = time.perf_counter() - started
    minutes = _wav_minutes(audio_path)
    audio_seconds = minutes * 60.0
    structured_event(
        "asr_timing",
        backend=result.backend,
        model=result.model_id,
        device=result.device,
        duration_seconds=elapsed,
        audio_seconds=audio_seconds,
        realtime_factor=(elapsed / audio_seconds if audio_seconds > 0 else None),
    )
    if monitor.peak_bytes is not None and minutes > 0:
        _record_calibration(
            calibration_store,
            "asr",
            result.backend,
            result.device,
            minutes,
            monitor.peak_bytes,
            scope=calibration_scope(result.device, result.model_id),
            metric="process_working_set",
        )
    return result


def _diarize_with_memory_guard(
    pool: BackendPool,
    config: Config,
    audio_path: Path,
    progress: ProgressCallback | None,
    cancel: CancelToken | None,
    calibration_store: CalibrationStore,
) -> DiarizationResult:
    """Warn from estimates; only a real runtime OOM may trigger the auto-only CPU retry."""
    pool.release_asr_for_diarization()
    requested = config.diarization.device
    selected = _resolve_diarization_device(config, pool)
    minutes = _wav_minutes(audio_path)
    backend_name = pool.provided_diarization_name or config.diarization.backend
    decision = plan_diarization_memory(
        guard=config.diarization.memory_guard,
        requested_device=requested,
        selected_device=selected,
        backend=backend_name,
        audio_minutes=minutes,
        safety_margin=config.diarization.memory_safety_margin,
        store=calibration_store,
        scope=calibration_scope(selected, config.diarization.model),
    )
    _report_memory_decision(decision, config.diarization.memory_guard, progress)
    _record_memory_decision(decision, config.diarization.memory_guard)
    effective = config.model_copy(deep=True)
    effective.diarization.device = selected
    fallback: dict[str, str] | None = None
    try:
        result, peak, device_peak = _run_diarization_attempt(
            pool, effective, audio_path, progress, cancel, calibration_store, minutes
        )
        oom_retry = False
    except VramExhaustedError as exc:
        may_retry = (
            config.diarization.memory_guard in {"auto", "off"}
            and requested == "auto"
            and selected.startswith(("cuda", "xpu"))
        )
        if not may_retry:
            raise VramExhaustedError(
                f"{exc} 明示deviceまたはmemory_guard={config.diarization.memory_guard}のため"
                "自動退避は行いません。"
            ) from None
        logging.getLogger(__name__).warning(
            "話者分離OOMを捕捉したためCPUへ1回だけ再試行します: %s", exc
        )
        if progress is not None:
            progress(
                ProgressEvent(
                    "diarization",
                    0.0,
                    None,
                    "メモリ不足のためCPUで再試行します",
                    event_type="warning",
                )
            )
        pool.reset_diarization()
        effective.diarization.device = "cpu"
        result, peak, device_peak = _run_diarization_attempt(
            pool,
            effective,
            audio_path,
            progress,
            cancel,
            calibration_store,
            minutes,
            record_calibration=False,
        )
        fallback = {
            "from": selected,
            "to": "cpu",
            "reason": str(exc),
            "trigger": "oom",
        }
        oom_retry = True
    result.memory = {
        "guard": config.diarization.memory_guard,
        "requested_device": requested,
        "selected_device": selected,
        "effective_device": result.device,
        "assessment": _assessment_dict(decision.assessment),
        "fallback": fallback,
        "oom_retry": oom_retry,
        "peak_working_set_bytes": peak,
        "peak_device_bytes": device_peak,
        "peak_device_metric": None if device_peak is None else "device_allocator_peak",
    }
    return result


def _run_diarization_attempt(
    pool: BackendPool,
    config: Config,
    audio_path: Path,
    progress: ProgressCallback | None,
    cancel: CancelToken | None,
    calibration_store: CalibrationStore,
    minutes: float,
    *,
    record_calibration: bool = True,
) -> tuple[DiarizationResult, int | None, int | None]:
    used_device = config.diarization.device
    with measure_peak() as monitor, measure_device_peak(used_device) as device_monitor:
        result = pool.diarization(config).diarize(
            audio_path, _diarization_options(config), progress, cancel
        )
    peak = monitor.peak_bytes
    device_peak = device_monitor.peak_bytes
    # The allocator peak was measured on one concrete (kind, index); a backend that
    # reports any other device or index (e.g. measured cuda:0, ran cuda:1) gets none.
    if _concrete_device(result.device) != _concrete_device(used_device):
        device_peak = None
    if record_calibration and minutes > 0:
        scope = calibration_scope(result.device, config.diarization.model)
        if peak is not None:
            _record_calibration(
                calibration_store,
                "diarization",
                result.backend,
                result.device,
                minutes,
                peak,
                scope=scope,
                metric="process_working_set",
            )
        if device_peak is not None and device_kind(result.device) in {"cuda", "xpu"}:
            _record_calibration(
                calibration_store,
                "diarization",
                result.backend,
                result.device,
                minutes,
                device_peak,
                scope=scope,
                metric="device_allocator_peak",
            )
    return result, peak, device_peak


def _concrete_device(device: str) -> tuple[str, int | None]:
    """(kind, index) as torch addresses it: bare "cuda"/"xpu" is index 0."""
    kind = device_kind(device)
    if kind not in {"cuda", "xpu"}:
        return kind, None
    suffix = device.partition(":")[2] or "0"
    return kind, int(suffix) if suffix.isdigit() else None


def _record_calibration(store: CalibrationStore, *args: Any, **kwargs: Any) -> None:
    """Calibration is advisory: a failed write must never fail a finished stage."""
    try:
        store.record(*args, **kwargs)
    except OSError as exc:
        logging.getLogger(__name__).warning(
            "メモリ校正の記録を保存できませんでした (%s)", type(exc).__name__
        )


def _resolve_diarization_device(config: Config, pool: BackendPool) -> str:
    if config.diarization.device != "auto":
        return config.diarization.device
    if pool.provided_diarization_name is not None:
        return "cpu"
    if config.diarization.backend == "pyannote":
        from utteran.diarization.pyannote import PyannoteBackend

        return PyannoteBackend.resolve_device("auto")
    return "cpu"


def _report_memory_decision(
    decision: MemoryDecision,
    guard: str,
    progress: ProgressCallback | None,
) -> None:
    assessment = decision.assessment
    if assessment is None:
        return
    detail = _format_assessment(assessment)
    # Estimates are advisory (H2-C P1-1): they warn, never refuse or move the run.
    if assessment.status in {"danger", "unknown"}:
        message = f"話者分離メモリ警告 (memory_guard={guard}): {detail}"
        logging.getLogger(__name__).warning(message)
        if progress is not None:
            progress(ProgressEvent("diarization", 0.0, None, message, event_type="warning"))


_BUDGET_SOURCES = {
    "cuda-free-vram": "cuda_free_vram",
    "min(xpu-limit,system-available)": "xpu_limit_or_system_available",
    "system-available": "system_available",
    "unknown": "unknown",
}
_MEMORY_REASONS = frozenset(
    {
        "no_model",
        "budget_unknown",
        "metric_mismatch",
        "base_exceeds_capacity",
        "base_exceeds_available",
        "near_budget",
        "within_budget",
    }
)


def _record_memory_decision(decision: MemoryDecision, guard: str) -> None:
    """Typed, value-bounded attempt record of the advisory guard (H6-D; revision 3).

    Only fixed classes and byte counts: no path, device identity or reason text.
    """
    if not diagnostics_enabled():
        return
    assessment = decision.assessment
    kind = device_kind_class(decision.selected_device)
    selected_guard = guard if guard in {"auto", "warn", "off"} else "auto"
    fields: dict[str, object] = {"guard": selected_guard, "device_kind": kind}
    if assessment is None:
        fields.update(status="not_assessed", reason="guard_off" if guard == "off" else "other")
        _record_memory_fields(fields)
        return
    budget = assessment.budget
    model = assessment.model

    def count(value: int | None) -> int | None:
        return value if isinstance(value, int) and value >= 0 else None

    model_source = None
    if model is not None:
        model_source = (
            "local_calibration"
            if model.source == "local-calibration"
            else "bundled_default"
            if model.source.startswith("phase3d-")
            else "other"
        )
    fields.update(
        {
            "status": assessment.status,
            "reason": assessment.code if assessment.code in _MEMORY_REASONS else "other",
            "estimate_bytes": count(assessment.estimate_bytes),
            "base_bytes": count(assessment.base_bytes),
            "budget_bytes": count(budget.usable_bytes),
            "capacity_bytes": count(budget.capacity_bytes),
            "safety_margin": (budget.safety_margin if 0.0 <= budget.safety_margin <= 1.0 else None),
            "budget_source": _BUDGET_SOURCES.get(budget.source, "other"),
            "budget_metric": budget.metric,
            "model_source": model_source,
            "model_metric": None if model is None else model.metric,
            "model_sample_count": None if model is None else count(model.sample_count),
            "comparable": assessment.comparable,
        }
    )
    _record_memory_fields(fields)


def _record_memory_fields(fields: dict[str, object]) -> None:
    # A diagnostic is never allowed to fail the stage it describes.
    try:
        observation = MemoryAssessmentDiagnostic.model_validate(fields)
    except ValidationError:
        return
    record_diagnostic(observation)


def _format_assessment(assessment: MemoryAssessment) -> str:
    estimate = (
        "不明"
        if assessment.estimate_bytes is None
        else f"{assessment.estimate_bytes / GIB:.2f} GiB"
    )
    budget = (
        "不明"
        if assessment.budget.usable_bytes is None
        else f"{assessment.budget.usable_bytes / GIB:.2f} GiB"
    )
    return (
        f"判定={assessment.status}, 推定={estimate}, 予算={budget}, "
        f"指標={assessment.budget.metric}, 理由={assessment.reason}"
    )


def _assessment_dict(assessment: MemoryAssessment | None) -> dict[str, object] | None:
    if assessment is None:
        return None
    return {
        "status": assessment.status,
        "estimate_bytes": assessment.estimate_bytes,
        "base_bytes": assessment.base_bytes,
        "budget_bytes": assessment.budget.usable_bytes,
        "safety_margin": assessment.budget.safety_margin,
        "budget_source": assessment.budget.source,
        "budget_metric": assessment.budget.metric,
        "capacity_bytes": assessment.budget.capacity_bytes,
        "comparable": assessment.comparable,
        "model_metric": None if assessment.model is None else assessment.model.metric,
        "model_source": None if assessment.model is None else assessment.model.source,
        "reason": assessment.reason,
    }


def _wav_minutes(path: Path) -> float:
    try:
        with wave.open(str(path), "rb") as wav:
            return wav.getnframes() / wav.getframerate() / 60.0
    except (EOFError, OSError, wave.Error, ZeroDivisionError):
        return 0.0


def _diarization_options(config: Config) -> DiarizationOptions:
    """Build backend-neutral speaker constraints from zero-as-auto settings."""
    return DiarizationOptions(
        num_speakers=_positive_or_none(config.diarization.num_speakers),
        min_speakers=_positive_or_none(config.diarization.min_speakers),
        max_speakers=_positive_or_none(config.diarization.max_speakers),
    )


def _validate_input(input_path: Path) -> None:
    """Reject absent or non-file inputs before creating a job."""
    if not input_path.exists():
        raise InputFileNotFoundError(f"入力ファイルが見つかりません: {input_path}")
    if not input_path.is_file():
        raise UnsupportedInputError(f"単一の音声または動画ファイルを指定してください: {input_path}")


def _report_skip(progress: ProgressCallback | None, stage: StageName) -> None:
    """Expose resume decisions to CLI and future GUI consumers."""
    if progress is not None:
        progress(
            ProgressEvent(
                stage,
                1.0,
                1.0,
                f"{stage} は完了済みのためスキップ",
                event_type="stage_done",
                skipped=True,
            )
        )
    logging.getLogger(__name__).info("ステージ再利用: %s", stage)


def _report_outputs(progress: ProgressCallback | None, paths: list[str]) -> None:
    """Report reusable exports so GUI consumers can still present completed files."""
    if progress is None:
        return
    for raw_path in paths:
        path = Path(raw_path)
        progress(
            ProgressEvent(
                "export",
                1.0,
                1.0,
                event_type="output_written",
                details={"path": str(path), "format": path.suffix.lstrip(".")},
            )
        )


def _positive_or_none(value: int) -> int | None:
    """Translate TOML's zero-as-auto convention to backend option None."""
    return value if value > 0 else None


def _check_cancel(cancel: CancelToken | None) -> None:
    """Raise promptly at pipeline stage boundaries."""
    if cancel is not None:
        cancel.raise_if_cancelled()


def _copy_segment(segment: Segment) -> Segment:
    """Keep the no-diarization output independent from ASR containers."""
    return Segment(
        start=segment.start,
        end=segment.end,
        text=segment.text,
        words=list(segment.words),
        speaker=segment.speaker,
    )
