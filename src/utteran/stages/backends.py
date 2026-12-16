"""ASR/diarization backends whose inference runs in a stage child process (D1-A).

They implement the existing backend interfaces, so the unchanged sequential pipeline
(skip/resume hashes, ASR release before diarization, memory guard, auto-only OOM retry,
GPU identity check before ``load``) drives them like any in-process adapter, and the
parent alone writes intermediates, the manifest and calibration. ``load`` only records
the selection: the child loads, runs, unloads and exits per request.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import ClassVar

from utteran.asr.base import ASRBackend
from utteran.diarization.base import DiarizationBackend
from utteran.errors import BackendUnavailableError
from utteran.stages.contract import (
    ASRStageOptions,
    DiarizationPayload,
    DiarizationStageOptions,
    StageRequest,
    TranscriptionPayload,
)
from utteran.stages.launcher import StageProcessError, StageRuntime, file_sha256, run_stage
from utteran.types import (
    ASROptions,
    CancelToken,
    DeviceInfo,
    DiarizationOptions,
    DiarizationResult,
    ProgressCallback,
    TranscriptionResult,
)
from utteran_contracts.worker import WorkerErrorCode


def _request(
    backend: str, selection: tuple[str, str] | None, audio_path: Path, **options: object
) -> StageRequest:
    if selection is None:
        raise BackendUnavailableError("stage backend is not loaded")
    audio = audio_path.resolve(strict=True)
    return StageRequest.model_validate(
        dict(
            request_id=uuid.uuid4().hex,
            backend=backend,
            model=selection[0],
            device=selection[1],
            audio_path=str(audio),
            audio_sha256=file_sha256(audio),
            **options,
        )
    )


def _check_identity(request: StageRequest, backend: str, model: str, device: str) -> None:
    # The child must report exactly the backend, model and device the parent selected.
    if (backend, model, device) != (request.backend, request.model, request.device):
        raise StageProcessError(WorkerErrorCode.ARTIFACT_INVALID)


class StageProcessASRBackend(ASRBackend):
    name: ClassVar[str] = "stage-process"

    def __init__(self, runtime: StageRuntime, backend: str) -> None:
        self._runtime = runtime
        self._backend = backend
        self._selection: tuple[str, str] | None = None
        self._compute_type = "default"

    @classmethod
    def is_available(cls) -> bool:
        return True

    @classmethod
    def available_devices(cls) -> list[DeviceInfo]:
        return []

    def load(self, model_id: str, device: str, compute_type: str) -> None:
        self._selection = (model_id, device)
        self._compute_type = compute_type

    def transcribe(
        self,
        audio_path: Path,
        options: ASROptions,
        progress: ProgressCallback | None = None,
        cancel: CancelToken | None = None,
    ) -> TranscriptionResult:
        request = _request(
            self._backend,
            self._selection,
            audio_path,
            stage="asr",
            asr=ASRStageOptions(
                language=options.language,
                initial_prompt=options.initial_prompt,
                vad_filter=options.vad_filter,
                beam_size=options.beam_size,
                condition_on_previous_text=options.condition_on_previous_text,
                word_timestamps=options.word_timestamps,
                compute_type=self._compute_type,
            ),
        )
        raw = run_stage(self._runtime, request, progress=progress, cancel=cancel)
        try:
            payload = TranscriptionPayload.model_validate(raw)
        except ValueError:
            raise StageProcessError(WorkerErrorCode.ARTIFACT_INVALID) from None
        _check_identity(request, payload.backend, payload.model_id, payload.device)
        return TranscriptionResult.from_dict(payload.model_dump(mode="json"))

    def unload(self) -> None:
        self._selection = None


class StageProcessDiarizationBackend(DiarizationBackend):
    name: ClassVar[str] = "stage-process"

    def __init__(self, runtime: StageRuntime, backend: str) -> None:
        self._runtime = runtime
        self._backend = backend
        self._selection: tuple[str, str] | None = None

    @classmethod
    def is_available(cls) -> bool:
        return True

    @classmethod
    def available_devices(cls) -> list[DeviceInfo]:
        return []

    def load(self, model_id: str, device: str) -> None:
        self._selection = (model_id, device)

    def diarize(
        self,
        audio_path: Path,
        options: DiarizationOptions,
        progress: ProgressCallback | None = None,
        cancel: CancelToken | None = None,
    ) -> DiarizationResult:
        request = _request(
            self._backend,
            self._selection,
            audio_path,
            stage="diarization",
            diarization=DiarizationStageOptions(
                num_speakers=options.num_speakers,
                min_speakers=options.min_speakers,
                max_speakers=options.max_speakers,
            ),
        )
        raw = run_stage(self._runtime, request, progress=progress, cancel=cancel)
        try:
            payload = DiarizationPayload.model_validate(raw)
        except ValueError:
            raise StageProcessError(WorkerErrorCode.ARTIFACT_INVALID) from None
        _check_identity(request, payload.backend, payload.model_id, payload.device)
        return DiarizationResult.from_dict(payload.model_dump(mode="json"))

    def unload(self) -> None:
        self._selection = None
