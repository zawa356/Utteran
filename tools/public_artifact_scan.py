"""Scan public distribution artifacts for data that must not be shipped (#16, #125).

``public_history_scan.py`` checks Git objects. Release assets (native ZIPs, wheels,
source archives, installer/portable builds, staging directories) are built outside
Git and are not covered by it. This tool reads such artifacts read-only and applies
the same detectors and placeholder rules, plus artifact-only shipping checks.

Privacy of the output: detected values, raw member names, absolute paths, input file
names and exception text are never printed or written. The report names an input as
``in<N>`` and an entry by its 1-based position in the artifact's own order
(``e<N>``, nested ``e<N>/e<M>``), and carries fixed detector codes, counts, and the
SHA-256 of each whole input artifact.

Coverage is explicit. Anything that could not be read (encrypted or corrupt members,
unsupported formats, size/count/depth/time limits, installer or PyInstaller payloads
that are not extracted) makes the result ``incomplete``; it is never reported clean.
Nothing is extracted to disk and nothing is executed or downloaded.

Usage::

    python tools/public_artifact_scan.py --input ARTIFACT [--input ...] \
        [--expect-sha256 HEX ...] [--report REPORT.json] [--fail-on-findings]

Exit codes: 0 clean, 1 blocking findings (with ``--fail-on-findings``),
2 incomplete coverage, 3 refused input or error.
"""

from __future__ import annotations

import argparse
import bz2
import hashlib
import importlib.util
import io
import json
import lzma
import os
import re
import stat
import struct
import sys
import tarfile
import time
import unicodedata
import warnings
import zipfile
import zlib
from collections import Counter, defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import asdict, dataclass, field
from lzma import LZMAError
from pathlib import Path, PurePosixPath
from types import ModuleType
from typing import IO, Any, NoReturn, cast

EXIT_CLEAN = 0
EXIT_BLOCKING = 1
EXIT_INCOMPLETE = 2
EXIT_ERROR = 3

BLOCKING = "blocking"
REVIEW = "review"
INFO = "info"

MAX_REPORT_FINDINGS = 5000
MAX_UNKNOWN_IDS = 50
_CHUNK = 1024 * 1024
# Decoder/format errors that mean "this archive could not be read", never "clean".
_ARCHIVE_ERRORS = (tarfile.TarError, OSError, EOFError, zlib.error, ValueError, LZMAError)


class ScanError(Exception):
    """A refused input or failed scan, identified only by a fixed code."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def _load_scanner() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "public_history_scan", Path(__file__).with_name("public_history_scan.py")
    )
    if spec is None or spec.loader is None:
        raise ScanError("scanner_unavailable")
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)  # dataclasses resolve via sys.modules
    spec.loader.exec_module(module)
    return module


# The detector set, placeholder rules and the exact reviewed-fixture (path, blob) rule
# come from the existing scanner unchanged.
SCAN = _load_scanner()


@dataclass(frozen=True)
class Limits:
    max_entries: int = 100_000
    max_entry_bytes: int = 256 * 1024 * 1024
    max_total_bytes: int = 4 * 1024 * 1024 * 1024
    max_depth: int = 3
    max_ratio: int = 200
    ratio_min_bytes: int = 16 * 1024 * 1024
    max_seconds: float = 900.0


# --- artifact-only classification -------------------------------------------------

# GitHub-hosted runner accounts (Windows "runneradmin", Linux "runner"). Exact account
# match only: these appear in CI-built binaries and are not a person's account.
CI_RUNNER_ACCOUNTS = frozenset({"runner", "runneradmin"})
_LICENSE_NAME = re.compile(
    r"(?:licen[cs]e|copying|copyright|notice|third[-_ ]?party[-_ ]?notices?)(?:[-._].*)?"
)
_LICENSE_DIRS = frozenset({"licenses", "license", "licences"})
# Upstream notice files that must ship verbatim and list contributor e-mail addresses on
# lines without a copyright mark (sprint 2, #125/#140). Exact file name and exact SHA-256
# only: any other bytes, any other name and every other detector are judged as usual.
# Rust std 1.97.0 ``share/doc/rust/COPYRIGHT-library.html`` = packaging/third_party/
# manifest.json ``sysroot_files`` (tests keep the two equal).
PINNED_NOTICE_SHA256: dict[str, frozenset[str]] = {
    "copyright-library.html": frozenset(
        {"0a65bb747c49c7bb816cbc7188319bd6e4e8d08091c1190b8a3c0971c47968ed"}
    ),
}
_WINDOWS_RESERVED = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{n}" for n in range(1, 10)}
    | {f"lpt{n}" for n in range(1, 10)}
)
_CREDENTIAL_NAMES = frozenset(
    {
        "id_rsa",
        "id_dsa",
        "id_ecdsa",
        "id_ed25519",
        ".netrc",
        "_netrc",
        ".pypirc",
        ".npmrc",
        ".git-credentials",
    }
)
_CREDENTIAL_SUFFIXES = frozenset({".pfx", ".p12", ".jks", ".keystore"})
_KEY_SUFFIXES = frozenset({".pem", ".key"})
_DATABASE_SUFFIXES = frozenset({".db", ".sqlite", ".sqlite3", ".db-wal", ".db-shm", ".db-journal"})
_CACHE_DIRS = frozenset(
    {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".cache", "huggingface"}
)
_MODEL_SUFFIXES = frozenset({".gguf", ".safetensors", ".onnx", ".pt", ".pth", ".ckpt"})
_IMAGE_SUFFIXES = frozenset(
    {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".heic", ".tif", ".tiff"}
)

# (category, detector, severity) per artifact-only rule. Kept narrow: exact names or
# suffixes, and a severity that never lowers an existing scanner verdict.
_NAME_RULES: tuple[tuple[str, str, str], ...] = (
    ("vcs-metadata", "git-directory", BLOCKING),
    ("credential-file", "credential-file-name", BLOCKING),
    ("credential-file", "key-or-certificate-file", REVIEW),
    ("local-data", "database-file", REVIEW),
    ("local-data", "log-file", REVIEW),
    ("local-data", "cache-directory", REVIEW),
    ("artifact-candidate", "job-directory", REVIEW),
    ("model", "model-weights-file", REVIEW),
    ("media", "image-file", REVIEW),
)

# Packers / installers whose payload this tool does not extract.
_EMBEDDED_PAYLOAD_MARKERS: tuple[tuple[bytes, str], ...] = (
    (b"MEI\x0c\x0b\x0a\x0b\x0e", "pyinstaller_archive_not_extracted"),
    (b"Inno Setup Setup Data", "inno_setup_not_extracted"),
    (b"NullsoftInst", "nsis_not_extracted"),
    (b"7z\xbc\xaf\x27\x1c", "embedded_7z_not_extracted"),
)
_UNSUPPORTED_MAGIC: tuple[tuple[bytes, str], ...] = (
    (b"\x1f\x8b", "unsupported_compressed_format"),
    (b"BZh", "unsupported_compressed_format"),
    (b"\xfd7zXZ\x00", "unsupported_compressed_format"),
    (b"\x28\xb5\x2f\xfd", "unsupported_compressed_format"),
    (b"7z\xbc\xaf\x27\x1c", "unsupported_archive_format"),
    (b"Rar!", "unsupported_archive_format"),
    (b"MSCF", "unsupported_archive_format"),
    (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "unsupported_archive_format"),
)


def _media_signature(data: bytes) -> bool:
    head = data[:12]
    return (
        (head[:4] == b"RIFF" and head[8:12] in {b"WAVE", b"AVI "})
        or head[:4] in {b"fLaC", b"OggS", b"\x1a\x45\xdf\xa3"}
        or head[:3] == b"ID3"
        or head[4:8] == b"ftyp"
    )


def _normalized_parts(name: str) -> list[str]:
    return [part for part in name.replace("\\", "/").split("/") if part]


def _structure_problems(name: str) -> list[str]:
    """Unsafe member names (fixed codes). Content is still scanned in memory."""
    if not name:
        return ["empty-name"]
    problems: list[str] = []
    if any(ord(char) < 0x20 for char in name):
        problems.append("control-char-name")
    if name.startswith(("/", "\\")) or re.match(r"[A-Za-z]:", name):
        problems.append("absolute-name")
    parts = _normalized_parts(name)
    if ".." in parts:
        problems.append("traversal-name")
    for part in parts:
        stem = part.split(".", 1)[0].casefold()
        if stem in _WINDOWS_RESERVED or ":" in part or part.endswith((".", " ")):
            problems.append("windows-reserved-name")
            break
    return problems


def _artifact_name_rules(name: str) -> list[int]:
    """Indexes into ``_NAME_RULES`` that apply to a member name."""
    parts = [part.casefold() for part in _normalized_parts(name)]
    if not parts:
        return []
    base = parts[-1]
    suffix = PurePosixPath(base).suffix
    hits: list[int] = []
    if ".git" in parts:
        hits.append(0)
    if base in _CREDENTIAL_NAMES or suffix in _CREDENTIAL_SUFFIXES:
        hits.append(1)
    if suffix in _KEY_SUFFIXES:
        hits.append(2)
    if suffix in _DATABASE_SUFFIXES:
        hits.append(3)
    if suffix == ".log":
        hits.append(4)
    if any(part in _CACHE_DIRS for part in parts):
        hits.append(5)
    if "jobs" in parts[:-1]:
        hits.append(6)
    if suffix in _MODEL_SUFFIXES or (base.startswith("ggml-") and suffix == ".bin"):
        hits.append(7)
    if suffix in _IMAGE_SUFFIXES:
        hits.append(8)
    return hits


def _is_license_name(name: str) -> bool:
    parts = [part.casefold() for part in _normalized_parts(name)]
    return bool(parts) and (
        _LICENSE_NAME.fullmatch(parts[-1]) is not None or any(p in _LICENSE_DIRS for p in parts)
    )


def _is_pinned_notice(name: str | None, data: bytes) -> bool:
    if name is None:
        return False
    parts = _normalized_parts(name)
    if not parts:
        return False
    digests = PINNED_NOTICE_SHA256.get(parts[-1].casefold())
    return digests is not None and hashlib.sha256(data).hexdigest() in digests


def _copyright_line(data: bytes, start: int, end: int) -> bool:
    line_start = data.rfind(b"\n", 0, start) + 1
    line_end = data.find(b"\n", end)
    line = data[line_start : line_end if line_end >= 0 else len(data)].lower()
    return b"copyright" in line or b"(c)" in line or b"\xc2\xa9" in line


def _ci_runner_path(value: bytes) -> bool:
    match = SCAN._USER_PATH_ACCOUNT.fullmatch(value)
    return match is not None and match["account"].decode("ascii", "replace").casefold() in (
        CI_RUNNER_ACCOUNTS
    )


def _classify_matches(
    data: bytes, *, license_context: bool, pinned_notice: bool = False
) -> Iterator[tuple[str, str, str]]:
    """Yield (category, detector, severity) per match; the matched value never leaves."""
    for pattern in SCAN.PATTERNS:
        for match in pattern.regex.finditer(data):
            value = match.group(0)
            if pattern.placeholders_allowed and SCAN._is_placeholder(pattern.name, value):
                yield "test-placeholder", pattern.name, INFO
            elif pattern.name == "email-address" and pinned_notice:
                yield "license-notice", "pinned-license-notice-email", INFO
            elif pattern.name == "absolute-user-path" and _ci_runner_path(value):
                yield "known-build-path", "ci-runner-user-path", INFO
            elif (
                pattern.name == "email-address"
                and license_context
                and _copyright_line(data, match.start(), match.end())
            ):
                yield "license-notice", "license-copyright-email", INFO
            else:
                yield pattern.category, pattern.name, BLOCKING if pattern.blocking else REVIEW


def _utf16le_views(data: bytes) -> Iterator[bytes]:
    """UTF-8 re-encodings of ``data`` read as UTF-16LE at both byte alignments."""
    if b"\x00" not in data:
        return
    for offset in (0, 1):
        view = data[offset:]
        view = view[: len(view) - (len(view) % 2)]
        yield view.decode("utf-16-le", errors="replace").encode("utf-8", errors="replace")


def _pe_problems(data: bytes) -> list[str]:
    """Reasons the PE's contents are not fully observable from its raw bytes."""
    problems = [code for marker, code in _EMBEDDED_PAYLOAD_MARKERS if marker in data]
    try:
        (pe_offset,) = struct.unpack_from("<I", data, 0x3C)
        if data[pe_offset : pe_offset + 4] != b"PE\x00\x00":
            return [*problems, "pe_malformed"]
        coff = pe_offset + 4
        sections, optional_size = struct.unpack_from("<H12xH", data, coff + 2)
        optional = coff + 20
        (magic,) = struct.unpack_from("<H", data, optional)
        if magic == 0x10B:
            directories = optional + 96
        elif magic == 0x20B:
            directories = optional + 112
        else:
            return [*problems, "pe_malformed"]
        (directory_count,) = struct.unpack_from("<I", data, directories - 4)
        cert_offset = cert_size = 0
        if directory_count > 4:
            cert_offset, cert_size = struct.unpack_from("<II", data, directories + 4 * 8)
        end = 0
        table = optional + optional_size
        for index in range(sections):
            entry = table + index * 40
            name = data[entry : entry + 8]
            raw_size, raw_pointer = struct.unpack_from("<II", data, entry + 16)
            if name.startswith(b"UPX"):
                problems.append("packed_executable")
            if raw_size:
                end = max(end, raw_pointer + raw_size)
        if end > len(data):
            return [*problems, "pe_malformed"]
        if cert_size and cert_offset >= end - 8:
            end = max(end, cert_offset + cert_size)
        if len(data) - end > 8:  # tolerate alignment padding only
            problems.append("pe_overlay_not_extracted")
    except struct.error:
        problems.append("pe_malformed")
    return sorted(set(problems))


# --- scanning ---------------------------------------------------------------------


@dataclass
class _InputState:
    input_id: str
    limits: Limits
    deadline: float
    findings: Counter[tuple[str, str, str, str, str]] = field(default_factory=Counter)
    unknown: Counter[str] = field(default_factory=Counter)
    unknown_entries: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    coverage: Counter[str] = field(default_factory=Counter)
    total_bytes: int = 0
    stopped: bool = False

    def add(self, entry: str, where: str, category: str, detector: str, severity: str) -> None:
        self.findings[(entry, where, category, detector, severity)] += 1

    def mark_unknown(self, reason: str, entry: str = "") -> None:
        self.unknown[reason] += 1
        ids = self.unknown_entries[reason]
        if entry and len(ids) < MAX_UNKNOWN_IDS:
            ids.append(entry)

    def admit_entry(self, entry: str) -> bool:
        """Count one entry; False when a global limit stops further reading."""
        if self.stopped:
            return False
        self.coverage["entries"] += 1
        if self.coverage["entries"] > self.limits.max_entries:
            self.mark_unknown("entry_count_limit", entry)
            self.stopped = True
        elif time.monotonic() > self.deadline:
            self.mark_unknown("time_limit", entry)
            self.stopped = True
        return not self.stopped

    def admit_bytes(self, declared: int, entry: str) -> bool:
        if declared > self.limits.max_entry_bytes:
            self.mark_unknown("entry_too_large", entry)
            return False
        if self.total_bytes + declared > self.limits.max_total_bytes:
            self.mark_unknown("total_size_limit", entry)
            self.stopped = True
            return False
        return True

    def read(
        self, stream: IO[bytes], declared: int, entry: str, *, exact: bool = False
    ) -> bytes | None:
        """Read one member (up to the limit) or, with ``exact``, a fixed-size region."""
        if not self.admit_bytes(declared, entry):
            return None
        data = stream.read(declared if exact else self.limits.max_entry_bytes + 1)
        if len(data) > self.limits.max_entry_bytes:
            self.mark_unknown("entry_too_large", entry)
            return None
        self.total_bytes += len(data)
        return data


def _scan_text(
    state: _InputState,
    data: bytes,
    entry: str,
    where: str,
    *,
    license_context: bool = False,
    pinned_notice: bool = False,
) -> None:
    for category, detector, severity in _classify_matches(
        data, license_context=license_context, pinned_notice=pinned_notice
    ):
        state.add(entry, where, category, detector, severity)


def _scan_name(state: _InputState, name: str, entry: str, content: bytes | None) -> None:
    for problem in _structure_problems(name):
        state.add(entry, "name", "archive-structure", problem, BLOCKING)
    for finding in SCAN._path_findings(
        name, object_id="", commit="", scope="artifact", content=content
    ):
        if finding.scope.endswith("-path"):
            continue  # name text is classified below with the artifact rules
        severity = (
            BLOCKING
            if finding.blocking
            else (INFO if finding.category in {"reviewed-fixture", "source-code"} else REVIEW)
        )
        state.add(entry, "name", finding.category, finding.detector, severity)
    _scan_text(state, name.encode("utf-8", errors="surrogateescape"), entry, "name")
    for index in _artifact_name_rules(name):
        category, detector, severity = _NAME_RULES[index]
        state.add(entry, "name", category, detector, severity)


def _scan_entry(state: _InputState, name: str | None, data: bytes, entry: str, depth: int) -> None:
    """Classify one member: its name, then its bytes (nested archives are descended).

    ``name`` is None for a single-file input: the caller's file name is never classified
    or reported.
    """
    if name is not None:
        _scan_name(state, name, entry, data)
    state.coverage["files_read"] += 1
    state.coverage["bytes_read"] += len(data)
    if _media_signature(data):
        reviewed = any(
            key[0] == entry and key[3] == "reviewed-synthetic-media" for key in state.findings
        )
        severity = INFO if reviewed else BLOCKING
        state.add(entry, "content", "media", "media-content-signature", severity)
    if _scan_nested(state, data, entry, depth):
        return
    license_context = name is not None and _is_license_name(name)
    _scan_raw(
        state,
        data,
        entry,
        "content",
        license_context=license_context,
        pinned_notice=_is_pinned_notice(name, data),
    )
    if data[:2] == b"MZ":
        state.coverage["pe_files_raw_strings"] += 1
        for problem in _pe_problems(data):
            state.mark_unknown(problem, entry)
    else:
        for magic, code in _UNSUPPORTED_MAGIC:
            if data.startswith(magic):
                state.mark_unknown(code, entry)
                break


def _scan_raw(
    state: _InputState,
    data: bytes,
    entry: str,
    where: str,
    *,
    license_context: bool = False,
    pinned_notice: bool = False,
) -> None:
    """Raw bytes (UTF-8/ASCII and visible binary strings) plus both UTF-16LE alignments.

    ``pinned_notice`` applies to the plain view of the member's own content only.
    """
    _scan_text(
        state, data, entry, where, license_context=license_context, pinned_notice=pinned_notice
    )
    for view in _utf16le_views(data):
        _scan_text(state, view, entry, where + "-utf16le", license_context=license_context)


_COMPRESSED_TAR_MAGIC = (b"\x1f\x8b", b"BZh", b"\xfd7zXZ\x00")


def _looks_like_tar(head: bytes, probe: IO[bytes]) -> bool:
    """POSIX/GNU ``ustar`` magic, or a compressed stream that opens as a tar.

    ``tarfile.is_tarfile`` alone accepts any data that starts with a zero block, which
    would hide the rest of such a file from the content scan. Old v7 tars without the
    magic are scanned as plain bytes (their names and contents are stored uncompressed).
    """
    if head[257:262] == b"ustar":
        return True
    if not head.startswith(_COMPRESSED_TAR_MAGIC):
        return False
    try:
        return tarfile.is_tarfile(probe)
    except _ARCHIVE_ERRORS:
        return False
    finally:
        probe.seek(0)


def _scan_nested(state: _InputState, data: bytes, entry: str, depth: int) -> bool:
    """Descend into a nested ZIP/TAR. Returns True when ``data`` was handled as one."""
    is_zip = data[:4] in {b"PK\x03\x04", b"PK\x05\x06"}
    if not is_zip and data[:2] == b"MZ":
        return False
    if not is_zip and not _looks_like_tar(data[:512], io.BytesIO(data)):
        return False
    if depth >= state.limits.max_depth:
        state.mark_unknown("nest_depth_limit", entry)
        return True
    state.coverage["nested_archives"] += 1
    stream = io.BytesIO(data)
    if is_zip:
        _scan_zip(state, stream, prefix=entry + "/", depth=depth + 1)
    else:
        _scan_tar(state, stream, prefix=entry + "/", depth=depth + 1)
    return True


class _NameTracker:
    def __init__(self, state: _InputState) -> None:
        self.state = state
        self.exact: set[str] = set()
        self.folded: dict[str, str] = {}

    def check(self, name: str, entry: str) -> None:
        normalized = "/".join(_normalized_parts(name))
        folded = unicodedata.normalize("NFC", normalized).casefold()
        if name in self.exact:
            self.state.add(entry, "name", "archive-structure", "duplicate-name", BLOCKING)
        elif folded in self.folded and self.folded[folded] != name:
            self.state.add(entry, "name", "archive-structure", "case-collision-name", BLOCKING)
        self.exact.add(name)
        self.folded.setdefault(folded, name)


_ZIP_RECORD_SIGNATURES = {b"PK\x03\x04", b"PK\x01\x02", b"PK\x05\x06", b"PK\x06\x06", b"PK\x06\x07"}


def _zip_end_record(stream: IO[bytes]) -> tuple[int, list[str]]:
    """Locate the end-of-central-directory record; report bytes ``zipfile`` never reads.

    Bytes before the first local header or after the end record are reported (the
    archive is then incomplete) rather than called covered. Returns the end record's
    offset (-1 when it cannot be found) and the problems.
    """
    problems: list[str] = []
    head = stream.read(4)
    size = stream.seek(0, os.SEEK_END)
    window = min(size, 65535 + 22)
    stream.seek(size - window)
    tail = stream.read(window)
    stream.seek(0)
    if head not in {b"PK\x03\x04", b"PK\x05\x06"}:
        problems.append("archive_prefix_data")
    position = tail.rfind(b"PK\x05\x06")
    if position < 0 or position + 22 > len(tail):
        return -1, problems
    (comment_length,) = struct.unpack_from("<H", tail, position + 20)
    if size - window + position + 22 + comment_length != size:
        problems.append("archive_trailing_data")
    return size - window + position, problems


@dataclass
class _Output:
    """Decompressed bytes seen so far; keeps only what lies at or after ``keep_from``."""

    keep_from: int | None = None
    position: int = 0
    kept: bytearray = field(default_factory=bytearray)

    def add(self, data: bytes) -> None:
        if self.keep_from is not None and self.position + len(data) > self.keep_from:
            self.kept += data[max(0, self.keep_from - self.position) :]
        self.position += len(data)


def _drain(decompressor: Any, data: bytes, output: _Output) -> None:
    """Feed ``data`` while keeping each output chunk bounded."""
    if isinstance(decompressor, type(zlib.decompressobj())):
        pending = data
        while pending and not decompressor.eof:
            output.add(decompressor.decompress(pending, _CHUNK))
            pending = decompressor.unconsumed_tail
        return
    output.add(decompressor.decompress(data, _CHUNK))
    while not decompressor.eof and not decompressor.needs_input:
        output.add(decompressor.decompress(b"", _CHUNK))


def _new_decompressor(kind: str) -> Any:
    if kind == "deflate":
        return zlib.decompressobj(-15)
    if kind == "gzip":
        return zlib.decompressobj(31)
    if kind == "bzip2":
        return bz2.BZ2Decompressor()
    return lzma.LZMADecompressor()


def _stream_leftover(
    stream: IO[bytes],
    start: int,
    length: int | None,
    kind: str,
    *,
    multi: bool,
    limit: int,
    deadline: float,
    max_output: int,
    output: _Output | None = None,
) -> tuple[bytes, str]:
    """Raw bytes after the end of a compressed stream within a region.

    ``zipfile``/``tarfile`` stop at the end of the compressed stream and never read
    what follows inside the member or after the stream. Returns (leftover, status):
    ``ok``, ``truncated`` (the stream never ended), ``too_large`` (more than ``limit``
    leftover or kept bytes, or more than ``max_output`` decompressed bytes) or
    ``time_limit`` (past ``deadline``, a ``time.monotonic()`` value). With ``multi``,
    concatenated members of the same format (one stream to tarfile) are decoded in turn.
    ``output`` receives the decompressed bytes (kept only from its ``keep_from`` offset).
    """
    magic = dict(zip(("gzip", "bzip2", "xz"), _COMPRESSED_TAR_MAGIC, strict=True)).get(kind)
    sink = output or _Output()
    stream.seek(start)
    remaining = length
    decompressor = _new_decompressor(kind)
    leftover = b""
    while True:
        if time.monotonic() > deadline:
            return b"", "time_limit"
        if sink.position > max_output:
            return b"", "too_large"
        want = _CHUNK if remaining is None else min(_CHUNK, remaining)
        chunk = stream.read(want) if want > 0 else b""
        if remaining is not None:
            remaining -= len(chunk)
        if not decompressor.eof:
            if not chunk:
                return b"", "truncated"
            _drain(decompressor, chunk, sink)
            if len(sink.kept) > limit:
                return b"", "too_large"
            if not decompressor.eof:
                continue
            leftover = decompressor.unused_data
        else:
            if not chunk:
                return leftover, "ok"
            leftover += chunk
        if multi and magic is not None and leftover.startswith(magic):
            decompressor = _new_decompressor(kind)
            data, leftover = leftover, b""
            _drain(decompressor, data, sink)
            if decompressor.eof:
                leftover = decompressor.unused_data
            continue
        if len(leftover) > limit:
            return b"", "too_large"


def _scan_region(
    state: _InputState,
    stream: IO[bytes],
    start: int,
    end: int,
    entry: str,
    where: str = "archive-gap",
) -> None:
    """Raw-scan bytes that belong to no member (gaps), within the read limits."""
    if end <= start:
        return
    stream.seek(start)
    data = state.read(stream, end - start, entry, exact=True)
    if data is not None and data.strip(b"\0"):
        _scan_raw(state, data, entry, where)


def _zip_data_end(stream: IO[bytes], info: zipfile.ZipInfo, data_end: int, start_dir: int) -> int:
    """End of the member including its data descriptor, or -1 when not provable."""
    if not info.flag_bits & 0x08:
        return data_end
    stream.seek(data_end)
    signed = stream.read(4) == b"PK\x07\x08"
    for size in (16, 24) if signed else (12, 20):
        candidate = data_end + size
        stream.seek(candidate)
        if candidate == start_dir or stream.read(4) in _ZIP_RECORD_SIGNATURES:
            return candidate
    return -1


def _empty_deflate_directory(stream: IO[bytes], info: zipfile.ZipInfo) -> bool:
    """A directory member declared empty whose member region is exactly one complete,
    empty deflate stream: decompresses to 0 bytes, ends inside the region and leaves no
    byte after its end. Anything else is judged as a directory entry with data."""
    if info.file_size != 0 or info.compress_type != zipfile.ZIP_DEFLATED:
        return False
    if info.flag_bits & 0x1 or not 0 < info.compress_size <= 16:
        return False
    position = stream.tell()
    try:
        stream.seek(info.header_offset)
        header = stream.read(30)
        if len(header) < 30 or header[:4] != b"PK\x03\x04":
            return False
        name_length, extra_length = struct.unpack_from("<HH", header, 26)
        stream.seek(info.header_offset + 30 + name_length + extra_length)
        raw = stream.read(info.compress_size)
        if len(raw) != info.compress_size:
            return False
        decompressor = zlib.decompressobj(-15)
        output = decompressor.decompress(raw, 1)
        return (
            output == b""
            and decompressor.eof
            and not decompressor.unused_data
            and not decompressor.unconsumed_tail
        )
    except (OSError, ValueError, struct.error, zlib.error):
        return False
    finally:
        stream.seek(position)


def _check_zip_member_extent(
    state: _InputState, stream: IO[bytes], info: zipfile.ZipInfo, data_start: int, entry: str
) -> None:
    """Bytes inside a member's region that ``zipfile`` did not return: after the end of
    its compressed stream, or past its declared size (stored or decompressed)."""
    if info.compress_type == zipfile.ZIP_STORED:
        if info.compress_size != info.file_size:
            state.add(entry, "name", "archive-structure", "declared-size-mismatch", BLOCKING)
            excess_start = data_start + info.file_size
            excess_end = data_start + info.compress_size
            _scan_region(state, stream, excess_start, excess_end, entry, "member-excess-data")
        return
    if info.compress_type not in {zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2}:
        state.mark_unknown("archive_layout_unverified", entry)
        return
    kind = "deflate" if info.compress_type == zipfile.ZIP_DEFLATED else "bzip2"
    output = _Output(keep_from=info.file_size)
    try:
        leftover, status = _stream_leftover(
            stream,
            data_start,
            info.compress_size,
            kind,
            multi=False,
            limit=state.limits.max_entry_bytes,
            deadline=state.deadline,
            max_output=state.limits.max_entry_bytes,
            output=output,
        )
    except (zlib.error, OSError, EOFError, ValueError):
        leftover, status = b"", "truncated"
    if status == "time_limit":
        state.mark_unknown("time_limit", entry)
        return
    if status == "too_large":
        state.mark_unknown("decompression_limit", entry)
        return
    if status != "ok":
        state.mark_unknown("archive_layout_unverified", entry)
        return
    if output.position != info.file_size:
        state.add(entry, "name", "archive-structure", "declared-size-mismatch", BLOCKING)
        if output.kept:
            _scan_raw(state, bytes(output.kept), entry, "member-excess-data")
    if leftover:
        _scan_raw(state, leftover, entry, "member-trailing-data")


def _scan_zip_layout(
    state: _InputState,
    stream: IO[bytes],
    archive: zipfile.ZipFile,
    container: str,
    prefix: str,
    end_record: int,
    content_read: set[int],
) -> None:
    """Scan every byte of the ZIP that the member reads do not cover.

    Local-header extra fields, bytes after a member's compressed stream, gaps between
    members, and records between the central directory and its end record. Anything
    whose position cannot be proven makes the archive incomplete. A member whose
    decompressed length differs from its declared size blocks, and the bytes past the
    declared size are scanned. Members that were skipped for a limit or error
    (``content_read`` holds the indexes that were read) are not decompressed again:
    they are already reported as unread.
    """
    start_dir = archive.start_dir
    spans: list[tuple[int, int]] = []
    for index, info in enumerate(archive.infolist(), start=1):
        entry = f"{prefix}e{index}"
        stream.seek(info.header_offset)
        header = stream.read(30)
        if len(header) < 30 or header[:4] != b"PK\x03\x04":
            state.mark_unknown("archive_layout_unverified", entry)
            return
        name_length, extra_length = struct.unpack_from("<HH", header, 26)
        stream.seek(info.header_offset + 30 + name_length)
        local_extra = stream.read(extra_length)
        if local_extra:
            _scan_raw(state, local_extra, entry, "local-extra")
        data_start = info.header_offset + 30 + name_length + extra_length
        data_end = data_start + info.compress_size
        if index in content_read:
            _check_zip_member_extent(state, stream, info, data_start, entry)
        end = _zip_data_end(stream, info, data_end, start_dir)
        if end < 0:
            state.mark_unknown("archive_layout_unverified", entry)
            return
        spans.append((info.header_offset, end))
    cursor = min((start for start, _end in spans), default=start_dir)
    for start, end in sorted(spans):
        if start < cursor:
            state.mark_unknown("archive_layout_unverified", container)
            return
        _scan_region(state, stream, cursor, start, container)
        cursor = end
    if cursor > start_dir:
        state.mark_unknown("archive_layout_unverified", container)
        return
    _scan_region(state, stream, cursor, start_dir, container)
    stream.seek(start_dir)
    for _info in archive.infolist():
        record = stream.read(46)
        if len(record) < 46 or record[:4] != b"PK\x01\x02":
            state.mark_unknown("archive_layout_unverified", container)
            return
        name_length, extra_length, comment_length = struct.unpack_from("<HHH", record, 28)
        stream.seek(name_length + extra_length + comment_length, os.SEEK_CUR)
    central_end = stream.tell()
    if end_record < central_end:
        state.mark_unknown("archive_layout_unverified", container)
        return
    _scan_region(state, stream, central_end, end_record, container)


def _scan_zip(state: _InputState, stream: IO[bytes], *, prefix: str, depth: int) -> None:
    container = prefix.rstrip("/")
    end_record, problems = _zip_end_record(stream)
    for problem in problems:
        state.mark_unknown(problem, container)
    try:
        archive = zipfile.ZipFile(stream)
    except (zipfile.BadZipFile, OSError, EOFError, ValueError, NotImplementedError):
        state.mark_unknown("archive_malformed", container)
        return
    with archive:
        if archive.comment:
            _scan_text(state, archive.comment, container, "archive-comment")
        names = _NameTracker(state)
        content_read: set[int] = set()
        for index, info in enumerate(archive.infolist(), start=1):
            entry = f"{prefix}e{index}"
            if not state.admit_entry(entry):
                return
            names.check(info.filename, entry)
            if info.comment:
                _scan_text(state, info.comment, entry, "entry-comment")
            if info.extra:
                _scan_raw(state, info.extra, entry, "central-extra")
            mode = (info.external_attr >> 16) & 0o170000
            if info.is_dir():
                if not (info.file_size or info.compress_size):
                    _scan_name(state, info.filename, entry, None)
                    continue
                if _empty_deflate_directory(stream, info):
                    # Writers such as .NET ZipArchive (build.ps1) store an empty folder as
                    # an empty deflate stream; it carries no bytes (sprint 2, #140).
                    _scan_name(state, info.filename, entry, None)
                    state.add(entry, "name", "archive-structure", "empty-deflate-directory", INFO)
                    continue
                # A name ending in "/" can still carry data: read it like a file.
                state.add(entry, "name", "archive-structure", "directory-entry-with-data", BLOCKING)
            if info.flag_bits & 0x1:
                _scan_name(state, info.filename, entry, None)
                state.add(entry, "name", "archive-structure", "encrypted-entry", REVIEW)
                state.mark_unknown("encrypted_entry", entry)
                continue
            if (
                info.compress_size > 0
                and info.file_size > state.limits.ratio_min_bytes
                and info.file_size / info.compress_size > state.limits.max_ratio
            ):
                _scan_name(state, info.filename, entry, None)
                state.mark_unknown("compression_ratio_limit", entry)
                continue
            try:
                with archive.open(info) as member:
                    data = state.read(member, info.file_size, entry)
            except NotImplementedError:
                state.mark_unknown("unsupported_compression", entry)
                data = None
            except (zipfile.BadZipFile, OSError, EOFError, zlib.error, RuntimeError, ValueError):
                state.mark_unknown("corrupt_entry", entry)
                data = None
            if data is None:
                _scan_name(state, info.filename, entry, None)
                continue
            content_read.add(index)
            if mode == stat.S_IFLNK:
                _scan_name(state, info.filename, entry, None)
                state.add(entry, "name", "archive-structure", "link-entry", REVIEW)
                _scan_text(state, data, entry, "link-target")
                continue
            _scan_entry(state, info.filename, data, entry, depth)
        if end_record < 0:
            state.mark_unknown("archive_layout_unverified", container)
            return
        try:
            _scan_zip_layout(state, stream, archive, container, prefix, end_record, content_read)
        except (OSError, ValueError, struct.error):
            state.mark_unknown("archive_layout_unverified", container)


def _scan_tar(state: _InputState, stream: IO[bytes], *, prefix: str, depth: int) -> None:
    container = prefix.rstrip("/")
    try:
        archive = tarfile.open(fileobj=stream, mode="r:*")  # noqa: SIM115 - closed below
    except _ARCHIVE_ERRORS:
        state.mark_unknown("archive_malformed", container)
        return
    names = _NameTracker(state)
    layout: list[tuple[int, int, int]] = []
    layout_known = True
    try:
        for index, member in enumerate(archive, start=1):
            entry = f"{prefix}e{index}"
            if not state.admit_entry(entry):
                return
            if member.issparse():
                state.mark_unknown("tar_layout_unverified", entry)
                layout_known = False
            stored = member.size if member.isreg() else 0
            layout.append((member.offset, member.offset_data, stored))
            names.check(member.name, entry)
            if member.uname not in {"", "root"} or member.gname not in {"", "root"}:
                state.add(entry, "tar-metadata", "personal-data", "tar-owner-name", REVIEW)
            extra = b"\n".join(
                str(value).encode("utf-8", errors="surrogateescape")
                for key, value in member.pax_headers.items()
                if key not in {"path", "linkpath", "uname", "gname"}
            )
            if extra:
                _scan_text(state, extra, entry, "tar-metadata")
            if member.isdir():
                _scan_name(state, member.name, entry, None)
            elif member.issym() or member.islnk():
                _scan_name(state, member.name, entry, None)
                state.add(entry, "name", "archive-structure", "link-entry", REVIEW)
                _scan_text(
                    state, member.linkname.encode("utf-8", "surrogateescape"), entry, "link-target"
                )
            elif not member.isfile():
                _scan_name(state, member.name, entry, None)
                state.add(entry, "name", "archive-structure", "special-entry", REVIEW)
            else:
                extracted = archive.extractfile(member)
                data = state.read(extracted, member.size, entry) if extracted else None
                if data is None:
                    _scan_name(state, member.name, entry, None)
                else:
                    _scan_entry(state, member.name, data, entry, depth)
        compressed = archive.fileobj is not stream
        if not layout_known:
            return
        cursor = _scan_tar_layout(
            state,
            cast("IO[bytes]", archive.fileobj),
            layout,
            container,
            read_tail=not compressed,
        )
        if compressed and cursor is not None:
            _scan_compressed_tail(state, stream, container, cursor)
    except _ARCHIVE_ERRORS:
        state.mark_unknown("archive_malformed", container)
    finally:
        archive.close()


def _scan_tar_layout(
    state: _InputState,
    stream: IO[bytes],
    layout: list[tuple[int, int, int]],
    entry: str,
    *,
    read_tail: bool,
) -> int | None:
    """Raw-scan the (decompressed) tar bytes that member reads do not cover.

    Header blocks (incl. pax/GNU long-name blocks and their unused bytes), the padding
    after each member's data, gaps between members, and everything after the last
    member up to the end of the decompressed stream (for a compressed tar that tail is
    taken from the decompressor instead, see ``_scan_compressed_tail``). Returns the
    offset where the tail starts, or None when the layout could not be followed.
    """
    cursor = 0
    for offset, offset_data, stored in layout:
        if time.monotonic() > state.deadline:
            state.mark_unknown("time_limit", entry)
            return None
        if offset < cursor or offset_data < offset:
            state.mark_unknown("tar_layout_unverified", entry)
            return None
        _scan_region(state, stream, cursor, offset, entry)
        stream.seek(offset)
        header = state.read(stream, offset_data - offset, entry, exact=True)
        if header is None:
            return None
        _scan_raw(state, header, entry, "tar-header")
        data_end = offset_data + stored
        padded = data_end + (-stored % tarfile.BLOCKSIZE)
        stream.seek(data_end)
        padding = stream.read(padded - data_end)
        if padding.strip(b"\0"):
            _scan_raw(state, padding, entry, "tar-padding")
        cursor = padded
    if read_tail:
        stream.seek(cursor)
        tail = state.read(stream, 0, entry)
        if tail is not None and tail.strip(b"\0"):
            _scan_raw(state, tail, entry, "trailing-data")
    return cursor


def _scan_compressed_tail(state: _InputState, stream: IO[bytes], entry: str, cursor: int) -> None:
    """Data after the tar's last member inside the compressed stream, and raw bytes after
    the compressed stream; tarfile reads neither."""
    stream.seek(0)
    head = stream.read(6)
    kinds = {b"\x1f\x8b": "gzip", b"BZh": "bzip2", b"\xfd7zXZ\x00": "xz"}
    kind = next((k for magic, k in kinds.items() if head.startswith(magic)), None)
    if kind is None:
        state.mark_unknown("tar_layout_unverified", entry)
        return
    output = _Output(keep_from=cursor)
    try:
        leftover, status = _stream_leftover(
            stream,
            0,
            None,
            kind,
            multi=True,
            limit=state.limits.max_entry_bytes,
            deadline=state.deadline,
            max_output=state.limits.max_total_bytes,
            output=output,
        )
    except (zlib.error, OSError, EOFError, ValueError, LZMAError):
        leftover, status = b"", "truncated"
    if status == "time_limit":
        state.mark_unknown("time_limit", entry)
        return
    if status == "too_large":
        state.mark_unknown("decompression_limit", entry)
        return
    if status != "ok":
        state.mark_unknown("archive_malformed", entry)
        return
    for data in (bytes(output.kept), leftover):
        if data.strip(b"\0") and state.admit_bytes(len(data), entry):
            state.total_bytes += len(data)
            _scan_raw(state, data, entry, "trailing-data")


def _is_link_or_reparse(info: os.stat_result) -> bool:
    attributes = getattr(info, "st_file_attributes", 0)
    return stat.S_ISLNK(info.st_mode) or bool(attributes & 0x400)  # FILE_ATTRIBUTE_REPARSE_POINT


def _open_regular(path: Path) -> IO[bytes]:
    """Open a regular file without following a link at its final component."""
    if _is_link_or_reparse(os.lstat(path)):
        raise ScanError("input_is_link")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags)
    handle = os.fdopen(descriptor, "rb")
    if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
        handle.close()
        raise ScanError("input_not_regular_file")
    return handle


def _scan_directory(state: _InputState, root: Path) -> None:
    index = 0
    stack: list[tuple[Path, str]] = [(root, "")]
    while stack:
        directory, relative = stack.pop()
        try:
            with os.scandir(directory) as iterator:
                children = sorted(iterator, key=lambda item: item.name)
        except OSError:
            state.mark_unknown("directory_unreadable")
            continue
        pending: list[tuple[Path, str]] = []
        for child in children:
            index += 1
            entry = f"e{index}"
            name = f"{relative}{child.name}"
            if not state.admit_entry(entry):
                return
            try:
                info = child.stat(follow_symlinks=False)
            except OSError:
                state.mark_unknown("entry_unreadable", entry)
                continue
            is_junction = getattr(child, "is_junction", lambda: False)()
            if is_junction or _is_link_or_reparse(info):
                _scan_name(state, name, entry, None)
                state.add(entry, "name", "archive-structure", "link-entry", REVIEW)
                try:
                    target = os.readlink(child.path)
                except OSError:
                    state.mark_unknown("link_unreadable", entry)
                else:
                    _scan_text(state, os.fsencode(target), entry, "link-target")
            elif stat.S_ISDIR(info.st_mode):
                _scan_name(state, name + "/", entry, None)
                pending.append((Path(child.path), name + "/"))
            elif stat.S_ISREG(info.st_mode):
                data: bytes | None = None
                try:
                    with _open_regular(Path(child.path)) as handle:
                        data = state.read(handle, info.st_size, entry)
                except (OSError, ScanError):
                    state.mark_unknown("entry_unreadable", entry)
                if data is None:
                    _scan_name(state, name, entry, None)
                else:
                    _scan_entry(state, name, data, entry, 0)
            else:
                _scan_name(state, name, entry, None)
                state.add(entry, "name", "archive-structure", "special-entry", REVIEW)
                state.mark_unknown("special_file", entry)
        stack.extend(reversed(pending))


def _sha256(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with _open_regular(path) as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def _refuse_directory(root: Path) -> None:
    resolved = root.resolve()
    home = Path.home().resolve()
    if resolved == Path(resolved.anchor) or resolved == home or home.is_relative_to(resolved):
        raise ScanError("input_is_broad_root")
    data_root = os.environ.get("UTTERAN_DATA_ROOT")
    if data_root:
        candidate = Path(data_root).resolve()
        if (
            resolved == candidate
            or resolved.is_relative_to(candidate)
            or (candidate.is_relative_to(resolved))
        ):
            raise ScanError("input_is_user_data_root")


def _scan_file(state: _InputState, path: Path) -> str:
    with _open_regular(path) as handle:
        head = handle.read(2)
        handle.seek(0)
        if head[:2] == b"MZ":
            kind = "pe"
        elif zipfile.is_zipfile(handle):
            kind = "zip"
        else:
            handle.seek(0)
            kind = "tar" if _looks_like_tar(handle.read(512), handle) else "file"
        handle.seek(0)
        if kind == "zip":
            _scan_zip(state, handle, prefix="", depth=1)
        elif kind == "tar":
            _scan_tar(state, handle, prefix="", depth=1)
        elif state.admit_entry("e1"):
            data = state.read(handle, os.fstat(handle.fileno()).st_size, "e1")
            if data is not None:
                _scan_entry(state, None, data, "e1", 0)
    return kind


def _scan_one(
    input_id: str, path: Path, limits: Limits, expect_sha256: str | None
) -> tuple[dict[str, Any], _InputState | None]:
    record: dict[str, Any] = {"id": input_id}
    state = _InputState(input_id, limits, time.monotonic() + limits.max_seconds)
    try:
        try:
            info = os.lstat(path)
        except OSError as exc:
            raise ScanError("input_unreadable") from exc
        if _is_link_or_reparse(info):
            raise ScanError("input_is_link")
        if stat.S_ISDIR(info.st_mode):
            _refuse_directory(path)
            if expect_sha256:
                raise ScanError("sha256_not_applicable_to_directory")
            record.update(kind="directory", sha256=None, size=None)
            _scan_directory(state, path)
        elif stat.S_ISREG(info.st_mode):
            before, size = _sha256(path)
            if expect_sha256 and before != expect_sha256.lower():
                raise ScanError("sha256_mismatch")
            kind = _scan_file(state, path)
            after, _size = _sha256(path)
            if after != before:
                raise ScanError("input_changed_during_scan")
            record.update(kind=kind, sha256=before, size=size)
        else:
            raise ScanError("input_not_regular_file")
    except ScanError as error:
        record.update(status="refused", error=error.code)
        return record, None
    except OSError:
        record.update(status="refused", error="input_unreadable")
        return record, None
    record.update(
        status="incomplete" if state.unknown else "complete",
        coverage=dict(sorted(state.coverage.items())),
        unknown=dict(sorted(state.unknown.items())),
        unknown_entries={k: v for k, v in sorted(state.unknown_entries.items()) if v},
    )
    return record, state


def scan_inputs(
    inputs: Sequence[Path],
    *,
    limits: Limits | None = None,
    expect_sha256: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Scan explicit inputs and return a value-free report."""
    limits = limits or Limits()
    if expect_sha256 and len(expect_sha256) != len(inputs):
        raise ScanError("expect_sha256_count_mismatch")
    records: list[dict[str, Any]] = []
    findings: list[dict[str, Any]] = []
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # stdlib warnings can quote member names
        for number, path in enumerate(inputs, start=1):
            expected = expect_sha256[number - 1] if expect_sha256 else None
            record, state = _scan_one(f"in{number}", path, limits, expected)
            records.append(record)
            if state is None:
                continue
            for (entry, where, category, detector, severity), count in sorted(
                state.findings.items()
            ):
                findings.append(
                    {
                        "input": state.input_id,
                        "entry": entry,
                        "where": where,
                        "category": category,
                        "detector": detector,
                        "severity": severity,
                        "count": count,
                    }
                )
    severities: Counter[str] = Counter()
    by_detector: Counter[str] = Counter()
    for finding in findings:
        severities[finding["severity"]] += finding["count"]
        by_detector[f"{finding['severity']}:{finding['category']}:{finding['detector']}"] += (
            finding["count"]
        )
    if any(record["status"] == "refused" for record in records):
        verdict = "error"
    elif severities[BLOCKING]:
        verdict = "blocking"
    elif any(record["status"] == "incomplete" for record in records):
        verdict = "incomplete"
    else:
        verdict = "clean"
    return {
        "schema_version": 1,
        "tool": "public_artifact_scan",
        "privacy": "values, member names, paths, input names and exception text are omitted",
        "verdict": verdict,
        "limits": asdict(limits),
        "inputs": records,
        "summary": {
            "inputs": len(records),
            "incomplete_inputs": sum(r["status"] == "incomplete" for r in records),
            "refused_inputs": sum(r["status"] == "refused" for r in records),
            "findings": len(findings),
            "blocking": severities[BLOCKING],
            "review": severities[REVIEW],
            "info": severities[INFO],
            "counts_by_detector": dict(sorted(by_detector.items())),
        },
        "findings": findings[:MAX_REPORT_FINDINGS],
        "findings_truncated": max(0, len(findings) - MAX_REPORT_FINDINGS),
    }


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        del message  # may quote argument values such as paths
        print("public-artifact-scan: error code=usage", file=sys.stderr)
        raise SystemExit(EXIT_ERROR)


def _report_target_allowed(report: Path, inputs: Sequence[Path]) -> bool:
    target = report.resolve()
    for path in inputs:
        resolved = path.resolve()
        if target == resolved or (path.is_dir() and target.is_relative_to(resolved)):
            return False
    return True


def main(argv: list[str] | None = None) -> int:
    parser = _Parser(description="Scan public distribution artifacts (value-free report).")
    parser.add_argument("--input", type=Path, action="append", required=True)
    parser.add_argument("--expect-sha256", action="append", default=None)
    parser.add_argument("--report", type=Path, help="write the redacted JSON report here")
    parser.add_argument(
        "--fail-on-findings", action="store_true", help="return 1 on a blocking finding"
    )
    args = parser.parse_args(argv)
    try:
        if args.report and not _report_target_allowed(args.report, args.input):
            raise ScanError("report_inside_input")
        report = scan_inputs(args.input, expect_sha256=args.expect_sha256)
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
    except ScanError as error:
        print(f"public-artifact-scan: error code={error.code}", file=sys.stderr)
        return EXIT_ERROR
    except Exception:  # never let a traceback or exception text reach the logs
        print("public-artifact-scan: error code=internal_error", file=sys.stderr)
        return EXIT_ERROR
    summary = report["summary"]
    print(
        "public-artifact-scan: "
        f"verdict={report['verdict']} inputs={summary['inputs']} "
        f"incomplete={summary['incomplete_inputs']} refused={summary['refused_inputs']} "
        f"blocking={summary['blocking']} review={summary['review']} info={summary['info']}"
    )
    for record in report["inputs"]:
        print(
            f"  {record['id']} kind={record.get('kind', '-')} status={record['status']} "
            f"sha256={record.get('sha256') or '-'} "
            f"unknown={','.join(sorted(record.get('unknown', {}))) or '-'}"
            + (f" error={record['error']}" if "error" in record else "")
        )
    print("values and member names are intentionally omitted; use --report for entry indexes")
    verdict = report["verdict"]
    if verdict == "error":
        return EXIT_ERROR
    if verdict == "blocking" and args.fail_on_findings:
        return EXIT_BLOCKING
    if verdict == "incomplete" or any(r["status"] == "incomplete" for r in report["inputs"]):
        return EXIT_INCOMPLETE
    return EXIT_CLEAN


if __name__ == "__main__":
    sys.exit(main())
