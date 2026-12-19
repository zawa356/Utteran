"""Quality metrics of one hypothesis JSON against a validated corpus, reusing existing evaluators.

* DER, miss, false alarm, confusion, speaker mapping, boundary/short-turn counts and
  acknowledgement retention: ``utteran.diarization_quality.evaluate_diarization`` (exclusive
  reference timeline, no collar) unchanged.
* Overlap/regular breakdown: the same ``_der_components`` evaluated inside and outside the
  reference overlap windows with the global mapping. This is still the single-label
  exclusive score (the second speaker in an overlap is not scored); the multi-label
  overlap-aware DER of #120 is not in the product evaluator and is reported ``unknown``
  here (use the #120 adapter for its numbers).
* CER: ``utteran.benchmark.character_error_rate`` (NFKC, casefold, alnum only), only when
  the corpus is speech (``cer_valid``) and the hypothesis covers the same full audio.

Hypothesis speaker labels may be display names, so they are replaced by ``H1``, ``H2`` ...
in order of first appearance; transcript text is read only to compute CER and counts.
"""

from __future__ import annotations

import itertools
import math
import unicodedata
from typing import Any

from tools.research.benchmark_evaluation import QUALITY_SCHEMA, UNKNOWN
from tools.research.benchmark_evaluation.fixture import LoadedFixture
from utteran.align import UNKNOWN_SPEAKER
from utteran.benchmark import character_error_rate, normalize_accuracy_text
from utteran.diarization_quality import (
    _der_components,  # research reuse of the product definition, not a new algorithm
    _segments_to_turns,
    evaluate_diarization,
    segments_from_dict,
)
from utteran.types import Segment, SpeakerTurn

DURATION_TOLERANCE_SECONDS = 0.05
DER_KEYS = (
    "diarization_error_rate",
    "miss_seconds",
    "false_alarm_seconds",
    "speaker_confusion_seconds",
    "reference_speech_seconds",
)


class HypothesisError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _anonymize(segments: list[Segment]) -> dict[str, str]:
    labels: dict[str, str] = {}
    for segment in sorted(segments, key=lambda item: (item.start, item.end)):
        speaker = segment.speaker
        if speaker in {None, "", UNKNOWN_SPEAKER} or speaker in labels:
            continue
        labels[str(speaker)] = f"H{len(labels) + 1}"
    return labels


def _relabelled(segments: list[Segment], labels: dict[str, str]) -> list[Segment]:
    return [
        Segment(
            segment.start,
            segment.end,
            "",
            segment.words,
            labels.get(segment.speaker or "", segment.speaker),
            segment.speaker_confidence,
        )
        for segment in segments
    ]


def _window(turns: list[SpeakerTurn], start: float, end: float) -> list[SpeakerTurn]:
    return [
        SpeakerTurn(max(start, turn.start) - start, min(end, turn.end) - start, turn.speaker)
        for turn in turns
        if turn.end > start and turn.start < end
    ]


def _complement(
    windows: tuple[tuple[float, float], ...], duration: float
) -> list[tuple[float, float]]:
    merged: list[tuple[float, float]] = []
    for start, end in sorted(windows):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    result, cursor = [], 0.0
    for start, end in merged:
        if start > cursor:
            result.append((cursor, start))
        cursor = max(cursor, end)
    if cursor < duration:
        result.append((cursor, duration))
    return result


def _region(
    windows: list[tuple[float, float]],
    reference: list[SpeakerTurn],
    hypothesis: list[SpeakerTurn],
    mapping: dict[str, str],
) -> dict[str, Any]:
    totals = dict.fromkeys(DER_KEYS[1:], 0.0)
    seconds = 0.0
    for start, end in windows:
        if end <= start:
            continue
        seconds += end - start
        part = _der_components(
            end - start,
            tuple(_window(reference, start, end)),
            _window(hypothesis, start, end),
            mapping,
        )
        for key in totals:
            totals[key] += float(part[key])
    error = (
        totals["miss_seconds"] + totals["false_alarm_seconds"] + totals["speaker_confusion_seconds"]
    )
    reference_seconds = totals["reference_speech_seconds"]
    return {
        "window_seconds": round(seconds, 6),
        **{key: round(value, 6) for key, value in totals.items()},
        "diarization_error_rate": round(error / reference_seconds, 6)
        if reference_seconds
        else None,
    }


def _hypothesis_duration(payload: dict[str, Any]) -> float | None:
    source = payload.get("input")
    if not isinstance(source, dict):
        return None
    value = source.get("duration")
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def _texts(payload: dict[str, Any]) -> list[str] | None:
    texts: list[str] = []
    for raw in payload.get("segments", []):
        text = raw.get("text") if isinstance(raw, dict) else None
        if not isinstance(text, str):
            return None
        texts.append(text)
    return texts


def evaluate_hypothesis(fixture: LoadedFixture, payload: dict[str, Any]) -> dict[str, Any]:
    """Return value-free metrics for *payload* (utteran JSON export or ``utteran eval`` input)."""
    identity = fixture.identity
    try:
        raw_segments = segments_from_dict(payload)
    except (KeyError, TypeError, ValueError):
        raise HypothesisError("hypothesis_invalid") from None
    for segment in raw_segments:
        values = [segment.start, segment.end, *(v for w in segment.words for v in (w.start, w.end))]
        if any(not math.isfinite(v) or v < 0.0 for v in values) or segment.end < segment.start:
            raise HypothesisError("hypothesis_time_invalid")

    report: dict[str, Any] = {
        "schema": QUALITY_SCHEMA,
        "fixture_digest": identity.fixture_digest,
        "fixture_id": identity.fixture_id,
        "fixture_purposes": list(identity.purposes),
        "status": "ok",
        "refusals": [],
        "warnings": [],
    }
    hypothesis_seconds = _hypothesis_duration(payload)
    if hypothesis_seconds is None:
        coverage: bool | str = UNKNOWN
        report["warnings"].append("hypothesis_duration_unknown")
    else:
        coverage = abs(hypothesis_seconds - identity.audio_seconds) <= DURATION_TOLERANCE_SECONDS
    report["coverage"] = {
        "hypothesis_audio_seconds": UNKNOWN if hypothesis_seconds is None else hypothesis_seconds,
        "fixture_audio_seconds": identity.audio_seconds,
        "matches_fixture": coverage,
    }
    if coverage is False:
        # A clip or a different input: neither CER nor DER against this reference is valid.
        report["status"] = "refused"
        report["refusals"].append("audio_clip_or_mismatch")
        return report

    labels = _anonymize(raw_segments)
    segments = _relabelled(raw_segments, labels)
    reference = fixture.ground_truth
    metrics = evaluate_diarization(reference, segments)
    mapping: dict[str, str] = metrics["speaker_mapping"]
    hypothesis_turns = _segments_to_turns(segments, reference.duration)
    reference_turns = list(reference.turns)
    overlap_windows = [(s, e) for s, e in fixture.overlaps]
    known_hypothesis = {
        turn.speaker for turn in hypothesis_turns if turn.speaker not in {"", UNKNOWN_SPEAKER}
    }
    unmapped = sorted(known_hypothesis - set(mapping))
    report["diarization"] = {
        **{key: metrics[key] for key in DER_KEYS},
        "evaluator": "utteran.diarization_quality (exclusive reference, no collar)",
        "speaker_mapping": mapping,
        "regions": {
            "overlap": _region(overlap_windows, reference_turns, hypothesis_turns, mapping),
            "regular": _region(
                _complement(fixture.overlaps, reference.duration),
                reference_turns,
                hypothesis_turns,
                mapping,
            ),
            "scoring": "single-label exclusive reference inside/outside reference overlap windows",
        },
        "overlap_aware_der": {
            "status": UNKNOWN,
            "reason": "multi_label_der_not_in_product_evaluator",
        },
        "boundary_error_seconds": metrics["boundary_error_seconds"],
        "mid_word_speaker_boundary_count": metrics["mid_word_speaker_boundary_count"],
        "unknown_ratio": metrics["unknown_ratio"],
    }
    report["fragmentation"] = {
        "reference_speaker_count": len({turn.speaker for turn in reference_turns}),
        "hypothesis_speaker_count": len(known_hypothesis),
        "unmapped_hypothesis_speaker_count": len(unmapped),
        "unmapped_hypothesis_seconds": round(
            sum(t.end - t.start for t in hypothesis_turns if t.speaker in unmapped), 6
        ),
        "hypothesis_turn_count": len(hypothesis_turns),
        "reference_turn_count": len(reference_turns),
        "short_speaker_turn_count": metrics["short_speaker_turn_count"],
        "single_word_speaker_turn_count": metrics["single_word_speaker_turn_count"],
    }
    report["acknowledgement"] = {
        "count": metrics["acknowledgement_count"],
        "retained_count": metrics["acknowledgement_retained_count"],
        "retained_ratio": metrics["acknowledgement_retained_ratio"]
        if metrics["acknowledgement_count"]
        else None,
    }
    report["asr"] = _asr(fixture, payload, coverage)
    return report


def _asr(fixture: LoadedFixture, payload: dict[str, Any], coverage: bool | str) -> dict[str, Any]:
    texts = _texts(payload)
    probabilities = [
        word.get("probability")
        for raw in payload.get("segments", [])
        if isinstance(raw, dict)
        for word in raw.get("words", [])
        if isinstance(word, dict)
    ]
    valid_probabilities = [
        float(p)
        for p in probabilities
        if isinstance(p, (int, float))
        and not isinstance(p, bool)
        and math.isfinite(p)
        and 0 <= p <= 1
    ]
    segment_count = len(payload.get("segments", []))
    low_speaker_confidence = sum(
        isinstance(raw, dict) and raw.get("speaker_confidence") == "low"
        for raw in payload.get("segments", [])
    )
    result: dict[str, Any] = {
        "segment_count": segment_count,
        "empty_text_segment_count": UNKNOWN
        if texts is None
        else sum(not normalize_accuracy_text(t) for t in texts),
        "confidence": {
            "word_count": len(probabilities),
            "word_probability_coverage": round(len(valid_probabilities) / len(probabilities), 6)
            if probabilities
            else None,
            "word_probability_mean": round(sum(valid_probabilities) / len(valid_probabilities), 6)
            if valid_probabilities
            else None,
            "low_speaker_confidence_segment_ratio": round(low_speaker_confidence / segment_count, 6)
            if segment_count
            else None,
        },
        "repetition": {
            "consecutive_duplicate_segment_count": UNKNOWN
            if texts is None
            else _consecutive_duplicates(texts),
            "decoder_discarded_repetitions": UNKNOWN,  # whisper.cpp counts them, export does not
        },
        "hallucination": {"status": UNKNOWN, "reason": "no_reference_free_definition"},
    }
    if not fixture.identity.cer_valid:
        result.update(cer=None, cer_status="not_applicable:synthetic_tone")
    elif coverage is not True:
        result.update(cer=None, cer_status="unknown:hypothesis_duration_unknown")
    elif texts is None:
        result.update(cer=None, cer_status="unknown:hypothesis_text_missing")
    else:
        cer = character_error_rate("".join(fixture.reference_lines), "".join(texts))
        result.update(cer=round(cer, 6), cer_status="measured")
    return result


def _consecutive_duplicates(texts: list[str]) -> int:
    normalized = [unicodedata.normalize("NFKC", t).strip() for t in texts]
    return sum(1 for left, right in itertools.pairwise(normalized) if left and left == right)
