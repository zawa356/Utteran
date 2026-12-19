"""whisper.cpp ASR backend using the Phase 3a native manifest."""

from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
import wave
from enum import Enum, auto
from pathlib import Path
from typing import Any, ClassVar, Literal, cast, get_args

from utteran.asr.base import ASRBackend
from utteran.asr.whisper_cpp_words import has_dtw_timestamps, tokens_to_words
from utteran.config import WhisperCppConfig
from utteran.diagnostics import diagnostics_enabled, record_diagnostic
from utteran.errors import (
    BackendUnavailableError,
    CancelledError,
    ChildExitUnconfirmedError,
    ModelNotFoundError,
    VramExhaustedError,
)
from utteran.logging import mask_secrets, structured_event, write_raw_subprocess_log
from utteran.models.catalog import ModelEntry, get_model
from utteran.models.manager import ModelManager
from utteran.native import NativeBuilder, resolve_native_dir, resolve_runtime_library_dirs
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
from utteran_contracts.diagnostics import NativeDiagnostic, NativeInputsDiagnostic, Route
from utteran_contracts.engines import NativeVariant
from utteran_paths import resolve_data_paths

_PROGRESS = re.compile(r"progress\s*=\s*(\d{1,3})%")
_PIPE_DRAIN_TIMEOUT = 5.0
_WAV_OBSERVATION_FRAMES = 16_000 * 30
_EXPECTED_ROUTES: dict[str, tuple[Route, Route]] = {
    "vulkan": ("vulkan", "vulkan"),
    "openvino_vulkan": ("openvino-gpu", "vulkan"),
    "openvino": ("openvino-gpu", "cpu"),
}
_OBSERVED_ROUTES: dict[str, Route] = {
    "Vulkan0": "vulkan",
    "OpenVINO-GPU": "openvino-gpu",
    "CPU": "cpu",
}
_VAD_SEGMENTS = re.compile(
    r"whisper_vad_segments_from_probs: Final speech segments after filtering: ([0-9]{1,9})"
)
_INPUT_TOO_SHORT = re.compile(
    r"whisper_full_with_state: input is too short - [0-9]{1,9} ms < 100 ms\."
    r" consider padding the input audio with silence"
)


class _StderrEnd(Enum):
    EOF = auto()
    FAILED = auto()


_OPENVINO_FAILURE_MARKERS = (
    "in openvino encoder compile routine",
    "openvino encoder init failed",
    "failed to initialize openvino",
)
_OPENVINO_SUCCESS_MARKERS = (
    "loading openvino model from",
    "openvino model loaded",
    "openvino encoder initialized",
    "openvino encoder init succeeded",
)


class WhisperCppBackend(ASRBackend):
    """Run one whisper-cli process per normalized input file."""

    name: ClassVar[str] = "whisper-cpp"

    def __init__(
        self,
        settings: WhisperCppConfig | None = None,
        *,
        allow_fallback: bool | None = None,
        private_model: tuple[str, Path] | None = None,
        private_roots: tuple[Path, Path] | None = None,
    ) -> None:
        # D1-B (#112): a stage child does not inherit UTTERAN_DATA_ROOT, so it passes the
        # managed ``(native root, model root)`` explicitly. Only together with a private
        # model; the default and B3 calls (no roots) resolve the data root exactly as before.
        if private_roots is not None and (
            private_model is None or not all(root.is_absolute() for root in private_roots)
        ):
            raise BackendUnavailableError("whisper.cpp private roots require a private model")
        self.settings = settings or WhisperCppConfig()
        self._private_model = private_model
        self._private_roots = private_roots
        self.observed_route: tuple[str, str] | None = None
        self._allow_fallback = private_model is None and (
            self.settings.variant == "auto" if allow_fallback is None else allow_fallback
        )
        self._entry: ModelEntry | None = None
        self._model_path: Path | None = None
        self._executable: Path | None = None
        self._variant = ""
        self._device = ""
        self._backends: dict[str, Any] = {}
        self._builder: NativeBuilder | None = None
        self._manifest: dict[str, Any] = {}
        self._fallback_attempted = False
        self._runtime_sha256: str | None = None
        self._hardware_sha256: str | None = None

    @classmethod
    def is_available(cls) -> bool:
        status = NativeBuilder(resolve_native_dir()).status()
        runnable = status.get("runnable")
        return isinstance(runnable, dict) and any(bool(value) for value in runnable.values())

    @classmethod
    def available_devices(cls) -> list[DeviceInfo]:
        status = NativeBuilder(resolve_native_dir()).status()
        runnable = status.get("runnable")
        if not isinstance(runnable, dict):
            return []
        return [
            DeviceInfo(name, "cpu" if name == "cpu" else "other", name)
            for name in ("cpu", "openvino", "vulkan", "openvino_vulkan")
            if runnable.get(name)
        ]

    def load(self, model_id: str, device: str, compute_type: str) -> None:
        del compute_type
        try:
            entry = get_model(
                self._private_model[0] if self._private_model else model_id, backend=self.name
            )
        except Exception:
            raise ModelNotFoundError(
                f"whisper.cppモデルがカタログにありません: {model_id}"
            ) from None
        directory = (
            self._private_model[1]
            if self._private_model is not None
            else ModelManager().find_installed(entry)[0]
        )
        if directory is None or not entry.artifact_filename:
            raise ModelNotFoundError(
                f"モデル未導入: {entry.key}。"
                f"`utteran models download {entry.key}`を実行してください。"
            )
        model_path = directory / entry.artifact_filename
        builder = NativeBuilder(
            self._private_native_root() if self._private_model is not None else resolve_native_dir()
        )
        manifest = builder.load_manifest()
        backends = manifest.get("backends")
        if not isinstance(backends, dict):
            raise BackendUnavailableError(
                "ネイティブビルドがありません。`utteran native build`を実行してください。"
            )
        requested = self.settings.variant if self.settings.variant != "auto" else device
        if requested == "auto":
            requested = _choose_variant(backends)
        backend = backends.get(requested)
        executable = _runnable_executable(builder, manifest, requested, backend)
        if executable is None:
            raise BackendUnavailableError(
                f"whisper.cpp構成を利用できません: {requested}。"
                f"`utteran native build --variant {requested}`を実行してください。"
            )
        self._entry = entry
        self._model_path = model_path
        self._executable = executable
        self._builder = builder
        self._manifest = manifest
        self._variant = requested
        self._device = requested
        self._backends = backends
        self._fallback_attempted = False
        if self._private_model is not None:
            from utteran.capabilities.fingerprints import native_fingerprints

            if builder.worker_executable(manifest, requested) != self._executable:
                raise BackendUnavailableError("whisper.cpp private executable unavailable")
            self._runtime_sha256, self._hardware_sha256 = native_fingerprints(
                requested, os.environ.get("UTTERAN_PROFILE", "")
            )
            if self._runtime_sha256 is None or self._hardware_sha256 is None:
                raise BackendUnavailableError("native GPU identity unavailable")
            if (
                requested not in {"vulkan", "openvino", "openvino_vulkan"}
                or not model_path.is_file()
            ):
                raise BackendUnavailableError("whisper.cpp worker route unavailable")
            if requested in {"openvino", "openvino_vulkan"} and not all(
                model_path.with_name(f"{model_path.stem}-encoder-openvino.{ext}").is_file()
                for ext in ("xml", "bin")
            ):
                raise ModelNotFoundError("OpenVINO encoder model missing")
            return
        structured_event(
            "asr_backend_resolved",
            backend=self.name,
            variant=requested,
            executable=str(self._executable),
            model=str(self._model_path),
            fallback_allowed=self._allow_fallback,
        )

    def transcribe(
        self,
        audio_path: Path,
        options: ASROptions,
        progress: ProgressCallback | None = None,
        cancel: CancelToken | None = None,
    ) -> TranscriptionResult:
        if self._entry is None or self._model_path is None or self._executable is None:
            raise BackendUnavailableError("whisper.cppバックエンドがloadされていません。")
        if cancel is not None:
            cancel.raise_if_cancelled()
        # An unreaped Windows child can keep staged files open. A cleanup error
        # must never replace the exception that tells the worker to retain ownership.
        with tempfile.TemporaryDirectory(
            prefix="utteran-whisper-cpp-", ignore_cleanup_errors=True
        ) as temporary:
            temporary_path = Path(temporary)
            output_prefix = temporary_path / "result"
            staged_model = _stage_model(self._model_path, temporary_path / "model")
            staged_vad: Path | None = None
            run_settings = self.settings
            if run_settings.vad:
                if self._private_model is None:
                    resolved_vad = _resolve_vad_model(self.settings)
                else:
                    vad_entry = get_model("whisper-cpp-vad:silero-v6.2.0")
                    resolved_vad = ModelManager(self._private_model_root()).managed_path(
                        vad_entry
                    ) / (vad_entry.artifact_filename or "")
                    if not resolved_vad.is_file():
                        resolved_vad = None
                if resolved_vad is None:
                    if self._private_model is not None:
                        self._record_inputs(audio_path, run_settings, options, None)
                        raise ModelNotFoundError("Silero VAD model missing")
                    logging.getLogger(__name__).warning(
                        "Silero VADモデルが未取得のため、この実行だけVADを無効にします。"
                        "モデル管理またはセットアップウィザードから取得できます。"
                    )
                    run_settings = self.settings.model_copy(update={"vad": False})
                else:
                    staged_vad = _stage_model(resolved_vad, temporary_path / "vad-model")
                    run_settings = self.settings.model_copy(update={"vad_model": staged_vad})
            private = self._private_model is not None
            if private:
                staged_audio = temporary_path / "audio.wav"
                _link_or_copy(audio_path, staged_audio)
                staged_model = _private_relative(staged_model, temporary_path)
            command = build_command(
                self._executable,
                staged_model,
                Path("audio.wav") if private else audio_path,
                Path("result") if private else output_prefix,
                self._entry,
                run_settings,
                self._variant,
                options,
            )
            if private and self._variant == "openvino":
                command.append("--no-gpu")
            if private and "--vad-model" in command:
                # #101: build_command() resolves the VAD path (symlinks, Windows 8.3 short
                # names, junctions), so its absolute form may not share the lexical TEMP
                # root of the other staged children. Bind the staged file we created to the
                # same root instead of deriving the argument from the resolved spelling.
                if staged_vad is None:
                    raise BackendUnavailableError("private staging path outside root")
                index = command.index("--vad-model") + 1
                command[index] = str(_private_relative(staged_vad, temporary_path))
            if private:
                self._record_inputs(staged_audio, run_settings, options, command)
            try:
                if private:
                    stderr = _run_process(
                        command, self._variant, progress, cancel, private_cwd=temporary_path
                    )
                    self.observed_route = _private_route(stderr, self._variant)
                else:
                    stderr = _run_process(command, self._variant, progress, cancel)
            except BackendUnavailableError as error:
                if isinstance(error, ChildExitUnconfirmedError):
                    raise
                fallback = self._fallback_variant(str(error))
                if fallback is None:
                    raise
                logging.getLogger(__name__).warning(
                    "%s初期化失敗のため%sへ1回だけフォールバックします。理由: %s",
                    self._variant,
                    fallback,
                    mask_secrets(str(error)),
                )
                structured_event(
                    "variant_fallback",
                    from_variant=self._variant,
                    to_variant=fallback,
                    reason=type(error).__name__,
                )
                self._variant = fallback
                self._device = fallback
                checked = _runnable_executable(
                    self._builder, self._manifest, fallback, self._backends[fallback]
                )
                if checked is None:
                    raise BackendUnavailableError(
                        f"whisper.cpp構成を利用できません: {fallback}"
                    ) from error
                self._executable = checked
                command = build_command(
                    self._executable,
                    staged_model,
                    audio_path,
                    output_prefix,
                    self._entry,
                    run_settings,
                    fallback,
                    options,
                )
                stderr = _run_process(command, fallback, progress, cancel)
            output_path = output_prefix.with_suffix(".json")
            if not output_path.is_file():
                if private:
                    record_diagnostic(
                        NativeDiagnostic(
                            status="output_invalid", variant=_diagnostic_variant(self._variant)
                        )
                    )
                raise BackendUnavailableError(
                    "whisper-cliがJSONを生成しませんでした"
                    if private
                    else "whisper-cliがJSONを生成しませんでした: "
                    + summarize_subprocess_error(stderr)
                )
            try:
                raw_output = output_path.read_bytes()
            except OSError:
                if private:
                    record_diagnostic(
                        NativeDiagnostic(
                            status="output_invalid", variant=_diagnostic_variant(self._variant)
                        )
                    )
                raise
            try:
                output_text = raw_output.decode("utf-8")
            except UnicodeDecodeError as error:
                if private:
                    record_diagnostic(
                        NativeDiagnostic(
                            status="output_invalid", variant=_diagnostic_variant(self._variant)
                        )
                    )
                    raise BackendUnavailableError("invalid native JSON") from None
                logging.getLogger(__name__).warning(
                    "whisper.cpp JSONの不正UTF-8を置換しました: byte_offset=%d", error.start
                )
                output_text = raw_output.decode("utf-8", errors="replace")
            try:
                data = json.loads(output_text)
            except ValueError:
                if private:
                    record_diagnostic(
                        NativeDiagnostic(
                            status="output_invalid", variant=_diagnostic_variant(self._variant)
                        )
                    )
                raise
        return _convert_result(
            data,
            self._entry,
            self._device,
            options.word_timestamps,
            repetition_limit=self.settings.repetition_limit,
            max_word_duration_seconds=self.settings.max_word_duration_seconds,
        )

    def _private_native_root(self) -> Path:
        roots = self._private_roots
        return resolve_data_paths().native if roots is None else roots[0]

    def _private_model_root(self) -> Path:
        roots = self._private_roots
        return resolve_data_paths().models if roots is None else roots[1]

    def _record_inputs(
        self,
        audio: Path,
        settings: WhisperCppConfig,
        options: ASROptions,
        command: list[str] | None,
    ) -> None:
        if not diagnostics_enabled():
            return
        frames, rate, silent = _observe_wav(audio)
        model_files = [self._model_path] if self._model_path is not None else []
        if model_files and self._variant in {"openvino", "openvino_vulkan"}:
            model = model_files[0]
            model_files.extend(
                model.with_name(f"{model.stem}-encoder-openvino.{extension}")
                for extension in ("xml", "bin")
            )
        record_diagnostic(
            NativeInputsDiagnostic(
                variant=_diagnostic_variant(self._variant),
                vad_enabled="--vad" in command if command is not None else settings.vad,
                vad_asset_present=settings.vad_model is not None if settings.vad else None,
                duration_ms=frames * 1000 // rate if frames is not None and rate else None,
                frames=frames,
                silent=silent,
                sample_rate=rate,
                native_sha256=_observe_file_hash(self._executable),
                runtime_sha256=self._runtime_sha256,
                hardware_sha256=self._hardware_sha256,
                model_identity_sha256=_observe_file_identity(model_files),
                native_libraries_identity_sha256=_observe_libraries(
                    self._executable, self._variant
                ),
                vad_model_sha256=_observe_file_hash(settings.vad_model),
                vad_threshold=settings.vad_threshold if settings.vad else None,
                # No setting exists for min speech/silence duration; the library or
                # binary defaults are not observed here, so they stay None (unknown).
                word_timestamps=options.word_timestamps,
                flash_attention_disabled=("--no-flash-attn" in command) if command else None,
                beam_size=options.beam_size,
                threads=settings.threads or None,
                no_context=settings.no_context,
            )
        )

    def unload(self) -> None:
        self._entry = None
        self._model_path = None
        self._executable = None
        self._backends = {}
        self._fallback_attempted = False
        self._runtime_sha256 = None
        self._hardware_sha256 = None

    def _fallback_variant(self, detail: str) -> str | None:
        if (
            not self._allow_fallback
            or self._fallback_attempted
            or not is_gpu_initialization_failure(detail)
        ):
            return None
        order = ("openvino_vulkan", "vulkan", "openvino")
        try:
            start = order.index(self._variant) + 1
        except ValueError:
            return None
        for name in order[start:]:
            entry = self._backends.get(name)
            if isinstance(entry, dict) and Path(str(entry.get("executable", ""))).is_file():
                self._fallback_attempted = True
                return name
        return None


def build_command(
    executable: Path,
    model: Path,
    audio: Path,
    output_prefix: Path,
    entry: ModelEntry,
    settings: WhisperCppConfig,
    variant: str,
    options: ASROptions,
) -> list[str]:
    """Build only arguments verified against patched whisper.cpp v1.9.2 cli.cpp."""
    command = [
        str(executable),
        "-m",
        str(model),
        "-f",
        str(audio),
        "-l",
        options.language or "auto",
        "-bs",
        str(options.beam_size),
        "-ojf",
        "-of",
        str(output_prefix),
        "-pp",
    ]
    if settings.threads:
        command.extend(["-t", str(settings.threads)])
    if options.initial_prompt:
        command.extend(["--prompt", options.initial_prompt])
    if settings.no_context:
        command.extend(["--max-context", "0"])
    command.extend(
        [
            "--entropy-thold",
            str(settings.entropy_threshold),
            "--logprob-thold",
            str(settings.logprob_threshold),
            "--no-speech-thold",
            str(settings.no_speech_threshold),
            "--temperature",
            str(settings.temperature),
            "--temperature-inc",
            str(settings.temperature_increment),
        ]
    )
    if settings.vad:
        vad_model = _resolve_vad_model(settings)
        if vad_model is not None:
            command.extend(
                [
                    "--vad",
                    "--vad-model",
                    str(vad_model),
                    "--vad-threshold",
                    str(settings.vad_threshold),
                ]
            )
    if variant in {"openvino", "openvino_vulkan"}:
        command.extend(["-oved", "GPU"])
    if variant == "cpu":
        command.append("--no-gpu")
    elif variant in {"vulkan", "openvino_vulkan"}:
        # ggml's Vulkan device 0, not a chosen physical GPU: there is no Vulkan index setting
        # and, with several Vulkan GPUs, diagnostics never name one (H2C-ADD-02). The private
        # path additionally requires one GPU whose name matches the adapter.
        command.extend(["--device", "0"])
    if options.word_timestamps:
        preset = entry.dtw_preset if settings.dtw == "auto" else settings.dtw
        if preset:
            command.extend(["--dtw", preset, "--no-flash-attn"])
    elif os.environ.get("UTTERAN_DEBUG_NO_FLASH_ATTN") == "1":
        # Phase 3dの原因切り分け専用。公開設定にはせず、通常経路へ影響させない。
        command.append("--no-flash-attn")
    return command


def _resolve_vad_model(settings: WhisperCppConfig) -> Path | None:
    if settings.vad_model is not None:
        vad_model = settings.vad_model.expanduser().resolve()
    else:
        vad_entry = get_model("whisper-cpp-vad:silero-v6.2.0")
        installed, _managed = ModelManager().find_installed(vad_entry)
        if installed is None:
            return None
        vad_model = installed / (vad_entry.artifact_filename or "")
    if not vad_model.is_file():
        raise ModelNotFoundError(
            f"whisper.cpp VADモデルが見つかりません: {vad_model}。"
            "`utteran models download whisper-cpp-vad:silero-v6.2.0`で取得できます。"
        )
    return vad_model


def parse_progress(line: str) -> int | None:
    match = _PROGRESS.search(line)
    return None if match is None else min(int(match.group(1)), 100)


def is_gpu_initialization_failure(detail: str) -> bool:
    """Recognize bounded v1.9.2/OpenVINO/Vulkan initialization diagnostics."""
    folded = detail.casefold()
    return any(
        marker in folded
        for marker in (
            "failed to initialize",
            "failed to create",
            "vulkan device",
            "openvino encoder",
            "could not open the file",
            "in openvino encoder compile routine",
        )
    )


def parse_openvino_ir_status(stderr: str) -> bool | None:
    """Classify the centralized whisper.cpp OpenVINO initialization diagnostics."""
    folded = stderr.casefold()
    if any(marker in folded for marker in _OPENVINO_FAILURE_MARKERS):
        return False
    if any(marker in folded for marker in _OPENVINO_SUCCESS_MARKERS):
        return True
    return None


def summarize_subprocess_error(stderr: str) -> str:
    """Keep diagnostic lines while excluding possible recognition output."""
    markers = (
        "error",
        "failed",
        "exception",
        "openvino",
        "vulkan",
        "could not open",
        "not found",
    )
    diagnostics = [
        line.strip()
        for line in stderr.splitlines()
        if any(marker in line.casefold() for marker in markers)
    ]
    return mask_secrets(" | ".join(diagnostics[-5:]) or "詳細はrawログの明示有効化後に確認")


def _diagnostic_variant(variant: str) -> NativeVariant | None:
    return cast(NativeVariant, variant) if variant in get_args(NativeVariant) else None


def _observe_wav(path: Path) -> tuple[int | None, int | None, bool | None]:
    """Inspect a bounded PCM16 mono prefix. A zero prefix alone proves no silence."""
    try:
        with wave.open(str(path), "rb") as source:
            frames = source.getnframes()
            rate = source.getframerate()
            if source.getnchannels() != 1 or source.getsampwidth() != 2:
                return frames, rate, None
            samples = source.readframes(min(frames, _WAV_OBSERVATION_FRAMES))
            if any(samples):
                return frames, rate, False
            return frames, rate, True if len(samples) == frames * 2 else None
    except (OSError, EOFError, ValueError, wave.Error):
        return None, None, None


def _observe_file_hash(path: Path | None) -> str | None:
    if path is None:
        return None
    try:
        with path.open("rb") as asset:
            return hashlib.file_digest(asset, "sha256").hexdigest()
    except OSError:
        return None


def _observe_file_identity(paths: list[Path]) -> str | None:
    if not paths:
        return None
    try:
        identities = []
        for path in paths:
            info = path.stat()
            identities.append((path.name, info.st_size, info.st_mtime_ns, info.st_ctime_ns))
    except OSError:
        return None
    return hashlib.sha256(json.dumps(identities).encode("ascii")).hexdigest()


def _observe_libraries(executable: Path | None, variant: str) -> str | None:
    if executable is None:
        return None
    try:
        paths = [
            path
            for directory in (executable.parent, *resolve_runtime_library_dirs(variant))
            for path in sorted(directory.iterdir())
            if path.suffix.casefold() in {".dll", ".so", ".dylib"} and path.is_file()
        ]
    except OSError:
        return None
    return _observe_file_identity(paths)


def _private_observations(stderr: str, variant: str, returncode: int | None) -> NativeDiagnostic:
    encoders = set(re.findall(r"^utteran encoder (.+)$", stderr, re.MULTILINE))
    decoders = set(re.findall(r"^utteran decoder (.+)$", stderr, re.MULTILINE))
    encoder = (
        _OBSERVED_ROUTES.get(next(iter(encoders)), "unknown") if len(encoders) == 1 else "unknown"
    )
    decoder = (
        _OBSERVED_ROUTES.get(next(iter(decoders)), "unknown") if len(decoders) == 1 else "unknown"
    )
    expected = _EXPECTED_ROUTES.get(variant, (None, None))
    lines = stderr.splitlines()
    counts = re.findall(r"^utteran gpu count (\d{1,3})$", stderr, re.MULTILINE)
    segments = {
        int(match[1]) for line in lines if (match := _VAD_SEGMENTS.fullmatch(line)) is not None
    }
    return NativeDiagnostic(
        status="completed",
        variant=_diagnostic_variant(variant),
        returncode=returncode,
        expected_encoder=expected[0],
        expected_decoder=expected[1],
        observed_encoder=encoder,
        observed_decoder=decoder,
        encoder_markers=len(encoders),
        decoder_markers=len(decoders),
        gpu_count=int(counts[0]) if len(counts) == 1 else None,
        device_markers=len(re.findall(r"^utteran device Vulkan0\|(.+)$", stderr, re.MULTILINE)),
        vad_speech_segments=next(iter(segments)) if len(segments) == 1 else None,
        input_too_short=True if any(_INPUT_TOO_SHORT.fullmatch(line) for line in lines) else None,
    )


def _private_route(stderr: str, variant: str) -> tuple[str, str]:
    observation = _private_observations(stderr, variant, 0)
    encoder = observation.observed_encoder or "unknown"
    decoder = observation.observed_decoder or "unknown"
    route = (encoder, decoder)
    expected = _EXPECTED_ROUTES[variant]
    if route != expected:
        status = "route_unverified"
        if observation.encoder_markers == observation.decoder_markers == 0:
            if observation.vad_speech_segments == 0:
                status = "vad_no_speech"
            elif observation.input_too_short:
                status = "not_executed"
        record_diagnostic(observation.model_copy(update={"status": status}))
        # Fixed vocabulary only (#101): observed vs expected route and marker counts.
        raise BackendUnavailableError(
            f"native route unverified (observed={encoder}/{decoder}, "
            f"expected={expected[0]}/{expected[1]}, encoder_markers={observation.encoder_markers}, "
            f"decoder_markers={observation.decoder_markers})"
        )
    if "vulkan" in expected:
        from utteran.capabilities.fingerprints import windows_display_adapter

        devices = re.findall(r"^utteran device Vulkan0\|(.+)$", stderr, re.MULTILINE)
        adapter = windows_display_adapter()
        name_match = (
            len(devices) == 1
            and adapter is not None
            and devices[0].casefold().strip() == adapter[0].casefold().strip()
        )
        observation = observation.model_copy(
            update={"adapter_available": adapter is not None, "device_identity_match": name_match}
        )
        if "utteran gpu count 1" not in stderr.splitlines() or not name_match:
            record_diagnostic(observation.model_copy(update={"status": "device_unverified"}))
            gpu_count = "unknown" if observation.gpu_count is None else str(observation.gpu_count)
            # Counts and booleans only; adapter names are not repeated here (#101).
            raise BackendUnavailableError(
                "Vulkan device identity unverified ("
                f"gpu_count={gpu_count}, "
                f"vulkan_devices={len(devices)}, windows_adapter={adapter is not None}, "
                f"name_match={name_match})"
            )
    record_diagnostic(observation)
    return route


def _run_process(
    command: list[str],
    variant: str,
    progress: ProgressCallback | None,
    cancel: CancelToken | None,
    *,
    private_cwd: Path | None = None,
) -> str:
    environment = os.environ.copy()
    runtime_dirs = resolve_runtime_library_dirs(variant)
    if runtime_dirs:
        environment["PATH"] = (
            os.pathsep.join(map(str, runtime_dirs)) + os.pathsep + environment.get("PATH", "")
        )
    creationflags = (
        int(getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)) if os.name == "nt" else 0
    )
    private_body = None
    if private_cwd is not None:
        from utteran.capabilities.fingerprints import windows_display_adapter

        adapter = windows_display_adapter()
        if adapter is None:
            record_diagnostic(
                NativeDiagnostic(status="device_unverified", variant=_diagnostic_variant(variant))
            )
            raise BackendUnavailableError("native GPU identity unavailable")
        expected = adapter[0]
        environment.pop("UTTERAN_PRIVATE_NATIVE_LUID", None)
        if variant in {"openvino", "openvino_vulkan"}:
            from utteran.capabilities.windows_gpu import openvino_gpu_identity

            identity = openvino_gpu_identity(adapter)
            if identity is None:
                record_diagnostic(
                    NativeDiagnostic(
                        status="device_unverified", variant=_diagnostic_variant(variant)
                    )
                )
                raise BackendUnavailableError("OpenVINO GPU identity unavailable")
            expected, environment["UTTERAN_PRIVATE_NATIVE_LUID"] = identity
        environment["UTTERAN_PRIVATE_NATIVE"] = expected
        args = command[1:]
        if any("\0" in arg for arg in args):
            raise BackendUnavailableError("invalid private native arguments")
        private_body = ("\0".join(args) + "\0").encode("utf-8")
        if len(private_body) > 1024 * 1024 or len(args) > 127:
            raise BackendUnavailableError("private native arguments exceed limit")
        command = [command[0], "--utteran-stdin"]
    try:
        process = subprocess.Popen(
            command,
            cwd=private_cwd,
            stdin=subprocess.PIPE if private_body is not None else subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=environment,
            creationflags=creationflags,
        )
    except OSError:
        record_diagnostic(
            NativeDiagnostic(status="launch_failed", variant=_diagnostic_variant(variant))
        )
        raise BackendUnavailableError("native launch failed") from None
    lines: queue.Queue[str | _StderrEnd] = queue.Queue(maxsize=128)
    stopped = threading.Event()
    writer_done = threading.Event()
    writer_failed = threading.Event()

    def publish(event: str | _StderrEnd) -> None:
        while not stopped.is_set():
            try:
                lines.put(event, timeout=0.1)
                return
            except queue.Full:
                continue

    def read_stderr() -> None:
        try:
            assert process.stderr is not None
            with process.stderr as stream:
                for line in stream:
                    publish(line)
                    if stopped.is_set():
                        return
        except Exception:
            publish(_StderrEnd.FAILED)
        else:
            publish(_StderrEnd.EOF)

    def feed() -> None:
        try:
            stream = process.stdin
            assert isinstance(stream, io.TextIOWrapper) and private_body is not None
            with stream:
                stream.buffer.write(private_body)
                stream.buffer.flush()
        except Exception:
            writer_failed.set()
        finally:
            writer_done.set()

    captured: list[str] = []
    finished_reader = False
    drain_deadline: float | None = None
    failure: str | None = None
    observe = diagnostics_enabled()
    try:
        threading.Thread(target=read_stderr, daemon=True).start()
        if private_body is not None:
            threading.Thread(target=feed, daemon=True).start()
        else:
            writer_done.set()
        while True:
            if cancel is not None and cancel.is_cancelled:
                failure = "cancelled"
                raise CancelledError
            if writer_done.is_set() and writer_failed.is_set() and process.poll() is None:
                # The live child is stopped in ``finally``. After the child exited, the
                # same pipe-drain proof as a normal exit applies below (H1-03).
                failure = "stdin_write_failed"
                raise BackendUnavailableError("native stdin write failed")
            if process.poll() is not None:
                if finished_reader and writer_done.is_set():
                    # The writer may have reported failure since the first check.
                    if writer_failed.is_set():
                        failure = "stdin_write_failed"
                        raise BackendUnavailableError("native stdin write failed")
                    break
                if drain_deadline is None:
                    drain_deadline = time.monotonic() + _PIPE_DRAIN_TIMEOUT
                elif time.monotonic() >= drain_deadline:
                    failure = "stderr_drain_timeout"
                    # A descendant may still hold an inherited pipe even when the
                    # direct child exited. Let the supervising worker require recovery.
                    raise ChildExitUnconfirmedError("native pipes did not close after process exit")
            try:
                line = lines.get(timeout=0.1)
            except queue.Empty:
                continue
            if line is _StderrEnd.FAILED:
                failure = "stderr_read_failed"
                raise BackendUnavailableError("native stderr read failed")
            if line is _StderrEnd.EOF:
                finished_reader = True
                continue
            if private_cwd is None:
                captured.append(line)
            elif line.startswith("utteran ") or (
                observe
                and (
                    _VAD_SEGMENTS.fullmatch(line.rstrip("\n"))
                    or _INPUT_TOO_SHORT.fullmatch(line.rstrip("\n"))
                )
            ):
                if line not in captured and len(captured) < 64:
                    captured.append(line)
            elif "out of memory" not in captured and any(
                word in line.casefold()
                for word in ("out of memory", "out_of_device_memory", "bad_alloc")
            ):
                captured.append("out of memory")

            percent = parse_progress(line)
            if percent is not None and progress is not None:
                progress(ProgressEvent("asr", percent, 100, "whisper.cpp文字起こし中"))
    except CancelledError:
        # A cancel raised by the progress callback is still a cancel.
        failure = failure or "cancelled"
        raise
    except BaseException:
        failure = failure or "failed"
        raise
    finally:
        stopped.set()
        try:
            if process.poll() is None:
                _terminate_tree(process)
        except ChildExitUnconfirmedError:
            record_diagnostic(
                _private_observations(
                    "".join(captured) if private_cwd is not None else "", variant, None
                ).model_copy(update={"status": "child_exit_unconfirmed"})
            )
            # Consumers keep the last record per kind: do not overwrite this one.
            failure = None
            raise
        finally:
            if failure is not None:
                record_diagnostic(
                    _private_observations(
                        "".join(captured) if private_cwd is not None else "",
                        variant,
                        process.returncode,
                    ).model_copy(update={"status": failure})
                )
    stderr = "".join(captured)
    if private_cwd is not None:
        if process.returncode:
            record_diagnostic(
                _private_observations(stderr, variant, process.returncode).model_copy(
                    update={"status": "child_exit_nonzero"}
                )
            )
            detail = stderr.casefold()
            if any(
                word in detail for word in ("out of memory", "out_of_device_memory", "bad_alloc")
            ):
                raise VramExhaustedError("native inference ran out of memory")
            # Exit code and the count of private marker lines only (#101); the native
            # stderr itself stays filtered (no recognition text, no path).
            raise BackendUnavailableError(
                f"native inference failed (exit={process.returncode}, markers={len(captured)})"
            )
        return stderr
    write_raw_subprocess_log("whisper-cpp", stderr)
    if variant in {"openvino", "openvino_vulkan"}:
        status = parse_openvino_ir_status(stderr)
        model_path = Path(command[command.index("-m") + 1])
        ir_path = model_path.with_name(model_path.stem + "-encoder-openvino.xml")
        structured_event(
            "openvino_ir_loaded",
            path=str(ir_path),
            success=status is True and process.returncode == 0,
            detected=status is not None,
            variant=variant,
        )
    if process.returncode:
        raise BackendUnavailableError(
            f"whisper-cliが失敗しました(exit={process.returncode}): "
            + summarize_subprocess_error(stderr)
        )
    return stderr


def _terminate_tree(process: subprocess.Popen[str]) -> None:
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                timeout=5,
            )
        else:
            process.terminate()
        process.wait(timeout=5)
        return
    except (OSError, subprocess.TimeoutExpired):
        if process.poll() is not None:
            return
    try:
        process.kill()
        process.wait(timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        if process.poll() is None:
            raise ChildExitUnconfirmedError("native child exit unconfirmed") from None


def _stage_model(source: Path, directory: Path) -> Path:
    """Expose GGML and adjacent IR through an ASCII-safe temporary path on Windows."""
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / source.name
    _link_or_copy(source, destination)
    stem = source.stem + "-encoder-openvino"
    for suffix in (".xml", ".bin"):
        companion = source.with_name(stem + suffix)
        if companion.is_file():
            _link_or_copy(companion, directory / companion.name)
    return destination


def _private_relative(path: Path, root: Path) -> Path:
    """Return ``path`` as a relative argument bound to the private staging ``root`` (#101).

    ``path`` must be a child that was built from ``root`` itself (same spelling, no
    ``..``), and it must also be physically inside ``root`` once both are resolved with
    the same mechanism (so a symlinked/junctioned staging directory or file that points
    outside is refused). Comparing the two resolved forms - never a resolved child with an
    unresolved root - keeps Windows short/long names, Unicode TEMP and symlinked TMPDIR
    equivalent. The error text is fixed: no path is repeated.
    """
    try:
        relative = path.relative_to(root)
        if (
            relative.is_absolute()
            or relative.anchor
            or not relative.parts
            or any(part in {"", ".", ".."} for part in relative.parts)
        ):
            raise ValueError
        candidate = root / relative
        real_root = root.resolve(strict=True)
        real = candidate.resolve(strict=True)
        if (
            candidate.is_symlink()
            or not real.is_file()
            or real.relative_to(real_root) != relative
            or not os.path.samefile(candidate, path)
        ):
            raise ValueError
    except (OSError, ValueError, RuntimeError):
        raise BackendUnavailableError("private staging path outside root") from None
    return relative


def _link_or_copy(source: Path, destination: Path) -> None:
    try:
        os.link(source, destination)
    except OSError:
        shutil.copy2(source, destination)


def _has_invalid_word_timing(
    words: list[Word], segment_start: float, segment_end: float, max_word_duration_seconds: float
) -> bool:
    """Detect corrupt DTW/token timing: one word too long, or all words collapsed into a
    narrow sub-range that leaves most of the segment's declared span with no word at all."""
    if any(word.end - word.start > max_word_duration_seconds for word in words):
        return True
    word_start = min(word.start for word in words)
    word_end = max(word.end for word in words)
    uncovered_head = word_start - segment_start
    uncovered_tail = segment_end - word_end
    return uncovered_head > max_word_duration_seconds or uncovered_tail > max_word_duration_seconds


def _invalid_word_timing_diagnostic(
    words: list[Word], segment_start: float, segment_end: float, max_word_duration_seconds: float
) -> dict[str, Any]:
    """Describe timing rejection without recording recognized text or token identities."""
    durations = [max(0.0, word.end - word.start) for word in words]
    word_start = min(word.start for word in words)
    word_end = max(word.end for word in words)
    uncovered_head = max(0.0, word_start - segment_start)
    uncovered_tail = max(0.0, segment_end - word_end)
    return {
        "start": round(segment_start, 3),
        "end": round(segment_end, 3),
        "word_count": len(words),
        "long_word_count": sum(duration > max_word_duration_seconds for duration in durations),
        "max_word_duration_seconds": round(max(durations, default=0.0), 3),
        "uncovered_head_seconds": round(uncovered_head, 3),
        "uncovered_tail_seconds": round(uncovered_tail, 3),
        "long_word": any(duration > max_word_duration_seconds for duration in durations),
        "collapsed_head": uncovered_head > max_word_duration_seconds,
        "collapsed_tail": uncovered_tail > max_word_duration_seconds,
    }


def _convert_result(
    data: dict[str, Any],
    entry: ModelEntry,
    device: str,
    requested_words: bool,
    *,
    repetition_limit: int = 10,
    max_word_duration_seconds: float = 3.0,
) -> TranscriptionResult:
    segments: list[Segment] = []
    dtw_found = False
    discarded_segments = 0
    discarded_words = 0
    invalid_word_timing_words = 0
    invalid_word_timing_segments = 0
    invalid_word_timing_seconds = 0.0
    invalid_word_timing_intervals: list[dict[str, float]] = []
    invalid_word_timing_diagnostics: list[dict[str, Any]] = []
    recovered_partial_timing_segments = 0
    corrected_segment_envelopes = 0
    discarded_abnormal_words = 0
    complete_timing_fallback_segments = 0
    complete_timing_fallback_seconds = 0.0
    discarded_repetitions = 0
    previous_text = ""
    consecutive_repetitions = 0
    timestamp_statistics = _token_timestamp_statistics(data)
    for raw in data.get("transcription", []):
        offsets = raw.get("offsets", {})
        start = float(offsets.get("from", 0)) / 1000.0
        end = float(offsets.get("to", 0)) / 1000.0
        if end <= start:
            discarded_segments += 1
            continue
        tokens = raw.get("tokens", [])
        dtw_found = dtw_found or has_dtw_timestamps(tokens)
        converted_words = (
            tokens_to_words(tokens, segment_start=start, segment_end=end) if requested_words else []
        )
        speaker_confidence: Literal["high", "low"] = "high"
        if (
            requested_words
            and converted_words
            and _has_invalid_word_timing(converted_words, start, end, max_word_duration_seconds)
        ):
            # The segment offsets and recognized text are still usable even when DTW/token
            # timing is corrupt (either a single word spans too long, or every word has
            # collapsed into a narrow sub-range that leaves most of the segment's declared
            # span uncovered).  Keep the transcript and fall back to segment-level speaker
            # assignment instead of silently deleting potentially valid speech.
            invalid_word_timing_words += len(converted_words)
            invalid_word_timing_segments += 1
            invalid_word_timing_seconds += end - start
            invalid_word_timing_intervals.append({"start": round(start, 3), "end": round(end, 3)})
            invalid_word_timing_diagnostics.append(
                _invalid_word_timing_diagnostic(
                    converted_words, start, end, max_word_duration_seconds
                )
            )
            valid_words = [
                word
                for word in converted_words
                if word.end - word.start <= max_word_duration_seconds
            ]
            discarded_abnormal_words += len(converted_words) - len(valid_words)
            if valid_words:
                # Keep observed timings instead of throwing away an otherwise useful
                # segment. The full text remains, so partial recovery is explicitly low
                # confidence and alignment will not invent boundaries for the untimed text.
                speaker_confidence = "low" if len(valid_words) < len(converted_words) else "high"
                recovered_partial_timing_segments += int(len(valid_words) < len(converted_words))
                corrected_segment_envelopes += 1
                start = min(word.start for word in valid_words)
                end = max(word.end for word in valid_words)
            else:
                complete_timing_fallback_segments += 1
                complete_timing_fallback_seconds += end - start
            converted_words = valid_words
        words = [word for word in converted_words if word.end > word.start]
        discarded_words += len(converted_words) - len(words)
        text = str(raw.get("text", ""))
        normalized_text = text.strip()
        if normalized_text and normalized_text == previous_text:
            consecutive_repetitions += 1
        else:
            previous_text = normalized_text
            consecutive_repetitions = 1
        if repetition_limit and normalized_text and consecutive_repetitions > repetition_limit:
            discarded_repetitions += 1
            continue
        segments.append(Segment(start, end, text, words, speaker_confidence=speaker_confidence))
    fallback_ratio = invalid_word_timing_segments / max(1, len(data.get("transcription", [])))
    if (
        discarded_segments
        or discarded_words
        or invalid_word_timing_words
        or invalid_word_timing_segments
        or discarded_repetitions
    ):
        log_level = logging.WARNING if fallback_ratio >= 0.05 else logging.INFO
        logging.getLogger(__name__).log(
            log_level,
            "whisper.cppの無効出力を補正しました: zero_segments=%d, zero_words=%d, "
            "invalid_word_timing_words=%d, affected_segments=%d/%.3fs, "
            "complete_segment_fallbacks=%d/%.3fs "
            "(max_word_duration=%.3fs; 本文は保持), "
            "repeated_segments=%d "
            "(repetition_limit=%d; 正当な反復も除外される可能性があります)",
            discarded_segments,
            discarded_words,
            invalid_word_timing_words,
            invalid_word_timing_segments,
            invalid_word_timing_seconds,
            complete_timing_fallback_segments,
            complete_timing_fallback_seconds,
            max_word_duration_seconds,
            discarded_repetitions,
            repetition_limit,
        )
    if requested_words and not dtw_found:
        logging.getLogger(__name__).warning(
            "DTWが有効にならずt_dtwが全て-1のため、token offset由来の単語時刻を"
            "低信頼として保持します。"
        )
        for segment in segments:
            if segment.words:
                segment.speaker_confidence = "low"
    structured_event(
        "asr_word_timestamp_statistics",
        requested=requested_words,
        retained_word_count=sum(len(segment.words) for segment in segments),
        discarded_zero_word_count=discarded_words,
        invalid_word_timing_word_count=invalid_word_timing_words,
        discarded_abnormal_word_count=discarded_abnormal_words,
        recovered_partial_timing_segment_count=recovered_partial_timing_segments,
        corrected_segment_envelope_count=corrected_segment_envelopes,
        invalid_word_timing_affected_segment_count=invalid_word_timing_segments,
        invalid_word_timing_affected_seconds=round(invalid_word_timing_seconds, 3),
        segment_timing_fallback_count=complete_timing_fallback_segments,
        segment_timing_fallback_seconds=round(complete_timing_fallback_seconds, 3),
        segment_timing_fallback_ratio=round(fallback_ratio, 6),
        high_fallback_ratio=fallback_ratio >= 0.05,
        segment_timing_fallback_intervals=invalid_word_timing_intervals,
        segment_timing_fallback_diagnostics=invalid_word_timing_diagnostics,
        **timestamp_statistics,
    )
    result = data.get("result", {})
    duration = max((segment.end for segment in segments), default=0.0)
    return TranscriptionResult(
        segments,
        str(result.get("language", "unknown")),
        duration,
        "whisper-cpp",
        entry.model_id,
        device,
    )


def _token_timestamp_statistics(data: dict[str, Any]) -> dict[str, int]:
    """Count timestamp coordinate patterns without retaining or logging token text."""
    statistics = {
        "raw_segment_count": 0,
        "token_count": 0,
        "dtw_nonnegative_count": 0,
        "dtw_absolute_count": 0,
        "dtw_relative_count": 0,
        "offset_count": 0,
        "offset_positive_count": 0,
        "offset_absolute_count": 0,
        "offset_relative_count": 0,
    }
    for raw in data.get("transcription", []):
        offsets = raw.get("offsets", {})
        segment_start = float(offsets.get("from", 0.0)) / 1000.0
        segment_end = float(offsets.get("to", 0.0)) / 1000.0
        segment_duration = max(0.0, segment_end - segment_start)
        statistics["raw_segment_count"] += 1
        for token in raw.get("tokens", []):
            statistics["token_count"] += 1
            try:
                dtw = int(token.get("t_dtw", -1))
            except (TypeError, ValueError):
                dtw = -1
            if dtw >= 0:
                dtw_seconds = dtw * 0.01
                statistics["dtw_nonnegative_count"] += 1
                statistics["dtw_absolute_count"] += int(segment_start <= dtw_seconds <= segment_end)
                statistics["dtw_relative_count"] += int(0.0 <= dtw_seconds <= segment_duration)
            token_offsets = token.get("offsets")
            if not isinstance(token_offsets, dict):
                continue
            try:
                start = float(token_offsets["from"]) / 1000.0
                end = float(token_offsets["to"]) / 1000.0
            except (KeyError, TypeError, ValueError):
                continue
            statistics["offset_count"] += 1
            statistics["offset_positive_count"] += int(end > start)
            statistics["offset_absolute_count"] += int(segment_start <= start < end <= segment_end)
            statistics["offset_relative_count"] += int(0.0 <= start < end <= segment_duration)
    return statistics


def _runnable_executable(
    builder: NativeBuilder | None,
    manifest: dict[str, Any],
    variant: str,
    backend: Any,
) -> Path | None:
    """The executable to run for ``variant``, or None.

    A local build keeps the existing file check. A prebuilt entry (#8 H7) goes through
    the same pinned-catalog check as the private worker path on every load/fallback.
    """
    executable = backend.get("executable") if isinstance(backend, dict) else None
    if not executable or not Path(str(executable)).is_file():
        return None
    if "distribution" in backend and (
        builder is None or builder.worker_executable(manifest, variant) != Path(str(executable))
    ):
        return None
    return Path(str(executable))


def _choose_variant(backends: dict[str, Any]) -> str:
    for name in ("vulkan", "openvino_vulkan", "openvino", "cpu"):
        entry = backends.get(name)
        if isinstance(entry, dict) and Path(str(entry.get("executable", ""))).is_file():
            return name
    raise BackendUnavailableError("実行可能なwhisper.cpp構成がありません。")
