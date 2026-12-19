"""Command line: validate a corpus, score a hypothesis, adapt results, compare runs.

  python -m tools.research.benchmark_evaluation validate --fixture DIR [--json OUT]
  python -m tools.research.benchmark_evaluation quality --fixture DIR --hypothesis H.json
      [--json OUT]
  python -m tools.research.benchmark_evaluation adapt --input R.json [--format F]
      [--fixture DIR] --json OUT
  python -m tools.research.benchmark_evaluation compare --records A.json [B.json ...]
      [--baseline LABEL] [--json OUT] [--csv OUT] [--markdown OUT]

Inputs are local files given explicitly; nothing is fetched. Outputs are new files (never
overwritten) or stdout, and every output passes the public-value check. Errors are printed
as fixed codes without paths or values. Exit codes: 0 OK, 1 refused/invalid/not
comparable, 2 usage or input error.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from tools.research.benchmark_evaluation import REPORT_SCHEMA
from tools.research.benchmark_evaluation.adapters import FORMATS, adapt
from tools.research.benchmark_evaluation.fixture import (
    FixtureIdentity,
    FixtureValidation,
    validate_fixture,
)
from tools.research.benchmark_evaluation.public import (
    PrivateValueError,
    dumps,
    render_csv,
    render_markdown,
    write_new,
)
from tools.research.benchmark_evaluation.quality import HypothesisError, evaluate_hypothesis
from tools.research.benchmark_evaluation.records import (
    RecordError,
    RunRecord,
    comparability,
    group_records,
    load_record,
)

MAX_INPUT_BYTES = 256 * 1024 * 1024
TABLE_COLUMNS = (
    "group",
    "label",
    "comparable",
    "ok",
    "failed",
    "skipped",
    "invalid",
    "rtf_median",
    "rtf_min",
    "rtf_max",
    "speed_factor_median",
    "wall_median_s",
    "wall_ratio_vs_baseline",
    "cer_median",
    "der_median",
    "reasons",
)


class UsageError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _read_json(path: Path) -> dict[str, Any]:
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_INPUT_BYTES:
            raise UsageError("input_unreadable")
        payload = json.loads(path.read_bytes().decode("utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise UsageError("input_unreadable") from None
    if not isinstance(payload, dict):
        raise UsageError("input_not_object")
    return payload


def _emit(text: str, destination: Path | None) -> None:
    if destination is None:
        sys.stdout.write(text)
        return
    try:
        write_new(destination, text)
    except FileExistsError:
        raise UsageError("output_exists") from None
    except OSError:
        raise UsageError("output_unwritable") from None


def _fixture(path: Path | None) -> tuple[FixtureValidation | None, FixtureIdentity | None]:
    if path is None:
        return None, None
    validation = validate_fixture(path)
    if not validation.valid or validation.fixture is None:
        raise UsageError("fixture_invalid:" + ",".join(sorted(set(validation.errors))))
    return validation, validation.fixture.identity


def command_validate(args: argparse.Namespace) -> int:
    validation = validate_fixture(args.fixture)
    _emit(dumps(validation.as_dict()), args.json)
    return 0 if validation.valid else 1


def command_quality(args: argparse.Namespace) -> int:
    validation = validate_fixture(args.fixture)
    if not validation.valid or validation.fixture is None:
        raise UsageError("fixture_invalid:" + ",".join(sorted(set(validation.errors))))
    try:
        report = evaluate_hypothesis(validation.fixture, _read_json(args.hypothesis))
    except HypothesisError as exc:
        raise UsageError(exc.code) from None
    _emit(dumps(report), args.json)
    return 0 if report["status"] == "ok" else 1


def command_adapt(args: argparse.Namespace) -> int:
    _validation, identity = _fixture(args.fixture)
    records = adapt(_read_json(args.input), identity, args.format)
    payload = {
        "schema": REPORT_SCHEMA,
        "kind": "records",
        "fixture": None if identity is None else identity.as_dict(),
        "records": [record.payload for record in records],
        "invalid": [
            {"index": index, "errors": record.errors}
            for index, record in enumerate(records)
            if not record.valid
        ],
    }
    _emit(dumps(payload), args.json)
    return 0


def _load_records(paths: Sequence[Path]) -> list[RunRecord]:
    records: list[RunRecord] = []
    for path in paths:
        payload = _read_json(path)
        raw = payload.get("records")
        if not isinstance(raw, list):
            raise UsageError("records_missing")
        records.extend(load_record(item) for item in raw)
    return records


def compare(records: Sequence[RunRecord], baseline_label: str | None = None) -> dict[str, Any]:
    groups = group_records(records)
    if not groups:
        raise UsageError("no_records")
    if baseline_label is None:
        baseline = groups[0]
    else:
        matches = [g for g in groups if g.label == baseline_label]
        if len(matches) != 1:
            raise UsageError("baseline_not_unique")
        baseline = matches[0]
    base_summary = baseline.summary()
    entries = []
    rows = []
    for index, group in enumerate(groups):
        summary = group.summary()
        # The baseline is checked against itself so that its own defects (mock run, unverified
        # fixture binding, no successful run) also mark it as not a performance comparison.
        reasons = comparability(baseline, group)
        comparable = not reasons
        ratio: Any = None
        base_wall = base_summary["wall_seconds"]["median"]
        wall = summary["wall_seconds"]["median"]
        if (
            comparable
            and group is not baseline
            and isinstance(base_wall, float)
            and isinstance(wall, float)
            and base_wall > 0
        ):
            ratio = round(wall / base_wall, 6)
        entries.append(
            {
                "group": index,
                "baseline": group is baseline,
                "comparable_with_baseline": comparable,
                "not_comparable_reasons": reasons,
                "wall_ratio_vs_baseline": ratio,
                **summary,
            }
        )
        quality = summary["quality"]
        rows.append(
            {
                "group": index,
                "label": summary["label"] + (" (baseline)" if group is baseline else ""),
                "comparable": "yes" if comparable else "no",
                **summary["counts"],
                "rtf_median": summary["rtf"]["median"],
                "rtf_min": summary["rtf"]["min"],
                "rtf_max": summary["rtf"]["max"],
                "speed_factor_median": summary["speed_factor"]["median"],
                "wall_median_s": wall,
                "wall_ratio_vs_baseline": ratio,
                "cer_median": quality.get("cer", {}).get("median"),
                "der_median": quality.get("der", {}).get("median"),
                "reasons": reasons,
            }
        )
    return {
        "schema": REPORT_SCHEMA,
        "kind": "comparison",
        "definitions": {
            "rtf": "wall_seconds / audio_seconds (lower is faster)",
            "speed_factor": "audio_seconds / wall_seconds (higher is faster)",
            "stage_sum_seconds": (
                "sum of stage times, only for stage_coverage=complete runs with every stage "
                "measured; not the total, stages may overlap"
            ),
            "stage_sum_excluded_runs": "successful runs with partial or undeclared coverage",
            "parallel_overlap_seconds": "complete stage sum minus wall, stages_parallel only",
            "comparable": (
                "every required setting, environment key and model state known and equal, "
                "real inference, verified fixture, no cache reuse; unknown is not comparable"
            ),
            "memory": "max per declared measurement scope; scopes are never merged",
        },
        "baseline_group": groups.index(baseline),
        "groups": entries,
        "table": rows,
    }


def command_compare(args: argparse.Namespace) -> int:
    report = compare(_load_records(args.records), args.baseline)
    rows = report["table"]
    _emit(dumps(report), args.json)
    if args.csv:
        _emit(render_csv(rows, TABLE_COLUMNS), args.csv)
    if args.markdown:
        notes = [
            "RTF = wall/audio (lower is faster); speed factor = audio/wall.",
            "Groups marked comparable=no are not a performance comparison; see reasons.",
        ]
        _emit(render_markdown(rows, TABLE_COLUMNS, notes), args.markdown)
    return 0 if all(row["comparable"] == "yes" for row in rows) else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="benchmark_evaluation", description=__doc__.splitlines()[0]
    )
    commands = parser.add_subparsers(dest="command", required=True)
    validate = commands.add_parser("validate", help="validate a #116 corpus directory")
    validate.add_argument("--fixture", type=Path, required=True)
    validate.add_argument("--json", type=Path)
    validate.set_defaults(handler=command_validate)
    quality = commands.add_parser("quality", help="score one hypothesis JSON")
    quality.add_argument("--fixture", type=Path, required=True)
    quality.add_argument("--hypothesis", type=Path, required=True)
    quality.add_argument("--json", type=Path)
    quality.set_defaults(handler=command_quality)
    adapt_parser = commands.add_parser("adapt", help="convert an existing result JSON to records")
    adapt_parser.add_argument("--input", type=Path, required=True)
    adapt_parser.add_argument("--format", choices=FORMATS, default="auto")
    adapt_parser.add_argument("--fixture", type=Path)
    adapt_parser.add_argument("--json", type=Path)
    adapt_parser.set_defaults(handler=command_adapt)
    compare_parser = commands.add_parser("compare", help="group, aggregate and compare records")
    compare_parser.add_argument("--records", type=Path, nargs="+", required=True)
    compare_parser.add_argument("--baseline", help="label of the baseline group")
    compare_parser.add_argument("--json", type=Path)
    compare_parser.add_argument("--csv", type=Path)
    compare_parser.add_argument("--markdown", type=Path)
    compare_parser.set_defaults(handler=command_compare)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.handler(args))
    except (UsageError, RecordError, PrivateValueError) as exc:
        print(f"error: {getattr(exc, 'code', 'error')}", file=sys.stderr)
        return 2
