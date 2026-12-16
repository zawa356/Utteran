"""D1-A: stage contract and the real stage-subprocess vertical path (synthetic only)."""

from __future__ import annotations

import contextlib
import json
import os
import sys
import threading
import time
import wave
from pathlib import Path

import pytest
from pydantic import ValidationError

from utteran.config import Config, TokenProvider
from utteran.errors import CancelledError, VramExhaustedError
from utteran.pipeline import BackendPool, run_pipeline
from utteran.stages import backends as stage_backends
from utteran.stages.backends import StageProcessASRBackend, StageProcessDiarizationBackend
from utteran.stages.contract import (
    DiarizationPayload,
    StageRequest,
    TranscriptionPayload,
)
from utteran.stages.launcher import (
    StageProcessError,
    StageRuntime,
    _environment,
    file_sha256,
    run_stage,
)
from utteran.stages.synthetic import SyntheticASR, SyntheticDiarization
from utteran.types import ASROptions, CancelToken, DiarizationOptions
from utteran_contracts.worker import WorkerErrorCode


def _wav(path: Path, seconds: float = 2.0) -> Path:
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16_000)
        wav.writeframes(b"\0\0" * int(16_000 * seconds))
    return path


def _runtime(tmp_path: Path, **overrides: object) -> StageRuntime:
    root = tmp_path / "stage-root"
    root.mkdir(exist_ok=True)
    values: dict[str, object] = {
        "interpreter": Path(sys.executable),
        "work_root": root,
        "timeout_seconds": 60.0,
        "synthetic": True,
    }
    values.update(overrides)
    return StageRuntime(**values)  # type: ignore[arg-type]


def _asr_request(audio: Path, model: str = "synthetic", **extra: object) -> StageRequest:
    data: dict[str, object] = {
        "request_id": "r1",
        "stage": "asr",
        "backend": "synthetic",
        "model": model,
        "device": "cpu",
        "audio_path": str(audio.resolve()),
        "audio_sha256": file_sha256(audio),
        "asr": {
            "language": "ja",
            "initial_prompt": None,
            "vad_filter": True,
            "beam_size": 5,
            "condition_on_previous_text": False,
            "word_timestamps": True,
            "compute_type": "int8",
        },
    }
    data.update(extra)
    return StageRequest.model_validate(data)


# --- contract ---------------------------------------------------------------


def test_request_round_trip_and_refusals(tmp_path: Path) -> None:
    audio = _wav(tmp_path / "a.wav")
    request = _asr_request(audio)
    assert StageRequest.model_validate_json(request.model_dump_json()) == request
    raw = json.loads(request.model_dump_json())
    for change in (
        {"unknown": 1},
        {"stage_revision": 2},
        {"stage": "merge"},
        {"stage": "diarization"},  # options do not match the stage
        {"device": "auto"},
        {"audio_path": "relative.wav"},
        {"backend": "../x"},
    ):
        with pytest.raises(ValidationError):
            StageRequest.model_validate({**raw, **change})


def test_result_payloads_reject_invalid_time_bases() -> None:
    base = {"backend": "synthetic", "model_id": "m", "device": "cpu"}
    segment = {"start": 2.0, "end": 1.0, "text": "x"}
    with pytest.raises(ValidationError):
        TranscriptionPayload.model_validate(
            {**base, "segments": [segment], "language": "ja", "duration": 2.0}
        )
    with pytest.raises(ValidationError):
        DiarizationPayload.model_validate(
            {
                **base,
                "turns": [{"start": float("nan"), "end": 1.0, "speaker": "S"}],
                "exclusive_turns": None,
                "num_speakers": 1,
            }
        )


def test_child_environment_carries_no_ambient_utteran_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("UTTERAN_DATA_ROOT", str(tmp_path))
    monkeypatch.setenv("UTTERAN_ASR__MODEL", "x")
    monkeypatch.setenv("HF_TOKEN", "hf_" + "synthetic")
    env = _environment(_runtime(tmp_path))
    assert not any(key.startswith(("UTTERAN_DATA", "UTTERAN_ASR", "HF_")) for key in env)
    assert env["UTTERAN_STAGE_SYNTHETIC"] == "1"
    assert "UTTERAN_STAGE_SYNTHETIC" not in _environment(_runtime(tmp_path, synthetic=False))


# --- real subprocess ------------------------------------------------------------


def test_subprocess_results_match_in_process_adapters(tmp_path: Path) -> None:
    audio = _wav(tmp_path / "a.wav", 3.0)
    runtime = _runtime(tmp_path)
    options = ASROptions(language="ja", beam_size=3)

    asr = StageProcessASRBackend(runtime, "synthetic")
    asr.load("synthetic", "cpu", "int8")
    local_asr = SyntheticASR()
    local_asr.load("synthetic", "cpu", "int8")
    assert asr.transcribe(audio, options) == local_asr.transcribe(audio, options)

    diar = StageProcessDiarizationBackend(runtime, "synthetic")
    diar.load("synthetic", "cpu")
    local_diar = SyntheticDiarization()
    local_diar.load("synthetic", "cpu")
    speakers = DiarizationOptions(num_speakers=2)
    assert diar.diarize(audio, speakers) == local_diar.diarize(audio, speakers)


def test_synthetic_backends_need_the_explicit_launcher_flag(tmp_path: Path) -> None:
    audio = _wav(tmp_path / "a.wav")
    with pytest.raises(StageProcessError) as caught:
        run_stage(_runtime(tmp_path, synthetic=False), _asr_request(audio))
    assert caught.value.code is WorkerErrorCode.UNSUPPORTED_SETTING


def test_stray_backend_output_never_reaches_the_protocol(tmp_path: Path) -> None:
    audio = _wav(tmp_path / "a.wav")
    result = run_stage(_runtime(tmp_path), _asr_request(audio, "synthetic-noisy"))
    assert result["backend"] == "synthetic"


@pytest.mark.parametrize(
    ("model", "code"),
    [
        ("synthetic-crash", WorkerErrorCode.WORKER_CRASH),
        ("synthetic-silent-exit", WorkerErrorCode.WORKER_CRASH),  # exit 0 is not success
        ("synthetic-invalid", WorkerErrorCode.ARTIFACT_INVALID),
    ],
)
def test_abnormal_children_fail_closed(tmp_path: Path, model: str, code: WorkerErrorCode) -> None:
    audio = _wav(tmp_path / "a.wav")
    with pytest.raises(StageProcessError) as caught:
        run_stage(_runtime(tmp_path), _asr_request(audio, model))
    assert caught.value.code is code


def test_child_oom_keeps_the_oom_error_class(tmp_path: Path) -> None:
    audio = _wav(tmp_path / "a.wav")
    with pytest.raises(VramExhaustedError):
        run_stage(_runtime(tmp_path), _asr_request(audio, "synthetic-oom"))


def test_wrong_input_digest_is_refused_by_the_child(tmp_path: Path) -> None:
    audio = _wav(tmp_path / "a.wav")
    request = _asr_request(audio, audio_sha256="0" * 64)
    with pytest.raises(StageProcessError) as caught:
        run_stage(_runtime(tmp_path), request)
    assert caught.value.code is WorkerErrorCode.INVALID_CONTEXT


def test_timeout_stops_the_child(tmp_path: Path) -> None:
    audio = _wav(tmp_path / "a.wav")
    with pytest.raises(StageProcessError) as caught:
        run_stage(_runtime(tmp_path, timeout_seconds=3.0), _asr_request(audio, "synthetic-hang"))
    assert caught.value.code is WorkerErrorCode.PROCESS_TIMEOUT


@pytest.mark.parametrize("model", ["synthetic-hang", "synthetic-stubborn"])
def test_cancel_cooperative_and_after_grace(tmp_path: Path, model: str) -> None:
    audio = _wav(tmp_path / "a.wav")
    cancel = CancelToken()
    threading.Timer(2.0, cancel.cancel).start()
    started = time.monotonic()
    with pytest.raises(CancelledError):
        run_stage(
            _runtime(tmp_path, cancel_grace_seconds=1.0), _asr_request(audio, model), cancel=cancel
        )
    assert time.monotonic() - started < 30


def _alive(pid: int) -> bool:
    if os.name == "nt":
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32")  # type: ignore[attr-defined]
        handle = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        kernel32.CloseHandle(handle)
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    stat = Path(f"/proc/{pid}/stat")
    if sys.platform == "linux":
        # A reparented zombie may wait for a reaper that never runs (container PID 1).
        return stat.exists() and stat.read_text().rsplit(")", 1)[1].split()[0] not in {"Z", "X"}
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _kill(pid: int) -> None:
    import signal

    with contextlib.suppress(OSError):
        os.kill(pid, getattr(signal, "SIGKILL", signal.SIGTERM))


def _all_gone(pids: list[int], timeout: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout
    while any(_alive(pid) for pid in pids):
        if time.monotonic() >= deadline:
            for pid in pids:
                _kill(pid)  # leave nothing behind for the next test
            return False
        time.sleep(0.1)
    return True


def _pid(root: Path, name: str) -> int:
    return int((root / name).read_text(encoding="ascii"))


def test_timeout_reclaims_descendants(tmp_path: Path) -> None:
    audio = _wav(tmp_path / "a.wav")
    runtime = _runtime(tmp_path, timeout_seconds=4.0)
    with pytest.raises(StageProcessError):
        run_stage(runtime, _asr_request(audio, "synthetic-descendant"))
    assert _all_gone([_pid(runtime.work_root, "descendant.pid")])


def test_completed_child_that_leaves_a_descendant_is_not_success(tmp_path: Path) -> None:
    audio = _wav(tmp_path / "a.wav")
    runtime = _runtime(tmp_path)
    with pytest.raises(StageProcessError) as caught:
        run_stage(runtime, _asr_request(audio, "synthetic-leak"))
    assert caught.value.code is WorkerErrorCode.WORKER_CRASH
    assert _all_gone([_pid(runtime.work_root, "descendant.pid")])


_PARENT = """
import os
import sys
from pathlib import Path
from utteran.stages.contract import StageRequest
from utteran.stages.launcher import StageRuntime, run_stage

root, request = Path(sys.argv[1]), StageRequest.model_validate_json(sys.argv[2])
# A Windows venv python.exe is a redirector: the launcher is this (real) interpreter.
(root.parent / "launcher.pid").write_text(str(os.getpid()), encoding="ascii")
if os.name == "nt":  # failure evidence: is the stage tree really in the stage job?
    import ctypes, threading, time
    from utteran.stages import _winjob

    created = []
    original = _winjob.create
    _winjob.create = lambda: created.append(original()) or created[-1]

    def report():
        while not (root / "descendant.pid").exists():
            time.sleep(0.05)
        time.sleep(0.2)
        k32 = ctypes.WinDLL("kernel32")
        lines = [f"active={_winjob.active_processes(created[0])}"]
        for name in ("stage.pid", "descendant.pid"):
            pid = int((root / name).read_text())
            h = k32.OpenProcess(0x1000, False, pid)
            flag = ctypes.c_int(0)
            k32.IsProcessInJob(ctypes.c_void_p(h), ctypes.c_void_p(created[0]), ctypes.byref(flag))
            k32.CloseHandle(h)
            lines.append(f"{name} in_job={flag.value}")
        (root.parent / "job.diag").write_text(" ".join(lines))

    threading.Thread(target=report, daemon=True).start()
run_stage(StageRuntime(Path(sys.executable), root, timeout_seconds=300.0, synthetic=True), request)
"""


def test_killed_launcher_takes_the_stage_tree_with_it(tmp_path: Path) -> None:
    """The launcher's process is force-killed (as B3's supervisor or the OS would do)."""
    import subprocess

    audio = _wav(tmp_path / "a.wav")
    root = tmp_path / "stage-root"
    root.mkdir()
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / "parent.py").write_text(_PARENT, encoding="utf-8")
    request = _asr_request(audio, "synthetic-descendant").model_dump_json()
    parent = subprocess.Popen(
        [sys.executable, str(scripts / "parent.py"), str(root), request],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 60
        while not (root / "descendant.pid").exists():
            assert parent.poll() is None and time.monotonic() < deadline
            time.sleep(0.1)
        time.sleep(0.2)  # both pid files are written before the stage starts waiting
        stage, descendant = _pid(root, "stage.pid"), _pid(root, "descendant.pid")
        assert _alive(stage) and _alive(descendant)
    finally:
        if (tmp_path / "launcher.pid").exists():
            _kill(_pid(tmp_path, "launcher.pid"))
        parent.kill()
        parent.wait(timeout=10)
    diag = tmp_path / "job.diag"
    detail = diag.read_text() if diag.exists() else "no job diagnostics"
    assert _all_gone([stage, descendant]), detail


def test_stage_process_is_refused_inside_a_b3_profile_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("UTTERAN_PROFILE", "cpu")
    audio = _wav(tmp_path / "a.wav")
    with pytest.raises(StageProcessError) as caught:
        run_stage(_runtime(tmp_path), _asr_request(audio))
    assert caught.value.code is WorkerErrorCode.UNSUPPORTED_SETTING


def test_child_does_not_touch_parent_state(tmp_path: Path) -> None:
    audio = _wav(tmp_path / "a.wav")
    state = tmp_path / "jobs"
    state.mkdir()
    (state / "manifest.json").write_text('{"x": 1}', encoding="utf-8")
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    run_stage(_runtime(tmp_path), _asr_request(audio))
    after = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    assert after == before


# --- pipeline vertical path -----------------------------------------------------


class _Token(TokenProvider):
    def get_token(self) -> str | None:
        return "hf_" + "synthetic"


def _normalize(_input: Path, output: Path, **_kwargs: object) -> Path:
    return _wav(output, 4.0)


def _config(tmp_path: Path, *, diarization: bool) -> Config:
    return Config.model_validate(
        {
            "general": {"output_dir": tmp_path / "out", "job_dir": tmp_path / "jobs"},
            "asr": {"model": "synthetic", "device": "cpu"},
            "diarization": {"enabled": diarization, "model": "synthetic", "device": "cpu"},
            "output": {"formats": ["json"]},
        }
    )


def test_pipeline_runs_both_stages_in_child_processes_and_resumes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("utteran.pipeline.normalize_audio", _normalize)
    launches: list[str] = []
    real_run_stage = stage_backends.run_stage

    def counting(runtime: StageRuntime, request: StageRequest, **kwargs: object) -> object:
        launches.append(request.stage)
        return real_run_stage(runtime, request, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(stage_backends, "run_stage", counting)
    source = tmp_path / "meeting.wav"
    source.write_bytes(b"input")
    config = _config(tmp_path, diarization=True)
    runtime = _runtime(tmp_path)

    def pool() -> BackendPool:
        return BackendPool(
            _Token(),
            asr_backend=StageProcessASRBackend(runtime, "synthetic"),
            diarization_backend=StageProcessDiarizationBackend(runtime, "synthetic"),
        )

    outcome = run_pipeline(source, config, backend_pool=pool(), token_provider=_Token())
    assert launches == ["asr", "diarization"]
    assert list(outcome.executed_stages) == ["audio", "asr", "diarization", "merge", "export"]
    assert outcome.result.transcription.backend == "synthetic"
    assert outcome.result.diarization is not None
    assert outcome.result.diarization.num_speakers == 2
    assert {s.speaker for s in outcome.result.segments} <= {"SPEAKER_00", "SPEAKER_01", None}
    manifest = json.loads((tmp_path / "jobs" / outcome.job_id / "manifest.json").read_text())
    assert all(stage["status"] == "done" for stage in manifest["stages"].values())

    resumed = run_pipeline(source, config, backend_pool=pool(), token_provider=_Token())
    assert launches == ["asr", "diarization"]  # reused intermediates: no new child
    assert list(resumed.executed_stages) == []


def test_pipeline_with_disabled_diarization_starts_only_asr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("utteran.pipeline.normalize_audio", _normalize)
    source = tmp_path / "meeting.wav"
    source.write_bytes(b"input")
    runtime = _runtime(tmp_path)
    diar = StageProcessDiarizationBackend(runtime, "synthetic")
    outcome = run_pipeline(
        source,
        _config(tmp_path, diarization=False),
        backend_pool=BackendPool(
            _Token(),
            asr_backend=StageProcessASRBackend(runtime, "synthetic"),
            diarization_backend=diar,
        ),
        token_provider=_Token(),
    )
    assert outcome.result.diarization is None
    assert diar._selection is None  # never loaded, never started


# --- D0 measurement path ----------------------------------------------------------


def test_d0_baseline_records_cold_warm_stage_times(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import runpy

    monkeypatch.setattr("utteran.pipeline.normalize_audio", _normalize)
    tool = runpy.run_path(str(Path(__file__).parents[1] / "tools" / "d0_baseline.py"))
    source = tmp_path / "meeting.wav"
    source.write_bytes(b"input")
    result = tool["measure"](
        source, tmp_path / "experiment", Config(), runs=2, synthetic="stage-process"
    )
    cold, warm = result["runs"]
    assert (cold["model_state"], warm["model_state"]) == ("cold-child", "cold-child")
    assert cold["executed_stages"] == warm["executed_stages"] == list(tool["STAGES"])
    assert cold["audio_seconds"] == pytest.approx(4.0)
    assert all(isinstance(v, float) for v in cold["stage_rtf"].values())
    assert cold["asr_identity"] == {"backend": "synthetic", "model": "synthetic", "device": "cpu"}
    assert result["conditions"]["asr_backend"] == "synthetic/stage-process"
    assert (tmp_path / "experiment" / "jobs").is_dir()  # dedicated root, not the data root
    again = tool["measure"](
        source, tmp_path / "experiment", Config(), runs=2, synthetic="in-process"
    )
    assert [r["model_state"] for r in again["runs"]] == ["cold", "warm"]
    # A reused experiment root still executes every stage (force), never silently resumes.
    assert all(r["executed_stages"] == list(tool["STAGES"]) for r in again["runs"])
