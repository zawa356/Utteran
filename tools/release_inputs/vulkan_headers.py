"""Compare the Vulkan SDK's installed headers with a Vulkan-Headers checkout (0.2.0 sprint 3).

The native vulkan / openvino_vulkan ZIPs were compiled against LunarG Vulkan SDK 1.4.341.1
(pinned in native-dist.yml). The bundled notice was written from Khronos Vulkan-Headers tag
``vulkan-sdk-1.4.341.0``. This compares the two trees file by file (SHA-256, and also after
normalising line endings) so the notice scope rests on bytes, not on version numbers.

Output is a JSON report of relative header names and digests only (public upstream files).
Exit 0 when every header of the tag exists in the SDK with the same content (line endings
aside) and ``VK_HEADER_VERSION`` matches; 1 otherwise.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

# Header directories that the Vulkan-Headers repository ships under include/.
HEADER_DIRS = ("vulkan", "vk_video")
HEADER_VERSION = re.compile(rb"#define\s+VK_HEADER_VERSION\s+(\d+)")


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _tree(root: Path) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    for directory in HEADER_DIRS:
        base = root / directory
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if path.is_file():
                files[path.relative_to(root).as_posix()] = path.read_bytes()
    return files


def _header_version(files: dict[str, bytes]) -> int | None:
    match = HEADER_VERSION.search(files.get("vulkan/vulkan_core.h", b""))
    return int(match.group(1)) if match else None


def compare(sdk_include: Path, tag_include: Path) -> dict[str, object]:
    sdk = _tree(sdk_include)
    tag = _tree(tag_include)
    identical: list[str] = []
    eol_only: list[str] = []
    differing: list[dict[str, str]] = []
    missing_in_sdk = sorted(set(tag) - set(sdk))
    only_in_sdk = sorted(set(sdk) - set(tag))
    for name in sorted(set(tag) & set(sdk)):
        if sdk[name] == tag[name]:
            identical.append(name)
        elif sdk[name].replace(b"\r\n", b"\n") == tag[name].replace(b"\r\n", b"\n"):
            eol_only.append(name)
        else:
            differing.append(
                {"name": name, "sdk_sha256": _digest(sdk[name]), "tag_sha256": _digest(tag[name])}
            )
    sdk_version = _header_version(sdk)
    tag_version = _header_version(tag)
    findings: list[str] = []
    if not tag:
        findings.append("vulkan_headers_tag_empty")
    if not sdk:
        findings.append("vulkan_headers_sdk_empty")
    if missing_in_sdk:
        findings.append("vulkan_headers_missing_in_sdk")
    if differing:
        findings.append("vulkan_headers_content_differs")
    if sdk_version is None or sdk_version != tag_version:
        findings.append("vulkan_header_version_mismatch")
    return {
        "schema": "utteran-release-inputs-vulkan-headers/1",
        "header_version": {"sdk": sdk_version, "tag": tag_version},
        "counts": {
            "tag_files": len(tag),
            "sdk_files": len(sdk),
            "identical": len(identical),
            "line_endings_only": len(eol_only),
            "differing": len(differing),
            "missing_in_sdk": len(missing_in_sdk),
            "only_in_sdk": len(only_in_sdk),
        },
        "line_endings_only": eol_only,
        "differing": differing,
        "missing_in_sdk": missing_in_sdk,
        "only_in_sdk": only_in_sdk,
        "tag_tree_sha256": _digest(
            "".join(f"{n}\t{_digest(tag[n])}\n" for n in sorted(tag)).encode()
        ),
        "findings": findings,
        "passed": not findings,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sdk-include", type=Path, required=True, help="<VulkanSDK>/Include")
    parser.add_argument("--tag-include", type=Path, required=True, help="<Vulkan-Headers>/include")
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args(argv)
    report = compare(args.sdk_include, args.tag_include)
    text = json.dumps(report, indent=2, ensure_ascii=False)
    args.report.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
