"""Parent side of the stage IPC: start one stage child, validate, clean up (D1-A).

Success needs all of: hello/accepted/lifecycle/completed in sequence with the request
ID, exit code 0, protocol EOF (no descendant keeps the pipe), no remaining member of the
stage tree, an unchanged input digest and a payload that validates for the stage.
Everything else fails closed. A tree that cannot be proven gone raises
ChildExitUnconfirmedError, which the B3 worker already turns into its reserved
exit/recovery evidence.

Ownership of the stage tree (child and everything it starts):
- Windows: a kill-on-close Job Object per child. The child is created suspended and
  resumed only after it joined the job, so nothing it starts (a venv redirector starts
  the real interpreter at once) can be outside the job. If the launcher dies, Windows ends
  the tree; after an exit, ``ActiveProcesses == 0`` proves it is gone.
- POSIX: a new process group inside the launcher's own session (D1-B; D1-A used a new
  session). The launcher kills and proves its group. The session is the boundary for an
  outer owner: whoever started the launcher's process with ``start_new_session`` (the B3
  ``worker_client``) can stop and prove every member of it with
  ``utteran_gui.processes.end_posix_session``, even after the launcher was killed and
  while the stage child holds the GIL in native code. The child's own reclaim on request
  pipe EOF (runner) stays as a best-effort extra and is never exit evidence.
Gate: the B3 ``worker_client`` does not prove the session by default (``prove_session``
is off and no product caller sets it), so ``run_stage`` still refuses to run inside a
B3 profile worker. See docs/architecture/backend/d1b-supervision-integration.md.
"""

from __future__ import annotations

import hashlib
import os
import queue
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from pydantic import JsonValue, ValidationError

from utteran.errors import (
    BackendUnavailableError,
    CancelledError,
    ChildExitUnconfirmedError,
    ModelNotFoundError,
    VramExhaustedError,
)
from utteran.stages import _winjob
from utteran.stages.contract import (
    EVENT_ADAPTER,
    EVENT_LIMIT,
    REQUEST_LIMIT,
    SYNTHETIC_ENV,
    StageAccepted,
    StageCancel,
    StageCompleted,
    StageError,
    StageHello,
    StageLifecycle,
    StageProgress,
    StageRequest,
)
from utteran.types import CancelToken, ProgressCallback, ProgressEvent
from utteran_contracts.worker import WorkerErrorCode
from utteran_contracts.worker_framing import ProtocolError, decode_record, encode_record

# Only what an interpreter needs to start on each OS. No UTTERAN_* data root, settings,
# token or profile variable reaches the child: it cannot find the job/control stores.
_ENV_ALLOWLIST = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL")


@dataclass(frozen=True)
class StageRuntime:
    """Explicit execution environment of a stage child.

    ``interpreter`` is the trusted Python of the stage's environment (today the core
    venv; D1-B: a per-module venv). ``work_root`` is a private, caller-owned directory
    used as the child's working directory; the child gets no other writable location.
    """

    interpreter: Path
    work_root: Path
    timeout_seconds: float = 6 * 3600.0
    cancel_grace_seconds: float = 5.0
    exit_grace_seconds: float = 10.0
    synthetic: bool = False  # tests / explicit PoC only


class StageProcessError(BackendUnavailableError):
    """A stage child failed; ``code`` is the fixed protocol vocabulary (no child text)."""

    def __init__(self, code: WorkerErrorCode) -> None:
        self.code = code
        super().__init__(f"stage process failed ({code.value})")


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _environment(runtime: StageRuntime) -> dict[str, str]:
    env = {key: os.environ[key] for key in _ENV_ALLOWLIST if key in os.environ}
    if runtime.synthetic:
        env[SYNTHETIC_ENV] = "1"
    return env


def _check_runtime(runtime: StageRuntime) -> None:
    for path, check in ((runtime.interpreter, Path.is_file), (runtime.work_root, Path.is_dir)):
        if not path.is_absolute() or ".." in path.parts or not check(path):
            raise StageProcessError(WorkerErrorCode.START_FAILED)


def _group_kwargs() -> dict[str, Any]:
    if os.name == "nt":
        # Suspended until it joined its Job Object (see _StageTree / _winjob).
        flags = int(getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)) | 0x00000004
        return {"creationflags": flags}
    # Own group (the launcher stops it), same session (the outer owner proves it). Never
    # setsid here: a new session would leave the outer owner's boundary.
    return {"process_group": 0}


def _killpg(pid: int, sig: int) -> None:
    cast(Callable[[int, int], None], getattr(os, "killpg"))(pid, sig)  # noqa: B009


def _posix_group_gone(pgid: int) -> bool:
    try:
        _killpg(pgid, 0)
    except ProcessLookupError:
        return True
    except OSError:
        return False
    if sys.platform != "linux":
        return False
    # Exited members may wait for a reaper that never runs (a container's PID 1).
    try:
        for entry in Path("/proc").iterdir():
            if not entry.name.isdecimal():
                continue
            try:
                state, _, group, *_ = (entry / "stat").read_text().rsplit(")", 1)[1].split()
            except (FileNotFoundError, ProcessLookupError):
                continue  # exited while scanning
            except (OSError, IndexError, ValueError):
                return False  # unreadable (e.g. hidepid): no proof
            if group == str(pgid) and state not in {"Z", "X"}:
                return False
    except OSError:
        return False
    return True


class _StageTree:
    """The stage child and everything it starts; see the module docstring."""

    def __init__(self, process: subprocess.Popen[bytes]) -> None:
        self.process = process
        self.job: int | None = None
        if os.name == "nt":
            try:
                self.job = _winjob.create()
                _winjob.assign(self.job, process)
                _winjob.resume(process)
            except OSError:
                # An unowned child is never used: stop it before any request exists.
                with suppress(OSError):
                    process.kill()
                with suppress(subprocess.TimeoutExpired):
                    process.wait(timeout=5)
                self.close()
                if process.poll() is None:
                    raise ChildExitUnconfirmedError(
                        "unowned stage child exit unconfirmed"
                    ) from None
                raise StageProcessError(WorkerErrorCode.START_FAILED) from None

    def survivors_after_exit(self) -> bool:
        """After the direct child exited: does any other member of the tree live?"""
        if self.job is not None:
            try:
                return _winjob.active_processes(self.job) > 0
            except OSError:
                return True
        return not _posix_group_gone(self.process.pid)

    def terminate(self) -> None:
        """Stop the whole tree, or raise ChildExitUnconfirmedError."""
        if self.job is not None:
            try:
                _winjob.terminate(self.job, 5.0)
                self.process.wait(timeout=5)
            except (OSError, TimeoutError, subprocess.TimeoutExpired):
                raise ChildExitUnconfirmedError("stage tree exit unconfirmed") from None
            return
        _terminate_posix(self.process)

    def close(self) -> None:
        if self.job is not None:
            with suppress(OSError):
                _winjob.close(self.job)
            self.job = None


def _terminate_posix(process: subprocess.Popen[bytes]) -> None:
    sigkill = cast(int, getattr(signal, "SIGKILL", signal.SIGTERM))
    for sig, wait in ((signal.SIGTERM, 2.0), (sigkill, 5.0)):
        if process.poll() is None:
            with suppress(OSError):
                _killpg(process.pid, sig)
            with suppress(subprocess.TimeoutExpired):
                process.wait(timeout=wait)
    if process.poll() is None:
        raise ChildExitUnconfirmedError("stage child exit unconfirmed")
    deadline = time.monotonic() + 5.0
    while not _posix_group_gone(process.pid):
        with suppress(OSError):
            _killpg(process.pid, sigkill)
        if time.monotonic() >= deadline:
            raise ChildExitUnconfirmedError("stage descendants exit unconfirmed")
        time.sleep(0.05)


_EOF = object()


def run_stage(
    runtime: StageRuntime,
    request: StageRequest,
    *,
    progress: ProgressCallback | None = None,
    cancel: CancelToken | None = None,
) -> dict[str, JsonValue]:
    """Run one stage request in a fresh child and return its validated-envelope result.

    The caller converts/validates the payload for the stage (see ``backends``).
    """
    _check_runtime(runtime)
    if os.environ.get("UTTERAN_PROFILE"):
        # Gate (module docstring): not inside a B3 profile worker until the B3 client
        # proves the worker session (owner-approved integration, not this change).
        raise StageProcessError(WorkerErrorCode.UNSUPPORTED_SETTING)
    if cancel is not None:
        cancel.raise_if_cancelled()
    command = [str(runtime.interpreter), "-I", "-m", "utteran.stages.runner", "--protocol", "1"]
    try:
        process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            cwd=runtime.work_root,
            env=_environment(runtime),
            **_group_kwargs(),
        )
    except OSError:
        raise StageProcessError(WorkerErrorCode.START_FAILED) from None
    tree = _StageTree(process)
    assert process.stdin is not None and process.stdout is not None
    stdin, stdout = process.stdin, process.stdout
    records: queue.Queue[object] = queue.Queue()

    def read() -> None:
        try:
            while raw := stdout.readline(EVENT_LIMIT + 1):
                try:
                    records.put(decode_record(raw, EVENT_LIMIT))
                except ProtocolError as exc:
                    records.put(exc)
                    break
            # Keep draining (and discarding) so that a chatty child cannot block on a
            # full pipe; the first protocol error already decided the outcome.
            while stdout.read(65536):
                pass
        except BaseException:
            records.put(ProtocolError(WorkerErrorCode.UNEXPECTED_EOF))
        finally:
            records.put(_EOF)

    # Writes happen on their own thread: a child that stops reading can fill the pipe,
    # and a blocked write must not stall the timeout/cancel loop (stopping the child
    # breaks the pipe and ends the writer).
    outbox: queue.Queue[bytes | None] = queue.Queue()
    write_failed = threading.Event()

    def write() -> None:
        try:
            while (data := outbox.get()) is not None:
                stdin.write(data)
                stdin.flush()
        except BaseException:
            write_failed.set()
        finally:
            with suppress(OSError, ValueError):
                stdin.close()

    reader = threading.Thread(target=read, daemon=True, name="stage-reader")
    writer = threading.Thread(target=write, daemon=True, name="stage-writer")
    reader.start()
    writer.start()

    def send(message: StageRequest | StageCancel) -> None:
        outbox.put(encode_record(message, REQUEST_LIMIT))

    failure: WorkerErrorCode | None = None
    completed: StageCompleted | None = None
    child_error: WorkerErrorCode | None = None
    cancel_sent: float | None = None
    deadline = time.monotonic() + runtime.timeout_seconds
    expected = 0
    phases: list[str] = []
    stray_descendants = False
    try:
        while failure is None and completed is None and child_error is None:
            now = time.monotonic()
            if cancel is not None and cancel.is_cancelled and cancel_sent is None:
                cancel_sent = now
                send(StageCancel(request_id=request.request_id))
            if cancel_sent is not None and now >= cancel_sent + runtime.cancel_grace_seconds:
                failure = WorkerErrorCode.CANCELLED
                break
            if now >= deadline:
                failure = WorkerErrorCode.PROCESS_TIMEOUT
                break
            try:
                item = records.get(timeout=0.05)
            except queue.Empty:
                continue
            if item is _EOF:
                failure = WorkerErrorCode.WORKER_CRASH  # ended before a terminal record
                break
            if isinstance(item, ProtocolError):
                failure = item.code
                break
            try:
                event = EVENT_ADAPTER.validate_python(item)
            except ValidationError:
                failure = WorkerErrorCode.MALFORMED_MESSAGE
                break
            if event.sequence != expected:
                failure = WorkerErrorCode.INVALID_SEQUENCE
                break
            if expected > 0 and event.request_id not in {None, request.request_id}:
                failure = WorkerErrorCode.ID_MISMATCH
                break
            expected += 1
            if event.sequence == 0:
                if not isinstance(event, StageHello) or request.stage not in event.stages:
                    failure = WorkerErrorCode.PROTOCOL_MISMATCH
                    break
                send(request)
                continue
            if (event.sequence == 1 and not isinstance(event, StageAccepted | StageError)) or (
                isinstance(event, StageHello | StageAccepted) and event.sequence != 1
            ):
                failure = WorkerErrorCode.INVALID_SEQUENCE
            elif isinstance(event, StageError):
                child_error = event.code
            elif isinstance(event, StageLifecycle):
                phases.append(event.phase)
            elif isinstance(event, StageCompleted):
                # The child must have loaded, run and released the model first.
                if phases != ["loading", "running", "unloading", "unloaded"]:
                    failure = WorkerErrorCode.INVALID_SEQUENCE
                completed = event
            elif (
                isinstance(event, StageProgress)
                and progress is not None
                and event.fraction is not None
            ):
                progress(ProgressEvent(request.stage, event.fraction, 1.0, "stage process"))
        if failure is None:
            # A terminal record: the child must now exit by itself and close the pipe.
            with suppress(subprocess.TimeoutExpired):
                process.wait(timeout=runtime.exit_grace_seconds)
            if process.poll() is None:
                failure = WorkerErrorCode.PROCESS_TIMEOUT
    finally:
        outbox.put(None)
        if process.poll() is not None:
            # Exit alone is not enough: nothing the child started may outlive it.
            stray_descendants = tree.survivors_after_exit()
        try:
            tree.terminate()
            writer.join(timeout=runtime.exit_grace_seconds)
            reader.join(timeout=runtime.exit_grace_seconds)
            if reader.is_alive():
                raise ChildExitUnconfirmedError("stage protocol pipe did not close")
        finally:
            tree.close()
            if not reader.is_alive():
                with suppress(OSError, ValueError):
                    stdout.close()
    leftovers = []
    while not records.empty():
        leftovers.append(records.get_nowait())
    if failure is None and any(item is not _EOF for item in leftovers):
        failure = WorkerErrorCode.INVALID_SEQUENCE  # records after the terminal one
    if failure is None and (stray_descendants or write_failed.is_set()):
        failure = WorkerErrorCode.WORKER_CRASH

    if (cancel is not None and cancel.is_cancelled) or WorkerErrorCode.CANCELLED in {
        failure,
        child_error,
    }:
        raise CancelledError
    if failure is not None:
        raise StageProcessError(failure)
    if child_error is WorkerErrorCode.OUT_OF_MEMORY:
        raise VramExhaustedError("stage process ran out of memory")
    if child_error is WorkerErrorCode.MODEL_MISSING:
        raise ModelNotFoundError("stage process model missing")
    if child_error is not None:
        raise StageProcessError(child_error)
    if completed is None or process.returncode != 0:
        raise StageProcessError(WorkerErrorCode.WORKER_CRASH)
    try:
        unchanged = file_sha256(Path(request.audio_path)) == request.audio_sha256
    except OSError:
        unchanged = False
    if not unchanged:
        raise StageProcessError(WorkerErrorCode.ARTIFACT_INVALID)  # input is read-only
    return completed.result
