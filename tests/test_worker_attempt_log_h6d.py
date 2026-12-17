"""H6-D (0.1.80): the v1 worker's attempt facts reach the GUI app.log, not an empty job log.

The profile worker disables logging for its whole process (raw third-party records are
not safe to keep), so the job directory's ``utteran.log`` used to be created eagerly and
stay 0 bytes, and the facts that only existed as structured log events (#128 effective
compute type, #126 GPU identity check, the memory guard's pre-run decision) were lost.
They are now typed, allowlisted worker diagnostics (wire revision 3) recorded in the
parent's ``worker_attempt_diagnostic`` app.log record of the same attempt.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Any

import pytest

from utteran_contracts.worker import WorkerRequest
from utteran_gui.worker_client import WorkerClient, WorkerClientError

ROOT = Path(__file__).parents[1]
CORE = ROOT / "tests/fixtures/b3/core_worker.py"


def _request(base: WorkerRequest, attempt: str, *, diarization: bool = True) -> WorkerRequest:
    settings = base.settings.model_dump(mode="json")
    settings["diarization"]["enabled"] = diarization
    return base.model_copy(
        update={
            "job_id": "job_" + "0" * 32,
            "attempt_id": "att_" + attempt * 32,
            "settings": type(base.settings).model_validate(settings),
        }
    )


def _attempt_records(caplog: pytest.LogCaptureFixture) -> list[dict[str, Any]]:
    return [
        r.gui_fields  # type: ignore[attr-defined]
        for r in caplog.records
        if r.getMessage() == "worker_attempt_diagnostic"
    ]


def _run(request: WorkerRequest, monkeypatch: pytest.MonkeyPatch, mode: str) -> WorkerClient:
    client = WorkerClient(ROOT)
    monkeypatch.setattr(client, "command", lambda _: [sys.executable, str(CORE), mode])
    client.execute(request)
    return client


@pytest.fixture
def worker_env(
    worker_request: WorkerRequest,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> WorkerRequest:
    monkeypatch.setenv("UTTERAN_PROFILE", "cpu")
    # Calibration and data paths of the real pipeline stay inside the test.
    monkeypatch.setenv("UTTERAN_DATA_ROOT", str(tmp_path / "data"))
    from utteran.diarization.community import MODEL
    from utteran.models.catalog import get_model
    from utteran.models.manager import ModelManager
    from utteran_paths import resolve_data_paths

    # Presence only: the synthetic diarization backend never reads it.
    ModelManager(resolve_data_paths().models).managed_path(
        get_model(MODEL, backend="pyannote")
    ).mkdir(parents=True)
    Path(worker_request.input_path).write_bytes(b"synthetic")
    caplog.set_level(logging.INFO, logger="utteran_gui.stage")
    return worker_request


def test_success_attempt_records_runtime_identity_and_memory_guard(
    worker_env: WorkerRequest, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    request = _request(worker_env, "1")
    _run(request, monkeypatch, "diagnostics")
    [fields] = _attempt_records(caplog)
    assert fields["attempt_id"] == request.attempt_id and fields["result"] == "completed"
    observations = {(o["kind"], o.get("target")): o for o in fields["observations"]}
    assert observations[("asr_runtime", None)] == {
        "kind": "asr_runtime",
        "device_kind": "cuda",
        "device_index": 0,
        "requested_compute_type": "int8",
        "effective_compute_type": "int8_float32",
        "compute_check": "accepted",
    }
    assert observations[("gpu_identity", "asr")]["result"] == "matched"
    assert observations[("gpu_identity", "diarization")]["result"] == "matched"
    memory = observations[("memory_assessment", None)]
    # No bundled model for a synthetic backend: unknown, and said so (never invented).
    assert memory["guard"] == "auto" and memory["status"] == "unknown"
    assert memory["reason"] == "no_model" and memory["estimate_bytes"] is None
    assert memory["device_kind"] == "cpu" and memory["budget_metric"] == "process_working_set"
    assert memory["budget_source"] in {"system_available", "unknown"}
    assert fields["cleanup"] == "exited" and fields["returncode"] == 0
    # No misleading 0-byte job log is left behind by the logging-disabled worker.
    jobs = Path(request.context.base_config["general"]["job_dir"])
    assert [p for p in jobs.rglob("utteran.log") if p.stat().st_size == 0] == []
    assert "PRIVATE_PROMPT" not in str(fields) and request.input_path not in str(fields)


def test_failure_keeps_the_failing_check_and_stage(
    worker_env: WorkerRequest, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    request = _request(worker_env, "2")
    with pytest.raises(WorkerClientError):
        _run(request, monkeypatch, "diagnostics_error")
    [fields] = _attempt_records(caplog)
    observations = {(o["kind"], o.get("target")): o for o in fields["observations"]}
    assert observations[("gpu_identity", "diarization")]["result"] == "mismatch"
    assert observations[("memory_assessment", None)]["status"] == "unknown"
    assert observations[("worker_phase", None)] == {
        "kind": "worker_phase",
        "phase": "diarization",
        "failure": "runtime",
    }
    assert "PRIVATE_PROMPT" not in str(fields)


def test_two_attempts_are_not_mixed(
    worker_env: WorkerRequest, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    first = _request(worker_env, "3")
    second = _request(worker_env, "4", diarization=False)
    _run(first, monkeypatch, "diagnostics")
    _run(second, monkeypatch, "success")
    records = {r["attempt_id"]: r for r in _attempt_records(caplog)}
    assert set(records) == {first.attempt_id, second.attempt_id}
    kinds = {o["kind"] for o in records[second.attempt_id]["observations"]}
    # The second attempt ran no faster-whisper load, GPU check or diarization guard.
    assert not kinds & {"asr_runtime", "gpu_identity", "memory_assessment"}
    assert {o["kind"] for o in records[first.attempt_id]["observations"]} >= {
        "asr_runtime",
        "gpu_identity",
        "memory_assessment",
    }


# ----------------------------------------------------------- producers and wire gating


def _captured() -> tuple[list[Any], Any]:
    from utteran.diagnostics import capture_diagnostics

    seen: list[Any] = []
    return seen, capture_diagnostics(seen.append)


def test_faster_whisper_load_records_the_128_decision(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from test_cuda_int8_compute_128 import _load
    from utteran.errors import ComputeTypeMismatchError

    seen, capture = _captured()
    with capture:
        _load(
            monkeypatch,
            tmp_path,
            dict(device="cuda", device_index=[0], compute_type="int8_float32"),
        )
        (tmp_path / "b").mkdir()
        with pytest.raises(ComputeTypeMismatchError):
            _load(
                monkeypatch,
                tmp_path / "b",
                dict(device="cuda", device_index=[0], compute_type=None),
            )
    assert [o.model_dump(mode="json") for o in seen] == [
        {
            "kind": "asr_runtime",
            "device_kind": "cuda",
            "device_index": 0,
            "requested_compute_type": "int8",
            "effective_compute_type": "int8_float32",
            "compute_check": "accepted",
        },
        {
            "kind": "asr_runtime",
            "device_kind": "cuda",
            "device_index": 0,
            "requested_compute_type": "int8",
            "effective_compute_type": "unknown",  # unreadable: never the request copied over
            "compute_check": "rejected",
        },
    ]


def test_gpu_identity_results_are_typed_and_value_free(monkeypatch: pytest.MonkeyPatch) -> None:
    from test_gpu_identity import UUID_A, UUID_B
    from test_gpu_identity_binding import DIGEST_A, DIGEST_B, _runtime
    from utteran import devices
    from utteran.errors import BackendUnavailableError

    _runtime(monkeypatch, {0: UUID_B, 1: UUID_A})
    seen, capture = _captured()
    with capture:
        devices.verify_expected_cuda_identity("asr", "cuda:1")  # unbound CUDA
        devices.verify_expected_cuda_identity("asr", "cpu")  # unbound CPU: nothing to say
        with devices.expect_cuda_identities(
            asr=("cuda:1", DIGEST_A), diarization=("cuda:1", DIGEST_B)
        ):
            devices.verify_expected_cuda_identity("asr", "cuda:1")
            for device in ("cuda:1", "cuda:0"):
                with pytest.raises(BackendUnavailableError):
                    devices.verify_expected_cuda_identity("diarization", device)
    assert [(o.target, o.result) for o in seen] == [
        ("asr", "not_bound"),
        ("asr", "matched"),
        ("diarization", "mismatch"),
        ("diarization", "device_changed"),
    ]
    for secret in (UUID_A, UUID_B, DIGEST_A, DIGEST_B):
        assert secret not in str([o.model_dump() for o in seen])


@pytest.mark.parametrize(
    ("guard", "readings", "status", "reason"),
    [
        ("off", None, "not_assessed", "guard_off"),
        ("auto", {"system_available_bytes": None}, "unknown", "budget_unknown"),
        ("auto", {"system_available_bytes": 64 * 1024**3}, "safe", "within_budget"),
        ("warn", {"system_available_bytes": 1024**3}, "danger", "base_exceeds_available"),
    ],
)
def test_memory_guard_decision_and_basis(
    tmp_path: Path, guard: str, readings: dict[str, int | None] | None, status: str, reason: str
) -> None:
    from utteran.memory import CalibrationStore, MemoryReadings, plan_diarization_memory
    from utteran.pipeline import _record_memory_decision

    decision = plan_diarization_memory(
        guard=guard,
        requested_device="cpu",
        selected_device="cpu",
        backend="pyannote",
        audio_minutes=10.0,
        safety_margin=0.2,
        store=CalibrationStore(tmp_path / "calibration.json"),
        provider=lambda _device: MemoryReadings(**(readings or {})),
    )
    seen, capture = _captured()
    _record_memory_decision(decision, guard)  # no sink (CLI): records nothing
    with capture:
        _record_memory_decision(decision, guard)
    [observation] = seen
    data = observation.model_dump(mode="json")
    assert (data["guard"], data["status"], data["reason"]) == (guard, status, reason)
    if guard != "off":
        # The bundled CPU model is an estimate with its source; unknown stays None.
        assert data["model_source"] == "bundled_default"
        assert data["model_metric"] == data["budget_metric"] == "process_working_set"
        assert data["budget_source"] == "system_available" and data["estimate_bytes"] > 0
        assert (data["budget_bytes"] is None) is (status == "unknown")


def test_worker_sends_job_kinds_only_to_a_revision_3_parent(
    worker_env: WorkerRequest, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from utteran_gui import worker_client

    monkeypatch.setattr(worker_client, "DIAGNOSTICS_REVISION_JOB", "2")  # a 0.1.79 parent
    _run(_request(worker_env, "5"), monkeypatch, "diagnostics")
    [fields] = _attempt_records(caplog)
    kinds = {o["kind"] for o in fields["observations"]}
    assert not kinds & {"asr_runtime", "gpu_identity", "memory_assessment"}
    assert {"worker_phase", "stage_outcome"} <= kinds


def test_setup_smoke_trace_keeps_the_revision_2_union() -> None:
    from utteran.capabilities.smoke import SmokeTrace
    from utteran_contracts.diagnostics import GpuIdentityDiagnostic, WorkerPhaseDiagnostic

    trace = SmokeTrace()
    trace.record_diagnostic(GpuIdentityDiagnostic(target="diarization", result="matched"))
    trace.record_diagnostic(WorkerPhaseDiagnostic(phase="asr"))
    assert list(trace.diagnostics) == ["worker_phase"]


def test_job_log_is_not_left_empty_when_logging_is_disabled(tmp_path: Path) -> None:
    from utteran.logging import job_log, structured_event

    logging.disable(sys.maxsize)
    try:
        with job_log(tmp_path / "a" / "utteran.log"):
            structured_event("job_started", job_id="x")
    finally:
        logging.disable(logging.NOTSET)
    assert not (tmp_path / "a" / "utteran.log").exists()
    with job_log(tmp_path / "b" / "utteran.log"):  # CLI: logging enabled, unchanged
        structured_event("job_started", job_id="x")
    assert '"job_started"' in (tmp_path / "b" / "utteran.log").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("properties", "driver_matches", "expected"),
    [
        (lambda index: object(), True, ("matched", "matched", "unavailable")),  # driver only
        (None, True, ("unknown", "matched", "error")),  # torch raised
        (lambda index: object(), False, ("mismatch", "mismatch", "not_checked")),
    ],
)
def test_diarization_load_time_identity_states_its_basis(
    monkeypatch: pytest.MonkeyPatch,
    properties: Any,
    driver_matches: bool,
    expected: tuple[str, str, str],
) -> None:
    import types

    from utteran.diarization import community
    from utteran.errors import BackendUnavailableError

    def raising(index: int) -> object:
        raise RuntimeError("PRIVATE driver text")

    torch = types.SimpleNamespace(
        cuda=types.SimpleNamespace(get_device_properties=properties or raising)
    )
    monkeypatch.setitem(sys.modules, "torch", torch)
    digest = "a" * 16
    monkeypatch.setattr(
        "utteran.devices.runtime_cuda_identity_digest",
        lambda index: digest if driver_matches else "b" * 16,
    )
    seen, capture = _captured()
    with capture:
        if expected[0] == "matched":
            community.verify_torch_cuda_identity(1, digest)
        else:
            with pytest.raises(BackendUnavailableError):
                community.verify_torch_cuda_identity(1, digest)
    [observation] = seen
    data = observation.model_dump()
    assert (data["result"], data["driver_check"], data["torch_check"]) == expected
    assert "PRIVATE" not in str(data) and digest not in str(data)
