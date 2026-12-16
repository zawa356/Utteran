"""Opt-in research probe for pyannote community-1 diarization performance (D3-A).

Measures stage wall time, RTF, accelerator/process memory and output agreement for
explicit CPU/CUDA/XPU devices, segmentation/embedding batch sizes and FP32 versus
FP16/BF16 autocast. It is a development tool only: it never downloads models, never
reads or stores tokens, never changes the product pipeline and only runs on an
explicit ``run --opt-in``. Values that cannot be measured are reported as ``None``
("unknown"); a GPU device is only reported as used when its parameters were verified
on that device. Results contain no paths, transcripts or user identifiers.

Usage (see tools/research/README.md):
    python tools/research/xpu_diarization_probe.py plan --device xpu --segmentation-batch 1,8
    python tools/research/xpu_diarization_probe.py run --opt-in --device xpu \
        --model-dir <community-1 dir> --audio <16 kHz mono PCM16 wav> --output xpu.json
    python tools/research/xpu_diarization_probe.py compare cpu.json xpu.json
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import itertools
import json
import os
import platform
import re
import statistics
import sys
import tempfile
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

SCHEMA = "utteran.research.xpu_diarization_probe/1"
STAGES = ("segmentation", "speaker_counting", "embeddings", "clustering_reconstruct", "annotation")
# Final pyannote 4.0.x hook calls (completed=None) that close each stage, in order.
_BOUNDARIES = ("segmentation", "speaker_counting", "embeddings", "discrete_diarization")
PRECISIONS = ("fp32", "fp16", "bf16")
MAX_BATCH = 64
DEFAULT_MAX_CONFIGS = 12
SHORT_TURN_SECONDS = 0.5
_MIB = 1024 * 1024


class ProbeError(Exception):
    """Invalid probe input; reported without a traceback."""


@dataclass(frozen=True)
class ProbeConfig:
    segmentation_batch: int
    embedding_batch: int
    precision: str
    baseline: bool = False

    @property
    def label(self) -> str:
        tag = " (baseline)" if self.baseline else ""
        return f"seg{self.segmentation_batch}/emb{self.embedding_batch}/{self.precision}{tag}"


@dataclass
class RunRecord:
    kind: str  # cold | warmup | timed
    wall_seconds: float | None = None
    rtf: float | None = None
    stages: dict[str, float | None] = field(default_factory=dict)
    segmentation_chunks: int | None = None
    embedding_batches: int | None = None
    memory: dict[str, int | None] = field(default_factory=dict)
    error: dict[str, str] | None = None


# ---------------------------------------------------------------- configuration


def parse_batches(raw: str | None) -> list[int]:
    if raw is None or not raw.strip():
        return []
    values: list[int] = []
    for part in raw.split(","):
        try:
            value = int(part.strip())
        except ValueError:
            raise ProbeError(f"batch size must be an integer: {part.strip()!r}") from None
        if not 1 <= value <= MAX_BATCH:
            raise ProbeError(f"batch size must be within 1..{MAX_BATCH}: {value}")
        if value not in values:
            values.append(value)
    return values


def parse_precisions(raw: str | None) -> list[str]:
    if raw is None or not raw.strip():
        return []
    values = [part.strip().casefold() for part in raw.split(",") if part.strip()]
    unknown = sorted(set(values) - set(PRECISIONS))
    if unknown:
        raise ProbeError(f"precision must be one of {', '.join(PRECISIONS)}: {unknown}")
    return list(dict.fromkeys(values))


def build_configs(
    default_segmentation: int,
    default_embedding: int,
    segmentation: Sequence[int],
    embedding: Sequence[int],
    precisions: Sequence[str],
    max_configs: int = DEFAULT_MAX_CONFIGS,
) -> list[ProbeConfig]:
    """Baseline (configured batches, FP32) first, then the requested grid without repeats."""
    baseline = ProbeConfig(default_segmentation, default_embedding, "fp32", baseline=True)
    configs = [baseline]
    seen = {(baseline.segmentation_batch, baseline.embedding_batch, baseline.precision)}
    for seg, emb, precision in itertools.product(
        segmentation or [default_segmentation],
        embedding or [default_embedding],
        precisions or ["fp32"],
    ):
        if (seg, emb, precision) not in seen:
            seen.add((seg, emb, precision))
            configs.append(ProbeConfig(seg, emb, precision))
    if len(configs) > max_configs:
        raise ProbeError(
            f"{len(configs)} configurations exceed --max-configs {max_configs}; "
            "narrow the sweep instead of sweeping everything"
        )
    return configs


def parse_device(raw: str) -> str:
    value = raw.strip().casefold()
    if value == "auto":
        raise ProbeError("device must be explicit (cpu, cuda[:N], xpu[:N]); auto is not allowed")
    if value in {"cuda", "xpu"}:
        value += ":0"
    if value != "cpu" and not re.fullmatch(r"(cuda|xpu):\d", value):
        raise ProbeError(f"unsupported device: {raw!r}")
    return value


# ---------------------------------------------------------------- measurement


class StageTimer:
    """pyannote pipeline hook that timestamps each stage's final hook call.

    Progress calls (``completed`` given) only record the effective chunk/batch counts.
    ``sync`` runs before each timestamp so asynchronous accelerator work is included.
    """

    def __init__(self, clock: Callable[[], float], sync: Callable[[], None]) -> None:
        self._clock = clock
        self._sync = sync
        self.start: float | None = None
        self.marks: dict[str, float] = {}
        self.totals: dict[str, int] = {}

    def begin(self) -> None:
        self._sync()
        self.start = self._clock()

    def __call__(
        self,
        step_name: str,
        _artifact: object = None,
        file: Mapping[str, object] | None = None,
        total: int | None = None,
        completed: int | None = None,
    ) -> None:
        del file
        if completed is not None:
            if total is not None:
                self.totals[step_name] = int(total)
            return
        if step_name in _BOUNDARIES and step_name not in self.marks:
            self._sync()
            self.marks[step_name] = self._clock()

    def finish(self) -> dict[str, float | None]:
        self._sync()
        end = self._clock()
        points: list[float | None] = [self.start]
        points += [self.marks.get(name) for name in _BOUNDARIES]
        points.append(end)
        durations: dict[str, float | None] = {}
        for index, stage in enumerate(STAGES):
            begin, stop = points[index], points[index + 1]
            durations[stage] = None if begin is None or stop is None else round(stop - begin, 6)
        durations["total"] = None if self.start is None else round(end - self.start, 6)
        return durations


class Runtime:
    """Device operations used by the matrix runner (replaced by a fake in tests)."""

    device = "cpu"

    def sync(self) -> None:
        return None

    def reset_peak(self) -> None:
        return None

    def memory(self) -> dict[str, int | None]:
        return {}

    def check_precision(self, precision: str) -> None:
        if precision != "fp32":
            raise ProbeError(f"{precision} unsupported by this runtime")

    def precision(self, precision: str) -> contextlib.AbstractContextManager[None]:
        self.check_precision(precision)
        return contextlib.nullcontext()

    def empty_cache(self) -> None:
        return None


class TorchRuntime(Runtime):
    def __init__(
        self, torch: Any, device: str, precision_models: Mapping[str, Any] | None = None
    ) -> None:
        self.torch = torch
        self.precision_models = dict(precision_models or {})
        # Output dtype each autocast model produced before the FP32 upcast (evidence).
        self.autocast_dtypes: dict[str, str] = {}
        self.device = device
        self.kind = device.split(":", 1)[0]
        self.index = int(device.partition(":")[2] or 0)
        self.api = getattr(torch, self.kind, None) if self.kind in {"cuda", "xpu"} else None

    def sync(self) -> None:
        if self.api is not None:
            self.api.synchronize(self.index)

    def reset_peak(self) -> None:
        if self.api is not None and hasattr(self.api, "reset_peak_memory_stats"):
            self.api.reset_peak_memory_stats(self.index)

    def memory(self) -> dict[str, int | None]:
        values: dict[str, int | None] = {}
        for key in (
            "memory_allocated",
            "memory_reserved",
            "max_memory_allocated",
            "max_memory_reserved",
        ):
            function = getattr(self.api, key, None) if self.api is not None else None
            try:
                values[f"device_{key}_bytes"] = (
                    None if function is None else int(function(self.index))
                )
            except Exception:
                values[f"device_{key}_bytes"] = None
        # Shared system memory used by an integrated GPU is not exposed by torch.
        values["device_shared_system_memory_bytes"] = None
        values.update(process_memory())
        return values

    def check_precision(self, precision: str) -> None:
        if precision == "fp32":
            return
        available = getattr(self.torch.amp, "is_autocast_available", None)
        if available is not None and not available(self.kind):
            raise ProbeError(f"autocast unavailable for {self.kind}")
        if self.kind in {"cuda", "xpu"} and precision == "bf16":
            supported = getattr(self.api, "is_bf16_supported", None)
            if supported is not None and not supported():
                raise ProbeError(f"bf16 unsupported by this {self.kind} device")

    @contextlib.contextmanager
    def precision(self, precision: str) -> Iterator[None]:
        """Autocast only the selected learned models' forward; outputs return as FP32.

        pyannote converts model outputs with ``.numpy()``, which rejects BF16, and the
        clustering stays FP32/NumPy, so only the network math changes precision. The
        instance-level ``forward`` override is removed afterwards (experiment-only).
        """
        if precision == "fp32":
            yield
            return
        self.check_precision(precision)
        dtype = {"fp16": self.torch.float16, "bf16": self.torch.bfloat16}[precision]
        torch, kind = self.torch, self.kind

        def upcast(value: Any) -> Any:
            if isinstance(value, tuple):
                return tuple(upcast(item) for item in value)
            if isinstance(value, torch.Tensor) and value.is_floating_point():
                return value.float()
            return value

        def wrap(name: str, original: Callable[..., Any]) -> Callable[..., Any]:
            def forward(*args: Any, **kwargs: Any) -> Any:
                with torch.autocast(device_type=kind, dtype=dtype):
                    output = original(*args, **kwargs)
                first = output[0] if isinstance(output, tuple) else output
                if hasattr(first, "dtype"):
                    self.autocast_dtypes[name] = str(first.dtype).removeprefix("torch.")
                return upcast(output)

            return forward

        for name, model in self.precision_models.items():
            model.forward = wrap(name, model.forward)
        try:
            yield
        finally:
            for model in self.precision_models.values():
                with contextlib.suppress(AttributeError):
                    del model.forward

    def empty_cache(self) -> None:
        if self.api is not None:
            with contextlib.suppress(Exception):
                self.api.empty_cache()


def process_memory() -> dict[str, int | None]:
    """Current and peak process memory where the OS exposes it; otherwise unknown."""
    result: dict[str, int | None] = {"process_rss_bytes": None, "process_peak_rss_bytes": None}
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            class Counters(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            counters = Counters()
            counters.cb = ctypes.sizeof(Counters)
            windll = ctypes.windll  # type: ignore[attr-defined]
            process = windll.kernel32.GetCurrentProcess()
            if windll.psapi.GetProcessMemoryInfo(process, ctypes.byref(counters), counters.cb):
                result["process_rss_bytes"] = int(counters.WorkingSetSize)
                result["process_peak_rss_bytes"] = int(counters.PeakWorkingSetSize)
        else:
            import resource

            peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            result["process_peak_rss_bytes"] = int(
                peak if sys.platform == "darwin" else peak * 1024
            )
            statm = Path("/proc/self/statm")
            if statm.is_file():
                pages = int(statm.read_text().split()[1])
                result["process_rss_bytes"] = pages * os.sysconf("SC_PAGE_SIZE")
    except Exception:
        pass
    return result


def sanitize_error(error: BaseException, secrets: Sequence[str] = ()) -> dict[str, str]:
    """Exception class plus a short message with known local paths removed."""
    message = str(error).splitlines()[0] if str(error) else ""
    for secret in secrets:
        if secret:
            message = message.replace(secret, "<path>")
    message = re.sub(r"[A-Za-z]:[\\/][^\s'\"]*|[^\s'\"]*[\\/][^\s'\"]+", "<path>", message)
    return {"type": type(error).__name__, "message": message[:200]}


# ---------------------------------------------------------------- quality


Turn = tuple[float, float, str]


def turn_statistics(turns: Sequence[Turn]) -> dict[str, Any]:
    return {
        "turn_count": len(turns),
        "speaker_count": len({speaker for _, _, speaker in turns}),
        "short_turn_count": sum(end - start < SHORT_TURN_SECONDS for start, end, _ in turns),
        "speech_seconds": round(sum(end - start for start, end, _ in turns), 3),
    }


def read_rttm(path: Path) -> list[Turn]:
    turns: list[Turn] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        fields = line.split()
        if len(fields) >= 8 and fields[0] == "SPEAKER":
            start, duration = float(fields[3]), float(fields[4])
            turns.append((start, start + duration, fields[7]))
    if not turns:
        raise ProbeError("reference RTTM contains no SPEAKER lines")
    return turns


def pyannote_der(reference: Sequence[Turn], hypothesis: Sequence[Turn]) -> float | None:
    """DER (collar 0, overlap scored) with pyannote.metrics; None when unavailable."""
    try:
        from pyannote.core import Annotation, Segment
        from pyannote.metrics.diarization import DiarizationErrorRate
    except Exception:
        return None

    def annotation(turns: Sequence[Turn]) -> Any:
        result = Annotation()
        for index, (start, end, speaker) in enumerate(turns):
            result[Segment(start, end), index] = speaker
        return result

    metric = DiarizationErrorRate(collar=0.0, skip_overlap=False)
    return round(float(metric(annotation(reference), annotation(hypothesis))), 6)


# ---------------------------------------------------------------- matrix runner


def _annotation_turns(annotation: Any) -> list[Turn]:
    return [
        (round(float(segment.start), 3), round(float(segment.end), 3), str(speaker))
        for segment, _, speaker in annotation.itertracks(yield_label=True)
    ]


def _median(values: Sequence[float | None]) -> float | None:
    known = [value for value in values if value is not None]
    return round(statistics.median(known), 6) if known else None


def run_matrix(
    pipeline: Any,
    audio: Mapping[str, Any],
    audio_seconds: float,
    configs: Sequence[ProbeConfig],
    runtime: Runtime,
    *,
    warmup: int,
    repeat: int,
    der: Callable[[Sequence[Turn], Sequence[Turn]], float | None] = pyannote_der,
    reference: Sequence[Turn] | None = None,
    secrets: Sequence[str] = (),
    clock: Callable[[], float] = time.perf_counter,
    dtype_probe: Callable[[], dict[str, str | None]] | None = None,
    log: Callable[[str], None] = lambda _message: None,
    results: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Run every configuration; failures are recorded and the sweep continues.

    Entries are appended to ``results`` as they finish so an interrupt keeps them.
    """
    results = [] if results is None else results
    baseline_turns: list[Turn] | None = None
    cold_done = False
    for config in configs:
        log(f"config {config.label}")
        entry: dict[str, Any] = {"config": asdict(config), "status": "ok", "runs": []}
        try:
            pipeline.segmentation_batch_size = config.segmentation_batch
            pipeline.embedding_batch_size = config.embedding_batch
            entry["effective"] = {
                "segmentation_batch": int(pipeline.segmentation_batch_size),
                "embedding_batch": int(pipeline.embedding_batch_size),
            }
            runtime.check_precision(config.precision)
        except ProbeError as exc:
            entry.update(status="unsupported", reason=str(exc))
            results.append(entry)
            continue
        except Exception as exc:
            entry.update(status="failed", error=sanitize_error(exc, secrets))
            results.append(entry)
            continue
        # The first inference after load is "cold"; it is reported but never in medians.
        kinds = ([] if cold_done else ["cold"]) + ["warmup"] * warmup + ["timed"] * repeat
        first_output: list[Turn] | None = None
        first_exclusive: list[Turn] | None = None
        repeat_identical = True
        for kind in kinds:
            record = RunRecord(kind=kind)
            timer = StageTimer(clock, runtime.sync)
            try:
                runtime.reset_peak()
                with runtime.precision(config.precision):
                    timer.begin()
                    output = pipeline(dict(audio), hook=timer)
                    record.stages = timer.finish()
                turns = _annotation_turns(output.speaker_diarization)
                exclusive = _annotation_turns(output.exclusive_speaker_diarization)
            except Exception as exc:
                record.error = sanitize_error(exc, secrets)
                record.memory = runtime.memory()
                entry["runs"].append(asdict(record))
                entry.update(status="failed", error=record.error)
                runtime.empty_cache()
                break
            record.memory = runtime.memory()
            record.wall_seconds = record.stages.pop("total")
            if record.wall_seconds is not None and audio_seconds > 0:
                record.rtf = round(record.wall_seconds / audio_seconds, 6)
            record.segmentation_chunks = timer.totals.get("segmentation")
            record.embedding_batches = timer.totals.get("embeddings")
            entry["runs"].append(asdict(record))
            if first_output is None:
                first_output = turns
                first_exclusive = exclusive
                if dtype_probe is not None:
                    entry["observed_output_dtype"] = dtype_probe()
            elif turns != first_output:
                repeat_identical = False
            if kind == "cold":
                cold_done = True
        if first_output is not None and first_exclusive is not None:
            if baseline_turns is None and config.baseline:
                baseline_turns = first_output
            quality: dict[str, Any] = {
                "regular": turn_statistics(first_output),
                "exclusive": turn_statistics(first_exclusive),
                "repeats_identical": repeat_identical,
            }
            try:
                if baseline_turns is not None and not config.baseline:
                    quality["der_vs_baseline"] = der(baseline_turns, first_output)
                    quality["identical_to_baseline"] = first_output == baseline_turns
                if reference is not None:
                    quality["der_vs_reference"] = der(reference, first_output)
            except Exception as exc:
                quality["error"] = sanitize_error(exc, secrets)
            entry["quality"] = quality
        timed = [run for run in entry["runs"] if run["kind"] == "timed" and not run["error"]]
        entry["summary"] = {
            "timed_runs": len(timed),
            "median_wall_seconds": _median([run["wall_seconds"] for run in timed]),
            "median_rtf": _median([run["rtf"] for run in timed]),
            "median_stage_seconds": {
                stage: _median([run["stages"].get(stage) for run in timed]) for stage in STAGES
            },
            "max_device_peak_allocated_bytes": max(
                (
                    run["memory"].get("device_max_memory_allocated_bytes") or 0
                    for run in entry["runs"]
                ),
                default=None,
            )
            or None,
        }
        results.append(entry)
    return results


# ---------------------------------------------------------------- real/synthetic loading


def _set_offline_environment() -> None:
    for key in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_HUB_DISABLE_TELEMETRY"):
        os.environ[key] = "1"


def _check_device(torch: Any, device: str) -> None:
    kind = device.split(":", 1)[0]
    if kind == "cpu":
        return
    index = int(device.partition(":")[2])
    api = getattr(torch, kind, None)
    if api is None or not api.is_available() or index >= api.device_count():
        raise ProbeError(f"{device} is not available in this torch build")
    probe = torch.ones(1, device=device)
    api.synchronize(index)
    del probe


def _verify_on_device(pipeline: Any, torch: Any, device: str) -> None:
    # Same evidence as the product's verify_pipeline_device parameter check.
    target = torch.device(device)
    for model in (pipeline._segmentation.model, pipeline._embedding.model_):
        tensors = (*model.parameters(), *model.buffers())
        if not tensors or any(tensor.device != target for tensor in tensors):
            raise ProbeError(f"pipeline components were not verified on {device}")


def _dtype_probe(pipeline: Any, runtime: TorchRuntime) -> Callable[[], dict[str, str | None]]:
    """Record the output dtype each learned model actually produced (autocast evidence)."""
    seen: dict[str, str | None] = {"segmentation": None, "embedding": None}

    def watcher(name: str) -> Callable[..., None]:
        def hook(_module: Any, _inputs: Any, output: Any) -> None:
            tensor = output[0] if isinstance(output, tuple) else output
            dtype = getattr(tensor, "dtype", None)
            if dtype is not None:
                seen[name] = str(dtype).removeprefix("torch.")

        return hook

    pipeline._segmentation.model.register_forward_hook(watcher("segmentation"))
    pipeline._embedding.model_.register_forward_hook(watcher("embedding"))

    def snapshot() -> dict[str, str | None]:
        current = {**seen, **runtime.autocast_dtypes}
        seen.update(segmentation=None, embedding=None)
        runtime.autocast_dtypes.clear()
        return current

    return snapshot


def _synthetic_pipeline(work: Path, torch: Any) -> Any:
    """Untrained community-1-shaped pipeline (no files read, nothing downloaded).

    Timing/memory/argument handling only: its diarization output is meaningless.
    """
    import numpy as np
    from pyannote.audio.core.plda import PLDA
    from pyannote.audio.core.task import Problem, Resolution, Specifications
    from pyannote.audio.models.embedding import WeSpeakerResNet34
    from pyannote.audio.models.segmentation import PyanNet
    from pyannote.audio.pipelines import SpeakerDiarization

    segmentation = PyanNet(sample_rate=16_000)
    segmentation.specifications = Specifications(
        problem=Problem.MONO_LABEL_CLASSIFICATION,
        resolution=Resolution.FRAME,
        duration=10.0,
        classes=["speaker#1", "speaker#2", "speaker#3"],
        powerset_max_classes=2,
        permutation_invariant=True,
    )
    segmentation.build()
    with torch.no_grad():
        # Suppress the powerset "no speaker" class so the untrained model yields speech
        # and the embedding/clustering stages are exercised.
        segmentation.classifier.bias[0] = -4.0
    embedding = WeSpeakerResNet34(sample_rate=16_000)
    generator = np.random.default_rng(0)
    dimension, lda = 256, 128
    np.savez(
        work / "xvec_transform.npz",
        mean1=generator.normal(size=dimension),
        mean2=generator.normal(size=lda),
        lda=generator.normal(size=(dimension, lda)),
    )
    np.savez(
        work / "plda.npz",
        mu=generator.normal(size=lda),
        tr=np.eye(lda) + 0.01 * generator.normal(size=(lda, lda)),
        psi=np.abs(generator.normal(size=lda)) + 0.1,
    )
    pipeline = SpeakerDiarization(
        segmentation=segmentation,
        embedding=embedding,
        plda=PLDA(work / "xvec_transform.npz", work / "plda.npz"),
        clustering="VBxClustering",
    )
    pipeline.instantiate(
        {
            "segmentation": {"min_duration_off": 0.0},
            "clustering": {"threshold": 0.6, "Fa": 0.07, "Fb": 0.8},
        }
    )
    return pipeline


def _synthetic_audio(seconds: float, torch: Any) -> dict[str, Any]:
    generator = torch.Generator().manual_seed(0)
    samples = 0.1 * torch.randn(1, int(seconds * 16_000), generator=generator)
    return {"waveform": samples, "sample_rate": 16_000}


def _audio_identity(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()[:16]


def _versions() -> dict[str, str | None]:
    import importlib.metadata

    versions: dict[str, str | None] = {}
    for name in ("torch", "torchaudio", "pyannote.audio"):
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            versions[name] = None
    return versions


def _device_name(torch: Any, device: str) -> str | None:
    kind = device.split(":", 1)[0]
    if kind == "cpu":
        return platform.processor() or None
    with contextlib.suppress(Exception):
        return str(getattr(torch, kind).get_device_name(int(device.partition(":")[2])))
    return None


def command_run(args: argparse.Namespace) -> int:
    if not args.opt_in:
        raise ProbeError("run requires --opt-in (local, offline, explicitly requested)")
    device = parse_device(args.device)
    if args.output.exists() or not args.output.parent.is_dir():
        raise ProbeError("output must be a new file in an existing directory")
    if args.synthetic_audio_seconds is not None and not 0 < args.synthetic_audio_seconds <= 3600:
        raise ProbeError("--synthetic-audio-seconds must be within (0, 3600]")
    if args.synthetic_models == (args.model_dir is not None):
        raise ProbeError("give exactly one of --model-dir or --synthetic-models")
    if (args.audio is None) == (args.synthetic_audio_seconds is None):
        raise ProbeError("give exactly one of --audio or --synthetic-audio-seconds")
    secrets = [
        form
        for path in (args.model_dir, args.audio, args.reference_rttm, args.output)
        if path
        for form in (str(path), str(path.resolve()), path.name)
    ]
    try:
        reference = read_rttm(args.reference_rttm) if args.reference_rttm else None
    except (OSError, ValueError, UnicodeError) as exc:
        raise ProbeError(f"reference RTTM unreadable ({type(exc).__name__})") from None

    _set_offline_environment()
    import torch

    _check_device(torch, device)
    report: dict[str, Any] = {
        "schema": SCHEMA,
        "status": "running",
        "synthetic_models": bool(args.synthetic_models),
        "device": device,
        "device_name": _device_name(torch, device),
        "python": platform.python_version(),
        "platform": platform.system(),
        "versions": _versions(),
        "results": [],
    }
    with tempfile.TemporaryDirectory(prefix="utteran-probe-") as temporary:
        load_start = time.perf_counter()
        if args.synthetic_models:
            pipeline = _synthetic_pipeline(Path(temporary), torch)
            report["model"] = "synthetic-untrained (output meaningless)"
        else:
            if not args.model_dir.is_absolute() or not args.model_dir.is_dir():
                raise ProbeError("--model-dir must be an absolute managed community-1 directory")
            from utteran.diarization.community import MODEL, REVISION, load_pipeline

            pipeline = load_pipeline(args.model_dir)
            report["model"] = f"{MODEL}@{REVISION}"
        pipeline.to(torch.device(device))
        learned = {
            "segmentation": pipeline._segmentation.model,
            "embedding": pipeline._embedding.model_,
        }
        scope = args.precision_scope
        runtime = TorchRuntime(
            torch,
            device,
            {name: model for name, model in learned.items() if scope in {name, "both"}},
        )
        report["precision_scope"] = scope
        runtime.sync()
        report["load_seconds"] = round(time.perf_counter() - load_start, 6)
        _verify_on_device(pipeline, torch, device)
        report["device_verified"] = True

        if args.audio is not None:
            from utteran.diarization.pyannote import _load_pcm_waveform

            try:
                audio = _load_pcm_waveform(args.audio)
            except Exception as exc:
                raise ProbeError(f"audio unreadable ({type(exc).__name__})") from None
            report["audio_sha256_prefix"] = _audio_identity(args.audio)
        else:
            audio = _synthetic_audio(args.synthetic_audio_seconds, torch)
            report["audio_sha256_prefix"] = None
        audio_seconds = audio["waveform"].shape[-1] / audio["sample_rate"]
        report["audio_seconds"] = round(audio_seconds, 3)
        configs = build_configs(
            int(pipeline.segmentation_batch_size),
            int(pipeline.embedding_batch_size),
            parse_batches(args.segmentation_batch),
            parse_batches(args.embedding_batch),
            parse_precisions(args.precision),
            args.max_configs,
        )
        try:
            run_matrix(
                pipeline,
                audio,
                audio_seconds,
                configs,
                runtime,
                warmup=args.warmup,
                repeat=args.repeat,
                reference=reference,
                secrets=secrets,
                dtype_probe=_dtype_probe(pipeline, runtime),
                log=lambda message: print(message, file=sys.stderr, flush=True),
                results=report["results"],
            )
            report["status"] = "completed"
        except KeyboardInterrupt:
            report["status"] = "interrupted"
            raise
        finally:
            # Device evidence: verified parameters plus nonzero accelerator allocation.
            # None means unknown (CPU, or the allocator exposes no statistics).
            peaks = [
                run["memory"].get("device_max_memory_allocated_bytes")
                for entry in report["results"]
                for run in entry["runs"]
            ]
            known = [peak for peak in peaks if peak is not None]
            report["device_allocation_observed"] = (
                None if runtime.kind == "cpu" or not known else any(peak > 0 for peak in known)
            )
            args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(render_table([report]))
    return 0 if all(entry["status"] == "ok" for entry in report["results"]) else 1


# ---------------------------------------------------------------- reporting


def _fmt(value: Any, scale: float = 1.0, digits: int = 3) -> str:
    if value is None:
        return "unknown"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (int, float)):
        return f"{value / scale:.{digits}f}"
    return str(value)


def render_table(reports: Sequence[Mapping[str, Any]]) -> str:
    header = (
        "device", "config", "status", "wall_s", "rtf", "seg_s", "emb_s", "clust_s",
        "peak_MiB", "der_vs_base", "speakers",
    )  # fmt: skip
    rows = [header]
    for report in reports:
        device = str(report.get("device"))
        if report.get("synthetic_models"):
            device += "*"
        for entry in report.get("results", []):
            config = ProbeConfig(**entry["config"])
            summary = entry.get("summary") or {}
            stages = summary.get("median_stage_seconds") or {}
            quality = entry.get("quality") or {}
            rows.append(
                (
                    device,
                    config.label,
                    entry.get("status", "?"),
                    _fmt(summary.get("median_wall_seconds")),
                    _fmt(summary.get("median_rtf")),
                    _fmt(stages.get("segmentation")),
                    _fmt(stages.get("embeddings")),
                    _fmt(stages.get("clustering_reconstruct")),
                    _fmt(summary.get("max_device_peak_allocated_bytes"), _MIB, 1),
                    "-" if config.baseline else _fmt(quality.get("der_vs_baseline"), digits=4),
                    _fmt((quality.get("regular") or {}).get("speaker_count"), digits=0),
                )
            )
    widths = [max(len(row[column]) for row in rows) for column in range(len(header))]
    lines = [
        "  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True))
        for row in rows
    ]
    if any(report.get("synthetic_models") for report in reports):
        lines.append("* synthetic untrained models: timing only, quality meaningless")
    return "\n".join(lines)


def command_plan(args: argparse.Namespace) -> int:
    device = parse_device(args.device)
    configs = build_configs(
        args.default_segmentation_batch,
        args.default_embedding_batch,
        parse_batches(args.segmentation_batch),
        parse_batches(args.embedding_batch),
        parse_precisions(args.precision),
        args.max_configs,
    )
    print(f"device {device}; baseline batches are read from the model config at run time")
    for config in configs:
        print(f"  {config.label}")
    print(f"{len(configs)} configurations x ({args.warmup} warmup + {args.repeat} timed) runs")
    return 0


def command_compare(args: argparse.Namespace) -> int:
    reports = []
    for path in args.reports:
        report = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(report, dict) or report.get("schema") != SCHEMA:
            raise ProbeError(f"not a probe report: {path.name}")
        reports.append(report)
    print(render_table(reports))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)

    def sweep_options(command: argparse.ArgumentParser) -> None:
        command.add_argument("--device", required=True, help="cpu, cuda[:N] or xpu[:N]")
        command.add_argument("--segmentation-batch", help="e.g. 1,4,8,16,32")
        command.add_argument("--embedding-batch", help="e.g. 1,4,8,16,32")
        command.add_argument("--precision", help="subset of fp32,fp16,bf16 (autocast)")
        command.add_argument(
            "--precision-scope",
            choices=("both", "segmentation", "embedding"),
            default="both",
            help="learned models that run under FP16/BF16 autocast",
        )
        command.add_argument("--max-configs", type=int, default=DEFAULT_MAX_CONFIGS)
        command.add_argument("--warmup", type=int, default=1)
        command.add_argument("--repeat", type=int, default=3)

    plan = commands.add_parser("plan", help="list configurations without loading anything")
    sweep_options(plan)
    plan.add_argument("--default-segmentation-batch", type=int, default=1)
    plan.add_argument("--default-embedding-batch", type=int, default=1)
    plan.set_defaults(handler=command_plan)

    run = commands.add_parser("run", help="measure (requires --opt-in)")
    sweep_options(run)
    run.add_argument("--opt-in", action="store_true", help="confirm a local offline run")
    run.add_argument("--model-dir", type=Path, help="managed community-1 directory (absolute)")
    run.add_argument("--synthetic-models", action="store_true", help="untrained, timing only")
    run.add_argument("--audio", type=Path, help="16 kHz mono PCM16 WAV (non-confidential)")
    run.add_argument("--synthetic-audio-seconds", type=float)
    run.add_argument("--reference-rttm", type=Path, help="optional ground truth for DER")
    run.add_argument("--output", type=Path, required=True, help="new JSON result file")
    run.set_defaults(handler=command_run)

    compare = commands.add_parser("compare", help="tabulate result JSON files")
    compare.add_argument("reports", type=Path, nargs="+")
    compare.set_defaults(handler=command_compare)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    for name in ("warmup", "repeat", "max_configs"):
        value = getattr(args, name, None)
        if value is not None and not 0 <= value <= 50:
            print(f"error: --{name.replace('_', '-')} must be within 0..50", file=sys.stderr)
            return 2
    if getattr(args, "repeat", 1) == 0:
        print("error: --repeat must be at least 1", file=sys.stderr)
        return 2
    try:
        return int(args.handler(args))
    except ProbeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
