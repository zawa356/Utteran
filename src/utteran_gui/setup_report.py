"""#101: build the private failure report of one setup attempt (read only).

Sources, both private and local: the B8 step journal (authoritative IDs, exit codes, times;
written in the same transactions as the step state) and the bounded diagnostics file of
``setup_trace.SetupLog`` (stage, original B4 outcome, exception type, redacted text). The
journal alone is enough for the basic answer (which step, which exit code); the file adds
the cause. Nothing here writes, probes, starts a child or touches the heavy slot.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from utteran_contracts.setup import SetupOperation
from utteran_contracts.setup_report import SetupFailureReport
from utteran_control.errors import ControlError, ErrorCode
from utteran_control.setup_repository import SetupControlStore
from utteran_gui.setup_trace import SetupLog, clean_execution

_SATISFIED = {"verified": "succeeded", "validated_reuse": "skipped", "not_required": "skipped"}
_PENDING = {"credential_required", "agreement_required"}
_CAUSE_BY_CODE = {
    "launch_failed": "launch_failed",
    "process_failed": "child_exit_nonzero",
    "verification_failed": "verification_failed",
    "community_assets_mismatch": "verification_failed",
    "network_error": "child_exit_nonzero",
    "preflight_invalid": "child_exit_nonzero",
    "smoke_failed": "smoke_outcome",
    "executor_failed": "executor_failed",
    "unsupported_step": "unsupported_step",
}
_FAILURE_CAUSES = frozenset(
    {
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
    }
)


def _time(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _ms(start: datetime | None, end: datetime | None) -> int | None:
    if start is None or end is None or end < start:
        return None
    return int((end - start).total_seconds() * 1000)


def build_report(
    store: SetupControlStore,
    log: SetupLog | None,
    operation_id: str,
    attempt_id: str | None,
    *,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> dict[str, Any]:
    """The report; the stored diagnostics are untrusted and only *add* to the journal.

    If anything read from the log does not fit (it is validated on read, so this is a
    second line of defence), the answer is rebuilt from the B8 journal alone and marked
    ``log.state = "partial"``. ``ControlError`` (unknown operation/attempt) propagates.
    """
    try:
        return _build(store, log, operation_id, attempt_id, clock, use_log=True)
    except ControlError:
        raise
    except Exception:
        return _build(store, log, operation_id, attempt_id, clock, use_log=False)


def _build(
    store: SetupControlStore,
    log: SetupLog | None,
    operation_id: str,
    attempt_id: str | None,
    clock: Callable[[], datetime],
    *,
    use_log: bool,
) -> dict[str, Any]:
    view: SetupOperation = store.get_setup(operation_id)
    attempts = list(view.attempts)
    if attempt_id is None:
        selected = attempts[-1] if attempts else None
    else:
        selected = next((a for a in attempts if a.id == attempt_id), None)
        if selected is None:
            raise ControlError(ErrorCode.RESOURCE_NOT_FOUND)
    latest = bool(attempts) and selected is attempts[-1]
    target = None if selected is None else selected.id
    journal = [row for row in store.attempt_journal(operation_id) if row[0] == target]
    read = log.read(operation_id) if log is not None else None
    matched = [r for r in read.records if target and r.get("attempt_id") == target] if read else []
    records = matched if use_log else []

    def last(event: str, step: str | None = None) -> dict[str, Any] | None:
        for record in reversed(records):
            if record.get("event") == event and (step is None or record.get("step_id") == step):
                return record
        return None

    targets = _plan_targets(store, operation_id)
    steps: list[dict[str, Any]] = []
    for step in view.steps:
        rows = [row for row in journal if row[1] == step.step_id]
        exits = [row for row in rows if row[2] == "exited"]
        results = [row for row in rows if row[2] == "result"]
        started_record = last("step_started", step.step_id)
        started = _time(started_record.get("ts")) if started_record else None
        if started is None and rows:
            started = _time(rows[0][5])
        ended = _time(results[-1][5]) if results else None
        status: str
        if latest:
            status, reason = step.status, step.reason_code
        else:
            finished = last("step_finished", step.step_id)
            reason = results[-1][4] if results else None
            if finished and isinstance(finished.get("status"), str):
                status = finished["status"]
            elif reason is not None:
                status = _SATISFIED.get(reason, "pending" if reason in _PENDING else "failed")
            else:
                status = "interrupted" if rows else "pending"
        steps.append(
            {
                "step_id": step.step_id,
                "kind": step.kind,
                "target": targets.get(step.step_id),
                "status": status,
                "reason_code": reason,
                "exit_code": exits[-1][3] if exits else None,
                "started_at": started,
                "ended_at": ended,
                "duration_ms": _ms(started, ended),
            }
        )

    finished_record = last("attempt_finished")
    failure = _failure(view, latest, steps, journal, records, finished_record)
    smoke = last("smoke_result")
    started_record = last("attempt_started")
    execution: dict[str, Any] = {}
    if started_record:
        execution.update(
            clean_execution(
                {
                    "recipe_id": started_record.get("recipe_id"),
                    "model_id": started_record.get("model_ref"),
                    "engine": started_record.get("engine"),
                    "diarization": started_record.get("diarization"),
                }
            )
        )
    if smoke and isinstance(smoke.get("execution"), dict):
        snapshot = clean_execution(smoke["execution"])
        snapshot.pop("beam_size", None)  # private attempt log only
        if isinstance(snapshot.get("word_timestamps"), bool):
            snapshot.pop("word_timestamps")  # report type is the requested mode, not an observation
        execution.update(snapshot)
    stages = []
    if smoke and isinstance(smoke.get("stages"), list):
        stages = [
            s
            for s in smoke["stages"]
            if isinstance(s, dict) and set(s) == {"name", "status", "duration_ms"}
        ][:32]
    state = "disabled" if read is None else read.state
    failures = read.write_failures.get(target, 0) if read is not None and target else 0
    file = read.attempt_files.get(target) if read is not None and target else None
    if state in {"missing", "available", "partial"}:
        if not matched:
            state = "unavailable" if failures else "missing"
        else:
            # Sequence is optional in logs written before H2-A. A missing prefix/terminal
            # record still makes those historical records partial after rotation or a crash.
            events = {record["event"] for record in matched}
            has_start = bool(events & {"attempt_started", "attempt_waiting"})
            has_finish = bool(events & {"attempt_finished", "attempt_waiting"})
            skipped = any(r.get("sequence", i) != i for i, r in enumerate(matched, start=1))
            terminal = selected is not None and selected.ended_at is not None
            if failures or not use_log or skipped or not has_start or (terminal and not has_finish):
                state = "partial"
    log_view: dict[str, Any] = {
        "state": state,
        "file": file,
        "debug": bool(log is not None and log.debug),
        "write_failures": failures,
        "invalid_records": 0 if read is None else read.invalid,
    }
    attempt_start = selected.started_at if selected else None
    attempt_end = selected.ended_at if selected else None
    body = {
        "schema_version": 1,
        "operation_id": view.id,
        "revision": view.revision,
        "profile_kind": view.profile_kind,
        "status": view.status,
        "attempt_id": target,
        "attempt_number": None if selected is None else selected.number,
        "attempts": [{"id": a.id, "number": a.number} for a in attempts][-200:],
        "started_at": attempt_start,
        "ended_at": attempt_end,
        "duration_ms": _ms(attempt_start, attempt_end),
        "failure": failure,
        "steps": steps[:64],
        "execution": execution or None,
        "stages": stages,
        "log": log_view,
        "generated_at": clock(),
    }
    # A record that slipped through validation raises here and the caller retries with
    # the journal only; that answer has no log-derived field left to fail.
    return SetupFailureReport.model_validate(body).to_wire()


def _plan_targets(store: SetupControlStore, operation_id: str) -> dict[str, str | None]:
    try:
        content, _ = store.setup_plan_for(operation_id)
    except ControlError:
        return {}
    return {step.id: step.target for step in content.steps}


def _failure(
    view: SetupOperation,
    latest: bool,
    steps: list[dict[str, Any]],
    journal: list[tuple[Any, ...]],
    records: list[dict[str, Any]],
    finished: dict[str, Any] | None,
) -> dict[str, Any] | None:
    error_code = view.error.code if latest and view.error else None
    step_id = view.error.step_id if latest and view.error else None
    if finished is not None:
        if finished.get("persisted_status") == "succeeded" or (
            "reconciliation" not in finished
            and finished.get("outcome") == "succeeded"
            and (not latest or view.status == "succeeded")
        ):
            return None
        error_code = error_code or finished.get("error_code")
        step_id = step_id or finished.get("error_step")
    failed_steps = [s for s in steps if s["status"] in {"failed", "interrupted"}]
    if step_id is None and failed_steps:
        step_id = failed_steps[-1]["step_id"]
    recovery = latest and view.recovery_required is not None
    status = str(view.status)
    if (
        error_code is None
        and step_id is None
        and not recovery
        and not (latest and status in {"cancelled", "waiting_user", "interrupted"})
    ):
        return None
    if step_id is None and journal:
        step_id = journal[-1][1]  # unconfirmed / cancelled: the step that had a child
    step = next((s for s in steps if s["step_id"] == step_id), None)

    def last(event: str) -> dict[str, Any] | None:
        for record in reversed(records):
            if record.get("event") == event and (
                step_id is None or record.get("step_id") == step_id
            ):
                return record
        return None

    cause = finished.get("cause") if finished else None
    if not isinstance(cause, str) or cause not in _FAILURE_CAUSES:
        cause = None
    if cause is None:
        if recovery:
            cause = "child_unconfirmed"
        elif latest and status == "cancelled":
            cause = "cancelled"
        elif latest and status == "waiting_user":
            cause = "waiting"
        else:
            cause = _CAUSE_BY_CODE.get(error_code or "", "unknown")
    rows = [row for row in journal if row[1] == step_id]
    events = [row[2] for row in rows]
    exits = [row for row in rows if row[2] == "exited"]
    if exits:
        exit_observed = "exited"
    elif "launch_failed" in events:
        exit_observed = "not_launched"
    elif "launched" in events:
        exit_observed = "not_observed"
    else:
        exit_observed = "not_applicable"
    smoke = last("smoke_result")
    child_failed = last("child_failed") or last("child_unconfirmed")
    summary = last("output_summary")
    source = smoke or child_failed or (finished if finished and finished.get("detail") else None)
    detail = source.get("detail") if source else None
    types = []
    if smoke and isinstance(smoke.get("exception_types"), list):
        types = smoke["exception_types"]
    elif source and isinstance(source.get("exception_type"), str):
        types = [source["exception_type"]]
    return {
        "step_id": step_id,
        "step_kind": None if step is None else step["kind"],
        "cause": cause,
        "error_code": error_code,
        "reason_code": None if step is None else step["reason_code"],
        "child_outcome": smoke.get("child_outcome") if smoke else None,
        "evidence": smoke.get("evidence") if smoke else None,
        "stage": smoke.get("stage") if smoke else None,
        "exit_code": exits[-1][3] if exits else None,
        "exit_observed": exit_observed,
        "exception_types": [t for t in types if isinstance(t, str)][:4],
        "detail": detail if isinstance(detail, str) and detail else None,
        "issues": [i for i in (smoke.get("issues") or []) if isinstance(i, str)][:16]
        if smoke
        else [],
        "output_summary": [line for line in (summary.get("lines") or []) if isinstance(line, str)][
            -12:
        ]
        if summary
        else [],
    }
