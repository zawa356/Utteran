"""Bundle third-party license originals into the PyInstaller GUI shell (H7, #125).

``packaging/gui.spec`` calls :func:`write_bundle` right after ``COLLECT`` so that the
installer and the portable ZIP ship a ``THIRD_PARTY_LICENSES/`` folder next to
``utteran-gui.exe``. The folder is derived from what PyInstaller actually collected:

* every Python distribution that owns a collected file contributes the license files of
  its own ``*.dist-info`` (copied unmodified), plus PyInstaller itself (bootloader);
* the CPython license of the build interpreter (the bundled ``python3*.dll``);
* the originals kept in ``packaging/third_party`` for parts whose license is not inside
  a wheel's metadata: the WebView2 SDK DLLs of pywebview, the Rust crates statically
  linked into ``utteran_native_fs`` and the npm packages minified into ``web-next``;
* ``COPYRIGHT-library.html`` of the Rust standard library, taken from the sysroot of the
  pinned toolchain and checked against the manifest digest (``sysroot_files``).

The Microsoft Visual C++ runtime DLLs are not shipped (#125 sprint 1): whether the
distributor may redistribute them could not be confirmed, so ``packaging/gui.spec`` drops
them from the collected binaries with :func:`without_vc_runtime` and the user installs
Microsoft's official VC++ Redistributable instead.

Everything fails closed: a collected distribution without a license file and without a
reviewed fallback, an unknown WebView2 DLL, a missing CPython license or a tampered
original stops the build instead of shipping an incomplete notice folder.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
from collections.abc import Iterable, Mapping
from importlib import metadata
from pathlib import Path, PurePosixPath
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
# native/rust-toolchain.toml pins the toolchain that builds utteran_native_fs.
NATIVE_ROOT = REPO_ROOT / "native"
NOTICE_ROOT = REPO_ROOT / "packaging" / "third_party"
MANIFEST_PATH = NOTICE_ROOT / "manifest.json"
BUNDLE_DIR_NAME = "THIRD_PARTY_LICENSES"
# The project's own distributions are covered by the top-level LICENSE shipped next to
# the exe. ``utteran-native-fs`` is the internal maturin wheel (native/safe-fs-py,
# ``license = {text = "MIT"}``); maturin 1.16 writes no license file into its dist-info,
# so it must not reach the third-party "ships no license file" gate. The Rust crates
# linked into it are still bundled from packaging/third_party (native_fs group).
OWN_DISTRIBUTIONS = frozenset({"utteran", "utteran-native-fs"})
NATIVE_FS_DISTRIBUTION = "utteran-native-fs"
# Always embedded even though no collected Python file belongs to it: the bootloader.
ALWAYS_DISTRIBUTIONS = ("pyinstaller",)
NATIVE_FS_PREFIX = "utteran_native_fs"
_LICENSE_NAME = re.compile(r"^(licen[cs]e|copying|notice|authors)", re.IGNORECASE)
# WebView2 SDK scope: any collected file named like a WebView2 SDK binary (any case), and
# every DLL inside pywebview's ``webview/lib`` directory. Other DLLs (CPython, pythonnet,
# ...) are outside this check; their notices come from their own distribution metadata.
_WEBVIEW2_SDK_NAME = re.compile(r"^(microsoft\.web\.webview2|webview2loader)", re.IGNORECASE)


# Microsoft Visual C++ v14 runtime DLLs (the REDIST family). Not shipped in the GUI shell:
# the distributor's redistribution rights could not be confirmed (#125 sprint 1).
_VC_RUNTIME_NAME = re.compile(
    r"^(vcruntime140|msvcp140|vcomp140|concrt140|vccorlib140|vcamp140|mfc140|mfcm140)"
    r"(_[a-z0-9_]+)?\.dll$",
    re.IGNORECASE,
)


class LicenseBundleError(RuntimeError):
    """The notice folder would be incomplete or inconsistent; the build must stop."""


def normalize_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_manifest(path: Path = MANIFEST_PATH) -> dict[str, Any]:
    manifest: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    if manifest.get("schema") != 1:
        raise LicenseBundleError(f"unsupported third-party manifest schema in {path.name}")
    return manifest


def verify_manifest(manifest: Mapping[str, Any], root: Path = NOTICE_ROOT) -> None:
    """Every recorded original exists, is unmodified and stays inside ``root``."""
    resolved_root = root.resolve()
    for component in manifest["components"]:
        for relpath, digest in component["files"].items():
            path = (root / relpath).resolve()
            if not path.is_relative_to(resolved_root):
                raise LicenseBundleError(
                    f"{component['id']}: path escapes the notice root: {relpath}"
                )
            if not path.is_file():
                raise LicenseBundleError(f"{component['id']}: missing license original {relpath}")
            if sha256_file(path) != digest:
                raise LicenseBundleError(
                    f"{component['id']}: {relpath} differs from the recorded original"
                )


def _dist_name(dist: metadata.Distribution) -> str:
    return normalize_name(str(dist.metadata["Name"]))


def owning_distributions(
    paths: Iterable[str | Path],
    distributions: Iterable[metadata.Distribution] | None = None,
) -> dict[str, metadata.Distribution]:
    """Map collected file paths to the installed distributions whose RECORD lists them."""
    wanted = {Path(p).resolve() for p in paths}
    owners: dict[str, metadata.Distribution] = {}
    for dist in metadata.distributions() if distributions is None else distributions:
        for entry in dist.files or ():
            if Path(str(dist.locate_file(entry))).resolve() in wanted:
                owners.setdefault(_dist_name(dist), dist)
                break
    return owners


def license_files(dist: metadata.Distribution) -> list[tuple[PurePosixPath, Path]]:
    """License files recorded inside a ``*.dist-info`` directory of the distribution.

    The RECORD-relative path is kept so that vendored ``*.dist-info`` directories (as in
    setuptools) do not overwrite each other's identically named ``LICENSE`` files.
    """
    found: list[tuple[PurePosixPath, Path]] = []
    for entry in dist.files or ():
        relpath = PurePosixPath(str(entry))
        parts = relpath.parts
        info = next((i for i, part in enumerate(parts) if part.endswith(".dist-info")), None)
        if info is None or len(parts) <= info + 1 or ".." in parts or relpath.is_absolute():
            continue
        if not (_LICENSE_NAME.match(relpath.name) or parts[info + 1] == "licenses"):
            continue
        source = Path(str(dist.locate_file(entry)))
        if source.is_file():
            found.append((relpath, source))
    return sorted(found)


def python_license_file(base_prefix: str | Path | None = None) -> Path:
    """The CPython license (incl. its bundled third-party notices) of the build interpreter."""
    root = Path(sys.base_prefix if base_prefix is None else base_prefix)
    version = f"python{sys.version_info.major}.{sys.version_info.minor}"
    candidates = (
        root / "LICENSE.txt",
        root / "LICENSE",
        root / "lib" / version / "LICENSE.txt",
        root / "share" / "doc" / version / "LICENSE.txt",
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise LicenseBundleError("the CPython LICENSE.txt of the build interpreter was not found")


def is_vc_runtime(path: str | Path) -> bool:
    """Whether ``path`` names a Microsoft Visual C++ runtime DLL (any case)."""
    return bool(_VC_RUNTIME_NAME.match(Path(str(path).replace("\\", "/")).name))


def without_vc_runtime(binaries: Iterable[tuple[str, str, str]]) -> list[tuple[str, str, str]]:
    """PyInstaller ``a.binaries`` without the Visual C++ runtime DLLs (destination or source)."""
    return [entry for entry in binaries if not (is_vc_runtime(entry[0]) or is_vc_runtime(entry[1]))]


def rust_sysroot(cwd: Path = NATIVE_ROOT) -> Path:
    """Sysroot of the pinned Rust toolchain (``rustc --print sysroot`` under ``native/``).

    Its ``share/doc/rust/COPYRIGHT-library.html`` lists the third-party code inside the
    statically linked standard library. That file names upstream contributors' e-mail
    addresses, so it is taken from the build toolchain (digest-pinned in the manifest)
    instead of being kept in git.
    """
    try:
        result = subprocess.run(
            ["rustc", "--print", "sysroot"],
            cwd=cwd,
            capture_output=True,
            text=True,
            check=True,
            timeout=600,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise LicenseBundleError(f"cannot locate the pinned Rust toolchain: {exc}") from exc
    return Path(result.stdout.strip())


def _copy(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, destination)


def _in_pywebview_lib(path: Path) -> bool:
    parts = [part.lower() for part in path.parts[:-1]]
    return any(parts[i : i + 2] == ["webview", "lib"] for i in range(len(parts) - 1))


def _check_webview2(paths: Iterable[Path], manifest: Mapping[str, Any]) -> bool:
    """Fail closed on any unreviewed binary in the WebView2 SDK scope.

    Names are compared exactly, so an unknown SDK file name, a case variant of a known one
    or a changed digest stops the build. pywebview's own interop DLLs in the same folder
    are pinned separately and covered by pywebview's license. Returns whether any WebView2
    SDK binary was collected (then the NuGet LICENSE/NOTICE must ship).
    """
    sdk: Mapping[str, list[str]] = manifest["webview2_binaries_sha256"]
    own: Mapping[str, list[str]] = manifest["pywebview_own_binaries_sha256"]
    present = False
    for path in paths:
        sdk_named = bool(_WEBVIEW2_SDK_NAME.match(path.name))
        if not sdk_named and not (path.suffix.lower() == ".dll" and _in_pywebview_lib(path)):
            continue
        if path.name in sdk:
            present = True
            allowed = sdk[path.name]
        elif not sdk_named and path.name in own:
            allowed = own[path.name]
        else:
            raise LicenseBundleError(
                f"unreviewed binary {path.name} in the WebView2 SDK scope; review it and update "
                "packaging/third_party (manifest.json and the NuGet LICENSE/NOTICE)"
            )
        if sha256_file(path) not in allowed:
            raise LicenseBundleError(
                f"WebView2 SDK scope file {path.name} is not the reviewed build; "
                "update packaging/third_party (manifest.json and the NuGet LICENSE/NOTICE)"
            )
    return present


def write_bundle(
    dest_root: str | Path,
    toc_paths: Iterable[str | Path],
    *,
    python_license: Path,
    include_web_next: bool,
    rust_sysroot: Path | None = None,
    distributions: Iterable[metadata.Distribution] | None = None,
    manifest: Mapping[str, Any] | None = None,
    notice_root: Path = NOTICE_ROOT,
) -> Path:
    """Write ``<dest_root>/THIRD_PARTY_LICENSES`` for the collected files ``toc_paths``."""
    manifest = load_manifest(notice_root / "manifest.json") if manifest is None else manifest
    verify_manifest(manifest, notice_root)
    bundle = Path(dest_root) / BUNDLE_DIR_NAME
    if bundle.exists():
        raise LicenseBundleError(f"{BUNDLE_DIR_NAME} already exists in the build output")
    collected = [Path(p) for p in toc_paths]
    vc_runtime = sorted({p.name for p in collected if is_vc_runtime(p)})
    if vc_runtime:
        raise LicenseBundleError(
            "the GUI shell must not ship the Visual C++ runtime (redistribution not confirmed): "
            + ", ".join(vc_runtime)
        )
    dists = list(metadata.distributions() if distributions is None else distributions)
    owners = owning_distributions(collected, dists)
    by_name = {_dist_name(d): d for d in dists}
    for name in ALWAYS_DISTRIBUTIONS:
        if name not in by_name:
            raise LicenseBundleError(f"build environment lacks the '{name}' distribution metadata")
        owners.setdefault(name, by_name[name])
    fallbacks = {
        (normalize_name(c["name"]), c["version"]): c
        for c in manifest["components"]
        if c["group"] == "python_fallback"
    }

    index = ["Third-party licenses bundled with utteran", ""]
    index += ["[python-runtime]", "  CPython: python-runtime/LICENSE.txt", ""]
    _copy(python_license, bundle / "python-runtime" / "LICENSE.txt")

    index += ["[own]"]
    index += [
        f"  {name}: LICENSE (top level, next to the exe)"
        for name in sorted(OWN_DISTRIBUTIONS & owners.keys())
    ]
    index += ["", "[python] (license files copied from each distribution's metadata)"]
    for name in sorted(owners):
        if name in OWN_DISTRIBUTIONS:
            continue
        dist = owners[name]
        version = str(dist.version)
        target = PurePosixPath("python") / f"{name}-{version}"
        files = license_files(dist)
        if files:
            for inner, source in files:
                _copy(source, bundle / Path(*target.parts) / Path(*inner.parts))
            index.append(
                f"  {name} {version}: " + ", ".join(str(target / inner) for inner, _ in files)
            )
            continue
        fallback = fallbacks.get((name, version))
        if fallback is None:
            raise LicenseBundleError(
                f"collected distribution {name} {version} ships no license file"
            )
        names = []
        for relpath in fallback["files"]:
            destination = target / PurePosixPath(relpath).name
            _copy(notice_root / relpath, bundle / Path(*destination.parts))
            names.append(str(destination))
        index.append(
            f"  {name} {version}: " + ", ".join(names) + " (not in the distribution; see note)"
        )

    groups = []
    if _check_webview2(collected, manifest):
        groups.append(("webview2", "microsoft-webview2"))
    if NATIVE_FS_DISTRIBUTION in owners or any(
        p.name.startswith(NATIVE_FS_PREFIX) for p in collected
    ):
        groups.append(("native_fs", "native-fs-rust"))
    if include_web_next:
        groups.append(("web_next", "web-next"))
    for group, folder in groups:
        index += ["", f"[{folder}]"]
        for component in manifest["components"]:
            if component["group"] != group:
                continue
            names = []
            for relpath in component["files"]:
                destination = PurePosixPath(folder) / PurePosixPath(relpath).name
                _copy(notice_root / relpath, bundle / Path(*destination.parts))
                names.append(str(destination))
            for relpath, digest in component.get("sysroot_files", {}).items():
                if rust_sysroot is None:
                    raise LicenseBundleError(
                        f"{component['id']}: {relpath} comes from the Rust toolchain sysroot, "
                        "which was not given"
                    )
                source = rust_sysroot / PurePosixPath(relpath)
                if not source.is_file() or sha256_file(source) != digest:
                    raise LicenseBundleError(
                        f"{component['id']}: {relpath} in the build toolchain is missing or not "
                        f"the reviewed {component['version']} original"
                    )
                destination = PurePosixPath(folder) / (
                    f"{component['id'].replace(':', '-')}-{component['version']}-"
                    f"{PurePosixPath(relpath).name}"
                )
                _copy(source, bundle / Path(*destination.parts))
                names.append(str(destination))
            index.append(
                f"  {component['name']} {component['version']} ({component['license']}): "
                + ", ".join(names)
            )

    (bundle / "INDEX.txt").write_text("\n".join(index) + "\n", encoding="utf-8")
    return bundle
