"""Value-free classification of absolute build paths in native files (#146 final P2-5).

The clean Windows VM's string search found absolute build-path candidates (PDB paths and the
like) in most native files of 0.2.0. The privacy gate already blocks a person's home folder
anywhere (``absolute-user-path``); this tool answers the remaining question for one form of a
release: *whose* build path is it, and does any of them carry a personal account, a host or a
local folder of a person?

For every native file (``.exe``, ``.dll``, ``.pyd``, ``.so``, ``.pyc``; also inside ``.zip``
archives) the ASCII and UTF-16LE strings are searched for absolute paths:

* ``own_workspace``: below this repository's CI checkout (``--own-marker``, default the GitHub
  Windows runner layout ``<drive>:\\a\\Utteran\\Utteran`` and the native build root ``C:\\un``
  of ``native-dist.yml``) or a folder named with ``--own-root``;
* ``ci_runner``: another GitHub-hosted runner location (the ``runner``/``runneradmin`` account,
  ``D:\\a\\<other>``, the Linux runner home, ``/__w``): an upstream project built on CI;
* ``upstream_other``: any other build machine of an upstream project.

Two fixed codes: ``user_home`` (a ``Users``/``home`` folder of an account that is not a CI
runner account or a Windows built-in folder) and ``unc_host`` (``\\\\host\\share``). In a path of
this build (``own_workspace``, ``ci_runner``) they block. In an upstream file they are counted
under ``review``: that file ships unchanged from its project (e.g. a documentation example in a
standard-library module), and the privacy gate must attribute each such hit to its upstream
file, or it fails. Paths and values never leave this process: counts and fixed codes only.
Exit 0 clean, 1 blocking, 3 unusable input.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import zipfile
from collections import Counter
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

REPORT_SCHEMA = "utteran.release-build-paths.v1"
NATIVE_SUFFIXES = frozenset({".exe", ".dll", ".pyd", ".so", ".pyc"})
# This repository's CI checkout on a GitHub Windows runner, and the short native build root of
# .github/workflows/native-dist.yml (UTTERAN_NATIVE_DIR; tests keep the two equal).
OWN_MARKERS_DEFAULT = ("/a/utteran/utteran/", "c:/un/")
CI_ACCOUNTS = frozenset({"runner", "runneradmin"})
# Built-in Windows profile folders and documentation placeholders: never a person.
BUILTIN_ACCOUNTS = frozenset(
    {
        "public",
        "default",
        "default user",
        "all users",
        "administrator",
        "user",
        "<user>",
        "%username%",
    }
)
MAX_FILE_BYTES = 512 * 1024 * 1024
CLASSES = ("own_workspace", "ci_runner", "upstream_other")
BLOCKING = ("user_home", "unc_host")

_SEP = rb"[\\/]"
_COMPONENT = rb"[^\x00-\x1f\"<>|*?\\/:]{1,128}"
_WINDOWS = re.compile(
    rb"(?<![A-Za-z0-9])[A-Za-z]:" + _SEP + rb"(?:" + _COMPONENT + _SEP + rb"?){1,40}"
)
_UNC = re.compile(
    rb"(?<![A-Za-z0-9\\])\\\\[A-Za-z0-9][A-Za-z0-9.-]{0,62}\\[^\x00-\x1f\"<>|*?\\]{1,80}"
)
_POSIX = re.compile(
    rb"(?<![A-Za-z0-9._~-])/(?:home|Users|__w|github|tmp|build|builds|bld|work|workspace|opt|b)/"
    rb"(?:[^\x00-\x20\"'<>|*?\\/:]{1,128}/?){1,40}"
)
_HOME = re.compile(r"(?:^|/)(?:users|home)/([^/]+)/")


def _utf16_views(data: bytes) -> Iterator[bytes]:
    if b"\x00" not in data:
        return
    for offset in (0, 1):
        view = data[offset:]
        view = view[: len(view) - (len(view) % 2)]
        yield view.decode("utf-16-le", errors="replace").encode("utf-8", errors="replace")


def _paths(data: bytes) -> set[bytes]:
    found: set[bytes] = set()
    for view in (data, *_utf16_views(data)):
        for pattern in (_WINDOWS, _UNC, _POSIX):
            found.update(match.group(0) for match in pattern.finditer(view))
    return found


def classify(path: bytes, own_markers: Iterable[str]) -> tuple[str, list[str]]:
    """(class, blocking codes) of one path candidate; pure, the value is not kept."""
    text = path.decode("utf-8", errors="replace")
    codes: list[str] = []
    if text.startswith("\\\\"):
        codes.append("unc_host")
    normal = text.replace("\\", "/").casefold()
    home = _HOME.search(normal[2:] if re.match(r"^[a-z]:", normal) else normal)
    account = home.group(1) if home else None
    if account is not None and account not in CI_ACCOUNTS and account not in BUILTIN_ACCOUNTS:
        codes.append("user_home")
    markers = [marker.replace("\\", "/").casefold() for marker in own_markers]
    if any(marker and marker in normal for marker in markers):
        return "own_workspace", codes
    if account in CI_ACCOUNTS or "/__w/" in normal or re.match(r"^[a-z]:/a/", normal) is not None:
        return "ci_runner", codes
    return "upstream_other", codes


def _native(name: str) -> bool:
    return Path(name.casefold()).suffix in NATIVE_SUFFIXES


def _members(root: Path) -> Iterator[tuple[str, bytes]]:
    """(relative name, bytes) of every native file below ``root``, archives opened once."""
    files = [root] if root.is_file() else sorted(p for p in root.rglob("*") if p.is_file())
    for path in files:
        name = path.name if root.is_file() else path.relative_to(root).as_posix()
        if path.suffix.casefold() == ".zip":
            with zipfile.ZipFile(path) as archive:
                for info in archive.infolist():
                    if (
                        not info.is_dir()
                        and _native(info.filename)
                        and info.file_size <= MAX_FILE_BYTES
                    ):
                        yield f"{name}!{info.filename}", archive.read(info)
        elif _native(path.name) and path.stat().st_size <= MAX_FILE_BYTES:
            yield name, path.read_bytes()


def scan(root: Path, own_markers: Iterable[str]) -> dict[str, Any]:
    """Counts for one form; values and names never enter the result."""
    markers = tuple(own_markers)
    files = with_paths = 0
    by_class: Counter[str] = Counter()
    files_by_class: Counter[str] = Counter()
    blocking: Counter[str] = Counter()
    review: Counter[str] = Counter()
    for _name, data in _members(root):
        files += 1
        paths = _paths(data)
        if not paths:
            continue
        with_paths += 1
        seen: set[str] = set()
        for path in paths:
            kind, codes = classify(path, markers)
            by_class[kind] += 1
            seen.add(kind)
            (review if kind == "upstream_other" else blocking).update(codes)
        files_by_class.update(seen)
    return {
        "native_files": files,
        "files_with_paths": with_paths,
        "paths_by_class": {kind: by_class.get(kind, 0) for kind in CLASSES},
        "files_by_class": {kind: files_by_class.get(kind, 0) for kind in CLASSES},
        "blocking": {code: blocking.get(code, 0) for code in BLOCKING},
        "review": {code: review.get(code, 0) for code in BLOCKING},
    }


def summary_row(name: str, form: dict[str, Any]) -> str:
    counts = form["files_by_class"]
    cells = [
        name,
        form["native_files"],
        form["files_with_paths"],
        counts["own_workspace"],
        counts["ci_runner"],
        counts["upstream_other"],
        sum(form["blocking"].values()),
        sum(form["review"].values()),
    ]
    return "| " + " | ".join(str(cell) for cell in cells) + " |"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--form", action="append", default=[], metavar="NAME=PATH", required=True)
    parser.add_argument("--own-marker", action="append", default=[])
    parser.add_argument("--own-root", action="append", default=[])
    parser.add_argument("--report", type=Path)
    parser.add_argument("--summary", type=Path)
    args = parser.parse_args(argv)
    markers = [*(args.own_marker or OWN_MARKERS_DEFAULT), *args.own_root]
    forms: dict[str, dict[str, Any]] = {}
    for item in args.form:
        name, sep, raw = item.partition("=")
        root = Path(raw)
        if not sep or not name or not root.exists():
            print("release-build-paths: form_unavailable", file=sys.stderr)
            return 3
        try:
            forms[name] = scan(root, markers)
        except (OSError, zipfile.BadZipFile):
            print("release-build-paths: form_unreadable", file=sys.stderr)
            return 3
    blocked = sorted(
        {code for form in forms.values() for code, count in form["blocking"].items() if count}
    )
    report = {
        "schema": REPORT_SCHEMA,
        "forms": forms,
        "blocking_codes": blocked,
        "passed": not blocked,
    }
    text = json.dumps(report, indent=2, sort_keys=True)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(text + "\n", encoding="utf-8")
    if args.summary:
        lines = [
            "### Build paths in native files (value-free)",
            "",
            "| form | native | with paths | own | CI | upstream | blocking | upstream review |",
            "|---|---|---|---|---|---|---|---|",
            *(summary_row(name, form) for name, form in forms.items()),
        ]
        with args.summary.open("a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
    print(text)
    return 1 if blocked else 0


if __name__ == "__main__":
    raise SystemExit(main())
