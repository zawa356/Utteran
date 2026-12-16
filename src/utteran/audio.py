"""Audio extraction and normalization through an external ffmpeg executable."""

from __future__ import annotations

import errno
import shutil
import subprocess
import tempfile
from contextlib import suppress
from pathlib import Path
from typing import Literal

from utteran.diagnostics import record_diagnostic
from utteran.errors import (
    AudioDecodeError,
    ChildExitUnconfirmedError,
    FfmpegNotFoundError,
    InputFileNotFoundError,
)
from utteran.types import CancelToken, ProgressCallback, ProgressEvent
from utteran_contracts.diagnostics import FFmpegDiagnostic
from utteran_paths import resolve_data_paths


def find_ffmpeg(configured_path: Path | None = None) -> Path:
    """Find ffmpeg in config, PATH, then the application data bundle directory."""
    if configured_path is not None and configured_path.is_file():
        return configured_path

    from_path = shutil.which("ffmpeg")
    if from_path:
        return Path(from_path)

    bundled_dir = resolve_data_paths().ffmpeg_bin
    for executable_name in ("ffmpeg.exe", "ffmpeg"):
        candidate = bundled_dir / executable_name
        if candidate.is_file():
            return candidate

    record_diagnostic(FFmpegDiagnostic(status="missing"))
    raise FfmpegNotFoundError


def ffmpeg_version(path: Path, *, capture: bool) -> subprocess.CompletedProcess[str]:
    """Run a bounded, non-writing startup check with no media input."""
    return subprocess.run(
        [str(path), "-version"],
        check=False,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
        stderr=subprocess.PIPE if capture else subprocess.DEVNULL,
        text=True,
        timeout=5,
    )


def ffmpeg_startup_issue() -> Literal["ffmpeg_missing", "ffmpeg_unavailable"] | None:
    """Check the worker's PATH/bundle lookup without asserting any input can decode."""
    try:
        executable = find_ffmpeg()
    except FfmpegNotFoundError:
        return "ffmpeg_missing"
    try:
        if ffmpeg_version(executable, capture=False).returncode == 0:
            return None
    except (OSError, subprocess.SubprocessError):
        pass
    return "ffmpeg_unavailable"


def build_ffmpeg_command(ffmpeg_path: Path, input_path: Path, output_path: Path) -> list[str]:
    """Build the deterministic 16 kHz mono PCM16 normalization command."""
    return [
        str(ffmpeg_path),
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-y",
        "-i",
        str(input_path),
        "-vn",
        "-acodec",
        "pcm_s16le",
        "-ar",
        "16000",
        "-ac",
        "1",
        str(output_path),
    ]


def normalize_audio(
    input_path: Path,
    output_path: Path,
    *,
    ffmpeg_path: Path | None = None,
    progress: ProgressCallback | None = None,
    cancel: CancelToken | None = None,
) -> Path:
    """Extract and normalize one media file to 16 kHz mono PCM16 WAV."""
    if not input_path.is_file():
        raise InputFileNotFoundError(f"入力ファイルが見つかりません: {input_path}")
    executable = find_ffmpeg(ffmpeg_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    if cancel is not None:
        cancel.raise_if_cancelled()
    if progress is not None:
        progress(ProgressEvent("audio", 0.0, 1.0, "音声を抽出しています"))

    with tempfile.NamedTemporaryFile(
        prefix=".utteran-",
        suffix=".wav",
        dir=output_path.parent,
        delete=False,
    ) as temporary_file:
        temporary_path = Path(temporary_file.name)
    process: subprocess.Popen[bytes] | None = None
    try:
        process = subprocess.Popen(
            build_ffmpeg_command(executable, input_path, temporary_path),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        while True:
            if cancel is not None and cancel.is_cancelled:
                _stop_process(process)
                record_diagnostic(
                    FFmpegDiagnostic(status="cancelled", returncode=process.returncode)
                )
                cancel.raise_if_cancelled()
            try:
                _, stderr = process.communicate(timeout=0.2)
                break
            except subprocess.TimeoutExpired:
                continue

        if process.returncode != 0:
            # The exit code alone does not identify a cause (corrupt input, unsupported
            # codec, killed child, ...); record it without claiming one.
            record_diagnostic(
                FFmpegDiagnostic(status="decode_failed", returncode=process.returncode)
            )
            detail = _last_error_line(stderr.decode("utf-8", errors="replace"))
            suffix = f" ffmpeg: {detail}" if detail else ""
            raise AudioDecodeError(f"音声をデコードできません: {input_path.name}.{suffix}")
        if not temporary_path.is_file() or temporary_path.stat().st_size == 0:
            # status stays decode_failed for compatibility; output_empty separates it
            # from a non-zero exit.
            record_diagnostic(
                FFmpegDiagnostic(
                    status="decode_failed", returncode=process.returncode, output_empty=True
                )
            )
            raise AudioDecodeError(f"ffmpeg が空の音声を生成しました: {input_path.name}")
        temporary_path.replace(output_path)
        record_diagnostic(FFmpegDiagnostic(status="completed", returncode=process.returncode))
    except KeyboardInterrupt:
        if process is not None and process.poll() is None:
            _stop_process(process)
        raise
    except OSError as exc:
        if process is not None and process.poll() is None:
            _stop_process(process)
        record_diagnostic(
            FFmpegDiagnostic(
                status="launch_failed" if process is None else "failed",
                returncode=process.returncode if process is not None else None,
                # Only an OSError before the child exists is a launch error.
                launch_error=_launch_error_class(exc) if process is None else None,
            )
        )
        raise AudioDecodeError(f"ffmpeg を実行できません: {exc}") from None
    finally:
        # Windows may deny unlink while an unconfirmed child holds the file.
        # Preserve the failure (especially its recovery classification).
        with suppress(OSError):
            temporary_path.unlink(missing_ok=True)

    if progress is not None:
        progress(ProgressEvent("audio", 1.0, 1.0, "音声抽出が完了しました"))
    return output_path


def _launch_error_class(exc: OSError) -> Literal["not_found", "permission", "other"]:
    """Classify an OSError by type/errno only; never its message or path."""
    if isinstance(exc, FileNotFoundError) or exc.errno == errno.ENOENT:
        return "not_found"
    if isinstance(exc, PermissionError) or exc.errno in {errno.EACCES, errno.EPERM}:
        return "permission"
    return "other"


def _stop_process(process: subprocess.Popen[bytes]) -> None:
    """Terminate ffmpeg, escalating only when it does not stop promptly."""
    try:
        process.terminate()
        process.wait(timeout=2.0)
        return
    except (OSError, subprocess.TimeoutExpired):
        if process.poll() is not None:
            return
    try:
        process.kill()
        process.wait(timeout=5.0)
    except (OSError, subprocess.TimeoutExpired):
        if process.poll() is None:
            record_diagnostic(FFmpegDiagnostic(status="child_exit_unconfirmed"))
            raise ChildExitUnconfirmedError("FFmpeg child exit unconfirmed") from None


def _last_error_line(stderr: str) -> str:
    """Return a bounded, useful ffmpeg diagnostic line."""
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    return lines[-1][:500] if lines else ""
