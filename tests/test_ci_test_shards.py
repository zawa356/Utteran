"""The CI pytest shards must cover every test file exactly once."""

from __future__ import annotations

import runpy
from pathlib import Path

ROOT = Path(__file__).parents[1]
TOOL = runpy.run_path(str(ROOT / "tools" / "ci_test_shards.py"))
RESERVE = 50  # keep in sync with .github/workflows/ci.yml windows-tests


def test_real_tree_is_partitioned_exactly_once() -> None:
    files = TOOL["discover"](ROOT)
    assert "tests/test_ci_test_shards.py" in files
    for count in (1, 2, 3, 4):
        shards = TOOL["assign"](files, count, RESERVE)
        assert TOOL["verify_partition"](files, shards) == []
        assert sorted(f for shard in shards for f in shard) == files


def test_assignment_is_deterministic_and_handles_new_files() -> None:
    files = [f"tests/test_new_{i}.py" for i in range(7)] + ["tests/test_eb_worksets.py"]
    first = TOOL["assign"](files, 3)
    assert first == TOOL["assign"](list(reversed(files)), 3)
    assert TOOL["verify_partition"](files, first) == []


def test_verify_partition_detects_omission_duplicate_and_empty() -> None:
    files = ["tests/test_a.py", "tests/test_b.py"]
    verify = TOOL["verify_partition"]
    assert verify(files, [["tests/test_a.py"], ["tests/test_b.py"]]) == []
    assert verify(files, [["tests/test_a.py"], []])
    assert verify(files, [["tests/test_a.py", "tests/test_b.py"], ["tests/test_b.py"]])
    assert verify(files, [["tests/test_a.py", "tests/test_gone.py"], ["tests/test_b.py"]])
