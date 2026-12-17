"""Allowlisted observables for private, attempt-correlated diagnostics."""

from __future__ import annotations

from typing import Annotated, Any, ClassVar, Literal, cast, get_args

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    StrictBool,
    model_serializer,
)

from utteran_contracts.engines import NativeVariant

DIAGNOSTICS_ENV = "UTTERAN_WORKER_DIAGNOSTICS"
# Diagnostics wire revision. The parent advertises the newest revision it can parse
# through ``DIAGNOSTICS_ENV``: "1" = legacy kinds only (native, native_inputs, ffmpeg,
# worker_configuration, worker_phase); "2" = legacy kinds plus ``stage_outcome`` and
# ``diarization_device``. Any other value disables diagnostics. A worker never emits a
# kind the parent did not advertise; the parent accepts both revisions. The revision-2
# ffmpeg fields are omitted when unset, so revision-1 frames keep the legacy shape.
# "3" (0.1.80, H6-D) = revision 2 plus the job-only kinds ``asr_runtime``,
# ``gpu_identity`` and ``memory_assessment`` (``JobDiagnostic``). They exist only on the
# worker wire: the Setup smoke trace keeps the revision-2 ``Diagnostic`` union.
DIAGNOSTICS_REVISION_LEGACY = "1"
DIAGNOSTICS_REVISION_STAGES = "2"
DIAGNOSTICS_REVISION_JOB = "3"
# Reserved exit evidence that a child could not confirm its own descendants exited.
# It must not collide with codes a crash produces on its own, or an ordinary native
# crash would hold the shared heavy slot for good: 0-2 (Python), 3 (MSVC abort(),
# std::terminate, os.abort on Windows), 64-78 (sysexits), 120 (Python flush at exit),
# 126+ (shell conventions, 128+N signals).
WORKER_CHILD_EXIT_UNCONFIRMED = 86

Count = Annotated[int, Field(strict=True, ge=0, le=2**63 - 1)]
ExitCode = Annotated[int, Field(strict=True, ge=-(2**31), le=2**32 - 1)]
Sha256 = Annotated[str, Field(strict=True, pattern=r"^[a-f0-9]{64}$")]
Route = Literal["cpu", "vulkan", "openvino-gpu", "unknown"]
WorkerPhase = Literal[
    "accepted",
    "configuration",
    "input",
    "preflight",
    "backend_init",
    "audio",
    "asr",
    "diarization",
    "merge",
    "export",
    "artifact",
    "control",
]
WorkerFailureClass = Literal[
    "protocol",
    "cancelled",
    "memory",
    "model",
    "dependency",
    "configuration",
    "input",
    "decode",
    "filesystem",
    "job",
    "validation",
    "runtime",
    "unknown",
    "child_exit_unconfirmed",
]


class _Diagnostic(BaseModel):
    model_config = ConfigDict(
        strict=True,
        extra="forbid",
        frozen=True,
        hide_input_in_errors=True,
        allow_inf_nan=False,
    )


class NativeDiagnostic(_Diagnostic):
    kind: Literal["native"] = "native"
    status: Literal[
        "completed",
        "cancelled",
        "asset_missing",
        "output_invalid",
        "unobserved",
        "child_exit_unconfirmed",
        "launch_failed",
        "stderr_read_failed",
        "stdin_write_failed",
        "stderr_drain_timeout",
        "child_exit_nonzero",
        "route_unverified",
        "device_unverified",
        "failed",
        "not_executed",
        "vad_no_speech",
    ]
    variant: NativeVariant | None = None
    returncode: ExitCode | None = None
    expected_encoder: Route | None = None
    expected_decoder: Route | None = None
    observed_encoder: Route | None = None
    observed_decoder: Route | None = None
    encoder_markers: Count | None = None
    decoder_markers: Count | None = None
    gpu_count: Count | None = None
    device_markers: Count | None = None
    adapter_available: StrictBool | None = None
    device_identity_match: StrictBool | None = None
    vad_speech_segments: Count | None = None
    input_too_short: StrictBool | None = None


class NativeInputsDiagnostic(_Diagnostic):
    kind: Literal["native_inputs"] = "native_inputs"
    variant: NativeVariant | None = None
    vad_enabled: StrictBool | None = None
    vad_asset_present: StrictBool | None = None
    duration_ms: Count | None = None
    frames: Count | None = None
    silent: StrictBool | None = None
    sample_rate: Count | None = None
    native_sha256: Sha256 | None = None
    runtime_sha256: Sha256 | None = None
    hardware_sha256: Sha256 | None = None
    model_identity_sha256: Sha256 | None = None
    native_libraries_identity_sha256: Sha256 | None = None
    vad_model_sha256: Sha256 | None = None
    vad_threshold: Annotated[float, Field(ge=0, le=1)] | None = None
    vad_min_speech_ms: Count | None = None
    vad_min_silence_ms: Count | None = None
    word_timestamps: StrictBool | None = None
    flash_attention_disabled: StrictBool | None = None
    beam_size: Count | None = None
    threads: Count | None = None
    no_context: StrictBool | None = None


class FFmpegDiagnostic(_Diagnostic):
    kind: Literal["ffmpeg"] = "ffmpeg"
    status: Literal[
        "completed",
        "missing",
        "launch_failed",
        "decode_failed",
        "timeout",
        "cancelled",
        "child_exit_unconfirmed",
        "failed",
        "unobserved",
    ]
    returncode: ExitCode | None = None
    # errno class of an OSError at launch; never the message or a path.
    launch_error: Literal["not_found", "permission", "other"] | None = None
    # True when FFmpeg exited 0 but produced no samples (status stays decode_failed).
    output_empty: StrictBool | None = None

    REVISION_2_FIELDS: ClassVar[tuple[str, ...]] = ("launch_error", "output_empty")

    @model_serializer(mode="wrap")
    def _omit_unset_revision_2_fields(
        self, handler: SerializerFunctionWrapHandler
    ) -> dict[str, Any]:
        data: dict[str, Any] = handler(self)
        for name in self.REVISION_2_FIELDS:
            if data.get(name) is None:
                data.pop(name, None)
        return data

    def legacy(self) -> FFmpegDiagnostic:
        """The same observation without revision-2 evidence (for a revision-1 parent)."""
        return self.model_copy(update=dict.fromkeys(self.REVISION_2_FIELDS))


class WorkerConfigurationDiagnostic(_Diagnostic):
    kind: Literal["worker_configuration"] = "worker_configuration"
    model_id_sha256: Sha256
    vad_enabled: StrictBool
    word_timestamps: Literal["auto", "always", "never"]
    beam_size: Annotated[int, Field(strict=True, ge=1, le=100)]
    diarization_enabled: StrictBool


class WorkerPhaseDiagnostic(_Diagnostic):
    kind: Literal["worker_phase"] = "worker_phase"
    phase: WorkerPhase
    failure: WorkerFailureClass | None = None


StageOutcome = Literal[
    "executed",
    "reused",
    "rerun_after_load_failure",
    "disabled",
    "not_reached",
    "failed",
    "unobservable",
]
DeviceKind = Literal["cpu", "cuda", "xpu", "other"]


class StageOutcomeDiagnostic(_Diagnostic):
    """Per-attempt stage outcome (wire revision 2): executed vs. reused vs. disabled."""

    kind: Literal["stage_outcome"] = "stage_outcome"
    audio: StageOutcome = "not_reached"
    asr: StageOutcome = "not_reached"
    diarization: StageOutcome = "not_reached"


class DiarizationDeviceDiagnostic(_Diagnostic):
    """Circumstantial diarization device evidence (wire revision 2).

    Tensor placement and allocated memory are not proof of kernel execution, so
    ``kernel_execution`` is always ``unknown``.
    """

    kind: Literal["diarization_device"] = "diarization_device"
    requested_kind: DeviceKind
    selected_kind: DeviceKind
    selected_index: Count | None = None
    auto_fallback_to_cpu: StrictBool
    model_to_completed: StrictBool
    offline_verification: Literal["passed", "failed", "not_run"]
    inference: Literal["not_started", "started", "completed", "failed", "cancelled"]
    device_peak_allocated_bytes: Count | None = None
    kernel_execution: Literal["unknown"] = "unknown"
    dof_warnings: Count = 0


ComputeType = Literal[
    "default",
    "auto",
    "int8",
    "int8_float32",
    "int8_float16",
    "int8_bfloat16",
    "int16",
    "float16",
    "bfloat16",
    "float32",
    "other",
    "unknown",
]
_COMPUTE_TYPES: frozenset[str] = frozenset(get_args(ComputeType)) - {"other", "unknown"}


def compute_type_class(value: object) -> ComputeType:
    """Fixed class of a CTranslate2 compute type; anything else is ``other``."""
    if value is None:
        return "unknown"
    return cast(
        ComputeType, value if isinstance(value, str) and value in _COMPUTE_TYPES else "other"
    )


def device_kind_class(device: object) -> DeviceKind:
    """Fixed device kind (``cuda:1`` -> ``cuda``); anything unrecognised is ``other``."""
    kind = str(device).partition(":")[0] if device is not None else ""
    return cast(DeviceKind, kind if kind in {"cpu", "cuda", "xpu"} else "other")


class AsrRuntimeDiagnostic(_Diagnostic):
    """faster-whisper load result (wire revision 3): requested vs. effective precision.

    ``effective_compute_type`` is what CTranslate2 reported after loading; ``unknown``
    when it could not be read. ``compute_check`` mirrors the #128 acceptance decision.
    """

    kind: Literal["asr_runtime"] = "asr_runtime"
    device_kind: DeviceKind
    device_index: Count | None = None
    requested_compute_type: ComputeType
    effective_compute_type: ComputeType
    compute_check: Literal["accepted", "rejected"]


class GpuIdentityDiagnostic(_Diagnostic):
    """Outcome of the bound physical-GPU check (wire revision 3). Never a UUID/digest.

    The latest check of a target is kept, so a later failing check (the diarization
    load-time PyTorch view, after the driver-API check) replaces an earlier match.
    ``driver_check`` is the CUDA driver API UUID; ``torch_check`` is PyTorch's
    ``get_device_properties().uuid``: ``unavailable`` when this torch has no such
    attribute (the match then rests on the driver API alone), ``error`` when reading it
    raised, ``not_checked`` when that check was not part of this record.
    """

    kind: Literal["gpu_identity"] = "gpu_identity"
    target: Literal["asr", "diarization"]
    result: Literal["matched", "mismatch", "unknown", "device_changed", "not_bound"]
    driver_check: Literal["matched", "mismatch", "unknown", "not_checked"] = "not_checked"
    torch_check: Literal["matched", "mismatch", "unavailable", "error", "not_checked"] = (
        "not_checked"
    )


MemoryReason = Literal[
    "guard_off",
    "no_model",
    "budget_unknown",
    "metric_mismatch",
    "base_exceeds_capacity",
    "base_exceeds_available",
    "near_budget",
    "within_budget",
    "other",
]
BudgetSource = Literal[
    "cuda_free_vram", "xpu_limit_or_system_available", "system_available", "unknown", "other"
]
MemoryMetricClass = Literal["process_working_set", "device_allocator_peak"]


class MemoryAssessmentDiagnostic(_Diagnostic):
    """Advisory pre-run memory guard decision and its basis (wire revision 3).

    Every byte value is an estimate or an OS/allocator reading taken before the run;
    ``None`` means unknown, never zero. ``model_source`` says whether the estimate came
    from this device's own scoped calibration or from a bundled default.
    """

    kind: Literal["memory_assessment"] = "memory_assessment"
    stage: Literal["diarization"] = "diarization"
    guard: Literal["auto", "warn", "off"]
    status: Literal["safe", "danger", "unknown", "not_assessed"]
    reason: MemoryReason
    device_kind: DeviceKind
    estimate_bytes: Count | None = None
    base_bytes: Count | None = None
    budget_bytes: Count | None = None
    capacity_bytes: Count | None = None
    safety_margin: Annotated[float, Field(ge=0, le=1)] | None = None
    budget_source: BudgetSource | None = None
    budget_metric: MemoryMetricClass | None = None
    model_source: Literal["local_calibration", "bundled_default", "other"] | None = None
    model_metric: MemoryMetricClass | None = None
    model_sample_count: Count | None = None
    comparable: StrictBool = False


Diagnostic = Annotated[
    NativeDiagnostic
    | NativeInputsDiagnostic
    | FFmpegDiagnostic
    | WorkerConfigurationDiagnostic
    | WorkerPhaseDiagnostic
    | StageOutcomeDiagnostic
    | DiarizationDeviceDiagnostic,
    Field(discriminator="kind"),
]
JOB_ONLY_DIAGNOSTICS = (AsrRuntimeDiagnostic, GpuIdentityDiagnostic, MemoryAssessmentDiagnostic)
# Worker wire union: every ``Diagnostic`` kind plus the revision-3 job-only kinds.
JobDiagnostic = Annotated[
    NativeDiagnostic
    | NativeInputsDiagnostic
    | FFmpegDiagnostic
    | WorkerConfigurationDiagnostic
    | WorkerPhaseDiagnostic
    | StageOutcomeDiagnostic
    | DiarizationDeviceDiagnostic
    | AsrRuntimeDiagnostic
    | GpuIdentityDiagnostic
    | MemoryAssessmentDiagnostic,
    Field(discriminator="kind"),
]
