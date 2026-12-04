"""#101: private failure report of one B8 setup attempt (``GET .../report``).

Read by the person on their own machine to find out *why* a setup failed. It is not part of
``SetupOperation`` (unchanged) nor of the B9 diagnostics list (unchanged, fixed codes only).

Every value is either a fixed vocabulary, an opaque ID, a number, a time, or *technical text
that was redacted and bounded twice* (once where it was produced, again before it was
stored): an exception message of the setup or B4 smoke child, or an error-marker line of a
setup child. Never part of it: credential preflight output, prompts, glossary terms,
transcripts, audio, environment, argv, stdin, absolute paths or token values. The log file is
named relative to the data root only.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, StrictBool, StrictInt, StrictStr

from utteran_contracts.base import Contract, VersionedContract
from utteran_contracts.control import Revision, Status
from utteran_contracts.setup import (
    ProfileKind,
    SetupErrorCode,
    SetupId,
    StepId,
    StepKind,
    StepReason,
    StepStatus,
)

AttemptId = Annotated[StrictStr, Field(pattern=r"^att_[0-9a-f]{32}$")]
Code = Annotated[StrictStr, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
SafeValue = Annotated[StrictStr, Field(pattern=r"^[A-Za-z0-9._:/+-]{1,128}$")]
TypeName = Annotated[StrictStr, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_.]{0,127}$")]
Text = Annotated[StrictStr, Field(max_length=1000)]
Line = Annotated[StrictStr, Field(max_length=400)]
Millis = Annotated[StrictInt, Field(ge=0)]
ExitCode = Annotated[StrictInt, Field(ge=-(2**31), le=2**32 - 1)]

ExitObserved = Literal["exited", "not_observed", "not_launched", "not_applicable"]
FailureCause = Literal[
    # where the attempt ended, derived from the journal and the private record
    "launch_failed",
    "child_exit_nonzero",
    "child_unconfirmed",
    "pipe_read_failed",
    "verification_failed",
    "smoke_outcome",
    "smoke_protocol_invalid",
    "executor_failed",
    "unsupported_step",
    "cancelled",
    "waiting",
    "unknown",
]
LogState = Literal["available", "missing", "partial", "unavailable", "disabled"]


class ReportStep(Contract):
    step_id: StepId
    kind: StepKind
    target: SafeValue | None
    status: StepStatus
    reason_code: StepReason | None
    exit_code: ExitCode | None
    started_at: AwareDatetime | None
    ended_at: AwareDatetime | None
    duration_ms: Millis | None


class ReportStage(Contract):
    name: Code
    status: Literal["ok", "failed"]
    duration_ms: Millis


class ReportExecution(Contract):
    """The execution the attempt verified (catalog / enum values only)."""

    profile_id: SafeValue | None = None
    recipe_id: SafeValue | None = None
    engine: SafeValue | None = None
    variant: SafeValue | None = None
    device: SafeValue | None = None
    device_index: Annotated[StrictInt, Field(ge=0, le=64)] | None = None
    compute_type: SafeValue | None = None
    model_id: SafeValue | None = None
    execution_path: SafeValue | None = None
    diarization: StrictBool | None = None
    diarization_device: SafeValue | None = None
    diarization_model: SafeValue | None = None
    vad: StrictBool | None = None
    word_timestamps: SafeValue | None = None
    observed_device: SafeValue | None = None
    observed_compute_type: SafeValue | None = None
    observed_encoder: SafeValue | None = None
    observed_decoder: SafeValue | None = None
    hardware_identity: StrictBool | None = None
    runtime_identity: StrictBool | None = None


class ReportFailure(Contract):
    step_id: StepId | None
    step_kind: StepKind | None
    cause: FailureCause
    error_code: SetupErrorCode | None
    reason_code: StepReason | None
    # The B4 smoke child's own outcome code (allowlisted; anything else is "unrecognized").
    child_outcome: Code | None
    evidence: Literal["none", "recorded", "invalidated"] | None
    stage: Code | None
    exit_code: ExitCode | None
    exit_observed: ExitObserved
    exception_types: Annotated[tuple[TypeName, ...], Field(max_length=4)]
    detail: Text | None
    issues: Annotated[tuple[Annotated[StrictStr, Field(max_length=96)], ...], Field(max_length=16)]
    output_summary: Annotated[tuple[Line, ...], Field(max_length=12)]


class ReportLog(Contract):
    state: LogState
    # Relative to the data root, e.g. "logs/setup/setup_<id>.jsonl" (never absolute).
    file: (
        Annotated[StrictStr, Field(pattern=r"^logs/setup/setup_[0-9a-f]{32}(?:\.1)?\.jsonl$")]
        | None
    )
    debug: StrictBool
    write_failures: Annotated[StrictInt, Field(ge=0)]
    invalid_records: Annotated[StrictInt, Field(ge=0)]


class ReportAttempt(Contract):
    id: AttemptId
    number: Revision


class SetupFailureReport(VersionedContract):
    operation_id: SetupId
    revision: Revision
    profile_kind: ProfileKind
    status: Status
    attempt_id: AttemptId | None
    attempt_number: Revision | None
    attempts: Annotated[tuple[ReportAttempt, ...], Field(max_length=200)]
    started_at: AwareDatetime | None
    ended_at: AwareDatetime | None
    duration_ms: Millis | None
    failure: ReportFailure | None
    steps: Annotated[tuple[ReportStep, ...], Field(max_length=64)]
    execution: ReportExecution | None
    stages: Annotated[tuple[ReportStage, ...], Field(max_length=32)]
    log: ReportLog
    generated_at: AwareDatetime


REPORT_MODELS: tuple[type[Contract], ...] = (
    ReportStep,
    ReportStage,
    ReportExecution,
    ReportFailure,
    ReportLog,
    ReportAttempt,
    SetupFailureReport,
)
