"""Backend-neutral word-timestamp quality metrics for the R-Intel ASR research (#14).

Every runner in this directory writes the same normalized result JSON::

    {
      "schema": "utteran-research-asr-result/1",
      "backend": "openvino-genai" | "whisper.cpp",
      "audio": "...", "audio_seconds": 25.8, "language": "ja",
      "text": "...",
      "words": [{"start": 0.0, "end": 0.3, "text": "本"}, ...],
      "segments": [{"start": 0.0, "end": 5.1, "text": "..."}],
      "timing": {"load_seconds": ..., "transcribe_seconds": ...},
      "environment": {...}
    }

The metrics deliberately use only the standard library so they can run on a
CPU-only machine and in CI.  They describe whether word timings are usable for
word-level speaker assignment; they are not an acceptance gate.
"""

from __future__ import annotations

import array
import json
import math
import statistics
import unicodedata
import wave
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from typing import Any

SCHEMA = "utteran-research-asr-result/1"
# Same threshold as utteran.asr.openvino_genai.DEGRADED_WORD_CHARACTER_THRESHOLD.
FUSED_WORD_CHARACTERS = 30
# Same bound as the whisper.cpp backend's max_word_duration_seconds default.
LONG_WORD_SECONDS = 3.0
# A speaker change inside a word counts only when each side holds this share of it.
STRADDLE_MIN_SHARE = 0.2


@dataclass(frozen=True)
class TimedWord:
    start: float
    end: float
    text: str


@dataclass(frozen=True)
class Turn:
    start: float
    end: float
    speaker: str


def load_result(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema") != SCHEMA:
        raise ValueError(f"{path}: schema is not {SCHEMA}")
    return data


def words_from(data: Mapping[str, Any]) -> list[TimedWord]:
    return [
        TimedWord(float(item["start"]), float(item["end"]), str(item["text"]))
        for item in data.get("words", [])
    ]


def turns_from(items: Iterable[Mapping[str, Any]]) -> list[Turn]:
    return [Turn(float(i["start"]), float(i["end"]), str(i["speaker"])) for i in items]


def visible_length(text: str) -> int:
    """Characters that a reader sees: whitespace and punctuation are not counted."""
    normalized = unicodedata.normalize("NFKC", text)
    return sum(
        1
        for character in normalized
        if not character.isspace() and not unicodedata.category(character).startswith("P")
    )


def timing_metrics(words: Sequence[TimedWord], audio_seconds: float) -> dict[str, Any]:
    """Granularity, monotonicity and range checks for one transcript's words."""
    lengths = [visible_length(word.text) for word in words]
    visible = [n for n in lengths if n]
    durations = [word.end - word.start for word in words]
    starts_back = sum(1 for a, b in pairwise(words) if b.start < a.start)
    overlaps = sum(1 for a, b in pairwise(words) if b.start < a.end - 1e-6)
    boundaries = sorted({round(w.start, 3) for w in words} | {round(w.end, 3) for w in words})
    spacing = [b - a for a, b in pairwise(boundaries)]
    covered = sum(max(0.0, d) for d in durations)
    return {
        "word_count": len(words),
        "visible_characters": sum(lengths),
        # Words with no visible character (" ", "。") are counted separately, not averaged.
        "symbol_only_word_count": sum(1 for n in lengths if n == 0),
        "mean_characters_per_word": round(statistics.fmean(visible), 3) if visible else 0.0,
        "max_characters_per_word": max(lengths, default=0),
        "fused_word_count": sum(1 for n in lengths if n >= FUSED_WORD_CHARACTERS),
        "max_word_seconds": round(max(durations, default=0.0), 3),
        "p95_word_seconds": round(_percentile(durations, 0.95), 3),
        "long_word_count": sum(1 for d in durations if d > LONG_WORD_SECONDS),
        "non_positive_duration_count": sum(1 for d in durations if d <= 0),
        "start_regressions": starts_back,
        "overlapping_pairs": overlaps,
        "out_of_range_count": sum(
            1 for w in words if w.start < -1e-6 or w.end > audio_seconds + 0.05
        ),
        "max_boundary_spacing_seconds": round(max(spacing, default=audio_seconds), 3),
        "word_coverage_ratio": round(covered / audio_seconds, 3) if audio_seconds else 0.0,
    }


def speaker_assignability(words: Sequence[TimedWord], turns: Sequence[Turn]) -> dict[str, Any]:
    """How many words can be given exactly one speaker from a reference timeline.

    ``straddling`` words contain a speaker change (each side >= 20 % of the word),
    so word-level assignment must split or mislabel them.  ``boundary_error`` is the
    distance from each reference speaker change to the nearest word boundary: the best
    achievable boundary placement when speakers are assigned per word.
    """
    straddling = 0
    unassigned = 0
    for word in words:
        duration = max(word.end - word.start, 1e-6)
        shares: dict[str, float] = {}
        for turn in turns:
            overlap = min(word.end, turn.end) - max(word.start, turn.start)
            if overlap > 0:
                shares[turn.speaker] = shares.get(turn.speaker, 0.0) + overlap / duration
        if not shares:
            unassigned += 1
        elif sum(1 for share in shares.values() if share >= STRADDLE_MIN_SHARE) > 1:
            straddling += 1
    # A change is the (possibly empty) interval between two turns of different speakers;
    # a word edge anywhere inside it places the boundary exactly.
    changes = [
        (min(a.end, b.start), max(a.end, b.start))
        for a, b in pairwise(turns)
        if a.speaker != b.speaker
    ]
    edges = sorted({w.start for w in words} | {w.end for w in words})
    finite = [
        min(_distance_to_interval(edge, low, high) for edge in edges)
        for low, high in changes
        if edges
    ]
    return {
        "word_count": len(words),
        "straddling_words": straddling,
        "unassigned_words": unassigned,
        "assignable_ratio": round((len(words) - straddling - unassigned) / len(words), 3)
        if words
        else 0.0,
        "speaker_changes": len(changes),
        "mean_boundary_error_seconds": round(statistics.fmean(finite), 3) if finite else None,
        "max_boundary_error_seconds": round(max(finite), 3) if finite else None,
    }


def normalize_for_cer(value: str) -> str:
    """Same normalization as utteran.benchmark.normalize_accuracy_text."""
    value = unicodedata.normalize("NFKC", value).casefold()
    return "".join(character for character in value if character.isalnum())


def character_error_rate(reference: str, hypothesis: str) -> float:
    expected, actual = normalize_for_cer(reference), normalize_for_cer(hypothesis)
    if not expected:
        raise ValueError("reference text is empty")
    previous = list(range(len(actual) + 1))
    for row, left in enumerate(expected, 1):
        current = [row]
        for column, right in enumerate(actual, 1):
            current.append(
                min(current[-1] + 1, previous[column] + 1, previous[column - 1] + (left != right))
            )
        previous = current
    return previous[-1] / len(expected)


def detect_pauses(
    path: Path, *, threshold_db: float = -35.0, min_gap_seconds: float = 0.25
) -> list[tuple[float, float]]:
    """Silent intervals of a 16-bit mono WAV, relative to its loudest 20 ms frame.

    For a clean synthetic reading these are sentence and comma pauses: a reference that
    needs no hand labels.  Word timings should not cover them, and word edges should sit
    on their borders.
    """
    with wave.open(str(path), "rb") as reader:
        if reader.getnchannels() != 1 or reader.getsampwidth() != 2:
            raise ValueError("expected 16-bit mono WAV")
        rate = reader.getframerate()
        samples = array.array("h", reader.readframes(reader.getnframes()))
    frame = rate // 50
    levels = [
        math.sqrt(sum(value * value for value in samples[i : i + frame]) / frame)
        for i in range(0, len(samples) - frame + 1, frame)
    ]
    if not levels:
        return []
    threshold = max(levels) * 10 ** (threshold_db / 20)
    step = frame / rate
    gaps: list[tuple[float, float]] = []
    begin: int | None = None
    for index, level in enumerate([*levels, float("inf")]):
        if level < threshold:
            begin = index if begin is None else begin
            continue
        if begin is not None and (index - begin) * step >= min_gap_seconds:
            gaps.append((round(begin * step, 3), round(min(index, len(levels)) * step, 3)))
        begin = None
    return gaps


def pause_metrics(
    words: Sequence[TimedWord], pauses: Sequence[tuple[float, float]], *, tolerance: float = 0.1
) -> dict[str, Any]:
    """Compare word timings with known pauses (see detect_pauses).

    ``bridging_words`` span a whole inner pause: with a speaker change at that pause such
    a word cannot be assigned to one speaker.  ``intrusion_seconds`` is word time inside
    pauses beyond ``tolerance`` at each border.  ``edge_error`` is the distance from each
    inner pause border to the nearest word edge of the matching side.
    """
    spoken = [w for w in words if visible_length(w.text) > 0]
    inner = [(a, b) for a, b in pauses if spoken and a > spoken[0].start and b < spoken[-1].end]
    bridging = sum(
        1 for w in spoken for a, b in inner if w.start < a - tolerance and w.end > b + tolerance
    )
    intrusion = 0.0
    for a, b in inner:
        low, high = a + tolerance, b - tolerance
        if high <= low:
            continue
        for w in spoken:
            intrusion += max(0.0, min(w.end, high) - max(w.start, low))
    ends = [w.end for w in spoken]
    starts = [w.start for w in spoken]
    errors = [
        error
        for a, b in inner
        for error in (
            min((abs(edge - a) for edge in ends), default=float("inf")),
            min((abs(edge - b) for edge in starts), default=float("inf")),
        )
        if error != float("inf")
    ]
    return {
        "inner_pauses": len(inner),
        "bridging_words": bridging,
        "intrusion_seconds": round(intrusion, 3),
        "mean_edge_error_seconds": round(statistics.fmean(errors), 3) if errors else None,
        "max_edge_error_seconds": round(max(errors), 3) if errors else None,
    }


def _distance_to_interval(value: float, low: float, high: float) -> float:
    if value < low:
        return low - value
    if value > high:
        return value - high
    return 0.0


def _percentile(values: Sequence[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(fraction * (len(ordered) - 1))))
    return ordered[index]
