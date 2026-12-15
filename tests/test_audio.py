from __future__ import annotations

import errno
import subprocess
from pathlib import Path

import pytest

from utteran import audio
from utteran.audio import build_ffmpeg_command, ffmpeg_startup_issue, find_ffmpeg, normalize_audio
from utteran.diagnostics import capture_diagnostics
from utteran.errors import AudioDecodeError, FfmpegNotFoundError, InputFileNotFoundError


def test_configured_ffmpeg_has_highest_priority(tmp_path: Path) -> None:
    configured = tmp_path / "ffmpeg-custom"
    configured.touch()

    assert find_ffmpeg(configured) == configured


def test_ffmpeg_missing_has_actionable_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("utteran.audio.shutil.which", lambda _name: None)
    monkeypatch.setattr("utteran_paths.user_data_dir", lambda _name: str(tmp_path))

    with pytest.raises(FfmpegNotFoundError, match="PATH"):
        find_ffmpeg()


def test_command_normalizes_to_pcm16_16khz_mono(tmp_path: Path) -> None:
    command = build_ffmpeg_command(Path("ffmpeg"), tmp_path / "video.mp4", tmp_path / "audio.wav")

    assert command[command.index("-acodec") + 1] == "pcm_s16le"
    assert command[command.index("-ar") + 1] == "16000"
    assert command[command.index("-ac") + 1] == "1"
    assert "-vn" in command


def test_missing_input_is_reported_before_ffmpeg_lookup(tmp_path: Path) -> None:
    with pytest.raises(InputFileNotFoundError, match="入力ファイル"):
        normalize_audio(tmp_path / "missing.mp4", tmp_path / "audio.wav")


@pytest.mark.parametrize(("returncode", "expected"), [(0, None), (7, "ffmpeg_unavailable")])
def test_ffmpeg_startup_is_bounded_and_does_not_decode(monkeypatch, tmp_path, returncode, expected):
    executable = tmp_path / "ffmpeg"
    monkeypatch.setattr(audio, "find_ffmpeg", lambda: executable)

    def run(command, **kwargs):
        assert command == [str(executable), "-version"]
        assert kwargs["stdin"] == kwargs["stdout"] == kwargs["stderr"] == subprocess.DEVNULL
        assert kwargs["timeout"] == 5
        return subprocess.CompletedProcess(command, returncode)

    monkeypatch.setattr(subprocess, "run", run)
    assert ffmpeg_startup_issue() == expected


@pytest.mark.parametrize(
    ("launched", "status"), [(False, "launch_failed"), (True, "decode_failed")]
)
def test_ffmpeg_launch_and_decode_failures_are_distinct(monkeypatch, tmp_path, launched, status):
    source = tmp_path / "fixture.wav"
    source.touch()
    monkeypatch.setattr(audio, "find_ffmpeg", lambda _: tmp_path / "ffmpeg")

    class FailedDecode:
        returncode = 7

        def communicate(self, *, timeout):
            return b"", b"synthetic private error detail"

    def launch(*args, **kwargs):
        if not launched:
            raise OSError("synthetic private startup error")
        return FailedDecode()

    monkeypatch.setattr(subprocess, "Popen", launch)
    observations = []
    with capture_diagnostics(observations.append), pytest.raises(AudioDecodeError):
        normalize_audio(source, tmp_path / "out.wav")
    assert observations[-1].status == status
    assert observations[-1].returncode == (7 if launched else None)
    assert "private" not in observations[-1].model_dump_json()


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (FileNotFoundError(2, "synthetic private"), "not_found"),
        (PermissionError(13, "synthetic private"), "permission"),
        (OSError(errno.ENOENT, "synthetic private"), "not_found"),
        (OSError(errno.EACCES, "synthetic private"), "permission"),
        (OSError(errno.E2BIG, "synthetic private"), "other"),
        (OSError("synthetic private"), "other"),
    ],
)
def test_ffmpeg_launch_error_is_an_errno_class_only(monkeypatch, tmp_path, error, expected):
    source = tmp_path / "fixture.wav"
    source.touch()
    monkeypatch.setattr(audio, "find_ffmpeg", lambda _: tmp_path / "ffmpeg")

    def launch(*args, **kwargs):
        raise error

    monkeypatch.setattr(subprocess, "Popen", launch)
    observations = []
    with capture_diagnostics(observations.append), pytest.raises(AudioDecodeError):
        normalize_audio(source, tmp_path / "out.wav")
    assert observations[-1].status == "launch_failed"
    assert observations[-1].launch_error == expected
    assert observations[-1].output_empty is None
    assert "private" not in observations[-1].model_dump_json()


def test_ffmpeg_empty_output_sets_flag_and_keeps_decode_failed(monkeypatch, tmp_path):
    source = tmp_path / "fixture.wav"
    source.touch()
    monkeypatch.setattr(audio, "find_ffmpeg", lambda _: tmp_path / "ffmpeg")

    class EmptyOutput:
        returncode = 0

        def communicate(self, *, timeout):
            return b"", b""

    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: EmptyOutput())
    observations = []
    with capture_diagnostics(observations.append), pytest.raises(AudioDecodeError):
        normalize_audio(source, tmp_path / "out.wav")
    assert observations[-1].status == "decode_failed"
    assert observations[-1].returncode == 0
    assert observations[-1].output_empty is True
    assert observations[-1].launch_error is None


def test_ffmpeg_nonzero_exit_does_not_claim_output_state(monkeypatch, tmp_path):
    source = tmp_path / "fixture.wav"
    source.touch()
    monkeypatch.setattr(audio, "find_ffmpeg", lambda _: tmp_path / "ffmpeg")

    class Failed:
        returncode = 9

        def communicate(self, *, timeout):
            return b"", b"synthetic"

    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: Failed())
    observations = []
    with capture_diagnostics(observations.append), pytest.raises(AudioDecodeError):
        normalize_audio(source, tmp_path / "out.wav")
    assert (observations[-1].returncode, observations[-1].output_empty) == (9, None)


def test_oserror_after_ffmpeg_exited_is_not_a_launch_error(monkeypatch, tmp_path):
    # H2-C review: a failed move of the finished output is not an FFmpeg launch error.
    source = tmp_path / "fixture.wav"
    source.touch()
    monkeypatch.setattr(audio, "find_ffmpeg", lambda _: tmp_path / "ffmpeg")

    class Finished:
        returncode = 0

        def __init__(self, command, **_kwargs):
            Path(command[-1]).write_bytes(b"RIFF synthetic")

        def communicate(self, *, timeout):
            return b"", b""

        def poll(self):
            return 0

    def refuse_move(self, target):
        raise PermissionError(errno.EACCES, "synthetic private lock")

    monkeypatch.setattr(subprocess, "Popen", Finished)
    monkeypatch.setattr(Path, "replace", refuse_move)
    observations = []
    with capture_diagnostics(observations.append), pytest.raises(AudioDecodeError):
        normalize_audio(source, tmp_path / "out.wav")
    assert observations[-1].status == "failed"
    assert observations[-1].launch_error is None
