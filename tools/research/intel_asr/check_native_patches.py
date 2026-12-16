"""Dry-run Utteran's whisper.cpp source patches against another upstream checkout.

    uv run python tools/research/intel_asr/check_native_patches.py <whisper.cpp checkout> ...

Copies only the files the patches touch into a temporary directory and applies each
``utteran.native._patch_whisper_cpp_*`` function there.  The checkout and the product
build are never modified.  Use it before proposing a WHISPER_CPP_TAG upgrade: a failing
anchor means the product patch must be redesigned for that upstream version.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import tempfile
from collections.abc import Sequence
from pathlib import Path

PATCHES = (
    "_patch_whisper_cpp_token_json",
    "_patch_whisper_cpp_private_cli",
    "_patch_whisper_cpp_routes",
    "_patch_whisper_cpp_build_layout",
)
COPIED = ("src", "examples/cli", "ggml/src/ggml-vulkan/CMakeLists.txt")


def check(checkout: Path) -> dict[str, str]:
    from utteran import native

    results: dict[str, str] = {}
    with tempfile.TemporaryDirectory() as scratch:
        root = Path(scratch)
        for relative in COPIED:
            source, target = checkout / relative, root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            if source.is_dir():
                shutil.copytree(source, target)
            elif source.is_file():
                shutil.copy2(source, target)
        for name in PATCHES:
            try:
                getattr(native, name)(root)
            except Exception as exc:  # report every patch, do not stop at the first
                results[name] = f"FAIL {type(exc).__name__}: {exc}"
            else:
                results[name] = "ok"
    return results


def describe(checkout: Path) -> str:
    try:
        return subprocess.run(
            ["git", "-C", str(checkout), "describe", "--tags", "--always"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()  # fmt: skip
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("checkouts", nargs="+", type=Path)
    args = parser.parse_args(argv)
    failed = False
    for checkout in args.checkouts:
        print(f"## {checkout.name} ({describe(checkout)})")
        for name, status in check(checkout).items():
            failed |= status != "ok"
            print(f"- {name}: {status}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
