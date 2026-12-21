"""#146 final P2 (S3-07): an output folder Git would see is refused before the job runs.

The export keeps its own final check (tests/test_exporters.py); this is the early notice at
resolution and submission, with fixed codes only and ignore files only read.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from test_b7_jobs import SESSION, Env, scope
from utteran_gui import output_git
from utteran_gui.job_admission import AdmissionError


def _git_init(folder: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=folder, check=True)


def test_folder_outside_any_checkout_needs_nothing(tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    assert output_git.check(str(out), "job", ["srt", "txt"]) is None


def test_unignored_checkout_folder_is_refused_and_ignored_one_accepted(tmp_path: Path) -> None:
    _git_init(tmp_path)
    out = tmp_path / "out"
    out.mkdir()
    assert output_git.check(str(out), "job", ["srt"]) == output_git.UNIGNORED
    (tmp_path / ".gitignore").write_text("/out/\n", encoding="utf-8")
    assert output_git.check(str(out), "job", ["srt", "vtt", "txt"]) is None


def test_every_requested_format_must_be_ignored(tmp_path: Path) -> None:
    """A narrow pattern that leaves one format visible refuses the folder (as in core)."""
    _git_init(tmp_path)
    (tmp_path / ".gitignore").write_text("*.txt\n*.vtt\n", encoding="utf-8")
    out = tmp_path / "out"
    out.mkdir()
    assert output_git.check(str(out), "job", ["txt", "vtt"]) is None
    assert output_git.check(str(out), "job", ["txt", "vtt", "srt"]) == output_git.UNIGNORED


def test_git_failures_are_unverified_never_accepted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _git_init(tmp_path)
    out = tmp_path / "out"
    out.mkdir()
    assert output_git.check(str(out), "job", []) == output_git.UNVERIFIED

    def missing(*_args: object, **_kwargs: object) -> None:
        raise FileNotFoundError("git")

    monkeypatch.setattr(output_git.subprocess, "run", missing)
    assert output_git.check(str(out), "job", ["srt"]) == output_git.UNVERIFIED

    def broken(args: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(args, 128, b"", b"")

    monkeypatch.setattr(output_git.subprocess, "run", broken)
    assert output_git.check(str(out), "job", ["srt"]) == output_git.UNVERIFIED


def test_inherited_git_variables_cannot_point_at_another_ignore_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work = tmp_path / "work"
    other = tmp_path / "other"
    for folder in (work, other):
        folder.mkdir()
        _git_init(folder)
    (other / ".gitignore").write_text("*\n", encoding="utf-8")
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(other))
    out = work / "out"
    out.mkdir()
    assert output_git.check(str(out), "job", ["srt"]) == output_git.UNIGNORED


def test_resolution_and_submission_refuse_an_unignored_output_folder(tmp_path: Path) -> None:
    env = Env(tmp_path, None)
    _git_init(tmp_path)
    session = env.session(env.file("a.wav"))
    with pytest.raises(AdmissionError) as refused:
        env.resolution(session)
    assert refused.value.status == 422
    assert [(i.path, i.code) for i in refused.value.issues] == [
        ("/files/0/output_dir", "output_dir_git_unignored")
    ]
    assert not (tmp_path / ".gitignore").exists()  # only read, never created or appended

    # The person changes the ignore rules (or the folder): the same request now passes.
    (tmp_path / ".gitignore").write_text("/out/\n", encoding="utf-8")
    token = env.resolution(session).token
    # Visible again before submission: the submission is refused too, nothing is queued.
    (tmp_path / ".gitignore").write_text("# none\n", encoding="utf-8")
    with pytest.raises(AdmissionError) as late:
        env.admission.submit(
            scope("/api/v1/jobs", env.key()), env.submit_body(session, token), session=SESSION
        )
    assert late.value.status == 422
    assert [i.code for i in late.value.issues] == ["output_dir_git_unignored"]
    assert env.count("operations") == 0

    (tmp_path / ".gitignore").write_text("/out/\n", encoding="utf-8")
    accepted = env.admission.submit(
        scope("/api/v1/jobs", env.key()), env.submit_body(session), session=SESSION
    )
    assert len(accepted.batch.jobs) == 1
