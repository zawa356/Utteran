"""Private stage IPC (D1-A): one ASR or diarization stage per child process.

Framing is the B3 worker framing (bounded UTF-8 JSONL, ``schema_version``/
``protocol_version`` == 1). ``stage_revision`` separates this contract from the B3
``execute`` protocol: a B3 worker refuses a stage record and vice versa. Unknown
fields, stages, revisions or values are refused; nothing here is a public DTO.
"""

from __future__ import annotations

import math
from pathlib import PurePath
from typing import Annotated, Any, Literal, Self

from pydantic import Field, JsonValue, TypeAdapter, field_validator, model_validator

from utteran_contracts.worker import Envelope, Identifier, IPCModel, WorkerErrorCode

STAGE_REVISION = 1
# Set only by the launcher for tests / the explicit PoC; enables the synthetic backends.
SYNTHETIC_ENV = "UTTERAN_STAGE_SYNTHETIC"
REQUEST_LIMIT = 1024 * 1024
# A completed record carries the whole stage result (word timestamps of a long
# recording); everything else is far below this read limit.
EVENT_LIMIT = 64 * 1024 * 1024

StageName = Literal["asr", "diarization"]
Text = Annotated[str, Field(strict=True, max_length=32768)]
Name = Annotated[str, Field(strict=True, pattern=r"^[a-z0-9][a-z0-9_.-]{0,63}$")]
Device = Annotated[str, Field(strict=True, pattern=r"^[a-z]{2,16}(:[0-9]{1,2})?$")]
Speaker = Annotated[str, Field(strict=True, min_length=1, max_length=128)]
Seconds = Annotated[float, Field(ge=0)]
StrictBool = Annotated[bool, Field(strict=True)]
Speakers = Annotated[int, Field(strict=True, ge=1, le=64)] | None


class StageEnvelope(Envelope):
    stage_revision: Literal[1] = 1

    @field_validator("stage_revision", mode="before")
    @classmethod
    def exact_revision(cls, value: Any) -> Any:
        if type(value) is not int or value != STAGE_REVISION:
            raise ValueError("unsupported stage revision")
        return value


class ASRStageOptions(IPCModel):
    """Mirror of ``ASROptions`` plus the compute type that ``load`` takes."""

    language: Annotated[str, Field(strict=True, pattern=r"^[A-Za-z-]{2,16}$")] | None
    initial_prompt: Text | None
    vad_filter: StrictBool
    beam_size: Annotated[int, Field(strict=True, ge=1, le=32)]
    condition_on_previous_text: StrictBool
    word_timestamps: StrictBool
    compute_type: Name


class DiarizationStageOptions(IPCModel):
    """Mirror of ``DiarizationOptions``."""

    num_speakers: Speakers
    min_speakers: Speakers
    max_speakers: Speakers


class StageRequest(StageEnvelope):
    type: Literal["stage_request"] = "stage_request"
    request_id: Identifier
    stage: StageName
    backend: Name
    # D1-A: the opaque model reference handed to ``load``. D1-B binds it to the
    # verified local model directory exactly as worker_runtime.explicit_config does.
    model: Annotated[str, Field(strict=True, min_length=1, max_length=32768)]
    device: Device
    # Normalized 16 kHz mono WAV, read-only for the child; checked by digest on both sides.
    audio_path: Annotated[str, Field(strict=True, min_length=1, max_length=32768)]
    audio_sha256: Annotated[str, Field(strict=True, pattern=r"^[0-9a-f]{64}$")]
    asr: ASRStageOptions | None = None
    diarization: DiarizationStageOptions | None = None

    @model_validator(mode="after")
    def matching_options(self) -> Self:
        if (self.stage == "asr") != (self.asr is not None) or (self.stage == "diarization") != (
            self.diarization is not None
        ):
            raise ValueError("options do not match the stage")
        if self.device.startswith("auto"):
            raise ValueError("device must be resolved by the parent")
        path = PurePath(self.audio_path)
        if not path.is_absolute() or ".." in path.parts or "\0" in self.audio_path:
            raise ValueError("audio path must be absolute")
        return self


class StageCancel(StageEnvelope):
    type: Literal["stage_cancel"] = "stage_cancel"
    request_id: Identifier


class StageEvent(StageEnvelope):
    sequence: Annotated[int, Field(strict=True, ge=0)]
    request_id: Identifier | None = None

    @model_validator(mode="after")
    def identity(self) -> Self:
        kind = getattr(self, "type", None)
        if kind == "stage_hello":
            valid = self.request_id is None and self.sequence == 0
        else:
            # Only an error before a valid request may lack the request ID.
            valid = self.request_id is not None or kind == "stage_error"
        if not valid:
            raise ValueError("invalid event identity")
        return self


class StageHello(StageEvent):
    type: Literal["stage_hello"] = "stage_hello"
    stages: tuple[StageName, ...] = ("asr", "diarization")


class StageAccepted(StageEvent):
    type: Literal["stage_accepted"] = "stage_accepted"


class StageLifecycle(StageEvent):
    type: Literal["stage_lifecycle"] = "stage_lifecycle"
    phase: Literal["loading", "running", "unloading", "unloaded"]


class StageProgress(StageEvent):
    type: Literal["stage_progress"] = "stage_progress"
    fraction: Annotated[float, Field(ge=0, le=1)] | None = None


class StageCompleted(StageEvent):
    type: Literal["stage_completed"] = "stage_completed"
    # Validated per stage by the parent (TranscriptionPayload / DiarizationPayload).
    result: dict[str, JsonValue]


class StageError(StageEvent):
    type: Literal["stage_error"] = "stage_error"
    code: WorkerErrorCode


class StageCancelAcknowledged(StageEvent):
    type: Literal["stage_cancel_acknowledged"] = "stage_cancel_acknowledged"


StageEventRecord = Annotated[
    StageHello
    | StageAccepted
    | StageLifecycle
    | StageProgress
    | StageCompleted
    | StageError
    | StageCancelAcknowledged,
    Field(discriminator="type"),
]
EVENT_ADAPTER: TypeAdapter[StageEventRecord] = TypeAdapter(StageEventRecord)


# --- Result payloads: the existing result types, validated before conversion. ---


class _Span(IPCModel):
    start: Seconds
    end: Seconds

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if not (math.isfinite(self.start) and math.isfinite(self.end)) or self.end < self.start:
            raise ValueError("invalid span")
        return self


class WordPayload(_Span):
    text: Text
    probability: Annotated[float, Field(ge=0, le=1)] | None = None


class SegmentPayload(_Span):
    text: Text
    words: tuple[WordPayload, ...] = ()
    speaker: Speaker | None = None
    speaker_confidence: Literal["high", "low"] = "high"


class _Identity(IPCModel):
    backend: Name
    model_id: Annotated[str, Field(strict=True, min_length=1, max_length=32768)]
    device: Device


class TranscriptionPayload(_Identity):
    segments: tuple[SegmentPayload, ...]
    language: Annotated[str, Field(strict=True, max_length=16)]
    duration: Seconds


class TurnPayload(_Span):
    speaker: Speaker


class DiarizationPayload(_Identity):
    turns: tuple[TurnPayload, ...]
    exclusive_turns: tuple[TurnPayload, ...] | None
    num_speakers: Annotated[int, Field(strict=True, ge=0, le=64)]
    memory: dict[str, JsonValue] | None = None
