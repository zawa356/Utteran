"""Shared subprocess-tree launch/kill primitives for GUI job runners.

Extracted from jobs.py so setup_wizard.py's SetupWizardService can launch and
cancel its own subprocess trees (setup.ps1, profile utteran.exe) with the same
platform-correct isolation and termination semantics as JobManager, instead of
duplicating them.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypedDict, cast

PopenFactory = Callable[..., subprocess.Popen[str]]
TreeKiller = Callable[[subprocess.Popen[str]], None]


class ChildLaunchUnconfirmed(RuntimeError):
    """A child spawned without supervision and its exit could not be verified."""

    def __init__(self, process: subprocess.Popen[str]) -> None:
        super().__init__("child_launch_unconfirmed")
        self.process = process


class DescendantExitUnconfirmed(RuntimeError):
    """The supervisor could not prove that the descendants of its children exited."""

    def __init__(self) -> None:
        super().__init__("descendant_exit_unconfirmed")


class ProcessSupervisor:
    """Own GUI children and make parent death terminate them on Windows.

    Process groups are useful for explicit cancellation but do not tie a
    child's lifetime to its parent. A Windows Job Object with
    ``KILL_ON_JOB_CLOSE`` supplies that missing lifetime boundary: Windows
    closes the GUI's only job handle even after a crash or forced exit.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._processes: dict[int, subprocess.Popen[str]] = {}
        self._job_handle = _create_kill_on_close_job() if sys.platform == "win32" else None
        self._closed = False
        # True only after Windows reported the Job Object empty (P2-1). POSIX callers
        # prove their own process group instead.
        self.descendants_confirmed = False
        # An empty job proves nothing about a child that never joined it.
        self._unassigned = False

    def popen(self, command: list[str], **kwargs: Any) -> subprocess.Popen[str]:
        """Start and immediately attach one direct child to this supervisor."""
        with self._lock:
            if self._closed:
                raise RuntimeError("GUI process supervisor is shutting down")
            process: subprocess.Popen[str] = subprocess.Popen(command, **kwargs)
            self._processes[process.pid] = process
            try:
                if self._job_handle is not None:
                    _assign_process_to_job(self._job_handle, process)
            except Exception:
                self._unassigned = True
                with suppress(Exception):
                    kill_process_tree(process)
                try:
                    process.wait(timeout=5)
                except Exception:
                    exited = False
                    with suppress(Exception):
                        exited = process.poll() is not None
                    if not exited:
                        raise ChildLaunchUnconfirmed(process) from None
                raise
        return process

    def shutdown(self, *, timeout: float = 5.0) -> None:
        """Stop direct children first, wait briefly, then end and close the job.

        On Windows the job is terminated and must report no active process before
        ``descendants_confirmed`` is set; otherwise ``DescendantExitUnconfirmed`` is
        raised (it takes precedence over other errors). A failed ``CloseHandle`` is an
        error of its own and never proves that descendants exited.
        """
        with self._lock:
            if self._closed:
                return
            self._closed = True
            processes = list(self._processes.values())
            job_handle, self._job_handle = self._job_handle, None
        error: Exception | None = None
        unconfirmed: DescendantExitUnconfirmed | None = None
        deadline = time.monotonic() + timeout
        try:
            for process in processes:
                try:
                    if process.poll() is None:
                        kill_process_tree(process)
                except Exception as exc:
                    error = error or exc
            for process in processes:
                try:
                    if process.poll() is None:
                        process.wait(timeout=max(0.0, deadline - time.monotonic()))
                except subprocess.TimeoutExpired:
                    continue
                except Exception as exc:
                    error = error or exc
        finally:
            if job_handle is not None:
                try:
                    _end_windows_job(job_handle, max(0.5, deadline - time.monotonic()))
                    if self._unassigned:
                        raise RuntimeError("a supervised child never joined the job")
                    self.descendants_confirmed = True
                except Exception:
                    unconfirmed = DescendantExitUnconfirmed()
                try:
                    _close_windows_handle(job_handle)
                except Exception as exc:
                    error = error or exc
        if unconfirmed is not None:
            raise unconfirmed from error
        if error is not None:
            raise error

    def active_pids(self) -> tuple[int, ...]:
        """Return currently live direct children for diagnostics and tests."""
        with self._lock:
            return tuple(pid for pid, process in self._processes.items() if process.poll() is None)


class CreationKwargs(TypedDict, total=False):
    creationflags: int


def build_creation_kwargs(*, new_process_group: bool = False) -> CreationKwargs:
    """Return Windows flags that keep GUI child processes invisible.

    Long-running job trees additionally retain ``CREATE_NEW_PROCESS_GROUP``
    for cancellation. Every Windows child gets ``CREATE_NO_WINDOW`` so a
    console-less GUI never flashes a console when starting a CLI program.
    """
    if os.name != "nt":
        return {}
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if new_process_group:
        flags |= getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    return {"creationflags": flags}


def build_popen_kwargs(*, cwd: Path, env: dict[str, str]) -> dict[str, object]:
    """Build Popen kwargs that isolate a new process group/session for tree cancellation."""
    kwargs: dict[str, object] = {
        "cwd": cwd,
        "env": env,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "bufsize": 1,
    }
    if os.name == "nt":
        kwargs.update(build_creation_kwargs(new_process_group=True))
    else:
        kwargs["start_new_session"] = True
    return kwargs


def kill_process_tree(process: subprocess.Popen[str]) -> None:
    """Terminate an entire CLI process tree using the platform's reliable primitive."""
    if process.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            **build_creation_kwargs(),
        )
        return
    # os.killpg/signal.SIGKILL are POSIX-only; typeshed omits them from the
    # win32 stubs, so mypy fails here when run on a Windows machine even
    # though this branch never executes there (os.name == "nt" returns
    # above). CI's type check runs on Linux and would not catch this, so
    # resolve both through getattr to stay mypy-clean on every platform,
    # matching the precedent in utteran.native for the same class of issue.
    killpg = cast(Callable[[int, int], None], getattr(os, "killpg"))  # noqa: B009
    sigkill = cast(int, getattr(signal, "SIGKILL", signal.SIGTERM))
    try:
        killpg(process.pid, signal.SIGTERM)
        process.wait(timeout=2.0)
    except subprocess.TimeoutExpired:
        killpg(process.pid, sigkill)
    except ProcessLookupError:
        return


def process_group_gone(process: subprocess.Popen[str]) -> bool:
    """Whether a reaped child's own POSIX process group has no member left.

    Valid for children started with ``start_new_session``: the group keeps the leader's
    PID reserved while any member lives, so only ``ESRCH`` proves the group is gone. A
    live leader, a permission error, or Windows (no such primitive) is no proof.
    """
    if os.name == "nt" or process.poll() is None:
        return False
    killpg = cast(Callable[[int, int], None], getattr(os, "killpg"))  # noqa: B009
    try:
        killpg(process.pid, 0)
    except ProcessLookupError:
        return True
    except OSError:
        return False
    # Exited members wait for a reaper that may not run (e.g. a container's PID 1).
    return sys.platform == "linux" and linux_group_contains_only_zombies(process.pid)


def linux_group_contains_only_zombies(pgid: int) -> bool:
    """Linux: whether every remaining member of the group is a zombie (has exited)."""
    for entry in Path("/proc").iterdir():
        if not entry.name.isdecimal():
            continue
        try:
            # comm can contain spaces and parentheses; pgrp is after the final ')'.
            state, _, group, *_ = (entry / "stat").read_text().rsplit(")", 1)[1].split()
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
        if int(group) == pgid and state not in {"Z", "X"}:
            return False
    return True


@dataclass(frozen=True)
class _ProcStat:
    pid: int
    ppid: int
    session: int
    state: str
    start_time: int  # clock ticks since boot; tells a reused PID from the original


def _proc_stat(pid: int) -> _ProcStat | None:
    """Linux ``/proc/<pid>/stat``; ``None`` once the process is gone, OSError if unreadable."""
    try:
        text = Path(f"/proc/{pid}/stat").read_text(encoding="ascii", errors="replace")
    except (FileNotFoundError, ProcessLookupError):
        return None
    # comm can contain spaces and parentheses; the fixed fields follow the final ')'.
    fields = text.rsplit(")", 1)[1].split()
    try:
        return _ProcStat(pid, int(fields[1]), int(fields[3]), fields[0], int(fields[19]))
    except (IndexError, ValueError):
        raise OSError("unparseable /proc stat") from None


def _proc_table() -> list[_ProcStat]:
    table = []
    for entry in Path("/proc").iterdir():
        if entry.name.isdecimal() and (stat := _proc_stat(int(entry.name))) is not None:
            table.append(stat)
    return table


def _last_pid() -> int:
    """The PID most recently allocated in this PID namespace (``/proc/loadavg``).

    Every ``fork``/``clone`` allocates a PID here, also for a child created in a nested
    PID namespace. An unchanged value before and after a ``/proc`` scan means no process
    was created during the scan. OSError if it cannot be read.
    """
    fields = Path("/proc/loadavg").read_text(encoding="ascii").split()
    try:
        return int(fields[4])
    except (IndexError, ValueError):
        raise OSError("unparseable /proc/loadavg") from None


def _proc_hides_processes() -> bool:
    """``hidepid=2|invisible|4|ptraceable`` hides other users' processes: no full view."""
    for line in Path("/proc/self/mountinfo").read_text(encoding="utf-8").splitlines():
        before, _, after = line.partition(" - ")
        if before.split()[4:5] == ["/proc"] and after.split()[:1] == ["proc"]:
            options = after.split()[2].split(",") if len(after.split()) > 2 else []
            if any(
                option.startswith("hidepid=") and option[8:] not in {"0", "off", "1", "noaccess"}
                for option in options
            ):
                return True
    return False


def _kill_observed(seen: _ProcStat) -> bool:
    """SIGKILL exactly the process that was observed, never a later holder of its PID.

    The pidfd pins one process. The re-read after opening it shows the same process
    (same start time) only while that process lives, and a PID cannot be reused while
    it lives. A different start time means the observed process is already gone.
    """
    if sys.platform != "linux":
        return False
    try:
        descriptor = os.pidfd_open(seen.pid)
    except ProcessLookupError:
        return True  # gone
    except OSError:
        return False
    try:
        current = _proc_stat(seen.pid)
        if current is None or current.start_time != seen.start_time or current.state in "ZX":
            return True
        try:
            signal.pidfd_send_signal(descriptor, signal.SIGKILL)
        except ProcessLookupError:
            return True
        except OSError:
            return False  # e.g. a setuid member we may not signal
        return True
    finally:
        os.close(descriptor)


def end_posix_session(leader: int, *, timeout: float = 5.0) -> bool:
    """Stop every live member of the POSIX session ``leader`` and prove that none is left.

    The session is the containment boundary of a supervised child started with
    ``start_new_session`` (B3 worker): every process it starts stays in that session
    unless it calls ``setsid()``, whatever process group it moves to and whether or not
    its parent is still alive (an orphan keeps its session). The session ID stays
    reserved while any member lives, so "no live member" cannot be faked by PID reuse.
    The boundary exists before the child runs any code: there is no registration step a
    descendant could race.

    A ``/proc`` scan is not an atomic snapshot: a member can fork a child that lands
    behind the scan position and then exit before its own entry is read, so one scan
    can miss a live member. A session only grows by fork (no process can join an
    existing session), and every fork allocates a PID. So an empty scan counts only if
    the namespace's last allocated PID is the same before and after it: then no process
    was created during the scan, and every process alive at its end was alive for the
    whole scan and was listed. Any PID allocation anywhere (a busy host, a thread)
    forces a rescan; one that never settles before the timeout gives no proof.

    A live process outside the session whose parent chain reaches a member (a
    ``setsid()`` escape while its parent lives) is stopped too and makes the result
    unproven. Returns ``True`` only when a quiescent full scan shows no live member and
    no escape was seen. Everything else is ``False`` (no proof), including non-Linux
    POSIX, no pidfd, an unreadable or hiding ``/proc``, a member that may not be
    signalled, the caller's own session, and the timeout. Zombies are exited processes,
    not members. This is a best-effort sweep, not containment: a process that called
    ``setsid()`` after its parent died is invisible to it (see
    docs/architecture/backend/d1b-supervision-integration.md).
    """
    if sys.platform != "linux":
        return False
    if leader <= 1 or not hasattr(os, "pidfd_open"):
        return False
    try:
        if os.getsid(0) == leader or _proc_hides_processes():
            return False
    except OSError:
        return False
    escaped = False
    deadline = time.monotonic() + timeout
    while True:
        try:
            before = _last_pid()
            table = _proc_table()
            quiescent = _last_pid() == before
        except OSError:
            return False  # e.g. hidepid=1: no proof
        live = {item.pid: item for item in table if item.state not in "ZX"}
        targets = {pid: item for pid, item in live.items() if item.session == leader}
        children: dict[int, list[_ProcStat]] = {}
        for item in live.values():
            children.setdefault(item.ppid, []).append(item)
        frontier = list(targets)
        while frontier:
            for child in children.get(frontier.pop(), []):
                if child.pid not in targets:
                    escaped = True
                    targets[child.pid] = child
                    frontier.append(child.pid)
        if not targets and quiescent:
            return not escaped
        if os.getpid() in targets or not all(_kill_observed(item) for item in targets.values()):
            return False
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.02)


def kill_orphaned_process_group(process: subprocess.Popen[str]) -> bool:
    """Stop descendants left in a reaped child's own POSIX process group.

    ``kill_process_tree`` does nothing once the direct child exited, but a descendant
    can still hold its pipes (H1-21). The group created by ``start_new_session`` keeps
    the leader's PID reserved while any member lives. Windows has no per-tree primitive
    after the parent exited; returns ``False`` there and the caller keeps waiting (the
    GUI's kill-on-close Job Object ends the tree at shutdown).
    """
    if os.name == "nt" or process.poll() is None:
        return False
    killpg = cast(Callable[[int, int], None], getattr(os, "killpg"))  # noqa: B009
    sigkill = cast(int, getattr(signal, "SIGKILL", signal.SIGTERM))
    with suppress(ProcessLookupError):
        killpg(process.pid, sigkill)
    return True


def _create_kill_on_close_job() -> int:
    """Create a Windows Job Object whose members die when the GUI handle closes."""
    if sys.platform != "win32":
        # Windows-only Win32 API. This explicit platform branch is also what lets
        # mypy type-check the body against the real win32 ctypes stubs on Windows
        # (WinDLL/WinError/get_last_error) instead of failing on POSIX stubs.
        raise OSError("Job Objects requires Windows")
    import ctypes
    from ctypes import wintypes

    class IoCounters(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_ulonglong),
            ("WriteOperationCount", ctypes.c_ulonglong),
            ("OtherOperationCount", ctypes.c_ulonglong),
            ("ReadTransferCount", ctypes.c_ulonglong),
            ("WriteTransferCount", ctypes.c_ulonglong),
            ("OtherTransferCount", ctypes.c_ulonglong),
        ]

    class BasicLimitInformation(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong),
            ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class ExtendedLimitInformation(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", BasicLimitInformation),
            ("IoInfo", IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    kernel32.SetInformationJobObject.restype = wintypes.BOOL
    handle = kernel32.CreateJobObjectW(None, None)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    information = ExtendedLimitInformation()
    information.BasicLimitInformation.LimitFlags = 0x00002000
    if not kernel32.SetInformationJobObject(
        handle, 9, ctypes.byref(information), ctypes.sizeof(information)
    ):
        error = ctypes.get_last_error()
        _close_windows_handle(int(handle))
        raise ctypes.WinError(error)
    return int(handle)


def _assign_process_to_job(handle: int, process: subprocess.Popen[str]) -> None:
    if sys.platform != "win32":
        # Windows-only Win32 API. This explicit platform branch is also what lets
        # mypy type-check the body against the real win32 ctypes stubs on Windows
        # (WinDLL/WinError/get_last_error) instead of failing on POSIX stubs.
        raise OSError("AssignProcessToJobObject requires Windows")
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    process_handle = getattr(process, "_handle", None)
    if process_handle is None or not kernel32.AssignProcessToJobObject(handle, process_handle):
        raise ctypes.WinError(ctypes.get_last_error())


def _close_windows_handle(handle: int) -> None:
    if sys.platform != "win32":
        # Windows-only Win32 API. This explicit platform branch is also what lets
        # mypy type-check the body against the real win32 ctypes stubs on Windows
        # (WinDLL/WinError/get_last_error) instead of failing on POSIX stubs.
        raise OSError("CloseHandle requires Windows")
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    if not kernel32.CloseHandle(handle):
        raise ctypes.WinError(ctypes.get_last_error())


def _end_windows_job(handle: int, timeout: float) -> None:
    """Terminate every process in the job and wait until Windows reports none active.

    ``KILL_ON_JOB_CLOSE`` alone is asynchronous and silent: a successful close does
    not show that the members exited. ``ActiveProcesses`` drops when a member process
    terminates, so zero is the exit evidence for the whole tree in this job.
    """
    if sys.platform != "win32":
        raise OSError("Job Objects requires Windows")
    import ctypes
    from ctypes import wintypes

    class BasicAccountingInformation(ctypes.Structure):
        _fields_ = [
            ("TotalUserTime", ctypes.c_longlong),
            ("TotalKernelTime", ctypes.c_longlong),
            ("ThisPeriodTotalUserTime", ctypes.c_longlong),
            ("ThisPeriodTotalKernelTime", ctypes.c_longlong),
            ("TotalPageFaultCount", wintypes.DWORD),
            ("TotalProcesses", wintypes.DWORD),
            ("ActiveProcesses", wintypes.DWORD),
            ("TotalTerminatedProcesses", wintypes.DWORD),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.TerminateJobObject.restype = wintypes.BOOL
    kernel32.QueryInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_void_p,
    ]
    kernel32.QueryInformationJobObject.restype = wintypes.BOOL
    if not kernel32.TerminateJobObject(handle, 1):
        raise ctypes.WinError(ctypes.get_last_error())
    information = BasicAccountingInformation()
    deadline = time.monotonic() + timeout
    while True:
        # JobObjectBasicAccountingInformation = 1
        if not kernel32.QueryInformationJobObject(
            handle, 1, ctypes.byref(information), ctypes.sizeof(information), None
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        if information.ActiveProcesses == 0:
            return
        if time.monotonic() >= deadline:
            raise TimeoutError("job processes still active")
        time.sleep(0.05)
