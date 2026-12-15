from __future__ import annotations

from pathlib import Path

import pytest

from utteran.asr.base import ASRBackend
from utteran.config import Config, TokenProvider
from utteran.diarization.base import DiarizationBackend
from utteran.errors import CancelledError, VramExhaustedError
from utteran.jobs import JobStore
from utteran.memory import CalibrationStore
from utteran.pipeline import run_pipeline
from utteran.types import (
    ASROptions,
    CancelToken,
    DeviceInfo,
    DiarizationOptions,
    DiarizationResult,
    ProgressCallback,
    ProgressEvent,
    Segment,
    SpeakerTurn,
    TranscriptionResult,
    Word,
)


class FakeASR(ASRBackend):
    name = "fake-asr"

    def __init__(self) -> None:
        self.load_count = 0
        self.transcribe_count = 0
        self.unload_count = 0

    @classmethod
    def is_available(cls) -> bool:
        return True

    @classmethod
    def available_devices(cls) -> list[DeviceInfo]:
        return []

    def load(self, model_id: str, device: str, compute_type: str) -> None:
        self.load_count += 1
        self.loaded = (model_id, device, compute_type)

    def transcribe(
        self,
        audio_path: Path,
        options: ASROptions,
        progress: ProgressCallback | None = None,
        cancel: CancelToken | None = None,
    ) -> TranscriptionResult:
        self.transcribe_count += 1
        word = Word(0.0, 1.0, "hello")
        return TranscriptionResult(
            [Segment(0.0, 1.0, "hello", [word])],
            "en",
            1.0,
            self.name,
            "fake",
            "cpu",
        )

    def unload(self) -> None:
        self.unload_count += 1
        self.unloaded = True


class InterruptOnceASR(FakeASR):
    def __init__(self) -> None:
        super().__init__()
        self.interrupted = False

    def transcribe(
        self,
        audio_path: Path,
        options: ASROptions,
        progress: ProgressCallback | None = None,
        cancel: CancelToken | None = None,
    ) -> TranscriptionResult:
        if not self.interrupted:
            self.interrupted = True
            raise CancelledError
        return super().transcribe(audio_path, options, progress, cancel)


class FakeDiarization(DiarizationBackend):
    name = "fake-diarization"

    @classmethod
    def is_available(cls) -> bool:
        return True

    @classmethod
    def available_devices(cls) -> list[DeviceInfo]:
        return []

    def load(self, model_id: str, device: str) -> None:
        self.loaded = (model_id, device)

    def diarize(
        self,
        audio_path: Path,
        options: DiarizationOptions,
        progress: ProgressCallback | None = None,
        cancel: CancelToken | None = None,
    ) -> DiarizationResult:
        self.options = options
        turn = SpeakerTurn(0.0, 1.0, "BACKEND_LABEL")
        return DiarizationResult([turn], [turn], 1, self.name, "fake", "cpu")

    def unload(self) -> None:
        self.unloaded = True


class OomOnceDiarization(FakeDiarization):
    def __init__(self) -> None:
        self.attempts = 0
        self.loaded_devices: list[str] = []

    def load(self, model_id: str, device: str) -> None:
        super().load(model_id, device)
        self.loaded_devices.append(device)

    def diarize(
        self,
        audio_path: Path,
        options: DiarizationOptions,
        progress: ProgressCallback | None = None,
        cancel: CancelToken | None = None,
    ) -> DiarizationResult:
        self.attempts += 1
        if self.attempts == 1:
            raise VramExhaustedError("synthetic OOM")
        result = super().diarize(audio_path, options, progress, cancel)
        result.device = self.loaded[1]
        return result


class FakeTokenProvider(TokenProvider):
    def get_token(self) -> str | None:
        return "hf_fake_for_test"


def fake_normalize(
    _input_path: Path,
    output_path: Path,
    *,
    ffmpeg_path: Path | None = None,
    progress: ProgressCallback | None = None,
    cancel: CancelToken | None = None,
) -> Path:
    output_path.write_bytes(b"fake wave")
    return output_path


def valid_fake_normalize(
    _input_path: Path,
    output_path: Path,
    **_kwargs: object,
) -> Path:
    import wave

    with wave.open(str(output_path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16_000)
        wav.writeframes(b"\0\0" * 16_000)
    return output_path


def test_auto_oom_retries_cpu_once_and_records_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    input_path = tmp_path / "meeting.wav"
    input_path.write_bytes(b"input")
    config = Config.model_validate(
        {
            "general": {"output_dir": tmp_path / "output", "job_dir": tmp_path / "jobs"},
            "diarization": {"device": "auto", "memory_guard": "auto"},
            "output": {"formats": ["json"]},
        }
    )
    backend = OomOnceDiarization()
    monkeypatch.setattr("utteran.pipeline.normalize_audio", valid_fake_normalize)
    monkeypatch.setattr(
        "utteran.pipeline._resolve_diarization_device", lambda _config, _pool: "xpu:0"
    )

    outcome = run_pipeline(
        input_path,
        config,
        token_provider=FakeTokenProvider(),
        asr_backend=FakeASR(),
        diarization_backend=backend,
        calibration_store=CalibrationStore(tmp_path / "memory.json"),
    )

    assert backend.attempts == 2
    assert backend.loaded_devices == ["xpu:0", "cpu"]
    assert outcome.result.diarization is not None
    assert outcome.result.diarization.memory is not None
    assert outcome.result.diarization.memory["oom_retry"] is True
    assert outcome.result.diarization.memory["fallback"]["trigger"] == "oom"
    exported = outcome.output_paths[0].read_text(encoding="utf-8")
    assert '"oom_retry": true' in exported
    assert "synthetic OOM" in (tmp_path / "jobs" / outcome.job_id / "utteran.log").read_text(
        encoding="utf-8"
    )
    points = CalibrationStore(tmp_path / "memory.json").load()
    assert not any(point.stage == "diarization" and point.device_kind == "cpu" for point in points)


def test_pipeline_passes_num_speakers_and_exports_all_formats(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    input_path = tmp_path / "meeting.mp4"
    input_path.write_bytes(b"video")
    config = Config.model_validate(
        {
            "general": {
                "output_dir": tmp_path / "output",
                "job_dir": tmp_path / "jobs",
            },
            "diarization": {"num_speakers": 2},
            "output": {"formats": ["srt", "vtt", "json", "txt", "md"]},
        }
    )
    fake_asr = FakeASR()
    fake_diarization = FakeDiarization()
    monkeypatch.setattr("utteran.pipeline.normalize_audio", fake_normalize)

    outcome = run_pipeline(
        input_path,
        config,
        token_provider=FakeTokenProvider(),
        asr_backend=fake_asr,
        diarization_backend=fake_diarization,
    )

    assert fake_diarization.options.num_speakers == 2
    assert outcome.result.segments[0].speaker == "SPEAKER_00"
    assert {path.suffix for path in outcome.output_paths} == {
        ".srt",
        ".vtt",
        ".json",
        ".txt",
        ".md",
    }
    assert fake_asr.unloaded and fake_diarization.unloaded


def test_pipeline_can_skip_diarization(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    input_path = tmp_path / "audio.wav"
    input_path.write_bytes(b"audio")
    config = Config.model_validate(
        {
            "general": {
                "output_dir": tmp_path / "output",
                "job_dir": tmp_path / "jobs",
            },
            "diarization": {"enabled": False},
            "output": {"formats": ["txt"]},
        }
    )
    monkeypatch.setattr("utteran.pipeline.normalize_audio", fake_normalize)

    outcome = run_pipeline(input_path, config, asr_backend=FakeASR())

    assert outcome.result.diarization is None
    assert outcome.result.segments[0].speaker is None
    assert outcome.output_paths[0].read_text(encoding="utf-8") == "hello\n"
    assert "ステージ完了" in (tmp_path / "jobs" / outcome.job_id / "utteran.log").read_text(
        encoding="utf-8"
    )


def test_pipeline_resumes_and_output_change_runs_export_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    input_path = tmp_path / "audio.wav"
    input_path.write_bytes(b"audio")
    config = Config.model_validate(
        {
            "general": {
                "output_dir": tmp_path / "output",
                "job_dir": tmp_path / "jobs",
            },
            "diarization": {"enabled": False},
            "output": {"formats": ["txt"]},
        }
    )
    backend = FakeASR()
    monkeypatch.setattr("utteran.pipeline.normalize_audio", fake_normalize)

    first = run_pipeline(input_path, config, asr_backend=backend)
    resume_events: list[ProgressEvent] = []
    second = run_pipeline(input_path, config, asr_backend=backend, progress=resume_events.append)
    changed = config.model_copy(deep=True)
    changed.output.formats = ["md"]
    third = run_pipeline(input_path, changed, asr_backend=backend)

    assert first.executed_stages == ("audio", "asr", "diarization", "merge", "export")
    assert tuple(first.stage_durations) == ("audio", "asr", "diarization", "merge", "export")
    assert all(duration >= 0.0 for duration in first.stage_durations.values())
    assert second.executed_stages == ()
    assert second.stage_durations == {}
    reusable_outputs = [event for event in resume_events if event.event_type == "output_written"]
    assert [event.details["path"] for event in reusable_outputs] == [str(second.output_paths[0])]
    assert third.executed_stages == ("export",)
    assert tuple(third.stage_durations) == ("export",)
    assert backend.transcribe_count == 1
    assert third.output_paths[0].suffix == ".md"


def test_pipeline_force_reruns_every_stage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    input_path = tmp_path / "audio.wav"
    input_path.write_bytes(b"audio")
    config = Config.model_validate(
        {
            "general": {
                "output_dir": tmp_path / "output",
                "job_dir": tmp_path / "jobs",
            },
            "diarization": {"enabled": False},
            "output": {"formats": ["txt"]},
        }
    )
    backend = FakeASR()
    monkeypatch.setattr("utteran.pipeline.normalize_audio", fake_normalize)
    run_pipeline(input_path, config, asr_backend=backend)

    forced = run_pipeline(input_path, config, asr_backend=backend, force=True)

    assert forced.executed_stages == ("audio", "asr", "diarization", "merge", "export")
    assert backend.transcribe_count == 2


def test_interrupted_stage_resumes_after_last_completed_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    input_path = tmp_path / "audio.wav"
    input_path.write_bytes(b"audio")
    config = Config.model_validate(
        {
            "general": {
                "output_dir": tmp_path / "output",
                "job_dir": tmp_path / "jobs",
            },
            "diarization": {"enabled": False},
            "output": {"formats": ["txt"]},
        }
    )
    backend = InterruptOnceASR()
    monkeypatch.setattr("utteran.pipeline.normalize_audio", fake_normalize)

    with pytest.raises(CancelledError):
        run_pipeline(input_path, config, asr_backend=backend)
    interrupted_job = JobStore(config.effective_job_dir).open(input_path)
    assert interrupted_job.manifest.stages["audio"].status == "done"
    assert interrupted_job.manifest.stages["asr"].status == "pending"

    resumed = run_pipeline(input_path, config, asr_backend=backend)

    assert resumed.executed_stages == ("asr", "diarization", "merge", "export")


class CudaDiarization(FakeDiarization):
    def load(self, model_id: str, device: str) -> None:
        super().load(model_id, device)
        self.device = device

    def diarize(
        self,
        audio_path: Path,
        options: DiarizationOptions,
        progress: ProgressCallback | None = None,
        cancel: CancelToken | None = None,
    ) -> DiarizationResult:
        result = super().diarize(audio_path, options, progress, cancel)
        result.device = self.device
        return result


def _install_fake_cuda_torch(monkeypatch: pytest.MonkeyPatch) -> None:
    import sys
    import types

    gib = 1024**3
    cuda = types.SimpleNamespace(
        mem_get_info=lambda _index: (8 * gib, 8 * gib),
        reset_peak_memory_stats=lambda _index: None,
        memory_reserved=lambda _index: 0,
        memory_allocated=lambda _index: 0,
        max_memory_reserved=lambda _index: 3 * gib,
        get_device_properties=lambda index: types.SimpleNamespace(
            uuid=f"GPU-synthetic-{index}", total_memory=8 * gib
        ),
    )
    module = types.ModuleType("torch")
    module.cuda = cuda  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "torch", module)


@pytest.mark.parametrize("guard", ["auto", "warn"])
def test_cuda_run_with_fully_free_vram_is_not_blocked_and_records_device_peak(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, guard: str
) -> None:
    input_path = tmp_path / "meeting.wav"
    input_path.write_bytes(b"input")
    config = Config.model_validate(
        {
            "general": {"output_dir": tmp_path / "output", "job_dir": tmp_path / "jobs"},
            "diarization": {"device": "cuda:0", "memory_guard": guard},
            "output": {"formats": ["json"]},
        }
    )
    _install_fake_cuda_torch(monkeypatch)
    monkeypatch.setattr("utteran.pipeline.normalize_audio", valid_fake_normalize)
    store = CalibrationStore(tmp_path / "memory.json")

    outcome = run_pipeline(
        input_path,
        config,
        token_provider=FakeTokenProvider(),
        asr_backend=FakeASR(),
        diarization_backend=CudaDiarization(),
        calibration_store=store,
    )

    assert outcome.result.diarization is not None
    memory = outcome.result.diarization.memory
    assert memory is not None
    assert memory["oom_retry"] is False
    assert memory["peak_device_bytes"] == 3 * 1024**3
    assert memory["peak_device_metric"] == "device_allocator_peak"
    assert "peak_working_set_bytes" in memory
    points = [p for p in store.load() if p.stage == "diarization"]
    assert {p.metric for p in points} == {"process_working_set", "device_allocator_peak"}
    device_points = [p for p in points if p.metric == "device_allocator_peak"]
    assert len(device_points) == 1
    assert device_points[0].device_kind == "cuda"
    assert device_points[0].peak_bytes == 3 * 1024**3
    assert device_points[0].scope is not None
    assert "synthetic" not in device_points[0].scope


@pytest.mark.parametrize("guard", ["auto", "warn"])
def test_danger_estimate_only_warns_in_every_guard(guard: str) -> None:
    # H2-C P1-1: an empirical estimate never refuses a run, in auto or warn.
    from utteran.memory import MemoryAssessment, MemoryBudget, MemoryDecision, PeakModel
    from utteran.pipeline import _report_memory_decision

    budget = MemoryBudget("cuda", 1, 1, 0.1, "cuda-free-vram", "device_allocator_peak", 1)
    model = PeakModel(8.0, 0.0, "local-calibration", 3, "device_allocator_peak")
    assessment = MemoryAssessment("danger", 1, 1, budget, model, "r", True)
    decision = MemoryDecision("cuda:0", "cuda:0", assessment)
    events: list[ProgressEvent] = []
    _report_memory_decision(decision, guard, events.append)
    assert len(events) == 1
    assert f"memory_guard={guard}" in events[0].message


def _seed_cuda_far_above_capacity(store: CalibrationStore, scope: str) -> None:
    for minutes in (10.0, 20.0, 30.0):
        store.record(
            "diarization",
            FakeDiarization.name,
            "cuda:0",
            minutes,
            20 * 1024**3,
            scope=scope,
            metric="device_allocator_peak",
        )


def test_auto_runs_on_the_selected_gpu_despite_a_danger_estimate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # No pre-run CPU retreat from an estimate: the auto-selected GPU runs.
    from utteran.memory import calibration_scope

    input_path = tmp_path / "meeting.wav"
    input_path.write_bytes(b"input")
    config = Config.model_validate(
        {
            "general": {"output_dir": tmp_path / "output", "job_dir": tmp_path / "jobs"},
            "diarization": {"device": "auto", "memory_guard": "auto"},
            "output": {"formats": ["json"]},
        }
    )
    _install_fake_cuda_torch(monkeypatch)
    monkeypatch.setattr("utteran.pipeline.normalize_audio", valid_fake_normalize)
    monkeypatch.setattr(
        "utteran.pipeline._resolve_diarization_device", lambda _config, _pool: "cuda:0"
    )
    store = CalibrationStore(tmp_path / "memory.json")
    scope = calibration_scope("cuda:0", config.diarization.model)
    assert scope is not None
    _seed_cuda_far_above_capacity(store, scope)
    backend = CudaDiarization()

    outcome = run_pipeline(
        input_path,
        config,
        token_provider=FakeTokenProvider(),
        asr_backend=FakeASR(),
        diarization_backend=backend,
        calibration_store=store,
    )

    assert outcome.result.diarization is not None
    memory = outcome.result.diarization.memory
    assert memory is not None
    assert memory["assessment"]["status"] == "danger"
    assert memory["effective_device"] == "cuda:0"
    assert memory["fallback"] is None


class OtherOrdinalDiarization(CudaDiarization):
    def diarize(
        self,
        audio_path: Path,
        options: DiarizationOptions,
        progress: ProgressCallback | None = None,
        cancel: CancelToken | None = None,
    ) -> DiarizationResult:
        result = super().diarize(audio_path, options, progress, cancel)
        result.device = "cuda:1"
        return result


def test_device_peak_of_another_ordinal_is_not_attributed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Measured on cuda:0 but the backend reports cuda:1 -> no device peak, no point.
    input_path = tmp_path / "meeting.wav"
    input_path.write_bytes(b"input")
    config = Config.model_validate(
        {
            "general": {"output_dir": tmp_path / "output", "job_dir": tmp_path / "jobs"},
            "diarization": {"device": "cuda:0", "memory_guard": "auto"},
            "output": {"formats": ["json"]},
        }
    )
    _install_fake_cuda_torch(monkeypatch)
    monkeypatch.setattr("utteran.pipeline.normalize_audio", valid_fake_normalize)
    store = CalibrationStore(tmp_path / "memory.json")

    outcome = run_pipeline(
        input_path,
        config,
        token_provider=FakeTokenProvider(),
        asr_backend=FakeASR(),
        diarization_backend=OtherOrdinalDiarization(),
        calibration_store=store,
    )

    assert outcome.result.diarization is not None
    memory = outcome.result.diarization.memory
    assert memory is not None
    assert memory["peak_device_bytes"] is None
    assert not [p for p in store.load() if p.metric == "device_allocator_peak"]


def test_explicit_gpu_oom_is_not_retried_on_cpu(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    input_path = tmp_path / "meeting.wav"
    input_path.write_bytes(b"input")
    config = Config.model_validate(
        {
            "general": {"output_dir": tmp_path / "output", "job_dir": tmp_path / "jobs"},
            "diarization": {"device": "xpu:0", "memory_guard": "auto"},
            "output": {"formats": ["json"]},
        }
    )
    backend = OomOnceDiarization()
    monkeypatch.setattr("utteran.pipeline.normalize_audio", valid_fake_normalize)
    with pytest.raises(VramExhaustedError, match="自動退避は行いません"):
        run_pipeline(
            input_path,
            config,
            token_provider=FakeTokenProvider(),
            asr_backend=FakeASR(),
            diarization_backend=backend,
            calibration_store=CalibrationStore(tmp_path / "memory.json"),
        )
    assert backend.loaded_devices == ["xpu:0"]


def test_calibration_write_failure_does_not_fail_a_finished_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # H2-C: the schema-1 backup or the write can fail; calibration is advisory only.
    input_path = tmp_path / "meeting.wav"
    input_path.write_bytes(b"input")
    config = Config.model_validate(
        {
            "general": {"output_dir": tmp_path / "output", "job_dir": tmp_path / "jobs"},
            "diarization": {"device": "cuda:0", "memory_guard": "auto"},
            "output": {"formats": ["json"]},
        }
    )
    _install_fake_cuda_torch(monkeypatch)
    monkeypatch.setattr("utteran.pipeline.normalize_audio", valid_fake_normalize)
    store = CalibrationStore(tmp_path / "memory.json")

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise PermissionError("read-only data root")

    monkeypatch.setattr(store, "record", refuse)

    outcome = run_pipeline(
        input_path,
        config,
        token_provider=FakeTokenProvider(),
        asr_backend=FakeASR(),
        diarization_backend=CudaDiarization(),
        calibration_store=store,
    )

    assert outcome.result.diarization is not None


# --- H2-C stage outcome diagnostics -------------------------------------------------


def _outcome_config(tmp_path: Path, *, diarization: bool) -> Config:
    return Config.model_validate(
        {
            "general": {"output_dir": tmp_path / "output", "job_dir": tmp_path / "jobs"},
            "diarization": {"enabled": diarization, "memory_guard": "off", "device": "cpu"},
            "output": {"formats": ["txt"]},
        }
    )


def _run_recording(
    tmp_path: Path,
    config: Config,
    *,
    asr: ASRBackend | None = None,
    progress: list[ProgressEvent] | None = None,
    **kwargs: object,
) -> tuple[list[object], object | None]:
    from utteran.diagnostics import capture_diagnostics

    input_path = tmp_path / "audio.wav"
    if not input_path.exists():  # rewriting would change the input fingerprint
        input_path.write_bytes(b"audio")
    records: list[object] = []
    error: BaseException | None = None
    with capture_diagnostics(records.append):
        try:
            run_pipeline(
                input_path,
                config,
                asr_backend=asr or FakeASR(),
                diarization_backend=FakeDiarization(),
                token_provider=FakeTokenProvider(),
                calibration_store=CalibrationStore(tmp_path / "memory.json"),
                progress=progress.append if progress is not None else None,
                **kwargs,  # type: ignore[arg-type]
            )
        except BaseException as exc:
            error = exc
    outcomes = [item for item in records if getattr(item, "kind", "") == "stage_outcome"]
    assert len(outcomes) == 1
    return outcomes, error


def _stages(record: object) -> tuple[str, str, str]:
    return (record.audio, record.asr, record.diarization)  # type: ignore[attr-defined]


def test_stage_outcome_executed_then_reused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("utteran.pipeline.normalize_audio", valid_fake_normalize)
    config = _outcome_config(tmp_path, diarization=True)
    first, error = _run_recording(tmp_path, config)
    assert error is None
    assert _stages(first[0]) == ("executed", "executed", "executed")
    second, error = _run_recording(tmp_path, config)
    assert error is None
    assert _stages(second[0]) == ("reused", "reused", "reused")


def test_stage_outcome_disabled_diarization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("utteran.pipeline.normalize_audio", valid_fake_normalize)
    config = _outcome_config(tmp_path, diarization=False)
    first, _ = _run_recording(tmp_path, config)
    assert _stages(first[0]) == ("executed", "executed", "disabled")
    second, _ = _run_recording(tmp_path, config)
    assert _stages(second[0]) == ("reused", "reused", "disabled")


def test_asr_load_failure_reruns_without_a_prior_skip_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("utteran.pipeline.normalize_audio", valid_fake_normalize)
    config = _outcome_config(tmp_path, diarization=False)
    _run_recording(tmp_path, config)
    # A verified manifest entry whose payload cannot be restored (e.g. a stale schema).
    monkeypatch.setattr("utteran.pipeline._load_transcription", lambda _job: None)
    events: list[ProgressEvent] = []
    backend = FakeASR()
    outcomes, error = _run_recording(tmp_path, config, asr=backend, progress=events)
    assert error is None
    assert backend.transcribe_count == 1
    assert _stages(outcomes[0]) == ("reused", "rerun_after_load_failure", "disabled")
    asr_events = [e for e in events if e.stage == "asr"]
    assert not any(e.skipped for e in asr_events)
    assert any(e.event_type == "stage_start" for e in asr_events)


def test_enabled_diarization_with_corrupt_cache_reruns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("utteran.pipeline.normalize_audio", valid_fake_normalize)
    config = _outcome_config(tmp_path, diarization=True)
    _run_recording(tmp_path, config)
    # The enabled stage's cached payload is null/unrestorable although marked done.
    monkeypatch.setattr("utteran.pipeline._load_diarization", lambda _job: None)
    events: list[ProgressEvent] = []
    outcomes, error = _run_recording(tmp_path, config, progress=events)
    assert error is None
    assert _stages(outcomes[0]) == ("reused", "reused", "rerun_after_load_failure")
    assert not any(e.skipped for e in events if e.stage == "diarization")


def test_failure_mid_asr_marks_asr_failed_and_later_stage_not_reached(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FailingASR(FakeASR):
        def transcribe(self, *args: object, **kwargs: object) -> TranscriptionResult:
            raise RuntimeError("synthetic")

    monkeypatch.setattr("utteran.pipeline.normalize_audio", valid_fake_normalize)
    outcomes, error = _run_recording(
        tmp_path, _outcome_config(tmp_path, diarization=True), asr=FailingASR()
    )
    assert error is not None
    assert _stages(outcomes[0]) == ("executed", "failed", "not_reached")


def test_cancelled_stage_is_unobservable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("utteran.pipeline.normalize_audio", valid_fake_normalize)
    outcomes, error = _run_recording(
        tmp_path, _outcome_config(tmp_path, diarization=True), asr=InterruptOnceASR()
    )
    assert isinstance(error, CancelledError)
    assert _stages(outcomes[0]) == ("executed", "unobservable", "not_reached")


def test_no_stage_outcome_without_a_sink(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("utteran.pipeline.normalize_audio", valid_fake_normalize)
    input_path = tmp_path / "audio.wav"
    input_path.write_bytes(b"audio")
    run_pipeline(
        input_path,
        _outcome_config(tmp_path, diarization=False),
        asr_backend=FakeASR(),
    )


def test_cancel_pending_before_a_stage_leaves_it_not_reached(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # H2-C review: a stage that provably never started is not_reached, not unobservable.
    monkeypatch.setattr("utteran.pipeline.normalize_audio", valid_fake_normalize)
    token = CancelToken()
    token.cancel()
    outcomes, error = _run_recording(
        tmp_path, _outcome_config(tmp_path, diarization=True), cancel=token
    )
    assert isinstance(error, CancelledError)
    assert all(_stages(record) == ("not_reached",) * 3 for record in outcomes)
