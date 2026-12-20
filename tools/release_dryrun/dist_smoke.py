"""Functional smoke of a distributed source payload, from the distribution itself (sprint 3, #146).

setup.ps1 builds each profile venv with ``uv sync --locked`` in the installed (or extracted
portable) folder. The 0.2.0 RC ``457e87a`` shipped only three of the six declared packages, so
that venv could not import ``utteran_contracts`` and Setup failed on real hardware while every
file-level check passed. This smoke repeats the same kind of install from the distributed
folder into a fresh, isolated venv and proves the result works:

1. the folder's ``pyproject.toml`` and ``uv.lock`` equal the repository's;
2. ``uv sync --locked`` with the base dependencies only (no torch extra, no GPU, no model: the
   smallest locked install; setup.ps1 adds a profile's extras on top of the same project);
3. every package declared in the repository's ``pyproject.toml`` imports, each from the
   distributed folder (never the checkout, an existing venv or PYTHONPATH), plus the CLI and
   worker entry modules;
4. ``utteran --help`` and ``utteran devices --json`` run (core CLI and the device probe that
   setup.ps1's verification step calls), with a data root below the work folder;
5. the distributed folder is unchanged afterwards, except the CLI's own logs: like the product,
   the CLI writes ``logs/`` below its install folder (the uninstaller knows that folder). The
   smoke removes exactly the log files it created there and reports their number.

What it does not cover: a profile's torch/ctranslate2/pyannote extras, GPU backends, model
download and the GUI Setup itself (real-hardware gates). Report is value-free.

``python tools/release_dryrun/dist_smoke.py --root . --tree D --work W --report R [--expect-fail]``
``--expect-fail`` is the negative control: exit 0 only when the smoke fails at an import.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from release_dryrun.source_packages import (
    PackageDeclarationError,
    is_bytecode,
    wheel_packages,
)

SCHEMA = "utteran.windows-package-smoke.v1"
ENTRY_MODULES = ("utteran.cli", "utteran.worker")
_DROP_ENV = ("PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "VIRTUAL_ENV", "CONDA_PREFIX")
_IMPORT_PROBE = r"""
import importlib, json, pathlib, sys
tree = pathlib.Path(sys.argv[1]).resolve()
result = {"imported": [], "failed": [], "outside_tree": []}
for name in json.loads(sys.argv[2]):
    try:
        module = importlib.import_module(name)
    except Exception as exc:
        result["failed"].append({"module": name, "error": type(exc).__name__,
                                 "missing": getattr(exc, "name", None)})
        continue
    result["imported"].append(name)
    origin = pathlib.Path(module.__file__).resolve()
    if "." not in name and not origin.is_relative_to(tree):
        result["outside_tree"].append(name)
print(json.dumps(result))
"""


def _tree_listing(tree: Path) -> set[str]:
    return {
        p.relative_to(tree).as_posix()
        for p in tree.rglob("*")
        if p.is_file() and not is_bytecode(p.relative_to(tree).as_posix())
    }


def _venv_bin(venv: Path, name: str) -> Path:
    scripts = venv / ("Scripts" if os.name == "nt" else "bin")
    return scripts / (f"{name}.exe" if os.name == "nt" else name)


def _remove_own_logs(tree: Path, before: set[str], had_logs: bool) -> int:
    """Remove only the log files this smoke's CLI runs wrote below ``tree/logs``."""
    own_logs = sorted(name for name in _tree_listing(tree) - before if name.startswith("logs/"))
    for name in own_logs:
        (tree / name).unlink()
    logs = tree / "logs"
    if not had_logs and logs.is_dir():
        for directory in sorted((p for p in logs.rglob("*") if p.is_dir()), reverse=True):
            if not any(directory.iterdir()):
                directory.rmdir()
        if not any(logs.iterdir()):
            logs.rmdir()
    return len(own_logs)


def _exercise(
    tree: Path, work: Path, names: list[str], report: dict[str, Any], findings: list[str]
) -> None:
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    venv = work / "venv"
    env = {k: v for k, v in os.environ.items() if k not in _DROP_ENV}
    env.update(
        {
            "UV_PROJECT_ENVIRONMENT": str(venv),
            "UTTERAN_DATA_ROOT": str(work / "data"),
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONUTF8": "1",
        }
    )
    uv = shutil.which("uv")
    if uv is None:
        findings.append("smoke_uv_missing")
        return
    sync = subprocess.run(
        [uv, "sync", "--locked", "--no-dev"],
        cwd=tree,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    report["uv_sync_exit"] = sync.returncode
    if sync.returncode != 0:
        findings.append("smoke_uv_sync_failed")
        return
    python = _venv_bin(venv, "python")
    probe = subprocess.run(
        [
            str(python),
            "-I",
            "-B",
            "-c",
            _IMPORT_PROBE,
            str(tree),
            json.dumps([*names, *ENTRY_MODULES]),
        ],
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    try:
        imports = json.loads(probe.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        imports = {"imported": [], "failed": [{"module": "?", "error": "probe_unreadable"}]}
    report["imports"] = imports
    if imports.get("failed"):
        findings.append("smoke_import_failed")
    if imports.get("outside_tree"):
        findings.append("smoke_import_outside_distribution")
    cli = _venv_bin(venv, "utteran")
    help_run = subprocess.run(
        [str(cli), "--help"],
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    report["cli_help_exit"] = help_run.returncode
    if help_run.returncode != 0:
        findings.append("smoke_cli_help_failed")
    devices = subprocess.run(
        [str(cli), "devices", "--json"],
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    report["cli_devices_exit"] = devices.returncode
    try:
        report["cli_devices_json"] = isinstance(json.loads(devices.stdout or ""), dict)
    except ValueError:
        report["cli_devices_json"] = False
    if devices.returncode != 0 or not report["cli_devices_json"]:
        findings.append("smoke_cli_devices_failed")


def run_smoke(root: Path, tree: Path, work: Path) -> dict[str, Any]:
    findings: list[str] = []
    report: dict[str, Any] = {"schema": SCHEMA, "install": "uv sync --locked (base dependencies)"}
    try:
        packages = wheel_packages(root)
    except PackageDeclarationError as exc:
        return {**report, "status": "FAIL", "findings": [str(exc)]}
    names = [package.removeprefix("src/") for package in packages]
    report["declared_packages"] = names
    for name in ("pyproject.toml", "uv.lock"):
        if not (tree / name).is_file() or (tree / name).read_bytes() != (root / name).read_bytes():
            findings.append(f"smoke_{name.replace('.', '_')}_differs")
    before = _tree_listing(tree)
    had_logs = (tree / "logs").exists()
    try:
        _exercise(tree, work, names, report, findings)
    finally:
        # Also after an unexpected error: the folder must be left as it was found.
        report["own_log_files_removed"] = _remove_own_logs(tree, before, had_logs)
    report["tree_files"] = len(before)
    if _tree_listing(tree) != before or any(p.name == "__pycache__" for p in tree.rglob("*")):
        findings.append("smoke_distribution_modified")
    report["status"] = "FAIL" if findings else "PASS"
    report["findings"] = findings
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True, help="checkout (declared packages)")
    parser.add_argument("--tree", type=Path, required=True, help="distributed folder")
    parser.add_argument("--work", type=Path, required=True, help="new, empty work folder")
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--label", default="")
    parser.add_argument("--expect-fail", action="store_true", help="negative control")
    args = parser.parse_args(argv)
    report = run_smoke(args.root.resolve(), args.tree.resolve(), args.work.resolve())
    report["label"] = args.label
    report["expect_fail"] = args.expect_fail
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    if args.expect_fail:
        # The control must fail where the real defect failed: at an import or the CLI.
        caught = bool({"smoke_import_failed", "smoke_cli_help_failed"} & set(report["findings"]))
        return 0 if report["status"] == "FAIL" and caught else 1
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
