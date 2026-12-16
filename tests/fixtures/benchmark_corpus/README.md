# Long multi-speaker Japanese benchmark corpus (#13)

`meeting_script_v1.json` is an original, fictional Japanese IT meeting script (10 scenes, about
3,900 characters, speakers S1–S5 by role only, technical terms, short acknowledgements, pauses
and limited overlaps). It contains no real people, products, companies, recordings or internal
information and is covered by the repository license. Only the script, generator and tests are
committed; generated WAV files are written to the git-ignored `output/benchmark_corpus/`.

`tools/generate_benchmark_corpus_fixture.py` synthesizes each utterance separately, trims
leading/trailing silence, and places the clips on one 16 kHz mono 16-bit PCM timeline. The
speaker timeline and reference text are computed from those placed sample counts.

| tier | length | content |
|---|---|---|
| `short` | 60–120 s | scene `sc01` (3 speakers), script order, no repetition |
| `10min` | 600–720 s | all scenes the available voices allow, seeded order; repeats scenes when unique content runs out |
| `60min` | 3600–3900 s | same scenes in seeded cycles; **scene repetition is for processing load only** |

`manifest.json` records `content.repeated_for_load` and `scene_order`, so repeated audio is
never mistaken for 60 minutes of distinct speech.

`short` is always scene `sc01` placed once; it is never padded with other scenes. If a tier's
measured length falls outside its range (for example a fast TTS voice making `sc01` shorter than
60 s), `manifest.json` sets `tier.within_range: false`, the command prints `OUT_OF_RANGE` and
exits 1. Such output is not a valid tier.

## Generate (Windows, local TTS)

```powershell
uv run python tools/generate_benchmark_corpus_fixture.py --list-voices
uv run python tools/generate_benchmark_corpus_fixture.py --tier all
# optional explicit mapping (each speaker must be a different voice persona)
uv run python tools/generate_benchmark_corpus_fixture.py --tier short --voices "S1=Microsoft Ayumi,S2=Microsoft Haruka,S3=Microsoft Ichiro"
```

Voices come from installed ja-JP System.Speech (SAPI) and OneCore voices through
`tools/generate_benchmark_corpus_fixture.ps1`; no network, cloud API or model download is used.
`Haruka Desktop` (SAPI) and OneCore `Haruka` count as one persona. Each speaker gets a different
persona; with fewer than 3 personas generation fails instead of reusing one voice. With 3 personas
only the 3-speaker scenes (`sc01`–`sc06`) are used; scenes with S4/S5 need 4/5 personas.
Windows TTS output may change after OS or voice updates, so runs are not guaranteed to be
bit-identical across machines; compare the SHA-256 values in `manifest.json`.

## Synthetic tones (any OS)

```bash
uv run python tools/generate_benchmark_corpus_fixture.py --engine synthetic --tier all
```

Deterministic, bit-reproducible harmonic tones with one pitch per speaker and lengths derived from
the text. This is not speech: use it only for timeline/DER plumbing and processing load. Its
`manifest.json` sets `cer_valid: false`, and its DER is not evidence of real meeting quality.

## Outputs and how to measure (existing commands)

Each `output/benchmark_corpus/<tier>-<engine>/` contains:

- `corpus.wav` — benchmark input.
- `reference.txt` — one utterance per line in start order, for CER.
- `ground_truth.json` — `utteran eval` schema v1: exclusive `turns`, acknowledgement `words`,
  plus `overlaps` (both speakers), `utterances` (id/scene/speaker/start/end/text),
  `sample_rate` and `total_samples`. In an overlap the exclusive turn belongs to the speaker who
  starts in it, so a single-label hypothesis has at most `content.overlap_seconds` of unavoidable error.
- `manifest.json` — script id/version/SHA-256, seed, tier range, voices and engines, OS and
  System.Speech versions, generator version, content counts and file SHA-256 values.

```powershell
uv run utteran benchmark --audio output/benchmark_corpus/10min-windows/corpus.wav --reference-text output/benchmark_corpus/10min-windows/reference.txt
uv run utteran eval output/benchmark_corpus/10min-windows/ground_truth.json <transcript>.json
```

Use a separate tier for each length. `benchmark --durations` cuts a WAV prefix while
`reference.txt` covers the whole file, so CER is only valid for `full`.
