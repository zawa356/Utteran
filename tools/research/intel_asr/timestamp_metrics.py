"""Content-free word-timestamp quality metrics for the R-Intel research (#14).

Research-only: not imported by the product. Inputs are probe result JSON files written by
``whisper_cpp_probe.py`` / ``genai_probe.py`` (``{"words": [{"start", "end", "text"}...]}``).
Only counts, lengths and times are reported; recognized text is never printed, so this summary
is the only output meant for sharing (the probe JSON files themselves stay local). A result is
used only when it says ``"valid": true``; anything else is listed without metrics and the command
exits non-zero. When switching to another fixture (e.g. #13), change ``--reference`` / ``--turns``
together with the audio: never compare against the reference or turns of a different fixture.
"""

from __future__ import annotations

import argparse
import json
import statistics
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from typing import Any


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


def _visible_length(text: str) -> int:
    """Characters that are neither whitespace nor punctuation (NFKC)."""
    normalized = unicodedata.normalize("NFKC", text)
    return sum(
        1
        for character in normalized
        if not character.isspace() and not unicodedata.category(character).startswith("P")
    )


def words_from_json(items: Sequence[Mapping[str, Any]]) -> list[TimedWord]:
    return [
        TimedWord(float(item["start"]), float(item["end"]), str(item.get("text", "")))
        for item in items
    ]


def turns_from_json(items: Sequence[Mapping[str, Any]]) -> list[Turn]:
    return [Turn(float(item["start"]), float(item["end"]), str(item["speaker"])) for item in items]


def word_metrics(
    words: Sequence[TimedWord], *, long_word_seconds: float = 2.0, long_word_chars: int = 8
) -> dict[str, Any]:
    """Granularity and ordering metrics that decide word-level speaker assignability."""
    lengths = [_visible_length(word.text) for word in words]
    content = [(word, length) for word, length in zip(words, lengths, strict=True) if length > 0]
    durations = [max(0.0, word.end - word.start) for word, _ in content]
    starts_backwards = sum(
        1 for previous, current in pairwise(words) if current.start < previous.start
    )
    overlaps = sum(
        1 for previous, current in pairwise(words) if current.start < previous.end - 1e-6
    )
    inverted = sum(1 for word in words if word.end < word.start)
    zero_length = sum(1 for word, _ in content if word.end - word.start <= 1e-6)
    return {
        "word_count": len(content),
        "chars_total": sum(length for _, length in content),
        "chars_per_word_mean": round(statistics.fmean(length for _, length in content), 3)
        if content
        else None,
        "chars_per_word_max": max((length for _, length in content), default=None),
        "duration_mean_s": round(statistics.fmean(durations), 3) if durations else None,
        "duration_max_s": round(max(durations), 3) if durations else None,
        "long_words": sum(
            1
            for (_, length), duration in zip(content, durations, strict=True)
            if duration > long_word_seconds or length > long_word_chars
        ),
        "zero_length_words": zero_length,
        "start_non_monotonic": starts_backwards,
        "overlapping_neighbours": overlaps,
        "inverted_words": inverted,
        "monotonic": starts_backwards == 0 and inverted == 0,
    }


def boundary_metrics(words: Sequence[TimedWord], turns: Sequence[Turn]) -> dict[str, Any]:
    """How many words straddle a speaker change, i.e. cannot be given one speaker."""
    changes = sorted(
        {turn.start for previous, turn in pairwise(turns) if turn.speaker != previous.speaker}
    )
    content = [word for word in words if _visible_length(word.text) > 0]
    straddling = sum(
        1 for word in content if any(word.start < change < word.end for change in changes)
    )
    return {
        "speaker_changes": len(changes),
        "words_straddling_change": straddling,
        "straddle_ratio": round(straddling / len(content), 4) if content else None,
    }


def alternating_turns(duration: float, every: float) -> list[Turn]:
    """Synthetic A/B speaker changes every ``every`` seconds (a granularity proxy, not DER)."""
    turns: list[Turn] = []
    start = 0.0
    index = 0
    while start < duration:
        turns.append(Turn(start, min(duration, start + every), "AB"[index % 2]))
        start += every
        index += 1
    return turns


def summarize(
    result: Mapping[str, Any],
    turns: Sequence[Turn] | None = None,
    reference: str | None = None,
) -> dict[str, Any]:
    summary: dict[str, Any] = {
        key: result.get(key)
        for key in ("engine", "engine_version", "label", "model", "variant", "language")
    }
    summary["execution_evidence"] = result.get("execution_evidence") or {
        "device_executed": result.get("device_executed", "unknown")
    }
    summary["valid"] = result.get("valid") is True
    if not summary["valid"]:
        # A failed or unvalidated run never contributes CER, speed or timestamp quality.
        summary["problems"] = result.get("problems") or ["not_validated"]
        return summary
    words = words_from_json(result.get("words", []))
    summary.update({key: result.get(key) for key in ("load_s", "infer_s", "rtf", "peak_rss_mb")})
    if reference is not None:
        from utteran.benchmark import character_error_rate

        summary["cer"] = round(character_error_rate(reference, str(result.get("text", ""))), 4)
    summary.update(word_metrics(words))
    if turns:
        summary.update(boundary_metrics(words, turns))
    return summary


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", nargs="+", type=Path, help="probe result JSON files")
    parser.add_argument("--turns", type=Path, help="JSON with a 'turns' list (speaker timeline)")
    parser.add_argument(
        "--alternate-every",
        type=float,
        help="use synthetic A/B turns of this length when --turns is not given",
    )
    parser.add_argument("--reference", type=Path, help="reference transcript for CER")
    args = parser.parse_args(argv)
    turns = None
    if args.turns is not None:
        turns = turns_from_json(json.loads(args.turns.read_text(encoding="utf-8"))["turns"])
    reference = args.reference.read_text(encoding="utf-8") if args.reference else None
    rows = []
    for path in args.results:
        result = json.loads(path.read_text(encoding="utf-8"))
        result_turns = turns
        if result_turns is None and args.alternate_every:
            duration = float(result.get("audio_s") or 0.0)
            result_turns = alternating_turns(duration, args.alternate_every)
        rows.append({"file": path.name, **summarize(result, result_turns, reference)})
    print(json.dumps(rows, ensure_ascii=False, indent=2))
    return 0 if all(row["valid"] for row in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
