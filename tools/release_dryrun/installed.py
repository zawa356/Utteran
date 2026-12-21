"""Compare an installer's real installation with what ``installer.iss`` compiles in (sprint 3).

The Windows package dry run installs the just-built installer into a disposable runner folder
with Inno Setup's own engine (the installer itself, produced by the pinned ISCC), which reads
every block of its final payload. This module compares that installed tree, file by file
(SHA-256), with the sources ``installer.iss`` [Files] names, so the final payload is checked
without a third-party extractor. Output is value-free (counts, fixed codes and repository-
relative names only).

``python -m tools.release_dryrun.installed --root . --install-dir D --report R``
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .source_packages import PackageDeclarationError, coverage_gaps, package_files, wheel_packages
from .verify import installer_payload, sha256_file

SCHEMA = "utteran.windows-package-installed.v1"
# Written by Inno Setup itself at install time, not part of [Files].
UNINSTALLER = ("unins000.exe", "unins000.dat")
MAX_NAMES = 20


def _installed_files(install_dir: Path) -> dict[str, Path]:
    return {
        path.relative_to(install_dir).as_posix(): path
        for path in sorted(install_dir.rglob("*"))
        if path.is_file()
    }


def check_installed(root: Path, install_dir: Path) -> dict[str, Any]:
    findings: list[dict[str, str]] = []

    def fail(code: str, subject: str = "") -> None:
        findings.append({"code": code, "subject": subject})

    text = (root / "packaging" / "installer.iss").read_text(encoding="utf-8-sig")
    payload, problems, _rules = installer_payload(root, text)
    for code, subject in problems:
        fail(code, subject)
    installed = _installed_files(install_dir) if install_dir.is_dir() else {}
    if not installed:
        fail("installed_tree_missing")
    # Windows paths are case-insensitive; Inno keeps the source names' case.
    expected = {name.casefold(): (name, source) for name, source in payload.items()}
    actual = {name.casefold(): (name, path) for name, path in installed.items()}
    missing = sorted(expected[key][0] for key in expected.keys() - actual.keys())
    extra_keys = actual.keys() - expected.keys()
    uninstaller = {name.casefold() for name in UNINSTALLER}
    extra = sorted(actual[key][0] for key in extra_keys - uninstaller)
    mismatched = sorted(
        expected[key][0]
        for key in expected.keys() & actual.keys()
        if sha256_file(expected[key][1]) != sha256_file(actual[key][1])
    )
    for name in missing[:MAX_NAMES]:
        fail("installed_missing", name)
    for name in extra[:MAX_NAMES]:
        fail("installed_extra", name)
    for name in mismatched[:MAX_NAMES]:
        fail("installed_content_mismatch", name)
    for name in UNINSTALLER:
        if name.casefold() not in actual:
            fail("installed_uninstaller_missing", name)
    # #146 P0: independently of installer.iss, every file of every package pyproject.toml
    # declares must be installed with the repository's bytes (setup.ps1 builds from them).
    try:
        packages = wheel_packages(root)
    except PackageDeclarationError as exc:
        fail(str(exc), "pyproject.toml")
        packages = ()
    sources = package_files(root, packages)
    absent, gaps = coverage_gaps(sources, packages, set(installed))
    for package in absent:
        fail("installed_source_package_missing", package)
    for name in gaps[:MAX_NAMES]:
        fail("installed_source_file_missing", name)
    differing = sorted(
        name
        for name, source in sources.items()
        if name.casefold() in actual
        and sha256_file(actual[name.casefold()][1]) != sha256_file(source)
    )
    for name in differing[:MAX_NAMES]:
        fail("installed_source_file_mismatch", name)
    return {
        "schema": SCHEMA,
        "status": "FAIL" if findings else "PASS",
        "payload_files": len(payload),
        "payload_bytes": sum(path.stat().st_size for path in payload.values()),
        "installed_files": len(installed),
        "identical": len(expected.keys() & actual.keys()) - len(mismatched),
        "missing": len(missing),
        "extra": len(extra),
        "content_mismatch": len(mismatched),
        "source_packages": len(packages),
        "source_package_files": len(sources),
        "findings": findings,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True, help="checkout that ran build.ps1")
    parser.add_argument("--install-dir", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--summary", type=Path)
    args = parser.parse_args(argv)
    report = check_installed(args.root.resolve(), args.install_dir.resolve())
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    lines = [
        "### Installer installed with its own engine vs installer.iss [Files]",
        "",
        f"- status: **{report['status']}**",
        f"- payload files: {report['payload_files']} ({report['payload_bytes']} bytes)",
        f"- installed files: {report['installed_files']} (identical {report['identical']}, "
        f"missing {report['missing']}, extra {report['extra']}, "
        f"content mismatch {report['content_mismatch']})",
        "",
    ]
    summary = "\n".join(lines)
    print(summary)
    if args.summary is not None:
        with args.summary.open("a", encoding="utf-8") as handle:
            handle.write(summary)
    for finding in report["findings"]:
        print(f"release-dryrun finding: {finding['code']} {finding['subject']}")
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
