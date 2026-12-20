"""Sprint 2 (#125/#105): the notice folder of a real staging tree is re-checked.

The folder is written by the real ``tools/third_party_licenses.write_bundle`` from synthetic
distributions and a synthetic notice root, then verified by ``tools.release_dryrun.notices``.
"""

from __future__ import annotations

import hashlib
import json
import sys
from importlib import metadata
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import third_party_licenses as tpl  # noqa: E402
from release_dryrun.notices import check_notices, parse_index  # noqa: E402

BASE = "dist/staging/installer-gui"


class _Result:
    def __init__(self) -> None:
        self.findings: list[tuple[str, str]] = []

    def fail(self, code: str, subject: str = "") -> None:
        self.findings.append((code, subject))

    def codes(self) -> set[str]:
        return {code for code, _ in self.findings}


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _dist(site: Path, name: str, version: str, files: dict[str, bytes]) -> metadata.Distribution:
    info = f"{name.replace('-', '_')}-{version}.dist-info"
    files = {f"{info}/METADATA": f"Name: {name}\nVersion: {version}\n".encode(), **files}
    for rel, data in files.items():
        (site / rel).parent.mkdir(parents=True, exist_ok=True)
        (site / rel).write_bytes(data)
    (site / info / "RECORD").write_text("".join(f"{r},,\n" for r in files), encoding="utf-8")
    return metadata.PathDistribution(site / info)


@pytest.fixture
def staged(tmp_path: Path) -> dict[str, Any]:
    root = tmp_path / "repo"
    site = tmp_path / "site"
    loader = b"synthetic webview2 loader"
    lib = _dist(
        site,
        "synthlib",
        "1.0",
        {"synthlib/__init__.py": b"", "synthlib-1.0.dist-info/licenses/LICENSE": b"MIT\n"},
    )
    bare = _dist(site, "bare-tools", "0.1", {"bare_tools/__init__.py": b""})
    boot = _dist(site, "pyinstaller", "6.0", {"pyinstaller-6.0.dist-info/COPYING.txt": b"GPL\n"})
    view = _dist(
        site,
        "pywebview",
        "6.2.1",
        {"webview/lib/WebView2Loader.dll": loader, "pywebview-6.2.1.dist-info/LICENSE": b"BSD\n"},
    )
    notices = root / "packaging" / "third_party"
    components: list[dict[str, Any]] = []
    for group, name, rel in (
        ("python_fallback", "bare-tools", "python-fallback/bare-tools-LICENSE"),
        ("webview2", "WebView2 SDK", "microsoft-webview2/LICENSE.txt"),
        ("web_next", "vue", "web-next/vue-LICENSE"),
    ):
        data = f"license of {name}\n".encode()
        (notices / rel).parent.mkdir(parents=True, exist_ok=True)
        (notices / rel).write_bytes(data)
        version = "0.1" if group == "python_fallback" else "1.0"
        components.append(
            {
                "id": f"x:{name}",
                "group": group,
                "name": name,
                "version": version,
                "license": "MIT",
                "files": {rel: _sha(data)},
            }
        )
    manifest = {
        "schema": 1,
        "webview2_binaries_sha256": {"WebView2Loader.dll": [_sha(loader)]},
        "pywebview_own_binaries_sha256": {},
        "components": components,
    }
    (notices / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    license_file = tmp_path / "LICENSE.txt"
    license_file.write_text("PYTHON SOFTWARE FOUNDATION LICENSE VERSION 2\n", encoding="utf-8")
    staging = root / BASE
    (staging / "_internal" / "utteran_gui" / "web-next").mkdir(parents=True)
    (staging / "_internal" / "utteran_gui" / "web-next" / "index.html").write_text("x")
    (staging / "_internal" / "webview" / "lib").mkdir(parents=True)
    (staging / "_internal" / "webview" / "lib" / "WebView2Loader.dll").write_bytes(loader)
    tpl.write_bundle(
        staging,
        [
            site / "synthlib" / "__init__.py",
            site / "bare_tools" / "__init__.py",
            site / "webview" / "lib" / "WebView2Loader.dll",
        ],
        python_license=license_file,
        include_web_next=True,
        distributions=[lib, bare, boot, view],
        notice_root=notices,
    )
    return {"root": root, "site": site, "bundle": staging / "THIRD_PARTY_LICENSES"}


def _check(env: dict[str, Any]) -> tuple[_Result, dict[str, Any]]:
    result = _Result()
    summary = check_notices(env["root"], BASE, env["site"], result)
    return result, summary


def test_written_bundle_passes(staged: dict[str, Any]) -> None:
    result, summary = _check(staged)
    assert result.findings == []
    assert summary["groups"] == ["microsoft-webview2", "web-next"]
    assert summary["manifest_originals_matched"] == 3
    assert summary["python_originals_matched"] >= 3  # synthlib, pyinstaller, pywebview
    assert summary["vc_runtime_files"] == 0
    sections = parse_index((staged["bundle"] / "INDEX.txt").read_text(encoding="utf-8"))
    assert "python-runtime/LICENSE.txt" in sections["python-runtime"]


def test_tampered_missing_and_unlisted_files_are_reported(staged: dict[str, Any]) -> None:
    bundle = staged["bundle"]
    (bundle / "web-next" / "vue-LICENSE").write_text("edited\n")
    (bundle / "microsoft-webview2" / "LICENSE.txt").unlink()
    (bundle / "extra.txt").write_text("not listed\n")
    (
        bundle / "python" / "synthlib-1.0" / "synthlib-1.0.dist-info" / "licenses" / "LICENSE"
    ).write_text("changed\n")
    result, _summary = _check(staged)
    assert {
        "notice_digest_mismatch",
        "notice_file_missing",
        "notice_file_unlisted",
    } <= result.codes()


def test_scope_vc_runtime_and_origin(staged: dict[str, Any]) -> None:
    staging = staged["root"] / BASE
    (staging / "_internal" / "vcruntime140_1.dll").write_bytes(b"x")
    (staging / "_internal" / "utteran_native_fs.cp312-win_amd64.pyd").write_bytes(b"x")
    result = _Result()
    check_notices(staged["root"], BASE, None, result)
    assert {"vc_runtime_bundled", "notice_scope_mismatch", "notice_origin_unavailable"} <= (
        result.codes()
    )
    # Subjects stay repository-relative.
    assert all(not Path(subject).is_absolute() for _code, subject in result.findings)
