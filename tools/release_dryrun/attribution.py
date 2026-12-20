"""Attribute every blocking artifact-scan hit of one build to where it came from (sprint 2).

``tools/public_artifact_scan.py`` reports *that* an entry holds an e-mail address or a user
path, never the value or the entry name. A Windows build carries upstream code whose own
text holds such strings (author credits in the Python standard library and in third-party
packages, PDB paths inside third-party DLLs, license notices). This module re-reads the
same build on the runner, recomputes the scanner's blocking matches in memory with the
scanner's own patterns and exemptions, and explains each one only with proof from the same
run:

* ``upstream-source:<top>``: a byte-compiled module (PYZ / ``base_library.zip``) whose source
  file, taken from PyInstaller's build record or the build interpreter's stdlib, is outside
  the repository and contains the matched value verbatim;
* ``upstream-file:<top>``: a collected file byte-identical to its original in the build venv
  or the build interpreter;
* ``license-notice``: a ``THIRD_PARTY_LICENSES`` file (verified separately against its
  originals by ``notices.py``);
* ``repo-tracked``: a repository file shipped as is (identical to the git blob at HEAD;
  covered by the tracked-file scanner gates);
* ``compressed-coincidence:pyinstaller`` / ``compressed-coincidence:inno-setup``: every
  occurrence of the value in ``utteran-gui.exe`` or the installer lies inside one compressed
  stream of the exact embedded layout (``embedded.py``) that decodes completely and whose
  decoded bytes do not contain the value, so the match is an accident of compressed bytes;
* ``pyinstaller-stored-entry``: inside a stored PyInstaller entry, whose decoded copy is
  scanned and attributed in the same gate (``pyinstaller_payload.py``);
* ``stored-copy-of-attributed-payload:inno-setup``: inside the literal data of an LZMA2
  uncompressed chunk of the installer, and the installer payload mirror (exactly the files
  the installer compiles) explains the same value (:class:`PayloadValues`).

Anything else, any match in the repository's own code and any mismatch between this count
and the scanner's blocking count is ``unexplained`` and fails the gate. Labels are fixed
bucket words or component names known from this build's records (distributions installed
in the build venv and their RECORD top-level names, the standard library module list, the
repository's tracked top-level names); any other name is reported as ``other``. Values, file
names and paths never leave this module; embedded evidence is region kinds and offsets.
"""

from __future__ import annotations

import ast
import hashlib
import io
import re
import subprocess
import sys
import zipfile
from collections import Counter
from collections.abc import Container, Iterator
from pathlib import Path, PurePosixPath
from types import ModuleType
from typing import Any

from .embedded import Layout, explain, inno_layout, occurrences, pyinstaller_layout

_LABEL = re.compile(r"^[A-Za-z0-9_.-]{1,40}$")
_PAYLOAD_NAME = re.compile(r"^\d{5}-[A-Za-z0-9_]-(?P<module>.+)$")
MAX_TOC_BYTES = 64 * 1024**2
# Fixed words that are labels on their own (not names taken from the build).
FIXED_LABELS = frozenset(
    {"stdlib", "python-runtime", "top-level-file", "THIRD_PARTY_LICENSES", "_internal"}
)
MAX_EVIDENCE = 32


def blocking_matches(
    scanner: ModuleType, data: bytes, *, name: str | None
) -> Iterator[tuple[str, bytes, str]]:
    """(detector, value, view) for each match the scanner counts as blocking in ``data``."""
    license_context = name is not None and scanner._is_license_name(name)
    pinned = scanner._is_pinned_notice(name, data)
    views = [("content", data)] + [("utf16le", view) for view in scanner._utf16le_views(data)]
    for view_name, view in views:
        for pattern in scanner.SCAN.PATTERNS:
            if not pattern.blocking:
                continue
            for match in pattern.regex.finditer(view):
                value = match.group(0)
                if pattern.placeholders_allowed and scanner.SCAN._is_placeholder(
                    pattern.name, value
                ):
                    continue
                if pattern.name == "email-address" and (pinned and view_name == "content"):
                    continue
                if pattern.name == "absolute-user-path" and scanner._ci_runner_path(value):
                    continue
                if (
                    pattern.name == "email-address"
                    and license_context
                    and scanner._copyright_line(view, match.start(), match.end())
                ):
                    continue
                yield pattern.name, value, view_name


def name_matches(scanner: ModuleType, name: str) -> int:
    return sum(
        1 for _ in blocking_matches(scanner, name.encode("utf-8", "surrogateescape"), name=None)
    )


def _toc_sources(path: Path) -> dict[str, str]:
    """``{entry name: source path}`` from a PyInstaller ``*.toc`` build record."""
    try:
        if path.stat().st_size > MAX_TOC_BYTES:
            return {}
        tree = ast.literal_eval(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, SyntaxError, MemoryError, RecursionError):
        return {}
    found: dict[str, str] = {}

    def walk(node: object) -> None:
        if isinstance(node, (list, tuple)):
            if len(node) == 3 and all(isinstance(i, str) for i in node) and node[2].isupper():
                found.setdefault(node[0], node[1])
                return
            for item in node:
                walk(item)

    walk(tree)
    return found


class Context:
    """Where the originals of this build live (all on the build runner)."""

    def __init__(self, root: Path, scanner: ModuleType) -> None:
        self.root = root.resolve()
        self.scanner = scanner
        venv = self.root / ".venvs" / "win-gui-build"
        self.site = venv / "Lib" / "site-packages"
        home = ""
        try:
            for line in (venv / "pyvenv.cfg").read_text(encoding="utf-8").splitlines():
                key, _, value = line.partition("=")
                if key.strip() == "home":
                    home = value.strip()
        except OSError:
            pass
        self.home = Path(home) if home else None
        self.sources: dict[str, dict[str, str]] = {
            flavor: {
                **_toc_sources(self.root / work / "PKG-00.toc"),
                **_toc_sources(self.root / work / "PYZ-00.toc"),
            }
            for flavor, work in (("installer", "build/gui"), ("portable", "build/portable/gui"))
        }
        self._tracked: dict[str, str] | None = None
        self._known: frozenset[str] | None = None

    # --- labels ---------------------------------------------------------------------

    def known(self) -> frozenset[str]:
        """Component names this build's own records vouch for (#145 review P2)."""
        if self._known is None:
            names = set(FIXED_LABELS) | set(sys.stdlib_module_names)
            try:
                dists = sorted(self.site.glob("*.dist-info")) if self.site.is_dir() else []
            except OSError:
                dists = []
            for dist in dists:
                names.add(dist.name)
                try:
                    record = (dist / "RECORD").read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError):
                    continue
                for line in record.splitlines():
                    top = line.split(",", 1)[0].replace("\\", "/").split("/", 1)[0]
                    if top and top not in {".", ".."}:
                        names.add(top)
            for path in self.tracked():
                parts = path.split("/")
                names.add(parts[0])
                if parts[0] == "src" and len(parts) > 2:
                    names.add(parts[1])
            self._known = frozenset(n for n in names if _LABEL.fullmatch(n))
        return self._known

    def component(self, name: str) -> str:
        return name if name in self.known() else "other"

    def label(self, prefix: str, name: str) -> str:
        return f"{prefix}:{self.component(name)}"

    # --- provenance helpers -----------------------------------------------------------

    def _own(self, path: Path) -> bool:
        try:
            resolved = path.resolve()
        except OSError:
            return True
        return resolved.is_relative_to(self.root) and not resolved.is_relative_to(
            self.root / ".venvs"
        )

    def _top(self, path: Path) -> str:
        resolved = path.resolve()
        if resolved.is_relative_to(self.site.resolve()):
            return self.label("upstream-source", resolved.relative_to(self.site.resolve()).parts[0])
        return "upstream-source:stdlib"

    def stdlib_source(self, module: str) -> Path | None:
        if self.home is None:
            return None
        parts = module.split(".")
        for candidate in (
            self.home.joinpath("Lib", *parts).with_suffix(".py"),
            self.home.joinpath("Lib", *parts, "__init__.py"),
        ):
            if candidate.is_file():
                return candidate
        loader = self.site / "PyInstaller" / "loader" / f"{module}.py"
        return loader if loader.is_file() else None

    def module_source(self, flavor: str, module: str) -> Path | None:
        recorded = self.sources.get(flavor, {}).get(module)
        if recorded:
            path = Path(recorded)
            if path.suffix == ".py" and path.is_file():
                return path
        return self.stdlib_source(module)

    def tracked(self) -> dict[str, str]:
        if self._tracked is None:
            try:
                out = subprocess.run(
                    ["git", "ls-files", "-s", "-z"],
                    cwd=self.root,
                    capture_output=True,
                    check=True,
                    timeout=120,
                ).stdout
            except (OSError, subprocess.SubprocessError):
                out = b""
            self._tracked = {}
            for record in out.split(b"\0"):
                if b"\t" in record:
                    meta, name = record.split(b"\t", 1)
                    self._tracked[name.decode("utf-8", "surrogateescape")] = meta.split()[
                        1
                    ].decode()
        return self._tracked

    def repo_identical(self, repo_rel: str, data: bytes) -> bool:
        blob = self.tracked().get(repo_rel)
        if blob is None:
            return False
        header = f"blob {len(data)}\0".encode()
        return hashlib.sha1(header + data).hexdigest() == blob

    def original_identical(self, rel: str, data: bytes) -> str | None:
        digest = hashlib.sha256(data).digest()
        candidates = [self.site / rel]
        if self.home is not None:
            name = PurePosixPath(rel).name
            candidates += [self.home / rel, self.home / "DLLs" / name, self.home / name]
        for candidate in candidates:
            try:
                if (
                    candidate.is_file()
                    and hashlib.sha256(candidate.read_bytes()).digest() == digest
                ):
                    if candidate.resolve().is_relative_to(self.site.resolve()):
                        return self.label("upstream-file", PurePosixPath(rel).parts[0])
                    return "upstream-file:python-runtime"
            except OSError:
                continue
        return None


def _code_strings(code: object, out: list[str]) -> None:
    for constant in getattr(code, "co_consts", ()):
        if isinstance(constant, str):
            out.append(constant)
        elif isinstance(constant, bytes):
            out.append(constant.decode("utf-8", "replace"))
        elif isinstance(constant, (tuple, frozenset)):
            _code_strings(type("C", (), {"co_consts": tuple(constant)})(), out)
        elif hasattr(constant, "co_consts"):
            _code_strings(constant, out)


def _values_in(
    source: Path, values: list[bytes], scanner: ModuleType | None = None, detector: str = ""
) -> bool:
    """Every value occurs in the source text, or comes from a string constant of the source
    compiled without running it.

    Escaped literals (``"C:\\\\Users\\\\..."``) compile to the value. In a byte-compiled
    file a path match may run past the end of its string into the following marshal bytes
    (the pattern stops only at whitespace, quotes, colons and separators); such a value is
    explained when the same pattern matches a compiled constant up to that constant's end
    and the value starts with that match, so the whole user/account part is upstream text.
    """
    try:
        text = source.read_bytes()
    except OSError:
        return False
    missing = [value for value in values if value not in text]
    if not missing:
        return True
    try:
        code = compile(text, str(source), "exec", dont_inherit=True)
    except (SyntaxError, ValueError, MemoryError, RecursionError):
        return False
    strings: list[str] = []
    _code_strings(code, strings)
    ending: list[bytes] = []
    if scanner is not None and detector:
        patterns = [p for p in scanner.SCAN.PATTERNS if p.name == detector]
        for item in strings:
            encoded = item.encode("utf-8", "surrogateescape")
            for pattern in patterns:
                ending += [
                    m.group(0) for m in pattern.regex.finditer(encoded) if m.end() == len(encoded)
                ]
    for value in missing:
        decoded = value.decode("utf-8", "replace")
        if any(decoded in item for item in strings):
            continue
        if any(prefix and value.startswith(prefix) for prefix in ending):
            continue
        return False
    return True


class PayloadValues:
    """Values the installer payload mirror explains, for literal LZMA2 data (#145 review P1).

    The literal data of an LZMA2 uncompressed chunk is a byte-for-byte copy of files the
    installer compiles, read without their names. A value there is explained when, in the
    payload mirror of the same build (exactly those files):

    * the mirror scan found and attributed the same value (``attributed``); or
    * every mirror file holding it explains it on its own: inside the compressed data of a
      deflated ZIP member whose decoded bytes lack it (the scanner reads ZIP members, not
      their compressed bytes), or inside a scanner match of that file that is explained,
      that is attributed by the mirror scan or (license files and the pinned Rust notice,
      ``THIRD_PARTY_LICENSES`` only when ``notices.py`` verified the folder) not counted as
      blocking in that file's context. The literal may be cut by an LZMA2 chunk boundary,
      so it may be part of such a match.

    ``reasons`` keeps a fixed code per value (never the value) for the report.
    In memory only.
    """

    OK = frozenset({"attributed", "mirror-proven"})

    def __init__(
        self,
        base: Path | None,
        attributed: frozenset[bytes],
        scanner: ModuleType | None = None,
        notices_verified: bool = False,
    ) -> None:
        self.base = base
        self.attributed = attributed
        self.scanner = scanner
        self.notices_verified = notices_verified
        self.reasons: dict[bytes, str] = {}

    def __contains__(self, needle: object) -> bool:
        if not isinstance(needle, bytes):
            return False
        if needle not in self.reasons:
            self.reasons[needle] = self._classify(needle)
        return self.reasons[needle] in self.OK

    def _classify(self, needle: bytes) -> str:
        if needle in self.attributed:
            return "attributed"
        if self.base is None:
            return "not-in-mirror"
        found = False
        for path in sorted(self.base.rglob("*")):
            if not path.is_file() or path.is_symlink():
                continue
            data = path.read_bytes()
            offsets = occurrences(data, needle)
            if not offsets:
                continue
            found = True
            if data[:4] in {b"PK\x03\x04", b"PK\x05\x06"}:
                ranges = _deflated_ranges(data, needle)
                if ranges is None or not all(
                    any(start <= o and o + len(needle) <= end for start, end in ranges)
                    for o in offsets
                ):
                    return "zip-member-other"
            elif not self._exempt_in_context(data, path.relative_to(self.base).as_posix(), needle):
                return "unattributed-in-file:" + self._detail(
                    data, path.relative_to(self.base).as_posix(), needle
                )
        return "mirror-proven" if found else "not-in-mirror"

    def _exempt_in_context(self, data: bytes, rel: str, needle: bytes) -> bool:
        """Every occurrence of ``needle`` in this mirror file lies inside one scanner match
        that the file explains: a value the mirror scan attributed, or (license files and
        the pinned notice only) a match the scanner does not count as blocking there. An
        LZMA2 chunk boundary can cut a literal, so the needle may be part of such a match."""
        scanner = self.scanner
        if scanner is None:
            return False
        license_file = scanner._is_license_name(rel) or scanner._is_pinned_notice(rel, data)
        if rel.split("/")[0] == "THIRD_PARTY_LICENSES" and not self.notices_verified:
            license_file = False
        blocking = {v for _d, v, w in blocking_matches(scanner, data, name=rel) if w == "content"}
        spans: list[tuple[int, int]] = []
        for pattern in scanner.SCAN.PATTERNS:
            if not pattern.blocking:
                continue
            for match in pattern.regex.finditer(data):
                value = match.group(0)
                if value in self.attributed or (license_file and value not in blocking):
                    spans.append((match.start(), match.end()))
        offsets = occurrences(data, needle)
        return bool(offsets) and all(
            any(start <= o and o + len(needle) <= end for start, end in spans) for o in offsets
        )

    def _detail(self, data: bytes, rel: str, needle: bytes) -> str:
        """Fixed sub-code: is the value inside any scanner match of the file, and is the file
        a license file (no value, no name)."""
        scanner = self.scanner
        if scanner is None:
            return "no-scanner"
        inside = any(
            match.start() <= o and o + len(needle) <= match.end()
            for pattern in scanner.SCAN.PATTERNS
            if pattern.blocking
            for match in pattern.regex.finditer(data)
            for o in occurrences(data, needle)
        )
        license_file = scanner._is_license_name(rel) or scanner._is_pinned_notice(rel, data)
        return f"{'inside' if inside else 'outside'}-match:{'license' if license_file else 'other'}"


def _deflated_ranges(data: bytes, needle: bytes) -> list[tuple[int, int]] | None:
    """Compressed-data ranges of deflated members whose decoded bytes lack ``needle``."""
    ranges: list[tuple[int, int]] = []
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            for info in archive.infolist():
                if info.compress_type != zipfile.ZIP_DEFLATED:
                    continue
                header = data[info.header_offset : info.header_offset + 30]
                if len(header) < 30 or header[:4] != b"PK\x03\x04":
                    return None
                name_length, extra_length = (
                    int.from_bytes(header[26:28], "little"),
                    int.from_bytes(header[28:30], "little"),
                )
                start = info.header_offset + 30 + name_length + extra_length
                if needle not in archive.read(info):
                    ranges.append((start, start + info.compress_size))
    except (zipfile.BadZipFile, OSError, ValueError, RuntimeError, EOFError):
        return None
    return ranges


def _needle(value: bytes, view: str) -> bytes:
    return value if view == "content" else value.decode("utf-8", "replace").encode("utf-16-le")


def _embedded(
    data: bytes,
    hits: list[tuple[str, bytes, str]],
    layout: Layout,
    evidence: dict[str, Any] | None,
    attributed: Container[bytes] = (),
    explained_out: set[tuple[bytes, str]] | None = None,
) -> Counter[tuple[str, str]]:
    """Explain raw exe/installer hits only by the exact embedded layout (#145 review P1)."""
    counts: Counter[tuple[str, str]] = Counter()
    explained: dict[bytes, tuple[str, list[tuple[str, int]]]] = {}
    for detector, value, view in hits:
        needle = _needle(value, view)
        if needle not in explained:
            explained[needle] = explain(layout, data, needle, attributed)
        bucket, where = explained[needle]
        if layout.findings:
            bucket = "unexplained"
        if (
            isinstance(attributed, PayloadValues)
            and where
            and where[0][0].startswith("literal-not-attributed:")
        ):
            # A fixed code for why the payload mirror does not explain it (no value).
            where = [(f"literal-not-attributed:{attributed.reasons.get(needle, '-')}", where[0][1])]
        counts[(detector, bucket)] += 1
        if explained_out is not None and bucket != "unexplained":
            # e.g. the exe inside the installer payload: its proven bytes are copied
            # literally into the installer's LZMA2 data when they do not compress.
            explained_out.add((needle, bucket))
        if evidence is not None:
            matches = evidence.setdefault("matches", [])
            if len(matches) < MAX_EVIDENCE:
                matches.append(
                    {
                        "detector": detector,
                        "view": view,
                        "bucket": bucket,
                        "regions": [{"kind": k, "offset": o} for k, o in where[:8]],
                    }
                )
    if evidence is not None:
        known = set(evidence.get("layout_findings", []))
        evidence["layout_findings"] = sorted(known | set(layout.findings))
        kinds = evidence.setdefault("regions", {})
        for region in layout.regions:
            kinds[region.kind] = kinds.get(region.kind, 0) + 1
    return counts


def attribute_file(
    ctx: Context,
    data: bytes,
    *,
    name: str | None,
    kind: str,
    flavor: str,
    evidence: dict[str, Any] | None = None,
    attributed: Container[bytes] = (),
    explained_out: set[tuple[bytes, str]] | None = None,
) -> Counter[tuple[str, str]]:
    """Counter of (detector, bucket) for one file's blocking content matches.

    ``explained_out`` collects (stored needle, bucket) of each explained hit, in memory only;
    ``attributed`` is such a set of needles from the installer payload mirror, handed to the
    raw installer's layout proof.

    ``kind``: ``staging`` (relative name inside a GUI staging tree or installer payload),
    ``payload`` (a pyinstaller_payload.py output file name), ``raw-exe`` or ``raw-installer``.
    """
    hits = list(blocking_matches(ctx.scanner, data, name=name))
    counts: Counter[tuple[str, str]] = Counter()
    if not hits:
        return counts
    bucket = "unexplained"
    if kind == "raw-exe" or (kind == "staging" and name and name.endswith("utteran-gui.exe")):
        return _embedded(data, hits, pyinstaller_layout(data), evidence, (), explained_out)
    if kind == "raw-installer":
        return _embedded(data, hits, inno_layout(data), evidence, attributed)
    if kind == "payload" and name:
        match = _PAYLOAD_NAME.match(PurePosixPath(name).name)
        source = ctx.module_source(flavor, match.group("module")) if match else None
        if match:
            # Public top-level module name only, so a reviewer can find the upstream file.
            bucket = ctx.label("unexplained", match.group("module").split(".")[0])
        if (
            source is not None
            and not ctx._own(source)
            and all(_values_in(source, [v], ctx.scanner, d) for d, v, _w in hits)
        ):
            bucket = ctx._top(source)
        elif source is not None and ctx._own(source):
            bucket = "own-code"
    elif kind == "staging" and name:
        rel = name.replace("\\", "/")
        parts = PurePosixPath(rel).parts
        if parts and parts[0] == "THIRD_PARTY_LICENSES":
            bucket = "license-notice"
        elif parts and parts[0] == "_internal":
            bucket = ctx.original_identical("/".join(parts[1:]), data) or "unexplained"
        elif ctx.repo_identical(rel, data):
            bucket = "repo-tracked"
    for detector, value, view in hits:
        counts[(detector, bucket)] += 1
        if (
            explained_out is not None
            and not bucket.startswith("unexplained")
            and bucket != ("own-code")
        ):
            explained_out.add((_needle(value, view), bucket))
    return counts


def attribute_member(
    ctx: Context, zip_name: str, member: str, data: bytes
) -> Counter[tuple[str, str]]:
    """``base_library.zip``-style member: a byte-compiled stdlib module."""
    hits = list(blocking_matches(ctx.scanner, data, name=member))
    counts: Counter[tuple[str, str]] = Counter()
    if not hits:
        return counts
    bucket = "unexplained"
    if zip_name.endswith("base_library.zip") and member.endswith(".pyc"):
        module = member[: -len(".pyc")].replace("/", ".").removesuffix(".__init__")
        source = ctx.stdlib_source(module)
        if (
            source is not None
            and not ctx._own(source)
            and _values_in(source, [v for _d, v, _w in hits])
        ):
            bucket = "upstream-source:stdlib"
    for detector, _value, _view in hits:
        counts[(detector, bucket)] += 1
    return counts


def attribute_tree(
    ctx: Context,
    base: Path,
    *,
    kind: str,
    flavor: str,
    evidence: dict[str, Any] | None = None,
    explained_out: set[tuple[bytes, str]] | None = None,
) -> tuple[Counter[tuple[str, str]], int]:
    """Attribute every file of a staging/payload tree. Returns (counts, name-level hits)."""
    counts: Counter[tuple[str, str]] = Counter()
    name_hits = 0
    for path in sorted(base.rglob("*")):
        rel = path.relative_to(base).as_posix()
        name_hits += name_matches(ctx.scanner, rel + ("/" if path.is_dir() else ""))
        if not path.is_file() or path.is_symlink():
            continue
        data = path.read_bytes()
        if data[:4] in {b"PK\x03\x04", b"PK\x05\x06"}:
            try:
                with zipfile.ZipFile(io.BytesIO(data)) as archive:
                    for info in archive.infolist():
                        name_hits += name_matches(ctx.scanner, info.filename)
                        if not info.is_dir():
                            counts += attribute_member(ctx, rel, info.filename, archive.read(info))
            except (zipfile.BadZipFile, OSError, ValueError, RuntimeError):
                counts[("archive", "unexplained")] += 1
            continue
        counts += attribute_file(
            ctx,
            data,
            name=rel,
            kind=kind,
            flavor=flavor,
            evidence=evidence,
            explained_out=explained_out,
        )
    return counts, name_hits


def review_labels(ctx: Context, base: Path, *, kind: str) -> Counter[str]:
    """Value-free ``detector:label`` counts of review-level hits (name rules and non-blocking
    patterns) per public top-level component, so each review class can be judged."""
    scanner = ctx.scanner
    counts: Counter[str] = Counter()
    for path in sorted(base.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        rel = path.relative_to(base).as_posix()
        parts = PurePosixPath(rel).parts
        if kind == "payload":
            match = _PAYLOAD_NAME.match(parts[-1])
            top = match.group("module").split(".")[0] if match else "other"
        elif parts[0] == "_internal" and len(parts) > 2:
            top = parts[1]
        else:
            top = parts[0] if len(parts) > 1 else "top-level-file"
        label = ctx.component(top)
        for index in scanner._artifact_name_rules(rel):
            _category, detector, severity = scanner._NAME_RULES[index]
            if severity == scanner.REVIEW:
                counts[f"{detector}:{label}"] += 1
        data = path.read_bytes()
        for pattern in scanner.SCAN.PATTERNS:
            if pattern.blocking:
                continue
            hits = sum(1 for _ in pattern.regex.finditer(data))
            if hits:
                counts[f"{pattern.name}:{label}"] += hits
    return counts
