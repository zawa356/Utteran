"""Deterministic file-level pytest sharding for CI (stdlib only, no pytest-xdist).

Every pytest file under ``tests/`` (``test_*.py`` / ``*_test.py``, pytest's default
``python_files``) is assigned to exactly one of N shards by a stable greedy rule:
files are sorted by (weight desc, path asc) and each goes to the currently lightest
shard (ties: lowest index). Unknown (new) files get ``DEFAULT_WEIGHT``, so a new test
file is always covered without editing this tool; ``WEIGHTS`` only tunes balance.

    python tools/ci_test_shards.py --count 3 --shard 1     # print the shard's files
    python tools/ci_test_shards.py --count 3 --check       # fail unless exact partition
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

DEFAULT_WEIGHT = 2

# Approximate seconds on a Windows runner (CI run 49541940137). Only files that are
# clearly heavier than the default are listed; stale entries for removed files are
# ignored, so the table can only affect balance, never coverage.
WEIGHTS: dict[str, int] = {
    "tests/test_eb_worksets.py": 183,
    "tests/test_setup_diagnostics_101.py": 30,
    "tests/test_public_history_delta.py": 25,
    "tests/test_c2c_deletion.py": 18,
    "tests/test_b6_control.py": 17,
    "tests/test_b8_setup.py": 15,
    "tests/test_b7_jobs.py": 14,
    "tests/test_f_setup.py": 14,
    "tests/test_b9_review_fixes.py": 13,
    "tests/test_worker_client.py": 13,
    "tests/test_g09_startup_guard.py": 12,
    "tests/test_b8_review_fixes.py": 12,
    "tests/test_ui3_s3a_job_harness.py": 12,
    "tests/test_b9_events.py": 11,
    "tests/test_b4_smoke_executor.py": 10,
    "tests/test_b5_settings.py": 10,
}


def discover(root: Path) -> list[str]:
    tests = root / "tests"
    found = {
        path.relative_to(root).as_posix()
        for pattern in ("test_*.py", "*_test.py")
        for path in tests.rglob(pattern)
        if path.is_file()
    }
    return sorted(found)


def assign(files: list[str], count: int, reserve_last: int = 0) -> list[list[str]]:
    """Partition ``files`` into ``count`` shards; ``reserve_last`` preloads the last shard."""
    if count < 1:
        raise ValueError("count must be at least 1")
    shards: list[list[str]] = [[] for _ in range(count)]
    loads = [0] * count
    loads[-1] += max(reserve_last, 0)
    for path in sorted(files, key=lambda f: (-WEIGHTS.get(f, DEFAULT_WEIGHT), f)):
        index = min(range(count), key=lambda i: (loads[i], i))
        shards[index].append(path)
        loads[index] += WEIGHTS.get(path, DEFAULT_WEIGHT)
    return [sorted(shard) for shard in shards]


def verify_partition(files: list[str], shards: list[list[str]]) -> list[str]:
    """Return problems; empty means every file is in exactly one non-empty shard."""
    problems: list[str] = []
    seen: dict[str, int] = {}
    for number, shard in enumerate(shards, start=1):
        if not shard:
            problems.append(f"shard {number} is empty")
        for path in shard:
            if path in seen:
                problems.append(f"{path} is in shards {seen[path]} and {number}")
            seen[path] = number
    problems.extend(f"{path} is in no shard" for path in files if path not in seen)
    problems.extend(f"{path} is not a discovered test file" for path in seen if path not in files)
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--count", type=int, required=True)
    parser.add_argument("--shard", type=int, help="1-based shard to print")
    parser.add_argument("--check", action="store_true", help="verify the exact partition")
    parser.add_argument("--reserve-last", type=int, default=0, help="extra weight, last shard")
    args = parser.parse_args(argv)

    files = discover(args.repo)
    if not files:
        print("no test files discovered", file=sys.stderr)
        return 1
    shards = assign(files, args.count, args.reserve_last)
    problems = verify_partition(files, shards)
    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 1
    if args.check:
        sizes = ", ".join(str(len(shard)) for shard in shards)
        print(f"{len(files)} test files partitioned exactly once into {args.count} shards: {sizes}")
        return 0
    if args.shard is None or not 1 <= args.shard <= args.count:
        parser.error("--shard must be between 1 and --count unless --check is used")
    print("\n".join(shards[args.shard - 1]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
