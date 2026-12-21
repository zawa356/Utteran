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


# #146 final P2 (privacy): every spelling of a (synthetic) Windows home is masked.
_WIN_HOME = "C:" + "\\" + "Users" + "\\" + "acct" + "name"
_WIN_SHORT = "C:" + "\\" + "Users" + "\\" + "ACCTNA~1"


def test_home_variants_cover_slashes_doubled_backslashes_and_the_short_form() -> None:
    variants = logging_runtime.home_variants(_WIN_HOME, _WIN_SHORT)
    assert _WIN_HOME in variants
    assert _WIN_HOME.replace("\\", "/") in variants
    assert _WIN_HOME.replace("\\", "\\\\") in variants
    assert _WIN_SHORT.replace("\\", "\\\\") in variants
    assert variants == sorted(variants, key=len, reverse=True)
    assert logging_runtime.home_variants("C:", None) == []


@pytest.mark.parametrize(
    "text",
    [
        _WIN_HOME + "\\AppData\\Local\\Temp\\x\\a.log",
        _WIN_HOME.replace("\\", "/") + "/AppData/a.log",
        _WIN_HOME.replace("\\", "\\\\") + "\\\\AppData\\\\a.log",
        _WIN_HOME.upper() + "\\AppData\\a.log",
        _WIN_SHORT + "\\AppData\\Local\\Temp\\a.log",
        "'" + _WIN_HOME + "'",
    ],
)
def test_mask_path_removes_each_spelling_and_keeps_the_rest(text: str) -> None:
    masked = logging_runtime.mask_path(
        f"cannot delete: {text} (retry)", _WIN_HOME, _WIN_SHORT, ignore_case=True
    )
    assert "acct" + "name" not in masked.lower() and "ACCTNA~1" not in masked
    assert masked.startswith("cannot delete: ") and masked.endswith(" (retry)")
    assert "~" in masked


def test_mask_path_masks_only_whole_components_and_keeps_case_on_posix() -> None:
    other = _WIN_HOME + "x\\a.log"
    assert logging_runtime.mask_path(other, _WIN_HOME, None, ignore_case=True) == other
    upper = _WIN_HOME.upper() + "\\a.log"
    assert logging_runtime.mask_path(upper, _WIN_HOME, None, ignore_case=False) == upper


def test_pywebview_profile_warning_with_doubled_backslashes_is_masked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The CUDA finding: pywebview logs ``str(OSError)``, which doubles each backslash."""
    import logging

    from utteran_gui.logging_runtime import _JsonFormatter

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: _WIN_HOME))
    monkeypatch.setattr(logging_runtime, "_short_path", lambda _home: None)
    target = _WIN_HOME + "\\AppData\\Local\\Temp\\utteran-webview-x\\EBWebView\\Default"
    error = OSError(32, "in use", target + "\\favorites_diagnostic.log")
    message = f"Failed to delete user data folder: {error}"
    assert "\\\\" in message  # the doubled form of the report
    record = logging.LogRecord("pywebview", logging.WARNING, __file__, 1, message, (), None)
    line = json.loads(_JsonFormatter().format(record))
    assert "acct" + "name" not in line["message"]
    assert "favorites_diagnostic.log" in line["message"] and "in use" in line["message"]
