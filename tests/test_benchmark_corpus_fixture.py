from __future__ import annotations

import hashlib
import json
import sys
import wave
from pathlib import Path

import numpy as np
import pytest

from utteran.benchmark import character_error_rate
from utteran.diarization_quality import DiarizationGroundTruth, evaluate_diarization
from utteran.types import Segment

sys.path.insert(0, str(Path(__file__).parents[1] / "tools"))
import generate_benchmark_corpus_fixture as corpus


def _generate(tmp_path: Path, tiers: list[str], **kwargs: object) -> list[dict[str, object]]:
    return corpus.generate(tiers, "synthetic", tmp_path, **kwargs)  # type: ignore[arg-type]


def test_script_is_fictional_varied_and_well_formed() -> None:
    script = corpus.load_script()

    assert len(script.speakers) == 5
    assert len(script.scenes) >= 10
    texts = [u.text for scene in script.scenes for u in scene.utterances]
    assert len(set(texts)) >= 0.9 * len(texts)
    assert sum(len(text) for text in texts) >= 3000
    assert {len(scene.speakers) for scene in script.scenes} == {3, 4, 5}
    assert all(u.speaker in script.speakers for scene in script.scenes for u in scene.utterances)
    assert any(u.ack for scene in script.scenes for u in scene.utterances)
    assert any(u.overlap for scene in script.scenes for u in scene.utterances)


def test_short_tier_ground_truth_matches_audio_and_existing_evaluators(tmp_path: Path) -> None:
    (manifest,) = _generate(tmp_path, ["short"], max_speakers=3)
    directory = tmp_path / "short-synthetic"
    with wave.open(str(directory / "corpus.wav"), "rb") as audio:
        assert (audio.getframerate(), audio.getnchannels(), audio.getsampwidth()) == (16000, 1, 2)
        frames = audio.getnframes()
    payload = json.loads((directory / "ground_truth.json").read_text(encoding="utf-8"))
    reference = DiarizationGroundTruth.from_dict(payload)

    assert payload["total_samples"] == frames
    assert reference.duration == pytest.approx(frames / 16000)
    assert 60.0 <= reference.duration <= 120.0
    assert len({turn.speaker for turn in reference.turns}) == 3
    assert reference.words and all(word.is_acknowledgement for word in reference.words)
    assert payload["overlaps"]
    for previous, following in zip(reference.turns, reference.turns[1:], strict=False):
        assert previous.end <= following.start

    perfect = [Segment(t.start, t.end, "", speaker=f"H_{t.speaker}") for t in reference.turns]
    metrics = evaluate_diarization(reference, perfect)
    assert metrics["diarization_error_rate"] == 0.0
    assert metrics["acknowledgement_retained_ratio"] == 1.0

    text = (directory / "reference.txt").read_text(encoding="utf-8")
    assert text.splitlines() == [u["text"] for u in payload["utterances"]]
    assert character_error_rate(text, text) == 0.0
    assert manifest["cer_valid"] is False
    assert manifest["content"]["repeated_for_load"] is False  # type: ignore[index]
    files = manifest["files"]
    assert isinstance(files, dict)
    for name, digest in files.items():
        assert hashlib.sha256((directory / name).read_bytes()).hexdigest() == digest


def test_synthetic_generation_is_bit_reproducible_and_seeded(tmp_path: Path) -> None:
    first = _generate(tmp_path / "a", ["10min"])
    second = _generate(tmp_path / "b", ["10min"])
    other_seed = _generate(tmp_path / "c", ["10min"], seed=7)

    assert first[0]["files"] == second[0]["files"]
    assert first[0]["files"] != other_seed[0]["files"]
    tier = first[0]["tier"]
    assert isinstance(tier, dict) and tier["within_range"] is True


def test_long_tier_marks_repetition_for_load() -> None:
    script = corpus.load_script()
    scenes = corpus.eligible_scenes(script, ["S1", "S2", "S3"])
    clips = corpus.synthetic_clips(scenes, ["S1", "S2", "S3"])

    composition = corpus.compose(corpus.TIERS["60min"], scenes, clips, seed=1)

    assert 3600 * 16000 <= composition.audio.size <= 3900 * 16000
    assert len(composition.scene_order) > len(set(composition.scene_order))
    starts = [placement.start for placement in composition.placements]
    assert starts == sorted(starts)


def test_voice_assignment_never_reuses_a_persona() -> None:
    speakers = ["S1", "S2", "S3", "S4", "S5"]
    voices = [
        corpus.Voice("sapi", "Microsoft Haruka Desktop"),
        corpus.Voice("onecore", "Microsoft Haruka"),
        corpus.Voice("onecore", "Microsoft Ayumi"),
        corpus.Voice("onecore", "Microsoft Ichiro"),
    ]

    assigned = corpus.assign_voices(voices, speakers)

    assert sorted(assigned) == ["S1", "S2", "S3"]
    assert {voice.persona for voice in assigned.values()} == {"ayumi", "haruka", "ichiro"}
    with pytest.raises(ValueError, match="3 distinct Japanese voices"):
        corpus.assign_voices(voices[:3], speakers)
    with pytest.raises(ValueError, match="share one voice persona"):
        corpus.assign_voices(
            voices,
            speakers,
            {"S1": "Microsoft Haruka Desktop", "S2": "Microsoft Haruka", "S3": "Microsoft Ayumi"},
        )


def test_windows_path_resamples_and_trims_clips_from_powershell(tmp_path: Path) -> None:
    calls: list[list[str]] = []

    def fake_runner(arguments: list[str]) -> None:
        calls.append(arguments)
        out = Path(arguments[arguments.index("-OutJson") + 1])
        if arguments[1] == "list":
            voices = [
                {"engine": "onecore", "name": name, "gender": "Female"}
                for name in ("Microsoft Ayumi", "Microsoft Haruka", "Microsoft Ichiro")
            ]
            out.write_text(json.dumps({"environment": {"os_version": "test"}, "voices": voices}))
            return
        requests = json.loads(Path(arguments[arguments.index("-Requests") + 1]).read_text("utf-8"))
        clip_dir = Path(arguments[arguments.index("-OutDir") + 1])
        clip_dir.mkdir(parents=True)
        rate = 22050
        tone = (8000 * np.sin(np.arange(rate) * 2 * np.pi * 200 / rate)).astype("<i2")
        padded = np.concatenate([np.zeros(rate // 2, "<i2"), tone, np.zeros(rate // 2, "<i2")])
        for request in requests:
            with wave.open(str(clip_dir / f"{request['id']}.wav"), "wb") as writer:
                writer.setnchannels(1)
                writer.setsampwidth(2)
                writer.setframerate(rate)
                writer.writeframes(padded.tobytes())
        out.write_text("{}")

    (manifest,) = corpus.generate(["short"], "windows", tmp_path, runner=fake_runner)

    assert [call[1] for call in calls] == ["list", "synthesize"]
    speakers = manifest["speakers"]
    assert isinstance(speakers, dict)
    assert {entry["voice"] for entry in speakers.values()} == {
        "Microsoft Ayumi",
        "Microsoft Haruka",
        "Microsoft Ichiro",
    }
    assert manifest["cer_valid"] is True
    payload = json.loads((tmp_path / "short-windows" / "ground_truth.json").read_text("utf-8"))
    first = payload["utterances"][0]
    assert first["end"] - first["start"] == pytest.approx(1.06, abs=0.01)


def test_cli_reports_not_run_without_windows_tts(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(corpus.sys, "platform", "linux")
    assert corpus.main(["--tier", "short"]) == 2
    assert "NOT_RUN" in capsys.readouterr().err


def test_short_tier_is_sc01_once_and_reports_out_of_range(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    tone = corpus.synthetic_clip("短い", 0)
    monkeypatch.setattr(corpus, "synthetic_clip", lambda _text, _index: tone)

    code = corpus.main(["--engine", "synthetic", "--tier", "short", "--output-dir", str(tmp_path)])

    manifest = json.loads((tmp_path / "short-synthetic" / "manifest.json").read_text("utf-8"))
    assert code == 1
    assert "OUT_OF_RANGE: short" in capsys.readouterr().err
    assert manifest["content"]["scene_order"] == ["sc01"]
    assert manifest["tier"]["within_range"] is False
    assert set(manifest["speakers"]) == {"S1", "S2", "S3"}
