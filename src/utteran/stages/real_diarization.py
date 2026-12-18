"""D1-B: child-side factory binding a D1-A stage request to pyannote community-1.

Only the stage child calls :func:`prepare_diarization_stage`. It checks the existing
D1-A :class:`~utteran.stages.contract.StageRequest` (``stage_revision`` 1, unchanged)
against the child's own typed settings, which the existing B3 pre-checks already froze:
canonical model ID, explicit absolute local model directory, normalized device, speaker
constraints and the optional private CUDA binding. It does not load anything; the caller
drives the yielded backend exactly like ``runner._run`` (load → diarize → unload) while the
binding is active. The adapter is the existing ``PyannoteBackend(offline=True)``, so the
pinned revision, asset hashes, configuration blob and SDK version of
``utteran.diarization.community`` stay the only load path: no Hub, cache or credential
lookup, and no fallback to another device.

The child owns no job, manifest, database, calibration, export or resume cache, and
reports memory as unknown (``None``): the parent alone measures and records memory.
"""

from __future__ import annotations

import importlib.metadata
import os
import re
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path, PurePath
from typing import ClassVar

from utteran.config import Config, TokenProvider
from utteran.diarization.base import DiarizationBackend
from utteran.stages.contract import DiarizationPayload, StageRequest
from utteran.types import (
    CancelToken,
    DeviceInfo,
    DiarizationOptions,
    DiarizationResult,
    ProgressCallback,
)
from utteran_contracts.worker import WorkerErrorCode
from utteran_contracts.worker_framing import ProtocolError

BACKEND = "pyannote"
# Frozen, normalized devices only: bare "cuda"/"xpu", "auto" and other kinds are refused.
_DEVICE = re.compile(r"^(?:cpu|cuda:[0-9]{1,2}|xpu:[0-9]{1,2})$")
_CUDA = re.compile(r"^cuda:[0-9]{1,2}$")

# Distributions a dedicated diarization child environment needs on top of the core
# package (D1-B preparation; the per-stage venv itself is created by a later task).
# Versions follow the existing profile extras; pyannote.audio is pinned by the adapter.
RUNTIME_DISTRIBUTIONS: tuple[str, ...] = ("pyannote.audio", "torch", "torchaudio")


class _NoTokenProvider(TokenProvider):
    """Credential boundary of the offline stage: never resolves a token.

    The offline adapter never needs one for an explicit local directory; any attempt
    means a Hub path was reached, which this stage refuses instead of reading the user's
    environment, dotenv file or keyring.
    """

    def get_token(self) -> str | None:
        raise ProtocolError(WorkerErrorCode.UNSUPPORTED_SETTING)


def missing_runtime_distributions() -> tuple[str, ...]:
    """Runtime distributions absent from *this* interpreter (metadata only, no import)."""
    missing = []
    for name in RUNTIME_DISTRIBUTIONS:
        try:
            importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            missing.append(name)
    return tuple(missing)


def _sdk_version() -> str | None:
    try:
        return importlib.metadata.version("pyannote.audio")
    except importlib.metadata.PackageNotFoundError:
        return None


def expected_options(config: Config) -> DiarizationOptions:
    """Speaker constraints exactly as ``pipeline._diarization_options`` derives them.

    Re-derived here so the child does not import the parent pipeline; a regression test
    pins the two to each other.
    """
    settings = config.diarization

    def positive(value: int) -> int | None:
        return value if value > 0 else None

    return DiarizationOptions(
        num_speakers=positive(settings.num_speakers),
        min_speakers=positive(settings.min_speakers),
        max_speakers=positive(settings.max_speakers),
    )


def _refuse(code: WorkerErrorCode) -> ProtocolError:
    return ProtocolError(code)


def _check_model_dir(model: str) -> None:
    path = PurePath(model)
    if (
        "\0" in model
        or not path.is_absolute()
        or any(part in {".", ".."} for part in path.parts)
        or os.path.normpath(model) != model
    ):
        raise _refuse(WorkerErrorCode.INVALID_CONTEXT)
    local = Path(model)
    if local.is_symlink():
        raise _refuse(WorkerErrorCode.INVALID_CONTEXT)
    if not local.is_dir():
        raise _refuse(WorkerErrorCode.MODEL_MISSING)


def _check_options(request_options: DiarizationOptions, config: Config) -> None:
    num, low, high = (
        request_options.num_speakers,
        request_options.min_speakers,
        request_options.max_speakers,
    )
    if (num is not None and (low is not None or high is not None)) or (
        low is not None and high is not None and low > high
    ):
        raise _refuse(WorkerErrorCode.INVALID_CONTEXT)
    if request_options != expected_options(config):
        raise _refuse(WorkerErrorCode.INVALID_CONTEXT)


def validate_stage_request(
    request: StageRequest,
    *,
    config: Config,
    model_id: str,
    cuda_identity: tuple[str, str] | None = None,
) -> None:
    """Refuse a request that does not match the child's frozen settings (no load, no I/O
    beyond a stat of the explicit model directory)."""
    from utteran.diarization.community import MODEL

    if not isinstance(request, StageRequest) or not isinstance(config, Config):
        raise _refuse(WorkerErrorCode.INVALID_CONTEXT)
    settings = config.diarization
    if (
        request.stage != "diarization"
        or request.diarization is None
        or request.backend != BACKEND
        or not settings.enabled
        or settings.backend != BACKEND
        or type(model_id) is not str
        or model_id != MODEL
    ):
        raise _refuse(WorkerErrorCode.UNSUPPORTED_SETTING)
    if _DEVICE.fullmatch(request.device) is None or request.device != settings.device:
        raise _refuse(WorkerErrorCode.INVALID_CONTEXT)
    if request.model != settings.model:
        raise _refuse(WorkerErrorCode.INVALID_CONTEXT)
    _check_model_dir(request.model)
    _check_options(DiarizationOptions(**request.diarization.model_dump()), config)
    if cuda_identity is not None:
        from utteran.devices import parse_cuda_identity_binding
        from utteran.errors import ConfigurationError

        if (
            not isinstance(cuda_identity, tuple)
            or len(cuda_identity) != 2
            or not all(type(value) is str for value in cuda_identity)
            or _CUDA.fullmatch(request.device) is None
            or cuda_identity[0] != request.device
        ):
            raise _refuse(WorkerErrorCode.INVALID_CONTEXT)
        try:
            parse_cuda_identity_binding(*cuda_identity)
        except ConfigurationError:
            raise _refuse(WorkerErrorCode.INVALID_CONTEXT) from None
    version = _sdk_version()
    if version is None:
        raise _refuse(WorkerErrorCode.DEPENDENCY_MISSING)
    from utteran.diarization.community import SDK_VERSION

    if version != SDK_VERSION:
        raise _refuse(WorkerErrorCode.DEPENDENCY_MISSING)


def check_result(result: DiarizationResult, request: StageRequest) -> DiarizationPayload:
    """The adapter's own result, checked against the request and losslessly convertible.

    Nothing is rewritten: a result on another backend, model or device, a memory record
    the child cannot own, a speaker count that disagrees with the turns, or a value the
    payload cannot carry exactly is refused.
    """
    if (
        not isinstance(result, DiarizationResult)
        or (result.backend, result.model_id, result.device)
        != (BACKEND, request.model, request.device)
        or result.memory is not None
    ):
        raise _refuse(WorkerErrorCode.ARTIFACT_INVALID)
    speakers = {turn.speaker for turn in result.turns}
    if result.num_speakers != len(speakers) or (
        result.exclusive_turns is not None
        and not {turn.speaker for turn in result.exclusive_turns} <= speakers
    ):
        raise _refuse(WorkerErrorCode.ARTIFACT_INVALID)
    try:
        payload = DiarizationPayload.model_validate(result.to_dict())
    except ValueError:
        raise _refuse(WorkerErrorCode.ARTIFACT_INVALID) from None
    if DiarizationResult.from_dict(payload.model_dump(mode="json")) != result:
        raise _refuse(WorkerErrorCode.ARTIFACT_INVALID)
    return payload


def verify_unbound_cuda_before_load(device: str) -> None:
    """Fail closed on CUDA without a binding before any weight is loaded or moved.

    With a binding, the adapter's existing ``verify_bound_cuda_before_load`` checks the
    bound GPU in the CUDA driver API and PyTorch before loading. Without one, the existing
    adapter only refuses several GPUs after the SDK has loaded and moved the pipeline, so
    an unbound stage would first put weights on a GPU whose choice nobody proved. Here an
    unbound CUDA device is accepted only as ordinal 0 of a host that the existing checks
    show to have exactly one physical GPU, also visible as one PyTorch device whose
    driver UUID is that GPU. Anything else, including an unreadable answer, is refused.
    CPU, XPU and bound CUDA are unchanged.
    """
    if _CUDA.fullmatch(device) is None:
        return
    from utteran.devices import expected_cuda_identity

    if expected_cuda_identity("diarization") is not None:
        return
    from utteran.errors import BackendUnavailableError

    proven = False
    if device == "cuda:0":
        try:
            import torch

            from utteran.capabilities.fingerprints import single_cuda_gpu
            from utteran.capabilities.nvml import cuda_ordinal_uuid

            gpu = single_cuda_gpu()
            proven = (
                gpu is not None
                and torch.cuda.device_count() == 1
                and cuda_ordinal_uuid(0) == gpu.uuid
            )
        except Exception:
            proven = False
    if not proven:
        raise BackendUnavailableError("community-1 CUDA device unverified")


class BoundDiarizationBackend(DiarizationBackend):
    """The real adapter, usable only with the one checked request it was built for.

    It loads at most once. A failed or refused load is cleaned up once, here, and a later
    ``unload`` (``runner._run`` always calls it) does nothing more. After the factory's
    context has ended it refuses to load again.
    """

    name: ClassVar[str] = BACKEND

    def __init__(self, adapter: DiarizationBackend, request: StageRequest) -> None:
        assert request.diarization is not None
        self._adapter = adapter
        self._request = request
        self._options = DiarizationOptions(**request.diarization.model_dump())
        # "fresh" → "loaded" → "released"; "closed" once the factory context ended.
        self._state = "fresh"

    @classmethod
    def is_available(cls) -> bool:
        from utteran.diarization.pyannote import PyannoteBackend

        return PyannoteBackend.is_available()

    @classmethod
    def available_devices(cls) -> list[DeviceInfo]:
        return []

    @property
    def loaded(self) -> bool:
        return self._state == "loaded"

    def load(self, model_id: str, device: str) -> None:
        if self._state != "fresh" or (model_id, device) != (
            self._request.model,
            self._request.device,
        ):
            raise _refuse(WorkerErrorCode.INVALID_CONTEXT)
        self._state = "released"  # one attempt only, whatever happens below
        verify_unbound_cuda_before_load(device)
        self._state = "loaded"
        try:
            self._adapter.load(model_id, device)
        except BaseException:
            self._state = "released"
            # One cleanup; the load failure stays the error the caller sees.
            with suppress(Exception):
                self._adapter.unload()
            raise

    def diarize(
        self,
        audio_path: Path,
        options: DiarizationOptions,
        progress: ProgressCallback | None = None,
        cancel: CancelToken | None = None,
    ) -> DiarizationResult:
        if (
            self._state != "loaded"
            or options != self._options
            or Path(audio_path) != Path(self._request.audio_path)
        ):
            raise _refuse(WorkerErrorCode.INVALID_CONTEXT)
        result = self._adapter.diarize(audio_path, options, progress, cancel)
        check_result(result, self._request)
        return result

    def unload(self) -> None:
        if self._state != "loaded":
            return
        self._state = "released"
        self._adapter.unload()

    def _close(self) -> None:
        try:
            self.unload()
        finally:
            self._state = "closed"


@contextmanager
def prepare_diarization_stage(
    request: StageRequest,
    *,
    config: Config,
    model_id: str,
    cuda_identity: tuple[str, str] | None = None,
) -> Iterator[DiarizationBackend]:
    """Yield the unloaded community-1 adapter for ``request``; bind the GPU until exit.

    ``cuda_identity`` is the private ``(cuda:N, digest)`` binding of the parent's GPU
    choice. It is active from before ``load`` until after ``unload`` and never leaves
    this process (no log, environment or argv). On exit a still-loaded adapter is
    unloaded before the binding is lifted, and the yielded backend refuses to load again.
    """
    validate_stage_request(request, config=config, model_id=model_id, cuda_identity=cuda_identity)
    from utteran.devices import expect_cuda_identities
    from utteran.diarization.pyannote import PyannoteBackend

    backend = BoundDiarizationBackend(PyannoteBackend(_NoTokenProvider(), offline=True), request)
    with expect_cuda_identities(diarization=cuda_identity):
        try:
            yield backend
        finally:
            backend._close()
