"""#8 H7 (0.1.81): Setup installs a pinned prebuilt whisper.cpp asset (synthetic fixtures)."""

from __future__ import annotations

import hashlib
import io
import json
import sys
import types
import urllib.error
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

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


def _asset(archive: Path, **override: Any) -> NativeAsset:
    data = archive.read_bytes()
    fields = {
        "platform": NativeBuilder(archive.parent).platform,
        "variant": "cpu",
        "url": "https://example.com/native.zip",
        "sha256": hashlib.sha256(data).hexdigest(),
        "size": len(data),
    }
    fields.update(override)
    return NativeAsset(**fields)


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
    assert sorted(p.name for p in builder.platform_dir.iterdir()) == ["cpu", "manifest.json"]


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
    before = builder.manifest_path.read_text()
    with pytest.raises(DistError, match=message):
        _install(builder, asset, Server(data(archive.read_bytes())))
    assert builder.manifest_path.read_text() == before
    assert (builder.build_dir("cpu") / "ggml.dll").read_bytes() == b"damaged"
    assert not (builder.platform_dir / "dl").exists()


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
    stale = builder.platform_dir / "dl" / "x"
    stale.mkdir(parents=True)
    (stale / "whisper-cli").write_bytes(b"half written")
    assert _install(builder, _asset(archive), Server(archive.read_bytes())) == "installed"
    assert not (builder.platform_dir / "dl").exists()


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
    asset = _asset(archive, url=archive.resolve().as_uri())
    catalog = tmp_path / "catalog.json"
    catalog.write_text(json.dumps([asset.__dict__]), encoding="utf-8")
    result = runner.invoke(
        app,
        ["native", "install", "--variant", "cpu", "--managed-root", "--catalog-file", str(catalog)],
    )
    assert result.exit_code == 0, result.output
    builder = NativeBuilder(tmp_path / "native")
    assert builder.worker_executable(builder.load_manifest(), "cpu") is not None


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
        native_catalog.current_platform_key(), variant, "https://example.com/a.zip", "a" * 64, size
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
