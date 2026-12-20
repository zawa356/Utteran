"""B8 durable setup execution through a fixed allowlist of step commands.

Evidence order for every child process (each committed before the next starts):
``step_started`` (step running) -> ``child_intent`` (launch = intended) -> spawn ->
``step_launched`` (PID + OS start identity) -> exit observed -> ``step_exited`` ->
per-step verification -> ``step_finished`` (succeeded / skipped only with evidence).
A step is never ``succeeded`` from an exit code or a file's existence alone; a child whose
exit cannot be observed keeps the heavy slot (``recovery_required``).

The executor runs inside the single B7 dispatcher thread (one heavy slot for jobs and
setups). Commands are fixed argv lists with ``shell=False``; plan values only fill
validated slots (profile kind, catalog model ref). Child output is drained and dropped
except the bounded JSON status line of the credential preflight / B4 smoke.

#101 private diagnostics (``setup_trace.SetupLog``): attempt/step/child start, end, duration
and exit code; on failure the step, cause, original B4 outcome, exception type and redacted
message; for venv / model / native steps only, a bounded tail of both pipes is kept in memory
and, after a non-zero exit, its redacted error-marker lines are recorded (the whole redacted
tail only with ``UTTERAN_SETUP_DEBUG=1``). Credential preflight, the legacy transcribe smoke
and the B4 smoke never keep output. A diagnostics failure never changes the setup.
"""

from __future__ import annotations

import contextlib
import functools
import json
import logging
import os
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

from utteran_contracts.control import OwnerIdentity, ProcessIdentity
from utteran_contracts.diagnostics import WORKER_CHILD_EXIT_UNCONFIRMED
from utteran_contracts.redaction import redact_text
from utteran_contracts.setup import (
    COMMUNITY_ASSETS_MISMATCH_EXIT,
    SETUP_MODELS,
    EvidenceKind,
    PlanContent,
    SetupErrorCode,
    SetupOperation,
    SetupStep,
    StepReason,
)
from utteran_control.errors import ControlError, ErrorCode
from utteran_control.setup_repository import SetupControlStore
from utteran_gui.logging_runtime import log_stage
from utteran_gui.process_verifier import start_identity
from utteran_gui.setup_planner import SetupObserver, validate_dag
from utteran_gui.setup_trace import (
    OutputTail,
    SetupLog,
    Stopwatch,
    outcome_code,
    read_child_trace,
    summarize_output,
)

LOGGER = logging.getLogger(__name__)


def _best_effort(method: Callable[..., None]) -> Callable[..., None]:
    """#101 P2-1: a diagnostics helper never changes the setup (result, cleanup, journal,
    fence, cancel, reap): any exception is swallowed and counted in the log's failures."""

    @functools.wraps(method)
    def wrapper(self: Any, *args: Any, **kwargs: Any) -> None:
        try:
            method(self, *args, **kwargs)
        except Exception:
            with contextlib.suppress(Exception):
                if self.diagnostics is not None:
                    self.diagnostics.write_failures += 1

    return wrapper


MAX_STATUS_LINE = 64 * 1024


# B4 smoke child outcomes (utteran.capabilities.smoke.SmokeOutcome) grouped into the
# public step reasons. Anything unknown is ``smoke_failed``; the raw code is not stored.
SMOKE_REASONS: dict[str, StepReason] = {
    "model_missing": "smoke_model_incomplete",
    "model_load_failed": "smoke_model_incomplete",
    "backend_unavailable": "smoke_backend_unavailable",
    "out_of_memory": "smoke_out_of_memory",
    "route_unverified": "smoke_route_unverified",
    "route_mismatch": "smoke_route_unverified",
    "runtime_mismatch": "smoke_route_unverified",
    "compute_mismatch": "smoke_route_unverified",
    "settings_unsupported": "smoke_unsupported",
    "recipe_unavailable": "smoke_unsupported",
    "profile_incompatible": "smoke_unsupported",
    "dev_root_invalid": "smoke_unsupported",
    "gpu_selection_invalid": "smoke_gpu_selection",
}


def smoke_outcome(status_line: str | None) -> str | None:
    """The child's single fixed outcome line, or ``None`` (never interpreted further)."""
    return _smoke_status(status_line)[0]


def _smoke_status(status_line: str | None) -> tuple[str | None, str | None]:
    try:
        payload = json.loads(status_line or "")
    except ValueError:
        return None, None
    if (
        not isinstance(payload, dict)
        or set(payload) != {"schema_version", "outcome", "evidence"}
        or type(payload["schema_version"]) is not int
        or payload["schema_version"] != 1
        or not isinstance(payload["outcome"], str)
    ):
        return None, None
    evidence = payload["evidence"]
    return payload["outcome"], (
        evidence
        if isinstance(evidence, str) and evidence in {"none", "recorded", "invalidated"}
        else None
    )


class ChildUnconfirmed(Exception):
    """A spawned child's exit could not be observed; the slot must stay occupied."""

    def __init__(
        self, *, descendants_unverified: bool = False, result: ChildResult | None = None
    ) -> None:
        super().__init__()
        self.descendants_unverified = descendants_unverified
        self.result = result


class StepUnsupported(Exception):
    pass


@dataclass(frozen=True)
class ChildResult:
    exit_code: int
    status_line: str | None  # last JSON object line (bounded), only when requested
    # #101: bounded in-memory tails, only when the caller asked for them (``keep_tail``).
    stdout_tail: OutputTail | None = None
    stderr_tail: OutputTail | None = None


class ChildRunner(Protocol):
    def run(
        self,
        argv: list[str],
        *,
        cwd: Path,
        env: dict[str, str],
        on_spawn: Callable[[Any], None],
        capture_status: bool,
        stdin: bytes | None = None,
    ) -> ChildResult: ...


class ChildOutputError(Exception):
    """A pipe reader failed after the child exit was observed (exit is confirmed)."""

    def __init__(self, exit_code: int) -> None:
        super().__init__()
        self.exit_code = exit_code


READ_CHUNK = 64 * 1024
# After the direct child exits, its pipes must reach EOF within this grace period; a
# descendant still holding them means the process tree is not confirmed finished.
PIPE_EOF_GRACE = 10.0


class _Drain:
    """Reads one pipe to EOF in fixed-size chunks and drops the bytes.

    Memory is bounded by ``READ_CHUNK`` plus, when ``capture`` is set, one candidate status
    line of at most ``MAX_STATUS_LINE`` bytes (a longer line is discarded, never truncated).
    """

    def __init__(self, stream: Any, *, capture: bool, tail: OutputTail | None = None) -> None:
        self.stream = stream
        self.capture = capture
        self.tail = tail
        self.error: BaseException | None = None
        self.json_lines: list[str] = []
        self.ambiguous = False
        self._line = bytearray()
        self._overflow = False
        self._overflow_json = False
        self.thread = threading.Thread(target=self._run, daemon=True, name="utteran-setup-pipe")

    def _end_line(self) -> None:
        if self.capture and not self._overflow and self._line.strip():
            try:
                text = self._line.decode("utf-8").strip()
            except UnicodeDecodeError:
                text = ""
            if text.startswith("{"):
                if len(self.json_lines) >= 1:
                    self.ambiguous = True
                else:
                    self.json_lines.append(text)
        elif self.capture and self._overflow and self._overflow_json:
            # An over-long line that *looks like* a JSON status is refused, never truncated.
            # Other long lines (progress noise, e.g. 64 KiB + "\r" on Windows) are ignored.
            self.ambiguous = True
        self._line.clear()
        self._overflow = False
        self._overflow_json = False

    def _feed(self, chunk: bytes) -> None:
        if not self.capture:
            return
        start = 0
        while True:
            index = chunk.find(b"\n", start)
            piece = chunk[start:] if index < 0 else chunk[start:index]
            if not self._overflow:
                if len(self._line) + len(piece) > MAX_STATUS_LINE:
                    head = (bytes(self._line[:256]) + piece[:256]).lstrip()
                    self._overflow_json = head.startswith(b"{")
                    self._overflow = True
                    self._line.clear()
                else:
                    self._line.extend(piece)
            if index < 0:
                return
            self._end_line()
            start = index + 1

    def _run(self) -> None:
        reader = getattr(self.stream, "read1", None) or self.stream.read
        try:
            while True:
                chunk = reader(READ_CHUNK)
                if not chunk:
                    break
                if self.tail is not None:
                    self.tail.feed(chunk)
                self._feed(chunk)
            self._end_line()
        except BaseException as exc:  # reported to the runner; never re-raised here
            self.error = exc

    def status(self) -> str | None:
        if self.ambiguous or len(self.json_lines) != 1:
            return None
        try:
            parsed = json.loads(self.json_lines[0])
        except ValueError:
            return None  # malformed: never interpreted
        return self.json_lines[0] if isinstance(parsed, dict) else None


def _close(stream: Any) -> None:
    with contextlib.suppress(Exception):
        if stream is not None:
            stream.close()


class ProcessChildRunner:
    """Production runner: ``Popen(shell=False)`` via the GUI process supervisor.

    stdout and stderr are drained *concurrently* by two reader threads (no ``selectors``,
    so Windows pipes work), in bounded chunks that are discarded. Only stdout is a trusted
    status channel. The runner never declares a child finished without observing its
    exit and the EOF of both pipes; otherwise it raises ``ChildUnconfirmed``.
    """

    def __init__(
        self,
        popen_factory: Callable[..., Any] | None = None,
        *,
        eof_grace: float = PIPE_EOF_GRACE,
    ) -> None:
        self.popen_factory: Callable[..., Any] = popen_factory or subprocess.Popen
        self.eof_grace = eof_grace

    def run(
        self,
        argv: list[str],
        *,
        cwd: Path,
        env: dict[str, str],
        on_spawn: Callable[[Any], None],
        capture_status: bool,
        stdin: bytes | None = None,
        keep_tail: bool = False,
    ) -> ChildResult:
        from utteran_gui.processes import ChildLaunchUnconfirmed, build_popen_kwargs

        kwargs = build_popen_kwargs(cwd=cwd, env=env)
        # Binary pipes: bounded chunk reads (no line assembly in a text wrapper).
        for name in ("text", "encoding", "errors", "bufsize"):
            kwargs.pop(name, None)
        kwargs["shell"] = False
        if stdin is not None:
            kwargs["stdin"] = subprocess.PIPE
        try:
            process = self.popen_factory(argv, **kwargs)
        except ChildLaunchUnconfirmed as exc:
            with contextlib.suppress(Exception):
                on_spawn(exc.process)
            # H2-C: the launch itself is unconfirmed, so nothing proves descendants gone.
            raise ChildUnconfirmed(descendants_unverified=True) from None
        try:
            on_spawn(process)
        except BaseException as exc:
            _stop(process)
            with contextlib.suppress(Exception):
                process.wait(timeout=5)
            alive = process.poll() is None
            _close(process.stdin)
            _close(process.stdout)
            _close(process.stderr)
            if alive:
                raise ChildUnconfirmed(descendants_unverified=True) from exc
            # H2-C: the direct child is gone, but only an empty POSIX process group
            # proves its descendants are (Windows has no per-child proof).
            from utteran_gui.processes import process_group_gone

            if not process_group_gone(process):
                raise ChildUnconfirmed(descendants_unverified=True) from exc
            raise
        tails = (OutputTail(), OutputTail()) if keep_tail else (None, None)
        drains = [
            _Drain(stream, capture=capture_status and stream is process.stdout, tail=tail)
            for stream, tail in zip((process.stdout, process.stderr), tails, strict=True)
            if stream is not None
        ]
        for drain in drains:
            drain.thread.start()
        if stdin is not None:
            # Private request body (bounded by the caller); written by a helper thread so a
            # child that stops reading cannot block the runner, then closed (EOF).
            threading.Thread(target=_feed_stdin, args=(process.stdin, stdin), daemon=True).start()
        try:
            while True:
                try:
                    code = process.wait(timeout=0.5)
                    break
                except subprocess.TimeoutExpired:
                    if any(not d.thread.is_alive() and d.error is not None for d in drains):
                        # A pipe can no longer be drained while the child still runs:
                        # H2-C: no exit evidence for the child or any descendant.
                        raise ChildUnconfirmed(descendants_unverified=True) from None
        except ChildUnconfirmed:
            raise
        except BaseException:
            if process.poll() is None:
                raise ChildUnconfirmed(descendants_unverified=True) from None
            # P2-1: the direct child exited, but nothing proved its descendants did.
            from utteran_gui.processes import process_group_gone

            if not process_group_gone(process):
                raise ChildUnconfirmed(descendants_unverified=True) from None
            raise
        deadline = time.monotonic() + self.eof_grace
        for drain in drains:
            drain.thread.join(max(0.0, deadline - time.monotonic()))
        if any(drain.thread.is_alive() for drain in drains):
            raise ChildUnconfirmed(descendants_unverified=True)  # pipes still held
        for stream in (process.stdout, process.stderr):
            _close(stream)
        if any(drain.error is not None for drain in drains):
            # P2-1: a failed reader is not an observed EOF, so it says nothing about
            # descendants. Only an empty POSIX process group proves them gone.
            from utteran_gui.processes import process_group_gone

            if not process_group_gone(process):
                raise ChildUnconfirmed(
                    descendants_unverified=True, result=ChildResult(int(code), None)
                )
            raise ChildOutputError(int(code))
        status = next((d.status() for d in drains if d.capture), None)
        return ChildResult(int(code), status, tails[0], tails[1])


def _feed_stdin(stream: Any, body: bytes) -> None:
    with contextlib.suppress(Exception):
        stream.write(body)
    _close(stream)


def _stop(process: Any) -> None:
    from utteran_gui.processes import kill_process_tree

    if process.poll() is None:
        kill_process_tree(process)


class StepAdapter(Protocol):
    """Fixed command builders + verifications for the allowlisted step kinds."""

    repo_root: Path

    def environment(self, profile: str) -> dict[str, str]: ...

    def profile_command(self, profile: str, arguments: list[str]) -> list[str]: ...

    def venv_command(self, profile: str) -> list[str]: ...

    def profile_verified(self, profile: str) -> bool: ...

    def capability_smoke_command(self, profile: str) -> list[str]: ...

    def capability_environment(self, profile: str) -> dict[str, str]: ...


class ProductionStepAdapter:
    """Uses the existing ``setup.ps1`` and profile CLI (``models``/``config``/``transcribe``)."""

    def __init__(self, cli: Any) -> None:
        self.cli = cli
        self.repo_root = Path(cli.repo_root)

    def environment(self, profile: str) -> dict[str, str]:
        env: dict[str, str] = self.cli.environment(profile)
        return {
            key: value
            for key, value in env.items()
            # Windows PowerShell must build its own module search path. A GUI
            # launched from pwsh can inherit incompatible PowerShell 7 modules.
            if key.upper() not in {"UTTERAN_MODEL_DIR", "UTTERAN_NATIVE_DIR", "PSMODULEPATH"}
        }

    def profile_command(self, profile: str, arguments: list[str]) -> list[str]:
        command: list[str] = self.cli.command(profile, arguments)
        return command

    def venv_command(self, profile: str) -> list[str]:
        # Windows PowerShell 5.1 compatible, no shell, fixed flags only.
        return [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(self.repo_root / "setup.ps1"),
            "-Profile",
            profile,
            "-Yes",
        ]

    def profile_verified(self, profile: str) -> bool:
        info = self.cli.profile_info(profile)
        return bool(info.exists) and info.compatible is True

    def capability_smoke_command(self, profile: str) -> list[str]:
        """The explicit B4 smoke child (same module as the development entry point)."""
        info = self.cli.profile_info(profile)
        python = Path(info.path) / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        if not info.exists or not python.is_file():
            raise StepUnsupported("profile_missing")
        return [str(python.absolute()), "-I", "-B", "-m", "utteran.capabilities.smoke", "run"]

    def capability_environment(self, profile: str) -> dict[str, str]:
        # The same allowlisted environment as every later B4 refresh/resolve, so the
        # runtime/hardware fingerprints the smoke binds to are computed identically.
        from utteran_gui.capability_transport import bridge_environment

        return bridge_environment(profile)


@dataclass
class _Run:
    operation_id: str
    fence: int
    lost: threading.Event
    cancel: threading.Event
    attempt_id: str | None = None
    # #101: why the attempt ended, beyond the public error code (private diagnostics only).
    cause: str | None = None
    step_kind: str | None = None
    # The last child result per step (bounded tails); recorded only if that step then fails,
    # so an expected non-zero exit (``models verify`` of a missing model) is not an error.
    outputs: dict[str, ChildResult] = field(default_factory=dict)


class _Wait(Exception):
    def __init__(
        self,
        reason: Literal["credential_required", "agreement_required", "inventory_changed"],
    ) -> None:
        self.reason = reason


class _Fail(Exception):
    def __init__(self, code: SetupErrorCode, step: str | None) -> None:
        self.code, self.step = code, step


class _Stop(Exception):
    """Cooperative cancel observed at a child boundary, or ownership lost."""


class SetupExecutor:
    """Runs one setup attempt to a fenced end. Called by the B7 dispatcher thread only."""

    def __init__(
        self,
        store: SetupControlStore,
        *,
        adapter: StepAdapter,
        observer: SetupObserver,
        runner: ChildRunner,
        lease_seconds: int = 60,
        identity_of: Callable[[int], str | None] = start_identity,
        work_dir: Path | None = None,
        diagnostics: SetupLog | None = None,
        long_running_seconds: float = 600.0,
    ) -> None:
        self.store = store
        self.adapter = adapter
        self.observer = observer
        self.runner = runner
        self.lease_seconds = lease_seconds
        self.identity_of = identity_of
        self.work_dir = work_dir
        self.diagnostics = diagnostics
        self.long_running_seconds = long_running_seconds
        self._lock = threading.Lock()
        self._active: _Run | None = None
        self._stopping = False

    @property
    def active_operation(self) -> str | None:
        with self._lock:
            return None if self._active is None else self._active.operation_id

    def request_cancel(self) -> None:
        """Shutdown: record cancelling (cooperative, honoured at the next child boundary)."""
        with self._lock:
            self._stopping = True
            active = self._active
        if active is None:
            return
        try:
            view = self.store.get(active.operation_id)
            if view.status == "running":
                self.store.transition(
                    active.operation_id,
                    {
                        "schema_version": 1,
                        "expected_revision": view.revision,
                        "to_status": "cancelling",
                        "reason_code": "cancel_accepted",
                    },
                )
        except ControlError:
            pass
        active.cancel.set()

    def notify_cancel(self, operation_id: str) -> None:
        with self._lock:
            if self._active is not None and self._active.operation_id == operation_id:
                self._active.cancel.set()

    # ------------------------------------------------------------------ dispatch

    def dispatch(
        self,
        operation_id: str,
        revision: int,
        owner: OwnerIdentity,
        *,
        stop_requested: threading.Event | None = None,
    ) -> bool:
        try:
            content, last = self.store.setup_plan_for(operation_id)
        except ControlError as exc:
            log_stage(
                "setup_preflight_diagnostic",
                level=logging.WARNING,
                operation_id=operation_id,
                phase="plan_lookup",
                control_code=exc.code.value,
            )
            return False
        try:
            observation = self.observer.observe()
        except Exception:
            log_stage(
                "setup_preflight_diagnostic",
                level=logging.WARNING,
                operation_id=operation_id,
                phase="observe",
            )
            raise
        known = {content.inventory_fingerprint, *((last,) if last else ())}
        with self._lock:
            if self._stopping or (stop_requested is not None and stop_requested.is_set()):
                return False
            try:
                grant = self.store.begin_attempt(
                    operation_id, revision, owner, lease_seconds=self.lease_seconds
                )
            except ControlError as exc:
                if exc.code in {
                    ErrorCode.REVISION_CONFLICT,
                    ErrorCode.NOT_DISPATCHABLE,
                    ErrorCode.SLOT_OCCUPIED,
                    ErrorCode.QUEUE_PAUSED,
                    ErrorCode.INVALID_TRANSITION,
                }:
                    return True
                log_stage(
                    "setup_preflight_diagnostic",
                    level=logging.WARNING,
                    operation_id=operation_id,
                    phase="claim",
                    control_code=exc.code.value,
                )
                raise
            run = _Run(
                operation_id,
                grant.fencing_token,
                threading.Event(),
                threading.Event(),
                attempt_id=grant.attempt_id,
            )
            self._active = run
        try:
            if observation.fingerprint not in known:
                # Environment changed since approval: never execute an outdated plan.
                state, persisted = self._commit(
                    lambda: self.store.setup_wait(operation_id, run.fence, "inventory_changed")
                )
                self._log(
                    run,
                    "warning",
                    "attempt_waiting",
                    outcome="inventory_changed",
                    reconciliation=state,
                    persisted_status=None if persisted is None else persisted.status,
                )
                return True
            self._attempt(run, content)
        finally:
            with self._lock:
                self._active = None
        return True

    def _heartbeat(self, run: _Run, done: threading.Event) -> None:
        interval = max(self.lease_seconds / 3, 0.05)
        while not done.wait(interval):
            try:
                self.store.renew_lease(
                    run.operation_id, run.fence, lease_seconds=self.lease_seconds
                )
                if self.store.get(run.operation_id).status == "cancelling":
                    run.cancel.set()
            except ControlError as exc:
                if exc.code is ErrorCode.FENCING_TOKEN_STALE:
                    run.lost.set()
                    run.cancel.set()
                    return

    def _attempt(self, run: _Run, content: PlanContent) -> None:
        done = threading.Event()
        beat = threading.Thread(target=self._heartbeat, args=(run, done), daemon=True)
        beat.start()
        try:
            self._run_steps(run, content)
        finally:
            done.set()
            beat.join(timeout=5)

    def _run_steps(self, run: _Run, content: PlanContent) -> None:
        outcome: tuple[str, Any] = ("succeeded", None)
        clock = Stopwatch()
        self._log_attempt_started(run, content)
        executor_error: BaseException | None = None
        try:
            self.store.reset_steps(run.operation_id, run.fence)
            for step in validate_dag(content.steps):
                self._boundary(run)
                self._step(run, content, step)
            self._boundary(run)
        except _Wait as wait:
            outcome = ("wait", wait.reason)
        except _Fail as fail:
            outcome = ("failed", fail)
        except _Stop:
            outcome = ("cancelled", None)
        except ChildUnconfirmed as exc:
            outcome = ("unconfirmed", exc.descendants_unverified)
        except ControlError as exc:
            if exc.code is ErrorCode.FENCING_TOKEN_STALE:
                outcome = ("lost", None)
            else:
                LOGGER.warning("v1 setup step bookkeeping failed: %s", exc.code.value)
                executor_error = exc
                outcome = ("failed", _Fail("executor_failed", None))
        except Exception as exc:
            LOGGER.warning("v1 setup executor failed: %s", type(exc).__name__)
            executor_error = exc
            outcome = ("failed", _Fail("executor_failed", None))
        state, persisted, observation_error = self._reconcile(run, outcome)
        self._log_attempt_finished(
            run,
            outcome,
            clock,
            executor_error,
            reconciliation=state,
            persisted=persisted,
            observation_error=observation_error,
        )

    def _reconcile(
        self, run: _Run, outcome: tuple[str, Any]
    ) -> tuple[str, SetupOperation | None, Exception | None]:
        if run.lost.is_set() or outcome[0] == "lost":
            return "fence_lost", None, None  # another owner holds the fence: write nothing
        operation_id, fence = run.operation_id, run.fence
        if outcome[0] == "unconfirmed":
            state, persisted = self._commit(
                lambda: self.store.flag_setup_unconfirmed(
                    operation_id, fence, descendants_unverified=outcome[1]
                )
            )
            return state, persisted, None
        last = None
        observation_error: Exception | None = None
        try:
            last = self.observer.observe().fingerprint
        except Exception as exc:
            observation_error = exc
            with contextlib.suppress(Exception):
                LOGGER.warning(
                    "v1 setup final observation failed: operation=%s attempt=%s",
                    operation_id,
                    run.attempt_id,
                )
        kind, value = outcome
        if kind == "succeeded" and observation_error is not None:
            kind, value = "failed", _Fail("executor_failed", None)
        if kind == "wait":
            state, persisted = self._commit(
                lambda: self.store.setup_wait(operation_id, fence, value, last_fingerprint=last)
            )
        elif kind == "failed":
            state, persisted = self._commit(
                lambda: self.store.finish_setup(
                    operation_id,
                    fence,
                    "failed",
                    error=value.code,
                    error_step=value.step,
                    last_fingerprint=last,
                )
            )
        else:
            terminal: Literal["cancelled", "succeeded"] = (
                "cancelled" if kind == "cancelled" else "succeeded"
            )
            state, persisted = self._commit(
                lambda: self.store.finish_setup(
                    operation_id,
                    fence,
                    terminal,
                    last_fingerprint=last,
                )
            )
        return state, persisted, observation_error

    def _boundary(self, run: _Run) -> None:
        if run.lost.is_set():
            raise _Stop
        if run.cancel.is_set() or self.store.get(run.operation_id).status == "cancelling":
            raise _Stop

    # ------------------------------------------------------------------ children

    def _child(
        self,
        run: _Run,
        step: SetupStep,
        argv: list[str],
        *,
        profile: str,
        capture_status: bool = False,
        env: dict[str, str] | None = None,
        stdin: bytes | None = None,
        keep_tail: bool = False,
    ) -> ChildResult:
        self._boundary(run)
        self.store.child_intent(run.operation_id, run.fence, step.id)
        spawned: list[Any] = []
        clock = Stopwatch()
        self._log(run, "info", "child_started", step_id=step.id, step_kind=step.kind)
        watching = threading.Event()
        if self.diagnostics is not None and self.long_running_seconds > 0:
            threading.Thread(
                target=self._watch_child,
                args=(run, step, clock, watching),
                daemon=True,
                name="utteran-setup-watch",
            ).start()

        def on_spawn(process: Any) -> None:
            spawned.append(process)
            child = ProcessIdentity(pid=process.pid, start_identity=self.identity_of(process.pid))
            self.store.step_launched(run.operation_id, run.fence, step.id, child)

        try:
            extra: dict[str, Any] = {} if stdin is None else {"stdin": stdin}
            if keep_tail:
                extra["keep_tail"] = True
            result = self.runner.run(
                argv,
                cwd=self.adapter.repo_root,
                env=self.adapter.environment(profile) if env is None else env,
                on_spawn=on_spawn,
                capture_status=capture_status,
                **extra,
            )
        except ChildUnconfirmed:
            run.cause = "child_unconfirmed"
            self._log(
                run,
                "error",
                "child_unconfirmed",
                step_id=step.id,
                step_kind=step.kind,
                elapsed_ms=clock.ms(),
                cause="child_unconfirmed",
            )
            raise
        except Exception as exc:
            exit_confirmed = not spawned
            observed_exit = exc.exit_code if isinstance(exc, ChildOutputError) else None
            if spawned and observed_exit is None:
                with contextlib.suppress(Exception):
                    observed_exit = spawned[0].poll()
            exit_confirmed |= observed_exit is not None
            if not exit_confirmed:
                run.cause = "child_unconfirmed"
                self._log(
                    run,
                    "error",
                    "child_unconfirmed",
                    step_id=step.id,
                    step_kind=step.kind,
                    elapsed_ms=clock.ms(),
                    cause="child_unconfirmed",
                    exception_type=type(exc).__name__,
                )
                # H2-C: a live or unobserved child proves nothing about its descendants.
                raise ChildUnconfirmed(descendants_unverified=True) from None
            if isinstance(exc, ControlError):
                raise
            cause = (
                "pipe_read_failed"
                if isinstance(exc, ChildOutputError)
                else ("launch_failed" if not spawned else "child_exit_nonzero")
            )
            run.cause = cause
            self._log(
                run,
                "error",
                "child_failed",
                step_id=step.id,
                step_kind=step.kind,
                elapsed_ms=clock.ms(),
                cause=cause,
                exit_code=observed_exit,
                **self._exception_fields(exc),
            )
            if not spawned:
                self.store.step_launched(run.operation_id, run.fence, step.id, None)
                raise _Fail("launch_failed", step.id) from None
            if observed_exit is not None and isinstance(exc, ChildOutputError):
                if (
                    step.kind == "capability_smoke"
                    and observed_exit == WORKER_CHILD_EXIT_UNCONFIRMED
                ):
                    with contextlib.suppress(ControlError):
                        self.store.step_exited(run.operation_id, run.fence, step.id, observed_exit)
                    raise ChildUnconfirmed(
                        descendants_unverified=True, result=ChildResult(observed_exit, None)
                    ) from None
                self.store.step_exited(run.operation_id, run.fence, step.id, observed_exit)
            raise _Fail("process_failed", step.id) from None
        finally:
            watching.set()
        if not spawned:
            run.cause = "launch_failed"
            self._log(
                run,
                "error",
                "child_failed",
                step_id=step.id,
                step_kind=step.kind,
                cause="launch_failed",
            )
            self.store.step_launched(run.operation_id, run.fence, step.id, None)
            raise _Fail("launch_failed", step.id)
        if step.kind == "capability_smoke" and (
            result.exit_code == WORKER_CHILD_EXIT_UNCONFIRMED
            or smoke_outcome(result.status_line) == "child_exit_unconfirmed"
        ):
            with contextlib.suppress(ControlError):
                self.store.step_exited(run.operation_id, run.fence, step.id, result.exit_code)
            self._log_child_exit(run, step, result, clock)
            raise ChildUnconfirmed(descendants_unverified=True, result=result)
        self.store.step_exited(run.operation_id, run.fence, step.id, result.exit_code)
        self._log_child_exit(run, step, result, clock)
        return result

    def _finish(
        self,
        run: _Run,
        step: SetupStep,
        status: Literal["succeeded", "failed", "skipped", "pending"],
        reason: StepReason,
        evidence: EvidenceKind | None = None,
    ) -> None:
        self.store.step_finished(run.operation_id, run.fence, step.id, status, reason, evidence)
        self._log(
            run,
            "error" if status == "failed" else "info",
            "step_finished",
            step_id=step.id,
            step_kind=step.kind,
            status=status,
            reason_code=reason,
            evidence=evidence,
        )

    def _fail(self, run: _Run, step: SetupStep, reason: StepReason, code: SetupErrorCode) -> None:
        if run.cause is None:
            run.cause = {
                "verification_failed": "verification_failed",
                "unsupported_step": "unsupported_step",
                "launch_failed": "launch_failed",
                "process_failed": "child_exit_nonzero",
                "smoke_failed": "smoke_outcome",
            }.get(code)
        self._log_output(run, step)
        self._finish(run, step, "failed", reason)
        raise _Fail(code, step.id)

    # ------------------------------------------------------------------ steps

    def _step(self, run: _Run, content: PlanContent, step: SetupStep) -> None:
        profile = content.profile_kind
        if step.target is None:
            raise _Fail("unsupported_step", step.id)
        self.store.step_started(run.operation_id, run.fence, step.id)
        run.step_kind = step.kind
        self._log(
            run, "info", "step_started", step_id=step.id, step_kind=step.kind, target=step.target
        )
        if step.kind == "venv_sync":
            self._venv(run, step, profile)
        elif step.kind == "credential_preflight":
            self._preflight(run, step, profile)
        elif step.kind == "model_download":
            self._model(
                run,
                step,
                profile,
                managed_only=content.verification is not None,
                acquisition_approved=bool(content.required_agreements),
            )
        elif step.kind in {"native_build", "ir_build"}:
            self._native_asset(run, step, content)
        elif step.kind == "smoke":
            self._smoke(run, step, content)
        elif step.kind == "capability_smoke":
            self._capability_smoke(run, step, content)
        else:
            self._fail(run, step, "process_failed", "unsupported_step")

    def _venv(self, run: _Run, step: SetupStep, profile: str) -> None:
        if step.target != profile:
            self._fail(run, step, "process_failed", "unsupported_step")
        if self.adapter.profile_verified(profile):
            # Already built and its manifest matches the current lock: do not touch it.
            self._finish(run, step, "skipped", "validated_reuse", "profile_manifest_verified")
            return
        result = self._child(
            run, step, self.adapter.venv_command(profile), profile=profile, keep_tail=True
        )
        if result.exit_code != 0:
            self._fail(run, step, "process_failed", "process_failed")
        if not self.adapter.profile_verified(profile):
            self._fail(run, step, "verification_failed", "verification_failed")
        self._finish(run, step, "succeeded", "verified", "profile_manifest_verified")

    def _preflight(self, run: _Run, step: SetupStep, profile: str) -> None:
        ref = step.target or ""
        if ref not in SETUP_MODELS or not SETUP_MODELS[ref].gated:
            self._fail(run, step, "preflight_invalid", "unsupported_step")
        if not self.observer.observe().credential_present:
            self._finish(run, step, "pending", "credential_required")
            raise _Wait("credential_required")
        argv = self.adapter.profile_command(
            profile, ["config", "token-status", "--json", "--check-model", ref]
        )
        result = self._child(run, step, argv, profile=profile, capture_status=True)
        access = None
        try:
            payload = json.loads(result.status_line or "")
            if isinstance(payload, dict) and isinstance(payload.get("access"), str):
                access = payload["access"]
        except ValueError:
            access = None
        if result.exit_code == 0 and access == "available":
            self._finish(run, step, "succeeded", "verified", "credential_checked")
        elif access in {"token_missing", "token_invalid"}:
            self._finish(run, step, "pending", "credential_required")
            raise _Wait("credential_required")
        elif access == "agreement_required":
            self._finish(run, step, "pending", "agreement_required")
            raise _Wait("agreement_required")
        elif access == "network_error":
            self._fail(run, step, "network_error", "network_error")
        else:
            self._fail(run, step, "preflight_invalid", "preflight_invalid")

    def _native_asset(self, run: _Run, step: SetupStep, content: PlanContent) -> None:
        from utteran_contracts.setup import NATIVE_VERIFICATION_RECIPES

        verification = content.verification
        target = step.target or ""
        if verification is None:
            self._fail(run, step, "process_failed", "unsupported_step")
            return
        if (
            step.kind == "native_build"
            and NATIVE_VERIFICATION_RECIPES.get(target) == verification.recipe_id
        ):
            # #8 H7: a pinned prebuilt asset is installed and verified, never built or
            # replaced by a local build on failure. Without one: the explicit local build.
            # The approved plan decides, so the run does what the review showed.
            prebuilt = any(
                change.resource_kind == "native" and change.reason_code == "native_prebuilt"
                for change in content.changes
            )
            command = "install" if prebuilt else "build"
            args = ["native", command, "--variant", target, "--managed-root"]
        elif (
            step.kind == "ir_build"
            and target == verification.model_ref
            and verification.recipe_id in {"wc-ov", "wc-ov-vk"}
        ):
            args = ["models", "prepare-openvino", target, "--yes", "--reuse"]
        else:
            self._fail(run, step, "process_failed", "unsupported_step")
            return
        profile = content.profile_kind
        result = self._child(
            run, step, self.adapter.profile_command(profile, args), profile=profile, keep_tail=True
        )
        if result.exit_code != 0:
            self._fail(run, step, "process_failed", "process_failed")
        self._finish(run, step, "succeeded", "verified", "native_asset_verified")

    def _verify_model(
        self, run: _Run, step: SetupStep, profile: str, ref: str, *, managed_only: bool
    ) -> bool:
        args = ["models", "verify", ref]
        if managed_only:
            args.append("--managed-only")
        argv = self.adapter.profile_command(profile, args)
        result = self._child(run, step, argv, profile=profile, keep_tail=True)
        if managed_only and SETUP_MODELS[ref].gated:
            self._check_community_assets(run, step, result)
        return result.exit_code == 0

    def _check_community_assets(self, run: _Run, step: SetupStep, result: ChildResult) -> None:
        if result.exit_code == COMMUNITY_ASSETS_MISMATCH_EXIT:
            self._fail(run, step, "community_assets_mismatch", "community_assets_mismatch")

    def _model(
        self,
        run: _Run,
        step: SetupStep,
        profile: str,
        *,
        managed_only: bool,
        acquisition_approved: bool,
    ) -> None:
        ref = step.target or ""
        if ref not in SETUP_MODELS:
            self._fail(run, step, "process_failed", "unsupported_step")
        # Verify first: an existing complete copy (managed or HF cache) is reused untouched.
        if self._verify_model(run, step, profile, ref, managed_only=managed_only):
            self._finish(run, step, "skipped", "validated_reuse", "manager_verified")
            return
        if managed_only and SETUP_MODELS[ref].gated and not acquisition_approved:
            self._fail(run, step, "verification_failed", "verification_failed")
            return
        args = ["models", "download", ref, "--progress-json"]
        if managed_only:
            args.append("--managed-only")
        download = self.adapter.profile_command(profile, args)
        result = self._child(run, step, download, profile=profile, keep_tail=True)
        if managed_only and SETUP_MODELS[ref].gated:
            self._check_community_assets(run, step, result)
        if result.exit_code != 0:
            self._fail(run, step, "process_failed", "process_failed")
        # Manager resume only; a partial copy is never accepted: verify again after download.
        if not self._verify_model(run, step, profile, ref, managed_only=managed_only):
            self._fail(run, step, "verification_failed", "verification_failed")
        self._finish(run, step, "succeeded", "verified", "manager_verified")

    def _smoke(self, run: _Run, step: SetupStep, content: PlanContent) -> None:
        ref = step.target or ""
        model = SETUP_MODELS.get(ref)
        if model is None or model.backend != "faster-whisper":
            self._fail(run, step, "process_failed", "unsupported_step")
            return
        from utteran_gui.setup_wizard import _write_synthetic_wav

        workdir = Path(tempfile.mkdtemp(prefix="utteran-setup-smoke-", dir=self.work_dir))
        try:
            audio, output = workdir / "smoke.wav", workdir / "output"
            _write_synthetic_wav(audio)
            output.mkdir()
            diarization = (
                ["--diarization-backend", "pyannote"]
                if content.diarization_enabled
                else ["--no-diarization"]
            )
            argv = self.adapter.profile_command(
                content.profile_kind,
                [
                    "transcribe",
                    str(audio),
                    "--output-dir",
                    str(output),
                    "--format",
                    "txt",
                    "--asr-backend",
                    model.backend,
                    "--asr-model",
                    model.model_id,
                    *diarization,
                ],
            )
            result = self._child(run, step, argv, profile=content.profile_kind)
            if result.exit_code != 0:
                self._fail(run, step, "process_failed", "process_failed")
            if not any(path.is_file() for path in output.rglob("*.txt")):
                self._fail(run, step, "verification_failed", "verification_failed")
            # Local smoke evidence only; it is *not* promoted to B4 candidate readiness.
            self._finish(run, step, "succeeded", "verified", "smoke_output_present")
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

    def _capability_smoke(self, run: _Run, step: SetupStep, content: PlanContent) -> None:
        """B4 smoke child: records private evidence for exactly the planned settings.

        Runs in this heavy slot with the step journal (intent / PID / exit) like every other
        child; the child writes the evidence itself and reports one fixed outcome code.
        Success here is *recorded evidence*; readiness is decided later by the B4 evaluator
        on read (CUDA identity/VRAM may still be unknown). Nothing is promoted here.
        """
        verification = content.verification
        if verification is None or step.target != verification.model_ref:
            self._fail(run, step, "process_failed", "unsupported_step")
            return
        model = SETUP_MODELS.get(verification.model_ref)
        if model is None or model.backend not in {"faster-whisper", "whisper-cpp"}:
            self._fail(run, step, "process_failed", "unsupported_step")
            return
        try:
            argv = self.adapter.capability_smoke_command(content.profile_kind)
        except Exception as exc:
            # StepUnsupported("profile_missing"), OSError, ValueError or anything else.
            run.cause = "launch_failed"
            self._log(
                run,
                "error",
                "child_failed",
                step_id=step.id,
                step_kind=step.kind,
                cause="launch_failed",
                **self._exception_fields(exc),
            )
            self._fail(run, step, "launch_failed", "launch_failed")
            return
        workdir = Path(tempfile.mkdtemp(prefix="utteran-setup-verify-", dir=self.work_dir))
        reaped = True
        traced = False
        try:
            body = json.dumps(
                {
                    "schema_version": 1,
                    "profile_id": content.profile_kind,
                    "recipe_id": verification.recipe_id,
                    "model_id": model.model_id,
                    "settings": verification.settings.to_wire(),
                    "work_dir": str(workdir),
                    # #126: the chosen GPU (opaque reference + attested label), if any.
                    **(
                        {}
                        if verification.cuda_device is None
                        else {"cuda_device": verification.cuda_device.to_wire()}
                    ),
                }
            ).encode("utf-8")
            result = self._child(
                run,
                step,
                argv,
                profile=content.profile_kind,
                capture_status=True,
                env=self.adapter.capability_environment(content.profile_kind),
                stdin=body,
            )
            outcome, evidence = _smoke_status(result.status_line)
            passed = result.exit_code == 0 and outcome == "passed"
            traced = True
            self._log_smoke(run, step, workdir, result, outcome, evidence, passed=passed)
            if passed:
                self._finish(run, step, "succeeded", "verified", "capability_evidence_recorded")
                return
            run.cause = "smoke_outcome" if outcome is not None else "smoke_protocol_invalid"
            self._finish(run, step, "failed", SMOKE_REASONS.get(outcome or "", "smoke_failed"))
            raise _Fail("smoke_failed", step.id)
        except ChildUnconfirmed as exc:
            reaped = False  # the child may still run: never touch its files (recovery decides)
            if exc.result is not None:
                outcome, evidence = _smoke_status(exc.result.status_line)
                self._log_smoke(run, step, workdir, exc.result, outcome, evidence, passed=False)
            raise
        finally:
            if reaped and not traced:
                # Pipe failure after a reaped child: keep what the child recorded (best
                # effort; nothing here can raise past this point or skip the cleanup).
                with contextlib.suppress(Exception):
                    if read_child_trace(workdir) is not None:
                        self._log_smoke(run, step, workdir, None, None, None, passed=False)
            if reaped:
                shutil.rmtree(workdir, ignore_errors=True)
                self._remove_evidence_temporaries()

    # ------------------------------------------------------------------ diagnostics

    @_best_effort
    def _log(self, run: _Run, level: str, event: str, **fields: Any) -> None:
        if self.diagnostics is None:
            return
        with contextlib.suppress(Exception):
            self.diagnostics.write(
                run.operation_id, level, event, attempt_id=run.attempt_id, **fields
            )

    def _private_values(self) -> list[str]:
        values = [str(self.adapter.repo_root), str(Path.home())]
        if self.work_dir is not None:
            values.append(str(self.work_dir))
        with contextlib.suppress(Exception):
            values.append(tempfile.gettempdir())
        return values

    def _exception_fields(self, exc: BaseException) -> dict[str, Any]:
        """Type, errno/winerror and a redacted message; never raises (``{}`` on failure)."""
        try:
            fields: dict[str, Any] = {"exception_type": type(exc).__name__}
            if isinstance(exc, OSError):
                fields["errno"] = exc.errno if isinstance(exc.errno, int) else None
                winerror = getattr(exc, "winerror", None)
                fields["winerror"] = winerror if isinstance(winerror, int) else None
            if not isinstance(exc, (ControlError, ChildOutputError)):
                fields["detail"] = (
                    redact_text(exc, private_values=self._private_values(), limit=600) or None
                )
            return fields
        except Exception:
            return {}

    @_best_effort
    def _watch_child(
        self, run: _Run, step: SetupStep, clock: Stopwatch, done: threading.Event
    ) -> None:
        # Diagnostic only: a long-running child is reported, never stopped or timed out here.
        while not done.wait(self.long_running_seconds):
            self._log(
                run,
                "warning",
                "child_long_running",
                step_id=step.id,
                step_kind=step.kind,
                elapsed_ms=clock.ms(),
            )

    @_best_effort
    def _log_child_exit(
        self, run: _Run, step: SetupStep, result: ChildResult, clock: Stopwatch
    ) -> None:
        tails = (result.stdout_tail, result.stderr_tail)
        counts = {
            f"{name}_bytes": tail.total
            for name, tail in zip(("stdout", "stderr"), tails, strict=True)
            if tail is not None
        }
        if any(tail is not None for tail in tails):
            run.outputs[step.id] = result
        self._log(
            run,
            "info",
            "child_exited",
            step_id=step.id,
            step_kind=step.kind,
            exit_code=result.exit_code,
            elapsed_ms=clock.ms(),
            **counts,
        )

    @_best_effort
    def _log_output(self, run: _Run, step: SetupStep) -> None:
        """The failing step's last child output: redacted error-marker lines (always) and
        the redacted tail (``UTTERAN_SETUP_DEBUG`` only)."""
        result = run.outputs.pop(step.id, None)
        if result is None:
            return
        tails = (result.stdout_tail, result.stderr_tail)
        summary, debug, _ = summarize_output(tails, private_values=self._private_values())
        self._log(
            run,
            "error",
            "output_summary",
            step_id=step.id,
            step_kind=step.kind,
            exit_code=result.exit_code,
            lines=summary,
            truncated=any(t is not None and t.truncated for t in tails),
        )
        self._log(run, "debug", "output_tail", step_id=step.id, step_kind=step.kind, lines=debug)

    @_best_effort
    def _log_smoke(
        self,
        run: _Run,
        step: SetupStep,
        workdir: Path,
        result: ChildResult | None,
        outcome: str | None,
        evidence: str | None,
        *,
        passed: bool,
    ) -> None:
        trace = read_child_trace(workdir) or {}
        fields: dict[str, Any] = {
            "step_id": step.id,
            "step_kind": step.kind,
            "protocol_valid": outcome is not None,
            "child_outcome": outcome_code(outcome),
            "evidence": evidence,
            "exit_code": None if result is None else result.exit_code,
            "trace_present": bool(trace),
        }
        for key in (
            "stage",
            "stages",
            "exception_types",
            "detail",
            "issues",
            "execution",
            "diagnostics",
            "diagnostics_invalid",
        ):
            if trace.get(key):
                fields[key] = trace[key]
        if trace.get("child_outcome") and trace["child_outcome"] != fields["child_outcome"]:
            # The private record disagrees with the protocol line: keep both, trust neither.
            fields["trace_outcome"] = trace["child_outcome"]
        self._log(run, "info" if passed else "error", "smoke_result", **fields)

    @_best_effort
    def _log_attempt_started(self, run: _Run, content: PlanContent) -> None:
        verification = content.verification
        model = SETUP_MODELS.get(verification.model_ref) if verification else None
        self._log(
            run,
            "info",
            "attempt_started",
            profile_kind=content.profile_kind,
            steps=[f"{s.id}:{s.kind}" for s in content.steps][:64],
            recipe_id=None if verification is None else verification.recipe_id,
            model_ref=None if verification is None else verification.model_ref,
            engine=None if model is None else model.backend,
            diarization=content.diarization_enabled,
            debug=bool(self.diagnostics and self.diagnostics.debug),
        )

    @_best_effort
    def _log_attempt_finished(
        self,
        run: _Run,
        outcome: tuple[str, Any],
        clock: Stopwatch,
        error: BaseException | None,
        *,
        reconciliation: str,
        persisted: SetupOperation | None,
        observation_error: Exception | None,
    ) -> None:
        kind, value = outcome
        fields: dict[str, Any] = {
            "outcome": kind,
            "elapsed_ms": clock.ms(),
            "reconciliation": reconciliation,
            "persisted_status": None if persisted is None else persisted.status,
            "reobserve_failed": observation_error is not None,
        }
        if observation_error is not None:
            fields["exception_type"] = type(observation_error).__name__
            if isinstance(observation_error, OSError):
                fields["errno"] = observation_error.errno
            if kind == "succeeded" and (persisted is None or persisted.status == "failed"):
                fields.update(error_code="executor_failed", cause="executor_failed")
        if kind == "failed" and isinstance(value, _Fail):
            fields.update(error_code=value.code, error_step=value.step)
            fields["cause"] = (
                "executor_failed" if value.code == "executor_failed" else run.cause or "unknown"
            )
            if error is not None:
                fields.update(self._exception_fields(error))
                if isinstance(error, ControlError):
                    fields["control_code"] = error.code.value
        elif kind == "wait":
            fields.update(cause="waiting", waiting_reason=value)
        elif kind == "cancelled":
            fields["cause"] = "cancelled"
        elif kind == "unconfirmed":
            fields["cause"] = "child_unconfirmed"
        level = (
            "error"
            if observation_error is not None or reconciliation in {"deferred", "refused"}
            else "info"
            if kind in {"succeeded", "wait"}
            else "warning"
            if kind in {"cancelled", "lost"}
            else "error"
        )
        self._log(run, level, "attempt_finished", step_kind=run.step_kind, **fields)

    def _remove_evidence_temporaries(self) -> None:
        with contextlib.suppress(Exception):
            from utteran_gui.capability_smoke import _remove_writer_temporaries
            from utteran_paths import resolve_data_paths

            _remove_writer_temporaries(resolve_data_paths(self.adapter.repo_root))

    @staticmethod
    def _commit(
        action: Callable[[], SetupOperation | None],
    ) -> tuple[str, SetupOperation | None]:
        for attempt in range(5):
            try:
                return "committed", action()
            except ControlError as exc:
                if exc.code is ErrorCode.FENCING_TOKEN_STALE:
                    return "fence_lost", None
                if exc.code not in {ErrorCode.STORE_BUSY, ErrorCode.STORE_UNAVAILABLE}:
                    LOGGER.warning("v1 setup reconciliation refused: %s", exc.code.value)
                    return "refused", None
            except Exception:
                LOGGER.warning("v1 setup reconciliation deferred after an unexpected store fault")
                return "deferred", None
            if attempt < 4:
                time.sleep(0.05 * 2**attempt)
        LOGGER.warning("v1 setup reconciliation deferred to recovery")
        return "deferred", None
