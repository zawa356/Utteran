# utteran

[日本語](README.md) | English

utteran is a local desktop app and CLI that creates speaker-aware transcripts from audio and video files.
It exports SRT, VTT, JSON, plain text, and Markdown without sending the recording to a cloud
transcription API.

> Current development version: `0.2.0` (release candidate, unreleased).
> **Default GUI in 0.2.0**: `utteran-gui` without arguments (including the installer and portable shortcuts) opens the v1-connected new UI through the product start path, with the same boundary as the development `--next-ui-v1` (session key, Host/Origin checks, per-data-root lock, shutdown order). Older data is not migrated. The legacy UI stays available with `--legacy-ui` and the legacy-API new UI with `--next-ui`. Not yet started on real Windows hardware.
> The development-only v1 UI saves and restores named worksets automatically. See the [E-B specification](docs/architecture/ui3/e-b-worksets.md).
> **0.1.73 (#96 Design Freeze UI port, unreleased)**: the `--next-ui-v1` display layer now follows the Design Freeze iteration 5 (first-run shell, Setup, Normal, Expert, queue, results and history, settings). Not yet checked on real Windows hardware. See the [port record](docs/architecture/ui3/design-freeze-port.md).
>
> **0.1.72 (bundle F, unreleased)**: the Setup page of `--next-ui-v1` checks this computer (GPU, driver, VC++, GPU runtime), runs a standard or custom setup (review the plan → start → progress, cancel, retry, resume), records the run verification (B4 evidence) and shows whether jobs can run. CUDA readiness is not confirmed on real hardware yet. See the [bundle F specification](docs/architecture/ui3/f-setup.md).
> **0.1.70 (E-C2b, unreleased)**: re-export on Windows (local NTFS only), with safe file operations done by the Rust core (internal wheel); output inside a Git checkout is always refused on Windows. Windows hardware acceptance is still pending. See the [E-C2a ADR](docs/architecture/ui3/e-c2a-rust-safe-fs.md).
>
> **0.1.69 (bundle E-C, unreleased)**: from Expert results and history, a succeeded job can be re-exported from its verified JSON only, without speech recognition, into a new folder with other formats or display settings (`--next-ui-v1` only, Linux/macOS; not available on Windows yet because safe writing cannot be proven there). See the [E-C specification](docs/architecture/ui3/e-c-reexport.md).
> The development-only v1 UI supports project presets and glossary TXT workflows. See the [E-A specification](docs/architecture/ui3/e-a-presets-glossary.md).
> APIs and configuration may change before 1.0.

> The current backend (Phase A-B9) structure, feature status, limits and test coverage are maintained in
> [docs/architecture/README.md](docs/architecture/README.md). The B5-B9 v1 APIs are all **merged into main,
> unreleased and explicit opt-in**; normal GUI/CLI startup does not enable them.
> The temporary `utteran-gui --next-ui-v1` flag requires a dedicated marked `UTTERAN_DATA_ROOT` and remains development-only.
> **0.1.56 (merged to main on 2026-11-17 via PRs #49–#53; unreleased):** Normal mode submits one file at a time using v1. Expert mode supports atomic multi-file submission in one request, logical retry-linked jobs in queue/history, hide/restore and per-format artifact integrity views.
> The changed behavior passed Windows 11 WebView2 and real CPU-model acceptance **conditionally**. Native OS DPI 125/150/200% and Explorer multi-WAV drag-and-drop are still unverified ([#22](https://github.com/zawa356/Utteran/issues/22)). The full viewer, Design Freeze screen layout and default UI switch remain unimplemented or unapproved ([S5-B](docs/architecture/ui3/s5b-multi-job-board.md)).
> **0.1.57 (merged to main via PR #58; unreleased)**: in `--next-ui-v1` only, the history record of one finished internal job can be deleted ("history only", a tombstone) after a confirmation. This is not complete erasure (backups and other places keep data). **Deleting output files is disabled on every platform**, because a safe deletion cannot be proven. The C2c feature passed Windows 11 / real WebView2 acceptance 6/6 on a fixed HEAD ([#56 record](https://github.com/zawa356/Utteran/issues/56#issuecomment-6996368194)); the later audit- and docs-only changes were not re-accepted on Windows ([C2c design](docs/architecture/program/c2c-deletion-design.md)).
> **0.1.58 (Draft, not merged)**: the new UI shell is split into Normal mode (three destinations in the top bar: Transcribe / Setup / Settings) and Expert mode (a six-item management sidebar). Inputs, settings and jobs are shared by both modes; switching never submits, cancels or deletes anything. The queue page, results & history and the final look come later ([bundle D1](docs/architecture/ui3/d1-shell-navigation.md)).
> **0.1.63 (D3-B, unreleased)**. Expert Results and History can rerun a job with current settings. External artifact actions are blocked pending a safe design. Re-export moved to bundle E. [D3-B](docs/architecture/ui3/d3b-artifacts-rerun.md)
> The older `--next-ui` still submits sequentially to the legacy API, (record from before 0.2.0; since 0.2.0 the default GUI is the v1-connected new UI). See the [PR #53 merge and acceptance record](https://github.com/zawa356/Utteran/pull/53#issuecomment-6940939036).
> The 0.1.50 developer entry `python -m utteran_gui.capability_smoke` explicitly runs one B4 smoke in the same dedicated
> root to record ready evidence. Normal startup and APIs never run a smoke; the real fw-cpu smoke succeeded in a dedicated Windows VM; GPU hardware acceptance is
> still pending ([B4 smoke](docs/architecture/b4/smoke.md)).

> Next GUI (UI-2, preview): a Vue 3 + Vuetify 4 frontend foundation is opened only with the developer flag
> `utteran-gui --next-ui` after building `frontend/`. (Record from that time; since 0.2.0 the default is the v1-connected new UI.) Migrated so far: transcription
> (UI-3 S3-A/S3-B1: submit to the legacy `/api/jobs`, progress and cancel, plus a list of several files with per-file settings sent one by one;
> no speaker diarization, multi-job progress view or results yet), the runtime
> environment view (UI-3 S2: the legacy environment strip's four items plus details; detections are shown as "whether it runs is
> unverified") and the settings page (UI-3 S1: theme, language, default profile, default input/output folders with the
> native folder dialog, Hugging Face token register/delete, log location). Setup is handed over to the legacy screen; see
> [s3b1-multi-input-and-admission.md](docs/architecture/ui3/s3b1-multi-input-and-admission.md),
> [s3a-legacy-transcription.md](docs/architecture/ui3/s3a-legacy-transcription.md),
> [s2-environment-visibility.md](docs/architecture/ui3/s2-environment-visibility.md) and
> [s1-settings-and-host.md](docs/architecture/ui3/s1-settings-and-host.md) (Japanese; 0.1.47, not yet accepted on Windows WebView2).

> **UI-3-0 design freeze (2026-11-06):** The fifth iteration is the accepted UI/UX design baseline; [PR #38](https://github.com/zawa356/Utteran/pull/38) is merged. See the [design and S1–S5 handoff](docs/architecture/ui3/design-freeze.md) (Japanese). The prototype uses synthetic data and runs **only on the Vite development server**; neither the legacy GUI nor the production `--next-ui` UI was changed. Production migration and Windows/WebView2 acceptance remain open.

### Phase B9 events, sync and diagnostics (merged into main, unreleased)

0.1.38 adds SSE `GET /api/v1/events` (committed events only, `epoch:seq` IDs, `Last-Event-ID`
reconnect, 410 or `resync_required` when a cursor expires), `GET /api/v1/sync` (resources, queue and
cursor from one read transaction; pages never mix revisions) and sanitized diagnostics (fixed codes,
timestamps, stage and attempt only). The outbox is compacted only for events older than 7 days and
beyond the newest 100,000, at explicit activation. **The default GUI/CLI and the legacy SSE are
unchanged** (opt-in `enable_v1_events=True`); no new UI is wired yet. See
[Phase B9](docs/architecture/b9/README.md).


### Phase B8 setup plan, approval and durable setup execution (merged into main, unreleased)

0.1.37 adds an experimental v1 Setup API: a read-only plan, an explicit user approval, then execution
of exactly what was approved. A plan lists the target profile, models, preserved existing
environments, the step DAG, size estimates (null when unknown) and required agreements/tokens; an
approval is bound to the plan hash, the environment observation fingerprint, an expiry and the
agreement IDs the user actually selected. Execution shares the single B7 heavy slot and journals
intent -> child -> PID -> exit -> verification per step; nothing is recorded as succeeded without
verification. **The default GUI/CLI and the legacy setup wizard are unchanged**; the API exists only
with `create_app(..., enable_v1_jobs=True, enable_v1_setup=True, ...)`. Only faster-whisper/pyannote
models and creating a new profile (Windows) can run; whisper.cpp, OpenVINO and rebuilding an
existing venv are refused. A setup success is not B4 ready evidence. No real-hardware, GPU or real
download acceptance has been performed. See [Phase B8](docs/architecture/b8/README.md).


### Phase B7 immutable job submission, durable queue controls and safe dispatch (merged into main, unreleased)

0.1.36 adds an experimental v1 Job/Queue API. Validated settings, the input identity (including a
content SHA-256) and the B4 resolution are frozen per job as an immutable private snapshot, and a
multi-file submission is accepted all-or-nothing in one transaction. Queue-revision CAS reorder,
hold and dispatch pause, cancel/retry/rerun/revalidate, single-slot dispatch to the B3 worker and
conservative recovery based on OS process identity are included. **The default GUI/CLI is
unchanged**: the API exists only with `create_app(..., enable_v1_settings=True,
enable_v1_jobs=True, v1_authority=...)`, which also closes the legacy queue for new work. Only the
limited B3 worker configuration (faster-whisper, explicit local model, no diarization, single file)
with B4 ready evidence can run; standard environments have no smoke evidence, so submissions are
normally refused (fail closed). whisper.cpp, OpenVINO GenAI, pyannote and glossary are refused and
never redirected to the legacy CLI. The private DB is unencrypted with no retention limit. See
[Phase B7](docs/architecture/b7/README.md).


### Phase B6 durable control store (merged into main, unreleased)

0.1.35 adds an independent SQLite control store (`utteran_control`) for future Job/Setup/Refresh
operations. State, revisions, queue metadata, idempotency records, and a public outbox commit in one
transaction, and an explicitly invoked startup recovery is conservative (queue paused, waiting items
held, unverifiable owners flagged `recovery_required`). The default GUI/CLI neither creates nor uses
it; the existing queue and job execution are unchanged. B6 alone provides no setup execution and no HTTP
exposure such as `/api/v1/events` or `/sync` (added later by B8-B9, both opt-in); job submission/dispatch is the opt-in B7 above. Exactly-once
execution of external processes is not guaranteed. Private payloads are stored unencrypted. See
[Phase B6](docs/architecture/b6/README.md).

### Phase B5 development API (merged into main, unreleased)

0.1.34 adds independent Preset/Policy revision storage and a private settings inheritance preview.
Developers must opt in with `create_app(..., enable_v1_settings=True,
v1_authority="127.0.0.1:<bound port>")`. The usual GUI keeps its existing behavior.
Automatic import, job submission, model downloads, and new screens are not provided.
Saving settings does not establish worker support or execution readiness. The database and preview
history can contain private prompts and are not encrypted. See [Phase B5](docs/architecture/b5/README.md)
for storage, retention, recovery, and unverified areas.


## Supported environments

- Windows 10/11 (primary), Python 3.11 or 3.12
- Linux (secondary; model-free tests and imports run in CI)
- faster-whisper on CPU or NVIDIA CUDA
- whisper.cpp v1.9.2 on CPU, OpenVINO, Vulkan, or OpenVINO+Vulkan
- pyannote.audio 4.x diarization on CPU, NVIDIA CUDA, or Intel XPU

GPU, native-build, real-model, and long-audio behavior is verified by the acceptance harness on
matching hardware, not by CI.

## Choose a Windows launch path

Use `utteran-setup-<version>.exe` for regular, ongoing use. It keeps profiles, models, settings,
jobs, and logs in the existing per-user Windows locations. Use
`utteran-portable-<version>.zip` for temporary use: extract it and run `utteran-gui.exe`; all
utteran-managed data is created under the extracted `data` folder, so removing the extracted
folder removes that data.

There is a third path for Smart App Control environments, policies that prohibit unsigned app
executables, and users who already maintain Python environments. From a source checkout, install
Python 3.11/3.12, uv, and ffmpeg yourself, then run `launch-python.bat`. It checks prerequisites
without installing them, uses `ExecutionPolicy Bypass` only for that invocation, records a
diagnostic log, and starts both the GUI and profile commands through the venv `python.exe -m`
entry points. Its venv stays under the repository; other managed data uses the normal per-user
locations.

This path has not been verified to bypass Smart App Control. Python may start while native DLLs
from torch, OpenVINO, OpenVINO GenAI, or a locally built whisper.cpp are still blocked, so only
some profiles may work. This statement will be updated after testing on an enabled machine.

`build.ps1` places only the installer, portable ZIP, and their `.sha256` sidecars in
`dist/release`. `dist/staging` contains intermediate files and is not distributed.

The portable build does not save a Hugging Face token; enter it again on every launch. Profiles
and models consume several GB after setup, moving the extracted folder can require rebuilding its
venv, and USB storage can be slow. It uses the same executable as the installer build and does not
bypass Smart App Control.

Prerequisites for the installer and the portable ZIP:

- The Microsoft Visual C++ runtime is not included (its redistribution terms could not be
  confirmed). Install Microsoft's official
  [Visual C++ Redistributable (x64)](https://aka.ms/vs/17/release/vc_redist.x64.exe) first; the
  whisper.cpp native builds use the same runtime.
- The GUI uses the Microsoft Edge WebView2 runtime, built into Windows 11. On Windows 10, install
  the [WebView2 runtime](https://developer.microsoft.com/microsoft-edge/webview2/) if no window appears.
- The executables are unsigned, so SmartScreen may warn. Environments with Smart App Control or
  a WDAC (App Control for Business) policy that blocks unsigned apps may refuse to start them;
  0.2.0 does not support those environments.
- Setup downloads FFmpeg (a fixed gyan.dev build, GPLv3), uv, the selected profile's runtime and
  the model; none of them is bundled.

## Windows quick start

```powershell
.\setup.ps1 -Profile cpu
.\run.ps1 models download faster-whisper:large-v3-turbo
.\run.ps1 transcribe .\input\meeting.mp4 --no-diarization
```

Run `.\start.ps1` for the numbered interactive menu. Available profiles are `cpu`, `cuda`,
`intel`, and `vulkan`; each uses an isolated virtual environment under `.venvs`.

For the desktop GUI, install its lightweight environment and launch it; a first-run setup wizard
detects your hardware and walks through building the recommended inference profile, installing uv,
fetching a model, configuring a token, and verifying everything actually works (Phase 5c):

```powershell
.\setup.ps1 -Profile gui
.\gui.ps1
```

You can still build an inference profile manually first with `.\setup.ps1 -Profile cuda` (or
another profile) - the wizard just calls `setup.ps1` itself, so either order produces the same
result. `.venvs/win-gui` contains FastAPI, Uvicorn, and pywebview, but no PyTorch or faster-whisper.
The independent `utteran_gui` package never imports the inference core; it runs the selected
profile's `utteran` executable as a child process. The GUI includes a virtualized transcript viewer,
full-text search, speaker/time filters, prominent model and device metadata, job history, deletion,
and export-only regeneration with new formats, speaker display names, or an output directory.
Regeneration reads the job's `merged.json`; it does not rerun ASR or diarization.

## Linux installation

Install [uv](https://docs.astral.sh/uv/), Python 3.11/3.12, and ffmpeg, then run:

```console
uv sync --extra cpu
uv run utteran devices
uv run utteran transcribe audio.wav --no-diarization
```

The `cpu`, `cuda`, and `xpu` extras are mutually exclusive.

## Models and diarization

Models are never downloaded silently. Use:

```console
uv run utteran models list --available
uv run utteran models download
uv run utteran models verify
```

`pyannote/speaker-diarization-community-1` requires accepting its terms on Hugging Face and
providing a read token through `HF_TOKEN`, a Git-ignored `.env`, or the OS keyring. Never put a
token in `config.toml`, a command line, an issue, or a log. Revoke a leaked token before attempting
history cleanup. A token saved through the GUI is stored only in the OS keyring and is never
returned to the browser or API client. GUI settings do not retain input-file history, transcript
text, or search terms. Speaker display names are stored only beside the associated job and are
removed with that job. Transcript API responses use `Cache-Control: no-store`.

Machine-readable history and export-only regeneration are also available from the CLI:

```console
uv run utteran jobs list --json
uv run utteran jobs show <job_id> --json
uv run utteran jobs export <job_id> --format txt,json --output-dir transcripts \
  --speaker-label SPEAKER_00=Alice
uv run utteran jobs clean --job-id <job_id>
```

For machine-readable progress, add `--progress-json --quiet`. The CLI writes one UTF-8 JSON object
per stderr line, including stages and output paths but never transcript segments, words, or text.

## Benchmarking

Backend rankings can change with audio length. On one Intel Arc 140T system, Vulkan was faster on
180 seconds, while OpenVINO+Vulkan was substantially faster on a 24m46s recording. This is one
observation, not a universal hardware claim.

The default is to measure the full input WAV. Use at least 15 minutes for long-form decisions, or
compare several lengths in one command:

```console
uv run utteran benchmark --audio long-sample.wav \
  --durations 180,900,full --variants vulkan,openvino_vulkan \
  --json benchmark.json
```

Short measurements include a warning in both console and JSON output. Benchmarking does not retain
recognized text or pipeline jobs.

## GUI/UX modernization roadmap

The next development focus is GUI reliability and a GUI-first workflow, while keeping the
existing core and CLI as the execution foundation. The current desktop shell is
**FastAPI + pywebview / Edge WebView2, not Electron**. Bootstrap and other UI kits,
frontend frameworks, and host alternatives are candidates to evaluate, not decisions.

This is **planned work, not implemented yet**. See the [UI/UX modernization plan and
handoff (Japanese)](docs/UI_UX_刷新計画.md), [Epic #18](https://github.com/zawa356/Utteran/issues/18),
and the first phase [#19 (audit and technology selection)](https://github.com/zawa356/Utteran/issues/19).

2026-11-04: the UI-1 audit, reproductions and a **proposed** technology choice are in
[docs/architecture/ui1/](docs/architecture/ui1/README.md) (Japanese). The new GUI is **not implemented**, and
[ADR-003](docs/adr/ADR-003-ui-frontend-stack-and-host-boundary.md) awaits the owner's decision.


```console
uv sync --extra dev --extra gui
uv run ruff check src tests tools
uv run ruff format --check src tests tools
uv run mypy
uv run pytest -m "not requires_model"
uv lock --check
```

See the [Japanese README](README.md) for the Japanese quick-start and command overview, the
[requirements](要件定義.md) for the normative specification, and the
[release procedure](docs/リリース手順.md) for versioning and release gates.

## License and model terms

utteran source code is licensed under the [MIT License](LICENSE). Dependencies, tools, drivers,
and models have separate licenses and terms. Review each current model card and accept any required
terms before use or redistribution. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
