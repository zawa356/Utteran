"""Reveal server-selected diagnostic folders through the OS file manager."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from utteran_gui.logging_runtime import APP_LOG_BACKUPS, APP_LOG_MAX_BYTES, APP_LOG_NAME
from utteran_gui.processes import build_creation_kwargs
from utteran_gui.setup_trace import _chain_is_safe, _read_regular

_LOG_FILES = (
    APP_LOG_NAME,
    *(f"{APP_LOG_NAME}.{number}" for number in range(1, APP_LOG_BACKUPS + 1)),
)


@dataclass(frozen=True)
class JobLogLocation:
    file: str | None
    worker_recorded: bool


def find_job_log(root: Path, job_id: str, attempt_id: str | None) -> JobLogLocation:
    """Prefer a Worker result record; a dispatcher-only match is still locatable."""
    candidate = None
    encoded_job = job_id.encode("ascii")
    for name in _LOG_FILES:
        try:
            data = _read_regular(root / name, APP_LOG_MAX_BYTES)
        except OSError:
            continue
        if data is None:
            continue
        for raw in reversed(data.splitlines()):
            if len(raw) > 128 * 1024 or encoded_job not in raw:
                continue
            try:
                record = json.loads(raw)
            except (ValueError, RecursionError):
                continue
            if not isinstance(record, dict) or record.get("logger") != "utteran_gui.stage":
                continue
            event = record.get("message")
            fields = record.get("fields")
            if (
                event == ("worker_attempt_diagnostic" if attempt_id else "job_preflight_diagnostic")
                and isinstance(fields, dict)
                and fields.get("job_id") == job_id
                and fields.get("attempt_id") == attempt_id
            ):
                if attempt_id is None:
                    return JobLogLocation(name, False)
                if "worker_terminal" in fields:
                    return JobLogLocation(name, True)
                if candidate is None:
                    candidate = name
    return JobLogLocation(candidate, False)


def open_log_folder(root: Path) -> bool:
    """Do not resolve links supplied after the configured directory was selected."""
    if not root.is_absolute() or not _chain_is_safe(root) or not root.is_dir():
        return False
    program = (
        "explorer.exe" if os.name == "nt" else "open" if sys.platform == "darwin" else "xdg-open"
    )
    try:
        subprocess.Popen(
            [program, str(root)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **build_creation_kwargs(),
        )
    except OSError:
        return False
    return True
