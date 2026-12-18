"""Self-generated, deterministic tiny ONNX graphs for the F research adapter.

No weights are downloaded or learned: every constant is computed here from fixed formulas, so
the graphs can be rebuilt byte-for-byte and carry no third-party licence or gating condition.
They exist to exercise the adapter's contracts (shapes, dtypes, windowing, powerset decoding,
embedding, clustering, EP placement) with real ONNX Runtime CPU execution. They are **not**
diarization models; nothing measured with them says anything about real speech quality.

* :func:`segmentation_graph` — frame energy threshold mapped to the pyannote-style 7-class
  powerset output (it only ever emits "silence" or "local speaker 0"; it cannot see overlap).
* :func:`embedding_graph` — mean log power spectrum (Hann window, fixed DFT basis) with the
  per-utterance mean removed, i.e. a gain-invariant spectral-envelope vector.
* :func:`contrib_op_graph` — one standard op plus one ``com.microsoft`` contrib op, used to test
  that model validation refuses non-standard ops and that EP fallback disabling is honoured.
* :func:`broken_graph` — wrong class count or non-finite output, for refusal tests.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import numpy as np

OPSET = 17
SAMPLE_RATE = 16_000
SEG_WINDOW = 32_000  # 2.0 s
SEG_STEP = 8_000  # 0.5 s
SEG_FRAMES = 100  # 20 ms frames
SEG_FRAME = SEG_WINDOW // SEG_FRAMES
EMB_FRAME = 256  # 16 ms analysis frames, no overlap
EMB_BINS = 64  # DFT bins 1..64 -> 62.5 Hz .. 4 kHz


def _onnx() -> Any:
    import onnx  # type: ignore[import-not-found]

    return onnx


def _save(model: Any, path: Path) -> str:
    onnx = _onnx()
    onnx.checker.check_model(model)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = model.SerializeToString()
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def _const(name: str, value: np.ndarray) -> Any:
    from onnx import numpy_helper

    return numpy_helper.from_array(value, name)


def _model(graph: Any, domains: tuple[tuple[str, int], ...] = (("", OPSET),)) -> Any:
    onnx = _onnx()
    helper = onnx.helper
    model = helper.make_model(
        graph,
        opset_imports=[helper.make_opsetid(domain, version) for domain, version in domains],
        producer_name="utteran-research-synthetic",
        producer_version="1",
    )
    model.ir_version = 8
    return model


def segmentation_graph(path: Path, threshold_rms: float = 0.012, scale: float = 4.0) -> str:
    """Write the synthetic segmentation model; returns its sha256.

    Input ``waveform`` float32 [1, 1, 32000]; output ``powerset`` float32 [1, 100, 7] logits
    over pyannote's powerset classes ({}, {0}, {1}, {2}, {0,1}, {0,2}, {1,2}).
    """
    onnx = _onnx()
    helper, tp = onnx.helper, onnx.TensorProto
    log_thr = float(np.log(threshold_rms**2))
    nodes = [
        helper.make_node("Reshape", ["waveform", "frame_shape"], ["frames"]),
        helper.make_node("Mul", ["frames", "frames"], ["squared"]),
        helper.make_node("ReduceMean", ["squared"], ["energy"], axes=[2], keepdims=1),
        helper.make_node("Add", ["energy", "eps"], ["energy_eps"]),
        helper.make_node("Log", ["energy_eps"], ["log_energy"]),
        helper.make_node("Sub", ["log_energy", "log_thr"], ["centred"]),
        helper.make_node("Mul", ["centred", "half_scale"], ["speech"]),
        helper.make_node("Neg", ["speech"], ["silence"]),
        helper.make_node("Expand", ["floor", "rest_shape"], ["rest"]),
        helper.make_node("Concat", ["silence", "speech", "rest"], ["powerset"], axis=2),
    ]
    initializers = [
        _const("frame_shape", np.array([1, SEG_FRAMES, SEG_FRAME], dtype=np.int64)),
        _const("eps", np.array(1e-10, dtype=np.float32)),
        _const("log_thr", np.array(log_thr, dtype=np.float32)),
        _const("half_scale", np.array(scale / 2, dtype=np.float32)),
        _const("floor", np.array(-10.0, dtype=np.float32)),
        _const("rest_shape", np.array([1, SEG_FRAMES, 5], dtype=np.int64)),
    ]
    graph = helper.make_graph(
        nodes,
        "synthetic_energy_segmentation",
        [helper.make_tensor_value_info("waveform", tp.FLOAT, [1, 1, SEG_WINDOW])],
        [helper.make_tensor_value_info("powerset", tp.FLOAT, [1, SEG_FRAMES, 7])],
        initializers,
    )
    return _save(_model(graph), path)


def embedding_graph(path: Path) -> str:
    """Write the synthetic embedding model; returns its sha256.

    Input ``waveform`` float32 [1, N] with N a multiple of 256; output ``embedding`` [1, 64].
    """
    onnx = _onnx()
    helper, tp = onnx.helper, onnx.TensorProto
    n = np.arange(EMB_FRAME)
    k = np.arange(1, EMB_BINS + 1)
    angle = 2 * np.pi * np.outer(n, k) / EMB_FRAME
    hann = (0.5 - 0.5 * np.cos(2 * np.pi * n / EMB_FRAME)).astype(np.float32)
    nodes = [
        helper.make_node("Reshape", ["waveform", "frame_shape"], ["frames"]),
        helper.make_node("Mul", ["frames", "hann"], ["windowed"]),
        helper.make_node("MatMul", ["windowed", "cos_basis"], ["re"]),
        helper.make_node("MatMul", ["windowed", "sin_basis"], ["im"]),
        helper.make_node("Mul", ["re", "re"], ["re2"]),
        helper.make_node("Mul", ["im", "im"], ["im2"]),
        helper.make_node("Add", ["re2", "im2"], ["power"]),
        helper.make_node("Add", ["power", "eps"], ["power_eps"]),
        helper.make_node("Log", ["power_eps"], ["log_power"]),
        helper.make_node("ReduceMean", ["log_power"], ["spectrum"], axes=[0], keepdims=1),
        helper.make_node("ReduceMean", ["spectrum"], ["level"], axes=[1], keepdims=1),
        helper.make_node("Sub", ["spectrum", "level"], ["embedding"]),
    ]
    initializers = [
        _const("frame_shape", np.array([-1, EMB_FRAME], dtype=np.int64)),
        _const("hann", hann),
        _const("cos_basis", np.cos(angle).astype(np.float32)),
        _const("sin_basis", np.sin(angle).astype(np.float32)),
        _const("eps", np.array(1e-8, dtype=np.float32)),
    ]
    graph = helper.make_graph(
        nodes,
        "synthetic_spectral_embedding",
        [helper.make_tensor_value_info("waveform", tp.FLOAT, [1, "samples"])],
        [helper.make_tensor_value_info("embedding", tp.FLOAT, [1, EMB_BINS])],
        initializers,
    )
    return _save(_model(graph), path)


def contrib_op_graph(path: Path) -> str:
    """``y = Relu(x)`` (standard) and ``h = com.microsoft.MurmurHash3(Cast(x))`` (contrib)."""
    onnx = _onnx()
    helper, tp = onnx.helper, onnx.TensorProto
    nodes = [
        helper.make_node("Relu", ["x"], ["y"]),
        helper.make_node("Cast", ["x"], ["xi"], to=tp.INT32),
        helper.make_node("MurmurHash3", ["xi"], ["h"], domain="com.microsoft", seed=0),
    ]
    graph = helper.make_graph(
        nodes,
        "synthetic_contrib_op",
        [helper.make_tensor_value_info("x", tp.FLOAT, [1, 4])],
        [
            helper.make_tensor_value_info("y", tp.FLOAT, [1, 4]),
            helper.make_tensor_value_info("h", tp.UINT32, [1, 4]),
        ],
    )
    model = _model(graph, (("", OPSET), ("com.microsoft", 1)))
    path.parent.mkdir(parents=True, exist_ok=True)
    data = model.SerializeToString()  # the checker does not know contrib ops; skip it here
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def broken_graph(path: Path, kind: str) -> str:
    """``kind='classes6'``: segmentation output [1,100,6]; ``'nonfinite'``: output is +inf."""
    onnx = _onnx()
    helper, tp = onnx.helper, onnx.TensorProto
    classes = 6 if kind == "classes6" else 7
    fill = np.inf if kind == "nonfinite" else 0.0
    nodes = [
        helper.make_node("Reshape", ["waveform", "frame_shape"], ["frames"]),
        helper.make_node("ReduceMean", ["frames"], ["energy"], axes=[2], keepdims=1),
        helper.make_node("Mul", ["energy", "zero"], ["zeros"]),
        helper.make_node("Add", ["zeros", "fill"], ["filled"]),
        helper.make_node("Expand", ["filled", "out_shape"], ["powerset"]),
    ]
    initializers = [
        _const("frame_shape", np.array([1, SEG_FRAMES, SEG_FRAME], dtype=np.int64)),
        _const("zero", np.array(0.0, dtype=np.float32)),
        _const("fill", np.array(fill, dtype=np.float32)),
        _const("out_shape", np.array([1, SEG_FRAMES, classes], dtype=np.int64)),
    ]
    graph = helper.make_graph(
        nodes,
        f"synthetic_broken_{kind}",
        [helper.make_tensor_value_info("waveform", tp.FLOAT, [1, 1, SEG_WINDOW])],
        [helper.make_tensor_value_info("powerset", tp.FLOAT, [1, SEG_FRAMES, classes])],
        initializers,
    )
    return _save(_model(graph), path)
