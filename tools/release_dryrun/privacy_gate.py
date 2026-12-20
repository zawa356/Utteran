"""Privacy gate for one ``build.ps1`` run: scan every distributable form of the same build.

Sprint 2 (#140/#16/#105). Runs ``tools/public_artifact_scan.py`` (imported by path, standard
library only) on:

* ``installer-payload``: a copy of exactly what ``packaging/installer.iss`` [Files] compiles
  into the installer (the installer staging plus the repository files it adds);
* ``portable-staging``: ``dist/staging/portable-gui`` (the tree the portable ZIP is made of);
* ``portable-zip`` and ``installer``: the release files, pinned to their ``.sha256`` sidecars;
* ``installer-exe`` / ``portable-exe``: each ``utteran-gui.exe`` alone, to attribute what the
  raw scan cannot read (PyInstaller's embedded archive) to that one file;
* ``installer-pyinstaller`` / ``portable-pyinstaller``: the payload of each exe as read by
  ``pyinstaller_payload.py`` (the pinned PyInstaller's own reader), compared there with
  PyInstaller's build records of the same run.

Incomplete is never clean. The gate passes only when nothing blocks, nothing is refused, and
every unread part is explained by a known embedded payload whose contents were read and
scanned in the same run: the PyInstaller archive of ``utteran-gui.exe``, and the Inno Setup
payload of the installer (not extracted; covered by ``installer-payload`` and the
``installer.iss`` rule check of ``verify.py``). A blocking hit in those raw bytes counts as
explained only where ``embedded.py`` proves its place in the exact layout (#145 review P1),
and the portable ZIP inherits the staging attribution only when every member's SHA-256
equals its staging file's (#145 review P2). The report and summary hold the scanner's
value-free records only (counts, fixed codes, input SHA-256), never names or values.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import shutil
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

from .attribution import (
    Context,
    PayloadValues,
    attribute_file,
    attribute_tree,
    review_labels,
)
from .notices import check_notices
from .verify import (
    BUILD_SITE_PACKAGES,
    RELEASE_DIR,
    STAGING_INSTALLER,
    STAGING_PORTABLE,
    Result,
    installer_payload,
    zip_tree_mismatches,
)

REPORT_SCHEMA = "utteran.release-privacy-gate.v1"
PYINSTALLER_UNREAD = frozenset({"pyinstaller_archive_not_extracted", "pe_overlay_not_extracted"})
INNO_UNREAD = frozenset({"inno_setup_not_extracted", "pe_overlay_not_extracted"})
_SIDECAR = re.compile(r"^([0-9a-f]{64})  ([^\r\n/\\]+)\n$")


def _scanner() -> ModuleType:
    path = Path(__file__).resolve().parents[1] / "public_artifact_scan.py"
    spec = importlib.util.spec_from_file_location("public_artifact_scan", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("public_artifact_scan unavailable")
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return module


def _sidecar_sha(path: Path) -> str | None:
    try:
        match = _SIDECAR.fullmatch(Path(f"{path}.sha256").read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return None
    return match.group(1) if match and match.group(2) == path.name else None


def mirror_installer_payload(root: Path, target: Path) -> int:
    """Copy the installer's [Files] payload to ``target`` (new, empty). Returns file count."""
    text = (root / "packaging" / "installer.iss").read_text(encoding="utf-8-sig")
    payload, problems, rules = installer_payload(root, text)
    if problems or not rules:
        raise RuntimeError("installer payload rules unresolved")
    if target.exists() and any(target.iterdir()):
        raise RuntimeError("payload mirror target is not empty")
    for relative, source in sorted(payload.items()):
        destination = target / Path(*relative.split("/"))
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
    return len(payload)


def _record(report: dict[str, Any]) -> dict[str, Any]:
    record = report["inputs"][0]
    summary = report["summary"]
    return {
        "kind": record.get("kind"),
        "status": record["status"],
        "error": record.get("error"),
        "sha256": record.get("sha256"),
        "size": record.get("size"),
        "unknown": record.get("unknown", {}),
        "blocking": summary["blocking"],
        "review": summary["review"],
        "info": summary["info"],
        "counts_by_detector": summary["counts_by_detector"],
    }


def run_gate(root: Path, temp: Path) -> dict[str, Any]:
    scanner = _scanner()
    version_match = re.search(
        r'^version = "([^"]+)"', (root / "pyproject.toml").read_text(encoding="utf-8"), re.M
    )
    version = version_match.group(1) if version_match else "0.0.0"
    release = root / RELEASE_DIR
    portable_zip = release / f"utteran-portable-{version}.zip"
    installer = release / f"utteran-setup-{version}.exe"
    findings: list[dict[str, str]] = []
    mirror = temp / "installer-payload"
    payload_files = mirror_installer_payload(root, mirror)

    inputs: dict[str, tuple[Path, str | None]] = {
        "installer-payload": (mirror, None),
        "portable-staging": (root / STAGING_PORTABLE, None),
        "portable-zip": (portable_zip, _sidecar_sha(portable_zip)),
        "installer": (installer, _sidecar_sha(installer)),
        "installer-exe": (root / STAGING_INSTALLER / "utteran-gui.exe", None),
        "portable-exe": (root / STAGING_PORTABLE / "utteran-gui.exe", None),
        "installer-pyinstaller": (temp / "pyi-installer", None),
        "portable-pyinstaller": (temp / "pyi-portable", None),
    }
    records: dict[str, dict[str, Any]] = {}
    for label, (path, digest) in inputs.items():
        if label in {"portable-zip", "installer"} and digest is None:
            findings.append({"code": "privacy_sidecar_missing", "subject": label})
            continue
        report = scanner.scan_inputs([path], expect_sha256=[digest] if digest else None)
        records[label] = _record(report)
    for label, record in records.items():
        if record["status"] == "refused":
            findings.append({"code": "privacy_scan_refused", "subject": label})

    def unknown(label: str) -> dict[str, int]:
        return dict(records.get(label, {}).get("unknown", {}))

    payloads: dict[str, dict[str, Any]] = {}
    for flavor in ("installer", "portable"):
        exe_label = f"{flavor}-exe"
        exe_unknown = unknown(exe_label)
        if not set(exe_unknown) <= PYINSTALLER_UNREAD:
            findings.append({"code": "privacy_unexplained_incomplete", "subject": exe_label})
        try:
            summary = json.loads((temp / f"pyi-{flavor}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            summary = {}
        payloads[flavor] = {
            key: summary.get(key)
            for key in ("pkg_entries", "pyz_entries", "files_written", "findings")
        }
        exe_sha = records.get(exe_label, {}).get("sha256")
        payload_record = records.get(f"{flavor}-pyinstaller", {})
        if (
            not summary
            or summary.get("findings")
            or not exe_sha
            or summary.get("exe_sha256") != exe_sha
            or payload_record.get("status") != "complete"
        ):
            findings.append({"code": "privacy_payload_unverified", "subject": f"{flavor}-exe"})
    for label, exe_label in (
        ("installer-payload", "installer-exe"),
        ("portable-staging", "portable-exe"),
        ("portable-zip", "portable-exe"),
    ):
        if label in records and unknown(label) != unknown(exe_label):
            findings.append({"code": "privacy_unexplained_incomplete", "subject": label})
    if "installer" in records and not set(unknown("installer")) <= INNO_UNREAD:
        findings.append({"code": "privacy_unexplained_incomplete", "subject": "installer"})

    # Every blocking hit must be attributed, with proof from this build, to upstream text.
    notice_result = Result()
    site = root / BUILD_SITE_PACKAGES
    for staging in (STAGING_INSTALLER, STAGING_PORTABLE):
        check_notices(root, staging, site if site.is_dir() else None, notice_result)
    notices_verified = not notice_result.findings
    ctx = Context(root, scanner)
    attributed: dict[str, dict[str, int]] = {}
    embedded: dict[str, dict[str, Any]] = {}
    zip_identity: dict[str, int | None] = {}
    # (needle, bucket) of each explained hit in the installer payload mirror, in memory only.
    payload_explained: set[tuple[bytes, str]] = set()
    for label, (path, _digest) in inputs.items():
        record = records.get(label)
        if record is None or not record["blocking"]:
            continue
        flavor = "installer" if label.startswith("installer") else "portable"
        if label == "portable-zip":
            # The attribution of the staging carries over only when every ZIP member, read
            # out, has the SHA-256 of its staging file (#145 review P2) and counts agree.
            mismatches = zip_tree_mismatches(path, root / STAGING_PORTABLE)
            zip_identity[label] = mismatches
            staging_blocking = records.get("portable-staging", {}).get("blocking")
            counts = {"same-as-portable-staging": record["blocking"]}
            if mismatches != 0 or staging_blocking != record["blocking"]:
                counts = {"unexplained": record["blocking"]}
            attributed[label] = counts
            continue
        evidence: dict[str, Any] = {}
        if label in {"installer", "installer-exe", "portable-exe"}:
            kind = "raw-installer" if label == "installer" else "raw-exe"
            payload_values = PayloadValues(
                mirror,
                frozenset(
                    needle
                    for needle, bucket in payload_explained
                    if bucket != "license-notice" or notices_verified
                ),
                scanner,
                notices_verified,
            )
            per = attribute_file(
                ctx,
                path.read_bytes(),
                name=None,
                kind=kind,
                flavor=flavor,
                evidence=evidence,
                attributed=payload_values if label == "installer" else (),
            )
            name_hits = 0
        else:
            kind = "payload" if label.endswith("-pyinstaller") else "staging"
            per, name_hits = attribute_tree(
                ctx,
                path,
                kind=kind,
                flavor=flavor,
                evidence=evidence,
                explained_out=payload_explained if label == "installer-payload" else None,
            )
        if evidence:
            embedded[label] = evidence
            if evidence.get("layout_findings"):
                findings.append({"code": "privacy_embedded_layout_unproven", "subject": label})
        counts = {}
        for (detector, bucket), count in sorted(per.items()):
            if bucket == "license-notice" and not notices_verified:
                bucket = "unexplained"
            counts[f"{detector}:{bucket}"] = counts.get(f"{detector}:{bucket}", 0) + count
        if name_hits:
            counts["name:unexplained"] = name_hits
        attributed[label] = counts
        if sum(counts.values()) != record["blocking"]:
            findings.append({"code": "privacy_attribution_incomplete", "subject": label})
    reviews: dict[str, dict[str, int]] = {}
    for label, kind in (
        ("installer-payload", "staging"),
        ("portable-staging", "staging"),
        ("installer-pyinstaller", "payload"),
    ):
        path = inputs[label][0]
        if label in records and records[label]["review"] and path.is_dir():
            reviews[label] = dict(sorted(review_labels(ctx, path, kind=kind).items()))
    for label, counts in attributed.items():
        if any(
            ":unexplained" in key or key.endswith(":own-code") or key == "unexplained"
            for key in counts
        ):
            findings.append({"code": "privacy_blocking_unexplained", "subject": label})

    report = {
        "schema": REPORT_SCHEMA,
        "status": "FAIL" if findings else "PASS",
        "version": version,
        "installer_payload_files": payload_files,
        "inputs": records,
        "pyinstaller_payloads": payloads,
        "notices_verified": notices_verified,
        "blocking_attribution": attributed,
        "embedded_evidence": embedded,
        "zip_sha256_mismatches": zip_identity,
        "review_by_component": reviews,
        "explained_unread": {
            "exe": sorted(PYINSTALLER_UNREAD),
            "installer": sorted(INNO_UNREAD),
            "installer_covered_by": ["installer-payload", "installer-pyinstaller"],
        },
        "findings": findings,
    }
    text = json.dumps(report)
    for needle in {str(root), root.as_posix(), str(temp), temp.as_posix()}:
        if len(needle) > 3 and needle in text:
            raise RuntimeError("privacy report would contain a build path")
    return report


def summary_markdown(report: dict[str, Any]) -> str:
    lines = [f"### Release privacy gate: {report['status']}", ""]
    for label, record in report["inputs"].items():
        unknown = ",".join(f"{k}x{v}" for k, v in sorted(record["unknown"].items())) or "-"
        lines.append(
            f"- {label}: {record['status']}, sha256 `{record['sha256'] or '-'}`, "
            f"blocking {record['blocking']} / review {record['review']} / info {record['info']}, "
            f"unread {unknown}"
        )
        for detector, count in record["counts_by_detector"].items():
            if not detector.startswith("info:"):
                lines.append(f"  - `{detector}` x{count}")
        for bucket, count in report.get("blocking_attribution", {}).get(label, {}).items():
            lines.append(f"  - blocking from `{bucket}` x{count}")
    for label, evidence in report.get("embedded_evidence", {}).items():
        regions = ", ".join(f"`{k}` x{v}" for k, v in sorted(evidence.get("regions", {}).items()))
        layout = ",".join(evidence.get("layout_findings", [])) or "none"
        where = "; ".join(
            f"{m['detector']} in "
            + (",".join(f"{r['kind']}@{r['offset']}" for r in m["regions"]) or "-")
            for m in evidence.get("matches", [])
        )
        lines.append(f"- embedded layout, {label}: regions {regions or '-'}; findings {layout}")
        if where:
            lines.append(f"  - blocking located: {where}")
    for label, mismatches in report.get("zip_sha256_mismatches", {}).items():
        lines.append(f"- {label}: members differing from staging by SHA-256: {mismatches}")
    for label, counts in report.get("review_by_component", {}).items():
        shown = ", ".join(f"`{key}` x{count}" for key, count in counts.items())
        lines.append(f"- review by component, {label}: {shown}")
    codes = ", ".join(f"`{f['code']}` {f['subject']}" for f in report["findings"]) or "none"
    lines.append(f"- findings: {codes}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--temp", type=Path, required=True, help="dedicated temporary directory")
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--summary", type=Path)
    args = parser.parse_args(argv)
    report = run_gate(args.root.resolve(), args.temp.resolve())
    args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    summary = summary_markdown(report)
    print(summary, end="")
    if args.summary is not None:
        with args.summary.open("a", encoding="utf-8") as handle:
            handle.write(summary)
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
