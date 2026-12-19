"""Read existing result formats into run records without changing those formats.

Supported (detected by their own schema markers):

* ``utteran benchmark`` run JSON, ``schema_version`` 3 (``src/utteran/benchmark.py``).
* D0 baseline ``utteran-d0-baseline/1`` (#117 ``tools/d0_baseline.py``).
* D3-A XPU probe ``utteran.research.xpu_diarization_probe/1`` (#119).
* R-DIA cross-vendor PoC ``report.json`` (#120 ``run_poc.py``; no schema marker, detected by
  shape and given explicitly with ``--format crossvendor-poc``).
* Records already in ``RUN_SCHEMA`` (e.g. a future D2 tool) are passed through validation.

Fixture binding: a source that carries an audio digest is checked against the corpus
(``verified`` / ``mismatch``); one that carries only a duration is ``declared`` when the
duration matches the corpus, ``clip`` when it is a shorter prefix (no CER/DER is carried
over for a clip) and ``mismatch`` otherwise. Device fingerprints, paths and free-text error
messages of the sources are not copied.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from tools.research.benchmark_evaluation import NOT_APPLICABLE, RUN_SCHEMA, UNKNOWN
from tools.research.benchmark_evaluation.fixture import FixtureIdentity
from tools.research.benchmark_evaluation.records import (
    RecordError,
    RunRecord,
    load_record,
    make_record,
    settings_digest,
)

DURATION_TOLERANCE_SECONDS = 0.05
#: Decoder settings that do not exist for a diarization-only measurement.
_ASR_SETTINGS_NOT_APPLICABLE = {
    key: NOT_APPLICABLE for key in ("vad", "beam_size", "word_timestamps", "timestamps")
}

FORMATS = ("auto", "utteran-benchmark", "d0-baseline", "xpu-probe", "crossvendor-poc", "run")


def detect_format(payload: Mapping[str, Any]) -> str:
    schema = payload.get("schema")
    if schema == "utteran-d0-baseline/1":
        return "d0-baseline"
    if schema == "utteran.research.xpu_diarization_probe/1":
        return "xpu-probe"
    if schema == RUN_SCHEMA or isinstance(payload.get("records"), list):
        return "run"
    if payload.get("schema_version") == 3 and isinstance(payload.get("measurements"), list):
        return "utteran-benchmark"
    if isinstance(payload.get("runs"), dict) and "fixture" in payload:
        return "crossvendor-poc"
    raise RecordError("source_format_unknown")


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _binding(
    fixture: FixtureIdentity | None, audio_seconds: Any, audio_digest: str | None = None
) -> dict[str, Any]:
    seconds = _number(audio_seconds)
    block: dict[str, Any] = {
        "fixture_digest": None,
        "audio_sha256": None,
        "audio_seconds": UNKNOWN if seconds is None else seconds,
        "binding": UNKNOWN,
    }
    if fixture is None:
        return block
    if audio_digest is not None:
        matches = fixture.audio_sha256.startswith(audio_digest.lower()) and len(audio_digest) >= 16
        block["binding"] = "verified" if matches else "mismatch"
    elif seconds is None:
        block["binding"] = UNKNOWN
    elif abs(seconds - fixture.audio_seconds) <= DURATION_TOLERANCE_SECONDS:
        block["binding"] = "declared"
    elif seconds < fixture.audio_seconds:
        block["binding"] = "clip"
    else:
        block["binding"] = "mismatch"
    if block["binding"] in {"verified", "declared"}:
        block.update(
            fixture_digest=fixture.fixture_digest,
            audio_sha256=fixture.audio_sha256,
            audio_seconds=fixture.audio_seconds,
        )
    return block


def _model_label(value: Any) -> str:
    text = str(value) if value not in (None, "") else UNKNOWN
    local = text.startswith(("/", "~")) or "\\" in text or (len(text) > 1 and text[1] == ":")
    return "<local-path>" if local else text


def _quality_ok(binding: Mapping[str, Any]) -> bool:
    return binding["binding"] in {"verified", "declared"}


def adapt(
    payload: Mapping[str, Any], fixture: FixtureIdentity | None, source_format: str = "auto"
) -> list[RunRecord]:
    name = detect_format(payload) if source_format == "auto" else source_format
    handlers = {
        "utteran-benchmark": _from_benchmark,
        "d0-baseline": _from_d0,
        "xpu-probe": _from_xpu_probe,
        "crossvendor-poc": _from_crossvendor,
        "run": _from_records,
    }
    if name not in handlers:
        raise RecordError("source_format_unknown")
    try:
        return handlers[name](payload, fixture)
    except (KeyError, TypeError, AttributeError):
        raise RecordError(f"source_shape_invalid:{name}") from None


def _from_records(payload: Mapping[str, Any], _fixture: FixtureIdentity | None) -> list[RunRecord]:
    raw = payload["records"] if isinstance(payload.get("records"), list) else [payload]
    return [load_record(item) for item in raw]


def _from_benchmark(payload: Mapping[str, Any], fixture: FixtureIdentity | None) -> list[RunRecord]:
    environment = payload.get("environment") or {}
    cpu = environment.get("cpu") or {}
    env = {
        "os": environment.get("operating_system"),
        "architecture": environment.get("architecture"),
        "cpu": cpu.get("name") if isinstance(cpu, dict) else None,
        "gpu": ";".join(map(str, environment.get("cuda") or []))
        or (environment.get("vulkan") or None),
        "runtime": f"ctranslate2={environment.get('ctranslate2_version') or UNKNOWN};"
        f"whisper.cpp={environment.get('whisper_cpp_tag') or UNKNOWN}",
        "driver": UNKNOWN,
    }
    records: list[RunRecord] = []
    for measurement in payload["measurements"]:
        binding = _binding(fixture, measurement.get("audio_duration_seconds"))
        for result in measurement["results"]:
            target = result.get("target") or {}
            conditions = {
                "stage": "asr",
                "engine": target.get("backend"),
                "backend": target.get("backend"),
                "device": target.get("device"),
                "model": _model_label(target.get("model")),
                "precision": target.get("compute_type"),
                "route": "utteran-benchmark",
                "word_timestamps": result.get("word_timestamps"),
                # VAD/beam come from config.toml and are not in the run JSON.
                "vad": UNKNOWN,
                "beam_size": UNKNOWN,
            }
            cer = _number(result.get("character_error_rate"))
            quality = {"cer": cer} if cer is not None and _quality_ok(binding) else {}
            for sample in result.get("samples") or []:
                load = _number(sample.get("load_seconds"))
                transcribe = _number(sample.get("transcribe_seconds"))
                records.append(
                    make_record(
                        source="utteran-benchmark/3",
                        run_kind="real",
                        # Every benchmark sample creates and loads a new backend instance.
                        model_state="cold",
                        status="ok",
                        fixture=binding,
                        conditions=conditions,
                        environment=env,
                        wall_seconds=None
                        if load is None or transcribe is None
                        else load + transcribe,
                        load_seconds=load,
                        stage_seconds={"asr_transcribe": sample.get("transcribe_seconds")},
                        stages_parallel=False,
                        memory={
                            "peak_ram_bytes": {
                                "value": sample.get("peak_ram_bytes"),
                                "scope": "benchmark process"
                                if sample.get("peak_ram_bytes") is not None
                                else UNKNOWN,
                            }
                        },
                        quality=quality,
                    )
                )
    return records


def _from_d0(payload: Mapping[str, Any], fixture: FixtureIdentity | None) -> list[RunRecord]:
    conditions = payload.get("conditions") or {}
    environment = payload.get("environment") or {}
    synthetic = payload.get("synthetic")
    cpu = environment.get("cpu")
    env = {
        "os": environment.get("operating_system"),
        "architecture": environment.get("architecture"),
        "cpu": cpu.get("name") if isinstance(cpu, dict) else None,
        "gpu": UNKNOWN,
        "runtime": f"python={environment.get('python_version') or UNKNOWN}",
        "driver": UNKNOWN,
    }
    common = {
        "stage": "pipeline",
        "engine": conditions.get("asr_backend"),
        "backend": conditions.get("asr_backend"),
        "device": conditions.get("asr_device_requested"),
        "model": _model_label(conditions.get("asr_model")),
        "precision": conditions.get("compute_type"),
        "vad": conditions.get("vad"),
        "beam_size": conditions.get("beam_size"),
        "word_timestamps": conditions.get("word_timestamps"),
        "route": f"d0:diarization={conditions.get('diarization_enabled')}",
        "settings_digest": None,
    }
    records = []
    for run in payload["runs"]:
        binding = _binding(fixture, run.get("audio_seconds"))
        memory = run.get("memory") or {}
        records.append(
            make_record(
                source="utteran-d0-baseline/1",
                run_kind="synthetic" if synthetic else "real",
                model_state=str(run.get("model_state", UNKNOWN)),
                status="ok",
                fixture=binding,
                conditions=common,
                environment=env,
                wall_seconds=run.get("wall_seconds"),
                # Unmeasured stages stay "unknown" so that a partial sum is never taken as
                # the pipeline total; the source does not declare coverage.
                stage_seconds=dict(run.get("stage_seconds") or {}),
                stages_parallel=False,  # D0 runs stages sequentially
                memory={
                    "peak_ram_bytes": {
                        "value": memory.get("process_tree_peak_working_set_bytes"),
                        "scope": "process tree working set",
                    },
                    "peak_vram_bytes": {
                        "value": memory.get("parent_device_reserved_peak_bytes"),
                        "scope": "launcher allocator reserved (cuda/xpu)",
                    },
                    "shared_gpu_bytes": {"value": UNKNOWN, "scope": UNKNOWN},
                },
                reused_stages=list(run.get("reused_stages") or []),
            )
        )
    return records


def _from_xpu_probe(payload: Mapping[str, Any], fixture: FixtureIdentity | None) -> list[RunRecord]:
    digest = payload.get("audio_sha256_prefix")
    binding = _binding(
        fixture, payload.get("audio_seconds"), str(digest) if isinstance(digest, str) else None
    )
    versions = payload.get("versions") or {}
    env = {
        "os": payload.get("platform"),
        "architecture": UNKNOWN,
        "cpu": UNKNOWN,
        "gpu": payload.get("device_name"),
        "runtime": ";".join(f"{k}={v}" for k, v in sorted(versions.items()) if v) or UNKNOWN,
        "driver": UNKNOWN,
    }
    model = str(payload.get("model", UNKNOWN))
    synthetic = bool(payload.get("synthetic_models"))
    records = []
    for entry in payload["results"]:
        config = entry.get("config") or {}
        conditions = {
            **_ASR_SETTINGS_NOT_APPLICABLE,
            "stage": "diarization",
            "engine": "pyannote",
            "backend": "pyannote-torch",
            "device": payload.get("device"),
            "model": "synthetic-untrained" if synthetic else _model_label(model.split("@")[0]),
            "revision": model.split("@")[1] if "@" in model else UNKNOWN,
            "precision": f"{config.get('precision')}:{payload.get('precision_scope', UNKNOWN)}",
            "batch": f"seg{config.get('segmentation_batch')}/emb{config.get('embedding_batch')}",
            "route": "d3a-probe",
        }
        quality: dict[str, Any] = {}
        der = (entry.get("quality") or {}).get("der_vs_reference")
        if _number(der) is not None and _quality_ok(binding):
            quality["der_pyannote"] = der  # pyannote.metrics DER: a different metric name
        status = {"ok": "ok", "unsupported": "skipped"}.get(str(entry.get("status")), "failed")
        runs = entry.get("runs") or []
        if not runs:
            records.append(
                make_record(
                    source="xpu-probe/1",
                    run_kind="synthetic" if synthetic else "real",
                    model_state=UNKNOWN,
                    status=status if status != "ok" else "failed",
                    fixture=binding,
                    conditions=conditions,
                    environment=env,
                )
            )
        for run in runs:
            kind = run.get("kind")
            error = run.get("error")
            records.append(
                make_record(
                    source="xpu-probe/1",
                    run_kind="synthetic" if synthetic else "real",
                    model_state="cold" if kind == "cold" else "warm",
                    # Warm-up runs are recorded but never aggregated.
                    status="failed"
                    if error
                    else ("ok" if kind in {"cold", "timed"} else "skipped"),
                    fixture=binding,
                    conditions=conditions,
                    environment=env,
                    wall_seconds=run.get("wall_seconds"),
                    stage_seconds={
                        k: v for k, v in (run.get("stages") or {}).items() if v is not None
                    },
                    stages_parallel=False,
                    memory={
                        "peak_ram_bytes": {
                            "value": (run.get("memory") or {}).get("process_peak_rss_bytes"),
                            "scope": "process peak RSS",
                        },
                        "peak_vram_bytes": {
                            "value": (run.get("memory") or {}).get(
                                "device_max_memory_allocated_bytes"
                            ),
                            "scope": "torch allocator max allocated",
                        },
                    },
                    quality=quality if kind in {"cold", "timed"} and not error else {},
                    notes=["warmup"] if kind == "warmup" else [],
                )
            )
    return records


def _from_crossvendor(
    payload: Mapping[str, Any], fixture: FixtureIdentity | None
) -> list[RunRecord]:
    environment = payload.get("environment") or {}
    env = {
        "os": UNKNOWN,
        "architecture": environment.get("machine"),
        "cpu": UNKNOWN,
        "gpu": UNKNOWN,
        "runtime": f"python={environment.get('python') or UNKNOWN}",
        "driver": UNKNOWN,
    }
    records = []
    for name, run in payload["runs"].items():
        runtime = run.get("runtime") or {}
        binding = _binding(fixture, runtime.get("audio_seconds"))
        overlap = run.get("overlap_aware") or {}
        exclusive = run.get("utteran_exclusive_evaluator") or {}
        quality: dict[str, Any] = {}
        if _quality_ok(binding):
            if _number(exclusive.get("diarization_error_rate")) is not None:
                quality["der"] = exclusive["diarization_error_rate"]
            if _number(overlap.get("der")) is not None:
                quality["der_overlap_aware"] = overlap["der"]
        load, infer = (
            _number(runtime.get("load_seconds")),
            _number(runtime.get("inference_seconds")),
        )
        peak_mib = _number(runtime.get("peak_rss_mib"))
        records.append(
            make_record(
                source="crossvendor-poc",
                run_kind="real",
                model_state="cold",
                status="ok",
                fixture=binding,
                conditions={
                    **_ASR_SETTINGS_NOT_APPLICABLE,
                    "stage": "diarization",
                    "engine": "sherpa-onnx",
                    "backend": f"onnxruntime:{runtime.get('provider', UNKNOWN)}",
                    "device": "cpu" if runtime.get("provider") == "cpu" else UNKNOWN,
                    "model": "pyannote-segmentation-3.0+embedding",
                    "precision": "int8" if str(name).startswith("int8") else "fp32",
                    "route": f"r-dia:{name}",
                    "batch": f"threads={runtime.get('num_threads', UNKNOWN)}",
                    # Speaker-count options change the output: a quality setting, not a variable.
                    "settings_digest": settings_digest({"case": str(name)}),
                },
                environment=env,
                wall_seconds=None if load is None or infer is None else load + infer,
                load_seconds=load,
                stage_seconds={"inference": infer} if infer is not None else {},
                stages_parallel=False,
                memory={
                    "peak_ram_bytes": {
                        "value": None if peak_mib is None else int(peak_mib * 1024 * 1024),
                        "scope": "process peak RSS",
                    }
                },
                quality=quality,
            )
        )
    return records
