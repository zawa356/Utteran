"""Validate a #116 benchmark corpus directory before any result is compared against it.

The corpus layout is the output of ``tools/generate_benchmark_corpus_fixture.py`` (#116,
reference ``3de47f88``): ``manifest.json``, ``corpus.wav``, ``ground_truth.json`` and
``reference.txt`` in one directory. Only those four relative names are read; nothing is
downloaded and no other path is followed (symlinks are refused).

Checks: manifest schema/generator/script/seed/tier/engine/speakers/audio/content fields,
SHA-256 of every file against the manifest, WAV header (16 kHz, mono, 16-bit PCM, not
compressed) and real sample count, ground-truth sample timeline (every time inside the
audio and on the 16 kHz grid, exclusive turns), reference text consistency with the
ground-truth utterances (compared in memory, never output), ``cer_valid`` and
``repeated_for_load`` consistency, distinct voice personas, tier bounds and whether the
length is inside them. Any unknown or inconsistent value is an error, never a default.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import math
import re
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tools.research.benchmark_evaluation import FIXTURE_SCHEMA
from utteran.diarization_quality import DiarizationGroundTruth

FILES = ("manifest.json", "corpus.wav", "ground_truth.json", "reference.txt")
HASHED_FILES = ("corpus.wav", "ground_truth.json", "reference.txt")
SAMPLE_RATE = 16_000
#: #116 tier table (generator version 1). Unknown tiers are refused, not guessed.
TIERS: dict[str, tuple[float, float]] = {
    "short": (60.0, 120.0),
    "10min": (600.0, 720.0),
    "60min": (3600.0, 3900.0),
}
GENERATOR_NAME = "tools/generate_benchmark_corpus_fixture.py"
GENERATOR_VERSIONS = frozenset({"1"})
ENGINES = frozenset({"windows", "synthetic"})
MIN_DISTINCT_PERSONAS = 3
GRID_TOLERANCE_SAMPLES = 0.01
TIMELINE_TOLERANCE_SECONDS = 1e-6
MAX_JSON_BYTES = 64 * 1024 * 1024
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class FixtureError(ValueError):
    """Validation stopped early; ``code`` is a fixed, value-free reason."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class FixtureIdentity:
    """Public, value-free description of a validated corpus."""

    fixture_id: str
    fixture_digest: str  # SHA-256 of manifest.json, which pins every file digest
    audio_sha256: str
    script_sha256: str
    generator_version: str
    seed: int
    tier: str
    tier_within_range: bool
    engine: str
    speech: bool
    cer_valid: bool
    der_quality_evidence: bool
    repeated_for_load: bool
    audio_seconds: float
    samples: int
    speaker_count: int
    distinct_voice_personas: int
    utterance_count: int
    acknowledgement_count: int
    overlap_count: int
    overlap_seconds: float

    @property
    def purposes(self) -> tuple[str, ...]:
        """What the corpus is valid evidence for (and, by omission, what it is not)."""
        purposes = ["pipeline_timeline", "der_plumbing"]
        if self.cer_valid:
            purposes.append("cer_synthetic_speech")
        if self.repeated_for_load:
            purposes.append("processing_load")
        return tuple(purposes)

    def as_dict(self) -> dict[str, Any]:
        return {
            "fixture_id": self.fixture_id,
            "fixture_digest": self.fixture_digest,
            "audio_sha256": self.audio_sha256,
            "script_sha256": self.script_sha256,
            "generator_version": self.generator_version,
            "seed": self.seed,
            "tier": self.tier,
            "tier_within_range": self.tier_within_range,
            "engine": self.engine,
            "speech": self.speech,
            "cer_valid": self.cer_valid,
            "der_quality_evidence": self.der_quality_evidence,
            "repeated_for_load": self.repeated_for_load,
            "audio_seconds": self.audio_seconds,
            "samples": self.samples,
            "speaker_count": self.speaker_count,
            "distinct_voice_personas": self.distinct_voice_personas,
            "utterance_count": self.utterance_count,
            "acknowledgement_count": self.acknowledgement_count,
            "overlap_count": self.overlap_count,
            "overlap_seconds": self.overlap_seconds,
            "purposes": list(self.purposes),
            "files": list(FILES),
        }


@dataclass(frozen=True)
class LoadedFixture:
    """A validated corpus. ``ground_truth`` and ``reference_lines`` are private (never output)."""

    identity: FixtureIdentity
    ground_truth: DiarizationGroundTruth
    overlaps: tuple[tuple[float, float], ...]
    reference_lines: tuple[str, ...] = field(repr=False)


@dataclass
class FixtureValidation:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    fixture: LoadedFixture | None = None

    @property
    def valid(self) -> bool:
        return not self.errors and self.fixture is not None

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema": FIXTURE_SCHEMA,
            "status": "VALID" if self.valid else "INVALID",
            "errors": sorted(set(self.errors)),
            "warnings": sorted(set(self.warnings)),
            "fixture": None if self.fixture is None else self.fixture.identity.as_dict(),
        }


def voice_persona(name: str) -> str:
    """Voice identity across engines (#116 rule: ``Haruka Desktop`` == OneCore ``Haruka``)."""
    value = name.casefold().removeprefix("microsoft ").strip()
    value = value.removesuffix(" desktop").strip()
    return value.split(" - ")[0].strip()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _file(root: Path, name: str) -> Path:
    path = root / name
    if path.is_symlink():
        raise FixtureError(f"symlink_refused:{name}")
    if not path.is_file():
        raise FixtureError(f"file_missing:{name}")
    return path


def _json(path: Path, name: str) -> dict[str, Any]:
    if path.stat().st_size > MAX_JSON_BYTES:
        raise FixtureError(f"file_too_large:{name}")
    try:
        payload = json.loads(path.read_bytes().decode("utf-8"), parse_constant=_no_constant)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        raise FixtureError(f"json_invalid:{name}") from None
    if not isinstance(payload, dict):
        raise FixtureError(f"json_invalid:{name}")
    return payload


def _no_constant(_value: str) -> Any:
    raise ValueError("NaN/Infinity are not accepted")


def _number(value: Any, code: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise FixtureError(code)
    return float(value)


def _integer(value: Any, code: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise FixtureError(code)
    return int(value)


def _mapping(value: Any, code: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise FixtureError(code)
    return value


def _wav_frames(path: Path) -> int:
    """Header check plus the real number of frames present in the data chunk."""
    try:
        with wave.open(str(path), "rb") as reader:
            if (
                reader.getcomptype() != "NONE"
                or reader.getnchannels() != 1
                or reader.getsampwidth() != 2
                or reader.getframerate() != SAMPLE_RATE
            ):
                raise FixtureError("wav_format_unsupported")
            declared = reader.getnframes()
            present = 0
            while chunk := reader.readframes(1 << 18):
                present += len(chunk) // 2
    except (wave.Error, EOFError):
        raise FixtureError("wav_unreadable") from None
    if present != declared:
        raise FixtureError("wav_truncated")
    return present


def validate_fixture(root: Path) -> FixtureValidation:
    """Validate the corpus in *root*; errors are fixed codes, never values or paths."""
    result = FixtureValidation()
    try:
        _validate(root, result)
    except FixtureError as exc:
        result.errors.append(exc.code)
        result.fixture = None
    if result.errors:
        result.fixture = None
    return result


def _validate(root: Path, result: FixtureValidation) -> None:
    if root.is_symlink() or not root.is_dir():
        raise FixtureError("fixture_root_not_directory")
    paths = {name: _file(root, name) for name in FILES}
    manifest_bytes = paths["manifest.json"].read_bytes()
    manifest = _json(paths["manifest.json"], "manifest.json")
    errors = result.errors

    if manifest.get("schema_version") != 1:
        raise FixtureError("manifest_schema_unsupported")
    generator = _mapping(manifest.get("generator"), "manifest_generator_missing")
    generator_version = str(generator.get("version"))
    if generator.get("name") != GENERATOR_NAME or generator_version not in GENERATOR_VERSIONS:
        raise FixtureError("generator_unknown")
    script = _mapping(manifest.get("script"), "manifest_script_missing")
    script_sha = str(script.get("sha256", ""))
    if not _SHA256.match(script_sha) or not script.get("id") or not script.get("version"):
        raise FixtureError("manifest_script_invalid")
    seed = _integer(manifest.get("seed"), "manifest_seed_invalid")

    # File digests first: a mismatch means every other comparison is meaningless.
    files = _mapping(manifest.get("files"), "manifest_files_missing")
    if set(files) != set(HASHED_FILES):
        raise FixtureError("manifest_files_unexpected")
    digests = {name: _sha256(paths[name]) for name in HASHED_FILES}
    for name in HASHED_FILES:
        expected = files.get(name)
        if not isinstance(expected, str) or not _SHA256.match(expected):
            errors.append(f"manifest_digest_invalid:{name}")
        elif expected != digests[name]:
            errors.append(f"sha256_mismatch:{name}")

    tier_block = _mapping(manifest.get("tier"), "manifest_tier_missing")
    tier = str(tier_block.get("name"))
    if tier not in TIERS:
        raise FixtureError("tier_unknown")
    minimum, maximum = TIERS[tier]
    if (
        _number(tier_block.get("minimum_seconds"), "tier_bounds_invalid") != minimum
        or _number(tier_block.get("maximum_seconds"), "tier_bounds_invalid") != maximum
    ):
        errors.append("tier_bounds_mismatch")

    synthesizer = _mapping(manifest.get("synthesizer"), "manifest_synthesizer_missing")
    engine = str(synthesizer.get("engine"))
    if engine not in ENGINES:
        raise FixtureError("engine_unknown")

    audio = _mapping(manifest.get("audio"), "manifest_audio_missing")
    if (
        audio.get("sample_rate") != SAMPLE_RATE
        or audio.get("channels") != 1
        or audio.get("sample_width_bytes") != 2
    ):
        errors.append("manifest_audio_format_unsupported")
    samples = _integer(audio.get("samples"), "manifest_samples_invalid")
    duration = _number(audio.get("duration_seconds"), "manifest_duration_invalid")
    frames = _wav_frames(paths["corpus.wav"])
    if frames != samples:
        errors.append("wav_sample_count_mismatch")
    if samples <= 0 or abs(duration - samples / SAMPLE_RATE) > TIMELINE_TOLERANCE_SECONDS:
        errors.append("duration_sample_mismatch")
    within = minimum <= duration <= maximum
    if tier_block.get("within_range") is not within:
        errors.append("tier_within_range_inconsistent")
    if not within:
        result.warnings.append("tier_out_of_range")

    speakers = _mapping(manifest.get("speakers"), "manifest_speakers_missing")
    personas: list[str] = []
    for speaker in speakers.values():
        entry = _mapping(speaker, "manifest_speakers_invalid")
        if entry.get("engine") is None or not isinstance(entry.get("voice"), str):
            raise FixtureError("manifest_speakers_invalid")
        if (engine == "synthetic") != (entry.get("engine") == "synthetic"):
            errors.append("speaker_engine_inconsistent")
        personas.append(voice_persona(str(entry["voice"])))
    distinct = len(set(personas))
    if distinct != len(personas):
        errors.append("voice_persona_duplicate")
    if len(personas) < MIN_DISTINCT_PERSONAS:
        errors.append("too_few_speakers")

    content = _mapping(manifest.get("content"), "manifest_content_missing")
    order = content.get("scene_order")
    if not isinstance(order, list) or not order:
        raise FixtureError("manifest_scene_order_invalid")
    repeated = len(order) > len(set(map(str, order)))
    if content.get("repeated_for_load") is not repeated:
        errors.append("repeated_for_load_inconsistent")
    if manifest.get("cer_valid") is not (engine != "synthetic"):
        errors.append("cer_valid_inconsistent")

    truth_payload = _json(paths["ground_truth.json"], "ground_truth.json")
    try:
        truth = DiarizationGroundTruth.from_dict(truth_payload)
    except (KeyError, TypeError, ValueError):
        raise FixtureError("ground_truth_invalid") from None
    if truth_payload.get("sample_rate") != SAMPLE_RATE:
        errors.append("ground_truth_sample_rate_mismatch")
    if truth_payload.get("total_samples") != samples:
        errors.append("ground_truth_sample_count_mismatch")
    if abs(truth.duration - duration) > TIMELINE_TOLERANCE_SECONDS:
        errors.append("ground_truth_duration_mismatch")
    expected_id = f"{script.get('id')}-v{script.get('version')}-{tier}-seed{seed}"
    fixture_id = str(truth_payload.get("fixture_id"))
    if fixture_id != expected_id:
        errors.append("fixture_id_mismatch")

    overlaps = _intervals(truth_payload.get("overlaps"), duration, "overlap", errors)
    utterances = truth_payload.get("utterances")
    if not isinstance(utterances, list) or not utterances:
        raise FixtureError("ground_truth_utterances_missing")
    texts: list[str] = []
    utterance_speakers: set[str] = set()
    for utterance in utterances:
        if not isinstance(utterance, dict) or not isinstance(utterance.get("text"), str):
            raise FixtureError("ground_truth_utterances_invalid")
        texts.append(utterance["text"])
        utterance_speakers.add(str(utterance.get("speaker")))
    _intervals(utterances, duration, "utterance", errors)
    times = [t for turn in truth.turns for t in (turn.start, turn.end)]
    times += [t for word in truth.words for t in (word.start, word.end)]
    if any(abs(t * SAMPLE_RATE - round(t * SAMPLE_RATE)) > GRID_TOLERANCE_SAMPLES for t in times):
        errors.append("ground_truth_off_sample_grid")
    ordered = sorted(truth.turns, key=lambda turn: (turn.start, turn.end))
    if any(
        left.end > right.start + TIMELINE_TOLERANCE_SECONDS
        for left, right in itertools.pairwise(ordered)
    ):
        errors.append("ground_truth_turns_not_exclusive")
    if utterance_speakers != set(speakers):
        errors.append("ground_truth_speakers_mismatch")

    reference_raw = paths["reference.txt"].read_bytes()
    try:
        reference_lines = tuple(reference_raw.decode("utf-8").splitlines())
    except UnicodeDecodeError:
        raise FixtureError("reference_text_invalid") from None
    if list(reference_lines) != texts:
        errors.append("reference_text_mismatch")
    if any(not line.strip() for line in reference_lines):
        errors.append("reference_text_empty_line")

    counts = {
        "utterance_count": len(utterances),
        "acknowledgement_count": len(truth.words),
        "overlap_count": len(overlaps),
    }
    for key, actual in counts.items():
        if content.get(key) != actual:
            errors.append(f"content_count_mismatch:{key}")
    overlap_seconds = round(sum(end - start for start, end in overlaps), 6)

    if errors:
        return
    result.fixture = LoadedFixture(
        identity=FixtureIdentity(
            fixture_id=fixture_id,
            fixture_digest=hashlib.sha256(manifest_bytes).hexdigest(),
            audio_sha256=digests["corpus.wav"],
            script_sha256=script_sha,
            generator_version=generator_version,
            seed=seed,
            tier=tier,
            tier_within_range=within,
            engine=engine,
            speech=engine != "synthetic",
            cer_valid=engine != "synthetic",
            # TTS speech is still not a real meeting: DER is never real-quality evidence here.
            der_quality_evidence=False,
            repeated_for_load=repeated,
            audio_seconds=duration,
            samples=samples,
            speaker_count=len(speakers),
            distinct_voice_personas=distinct,
            utterance_count=len(utterances),
            acknowledgement_count=len(truth.words),
            overlap_count=len(overlaps),
            overlap_seconds=overlap_seconds,
        ),
        ground_truth=truth,
        overlaps=tuple(overlaps),
        reference_lines=reference_lines,
    )


def _intervals(
    raw: Any, duration: float, name: str, errors: list[str]
) -> list[tuple[float, float]]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise FixtureError(f"ground_truth_{name}s_invalid")
    intervals: list[tuple[float, float]] = []
    for item in raw:
        if not isinstance(item, dict):
            raise FixtureError(f"ground_truth_{name}s_invalid")
        start = _number(item.get("start"), f"ground_truth_{name}s_invalid")
        end = _number(item.get("end"), f"ground_truth_{name}s_invalid")
        if start < 0.0 or start >= end or end > duration + TIMELINE_TOLERANCE_SECONDS:
            errors.append(f"ground_truth_{name}_outside_timeline")
            continue
        for value in (start, end):
            if abs(value * SAMPLE_RATE - round(value * SAMPLE_RATE)) > GRID_TOLERANCE_SAMPLES:
                errors.append("ground_truth_off_sample_grid")
        intervals.append((start, end))
    return intervals
