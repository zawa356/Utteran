from __future__ import annotations

import importlib.util
import json
import shutil
import sys
from array import array
from pathlib import Path
from typing import Any

import pytest

from utteran.benchmark import character_error_rate
from utteran.diarization_quality import DiarizationGroundTruth, evaluate_diarization
from utteran.types import Segment

_TOOL = Path(__file__).resolve().parents[1] / "tools" / "generate_benchmark_corpus.py"
_SPEC = importlib.util.spec_from_file_location("generate_benchmark_corpus", _TOOL)
assert _SPEC is not None and _SPEC.loader is not None
corpus = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = corpus
_SPEC.loader.exec_module(corpus)


def _write_plan(directory: Path, tier: str = "short", seed: int = 1) -> dict[str, Any]:
    directory.mkdir(parents=True, exist_ok=True)
    plan = corpus.build_plan(tier, seed)
    (directory / "plan.json").write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    return plan


@pytest.fixture(scope="module")
def short_fixture(tmp_path_factory: pytest.TempPathFactory) -> Path:
    directory = tmp_path_factory.mktemp("corpus") / "short"
    _write_plan(directory)
    corpus.synthesize_tone_clips(directory / "plan.json", directory / "clips")
    corpus.assemble(directory)
    return directory


def test_plans_are_deterministic_and_reach_each_tier() -> None:
    for tier in ("short", "10min", "60min"):
        plan = corpus.build_plan(tier, 7)
        assert plan == corpus.build_plan(tier, 7)
        spec = corpus.TIERS[tier]
        assert spec.min_seconds <= plan["estimated_duration_seconds"] <= spec.max_seconds
        assert set(plan["speakers"]) == set(spec.speakers)
        kinds = {utterance["kind"] for utterance in plan["utterances"]}
        assert kinds == {"speech", "ack"}
        assert any(utterance["gap_before_seconds"] < 0 for utterance in plan["utterances"])
        assert all("{" not in utterance["text"] for utterance in plan["utterances"])
    assert corpus.build_plan("10min", 7) != corpus.build_plan("10min", 8)


def test_long_tiers_use_every_template_before_reuse() -> None:
    plan = corpus.build_plan("10min", 1)
    first = [utterance["topic"] for utterance in plan["utterances"]]
    seen: list[str] = []
    for topic in first:
        if topic not in seen:
            seen.append(topic)
    assert len(seen) == plan["topic_templates"] == 10
    assert plan["topic_instances"] >= plan["topic_templates"]
    assert plan["distinct_text_ratio"] > 0.7


def test_assembled_ground_truth_matches_measured_samples(short_fixture: Path) -> None:
    rate, audio = corpus.read_pcm16_mono(short_fixture / corpus.AUDIO_NAME)
    truth = json.loads((short_fixture / corpus.GROUND_TRUTH_NAME).read_text(encoding="utf-8"))
    manifest = json.loads((short_fixture / "manifest.json").read_text(encoding="utf-8"))

    assert rate == corpus.SAMPLE_RATE
    assert len(audio) == manifest["total_samples"]
    assert truth["duration"] == len(audio) / rate
    assert manifest["duration_within_tier"] is True
    assert manifest["speaker_count"] == 3
    assert manifest["is_speech"] is False
    assert manifest["clipped_samples"] == 0
    assert manifest["overlap_count"] >= 2
    for utterance in truth["utterances"]:
        clip_rate, clip = corpus.read_pcm16_mono(short_fixture / "clips" / f"{utterance['id']}.wav")
        trimmed, head, tail = corpus.trim_silence(clip)
        assert clip_rate == rate
        assert utterance["end_sample"] - utterance["start_sample"] == len(trimmed)
        assert (head, tail) == (
            utterance["trimmed_head_samples"],
            utterance["trimmed_tail_samples"],
        )
    starts = [turn["start"] for turn in truth["turns"]]
    assert starts == sorted(starts)
    for left, right in zip(truth["turns"], truth["turns"][1:], strict=False):
        assert left["end"] <= right["start"]  # exclusive timeline for the existing DER
    for overlap in truth["overlaps"]:
        assert overlap["start"] < overlap["end"]
        assert len(set(overlap["speakers"])) == 2


def test_ground_truth_works_with_existing_evaluators(short_fixture: Path) -> None:
    reference = DiarizationGroundTruth.load(short_fixture / corpus.GROUND_TRUTH_NAME)
    perfect = [
        Segment(turn.start, turn.end, "", speaker=f"HYP_{turn.speaker}") for turn in reference.turns
    ]
    metrics = evaluate_diarization(reference, perfect)
    assert metrics["diarization_error_rate"] == 0.0
    assert metrics["acknowledgement_count"] >= 5
    assert metrics["acknowledgement_retained_ratio"] == 1.0

    plan = json.loads((short_fixture / "plan.json").read_text(encoding="utf-8"))
    reference_text = (short_fixture / corpus.REFERENCE_NAME).read_text(encoding="utf-8")
    script_order = "".join(utterance["text"] for utterance in plan["utterances"])
    assert character_error_rate(reference_text, script_order) == 0.0


def test_assembly_is_bit_exact_for_same_inputs(short_fixture: Path, tmp_path: Path) -> None:
    copy = tmp_path / "copy"
    shutil.copytree(short_fixture / "clips", copy / "clips")
    shutil.copy(short_fixture / "plan.json", copy / "plan.json")
    manifest = corpus.assemble(copy)
    original = json.loads((short_fixture / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["sha256"] == original["sha256"]


def test_shared_voice_and_stale_clips_are_refused(short_fixture: Path, tmp_path: Path) -> None:
    copy = tmp_path / "copy"
    shutil.copytree(short_fixture / "clips", copy / "clips")
    shutil.copy(short_fixture / "plan.json", copy / "plan.json")
    clips_path = copy / "clips" / "clips.json"
    clips = json.loads(clips_path.read_text(encoding="utf-8"))
    clips["voices"]["S2"] = dict(clips["voices"]["S1"])
    clips_path.write_text(json.dumps(clips), encoding="utf-8")
    with pytest.raises(ValueError, match="share voice"):
        corpus.assemble(copy)

    _write_plan(copy, seed=2)
    with pytest.raises(ValueError, match="different plan"):
        corpus.assemble(copy)


def test_engine_wav_formats_are_normalized(tmp_path: Path) -> None:
    samples = array("h", [0] * 800 + [1000, -1000] * 2205 + [0] * 800)
    path = tmp_path / "clip.wav"
    corpus.write_wav(path, samples, rate=22_050)
    rate, loaded = corpus.read_pcm16_mono(path)
    assert (rate, loaded) == (22_050, samples)
    resampled = corpus.resample_linear(loaded, rate)
    assert len(resampled) == len(samples) * 16_000 // 22_050
    trimmed, head, tail = corpus.trim_silence(resampled)
    assert head > 0 and tail > 0
    assert len(trimmed) + head + tail == len(resampled)
