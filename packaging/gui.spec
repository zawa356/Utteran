# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the utteran GUI shell (Phase 5d installer).

Bundles only ``src/utteran_gui`` and its FastAPI/uvicorn/pywebview
dependencies - never the ``utteran`` inference core or its
torch/faster-whisper/pyannote dependencies. Those stay several GB and are
built on the user's machine by ``setup.ps1`` after install, matching the
"インストーラーに推論コアを含めない" requirement in
``docs/utteran_Phase5d_指示書.md``.

Invoked by ``build.ps1`` via:
    python -m PyInstaller --noconfirm --distpath dist --workpath build packaging/gui.spec

onedir (not onefile) was chosen deliberately: onefile re-extracts its
payload to a temp directory on every launch, adding a multi-second delay
before the first window paint every single time. onedir pays that cost once
at install time and starts in about a second afterward, at the price of
shipping a visible folder of support files next to the exe instead of one
file. For a desktop app a user launches repeatedly, startup latency matters
more than a tidier install folder, so onedir wins here.
"""

from __future__ import annotations

import importlib.util
import os
import sys

from PyInstaller.utils.hooks import collect_submodules, copy_metadata
from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo,
    StringFileInfo,
    StringStruct,
    StringTable,
    VarFileInfo,
    VarStruct,
    VSVersionInfo,
)

REPO_ROOT = os.path.dirname(os.path.abspath(SPECPATH))  # noqa: F821  (SPECPATH is packaging/'s own dir)
SRC_ROOT = os.path.join(REPO_ROOT, "src")
WEB_ASSETS_DIR = os.path.join(SRC_ROOT, "utteran_gui", "web")
# The Vue frontend. Built by `npm ci && npm run build` in frontend/ and git-ignored. Since
# 0.2.0 it is the default (product) GUI, so a distribution build without it is refused
# instead of shipping an exe whose default start fails closed (next_ui_assets_missing).
NEXT_UI_ASSETS_DIR = os.path.join(SRC_ROOT, "utteran_gui", "web-next")
APP_ICON = os.path.join(REPO_ROOT, "icon", "utteran.ico")
BUILD_VERSION = os.environ.get("UTTERAN_BUILD_VERSION", "0.0.0")
DIST_NAME = os.environ.get("UTTERAN_GUI_DIST_NAME", "utteran-gui")
runtime_hooks = []
if os.environ.get("UTTERAN_BUILD_FLAVOR") == "portable":
    runtime_hooks.append(os.path.join(REPO_ROOT, "packaging", "portable_runtime.py"))
version_parts = tuple(int(part) for part in BUILD_VERSION.split("."))
if len(version_parts) != 3:
    raise SystemExit(f"packaging/gui.spec: invalid build version: {BUILD_VERSION}")
numeric_version = (*version_parts, 0)
version_info = VSVersionInfo(
    ffi=FixedFileInfo(filevers=numeric_version, prodvers=numeric_version),
    kids=[
        StringFileInfo(
            [
                StringTable(
                    "040904B0",
                    [
                        StringStruct("CompanyName", "utteran contributors"),
                        StringStruct("FileDescription", "utteran GUI"),
                        StringStruct("FileVersion", BUILD_VERSION),
                        StringStruct("InternalName", "utteran-gui"),
                        StringStruct("OriginalFilename", "utteran-gui.exe"),
                        StringStruct("ProductName", "utteran"),
                        StringStruct("ProductVersion", BUILD_VERSION),
                    ],
                )
            ]
        ),
        VarFileInfo([VarStruct("Translation", [1033, 1200])]),
    ],
)

# Never let the inference core (or the frameworks a profile venv installs
# it through) slip into this bundle. This is a build-time guard on top of
# the source-level independence already enforced by an AST regression test
# (tests/test_gui.py, Phase 5a) - that test only sees the source tree, not
# what PyInstaller's dependency walker actually decided to collect.
FORBIDDEN_MODULES = ("utteran", "torch", "faster_whisper", "pyannote", "ctranslate2")

# E-C2b (#87): the internal native wheel, imported lazily by reexport_files_native (so
# PyInstaller cannot see it). A Windows build without it would ship re-export disabled.
_NATIVE = importlib.util.find_spec("utteran_native_fs") is not None
if sys.platform == "win32" and not _NATIVE:
    raise SystemExit("utteran_native_fs is not installed in the build environment (build.ps1)")

hidden_imports = (
    (["utteran_native_fs"] if _NATIVE else [])
    + collect_submodules("uvicorn")
    + collect_submodules("webview")
    + collect_submodules("fastapi")
    + collect_submodules("keyring")
)

datas = [
    (WEB_ASSETS_DIR, os.path.join("utteran_gui", "web")),
    # Both Python packages resolve the product version from this single
    # distribution metadata source instead of carrying hand-written copies.
    *copy_metadata("utteran"),
    # keyring discovers even its built-in Windows backend through the
    # ``keyring.backends`` entry-point metadata.  Collecting Python modules
    # alone therefore leaves a frozen executable with the fail backend.
    *copy_metadata("keyring"),
]
BUNDLE_NEXT_UI = os.path.isfile(os.path.join(NEXT_UI_ASSETS_DIR, "index.html"))
if not BUNDLE_NEXT_UI:
    raise SystemExit(
        "frontend bundle missing: run `npm ci && npm run build` in frontend/ before packaging"
    )
datas.append((NEXT_UI_ASSETS_DIR, os.path.join("utteran_gui", "web-next")))

a = Analysis(  # noqa: F821
    [os.path.join(SRC_ROOT, "utteran_gui", "__main__.py")],
    pathex=[SRC_ROOT],
    binaries=[],
    datas=datas,
    hiddenimports=hidden_imports,
    excludes=list(FORBIDDEN_MODULES),
    runtime_hooks=runtime_hooks,
    noarchive=False,
)

for module_name, _module_path, _typecode in a.pure:
    if any(module_name == forbidden or module_name.startswith(f"{forbidden}.") for forbidden in FORBIDDEN_MODULES):
        raise SystemExit(
            "packaging/gui.spec: refusing to build - the distributable would embed "
            f"the inference-core module '{module_name}'. The GUI must only launch "
            "profile executables as subprocesses, never import them."
        )

# H7 (#125) license helpers, loaded by path because the repository's ``packaging/``
# directory would shadow the ``packaging`` distribution on import.
_licenses_spec = importlib.util.spec_from_file_location(
    "utteran_third_party_licenses", os.path.join(REPO_ROOT, "tools", "third_party_licenses.py")
)
if _licenses_spec is None or _licenses_spec.loader is None:
    raise SystemExit("packaging/gui.spec: tools/third_party_licenses.py is missing")
_licenses = importlib.util.module_from_spec(_licenses_spec)
_licenses_spec.loader.exec_module(_licenses)

# #125 sprint 1: never ship the Microsoft Visual C++ runtime DLLs (vcruntime140*.dll,
# msvcp140*.dll, ...) that PyInstaller pulls in for python3*.dll and the extension
# modules. Redistribution rights of the distributor could not be confirmed, so the user
# installs Microsoft's official VC++ Redistributable (x64); write_bundle() re-checks this.
a.binaries = _licenses.without_vc_runtime(a.binaries)

pyz = PYZ(a.pure)  # noqa: F821

exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    exclude_binaries=True,
    name="utteran-gui",
    console=False,
    icon=APP_ICON,
    version=version_info,
)

coll = COLLECT(  # noqa: F821
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    name=DIST_NAME,
)

# H7 (#125): ship the license originals of everything collected above in
# THIRD_PARTY_LICENSES/ next to the exe (Python wheels, CPython, PyInstaller bootloader,
# WebView2 SDK DLLs, Rust crates in utteran_native_fs, the web-next bundle). Fails the
# build instead of shipping an incomplete folder.
_licenses.write_bundle(
    os.path.join(DISTPATH, DIST_NAME),  # noqa: F821  (DISTPATH is a PyInstaller spec global)
    [entry[1] for entry in (*a.scripts, *a.pure, *a.binaries, *a.datas)],
    python_license=_licenses.python_license_file(),
    include_web_next=BUNDLE_NEXT_UI,
    # COPYRIGHT-library.html of the statically linked Rust std (native/rust-toolchain.toml).
    rust_sysroot=_licenses.rust_sysroot() if _NATIVE else None,
)
