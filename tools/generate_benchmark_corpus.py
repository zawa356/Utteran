"""Plan, synthesize, and assemble long multi-speaker benchmark fixtures.

The corpus is built in three explicit steps so that the speech engine is replaceable:

1. ``plan``      Expand the fictional meeting script into an ordered utterance plan for one tier
                 (``short`` 60-120 s, ``10min``, ``60min``) with a fixed seed.
2. synthesis     Produce one WAV clip per utterance. On Windows use
                 ``tools/generate_benchmark_corpus_fixture.ps1`` (local system voices). Anywhere,
                 ``synth-tone`` writes speech-shaped harmonic clips for pipeline tests only.
3. ``assemble``  Measure the real sample count of every clip, place the clips on one 16 kHz
                 timeline (gaps, pauses, limited overlap), and write the WAV, CER reference text,
                 diarization ground truth (``utteran eval`` format), and a manifest with hashes.

Ground-truth timestamps are derived only from measured sample positions, never from estimates.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import struct
import sys
import unicodedata
from array import array
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = ROOT / "tests" / "fixtures" / "benchmark_corpus" / "script_v1.json"
DEFAULT_OUTPUT = ROOT / "output" / "benchmark_corpus"
GENERATOR_VERSION = "1"
SAMPLE_RATE = 16_000
LEAD_IN_SECONDS = 0.5
TAIL_SECONDS = 1.0
TRIM_THRESHOLD = 64  # int16 amplitude treated as silence when trimming clip edges
TRIM_PADDING_SECONDS = 0.03
MAX_OVERLAP_FRACTION = 0.5  # an overlapping clip keeps at least half of itself exclusive
SYNTHETIC_ENGINE = "synthetic-tone"
AUDIO_NAME = "meeting.wav"
REFERENCE_NAME = "meeting.txt"  # utteran benchmark discovers <wav>.txt automatically
GROUND_TRUTH_NAME = "meeting_ground_truth.json"


@dataclass(frozen=True)
class Tier:
    name: str
    speakers: tuple[str, ...]
    topic_tier: str
    target_seconds: float
    min_seconds: float
    max_seconds: float


TIERS: dict[str, Tier] = {
    "short": Tier("short", ("S1", "S2", "S3"), "short", 90.0, 60.0, 120.0),
    "10min": Tier("10min", ("S1", "S2", "S3", "S4"), "long", 600.0, 540.0, 720.0),
    "60min": Tier("60min", ("S1", "S2", "S3", "S4"), "long", 3600.0, 3240.0, 4320.0),
}

# Planning-only estimate; the assembled ground truth always uses measured samples.
EST_SECONDS_PER_CHAR = 0.14
EST_CLIP_OVERHEAD = 0.3


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _read_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(payload, dict):
        raise ValueError(f"{path.name} must contain a JSON object")
    return payload


def _spoken_chars(text: str) -> int:
    normalized = unicodedata.normalize("NFKC", text)
    return sum(character.isalnum() for character in normalized)


def estimate_seconds(text: str) -> float:
    return _spoken_chars(text) * EST_SECONDS_PER_CHAR + EST_CLIP_OVERHEAD


# --------------------------------------------------------------------------------------------
# 1. plan
# --------------------------------------------------------------------------------------------


def _fill(template: str, values: dict[str, str]) -> str:
    text = template
    for key, value in values.items():
        text = text.replace("{" + key + "}", value)
    if "{" in text or "}" in text:
        raise ValueError(f"unresolved slot in script line: {template}")
    return text


def _gap_seconds(
    rng: random.Random, line: dict[str, Any], previous: dict[str, Any] | None
) -> float:
    if previous is None:
        return 0.0
    if "overlap" in line:
        return -float(line["overlap"])
    if "pause" in previous:
        return float(previous["pause"])
    if previous.get("ack"):
        return round(rng.uniform(0.15, 0.4), 3)
    if previous["s"] == line["s"]:
        return round(rng.uniform(0.2, 0.5), 3)
    return round(rng.uniform(0.3, 0.9), 3)


def build_plan(tier_name: str, seed: int, script_path: Path = SCRIPT_PATH) -> dict[str, Any]:
    """Return a deterministic utterance plan for *tier_name*."""
    tier = TIERS[tier_name]
    script = _read_json(script_path)
    if script.get("schema_version") != 1:
        raise ValueError("unsupported benchmark script schema")
    topics = [topic for topic in script["topics"] if tier.topic_tier in topic["tiers"]]
    if not topics:
        raise ValueError(f"script has no topics for tier {tier_name}")
    for topic in topics:
        unknown = {line["s"] for line in topic["lines"]} - set(tier.speakers)
        if unknown:
            raise ValueError(f"topic {topic['id']} uses speakers outside tier: {sorted(unknown)}")
    slots: dict[str, list[str]] = script.get("slots", {})
    rng = random.Random(seed)
    utterances: list[dict[str, Any]] = []
    estimate = LEAD_IN_SECONDS + TAIL_SECONDS
    instance = 0
    cycle = 0
    while True:
        order = list(topics)
        if tier.topic_tier == "long":
            rng.shuffle(order)
        for topic in order:
            values = {name: rng.choice(choices) for name, choices in slots.items()}
            previous: dict[str, Any] | None = None
            for line in topic["lines"]:
                gap = _gap_seconds(rng, line, previous)
                if previous is None and utterances:
                    gap = round(rng.uniform(1.8, 3.2), 3)  # pause between agenda items
                text = _fill(str(line["t"]), values)
                utterances.append(
                    {
                        "id": f"u{len(utterances) + 1:05d}",
                        "speaker": line["s"],
                        "text": text,
                        "kind": "ack" if line.get("ack") else "speech",
                        "topic": topic["id"],
                        "instance": instance,
                        "gap_before_seconds": gap,
                    }
                )
                estimate += max(0.0, gap) + estimate_seconds(text)
                previous = line
            instance += 1
            if estimate >= tier.target_seconds:
                break
        cycle += 1
        if estimate >= tier.target_seconds or tier.topic_tier == "short":
            break
    texts = [utterance["text"] for utterance in utterances]
    return {
        "schema_version": 1,
        "kind": "utteran-benchmark-corpus-plan",
        "generator_version": GENERATOR_VERSION,
        "script_id": script["script_id"],
        "script_version": script["script_version"],
        "script_sha256": sha256_file(script_path),
        "license": script["license"],
        "tier": tier.name,
        "seed": seed,
        "sample_rate": SAMPLE_RATE,
        "speakers": {speaker: script["speakers"][speaker] for speaker in tier.speakers},
        "lead_in_seconds": LEAD_IN_SECONDS,
        "tail_seconds": TAIL_SECONDS,
        "estimated_duration_seconds": round(estimate, 3),
        "topic_instances": instance,
        "topic_templates": len(topics),
        "topic_cycles": cycle,
        "distinct_text_ratio": round(len(set(texts)) / len(texts), 6),
        "repetition_note": (
            "Each topic template is used once before any reuse. Longer tiers reuse templates "
            "with different seeded order and slot values, so many lines recur verbatim "
            "(see distinct_text_ratio); that reuse exists only to reach the processing load."
        ),
        "utterances": utterances,
    }


# --------------------------------------------------------------------------------------------
# 2. synthetic tone clips (cloud / CI only; not speech)
# --------------------------------------------------------------------------------------------

TONE_FUNDAMENTALS = {"S1": 118.0, "S2": 176.0, "S3": 232.0, "S4": 146.0, "S5": 205.0}


def _tone_clip(text: str, fundamental: float) -> array[int]:
    length = estimate_seconds(text) - EST_CLIP_OVERHEAD + 0.15
    count = round(length * SAMPLE_RATE)
    samples = array("h")
    for index in range(count):
        position = index / SAMPLE_RATE
        attack = min(1.0, position / 0.025)
        release = min(1.0, (length - position) / 0.04)
        syllable = 0.72 + 0.28 * math.sin(2.0 * math.pi * 4.2 * position) ** 2
        phase = 2.0 * math.pi * fundamental * position
        voiced = (
            math.sin(phase)
            + 0.42 * math.sin(2.0 * phase)
            + 0.22 * math.sin(3.0 * phase)
            + 0.11 * math.sin(5.0 * phase)
        )
        value = 0.24 * max(0.0, attack * release * syllable) * voiced
        samples.append(round(max(-1.0, min(1.0, value)) * 32767.0))
    return samples


def synthesize_tone_clips(plan_path: Path, clips_dir: Path) -> Path:
    """Write deterministic harmonic clips and a clips manifest (labelled as non-speech)."""
    plan = _read_json(plan_path)
    clips_dir.mkdir(parents=True, exist_ok=True)
    clips = []
    for utterance in plan["utterances"]:
        name = f"{utterance['id']}.wav"
        write_wav(
            clips_dir / name, _tone_clip(utterance["text"], TONE_FUNDAMENTALS[utterance["speaker"]])
        )
        clips.append({"id": utterance["id"], "file": name})
    voices = {
        speaker: {
            "engine": SYNTHETIC_ENGINE,
            "name": f"harmonic-{TONE_FUNDAMENTALS[speaker]:g}Hz",
            "persona": f"harmonic-{TONE_FUNDAMENTALS[speaker]:g}Hz",
        }
        for speaker in plan["speakers"]
    }
    manifest = {
        "schema_version": 1,
        "kind": "utteran-benchmark-corpus-clips",
        "engine": SYNTHETIC_ENGINE,
        "is_speech": False,
        "generator": {"name": "tools/generate_benchmark_corpus.py", "version": GENERATOR_VERSION},
        "environment": {"python": sys.version.split()[0]},
        "plan_sha256": sha256_file(plan_path),
        "voices": voices,
        "clips": clips,
    }
    path = clips_dir / "clips.json"
    _write_json(path, manifest)
    return path


# --------------------------------------------------------------------------------------------
# WAV I/O (stdlib only; accepts PCM and WAVE_FORMAT_EXTENSIBLE 16-bit mono from any engine)
# --------------------------------------------------------------------------------------------


def read_pcm16_mono(path: Path) -> tuple[int, array[int]]:
    data = path.read_bytes()
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError(f"{path.name} is not a RIFF/WAVE file")
    offset = 12
    fmt: tuple[int, int, int, int] | None = None
    pcm: bytes | None = None
    while offset + 8 <= len(data):
        chunk_id = data[offset : offset + 4]
        (size,) = struct.unpack("<I", data[offset + 4 : offset + 8])
        body = data[offset + 8 : offset + 8 + size]
        if chunk_id == b"fmt ":
            tag, channels, rate = struct.unpack("<HHI", body[:8])
            (bits,) = struct.unpack("<H", body[14:16])
            fmt = (tag, channels, rate, bits)
        elif chunk_id == b"data":
            pcm = body
        offset += 8 + size + (size & 1)
    if fmt is None or pcm is None:
        raise ValueError(f"{path.name} has no fmt/data chunk")
    tag, channels, rate, bits = fmt
    if tag not in (1, 0xFFFE) or channels != 1 or bits != 16:
        raise ValueError(
            f"{path.name} must be 16-bit mono PCM (tag={tag} ch={channels} bits={bits})"
        )
    samples = array("h")
    samples.frombytes(pcm[: len(pcm) - (len(pcm) % 2)])
    if sys.byteorder != "little":
        samples.byteswap()
    return rate, samples


def write_wav(path: Path, samples: array[int], rate: int = SAMPLE_RATE) -> None:
    payload = samples if sys.byteorder == "little" else array("h", samples)
    if sys.byteorder != "little":
        payload.byteswap()
    pcm = payload.tobytes()
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + len(pcm),
        b"WAVE",
        b"fmt ",
        16,
        1,
        1,
        rate,
        rate * 2,
        2,
        16,
        b"data",
        len(pcm),
    )
    path.write_bytes(header + pcm)


def resample_linear(
    samples: array[int], source_rate: int, target_rate: int = SAMPLE_RATE
) -> array[int]:
    """Deterministic linear-interpolation resampler for engines that cannot emit 16 kHz."""
    if source_rate == target_rate:
        return samples
    count = len(samples) * target_rate // source_rate
    result = array("h")
    step = source_rate / target_rate
    last = len(samples) - 1
    for index in range(count):
        position = index * step
        left = int(position)
        right = min(left + 1, last)
        fraction = position - left
        result.append(round(samples[left] * (1.0 - fraction) + samples[right] * fraction))
    return result


def trim_silence(samples: array[int]) -> tuple[array[int], int, int]:
    """Trim engine-added leading/trailing silence, keeping a short fixed padding."""
    first = next((i for i, value in enumerate(samples) if abs(value) >= TRIM_THRESHOLD), None)
    if first is None:
        raise ValueError("clip contains no audible samples")
    last = next(i for i in range(len(samples) - 1, -1, -1) if abs(samples[i]) >= TRIM_THRESHOLD)
    padding = round(TRIM_PADDING_SECONDS * SAMPLE_RATE)
    start = max(0, first - padding)
    end = min(len(samples), last + 1 + padding)
    return samples[start:end], start, len(samples) - end


# --------------------------------------------------------------------------------------------
# 3. assemble
# --------------------------------------------------------------------------------------------


def _check_distinct_voices(plan: dict[str, Any], clips: dict[str, Any]) -> dict[str, Any]:
    voices: dict[str, Any] = clips.get("voices", {})
    missing = [speaker for speaker in plan["speakers"] if speaker not in voices]
    if missing:
        raise ValueError(f"clips manifest has no voice for speakers: {missing}")
    personas: dict[str, str] = {}
    for speaker in plan["speakers"]:
        persona = str(voices[speaker].get("persona") or voices[speaker].get("name"))
        if persona in personas:
            raise ValueError(
                f"speakers {personas[persona]} and {speaker} share voice '{persona}'; "
                "one voice must not pose as two speakers"
            )
        personas[persona] = speaker
    return {speaker: voices[speaker] for speaker in plan["speakers"]}


def assemble(directory: Path) -> dict[str, Any]:
    """Assemble ``plan.json`` + ``clips/`` in *directory* into the benchmark fixture."""
    plan_path = directory / "plan.json"
    clips_manifest_path = directory / "clips" / "clips.json"
    plan = _read_json(plan_path)
    clips = _read_json(clips_manifest_path)
    if clips.get("plan_sha256") != sha256_file(plan_path):
        raise ValueError("clips were synthesized from a different plan.json")
    voices = _check_distinct_voices(plan, clips)
    files = {str(clip["id"]): str(clip["file"]) for clip in clips["clips"]}

    lead = round(float(plan["lead_in_seconds"]) * SAMPLE_RATE)
    timeline: list[dict[str, Any]] = []
    cursor = lead  # end sample of the previous clip
    resampled_rates: set[int] = set()
    for utterance in plan["utterances"]:
        rate, raw = read_pcm16_mono(directory / "clips" / files[utterance["id"]])
        if rate != SAMPLE_RATE:
            resampled_rates.add(rate)
            raw = resample_linear(raw, rate)
        clip, trimmed_head, trimmed_tail = trim_silence(raw)
        gap = round(float(utterance["gap_before_seconds"]) * SAMPLE_RATE)
        if gap < 0 and timeline:
            previous_length = timeline[-1]["end_sample"] - timeline[-1]["start_sample"]
            gap = -min(-gap, int(len(clip) * MAX_OVERLAP_FRACTION), previous_length - 1)
        start = cursor + gap if timeline else lead
        timeline.append(
            {
                **{key: utterance[key] for key in ("id", "speaker", "kind", "topic", "text")},
                "start_sample": start,
                "end_sample": start + len(clip),
                "trimmed_head_samples": trimmed_head,
                "trimmed_tail_samples": trimmed_tail,
                "_clip": clip,
            }
        )
        cursor = max(cursor, start + len(clip))
    total = cursor + round(float(plan["tail_seconds"]) * SAMPLE_RATE)

    audio = array("h", bytes(2 * total))
    clipped = 0
    written_end = 0
    for item in sorted(timeline, key=lambda entry: entry["start_sample"]):
        clip: array[int] = item.pop("_clip")
        start = item["start_sample"]
        shared = max(0, min(len(clip), written_end - start))
        for index in range(shared):  # overlapped span: mix sample-wise
            value = audio[start + index] + clip[index]
            if not -32768 <= value <= 32767:
                clipped += 1
                value = max(-32768, min(32767, value))
            audio[start + index] = value
        audio[start + shared : start + len(clip)] = clip[shared:]
        written_end = max(written_end, start + len(clip))
    write_wav(directory / AUDIO_NAME, audio)

    ground_truth = _ground_truth(plan, clips, timeline, total)
    _write_json(directory / GROUND_TRUTH_NAME, ground_truth)
    ordered = sorted(timeline, key=lambda item: (item["start_sample"], item["id"]))
    (directory / REFERENCE_NAME).write_text(
        "\n".join(item["text"] for item in ordered) + "\n", encoding="utf-8"
    )
    tier = TIERS[plan["tier"]]
    duration = total / SAMPLE_RATE
    manifest = {
        "schema_version": 1,
        "kind": "utteran-benchmark-corpus-manifest",
        "fixture_id": ground_truth["fixture_id"],
        "tier": plan["tier"],
        "seed": plan["seed"],
        "script_id": plan["script_id"],
        "script_version": plan["script_version"],
        "script_sha256": plan["script_sha256"],
        "generator_version": GENERATOR_VERSION,
        "engine": clips["engine"],
        "is_speech": bool(clips.get("is_speech", False)),
        "voices": voices,
        "synthesis_generator": clips.get("generator", {}),
        "synthesis_environment": clips.get("environment", {}),
        "sample_rate": SAMPLE_RATE,
        "total_samples": total,
        "duration_seconds": round(duration, 6),
        "tier_range_seconds": [tier.min_seconds, tier.max_seconds],
        "duration_within_tier": tier.min_seconds <= duration <= tier.max_seconds,
        "utterance_count": len(timeline),
        "speaker_count": len(voices),
        "overlap_count": len(ground_truth["overlaps"]),
        "overlap_seconds": round(sum(o["end"] - o["start"] for o in ground_truth["overlaps"]), 6),
        "distinct_text_ratio": plan["distinct_text_ratio"],
        "topic_instances": plan["topic_instances"],
        "topic_templates": plan["topic_templates"],
        "repetition_note": plan["repetition_note"],
        "clipped_samples": clipped,
        "resampled_from_rates": sorted(resampled_rates),
        "reproducibility": (
            "Plan, timeline arithmetic and the synthetic-tone engine are bit-exact for the same "
            "seed and script. System TTS output can change with OS/voice updates, so compare "
            "the sha256 values below before comparing measurements across machines."
        ),
        "sha256": {
            "plan": sha256_file(plan_path),
            "clips_manifest": sha256_file(clips_manifest_path),
            "audio": sha256_file(directory / AUDIO_NAME),
            "reference_text": sha256_file(directory / REFERENCE_NAME),
            "ground_truth": sha256_file(directory / GROUND_TRUTH_NAME),
        },
    }
    _write_json(directory / "manifest.json", manifest)
    return manifest


def _seconds(sample: int) -> float:
    return sample / SAMPLE_RATE


def _ground_truth(
    plan: dict[str, Any], clips: dict[str, Any], timeline: list[dict[str, Any]], total: int
) -> dict[str, Any]:
    """Exclusive turns (overlap credited to the earlier speaker) plus explicit overlap records."""
    ordered = sorted(timeline, key=lambda item: (item["start_sample"], item["id"]))
    turns: list[dict[str, Any]] = []
    words: list[dict[str, Any]] = []
    overlaps: list[dict[str, Any]] = []
    utterances: list[dict[str, Any]] = []
    floor_end = 0
    floor_speaker = ""
    for item in ordered:
        start, end = item["start_sample"], item["end_sample"]
        exclusive_start = max(start, floor_end)
        if start < floor_end:
            overlaps.append(
                {
                    "start": _seconds(start),
                    "end": _seconds(min(end, floor_end)),
                    "speakers": [floor_speaker, item["speaker"]],
                }
            )
        if exclusive_start < end:
            turns.append(
                {
                    "start": _seconds(exclusive_start),
                    "end": _seconds(end),
                    "speaker": item["speaker"],
                }
            )
            words.append(
                {
                    "start": _seconds(exclusive_start),
                    "end": _seconds(end),
                    "speaker": item["speaker"],
                    "is_acknowledgement": item["kind"] == "ack",
                }
            )
        if end > floor_end:
            floor_end, floor_speaker = end, item["speaker"]
        utterances.append(
            {
                key: item[key]
                for key in (
                    "id",
                    "speaker",
                    "kind",
                    "topic",
                    "text",
                    "start_sample",
                    "end_sample",
                    "trimmed_head_samples",
                    "trimmed_tail_samples",
                )
            }
        )
    patterns = ["multi_speaker", "technical_terms", "short_acknowledgement", "pauses"]
    if overlaps:
        patterns.append("limited_overlap")
    return {
        "schema_version": 1,
        "fixture_id": (
            f"{plan['script_id']}-v{plan['script_version']}-{plan['tier']}-seed{plan['seed']}"
            f"-{clips['engine']}"
        ),
        "duration": _seconds(total),
        "license": plan["license"],
        "engine": clips["engine"],
        "is_speech": bool(clips.get("is_speech", False)),
        "sample_rate": SAMPLE_RATE,
        "patterns": patterns,
        "word_granularity": "utterance",
        "overlap_policy": "turns are exclusive; overlapped spans stay with the earlier speaker",
        "turns": turns,
        "words": words,
        "overlaps": overlaps,
        "utterances": utterances,
    }


# --------------------------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)
    plan_cmd = sub.add_parser("plan", help="write <out>/plan.json")
    plan_cmd.add_argument("--tier", choices=sorted(TIERS), required=True)
    plan_cmd.add_argument("--seed", type=int, default=1)
    plan_cmd.add_argument("--out", type=Path, help="default: output/benchmark_corpus/<tier>")
    tone_cmd = sub.add_parser("synth-tone", help="write non-speech harmonic clips (tests only)")
    tone_cmd.add_argument("--dir", type=Path, required=True)
    assemble_cmd = sub.add_parser("assemble", help="build WAV, reference, ground truth, manifest")
    assemble_cmd.add_argument("--dir", type=Path, required=True)
    args = parser.parse_args(argv)

    if args.command == "plan":
        out: Path = args.out or DEFAULT_OUTPUT / args.tier
        out.mkdir(parents=True, exist_ok=True)
        plan = build_plan(args.tier, args.seed)
        _write_json(out / "plan.json", plan)
        print(
            f"{out / 'plan.json'}: {len(plan['utterances'])} utterances, "
            f"estimated {plan['estimated_duration_seconds']:.0f} s"
        )
    elif args.command == "synth-tone":
        print(synthesize_tone_clips(args.dir / "plan.json", args.dir / "clips"))
    else:
        manifest = assemble(args.dir)
        print(
            f"{args.dir / AUDIO_NAME}: {manifest['duration_seconds']:.1f} s, "
            f"{manifest['speaker_count']} speakers, engine {manifest['engine']}"
        )
        if not manifest["duration_within_tier"]:
            print(
                f"warning: duration outside tier range {manifest['tier_range_seconds']}",
                file=sys.stderr,
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
