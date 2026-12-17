"""Fixed catalog of prebuilt whisper.cpp assets that Setup may install (#8 H7).

This table is the trust source: an archive is used only when its SHA-256 equals
the digest pinned here, never because a hash file beside it agrees, and an
installed tree runs only while its manifest still hashes to the pinned manifest
digest (checked before every run, not only at Setup). The assets
are published as a native release that is independent of the app version, so an
app rebuild does not change these digests (no app-SHA -> rebuild -> new-hash loop).

Empty until the owner approves and publishes the real assets: with no entry the
Setup keeps its existing explicit local build step, and ``utteran native
install`` refuses (fail closed). Pure data: imported by the GUI process too.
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


NATIVE_ASSETS: MappingProxyType[tuple[str, str], NativeAsset] = MappingProxyType({})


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
