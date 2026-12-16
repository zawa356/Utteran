"""Check that the diarization ONNX models load and agree across runtimes available here.

CPU-only evidence: ONNX Runtime CPU EP vs OpenVINO CPU plugin on identical random input.
It shows operator/shape compatibility of the exported graphs, not GPU support; GPU EPs
(CUDA, DirectML/WinML, OpenVINO GPU, MIGraphX) are reported as NOT_RUN here.

    uv run --frozen --with onnxruntime==1.32.0 --with openvino==2026.5.1 python -m \
        tools.research.crossvendor_diarization.check_runtimes --models <dir>
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any

import numpy as np

SEGMENTATION = "sherpa-onnx-pyannote-segmentation-3-0"
EMBEDDING = "3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx"


def _inputs(session: Any) -> dict[str, Any]:
    rng = np.random.default_rng(0)
    feeds: dict[str, Any] = {}
    for item in session.get_inputs():
        if item.name == "x" and len(item.shape) == 3 and item.shape[-1] == 80:
            shape = [1, 300, 80]  # 3 s of fbank frames for the embedding model
        else:
            shape = [1, 1, 160_000]  # one 10 s segmentation window
        feeds[item.name] = rng.standard_normal(shape).astype(np.float32) * 0.1
    return feeds


def check(model: Path) -> dict[str, Any]:
    import onnxruntime as ort
    import openvino as ov

    session = ort.InferenceSession(str(model), providers=["CPUExecutionProvider"])
    feeds = _inputs(session)
    start = time.perf_counter()
    reference = session.run(None, feeds)[0]
    ort_ms = (time.perf_counter() - start) * 1000
    core = ov.Core()
    compiled = core.compile_model(core.read_model(str(model)), "CPU")
    start = time.perf_counter()
    candidate = compiled(list(feeds.values()))[compiled.output(0)]
    ov_ms = (time.perf_counter() - start) * 1000
    return {
        "model": model.name,
        "inputs": {i.name: i.shape for i in session.get_inputs()},
        "output_shape": list(reference.shape),
        "max_abs_diff_ort_vs_openvino_cpu": float(np.max(np.abs(reference - candidate))),
        # For the powerset segmentation output the decision is the per-frame argmax.
        "argmax_agreement": float(np.mean(reference.argmax(-1) == candidate.argmax(-1)))
        if reference.ndim == 3
        else None,
        "cosine_ort_vs_openvino": None
        if reference.ndim == 3
        else float(
            np.sum(reference * candidate) / (np.linalg.norm(reference) * np.linalg.norm(candidate))
        ),
        "ort_cpu_ms": round(ort_ms, 1),
        "openvino_cpu_ms": round(ov_ms, 1),
        "ort_available_providers": ort.get_available_providers(),
        "openvino_devices": core.available_devices,
        "non_standard_ops": _non_standard_ops(model),
    }


def _non_standard_ops(model: Path) -> dict[str, int] | str:
    """Ops outside ai.onnx: contrib ops can force CPU fallback on non-CPU EPs."""
    try:
        import onnx  # type: ignore[import-not-found]
    except ImportError:
        return "onnx package not installed"
    counts: dict[str, int] = {}
    for node in onnx.load(str(model)).graph.node:
        if node.domain not in {"", "ai.onnx"}:
            key = f"{node.domain}:{node.op_type}"
            counts[key] = counts.get(key, 0) + 1
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description="ORT vs OpenVINO CPU parity check")
    parser.add_argument("--models", type=Path, required=True)
    args = parser.parse_args()
    report = [
        check(args.models / SEGMENTATION / "model.onnx"),
        check(args.models / SEGMENTATION / "model.int8.onnx"),
        check(args.models / EMBEDDING),
    ]
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
