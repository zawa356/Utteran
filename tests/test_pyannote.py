from __future__ import annotations

import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from utteran.config import TokenProvider
from utteran.diarization.pyannote import (
    PyannoteBackend,
    _raise_backend_error,
    _select_device,
    _torch_cuda_usable,
    _torch_xpu_usable,
)
from utteran.errors import BackendUnavailableError, HuggingFaceTokenMissingError, VramExhaustedError
from utteran.types import DiarizationOptions, ProgressEvent


class EmptyTokenProvider(TokenProvider):
    def get_token(self) -> str | None:
        return None


class FakeAnnotation:
    def __init__(self, values: list[tuple[float, float, str]]) -> None:
        self._values = values

    def itertracks(self, *, yield_label: bool) -> list[tuple[Any, None, str]]:
        assert yield_label
        return [
            (SimpleNamespace(start=start, end=end), None, speaker)
            for start, end, speaker in self._values
        ]


class FakePipeline:
    def __call__(self, _audio: object, *, hook: Any, **options: object) -> Any:
        assert options == {"num_speakers": 2}
        hook(
            "segmentation",
            None,
            file={"uri": "in-memory-audio"},
            total=2,
            completed=1,
        )
        regular = FakeAnnotation([(0.0, 1.0, "SPEAKER_01"), (0.8, 2.0, "SPEAKER_00")])
        exclusive = FakeAnnotation([(0.0, 0.9, "SPEAKER_01"), (0.9, 2.0, "SPEAKER_00")])
        return SimpleNamespace(
            speaker_diarization=regular,
            exclusive_speaker_diarization=exclusive,
        )


class FakeCuda:
    def __init__(self) -> None:
        self.synchronized: list[int] = []

    def is_available(self) -> bool:
        return True

    def device_count(self) -> int:
        return 1

    def synchronize(self, index: int) -> None:
        self.synchronized.append(index)


class FakeCudaTensor:
    def __add__(self, _value: object) -> FakeCudaTensor:
        return self

    def cpu(self) -> FakeCudaTensor:
        return self

    def item(self) -> float:
        return 2.0


class FakeTorch:
    def __init__(self, *, fail_kernel: bool = False) -> None:
        self.cuda = FakeCuda()
        self.fail_kernel = fail_kernel

    def ones(self, _size: int, *, device: str) -> FakeCudaTensor:
        assert device == "cuda:0"
        if self.fail_kernel:
            raise RuntimeError("no kernel image is available")
        return FakeCudaTensor()


class FakeXpu(FakeCuda):
    def get_device_name(self, index: int) -> str:
        assert index == 0
        return "Arc"

    def empty_cache(self) -> None:
        pass


class FakeXpuTorch(FakeTorch):
    def __init__(self, *, fail_kernel: bool = False) -> None:
        super().__init__(fail_kernel=fail_kernel)
        self.cuda = SimpleNamespace(is_available=lambda: False)
        self.xpu = FakeXpu()

    def ones(self, _size: int, *, device: str) -> FakeCudaTensor:
        assert device == "xpu:0"
        if self.fail_kernel:
            raise RuntimeError("XPU kernel failed")
        return FakeCudaTensor()


def test_remote_model_requires_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(PyannoteBackend, "is_available", classmethod(lambda _cls: True))
    monkeypatch.setattr(
        "utteran.diarization.pyannote.find_runtime_model", lambda *_args, **_kwargs: None
    )
    backend = PyannoteBackend(EmptyTokenProvider())

    with pytest.raises(HuggingFaceTokenMissingError, match="settings/tokens"):
        backend.load("pyannote/speaker-diarization-community-1", "cpu")


def test_diarize_converts_both_annotation_types(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = PyannoteBackend(EmptyTokenProvider())
    backend._pipeline = FakePipeline()
    backend._model_id = "fake-model"
    backend._device = "cpu"
    monkeypatch.setattr("utteran.diarization.pyannote._load_pcm_waveform", lambda _path: {})
    events: list[ProgressEvent] = []

    result = backend.diarize(
        tmp_path / "audio.wav",
        DiarizationOptions(num_speakers=2),
        events.append,
    )

    assert result.num_speakers == 2
    assert len(result.turns) == 2
    assert result.exclusive_turns is not None
    assert result.exclusive_turns[0].end == 0.9
    assert any(event.message == "segmentation" for event in events)


def test_torch_cuda_probe_executes_and_synchronizes_a_kernel() -> None:
    torch = FakeTorch()

    assert _torch_cuda_usable(torch, 0)
    assert torch.cuda.synchronized == [0]


def test_torch_cuda_probe_rejects_allocation_without_compatible_kernel() -> None:
    assert not _torch_cuda_usable(FakeTorch(fail_kernel=True), 0)


def test_torch_xpu_probe_and_auto_priority() -> None:
    torch = FakeXpuTorch()

    assert _torch_xpu_usable(torch, 0)
    assert _select_device("auto", torch) == "xpu:0"
    assert torch.xpu.synchronized == [0, 0]


def test_explicit_xpu_profile_mismatch_does_not_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("UTTERAN_PROFILE", "cpu")

    with pytest.raises(BackendUnavailableError, match=r"setup\.ps1 -Profile intel"):
        _select_device("xpu", FakeXpuTorch())


def test_xpu_out_of_memory_mentions_shared_system_ram() -> None:
    with pytest.raises(VramExhaustedError, match="システムRAM"):
        _raise_backend_error("話者分離", RuntimeError("XPU out of memory"))


def test_cpu_bad_allocation_mentions_system_ram() -> None:
    with pytest.raises(VramExhaustedError, match="システムRAM"):
        _raise_backend_error("話者分離", RuntimeError("bad allocation"), device="cpu")


@pytest.mark.parametrize(
    ("detail", "device", "expected"),
    [
        ("CUDA error: out of memory", "cuda:0", VramExhaustedError),
        ("cuDNN error: CUDNN_STATUS_NOT_INITIALIZED", "cuda:0", BackendUnavailableError),
        ("unexpected tensor shape", "cpu", BackendUnavailableError),
    ],
)
def test_backend_errors_keep_classification_and_record_cause(
    caplog: pytest.LogCaptureFixture, detail: str, device: str, expected: type[Exception]
) -> None:
    """bugfix-k: classification is unchanged, but the original exception is now
    logged and chained, and the user message carries its summary."""
    original = RuntimeError(detail)
    with (
        caplog.at_level(logging.ERROR, logger="utteran.diagnostics"),
        pytest.raises(expected) as raised,
    ):
        _raise_backend_error("話者分離", original, device=device)

    assert f"原因: RuntimeError: {detail}" in str(raised.value)
    assert raised.value.__cause__ is original
    [record] = [r for r in caplog.records if getattr(r, "utteran_diagnostic", False)]
    assert record.utteran_fields == {  # type: ignore[attr-defined]
        "backend": "pyannote",
        "phase": "話者分離",
        "error_class": "RuntimeError",
    }


# --- H2-C diarization device diagnostics ----------------------------------------------


class _Accelerator:
    def __init__(self, *, peak: object = 4096, with_api: bool = True) -> None:
        self.resets = 0
        self.queried: list[int | None] = []
        self._peak = peak
        if not with_api:
            self.reset_peak_memory_stats = None  # type: ignore[assignment]
            self.max_memory_allocated = None  # type: ignore[assignment]

    def reset_peak_memory_stats(self) -> None:
        self.resets += 1

    def max_memory_allocated(self, index: int | None = None) -> object:
        self.queried.append(index)
        return self._peak


def _loaded_backend(device: str = "cpu", **attributes: Any) -> PyannoteBackend:
    backend = PyannoteBackend(EmptyTokenProvider())
    backend._pipeline = FakePipeline()
    backend._model_id = "fake-model"
    backend._device = device
    for name, value in attributes.items():
        setattr(backend, name, value)
    return backend


def _diarize_recording(
    backend: PyannoteBackend, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, **kwargs: Any
) -> tuple[list[Any], BaseException | None]:
    from utteran.diagnostics import capture_diagnostics

    monkeypatch.setattr("utteran.diarization.pyannote._load_pcm_waveform", lambda _path: {})
    records: list[Any] = []
    error: BaseException | None = None
    with capture_diagnostics(records.append):
        try:
            backend.diarize(tmp_path / "a.wav", DiarizationOptions(num_speakers=2), **kwargs)
        except BaseException as exc:
            error = exc
    device = [r for r in records if r.kind == "diarization_device"]
    assert len(device) == 1
    return device, error


def test_diarize_records_cpu_completed_without_peak(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (record,), error = _diarize_recording(_loaded_backend(), tmp_path, monkeypatch)
    assert error is None
    assert (record.requested_kind, record.selected_kind, record.selected_index) == (
        "other",
        "cpu",
        None,
    )
    assert record.inference == "completed"
    assert record.device_peak_allocated_bytes is None
    assert record.kernel_execution == "unknown"
    assert record.dof_warnings == 0


def test_diarize_records_accelerator_peak_and_load_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    accelerator = _Accelerator(peak=12345)
    monkeypatch.setitem(__import__("sys").modules, "torch", SimpleNamespace(cuda=accelerator))
    backend = _loaded_backend(
        "cuda:1",
        _requested_kind="cuda",
        _model_to_completed=True,
        _offline_verification="passed",
    )
    (record,), _ = _diarize_recording(backend, tmp_path, monkeypatch)
    # The pipeline's outer window owns the reset; the selected ordinal is queried.
    assert accelerator.resets == 0
    assert accelerator.queried == [1]
    assert (record.selected_kind, record.selected_index) == ("cuda", 1)
    assert record.device_peak_allocated_bytes == 12345
    assert record.offline_verification == "passed"
    assert record.model_to_completed is True


@pytest.mark.parametrize(
    "torch_module",
    [
        SimpleNamespace(cuda=_Accelerator(with_api=False)),
        SimpleNamespace(),
        SimpleNamespace(cuda=_Accelerator(peak=-1)),
        SimpleNamespace(cuda=_Accelerator(peak="PRIVATE")),
    ],
)
def test_peak_is_none_when_api_missing_or_untrustworthy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, torch_module: Any
) -> None:
    monkeypatch.setitem(__import__("sys").modules, "torch", torch_module)
    (record,), error = _diarize_recording(_loaded_backend("cuda:0"), tmp_path, monkeypatch)
    assert error is None
    assert record.device_peak_allocated_bytes is None


def test_diarize_inference_failure_and_cancel_are_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from utteran.errors import CancelledError

    class Failing:
        def __call__(self, *_args: object, **_kwargs: object) -> Any:
            raise RuntimeError("synthetic private detail")

    backend = _loaded_backend(_pipeline=Failing())
    (record,), error = _diarize_recording(backend, tmp_path, monkeypatch)
    assert error is not None
    assert record.inference == "failed"
    assert "private" not in record.model_dump_json()

    class Cancelling:
        def __call__(self, *_args: object, **_kwargs: object) -> Any:
            raise CancelledError

    backend = _loaded_backend(_pipeline=Cancelling())
    (record,), error = _diarize_recording(backend, tmp_path, monkeypatch)
    assert isinstance(error, CancelledError)
    assert record.inference == "cancelled"


def test_cancel_before_inference_is_not_started(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from utteran.errors import CancelledError
    from utteran.types import CancelToken

    token = CancelToken()
    token.cancel()
    # raise_if_cancelled precedes the recorded region, so no record is required here.
    with pytest.raises(CancelledError):
        _loaded_backend().diarize(tmp_path / "a.wav", DiarizationOptions(), cancel=token)


def test_dof_warnings_are_counted_and_other_warnings_are_preserved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import warnings

    class Warning_:
        def __call__(self, *_args: object, **kwargs: Any) -> Any:
            for _ in range(2):
                text = "std(): degrees of freedom is <= 0 PRIVATE"
                warnings.warn(text, UserWarning, stacklevel=1)
            warnings.warn("unrelated synthetic notice", RuntimeWarning, stacklevel=1)
            return FakePipelineResult()

    backend = _loaded_backend(_pipeline=Warning_())
    with warnings.catch_warnings(record=True) as seen:
        warnings.simplefilter("always")
        (record,), error = _diarize_recording(backend, tmp_path, monkeypatch)
    assert error is None
    assert record.dof_warnings == 2
    assert "PRIVATE" not in record.model_dump_json()
    messages = [str(item.message) for item in seen]
    assert "unrelated synthetic notice" in messages
    assert sum("degrees of freedom" in message for message in messages) == 2


def FakePipelineResult() -> Any:
    annotation = FakeAnnotation([(0.0, 1.0, "SPEAKER_00")])
    return SimpleNamespace(speaker_diarization=annotation, exclusive_speaker_diarization=annotation)


class _LoadPipeline:
    def __init__(self, *, fail_on: set[str] | None = None) -> None:
        self.moves: list[str] = []
        self.fail_on = fail_on or set()

    def to(self, device: str) -> None:
        self.moves.append(device)
        if device in self.fail_on:
            raise RuntimeError("synthetic move failure")


def _load(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    device: str,
    selected: str,
    pipeline: _LoadPipeline,
    offline: bool = False,
    verify: Any = None,
) -> PyannoteBackend:
    import sys

    fake_torch = SimpleNamespace(device=lambda name: name)
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    pyannote_pkg = SimpleNamespace(
        audio=SimpleNamespace(Pipeline=SimpleNamespace(from_pretrained=lambda *_a, **_k: pipeline))
    )
    monkeypatch.setitem(sys.modules, "pyannote", pyannote_pkg)
    monkeypatch.setitem(sys.modules, "pyannote.audio", pyannote_pkg.audio)
    monkeypatch.setattr(PyannoteBackend, "is_available", classmethod(lambda _cls: True))
    monkeypatch.setattr("utteran.diarization.pyannote._select_device", lambda *_a: selected)
    monkeypatch.setattr(
        "utteran.diarization.pyannote._apply_debug_memory_fraction", lambda *_a: None
    )
    monkeypatch.setattr(
        "utteran.diarization.pyannote.record_backend_failure",
        lambda *_a, **_k: SimpleNamespace(user_hint=lambda: ""),
    )
    if offline:
        monkeypatch.setattr("utteran.diarization.community.load_pipeline", lambda _p: pipeline)
        monkeypatch.setattr("utteran.diarization.community.verify_pipeline_device", verify)
    backend = PyannoteBackend(EmptyTokenProvider(), offline=offline)
    backend.load(str(tmp_path), device)
    return backend


def test_load_records_requested_selected_and_auto_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pipeline = _LoadPipeline(fail_on={"xpu:0"})
    backend = _load(tmp_path, monkeypatch, device="auto", selected="xpu:0", pipeline=pipeline)
    assert pipeline.moves == ["xpu:0", "cpu"]
    assert backend._requested_kind == "xpu"
    assert backend._device == "cpu"
    assert backend._auto_fallback is True
    assert backend._model_to_completed is True
    (record,), _ = _diarize_recording(backend, tmp_path, monkeypatch)
    assert (record.requested_kind, record.selected_kind) == ("xpu", "cpu")
    assert record.auto_fallback_to_cpu is True


def test_load_without_fallback_reports_model_moved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = _load(tmp_path, monkeypatch, device="cpu", selected="cpu", pipeline=_LoadPipeline())
    assert (backend._auto_fallback, backend._model_to_completed) == (False, True)
    assert backend._offline_verification == "not_run"


def test_offline_verification_passed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[object] = []
    backend = _load(
        tmp_path,
        monkeypatch,
        device="cpu",
        selected="cpu",
        pipeline=_LoadPipeline(),
        offline=True,
        verify=lambda *_a: calls.append(1),
    )
    assert calls == [1]
    assert backend._offline_verification == "passed"


def test_offline_verification_failure_is_not_a_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def verify(*_args: object) -> None:
        raise RuntimeError("synthetic mismatch")

    with pytest.raises(Exception):  # noqa: B017
        _load(
            tmp_path,
            monkeypatch,
            device="cuda:0",
            selected="cuda:0",
            pipeline=_LoadPipeline(),
            offline=True,
            verify=verify,
        )


def test_warnings_are_reissued_and_counted_when_inference_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import warnings

    class WarnThenFail:
        def __call__(self, *_args: object, **_kwargs: object) -> Any:
            warnings.warn("std(): degrees of freedom is <= 0", UserWarning, stacklevel=1)
            warnings.warn("explains the failure", RuntimeWarning, stacklevel=1)
            raise RuntimeError("synthetic")

    backend = _loaded_backend(_pipeline=WarnThenFail())
    with warnings.catch_warnings(record=True) as seen:
        warnings.simplefilter("always")
        (record,), error = _diarize_recording(backend, tmp_path, monkeypatch)
    assert error is not None
    assert record.inference == "failed"
    assert record.dof_warnings == 1
    assert "explains the failure" in [str(item.message) for item in seen]
