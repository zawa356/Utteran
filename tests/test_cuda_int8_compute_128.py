"""#128: a generic CUDA ``int8`` request concretised by CTranslate2 4.8.1 is accepted.

Synthetic only (fake WhisperModel, fake smoke runtime, patched GPU selection state): no GPU,
model or inference. These tests are not hardware evidence; the H6-C real-machine
re-acceptance is a separate step.
"""

from __future__ import annotations

import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import utteran.capabilities.fingerprints as fingerprints
from test_b4_smoke_executor import Env, FakeRuntime, issue_codes
from test_b4_smoke_executor import settings as _settings_fixture
from utteran.asr.faster_whisper import FasterWhisperBackend
from utteran.capabilities.smoke import FasterWhisperSmokeRuntime, SmokeFailure
from utteran.ctranslate2_compute import accepted_compute_types, compute_type_accepted
from utteran.devices import FasterWhisperSelection
from utteran.errors import BackendUnavailableError, ComputeTypeMismatchError

settings = _settings_fixture

# get_supported_compute_types("cuda", i) observed on compute capability 6.1 (H6-C, 0.1.78)
PASCAL = ("float32", "int8", "int8_float32")
# a GPU with float16 support (CT2 4.8.1 adds int8_float16/float16; bf16 not extended here)
VOLTA_PLUS = ("float16", "float32", "int8", "int8_float16", "int8_float32")


# --------------------------------------------------------------------------- the rule


@pytest.mark.parametrize(
    ("device", "requested", "observed", "supported", "accepted"),
    [
        # the H6-C P1: generic int8 concretised on CC 6.1
        ("cuda", "int8", "int8_float32", PASCAL, True),
        ("cuda", "int8", "int8", PASCAL, True),
        ("cuda", "int8", "int8_float16", VOLTA_PLUS, True),
        # a concretisation the runtime does not report as supported for this GPU
        ("cuda", "int8", "int8_float16", PASCAL, False),
        # support unknown: no concretisation (fail closed)
        ("cuda", "int8", "int8_float32", None, False),
        ("cuda", "int8", "int8_float32", (), False),
        # never a non-quantized fallback for int8
        ("cuda", "int8", "float32", PASCAL, False),
        ("cuda", "int8", "float16", VOLTA_PLUS, False),
        # explicit concrete types must come back unchanged
        ("cuda", "int8_float16", "int8_float32", VOLTA_PLUS, False),
        ("cuda", "int8_float32", "int8", PASCAL, False),
        ("cuda", "float32", "int8_float32", PASCAL, False),
        ("cuda", "float16", "float16", VOLTA_PLUS, True),
        # unknown / out-of-recipe values
        ("cuda", "int8", "int8_bfloat16", (*VOLTA_PLUS, "int8_bfloat16"), False),
        ("cuda", "int8", "", PASCAL, False),
        ("cuda", "int8", None, PASCAL, False),
        # the earlier CPU alias is unchanged and needs no support list
        ("cpu", "int8", "int8_float32", None, True),
        ("cpu", "int8", "int8", None, True),
        ("cpu", "int8", "float32", None, False),
        ("cpu", "int8_float32", "int8", None, False),
    ],
)
def test_compute_rule(device, requested, observed, supported, accepted) -> None:
    assert compute_type_accepted(device, requested, observed, supported) is accepted


def test_rule_never_widens_beyond_the_two_int8_concretisations() -> None:
    every = ("int8", "int8_float32", "int8_float16", "int8_bfloat16", "float16", "float32")
    assert accepted_compute_types("cuda", "int8", every) == {
        "int8",
        "int8_float32",
        "int8_float16",
    }


# --------------------------------------------------------------------------- backend load


def _model_dir(tmp_path: Path) -> Path:
    directory = (tmp_path / "large-v3-turbo").resolve()
    directory.mkdir()
    for name in ("model.bin", "tokenizer.json", "config.json", "preprocessor_config.json"):
        (directory / name).write_text("{}", encoding="utf-8")
    return directory


def _load(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    replica: dict[str, Any],
    supported: tuple[str, ...] | None = PASCAL,
    requested: str = "int8",
) -> FasterWhisperBackend:
    class FakeLoader:
        def __init__(self, _model: str, **kwargs: Any) -> None:
            assert kwargs["device"] == "cuda" and kwargs["device_index"] == 0
            assert kwargs["compute_type"] == requested  # the request is passed through as is
            self.model = SimpleNamespace(**replica)

    def select(device: str, compute: str) -> FasterWhisperSelection:
        assert device == "cuda:0"
        return FasterWhisperSelection("cuda", 0, compute, None, supported)

    monkeypatch.setattr("faster_whisper.WhisperModel", FakeLoader)
    monkeypatch.setattr("utteran.asr.faster_whisper.select_faster_whisper_device", select)
    monkeypatch.setattr("utteran.asr.faster_whisper.preload_ctranslate2_cuda_libraries", lambda: ())
    backend = FasterWhisperBackend(local_only=True)
    backend.load(str(_model_dir(tmp_path)), "cuda:0", requested)
    return backend


def _fields(caplog: pytest.LogCaptureFixture, event: str) -> dict[str, Any]:
    (record,) = [r for r in caplog.records if getattr(r, "utteran_event", None) == event]
    return dict(record.utteran_fields)  # type: ignore[attr-defined]


def test_pascal_int8_loads_and_records_requested_and_effective(
    monkeypatch, tmp_path, caplog
) -> None:
    caplog.set_level(logging.INFO, logger="utteran.events")
    backend = _load(
        monkeypatch, tmp_path, dict(device="cuda", device_index=[0], compute_type="int8_float32")
    )
    assert backend._device == "cuda:0"
    assert backend.effective_compute_type == "int8_float32"
    assert backend.supported_compute_types == PASCAL
    fields = _fields(caplog, "asr_backend_resolved")
    assert fields["requested_compute_type"] == "int8"
    assert fields["compute_type"] == "int8"
    assert fields["effective_compute_type"] == "int8_float32"


@pytest.mark.parametrize(
    ("replica", "supported", "requested"),
    [
        (dict(compute_type="float32"), PASCAL, "int8"),  # non-quantized fallback
        (dict(compute_type="int8_float32"), None, "int8"),  # support unknown
        (dict(compute_type="int8_float16"), PASCAL, "int8"),  # not supported on this GPU
        (dict(compute_type="int8_float32"), VOLTA_PLUS, "int8_float16"),  # explicit type
        (dict(compute_type=None), PASCAL, "int8"),  # not readable: never the request
    ],
)
def test_compute_mismatch_is_refused_and_unloaded(
    monkeypatch, tmp_path, caplog, replica, supported, requested
) -> None:
    caplog.set_level(logging.INFO, logger="utteran.events")
    with pytest.raises(ComputeTypeMismatchError, match="compute type mismatch"):
        _load(
            monkeypatch,
            tmp_path,
            dict(device="cuda", device_index=[0]) | replica,
            supported,
            requested,
        )
    fields = _fields(caplog, "asr_compute_type_rejected")
    assert fields["requested_compute_type"] == requested
    assert fields.get("effective_compute_type") == replica["compute_type"]
    events = [getattr(r, "utteran_event", None) for r in caplog.records]
    assert "asr_backend_resolved" not in events


@pytest.mark.parametrize(
    "replica",
    [
        dict(device="cuda", device_index=[1], compute_type="int8_float32"),  # another GPU
        dict(device="cpu", device_index=[0], compute_type="int8_float32"),  # another device
    ],
)
def test_route_mismatch_is_unchanged(monkeypatch, tmp_path, replica) -> None:
    with pytest.raises(BackendUnavailableError, match="route mismatch") as raised:
        _load(monkeypatch, tmp_path, replica)
    assert not isinstance(raised.value, ComputeTypeMismatchError)


# --------------------------------------------------------------------------- B4 smoke


@pytest.fixture
def one_cuda_gpu(monkeypatch: pytest.MonkeyPatch) -> None:
    """Hermetic: the GPU selection gate (#126) sees no multi-GPU host, whatever this machine has."""
    monkeypatch.setattr(fingerprints, "cuda_selection_state", lambda: "single")
    monkeypatch.setattr(fingerprints, "cuda_target", lambda: None)


def _cuda_report(**report: Any) -> FakeRuntime:
    base = dict(
        device="cuda", device_indices=(0,), required_memory_bytes=None, available_memory_bytes=None
    )
    return FakeRuntime(**(base | report))


def test_smoke_accepts_pascal_int8_like_the_backend(tmp_path, settings, one_cuda_gpu) -> None:
    env = Env(tmp_path, profile="cuda")
    runtime = _cuda_report(compute_type="int8_float32", supported_compute_types=PASCAL)
    result = env.smoke(settings, runtime, recipe="fw-cuda")
    assert (result.outcome, result.evidence) == ("passed", "recorded")
    assert runtime.calls[0]["compute_type"] == "int8"  # the request, not the concretisation
    candidate = env.candidate(settings, "fw-cuda")
    smoke = next(o for o in candidate.observations if o.kind == "smoke")
    assert smoke.state == "passed"
    assert "smoke_compute_mismatch" not in issue_codes(candidate)


@pytest.mark.parametrize(
    "report",
    [
        dict(compute_type="int8_float32"),  # support unknown
        dict(compute_type="int8_float16", supported_compute_types=PASCAL),
        dict(compute_type="float32", supported_compute_types=PASCAL),
        dict(compute_type="", supported_compute_types=PASCAL),
    ],
)
def test_smoke_refuses_what_the_backend_refuses(tmp_path, settings, one_cuda_gpu, report) -> None:
    env = Env(tmp_path, profile="cuda")
    result = env.smoke(settings, _cuda_report(**report), recipe="fw-cuda")
    assert result.outcome == "compute_mismatch"
    candidate = env.candidate(settings, "fw-cuda")
    assert candidate.runnable != "ready"
    assert all(o.state != "passed" for o in candidate.observations if o.kind == "smoke")


def test_smoke_cpu_alias_unchanged(tmp_path, settings) -> None:
    env = Env(tmp_path)
    assert env.smoke(settings, FakeRuntime(compute_type="int8_float32")).outcome == "passed"


def test_smoke_runtime_reports_a_load_compute_mismatch_as_such(monkeypatch, tmp_path) -> None:
    def refuse(self, *_args: Any) -> None:
        raise ComputeTypeMismatchError("CTranslate2 compute type mismatch")

    monkeypatch.setattr(FasterWhisperBackend, "load", refuse)
    with pytest.raises(SmokeFailure) as raised:
        FasterWhisperSmokeRuntime().run(
            model_dir=tmp_path,
            device="cpu",
            device_index=0,
            compute_type="int8",
            audio=tmp_path / "fixture.wav",
            language=None,
            beam_size=1,
        )
    assert raised.value.outcome == "compute_mismatch"
