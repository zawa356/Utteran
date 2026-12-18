"""D1-B (nightly task B): child-side pyannote community-1 stage factory.

Synthetic only. PyTorch, pyannote.audio, NVML and the CUDA driver lookup are fakes; the
real ``PyannoteBackend(offline=True)`` and ``utteran.diarization.community`` checks run on
top of them. Nothing here is evidence of real GPU, Windows, XPU or community-1 inference
(NOT_RUN: no model download, no credentials, no hardware in CI).
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import math
import os
import socket
import subprocess
import sys
import wave
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from utteran.config import Config
from utteran.devices import cuda_identity_digest, expected_cuda_identity
from utteran.diagnostics import capture_diagnostics
from utteran.diarization import community
from utteran.diarization import pyannote as adapter
from utteran.errors import (
    BackendUnavailableError,
    CancelledError,
    ModelNotFoundError,
    VramExhaustedError,
)
from utteran.stages import real_diarization as rd
from utteran.stages import runner
from utteran.stages.contract import DiarizationPayload, StageRequest
from utteran.types import (
    CancelToken,
    DiarizationOptions,
    DiarizationResult,
    Segment,
    SpeakerTurn,
    TranscriptionResult,
    Word,
)
from utteran_contracts.worker import WorkerErrorCode
from utteran_contracts.worker_framing import ProtocolError

# Synthetic GPU UUIDs, assembled at runtime (never real identifiers).
GPU_X = "GPU-" + "-".join(("1" * 8, "0" * 4, "0" * 4, "0" * 4, "0" * 11 + "1"))
GPU_Y = "GPU-" + "-".join(("2" * 8, "0" * 4, "0" * 4, "0" * 4, "0" * 11 + "2"))
REGULAR = [(0.0, 1.25, "SPEAKER_00"), (1.0, 2.5, "SPEAKER_01"), (2.5, 3.0, "SPEAKER_00")]
EXCLUSIVE = [(0.0, 1.0, "SPEAKER_00"), (1.0, 2.5, "SPEAKER_01"), (2.5, 3.0, "SPEAKER_00")]


# --------------------------------------------------------------------------- fakes


class FakeDevice:
    def __init__(self, name: str) -> None:
        kind, _, index = name.partition(":")
        self.type = kind
        self.index = int(index) if index else None

    def __eq__(self, other: object) -> bool:
        return isinstance(other, FakeDevice) and (self.type, self.index) == (
            other.type,
            other.index,
        )

    def __hash__(self) -> int:
        return hash((self.type, self.index))

    def __str__(self) -> str:
        return self.type if self.index is None else f"{self.type}:{self.index}"


class FakeTensor:
    def __init__(self) -> None:
        self.device = FakeDevice("cpu")


class FakeModule:
    def __init__(self) -> None:
        self.tensors = (FakeTensor(), FakeTensor())

    def parameters(self) -> tuple[FakeTensor, ...]:
        return self.tensors

    def buffers(self) -> tuple[FakeTensor, ...]:
        return ()


class FakeAnnotation:
    def __init__(self, values: list[tuple[float, float, str]]) -> None:
        self._values = values

    def itertracks(self, *, yield_label: bool) -> list[tuple[Any, None, str]]:
        assert yield_label
        return [(SimpleNamespace(start=s, end=e), None, label) for s, e, label in self._values]


class FakePipeline:
    def __init__(self, world: World) -> None:
        self.world = world
        self._segmentation = SimpleNamespace(model=FakeModule())
        self._embedding = SimpleNamespace(model_=FakeModule())

    def to(self, device: FakeDevice) -> None:
        self.world.log.append(("to", str(device), expected_cuda_identity("diarization")))
        # ``stray`` simulates an SDK that silently leaves weights on another device.
        target = FakeDevice(self.world.stray) if self.world.stray else device
        for module in (self._segmentation.model, self._embedding.model_):
            for tensor in module.tensors:
                tensor.device = target

    def __call__(self, audio: object, *, hook: Any, **options: object) -> Any:
        self.world.log.append(("diarize", options, expected_cuda_identity("diarization")))
        hook("segmentation", None, file={"uri": "synthetic"}, total=2, completed=1)
        if self.world.on_infer is not None:
            self.world.on_infer()
        hook("embeddings", None, total=2, completed=2)
        return SimpleNamespace(
            speaker_diarization=FakeAnnotation(self.world.regular),
            exclusive_speaker_diarization=FakeAnnotation(self.world.exclusive),
        )


class FakeProbe:
    def __add__(self, _value: object) -> FakeProbe:
        return self

    def cpu(self) -> FakeProbe:
        return self

    def item(self) -> float:
        return 2.0


class FakeAccelerator:
    def __init__(self, world: World, kind: str) -> None:
        self.world = world
        self.kind = kind

    def _count(self) -> int:
        return self.world.cuda_count if self.kind == "cuda" else self.world.xpu_count

    def is_available(self) -> bool:
        return self._count() > 0

    def device_count(self) -> int:
        return self._count()

    def synchronize(self, _index: int) -> None:
        pass

    def get_device_name(self, _index: int) -> str:
        return "Synthetic Arc"

    def get_device_properties(self, index: int) -> Any:
        uuid = self.world.torch_uuids.get(index, "absent")
        if uuid == "error":
            raise RuntimeError("synthetic properties failure")
        return SimpleNamespace() if uuid == "absent" else SimpleNamespace(uuid=uuid)

    def max_memory_allocated(self, _index: int | None = None) -> int:
        return 4096

    def empty_cache(self) -> None:
        self.world.log.append(("empty_cache", self.kind, expected_cuda_identity("diarization")))


class FakeTorch:
    def __init__(self, world: World) -> None:
        self.world = world
        self.cuda = FakeAccelerator(world, "cuda")
        self.xpu = FakeAccelerator(world, "xpu")

    def device(self, name: str) -> FakeDevice:
        return FakeDevice(name)

    def ones(self, _size: int, *, device: str) -> FakeProbe:
        if device in self.world.unusable:
            raise RuntimeError("synthetic: no kernel image")
        return FakeProbe()


class World(SimpleNamespace):
    cuda_count: int
    xpu_count: int
    driver: list[str]
    torch_uuids: dict[int, str]
    unusable: set[str]
    stray: str | None
    on_infer: Any
    regular: list[tuple[float, float, str]]
    exclusive: list[tuple[float, float, str]]
    log: list[Any]
    loaded_from: list[Path]
    audio_read: list[Path]


def _no_network(*_args: object, **_kwargs: object) -> Any:
    raise AssertionError("network, Hub, cache or credential access attempted")


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> World:
    state = World(
        cuda_count=0,
        xpu_count=0,
        driver=[],
        torch_uuids={},
        unusable=set(),
        stray=None,
        on_infer=None,
        regular=list(REGULAR),
        exclusive=list(EXCLUSIVE),
        log=[],
        loaded_from=[],
        audio_read=[],
    )
    fake_torch = FakeTorch(state)
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    hub = SimpleNamespace(from_pretrained=_no_network)
    pyannote_pkg = SimpleNamespace(audio=SimpleNamespace(Pipeline=hub))
    monkeypatch.setitem(sys.modules, "pyannote", pyannote_pkg)
    monkeypatch.setitem(sys.modules, "pyannote.audio", pyannote_pkg.audio)
    monkeypatch.setattr(adapter.PyannoteBackend, "is_available", classmethod(lambda _c: True))
    monkeypatch.setattr(rd, "_sdk_version", lambda: community.SDK_VERSION)

    def load_pipeline(root: Path) -> FakePipeline:
        state.loaded_from.append(root)
        return FakePipeline(state)

    monkeypatch.setattr(community, "load_pipeline", load_pipeline)

    def read_audio(path: Path) -> dict[str, Any]:
        state.audio_read.append(path)
        return {"waveform": "synthetic", "sample_rate": 16_000}

    monkeypatch.setattr(adapter, "_load_pcm_waveform", read_audio)
    # Non-local access of any kind fails the test: Hub, managed-model lookup, token
    # providers (env, dotenv, keyring) and sockets.
    monkeypatch.setattr(adapter, "find_runtime_model", _no_network)
    monkeypatch.setattr(adapter, "_resolve_cached_model", _no_network)
    for name in ("EnvironmentTokenProvider", "DotEnvTokenProvider", "KeyringTokenProvider"):
        monkeypatch.setattr(f"utteran.config.{name}.get_token", _no_network)
    monkeypatch.setattr(socket.socket, "connect", _no_network)
    monkeypatch.delenv("UTTERAN_DEBUG_ACCELERATOR_MEMORY_FRACTION", raising=False)
    monkeypatch.delenv("UTTERAN_PROFILE", raising=False)

    from utteran.capabilities import fingerprints, nvml

    def ordinal_uuid(ordinal: int, lib: Any = None) -> str | None:
        return state.driver[ordinal] if 0 <= ordinal < len(state.driver) else None

    monkeypatch.setattr(nvml, "cuda_ordinal_uuid", ordinal_uuid)
    monkeypatch.setattr(
        fingerprints,
        "single_cuda_gpu",
        lambda: SimpleNamespace(uuid=state.driver[0]) if len(state.driver) == 1 else None,
    )
    monkeypatch.setattr(fingerprints, "native_fingerprints", lambda *_a: ("fp-a", "fp-b"))
    monkeypatch.setattr(
        fingerprints, "windows_display_adapter", lambda: ("Synthetic Arc", "v", "d")
    )
    return state


# --------------------------------------------------------------------------- helpers


def _wav(path: Path, seconds: float = 3.0) -> Path:
    with wave.open(str(path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(16_000)
        audio.writeframes(b"\1\0" * int(16_000 * seconds))
    return path


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _model_dir(tmp_path: Path) -> Path:
    root = tmp_path / "models" / "community-1"
    root.mkdir(parents=True)
    return root


def _config(model: Path | str, device: str = "cpu", **diarization: Any) -> Config:
    settings: dict[str, Any] = {"enabled": True, "model": str(model), "device": device}
    settings.update(diarization)
    return Config.model_validate({"diarization": settings})


def _request(audio: Path, model: Path | str, device: str = "cpu", **changes: Any) -> StageRequest:
    data: dict[str, Any] = {
        "request_id": "d1b-req",
        "stage": "diarization",
        "backend": "pyannote",
        "model": str(model),
        "device": device,
        "audio_path": str(audio.resolve()),
        "audio_sha256": _sha256(audio),
        "diarization": {"num_speakers": None, "min_speakers": None, "max_speakers": None},
    }
    data.update(changes)
    return StageRequest.model_validate(data)


def _setup(tmp_path: Path, device: str = "cpu", **diarization: Any) -> tuple[StageRequest, Config]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    audio = _wav(tmp_path / "normalized.wav")
    model = _model_dir(tmp_path)
    options = {
        key: (diarization.get(key) or None)
        for key in ("num_speakers", "min_speakers", "max_speakers")
    }
    return (
        _request(audio, model, device, diarization=options),
        _config(model, device, **diarization),
    )


def _run(
    request: StageRequest,
    config: Config,
    *,
    cuda_identity: tuple[str, str] | None = None,
    cancel: CancelToken | None = None,
) -> tuple[dict[str, Any], list[tuple[str, dict[str, Any]]]]:
    """``runner._run`` inside the factory: what the stage child does for one request."""
    events: list[tuple[str, dict[str, Any]]] = []
    with rd.prepare_diarization_stage(
        request, config=config, model_id=community.MODEL, cuda_identity=cuda_identity
    ) as backend:
        payload = runner._run(
            request, backend, cancel or CancelToken(), lambda k, **p: events.append((k, p))
        )
    return payload, events


def _refused(code: WorkerErrorCode, call: Any, *args: Any, **kwargs: Any) -> None:
    with pytest.raises(ProtocolError) as caught:
        call(*args, **kwargs)
    assert caught.value.code is code


def _bind(device: str, gpu: str) -> tuple[str, str]:
    return (device, cuda_identity_digest(gpu))


def _phases(events: list[tuple[str, dict[str, Any]]]) -> list[str]:
    return [payload["phase"] for kind, payload in events if kind == "stage_lifecycle"]


# --------------------------------------------------------------------------- B-1 checks


def test_default_cpu_runs_offline_through_the_runner_path(world: World, tmp_path: Path) -> None:
    request, config = _setup(tmp_path)
    payload, events = _run(request, config)
    assert _phases(events) == ["loading", "running", "unloading", "unloaded"]
    result = DiarizationPayload.model_validate(payload)
    # The adapter's own identity, which is exactly what the parent proxy requires.
    assert (result.backend, result.model_id, result.device) == (
        "pyannote",
        request.model,
        "cpu",
    )
    assert result.memory is None  # unknown in the child; the parent owns memory
    assert result.num_speakers == 2
    assert [(t.start, t.end, t.speaker) for t in result.turns] == REGULAR
    assert result.exclusive_turns is not None
    assert [(t.start, t.end, t.speaker) for t in result.exclusive_turns] == EXCLUSIVE
    assert world.loaded_from == [Path(request.model)]
    assert world.audio_read == [Path(request.audio_path)]
    assert world.log[0][:2] == ("to", "cpu")
    assert world.log[1][1] == {}  # no speaker constraint passed to pyannote
    from utteran.stages.backends import _check_identity

    _check_identity(request, result.backend, result.model_id, result.device)


def test_explicit_speaker_constraints_reach_pyannote(world: World, tmp_path: Path) -> None:
    request, config = _setup(tmp_path, num_speakers=2)
    _run(request, config)
    assert world.log[1][1] == {"num_speakers": 2}
    world.log.clear()
    request, config = _setup(tmp_path / "range", min_speakers=1, max_speakers=3)
    _run(request, config)
    assert world.log[1][1] == {"min_speakers": 1, "max_speakers": 3}


@pytest.mark.parametrize(
    ("settings", "request_options"),
    [
        ({"num_speakers": 2}, {"num_speakers": 3}),
        ({}, {"num_speakers": 2}),
        ({"num_speakers": 2}, {}),
        ({"min_speakers": 2}, {"min_speakers": 2, "max_speakers": 4}),
        ({}, {"num_speakers": 2, "min_speakers": 1}),
        ({}, {"min_speakers": 4, "max_speakers": 2}),
    ],
)
def test_speaker_options_must_match_the_frozen_settings(
    world: World, tmp_path: Path, settings: dict[str, int], request_options: dict[str, int]
) -> None:
    request, config = _setup(tmp_path, **settings)
    options = {"num_speakers": None, "min_speakers": None, "max_speakers": None}
    options.update(request_options)
    assert request.diarization is not None
    bad = request.model_copy(update={"diarization": request.diarization.model_copy(update=options)})
    _refused(
        WorkerErrorCode.INVALID_CONTEXT,
        rd.validate_stage_request,
        bad,
        config=config,
        model_id=community.MODEL,
    )


@pytest.mark.parametrize(
    "values",
    [(0, 0, 0), (2, 0, 0), (0, 1, 0), (0, 0, 5), (0, 2, 4), (64, 0, 0)],
)
def test_options_match_the_pipeline_derivation(values: tuple[int, int, int]) -> None:
    from utteran.pipeline import _diarization_options

    num, low, high = values
    config = _config("/m", num_speakers=num, min_speakers=low, max_speakers=high)
    assert rd.expected_options(config) == _diarization_options(config)


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"stage": "asr"}, WorkerErrorCode.UNSUPPORTED_SETTING),
        ({"backend": "synthetic"}, WorkerErrorCode.UNSUPPORTED_SETTING),
        ({"device": "cuda"}, WorkerErrorCode.INVALID_CONTEXT),
        ({"device": "xpu"}, WorkerErrorCode.INVALID_CONTEXT),
        ({"device": "mps"}, WorkerErrorCode.INVALID_CONTEXT),
        ({"device": "cuda:0"}, WorkerErrorCode.INVALID_CONTEXT),  # differs from settings
    ],
)
def test_request_identity_refusals(
    world: World, tmp_path: Path, change: dict[str, Any], code: WorkerErrorCode
) -> None:
    request, config = _setup(tmp_path)
    data = request.model_dump()
    data.update(change)
    if change.get("stage") == "asr":
        data.pop("diarization")
        data["asr"] = {
            "language": "ja",
            "initial_prompt": None,
            "vad_filter": True,
            "beam_size": 5,
            "condition_on_previous_text": False,
            "word_timestamps": True,
            "compute_type": "int8",
        }
    _refused(
        code,
        rd.validate_stage_request,
        StageRequest.model_validate(data),
        config=config,
        model_id=community.MODEL,
    )


def test_auto_and_unknown_keys_never_reach_the_factory(tmp_path: Path) -> None:
    request, _ = _setup(tmp_path)
    for change in ({"device": "auto"}, {"token": "x"}, {"config": {}}):
        with pytest.raises(ValidationError):
            StageRequest.model_validate(request.model_dump() | change)


@pytest.mark.parametrize(
    "model_id",
    ["pyannote/speaker-diarization-3.1", "community-1", "", community.MODEL + " "],
)
def test_canonical_model_id_is_exact(world: World, tmp_path: Path, model_id: str) -> None:
    request, config = _setup(tmp_path)
    _refused(
        WorkerErrorCode.UNSUPPORTED_SETTING,
        rd.validate_stage_request,
        request,
        config=config,
        model_id=model_id,
    )


def test_settings_disabled_or_other_backend_are_refused(world: World, tmp_path: Path) -> None:
    request, config = _setup(tmp_path)
    for change in ({"enabled": False}, {"backend": "other"}):
        changed = config.model_copy(deep=True)
        for key, value in change.items():
            setattr(changed.diarization, key, value)
        _refused(
            WorkerErrorCode.UNSUPPORTED_SETTING,
            rd.validate_stage_request,
            request,
            config=changed,
            model_id=community.MODEL,
        )
    _refused(
        WorkerErrorCode.INVALID_CONTEXT,
        rd.validate_stage_request,
        request,
        config=request,  # raw data is not the typed settings
        model_id=community.MODEL,
    )


def test_model_must_be_the_explicit_local_directory(world: World, tmp_path: Path) -> None:
    request, _ = _setup(tmp_path)
    model = Path(request.model)
    audio = Path(request.audio_path)
    other = tmp_path / "models" / "other"
    other.mkdir()
    cases = [
        # The Hub ID is a name, never a load location.
        (community.MODEL, community.MODEL, WorkerErrorCode.INVALID_CONTEXT),
        ("models/community-1", "models/community-1", WorkerErrorCode.INVALID_CONTEXT),
        (str(model), str(other), WorkerErrorCode.INVALID_CONTEXT),  # differs from settings
        (
            str(model.parent) + os.sep + ".." + os.sep + model.parent.name + os.sep + model.name,
            None,
            WorkerErrorCode.INVALID_CONTEXT,
        ),
        (str(model) + os.sep, None, WorkerErrorCode.INVALID_CONTEXT),
        (str(tmp_path / "models" / "missing"), None, WorkerErrorCode.MODEL_MISSING),
        (str(audio), None, WorkerErrorCode.MODEL_MISSING),  # a file, not a directory
    ]
    link = tmp_path / "models" / "linked"
    try:
        link.symlink_to(model, target_is_directory=True)
    except OSError:  # Windows without the symlink privilege: the case cannot be built
        pass
    else:
        cases.append((str(link), None, WorkerErrorCode.INVALID_CONTEXT))
    for request_model, settings_model, code in cases:
        changed = _config(settings_model or request_model)
        _refused(
            code,
            rd.validate_stage_request,
            request.model_copy(update={"model": request_model}),
            config=changed,
            model_id=community.MODEL,
        )
    assert world.loaded_from == []


def test_sdk_presence_and_version_are_checked_before_load(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request, config = _setup(tmp_path)
    for version in (None, "4.0.6", "4.0.7.post1"):
        monkeypatch.setattr(rd, "_sdk_version", lambda v=version: v)
        _refused(
            WorkerErrorCode.DEPENDENCY_MISSING,
            rd.validate_stage_request,
            request,
            config=config,
            model_id=community.MODEL,
        )
    assert world.loaded_from == []


def test_unverified_assets_are_refused_inside_the_offline_load(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real community.load_pipeline: missing or wrong bytes never reach the SDK."""
    monkeypatch.undo()  # drop the fake loader, keep only what this test needs
    monkeypatch.setitem(sys.modules, "torch", FakeTorch(world))
    sdk_package = SimpleNamespace(audio=SimpleNamespace(Pipeline=SimpleNamespace()))
    monkeypatch.setitem(sys.modules, "pyannote", sdk_package)
    monkeypatch.setitem(sys.modules, "pyannote.audio", sdk_package.audio)
    monkeypatch.setattr(adapter.PyannoteBackend, "is_available", classmethod(lambda _c: True))
    monkeypatch.setattr(rd, "_sdk_version", lambda: community.SDK_VERSION)
    real_version = importlib.metadata.version
    sdk = {"version": community.SDK_VERSION}
    monkeypatch.setattr(
        importlib.metadata,
        "version",
        lambda name: sdk["version"] if name == "pyannote.audio" else real_version(name),
    )
    request, config = _setup(tmp_path)
    model = Path(request.model)
    with pytest.raises(ModelNotFoundError):  # no assets at all
        _run(request, config)
    (model / "config.yaml").write_bytes(b"#" * 444)  # right size, wrong blob
    with pytest.raises(ModelNotFoundError):
        _run(request, config)
    assert runner.error_code(ModelNotFoundError()) is WorkerErrorCode.MODEL_MISSING
    sdk["version"] = "4.0.6"  # the adapter's own pin still holds behind the factory
    monkeypatch.setattr(rd, "_sdk_version", lambda: community.SDK_VERSION)
    with pytest.raises(BackendUnavailableError):
        _run(request, config)


# --------------------------------------------------------------------------- CUDA / XPU


def test_bound_cuda_gpu_is_checked_before_and_during_the_whole_run(
    world: World, tmp_path: Path
) -> None:
    world.cuda_count = 2
    world.driver = [GPU_Y, GPU_X]
    world.torch_uuids = {1: GPU_X.removeprefix("GPU-")}
    request, config = _setup(tmp_path, device="cuda:1")
    binding = _bind("cuda:1", GPU_X)
    records: list[Any] = []
    with capture_diagnostics(records.append):
        payload, _events = _run(request, config, cuda_identity=binding)
    assert payload["device"] == "cuda:1"
    # The binding was in force at load (move), inference and unload, then lifted.
    assert [entry[-1] for entry in world.log] == [binding, binding, binding]
    assert world.log[-1][:2] == ("empty_cache", "cuda")
    assert expected_cuda_identity("diarization") is None
    identity = [r for r in records if r.kind == "gpu_identity"]
    assert identity and all(
        (r.result, r.driver_check, r.torch_check) == ("matched", "matched", "matched")
        for r in identity
    )
    text = json.dumps([r.model_dump(mode="json") for r in records]) + json.dumps(payload)
    for secret in (binding[1], GPU_X, GPU_X.removeprefix("GPU-")):
        assert secret not in text
    assert str(tmp_path) not in json.dumps([r.model_dump(mode="json") for r in records])


def test_driver_only_match_is_recorded_as_such(world: World, tmp_path: Path) -> None:
    world.cuda_count = 2
    world.driver = [GPU_Y, GPU_X]
    world.torch_uuids = {}  # this torch exposes no UUID
    request, config = _setup(tmp_path, device="cuda:1")
    records: list[Any] = []
    with capture_diagnostics(records.append):
        _run(request, config, cuda_identity=_bind("cuda:1", GPU_X))
    last = [r for r in records if r.kind == "gpu_identity"][-1]
    assert (last.result, last.driver_check, last.torch_check) == (
        "matched",
        "matched",
        "unavailable",
    )


@pytest.mark.parametrize(
    ("driver", "torch_uuid", "expected"),
    [
        ([GPU_Y, GPU_X], GPU_Y.removeprefix("GPU-"), ("mismatch", "matched", "mismatch")),
        ([GPU_X, GPU_Y], GPU_X.removeprefix("GPU-"), ("mismatch", "mismatch", "not_checked")),
        ([GPU_Y], GPU_X.removeprefix("GPU-"), ("unknown", "unknown", "not_checked")),
        ([GPU_Y, GPU_X], "error", ("unknown", "matched", "error")),
    ],
)
def test_wrong_or_unprovable_gpu_is_refused_before_any_weights_load(
    world: World,
    tmp_path: Path,
    driver: list[str],
    torch_uuid: str,
    expected: tuple[str, str, str],
) -> None:
    world.cuda_count = 2
    world.driver = driver
    world.torch_uuids = {1: torch_uuid}
    request, config = _setup(tmp_path, device="cuda:1")
    records: list[Any] = []
    events: list[Any] = []
    with (
        capture_diagnostics(records.append),
        pytest.raises(BackendUnavailableError),
        rd.prepare_diarization_stage(
            request,
            config=config,
            model_id=community.MODEL,
            cuda_identity=_bind("cuda:1", GPU_X),
        ) as backend,
    ):
        runner._run(request, backend, CancelToken(), lambda k, **p: events.append(k))
    assert world.loaded_from == [] and world.log == []
    last = [r for r in records if r.kind == "gpu_identity"][-1]
    assert (last.result, last.driver_check, last.torch_check) == expected
    assert expected_cuda_identity("diarization") is None


@pytest.mark.parametrize(
    ("device", "binding"),
    [
        ("cuda:0", ("cuda:1", GPU_X)),  # binding for another ordinal
        ("cpu", ("cuda:0", GPU_X)),  # a binding never travels to the CPU
        ("xpu:0", ("cuda:0", GPU_X)),
    ],
)
def test_binding_must_name_the_requested_cuda_ordinal(
    world: World, tmp_path: Path, device: str, binding: tuple[str, str]
) -> None:
    request, config = _setup(tmp_path, device=device)
    _refused(
        WorkerErrorCode.INVALID_CONTEXT,
        rd.validate_stage_request,
        request,
        config=config,
        model_id=community.MODEL,
        cuda_identity=_bind(*binding),
    )
    for index, malformed in enumerate((("cuda:0", "not-a-digest"), ("cuda:0",), ["cuda:0", "x"])):
        request, config = _setup(tmp_path / f"malformed{index}", device="cuda:0")
        _refused(
            WorkerErrorCode.INVALID_CONTEXT,
            rd.validate_stage_request,
            request,
            config=config,
            model_id=community.MODEL,
            cuda_identity=malformed,
        )


def _nothing_reached_the_gpu(world: World) -> bool:
    return world.loaded_from == [] and not any(entry[0] in {"to", "diarize"} for entry in world.log)


def test_unbound_cuda_needs_a_single_provable_gpu_and_never_falls_back(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from utteran.capabilities import nvml

    world.cuda_count = 1
    world.driver = [GPU_X]
    request, config = _setup(tmp_path, device="cuda:0")
    payload, _events = _run(request, config)
    assert payload["device"] == "cuda:0"
    assert world.loaded_from and ("to", "cuda:0", None) in world.log
    # Not provable without a binding: refused before the loader, the move and inference.
    unprovable = {
        "several GPUs": (2, [GPU_X, GPU_Y]),
        "several PyTorch devices, one driver GPU": (2, [GPU_X]),
        "driver GPU unknown": (1, []),
    }
    for counts, driver in unprovable.values():
        world.cuda_count, world.driver = counts, driver
        world.log.clear()
        world.loaded_from.clear()
        with pytest.raises(BackendUnavailableError):
            _run(request, config)
        assert _nothing_reached_the_gpu(world)
    world.cuda_count, world.driver = 1, [GPU_X]
    world.log.clear()
    world.loaded_from.clear()
    with monkeypatch.context() as patch:  # ordinal 0 is another GPU than the single one
        patch.setattr(nvml, "cuda_ordinal_uuid", lambda _ordinal, lib=None: GPU_Y)
        with pytest.raises(BackendUnavailableError):
            _run(request, config)
    assert _nothing_reached_the_gpu(world)
    with monkeypatch.context() as patch:  # an unreadable answer is not a proof
        patch.setattr(nvml, "cuda_ordinal_uuid", _no_network)
        with pytest.raises(BackendUnavailableError):
            _run(request, config)
    assert _nothing_reached_the_gpu(world)
    other, other_config = _setup(tmp_path / "ordinal", device="cuda:1")
    world.cuda_count, world.driver = 2, [GPU_X, GPU_Y]
    with pytest.raises(BackendUnavailableError):  # no binding: only ordinal 0
        _run(other, other_config)
    assert _nothing_reached_the_gpu(world)
    # The bound path keeps its own driver and PyTorch checks and still runs.
    world.torch_uuids = {1: GPU_Y.removeprefix("GPU-")}
    payload, _events = _run(other, other_config, cuda_identity=_bind("cuda:1", GPU_Y))
    assert payload["device"] == "cuda:1"
    world.cuda_count, world.driver, world.torch_uuids = 1, [GPU_X], {}
    world.unusable = {"cuda:0"}
    world.log.clear()
    with pytest.raises(BackendUnavailableError):  # explicit device: no CPU retry
        _run(request, config)
    assert not any(entry[:2] == ("to", "cpu") for entry in world.log)


def test_sdk_leaving_weights_on_another_device_is_refused(world: World, tmp_path: Path) -> None:
    world.cuda_count = 1
    world.driver = [GPU_X]
    world.stray = "cpu"
    request, config = _setup(tmp_path, device="cuda:0")
    with pytest.raises(BackendUnavailableError):
        _run(request, config)


def test_xpu_keeps_the_existing_profile_and_ordinal_checks(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.xpu_count = 1
    request, config = _setup(tmp_path, device="xpu:0")
    payload, _events = _run(request, config)
    assert payload["device"] == "xpu:0"
    assert world.log[-1][:2] == ("empty_cache", "xpu")
    monkeypatch.setenv("UTTERAN_PROFILE", "cuda")
    with pytest.raises(BackendUnavailableError):
        _run(request, config)
    monkeypatch.setenv("UTTERAN_PROFILE", "intel")
    world.xpu_count = 2
    request, config = _setup(tmp_path / "second", device="xpu:1")
    with pytest.raises(BackendUnavailableError):  # only ordinal 0 of one adapter
        _run(request, config)


# --------------------------------------------------------------------------- lifecycle


def test_oom_keeps_its_class_and_never_retries_elsewhere(world: World, tmp_path: Path) -> None:
    world.cuda_count = 1
    world.driver = [GPU_X]

    def oom() -> None:
        raise RuntimeError("CUDA out of memory (synthetic)")

    world.on_infer = oom
    request, config = _setup(tmp_path, device="cuda:0")
    events: list[Any] = []
    with (
        pytest.raises(VramExhaustedError) as caught,
        rd.prepare_diarization_stage(request, config=config, model_id=community.MODEL) as backend,
    ):
        runner._run(request, backend, CancelToken(), lambda k, **p: events.append((k, p)))
    assert runner.error_code(caught.value) is WorkerErrorCode.OUT_OF_MEMORY
    assert _phases(events) == ["loading", "running", "unloading"]
    assert [entry[1] for entry in world.log if entry[0] == "to"] == ["cuda:0"]
    assert world.log[-1][:2] == ("empty_cache", "cuda")  # unloaded


def test_cancel_during_inference_unloads(world: World, tmp_path: Path) -> None:
    cancel = CancelToken()
    world.on_infer = cancel.cancel
    request, config = _setup(tmp_path)
    with pytest.raises(CancelledError) as caught:
        _run(request, config, cancel=cancel)
    assert runner.error_code(caught.value) is WorkerErrorCode.CANCELLED
    assert world.audio_read  # inference had started


class StubAdapter(adapter.DiarizationBackend):
    name = "pyannote"

    def __init__(
        self,
        result: DiarizationResult | None = None,
        fail_unload: bool = False,
        fail_load: BaseException | None = None,
    ):
        self.calls: list[str] = []
        self.result = result
        self.fail_unload = fail_unload
        self.fail_load = fail_load

    @classmethod
    def is_available(cls) -> bool:
        return True

    @classmethod
    def available_devices(cls) -> list[Any]:
        return []

    def load(self, model_id: str, device: str) -> None:
        self.calls.append("load")
        if self.fail_load is not None:
            raise self.fail_load

    def diarize(self, audio_path: Path, options: Any, progress: Any = None, cancel: Any = None):
        self.calls.append("diarize")
        assert self.result is not None
        return self.result

    def unload(self) -> None:
        self.calls.append("unload")
        if self.fail_unload:
            raise RuntimeError("synthetic unload failure")


def _result(request: StageRequest, **changes: Any) -> DiarizationResult:
    values: dict[str, Any] = {
        "turns": [SpeakerTurn(*turn) for turn in REGULAR],
        "exclusive_turns": [SpeakerTurn(*turn) for turn in EXCLUSIVE],
        "num_speakers": 2,
        "backend": "pyannote",
        "model_id": request.model,
        "device": request.device,
    }
    values.update(changes)
    return DiarizationResult(**values)


def test_bound_backend_accepts_only_its_own_request(tmp_path: Path) -> None:
    request, _ = _setup(tmp_path, num_speakers=2)
    stub = StubAdapter(_result(request))
    bound = rd.BoundDiarizationBackend(stub, request)
    options = DiarizationOptions(num_speakers=2)
    audio = Path(request.audio_path)
    _refused(WorkerErrorCode.INVALID_CONTEXT, bound.diarize, audio, options)  # not loaded
    _refused(WorkerErrorCode.INVALID_CONTEXT, bound.load, str(tmp_path), request.device)
    _refused(WorkerErrorCode.INVALID_CONTEXT, bound.load, request.model, "cuda:0")
    bound.load(request.model, request.device)
    _refused(WorkerErrorCode.INVALID_CONTEXT, bound.load, request.model, request.device)
    _refused(WorkerErrorCode.INVALID_CONTEXT, bound.diarize, audio, DiarizationOptions())
    _refused(WorkerErrorCode.INVALID_CONTEXT, bound.diarize, tmp_path / "other.wav", options)
    assert bound.diarize(audio, options) is stub.result
    bound.unload()
    assert stub.calls == ["load", "diarize", "unload"]


def test_unload_failure_is_a_failure_and_is_not_repeated(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request, config = _setup(tmp_path)
    stub = StubAdapter(_result(request), fail_unload=True)
    monkeypatch.setattr(adapter, "PyannoteBackend", lambda *_a, **_k: stub)
    events: list[Any] = []
    with (
        pytest.raises(RuntimeError),
        rd.prepare_diarization_stage(request, config=config, model_id=community.MODEL) as backend,
    ):
        runner._run(request, backend, CancelToken(), lambda k, **p: events.append((k, p)))
    assert stub.calls == ["load", "diarize", "unload"]
    assert runner.error_code(RuntimeError()) is WorkerErrorCode.CORE_FAILURE
    assert "unloaded" not in _phases(events)


def test_factory_does_not_load_and_unloads_a_backend_left_loaded(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request, config = _setup(tmp_path)
    stub = StubAdapter(_result(request))
    monkeypatch.setattr(adapter, "PyannoteBackend", lambda *_a, **_k: stub)
    with rd.prepare_diarization_stage(request, config=config, model_id=community.MODEL) as backend:
        assert stub.calls == []
        backend.load(request.model, request.device)
    assert stub.calls == ["load", "unload"]


@pytest.mark.parametrize(
    ("failure", "code"),
    [
        (VramExhaustedError("synthetic"), WorkerErrorCode.OUT_OF_MEMORY),
        (CancelledError(), WorkerErrorCode.CANCELLED),
        (ModelNotFoundError("synthetic"), WorkerErrorCode.MODEL_MISSING),
        (RuntimeError("synthetic"), WorkerErrorCode.CORE_FAILURE),
    ],
)
@pytest.mark.parametrize("fail_unload", [False, True])
def test_failed_load_is_cleaned_up_once_and_stays_a_failure(
    world: World,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure: BaseException,
    code: WorkerErrorCode,
    fail_unload: bool,
) -> None:
    request, config = _setup(tmp_path)
    # Through the runner, whose ``finally`` unloads again.
    stub = StubAdapter(_result(request), fail_unload=fail_unload, fail_load=failure)
    monkeypatch.setattr(adapter, "PyannoteBackend", lambda *_a, **_k: stub)
    events: list[Any] = []
    with (
        pytest.raises(type(failure)) as caught,
        rd.prepare_diarization_stage(request, config=config, model_id=community.MODEL) as backend,
    ):
        runner._run(request, backend, CancelToken(), lambda k, **p: events.append((k, p)))
    assert caught.value is failure
    assert runner.error_code(caught.value) is code
    assert stub.calls == ["load", "unload"]
    assert "running" not in _phases(events)
    # Alone, leaving the context after the failed load.
    stub = StubAdapter(_result(request), fail_unload=fail_unload, fail_load=failure)
    monkeypatch.setattr(adapter, "PyannoteBackend", lambda *_a, **_k: stub)
    with rd.prepare_diarization_stage(request, config=config, model_id=community.MODEL) as alone:
        with pytest.raises(type(failure)):
            alone.load(request.model, request.device)
        alone.unload()
        _refused(WorkerErrorCode.INVALID_CONTEXT, alone.load, request.model, request.device)
    assert stub.calls == ["load", "unload"]


def test_a_refused_load_never_reaches_the_adapter(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.cuda_count, world.driver = 2, [GPU_X, GPU_Y]
    request, config = _setup(tmp_path, device="cuda:0")
    stub = StubAdapter(_result(request))
    monkeypatch.setattr(adapter, "PyannoteBackend", lambda *_a, **_k: stub)
    with (
        pytest.raises(BackendUnavailableError),
        rd.prepare_diarization_stage(request, config=config, model_id=community.MODEL) as backend,
    ):
        runner._run(request, backend, CancelToken(), lambda *_a, **_k: None)
    assert stub.calls == []
    # The existing classification of an unverified device is kept.
    assert runner.error_code(BackendUnavailableError("x")) is WorkerErrorCode.DEPENDENCY_MISSING
    # One attempt only: once refused, the same backend does not try again.
    with rd.prepare_diarization_stage(request, config=config, model_id=community.MODEL) as alone:
        with pytest.raises(BackendUnavailableError):
            alone.load(request.model, request.device)
        world.cuda_count, world.driver = 1, [GPU_X]
        _refused(WorkerErrorCode.INVALID_CONTEXT, alone.load, request.model, request.device)
    assert stub.calls == []


def test_the_backend_is_not_reusable_after_the_context(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request, config = _setup(tmp_path)
    audio = Path(request.audio_path)
    options = DiarizationOptions(**request.diarization.model_dump())  # type: ignore[union-attr]
    # Through the runner.
    stub = StubAdapter(_result(request))
    monkeypatch.setattr(adapter, "PyannoteBackend", lambda *_a, **_k: stub)
    with rd.prepare_diarization_stage(request, config=config, model_id=community.MODEL) as used:
        runner._run(request, used, CancelToken(), lambda *_a, **_k: None)
    # Alone, never loaded inside the context.
    unused_stub = StubAdapter(_result(request))
    monkeypatch.setattr(adapter, "PyannoteBackend", lambda *_a, **_k: unused_stub)
    with rd.prepare_diarization_stage(request, config=config, model_id=community.MODEL) as unused:
        pass
    for backend in (used, unused):
        assert expected_cuda_identity("diarization") is None
        _refused(WorkerErrorCode.INVALID_CONTEXT, backend.load, request.model, request.device)
        _refused(WorkerErrorCode.INVALID_CONTEXT, backend.diarize, audio, options)
        backend.unload()
    assert stub.calls == ["load", "diarize", "unload"]
    assert unused_stub.calls == []


def test_the_adapter_gets_a_credential_boundary_that_never_resolves(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[Any] = []
    real = adapter.PyannoteBackend

    def construct(token_provider: Any = None, *, offline: bool = False) -> Any:
        seen.append((type(token_provider).__name__, offline))
        return real(token_provider, offline=offline)

    monkeypatch.setattr(adapter, "PyannoteBackend", construct)
    request, config = _setup(tmp_path)
    _run(request, config)
    assert seen == [("_NoTokenProvider", True)]
    _refused(WorkerErrorCode.UNSUPPORTED_SETTING, rd._NoTokenProvider().get_token)


# --------------------------------------------------------------------------- results


def test_result_identity_is_never_rewritten(tmp_path: Path) -> None:
    request, _ = _setup(tmp_path)
    assert rd.check_result(_result(request), request).device == "cpu"
    for change in (
        {"backend": "synthetic"},
        {"model_id": community.MODEL},
        {"device": "cuda:0"},
        {"memory": {"peak_device_bytes": 1}},  # the child cannot own a memory record
        {"num_speakers": 3},
        {"exclusive_turns": [SpeakerTurn(0.0, 1.0, "SPEAKER_09")]},
        {"turns": [SpeakerTurn(1.0, 0.5, "SPEAKER_00")], "num_speakers": 1},
        {"turns": [SpeakerTurn(0.0, math.nan, "SPEAKER_00")], "num_speakers": 1},
        {"turns": [SpeakerTurn(-1.0, 0.5, "SPEAKER_00")], "num_speakers": 1},
        {"turns": [SpeakerTurn(0.0, math.inf, "SPEAKER_00")], "num_speakers": 1},
    ):
        _refused(
            WorkerErrorCode.ARTIFACT_INVALID,
            rd.check_result,
            _result(request, **change),
            request,
        )


def test_overlaps_empty_results_and_missing_exclusive_turns_are_lossless(tmp_path: Path) -> None:
    request, _ = _setup(tmp_path)
    awkward = [
        SpeakerTurn(0.1, 0.30000000000000004, "SPEAKER_00"),
        SpeakerTurn(0.2, 1 / 3, "SPEAKER_01"),  # overlapping speech
        SpeakerTurn(0.2, 1 / 3, "SPEAKER_00"),
    ]
    for result in (
        _result(request, turns=awkward, exclusive_turns=None),
        _result(request, turns=[], exclusive_turns=[], num_speakers=0),
    ):
        payload = rd.check_result(result, request)
        wire = json.loads(json.dumps(payload.model_dump(mode="json")))
        assert DiarizationResult.from_dict(wire) == result


def test_payload_feeds_the_existing_aligner(world: World, tmp_path: Path) -> None:
    from utteran.align import align_transcription_with_statistics, speaker_turn_statistics

    request, config = _setup(tmp_path)
    payload, _events = _run(request, config)
    wire = json.loads(json.dumps(payload))
    diarization = DiarizationResult.from_dict(DiarizationPayload.model_validate(wire).model_dump())
    words = [
        Word(0.1, 0.5, "a", 0.9),
        Word(1.3, 1.8, "b", 0.9),
        Word(2.6, 2.9, "c", 0.9),
    ]
    transcription = TranscriptionResult(
        segments=[Segment(0.1, 2.9, "abc", words)],
        language="ja",
        duration=3.0,
        backend="synthetic",
        model_id="synthetic",
        device="cpu",
    )
    segments, statistics = align_transcription_with_statistics(transcription, diarization)
    assert [segment.speaker for segment in segments] == ["SPEAKER_00", "SPEAKER_01", "SPEAKER_00"]
    assert speaker_turn_statistics(diarization.turns)["speaker_count"] == 2
    # Alignment uses the original timeline: nothing was shifted or reordered.
    assert [(t.start, t.end) for t in diarization.exclusive_turns or []] == [
        (s, e) for s, e, _label in EXCLUSIVE
    ]
    assert statistics


# --------------------------------------------------------------------------- child harness


_CHILD = r"""
import json, sys
from types import ModuleType, SimpleNamespace

class Device:
    def __init__(self, name):
        self.type, _, index = name.partition(":")
        self.index = int(index) if index else None
    def __eq__(self, other):
        return (self.type, self.index) == (other.type, other.index)

class Module:
    def __init__(self):
        self.tensor = SimpleNamespace(device=Device("cpu"))
    def parameters(self):
        return (self.tensor,)
    def buffers(self):
        return ()

class Annotation:
    def __init__(self, values):
        self.values = values
    def itertracks(self, yield_label):
        return [(SimpleNamespace(start=s, end=e), None, k) for s, e, k in self.values]

class Pipeline:
    def __init__(self):
        self._segmentation = SimpleNamespace(model=Module())
        self._embedding = SimpleNamespace(model_=Module())
    def to(self, device):
        self._segmentation.model.tensor.device = device
        self._embedding.model_.tensor.device = device
    def __call__(self, audio, *, hook, **options):
        hook("segmentation", None, total=1, completed=1)
        turns = [(0.0, 1.25, "SPEAKER_00"), (1.0, 2.5, "SPEAKER_01")]
        return SimpleNamespace(
            speaker_diarization=Annotation(turns), exclusive_speaker_diarization=Annotation(turns)
        )

torch = ModuleType("torch")
torch.device = Device
sys.modules["torch"] = torch
audio = ModuleType("pyannote.audio")
audio.Pipeline = None
sys.modules["pyannote"] = ModuleType("pyannote")
sys.modules["pyannote.audio"] = audio

data = json.loads(sys.stdin.read())
import importlib.metadata as metadata
real_version = metadata.version
metadata.version = lambda name: data["sdk"] if name == "pyannote.audio" else real_version(name)

from utteran.config import Config
from utteran.diarization import community
from utteran.diarization import pyannote as adapter
from utteran.stages import runner
from utteran.stages.contract import StageRequest
from utteran.stages.real_diarization import prepare_diarization_stage
from utteran.types import CancelToken

adapter.PyannoteBackend.is_available = classmethod(lambda cls: True)
community.load_pipeline = lambda root: Pipeline()
adapter._load_pcm_waveform = lambda path: {}
request = StageRequest.model_validate(data["request"])
config = Config.model_validate(data["config"])
events = []
with prepare_diarization_stage(request, config=config, model_id=community.MODEL) as backend:
    payload = runner._run(request, backend, CancelToken(), lambda k, **p: events.append(k))
parent_only = (
    "utteran.pipeline", "utteran.jobs", "utteran.memory", "utteran.exporters",
    "utteran.application", "utteran.stages.launcher", "utteran.stages.backends",
    "utteran.worker_runtime", "utteran_gui",
)
print(json.dumps({
    "payload": payload,
    "events": events,
    "parent_modules": [m for m in parent_only if m in sys.modules],
}))
"""


def test_one_request_one_child_harness_keeps_the_parent_out(tmp_path: Path) -> None:
    """Explicit interpreter, isolated mode: the child imports no parent module and writes
    nothing; only the adapter's SDK and PyTorch are synthetic."""
    request, config = _setup(tmp_path)
    work = tmp_path / "work"
    work.mkdir()
    before = (_sha256(Path(request.audio_path)), sorted(Path(request.model).iterdir()))
    env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT") if key in os.environ}
    env.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", PYANNOTE_METRICS_ENABLED="0")
    done = subprocess.run(
        [sys.executable, "-I", "-c", _CHILD],
        input=json.dumps(
            {
                "request": request.model_dump(mode="json"),
                "config": config.model_dump(mode="json"),
                "sdk": community.SDK_VERSION,
            }
        ),
        capture_output=True,
        text=True,
        cwd=work,
        env=env,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    report = json.loads(done.stdout)
    assert report["parent_modules"] == []
    assert report["events"][0] == "stage_lifecycle" and "stage_progress" in report["events"]
    payload = DiarizationPayload.model_validate(report["payload"])
    assert (payload.backend, payload.model_id, payload.device, payload.memory) == (
        "pyannote",
        request.model,
        "cpu",
        None,
    )
    assert list(work.iterdir()) == []
    assert (_sha256(Path(request.audio_path)), sorted(Path(request.model).iterdir())) == before


def test_runtime_dependencies_are_listed_for_an_explicit_interpreter() -> None:
    """Metadata only: importing the factory pulls in neither PyTorch, pyannote nor the
    parent pipeline, and reports what a dedicated diarization venv still lacks."""
    probe = (
        "import json, sys\n"
        "from utteran.stages import real_diarization as r\n"
        "heavy = [m for m in ('torch', 'pyannote', 'pyannote.audio', 'utteran.pipeline')"
        " if m in sys.modules]\n"
        "print(json.dumps({'missing': r.missing_runtime_distributions(), 'heavy': heavy}))\n"
    )
    done = subprocess.run(
        [sys.executable, "-I", "-c", probe],
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
    )
    report = json.loads(done.stdout)
    assert report["heavy"] == []
    assert rd.RUNTIME_DISTRIBUTIONS == ("pyannote.audio", "torch", "torchaudio")
    assert tuple(report["missing"]) == rd.missing_runtime_distributions()
