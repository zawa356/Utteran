"""Run records: fixed fields, value validation, grouping, aggregation and comparability.

A run record (``RUN_SCHEMA``) is one measured (or failed/skipped) execution. Adapters turn the
existing result formats into records; D2 and later tools may emit records directly.

Rules (fail closed):

* Missing values stay ``"unknown"``; they are never filled with 0.
* A number that is NaN, infinite, negative or of the wrong type makes the record invalid with
  a fixed code; invalid records are counted but never aggregated.
* RTF is ``wall_seconds / audio_seconds`` (lower is faster); ``speed_factor`` is
  ``audio_seconds / wall_seconds`` (higher is faster). Both are named explicitly.
* Stage times are aggregated separately from the total; the sum of stages is not the total.
  A stage sum is reported only for records that declare ``stage_coverage: "complete"`` and
  have a number for every listed stage; partial or unknown coverage is counted, never summed
  into the total. ``parallel_overlap_seconds`` (stage sum minus wall) uses only those complete
  sums, and only for records that declare ``stages_parallel: true``.
* Memory values keep their measurement scope; values with different scopes are not merged.
* A record with a reused stage or ``reused`` model state is never a performance comparison,
  even against another reused record. Synthetic or mock runs are never compared with real
  inference; different corpora or quality settings are never put in one comparison.
* Equality must be proven: every required quality setting (``REQUIRED_QUALITY_KEYS``),
  every environment key and the model state must be known on both sides. ``unknown`` on
  either side makes the pair not comparable; ``not_applicable`` (the setting does not apply
  to the measured stage) is a known value. The reasons are listed, not silently dropped.
"""

from __future__ import annotations

import hashlib
import json
import math
import statistics
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from tools.research.benchmark_evaluation import RUN_SCHEMA, UNKNOWN

MODEL_STATES = frozenset({"cold", "warm", "cold-child", "reused", UNKNOWN})
RUN_KINDS = frozenset({"real", "synthetic", "mock"})
STATUSES = frozenset({"ok", "failed", "skipped"})
BINDINGS = frozenset({"verified", "declared", "clip", "mismatch", UNKNOWN})
#: Measured component: the thing being compared may differ between groups.
VARIABLE_KEYS = ("engine", "backend", "device", "route", "batch")
#: Output-affecting settings: must be identical for a performance comparison.
QUALITY_SETTING_KEYS = (
    "stage",
    "model",
    "revision",
    "precision",
    "vad",
    "beam_size",
    "word_timestamps",
    "timestamps",
    "settings_digest",
)
#: Must be known (a value or ``not_applicable``) on both sides; ``settings_digest`` is extra:
#: compared when either side has it, so a digest on one side only is unknown on the other.
REQUIRED_QUALITY_KEYS = tuple(key for key in QUALITY_SETTING_KEYS if key != "settings_digest")
#: All required; ``gpu``/``driver`` take ``not_applicable`` for a CPU-only run.
ENVIRONMENT_KEYS = ("os", "architecture", "cpu", "gpu", "runtime", "driver")
STAGE_COVERAGE = frozenset({"complete", "partial", UNKNOWN})
MEMORY_KEYS = ("peak_ram_bytes", "peak_vram_bytes", "shared_gpu_bytes")
QUALITY_METRICS = ("cer", "der", "der_pyannote", "der_overlap_aware")


class RecordError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _checked(value: Any, location: str, errors: list[str]) -> float | None:
    """A non-negative finite number, ``None`` for unknown; anything else is an error."""
    if value is None or value == UNKNOWN:
        return None
    if not _is_number(value) or not math.isfinite(value) or value < 0:
        errors.append(f"invalid_value:{location}")
        return None
    return float(value)


def _text(value: Any) -> str:
    if value is None or value == "":
        return UNKNOWN
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def settings_digest(settings: Mapping[str, Any]) -> str:
    """Stable digest of an arbitrary settings mapping (values are not published)."""
    encoded = json.dumps(settings, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:16]


@dataclass
class RunRecord:
    """Normalized run record; build with :func:`make_record` or :func:`load_record`."""

    payload: dict[str, Any]
    errors: list[str] = field(default_factory=list)

    @property
    def valid(self) -> bool:
        return not self.errors

    def condition_key(self) -> tuple[tuple[str, str], ...]:
        conditions = self.payload["conditions"]
        environment = self.payload["environment"]
        fixture = self.payload["fixture"]
        return (
            ("fixture", _text(fixture.get("fixture_digest") or fixture.get("audio_sha256"))),
            ("audio_seconds", _text(fixture.get("audio_seconds"))),
            ("run_kind", self.payload["run_kind"]),
            ("model_state", self.payload["model_state"]),
            ("reused_stages", ",".join(sorted(map(str, self.payload["reused_stages"]))) or "none"),
            *((key, _text(conditions.get(key))) for key in (*QUALITY_SETTING_KEYS, *VARIABLE_KEYS)),
            *((f"env.{key}", _text(environment.get(key))) for key in ENVIRONMENT_KEYS),
        )

    def label(self) -> str:
        conditions = self.payload["conditions"]
        parts = [
            _text(conditions.get("backend")),
            _text(conditions.get("device")),
            _text(conditions.get("model")),
            _text(conditions.get("precision")),
            self.payload["model_state"],
        ]
        batch = conditions.get("batch")
        if batch not in (None, UNKNOWN):
            parts.insert(3, f"batch={batch}")
        return "/".join(parts)


def make_record(
    *,
    source: str,
    run_kind: str,
    model_state: str,
    status: str,
    fixture: Mapping[str, Any],
    conditions: Mapping[str, Any],
    environment: Mapping[str, Any],
    wall_seconds: Any = None,
    load_seconds: Any = None,
    stage_seconds: Mapping[str, Any] | None = None,
    stages_parallel: bool | str = UNKNOWN,
    stage_coverage: str = UNKNOWN,
    memory: Mapping[str, Mapping[str, Any]] | None = None,
    reused_stages: Sequence[str] = (),
    quality: Mapping[str, Any] | None = None,
    notes: Sequence[str] = (),
) -> RunRecord:
    payload = {
        "schema": RUN_SCHEMA,
        "source": source,
        "run_kind": run_kind,
        "model_state": model_state,
        "status": status,
        "fixture": dict(fixture),
        "conditions": {
            key: conditions.get(key, UNKNOWN) for key in (*QUALITY_SETTING_KEYS, *VARIABLE_KEYS)
        },
        "environment": {key: environment.get(key, UNKNOWN) for key in ENVIRONMENT_KEYS},
        "timing": {
            "wall_seconds": UNKNOWN if wall_seconds is None else wall_seconds,
            "load_seconds": UNKNOWN if load_seconds is None else load_seconds,
            "stage_seconds": dict(stage_seconds or {}),
            "stages_parallel": stages_parallel,
            "stage_coverage": stage_coverage,
        },
        "memory": {
            key: dict((memory or {}).get(key) or {"value": UNKNOWN, "scope": UNKNOWN})
            for key in MEMORY_KEYS
        },
        "reused_stages": list(reused_stages),
        "quality": dict(quality or {}),
        "notes": list(notes),
    }
    return load_record(payload)


def load_record(payload: Mapping[str, Any]) -> RunRecord:
    """Validate a record payload; structural problems raise, value problems are recorded."""
    if payload.get("schema") != RUN_SCHEMA:
        raise RecordError("run_schema_unsupported")
    for key in ("fixture", "conditions", "environment", "timing", "memory", "quality"):
        if not isinstance(payload.get(key), dict):
            raise RecordError(f"run_field_missing:{key}")
    record = RunRecord(json.loads(json.dumps(payload, allow_nan=True)))
    data, errors = record.payload, record.errors
    if data.get("run_kind") not in RUN_KINDS:
        errors.append("run_kind_unknown")
    if data.get("model_state") not in MODEL_STATES:
        errors.append("model_state_unknown")
    if data.get("status") not in STATUSES:
        errors.append("status_unknown")
    fixture = data["fixture"]
    if fixture.get("binding", UNKNOWN) not in BINDINGS:
        errors.append("fixture_binding_unknown")
    audio = _checked(fixture.get("audio_seconds"), "fixture.audio_seconds", errors)
    if audio == 0:
        errors.append("invalid_value:fixture.audio_seconds")
    timing = data["timing"]
    _checked(timing.get("wall_seconds"), "timing.wall_seconds", errors)
    _checked(timing.get("load_seconds"), "timing.load_seconds", errors)
    stages = timing.get("stage_seconds")
    if not isinstance(stages, dict):
        errors.append("invalid_value:timing.stage_seconds")
    else:
        for name, value in stages.items():
            _checked(value, f"timing.stage_seconds.{name}", errors)
    coverage = timing.get("stage_coverage", UNKNOWN)
    if coverage not in STAGE_COVERAGE:
        errors.append("invalid_value:timing.stage_coverage")
    elif coverage == "complete" and (
        not isinstance(stages, dict)
        or not stages
        or any(_number_or_none(v) is None for v in stages.values())
    ):
        errors.append("stage_coverage_inconsistent")
    for key in MEMORY_KEYS:
        entry = data["memory"].get(key)
        if not isinstance(entry, dict):
            errors.append(f"invalid_value:memory.{key}")
            continue
        _checked(entry.get("value"), f"memory.{key}", errors)
    for name, value in data["quality"].items():
        if name not in QUALITY_METRICS:
            errors.append(f"quality_metric_unknown:{name}")
        else:
            _checked(value, f"quality.{name}", errors)
    if data.get("status") == "ok" and timing.get("wall_seconds") in (None, UNKNOWN):
        errors.append("ok_run_without_wall_seconds")
    return record


def _summary(values: Iterable[float | None]) -> dict[str, Any]:
    numbers = [v for v in values if v is not None]
    if not numbers:
        return {"n": 0, "median": UNKNOWN, "min": UNKNOWN, "max": UNKNOWN}
    return {
        "n": len(numbers),
        "median": round(statistics.median(numbers), 6),
        "min": round(min(numbers), 6),
        "max": round(max(numbers), 6),
    }


def _number_or_none(value: Any) -> float | None:
    return float(value) if _is_number(value) and math.isfinite(value) and value >= 0 else None


def _stages(record: RunRecord) -> dict[str, Any]:
    stages = record.payload["timing"].get("stage_seconds")
    return stages if isinstance(stages, dict) else {}


def _complete_stage_sum(record: RunRecord) -> float | None:
    stages = _stages(record)
    if record.payload["timing"].get("stage_coverage") != "complete" or not stages:
        return None
    values = [_number_or_none(v) for v in stages.values()]
    if any(v is None for v in values):
        return None
    return sum(v for v in values if v is not None)


@dataclass
class Group:
    key: tuple[tuple[str, str], ...]
    records: list[RunRecord]

    @property
    def label(self) -> str:
        return self.records[0].label()

    @property
    def payload(self) -> dict[str, Any]:
        return self.records[0].payload

    def ok(self) -> list[RunRecord]:
        return [r for r in self.records if r.valid and r.payload["status"] == "ok"]

    def summary(self) -> dict[str, Any]:
        ok = self.ok()
        audio = _number_or_none(self.payload["fixture"].get("audio_seconds"))
        walls = [_number_or_none(r.payload["timing"]["wall_seconds"]) for r in ok]
        stage_names = sorted({name for r in ok for name in r.payload["timing"]["stage_seconds"]})
        stages = {
            name: _summary(
                _number_or_none(r.payload["timing"]["stage_seconds"].get(name)) for r in ok
            )
            for name in stage_names
        }
        # Only complete coverage with every stage measured gives a sum; a partial sum would
        # look like a full total (and a too-small overlap), so it is counted, not summed.
        stage_sums = [_complete_stage_sum(r) for r in ok]
        incomplete = sum(
            1 for r, total in zip(ok, stage_sums, strict=True) if total is None and _stages(r)
        )
        parallel = [
            max(0.0, s - w)
            for r, s, w in zip(ok, stage_sums, walls, strict=True)
            if r.payload["timing"].get("stages_parallel") is True
            and s is not None
            and w is not None
        ]
        memory: dict[str, Any] = {}
        for key in MEMORY_KEYS:
            by_scope: dict[str, list[float]] = {}
            for r in ok:
                entry = r.payload["memory"][key]
                value = _number_or_none(entry.get("value"))
                if value is not None:
                    by_scope.setdefault(_text(entry.get("scope")), []).append(value)
            memory[key] = {
                scope: {"max": max(v), "n": len(v)} for scope, v in sorted(by_scope.items())
            } or UNKNOWN
        quality = {
            name: _summary(_number_or_none(r.payload["quality"].get(name)) for r in ok)
            for name in QUALITY_METRICS
            if any(name in r.payload["quality"] for r in ok)
        }
        return {
            "label": self.label,
            "conditions": dict(self.key),
            "counts": {
                "total": len(self.records),
                "ok": len(ok),
                "failed": sum(r.valid and r.payload["status"] == "failed" for r in self.records),
                "skipped": sum(r.valid and r.payload["status"] == "skipped" for r in self.records),
                "invalid": sum(not r.valid for r in self.records),
            },
            "invalid_reasons": sorted({e for r in self.records for e in r.errors}),
            "fixture_binding": sorted(
                {_text(r.payload["fixture"].get("binding")) for r in self.records}
            ),
            "audio_seconds": UNKNOWN if audio is None else audio,
            "wall_seconds": _summary(walls),
            "load_seconds": _summary(
                _number_or_none(r.payload["timing"]["load_seconds"]) for r in ok
            ),
            "rtf": _summary(w / audio if w is not None and audio else None for w in walls),
            "speed_factor": _summary(audio / w if w and audio else None for w in walls),
            "stage_seconds": stages,
            "stage_sum_seconds": _summary(stage_sums),
            "stage_sum_excluded_runs": incomplete,
            "parallel_overlap_seconds": _summary(parallel) if parallel else UNKNOWN,
            "memory": memory,
            "quality": quality,
            "reused_stages": sorted({s for r in self.records for s in r.payload["reused_stages"]}),
        }


def group_records(records: Sequence[RunRecord]) -> list[Group]:
    groups: dict[tuple[tuple[str, str], ...], Group] = {}
    for record in records:
        key = record.condition_key()
        groups.setdefault(key, Group(key, [])).records.append(record)
    return list(groups.values())


def comparability(baseline: Group, candidate: Group) -> list[str]:
    """Reasons why *candidate* cannot be compared with *baseline* for performance (empty: OK)."""
    reasons: list[str] = []
    left, right = dict(baseline.key), dict(candidate.key)
    if left["fixture"] == UNKNOWN or right["fixture"] == UNKNOWN:
        reasons.append("fixture_unknown")
    elif left["fixture"] != right["fixture"]:
        reasons.append("fixture_mismatch")
    if left["audio_seconds"] != right["audio_seconds"]:
        reasons.append("audio_duration_mismatch")
    for group in (baseline, candidate):
        bindings = {_text(r.payload["fixture"].get("binding")) for r in group.records}
        if bindings & {"clip", "mismatch", UNKNOWN}:
            reasons.append("fixture_binding_not_verified")
            break
    if left["run_kind"] != right["run_kind"]:
        reasons.append("run_kind_mismatch")
    elif left["run_kind"] != "real":
        reasons.append(f"not_real_inference:{left['run_kind']}")
    if UNKNOWN in (left["model_state"], right["model_state"]):
        reasons.append("model_state_unknown")
    elif left["model_state"] != right["model_state"]:
        reasons.append("model_state_mismatch")
    # Reuse is excluded on either side, even when both reused the same stages: a cached
    # result is not inference time.
    if (
        "reused" in (left["model_state"], right["model_state"])
        or left["reused_stages"] != "none"
        or right["reused_stages"] != "none"
    ):
        reasons.append("cache_reuse_not_inference")
    for key in QUALITY_SETTING_KEYS:
        values = (left[key], right[key])
        if key not in REQUIRED_QUALITY_KEYS and values == (UNKNOWN, UNKNOWN):
            continue
        if UNKNOWN in values:
            reasons.append(f"quality_setting_unknown:{key}")
        elif values[0] != values[1]:
            reasons.append(f"quality_setting_mismatch:{key}")
    for key in ENVIRONMENT_KEYS:
        values = (left[f"env.{key}"], right[f"env.{key}"])
        if UNKNOWN in values:
            reasons.append(f"environment_unknown:{key}")
        elif values[0] != values[1]:
            reasons.append(f"environment_mismatch:{key}")
    if not baseline.ok() or not candidate.ok():
        reasons.append("no_successful_run")
    return sorted(set(reasons))
