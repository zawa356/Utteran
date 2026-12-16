from __future__ import annotations

import json
import runpy
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

_PROBE = runpy.run_path(
    str(Path(__file__).parents[1] / "tools" / "research" / "xpu_diarization_probe.py")
)
ProbeConfig = _PROBE["ProbeConfig"]
ProbeError = _PROBE["ProbeError"]
Runtime = _PROBE["Runtime"]
StageTimer = _PROBE["StageTimer"]
build_configs = _PROBE["build_configs"]
main = _PROBE["main"]
parse_batches = _PROBE["parse_batches"]
parse_device = _PROBE["parse_device"]
parse_precisions = _PROBE["parse_precisions"]
read_rttm = _PROBE["read_rttm"]
render_table = _PROBE["render_table"]
run_matrix = _PROBE["run_matrix"]
sanitize_error = _PROBE["sanitize_error"]
SCHEMA = _PROBE["SCHEMA"]
# Assembled at runtime so the public-history scanner sees no literal user path.
USER_PATH = "/" + "/".join(("home", "someone", "model.bin"))


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        self.now += 1.0
        return self.now


@dataclass
class Span:
    start: float
    end: float


class Annotation:
    def __init__(self, turns: list[tuple[float, float, str]]) -> None:
        self.turns = turns

    def itertracks(self, yield_label: bool = False) -> Any:
        assert yield_label
        for index, (start, end, speaker) in enumerate(self.turns):
            yield Span(start, end), index, speaker


@dataclass
class Output:
    speaker_diarization: Annotation
    exclusive_speaker_diarization: Annotation


class FakePipeline:
    """Calls hooks the way pyannote 4.0.x SpeakerDiarization.apply does."""

    def __init__(self, fail_on_batch: int | None = None) -> None:
        self.segmentation_batch_size = 1
        self.embedding_batch_size = 1
        self.fail_on_batch = fail_on_batch
        self.calls = 0

    def __call__(self, file: dict[str, Any], hook: Any) -> Output:
        self.calls += 1
        if self.embedding_batch_size == self.fail_on_batch:
            raise RuntimeError(f"XPU out of memory while reading {USER_PATH}")
        for completed in (0, 5, 10):
            hook("segmentation", None, total=10, completed=completed)
        hook("segmentation", object())
        hook("speaker_counting", object())
        hook("embeddings", None, total=4, completed=0)
        hook("embeddings", object(), total=4, completed=4)
        hook("embeddings", object())
        hook("discrete_diarization", object())
        # Larger embedding batches shift one boundary so quality comparison is visible.
        end = 5.0 if self.embedding_batch_size == 1 else 4.0
        turns = [(0.0, end, "A"), (5.0, 10.0, "B")]
        return Output(Annotation(turns), Annotation(turns))


def fake_der(reference: Any, hypothesis: Any) -> float:
    return 0.0 if list(reference) == list(hypothesis) else 0.1


def test_parsers_validate_and_deduplicate() -> None:
    assert parse_batches("1, 8,8,32") == [1, 8, 32]
    assert parse_batches(None) == []
    assert parse_precisions("FP32,bf16") == ["fp32", "bf16"]
    assert parse_device("xpu") == "xpu:0"
    assert parse_device("cpu") == "cpu"
    for bad in ("0", "65", "x"):
        with pytest.raises(ProbeError):
            parse_batches(bad)
    with pytest.raises(ProbeError):
        parse_precisions("int8")
    for bad in ("auto", "npu", "xpu:a"):
        with pytest.raises(ProbeError):
            parse_device(bad)


def test_build_configs_puts_baseline_first_and_caps_sweep() -> None:
    configs = build_configs(32, 32, [1, 32], [32], ["fp32", "bf16"])
    assert configs[0] == ProbeConfig(32, 32, "fp32", baseline=True)
    assert [config.label for config in configs[1:]] == [
        "seg1/emb32/fp32",
        "seg1/emb32/bf16",
        "seg32/emb32/bf16",
    ]
    with pytest.raises(ProbeError, match="max-configs"):
        build_configs(1, 1, [1, 4, 8, 16, 32], [1, 4, 8, 16, 32], ["fp32"], max_configs=12)


def test_stage_timer_uses_final_hooks_and_syncs_each_boundary() -> None:
    syncs: list[int] = []
    timer = StageTimer(Clock(), lambda: syncs.append(1))
    timer.begin()
    FakePipeline()({}, timer)
    stages = timer.finish()
    assert stages == {
        "segmentation": 1.0,
        "speaker_counting": 1.0,
        "embeddings": 1.0,
        "clustering_reconstruct": 1.0,
        "annotation": 1.0,
        "total": 5.0,
    }
    assert timer.totals == {"segmentation": 10, "embeddings": 4}
    assert len(syncs) == 6


def test_stage_timer_reports_unknown_for_missing_boundaries() -> None:
    timer = StageTimer(Clock(), lambda: None)
    timer.begin()
    timer("segmentation", object())
    timer("speaker_counting", object())  # pyannote exits early when nobody speaks
    stages = timer.finish()
    assert stages["embeddings"] is None
    assert stages["clustering_reconstruct"] is None
    assert stages["total"] == 3.0


def test_run_matrix_records_cold_timed_quality_and_continues_after_failure() -> None:
    pipeline = FakePipeline(fail_on_batch=16)
    configs = build_configs(1, 1, [], [8, 16], ["fp32", "bf16"])
    results = run_matrix(
        pipeline,
        {"waveform": None},
        10.0,
        configs,
        Runtime(),
        warmup=1,
        repeat=2,
        der=fake_der,
        reference=[(0.0, 5.0, "A"), (5.0, 10.0, "B")],
        secrets=[USER_PATH],
        clock=Clock(),
    )
    by_label = {ProbeConfig(**entry["config"]).label: entry for entry in results}
    baseline = by_label["seg1/emb1/fp32 (baseline)"]
    assert [run["kind"] for run in baseline["runs"]] == ["cold", "warmup", "timed", "timed"]
    assert baseline["summary"]["timed_runs"] == 2
    assert baseline["summary"]["median_rtf"] == 0.5
    assert baseline["runs"][0]["segmentation_chunks"] == 10
    assert baseline["runs"][0]["embedding_batches"] == 4
    assert baseline["quality"]["regular"]["speaker_count"] == 2
    assert baseline["quality"]["repeats_identical"] is True
    assert baseline["quality"]["der_vs_reference"] == 0.0

    changed = by_label["seg1/emb8/fp32"]
    assert [run["kind"] for run in changed["runs"]] == ["warmup", "timed", "timed"]
    assert changed["effective"] == {"segmentation_batch": 1, "embedding_batch": 8}
    assert changed["quality"]["identical_to_baseline"] is False
    assert changed["quality"]["der_vs_baseline"] == 0.1

    assert by_label["seg1/emb8/bf16"]["status"] == "unsupported"
    failed = by_label["seg1/emb16/fp32"]
    assert failed["status"] == "failed"
    assert failed["error"]["type"] == "RuntimeError"
    assert "someone" not in json.dumps(failed)
    assert len(failed["runs"]) == 1


def test_sanitize_error_removes_paths() -> None:
    windows = "C:" + "\\Users\\someone\\model\\x.bin"
    error = sanitize_error(OSError(f"cannot open {windows} now\nsecond line"))
    assert error == {"type": "OSError", "message": "cannot open <path> now"}


def test_read_rttm(tmp_path: Path) -> None:
    rttm = tmp_path / "ref.rttm"
    rttm.write_text("SPEAKER f 1 0.50 1.25 <NA> <NA> spk1 <NA> <NA>\nnoise\n", encoding="utf-8")
    assert read_rttm(rttm) == [(0.5, 1.75, "spk1")]
    rttm.write_text("", encoding="utf-8")
    with pytest.raises(ProbeError):
        read_rttm(rttm)


def test_plan_lists_configs_without_loading(capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["plan", "--device", "xpu", "--segmentation-batch", "1,8", "--precision", "bf16"])
    out = capsys.readouterr().out
    assert code == 0
    assert "xpu:0" in out
    assert "seg8/emb1/bf16" in out
    assert "3 configurations" in out


def test_run_requires_opt_in_and_explicit_inputs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    output = tmp_path / "result.json"
    assert main(["run", "--device", "cpu", "--synthetic-models", "--output", str(output)]) == 2
    assert "--opt-in" in capsys.readouterr().err
    code = main(["run", "--opt-in", "--device", "auto", "--output", str(output)])
    assert code == 2
    assert "explicit" in capsys.readouterr().err
    code = main(["run", "--opt-in", "--device", "cpu", "--output", str(output)])
    assert code == 2
    assert "--model-dir" in capsys.readouterr().err
    assert not output.exists()


def test_compare_renders_reports_and_rejects_foreign_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    results = run_matrix(
        FakePipeline(),
        {},
        10.0,
        build_configs(1, 1, [], [8], []),
        Runtime(),
        warmup=0,
        repeat=1,
        der=fake_der,
        clock=Clock(),
    )
    report = {"schema": SCHEMA, "device": "xpu:0", "synthetic_models": True, "results": results}
    path = tmp_path / "xpu.json"
    path.write_text(json.dumps(report), encoding="utf-8")
    assert main(["compare", str(path)]) == 0
    table = capsys.readouterr().out
    assert "seg1/emb8/fp32" in table
    assert "0.1000" in table
    assert "synthetic" in table
    assert render_table([report]).count("\n") == 3

    other = tmp_path / "other.json"
    other.write_text("{}", encoding="utf-8")
    assert main(["compare", str(other)]) == 2


def test_probe_keeps_product_entry_points_it_reuses() -> None:
    from utteran.diarization import community, pyannote

    assert callable(community.load_pipeline)
    assert community.SDK_VERSION == "4.0.7"
    assert callable(pyannote._load_pcm_waveform)


def test_quality_errors_are_recorded_and_results_survive_in_caller_list() -> None:
    def broken_der(_reference: Any, _hypothesis: Any) -> float:
        raise ValueError("metric failed for data/ref.rttm")

    collected: list[dict[str, Any]] = []
    returned = run_matrix(
        FakePipeline(),
        {},
        10.0,
        build_configs(1, 1, [], [8], []),
        Runtime(),
        warmup=0,
        repeat=1,
        der=broken_der,
        clock=Clock(),
        results=collected,
    )
    assert returned is collected
    assert [entry["status"] for entry in collected] == ["ok", "ok"]
    assert collected[1]["quality"]["error"] == {
        "type": "ValueError",
        "message": "metric failed for <path>",
    }
