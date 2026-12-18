"""Synthetic stage backends for tests and the explicit D0/D1-A PoC only.

They read the real WAV header (so time bases are real) but produce fixed labelled text
and turns; results always report backend ``synthetic`` and can never pass for product
inference. The stage runner exposes them only when the launcher set
``UTTERAN_STAGE_SYNTHETIC=1``. The model ID selects a behaviour used by the abnormal-path
tests (crash, hang, invalid result, stray output, OOM, descendant process, and a child
that holds the GIL in native code so that none of its Python threads can run).
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
import wave
from pathlib import Path
from typing import ClassVar

from utteran.asr.base import ASRBackend
from utteran.diarization.base import DiarizationBackend
from utteran.errors import VramExhaustedError
from utteran.types import (
    ASROptions,
    CancelToken,
    DeviceInfo,
    DiarizationOptions,
    DiarizationResult,
    ProgressCallback,
    ProgressEvent,
    Segment,
    SpeakerTurn,
    TranscriptionResult,
    Word,
)

MODELS = frozenset(
    {
        "synthetic",
        "synthetic-noisy",
        "synthetic-crash",
        "synthetic-silent-exit",
        "synthetic-invalid",
        "synthetic-oom",
        "synthetic-hang",
        "synthetic-stubborn",
        "synthetic-descendant",
        "synthetic-leak",
        "synthetic-native-gil",
    }
)


def _duration(audio_path: Path) -> float:
    with wave.open(str(audio_path), "rb") as wav:
        return wav.getnframes() / wav.getframerate()


def _hold_gil_in_native_code() -> None:
    """Block in a C call that keeps the GIL (``ctypes.PyDLL`` never releases it).

    No Python thread of this process (the stage control thread included) runs again,
    the same as a native inference call that never returns to Python. Only the OS can
    stop the process.
    """
    import ctypes

    while True:
        if sys.platform == "win32":
            ctypes.PyDLL("kernel32").Sleep(0xFFFFFFFF)  # INFINITE
        else:
            ctypes.PyDLL(None).pause()


def _heartbeat() -> None:
    """Advances while Python threads can run; a frozen value shows the GIL is held."""
    beat = 0
    while True:
        beat += 1
        Path("heartbeat").write_text(str(beat), encoding="ascii")
        time.sleep(0.02)


def _behave(model: str, cancel: CancelToken | None) -> None:
    """Abnormal behaviours; a no-op for the plain ``synthetic`` model."""
    if model == "synthetic-noisy":
        # Library chatter on fd 1/2 must never reach the protocol pipe.
        print("stray stdout " * 1000)
        print("stray stderr " * 1000, file=sys.stderr)
        os.write(1, b"raw fd1 chatter\n" * 1000)
    elif model == "synthetic-crash":
        os._exit(3)
    elif model == "synthetic-silent-exit":
        os._exit(0)  # exit code 0 without a completed record is still a failure
    elif model == "synthetic-oom":
        raise VramExhaustedError("synthetic OOM")
    elif model in {
        "synthetic-hang",
        "synthetic-stubborn",
        "synthetic-descendant",
        "synthetic-leak",
        "synthetic-native-gil",
    }:
        if model in {"synthetic-descendant", "synthetic-leak", "synthetic-native-gil"}:
            child = subprocess.Popen(
                [sys.executable, "-c", "import time; time.sleep(120)"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            # The working directory is the parent-chosen private stage root.
            Path("stage.pid").write_text(str(os.getpid()), encoding="ascii")
            Path("descendant.pid").write_text(str(child.pid), encoding="ascii")
        if model == "synthetic-leak":
            return  # completes normally but leaves a live descendant behind
        if model == "synthetic-native-gil":
            threading.Thread(target=_heartbeat, daemon=True).start()
            time.sleep(0.2)  # let the heartbeat show that Python threads ran
            Path("native.started").write_text("1", encoding="ascii")
            _hold_gil_in_native_code()
        while True:
            if model == "synthetic-hang" and cancel is not None:
                cancel.raise_if_cancelled()
            time.sleep(0.05)


class SyntheticASR(ASRBackend):
    name: ClassVar[str] = "synthetic"

    def __init__(self) -> None:
        self._model: str | None = None
        self._device = "cpu"

    @classmethod
    def is_available(cls) -> bool:
        return True

    @classmethod
    def available_devices(cls) -> list[DeviceInfo]:
        return [DeviceInfo("cpu", "cpu", "synthetic")]

    def load(self, model_id: str, device: str, compute_type: str) -> None:
        if model_id not in MODELS:
            raise ValueError("unknown synthetic model")
        self._model, self._device = model_id, device

    def transcribe(
        self,
        audio_path: Path,
        options: ASROptions,
        progress: ProgressCallback | None = None,
        cancel: CancelToken | None = None,
    ) -> TranscriptionResult:
        assert self._model is not None
        duration = _duration(audio_path)
        _behave(self._model, cancel)
        half = round(duration / 2, 3)
        segments = [
            Segment(0.0, half, "合成 前半", [Word(0.0, half, "合成", 0.9)]),
            Segment(
                half, round(duration, 3), "合成 後半", [Word(half, round(duration, 3), "後半")]
            ),
        ]
        if self._model == "synthetic-invalid":
            segments[0] = Segment(half, 0.0, "逆転")
        if not options.word_timestamps:
            for segment in segments:
                segment.words = []
        if progress is not None:
            progress(ProgressEvent("asr", 1.0, 1.0, "synthetic"))
        return TranscriptionResult(
            segments=segments,
            language=options.language or "ja",
            duration=duration,
            backend=self.name,
            model_id=self._model,
            device=self._device,
        )

    def unload(self) -> None:
        self._model = None


class SyntheticDiarization(DiarizationBackend):
    name: ClassVar[str] = "synthetic"

    def __init__(self) -> None:
        self._model: str | None = None
        self._device = "cpu"

    @classmethod
    def is_available(cls) -> bool:
        return True

    @classmethod
    def available_devices(cls) -> list[DeviceInfo]:
        return [DeviceInfo("cpu", "cpu", "synthetic")]

    def load(self, model_id: str, device: str) -> None:
        if model_id not in MODELS:
            raise ValueError("unknown synthetic model")
        self._model, self._device = model_id, device

    def diarize(
        self,
        audio_path: Path,
        options: DiarizationOptions,
        progress: ProgressCallback | None = None,
        cancel: CancelToken | None = None,
    ) -> DiarizationResult:
        assert self._model is not None
        duration = round(_duration(audio_path), 3)
        _behave(self._model, cancel)
        half = round(duration / 2, 3)
        turns = [SpeakerTurn(0.0, half, "SPEAKER_00"), SpeakerTurn(half, duration, "SPEAKER_01")]
        if self._model == "synthetic-invalid":
            turns[0] = SpeakerTurn(half, 0.0, "SPEAKER_00")
        return DiarizationResult(
            turns=turns,
            exclusive_turns=list(turns),
            num_speakers=2,
            backend=self.name,
            model_id=self._model,
            device=self._device,
        )

    def unload(self) -> None:
        self._model = None
