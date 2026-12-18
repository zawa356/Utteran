"""Stage child process: python -I -m utteran.stages.runner --protocol 1.

One request, one stage, then exit: hello → accepted → loading → running → unloading →
unloaded → completed (or error). The child never opens the job, manifest, control DB or
calibration store; it only reads the normalized WAV and answers on the private protocol
fd. Process hygiene is the B3 worker's (utteran.worker.main): all backend/native
stdout/stderr goes to the null device and standard input is NUL.
"""

from __future__ import annotations

import argparse
import hashlib
import logging
import os
import sys
import threading
from contextlib import suppress
from pathlib import Path
from typing import Any, BinaryIO

from pydantic import ValidationError

from utteran.asr.base import ASRBackend
from utteran.diarization.base import DiarizationBackend
from utteran.errors import (
    CancelledError,
    DependencyError,
    MemoryBudgetError,
    ModelNotFoundError,
    VramExhaustedError,
)
from utteran.stages.contract import (
    EVENT_ADAPTER,
    EVENT_LIMIT,
    REQUEST_LIMIT,
    SYNTHETIC_ENV,
    DiarizationPayload,
    StageCancel,
    StageRequest,
    TranscriptionPayload,
)
from utteran.types import ASROptions, CancelToken, DiarizationOptions, ProgressEvent
from utteran_contracts.worker import WorkerErrorCode
from utteran_contracts.worker_framing import ProtocolError, encode_record, read_record


def resolve_backend(request: StageRequest) -> ASRBackend | DiarizationBackend:
    """Fixed table of stage backends; no discovery, no caller-supplied module or path.

    D1-A ships only the synthetic PoC backends behind an explicit launcher flag. D1-B adds
    the real adapters here (whisper.cpp / faster-whisper / pyannote) with the same
    offline/explicit-model checks as worker_runtime.explicit_config/offline_preflight.
    """
    if request.backend == "synthetic" and os.environ.get(SYNTHETIC_ENV) == "1":
        from utteran.stages.synthetic import SyntheticASR, SyntheticDiarization

        return SyntheticASR() if request.stage == "asr" else SyntheticDiarization()
    raise ProtocolError(WorkerErrorCode.UNSUPPORTED_SETTING)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def error_code(error: BaseException) -> WorkerErrorCode:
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
    if isinstance(error, ValidationError):
        return WorkerErrorCode.ARTIFACT_INVALID
    return WorkerErrorCode.CORE_FAILURE


def _run(
    request: StageRequest,
    backend: ASRBackend | DiarizationBackend,
    cancel: CancelToken,
    emit: Any,
) -> dict[str, Any]:
    audio = Path(request.audio_path)
    if not audio.is_file() or _sha256(audio) != request.audio_sha256:
        raise ProtocolError(WorkerErrorCode.INVALID_CONTEXT)

    def progress(event: ProgressEvent) -> None:
        cancel.raise_if_cancelled()
        fraction = None
        if event.total:
            fraction = max(0.0, min(1.0, event.completed / event.total))
        emit("stage_progress", fraction=fraction)

    cancel.raise_if_cancelled()
    emit("stage_lifecycle", phase="loading")
    try:
        if isinstance(backend, ASRBackend):
            assert request.asr is not None
            options = request.asr
            backend.load(request.model, request.device, options.compute_type)
            emit("stage_lifecycle", phase="running")
            result: Any = backend.transcribe(
                audio,
                ASROptions(**options.model_dump(exclude={"compute_type"})),
                progress,
                cancel,
            )
            payload: TranscriptionPayload | DiarizationPayload = (
                TranscriptionPayload.model_validate(result.to_dict())
            )
        else:
            assert request.diarization is not None
            backend.load(request.model, request.device)
            emit("stage_lifecycle", phase="running")
            result = backend.diarize(
                audio,
                DiarizationOptions(**request.diarization.model_dump()),
                progress,
                cancel,
            )
            payload = DiarizationPayload.model_validate(result.to_dict())
    finally:
        emit("stage_lifecycle", phase="unloading")
        backend.unload()
    emit("stage_lifecycle", phase="unloaded")
    return payload.model_dump(mode="json")


def _reclaim_own_group() -> None:
    """Best effort only: SIGKILL the stage group this child leads (POSIX).

    The launcher starts the child as the leader of a new process group inside the
    launcher's session (utteran.stages.launcher). Nothing here is exit evidence: a child
    that holds the GIL in native code never gets here, which is why the outer owner
    proves the session instead (utteran_gui.processes.end_posix_session).
    """
    if sys.platform == "win32":
        return
    if os.getpgid(0) != os.getpid() or os.getsid(0) == os.getpid():
        return  # only the group leader the launcher created may do this
    import signal

    with suppress(OSError):
        os.killpg(0, signal.SIGKILL)


def serve(source: BinaryIO, output: BinaryIO, *, reclaim_group: bool = False) -> int:
    lock = threading.RLock()
    sequence = 0
    terminal = False
    identity: dict[str, str] = {}

    def emit(kind: str, **payload: Any) -> None:
        nonlocal sequence, terminal
        with lock:
            if terminal:
                return
            event = EVENT_ADAPTER.validate_python(
                dict(type=kind, sequence=sequence, **identity, **payload)
            )
            output.write(encode_record(event, EVENT_LIMIT))
            output.flush()
            sequence += 1
            terminal = kind in {"stage_completed", "stage_error"}

    emit("stage_hello")
    try:
        request = StageRequest.model_validate(read_record(source, REQUEST_LIMIT))
    except Exception as exc:
        code = exc.code if isinstance(exc, ProtocolError) else WorkerErrorCode.MALFORMED_MESSAGE
        emit("stage_error", code=code)
        return 1
    identity["request_id"] = request.request_id
    emit("stage_accepted")
    cancel = CancelToken()
    control_error: list[WorkerErrorCode] = []

    def control() -> None:
        try:
            while True:
                message = StageCancel.model_validate(read_record(source, REQUEST_LIMIT))
                if message.request_id != request.request_id:
                    raise ProtocolError(WorkerErrorCode.ID_MISMATCH)
                with lock:
                    if terminal:
                        return
                    cancel.cancel()
                    emit("stage_cancel_acknowledged")
        except Exception as exc:
            with lock:
                if terminal:
                    return
            # EOF before a terminal record: the launcher is gone (it closes the pipe only
            # after our exit or right before it kills us). Take our own POSIX group down,
            # descendants included; on Windows the launcher's kill-on-close job does it.
            if (
                reclaim_group
                and isinstance(exc, ProtocolError)
                and exc.code is WorkerErrorCode.UNEXPECTED_EOF
            ):
                _reclaim_own_group()
            control_error.append(
                exc.code if isinstance(exc, ProtocolError) else WorkerErrorCode.MALFORMED_MESSAGE
            )
            cancel.cancel()

    threading.Thread(target=control, daemon=True, name="stage-control").start()
    try:
        backend = resolve_backend(request)
        result = _run(request, backend, cancel, emit)
        with lock:
            if cancel.is_cancelled:
                raise CancelledError
            emit("stage_completed", result=result)
        return 0
    except Exception as exc:
        code = control_error[0] if control_error else error_code(exc)
        with suppress(OSError, ValidationError, ProtocolError):
            emit("stage_error", code=code)
        return 1


def main() -> int:
    protocol_fd = os.dup(sys.stdout.fileno())
    with open(os.devnull, "wb") as sink:
        os.dup2(sink.fileno(), 1)
        os.dup2(sink.fileno(), 2)
    protocol_in = os.dup(sys.stdin.fileno())
    from utteran.worker import _point_std_input_at_null

    try:
        _point_std_input_at_null()
    except OSError:
        return 1
    logging.disable(sys.maxsize)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--protocol", type=int, required=True)
    args = parser.parse_args()
    if args.protocol != 1:
        return 2
    os.environ.update(
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1",
        PYANNOTE_METRICS_ENABLED="0",
    )
    source = os.fdopen(protocol_in, "rb")
    with os.fdopen(protocol_fd, "wb", buffering=0) as output:
        try:
            return serve(source, output, reclaim_group=True)
        except (BrokenPipeError, OSError, ValidationError):
            return 1


if __name__ == "__main__":
    os._exit(main())
