"""Verify the outputs of one ``build.ps1`` run without trusting that they exist or are well formed.

Every check adds fixed finding codes instead of stopping at the first problem, so one CI run shows
all failures. The report holds only repository-relative names, sizes, digests and version strings:
no absolute paths, user names, environment values or file contents.
"""

from __future__ import annotations

import ast
import fnmatch
import hashlib
import json
import os
import re
import stat
import struct
import tomllib
import zipfile
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .notices import check_notices
from .source_packages import (
    PackageDeclarationError,
    coverage_gaps,
    package_files,
    wheel_packages,
)

REPORT_SCHEMA = "utteran.windows-package-dryrun.v1"

RELEASE_DIR = "dist/release"
STAGING_INSTALLER = "dist/staging/installer-gui"
STAGING_PORTABLE = "dist/staging/portable-gui"
# PyInstaller writes its dependency analysis to <workpath>/<spec name>/Analysis-00.toc;
# build.ps1 uses --workpath build (installer) and build/portable (portable).
ANALYSIS_TOCS = {
    STAGING_INSTALLER: "build/gui/Analysis-00.toc",
    STAGING_PORTABLE: "build/portable/gui/Analysis-00.toc",
}
MAX_TOC_BYTES = 64 * 1024**2
# build.ps1's dedicated build venv (UV_PROJECT_ENVIRONMENT): the originals of the
# ``[python]`` notices are the license files in its ``*.dist-info`` directories.
BUILD_SITE_PACKAGES = ".venvs/win-gui-build/Lib/site-packages"
CONTENTS_DIR = "_internal"  # PyInstaller 6 default contents directory (gui.spec sets none)
GUI_EXE = "utteran-gui.exe"

PE_MACHINE_X64 = 0x8664
PE_MACHINE_X86 = 0x14C
# Inno Setup 6 builds a 32-bit setup loader even for an x64-only installer
# (ArchitecturesAllowed=x64compatible), so the installer itself may be either.
INSTALLER_MACHINES = frozenset({PE_MACHINE_X86, PE_MACHINE_X64})
VS_FIXEDFILEINFO_SIGNATURE = b"\xbd\x04\xef\xfe"

# The GUI shell must never carry the inference core or a framework runtime. Directory names are
# build.ps1's list plus the other inference runtimes of a profile venv or the native distribution.
FORBIDDEN_DIRS = frozenset(
    {
        "utteran",
        "torch",
        "faster_whisper",
        "pyannote",
        "ctranslate2",
        "openvino",
        "openvino_genai",
        "onnxruntime",
        "whisper",
    }
)
FORBIDDEN_FILE_PATTERNS = (
    "c10*.dll",
    "torch_*.dll",
    "ctranslate2*.dll",
    "onnxruntime*.dll",
    "openvino*.dll",
    "cudnn*.dll",
    "cublas*.dll",
    "cudart*.dll",
    "ggml*.dll",
    "whisper*.dll",
)
# Core Python source is shipped on purpose (setup.ps1 builds the profile venv from it);
# compiled or model binaries under src/ are not.
SOURCE_ROOT_BINARY_SUFFIXES = frozenset(
    {".dll", ".pyd", ".so", ".exe", ".bin", ".onnx", ".pt", ".pth", ".gguf", ".safetensors"}
)

PORTABLE_COPIED_FILES = (
    "pyproject.toml",
    "uv.lock",
    "setup.ps1",
    "run.ps1",
    ".env.example",
    "LICENSE",
    "THIRD_PARTY_NOTICES.md",
)
# #146 P0: the source packages come from pyproject.toml's wheel declaration (source_packages),
# never from a list kept here, so a package added there and forgotten by build.ps1 fails.
PORTABLE_COPIED_DIRS = ("icon",)
PORTABLE_REQUIRED = (
    GUI_EXE,
    *PORTABLE_COPIED_FILES,
    "README.md",
)
MAX_ZIP_UNCOMPRESSED = 2 * 1024**3

REQUIRED_FACTS = (
    "source_commit",
    "source_dirty",
    "python_version",
    "pyinstaller_version",
    "rustc_version",
    "iscc_version",
    "node_version",
)
_SAFE_FACT = re.compile(r"^[0-9A-Za-z .,+=()/:_-]{0,120}$")
_SHA1 = re.compile(r"^[0-9a-f]{40}$")
_SIDECAR = re.compile(r"^([0-9a-f]{64})  ([^\r\n/\\]+)\n$")

NOT_RUN = (
    "installer_install_uninstall",
    "installer_payload_extraction",
    "gui_launch",
    "next_ui_runtime",
    "native_inference",
    "code_signing",
    "smartscreen_sac_wdac",
    "webview2_runtime",
    "real_gpu",
    "setup_profile_download",
)


@dataclass
class Result:
    findings: list[dict[str, str]] = field(default_factory=list)
    data: dict[str, Any] = field(default_factory=dict)

    def fail(self, code: str, subject: str = "") -> None:
        self.findings.append({"code": code, "subject": subject})


@dataclass(frozen=True)
class PeInfo:
    machine: int
    versions: tuple[tuple[tuple[int, int, int, int], tuple[int, int, int, int]], ...]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def crc32_file(path: Path) -> int:
    value = 0
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            value = zlib.crc32(chunk, value)
    return value & 0xFFFFFFFF


def zip_member_sha256(archive: zipfile.ZipFile, info: zipfile.ZipInfo) -> str:
    digest = hashlib.sha256()
    with archive.open(info) as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def zip_tree_mismatches(path: Path, base: Path) -> int | None:
    """How many files differ between a ZIP and the tree it was made from (#145 review P2).

    Each file member is read out and its SHA-256 compared with the staging file's SHA-256
    (size and CRC-32 checks stay in :func:`check_portable_zip`); a file present on one side
    only also counts. ``None`` when the archive cannot be read. Value-free: a count only.
    """
    tree: dict[str, Path] = {}
    for directory, _dirnames, filenames in os.walk(base, followlinks=False):
        for name in filenames:
            local = Path(directory) / name
            tree[local.relative_to(base).as_posix()] = local
    try:
        with zipfile.ZipFile(path) as archive:
            members = {
                info.filename.replace("\\", "/"): info
                for info in archive.infolist()
                if not info.is_dir()
            }
            mismatches = len(set(tree) ^ set(members))
            for name in sorted(set(tree) & set(members)):
                local = tree[name]
                if local.is_symlink() or zip_member_sha256(archive, members[name]) != sha256_file(
                    local
                ):
                    mismatches += 1
    except (OSError, zipfile.BadZipFile, zlib.error, NotImplementedError, RuntimeError):
        return None
    return mismatches


def parse_pe(data: bytes) -> PeInfo:
    """Return the COFF machine and every VS_FIXEDFILEINFO found in the resource section."""
    if len(data) < 0x40 or data[:2] != b"MZ":
        raise ValueError("not an MZ executable")
    (e_lfanew,) = struct.unpack_from("<I", data, 0x3C)
    if e_lfanew + 24 > len(data) or data[e_lfanew : e_lfanew + 4] != b"PE\0\0":
        raise ValueError("missing PE signature")
    machine, section_count = struct.unpack_from("<HH", data, e_lfanew + 4)
    (optional_size,) = struct.unpack_from("<H", data, e_lfanew + 20)
    table = e_lfanew + 24 + optional_size
    versions: list[tuple[tuple[int, int, int, int], tuple[int, int, int, int]]] = []
    for index in range(section_count):
        offset = table + index * 40
        if offset + 40 > len(data):
            raise ValueError("truncated section table")
        name = data[offset : offset + 8].rstrip(b"\0")
        raw_size, raw_pointer = struct.unpack_from("<II", data, offset + 16)
        if name != b".rsrc":
            continue
        resource = data[raw_pointer : raw_pointer + raw_size]
        start = 0
        while (hit := resource.find(VS_FIXEDFILEINFO_SIGNATURE, start)) >= 0:
            start = hit + 4
            if hit % 4 or hit + 24 > len(resource):
                continue
            file_ms, file_ls, prod_ms, prod_ls = struct.unpack_from("<IIII", resource, hit + 8)
            versions.append((_split_version(file_ms, file_ls), _split_version(prod_ms, prod_ls)))
    return PeInfo(machine=machine, versions=tuple(versions))


def _split_version(most: int, least: int) -> tuple[int, int, int, int]:
    return (most >> 16, most & 0xFFFF, least >> 16, least & 0xFFFF)


def project_version(root: Path) -> str:
    data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    return str(data["project"]["version"])


def locked_version(root: Path, package: str) -> str | None:
    data = tomllib.loads((root / "uv.lock").read_text(encoding="utf-8"))
    versions = {str(p.get("version")) for p in data.get("package", []) if p.get("name") == package}
    return versions.pop() if len(versions) == 1 else None


def rust_channel(root: Path) -> str:
    data = tomllib.loads((root / "native" / "rust-toolchain.toml").read_text(encoding="utf-8"))
    return str(data["toolchain"]["channel"])


def inventory(root: Path, base: Path, result: Result) -> dict[str, Path]:
    """Map every regular file below ``base`` to its POSIX path relative to ``base``."""
    files: dict[str, Path] = {}
    for directory, dirnames, filenames in os.walk(base, followlinks=False):
        current = Path(directory)
        for name in sorted(dirnames + filenames):
            path = current / name
            rel = path.relative_to(base).as_posix()
            if path.is_symlink():
                result.fail("staging_symlink", _rel(root, path))
            elif name in filenames:
                files[rel] = path
    return dict(sorted(files.items()))


def manifest_digest(entries: dict[str, tuple[int, str]]) -> str:
    lines = "".join(f"{rel}\t{size}\t{digest}\n" for rel, (size, digest) in sorted(entries.items()))
    return hashlib.sha256(lines.encode("utf-8")).hexdigest()


def inference_runtime_hits(paths: list[str], allow_core_source: bool) -> list[str]:
    hits: list[str] = []
    for rel in paths:
        parts = rel.split("/")
        if allow_core_source and parts[0] == "src":
            if Path(rel).suffix.lower() in SOURCE_ROOT_BINARY_SUFFIXES:
                hits.append(rel)
            continue
        names = [part.lower() for part in parts]
        if any(part in FORBIDDEN_DIRS for part in names[:-1]) or any(
            fnmatch.fnmatchcase(names[-1], pattern) for pattern in FORBIDDEN_FILE_PATTERNS
        ):
            hits.append(rel)
    return hits


def _rel(root: Path, path: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.name


def check_facts(root: Path, facts: dict[str, Any], expected_commit: str, result: Result) -> None:
    recorded: dict[str, Any] = {}
    for key in REQUIRED_FACTS:
        value = facts.get(key)
        if value is None:
            result.fail("toolchain_fact_missing", key)
            continue
        if key == "source_dirty":
            if not isinstance(value, bool):
                result.fail("toolchain_fact_invalid", key)
                continue
        elif not isinstance(value, str) or not _SAFE_FACT.fullmatch(value):
            result.fail("toolchain_fact_invalid", key)
            continue
        recorded[key] = value
    for key in ("iscc_sha256", "iscc_signature_status", "iscc_signer"):
        value = facts.get(key)
        if isinstance(value, str) and _SAFE_FACT.fullmatch(value):
            recorded[key] = value
    result.data["toolchain"] = recorded

    commit = recorded.get("source_commit")
    if not _SHA1.fullmatch(expected_commit):
        result.fail("source_commit_invalid", "expected")
    elif commit != expected_commit:
        result.fail("source_commit_mismatch", "HEAD")
    if recorded.get("source_dirty") is not False:
        result.fail("source_tree_dirty", "worktree")

    python = recorded.get("python_version", "")
    if python and not re.fullmatch(r"3\.(11|12)\.\d+", python):
        result.fail("python_version_unsupported", python)
    locked = locked_version(root, "pyinstaller")
    if locked is None:
        result.fail("pyinstaller_lock_unreadable", "uv.lock")
    elif "pyinstaller_version" in recorded and recorded["pyinstaller_version"] != locked:
        result.fail("pyinstaller_version_mismatch", f"locked {locked}")
    channel = rust_channel(root)
    rustc = recorded.get("rustc_version", "")
    if rustc and not re.match(rf"rustc {re.escape(channel)}( |$)", rustc):
        result.fail("rustc_version_mismatch", f"pinned {channel}")
    iscc = recorded.get("iscc_version", "")
    if iscc and not re.fullmatch(r"6\.\d+\.\d+(\.\d+)?", iscc):
        result.fail("iscc_version_unsupported", iscc)
    node = recorded.get("node_version", "")
    pinned_node = (root / "frontend" / ".nvmrc").read_text(encoding="utf-8").strip()
    if node and node.removeprefix("v") != pinned_node:
        result.fail("node_version_mismatch", f"pinned {pinned_node}")


def check_release(root: Path, version: str, result: Result) -> dict[str, Path]:
    release = root / RELEASE_DIR
    expected = {
        "installer": f"utteran-setup-{version}.exe",
        "portable": f"utteran-portable-{version}.zip",
    }
    found: dict[str, Path] = {}
    if not release.is_dir():
        result.fail("missing_file", RELEASE_DIR)
        return found
    allowed = set(expected.values()) | {f"{name}.sha256" for name in expected.values()}
    for entry in sorted(release.iterdir()):
        if entry.name not in allowed or not entry.is_file() or entry.is_symlink():
            result.fail("release_unexpected_entry", _rel(root, entry))
    artifacts: dict[str, Any] = {}
    for kind, name in expected.items():
        path = release / name
        if not path.is_file():
            result.fail("missing_file", f"{RELEASE_DIR}/{name}")
            continue
        size = path.stat().st_size
        if size == 0:
            result.fail("artifact_empty", f"{RELEASE_DIR}/{name}")
            continue
        digest = sha256_file(path)
        artifacts[kind] = {"name": name, "size": size, "sha256": digest}
        sidecar = release / f"{name}.sha256"
        if not sidecar.is_file():
            result.fail("missing_file", f"{RELEASE_DIR}/{name}.sha256")
        else:
            text = sidecar.read_bytes().decode("utf-8", errors="replace")
            match = _SIDECAR.fullmatch(text)
            if match is None or match.group(2) != name:
                result.fail("sidecar_invalid", f"{RELEASE_DIR}/{name}.sha256")
            elif match.group(1) != digest:
                result.fail("sidecar_digest_mismatch", f"{RELEASE_DIR}/{name}.sha256")
        found[kind] = path
    result.data["artifacts"] = artifacts
    return found


def check_pe(
    root: Path,
    path: Path,
    version: str,
    machines: frozenset[int],
    result: Result,
    *,
    require_version: bool = True,
) -> dict[str, Any]:
    subject = _rel(root, path)
    try:
        info = parse_pe(path.read_bytes())
    except (OSError, ValueError, struct.error):
        result.fail("pe_unreadable", subject)
        return {}
    summary: dict[str, Any] = {"machine": f"0x{info.machine:04x}"}
    if info.machine not in machines:
        result.fail("wrong_platform", subject)
    if require_version:
        wanted = (*(int(part) for part in version.split(".")), 0)
        if not info.versions:
            result.fail("pe_version_missing", subject)
        elif any(pair != (wanted, wanted) for pair in info.versions):
            result.fail("version_mismatch", subject)
        if info.versions:
            file_version, product_version = info.versions[0]
            summary["file_version"] = ".".join(map(str, file_version))
            summary["product_version"] = ".".join(map(str, product_version))
    return summary


def check_bundle(
    root: Path, base_rel: str, version: str, portable: bool, result: Result
) -> dict[str, Path]:
    base = root / base_rel
    if not base.is_dir():
        result.fail("missing_file", base_rel)
        return {}
    files = inventory(root, base, result)
    entries = {rel: (path.stat().st_size, sha256_file(path)) for rel, path in files.items()}
    contents = f"{CONTENTS_DIR}/utteran_gui"
    next_ui = [rel for rel in files if rel.startswith(f"{contents}/web-next/")]
    native = [
        rel
        for rel in files
        if Path(rel).name.startswith("utteran_native_fs") and rel.endswith(".pyd")
    ]
    summary: dict[str, Any] = {
        "files": len(entries),
        "bytes": sum(size for size, _ in entries.values()),
        "manifest_sha256": manifest_digest(entries),
        "next_ui_files": len(next_ui),
        "native_module": native,
    }
    if GUI_EXE not in files:
        result.fail("missing_file", f"{base_rel}/{GUI_EXE}")
    else:
        summary["exe"] = check_pe(
            root, files[GUI_EXE], version, frozenset({PE_MACHINE_X64}), result
        )
    if f"{contents}/web/index.html" not in files:
        result.fail("legacy_ui_missing", f"{base_rel}/{contents}/web/index.html")
    if f"{contents}/web-next/index.html" not in files or not any(
        rel.startswith(f"{contents}/web-next/assets/") and rel.endswith(".js") for rel in next_ui
    ):
        result.fail("next_ui_missing", f"{base_rel}/{contents}/web-next")
    if not any(rel.startswith(f"{CONTENTS_DIR}/utteran-{version}.dist-info/") for rel in files):
        result.fail("version_metadata_missing", f"{base_rel}/{CONTENTS_DIR}")
    if len(native) != 1:
        result.fail("native_module_missing", f"{base_rel}/{CONTENTS_DIR}")
    else:
        summary["native_pe"] = check_pe(
            root,
            files[native[0]],
            version,
            frozenset({PE_MACHINE_X64}),
            result,
            require_version=False,
        )
    for hit in inference_runtime_hits(list(files), allow_core_source=portable):
        result.fail("forbidden_runtime", f"{base_rel}/{hit}")
    if portable:
        for rel in files:
            if "/__pycache__/" in f"/{rel}" or rel.endswith(".pyc"):
                result.fail("bytecode_in_payload", f"{base_rel}/{rel}")
    summary["analysis"] = check_analysis(root, base_rel, result)
    result.data.setdefault("staging", {})[base_rel] = summary
    return files


def _toc_entries(node: object, out: list[tuple[str, str]]) -> None:
    if isinstance(node, (list, tuple)):
        if len(node) == 3 and all(isinstance(item, str) for item in node) and node[2].isupper():
            out.append((node[0], node[2]))
            return
        for item in node:
            _toc_entries(item, out)


def check_analysis(root: Path, bundle_rel: str, result: Result) -> dict[str, Any]:
    """Read PyInstaller's own analysis: no inference module, GUI and native module collected."""
    rel = ANALYSIS_TOCS[bundle_rel]
    path = root / rel
    entries: list[tuple[str, str]] = []
    try:
        if path.stat().st_size > MAX_TOC_BYTES:
            raise ValueError("analysis too large")
        _toc_entries(ast.literal_eval(path.read_text(encoding="utf-8")), entries)
    except (OSError, ValueError, SyntaxError, MemoryError, RecursionError):
        result.fail("pyinstaller_analysis_unreadable", rel)
        return {}
    modules = {name for name, kind in entries if kind == "PYMODULE"}
    extensions = {name for name, kind in entries if kind == "EXTENSION"}
    if not modules:
        result.fail("pyinstaller_analysis_unreadable", rel)
        return {}
    for name in sorted(modules):
        if name.split(".")[0] in FORBIDDEN_DIRS:
            result.fail("forbidden_module_analyzed", f"{rel}:{name}")
    if "utteran_gui" not in modules:
        result.fail("gui_module_not_analyzed", rel)
    if not any(
        Path(name.replace("\\", "/")).name.startswith("utteran_native_fs") for name in extensions
    ):
        result.fail("native_module_not_analyzed", rel)
    return {"modules": len(modules), "extensions": len(extensions)}


def _zip_name_unsafe(raw: str, info: zipfile.ZipInfo) -> bool:
    name = raw[:-1] if raw.endswith("/") else raw
    parts = name.split("/")
    return (
        not name
        or "\\" in raw
        or raw.startswith("/")
        or re.match(r"^[A-Za-z]:", raw) is not None
        or any(part in ("", ".", "..") for part in parts)
        or bool(info.flag_bits & 0x1)
        or stat.S_ISLNK(info.external_attr >> 16)
    )


def check_portable_zip(
    root: Path, path: Path, staging: dict[str, Path], result: Result
) -> dict[str, Any]:
    subject = _rel(root, path)
    try:
        archive = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile):
        result.fail("zip_unreadable", subject)
        return {}
    with archive:
        infos = archive.infolist()
        seen: set[str] = set()
        entries: dict[str, zipfile.ZipInfo] = {}
        unsafe = 0
        backslash = 0
        for info in infos:
            raw = info.orig_filename
            name = raw.replace("\\", "/")
            if _zip_name_unsafe(name, info):
                unsafe += 1
                result.fail("zip_unsafe_entry", f"{subject}:{name[:120]}")
                continue
            if name != raw:
                # Windows PowerShell 5.1 Compress-Archive writes "\" separators. Such an
                # archive is a FAIL, but the remaining checks still run on the "/" form so
                # one report shows every other difference too.
                backslash += 1
            if name in seen:
                result.fail("zip_duplicate_entry", f"{subject}:{name[:120]}")
                continue
            seen.add(name)
            if not name.endswith("/"):
                entries[name] = info
        if backslash:
            result.fail("zip_backslash_separator", f"{subject}:{backslash}")
        total = sum(info.file_size for info in infos)
        summary: dict[str, Any] = {
            "entries": len(infos),
            "files": len(entries),
            "bytes": total,
            "backslash_entries": backslash,
        }
        if total > MAX_ZIP_UNCOMPRESSED:
            result.fail("zip_too_large", subject)
            return summary
        if unsafe:
            return summary
        try:
            bad = archive.testzip()
        except (OSError, zipfile.BadZipFile, zlib.error, NotImplementedError):
            bad = subject
        if bad is not None:
            result.fail("zip_corrupt", subject)
            return summary
        packages = _declared_packages(root, result)
        required = (*PORTABLE_REQUIRED, *(f"{package}/__init__.py" for package in packages))
        for name in required:
            if name not in entries:
                result.fail("zip_missing_entry", f"{subject}:{name}")
        if not any(name.startswith(f"{CONTENTS_DIR}/") for name in entries):
            result.fail("zip_missing_entry", f"{subject}:{CONTENTS_DIR}/")
        if staging:
            for name in sorted(set(staging) ^ set(entries)):
                result.fail("zip_inventory_mismatch", f"{subject}:{name}")
            sha_mismatches = 0
            for name in sorted(set(staging) & set(entries)):
                info = entries[name]
                local = staging[name]
                if info.file_size != local.stat().st_size or crc32_file(local) != info.CRC:
                    result.fail("zip_content_mismatch", f"{subject}:{name}")
                # #145 review P2: the read-out bytes themselves, not only size and CRC-32.
                if zip_member_sha256(archive, info) != sha256_file(local):
                    sha_mismatches += 1
            if sha_mismatches:
                result.fail("zip_sha256_mismatch", f"{subject}:{sha_mismatches}")
            summary["sha256_matched"] = len(set(staging) & set(entries)) - sha_mismatches
        expected_sources: dict[str, Path] = {name: root / name for name in PORTABLE_COPIED_FILES}
        expected_sources["README.md"] = root / "packaging" / "README.portable.md"
        for directory in (*PORTABLE_COPIED_DIRS, *packages):
            source = root / directory
            if not source.is_dir():
                result.fail("missing_file", directory)
                continue
            for rel, local in inventory(root, source, result).items():
                if "/__pycache__/" in f"/{rel}" or rel.endswith(".pyc"):
                    continue
                expected_sources[f"{directory}/{rel}"] = local
        absent, _missing = coverage_gaps(package_files(root, packages), packages, set(entries))
        for package in absent:
            result.fail("zip_source_package_missing", f"{subject}:{package}")
        for name, local in sorted(expected_sources.items()):
            if name not in entries:
                if name not in required and not any(name.startswith(f"{p}/") for p in absent):
                    result.fail("zip_missing_entry", f"{subject}:{name}")
                continue
            if not local.is_file() or archive.read(entries[name]) != local.read_bytes():
                result.fail("zip_source_mismatch", f"{subject}:{name}")
        summary["source_files"] = len(expected_sources)
        return summary


_ISS_FILE_LINE = re.compile(r'^Source:\s*"(?P<source>[^"]+)";(?P<rest>.*)$')


def installer_payload(root: Path, text: str) -> tuple[dict[str, Path], list[tuple[str, str]], int]:
    """What Inno Setup compiles into the installer, from ``installer.iss`` [Files].

    Returns ``{installed relative path: source file}``, problems as (code, subject) and the
    number of rules. Only the rule forms used by ``installer.iss`` are understood; a source
    that does not exist (without ``skipifsourcedoesntexist``) is a problem, never skipped.
    """
    section = re.search(r"^\[Files\]\s*$(.*?)^\[", text, re.M | re.S)
    payload: dict[str, Path] = {}
    problems: list[tuple[str, str]] = []
    rules = 0
    for line in (section.group(1) if section else "").splitlines():
        match = _ISS_FILE_LINE.match(line.strip())
        if match is None:
            continue
        rules += 1
        rest = match.group("rest")
        flags_match = re.search(r"Flags:\s*([^;]+)", rest)
        flags = set(flags_match.group(1).split()) if flags_match else set()
        excludes_match = re.search(r'Excludes:\s*"([^"]*)"', rest)
        excludes = [p.strip() for p in excludes_match.group(1).split(",")] if excludes_match else []
        dest_match = re.search(r'DestDir:\s*"([^"]*)"', rest)
        dest = (dest_match.group(1) if dest_match else "").replace("\\", "/")
        if dest != "{app}" and not dest.startswith("{app}/"):
            problems.append(("iss_rule_mismatch", "DestDir"))
            continue
        dest_prefix = dest[len("{app}") :].strip("/")
        source = (
            match.group("source")
            .replace("{#GuiDistDir}", STAGING_INSTALLER)
            .replace("{#RepoRoot}\\", "")
            .replace("\\", "/")
        )
        if source.endswith("/*"):
            base = root / source[:-2]
            if not base.is_dir():
                problems.append(("iss_source_missing", source))
                continue
            pattern = "**/*" if "recursesubdirs" in flags else "*"
            for path in sorted(base.glob(pattern)):
                rel_parts = path.relative_to(base).parts
                if not path.is_file() or any(
                    fnmatch.fnmatchcase(part, ex) for part in rel_parts for ex in excludes
                ):
                    continue
                payload["/".join(filter(None, (dest_prefix, *rel_parts)))] = path
        else:
            path = root / source
            if path.is_file():
                payload["/".join(filter(None, (dest_prefix, path.name)))] = path
            elif "skipifsourcedoesntexist" not in flags:
                problems.append(("iss_source_missing", source))
    return payload, problems, rules


def _declared_packages(root: Path, result: Result) -> tuple[str, ...]:
    try:
        return wheel_packages(root)
    except PackageDeclarationError as exc:
        result.fail(str(exc), "pyproject.toml")
        return ()


def check_package_payload(root: Path, payload: dict[str, Path], result: Result) -> int:
    """#146 P0: [Files] carries every file of every declared package, from that very file."""
    packages = _declared_packages(root, result)
    expected = package_files(root, packages)
    absent, missing = coverage_gaps(expected, packages, set(payload))
    for package in absent:
        result.fail("iss_source_package_missing", package)
    for name in missing:
        result.fail("iss_source_file_missing", name)
    for name, source in expected.items():
        if name in payload and payload[name].resolve() != source.resolve():
            result.fail("iss_source_file_mismatch", name)
    return len(packages)


def check_installer_script(root: Path, version: str, result: Result) -> dict[str, Any]:
    script = root / "packaging" / "installer.iss"
    subject = "packaging/installer.iss"
    try:
        text = script.read_text(encoding="utf-8-sig")
    except OSError:
        result.fail("missing_file", subject)
        return {}
    gui_define = re.search(r'^#define GuiDistDir SourcePath \+ "([^"]+)"\s*$', text, re.M)
    if gui_define is None or gui_define.group(1).replace("\\", "/") != f"../{STAGING_INSTALLER}":
        result.fail("iss_rule_mismatch", "GuiDistDir")
    for key, wanted in (
        ("OutputDir", r"{#RepoRoot}\dist\release"),
        ("OutputBaseFilename", "utteran-setup-{#MyAppVersion}"),
        ("ArchitecturesAllowed", "x64compatible"),
        ("VersionInfoVersion", "{#MyAppVersion}"),
    ):
        match = re.search(rf"^{key}=(.*)$", text, re.M)
        if match is None or match.group(1).strip() != wanted:
            result.fail("iss_rule_mismatch", key)
    if re.search(r"^\[Run\]", text, re.M | re.I):
        result.fail("iss_rule_mismatch", "[Run]")
    payload, problems, rules = installer_payload(root, text)
    for code, subject in problems:
        result.fail(code, subject)
    if rules == 0:
        result.fail("iss_rule_mismatch", "[Files]")
    source_packages = check_package_payload(root, payload, result)
    payload_files = len(payload)
    payload_bytes = sum(path.stat().st_size for path in payload.values())
    return {
        "file_rules": rules,
        "payload_files": payload_files,
        "payload_bytes": payload_bytes,
        "source_packages": source_packages,
    }


def verify(
    root: Path, facts: dict[str, Any], expected_commit: str, *, notices: bool = False
) -> dict[str, Any]:
    result = Result()
    try:
        version = project_version(root)
    except (OSError, KeyError, tomllib.TOMLDecodeError):
        result.fail("version_unreadable", "pyproject.toml")
        version = "0.0.0"
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        result.fail("version_invalid", "pyproject.toml")
        version = "0.0.0"
    result.data["version"] = version
    check_facts(root, facts, expected_commit, result)
    artifacts = check_release(root, version, result)
    if "installer" in artifacts:
        result.data["artifacts"]["installer"]["pe"] = check_pe(
            root, artifacts["installer"], version, INSTALLER_MACHINES, result
        )
    check_bundle(root, STAGING_INSTALLER, version, portable=False, result=result)
    portable_files = check_bundle(root, STAGING_PORTABLE, version, portable=True, result=result)
    if "portable" in artifacts:
        result.data["artifacts"]["portable"]["zip"] = check_portable_zip(
            root, artifacts["portable"], portable_files, result
        )
    result.data["installer_script"] = check_installer_script(root, version, result)
    if notices:
        # Sprint 2: the notice folder of both real staging trees (the portable ZIP is
        # compared file by file with its staging above, so it carries the same folder).
        site = root / BUILD_SITE_PACKAGES
        for base_rel in (STAGING_INSTALLER, STAGING_PORTABLE):
            staging = result.data.setdefault("staging", {}).setdefault(base_rel, {})
            staging["notices"] = check_notices(
                root, base_rel, site if site.is_dir() else None, result
            )
    report = {
        "schema": REPORT_SCHEMA,
        "status": "FAIL" if result.findings else "PASS",
        "expected_commit": expected_commit if _SHA1.fullmatch(expected_commit) else "",
        **result.data,
        "findings": result.findings,
        "not_run": list(NOT_RUN),
    }
    _assert_value_free(report, root)
    return report


def _assert_value_free(report: dict[str, Any], root: Path) -> None:
    text = json.dumps(report, ensure_ascii=False)
    for needle in {str(root), str(root.resolve()), root.as_posix(), root.resolve().as_posix()}:
        if len(needle) > 3 and needle in text:
            raise RuntimeError("report would contain the build root path")
    if re.search(r"[A-Za-z]:\\\\", text):
        raise RuntimeError("report would contain an absolute Windows path")


def summary_markdown(report: dict[str, Any]) -> str:
    lines = [
        f"### Windows package dry run: {report['status']}",
        "",
        f"- version: `{report.get('version', '')}`, commit: `{report.get('expected_commit', '')}`",
    ]
    for kind, info in report.get("artifacts", {}).items():
        lines.append(f"- {kind}: `{info['name']}` {info['size']} bytes, sha256 `{info['sha256']}`")
    for name, info in report.get("staging", {}).items():
        if "files" in info:
            lines.append(
                f"- staging `{name}`: {info['files']} files, {info['bytes']} bytes, "
                f"next-ui files {info['next_ui_files']}, manifest `{info['manifest_sha256']}`"
            )
        notice = info.get("notices")
        if notice:
            lines.append(
                f"- notices `{name}`: index {notice['index_files']} / bundle "
                f"{notice['bundle_files']} files, reviewed originals "
                f"{notice['manifest_originals_matched']}, python originals "
                f"{notice['python_originals_matched']} of {notice['python_distributions']} "
                f"distributions, groups {', '.join(notice['groups']) or '-'}, "
                f"VC++ runtime files {notice['vc_runtime_files']}"
            )
    codes: dict[str, int] = {}
    for finding in report.get("findings", []):
        codes[finding["code"]] = codes.get(finding["code"], 0) + 1
    lines.append(
        "- findings: " + (", ".join(f"`{c}` x{n}" for c, n in sorted(codes.items())) or "none")
    )
    lines.append("- NOT_RUN: " + ", ".join(report.get("not_run", [])))
    return "\n".join(lines) + "\n"
