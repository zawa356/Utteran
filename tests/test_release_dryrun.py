"""Task J (#15/#105): Windows package dry run checker and its workflow, on synthetic data only."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import struct
import sys
import zipfile
from pathlib import Path
from typing import Any

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).parents[1] / "tools"))

from release_dryrun.__main__ import main
from release_dryrun.verify import parse_pe, verify

REPO = Path(__file__).resolve().parents[1]
WORKFLOW = REPO / ".github" / "workflows" / "windows-package-dryrun.yml"
VERSION = "0.1.81"
COMMIT = "9cfd27d6bb589dae779e1d82948b137a03c91e15"
X64 = 0x8664
PACKAGES = (
    "utteran",
    "utteran_gui",
    "utteran_paths",
    "utteran_contracts",
    "utteran_settings",
    "utteran_control",
)
PYPROJECT = (
    f'[project]\nname = "utteran"\nversion = "{VERSION}"\n\n'
    "[tool.hatch.build.targets.wheel]\n"
    f"packages = {[f'src/{package}' for package in PACKAGES]!r}\n".replace("'", '"')
)
X86 = 0x14C


def make_pe(version: str | None = VERSION, machine: int = X64) -> bytes:
    """A minimal PE image: MZ stub, COFF header, one .rsrc section with VS_FIXEDFILEINFO."""
    resource = bytearray(b"\0" * 8)
    if version is not None:
        major, minor, patch = (int(part) for part in version.split("."))
        most, least = (major << 16) | minor, patch << 16
        resource += b"\xbd\x04\xef\xfe" + struct.pack("<IIIII", 0x10000, most, least, most, least)
    resource += b"\0" * 16
    header = bytearray(b"MZ" + b"\0" * 0x3A + struct.pack("<I", 0x40))
    header += b"PE\0\0" + struct.pack("<HHIIIHH", machine, 1, 0, 0, 0, 0, 0)
    raw_pointer = len(header) + 40
    header += struct.pack("<8sIIIIIIHHI", b".rsrc", 0, 0, len(resource), raw_pointer, 0, 0, 0, 0, 0)
    return bytes(header + resource)


def write(path: Path, data: bytes | str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)
    return path


def gui_bundle(base: Path) -> None:
    write(base / "utteran-gui.exe", make_pe())
    internal = base / "_internal"
    write(internal / "utteran_gui" / "web" / "index.html", "<html>legacy</html>")
    write(internal / "utteran_gui" / "web-next" / "index.html", "<html>next</html>")
    write(internal / "utteran_gui" / "web-next" / "assets" / "index-abc.js", "export {}")
    write(internal / f"utteran-{VERSION}.dist-info" / "METADATA", "Name: utteran")
    write(internal / "utteran_native_fs" / "utteran_native_fs.pyd", make_pe(None))
    write(internal / "base_library.zip", b"PK\x05\x06" + b"\0" * 18)


def analysis_toc(extra_modules: tuple[str, ...] = ()) -> str:
    pure = [
        (name, f"/synthetic/{name}.py", "PYMODULE")
        for name in ("utteran_gui", "uvicorn", *extra_modules)
    ]
    binaries = [("utteran_native_fs\\utteran_native_fs.pyd", "/synthetic/x.pyd", "EXTENSION")]
    return repr((["/synthetic/__main__.py"], ["torch", "utteran"], pure, binaries, False))


def sidecar(path: Path) -> None:
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    Path(f"{path}.sha256").write_bytes(f"{digest}  {path.name}\n".encode())


def zip_tree(source: Path, target: Path, extra: dict[str, bytes] | None = None) -> None:
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(source.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(source).as_posix())
        for name, data in (extra or {}).items():
            archive.writestr(zipfile.ZipInfo(name), data)


@pytest.fixture
def build(tmp_path: Path) -> tuple[Path, dict[str, Any]]:
    root = tmp_path / "checkout"
    write(root / "pyproject.toml", PYPROJECT)
    write(
        root / "uv.lock", 'version = 1\n\n[[package]]\nname = "pyinstaller"\nversion = "6.22.2"\n'
    )
    write(root / "native" / "rust-toolchain.toml", '[toolchain]\nchannel = "1.97.0"\n')
    write(root / "frontend" / ".nvmrc", "22.23.4\n")
    shutil.copyfile(
        REPO / "packaging" / "installer.iss", write(root / "packaging" / "installer.iss", "")
    )
    write(root / "packaging" / "README.portable.md", "# portable\n")
    for name in ("setup.ps1", "run.ps1", ".env.example", "LICENSE", "THIRD_PARTY_NOTICES.md"):
        write(root / name, f"synthetic {name}\n")
    write(root / "README.md", "readme\n")
    write(root / "icon" / "utteran.ico", b"ico")
    write(root / "icon" / "utteran-glyph-512.png", b"png")
    write(root / "src" / "utteran" / "__init__.py", "")
    write(root / "src" / "utteran" / "asr.py", "import torch\n")
    write(root / "src" / "utteran_gui" / "__init__.py", "")
    write(root / "src" / "utteran_gui" / "web-next" / "index.html", "<html>next</html>")
    write(root / "src" / "utteran_paths" / "__init__.py", "")
    for package in ("utteran_contracts", "utteran_settings", "utteran_control"):
        write(root / "src" / package / "__init__.py", "")
        write(root / "src" / package / "core.py", f"NAME = {package!r}\n")
    write(root / "src" / "utteran" / "__pycache__" / "asr.cpython-312.pyc", b"\0")

    gui_bundle(root / "dist" / "staging" / "installer-gui")
    portable = root / "dist" / "staging" / "portable-gui"
    gui_bundle(portable)
    for name in (
        "pyproject.toml",
        "uv.lock",
        "setup.ps1",
        "run.ps1",
        ".env.example",
        "LICENSE",
        "THIRD_PARTY_NOTICES.md",
    ):
        shutil.copyfile(root / name, write(portable / name, ""))
    shutil.copyfile(root / "packaging" / "README.portable.md", write(portable / "README.md", ""))
    for directory in ("icon", *(f"src/{package}" for package in PACKAGES)):
        shutil.copytree(
            root / directory,
            portable / directory,
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )

    write(root / "build" / "gui" / "Analysis-00.toc", analysis_toc())
    write(root / "build" / "portable" / "gui" / "Analysis-00.toc", analysis_toc())
    release = root / "dist" / "release"
    installer = write(release / f"utteran-setup-{VERSION}.exe", make_pe(machine=X86) + b"payload")
    sidecar(installer)
    archive = release / f"utteran-portable-{VERSION}.zip"
    zip_tree(portable, archive)
    sidecar(archive)
    facts: dict[str, Any] = {
        "source_commit": COMMIT,
        "source_dirty": False,
        "python_version": "3.12.10",
        "pyinstaller_version": "6.22.2",
        "rustc_version": "rustc 1.97.0 (abcdef012 2026-11-01)",
        "iscc_version": "6.5.4",
        "node_version": "v22.23.4",
    }
    return root, facts


def codes(report: dict[str, Any]) -> set[str]:
    return {finding["code"] for finding in report["findings"]}


def rezip(root: Path, extra: dict[str, bytes] | None = None, drop: str | None = None) -> None:
    portable = root / "dist" / "staging" / "portable-gui"
    archive = root / "dist" / "release" / f"utteran-portable-{VERSION}.zip"
    tree = root / "rezip"
    shutil.copytree(portable, tree)
    if drop:
        (tree / drop).unlink()
    zip_tree(tree, archive, extra)
    shutil.rmtree(tree)
    sidecar(archive)


def test_complete_synthetic_build_passes_and_report_is_value_free(build: tuple[Path, dict]) -> None:
    root, facts = build
    report = verify(root, facts, COMMIT)
    assert report["findings"] == []
    assert report["status"] == "PASS"
    assert report["version"] == VERSION
    assert report["artifacts"]["installer"]["pe"]["machine"] == "0x014c"
    assert report["artifacts"]["portable"]["zip"]["files"] > 10
    staging = report["staging"]["dist/staging/installer-gui"]
    assert staging["next_ui_files"] == 2
    assert staging["native_module"] == ["_internal/utteran_native_fs/utteran_native_fs.pyd"]
    assert report["installer_script"]["payload_files"] > 10
    assert "installer_install_uninstall" in report["not_run"]
    assert str(root) not in json.dumps(report)


def test_parse_pe_reads_machine_and_fixed_version() -> None:
    info = parse_pe(make_pe("1.2.3", X64))
    assert info.machine == X64
    assert info.versions == (((1, 2, 3, 0), (1, 2, 3, 0)),)
    with pytest.raises(ValueError):
        parse_pe(b"not a pe")


def test_sidecar_digest_and_format_are_checked(build: tuple[Path, dict]) -> None:
    root, facts = build
    release = root / "dist" / "release"
    write(
        release / f"utteran-setup-{VERSION}.exe.sha256",
        f"{'0' * 64}  utteran-setup-{VERSION}.exe\n",
    )
    write(release / f"utteran-portable-{VERSION}.zip.sha256", "not a sidecar\n")
    report = verify(root, facts, COMMIT)
    assert {"sidecar_digest_mismatch", "sidecar_invalid"} <= codes(report)
    assert report["status"] == "FAIL"


def test_missing_or_empty_artifacts_never_pass(build: tuple[Path, dict]) -> None:
    root, facts = build
    release = root / "dist" / "release"
    (release / f"utteran-setup-{VERSION}.exe").unlink()
    write(release / "stray.log", "x")
    assert {"missing_file", "release_unexpected_entry"} <= codes(verify(root, facts, COMMIT))
    shutil.rmtree(root / "dist")
    report = verify(root, facts, COMMIT)
    assert report["status"] == "FAIL"
    assert "missing_file" in codes(report)


def test_wrong_embedded_version_and_platform_fail(build: tuple[Path, dict]) -> None:
    root, facts = build
    write(root / "dist" / "staging" / "installer-gui" / "utteran-gui.exe", make_pe("0.1.80"))
    write(root / "dist" / "staging" / "portable-gui" / "utteran-gui.exe", make_pe(machine=X86))
    found = codes(verify(root, facts, COMMIT))
    assert {"version_mismatch", "wrong_platform"} <= found


def test_unversioned_or_unreadable_executable_fails(build: tuple[Path, dict]) -> None:
    root, facts = build
    write(root / "dist" / "staging" / "installer-gui" / "utteran-gui.exe", make_pe(None))
    write(root / "dist" / "staging" / "portable-gui" / "utteran-gui.exe", b"MZ broken")
    assert {"pe_version_missing", "pe_unreadable"} <= codes(verify(root, facts, COMMIT))


def test_inference_runtime_in_gui_bundle_fails_but_core_source_is_allowed(
    build: tuple[Path, dict],
) -> None:
    root, facts = build
    internal = root / "dist" / "staging" / "installer-gui" / "_internal"
    write(internal / "torch" / "__init__.py", "")
    write(internal / "c10.dll", b"x")
    report = verify(root, facts, COMMIT)
    hits = {f["subject"] for f in report["findings"] if f["code"] == "forbidden_runtime"}
    assert hits == {
        "dist/staging/installer-gui/_internal/torch/__init__.py",
        "dist/staging/installer-gui/_internal/c10.dll",
    }
    portable = root / "dist" / "staging" / "portable-gui"
    write(portable / "src" / "utteran" / "native.pyd", b"x")
    report = verify(root, facts, COMMIT)
    assert "dist/staging/portable-gui/src/utteran/native.pyd" in {
        f["subject"] for f in report["findings"] if f["code"] == "forbidden_runtime"
    }


def test_pyinstaller_analysis_is_read_and_enforced(build: tuple[Path, dict]) -> None:
    root, facts = build
    write(root / "build" / "gui" / "Analysis-00.toc", analysis_toc(("torch.nn", "utteran.cli")))
    write(root / "build" / "portable" / "gui" / "Analysis-00.toc", "not python {")
    report = verify(root, facts, COMMIT)
    subjects = {(f["code"], f["subject"]) for f in report["findings"]}
    assert ("forbidden_module_analyzed", "build/gui/Analysis-00.toc:torch.nn") in subjects
    assert ("forbidden_module_analyzed", "build/gui/Analysis-00.toc:utteran.cli") in subjects
    assert ("pyinstaller_analysis_unreadable", "build/portable/gui/Analysis-00.toc") in subjects
    write(root / "build" / "portable" / "gui" / "Analysis-00.toc", repr(([], [])))
    assert "pyinstaller_analysis_unreadable" in codes(verify(root, facts, COMMIT))


def test_missing_next_ui_native_module_or_metadata_fails(build: tuple[Path, dict]) -> None:
    root, facts = build
    internal = root / "dist" / "staging" / "installer-gui" / "_internal"
    shutil.rmtree(internal / "utteran_gui" / "web-next")
    shutil.rmtree(internal / "utteran_native_fs")
    shutil.rmtree(internal / f"utteran-{VERSION}.dist-info")
    write(internal / "utteran-0.1.80.dist-info" / "METADATA", "stale")
    found = codes(verify(root, facts, COMMIT))
    assert {"next_ui_missing", "native_module_missing", "version_metadata_missing"} <= found


def test_next_ui_index_without_built_assets_fails(build: tuple[Path, dict]) -> None:
    root, facts = build
    assets = root / "dist" / "staging" / "portable-gui" / "_internal" / "utteran_gui" / "web-next"
    shutil.rmtree(assets / "assets")
    assert "next_ui_missing" in codes(verify(root, facts, COMMIT))


def test_unsafe_zip_entries_are_rejected(build: tuple[Path, dict]) -> None:
    root, facts = build
    rezip(root, extra={"src\\..\\escape.txt": b"x"})
    assert "zip_unsafe_entry" in codes(verify(root, facts, COMMIT))
    rezip(root, extra={"../escape.txt": b"x"})
    assert "zip_unsafe_entry" in codes(verify(root, facts, COMMIT))
    symlink = zipfile.ZipInfo("link")
    symlink.external_attr = 0o120777 << 16
    archive = root / "dist" / "release" / f"utteran-portable-{VERSION}.zip"
    with zipfile.ZipFile(archive, "a") as handle:
        handle.writestr(symlink, "target")
    sidecar(archive)
    assert "zip_unsafe_entry" in codes(verify(root, facts, COMMIT))


def backslash_zip(root: Path, change: str | None = None) -> None:
    """Rewrite the portable ZIP the way Windows PowerShell 5.1 Compress-Archive does."""
    archive = root / "dist" / "release" / f"utteran-portable-{VERSION}.zip"
    with zipfile.ZipFile(archive) as handle:
        members = [(info, handle.read(info)) for info in handle.infolist()]
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as handle:
        for info, data in members:
            if info.filename.replace("\\", "/") == change:
                data += b"changed"
            entry = zipfile.ZipInfo(info.filename, info.date_time)
            # ZipInfo turns "\\" into "/" on Windows, so set the stored name afterwards.
            entry.filename = entry.orig_filename = info.filename.replace("/", "\\")
            entry.compress_type = zipfile.ZIP_DEFLATED
            handle.writestr(entry, data)
    sidecar(archive)


def test_backslash_separators_fail_but_other_zip_checks_still_run(
    build: tuple[Path, dict],
) -> None:
    root, facts = build
    backslash_zip(root)
    report = verify(root, facts, COMMIT)
    assert codes(report) == {"zip_backslash_separator"}
    zip_summary = report["artifacts"]["portable"]["zip"]
    assert zip_summary["backslash_entries"] > 10
    backslash_zip(root, change="icon/utteran.ico")
    assert codes(verify(root, facts, COMMIT)) == {
        "zip_backslash_separator",
        "zip_content_mismatch",
        "zip_sha256_mismatch",
        "zip_source_mismatch",
    }


def test_zip_members_are_compared_by_sha256_not_only_size_and_crc(
    build: tuple[Path, dict], monkeypatch: pytest.MonkeyPatch
) -> None:
    """#145 review P2: a member with the same size and CRC-32 but other bytes still fails."""
    from release_dryrun import verify as verify_module
    from release_dryrun.verify import zip_tree_mismatches

    root, facts = build
    staging = root / "dist" / "staging" / "portable-gui"
    archive = root / "dist" / "release" / f"utteran-portable-{VERSION}.zip"
    assert zip_tree_mismatches(archive, staging) == 0
    target = staging / "icon" / "utteran.ico"
    original = target.read_bytes()
    target.write_bytes(bytes(b ^ 0xFF for b in original))  # same size, other bytes
    with zipfile.ZipFile(archive) as zf:
        crcs = {info.filename: info.CRC for info in zf.infolist()}
    # Simulate a CRC-32 collision: the size+CRC check alone would pass.
    monkeypatch.setattr(
        verify_module, "crc32_file", lambda path: crcs[path.relative_to(staging).as_posix()]
    )
    report = verify(root, facts, COMMIT)
    found = {(f["code"], f["subject"]) for f in report["findings"]}
    assert ("zip_sha256_mismatch", f"dist/release/utteran-portable-{VERSION}.zip:1") in found
    assert not any(f["code"] == "zip_content_mismatch" for f in report["findings"])
    assert zip_tree_mismatches(archive, staging) == 1


def test_zip_must_match_staging_and_repository_sources(build: tuple[Path, dict]) -> None:
    root, facts = build
    rezip(root, drop="setup.ps1", extra={"extra.txt": b"x"})
    found = codes(verify(root, facts, COMMIT))
    assert {"zip_inventory_mismatch", "zip_missing_entry"} <= found

    rezip(root)
    write(root / "packaging" / "README.portable.md", "# changed after the build\n")
    assert "zip_source_mismatch" in codes(verify(root, facts, COMMIT))


def test_truncated_zip_is_not_a_pass(build: tuple[Path, dict]) -> None:
    root, facts = build
    archive = root / "dist" / "release" / f"utteran-portable-{VERSION}.zip"
    archive.write_bytes(archive.read_bytes()[:200])
    sidecar(archive)
    assert codes(verify(root, facts, COMMIT)) & {"zip_unreadable", "zip_corrupt"}


def test_bytecode_in_portable_payload_fails(build: tuple[Path, dict]) -> None:
    root, facts = build
    portable = root / "dist" / "staging" / "portable-gui"
    write(portable / "src" / "utteran" / "__pycache__" / "x.cpython-312.pyc", b"\0")
    assert "bytecode_in_payload" in codes(verify(root, facts, COMMIT))


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"source_commit": "0" * 40}, "source_commit_mismatch"),
        ({"source_dirty": True}, "source_tree_dirty"),
        ({"source_dirty": "no"}, "toolchain_fact_invalid"),
        ({"python_version": "3.13.1"}, "python_version_unsupported"),
        ({"pyinstaller_version": "6.11.0"}, "pyinstaller_version_mismatch"),
        ({"rustc_version": "rustc 1.90.0 (x)"}, "rustc_version_mismatch"),
        ({"iscc_version": "5.6.1"}, "iscc_version_unsupported"),
        ({"node_version": "v20.0.0"}, "node_version_mismatch"),
        ({"python_version": "C:\\" + "Users\\someone"}, "toolchain_fact_invalid"),
        ({"rustc_version": None}, "toolchain_fact_missing"),
    ],
)
def test_toolchain_and_source_facts_are_enforced(
    build: tuple[Path, dict], change: dict[str, Any], code: str
) -> None:
    root, facts = build
    facts = {k: v for k, v in {**facts, **change}.items() if v is not None}
    report = verify(root, facts, COMMIT)
    assert code in codes(report)
    assert "Users" not in json.dumps(report)


def test_expected_commit_must_be_a_full_sha(build: tuple[Path, dict]) -> None:
    root, facts = build
    assert "source_commit_invalid" in codes(verify(root, facts, "main"))


def test_installer_script_rules_are_compared(build: tuple[Path, dict]) -> None:
    root, facts = build
    script = root / "packaging" / "installer.iss"
    text = script.read_text(encoding="utf-8")
    text = text.replace("dist\\staging\\installer-gui", "dist\\other")
    script.write_text(text, encoding="utf-8")
    (root / "setup.ps1").unlink()
    report = verify(root, facts, COMMIT)
    subjects = {(f["code"], f["subject"]) for f in report["findings"]}
    assert ("iss_rule_mismatch", "GuiDistDir") in subjects
    assert ("iss_source_missing", "setup.ps1") in subjects


def test_version_mismatch_between_project_and_outputs_fails(build: tuple[Path, dict]) -> None:
    root, facts = build
    write(root / "pyproject.toml", '[project]\nname = "utteran"\nversion = "0.1.82"\n')
    found = codes(verify(root, facts, COMMIT))
    assert {"missing_file", "release_unexpected_entry", "version_mismatch"} <= found


def test_cli_writes_report_and_exit_code(build: tuple[Path, dict], tmp_path: Path) -> None:
    root, facts = build
    facts_path = write(tmp_path / "facts.json", json.dumps(facts))
    report_path = tmp_path / "out" / "report.json"
    summary_path = tmp_path / "summary.md"
    args = ["--root", str(root), "--facts", str(facts_path), "--expected-commit", COMMIT]
    assert main([*args, "--report", str(report_path), "--summary", str(summary_path)]) == 0
    assert json.loads(report_path.read_text(encoding="utf-8"))["status"] == "PASS"
    assert "dry run: PASS" in summary_path.read_text(encoding="utf-8")
    (root / "dist" / "release" / f"utteran-setup-{VERSION}.exe").write_bytes(b"MZ")
    assert main([*args, "--report", str(report_path)]) == 1
    write(facts_path, "[]")
    assert main([*args, "--report", str(report_path)]) == 2


# ---- static checks of the workflow -------------------------------------------------------


def load_workflow() -> dict[Any, Any]:
    data = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def all_steps(data: dict[Any, Any]) -> list[dict[str, Any]]:
    return [step for job in data["jobs"].values() for step in job["steps"]]


def test_workflow_triggers_only_on_its_own_files_and_manual_dispatch() -> None:
    data = load_workflow()
    triggers = data.get("on", data.get(True))
    assert set(triggers) == {"pull_request", "workflow_dispatch"}
    assert triggers["workflow_dispatch"] is None
    assert sorted(triggers["pull_request"]["paths"]) == sorted(
        [
            ".github/workflows/windows-package-dryrun.yml",
            "tools/release_dryrun/**",
            "tests/test_release_dryrun.py",
            # 0.1.82: a build.ps1 change re-runs the real build and its output checks.
            "build.ps1",
            # 0.2.0 sprint 2: notice folder and artifact privacy gate of the same build.
            "packaging/**",
            "tools/third_party_licenses.py",
            "tools/public_artifact_scan.py",
            "tests/test_release_notices.py",
        ]
    )


def test_workflow_is_read_only_without_secrets_or_publishing() -> None:
    data = load_workflow()
    text = WORKFLOW.read_text(encoding="utf-8")
    assert data["permissions"] == {"contents": "read"}
    for job in data["jobs"].values():
        assert "permissions" not in job
        assert job["runs-on"] == "windows-2022"
        assert 0 < job["timeout-minutes"] <= 120
    assert data["concurrency"]["cancel-in-progress"]
    for forbidden in (
        "pull_request_target",
        "secrets.",
        "id-token",
        "attest",
        "continue-on-error",
        "|| true",
        "gh release",
        "SignCommand",
        "GITHUB_TOKEN",
        "contents: write",
    ):
        assert forbidden not in text, forbidden


def test_workflow_pins_actions_and_disables_credential_persistence() -> None:
    steps = all_steps(load_workflow())
    uses = [step["uses"] for step in steps if "uses" in step]
    assert uses
    for ref in uses:
        assert ref.startswith("./.github/actions/") or re.fullmatch(
            r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", ref
        ), ref
    checkouts = [
        step for step in steps if str(step.get("uses", "")).startswith("actions/checkout@")
    ]
    assert len(checkouts) == 1
    assert checkouts[0]["with"]["persist-credentials"] is False


def test_workflow_uploads_only_the_redacted_report() -> None:
    steps = all_steps(load_workflow())
    uploads = [s for s in steps if str(s.get("uses", "")).startswith("actions/upload-artifact@")]
    assert len(uploads) == 1
    options = uploads[0]["with"]
    paths = str(options["path"]).splitlines()
    # Sprint 2: the value-free privacy gate report travels with the dry-run report.
    # Sprint 3: plus the installed-tree comparison and the install/uninstall facts; the final
    # limited fix (#146 P2-5): plus the value-free build-path classification.
    assert [Path(p).name for p in paths] == [
        "privacy-report.json",
        "build-paths.json",
        "report.json",
        "installed-report.json",
        "install-uninstall.json",
        "smoke-portable.json",
        "smoke-negative-control.json",
        "smoke-installed.json",
    ]
    assert not re.search(r"\.(exe|zip|log)\b|dist|staging|pyi-", str(options["path"]))
    assert int(options["retention-days"]) <= 7


def test_workflow_runs_the_real_build_script_and_the_checker() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\\build.ps1" in text
    assert "python -m tools.release_dryrun" in text
    assert "npm run audit:prod" in text
    assert "npm run build" in text
    assert "git status --porcelain" in text
    # The pinned compiler is verified before use; an unknown or unsigned one stops the job.
    assert re.search(r'INNO_SETUP_ISCC_SHA256: "[0-9a-f]{64}"', text)
    assert "inno_setup_digest_mismatch" in text
    assert "Get-AuthenticodeSignature" in text


def test_notices_are_checked_only_when_asked(build: tuple[Path, dict]) -> None:
    """Sprint 2: ``--notices`` adds the THIRD_PARTY_LICENSES check of both staging trees."""
    root, facts = build
    plain = verify(root, facts, COMMIT)
    assert plain["status"] == "PASS"
    report = verify(root, facts, COMMIT, notices=True)
    missing = {f["subject"] for f in report["findings"] if f["code"] == "notice_index_missing"}
    assert missing == {
        "dist/staging/installer-gui/THIRD_PARTY_LICENSES",
        "dist/staging/portable-gui/THIRD_PARTY_LICENSES",
    }
    assert report["status"] == "FAIL"


def _payload(root: Path, temp: Path, flavor: str, staging: str) -> None:
    exe = root / "dist" / "staging" / staging / "utteran-gui.exe"
    write(temp / f"pyi-{flavor}" / "pyz" / "00001-0-module", b"synthetic module bytes")
    summary = {
        "exe_sha256": hashlib.sha256(exe.read_bytes()).hexdigest(),
        "pkg_entries": 3,
        "pyz_entries": 1,
        "files_written": 1,
        "findings": [],
    }
    write(temp / f"pyi-{flavor}.json", json.dumps(summary))


def test_privacy_gate_scans_every_form_of_the_same_build(
    build: tuple[Path, dict], tmp_path: Path
) -> None:
    from release_dryrun.privacy_gate import run_gate, summary_markdown

    root, _facts = build
    # The synthetic PE stubs are not well-formed PE images; the gate's attribution rules
    # are covered with plain bytes here (real PE/PyInstaller/Inno codes in the scanner tests).
    for staging in ("installer-gui", "portable-gui"):
        write(root / "dist" / "staging" / staging / "utteran-gui.exe", b"synthetic exe")
        native = root / "dist" / "staging" / staging / "_internal" / "utteran_native_fs"
        write(native / "utteran_native_fs.pyd", b"synthetic module")
    rezip(root)
    installer = root / "dist" / "release" / f"utteran-setup-{VERSION}.exe"
    write(installer, b"synthetic installer")
    sidecar(installer)
    temp = tmp_path / "privacy"
    _payload(root, temp, "installer", "installer-gui")
    _payload(root, temp, "portable", "portable-gui")
    report = run_gate(root, temp)
    assert report["status"] == "PASS", report["findings"]
    assert set(report["inputs"]) == {
        "installer-payload",
        "portable-staging",
        "portable-zip",
        "installer",
        "installer-exe",
        "portable-exe",
        "installer-pyinstaller",
        "portable-pyinstaller",
    }
    assert report["installer_payload_files"] > 10
    assert report["inputs"]["portable-zip"]["sha256"]
    text = summary_markdown(report) + json.dumps(report)
    assert str(root) not in text and str(temp) not in text

    # A value in the raw installer outside any proven embedded region blocks (#145 P1).
    write(installer, "synthetic installer " + "x" + "@" + "private" + "mail.test")
    sidecar(installer)
    raw = run_gate(root, tmp_path / "privacy-raw")
    found = {(f["code"], f["subject"]) for f in raw["findings"]}
    assert ("privacy_blocking_unexplained", "installer") in found
    assert ("privacy_embedded_layout_unproven", "installer") in found
    assert raw["embedded_evidence"]["installer"]["layout_findings"] == ["inno_pe_invalid"]
    write(installer, b"synthetic installer")
    sidecar(installer)

    # A private value in the shipped tree blocks; a payload that was not read is unverified.
    mail = "someone" + "@" + "private" + "mail.test"
    write(root / "dist" / "staging" / "portable-gui" / "notes.txt", mail)
    shutil.rmtree(temp / "pyi-installer")
    temp2 = tmp_path / "privacy2"
    _payload(root, temp2, "portable", "portable-gui")
    failed = run_gate(root, temp2)
    found = {(f["code"], f["subject"]) for f in failed["findings"]}
    assert ("privacy_blocking_unexplained", "portable-staging") in found
    assert ("privacy_payload_unverified", "installer-exe") in found


def test_blocking_hits_are_attributed_only_with_proof(tmp_path: Path) -> None:
    """Sprint 2: upstream text is explained by identity or by its source; own code never."""
    from release_dryrun import attribution
    from release_dryrun.privacy_gate import _scanner

    scanner = _scanner()
    mail = ("upstream" + "author").encode() + b"@" + b"python" + b"lib.test"
    root = tmp_path / "checkout"
    site = write(root / ".venvs" / "win-gui-build" / "Lib" / "site-packages" / "pkg" / "x.py", b"")
    # The distribution record that makes "pkg" a known component name (#145 review P2).
    write(site.parents[1] / "pkg-1.0.dist-info" / "RECORD", "pkg/x.py,,\npkg/data.txt,,\n")
    home = tmp_path / "python"
    write(root / ".venvs" / "win-gui-build" / "pyvenv.cfg", f"home = {home}\n")
    write(home / "Lib" / "tarfile.py", b'__credits__ = "' + mail + b'"\n')
    write(site.parent / "data.txt", b"contact " + mail)
    write(root / "src" / "utteran_gui" / "own.py", b"x = '" + mail + b"'\n")
    write(
        root / "build" / "gui" / "PYZ-00.toc",
        repr(([("utteran_gui.own", str(root / "src/utteran_gui/own.py"), "PYMODULE")],)),
    )
    ctx = attribution.Context(root, scanner)

    staging = tmp_path / "staging"
    write(staging / "_internal" / "pkg" / "data.txt", b"contact " + mail)  # identical original
    write(staging / "_internal" / "pkg" / "changed.txt", b"other " + mail)  # no original
    with zipfile.ZipFile(write(staging / "_internal" / "base_library.zip", b""), "w") as zf:
        zf.writestr("tarfile.pyc", b"\0compiled " + mail)
    counts, names = attribution.attribute_tree(ctx, staging, kind="staging", flavor="installer")
    assert names == 0
    assert counts[("email-address", "upstream-file:pkg")] == 1
    assert counts[("email-address", "upstream-source:stdlib")] == 1
    assert counts[("email-address", "unexplained")] == 1

    payload = tmp_path / "payload"
    write(payload / "pyz" / "00001-0-tarfile", b"\0" + mail)
    write(payload / "pyz" / "00002-0-utteran_gui.own", b"\0" + mail)
    counts, _ = attribution.attribute_tree(ctx, payload, kind="payload", flavor="installer")
    assert counts[("email-address", "upstream-source:stdlib")] == 1
    assert counts[("email-address", "own-code")] == 1
    write(payload / "pyz" / "00003-0-missing.mod", b"\0" + mail)
    counts, _ = attribution.attribute_tree(ctx, payload, kind="payload", flavor="installer")
    # A name no record of this build vouches for is never reported (#145 review P2).
    assert counts[("email-address", "unexplained:other")] == 1
    assert not any("missing" in bucket for _detector, bucket in counts)


def test_labels_name_only_components_known_from_this_build(tmp_path: Path) -> None:
    """#145 review P2: an unknown folder or module name (e.g. a person's name) is "other"."""
    from release_dryrun import attribution
    from release_dryrun.privacy_gate import _scanner

    root = tmp_path / "checkout"
    site = root / ".venvs" / "win-gui-build" / "Lib" / "site-packages"
    write(site / "certifi-1.0.dist-info" / "RECORD", "certifi/cacert.pem,,\n")
    ctx = attribution.Context(root, _scanner())
    assert ctx.component("certifi") == "certifi"
    assert ctx.component("certifi-1.0.dist-info") == "certifi-1.0.dist-info"
    assert ctx.component("json") == "json"  # standard library module list
    secret = "Taro" + "Yamada"
    assert ctx.component(secret) == "other"
    assert ctx.label("upstream-file", secret) == "upstream-file:other"

    staging = tmp_path / "staging"
    write(staging / "_internal" / secret / "clip.mp4.txt", b"see recording.mp4 here")
    write(staging / "_internal" / "certifi" / "cacert.pem", b"-----")
    labels = attribution.review_labels(ctx, staging, kind="staging")
    assert labels and all(secret not in key for key in labels)
    assert any(key.endswith(":other") for key in labels)
    assert any(key.endswith(":certifi") for key in labels)

    payload = tmp_path / "payload"
    write(payload / "pyz" / f"00001-0-{secret}.mod", b"\0" + b"x@" + b"private" + b"mail.test")
    counts, _ = attribution.attribute_tree(ctx, payload, kind="payload", flavor="installer")
    assert set(counts) == {("email-address", "unexplained:other")}


def test_escaped_source_literals_explain_compiled_values(tmp_path: Path) -> None:
    from release_dryrun import attribution

    path = "C:" + "\\" + "Users" + "\\" + "upstreamdev" + "\\" + "docs"
    source = write(tmp_path / "mod.py", "EXAMPLE = '" + path.replace("\\", "\\\\") + "'\n")
    assert path.encode() not in source.read_bytes()
    assert attribution._values_in(source, [path.encode()])
    assert not attribution._values_in(source, [path.encode() + b"x"])


def test_gate_fails_on_any_unexplained_or_own_code_bucket() -> None:
    import inspect

    from release_dryrun import privacy_gate

    source = inspect.getsource(privacy_gate.run_gate)
    assert '":unexplained" in key' in source and '":own-code"' in source


def test_path_match_running_into_marshal_bytes_is_explained_by_its_constant(
    tmp_path: Path,
) -> None:
    from release_dryrun import attribution
    from release_dryrun.privacy_gate import _scanner

    scanner = _scanner()
    path = "C:" + "\\" + "Users" + "\\" + "Shared"
    source = write(tmp_path / "mod.py", 'r"""Shared folder e.g. ``' + path + '``."""\n')
    compiled_tail = (path + "``.").encode() + b"\x29\x01"  # string end, then marshal bytes
    value = next(v for d, v, _w in attribution.blocking_matches(scanner, compiled_tail, name=None))
    assert value not in source.read_bytes()
    assert attribution._values_in(source, [value], scanner, "absolute-user-path")
    other = ("C:" + "\\" + "Users" + "\\" + "Somebody").encode() + b"\x29"
    assert not attribution._values_in(source, [other], scanner, "absolute-user-path")


def _install(root: Path, target: Path) -> None:
    """What Inno Setup's engine writes: every [Files] source under its name, plus unins000.*."""
    from release_dryrun.verify import installer_payload

    text = (root / "packaging" / "installer.iss").read_text(encoding="utf-8-sig")
    payload, problems, _rules = installer_payload(root, text)
    assert not problems
    for name, source in payload.items():
        write(target / name, source.read_bytes())
    write(target / "unins000.exe", make_pe())
    write(target / "unins000.dat", b"uninstall log")


def test_installed_tree_matches_installer_script_sources(
    build: tuple[Path, dict], tmp_path: Path
) -> None:
    """Sprint 3: the installer's own installation is compared file by file with [Files]."""
    from release_dryrun.installed import check_installed
    from release_dryrun.installed import main as installed_main

    root, _facts = build
    target = tmp_path / "installed"
    _install(root, target)
    report = check_installed(root, target)
    assert report["status"] == "PASS", report["findings"]
    assert report["installed_files"] == report["payload_files"] + 2
    assert report["identical"] == report["payload_files"] > 0
    assert str(tmp_path) not in json.dumps(report)

    out = tmp_path / "out" / "installed.json"
    assert (
        installed_main(["--root", str(root), "--install-dir", str(target), "--report", str(out)])
        == 0
    )
    assert json.loads(out.read_text(encoding="utf-8"))["status"] == "PASS"


def test_installed_tree_differences_fail(build: tuple[Path, dict], tmp_path: Path) -> None:
    from release_dryrun.installed import check_installed

    root, _facts = build
    target = tmp_path / "installed"
    _install(root, target)
    (target / "LICENSE").unlink()
    write(target / "setup.ps1", "tampered")
    write(target / "unexpected.dll", b"extra")
    (target / "unins000.dat").unlink()
    report = check_installed(root, target)
    assert report["status"] == "FAIL"
    assert {(f["code"], f["subject"]) for f in report["findings"]} == {
        ("installed_missing", "LICENSE"),
        ("installed_content_mismatch", "setup.ps1"),
        ("installed_extra", "unexpected.dll"),
        ("installed_uninstaller_missing", "unins000.dat"),
    }
    assert check_installed(root, tmp_path / "absent")["status"] == "FAIL"


def test_workflow_installs_compares_and_uninstalls_the_built_installer() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "python -m tools.release_dryrun.installed" in text
    assert '"/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-"' in text
    assert "unins000.exe" in text
    for fact in (
        "user_data_marker_kept",
        "shared_uv_kept",
        "managed_ffmpeg_removed",
        "shortcut_has_no_arguments",
        "uninstall_entry_removed",
    ):
        assert fact in text


def _drop_from_portable(root: Path, rel: str) -> None:
    """Remove a path from the portable staging and rebuild the ZIP from it (both sides lack it)."""
    target = root / "dist" / "staging" / "portable-gui" / rel
    if target.is_dir():
        shutil.rmtree(target)
    else:
        target.unlink()
    rezip(root)


@pytest.mark.parametrize(
    ("dropped", "code", "subject"),
    [
        ("src/utteran_contracts", "zip_source_package_missing", "src/utteran_contracts"),
        ("src/utteran_control", "zip_source_package_missing", "src/utteran_control"),
        ("src/utteran_settings/core.py", "zip_missing_entry", "src/utteran_settings/core.py"),
    ],
)
def test_portable_payload_missing_a_declared_package_fails(
    build: tuple[Path, dict], dropped: str, code: str, subject: str
) -> None:
    """#146 P0: staging and ZIP agree with each other, but both lack a declared package (file)."""
    root, facts = build
    _drop_from_portable(root, dropped)
    report = verify(root, facts, COMMIT)
    assert report["status"] == "FAIL"
    found = {(f["code"], f["subject"].split(":", 1)[-1]) for f in report["findings"]}
    assert (code, subject) in found
    assert "zip_inventory_mismatch" not in codes(report)


def test_package_declared_in_pyproject_but_not_shipped_fails(build: tuple[Path, dict]) -> None:
    """A package added to pyproject.toml later is caught although nothing else knows about it."""
    root, facts = build
    write(root / "src" / "utteran_newpkg" / "__init__.py", "")
    text = (root / "pyproject.toml").read_text(encoding="utf-8")
    write(
        root / "pyproject.toml",
        text.replace('"src/utteran_control"]', '"src/utteran_control", "src/utteran_newpkg"]'),
    )
    report = verify(root, facts, COMMIT)
    found = {(f["code"], f["subject"].split(":", 1)[-1]) for f in report["findings"]}
    assert ("zip_source_package_missing", "src/utteran_newpkg") in found
    assert ("iss_source_package_missing", "src/utteran_newpkg") in found


def test_installer_script_without_a_declared_package_fails(build: tuple[Path, dict]) -> None:
    root, facts = build
    script = root / "packaging" / "installer.iss"
    lines = script.read_text(encoding="utf-8").splitlines(keepends=True)
    script.write_text(
        "".join(line for line in lines if "src\\utteran_settings" not in line), encoding="utf-8"
    )
    report = verify(root, facts, COMMIT)
    assert ("iss_source_package_missing", "src/utteran_settings") in {
        (f["code"], f["subject"]) for f in report["findings"]
    }


def test_installed_tree_is_checked_against_pyproject_not_only_installer_script(
    build: tuple[Path, dict], tmp_path: Path
) -> None:
    """Even if installer.iss and the installation agree, a missing declared package fails."""
    from release_dryrun.installed import check_installed

    root, _facts = build
    script = root / "packaging" / "installer.iss"
    lines = script.read_text(encoding="utf-8").splitlines(keepends=True)
    script.write_text(
        "".join(line for line in lines if "src\\utteran_contracts" not in line), encoding="utf-8"
    )
    target = tmp_path / "installed"
    _install(root, target)
    report = check_installed(root, target)
    pairs = {(f["code"], f["subject"]) for f in report["findings"]}
    assert ("installed_source_package_missing", "src/utteran_contracts") in pairs
    assert report["status"] == "FAIL"

    # A partly copied package and changed bytes fail too.
    script.write_text("".join(lines), encoding="utf-8")
    shutil.rmtree(target)
    _install(root, target)
    (target / "src" / "utteran_control" / "core.py").unlink()
    write(target / "src" / "utteran_settings" / "core.py", "tampered\n")
    pairs = {(f["code"], f["subject"]) for f in check_installed(root, target)["findings"]}
    assert ("installed_source_file_missing", "src/utteran_control/core.py") in pairs
    assert ("installed_source_file_mismatch", "src/utteran_settings/core.py") in pairs


def test_source_packages_cli_lists_the_declaration_and_checks_the_script(
    build: tuple[Path, dict], capsys: pytest.CaptureFixture[str]
) -> None:
    from release_dryrun.source_packages import main as packages_main

    root, _facts = build
    iss = root / "packaging" / "installer.iss"
    assert packages_main(["--root", str(root), "--installer-iss", str(iss)]) == 0
    assert capsys.readouterr().out.split() == [f"src/{p}" for p in PACKAGES]
    lines = iss.read_text(encoding="utf-8").splitlines(keepends=True)
    iss.write_text(
        "".join(line for line in lines if "src\\utteran_control" not in line), encoding="utf-8"
    )
    assert packages_main(["--root", str(root), "--installer-iss", str(iss)]) == 1
    assert "does not carry src/utteran_control" in capsys.readouterr().err
    write(root / "pyproject.toml", '[project]\nname = "utteran"\n')
    assert packages_main(["--root", str(root)]) == 1


def test_real_build_script_and_installer_carry_every_declared_package() -> None:
    from release_dryrun.source_packages import package_files, wheel_packages
    from release_dryrun.verify import installer_payload

    packages = wheel_packages(REPO)
    assert len(packages) == 6
    text = (REPO / "packaging" / "installer.iss").read_text(encoding="utf-8-sig")
    payload, _problems, _rules = installer_payload(REPO, text)
    assert set(package_files(REPO, packages)) <= set(payload)
    build = (REPO / "build.ps1").read_text(encoding="utf-8-sig")
    assert "tools\\release_dryrun\\source_packages.py" in build
    assert '@("icon") + @($SourcePackages' in build
    assert build.index("source_packages.py") < build.index('"Compiling installer with Inno Setup"')


class _Done:
    def __init__(self, returncode: int = 0, stdout: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = ""


def _fake_runs(
    monkeypatch: pytest.MonkeyPatch, *, failed: list[str], tree: Path
) -> list[list[str]]:
    import release_dryrun.dist_smoke as smoke

    calls: list[list[str]] = []

    def run(cmd: list[str], **kwargs: Any) -> _Done:
        calls.append(cmd)
        assert "PYTHONPATH" not in kwargs["env"] and "VIRTUAL_ENV" not in kwargs["env"]
        assert kwargs["env"]["UV_PROJECT_ENVIRONMENT"].endswith("venv")
        if cmd[1:3] == ["sync", "--locked"]:
            assert kwargs["cwd"] == tree
            return _Done()
        if "-c" in cmd:
            imported = [m for m in json.loads(cmd[-1]) if m not in failed]
            result = {
                "imported": imported,
                "failed": [
                    {"module": m, "error": "ModuleNotFoundError", "missing": m} for m in failed
                ],
                "outside_tree": [],
            }
            return _Done(stdout=json.dumps(result))
        if cmd[-1] == "--help":
            return _Done(1 if failed else 0)
        write(tree / "logs" / "cli" / "run.jsonl", "{}")  # the CLI logs below its folder
        return _Done(1 if failed else 0, "{}" if not failed else "")

    monkeypatch.setattr(smoke.subprocess, "run", run)
    monkeypatch.setattr(smoke.shutil, "which", lambda name: "uv")
    return calls


def _smoke_tree(root: Path, tmp_path: Path, drop: tuple[str, ...] = ()) -> Path:
    tree = tmp_path / "dist"
    for name in ("pyproject.toml", "uv.lock"):
        shutil.copyfile(root / name, write(tree / name, ""))
    for package in PACKAGES:
        if package not in drop:
            shutil.copytree(
                root / "src" / package,
                tree / "src" / package,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )
    return tree


def test_distribution_smoke_passes_and_cleans_only_its_own_logs(
    build: tuple[Path, dict], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from release_dryrun.dist_smoke import main as smoke_main

    root, _facts = build
    tree = _smoke_tree(root, tmp_path)
    calls = _fake_runs(monkeypatch, failed=[], tree=tree)
    out = tmp_path / "smoke.json"
    args = [
        "--root",
        str(root),
        "--tree",
        str(tree),
        "--work",
        str(tmp_path / "w"),
        "--report",
        str(out),
    ]
    assert smoke_main(args) == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["status"] == "PASS" and report["own_log_files_removed"] == 1
    assert report["declared_packages"] == list(PACKAGES)
    assert not (tree / "logs").exists()
    assert [c[1:3] for c in calls if c[0] == "uv"] == [["sync", "--locked"]]
    assert str(tmp_path) not in json.dumps(report)
    # The negative control mode refuses a smoke that did not fail.
    assert smoke_main([*args, "--expect-fail"]) == 1


def test_distribution_smoke_fails_on_missing_packages_and_control_catches_it(
    build: tuple[Path, dict], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from release_dryrun.dist_smoke import main as smoke_main

    root, _facts = build
    lost = ("utteran_contracts", "utteran_settings", "utteran_control")
    tree = _smoke_tree(root, tmp_path, drop=lost)
    _fake_runs(monkeypatch, failed=list(lost), tree=tree)
    out = tmp_path / "smoke.json"
    args = [
        "--root",
        str(root),
        "--tree",
        str(tree),
        "--work",
        str(tmp_path / "w"),
        "--report",
        str(out),
    ]
    assert smoke_main(args) == 1
    report = json.loads(out.read_text(encoding="utf-8"))
    assert {"smoke_import_failed", "smoke_cli_help_failed"} <= set(report["findings"])
    assert smoke_main([*args, "--expect-fail"]) == 0


def test_distribution_smoke_rejects_a_different_lock_or_project(
    build: tuple[Path, dict], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from release_dryrun.dist_smoke import run_smoke

    root, _facts = build
    tree = _smoke_tree(root, tmp_path)
    write(tree / "uv.lock", "changed\n")
    _fake_runs(monkeypatch, failed=[], tree=tree)
    assert "smoke_uv_lock_differs" in run_smoke(root, tree, tmp_path / "w")["findings"]


def test_workflow_runs_the_distribution_smoke_and_its_negative_control() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert text.count("tools\\release_dryrun\\dist_smoke.py") == 3
    assert "--label portable" in text and "--label installed" in text
    assert "--expect-fail" in text and "smoke_negative_control_not_caught" in text
    assert text.index("--label installed") < text.index('"unins000.exe"')


def test_workflow_classifies_build_paths_of_every_form_after_the_privacy_gate() -> None:
    """#146 final P2-5: counts by origin for every form; blocking codes stop the job."""
    steps = all_steps(load_workflow())
    names = [str(s.get("name", "")) for s in steps]
    gate = names.index("Privacy gate for every distributable form of this build (value-free)")
    classify = names.index("Classify build paths in the native files of every form (value-free)")
    assert gate < classify
    run = str(steps[classify]["run"])
    for form in (
        "installer-staging",
        "portable-staging",
        "installer-pyinstaller",
        "portable-pyinstaller",
        "portable-zip",
        "installer-exe",
    ):
        assert f'"{form}=' in run
    assert "build_paths.py" in run and "--own-root $env:GITHUB_WORKSPACE" in run
    assert "if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }" in run
