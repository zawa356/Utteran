# Long multi-speaker benchmark corpus (#13)

Reproducible Japanese meeting audio plus ground truth for ASR (CER) and diarization (DER)
measurements at three lengths. Only the script, generator, and tests are committed; generated
WAV files go to the ignored `output/benchmark_corpus/<tier>/` folder.

| Tier | Target | Speakers | Content |
|---|---|---|---|
| `short` | 60–120 s | 3 | One fixed stand-up topic |
| `10min` | 540–720 s | 4 | All 10 topic templates once, then a few reused with other slot values |
| `60min` | 3240–4320 s | 4 | Templates reused in seeded order with seeded slot values; many lines recur verbatim (`distinct_text_ratio` ≈ 0.24) only to reach the load |

`script_v1.json` is an original, fictional IT meeting (no real people, companies, or incidents;
speakers are roles). It contains technical terms, short acknowledgements, pauses between agenda
items, and limited overlap: an acknowledgement or interjection may start up to 0.35 s before
the previous utterance ends, never more than half of its own length.

## Generate on Windows (real speech)

Uses only local Windows voices (System.Speech Desktop voices, plus OneCore voices under Windows
PowerShell 5.1). No cloud or paid API. Each speaker must get a different voice persona; the
script fails instead of reusing one voice for two speakers (`Microsoft Haruka Desktop` and the
OneCore `Microsoft Haruka` count as the same persona). The default ja-JP voices Ichiro, Haruka,
Sayaka, and Ayumi cover four speakers.

```powershell
powershell.exe -File tools/generate_benchmark_corpus_fixture.ps1 -ListVoices
uv run python tools/generate_benchmark_corpus.py plan --tier 10min --seed 1
powershell.exe -File tools/generate_benchmark_corpus_fixture.ps1 -Dir output/benchmark_corpus/10min
uv run python tools/generate_benchmark_corpus.py assemble --dir output/benchmark_corpus/10min
```

Use `-Voices "S1=Microsoft Ichiro","S2=Microsoft Sayaka",...` to choose voices explicitly.

## Generate anywhere (pipeline test only, not speech)

```bash
uv run python tools/generate_benchmark_corpus.py plan --tier short
uv run python tools/generate_benchmark_corpus.py synth-tone --dir output/benchmark_corpus/short
uv run python tools/generate_benchmark_corpus.py assemble --dir output/benchmark_corpus/short
```

`synth-tone` writes speech-shaped harmonic tones (`engine: synthetic-tone`, `is_speech: false`).
They exercise timing and DER mechanics only; their CER is meaningless and their DER is not
evidence of real meeting quality.

## Outputs (`output/benchmark_corpus/<tier>/`)

- `meeting.wav`: 16 kHz, 16-bit mono PCM.
- `meeting.txt`: CER reference, utterances in start order. `utteran benchmark` picks it up next
  to the WAV.
- `meeting_ground_truth.json`: `utteran eval` format (`schema_version` 1). `turns` are exclusive;
  an overlapped span stays with the earlier speaker, and every overlap is also listed in
  `overlaps` (the existing DER does not score overlap). `words` are utterance-level intervals
  with `is_acknowledgement`. `utterances` keep the text and exact sample positions.
- `manifest.json`: seed, script version and hash, generator versions, engine, voices, OS and
  PowerShell versions, sample counts, overlap totals, whether the duration falls in the tier
  range, and sha256 of the plan, clips manifest, WAV, reference, and ground truth.
- `plan.json`, `clips/`: intermediate files, kept for traceability.

All timestamps come from the measured sample counts of the synthesized clips after edge-silence
trimming, not from estimates. For the same seed and script, the plan and assembly are bit-exact,
and so is the `synthetic-tone` engine. Windows TTS output can change with OS or voice updates,
so compare the manifest's sha256 values before comparing measurements across machines.

## Measuring with existing tools

```powershell
uv run utteran benchmark --audio output/benchmark_corpus/10min/meeting.wav --mode standard
uv run utteran transcribe output/benchmark_corpus/10min/meeting.wav --format json  # then:
uv run utteran eval output/benchmark_corpus/10min/meeting_ground_truth.json <result>.json
```
