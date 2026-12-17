"""#8 H7 (0.1.81): Setup installs a pinned prebuilt whisper.cpp asset (synthetic fixtures)."""

from __future__ import annotations

import hashlib
import io
import json
import shutil
import sys
import types
import urllib.error
import zipfile
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

import utteran.native as native_module
from test_native_dist import _fake_build
from utteran import native_dist
from utteran.native import WHISPER_CPP_PATCH_LEVEL, NativeBuilder
from utteran.native_dist import DistError, install_prebuilt
from utteran_contracts import native_catalog
from utteran_contracts.native_catalog import NativeAsset

sys.path.insert(0, str(Path(__file__).parents[1] / "tools"))
import native_dist as dist_tool


@pytest.fixture
def archive(tmp_path: Path) -> Path:
    """A real packed archive of a synthetic build (cpu, distribution flags)."""
    _fake_build(tmp_path / "builder")
    return dist_tool.pack(tmp_path / "builder", "cpu", tmp_path / "out")


#: The real shipped catalog, read before the autouse fixture swaps it out.
_REAL_CATALOG = dict(native_catalog.NATIVE_ASSETS)
_SHIPPED: dict[tuple[str, str], NativeAsset] = {}


@pytest.fixture(autouse=True)
def shipped_catalog(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stand-in for the shipped catalog (runtime trust root) and an AVX2 host."""
    _SHIPPED.clear()
    monkeypatch.setattr(native_catalog, "NATIVE_ASSETS", types.MappingProxyType(_SHIPPED))
    monkeypatch.setattr(native_dist, "_detect_avx2", lambda: True)


def _asset(archive: Path, *, pin: bool = True, **override: Any) -> NativeAsset:
    data = archive.read_bytes()
    fields = {
        "platform": NativeBuilder(archive.parent).platform,
        "variant": "cpu",
        "url": "https://example.com/native.zip",
        "sha256": hashlib.sha256(data).hexdigest(),
        "size": len(data),
        "manifest_sha256": hashlib.sha256(
            zipfile.ZipFile(archive).read("manifest.json")
        ).hexdigest(),
    }
    fields.update(override)
    asset = NativeAsset(**fields)
    if pin:
        _SHIPPED[(asset.platform, asset.variant)] = asset
    return asset


class Server:
    """Serves the archive bytes; ``failures`` network errors come first."""

    def __init__(self, data: bytes, failures: int = 0) -> None:
        self.data, self.failures, self.calls = data, failures, 0

    def __call__(self, url: str, timeout: float) -> io.BytesIO:
        self.calls += 1
        if self.calls <= self.failures:
            raise urllib.error.URLError("synthetic network failure")
        return io.BytesIO(self.data)


def _install(builder: NativeBuilder, asset: NativeAsset, server: Server, **kw: Any) -> str:
    kw.setdefault("cpu_avx2", lambda: True)
    return install_prebuilt(builder, "cpu", asset, opener=server, sleep=lambda _s: None, **kw)


def test_install_places_asset_in_the_builder_layout_for_existing_consumers(
    archive: Path, tmp_path: Path
) -> None:
    builder = NativeBuilder(tmp_path / "native")
    asset = _asset(archive)
    assert _install(builder, asset, Server(archive.read_bytes())) == "installed"
    manifest = builder.load_manifest()
    executable = builder.worker_executable(manifest, "cpu")
    assert executable is not None and executable.read_bytes() == b"synthetic whisper-cli"
    entry = manifest["backends"]["cpu"]
    assert entry["patch_level"] == WHISPER_CPP_PATCH_LEVEL
    assert entry["distribution"]["sha256"] == asset.sha256
    assert "-DGGML_NATIVE=OFF" in entry["cmake_flags"]
    assert sorted(p.name for p in builder.platform_dir.iterdir()) == [
        "cpu",
        "dist",
        "install.lock",
        "manifest.json",
    ]


def test_verified_assets_are_reused_and_a_damaged_one_is_replaced(
    archive: Path, tmp_path: Path
) -> None:
    builder = NativeBuilder(tmp_path / "native")
    asset = _asset(archive)
    server = Server(archive.read_bytes())
    _install(builder, asset, server)
    assert _install(builder, asset, server) == "reused"
    assert server.calls == 1
    (builder.build_dir("cpu") / "ggml.dll").write_bytes(b"damaged")
    assert _install(builder, asset, server) == "installed"
    assert (builder.build_dir("cpu") / "ggml.dll").read_bytes() == b"synthetic ggml"


def test_an_explicit_local_build_is_kept_not_replaced(archive: Path, tmp_path: Path) -> None:
    _fake_build(tmp_path / "native")
    builder = NativeBuilder(tmp_path / "native")
    before = builder.manifest_path.read_text()
    server = Server(archive.read_bytes())
    assert _install(builder, _asset(archive), server) == "reused"
    assert server.calls == 0 and builder.manifest_path.read_text() == before


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (lambda b: b[:-1] + bytes([b[-1] ^ 1]), "pinned digest"),
        (lambda b: b + b"x", "larger than the catalog"),
    ],
)
def test_corrupt_downloads_are_refused_and_the_previous_tree_is_kept(
    archive: Path, tmp_path: Path, data: Any, message: str
) -> None:
    builder = NativeBuilder(tmp_path / "native")
    asset = _asset(archive)
    _install(builder, asset, Server(archive.read_bytes()))
    (builder.build_dir("cpu") / "ggml.dll").write_bytes(b"damaged")  # forces a re-fetch
    shutil.rmtree(builder.platform_dir / "dist")  # and no kept copy to reinstall from
    before = builder.manifest_path.read_text()
    with pytest.raises(DistError, match=message):
        _install(builder, asset, Server(data(archive.read_bytes())))
    assert builder.manifest_path.read_text() == before
    assert (builder.build_dir("cpu") / "ggml.dll").read_bytes() == b"damaged"
    assert not (builder.platform_dir / "dl-cpu").exists()


def test_network_failures_are_retried_then_reported(archive: Path, tmp_path: Path) -> None:
    builder = NativeBuilder(tmp_path / "native")
    asset = _asset(archive)
    messages: list[str] = []
    assert _install(builder, asset, Server(archive.read_bytes(), 2), report=messages.append)
    assert sum("取得に失敗" in m for m in messages) == 2
    other = NativeBuilder(tmp_path / "other")
    with pytest.raises(DistError, match="取得できませんでした"):
        _install(other, asset, Server(archive.read_bytes(), 3))
    assert other.load_manifest() == {}


def test_incompatible_hosts_and_entries_are_refused(archive: Path, tmp_path: Path) -> None:
    builder = NativeBuilder(tmp_path / "native")
    data = archive.read_bytes()
    for avx2 in (False, None):
        with pytest.raises(DistError, match="AVX2"):
            _install(builder, _asset(archive), Server(data), cpu_avx2=lambda v=avx2: v)
    with pytest.raises(DistError, match="platform"):
        _install(builder, _asset(archive, platform="win-arm64"), Server(data))
    with pytest.raises(DistError, match="does not match"):
        _install(builder, _asset(archive, variant="vulkan"), Server(data))
    assert builder.load_manifest() == {}
    assert not builder.build_dir("cpu").exists()


def test_openvino_variants_need_the_runtime_version_they_were_built_against() -> None:
    manifest = {
        "distribution": {"cpu_baseline": "x86-64-avx2"},
        "provenance": {"dependencies": {"openvino": "2026.2.1"}},
    }
    check = native_dist._check_compatibility
    check(manifest, "openvino", cpu_avx2=lambda: True, openvino_version=lambda: "2026.2.1")
    with pytest.raises(DistError, match="OpenVINO"):
        check(manifest, "openvino", cpu_avx2=lambda: True, openvino_version=lambda: "2026.1.0")
    with pytest.raises(DistError, match="OpenVINO"):
        check(manifest, "openvino_vulkan", cpu_avx2=lambda: True, openvino_version=lambda: None)


def test_leftovers_of_an_interrupted_install_are_discarded(archive: Path, tmp_path: Path) -> None:
    builder = NativeBuilder(tmp_path / "native")
    stale = builder.platform_dir / "dl-cpu" / "x"
    stale.mkdir(parents=True)
    (stale / "whisper-cli").write_bytes(b"half written")
    assert _install(builder, _asset(archive), Server(archive.read_bytes())) == "installed"
    assert not (builder.platform_dir / "dl-cpu").exists()


def test_a_failed_manifest_write_restores_the_previous_tree(
    archive: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    builder = NativeBuilder(tmp_path / "native")
    asset = _asset(archive)
    _install(builder, asset, Server(archive.read_bytes()))
    (builder.build_dir("cpu") / "ggml.dll").write_bytes(b"previous")
    before = builder.manifest_path.read_text()

    def fail(_manifest: Any) -> None:
        raise OSError("synthetic disk full")

    monkeypatch.setattr(builder, "_write_manifest", fail)
    with pytest.raises(OSError, match="disk full"):
        _install(builder, asset, Server(archive.read_bytes()))
    assert (builder.build_dir("cpu") / "ggml.dll").read_bytes() == b"previous"
    assert builder.manifest_path.read_text() == before


def test_default_opener_refuses_plain_http() -> None:
    with pytest.raises(DistError, match="https"):
        native_dist._default_opener("http://example.com/native.zip", 1.0)


def test_cli_install_refuses_without_a_pinned_asset_and_uses_a_fixture_catalog(
    archive: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from utteran.cli import app

    monkeypatch.setenv("UTTERAN_NATIVE_DIR", str(tmp_path / "native"))
    monkeypatch.setattr(native_dist, "_detect_avx2", lambda: True)
    runner = CliRunner()
    result = runner.invoke(app, ["native", "install", "--variant", "cpu", "--managed-root"])
    assert result.exit_code != 0 and "未登録" in result.output
    asset = _asset(archive, pin=False, url=archive.resolve().as_uri())
    catalog = tmp_path / "catalog.json"
    catalog.write_text(json.dumps([asset.__dict__]), encoding="utf-8")
    result = runner.invoke(
        app,
        ["native", "install", "--variant", "cpu", "--managed-root", "--catalog-file", str(catalog)],
    )
    assert result.exit_code == 0, result.output
    builder = NativeBuilder(tmp_path / "native")
    # A developer catalog can stage files but is never a runtime trust root.
    assert builder.local_executable(builder.load_manifest(), "cpu") is not None
    assert builder.worker_executable(builder.load_manifest(), "cpu") is None
    _SHIPPED[(asset.platform, "cpu")] = asset
    assert builder.worker_executable(builder.load_manifest(), "cpu") is not None


# --------------------------------------------------------------------------- owner review (b800c40)


def test_an_extra_dll_beside_the_exe_is_never_used_and_the_tree_is_restored(
    archive: Path, tmp_path: Path
) -> None:
    builder = NativeBuilder(tmp_path / "native")
    server = Server(archive.read_bytes())
    _install(builder, _asset(archive), server)
    extra = builder.build_dir("cpu") / "openvino.dll"
    extra.write_bytes(b"unverified")
    assert builder.worker_executable(builder.load_manifest(), "cpu") is None
    assert _install(builder, _asset(archive), server) == "installed"
    assert server.calls == 1  # reinstalled from the kept, digest-checked archive
    assert not extra.exists()
    assert builder.worker_executable(builder.load_manifest(), "cpu") is not None


def test_a_local_record_that_disagrees_with_the_pinned_archive_is_not_reused(
    archive: Path, tmp_path: Path
) -> None:
    builder = NativeBuilder(tmp_path / "native")
    server = Server(archive.read_bytes())
    _install(builder, _asset(archive), server)
    data = json.loads(builder.manifest_path.read_text())
    data["backends"]["cpu"]["distribution"]["files"].pop()  # self-declared, not the archive's
    builder.manifest_path.write_text(json.dumps(data))
    assert _install(builder, _asset(archive), server) == "installed"
    assert len(builder.load_manifest()["backends"]["cpu"]["distribution"]["files"]) == len(
        json.loads(zipfile.ZipFile(archive).read("manifest.json"))["files"]
    )
    shutil.rmtree(builder.platform_dir / "dist")  # no pinned copy left to compare with
    assert _install(builder, _asset(archive), server) == "installed"
    assert server.calls == 2


def test_an_openvino_change_after_install_blocks_runs_and_reuse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_build(tmp_path / "builder", "openvino", requires=["openvino"])
    monkeypatch.setattr(dist_tool, "_dependency_versions", lambda _r: {"openvino": "2026.2.1"})
    packed = dist_tool.pack(tmp_path / "builder", "openvino", tmp_path / "out")
    builder = NativeBuilder(tmp_path / "native")
    asset = _asset(packed, variant="openvino")
    server = Server(packed.read_bytes())
    runtime = {"openvino": "2026.2.1"}
    monkeypatch.setattr(native_module.importlib.metadata, "version", lambda _n: runtime["openvino"])

    def install() -> str:
        return install_prebuilt(
            builder,
            "openvino",
            asset,
            opener=server,
            sleep=lambda _s: None,
            cpu_avx2=lambda: True,
            openvino_version=lambda: runtime["openvino"],
        )

    assert install() == "installed"
    assert builder.worker_executable(builder.load_manifest(), "openvino") is not None
    runtime["openvino"] = "2026.3.0"  # the profile was rebuilt with another OpenVINO
    assert builder.worker_executable(builder.load_manifest(), "openvino") is None
    with pytest.raises(DistError, match="OpenVINO"):
        install()


def test_an_install_interrupted_after_moving_the_old_tree_is_recovered(
    archive: Path, tmp_path: Path
) -> None:
    builder = NativeBuilder(tmp_path / "native")
    server = Server(archive.read_bytes())
    _install(builder, _asset(archive), server)
    backup = builder.build_dir("cpu").with_name("cpu.previous")
    builder.build_dir("cpu").replace(backup)  # killed right after moving the old tree away
    (builder.platform_dir / "dl-cpu").mkdir()
    shutil.rmtree(builder.platform_dir / "dist")
    with pytest.raises(DistError, match="取得できませんでした"):
        _install(builder, _asset(archive), Server(b"", failures=3))
    assert not backup.exists()  # restored before the failed fetch, not thrown away
    assert builder.worker_executable(builder.load_manifest(), "cpu") is not None
    # Killed after placing an unrecorded new tree: the old one comes back.
    builder.build_dir("cpu").replace(backup)
    builder.build_dir("cpu").mkdir()
    (builder.build_dir("cpu") / "whisper-cli").write_bytes(b"unrecorded")
    assert _install(builder, _asset(archive), Server(archive.read_bytes())) == "installed"
    assert not backup.exists()


def test_a_failed_rollback_keeps_the_old_tree_for_the_next_run(
    archive: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    builder = NativeBuilder(tmp_path / "native")
    _install(builder, _asset(archive), Server(archive.read_bytes()))
    (builder.build_dir("cpu") / "ggml.dll").write_bytes(b"damaged")
    backup = builder.build_dir("cpu").with_name("cpu.previous")
    real_replace = Path.replace

    def fail_restore(self: Path, target: Any) -> Any:
        if self == backup:
            raise OSError("synthetic rename failure")
        return real_replace(self, target)

    def fail_record(*_a: Any) -> None:
        raise OSError("synthetic disk full")

    monkeypatch.setattr(Path, "replace", fail_restore)
    monkeypatch.setattr(native_dist, "_record", fail_record)
    with pytest.raises(DistError, match="残しています"):
        _install(builder, _asset(archive), Server(archive.read_bytes()))
    assert (backup / "ggml.dll").read_bytes() == b"damaged"  # kept, not deleted with dl-cpu
    monkeypatch.undo()
    assert _install(builder, _asset(archive), Server(archive.read_bytes())) == "installed"
    assert not backup.exists()


def test_one_install_at_a_time(archive: Path, tmp_path: Path) -> None:
    builder = NativeBuilder(tmp_path / "native")
    with (
        native_dist._install_lock(builder.platform_dir),
        pytest.raises(DistError, match="実行中"),
    ):
        _install(builder, _asset(archive), Server(archive.read_bytes()))
    assert _install(builder, _asset(archive), Server(archive.read_bytes())) == "installed"


# --------------------------------------------------------------------------- Setup plan/run


def _intel_plan(tmp_path: Path, variant: str = "vulkan") -> Any:
    from test_b8_setup import World
    from test_f_setup import asr_settings
    from utteran_contracts import ProcessingSettings
    from utteran_contracts.setup import SetupPlanRequest
    from utteran_gui.setup_planner import build_plan

    tmp_path.mkdir(parents=True, exist_ok=True)
    world = World(tmp_path)
    world.install("intel")
    data = asr_settings().to_wire()
    data["asr"].update(backend="whisper-cpp", model="base", whisper_cpp={"variant": variant})
    data["asr"].pop("faster_whisper", None)
    request = SetupPlanRequest(
        schema_version=1,
        profile_kind="intel",
        diarization_enabled=False,
        model_refs=("whisper-cpp:base", "whisper-cpp-vad:silero-v6.2.0"),
        verification_settings=ProcessingSettings.model_validate(data),
    )
    return build_plan(request, world.observer.observe())


def _pin(monkeypatch: pytest.MonkeyPatch, variant: str, size: int = 12_345_678) -> None:
    asset = NativeAsset(
        native_catalog.current_platform_key(),
        variant,
        "https://example.com/a.zip",
        "a" * 64,
        size,
        "b" * 64,
    )
    monkeypatch.setattr(
        native_catalog, "NATIVE_ASSETS", types.MappingProxyType({(asset.platform, variant): asset})
    )


def test_plan_shows_a_pinned_asset_as_a_sized_prebuilt_fetch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    without = _intel_plan(tmp_path / "a")
    native = next(c for c in without.changes if c.resource_kind == "native")
    assert native.reason_code == "model_present_unverified"
    assert without.estimate.download_bytes is None  # local build: size unknown
    _pin(monkeypatch, "vulkan")
    pinned = _intel_plan(tmp_path / "b")
    native = next(c for c in pinned.changes if c.resource_kind == "native")
    assert native.reason_code == "native_prebuilt"
    assert pinned.estimate.download_bytes is not None
    assert pinned.estimate.download_bytes >= 12_345_678


@pytest.mark.parametrize(("pinned", "command"), [(False, "build"), (True, "install")])
def test_setup_runs_what_the_approved_plan_showed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pinned: bool, command: str
) -> None:
    from utteran_gui.setup_executor import SetupExecutor

    if pinned:
        _pin(monkeypatch, "vulkan")
    content = _intel_plan(tmp_path)
    monkeypatch.setattr(native_catalog, "NATIVE_ASSETS", types.MappingProxyType({}))
    step = next(s for s in content.steps if s.kind == "native_build")
    seen: list[list[str]] = []
    executor = object.__new__(SetupExecutor)
    executor.adapter = types.SimpleNamespace(profile_command=lambda _p, args: args)  # type: ignore[assignment]
    executor._child = lambda _run, _step, args, **_kw: (  # type: ignore[method-assign]
        seen.append(args) or types.SimpleNamespace(exit_code=0)
    )
    finished: list[str] = []
    executor._finish = lambda _r, _s, status, *_a: finished.append(status)  # type: ignore[method-assign]
    executor._fail = lambda *_a: finished.append("failed")  # type: ignore[method-assign]
    executor._native_asset(object(), step, content)  # type: ignore[arg-type]
    assert seen == [["native", command, "--variant", "vulkan", "--managed-root"]]
    assert finished == ["succeeded"]


# --- owner re-review (5b18659)


def test_runs_check_the_pinned_manifest_not_the_local_record(archive: Path, tmp_path: Path) -> None:
    from utteran.asr.whisper_cpp import _runnable_executable

    builder = NativeBuilder(tmp_path / "native")
    _install(builder, _asset(archive), Server(archive.read_bytes()))
    manifest = builder.load_manifest()
    entry = manifest["backends"]["cpu"]
    assert _runnable_executable(builder, manifest, "cpu", entry) is not None
    assert builder.status()["runnable"]["cpu"] is True
    # Swap the exe and make the local record agree with it; the installed
    # manifest.json is left alone, so only the pinned digests can catch it.
    exe = Path(entry["executable"])
    exe.write_bytes(b"swapped binary")
    for item in entry["distribution"]["files"]:
        if item["path"] == exe.name:
            item.update(
                size=exe.stat().st_size, sha256=hashlib.sha256(exe.read_bytes()).hexdigest()
            )
    builder.manifest_path.write_text(json.dumps(manifest))
    manifest = builder.load_manifest()
    assert builder.local_executable(manifest, "cpu") is not None
    assert builder.worker_executable(manifest, "cpu") is None
    assert _runnable_executable(builder, manifest, "cpu", manifest["backends"]["cpu"]) is None
    assert builder.status()["runnable"]["cpu"] is False


def test_a_rewritten_installed_manifest_does_not_match_the_pin(
    archive: Path, tmp_path: Path
) -> None:
    builder = NativeBuilder(tmp_path / "native")
    _install(builder, _asset(archive), Server(archive.read_bytes()))
    tree_manifest = builder.build_dir("cpu") / "manifest.json"
    data = json.loads(tree_manifest.read_text())
    exe = builder.build_dir("cpu") / data["backends"]["cpu"]["executable"]
    exe.write_bytes(b"swapped binary")
    for item in data["files"]:
        if item["path"] == exe.name:
            item.update(
                size=exe.stat().st_size, sha256=hashlib.sha256(exe.read_bytes()).hexdigest()
            )
    tree_manifest.write_text(json.dumps(data))
    manifest = builder.load_manifest()
    record = manifest["backends"]["cpu"]["distribution"]
    record.update(
        files=data["files"], manifest_sha256=hashlib.sha256(tree_manifest.read_bytes()).hexdigest()
    )
    builder.manifest_path.write_text(json.dumps(manifest))
    assert builder.worker_executable(builder.load_manifest(), "cpu") is None


def test_a_missing_or_different_pin_and_a_non_avx2_host_block_runs(
    archive: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    builder = NativeBuilder(tmp_path / "native")
    asset = _asset(archive)
    _install(builder, asset, Server(archive.read_bytes()))
    assert builder.worker_executable(builder.load_manifest(), "cpu") is not None
    key = (asset.platform, "cpu")
    _SHIPPED.pop(key)
    assert builder.worker_executable(builder.load_manifest(), "cpu") is None
    _SHIPPED[key] = _asset(archive, pin=False, manifest_sha256="c" * 64)
    assert builder.worker_executable(builder.load_manifest(), "cpu") is None
    _SHIPPED[key] = _asset(archive, pin=False, sha256="d" * 64)
    assert builder.worker_executable(builder.load_manifest(), "cpu") is None
    _SHIPPED[key] = asset
    monkeypatch.setattr(native_dist, "_detect_avx2", lambda: False)
    assert builder.worker_executable(builder.load_manifest(), "cpu") is None


def test_an_archive_whose_manifest_differs_from_the_pin_is_not_installed(
    archive: Path, tmp_path: Path
) -> None:
    builder = NativeBuilder(tmp_path / "native")
    with pytest.raises(DistError, match="manifest"):
        _install(builder, _asset(archive, manifest_sha256="e" * 64), Server(archive.read_bytes()))
    assert not builder.build_dir("cpu").exists()


def test_a_local_build_entry_keeps_the_existing_file_check(tmp_path: Path) -> None:
    from utteran.asr.whisper_cpp import _runnable_executable

    exe = tmp_path / "whisper-cli"
    exe.write_bytes(b"local")
    entry = {"executable": str(exe)}
    assert _runnable_executable(None, {}, "cpu", entry) == exe
    assert _runnable_executable(None, {}, "cpu", {**entry, "distribution": {}}) is None


# --- pinned release native-whisper-cpp-v1.9.2-r1


def test_the_shipped_catalog_pins_the_published_windows_release() -> None:
    release = "https://github.com/zawa356/Utteran/releases/download/native-whisper-cpp-v1.9.2-r1/"
    variants = ("cpu", "vulkan", "openvino", "openvino_vulkan")
    assert set(_REAL_CATALOG) == {("win-amd64", v) for v in variants}
    for (platform, variant), asset in _REAL_CATALOG.items():
        assert (asset.platform, asset.variant) == (platform, variant)
        assert asset.url == release + native_dist.archive_name(platform, variant)
        for digest in (asset.sha256, asset.manifest_sha256):
            assert len(digest) == 64 and int(digest, 16) >= 0 and digest == digest.lower()
        assert 0 < asset.size < 64 * 1024 * 1024
