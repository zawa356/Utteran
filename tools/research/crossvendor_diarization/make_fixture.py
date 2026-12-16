"""Build a non-confidential multi-speaker Japanese PoC fixture for R-DIA.

The only input is the repository's synthetic Japanese TTS reading
``tests/fixtures/benchmark/japanese_reference.wav``. Pseudo speakers are derived from it by
shifting pitch and formants with ffmpeg (``asetrate`` + ``aresample`` + ``atempo``), so the
fixture contains no recording of a real person. The result is deliberately a *proxy*: the
derived voices are easier to separate than real speakers and every voice shares the same
prosody. It is useful to prove the plumbing (time axis, overlap, speaker count, result type),
not to rank engines by DER. Use the #13 corpus for that once it exists.

Outputs ``<out>/rdia_ja_mix.wav`` (16 kHz mono PCM16) and ``<out>/rdia_ja_mix_truth.json``.
The truth JSON has ``turns`` (may overlap) and ``exclusive_turns`` (overlap removed) in the
``DiarizationGroundTruth`` schema v1 shape, so ``utteran.diarization_quality`` can read the
exclusive view directly.
"""

from __future__ import annotations

import argparse
import itertools
import json
import subprocess
import tempfile
import wave
from array import array
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "tests" / "fixtures" / "benchmark" / "japanese_reference.wav"
SAMPLE_RATE = 16_000

# speaker -> (asetrate factor, atempo compensation); 1.0 keeps the source voice.
VOICES: dict[str, tuple[float, float]] = {
    "REF_A": (1.0, 1.0),
    "REF_B": (1.32, 1 / 1.32),
    "REF_C": (0.78, 1 / 0.78),
}

# (speaker, source start, source end, placement start). Source spans are cut from the
# 25.8 s reading; placements create turn-taking, a short reply, a 1.5 s two-speaker overlap,
# a long monologue, and trailing silence.
LAYOUT: list[tuple[str, float, float, float]] = [
    ("REF_A", 0.0, 4.5, 0.5),
    ("REF_B", 4.5, 8.0, 5.3),
    ("REF_C", 8.0, 9.2, 9.1),
    ("REF_A", 9.2, 13.0, 10.6),
    ("REF_B", 13.0, 16.5, 12.9),  # overlaps the end of the previous REF_A turn
    ("REF_C", 16.5, 25.0, 17.2),  # long monologue
    ("REF_A", 0.5, 2.0, 26.4),  # short closing remark, then trailing silence
]
DURATION = 30.0
FRAME = 0.02
RMS_THRESHOLD = 0.012
MIN_GAP = 0.25


def _read_pcm(path: Path) -> array[int]:
    with wave.open(str(path), "rb") as source:
        if (source.getnchannels(), source.getsampwidth(), source.getframerate()) != (
            1,
            2,
            SAMPLE_RATE,
        ):
            raise ValueError(f"{path.name}: expected 16 kHz mono PCM16")
        samples = array("h")
        samples.frombytes(source.readframes(source.getnframes()))
        return samples


def _voice(source: Path, speaker: str, workdir: Path) -> array[int]:
    rate, tempo = VOICES[speaker]
    if rate == 1.0:
        return _read_pcm(source)
    target = workdir / f"{speaker}.wav"
    graph = f"asetrate={round(SAMPLE_RATE * rate)},aresample={SAMPLE_RATE},atempo={tempo:.6f}"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-i",
            str(source),
            "-af",
            graph,
            "-ac",
            "1",
            "-ar",
            str(SAMPLE_RATE),
            "-c:a",
            "pcm_s16le",
            str(target),
        ],
        check=True,
    )
    return _read_pcm(target)


def _speech_intervals(samples: array[int], offset: float) -> list[tuple[float, float]]:
    """Energy VAD over one placed chunk; returns absolute speech intervals."""
    size = round(FRAME * SAMPLE_RATE)
    voiced: list[tuple[float, float]] = []
    for index in range(0, len(samples), size):
        frame = samples[index : index + size]
        if not frame:
            break
        rms = (sum(value * value for value in frame) / len(frame)) ** 0.5 / 32768.0
        if rms >= RMS_THRESHOLD:
            start = offset + index / SAMPLE_RATE
            end = offset + (index + len(frame)) / SAMPLE_RATE
            if voiced and start - voiced[-1][1] < MIN_GAP:
                voiced[-1] = (voiced[-1][0], end)
            else:
                voiced.append((start, end))
    return [(round(start, 3), round(end, 3)) for start, end in voiced]


def exclusive_view(turns: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop every region where two or more reference speakers are active."""
    edges = sorted({edge for turn in turns for edge in (turn["start"], turn["end"])})
    pieces: list[dict[str, Any]] = []
    for start, end in itertools.pairwise(edges):
        mid = (start + end) / 2
        active = [turn["speaker"] for turn in turns if turn["start"] <= mid < turn["end"]]
        if len(active) != 1:
            continue
        if pieces and pieces[-1]["speaker"] == active[0] and pieces[-1]["end"] == start:
            pieces[-1]["end"] = end
        else:
            pieces.append({"start": start, "end": end, "speaker": active[0]})
    return pieces


def build(out_dir: Path, source: Path = SOURCE) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    mix = [0] * round(DURATION * SAMPLE_RATE)
    turns: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="rdia-") as tmp:
        voices = {speaker: _voice(source, speaker, Path(tmp)) for speaker in VOICES}
    for speaker, src_start, src_end, placed in LAYOUT:
        chunk = voices[speaker][round(src_start * SAMPLE_RATE) : round(src_end * SAMPLE_RATE)]
        first = round(placed * SAMPLE_RATE)
        for index, value in enumerate(chunk):
            mix[first + index] += value
        turns.extend(
            {"start": start, "end": end, "speaker": speaker}
            for start, end in _speech_intervals(chunk, placed)
        )
    peak = max(1, max(abs(value) for value in mix))
    scale = min(1.0, 30000 / peak)
    pcm = array("h", (round(value * scale) for value in mix))
    wav_path = out_dir / "rdia_ja_mix.wav"
    with wave.open(str(wav_path), "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(SAMPLE_RATE)
        target.writeframes(pcm.tobytes())
    turns.sort(key=lambda turn: (turn["start"], turn["speaker"]))
    truth = {
        "schema_version": 1,
        "fixture_id": "rdia-ja-pseudo-speakers-v1",
        "duration": DURATION,
        "license": "Derived from the repository's synthetic TTS fixture; repository license",
        "source": "tests/fixtures/benchmark/japanese_reference.wav",
        "voices": {speaker: {"asetrate": r, "atempo": t} for speaker, (r, t) in VOICES.items()},
        "turns": turns,
        "exclusive_turns": exclusive_view(turns),
        "words": [],
    }
    truth_path = out_dir / "rdia_ja_mix_truth.json"
    truth_path.write_text(json.dumps(truth, indent=2) + "\n", encoding="utf-8")
    return wav_path, truth_path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    for path in build(args.out):
        print(path)


if __name__ == "__main__":
    main()
