"""P1-2: a GUI-selected physical GPU is carried as a private digest and re-checked at load.

Everything here is synthetic: fake NVML/CUDA lookups, fake runtimes and runtime-assembled
UUID strings. No real GPU, driver or user value is involved. The path covered is
probe child -> device report -> GUI option -> job request validation -> CLI argv ->
CLI binding -> BackendPool (the execution boundary right before the backend load), for
ASR and diarization separately.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException
from typer.testing import CliRunner

from test_gpu_identity import (
    GIB,
    UUID_A,
    UUID_B,
    _ct2_report,
    _install_nvml,
    _inverted,
    _torch_report,
)
from test_gui import _create_profile
from utteran import devices as device_module
from utteran.capabilities import nvml
from utteran.cli import app
from utteran.config import Config, EnvironmentTokenProvider
from utteran.errors import BackendUnavailableError, ConfigurationError
from utteran.pipeline import BackendPool
from utteran_gui.api import TranscriptionPayload, _validate_dynamic_selection
from utteran_gui.cli import CliAdapter, TranscriptionOptions
from utteran_gui.environment import derive_options

DIGEST_A = device_module.cuda_identity_digest(UUID_A)
DIGEST_B = device_module.cuda_identity_digest(UUID_B)
_MODELS = [
    {"backend": "faster-whisper", "model_id": "m", "key": "k", "installed": True},
    {"backend": "pyannote", "model_id": "p", "key": "pk", "installed": True},
]


def _two_gpus(monkeypatch: pytest.MonkeyPatch, ordinals: dict[int, str | None]) -> None:
    _install_nvml(
        monkeypatch,
        [nvml.NvmlGpu(UUID_A, "RTX Same", 12 * GIB), nvml.NvmlGpu(UUID_B, "RTX Same", 8 * GIB)],
        ordinals,
    )


def _options(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    ct2 = _ct2_report(monkeypatch, 2)
    torch = _torch_report(monkeypatch, ["t0", "t1"])
    payload = json.loads(
        json.dumps(
            {
                "backends": {"faster-whisper": True, "pyannote": True},
                "ctranslate2": asdict(ct2),
                "pytorch": asdict(torch),
            }
        )
    )
    return derive_options(payload, _MODELS, {})


def _devices(options: dict[str, Any], group: str) -> list[dict[str, str]]:
    return list(options[group][0]["devices"])


def _payload(**overrides: object) -> TranscriptionPayload:
    values: dict[str, object] = {
        "input_path": "in.wav",
        "output_dir": "out",
        "profile": "cuda",
        "asr_backend": "faster-whisper",
        "asr_model": "m",
        "asr_device": "cuda:1",
        "diarization_enabled": True,
        "diarization_backend": "pyannote",
        "diarization_model": "p",
        "diarization_device": "cuda:0",
        "formats": ["srt"],
    }
    values.update(overrides)
    return TranscriptionPayload.model_validate(values)


# ---------------------------------------------------------------- probe -> report


def test_verified_devices_carry_a_private_digest_never_the_uuid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _inverted(monkeypatch)  # ordinal 0 = B, ordinal 1 = A
    ct2 = _ct2_report(monkeypatch, 2)
    torch = _torch_report(monkeypatch, ["t0", "t1"])
    for report in (ct2, torch):
        assert [d.identity_digest for d in report.cuda_devices] == [DIGEST_B, DIGEST_A]
        dumped = json.dumps(asdict(report))
        assert UUID_A not in dumped and UUID_B not in dumped
        assert "aaaaaaaa" not in dumped and "bbbbbbbb" not in dumped
    assert len(DIGEST_A) == 16 and DIGEST_A != DIGEST_B


def test_same_name_gpus_get_distinct_identities(monkeypatch: pytest.MonkeyPatch) -> None:
    _two_gpus(monkeypatch, {0: UUID_B, 1: UUID_A})
    ct2 = _ct2_report(monkeypatch, 2)
    assert {d.name for d in ct2.cuda_devices} == {"RTX Same"}
    assert [d.identity_digest for d in ct2.cuda_devices] == [DIGEST_B, DIGEST_A]


def test_unverifiable_identity_has_no_digest(monkeypatch: pytest.MonkeyPatch) -> None:
    _two_gpus(monkeypatch, {0: UUID_B, 1: None})
    ct2 = _ct2_report(monkeypatch, 2)
    torch = _torch_report(monkeypatch, ["t0", "t1"])
    for report in (ct2, torch):
        assert [(d.identity_verified, d.identity_digest) for d in report.cuda_devices] == [
            (False, None),
            (False, None),
        ]


@pytest.mark.parametrize(
    "identity",
    [
        {"name": "A", "memory_bytes": 1},  # schema-2 child: verified without a digest
        {"name": "A", "memory_bytes": 1, "identity_digest": "GPU-not-a-digest"},
        {"name": "A", "memory_bytes": 1, "identity_digest": UUID_A},
    ],
)
def test_child_identities_without_a_well_formed_digest_are_unverified(
    identity: dict[str, object],
) -> None:
    assert device_module._attested_identities({"identities": [identity]}, 1) is None
    cached = device_module._cached_accelerator(
        {"index": 0, "name": "A", "identity_verified": True, **identity}
    )
    assert (cached.identity_verified, cached.identity_digest) == (False, None)


def test_duplicate_child_digests_are_unverified() -> None:
    entry = {"name": "A", "memory_bytes": 1, "identity_digest": DIGEST_A}
    assert device_module._attested_identities({"identities": [entry, entry]}, 2) is None


def test_old_probe_cache_schema_is_not_reused(tmp_path: Path) -> None:
    path = tmp_path / "devices.json"
    path.write_text(json.dumps({"schema_version": 2, "fingerprint": "f"}), encoding="utf-8")
    assert device_module._PROBE_CACHE_SCHEMA >= 3
    assert device_module._load_probe_cache(path, "f") is None


# ---------------------------------------------------------------- GUI options


def test_gui_options_name_only_attested_gpus_and_carry_their_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _two_gpus(monkeypatch, {0: UUID_B, 1: UUID_A})
    options = _options(monkeypatch)
    for group in ("asr", "diarization"):
        devices = _devices(options, group)
        assert [d["id"] for d in devices] == ["cpu", "cuda:0", "cuda:1"]
        assert [d.get("identity") for d in devices] == [None, DIGEST_B, DIGEST_A]
        assert all("RTX Same" in d["label"] for d in devices[1:])


def test_gui_options_for_unverified_gpus_are_ordinals_without_a_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _two_gpus(monkeypatch, {0: UUID_B, 1: None})
    options = _options(monkeypatch)
    for group in ("asr", "diarization"):
        devices = _devices(options, group)
        assert [d["label"] for d in devices[1:]] == ["CUDA 0 (名称未照合)", "CUDA 1 (名称未照合)"]
        assert all("identity" not in d for d in devices)
        assert not any("t0" in d["label"] or "RTX" in d["label"] for d in devices)


def test_single_gpu_without_attestation_is_not_named_from_nvidia_smi() -> None:
    payload = {
        "backends": {"faster-whisper": True},
        "ctranslate2": {
            "available": True,
            "cuda_devices": [
                {"index": 0, "name": "Synthetic GPU", "usable": True, "identity_verified": False}
            ],
        },
    }
    devices = _devices(derive_options(payload, _MODELS, {}), "asr")
    assert devices[1] == {"id": "cuda:0", "label": "CUDA 0 (名称未照合)"}


def test_xpu_and_digestless_verified_devices_are_not_physically_named() -> None:
    payload = {
        "backends": {"faster-whisper": True, "pyannote": True},
        "ctranslate2": {
            "available": True,
            # identity_verified without a digest (e.g. a hand-edited report): not trusted.
            "cuda_devices": [
                {"index": 0, "name": "Synthetic GPU", "usable": True, "identity_verified": True}
            ],
        },
        "pytorch": {
            "available": True,
            "xpu_devices": [{"index": 0, "name": "Synthetic Arc", "usable": True}],
        },
    }
    options = derive_options(payload, _MODELS, {})
    assert _devices(options, "asr")[1] == {"id": "cuda:0", "label": "CUDA 0 (名称未照合)"}
    assert _devices(options, "diarization")[1] == {"id": "xpu:0", "label": "XPU 0 (名称未照合)"}


# ---------------------------------------------------------------- job request validation


def test_matching_selection_binds_asr_and_diarization_separately(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _two_gpus(monkeypatch, {0: UUID_B, 1: UUID_A})
    snapshot = {"options": _options(monkeypatch)}
    payload = _payload(asr_device_identity=DIGEST_A, diarization_device_identity=DIGEST_B)
    assert _validate_dynamic_selection(payload, snapshot) == (DIGEST_A, DIGEST_B)
    no_diarization = _payload(
        asr_device_identity=DIGEST_A, diarization_enabled=False, diarization_device_identity=None
    )
    assert _validate_dynamic_selection(no_diarization, snapshot) == (DIGEST_A, None)


def test_order_change_after_selection_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    # The user chose cuda:1 while it was GPU A; enumeration then swapped the ordinals.
    _two_gpus(monkeypatch, {0: UUID_A, 1: UUID_B})
    snapshot = {"options": _options(monkeypatch)}
    payload = _payload(asr_device_identity=DIGEST_A, diarization_device_identity=DIGEST_A)
    with pytest.raises(HTTPException) as caught:
        _validate_dynamic_selection(payload, snapshot)
    assert caught.value.status_code == 409
    detail = str(caught.value.detail)
    assert detail.startswith("ASR GPU") and "re-select" in detail
    assert DIGEST_A not in detail and DIGEST_B not in detail


def test_diarization_target_is_checked_independently(monkeypatch: pytest.MonkeyPatch) -> None:
    _two_gpus(monkeypatch, {0: UUID_B, 1: UUID_A})
    snapshot = {"options": _options(monkeypatch)}
    # ASR matches (cuda:1 = A); diarization claims cuda:0 = A but cuda:0 is B now.
    payload = _payload(asr_device_identity=DIGEST_A, diarization_device_identity=DIGEST_A)
    with pytest.raises(HTTPException) as caught:
        _validate_dynamic_selection(payload, snapshot)
    assert str(caught.value.detail).startswith("Diarization GPU")


def test_verified_option_requires_the_identity_and_unverified_rejects_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _two_gpus(monkeypatch, {0: UUID_B, 1: UUID_A})
    verified = {"options": _options(monkeypatch)}
    with pytest.raises(HTTPException):
        _validate_dynamic_selection(_payload(diarization_enabled=False), verified)

    _two_gpus(monkeypatch, {0: UUID_B, 1: None})
    unverified = {"options": _options(monkeypatch)}
    # Ordinal-only selection keeps working without an identity...
    assert _validate_dynamic_selection(_payload(), unverified) == (None, None)
    # ...but an identity cannot be confirmed for an unattested ordinal (unknown -> refuse).
    with pytest.raises(HTTPException):
        _validate_dynamic_selection(_payload(asr_device_identity=DIGEST_A), unverified)
    with pytest.raises(HTTPException):
        _validate_dynamic_selection(_payload(diarization_device_identity=DIGEST_B), unverified)


def test_payload_rejects_a_malformed_identity() -> None:
    with pytest.raises(ValueError):
        _payload(asr_device_identity=UUID_A)


def test_gui_command_passes_identities_only_where_bound(tmp_path: Path) -> None:
    _create_profile(tmp_path, "cuda")
    cli = CliAdapter(tmp_path)
    base = {
        "input_path": "in.wav",
        "output_dir": "out",
        "profile": "cuda",
        "asr_backend": "faster-whisper",
        "asr_model": "m",
        "asr_device": "cuda:1",
        "diarization_device": "cuda:0",
    }
    bound, _ = cli.build_transcribe_command(
        TranscriptionOptions(
            **base, asr_device_identity=DIGEST_A, diarization_device_identity=DIGEST_B
        )
    )
    assert bound[bound.index("--asr-device-identity") + 1] == DIGEST_A
    assert bound[bound.index("--diarization-device-identity") + 1] == DIGEST_B
    plain, _ = cli.build_transcribe_command(TranscriptionOptions(**base))
    assert "--asr-device-identity" not in plain
    assert "--diarization-device-identity" not in plain
    off, _ = cli.build_transcribe_command(
        TranscriptionOptions(
            **base,
            diarization_enabled=False,
            asr_device_identity=DIGEST_A,
            diarization_device_identity=DIGEST_B,
        )
    )
    assert "--diarization-device-identity" not in off and "--no-diarization" in off


# ---------------------------------------------------------------- runtime boundary


def _runtime(monkeypatch: pytest.MonkeyPatch, ordinals: dict[int, str | None]) -> list[int]:
    calls: list[int] = []

    def lookup(ordinal: int, lib: object = None) -> str | None:
        calls.append(ordinal)
        return ordinals.get(ordinal)

    monkeypatch.setattr(nvml, "cuda_ordinal_uuid", lookup)
    return calls


def test_no_binding_is_ordinal_only_and_never_queries_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _runtime(monkeypatch, {})
    device_module.verify_expected_cuda_identity("asr", "cuda:1")
    device_module.verify_expected_cuda_identity("diarization", "cuda:0")
    assert calls == []


def test_runtime_match_passes_and_scope_is_cleared(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _runtime(monkeypatch, {0: UUID_B, 1: UUID_A})
    with device_module.expect_cuda_identities(
        asr=("cuda:1", DIGEST_A), diarization=("cuda:0", DIGEST_B)
    ):
        device_module.verify_expected_cuda_identity("asr", "cuda:1")
        device_module.verify_expected_cuda_identity("diarization", "cuda:0")
    assert calls == [1, 0]
    device_module.verify_expected_cuda_identity("asr", "cuda:1")  # unbound again
    assert calls == [1, 0]


@pytest.mark.parametrize(
    ("ordinals", "device", "fragment"),
    [
        ({0: UUID_A, 1: UUID_B}, "cuda:1", "並び順"),  # order changed
        ({0: UUID_B, 1: None}, "cuda:1", "確認できません"),  # identity unknown
        ({0: UUID_B}, "cuda:1", "確認できません"),  # GPU gone
        ({0: UUID_B, 1: UUID_A}, "cpu", "異なります"),  # effective device switched
        ({0: UUID_B, 1: UUID_A}, "cuda:0", "異なります"),  # another ordinal
    ],
)
def test_runtime_change_or_unknown_fails_closed_without_leaking(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    ordinals: dict[int, str | None],
    device: str,
    fragment: str,
) -> None:
    _runtime(monkeypatch, ordinals)
    caplog.set_level(logging.DEBUG)
    with (
        device_module.expect_cuda_identities(asr=("cuda:1", DIGEST_A)),
        pytest.raises(BackendUnavailableError) as caught,
    ):
        device_module.verify_expected_cuda_identity("asr", device)
    message = str(caught.value)
    assert fragment in message and "選び直" in message
    logged = message + " ".join(
        f"{record.getMessage()} {getattr(record, 'utteran_fields', '')}"
        for record in caplog.records
    )
    for secret in (UUID_A, UUID_B, DIGEST_A, DIGEST_B):
        assert secret not in logged


@pytest.mark.parametrize(
    ("device", "digest"),
    [
        ("auto", DIGEST_A),
        ("cuda", DIGEST_A),
        ("cpu", DIGEST_A),
        ("vulkan", DIGEST_A),
        ("xpu:0", DIGEST_A),
        ("cuda:1", "not-a-digest"),
        ("cuda:1", UUID_A),
    ],
)
def test_binding_requires_explicit_cuda_ordinal_and_digest(device: str, digest: str) -> None:
    with (
        pytest.raises(ConfigurationError),
        device_module.expect_cuda_identities(asr=(device, digest)),
    ):
        pass


class _FakeASR:
    name = "faster-whisper"

    def __init__(self, loads: list[str]) -> None:
        self.loads = loads

    def load(self, model_id: str, device: str, compute_type: str) -> None:
        self.loads.append(f"asr:{device}")

    def unload(self) -> None:
        return None


class _FakeDiarization:
    name = "pyannote"

    def __init__(self, loads: list[str]) -> None:
        self.loads = loads

    def load(self, model_id: str, device: str) -> None:
        self.loads.append(f"diarization:{device}")

    def unload(self) -> None:
        return None


def _pool(loads: list[str]) -> BackendPool:
    return BackendPool(
        EnvironmentTokenProvider(),
        asr_backend=_FakeASR(loads),  # type: ignore[arg-type]
        diarization_backend=_FakeDiarization(loads),  # type: ignore[arg-type]
    )


_CONFIG = {
    "asr": {"backend": "faster-whisper", "device": "cuda:1"},
    "diarization": {"device": "cuda:0"},
}


def test_backend_pool_loads_only_on_the_bound_gpus(monkeypatch: pytest.MonkeyPatch) -> None:
    _runtime(monkeypatch, {0: UUID_B, 1: UUID_A})
    loads: list[str] = []
    pool = _pool(loads)
    config = Config.model_validate(_CONFIG)
    with device_module.expect_cuda_identities(
        asr=("cuda:1", DIGEST_A), diarization=("cuda:0", DIGEST_B)
    ):
        pool.asr(config)
        pool.diarization(config)
    assert loads == ["asr:cuda:1", "diarization:cuda:0"]


def test_backend_pool_refuses_before_load_after_an_order_change(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _runtime(monkeypatch, {0: UUID_A, 1: UUID_B})  # swapped after selection
    loads: list[str] = []
    pool = _pool(loads)
    config = Config.model_validate(_CONFIG)
    with device_module.expect_cuda_identities(
        asr=("cuda:1", DIGEST_A), diarization=("cuda:0", DIGEST_B)
    ):
        with pytest.raises(BackendUnavailableError, match="文字起こし"):
            pool.asr(config)
        with pytest.raises(BackendUnavailableError, match="話者分離"):
            pool.diarization(config)
    assert loads == []


def test_backend_pool_checks_targets_independently(monkeypatch: pytest.MonkeyPatch) -> None:
    _runtime(monkeypatch, {0: UUID_B, 1: UUID_A})
    loads: list[str] = []
    pool = _pool(loads)
    config = Config.model_validate(_CONFIG)
    # ASR bound and matching; diarization bound to A but cuda:0 is B.
    with device_module.expect_cuda_identities(
        asr=("cuda:1", DIGEST_A), diarization=("cuda:0", DIGEST_A)
    ):
        pool.asr(config)
        with pytest.raises(BackendUnavailableError, match="話者分離"):
            pool.diarization(config)
    assert loads == ["asr:cuda:1"]


# ---------------------------------------------------------------- CLI contract


def test_cli_binds_identities_for_the_effective_devices(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen: list[dict[str, object]] = []
    closed: list[bool] = []

    @contextmanager
    def record(**bindings: object) -> Iterator[None]:
        seen.append(bindings)
        try:
            yield
        finally:
            closed.append(True)

    monkeypatch.setattr("utteran.cli.expect_cuda_identities", record)
    result = CliRunner().invoke(
        app,
        [
            "transcribe",
            str(tmp_path / "missing.wav"),
            "--asr-backend",
            "faster-whisper",
            "--asr-device",
            "cuda:1",
            "--asr-device-identity",
            DIGEST_A,
            "--diarization-device",
            "cuda:0",
            "--diarization-device-identity",
            DIGEST_B,
        ],
    )
    assert result.exit_code == 4  # the missing input is reported after binding
    assert seen == [{"asr": ("cuda:1", DIGEST_A), "diarization": ("cuda:0", DIGEST_B)}]
    assert closed == [True]


def test_cli_without_identity_keeps_the_ordinal_contract(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen: list[dict[str, object]] = []

    @contextmanager
    def record(**bindings: object) -> Iterator[None]:
        seen.append(bindings)
        yield

    monkeypatch.setattr("utteran.cli.expect_cuda_identities", record)
    result = CliRunner().invoke(
        app, ["transcribe", str(tmp_path / "missing.wav"), "--asr-device", "cuda:1"]
    )
    assert result.exit_code == 4
    assert seen == [{"asr": None, "diarization": None}]


def test_cli_identity_with_a_non_ordinal_device_is_a_configuration_error(
    tmp_path: Path,
) -> None:
    result = CliRunner().invoke(
        app,
        [
            "transcribe",
            str(tmp_path / "missing.wav"),
            "--no-diarization",
            "--asr-device",
            "auto",
            "--asr-device-identity",
            DIGEST_A,
        ],
    )
    assert result.exit_code == 2
    assert "cuda:N" in result.output
    assert DIGEST_A not in result.output


def test_diagnostic_snapshot_never_carries_the_identity_digest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Review fix: diagnostics stay value-free; only the GUI's --json answer has the digest.
    _inverted(monkeypatch)
    ct2 = _ct2_report(monkeypatch, 2)
    d = device_module
    report = d.DeviceReport(
        cpu=d.CPUReport(8, 4, True, False),
        ctranslate2=ct2,
        cuda_libraries=d.LibraryReport(None, None),
        pytorch=d.TorchReport(False, None, False, ()),
        openvino=d.OptionalRuntimeReport(False, ()),
        onnxruntime=d.OptionalRuntimeReport(False, ()),
        ffmpeg=d.FfmpegReport(True, "ffmpeg", "ffmpeg test"),
        backends={"faster-whisper": True},
        auto_selection=d.AutoSelection("faster-whisper", "cuda:0", "int8", "pyannote", "cpu"),
        warnings=(),
        profile=d.ProfileReport(current="cuda", profiles=()),
        vulkan=d.VulkanReport(False, "no glslc", False, None, "no vulkaninfo"),
        native=d.NativeReport(built=False, whisper_cpp_tag=None, variants={}),
    )
    snapshots: list[object] = []
    monkeypatch.setattr("utteran.cli.detect_devices", lambda *_a, **_k: report)
    monkeypatch.setattr(
        "utteran.cli.write_diagnostic_snapshot", lambda _name, payload: snapshots.append(payload)
    )
    result = CliRunner().invoke(app, ["devices", "--json"])
    assert result.exit_code == 0, result.output
    assert DIGEST_A in result.output and DIGEST_B in result.output
    assert len(snapshots) == 1
    dumped = json.dumps(snapshots[0])
    assert DIGEST_A not in dumped and DIGEST_B not in dumped
    assert "identity_digest" not in dumped
    assert '"identity_verified": true' in dumped
