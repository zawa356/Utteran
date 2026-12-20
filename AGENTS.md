# AGENTS.md — entry point for coding agents

Short rules only. Long specifications live in the linked documents; do not duplicate them here.

## Read first

0. [Roadmap #17](https://github.com/zawa356/Utteran/issues/17) and [Stabilization #105](https://github.com/zawa356/Utteran/issues/105) — current order, scope, and next task. Check the target SHA and open PRs before work. GitHub Issues are the durable task/decision ledger; keep the issue body current, record PR/CI/real-hardware evidence, and do not leave decisions only in chat. Code/schema describe observed behavior, not necessarily the approved target specification. Older phase documents and AISTATE entries are historical unless confirmed current. Do not publish private evidence.

1. [docs/architecture/README.md](docs/architecture/README.md) — which documents are current vs. historical.
2. [docs/architecture/backend/README.md](docs/architecture/backend/README.md) — current backend state and limits.
3. [AISTATE.md](AISTATE.md) top section — latest work state. [docs/リリース手順.md](docs/リリース手順.md) — versioning.

Priority when sources disagree: code → offline schemas (`docs/architecture/b*/**.schema.json`) →
`docs/architecture/backend/*.md` → per-phase docs (`docs/architecture/b1`…`b9`, `phase-a`) → older instruction files.
`docs/architecture/phase-a/openapi.yaml` is a 2026-10-30 proposal, not the current API.

## Execution boundaries (do not break)

- 0.2.0 ([#105 sprint 2](https://github.com/zawa356/Utteran/issues/105#issuecomment-7869244858), owner decision 2026-12-20):
  `utteran-gui` without arguments is the **product** start: the v1-connected new UI (`/next/`, api mode `v1`) through the
  same `create_app()` v1 boundary as `--next-ui-v1` (session key, Host/Origin, B7 `activate()` cutover, one heavy slot,
  shutdown order). Its data root is the one the build resolves (`UTTERAN_DATA_ROOT`/portable, else the platform default);
  it receives a fixed product marker under the GUI lock, a G-09 dev root is refused, and nothing is migrated, deleted or
  reinitialised. Unknown start arguments are refused (never rounded to a mode). The CLI is unchanged.
- Explicit non-default GUI modes: `--legacy-ui` (legacy UI + legacy API, no `/api/v1`, no v1 DB), `--next-ui`
  (Vue + legacy API, never v1), and `--next-ui-v1` (G-09, development only: exact argv, a marked dedicated
  `UTTERAN_DATA_ROOT`, refused for distributions). Every GUI mode takes the per-data-root OS lock before building
  the app and binds its socket before `create_app()`; never weaken it. Never relax `script-src` or add `unsafe-*`.
- B4 smoke evidence is read/written only below a G-09-marked dev root or a product-marked root (`evidence_directory`).
- The Vue UI's API mode comes only from the server-rendered `<meta name="utteran-api-mode">` (`legacy` | `v1-dev` | `v1`);
  never from URL, storage or input. In `v1-dev`/`v1` transcription goes through B5/B7 only (no legacy start, no fallback).
- `utteran_contracts` must not import `utteran`, `utteran_gui`, or inference libraries.
  The GUI process never imports core `utteran`; it talks to profile venvs via subprocesses.
- Fail closed: no silent fallback to an unsupported backend or the legacy CLI; unknown store schema is refused;
  unverifiable owners stay `recovery_required`. One heavy slot is shared by jobs and setup.
- Control store migration is one-way (v1→v8). Never delete, reinitialize, or downgrade a user DB.
- C2c deletion (layout v8): only the guarded tombstone path may rewrite `job_snapshots`/`job_results`. Artifact deletion is
  refused on every platform (`artifact_deletion_disabled`): POSIX cannot remove exactly the verified inode. Do not re-enable it
  without a proven design and owner approval; never add a "force" override, `rmtree` or name-based unlink of user output.

## Quality gates (same as CI; see testing-and-operations.md)

`uv lock --check` · `ruff check` / `ruff format --check` on `src tests tools` · `mypy` and `mypy --platform win32` ·
`pytest -m "not requires_model"` · the 8 schema `--check` commands · `tools/check_powershell_bom.py` ·
`tools/public_history_scan.py --worktree --fail-on-findings` · `tools/public_history_delta.py` (new commits must add no private data,
even if a later commit removes it; the reviewed cutover in `tools/public_history_baseline.json` changes only by reviewed PR).
Never mask a failing gate (`continue-on-error`, `|| true`, skipping or deleting tests, broad scan allowlists).
Every tracked `.ps1` needs a UTF-8 BOM and must be classified in the CI startup allowlist.
Frontend (`frontend/`, full CI): `npm ci` · `npm run audit:prod` · `lint` · `typecheck` · `test` · `build` · `e2e`.
An audit exception exists only as an owner-approved, ≤31-day, single-advisory entry in `frontend/audit-exceptions.json`
(`tools/npm_audit_gate.py`); never fill `approved_by`/`approval_url` yourself and never widen it to other advisories.

## Privacy

- Never print, log, or commit tokens, real user paths, recordings, or transcripts. Use synthetic fixtures.
- The private DBs store prompts/paths in plain text by design (retention/deletion policy is an open owner decision).
  Public DTOs, SSE, sync, diagnostics, and logs must stay allowlisted and value-free.
- Scanner exceptions are exact `(path, git blob)` pairs in `tools/public_scan_reviewed_media.json` with evidence.
- Placeholders are judged per detector on the whole value (e.g. `<user>` account, `example.com` domain, all-filler token),
  never by substrings. Assemble synthetic path/address/token test values at runtime (`"hf_" + "..."`).

## Process

- Bump the patch version per work unit (`pyproject.toml`, `uv.lock`, `変更履歴.md`); no tags or releases.
- Do not push to `main`, force-push, rebase shared branches, merge, or mark PRs ready unless the owner asks.
- Record real numbers (CI run URL, HEAD SHA, pass/fail/skip) and say plainly what was not verified on real hardware.
- UI changes: capture representative before/after PNGs of the real bundle with Playwright (synthetic data only), push them to a
  separate review branch (never the product PR), and link them in the PR at a fixed commit with the code SHA they show.
- Avoid over-engineering ([#17](https://github.com/zawa356/Utteran/issues/17)): fix concrete safety/function problems (P0/P1) and approved UX;
  take other P2 only when cheap; defer P3 and unproven ideas with a one-line reason. No full audits, abstraction for its own sake,
  endless visual polish, or new coverage targets. Stop when no concrete serious issue remains and the existing CI passes; zero
  findings is not the exit condition. Unverified is never PASS.
- Agents: give subagents an explicit model — `sonnet` for normal implementation/review, `haiku` for lookup, extraction and routine
  edits; keep `opus` for overall design, shared contracts/safety boundaries, hard debugging and final integration. Escalate only
  when the cheaper model is not enough. Start only the agents a task needs (about 2–3 at a time), scope their context, and avoid
  duplicate investigation or reviews. Model choice never relaxes a quality gate.
