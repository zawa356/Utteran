"""Read the PyInstaller payload of one built ``utteran-gui.exe`` into a scan directory.

Sprint 2 (#140/#16): the artifact privacy scanner reads a PE's raw bytes but cannot see
inside PyInstaller's embedded CArchive (PKG) and its compressed PYZ of byte-compiled
modules, so a staging scan stays *incomplete* there. This script uses the reader of the
very PyInstaller that built the exe (pinned in ``uv.lock``, run from the build venv) to:

1. list the CArchive and PYZ tables of contents and compare them with PyInstaller's own
   build records of the same run (``PKG-00.toc`` / ``PYZ-00.toc`` in the work path);
2. write every entry's decompressed bytes (PYZ entries raw, never unmarshalled) below a new,
   empty output directory so ``tools/public_artifact_scan.py`` can scan them.

It never runs the exe and never imports the collected code. Entry names are checked before
anything is written (no separators, no ``..``, no drive or reserved names); files are named
``<index>-<typecode>-<safe name>``. The JSON summary holds counts, digests and fixed codes
only (no paths). Run with the build venv's interpreter: ``python -I <this file> ...``.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
import sys
from pathlib import Path

_SAFE = re.compile(r"[^A-Za-z0-9._-]")
MAX_ENTRY = 256 * 1024**2
MAX_TOC_BYTES = 64 * 1024**2


def _toc_names(path: Path) -> set[str] | None:
    """Entry names of PyInstaller's ``PKG-00.toc`` / ``PYZ-00.toc`` build record.

    Runtime options (``OPTION``) are not archive entries and the embedded PYZ is compared
    by its own table of contents, so both kinds are left out.
    """
    try:
        if path.stat().st_size > MAX_TOC_BYTES:
            return None
        tree = ast.literal_eval(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, SyntaxError, MemoryError, RecursionError):
        return None
    names: set[str] = set()

    def walk(node: object) -> None:
        if isinstance(node, (list, tuple)):
            if len(node) == 3 and all(isinstance(item, str) for item in node) and node[2].isupper():
                if node[2] not in {"OPTION", "PYZ"}:
                    names.add(node[0])
                return
            for item in node:
                walk(item)

    walk(tree)
    return names


def _safe_name(index: int, typecode: str, name: str) -> str:
    cleaned = _SAFE.sub("_", name.replace("\\", "/").replace("/", "__"))[:120]
    return f"{index:05d}-{_SAFE.sub('_', typecode)}-{cleaned or 'entry'}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--workpath", type=Path, required=True, help="PyInstaller --workpath/gui")
    parser.add_argument("--out", type=Path, required=True, help="new, empty directory")
    parser.add_argument("--summary", type=Path, required=True)
    args = parser.parse_args(argv)

    from PyInstaller import __version__ as pyinstaller_version
    from PyInstaller.archive.readers import PKG_ITEM_PYZ, CArchiveReader

    findings: list[str] = []
    if args.out.exists() and any(args.out.iterdir()):
        print("pyinstaller-payload: output_not_empty", file=sys.stderr)
        return 2
    args.out.mkdir(parents=True, exist_ok=True)
    pkg = CArchiveReader(str(args.exe))
    pkg_names = set(pkg.toc)
    pyz_names: set[str] = set()
    written = 0
    written_bytes = 0
    index = 0
    for name, (_offset, length, size, _flag, typecode) in sorted(pkg.toc.items()):
        index += 1
        if size > MAX_ENTRY or length > MAX_ENTRY:
            findings.append("entry_too_large")
            continue
        if typecode == PKG_ITEM_PYZ:
            pyz = pkg.open_embedded_archive(name)
            for module, (pyz_type, _pyz_offset, pyz_length) in sorted(pyz.toc.items()):
                index += 1
                pyz_names.add(module)
                if pyz_length > MAX_ENTRY:
                    findings.append("entry_too_large")
                    continue
                data = pyz.extract(module, raw=True)
                if data is None:  # PEP 420 namespace package: no data blob
                    continue
                target = args.out / "pyz" / _safe_name(index, str(pyz_type), module)
                target.parent.mkdir(exist_ok=True)
                target.write_bytes(data)
                written += 1
                written_bytes += len(data)
            continue
        data = pkg.extract(name)
        target = args.out / "pkg" / _safe_name(index, typecode, name)
        target.parent.mkdir(exist_ok=True)
        target.write_bytes(data)
        written += 1
        written_bytes += len(data)

    recorded_pkg = _toc_names(args.workpath / "PKG-00.toc")
    recorded_pyz = _toc_names(args.workpath / "PYZ-00.toc")
    if recorded_pyz is None:
        findings.append("pyz_toc_unreadable")
    elif recorded_pyz != pyz_names:
        findings.append("pyz_toc_mismatch")
    if recorded_pkg is None:
        findings.append("pkg_toc_unreadable")
    elif recorded_pkg != {name for name, entry in pkg.toc.items() if entry[4] != PKG_ITEM_PYZ}:
        findings.append("pkg_toc_mismatch")
    listing = "\n".join(sorted(pkg_names | pyz_names)).encode("utf-8")
    summary = {
        "pyinstaller_version": str(pyinstaller_version),
        "exe_sha256": hashlib.sha256(args.exe.read_bytes()).hexdigest(),
        "pkg_entries": len(pkg_names),
        "pyz_entries": len(pyz_names),
        "files_written": written,
        "bytes_written": written_bytes,
        "listing_sha256": hashlib.sha256(listing).hexdigest(),
        "findings": sorted(set(findings)),
    }
    args.summary.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary))
    return 0 if not findings else 1


if __name__ == "__main__":
    sys.exit(main())
