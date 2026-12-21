"""Download the pinned native ZIPs and classify their build paths (#146 final P2-5).

The archives Setup installs are the ones pinned in ``src/utteran_contracts/native_catalog.py``
(URL, size and SHA-256). Each is fetched into ``--work``, refused unless its size and digest
equal the pin, and its native files are scanned with ``tools/release_dryrun/build_paths.py``.
Standard library only (``python -I``); the report holds counts and fixed codes, never paths.
Exit 0 clean, 1 blocking (digest or build-path finding), 3 unusable input.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import sys
import urllib.request
from pathlib import Path
from types import ModuleType
from typing import Any

REPORT_SCHEMA = "utteran.release-native-build-paths.v1"
_CHUNK = 1024 * 1024


def _load(path: Path, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"{name}_unavailable")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _fetch(url: str, target: Path) -> tuple[int, str]:
    digest = hashlib.sha256()
    size = 0
    with urllib.request.urlopen(url, timeout=120) as response, target.open("wb") as sink:
        while chunk := response.read(_CHUNK):
            digest.update(chunk)
            size += len(chunk)
            sink.write(chunk)
    return size, digest.hexdigest()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--summary", type=Path)
    args = parser.parse_args(argv)
    root = args.root.resolve()
    catalog = _load(root / "src" / "utteran_contracts" / "native_catalog.py", "native_catalog")
    paths = _load(root / "tools" / "release_dryrun" / "build_paths.py", "build_paths")
    args.work.mkdir(parents=True, exist_ok=True)
    forms: dict[str, Any] = {}
    blocking: set[str] = set()
    for (_platform, variant), asset in sorted(catalog.NATIVE_ASSETS.items()):
        target = args.work / f"{variant}.zip"
        try:
            size, sha256 = _fetch(asset.url, target)
        except OSError:
            print("release-native-build-paths: download_failed", file=sys.stderr)
            return 3
        pinned = size == asset.size and sha256 == asset.sha256
        form: dict[str, Any] = {"pinned_digest_matched": pinned}
        if not pinned:
            blocking.add("digest_mismatch")
        else:
            form.update(paths.scan(target, paths.OWN_MARKERS_DEFAULT))
            blocking.update(code for code, count in form["blocking"].items() if count)
        forms[variant] = form
    report = {
        "schema": REPORT_SCHEMA,
        "forms": forms,
        "blocking_codes": sorted(blocking),
        "passed": not blocking,
    }
    text = json.dumps(report, indent=2, sort_keys=True)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(text + "\n", encoding="utf-8")
    if args.summary:
        lines = [
            "### Build paths in the pinned native ZIPs (value-free)",
            "",
            "| variant | digest | native | with paths | own | CI | upstream | blocking |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for variant, form in forms.items():
            if not form["pinned_digest_matched"]:
                lines.append(f"| {variant} | mismatch | - | - | - | - | - | digest_mismatch |")
                continue
            c = form["files_by_class"]
            lines.append(
                f"| {variant} | pinned | {form['native_files']} | {form['files_with_paths']} | "
                f"{c['own_workspace']} | {c['ci_runner']} | {c['upstream_other']} | "
                f"{sum(form['blocking'].values())} |"
            )
        with args.summary.open("a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
    print(text)
    return 1 if blocking else 0


if __name__ == "__main__":
    raise SystemExit(main())
