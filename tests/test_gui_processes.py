from __future__ import annotations

import hashlib
import json
import os
import platform
import signal
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from utteran_gui import api, hardware, processes
from utteran_gui import app as gui_app
from utteran_gui.api import SESSION_HEADER, create_app
from utteran_gui.cli import CliAdapter

NO_WINDOW = 0x08000000
NEW_PROCESS_GROUP = 0x00000200


def _simulate_windows(monkeypatch: Any) -> None:
    windows_os = SimpleNamespace(name="nt")
    monkeypatch.setattr(processes, "os", windows_os)
    monkeypatch.setattr(api, "os", windows_os)
    monkeypatch.setattr(processes.subprocess, "CREATE_NO_WINDOW", NO_WINDOW, raising=False)
    monkeypatch.setattr(
        processes.subprocess,
        "CREATE_NEW_PROCESS_GROUP",
        NEW_PROCESS_GROUP,
        raising=False,
    )


def _create_profile(repo: Path, profile: str = "cpu") -> None:
    # Mirror CliAdapter.profile_info's layout for the platform it will observe
    # (tests that simulate Windows patch platform.system before calling this).
    # A hard-coded Windows layout made the manifest tests fail on Linux (#27).
    if platform.system() == "Windows":
        executable = repo / ".venvs" / f"win-{profile}" / "Scripts" / "utteran.exe"
    else:
        executable = repo / ".venvs" / f"linux-{profile}" / "bin" / "utteran"
    executable.parent.mkdir(parents=True)
    executable.write_text("", encoding="utf-8")


def test_job_launch_combines_no_window_with_new_process_group(
    tmp_path: Path, monkeypatch: Any
) -> None:
    _simulate_windows(monkeypatch)

    kwargs = processes.build_popen_kwargs(cwd=tmp_path, env={})

    assert kwargs["creationflags"] == NO_WINDOW | NEW_PROCESS_GROUP


def test_taskkill_uses_no_window(monkeypatch: Any) -> None:
    _simulate_windows(monkeypatch)
    captured: dict[str, Any] = {}

    def fake_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        captured.update(kwargs)
        return subprocess.CompletedProcess(command, 0)

    class RunningProcess:
        pid = 12345

        @staticmethod
        def poll() -> None:
            return None

    monkeypatch.setattr(processes.subprocess, "run", fake_run)

    processes.kill_process_tree(RunningProcess())  # type: ignore[arg-type]

    assert captured["creationflags"] == NO_WINDOW


def test_profile_cli_run_uses_no_window(tmp_path: Path, monkeypatch: Any) -> None:
    _simulate_windows(monkeypatch)
    monkeypatch.setattr("utteran_gui.cli.platform.system", lambda: "Windows")
    _create_profile(tmp_path)
    captured: dict[str, Any] = {}

    class FakeProcess:
        returncode = 0

        def __init__(self, command: list[str], **kwargs: Any) -> None:
            self.args = command
            captured.update(kwargs)

        def communicate(self, timeout: float | None = None) -> tuple[str, str]:
            return "{}", ""

        # `cli.py` casts through `subprocess.Popen[str]` for typing, which
        # evaluates the subscript at runtime; replacing `subprocess.Popen`
        # module-wide means that subscript now targets this fake class.
        @classmethod
        def __class_getitem__(cls, _item: object) -> type[FakeProcess]:
            return cls

    # CliAdapter runs the profile CLI through Popen + communicate (not
    # subprocess.run) so a timeout can tree-kill any isolated device-probe
    # grandchild instead of leaking it - see AISTATE.md Phase 5l.
    monkeypatch.setattr("utteran_gui.cli.subprocess.Popen", FakeProcess)

    assert CliAdapter(tmp_path).run_json("cpu", ["devices", "--json"]) == {}
    assert captured["creationflags"] == NO_WINDOW


def test_profile_manifest_detects_current_and_stale_dependencies(tmp_path: Path) -> None:
    _create_profile(tmp_path)
    lock = tmp_path / "uv.lock"
    lock.write_text("version = 1\n", encoding="utf-8")
    cli = CliAdapter(tmp_path)

    missing = cli.profile_info("cpu")
    assert missing.compatible is False
    assert missing.compatibility_reason == "profile_manifest_missing"

    manifest = missing.path / ".utteran-profile.json"
    manifest.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "profile": "cpu",
                "lock_sha256": hashlib.sha256(lock.read_bytes()).hexdigest(),
                "extras": ["cpu", "japanese"],
                "venv_path": str(missing.path.resolve()),
            }
        ),
        encoding="utf-8",
    )
    assert cli.profile_info("cpu").compatible is True

    lock.write_text("version = 2\n", encoding="utf-8")
    changed = cli.profile_info("cpu")
    assert changed.compatible is False
    assert changed.compatibility_reason == "dependency_lock_changed"


def test_profile_manifest_detects_venv_move_without_disabling_profile(tmp_path: Path) -> None:
    original = tmp_path / "original"
    _create_profile(original)
    lock = original / "uv.lock"
    lock.write_text("lock", encoding="utf-8")
    cli = CliAdapter(original)
    info = cli.profile_info("cpu")
    (info.path / ".utteran-profile.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "profile": "cpu",
                "lock_sha256": hashlib.sha256(lock.read_bytes()).hexdigest(),
                "extras": ["cpu", "japanese"],
                "venv_path": str(info.path.resolve()),
            }
        ),
        encoding="utf-8",
    )
    moved = tmp_path / "moved"
    original.rename(moved)

    moved_info = CliAdapter(moved).profile_info("cpu")

    assert moved_info.exists is True
    assert moved_info.compatible is False
    assert moved_info.compatibility_reason == "profile_path_changed"


def test_hardware_powershell_probe_uses_no_window(monkeypatch: Any) -> None:
    _simulate_windows(monkeypatch)
    monkeypatch.setattr(hardware.platform, "system", lambda: "Windows")
    captured: dict[str, Any] = {}

    def fake_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        captured.update(kwargs)
        payload = json.dumps({"Name": "Intel Arc", "AdapterCompatibility": "Intel"})
        return subprocess.CompletedProcess(command, 0, stdout=payload, stderr="")

    monkeypatch.setattr(hardware.subprocess, "run", fake_run)

    assert hardware.detect_gpu().dominant_vendor == "intel"
    assert captured["creationflags"] == NO_WINDOW


def test_open_folder_uses_no_window(tmp_path: Path, monkeypatch: Any) -> None:
    app = create_app("session-secret", repo_root=tmp_path)
    client = TestClient(app, headers={SESSION_HEADER: "session-secret"})
    _simulate_windows(monkeypatch)
    captured: dict[str, Any] = {}

    def fake_popen(command: list[str], **kwargs: Any) -> object:
        captured.update(kwargs)
        return object()

    monkeypatch.setattr(api.subprocess, "Popen", fake_popen)

    response = client.post("/api/open-folder", json={"path": str(tmp_path)})

    assert response.status_code == 204
    assert captured["creationflags"] == NO_WINDOW


def test_non_windows_creation_kwargs_are_empty(monkeypatch: Any) -> None:
    monkeypatch.setattr(processes, "os", SimpleNamespace(name="posix"))

    assert processes.build_creation_kwargs() == {}
    assert processes.build_creation_kwargs(new_process_group=True) == {}


def test_uninstaller_command_deletes_only_the_saved_token(monkeypatch: Any) -> None:
    cleared: list[bool] = []

    class FakeTokenStore:
        @staticmethod
        def clear() -> None:
            cleared.append(True)

    monkeypatch.setattr(gui_app, "TokenStore", FakeTokenStore)
    monkeypatch.setattr(gui_app.sys, "argv", ["utteran-gui.exe", "--delete-keyring-token"])

    gui_app.main()

    assert cleared == [True]


@pytest.mark.skipif(os.name != "nt", reason="Windows process-tree cancellation regression")
def test_real_hidden_process_tree_can_still_be_cancelled(tmp_path: Path) -> None:
    process = subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", "Start-Sleep 60"],
        **processes.build_popen_kwargs(cwd=tmp_path, env=dict(os.environ)),
    )
    try:
        processes.kill_process_tree(process)
        process.wait(timeout=10)
    finally:
        if process.poll() is None:
            process.kill()

    assert process.poll() is not None


def test_supervisor_closes_windows_job_even_if_kill_or_wait_fails(monkeypatch: Any) -> None:
    monkeypatch.setattr(processes, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(processes, "_create_kill_on_close_job", lambda: 42)
    monkeypatch.setattr(processes, "_assign_process_to_job", lambda *_: None)
    handles: list[int] = []
    monkeypatch.setattr(processes, "_close_windows_handle", handles.append)
    monkeypatch.setattr(processes, "_end_windows_job", lambda *_: None)

    def kill(_process):
        raise OSError("synthetic kill failure")

    def wait(*, timeout):
        raise OSError("synthetic wait failure")

    process = SimpleNamespace(pid=42, poll=lambda: None, wait=wait)
    monkeypatch.setattr(processes.subprocess, "Popen", lambda *_, **__: process)
    monkeypatch.setattr(processes, "kill_process_tree", kill)
    supervisor = processes.ProcessSupervisor()
    assert supervisor.popen(["test"]) is process
    with pytest.raises(OSError, match="synthetic kill failure"):
        supervisor.shutdown()
    assert handles == [42]
    assert supervisor.active_pids() == (42,)


def _windows_supervisor(monkeypatch: Any) -> processes.ProcessSupervisor:
    monkeypatch.setattr(processes, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(processes, "_create_kill_on_close_job", lambda: 42)
    monkeypatch.setattr(processes, "_assign_process_to_job", lambda *_: None)
    # The direct worker is already gone and no descendant holds a standard pipe.
    gone = SimpleNamespace(pid=42, poll=lambda: 0, wait=lambda *, timeout: 0)
    monkeypatch.setattr(processes.subprocess, "Popen", lambda *_, **__: gone)
    supervisor = processes.ProcessSupervisor()
    supervisor.popen(["test"])
    return supervisor


def test_windows_job_end_failure_is_not_descendant_exit(monkeypatch: Any) -> None:
    # P2-1: a gone direct child plus a failed job end must not count as tree exit.
    supervisor = _windows_supervisor(monkeypatch)
    handles: list[int] = []
    monkeypatch.setattr(processes, "_close_windows_handle", handles.append)

    def still_active(_handle, _timeout):
        raise TimeoutError("synthetic: job processes still active")

    monkeypatch.setattr(processes, "_end_windows_job", still_active)
    with pytest.raises(processes.DescendantExitUnconfirmed):
        supervisor.shutdown()
    assert supervisor.descendants_confirmed is False
    assert handles == [42]  # the handle is still released


def test_windows_unassigned_child_is_not_proven_by_an_empty_job(monkeypatch: Any) -> None:
    # A child that never joined the job is not covered by its empty process count.
    monkeypatch.setattr(processes, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(processes, "_create_kill_on_close_job", lambda: 42)

    def assign(*_):
        raise OSError("synthetic attach failure")

    def wait(*, timeout):
        raise subprocess.TimeoutExpired(["test"], timeout)

    process = SimpleNamespace(pid=42, poll=lambda: None, wait=wait)
    monkeypatch.setattr(processes.subprocess, "Popen", lambda *_, **__: process)
    monkeypatch.setattr(processes, "_assign_process_to_job", assign)
    monkeypatch.setattr(processes, "kill_process_tree", lambda _: None)
    monkeypatch.setattr(processes, "_end_windows_job", lambda *_: None)
    monkeypatch.setattr(processes, "_close_windows_handle", lambda _: None)
    supervisor = processes.ProcessSupervisor()
    with pytest.raises(processes.ChildLaunchUnconfirmed):
        supervisor.popen(["test"])
    process.poll = lambda: 0  # later killed by the caller
    with pytest.raises(processes.DescendantExitUnconfirmed):
        supervisor.shutdown()
    assert supervisor.descendants_confirmed is False


def test_windows_close_failure_after_empty_job_is_reported(monkeypatch: Any) -> None:
    supervisor = _windows_supervisor(monkeypatch)
    monkeypatch.setattr(processes, "_end_windows_job", lambda *_: None)

    def close(_handle):
        raise OSError("synthetic CloseHandle failure")

    monkeypatch.setattr(processes, "_close_windows_handle", close)
    with pytest.raises(OSError, match="CloseHandle"):
        supervisor.shutdown()
    # The job was reported empty before the close: that remains the exit evidence.
    assert supervisor.descendants_confirmed is True


def test_windows_empty_job_confirms_descendants(monkeypatch: Any) -> None:
    supervisor = _windows_supervisor(monkeypatch)
    monkeypatch.setattr(processes, "_end_windows_job", lambda *_: None)
    monkeypatch.setattr(processes, "_close_windows_handle", lambda _: None)
    supervisor.shutdown()
    assert supervisor.descendants_confirmed is True


@pytest.mark.skipif(os.name == "nt", reason="POSIX process groups")
def test_process_group_gone_requires_an_empty_group(tmp_path: Path) -> None:
    kwargs = processes.build_popen_kwargs(cwd=tmp_path, env=dict(os.environ))
    marker = tmp_path / "descendant.pid"
    script = (
        "import subprocess, sys; "
        "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], "
        "stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); "
        f"open({str(marker)!r}, 'w').write(str(p.pid))"
    )
    leader = subprocess.Popen([sys.executable, "-c", script], **kwargs)
    leader.wait(timeout=10)
    try:
        assert processes.process_group_gone(leader) is False  # a descendant remains
    finally:
        os.kill(int(marker.read_text()), signal.SIGKILL)
    deadline = time.monotonic() + 5
    while not processes.process_group_gone(leader):
        assert time.monotonic() < deadline
        time.sleep(0.02)


def test_supervisor_keeps_unconfirmed_attachment_failure_tracked(monkeypatch: Any) -> None:
    monkeypatch.setattr(processes, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(processes, "_create_kill_on_close_job", lambda: 42)

    def assign(*_):
        raise OSError("synthetic attach failure")

    def wait(*, timeout):
        raise subprocess.TimeoutExpired(["test"], timeout)

    process = SimpleNamespace(pid=42, poll=lambda: None, wait=wait)
    monkeypatch.setattr(processes.subprocess, "Popen", lambda *_, **__: process)
    monkeypatch.setattr(processes, "_assign_process_to_job", assign)
    monkeypatch.setattr(processes, "kill_process_tree", lambda _: None)
    supervisor = processes.ProcessSupervisor()
    with pytest.raises(processes.ChildLaunchUnconfirmed) as error:
        supervisor.popen(["test"])
    assert error.value.process is process
    assert supervisor.active_pids() == (42,)


@pytest.mark.skipif(os.name != "nt", reason="Windows Job Object regression")
def test_supervisor_shutdown_terminates_a_real_child(tmp_path: Path) -> None:
    supervisor = processes.ProcessSupervisor()
    process = supervisor.popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        **processes.build_popen_kwargs(cwd=tmp_path, env=dict(os.environ)),
    )

    supervisor.shutdown()

    assert process.poll() is not None
    assert supervisor.active_pids() == ()
    # P2-1: the real TerminateJobObject/QueryInformationJobObject path proves the exit.
    assert supervisor.descendants_confirmed is True


def _windows_process_exited(pid: int) -> bool:
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    synchronize, query_limited = 0x00100000, 0x1000
    handle = kernel32.OpenProcess(synchronize | query_limited, False, pid)
    if not handle:
        return True  # No such process any more.
    try:
        return bool(kernel32.WaitForSingleObject(handle, 5000) == 0)  # WAIT_OBJECT_0
    finally:
        kernel32.CloseHandle(handle)


@pytest.mark.skipif(os.name != "nt", reason="Windows Job Object grandchild regression")
def test_supervisor_shutdown_terminates_a_real_grandchild(tmp_path: Path) -> None:
    # H2-C: the Job Object proof must cover a real grandchild, not only the direct child.
    pid_file = tmp_path / "grandchild.pid"
    script = (
        "import os, subprocess, sys, time\n"
        "from pathlib import Path\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"partial = Path({str(pid_file) + '.tmp'!r})\n"
        "partial.write_text(str(child.pid), encoding='ascii')\n"
        # Atomic publish: the test never sees an empty or partial PID file.
        f"os.replace(partial, {str(pid_file)!r})\n"
        "time.sleep(60)\n"
    )
    supervisor = processes.ProcessSupervisor()
    process = supervisor.popen(
        [sys.executable, "-c", script],
        **processes.build_popen_kwargs(cwd=tmp_path, env=dict(os.environ)),
    )
    deadline = time.monotonic() + 30
    while not pid_file.is_file() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert pid_file.is_file(), "grandchild did not start"
    grandchild = int(pid_file.read_text(encoding="ascii"))

    supervisor.shutdown()

    assert process.poll() is not None
    assert supervisor.descendants_confirmed is True
    assert _windows_process_exited(grandchild)


@pytest.mark.skipif(os.name != "nt", reason="Windows Job Object parent-death regression")
def test_supervisor_job_closes_after_forced_parent_exit(tmp_path: Path) -> None:
    pid_file = tmp_path / "child.pid"
    helper = tmp_path / "job_parent.py"
    helper.write_text(
        "\n".join(
            [
                "import os, sys, time",
                "from pathlib import Path",
                "from utteran_gui.processes import ProcessSupervisor, build_popen_kwargs",
                "supervisor = ProcessSupervisor()",
                "child = supervisor.popen([sys.executable, '-c', 'import time; time.sleep(60)'], "
                "**build_popen_kwargs(cwd=Path.cwd(), env=dict(os.environ)))",
                # Publish the PID atomically: a reader never sees a partial write.
                "staging = Path(sys.argv[1] + '.tmp')",
                "staging.write_text(str(child.pid), encoding='ascii')",
                "os.replace(staging, sys.argv[1])",
                "time.sleep(60)",
            ]
        ),
        encoding="utf-8",
    )
    parent = subprocess.Popen(
        [sys.executable, str(helper), str(pid_file)],
        cwd=Path(__file__).parents[1],
        env=dict(os.environ),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    child_pid = _wait_for_published_pid(pid_file, parent, timeout=10)

    parent.kill()
    parent.wait(timeout=10)
    deadline = time.monotonic() + 10
    while _process_exists(child_pid) and time.monotonic() < deadline:
        time.sleep(0.05)

    assert not _process_exists(child_pid)


def _wait_for_published_pid(
    path: Path, publisher: subprocess.Popen[bytes], *, timeout: float
) -> int:
    """Poll until ``path`` holds a complete positive PID (bounded, no fixed sleep).

    Existence alone is not enough: the old check raced the writer and parsed an
    empty file (``int('')``). Any non-integer content is treated as "not yet
    published", and a publisher that exits early fails immediately.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            text = path.read_text(encoding="ascii").strip()
        except (FileNotFoundError, PermissionError):
            text = ""
        if text.isdigit() and int(text) > 0:
            return int(text)
        if publisher.poll() is not None:
            pytest.fail(f"PID publisher exited early with code {publisher.returncode}")
        time.sleep(0.05)
    pytest.fail(f"no complete PID was published within {timeout} seconds")


def _process_exists(pid: int) -> bool:
    try:
        process = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError:
        return False
    return str(pid) in process.stdout
