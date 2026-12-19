"""Overlap-aware DER for R-DIA (Utteran's evaluator scores exclusive timelines only).

Standard multi-label DER without collar: per elementary region with ``R`` reference and
``H`` hypothesis speakers and ``C`` correctly mapped pairs, miss = max(0, R-H),
false alarm = max(0, H-R), confusion = min(R, H) - C, all weighted by region length and
normalized by total reference speaker time. The speaker mapping is the one-to-one assignment
that maximizes overlapped time (Utteran's evaluator: exact <= 8 speakers, greedy above).
"""

from __future__ import annotations

from itertools import pairwise
from typing import Any

from utteran.diarization_quality import _optimal_speaker_mapping  # research reuse
from utteran.types import SpeakerTurn


def _active(turns: list[SpeakerTurn], mid: float) -> set[str]:
    return {turn.speaker for turn in turns if turn.start <= mid < turn.end}


def _best_mapping(reference: list[SpeakerTurn], hypothesis: list[SpeakerTurn]) -> dict[str, str]:
    # Reuse Utteran's evaluator mapping: exact search up to 8 speakers, greedy above, so an
    # over-segmented hypothesis cannot blow up factorially.
    return _optimal_speaker_mapping(tuple(reference), hypothesis)


def overlap_der(
    reference: list[SpeakerTurn], hypothesis: list[SpeakerTurn], duration: float
) -> dict[str, Any]:
    mapping = _best_mapping(reference, hypothesis)
    edges = sorted(
        {0.0, duration}
        | {edge for turn in [*reference, *hypothesis] for edge in (turn.start, turn.end)}
    )
    total = miss = false_alarm = confusion = 0.0
    overlap_ref = overlap_hit = overlap_hyp = 0.0
    for start, end in pairwise(edges):
        length = end - start
        mid = (start + end) / 2
        ref = _active(reference, mid)
        hyp = _active(hypothesis, mid)
        mapped = {mapping.get(label, f"?{label}") for label in hyp}
        correct = len(ref & mapped)
        total += len(ref) * length
        miss += max(0, len(ref) - len(hyp)) * length
        false_alarm += max(0, len(hyp) - len(ref)) * length
        confusion += (min(len(ref), len(hyp)) - correct) * length
        if len(ref) >= 2:
            overlap_ref += length
            if len(hyp) >= 2:
                overlap_hit += length
        if len(hyp) >= 2:
            overlap_hyp += length
    return {
        "reference_speaker_seconds": round(total, 3),
        "miss_seconds": round(miss, 3),
        "false_alarm_seconds": round(false_alarm, 3),
        "confusion_seconds": round(confusion, 3),
        "der": round((miss + false_alarm + confusion) / total, 4) if total else 0.0,
        "overlap_reference_seconds": round(overlap_ref, 3),
        "overlap_detected_seconds": round(overlap_hyp, 3),
        "overlap_recall": round(overlap_hit / overlap_ref, 4) if overlap_ref else None,
        "overlap_precision": round(overlap_hit / overlap_hyp, 4) if overlap_hyp else None,
        "speaker_mapping": dict(sorted(mapping.items())),
    }
