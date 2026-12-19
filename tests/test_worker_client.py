from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import select
import signal
import subprocess
import sys
import sysconfig
import threading
import time
import venv
from pathlib import Path
from typing import Any

import pytest

from utteran_contracts.diagnostics import WORKER_CHILD_EXIT_UNCONFIRMED
from utteran_contracts.worker import WorkerErrorCode as Code
from utteran_contracts.worker import WorkerRequest
from utteran_contracts.worker_framing import ProtocolError
from utteran_gui.cli import PROFILE_EXTRAS, PROFILE_MANIFEST
from utteran_gui.worker_client import WorkerClient, WorkerClientError

ROOT = Path(__file__).parents[1]
STUB = ROOT / "tests/fixtures/b3/worker_stub.py"


def _attempt_request(request: WorkerRequest) -> WorkerRequest:
    return request.model_copy(update={"job_id": "job_" + "0" * 32, "attempt_id": "att_" + "1" * 32})


def _attempt_fields(caplog: pytest.LogCaptureFixture) -> dict[str, Any]:
    records = [r for r in caplog.records if r.getMessage() == "worker_attempt_diagnostic"]
    assert len(records) == 1
    fields: dict[str, Any] = records[0].gui_fields
    return fields


def peer(monkeypatch: pytest.MonkeyPatch, mode: str, *args: str) -> WorkerClient:
    client = WorkerClient(ROOT)
    monkeypatch.setattr(client, "command", lambda _: [sys.executable, "-u", str(STUB), mode, *args])
    return client


@pytest.mark.parametrize(
    "mode,code",
    [
        ("missing", Code.MODULE_MISSING),
        ("hang", Code.HANDSHAKE_TIMEOUT),
        ("version", Code.PROTOCOL_MISMATCH),
        ("unknown", Code.MALFORMED_MESSAGE),
        ("oversized", Code.OVERSIZED_MESSAGE),
        ("invalid_utf8", Code.MALFORMED_MESSAGE),
        ("malformed", Code.MALFORMED_MESSAGE),
        ("empty", Code.UNEXPECTED_EOF),
        ("crash", Code.WORKER_CRASH),
        ("wrong_id", Code.ID_MISMATCH),
        ("duplicate", Code.INVALID_SEQUENCE),
        ("flood", Code.CORE_FAILURE),
        ("error", Code.CORE_FAILURE),
        ("zero_error", Code.INVALID_SEQUENCE),
        ("success_crash", Code.WORKER_CRASH),
        ("wrong_formats", Code.ARTIFACT_INVALID),
        ("terminal_hang", Code.IO_TIMEOUT),
    ],
)
def test_subprocess_protocol_faults(
    worker_request: WorkerRequest,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    code: Code,
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = peer(monkeypatch, mode)
    with pytest.raises(ProtocolError) as caught:
        client.execute(worker_request, handshake_timeout=0.5, io_timeout=0.5)
    assert caught.value.code == code
    assert "PRIVATE_PROMPT" not in str(caught.value) + caplog.text


def test_native_abort_exit_code_is_an_ordinary_crash(
    worker_request: WorkerRequest, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # MSVC abort()/GGML_ABORT exit with 3 on Windows; only the reserved code or the
    # worker's own typed report may hold the shared slot for recovery.
    caplog.set_level(logging.INFO, logger="utteran_gui.stage")
    with pytest.raises(WorkerClientError) as caught:
        peer(monkeypatch, "abort3").execute(_attempt_request(worker_request), io_timeout=5)
    assert caught.value.code is Code.WORKER_CRASH
    assert not caught.value.child_exit_unconfirmed
    assert not caught.value.descendants_unverified
    fields = _attempt_fields(caplog)
    assert fields["returncode"] == 3 and fields["cleanup_faults"] == []


def _windows_like_cleanup(monkeypatch: pytest.MonkeyPatch, *, job_empty: bool) -> None:
    """No POSIX group proof (as on Windows); the job end decides descendant exit."""
    from utteran_gui import processes, worker_client

    monkeypatch.setattr(worker_client, "_end_posix_group", lambda _process: False)
    real_shutdown = processes.ProcessSupervisor.shutdown

    def shutdown(self: processes.ProcessSupervisor, *, timeout: float = 5.0) -> None:
        real_shutdown(self, timeout=timeout)
        if not job_empty:
            raise processes.DescendantExitUnconfirmed()
        self.descendants_confirmed = True

    monkeypatch.setattr(processes.ProcessSupervisor, "shutdown", shutdown)


@pytest.mark.parametrize("mode", ["error", "abort3"])
def test_unproven_descendant_exit_after_worker_exit_requires_recovery(
    worker_request: WorkerRequest,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    mode: str,
) -> None:
    # P2-1: the direct worker is gone and no descendant holds a standard pipe, but the
    # job end failed: descendant exit is not proven, so recovery keeps the slot.
    caplog.set_level(logging.INFO, logger="utteran_gui.stage")
    _windows_like_cleanup(monkeypatch, job_empty=False)
    with pytest.raises(WorkerClientError) as caught:
        peer(monkeypatch, mode).execute(_attempt_request(worker_request), io_timeout=5)
    assert caught.value.child_exit_unconfirmed and caught.value.descendants_unverified
    assert "supervisor_job_exit" in _attempt_fields(caplog)["cleanup_faults"]


@pytest.mark.parametrize(
    ("mode", "code"), [("error", Code.CORE_FAILURE), ("abort3", Code.WORKER_CRASH)]
)
def test_empty_job_after_worker_exit_is_an_ordinary_terminal(
    worker_request: WorkerRequest, monkeypatch: pytest.MonkeyPatch, mode: str, code: Code
) -> None:
    _windows_like_cleanup(monkeypatch, job_empty=True)
    with pytest.raises(WorkerClientError) as caught:
        peer(monkeypatch, mode).execute(_attempt_request(worker_request), io_timeout=5)
    assert caught.value.code is code
    assert not caught.value.child_exit_unconfirmed
    assert not caught.value.descendants_unverified


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups")
def test_posix_group_check_failure_is_not_descendant_exit(
    worker_request: WorkerRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    from utteran_gui import worker_client

    real_killpg = os.killpg

    def killpg(pgid: int, sig: int) -> None:
        if sig != 0:
            raise PermissionError("synthetic group kill failure")
        real_killpg(pgid, sig)

    monkeypatch.setattr(worker_client.os, "killpg", killpg)
    with pytest.raises(WorkerClientError) as caught:
        peer(monkeypatch, "error").execute(_attempt_request(worker_request), io_timeout=5)
    assert caught.value.child_exit_unconfirmed and caught.value.descendants_unverified


def test_excess_diagnostics_keep_the_worker_terminal_error(
    worker_request: WorkerRequest, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="utteran_gui.stage")
    events: list[dict[str, Any]] = []
    with pytest.raises(WorkerClientError) as caught:
        peer(monkeypatch, "diagnostic_flood").execute(
            _attempt_request(worker_request), on_event=events.append, io_timeout=5
        )
    assert caught.value.code is Code.CORE_FAILURE
    # Private diagnostics never shift the public sequence.
    assert [event["sequence"] for event in events] == list(range(1, len(events) + 1))
    fields = _attempt_fields(caplog)
    assert fields["worker_terminal"] == "core_failure"
    assert fields["diagnostics_over_limit"] == 80 - 64


def test_parent_validation_timeout_is_recorded(
    worker_request: WorkerRequest, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="utteran_gui.stage")
    with pytest.raises(WorkerClientError) as caught:
        peer(monkeypatch, "validate_hang").execute(
            _attempt_request(worker_request), validation_timeout=0.05, io_timeout=5
        )
    assert caught.value.code is Code.VALIDATION_TIMEOUT
    fields = _attempt_fields(caplog)
    assert fields["parent_timeout"] == "validation_timeout" and fields["cancel_sent"]


def test_success_exit_and_private_artifact_verification(
    worker_request: WorkerRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = peer(monkeypatch, "success")
    events: list[Any] = []
    result = client.execute(worker_request, on_event=events.append)
    assert result.core_job_id == "0123456789abcdef"
    assert "path" not in str(events) and "PRIVATE_PROMPT" not in str(events)


@pytest.mark.parametrize(
    "mode,deadline,code",
    [
        ("cancel", None, Code.CANCELLED),
        ("cancel_crash", None, Code.WORKER_CRASH),
        ("cancel", 0.1, Code.PROCESS_TIMEOUT),
        ("validate_hang", None, Code.VALIDATION_TIMEOUT),
    ],
)
def test_cancel_ack_is_not_stop_evidence(
    worker_request: WorkerRequest,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    deadline: float | None,
    code: Code,
) -> None:
    client = peer(monkeypatch, mode)
    cancel = threading.Event()
    if deadline is None and mode != "validate_hang":
        cancel.set()
    with pytest.raises(ProtocolError) as caught:
        client.execute(
            worker_request,
            cancel=cancel,
            deadline_seconds=deadline,
            validation_timeout=0.1 if mode == "validate_hang" else 2,
        )
    assert caught.value.code == code


def test_profile_checks_and_no_manifest_mutation(tmp_path: Path) -> None:
    client = WorkerClient(ROOT, tmp_path)
    with pytest.raises(ProtocolError, match="profile_invalid"):
        client.command("../../python")
    with pytest.raises(ProtocolError, match="profile_unavailable"):
        client.command("cpu")
    info = client.adapter.profile_info("cpu")
    info.executable.parent.mkdir(parents=True)
    info.executable.touch()
    python = info.path / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    python.touch()
    manifest = info.path / PROFILE_MANIFEST
    manifest.write_text("{}", encoding="utf-8")
    with pytest.raises(ProtocolError, match="profile_incompatible"):
        client.command("cpu")
    assert manifest.read_text(encoding="utf-8") == "{}"
    manifest.write_text(
        json.dumps(
            dict(
                schema_version=1,
                lock_sha256=hashlib.sha256((ROOT / "uv.lock").read_bytes()).hexdigest(),
                extras=list(PROFILE_EXTRAS["cpu"]),
                venv_path=str(info.path),
            )
        ),
        encoding="utf-8",
    )
    command = client.command("cpu")
    assert command == [str(python), "-I", "-m", "utteran.worker", "--protocol", "1"]


def test_actual_profile_python_runs_worker(worker_request: WorkerRequest, tmp_path: Path) -> None:
    client = WorkerClient(ROOT, tmp_path / "venvs")
    profile = client.adapter.profile_info("cpu").path
    venv.EnvBuilder(with_pip=False, symlinks=os.name != "nt").create(profile)
    site = profile / (
        "Lib/site-packages"
        if os.name == "nt"
        else f"lib/python{sys.version_info.major}.{sys.version_info.minor}/site-packages"
    )
    (site / "test-dependencies.pth").write_text(
        str(sysconfig.get_path("purelib")) + "\n" + str(ROOT / "src") + "\n", encoding="utf-8"
    )
    info = client.adapter.profile_info("cpu")
    info.executable.touch()
    (profile / PROFILE_MANIFEST).write_text(
        json.dumps(
            dict(
                schema_version=1,
                lock_sha256=hashlib.sha256((ROOT / "uv.lock").read_bytes()).hexdigest(),
                extras=list(PROFILE_EXTRAS["cpu"]),
                venv_path=str(profile),
            )
        ),
        encoding="utf-8",
    )
    Path(worker_request.input_path).write_bytes(b"synthetic")
    with pytest.raises(ProtocolError, match="model_missing"):
        client.execute(worker_request)


def test_start_failure(
    worker_request: WorkerRequest,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    worker_request = _attempt_request(worker_request)
    caplog.set_level(logging.INFO, logger="utteran_gui.stage")
    client = peer(monkeypatch, "success")

    def fail(*args: Any, **kwargs: Any) -> Any:
        raise OSError("PRIVATE_PROMPT")

    monkeypatch.setattr("utteran_gui.worker_client.ProcessSupervisor.popen", fail)
    with pytest.raises(ProtocolError, match="start_failed"):
        client.execute(worker_request)
    fields = _attempt_fields(caplog)
    assert fields["job_id"] == worker_request.job_id
    assert fields["attempt_id"] == worker_request.attempt_id
    assert fields["phase"] == "launch" and fields["result"] == "start_failed"
    assert fields["cleanup"] == "not_spawned" and fields["returncode"] == "unknown"
    assert fields["observations"] == "unavailable"
    assert "PRIVATE_PROMPT" not in str(fields)


@pytest.mark.skipif(os.name == "nt", reason="POSIX session cleanup; Windows uses Job Object")
@pytest.mark.parametrize("mode", ["tree", "orphan"])
def test_handshake_timeout_cleans_descendants(
    worker_request: WorkerRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    pidfile = tmp_path / "child.pid"
    client = peer(monkeypatch, mode, str(pidfile))
    with pytest.raises(ProtocolError, match="handshake_timeout"):
        client.execute(worker_request, handshake_timeout=0.5)
    pid = int(pidfile.read_text(encoding="utf-8"))
    # Linux containers can retain a killed orphan zombie; it is not a live child.
    stat = Path(f"/proc/{pid}/stat")
    assert not stat.exists() or stat.read_text(encoding="utf-8").split()[2] == "Z"


def test_request_secrets_only_on_stdin(
    worker_request: WorkerRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = peer(monkeypatch, "success")
    from utteran_gui.processes import ProcessSupervisor

    original = ProcessSupervisor.popen
    captured: list[Any] = []

    def popen(self: ProcessSupervisor, command: list[str], **kwargs: Any) -> Any:
        captured.append((command, kwargs))
        return original(self, command, **kwargs)

    monkeypatch.setattr(ProcessSupervisor, "popen", popen)
    client.execute(worker_request)
    command, kwargs = captured[0]
    assert "PRIVATE_PROMPT" not in str(command)
    assert worker_request.input_path not in str(command)
    assert kwargs["shell"] is False and kwargs["stdin"] == subprocess.PIPE
    assert kwargs["stdout"] == subprocess.PIPE and kwargs["stderr"] == subprocess.PIPE


def core_peer(monkeypatch: pytest.MonkeyPatch, mode: str) -> WorkerClient:
    client = WorkerClient(ROOT)
    script = ROOT / "tests/fixtures/b3/core_worker.py"
    monkeypatch.setattr(client, "command", lambda _: [sys.executable, str(script), mode])
    return client


def test_actual_worker_core_pipeline_and_protocol_isolation(
    worker_request: WorkerRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("UTTERAN_PROFILE", "cpu")
    Path(worker_request.input_path).write_bytes(b"synthetic")
    # BaseSettings.model_validate itself reads env; the real worker boundary
    # must remove config-section env, including malformed JSON, before adapting.
    monkeypatch.setenv("UTTERAN_GENERAL__RAW_SUBPROCESS_LOGS", "true")
    monkeypatch.setenv("UTTERAN_OUTPUT__FORMATS", "not-json")
    monkeypatch.setenv("utteran_asr", "not-json")
    client = core_peer(monkeypatch, "success")
    events: list[Any] = []
    first = client.execute(worker_request, on_event=events.append)
    second = client.execute(worker_request)
    assert first.core_job_id == second.core_job_id
    assert first.artifacts == second.artifacts
    assert events[0]["type"] == "accepted" and events[-1]["type"] == "completed"
    assert [event["sequence"] for event in events] == list(range(1, len(events) + 1))
    assert any(e.get("stage") == "asr" for e in events)
    assert "PRIVATE_PROMPT" not in str(events)
    manifest = Path(second.manifest.path)
    assert not (manifest.parent / ".lock").exists()


@pytest.mark.parametrize(
    "mode,code,exception_class",
    [
        ("error", Code.CORE_FAILURE, "runtime"),
        ("cancel", Code.CANCELLED, "cancelled"),
        ("child_unconfirmed", Code.DEPENDENCY_MISSING, "child_exit_unconfirmed"),
    ],
)
def test_actual_worker_core_failure_and_cooperative_cleanup(
    worker_request: WorkerRequest,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    code: Code,
    exception_class: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    worker_request = _attempt_request(worker_request)
    caplog.set_level(logging.INFO, logger="utteran_gui.stage")
    monkeypatch.setenv("UTTERAN_PROFILE", "cpu")
    Path(worker_request.input_path).write_bytes(b"synthetic")
    client = core_peer(monkeypatch, mode)
    cancel = threading.Event()

    def progress(event: dict[str, Any]) -> None:
        assert event["type"] != "diagnostic"
        if mode == "cancel" and event.get("stage") == "asr":
            cancel.set()

    with pytest.raises(WorkerClientError) as caught:
        client.execute(worker_request, cancel=cancel, on_event=progress)
    assert caught.value.code == code
    assert caught.value.child_exit_unconfirmed is (mode == "child_unconfirmed")
    fields = _attempt_fields(caplog)
    assert fields["returncode"] == (
        WORKER_CHILD_EXIT_UNCONFIRMED if mode == "child_unconfirmed" else 1
    )
    assert fields["worker_terminal"] == code.value
    observations = {entry["kind"]: entry for entry in fields["observations"]}
    assert observations["worker_phase"] == {
        "kind": "worker_phase",
        "phase": "asr",
        "failure": exception_class,
    }
    assert (
        observations["worker_configuration"]["model_id_sha256"]
        == hashlib.sha256(worker_request.context.asr_model.encode()).hexdigest()
    )
    assert "PRIVATE_PROMPT" not in str(fields) and worker_request.input_path not in str(fields)
    jobs = Path(worker_request.context.base_config["general"]["job_dir"])
    assert not list(jobs.rglob(".lock"))


@pytest.mark.parametrize(
    "raw,code",
    [
        (b'{"schema_version":1,"protocol_version":2}\n', Code.PROTOCOL_MISMATCH),
        (b'{"schema_version":2,"protocol_version":1}\n', Code.SCHEMA_MISMATCH),
        (b"\xff\n", Code.MALFORMED_MESSAGE),
        (b"{bad}\n", Code.MALFORMED_MESSAGE),
    ],
)
def test_actual_worker_rejects_malformed_input(raw: bytes, code: Code) -> None:
    environment = dict(os.environ, UTTERAN_PROFILE="cpu")
    result = subprocess.run(
        [sys.executable, "-m", "utteran.worker", "--protocol", "1"],
        input=raw,
        capture_output=True,
        env=environment,
        timeout=10,
    )
    lines = [json.loads(line) for line in result.stdout.splitlines()]
    assert lines[0]["type"] == "hello"
    assert lines[-1]["type"] == "error" and lines[-1]["code"] == code
    assert result.returncode != 0 and result.stderr == b""


def test_blocked_stdin_write_is_bounded(
    worker_request: WorkerRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = worker_request.model_dump(mode="json")
    data["context"]["base_config"]["padding"] = "x" * (2 * 1024 * 1024)
    request = WorkerRequest.model_validate(data)
    client = peer(monkeypatch, "no_read")
    with pytest.raises(ProtocolError, match="io_timeout"):
        client.execute(request, io_timeout=0.2)


def test_completion_callback_waits_for_exit_validation(
    worker_request: WorkerRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[Any] = []
    client = peer(monkeypatch, "success_crash")
    with pytest.raises(ProtocolError, match="worker_crash"):
        client.execute(worker_request, on_event=events.append)
    assert all(e["type"] != "completed" for e in events)


def test_external_kill_is_not_cancellation(
    worker_request: WorkerRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    from utteran_gui.processes import ProcessSupervisor

    original = ProcessSupervisor.popen
    children: list[Any] = []

    def popen(self: ProcessSupervisor, command: list[str], **kwargs: Any) -> Any:
        process = original(self, command, **kwargs)
        children.append(process)
        return process

    monkeypatch.setattr(ProcessSupervisor, "popen", popen)
    client = peer(monkeypatch, "cancel")

    def progress(event: dict[str, Any]) -> None:
        if event["type"] == "accepted":
            children[0].kill()

    with pytest.raises(ProtocolError, match="worker_crash"):
        client.execute(worker_request, on_event=progress)
    assert children[0].poll() is not None


@pytest.mark.parametrize(
    "corruption,code",
    [
        ("json", Code.MALFORMED_MESSAGE),
        ("utf8", Code.MALFORMED_MESSAGE),
        ("schema", Code.SCHEMA_MISMATCH),
        ("protocol", Code.PROTOCOL_MISMATCH),
        ("settings_schema", Code.MALFORMED_MESSAGE),
        ("unknown", Code.MALFORMED_MESSAGE),
    ],
)
def test_actual_worker_client_preserves_pre_accepted_rejection(
    worker_request: WorkerRequest,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    corruption: str,
    code: Code,
) -> None:
    from utteran_contracts.worker_framing import encode_record

    client = WorkerClient(ROOT)
    monkeypatch.setattr(
        client,
        "command",
        lambda _: [sys.executable, "-I", "-m", "utteran.worker", "--protocol", "1"],
    )
    private = "PRIVATE_PROMPT_秘密 /private/input hf_synthetic123"
    data = worker_request.model_dump(mode="json")
    if corruption in {"schema", "protocol"}:
        data[corruption + "_version"] = 2
    elif corruption == "settings_schema":
        data["settings"]["schema_version"] = 2
    elif corruption == "unknown":
        data["unknown"] = private
    frame = (json.dumps(data, ensure_ascii=False) + "\n").encode("utf-8")
    if corruption == "json":
        frame = ('{"invalid":' + private + "\n").encode("utf-8")
    elif corruption == "utf8":
        frame = b"\xff\n"

    def corrupt_request(value: Any, limit: int) -> bytes:
        return frame if isinstance(value, WorkerRequest) else encode_record(value, limit)

    monkeypatch.setattr("utteran_gui.worker_client.encode_record", corrupt_request)
    events: list[Any] = []
    from utteran_gui.worker_client import WorkerClientError

    with pytest.raises(WorkerClientError) as caught:
        client.execute(worker_request, on_event=events.append)
    assert caught.value.code == code
    assert [event["type"] for event in events] == ["error"]
    assert events[0]["sequence"] == 1 and events[0]["code"] == code
    assert "PRIVATE_PROMPT" not in str(caught.value) + str(events) + caplog.text
    assert worker_request.input_path not in str(caught.value) + str(events) + caplog.text


def test_diagnostic_event_privacy_and_parent_opt_in(
    worker_request: WorkerRequest, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # Simulate the launch environment of a parent without the diagnostic opt-in.
    monkeypatch.setattr("utteran_gui.worker_client.DIAGNOSTICS_ENV", "UNUSED_TEST_OPT_IN")
    monkeypatch.setenv("UTTERAN_WORKER_DIAGNOSTICS", "1")  # ambient value must not leak
    worker_request = _attempt_request(worker_request)
    caplog.set_level(logging.INFO, logger="utteran_gui.stage")
    Path(worker_request.input_path).write_bytes(b"synthetic")
    with pytest.raises(WorkerClientError, match="core_failure"):
        core_peer(monkeypatch, "error").execute(worker_request)
    assert _attempt_fields(caplog)["observations"] == "unavailable"


def test_parent_advertises_revision_3_and_keeps_every_kind(
    worker_request: WorkerRequest, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from utteran_contracts.diagnostics import (
        DiarizationDeviceDiagnostic,
        FFmpegDiagnostic,
        StageOutcomeDiagnostic,
    )
    from utteran_gui import worker_client

    seen: dict[str, str] = {}

    class Stop(Exception):
        pass

    def capture(*, cwd: object, env: dict[str, str]) -> dict[str, object]:
        seen.update(env)
        raise Stop

    monkeypatch.setattr(worker_client, "build_popen_kwargs", capture)
    monkeypatch.setenv("UTTERAN_WORKER_DIAGNOSTICS", "1")  # ambient value must not leak
    with pytest.raises(Exception):  # noqa: B017 - only the launch environment matters
        peer(monkeypatch, "error").execute(_attempt_request(worker_request))
    assert seen["UTTERAN_WORKER_DIAGNOSTICS"] == "3"

    attempt = worker_client._AttemptDiagnostic()
    attempt.observe(FFmpegDiagnostic(status="completed", returncode=0))
    attempt.observe(StageOutcomeDiagnostic(audio="executed", asr="failed"))
    attempt.observe(StageOutcomeDiagnostic(audio="reused", asr="reused", diarization="disabled"))
    attempt.observe(
        DiarizationDeviceDiagnostic(
            requested_kind="xpu",
            selected_kind="cpu",
            auto_fallback_to_cpu=True,
            model_to_completed=True,
            offline_verification="not_run",
            inference="completed",
        )
    )
    assert set(attempt.observations) == {"ffmpeg", "stage_outcome", "diarization_device"}
    assert attempt.observations["stage_outcome"].diarization == "disabled"  # type: ignore[union-attr]


# --- D1-B C: optional session proof (off by default; the stage gate stays closed) -------

_SESSION_WORKER = """
import subprocess, sys, time
from pathlib import Path

# Like a stage child: its own process group inside the worker's session.
child = subprocess.Popen(
    [sys.executable, "-c", "import time; time.sleep(120)"],
    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    process_group=0,
)
Path(sys.argv[1]).write_text(str(child.pid), encoding="ascii")
time.sleep(120)  # never says hello
"""


def _session_peer(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, prove_session: bool
) -> tuple[WorkerClient, Path]:
    script, pidfile = tmp_path / "session_worker.py", tmp_path / "member.pid"
    script.write_text(_SESSION_WORKER, encoding="utf-8")
    client = WorkerClient(ROOT, prove_session=prove_session)
    monkeypatch.setattr(
        client, "command", lambda _: [sys.executable, "-u", str(script), str(pidfile)]
    )
    return client, pidfile


def _pin(pidfile: Path) -> int:
    deadline = time.monotonic() + 30
    while not pidfile.exists():
        assert time.monotonic() < deadline
        time.sleep(0.05)
    return os.pidfd_open(int(pidfile.read_text(encoding="ascii")))


def _exited(pidfd: int, timeout: float = 5.0) -> bool:
    return bool(select.select([pidfd], [], [], timeout)[0])


@pytest.mark.skipif(sys.platform != "linux", reason="NOT_RUN: Linux session proof")
@pytest.mark.parametrize("prove_session", [False, True])
def test_session_proof_is_opt_in_and_stops_another_group_of_the_worker_session(
    worker_request: WorkerRequest,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    prove_session: bool,
) -> None:
    client, pidfile = _session_peer(monkeypatch, tmp_path, prove_session=prove_session)
    pinned: list[int] = []

    def pin() -> None:
        pinned.append(_pin(pidfile))

    pinner = threading.Thread(target=pin, daemon=True)
    pinner.start()
    try:
        with pytest.raises(WorkerClientError) as caught:
            client.execute(worker_request, handshake_timeout=3.0)
        pinner.join(timeout=30)
        assert caught.value.code is Code.HANDSHAKE_TIMEOUT
        assert not caught.value.child_exit_unconfirmed
        # Default (unchanged): the group proof does not see the other group, which is why
        # launcher.run_stage stays refused in a B3 worker. Opt-in: it is stopped.
        assert _exited(pinned[0], 5.0 if prove_session else 1.0) is prove_session
    finally:
        for fd in pinned:
            with contextlib.suppress(OSError):
                signal.pidfd_send_signal(fd, signal.SIGKILL)
            assert _exited(fd)
            os.close(fd)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX session proof")
def test_unproven_session_requires_recovery(
    worker_request: WorkerRequest,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from utteran_gui import worker_client

    caplog.set_level(logging.INFO, logger="utteran_gui.stage")
    proved: list[int] = []
    real = worker_client.end_posix_session

    def unproven(leader: int, **kwargs: Any) -> bool:
        proved.append(leader)
        real(leader, **kwargs)  # still stop what can be stopped
        return False

    monkeypatch.setattr(worker_client, "end_posix_session", unproven)
    client = peer(monkeypatch, "error")
    client.prove_session = True
    with pytest.raises(WorkerClientError) as caught:
        client.execute(_attempt_request(worker_request), io_timeout=5)
    assert len(proved) == 1
    assert caught.value.child_exit_unconfirmed and caught.value.descendants_unverified
    assert "session_exit_unproven" in _attempt_fields(caplog)["cleanup_faults"]
