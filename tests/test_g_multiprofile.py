from __future__ import annotations

import contextlib
import hashlib
import json
import os
import signal
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from test_b8_setup import World
from test_f_setup import asr_settings
from utteran.asr.whisper_cpp import _observe_wav, _private_route, _run_process
from utteran.diagnostics import capture_diagnostics
from utteran.diarization import community
from utteran.errors import (
    BackendUnavailableError,
    CancelledError,
    ChildExitUnconfirmedError,
    ModelNotFoundError,
)
from utteran.pipeline import BackendPool
from utteran.types import CancelToken
from utteran_contracts import ProcessingSettings
from utteran_contracts.setup import SetupPlanRequest
from utteran_gui.setup_planner import build_plan


@pytest.mark.parametrize("virtual", [False, True])
def test_native_identity_accepts_one_pci_adapter_with_optional_virtual_display(
    monkeypatch, virtual
):
    from utteran.capabilities.fingerprints import windows_display_adapter

    pci = {"Name": "Synthetic GPU", "PNPDeviceID": "PCI\\VEN_8086&DEV_1234", "DriverVersion": "1"}
    rows = (
        [
            {"Name": "Virtual Display", "PNPDeviceID": "ROOT\\DISPLAY\\0000", "DriverVersion": "0"},
            pci,
        ]
        if virtual
        else pci
    )
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **k: subprocess.CompletedProcess(a, 0, json.dumps(rows).encode(), b""),
    )
    assert windows_display_adapter() == (pci["Name"], pci["PNPDeviceID"], pci["DriverVersion"])


@pytest.mark.parametrize(
    "rows",
    [
        [{"Name": "Synthetic GPU", "PNPDeviceID": "ROOT\\DISPLAY\\0000", "DriverVersion": "0"}],
        [{"Name": "Synthetic GPU", "PNPDeviceID": "PCI\\VEN_8086&DEV_1234", "DriverVersion": "1"}]
        * 2,
        [
            {
                "Name": "Synthetic GPU",
                "PNPDeviceID": "PCI\\VEN_8086&DEV_1234",
                "DriverVersion": "1",
            },
            {},
        ],
    ],
)
def test_native_identity_refuses_ambiguous_pci_inventory(monkeypatch, rows):
    from utteran.capabilities.fingerprints import windows_display_adapter

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **k: subprocess.CompletedProcess(a, 0, json.dumps(rows).encode(), b""),
    )
    assert windows_display_adapter() is None


@pytest.mark.parametrize("variant", ["vulkan", "openvino", "openvino_vulkan"])
def test_native_private_pipe_excludes_arguments_and_stderr_values(tmp_path, monkeypatch, variant):
    monkeypatch.setattr(
        "utteran.capabilities.fingerprints.windows_display_adapter",
        lambda: ("Synthetic GPU", "PCI\\VEN_8086", "0"),
    )
    real_popen = subprocess.Popen
    monkeypatch.setattr("utteran.asr.whisper_cpp.resolve_runtime_library_dirs", lambda _: ())
    monkeypatch.setattr(
        "utteran.capabilities.windows_gpu.openvino_gpu_identity",
        lambda _: ("Verified SDK GPU", "12" * 8),
    )
    transcript = "synthetic line, never a diagnostic"
    prompt = "複数行\nprivate prompt"
    capture = tmp_path / "capture.bin"

    def launch(command, **kwargs):
        assert command == [sys.executable, "--utteran-stdin"]
        assert kwargs["cwd"] == tmp_path
        assert kwargs["env"]["UTTERAN_PRIVATE_NATIVE"] == (
            "Synthetic GPU" if variant == "vulkan" else "Verified SDK GPU"
        )
        if variant != "vulkan":
            assert kwargs["env"]["UTTERAN_PRIVATE_NATIVE_LUID"] == "12" * 8
        script = (
            "import sys,pathlib; "
            "pathlib.Path('capture.bin').write_bytes(sys.stdin.buffer.read()); "
            "print('utteran encoder Vulkan0', file=sys.stderr); "
            f"print({transcript!r}, file=sys.stderr)"
        )
        return real_popen([sys.executable, "-c", script], **kwargs)

    monkeypatch.setattr("utteran.asr.whisper_cpp.subprocess.Popen", launch)
    result = _run_process(
        [sys.executable, "--prompt", prompt, "-f", "audio.wav"],
        variant,
        None,
        None,
        private_cwd=tmp_path,
    )
    assert capture.read_bytes().decode().split("\0") == [
        "--prompt",
        prompt,
        "-f",
        "audio.wav",
        "",
    ]
    assert result == "utteran encoder Vulkan0\n"


@pytest.mark.parametrize("variant", ["openvino", "openvino_vulkan"])
def test_native_openvino_identity_failure_refuses_before_launch(tmp_path, monkeypatch, variant):
    monkeypatch.setattr("utteran.asr.whisper_cpp.resolve_runtime_library_dirs", lambda _: ())
    monkeypatch.setattr(
        "utteran.capabilities.fingerprints.windows_display_adapter",
        lambda: ("Synthetic GPU", "PCI\\VEN_8086", "0"),
    )
    monkeypatch.setattr("utteran.capabilities.windows_gpu.openvino_gpu_identity", lambda _: None)

    def forbidden(*args, **kwargs):
        raise AssertionError("unverified GPU must not launch native inference")

    monkeypatch.setattr(subprocess, "Popen", forbidden)
    with pytest.raises(BackendUnavailableError, match="OpenVINO GPU identity unavailable"):
        _run_process(["unused"], variant, None, None, private_cwd=tmp_path)


def test_native_route_attests_both_components_and_single_device(monkeypatch):
    monkeypatch.setattr(
        "utteran.capabilities.fingerprints.windows_display_adapter",
        lambda: ("Synthetic GPU", "PCI\\VEN_8086", "0"),
    )
    route = (
        "utteran gpu count 1\nutteran device Vulkan0|Synthetic GPU\n"
        "utteran encoder OpenVINO-GPU\nutteran decoder Vulkan0\n"
    )
    assert _private_route(route, "openvino_vulkan") == ("openvino-gpu", "vulkan")
    for changed in (
        route.replace("count 1", "count 2"),
        route.replace("decoder Vulkan0", "decoder CPU"),
        route.replace("Vulkan0|Synthetic GPU", "Vulkan0|Other GPU"),
        route + "utteran decoder unknown\n",
    ):
        with pytest.raises(BackendUnavailableError):
            _private_route(changed, "openvino_vulkan")


@pytest.mark.parametrize(
    ("stderr", "status", "segments"),
    [
        ("", "route_unverified", None),
        ("utteran encoder Vulkan0\n", "route_unverified", None),
        (
            "whisper_vad_segments_from_probs: Final speech segments after filtering: 0\n",
            "vad_no_speech",
            0,
        ),
        (
            "whisper_full_with_state: input is too short - 40 ms < 100 ms."
            " consider padding the input audio with silence\n",
            "not_executed",
            None,
        ),
    ],
)
def test_native_no_route_observations_preserve_fail_closed(stderr, status, segments):
    observations = []
    with capture_diagnostics(observations.append), pytest.raises(BackendUnavailableError):
        _private_route(stderr, "vulkan")
    assert len(observations) == 1
    observation = observations[0]
    assert observation.status == status
    assert observation.vad_speech_segments == segments
    assert observation.expected_encoder == observation.expected_decoder == "vulkan"
    assert observation.encoder_markers == stderr.count("utteran encoder ")
    assert observation.decoder_markers == 0


@pytest.mark.parametrize(("sample", "silent"), [(b"\0\0", True), (b"\0\1", False)])
def test_native_wav_observation_is_value_free(tmp_path, sample, silent):
    import wave

    path = tmp_path / "fixture.wav"
    with wave.open(str(path), "wb") as sink:
        sink.setparams((1, 2, 16_000, 0, "NONE", "not compressed"))
        sink.writeframes(sample * 640)
    assert _observe_wav(path) == (640, 16_000, silent)


def test_native_stderr_failure_reaps_child_without_waiting_for_cancel(monkeypatch):
    class BrokenStderr:
        def __enter__(self):
            raise OSError("synthetic read failure")

        def __exit__(self, *args):
            return None

        def __iter__(self):
            raise OSError("synthetic read failure")

    real_popen = subprocess.Popen
    processes = []

    def launch(command, **kwargs):
        process = real_popen(command, **kwargs)
        if command[0] != sys.executable:
            return process
        process.stderr.close()
        process.stderr = BrokenStderr()
        processes.append(process)
        return process

    monkeypatch.setattr(subprocess, "Popen", launch)
    cancel = CancelToken()
    observations = []
    watchdog = threading.Timer(4, cancel.cancel)
    watchdog.start()
    try:
        with (
            capture_diagnostics(observations.append),
            pytest.raises(BackendUnavailableError, match="stderr read failed"),
        ):
            _run_process([sys.executable, "-c", "import time; time.sleep(30)"], "cpu", None, cancel)
    finally:
        watchdog.cancel()
    assert processes[0].poll() is not None
    assert observations[-1].status == "stderr_read_failed"


def test_native_stdin_failure_preserves_early_exit(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "utteran.capabilities.fingerprints.windows_display_adapter",
        lambda: ("Synthetic GPU", "PCI\\VEN_8086", "0"),
    )
    monkeypatch.setattr("utteran.asr.whisper_cpp.resolve_runtime_library_dirs", lambda _: ())
    real_popen = subprocess.Popen

    def launch(command, **kwargs):
        process = real_popen([command[0], "-c", "raise SystemExit(7)"], **kwargs)
        process.wait(timeout=4)
        return process

    monkeypatch.setattr(subprocess, "Popen", launch)
    observations = []
    with (
        capture_diagnostics(observations.append),
        pytest.raises(BackendUnavailableError, match="stdin write failed"),
    ):
        _run_process(
            [sys.executable, "--prompt", "x" * 128_000], "vulkan", None, None, private_cwd=tmp_path
        )
    assert observations[-1].status == "stdin_write_failed"
    assert observations[-1].returncode == 7


def test_native_stalled_pipe_after_child_exit_requires_recovery(monkeypatch):
    release = threading.Event()

    class StalledStderr:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def __iter__(self):
            release.wait(timeout=4)
            return iter(())

    real_popen = subprocess.Popen

    def launch(command, **kwargs):
        process = real_popen(command, **kwargs)
        process.stderr.close()
        process.stderr = StalledStderr()
        return process

    monkeypatch.setattr(subprocess, "Popen", launch)
    monkeypatch.setattr("utteran.asr.whisper_cpp._PIPE_DRAIN_TIMEOUT", 0.2)
    observations = []
    try:
        with (
            capture_diagnostics(observations.append),
            pytest.raises(ChildExitUnconfirmedError, match="pipes did not close"),
        ):
            _run_process([sys.executable, "-c", "pass"], "cpu", None, None)
    finally:
        release.set()
    assert observations[-1].status == "stderr_drain_timeout"
    assert observations[-1].returncode == 0


def test_native_unconfirmed_exit_is_the_last_native_record(monkeypatch):
    def unconfirmed(_process):
        raise ChildExitUnconfirmedError("synthetic")

    monkeypatch.setattr("utteran.asr.whisper_cpp._terminate_tree", unconfirmed)
    cancel = CancelToken()
    cancel.cancel()
    observations = []
    try:
        with (
            capture_diagnostics(observations.append),
            pytest.raises(ChildExitUnconfirmedError),
        ):
            _run_process([sys.executable, "-c", "import time; time.sleep(30)"], "cpu", None, cancel)
    finally:
        monkeypatch.undo()
    # Consumers keep the last native record: a later "cancelled" must not hide it.
    assert [item.status for item in observations] == ["child_exit_unconfirmed"]


def test_native_cancel_from_progress_callback_is_recorded_as_cancelled():
    cancel = CancelToken()

    def progress(_event):
        cancel.cancel()
        cancel.raise_if_cancelled()

    script = (
        "import sys, time; sys.stderr.write('progress = 10%\\n'); "
        "sys.stderr.flush(); time.sleep(30)"
    )
    observations = []
    with capture_diagnostics(observations.append), pytest.raises(CancelledError):
        _run_process([sys.executable, "-c", script], "cpu", progress, cancel)
    assert observations[-1].status == "cancelled"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signal check of the descendant")
def test_native_stdin_failure_after_exit_still_requires_pipe_close(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "utteran.capabilities.fingerprints.windows_display_adapter",
        lambda: ("Synthetic GPU", "PCI\\VEN_8086", "0"),
    )
    monkeypatch.setattr("utteran.asr.whisper_cpp.resolve_runtime_library_dirs", lambda _: ())
    monkeypatch.setattr("utteran.asr.whisper_cpp._PIPE_DRAIN_TIMEOUT", 0.5)
    marker = tmp_path / "descendant.pid"
    # The child closes stdin, leaves a descendant holding the inherited stderr, and exits.
    script = (
        "import subprocess, sys; sys.stdin.close(); "
        "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(20)'], "
        "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL); "
        f"open({str(marker)!r}, 'w').write(str(p.pid)); raise SystemExit(7)"
    )
    real_popen = subprocess.Popen

    def launch(command, **kwargs):
        process = real_popen([command[0], "-c", script], **kwargs)
        process.wait(timeout=10)
        return process

    monkeypatch.setattr(subprocess, "Popen", launch)
    observations = []
    try:
        with (
            capture_diagnostics(observations.append),
            pytest.raises(ChildExitUnconfirmedError, match="pipes did not close"),
        ):
            _run_process(
                [sys.executable, "--prompt", "x" * 200_000],
                "vulkan",
                None,
                None,
                private_cwd=tmp_path,
            )
    finally:
        if marker.exists():
            with contextlib.suppress(OSError):
                os.kill(int(marker.read_text()), signal.SIGKILL)
    assert observations[-1].status == "stderr_drain_timeout"
    assert observations[-1].returncode == 7


def test_offline_pinned_assets_reject_missing_and_modified_components(tmp_path, monkeypatch):
    (tmp_path / "config.yaml").write_bytes(b"untrusted configuration")
    with pytest.raises(ModelNotFoundError):
        community.verify_assets(tmp_path)
    monkeypatch.setattr(community, "_configuration", lambda _root: {})
    component = b"synthetic component"
    name = "embedding/pytorch_model.bin"
    monkeypatch.setattr(
        community, "ASSETS", {name: (len(component), hashlib.sha256(component).hexdigest())}
    )
    with pytest.raises(ModelNotFoundError):
        community.verify_assets(tmp_path)
    file = tmp_path / name
    file.parent.mkdir()
    file.write_bytes(component)
    community.verify_assets(tmp_path)
    file.write_bytes(component.upper())
    with pytest.raises(ModelNotFoundError):
        community.verify_assets(tmp_path)


def test_sequential_release_precedes_diarization_memory_guard(monkeypatch):
    from utteran.config import Config, EnvironmentTokenProvider
    from utteran.pipeline import _diarize_with_memory_guard

    calls = []
    asr = type("SyntheticASR", (), {"unload": lambda _self: calls.append("unload")})()
    pool = BackendPool(EnvironmentTokenProvider(), asr_backend=asr, sequential_models=True)

    def memory(**_kwargs):
        assert calls == ["unload"]
        raise StopIteration

    monkeypatch.setattr("utteran.pipeline._wav_minutes", lambda _: 0.1)
    monkeypatch.setattr("utteran.pipeline.plan_diarization_memory", memory)
    config = Config.model_validate({"diarization": {"device": "cpu"}})
    with pytest.raises(StopIteration):
        _diarize_with_memory_guard(pool, config, Path("synthetic.wav"), None, None, None)


@pytest.mark.parametrize(
    ("variant", "recipe"),
    [
        ("vulkan", "wc-vulkan"),
        ("openvino_vulkan", "wc-ov-vk"),
        ("openvino", "wc-ov"),
    ],
)
def test_intel_setup_binds_native_ir_and_offline_diarization(tmp_path, variant, recipe):
    world = World(tmp_path)
    world.install("intel")
    data = asr_settings().to_wire()
    data["diarization"].update(enabled=True, device_preference="xpu")
    data["asr"].update(backend="whisper-cpp", model="base", whisper_cpp={"variant": variant})
    data["asr"].pop("faster_whisper", None)
    request = SetupPlanRequest(
        schema_version=1,
        profile_kind="intel",
        diarization_enabled=True,
        model_refs=(
            "whisper-cpp:base",
            "whisper-cpp-vad:silero-v6.2.0",
            "pyannote:pyannote/speaker-diarization-community-1",
        ),
        verification_settings=ProcessingSettings.model_validate(data),
    )
    plan = build_plan(request, world.observer.observe())
    assert plan.verification is not None and plan.verification.recipe_id == recipe
    steps = {step.kind: step for step in plan.steps}
    assert steps["native_build"].target == variant
    assert "native" in steps["capability_smoke"].depends_on
    assert ("ir_build" in steps) == ("openvino" in variant)
    assert "smoke" not in steps


def test_worker_writes_speaker_labels_through_existing_export_and_resume(
    worker_request, tmp_path, monkeypatch
):
    import json

    from test_application import SyntheticASR, normalize
    from utteran.memory import MemoryReadings
    from utteran.models.catalog import get_model
    from utteran.models.manager import ModelManager
    from utteran.types import CancelToken, DiarizationResult, SpeakerTurn
    from utteran.worker_runtime import execute
    from utteran_contracts.worker import WorkerRequest
    from utteran_paths import resolve_data_paths

    monkeypatch.setenv("UTTERAN_DATA_ROOT", str(tmp_path / "managed"))
    model = ModelManager(resolve_data_paths().models).managed_path(get_model(community.MODEL))
    model.mkdir(parents=True)
    phases = []

    class ASR(SyntheticASR):
        def unload(self):
            phases.append("asr-released")

    class Diarization:
        name = "pyannote"

        def __init__(self, *, offline):
            assert offline

        def load(self, path, device):
            assert phases == ["asr-released"]
            assert (path, device) == (str(model), "cpu")
            phases.append("diarization-loaded")

        def diarize(self, *args):
            turns = [SpeakerTurn(0, 1, "SPEAKER_00")]
            return DiarizationResult(turns, turns, 1, self.name, community.MODEL, "cpu")

        def unload(self):
            pass

    asr = ASR()
    monkeypatch.setattr("utteran.worker_runtime.create_asr_backend", lambda *a, **kw: asr)
    monkeypatch.setattr("utteran.worker_runtime.offline_preflight", lambda _config: None)
    monkeypatch.setattr("utteran.pipeline.normalize_audio", normalize)
    # The backend is synthetic: host RAM pressure must not decide this export test.
    # Keep the real memory guard, with a deterministic ample observation.
    monkeypatch.setattr(
        "utteran.memory.read_memory",
        lambda _device: MemoryReadings(system_available_bytes=16 * 1024**3),
    )
    monkeypatch.setattr("utteran.diarization.pyannote.PyannoteBackend", Diarization)
    payload = worker_request.model_dump(mode="json")
    payload["settings"]["diarization"].update(enabled=True, model=community.MODEL)
    payload["settings"]["output"].update(
        formats=["srt", "vtt", "txt", "md", "json"],
        show_speaker=True,
        speaker_labels={"SPEAKER_00": "Synthetic speaker"},
    )
    request = WorkerRequest.model_validate(payload)
    Path(request.input_path).write_bytes(b"synthetic")
    first = execute(request, CancelToken(), lambda *a, **kw: None)
    assert phases == ["asr-released", "diarization-loaded"]
    files = {Path(record.path).suffix: Path(record.path) for record in first["artifacts"]}
    assert set(files) == {".srt", ".vtt", ".txt", ".md", ".json"}
    body = json.loads(files[".json"].read_text(encoding="utf-8"))
    assert body["segments"][0]["speaker"] == "Synthetic speaker"
    assert "Synthetic speaker" in files[".txt"].read_text(encoding="utf-8")
    second = execute(request, CancelToken(), lambda *a, **kw: None)
    assert first["artifacts"] == second["artifacts"]
    assert asr.calls == 1 and phases.count("diarization-loaded") == 1
