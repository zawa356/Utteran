"""H7 (#125): third-party license originals bundled into the GUI shell.

Synthetic fixtures only: fake ``*.dist-info`` directories in a temporary root and a
synthetic notice root. The real ``packaging/third_party`` originals are checked against
their recorded digests and the versions pinned in the lock files.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sys
import tomllib
from importlib import metadata
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "tools"))
import third_party_licenses as tpl

ROOT = Path(__file__).parents[1]


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _make_dist(
    site: Path,
    name: str,
    version: str,
    files: dict[str, bytes],
) -> tuple[metadata.Distribution, dict[str, Path]]:
    """A wheel-like install: ``files`` are RECORD-relative paths below ``site``."""
    info = f"{name.replace('-', '_')}-{version}.dist-info"
    files = {
        f"{info}/METADATA": f"Metadata-Version: 2.4\nName: {name}\nVersion: {version}\n".encode(),
        **files,
    }
    for relpath, data in files.items():
        path = site / relpath
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    record = "".join(f"{relpath},,\n" for relpath in files) + f"{info}/RECORD,,\n"
    (site / info / "RECORD").write_text(record, encoding="utf-8")
    return metadata.PathDistribution(site / info), {r: site / r for r in files}


def _notice_root(
    tmp_path: Path,
    components: list[dict[str, Any]],
    webview2: dict[str, list[str]],
    pywebview_own: dict[str, list[str]],
) -> Path:
    root = tmp_path / "notices"
    for component in components:
        for relpath, content in list(component["files"].items()):
            path = root / relpath
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
            component["files"][relpath] = _sha(content)
    manifest = {
        "schema": 1,
        "webview2_binaries_sha256": webview2,
        "pywebview_own_binaries_sha256": pywebview_own,
        "components": components,
    }
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return root


def _component(group: str, name: str, version: str, relpath: str) -> dict[str, Any]:
    return {
        "id": f"x:{name}",
        "group": group,
        "name": name,
        "version": version,
        "license": "MIT",
        "files": {relpath: f"license of {name}\n".encode()},
    }


@pytest.fixture
def fixture_env(tmp_path: Path) -> dict[str, Any]:
    site = tmp_path / "site"
    lib, lib_paths = _make_dist(
        site,
        "synthlib",
        "1.0",
        {
            "synthlib/__init__.py": b"",
            "synthlib-1.0.dist-info/licenses/LICENSE": b"synthlib MIT\n",
            "synthlib/_vendor/inner-2.0.dist-info/LICENSE": b"vendored inner MIT\n",
            "synthlib/_vendor/other-3.0.dist-info/LICENSE": b"vendored other BSD\n",
        },
    )
    bare, bare_paths = _make_dist(site, "bare-tools", "0.1", {"bare_tools/__init__.py": b""})
    own, own_paths = _make_dist(site, "utteran", "0.1.81", {"utteran/__init__.py": b""})
    boot, _ = _make_dist(
        site, "pyinstaller", "6.0", {"pyinstaller-6.0.dist-info/COPYING.txt": b"GPL+exception\n"}
    )
    webview_dll = b"synthetic webview2 loader"
    interop_dll = b"synthetic pywebview interop"
    view, view_paths = _make_dist(
        site,
        "pywebview",
        "6.2.1",
        {
            "webview/__init__.py": b"",
            "webview/lib/runtimes/win-x64/native/WebView2Loader.dll": webview_dll,
            "webview/lib/WebBrowserInterop.x64.dll": interop_dll,
            "pywebview-6.2.1.dist-info/LICENSE": b"pywebview BSD\n",
        },
    )
    components = [
        _component("python_fallback", "bare-tools", "0.1", "python-fallback/bare-tools.txt"),
        _component("webview2", "WebView2 SDK", "1.0", "microsoft-webview2/LICENSE.txt"),
        _component("native_fs", "pyo3", "0.30.1", "rust/pyo3-LICENSE-MIT"),
        _component("web_next", "vue", "3.5.44", "web-next/vue-LICENSE"),
    ]
    notices = _notice_root(
        tmp_path,
        components,
        {"WebView2Loader.dll": [_sha(webview_dll)]},
        {"WebBrowserInterop.x64.dll": [_sha(interop_dll)]},
    )
    python_license = tmp_path / "cpython" / "LICENSE.txt"
    python_license.parent.mkdir()
    python_license.write_text("PSF LICENSE AGREEMENT\n", encoding="utf-8")
    return {
        "tmp": tmp_path,
        "dists": [lib, bare, own, boot, view],
        "collected": [
            lib_paths["synthlib/__init__.py"],
            bare_paths["bare_tools/__init__.py"],
            own_paths["utteran/__init__.py"],
        ],
        "webview_dll": view_paths["webview/lib/runtimes/win-x64/native/WebView2Loader.dll"],
        "interop_dll": view_paths["webview/lib/WebBrowserInterop.x64.dll"],
        "site": site,
        "notices": notices,
        "python_license": python_license,
    }


def _write(
    env: dict[str, Any],
    collected: list[Path],
    *,
    web_next: bool = False,
    rust_sysroot: Path | None = None,
) -> Path:
    out = env["tmp"] / "dist" / "installer-gui"
    out.mkdir(parents=True, exist_ok=True)
    return tpl.write_bundle(
        out,
        collected,
        python_license=env["python_license"],
        include_web_next=web_next,
        rust_sysroot=rust_sysroot,
        distributions=env["dists"],
        notice_root=env["notices"],
    )


def test_bundle_copies_wheel_licenses_runtime_and_bootloader(fixture_env: dict[str, Any]) -> None:
    bundle = _write(fixture_env, fixture_env["collected"])

    lib = bundle / "python" / "synthlib-1.0"
    assert (
        lib / "synthlib-1.0.dist-info" / "licenses" / "LICENSE"
    ).read_bytes() == b"synthlib MIT\n"
    # Vendored dist-info licenses keep their own path instead of overwriting each other.
    assert (
        lib / "synthlib" / "_vendor" / "inner-2.0.dist-info" / "LICENSE"
    ).read_bytes() == b"vendored inner MIT\n"
    assert (
        lib / "synthlib" / "_vendor" / "other-3.0.dist-info" / "LICENSE"
    ).read_bytes() == b"vendored other BSD\n"
    assert (
        bundle / "python" / "pyinstaller-6.0" / "pyinstaller-6.0.dist-info" / "COPYING.txt"
    ).is_file()
    assert (bundle / "python-runtime" / "LICENSE.txt").read_text(
        encoding="utf-8"
    ) == "PSF LICENSE AGREEMENT\n"
    assert (bundle / "python" / "bare-tools-0.1" / "bare-tools.txt").is_file()
    assert not (bundle / "python" / "utteran-0.1.81").exists()
    assert not (bundle / "microsoft-webview2").exists()
    assert not (bundle / "native-fs-rust").exists()
    assert not (bundle / "web-next").exists()
    index = (bundle / "INDEX.txt").read_text(encoding="utf-8")
    assert "synthlib 1.0" in index
    assert (
        "  bare-tools 0.1: python/bare-tools-0.1/bare-tools.txt (not in the distribution; see note)"
        in index
    )
    own, python = index.split("[python]")
    assert "  utteran: LICENSE (top level, next to the exe)" in own
    assert "utteran" not in python


def test_optional_groups_follow_what_was_collected(fixture_env: dict[str, Any]) -> None:
    native = fixture_env["tmp"] / "build" / "utteran_native_fs.cp312-win_amd64.pyd"
    native.parent.mkdir()
    native.write_bytes(b"synthetic pyd")
    collected = [*fixture_env["collected"], fixture_env["webview_dll"], native]

    bundle = _write(fixture_env, collected, web_next=True)

    assert (
        bundle / "microsoft-webview2" / "LICENSE.txt"
    ).read_text() == "license of WebView2 SDK\n"
    assert (bundle / "native-fs-rust" / "pyo3-LICENSE-MIT").read_text() == "license of pyo3\n"
    assert (bundle / "web-next" / "vue-LICENSE").read_text() == "license of vue\n"
    assert (
        bundle / "python" / "pywebview-6.2.1" / "pywebview-6.2.1.dist-info" / "LICENSE"
    ).is_file()


def test_unreviewed_webview2_binary_fails_closed(fixture_env: dict[str, Any]) -> None:
    fixture_env["webview_dll"].write_bytes(b"a newer loader nobody reviewed")
    with pytest.raises(
        tpl.LicenseBundleError, match=r"WebView2 SDK scope file WebView2Loader\.dll"
    ):
        _write(fixture_env, [*fixture_env["collected"], fixture_env["webview_dll"]])


@pytest.mark.parametrize(
    "name",
    ["VCRUNTIME140.dll", "vcruntime140_1.dll", "MSVCP140.dll", "msvcp140_atomic_wait.dll"],
)
def test_visual_cpp_runtime_is_dropped_and_refused(fixture_env: dict[str, Any], name: str) -> None:
    """#125 sprint 1: the VC++ runtime is not redistributed in the GUI shell."""
    binaries = [
        (name, f"C:/Python312/{name}", "BINARY"),
        ("python312.dll", "C:/Python312/python312.dll", "BINARY"),
        ("ucrtbase.dll", "C:/Windows/System32/ucrtbase.dll", "BINARY"),
    ]
    assert tpl.without_vc_runtime(binaries) == binaries[1:]
    assert tpl.without_vc_runtime([("renamed.dll", f"C:\\Python312\\{name}", "BINARY")]) == []
    assert not tpl.is_vc_runtime("vcruntime140.dll.manifest")

    extra = _extra_file(fixture_env, f"python/{name}")
    with pytest.raises(tpl.LicenseBundleError, match="must not ship the Visual C"):
        _write(fixture_env, [*fixture_env["collected"], extra])


def _extra_file(env: dict[str, Any], relpath: str, data: bytes = b"synthetic binary") -> Path:
    path = env["tmp"] / "extra" / relpath
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


@pytest.mark.parametrize(
    "relpath",
    [
        # A new SDK file name that the review never saw (inside or outside pywebview).
        "site-packages/webview/lib/Microsoft.Web.WebView2.Wpf.dll",
        "elsewhere/Microsoft.Web.WebView2.Core.Extra.dll",
        # A case variant of a reviewed name.
        "site-packages/webview/lib/runtimes/win-x64/native/webview2loader.dll",
        "site-packages/webview/lib/microsoft.web.webview2.core.dll",
        # Any other DLL that pywebview starts shipping next to the SDK.
        "site-packages/webview/lib/SomethingNew.dll",
        "site-packages/WebView/Lib/SomethingNew.DLL",
    ],
)
def test_unreviewed_name_in_webview2_scope_fails_closed(
    fixture_env: dict[str, Any], relpath: str
) -> None:
    extra = _extra_file(fixture_env, relpath)
    with pytest.raises(tpl.LicenseBundleError, match="unreviewed binary"):
        _write(fixture_env, [*fixture_env["collected"], extra])


def test_pywebview_interop_is_pinned_and_unrelated_dlls_are_out_of_scope(
    fixture_env: dict[str, Any],
) -> None:
    unrelated = [
        _extra_file(fixture_env, "python/python312.dll"),
        _extra_file(fixture_env, "site-packages/pythonnet/runtime/Python.Runtime.dll"),
        _extra_file(fixture_env, "site-packages/webview/js/api.js"),
    ]
    bundle = _write(
        fixture_env, [*fixture_env["collected"], fixture_env["interop_dll"], *unrelated]
    )
    # pywebview's own interop DLL is covered by pywebview's license, not the NuGet notice.
    assert not (bundle / "microsoft-webview2").exists()

    fixture_env["interop_dll"].write_bytes(b"changed interop")
    shutil.rmtree(bundle)
    with pytest.raises(tpl.LicenseBundleError, match=r"scope file WebBrowserInterop\.x64\.dll"):
        _write(fixture_env, [*fixture_env["collected"], fixture_env["interop_dll"]])


def test_internal_native_wheel_uses_top_level_license_and_still_bundles_rust(
    fixture_env: dict[str, Any],
) -> None:
    # Same shape as `maturin build` (1.16.0) of native/safe-fs-py: no license file in the
    # dist-info, only METADATA (License: MIT), WHEEL, a CycloneDX SBOM and RECORD.
    # Checked on Linux (.abi3.so); the Windows build ships the same layout with a .pyd.
    native, paths = _make_dist(
        fixture_env["site"],
        "utteran-native-fs",
        "0.1.70",
        {
            "utteran_native_fs/__init__.py": b"from .utteran_native_fs import *\n",
            "utteran_native_fs/utteran_native_fs.pyd": b"synthetic pyd",
            "utteran_native_fs-0.1.70.dist-info/WHEEL": b"Generator: maturin (1.16.0)\n",
            "utteran_native_fs-0.1.70.dist-info/sboms/utteran-safe-fs-py.cyclonedx.json": b"{}",
        },
    )
    fixture_env["dists"].append(native)
    assert tpl.license_files(native) == []
    collected = [
        *fixture_env["collected"],
        paths["utteran_native_fs/__init__.py"],
        paths["utteran_native_fs/utteran_native_fs.pyd"],
    ]

    bundle = _write(fixture_env, collected)

    assert not (bundle / "python" / "utteran-native-fs-0.1.70").exists()
    assert (bundle / "native-fs-rust" / "pyo3-LICENSE-MIT").read_text() == "license of pyo3\n"
    index = (bundle / "INDEX.txt").read_text(encoding="utf-8")
    assert "  utteran-native-fs: LICENSE (top level, next to the exe)" in index
    assert "[native-fs-rust]" in index and "pyo3 0.30.1" in index


def test_internal_native_wheel_alone_triggers_the_rust_notices(fixture_env: dict[str, Any]) -> None:
    native, paths = _make_dist(
        fixture_env["site"], "utteran-native-fs", "0.1.70", {"native_pkg/__init__.py": b""}
    )
    fixture_env["dists"].append(native)
    bundle = _write(fixture_env, [*fixture_env["collected"], paths["native_pkg/__init__.py"]])
    assert (bundle / "native-fs-rust" / "pyo3-LICENSE-MIT").is_file()


def test_rust_std_copyright_library_comes_from_the_pinned_sysroot(
    fixture_env: dict[str, Any],
) -> None:
    """The HTML is digest-pinned and copied from the build toolchain, never from git."""
    html = b"<h1>Copyright notices for The Rust Standard Library</h1>\n"
    manifest_path = fixture_env["notices"] / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["components"].append(
        {
            "id": "rust:std",
            "group": "native_fs",
            "name": "Rust standard library",
            "version": "1.97.0",
            "license": "MIT",
            "files": {},
            "sysroot_files": {"share/doc/rust/COPYRIGHT-library.html": _sha(html)},
        }
    )
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    native, paths = _make_dist(
        fixture_env["site"], "utteran-native-fs", "0.1.70", {"native_pkg/__init__.py": b""}
    )
    fixture_env["dists"].append(native)
    collected = [*fixture_env["collected"], paths["native_pkg/__init__.py"]]
    sysroot = fixture_env["tmp"] / "toolchain"
    target = sysroot / "share" / "doc" / "rust" / "COPYRIGHT-library.html"
    target.parent.mkdir(parents=True)

    with pytest.raises(tpl.LicenseBundleError, match="sysroot, which was not given"):
        _write(fixture_env, collected)
    shutil.rmtree(fixture_env["tmp"] / "dist")
    with pytest.raises(tpl.LicenseBundleError, match=r"missing or not the reviewed 1\.97\.0"):
        _write(fixture_env, collected, rust_sysroot=sysroot)
    shutil.rmtree(fixture_env["tmp"] / "dist")
    target.write_bytes(b"another toolchain's notices\n")
    with pytest.raises(tpl.LicenseBundleError, match=r"missing or not the reviewed 1\.97\.0"):
        _write(fixture_env, collected, rust_sysroot=sysroot)
    shutil.rmtree(fixture_env["tmp"] / "dist")

    target.write_bytes(html)
    bundle = _write(fixture_env, collected, rust_sysroot=sysroot)
    assert (
        bundle / "native-fs-rust" / "rust-std-1.97.0-COPYRIGHT-library.html"
    ).read_bytes() == html
    index = (bundle / "INDEX.txt").read_text(encoding="utf-8")
    assert "native-fs-rust/rust-std-1.97.0-COPYRIGHT-library.html" in index


def test_distribution_without_license_or_fallback_fails_closed(fixture_env: dict[str, Any]) -> None:
    site = fixture_env["tmp"] / "site"
    dist, paths = _make_dist(site, "silent", "9.9", {"silent/__init__.py": b""})
    fixture_env["dists"].append(dist)
    with pytest.raises(tpl.LicenseBundleError, match=r"silent 9\.9 ships no license file"):
        _write(fixture_env, [*fixture_env["collected"], paths["silent/__init__.py"]])


def test_fallback_is_version_pinned(fixture_env: dict[str, Any]) -> None:
    site = fixture_env["tmp"] / "site2"
    dist, paths = _make_dist(site, "bare-tools", "0.2", {"bare_tools/__init__.py": b""})
    fixture_env["dists"] = [
        d for d in fixture_env["dists"] if d.metadata["Name"] != "bare-tools"
    ] + [dist]
    with pytest.raises(tpl.LicenseBundleError, match=r"bare-tools 0\.2 ships no license file"):
        _write(fixture_env, [paths["bare_tools/__init__.py"]])


def test_tampered_original_and_existing_bundle_fail_closed(fixture_env: dict[str, Any]) -> None:
    _write(fixture_env, fixture_env["collected"])
    with pytest.raises(tpl.LicenseBundleError, match="already exists"):
        _write(fixture_env, fixture_env["collected"])

    (fixture_env["notices"] / "rust" / "pyo3-LICENSE-MIT").write_text("edited\n")
    with pytest.raises(tpl.LicenseBundleError, match="differs from the recorded original"):
        tpl.verify_manifest(
            tpl.load_manifest(fixture_env["notices"] / "manifest.json"), fixture_env["notices"]
        )


def test_missing_bootloader_metadata_or_runtime_license_fails_closed(
    fixture_env: dict[str, Any], tmp_path: Path
) -> None:
    fixture_env["dists"] = [d for d in fixture_env["dists"] if d.metadata["Name"] != "pyinstaller"]
    with pytest.raises(tpl.LicenseBundleError, match="pyinstaller"):
        _write(fixture_env, fixture_env["collected"])
    empty = tmp_path / "empty-prefix"
    empty.mkdir()
    with pytest.raises(tpl.LicenseBundleError, match="CPython LICENSE"):
        tpl.python_license_file(empty)
    (empty / "LICENSE.txt").write_text("PSF\n")
    assert tpl.python_license_file(empty) == empty / "LICENSE.txt"


# --- the real originals in packaging/third_party ---------------------------------------


def _manifest() -> dict[str, Any]:
    return tpl.load_manifest()


def test_real_originals_match_recorded_digests() -> None:
    manifest = _manifest()
    tpl.verify_manifest(manifest)
    recorded = {relpath for c in manifest["components"] for relpath in c["files"]}
    on_disk = {
        p.relative_to(tpl.NOTICE_ROOT).as_posix()
        for p in tpl.NOTICE_ROOT.rglob("*")
        if p.is_file() and p.name not in {"manifest.json", "README.md", ".gitattributes"}
    }
    assert on_disk == recorded


def test_real_manifest_versions_match_the_lock_files() -> None:
    components = {c["id"]: c for c in _manifest()["components"]}

    cargo = tomllib.loads((ROOT / "native" / "Cargo.lock").read_text(encoding="utf-8"))
    crates = {(p["name"], p["version"]): p.get("checksum") for p in cargo["package"]}
    for component in components.values():
        if component["ecosystem"] == "cargo":
            key = (component["name"], component["version"])
            assert key in crates, key
            assert component["source_digest"] == f"sha256:{crates[key]}"

    toolchain = tomllib.loads((ROOT / "native" / "rust-toolchain.toml").read_text(encoding="utf-8"))
    assert components["rust:std"]["version"] == toolchain["toolchain"]["channel"]

    npm = json.loads((ROOT / "frontend" / "package-lock.json").read_text(encoding="utf-8"))[
        "packages"
    ]
    for component in components.values():
        if component["ecosystem"] == "npm":
            entry = npm[f"node_modules/{component['name']}"]
            assert component["version"] == entry["version"]
            assert component["source_digest"] == entry["integrity"]
            assert component["source"] == entry["resolved"]

    uv = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    packages = {p["name"]: p for p in uv["package"]}
    proxy = packages["proxy-tools"]
    assert components["pypi:proxy-tools"]["version"] == proxy["version"]
    assert components["pypi:proxy-tools"]["source_digest"] == proxy["sdist"]["hash"]
    # The WebView2 SDK binaries were reviewed for this pywebview release; a bump must
    # re-check the NuGet package (manifest webview2_binaries_sha256 + LICENSE/NOTICE).
    assert packages["pywebview"]["version"] == "6.2.1"
    assert "pywebview 6.2.1" in components["nuget:Microsoft.Web.WebView2"]["shipped_as"]


def test_real_proxy_tools_ships_the_upstream_license_originals() -> None:
    """#125 sprint 1: proxy-tools 0.1.0 ships its upstream LICENSE.txt and Werkzeug's LICENSE."""
    component = {c["id"]: c for c in _manifest()["components"]}["pypi:proxy-tools"]
    assert set(component["files"]) == {
        "python-fallback/proxy-tools-0.1.0.txt",
        "python-fallback/proxy-tools-0.1.0-LICENSE.txt",
        "python-fallback/werkzeug-0.9.4-LICENSE",
    }
    upstream = (tpl.NOTICE_ROOT / "python-fallback" / "proxy-tools-0.1.0-LICENSE.txt").read_bytes()
    assert hashlib.sha1(b"blob %d\0" % len(upstream) + upstream).hexdigest() == (
        "078411c7399fbc0454f36cbe8c8cdbaaba7ebc95"  # git blob in jtushman/proxy_tools
    )
    assert b"Copyright (c) 2013 Armin Ronacher" in upstream
    werkzeug = (tpl.NOTICE_ROOT / "python-fallback" / "werkzeug-0.9.4-LICENSE").read_text()
    assert "by the Werkzeug Team" in werkzeug


def test_real_rust_std_pins_the_library_copyright_of_the_toolchain() -> None:
    component = {c["id"]: c for c in _manifest()["components"]}["rust:std"]
    assert component["sysroot_files"] == {
        # rustc-1.97.0 (x86_64-pc-windows-msvc dist tarball and rustup linux install).
        "share/doc/rust/COPYRIGHT-library.html": (
            "0a65bb747c49c7bb816cbc7188319bd6e4e8d08091c1190b8a3c0971c47968ed"
        )
    }
    assert "rustc-1.97.0-x86_64-pc-windows-msvc.tar.xz" in component["license_source"]


def test_rust_crates_cover_the_native_fs_dependency_closure() -> None:
    """Lock-file approximation of ``cargo tree -e normal --target x86_64-pc-windows-msvc``.

    Seeds are the registry crates in the normal and ``cfg(windows)`` dependency tables of
    the two workspace crates; proc-macro/build-only crates never reach the binary, and
    ``portable-atomic`` is an optional pyo3 dependency that the pinned features leave off.
    A new linked crate (or a version bump) fails here until its license is recorded.
    """
    seeds: set[str] = set()
    for crate in ("safe-fs", "safe-fs-py"):
        manifest = tomllib.loads(
            (ROOT / "native" / crate / "Cargo.toml").read_text(encoding="utf-8")
        )
        tables = [manifest.get("dependencies", {})]
        tables.append(manifest.get("target", {}).get("cfg(windows)", {}).get("dependencies", {}))
        seeds |= {name for table in tables for name, spec in table.items() if "path" not in spec}
    assert seeds == {"pyo3", "windows-sys"}

    cargo = tomllib.loads((ROOT / "native" / "Cargo.lock").read_text(encoding="utf-8"))
    packages = {p["name"]: p for p in cargo["package"]}
    not_linked = {"pyo3-build-config", "pyo3-macros", "portable-atomic"}
    linked: set[str] = set()
    stack = sorted(seeds)
    while stack:
        name = stack.pop()
        if name in linked or name in not_linked:
            continue
        linked.add(name)
        stack.extend(dep.split(" ")[0] for dep in packages[name].get("dependencies", []))
    recorded = {
        (c["name"], c["version"]) for c in _manifest()["components"] if c["ecosystem"] == "cargo"
    }
    assert recorded == {(name, packages[name]["version"]) for name in linked}


def test_build_scripts_wire_the_license_bundle() -> None:
    spec = (ROOT / "packaging" / "gui.spec").read_text(encoding="utf-8")
    assert "_licenses.write_bundle(" in spec
    assert "(*a.scripts, *a.pure, *a.binaries, *a.datas)" in spec
    assert "include_web_next=BUNDLE_NEXT_UI" in spec
    assert "rust_sysroot=_licenses.rust_sysroot() if _NATIVE else None" in spec
    assert spec.index("coll = COLLECT(") < spec.index("_licenses.write_bundle(")

    assert "a.binaries = _licenses.without_vc_runtime(a.binaries)" in spec
    assert spec.index("without_vc_runtime(a.binaries)") < spec.index("pyz = PYZ(a.pure)")

    build = (ROOT / "build.ps1").read_text(encoding="utf-8-sig")
    assert "PyInstaller output contains the Visual C++ runtime" in build
    assert re.search(r"Assert-ThirdPartyLicenses \$GuiDistDir", build)
    assert re.search(r"Assert-ThirdPartyLicenses \$PortableDistDir", build)

    installer = (ROOT / "packaging" / "installer.iss").read_text(encoding="utf-8")
    body = [line for line in installer.splitlines() if "ThirdPartyNoticeBody=" in line]
    assert len(body) == 2 and all("THIRD_PARTY_LICENSES" in line for line in body)
    for notice in ("ffmpeg-LICENSE.txt", "ffmpeg-README.txt"):
        assert f"DeleteFile(BinDir + '\\{notice}');" in installer

    setup = (ROOT / "setup.ps1").read_text(encoding="utf-8-sig")
    # Sprint 3: each notice is also pinned by SHA-256 (tests/test_release_inputs.py).
    assert (
        '@{ Source = "LICENSE"; Target = "ffmpeg-LICENSE.txt"; Sha256 = $FfmpegLicenseSha256 }'
        in setup
    )
    assert (
        '@{ Source = "README.txt"; Target = "ffmpeg-README.txt"; Sha256 = $FfmpegReadmeSha256 }'
        in setup
    )
