"""Tests for the R-Intel research tools (#14). No model, GPU or OpenVINO needed."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

_TOOLS = Path(__file__).parents[1] / "tools" / "research" / "intel_asr"


def _load(name: str) -> ModuleType:
    module_name = f"_research_intel_asr_{name}"
    spec = importlib.util.spec_from_file_location(module_name, _TOOLS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses resolve their module by name
    spec.loader.exec_module(module)
    return module


_metrics = _load("timestamp_metrics")
_probe = _load("whisper_cpp_probe")
TimedWord = _metrics.TimedWord
Turn = _metrics.Turn
alternating_turns = _metrics.alternating_turns
boundary_metrics = _metrics.boundary_metrics
word_metrics = _metrics.word_metrics
build_command = _probe.build_command
parse_timings = _probe.parse_timings
words_from_full_json = _probe.words_from_full_json


def _chars(text: str, start: float, step: float) -> list[Any]:
    return [
        TimedWord(start + index * step, start + (index + 1) * step, character)
        for index, character in enumerate(text)
    ]


def test_fused_japanese_word_is_reported_as_unassignable() -> None:
    fused = [TimedWord(0.0, 25.0, "本日は音声認識の速度と精度を確認します。")]
    metrics = word_metrics(fused)

    assert metrics["word_count"] == 1
    assert metrics["chars_per_word_max"] == 19
    assert metrics["long_words"] == 1
    assert boundary_metrics(fused, alternating_turns(25.0, 1.5))["straddle_ratio"] == 1.0


def test_character_level_words_are_fine_grained_and_monotonic() -> None:
    words = [*_chars("本日は音声", 0.0, 0.2), TimedWord(1.0, 1.0, "。")]
    metrics = word_metrics(words)

    assert metrics["word_count"] == 5  # punctuation-only items are not words
    assert metrics["chars_per_word_mean"] == 1.0
    assert metrics["long_words"] == 0
    assert metrics["monotonic"] is True


def test_ordering_defects_are_counted() -> None:
    words = [TimedWord(1.0, 1.2, "a"), TimedWord(0.5, 0.9, "b"), TimedWord(2.0, 1.5, "c")]
    metrics = word_metrics(words)

    assert metrics["start_non_monotonic"] == 1
    assert metrics["inverted_words"] == 1
    assert metrics["monotonic"] is False


def test_boundary_metrics_ignore_same_speaker_continuations() -> None:
    turns = [Turn(0.0, 1.0, "A"), Turn(1.0, 2.0, "A"), Turn(2.0, 3.0, "B")]
    words = [TimedWord(0.8, 1.2, "x"), TimedWord(1.9, 2.1, "y")]

    assert boundary_metrics(words, turns) == {
        "speaker_changes": 1,
        "words_straddling_change": 1,
        "straddle_ratio": 0.5,
    }


def test_alternating_turns_cover_duration() -> None:
    turns = alternating_turns(4.0, 1.5)

    assert [(turn.start, turn.end, turn.speaker) for turn in turns] == [
        (0.0, 1.5, "A"),
        (1.5, 3.0, "B"),
        (3.0, 4.0, "A"),
    ]


@pytest.mark.parametrize(
    ("mode", "has_dtw", "has_no_fa"),
    [("fa", False, False), ("nofa", False, True), ("dtw", True, True), ("dtw_fa", True, False)],
)
def test_probe_modes_match_flag_contract(mode: str, has_dtw: bool, has_no_fa: bool) -> None:
    command = build_command(
        Path("whisper-cli"),
        Path("ggml-base.bin"),
        Path("a.wav"),
        Path("out"),
        mode=mode,
        dtw_preset="base",
        language="ja",
        threads=4,
    )

    assert ("--dtw" in command) is has_dtw
    assert ("--no-flash-attn" in command) is has_no_fa
    assert "-ojf" in command


def test_dtw_mode_requires_preset() -> None:
    with pytest.raises(ValueError):
        build_command(
            Path("c"),
            Path("m"),
            Path("a"),
            Path("o"),
            mode="dtw",
            dtw_preset=None,
            language="ja",
            threads=1,
        )


def test_parse_timings_reads_whisper_print_timings() -> None:
    stderr = (
        "whisper_print_timings:     load time =    71.00 ms\n"
        "whisper_print_timings:   encode time =   881.27 ms\n"
        "whisper_print_timings:    total time =  3164.20 ms\n"
    )

    assert parse_timings(stderr) == {"load_ms": 71.0, "encode_ms": 881.27, "total_ms": 3164.2}


def test_dtw_only_words_ignore_token_offsets() -> None:
    data = {
        "transcription": [
            {
                "offsets": {"from": 0, "to": 1000},
                "tokens": [
                    {"text": " a", "t_dtw": 50, "offsets": {"from": 0, "to": 100}, "p": 0.9},
                    {"text": " b", "t_dtw": 80, "offsets": {"from": 100, "to": 200}, "p": 0.9},
                ],
            }
        ]
    }

    product = words_from_full_json(data, dtw_only=False)
    dtw_only = words_from_full_json(data, dtw_only=True)

    assert [word["start"] for word in product] == pytest.approx([0.0, 0.1])
    assert [word["start"] for word in dtw_only] == pytest.approx([0.5, 0.8])
