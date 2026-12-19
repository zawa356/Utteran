"""D2 research PoC (tools/research/d2_parallel): synthetic stages only, no models or GPU.

Pure tests (budget mock, requests, cache, commit) run without child processes; the
process tests start real synthetic stage children through the D1-A launcher.
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import os
import subprocess
import sys
import threading
import time
import wave
from pathlib import Path

import pytest

from utteran.errors import ChildExitUnconfirmedError
from utteran.pipeline import _merge_result
from utteran.stages.contract import (
    DiarizationPayload,
    StageName,
    StageRequest,
    TranscriptionPayload,
)
from utteran.types import CancelToken

sys.path.insert(0, str(Path(__file__).parents[1]))  # the research tool is not installed
from tools.research.d2_parallel import harness
from tools.research.d2_parallel.budget import StageNeed, decide
from tools.research.d2_parallel.harness import (
    FixedInput,
    ResultCommit,
    StageCache,
    StageSettings,
    build_requests,
    comparable,
    fix_input,
    run_pair,
    stage_settings_digest,
    write_synthetic_wav,
)

LINUX = sys.platform.startswith("linux")


@pytest.fixture
def fixed(tmp_path: Path) -> FixedInput:
    return fix_input(write_synthetic_wav(tmp_path / "input.wav", 2.0))


def _settings(**overrides: object) -> StageSettings:
    values: dict[str, object] = {
        "timeout_seconds": 60.0,
        "cancel_grace_seconds": 1.0,
        "exit_grace_seconds": 5.0,
    }
    values.update(overrides)
    return StageSettings(**values)  # type: ignore[arg-type]


# --- Pure: budget mock -------------------------------------------------------------------

GIB = 2**30


@pytest.mark.parametrize(
    ("needs", "free", "expected"),
    [
        (
            [StageNeed("asr", "cuda:0", False, GIB), StageNeed("diarization", "cuda:0", True, GIB)],
            {"cuda:0": 8 * GIB},
            ("refuse", "stage_not_prepared"),
        ),
        (
            [StageNeed("asr", "cuda:0", True, 9 * GIB), StageNeed("diarization", "cpu", True, GIB)],
            {"cuda:0": 8 * GIB, "cpu": 8 * GIB},
            ("refuse", "known_insufficient"),
        ),
        (
            [StageNeed("asr", "cuda:0", True, None), StageNeed("diarization", "cuda:0", True, GIB)],
            {"cuda:0": 8 * GIB},
            ("sequential", "unknown_budget"),
        ),
        (
            # Different devices do not make unknown safe.
            [StageNeed("asr", "cuda:0", True, GIB), StageNeed("diarization", "xpu:0", True, GIB)],
            {"cuda:0": 8 * GIB, "xpu:0": None},
            ("sequential", "unknown_budget"),
        ),
        (
            [
                StageNeed("asr", "cuda:0", True, 5 * GIB),
                StageNeed("diarization", "cuda:0", True, 4 * GIB),
            ],
            {"cuda:0": 8 * GIB},
            ("sequential", "sum_exceeds_budget"),
        ),
        (
            [
                StageNeed("asr", "cuda:0", True, 5 * GIB),
                StageNeed("diarization", "cpu", True, 4 * GIB),
            ],
            {"cuda:0": 8 * GIB, "cpu": 8 * GIB},
            ("parallel", "both_fit"),
        ),
        (
            [
                StageNeed("asr", "cuda:0", True, 3 * GIB),
                StageNeed("diarization", "cuda:0", True, 4 * GIB),
            ],
            {"cuda:0": 8 * GIB},
            ("parallel", "both_fit"),
        ),
        (
            [StageNeed("asr", "cpu", True, GIB)],
            {"cpu": 8 * GIB},
            ("sequential", "single_stage"),
        ),
    ],
)
def test_budget_mock_decisions(
    needs: list[StageNeed], free: dict[str, int | None], expected: tuple[str, str]
) -> None:
    verdict = decide(needs, free)
    assert (verdict.decision, verdict.reason) == expected


def test_budget_mock_needs_stages() -> None:
    with pytest.raises(ValueError):
        decide([], {})


# --- Pure: input, requests, cache, commit ------------------------------------------------


def test_requests_share_one_fixed_input_and_digest(fixed: FixedInput) -> None:
    requests = build_requests(fixed, _settings())
    assert set(requests) == {"asr", "diarization"}
    assert {(r.audio_path, r.audio_sha256) for r in requests.values()} == {
        (str(fixed.path), fixed.sha256)
    }
    assert requests["asr"].request_id != requests["diarization"].request_id
    assert set(build_requests(fixed, _settings(diarization_enabled=False))) == {"asr"}


def test_settings_digest_ignores_identity_but_not_settings(fixed: FixedInput) -> None:
    first = build_requests(fixed, _settings())["asr"]
    second = build_requests(fixed, _settings())["asr"]
    changed = build_requests(fixed, _settings(asr_model="synthetic-noisy"))["asr"]
    assert stage_settings_digest(first) == stage_settings_digest(second)
    assert stage_settings_digest(first) != stage_settings_digest(changed)


def test_fix_input_refuses_unnormalized_audio(tmp_path: Path) -> None:
    path = tmp_path / "stereo.wav"
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(2)
        wav.setsampwidth(2)
        wav.setframerate(44_100)
        wav.writeframes(b"\0\0\0\0" * 100)
    with pytest.raises(ValueError):
        fix_input(path)


def _raw(request: StageRequest, **overrides: object) -> dict[str, object]:
    """A valid synthetic stage result for ``request`` (process-free tests)."""
    identity = {"backend": request.backend, "model_id": request.model, "device": request.device}
    if request.stage == "asr":
        data: dict[str, object] = {
            **identity,
            "segments": [{"start": 0.0, "end": 1.0, "text": "合成"}],
            "language": "ja",
            "duration": 1.0,
        }
    else:
        data = {
            **identity,
            "turns": [{"start": 0.0, "end": 1.0, "speaker": "SPEAKER_00"}],
            "exclusive_turns": None,
            "num_speakers": 1,
        }
    data.update(overrides)
    return data


def test_cache_reuses_only_matching_input_and_settings(tmp_path: Path, fixed: FixedInput) -> None:
    cache = StageCache(tmp_path / "cache")
    request = build_requests(fixed, _settings())["asr"]
    payload = TranscriptionPayload.model_validate(_raw(request))
    cache.store(request, payload)
    assert cache.load(request) == payload
    assert cache.load(build_requests(fixed, _settings())["asr"]) == payload  # new request ID
    other_input = dataclasses.replace(fixed, sha256="b" * 64)
    assert cache.load(build_requests(other_input, _settings())["asr"]) is None
    other_settings = build_requests(fixed, _settings(word_timestamps=False))["asr"]
    assert cache.load(other_settings) is None
    assert cache.load(build_requests(fixed, _settings())["diarization"]) is None
    assert not list((tmp_path / "cache").glob(".*.tmp"))  # atomic write left no temp file


def test_cache_ignores_corrupt_invalid_or_foreign_records(
    tmp_path: Path, fixed: FixedInput
) -> None:
    cache = StageCache(tmp_path / "cache")
    request = build_requests(fixed, _settings())["asr"]
    path = tmp_path / "cache" / "asr.json"
    path.write_text("{not json", encoding="utf-8")
    assert cache.load(request) is None
    key = {
        "stage": "asr",
        "input_sha256": fixed.sha256,
        "settings_digest": stage_settings_digest(request),
    }
    path.write_text(json.dumps({**key, "payload": {"backend": "x"}}), encoding="utf-8")
    assert cache.load(request) is None
    # Matching key, valid shape, but another model/device than the request: not reused.
    for field_name, value in (("model_id", "synthetic-noisy"), ("device", "cuda:0")):
        record = {**key, "payload": _raw(request, **{field_name: value})}
        path.write_text(json.dumps(record), encoding="utf-8")
        assert cache.load(request) is None
    path.write_text(json.dumps({**key, "payload": _raw(request)}), encoding="utf-8")
    assert isinstance(cache.load(request), TranscriptionPayload)


def test_commit_is_atomic_and_counted(
    tmp_path: Path, fixed: FixedInput, monkeypatch: pytest.MonkeyPatch
) -> None:
    outcome = run_pair(fixed, _settings(), tmp_path / "work", mode="sequential")
    assert outcome.status == "succeeded" and outcome.result is not None
    commit = ResultCommit(tmp_path / "out")

    def broken(*args: object, **kwargs: object) -> list[Path]:
        raise OSError("disk full")

    monkeypatch.setattr(harness, "export_all", broken)
    with pytest.raises(OSError):
        commit.commit(outcome.result)
    assert commit.writes == 0 and list((tmp_path / "out").iterdir()) == []
    monkeypatch.undo()
    commit.commit(outcome.result)
    assert commit.writes == 1
    assert sorted(p.name for p in commit.committed.iterdir()) == [
        "merged.json",
        "result.json",
        "result.txt",
    ]
    with pytest.raises(FileExistsError):
        commit.commit(outcome.result)
    assert commit.writes == 1


# --- Process: real synthetic stage children ------------------------------------------------


def _run(
    tmp_path: Path, fixed: FixedInput, mode: str, name: str = "run", **kwargs: object
) -> tuple[harness.PairOutcome, ResultCommit]:
    commit = ResultCommit(tmp_path / f"{name}-out")
    outcome = run_pair(
        fixed,
        kwargs.pop("settings", _settings()),  # type: ignore[arg-type]
        tmp_path / f"{name}-work",
        mode=mode,  # type: ignore[arg-type]
        commit=commit,
        **kwargs,  # type: ignore[arg-type]
    )
    return outcome, commit


def _assert_nothing_committed(outcome: harness.PairOutcome, commit: ResultCommit) -> None:
    assert outcome.result is None and outcome.merge_export_seconds is None
    assert commit.writes == 0 and not commit.committed.exists()
    assert outcome.survivors in {False, None}


def test_sequential_and_parallel_give_the_same_merged_result(
    tmp_path: Path, fixed: FixedInput
) -> None:
    seq, seq_commit = _run(tmp_path, fixed, "sequential", "seq")
    par, par_commit = _run(tmp_path, fixed, "parallel", "par")
    assert seq.status == par.status == "succeeded"
    assert seq.result is not None and par.result is not None
    assert comparable(seq.result) == comparable(par.result)
    assert [s.speaker for s in par.result.segments] == [s.speaker for s in seq.result.segments]
    assert seq_commit.writes == par_commit.writes == 1
    assert (seq_commit.committed / "merged.json").read_bytes() == (
        par_commit.committed / "merged.json"
    ).read_bytes()
    assert seq.stage_overlap_seconds() == 0.0
    overlap = par.stage_overlap_seconds()
    assert overlap is not None and overlap > 0  # parent-side stage intervals overlap
    assert all(record.status == "completed" for record in par.stages.values())
    assert seq.survivors in {False, None} and par.survivors in {False, None}
    public = json.dumps(par.public())
    assert str(fixed.path) not in public and fixed.sha256 not in public
    if LINUX:
        # Independent child processes, alive at the same time (internal check only).
        assert par.distinct_pids is True and par.co_alive_observed is True
        assert seq.distinct_pids is True and seq.co_alive_observed is False


def test_diarization_disabled_runs_asr_only(tmp_path: Path, fixed: FixedInput) -> None:
    settings = _settings(diarization_enabled=False)
    seq, _ = _run(tmp_path, fixed, "sequential", "seq", settings=settings)
    par, commit = _run(tmp_path, fixed, "parallel", "par", settings=settings)
    assert seq.status == par.status == "succeeded" and set(par.stages) == {"asr"}
    assert par.result is not None and par.result.diarization is None
    assert seq.result is not None and comparable(seq.result) == comparable(par.result)
    assert commit.writes == 1 and par.stage_overlap_seconds() is None


@pytest.mark.parametrize("mode", ["sequential", "parallel"])
def test_input_digest_mismatch_fails_every_stage(
    tmp_path: Path, fixed: FixedInput, mode: str
) -> None:
    wrong = dataclasses.replace(fixed, sha256="0" * 64)
    outcome, commit = _run(tmp_path, wrong, mode)
    assert outcome.status == "failed"
    codes = [record.code for record in outcome.stages.values()]
    if mode == "parallel":  # whichever child refuses first cancels the other
        assert "invalid_context" in codes and set(codes) <= {"invalid_context", "cancelled"}
    else:
        assert codes == ["invalid_context", None]
        assert outcome.stages["diarization"].status == "not_run"
    _assert_nothing_committed(outcome, commit)


def test_input_changed_after_fixing_is_refused(tmp_path: Path, fixed: FixedInput) -> None:
    write_synthetic_wav(fixed.path, 1.0)  # same path, different content
    outcome, commit = _run(tmp_path, fixed, "parallel")
    assert outcome.status == "failed"
    _assert_nothing_committed(outcome, commit)


@pytest.mark.parametrize(
    ("asr_model", "diarization_model", "failed_stage", "code"),
    [
        ("synthetic-hang", "synthetic-crash", "diarization", "worker_crash"),
        ("synthetic-invalid", "synthetic-hang", "asr", "artifact_invalid"),
        ("synthetic-hang", "synthetic-oom", "diarization", "out_of_memory"),
        ("synthetic-leak", "synthetic-hang", "asr", "worker_crash"),
        ("synthetic-silent-exit", "synthetic-hang", "asr", "worker_crash"),
    ],
)
def test_one_failing_child_cancels_its_sibling_and_blocks_merge(
    tmp_path: Path,
    fixed: FixedInput,
    asr_model: str,
    diarization_model: str,
    failed_stage: StageName,
    code: str,
) -> None:
    settings = _settings(asr_model=asr_model, diarization_model=diarization_model)
    started = time.monotonic()
    outcome, commit = _run(tmp_path, fixed, "parallel", settings=settings)
    assert time.monotonic() - started < 40
    other: StageName = "asr" if failed_stage == "diarization" else "diarization"
    assert outcome.status == "failed"
    assert (outcome.stages[failed_stage].status, outcome.stages[failed_stage].code) == (
        "failed",
        code,
    )
    assert outcome.stages[other].status == "cancelled"  # hung sibling was stopped
    _assert_nothing_committed(outcome, commit)


def test_completed_side_does_not_merge_when_other_side_times_out(
    tmp_path: Path, fixed: FixedInput
) -> None:
    settings = _settings(diarization_model="synthetic-hang", timeout_seconds=5.0)
    outcome, commit = _run(tmp_path, fixed, "parallel", settings=settings)
    assert outcome.stages["asr"].status == "completed"
    assert (outcome.stages["diarization"].status, outcome.stages["diarization"].code) == (
        "failed",
        "process_timeout",
    )
    assert outcome.status == "failed"
    _assert_nothing_committed(outcome, commit)


def test_one_side_cancel_stops_both_and_is_not_success(tmp_path: Path, fixed: FixedInput) -> None:
    settings = _settings(asr_model="synthetic-hang", diarization_model="synthetic-hang")
    token = CancelToken()
    threading.Timer(1.0, token.cancel).start()
    outcome, commit = _run(
        tmp_path, fixed, "parallel", settings=settings, stage_cancels={"diarization": token}
    )
    assert {r.status for r in outcome.stages.values()} == {"cancelled"}
    assert outcome.status == "failed"  # the job itself was not cancelled
    _assert_nothing_committed(outcome, commit)


@pytest.mark.parametrize("mode", ["sequential", "parallel"])
def test_job_cancel_stops_both(tmp_path: Path, fixed: FixedInput, mode: str) -> None:
    settings = _settings(asr_model="synthetic-hang", diarization_model="synthetic-stubborn")
    cancel = CancelToken()
    threading.Timer(1.0, cancel.cancel).start()
    started = time.monotonic()
    outcome, commit = _run(tmp_path, fixed, mode, settings=settings, cancel=cancel)
    assert time.monotonic() - started < 40
    assert outcome.status == "cancelled"
    assert outcome.stages["asr"].status == "cancelled"
    expected = "cancelled" if mode == "parallel" else "not_run"
    assert outcome.stages["diarization"].status == expected
    _assert_nothing_committed(outcome, commit)


def _alive(pid: int) -> bool:
    if os.name == "nt":
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32")  # type: ignore[attr-defined]
        handle = kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        code = ctypes.c_ulong()
        ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        kernel32.CloseHandle(handle)
        return bool(ok) and code.value == 259
    stat = Path(f"/proc/{pid}/stat")
    if LINUX:
        return stat.exists() and stat.read_text().rsplit(")", 1)[1].split()[0] not in {"Z", "X"}
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_sibling_descendants_are_reclaimed(tmp_path: Path, fixed: FixedInput) -> None:
    # The diarization child starts a grandchild; once it exists, the ASR side is
    # cancelled, which must stop the diarization tree (grandchild included) as well.
    settings = _settings(asr_model="synthetic-hang", diarization_model="synthetic-descendant")
    root = tmp_path / "run-work" / "diarization"
    asr_cancel = CancelToken()

    def cancel_when_spawned() -> None:
        deadline = time.monotonic() + 30
        while not (root / "descendant.pid").exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        asr_cancel.cancel()

    threading.Thread(target=cancel_when_spawned, daemon=True).start()
    outcome, commit = _run(
        tmp_path, fixed, "parallel", settings=settings, stage_cancels={"asr": asr_cancel}
    )
    assert outcome.stages["asr"].status == outcome.stages["diarization"].status == "cancelled"
    pids = [int((root / n).read_text(encoding="ascii")) for n in ("stage.pid", "descendant.pid")]
    deadline = time.monotonic() + 15
    while any(_alive(pid) for pid in pids) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not any(_alive(pid) for pid in pids)
    _assert_nothing_committed(outcome, commit)


@pytest.mark.parametrize("mode", ["sequential", "parallel"])
def test_b3_profile_gate_still_refuses(
    tmp_path: Path, fixed: FixedInput, mode: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("UTTERAN_PROFILE", "cpu")
    outcome, commit = _run(tmp_path, fixed, mode)
    assert outcome.stages["asr"].code == "unsupported_setting"
    assert outcome.status == "failed"
    _assert_nothing_committed(outcome, commit)


def test_failed_stage_is_not_cached_and_completed_one_is_reused(
    tmp_path: Path, fixed: FixedInput
) -> None:
    cache = StageCache(tmp_path / "cache")
    # Sequential keeps the order deterministic: ASR completes, diarization then fails.
    broken = _settings(diarization_model="synthetic-invalid")
    first, first_commit = _run(tmp_path, fixed, "sequential", "first", settings=broken, cache=cache)
    assert first.status == "failed" and first.stages["asr"].status == "completed"
    assert first.stages["diarization"].code == "artifact_invalid"
    _assert_nothing_committed(first, first_commit)
    assert not (tmp_path / "cache" / "diarization.json").exists()
    second, second_commit = _run(tmp_path, fixed, "parallel", "second", cache=cache)
    assert second.status == "succeeded"
    assert second.stages["asr"].status == "reused"
    assert second.stages["diarization"].status == "completed"
    plain, _ = _run(tmp_path, fixed, "sequential", "plain")
    assert second.result is not None and plain.result is not None
    assert comparable(second.result) == comparable(plain.result)
    assert second_commit.writes == 1
    # A different input digest never reuses the record.
    other = fix_input(write_synthetic_wav(tmp_path / "other.wav", 3.0))
    assert cache.load(build_requests(other, _settings())["diarization"]) is None
    reused = cache.load(build_requests(fixed, _settings())["diarization"])
    assert isinstance(reused, DiarizationPayload)


# --- Process-free supervision paths (run_stage replaced) ----------------------------------


def test_unconfirmed_child_exit_is_never_success(
    tmp_path: Path, fixed: FixedInput, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unconfirmed(*args: object, **kwargs: object) -> object:
        raise ChildExitUnconfirmedError("synthetic")

    monkeypatch.setattr(harness, "run_stage", unconfirmed)
    outcome, commit = _run(tmp_path, fixed, "parallel")
    assert outcome.status == "exit_unconfirmed"
    _assert_nothing_committed(outcome, commit)


def test_stage_call_that_never_returns_is_unconfirmed(
    tmp_path: Path, fixed: FixedInput, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = threading.Event()

    def blocked(*args: object, **kwargs: object) -> object:
        release.wait(30)
        raise ChildExitUnconfirmedError("released")

    monkeypatch.setattr(harness, "run_stage", blocked)
    monkeypatch.setattr(harness, "_SUPERVISOR_MARGIN", 0.2)
    settings = _settings(timeout_seconds=0.1, cancel_grace_seconds=0.1, exit_grace_seconds=0.1)
    try:
        outcome, commit = _run(tmp_path, fixed, "parallel", settings=settings)
    finally:
        release.set()
    assert {r.code for r in outcome.stages.values()} == {"supervisor_timeout"}
    assert outcome.status == "exit_unconfirmed"
    _assert_nothing_committed(outcome, commit)


def test_late_result_after_the_deadline_cannot_turn_into_success(
    tmp_path: Path, fixed: FixedInput, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The stage calls block past the supervisor deadline, then return a valid result.
    # They are released only after the supervisor sealed them and before the job status
    # is computed; the late results must be discarded (no success, cache or commit).
    release = threading.Event()
    returned = threading.Event()
    cancelled: list[bool] = []
    count = 0
    lock = threading.Lock()

    def late(runtime: object, request: StageRequest, *, cancel: CancelToken) -> object:
        nonlocal count
        release.wait(30)
        cancelled.append(cancel.is_cancelled)
        with lock:
            count += 1
            if count == 2:
                returned.set()
        return _raw(request)

    def survivors_hook(roots: object) -> bool:
        release.set()  # deadline passed: let the abandoned calls finish now
        assert returned.wait(10)
        deadline = time.monotonic() + 10
        while any(t.name.startswith("d2-") and t.is_alive() for t in threading.enumerate()):
            assert time.monotonic() < deadline
            time.sleep(0.01)
        return False

    monkeypatch.setattr(harness, "run_stage", late)
    monkeypatch.setattr(harness, "stage_survivors", survivors_hook)
    monkeypatch.setattr(harness, "_SUPERVISOR_MARGIN", 0.2)
    settings = _settings(timeout_seconds=0.1, cancel_grace_seconds=0.1, exit_grace_seconds=0.1)
    cache = StageCache(tmp_path / "cache")
    try:
        outcome, commit = _run(tmp_path, fixed, "parallel", settings=settings, cache=cache)
    finally:
        release.set()
    assert cancelled == [True, True]  # the deadline cancelled every call first
    assert {(r.status, r.code) for r in outcome.stages.values()} == {
        ("exit_unconfirmed", "supervisor_timeout")
    }
    assert all(r.payload is None for r in outcome.stages.values())
    assert outcome.status == "exit_unconfirmed"
    _assert_nothing_committed(outcome, commit)
    assert list((tmp_path / "cache").iterdir()) == []


def _tiny_deadline(monkeypatch: pytest.MonkeyPatch) -> StageSettings:
    """Supervisor bound of about 0.7 s (0.1 + 0.1 + 3 * 0.1 + 0.2)."""
    monkeypatch.setattr(harness, "_SUPERVISOR_MARGIN", 0.2)
    return _settings(timeout_seconds=0.1, cancel_grace_seconds=0.1, exit_grace_seconds=0.1)


def _assert_timed_out(outcome: harness.PairOutcome, commit: ResultCommit, cache: Path) -> None:
    assert {(r.status, r.code) for r in outcome.stages.values()} == {
        ("exit_unconfirmed", "supervisor_timeout")
    }
    assert all(r.payload is None for r in outcome.stages.values())
    assert outcome.status == "exit_unconfirmed"
    _assert_nothing_committed(outcome, commit)
    assert list(cache.iterdir()) == []


def test_success_returned_in_reaction_to_the_deadline_cancel_is_a_timeout(
    tmp_path: Path, fixed: FixedInput, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The calls return a valid result the moment the deadline cancel reaches them.
    def on_cancel(runtime: object, request: StageRequest, *, cancel: CancelToken) -> object:
        deadline = time.monotonic() + 30
        while not cancel.is_cancelled and time.monotonic() < deadline:
            time.sleep(0.001)
        return _raw(request)

    monkeypatch.setattr(harness, "run_stage", on_cancel)
    settings = _tiny_deadline(monkeypatch)
    cache = StageCache(tmp_path / "cache")
    outcome, commit = _run(tmp_path, fixed, "parallel", settings=settings, cache=cache)
    time.sleep(0.1)  # let any late publish land before checking that nothing changed
    _assert_timed_out(outcome, commit, tmp_path / "cache")


def test_success_returned_after_the_deadline_before_the_next_poll_is_a_timeout(
    tmp_path: Path, fixed: FixedInput, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Both calls return after the ~0.7 s deadline; the supervisor does not poll again until
    # the first one returned, so it never reaches its deadline branch. The results must
    # still be timeouts because they were published at or after the deadline.
    def after_deadline(runtime: object, request: StageRequest, *, cancel: CancelToken) -> object:
        time.sleep(1.2 if request.stage == "asr" else 1.0)
        return _raw(request)

    monkeypatch.setattr(harness, "run_stage", after_deadline)
    monkeypatch.setattr(harness, "_SUPERVISE_POLL", 10.0)
    settings = _tiny_deadline(monkeypatch)
    cache = StageCache(tmp_path / "cache")
    outcome, commit = _run(tmp_path, fixed, "parallel", settings=settings, cache=cache)
    _assert_timed_out(outcome, commit, tmp_path / "cache")


def test_unconfirmed_job_caches_nothing(
    tmp_path: Path, fixed: FixedInput, monkeypatch: pytest.MonkeyPatch
) -> None:
    def asr_ok_diarization_unconfirmed(
        runtime: object, request: StageRequest, *, cancel: CancelToken
    ) -> object:
        if request.stage == "diarization":
            raise ChildExitUnconfirmedError("synthetic")
        return _raw(request)

    monkeypatch.setattr(harness, "run_stage", asr_ok_diarization_unconfirmed)
    cache = StageCache(tmp_path / "cache")
    outcome, commit = _run(tmp_path, fixed, "parallel", cache=cache)
    assert outcome.stages["asr"].status == "completed"
    assert outcome.status == "exit_unconfirmed"
    _assert_nothing_committed(outcome, commit)
    assert list((tmp_path / "cache").iterdir()) == []


def test_surviving_stage_process_fails_closed(
    tmp_path: Path, fixed: FixedInput, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(harness, "stage_survivors", lambda roots: True)
    outcome, commit = _run(tmp_path, fixed, "parallel")
    assert all(r.status == "completed" for r in outcome.stages.values())
    assert outcome.status == "exit_unconfirmed"
    assert outcome.result is None and commit.writes == 0 and not commit.committed.exists()


def test_job_cancel_during_merge_writes_nothing(
    tmp_path: Path, fixed: FixedInput, monkeypatch: pytest.MonkeyPatch
) -> None:
    cancel = CancelToken()
    real = _merge_result

    def merge_then_cancel(*args: object, **kwargs: object) -> object:
        cancel.cancel()
        return real(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(harness, "_merge_result", merge_then_cancel)
    outcome, commit = _run(tmp_path, fixed, "parallel", cancel=cancel)
    assert outcome.status == "cancelled"
    assert outcome.result is None and commit.writes == 0 and not commit.committed.exists()


@pytest.mark.skipif(not LINUX, reason="process observation reads Linux /proc")
def test_survivor_scan_sees_a_live_process_in_a_stage_root(tmp_path: Path) -> None:
    root = tmp_path / "asr"
    root.mkdir()
    assert harness.stage_survivors({"asr": root.resolve()}) is False
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], cwd=root)
    try:
        deadline = time.monotonic() + 10
        while harness.stage_survivors({"asr": root.resolve()}) is not True:
            assert time.monotonic() < deadline
            time.sleep(0.05)
    finally:
        process.kill()
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(timeout=10)
    assert harness.stage_survivors({"asr": root.resolve()}) is False
