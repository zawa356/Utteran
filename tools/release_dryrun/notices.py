"""Check the third-party notice folder of one real staging tree (sprint 2, #125/#105).

``packaging/gui.spec`` writes ``THIRD_PARTY_LICENSES/`` with ``tools/third_party_licenses.py``
while the build runs. This module re-reads what actually landed in the staging tree and
compares it, without trusting the writer, against:

* ``INDEX.txt``: every listed file exists, every file is listed exactly once;
* ``packaging/third_party/manifest.json``: the reviewed originals (WebView2 SDK, Rust crates
  and std, npm packages of ``web-next``, the proxy-tools/Werkzeug fallback) by SHA-256, and
  each group is present exactly when its component was collected (applicability);
* the build venv's ``*.dist-info`` license files (the originals of the ``[python]`` section);
* the absence of the Microsoft Visual C++ runtime (not redistributed, #125 sprint 1).

Only fixed codes, repository-relative staging names, counts and digests are reported.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path, PurePosixPath
from typing import Any, Protocol

BUNDLE = "THIRD_PARTY_LICENSES"
MANIFEST = "packaging/third_party/manifest.json"
CONTENTS_DIR = "_internal"
GROUP_FOLDERS = {
    "webview2": "microsoft-webview2",
    "native_fs": "native-fs-rust",
    "web_next": "web-next",
}
_VC_RUNTIME = re.compile(
    r"^(vcruntime140|msvcp140|vcomp140|concrt140|vccorlib140|vcamp140|mfc140|mfcm140)"
    r"(_[a-z0-9_]+)?\.dll$",
    re.IGNORECASE,
)
_WEBVIEW2_SDK = re.compile(r"^(microsoft\.web\.webview2|webview2loader)", re.IGNORECASE)
_INDEX_LINE = re.compile(
    r"^  (?P<label>[^:]+): (?P<files>.+?)(?: \(not in the distribution; see note\))?$"
)
_PYTHON_TARGET = re.compile(r"^python/(?P<dist>[^/]+)/(?P<inner>.+)$")


class _Result(Protocol):
    def fail(self, code: str, subject: str = "") -> None: ...


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_index(text: str) -> dict[str, list[str]]:
    """``{section: [bundle-relative file, ...]}`` from INDEX.txt (own section excluded)."""
    sections: dict[str, list[str]] = {}
    current = ""
    for line in text.splitlines():
        if line.startswith("[") and "]" in line:
            current = line[1 : line.index("]")]
            sections.setdefault(current, [])
            continue
        match = _INDEX_LINE.match(line)
        if match is None or not current or current == "own":
            continue
        sections[current].extend(part.strip() for part in match.group("files").split(", "))
    return sections


def check_notices(
    root: Path,
    base_rel: str,
    site_packages: Path | None,
    result: _Result,
    *,
    manifest_path: Path | None = None,
) -> dict[str, Any]:
    """Verify ``<root>/<base_rel>/THIRD_PARTY_LICENSES`` against its sources of truth."""
    base = root / base_rel
    bundle = base / BUNDLE
    subject = f"{base_rel}/{BUNDLE}"
    index_path = bundle / "INDEX.txt"
    if not index_path.is_file():
        result.fail("notice_index_missing", subject)
        return {}
    try:
        manifest = json.loads((manifest_path or root / MANIFEST).read_text(encoding="utf-8"))
        sections = parse_index(index_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        result.fail("notice_unreadable", subject)
        return {}

    listed = [name for files in sections.values() for name in files]
    on_disk = sorted(
        path.relative_to(bundle).as_posix()
        for path in bundle.rglob("*")
        if path.is_file() and path != index_path
    )
    # One original may cover several components (the Vue packages share one LICENSE), so a
    # file may be listed more than once; what matters is that listed and present agree.
    for name in sorted(set(listed) - set(on_disk)):
        result.fail("notice_file_missing", f"{subject}/{name}")
    for name in sorted(set(on_disk) - set(listed)):
        result.fail("notice_file_unlisted", f"{subject}/{name}")

    collected = [path.relative_to(base).as_posix() for path in base.rglob("*") if path.is_file()]
    names = [PurePosixPath(rel).name for rel in collected]
    applicable = {
        "webview2": any(_WEBVIEW2_SDK.match(name) for name in names),
        "native_fs": any(
            name.startswith("utteran_native_fs") and name.endswith(".pyd") for name in names
        ),
        "web_next": (base / CONTENTS_DIR / "utteran_gui" / "web-next" / "index.html").is_file(),
    }
    for name in sorted(n for n in names if _VC_RUNTIME.match(n)):
        result.fail("vc_runtime_bundled", f"{base_rel}/{name}")

    matched = 0
    for group, folder in GROUP_FOLDERS.items():
        present = folder in sections
        if present != applicable[group]:
            result.fail("notice_scope_mismatch", f"{subject}/{folder}")
        if not present:
            continue
        for component in manifest["components"]:
            if component["group"] != group:
                continue
            expected = {
                f"{folder}/{PurePosixPath(rel).name}": digest
                for rel, digest in component["files"].items()
            }
            for rel, digest in component.get("sysroot_files", {}).items():
                stem = f"{component['id'].replace(':', '-')}-{component['version']}"
                expected[f"{folder}/{stem}-{PurePosixPath(rel).name}"] = digest
            for name, digest in expected.items():
                path = bundle / name
                if name not in sections[folder] or not path.is_file():
                    result.fail("notice_file_missing", f"{subject}/{name}")
                elif _sha256(path) != digest:
                    result.fail("notice_digest_mismatch", f"{subject}/{name}")
                else:
                    matched += 1

    python_files = sections.get("python", [])
    fallbacks = [c for c in manifest["components"] if c["group"] == "python_fallback"]
    fallback_names = set()
    for component in fallbacks:
        target = f"python/{component['name']}-{component['version']}"
        for rel, digest in component["files"].items():
            name = f"{target}/{PurePosixPath(rel).name}"
            fallback_names.add(name)
            path = bundle / name
            if name not in python_files or not path.is_file():
                result.fail("notice_file_missing", f"{subject}/{name}")
            elif _sha256(path) != digest:
                result.fail("notice_digest_mismatch", f"{subject}/{name}")
            else:
                matched += 1
    distributions = set()
    original_checked = 0
    for name in python_files:
        if name in fallback_names:
            continue
        match = _PYTHON_TARGET.match(name)
        if match is None:
            result.fail("notice_index_invalid", f"{subject}/{name}")
            continue
        distributions.add(match.group("dist"))
        if site_packages is None:
            continue
        original = site_packages / Path(*PurePosixPath(match.group("inner")).parts)
        path = bundle / name
        if not original.is_file():
            result.fail("notice_original_missing", f"{subject}/{name}")
        elif not path.is_file() or _sha256(path) != _sha256(original):
            result.fail("notice_digest_mismatch", f"{subject}/{name}")
        else:
            original_checked += 1
    if site_packages is None:
        result.fail("notice_origin_unavailable", subject)
    if not any(d.startswith("pyinstaller-") for d in distributions):
        result.fail("notice_file_missing", f"{subject}/python/pyinstaller")
    runtime = sections.get("python-runtime", [])
    if runtime != ["python-runtime/LICENSE.txt"]:
        result.fail("notice_file_missing", f"{subject}/python-runtime/LICENSE.txt")
    else:
        text = (bundle / "python-runtime" / "LICENSE.txt").read_text(
            encoding="utf-8", errors="replace"
        )
        if "PYTHON SOFTWARE FOUNDATION LICENSE" not in text:
            result.fail("notice_digest_mismatch", f"{subject}/python-runtime/LICENSE.txt")
    return {
        "index_files": len(set(listed)),
        "bundle_files": len(on_disk),
        "manifest_originals_matched": matched,
        "python_distributions": len(distributions),
        "python_originals_matched": original_checked,
        "groups": sorted(folder for folder in GROUP_FOLDERS.values() if folder in sections),
        "vc_runtime_files": sum(1 for n in names if _VC_RUNTIME.match(n)),
    }
