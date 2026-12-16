"""Model-free tests for the R-DIA research helpers (not collected by the product CI).

Run: ``uv run --frozen pytest tools/research/crossvendor_diarization/tests``
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from tools.research.crossvendor_diarization.make_fixture import exclusive_view
from tools.research.crossvendor_diarization.metrics import overlap_der
from tools.research.crossvendor_diarization.run_poc import normalize_truth
from tools.research.crossvendor_diarization.sherpa_backend import (
    BACKEND_NAME,
    clustering_plan,
    exclusive_from_turns,
    turns_from_segments,
)
from utteran.align import align_transcription
from utteran.types import (
    DiarizationOptions,
    DiarizationResult,
    Segment,
    SpeakerTurn,
    TranscriptionResult,
    Word,
)


def test_exact_count_maps_to_num_clusters() -> None:
    assert clustering_plan(DiarizationOptions(num_speakers=3)).num_clusters == 3
    assert clustering_plan(DiarizationOptions(min_speakers=2, max_speakers=2)).num_clusters == 2


def test_min_max_range_is_reported_as_ignored_not_approximated() -> None:
    plan = clustering_plan(DiarizationOptions(min_speakers=2, max_speakers=4))
    assert plan.num_clusters == -1
    assert plan.ignored == ("min_speakers", "max_speakers")


def test_segments_become_pyannote_style_sorted_turns() -> None:
    segments = [
        SimpleNamespace(start=3.0, end=4.0, speaker=1),
        SimpleNamespace(start=0.5, end=2.0, speaker=0),
        SimpleNamespace(start=5.0, end=5.0, speaker=2),
    ]
    assert turns_from_segments(segments) == [
        SpeakerTurn(0.5, 2.0, "SPEAKER_00"),
        SpeakerTurn(3.0, 4.0, "SPEAKER_01"),
    ]


def test_exclusive_view_gives_overlap_to_the_interjection() -> None:
    turns = [SpeakerTurn(0.0, 6.0, "SPEAKER_00"), SpeakerTurn(2.0, 3.0, "SPEAKER_01")]
    assert exclusive_from_turns(turns) == [
        SpeakerTurn(0.0, 2.0, "SPEAKER_00"),
        SpeakerTurn(2.0, 3.0, "SPEAKER_01"),
        SpeakerTurn(3.0, 6.0, "SPEAKER_00"),
    ]


def test_reference_exclusive_view_drops_overlap() -> None:
    turns = [
        {"start": 0.0, "end": 2.0, "speaker": "A"},
        {"start": 1.5, "end": 3.0, "speaker": "B"},
    ]
    assert exclusive_view(turns) == [
        {"start": 0.0, "end": 1.5, "speaker": "A"},
        {"start": 2.0, "end": 3.0, "speaker": "B"},
    ]


def test_overlap_der_is_zero_for_relabelled_perfect_hypothesis() -> None:
    reference = [SpeakerTurn(0.0, 2.0, "A"), SpeakerTurn(1.0, 3.0, "B")]
    hypothesis = [SpeakerTurn(0.0, 2.0, "X"), SpeakerTurn(1.0, 3.0, "Y")]
    metrics = overlap_der(reference, hypothesis, 4.0)
    assert metrics["der"] == 0.0
    assert metrics["overlap_recall"] == 1.0
    assert metrics["speaker_mapping"] == {"X": "A", "Y": "B"}


def test_overlap_der_counts_missed_overlap_speaker() -> None:
    reference = [SpeakerTurn(0.0, 2.0, "A"), SpeakerTurn(1.0, 3.0, "B")]
    hypothesis = [SpeakerTurn(0.0, 1.0, "X"), SpeakerTurn(1.0, 3.0, "Y")]
    metrics = overlap_der(reference, hypothesis, 3.0)
    assert metrics["miss_seconds"] == pytest.approx(1.0)
    assert metrics["der"] == pytest.approx(0.25)
    assert metrics["overlap_recall"] == 0.0


def test_research_result_plugs_into_existing_aligner() -> None:
    turns = [SpeakerTurn(0.0, 2.0, "SPEAKER_00"), SpeakerTurn(2.0, 4.0, "SPEAKER_01")]
    diarization = DiarizationResult(
        turns, exclusive_from_turns(turns), 2, BACKEND_NAME, "seg+emb", "cpu"
    )
    words = [Word(i * 0.5, i * 0.5 + 0.4, "あ") for i in range(8)]
    transcription = TranscriptionResult(
        [Segment(0.0, 3.9, "あ" * 8, words=words)], "ja", 4.0, "fake", "fake", "cpu"
    )
    aligned = align_transcription(transcription, diarization)
    assert [segment.speaker for segment in aligned] == ["SPEAKER_00", "SPEAKER_01"]
    assert DiarizationResult.from_dict(diarization.to_dict()) == diarization


def test_overlap_der_stays_fast_for_an_over_segmented_hypothesis() -> None:
    reference = [SpeakerTurn(float(i), i + 1.0, f"R{i % 3}") for i in range(12)]
    hypothesis = [SpeakerTurn(float(i), i + 1.0, f"H{i:02d}") for i in range(12)]
    metrics = overlap_der(reference, hypothesis, 12.0)  # 12! exact search would not finish
    assert len(metrics["speaker_mapping"]) == 3
    assert metrics["confusion_seconds"] == pytest.approx(9.0)


def test_benchmark_corpus_truth_uses_utterances_for_overlap() -> None:
    payload = {
        "schema_version": 1,
        "sample_rate": 16_000,
        "total_samples": 64_000,
        "turns": [
            {"start": 0.0, "end": 2.0, "speaker": "S1"},
            {"start": 2.0, "end": 3.0, "speaker": "S2"},
        ],
        "utterances": [
            {"id": "u1", "speaker": "S1", "start": 0.0, "end": 2.5, "text": "x"},
            {"id": "u2", "speaker": "S2", "start": 2.0, "end": 3.0, "text": "y"},
        ],
    }
    truth = normalize_truth(payload)
    assert truth["duration"] == 4.0
    assert truth["turns"][0] == {"start": 0.0, "end": 2.5, "speaker": "S1"}
    assert "text" not in truth["turns"][0]
    assert truth["exclusive_turns"][1]["speaker"] == "S2"
