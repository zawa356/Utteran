"""Tests for the F ONNX Runtime diarization research adapter (not collected by product CI).

Needs numpy, onnx and onnxruntime in a throwaway environment; the product lock is untouched::

    uv run --frozen --with onnxruntime==1.32.0 --with onnx==1.23.2 \
        pytest tools/research/crossvendor_diarization/tests/test_onnx_diarization.py

Tests named ``test_mock_*`` use a fake ``onnxruntime`` module. They check this adapter's
refusal logic only and are never evidence that a GPU provider works.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

np = pytest.importorskip("numpy")
onnx = pytest.importorskip("onnx")

from tools.research.crossvendor_diarization import onnx_synthetic as synthetic  # noqa: E402
from tools.research.crossvendor_diarization.onnx_backend import (  # noqa: E402
    BACKEND_NAME,
    EmbeddingContract,
    LocalEmbedding,
    ModelPin,
    OnnxDiarizationBackend,
    OnnxDiarizationError,
    PipelineConfig,
    SegmentationContract,
    aggregate_turns,
    cluster_embeddings,
    decode_powerset,
    validate_audio,
    validate_model,
    validate_options,
    window_starts,
)
from tools.research.crossvendor_diarization.onnx_providers import (  # noqa: E402
    DISABLE_CPU_EP_FALLBACK,
    ProviderRefused,
    ProviderRequest,
    create_session,
    node_placement,
    probe_provider,
)
from utteran.align import align_transcription  # noqa: E402
from utteran.types import (  # noqa: E402
    DiarizationOptions,
    DiarizationResult,
    Segment,
    SpeakerTurn,
    TranscriptionResult,
    Word,
)

SEG = SegmentationContract(
    input_name="waveform",
    output_name="powerset",
    window_samples=synthetic.SEG_WINDOW,
    step_samples=synthetic.SEG_STEP,
    frames_per_window=synthetic.SEG_FRAMES,
    frame_step_samples=synthetic.SEG_FRAME,
)
EMB = EmbeddingContract(
    input_name="waveform",
    output_name="embedding",
    dim=synthetic.EMB_BINS,
    input_multiple=synthetic.EMB_FRAME,
    min_samples=4_000,
)
CPU = ProviderRequest("cpu")
CUDA = ProviderRequest("cuda", {"device_id": "0"})


# ------------------------------------------------------------------ fake onnxruntime (mock)


class _FakeSessionOptions:
    def __init__(self) -> None:
        self.config: dict[str, str] = {}
        self.enable_mem_pattern = True
        self.execution_mode = "parallel"
        self.enable_profiling = False
        self.profile_file_prefix = ""

    def add_session_config_entry(self, key: str, value: str) -> None:
        self.config[key] = value


class _FakeEPFail(RuntimeError):
    """Stands in for ``onnxruntime.capi.onnxruntime_pybind11_state.EPFail``."""


class _FakeOrt:
    """Mimics the parts of the ORT Python wrapper this adapter relies on.

    ``runs`` gives the EP of every kernel per run (probe first); the last entry repeats. An
    empty string is a kernel event without a provider. ``fail_run`` raises an EPFail at that run
    index and, like the real wrapper, silently switches to CPU and retries when the session's
    Python fallback is still enabled.
    """

    __name__ = "fake_ort"
    __version__ = "0.0-mock"
    ExecutionMode = SimpleNamespace(ORT_SEQUENTIAL="sequential")
    SessionOptions = _FakeSessionOptions

    def __init__(
        self,
        available: list[str],
        runs: list[list[str]] | None = None,
        registered: list[str] | None = None,
        fail: bool = False,
        fail_run: int | None = None,
        no_disable: bool = False,
        stray_kernel: bool = False,
        swap_providers_after_run: bool = False,
    ) -> None:
        self.available = available
        self.runs = runs or [[]]
        self.registered = registered
        self.fail = fail
        self.fail_run = fail_run
        self.no_disable = no_disable
        self.stray_kernel = stray_kernel
        self.swap_providers_after_run = swap_providers_after_run
        self.calls: list[dict[str, Any]] = []
        self.cpu_retries = 0

    def get_available_providers(self) -> list[str]:
        return list(self.available)

    def InferenceSession(  # mirrors the ORT API
        self,
        path: str,
        sess_options: _FakeSessionOptions,
        providers: list[Any],
        enable_fallback: int = 1,
    ) -> Any:
        self.calls.append(
            {"providers": providers, "options": sess_options, "enable_fallback": enable_fallback}
        )
        if self.fail:
            raise RuntimeError("EP init failed")
        fake = self
        registered = list(self.registered or [providers[0][0]])

        class _Session:
            def __init__(self) -> None:
                self._enable_fallback = enable_fallback == 1
                self.providers = list(registered)
                self.made: list[list[str]] = []

            def get_providers(self) -> list[str]:
                return list(self.providers)

            def run(self, *_: Any) -> list[Any]:
                index = len(self.made)
                if fake.fail_run == index:
                    if not self._enable_fallback:
                        raise _FakeEPFail("EP failed at run time")
                    fake.cpu_retries += 1
                    self.providers = ["CPUExecutionProvider"]
                    self._enable_fallback = False
                    self.made.append(["CPUExecutionProvider"])
                    return []
                self.made.append(fake.runs[min(index, len(fake.runs) - 1)])
                if fake.swap_providers_after_run and index > 0:
                    self.providers = ["CPUExecutionProvider"]
                return []

            def end_profiling(self) -> str:
                profile = Path(sess_options.profile_file_prefix + ".json")
                events: list[dict[str, Any]] = []
                for run_index, eps in enumerate(self.made):
                    base = 1000 * (run_index + 1)
                    events.append({"cat": "Session", "name": "model_run", "ts": base, "dur": 100})
                    for i, ep in enumerate(eps):
                        args = {"provider": ep} if ep else {"op_name": "X"}
                        events.append(
                            {
                                "cat": "Node",
                                "name": f"n{i}_kernel_time",
                                "ts": base + i + 1,
                                "args": args,
                            }
                        )
                if fake.stray_kernel:
                    events.append(
                        {
                            "cat": "Node",
                            "name": "late_kernel_time",
                            "ts": 99_999,
                            "args": {"provider": providers[0][0]},
                        }
                    )
                profile.write_text(json.dumps(events), encoding="utf-8")
                return str(profile)

        session = _Session()
        if not self.no_disable:

            def disable_fallback() -> None:
                session._enable_fallback = False

            session.disable_fallback = disable_fallback  # type: ignore[attr-defined]
        return session


GPU_AND_CPU = ["CUDAExecutionProvider", "CPUExecutionProvider"]
ON_CUDA = ["CUDAExecutionProvider"] * 3


def test_mock_unknown_provider_name_is_refused() -> None:
    with pytest.raises(ProviderRefused) as error:
        create_session(Path("m.onnx"), ProviderRequest("rocm"), {}, _FakeOrt([]))
    assert error.value.code == "provider_unknown"


def test_mock_unlisted_provider_is_refused_before_any_session() -> None:
    fake = _FakeOrt(["CPUExecutionProvider"])
    with pytest.raises(ProviderRefused) as error:
        create_session(Path("m.onnx"), CUDA, {}, fake)
    assert error.value.code == "provider_not_available"
    assert fake.calls == []


def test_mock_one_session_carries_probe_and_data_evidence_separately() -> None:
    fake = _FakeOrt(GPU_AND_CPU, runs=[ON_CUDA, ["CUDAExecutionProvider"] * 2])
    session = create_session(Path("m.onnx"), CUDA, {}, fake)
    session.run(None, {})
    session.run(["y"], {})
    evidence = session.finish()
    assert len(fake.calls) == 1  # the session that ran the data is the one that was profiled
    call = fake.calls[0]
    assert call["providers"] == [("CUDAExecutionProvider", {"device_id": "0"})]
    assert call["options"].config == {DISABLE_CPU_EP_FALLBACK: "1"}
    assert call["options"].enable_profiling is True
    assert call["enable_fallback"] == 0
    assert evidence.probe_placement == {"CUDAExecutionProvider": 3}
    assert evidence.execution_placement == {"CUDAExecutionProvider": 4}
    assert evidence.execution_runs == 2
    assert evidence.python_fallback_disabled is True
    # A mock run is labelled as such and never claims a verified device.
    assert evidence.runtime_module == "fake_ort"
    assert evidence.device_identity == "unverified"
    with pytest.raises(ProviderRefused) as error:
        session.run(None, {})
    assert error.value.code == "session_finished"


def test_mock_runtime_ep_failure_is_refused_without_cpu_retry() -> None:
    fake = _FakeOrt(GPU_AND_CPU, runs=[ON_CUDA], fail_run=1)
    session = create_session(Path("m.onnx"), CUDA, {}, fake)
    with pytest.raises(ProviderRefused) as error:
        session.run(None, {})
    assert error.value.code == "run_failed"
    assert fake.cpu_retries == 0
    assert len(fake.calls) == 1  # no CPU session was built behind the request


def test_mock_fake_wrapper_does_retry_on_cpu_when_fallback_is_left_on() -> None:
    """Control for the test above: the fake really retries on CPU if nobody disables it."""
    fake = _FakeOrt(GPU_AND_CPU, runs=[ON_CUDA], fail_run=0)
    raw = fake.InferenceSession("m.onnx", _FakeSessionOptions(), [("CUDAExecutionProvider", {})])
    raw.run()
    assert fake.cpu_retries == 1
    assert raw.get_providers() == ["CPUExecutionProvider"]


def test_mock_session_without_fallback_control_is_refused() -> None:
    fake = _FakeOrt(GPU_AND_CPU, runs=[ON_CUDA], no_disable=True)
    with pytest.raises(ProviderRefused) as error:
        create_session(Path("m.onnx"), CUDA, {}, fake)
    assert error.value.code == "fallback_control_unavailable"


def test_mock_providers_changing_after_a_run_are_refused() -> None:
    fake = _FakeOrt(GPU_AND_CPU, runs=[ON_CUDA], swap_providers_after_run=True)
    session = create_session(Path("m.onnx"), CUDA, {}, fake)
    with pytest.raises(ProviderRefused) as error:
        session.run(None, {})
    assert error.value.code == "provider_changed"


def test_mock_gpu_initialisation_failure_is_refused() -> None:
    fake = _FakeOrt(GPU_AND_CPU, fail=True)
    with pytest.raises(ProviderRefused) as error:
        create_session(Path("m.onnx"), CUDA, {}, fake)
    assert error.value.code == "provider_init_failed"


def test_mock_silent_cpu_placement_in_probe_is_refused() -> None:
    fake = _FakeOrt(GPU_AND_CPU, runs=[["CUDAExecutionProvider", "CPUExecutionProvider"]])
    with pytest.raises(ProviderRefused) as error:
        probe_provider(Path("m.onnx"), CUDA, {}, fake)
    assert error.value.code == "placement_mismatch"


def test_mock_cpu_placement_in_data_runs_is_refused_even_after_a_clean_probe() -> None:
    fake = _FakeOrt(GPU_AND_CPU, runs=[ON_CUDA, ON_CUDA, ["CPUExecutionProvider"]])
    session = create_session(Path("m.onnx"), CUDA, {}, fake)
    session.run(None, {})
    session.run(None, {})
    with pytest.raises(ProviderRefused) as error:
        session.finish()
    assert error.value.code == "placement_mismatch"


def test_mock_kernel_without_provider_is_refused_not_ignored() -> None:
    fake = _FakeOrt(GPU_AND_CPU, runs=[["CUDAExecutionProvider", "", "CUDAExecutionProvider"]])
    with pytest.raises(ProviderRefused) as error:
        probe_provider(Path("m.onnx"), CUDA, {}, fake)
    assert error.value.code == "placement_incomplete"


def test_mock_kernel_outside_any_run_is_refused() -> None:
    fake = _FakeOrt(GPU_AND_CPU, runs=[ON_CUDA], stray_kernel=True)
    with pytest.raises(ProviderRefused) as error:
        probe_provider(Path("m.onnx"), CUDA, {}, fake)
    assert error.value.code == "placement_incomplete"


def test_mock_unattributable_placement_is_unknown_and_refused() -> None:
    fake = _FakeOrt(GPU_AND_CPU, runs=[[]])
    with pytest.raises(ProviderRefused) as error:
        probe_provider(Path("m.onnx"), CUDA, {}, fake)
    assert error.value.code == "placement_unknown"


def test_mock_provider_listed_but_not_registered_first_is_refused() -> None:
    fake = _FakeOrt(GPU_AND_CPU, runs=[ON_CUDA], registered=["CPUExecutionProvider"])
    with pytest.raises(ProviderRefused) as error:
        create_session(Path("m.onnx"), CUDA, {}, fake)
    assert error.value.code == "provider_not_registered"


def test_mock_directml_disables_mem_pattern_and_parallel_execution() -> None:
    fake = _FakeOrt(
        ["DmlExecutionProvider", "CPUExecutionProvider"], runs=[["DmlExecutionProvider"]]
    )
    probe_provider(Path("m.onnx"), ProviderRequest("directml"), {}, fake)
    options = fake.calls[-1]["options"]
    assert options.enable_mem_pattern is False
    assert options.execution_mode == "sequential"
    assert options.config == {DISABLE_CPU_EP_FALLBACK: "1"}


def test_node_placement_counts_kernel_events_and_flags_missing_providers() -> None:
    events = [
        {"cat": "Session", "name": "model_run"},
        {"cat": "Node", "name": "a_fence_before", "args": {"provider": "CPUExecutionProvider"}},
        {"cat": "Node", "name": "a_kernel_time", "args": {"provider": "CPUExecutionProvider"}},
        {"cat": "Node", "name": "b_kernel_time", "args": {"provider": "X"}},
        {"cat": "Node", "name": "c_kernel_time", "args": {}},
    ]
    placement = node_placement(events)
    assert placement.counts == {"CPUExecutionProvider": 1, "X": 1}
    assert placement.unattributed == 1


# ------------------------------------------------------------------ real ORT CPU


@pytest.fixture()
def ort() -> Any:
    return pytest.importorskip("onnxruntime")


@pytest.fixture()
def models(tmp_path: Path) -> tuple[ModelPin, ModelPin]:
    seg = tmp_path / "seg.onnx"
    emb = tmp_path / "emb.onnx"
    return ModelPin(seg, synthetic.segmentation_graph(seg)), ModelPin(
        emb, synthetic.embedding_graph(emb)
    )


def test_synthetic_graphs_are_deterministic(tmp_path: Path) -> None:
    assert synthetic.segmentation_graph(tmp_path / "a.onnx") == synthetic.segmentation_graph(
        tmp_path / "b.onnx"
    )
    assert synthetic.embedding_graph(tmp_path / "c.onnx") == synthetic.embedding_graph(
        tmp_path / "d.onnx"
    )


def test_real_cpu_session_attributes_every_node_to_cpu(
    ort: Any, models: tuple[ModelPin, ModelPin]
) -> None:
    feeds = {"waveform": np.zeros((1, 1, synthetic.SEG_WINDOW), np.float32)}
    session = create_session(models[0].path, CPU, feeds)
    session.run(["powerset"], feeds)
    evidence = session.finish()
    assert evidence.runtime_module == "onnxruntime"
    assert set(evidence.probe_placement) == {"CPUExecutionProvider"}
    assert set(evidence.execution_placement or {}) == {"CPUExecutionProvider"}
    assert evidence.execution_runs == 1
    assert evidence.cpu_fallback_disabled is False
    assert evidence.python_fallback_disabled is True


def test_real_session_has_python_fallback_switched_off(
    ort: Any, models: tuple[ModelPin, ModelPin]
) -> None:
    """The real wrapper's CPU retry switch is off on the session this adapter returns."""
    feeds = {"waveform": np.zeros((1, 1, synthetic.SEG_WINDOW), np.float32)}
    session = create_session(models[0].path, CPU, feeds)
    try:
        assert session._session._enable_fallback is False
    finally:
        session.close()


def test_real_ort_rejects_fallback_disable_together_with_cpu_ep(
    ort: Any, models: tuple[ModelPin, ModelPin]
) -> None:
    """The pinned ORT honours ``session.disable_cpu_ep_fallback`` (documented conflict)."""
    options = ort.SessionOptions()
    options.add_session_config_entry(DISABLE_CPU_EP_FALLBACK, "1")
    options.log_severity_level = 4
    with pytest.raises(Exception, match=r"(?i)fallback"):
        ort.InferenceSession(str(models[0].path), options, providers=["CPUExecutionProvider"])


def test_real_unlisted_gpu_provider_is_refused(ort: Any, models: tuple[ModelPin, ModelPin]) -> None:
    missing = next(
        name
        for name, ep in (("cuda", "CUDAExecutionProvider"), ("directml", "DmlExecutionProvider"))
        if ep not in ort.get_available_providers()
    )
    with pytest.raises(ProviderRefused) as error:
        create_session(models[0].path, ProviderRequest(missing), {})
    assert error.value.code == "provider_not_available"


# ------------------------------------------------------------------ model validation


def test_validation_refuses_hash_mismatch_and_remote_paths(
    models: tuple[ModelPin, ModelPin],
) -> None:
    seg, _ = models
    with pytest.raises(OnnxDiarizationError) as error:
        validate_model(ModelPin(seg.path, "0" * 64), SEG, CPU)
    assert error.value.code == "model_hash_mismatch"
    with pytest.raises(OnnxDiarizationError) as error:
        validate_model(ModelPin(Path("https://example.com/m.onnx"), seg.sha256), SEG, CPU)
    assert error.value.code == "model_path_not_local"


def test_validation_refuses_contrib_ops_even_on_cpu(tmp_path: Path) -> None:
    path = tmp_path / "contrib.onnx"
    digest = synthetic.contrib_op_graph(path)
    with pytest.raises(OnnxDiarizationError) as error:
        validate_model(ModelPin(path, digest), SEG, CPU)
    assert error.value.code == "model_non_standard_op"


def test_validation_refuses_wrong_powerset_class_count(tmp_path: Path) -> None:
    path = tmp_path / "six.onnx"
    digest = synthetic.broken_graph(path, "classes6")
    with pytest.raises(OnnxDiarizationError) as error:
        validate_model(ModelPin(path, digest), SEG, CPU)
    assert error.value.code == "contract_shape_mismatch"


def test_validation_refuses_external_data(
    tmp_path: Path, models: tuple[ModelPin, ModelPin]
) -> None:
    model = onnx.load(str(models[1].path))
    path = tmp_path / "ext.onnx"
    onnx.save_model(model, str(path), save_as_external_data=True, size_threshold=0)
    pin = ModelPin(path, __import__("hashlib").sha256(path.read_bytes()).hexdigest())
    with pytest.raises(OnnxDiarizationError) as error:
        validate_model(pin, EMB, CPU)
    assert error.value.code == "model_external_data_refused"


def test_validation_refuses_quantized_ops_for_gpu_eps_only(tmp_path: Path) -> None:
    helper, tp = onnx.helper, onnx.TensorProto
    graph = helper.make_graph(
        [
            helper.make_node("DynamicQuantizeLinear", ["waveform"], ["q", "s", "z"]),
            helper.make_node("DequantizeLinear", ["q", "s", "z"], ["dq"]),
            helper.make_node("ReduceMean", ["dq"], ["embedding"], axes=[1], keepdims=1),
            helper.make_node("Identity", ["embedding"], ["unused"]),
        ],
        "quantized",
        [helper.make_tensor_value_info("waveform", tp.FLOAT, [1, "n"])],
        [helper.make_tensor_value_info("embedding", tp.FLOAT, [1, 1])],
    )
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 17)])
    model.ir_version = 8
    path = tmp_path / "q.onnx"
    path.write_bytes(model.SerializeToString())
    pin = ModelPin(path, __import__("hashlib").sha256(path.read_bytes()).hexdigest())
    contract = EmbeddingContract("waveform", "embedding", 1, 1, 1)
    assert validate_model(pin, contract, CPU)["quantized_ops"] == [
        "DequantizeLinear",
        "DynamicQuantizeLinear",
    ]
    with pytest.raises(OnnxDiarizationError) as error:
        validate_model(pin, contract, CUDA)
    assert error.value.code == "model_quantized_op_on_gpu_ep"


# ------------------------------------------------------------------ options / audio / stages


@pytest.mark.parametrize(
    ("options", "code"),
    [
        (DiarizationOptions(num_speakers=0), "option_invalid"),
        (DiarizationOptions(num_speakers=2, max_speakers=3), "option_conflict"),
        (DiarizationOptions(min_speakers=3, max_speakers=2), "option_conflict"),
    ],
)
def test_invalid_speaker_options_are_refused(options: DiarizationOptions, code: str) -> None:
    with pytest.raises(OnnxDiarizationError) as error:
        validate_options(options)
    assert error.value.code == code


@pytest.mark.parametrize(
    ("samples", "rate", "code"),
    [
        (np.zeros(0, np.float32), 16_000, "empty_audio"),
        (np.array([0.0, np.nan], np.float32), 16_000, "non_finite_input"),
        (np.zeros(10, np.float32), 8_000, "sample_rate_mismatch"),
    ],
)
def test_invalid_audio_is_refused(samples: Any, rate: int, code: str) -> None:
    with pytest.raises(OnnxDiarizationError) as error:
        validate_audio(samples, rate, 16_000)
    assert error.value.code == code


def test_powerset_decoding_follows_pyannote_class_order() -> None:
    logits = np.full((7, 7), -1.0)
    np.fill_diagonal(logits, 1.0)
    assert decode_powerset(logits).astype(int).tolist() == [
        [0, 0, 0],
        [1, 0, 0],
        [0, 1, 0],
        [0, 0, 1],
        [1, 1, 0],
        [1, 0, 1],
        [0, 1, 1],
    ]


def test_windows_cover_short_and_long_audio() -> None:
    assert window_starts(100, SEG) == [0]
    starts = window_starts(SEG.window_samples + 1, SEG)
    assert starts == [0, SEG.step_samples]
    assert starts[-1] + SEG.window_samples >= SEG.window_samples + 1


def _embeddings(groups: list[list[float]]) -> list[LocalEmbedding]:
    items = []
    for index, vector in enumerate(groups):
        array = np.asarray(vector, dtype=np.float64)
        items.append(LocalEmbedding(index, 0, array / np.linalg.norm(array)))
    return items


GROUPS = _embeddings(
    [[1, 0, 0], [0.99, 0.05, 0], [0, 1, 0], [0.02, 0.98, 0], [0, 0, 1], [0, 0.03, 0.97]]
)


def test_clustering_threshold_finds_well_separated_groups() -> None:
    labels = cluster_embeddings(GROUPS, DiarizationOptions(), PipelineConfig(cluster_threshold=0.3))
    assert labels == [0, 0, 1, 1, 2, 2]


def test_clustering_honours_num_min_and_max() -> None:
    config = PipelineConfig(cluster_threshold=0.3)
    assert len(set(cluster_embeddings(GROUPS, DiarizationOptions(num_speakers=2), config))) == 2
    assert len(set(cluster_embeddings(GROUPS, DiarizationOptions(min_speakers=4), config))) == 4
    assert len(set(cluster_embeddings(GROUPS, DiarizationOptions(max_speakers=1), config))) == 1


def test_clustering_refuses_unsatisfiable_counts_and_too_many_embeddings() -> None:
    with pytest.raises(OnnxDiarizationError) as error:
        cluster_embeddings(GROUPS, DiarizationOptions(num_speakers=7), PipelineConfig())
    assert error.value.code == "speaker_count_unsatisfiable"
    with pytest.raises(OnnxDiarizationError) as error:
        cluster_embeddings(GROUPS, DiarizationOptions(), PipelineConfig(max_embeddings=5))
    assert error.value.code == "too_many_embeddings"
    assert cluster_embeddings([], DiarizationOptions(), PipelineConfig()) == []


def test_overlap_survives_aggregation_and_exclusive_view_and_aligner() -> None:
    contract = SegmentationContract("x", "y", 1600, 1600, 10, 160)  # 0.1 s windows of 10 frames
    activity = np.zeros((1, 10, 3), dtype=bool)
    activity[0, 0:8, 0] = True  # 0.0-0.8 s local speaker 0
    activity[0, 3:5, 1] = True  # 0.3-0.5 s local speaker 1 (overlap)
    embeddings = [
        LocalEmbedding(0, 0, np.array([1.0, 0.0])),
        LocalEmbedding(0, 1, np.array([0.0, 1.0])),
    ]
    turns = aggregate_turns([0], activity, embeddings, [0, 1], 1600, contract, PipelineConfig())
    assert turns == [SpeakerTurn(0.0, 0.08, "SPEAKER_00"), SpeakerTurn(0.03, 0.05, "SPEAKER_01")]

    from tools.research.crossvendor_diarization.sherpa_backend import exclusive_from_turns

    result = DiarizationResult(turns, exclusive_from_turns(turns), 2, BACKEND_NAME, "m", "cpu")
    assert [t.speaker for t in result.exclusive_turns or []] == [
        "SPEAKER_00",
        "SPEAKER_01",
        "SPEAKER_00",
    ]
    words = [Word(0.0, 0.025, "あ"), Word(0.035, 0.045, "い"), Word(0.055, 0.075, "う")]
    transcription = TranscriptionResult(
        [Segment(0.0, 0.075, "あいう", words=words)], "ja", 0.1, "fake", "fake", "cpu"
    )
    assert align_transcription(transcription, result)
    assert DiarizationResult.from_dict(result.to_dict()) == result


def _two_voice_audio() -> Any:
    rate = 16_000
    t = np.arange(int(2.0 * rate)) / rate
    low = 0.3 * np.sign(np.sin(2 * np.pi * 140 * t)) * (0.5 + 0.5 * np.sin(2 * np.pi * 3 * t))
    high = 0.3 * np.sin(2 * np.pi * 900 * t) + 0.1 * np.sin(2 * np.pi * 1800 * t)
    silence = np.zeros(int(1.0 * rate))
    return np.concatenate([low, silence, high, silence, low, silence]).astype(np.float32)


def test_real_cpu_pipeline_end_to_end(ort: Any, models: tuple[ModelPin, ModelPin]) -> None:
    backend = OnnxDiarizationBackend(
        models[0],
        SEG,
        models[1],
        EMB,
        CPU,
        ProviderRequest("cpu", threads=2),
        PipelineConfig(cluster_threshold=0.2, min_duration_off=0.3),
    )
    backend.load()
    audio = _two_voice_audio()
    result = backend.diarize((audio, 16_000), DiarizationOptions())
    first_runs = {stage: e.execution_runs for stage, e in backend.evidence.items()}
    # Each call gets fresh guarded sessions and its own evidence; results are reproducible.
    again = backend.diarize((audio, 16_000), DiarizationOptions())
    assert again.turns == result.turns
    assert {stage: e.execution_runs for stage, e in backend.evidence.items()} == first_runs
    backend.unload()
    assert result.num_speakers == 2
    by_speaker: dict[str, list[SpeakerTurn]] = {}
    for turn in result.turns:
        by_speaker.setdefault(turn.speaker, []).append(turn)
    first = next(t for t in result.turns if t.start < 1.0).speaker
    assert {round(t.start) for t in by_speaker[first]} == {0, 6}  # same voice at 0 s and 6 s
    assert all(t.end <= len(audio) / 16_000 for t in result.turns)
    assert result.exclusive_turns and result.exclusive_turns == sorted(
        result.exclusive_turns, key=lambda t: t.start
    )
    for stage in ("segmentation", "embedding"):
        evidence = backend.evidence[stage]
        assert set(evidence.execution_placement or {}) == {"CPUExecutionProvider"}
        assert evidence.execution_runs > 0
        assert backend.preflight[stage].execution_placement is None
    assert backend.last_metrics["rtf"] > 0
    with pytest.raises(OnnxDiarizationError) as error:
        backend.diarize((audio, 16_000), DiarizationOptions())
    assert error.value.code == "not_loaded"


def test_real_non_finite_model_output_is_refused(ort: Any, tmp_path: Path) -> None:
    seg = tmp_path / "inf.onnx"
    emb = tmp_path / "emb.onnx"
    backend = OnnxDiarizationBackend(
        ModelPin(seg, synthetic.broken_graph(seg, "nonfinite")),
        SEG,
        ModelPin(emb, synthetic.embedding_graph(emb)),
        EMB,
        CPU,
        CPU,
    )
    backend.load()
    with pytest.raises(OnnxDiarizationError) as error:
        backend.diarize((_two_voice_audio(), 16_000), DiarizationOptions())
    assert error.value.code == "non_finite_output"


def test_real_cancel_is_honoured(ort: Any, models: tuple[ModelPin, ModelPin]) -> None:
    backend = OnnxDiarizationBackend(models[0], SEG, models[1], EMB, CPU, CPU)
    backend.load()
    with pytest.raises(OnnxDiarizationError) as error:
        backend.diarize((_two_voice_audio(), 16_000), DiarizationOptions(), cancel=lambda: True)
    assert error.value.code == "cancelled"
