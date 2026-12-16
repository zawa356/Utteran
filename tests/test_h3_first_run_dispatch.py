"""UX-021 / H1-22: the first-run Start runs the setup once, without resuming other work.

The store resumes dispatch inside the start transaction only for a true first installation
(no job or successful operation ever, nothing else queued/active/awaiting recovery, and the
pause came from startup recovery). Every other case keeps the existing explicit resume.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest

from test_b7_jobs import Clock
from test_b8_setup import World, approve, key, make_store, plan, queued_setup, run_once
from utteran_contracts.control import ProcessIdentity
from utteran_contracts.setup import SetupStart
from utteran_control.errors import ControlError, ErrorCode
from utteran_control.recovery import Liveness
from utteran_control.store import IdempotencyScope


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


@pytest.fixture
def store(tmp_path: Path) -> Any:
    return make_store(tmp_path / "control" / "operations.sqlite3", Clock())


class _Gone:
    def check(self, process: ProcessIdentity) -> Liveness:
        return Liveness.GONE


def _restart(store: Any) -> None:
    """Startup recovery as the GUI does on every launch: dispatch paused."""
    store.recover(_Gone())
    assert store.queue().dispatch == "paused"


def _start(store: Any, world: Any, *, first_run: bool | None, k: str | None = None) -> Any:
    approval = approve(store, world, plan(store, world))
    body: dict[str, Any] = {
        "schema_version": 1,
        "plan_ref": {"id": approval.body["plan_id"], "revision": approval.body["plan_revision"]},
        "approval_id": approval.body["id"],
    }
    if first_run is not None:
        body["first_run_dispatch"] = first_run
    scope = IdempotencyScope("/api/v1/setup-operations", k or key("start"))
    return store.start_operation(
        scope,
        store.setup_digest(body),
        SetupStart.model_validate(body),
        fingerprint=world.observer.observe().fingerprint,
    ), (scope, body)


def test_true_first_run_start_runs_the_setup_once(store, world) -> None:
    _restart(store)
    revision = store.queue().revision
    accepted, _ = _start(store, world, first_run=True)
    queue = store.queue()
    assert queue.dispatch == "running"
    assert queue.revision == revision + 2  # submitted + resumed, in one transaction
    candidate = store.next_dispatchable()
    assert candidate is not None and candidate[0] == accepted.body["id"]


def test_without_the_flag_the_queue_stays_paused(store, world) -> None:
    _restart(store)
    _start(store, world, first_run=None)
    assert store.queue().dispatch == "paused"
    assert store.next_dispatchable() is None
    _start(store, world, first_run=False)
    assert store.queue().dispatch == "paused"


def test_lost_response_and_double_click_replay_without_a_second_change(store, world) -> None:
    _restart(store)
    k = key("dbl")
    first, (scope, body) = _start(store, world, first_run=True, k=k)
    revision = store.queue().revision
    again = store.start_operation(
        scope,
        store.setup_digest(body),
        SetupStart.model_validate(body),
        fingerprint=world.observer.observe().fingerprint,
    )
    assert again.replayed and again.body == first.body
    assert store.queue().revision == revision
    assert len(store.queue().items) == 1


def test_pause_by_the_person_is_respected(store, world) -> None:
    _restart(store)
    store.set_dispatch(store.queue().revision, "running")
    store.set_dispatch(store.queue().revision, "paused")  # the person paused it
    _start(store, world, first_run=True)
    assert store.queue().dispatch == "paused"


def test_existing_queued_or_held_work_is_never_resumed(store, world) -> None:
    _restart(store)
    earlier = queued_setup(store, world)  # waits, unflagged
    _start(store, world, first_run=True)
    assert store.queue().dispatch == "paused"
    _restart(store)  # the waiting setups are now held by recovery
    assert store.get_setup(earlier.body["id"]).held
    _start(store, world, first_run=True)
    assert store.queue().dispatch == "paused"
    assert store.next_dispatchable() is None


def test_after_a_successful_setup_it_is_not_a_first_run(store, world) -> None:
    queued_setup(store, world)
    run_once(store, world)  # fresh store: dispatch running
    _restart(store)
    _start(store, world, first_run=True)
    assert store.queue().dispatch == "paused"


def test_a_cancelled_earlier_attempt_still_counts_as_first_run(store, world) -> None:
    _restart(store)
    earlier = queued_setup(store, world)
    view = store.get_setup(earlier.body["id"])
    store.cancel_setup(
        view.id,
        view.revision,
        IdempotencyScope(f"/api/v1/setup-operations/{view.id}/cancel", key("can")),
    )
    _start(store, world, first_run=True)
    assert store.queue().dispatch == "running"


def test_an_existing_job_or_recovery_record_blocks_it(store, world) -> None:
    _restart(store)
    with sqlite3.connect(store.path) as db:
        db.execute(
            "INSERT INTO operations VALUES "
            "('job_synthetic','job','failed',1,'user_cancel',NULL,'t','t')"
        )
    _start(store, world, first_run=True)
    assert store.queue().dispatch == "paused"


def test_unknown_pause_origin_fails_closed(store, world) -> None:
    _restart(store)
    with sqlite3.connect(store.path) as db:  # history compacted: origin no longer known
        # Synthetic copy of a compaction (the trigger only guards normal writers).
        db.execute("DROP TRIGGER outbox_immutable_DELETE")
        db.execute("DELETE FROM outbox WHERE type = 'queue_changed'")
    _start(store, world, first_run=True)
    assert store.queue().dispatch == "paused"


def test_a_rejected_start_leaves_the_queue_untouched(store, world) -> None:
    _restart(store)
    approval = approve(store, world, plan(store, world))
    body: dict[str, Any] = {
        "schema_version": 1,
        "plan_ref": {"id": approval.body["plan_id"], "revision": approval.body["plan_revision"]},
        "approval_id": approval.body["id"],
        "first_run_dispatch": True,
    }
    before = store.queue()
    with pytest.raises(ControlError) as excinfo:  # inventory changed since the review
        store.start_operation(
            IdempotencyScope("/api/v1/setup-operations", key("stale")),
            store.setup_digest(body),
            SetupStart.model_validate(body),
            fingerprint="0" * 64,
        )
    assert excinfo.value.code is ErrorCode.INVENTORY_STALE
    after = store.queue()
    assert (after.dispatch, after.revision, after.items) == ("paused", before.revision, ())


def test_a_pause_by_the_person_survives_a_later_recovery_hold(store, world) -> None:
    """Owner review P1: recovery re-emits recovery_paused when it only holds waiting items."""
    store.set_dispatch(store.queue().revision, "paused")  # fresh store: the person pauses
    earlier = queued_setup(store, world)  # waits behind the pause
    _restart(store)  # holds it and records recovery_paused, dispatch already paused
    view = store.get_setup(earlier.body["id"])
    store.cancel_setup(
        view.id,
        view.revision,
        IdempotencyScope(f"/api/v1/setup-operations/{view.id}/cancel", key("can")),
    )
    _start(store, world, first_run=True)
    assert store.queue().dispatch == "paused"


def test_a_resume_before_the_restart_still_counts_as_recovery_pause(store, world) -> None:
    store.set_dispatch(store.queue().revision, "paused")
    store.set_dispatch(store.queue().revision, "running")  # the person resumed it again
    _restart(store)
    _start(store, world, first_run=True)
    assert store.queue().dispatch == "running"
