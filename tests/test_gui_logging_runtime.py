from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from utteran_gui import logging_runtime


def _settings(log_dir: Path | None = None) -> logging_runtime.GuiLoggingSettings:
    return logging_runtime.GuiLoggingSettings(log_dir, False, 30, 100, 100)


def test_packaged_gui_defaults_logs_outside_the_install_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    user_logs = tmp_path / "user-logs"
    monkeypatch.setattr("utteran_paths.user_log_dir", lambda _name: str(user_logs))
    monkeypatch.setattr(logging_runtime, "_writable", lambda _path: True)

    selected, fell_back = logging_runtime.resolve_gui_log_dir(
        _settings(), install_dir=tmp_path / "install", packaged=True
    )

    assert selected == user_logs.resolve()
    assert fell_back is False


def test_explicit_log_directory_still_wins_for_packaged_gui(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configured = tmp_path / "configured"
    monkeypatch.setattr(logging_runtime, "_writable", lambda _path: True)

    selected, fell_back = logging_runtime.resolve_gui_log_dir(
        _settings(configured), install_dir=tmp_path / "install", packaged=True
    )

    assert selected == configured.resolve()
    assert fell_back is False


def test_third_party_log_records_do_not_keep_the_home_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#146 P2: e.g. a pywebview shutdown warning naming a file below the user's profile."""
    import logging

    from utteran_gui.logging_runtime import _JsonFormatter

    home = tmp_path / ("acct" + "name")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    formatter = _JsonFormatter()

    def line(logger: str, message: str) -> dict[str, Any]:
        record = logging.LogRecord(logger, logging.WARNING, __file__, 1, message, (), None)
        return json.loads(formatter.format(record))

    third = line("pywebview", f"closing failed for {home}/AppData/x.dat; retry later")
    assert str(home) not in third["message"]
    assert third["message"] == "closing failed for ~/AppData/x.dat; retry later"
    other = line("uvicorn.error", f"no file {str(home).replace('/', chr(92))}{chr(92)}a.txt")
    assert str(home) not in other["message"] and "~" in other["message"]
    own = line("utteran_gui.stage", f"data root {home}")
    assert own["message"] == f"data root {home}"
