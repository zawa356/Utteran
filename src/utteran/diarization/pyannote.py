"""pyannote.audio 4.x speaker diarization backend."""

from __future__ import annotations

import gc
import importlib.util
import logging
import os
import re
import sys
import warnings
import wave
from collections.abc import Mapping
from pathlib import Path
from typing import Any, ClassVar, Literal, cast

from utteran.config import TokenProvider, default_token_provider
from utteran.diagnostics import record_diagnostic
from utteran.diarization.base import DiarizationBackend
from utteran.errors import (
    AudioDecodeError,
    BackendUnavailableError,
    CancelledError,
    ConfigurationError,
    HuggingFaceAuthenticationError,
    HuggingFaceTokenMissingError,
    ModelAgreementError,
    ModelNotFoundError,
    VramExhaustedError,
)
from utteran.logging import record_backend_failure, structured_event
from utteran.models.manager import find_runtime_model
from utteran.types import (
    CancelToken,
    DeviceInfo,
    DiarizationOptions,
    DiarizationResult,
    ProgressCallback,
    ProgressEvent,
    SpeakerTurn,
)
from utteran_contracts.diagnostics import DeviceKind, DiarizationDeviceDiagnostic


class PyannoteBackend(DiarizationBackend):
    """Convert pyannote 4.x annotations at the backend boundary."""

    name: ClassVar[str] = "pyannote"

    def __init__(
        self, token_provider: TokenProvider | None = None, *, offline: bool = False
    ) -> None:
        self._token_provider = token_provider or default_token_provider()
        self._offline = offline
        self._pipeline: Any | None = None
        self._model_id = ""
        self._device = ""
        # Load-time evidence for the per-diarize DiarizationDeviceDiagnostic.
        self._requested_kind: DeviceKind = "other"
        self._auto_fallback = False
        self._model_to_completed = False
        self._offline_verification: Literal["passed", "failed", "not_run"] = "not_run"

    @classmethod
    def is_available(cls) -> bool:
        """Return false instead of leaking an optional-import exception."""
        try:
            return importlib.util.find_spec("pyannote.audio") is not None
        except (ImportError, ModuleNotFoundError):
            return False

    @classmethod
    def available_devices(cls) -> list[DeviceInfo]:
        """Report CPU, CUDA, and XPU devices visible to PyTorch."""
        if not cls.is_available():
            return []
        devices = [DeviceInfo(id="cpu", kind="cpu", name="CPU")]
        try:
            import torch

            for index in range(torch.cuda.device_count()):
                name = torch.cuda.get_device_name(index)
                devices.append(DeviceInfo(id=f"cuda:{index}", kind="cuda", name=name))
            xpu = getattr(torch, "xpu", None)
            if xpu is not None and xpu.is_available():
                for index in range(xpu.device_count()):
                    devices.append(
                        DeviceInfo(id=f"xpu:{index}", kind="xpu", name=xpu.get_device_name(index))
                    )
        except Exception:
            pass
        return devices

    def load(self, model_id: str, device: str) -> None:
        """Load a local pipeline or an already cached gated Hub model."""
        if not self.is_available():
            raise BackendUnavailableError(
                "pyannote.audio が導入されていません。"
                "`uv sync --extra pyannote` を実行してください。"
            )

        token: str | None = None
        model_path = Path(model_id).expanduser()
        if self._offline and (
            device == "auto" or not model_path.is_absolute() or not model_path.is_dir()
        ):
            raise ModelNotFoundError("explicit local community-1 model and device required")
        if not model_path.exists():
            managed_model = find_runtime_model(
                self.name,
                model_id,
                token_provider=self._token_provider,
            )
            if managed_model is not None:
                model_path = managed_model
            else:
                token = self._token_provider.get_token()
                if not token:
                    raise HuggingFaceTokenMissingError
                model_path = _resolve_cached_model(model_id, token)

        try:
            import torch

            with warnings.catch_warnings():
                warnings.filterwarnings(
                    "ignore",
                    message=r"\s*torchcodec is not installed correctly.*",
                    category=UserWarning,
                )
                from pyannote.audio import Pipeline

            selected_device = _select_device(device, torch)
            # "Requested" is the device the selection probe resolved before any fallback;
            # "auto" itself is not a device kind.
            requested_kind = _device_kind(selected_device)
            auto_fallback = False
            model_to_completed = False
            offline_verification: Literal["passed", "failed", "not_run"] = "not_run"
            _apply_debug_memory_fraction(torch, selected_device)
            from utteran.diarization.community import verify_bound_cuda_before_load

            verify_bound_cuda_before_load(selected_device)
            if self._offline:
                from utteran.diarization.community import load_pipeline, verify_pipeline_device

                pipeline = load_pipeline(model_path)
            else:
                pipeline = Pipeline.from_pretrained(model_path, token=token)
            if pipeline is None:
                raise ModelNotFoundError(f"話者分離モデル '{model_id}' の設定を読み込めません。")
            try:
                pipeline.to(torch.device(selected_device))
                model_to_completed = True
                if self._offline:
                    offline_verification = "failed"
                    verify_pipeline_device(pipeline, torch.device(selected_device))
                    offline_verification = "passed"
            except Exception as move_error:
                if device == "auto" and selected_device.startswith(("cuda", "xpu")):
                    accelerator = "XPU" if selected_device.startswith("xpu") else "CUDA"
                    failure = record_backend_failure(
                        self.name, f"{accelerator} 初期化", move_error, level=logging.WARNING
                    )
                    logging.getLogger(__name__).warning(
                        "%s で pyannote を初期化できないため CPU へフォールバックします。%s",
                        accelerator,
                        failure.user_hint(),
                    )
                    selected_device = "cpu"
                    auto_fallback = True
                    model_to_completed = False
                    offline_verification = "not_run"
                    pipeline.to(torch.device(selected_device))
                    model_to_completed = True
                else:
                    raise
        except (BackendUnavailableError, ConfigurationError, ModelNotFoundError):
            raise
        except Exception as exc:
            _raise_backend_error("モデル読み込み", exc, device=device)

        self._pipeline = pipeline
        self._model_id = model_id
        self._device = selected_device
        self._requested_kind = requested_kind
        self._auto_fallback = auto_fallback
        self._model_to_completed = model_to_completed
        self._offline_verification = offline_verification
        if self._offline:
            return
        structured_event(
            "diarization_device_resolved",
            backend=self.name,
            model=model_id,
            device=selected_device,
            fallback_allowed=device == "auto",
        )

    @staticmethod
    def resolve_device(device: str) -> str:
        """Resolve auto using the same real-kernel probe as model loading."""
        try:
            import torch
        except Exception as exc:
            raise BackendUnavailableError(
                "PyTorch を読み込めないため話者分離deviceを選択できません。"
            ) from exc
        return _select_device(device, torch)

    def diarize(
        self,
        audio_path: Path,
        options: DiarizationOptions,
        progress: ProgressCallback | None = None,
        cancel: CancelToken | None = None,
    ) -> DiarizationResult:
        """Run pyannote and return regular plus exclusive speaker turns."""
        if self._pipeline is None:
            raise BackendUnavailableError("pyannote モデルが読み込まれていません。")
        if cancel is not None:
            cancel.raise_if_cancelled()

        audio = _load_pcm_waveform(audio_path)
        kwargs: dict[str, object] = {}
        if options.num_speakers is not None:
            kwargs["num_speakers"] = options.num_speakers
        else:
            if options.min_speakers is not None:
                kwargs["min_speakers"] = options.min_speakers
            if options.max_speakers is not None:
                kwargs["max_speakers"] = options.max_speakers

        def hook(
            step_name: str,
            _artifact: object,
            file: Mapping[str, object] | None = None,
            total: int | None = None,
            completed: int | None = None,
        ) -> None:
            del file
            if cancel is not None:
                cancel.raise_if_cancelled()
            if progress is not None:
                progress(
                    ProgressEvent(
                        "diarization",
                        float(completed if completed is not None else 1),
                        None if total is None else float(total),
                        str(step_name),
                    )
                )

        if progress is not None:
            progress(ProgressEvent("diarization", 0.0, None, "話者分離を開始します"))
        inference: Literal["not_started", "started", "completed", "failed", "cancelled"] = (
            "not_started"
        )
        dof_warnings = 0
        peak: int | None = None
        try:
            torch_module = sys.modules.get("torch")
            inference = "started"
            captured: list[warnings.WarningMessage] = []
            try:
                with warnings.catch_warnings(record=True) as recorded:
                    captured = recorded
                    # Only the degrees-of-freedom warnings are forced visible so they can
                    # be counted per call; every other warning follows the existing filters.
                    warnings.filterwarnings("always", message=_DOF_PATTERN)
                    try:
                        output = self._pipeline(audio, hook=hook, **kwargs)
                        inference = "completed"
                    except CancelledError:
                        inference = "cancelled"
                        raise
                    except Exception:
                        inference = "failed"
                        raise
                    finally:
                        peak = _peak_allocated(torch_module, self._device)
            finally:
                # Re-issue (and count) after the capture closes, also when inference
                # failed: a warning may explain the failure and must not be swallowed.
                dof_warnings = _reissue_warnings(captured)
            turns = _annotation_to_turns(output.speaker_diarization)
            exclusive = _annotation_to_turns(output.exclusive_speaker_diarization)
        except CancelledError:
            raise
        except Exception as exc:
            if inference == "started":
                inference = "failed"
            _raise_backend_error("話者分離", exc, device=self._device)
        finally:
            record_diagnostic(
                DiarizationDeviceDiagnostic(
                    requested_kind=self._requested_kind,
                    selected_kind=_device_kind(self._device),
                    selected_index=_device_index(self._device),
                    auto_fallback_to_cpu=self._auto_fallback,
                    model_to_completed=self._model_to_completed,
                    offline_verification=self._offline_verification,
                    inference=inference,
                    device_peak_allocated_bytes=peak,
                    dof_warnings=dof_warnings,
                )
            )

        speakers = {turn.speaker for turn in turns}
        if progress is not None:
            progress(ProgressEvent("diarization", 1.0, 1.0, "話者分離が完了しました"))
        return DiarizationResult(
            turns=turns,
            exclusive_turns=exclusive,
            num_speakers=len(speakers),
            backend=self.name,
            model_id=self._model_id,
            device=self._device,
        )

    def unload(self) -> None:
        """Release pipeline memory and clear the active accelerator allocator."""
        self._pipeline = None
        gc.collect()
        if self._device.startswith("cuda"):
            try:
                import torch

                torch.cuda.empty_cache()
            except Exception:
                pass
        if self._device.startswith("xpu"):
            try:
                import torch

                torch.xpu.empty_cache()
            except Exception:
                pass


_DOF_PATTERN = r".*degrees of freedom.*"
_REISSUE_REGISTRY: dict[str | tuple[str, type[Warning], int], int] = {}


def _device_kind(device: str) -> DeviceKind:
    name = device.split(":", 1)[0]
    return cast(DeviceKind, name) if name in {"cpu", "cuda", "xpu"} else "other"


def _device_index(device: str) -> int | None:
    _, _, index = device.partition(":")
    return int(index) if index.isdigit() and int(index) < 2**31 else None


def _accelerator_api(torch_module: Any, device: str) -> Any | None:
    kind = _device_kind(device)
    if torch_module is None or kind not in {"cuda", "xpu"}:
        return None
    return getattr(torch_module, kind, None)


def _peak_allocated(torch_module: Any, device: str) -> int | None:
    """Allocator peak of the selected ordinal, in bytes; never resets the counters.

    The pipeline's ``measure_device_peak`` resets them before the model load, so this
    reading covers load and inference. Circumstantial: not proof of kernel execution.
    """
    api = _accelerator_api(torch_module, device)
    index = _device_index(device)
    try:
        value = (
            api.max_memory_allocated()  # type: ignore[union-attr]
            if index is None
            else api.max_memory_allocated(index)  # type: ignore[union-attr]
        )
    except Exception:
        return None
    return value if type(value) is int and 0 <= value < 2**63 else None


def _reissue_warnings(captured: list[warnings.WarningMessage]) -> int:
    """Count degrees-of-freedom warnings, then re-issue everything under the active filters.

    Only the count is kept; messages never leave this function.
    """
    count = 0
    for item in captured:
        if re.search(_DOF_PATTERN, str(item.message), re.IGNORECASE | re.DOTALL):
            count += 1
        warnings.warn_explicit(
            cast(Any, item.message),
            item.category,
            item.filename,
            item.lineno,
            registry=_REISSUE_REGISTRY,
            source=item.source,
        )
    return count


def _resolve_cached_model(model_id: str, token: str) -> Path:
    """Resolve a Hub model from cache only and diagnose gated access when absent."""
    from huggingface_hub import HfApi, snapshot_download
    from huggingface_hub.errors import GatedRepoError, HfHubHTTPError, LocalEntryNotFoundError

    try:
        snapshot = snapshot_download(repo_id=model_id, token=token, local_files_only=True)
        return Path(snapshot)
    except LocalEntryNotFoundError:
        pass

    try:
        HfApi().model_info(model_id, token=token)
    except GatedRepoError:
        raise ModelAgreementError(
            f"話者分離モデルの利用条件に同意されていません。"
            f"https://huggingface.co/{model_id} を開き、利用条件に同意してください。"
        ) from None
    except HfHubHTTPError as exc:
        status = exc.response.status_code if exc.response is not None else None
        if status == 401:
            raise HuggingFaceAuthenticationError(
                "Hugging Face トークンが無効です。読み取り権限と値を確認してください。"
            ) from None
        if status == 403:
            raise ModelAgreementError(
                f"話者分離モデルの利用条件に同意されていないか、アクセス権がありません。"
                f"https://huggingface.co/{model_id} を確認してください。"
            ) from None
    except Exception:
        pass

    raise ModelNotFoundError(
        f"話者分離モデル '{model_id}' がローカルにありません。"
        f"ネットワーク接続時に `hf download {model_id}` で事前取得してください。"
    )


def _select_device(requested: str, torch_module: Any) -> str:
    """Resolve CPU/CUDA/XPU after a minimal real accelerator probe."""
    if requested == "auto":
        if _torch_cuda_usable(torch_module, 0):
            return "cuda:0"
        if _torch_xpu_usable(torch_module, 0):
            return "xpu:0"
        if torch_module.cuda.is_available():
            logging.getLogger(__name__).info("PyTorch CUDA を初期化できないため CPU を使用します。")
        xpu = getattr(torch_module, "xpu", None)
        if xpu is not None and xpu.is_available():
            logging.getLogger(__name__).warning(
                "PyTorch XPU を初期化できないため CPU へフォールバックします。"
            )
        return "cpu"
    if requested == "cuda":
        requested = "cuda:0"
    if requested == "xpu":
        requested = "xpu:0"
    if requested == "cpu":
        return requested
    if requested.startswith("cuda:"):
        try:
            index = int(requested.partition(":")[2])
        except ValueError:
            raise BackendUnavailableError(f"不正な CUDA デバイス指定です: {requested}") from None
        if not _torch_cuda_usable(torch_module, index):
            raise BackendUnavailableError(
                f"明示指定された cuda:{index} を PyTorch で初期化できません。"
                "自動フォールバックは行いません。"
            )
        return f"cuda:{index}"
    if requested.startswith("xpu:"):
        profile = os.environ.get("UTTERAN_PROFILE", "").casefold()
        if profile and profile != "intel":
            raise BackendUnavailableError(
                f"xpu は intel プロファイルでのみ利用できます (現在: {profile})。"
                "`setup.ps1 -Profile intel` を実行してください。"
            )
        try:
            index = int(requested.partition(":")[2])
        except ValueError:
            raise BackendUnavailableError(f"不正な XPU デバイス指定です: {requested}") from None
        if not _torch_xpu_usable(torch_module, index):
            raise BackendUnavailableError(
                f"明示指定された xpu:{index} を PyTorch で初期化できません。"
                "intel プロファイルとIntel GPUドライバーを確認してください。"
                "自動フォールバックは行いません。"
            )
        return f"xpu:{index}"
    raise BackendUnavailableError(f"pyannote が対応していないデバイスです: {requested}")


def _apply_debug_memory_fraction(torch_module: Any, device: str) -> None:
    """Constrain an accelerator allocator for destructive OOM verification only."""
    raw = os.environ.get("UTTERAN_DEBUG_ACCELERATOR_MEMORY_FRACTION")
    if raw is None or not device.startswith(("cuda", "xpu")):
        return
    try:
        fraction = float(raw)
        if not 0.0 < fraction <= 1.0:
            raise ValueError
        index = int(device.partition(":")[2] or "0")
        allocator = torch_module.xpu if device.startswith("xpu") else torch_module.cuda
        allocator.set_per_process_memory_fraction(fraction, index)
    except (AttributeError, TypeError, ValueError) as exc:
        raise ConfigurationError(
            "UTTERAN_DEBUG_ACCELERATOR_MEMORY_FRACTION は0超1以下で指定してください。"
        ) from exc


def _torch_cuda_usable(torch_module: Any, index: int) -> bool:
    """Verify PyTorch CUDA with a minimal kernel, host copy, and synchronization."""
    try:
        if (
            index < 0
            or not torch_module.cuda.is_available()
            or index >= torch_module.cuda.device_count()
        ):
            return False
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            probe = torch_module.ones(1, device=f"cuda:{index}")
            result = (probe + 1).cpu()
            torch_module.cuda.synchronize(index)
        if float(result.item()) != 2.0:
            return False
        del probe, result
        return True
    except Exception:
        return False


def _torch_xpu_usable(torch_module: Any, index: int) -> bool:
    """Verify PyTorch XPU with a minimal kernel, host copy, and synchronization."""
    try:
        xpu = getattr(torch_module, "xpu", None)
        if xpu is None or index < 0 or not xpu.is_available() or index >= xpu.device_count():
            return False
        probe = torch_module.ones(1, device=f"xpu:{index}")
        result = (probe + 1).cpu()
        xpu.synchronize(index)
        if float(result.item()) != 2.0:
            return False
        del probe, result
        return True
    except Exception:
        return False


def _load_pcm_waveform(audio_path: Path) -> dict[str, Any]:
    """Load normalized PCM16 WAV without relying on TorchCodec's ffmpeg linkage."""
    try:
        with wave.open(str(audio_path), "rb") as audio_file:
            channels = audio_file.getnchannels()
            sample_width = audio_file.getsampwidth()
            sample_rate = audio_file.getframerate()
            frames = audio_file.readframes(audio_file.getnframes())
    except (OSError, wave.Error) as exc:
        raise AudioDecodeError(f"正規化済み WAV を読み込めません: {exc}") from None
    if (channels, sample_width, sample_rate) != (1, 2, 16_000):
        raise AudioDecodeError(
            "話者分離への入力は 16 kHz / mono / PCM 16bit WAV である必要があります。"
        )

    import torch

    samples = torch.frombuffer(bytearray(frames), dtype=torch.int16).to(torch.float32)
    return {"waveform": (samples / 32768.0).unsqueeze(0), "sample_rate": sample_rate}


def _annotation_to_turns(annotation: Any) -> list[SpeakerTurn]:
    """Convert a pyannote Annotation without exposing it to callers."""
    return [
        SpeakerTurn(float(turn.start), float(turn.end), str(speaker))
        for turn, _, speaker in annotation.itertracks(yield_label=True)
    ]


def _raise_backend_error(operation: str, error: Exception, *, device: str = "") -> None:
    """Translate pyannote/Torch errors into stable public exceptions.

    The original exception is logged first and chained, and its short cause plus
    the log location are appended so users can report what failed (bugfix-k).
    """
    hint = record_backend_failure(PyannoteBackend.name, operation, error).user_hint()
    detail = str(error).casefold()
    if isinstance(error, MemoryError) or any(
        marker in detail
        for marker in (
            "out of memory",
            "cuda_error_out_of_memory",
            "bad allocation",
            "bad_alloc",
            "not enough memory",
            "insufficient memory",
            "cannot allocate memory",
        )
    ):
        if device.startswith("xpu") or any(
            marker in detail for marker in ("xpu", "sycl", "level zero")
        ):
            raise VramExhaustedError(
                f"{operation}中に XPU の共有メモリが不足しました。Arc内蔵GPUはシステムRAMを"
                f"共有します。CPUを指定するか、他のプロセスのRAM使用量を減らしてください。{hint}"
            ) from error
        if device.startswith("cpu"):
            raise VramExhaustedError(
                f"{operation}中にシステムRAMが不足しました。"
                f"他のアプリを終了するか、話者分離を省略してください。{hint}"
            ) from error
        raise VramExhaustedError(
            f"{operation}中に VRAM が不足しました。"
            f"CPU を指定するか、他の GPU 使用量を減らしてください。{hint}"
        ) from error
    if any(name in detail for name in ("cuda", "cudnn", "cublas")):
        raise BackendUnavailableError(
            f"{operation}で CUDA を初期化できません。"
            f"PyTorch、CUDA、NVIDIA ドライバーを確認してください。{hint}"
        ) from error
    if any(name in detail for name in ("xpu", "sycl", "level zero")):
        raise BackendUnavailableError(
            f"{operation}で XPU を初期化できません。intelプロファイル、PyTorch XPU、"
            f"Intel GPUドライバーを確認してください。{hint}"
        ) from error
    raise BackendUnavailableError(
        f"pyannote の{operation}に失敗しました。"
        f"モデル、入力音声、実行デバイスを確認してください。{hint}"
    ) from error
