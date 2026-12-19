"""D0 benchmark evaluation harness (#13/#112): corpus validation, quality and comparison.

Fixtures are built in ``tmp_path`` in the #116 output layout (manifest/WAV/ground truth/
reference) from fictional text and silence; no #116 file is copied and nothing is downloaded.
"""

from __future__ import annotations

import copy
import hashlib
import json
import sys
import wave
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

# The harness lives under the repository's tools/ tree (not an installed package); the product
# test runner starts from the console script, so put the repository root on the import path.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.research.benchmark_evaluation import RUN_SCHEMA
from tools.research.benchmark_evaluation.adapters import adapt, detect_format
from tools.research.benchmark_evaluation.cli import compare, main
from tools.research.benchmark_evaluation.fixture import (
    LoadedFixture,
    validate_fixture,
    voice_persona,
)
from tools.research.benchmark_evaluation.public import PrivateValueError, ensure_public
from tools.research.benchmark_evaluation.quality import evaluate_hypothesis
from tools.research.benchmark_evaluation.records import (
    RecordError,
    comparability,
    group_records,
    load_record,
    make_record,
)

from utteran.benchmark import character_error_rate
from utteran.diarization_quality import (
    DiarizationGroundTruth,
    evaluate_diarization,
    segments_from_dict,
)

SR = 16_000
# Fictional utterances (speaker, start, end, text, acknowledgement); S2 overlaps S1 by 0.5 s.
UTTERANCES = [
    ("S1", 0.5, 20.0, "本日は架空の基盤更新について確認します", False),
    ("S2", 19.5, 21.0, "はい", True),
    ("S3", 22.0, 40.0, "検証環境の構成を説明します", False),
    ("S1", 41.0, 60.0, "次回までに手順を整理しましょう", False),
]
DURATION = 61.5


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_wav(path: Path, seconds: float, *, channels: int = 1) -> int:
    frames = round(seconds * SR)
    with wave.open(str(path), "wb") as writer:
        writer.setnchannels(channels)
        writer.setsampwidth(2)
        writer.setframerate(SR)
        writer.writeframes(b"\x00\x00" * frames * channels)
    return frames


def build_fixture(
    root: Path,
    *,
    engine: str = "synthetic",
    voices: tuple[str, ...] = ("Microsoft Ayumi", "Microsoft Haruka", "Microsoft Ichiro"),
    scene_order: tuple[str, ...] = ("sc01",),
    duration: float = DURATION,
    tier: str = "short",
    mutate_truth: Callable[[dict[str, Any]], None] | None = None,
    mutate_manifest: Callable[[dict[str, Any]], None] | None = None,
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    samples = _write_wav(root / "corpus.wav", duration)
    seconds = samples / SR
    turns, overlaps = [], []
    for index, (speaker, start, end, _text, _ack) in enumerate(UTTERANCES):
        stop = end
        if index + 1 < len(UTTERANCES) and UTTERANCES[index + 1][1] < end:
            stop = UTTERANCES[index + 1][1]
            overlaps.append(
                {"start": UTTERANCES[index + 1][1], "end": end, "speakers": [speaker, "S2"]}
            )
        turns.append({"start": start, "end": stop, "speaker": speaker})
    truth: dict[str, Any] = {
        "schema_version": 1,
        "fixture_id": f"fictional-meeting-v1-{tier}-seed7",
        "duration": seconds,
        "sample_rate": SR,
        "total_samples": samples,
        "turns": turns,
        "words": [
            {"start": s, "end": e, "speaker": spk, "is_acknowledgement": True}
            for spk, s, e, _t, ack in UTTERANCES
            if ack
        ],
        "overlaps": overlaps,
        "utterances": [
            {"id": f"u{i}", "speaker": spk, "start": s, "end": e, "text": t}
            for i, (spk, s, e, t, _a) in enumerate(UTTERANCES)
        ],
    }
    if mutate_truth:
        mutate_truth(truth)
    (root / "ground_truth.json").write_text(json.dumps(truth, ensure_ascii=False), "utf-8")
    (root / "reference.txt").write_text(
        "\n".join(u["text"] for u in truth["utterances"]) + "\n", "utf-8"
    )
    bounds = {"short": (60.0, 120.0), "10min": (600.0, 720.0), "60min": (3600.0, 3900.0)}[tier]
    synthetic = engine == "synthetic"
    manifest: dict[str, Any] = {
        "schema_version": 1,
        "generator": {"name": "tools/generate_benchmark_corpus_fixture.py", "version": "1"},
        "script": {"id": "fictional-meeting", "version": "1", "sha256": "a" * 64},
        "seed": 7,
        "tier": {
            "name": tier,
            "minimum_seconds": bounds[0],
            "maximum_seconds": bounds[1],
            "within_range": bounds[0] <= seconds <= bounds[1],
        },
        "synthesizer": {"engine": engine},
        "speakers": {
            f"S{i + 1}": {
                "role": "r",
                "voice": f"synthetic-tone-S{i + 1}" if synthetic else voice,
                "engine": "synthetic" if synthetic else "onecore",
            }
            for i, voice in enumerate(voices)
        },
        "audio": {
            "sample_rate": SR,
            "channels": 1,
            "sample_width_bytes": 2,
            "samples": samples,
            "duration_seconds": seconds,
        },
        "content": {
            "scene_order": list(scene_order),
            "repeated_for_load": len(scene_order) > len(set(scene_order)),
            "utterance_count": len(truth["utterances"]),
            "acknowledgement_count": len(truth["words"]),
            "overlap_count": len(truth["overlaps"]),
        },
        "cer_valid": not synthetic,
        "files": {
            name: _sha(root / name) for name in ("corpus.wav", "ground_truth.json", "reference.txt")
        },
    }
    if mutate_manifest:
        mutate_manifest(manifest)
    (root / "manifest.json").write_text(json.dumps(manifest), "utf-8")
    return root


def _rehash(root: Path) -> None:
    manifest = json.loads((root / "manifest.json").read_text("utf-8"))
    manifest["files"] = {
        name: _sha(root / name) for name in ("corpus.wav", "ground_truth.json", "reference.txt")
    }
    (root / "manifest.json").write_text(json.dumps(manifest), "utf-8")


def _loaded(root: Path) -> LoadedFixture:
    validation = validate_fixture(root)
    assert validation.valid, validation.errors
    assert validation.fixture is not None
    return validation.fixture


def _hypothesis(
    turns: list[tuple[float, float, str]], *, duration: float | None = None, text: str = "x"
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "segments": [
            {"start": s, "end": e, "speaker": spk, "text": text, "words": []} for s, e, spk in turns
        ]
    }
    if duration is not None:
        payload["input"] = {"duration": duration}
    return payload


PERFECT = [(0.5, 19.5, "A"), (19.5, 21.0, "B"), (22.0, 40.0, "C"), (41.0, 60.0, "A")]


# ---------------------------------------------------------------- corpus validation


def test_valid_synthetic_fixture_is_load_and_plumbing_only(tmp_path: Path) -> None:
    validation = validate_fixture(build_fixture(tmp_path / "c"))
    assert validation.valid, validation.errors
    report = validation.as_dict()
    fixture = report["fixture"]
    assert fixture["cer_valid"] is False and fixture["speech"] is False
    assert fixture["der_quality_evidence"] is False
    assert fixture["purposes"] == ["pipeline_timeline", "der_plumbing"]
    assert fixture["tier_within_range"] is True
    assert fixture["fixture_digest"] == _sha(tmp_path / "c" / "manifest.json")
    ensure_public(report)


def test_windows_speech_fixture_allows_cer_and_repeated_is_load(tmp_path: Path) -> None:
    root = build_fixture(tmp_path / "c", engine="windows", scene_order=("sc01", "sc02", "sc01"))
    fixture = _loaded(root).identity
    assert fixture.cer_valid and fixture.speech and fixture.repeated_for_load
    assert "cer_synthetic_speech" in fixture.purposes and "processing_load" in fixture.purposes
    assert fixture.der_quality_evidence is False


@pytest.mark.parametrize(
    ("change", "code"),
    [
        (
            lambda r: (r / "reference.txt").write_text("改ざん\n", "utf-8"),
            "sha256_mismatch:reference.txt",
        ),
        (lambda r: (r / "reference.txt").unlink(), "file_missing:reference.txt"),
        (lambda r: (r / "manifest.json").write_text("{", "utf-8"), "json_invalid:manifest.json"),
    ],
)
def test_broken_files_are_refused(tmp_path: Path, change: Callable[[Path], Any], code: str) -> None:
    root = build_fixture(tmp_path / "c")
    change(root)
    validation = validate_fixture(root)
    assert not validation.valid
    assert code in validation.errors
    assert validation.as_dict()["fixture"] is None


def _set(path: str, value: Any) -> Callable[[dict[str, Any]], None]:
    def apply(payload: dict[str, Any]) -> None:
        *parents, leaf = path.split(".")
        target = payload
        for key in parents:
            target = target[key]
        if value is _DELETE:
            del target[leaf]
        else:
            target[leaf] = value

    return apply


_DELETE = object()


@pytest.mark.parametrize(
    ("mutate", "code"),
    [
        (_set("audio.samples", 12345), "wav_sample_count_mismatch"),
        (_set("tier", _DELETE), "manifest_tier_missing"),
        (_set("tier.name", "30min"), "tier_unknown"),
        (_set("tier.maximum_seconds", 130.0), "tier_bounds_mismatch"),
        (_set("schema_version", 2), "manifest_schema_unsupported"),
        (_set("generator.version", "9"), "generator_unknown"),
        (_set("synthesizer.engine", "cloud"), "engine_unknown"),
        (_set("cer_valid", True), "cer_valid_inconsistent"),
        (_set("content.repeated_for_load", True), "repeated_for_load_inconsistent"),
        (_set("content.overlap_count", 5), "content_count_mismatch:overlap_count"),
        (_set("tier.within_range", False), "tier_within_range_inconsistent"),
    ],
)
def test_manifest_inconsistencies_are_refused(
    tmp_path: Path, mutate: Callable[[dict[str, Any]], None], code: str
) -> None:
    validation = validate_fixture(build_fixture(tmp_path / "c", mutate_manifest=mutate))
    assert not validation.valid
    assert code in validation.errors


@pytest.mark.parametrize(
    ("mutate", "code"),
    [
        (_set("turns", [{"start": 0.5, "end": 62.0, "speaker": "S1"}]), "ground_truth_invalid"),
        (
            _set("turns", [{"start": 0.50001, "end": 20.0, "speaker": "S1"}]),
            "ground_truth_off_sample_grid",
        ),
        (
            _set(
                "turns",
                [
                    {"start": 0.5, "end": 20.0, "speaker": "S1"},
                    {"start": 19.0, "end": 21.0, "speaker": "S2"},
                ],
            ),
            "ground_truth_turns_not_exclusive",
        ),
        (_set("total_samples", 1), "ground_truth_sample_count_mismatch"),
        (_set("fixture_id", "other"), "fixture_id_mismatch"),
        (
            _set("overlaps", [{"start": 60.0, "end": 70.0, "speakers": ["S1", "S2"]}]),
            "ground_truth_overlap_outside_timeline",
        ),
    ],
)
def test_ground_truth_outside_the_sample_timeline_is_refused(
    tmp_path: Path, mutate: Callable[[dict[str, Any]], None], code: str
) -> None:
    validation = validate_fixture(build_fixture(tmp_path / "c", mutate_truth=mutate))
    assert code in validation.errors


def test_reference_text_must_match_ground_truth_utterances(tmp_path: Path) -> None:
    root = build_fixture(tmp_path / "c")
    (root / "reference.txt").write_text("一行だけ\n", "utf-8")
    _rehash(root)  # hashes match, content does not
    assert "reference_text_mismatch" in validate_fixture(root).errors


def test_wav_format_and_truncation_are_refused(tmp_path: Path) -> None:
    root = build_fixture(tmp_path / "c")
    _write_wav(root / "corpus.wav", DURATION, channels=2)
    _rehash(root)
    assert "wav_format_unsupported" in validate_fixture(root).errors
    root = build_fixture(tmp_path / "d")
    data = (root / "corpus.wav").read_bytes()
    (root / "corpus.wav").write_bytes(data[:-3200])
    _rehash(root)
    assert "wav_truncated" in validate_fixture(root).errors


def test_out_of_range_tier_is_reported_not_hidden(tmp_path: Path) -> None:
    root = build_fixture(
        tmp_path / "c", tier="10min", mutate_truth=_set("fixture_id", "x")
    )  # 61.5 s in a 10min tier
    manifest = json.loads((root / "manifest.json").read_text("utf-8"))
    assert manifest["tier"]["within_range"] is False
    validation = validate_fixture(root)
    assert "tier_out_of_range" in validation.warnings
    assert "fixture_id_mismatch" in validation.errors  # the id must still name the tier


def test_voice_personas_must_be_distinct(tmp_path: Path) -> None:
    assert voice_persona("Microsoft Haruka Desktop") == voice_persona("Microsoft Haruka")
    root = build_fixture(
        tmp_path / "c",
        engine="windows",
        voices=("Microsoft Haruka Desktop", "Microsoft Haruka", "Microsoft Ichiro"),
    )
    assert "voice_persona_duplicate" in validate_fixture(root).errors


def test_symlinked_input_is_refused(tmp_path: Path) -> None:
    root = build_fixture(tmp_path / "c")
    target = tmp_path / "elsewhere.txt"
    (root / "reference.txt").rename(target)
    try:
        (root / "reference.txt").symlink_to(target)
    except OSError:
        pytest.skip("symlinks unavailable")
    assert "symlink_refused:reference.txt" in validate_fixture(root).errors


# ---------------------------------------------------------------- quality


def test_perfect_hypothesis_matches_existing_evaluator(tmp_path: Path) -> None:
    fixture = _loaded(build_fixture(tmp_path / "c"))
    report = evaluate_hypothesis(fixture, _hypothesis(PERFECT, duration=DURATION))
    diarization = report["diarization"]
    assert report["status"] == "ok"
    assert diarization["diarization_error_rate"] == 0.0
    assert diarization["regions"]["overlap"]["diarization_error_rate"] == 0.0
    assert diarization["speaker_mapping"] == {"H1": "S1", "H2": "S2", "H3": "S3"}
    assert report["acknowledgement"]["retained_ratio"] == 1.0
    assert report["asr"]["cer_status"] == "not_applicable:synthetic_tone"


def test_speaker_label_permutation_is_symmetric(tmp_path: Path) -> None:
    fixture = _loaded(build_fixture(tmp_path / "c"))
    renamed = [(s, e, {"A": "Z", "B": "Y", "C": "X"}[spk]) for s, e, spk in PERFECT]
    first = evaluate_hypothesis(fixture, _hypothesis(PERFECT, duration=DURATION))
    second = evaluate_hypothesis(fixture, _hypothesis(renamed, duration=DURATION))
    assert first["diarization"] == second["diarization"]


def test_confusion_fragmentation_and_timing_agree_with_existing_metrics(tmp_path: Path) -> None:
    root = build_fixture(tmp_path / "c")
    fixture = _loaded(root)
    truth = DiarizationGroundTruth.load(root / "ground_truth.json")
    cases = {
        "confused": [(0.5, 21.0, "A"), (22.0, 60.0, "A")],
        "fragmented": [(0.5, 10.0, "A"), (10.0, 19.5, "D"), *PERFECT[1:]],
        "shifted": [(s + 0.2, e + 0.2, spk) for s, e, spk in PERFECT],
        "fractional_overlap": [(0.5, 19.8, "A"), (19.6, 21.0, "B"), *PERFECT[2:]],
    }
    for name, turns in cases.items():
        payload = _hypothesis(turns, duration=DURATION)
        report = evaluate_hypothesis(fixture, payload)
        expected = evaluate_diarization(truth, segments_from_dict(payload))
        diarization = report["diarization"]
        for key in ("diarization_error_rate", "miss_seconds", "false_alarm_seconds"):
            assert diarization[key] == expected[key], (name, key)
        regions = diarization["regions"]
        total_error = sum(
            regions[r][k]
            for r in ("overlap", "regular")
            for k in ("miss_seconds", "false_alarm_seconds", "speaker_confusion_seconds")
        )
        assert total_error == pytest.approx(
            expected["miss_seconds"]
            + expected["false_alarm_seconds"]
            + expected["speaker_confusion_seconds"],
            abs=1e-5,
        ), name
    fragmented = evaluate_hypothesis(fixture, _hypothesis(cases["fragmented"], duration=DURATION))
    assert fragmented["fragmentation"]["unmapped_hypothesis_speaker_count"] == 1
    assert fragmented["fragmentation"]["hypothesis_speaker_count"] == 4
    shifted = evaluate_hypothesis(fixture, _hypothesis(cases["shifted"], duration=DURATION))
    assert shifted["diarization"]["false_alarm_seconds"] > 0


def test_silence_and_empty_hypothesis(tmp_path: Path) -> None:
    fixture = _loaded(build_fixture(tmp_path / "c"))
    empty = evaluate_hypothesis(fixture, _hypothesis([], duration=DURATION))
    assert empty["diarization"]["diarization_error_rate"] == 1.0
    assert empty["acknowledgement"]["retained_count"] == 0
    in_silence = evaluate_hypothesis(
        fixture, _hypothesis([*PERFECT, (60.5, 61.5, "A")], duration=DURATION, text="")
    )
    assert in_silence["diarization"]["false_alarm_seconds"] == pytest.approx(1.0)
    assert in_silence["asr"]["empty_text_segment_count"] == len(PERFECT) + 1


def test_cer_only_for_speech_covering_the_full_audio(tmp_path: Path) -> None:
    fixture = _loaded(build_fixture(tmp_path / "w", engine="windows"))
    reference = "".join(text for *_rest, text, _ack in UTTERANCES)
    exact = _hypothesis(PERFECT, duration=DURATION, text="")
    for segment, (_spk, _s, _e, text, _a) in zip(exact["segments"], UTTERANCES, strict=True):
        segment["text"] = text
    report = evaluate_hypothesis(fixture, exact)
    assert report["asr"] == {**report["asr"], "cer": 0.0, "cer_status": "measured"}
    wrong = copy.deepcopy(exact)
    wrong["segments"][0]["text"] = "違う"
    expected = character_error_rate(reference, "".join(s["text"] for s in wrong["segments"]))
    assert evaluate_hypothesis(fixture, wrong)["asr"]["cer"] == round(expected, 6)
    unknown = copy.deepcopy(exact)
    del unknown["input"]
    assert evaluate_hypothesis(fixture, unknown)["asr"]["cer_status"] == (
        "unknown:hypothesis_duration_unknown"
    )
    clip = copy.deepcopy(exact)
    clip["input"]["duration"] = 30.0
    refused = evaluate_hypothesis(fixture, clip)
    assert refused["status"] == "refused" and "asr" not in refused and "diarization" not in refused


def test_quality_output_has_no_text_or_display_names(tmp_path: Path) -> None:
    fixture = _loaded(build_fixture(tmp_path / "w", engine="windows"))
    secret_name = "Yamada" + " Hanako"
    payload = _hypothesis(
        [(s, e, secret_name if spk == "A" else spk) for s, e, spk in PERFECT],
        duration=DURATION,
        text="社外秘の発言",
    )
    rendered = json.dumps(evaluate_hypothesis(fixture, payload), ensure_ascii=False)
    assert secret_name not in rendered and "社外秘" not in rendered
    assert UTTERANCES[0][3] not in rendered


# ---------------------------------------------------------------- records and comparison


#: Every required quality setting and environment key is known, so equality is provable.
CONDITIONS: dict[str, Any] = {
    "stage": "asr",
    "model": "large-v3-turbo",
    "revision": "r1",
    "precision": "int8",
    "vad": False,
    "beam_size": 5,
    "word_timestamps": True,
    "timestamps": "segment",
    "backend": "whisper-cpp",
    "device": "cpu",
}
ENVIRONMENT: dict[str, Any] = {
    "os": "Linux",
    "architecture": "x86_64",
    "cpu": "test-cpu",
    "gpu": "not_applicable",
    "runtime": "test-runtime",
    "driver": "not_applicable",
}


def _record(**overrides: Any) -> Any:
    arguments: dict[str, Any] = {
        "source": "test",
        "run_kind": "real",
        "model_state": "warm",
        "status": "ok",
        "fixture": {
            "fixture_digest": "f" * 64,
            "audio_sha256": "a" * 64,
            "audio_seconds": 60.0,
            "binding": "verified",
        },
        "conditions": dict(CONDITIONS),
        "environment": dict(ENVIRONMENT),
        "wall_seconds": 30.0,
        "stage_seconds": {"asr": 20.0, "diarization": 15.0},
        "stage_coverage": "complete",
        "memory": {"peak_ram_bytes": {"value": 100, "scope": "process tree"}},
    }
    arguments.update(overrides)
    return make_record(**arguments)


def test_invalid_numbers_are_refused_not_aggregated() -> None:
    for value in (float("nan"), -1.0, float("inf"), "fast"):
        record = _record(wall_seconds=value)
        assert not record.valid
        assert "invalid_value:timing.wall_seconds" in record.errors
    unknown_metric = _record(quality={"wer": 0.1})
    assert "quality_metric_unknown:wer" in unknown_metric.errors
    group = group_records([_record(), _record(wall_seconds=float("nan"))])[0]
    summary = group.summary()
    assert summary["counts"]["ok"] == 1 and summary["counts"]["invalid"] == 1
    with pytest.raises(RecordError):
        load_record({"schema": "other"})


def test_aggregation_separates_rtf_stages_memory_and_failures() -> None:
    records = [
        _record(wall_seconds=30.0),
        _record(wall_seconds=60.0),
        _record(wall_seconds=45.0),
        _record(status="failed", wall_seconds=None),
        _record(status="skipped", wall_seconds=None),
        _record(memory={"peak_ram_bytes": {"value": 500, "scope": "launcher only"}}),
    ]
    summary = group_records(records)[0].summary()
    assert summary["counts"] == {"total": 6, "ok": 4, "failed": 1, "skipped": 1, "invalid": 0}
    assert summary["rtf"] == {"n": 4, "median": 0.625, "min": 0.5, "max": 1.0}
    assert summary["speed_factor"]["median"] == 1.666667
    assert summary["stage_sum_seconds"]["median"] == 35.0
    assert summary["parallel_overlap_seconds"] == "unknown"  # not declared parallel
    assert set(summary["memory"]["peak_ram_bytes"]) == {"process tree", "launcher only"}
    parallel = group_records([_record(stages_parallel=True)])[0].summary()
    assert parallel["parallel_overlap_seconds"]["median"] == 5.0


@pytest.mark.parametrize(
    ("candidate", "reason"),
    [
        ({"model_state": "cold"}, "model_state_mismatch"),
        ({"model_state": "reused"}, "cache_reuse_not_inference"),
        ({"reused_stages": ["asr"]}, "cache_reuse_not_inference"),
        ({"run_kind": "synthetic"}, "run_kind_mismatch"),
        (
            {
                "fixture": {
                    "fixture_digest": "e" * 64,
                    "audio_seconds": 60.0,
                    "binding": "verified",
                }
            },
            "fixture_mismatch",
        ),
        (
            {"fixture": {"audio_seconds": 30.0, "binding": "clip"}},
            "fixture_binding_not_verified",
        ),
        (
            {"conditions": {**CONDITIONS, "backend": "faster-whisper", "beam_size": 1}},
            "quality_setting_mismatch:beam_size",
        ),
        ({"environment": {**ENVIRONMENT, "os": "Windows"}}, "environment_mismatch:os"),
        (
            {"status": "failed", "wall_seconds": None, "conditions": {**CONDITIONS, "device": "x"}},
            "no_successful_run",
        ),
    ],
)
def test_incomparable_groups_are_named(candidate: dict[str, Any], reason: str) -> None:
    groups = group_records([_record(), _record(**candidate)])
    assert len(groups) == 2
    assert reason in comparability(groups[0], groups[1])


def test_comparable_device_change_reports_ratio_and_table() -> None:
    records = [
        _record(),
        _record(
            conditions={**_record().payload["conditions"], "device": "vulkan"}, wall_seconds=15.0
        ),
    ]
    report = compare(records)
    assert report["groups"][1]["comparable_with_baseline"] is True
    assert report["groups"][1]["wall_ratio_vs_baseline"] == 0.5
    assert report["table"][1]["comparable"] == "yes"
    ensure_public(report)
    mixed = compare([_record(), _record(run_kind="mock")])
    assert mixed["groups"][1]["comparable_with_baseline"] is False
    assert mixed["groups"][1]["wall_ratio_vs_baseline"] is None


# ---------------------------------------------------------------- adapters


def test_benchmark_run_adapter_binds_full_audio_and_drops_clip_cer(tmp_path: Path) -> None:
    identity = _loaded(build_fixture(tmp_path / "c", engine="windows")).identity
    seconds = identity.audio_seconds
    result = {
        "variant": "x",
        "samples": [{"load_seconds": 2.0, "transcribe_seconds": 10.0, "peak_ram_bytes": None}],
        "target": {"model": "large-v3-turbo", "backend": "whisper-cpp", "device": "vulkan"},
        "character_error_rate": 0.1,
        "word_timestamps": False,
    }
    payload = {
        "schema_version": 3,
        "environment": {"operating_system": "Windows", "device_fingerprint": "secret-ish"},
        "measurements": [
            {"audio_duration_seconds": 30.0, "results": [result]},
            {"audio_duration_seconds": seconds, "results": [result]},
        ],
    }
    assert detect_format(payload) == "utteran-benchmark"
    clip, full = adapt(payload, identity)
    assert clip.payload["fixture"]["binding"] == "clip" and clip.payload["quality"] == {}
    assert full.payload["fixture"]["binding"] == "declared"
    assert full.payload["quality"] == {"cer": 0.1}
    assert full.payload["timing"]["wall_seconds"] == 12.0
    assert full.payload["model_state"] == "cold"
    assert "secret-ish" not in json.dumps([clip.payload, full.payload])


def test_d0_baseline_adapter_keeps_scopes_and_reuse(tmp_path: Path) -> None:
    identity = _loaded(build_fixture(tmp_path / "c")).identity
    payload = {
        "schema": "utteran-d0-baseline/1",
        "synthetic": "stage-process",
        "environment": {"operating_system": "Linux", "architecture": "x86_64"},
        "conditions": {"asr_backend": "synthetic/stage-process", "asr_model": "synthetic"},
        "runs": [
            {
                "run": 1,
                "model_state": "cold-child",
                "wall_seconds": 1.5,
                "audio_seconds": identity.audio_seconds,
                "stage_seconds": {"audio": 0.1, "asr": 0.5, "diarization": "unknown"},
                "reused_stages": ["merge"],
                "memory": {
                    "process_tree_peak_working_set_bytes": 1000,
                    "parent_device_reserved_peak_bytes": "unknown",
                },
            }
        ],
    }
    (record,) = adapt(payload, identity)
    assert record.valid, record.errors
    assert record.payload["run_kind"] == "synthetic"
    assert record.payload["model_state"] == "cold-child"
    assert record.payload["reused_stages"] == ["merge"]
    # The unmeasured stage stays unknown; coverage is not declared, so no stage sum is taken.
    assert record.payload["timing"]["stage_seconds"] == {
        "audio": 0.1,
        "asr": 0.5,
        "diarization": "unknown",
    }
    summary = group_records([record])[0].summary()
    assert summary["stage_sum_seconds"]["n"] == 0
    assert summary["stage_sum_excluded_runs"] == 1
    assert record.payload["memory"]["peak_vram_bytes"]["value"] == "unknown"


def test_xpu_probe_adapter_verifies_audio_digest(tmp_path: Path) -> None:
    identity = _loaded(build_fixture(tmp_path / "c")).identity
    base = {
        "schema": "utteran.research.xpu_diarization_probe/1",
        "device": "xpu:0",
        "model": "pyannote/speaker-diarization-community-1@rev1",
        "audio_seconds": identity.audio_seconds,
        "audio_sha256_prefix": identity.audio_sha256[:16],
        "results": [
            {
                "config": {"segmentation_batch": 1, "embedding_batch": 8, "precision": "fp32"},
                "status": "ok",
                "runs": [
                    {
                        "kind": "cold",
                        "wall_seconds": 4.0,
                        "stages": {},
                        "memory": {},
                        "error": None,
                    },
                    {
                        "kind": "warmup",
                        "wall_seconds": 3.0,
                        "stages": {},
                        "memory": {},
                        "error": None,
                    },
                    {
                        "kind": "timed",
                        "wall_seconds": 2.0,
                        "stages": {},
                        "memory": {},
                        "error": None,
                    },
                ],
                "quality": {"der_vs_reference": 0.2},
            }
        ],
    }
    cold, warmup, timed = adapt(base, identity)
    assert cold.payload["fixture"]["binding"] == "verified"
    assert warmup.payload["status"] == "skipped"
    assert timed.payload["model_state"] == "warm"
    assert timed.payload["quality"] == {"der_pyannote": 0.2}
    assert timed.payload["conditions"]["revision"] == "rev1"
    other = {**base, "audio_sha256_prefix": "0" * 16}
    assert {r.payload["fixture"]["binding"] for r in adapt(other, identity)} == {"mismatch"}


def test_crossvendor_report_adapter_and_native_records(tmp_path: Path) -> None:
    identity = _loaded(build_fixture(tmp_path / "c")).identity
    payload = {
        "environment": {"machine": "x86_64", "python": "3.12"},
        "fixture": "fictional",
        "runs": {
            "fp32_num3": {
                "runtime": {
                    "load_seconds": 1.0,
                    "inference_seconds": 3.0,
                    "audio_seconds": identity.audio_seconds,
                    "peak_rss_mib": 10.0,
                    "provider": "cpu",
                    "num_threads": 4,
                },
                "overlap_aware": {"der": 0.3},
                "utteran_exclusive_evaluator": {"diarization_error_rate": 0.25},
            }
        },
    }
    (record,) = adapt(payload, identity, "crossvendor-poc")
    assert record.payload["quality"] == {"der": 0.25, "der_overlap_aware": 0.3}
    assert record.payload["timing"]["wall_seconds"] == 4.0
    native = adapt({"records": [record.payload]}, None)
    assert native[0].payload == record.payload
    with pytest.raises(RecordError):
        detect_format({"something": 1})


# ---------------------------------------------------------------- privacy and CLI


@pytest.mark.parametrize(
    "value",
    [
        "/" + "home/someone/rec.wav",
        "C:" + "\\Users\\someone\\rec.wav",
        "123e4567-e89b-12d3-a456-" + "426614174000",
        "hf_" + "A1b2C3d4E5f6G7h8",
        "someone" + "@" + "corp.invalid",
        "長" * 200,
    ],
)
def test_public_check_refuses_private_values(value: str) -> None:
    with pytest.raises(PrivateValueError):
        ensure_public({"nested": [{"value": value}]})


def test_cli_end_to_end_outputs_are_public_and_never_overwrite(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = build_fixture(tmp_path / "corpus", engine="windows")
    hypothesis = tmp_path / "hyp.json"
    hypothesis.write_text(json.dumps(_hypothesis(PERFECT, duration=DURATION)), "utf-8")
    validated = tmp_path / "validate.json"
    assert main(["validate", "--fixture", str(root), "--json", str(validated)]) == 0
    quality = tmp_path / "quality.json"
    assert (
        main(
            [
                "quality",
                "--fixture",
                str(root),
                "--hypothesis",
                str(hypothesis),
                "--json",
                str(quality),
            ]
        )
        == 0
    )
    records_path = tmp_path / "records.json"
    records_path.write_text(
        json.dumps({"records": [_record().payload, _record(model_state="cold").payload]}), "utf-8"
    )
    out = tmp_path / "compare.json"
    csv_path, md_path = tmp_path / "compare.csv", tmp_path / "compare.md"
    code = main(
        [
            "compare",
            "--records",
            str(records_path),
            "--json",
            str(out),
            "--csv",
            str(csv_path),
            "--markdown",
            str(md_path),
        ]
    )
    assert code == 1  # cold vs warm is not a performance comparison
    assert "model_state_mismatch" in md_path.read_text("utf-8")
    for path in (validated, quality, out, csv_path, md_path):
        text = path.read_text("utf-8")
        assert str(tmp_path) not in text and str(root) not in text
        assert UTTERANCES[0][3] not in text
    assert main(["validate", "--fixture", str(root), "--json", str(validated)]) == 2
    assert "output_exists" in capsys.readouterr().err
    broken = build_fixture(tmp_path / "broken")
    (broken / "corpus.wav").write_bytes(b"RIFF")
    assert main(["validate", "--fixture", str(broken)]) == 1
    assert main(["quality", "--fixture", str(broken), "--hypothesis", str(hypothesis)]) == 2
    err = capsys.readouterr().err
    assert str(tmp_path) not in err


def test_run_schema_marker_is_stable() -> None:
    assert RUN_SCHEMA == "utteran.research.benchmark_evaluation.run/1"


def test_mock_baseline_is_not_reported_as_a_comparison(tmp_path: Path) -> None:
    other = {**CONDITIONS, "backend": "x"}
    report = compare([_record(run_kind="mock"), _record(run_kind="mock", conditions=other)])
    baseline = report["groups"][report["baseline_group"]]
    assert baseline["comparable_with_baseline"] is False
    assert baseline["not_comparable_reasons"] == ["not_real_inference:mock"]
    records_path = tmp_path / "mock.json"
    records_path.write_text(json.dumps({"records": [_record(run_kind="mock").payload]}), "utf-8")
    assert main(["compare", "--records", str(records_path)]) == 1


# ---------------------------------------------------------------- owner review P1 (#141)


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"reused_stages": ["asr"]}, "cache_reuse_not_inference"),
        ({"model_state": "reused"}, "cache_reuse_not_inference"),
        ({"model_state": "unknown"}, "model_state_unknown"),
        ({"conditions": {**CONDITIONS, "revision": "unknown"}}, "quality_setting_unknown:revision"),
        ({"conditions": {**CONDITIONS, "vad": None}}, "quality_setting_unknown:vad"),
        ({"environment": {**ENVIRONMENT, "gpu": "unknown"}}, "environment_unknown:gpu"),
        ({"environment": {**ENVIRONMENT, "runtime": None}}, "environment_unknown:runtime"),
    ],
)
def test_same_unproven_condition_on_both_sides_is_not_comparable(
    change: dict[str, Any], reason: str
) -> None:
    # Both groups carry the same reuse/unknown value and differ only in the measured device.
    device = {**change.get("conditions", CONDITIONS), "device": "vulkan"}
    groups = group_records([_record(**change), _record(**{**change, "conditions": device})])
    assert len(groups) == 2
    assert reason in comparability(groups[0], groups[1])
    report = compare([*groups[0].records, *groups[1].records])
    assert report["groups"][0]["comparable_with_baseline"] is False
    assert all(group["wall_ratio_vs_baseline"] is None for group in report["groups"])


def test_not_applicable_is_known_and_settings_digest_is_compared_when_present() -> None:
    diarization = {
        **CONDITIONS,
        "stage": "diarization",
        "vad": "not_applicable",
        "beam_size": "not_applicable",
        "word_timestamps": "not_applicable",
        "timestamps": "not_applicable",
    }
    report = compare(
        [
            _record(conditions=diarization),
            _record(conditions={**diarization, "device": "xpu"}, wall_seconds=15.0),
        ]
    )
    assert report["groups"][1]["comparable_with_baseline"] is True
    assert report["groups"][1]["wall_ratio_vs_baseline"] == 0.5
    one_sided = group_records(
        [
            _record(),
            _record(conditions={**CONDITIONS, "device": "xpu", "settings_digest": "abc"}),
        ]
    )
    assert "quality_setting_unknown:settings_digest" in comparability(*one_sided)


def test_partial_stage_times_are_never_summed_as_the_total() -> None:
    partial = _record(
        stage_seconds={"asr": 20.0, "diarization": "unknown"},
        stage_coverage="partial",
        stages_parallel=True,
    )
    undeclared = _record(stage_seconds={"asr": 20.0, "diarization": 15.0}, stage_coverage="unknown")
    summary = group_records([partial, undeclared])[0].summary()
    assert summary["stage_sum_seconds"]["n"] == 0
    assert summary["stage_sum_excluded_runs"] == 2
    assert summary["parallel_overlap_seconds"] == "unknown"
    assert summary["stage_seconds"]["asr"]["n"] == 2
    assert summary["stage_seconds"]["diarization"]["n"] == 1
    inconsistent = _record(stage_seconds={"asr": 20.0, "diarization": "unknown"})
    assert "stage_coverage_inconsistent" in inconsistent.errors
    assert "invalid_value:timing.stage_coverage" in _record(stage_coverage="most").errors


def test_diarization_adapters_mark_decoder_settings_not_applicable(tmp_path: Path) -> None:
    identity = _loaded(build_fixture(tmp_path / "c")).identity
    payload = {
        "environment": {"machine": "x86_64"},
        "runs": {
            "fp32": {
                "runtime": {
                    "load_seconds": 1.0,
                    "inference_seconds": 3.0,
                    "audio_seconds": identity.audio_seconds,
                    "provider": "cpu",
                },
                "utteran_exclusive_evaluator": {"diarization_error_rate": 0.25},
            }
        },
    }
    (record,) = adapt(payload, identity, "crossvendor-poc")
    conditions = record.payload["conditions"]
    assert {conditions[k] for k in ("vad", "beam_size", "word_timestamps", "timestamps")} == {
        "not_applicable"
    }
    # Not enough is known about the environment to prove equality with another run.
    other = adapt(payload, identity, "crossvendor-poc")[0]
    reasons = comparability(*group_records([record]), *group_records([other]))
    assert "environment_unknown:os" in reasons
