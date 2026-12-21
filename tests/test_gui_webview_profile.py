"""#146 final P2 (privacy): the GUI window's own temporary WebView2 profile folder."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest

from utteran_gui import webview_profile


@pytest.fixture
def temp_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "temp"
    root.mkdir()
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(root))
    return root


def _profile(root: Path, name: str = webview_profile.PREFIX + "abc") -> Path:
    folder = root / name
    (folder / "EBWebView" / "Default").mkdir(parents=True)
    (folder / "EBWebView" / "Default" / "favorites_diagnostic.log").write_text("x")
    return folder


def test_create_is_windows_only(monkeypatch: pytest.MonkeyPatch, temp_root: Path) -> None:
    if os.name != "nt":
        assert webview_profile.create() is None
    expected = str(temp_root / (webview_profile.PREFIX + "1"))
    monkeypatch.setattr(tempfile, "mkdtemp", lambda prefix: expected)
    monkeypatch.setattr(webview_profile.os, "name", "nt")
    created = webview_profile.create()
    monkeypatch.undo()
    assert created is not None and created.name == webview_profile.PREFIX + "1"


def test_remove_deletes_exactly_the_window_profile(temp_root: Path) -> None:
    folder = _profile(temp_root)
    sibling = _profile(temp_root, webview_profile.PREFIX + "earlier")
    assert webview_profile.remove(folder, sleep=Mock()) is True
    assert not folder.exists()
    assert sibling.exists()  # an earlier session's leftover is never touched


def test_remove_refuses_a_folder_it_did_not_create(temp_root: Path, tmp_path: Path) -> None:
    foreign = _profile(temp_root, "user-data")
    elsewhere = _profile(tmp_path, webview_profile.PREFIX + "abc")
    assert webview_profile.remove(foreign, sleep=Mock()) is False
    assert webview_profile.remove(elsewhere, sleep=Mock()) is False
    assert foreign.exists() and elsewhere.exists()


def test_remove_retries_a_locked_file_then_reports(
    temp_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = _profile(temp_root)
    calls: list[Path] = []
    real = webview_profile.shutil.rmtree

    def flaky(path: Path) -> None:
        calls.append(path)
        if len(calls) < 3:
            raise PermissionError(32, "in use")
        real(path)

    monkeypatch.setattr(webview_profile.shutil, "rmtree", flaky)
    sleep = Mock()
    assert webview_profile.remove(folder, sleep=sleep) is True
    assert len(calls) == 3 and sleep.call_count == 2

    stuck = _profile(temp_root, webview_profile.PREFIX + "stuck")
    monkeypatch.setattr(
        webview_profile.shutil, "rmtree", Mock(side_effect=PermissionError(32, "in use"))
    )
    sleep = Mock()
    assert webview_profile.remove(stuck, attempts=4, sleep=sleep) is False
    assert sleep.call_count == 3 and stuck.exists()


def test_launcher_hands_the_profile_to_pywebview_and_removes_it_after_shutdown(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import utteran_gui.app as launcher

    order: list[str] = []
    window = SimpleNamespace()
    webview = SimpleNamespace(
        create_window=lambda _title, **_kw: window,
        start=Mock(side_effect=lambda *a, **k: order.append("start")),
    )
    server = SimpleNamespace(started=True, run=Mock(), should_exit=False)
    server_socket = Mock()
    server_socket.getsockname.return_value = ("127.0.0.1", 12345)
    server_socket.close.side_effect = lambda: order.append("socket_closed")
    monkeypatch.setitem(sys.modules, "webview", webview)
    monkeypatch.setitem(
        sys.modules, "uvicorn", SimpleNamespace(Config=Mock(), Server=lambda _: server)
    )
    thread = Mock()
    thread.is_alive.return_value = False
    monkeypatch.setattr(launcher, "threading", SimpleNamespace(Thread=Mock(return_value=thread)))
    monkeypatch.setenv("UTTERAN_DATA_ROOT", str(tmp_path / "data"))
    monkeypatch.setattr(launcher, "bind_loopback_socket", lambda: server_socket)
    monkeypatch.setattr(launcher, "project_root", lambda: tmp_path)
    monkeypatch.setattr(launcher, "set_windows_app_user_model_id", lambda: True)
    monkeypatch.setattr(
        launcher, "configure_gui_logging", lambda **_: SimpleNamespace(log_dir=tmp_path)
    )
    monkeypatch.setattr(launcher, "create_app", Mock())
    stages: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(launcher, "log_stage", lambda name, **kw: stages.append((name, kw)))
    profile = tmp_path / (webview_profile.PREFIX + "w")
    monkeypatch.setattr(webview_profile, "create", lambda: profile)

    def remove(folder: Path) -> bool:
        order.append("removed")
        assert folder == profile
        return False

    monkeypatch.setattr(webview_profile, "remove", remove)
    monkeypatch.setattr(sys, "argv", ["utteran-gui", "--legacy-ui"])
    monkeypatch.setenv("UTTERAN_GUI_CHILD_LOG_DIR", str(tmp_path))

    launcher.main()

    assert webview.start.call_args.kwargs["storage_path"] == str(profile)
    assert order == ["start", "socket_closed", "removed"]
    names = [name for name, _ in stages]
    assert "webview_profile_cleanup_incomplete" in names
    # The final shutdown stage stays last (the startup guard reads it as the end marker).
    assert names[-1] in {"gui_shutdown_complete", "gui_shutdown_incomplete"}
    assert all(str(profile) not in repr(kw) for _, kw in stages)
