"""R-DIA CPU PoC: sherpa-onnx diarization -> DiarizationResult -> Utteran alignment.

Run from the repository root (sherpa-onnx is isolated with ``--with``; the lock is untouched)::

    uv run --frozen --with sherpa-onnx==2.0.4 python -m \
        tools.research.crossvendor_diarization.run_poc --models <dir> --out <dir>

``<dir>`` must contain ``sherpa-onnx-pyannote-segmentation-3-0/model.onnx`` (and
``model.int8.onnx``) plus ``3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx``.
The report is content-free (timestamps, labels, metrics); no transcript text is produced.
"""

from __future__ import annotations

import argparse
import json
import platform
from pathlib import Path
from typing import Any

from tools.research.crossvendor_diarization.make_fixture import build
from tools.research.crossvendor_diarization.metrics import overlap_der
from tools.research.crossvendor_diarization.sherpa_backend import (
    SherpaModels,
    SherpaOnnxDiarizer,
)
from utteran.align import align_transcription_with_statistics
from utteran.diarization_quality import DiarizationGroundTruth, evaluate_diarization
from utteran.types import (
    DiarizationOptions,
    DiarizationResult,
    Segment,
    SpeakerTurn,
    TranscriptionResult,
    Word,
)

EMBEDDING = "3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx"
WORD_SECONDS = 0.25


def synthetic_transcription(
    exclusive: list[dict[str, Any]], duration: float
) -> TranscriptionResult:
    """Placeholder Japanese word timeline on the reference speech (no ASR, no real text).

    Stands in for whisper word timestamps so the existing Viterbi aligner can be exercised
    end-to-end; each word is one kana placeholder and keeps its reference speaker in a side
    table for scoring.
    """
    segments = []
    for turn in exclusive:
        words = []
        cursor = float(turn["start"])
        while cursor + 0.05 < float(turn["end"]):
            end = min(float(turn["end"]), cursor + WORD_SECONDS)
            words.append(Word(round(cursor, 3), round(end, 3), "あ"))
            cursor = end
        if words:
            segments.append(Segment(words[0].start, words[-1].end, "あ" * len(words), words=words))
    return TranscriptionResult(segments, "ja", duration, "synthetic", "none", "cpu")


def normalize_truth(payload: dict[str, Any]) -> dict[str, Any]:
    """Return ``duration``/``turns`` (may overlap)/``exclusive_turns``/``fixture_id``.

    Accepts this tool's own truth JSON (``turns`` + ``exclusive_turns``) or the #13
    benchmark corpus ``ground_truth.json`` (``utteran eval`` schema v1), where ``turns`` is
    already exclusive and the overlap-aware reference comes from ``utterances``. Only
    timestamps and speaker labels are read; utterance text is ignored.
    """

    def strip(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [
            {"start": float(i["start"]), "end": float(i["end"]), "speaker": str(i["speaker"])}
            for i in items
        ]

    if "duration" in payload:
        duration = float(payload["duration"])
    else:
        duration = int(payload["total_samples"]) / int(payload["sample_rate"])
    if "exclusive_turns" in payload:
        overlap, exclusive = payload["turns"], payload["exclusive_turns"]
    elif "utterances" in payload:
        overlap, exclusive = payload["utterances"], payload["turns"]
    else:
        raise ValueError("truth needs exclusive_turns (this tool) or utterances (#13 corpus)")
    return {
        "fixture_id": str(payload.get("fixture_id", payload.get("script_id", "external"))),
        "duration": duration,
        "turns": strip(overlap),
        "exclusive_turns": strip(exclusive),
    }


def word_accuracy(
    aligned: list[Segment], exclusive: list[dict[str, Any]], mapping: dict[str, str]
) -> float:
    def reference_at(mid: float) -> str | None:
        for turn in exclusive:
            if turn["start"] <= mid < turn["end"]:
                return str(turn["speaker"])
        return None

    total = hits = 0
    for segment in aligned:
        for word in segment.words:
            total += 1
            ref = reference_at((word.start + word.end) / 2)
            hits += ref is not None and mapping.get(segment.speaker or "") == ref
    return round(hits / total, 4) if total else 0.0


def evaluate(
    result: DiarizationResult, truth: dict[str, Any], metrics: dict[str, Any]
) -> dict[str, Any]:
    duration = float(truth["duration"])
    reference = [SpeakerTurn(t["start"], t["end"], t["speaker"]) for t in truth["turns"]]
    exclusive_truth = DiarizationGroundTruth.from_dict(
        {"schema_version": 1, "duration": duration, "turns": truth["exclusive_turns"]}
    )
    exclusive_hyp = [
        Segment(turn.start, turn.end, "", speaker=turn.speaker)
        for turn in result.exclusive_turns or []
    ]
    utteran_metrics = evaluate_diarization(exclusive_truth, exclusive_hyp)
    transcription = synthetic_transcription(truth["exclusive_turns"], duration)
    aligned, align_stats = align_transcription_with_statistics(transcription, result)
    # The aligner renumbers speakers in appearance order; remap by majority overlap.
    relabel_der = overlap_der(
        [SpeakerTurn(t["start"], t["end"], t["speaker"]) for t in truth["exclusive_turns"]],
        [SpeakerTurn(s.start, s.end, s.speaker or "") for s in aligned],
        duration,
    )
    roundtrip = DiarizationResult.from_dict(result.to_dict()) == result
    return {
        "runtime": metrics,
        "num_speakers": result.num_speakers,
        "overlap_aware": overlap_der(reference, result.turns, duration),
        "utteran_exclusive_evaluator": {
            key: utteran_metrics[key]
            for key in (
                "diarization_error_rate",
                "miss_seconds",
                "false_alarm_seconds",
                "speaker_confusion_seconds",
                "short_speaker_turn_count",
            )
        },
        "alignment": {
            "word_speaker_accuracy": word_accuracy(
                aligned, truth["exclusive_turns"], relabel_der["speaker_mapping"]
            ),
            "segments": len(aligned),
            "unknown_words": sum(len(s.words) for s in aligned if s.speaker in {None, "UNKNOWN"}),
            "statistics_keys": sorted(align_stats)[:6],
        },
        "result_roundtrip_ok": roundtrip,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="R-DIA sherpa-onnx CPU PoC")
    parser.add_argument("--models", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--wav", type=Path, help="external 16 kHz mono PCM16 input (e.g. #13)")
    parser.add_argument("--truth", type=Path, help="truth JSON for --wav (see normalize_truth)")
    args = parser.parse_args()
    if (args.wav is None) != (args.truth is None):
        parser.error("--wav and --truth must be given together")

    args.out.mkdir(parents=True, exist_ok=True)
    wav, truth_path = (args.wav, args.truth) if args.wav else build(args.out)
    truth = normalize_truth(json.loads(truth_path.read_text(encoding="utf-8-sig")))
    seg_dir = args.models / "sherpa-onnx-pyannote-segmentation-3-0"
    report: dict[str, Any] = {
        "environment": {
            "machine": platform.machine(),
            "python": platform.python_version(),
            "gpu": "NOT_RUN (no GPU in this environment)",
        },
        "fixture": truth["fixture_id"],
        "runs": {},
    }
    cases = {
        "fp32_auto": ("model.onnx", DiarizationOptions(), 0.5),
        "fp32_num3": ("model.onnx", DiarizationOptions(num_speakers=3), 0.5),
        "int8_num3": ("model.int8.onnx", DiarizationOptions(num_speakers=3), 0.5),
        "fp32_minmax_2_4": ("model.onnx", DiarizationOptions(min_speakers=2, max_speakers=4), 0.5),
    }
    for name, (segmentation, options, threshold) in cases.items():
        diarizer = SherpaOnnxDiarizer(
            SherpaModels(seg_dir / segmentation, args.models / EMBEDDING),
            num_threads=args.threads,
        )
        result = diarizer.diarize(wav, options, threshold)
        report["runs"][name] = evaluate(result, truth, diarizer.last_metrics)
        (args.out / f"{name}.diarization.json").write_text(
            json.dumps(result.to_dict(), indent=2) + "\n", encoding="utf-8"
        )
    out = args.out / "report.json"
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
