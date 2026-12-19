"""Research ONNX Runtime diarization adapter (F, #63/#112) producing ``DiarizationResult``.

Not registered in ``utteran.diarization.registry`` and not imported by any product path. It
mirrors the ``DiarizationBackend`` shape (load / diarize / unload) without subclassing it,
because model selection here is by pinned local file, not by a product model id.

Pipeline (each stage is a separate function so it can be tested and timed on its own):

1. ``validate_model``: local path only, sha256 pin, size limit, no external data, ONNX checker,
   standard ``ai.onnx`` ops only (no contrib/custom ops, no custom-op library loading),
   integer/dynamic-quantization ops refused on non-CPU EPs, IO names/dtypes/ranks/static dims
   against the declared contract. Done before any ``InferenceSession`` exists.
2. ``window_starts`` + ``run_segmentation``: fixed windows with a fixed hop over the whole file
   (zero padded at the end), pyannote-style powerset output decoded by per-frame argmax into
   hard activity for up to 3 local speakers (at most 2 simultaneously).
3. ``extract_embeddings``: one embedding per (window, active local speaker) from that
   speaker's active frames only; local speakers with too little speech get none.
4. ``cluster_embeddings``: average-linkage agglomerative clustering on cosine distance with a
   threshold, honouring ``num_speakers`` / ``min_speakers`` / ``max_speakers``. This is the
   smallest comparable method, not community-1's VBx; no cannot-link constraint between local
   speakers of the same window.
5. ``aggregate_turns``: per global frame, a cluster is active when at least
   ``activity_threshold`` of the windows covering that frame mark it active. Overlap is kept
   in ``turns``; ``exclusive_turns`` reuses #120's ``exclusive_from_turns`` (overlap goes to the
   shorter, interjecting turn).

Segmentation and embedding sessions take separate :class:`ProviderRequest` values so stages can
run on different EPs (for example CPU segmentation and another EP for embedding).
"""

from __future__ import annotations

import hashlib
import itertools
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from tools.research.crossvendor_diarization.onnx_providers import (
    GuardedSession,
    ProviderEvidence,
    ProviderRequest,
    create_session,
    probe_provider,
)
from tools.research.crossvendor_diarization.sherpa_backend import (
    exclusive_from_turns,
    read_wav_float,
)
from utteran.types import DiarizationOptions, DiarizationResult, SpeakerTurn

BACKEND_NAME = "onnx-research"
MAX_MODEL_BYTES = 512 * 1024 * 1024
STANDARD_DOMAINS = frozenset({"", "ai.onnx"})
# Standard-domain integer kernels used by dynamic/static quantization. They are CPU-oriented in
# practice; on a GPU EP they either fail or need CPU fallback, which this adapter forbids.
QUANTIZED_OPS = frozenset(
    {
        "DynamicQuantizeLinear",
        "MatMulInteger",
        "ConvInteger",
        "QLinearMatMul",
        "QLinearConv",
        "QuantizeLinear",
        "DequantizeLinear",
    }
)
FLOAT = 1  # onnx.TensorProto.FLOAT
# pyannote segmentation-3.0 powerset order for 3 local speakers, at most 2 at once.
POWERSET_3X2: tuple[tuple[int, ...], ...] = ((), (0,), (1,), (2,), (0, 1), (0, 2), (1, 2))
LOCAL_SPEAKERS = 3


class OnnxDiarizationError(ValueError):
    """Refused input, model or option; ``code`` is a fixed identifier safe to publish."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


@dataclass(frozen=True)
class ModelPin:
    path: Path
    sha256: str


@dataclass(frozen=True)
class SegmentationContract:
    input_name: str
    output_name: str
    window_samples: int
    step_samples: int
    frames_per_window: int
    frame_step_samples: int
    sample_rate: int = 16_000
    output: str = "powerset-3x2"


@dataclass(frozen=True)
class EmbeddingContract:
    input_name: str
    output_name: str
    dim: int
    input_multiple: int
    min_samples: int
    sample_rate: int = 16_000


@dataclass(frozen=True)
class PipelineConfig:
    cluster_threshold: float = 0.5  # cosine distance
    activity_threshold: float = 0.5
    min_duration_on: float = 0.0
    min_duration_off: float = 0.0
    max_embeddings: int = 1000  # O(n^2) memory, O(n^3) time clustering; research limit


@dataclass
class LocalEmbedding:
    window: int
    local: int
    vector: np.ndarray


@dataclass
class StageMetrics:
    values: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------- validation


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _dims(value_info: Any) -> list[int | None]:
    return [
        dim.dim_value if dim.HasField("dim_value") else None
        for dim in value_info.type.tensor_type.shape.dim
    ]


def _check_io(items: list[Any], name: str, expected: list[int | None], what: str) -> None:
    matches = [item for item in items if item.name == name]
    if len(matches) != 1:
        raise OnnxDiarizationError("contract_io_missing", f"{what} {name}")
    item = matches[0]
    if item.type.tensor_type.elem_type != FLOAT:
        raise OnnxDiarizationError("contract_dtype_mismatch", f"{what} {name}")
    dims = _dims(item)
    if len(dims) != len(expected):
        raise OnnxDiarizationError("contract_rank_mismatch", f"{what} {name}")
    for actual, want in zip(dims, expected, strict=True):
        if actual not in (None, 0) and want is not None and actual != want:
            raise OnnxDiarizationError("contract_shape_mismatch", f"{what} {name}")


def validate_model(
    pin: ModelPin,
    contract: SegmentationContract | EmbeddingContract,
    provider: ProviderRequest,
) -> dict[str, Any]:
    """Lightweight checks before any session is created; returns a content-free summary."""
    import onnx  # type: ignore[import-not-found]

    # Path() folds "https://" into "https:/"; a scheme of 2+ letters is never a drive letter.
    if not isinstance(pin.path, Path) or re.match(r"^[A-Za-z][A-Za-z0-9+.-]+:[/\\]", str(pin.path)):
        raise OnnxDiarizationError("model_path_not_local")
    path = pin.path
    if not path.is_file():
        raise OnnxDiarizationError("model_missing")
    size = path.stat().st_size
    if size > MAX_MODEL_BYTES:
        raise OnnxDiarizationError("model_too_large")
    if len(pin.sha256) != 64 or pin.sha256 != pin.sha256.lower():
        raise OnnxDiarizationError("model_pin_invalid")
    actual = _sha256(path)
    if actual != pin.sha256:
        raise OnnxDiarizationError("model_hash_mismatch")

    model = onnx.load(str(path), load_external_data=False)
    for tensor in model.graph.initializer:
        if tensor.data_location == onnx.TensorProto.EXTERNAL:
            raise OnnxDiarizationError("model_external_data_refused")
    domains = {item.domain for item in model.opset_import} | {
        node.domain for node in model.graph.node
    }
    non_standard = sorted(domains - STANDARD_DOMAINS)
    if non_standard:
        raise OnnxDiarizationError("model_non_standard_op", ",".join(non_standard))
    onnx.checker.check_model(model)
    quantized = sorted({node.op_type for node in model.graph.node} & QUANTIZED_OPS)
    if quantized and not provider.is_cpu:
        raise OnnxDiarizationError("model_quantized_op_on_gpu_ep", ",".join(quantized))

    graph_inputs = [
        item
        for item in model.graph.input
        if item.name not in {init.name for init in model.graph.initializer}
    ]
    if len(graph_inputs) != 1:
        raise OnnxDiarizationError("contract_unexpected_inputs")
    if isinstance(contract, SegmentationContract):
        if contract.output != "powerset-3x2":
            raise OnnxDiarizationError("contract_output_unsupported", contract.output)
        _check_io(graph_inputs, contract.input_name, [1, 1, contract.window_samples], "input")
        _check_io(
            list(model.graph.output),
            contract.output_name,
            [1, contract.frames_per_window, len(POWERSET_3X2)],
            "output",
        )
    else:
        _check_io(graph_inputs, contract.input_name, [1, None], "input")
        _check_io(list(model.graph.output), contract.output_name, [1, contract.dim], "output")
    return {
        "sha256": actual,
        "bytes": size,
        "opset": sorted((item.domain or "ai.onnx", item.version) for item in model.opset_import),
        "nodes": len(model.graph.node),
        "quantized_ops": quantized,
    }


def validate_options(options: DiarizationOptions) -> None:
    for name in ("num_speakers", "min_speakers", "max_speakers"):
        value = getattr(options, name)
        if value is not None and (not isinstance(value, int) or value < 1):
            raise OnnxDiarizationError("option_invalid", name)
    if options.num_speakers is not None and (
        options.min_speakers is not None or options.max_speakers is not None
    ):
        raise OnnxDiarizationError("option_conflict", "num_speakers with min/max")
    if (
        options.min_speakers is not None
        and options.max_speakers is not None
        and options.min_speakers > options.max_speakers
    ):
        raise OnnxDiarizationError("option_conflict", "min_speakers > max_speakers")


def validate_audio(samples: np.ndarray, sample_rate: int, expected_rate: int) -> None:
    if sample_rate != expected_rate:
        raise OnnxDiarizationError("sample_rate_mismatch", f"{sample_rate} != {expected_rate}")
    if samples.ndim != 1:
        raise OnnxDiarizationError("audio_not_mono")
    if samples.size == 0:
        raise OnnxDiarizationError("empty_audio")
    if not np.all(np.isfinite(samples)):
        raise OnnxDiarizationError("non_finite_input")


# ---------------------------------------------------------------------------- stages


def window_starts(n_samples: int, contract: SegmentationContract) -> list[int]:
    """Window start samples covering the file; the last window is zero padded."""
    if n_samples <= contract.window_samples:
        return [0]
    count = -(-(n_samples - contract.window_samples) // contract.step_samples) + 1
    return [index * contract.step_samples for index in range(count)]


def decode_powerset(logits: np.ndarray) -> np.ndarray:
    """[F, 7] powerset scores -> [F, 3] hard local-speaker activity (argmax, pyannote style)."""
    mapping = np.zeros((len(POWERSET_3X2), LOCAL_SPEAKERS), dtype=bool)
    for index, speakers in enumerate(POWERSET_3X2):
        mapping[index, list(speakers)] = True
    result: np.ndarray = mapping[np.argmax(logits, axis=-1)]
    return result


def _check_output(value: np.ndarray, shape: tuple[int, ...], what: str) -> np.ndarray:
    array = np.asarray(value)
    if array.shape != shape:
        raise OnnxDiarizationError("output_shape_mismatch", f"{what} {array.shape} != {shape}")
    if not np.all(np.isfinite(array)):
        raise OnnxDiarizationError("non_finite_output", what)
    return array


def _check_cancel(cancel: Callable[[], bool] | None) -> None:
    if cancel is not None and cancel():
        raise OnnxDiarizationError("cancelled")


def run_segmentation(
    session: Any,
    samples: np.ndarray,
    contract: SegmentationContract,
    cancel: Callable[[], bool] | None = None,
) -> tuple[list[int], np.ndarray]:
    starts = window_starts(samples.size, contract)
    activity = np.zeros((len(starts), contract.frames_per_window, LOCAL_SPEAKERS), dtype=bool)
    expected = (1, contract.frames_per_window, len(POWERSET_3X2))
    for index, start in enumerate(starts):
        _check_cancel(cancel)
        chunk = np.zeros(contract.window_samples, dtype=np.float32)
        piece = samples[start : start + contract.window_samples]
        chunk[: piece.size] = piece
        feeds = {contract.input_name: chunk.reshape(1, 1, -1)}
        out = _check_output(session.run([contract.output_name], feeds)[0], expected, "segmentation")
        activity[index] = decode_powerset(out[0])
    return starts, activity


def _frame_spans(active: np.ndarray, contract: SegmentationContract) -> list[tuple[int, int]]:
    """Sample spans (relative to the window) of runs of active frames."""
    spans = []
    for value, group in itertools.groupby(enumerate(active), key=lambda item: bool(item[1])):
        if value:
            frames = [frame for frame, _ in group]
            spans.append(
                (
                    frames[0] * contract.frame_step_samples,
                    (frames[-1] + 1) * contract.frame_step_samples,
                )
            )
    return spans


def extract_embeddings(
    session: Any,
    samples: np.ndarray,
    starts: list[int],
    activity: np.ndarray,
    seg: SegmentationContract,
    emb: EmbeddingContract,
    cancel: Callable[[], bool] | None = None,
) -> tuple[list[LocalEmbedding], int]:
    """Returns embeddings and the number of active local speakers skipped as too short."""
    embeddings: list[LocalEmbedding] = []
    skipped = 0
    for window, start in enumerate(starts):
        for local in range(LOCAL_SPEAKERS):
            if not activity[window, :, local].any():
                continue
            _check_cancel(cancel)
            pieces = [
                samples[start + a : start + b]
                for a, b in _frame_spans(activity[window, :, local], seg)
            ]
            audio = np.concatenate(pieces) if pieces else np.zeros(0, dtype=np.float32)
            usable = audio.size - audio.size % emb.input_multiple
            if usable < emb.min_samples:
                skipped += 1
                continue
            feeds = {emb.input_name: audio[:usable].astype(np.float32).reshape(1, -1)}
            vector = _check_output(
                session.run([emb.output_name], feeds)[0], (1, emb.dim), "embedding"
            )[0]
            norm = float(np.linalg.norm(vector))
            if norm == 0.0:
                raise OnnxDiarizationError("degenerate_embedding")
            embeddings.append(LocalEmbedding(window, local, vector / norm))
    return embeddings, skipped


def _merge_history(vectors: np.ndarray) -> list[tuple[int, int, float]]:
    """Average-linkage agglomeration on cosine distance; returns (keep, drop, distance)."""
    n = vectors.shape[0]
    distance = 1.0 - np.clip(vectors @ vectors.T, -1.0, 1.0)
    np.fill_diagonal(distance, np.inf)
    sizes = np.ones(n)
    alive = np.ones(n, dtype=bool)
    history = []
    for _ in range(n - 1):
        masked = np.where(alive[:, None] & alive[None, :], distance, np.inf)
        flat = int(np.argmin(masked))
        i, j = divmod(flat, n)
        keep, drop = min(i, j), max(i, j)
        history.append((keep, drop, float(masked[i, j])))
        merged = (distance[keep] * sizes[keep] + distance[drop] * sizes[drop]) / (
            sizes[keep] + sizes[drop]
        )
        distance[keep], distance[:, keep] = merged, merged
        distance[keep, keep] = np.inf
        sizes[keep] += sizes[drop]
        alive[drop] = False
    return history


def choose_cluster_count(
    history: list[tuple[int, int, float]], n: int, options: DiarizationOptions, threshold: float
) -> int:
    if options.num_speakers is not None:
        target = options.num_speakers
    else:
        target = n - sum(1 for _, _, dist in history if dist <= threshold)
        if options.min_speakers is not None:
            target = max(target, options.min_speakers)
        if options.max_speakers is not None:
            target = min(target, options.max_speakers)
    if target > n:
        raise OnnxDiarizationError(
            "speaker_count_unsatisfiable", f"need {target} clusters from {n} embeddings"
        )
    return max(target, 1)


def cluster_embeddings(
    embeddings: list[LocalEmbedding], options: DiarizationOptions, config: PipelineConfig
) -> list[int]:
    n = len(embeddings)
    if n == 0:
        if options.num_speakers or options.min_speakers:
            raise OnnxDiarizationError("speaker_count_unsatisfiable", "no speech embeddings")
        return []
    if n > config.max_embeddings:
        raise OnnxDiarizationError("too_many_embeddings", f"{n} > {config.max_embeddings}")
    vectors = np.stack([item.vector for item in embeddings])
    history = _merge_history(vectors)
    target = choose_cluster_count(history, n, options, config.cluster_threshold)
    parent = list(range(n))

    def root(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    for keep, drop, _ in history[: n - target]:
        parent[root(drop)] = root(keep)
    roots: dict[int, int] = {}
    labels = []
    for index in range(n):  # label clusters in order of first appearance
        labels.append(roots.setdefault(root(index), len(roots)))
    return labels


def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
    runs = []
    for value, group in itertools.groupby(enumerate(mask), key=lambda item: bool(item[1])):
        if value:
            frames = [frame for frame, _ in group]
            runs.append((frames[0], frames[-1] + 1))
    return runs


def aggregate_turns(
    starts: list[int],
    activity: np.ndarray,
    embeddings: list[LocalEmbedding],
    labels: list[int],
    n_samples: int,
    seg: SegmentationContract,
    config: PipelineConfig,
) -> list[SpeakerTurn]:
    clusters = max(labels, default=-1) + 1
    step = seg.frame_step_samples
    total_frames = -(-n_samples // step)
    covered = np.zeros(total_frames)
    votes = np.zeros((total_frames, max(clusters, 1)))
    local_to_cluster = {
        (item.window, item.local): label for item, label in zip(embeddings, labels, strict=True)
    }
    for window, start in enumerate(starts):
        frames = np.rint((start + np.arange(seg.frames_per_window) * step) / step).astype(int)
        inside = frames < total_frames
        covered[frames[inside]] += 1
        window_votes = np.zeros((seg.frames_per_window, max(clusters, 1)), dtype=bool)
        for local in range(LOCAL_SPEAKERS):
            label = local_to_cluster.get((window, local))
            if label is not None:
                window_votes[:, label] |= activity[window, :, local]
        votes[frames[inside]] += window_votes[inside]
    with np.errstate(invalid="ignore", divide="ignore"):
        share = np.where(covered[:, None] > 0, votes / covered[:, None], 0.0)
    duration = n_samples / seg.sample_rate
    turns: list[SpeakerTurn] = []
    for label in range(clusters):
        runs = _runs(share[:, label] >= config.activity_threshold)
        spans = [
            (a * step / seg.sample_rate, min(b * step / seg.sample_rate, duration)) for a, b in runs
        ]
        spans = _close_gaps(spans, config.min_duration_off)
        for begin, end in spans:
            if end - begin > config.min_duration_on and end > begin:
                turns.append(SpeakerTurn(round(begin, 3), round(end, 3), f"SPEAKER_{label:02d}"))
    return sorted(turns, key=lambda turn: (turn.start, turn.end, turn.speaker))


def _close_gaps(spans: list[tuple[float, float]], min_off: float) -> list[tuple[float, float]]:
    merged: list[tuple[float, float]] = []
    for begin, end in spans:
        if merged and begin - merged[-1][1] < min_off:
            merged[-1] = (merged[-1][0], end)
        else:
            merged.append((begin, end))
    return merged


# ---------------------------------------------------------------------------- backend


class OnnxDiarizationBackend:
    """load -> diarize -> unload over two pinned ONNX models and explicit EPs."""

    name = BACKEND_NAME

    def __init__(
        self,
        segmentation: ModelPin,
        segmentation_contract: SegmentationContract,
        embedding: ModelPin,
        embedding_contract: EmbeddingContract,
        segmentation_provider: ProviderRequest,
        embedding_provider: ProviderRequest,
        config: PipelineConfig | None = None,
        ort_module: Any | None = None,
    ) -> None:
        if segmentation_contract.sample_rate != embedding_contract.sample_rate:
            raise OnnxDiarizationError("contract_sample_rate_mismatch")
        self._seg_pin, self._seg = segmentation, segmentation_contract
        self._emb_pin, self._emb = embedding, embedding_contract
        self._seg_provider, self._emb_provider = segmentation_provider, embedding_provider
        self._config = config or PipelineConfig()
        self._ort = ort_module
        self._probe_feeds: tuple[dict[str, Any], dict[str, Any]] | None = None
        self.preflight: dict[str, ProviderEvidence] = {}
        self.evidence: dict[str, ProviderEvidence] = {}
        self.model_summary: dict[str, Any] = {}
        self.last_metrics: dict[str, Any] = {}

    def load(self) -> None:
        """Validate both models and preflight both EPs (probe-only sessions, then discarded).

        The preflight refuses an unusable EP early. It is not the evidence for a result: every
        ``diarize`` call creates its own guarded sessions and :attr:`evidence` comes from the
        profile of exactly those sessions after the data runs.
        """
        start = time.perf_counter()
        self.model_summary = {
            "segmentation": validate_model(self._seg_pin, self._seg, self._seg_provider),
            "embedding": validate_model(self._emb_pin, self._emb, self._emb_provider),
        }
        seg_probe = {self._seg.input_name: np.zeros((1, 1, self._seg.window_samples), np.float32)}
        emb_samples = max(self._emb.min_samples, self._emb.input_multiple)
        emb_samples += -emb_samples % self._emb.input_multiple
        rng = np.random.default_rng(0)
        emb_probe = {
            self._emb.input_name: (rng.standard_normal((1, emb_samples)) * 0.1).astype(np.float32)
        }
        self.preflight = {
            "segmentation": probe_provider(
                self._seg_pin.path, self._seg_provider, seg_probe, self._ort
            ),
            "embedding": probe_provider(
                self._emb_pin.path, self._emb_provider, emb_probe, self._ort
            ),
        }
        self._probe_feeds = (seg_probe, emb_probe)
        self.evidence = {}
        self.last_metrics = {"load_seconds": round(time.perf_counter() - start, 3)}

    def unload(self) -> None:
        self._probe_feeds = None

    def diarize(
        self,
        audio: Path | tuple[np.ndarray, int],
        options: DiarizationOptions,
        cancel: Callable[[], bool] | None = None,
    ) -> DiarizationResult:
        if self._probe_feeds is None:
            raise OnnxDiarizationError("not_loaded")
        validate_options(options)
        if isinstance(audio, Path):
            values, rate = read_wav_float(audio)
            samples = np.asarray(values, dtype=np.float32)
        else:
            samples, rate = np.asarray(audio[0], dtype=np.float32), int(audio[1])
        validate_audio(samples, rate, self._seg.sample_rate)
        self.evidence = {}
        seg_session: GuardedSession | None = None
        emb_session: GuardedSession | None = None
        timings: dict[str, float] = {}
        try:
            mark = time.perf_counter()
            seg_session = create_session(
                self._seg_pin.path, self._seg_provider, self._probe_feeds[0], self._ort
            )
            emb_session = create_session(
                self._emb_pin.path, self._emb_provider, self._probe_feeds[1], self._ort
            )
            timings["session_seconds"] = time.perf_counter() - mark
            mark = time.perf_counter()
            starts, activity = run_segmentation(seg_session, samples, self._seg, cancel)
            timings["segmentation_seconds"] = time.perf_counter() - mark
            mark = time.perf_counter()
            embeddings, skipped = extract_embeddings(
                emb_session, samples, starts, activity, self._seg, self._emb, cancel
            )
            timings["embedding_seconds"] = time.perf_counter() - mark
            # No result leaves this method unless the profile of the very sessions that ran the
            # data shows every kernel of every data run on the requested EP.
            evidence = {"segmentation": seg_session.finish(), "embedding": emb_session.finish()}
        finally:
            for session in (seg_session, emb_session):
                if session is not None:
                    session.close()
        self.evidence = evidence
        mark = time.perf_counter()
        labels = cluster_embeddings(embeddings, options, self._config)
        timings["clustering_seconds"] = time.perf_counter() - mark
        mark = time.perf_counter()
        turns = aggregate_turns(
            starts, activity, embeddings, labels, samples.size, self._seg, self._config
        )
        exclusive = exclusive_from_turns(turns)
        timings["aggregation_seconds"] = time.perf_counter() - mark

        audio_seconds = samples.size / rate
        # RTF covers the pipeline stages; per-call session creation is reported on its own.
        compute = sum(v for k, v in timings.items() if k != "session_seconds")
        found = len({turn.speaker for turn in turns})
        self.last_metrics.update(
            {key: round(value, 4) for key, value in timings.items()}
            | {
                "audio_seconds": round(audio_seconds, 3),
                "rtf": round(compute / audio_seconds, 4),
                "windows": len(starts),
                "embeddings": len(embeddings),
                "skipped_short_local_speakers": skipped,
                "clusters": max(labels, default=-1) + 1,
                "speakers_in_turns": found,
                "options": {
                    "num_speakers": options.num_speakers,
                    "min_speakers": options.min_speakers,
                    "max_speakers": options.max_speakers,
                },
            }
        )
        return DiarizationResult(
            turns=turns,
            exclusive_turns=exclusive,
            num_speakers=found,
            backend=BACKEND_NAME,
            model_id=f"{self._seg_pin.sha256[:12]}+{self._emb_pin.sha256[:12]}",
            device=f"{self._seg_provider.name}+{self._emb_provider.name}",
        )
