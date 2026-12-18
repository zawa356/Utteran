"""D2 research runner: sequential vs parallel synthetic stage children on one input.

Measures orchestration only: the synthetic stages do no inference, so the numbers are
child start-up, protocol, validation and merge/export overhead on this machine. They are
never a product speed claim. Parallel mode runs only with the explicit research flag.

  uv run python -m tools.research.d2_parallel --root <dir outside the checkout> \
      --seconds 8 --iterations 3 --enable-parallel-research --json d2.json

Every iteration runs sequential then parallel on the same input, the same synthetic
stage settings and the same interpreter, each in a fresh work root and commit root.
Published values are durations, codes and booleans only (no PIDs, paths or contents).
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import sys
import time
from pathlib import Path
from typing import Any

from tools.research.d2_parallel.harness import (
    UNKNOWN,
    Mode,
    PairOutcome,
    ResultCommit,
    StageSettings,
    comparable,
    fix_input,
    run_pair,
    settings_record,
    write_synthetic_wav,
)
from utteran import __version__
from utteran.memory import measure_peak


def _one(
    audio: Path, settings: StageSettings, root: Path, mode: Mode
) -> tuple[PairOutcome, dict[str, Any]]:
    started = time.perf_counter()
    fixed = fix_input(audio)  # the "audio" step: normalized-input check + digest
    audio_seconds = time.perf_counter() - started
    with measure_peak() as peak:
        outcome = run_pair(fixed, settings, root / "work", mode=mode, commit=ResultCommit(root))
    record = outcome.public()
    record["audio_step_seconds"] = round(audio_seconds, 4)
    total = audio_seconds + outcome.wall_seconds
    record["total_wall_seconds"] = round(total, 4)
    record["rtf"] = round(total / fixed.seconds, 4)
    record["process_tree_peak_mib"] = (
        UNKNOWN if peak.peak_bytes is None else round(peak.peak_bytes / 2**20, 1)
    )
    return outcome, record


def _median(values: list[float]) -> float | str:
    return round(statistics.median(values), 4) if values else UNKNOWN


def measure(
    root: Path, seconds: float, iterations: int, parallel: bool, settings: StageSettings
) -> dict[str, Any]:
    root = root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    audio = write_synthetic_wav(root / "input.wav", seconds)
    runs: list[dict[str, Any]] = []
    identical: list[bool] = []
    for index in range(iterations):
        sequential, record = _one(audio, settings, root / f"run-{index}-sequential", "sequential")
        runs.append({"iteration": index, **record})
        if not parallel:
            continue
        concurrent, record = _one(audio, settings, root / f"run-{index}-parallel", "parallel")
        runs.append({"iteration": index, **record})
        if sequential.result is not None and concurrent.result is not None:
            identical.append(comparable(sequential.result) == comparable(concurrent.result))
        else:
            identical.append(False)

    def walls(mode: str) -> list[float]:
        return [
            run["total_wall_seconds"]
            for run in runs
            if run["mode"] == mode and run["status"] == "succeeded"
        ]

    def stage_seconds(mode: str, stage: str) -> list[float]:
        return [
            run["stages"][stage]["seconds"]
            for run in runs
            if run["mode"] == mode and run["status"] == "succeeded" and stage in run["stages"]
        ]

    seq, par = walls("sequential"), walls("parallel")
    summary: dict[str, Any] = {
        "sequential_wall_median": _median(seq),
        "parallel_wall_median": _median(par),
        "speedup_median": (
            round(statistics.median(seq) / statistics.median(par), 3) if seq and par else UNKNOWN
        ),
        "results_identical": all(identical) if identical else UNKNOWN,
    }
    if seq:
        # Derived, not measured: audio + max(asr, diarization) + merge/export from the
        # uncontended sequential runs. A floor for the orchestration, not a target.
        audio_step = statistics.median(
            [r["audio_step_seconds"] for r in runs if r["mode"] == "sequential"]
        )
        merges = [
            r["merge_export_seconds"]
            for r in runs
            if r["mode"] == "sequential" and r["status"] == "succeeded"
        ]
        stage_medians = [
            statistics.median(values)
            for stage in settings.required_stages()
            if (values := stage_seconds("sequential", stage))
        ]
        summary["derived_lower_bound_seconds"] = round(
            audio_step + max(stage_medians) + statistics.median(merges), 4
        )
    return {
        "kind": "d2-synthetic-orchestration",
        "claim": "synthetic stages only; overhead measurement, not a product speed result",
        "environment": {
            "utteran_version": __version__,
            "python": platform.python_version(),
            "platform": platform.system(),
            "machine": platform.machine(),
            "cpu_count": os.cpu_count(),
        },
        "input_seconds": seconds,
        "settings": settings_record(settings),
        "iterations": iterations,
        "runs": runs,
        "summary": summary,
        "not_run": [
            "real ASR/pyannote stages",
            "CUDA/XPU",
            "GPU memory (always unknown here)",
            "60-minute quality",
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True, help="private experiment dir")
    parser.add_argument("--seconds", type=float, default=8.0)
    parser.add_argument("--iterations", type=int, default=3)
    parser.add_argument("--no-diarization", action="store_true")
    parser.add_argument(
        "--enable-parallel-research",
        action="store_true",
        help="also run the parallel mode (research only; never a product setting)",
    )
    parser.add_argument("--json", type=Path)
    args = parser.parse_args(argv)
    if not 1 <= args.iterations <= 10 or not 0.5 <= args.seconds <= 600:
        parser.error("iterations must be 1-10 and seconds 0.5-600")
    report = measure(
        args.root,
        args.seconds,
        args.iterations,
        args.enable_parallel_research,
        StageSettings(diarization_enabled=not args.no_diarization),
    )
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.json is not None:
        args.json.write_text(text + "\n", encoding="utf-8")
    print(text)
    failed = [run for run in report["runs"] if run["status"] != "succeeded"]
    return 1 if failed or report["summary"]["results_identical"] is False else 0


if __name__ == "__main__":
    sys.exit(main())
