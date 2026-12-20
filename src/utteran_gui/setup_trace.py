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
from collections import OrderedDict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, get_args

from pydantic import TypeAdapter, ValidationError

from utteran_contracts.diagnostics import Diagnostic
from utteran_contracts.redaction import redact_identifier, redact_lines, redact_text
from utteran_contracts.setup import (
    SETUP_MODELS,
    EvidenceKind,
    SetupErrorCode,
    StepKind,
    StepReason,
    StepStatus,
)
from utteran_contracts.setup_report import FailureCause

LOGGER = logging.getLogger("utteran_gui.setup_diagnostics")

# Checked by tools/check_runtime_origin.py before a Windows re-run (#101/#102; 3 = private
# whisper.cpp staging fix, PR #102 2026-12-01; 5 = H2-C stage_outcome/diarization_device kinds).
DIAGNOSTICS_REVISION = 5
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
# Plan/catalog identifiers: kept verbatim or dropped, never free-text redacted (#101/#102).
_IDENTIFIER_KEYS = frozenset({"target", "recipe_id", "model_ref", "engine"})
# The only values exempt from the 40+ character ``<long>`` rule: the fixed setup catalog
# (model ref, model id, repository id; drift-tested against the core catalog). An unknown
# long value is dropped, never kept (#102 review P2).
_KNOWN_IDENTIFIERS = frozenset(
    value
    for model in SETUP_MODELS.values()
    for value in (model.ref, model.model_id, model.repository_id)
)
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
    "reconciliation",
    "persisted_status",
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
        "child_exit_unconfirmed",
        "evidence_write_failed",
        "evidence_limit",
        "internal_error",
        "gpu_selection_invalid",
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
        "beam_size",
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
            # The first line is cut (and may hold the end of a secret or a split UTF-8
            # sequence): it is never kept. One single over-long line is dropped entirely.
            cut = data.find(b"\n")
            data = data[cut + 1 :] if cut >= 0 else b""
        text = data.decode("utf-8", errors="replace").replace("\r\n", "\n")
        # Progress bars rewrite one line with "\r": keep only the last state of each line.
        lines = [line.rsplit("\r", 1)[-1] for line in text.split("\n") if line.strip()]
        return (["<earlier output omitted>"] if self.truncated else []) + lines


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


# --------------------------------------------------------------------------- validation
#
# Everything read back - the B4 child's trace *and* this module's own JSONL file - is
# untrusted (a crash, a manual edit, an older build, a hostile process with the same
# account). Values are accepted only with the expected type, vocabulary and size; free text
# is redacted again on read. A record or trace that does not fit is dropped, never echoed.

_STEP_ID = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
_ATTEMPT = re.compile(r"^att_[0-9a-f]{32}$")
_CODE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_STEP_ENTRY = re.compile(r"^[a-z][a-z0-9-]{0,31}:[a-z_]{1,32}$")
_INT_LIMIT = 2**63


def _vocab(alias: Any) -> frozenset[str]:
    return frozenset(get_args(alias))


STEP_KINDS = _vocab(StepKind)
STEP_REASONS = _vocab(StepReason)
STEP_STATUSES = _vocab(StepStatus)
ERROR_CODES = _vocab(SetupErrorCode)
EVIDENCE_KINDS = _vocab(EvidenceKind)
CAUSES = _vocab(FailureCause)
EVENTS = frozenset(
    {
        "attempt_started",
        "attempt_waiting",
        "attempt_finished",
        "step_started",
        "step_finished",
        "child_started",
        "child_exited",
        "child_failed",
        "child_unconfirmed",
        "child_long_running",
        "output_summary",
        "output_tail",
        "smoke_result",
    }
)
ATTEMPT_OUTCOMES = frozenset(
    {"succeeded", "failed", "cancelled", "wait", "unconfirmed", "lost", "inventory_changed"}
)
SMOKE_EVIDENCE = frozenset({"none", "recorded", "invalidated"})


class Invalid(Exception):
    """A value of a record/trace does not fit its schema (the record is dropped)."""


def _str(value: object, pattern: re.Pattern[str] | None = None, limit: int = 128) -> str:
    if not isinstance(value, str) or len(value) > limit:
        raise Invalid
    if pattern is not None and not pattern.fullmatch(value):
        raise Invalid
    return value


def _member(value: object, allowed: frozenset[str]) -> str:
    if not isinstance(value, str) or value not in allowed:
        raise Invalid
    return value


def _int(value: object, low: int = -_INT_LIMIT, high: int = _INT_LIMIT) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise Invalid
    return value


def _bool(value: object) -> bool:
    if not isinstance(value, bool):
        raise Invalid
    return value


def _list(value: object, limit: int) -> list[Any]:
    if not isinstance(value, list) or len(value) > limit:
        raise Invalid
    return value


def _text(value: object, limit: int) -> str | None:
    """Free technical text: redacted again (registered secrets too); empty -> None."""
    from utteran_gui.security import mask_secrets

    if not isinstance(value, str):
        raise Invalid
    cleaned = redact_text(mask_secrets(value), limit=limit)
    return cleaned or None


def _lines(value: object) -> list[str]:
    from utteran_gui.security import mask_secrets

    items = _list(value, DEBUG_LINES)
    if not all(isinstance(item, str) for item in items):
        raise Invalid
    return redact_lines(
        _mask_split([mask_secrets(item[: TEXT_LIMIT * 2]) for item in items]),
        max_lines=DEBUG_LINES,
        line_limit=TEXT_LIMIT,
    )


def _stages(value: object, *, child: bool) -> list[dict[str, Any]]:
    result = []
    for item in _list(value, 32):
        if not isinstance(item, dict):
            raise Invalid
        duration = item.get("ms" if child else "duration_ms")
        result.append(
            {
                "name": _member(item.get("name"), SMOKE_STAGES),
                "status": _member(item.get("status"), frozenset({"ok", "failed"})),
                "duration_ms": _int(duration, 0, 10**12),
            }
        )
    return result


def _types(value: object) -> list[str]:
    return [_str(t, _TYPE) for t in _list(value, 4)]


def _issues(value: object) -> list[str]:
    return [_str(i, _ISSUE, 96) for i in _list(value, 16)]


_DIAGNOSTIC: TypeAdapter[Diagnostic] = TypeAdapter(Diagnostic)


def _diagnostics(value: object) -> list[dict[str, Any]]:
    try:
        diagnostics = [_DIAGNOSTIC.validate_python(item) for item in _list(value, 8)]
    except ValidationError:
        raise Invalid from None
    if len({item.kind for item in diagnostics}) != len(diagnostics):
        raise Invalid
    return [item.model_dump(mode="json") for item in diagnostics]


# Per-field validators of the JSONL records (unknown fields are dropped, not echoed).
_FIELDS: dict[str, Callable[[object], Any]] = {
    "attempt_id": lambda v: _str(v, _ATTEMPT),
    "step_id": lambda v: _str(v, _STEP_ID),
    "error_step": lambda v: _str(v, _STEP_ID),
    "step_kind": lambda v: _member(v, STEP_KINDS),
    "target": lambda v: _str(v, _SAFE),
    "status": lambda v: _member(v, STEP_STATUSES),
    "reason_code": lambda v: _member(v, STEP_REASONS),
    "evidence": lambda v: _member(v, EVIDENCE_KINDS | SMOKE_EVIDENCE),
    "error_code": lambda v: _member(v, ERROR_CODES),
    "cause": lambda v: _member(v, CAUSES),
    "outcome": lambda v: _member(v, ATTEMPT_OUTCOMES),
    "reconciliation": lambda v: _member(
        v, frozenset({"committed", "deferred", "fence_lost", "refused"})
    ),
    "persisted_status": lambda v: _member(
        v, frozenset({"succeeded", "failed", "cancelled", "waiting_user"})
    ),
    "reobserve_failed": _bool,
    "sequence": lambda v: _int(v, 1),
    "waiting_reason": lambda v: _str(v, _CODE),
    "control_code": lambda v: _str(v, _CODE),
    "child_outcome": lambda v: _member(v, CHILD_OUTCOMES | {"unrecognized"}),
    "trace_outcome": lambda v: _member(v, CHILD_OUTCOMES | {"unrecognized"}),
    "stage": lambda v: _member(v, SMOKE_STAGES),
    "stages": lambda v: _stages(v, child=False),
    "exception_type": lambda v: _str(v, _TYPE),
    "exception_types": _types,
    "issues": _issues,
    "detail": lambda v: _text(v, DETAIL_LIMIT),
    "lines": _lines,
    "execution": lambda v: _execution(v),
    "exit_code": lambda v: _int(v, -(2**31), 2**32 - 1),
    "errno": lambda v: _int(v, -(2**31), 2**31),
    "winerror": lambda v: _int(v, -(2**31), 2**32 - 1),
    "elapsed_ms": lambda v: _int(v, 0, 10**12),
    "stdout_bytes": lambda v: _int(v, 0),
    "stderr_bytes": lambda v: _int(v, 0),
    "protocol_valid": _bool,
    "trace_present": _bool,
    "diagnostics": _diagnostics,
    "diagnostics_invalid": _bool,
    "truncated": _bool,
    "debug": _bool,
    "diarization": _bool,
    "profile_kind": lambda v: _member(v, frozenset({"cpu", "cuda", "intel", "vulkan"})),
    "recipe_id": lambda v: _str(v, _SAFE),
    "model_ref": lambda v: _str(v, _SAFE, 232),
    "engine": lambda v: _str(v, _SAFE),
    "steps": lambda v: [_str(x, _STEP_ENTRY, 64) for x in _list(v, 64)],
}


def _execution(value: object) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise Invalid
    return clean_execution(value)


def validate_record(raw: object, operation_id: str) -> dict[str, Any] | None:
    """One stored JSONL record, re-validated and re-redacted; ``None`` = drop it."""
    try:
        if not isinstance(raw, dict) or raw.get("v") != 1:
            return None
        if raw.get("operation_id") != operation_id:
            return None
        record: dict[str, Any] = {
            "v": 1,
            "ts": _str(raw.get("ts"), None, 40),
            "level": _member(raw.get("level"), frozenset(_LEVELS)),
            "event": _member(raw.get("event"), EVENTS),
            "operation_id": operation_id,
        }
        datetime.fromisoformat(record["ts"])
        for key, check in _FIELDS.items():
            if key in raw and raw[key] is not None:
                record[key] = check(raw[key])
        return record
    except (Invalid, ValueError, TypeError, RecursionError):
        return None


# --------------------------------------------------------------------------- child trace


def read_child_trace(work_dir: Path) -> dict[str, Any] | None:
    """Read and validate the B4 smoke child's private record (after the child exited).

    Best effort: any problem (missing, not a regular file, too large, unreadable, invalid)
    is "no trace" - it never raises and never changes the setup result.
    """
    try:
        path = work_dir / CHILD_TRACE_NAME
        data = _read_regular(path, CHILD_TRACE_LIMIT)
        return None if data is None else parse_child_trace(data)
    except Exception:
        return None


def parse_child_trace(data: bytes) -> dict[str, Any] | None:
    """Validate the child trace; ``None`` when the core record is unusable.

    The protocol line (stdout) stays the authority for success/failure; this only adds
    diagnostics, so a malformed optional part is dropped field by field.
    """
    try:
        if not isinstance(data, bytes) or len(data) > CHILD_TRACE_LIMIT:
            return None
        raw = json.loads(data.decode("utf-8"))
        if not isinstance(raw, dict) or raw.get("schema_version") != 1:
            return None
        result: dict[str, Any] = {"child_outcome": outcome_code(raw.get("outcome"))}
        optional: dict[str, Callable[[object], Any]] = {
            "evidence": lambda v: _member(v, SMOKE_EVIDENCE),
            "stage": lambda v: _member(v, SMOKE_STAGES),
            "elapsed_ms": lambda v: _int(v, 0, 10**12),
            "stages": lambda v: _stages(v, child=True),
            # Item by item: one bad entry does not drop the valid ones.
            "issues": lambda v: [
                i for i in _list(v, 64)[:16] if isinstance(i, str) and _ISSUE.fullmatch(i)
            ],
            "execution": _execution,
        }
        for key, check in optional.items():
            try:
                result[key] = check(raw[key]) if raw.get(key) is not None else None
            except Invalid:
                result[key] = None
        if "diagnostics" in raw:
            try:
                result["diagnostics"] = _diagnostics(raw["diagnostics"])
            except Invalid:
                result["diagnostics_invalid"] = True
        exception = raw.get("exception")
        if isinstance(exception, dict):
            raw_types = exception.get("types")
            if isinstance(raw_types, list):
                result["exception_types"] = [
                    t for t in raw_types[:4] if isinstance(t, str) and _TYPE.fullmatch(t)
                ]
            detail = exception.get("detail")
            result["detail"] = _text(detail, DETAIL_LIMIT) if isinstance(detail, str) else None
        for key in ("stages", "issues"):
            if result.get(key) is None:
                result[key] = []
        return result
    except (Invalid, ValueError, TypeError, RecursionError, UnicodeError):
        return None


def clean_execution(values: Mapping[str, Any]) -> dict[str, Any]:
    clean: dict[str, Any] = {}
    for key, value in values.items():
        if key not in EXECUTION_KEYS:
            continue
        allowed = (
            (isinstance(value, bool) and key not in {"device_index", "beam_size"})
            or value is None
            or (
                type(value) is int
                and (
                    (key == "device_index" and 0 <= value <= 64)
                    or (key == "beam_size" and 1 <= value <= 100)
                )
            )
            or (
                isinstance(value, str)
                and (
                    (key == "word_timestamps" and value in {"auto", "always", "never"})
                    or (
                        key not in {"device_index", "beam_size", "word_timestamps"}
                        and _SAFE.fullmatch(value) is not None
                    )
                )
            )
        )
        if allowed:
            clean[key] = value
    return clean


def outcome_code(value: object) -> str | None:
    if value is None:
        return None
    return value if isinstance(value, str) and value in CHILD_OUTCOMES else "unrecognized"


# --------------------------------------------------------------------------- file system
#
# Reuses the policy of the existing admission/worksets checks: every path component is
# lstat-ed and a symlink or (Windows) reparse point anywhere refuses the path; only regular
# files are opened, without following a final link (O_NOFOLLOW where available) and without
# blocking on a FIFO (O_NONBLOCK), and the opened descriptor is checked again (fstat: same
# file, regular). This narrows, but does not eliminate, races with a same-account process;
# no Windows ACL is set or verified here.

_REPARSE = 0x400  # FILE_ATTRIBUTE_REPARSE_POINT
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)
_O_BINARY = getattr(os, "O_BINARY", 0)


def _is_reparse(info: os.stat_result) -> bool:
    attributes = getattr(info, "st_file_attributes", 0) or 0
    return stat.S_ISLNK(info.st_mode) or bool(attributes & _REPARSE)


def _is_link(path: Path) -> bool:
    try:
        return _is_reparse(os.lstat(path))
    except FileNotFoundError:
        return False


def _chain_is_safe(path: Path) -> bool:
    """No component of ``path`` (itself and every ancestor that exists) is a link."""
    for component in (path, *path.parents):
        try:
            info = os.lstat(component)
        except FileNotFoundError:
            continue
        except OSError:
            return False
        if _is_reparse(info):
            return False
        if component != path and not stat.S_ISDIR(info.st_mode):
            return False
    return True


def _regular_or_absent(path: Path) -> os.stat_result | None:
    """``None`` if absent; the lstat of a regular, non-link file; else ``OSError``."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return None
    if _is_reparse(info) or not stat.S_ISREG(info.st_mode):
        raise OSError("not a regular file")
    return info


def _same_regular(descriptor: int, expected: os.stat_result | None) -> None:
    opened = os.fstat(descriptor)
    if not stat.S_ISREG(opened.st_mode):
        raise OSError("not a regular file")
    if expected is not None and (opened.st_dev, opened.st_ino) != (
        expected.st_dev,
        expected.st_ino,
    ):
        raise OSError("file replaced while opening")


def _read_regular(path: Path, limit: int) -> bytes | None:
    """At most ``limit + 1`` bytes of a regular file that is not a link, else ``None``."""
    if not _chain_is_safe(path.parent):
        return None
    try:
        expected = _regular_or_absent(path)
    except OSError:
        return None
    if expected is None or expected.st_size > limit:
        return None
    descriptor = os.open(path, os.O_RDONLY | _O_NOFOLLOW | _O_NONBLOCK | _O_BINARY)
    try:
        _same_regular(descriptor, expected)
        chunks: list[bytes] = []
        remaining = limit + 1
        while remaining > 0:
            chunk = os.read(descriptor, min(remaining, 64 * 1024))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
    finally:
        os.close(descriptor)
    data = b"".join(chunks)
    return None if len(data) > limit else data


# --------------------------------------------------------------------------- the log


@dataclass
class ReadResult:
    records: list[dict[str, Any]]
    state: str  # available | missing | partial | unavailable | disabled
    invalid: int = 0
    attempt_files: dict[str, str] = field(default_factory=dict)
    write_failures: dict[str, int] = field(default_factory=dict)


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
    _pruned: bool = False
    _sequences: OrderedDict[tuple[str, str], int] = field(default_factory=OrderedDict, repr=False)
    _failures: OrderedDict[tuple[str, str], int] = field(default_factory=OrderedDict, repr=False)

    @classmethod
    def for_data_root(cls, logs: Path, **kwargs: Any) -> SetupLog:
        return cls(logs / LOG_SUBDIR, **kwargs)

    @staticmethod
    def relative_file(operation_id: str, *, rotated: bool = False) -> str:
        generation = ".1" if rotated else ""
        return f"logs/{LOG_SUBDIR}/{operation_id}{generation}.jsonl"

    def available_directory(self) -> Path | None:
        return self._directory(create=False)

    # ------------------------------------------------------------------ write

    def _directory(self, *, create: bool) -> Path | None:
        """The log directory, re-checked on *every* use (a later swap is refused too)."""
        root = self.root
        if root is None or not _chain_is_safe(root):
            return None
        try:
            if create:
                root.mkdir(mode=0o700, parents=True, exist_ok=True)
            info = os.lstat(root)
        except OSError:
            return None
        if _is_reparse(info) or not stat.S_ISDIR(info.st_mode) or not _chain_is_safe(root):
            return None
        if create and os.name != "nt":
            with contextlib.suppress(OSError):
                os.chmod(root, 0o700)
        if create and not self._pruned:
            self._pruned = True
            self._prune(root)
        return root

    def write(self, operation_id: str, level: str, event: str, **fields: Any) -> None:
        """Append one record. Never raises; a failure is counted (and logged once)."""
        if (level == "debug" and not self.debug) or level not in _LEVELS:
            return
        if not _OPERATION.fullmatch(operation_id):
            return
        attempt_id = fields.get("attempt_id")
        key = (
            (operation_id, attempt_id)
            if isinstance(attempt_id, str) and _ATTEMPT.fullmatch(attempt_id)
            else None
        )
        with self._lock:
            if key is not None:
                fields["sequence"] = self._increment(self._sequences, key)
            try:
                self._write(operation_id, level, event, **fields)
            except Exception as exc:
                if key is not None:
                    self._increment(self._failures, key)
                self._failed(type(exc).__name__)
            finally:
                if key is not None and event in {"attempt_finished", "attempt_waiting"}:
                    self._sequences.pop(key, None)

    def _increment(
        self,
        counters: OrderedDict[tuple[str, str], int],
        key: tuple[str, str],
    ) -> int:
        count = counters.pop(key, 0) + 1
        counters[key] = count
        if len(counters) > MAX_FILES:
            counters.popitem(last=False)
        return count

    def _write(self, operation_id: str, level: str, event: str, **fields: Any) -> None:
        record: dict[str, Any] = {
            "v": 1,
            "ts": now_iso(self.clock),
            "level": level,
            "event": redact_text(event, limit=64),
            "operation_id": operation_id,
        }
        for key, value in fields.items():
            if value is None:
                continue
            if key in _IDENTIFIER_KEYS:
                identifier = redact_identifier(value, known=_KNOWN_IDENTIFIERS)
                if identifier is not None:
                    record[key] = identifier
            elif key == "diagnostics":
                try:
                    record[key] = _diagnostics(value)
                except Invalid:
                    record["diagnostics_invalid"] = True
            elif key == "execution" and isinstance(value, Mapping):
                record[key] = _clean_identifiers(value)
            else:
                record[key] = _clean(value, DETAIL_LIMIT if key in _DETAIL_KEYS else TEXT_LIMIT)
        self._mirror(level, record)
        line = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
        if len(line.encode("utf-8")) > MAX_LINE:
            trimmed = {k: record[k] for k in ("v", "ts", "level", "event", "operation_id")}
            trimmed.update({k: record[k] for k in _APP_LOG_FIELDS if k in record and k in fields})
            for key in ("sequence", "diagnostics", "diagnostics_invalid"):
                if key in record:
                    trimmed[key] = record[key]
            trimmed["truncated"] = True
            line = json.dumps(trimmed, ensure_ascii=False, separators=(",", ":"))
        data = (line + "\n").encode("utf-8")
        directory = self._directory(create=True)
        if directory is None:
            raise OSError("setup diagnostics directory unavailable")
        path = directory / f"{operation_id}.jsonl"
        current = _regular_or_absent(path)
        if current is not None and current.st_size + len(data) > self.max_file_bytes:
            rotated = directory / f"{operation_id}.1.jsonl"
            _regular_or_absent(rotated)
            os.replace(path, rotated)
            current = None
        flags = os.O_WRONLY | os.O_APPEND | _O_NOFOLLOW | _O_NONBLOCK | _O_BINARY
        if current is None:
            flags |= os.O_CREAT | os.O_EXCL
        descriptor = os.open(path, flags, 0o600)
        try:
            _same_regular(descriptor, current)
            if os.write(descriptor, data) != len(data):
                raise OSError("incomplete setup diagnostic record")
        finally:
            os.close(descriptor)
        self._writes += 1
        if self._writes % PRUNE_EVERY == 0:
            self._prune(directory)

    def _failed(self, kind: str) -> None:
        self.write_failures += 1
        if not self._warned:
            self._warned = True
            with contextlib.suppress(Exception):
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
        """Retention by age, then by total size and count (periodic, not an instant cap)."""
        with contextlib.suppress(OSError):
            if not _chain_is_safe(directory):
                return
            cutoff = (self.clock() - timedelta(days=self.retention_days)).timestamp()
            entries: list[tuple[float, int, Path]] = []
            for entry in os.scandir(directory):
                if not _FILE.fullmatch(entry.name):
                    continue
                info = entry.stat(follow_symlinks=False)
                if _is_reparse(info) or not stat.S_ISREG(info.st_mode):
                    continue  # never follow or delete a link / special file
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
        """Validated records of one operation (oldest first). Never raises."""
        if self.root is None:
            return ReadResult([], "disabled")
        if not _OPERATION.fullmatch(operation_id):
            return ReadResult([], "missing")
        records: list[dict[str, Any]] = []
        invalid = 0
        found = False
        attempt_files: dict[str, str] = {}
        with self._lock:
            failures = {
                attempt: count
                for (operation, attempt), count in self._failures.items()
                if operation == operation_id
            }
            try:
                if not _chain_is_safe(self.root):
                    return ReadResult([], "unavailable", write_failures=failures)
                try:
                    info = os.lstat(self.root)
                except FileNotFoundError:
                    return ReadResult([], "missing", write_failures=failures)
                if _is_reparse(info) or not stat.S_ISDIR(info.st_mode):
                    return ReadResult([], "unavailable", write_failures=failures)
                cutoff = (self.clock() - timedelta(days=self.retention_days)).timestamp()
                for rotated in (True, False):
                    relative = self.relative_file(operation_id, rotated=rotated)
                    path = self.root / Path(relative).name
                    try:
                        present = _regular_or_absent(path)
                    except OSError:
                        return ReadResult([], "unavailable", write_failures=failures)
                    if present is None or present.st_mtime < cutoff:
                        continue
                    found = True
                    data = _read_regular(path, READ_LIMIT)
                    if data is None:
                        invalid += 1  # too large or replaced: not read at all
                        continue
                    for raw in data.split(b"\n"):
                        if not raw.strip():
                            continue
                        if len(raw) > MAX_LINE:
                            invalid += 1
                            continue
                        try:
                            parsed = json.loads(raw.decode("utf-8"))
                        except (UnicodeError, ValueError, RecursionError):
                            invalid += 1
                            continue
                        record = validate_record(parsed, operation_id)
                        if record is None:
                            invalid += 1
                        else:
                            records.append(record)
                            attempt = record.get("attempt_id")
                            if isinstance(attempt, str):
                                attempt_files[attempt] = relative
            except Exception:
                return ReadResult([], "unavailable", invalid, write_failures=failures)
        if not found:
            return ReadResult([], "missing", write_failures=failures)
        return ReadResult(
            records, "partial" if invalid else "available", invalid, attempt_files, failures
        )


def _clean_identifiers(values: Mapping[str, Any]) -> dict[str, Any]:
    """The execution block: allowlisted keys, identifiers verbatim or dropped (#101/#102)."""
    clean: dict[str, Any] = {}
    for key, value in clean_execution(values).items():
        if isinstance(value, str):
            identifier = redact_identifier(value, known=_KNOWN_IDENTIFIERS)
            if identifier is not None:
                clean[key] = identifier
        else:
            clean[key] = value
    return clean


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
