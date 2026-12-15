from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

from utteran.memory import (
    CALIBRATION_MIN_POINTS,
    DEFAULT_MODELS,
    GIB,
    CalibrationPoint,
    CalibrationStore,
    MemoryBudget,
    MemoryReadings,
    PeakModel,
    PeakMonitor,
    assess_memory,
    calculate_budget,
    calibration_scope,
    fit_calibration,
    measure_device_peak,
    plan_diarization_memory,
    read_memory,
)


def test_budget_uses_cuda_free_vram_and_small_default_margin() -> None:
    budget = calculate_budget(
        "cuda:0",
        readings=MemoryReadings(system_available_bytes=100 * GIB, cuda_free_bytes=8 * GIB),
    )
    assert budget.raw_bytes == 8 * GIB
    assert budget.usable_bytes == pytest.approx(7.2 * GIB)
    assert budget.safety_margin == 0.10


def test_budget_uses_smaller_xpu_limit_and_available_ram() -> None:
    budget = calculate_budget(
        "xpu:0",
        readings=MemoryReadings(system_available_bytes=12 * GIB, xpu_limit_bytes=16 * GIB),
    )
    assert budget.raw_bytes == 12 * GIB
    assert budget.usable_bytes == pytest.approx(8.4 * GIB)
    assert budget.safety_margin == 0.30


def test_budget_uses_available_ram_for_cpu_and_custom_margin() -> None:
    budget = calculate_budget(
        "cpu", safety_margin=0.25, readings=MemoryReadings(system_available_bytes=10 * GIB)
    )
    assert budget.raw_bytes == 10 * GIB
    assert budget.usable_bytes == pytest.approx(7.5 * GIB)


def test_missing_reading_is_unknown_not_sufficient() -> None:
    budget = calculate_budget("cuda:0", readings=MemoryReadings())
    result = assess_memory(PeakModel(2.0, 0.1, "test", 1), 10, budget)
    assert budget.usable_bytes is None
    assert result.status == "unknown"


@pytest.mark.parametrize(
    ("usable_gib", "expected"),
    # H2-C P1-1: a local fit above capacity is still only an estimate -> danger.
    [(10.0, "safe"), (6.0, "danger"), (4.9, "danger")],
)
def test_assessment_boundaries(usable_gib: float, expected: str) -> None:
    raw = round(usable_gib / 0.99 * GIB)
    budget = calculate_budget(
        "cpu",
        safety_margin=0.01,
        readings=MemoryReadings(system_available_bytes=raw, system_total_bytes=raw),
    )
    result = assess_memory(PeakModel(5.0, 0.05, "local-calibration", 3), 10, budget)
    assert result.status == expected


def _point(minutes: float, gib: float) -> CalibrationPoint:
    return CalibrationPoint("diarization", "pyannote", "cpu", minutes, round(gib * GIB), "now")


def test_calibration_requires_three_points_and_rejects_outlier() -> None:
    assert CALIBRATION_MIN_POINTS == 3
    assert fit_calibration([_point(10, 2.1), _point(20, 2.2)]) is None
    model = fit_calibration(
        [
            _point(10, 2.1),
            _point(20, 2.2),
            _point(30, 2.3),
            _point(40, 2.4),
            _point(25, 20.0),
        ]
    )
    assert model is not None
    assert model.source == "local-calibration"
    assert model.sample_count == 4
    assert model.base_gib == pytest.approx(2.0, abs=0.01)
    assert model.gib_per_minute == pytest.approx(0.01, abs=0.001)


def test_calibration_rejects_nearly_identical_durations() -> None:
    assert fit_calibration([_point(3.0, 5.0), _point(3.0001, 5.1), _point(3.0002, 4.9)]) is None


def test_store_contains_no_media_name_or_path(tmp_path: Path) -> None:
    path = tmp_path / "memory.json"
    store = CalibrationStore(path)
    store.record("diarization", "pyannote", "cpu", 12.5, 3 * GIB, scope="s1", measured_at="now")
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["schema_version"] == 3
    assert set(payload["points"][0]) == {
        "scope",
        "metric",
        "stage",
        "backend",
        "device_kind",
        "audio_minutes",
        "peak_bytes",
        "measured_at",
    }
    assert store.reset()
    assert not path.exists()


def test_store_prefers_local_fit_after_enough_points(tmp_path: Path) -> None:
    store = CalibrationStore(tmp_path / "memory.json")
    assert store.model("diarization", "pyannote", "cpu").source == "phase3d-r5"  # type: ignore[union-attr]
    for minutes in (10.0, 20.0, 30.0):
        store.record(
            "diarization", "pyannote", "cpu", minutes, round((1 + minutes * 0.02) * GIB), scope="s1"
        )
    model = store.model("diarization", "pyannote", "cpu", scope="s1")
    assert model is not None
    assert model.source == "local-calibration"
    # Unscoped lookups never use local points.
    assert store.model("diarization", "pyannote", "cpu").source == "phase3d-r5"  # type: ignore[union-attr]


def test_peak_monitor_keeps_maximum_sample() -> None:
    values = iter([10, 30, 20])
    monitor = PeakMonitor(lambda _pid: next(values, 20))
    monitor._sample()
    monitor._sample()
    monitor._sample()
    assert monitor.peak_bytes == 30


def _seed(
    store: CalibrationStore,
    device: str,
    metric: str,
    base: float,
    slope: float = 0.01,
    scope: str = "s1",
) -> None:
    for minutes in (10.0, 20.0, 30.0):
        store.record(
            "diarization",
            "pyannote",
            device,
            minutes,
            round((base + slope * minutes) * GIB),
            scope=scope,
            metric=metric,  # type: ignore[arg-type]
        )


def _xpu_cpu_readings(device: str) -> MemoryReadings:
    if device.startswith("xpu"):
        return MemoryReadings(system_available_bytes=10 * GIB, xpu_limit_bytes=6 * GIB)
    return MemoryReadings(system_available_bytes=10 * GIB, system_total_bytes=16 * GIB)


@pytest.mark.parametrize("requested", ["auto", "xpu:0"])
def test_danger_estimate_never_retreats_before_the_run(tmp_path: Path, requested: str) -> None:
    # H2-C P1-1: even a local fit far above capacity with a safe-looking CPU only warns.
    store = CalibrationStore(tmp_path / "memory.json")
    _seed(store, "xpu:0", "device_allocator_peak", 7.0)
    _seed(store, "cpu", "process_working_set", 2.0)
    decision = plan_diarization_memory(
        guard="auto",
        requested_device=requested,
        selected_device="xpu:0",
        backend="pyannote",
        audio_minutes=50,
        safety_margin=0.0,
        store=store,
        scope="s1",
        provider=_xpu_cpu_readings,
    )
    assert decision.assessment is not None
    assert decision.assessment.status == "danger"
    assert decision.assessment.comparable
    assert decision.selected_device == "xpu:0"
    assert not hasattr(decision, "effective_device")


def test_mismatched_metric_default_is_unknown(tmp_path: Path) -> None:
    decision = plan_diarization_memory(
        guard="auto",
        requested_device="auto",
        selected_device="xpu:0",
        backend="pyannote",
        audio_minutes=50,
        safety_margin=0.0,
        store=CalibrationStore(tmp_path / "memory.json"),
        provider=_xpu_cpu_readings,
    )
    assert decision.assessment is not None
    assert decision.assessment.status == "unknown"
    assert decision.assessment.comparable is False


def test_owner_counterexample_three_successful_7_5_gib_runs_on_8_gib_cuda(
    tmp_path: Path,
) -> None:
    # Owner review P1-1: three successful 7.5 GiB peaks on an 8 GiB GPU fit base=7.5,
    # slope=0 above the 7.2 GiB margin line. Those runs succeeded, so the next one must
    # never be refused: it is a warning only.
    store = CalibrationStore(tmp_path / "memory.json")
    _seed(store, "cuda:0", "device_allocator_peak", 7.5, slope=0.0, scope="gpu-a")
    decision = plan_diarization_memory(
        guard="auto",
        requested_device="cuda:0",
        selected_device="cuda:0",
        backend="pyannote",
        audio_minutes=20,
        safety_margin=0.0,
        store=store,
        scope="gpu-a",
        provider=lambda _d: MemoryReadings(cuda_free_bytes=8 * GIB, cuda_total_bytes=8 * GIB),
    )
    assert decision.assessment is not None
    assert decision.assessment.model is not None
    assert decision.assessment.model.source == "local-calibration"
    assert decision.assessment.model.base_gib == pytest.approx(7.5, abs=0.01)
    assert decision.assessment.status == "danger"
    assert decision.selected_device == "cuda:0"


def test_calibration_of_one_gpu_is_never_applied_to_another(tmp_path: Path) -> None:
    # Owner review P1-1: a 1070 Ti's 3.5 GiB points must not be compared with a 1050's
    # 2 GiB, and vice versa, even in the same data root and device kind.
    store = CalibrationStore(tmp_path / "memory.json")
    _seed(store, "cuda:0", "device_allocator_peak", 3.5, slope=0.0, scope="gpu-1070ti")
    _seed(store, "cuda:1", "device_allocator_peak", 1.0, slope=0.0, scope="gpu-1050")
    big = store.model("diarization", "pyannote", "cuda", "device_allocator_peak", "gpu-1070ti")
    small = store.model("diarization", "pyannote", "cuda", "device_allocator_peak", "gpu-1050")
    assert big is not None and small is not None
    assert big.base_gib == pytest.approx(3.5, abs=0.01)
    assert small.base_gib == pytest.approx(1.0, abs=0.01)
    for scope in (None, "gpu-new"):
        fallback = store.model("diarization", "pyannote", "cuda", "device_allocator_peak", scope)
        # Only the bundled working-set reference remains: never comparable with VRAM.
        assert fallback is not None
        assert fallback.source != "local-calibration"
        assert fallback.metric == "process_working_set"


def test_unidentified_device_is_not_recorded(tmp_path: Path) -> None:
    path = tmp_path / "memory.json"
    store = CalibrationStore(path)
    assert store.record("diarization", "pyannote", "cuda:0", 10.0, GIB, scope=None) is None
    assert not path.exists()


def _fake_props_torch(monkeypatch: pytest.MonkeyPatch, props: dict[int, object]) -> None:
    module = types.ModuleType("torch")
    module.cuda = types.SimpleNamespace(  # type: ignore[attr-defined]
        get_device_properties=lambda index: props[index]
    )
    monkeypatch.setitem(sys.modules, "torch", module)


def test_calibration_scope_binds_physical_identity_and_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw_uuid = "GPU-" + "1234abcd" * 4
    same_name = types.SimpleNamespace(uuid=raw_uuid, total_memory=8 * GIB, name="X")
    twin = types.SimpleNamespace(uuid="GPU-" + "feed" * 8, total_memory=8 * GIB, name="X")
    _fake_props_torch(monkeypatch, {0: same_name, 1: twin})
    first = calibration_scope("cuda:0", "m")
    assert first is not None
    assert raw_uuid not in first and "1234abcd" not in first
    # Same model name on a different physical GPU (or reordered ordinals) differs.
    assert calibration_scope("cuda:1", "m") != first
    assert calibration_scope("cuda", "m") == first
    assert calibration_scope("cuda:0", "other-model") != first
    # After an enumeration-order change the same physical GPU keeps its scope.
    _fake_props_torch(monkeypatch, {0: twin, 1: same_name})
    assert calibration_scope("cuda:1", "m") == first


def test_calibration_scope_unknown_without_uuid(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_props_torch(monkeypatch, {0: types.SimpleNamespace(total_memory=8 * GIB)})
    assert calibration_scope("cuda:0", "m") is None
    monkeypatch.setitem(sys.modules, "torch", None)
    assert calibration_scope("cuda:0", "m") is None


@pytest.mark.parametrize("minutes", [0.235, 60.0, 139.0])
@pytest.mark.parametrize("requested", ["auto", "cuda:0"])
def test_fully_free_8gib_cuda_with_default_model_is_not_impossible(
    tmp_path: Path, minutes: float, requested: str
) -> None:
    decision = plan_diarization_memory(
        guard="auto",
        requested_device=requested,
        selected_device="cuda:0",
        backend="pyannote",
        audio_minutes=minutes,
        safety_margin=0.0,
        store=CalibrationStore(tmp_path / "memory.json"),
        provider=lambda _d: MemoryReadings(
            system_available_bytes=32 * GIB, cuda_free_bytes=8 * GIB, cuda_total_bytes=8 * GIB
        ),
    )
    assert decision.assessment is not None
    assert decision.assessment.status == "unknown"
    assert decision.assessment.comparable is False
    assert "指標" in decision.assessment.reason
    assert decision.selected_device == "cuda:0"


def test_default_5_38_gib_budget_not_rejected() -> None:
    budget = calculate_budget(
        "cuda:0",
        safety_margin=0.0,
        readings=MemoryReadings(cuda_free_bytes=round(5.38 * GIB), cuda_total_bytes=8 * GIB),
    )
    assert (
        assess_memory(DEFAULT_MODELS[("diarization", "pyannote", "cuda")], 139, budget).status
        == "unknown"
    )


def _cuda_budget(free: float, total: float, margin: float = 0.1) -> MemoryBudget:
    return calculate_budget(
        "cuda:0",
        safety_margin=margin,
        readings=MemoryReadings(
            cuda_free_bytes=round(free * GIB), cuda_total_bytes=round(total * GIB)
        ),
    )


def test_local_model_above_capacity_is_only_danger() -> None:
    model = PeakModel(8.0, 0.0, "local-calibration", 3, "device_allocator_peak")
    result = assess_memory(model, 10, _cuda_budget(8, 8))
    assert result.status == "danger"
    assert result.comparable
    assert "実行は止めません" in result.reason


def test_base_above_free_but_within_capacity_is_danger() -> None:
    model = PeakModel(6.0, 0.0, "local-calibration", 3, "device_allocator_peak")
    result = assess_memory(model, 10, _cuda_budget(4, 12))
    assert result.status == "danger"
    assert "空き容量" in result.reason


def test_unverified_comparable_model_is_danger() -> None:
    model = PeakModel(20.0, 0.0, "one-point", 1, "device_allocator_peak")
    assert assess_memory(model, 10, _cuda_budget(4, 8)).status == "danger"


def test_default_models_are_working_set_and_unchanged() -> None:
    assert all(m.metric == "process_working_set" for m in DEFAULT_MODELS.values())
    assert DEFAULT_MODELS[("diarization", "pyannote", "cuda")].base_gib == 7.31


def test_fit_filters_by_metric(tmp_path: Path) -> None:
    store = CalibrationStore(tmp_path / "memory.json")
    _seed(store, "cuda:0", "device_allocator_peak", 3.0)
    device = store.model(
        "diarization", "pyannote", "cuda", metric="device_allocator_peak", scope="s1"
    )
    assert device is not None
    assert device.source == "local-calibration"
    assert device.metric == "device_allocator_peak"
    working = store.model("diarization", "pyannote", "cuda", scope="s1")
    assert working is not None
    assert working.source != "local-calibration"
    assert working.base_gib == 7.31


def _schema1_bytes() -> bytes:
    payload = {
        "schema_version": 1,
        "points": [
            {
                "stage": "diarization",
                "backend": "pyannote",
                "device_kind": "cuda",
                "audio_minutes": 3.0,
                "peak_bytes": 5 * GIB,
                "measured_at": "t",
            }
        ],
    }
    return json.dumps(payload).encode()


def test_legacy_file_is_read_only_and_never_written(tmp_path: Path) -> None:
    # H2-C P2-1: new observations go to their own file; the legacy file stays as is.
    legacy = tmp_path / "memory-calibration.json"
    current = tmp_path / "memory-calibration-v3.json"
    original = _schema1_bytes()
    legacy.write_bytes(original)
    store = CalibrationStore(current, legacy)
    assert store.load() == []
    assert store.legacy_point_count() == 1
    store.record("diarization", "pyannote", "cpu", 1.0, GIB, scope="s1", measured_at="t")
    assert legacy.read_bytes() == original
    assert json.loads(current.read_text(encoding="utf-8"))["schema_version"] == 3
    assert store.reset()
    assert legacy.read_bytes() == original
    assert sorted(path.name for path in tmp_path.iterdir()) == [legacy.name]


def test_old_profile_writing_the_legacy_file_cannot_erase_new_points(tmp_path: Path) -> None:
    # Old and new profiles alternate on one data root; the old one rewrites only its file.
    legacy = tmp_path / "memory-calibration.json"
    current = tmp_path / "memory-calibration-v3.json"
    store = CalibrationStore(current, legacy)
    _seed(store, "cuda:0", "device_allocator_peak", 3.0)
    legacy.write_bytes(_schema1_bytes())  # what a 0.1.73 profile does
    _seed(store, "cuda:0", "device_allocator_peak", 3.0)
    legacy.write_bytes(_schema1_bytes())
    assert len(store.load()) == 6
    assert (
        store.model("diarization", "pyannote", "cuda", "device_allocator_peak", "s1").source
        == "local-calibration"
    )  # type: ignore[union-attr]


def test_default_store_paths_are_separate(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    store = CalibrationStore()
    assert store.path != store.legacy_path
    assert store.legacy_path is not None
    assert store.path.name == "memory-calibration-v3.json"
    assert store.legacy_path.name == "memory-calibration.json"


@pytest.mark.parametrize("content", ['{"schema_version": 99, "points": []}', "{not json", "[]"])
def test_unknown_or_corrupt_store_is_never_overwritten(tmp_path: Path, content: str) -> None:
    path = tmp_path / "memory.json"
    path.write_text(content, encoding="utf-8")
    store = CalibrationStore(path)
    assert store.load() == []
    store.record("diarization", "pyannote", "cpu", 1.0, GIB, scope="s1")
    assert path.read_text(encoding="utf-8") == content


def _fake_torch(monkeypatch: pytest.MonkeyPatch, *, fail: bool = False) -> list[tuple[str, int]]:
    calls: list[tuple[str, int]] = []

    def reset(index: int) -> None:
        if fail:
            raise RuntimeError("no api")
        calls.append(("reset", index))

    def peak(index: int) -> int:
        if fail:
            raise RuntimeError("no api")
        calls.append(("peak", index))
        return 3 * GIB

    def reserved(index: int) -> int:
        calls.append(("baseline", index))
        return GIB

    namespace = types.SimpleNamespace(
        reset_peak_memory_stats=reset, max_memory_reserved=peak, memory_reserved=reserved
    )
    module = types.ModuleType("torch")
    module.cuda = namespace  # type: ignore[attr-defined]
    module.xpu = namespace  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "torch", module)
    return calls


def test_measure_device_peak_with_fake_torch(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _fake_torch(monkeypatch)
    with measure_device_peak("cuda:1") as holder:
        assert holder.peak_bytes is None
    # The reservation already held at stage start (1 GiB) is not an added requirement.
    assert holder.peak_bytes == 2 * GIB
    assert calls == [("reset", 1), ("baseline", 1), ("peak", 1)]
    with measure_device_peak("xpu") as xpu:
        pass
    assert xpu.peak_bytes == 2 * GIB


def test_measure_device_peak_never_raises_and_skips_cpu(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_torch(monkeypatch, fail=True)
    with measure_device_peak("cuda:0") as holder:
        pass
    assert holder.peak_bytes is None
    calls = _fake_torch(monkeypatch)
    with measure_device_peak("cpu") as cpu:
        pass
    assert cpu.peak_bytes is None
    assert calls == []
    monkeypatch.setitem(sys.modules, "torch", None)
    with measure_device_peak("cuda:0") as missing:
        pass
    assert missing.peak_bytes is None


@pytest.mark.parametrize("guard,requested", [("warn", "auto"), ("auto", "xpu:0")])
def test_warn_or_explicit_device_never_retreats(tmp_path: Path, guard: str, requested: str) -> None:
    decision = plan_diarization_memory(
        guard=guard,
        requested_device=requested,
        selected_device="xpu:0",
        backend="pyannote",
        audio_minutes=50,
        safety_margin=0.0,
        store=CalibrationStore(tmp_path / "memory.json"),
        provider=lambda _device: MemoryReadings(
            system_available_bytes=10 * GIB, xpu_limit_bytes=6 * GIB
        ),
    )
    assert decision.selected_device == "xpu:0"


def test_debug_budget_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("UTTERAN_DEBUG_MEMORY_BUDGET_GIB", "1.25")
    assert read_memory("cpu").system_available_bytes == round(1.25 * GIB)


def test_guard_off_never_assesses_or_retreats(tmp_path: Path) -> None:
    # H2-C: off disables only the estimate preflight; the explicit device is kept as is.
    def provider(_device: str) -> MemoryReadings:
        raise AssertionError("guard=off must not probe memory")

    decision = plan_diarization_memory(
        guard="off",
        requested_device="auto",
        selected_device="cuda:0",
        backend="pyannote",
        audio_minutes=600,
        safety_margin=0.0,
        store=CalibrationStore(tmp_path / "memory.json"),
        provider=provider,
    )
    assert decision.assessment is None
    assert decision.selected_device == "cuda:0"


def test_cuda_budget_reads_the_selected_ordinal(monkeypatch: pytest.MonkeyPatch) -> None:
    # H2-C ADD-02: the budget is read through the same runtime ordinal pyannote runs on.
    queried: list[int] = []

    def mem_get_info(index: int) -> tuple[int, int]:
        queried.append(index)
        return (7 * GIB, 8 * GIB) if index == 1 else (1 * GIB, 2 * GIB)

    module = types.ModuleType("torch")
    module.cuda = types.SimpleNamespace(mem_get_info=mem_get_info)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "torch", module)
    monkeypatch.delenv("UTTERAN_DEBUG_MEMORY_BUDGET_GIB", raising=False)

    readings = read_memory("cuda:1")

    assert queried == [1]
    assert (readings.cuda_free_bytes, readings.cuda_total_bytes) == (7 * GIB, 8 * GIB)


def test_cuda_budget_counts_this_process_allocator_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    # Reserved-but-unallocated memory of this process is reusable by the next stage.
    module = types.ModuleType("torch")
    module.cuda = types.SimpleNamespace(  # type: ignore[attr-defined]
        mem_get_info=lambda _i: (2 * GIB, 8 * GIB),
        memory_reserved=lambda _i: 3 * GIB,
        memory_allocated=lambda _i: 1 * GIB,
    )
    monkeypatch.setitem(sys.modules, "torch", module)
    monkeypatch.delenv("UTTERAN_DEBUG_MEMORY_BUDGET_GIB", raising=False)
    assert read_memory("cuda:0").cuda_free_bytes == 4 * GIB


def test_bundled_default_is_never_verified_even_with_three_points() -> None:
    # H2-C: one lab machine's numbers must not prove "impossible" on another machine.
    vulkan = DEFAULT_MODELS[("asr", "whisper-cpp", "vulkan")]
    assert vulkan.sample_count >= CALIBRATION_MIN_POINTS
    assert vulkan.local is False
    budget = calculate_budget(
        "vulkan",
        readings=MemoryReadings(system_available_bytes=GIB, system_total_bytes=GIB),
    )
    assert assess_memory(vulkan, 10, budget).status == "danger"


def test_point_without_known_metric_is_not_relabelled(tmp_path: Path) -> None:
    path = tmp_path / "memory.json"
    original = json.dumps(
        {
            "schema_version": 3,
            "points": [
                {
                    "stage": "diarization",
                    "backend": "pyannote",
                    "device_kind": "cuda",
                    "audio_minutes": 10.0,
                    "peak_bytes": GIB,
                    "measured_at": "2026-12-15T00:00:00+09:00",
                }
            ],
        }
    )
    path.write_text(original, encoding="utf-8")
    store = CalibrationStore(path)
    assert store.load() == []
    store.record(
        "diarization", "pyannote", "cuda:0", 20.0, GIB, scope="s1", metric="device_allocator_peak"
    )
    assert path.read_text(encoding="utf-8") == original


def test_fit_ignores_points_of_another_metric() -> None:
    points = [
        CalibrationPoint("diarization", "pyannote", "cuda", m, int(g * GIB), "t", metric)
        for m, g, metric in [
            (10, 2.0, "device_allocator_peak"),
            (30, 2.2, "device_allocator_peak"),
            (60, 2.5, "process_working_set"),
            (90, 2.8, "process_working_set"),
        ]
    ]
    assert fit_calibration(points, "device_allocator_peak") is None
