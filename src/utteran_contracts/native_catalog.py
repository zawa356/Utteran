"""Fixed catalog of prebuilt whisper.cpp assets that Setup may install (#8 H7).

This table is the trust source: an archive is used only when its SHA-256 equals
the digest pinned here, never because a hash file beside it agrees, and an
installed tree runs only while its manifest still hashes to the pinned manifest
digest (checked before every run, not only at Setup). The assets
are published as a native release that is independent of the app version, so an
app rebuild does not change these digests (no app-SHA -> rebuild -> new-hash loop).

Pinned to the owner-approved native release ``native-whisper-cpp-v1.9.2-r1``
(Windows x64, CI run 50039537505, source commit 744e384). A platform/variant
with no entry keeps the existing explicit local build step, and ``utteran
native install`` refuses it (fail closed). Pure data: imported by the GUI
process too.
"""

from __future__ import annotations

import platform as _platform
from dataclasses import dataclass
from types import MappingProxyType

#: Native build identity, distinct from the Utteran version (source tag/commit +
#: Utteran patch level + CPU baseline). Must equal the archive manifest's value.
NATIVE_BUILD_ID_PREFIX = "whisper.cpp"


@dataclass(frozen=True)
class NativeAsset:
    """One published archive: where to fetch it and the bytes it must have."""

    platform: str
    variant: str
    url: str
    sha256: str
    size: int
    #: SHA-256 of the archive's ``manifest.json``: the trust root checked before every
    #: run of the installed tree (its file list carries each file's size and hash).
    manifest_sha256: str


_RELEASE_URL = "https://github.com/zawa356/Utteran/releases/download/native-whisper-cpp-v1.9.2-r1/"

NATIVE_ASSETS: MappingProxyType[tuple[str, str], NativeAsset] = MappingProxyType(
    {
        ("win-amd64", "cpu"): NativeAsset(
            platform="win-amd64",
            variant="cpu",
            url=_RELEASE_URL + "utteran-whisper-cpp-v1.9.2-win-amd64-cpu.zip",
            sha256="e28db1f1ecffbd9081b191ec3f1aa31fb33a575189ca0cd1d10dd4b191b3f59a",
            size=1139289,
            manifest_sha256="3ed485b3573dfe7f1a5935397e009fe794dacd3beb4a5d1d19a40c37c4a275cf",
        ),
        ("win-amd64", "vulkan"): NativeAsset(
            platform="win-amd64",
            variant="vulkan",
            url=_RELEASE_URL + "utteran-whisper-cpp-v1.9.2-win-amd64-vulkan.zip",
            sha256="29d6dd50b3d41894048abdce58ebbb972d45d67ed750d2d60f3ac7df29297115",
            size=16851308,
            manifest_sha256="57f74e52c34c711fc8ac4213030b2e9323dfa28b94e75a273f952b0e7b472e85",
        ),
        ("win-amd64", "openvino"): NativeAsset(
            platform="win-amd64",
            variant="openvino",
            url=_RELEASE_URL + "utteran-whisper-cpp-v1.9.2-win-amd64-openvino.zip",
            sha256="c9bba8b7ac71cea45f9b83af4cf2e8f03f96677103713e78f6b34b1284867b74",
            size=1169462,
            manifest_sha256="3856ef011a916400bc003ff193971f299a478cccdd08ae5c769c43df30d52a4a",
        ),
        ("win-amd64", "openvino_vulkan"): NativeAsset(
            platform="win-amd64",
            variant="openvino_vulkan",
            url=_RELEASE_URL + "utteran-whisper-cpp-v1.9.2-win-amd64-openvino_vulkan.zip",
            sha256="8cc64dc1824691ddc7ba8909dd164b71adff095533c6b7617a1253bcd0630ff4",
            size=16881482,
            manifest_sha256="c437f6f3ced2db07d51fdd69dcc6871486c9fab4ee80bd5ef4488b19e790ce60",
        ),
    }
)


def native_asset(
    platform: str,
    variant: str,
    catalog: MappingProxyType[tuple[str, str], NativeAsset] | None = None,
) -> NativeAsset | None:
    """Return the pinned asset for ``(platform, variant)``, or None when none is pinned."""
    return (NATIVE_ASSETS if catalog is None else catalog).get((platform, variant))


def current_platform_key() -> str:
    """Same ``<os>-<arch>`` key as ``utteran.native.platform_key`` (GUI-safe copy)."""
    system = "win" if _platform.system() == "Windows" else _platform.system().lower()
    machine = _platform.machine().lower()
    return f"{system}-{'amd64' if machine in {'amd64', 'x86_64'} else machine}"
