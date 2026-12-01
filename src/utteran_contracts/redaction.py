"""Bounded, explicit redaction of *technical* diagnostic text (#101).

Pure standard-library helpers shared by the B4 smoke child (core profile venv) and the GUI
process. They are applied to the few technical strings that may enter a private setup
diagnostic (an exception message, an error-marker line of a setup child). They are not a
licence to keep arbitrary output: callers decide per output kind whether anything is kept
at all (credential preflight output, transcripts and prompts are never passed here).

What is removed, in this order:

- invalid UTF-8 (replaced), NUL/C0/C1 control characters and bidi/zero-width format
  characters (a line is never allowed to forge another log line or hide text);
- exact private values registered by the caller (paths, prompt, glossary terms);
- URL user-info, query and fragment (signed download URLs carry credentials there);
- token-shaped values (Hugging Face ``hf_``, ``Bearer``, ``key=value`` credentials, long
  opaque strings), e-mail addresses;
- absolute Windows (drive, UNC) and POSIX paths (they may contain the account name).

The result is truncated to ``limit`` characters with an explicit marker.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable

TRUNCATED = "…[truncated]"
_URL = re.compile(
    r"\b([A-Za-z][A-Za-z0-9+.-]{1,15})://([^\s/?#\"'<>]+)([^\s?#\"'<>]*)([?#][^\s\"'<>]*)?"
)
_HF = re.compile(r"\bhf_[A-Za-z0-9_-]{4,}")
_BEARER = re.compile(r"(?i)\b(bearer|basic|token)\s+[A-Za-z0-9._~+/=-]{8,}")
_ASSIGNED = re.compile(
    r"(?i)\b([A-Za-z0-9_.-]*(?:token|secret|password|passwd|api[_-]?key|credential|authorization|"
    r"cookie|session)[A-Za-z0-9_.-]*)(\s*[:=]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;]+)"
)
_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_LONG = re.compile(r"(?<![A-Za-z0-9])[A-Za-z0-9+/_=-]{40,}(?![A-Za-z0-9])")
_WINDOWS_PATH = re.compile(r"(?i)(?<![A-Za-z0-9])[A-Z]:[\\/][^\s\"'<>|*?]*")
_UNC_PATH = re.compile(r"\\\\[^\s\\\"'<>|]+\\[^\s\"'<>|]*")
_POSIX_PATH = re.compile(r"(?<![A-Za-z0-9_.~:/-])(?:~|/)(?:[^\s/\"'<>:]+/)*[^\s/\"'<>:]+/?")
_SPACE = re.compile(r"[ \t]{2,}")


def _clean_characters(value: str) -> str:
    out: list[str] = []
    for char in value:
        if char in "\t ":
            out.append(char)
            continue
        category = unicodedata.category(char)
        # Cc: control (incl. CR/LF/ESC), Cf: format (bidi overrides, zero-width), Cs/Co/Cn.
        out.append(" " if category in {"Cc", "Cf", "Cs", "Co", "Cn"} else char)
    return "".join(out)


def _url(match: re.Match[str]) -> str:
    scheme, authority, path, tail = match.group(1), match.group(2), match.group(3), match.group(4)
    host = authority.rsplit("@", 1)[-1]
    marker = "<redacted>" if "@" in authority else ""
    return f"{scheme}://{marker}{host}{path}{'?<redacted>' if tail else ''}"


def redact_text(
    value: object,
    *,
    private_values: Iterable[str] = (),
    limit: int = 600,
) -> str:
    """Return a single-line, bounded, redacted copy of ``value`` (never raises)."""
    try:
        text = value.decode("utf-8", errors="replace") if isinstance(value, bytes) else str(value)
    except Exception:
        return "<unprintable>"
    private = sorted(
        {v for v in private_values if isinstance(v, str) and len(v) >= 3}, key=len, reverse=True
    )
    # Bound the work before the regular expressions (a giant message is cut first). The
    # cut can split a value: the trailing unbroken run (a possible token start) and any
    # trailing *prefix* of a private value are dropped, never kept half-redacted.
    bound = max(limit, 0) * 4 + 256
    if len(text) > bound:
        text = re.sub(r"\S+$", "", text[:bound]) + " " + TRUNCATED
        text = _strip_private_prefix(text[: -len(TRUNCATED) - 1], private) + " " + TRUNCATED
    text = _clean_characters(text)
    for secret in private:
        text = text.replace(secret, "<private>")
        # Paths are also printed with the other separator style.
        if "\\" in secret or "/" in secret:
            text = text.replace(secret.replace("\\", "/"), "<private>")
            text = text.replace(secret.replace("/", "\\"), "<private>")
    text = _URL.sub(_url, text)
    text = _HF.sub("hf_<redacted>", text)
    text = _BEARER.sub(lambda m: f"{m.group(1)} <redacted>", text)
    text = _ASSIGNED.sub(lambda m: f"{m.group(1)}{m.group(2)}<redacted>", text)
    text = _EMAIL.sub("<email>", text)
    text = _UNC_PATH.sub("<path>", text)
    text = _WINDOWS_PATH.sub("<path>", text)
    text = _POSIX_PATH.sub(_posix, text)
    text = _LONG.sub("<long>", text)
    text = _SPACE.sub(" ", text).strip()
    if len(text) > limit:
        text = text[: max(limit - len(TRUNCATED), 0)] + TRUNCATED
    return text


_IDENTIFIER = re.compile(r"^[A-Za-z0-9._:/+-]{1,128}$")
_IDENTIFIER_SEPARATORS = re.compile(r"[._:/+-]")


def redact_identifier(value: object) -> str | None:
    """Keep a fixed catalog/plan identifier verbatim, or drop it (``None``) - never mangle.

    ``redact_text`` replaces any unbroken run of 40+ token characters with ``<long>``; a
    separator-rich identifier such as ``pyannote/speaker-diarization-community-1`` (exactly
    40 characters) was turned into ``pyannote:<long>``, which no identifier reader accepts
    (#101/#102: ``invalid_records=1`` on every attempt with community-1). An identifier is
    kept only when it has the identifier shape, every separator-delimited part is shorter
    than 32 characters (no opaque token can hide in it), and no other redaction rule
    (URL, ``hf_``, credential assignment, path, ...) would change it. Anything else is
    dropped as a whole, so the result is never a partially redacted value.
    """
    if not isinstance(value, str) or _IDENTIFIER.fullmatch(value) is None:
        return None
    if any(len(part) >= 32 for part in _IDENTIFIER_SEPARATORS.split(value)):
        return None
    if redact_text(value, limit=len(value)) != _LONG.sub("<long>", value):
        return None
    return value


def _strip_private_prefix(text: str, private: list[str]) -> str:
    """Drop a trailing beginning of a private value that the cut left behind."""
    for secret in private[:256]:
        window = secret[:1024]
        first = window[0]
        for start in range(max(0, len(text) - len(window)), len(text) - 2):
            if text[start] == first and window.startswith(text[start:]):
                text = text[:start]
                break
    return text


def _posix(match: re.Match[str]) -> str:
    token = match.group(0)
    # A bare "/" or a short relative-looking fragment like "/s" (units, ratios) is kept.
    if token.count("/") < 2 and not token.startswith("~"):
        return token
    return "<path>"


def redact_lines(
    lines: Iterable[str],
    *,
    private_values: Iterable[str] = (),
    line_limit: int = 300,
    max_lines: int = 64,
) -> list[str]:
    """Redact each non-empty line; keep at most the *last* ``max_lines``."""
    values = tuple(private_values)
    kept = [redact_text(line, private_values=values, limit=line_limit) for line in lines]
    kept = [line for line in kept if line]
    return kept[-max_lines:]
