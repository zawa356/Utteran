"""H2-C: no setup child path may finalize without explicit descendant-exit evidence.

Synthetic fixtures only (isolated tmp roots, real throwaway ``python -c`` children).
Every ``ChildUnconfirmed`` raised by ``ProcessChildRunner`` must carry
``descendants_unverified=True`` unless the exit was positively observed, so recovery
keeps the shared heavy slot even after the direct PID disappears.
"""

from __future__ import annotations

import contextlib
import os
import signal
import sys
from pathlib import Path
from typing import Any

import pytest

from test_b8_review_fixes import FLOOD, _broken_factory, run_child
from test_b8_setup import make_store, queued_setup
from test_f_setup import TURBO, SmokeWorld, _model_ok, smoke_executor, verify_request
from utteran_control.recovery import Liveness
from utteran_gui.setup_executor import (
    ChildOutputError,
    ChildUnconfirmed,
    ProcessChildRunner,
)

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups")
SLEEP = "import time; time.sleep(60)"


def _kill_group(process: Any) -> None:
    raw = getattr(process, "inner", process)
    if os.name != "nt":
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(raw.pid, signal.SIGKILL)
    with contextlib.suppress(Exception):
        raw.kill()
    with contextlib.suppress(Exception):
        raw.wait(10)


def test_reader_failure_with_live_child_marks_descendants_unverified(tmp_path: Path) -> None:
    code = f"import sys, time\nsys.stdout.write('o' * {FLOOD}); sys.stdout.flush(); time.sleep(60)"
    error, spawned = run_child(code, tmp_path, popen_factory=_broken_factory)
    try:
        assert isinstance(error, ChildUnconfirmed)
        assert error.descendants_unverified is True
        assert spawned[0].poll() is None
    finally:
        _kill_group(spawned[0])


def test_on_spawn_failure_with_live_child_marks_descendants_unverified(tmp_path: Path) -> None:
    # The child survives the stop attempt (stop is neutralised), so exit is unconfirmed.
    def boom(process: Any) -> None:
        raise RuntimeError("store unavailable")

    runner = ProcessChildRunner()
    import utteran_gui.setup_executor as module

    original = module._stop
    module._stop = lambda process: None  # type: ignore[assignment]
    spawned: list[Any] = []

    def record(process: Any) -> None:
        spawned.append(process)
        boom(process)

    try:
        with pytest.raises(ChildUnconfirmed) as caught:
            runner.run(
                [sys.executable, "-c", SLEEP],
                cwd=tmp_path,
                env={k: v for k, v in os.environ.items() if k in ("PATH", "SYSTEMROOT")},
                on_spawn=record,
                capture_status=False,
            )
    finally:
        module._stop = original  # type: ignore[assignment]
        for process in spawned:
            _kill_group(process)
    assert caught.value.descendants_unverified is True


@posix_only
def test_on_spawn_failure_with_proven_empty_group_is_ordinary_failure(tmp_path: Path) -> None:
    def boom(process: Any) -> None:
        raise RuntimeError("store unavailable")

    error, spawned = run_child(SLEEP, tmp_path, on_spawn=boom)
    assert isinstance(error, RuntimeError)
    assert spawned[0].poll() is not None


@posix_only
def test_reader_failure_after_exit_with_empty_group_is_ordinary_failure(tmp_path: Path) -> None:
    error, spawned = run_child("print('x')", tmp_path, popen_factory=_broken_factory)
    assert isinstance(error, ChildOutputError)
    assert not isinstance(error, ChildUnconfirmed)
    assert spawned[0].poll() is not None


class _LiveReaderRunner:
    """Real runner against a real child + descendant whose stdout reader fails."""

    def __init__(self, delegate: Any, marker: Path) -> None:
        self.delegate = delegate
        self.marker = marker
        self.spawned: list[Any] = []

    def run(self, argv: list[str], **kwargs: Any) -> Any:
        if argv[-2:] != ["utteran.capabilities.smoke", "run"]:
            return self.delegate.run(argv, **kwargs)
        code = (
            "import subprocess, sys, time\n"
            "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], "
            "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
            f"open({str(self.marker)!r}, 'w').write(str(p.pid))\n"
            "time.sleep(60)\n"
        )
        user_spawn = kwargs.pop("on_spawn")

        def on_spawn(process: Any) -> None:
            self.spawned.append(process)
            user_spawn(process)

        return ProcessChildRunner(_broken_factory).run(
            [sys.executable, "-c", code],
            on_spawn=on_spawn,
            **{**kwargs, "stdin": None},
        )


@posix_only
def test_live_child_then_direct_pid_gone_keeps_slot_across_recovery(tmp_path: Path) -> None:
    world = SmokeWorld(tmp_path)
    world.install("cpu")
    _model_ok(world, TURBO)
    store = make_store(tmp_path / "ops.sqlite3")
    op = queued_setup(store, world, verify_request()).body["id"]
    marker = tmp_path / "descendant.pid"
    ex = smoke_executor(store, world)
    inner = _LiveReaderRunner(world, marker)
    ex.runner = inner  # type: ignore[assignment]
    candidate = store.next_dispatchable()
    assert candidate is not None
    from utteran_gui.process_verifier import current_owner

    try:
        ex.dispatch(*candidate, current_owner())
        before = store.get_setup(op)
        # The reader failed while the child lived: unverified, not a plain termination failure.
        assert before.status == "running"
        assert before.recovery_required == "recovery_launch_unconfirmed"

        # The direct child now disappears, but the descendant keeps the group alive.
        direct = inner.spawned[0].inner
        direct.kill()
        direct.wait(10)
        assert marker.exists()

        class Verifier:
            def check(self, _identity: Any) -> Liveness:
                return Liveness.GONE

        restarted = make_store(store.path)
        assert op in restarted.recover(Verifier()).recovery_required
        assert restarted.active_job() is not None
    finally:
        for process in inner.spawned:
            _kill_group(process)
        if marker.exists():
            with contextlib.suppress(OSError):
                os.kill(int(marker.read_text()), signal.SIGKILL)
