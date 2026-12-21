"""The Python packages that the distributed source payload must carry (0.2.0 sprint 3, #146 P0).

Setup builds every profile venv with ``uv sync`` from the installer's or portable folder's
``pyproject.toml``, so each package that ``[tool.hatch.build.targets.wheel] packages`` declares
must ship there as source. The declaration is the independent expectation: ``build.ps1`` copies
exactly these trees into the portable folder and refuses to compile an ``installer.iss`` whose
[Files] does not carry each of them, and the dry-run checks compare every distributed form with
the repository's files of these trees (``__pycache__``/``*.pyc`` excluded, as both forms do).

CLI (used by build.ps1, stdlib only), from the repository root:
``python tools/release_dryrun/source_packages.py --root . [--installer-iss ISS]``. It prints
one ``src/<package>`` per line; exit 1 when the declaration is unusable or the installer
script misses a package file.
"""

from __future__ import annotations

import argparse
import re
import sys
import tomllib
from pathlib import Path

_PACKAGE = re.compile(r"^src/[A-Za-z_][A-Za-z0-9_]*$")


class PackageDeclarationError(ValueError):
    """``pyproject.toml`` does not declare a usable list of source packages."""


def wheel_packages(root: Path) -> tuple[str, ...]:
    """``src/<name>`` entries of the wheel target, each an existing package directory."""
    try:
        data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
        packages = data["tool"]["hatch"]["build"]["targets"]["wheel"]["packages"]
    except (OSError, KeyError, TypeError, tomllib.TOMLDecodeError) as exc:
        raise PackageDeclarationError("wheel_packages_unreadable") from exc
    if not isinstance(packages, list) or not packages:
        raise PackageDeclarationError("wheel_packages_empty")
    result: list[str] = []
    for entry in packages:
        if not isinstance(entry, str) or not _PACKAGE.fullmatch(entry) or entry in result:
            raise PackageDeclarationError("wheel_package_invalid")
        if not (root / entry / "__init__.py").is_file():
            raise PackageDeclarationError("wheel_package_missing_in_repository")
        result.append(entry)
    return tuple(result)


def is_bytecode(rel: str) -> bool:
    return "__pycache__" in rel.split("/") or rel.endswith(".pyc")


def package_files(root: Path, packages: tuple[str, ...]) -> dict[str, Path]:
    """``src/<package>/...`` -> repository file, for every file the payload must carry."""
    files: dict[str, Path] = {}
    for package in packages:
        base = root / package
        for path in sorted(base.rglob("*")):
            if not path.is_file():
                continue
            rel = f"{package}/{path.relative_to(base).as_posix()}"
            if not is_bytecode(rel):
                files[rel] = path
    return files


def coverage_gaps(
    expected: dict[str, Path], packages: tuple[str, ...], present: set[str]
) -> tuple[list[str], list[str]]:
    """(packages absent as a whole, files missing from packages that are partly present)."""
    folded = {name.casefold() for name in present}
    absent = [
        package
        for package in packages
        if not any(name.startswith(f"{package}/".casefold()) for name in folded)
    ]
    missing = sorted(
        name
        for name in expected
        if name.casefold() not in folded and not any(name.startswith(f"{p}/") for p in absent)
    )
    return absent, missing


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--installer-iss", type=Path)
    args = parser.parse_args(argv)
    root = args.root.resolve()
    try:
        packages = wheel_packages(root)
    except PackageDeclarationError as exc:
        print(f"source-packages: {exc}", file=sys.stderr)
        return 1
    if args.installer_iss is not None:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from release_dryrun.verify import installer_payload

        text = args.installer_iss.read_text(encoding="utf-8-sig")
        payload, problems, _rules = installer_payload(root, text)
        expected = package_files(root, packages)
        absent, missing = coverage_gaps(expected, packages, set(payload))
        wrong = [
            n for n in expected if n in payload and payload[n].resolve() != expected[n].resolve()
        ]
        for package in absent:
            print(f"source-packages: installer.iss does not carry {package}", file=sys.stderr)
        for name in missing[:20]:
            print(f"source-packages: installer.iss misses {name}", file=sys.stderr)
        for name in wrong[:20]:
            print(f"source-packages: installer.iss takes {name} elsewhere", file=sys.stderr)
        for code, subject in problems:
            print(f"source-packages: {code} {subject}", file=sys.stderr)
        if absent or missing or wrong or problems:
            return 1
    for package in packages:
        print(package)
    return 0


if __name__ == "__main__":
    sys.exit(main())
