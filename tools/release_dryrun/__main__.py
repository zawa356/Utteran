"""CLI: ``python -m tools.release_dryrun --root . --facts F --expected-commit SHA --report R``."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .verify import summary_markdown, verify


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True, help="checkout that ran build.ps1")
    parser.add_argument("--facts", type=Path, required=True, help="toolchain/source facts JSON")
    parser.add_argument("--expected-commit", required=True, help="commit the run must have built")
    parser.add_argument("--report", type=Path, required=True, help="value-free JSON report")
    parser.add_argument("--summary", type=Path, help="append a Markdown summary here")
    parser.add_argument(
        "--notices",
        action="store_true",
        help="also verify THIRD_PARTY_LICENSES of both staging trees (sprint 2)",
    )
    args = parser.parse_args(argv)
    try:
        facts = json.loads(args.facts.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        print("release-dryrun: facts unreadable", file=sys.stderr)
        return 2
    if not isinstance(facts, dict):
        print("release-dryrun: facts must be a JSON object", file=sys.stderr)
        return 2
    report = verify(args.root.resolve(), facts, args.expected_commit, notices=args.notices)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    summary = summary_markdown(report)
    print(summary, end="")
    if args.summary is not None:
        with args.summary.open("a", encoding="utf-8") as handle:
            handle.write(summary)
    for finding in report["findings"]:
        print(f"release-dryrun finding: {finding['code']} {finding['subject']}")
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
