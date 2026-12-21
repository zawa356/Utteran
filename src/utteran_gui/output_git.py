"""Early notice for output folders inside a Git checkout (#146 final P2, S3-07).

Core refuses, at export time, to write transcripts into a Git checkout unless ``.gitignore``
excludes them (``utteran.exporters._ensure_git_ignored_output``). That final check stays and
is authoritative. This module asks Git the *same* question when a job is resolved and
submitted, so the person learns the cause and what to change before the job runs, instead
of a generic failure after transcription.

It only reads: it never changes, creates or appends to an ignore file, never runs Git with
inherited variables that would point it at another repository, and returns fixed codes only
(no path, no Git output).
"""

from __future__ import annotations

import subprocess
from collections.abc import Iterable
from pathlib import Path

from utteran_gui.reexport_files import _git_environment

#: Same probe file name as core's export check, inside the job's own output folder.
PROBE_NAME = "private-transcript"
TIMEOUT_SECONDS = 10.0
UNIGNORED = "output_dir_git_unignored"
UNVERIFIED = "output_dir_git_unverified"


def check(output_dir: str, job_folder: str, extensions: Iterable[str]) -> str | None:
    """``None`` when the folder is outside any checkout or every file is ignored; else a code.

    ``job_folder`` is the per-job directory name created below ``output_dir``; every probe
    ``<output_dir>/<job_folder>/private-transcript.<ext>`` must be ignored, as in core.
    """
    try:
        resolved = Path(output_dir).resolve()
        repository = next(
            (parent for parent in (resolved, *resolved.parents) if (parent / ".git").exists()),
            None,
        )
    except OSError:
        return UNVERIFIED
    if repository is None:
        return None
    probes = [
        (resolved / job_folder / f"{PROBE_NAME}.{extension}").relative_to(repository).as_posix()
        for extension in dict.fromkeys(extensions)
    ]
    if not probes:
        return UNVERIFIED
    for probe in probes:
        try:
            result = subprocess.run(
                ["git", "check-ignore", "--no-index", "--quiet", "--", probe],
                cwd=repository,
                env=_git_environment(),
                check=False,
                capture_output=True,
                timeout=TIMEOUT_SECONDS,
            )
        except (OSError, subprocess.SubprocessError):
            return UNVERIFIED
        if result.returncode == 1:
            return UNIGNORED
        if result.returncode != 0:
            return UNVERIFIED
    return None
