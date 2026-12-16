"""Pure-logic tests for the NVIDIA ASR research tools (no GPU, no model, no network)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

_ROOT = str(Path(__file__).resolve().parents[1])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from tools.research.nvidia_asr import compat  # noqa: E402
from tools.research.nvidia_asr.bench_whispercpp import parse_whispercpp_log  # noqa: E402
from tools.research.nvidia_asr.common import (  # noqa: E402
    VramSample,
    match_identity,
    peak_delta_mib,
    timestamp_checks,
)
from tools.research.nvidia_asr.fatbin_audit import scan_fatbins  # noqa: E402


def test_cuobjdump_listing_is_parsed_into_sass_and_ptx_sets() -> None:
    listing = "\n".join(
        [
            "ELF file    1: libctranslate2.1.sm_61.cubin",
            "ELF file    2: libctranslate2.2.sm_86.cubin",
            "PTX file    1: libctranslate2.3.sm_86.ptx",
            "ELF file    3: libctranslate2.4.sm_120.cubin",
            "ELF file    4: libctranslate2.5.sm_61.cubin",
        ]
    )
    sass, ptx = compat.parse_cuobjdump_listing(listing)
    assert sass == {61, 86, 120}
    assert ptx == {86}


@pytest.mark.parametrize(
    ("cc", "sass", "ptx", "expected"),
    [
        ((6, 1), {61, 75}, set(), "native"),
        ((6, 1), {75, 86}, {61}, "ptx_jit"),
        ((6, 1), {75, 86}, {75}, "unsupported"),
        ((8, 9), {86}, set(), "native"),  # same major: sm_86 SASS runs on 8.9
        ((8, 6), {80}, set(), "native"),
        ((12, 0), {86, 89}, {90}, "ptx_jit"),
        ((12, 0), {86, 89}, set(), "unsupported"),
    ],
)
def test_binary_compatibility_follows_cuda_rules(
    cc: tuple[int, int], sass: set[int], ptx: set[int], expected: str
) -> None:
    assert compat.binary_compatibility(cc, sass, ptx) == expected


@pytest.mark.parametrize(
    ("cc", "expected"),
    [
        ((6, 1), {"float32", "int8", "int8_float32"}),
        ((6, 0), {"float32"}),
        ((7, 5), {"float32", "float16", "int8", "int8_float32", "int8_float16"}),
        (
            (8, 6),
            {
                "float32",
                "float16",
                "bfloat16",
                "int8",
                "int8_float32",
                "int8_float16",
                "int8_bfloat16",
            },
        ),
    ],
)
def test_ct2_expected_compute_types_match_upstream_capability_checks(
    cc: tuple[int, int], expected: set[str]
) -> None:
    assert compat.ct2_expected_compute_types(cc) == expected


@pytest.mark.parametrize(
    ("supported", "expected"),
    [
        ({"float32", "int8", "int8_float32"}, "int8"),  # Pascal: current auto picks int8
        ({"float32", "float16", "int8", "int8_float16"}, "float16"),
        ({"float32"}, "float32"),
    ],
)
def test_utteran_auto_preference_is_mirrored(supported: set[str], expected: str) -> None:
    assert compat.utteran_auto_compute_type(supported) == expected


def test_whispercpp_log_parser_extracts_device_identity_and_timings() -> None:
    log = "\n".join(
        [
            "ggml_cuda_init: found 1 CUDA devices:",
            "  Device 0: NVIDIA GeForce GTX 1070 Ti, compute capability 6.1, VMM: yes",
            "whisper_backend_init_gpu: using CUDA0 backend",
            "whisper_init_state: flash_attn = 1",
            "whisper_print_timings:     load time =   812.50 ms",
            "whisper_print_timings:   encode time =  1500.25 ms /     2 runs (  750.12 ms per run)",
            "whisper_print_timings:    total time =  4321.00 ms",
        ]
    )
    parsed = parse_whispercpp_log(log)
    assert parsed["cuda_devices"] == [
        {"index": 0, "name": "NVIDIA GeForce GTX 1070 Ti", "compute_capability": "6.1"}
    ]
    assert parsed["gpu_backend"] == "CUDA0"
    assert parsed["load_ms"] == pytest.approx(812.5)
    assert parsed["encode_ms"] == pytest.approx(1500.25)
    assert parsed["total_ms"] == pytest.approx(4321.0)


def test_whispercpp_log_without_cuda_reports_no_device() -> None:
    parsed = parse_whispercpp_log("whisper_print_timings:    total time =  10.00 ms")
    assert parsed["cuda_devices"] == []
    assert parsed["gpu_backend"] is None


def test_vram_peak_is_relative_to_baseline_and_unknown_without_samples() -> None:
    samples = [VramSample(0.0, 500), VramSample(0.1, 2600), VramSample(0.2, 2100)]
    assert peak_delta_mib(500, samples) == 2100
    assert peak_delta_mib(500, []) is None
    assert peak_delta_mib(None, samples) is None


def test_timestamp_checks_flag_non_monotonic_and_out_of_range_words() -> None:
    good = [(0.0, 0.4), (0.4, 0.9), (1.0, 1.5)]
    assert timestamp_checks(good, duration=2.0) == {
        "word_count": 3,
        "monotonic": True,
        "within_audio": True,
        "zero_length": 0,
    }
    bad = [(0.0, 0.4), (0.3, 0.3), (1.0, 2.6)]
    result = timestamp_checks(bad, duration=2.0)
    assert result["monotonic"] is False
    assert result["within_audio"] is False
    assert result["zero_length"] == 1


def _fatbin(entries: list[tuple[int, int]]) -> bytes:
    body = b""
    for kind, arch in entries:
        payload = b"\0" * 16
        header = bytearray(64)
        header[0:12] = (
            kind.to_bytes(2, "little") + (1).to_bytes(2, "little") + (64).to_bytes(4, "little")
        ) + len(payload).to_bytes(4, "little")
        header[28:32] = arch.to_bytes(4, "little")
        body += bytes(header) + payload
    head = (0xBA55ED50).to_bytes(4, "little") + (1).to_bytes(2, "little")
    return head + (16).to_bytes(2, "little") + len(body).to_bytes(8, "little") + body


def test_fatbin_scanner_reads_sass_and_ptx_entries_from_any_binary_image() -> None:
    image = b"MZ-junk" + _fatbin([(2, 61), (2, 86), (1, 86)]) + b"tail" + _fatbin([(2, 120)])
    assert scan_fatbins(image) == ({61, 86, 120}, {86}, 2)
    assert scan_fatbins(b"no device code here") == (set(), set(), 0)


_UUID_A = "GPU-" + "a" * 8 + "-0000-0000-0000-" + "0" * 12
_UUID_B = "GPU-" + "b" * 8 + "-0000-0000-0000-" + "0" * 12
# nvidia-smi rows (uuid, name, compute_cap, memory.total) in PCI order.
_SMI = [
    [_UUID_A, "NVIDIA GeForce RTX 4090", "8.9", "24564"],
    [_UUID_B, "NVIDIA GeForce GTX 1070 Ti", "6.1", "8192"],
]


def test_identity_joins_by_uuid_not_by_matching_index() -> None:
    # CUDA ordinal 0 is the second nvidia-smi row (e.g. CUDA_VISIBLE_DEVICES=1 or FASTEST_FIRST).
    identity = match_identity(_UUID_B, _SMI)
    assert identity.verified
    assert identity.public()["name"] == "NVIDIA GeForce GTX 1070 Ti"
    assert identity.compute_cap == (6, 1)
    assert "uuid" not in identity.public()


@pytest.mark.parametrize(
    ("uuid", "rows", "reason"),
    [
        (None, _SMI, "cuda_ordinal_uuid_unavailable"),
        ("GPU-" + "c" * 8 + "-0000-0000-0000-" + "0" * 12, _SMI, "uuid_not_in_nvidia_smi"),
        (_UUID_A, [_SMI[0], _SMI[0]], "duplicate_nvidia_smi_uuid"),
        (_UUID_A, None, "nvidia_smi_unavailable"),
    ],
)
def test_identity_is_unknown_when_it_cannot_be_proven(
    uuid: str | None, rows: list[list[str]] | None, reason: str
) -> None:
    identity = match_identity(uuid, rows)
    assert not identity.verified
    assert identity.reason == reason
    assert identity.public()["name"] is None
    assert identity.public()["memory_total_mib"] is None


def test_probe_reports_shifted_ordinal_as_its_real_gpu_and_unknown_as_unknown() -> None:
    from tools.research.nvidia_asr.probe import build_report

    ct2 = {
        "version": "4.8.1",
        "devices": [
            {"index": 0, "compute_types": ["float32", "int8", "int8_float32"]},
            {"index": 1, "compute_types": ["float16", "float32", "int8"]},
        ],
    }
    report = build_report(nvidia_smi=_SMI, ct2=ct2, ordinal_uuids={0: _UUID_B, 1: None})
    first, second = report["cuda_ordinals"]
    assert first["name"] == "NVIDIA GeForce GTX 1070 Ti"
    assert first["ct2_matches_upstream_rules"] is True
    assert first["utteran_auto_compute_type"] == "int8"
    assert second["identity"] == "unknown"
    assert second["memory_total_mib"] is None
    assert "ct2_expected_compute_types" not in second
    assert report["status"] == "UNVERIFIED"
    assert _UUID_B not in json.dumps(report)


def test_bench_fw_requires_complete_local_model_and_publishes_only_fixed_failures(
    tmp_path: Path,
) -> None:
    from tools.research.nvidia_asr.bench_fw import classify_failure, missing_model_files

    (tmp_path / "model.bin").write_bytes(b"")
    (tmp_path / "config.json").write_text("{}", "utf-8")
    assert missing_model_files(tmp_path) == ["tokenizer.json", "preprocessor_config.json"]
    secret_path = str(tmp_path / "private" / "model.bin")
    result = classify_failure(f"Traceback\n  File {secret_path}\nRuntimeError: CUDA failed\n")
    assert result == {"error": "failed", "exception": "RuntimeError"}
    assert secret_path not in json.dumps(result)
    oom = classify_failure("RuntimeError: CUDA failed with error out of memory")
    assert oom["error"] == "out_of_memory"


def test_bench_fw_drops_identity_when_child_runtime_saw_another_gpu() -> None:
    from tools.research.nvidia_asr.bench_fw import confirm_identity

    parent = match_identity(_UUID_A, _SMI)
    assert confirm_identity(parent, _UUID_A).verified
    assert confirm_identity(parent, _UUID_B).reason == "child_uuid_mismatch"
    assert confirm_identity(parent, None).verified is False


@pytest.mark.parametrize(
    ("rc", "has_output", "backend", "device_name", "ok", "reason", "verified"),
    [
        (0, True, "CUDA0", "NVIDIA GeForce GTX 1070 Ti", True, "ok", True),
        (0, True, "CUDA0", "NVIDIA GeForce RTX 4090", True, "ok", False),
        (0, True, "Vulkan0", "NVIDIA GeForce GTX 1070 Ti", False, "gpu_backend_unconfirmed", False),
        (0, False, "CUDA0", "NVIDIA GeForce GTX 1070 Ti", False, "no_output", False),
        (1, True, "CUDA0", "NVIDIA GeForce GTX 1070 Ti", False, "exit_nonzero", False),
    ],
)
def test_whispercpp_run_counts_only_fresh_cuda_output_on_proven_device(
    rc: int,
    has_output: bool,
    backend: str,
    device_name: str,
    ok: bool,
    reason: str,
    verified: bool,
) -> None:
    from tools.research.nvidia_asr.bench_whispercpp import assess_run

    parsed = {
        "gpu_backend": backend,
        "cuda_devices": [{"index": 0, "name": device_name, "compute_capability": "6.1"}],
    }
    identity = match_identity(_UUID_B, _SMI)
    assert assess_run(rc, has_output, parsed, 0, identity) == {
        "ok": ok,
        "reason": reason,
        "device_verified": verified,
    }


def test_probe_without_gpu_reports_not_run() -> None:
    from tools.research.nvidia_asr.probe import build_report

    report = build_report(nvidia_smi=None, ct2=None)
    assert report["status"] == "NOT_RUN"
    json.dumps(report)  # serializable
