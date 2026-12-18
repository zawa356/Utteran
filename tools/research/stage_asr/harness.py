"""Research/test-only harness: one D1-B ASR stage request in one child process (#112).

Not a product path and not the D1-A launcher: no job, manifest, DB or calibration, no
venv provisioning, no process-tree proof (that stays utteran.stages.launcher's). It exists
to show the parent/child split of ``utteran.stages.real_asr.prepare_asr_stage``:

* the parent side imports only the standard library (no inference dependency);
* the private context (canonical model ID, managed roots, GPU binding, frozen Config) goes
  to the child on standard input only, never in argv or the environment;
* the child validates, loads, transcribes and unloads through ``runner._run`` and answers
  with one JSON record per line on a private copy of stdout (fd 1/2 go to the null device).

``--synthetic-runtime`` (tests only) replaces CTranslate2's ``WhisperModel`` and the device
probe with a fake that reads the real WAV header; it never passes for inference.

Manual CPU run with an explicit local model directory (nothing is downloaded here)::

    uv run python tools/research/stage_asr/harness.py --run request.json context.json
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

_ENVIRONMENT = ("PATH", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL")


def child_command(python: Path, *, synthetic_runtime: bool) -> list[str]:
    command = [str(python), "-I", str(Path(__file__).resolve()), "--child"]
    return [*command, "--synthetic-runtime"] if synthetic_runtime else command


def child_environment() -> dict[str, str]:
    """Allowlist only: no UTTERAN_*, HF/token or CUDA visibility value is inherited."""
    return {name: os.environ[name] for name in _ENVIRONMENT if name in os.environ}


def run_child(
    python: Path,
    request: dict[str, Any],
    context: dict[str, Any],
    *,
    synthetic_runtime: bool = False,
    timeout: float = 300.0,
) -> tuple[int, list[dict[str, Any]]]:
    """Parent side: send one request with its private context, return (exit code, records)."""
    completed = subprocess.run(
        child_command(python, synthetic_runtime=synthetic_runtime),
        input=json.dumps({"request": request, "context": context}).encode("utf-8"),
        capture_output=True,
        env=child_environment(),
        timeout=timeout,
        check=False,
    )
    records = [json.loads(line) for line in completed.stdout.splitlines() if line.strip()]
    return completed.returncode, records


def _install_synthetic_runtime() -> None:
    import wave
    from types import SimpleNamespace

    import faster_whisper

    import utteran.asr.faster_whisper as adapter
    from utteran.devices import FasterWhisperSelection

    class SyntheticWhisperModel:
        def __init__(self, source: str, **kwargs: Any) -> None:
            self.source = source
            self.model = SimpleNamespace(
                device=kwargs["device"], device_index=[kwargs["device_index"]], compute_type="int8"
            )

        def transcribe(self, audio: str, **options: Any) -> tuple[Any, Any]:
            with wave.open(audio, "rb") as wav:
                duration = wav.getnframes() / wav.getframerate()
            word = SimpleNamespace(start=0.0, end=duration, word="synthetic", probability=1.0)
            segment = SimpleNamespace(start=0.0, end=duration, text="synthetic", words=[word])
            return iter([segment]), SimpleNamespace(duration=duration, language="ja")

    faster_whisper.WhisperModel = SyntheticWhisperModel  # type: ignore[misc]
    adapter.select_faster_whisper_device = (  # type: ignore[assignment]
        lambda device, compute: FasterWhisperSelection("cpu", 0, compute, None, None)
    )


def child(synthetic_runtime: bool) -> int:
    data = json.loads(sys.stdin.buffer.read())
    protocol = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8")
    with open(os.devnull, "wb") as sink:
        os.dup2(sink.fileno(), 1)
        os.dup2(sink.fileno(), 2)
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")

    def emit(kind: str, **payload: Any) -> None:
        protocol.write(json.dumps({"type": kind, **payload}) + "\n")
        protocol.flush()

    from utteran.config import Config
    from utteran.stages.contract import StageRequest
    from utteran.stages.real_asr import prepare_asr_stage
    from utteran.stages.runner import _run, error_code
    from utteran.types import CancelToken

    if synthetic_runtime:
        _install_synthetic_runtime()
    try:
        request = StageRequest.model_validate(data["request"])
        context = data["context"]
        identity = context.get("cuda_identity")
        with prepare_asr_stage(
            request,
            config=Config.model_validate(context["config"]),
            model_id=context["model_id"],
            native_root=Path(context["native_root"]) if context.get("native_root") else None,
            model_root=Path(context["model_root"]) if context.get("model_root") else None,
            cuda_identity=None if identity is None else (str(identity[0]), str(identity[1])),
        ) as backend:
            result = _run(request, backend, CancelToken(), emit)
        emit("stage_completed", result=result)
        return 0
    except Exception as exc:
        emit("stage_error", code=str(error_code(exc)))
        return 1
    finally:
        protocol.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--child", action="store_true")
    parser.add_argument("--synthetic-runtime", action="store_true")
    parser.add_argument("--run", nargs=2, metavar=("REQUEST_JSON", "CONTEXT_JSON"))
    args = parser.parse_args()
    if args.child:
        return child(args.synthetic_runtime)
    if args.run:
        request, context = (json.loads(Path(p).read_text(encoding="utf-8")) for p in args.run)
        code, records = run_child(Path(sys.executable), request, context)
        for record in records:
            result = record.get("result")
            if isinstance(result, dict):  # counts only: no transcript text on the console
                record = {**record, "result": {"segments": len(result.get("segments", ()))}}
            print(json.dumps(record))
        return code
    parser.error("--child or --run is required")
    return 2


if __name__ == "__main__":
    sys.exit(main())
