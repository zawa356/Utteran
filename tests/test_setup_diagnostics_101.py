"""#101: private setup diagnostics (Cloud, synthetic only).

Real child processes where the behaviour depends on pipes/exit codes; fake profile CLI,
synthetic model placeholders, fake B4 runtimes otherwise. Nothing here is real-GPU,
real-model, real-Windows or real-Intel evidence: the actual Intel setup failure of #101 is
NOT reproduced or diagnosed by these tests.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import pytest

from test_b4_smoke_executor import Env, FakeRuntime
from test_b4_smoke_executor import settings as _settings_fixture
from test_b8_setup import (
    FW,
    SECRET,
    FakeProcess,
    World,
    key,
    make_store,
    queued_setup,
    request,
)
from test_f_setup import TURBO, SmokeWorld, _model_ok, smoke_executor, verify_request
from utteran.capabilities import smoke as core_smoke
from utteran_contracts.redaction import redact_identifier, redact_lines, redact_text
from utteran_contracts.setup_report import SetupFailureReport
from utteran_control.store import IdempotencyScope
from utteran_gui.process_verifier import current_owner
from utteran_gui.security import register_secret
from utteran_gui.setup_executor import ChildResult, ProcessChildRunner, SetupExecutor
from utteran_gui.setup_report import build_report
from utteran_gui.setup_trace import (
    CHILD_OUTCOMES,
    CHILD_TRACE_NAME,
    SMOKE_STAGES,
    OutputTail,
    SetupLog,
    parse_child_trace,
    summarize_output,
)

settings = _settings_fixture
ROOT = Path(__file__).resolve().parents[1]
# Assembled at runtime so the scanners never see a token-shaped literal.
TOKEN = "hf_" + "Q7x" * 12
USER_PATH = "C:" + "\\Users\\" + "alice" + "\\AppData\\Local\\utteran\\models\\base.bin"
POSIX_PATH = "/home/" + "alice" + "/.cache/utteran/model.bin"
PROMPT = "PRIVATE-PROMPT-会議の議事録"


def records(log: SetupLog, op: str) -> list[dict[str, Any]]:
    return log.read(op).records


def dispatch(ex: SetupExecutor, store) -> None:
    candidate = store.next_dispatchable()
    assert candidate is not None
    ex.dispatch(*candidate, current_owner())


def report(store, log, op, attempt=None) -> dict[str, Any]:
    body = build_report(store, log, op, attempt)
    SetupFailureReport.model_validate(body)  # the DTO the API returns
    return body


# --------------------------------------------------------------------------- 1. redaction


def test_redaction_removes_tokens_paths_urls_and_forged_lines() -> None:
    text = (
        f"error at {USER_PATH} and {POSIX_PATH}: token={TOKEN} Authorization: Bearer "
        + "z" * 30
        + " https://u:pw@example.com/a/b?X-Amz-Signature=abc#frag alice@example.com"
        + " \x1b[31m\r\nFORGED\u202e line\x00"
    )
    out = redact_text(text, limit=2000)
    for leaked in ("alice", TOKEN[3:], "pw@", "X-Amz", "\x1b", "\r", "\n", "\u202e", "\x00"):
        assert leaked not in out
    assert "https://<redacted>example.com/a/b?<redacted>" in out
    assert out.count("<path>") >= 2
    # An opaque run is never kept: cut before the regexes, the cut run is dropped entirely.
    assert "x" * 40 not in redact_text("x" * 5000)
    assert redact_text("x" * 100) == "<long>"
    assert redact_text("word " * 500, limit=100).endswith("…[truncated]")
    assert len(redact_text("y " * 5000, limit=100)) <= 100
    assert redact_text(b"\xff\xfe ok") == "�� ok"
    assert redact_text("prompt was " + PROMPT, private_values=[PROMPT]) == "prompt was <private>"
    assert redact_lines(["a", "", "b"], max_lines=1) == ["b"]


def test_output_tail_is_bounded_and_secrets_survive_chunk_and_line_splits() -> None:
    register_secret(TOKEN)
    tail = OutputTail(limit=4096)
    tail.feed(b"progress 10%\rprogress 99%\rERROR: failed to build\n")
    half = len(TOKEN) // 2
    tail.feed(b"error token " + TOKEN[:half].encode())
    tail.feed(TOKEN[half:].encode() + b" end\n")
    tail.feed(b"error wrapped " + TOKEN[:5].encode() + b"\n" + TOKEN[5:].encode() + b"\n")
    tail.feed(b"error later " + TOKEN[:12].encode() + b"\n" + TOKEN[12:].encode() + b"\n")
    tail.feed(b"\xff\xfe invalid utf8 error\n")
    summary, debug, counts = summarize_output([tail, None])
    joined = "\n".join(summary + debug)
    for part in (TOKEN, TOKEN[5:], TOKEN[12:], TOKEN[:half], TOKEN[half:]):
        assert part not in joined, part
    assert "progress 10%" not in joined and "ERROR: failed to build" in joined
    assert counts == {"stdout_bytes": tail.total}
    big = OutputTail(limit=1024)
    for _ in range(1000):
        big.feed(b"x" * 999 + b"\n")
    assert big.total == 1_000_000 and len(big._buffer) == 1024 and big.truncated
    one = OutputTail(limit=64)
    one.feed(b"e" * 10_000)  # one cut, over-long line is not kept at all (P2-2)
    assert one.lines() == ["<earlier output omitted>"]


# --------------------------------------------------------------------------- 2. runner


def _python(code: str) -> list[str]:
    return [sys.executable, "-I", "-c", code]


def test_real_child_floods_both_pipes_without_deadlock_and_keeps_bounded_tails(
    tmp_path: Path,
) -> None:
    code = (
        "import sys\n"
        "for i in range(40000):\n"
        "    sys.stdout.write('out %d ' % i + 'o' * 80 + '\\n')\n"
        "    sys.stderr.write('err %d ' % i + 'e' * 80 + '\\n')\n"
        "sys.stderr.write('fatal: synthetic failure\\n')\n"
        "sys.exit(7)\n"
    )
    spawned: list[Any] = []
    result = ProcessChildRunner().run(
        _python(code),
        cwd=tmp_path,
        env=dict(os.environ),
        on_spawn=spawned.append,
        capture_status=False,
        keep_tail=True,
    )
    assert result.exit_code == 7 and len(spawned) == 1
    assert result.stdout_tail is not None and result.stderr_tail is not None
    assert result.stderr_tail.total > 3_000_000 and result.stderr_tail.truncated
    assert len(result.stderr_tail._buffer) <= result.stderr_tail.limit
    assert result.stderr_tail.lines()[-1] == "fatal: synthetic failure"
    # Without keep_tail nothing is kept, as before (credential preflight, B4 smoke).
    plain = ProcessChildRunner().run(
        _python('print(\'{"access": "available"}\')'),
        cwd=tmp_path,
        env=dict(os.environ),
        on_spawn=lambda p: None,
        capture_status=True,
    )
    assert plain.stdout_tail is None and plain.stderr_tail is None
    assert json.loads(plain.status_line or "") == {"access": "available"}


# --------------------------------------------------------------------------- 3. executor


class RealChildWorld(World):
    """B8 fake world whose venv step runs a *real* Python child (pipes, exit code)."""

    def __init__(self, tmp: Path, script: str | None = None, argv0: str | None = None) -> None:
        super().__init__(tmp)
        self.script = script
        self.argv0 = argv0
        self.runner = ProcessChildRunner()

    def run(self, argv, *, cwd, env, on_spawn, capture_status, stdin=None, **kw) -> ChildResult:
        if argv[0] == "powershell.exe" and (self.script is not None or self.argv0):
            self.calls.append(list(argv))
            real = [self.argv0] if self.argv0 else _python(self.script or "")
            return self.runner.run(
                real,
                cwd=cwd,
                env={**os.environ, **env},
                on_spawn=on_spawn,
                capture_status=capture_status,
                **kw,
            )
        return super().run(
            argv, cwd=cwd, env=env, on_spawn=on_spawn, capture_status=capture_status, stdin=stdin
        )


def _executor(store, world, log: SetupLog, **kw: Any) -> SetupExecutor:
    from test_b8_setup import executor

    return executor(store, world, diagnostics=log, **kw)


VENV_FAIL = (
    "import sys\n"
    f"print('Installing into {POSIX_PATH}')\n"
    "sep = chr(92)\n"
    f"sys.stderr.write('ERROR: uv sync failed for C:' + sep + 'Users' + sep + 'alice'"
    f" + ' token={TOKEN}\\n')\n"
    "sys.stderr.write('Traceback: RuntimeError boom\\n')\n"
    "sys.exit(9)\n"
)


@pytest.mark.parametrize("debug", [False, True])
def test_venv_failure_records_exit_code_and_redacted_summary(tmp_path: Path, debug: bool) -> None:
    world = RealChildWorld(tmp_path, VENV_FAIL)
    store = make_store(tmp_path / "ops.sqlite3")
    log = SetupLog(tmp_path / "logs" / "setup", debug=debug)
    accepted = queued_setup(store, world, request("cpu", FW))
    op = accepted.body["id"]
    dispatch(_executor(store, world, log), store)
    view = store.get_setup(op)
    assert view.status == "failed" and view.error and view.error.code == "process_failed"
    body = report(store, log, op)
    failure = body["failure"]
    assert failure["cause"] == "child_exit_nonzero" and failure["exit_code"] == 9
    assert failure["exit_observed"] == "exited" and failure["step_kind"] == "venv_sync"
    assert any("uv sync failed" in line for line in failure["output_summary"])
    raw = (tmp_path / "logs" / "setup" / f"{op}.jsonl").read_text(encoding="utf-8")
    for leaked in (TOKEN, "alice", str(tmp_path)):
        assert leaked not in raw and leaked not in json.dumps(body)
    events = [r["event"] for r in records(log, op)]
    assert ("output_tail" in events) is debug
    assert {
        "attempt_started",
        "step_started",
        "child_started",
        "child_exited",
        "step_finished",
        "attempt_finished",
    } <= set(events)
    assert body["log"] == {
        "state": "available",
        "file": f"logs/setup/{op}.jsonl",
        "debug": debug,
        "write_failures": 0,
        "invalid_records": 0,
    }
    if os.name != "nt":
        mode = stat.S_IMODE(os.stat(tmp_path / "logs" / "setup" / f"{op}.jsonl").st_mode)
        assert mode == 0o600
        assert stat.S_IMODE(os.stat(tmp_path / "logs" / "setup").st_mode) == 0o700
    # The public contracts are unchanged: no exit code, no output in the operation view.
    public = json.dumps(view.to_wire())
    assert "uv sync" not in public and '"exit_code"' not in public


def test_launch_failure_is_not_launched_with_the_exception_type(tmp_path: Path) -> None:
    world = RealChildWorld(tmp_path, argv0=str(tmp_path / "no-such-powershell"))
    store = make_store(tmp_path / "ops.sqlite3")
    log = SetupLog(tmp_path / "logs" / "setup")
    op = queued_setup(store, world, request("cpu", FW)).body["id"]
    dispatch(_executor(store, world, log), store)
    assert store.get_setup(op).error.code == "launch_failed"
    failure = report(store, log, op)["failure"]
    assert failure["cause"] == "launch_failed" and failure["exit_observed"] == "not_launched"
    assert failure["exception_types"] == ["FileNotFoundError"]
    assert failure["detail"] and str(tmp_path) not in failure["detail"]


def test_unconfirmed_child_is_reported_as_such(tmp_path: Path) -> None:
    world = World(tmp_path)
    world.hang_on = "powershell.exe"
    store = make_store(tmp_path / "ops.sqlite3")
    log = SetupLog(tmp_path / "logs" / "setup")
    op = queued_setup(store, world, request("cpu", FW)).body["id"]
    dispatch(_executor(store, world, log), store)
    view = store.get_setup(op)
    assert view.recovery_required == "termination_failed"
    failure = report(store, log, op)["failure"]
    assert failure["cause"] == "child_unconfirmed" and failure["exit_observed"] == "not_observed"


def test_cancel_is_reported_with_the_cancelled_cause(tmp_path: Path) -> None:
    world = World(tmp_path)
    store = make_store(tmp_path / "ops.sqlite3")
    log = SetupLog(tmp_path / "logs" / "setup")
    op = queued_setup(store, world, request("cpu", FW)).body["id"]

    def cancel_now() -> None:
        current = store.get_setup(op)
        store.cancel_setup(
            op, current.revision, IdempotencyScope("/api/v1/setup-operations/x/cancel", key("c"))
        )

    world.during["powershell.exe"] = cancel_now
    dispatch(_executor(store, world, log), store)
    assert store.get_setup(op).status == "cancelled"
    body = report(store, log, op)
    assert body["failure"]["cause"] == "cancelled"
    finished = [r for r in records(log, op) if r["event"] == "attempt_finished"]
    assert finished[-1]["outcome"] == "cancelled" and finished[-1]["level"] == "warning"


def test_long_running_child_is_reported_never_stopped(tmp_path: Path) -> None:
    world = RealChildWorld(tmp_path, "import time; time.sleep(0.6)")
    world.install = lambda profile: None  # type: ignore[method-assign]
    store = make_store(tmp_path / "ops.sqlite3")
    log = SetupLog(tmp_path / "logs" / "setup")
    op = queued_setup(store, world, request("cpu", FW)).body["id"]
    dispatch(_executor(store, world, log, long_running_seconds=0.2), store)
    events = [r for r in records(log, op) if r["event"] == "child_long_running"]
    assert events and events[0]["level"] == "warning"
    exited = [r for r in records(log, op) if r["event"] == "child_exited"]
    assert exited[0]["exit_code"] == 0  # it ran to its own end


def test_log_write_failure_never_changes_the_setup(tmp_path: Path, caplog) -> None:
    blocker = tmp_path / "logs"
    blocker.write_text("not a directory", encoding="utf-8")
    world = World(tmp_path)
    world.fail["powershell.exe"] = 3
    store = make_store(tmp_path / "ops.sqlite3")
    log = SetupLog(blocker / "setup")
    op = queued_setup(store, world, request("cpu", FW)).body["id"]
    dispatch(_executor(store, world, log), store)
    view = store.get_setup(op)
    assert view.status == "failed" and view.error.code == "process_failed"  # unchanged
    assert log.write_failures > 0
    body = report(store, log, op)
    # The journal still answers the basic question without the file.
    assert body["failure"]["exit_code"] == 3 and body["failure"]["step_kind"] == "venv_sync"
    # The directory could not be created (a file is in the way): reported, never guessed.
    assert body["log"]["state"] == "unavailable" and body["log"]["write_failures"] > 0
    warnings = [r for r in caplog.records if r.name == "utteran_gui.setup_diagnostics"]
    assert len([r for r in warnings if "could not be written" in r.getMessage()]) == 1


def test_symlinked_log_root_is_refused(tmp_path: Path) -> None:
    if os.name == "nt":
        pytest.skip("symlink creation needs privileges on Windows")
    target = tmp_path / "elsewhere"
    target.mkdir()
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "setup").symlink_to(target, target_is_directory=True)
    log = SetupLog(tmp_path / "logs" / "setup")
    op = "setup_" + "a" * 32
    log.write(op, "error", "x")
    assert log.write_failures == 1 and list(target.iterdir()) == []
    assert log.read(op).state == "unavailable"


def test_rotation_retention_and_total_bound(tmp_path: Path) -> None:
    from datetime import UTC, datetime, timedelta

    root = tmp_path / "setup"
    log = SetupLog(root, max_file_bytes=4096, max_total_bytes=20_000, max_files=6)
    op = "setup_" + "b" * 32
    for i in range(200):
        log.write(op, "info", "step_started", step_id="venv", n=i, target="z" * 100)
    assert (root / f"{op}.jsonl").stat().st_size <= 4096
    assert (root / f"{op}.1.jsonl").exists()
    assert not any(p.name.endswith(".2.jsonl") for p in root.iterdir())
    old = root / ("setup_" + "c" * 32 + ".jsonl")
    old.write_text("{}\n", encoding="utf-8")
    past = (datetime.now(UTC) - timedelta(days=40)).timestamp()
    os.utime(old, (past, past))
    unrelated = root / "notes.txt"
    unrelated.write_text("kept", encoding="utf-8")
    for i in range(10):
        other = "setup_" + f"{i:032x}"
        log.write(other, "info", "child_exited", detail="y " * 1500)
    log._prune(root)
    files = [p for p in root.iterdir() if p.name.endswith(".jsonl")]
    assert not old.exists() and unrelated.exists()  # only our own names are touched
    assert len(files) <= 6 and sum(p.stat().st_size for p in files) <= 20_000
    # A record over the line limit is stored as a bounded, truncated marker.
    log.write(op, "error", "output_summary", lines=["e " * 199] * 64, other=["f " * 199] * 64)
    assert records(log, op)[-1].get("truncated") is True


def test_invalid_lines_make_the_log_partial_never_echoed(tmp_path: Path) -> None:
    root = tmp_path / "setup"
    log = SetupLog(root)
    op = "setup_" + "d" * 32
    log.write(op, "info", "attempt_started", attempt_id="att_" + "1" * 32)
    with open(root / f"{op}.jsonl", "ab") as handle:
        handle.write(b'not json PRIVATE\n{"v":1,"operation_id":"setup_other"}\n\xff\xfe\n')
    read = log.read(op)
    assert read.state == "partial" and read.invalid == 3 and len(read.records) == 1
    assert "PRIVATE" not in json.dumps(read.records)


COMMUNITY = "pyannote:pyannote/speaker-diarization-community-1"  # 40-char repo id


def test_plan_identifiers_round_trip_without_invalid_records(tmp_path: Path) -> None:
    """#101/#102: the community-1 target was written as ``pyannote:<long>`` (the 40+
    character run rule of the free-text redaction) and dropped on read, so every attempt
    with diarization reported ``log.state=partial`` / ``invalid_records=1``."""
    log = SetupLog(tmp_path / "setup")
    op = "setup_" + "e" * 32
    attempt = "att_" + "2" * 32
    log.write(
        op,
        "info",
        "attempt_started",
        attempt_id=attempt,
        model_ref="whisper-cpp:base",
        recipe_id="wc-vulkan",
        engine="whisper-cpp",
        diarization=True,
    )
    for step, target in (("model-asr", "whisper-cpp:base"), ("model-diar", COMMUNITY)):
        log.write(
            op,
            "info",
            "step_started",
            attempt_id=attempt,
            step_id=step,
            step_kind="model_download",
            target=target,
        )
    log.write(
        op,
        "error",
        "smoke_result",
        attempt_id=attempt,
        step_id="smoke",
        step_kind="capability_smoke",
        child_outcome="inference_failed",
        execution={"variant": "vulkan", "diarization_model": COMMUNITY[len("pyannote:") :]},
    )
    read = log.read(op)
    assert read.state == "available" and read.invalid == 0
    assert [r.get("target") for r in read.records if r["event"] == "step_started"] == [
        "whisper-cpp:base",
        COMMUNITY,
    ]
    smoke = read.records[-1]
    assert smoke["execution"]["diarization_model"] == COMMUNITY[len("pyannote:") :]


def test_only_known_catalog_identifiers_are_exempt_from_the_long_rule() -> None:
    from utteran_contracts.setup import SETUP_MODELS
    from utteran_gui.setup_trace import _KNOWN_IDENTIFIERS

    long_known = [v for v in _KNOWN_IDENTIFIERS if redact_text(v, limit=len(v)) != v]
    assert COMMUNITY in long_known  # the case that produced invalid_records=1
    assert set(_KNOWN_IDENTIFIERS) == {
        value
        for model in SETUP_MODELS.values()
        for value in (model.ref, model.model_id, model.repository_id)
    }
    for value in long_known:
        assert redact_identifier(value) is None  # without the catalog: dropped
        assert redact_identifier(value, known=_KNOWN_IDENTIFIERS) == value
    unknown = "pyannote:pyannote/speaker-diarization-community-2"
    assert redact_identifier(unknown, known=_KNOWN_IDENTIFIERS) is None
    assert redact_identifier("whisper-cpp:base") == "whisper-cpp:base"


@pytest.mark.parametrize(
    "value",
    [
        pytest.param(TOKEN, id="hf-token"),
        pytest.param(USER_PATH, id="windows-path"),
        pytest.param(POSIX_PATH, id="posix-path"),
        pytest.param("org/" + "Q7x" * 14, id="opaque-run"),
        # #102 review P2: separator-delimited parts under 32 characters, 41 characters in
        # all - redact_text masks it as <long>, so it must not be kept as an identifier.
        pytest.param("A" * 20 + "-" + "B" * 20, id="opaque-with-separator"),
        pytest.param("org/" + "-".join(["Q7x9k"] * 8), id="opaque-many-separators"),
        pytest.param("pyannote:" + "a1b2" * 10, id="prefixed-opaque"),
        pytest.param("token:" + "abcdefgh", id="assignment"),
        pytest.param("has space", id="space"),
    ],
)
def test_identifier_fields_are_kept_verbatim_or_dropped_never_partial(
    tmp_path: Path, value: str
) -> None:
    log = SetupLog(tmp_path / "setup")
    op = "setup_" + "f" * 32
    log.write(
        op,
        "info",
        "step_started",
        attempt_id="att_" + "3" * 32,
        step_id="model-x",
        step_kind="model_download",
        target=value,
        execution={"variant": "vulkan", "model_id": value},
    )
    raw = (tmp_path / "setup" / f"{op}.jsonl").read_text(encoding="utf-8")
    read = log.read(op)
    assert read.invalid == 0 and "target" not in read.records[0]
    assert "model_id" not in read.records[0]["execution"]
    assert value not in raw and "<long>" not in raw and "<path>" not in raw
    assert redact_identifier(value) is None


# --------------------------------------------------------------------------- 4. B4 smoke


class TracingSmokeWorld(SmokeWorld):
    """The smoke child answers a scripted status line and writes a scripted private trace."""

    def __init__(self, tmp: Path, status: str | None, trace: Any = None, code: int = 0) -> None:
        super().__init__(tmp)
        self.status, self.trace, self.code = status, trace, code

    def run(self, argv, *, cwd, env, on_spawn, capture_status, stdin=None, **kw) -> ChildResult:
        if argv[-2:] != ["utteran.capabilities.smoke", "run"]:
            return super().run(
                argv, cwd=cwd, env=env, on_spawn=on_spawn, capture_status=capture_status
            )
        assert stdin is not None and "keep_tail" not in kw  # B4 output is never kept
        on_spawn(FakeProcess())
        work = Path(json.loads(stdin)["work_dir"])
        if self.trace is not None:
            data = self.trace if isinstance(self.trace, bytes) else json.dumps(self.trace).encode()
            (work / CHILD_TRACE_NAME).write_bytes(data)
        return ChildResult(self.code, self.status)


def _status(outcome: str, evidence: str = "invalidated") -> str:
    return json.dumps({"schema_version": 1, "outcome": outcome, "evidence": evidence})


def _smoke(tmp_path: Path, world: SmokeWorld, settings_value=None):
    world.install("cpu")
    _model_ok(world, TURBO)
    store = make_store(tmp_path / "ops.sqlite3")
    log = SetupLog(tmp_path / "logs" / "setup")
    kw = {} if settings_value is None else {"settings": settings_value}
    op = queued_setup(store, world, verify_request(**kw)).body["id"]
    ex = smoke_executor(store, world)
    ex.diagnostics = log
    dispatch(ex, store)
    return store, log, op


def _trace(**extra: Any) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "outcome": "backend_unavailable",
        "evidence": "invalidated",
        "stage": "native_inference",
        "stages": [
            {"name": "deployment", "status": "ok", "ms": 12},
            {"name": "native_load", "status": "ok", "ms": 40},
            {"name": "native_inference", "status": "failed", "ms": 900},
        ],
        "exception": {
            "types": ["utteran.errors.BackendUnavailableError"],
            "detail": "native inference failed (exit=3221225477, markers=2)",
        },
        "execution": {
            "recipe_id": "wc-vulkan",
            "engine": "whisper-cpp",
            "variant": "vulkan",
            "device": "gpu",
            "device_index": 0,
            "vad": True,
            "diarization": True,
            "diarization_device": "cpu",
        },
        "issues": [],
        "elapsed_ms": 1000,
        **extra,
    }


def test_smoke_failure_keeps_original_outcome_stage_and_exception(tmp_path: Path) -> None:
    world = TracingSmokeWorld(tmp_path, _status("backend_unavailable"), _trace())
    store, log, op = _smoke(tmp_path, world)
    view = store.get_setup(op)
    step = next(s for s in view.steps if s.kind == "capability_smoke")
    assert step.reason_code == "smoke_backend_unavailable"  # public grouping unchanged
    failure = report(store, log, op)["failure"]
    assert failure["cause"] == "smoke_outcome" and failure["child_outcome"] == "backend_unavailable"
    assert failure["stage"] == "native_inference" and failure["evidence"] == "invalidated"
    assert failure["exception_types"] == ["utteran.errors.BackendUnavailableError"]
    assert "exit=3221225477" in failure["detail"]
    body = report(store, log, op)
    assert body["execution"]["variant"] == "vulkan" and body["stages"][-1]["status"] == "failed"


@pytest.mark.parametrize("outcome", ["inference_failed", "internal_error", "evidence_write_failed"])
def test_outcomes_grouped_as_smoke_failed_stay_distinct_privately(tmp_path, outcome) -> None:
    world = TracingSmokeWorld(tmp_path, _status(outcome), _trace(outcome=outcome))
    store, log, op = _smoke(tmp_path, world)
    step = next(s for s in store.get_setup(op).steps if s.kind == "capability_smoke")
    assert step.reason_code == "smoke_failed"
    assert report(store, log, op)["failure"]["child_outcome"] == outcome


def test_unknown_outcome_and_bad_protocol_are_never_echoed(tmp_path: Path) -> None:
    world = TracingSmokeWorld(tmp_path, _status("PRIVATE_FUTURE_CODE"), None)
    store, log, op = _smoke(tmp_path, world)
    failure = report(store, log, op)["failure"]
    assert failure["child_outcome"] == "unrecognized" and failure["cause"] == "smoke_outcome"
    raw = (tmp_path / "logs" / "setup" / f"{op}.jsonl").read_text(encoding="utf-8")
    assert "PRIVATE_FUTURE_CODE" not in raw
    for status in ("not json", None, _status("passed") + "\n" + _status("passed")):
        sub = tmp_path / f"p{abs(hash(status)) % 1000}"
        sub.mkdir()
        world = TracingSmokeWorld(sub, status, None)
        store, log, op = _smoke(sub, world)
        failure = report(store, log, op)["failure"]
        assert failure["cause"] == "smoke_protocol_invalid" and failure["child_outcome"] is None


def test_nonzero_exit_with_passed_line_is_not_success(tmp_path: Path) -> None:
    world = TracingSmokeWorld(tmp_path, _status("passed", "recorded"), None, code=1)
    store, log, op = _smoke(tmp_path, world)
    assert store.get_setup(op).status == "failed"
    failure = report(store, log, op)["failure"]
    assert failure["exit_code"] == 1 and failure["child_outcome"] == "passed"


def test_tampered_private_trace_is_validated_and_redacted(tmp_path: Path) -> None:
    hostile = _trace(
        stage="../../etc",
        stages=[{"name": "x; rm", "status": "ok", "ms": 1}] + [_trace()["stages"][0]] * 40,
        exception={
            "types": ["Fine", "bad type!", "x" * 500],
            "detail": f"fail {USER_PATH} {TOKEN} " + "\x1b[2J" + "d" * 5000,
        },
        execution={"engine": "whisper-cpp", "device": "../../x y", "evil": "1", "device_index": -5},
        issues=["venv:profile_missing", "Bad Issue!"],
        extra_key={"a": 1},
    )
    world = TracingSmokeWorld(tmp_path, _status("inference_failed"), hostile)
    store, log, op = _smoke(tmp_path, world)
    body = report(store, log, op)
    failure = body["failure"]
    assert failure["stage"] is None and failure["exception_types"] == ["Fine"]
    assert TOKEN not in failure["detail"] and "alice" not in failure["detail"]
    assert "\x1b" not in failure["detail"] and len(failure["detail"]) <= 1000
    assert failure["issues"] == ["venv:profile_missing"]
    assert body["execution"].get("device") is None and "evil" not in body["execution"]
    assert "device_index" not in body["execution"] and len(body["stages"]) <= 32
    assert parse_child_trace(b"\xff" * 10) is None and parse_child_trace(b"x" * 40000) is None


def test_prompt_in_settings_never_reaches_the_log(tmp_path: Path) -> None:
    from test_f_setup import asr_settings

    leaky = _trace(exception={"types": ["ValueError"], "detail": "bad prompt"})
    world = TracingSmokeWorld(tmp_path, _status("inference_failed"), leaky)
    store, log, op = _smoke(tmp_path, world, asr_settings(initial_prompt=PROMPT))
    raw = (tmp_path / "logs" / "setup" / f"{op}.jsonl").read_text(encoding="utf-8")
    assert PROMPT not in raw and PROMPT not in json.dumps(report(store, log, op))


def test_retry_attempts_are_separate_and_selected_by_id(tmp_path: Path) -> None:
    world = TracingSmokeWorld(tmp_path, _status("out_of_memory"), _trace(outcome="out_of_memory"))
    store, log, op = _smoke(tmp_path, world)
    failed = store.get_setup(op)
    obs = world.observer.observe()
    retried = store.retry_setup(
        failed.id,
        failed.revision,
        IdempotencyScope(f"/api/v1/setup-operations/{failed.id}/retry", key("retry")),
        fingerprint=obs.fingerprint,
        credentials=obs.credentials,
    ).body["id"]
    world.status, world.trace = _status("passed", "recorded"), None
    ex = smoke_executor(store, world)
    ex.diagnostics = log
    dispatch(ex, store)
    assert store.get_setup(retried).status == "succeeded"
    first = report(store, log, op)
    assert first["failure"]["child_outcome"] == "out_of_memory"
    second = report(store, log, retried)
    assert second["failure"] is None and second["attempt_id"] != first["attempt_id"]
    assert all(r["operation_id"] == retried for r in records(log, retried))
    # An attempt ID of another operation is not found (no cross-operation reads).
    from utteran_control.errors import ControlError

    with pytest.raises(ControlError):
        build_report(store, log, retried, first["attempt_id"])


def test_resume_creates_a_second_attempt_with_its_own_records(tmp_path: Path) -> None:
    from test_b8_setup import PYA, approve, plan, start

    world = World(tmp_path)
    world.install("cpu")
    world.credential = True
    store = make_store(tmp_path / "ops.sqlite3")
    log = SetupLog(tmp_path / "logs" / "setup")
    accepted = plan(store, world, request("cpu", FW, PYA))
    approval = approve(store, world, accepted, tuple(accepted.body["required_agreements"]))
    op = start(store, world, approval).body["id"]
    world.token_access = "agreement_required"
    dispatch(_executor(store, world, log), store)
    waiting = store.get_setup(op)
    assert waiting.status == "waiting_user"
    obs = world.observer.observe()
    world.token_access = "available"
    store.resume_setup(
        op,
        waiting.revision,
        IdempotencyScope(f"/api/v1/setup-operations/{op}/resume", key("res")),
        fingerprint=obs.fingerprint,
        credentials=obs.credentials,
    )
    dispatch(_executor(store, world, log), store)
    final = store.get_setup(op)
    assert final.status == "succeeded" and len(final.attempts) == 2
    a1, a2 = (a.id for a in final.attempts)
    old = report(store, log, op, a1)
    assert old["attempt_number"] == 1
    assert (
        next(s for s in old["steps"] if s["kind"] == "credential_preflight")["status"] == "pending"
    )
    assert report(store, log, op, a2)["failure"] is None
    # The credential preflight output (with the token) is never kept anywhere.
    raw = (tmp_path / "logs" / "setup" / f"{op}.jsonl").read_text(encoding="utf-8")
    assert SECRET not in raw

    # Simulate a rotation boundary and then loss of the older generation. The
    # other attempt's complete log must never make the selected one available.
    current = log.root / f"{op}.jsonl"
    rotated = log.root / f"{op}.1.jsonl"
    lines = raw.splitlines(keepends=True)
    rotated.write_text(
        "".join(line for line in lines if json.loads(line)["attempt_id"] == a1), encoding="utf-8"
    )
    current.write_text(
        "".join(line for line in lines if json.loads(line)["attempt_id"] == a2), encoding="utf-8"
    )
    restarted_log = SetupLog(log.root)
    assert report(store, restarted_log, op, a1)["log"]["file"] == f"logs/setup/{op}.1.jsonl"
    assert report(store, restarted_log, op, a2)["log"]["file"] == f"logs/setup/{op}.jsonl"
    rotated.unlink()
    missing = report(store, restarted_log, op, a1)
    assert missing["log"]["state"] == "missing" and missing["log"]["file"] is None
    assert report(store, restarted_log, op, a2)["log"]["state"] == "available"


def test_selected_attempt_detects_a_missing_record_after_restart(
    tmp_path: Path, monkeypatch
) -> None:
    world = World(tmp_path)
    store = make_store(tmp_path / "ops.sqlite3")
    log = SetupLog(tmp_path / "logs" / "setup")
    op = queued_setup(store, world, request("cpu", FW)).body["id"]
    original = log._write

    def interrupted_write(operation_id, level, event, **fields):
        if event == "step_finished":
            raise OSError("synthetic write failure")
        return original(operation_id, level, event, **fields)

    monkeypatch.setattr(log, "_write", interrupted_write)
    dispatch(_executor(store, world, log), store)
    before = report(store, log, op)["log"]
    after = report(store, SetupLog(log.root), op)["log"]
    assert before["write_failures"] > 0 and before["state"] == "partial"
    assert after["write_failures"] == 0 and after["state"] == "partial"
    assert before["file"] == after["file"]


def test_typed_smoke_observations_are_private_and_validated(tmp_path: Path) -> None:
    observations = [{"kind": "native", "status": "route_unverified", "decoder_markers": 0}]
    trace = _trace(diagnostics=observations)
    trace["execution"].update({"beam_size": 5, "word_timestamps": True})
    world = TracingSmokeWorld(tmp_path, _status("backend_unavailable"), trace)
    store, log, op = _smoke(tmp_path, world)
    smoke = next(r for r in records(log, op) if r["event"] == "smoke_result")
    assert smoke["diagnostics"][0]["decoder_markers"] == 0
    assert smoke["execution"]["beam_size"] == 5
    assert smoke["execution"]["word_timestamps"] is True
    public_report = report(store, log, op)
    assert public_report["log"]["state"] == "available"
    assert public_report["failure"]["child_outcome"] == "backend_unavailable"
    assert "diagnostics" not in json.dumps(public_report)

    observations[0]["sensitive_unexpected"] = TOKEN
    invalid = parse_child_trace(json.dumps(trace).encode())
    assert invalid["diagnostics_invalid"] is True and "diagnostics" not in invalid
    assert TOKEN not in json.dumps(invalid)


# ------------------------------------------------------------- 5. the B4 child itself


def test_core_trace_names_match_the_gui_allowlists() -> None:
    assert core_smoke.SMOKE_OUTCOMES == CHILD_OUTCOMES
    assert core_smoke.SMOKE_STAGES == SMOKE_STAGES


def _traced(env: Env, settings_value, runtime) -> tuple[Any, dict[str, Any] | None]:
    trace = core_smoke.SmokeTrace()
    token = core_smoke._TRACE.set(trace)
    try:
        result = env.smoke(settings_value, runtime)
    finally:
        core_smoke._TRACE.reset(token)
    trace.write(result)
    data = (env.work / CHILD_TRACE_NAME).read_bytes() if trace.work_dir else None
    return result, None if data is None else parse_child_trace(data)


def test_child_trace_records_the_cause_of_an_inference_failure(settings, tmp_path) -> None:
    env = Env(tmp_path)
    secret_settings = settings.model_copy(
        update={"asr": settings.asr.model_copy(update={"initial_prompt": PROMPT})}
    )
    error = RuntimeError(f"CUDA failed at {env.model_dir} for {PROMPT} using {TOKEN}")
    result, trace = _traced(env, secret_settings, FakeRuntime(**{"raise": error}))
    assert result.outcome == "inference_failed" and result.evidence == "invalidated"
    assert trace is not None and trace["child_outcome"] == "inference_failed"
    assert trace["stage"] == "asr_load" and trace["exception_types"] == ["RuntimeError"]
    for leaked in (str(env.model_dir), PROMPT, TOKEN, str(tmp_path)):
        assert leaked not in trace["detail"]
    assert trace["execution"]["recipe_id"] == "fw-cpu" and trace["execution"]["device"] == "cpu"
    assert {s["name"] for s in trace["stages"]} >= {"deployment", "precheck", "fixture"}
    # The stdout protocol is unchanged: exactly three keys.
    assert set(result.to_wire()) == {"schema_version", "outcome", "evidence"}


def test_child_trace_for_a_precheck_refusal(settings, tmp_path) -> None:
    env = Env(tmp_path)
    for name in ("model.bin", "config.json"):
        (env.model_dir / name).unlink()
    result, trace = _traced(env, settings, FakeRuntime())
    assert result.outcome in {"model_missing", "recipe_unavailable"}
    assert trace is not None and trace["stage"] in {"precheck", "deployment"}
    assert trace.get("exception_types") is None


def test_child_trace_compute_mismatch_stage(settings, tmp_path) -> None:
    env = Env(tmp_path)
    result, trace = _traced(env, settings, FakeRuntime(compute_type="float32"))
    assert result.outcome == "compute_mismatch"
    assert trace is not None and trace["stage"] == "compute_check"
    assert trace["execution"]["observed_compute_type"] == "float32"


def test_real_smoke_child_writes_a_private_trace_and_keeps_stdout_strict(
    settings, tmp_path
) -> None:
    """Real `python -m utteran.capabilities.smoke run` on a marked root without a model."""
    from utteran_paths import DEV_MARKER_CONTENT, DEV_MARKER_NAME

    root = tmp_path / "dev-root"
    root.mkdir()
    (root / DEV_MARKER_NAME).write_text(DEV_MARKER_CONTENT, encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    body = dict(
        schema_version=1,
        profile_id="cpu",
        recipe_id="fw-cpu",
        model_id="tiny",
        settings=settings.to_wire(),
        work_dir=str(work),
    )
    completed = subprocess.run(
        [sys.executable, "-B", "-m", "utteran.capabilities.smoke", "run"],
        input=json.dumps(body).encode(),
        env={
            **os.environ,
            "PYTHONPATH": str(ROOT / "src"),
            "UTTERAN_DATA_ROOT": str(root),
            "UTTERAN_PROFILE": "cpu",
        },
        cwd=tmp_path,
        capture_output=True,
        timeout=120,
    )
    assert completed.returncode == 0 and completed.stderr == b""
    status = json.loads(completed.stdout)
    assert set(status) == {"schema_version", "outcome", "evidence"}
    trace = parse_child_trace((work / CHILD_TRACE_NAME).read_bytes())
    assert trace is not None and trace["child_outcome"] == status["outcome"]
    assert trace["stage"] is not None
    assert str(tmp_path) not in (work / CHILD_TRACE_NAME).read_text(encoding="utf-8")


# --------------------------------------------------------------------------- 6. HTTP


@pytest.fixture
def report_client(tmp_path: Path):
    from fastapi.testclient import TestClient

    from test_b7_jobs import SESSION, Env, FakeRunner
    from utteran_gui.api import SESSION_HEADER, create_app
    from utteran_gui.job_runtime import JobRuntime, SetupComponents
    from utteran_gui.operation_queue import OperationQueue
    from utteran_gui.setup_executor import ProductionStepAdapter

    (tmp_path / "env").mkdir()
    (tmp_path / "world").mkdir()
    env = Env(tmp_path / "env", None)
    world = World(tmp_path / "world")
    world.install("cpu")
    log = SetupLog(tmp_path / "logs" / "setup")
    queue = OperationQueue()
    runtime = JobRuntime(
        store_path=env.store.path,
        settings_path=env.settings_path,
        legacy_queue=queue,
        provider=env.provider,
        runner=FakeRunner(env),
        job_dir=env.tmp / "jobs",
        autostart_dispatcher=False,
        setup=SetupComponents(
            observer=world.observer,
            adapter=ProductionStepAdapter(world.cli),
            runner=world,
            work_dir=world.tmp,
            log=log,
        ),
    )
    app = create_app(
        SESSION,
        repo_root=ROOT,
        operation_queue=queue,
        enable_v1_settings=True,
        v1_authority="127.0.0.1:8765",
        v1_store_path=env.settings_path,
        enable_v1_jobs=True,
        v1_jobs_runtime=runtime,
        enable_v1_setup=True,
        enable_v1_events=True,
    )
    with TestClient(
        app, base_url="http://127.0.0.1:8765", headers={SESSION_HEADER: SESSION}
    ) as client:
        yield client, runtime, world, log


def test_report_route_is_read_only_authenticated_and_scoped(report_client, monkeypatch) -> None:
    from test_b8_setup import counts

    c, runtime, world, log = report_client
    store = runtime.store
    world.fail["download"] = 4
    op = queued_setup(store, world, request("cpu", FW)).body["id"]
    other = queued_setup(store, world, request("cpu", FW)).body["id"]
    if store.queue().dispatch == "paused":  # v1 starts paused; resumed explicitly here
        store.set_dispatch(store.queue().revision, "running")
    for _ in range(2):
        candidate = store.next_dispatchable()
        runtime.setup_executor.dispatch(*candidate, current_owner())
    before_db, before_calls = counts(store), list(world.calls)
    before_log = (log.root / f"{op}.jsonl").read_bytes()
    response = c.get(f"/api/v1/setup-operations/{op}/report")
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "no-store"
    body = response.json()
    SetupFailureReport.model_validate(body)
    assert body["operation_id"] == op and body["failure"]["exit_code"] == 4
    assert body["failure"]["step_kind"] == "model_download"
    attempt = body["attempt_id"]
    assert c.get(f"/api/v1/setup-operations/{op}/report?attempt_id={attempt}").status_code == 200
    # Read only: no store row, no child, no log line was added by the GETs.
    assert counts(store) == before_db and world.calls == before_calls
    assert (log.root / f"{op}.jsonl").read_bytes() == before_log
    # Scoped: another operation's attempt, malformed IDs, unknown IDs -> 404.
    other_attempt = c.get(f"/api/v1/setup-operations/{other}/report").json()["attempt_id"]
    assert other_attempt != attempt
    for path in (
        f"/api/v1/setup-operations/{op}/report?attempt_id={other_attempt}",
        f"/api/v1/setup-operations/{op}/report?attempt_id=../../etc/passwd",
        "/api/v1/setup-operations/setup_" + "0" * 32 + "/report",
        "/api/v1/setup-operations/not-an-id/report",
    ):
        assert c.get(path).status_code == 404, path
    # Authenticated like every v1 route.
    from utteran_gui.api import SESSION_HEADER

    anonymous = c.get(
        f"/api/v1/setup-operations/{op}/report", headers={SESSION_HEADER: "wrong-session"}
    )
    assert anonymous.status_code in {401, 403}
    # The B9 public diagnostics are unchanged: fixed codes only, no exit code / text.
    diag = c.get(f"/api/v1/setup-operations/{op}/diagnostics").json()
    assert set(diag["items"][0]) == {"timestamp", "code", "message_key", "stage", "attempt_id"}
    assert "exit_code" not in json.dumps(diag) and "output" not in json.dumps(diag)

    from utteran_gui import log_locations

    opened: list[Path] = []
    monkeypatch.setattr(log_locations, "open_log_folder", lambda root: not opened.append(root))
    url = f"/api/v1/setup-operations/{op}/log-folder"
    active = c.post(url, params={"attempt_id": attempt}, json={"path": "ignored"})
    assert active.status_code == 200 and active.json()["file"] == f"logs/setup/{op}.jsonl"
    assert opened == [log.root]
    assert c.post(url, params={"attempt_id": other_attempt}).status_code == 404
    assert c.post(url, params={"attempt_id": "../outside"}).status_code == 404
    assert c.post(
        url, params={"attempt_id": attempt}, headers={SESSION_HEADER: "wrong"}
    ).status_code in {401, 403}
    (log.root / f"{op}.jsonl").unlink()
    assert c.post(url, params={"attempt_id": attempt}).status_code == 404
    assert opened == [log.root]


def test_gui_modules_stay_core_free() -> None:
    completed = subprocess.run(
        [
            sys.executable,
            "-B",
            "-c",
            "import sys, utteran_gui.setup_trace, utteran_gui.setup_report, "
            "utteran_contracts.setup_report, utteran_contracts.redaction\n"
            "assert 'utteran' not in sys.modules\n",
        ],
        capture_output=True,
        timeout=30,
    )
    assert completed.returncode == 0, completed.stderr


def test_executor_still_concurrent_safe_with_shared_log(tmp_path: Path) -> None:
    log = SetupLog(tmp_path / "setup")
    op = "setup_" + "e" * 32

    def writer(n: int) -> None:
        for i in range(200):
            log.write(op, "info", "child_exited", attempt_id="att_" + f"{n:032x}", exit_code=i)

    threads = [threading.Thread(target=writer, args=(n,)) for n in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    read = log.read(op)
    assert read.state == "available" and len(read.records) == 800


def test_successful_setup_has_no_error_records_even_with_expected_nonzero_exits(
    tmp_path: Path,
) -> None:
    """`models verify` exits 1 for a missing model before the download: not an error."""
    world = World(tmp_path)
    store = make_store(tmp_path / "ops.sqlite3")
    log = SetupLog(tmp_path / "logs" / "setup")
    op = queued_setup(store, world, request("cpu", FW)).body["id"]
    dispatch(_executor(store, world, log), store)
    assert store.get_setup(op).status == "succeeded"
    levels = {(r["level"], r["event"]) for r in records(log, op)}
    assert not any(level in {"error", "warning"} for level, _ in levels), levels
    exits = [r["exit_code"] for r in records(log, op) if r["event"] == "child_exited"]
    assert 1 in exits  # the expected "not verified yet" exit was recorded, as info
    assert report(store, log, op)["failure"] is None


# =========================================================================== #102 review
# P2-1: diagnostics never change the setup ------------------------------------------------

HOSTILE_TRACES: list[Any] = [
    {"schema_version": 1, "evidence": []},
    {"schema_version": 1, "outcome": [], "stage": {}, "stages": "x"},
    {"schema_version": 1, "stages": [{"name": [], "status": {}, "ms": "1"}, 7, None]},
    {"schema_version": 1, "exception": [], "execution": [1, 2], "issues": {"a": 1}},
    {"schema_version": 1, "exception": {"types": {"x": 1}, "detail": ["a"]}},
    {"schema_version": 1, "elapsed_ms": 10**30, "execution": {"device_index": True}},
    [1, 2, 3],
    b"[" * 3000 + b"]" * 3000,  # deep JSON
    b"\xff\xfe not utf8",
    b"{" + b'"k":1,' * 6000 + b'"schema_version":1}',  # over the size limit
]


HOSTILE_IDS = [
    "evidence-list",
    "outcome-list-stage-dict",
    "stages-bad-items",
    "exception-list-execution-list",
    "types-dict-detail-list",
    "huge-int-bool-index",
    "top-level-list",
    "deep-json",
    "invalid-utf8",
    "oversized-json",
]
assert len(HOSTILE_IDS) == len(HOSTILE_TRACES)


# Short explicit IDs: a long value in the test ID would exceed the Windows env var limit
# (PYTEST_CURRENT_TEST, 32767 characters).
@pytest.mark.parametrize("hostile", HOSTILE_TRACES, ids=HOSTILE_IDS)
def test_parse_child_trace_never_raises(hostile: Any) -> None:
    data = hostile if isinstance(hostile, bytes) else json.dumps(hostile).encode()
    result = parse_child_trace(data)
    assert result is None or isinstance(result, dict)
    if isinstance(result, dict):
        for key in ("evidence", "stage"):
            assert result.get(key) is None or isinstance(result[key], str)
        assert isinstance(result["stages"], list) and isinstance(result["issues"], list)


def _verify_dirs(world: World) -> list[Path]:
    return sorted(world.tmp.glob("utteran-setup-verify-*"))


@pytest.mark.parametrize("hostile", HOSTILE_TRACES[:7], ids=HOSTILE_IDS[:7])
@pytest.mark.parametrize("passed", [True, False])
def test_broken_trace_keeps_the_protocol_result_and_cleanup(tmp_path, hostile, passed) -> None:
    data = hostile if isinstance(hostile, bytes) else json.dumps(hostile).encode()
    status = _status("passed", "recorded") if passed else _status("out_of_memory")
    world = TracingSmokeWorld(tmp_path, status, data)
    store, log, op = _smoke(tmp_path, world)
    view = store.get_setup(op)
    step = next(s for s in view.steps if s.kind == "capability_smoke")
    if passed:
        assert view.status == "succeeded" and step.status == "succeeded"
    else:
        assert view.status == "failed" and step.reason_code == "smoke_out_of_memory"
    assert _verify_dirs(world) == []  # the work dir was removed as before
    SetupFailureReport.model_validate(report(store, log, op))


@pytest.mark.parametrize("passed", [True, False])
def test_diagnostics_exceptions_never_reach_the_setup(tmp_path, monkeypatch, passed) -> None:
    import utteran_gui.setup_executor as executor_module

    def boom(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("diagnostics broke")

    monkeypatch.setattr(executor_module, "read_child_trace", boom)
    monkeypatch.setattr(executor_module, "summarize_output", boom)
    monkeypatch.setattr(executor_module, "outcome_code", boom)
    monkeypatch.setattr(SetupLog, "_write", boom)
    status = _status("passed", "recorded") if passed else _status("model_load_failed")
    world = TracingSmokeWorld(tmp_path, status, _trace())
    store, log, op = _smoke(tmp_path, world)
    view = store.get_setup(op)
    assert view.status == ("succeeded" if passed else "failed")
    if not passed:
        assert view.error is not None and view.error.code == "smoke_failed"
    assert _verify_dirs(world) == [] and store.active_job() is None
    assert log.write_failures > 0


def test_unreaped_smoke_child_files_are_kept(tmp_path: Path) -> None:
    from utteran_gui.setup_executor import ChildUnconfirmed

    class Hanging(TracingSmokeWorld):
        def run(self, argv, *, cwd, env, on_spawn, capture_status, stdin=None, **kw):
            if argv[-2:] != ["utteran.capabilities.smoke", "run"]:
                return super().run(
                    argv,
                    cwd=cwd,
                    env=env,
                    on_spawn=on_spawn,
                    capture_status=capture_status,
                    stdin=stdin,
                    **kw,
                )
            on_spawn(FakeProcess(alive=True))
            (Path(json.loads(stdin)["work_dir"]) / CHILD_TRACE_NAME).write_bytes(b"[[[")
            raise ChildUnconfirmed

    world = Hanging(tmp_path, None)
    store, _log, op = _smoke(tmp_path, world)
    assert store.get_setup(op).recovery_required == "termination_failed"
    kept = _verify_dirs(world)
    assert len(kept) == 1 and (kept[0] / CHILD_TRACE_NAME).exists()  # recovery decides


REAL_SMOKE_CHILD = r"""
import json, pathlib, sys
request = json.loads(sys.stdin.buffer.read())
work = pathlib.Path(request["work_dir"])
(work / "smoke-diagnostic.json").write_text(sys.argv[2])
sys.stdout.write(sys.argv[1] + "\n")
"""


@pytest.mark.parametrize("passed", [True, False])
def test_real_child_with_a_broken_trace(tmp_path: Path, passed: bool) -> None:
    """A real process with real pipes and stdin writes a malformed trace."""
    status = _status("passed", "recorded") if passed else _status("backend_unavailable")
    broken = json.dumps({"schema_version": 1, "evidence": [], "stages": {"a": 1}})

    class Real(TracingSmokeWorld):
        def run(self, argv, *, cwd, env, on_spawn, capture_status, stdin=None, **kw):
            if argv[-2:] != ["utteran.capabilities.smoke", "run"]:
                return super().run(
                    argv,
                    cwd=cwd,
                    env=env,
                    on_spawn=on_spawn,
                    capture_status=capture_status,
                    stdin=stdin,
                    **kw,
                )
            return ProcessChildRunner().run(
                [*_python(REAL_SMOKE_CHILD), status, broken],
                cwd=cwd,
                env=dict(os.environ),
                on_spawn=on_spawn,
                capture_status=capture_status,
                stdin=stdin,
            )

    world = Real(tmp_path, None)
    store, log, op = _smoke(tmp_path, world)
    view = store.get_setup(op)
    assert view.status == ("succeeded" if passed else "failed")
    assert _verify_dirs(world) == []
    failure = report(store, log, op)["failure"]
    if not passed:
        assert failure["child_outcome"] == "backend_unavailable"


# P2-2: stored records are untrusted --------------------------------------------------------


def _tamper(log: SetupLog, op: str, attempt: str, lines: list[Any]) -> None:
    with open(log.root / f"{op}.jsonl", "ab") as handle:
        for line in lines:
            if isinstance(line, bytes):
                handle.write(line + b"\n")
            else:
                handle.write(json.dumps(line).encode() + b"\n")


def test_tampered_log_is_revalidated_and_redacted_on_read(report_client) -> None:
    c, runtime, world, log = report_client
    store = runtime.store
    world.fail["download"] = 4
    op = queued_setup(store, world, request("cpu", FW)).body["id"]
    if store.queue().dispatch == "paused":
        store.set_dispatch(store.queue().revision, "running")
    runtime.setup_executor.dispatch(*store.next_dispatchable(), current_owner())
    attempt = store.get_setup(op).attempts[-1].id
    failing = store.get_setup(op).error.step_id
    base = {"v": 1, "ts": "2026-11-30T00:00:00+00:00", "operation_id": op, "attempt_id": attempt}
    secret_detail = f"failed at {USER_PATH} with {TOKEN} \x1b[2J‮" + "q" * 3000
    _tamper(
        log,
        op,
        attempt,
        [
            # a valid shape with secret-shaped, control and over-long text: redacted on read
            {
                **base,
                "level": "error",
                "event": "child_failed",
                "step_id": failing,
                "cause": "launch_failed",
                "detail": secret_detail,
                "exception_type": "OSError",
            },
            {
                **base,
                "level": "error",
                "event": "output_summary",
                "step_id": failing,
                "lines": [
                    f"error token={TOKEN}",
                    "plain error at " + POSIX_PATH,
                    "hf_ab",
                    "cdEF12345678xyz",
                ],
            },
            # invalid types / vocabulary: dropped whole
            {**base, "level": "error", "event": "attempt_finished", "cause": ["launch_failed"]},
            {**base, "level": "error", "event": "attempt_finished", "cause": "pwned"},
            {**base, "level": "error", "event": "step_finished", "status": "succeeded!!"},
            {**base, "level": "error", "event": "smoke_result", "evidence": {"x": 1}},
            {**base, "level": "error", "event": "child_exited", "exit_code": "4"},
            {**base, "level": "nope", "event": "child_exited"},
            {**base, "level": "error", "event": "unknown_event"},
            {**base, "level": "error", "event": "child_exited", "ts": ["x"]},
            b"[" * 2000 + b"]" * 2000,
            b'{"v":1,"operation_id":"' + op.encode() + b'","detail":"\xff\xfe',
            b"x" * 20000,
        ],
    )
    read = log.read(op)
    assert read.state == "partial" and read.invalid >= 11
    response = c.get(f"/api/v1/setup-operations/{op}/report")
    assert response.status_code == 200
    body = response.json()
    SetupFailureReport.model_validate(body)
    text = response.text
    for leaked in (TOKEN, TOKEN[3:], "alice", "\\u001b", "\\u202e", "pwned", "succeeded!!"):
        assert leaked not in text, leaked
    assert body["log"]["state"] == "partial"
    # Legitimate technical facts survive: the journal exit code and the redacted lines.
    assert body["failure"]["exit_code"] == 4
    summary = body["failure"]["output_summary"]
    assert any("plain error at <path>" in line for line in summary)
    assert not any("cdEF12345678xyz" in line for line in summary)  # wrapped token rest


def test_report_falls_back_to_the_journal_when_a_record_slips_through(
    tmp_path: Path, monkeypatch
) -> None:
    from utteran_gui import setup_trace

    world = World(tmp_path)
    world.fail["powershell.exe"] = 3
    store = make_store(tmp_path / "ops.sqlite3")
    log = SetupLog(tmp_path / "logs" / "setup")
    op = queued_setup(store, world, request("cpu", FW)).body["id"]
    dispatch(_executor(store, world, log), store)
    attempt = store.get_setup(op).attempts[-1].id
    original = setup_trace.SetupLog.read

    def poisoned(self: SetupLog, operation_id: str) -> setup_trace.ReadResult:
        result = original(self, operation_id)
        bad = {
            "v": 1,
            "ts": "2026-11-30T00:00:00+00:00",
            "level": "error",
            "event": "child_failed",
            "operation_id": operation_id,
            "attempt_id": attempt,
            "step_id": "venv",
            "detail": "x" * 5000,
            "exception_type": "Bad type!",
        }
        return setup_trace.ReadResult([*result.records, bad], result.state, result.invalid)

    monkeypatch.setattr(setup_trace.SetupLog, "read", poisoned)
    body = report(store, log, op)
    assert body["log"]["state"] == "partial"
    assert body["failure"]["exit_code"] == 3 and body["failure"]["detail"] is None
    assert body["failure"]["exception_types"] == []


def test_redaction_cut_never_keeps_half_a_secret() -> None:
    prompt = "confidential meeting prompt about project zeta"
    for offset in range(0, 40, 3):
        text = "w " * (628 + offset) + prompt + " tail"
        out = redact_text(text, private_values=[prompt], limit=300)
        assert "confidential" not in out and "zeta" not in out
        token_text = "w " * (628 + offset) + TOKEN
        assert TOKEN[3:12] not in redact_text(token_text, limit=300)


# P2-3: file-system boundary ----------------------------------------------------------------

OP = "setup_" + "f" * 32


def _posix_only() -> None:
    if os.name == "nt":
        pytest.skip("POSIX symlink/FIFO semantics; Windows reparse is covered by the stub test")


def test_symlinked_parent_or_ancestor_is_refused(tmp_path: Path) -> None:
    _posix_only()
    outside = tmp_path / "outside"
    (outside / "setup").mkdir(parents=True)
    data = tmp_path / "data"
    data.mkdir()
    (data / "logs").symlink_to(outside, target_is_directory=True)  # parent link
    log = SetupLog(data / "logs" / "setup")
    log.write(OP, "error", "child_exited", exit_code=1)
    assert log.write_failures == 1 and list((outside / "setup").iterdir()) == []
    assert log.read(OP).state == "unavailable"
    real = tmp_path / "real"
    (real / "logs" / "setup").mkdir(parents=True)
    (tmp_path / "alias").symlink_to(real, target_is_directory=True)  # ancestor link
    log = SetupLog(tmp_path / "alias" / "logs" / "setup")
    log.write(OP, "error", "child_exited", exit_code=1)
    assert log.write_failures == 1 and list((real / "logs" / "setup").iterdir()) == []


def test_directory_swapped_after_first_use_is_refused(tmp_path: Path) -> None:
    _posix_only()
    root = tmp_path / "logs" / "setup"
    log = SetupLog(root)
    log.write(OP, "info", "child_exited", exit_code=0)
    assert log.write_failures == 0
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    os.rename(root, tmp_path / "logs" / "moved")
    root.symlink_to(elsewhere, target_is_directory=True)
    log.write(OP, "info", "child_exited", exit_code=0)
    assert log.write_failures == 1 and list(elsewhere.iterdir()) == []
    assert log.read(OP).state == "unavailable"


def test_special_files_are_never_opened_or_followed(tmp_path: Path) -> None:
    _posix_only()
    root = tmp_path / "setup"
    root.mkdir()
    os.mkfifo(root / f"{OP}.jsonl")  # a FIFO: open() would block without O_NONBLOCK
    log = SetupLog(root)
    done = threading.Event()

    def attempt() -> None:
        log.write(OP, "error", "child_exited", exit_code=1)
        log.read(OP)
        log._prune(root)
        done.set()

    thread = threading.Thread(target=attempt, daemon=True)
    thread.start()
    assert done.wait(10), "a FIFO blocked the diagnostics"
    assert log.write_failures == 1 and log.read(OP).state == "unavailable"
    assert stat.S_ISFIFO(os.lstat(root / f"{OP}.jsonl").st_mode)  # prune left it alone
    # A directory with the log's name is refused as well.
    other = "setup_" + "1" * 32
    (root / f"{other}.jsonl").mkdir()
    log.write(other, "error", "child_exited", exit_code=1)
    assert log.write_failures == 2


def test_rotation_target_link_is_refused(tmp_path: Path) -> None:
    _posix_only()
    root = tmp_path / "setup"
    log = SetupLog(root, max_file_bytes=300)
    log.write(OP, "info", "child_exited", exit_code=0)
    victim = tmp_path / "victim.txt"
    victim.write_text("keep", encoding="utf-8")
    (root / f"{OP}.1.jsonl").symlink_to(victim)
    for _ in range(5):
        log.write(OP, "info", "child_exited", exit_code=0, detail="r " * 50)
    assert log.write_failures > 0 and victim.read_text(encoding="utf-8") == "keep"
    assert os.path.islink(root / f"{OP}.1.jsonl")


def test_windows_reparse_attribute_is_refused(tmp_path: Path, monkeypatch) -> None:
    """Stub: an lstat that reports FILE_ATTRIBUTE_REPARSE_POINT (junction / mount point)."""
    from types import SimpleNamespace

    from utteran_gui import setup_trace

    root = tmp_path / "logs" / "setup"
    real_lstat = os.lstat

    def lstat(path: Any, *args: Any, **kwargs: Any) -> Any:
        info = real_lstat(path, *args, **kwargs)
        if Path(path) == tmp_path / "logs":
            return SimpleNamespace(
                st_mode=info.st_mode, st_file_attributes=0x400, st_size=0, st_mtime=0
            )
        return info

    root.mkdir(parents=True)
    monkeypatch.setattr(setup_trace.os, "lstat", lstat)
    log = SetupLog(root)
    log.write(OP, "error", "child_exited", exit_code=1)
    assert log.write_failures == 1 and list(root.iterdir()) == []
    assert log.read(OP).state == "unavailable"
    assert setup_trace._is_reparse(SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=0x400))


# P1-1: which tree does an interpreter run? ------------------------------------------------


def _origin(python: str, *args: str) -> tuple[int, dict[str, Any]]:
    completed = subprocess.run(
        [python, "-I", "-B", str(ROOT / "tools" / "check_runtime_origin.py"), *args],
        capture_output=True,
        timeout=60,
    )
    return completed.returncode, json.loads(completed.stdout)


@pytest.mark.parametrize("role", ["gui", "profile"])
def test_origin_check_reports_this_tree_and_revision(role: str) -> None:
    code, body = _origin(sys.executable, "--role", role, "--expect-root", str(ROOT))
    if not str(Path(body["modules"][next(iter(body["modules"]))]["origin"])).startswith(str(ROOT)):
        pytest.skip("this interpreter does not import the checkout under test")
    assert code == 0 and body["ok"] is True and body["isolated"] is True
    marker = "utteran_gui.setup_trace" if role == "gui" else "utteran.capabilities.smoke"
    assert body["modules"][marker]["diagnostics_revision"] == 4
    if role == "profile":
        assert body["modules"]["utteran.asr.whisper_cpp"]["under_expected_root"] is True


def test_origin_check_fails_for_another_tree(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    code, body = _origin(sys.executable, "--role", "profile", "--expect-root", str(tmp_path))
    assert code == 1 and body["ok"] is False
    assert all(m.get("under_expected_root") is False for m in body["modules"].values())
    code, body = _origin(sys.executable, "--role", "gui", "--expect-root", str(tmp_path / "x"))
    assert code == 2 and body == {"ok": False, "error": "expect_root_has_no_src"}


def test_origin_check_reads_git_heads_of_worktrees(tmp_path: Path) -> None:
    sys.path.insert(0, str(ROOT / "tools"))
    try:
        import check_runtime_origin as tool
    finally:
        sys.path.pop(0)
    sha = "a" * 40
    main = tmp_path / "main"
    (main / ".git" / "refs" / "heads").mkdir(parents=True)
    (main / ".git" / "HEAD").write_text("ref: refs/heads/topic\n", encoding="utf-8")
    (main / ".git" / "packed-refs").write_text(f"{sha} refs/heads/topic\n", encoding="utf-8")
    assert tool.git_head(main) == sha
    tree = tmp_path / "wt"
    gitdir = main / ".git" / "worktrees" / "wt"
    gitdir.mkdir(parents=True)
    (tree).mkdir()
    (tree / ".git").write_text(f"gitdir: {gitdir}\n", encoding="utf-8")
    (gitdir / "HEAD").write_text("b" * 40 + "\n", encoding="utf-8")
    assert tool.git_head(tree) == "b" * 40
    assert tool.git_head(tmp_path / "none") is None
