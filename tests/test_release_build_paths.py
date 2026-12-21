"""#146 final P2-5: build paths in native files, classified by origin, value-free."""

from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "tools"))

from release_dryrun import build_paths as bp

ROOT = Path(__file__).resolve().parents[1]
B = "\\"
ACCOUNT = "acct" + "name"  # synthetic, assembled at runtime


def _w(*parts: str) -> bytes:
    return B.join(parts).encode()


@pytest.mark.parametrize(
    ("path", "kind", "codes"),
    [
        (_w("D:", "a", "Utteran", "Utteran", "src", "x.c"), "own_workspace", []),
        (_w("C:", "un", "win-amd64", "src", "ggml.c"), "own_workspace", []),
        (_w("D:", "a", "other", "other", "x.pdb"), "ci_runner", []),
        (_w("C:", "Users", "runneradmin", "AppData", "x.c"), "ci_runner", []),
        (("/home/" + "runner" + "/work/x/x/y.c").encode(), "ci_runner", []),
        (b"/__w/1/s/y.c", "ci_runner", []),
        (_w("C:", "b", "abs_123", "croot", "x.pdb"), "upstream_other", []),
        (_w("C:", "Users", "Public", "x.c"), "upstream_other", []),
        (_w("C:", "Users", ACCOUNT, "src", "x.pdb"), "upstream_other", ["user_home"]),
        (("/home/" + ACCOUNT + "/build/x.c").encode(), "upstream_other", ["user_home"]),
        (
            (B * 2 + "buildhost" + B + "share" + B + "x.pdb").encode(),
            "upstream_other",
            ["unc_host"],
        ),
    ],
)
def test_classify(path: bytes, kind: str, codes: list[str]) -> None:
    assert bp.classify(path, bp.OWN_MARKERS_DEFAULT) == (kind, codes)


def test_own_markers_match_the_native_dist_build_root() -> None:
    workflow = (ROOT / ".github" / "workflows" / "native-dist.yml").read_text(encoding="utf-8")
    assert "UTTERAN_NATIVE_DIR: C:\\un\n" in workflow
    assert "c:/un/" in bp.OWN_MARKERS_DEFAULT


def _native(folder: Path, name: str, *strings: bytes, utf16: bytes = b"") -> Path:
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    body = b"MZ\x00\x00" + b"\x00".join(strings) + b"\x00" + utf16.decode().encode("utf-16-le")
    path.write_bytes(body)
    return path


def test_scan_counts_classes_in_files_and_archives_and_ignores_other_files(tmp_path: Path) -> None:
    tree = tmp_path / "tree"
    own = _w("D:", "a", "Utteran", "Utteran", "build", "gui.pdb")
    upstream = _w("C:", "b", "abs_1", "python.pdb")
    _native(tree, "utteran-gui.exe", own)
    _native(tree, "lib/python312.dll", utf16=upstream)
    _native(tree, "lib/clean.pyd", b"no paths here")
    (tree / "README.txt").write_bytes(upstream)  # not a native file: not counted
    with zipfile.ZipFile(tree / "assets.zip", "w") as archive:
        archive.writestr("bin/ggml.dll", b"MZ\x00" + _w("C:", "un", "src", "ggml.c"))
        archive.writestr("notes.md", upstream)
    result = bp.scan(tree, bp.OWN_MARKERS_DEFAULT)
    assert result["native_files"] == 4
    assert result["files_with_paths"] == 3
    assert result["files_by_class"] == {"own_workspace": 2, "ci_runner": 0, "upstream_other": 1}
    assert result["blocking"] == {"user_home": 0, "unc_host": 0}
    assert result["review"] == {"user_home": 0, "unc_host": 0}


def test_cli_blocks_a_personal_home_in_this_build_and_counts_upstream_ones_for_review(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    personal_root = _w("C:", "Users", ACCOUNT, "work").decode()
    own_personal = _w("C:", "Users", ACCOUNT, "work", "src", "x.pdb")  # built in a home folder
    upstream_personal = _w("C:", "Users", ACCOUNT, "proj", "y.pdb")  # an upstream's own build
    _native(tmp_path / "a", "x.dll", own_personal)
    _native(tmp_path / "b", "y.dll", upstream_personal, _w("C:", "un", "src", "y.c"))
    report = tmp_path / "out" / "report.json"
    summary = tmp_path / "summary.md"
    code = bp.main(
        ["--form", f"bad={tmp_path / 'a'}", "--form", f"upstream={tmp_path / 'b'}",
         "--own-root", personal_root, "--report", str(report), "--summary", str(summary)]
    )  # fmt: skip
    assert code == 1
    data = json.loads(report.read_text(encoding="utf-8"))
    assert data["blocking_codes"] == ["user_home"] and data["passed"] is False
    assert data["forms"]["bad"]["blocking"]["user_home"] == 1
    assert data["forms"]["upstream"]["blocking"]["user_home"] == 0
    assert data["forms"]["upstream"]["review"]["user_home"] == 1
    text = report.read_text(encoding="utf-8") + summary.read_text(encoding="utf-8")
    text += capsys.readouterr().out
    assert ACCOUNT not in text and "src" not in text and "un" + B not in text
    assert bp.main(["--form", f"upstream={tmp_path / 'b'}"]) == 0
    assert bp.main(["--form", f"missing={tmp_path / 'none'}"]) == 3


def test_native_assets_refuses_a_digest_mismatch_and_scans_pinned_archives(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hashlib
    import io

    from release_inputs import native_assets

    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as handle:
        handle.writestr("bin/ggml.dll", b"MZ\x00" + _w("C:", "un", "src", "ggml.c"))
    good = archive.getvalue()

    class Asset:
        def __init__(self, url: str, data: bytes) -> None:
            self.url, self.size, self.sha256 = url, len(data), hashlib.sha256(data).hexdigest()

    served = {"u-cpu": good, "u-vulkan": good + b"tampered"}
    fake_catalog = type("C", (), {"NATIVE_ASSETS": {
        ("win-amd64", "cpu"): Asset("u-cpu", good),
        ("win-amd64", "vulkan"): Asset("u-vulkan", good),
    }})  # fmt: skip
    real_load = native_assets._load
    monkeypatch.setattr(
        native_assets,
        "_load",
        lambda path, name: fake_catalog if name == "native_catalog" else real_load(path, name),
    )
    monkeypatch.setattr(
        native_assets.urllib.request, "urlopen", lambda url, timeout: io.BytesIO(served[url])
    )
    report = tmp_path / "r.json"
    code = native_assets.main(
        ["--root", str(ROOT), "--work", str(tmp_path / "w"), "--report", str(report)]
    )
    data = json.loads(report.read_text(encoding="utf-8"))
    assert code == 1 and data["blocking_codes"] == ["digest_mismatch"]
    assert data["forms"]["cpu"]["pinned_digest_matched"] is True
    assert data["forms"]["cpu"]["files_by_class"]["own_workspace"] == 1
    assert data["forms"]["vulkan"] == {"pinned_digest_matched": False}
