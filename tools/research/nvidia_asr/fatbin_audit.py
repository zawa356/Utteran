"""List the CUDA architectures embedded in wheels, zips and native binaries.

Scans every ``.so``/``.dll``/``.pyd`` (directly or inside a ``.whl``/``.zip``) for CUDA
fat binaries and reports SASS (``sm_XY``) and PTX targets, then classifies representative
GPU generations with :func:`compat.binary_compatibility`. Works on Linux for Windows DLLs,
where ``cuobjdump`` reports "does not contain device code". No GPU or CUDA toolkit needed.

Usage::

    python -m tools.research.nvidia_asr.fatbin_audit PATH [PATH ...] [--json OUT]

Archives are untrusted input: members are read into memory only, never extracted or run.
"""

from __future__ import annotations

import argparse
import json
import struct
import sys
import zipfile
from collections.abc import Iterator
from pathlib import Path

from tools.research.nvidia_asr.compat import binary_compatibility

FATBIN_MAGIC = struct.pack("<I", 0xBA55ED50)
_HEADER = struct.Struct("<IHHQ")  # magic, version, header size, payload size
_ENTRY = struct.Struct("<HHII")  # kind (1=PTX, 2=ELF), version, header size, padded size
_ENTRY_SM_OFFSET = 28
_BINARY_SUFFIXES = (".so", ".dll", ".pyd")

# Representative consumer generations named in the research brief (#113).
REFERENCE_GPUS: dict[str, tuple[int, int]] = {
    "Pascal GTX 10xx (6.1)": (6, 1),
    "Volta (7.0)": (7, 0),
    "Turing RTX 20xx/GTX 16xx (7.5)": (7, 5),
    "Ampere RTX 30xx (8.6)": (8, 6),
    "Ada RTX 40xx (8.9)": (8, 9),
    "Blackwell RTX 50xx (12.0)": (12, 0),
}


def scan_fatbins(data: bytes) -> tuple[set[int], set[int], int]:
    """Return (SASS archs, PTX archs, fatbin count) found in a native binary image."""
    sass: set[int] = set()
    ptx: set[int] = set()
    count = 0
    position = 0
    while (index := data.find(FATBIN_MAGIC, position)) >= 0:
        if index + _HEADER.size > len(data):
            break
        _, version, header_size, payload = _HEADER.unpack_from(data, index)
        end = index + header_size + payload
        if version != 1 or header_size != _HEADER.size or payload == 0 or end > len(data):
            position = index + 4
            continue
        count += 1
        cursor = index + header_size
        while cursor + _ENTRY_SM_OFFSET + 4 <= end:
            kind, _, entry_header, padded = _ENTRY.unpack_from(data, cursor)
            if kind not in (1, 2) or entry_header < _ENTRY_SM_OFFSET + 4:
                break
            (arch,) = struct.unpack_from("<I", data, cursor + _ENTRY_SM_OFFSET)
            (ptx if kind == 1 else sass).add(arch)
            cursor += entry_header + padded
        position = end
    return sass, ptx, count


def _binaries(path: Path) -> Iterator[tuple[str, bytes]]:
    if path.suffix.lower() in {".whl", ".zip"}:
        with zipfile.ZipFile(path) as archive:
            for info in archive.infolist():
                name = info.filename.lower()
                if not info.is_dir() and (
                    name.endswith(_BINARY_SUFFIXES) or ".so." in name.rsplit("/", 1)[-1]
                ):
                    yield info.filename, archive.read(info)
    else:
        yield path.name, path.read_bytes()


def audit(path: Path) -> dict[str, object]:
    """Audit one wheel, zip or binary; members without device code are omitted."""
    members: dict[str, dict[str, object]] = {}
    all_sass: set[int] = set()
    all_ptx: set[int] = set()
    for name, data in _binaries(path):
        sass, ptx, count = scan_fatbins(data)
        if count:
            members[name] = {"fatbins": count, "sass": sorted(sass), "ptx": sorted(ptx)}
            all_sass |= sass
            all_ptx |= ptx
    # Per-member view matters: a GPU is only covered if *every* kernel-bearing member covers it.
    coverage = {
        label: _weakest(
            [
                binary_compatibility(cc, info["sass"], info["ptx"])  # type: ignore[arg-type]
                for info in members.values()
            ]
        )
        for label, cc in REFERENCE_GPUS.items()
    }
    return {
        "artifact": path.name,
        "size_bytes": path.stat().st_size,
        "members_with_device_code": members,
        "sass_union": sorted(all_sass),
        "ptx_union": sorted(all_ptx),
        "coverage": coverage if members else "no_device_code",
    }


def _weakest(results: list[str]) -> str:
    for level in ("unsupported", "ptx_jit", "native"):
        if level in results:
            return level
    return "no_device_code"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("paths", nargs="+", type=Path)
    parser.add_argument("--json", type=Path, help="write the full report here")
    args = parser.parse_args(argv)
    reports = [audit(path) for path in args.paths]
    for report in reports:
        print(f"{report['artifact']}: sass={report['sass_union']} ptx={report['ptx_union']}")
        coverage = report["coverage"]
        if isinstance(coverage, dict):
            for label, verdict in coverage.items():
                print(f"  {label:32} {verdict}")
        else:
            print(f"  {coverage}")
    if args.json:
        args.json.write_text(json.dumps(reports, indent=2, ensure_ascii=False) + "\n", "utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
