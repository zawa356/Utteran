"""Test-only synthetic inference injection into the real worker and pipeline."""

import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[2]))
import utteran.pipeline
from test_application import SyntheticASR, normalize
from utteran import worker_runtime
from utteran.errors import ChildExitUnconfirmedError
from utteran.worker import main

mode = sys.argv[1]


class Backend(SyntheticASR):
    def transcribe(self, audio_path, options, progress=None, cancel=None):
        os.write(1, b"PRIVATE_PROMPT backend stdout /private/input\n")
        os.write(2, b"PRIVATE_PROMPT backend stderr hf_synthetic123\n")
        if mode == "error":
            raise RuntimeError("PRIVATE_PROMPT backend error")
        if mode == "child_unconfirmed":
            raise ChildExitUnconfirmedError("PRIVATE_PROMPT native error")
        if mode in {"diagnostics", "diagnostics_error"}:
            # What the real faster-whisper load and GPU check record (no GPU here).
            from utteran.asr.faster_whisper import _record_runtime
            from utteran.devices import _identity_result

            _identity_result("asr", "matched")
            _record_runtime("cuda", 0, "int8", "int8_float32", accepted=True)
        if mode == "cancel":
            while not cancel.is_cancelled:
                time.sleep(0.01)
            cancel.raise_if_cancelled()
        return super().transcribe(audio_path, options, progress, cancel)


class Diarization:
    name = "synthetic-diarization"

    def load(self, model_id, device):
        pass

    def diarize(self, audio_path, options, progress=None, cancel=None):
        from utteran.devices import _identity_result
        from utteran.types import DiarizationResult, SpeakerTurn

        _identity_result("diarization", "mismatch" if mode == "diagnostics_error" else "matched")
        if mode == "diagnostics_error":
            raise RuntimeError("PRIVATE_PROMPT diarization error")
        turn = SpeakerTurn(0.0, 1.0, "SPEAKER_00")
        return DiarizationResult([turn], [turn], 1, self.name, "synthetic", "cpu")

    def unload(self):
        pass


backend = Backend()
if mode in {"diagnostics", "diagnostics_error"}:
    import types

    fake = types.ModuleType("utteran.diarization.pyannote")
    fake.PyannoteBackend = lambda offline: Diarization()
    sys.modules["utteran.diarization.pyannote"] = fake

utteran.pipeline.normalize_audio = normalize
worker_runtime.create_asr_backend = lambda *a, **kw: backend
worker_runtime.offline_preflight = lambda cfg: None
sys.argv = ["utteran.worker", "--protocol", "1"]
os._exit(main())
