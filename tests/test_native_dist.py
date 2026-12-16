from __future__ import annotations

import hashlib
import json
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
                "cmake_flags": ["-DWHISPER_OPENVINO=OFF", "-DGGML_VULKAN=OFF"],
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
