"""0.2.0 sprint 3 (#105/#125): release-inputs checks, on synthetic data and static reads only."""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

import yaml

sys.path.insert(0, str(Path(__file__).parents[1] / "tools"))

from release_inputs.vulkan_headers import compare

REPO = Path(__file__).resolve().parents[1]
WORKFLOW = REPO / ".github" / "workflows" / "release-inputs.yml"
SETUP = REPO / "setup.ps1"
HARNESS = REPO / "tools" / "release_inputs" / "ffmpeg_setup_check.ps1"
CORE = b"// header\n#define VK_HEADER_VERSION 341\n"


def write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def headers(root: Path, *, core: bytes = CORE, extra: dict[str, bytes] | None = None) -> Path:
    write(root / "vulkan" / "vulkan_core.h", core)
    write(root / "vulkan" / "vulkan.hpp", b"// hpp\n")
    write(root / "vk_video" / "vulkan_video_codecs_common.h", b"// video\n")
    for name, data in (extra or {}).items():
        write(root / name, data)
    return root


def test_identical_headers_pass_and_line_endings_are_reported(tmp_path: Path) -> None:
    tag = headers(tmp_path / "tag")
    sdk = headers(tmp_path / "sdk", extra={"vulkan/vk_icd.h": b"// sdk only\n"})
    write(sdk / "vulkan" / "vulkan.hpp", b"// hpp\r\n")
    report: dict[str, Any] = compare(sdk, tag)
    assert report["passed"], report["findings"]
    assert report["counts"]["identical"] == 2
    assert report["line_endings_only"] == ["vulkan/vulkan.hpp"]
    assert report["only_in_sdk"] == ["vulkan/vk_icd.h"]
    assert report["header_version"] == {"sdk": 341, "tag": 341}


def test_content_difference_missing_file_or_other_version_fails(tmp_path: Path) -> None:
    tag = headers(tmp_path / "tag", extra={"vulkan/vulkan_win32.h": b"// win32\n"})
    sdk = headers(tmp_path / "sdk", core=b"#define VK_HEADER_VERSION 342\n")
    report = compare(sdk, tag)
    assert not report["passed"]
    assert set(report["findings"]) == {
        "vulkan_headers_missing_in_sdk",
        "vulkan_headers_content_differs",
        "vulkan_header_version_mismatch",
    }
    assert report["missing_in_sdk"] == ["vulkan/vulkan_win32.h"]
    assert [d["name"] for d in report["differing"]] == ["vulkan/vulkan_core.h"]
    assert not compare(tmp_path / "nothing", tag)["passed"]


def test_workflow_is_read_only_pinned_and_keeps_only_reports() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    data = yaml.safe_load(text)
    triggers = data.get("on", data.get(True))
    assert set(triggers) == {"pull_request", "workflow_dispatch"}
    assert "setup.ps1" in triggers["pull_request"]["paths"]
    assert data["permissions"] == {"contents": "read"}
    for forbidden in (
        "pull_request_target",
        "secrets.",
        "contents: write",
        "continue-on-error",
        "|| true",
        "gh release",
    ):
        assert forbidden not in text, forbidden
    steps = [step for job in data["jobs"].values() for step in job["steps"]]
    for step in steps:
        ref = step.get("uses")
        if ref:
            assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", ref), ref
            if ref.startswith("actions/checkout@"):
                assert step["with"]["persist-credentials"] is False
            if ref.startswith("actions/upload-artifact@"):
                assert str(step["with"]["path"]).endswith(".json")
    # Same LunarG SDK and digest as the build of the published native ZIPs.
    native = (REPO / ".github" / "workflows" / "native-dist.yml").read_text(encoding="utf-8")
    for key in ("VULKAN_SDK_VERSION", "VULKAN_SDK_SHA256"):
        value = re.search(rf'{key}: "([^"]+)"', text)
        assert value and f'{key}: "{value.group(1)}"' in native
    assert 'VULKAN_HEADERS_COMMIT: "b5c8f996196ba4aa6d8f97e52b5d3b6e70f7e4e2"' in text
    assert "ffmpeg_setup_check.ps1" in text and "powershell.exe" in text


def test_setup_pins_one_ffmpeg_build_and_fails_closed() -> None:
    setup = SETUP.read_text(encoding="utf-8-sig")
    version = re.search(r'^\$FfmpegVersion = "([0-9][0-9.]*)"$', setup, re.M)
    assert version, "FFmpeg version must be a fixed release number"
    raw = re.search(r'^\$FfmpegUrl = "([^"]+)"$', setup, re.M)
    assert raw
    url = raw.group(1).replace("$FfmpegVersion", version.group(1))
    assert url.startswith("https://") and "$" not in url
    assert "latest" not in url and "release-essentials" not in url
    assert url.endswith(f"/{version.group(1)}/ffmpeg-{version.group(1)}-essentials_build.zip")
    for name in (
        "FfmpegArchiveSha256",
        "FfmpegExeSha256",
        "FfmpegLicenseSha256",
        "FfmpegReadmeSha256",
    ):
        assert re.search(rf'^\${name} = "[0-9a-f]{{64}}"$', setup, re.M), name
    assert re.search(r"^\$FfmpegArchiveSize = [1-9][0-9]+$", setup, re.M)
    # No digest is taken from the download source; failure stops setup with exit 1.
    assert (
        "FfmpegChecksumUrl" not in setup and '.sha256"' not in setup.split("function Install-Uv")[0]
    )
    assert "if (-not (Install-Ffmpeg)) {" in setup
    body = setup[
        setup.index("function Install-Ffmpeg {") : setup.index("function Show-EnvHelper {")
    ]
    assert "return $false" in body and "Remove-ManagedFfmpegNotices" in body
    assert body.index('"ffmpeg-LICENSE.txt", "ffmpeg-README.txt", "ffprobe.exe", "ffmpeg.exe"') > 0


def test_harness_runs_the_setup_functions_in_every_scenario() -> None:
    text = HARNESS.read_text(encoding="utf-8-sig")
    assert HARNESS.read_bytes().startswith(b"\xef\xbb\xbf")
    assert "Parser]::ParseFile" in text and '-like "*Ffmpeg*"' in text
    for scenario in (
        "fresh",
        "reuse",
        "notice_repair",
        "user_provided",
        "digest_mismatch",
        "download_failure",
    ):
        assert f"$Scenarios.{scenario} = " in text, scenario
