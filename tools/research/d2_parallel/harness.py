"""D2 research harness: the two inference stages of one job, sequential or in parallel.

Research only (#98/#112). The parent fixes one normalized 16 kHz mono WAV and its SHA-256,
issues one existing D1-A ``StageRequest`` per stage (ASR, diarization) against that same
audio/digest and runs each through the existing ``launcher.run_stage`` with an explicit
interpreter, ``synthetic=True`` and its own child work root. Nothing here changes the D1-A
contract, the product pipeline, CLI, GUI or B3; parallel mode exists only when a caller
asks for it explicitly (``mode="parallel"``).

Failure handling (fail closed):
- Every stage has its own cancel token. A job-level cancel, or any stage that ends in
  anything but a validated result, cancels every other stage; the parent then waits for
  every stage call to return. ``run_stage`` itself stops and proves the stage tree gone
  (or raises ``ChildExitUnconfirmedError``); cancelling a thread is never taken as
  stopping a process.
- After all stage calls returned, the parent also looks for any process still running in
  the stage work roots (Linux ``/proc``; elsewhere unknown and the launcher proof stands).
  A survivor, an unconfirmed exit, or a stage call that did not return makes the job
  ``exit_unconfirmed``.
- Merge/export runs only when every required stage completed with a validated result and
  nothing was cancelled. The merged result is committed atomically (staging directory,
  then one rename), so a failed job leaves the commit root unchanged.

Only the parent owns results: the optional :class:`StageCache` (fully completed stage
results keyed by input digest and stage settings digest) and :class:`ResultCommit` live in
parent-chosen research directories, never in a product job manifest.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import struct
import sys
import threading
import time
import uuid
import wave
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

from pydantic import ValidationError

from utteran.config import Config
from utteran.errors import (
    CancelledError,
    ChildExitUnconfirmedError,
    ModelNotFoundError,
    VramExhaustedError,
)
from utteran.exporters import export_all
from utteran.pipeline import _merge_result
from utteran.stages.contract import (
    ASRStageOptions,
    DiarizationPayload,
    DiarizationStageOptions,
    StageName,
    StageRequest,
    TranscriptionPayload,
)
from utteran.stages.launcher import StageProcessError, StageRuntime, file_sha256, run_stage
from utteran.types import (
    CancelToken,
    DiarizationResult,
    ExportOptions,
    PipelineResult,
    TranscriptionResult,
)
from utteran_contracts.worker import WorkerErrorCode

Mode = Literal["sequential", "parallel"]
STAGE_ORDER: tuple[StageName, ...] = ("asr", "diarization")
SAMPLE_RATE = 16_000
UNKNOWN = "unknown"
_OBSERVE_INTERVAL = 0.01
_SUPERVISOR_MARGIN = 20.0  # beyond run_stage's own timeout, grace and tree-stop waits


# --- Input -----------------------------------------------------------------------------


@dataclass(frozen=True)
class FixedInput:
    """The normalized input every stage request refers to; fixed once by the parent."""

    path: Path
    sha256: str
    seconds: float


def write_synthetic_wav(path: Path, seconds: float = 8.0) -> Path:
    """Deterministic synthetic 16 kHz mono PCM16 tone (no speech, no user data)."""
    frames = int(SAMPLE_RATE * seconds)
    data = b"".join(
        struct.pack("<h", int(3000 * math.sin(2 * math.pi * 220 * index / SAMPLE_RATE)))
        for index in range(frames)
    )
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(data)
    return path


def fix_input(path: Path) -> FixedInput:
    """Check that ``path`` is already normalized (16 kHz mono PCM16) and fix its digest."""
    resolved = path.resolve(strict=True)
    with wave.open(str(resolved), "rb") as wav:
        if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (1, 2, SAMPLE_RATE):
            raise ValueError("input is not normalized 16 kHz mono PCM16")
        seconds = wav.getnframes() / SAMPLE_RATE
    return FixedInput(resolved, file_sha256(resolved), seconds)


# --- Settings and requests ---------------------------------------------------------------


@dataclass(frozen=True)
class StageSettings:
    """Identical synthetic stage settings for the sequential and the parallel run."""

    asr_model: str = "synthetic"
    diarization_model: str = "synthetic"
    diarization_enabled: bool = True
    language: str = "ja"
    word_timestamps: bool = True
    timeout_seconds: float = 60.0
    cancel_grace_seconds: float = 2.0
    exit_grace_seconds: float = 5.0

    def required_stages(self) -> tuple[StageName, ...]:
        return STAGE_ORDER if self.diarization_enabled else ("asr",)


def build_requests(fixed: FixedInput, settings: StageSettings) -> dict[StageName, StageRequest]:
    """One existing D1-A request per required stage, all on the same audio and digest."""
    common = dict(
        backend="synthetic", device="cpu", audio_path=str(fixed.path), audio_sha256=fixed.sha256
    )
    requests: dict[StageName, StageRequest] = {
        "asr": StageRequest(
            request_id=uuid.uuid4().hex,
            stage="asr",
            model=settings.asr_model,
            asr=ASRStageOptions(
                language=settings.language,
                initial_prompt=None,
                vad_filter=True,
                beam_size=5,
                condition_on_previous_text=False,
                word_timestamps=settings.word_timestamps,
                compute_type="int8",
            ),
            **common,  # type: ignore[arg-type]
        )
    }
    if settings.diarization_enabled:
        requests["diarization"] = StageRequest(
            request_id=uuid.uuid4().hex,
            stage="diarization",
            model=settings.diarization_model,
            diarization=DiarizationStageOptions(
                num_speakers=None, min_speakers=None, max_speakers=None
            ),
            **common,  # type: ignore[arg-type]
        )
    if len({(item.audio_path, item.audio_sha256) for item in requests.values()}) != 1:
        raise ValueError("stage requests must share one input and digest")
    return requests


def stage_settings_digest(request: StageRequest) -> str:
    """Digest of what decides a stage result, without per-run identity or the input."""
    data = request.model_dump(mode="json", exclude={"request_id", "audio_path", "audio_sha256"})
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


# --- Parent-owned research stores ---------------------------------------------------------


def _atomic_write_json(path: Path, data: object) -> None:
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    os.replace(temporary, path)


class StageCache:
    """Fully completed stage results, reusable only on the same input and stage settings.

    Research directory owned by the parent; never a product job manifest. A record is
    written atomically and only after the stage returned a validated result; anything that
    does not validate or match on load is ignored (the stage runs again).
    """

    def __init__(self, root: Path) -> None:
        self.root = root
        root.mkdir(parents=True, exist_ok=True)

    def _path(self, stage: StageName) -> Path:
        return self.root / f"{stage}.json"

    def load(
        self, stage: StageName, input_sha256: str, settings_digest: str
    ) -> TranscriptionPayload | DiarizationPayload | None:
        try:
            data = json.loads(self._path(stage).read_text(encoding="utf-8"))
            if (data["stage"], data["input_sha256"], data["settings_digest"]) != (
                stage,
                input_sha256,
                settings_digest,
            ):
                return None
            model = TranscriptionPayload if stage == "asr" else DiarizationPayload
            return model.model_validate(data["payload"])
        except (OSError, ValueError, KeyError, TypeError, ValidationError):
            return None

    def store(
        self,
        stage: StageName,
        input_sha256: str,
        settings_digest: str,
        payload: TranscriptionPayload | DiarizationPayload,
    ) -> None:
        _atomic_write_json(
            self._path(stage),
            {
                "stage": stage,
                "input_sha256": input_sha256,
                "settings_digest": settings_digest,
                "payload": payload.model_dump(mode="json"),
            },
        )


class ResultCommit:
    """Parent-only merge/export output: one atomic commit per root, counted."""

    FORMATS = ("json", "txt")

    def __init__(self, root: Path) -> None:
        self.root = root
        self.writes = 0
        root.mkdir(parents=True, exist_ok=True)

    @property
    def committed(self) -> Path:
        return self.root / "committed"

    def commit(self, result: PipelineResult) -> Path:
        if self.committed.exists():
            raise FileExistsError("result already committed")
        staging = self.root / f".staging-{uuid.uuid4().hex}"
        staging.mkdir()
        written: list[Path] = []
        try:
            written += export_all(result, staging, self.FORMATS, ExportOptions(), stem="result")
            merged = staging / "merged.json"
            _atomic_write_json(merged, comparable(result))
            written.append(merged)
            os.replace(staging, self.committed)
        except BaseException:
            for path in written:
                with suppress(OSError):
                    path.unlink()
            with suppress(OSError):
                staging.rmdir()
            raise
        self.writes += 1
        return self.committed


def comparable(result: PipelineResult) -> dict[str, Any]:
    """The merged result without its creation time (for sequential/parallel comparison)."""
    data = result.to_dict()
    data.pop("created_at")
    return data


# --- Process observation (Linux /proc only; never published as raw values) -------------


def _proc_entries() -> list[tuple[int, str, str]]:
    """(pid, cwd, state) of every readable process; empty off Linux."""
    entries: list[tuple[int, str, str]] = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdecimal():
            continue
        try:
            cwd = os.readlink(entry / "cwd")
            state = (entry / "stat").read_text().rsplit(")", 1)[1].split()[0]
        except (OSError, IndexError):
            continue  # exited, zombie without cwd, or not ours to read
        entries.append((int(entry.name), cwd, state))
    return entries


def observation_supported() -> bool:
    return sys.platform.startswith("linux") and Path("/proc/self/cwd").exists()


def stage_survivors(roots: Mapping[StageName, Path]) -> bool | None:
    """Is any live (non-zombie) process still in a stage work root? None = cannot tell."""
    if not observation_supported():
        return None
    targets = {str(path) for path in roots.values()}
    return any(cwd in targets and state not in {"Z", "X"} for _, cwd, state in _proc_entries())


class _Observer:
    """Samples which processes run in each stage work root (independent-PID evidence)."""

    def __init__(self, roots: Mapping[StageName, Path], origin: float) -> None:
        self._roots = {str(path): stage for stage, path in roots.items()}
        self._origin = origin
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.pids: dict[StageName, set[int]] = {stage: set() for stage in roots}
        self.seen: dict[StageName, list[float]] = {stage: [] for stage in roots}
        self.co_alive_samples = 0

    def start(self) -> None:
        if observation_supported():
            self._thread = threading.Thread(target=self._run, daemon=True, name="d2-observer")
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def _run(self) -> None:
        while not self._stop.is_set():
            now = time.perf_counter() - self._origin
            alive: set[StageName] = set()
            for pid, cwd, state in _proc_entries():
                stage = self._roots.get(cwd)
                if stage is not None and state not in {"Z", "X"}:
                    self.pids[stage].add(pid)
                    alive.add(stage)
            for stage in alive:
                self.seen[stage].append(now)
            if len(alive) > 1:
                self.co_alive_samples += 1
            self._stop.wait(_OBSERVE_INTERVAL)

    @property
    def supported(self) -> bool:
        return self._thread is not None


# --- Running stages ------------------------------------------------------------------------


StageStatus = Literal["not_run", "completed", "reused", "failed", "cancelled", "exit_unconfirmed"]
PairStatus = Literal["succeeded", "failed", "cancelled", "exit_unconfirmed"]


@dataclass
class StageRecord:
    stage: StageName
    status: StageStatus = "not_run"
    code: str | None = None
    started: float | None = None  # seconds since the parent started the job
    finished: float | None = None
    payload: TranscriptionPayload | DiarizationPayload | None = field(default=None, repr=False)

    @property
    def seconds(self) -> float | None:
        if self.started is None or self.finished is None:
            return None
        return self.finished - self.started


def _execute(
    runtime: StageRuntime,
    request: StageRequest,
    token: CancelToken,
    record: StageRecord,
    origin: float,
) -> None:
    record.started = time.perf_counter() - origin
    try:
        raw = run_stage(runtime, request, cancel=token)
        model = TranscriptionPayload if request.stage == "asr" else DiarizationPayload
        payload = model.model_validate(raw)
        if (payload.backend, payload.model_id, payload.device) != (
            request.backend,
            request.model,
            request.device,
        ):
            raise StageProcessError(WorkerErrorCode.ARTIFACT_INVALID)
        record.payload, record.status = payload, "completed"
    except ChildExitUnconfirmedError:
        record.status, record.code = "exit_unconfirmed", "exit_unconfirmed"
    except CancelledError:
        record.status, record.code = "cancelled", "cancelled"
    except VramExhaustedError:
        record.status, record.code = "failed", "out_of_memory"
    except ModelNotFoundError:
        record.status, record.code = "failed", "model_missing"
    except StageProcessError as error:
        record.status, record.code = "failed", error.code.value
    except ValidationError:
        record.status, record.code = "failed", "artifact_invalid"
    except Exception:
        record.status, record.code = "failed", "parent_error"
    finally:
        record.finished = time.perf_counter() - origin


def _supervise(
    runs: list[tuple[StageRuntime, StageRequest, CancelToken, StageRecord]],
    job_cancel: CancelToken | None,
    settings: StageSettings,
    origin: float,
) -> None:
    """Start the given stage calls together and wait until every one has returned.

    A job cancel or any stage that does not complete cancels all the others. A call that
    does not return within the bound is ``exit_unconfirmed`` (its thread is abandoned as a
    daemon; the job is never reported as successful).
    """
    threads = [
        threading.Thread(
            target=_execute, args=(*item, origin), daemon=True, name=f"d2-{item[1].stage}"
        )
        for item in runs
    ]
    for thread in threads:
        thread.start()
    # run_stage: timeout + cancel grace, then tree stop (<= ~12 s) and pipe joins.
    bound = (
        settings.timeout_seconds
        + settings.cancel_grace_seconds
        + 3 * settings.exit_grace_seconds
        + _SUPERVISOR_MARGIN
    )
    deadline = time.monotonic() + bound
    tokens = [item[2] for item in runs]
    records = [item[3] for item in runs]
    while any(thread.is_alive() for thread in threads):
        stop_all = job_cancel is not None and job_cancel.is_cancelled
        stop_all |= any(
            not thread.is_alive() and record.status != "completed"
            for thread, record in zip(threads, records, strict=True)
        )
        if stop_all:
            for token in tokens:
                token.cancel()
        if time.monotonic() >= deadline:
            break
        threads[0].join(timeout=_OBSERVE_INTERVAL)
    for thread, record in zip(threads, records, strict=True):
        if thread.is_alive():
            record.status, record.code = "exit_unconfirmed", "supervisor_timeout"


@dataclass
class PairOutcome:
    mode: Mode
    status: PairStatus
    stages: dict[StageName, StageRecord]
    wall_seconds: float
    merge_export_seconds: float | None
    result: PipelineResult | None = field(default=None, repr=False)
    commit_writes: int = 0
    survivors: bool | None = None
    observation_supported: bool = False
    distinct_pids: bool | None = None
    co_alive_observed: bool | None = None
    child_processes_observed: dict[StageName, int] = field(default_factory=dict)

    def stage_overlap_seconds(self) -> float | None:
        """Overlap of the parent-side stage call intervals (0 when they do not overlap)."""
        spans = [
            (record.started, record.finished)
            for record in self.stages.values()
            if record.started is not None and record.finished is not None
        ]
        if len(spans) != 2:
            return None
        start = max(span[0] for span in spans)
        end = min(span[1] for span in spans)
        return max(0.0, end - start)

    def public(self) -> dict[str, Any]:
        """Value-free record for publication: codes, durations, booleans; no PIDs/paths."""

        def rounded(value: float | None) -> float | str:
            return UNKNOWN if value is None else round(value, 4)

        return {
            "mode": self.mode,
            "status": self.status,
            "wall_seconds": rounded(self.wall_seconds),
            "merge_export_seconds": rounded(self.merge_export_seconds),
            "stage_overlap_seconds": rounded(self.stage_overlap_seconds()),
            "stages": {
                stage: {
                    "status": record.status,
                    "code": record.code,
                    "model_state": "reused" if record.status == "reused" else "cold-child",
                    "started": rounded(record.started),
                    "finished": rounded(record.finished),
                    "seconds": rounded(record.seconds),
                    # The D1-A launcher does not expose lifecycle timestamps to the parent.
                    "load_seconds": UNKNOWN,
                    "compute_seconds": UNKNOWN,
                    "unload_seconds": UNKNOWN,
                }
                for stage, record in self.stages.items()
            },
            "commit_writes": self.commit_writes,
            "survivors": UNKNOWN if self.survivors is None else self.survivors,
            "pid_observation": "linux-proc" if self.observation_supported else UNKNOWN,
            "distinct_pids": UNKNOWN if self.distinct_pids is None else self.distinct_pids,
            "co_alive_observed": (
                UNKNOWN if self.co_alive_observed is None else self.co_alive_observed
            ),
            "child_processes_observed": dict(self.child_processes_observed),
            "gpu_memory": UNKNOWN,
        }


def run_pair(
    fixed: FixedInput,
    settings: StageSettings,
    work_root: Path,
    *,
    mode: Mode,
    interpreter: Path | None = None,
    cancel: CancelToken | None = None,
    stage_cancels: Mapping[StageName, CancelToken] | None = None,
    cache: StageCache | None = None,
    commit: ResultCommit | None = None,
) -> PairOutcome:
    """Run the required stages of one job and, only on full success, merge and export.

    ``stage_cancels`` (research hook) supplies per-stage tokens, e.g. to cancel one side.
    """
    if mode not in {"sequential", "parallel"}:
        raise ValueError("mode must be sequential or parallel")
    origin = time.perf_counter()
    requests = build_requests(fixed, settings)
    required = settings.required_stages()
    records: dict[StageName, StageRecord] = {stage: StageRecord(stage) for stage in required}
    tokens = {stage: (stage_cancels or {}).get(stage) or CancelToken() for stage in required}
    roots: dict[StageName, Path] = {}
    pending: list[tuple[StageRuntime, StageRequest, CancelToken, StageRecord]] = []
    for stage in required:
        digest = stage_settings_digest(requests[stage])
        reused = None if cache is None else cache.load(stage, fixed.sha256, digest)
        if reused is not None:
            records[stage].payload, records[stage].status = reused, "reused"
            continue
        root = (work_root / stage).resolve()
        root.mkdir(parents=True, exist_ok=False)
        roots[stage] = root
        runtime = StageRuntime(
            interpreter=interpreter or Path(sys.executable),
            work_root=root,
            timeout_seconds=settings.timeout_seconds,
            cancel_grace_seconds=settings.cancel_grace_seconds,
            exit_grace_seconds=settings.exit_grace_seconds,
            synthetic=True,
        )
        pending.append((runtime, requests[stage], tokens[stage], records[stage]))

    observer = _Observer(roots, origin)
    observer.start()
    try:
        if mode == "parallel":
            _supervise(pending, cancel, settings, origin)
        else:
            for item in pending:
                if cancel is not None and cancel.is_cancelled:
                    break
                _supervise([item], cancel, settings, origin)
                if item[3].status != "completed":
                    break
    finally:
        observer.stop()
    survivors = stage_survivors(roots) if roots else False

    if cache is not None:
        for stage in required:
            record = records[stage]
            if record.status == "completed" and record.payload is not None:
                digest = stage_settings_digest(requests[stage])
                cache.store(stage, fixed.sha256, digest, record.payload)

    statuses = {record.status for record in records.values()}
    status: PairStatus
    if "exit_unconfirmed" in statuses or survivors:
        status = "exit_unconfirmed"
    elif cancel is not None and cancel.is_cancelled:
        status = "cancelled"
    elif statuses <= {"completed", "reused"}:
        status = "succeeded"
    else:
        status = "failed"

    result: PipelineResult | None = None
    merge_seconds: float | None = None
    if status == "succeeded":
        merge_start = time.perf_counter()
        asr = records["asr"].payload
        dia = records["diarization"].payload if "diarization" in records else None
        assert isinstance(asr, TranscriptionPayload)
        assert dia is None or isinstance(dia, DiarizationPayload)
        result = _merge_result(
            fixed.path,
            TranscriptionResult.from_dict(asr.model_dump(mode="json")),
            None if dia is None else DiarizationResult.from_dict(dia.model_dump(mode="json")),
            Config(),
            None,
        )
        if cancel is not None and cancel.is_cancelled:
            status, result = "cancelled", None
        elif commit is not None:
            commit.commit(result)
        merge_seconds = time.perf_counter() - merge_start
    wall = time.perf_counter() - origin

    live = [stage for stage in roots if observer.pids.get(stage)]
    outcome = PairOutcome(
        mode=mode,
        status=status,
        stages=records,
        wall_seconds=wall,
        merge_export_seconds=merge_seconds,
        result=result,
        commit_writes=0 if commit is None else commit.writes,
        survivors=survivors,
        observation_supported=observer.supported,
        child_processes_observed={stage: len(pids) for stage, pids in observer.pids.items()},
    )
    if observer.supported:
        all_pids = [pid for pids in observer.pids.values() for pid in pids]
        outcome.distinct_pids = len(live) == len(roots) and len(all_pids) == len(set(all_pids))
        outcome.co_alive_observed = observer.co_alive_samples > 0
    return outcome


def settings_record(settings: StageSettings) -> dict[str, Any]:
    return asdict(settings)
