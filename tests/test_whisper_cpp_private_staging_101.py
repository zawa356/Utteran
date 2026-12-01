"""#101: private whisper.cpp staging under aliased / Unicode TEMP roots.

Real-hardware failure (Intel Windows, PR #102): ``native_inference`` failed with
``ValueError ... is not in the subpath of`` until TEMP/TMP pointed at a dedicated ASCII
directory. Cause: ``build_command`` resolves the staged VAD path (``_resolve_vad_model``:
``Path.resolve()``), while the other staged children and the private cwd keep the lexical
``tempfile`` spelling. When TEMP is an alias of its target - a Windows 8.3 short name, a
junction, a symlinked TMPDIR - the resolved VAD path is no longer under the lexical root.

These tests build real aliases where the platform allows it. An alias that cannot be
created on the runner is reported as a skip whose reason starts with ``NOT_RUN`` (never a
pass). The synthetic native runner below replaces only the native process: staging,
command building, the private relative arguments and the boundary checks are the product
code.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import utteran.asr.whisper_cpp as whisper_cpp
from utteran.asr.whisper_cpp import WhisperCppBackend
from utteran.config import WhisperCppConfig
from utteran.errors import BackendUnavailableError
from utteran.models.catalog import get_model
from utteran.types import ASROptions

MODEL_KEY = "whisper-cpp:base"


def _private_relative(path: Path, root: Path) -> Path:
    return whisper_cpp._private_relative(path, root)  # type: ignore[attr-defined,no-any-return]


VAD_FILE = "ggml-silero-v6.2.0.bin"


def _use_temp_root(monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    """Point TEMP/TMP/TMPDIR at ``root`` exactly as the OS environment would."""
    for name in ("TMPDIR", "TEMP", "TMP"):
        monkeypatch.setenv(name, str(root))
    monkeypatch.setattr(tempfile, "tempdir", None)
    assert tempfile.gettempdir() == os.path.abspath(str(root))


def _models(tmp_path: Path) -> tuple[Path, Path]:
    model_dir = tmp_path / "models-日本語" / "whisper-base"
    model_dir.mkdir(parents=True)
    (model_dir / "ggml-base.bin").write_bytes(b"model")
    for suffix in ("xml", "bin"):
        (model_dir / f"ggml-base-encoder-openvino.{suffix}").write_bytes(b"ir")
    vad_dir = tmp_path / "models-日本語" / "silero"
    vad_dir.mkdir(parents=True)
    (vad_dir / VAD_FILE).write_bytes(b"vad")
    return model_dir, vad_dir


def _backend(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    private: bool,
    vad: bool,
    variant: str = "vulkan",
) -> WhisperCppBackend:
    model_dir, vad_dir = _models(tmp_path)

    class Manager:
        def __init__(self, *args: Any) -> None:
            del args

        def managed_path(self, entry: Any) -> Path:
            assert entry.artifact_filename == VAD_FILE
            return vad_dir

    monkeypatch.setattr(whisper_cpp, "ModelManager", Manager)
    monkeypatch.setattr(
        whisper_cpp, "resolve_data_paths", lambda: SimpleNamespace(models=tmp_path / "unused")
    )
    settings = WhisperCppConfig(
        variant=variant,
        vad=vad,
        vad_model=None if private else vad_dir / VAD_FILE,
    )
    backend = WhisperCppBackend(settings, private_model=(MODEL_KEY, model_dir) if private else None)
    backend._entry = get_model(MODEL_KEY)
    backend._model_path = model_dir / "ggml-base.bin"
    backend._executable = tmp_path / "whisper-cli"
    backend._variant = variant
    backend._device = variant
    return backend


class _NativeRunner:
    """Stands in for the native process: checks what it would open, writes the JSON."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def __call__(
        self,
        command: list[str],
        variant: str,
        progress: Any,
        cancel: Any,
        *,
        private_cwd: Path | None = None,
    ) -> str:
        del progress, cancel
        base = private_cwd if private_cwd is not None else Path()
        opened = {}
        for flag in ("-m", "-f", "--vad-model"):
            if flag in command:
                argument = Path(command[command.index(flag) + 1])
                assert (base / argument).is_file(), flag
                opened[flag] = argument
        output = Path(command[command.index("-of") + 1])
        (base / output).with_suffix(".json").write_text(
            json.dumps({"transcription": [], "result": {"language": "ja"}}), encoding="utf-8"
        )
        staged = sorted(p.name for p in (base / "model").iterdir()) if private_cwd else []
        self.calls.append(
            {
                "command": list(command),
                "cwd": private_cwd,
                "opened": opened,
                "variant": variant,
                "staged_model": staged,
            }
        )
        return ""


def _run(backend: WhisperCppBackend, monkeypatch: pytest.MonkeyPatch, audio: Path) -> _NativeRunner:
    runner = _NativeRunner()
    monkeypatch.setattr(whisper_cpp, "_run_process", runner)
    monkeypatch.setattr(whisper_cpp, "_private_route", lambda _stderr, _variant: ("x", "y"))
    backend.transcribe(audio, ASROptions(language="ja"))
    assert len(runner.calls) == 1
    return runner


def _audio(tmp_path: Path) -> Path:
    audio = tmp_path / "input-音声.wav"
    audio.write_bytes(b"RIFF synthetic")
    return audio


def _assert_private_arguments(call: dict[str, Any], root: Path, *, vad: bool) -> None:
    command = call["command"]
    cwd = call["cwd"]
    # The private cwd keeps the lexical TEMP spelling (8.3 / junction / symlink alias).
    assert cwd is not None and str(cwd).startswith(str(root))
    for flag in ("-m", "-f", "-of") + (("--vad-model",) if vad else ()):
        argument = Path(command[command.index(flag) + 1])
        assert not argument.is_absolute() and ".." not in argument.parts, flag
    assert command[command.index("-m") + 1] == str(Path("model") / "ggml-base.bin")
    assert command[command.index("-f") + 1] == "audio.wav"
    if vad:
        assert command[command.index("--vad-model") + 1] == str(Path("vad-model") / VAD_FILE)
    else:
        assert "--vad-model" not in command and "--vad" not in command
    # No absolute path (the account name may be in it) travels to the native child.
    assert not any(str(root) in part for part in command[1:])


# --------------------------------------------------------------------------- aliases


def _symlink_alias(tmp_path: Path) -> tuple[Path, Path]:
    target = tmp_path / "real-temp"
    target.mkdir()
    alias = tmp_path / "alias-temp"
    try:
        alias.symlink_to(target, target_is_directory=True)
    except (OSError, NotImplementedError) as error:
        pytest.skip(f"NOT_RUN: symlink alias not creatable here ({type(error).__name__})")
    return alias, target


def _junction_alias(tmp_path: Path) -> tuple[Path, Path]:
    if os.name != "nt":
        pytest.skip("NOT_RUN: directory junctions exist only on Windows")
    target = tmp_path / "real-temp-junction"
    target.mkdir()
    alias = tmp_path / "junction-temp"
    created = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(alias), str(target)],
        capture_output=True,
        check=False,
    )
    if created.returncode != 0 or not alias.is_dir():
        pytest.skip("NOT_RUN: junction alias not creatable on this runner")
    return alias, target


def _short_name_alias(tmp_path: Path) -> tuple[Path, Path]:
    """A real Windows 8.3 short name of a long, non-ASCII directory (the reported shape)."""
    if os.name != "nt":
        pytest.skip("NOT_RUN: 8.3 short names exist only on Windows")
    import ctypes

    target = tmp_path / "Utteran 一時フォルダ long directory name"
    target.mkdir()
    buffer = ctypes.create_unicode_buffer(1024)
    length = ctypes.windll.kernel32.GetShortPathNameW(str(target), buffer, len(buffer))  # type: ignore[attr-defined]
    short = Path(buffer.value) if 0 < length < len(buffer) else None
    if short is None or os.path.normcase(str(short)) == os.path.normcase(str(target)):
        pytest.skip("NOT_RUN: 8.3 short names are not generated on this volume")
    assert short.is_dir()
    return short, target


_ALIASES = {
    "symlink": _symlink_alias,
    "junction": _junction_alias,
    "short-name": _short_name_alias,
}


@pytest.mark.parametrize("vad", [True, False], ids=["vad", "novad"])
@pytest.mark.parametrize("alias_kind", sorted(_ALIASES))
def test_private_staging_under_an_aliased_temp_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, alias_kind: str, vad: bool
) -> None:
    alias, target = _ALIASES[alias_kind](tmp_path)
    # Precondition of the original failure: resolving a child changes its spelling.
    probe = alias / "probe"
    probe.write_bytes(b"")
    assert probe.resolve() != probe and probe.resolve().parent == target.resolve()
    backend = _backend(tmp_path, monkeypatch, private=True, vad=vad)
    _use_temp_root(monkeypatch, alias)

    runner = _run(backend, monkeypatch, _audio(tmp_path))

    _assert_private_arguments(runner.calls[0], alias, vad=vad)


@pytest.mark.parametrize("variant", ["vulkan", "openvino_vulkan", "openvino"])
def test_private_staging_under_a_unicode_temp_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, variant: str
) -> None:
    root = tmp_path / "一時 ユーザー"
    root.mkdir()
    backend = _backend(tmp_path, monkeypatch, private=True, vad=True, variant=variant)
    _use_temp_root(monkeypatch, root)

    call = _run(backend, monkeypatch, _audio(tmp_path)).calls[0]

    _assert_private_arguments(call, root, vad=True)
    assert ("--no-gpu" in call["command"]) is (variant == "openvino")
    assert set(call["staged_model"]) >= {
        "ggml-base.bin",
        "ggml-base-encoder-openvino.xml",
        "ggml-base-encoder-openvino.bin",
    }


@pytest.mark.parametrize("alias_kind", sorted(_ALIASES))
def test_non_private_route_is_unchanged_under_an_aliased_temp_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, alias_kind: str
) -> None:
    alias, _target = _ALIASES[alias_kind](tmp_path)
    backend = _backend(tmp_path, monkeypatch, private=False, vad=True)
    _use_temp_root(monkeypatch, alias)
    audio = _audio(tmp_path)

    call = _run(backend, monkeypatch, audio).calls[0]

    command = call["command"]
    assert call["cwd"] is None
    # Legacy CLI route: absolute arguments, as before this fix (no relative rewrite).
    assert command[command.index("-f") + 1] == str(audio)
    assert Path(command[command.index("-m") + 1]).is_absolute()
    assert Path(command[command.index("--vad-model") + 1]).is_absolute()
    assert "--no-gpu" not in command


# --------------------------------------------------------------------------- boundary


def _root(tmp_path: Path) -> Path:
    root = tmp_path / "private-root"
    (root / "vad-model").mkdir(parents=True)
    (root / "vad-model" / VAD_FILE).write_bytes(b"vad")
    return root


def test_private_relative_accepts_only_a_child_built_from_the_same_root(tmp_path: Path) -> None:
    root = _root(tmp_path)
    child = root / "vad-model" / VAD_FILE

    assert _private_relative(child, root) == Path("vad-model") / VAD_FILE


@pytest.mark.parametrize(
    "make",
    [
        pytest.param(lambda root, out: out, id="outside"),
        pytest.param(lambda root, out: root / ".." / out.name, id="dotdot"),
        pytest.param(lambda root, out: root, id="root-itself"),
        pytest.param(lambda root, out: root / "vad-model", id="directory"),
        pytest.param(lambda root, out: root / "missing.bin", id="missing"),
    ],
)
def test_private_relative_refuses_paths_outside_or_not_a_staged_file(
    tmp_path: Path, make: Any
) -> None:
    root = _root(tmp_path)
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"x")

    with pytest.raises(BackendUnavailableError) as raised:
        _private_relative(make(root, outside), root)

    assert str(raised.value) == "private staging path outside root"
    assert str(tmp_path) not in str(raised.value)


def _symlink_or_skip(link: Path, target: Path, *, directory: bool) -> None:
    try:
        link.symlink_to(target, target_is_directory=directory)
    except (OSError, NotImplementedError) as error:
        pytest.skip(f"NOT_RUN: symlink not creatable here ({type(error).__name__})")


def test_private_relative_refuses_a_staged_directory_that_points_outside(tmp_path: Path) -> None:
    root = tmp_path / "private-root"
    root.mkdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / VAD_FILE).write_bytes(b"vad")
    _symlink_or_skip(root / "vad-model", elsewhere, directory=True)

    with pytest.raises(BackendUnavailableError, match=r"^private staging path outside root$"):
        _private_relative(root / "vad-model" / VAD_FILE, root)


def test_private_relative_refuses_a_staged_file_link(tmp_path: Path) -> None:
    root = _root(tmp_path)
    (root / "vad-model" / VAD_FILE).unlink()
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"vad")
    _symlink_or_skip(root / "vad-model" / VAD_FILE, outside, directory=False)

    with pytest.raises(BackendUnavailableError, match=r"^private staging path outside root$"):
        _private_relative(root / "vad-model" / VAD_FILE, root)


def test_private_transcribe_refuses_a_staged_vad_outside_the_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = _backend(tmp_path, monkeypatch, private=True, vad=True)
    root = tmp_path / "temp-root"
    root.mkdir()
    _use_temp_root(monkeypatch, root)
    outside = tmp_path / "outside-vad"
    real_stage = whisper_cpp._stage_model

    def hijacked(source: Path, directory: Path) -> Path:
        if directory.name == "vad-model":
            # A staged child that escapes the private root must never reach the child.
            outside.mkdir()
            (outside / source.name).write_bytes(b"vad")
            _symlink_or_skip(directory, outside, directory=True)
            return directory / source.name
        return real_stage(source, directory)

    monkeypatch.setattr(whisper_cpp, "_stage_model", hijacked)
    runner = _NativeRunner()
    monkeypatch.setattr(whisper_cpp, "_run_process", runner)

    with pytest.raises(BackendUnavailableError) as raised:
        backend.transcribe(_audio(tmp_path), ASROptions(language="ja"))

    assert str(raised.value) == "private staging path outside root"
    assert runner.calls == []


def test_private_vad_argument_ignores_the_resolved_spelling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Platform-independent model of the 8.3 case: the resolved VAD spelling differs."""
    backend = _backend(tmp_path, monkeypatch, private=True, vad=True)
    root = tmp_path / "temp-root"
    root.mkdir()
    _use_temp_root(monkeypatch, root)
    elsewhere = tmp_path / "LONGNA~1"

    def resolved_elsewhere(settings: WhisperCppConfig) -> Path:
        assert settings.vad_model is not None
        return elsewhere / settings.vad_model.name  # what a long-name resolve would print

    monkeypatch.setattr(whisper_cpp, "_resolve_vad_model", resolved_elsewhere)

    call = _run(backend, monkeypatch, _audio(tmp_path)).calls[0]

    assert call["command"][call["command"].index("--vad-model") + 1] == str(
        Path("vad-model") / VAD_FILE
    )
