"""Pack and verify prebuilt whisper.cpp variants for distribution (#8 H7 prep).

Development/CI tool only: nothing in the product calls it yet, and the Setup
fetch/install path is a later, separate step. Builds still come from the
existing ``utteran native build`` (``NativeBuilder``); this tool turns one
built variant into a zip with a ``manifest.json`` that keeps the local
manifest's ``whisper_cpp``/``backends`` shape and adds per-file SHA-256 and
build provenance, and verifies such a zip before anything is extracted.

SHA-256 here detects corruption and mix-ups. It is not a signature: a hash
read from beside the archive proves nothing about who built it. Trust needs a
fixed trust source (signing / provenance, #7) that is out of scope here.

Usage::

    uv run python tools/native_dist.py pack --native-dir DIR --variant cpu --out OUT
    uv run python tools/native_dist.py verify OUT/<archive>.zip --variant cpu \
        [--platform win-amd64] [--sha256 HEX] [--extract-to NEW_DIR] [--smoke]
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from utteran.native import (
    MANIFEST_SCHEMA_VERSION,
    VARIANT_NAMES,
    WHISPER_CPP_COMMIT,
    WHISPER_CPP_PATCH_LEVEL,
    WHISPER_CPP_REPOSITORY,
    WHISPER_CPP_TAG,
    NativeBuilder,
    platform_key,
)

DIST_KIND = "utteran-native-dist"
MANIFEST_NAME = "manifest.json"
MAX_ENTRIES = 256
MAX_FILE_BYTES = 512 * 1024 * 1024
MAX_TOTAL_BYTES = 2 * 1024 * 1024 * 1024
MAX_MANIFEST_BYTES = 1024 * 1024
_CHUNK = 1024 * 1024
# Flat payload plus licenses/: no drive letters, ADS, backslashes, dot segments.
_ENTRY_PATTERN = re.compile(r"(?:licenses/)?[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
# Windows DLLs sit beside whisper-cli. POSIX builds keep the SONAME-named copy
# (libggml.so.0) only; Linux/macOS archives are a mechanism check, not a target.
_SHARED_LIBRARY = re.compile(r".+\.(?:dll|dylib|so\.\d+)", re.IGNORECASE)
# whisper.cpp's top-level MIT LICENSE also covers the vendored ggml.
_LICENSE_SOURCES = (("LICENSE", "whisper.cpp-LICENSE"),)
# Mirrors the `requires` NativeBuilder.build_all records per variant.
_VARIANT_REQUIRES: Mapping[str, tuple[str, ...]] = {
    "cpu": (),
    "openvino": ("openvino",),
    "vulkan": ("vulkan",),
    "openvino_vulkan": ("openvino", "vulkan"),
}
# Not bundled: the user's driver/runtime provides them and they are checked separately.
_RUNTIME_NOTES: Mapping[str, str] = {
    "openvino": "OpenVINO runtime DLLs come from the active profile venv (not bundled).",
    "vulkan": "Vulkan loader (vulkan-1) comes from the GPU driver (not bundled).",
}
_WINDOWS_RUNTIME_NOTE = "Microsoft Visual C++ runtime incl. vcomp140 (not bundled)."


class DistError(Exception):
    """A distribution archive could not be produced or failed verification."""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def archive_name(platform: str, variant: str) -> str:
    return f"utteran-whisper-cpp-{WHISPER_CPP_TAG}-{platform}-{variant}.zip"


def _cmake_provenance(build_dir: Path) -> dict[str, str]:
    """Compiler/generator identity only; CMake caches hold absolute user paths."""
    found: dict[str, str] = {}
    cache = build_dir / "CMakeCache.txt"
    if cache.is_file():
        for line in cache.read_text(encoding="utf-8", errors="replace").splitlines():
            for key in ("CMAKE_GENERATOR:INTERNAL=", "CMAKE_GENERATOR_PLATFORM:INTERNAL="):
                if line.startswith(key):
                    found[key.split(":", 1)[0].lower()] = line.split("=", 1)[1]
    for compiler_file in sorted(build_dir.glob("CMakeFiles/*/CMakeCXXCompiler.cmake")):
        found["cmake_version"] = compiler_file.parent.name
        text = compiler_file.read_text(encoding="utf-8", errors="replace")
        for key in ("CMAKE_CXX_COMPILER_ID", "CMAKE_CXX_COMPILER_VERSION"):
            if match := re.search(rf'set\({key} "([^"]*)"\)', text):
                found[key.lower()] = match.group(1)
    return found


def _dependency_versions(requires: Sequence[str]) -> dict[str, str]:
    versions: dict[str, str] = {}
    if "openvino" in requires:
        try:
            versions["openvino"] = importlib.metadata.version("openvino")
        except importlib.metadata.PackageNotFoundError:
            versions["openvino"] = "unknown"
    return versions


def _ci_run() -> str | None:
    server, repository, run_id = (
        os.environ.get(name) for name in ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITHUB_RUN_ID")
    )
    if server and repository and run_id:
        return f"{server}/{repository}/actions/runs/{run_id}"
    return None


def pack(native_dir: Path, variant: str, out_dir: Path) -> Path:
    """Package one variant built by ``NativeBuilder`` into ``out_dir``."""
    if variant not in VARIANT_NAMES:
        raise DistError(f"unknown variant: {variant}")
    builder = NativeBuilder(native_dir)
    manifest = builder.load_manifest()
    # Reuses the builder's own checks: current patch level, path inside the build dir.
    executable = builder.worker_executable(manifest, variant)
    if executable is None:
        raise DistError(
            f"no current {variant} build under {builder.platform_dir}; "
            f"run `utteran native build --variant {variant}` first"
        )
    entry = manifest["backends"][variant]
    requires = tuple(str(item) for item in entry.get("requires", []))
    if requires != _VARIANT_REQUIRES[variant]:
        raise DistError(f"{variant} build records unexpected requires: {list(requires)}")

    payload: dict[str, Path] = {executable.name: executable}
    for candidate in sorted(executable.parent.iterdir()):
        if candidate.is_file() and _SHARED_LIBRARY.fullmatch(candidate.name):
            payload[candidate.name] = candidate
    for source, name in _LICENSE_SOURCES:
        license_path = builder.source_dir / source
        if not license_path.is_file():
            raise DistError(f"license file missing from the whisper.cpp source: {source}")
        payload[f"licenses/{name}"] = license_path
    if len(payload) + 1 > MAX_ENTRIES:
        raise DistError("too many files for one archive")

    files = []
    for name, path in sorted(payload.items()):
        if not _ENTRY_PATTERN.fullmatch(name):
            raise DistError(f"file name not allowed in an archive: {name}")
        size = path.stat().st_size
        if size > MAX_FILE_BYTES:
            raise DistError(f"file too large: {name}")
        files.append({"path": name, "sha256": sha256_file(path), "size": size})

    runtime = [_RUNTIME_NOTES[name] for name in requires]
    if builder.platform.startswith("win-"):
        runtime.append(_WINDOWS_RUNTIME_NOTE)
    dist_manifest: dict[str, Any] = {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "kind": DIST_KIND,
        "platform": builder.platform,
        "whisper_cpp": {
            "tag": WHISPER_CPP_TAG,
            "commit": WHISPER_CPP_COMMIT,
            "patch_level": WHISPER_CPP_PATCH_LEVEL,
            "repository": WHISPER_CPP_REPOSITORY,
        },
        "built_at": manifest.get("built_at"),
        "backends": {
            variant: {
                "executable": executable.name,
                "patch_level": WHISPER_CPP_PATCH_LEVEL,
                "cmake_flags": list(entry.get("cmake_flags", [])),
                "requires": list(requires),
            }
        },
        "files": files,
        "provenance": {
            "build": _cmake_provenance(builder.build_dir(variant)),
            "dependencies": _dependency_versions(requires),
            "runtime_requirements": runtime,
            "ci_run": _ci_run(),
        },
    }

    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / archive_name(builder.platform, variant)
    descriptor, temporary_name = tempfile.mkstemp(dir=out_dir, suffix=".zip.tmp")
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(
                MANIFEST_NAME, json.dumps(dist_manifest, ensure_ascii=False, indent=2) + "\n"
            )
            for name, path in sorted(payload.items()):
                archive.write(path, name)
        temporary.replace(target)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    sidecar = target.with_name(target.name + ".sha256")
    sidecar.write_text(f"{sha256_file(target)}  {target.name}\n", encoding="utf-8")
    return target


def _read_sidecar(archive_path: Path) -> str:
    sidecar = archive_path.with_name(archive_path.name + ".sha256")
    try:
        fields = sidecar.read_text(encoding="utf-8").split()
    except OSError as exc:
        raise DistError(f"no expected SHA-256: pass --sha256 or provide {sidecar.name}") from exc
    if len(fields) != 2 or fields[1] != archive_path.name:
        raise DistError(f"malformed {sidecar.name}")
    return fields[0]


def _validate_manifest(manifest: Any, *, variant: str, platform: str) -> dict[str, dict[str, Any]]:
    """Return the expected entries by path, or raise on any mismatch."""
    if not isinstance(manifest, dict):
        raise DistError("manifest is not an object")
    if manifest.get("kind") != DIST_KIND or manifest.get("schema_version") != (
        MANIFEST_SCHEMA_VERSION
    ):
        raise DistError("not a supported distribution manifest")
    if manifest.get("platform") != platform:
        raise DistError(f"platform mismatch: {manifest.get('platform')!r} != {platform!r}")
    whisper_cpp = manifest.get("whisper_cpp")
    if (
        not isinstance(whisper_cpp, dict)
        or whisper_cpp.get("commit") != WHISPER_CPP_COMMIT
        or whisper_cpp.get("patch_level") != WHISPER_CPP_PATCH_LEVEL
    ):
        raise DistError("whisper.cpp commit/patch level differs from this Utteran version")
    backends = manifest.get("backends")
    if not isinstance(backends, dict) or list(backends) != [variant]:
        raise DistError(f"variant mismatch: archive holds {list(backends or {})}, need {variant}")
    backend = backends[variant]
    if (
        not isinstance(backend, dict)
        or backend.get("patch_level") != WHISPER_CPP_PATCH_LEVEL
        or backend.get("requires") != list(_VARIANT_REQUIRES[variant])
        or backend.get("executable") not in {"whisper-cli", "whisper-cli.exe"}
    ):
        raise DistError(f"{variant} backend entry is inconsistent")
    files = manifest.get("files")
    if not isinstance(files, list) or not files or len(files) + 1 > MAX_ENTRIES:
        raise DistError("manifest file list is missing or too long")
    expected: dict[str, dict[str, Any]] = {}
    seen: set[str] = set()
    total = 0
    for item in files:
        if not isinstance(item, dict):
            raise DistError("malformed file entry")
        path, digest, size = item.get("path"), item.get("sha256"), item.get("size")
        if not isinstance(path, str) or not _ENTRY_PATTERN.fullmatch(path):
            raise DistError(f"file name not allowed: {path!r}")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise DistError(f"malformed sha256 for {path}")
        if not isinstance(size, int) or isinstance(size, bool) or not 0 <= size <= MAX_FILE_BYTES:
            raise DistError(f"size out of range for {path}")
        if path.casefold() in seen or path.casefold() == MANIFEST_NAME:
            raise DistError(f"duplicate file entry: {path}")
        seen.add(path.casefold())
        total += size
        expected[path] = item
    if total > MAX_TOTAL_BYTES:
        raise DistError("archive payload too large")
    if backend["executable"] not in expected:
        raise DistError("executable is not listed in the manifest")
    return expected


def verify(
    archive_path: Path,
    *,
    variant: str,
    platform: str | None = None,
    expected_sha256: str | None = None,
    extract_to: Path | None = None,
) -> dict[str, Any]:
    """Check archive hash, entries and every file hash; optionally extract atomically.

    ``extract_to`` must not exist yet: an install never lands on top of an
    older native tree, and a failed check leaves nothing at that path.
    """
    if variant not in VARIANT_NAMES:
        raise DistError(f"unknown variant: {variant}")
    platform = platform or platform_key()
    expected_archive = (expected_sha256 or _read_sidecar(archive_path)).lower()
    if sha256_file(archive_path) != expected_archive:
        raise DistError("archive SHA-256 mismatch")
    if extract_to is not None and (extract_to.exists() or extract_to.is_symlink()):
        raise DistError(f"extraction target already exists: {extract_to}")

    staging: Path | None = None
    manifest: dict[str, Any]
    try:
        with zipfile.ZipFile(archive_path) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_ENTRIES:
                raise DistError("too many archive entries")
            names = [info.filename for info in infos]
            if len({name.casefold() for name in names}) != len(names):
                raise DistError("duplicate archive entries")
            for info in infos:
                mode = info.external_attr >> 16
                if info.is_dir() or stat.S_ISLNK(mode) or info.flag_bits & 0x1:
                    raise DistError(f"entry type not allowed: {info.filename}")
            manifest_info = next((i for i in infos if i.filename == MANIFEST_NAME), None)
            if manifest_info is None or manifest_info.file_size > MAX_MANIFEST_BYTES:
                raise DistError("manifest.json missing or too large")
            try:
                manifest = json.loads(archive.read(manifest_info).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise DistError("manifest.json is not valid JSON") from exc
            expected = _validate_manifest(manifest, variant=variant, platform=platform)
            if set(names) != set(expected) | {MANIFEST_NAME}:
                raise DistError("archive entries differ from the manifest file list")

            if extract_to is not None:
                extract_to.parent.mkdir(parents=True, exist_ok=True)
                staging = Path(
                    tempfile.mkdtemp(dir=extract_to.parent, prefix=f".{extract_to.name}.partial-")
                )
            for info in infos:
                if info.filename == MANIFEST_NAME:
                    continue
                item = expected[info.filename]
                if info.file_size != item["size"]:
                    raise DistError(f"size mismatch: {info.filename}")
                digest = hashlib.sha256()
                written = 0
                sink = None
                if staging is not None:
                    destination = staging / info.filename
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    sink = destination.open("xb")
                try:
                    with archive.open(info) as stream:
                        while chunk := stream.read(_CHUNK):
                            written += len(chunk)
                            if written > item["size"]:
                                raise DistError(f"size mismatch: {info.filename}")
                            digest.update(chunk)
                            if sink is not None:
                                sink.write(chunk)
                finally:
                    if sink is not None:
                        sink.close()
                if written != item["size"] or digest.hexdigest() != item["sha256"]:
                    raise DistError(f"SHA-256 mismatch: {info.filename}")
            if staging is not None and extract_to is not None:
                (staging / MANIFEST_NAME).write_bytes(archive.read(manifest_info))
                executable = staging / manifest["backends"][variant]["executable"]
                executable.chmod(executable.stat().st_mode | stat.S_IXUSR)
                staging.rename(extract_to)
                staging = None
    except zipfile.BadZipFile as exc:
        raise DistError("not a valid zip archive") from exc
    finally:
        if staging is not None:
            shutil.rmtree(staging, ignore_errors=True)
    return manifest


def smoke(extracted: Path, manifest: Mapping[str, Any], variant: str) -> None:
    """Run ``whisper-cli --help`` from a verified extraction to catch missing DLLs."""
    # Absolute, so a relative --extract-to does not resolve again against cwd.
    extracted = extracted.resolve()
    executable = extracted / manifest["backends"][variant]["executable"]
    env = dict(os.environ)
    if not sys.platform.startswith("win"):
        # Windows searches the executable's folder; POSIX builds carry a build-tree RUNPATH.
        env["LD_LIBRARY_PATH"] = str(extracted)
        env["DYLD_LIBRARY_PATH"] = str(extracted)
    result = subprocess.run(
        [str(executable), "--help"],
        cwd=extracted,
        env=env,
        capture_output=True,
        timeout=60,
        check=False,
    )
    if result.returncode != 0:
        raise DistError(f"smoke run failed with exit code {result.returncode}")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    commands = parser.add_subparsers(dest="command", required=True)
    pack_parser = commands.add_parser("pack", help="package one built variant")
    pack_parser.add_argument("--native-dir", type=Path, required=True)
    pack_parser.add_argument("--variant", choices=VARIANT_NAMES, required=True)
    pack_parser.add_argument("--out", type=Path, required=True)
    verify_parser = commands.add_parser("verify", help="verify (and optionally extract)")
    verify_parser.add_argument("archive", type=Path)
    verify_parser.add_argument("--variant", choices=VARIANT_NAMES, required=True)
    verify_parser.add_argument("--platform", default=None)
    verify_parser.add_argument("--sha256", default=None)
    verify_parser.add_argument("--extract-to", type=Path, default=None)
    verify_parser.add_argument("--smoke", action="store_true", help="needs --extract-to")
    args = parser.parse_args(argv)
    try:
        if args.command == "pack":
            target = pack(args.native_dir, args.variant, args.out)
            print(f"packed: {target.name}")
            return 0
        if args.smoke and args.extract_to is None:
            parser.error("--smoke needs --extract-to")
        manifest = verify(
            args.archive,
            variant=args.variant,
            platform=args.platform,
            expected_sha256=args.sha256,
            extract_to=args.extract_to,
        )
        print(f"verified: {args.archive.name} ({len(manifest['files'])} files)")
        if args.smoke:
            smoke(args.extract_to, manifest, args.variant)
            print("smoke: ok")
        return 0
    except (DistError, OSError, subprocess.TimeoutExpired) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
