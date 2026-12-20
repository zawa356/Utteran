"""Reveal server-selected diagnostic folders through the OS file manager."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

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


RootTag = Literal["active", "data_default", "install_default"]
LogReason = Literal["found", "log_in_other_location", "expired", "not_recorded", "unknown"]
_RETRY_PAUSE_SECONDS = 0.05


@dataclass(frozen=True)
class JobLogResult:
    root: Path | None
    location: JobLogLocation
    reason: LogReason


@dataclass(frozen=True)
class _Scan:
    location: JobLogLocation
    readable: bool
    oldest: datetime | None
    unreadable: bool = False  # a log file exists but could not be read


def candidate_log_roots(
    active: Path | None, *, data_logs: Path | None, install_logs: Path | None
) -> list[tuple[RootTag, Path]]:
    """Server-computed roots in search order; resolve-equal duplicates are dropped."""
    result: list[tuple[RootTag, Path]] = []
    seen: set[Path] = set()
    ordered: tuple[tuple[RootTag, Path | None], ...] = (
        ("active", active),
        ("data_default", data_logs),
        ("install_default", install_logs),
    )
    for tag, root in ordered:
        if root is None:
            continue
        try:
            key = root.resolve()
        except (OSError, RuntimeError):
            continue
        if key in seen:
            continue
        seen.add(key)
        result.append((tag, root))
    return result


def _timestamp(raw: bytes) -> datetime | None:
    try:
        record = json.loads(raw)
        value = record.get("timestamp") if isinstance(record, dict) else None
        parsed = datetime.fromisoformat(value) if isinstance(value, str) else None
    except (ValueError, RecursionError):
        return None
    return parsed if parsed is not None and parsed.tzinfo is not None else None


def _read_with_retry(path: Path, sleep: Callable[[float], None]) -> bytes | None:
    """A Windows rotation can briefly make a file unreadable; retry once, cheaply."""
    for attempt in range(2):
        try:
            return _read_regular(path, APP_LOG_MAX_BYTES)
        except OSError:
            if attempt == 0:
                sleep(_RETRY_PAUSE_SECONDS)
    return None


def _scan_root(
    root: Path, job_id: str, attempt_id: str | None, sleep: Callable[[float], None]
) -> _Scan:
    candidate = None
    readable = unreadable = False
    oldest: datetime | None = None
    encoded_job = job_id.encode("ascii")
    for name in _LOG_FILES:
        data = _read_with_retry(root / name, sleep)
        if data is None:
            unreadable = unreadable or os.path.lexists(root / name)
            continue
        readable = True
        lines = data.splitlines()
        for raw in lines:
            if len(raw) > 128 * 1024:
                continue
            stamp = _timestamp(raw)
            if stamp is not None:
                if oldest is None or stamp < oldest:
                    oldest = stamp
                break
        for raw in reversed(lines):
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
                    return _Scan(JobLogLocation(name, False), True, oldest)
                if "worker_terminal" in fields:
                    return _Scan(JobLogLocation(name, True), True, oldest)
                if candidate is None:
                    candidate = name
    return _Scan(JobLogLocation(candidate, False), readable, oldest, unreadable)


def find_job_log(
    root: Path,
    job_id: str,
    attempt_id: str | None,
    *,
    sleep: Callable[[float], None] = time.sleep,
) -> JobLogLocation:
    """Prefer a Worker result record; a dispatcher-only match is still locatable."""
    return _scan_root(root, job_id, attempt_id, sleep).location


def locate_job_log(
    candidates: list[tuple[RootTag, Path]],
    job_id: str,
    attempt_id: str | None,
    *,
    started_at: datetime | None,
    retention_days: int,
    now: datetime | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> JobLogResult:
    """Search the active root first, then the other server-computed defaults."""
    none = JobLogLocation(None, False)
    fallback: JobLogResult | None = None
    active: _Scan | None = None
    for tag, root in candidates:
        scan = _scan_root(root, job_id, attempt_id, sleep)
        if tag == "active":
            active = scan
        if scan.location.file is not None:
            hit = JobLogResult(
                root, scan.location, "found" if tag == "active" else "log_in_other_location"
            )
            # A Worker result record outranks a dispatcher-only match in an earlier root.
            if scan.location.worker_recorded or attempt_id is None:
                return hit
            fallback = fallback or hit
    if fallback is not None:
        return fallback
    # The reason is judged from the active folder's own evidence only: another folder's
    # history says nothing about what this folder kept or rotated away.
    if started_at is None or started_at.tzinfo is None or active is None or active.unreadable:
        return JobLogResult(None, none, "unknown")
    if active.oldest is not None:
        if started_at < active.oldest:
            return JobLogResult(None, none, "expired")
        return JobLogResult(None, none, "not_recorded")
    cutoff = (now or datetime.now(UTC)) - timedelta(days=retention_days)
    if not active.readable and started_at < cutoff:
        return JobLogResult(None, none, "expired")  # nothing kept and past retention
    return JobLogResult(None, none, "unknown")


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
