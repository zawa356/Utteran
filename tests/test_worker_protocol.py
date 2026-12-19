from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from utteran_contracts.worker import (
    EVENT_ADAPTER,
    EVENT_LIMIT,
    REQUEST_LIMIT,
    WorkerAccepted,
    WorkerCancelAcknowledged,
    WorkerError,
    WorkerHello,
    WorkerProgress,
    WorkerRequest,
)
from utteran_contracts.worker import (
    WorkerErrorCode as Code,
)
from utteran_contracts.worker_framing import (
    ProtocolError,
    decode_record,
    encode_record,
    read_record,
)
from utteran_contracts.worker_schema import schema_bytes
from utteran_contracts.worker_state import EventSequence


def ids(request: WorkerRequest) -> dict[str, str]:
    return {key: getattr(request, key) for key in ("request_id", "job_id", "attempt_id")}


def test_handshake_sequence_and_private_projection(worker_request: WorkerRequest) -> None:
    state = EventSequence(worker_request)
    state.accept(WorkerHello(sequence=0, profile="cpu"))
    state.accept(WorkerAccepted(sequence=1, **ids(worker_request)))
    state.accept(
        WorkerProgress(
            sequence=2, stage="asr", state="running", fraction=0.5, **ids(worker_request)
        )
    )
    state.accept(WorkerError(sequence=3, code=Code.CORE_FAILURE, **ids(worker_request)))
    assert state.terminal is not None
    serialized = encode_record(worker_request, REQUEST_LIMIT)
    assert serialized.count(b"\n") == 1
    assert (
        WorkerRequest.model_validate(read_record(io.BytesIO(serialized), REQUEST_LIMIT))
        == worker_request
    )
    assert "PRIVATE_PROMPT" not in repr(worker_request) + str(worker_request.public_projection())
    with pytest.raises(ProtocolError, match="invalid_sequence"):
        state.accept(WorkerError(sequence=4, code=Code.CORE_FAILURE, **ids(worker_request)))


@pytest.mark.parametrize(
    "raw,limit,code",
    [
        (b"{bad}\n", 200, Code.MALFORMED_MESSAGE),
        (b"\xff\n", 200, Code.MALFORMED_MESSAGE),
        (b"[]\n", 200, Code.MALFORMED_MESSAGE),
        (b"{}", 200, Code.UNEXPECTED_EOF),
        (b"", 200, Code.UNEXPECTED_EOF),
        (b"x" * 201, 200, Code.OVERSIZED_MESSAGE),
        (b'{"schema_version":1,"protocol_version":2}\n', 200, Code.PROTOCOL_MISMATCH),
        (b'{"schema_version":2,"protocol_version":1}\n', 200, Code.SCHEMA_MISMATCH),
        (b'{"schema_version":true,"protocol_version":1}\n', 200, Code.SCHEMA_MISMATCH),
        (b'{"schema_version":1,"protocol_version":true}\n', 200, Code.PROTOCOL_MISMATCH),
        (b'{"schema_version":1,"protocol_version":1,"x":NaN}\n', 200, Code.MALFORMED_MESSAGE),
        (b'{"schema_version":1,"protocol_version":1,"x":1,"x":2}\n', 200, Code.MALFORMED_MESSAGE),
    ],
)
def test_framing_rejections(raw: bytes, limit: int, code: Code) -> None:
    with pytest.raises(ProtocolError) as caught:
        decode_record(raw, limit)
    assert caught.value.code == code


@pytest.mark.parametrize("limit", [REQUEST_LIMIT, EVENT_LIMIT])
def test_bounded_stream_read(limit: int) -> None:
    class Stream(io.BytesIO):
        def readline(self, size: int = -1) -> bytes:
            assert size == limit + 1
            return super().readline(size)

    with pytest.raises(ProtocolError, match="oversized_message"):
        read_record(Stream(b"x" * (limit + 2)), limit)


@pytest.mark.parametrize(
    "changes",
    [
        {"schema_version": 2},
        {"protocol_version": 2},
        {"unknown": "PRIVATE_PROMPT"},
        {"request_id": "../invalid"},
        {"job_id": ""},
        {"attempt_id": "has spaces"},
        {"force": "false"},
        {"context": {"unknown": 1}},
    ],
)
def test_typed_request_rejections(worker_request: WorkerRequest, changes: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        WorkerRequest.model_validate({**worker_request.model_dump(mode="json"), **changes})


@pytest.mark.parametrize(
    "kind",
    [
        "progress_first",
        "accepted_twice",
        "seq_gap",
        "hello_twice",
        "request_id",
        "job_id",
        "attempt_id",
        "unsolicited_cancel_ack",
    ],
)
def test_invalid_event_order_and_ids(worker_request: WorkerRequest, kind: str) -> None:
    state = EventSequence(worker_request)
    state.accept(WorkerHello(sequence=0, profile="cpu"))
    identity = ids(worker_request)
    if kind == "progress_first":
        event = WorkerProgress(sequence=1, stage="asr", state="running", **identity)
    elif kind == "hello_twice":
        event = WorkerHello(sequence=0, profile="cpu")
    else:
        state.accept(WorkerAccepted(sequence=1, **identity))
        if kind == "accepted_twice":
            event = WorkerAccepted(sequence=2, **identity)
        elif kind == "unsolicited_cancel_ack":
            event = WorkerCancelAcknowledged(sequence=2, **identity)
        else:
            if kind in identity:
                identity[kind] = "different"
            event = WorkerError(
                sequence=4 if kind == "seq_gap" else 2, code=Code.CORE_FAILURE, **identity
            )
    with pytest.raises(ProtocolError):
        state.accept(event)


def test_worker_schema_offline_artifact(worker_request: WorkerRequest) -> None:
    from jsonschema import Draft202012Validator

    schema = json.loads(schema_bytes())
    assert (
        schema_bytes()
        == (Path(__file__).parents[1] / "docs/architecture/b3/worker.schema.json").read_bytes()
    )
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(worker_request.model_dump(mode="json"))
    assert "PRIVATE_PROMPT" not in schema_bytes().decode()
    with pytest.raises(ValidationError):
        EVENT_ADAPTER.validate_python(
            {"type": "progress", "sequence": 0, "stage": "PRIVATE_PROMPT"}
        )


@pytest.mark.parametrize(
    "code",
    [
        Code.MALFORMED_MESSAGE,
        Code.SCHEMA_MISMATCH,
        Code.PROTOCOL_MISMATCH,
        Code.OVERSIZED_MESSAGE,
        Code.UNEXPECTED_EOF,
    ],
)
def test_pre_accepted_anonymous_rejection_preserves_code(
    worker_request: WorkerRequest,
    code: Code,
) -> None:
    state = EventSequence(worker_request)
    state.accept(WorkerHello(sequence=0, profile="cpu"))
    event = WorkerError(sequence=1, code=code)
    state.accept(event)
    assert state.terminal is event and state.terminal.code == code
    assert not state.accepted and state.sequence == 2
    assert set(event.public_projection()) == {
        "contract",
        "protocol_version",
        "type",
        "sequence",
        "code",
    }


@pytest.mark.parametrize(
    "code",
    sorted(
        set(Code)
        - {
            Code.MALFORMED_MESSAGE,
            Code.SCHEMA_MISMATCH,
            Code.PROTOCOL_MISMATCH,
            Code.OVERSIZED_MESSAGE,
            Code.UNEXPECTED_EOF,
        }
    ),
)
def test_anonymous_error_cannot_claim_execution_failure(
    worker_request: WorkerRequest,
    code: Code,
) -> None:
    state = EventSequence(worker_request)
    state.accept(WorkerHello(sequence=0, profile="cpu"))
    with pytest.raises(ProtocolError, match="invalid_sequence"):
        state.accept(WorkerError(sequence=1, code=code))
    assert state.terminal is None and state.sequence == 1


def test_post_accepted_error_requires_full_matching_identity(worker_request: WorkerRequest) -> None:
    state = EventSequence(worker_request)
    state.accept(WorkerHello(sequence=0, profile="cpu"))
    state.accept(WorkerAccepted(sequence=1, **ids(worker_request)))
    with pytest.raises(ProtocolError, match="id_mismatch"):
        state.accept(WorkerError(sequence=2, code=Code.MALFORMED_MESSAGE))
    assert state.terminal is None and state.sequence == 2
    error = WorkerError(sequence=2, code=Code.CORE_FAILURE, **ids(worker_request))
    state.accept(error)
    assert state.terminal is error


@pytest.mark.parametrize("field", ["request_id", "job_id", "attempt_id"])
def test_partial_null_error_identity_is_rejected_by_dto(
    worker_request: WorkerRequest,
    field: str,
) -> None:
    identity: dict[str, Any] = ids(worker_request)
    identity[field] = None
    with pytest.raises(ValidationError):
        EVENT_ADAPTER.validate_python(
            dict(type="error", sequence=1, code="malformed_message", **identity)
        )


@pytest.mark.parametrize("accepted", [False, True])
@pytest.mark.parametrize("field", ["request_id", "job_id", "attempt_id"])
def test_rejection_cannot_spoof_a_different_identity(
    worker_request: WorkerRequest,
    accepted: bool,
    field: str,
) -> None:
    state = EventSequence(worker_request)
    state.accept(WorkerHello(sequence=0, profile="cpu"))
    if accepted:
        state.accept(WorkerAccepted(sequence=1, **ids(worker_request)))
    identity = ids(worker_request)
    identity[field] = "spoofed"
    with pytest.raises(ProtocolError, match="id_mismatch"):
        state.accept(
            WorkerError(sequence=2 if accepted else 1, code=Code.MALFORMED_MESSAGE, **identity)
        )


def test_rejection_before_hello_is_invalid(worker_request: WorkerRequest) -> None:
    with pytest.raises(ProtocolError, match="invalid_sequence"):
        EventSequence(worker_request).accept(WorkerError(sequence=0, code=Code.MALFORMED_MESSAGE))


@pytest.mark.parametrize("kind", ["error", "accepted", "progress"])
def test_anonymous_rejection_is_terminal(worker_request: WorkerRequest, kind: str) -> None:
    state = EventSequence(worker_request)
    state.accept(WorkerHello(sequence=0, profile="cpu"))
    state.accept(WorkerError(sequence=1, code=Code.MALFORMED_MESSAGE))
    event = EVENT_ADAPTER.validate_python(
        dict(
            type=kind,
            sequence=2,
            **ids(worker_request),
            **(
                {"code": "malformed_message"}
                if kind == "error"
                else {"stage": "asr", "state": "running"}
                if kind == "progress"
                else {}
            ),
        )
    )
    with pytest.raises(ProtocolError, match="invalid_sequence"):
        state.accept(event)


@pytest.mark.parametrize(
    "injected",
    [
        {"status": "PRIVATE_PROMPT"},
        {"returncode": "7"},
        {"encoder_markers": -1},
        {"observed_encoder": "PRIVATE_PROMPT"},
        {"unrecognized_field": "PRIVATE_PROMPT"},
    ],
)
def test_worker_native_observation_rejects_untrusted_values(
    worker_request: WorkerRequest, injected: dict[str, Any]
) -> None:
    frame = dict(
        type="diagnostic",
        sequence=2,
        observation={"kind": "native", "status": "route_unverified", **injected},
        **ids(worker_request),
    )
    with pytest.raises(ValidationError):
        EVENT_ADAPTER.validate_python(frame)


def _serve_with_diagnostics(
    monkeypatch: pytest.MonkeyPatch, worker_request: WorkerRequest, revision: str | None
) -> list[dict[str, Any]]:
    import os

    from utteran import worker
    from utteran.diagnostics import record_diagnostic
    from utteran_contracts.diagnostics import (
        DiarizationDeviceDiagnostic,
        FFmpegDiagnostic,
        GpuIdentityDiagnostic,
        StageOutcomeDiagnostic,
    )

    def fake_execute(_request: Any, _cancel: Any, _emit: Any) -> dict[str, Any]:
        record_diagnostic(FFmpegDiagnostic(status="decode_failed", returncode=0, output_empty=True))
        record_diagnostic(StageOutcomeDiagnostic(audio="executed"))
        record_diagnostic(
            DiarizationDeviceDiagnostic(
                requested_kind="cpu",
                selected_kind="cpu",
                auto_fallback_to_cpu=False,
                model_to_completed=True,
                offline_verification="not_run",
                inference="completed",
            )
        )
        record_diagnostic(GpuIdentityDiagnostic(target="asr", result="matched"))
        raise RuntimeError("synthetic")

    monkeypatch.setattr("utteran.worker_runtime.execute", fake_execute)
    if revision is None:
        monkeypatch.delenv("UTTERAN_WORKER_DIAGNOSTICS", raising=False)
    else:
        monkeypatch.setenv("UTTERAN_WORKER_DIAGNOSTICS", revision)
    read_fd, write_fd = os.pipe()
    output = io.BytesIO()
    source = os.fdopen(read_fd, "rb")
    try:
        os.write(write_fd, encode_record(worker_request, REQUEST_LIMIT))
        worker.serve(source, output, worker_request.profile)
    finally:
        # Closing the writer first lets the daemon control thread's blocked read end.
        os.close(write_fd)
        source.close()
    return [json.loads(line) for line in output.getvalue().splitlines()]


@pytest.mark.parametrize(
    ("revision", "kinds"),
    [
        (None, []),
        ("0", []),
        ("4", []),
        ("1", ["ffmpeg"]),
        ("2", ["ffmpeg", "stage_outcome", "diarization_device"]),
        ("3", ["ffmpeg", "stage_outcome", "diarization_device", "gpu_identity"]),
    ],
)
def test_worker_emits_new_diagnostic_kinds_only_for_advertised_revision(
    monkeypatch: pytest.MonkeyPatch, worker_request: WorkerRequest, revision: str | None, kinds: Any
) -> None:
    events = _serve_with_diagnostics(monkeypatch, worker_request, revision)
    observed = [
        e["observation"]["kind"]
        for e in events
        if e["type"] == "diagnostic" and e["observation"]["kind"] != "worker_phase"
    ]
    assert observed == kinds


@pytest.mark.parametrize(
    ("revision", "keys"),
    [
        ("1", {"kind", "status", "returncode"}),
        ("2", {"kind", "status", "returncode", "output_empty"}),
    ],
)
def test_revision_1_ffmpeg_frames_keep_the_legacy_shape(
    monkeypatch: pytest.MonkeyPatch, worker_request: WorkerRequest, revision: str, keys: Any
) -> None:
    # H2-C review: a pre-H2-C parent validates ffmpeg with extra="forbid"; even a null
    # revision-2 field would turn every attempt into malformed_message.
    events = _serve_with_diagnostics(monkeypatch, worker_request, revision)
    (ffmpeg,) = [
        e["observation"]
        for e in events
        if e["type"] == "diagnostic" and e["observation"]["kind"] == "ffmpeg"
    ]
    assert set(ffmpeg) == keys


def test_new_diagnostic_schemas_are_strict_and_bounded() -> None:
    from utteran_contracts.diagnostics import (
        DiarizationDeviceDiagnostic,
        FFmpegDiagnostic,
        StageOutcomeDiagnostic,
    )

    with pytest.raises(ValidationError):
        StageOutcomeDiagnostic(audio="executed", path="/x")  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        StageOutcomeDiagnostic(asr="skipped")  # type: ignore[arg-type]
    base: dict[str, Any] = dict(
        requested_kind="cuda",
        selected_kind="cpu",
        auto_fallback_to_cpu=True,
        model_to_completed=True,
        offline_verification="failed",
        inference="failed",
    )
    assert DiarizationDeviceDiagnostic(**base).kernel_execution == "unknown"
    for bad in (
        {"dof_warnings": -1},
        {"dof_warnings": 2**63},
        {"device_peak_allocated_bytes": -1},
        {"selected_index": True},
        {"kernel_execution": "executed"},
        {"auto_fallback_to_cpu": "yes"},
        {"requested_kind": "mps"},
        {"message": "x"},
    ):
        with pytest.raises(ValidationError):
            DiarizationDeviceDiagnostic(**{**base, **bad})
    with pytest.raises(ValidationError):
        FFmpegDiagnostic(status="launch_failed", launch_error="ENOENT: /private")  # type: ignore[arg-type]
