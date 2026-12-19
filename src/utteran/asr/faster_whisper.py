"""faster-whisper ASR backend for CPU and NVIDIA CUDA."""

from __future__ import annotations

import gc
import importlib.util
import logging
import time
from pathlib import Path
from typing import Any, ClassVar

from pydantic import ValidationError

from utteran.asr.base import ASRBackend
from utteran.ctranslate2_compute import compute_type_accepted
from utteran.devices import (
    attest_cuda_identities,
    preload_ctranslate2_cuda_libraries,
    register_cuda_dll_directories,
    select_faster_whisper_device,
    suppress_torch_import,
)
from utteran.diagnostics import record_diagnostic
from utteran.errors import (
    BackendUnavailableError,
    CancelledError,
    ComputeTypeMismatchError,
    ModelNotFoundError,
    VramExhaustedError,
)
from utteran.logging import BackendFailureRecord, record_backend_failure, structured_event
from utteran.models.manager import find_runtime_model
from utteran.types import (
    ASROptions,
    CancelToken,
    DeviceInfo,
    ProgressCallback,
    ProgressEvent,
    Segment,
    TranscriptionResult,
    Word,
)
from utteran_contracts.diagnostics import (
    AsrRuntimeDiagnostic,
    compute_type_class,
    device_kind_class,
)


class FasterWhisperBackend(ASRBackend):
    """Convert faster-whisper values at the backend boundary."""

    name: ClassVar[str] = "faster-whisper"

    def __init__(self, *, local_only: bool = False) -> None:
        self._local_only = local_only
        self._model: Any | None = None
        self._model_id = ""
        self._device = ""
        # #128: the replica's own compute type and the runtime's supported types (last load).
        self.effective_compute_type: str | None = None
        self.supported_compute_types: tuple[str, ...] | None = None

    @classmethod
    def is_available(cls) -> bool:
        """Return false instead of leaking an optional-import exception."""
        return importlib.util.find_spec("faster_whisper") is not None

    @classmethod
    def available_devices(cls) -> list[DeviceInfo]:
        """Report CPU and each CUDA device visible to CTranslate2."""
        devices = [DeviceInfo(id="cpu", kind="cpu", name="CPU")]
        if not cls.is_available():
            return []
        try:
            register_cuda_dll_directories()
            with suppress_torch_import():
                import ctranslate2

            count = int(ctranslate2.get_cuda_device_count())
            # Names only when every ordinal is attested by UUID in this process (H2C-ADD-02).
            attested = attest_cuda_identities(count)
            for index in range(count):
                name = attested[index][0] if attested is not None else f"NVIDIA CUDA {index}"
                devices.append(DeviceInfo(id=f"cuda:{index}", kind="cuda", name=name))
        except Exception:
            pass
        return devices

    def load(self, model_id: str, device: str, compute_type: str) -> None:
        """Load a locally available CTranslate2 model without implicit downloads."""
        if not self.is_available():
            raise BackendUnavailableError(
                "faster-whisper が導入されていません。`uv sync` を実行してください。"
            )
        register_cuda_dll_directories()
        import_started = time.perf_counter()
        with suppress_torch_import() as suppressed_torch:
            from faster_whisper import WhisperModel
        import_duration = time.perf_counter() - import_started
        structured_event(
            "asr_ctranslate2_import_completed",
            backend=self.name,
            duration_seconds=round(import_duration, 3),
            torch_import_suppressed=suppressed_torch,
        )

        selection = select_faster_whisper_device(device, compute_type)
        runtime_model: Path | None
        if self._local_only:
            directory = Path(model_id)
            if not directory.is_absolute() or not all(
                (directory / part).is_file()
                for part in (
                    "model.bin",
                    "tokenizer.json",
                    "config.json",
                    "preprocessor_config.json",
                )
            ):
                raise ModelNotFoundError("managed faster-whisper model incomplete")
            runtime_model = directory
        else:
            runtime_model = find_runtime_model(self.name, model_id)
        model_source = str(runtime_model) if runtime_model is not None else model_id
        selected_device = selection.device
        device_index = selection.device_index
        selected_compute_type = selection.compute_type
        supported_compute = selection.supported_compute_types
        cpu_threads = 0
        num_workers = 1
        if selection.note:
            logging.getLogger(__name__).info(selection.note)
        if selected_device == "cuda":
            preloaded = preload_ctranslate2_cuda_libraries()
            structured_event(
                "asr_cuda_libraries_preloaded", backend=self.name, libraries=list(preloaded)
            )
        load_started = time.perf_counter()
        try:
            self._model = WhisperModel(
                model_source,
                device=selected_device,
                device_index=device_index,
                compute_type=selected_compute_type,
                cpu_threads=cpu_threads,
                num_workers=num_workers,
                local_files_only=self._local_only or not Path(model_source).exists(),
            )
        except Exception as exc:
            if device == "auto" and selected_device == "cuda" and not _is_model_error(exc):
                cuda_failure = record_backend_failure(
                    self.name, "CUDA 初期化", exc, level=logging.WARNING
                )
                logging.getLogger(__name__).warning(
                    "CUDA でモデルを初期化できないため CPU へフォールバックします。%s",
                    cuda_failure.user_hint(),
                )
                fallback = select_faster_whisper_device("cpu", compute_type)
                selected_device = fallback.device
                device_index = fallback.device_index
                selected_compute_type = fallback.compute_type
                supported_compute = fallback.supported_compute_types
                try:
                    self._model = WhisperModel(
                        model_source,
                        device=selected_device,
                        device_index=device_index,
                        compute_type=selected_compute_type,
                        cpu_threads=cpu_threads,
                        num_workers=num_workers,
                        local_files_only=not Path(model_source).exists(),
                    )
                except Exception as fallback_error:
                    _raise_load_error(
                        model_id,
                        selected_device,
                        fallback_error,
                        record_backend_failure(self.name, "モデル読み込み", fallback_error),
                    )
            else:
                _raise_load_error(
                    model_id,
                    selected_device,
                    exc,
                    record_backend_failure(self.name, "モデル読み込み", exc),
                )
        # #128: what the replica reports, never the request copied over (None: not readable).
        replica = getattr(self._model, "model", None)
        observed_compute = getattr(replica, "compute_type", None)
        effective_compute = observed_compute if isinstance(observed_compute, str) else None
        if self._local_only:
            if self._model is None or replica is None:
                raise BackendUnavailableError("CTranslate2 model did not load")
            if replica.device != selected_device or (
                selected_device == "cuda" and tuple(replica.device_index) != (device_index,)
            ):
                self.unload()
                raise BackendUnavailableError("CTranslate2 runtime route mismatch")
            if not compute_type_accepted(
                selected_device, selected_compute_type, effective_compute, supported_compute
            ):
                structured_event(
                    "asr_compute_type_rejected",
                    level=logging.WARNING,
                    backend=self.name,
                    device=selected_device,
                    requested_compute_type=selected_compute_type,
                    effective_compute_type=effective_compute,
                )
                _record_runtime(
                    selected_device,
                    device_index,
                    selected_compute_type,
                    effective_compute,
                    accepted=False,
                )
                self.unload()
                raise ComputeTypeMismatchError(
                    "CTranslate2 compute type mismatch: requested "
                    f"{selected_compute_type}, loaded {effective_compute or 'unknown'}"
                )
        load_duration = time.perf_counter() - load_started
        self._model_id = model_id
        self._device = f"cuda:{device_index}" if selected_device == "cuda" else selected_device
        self.effective_compute_type = effective_compute
        self.supported_compute_types = supported_compute
        _record_runtime(
            selected_device, device_index, selected_compute_type, effective_compute, accepted=True
        )
        structured_event(
            "asr_backend_resolved",
            backend=self.name,
            model=model_id,
            device=self._device,
            compute_type=selected_compute_type,
            requested_compute_type=compute_type,
            effective_compute_type=effective_compute,
            cpu_threads=cpu_threads,
            num_workers=num_workers,
            load_duration_seconds=round(load_duration, 3),
            fallback_allowed=device == "auto",
        )

    def transcribe(
        self,
        audio_path: Path,
        options: ASROptions,
        progress: ProgressCallback | None = None,
        cancel: CancelToken | None = None,
    ) -> TranscriptionResult:
        """Run ASR and eagerly convert the lazy generator to common dataclasses."""
        if self._model is None:
            raise BackendUnavailableError("faster-whisper モデルが読み込まれていません。")
        if cancel is not None:
            cancel.raise_if_cancelled()
        if progress is not None:
            progress(ProgressEvent("asr", 0.0, None, "文字起こしを開始します"))

        transcribe_started = time.perf_counter()
        try:
            backend_segments, info = self._model.transcribe(
                str(audio_path),
                language=options.language,
                initial_prompt=options.initial_prompt,
                vad_filter=options.vad_filter,
                beam_size=options.beam_size,
                condition_on_previous_text=options.condition_on_previous_text,
                word_timestamps=options.word_timestamps,
            )
            duration = float(info.duration)
            segments: list[Segment] = []
            for backend_segment in backend_segments:
                if cancel is not None:
                    cancel.raise_if_cancelled()
                words = [
                    Word(
                        start=float(word.start),
                        end=float(word.end),
                        text=str(word.word),
                        probability=(
                            None
                            if getattr(word, "probability", None) is None
                            else float(word.probability)
                        ),
                    )
                    for word in (backend_segment.words or [])
                ]
                segment = Segment(
                    start=float(backend_segment.start),
                    end=float(backend_segment.end),
                    text=str(backend_segment.text),
                    words=words,
                )
                segments.append(segment)
                if progress is not None:
                    progress(
                        ProgressEvent(
                            "asr",
                            min(segment.end, duration),
                            duration,
                            "文字起こし中",
                        )
                    )
        except CancelledError:
            raise
        except Exception as exc:
            _raise_inference_error(
                exc,
                record_backend_failure(self.name, "推論", exc, sensitive=(options.initial_prompt,)),
            )

        transcribe_duration = time.perf_counter() - transcribe_started
        structured_event(
            "asr_transcribe_completed",
            backend=self.name,
            device=self._device,
            audio_duration_seconds=round(duration, 3),
            transcribe_duration_seconds=round(transcribe_duration, 3),
            realtime_factor=(
                round(duration / transcribe_duration, 3) if transcribe_duration else None
            ),
            segment_count=len(segments),
            vad_filter=options.vad_filter,
        )
        if progress is not None:
            progress(ProgressEvent("asr", duration, duration, "文字起こしが完了しました"))
        return TranscriptionResult(
            segments=segments,
            language=str(info.language),
            duration=duration,
            backend=self.name,
            model_id=self._model_id,
            device=self._device,
        )

    def unload(self) -> None:
        """Release the CTranslate2 model reference."""
        self._model = None
        gc.collect()


def _raise_load_error(
    model_id: str, device: str, error: Exception, record: BackendFailureRecord
) -> None:
    """Translate expected model, CUDA library, and memory failures.

    ``record`` is the already-logged original exception; its short cause and log
    location are appended so users can report what actually failed.
    """
    detail = str(error).casefold()
    hint = record.user_hint()
    if _is_model_error(error):
        raise ModelNotFoundError(
            f"ASR モデル '{model_id}' をローカルで読み込めません。"
            "モデルは暗黙にダウンロードしません。"
            "`utteran models download faster-whisper:<モデルID>` で取得するか、"
            f"ローカルモデルパスを指定してください。{hint}"
        ) from error
    if "out of memory" in detail or "cuda_error_out_of_memory" in detail:
        raise VramExhaustedError(
            "モデル読み込み中に VRAM が不足しました。CPU または小さいモデルを指定してください。"
            f"{hint}"
        ) from error
    if device == "cuda":
        raise BackendUnavailableError(
            "CUDA バックエンドを初期化できません。CUDA 12、cuDNN 9、cuBLAS と "
            f"NVIDIA ドライバーを確認してください。{hint}"
        ) from error
    raise BackendUnavailableError(
        "faster-whisper モデルを初期化できません。"
        f"モデル形式、compute_type、実行デバイスを確認してください。{hint}"
    ) from error


def _is_model_error(error: Exception) -> bool:
    """Identify failures caused by an absent or incomplete local model."""
    detail = str(error).casefold()
    return any(
        marker in detail
        for marker in (
            "appropriate cached snapshot",
            "invalid model size",
            "local_files_only",
            "not cached",
            "not found",
            "unable to open file",
        )
    )


def _raise_inference_error(error: Exception, record: BackendFailureRecord) -> None:
    """Translate runtime failures, keeping the logged cause visible and chained."""
    detail = str(error).casefold()
    hint = record.user_hint()
    if "out of memory" in detail or "cuda_error_out_of_memory" in detail:
        raise VramExhaustedError(
            f"文字起こし中に VRAM が不足しました。CPU または小さいモデルを指定してください。{hint}"
        ) from error
    raise BackendUnavailableError(
        "faster-whisper の推論に失敗しました。入力音声、モデル、実行デバイスを確認してください。"
        f"{hint}"
    ) from error


def _record_runtime(
    device: str, index: int | None, requested: object, effective: object, *, accepted: bool
) -> None:
    """Typed attempt observation of the #128 precision decision (worker revision 3)."""
    kind = device_kind_class(device)
    try:
        observation = AsrRuntimeDiagnostic(
            device_kind=kind,
            device_index=index if kind == "cuda" and isinstance(index, int) else None,
            requested_compute_type=compute_type_class(requested),
            effective_compute_type=compute_type_class(effective),
            compute_check="accepted" if accepted else "rejected",
        )
    except ValidationError:  # a diagnostic never fails the load it describes
        return
    record_diagnostic(observation)
