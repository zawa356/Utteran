# D1-B ASR: child-side stage factory (limited, #99 / #112)

Status: implemented as a child-side module only. **Not wired** to the default product, to
`runner.resolve_backend`, to the parent launcher or to B3. Version stays 0.1.81 (nightly
rule). Specification: `docs/development/2026-12-18-nightly/01-d1b-asr.md` (fixed at
`e78ed7e`). This document records what the factory needs from the integration steps that
are out of its scope, so they can be done in a separate PR.

## What exists

| Item | Where |
| --- | --- |
| Factory | `src/utteran/stages/real_asr.py` (`prepare_asr_stage`, `StageASR`) |
| Private root injection | `src/utteran/asr/whisper_cpp.py` (`private_roots=`, optional) |
| Tests (model-free) | `tests/test_stage_real_asr.py` |
| 1 request / 1 child harness (research/test only) | `tools/research/stage_asr/harness.py` |

No change to runner, contract, launcher, backends, `worker_runtime`, `worker_client`,
pipeline, shared diagnostics, public contracts, schemas, DB, GUI, Setup, dependencies or
the native verifier.

### Factory signature

```python
@contextmanager
def prepare_asr_stage(
    request: StageRequest,
    *,
    config: Config,
    model_id: str,
    native_root: Path | None = None,
    model_root: Path | None = None,
    cuda_identity: tuple[str, str] | None = None,
) -> Iterator[ASRBackend]: ...
```

It validates, builds the adapter **without loading it**, and yields a `StageASR` wrapper for
the existing `runner._run` sequence (load -> transcribe -> unload). On exit it unloads if the
runner did not (exceptions are re-raised, never turned into success).

### Private context (child-only, never on the D1-A wire today)

| Value | Meaning | Refusal |
| --- | --- | --- |
| `config` | explicit, already-validated `Config` (as B3 `worker_runtime.explicit_config` builds it; no `Config.load`) | `asr.backend/model/device/compute_type` differ from the request; `general.native_dir`, `general.venv_dir`, `whisper_cpp.vad_model`, `raw_subprocess_logs` set -> `INVALID_CONTEXT` |
| `model_id` | canonical catalogue ID for that backend (`tiny`, `base`...) | alias, `backend:key`, Hub ID, path, `auto`, other backend's ID, whitespace -> `INVALID_CONTEXT` |
| `model_root` | managed models root (absolute dir) | relative/missing -> `INVALID_CONTEXT`; `request.model` is not `ModelManager(model_root).managed_path(entry)` -> `INVALID_CONTEXT`; required for whisper.cpp |
| `native_root` | managed native root (absolute dir) | whisper.cpp only; missing -> `INVALID_CONTEXT`; no pinned worker entry for the variant -> `DEPENDENCY_MISSING` |
| `cuda_identity` | `("cuda:N", 16-hex digest)` frozen by the parent (B3 binding shape) | non-CUDA request with a binding, other ordinal, malformed -> `INVALID_CONTEXT` |

`request.model` must be the same absolute, normalized local directory as
`config.asr.model` (structural check, as `worker_runtime._local_model_dir`).

### Fixed table and checks (in order, all before any adapter is built)

1. `stage == "asr"`, `asr` options present.
2. Backend in `{faster-whisper, whisper-cpp}`; engine declaration implemented with a
   structured adapter; anything else (synthetic, openvino-genai...) -> `UNSUPPORTED_SETTING`.
3. Canonical entry, local directory, explicit roots, frozen config (above).
4. Options: `dataclasses.asdict(pipeline._asr_options(config, backend))` must equal the
   request's `asr` without `compute_type` -> otherwise `UNSUPPORTED_SETTING`. This is the
   same function the in-process pipeline uses, so the word-timestamp branch is identical.
5. Route: an implemented worker recipe (`capabilities.recipes`) whose device and compute
   types contain the request (`cpu` or `cuda:N` for faster-whisper; whisper.cpp variant
   equal to `device`, compute `ggml`). `auto`, `cpu:0`, bare `cuda`, `bfloat16`, `wc-cpu`
   -> `UNSUPPORTED_SETTING`.
6. CUDA binding: with `cuda_identity` it must parse and match the request ordinal; without
   it exactly one GPU must be provable (`fingerprints.cuda_target()`) at that ordinal.
   `CUDA_VISIBLE_DEVICES` / `CUDA_DEVICE_ORDER` present in the child -> `INVALID_CONTEXT`.
   The binding is never copied to the environment; it is active only inside the context
   (`devices.expect_cuda_identities(asr=...)`), and `StageASR.load` calls
   `verify_expected_cuda_identity("asr", device)` before the adapter loads.
7. Model files: engine `required_model_files` (CT2) or the ggml artifact -> `MODEL_MISSING`.
8. Runtime module importable (`find_spec`), else `DEPENDENCY_MISSING`.
9. whisper.cpp: `UTTERAN_PROFILE` present (else `INVALID_CONTEXT`, fail closed, see gaps),
   OpenVINO encoder IR for `openvino`, managed Silero VAD file under `model_root` when VAD is
   on (missing -> `MODEL_MISSING`, never silently off), pinned native worker entry.

The adapters are then built as: `FasterWhisperBackend(local_only=True)`;
`WhisperCppBackend(config.asr.whisper_cpp, private_model=(model_id, model_dir),
private_roots=(native_root, model_root))` (fixed variant, no fallback, relative staging and
stdin unchanged). `StageASR.load` accepts only the frozen `(request.model, device,
compute_type)` and only once. `StageASR.transcribe` checks the result's backend, device and
model ID (`request.model` or the canonical ID) and never rewrites them; a mismatch is
`ARTIFACT_INVALID`.

### Why `whisper_cpp.py` changed

The private path resolved the native root and the VAD model root through
`resolve_data_paths()` (ambient data root, profile-dependent). A stage child must use only
the managed roots the parent hands it. The minimal typed injection is the optional
`private_roots: tuple[Path, Path] | None` (native, models), accepted only together with
`private_model` and only as absolute paths. Without it every existing call behaves exactly
as before (covered by `tests/test_whisper_cpp*.py` and a backward-compat test).

## Integration gaps (to be resolved by the integration PR, not here)

Correction (owner review on `c4f34d6`): an earlier version listed "initial prompt in native
argv" as gap 10. That was wrong. `build_command` only builds an intermediate list; on the
private path `_run_process(..., private_cwd=...)` sends those arguments (including
`--prompt` and the relative staged names) as a NUL-separated UTF-8 payload on stdin and
launches `[executable, "--utteran-stdin"]`. The prompt is never in the OS argv or the
environment. `test_whisper_cpp_private_route_through_the_runner` now checks this at the
`subprocess.Popen` boundary (argv, environment and stdin payload) without a model; the
existing private stdin contract and shared code are unchanged.


1. **whisper.cpp result model ID.** The adapter reports the canonical ID (`base`), while
   the D1-A parent check `stages.backends._check_identity` expects `request.model` (the
   local path). faster-whisper reports the loaded path, so it passes. The test pins this
   gap (`_check_identity` raises for whisper.cpp). Proposed: the parent compares the pair
   (canonical ID from its private context, local path) instead of one string; the child
   must not backfill the request value as observed.
2. **`openvino_vulkan` is not expressible.** `StageRequest.device` pattern
   (`^[a-z]{2,16}(:[0-9]{1,2})?$`) rejects it; the `wc-ov-vk` recipe cannot be requested
   through D1-A until the contract revision allows it.
3. **Private context transport.** `model_id`, roots, `cuda_identity` and the frozen
   `Config` are not on the D1-A wire. The integration step must add them as a typed,
   child-only payload (stdin, like the harness), never in argv/env/debug output.
4. **Profile.** `native_fingerprints` reads `UTTERAN_PROFILE` (Windows), but the launcher
   environment allowlist drops `UTTERAN_*`. The factory refuses whisper.cpp without it
   rather than weakening the native fingerprint. A typed profile in the private context is
   needed.
5. **Diagnostics transport.** Diagnostics emitted between load and unload are captured in
   `StageASR.diagnostics` but D1-A has no record that carries them to the parent; they
   are not sent. A value-free, allowlisted transport is a separate contract change.
6. **Error mapping.** A GPU identity mismatch at load is a `BackendUnavailableError`, which
   the runner maps to `DEPENDENCY_MISSING`; the integration may want a dedicated code.
7. **Proxy name / `_asr_options`.** The pipeline calls `_asr_options(config, backend.name)`.
   Through the D1-A proxy that name is `stage-process`, which is not `whisper-cpp`, so the
   whisper.cpp word-timestamp branch (`always` / `auto` with diarization) is skipped and
   `word_timestamps` becomes `True`. The child factory compares against
   `_asr_options(config, request.backend)` and refuses that mismatch with
   `UNSUPPORTED_SETTING`; the parent must build the request with the real backend name.
8. **Preflight subset.** The factory re-implements the ASR-only part of
   `worker_runtime.offline_preflight` (no ffmpeg/diarization checks), because
   `worker_runtime` is out of scope. The integration should share one implementation.
9. **Single GPU without binding** is stricter than B3 (which accepts the binding only):
   unbound multi-GPU requests are refused.

## Stage venv dependencies

faster-whisper child: `faster-whisper`/`ctranslate2` (pinned in `uv.lock`), no network.
whisper.cpp child: no Python inference dependency; the pinned native release
(`native-whisper-cpp-v1.9.2-r1`) installed under `native_root`, and ggml + Silero VAD (and
OpenVINO IR) under `model_root`. Venv provisioning is out of scope.

## Remaining tests (NOT_RUN here)

* The native child in the private-path test is a Python stand-in; the real `whisper-cli`
  reading `--utteran-stdin` is not exercised here (no native binary in this environment).

* Real CPU inference with an anonymous, fixed-revision tiny model (the Hub host is not
  reachable from this environment; NOT_RUN).
* Real CUDA (identity binding, int8 concretisation), Intel/OpenVINO, Vulkan and Windows:
  NOT_RUN (no hardware). Owner real-machine acceptance after integration.
* Parent-side dispatch through `launcher`/`backends` with the private context: belongs to
  the integration PR.
