from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import sys
import zipfile
from pathlib import Path
from typing import Any

import pytest

from utteran.native import (
    WHISPER_CPP_COMMIT,
    WHISPER_CPP_PATCH_LEVEL,
    WHISPER_CPP_TAG,
    NativeBuilder,
)

sys.path.insert(0, str(Path(__file__).parents[1] / "tools"))
import native_dist
from native_dist import DistError, pack, verify

import utteran.native_dist as product_dist
from utteran.native_dist import native_build_id


def _fake_build(native_dir: Path, variant: str = "cpu", requires: list[str] | None = None) -> Path:
    """Lay out what a successful NativeBuilder build leaves behind (synthetic bytes)."""
    builder = NativeBuilder(native_dir)
    bin_dir = builder.build_dir(variant) / "bin" / "Release"
    bin_dir.mkdir(parents=True)
    executable = bin_dir / ("whisper-cli.exe" if sys.platform == "win32" else "whisper-cli")
    executable.write_bytes(b"synthetic whisper-cli")
    (bin_dir / "ggml.dll").write_bytes(b"synthetic ggml")
    (bin_dir / "whisper-cli.pdb").write_bytes(b"debug symbols stay out")
    (bin_dir / "libggml.so").write_bytes(b"dev symlink name stays out")
    (bin_dir / "libggml.so.0").write_bytes(b"synthetic soname lib")
    builder.source_dir.mkdir(parents=True)
    (builder.source_dir / "LICENSE").write_text("MIT whisper.cpp\n", encoding="utf-8")
    compiler = builder.build_dir(variant) / "CMakeFiles" / "3.30.0" / "CMakeCXXCompiler.cmake"
    compiler.parent.mkdir(parents=True)
    compiler.write_text(
        'set(CMAKE_CXX_COMPILER "/x/cl.exe")\n'
        'set(CMAKE_CXX_COMPILER_ID "MSVC")\nset(CMAKE_CXX_COMPILER_VERSION "19.40")\n',
        encoding="utf-8",
    )
    manifest = {
        "schema_version": 1,
        "platform": builder.platform,
        "whisper_cpp": {
            "tag": WHISPER_CPP_TAG,
            "commit": WHISPER_CPP_COMMIT,
            "patch_level": WHISPER_CPP_PATCH_LEVEL,
        },
        "built_at": "2026-12-16T00:00:00+09:00",
        "backends": {
            variant: {
                "executable": str(executable.resolve()),
                "patch_level": WHISPER_CPP_PATCH_LEVEL,
                "cmake_flags": ["-DWHISPER_OPENVINO=OFF", "-DGGML_VULKAN=OFF", "-DGGML_NATIVE=OFF"],
                "requires": requires or [],
            }
        },
        "errors": {},
    }
    builder.manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    return executable


@pytest.fixture
def packed(tmp_path: Path) -> Path:
    _fake_build(tmp_path / "native")
    return pack(tmp_path / "native", "cpu", tmp_path / "out")


def _rewrite(archive: Path, edit: Any) -> None:
    """Rebuild the archive through ``edit(entries)`` and refresh the sidecar hash."""
    with zipfile.ZipFile(archive) as source:
        entries = {info.filename: source.read(info) for info in source.infolist()}
    entries = edit(entries) or entries
    with zipfile.ZipFile(archive, "w") as target:
        for name, data in entries.items():
            target.writestr(name, data)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    archive.with_name(archive.name + ".sha256").write_text(f"{digest}  {archive.name}\n")


def _edit_manifest(archive: Path, change: Any) -> None:
    def edit(entries: dict[str, bytes]) -> None:
        manifest = json.loads(entries["manifest.json"])
        change(manifest)
        entries["manifest.json"] = json.dumps(manifest).encode()

    _rewrite(archive, edit)


def test_pack_records_files_hashes_and_provenance_without_paths(
    packed: Path, tmp_path: Path
) -> None:
    platform = NativeBuilder(tmp_path).platform
    assert packed.name == f"utteran-whisper-cpp-{WHISPER_CPP_TAG}-{platform}-cpu.zip"
    with zipfile.ZipFile(packed) as archive:
        names = set(archive.namelist())
        manifest = json.loads(archive.read("manifest.json"))
    executable = "whisper-cli.exe" if sys.platform == "win32" else "whisper-cli"
    assert names == {
        "manifest.json",
        executable,
        "ggml.dll",
        "libggml.so.0",
        "licenses/whisper.cpp-LICENSE",
        "licenses/utteran-LICENSE",
        "licenses/THIRD-PARTY-NOTICES.txt",
        "licenses/Apache-2.0.txt",
    }
    assert manifest["whisper_cpp"]["commit"] == WHISPER_CPP_COMMIT
    assert manifest["backends"]["cpu"]["executable"] == executable
    assert {item["path"] for item in manifest["files"]} == names - {"manifest.json"}
    assert manifest["provenance"]["build"]["cmake_cxx_compiler_id"] == "MSVC"
    assert str(tmp_path) not in json.dumps(manifest)
    assert "/x/cl.exe" not in json.dumps(manifest)


def test_pack_refuses_missing_or_stale_build(tmp_path: Path) -> None:
    with pytest.raises(DistError, match="utteran native build"):
        pack(tmp_path / "native", "cpu", tmp_path / "out")
    _fake_build(tmp_path / "native")
    manifest_path = NativeBuilder(tmp_path / "native").manifest_path
    data = json.loads(manifest_path.read_text())
    data["backends"]["cpu"]["patch_level"] = "older"
    manifest_path.write_text(json.dumps(data))
    with pytest.raises(DistError, match="no current cpu build"):
        pack(tmp_path / "native", "cpu", tmp_path / "out")


def test_pack_refuses_requires_that_do_not_match_variant(tmp_path: Path) -> None:
    _fake_build(tmp_path / "native", requires=["vulkan"])
    with pytest.raises(DistError, match="unexpected requires"):
        pack(tmp_path / "native", "cpu", tmp_path / "out")


def test_verify_and_extract_round_trip(packed: Path, tmp_path: Path) -> None:
    target = tmp_path / "install" / "cpu"
    manifest = verify(packed, variant="cpu", extract_to=target)
    executable = target / manifest["backends"]["cpu"]["executable"]
    assert executable.read_bytes() == b"synthetic whisper-cli"
    assert (target / "manifest.json").is_file()
    if sys.platform != "win32":
        assert executable.stat().st_mode & stat.S_IXUSR
    assert [p.name for p in target.parent.iterdir()] == ["cpu"]


def test_verify_refuses_existing_target_to_avoid_mixing_old_native(
    packed: Path, tmp_path: Path
) -> None:
    target = tmp_path / "install"
    target.mkdir()
    (target / "old.dll").write_bytes(b"old")
    with pytest.raises(DistError, match="already exists"):
        verify(packed, variant="cpu", extract_to=target)
    assert [p.name for p in target.iterdir()] == ["old.dll"]


def test_verify_refuses_wrong_archive_hash(packed: Path) -> None:
    with pytest.raises(DistError, match="archive SHA-256"):
        verify(packed, variant="cpu", expected_sha256="0" * 64)
    packed.with_name(packed.name + ".sha256").unlink()
    with pytest.raises(DistError, match="no expected SHA-256"):
        verify(packed, variant="cpu")


def test_verify_refuses_variant_and_platform_mismatch(packed: Path) -> None:
    with pytest.raises(DistError, match="variant mismatch"):
        verify(packed, variant="vulkan")
    with pytest.raises(DistError, match="platform mismatch"):
        verify(packed, variant="cpu", platform="other-arch")


def test_verify_refuses_tampered_file_and_leaves_no_partial_install(
    packed: Path, tmp_path: Path
) -> None:
    def tamper(entries: dict[str, bytes]) -> None:
        entries["ggml.dll"] = b"synthetic ggmX"

    _rewrite(packed, tamper)
    target = tmp_path / "install" / "cpu"
    with pytest.raises(DistError, match=r"SHA-256 mismatch: ggml\.dll"):
        verify(packed, variant="cpu", extract_to=target)
    assert list((tmp_path / "install").iterdir()) == []


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda m: m["whisper_cpp"].update(patch_level="old"), "patch level"),
        (lambda m: m["files"][0].update(sha256="Z" * 64), "malformed sha256"),
        (lambda m: m["files"][0].update(size=-1), "size out of range"),
        (lambda m: m["files"].append(dict(m["files"][0])), "duplicate file entry"),
        (lambda m: m["backends"]["cpu"].update(requires=["vulkan"]), "inconsistent"),
        (lambda m: m.update(kind="other"), "not a supported"),
    ],
)
def test_verify_refuses_bad_manifest(packed: Path, change: Any, message: str) -> None:
    _edit_manifest(packed, change)
    with pytest.raises(DistError, match=message):
        verify(packed, variant="cpu")


@pytest.mark.parametrize("name", ["../evil.dll", "/abs.dll", "C:evil.dll", "sub\\evil.dll"])
def test_verify_refuses_unsafe_entry_names(packed: Path, name: str) -> None:
    def add(entries: dict[str, bytes]) -> None:
        entries[name] = b"x"
        manifest = json.loads(entries["manifest.json"])
        manifest["files"].append(
            {"path": name, "sha256": hashlib.sha256(b"x").hexdigest(), "size": 1}
        )
        entries["manifest.json"] = json.dumps(manifest).encode()

    _rewrite(packed, add)
    with pytest.raises(DistError, match="not allowed"):
        verify(packed, variant="cpu")


def test_verify_refuses_unlisted_extra_entry(packed: Path) -> None:
    def add(entries: dict[str, bytes]) -> None:
        entries["extra.dll"] = b"x"

    _rewrite(packed, add)
    with pytest.raises(DistError, match="differ from the manifest"):
        verify(packed, variant="cpu")


def test_cli_reports_errors_with_exit_code(
    packed: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert native_dist.main(["verify", str(packed), "--variant", "cpu"]) == 0
    assert native_dist.main(["verify", str(packed), "--variant", "vulkan"]) == 1
    assert "variant mismatch" in capsys.readouterr().err


def test_smoke_uses_absolute_paths_for_relative_extract_target(
    packed: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[list[str], Path]] = []

    def fake_run(command: list[str], *, cwd: Path, **_: Any) -> Any:
        calls.append((command, cwd))
        return type("Result", (), {"returncode": 0})()

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(native_dist.subprocess, "run", fake_run)
    # Synthetic bytes are not PE files; the import check has its own tests.
    monkeypatch.setattr(native_dist, "check_dependencies", lambda *_a: [])
    assert (
        native_dist.main(
            ["verify", str(packed), "--variant", "cpu", "--extract-to", "install", "--smoke"]
        )
        == 0
    )
    [(command, cwd)] = calls
    assert cwd == tmp_path.resolve() / "install"
    assert Path(command[0]).is_absolute()
    assert Path(command[0]).parent == cwd and Path(command[0]).is_file()


# --------------------------------------------------------------------------- #8 H7 (0.1.81)


@pytest.mark.parametrize(
    "name", ["CON", "nul.dll", "Aux.txt", "COM1.dll", "lpt9", "evil.dll.", "licenses/PRN.txt"]
)
def test_verify_refuses_windows_reserved_and_trailing_dot_names(packed: Path, name: str) -> None:
    def add(entries: dict[str, bytes]) -> None:
        entries[name] = b"x"
        manifest = json.loads(entries["manifest.json"])
        manifest["files"].append(
            {"path": name, "sha256": hashlib.sha256(b"x").hexdigest(), "size": 1}
        )
        entries["manifest.json"] = json.dumps(manifest).encode()

    _rewrite(packed, add)
    with pytest.raises(DistError, match="not allowed"):
        verify(packed, variant="cpu")


def test_pack_refuses_a_host_specific_build(tmp_path: Path) -> None:
    _fake_build(tmp_path / "native")
    manifest_path = NativeBuilder(tmp_path / "native").manifest_path
    data = json.loads(manifest_path.read_text())
    data["backends"]["cpu"]["cmake_flags"] = ["-DWHISPER_OPENVINO=OFF", "-DGGML_VULKAN=OFF"]
    manifest_path.write_text(json.dumps(data))
    with pytest.raises(DistError, match="not built for distribution"):
        pack(tmp_path / "native", "cpu", tmp_path / "out")


def test_pack_records_build_identity_separate_from_the_app_version(packed: Path) -> None:
    with zipfile.ZipFile(packed) as archive:
        manifest = json.loads(archive.read("manifest.json"))
    assert manifest["distribution"] == {
        "build_id": native_build_id(),
        "cpu_baseline": "x86-64-avx2",
    }
    assert WHISPER_CPP_COMMIT[:12] in native_build_id()
    assert "0.1." not in native_build_id()


def test_verify_refuses_another_native_build_id(packed: Path) -> None:
    _edit_manifest(packed, lambda m: m["distribution"].update(build_id="whisper.cpp-old"))
    with pytest.raises(DistError, match="native build id"):
        verify(packed, variant="cpu")


def test_verify_extracts_the_bytes_it_hashed_even_if_the_file_is_swapped(
    packed: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    trusted = hashlib.sha256(packed.read_bytes()).hexdigest()
    swapped = tmp_path / "swapped.zip"
    shutil.copy(packed, swapped)

    def tamper(entries: dict[str, bytes]) -> None:
        entries["ggml.dll"] = b"attacker"
        manifest = json.loads(entries["manifest.json"])
        for item in manifest["files"]:
            if item["path"] == "ggml.dll":
                item.update(sha256=hashlib.sha256(b"attacker").hexdigest(), size=8)
        entries["manifest.json"] = json.dumps(manifest).encode()

    _rewrite(swapped, tamper)
    real_zipfile = zipfile.ZipFile

    def swap_then_open(file: Any, *args: Any, **kwargs: Any) -> zipfile.ZipFile:
        try:
            os.replace(swapped, packed)  # after the hash check, before reading entries
        except PermissionError:
            assert sys.platform == "win32"  # Windows refuses to replace the open archive
        return real_zipfile(file, *args, **kwargs)

    monkeypatch.setattr(product_dist.zipfile, "ZipFile", swap_then_open)
    target = tmp_path / "install"
    verify(packed, variant="cpu", expected_sha256=trusted, extract_to=target)
    assert (target / "ggml.dll").read_bytes() == b"synthetic ggml"


def _synthetic_pe(imports: list[str], delay: list[str] = ()) -> bytes:  # type: ignore[assignment]
    """Minimal PE32+ with one section holding import and delay-import tables."""
    section_rva, raw = 0x1000, 0x200
    body = bytearray(0x400)
    names_at = 0x200
    name_rvas = []
    cursor = names_at
    for name in [*imports, *delay]:
        body[cursor : cursor + len(name)] = name.encode()
        name_rvas.append(section_rva + cursor)
        cursor += len(name) + 1
    for index in range(len(imports)):
        body[20 * index + 12 : 20 * index + 16] = name_rvas[index].to_bytes(4, "little")
    delay_at = 0x100
    for index in range(len(delay)):
        offset = delay_at + 32 * index
        body[offset + 4 : offset + 8] = name_rvas[len(imports) + index].to_bytes(4, "little")
    header = bytearray(0x200)
    header[:2] = b"MZ"
    header[0x3C:0x40] = (0x40).to_bytes(4, "little")
    header[0x40:0x44] = b"PE\0\0"
    coff = 0x44
    header[coff + 2 : coff + 4] = (1).to_bytes(2, "little")
    header[coff + 16 : coff + 18] = (240).to_bytes(2, "little")
    optional = coff + 20
    header[optional : optional + 2] = (0x20B).to_bytes(2, "little")
    directories = optional + 112
    header[directories + 8 : directories + 12] = section_rva.to_bytes(4, "little")
    if delay:
        header[directories + 104 : directories + 108] = (section_rva + delay_at).to_bytes(
            4, "little"
        )
    table = optional + 240
    header[table + 8 : table + 12] = len(body).to_bytes(4, "little")
    header[table + 12 : table + 16] = section_rva.to_bytes(4, "little")
    header[table + 16 : table + 20] = len(body).to_bytes(4, "little")
    header[table + 20 : table + 24] = raw.to_bytes(4, "little")
    return bytes(header) + bytes(body)


def test_pe_imports_reads_normal_and_delay_load_tables(tmp_path: Path) -> None:
    path = tmp_path / "x.dll"
    path.write_bytes(_synthetic_pe(["KERNEL32.dll", "ggml.dll"], ["vulkan-1.dll"]))
    assert native_dist.pe_imports(path) == {"KERNEL32.dll", "ggml.dll", "vulkan-1.dll"}
    path.write_bytes(b"not a pe")
    with pytest.raises(DistError, match="not a PE"):
        native_dist.pe_imports(path)


def _win_manifest(files: list[str]) -> dict[str, Any]:
    return {"platform": "win-amd64", "files": [{"path": name} for name in files]}


def test_dependency_check_allows_bundle_os_and_declared_runtime_only(tmp_path: Path) -> None:
    (tmp_path / "whisper-cli.exe").write_bytes(
        _synthetic_pe(["whisper.dll", "KERNEL32.dll", "MSVCP140.dll", "VCOMP140.DLL"])
    )
    (tmp_path / "whisper.dll").write_bytes(_synthetic_pe(["vulkan-1.dll"]))
    manifest = _win_manifest(["whisper-cli.exe", "whisper.dll"])
    assert native_dist.check_dependencies(tmp_path, manifest, "vulkan") == [
        "kernel32.dll",
        "msvcp140.dll",
        "vcomp140.dll",
        "vulkan-1.dll",
    ]
    with pytest.raises(DistError, match=r"undeclared DLL: vulkan-1\.dll"):
        native_dist.check_dependencies(tmp_path, manifest, "cpu")
    (tmp_path / "whisper.dll").write_bytes(_synthetic_pe(["glslang.dll"]))
    with pytest.raises(DistError, match=r"undeclared DLL: glslang\.dll"):
        native_dist.check_dependencies(tmp_path, manifest, "vulkan")


def test_smoke_runs_under_a_clean_path_and_checks_the_transcription(
    packed: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "install"
    manifest = verify(packed, variant="cpu", extract_to=target)
    seen: list[tuple[list[str], dict[str, str]]] = []

    def fake_run(command: list[str], *, env: dict[str, str], **_: Any) -> Any:
        seen.append((command, env))
        if "-oj" in command:
            Path(command[command.index("-of") + 1] + ".json").write_text('{"transcription": []}')
        return type("Result", (), {"returncode": 0, "stderr": b""})()

    monkeypatch.setenv("PATH", "/developer/tools")
    monkeypatch.setattr(native_dist.subprocess, "run", fake_run)
    native_dist.smoke(target, manifest, "cpu", model=tmp_path / "m.bin", audio=tmp_path / "a.wav")
    assert len(seen) == 2
    assert all("/developer/tools" not in env.get("PATH", "") for _, env in seen)
