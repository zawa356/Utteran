"""Fail-closed public output check and renderers (JSON, optional CSV, markdown table).

Every report passes :func:`ensure_public` before it is written. A value that looks like an
absolute path, a UUID (device/individual identifier), an e-mail address, an access token or
a transcript-length string makes the write fail with a fixed code; the offending value is
never printed.
"""

from __future__ import annotations

import csv
import io
import json
import math
import re
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

_PRIVATE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("absolute_path", re.compile(r"^(?:/[^/\s]|~[/\\])|(?:^|[\s\"'(=])[A-Za-z]:[\\/]|^\\\\")),
    ("home_path", re.compile(r"(?:/h[o]me/|/Users/|\\Users\\|/root/|/tmp/|\\AppData\\)", re.I)),
    (
        "uuid",
        re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I),
    ),
    ("email", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
    (
        "token",
        re.compile(r"\b(?:hf_[A-Za-z0-9]{8,}|sk-[A-Za-z0-9]{8,}|gh[pousr]_[A-Za-z0-9]{8,})"),
    ),
    ("bearer", re.compile(r"\bbearer\s+\S{8,}", re.I)),
)
MAX_PUBLIC_STRING = 160


class PrivateValueError(ValueError):
    """A report contains a value that must not be published; carries a fixed code only."""

    def __init__(self, code: str, location: str) -> None:
        super().__init__(f"{code} at {location}")
        self.code = code
        self.location = location


def ensure_public(value: Any, location: str = "$") -> None:
    """Raise :class:`PrivateValueError` if *value* (recursively) contains a private value."""
    if isinstance(value, Mapping):
        for key, item in value.items():
            _check_string(str(key), f"{location}.<key>")
            ensure_public(item, f"{location}.{key}")
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            ensure_public(item, f"{location}[{index}]")
    elif isinstance(value, str):
        _check_string(value, location)
    elif isinstance(value, float) and not math.isfinite(value):
        raise PrivateValueError("non_finite_number", location)
    elif value is not None and not isinstance(value, (bool, int, float)):
        raise PrivateValueError("unsupported_type", location)


def _check_string(value: str, location: str) -> None:
    if len(value) > MAX_PUBLIC_STRING:
        raise PrivateValueError("string_too_long", location)
    for code, pattern in _PRIVATE_PATTERNS:
        if pattern.search(value):
            raise PrivateValueError(code, location)


def dumps(payload: Mapping[str, Any]) -> str:
    ensure_public(payload)
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"


def write_new(path: Path, text: str) -> None:
    """Write a new output file; never overwrite an existing one."""
    with path.open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:.6g}"
    if isinstance(value, (list, tuple)):
        return ";".join(_cell(item) for item in value)
    return str(value)


def render_csv(rows: Sequence[Mapping[str, Any]], columns: Sequence[str]) -> str:
    for index, row in enumerate(rows):
        ensure_public({column: row.get(column) for column in columns}, f"$.rows[{index}]")
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(columns)
    for row in rows:
        writer.writerow([_cell(row.get(column)) for column in columns])
    return buffer.getvalue()


def render_markdown(
    rows: Sequence[Mapping[str, Any]], columns: Sequence[str], notes: Iterable[str] = ()
) -> str:
    for index, row in enumerate(rows):
        ensure_public({column: row.get(column) for column in columns}, f"$.rows[{index}]")
    lines = [
        "| " + " | ".join(columns) + " |",
        "|" + "|".join("---" for _ in columns) + "|",
    ]
    for row in rows:
        lines.append("| " + " | ".join(_cell(row.get(c)).replace("|", "/") for c in columns) + " |")
    lines.extend(f"- {note}" for note in notes)
    return "\n".join(lines) + "\n"
