"""#101: private, bounded diagnostics of B8 setup attempts (GUI process only).

Why: the setup executor drains and drops child output, the B4 smoke child disables logging
and reports one fixed code, and the public step reason groups many outcomes into
``smoke_failed``. Before this module a failed setup left only (step, fixed reason, exit code
in the private journal). This module keeps *what is needed to find the cause* and nothing
more, separate from every protocol:

- One JSON-lines file per operation under ``<data root>/logs/setup/`` (``setup_<id>.jsonl``),
  correlated by operation / attempt / step IDs. Never read by B9 diagnostics, SSE or sync.
- Levels: ``info`` (attempt/step start and end, durations, exit codes), ``warning``
  (long-running child), ``error`` (failure: step, original outcome, exit code, exception
  type, redacted message, error-marker lines) - always written; ``debug`` (redacted output
  tails) only with ``UTTERAN_SETUP_DEBUG=1``.
- Bounds: 16 KiB per line, 256 KiB per file (one ``.1`` rotation), 16 MiB / 400 files in
  total, 30 days. Pruned at start and every 64 writes. Symlinked / reparse-point roots and
  files are refused (no write, no read). POSIX: directory 0700, files 0600. Windows: the
  files inherit the data root's ACL (no extra ACL is set - documented, not claimed).
- Every string is redacted (``utteran_contracts.redaction``) before it is written; values
  read back are validated again by the report DTO. A write failure is counted and logged
  once to ``app.log`` (fixed text); it never fails, retries or changes the setup.

Like the rest of ``utteran_gui`` this module never imports core ``utteran``.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import stat
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from utteran_contracts.redaction import redact_lines, redact_text

LOGGER = logging.getLogger("utteran_gui.setup_diagnostics")

LOG_SUBDIR = "setup"
DEBUG_ENV = "UTTERAN_SETUP_DEBUG"
MAX_LINE = 16 * 1024
MAX_FILE_BYTES = 256 * 1024
MAX_TOTAL_BYTES = 16 * 1024 * 1024
MAX_FILES = 400
RETENTION_DAYS = 30
PRUNE_EVERY = 64
READ_LIMIT = 2 * MAX_FILE_BYTES + MAX_LINE
TEXT_LIMIT = 400
DETAIL_LIMIT = 1000
TAIL_BYTES = 16 * 1024
SUMMARY_LINES = 12
DEBUG_LINES = 64

_OPERATION = re.compile(r"^setup_[0-9a-f]{32}$")
_FILE = re.compile(r"^(setup_[0-9a-f]{32})(\.1)?\.jsonl$")
_DETAIL_KEYS = frozenset({"detail"})
_LEVELS = {
    "debug": logging.DEBUG,
    "info": logging.INFO,
    "warning": logging.WARNING,
    "error": logging.ERROR,
}
# Fixed scalar fields that may also go to app.log (no free text there).
_APP_LOG_FIELDS = (
    "operation_id",
    "attempt_id",
    "step_id",
    "step_kind",
    "outcome",
    "cause",
    "error_code",
    "reason_code",
    "child_outcome",
    "stage",
    "exit_code",
    "exception_type",
    "elapsed_ms",
)

# Mirrors the B4 smoke child (SmokeOutcome / SmokeStage); the GUI never imports core.
CHILD_OUTCOMES = frozenset(
    {
        "passed",
        "route_unverified",
        "route_mismatch",
        "compute_mismatch",
        "runtime_mismatch",
        "request_invalid",
        "profile_mismatch",
        "dev_root_invalid",
        "settings_unsupported",
        "recipe_unavailable",
        "profile_incompatible",
        "model_missing",
        "model_load_failed",
        "backend_unavailable",
        "out_of_memory",
        "inference_failed",
        "evidence_write_failed",
        "evidence_limit",
        "internal_error",
    }
)
SMOKE_STAGES = frozenset(
    {
        "request",
        "deployment",
        "precheck",
        "identity",
        "fixture",
        "evidence_pending",
        "asr_load",
        "asr_inference",
        "native_load",
        "native_inference",
        "runtime_check",
        "diarization_load",
        "diarization_inference",
        "compute_check",
        "evidence_final",
        "route_verify",
    }
)
EXECUTION_KEYS = frozenset(
    {
        "profile_id",
        "recipe_id",
        "engine",
        "variant",
        "device",
        "device_index",
        "compute_type",
        "model_id",
        "execution_path",
        "diarization",
        "diarization_device",
        "diarization_model",
        "vad",
        "word_timestamps",
        "observed_device",
        "observed_compute_type",
        "observed_encoder",
        "observed_decoder",
        "hardware_identity",
        "runtime_identity",
    }
)
CHILD_TRACE_NAME = "smoke-diagnostic.json"
CHILD_TRACE_LIMIT = 32 * 1024
_SAFE = re.compile(r"^[A-Za-z0-9._:/+-]{1,128}$")
_TYPE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]{0,127}$")
_ISSUE = re.compile(r"^[a-z_]{1,32}:[a-z0-9_]{1,63}$")
_MARKERS = (
    "error",
    "failed",
    "failure",
    "exception",
    "traceback",
    "fatal",
    "denied",
    "not found",
    "cannot",
    "could not",
    "unable",
    "invalid",
    "missing",
    "timeout",
    "timed out",
    "refused",
    "vulkan",
    "openvino",
    "cuda",
    "dll",
    "exit code",
    "errorrecord",
    "out of memory",
)


def debug_enabled(environ: Mapping[str, str] | None = None) -> bool:
    value = (os.environ if environ is None else environ).get(DEBUG_ENV, "")
    return value.strip().casefold() in {"1", "true", "yes", "on"}


def now_iso(clock: Callable[[], datetime] | None = None) -> str:
    return (clock or (lambda: datetime.now(UTC)))().isoformat(timespec="milliseconds")


# --------------------------------------------------------------------------- output tail


class OutputTail:
    """The last ``limit`` bytes of one pipe (memory bounded; the rest is counted only)."""

    def __init__(self, limit: int = TAIL_BYTES) -> None:
        self.limit = limit
        self.total = 0
        self._buffer = bytearray()

    def feed(self, chunk: bytes) -> None:
        self.total += len(chunk)
        if len(chunk) >= self.limit:
            self._buffer[:] = chunk[-self.limit :]
            return
        self._buffer.extend(chunk)
        if len(self._buffer) > self.limit:
            del self._buffer[: len(self._buffer) - self.limit]

    @property
    def truncated(self) -> bool:
        return self.total > len(self._buffer)

    def lines(self) -> list[str]:
        data = bytes(self._buffer)
        if self.truncated:
            # Drop the (possibly partial, possibly split UTF-8) first line; one very long
            # line is kept as its (bounded) end instead.
            cut = data.find(b"\n")
            if 0 <= cut < len(data) - 1:
                data = data[cut + 1 :]
        text = data.decode("utf-8", errors="replace").replace("\r\n", "\n")
        # Progress bars rewrite one line with "\r": keep only the last state of each line.
        return [line.rsplit("\r", 1)[-1] for line in text.split("\n") if line.strip()]


def summarize_output(
    tails: Iterable[OutputTail | None], *, private_values: Iterable[str] = ()
) -> tuple[list[str], list[str], dict[str, int]]:
    """(error-marker summary, debug tail, byte counts) of the given pipes, redacted."""
    from utteran_gui.security import mask_secrets

    values = tuple(private_values)
    lines: list[str] = []
    counts: dict[str, int] = {}
    for name, tail in zip(("stdout", "stderr"), tails, strict=False):
        if tail is None:
            continue
        counts[f"{name}_bytes"] = tail.total
        # Registered secrets (the HF token) are masked on the whole text first, so a value
        # split across read chunks is still found; then values split across two lines.
        lines.extend(_mask_split([mask_secrets(line) for line in tail.lines()]))
    marked = [line for line in lines if any(word in line.casefold() for word in _MARKERS)]
    summary = redact_lines(marked, private_values=values, max_lines=SUMMARY_LINES)
    debug = redact_lines(lines, private_values=values, max_lines=DEBUG_LINES)
    return summary, debug, counts


_TOKEN_JOIN = re.compile(r"hf_[A-Za-z0-9_-]{4,}")
# After per-line masking, the end of a line can still hold the start of a token ("hf_" plus
# up to 3 characters is not token-shaped yet), or a masked token whose rest wrapped over.
_TOKEN_START_AT_END = re.compile(r"hf_[A-Za-z0-9_-]{0,3}$")
_MASKED_AT_END = re.compile(r"hf_\*{4}$")
# The wrapped rest of a token: an unbroken run with at least one digit (a word does not).
_TOKEN_REST_AT_START = re.compile(r"^(?=[A-Za-z_-]*[0-9])[A-Za-z0-9_-]{12,}")


def _mask_split(lines: list[str]) -> list[str]:
    """Hide both halves of a token-shaped value broken over a line end (wrapping, \\r\\n).

    ``lines`` are already masked one by one. A pair is hidden when joining it reveals a
    registered secret or one more token-shaped value, or when a line ends in a token start.
    """
    from utteran_gui.security import mask_secrets

    out = list(lines)
    for index in range(len(lines) - 1):
        first, second = lines[index], lines[index + 1]
        joined = first + second
        if (
            mask_secrets(joined) != mask_secrets(first) + mask_secrets(second)
            or len(_TOKEN_JOIN.findall(joined))
            > len(_TOKEN_JOIN.findall(first)) + len(_TOKEN_JOIN.findall(second))
            or _TOKEN_START_AT_END.search(first)
            or (_MASKED_AT_END.search(first) and _TOKEN_REST_AT_START.search(second))
        ):
            out[index] = out[index + 1] = "<redacted line>"
    return out


# --------------------------------------------------------------------------- child trace


def read_child_trace(work_dir: Path) -> dict[str, Any] | None:
    """Read and validate the B4 smoke child's private record (after the child exited)."""
    path = work_dir / CHILD_TRACE_NAME
    try:
        info = os.lstat(path)
        if not stat.S_ISREG(info.st_mode) or info.st_size > CHILD_TRACE_LIMIT:
            return None
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        descriptor = os.open(path, flags)
        with os.fdopen(descriptor, "rb") as handle:
            data = handle.read(CHILD_TRACE_LIMIT + 1)
    except OSError:
        return None
    return parse_child_trace(data)


def parse_child_trace(data: bytes) -> dict[str, Any] | None:
    if len(data) > CHILD_TRACE_LIMIT:
        return None
    try:
        raw = json.loads(data.decode("utf-8"))
    except (UnicodeError, ValueError):
        return None
    if not isinstance(raw, dict) or raw.get("schema_version") != 1:
        return None
    outcome = raw.get("outcome")
    result: dict[str, Any] = {
        "child_outcome": outcome_code(outcome),
        "evidence": raw.get("evidence")
        if raw.get("evidence") in {"none", "recorded", "invalidated"}
        else None,
        "stage": raw.get("stage") if raw.get("stage") in SMOKE_STAGES else None,
        "elapsed_ms": _ms(raw.get("elapsed_ms")),
    }
    stages = []
    raw_stages = raw.get("stages")
    for item in raw_stages if isinstance(raw_stages, list) else []:
        if (
            isinstance(item, dict)
            and item.get("name") in SMOKE_STAGES
            and item.get("status") in {"ok", "failed"}
            and _ms(item.get("ms")) is not None
        ):
            stages.append(
                {"name": item["name"], "status": item["status"], "duration_ms": _ms(item["ms"])}
            )
    result["stages"] = stages[:32]
    exception = raw.get("exception")
    if isinstance(exception, dict):
        raw_types = exception.get("types")
        types = raw_types if isinstance(raw_types, list) else []
        result["exception_types"] = [t for t in types if isinstance(t, str) and _TYPE.fullmatch(t)][
            :4
        ]
        detail = exception.get("detail")
        result["detail"] = (
            redact_text(detail, limit=DETAIL_LIMIT) or None if isinstance(detail, str) else None
        )
    raw_issues = raw.get("issues")
    issues = raw_issues if isinstance(raw_issues, list) else []
    result["issues"] = [i for i in issues if isinstance(i, str) and _ISSUE.fullmatch(i)][:16]
    execution = raw.get("execution")
    if isinstance(execution, dict):
        result["execution"] = clean_execution(execution)
    return result


def clean_execution(values: Mapping[str, Any]) -> dict[str, Any]:
    clean: dict[str, Any] = {}
    for key, value in values.items():
        if key not in EXECUTION_KEYS:
            continue
        allowed = (
            isinstance(value, bool)
            or value is None
            or (isinstance(value, int) and key == "device_index" and 0 <= value <= 64)
            or (isinstance(value, str) and _SAFE.fullmatch(value) is not None)
        )
        if allowed:
            clean[key] = value
    return clean


def outcome_code(value: object) -> str | None:
    if value is None:
        return None
    return value if isinstance(value, str) and value in CHILD_OUTCOMES else "unrecognized"


def _ms(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return min(value, 10**12)


# --------------------------------------------------------------------------- the log


def _is_link(path: Path) -> bool:
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return False
    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & reparse)


@dataclass
class ReadResult:
    records: list[dict[str, Any]]
    state: str  # available | missing | partial | unavailable | disabled
    invalid: int = 0


@dataclass
class SetupLog:
    """Writer and reader of the private setup diagnostics (one instance per runtime)."""

    root: Path | None
    debug: bool = field(default_factory=debug_enabled)
    clock: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))
    max_file_bytes: int = MAX_FILE_BYTES
    max_total_bytes: int = MAX_TOTAL_BYTES
    max_files: int = MAX_FILES
    retention_days: int = RETENTION_DAYS
    write_failures: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _writes: int = 0
    _warned: bool = False
    _ready: bool = False

    @classmethod
    def for_data_root(cls, logs: Path, **kwargs: Any) -> SetupLog:
        return cls(logs / LOG_SUBDIR, **kwargs)

    @staticmethod
    def relative_file(operation_id: str) -> str:
        return f"logs/{LOG_SUBDIR}/{operation_id}.jsonl"

    # ------------------------------------------------------------------ write

    def _directory(self) -> Path | None:
        root = self.root
        if root is None:
            return None
        if self._ready:
            return root if not _is_link(root) else None
        try:
            if _is_link(root) or (root.parent.exists() and _is_link(root.parent)):
                return None
            root.mkdir(mode=0o700, parents=True, exist_ok=True)
            if _is_link(root) or not root.is_dir():
                return None
            with contextlib.suppress(OSError):
                os.chmod(root, 0o700)
        except OSError:
            return None
        self._ready = True
        self._prune(root)
        return root

    def write(self, operation_id: str, level: str, event: str, **fields: Any) -> None:
        """Append one record. Never raises; a failure is counted (and logged once)."""
        if level == "debug" and not self.debug:
            return
        if not _OPERATION.fullmatch(operation_id) or level not in _LEVELS:
            return
        record: dict[str, Any] = {
            "v": 1,
            "ts": now_iso(self.clock),
            "level": level,
            "event": redact_text(event, limit=64),
            "operation_id": operation_id,
        }
        for key, value in fields.items():
            if value is not None:
                record[key] = _clean(value, DETAIL_LIMIT if key in _DETAIL_KEYS else TEXT_LIMIT)
        self._mirror(level, record)
        try:
            line = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
            if len(line.encode("utf-8")) > MAX_LINE:
                trimmed = {k: record[k] for k in ("v", "ts", "level", "event", "operation_id")}
                trimmed.update(
                    {k: record[k] for k in _APP_LOG_FIELDS if k in record and k in fields}
                )
                trimmed["truncated"] = True
                line = json.dumps(trimmed, ensure_ascii=False, separators=(",", ":"))
            data = (line + "\n").encode("utf-8")
        except (TypeError, ValueError):
            self._failed("encode")
            return
        with self._lock:
            try:
                directory = self._directory()
                if directory is None:
                    raise OSError("setup diagnostics directory unavailable")
                path = directory / f"{operation_id}.jsonl"
                if _is_link(path):
                    raise OSError("refusing a linked diagnostics file")
                with contextlib.suppress(FileNotFoundError):
                    if os.lstat(path).st_size + len(data) > self.max_file_bytes:
                        os.replace(path, directory / f"{operation_id}.1.jsonl")
                flags = (
                    os.O_WRONLY
                    | os.O_APPEND
                    | os.O_CREAT
                    | getattr(os, "O_NOFOLLOW", 0)
                    | getattr(os, "O_BINARY", 0)
                )
                descriptor = os.open(path, flags, 0o600)
                try:
                    os.write(descriptor, data)
                finally:
                    os.close(descriptor)
                self._writes += 1
                if self._writes % PRUNE_EVERY == 0:
                    self._prune(directory)
            except OSError as exc:
                self._failed(type(exc).__name__)

    def _failed(self, kind: str) -> None:
        self.write_failures += 1
        if not self._warned:
            self._warned = True
            LOGGER.warning("setup diagnostics could not be written (%s)", kind)

    @staticmethod
    def _mirror(level: str, record: Mapping[str, Any]) -> None:
        # app.log gets warnings/errors with fixed scalar fields only (no detail/tails).
        if _LEVELS[level] < logging.WARNING:
            return
        fields = {
            key: record[key]
            for key in _APP_LOG_FIELDS
            if isinstance(record.get(key), (str, int)) and not isinstance(record.get(key), bool)
        }
        with contextlib.suppress(Exception):
            LOGGER.log(
                _LEVELS[level], "setup %s", record.get("event"), extra={"gui_fields": fields}
            )

    def _prune(self, directory: Path) -> None:
        with contextlib.suppress(OSError):
            cutoff = (self.clock() - timedelta(days=self.retention_days)).timestamp()
            entries: list[tuple[float, int, Path]] = []
            for entry in os.scandir(directory):
                if not _FILE.fullmatch(entry.name) or entry.is_symlink():
                    continue
                info = entry.stat(follow_symlinks=False)
                if not stat.S_ISREG(info.st_mode):
                    continue
                if info.st_mtime < cutoff:
                    with contextlib.suppress(OSError):
                        os.unlink(entry.path)
                    continue
                entries.append((info.st_mtime, info.st_size, Path(entry.path)))
            entries.sort()
            total = sum(size for _, size, _ in entries)
            while entries and (total > self.max_total_bytes or len(entries) > self.max_files):
                _, size, path = entries.pop(0)
                with contextlib.suppress(OSError):
                    os.unlink(path)
                total -= size

    # ------------------------------------------------------------------ read

    def read(self, operation_id: str) -> ReadResult:
        if self.root is None:
            return ReadResult([], "disabled")
        if not _OPERATION.fullmatch(operation_id):
            return ReadResult([], "missing")
        records: list[dict[str, Any]] = []
        invalid = 0
        found = False
        with self._lock:
            try:
                if _is_link(self.root):
                    return ReadResult([], "unavailable")
                # A root (or a parent) that exists but is not a directory cannot hold the
                # log: "unavailable", the same on every platform (Windows reports ENOENT).
                blocked = next((p for p in (self.root, *self.root.parents) if p.exists()), None)
                if blocked is not None and not blocked.is_dir():
                    return ReadResult([], "unavailable")
                for name in (f"{operation_id}.1.jsonl", f"{operation_id}.jsonl"):
                    path = self.root / name
                    try:
                        info = os.lstat(path)
                    except FileNotFoundError:
                        continue
                    if not stat.S_ISREG(info.st_mode):
                        return ReadResult([], "unavailable")
                    found = True
                    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
                    descriptor = os.open(path, flags)
                    with os.fdopen(descriptor, "rb") as handle:
                        data = handle.read(READ_LIMIT)
                    for raw in data.split(b"\n"):
                        if not raw.strip():
                            continue
                        try:
                            item = json.loads(raw.decode("utf-8"))
                        except (UnicodeError, ValueError):
                            invalid += 1
                            continue
                        if (
                            isinstance(item, dict)
                            and item.get("v") == 1
                            and item.get("operation_id") == operation_id
                        ):
                            records.append(item)
                        else:
                            invalid += 1
            except OSError:
                return ReadResult(records, "unavailable", invalid)
        if not found:
            return ReadResult([], "missing")
        return ReadResult(records, "partial" if invalid else "available", invalid)


def _clean(value: Any, limit: int, depth: int = 0) -> Any:
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return round(value, 3)
    if isinstance(value, str):
        return redact_text(value, limit=limit)
    if depth >= 3:
        return None
    if isinstance(value, Mapping):
        return {
            redact_text(k, limit=64): _clean(v, limit, depth + 1)
            for k, v in list(value.items())[:64]
        }
    if isinstance(value, (list, tuple)):
        return [_clean(v, limit, depth + 1) for v in list(value)[:64]]
    return redact_text(value, limit=limit)


class Stopwatch:
    def __init__(self) -> None:
        self.started = time.monotonic()
        self.started_at = datetime.now(UTC)

    def ms(self) -> int:
        return int((time.monotonic() - self.started) * 1000)
