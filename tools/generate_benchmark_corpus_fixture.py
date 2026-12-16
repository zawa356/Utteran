"""Generate long, multi-speaker Japanese benchmark audio with exact reference data.

The corpus is composed from a fictional meeting script
(``tests/fixtures/benchmark_corpus/meeting_script_v1.json``). Each utterance is synthesized
separately, silence-trimmed, and placed on one 16 kHz mono PCM timeline; the speaker
timeline and reference text are computed from the placed sample counts, so audio and
ground truth share one time base.

Engines:

* ``windows`` - locally installed Japanese Windows voices (System.Speech / OneCore) through
  ``tools/generate_benchmark_corpus_fixture.ps1``. Every speaker gets a different voice
  persona; generation fails instead of reusing one voice for two speakers.
* ``synthetic`` - deterministic harmonic tones, one pitch per speaker. Not speech: valid for
  pipeline/timeline/DER plumbing only, never for CER or real meeting quality.

Outputs (default ``output/benchmark_corpus/<tier>-<engine>/``, git-ignored):
``corpus.wav``, ``ground_truth.json`` (``utteran eval`` schema v1), ``reference.txt``
(``utteran benchmark --reference-text``) and ``manifest.json`` (conditions and SHA-256).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import random
import subprocess
import sys
import tempfile
import unicodedata
import wave
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = ROOT / "tests" / "fixtures" / "benchmark_corpus" / "meeting_script_v1.json"
POWERSHELL_HELPER = ROOT / "tools" / "generate_benchmark_corpus_fixture.ps1"
DEFAULT_OUTPUT = ROOT / "output" / "benchmark_corpus"
GENERATOR_VERSION = "1"
SAMPLE_RATE = 16_000
DEFAULT_SEED = 20261216
MIN_SPEAKERS = 3
MAX_SPEAKERS = 5
LEAD_SILENCE = 0.5
TAIL_SILENCE = 1.0
TRIM_THRESHOLD = 328  # about -40 dBFS
TRIM_PAD = 0.03
ENGINE_PREFERENCE = ("onecore", "sapi")


@dataclass(frozen=True)
class Tier:
    name: str
    minimum: float
    maximum: float
    fixed_scenes: tuple[str, ...] = ()  # placed once in this order; otherwise seeded cycles


TIERS = {
    "short": Tier("short", 60.0, 120.0, fixed_scenes=("sc01",)),
    "10min": Tier("10min", 600.0, 720.0),
    "60min": Tier("60min", 3600.0, 3900.0),
}


@dataclass(frozen=True)
class Utterance:
    id: str
    speaker: str
    text: str
    ack: bool
    overlap: float
    pause_before: float | None


@dataclass(frozen=True)
class Scene:
    id: str
    utterances: tuple[Utterance, ...]

    @property
    def speakers(self) -> frozenset[str]:
        return frozenset(utterance.speaker for utterance in self.utterances)


@dataclass(frozen=True)
class Script:
    script_id: str
    version: str
    license: str
    speakers: dict[str, str]
    scenes: tuple[Scene, ...]
    sha256: str


@dataclass(frozen=True)
class Voice:
    engine: str
    name: str
    gender: str = ""

    @property
    def persona(self) -> str:
        """Voice identity shared across engines (e.g. Haruka Desktop and OneCore Haruka)."""
        name = self.name.casefold().removeprefix("microsoft ").strip()
        name = name.removesuffix(" desktop").strip()
        return name.split(" - ")[0].strip()


def load_script(path: Path = SCRIPT_PATH) -> Script:
    raw = path.read_bytes()
    payload = json.loads(raw.decode("utf-8"))
    if payload.get("schema_version") != 1:
        raise ValueError("unsupported benchmark script schema")
    speakers = {str(key): str(value["role"]) for key, value in payload["speakers"].items()}
    scenes: list[Scene] = []
    for scene in payload["scenes"]:
        utterances: list[Utterance] = []
        for index, item in enumerate(scene["utterances"]):
            speaker = str(item["speaker"])
            text = str(item["text"]).strip()
            overlap = float(item.get("overlap", 0.0))
            pause = item.get("pause_before")
            if speaker not in speakers or not text:
                raise ValueError(f"invalid utterance {scene['id']}#{index}")
            if not 0.0 <= overlap <= 0.4 or (overlap and pause is not None):
                raise ValueError(f"invalid overlap in {scene['id']}#{index}")
            if overlap and index == 0:
                raise ValueError(f"first utterance of {scene['id']} cannot overlap")
            utterances.append(
                Utterance(
                    id=f"{scene['id']}u{index:02d}",
                    speaker=speaker,
                    text=text,
                    ack=bool(item.get("ack", False)),
                    overlap=overlap,
                    pause_before=None if pause is None else float(pause),
                )
            )
        scenes.append(Scene(str(scene["id"]), tuple(utterances)))
    return Script(
        script_id=str(payload["script_id"]),
        version=str(payload["script_version"]),
        license=str(payload["license"]),
        speakers=speakers,
        scenes=tuple(scenes),
        sha256=hashlib.sha256(raw).hexdigest(),
    )


def eligible_scenes(script: Script, speakers: Sequence[str]) -> tuple[Scene, ...]:
    allowed = set(speakers)
    scenes = tuple(scene for scene in script.scenes if scene.speakers <= allowed)
    if not scenes:
        raise ValueError("no script scene fits the selected speakers")
    return scenes


def assign_voices(
    voices: Sequence[Voice],
    speakers: Sequence[str],
    explicit: dict[str, str] | None = None,
    max_speakers: int = MAX_SPEAKERS,
) -> dict[str, Voice]:
    """Give every speaker a distinct voice persona, or fail closed."""
    if explicit:
        assigned: dict[str, Voice] = {}
        for speaker, name in explicit.items():
            if speaker not in speakers:
                raise ValueError(f"unknown speaker in --voices: {speaker}")
            matches = [voice for voice in voices if voice.name == name]
            if not matches:
                raise ValueError(f"voice not installed: {name}")
            matches.sort(key=lambda voice: ENGINE_PREFERENCE.index(voice.engine))
            assigned[speaker] = matches[0]
        selected = [speaker for speaker in speakers if speaker in assigned]
        if selected != list(speakers[: len(selected)]):
            raise ValueError(f"--voices must cover speakers in order: {', '.join(speakers)}")
    else:
        distinct: dict[str, Voice] = {}
        for voice in sorted(
            voices, key=lambda item: (ENGINE_PREFERENCE.index(item.engine), item.name)
        ):
            distinct.setdefault(voice.persona, voice)
        count = min(len(distinct), max_speakers, len(speakers))
        assigned = dict(zip(speakers[:count], list(distinct.values())[:count], strict=True))
    personas = [voice.persona for voice in assigned.values()]
    if len(set(personas)) != len(personas):
        raise ValueError("two speakers would share one voice persona")
    if len(assigned) < MIN_SPEAKERS:
        available = ", ".join(f"{voice.name} ({voice.engine})" for voice in voices) or "none"
        raise ValueError(
            f"{MIN_SPEAKERS} distinct Japanese voices are required; installed: {available}"
        )
    return assigned


def trim_silence(samples: np.ndarray) -> np.ndarray:
    loud = np.flatnonzero(np.abs(samples.astype(np.int32)) > TRIM_THRESHOLD)
    if loud.size == 0:
        raise ValueError("synthesized clip is silent")
    pad = round(TRIM_PAD * SAMPLE_RATE)
    return samples[max(0, int(loud[0]) - pad) : min(len(samples), int(loud[-1]) + pad + 1)]


def resample(samples: np.ndarray, source_rate: int, target_rate: int = SAMPLE_RATE) -> np.ndarray:
    """Band-limit and linearly resample float samples."""
    if source_rate == target_rate:
        return samples
    values = samples.astype(np.float64)
    if target_rate < source_rate:
        cutoff = 0.45 * target_rate / source_rate
        taps = np.arange(-50, 51)
        kernel = np.sinc(2.0 * cutoff * taps) * np.hamming(taps.size)
        values = np.convolve(values, kernel / kernel.sum(), mode="same")
    positions = np.arange(round(values.size * target_rate / source_rate)) * (
        source_rate / target_rate
    )
    return np.interp(positions, np.arange(values.size), values)


def read_clip(path: Path) -> np.ndarray:
    """Read a 16-bit PCM WAV as 16 kHz mono int16 samples."""
    with wave.open(str(path), "rb") as reader:
        if reader.getsampwidth() != 2:
            raise ValueError(f"{path.name}: only 16-bit PCM is supported")
        channels, rate = reader.getnchannels(), reader.getframerate()
        data = np.frombuffer(reader.readframes(reader.getnframes()), dtype="<i2")
    mono = data.reshape(-1, channels).mean(axis=1)
    converted = resample(mono, rate)
    return np.clip(np.round(converted), -32768, 32767).astype(np.int16)


def synthetic_clip(text: str, speaker_index: int) -> np.ndarray:
    """Deterministic speech-shaped tone whose length follows the text length."""
    characters = sum(not unicodedata.category(char).startswith(("P", "Z")) for char in text)
    duration = max(0.5, 0.12 * characters)
    position = np.arange(round(duration * SAMPLE_RATE)) / SAMPLE_RATE
    phase = 2.0 * np.pi * (110.0 + 45.0 * speaker_index) * position
    voiced = (
        np.sin(phase)
        + 0.42 * np.sin(2 * phase)
        + 0.22 * np.sin(3 * phase)
        + 0.11 * np.sin(5 * phase)
    )
    attack = np.minimum(1.0, position / 0.025)
    release = np.minimum(1.0, (duration - position) / 0.04)
    syllable = 0.72 + 0.28 * np.sin(2.0 * np.pi * 4.2 * position) ** 2
    signal = 0.24 * attack * release * syllable * voiced
    return np.round(np.clip(signal, -1.0, 1.0) * 32767.0).astype(np.int16)


@dataclass(frozen=True)
class Placement:
    utterance: Utterance
    scene_id: str
    occurrence: int
    start: int
    end: int


@dataclass(frozen=True)
class Composition:
    audio: np.ndarray
    placements: tuple[Placement, ...]
    scene_order: tuple[str, ...]


def compose(
    tier: Tier, scenes: Sequence[Scene], clips: dict[str, np.ndarray], seed: int
) -> Composition:
    """Place utterance clips on one timeline.

    A tier with ``fixed_scenes`` places exactly those scenes once, whatever the resulting
    length (an out-of-range length is reported, never padded with other scenes). Other tiers
    repeat seeded shuffles of *scenes* until the tier's minimum length is reached.
    """
    rng = random.Random(f"{seed}:{tier.name}")
    order: list[Scene] = []
    placements: list[Placement] = []
    occurrences: dict[str, int] = {}
    cursor = round(LEAD_SILENCE * SAMPLE_RATE)
    previous: Placement | None = None
    if tier.fixed_scenes:
        by_id = {scene.id: scene for scene in scenes}
        missing = [scene_id for scene_id in tier.fixed_scenes if scene_id not in by_id]
        if missing:
            raise ValueError(f"{tier.name} tier needs scenes {', '.join(missing)}")
        cycles: list[list[Scene]] = [[by_id[scene_id] for scene_id in tier.fixed_scenes]]
    else:
        cycles = []
    while cycles or (not tier.fixed_scenes and cursor < tier.minimum * SAMPLE_RATE):
        if cycles:
            cycle = cycles.pop()
        else:
            cycle = list(scenes)
            rng.shuffle(cycle)
        for scene in cycle:
            if not tier.fixed_scenes and cursor >= tier.minimum * SAMPLE_RATE:
                break
            occurrence = occurrences.get(scene.id, 0)
            occurrences[scene.id] = occurrence + 1
            order.append(scene)
            if previous is not None:
                cursor = previous.end + round(rng.uniform(1.0, 1.5) * SAMPLE_RATE)
            for index, utterance in enumerate(scene.utterances):
                clip = clips[utterance.id]
                if previous is not None and index > 0:
                    if utterance.overlap:
                        overlap = round(utterance.overlap * SAMPLE_RATE)
                        overlap = min(overlap, (previous.end - previous.start) // 2, clip.size // 2)
                        cursor = previous.end - overlap
                    elif utterance.pause_before is not None:
                        cursor = previous.end + round(utterance.pause_before * SAMPLE_RATE)
                    else:
                        cursor = previous.end + round(rng.uniform(0.3, 0.9) * SAMPLE_RATE)
                previous = Placement(utterance, scene.id, occurrence, cursor, cursor + clip.size)
                placements.append(previous)
            cursor = previous.end if previous is not None else cursor
    total = cursor + round(TAIL_SILENCE * SAMPLE_RATE)
    mix = np.zeros(total, dtype=np.int32)
    for placement in placements:
        mix[placement.start : placement.end] += clips[placement.utterance.id]
    audio = np.clip(mix, -32768, 32767).astype(np.int16)
    return Composition(audio, tuple(placements), tuple(scene.id for scene in order))


def _seconds(samples: int) -> float:
    return round(samples / SAMPLE_RATE, 7)


def ground_truth(script: Script, tier: Tier, seed: int, composition: Composition) -> dict[str, Any]:
    """Exclusive speaker turns: an overlapped region belongs to the speaker who starts in it."""
    placements = sorted(composition.placements, key=lambda item: (item.start, item.end))
    turns: list[dict[str, Any]] = []
    overlaps: list[dict[str, Any]] = []
    for index, placement in enumerate(placements):
        end = placement.end
        if index + 1 < len(placements) and placements[index + 1].start < end:
            following = placements[index + 1]
            end = following.start
            overlaps.append(
                {
                    "start": _seconds(following.start),
                    "end": _seconds(min(placement.end, following.end)),
                    "speakers": [placement.utterance.speaker, following.utterance.speaker],
                }
            )
        turns.append(
            {
                "start": _seconds(placement.start),
                "end": _seconds(end),
                "speaker": placement.utterance.speaker,
            }
        )
    words = [
        {
            "start": _seconds(placement.start),
            "end": _seconds(placement.end),
            "speaker": placement.utterance.speaker,
            "is_acknowledgement": True,
        }
        for placement in placements
        if placement.utterance.ack
    ]
    return {
        "schema_version": 1,
        "fixture_id": f"{script.script_id}-v{script.version}-{tier.name}-seed{seed}",
        "duration": _seconds(composition.audio.size),
        "sample_rate": SAMPLE_RATE,
        "total_samples": int(composition.audio.size),
        "license": script.license,
        "patterns": [
            "fictional_japanese_it_meeting",
            "technical_terms",
            "short_acknowledgement",
            "silence_and_pauses",
            "limited_overlap",
            f"{len({p.utterance.speaker for p in placements})}_speakers",
        ],
        "turns": turns,
        "words": words,
        "overlaps": overlaps,
        "utterances": [
            {
                "id": placement.utterance.id,
                "scene": placement.scene_id,
                "occurrence": placement.occurrence,
                "speaker": placement.utterance.speaker,
                "start": _seconds(placement.start),
                "end": _seconds(placement.end),
                "text": placement.utterance.text,
                "is_acknowledgement": placement.utterance.ack,
            }
            for placement in placements
        ],
    }


def write_wav(path: Path, samples: np.ndarray) -> None:
    with wave.open(str(path), "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(SAMPLE_RATE)
        writer.writeframes(samples.astype("<i2").tobytes())


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def write_outputs(
    directory: Path,
    script: Script,
    tier: Tier,
    seed: int,
    composition: Composition,
    synthesizer: dict[str, Any],
    voices: dict[str, Voice] | None,
) -> dict[str, Any]:
    directory.mkdir(parents=True, exist_ok=True)
    truth = ground_truth(script, tier, seed, composition)
    write_wav(directory / "corpus.wav", composition.audio)
    (directory / "ground_truth.json").write_text(
        json.dumps(truth, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    (directory / "reference.txt").write_text(
        "\n".join(item["text"] for item in truth["utterances"]) + "\n", encoding="utf-8"
    )
    placements = composition.placements
    unique_ids = {placement.utterance.id for placement in placements}
    speakers = sorted({placement.utterance.speaker for placement in placements})
    duration = truth["duration"]
    manifest: dict[str, Any] = {
        "schema_version": 1,
        "generator": {
            "name": "tools/generate_benchmark_corpus_fixture.py",
            "version": GENERATOR_VERSION,
            "python": platform.python_version(),
            "numpy": np.__version__,
        },
        "script": {"id": script.script_id, "version": script.version, "sha256": script.sha256},
        "seed": seed,
        "tier": {
            "name": tier.name,
            "minimum_seconds": tier.minimum,
            "maximum_seconds": tier.maximum,
            "within_range": tier.minimum <= duration <= tier.maximum,
        },
        "synthesizer": synthesizer,
        "speakers": {
            speaker: {
                "role": script.speakers[speaker],
                **(
                    {"voice": voices[speaker].name, "engine": voices[speaker].engine}
                    if voices
                    else {"voice": f"synthetic-tone-{speaker}", "engine": "synthetic"}
                ),
            }
            for speaker in speakers
        },
        "audio": {
            "sample_rate": SAMPLE_RATE,
            "channels": 1,
            "sample_width_bytes": 2,
            "samples": int(composition.audio.size),
            "duration_seconds": duration,
        },
        "content": {
            "scene_order": list(composition.scene_order),
            "unique_scene_count": len(set(composition.scene_order)),
            "repeated_for_load": len(composition.scene_order) > len(set(composition.scene_order)),
            "utterance_count": len(placements),
            "unique_utterance_count": len(unique_ids),
            "acknowledgement_count": len(truth["words"]),
            "overlap_count": len(truth["overlaps"]),
            "overlap_seconds": round(sum(o["end"] - o["start"] for o in truth["overlaps"]), 6),
        },
        "cer_valid": synthesizer["engine"] != "synthetic",
        "files": {
            name: _sha256(directory / name)
            for name in ("corpus.wav", "ground_truth.json", "reference.txt")
        },
    }
    (directory / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    return manifest


PowerShellRunner = Callable[[list[str]], None]


def run_powershell(arguments: list[str]) -> None:
    subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(POWERSHELL_HELPER),
            *arguments,
        ],
        check=True,
    )


def list_windows_voices(runner: PowerShellRunner, work: Path) -> tuple[list[Voice], dict[str, Any]]:
    out = work / "voices.json"
    runner(["-Mode", "list", "-OutJson", str(out)])
    payload = json.loads(out.read_text(encoding="utf-8-sig"))
    raw_voices = payload.get("voices") or []
    if isinstance(raw_voices, dict):
        raw_voices = [raw_voices]
    voices = [
        Voice(str(item["engine"]), str(item["name"]), str(item.get("gender", "")))
        for item in raw_voices
    ]
    return voices, dict(payload.get("environment") or {})


def windows_clips(
    scenes: Sequence[Scene], voices: dict[str, Voice], runner: PowerShellRunner, work: Path
) -> dict[str, np.ndarray]:
    utterances = [utterance for scene in scenes for utterance in scene.utterances]
    requests = [
        {
            "id": utterance.id,
            "engine": voices[utterance.speaker].engine,
            "voice": voices[utterance.speaker].name,
            "text": utterance.text,
        }
        for utterance in utterances
    ]
    request_path = work / "requests.json"
    request_path.write_text(json.dumps(requests, ensure_ascii=False), encoding="utf-8")
    clip_dir = work / "clips"
    runner(
        [
            "-Mode",
            "synthesize",
            "-OutJson",
            str(work / "synthesis.json"),
            "-Requests",
            str(request_path),
            "-OutDir",
            str(clip_dir),
        ]
    )
    return {u.id: trim_silence(read_clip(clip_dir / f"{u.id}.wav")) for u in utterances}


def synthetic_clips(scenes: Sequence[Scene], speakers: Sequence[str]) -> dict[str, np.ndarray]:
    index = {speaker: position for position, speaker in enumerate(speakers)}
    return {
        utterance.id: trim_silence(synthetic_clip(utterance.text, index[utterance.speaker]))
        for scene in scenes
        for utterance in scene.utterances
    }


def generate(
    tiers: Sequence[str],
    engine: str,
    output: Path,
    seed: int = DEFAULT_SEED,
    max_speakers: int = MAX_SPEAKERS,
    explicit_voices: dict[str, str] | None = None,
    runner: PowerShellRunner = run_powershell,
) -> list[dict[str, Any]]:
    script = load_script()
    all_speakers = sorted(script.speakers)
    voices: dict[str, Voice] | None = None
    with tempfile.TemporaryDirectory(prefix="utteran-corpus-") as temporary:
        work = Path(temporary)
        if engine == "windows":
            installed, environment = list_windows_voices(runner, work)
            voices = assign_voices(installed, all_speakers, explicit_voices, max_speakers)
            speakers = sorted(voices)
            scenes = eligible_scenes(script, speakers)
            clips = windows_clips(scenes, voices, runner, work)
            synthesizer: dict[str, Any] = {
                "engine": "windows",
                **environment,
                "note": "Windows TTS output can change after OS or voice updates; "
                "compare manifest SHA-256 before treating two runs as identical audio.",
            }
        elif engine == "synthetic":
            count = min(max(max_speakers, MIN_SPEAKERS), MAX_SPEAKERS)
            speakers = all_speakers[:count]
            scenes = eligible_scenes(script, speakers)
            clips = synthetic_clips(scenes, speakers)
            synthesizer = {
                "engine": "synthetic",
                "note": "Harmonic tones, not speech: valid for timeline/DER plumbing only.",
            }
        else:
            raise ValueError(f"unknown engine: {engine}")
        manifests = []
        for name in tiers:
            tier = TIERS[name]
            composition = compose(tier, scenes, clips, seed)
            manifests.append(
                write_outputs(
                    output / f"{name}-{engine}",
                    script,
                    tier,
                    seed,
                    composition,
                    synthesizer,
                    voices,
                )
            )
    return manifests


def _parse_voices(value: str) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for item in filter(None, (part.strip() for part in value.split(","))):
        speaker, separator, name = item.partition("=")
        if not separator or not name.strip():
            raise argparse.ArgumentTypeError("--voices takes S1=Voice Name,S2=...")
        mapping[speaker.strip()] = name.strip()
    return mapping


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tier", choices=[*TIERS, "all"], default="short")
    parser.add_argument(
        "--engine", choices=["windows", "synthetic"], default="windows", help="audio source"
    )
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--max-speakers", type=int, default=MAX_SPEAKERS)
    parser.add_argument("--voices", type=_parse_voices, default=None)
    parser.add_argument("--list-voices", action="store_true")
    args = parser.parse_args(argv)
    if args.engine == "windows" and sys.platform != "win32":
        print(
            "NOT_RUN: Windows TTS is unavailable on this platform. "
            "Use --engine synthetic only for timeline/DER plumbing.",
            file=sys.stderr,
        )
        return 2
    try:
        if args.list_voices:
            with tempfile.TemporaryDirectory(prefix="utteran-corpus-") as temporary:
                installed, _environment = list_windows_voices(run_powershell, Path(temporary))
            for voice in installed:
                print(f"{voice.engine}\t{voice.name}\t{voice.gender}\tpersona={voice.persona}")
            return 0
        tiers = list(TIERS) if args.tier == "all" else [args.tier]
        manifests = generate(
            tiers, args.engine, args.output_dir, args.seed, args.max_speakers, args.voices
        )
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    out_of_range = False
    for manifest in manifests:
        tier = manifest["tier"]
        print(
            f"{tier['name']}: {manifest['audio']['duration_seconds']:.1f}s, "
            f"{len(manifest['speakers'])} speakers, "
            f"repeated_for_load={manifest['content']['repeated_for_load']}, "
            f"corpus.wav sha256={manifest['files']['corpus.wav']}"
        )
        if not tier["within_range"]:
            out_of_range = True
            print(
                f"OUT_OF_RANGE: {tier['name']} is {manifest['audio']['duration_seconds']:.1f}s, "
                f"outside {tier['minimum_seconds']:g}-{tier['maximum_seconds']:g}s; "
                "do not use it as a valid tier (manifest tier.within_range=false).",
                file=sys.stderr,
            )
    return 1 if out_of_range else 0


if __name__ == "__main__":
    raise SystemExit(main())
