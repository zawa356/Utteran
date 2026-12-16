"""Research-only sherpa-onnx diarization adapter producing Utteran's ``DiarizationResult``.

Not registered in ``utteran.diarization.registry`` and not imported by any product path.
``sherpa_onnx`` is imported lazily so the pure conversion helpers below can be tested in the
normal environment without the dependency.

sherpa-onnx (k2-fsa, Apache-2.0) runs pyannote segmentation-3.0 (ONNX) for local speech /
overlap activity, a speaker-embedding ONNX model per local segment, and FastClustering.
Its result is a list of ``(start, end, speaker)`` segments that may overlap in time; there is
no exclusive (single-speaker) view, so :func:`exclusive_from_turns` derives one with the same
contract as pyannote community-1's ``exclusive_speaker_diarization``: at every instant at most
one speaker, and overlapped regions are given to the speaker whose turn is shorter (the
interjection), which keeps short acknowledgements alive for word alignment.
"""

from __future__ import annotations

import itertools
import sys
import time
import wave
from array import array
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from utteran.types import DiarizationOptions, DiarizationResult, SpeakerTurn

BACKEND_NAME = "sherpa-onnx-research"


@dataclass(frozen=True)
class SherpaModels:
    segmentation: Path
    embedding: Path


@dataclass(frozen=True)
class ClusteringPlan:
    """How Utteran's speaker-count options map onto FastClusteringConfig."""

    num_clusters: int
    threshold: float
    ignored: tuple[str, ...]


def clustering_plan(options: DiarizationOptions, threshold: float = 0.5) -> ClusteringPlan:
    """Translate ``DiarizationOptions``.

    sherpa-onnx only accepts an exact cluster count (``num_clusters``) or a distance
    threshold. ``min_speakers``/``max_speakers`` have no equivalent and are reported as
    ignored instead of being silently approximated; an equal min/max is an exact count.
    """
    if options.num_speakers is not None:
        return ClusteringPlan(options.num_speakers, threshold, ())
    if options.min_speakers is not None and options.min_speakers == options.max_speakers:
        return ClusteringPlan(options.min_speakers, threshold, ())
    ignored = tuple(
        name
        for name, value in (
            ("min_speakers", options.min_speakers),
            ("max_speakers", options.max_speakers),
        )
        if value is not None
    )
    return ClusteringPlan(-1, threshold, ignored)


def turns_from_segments(segments: Iterable[Any]) -> list[SpeakerTurn]:
    """Map sherpa segments (``.start``, ``.end``, int ``.speaker``) to pyannote-style labels."""
    turns = [
        SpeakerTurn(
            round(float(seg.start), 3), round(float(seg.end), 3), f"SPEAKER_{seg.speaker:02d}"
        )
        for seg in segments
        if float(seg.end) > float(seg.start)
    ]
    return sorted(turns, key=lambda turn: (turn.start, turn.end, turn.speaker))


def exclusive_from_turns(turns: list[SpeakerTurn]) -> list[SpeakerTurn]:
    """Derive a non-overlapping timeline; overlaps go to the shorter (interjecting) turn."""
    edges = sorted({edge for turn in turns for edge in (turn.start, turn.end)})
    result: list[SpeakerTurn] = []
    for start, end in itertools.pairwise(edges):
        mid = (start + end) / 2
        active = [turn for turn in turns if turn.start <= mid < turn.end]
        if not active:
            continue
        winner = min(active, key=lambda turn: (turn.end - turn.start, turn.speaker)).speaker
        if result and result[-1].speaker == winner and result[-1].end == start:
            result[-1] = SpeakerTurn(result[-1].start, end, winner)
        else:
            result.append(SpeakerTurn(start, end, winner))
    return result


def read_wav_float(path: Path) -> tuple[list[float], int]:
    with wave.open(str(path), "rb") as source:
        if source.getnchannels() != 1 or source.getsampwidth() != 2:
            raise ValueError("expected mono PCM16; Utteran normalizes audio before diarization")
        pcm = array("h")
        pcm.frombytes(source.readframes(source.getnframes()))
        if sys.byteorder == "big":
            pcm.byteswap()
        return [value / 32768.0 for value in pcm], source.getframerate()


def _peak_rss_mib() -> float | None:
    """Process peak RSS (Linux ru_maxrss is KiB); None where ``resource`` is unavailable."""
    try:
        import resource
    except ImportError:  # Windows
        return None
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)


class SherpaOnnxDiarizer:
    """Minimal load/diarize/unload shape mirroring ``DiarizationBackend``."""

    def __init__(self, models: SherpaModels, provider: str = "cpu", num_threads: int = 4) -> None:
        self._models = models
        self._provider = provider
        self._num_threads = num_threads
        self.last_metrics: dict[str, Any] = {}

    def _config(self, plan: ClusteringPlan) -> Any:
        import sherpa_onnx  # type: ignore[import-not-found]

        config = sherpa_onnx.OfflineSpeakerDiarizationConfig(
            segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
                pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(
                    model=str(self._models.segmentation)
                ),
                num_threads=self._num_threads,
                provider=self._provider,
            ),
            embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(
                model=str(self._models.embedding),
                num_threads=self._num_threads,
                provider=self._provider,
            ),
            clustering=sherpa_onnx.FastClusteringConfig(
                num_clusters=plan.num_clusters, threshold=plan.threshold
            ),
            min_duration_on=0.3,
            min_duration_off=0.5,
        )
        if not config.validate():
            raise ValueError("invalid sherpa-onnx diarization config")
        return config

    def diarize(
        self, audio_path: Path, options: DiarizationOptions, threshold: float = 0.5
    ) -> DiarizationResult:
        import sherpa_onnx

        plan = clustering_plan(options, threshold)
        load_start = time.perf_counter()
        engine = sherpa_onnx.OfflineSpeakerDiarization(self._config(plan))
        load_seconds = time.perf_counter() - load_start
        samples, rate = read_wav_float(audio_path)
        if rate != engine.sample_rate:
            raise ValueError(f"expected {engine.sample_rate} Hz input, got {rate} Hz")
        infer_start = time.perf_counter()
        segments = engine.process(samples).sort_by_start_time()
        infer_seconds = time.perf_counter() - infer_start
        turns = turns_from_segments(segments)
        audio_seconds = len(samples) / rate
        self.last_metrics = {
            "load_seconds": round(load_seconds, 3),
            "inference_seconds": round(infer_seconds, 3),
            "audio_seconds": round(audio_seconds, 3),
            "rtf": round(infer_seconds / audio_seconds, 4),
            "peak_rss_mib": _peak_rss_mib(),
            "provider": self._provider,
            "num_threads": self._num_threads,
            "num_clusters": plan.num_clusters,
            "ignored_options": list(plan.ignored),
        }
        return DiarizationResult(
            turns=turns,
            exclusive_turns=exclusive_from_turns(turns),
            num_speakers=len({turn.speaker for turn in turns}),
            backend=BACKEND_NAME,
            model_id=f"{self._models.segmentation.parent.name}+{self._models.embedding.stem}",
            device=self._provider,
        )
