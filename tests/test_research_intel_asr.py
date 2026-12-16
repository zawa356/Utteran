"""R-Intel research tools (#14): timing metrics and whisper.cpp JSON parsing.

Pure-Python checks with synthetic data; no model, GPU, OpenVINO or whisper.cpp needed.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import wave
from pathlib import Path
from types import ModuleType

import pytest

TOOLS = Path(__file__).resolve().parents[1] / "tools" / "research" / "intel_asr"
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "benchmark" / "japanese_reference.wav"


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"intel_asr_{name}", TOOLS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


wt = _load("word_timing")
wcpp = _load("run_whisper_cpp")
build = _load("build_whisper_cpp")


def _words(*items: tuple[float, float, str]) -> list:
    return [wt.TimedWord(start, end, text) for start, end, text in items]


def test_fused_japanese_word_is_reported_like_openvino_genai_2026_2() -> None:
    fused = _words(
        (
            0.0,
            25.4,
            "短い会議でも長い会議でも、同じ条件で比較できることが大切です。処理中は他の作業を止めます。",
        )
    )
    metrics = wt.timing_metrics(fused, 25.8)
    assert metrics["fused_word_count"] == 1
    assert metrics["max_characters_per_word"] >= 30
    assert metrics["long_word_count"] == 1


def test_character_level_words_are_granular_and_monotonic() -> None:
    words = _words((0.0, 0.3, "本"), (0.3, 0.5, "日"), (0.5, 0.7, "は"), (0.6, 0.8, "。"))
    metrics = wt.timing_metrics(words, 1.0)
    assert metrics["fused_word_count"] == 0
    assert metrics["mean_characters_per_word"] == 1.0  # punctuation is not counted
    assert metrics["symbol_only_word_count"] == 1
    assert metrics["start_regressions"] == 0
    assert metrics["overlapping_pairs"] == 1


def test_start_regression_and_out_of_range_are_counted() -> None:
    words = _words((1.0, 1.2, "a"), (0.5, 0.7, "b"), (0.8, 3.0, "c"))
    metrics = wt.timing_metrics(words, 2.0)
    assert metrics["start_regressions"] == 1
    assert metrics["out_of_range_count"] == 1


def test_speaker_assignability_counts_words_across_a_change() -> None:
    turns = wt.turns_from(
        [{"start": 0, "end": 2, "speaker": "A"}, {"start": 2, "end": 4, "speaker": "B"}]
    )
    words = _words((0.0, 1.0, "x"), (1.5, 2.5, "y"), (2.5, 3.5, "z"), (5.0, 5.5, "q"))
    result = wt.speaker_assignability(words, turns)
    assert result["straddling_words"] == 1
    assert result["unassigned_words"] == 1
    assert result["speaker_changes"] == 1
    assert result["max_boundary_error_seconds"] == 0.5


def test_pause_metrics_flag_a_word_bridging_a_pause() -> None:
    pauses = [(1.0, 2.0)]
    good = _words((0.0, 1.0, "前"), (2.0, 3.0, "後"))
    bad = _words((0.0, 3.0, "前後"))
    assert wt.pause_metrics(good, pauses)["bridging_words"] == 0
    assert wt.pause_metrics(good, pauses)["mean_edge_error_seconds"] == 0.0
    assert wt.pause_metrics(bad + _words((3.0, 3.1, "x")), pauses)["bridging_words"] == 1


def test_detect_pauses_on_the_committed_fixture() -> None:
    pauses = wt.detect_pauses(FIXTURE)
    # Five sentences and three commas: at least the four inner sentence pauses.
    long_pauses = [p for p in pauses if p[1] - p[0] >= 0.8]
    assert len(long_pauses) >= 4
    with wave.open(str(FIXTURE), "rb") as reader:
        seconds = reader.getnframes() / reader.getframerate()
    assert all(0 <= start < end <= seconds + 0.02 for start, end in pauses)


def test_cer_matches_benchmark_normalization() -> None:
    from utteran.benchmark import character_error_rate

    reference, hypothesis = "本日は、音声認識。", "本日は音声任識"
    assert wt.character_error_rate(reference, hypothesis) == character_error_rate(
        reference, hypothesis
    )


def _token(text: str, t_dtw: int, start_ms: int, end_ms: int, **extra: int) -> dict:
    return {"text": text, "t_dtw": t_dtw, "offsets": {"from": start_ms, "to": end_ms}, **extra}


def test_raw_words_handle_v1_9_dtw_points() -> None:
    data = {
        "transcription": [
            {
                "offsets": {"from": 0, "to": 1000},
                "tokens": [
                    _token("[_BEG_]", -1, 0, 0),
                    _token("本", 10, 0, 300),
                    _token("日", 40, 300, 600),
                ],
            }
        ]
    }
    words = wcpp.raw_words(data)
    assert [(w["start"], w["end"], w["text"]) for w in words] == [
        (0.1, 0.4, "本"),
        (0.4, 0.6, "日"),
    ]
    assert wcpp.json_schema_kind(data) == "dtw-point (v1.9.x)"


def test_raw_words_handle_master_dtw_start_end() -> None:
    data = {
        "transcription": [
            {
                "offsets": {"from": 0, "to": 1000},
                "tokens": [
                    _token("本", 28, 0, 300, t_dtw_start=0),
                    _token("日", 58, 300, 600, t_dtw_start=28),
                ],
            }
        ]
    }
    words = wcpp.raw_words(data)
    assert [(w["start"], w["end"]) for w in words] == [(0.0, 0.28), (0.28, 0.58)]
    assert wcpp.json_schema_kind(data).startswith("dtw-start-end")


def test_stderr_facts_extract_timings_and_fa_dtw_conflict() -> None:
    stderr = "\n".join(
        [
            "whisper_init_with_params_no_state: dtw_token_timestamps is not supported "
            "with flash_attn - disabling",
            "whisper_init_with_params_no_state: flash attn = 1",
            "whisper_print_timings:   encode time =   843.67 ms /     1 runs",
        ]
    )
    facts = wcpp.stderr_facts(stderr)
    assert facts["whisper_timings_seconds"]["encode"] == pytest.approx(0.84367)
    assert any("not supported" in line for line in facts["diagnostic_lines"])


def test_build_plan_is_a_dry_list_of_commands(tmp_path: Path) -> None:
    steps = build.plan(tmp_path, "vulkan", tmp_path / "b", pr3704=True)
    flat = [" ".join(step) for step in steps]
    assert any("pull/3704/head" in step for step in flat)
    assert any("-DGGML_VULKAN=ON" in step for step in flat)
    assert flat[-1].endswith("--target whisper-cli")


def test_normalized_result_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "r.json"
    path.write_text(
        json.dumps(
            {
                "schema": wt.SCHEMA,
                "audio_seconds": 1.0,
                "words": [{"start": 0.0, "end": 0.5, "text": "本"}],
            }
        ),
        encoding="utf-8",
    )
    data = wt.load_result(path)
    assert wt.words_from(data) == [wt.TimedWord(0.0, 0.5, "本")]
    path.write_text(json.dumps({"schema": "other"}), encoding="utf-8")
    with pytest.raises(ValueError):
        wt.load_result(path)
