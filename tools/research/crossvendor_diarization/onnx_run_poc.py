"""F research PoC runner: ONNX Runtime diarization adapter on synthetic graphs (CPU only here).

Everything is written under ``--out`` (use a temporary directory; nothing here is committed):
self-generated ONNX graphs, the #120 synthetic Japanese mix fixture, and a content-free report
(timestamps, labels, metrics). Two subcommands::

    # Full pipeline on the #120 fixture with stock ORT (CPU EP)
    uv run --frozen --with onnxruntime==1.32.0 --with onnx==1.23.2 python -m \
        tools.research.crossvendor_diarization.onnx_run_poc pipeline --out <tmp>

    # Provider probe: what the installed package lists, what each request does
    uv run --frozen --with onnxruntime-openvino==1.24.1 --with onnx==1.23.2 python -m \
        tools.research.crossvendor_diarization.onnx_run_poc probe --out <tmp>

The synthetic graphs are not diarization models. The numbers prove the plumbing (time axis,
overlap handling, speaker-count options, result type, aligner) and nothing about real speech.
"""

from __future__ import annotations

import argparse
import itertools
import json
import platform
from pathlib import Path
from typing import Any

import numpy as np

from tools.research.crossvendor_diarization import onnx_synthetic as synthetic
from tools.research.crossvendor_diarization.make_fixture import build
from tools.research.crossvendor_diarization.onnx_backend import (
    EmbeddingContract,
    ModelPin,
    OnnxDiarizationBackend,
    PipelineConfig,
    SegmentationContract,
)
from tools.research.crossvendor_diarization.onnx_providers import (
    PROVIDERS,
    ProviderRefused,
    ProviderRequest,
    node_placement,
    probe_provider,
)
from tools.research.crossvendor_diarization.run_poc import evaluate, normalize_truth
from tools.research.crossvendor_diarization.sherpa_backend import _peak_rss_mib
from utteran.types import DiarizationOptions

SEGMENTATION = SegmentationContract(
    input_name="waveform",
    output_name="powerset",
    window_samples=synthetic.SEG_WINDOW,
    step_samples=synthetic.SEG_STEP,
    frames_per_window=synthetic.SEG_FRAMES,
    frame_step_samples=synthetic.SEG_FRAME,
)
EMBEDDING = EmbeddingContract(
    input_name="waveform",
    output_name="embedding",
    dim=synthetic.EMB_BINS,
    input_multiple=synthetic.EMB_FRAME,
    min_samples=4_000,  # 0.25 s of speech
)
# cluster_threshold was read off this fixture's own merge distances (tuned to the fixture, so
# the "auto" speaker count says nothing about generalisation).
CONFIG = PipelineConfig(cluster_threshold=0.07, min_duration_on=0.1, min_duration_off=0.3)


def build_models(root: Path) -> tuple[ModelPin, ModelPin]:
    seg = root / "synthetic_segmentation.onnx"
    emb = root / "synthetic_embedding.onnx"
    return (
        ModelPin(seg, synthetic.segmentation_graph(seg)),
        ModelPin(emb, synthetic.embedding_graph(emb)),
    )


def _versions() -> dict[str, str]:
    import onnx  # type: ignore[import-not-found]
    import onnxruntime  # type: ignore[import-not-found]

    return {
        "onnxruntime_module": onnxruntime.__name__,
        "onnxruntime": onnxruntime.__version__,
        "onnx": onnx.__version__,
        "numpy": np.__version__,
        "python": platform.python_version(),
        "machine": platform.machine(),
    }


def run_pipeline(out: Path, threads: int, cases: list[str]) -> dict[str, Any]:
    out.mkdir(parents=True, exist_ok=True)
    seg_pin, emb_pin = build_models(out / "models")
    wav, truth_path = build(out / "fixture")
    truth = normalize_truth(json.loads(truth_path.read_text(encoding="utf-8")))
    available = {
        "cpu": (ProviderRequest("cpu", threads=threads), ProviderRequest("cpu", threads=threads)),
        "cpu_split_threads": (
            ProviderRequest("cpu", threads=1),
            ProviderRequest("cpu", threads=threads),
        ),
        "openvino_seg_cpu_emb": (
            ProviderRequest("openvino", {"device_type": "CPU"}, threads),
            ProviderRequest("cpu", threads=threads),
        ),
    }
    options = {
        "auto": DiarizationOptions(),
        "num3": DiarizationOptions(num_speakers=3),
        "minmax_2_4": DiarizationOptions(min_speakers=2, max_speakers=4),
    }
    report: dict[str, Any] = {
        "environment": _versions() | {"gpu": "NOT_RUN (no GPU in this environment)"},
        "models": {"segmentation_sha256": seg_pin.sha256, "embedding_sha256": emb_pin.sha256},
        "fixture": truth["fixture_id"],
        "config": {key: getattr(CONFIG, key) for key in CONFIG.__dataclass_fields__},
        "runs": {},
    }
    reference_turns: dict[str, Any] = {}
    for case in cases:
        seg_request, emb_request = available[case]
        for name, option in options.items():
            key = f"{case}/{name}"
            backend = OnnxDiarizationBackend(
                seg_pin, SEGMENTATION, emb_pin, EMBEDDING, seg_request, emb_request, CONFIG
            )
            try:
                backend.load()
            except ProviderRefused as error:
                report["runs"][key] = {"status": "REFUSED", "code": error.code}
                continue
            result = backend.diarize(wav, option)
            backend.unload()
            metrics = backend.last_metrics | {"peak_rss_mib": _peak_rss_mib()}
            entry = evaluate(result, truth, metrics)
            entry["preflight"] = {k: v.to_dict() for k, v in backend.preflight.items()}
            entry["evidence"] = {k: v.to_dict() for k, v in backend.evidence.items()}
            entry["fragmentation"] = {
                "hypothesis_turns": len(result.turns),
                "hypothesis_exclusive_turns": len(result.exclusive_turns or []),
                "reference_turns": len(truth["turns"]),
                "reference_exclusive_turns": len(truth["exclusive_turns"]),
            }
            entry["timeline_regular_vs_exclusive_ok"] = _timeline_consistent(result)
            turns = [(t.start, t.end, t.speaker) for t in result.turns]
            entry["identical_to_cpu_case"] = (
                reference_turns.get(name) == turns if name in reference_turns else None
            )
            reference_turns.setdefault(name, turns)
            entry["status"] = "RUN"
            report["runs"][key] = entry
    (out / "report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return report


def _timeline_consistent(result: Any) -> bool:
    """Exclusive turns lie inside the regular speech union and never overlap each other."""
    exclusive = sorted(result.exclusive_turns or [], key=lambda t: t.start)
    if any(a.end > b.start + 1e-9 for a, b in itertools.pairwise(exclusive)):
        return False
    for turn in exclusive:
        mid = (turn.start + turn.end) / 2
        if not any(t.speaker == turn.speaker and t.start <= mid < t.end for t in result.turns):
            return False
    return True


def run_probe(out: Path) -> dict[str, Any]:
    import onnxruntime as ort

    out.mkdir(parents=True, exist_ok=True)
    seg_pin, _ = build_models(out / "models")
    contrib = out / "models" / "synthetic_contrib.onnx"
    synthetic.contrib_op_graph(contrib)
    seg_feeds = {"waveform": np.zeros((1, 1, synthetic.SEG_WINDOW), np.float32)}
    contrib_feeds = {"x": np.ones((1, 4), np.float32)}
    report: dict[str, Any] = {
        "environment": _versions(),
        "available_providers": list(ort.get_available_providers()),
        "requests": {},
    }
    for name in PROVIDERS:
        options = {"device_type": "CPU"} if name == "openvino" else {}
        for label, model, feeds in (
            ("segmentation", seg_pin.path, seg_feeds),
            ("contrib_op", contrib, contrib_feeds),
        ):
            request = ProviderRequest(name, options)
            try:
                evidence = probe_provider(model, request, feeds)
                outcome: dict[str, Any] = {"status": "OK"} | evidence.to_dict()
            except ProviderRefused as error:
                outcome = {"status": "REFUSED", "code": error.code}
            report["requests"][f"{name}/{label}"] = outcome
    if "OpenVINOExecutionProvider" in report["available_providers"]:
        # Control: same contrib graph without disabling CPU fallback shows the silent split.
        options_ = ort.SessionOptions()
        options_.enable_profiling = True
        options_.profile_file_prefix = str(out / "control")
        session = ort.InferenceSession(
            str(contrib),
            options_,
            providers=[("OpenVINOExecutionProvider", {"device_type": "CPU"})],
        )
        session.run(None, contrib_feeds)
        events = json.loads(Path(session.end_profiling()).read_text(encoding="utf-8"))
        report["control_without_fallback_disable"] = {
            "session_providers": list(session.get_providers()),
            "node_placement": node_placement(events).counts,
            "unattributed_kernels": node_placement(events).unattributed,
        }
    (out / "probe.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="F ONNX diarization research PoC")
    sub = parser.add_subparsers(dest="command", required=True)
    pipeline = sub.add_parser("pipeline")
    pipeline.add_argument("--out", type=Path, required=True)
    pipeline.add_argument("--threads", type=int, default=4)
    pipeline.add_argument(
        "--cases",
        default="cpu,cpu_split_threads",
        help="cpu,cpu_split_threads,openvino_seg_cpu_emb",
    )
    probe = sub.add_parser("probe")
    probe.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "pipeline":
        report = run_pipeline(args.out, args.threads, args.cases.split(","))
    else:
        report = run_probe(args.out)
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
