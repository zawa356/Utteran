"""Only retained, correlatable records are offered through the log folder action."""

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from utteran_gui import log_locations
from utteran_gui.log_locations import (
    JobLogLocation,
    candidate_log_roots,
    find_job_log,
    locate_job_log,
    open_log_folder,
)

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


NOW = datetime(2026, 6, 1, tzinfo=UTC)


def _stamped(when: datetime, attempt: str | None = None) -> str:
    record = {"timestamp": when.isoformat(), "logger": "utteran_gui.stage", "message": "x"}
    if attempt:
        record.update(
            message="worker_attempt_diagnostic", fields={"job_id": JOB, "attempt_id": attempt}
        )
    return json.dumps(record) + "\n"


def _locate(candidates, started, retention=30, **kw):
    return locate_job_log(
        candidates, JOB, ATTEMPT, started_at=started, retention_days=retention, now=NOW, **kw
    )


def test_candidates_are_ordered_and_deduplicated(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    assert candidate_log_roots(a, data_logs=b, install_logs=a / ".." / "a") == [
        ("active", a),
        ("data_default", b),
    ]
    assert candidate_log_roots(None, data_logs=None, install_logs=b) == [("install_default", b)]


def test_match_in_active_root_is_found_and_other_root_is_flagged(tmp_path: Path) -> None:
    active, data = tmp_path / "active", tmp_path / "data"
    active.mkdir()
    data.mkdir()
    (data / "app.log").write_text(_line(ATTEMPT))
    cands = candidate_log_roots(active, data_logs=data, install_logs=None)
    result = _locate(cands, NOW)
    assert (result.reason, result.root, result.location.file) == (
        "log_in_other_location",
        data,
        "app.log",
    )
    (active / "app.log").write_text(_line(ATTEMPT))
    assert _locate(cands, NOW).reason == "found"
    assert _locate(cands, NOW).root == active


def test_no_match_reasons(tmp_path: Path) -> None:
    root = tmp_path / "logs"
    root.mkdir()
    cands = candidate_log_roots(root, data_logs=None, install_logs=None)
    start = NOW - timedelta(days=1)
    assert _locate(cands, start).reason == "unknown"  # nothing readable
    (root / "app.log").write_text(_stamped(NOW - timedelta(days=3)) + _stamped(NOW))
    assert _locate(cands, start).reason == "not_recorded"
    assert _locate(cands, NOW - timedelta(days=5)).reason == "expired"  # before oldest record
    assert _locate(cands, NOW - timedelta(days=40)).reason == "expired"  # past retention
    assert _locate(cands, None).reason == "unknown"
    (root / "app.log").write_text("not json\n")
    assert _locate(cands, start).reason == "unknown"  # no timestamps to compare


def test_oserror_is_retried_once(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "app.log").write_text(_line(ATTEMPT))
    real = log_locations._read_regular
    calls: list[str] = []
    pauses: list[float] = []

    def flaky(path, limit):
        calls.append(path.name)
        if len(calls) == 1:
            raise PermissionError
        return real(path, limit)

    monkeypatch.setattr(log_locations, "_read_regular", flaky)
    assert find_job_log(tmp_path, JOB, ATTEMPT, sleep=pauses.append) == JobLogLocation(
        "app.log", False
    )
    assert calls[:2] == ["app.log", "app.log"] and len(pauses) >= 1

    def always(path, limit):
        raise PermissionError

    monkeypatch.setattr(log_locations, "_read_regular", always)
    assert find_job_log(tmp_path, JOB, ATTEMPT, sleep=lambda _s: None) == JobLogLocation(
        None, False
    )


@pytest.mark.skipif(os.name == "nt", reason="Windows symlink creation requires privileges")
def test_linked_candidate_root_is_never_searched(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    (real / "app.log").write_text(_line(ATTEMPT))
    alias = tmp_path / "alias"
    alias.symlink_to(real, target_is_directory=True)
    cands = candidate_log_roots(None, data_logs=alias, install_logs=None)
    assert _locate(cands, NOW).location.file is None


def test_worker_record_in_another_root_outranks_dispatcher_only_match(tmp_path: Path) -> None:
    active, data = tmp_path / "active", tmp_path / "data"
    active.mkdir()
    data.mkdir()
    (active / "app.log").write_text(_line(ATTEMPT))  # dispatcher-only
    (data / "app.log").write_text(_line(ATTEMPT, worker=True))
    cands = candidate_log_roots(active, data_logs=data, install_logs=None)
    result = _locate(cands, NOW)
    assert (result.reason, result.root, result.location.worker_recorded) == (
        "log_in_other_location",
        data,
        True,
    )
    (data / "app.log").write_text("")
    fallback = _locate(cands, NOW)
    assert (fallback.reason, fallback.root, fallback.location.worker_recorded) == (
        "found",
        active,
        False,
    )


def test_reason_uses_only_the_active_roots_own_history(tmp_path: Path) -> None:
    # H2-C review: an old install-default folder must not make a rotated-away attempt
    # look "covered" (not_recorded) when the active folder only reaches back one day.
    active, install = tmp_path / "active", tmp_path / "install"
    active.mkdir()
    install.mkdir()
    (active / "app.log").write_text(_stamped(NOW - timedelta(days=1)))
    (install / "app.log").write_text(_stamped(NOW - timedelta(days=20)))
    cands = candidate_log_roots(active, data_logs=None, install_logs=install)
    assert _locate(cands, NOW - timedelta(days=3)).reason == "expired"


def test_unreadable_active_log_file_makes_the_reason_unknown(tmp_path: Path) -> None:
    root = tmp_path / "logs"
    root.mkdir()
    (root / "app.log").mkdir()  # exists but is not a readable regular file
    (root / "app.log.1").write_text(_stamped(NOW - timedelta(days=3)))
    cands = candidate_log_roots(root, data_logs=None, install_logs=None)
    assert _locate(cands, NOW - timedelta(days=1)).reason == "unknown"
