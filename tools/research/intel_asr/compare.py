"""Summarize normalized ASR results (see word_timing.py) as one Markdown table.

    uv run python tools/research/intel_asr/compare.py results/*.json \
        --audio tests/fixtures/benchmark/japanese_reference.wav \
        --reference tests/fixtures/benchmark/japanese_reference.txt [--turns turns.json]

``--audio`` enables pause-based timing checks, ``--reference`` CER, and ``--turns``
(a JSON list, or an object with a ``turns`` list, of ``{start, end, speaker}``)
speaker-assignability.  ``--json`` writes every metric for later aggregation.
Run from the repository root: this file imports its sibling ``word_timing``.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import word_timing as wt

COLUMNS = (
    ("label", "run"),
    ("cer", "CER"),
    ("word_count", "words"),
    ("mean_characters_per_word", "chars/word"),
    ("max_characters_per_word", "max chars"),
    ("symbol_only_word_count", "symbol-only"),
    ("fused_word_count", "fused≥30"),
    ("max_word_seconds", "max word s"),
    ("start_regressions", "non-monotonic"),
    ("bridging_words", "bridging pause"),
    ("mean_edge_error_seconds", "pause edge err s"),
    ("straddling_words", "straddling turn"),
    ("load_seconds", "load s"),
    ("transcribe_seconds", "ASR s"),
)


def summarize(
    path: Path,
    *,
    audio: Path | None,
    reference: str | None,
    turns: list[wt.Turn] | None,
    pauses: list[tuple[float, float]] | None = None,
) -> dict[str, Any]:
    data = wt.load_result(path)
    words = wt.words_from(data)
    row: dict[str, Any] = {"label": path.stem, "backend": data.get("backend")}
    row.update(wt.timing_metrics(words, float(data.get("audio_seconds", 0.0))))
    if reference is not None:
        row["cer"] = round(wt.character_error_rate(reference, str(data.get("text", ""))), 4)
    if audio is not None:
        row.update(
            wt.pause_metrics(words, pauses if pauses is not None else wt.detect_pauses(audio))
        )
    if turns is not None:
        assign = wt.speaker_assignability(words, turns)
        row["straddling_words"] = assign["straddling_words"]
        row["speaker_assignability"] = assign
    timing = data.get("timing", {})
    # GenAI: model load (incl. compile) and first generate() are separate.  whisper.cpp:
    # load from whisper_print_timings; ASR = process wall time minus that load.
    if "first_transcribe_seconds" in timing:
        row["load_seconds"] = timing.get("load_seconds")
        row["transcribe_seconds"] = timing["first_transcribe_seconds"]
    elif "wall_seconds" in timing:
        row["load_seconds"] = timing.get("load")
        row["transcribe_seconds"] = round(timing["wall_seconds"] - float(timing.get("load", 0)), 3)
    row["environment"] = data.get("environment", {})
    return row


def markdown(rows: Sequence[dict[str, Any]]) -> str:
    present = [(key, title) for key, title in COLUMNS if any(key in row for row in rows)]
    lines = [
        "| " + " | ".join(title for _, title in present) + " |",
        "|" + "---|" * len(present),
    ]
    for row in rows:
        lines.append("| " + " | ".join(_cell(row.get(key)) for key, _ in present) + " |")
    return "\n".join(lines)


def _cell(value: Any) -> str:
    if value is None:
        return "unknown"
    if isinstance(value, float):
        return f"{value:.3f}".rstrip("0").rstrip(".") if value else "0"
    return str(value)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("results", nargs="+", type=Path)
    parser.add_argument("--audio", type=Path)
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--turns", type=Path)
    parser.add_argument("--json", type=Path, help="also write all metrics here")
    args = parser.parse_args(argv)
    reference = args.reference.read_text(encoding="utf-8") if args.reference else None
    turns = None
    if args.turns:
        raw = json.loads(args.turns.read_text(encoding="utf-8"))
        turns = wt.turns_from(raw["turns"] if isinstance(raw, dict) else raw)
    pauses = wt.detect_pauses(args.audio) if args.audio else None
    rows = [
        summarize(path, audio=args.audio, reference=reference, turns=turns, pauses=pauses)
        for path in args.results
    ]
    print(markdown(rows))
    if args.json:
        args.json.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
