"""Only retained, correlatable records are offered through the log folder action."""

import json
import os
from pathlib import Path

import pytest

from utteran_gui.log_locations import JobLogLocation, find_job_log, open_log_folder

JOB = "job_" + "a" * 32
ATTEMPT = "att_" + "a" * 32
OTHER = "att_" + "b" * 32


def _line(attempt: str | None, *, logger: str = "utteran_gui.stage", worker: bool = False) -> str:
    fields = {"job_id": JOB, "attempt_id": attempt}
    if worker:
        fields["worker_terminal"] = "unknown"
    return (
        json.dumps(
            {
                "logger": logger,
                "message": "worker_attempt_diagnostic" if attempt else "job_preflight_diagnostic",
                "fields": fields,
            }
        )
        + "\n"
    )


def test_only_matching_job_attempt_and_fixed_rotations_are_found(tmp_path: Path) -> None:
    current = tmp_path / "app.log"
    current.write_text(
        _line(OTHER) + _line(None) + _line(ATTEMPT, logger="unrelated") + _line(ATTEMPT)
    )
    rotated = tmp_path / "app.log.2"
    rotated.write_text("corrupt\n" + _line(ATTEMPT, worker=True))
    assert find_job_log(tmp_path, JOB, ATTEMPT) == JobLogLocation("app.log.2", True)
    assert find_job_log(tmp_path, JOB, OTHER) == JobLogLocation("app.log", False)
    assert find_job_log(tmp_path, JOB, None) == JobLogLocation("app.log", False)
    rotated.rename(tmp_path / "app.log.6")
    assert find_job_log(tmp_path, JOB, ATTEMPT) == JobLogLocation("app.log", False)


@pytest.mark.skipif(os.name == "nt", reason="Windows symlink creation requires privileges")
def test_linked_file_and_directory_cannot_be_opened(tmp_path: Path, monkeypatch) -> None:
    logs = tmp_path / "logs"
    logs.mkdir()
    elsewhere = tmp_path / "other"
    elsewhere.mkdir()
    path = elsewhere / "app.log"
    path.write_text(_line(ATTEMPT))
    (logs / "app.log").symlink_to(path)
    assert find_job_log(logs, JOB, ATTEMPT) == JobLogLocation(None, False)
    alias = tmp_path / "alias"
    alias.symlink_to(elsewhere, target_is_directory=True)
    assert find_job_log(alias, JOB, ATTEMPT) == JobLogLocation(None, False)
    monkeypatch.setattr(
        "utteran_gui.log_locations.subprocess.Popen",
        lambda *_a, **_kw: pytest.fail("opened a link"),
    )
    assert not open_log_folder(alias)
