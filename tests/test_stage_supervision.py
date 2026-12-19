"""D1-B C: outer-owner supervision of a stage tree (synthetic stage, real processes).

The hazard: a B3 worker runs ``launcher.run_stage``; the stage child holds the GIL in
native code (no Python thread of it runs) and has started a grandchild; the outer owner
(B3 ``worker_client``) force-kills the worker. The child's own reclaim on request pipe
EOF cannot run, and the worker's process-group proof does not see the stage group.
These tests reproduce that with real processes in a separate venv and show what stops
and proves the tree: the worker's POSIX session (Linux) or the nested Job Objects
(Windows). Every process observed here is opened by handle/pidfd as soon as it is
known, so a reused PID can never pass for a live or a dead member. Every test starts
only its own processes and reaps them in ``finally``.
"""

from __future__ import annotations

import contextlib
import os
import select
import signal
import subprocess
import sys
import sysconfig
import time
import venv
import wave
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from utteran.errors import CancelledError
from utteran.stages.contract import StageRequest
from utteran.stages.launcher import StageProcessError, StageRuntime, file_sha256, run_stage
from utteran.types import CancelToken
from utteran_contracts.worker import WorkerErrorCode
from utteran_gui import processes

ROOT = Path(__file__).parents[1]
LINUX = pytest.mark.skipif(sys.platform != "linux", reason="NOT_RUN: Linux /proc and pidfd")
WINDOWS = pytest.mark.skipif(sys.platform != "win32", reason="NOT_RUN: Windows Job Objects")


def _wav(path: Path, seconds: float = 2.0) -> Path:
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16_000)
        wav.writeframes(b"\0\0" * int(16_000 * seconds))
    return path


def _request(audio: Path, model: str) -> StageRequest:
    return StageRequest.model_validate(
        {
            "request_id": "r1",
            "stage": "asr",
            "backend": "synthetic",
            "model": model,
            "device": "cpu",
            "audio_path": str(audio.resolve()),
            "audio_sha256": file_sha256(audio),
            "asr": {
                "language": "ja",
                "initial_prompt": None,
                "vad_filter": True,
                "beam_size": 5,
                "condition_on_previous_text": False,
                "word_timestamps": True,
                "compute_type": "int8",
            },
        }
    )


@pytest.fixture(scope="module")
def stage_python(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A separate venv (Windows: a real ``python.exe`` redirector) that can run the stage."""
    root = tmp_path_factory.mktemp("stage-venv")
    venv.EnvBuilder(with_pip=False, symlinks=os.name != "nt").create(root)
    site = root / (
        "Lib/site-packages"
        if os.name == "nt"
        else f"lib/python{sys.version_info.major}.{sys.version_info.minor}/site-packages"
    )
    (site / "test-dependencies.pth").write_text(
        str(sysconfig.get_path("purelib")) + "\n" + str(ROOT / "src") + "\n", encoding="utf-8"
    )
    python = root / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    assert python.is_file()
    return python.absolute()


# --- reuse-safe observation -----------------------------------------------------


class Watched:
    """One process pinned by a pidfd (Linux) or a process handle (Windows).

    ``alive`` is false once that exact process exited (a zombie has exited). The pin
    keeps a later holder of the same PID from being mistaken for it.
    """

    def __init__(self, pid: int) -> None:
        self.pid = pid
        if sys.platform == "win32":
            import ctypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            # SYNCHRONIZE | PROCESS_TERMINATE | PROCESS_QUERY_LIMITED_INFORMATION
            self.handle = int(kernel32.OpenProcess(0x00100000 | 0x0001 | 0x1000, False, pid))
            assert self.handle, "process already gone when first observed"
        else:
            self.handle = os.pidfd_open(pid)

    @property
    def alive(self) -> bool:
        if sys.platform == "win32":
            import ctypes

            kernel32 = ctypes.WinDLL("kernel32")
            return int(kernel32.WaitForSingleObject(self.handle, 0)) == 0x102  # TIMEOUT
        readable, _, _ = select.select([self.handle], [], [], 0)
        return not readable

    def kill(self) -> None:
        if not self.alive:
            return
        if sys.platform == "win32":
            import ctypes

            ctypes.WinDLL("kernel32").TerminateProcess(self.handle, 1)
        else:
            with contextlib.suppress(OSError):
                signal.pidfd_send_signal(self.handle, signal.SIGKILL)

    def close(self) -> None:
        if sys.platform == "win32":
            import ctypes

            ctypes.WinDLL("kernel32").CloseHandle(self.handle)
        else:
            os.close(self.handle)


def _gone(watched: list[Watched], timeout: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout
    while any(item.alive for item in watched):
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)
    return True


@contextlib.contextmanager
def _reaper() -> Iterator[list[Watched]]:
    """Kill and release everything a test observed, even if it failed half-way."""
    watched: list[Watched] = []
    try:
        yield watched
    finally:
        for item in watched:
            item.kill()
        leftover = not _gone(watched, 10.0)
        for item in watched:
            item.close()
        assert not leftover, "a test process could not be reaped"


def _wait_for(path: Path, process: subprocess.Popen[Any], timeout: float = 60.0) -> None:
    deadline = time.monotonic() + timeout
    while not path.exists():
        assert process.poll() is None, "worker exited before the stage was ready"
        assert time.monotonic() < deadline, f"timed out waiting for {path.name}"
        time.sleep(0.05)


def _stat(pid: int) -> tuple[str, int, int, int]:
    """Linux: (state, ppid, pgrp, session)."""
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return fields[0], int(fields[1]), int(fields[2]), int(fields[3])


def _live_session_members(sid: int) -> list[int]:
    members = []
    for entry in Path("/proc").iterdir():
        if entry.name.isdecimal():
            with contextlib.suppress(OSError, IndexError):
                state, _ppid, _pgrp, session = _stat(int(entry.name))
                if session == sid and state not in {"Z", "X"}:
                    members.append(int(entry.name))
    return members


def _heartbeat_frozen(root: Path) -> bool:
    """Python threads of the stage child do not run any more (the GIL is held)."""
    time.sleep(0.4)
    before = (root / "heartbeat").read_text(encoding="ascii")
    time.sleep(1.0)
    return (root / "heartbeat").read_text(encoding="ascii") == before


# The B3 worker analogue: runs the real launcher with the separate venv's interpreter.
_WORKER = """
import os, sys
from pathlib import Path
from utteran.stages.contract import StageRequest
from utteran.stages.launcher import StageRuntime, run_stage

python, root, request = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
(root.parent / "worker.pid").write_text(str(os.getpid()), encoding="ascii")
run_stage(
    StageRuntime(python, root, timeout_seconds=300.0, synthetic=True),
    StageRequest.model_validate_json(request),
)
"""


def _start_worker(
    tmp_path: Path, python: Path, model: str, popen: Any = subprocess.Popen, **kwargs: Any
) -> tuple[subprocess.Popen[Any], Path]:
    audio = _wav(tmp_path / "a.wav")
    root = tmp_path / "stage-root"
    root.mkdir()
    script = tmp_path / "scripts" / "worker.py"
    script.parent.mkdir()
    script.write_text(_WORKER, encoding="utf-8")
    command = [
        sys.executable,
        str(script),
        str(python),
        str(root),
        _request(audio, model).model_dump_json(),
    ]
    process = popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        **kwargs,
    )
    return process, root


def _unrelated_sleeper() -> subprocess.Popen[bytes]:
    return subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(120)"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=os.name != "nt",
    )


# --- inner owner: the launcher stops a GIL-holding tree -------------------------


@pytest.mark.parametrize("mode", ["timeout", "cancel"])
def test_launcher_stops_a_gil_holding_stage_tree(
    tmp_path: Path, stage_python: Path, mode: str
) -> None:
    audio = _wav(tmp_path / "a.wav")
    root = tmp_path / "stage-root"
    root.mkdir()
    runtime = StageRuntime(
        stage_python,
        root,
        timeout_seconds=8.0 if mode == "timeout" else 120.0,
        cancel_grace_seconds=1.0,
        synthetic=True,
    )
    cancel = CancelToken()
    with _reaper() as watched:
        import threading

        def observe() -> None:
            deadline = time.monotonic() + 60
            while not (root / "native.started").exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            with contextlib.suppress(OSError):
                for name in ("stage.pid", "descendant.pid"):
                    watched.append(Watched(int((root / name).read_text(encoding="ascii"))))
            if mode == "cancel":
                cancel.cancel()

        observer = threading.Thread(target=observe, daemon=True)
        observer.start()
        expected: type[BaseException] = CancelledError if mode == "cancel" else StageProcessError
        with pytest.raises(expected) as caught:
            run_stage(runtime, _request(audio, "synthetic-native-gil"), cancel=cancel)
        observer.join(timeout=60)
        if mode == "timeout":
            assert isinstance(caught.value, StageProcessError)
            assert caught.value.code is WorkerErrorCode.PROCESS_TIMEOUT
        assert len(watched) == 2
        # run_stage returned only after proving the tree gone; observe independently.
        assert _gone(watched, 5.0)


# --- outer owner (Linux): the worker's session --------------------------------------


@LINUX
def test_outer_owner_reclaims_a_gil_holding_stage_tree_after_worker_kill(
    tmp_path: Path, stage_python: Path
) -> None:
    unrelated = _unrelated_sleeper()
    with _reaper() as watched:
        bystander = Watched(unrelated.pid)
        watched.append(bystander)
        # As worker_client.build_popen_kwargs: the worker leads a new session.
        worker, root = _start_worker(
            tmp_path, stage_python, "synthetic-native-gil", start_new_session=True
        )
        watched.append(Watched(worker.pid))
        _wait_for(root / "native.started", worker)
        stage = Watched(int((root / "stage.pid").read_text(encoding="ascii")))
        grandchild = Watched(int((root / "descendant.pid").read_text(encoding="ascii")))
        watched += [stage, grandchild]

        # Containment as designed: own group for the stage, worker's session for all.
        _, _, stage_group, stage_session = _stat(stage.pid)
        _, _, grandchild_group, grandchild_session = _stat(grandchild.pid)
        assert stage_group == stage.pid != worker.pid
        assert grandchild_group == stage.pid
        assert stage_session == grandchild_session == worker.pid
        assert _heartbeat_frozen(root)

        # worker_client's own step: SIGKILL the worker's process group and reap it.
        os.killpg(worker.pid, signal.SIGKILL)
        worker.wait(timeout=10)
        # Control: the group proof is satisfied, yet the stage tree lives on. Its EOF
        # reclaim cannot run while the GIL is held.
        assert processes.process_group_gone(worker)
        time.sleep(2.0)
        assert stage.alive and grandchild.alive

        # The outer owner's session proof stops and proves the whole stage tree.
        assert processes.end_posix_session(worker.pid)
        assert _gone([stage, grandchild], 5.0)
        assert _live_session_members(worker.pid) == []
        assert bystander.alive  # nothing outside the session was touched
    unrelated.wait(timeout=10)


@LINUX
@pytest.mark.parametrize("delay", [0.0, 0.3, 1.0])
def test_worker_killed_at_any_point_leaves_nothing_in_its_session(
    tmp_path: Path, stage_python: Path, delay: float
) -> None:
    """No registration window: membership is inherited at fork, before any stage code."""
    with _reaper() as watched:
        worker, _root = _start_worker(
            tmp_path, stage_python, "synthetic-native-gil", start_new_session=True
        )
        watched.append(Watched(worker.pid))
        time.sleep(delay)
        os.killpg(worker.pid, signal.SIGKILL)
        worker.wait(timeout=10)
        assert processes.end_posix_session(worker.pid)
        assert _live_session_members(worker.pid) == []


_SESSION_TREE = """
import os, subprocess, sys, time
from pathlib import Path

root, mode = Path(sys.argv[1]), sys.argv[2]
sleep = [sys.executable, "-c", "import time; time.sleep(120)"]
if mode == "orphan":
    # A child in its own group starts a grandchild that moves to yet another group,
    # then the child exits: the grandchild is an orphan in a third group.
    inner = (
        "import os, subprocess, sys; from pathlib import Path; "
        "p = subprocess.Popen(%r, process_group=0); "
        "Path(%r).write_text(str(p.pid)); os._exit(0)" % (sleep, str(root / "member.pid"))
    )
    subprocess.Popen([sys.executable, "-c", inner], process_group=0).wait()
elif mode == "escape":
    # setsid() leaves the session; its parent (a member) stays alive.
    inner = (
        "import os, subprocess, sys, time; from pathlib import Path; "
        "p = subprocess.Popen(%r, start_new_session=True); "
        "Path(%r).write_text(str(p.pid)); time.sleep(120)" % (sleep, str(root / "member.pid"))
    )
    subprocess.Popen([sys.executable, "-c", inner], process_group=0)
while not (root / "member.pid").exists():
    time.sleep(0.02)
(root / "ready").write_text("1")
time.sleep(120)
"""


@LINUX
@pytest.mark.parametrize("mode", ["orphan", "escape"])
def test_session_sweep_covers_moved_orphans_and_refuses_escapes(tmp_path: Path, mode: str) -> None:
    script = tmp_path / "tree.py"
    script.write_text(_SESSION_TREE, encoding="utf-8")
    unrelated = _unrelated_sleeper()
    with _reaper() as watched:
        bystander = Watched(unrelated.pid)
        watched.append(bystander)
        leader = subprocess.Popen(
            [sys.executable, str(script), str(tmp_path), mode],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        watched.append(Watched(leader.pid))
        _wait_for(tmp_path / "ready", leader)
        member = Watched(int((tmp_path / "member.pid").read_text()))
        watched.append(member)
        _state, ppid, group, session = _stat(member.pid)
        if mode == "orphan":
            assert session == leader.pid and group == member.pid and ppid != leader.pid
            assert processes.end_posix_session(leader.pid)
        else:
            assert session == member.pid != leader.pid  # outside the boundary
            # The escapee is stopped as well, but the result is no proof.
            assert not processes.end_posix_session(leader.pid)
        assert _gone([member], 5.0)
        assert _live_session_members(leader.pid) == []
        assert bystander.alive
        leader.wait(timeout=10)
    unrelated.wait(timeout=10)


_FORK_RACE = """
import os, subprocess, sys, time
from pathlib import Path

root, role = Path(sys.argv[1]), sys.argv[2]
if role == "leader":
    subprocess.Popen([sys.executable, sys.argv[0], str(root), "member"])
    while not (root / "member.pid").exists():
        time.sleep(0.01)
    os._exit(0)  # the leader is gone; the session lives on in its member
# The member waits for the trigger, then forks a grandchild and exits at once: the
# grandchild is the only live member, created while the sweep is scanning.
(root / "member.pid").write_text(str(os.getpid()))
while not (root / "go").exists():
    time.sleep(0.01)
late = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
(root / "late.pid").write_text(str(late.pid))
os._exit(0)
"""


@LINUX
def test_a_member_forked_during_the_scan_is_never_missed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Regression for a non-atomic /proc scan: the member forks a child that the scan
    cannot have listed, then exits before its own entry would be read. That scan sees
    no live member; it must not count as proof."""
    script = tmp_path / "race.py"
    script.write_text(_FORK_RACE, encoding="utf-8")
    real_table = processes._proc_table
    raced: list[int] = []
    pinned: list[Watched] = []

    def racing_table() -> list[Any]:
        table = real_table()
        if raced:
            return table
        member = int((tmp_path / "member.pid").read_text())
        (tmp_path / "go").write_text("1")  # fork + exit, behind the scan position
        deadline = time.monotonic() + 30
        while not (tmp_path / "late.pid").exists() or _stat_or_none(member) not in {None, "Z"}:
            assert time.monotonic() < deadline, "the member never forked and exited"
            time.sleep(0.01)
        late = Watched(int((tmp_path / "late.pid").read_text()))
        pinned.append(late)
        raced.append(late.pid)
        # As if the member's entry was read after it exited; the grandchild was
        # created after the scan passed its PID position.
        return [item for item in table if item.pid != member]

    with _reaper() as watched:
        leader = subprocess.Popen(
            [sys.executable, str(script), str(tmp_path), "leader"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        leader.wait(timeout=30)
        member_pid = int((tmp_path / "member.pid").read_text())
        member = Watched(member_pid)
        watched.append(member)
        assert _stat(member_pid)[3] == leader.pid
        monkeypatch.setattr(processes, "_proc_table", racing_table)
        proved = processes.end_posix_session(leader.pid, timeout=10.0)
        monkeypatch.undo()
        watched.extend(pinned)
        assert raced, "the race was not exercised"
        # The racing scan saw nothing; only a later quiescent scan may give proof, and
        # that scan finds and stops the grandchild.
        assert proved
        assert _gone(pinned, 5.0)
        assert _live_session_members(leader.pid) == []


@LINUX
@pytest.mark.parametrize("fault", ["never_quiescent", "last_pid_unreadable"])
def test_an_unsettled_or_unreadable_pid_counter_gives_no_proof(
    monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    gone = subprocess.Popen([sys.executable, "-c", "pass"], start_new_session=True)
    gone.wait(timeout=30)  # its session has no live member at all
    if fault == "never_quiescent":
        counter = iter(range(10**9))
        monkeypatch.setattr(processes, "_last_pid", lambda: next(counter))
    else:

        def unreadable() -> int:
            raise OSError("synthetic")

        monkeypatch.setattr(processes, "_last_pid", unreadable)
    assert not processes.end_posix_session(gone.pid, timeout=0.5)


def _stat_or_none(pid: int) -> str | None:
    try:
        return _stat(pid)[0]
    except (FileNotFoundError, ProcessLookupError):
        return None


# --- fail closed (Linux unit level) ------------------------------------------------


@pytest.fixture
def session_member() -> Iterator[tuple[subprocess.Popen[bytes], Watched]]:
    leader = _unrelated_sleeper()  # a session leader on POSIX
    with _reaper() as watched:
        watched.append(Watched(leader.pid))
        yield leader, watched[0]
    leader.wait(timeout=10)


@LINUX
@pytest.mark.parametrize(
    "fault", ["signal_denied", "proc_unreadable", "proc_hidden", "never_dies", "not_linux"]
)
def test_session_proof_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
    session_member: tuple[subprocess.Popen[bytes], Watched],
    fault: str,
) -> None:
    leader, watched = session_member
    if fault == "signal_denied":

        def denied(_fd: int, _sig: int, *_args: Any) -> None:
            raise PermissionError("synthetic")

        monkeypatch.setattr(processes.signal, "pidfd_send_signal", denied)
    elif fault == "proc_unreadable":

        def unreadable() -> list[Any]:
            raise PermissionError("synthetic hidepid=1")

        monkeypatch.setattr(processes, "_proc_table", unreadable)
    elif fault == "proc_hidden":
        monkeypatch.setattr(processes, "_proc_hides_processes", lambda: True)
    elif fault == "never_dies":
        monkeypatch.setattr(processes, "_kill_observed", lambda _seen: True)
    else:
        monkeypatch.setattr(processes.sys, "platform", "darwin")
    assert not processes.end_posix_session(leader.pid, timeout=0.5)
    assert watched.alive  # no proof, and nothing was stopped behind the caller's back
    monkeypatch.undo()  # the shared signal module is patched; reap with the real one


@LINUX
def test_session_proof_refuses_its_own_session_and_invalid_leaders() -> None:
    assert not processes.end_posix_session(os.getsid(0))
    assert not processes.end_posix_session(1)
    assert not processes.end_posix_session(0)


@LINUX
def test_a_stale_observation_never_signals_a_reused_pid(
    session_member: tuple[subprocess.Popen[bytes], Watched],
) -> None:
    leader, watched = session_member
    seen = processes._proc_stat(leader.pid)
    assert seen is not None
    # Same PID, other start time: the observed process is "gone", the holder is spared.
    stale = processes._ProcStat(seen.pid, seen.ppid, seen.session, seen.state, seen.start_time + 1)
    assert processes._kill_observed(stale)
    time.sleep(0.2)
    assert watched.alive


# --- outer owner (Windows): nested Job Objects ---------------------------------------


@WINDOWS
def test_outer_job_reclaims_a_gil_holding_stage_tree_after_worker_kill(
    tmp_path: Path, stage_python: Path
) -> None:
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    supervisor = processes.ProcessSupervisor()
    outer_job = supervisor._job_handle
    assert outer_job is not None
    unrelated = _unrelated_sleeper()
    with _reaper() as watched:
        bystander = Watched(unrelated.pid)
        watched.append(bystander)
        worker, root = _start_worker(
            tmp_path, stage_python, "synthetic-native-gil", popen=supervisor.popen
        )
        watched.append(Watched(worker.pid))
        _wait_for(root / "native.started", worker)
        stage = Watched(int((root / "stage.pid").read_text(encoding="ascii")))
        grandchild = Watched(int((root / "descendant.pid").read_text(encoding="ascii")))
        watched += [stage, grandchild]
        for item in (stage, grandchild):
            # The real interpreter behind the venv redirector, and what it started,
            # are members of the outer job through the nested stage job.
            flag = ctypes.c_int(0)
            assert kernel32.IsProcessInJob(
                ctypes.c_void_p(item.handle), ctypes.c_void_p(outer_job), ctypes.byref(flag)
            )
            assert flag.value == 1
        flag = ctypes.c_int(0)
        assert kernel32.IsProcessInJob(
            ctypes.c_void_p(bystander.handle), ctypes.c_void_p(outer_job), ctypes.byref(flag)
        )
        assert flag.value == 0
        assert _heartbeat_frozen(root)

        worker.kill()  # TerminateProcess on the worker only, as a crash would
        worker.wait(timeout=10)
        supervisor.shutdown(timeout=10.0)
        assert supervisor.descendants_confirmed  # ActiveProcesses == 0 in the outer job
        assert _gone([stage, grandchild], 5.0)
        assert bystander.alive
    unrelated.wait(timeout=10)


_BREAKAWAY = """
import subprocess, sys, time
from pathlib import Path
try:
    child = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(120)"],
        creationflags=0x01000000,  # CREATE_BREAKAWAY_FROM_JOB
    )
    Path(sys.argv[1]).write_text(f"started {child.pid}")
    time.sleep(120)
except OSError:
    Path(sys.argv[1]).write_text("refused")
"""


@WINDOWS
def test_a_breakaway_request_never_leaves_the_stage_job(tmp_path: Path) -> None:
    """The stage job has no BREAKAWAY_OK. Whether Windows refuses the request or
    starts the child anyway (nested jobs), the child must stay in the stage job and
    end with it; a child outside the job would escape the exit proof."""
    import ctypes

    from utteran.stages.launcher import _group_kwargs, _StageTree

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    script = tmp_path / "breakaway.py"
    script.write_text(_BREAKAWAY, encoding="utf-8")
    result = tmp_path / "result.txt"
    process = subprocess.Popen(
        [sys.executable, str(script), str(result)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        **_group_kwargs(),
    )
    tree = _StageTree(process)
    with _reaper() as reaped:
        try:
            assert tree.job is not None
            deadline = time.monotonic() + 60.0
            while not (result.is_file() and result.read_text()):
                assert process.poll() is None, "stage exited before reporting"
                assert time.monotonic() < deadline, "timed out waiting for the stage"
                time.sleep(0.05)
            outcome = result.read_text()
            if outcome != "refused":
                kind, pid = outcome.split()
                assert kind == "started"
                child = Watched(int(pid))
                reaped.append(child)
                flag = ctypes.c_int(0)
                assert kernel32.IsProcessInJob(
                    ctypes.c_void_p(child.handle), ctypes.c_void_p(tree.job), ctypes.byref(flag)
                )
                assert flag.value == 1, "a breakaway child left the stage job"
                tree.terminate()
                assert _gone([child], 15.0)
        finally:
            tree.close()  # kill-on-close ends anything still in the stage job
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(timeout=10)


# --- the gate and the default B3 path stay as they are ------------------------------


def test_no_product_caller_enables_the_session_proof() -> None:
    from utteran_gui.worker_client import WorkerClient

    assert WorkerClient(ROOT).prove_session is False
    for path in (ROOT / "src").rglob("*.py"):
        assert "prove_session=True" not in path.read_text(encoding="utf-8"), path


@pytest.mark.skipif(os.name == "nt", reason="POSIX process groups")
def test_stage_child_leads_its_own_group_inside_the_launcher_session() -> None:
    from utteran.stages.launcher import _group_kwargs

    assert _group_kwargs() == {"process_group": 0}  # never a new session
