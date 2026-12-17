"""Verify and install prebuilt whisper.cpp archives (#8 H7).

``verify`` checks one archive against a digest the caller trusts and can extract
it atomically. ``install_prebuilt`` is the Setup path: fetch the asset pinned in
``utteran_contracts.native_catalog`` -> verify hash/manifest/compatibility ->
extract into a new staging folder -> swap it into the ``NativeBuilder`` layout
and record it in the existing local manifest, so ``worker_executable`` and the
capability smoke/readiness use it unchanged. It never builds and never falls back
to another variant; anything it cannot verify is refused and the previous working
tree is kept. Packing lives in ``tools/native_dist.py`` (developer/CI only).
"""

from __future__ import annotations

import functools
import hashlib
import importlib.metadata
import json
import re
import shutil
import stat
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import IO, Any

from utteran.native import (
    DIST_CPU_BASELINE,
    MANIFEST_SCHEMA_VERSION,
    VARIANT_NAMES,
    WHISPER_CPP_COMMIT,
    WHISPER_CPP_PATCH_LEVEL,
    WHISPER_CPP_TAG,
    NativeBuilder,
    NativeBuildError,
    _now,
    distribution_tree_intact,
    platform_key,
)
from utteran_contracts.native_catalog import NATIVE_BUILD_ID_PREFIX, NativeAsset

DIST_KIND = "utteran-native-dist"
MANIFEST_NAME = "manifest.json"
MAX_ENTRIES = 256
MAX_FILE_BYTES = 512 * 1024 * 1024
MAX_TOTAL_BYTES = 2 * 1024 * 1024 * 1024
MAX_MANIFEST_BYTES = 1024 * 1024
_CHUNK = 1024 * 1024
# Mirrors the `requires` NativeBuilder.build_all records per variant.
VARIANT_REQUIRES: Mapping[str, tuple[str, ...]] = {
    "cpu": (),
    "openvino": ("openvino",),
    "vulkan": ("vulkan",),
    "openvino_vulkan": ("openvino", "vulkan"),
}
_ALLOWED_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._-")
_RESERVED = frozenset(
    {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    | {f"{prefix}{n}" for prefix in ("COM", "LPT") for n in range(1, 10)}
)


_HEX64 = re.compile(r"[0-9a-f]{64}")


class DistError(NativeBuildError):
    """A distribution archive could not be produced, verified or installed."""


def native_build_id() -> str:
    """Identity of the native build itself, independent of the Utteran version."""
    return (
        f"{NATIVE_BUILD_ID_PREFIX}-{WHISPER_CPP_TAG}-{WHISPER_CPP_COMMIT[:12]}"
        f"+{WHISPER_CPP_PATCH_LEVEL}+{DIST_CPU_BASELINE}"
    )


def archive_name(platform: str, variant: str) -> str:
    return f"utteran-whisper-cpp-{WHISPER_CPP_TAG}-{platform}-{variant}.zip"


def entry_name_allowed(name: str) -> bool:
    """Flat payload plus ``licenses/``; no traversal, drives, ADS, Windows device names."""
    parts = name.split("/")
    if len(parts) == 2 and parts[0] == "licenses":
        parts = parts[1:]
    if len(parts) != 1:
        return False
    part = parts[0]
    return (
        0 < len(part) <= 128
        and set(part) <= _ALLOWED_CHARS
        and part[0].isalnum()
        and not part.endswith(".")
        and part.split(".", 1)[0].upper() not in _RESERVED
    )


def sha256_file(path: Path) -> str:
    with path.open("rb") as stream:
        return _sha256_stream(stream)


def _sha256_stream(stream: IO[bytes]) -> str:
    digest = hashlib.sha256()
    while chunk := stream.read(_CHUNK):
        digest.update(chunk)
    return digest.hexdigest()


def _read_sidecar(archive_path: Path) -> str:
    sidecar = archive_path.with_name(archive_path.name + ".sha256")
    try:
        fields = sidecar.read_text(encoding="utf-8").split()
    except OSError as exc:
        raise DistError(f"no expected SHA-256: pass --sha256 or provide {sidecar.name}") from exc
    if len(fields) != 2 or fields[1] != archive_path.name:
        raise DistError(f"malformed {sidecar.name}")
    return fields[0]


def validate_manifest(manifest: Any, *, variant: str, platform: str) -> dict[str, dict[str, Any]]:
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
        or whisper_cpp.get("tag") != WHISPER_CPP_TAG
        or whisper_cpp.get("commit") != WHISPER_CPP_COMMIT
        or whisper_cpp.get("patch_level") != WHISPER_CPP_PATCH_LEVEL
    ):
        raise DistError("whisper.cpp commit/patch level differs from this Utteran version")
    distribution = manifest.get("distribution")
    if not isinstance(distribution, dict) or distribution.get("build_id") != native_build_id():
        raise DistError("native build id differs from this Utteran version")
    backends = manifest.get("backends")
    if not isinstance(backends, dict) or list(backends) != [variant]:
        raise DistError(f"variant mismatch: archive holds {list(backends or {})}, need {variant}")
    backend = backends[variant]
    if (
        not isinstance(backend, dict)
        or backend.get("patch_level") != WHISPER_CPP_PATCH_LEVEL
        or backend.get("requires") != list(VARIANT_REQUIRES[variant])
        or backend.get("executable") not in {"whisper-cli", "whisper-cli.exe"}
        or not isinstance(backend.get("cmake_flags"), list)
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
        if not isinstance(path, str) or not entry_name_allowed(path):
            raise DistError(f"file name not allowed: {path!r}")
        if not isinstance(digest, str) or not _HEX64.fullmatch(digest):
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

    The archive is opened once: the bytes that were hashed are the bytes that are
    read and extracted, so swapping the file after the hash check has no effect.
    ``extract_to`` must not exist yet, and a failed check leaves nothing there.
    """
    if variant not in VARIANT_NAMES:
        raise DistError(f"unknown variant: {variant}")
    platform = platform or platform_key()
    expected_archive = (expected_sha256 or _read_sidecar(archive_path)).lower()
    if extract_to is not None and (extract_to.exists() or extract_to.is_symlink()):
        raise DistError(f"extraction target already exists: {extract_to}")
    with archive_path.open("rb") as handle:
        if _sha256_stream(handle) != expected_archive:
            raise DistError("archive SHA-256 mismatch")
        handle.seek(0)
        return _verify_open(handle, variant=variant, platform=platform, extract_to=extract_to)


def _verify_open(
    handle: IO[bytes], *, variant: str, platform: str, extract_to: Path | None
) -> dict[str, Any]:
    staging: Path | None = None
    try:
        with zipfile.ZipFile(handle) as archive:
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
            manifest_bytes = archive.read(manifest_info)
            try:
                manifest: dict[str, Any] = json.loads(manifest_bytes.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise DistError("manifest.json is not valid JSON") from exc
            expected = validate_manifest(manifest, variant=variant, platform=platform)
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
                (staging / MANIFEST_NAME).write_bytes(manifest_bytes)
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


# --------------------------------------------------------------------------- install

Opener = Callable[[str, float], IO[bytes]]


def _default_opener(url: str, timeout: float) -> IO[bytes]:
    if not url.startswith("https://"):
        raise DistError("native asset URL must be https")
    request = urllib.request.Request(url, headers={"User-Agent": "utteran-native-install"})
    response = urllib.request.urlopen(request, timeout=timeout)
    if not str(response.geturl()).startswith("https://"):
        response.close()
        raise DistError("native asset redirect left https")
    return response  # type: ignore[no-any-return]


def fixture_opener(url: str, timeout: float) -> IO[bytes]:
    """Developer/CI catalog override only: also reads local ``file://`` fixtures."""
    if url.startswith("file://"):
        return Path(urllib.request.url2pathname(url[len("file://") :])).open("rb")
    return _default_opener(url, timeout)


def load_catalog_file(path: Path, platform: str, variant: str) -> NativeAsset | None:
    """Read a developer/CI catalog (a JSON list of NativeAsset fields)."""
    try:
        items = json.loads(path.read_text(encoding="utf-8"))
        assets = [NativeAsset(**item) for item in items]
    except (OSError, ValueError, TypeError) as exc:
        raise DistError(f"catalog file is invalid: {exc}") from exc
    for asset in assets:
        if (
            not _HEX64.fullmatch(asset.sha256)
            or not _HEX64.fullmatch(asset.manifest_sha256)
            or not isinstance(asset.size, int)
        ):
            raise DistError("catalog file has a malformed entry")
    return next((a for a in assets if (a.platform, a.variant) == (platform, variant)), None)


def _download(
    asset: NativeAsset,
    target: Path,
    *,
    opener: Opener,
    attempts: int,
    sleep: Callable[[float], None],
    report: Callable[[str], None],
) -> None:
    """Fetch exactly ``asset.size`` bytes whose SHA-256 is the pinned digest."""
    partial = target.with_name(target.name + ".partial")
    last: Exception | None = None
    for attempt in range(1, attempts + 1):
        partial.unlink(missing_ok=True)
        try:
            digest = hashlib.sha256()
            received = 0
            with opener(asset.url, 60.0) as response, partial.open("xb") as sink:
                while chunk := response.read(_CHUNK):
                    received += len(chunk)
                    if received > asset.size:
                        raise DistError("native asset is larger than the catalog size")
                    digest.update(chunk)
                    sink.write(chunk)
            if received != asset.size:
                raise OSError(f"incomplete download ({received}/{asset.size} bytes)")
            if digest.hexdigest() != asset.sha256:
                raise DistError("native asset SHA-256 differs from the pinned digest")
            partial.replace(target)
            return
        except DistError:
            partial.unlink(missing_ok=True)
            raise
        except (OSError, urllib.error.URLError, TimeoutError) as exc:
            partial.unlink(missing_ok=True)
            last = exc
            report(f"取得に失敗しました({attempt}/{attempts}回目): {type(exc).__name__}")
            if attempt < attempts:
                sleep(2.0 * attempt)
    raise DistError(f"native assetを取得できませんでした: {last}") from last


def _check_compatibility(
    manifest: Mapping[str, Any],
    variant: str,
    *,
    cpu_avx2: Callable[[], bool | None],
    openvino_version: Callable[[], str | None],
) -> None:
    distribution = manifest["distribution"]
    if distribution.get("cpu_baseline") == DIST_CPU_BASELINE and cpu_avx2() is not True:
        raise DistError(
            "このCPUでAVX2を確認できないため、配布版whisper.cppを使えません"
            "(開発者向けのlocal buildは `utteran native build`)。"
        )
    if "openvino" in VARIANT_REQUIRES[variant]:
        built = manifest.get("provenance", {}).get("dependencies", {}).get("openvino")
        current = openvino_version()
        if not built or built != current:
            raise DistError(
                f"OpenVINOの版が配布物と一致しません(配布物: {built}, 環境: {current})。"
            )


@functools.cache
def _detect_avx2() -> bool | None:
    from utteran.devices import detect_cpu

    return detect_cpu().avx2  # the CPU does not change while the process runs


def distribution_runnable(
    builder: NativeBuilder,
    variant: str,
    entry: Mapping[str, Any],
    asset: NativeAsset,
    *,
    check_host: bool = True,
    cpu_avx2: Callable[[], bool | None] | None = None,
    openvino_version: Callable[[], str | None] | None = None,
) -> bool:
    """True only if the installed prebuilt is exactly ``asset`` and fits this host.

    Trust comes from the pinned digests, never from the mutable local record: the
    installed ``manifest.json`` must hash to the pinned manifest digest, its file list
    (sizes/hashes) must match the tree exactly, and the recorded executable must be
    the one it names. Cheap enough to run before every use (no archive re-extraction).
    """
    record = entry.get("distribution")
    build_dir = builder.build_dir(variant)
    if (
        not isinstance(record, dict)
        or (asset.platform, asset.variant) != (builder.platform, variant)
        or record.get("sha256") != asset.sha256
        or record.get("manifest_sha256") != asset.manifest_sha256
    ):
        return False
    manifest_path = build_dir / MANIFEST_NAME
    try:
        if manifest_path.is_symlink():
            return False
        data = manifest_path.read_bytes()
        if hashlib.sha256(data).hexdigest() != asset.manifest_sha256:
            return False
        dist_manifest = json.loads(data)
        validate_manifest(dist_manifest, variant=variant, platform=builder.platform)
        executable = build_dir / dist_manifest["backends"][variant]["executable"]
        if Path(str(entry.get("executable", ""))).resolve() != executable.resolve():
            return False
    except (OSError, ValueError, DistError):
        return False
    if record.get("files") != dist_manifest["files"] or not distribution_tree_intact(
        build_dir, dist_manifest["files"], asset.manifest_sha256
    ):
        return False
    if check_host:
        try:
            _check_compatibility(
                dist_manifest,
                variant,
                cpu_avx2=cpu_avx2 or _detect_avx2,
                openvino_version=openvino_version or _installed_openvino,
            )
        except DistError:
            return False
    return True


def _installed_openvino() -> str | None:
    try:
        return importlib.metadata.version("openvino")
    except importlib.metadata.PackageNotFoundError:
        return None


@contextmanager
def _install_lock(directory: Path) -> Iterator[None]:
    """One install at a time per native platform folder; the OS drops it if we die."""
    directory.mkdir(parents=True, exist_ok=True)
    handle = (directory / "install.lock").open("a+b")
    try:
        if sys.platform == "win32":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        handle.close()
        raise DistError("別のwhisper.cpp導入が実行中です。完了後に再試行してください。") from exc
    try:
        yield
    finally:
        handle.close()  # closing releases the lock on both platforms


def _backup_dir(builder: NativeBuilder, variant: str) -> Path:
    return builder.build_dir(variant).with_name(builder.build_dir(variant).name + ".previous")


def _kept_archive(builder: NativeBuilder, asset: NativeAsset) -> Path:
    """The verified archive is kept so a reuse is checked against the pinned digest."""
    return builder.platform_dir / "dist" / archive_name(asset.platform, asset.variant)


def _recover(builder: NativeBuilder, variant: str, asset: NativeAsset) -> None:
    """Finish or undo a swap an earlier run could not complete (the backup is never dropped
    unless the manifest provably committed the new tree)."""
    backup = _backup_dir(builder, variant)
    if not backup.exists():
        return
    build_dir = builder.build_dir(variant)
    manifest = builder.load_manifest()
    if build_dir.exists() and builder.local_executable(manifest, variant) is not None:
        entry = manifest["backends"][variant]
        if distribution_runnable(builder, variant, entry, asset, check_host=False):
            shutil.rmtree(backup)  # the new tree is committed and intact
            return
    try:
        if build_dir.exists():
            shutil.rmtree(build_dir)  # an uncommitted or broken new tree
        backup.replace(build_dir)
    except OSError as exc:
        raise DistError(
            f"中断された導入から以前のwhisper.cpp({variant})を戻せませんでした。"
            f"以前の資産は {backup} に残しています。"
        ) from exc


def _reusable(
    builder: NativeBuilder,
    variant: str,
    asset: NativeAsset,
    manifest: Mapping[str, Any],
) -> Mapping[str, Any] | None:
    """The kept archive's manifest when the installed tree is exactly that pinned asset."""
    entry = manifest.get("backends", {}).get(variant) if manifest else None
    record = entry.get("distribution") if isinstance(entry, dict) else None
    archive = _kept_archive(builder, asset)
    if not isinstance(entry, dict) or not isinstance(record, dict):
        return None
    if (
        record.get("sha256") != asset.sha256
        or not archive.is_file()
        or builder.local_executable(manifest, variant) is None
        or not distribution_runnable(builder, variant, entry, asset, check_host=False)
    ):
        return None
    try:
        dist_manifest = verify(
            archive, variant=variant, platform=builder.platform, expected_sha256=asset.sha256
        )
    except DistError:
        return None
    # The local record must be what the pinned archive says, not only self-consistent.
    if record.get("files") != dist_manifest["files"] or record.get(
        "manifest_sha256"
    ) != sha256_file(builder.build_dir(variant) / MANIFEST_NAME):
        return None
    with zipfile.ZipFile(archive) as opened:
        if hashlib.sha256(opened.read(MANIFEST_NAME)).hexdigest() != record["manifest_sha256"]:
            return None
    return dist_manifest


def install_prebuilt(
    builder: NativeBuilder,
    variant: str,
    asset: NativeAsset,
    *,
    opener: Opener = _default_opener,
    attempts: int = 3,
    sleep: Callable[[float], None] = time.sleep,
    cpu_avx2: Callable[[], bool | None] | None = None,
    openvino_version: Callable[[], str | None] | None = None,
    report: Callable[[str], None] = lambda _message: None,
) -> str:
    """Install the pinned asset for ``variant``; return ``"reused"`` or ``"installed"``."""
    if variant not in VARIANT_NAMES or asset.variant != variant:
        raise DistError(f"catalog entry does not match variant {variant}")
    if asset.platform != builder.platform:
        raise DistError(f"配布物のplatformが異なります: {asset.platform} != {builder.platform}")

    def compatible(dist_manifest: Mapping[str, Any]) -> None:
        _check_compatibility(
            dist_manifest,
            variant,
            cpu_avx2=cpu_avx2 or _detect_avx2,
            openvino_version=openvino_version or _installed_openvino,
        )

    with _install_lock(builder.platform_dir):
        _recover(builder, variant, asset)
        manifest = builder.load_manifest()
        current = manifest.get("backends", {}).get(variant) if manifest else None
        if (
            isinstance(current, dict)
            and "distribution" not in current
            and builder.local_executable(manifest, variant) is not None
        ):
            report(f"検証済みの既存ビルド({variant})を再利用します。")
            return "reused"  # an explicit local build stays; it is never replaced silently
        reusable = _reusable(builder, variant, asset, manifest)
        if reusable is not None:
            compatible(reusable)  # an incompatible host is refused, never reused
            report(f"検証済みの配布版({variant})を再利用します。")
            return "reused"
        _install(builder, variant, asset, manifest, compatible, opener, attempts, sleep, report)
    report(f"配布版whisper.cpp({variant})を検証して配置しました。")
    return "installed"


def _install(
    builder: NativeBuilder,
    variant: str,
    asset: NativeAsset,
    manifest: Mapping[str, Any],
    compatible: Callable[[Mapping[str, Any]], None],
    opener: Opener,
    attempts: int,
    sleep: Callable[[float], None],
    report: Callable[[str], None],
) -> None:
    build_dir = builder.build_dir(variant)
    work = build_dir.with_name(f"dl-{build_dir.name}")  # per variant, under the install lock
    if work.exists():
        shutil.rmtree(work)  # only downloads/extractions of an interrupted run: never trusted
    work.mkdir(parents=True)
    kept = _kept_archive(builder, asset)
    try:
        archive = kept
        if not (kept.is_file() and kept.stat().st_size == asset.size):
            archive = work / kept.name
            report(f"配布版whisper.cpp({variant}、{asset.size} bytes)を取得します。")
            _download(asset, archive, opener=opener, attempts=attempts, sleep=sleep, report=report)
        extracted = work / "x"
        try:
            dist_manifest = verify(
                archive,
                variant=variant,
                platform=builder.platform,
                expected_sha256=asset.sha256,
                extract_to=extracted,
            )
        except DistError:
            if archive != kept:
                raise
            kept.unlink()  # a damaged kept copy: fetch the pinned asset again
            archive = work / kept.name
            _download(asset, archive, opener=opener, attempts=attempts, sleep=sleep, report=report)
            dist_manifest = verify(
                archive,
                variant=variant,
                platform=builder.platform,
                expected_sha256=asset.sha256,
                extract_to=extracted,
            )
        if sha256_file(extracted / MANIFEST_NAME) != asset.manifest_sha256:
            raise DistError("配布物のmanifestが固定カタログのdigestと一致しません")
        compatible(dist_manifest)
        backup = _backup_dir(builder, variant)  # outside ``work``: never removed by cleanup
        if build_dir.exists():
            build_dir.replace(backup)
        placed = False
        try:
            extracted.replace(build_dir)
            placed = True
            _record(builder, manifest, variant, dist_manifest, asset)
        except BaseException:
            try:
                if placed:
                    shutil.rmtree(build_dir)
                if backup.exists():
                    backup.replace(build_dir)  # previous tree; the manifest was not changed
            except OSError as exc:
                raise DistError(
                    f"whisper.cpp({variant})の導入に失敗し、以前の状態へ戻せませんでした。"
                    f"以前の資産は {backup} に残しています。次回の導入で復元します。"
                ) from exc
            raise
        if archive != kept:
            kept.parent.mkdir(parents=True, exist_ok=True)
            archive.replace(kept)
        shutil.rmtree(backup, ignore_errors=True)  # committed: the old tree is no longer used
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _record(
    builder: NativeBuilder,
    manifest: Mapping[str, Any],
    variant: str,
    dist_manifest: Mapping[str, Any],
    asset: NativeAsset,
) -> None:
    """Add the installed variant to the existing local manifest (others are kept)."""
    backend = dist_manifest["backends"][variant]
    backends = dict(manifest.get("backends", {})) if manifest else {}
    errors = dict(manifest.get("errors", {})) if manifest else {}
    errors.pop(variant, None)
    dependencies = dist_manifest.get("provenance", {}).get("dependencies", {})
    backends[variant] = {
        "executable": str((builder.build_dir(variant) / backend["executable"]).resolve()),
        "patch_level": WHISPER_CPP_PATCH_LEVEL,
        "cmake_flags": list(backend["cmake_flags"]),
        "requires": list(VARIANT_REQUIRES[variant]),
        "distribution": {
            "build_id": native_build_id(),
            "sha256": asset.sha256,
            "files": dist_manifest["files"],
            "manifest_sha256": sha256_file(builder.build_dir(variant) / MANIFEST_NAME),
            # Checked again before each run: the profile's OpenVINO must stay this version.
            "openvino": dependencies.get("openvino") if "openvino" in backend["requires"] else None,
        },
    }
    builder._write_manifest(
        {
            "schema_version": MANIFEST_SCHEMA_VERSION,
            "platform": builder.platform,
            "whisper_cpp": {
                "tag": WHISPER_CPP_TAG,
                "commit": WHISPER_CPP_COMMIT,
                "patch_level": WHISPER_CPP_PATCH_LEVEL,
            },
            "built_at": _now(),
            "backends": backends,
            "errors": errors,
        }
    )
