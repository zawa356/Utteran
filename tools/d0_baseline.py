"""D0 baseline: per-stage wall time / RTF / memory of the existing pipeline on one fixture.

Reuses the pipeline's own stage timing (``PipelineOutcome.stage_durations`` /
``executed_stages``), ``memory.measure_peak`` (process-tree working set, so stage
children are included) and, with ``--probe-devices``, the benchmark's environment
record. It only adds what the pipeline does not report together: total wall time,
cold vs warm runs, per-stage RTF and the measurement conditions. Everything runs in a
dedicated experiment root (job/output dirs and the calibration file), never in the
user's data root. Values that are not measured are written as "unknown".

  real run (needs the configured models; GPU numbers only on that machine):
    uv run python tools/d0_baseline.py --input fixture.wav --root <experiment-dir> \
        --config d0.toml --runs 2 --json d0.json
  measurement path only (no models, CPU, synthetic results; never a performance claim):
    uv run python tools/d0_baseline.py --input tests/fixtures/benchmark/japanese_reference.wav \
        --root <experiment-dir> --synthetic stage-process --json d0.json

Every run uses ``force=True``, so each stage really executes even in a reused root
(``executed_stages``/``reused_stages`` are still recorded). ``model_state`` says what was
loaded: in-process, run 1 is ``cold`` (fresh pool, model load included) and later runs
are ``warm`` (same pool, model still loaded); with ``--synthetic stage-process`` every
stage is ``cold-child`` (one new child per request). Device peaks are the launcher
process's allocator only; a stage child's GPU use is not measured here (D1-B: child-side
measurement). Under future parallel execution each stage's wall
time and the total wall time are separate measurements: do not add stage times.
"""

from __future__ import annotations

import argparse
import json
import platform
import sys
import time
import wave
from pathlib import Path
from typing import Any

from utteran import __version__
from utteran.config import Config, TokenProvider, default_token_provider
from utteran.memory import CalibrationStore, measure_device_peak, measure_peak
from utteran.pipeline import BackendPool, run_pipeline

UNKNOWN = "unknown"
STAGES = ("audio", "asr", "diarization", "merge", "export")


class _SyntheticToken(TokenProvider):
    def get_token(self) -> str | None:
        return "synthetic"  # the synthetic route never contacts a hub


def _model_label(value: str) -> str:
    # Public records carry catalogue IDs only; a local directory stays private.
    local = ("/" in value and Path(value).is_absolute()) or "\\" in value
    return "<local-path>" if local else value


def _audio_seconds(path: Path) -> float | str:
    try:
        with wave.open(str(path), "rb") as wav:
            return wav.getnframes() / wav.getframerate()
    except (OSError, EOFError, wave.Error, ZeroDivisionError):
        return UNKNOWN


def _conditions(config: Config) -> dict[str, Any]:
    whisper_cpp = config.asr.backend == "whisper-cpp"
    return {
        "asr_backend": config.asr.backend,
        "asr_model": _model_label(config.asr.model),
        "asr_device_requested": config.asr.device,
        "compute_type": config.asr.compute_type,
        "beam_size": config.asr.beam_size,
        "word_timestamps": config.asr.word_timestamps,
        "vad": config.asr.whisper_cpp.vad if whisper_cpp else config.asr.vad_filter,
        "vad_route": "whisper.cpp built-in" if whisper_cpp else "asr backend built-in",
        "diarization_enabled": config.diarization.enabled,
        "diarization_model": _model_label(config.diarization.model),
        "diarization_device_requested": config.diarization.device,
    }


def _pool(config: Config, token: TokenProvider, synthetic: str | None, root: Path) -> BackendPool:
    if synthetic is None:
        return BackendPool(token)
    if synthetic == "in-process":
        from utteran.stages.synthetic import SyntheticASR, SyntheticDiarization

        return BackendPool(
            token, asr_backend=SyntheticASR(), diarization_backend=SyntheticDiarization()
        )
    from utteran.stages.backends import StageProcessASRBackend, StageProcessDiarizationBackend
    from utteran.stages.launcher import StageRuntime

    work = root / "stage-root"
    work.mkdir(parents=True, exist_ok=True)
    runtime = StageRuntime(Path(sys.executable), work, synthetic=True)
    return BackendPool(
        token,
        asr_backend=StageProcessASRBackend(runtime, "synthetic"),
        diarization_backend=StageProcessDiarizationBackend(runtime, "synthetic"),
    )


def measure(
    input_path: Path,
    root: Path,
    config: Config,
    *,
    runs: int = 2,
    synthetic: str | None = None,
) -> dict[str, Any]:
    root = root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    payload = config.model_dump(mode="json")
    payload["general"]["job_dir"] = str(root / "jobs")
    payload["general"]["output_dir"] = str(root / "output")
    if synthetic is not None:
        payload["asr"].update(model="synthetic", device="cpu")
        payload["diarization"].update(model="synthetic", device="cpu")
    config = Config.model_validate(payload)
    token = _SyntheticToken() if synthetic is not None else default_token_provider()
    calibration = CalibrationStore(root / "calibration.json")
    pool = _pool(config, token, synthetic, root)
    device = config.diarization.device if config.diarization.enabled else config.asr.device
    records = []
    try:
        for index in range(runs):
            started = time.perf_counter()
            with measure_peak() as ram, measure_device_peak(device) as gpu:
                outcome = run_pipeline(
                    input_path,
                    config,
                    token_provider=token,
                    backend_pool=pool,
                    calibration_store=calibration,
                    force=True,
                )
            wall = time.perf_counter() - started
            job_audio = config.effective_job_dir / outcome.job_id / "audio.wav"
            seconds = _audio_seconds(job_audio)
            durations = dict(outcome.stage_durations)
            diarization = outcome.result.diarization
            memory = (diarization.memory if diarization is not None else None) or {}
            records.append(
                {
                    "run": index + 1,
                    "model_state": "cold-child"
                    if synthetic == "stage-process"
                    else ("cold" if index == 0 else "warm"),
                    "wall_seconds": wall,
                    "audio_seconds": seconds,
                    "stage_seconds": {s: durations.get(s, UNKNOWN) for s in STAGES},
                    # A disabled diarization stage still "executes" as a recorded no-op.
                    "diarization_disabled": diarization is None,
                    # RTF = processing seconds / audio seconds (lower is faster).
                    "stage_rtf": {
                        s: (
                            durations[s] / seconds
                            if s in durations and isinstance(seconds, float) and seconds > 0
                            else UNKNOWN
                        )
                        for s in STAGES
                    },
                    "total_rtf": wall / seconds
                    if isinstance(seconds, float) and seconds > 0
                    else UNKNOWN,
                    "executed_stages": list(outcome.executed_stages),
                    "reused_stages": [s for s in STAGES if s not in outcome.executed_stages],
                    "asr_identity": {
                        "backend": outcome.result.transcription.backend,
                        "model": _model_label(outcome.result.transcription.model_id),
                        "device": outcome.result.transcription.device,
                    },
                    "diarization_identity": None
                    if diarization is None
                    else {
                        "backend": diarization.backend,
                        "model": _model_label(diarization.model_id),
                        "device": diarization.device,
                    },
                    "memory": {
                        "process_tree_peak_working_set_bytes": ram.peak_bytes or UNKNOWN,
                        # Allocator reservation above the run start (cuda/xpu only).
                        "parent_device_reserved_peak_bytes": gpu.peak_bytes or UNKNOWN,
                        "stage_child_device_peak_bytes": "not measured (D1-B)"
                        if synthetic == "stage-process"
                        else "n/a (in-process)",
                        "diarization_peak_device_bytes": memory.get("peak_device_bytes") or UNKNOWN,
                        "diarization_peak_device_metric": memory.get("peak_device_metric")
                        or UNKNOWN,
                        "shared_gpu_memory_bytes": UNKNOWN,  # no portable reader yet
                    },
                }
            )
    finally:
        pool.close()
    return {
        "schema": "utteran-d0-baseline/1",
        "utteran_version": __version__,
        "synthetic": synthetic,
        "environment": {
            "operating_system": platform.system(),
            "architecture": platform.machine(),
            "python_version": platform.python_version(),
        },
        "conditions": {
            **_conditions(config),
            **({"asr_backend": f"synthetic/{synthetic}"} if synthetic else {}),
        },
        "runs": records,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--root", type=Path, required=True, help="dedicated experiment root")
    parser.add_argument("--config", type=Path, help="config.toml for the real run")
    parser.add_argument("--runs", type=int, default=2)
    parser.add_argument("--synthetic", choices=("in-process", "stage-process"))
    parser.add_argument("--probe-devices", action="store_true", help="add benchmark environment")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args(argv)
    if args.config is None and args.synthetic is None:
        parser.error("--config is required for a real run")
    config = (
        Config.load(config_path=args.config, dotenv_path=args.root / ".env-unused")
        if args.config
        else Config()
    )
    runs = max(1, args.runs)
    result = measure(args.input, args.root, config, runs=runs, synthetic=args.synthetic)
    if args.probe_devices:
        from utteran.benchmark import collect_environment, detect_benchmark_environment

        result["environment"] = collect_environment(detect_benchmark_environment(config))
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.json:
        args.json.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
