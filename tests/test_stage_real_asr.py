"""D1-B (limited, #99/#112): child-side ASR stage factory ``prepare_asr_stage``.

Model-free: CTranslate2's ``WhisperModel``, the device probe, the native executable (a
Python stand-in launched at the real ``subprocess.Popen`` boundary) and the GPU lookups are
fakes; staging, the private stdin payload, request checks, the adapters' own load checks
and the D1-A ``runner._run`` sequence are product code. Nothing here is GPU, Intel or
Windows evidence (NOT_RUN); real CPU inference is a separate, manual harness run.
"""

from __future__ import annotations

import dataclasses
import json
import os
import subprocess
import sys
import wave
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar

import pytest

import utteran.asr.whisper_cpp as whisper_cpp
import utteran.stages.real_asr as real_asr
from utteran.asr.faster_whisper import FasterWhisperBackend
from utteran.asr.whisper_cpp import WhisperCppBackend
from utteran.capabilities import fingerprints
from utteran.capabilities.nvml import NvmlGpu
from utteran.config import Config, WhisperCppConfig
from utteran.devices import (
    FasterWhisperSelection,
    cuda_identity_digest,
    expected_cuda_identity,
)
from utteran.errors import (
    BackendUnavailableError,
    CancelledError,
    ComputeTypeMismatchError,
)
from utteran.models.catalog import get_model
from utteran.models.manager import ModelManager
from utteran.native import NativeBuilder
from utteran.pipeline import _asr_options
from utteran.stages import backends as stage_backends
from utteran.stages.contract import StageRequest, TranscriptionPayload
from utteran.stages.launcher import StageProcessError, file_sha256
from utteran.stages.real_asr import StageASR, prepare_asr_stage
from utteran.stages.runner import _run, error_code
from utteran.types import CancelToken
from utteran_contracts.worker import WorkerErrorCode
from utteran_contracts.worker_framing import ProtocolError

ROOT = Path(__file__).resolve().parents[1]
FW_FILES = ("model.bin", "tokenizer.json", "config.json", "preprocessor_config.json")
VAD = get_model("whisper-cpp-vad:silero-v6.2.0")
DIGEST = cuda_identity_digest("GPU-" + "00000000-0000-0000-0000-000000000001")
OTHER_DIGEST = cuda_identity_digest("GPU-" + "00000000-0000-0000-0000-000000000002")


def _wav(path: Path, seconds: float = 2.0) -> Path:
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16_000)
        wav.writeframes(b"\0\0" * int(16_000 * seconds))
    return path


@dataclasses.dataclass
class Case:
    request: StageRequest
    config: Config
    model_id: str
    model_root: Path
    native_root: Path | None
    model_dir: Path


def _config(backend: str, model_dir: Path, device: str, compute: str, **extra: Any) -> Config:
    asr: dict[str, Any] = {
        "backend": backend,
        "model": str(model_dir),
        "device": device,
        "compute_type": compute,
        "language": "ja",
        "initial_prompt": "",
    }
    general = extra.pop("general", {})
    asr.update(extra)
    return Config.model_validate(
        {"asr": asr, "diarization": {"enabled": False}, "general": general}
    )


def _request(config: Config, audio: Path, **change: Any) -> StageRequest:
    options = dataclasses.asdict(_asr_options(config, config.asr.backend))
    data: dict[str, Any] = {
        "request_id": "r1",
        "stage": "asr",
        "backend": config.asr.backend,
        "model": config.asr.model,
        "device": config.asr.device,
        "audio_path": str(audio.resolve()),
        "audio_sha256": file_sha256(audio),
        "asr": {**options, "compute_type": config.asr.compute_type},
    }
    asr_change = change.pop("asr", {})
    data["asr"].update(asr_change)
    data.update(change)
    return StageRequest.model_validate(data)


def _faster_whisper(
    tmp_path: Path, device: str = "cpu", compute: str = "int8", **extra: Any
) -> Case:
    model_root = tmp_path / "models"
    entry = get_model("tiny", backend="faster-whisper")
    model_dir = ModelManager(model_root).managed_path(entry)
    model_dir.mkdir(parents=True)
    for name in FW_FILES:
        (model_dir / name).write_text("{}", encoding="utf-8")
    config = _config("faster-whisper", model_dir, device, compute, **extra)
    audio = _wav(tmp_path / "audio.wav")
    return Case(_request(config, audio), config, "tiny", model_root, None, model_dir)


def _enter(case: Case, **override: Any) -> Any:
    request = override.pop("request", case.request)
    values: dict[str, Any] = {
        "config": case.config,
        "model_id": case.model_id,
        "native_root": case.native_root,
        "model_root": case.model_root,
    }
    values.update(override)
    return prepare_asr_stage(request, **values)


def _code(case: Case, **override: Any) -> WorkerErrorCode:
    request = override.pop("request", case.request)
    with pytest.raises(ProtocolError) as caught, _enter(case, request=request, **override):
        pytest.fail("the factory must refuse before yielding")
    return caught.value.code


class FakeWhisperModel:
    """CTranslate2 stand-in: records the load and the options, reads the real WAV."""

    loads: ClassVar[list[dict[str, Any]]] = []
    calls: ClassVar[list[dict[str, Any]]] = []
    compute = "int8_float32"

    def __init__(self, source: str, **kwargs: Any) -> None:
        FakeWhisperModel.loads.append({"source": source, **kwargs})
        index = kwargs["device_index"]
        self.model = SimpleNamespace(
            device=kwargs["device"], device_index=[index], compute_type=self.compute
        )

    def transcribe(self, audio: str, **options: Any) -> tuple[Any, Any]:
        FakeWhisperModel.calls.append(options)
        with wave.open(audio, "rb") as wav:
            duration = wav.getnframes() / wav.getframerate()
        word = SimpleNamespace(start=0.25, end=1.0, word="合成", probability=0.5)
        segment = SimpleNamespace(start=0.25, end=1.0, text="合成", words=[word])
        return iter([segment]), SimpleNamespace(duration=duration, language="ja")


@pytest.fixture
def fake_ct2(monkeypatch: pytest.MonkeyPatch) -> type[FakeWhisperModel]:
    FakeWhisperModel.loads = []
    FakeWhisperModel.calls = []
    FakeWhisperModel.compute = "int8_float32"

    def select(device: str, compute: str) -> FasterWhisperSelection:
        if device == "cpu":
            return FasterWhisperSelection("cpu", 0, compute, None, None)
        index = int(device.partition(":")[2])
        return FasterWhisperSelection(
            "cuda", index, compute, None, ("float32", "int8", "int8_float32")
        )

    monkeypatch.setattr("faster_whisper.WhisperModel", FakeWhisperModel)
    monkeypatch.setattr("utteran.asr.faster_whisper.select_faster_whisper_device", select)
    monkeypatch.setattr("utteran.asr.faster_whisper.preload_ctranslate2_cuda_libraries", lambda: ())
    return FakeWhisperModel


@pytest.fixture
def no_load(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Any adapter load during a refused request fails the test."""
    loads: list[str] = []

    def refuse(self: Any, *args: Any) -> None:
        loads.append(type(self).__name__)
        raise AssertionError("adapter load must not run")

    monkeypatch.setattr(FasterWhisperBackend, "load", refuse)
    monkeypatch.setattr(WhisperCppBackend, "load", refuse)
    return loads


def _emit_log() -> tuple[list[tuple[str, dict[str, Any]]], Any]:
    events: list[tuple[str, dict[str, Any]]] = []
    return events, lambda kind, **payload: events.append((kind, payload))


# --------------------------------------------------------------------------- refusals


def test_factory_yields_the_local_only_adapter_without_loading(
    tmp_path: Path, no_load: list[str]
) -> None:
    case = _faster_whisper(tmp_path)
    with _enter(case) as backend:
        assert isinstance(backend, StageASR)
        assert isinstance(backend.adapter, FasterWhisperBackend)
        assert backend.adapter._local_only is True
    assert no_load == []


def _change_request(case: Case, **change: Any) -> StageRequest:
    data = case.request.model_dump(mode="json")
    asr = change.pop("asr", None)
    if asr is not None:
        data["asr"].update(asr)
    data.update(change)
    return StageRequest.model_validate(data)


@pytest.mark.parametrize(
    ("change", "code"),
    [
        # canonical catalogue ID only: no alias, key, Hub ID, path or other backend's ID
        ({"model_id": "auto"}, WorkerErrorCode.INVALID_CONTEXT),
        ({"model_id": "faster-whisper:tiny"}, WorkerErrorCode.INVALID_CONTEXT),
        ({"model_id": "Systran/faster-whisper-tiny"}, WorkerErrorCode.INVALID_CONTEXT),
        ({"model_id": "tiny-q5_1"}, WorkerErrorCode.INVALID_CONTEXT),
        ({"model_id": " tiny"}, WorkerErrorCode.INVALID_CONTEXT),
        ({"model_id": "base"}, WorkerErrorCode.INVALID_CONTEXT),  # not the managed directory
        # managed roots must be explicit absolute directories
        ({"model_root": Path("relative")}, WorkerErrorCode.INVALID_CONTEXT),
        ({"model_root": Path("/nonexistent-utteran-root")}, WorkerErrorCode.INVALID_CONTEXT),
        ({"native_root": "/not-a-path-object"}, WorkerErrorCode.INVALID_CONTEXT),
        # a GPU binding for a CPU request is a malformed context
        ({"cuda_identity": ("cuda:0", DIGEST)}, WorkerErrorCode.INVALID_CONTEXT),
    ],
)
def test_private_context_refusals(
    tmp_path: Path, no_load: list[str], change: dict[str, Any], code: WorkerErrorCode
) -> None:
    case = _faster_whisper(tmp_path)
    assert _code(case, **change) is code
    assert no_load == []


@pytest.mark.parametrize(
    ("request_change", "code"),
    [
        ({"model": "relative/tiny"}, WorkerErrorCode.INVALID_CONTEXT),
        ({"model": "Systran/faster-whisper-tiny"}, WorkerErrorCode.INVALID_CONTEXT),
        ({"model": "/models/../tiny"}, WorkerErrorCode.INVALID_CONTEXT),
        ({"backend": "synthetic"}, WorkerErrorCode.UNSUPPORTED_SETTING),
        ({"backend": "openvino-genai"}, WorkerErrorCode.UNSUPPORTED_SETTING),
        ({"backend": "whisper-cpp"}, WorkerErrorCode.INVALID_CONTEXT),  # config differs
        ({"device": "cuda:0"}, WorkerErrorCode.INVALID_CONTEXT),  # not the frozen device
        ({"asr": {"compute_type": "float32"}}, WorkerErrorCode.INVALID_CONTEXT),
        ({"asr": {"beam_size": 4}}, WorkerErrorCode.UNSUPPORTED_SETTING),
        ({"asr": {"word_timestamps": False}}, WorkerErrorCode.UNSUPPORTED_SETTING),
        ({"asr": {"initial_prompt": "x"}}, WorkerErrorCode.UNSUPPORTED_SETTING),
        ({"asr": {"vad_filter": False}}, WorkerErrorCode.UNSUPPORTED_SETTING),
        ({"asr": {"language": "en"}}, WorkerErrorCode.UNSUPPORTED_SETTING),
    ],
)
def test_request_must_be_the_frozen_configuration(
    tmp_path: Path,
    no_load: list[str],
    request_change: dict[str, Any],
    code: WorkerErrorCode,
) -> None:
    case = _faster_whisper(tmp_path)
    request = _change_request(case, **request_change)
    if request.model != case.request.model:
        # A path or Hub ID that the config itself also names is still refused.
        case.config.asr.model = request.model
    assert _code(case, request=request) is code
    assert no_load == []


def test_wrong_stage_and_unknown_runtime_are_refused(
    tmp_path: Path, no_load: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _faster_whisper(tmp_path)
    diarization = StageRequest.model_validate(
        {
            **case.request.model_dump(mode="json", exclude={"asr"}),
            "stage": "diarization",
            "diarization": {"num_speakers": None, "min_speakers": None, "max_speakers": None},
        }
    )
    assert _code(case, request=diarization) is WorkerErrorCode.INVALID_CONTEXT
    original = real_asr.importlib.util.find_spec
    monkeypatch.setattr(
        real_asr.importlib.util,
        "find_spec",
        lambda name, *a: None if name == "faster_whisper" else original(name, *a),
    )
    assert _code(case) is WorkerErrorCode.DEPENDENCY_MISSING
    assert no_load == []


@pytest.mark.parametrize(
    ("device", "compute", "code"),
    [
        ("cpu", "auto", WorkerErrorCode.UNSUPPORTED_SETTING),
        ("cpu", "default", WorkerErrorCode.UNSUPPORTED_SETTING),
        ("cpu", "int8_float16", WorkerErrorCode.UNSUPPORTED_SETTING),  # not a CPU recipe type
        ("cpu", "bfloat16", WorkerErrorCode.UNSUPPORTED_SETTING),
        ("cpu:0", "int8", WorkerErrorCode.UNSUPPORTED_SETTING),
        ("cuda", "int8", WorkerErrorCode.UNSUPPORTED_SETTING),  # ordinal must be explicit
        ("xpu:0", "int8", WorkerErrorCode.UNSUPPORTED_SETTING),
        ("vulkan", "ggml", WorkerErrorCode.UNSUPPORTED_SETTING),
    ],
)
def test_route_must_be_an_implemented_recipe(
    tmp_path: Path, no_load: list[str], device: str, compute: str, code: WorkerErrorCode
) -> None:
    case = _faster_whisper(tmp_path, device=device, compute=compute)
    assert _code(case) is code
    assert no_load == []


@pytest.mark.parametrize(
    "general",
    [
        {"native_dir": "/opt/native"},
        {"venv_dir": "/opt/venv"},
        {"raw_subprocess_logs": True},
    ],
)
def test_caller_runtime_directories_are_refused(
    tmp_path: Path, no_load: list[str], general: dict[str, Any]
) -> None:
    case = _faster_whisper(tmp_path, general=general)
    assert _code(case) is WorkerErrorCode.INVALID_CONTEXT
    assert no_load == []


def test_missing_model_files_are_refused_before_load(tmp_path: Path, no_load: list[str]) -> None:
    case = _faster_whisper(tmp_path)
    (case.model_dir / "tokenizer.json").unlink()
    assert _code(case) is WorkerErrorCode.MODEL_MISSING
    for name in FW_FILES:
        (case.model_dir / name).unlink(missing_ok=True)
    case.model_dir.rmdir()
    assert _code(case) is WorkerErrorCode.MODEL_MISSING
    assert no_load == []


def test_without_a_managed_root_only_the_structural_checks_apply(
    tmp_path: Path, fake_ct2: type[FakeWhisperModel]
) -> None:
    case = _faster_whisper(tmp_path)
    with _enter(case, model_root=None) as backend:
        assert isinstance(backend, StageASR)


# --------------------------------------------------------------------------- CUDA binding


def _single_gpu(monkeypatch: pytest.MonkeyPatch, ordinal: int | None = 0) -> None:
    gpu = NvmlGpu(uuid="GPU-" + "synthetic", name="Synthetic GPU", memory_total=None)
    target = None if ordinal is None else fingerprints.CudaTarget(gpu, ordinal)
    monkeypatch.setattr(fingerprints, "cuda_target", lambda: target)
    for name in fingerprints.CUDA_ENVIRONMENT:
        monkeypatch.delenv(name, raising=False)


def test_unbound_cuda_needs_exactly_one_provable_gpu(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_ct2: type[FakeWhisperModel]
) -> None:
    case = _faster_whisper(tmp_path, device="cuda:0")
    _single_gpu(monkeypatch, None)  # several GPUs (or no NVML): a binding is required
    assert _code(case) is WorkerErrorCode.INVALID_CONTEXT
    _single_gpu(monkeypatch, 1)  # the one GPU is not at the requested ordinal
    assert _code(case) is WorkerErrorCode.INVALID_CONTEXT
    _single_gpu(monkeypatch, 0)
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "0")
    assert _code(case) is WorkerErrorCode.INVALID_CONTEXT
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES")
    with _enter(case) as backend:
        _run(case.request, backend, CancelToken(), _emit_log()[1])
    assert fake_ct2.loads[0]["device"] == "cuda" and fake_ct2.loads[0]["device_index"] == 0


@pytest.mark.parametrize(
    "identity",
    [
        ("cuda:1", DIGEST),  # another ordinal
        ("cuda", DIGEST),
        ("auto", DIGEST),
        ("cuda:0", "not-a-digest"),
        ("cuda:0",),
        ["cuda:0", DIGEST],
        ("cuda:0", DIGEST, "extra"),
    ],
)
def test_invalid_bindings_are_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_load: list[str], identity: Any
) -> None:
    case = _faster_whisper(tmp_path, device="cuda:0")
    _single_gpu(monkeypatch)
    assert _code(case, cuda_identity=identity) is WorkerErrorCode.INVALID_CONTEXT
    assert no_load == []


def test_binding_is_checked_at_load_and_cleared_after(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_ct2: type[FakeWhisperModel]
) -> None:
    case = _faster_whisper(tmp_path, device="cuda:0")
    _single_gpu(monkeypatch, None)  # binding replaces the single-GPU rule
    actual = {"digest": OTHER_DIGEST}
    monkeypatch.setattr(
        "utteran.devices.runtime_cuda_identity_digest", lambda index: actual["digest"]
    )
    environment = dict(os.environ)
    with _enter(case, cuda_identity=("cuda:0", DIGEST)) as backend:
        assert expected_cuda_identity("asr") == ("cuda:0", DIGEST)
        assert dict(os.environ) == environment  # never copied into the environment
        with pytest.raises(BackendUnavailableError):
            _run(case.request, backend, CancelToken(), _emit_log()[1])
        assert fake_ct2.loads == []  # the mismatch stops before CTranslate2 loads
    assert expected_cuda_identity("asr") is None
    actual["digest"] = DIGEST
    events, emit = _emit_log()
    with _enter(case, cuda_identity=("cuda:0", DIGEST)) as backend:
        result = _run(case.request, backend, CancelToken(), emit)
        assert any(type(r).__name__ == "GpuIdentityDiagnostic" for r in backend.diagnostics)
    assert result["device"] == "cuda:0"
    assert DIGEST not in json.dumps(result) and DIGEST not in json.dumps(events)


def test_cuda_route_or_precision_mismatch_does_not_succeed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_ct2: type[FakeWhisperModel]
) -> None:
    case = _faster_whisper(tmp_path, device="cuda:0")
    _single_gpu(monkeypatch)
    fake_ct2.compute = "float32"  # a non-quantized replica never satisfies int8
    with pytest.raises(ComputeTypeMismatchError), _enter(case) as backend:
        _run(case.request, backend, CancelToken(), _emit_log()[1])
    fake_ct2.compute = "int8_float32"  # supported concretisation (#128 rule, unchanged)
    with _enter(case) as backend:
        _run(case.request, backend, CancelToken(), _emit_log()[1])
        assert backend.adapter.effective_compute_type == "int8_float32"


# --------------------------------------------------------------------------- vertical path


def test_runner_sequence_with_the_real_faster_whisper_adapter(
    tmp_path: Path, fake_ct2: type[FakeWhisperModel]
) -> None:
    case = _faster_whisper(tmp_path)
    events, emit = _emit_log()
    with _enter(case) as backend:
        result = _run(case.request, backend, CancelToken(), emit)
        assert backend.adapter.effective_compute_type == "int8_float32"
    phases = [payload["phase"] for kind, payload in events if kind == "stage_lifecycle"]
    assert phases == ["loading", "running", "unloading", "unloaded"]
    (load,) = fake_ct2.loads
    assert load["source"] == str(case.model_dir) and load["local_files_only"] is True
    assert (load["device"], load["compute_type"]) == ("cpu", "int8")
    (options,) = fake_ct2.calls
    expected = case.request.asr.model_dump(exclude={"compute_type"})  # type: ignore[union-attr]
    assert options == expected
    payload = TranscriptionPayload.model_validate(result)
    assert payload.duration == 2.0 and payload.segments[0].words[0].start == 0.25
    # faster-whisper reports the loaded local directory: the D1-A parent check holds.
    stage_backends._check_identity(case.request, payload.backend, payload.model_id, payload.device)


def test_load_accepts_only_the_frozen_request(
    tmp_path: Path, fake_ct2: type[FakeWhisperModel]
) -> None:
    case = _faster_whisper(tmp_path)
    with _enter(case) as backend:
        for args in (
            ("/other", "cpu", "int8"),
            (case.request.model, "cuda:0", "int8"),
            (case.request.model, "cpu", "float32"),
        ):
            with pytest.raises(ProtocolError):
                backend.load(*args)
        with pytest.raises(ProtocolError):
            backend.transcribe(Path(case.request.audio_path), _asr_options(case.config))
        backend.load(case.request.model, "cpu", "int8")
        with pytest.raises(ProtocolError):
            backend.load(case.request.model, "cpu", "int8")  # loads once
    assert len(fake_ct2.loads) == 1


def test_result_identity_is_checked_not_rewritten(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_ct2: type[FakeWhisperModel]
) -> None:
    case = _faster_whisper(tmp_path)
    original = FasterWhisperBackend.transcribe

    def other_device(self: FasterWhisperBackend, *args: Any, **kwargs: Any) -> Any:
        result = original(self, *args, **kwargs)
        return dataclasses.replace(result, device="cuda:0")

    monkeypatch.setattr(FasterWhisperBackend, "transcribe", other_device)
    with pytest.raises(ProtocolError) as caught, _enter(case) as backend:
        _run(case.request, backend, CancelToken(), _emit_log()[1])
    assert caught.value.code is WorkerErrorCode.ARTIFACT_INVALID


def test_abort_and_failures_never_succeed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_ct2: type[FakeWhisperModel]
) -> None:
    case = _faster_whisper(tmp_path)
    unloads: list[int] = []
    original_unload = FasterWhisperBackend.unload

    def counting_unload(self: FasterWhisperBackend) -> None:
        unloads.append(1)
        original_unload(self)

    monkeypatch.setattr(FasterWhisperBackend, "unload", counting_unload)
    cancel = CancelToken()

    def cancelling(kind: str, **payload: Any) -> None:
        if kind == "stage_progress":
            cancel.cancel()

    with pytest.raises(CancelledError), _enter(case) as backend:
        _run(case.request, backend, cancel, cancelling)
    assert len(unloads) == 1  # released once, by the runner's finally

    def failing_model(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("synthetic init failure: unable to open file")

    monkeypatch.setattr("faster_whisper.WhisperModel", failing_model)
    with pytest.raises(Exception) as caught, _enter(case) as backend:
        _run(case.request, backend, CancelToken(), _emit_log()[1])
    assert error_code(caught.value) is WorkerErrorCode.MODEL_MISSING
    assert len(unloads) == 2

    monkeypatch.setattr("faster_whisper.WhisperModel", FakeWhisperModel)

    def failing_unload(self: FasterWhisperBackend) -> None:
        raise RuntimeError("synthetic unload failure")

    monkeypatch.setattr(FasterWhisperBackend, "unload", failing_unload)
    with pytest.raises(RuntimeError), _enter(case) as backend:
        _run(case.request, backend, CancelToken(), _emit_log()[1])


# --------------------------------------------------------------------------- whisper.cpp


def _whisper_cpp(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    variant: str = "vulkan",
    vad: bool = True,
    runnable: bool = True,
) -> Case:
    model_root = tmp_path / "models"
    native_root = tmp_path / "native"
    native_root.mkdir()
    entry = get_model("base", backend="whisper-cpp")
    model_dir = ModelManager(model_root).managed_path(entry)
    model_dir.mkdir(parents=True)
    (model_dir / "ggml-base.bin").write_bytes(b"model")
    for suffix in ("xml", "bin"):
        (model_dir / f"ggml-base-encoder-openvino.{suffix}").write_bytes(b"ir")
    vad_dir = ModelManager(model_root).managed_path(VAD)
    vad_dir.mkdir(parents=True)
    (vad_dir / (VAD.artifact_filename or "")).write_bytes(b"vad")
    executable = tmp_path / "native-build" / "whisper-cli"
    executable.parent.mkdir()
    executable.write_bytes(b"")
    manifest = {"backends": {variant: {"executable": str(executable)}}}

    def worker_executable(self: NativeBuilder, data: Any, requested: str) -> Path | None:
        # Only the injected managed root resolves; the ambient data root never does.
        if self.native_dir != native_root or not runnable or requested != variant:
            return None
        return executable

    monkeypatch.setattr(NativeBuilder, "load_manifest", lambda self: manifest)
    monkeypatch.setattr(NativeBuilder, "worker_executable", worker_executable)
    monkeypatch.setattr(
        "utteran.capabilities.fingerprints.native_fingerprints", lambda *a: ("a" * 64, "b" * 64)
    )
    monkeypatch.setattr(
        whisper_cpp,
        "resolve_data_paths",
        lambda: pytest.fail("the private path must not read the ambient data root"),
    )
    monkeypatch.setenv("UTTERAN_PROFILE", "intel")
    config = _config(
        "whisper-cpp",
        model_dir,
        variant,
        "ggml",
        word_timestamps="always",
        initial_prompt="非公開の合成プロンプト",
        whisper_cpp={"variant": variant, "vad": vad},
    )
    audio = _wav(tmp_path / "audio.wav")
    return Case(_request(config, audio), config, "base", model_root, native_root, model_dir)


class FailingNative:
    """Stands in for ``_run_process`` only: a native child that fails once launched."""

    def __init__(self) -> None:
        self.commands: list[list[str]] = []

    def __call__(
        self,
        command: list[str],
        variant: str,
        progress: Any,
        cancel: Any,
        *,
        private_cwd: Path | None = None,
    ) -> str:
        assert private_cwd is not None
        self.commands.append(list(command))
        raise BackendUnavailableError("synthetic native failure")


_NATIVE_CHILD = r"""
import json, pathlib, sys
body = sys.stdin.buffer.read()
pathlib.Path(sys.argv[1]).write_bytes(body)
args = body.decode("utf-8").split("\0")[:-1]
for flag in ("-m", "-f", "--vad-model"):
    staged = pathlib.Path(args[args.index(flag) + 1])
    if staged.is_absolute() or not staged.is_file():
        sys.exit(3)
output = pathlib.Path(args[args.index("-of") + 1]).with_suffix(".json")
output.write_text(json.dumps({
    "result": {"language": "ja"},
    "transcription": [{"offsets": {"from": 250, "to": 1000}, "text": "x", "tokens": []}],
}), encoding="utf-8")
print("utteran encoder Vulkan0", file=sys.stderr)
"""


def test_whisper_cpp_private_route_through_the_runner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Through the unmocked ``_run_process``: the OS boundary is ``subprocess.Popen``.

    The private path turns the built argument list into a NUL-separated stdin payload and
    launches ``[executable, "--utteran-stdin"]``; the prompt and staged names reach the
    native child on stdin only, never in its argv or environment.
    """
    case = _whisper_cpp(tmp_path, monkeypatch)
    prompt = "非公開の合成プロンプト"
    capture = tmp_path / "stdin.bin"
    launches: list[tuple[list[str], dict[str, str], Path]] = []
    real_popen = subprocess.Popen
    monkeypatch.setattr(whisper_cpp, "resolve_runtime_library_dirs", lambda _: ())
    monkeypatch.setattr(
        "utteran.capabilities.fingerprints.windows_display_adapter",
        lambda: ("Synthetic GPU", "PCI\\VEN_8086", "0"),
    )
    monkeypatch.setattr(whisper_cpp, "_private_route", lambda stderr, v: ("vulkan", "vulkan"))

    def launch(command: list[str], **kwargs: Any) -> Any:
        launches.append((list(command), dict(kwargs["env"]), Path(kwargs["cwd"])))
        child = [sys.executable, "-I", "-c", _NATIVE_CHILD, str(capture)]
        return real_popen(child, **kwargs)

    monkeypatch.setattr(whisper_cpp.subprocess, "Popen", launch)
    with _enter(case) as backend:
        assert isinstance(backend.adapter, WhisperCppBackend)
        assert backend.adapter._allow_fallback is False
        result = _run(case.request, backend, CancelToken(), _emit_log()[1])
    ((argv, environment, cwd),) = launches
    executable = NativeBuilder(case.native_root or tmp_path).worker_executable({}, "vulkan")
    assert argv == [str(executable), "--utteran-stdin"]
    assert not cwd.exists()  # private staging directory removed after the run
    exposed = json.dumps([argv[1:], sorted(environment.items())], ensure_ascii=False)
    for private in (prompt, str(case.model_root), str(case.model_dir), case.request.audio_path):
        assert private not in exposed
    payload_args = capture.read_bytes().decode("utf-8").split("\0")[:-1]
    assert payload_args[payload_args.index("--prompt") + 1] == prompt  # on stdin only
    assert "--vad-model" in payload_args  # Silero VAD from the injected model root
    assert not any(str(tmp_path) in arg for arg in payload_args)  # relative staging only
    payload = TranscriptionPayload.model_validate(result)
    assert (payload.backend, payload.device, payload.model_id) == ("whisper-cpp", "vulkan", "base")
    assert payload.duration == 1.0  # whisper.cpp's own time base (no WAV duration in JSON)
    # Integration gap (recorded, not papered over): whisper.cpp reports the canonical ID,
    # so the D1-A parent identity check that expects request.model refuses it.
    with pytest.raises(StageProcessError):
        stage_backends._check_identity(
            case.request, payload.backend, payload.model_id, payload.device
        )


def test_whisper_cpp_native_failure_has_a_fixed_code_and_no_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _whisper_cpp(tmp_path, monkeypatch)
    native = FailingNative()
    monkeypatch.setattr(whisper_cpp, "_run_process", native)
    with pytest.raises(BackendUnavailableError) as caught, _enter(case) as backend:
        _run(case.request, backend, CancelToken(), _emit_log()[1])
    assert error_code(caught.value) is WorkerErrorCode.DEPENDENCY_MISSING
    assert len(native.commands) == 1  # no second variant tried


def test_whisper_cpp_refusals_before_load(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_load: list[str]
) -> None:
    case = _whisper_cpp(tmp_path, monkeypatch)
    assert _code(case, native_root=None) is WorkerErrorCode.INVALID_CONTEXT
    assert _code(case, model_root=None) is WorkerErrorCode.INVALID_CONTEXT
    assert _code(case, model_id="tiny") is WorkerErrorCode.INVALID_CONTEXT
    monkeypatch.delenv("UTTERAN_PROFILE")
    assert _code(case) is WorkerErrorCode.INVALID_CONTEXT  # no profile: refused, not weakened
    monkeypatch.setenv("UTTERAN_PROFILE", "intel")
    vulkan_on_openvino = _change_request(case, device="openvino")
    assert _code(case, request=vulkan_on_openvino) is WorkerErrorCode.INVALID_CONTEXT
    int8 = _change_request(case, asr={"compute_type": "int8"})
    case.config.asr.compute_type = "int8"
    assert _code(case, request=int8) is WorkerErrorCode.UNSUPPORTED_SETTING
    case.config.asr.compute_type = "ggml"
    vad_file = ModelManager(case.model_root).managed_path(VAD) / (VAD.artifact_filename or "")
    vad_file.unlink()
    assert _code(case) is WorkerErrorCode.MODEL_MISSING  # never silently without VAD
    vad_file.write_bytes(b"vad")
    (case.model_dir / "ggml-base.bin").unlink()
    assert _code(case) is WorkerErrorCode.MODEL_MISSING
    assert no_load == []


@pytest.mark.parametrize(
    ("variant", "code"),
    [("cpu", WorkerErrorCode.UNSUPPORTED_SETTING), ("openvino", WorkerErrorCode.MODEL_MISSING)],
)
def test_whisper_cpp_variant_recipes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    no_load: list[str],
    variant: str,
    code: WorkerErrorCode,
) -> None:
    case = _whisper_cpp(tmp_path, monkeypatch, variant=variant)
    for suffix in ("xml", "bin"):
        (case.model_dir / f"ggml-base-encoder-openvino.{suffix}").unlink()
    assert _code(case) is code
    assert no_load == []


def test_whisper_cpp_unpinned_native_entry_is_not_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_load: list[str]
) -> None:
    case = _whisper_cpp(tmp_path, monkeypatch, runnable=False)
    assert _code(case) is WorkerErrorCode.DEPENDENCY_MISSING
    assert no_load == []


def test_openvino_vulkan_is_not_expressible_in_the_d1a_request(tmp_path: Path) -> None:
    case = _faster_whisper(tmp_path)
    with pytest.raises(ValueError):
        _change_request(case, device="openvino_vulkan")


def test_private_roots_keep_the_old_constructor_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(BackendUnavailableError):
        WhisperCppBackend(WhisperCppConfig(), private_roots=(tmp_path, tmp_path))
    with pytest.raises(BackendUnavailableError):
        WhisperCppBackend(
            WhisperCppConfig(),
            private_model=("base", tmp_path),
            private_roots=(Path("x"), tmp_path),
        )
    ambient = SimpleNamespace(native=tmp_path / "ambient-native", models=tmp_path / "ambient")
    monkeypatch.setattr(whisper_cpp, "resolve_data_paths", lambda: ambient)
    legacy = WhisperCppBackend(WhisperCppConfig(), private_model=("base", tmp_path))
    assert legacy._private_native_root() == ambient.native
    assert legacy._private_model_root() == ambient.models
    injected = WhisperCppBackend(
        WhisperCppConfig(),
        private_model=("base", tmp_path),
        private_roots=(tmp_path / "n", tmp_path / "m"),
    )
    assert injected._private_native_root() == tmp_path / "n"
    assert injected._private_model_root() == tmp_path / "m"


# --------------------------------------------------------------------------- 1 request/1 child


def test_parent_and_child_are_separate_processes(tmp_path: Path) -> None:
    """The parent side imports no inference code; private context only on stdin."""
    case = _faster_whisper(tmp_path)
    context = {
        "model_id": case.model_id,
        "model_root": str(case.model_root),
        "native_root": None,
        "cuda_identity": None,
        "config": case.config.model_dump(mode="json"),
    }
    harness = ROOT / "tools" / "research" / "stage_asr" / "harness.py"
    parent = (
        "import json, runpy, sys\n"
        f"h = runpy.run_path({str(harness)!r})\n"
        "request, context = json.loads(sys.stdin.read())\n"
        "code, records = h['run_child'](h['Path'](sys.executable), request, context,"
        " synthetic_runtime=True)\n"
        "argv = h['child_command'](h['Path'](sys.executable), synthetic_runtime=True)\n"
        "env = h['child_environment']()\n"
        "heavy = sorted(m for m in sys.modules if m.split('.')[0] in"
        " {'utteran', 'faster_whisper', 'ctranslate2', 'torch'})\n"
        "print(json.dumps({'code': code, 'records': records, 'argv': argv, 'env': env,"
        " 'heavy': heavy}))\n"
    )
    completed = subprocess.run(
        [sys.executable, "-I", "-c", parent],
        input=json.dumps([case.request.model_dump(mode="json"), context]),
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr[-2000:]
    report = json.loads(completed.stdout)
    assert report["heavy"] == []
    assert report["code"] == 0, report["records"]
    kinds = [record["type"] for record in report["records"]]
    assert kinds[-1] == "stage_completed"
    assert [r["phase"] for r in report["records"] if r["type"] == "stage_lifecycle"] == [
        "loading",
        "running",
        "unloading",
        "unloaded",
    ]
    exposed = json.dumps([report["argv"], report["env"]])
    for private in (str(case.model_root), str(case.model_dir), case.request.audio_path):
        assert private not in exposed
    assert not any(name.startswith(("UTTERAN_", "HF_", "CUDA_")) for name in report["env"])
