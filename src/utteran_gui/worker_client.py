"""Explicit development-only worker client. Never selected by CliAdapter/JobManager."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import queue
import re
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from pydantic import ValidationError

from utteran_contracts.diagnostics import (
    DIAGNOSTICS_ENV,
    DIAGNOSTICS_REVISION_JOB,
    WORKER_CHILD_EXIT_UNCONFIRMED,
    FFmpegDiagnostic,
    GpuIdentityDiagnostic,
    JobDiagnostic,
    NativeDiagnostic,
    WorkerPhaseDiagnostic,
)
from utteran_contracts.engines import ENGINE_DECLARATIONS
from utteran_contracts.worker import (
    EVENT_ADAPTER,
    EVENT_LIMIT,
    REQUEST_LIMIT,
    Event,
    WorkerArtifact,
    WorkerCancel,
    WorkerCompleted,
    WorkerDiagnostic,
    WorkerError,
    WorkerErrorCode,
    WorkerHello,
    WorkerProgress,
    WorkerRequest,
)
from utteran_contracts.worker_framing import ProtocolError, encode_record, read_record
from utteran_contracts.worker_state import EventSequence
from utteran_gui.cli import PROFILE_NAMES, CliAdapter, CliError
from utteran_gui.logging_runtime import log_stage
from utteran_gui.processes import (
    ChildLaunchUnconfirmed,
    DescendantExitUnconfirmed,
    ProcessSupervisor,
    build_popen_kwargs,
    end_posix_session,
    kill_process_tree,
    linux_group_contains_only_zombies,
)


class WorkerClientError(ProtocolError):
    """Static reason and child reaping evidence, without subprocess/vendor text."""

    def __init__(
        self,
        code: WorkerErrorCode,
        *,
        child_exit_unconfirmed: bool = False,
        descendants_unverified: bool = False,
    ) -> None:
        super().__init__(code)
        self.child_exit_unconfirmed = child_exit_unconfirmed
        self.descendants_unverified = descendants_unverified


_ENGINES = frozenset(item.engine for item in ENGINE_DECLARATIONS)
_DEVICES = frozenset({"cpu", "gpu", "cuda", "xpu", "npu", "vulkan", "openvino", "openvino_vulkan"})
_COMPUTE_TYPES = frozenset({"int8", "int8_float32", "int8_float16", "float16", "float32", "ggml"})
_NATIVE_VARIANTS = frozenset({"cpu", "vulkan", "openvino", "openvino_vulkan"})
_PROFILES = frozenset(PROFILE_NAMES)
_MAX_DIAGNOSTIC_EVENTS = 64


def _known(value: str, allowed: frozenset[str]) -> str:
    return value if value in allowed else "unknown"


@dataclass
class _AttemptDiagnostic:
    phase: str = "request_validation"
    started: datetime = field(default_factory=lambda: datetime.now(UTC))
    event_count: int = 0
    observations: dict[str, JobDiagnostic] = field(default_factory=dict)
    returncode: int | None = None
    cleanup: str = "not_spawned"
    cleanup_faults: list[str] = field(default_factory=list)
    cancel_sent: bool = False
    cancel_acknowledged: bool = False
    worker_terminal: str = "unknown"
    stderr_read_failed: bool = False
    child_exit_unconfirmed: bool = False
    descendants_unverified: bool = False
    diagnostics_dropped: int = 0
    parent_timeout: str = "none"

    def observe(self, observation: JobDiagnostic) -> None:
        # Counted for the public sequence even when dropped below.
        self.event_count += 1
        # The ASR and the diarization GPU checks are separate facts of one attempt.
        key = (
            f"{observation.kind}:{observation.target}"
            if isinstance(observation, GpuIdentityDiagnostic)
            else observation.kind
        )
        if self.event_count > _MAX_DIAGNOSTIC_EVENTS and key in self.observations:
            # Bounded by kind already. Excess diagnostics must not replace the worker's
            # own terminal error (H1-01): count them, keep the latest of each kind.
            self.diagnostics_dropped += 1
        self.observations[key] = observation
        if (
            isinstance(observation, (NativeDiagnostic, FFmpegDiagnostic))
            and observation.status == "child_exit_unconfirmed"
        ) or (
            isinstance(observation, WorkerPhaseDiagnostic)
            and observation.failure == "child_exit_unconfirmed"
        ):
            self.cleanup_failed("worker_reported_unconfirmed", descendants=True)

    def cleanup_failed(self, phase: str, *, descendants: bool = False) -> None:
        if phase not in self.cleanup_faults:
            self.cleanup_faults.append(phase)
        self.child_exit_unconfirmed = True
        self.descendants_unverified |= descendants

    def project(self, event: Event) -> dict[str, Any]:
        projection = event.public_projection()
        # Preserve the callback sequence of protocol v1 without private observations.
        projection["sequence"] = event.sequence - self.event_count
        return projection

    def log(self, request: WorkerRequest, result: str) -> None:
        # Only correlate server-generated IDs. Other callers may supply any valid IPC ID.
        if not re.fullmatch(r"job_[0-9a-f]{32}", request.job_id) or not re.fullmatch(
            r"att_[0-9a-f]{32}", request.attempt_id
        ):
            return
        context = request.context
        log_stage(
            "worker_attempt_diagnostic",
            job_id=request.job_id,
            attempt_id=request.attempt_id,
            profile=_known(request.profile, _PROFILES),
            engine=_known(context.asr_backend, _ENGINES),
            asr_device=_known(context.asr_device.partition(":")[0], _DEVICES),
            diarization_device=_known(context.diarization_device.partition(":")[0], _DEVICES),
            compute_type=_known(context.compute_type, _COMPUTE_TYPES),
            native_variant=_known(context.native_variant or "unknown", _NATIVE_VARIANTS),
            phase=self.phase,
            result=result,
            started_at=self.started.isoformat(),
            cleanup=self.cleanup,
            cleanup_faults=self.cleanup_faults,
            returncode=self.returncode if self.returncode is not None else "unknown",
            cancel_sent=self.cancel_sent,
            cancel_acknowledged=self.cancel_acknowledged,
            worker_terminal=self.worker_terminal,
            stderr_read_failed=self.stderr_read_failed,
            child_exit_unconfirmed=self.child_exit_unconfirmed,
            descendants_unverified=self.descendants_unverified,
            parent_timeout=self.parent_timeout,
            diagnostics_over_limit=self.diagnostics_dropped,
            observations=(
                [item.model_dump(mode="json") for item in self.observations.values()]
                or "unavailable"
            ),
        )


def _verify_file(item: WorkerArtifact) -> Path:
    path = Path(item.path)
    if not path.is_absolute() or not path.is_file() or path.stat().st_size != item.size:
        raise WorkerClientError(WorkerErrorCode.ARTIFACT_INVALID)
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    if digest.hexdigest() != item.sha256:
        raise WorkerClientError(WorkerErrorCode.ARTIFACT_INVALID)
    return path.resolve()


def verify_result(request: WorkerRequest, event: WorkerCompleted) -> None:
    """Validate private completion evidence after worker exit; never import core."""
    try:
        general = cast(dict[str, Any], request.context.base_config["general"])
        output = Path(general["output_dir"]).resolve()
        stem = request.context.output_stem
        jobs = Path(general["job_dir"]).resolve()
        manifest_path = Path(event.manifest.path).resolve()
        if manifest_path != jobs / event.core_job_id / "manifest.json":
            raise ValueError
        _verify_file(event.manifest)
        if event.manifest.size > REQUEST_LIMIT:
            raise ValueError
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if (
            manifest["version"] != 1
            or manifest["job_id"] != event.core_job_id
            or Path(manifest["input"]["path"]).resolve() != Path(request.input_path).resolve()
            or any(
                manifest["stages"][stage]["status"] != "done"
                for stage in ("audio", "asr", "diarization", "merge", "export")
            )
        ):
            raise ValueError
        for stage in manifest["stages"].values():
            for stored_path in stage["artifacts"]:
                path = Path(stored_path).resolve()
                if not path.is_file() or not (
                    path.is_relative_to(jobs / event.core_job_id) or path.parent == output
                ):
                    raise ValueError
        expected_formats = set(request.settings.output.formats)
        if len(event.artifacts) != len(expected_formats):
            raise ValueError
        paths: set[str] = set()
        for item in event.artifacts:
            path = Path(item.path).resolve()
            if path.parent != output or path.suffix[1:] not in expected_formats:
                raise ValueError
            # Per-job directory: every artifact carries exactly the requested stem.
            if stem is not None and path.stem != stem:
                raise ValueError
            _verify_file(item)
            paths.add(str(path))
        if (
            len(paths) != len(expected_formats)
            or {Path(p).suffix[1:] for p in paths} != expected_formats
        ):
            raise ValueError
        if paths != {str(Path(p).resolve()) for p in manifest["stages"]["export"]["artifacts"]}:
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError):
        raise WorkerClientError(WorkerErrorCode.ARTIFACT_INVALID) from None


class WorkerClient:
    def __init__(
        self, repo_root: Path, venv_root: Path | None = None, *, prove_session: bool = False
    ) -> None:
        self.adapter = CliAdapter(repo_root, venv_root)
        self._lock = threading.Lock()
        # D1-B preparation, off by default (no product caller sets it): on POSIX also
        # stop and prove the worker's whole session, which contains a stage child the
        # worker started in its own process group (utteran.stages.launcher). The stage
        # gate in launcher.run_stage stays closed until an owner-approved integration.
        self.prove_session = prove_session

    def command(self, profile: str) -> list[str]:
        if profile not in PROFILE_NAMES:
            raise WorkerClientError(WorkerErrorCode.PROFILE_INVALID)
        try:
            info = self.adapter.profile_info(profile)
        except (CliError, OSError):
            raise WorkerClientError(WorkerErrorCode.PROFILE_UNAVAILABLE) from None
        python = info.path / (
            "Scripts/python.exe" if platform.system() == "Windows" else "bin/python"
        )
        if not info.exists or not python.is_file():
            raise WorkerClientError(WorkerErrorCode.PROFILE_UNAVAILABLE)
        if info.compatible is not True:
            raise WorkerClientError(WorkerErrorCode.PROFILE_INCOMPATIBLE)
        # Do not resolve the interpreter symlink: that discards venv identity on POSIX.
        return [str(python.absolute()), "-I", "-m", "utteran.worker", "--protocol", "1"]

    def execute(
        self,
        request: WorkerRequest,
        *,
        cancel: threading.Event | None = None,
        on_event: Callable[[dict[str, Any]], None] | None = None,
        handshake_timeout: float = 10.0,
        io_timeout: float = 10.0,
        validation_timeout: float = 30.0,
        deadline_seconds: float | None = None,
        on_spawn: Callable[[Any], None] | None = None,
    ) -> WorkerCompleted:
        """Soft processing deadline requests cancellation; waits for core cleanup.

        Silent inference has no idle timeout. Native hard cancellation is unsupported.
        on_event receives only the safe projection, never raw/private completions.
        """
        if any(v <= 0 for v in (handshake_timeout, io_timeout, validation_timeout)) or (
            deadline_seconds is not None and deadline_seconds <= 0
        ):
            raise ValueError("timeouts must be positive")
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("worker client is already executing")
        diagnostic = _AttemptDiagnostic()
        result = "parent_internal_failure"
        try:
            completed = self._execute(
                request,
                cancel,
                on_event,
                handshake_timeout,
                io_timeout,
                validation_timeout,
                deadline_seconds,
                on_spawn,
                diagnostic,
            )
            if diagnostic.child_exit_unconfirmed:
                raise WorkerClientError(WorkerErrorCode.WORKER_CRASH)
            result = "completed"
            if on_event is not None:
                on_event(diagnostic.project(completed))
            return completed
        except ProtocolError as exc:
            result = exc.code.value
            raise WorkerClientError(
                exc.code,
                child_exit_unconfirmed=diagnostic.child_exit_unconfirmed,
                descendants_unverified=diagnostic.descendants_unverified,
            ) from None
        except Exception:
            if diagnostic.child_exit_unconfirmed:
                raise WorkerClientError(
                    WorkerErrorCode.WORKER_CRASH,
                    child_exit_unconfirmed=True,
                    descendants_unverified=diagnostic.descendants_unverified,
                ) from None
            raise
        finally:
            self._lock.release()
            # A logging failure must not change process/IPC outcomes.
            with suppress(Exception):
                diagnostic.log(request, result)

    def _execute(
        self,
        request: WorkerRequest,
        cancel: threading.Event | None,
        on_event: Callable[[dict[str, Any]], None] | None,
        handshake_timeout: float,
        io_timeout: float,
        validation_timeout: float,
        deadline_seconds: float | None,
        on_spawn: Callable[[Any], None] | None,
        diagnostic: _AttemptDiagnostic,
    ) -> WorkerCompleted:
        # Snapshot a fresh validated wire copy; caller mutation cannot alter this run.
        try:
            request = WorkerRequest.model_validate_json(request.model_dump_json())
        except (ValidationError, ValueError):
            raise WorkerClientError(WorkerErrorCode.MALFORMED_MESSAGE) from None
        raw = encode_record(request, REQUEST_LIMIT)
        diagnostic.phase = "profile"
        command = self.command(request.profile)
        from utteran_gui.capability_transport import bridge_environment

        environment = bridge_environment(request.profile, self.adapter.environment(request.profile))
        # bridge_environment filters inherited UTTERAN_WORKER_DIAGNOSTICS. Only this
        # parent opts in, so old parents continue to receive the original v1 event set.
        environment[DIAGNOSTICS_ENV] = DIAGNOSTICS_REVISION_JOB
        diagnostic.phase = "launch"
        kwargs = build_popen_kwargs(cwd=self.adapter.repo_root, env=environment)
        kwargs.update(
            stdin=subprocess.PIPE, text=False, encoding=None, errors=None, bufsize=-1, shell=False
        )
        try:
            supervisor = ProcessSupervisor()
        except OSError:
            raise WorkerClientError(WorkerErrorCode.START_FAILED) from None
        process: Any = None
        stopped = threading.Event()
        messages: queue.Queue[Any] = queue.Queue(maxsize=32)
        missing_module = threading.Event()
        stderr_failed = threading.Event()
        readers: list[threading.Thread] = []
        try:
            try:
                process = supervisor.popen(command, **kwargs)
            except ChildLaunchUnconfirmed as exc:
                process = exc.process
                diagnostic.cleanup_failed("child_launch_unconfirmed")
                if on_spawn is not None:
                    with suppress(Exception):
                        on_spawn(process)
                raise WorkerClientError(WorkerErrorCode.START_FAILED) from None
            except (OSError, RuntimeError):
                raise WorkerClientError(WorkerErrorCode.START_FAILED) from None
            diagnostic.phase = "launch_journal"
            if on_spawn is not None:
                # B7 launch journal: a failure here stops the run before any request is sent.
                on_spawn(process)

            def enqueue(item: Any) -> None:
                while not stopped.is_set():
                    try:
                        messages.put(item, timeout=0.1)
                        return
                    except queue.Full:
                        pass

            def stdout() -> None:
                try:
                    while not stopped.is_set():
                        payload = read_record(process.stdout, EVENT_LIMIT)
                        enqueue(EVENT_ADAPTER.validate_python(payload))
                except ProtocolError as exc:
                    enqueue(exc)
                except (OSError, ValidationError, ValueError):
                    enqueue(ProtocolError(WorkerErrorCode.MALFORMED_MESSAGE))

            def stderr() -> None:
                # Drain concurrently; retain no raw diagnostics (including on failure).
                tail = b""
                try:
                    while block := process.stderr.read(8192):
                        tail = (tail + block)[-512:]
                        if b"No module named" in tail and b"utteran" in tail:
                            missing_module.set()
                except (OSError, ValueError):
                    stderr_failed.set()

            for target in (stdout, stderr):
                thread = threading.Thread(target=target, daemon=True)
                readers.append(thread)
                thread.start()

            def send(data: bytes) -> None:
                finished: queue.Queue[bool] = queue.Queue(maxsize=1)

                def write() -> None:
                    try:
                        view = memoryview(data)
                        while view:
                            written = process.stdin.write(view)
                            if not written:
                                raise OSError
                            view = view[written:]
                        process.stdin.flush()
                        finished.put(True)
                    except (OSError, ValueError):
                        finished.put(False)

                thread = threading.Thread(target=write, daemon=True)
                readers.append(thread)
                thread.start()
                try:
                    success = finished.get(timeout=io_timeout)
                except queue.Empty:
                    raise WorkerClientError(WorkerErrorCode.IO_TIMEOUT) from None
                if not success:
                    raise WorkerClientError(WorkerErrorCode.UNEXPECTED_EOF)

            diagnostic.phase = "handshake"
            state = EventSequence(request)
            started = time.monotonic()
            try:
                hello = messages.get(timeout=handshake_timeout)
            except queue.Empty:
                raise WorkerClientError(WorkerErrorCode.HANDSHAKE_TIMEOUT) from None
            if isinstance(hello, ProtocolError):
                if hello.code != WorkerErrorCode.UNEXPECTED_EOF:
                    raise hello
                try:
                    process.wait(timeout=io_timeout)
                except subprocess.TimeoutExpired:
                    raise WorkerClientError(WorkerErrorCode.IO_TIMEOUT) from None
                for thread in readers:
                    thread.join(timeout=0.1)
                if missing_module.is_set():
                    raise WorkerClientError(WorkerErrorCode.MODULE_MISSING)
                if process.returncode:
                    raise WorkerClientError(WorkerErrorCode.WORKER_CRASH)
                raise hello
            if not isinstance(hello, WorkerHello):
                raise WorkerClientError(WorkerErrorCode.INVALID_SEQUENCE)
            state.accept(hello)
            diagnostic.phase = "request_write"
            send(raw)
            diagnostic.phase = "validation"
            validation_started = time.monotonic()
            timed_out: WorkerErrorCode | None = None
            validated = False
            terminal_at: float | None = None
            while True:
                now = time.monotonic()
                if terminal_at is not None and now - terminal_at > io_timeout:
                    raise WorkerClientError(WorkerErrorCode.IO_TIMEOUT)
                if (
                    timed_out is None
                    and state.terminal is None
                    and deadline_seconds is not None
                    and now - started > deadline_seconds
                ):
                    timed_out = WorkerErrorCode.PROCESS_TIMEOUT
                    diagnostic.parent_timeout = timed_out.value
                if (
                    timed_out is None
                    and not validated
                    and state.terminal is None
                    and now - validation_started > validation_timeout
                ):
                    timed_out = WorkerErrorCode.VALIDATION_TIMEOUT
                    diagnostic.parent_timeout = timed_out.value
                if (
                    state.terminal is None
                    and not state.cancel_sent
                    and ((cancel is not None and cancel.is_set()) or timed_out is not None)
                ):
                    state.cancel_sent = True
                    previous_phase = diagnostic.phase
                    diagnostic.phase = "cancel_write"
                    send(
                        encode_record(
                            WorkerCancel(
                                request_id=request.request_id,
                                job_id=request.job_id,
                                attempt_id=request.attempt_id,
                            ),
                            REQUEST_LIMIT,
                        )
                    )
                    diagnostic.cancel_sent = True
                    diagnostic.phase = previous_phase
                try:
                    event = messages.get(timeout=0.05)
                except queue.Empty:
                    continue
                if isinstance(event, ProtocolError):
                    if event.code != WorkerErrorCode.UNEXPECTED_EOF:
                        raise event
                    break
                state.accept(event)
                if isinstance(event, WorkerDiagnostic):
                    diagnostic.observe(event.observation)
                    continue
                if isinstance(event, WorkerProgress) and event.state == "validated":
                    validated = True
                    diagnostic.phase = "execution"
                diagnostic.cancel_acknowledged = state.cancel_acknowledged
                if state.terminal is not None and terminal_at is None:
                    diagnostic.worker_terminal = (
                        event.code.value if isinstance(event, WorkerError) else "completed"
                    )
                    diagnostic.phase = "terminal_drain"
                    terminal_at = time.monotonic()
                if on_event is not None and not isinstance(event, WorkerCompleted):
                    on_event(diagnostic.project(event))
            diagnostic.phase = "worker_exit"
            try:
                returncode = process.wait(timeout=io_timeout)
            except subprocess.TimeoutExpired:
                raise WorkerClientError(WorkerErrorCode.IO_TIMEOUT) from None
            diagnostic.returncode = returncode
            if returncode == WORKER_CHILD_EXIT_UNCONFIRMED:
                diagnostic.cleanup_failed("worker_reported_unconfirmed", descendants=True)
            if state.terminal is None:
                raise WorkerClientError(
                    WorkerErrorCode.WORKER_CRASH if returncode else WorkerErrorCode.UNEXPECTED_EOF
                )
            if timed_out is not None:
                raise WorkerClientError(timed_out)
            if isinstance(state.terminal, WorkerError):
                if state.terminal.code == WorkerErrorCode.CANCELLED and not state.cancel_sent:
                    raise WorkerClientError(WorkerErrorCode.INVALID_SEQUENCE)
                if returncode == 0:
                    raise WorkerClientError(WorkerErrorCode.INVALID_SEQUENCE)
                raise WorkerClientError(state.terminal.code)
            if returncode != 0 or diagnostic.child_exit_unconfirmed:
                raise WorkerClientError(WorkerErrorCode.WORKER_CRASH)
            diagnostic.phase = "artifact_verification"
            verify_result(request, state.terminal)
            return state.terminal
        finally:
            stopped.set()
            self._cleanup(supervisor, process, readers, diagnostic, self.prove_session)
            diagnostic.stderr_read_failed = stderr_failed.is_set()

    @staticmethod
    def _cleanup(
        supervisor: ProcessSupervisor,
        process: subprocess.Popen[str] | None,
        readers: list[threading.Thread],
        diagnostic: _AttemptDiagnostic,
        prove_session: bool = False,
    ) -> None:
        forced = False
        group_gone = False
        if process is not None:
            try:
                forced = process.poll() is None
                if forced:
                    kill_process_tree(process)
                with suppress(subprocess.TimeoutExpired):
                    process.wait(timeout=5)
                # A dead group leader can leave descendants holding pipes open.
                group_gone = _end_posix_group(process)
            except Exception:
                diagnostic.cleanup_failed("worker_tree_cleanup")
            # The group proof does not cover another process group in the worker's
            # session (a stage child). Without a session proof that is unproven.
            if prove_session and sys.platform != "win32":
                try:
                    session_gone = end_posix_session(process.pid)
                except Exception:
                    session_gone = False
                if not session_gone:
                    diagnostic.cleanup_failed("session_exit_unproven", descendants=True)
        try:
            # Windows ends the job (and waits until it is empty) before pipe
            # teardown, including descendants that outlive the worker.
            supervisor.shutdown()
            if supervisor.active_pids():
                diagnostic.cleanup_failed("supervisor_active_children")
        except DescendantExitUnconfirmed:
            diagnostic.cleanup_failed("supervisor_job_exit", descendants=True)
        except Exception:
            diagnostic.cleanup_failed("supervisor_shutdown")
        if process is None:
            return
        # P2-1: the direct worker's exit says nothing about its descendants. Only an
        # empty POSIX group or an empty Windows job proves them gone.
        if not (group_gone or supervisor.descendants_confirmed):
            diagnostic.cleanup_failed("descendant_exit_unproven", descendants=True)
        try:
            diagnostic.returncode = process.poll()
        except Exception:
            diagnostic.cleanup_failed("worker_poll", descendants=False)
        if diagnostic.returncode is None:
            diagnostic.child_exit_unconfirmed = True
            diagnostic.cleanup = "exit_unconfirmed"
        else:
            diagnostic.cleanup = "forced_exit" if forced else "exited"
        if diagnostic.returncode == WORKER_CHILD_EXIT_UNCONFIRMED:
            diagnostic.cleanup_failed("worker_reported_unconfirmed", descendants=True)
        for thread in readers:
            thread.join(timeout=0.5)
        # Buffered I/O close can block behind a live reader or writer after
        # failed tree cleanup. In that case leave recovery in control.
        if any(thread.is_alive() for thread in readers):
            diagnostic.cleanup_failed("pipe_threads", descendants=True)
            return
        for pipe in (process.stdin, process.stdout, process.stderr):
            if pipe is not None:
                try:
                    pipe.close()
                except OSError:
                    diagnostic.cleanup_faults.append("pipe_close")


def _end_posix_group(process: Any) -> bool:
    """POSIX: kill the worker's own process group and prove no live member remains."""
    if sys.platform == "win32":
        return False  # proven by the supervisor's Job Object instead
    import signal

    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        return True
    return _wait_for_group_exit(process.pid)


def _wait_for_group_exit(pgid: int) -> bool:
    """SIGKILL delivery is asynchronous; check that no live group member remains."""
    if sys.platform == "win32":
        return False
    deadline = time.monotonic() + 0.5
    while True:
        try:
            os.killpg(pgid, 0)
        except ProcessLookupError:
            return True
        if sys.platform == "linux" and linux_group_contains_only_zombies(pgid):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.01)
