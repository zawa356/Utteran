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
import importlib.metadata
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from utteran.native import (
    DIST_CMAKE_FLAGS,
    DIST_CPU_BASELINE,
    MANIFEST_SCHEMA_VERSION,
    VARIANT_NAMES,
    WHISPER_CPP_COMMIT,
    WHISPER_CPP_PATCH_LEVEL,
    WHISPER_CPP_REPOSITORY,
    WHISPER_CPP_TAG,
    NativeBuilder,
    resolve_runtime_library_dirs,
)
from utteran.native_dist import (
    DIST_KIND,
    MANIFEST_NAME,
    MAX_ENTRIES,
    MAX_FILE_BYTES,
    VARIANT_REQUIRES,
    DistError,
    archive_name,
    entry_name_allowed,
    native_build_id,
    sha256_file,
    verify,
)

__all__ = ["DistError", "check_dependencies", "pack", "smoke", "verify"]

# Windows DLLs sit beside whisper-cli. POSIX builds keep the SONAME-named copy
# (libggml.so.0) only; Linux/macOS archives are a mechanism check, not a target.
_SHARED_LIBRARY = re.compile(r".+\.(?:dll|dylib|so\.\d+)", re.IGNORECASE)
# whisper.cpp's top-level MIT LICENSE also covers the vendored ggml.
_LICENSE_SOURCES = (("LICENSE", "whisper.cpp-LICENSE"),)
# Notices for code compiled into the binaries that the upstream LICENSE does not
# cover (Utteran patch, YaRN snippet, Vulkan/OpenVINO headers), from this repo.
_REPO_ROOT = Path(__file__).resolve().parent.parent
_NOTICES_DIR = _REPO_ROOT / "tools" / "native_licenses"
_REPO_LICENSE_SOURCES = (
    (_REPO_ROOT / "LICENSE", "utteran-LICENSE"),
    (_NOTICES_DIR / "THIRD-PARTY-NOTICES.txt", "THIRD-PARTY-NOTICES.txt"),
    (_NOTICES_DIR / "Apache-2.0.txt", "Apache-2.0.txt"),
)
# Not bundled: the user's driver/runtime provides them and they are checked separately.
_RUNTIME_NOTES: Mapping[str, str] = {
    "openvino": "OpenVINO runtime DLLs come from the active profile venv (not bundled).",
    "vulkan": "Vulkan loader (vulkan-1) comes from the GPU driver (not bundled).",
}
_WINDOWS_RUNTIME_NOTE = "Microsoft Visual C++ runtime incl. vcomp140 (not bundled)."
# Imports a bundled PE may leave to the OS / runtime prerequisites (case-insensitive).
_SYSTEM_IMPORTS = re.compile(
    r"(?:api-ms-win-.*|ext-ms-.*|kernel32|kernelbase|user32|advapi32|shell32|ole32|oleaut32|"
    r"ws2_32|bcrypt|ntdll|shlwapi|gdi32|winmm|dbghelp|psapi|setupapi|cfgmgr32|version|"
    r"msvcp140(?:_\w+)?|vcruntime140(?:_\d)?|vcomp140|ucrtbase)\.dll",
    re.IGNORECASE,
)
_RUNTIME_IMPORTS: Mapping[str, re.Pattern[str]] = {
    "vulkan": re.compile(r"vulkan-1\.dll", re.IGNORECASE),
    "openvino": re.compile(r"openvino(?:_\w+)?\.dll|tbb\w*\.dll", re.IGNORECASE),
}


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
    if "vulkan" in requires:
        # The LunarG SDK root ends in its version (e.g. C:/VulkanSDK/1.4.341.1); only that is kept.
        sdk = os.environ.get("VULKAN_SDK")
        versions["vulkan_sdk"] = Path(sdk).name if sdk else "unknown"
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
    flags = [str(flag) for flag in entry.get("cmake_flags", [])]
    if not set(DIST_CMAKE_FLAGS) <= set(flags):
        raise DistError(
            f"{variant} was not built for distribution (host-specific CPU flags); "
            f"run `utteran native build --variant {variant} --distribution --force`"
        )
    requires = tuple(str(item) for item in entry.get("requires", []))
    if requires != VARIANT_REQUIRES[variant]:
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
    for license_path, name in _REPO_LICENSE_SOURCES:
        if not license_path.is_file():
            raise DistError(f"license notice missing from the repository: {name}")
        payload[f"licenses/{name}"] = license_path
    if len(payload) + 1 > MAX_ENTRIES:
        raise DistError("too many files for one archive")

    files = []
    for name, path in sorted(payload.items()):
        if not entry_name_allowed(name):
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
        "distribution": {"build_id": native_build_id(), "cpu_baseline": DIST_CPU_BASELINE},
        "backends": {
            variant: {
                "executable": executable.name,
                "patch_level": WHISPER_CPP_PATCH_LEVEL,
                "cmake_flags": flags,
                "requires": list(requires),
            }
        },
        "files": files,
        "provenance": {
            "build": _cmake_provenance(builder.build_dir(variant)),
            "dependencies": _dependency_versions(requires),
            "runtime_requirements": runtime,
            "ci_run": _ci_run(),
            # Build recipe only; compatibility is decided by build_id, not the app version.
            "utteran_source_commit": os.environ.get("GITHUB_SHA"),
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


def pe_imports(path: Path) -> set[str]:
    """DLL names a PE32+ file imports (normal and delay-load), read from its headers."""
    data = path.read_bytes()

    def u16(offset: int) -> int:
        return int.from_bytes(data[offset : offset + 2], "little")

    def u32(offset: int) -> int:
        return int.from_bytes(data[offset : offset + 4], "little")

    if data[:2] != b"MZ":
        raise DistError(f"not a PE file: {path.name}")
    header = u32(0x3C)
    if data[header : header + 4] != b"PE\0\0":
        raise DistError(f"not a PE file: {path.name}")
    sections, optional_size = u16(header + 6), u16(header + 20)
    optional = header + 24
    if u16(optional) != 0x20B:
        raise DistError(f"not a 64-bit PE file: {path.name}")
    directories = optional + 112
    table = optional + optional_size
    spans = [
        (u32(entry + 12), max(u32(entry + 8), u32(entry + 16)), u32(entry + 20))
        for entry in (table + 40 * index for index in range(sections))
    ]

    def offset(rva: int) -> int:
        for start, size, raw in spans:
            if start <= rva < start + size:
                return raw + rva - start
        raise DistError(f"malformed import table: {path.name}")

    def name(rva: int) -> str:
        start = offset(rva)
        return data[start : data.index(b"\0", start)].decode("ascii")

    found: set[str] = set()
    for index, size, name_field in ((1, 20, 12), (13, 32, 4)):
        rva = u32(directories + 8 * index)
        if not rva:
            continue
        cursor = offset(rva)
        while any(data[cursor : cursor + size]):
            found.add(name(u32(cursor + name_field)))
            cursor += size
    return found


def check_dependencies(extracted: Path, manifest: Mapping[str, Any], variant: str) -> list[str]:
    """Every bundled PE import resolves to the bundle, the OS, or a declared runtime.

    Returns the sorted external DLLs (for the CI log). POSIX archives are skipped.
    """
    if not str(manifest.get("platform", "")).startswith("win-"):
        return []
    files = [str(item["path"]) for item in manifest["files"]]
    binaries = [name for name in files if name.lower().endswith((".exe", ".dll"))]
    if not binaries:
        return []
    bundled = {name.lower() for name in files}
    allowed = [_SYSTEM_IMPORTS] + [_RUNTIME_IMPORTS[r] for r in VARIANT_REQUIRES[variant]]
    external: set[str] = set()
    for binary in binaries:
        for imported in pe_imports(extracted / binary):
            if imported.lower() in bundled:
                continue
            if not any(pattern.fullmatch(imported) for pattern in allowed):
                raise DistError(f"{binary} imports an undeclared DLL: {imported}")
            external.add(imported.lower())
    return sorted(external)


def _clean_env(extracted: Path, variant: str, runtime_dirs: Sequence[Path]) -> dict[str, str]:
    """No developer PATH: only the OS, the variant's declared runtime dirs and the bundle."""
    env = dict(os.environ)
    dirs = [*runtime_dirs, *resolve_runtime_library_dirs(variant)]
    if sys.platform.startswith("win"):
        system_root = os.environ.get("SYSTEMROOT", r"C:\Windows")
        env["PATH"] = os.pathsep.join(
            [str(path) for path in dirs] + [rf"{system_root}\System32", system_root]
        )
    else:
        # Windows searches the executable's folder; POSIX builds carry a build-tree RUNPATH.
        env["PATH"] = os.pathsep.join(["/usr/bin", "/bin"])
        library_path = os.pathsep.join([str(extracted), *map(str, dirs)])
        env["LD_LIBRARY_PATH"] = library_path
        env["DYLD_LIBRARY_PATH"] = library_path
    return env


def smoke(
    extracted: Path,
    manifest: Mapping[str, Any],
    variant: str,
    *,
    runtime_dirs: Sequence[Path] = (),
    model: Path | None = None,
    audio: Path | None = None,
) -> None:
    """Start ``whisper-cli`` from a verified extraction under a clean PATH.

    ``--help`` catches missing DLLs. With ``model`` and ``audio`` it also runs one
    short real transcription to JSON (CPU only in CI: no GPU result is claimed).
    """
    # Absolute, so a relative --extract-to does not resolve again against cwd.
    extracted = extracted.resolve()
    executable = extracted / manifest["backends"][variant]["executable"]
    env = _clean_env(extracted, variant, runtime_dirs)
    commands: list[list[str]] = [[str(executable), "--help"]]
    output = Path(tempfile.mkdtemp(prefix="utteran-native-smoke-")) / "result"
    if model is not None and audio is not None:
        commands.append(
            [str(executable), "-m", str(model.resolve()), "-f", str(audio.resolve()),
             "-l", "ja", "-t", "2", "-oj", "-of", str(output)]
        )  # fmt: skip
    for command in commands:
        result = subprocess.run(
            command, cwd=extracted, env=env, capture_output=True, timeout=600, check=False
        )
        if result.returncode != 0:
            tail = result.stderr.decode("utf-8", errors="replace")[-2000:]
            raise DistError(f"smoke run failed with exit code {result.returncode}: {tail}")
    if len(commands) > 1:
        try:
            json.loads(output.with_suffix(".json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise DistError("smoke transcription wrote no JSON result") from exc
        shutil.rmtree(output.parent, ignore_errors=True)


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
    verify_parser.add_argument(
        "--smoke", action="store_true", help="needs --extract-to; also checks PE imports"
    )
    verify_parser.add_argument(
        "--runtime-dir", type=Path, action="append", default=[],
        help="declared runtime DLL folder for the clean-PATH smoke (e.g. the Vulkan loader)",
    )  # fmt: skip
    verify_parser.add_argument("--model", type=Path, default=None, help="smoke transcription")
    verify_parser.add_argument("--audio", type=Path, default=None, help="smoke transcription")
    args = parser.parse_args(argv)
    try:
        if args.command == "pack":
            target = pack(args.native_dir, args.variant, args.out)
            print(f"packed: {target.name}")
            return 0
        if args.smoke and args.extract_to is None:
            parser.error("--smoke needs --extract-to")
        if (args.model is None) != (args.audio is None):
            parser.error("--model and --audio go together")
        manifest = verify(
            args.archive,
            variant=args.variant,
            platform=args.platform,
            expected_sha256=args.sha256,
            extract_to=args.extract_to,
        )
        print(f"verified: {args.archive.name} ({len(manifest['files'])} files)")
        if args.smoke:
            external = check_dependencies(args.extract_to, manifest, args.variant)
            print(f"dependencies: ok (external: {', '.join(external) or '-'})")
            smoke(
                args.extract_to,
                manifest,
                args.variant,
                runtime_dirs=args.runtime_dir,
                model=args.model,
                audio=args.audio,
            )
            print("smoke: ok" + (" (transcription)" if args.model else ""))
        return 0
    except (DistError, OSError, subprocess.TimeoutExpired) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
