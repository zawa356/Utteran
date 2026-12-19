"""Synthetic tests for tools/public_artifact_scan.py (#16 artifact privacy scan).

Every private-looking value is assembled at runtime so the repository's own public
scanners never see a real-shaped secret in this file.
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import struct
import sys
import tarfile
import zipfile
import zlib
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

_TOOL = Path(__file__).parents[1] / "tools" / "public_artifact_scan.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("public_artifact_scan", _TOOL)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return module


PAS = _load()

# Runtime-assembled sensitive values (never literal in the source).
ACCOUNT = "zq" + "private" + "person"
USER_PATH = "C:" + "\\" + "Users" + "\\" + ACCOUNT + "\\" + "secret-project"
HOME_PATH = "/ho" + "me/" + ACCOUNT + "/notes"
EMAIL = ACCOUNT + "@" + "corp" + "mail.test"
TOKEN = "hf" + "_" + "Q7rT2mX9pL4vB8nK3cW6zY1s"
SECRET_MEMBER = "out/" + ACCOUNT + "-meeting"
SENSITIVE = (ACCOUNT, USER_PATH, HOME_PATH, EMAIL, TOKEN, SECRET_MEMBER)


def _wav() -> bytes:
    body = b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, 8000, 16000, 2, 16) + b"data\0\0\0\0"
    return b"RIFF" + struct.pack("<I", len(body)) + body


def _zip_bytes(
    members: list[tuple[str, bytes]], *, compression: int = zipfile.ZIP_DEFLATED
) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=compression) as archive:
        for name, data in members:
            archive.writestr(name, data)
    return buffer.getvalue()


def _write(tmp_path: Path, name: str, data: bytes) -> Path:
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _run(argv: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    code = PAS.main(argv)
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def _assert_value_free(text: str, *extra: str) -> None:
    for value in (*SENSITIVE, *extra):
        assert value not in text


def _detectors(report: dict[str, Any], severity: str | None = None) -> set[str]:
    return {
        f["detector"] for f in report["findings"] if severity is None or f["severity"] == severity
    }


def _pe(*, overlay: bytes = b"", extra_section_data: bytes = b"") -> bytes:
    """Minimal PE32+ with one 0x200-byte section and an optional overlay."""
    header = bytearray(0x200)
    header[0:2] = b"MZ"
    struct.pack_into("<I", header, 0x3C, 0x40)
    header[0x40:0x44] = b"PE\0\0"
    optional_size = 112 + 16 * 8
    struct.pack_into("<HHIIIHH", header, 0x44, 0x8664, 1, 0, 0, 0, optional_size, 0x22)
    optional = 0x58
    struct.pack_into("<H", header, optional, 0x20B)
    struct.pack_into("<I", header, optional + 108, 16)
    section = optional + optional_size
    header[section : section + 8] = b".text\0\0\0"
    struct.pack_into("<IIII", header, section + 8, 0x200, 0x1000, 0x200, 0x200)
    body = (extra_section_data + bytes(0x200))[:0x200]
    return bytes(header) + body + overlay


# --- verdicts -----------------------------------------------------------------------


def test_clean_zip_is_complete_and_exit_zero(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    artifact = _write(
        tmp_path,
        "clean.zip",
        _zip_bytes([("whisper-cli.exe", _pe()), ("licenses/LICENSE", b"MIT License\n")]),
    )
    report_path = tmp_path / "out" / "report.json"
    code, output = _run(
        ["--input", str(artifact), "--report", str(report_path), "--fail-on-findings"], capsys
    )
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert code == PAS.EXIT_CLEAN
    assert report["verdict"] == "clean"
    assert report["inputs"][0]["status"] == "complete"
    assert report["inputs"][0]["sha256"] == hashlib.sha256(artifact.read_bytes()).hexdigest()
    assert report["inputs"][0]["coverage"]["pe_files_raw_strings"] == 1
    assert str(tmp_path) not in output


def test_private_values_block_and_never_leave_the_process(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    members = [
        ("config/settings.ini", f"root={USER_PATH}\nmail={EMAIL}\n".encode()),
        ("bin/tool.dll", b"\0\0" + TOKEN.encode() + b"\0" + HOME_PATH.encode() + b"\0"),
        (SECRET_MEMBER + ".wav", _wav()),
        ("data/sample.bin", _wav()),
        (".env", b"KEY=1\n"),
        ("output/transcript.json", b"{}"),
        ("logs/run.log", b"started\n"),
        ("cache/huggingface/x.txt", b"x"),
    ]
    artifact = _write(tmp_path, ACCOUNT + "-build.zip", _zip_bytes(members))
    before = artifact.read_bytes()
    report_path = tmp_path / "report.json"
    code, output = _run(
        ["--input", str(artifact), "--report", str(report_path), "--fail-on-findings"], capsys
    )
    report_text = report_path.read_text(encoding="utf-8")
    report = json.loads(report_text)

    assert code == PAS.EXIT_BLOCKING
    assert report["verdict"] == "blocking"
    assert {
        "absolute-user-path",
        "email-address",
        "hugging-face-token",
        "media-file-path",
        "media-content-signature",
        "environment-file",
    } <= _detectors(report, "blocking")
    assert {"transcript-or-result-path", "log-file", "cache-directory"} <= _detectors(
        report, "review"
    )
    # Entries are identified only by position.
    assert all(f["entry"].startswith("e") for f in report["findings"])
    _assert_value_free(output + report_text, artifact.name, str(tmp_path), ".wav", "settings")
    assert artifact.read_bytes() == before


def test_without_fail_flag_blocking_reports_but_exits_zero(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    artifact = _write(tmp_path, "a.zip", _zip_bytes([("a.txt", EMAIL.encode())]))
    code, output = _run(["--input", str(artifact)], capsys)
    assert code == PAS.EXIT_CLEAN
    assert "verdict=blocking" in output
    _assert_value_free(output)


def test_utf16le_strings_are_scanned(tmp_path: Path) -> None:
    data = b"\x01\x02" + USER_PATH.encode("utf-16-le") + b"\0\0"
    for name, payload in (("even.bin", data), ("odd.bin", b"\x03" + data)):
        artifact = _write(tmp_path, name + ".zip", _zip_bytes([(name, payload)]))
        report = PAS.scan_inputs([artifact])
        hits = [f for f in report["findings"] if f["detector"] == "absolute-user-path"]
        assert hits and hits[0]["where"] == "content-utf16le"
        assert report["verdict"] == "blocking"


def test_known_false_positives_are_info_not_blocking(tmp_path: Path) -> None:
    runner_path = "C:" + "/" + "Users" + "/" + "runneradmin" + "/work/build"
    placeholder = "C:" + "/" + "Users" + "/" + "<user>" + "/data"
    notice_mail = "maintainer" + "@" + "upstream" + "project.test"
    members = [
        ("whisper.dll", b"\0" + runner_path.encode() + b"\0" + placeholder.encode() + b"\0"),
        (
            "licenses/THIRD-PARTY-NOTICES.txt",
            f"Copyright (c) 2024 Upstream <{notice_mail}>\n".encode(),
        ),
    ]
    report = PAS.scan_inputs([_write(tmp_path, "fp.zip", _zip_bytes(members))])
    assert report["verdict"] == "clean"
    assert {"ci-runner-user-path", "absolute-user-path", "license-copyright-email"} <= (
        _detectors(report, "info")
    )
    # The same address outside a copyright line of a license file still blocks.
    other = PAS.scan_inputs(
        [_write(tmp_path, "fp2.zip", _zip_bytes([("README.txt", notice_mail.encode())]))]
    )
    assert other["verdict"] == "blocking"
    # A license file name alone is not an exception.
    unlined = PAS.scan_inputs(
        [
            _write(
                tmp_path, "fp3.zip", _zip_bytes([("LICENSE", f"contact {notice_mail}\n".encode())])
            )
        ]
    )
    assert unlined["verdict"] == "blocking"


def test_reviewed_fixture_needs_exact_path_and_blob(tmp_path: Path) -> None:
    path, _blob = sorted(PAS.SCAN.REVIEWED_MEDIA)[0]
    content = (Path(__file__).parents[1] / path).read_bytes()
    exact = PAS.scan_inputs([_write(tmp_path, "r1.zip", _zip_bytes([(path, content)]))])
    moved = PAS.scan_inputs([_write(tmp_path, "r2.zip", _zip_bytes([("x/" + path, content)]))])
    assert exact["verdict"] == "clean"
    assert {"reviewed-synthetic-media", "media-content-signature"} <= _detectors(exact, "info")
    assert moved["verdict"] == "blocking"


# --- archive structure --------------------------------------------------------------


def test_unsafe_names_duplicates_and_collisions_block(tmp_path: Path) -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name in ("../escape.txt", "/abs.txt", "C:/drive.txt", "CON.txt", "Dup.txt", "dup.txt"):
            archive.writestr(name, b"x")
        with pytest.warns(UserWarning):
            archive.writestr("Dup.txt", b"y")
    report = PAS.scan_inputs([_write(tmp_path, "names.zip", buffer.getvalue())])
    assert {
        "traversal-name",
        "absolute-name",
        "windows-reserved-name",
        "duplicate-name",
        "case-collision-name",
    } <= _detectors(report, "blocking")
    assert not (tmp_path.parent / "escape.txt").exists()


def test_nested_archives_are_descended_with_positional_ids(tmp_path: Path) -> None:
    inner_zip = _zip_bytes([("deep/config.txt", TOKEN.encode())])
    tar_buffer = io.BytesIO()
    with tarfile.open(fileobj=tar_buffer, mode="w:gz") as archive:
        info = tarfile.TarInfo("inner.zip")
        info.size = len(inner_zip)
        archive.addfile(info, io.BytesIO(inner_zip))
    outer = _zip_bytes([("readme.txt", b"ok"), ("payload.tar.gz", tar_buffer.getvalue())])
    report = PAS.scan_inputs([_write(tmp_path, "outer.zip", outer)])
    token_hits = [f for f in report["findings"] if f["detector"] == "hugging-face-token"]
    assert [f["entry"] for f in token_hits] == ["e2/e1/e1"]
    assert report["inputs"][0]["coverage"]["nested_archives"] == 2

    limited = PAS.scan_inputs([tmp_path / "outer.zip"], limits=PAS.Limits(max_depth=2))
    assert limited["verdict"] == "incomplete"
    assert "nest_depth_limit" in limited["inputs"][0]["unknown"]


def _set_encrypted_flag(data: bytes) -> bytes:
    raw = bytearray(data)
    local = raw.find(b"PK\x03\x04")
    central = raw.find(b"PK\x01\x02")
    raw[local + 6] |= 0x1
    raw[central + 8] |= 0x1
    return bytes(raw)


def test_encrypted_corrupt_and_unsupported_are_incomplete(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    encrypted = _write(tmp_path, "enc.zip", _set_encrypted_flag(_zip_bytes([("a.txt", b"hidden")])))
    code, output = _run(["--input", str(encrypted), "--fail-on-findings"], capsys)
    assert code == PAS.EXIT_INCOMPLETE
    assert "encrypted_entry" in output

    good = _zip_bytes([("a.txt", b"hello world " * 50)], compression=zipfile.ZIP_STORED)
    crc_broken = bytearray(good)
    position = crc_broken.find(b"hello")
    crc_broken[position] ^= 0xFF
    truncated = good[: len(good) // 2]
    cases = {
        "crc.zip": (bytes(crc_broken), "corrupt_entry"),
        "trunc.zip": (truncated, "archive_malformed"),
        "data.7z": (b"7z\xbc\xaf\x27\x1c" + bytes(64), "unsupported_archive_format"),
        "data.gz": (b"\x1f\x8b\x08\x00" + bytes(16), "unsupported_compressed_format"),
    }
    for name, (payload, reason) in cases.items():
        report = PAS.scan_inputs([_write(tmp_path, name, payload)])
        assert report["verdict"] == "incomplete", name
        unknown = set(report["inputs"][0]["unknown"])
        # A truncated gzip may already fail as a (compressed) tar; either way it is unread.
        allowed = {reason, "archive_malformed"} if name.endswith(".gz") else {reason}
        assert allowed & unknown, name


def test_bytes_outside_archive_structure_are_not_skipped(tmp_path: Path) -> None:
    # A zero block makes tarfile.is_tarfile() accept any data; the content must still be read.
    zero_led = _zip_bytes([("blob.bin", bytes(1024) + TOKEN.encode())])
    report = PAS.scan_inputs([_write(tmp_path, "zero.zip", zero_led)])
    assert "hugging-face-token" in _detectors(report, "blocking")
    top = PAS.scan_inputs([_write(tmp_path, "zero.bin", bytes(1024) + TOKEN.encode())])
    assert top["inputs"][0]["kind"] == "file"
    assert "hugging-face-token" in _detectors(top, "blocking")

    appended = _write(tmp_path, "tail.zip", _zip_bytes([("a.txt", b"ok")]) + b"extra")
    prefixed = _write(tmp_path, "head.zip", b"junk" + _zip_bytes([("a.txt", b"ok")]))
    for path, reason in ((appended, "archive_trailing_data"), (prefixed, "archive_prefix_data")):
        result = PAS.scan_inputs([path])
        assert result["verdict"] == "incomplete"
        assert reason in result["inputs"][0]["unknown"]

    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        info = tarfile.TarInfo("a.txt")
        info.size = 2
        archive.addfile(info, io.BytesIO(b"ok"))
    tar_tail = PAS.scan_inputs([_write(tmp_path, "t.tar", buffer.getvalue() + TOKEN.encode())])
    hits = [f for f in tar_tail["findings"] if f["detector"] == "hugging-face-token"]
    assert hits and hits[0]["where"] == "trailing-data"


def _deflate(data: bytes) -> bytes:
    compressor = zlib.compressobj(9, zlib.DEFLATED, -15)
    return compressor.compress(data) + compressor.flush()


def _raw_zip(entries: list[dict[str, Any]]) -> bytes:
    """Hand-built ZIP so tests can place bytes where zipfile never writes them.

    Each entry: name, content, method (0 stored / 8 deflate), and optionally region
    (the stored bytes, default derived from content), gap_after, local_extra,
    central_extra, file_size (declared size; the CRC covers only that many bytes).
    """
    body = bytearray()
    central = bytearray()
    for entry in entries:
        name = entry["name"].encode()
        content = entry["content"]
        method = entry.get("method", 0)
        region = entry.get("region", content if method == 0 else _deflate(content))
        local_extra = entry.get("local_extra", b"")
        central_extra = entry.get("central_extra", b"")
        declared = entry.get("file_size", len(content))
        crc = zlib.crc32(content[:declared])
        offset = len(body)
        body += struct.pack(
            "<4sHHHHHIIIHH",
            b"PK\x03\x04",
            20,
            0,
            method,
            0,
            0,
            crc,
            len(region),
            declared,
            len(name),
            len(local_extra),
        )
        body += name + local_extra + region + entry.get("gap_after", b"")
        central += struct.pack(
            "<4sHHHHHHIIIHHHHHII",
            b"PK\x01\x02",
            20,
            20,
            0,
            method,
            0,
            0,
            crc,
            len(region),
            declared,
            len(name),
            len(central_extra),
            0,
            0,
            0,
            0,
            offset,
        )
        central += name + central_extra
    end = struct.pack(
        "<4sHHHHIIH", b"PK\x05\x06", 0, 0, len(entries), len(entries), len(central), len(body), 0
    )
    return bytes(body + central + end)


def _extra_field(data: bytes) -> bytes:
    return struct.pack("<HH", 0xCAFE, len(data)) + data


def test_zip_bytes_outside_member_content_are_scanned(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Review P1: extra fields, bytes after a compressed stream and gaps between members."""
    cases = {
        "central-extra": [
            {"name": "a.txt", "content": b"ok", "central_extra": _extra_field(TOKEN.encode())}
        ],
        "local-extra": [
            {"name": "a.txt", "content": b"ok", "local_extra": _extra_field(USER_PATH.encode())}
        ],
        "member-trailing-data": [
            {
                "name": "a.txt",
                "content": b"ok" * 20,
                "method": 8,
                "region": _deflate(b"ok" * 20) + EMAIL.encode(),
            }
        ],
        "archive-gap": [
            {"name": "a.txt", "content": b"ok", "gap_after": b"\0" + TOKEN.encode()},
            {"name": "b.txt", "content": b"ok"},
        ],
    }
    for where, entries in cases.items():
        artifact = _write(tmp_path, f"{where}.zip", _raw_zip(entries))
        with zipfile.ZipFile(artifact) as archive:  # stays a valid archive for zipfile
            assert all(archive.read(info) for info in archive.infolist())
        report_path = tmp_path / f"{where}.json"
        code, output = _run(
            ["--input", str(artifact), "--report", str(report_path), "--fail-on-findings"],
            capsys,
        )
        report_text = report_path.read_text(encoding="utf-8")
        report = json.loads(report_text)
        hits = [f for f in report["findings"] if f["severity"] == "blocking"]
        assert code == PAS.EXIT_BLOCKING, where
        assert any(f["where"].startswith(where) for f in hits), where
        _assert_value_free(output + report_text)

    clean = PAS.scan_inputs(
        [_write(tmp_path, "clean-raw.zip", _raw_zip([{"name": "a.txt", "content": b"ok"}]))]
    )
    assert clean["verdict"] == "clean" and clean["inputs"][0]["status"] == "complete"


def test_zip_directory_names_with_data_and_size_mismatch_block(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Re-review P1: a name ending in "/" can carry data, and a member can hold more
    bytes than its declared size; neither may stay unread."""
    secret = TOKEN.encode()
    cases = {
        "dir-stored": (
            [{"name": "notes/", "content": b"x " + secret}],
            {"directory-entry-with-data", "hugging-face-token"},
        ),
        "dir-deflate": (
            [{"name": "notes/", "content": b"x " + secret, "method": 8}],
            {"directory-entry-with-data", "hugging-face-token"},
        ),
        "excess-stored": (
            [{"name": "a.txt", "content": b"ok" + secret, "file_size": 2}],
            {"declared-size-mismatch", "hugging-face-token"},
        ),
        "excess-deflate": (
            [{"name": "a.txt", "content": b"ok" + secret, "method": 8, "file_size": 2}],
            {"declared-size-mismatch", "hugging-face-token"},
        ),
    }
    for label, (entries, expected) in cases.items():
        artifact = _write(tmp_path, f"{label}.zip", _raw_zip(entries))
        with zipfile.ZipFile(artifact) as archive:  # zipfile itself reads it without error
            info = archive.infolist()[0]
            assert archive.read(info) == entries[0]["content"][: info.file_size]
        report_path = tmp_path / f"{label}.json"
        code, output = _run(
            ["--input", str(artifact), "--report", str(report_path), "--fail-on-findings"],
            capsys,
        )
        report_text = report_path.read_text(encoding="utf-8")
        report = json.loads(report_text)
        assert code == PAS.EXIT_BLOCKING, label
        assert expected <= _detectors(report, "blocking"), label
        _assert_value_free(output + report_text, "notes")

    empty_dir = _raw_zip([{"name": "notes/", "content": b""}, {"name": "a.txt", "content": b"ok"}])
    clean = PAS.scan_inputs([_write(tmp_path, "empty-dir.zip", empty_dir)])
    assert clean["verdict"] == "clean" and clean["inputs"][0]["status"] == "complete"


def test_skipped_members_are_not_decompressed_again_and_rereads_are_bounded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Re-review P2: the layout check must not re-decompress members skipped for a limit,
    and its decompression obeys an output cap and the deadline."""
    members = [("zeros.bin", bytes(200_000)), ("a.txt", b"ok" * 100)]
    artifact = _write(tmp_path, "skip.zip", _zip_bytes(members))
    calls: list[int] = []
    original = PAS._stream_leftover

    def counting(*args: Any, **kwargs: Any) -> Any:
        calls.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(PAS, "_stream_leftover", counting)
    report = PAS.scan_inputs([artifact], limits=PAS.Limits(ratio_min_bytes=1000, max_ratio=10))
    assert report["verdict"] == "incomplete"
    assert "compression_ratio_limit" in report["inputs"][0]["unknown"]
    assert len(calls) == 1  # only the member that was actually read

    region = _deflate(bytes(200_000))
    capped = PAS._stream_leftover(
        io.BytesIO(region),
        0,
        len(region),
        "deflate",
        multi=False,
        limit=1 << 30,
        deadline=float("inf"),
        max_output=1000,
    )
    expired = PAS._stream_leftover(
        io.BytesIO(region),
        0,
        len(region),
        "deflate",
        multi=False,
        limit=1 << 30,
        deadline=0.0,
        max_output=1 << 30,
    )
    assert capped[1] == "too_large"
    assert expired[1] == "time_limit"


def test_zip_member_with_unprovable_layout_is_incomplete(tmp_path: Path) -> None:
    # A deflate stream that never ends inside its region cannot be called covered.
    region = _deflate(b"ok" * 20)[:-2]
    entries = [{"name": "a.txt", "content": b"ok" * 20, "method": 8, "region": region}]
    report = PAS.scan_inputs([_write(tmp_path, "cut.zip", _raw_zip(entries))])
    assert report["verdict"] == "incomplete"


def test_tar_bytes_outside_members_are_scanned(tmp_path: Path) -> None:
    """Review P1: padding after data, data after the tar end inside a compressed stream,
    and raw bytes after the compressed stream."""
    import bz2

    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.USTAR_FORMAT) as archive:
        info = tarfile.TarInfo("a.txt")
        info.size = 2
        archive.addfile(info, io.BytesIO(b"ok"))
    plain = buffer.getvalue()

    padded = bytearray(plain)
    padded[512 + 2 : 512 + 2 + len(TOKEN)] = TOKEN.encode()
    cases = {
        "tar-padding": ("pad.tar", bytes(padded)),
        "trailing-data": ("inner.tar.gz", gzip_bytes(plain + EMAIL.encode())),
    }
    after_gzip = gzip_bytes(plain) + b"\n" + TOKEN.encode()
    after_bz2 = bz2.compress(plain) + b"\n" + TOKEN.encode()
    for where, (name, payload) in cases.items():
        report = PAS.scan_inputs([_write(tmp_path, name, payload)])
        assert report["inputs"][0]["kind"] == "tar", name
        assert any(
            f["where"] == where and f["severity"] == "blocking" for f in report["findings"]
        ), name
        _assert_value_free(json.dumps(report))
    for name, payload in (("after.tar.gz", after_gzip), ("after.tar.bz2", after_bz2)):
        report = PAS.scan_inputs([_write(tmp_path, name, payload)])
        assert report["verdict"] == "blocking", name
        assert any(f["where"] == "trailing-data" for f in report["findings"]), name
        _assert_value_free(json.dumps(report))

    clean = PAS.scan_inputs([_write(tmp_path, "clean.tar.gz", gzip_bytes(plain))])
    assert clean["verdict"] == "clean" and clean["inputs"][0]["status"] == "complete"


def gzip_bytes(data: bytes) -> bytes:
    import gzip

    return gzip.compress(data, mtime=0)


def test_size_ratio_and_count_limits_are_incomplete(tmp_path: Path) -> None:
    bomb = _write(tmp_path, "bomb.zip", _zip_bytes([("zeros.bin", bytes(200_000))]))
    ratio = PAS.scan_inputs([bomb], limits=PAS.Limits(ratio_min_bytes=1000, max_ratio=10))
    assert "compression_ratio_limit" in ratio["inputs"][0]["unknown"]
    big = PAS.scan_inputs([bomb], limits=PAS.Limits(max_entry_bytes=1000))
    assert "entry_too_large" in big["inputs"][0]["unknown"]
    many = _write(tmp_path, "many.zip", _zip_bytes([(f"f{i}.txt", b"x") for i in range(10)]))
    count = PAS.scan_inputs([many], limits=PAS.Limits(max_entries=5))
    assert "entry_count_limit" in count["inputs"][0]["unknown"]
    total = PAS.scan_inputs([many], limits=PAS.Limits(max_total_bytes=3))
    assert "total_size_limit" in total["inputs"][0]["unknown"]
    for report in (ratio, big, count, total):
        assert report["verdict"] == "incomplete"


def test_tar_owner_links_and_special_entries_need_review(tmp_path: Path) -> None:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        info = tarfile.TarInfo("pkg/a.txt")
        info.size = 2
        info.uname = ACCOUNT
        archive.addfile(info, io.BytesIO(b"ok"))
        link = tarfile.TarInfo("pkg/link")
        link.type = tarfile.SYMTYPE
        link.linkname = "../../outside"
        archive.addfile(link)
        fifo = tarfile.TarInfo("pkg/fifo")
        fifo.type = tarfile.FIFOTYPE
        archive.addfile(fifo)
    report = PAS.scan_inputs([_write(tmp_path, "src.tar", buffer.getvalue())])
    assert report["inputs"][0]["kind"] == "tar"
    assert {"tar-owner-name", "link-entry", "special-entry"} <= _detectors(report, "review")
    assert ACCOUNT not in json.dumps(report)


# --- installers / PE ----------------------------------------------------------------


def test_pe_overlay_and_packed_payloads_are_not_called_complete(tmp_path: Path) -> None:
    plain = PAS.scan_inputs([_write(tmp_path, "plain.exe", _pe())])
    assert plain["inputs"][0]["kind"] == "pe" and plain["verdict"] == "clean"

    overlay = PAS.scan_inputs([_write(tmp_path, "setup.exe", _pe(overlay=bytes(4096)))])
    assert "pe_overlay_not_extracted" in overlay["inputs"][0]["unknown"]
    marker = b"MEI\x0c\x0b\x0a\x0b\x0e"
    packed = PAS.scan_inputs([_write(tmp_path, "gui.exe", _pe(extra_section_data=marker))])
    assert "pyinstaller_archive_not_extracted" in packed["inputs"][0]["unknown"]
    broken = PAS.scan_inputs([_write(tmp_path, "broken.exe", b"MZ" + bytes(10))])
    assert "pe_malformed" in broken["inputs"][0]["unknown"]
    for report in (overlay, packed, broken):
        assert report["verdict"] == "incomplete"


# --- directories and refused inputs -------------------------------------------------


def test_staging_directory_links_are_not_followed(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text(TOKEN, encoding="utf-8")
    staging = tmp_path / "staging"
    (staging / "app").mkdir(parents=True)
    (staging / "app" / "readme.txt").write_text("ok", encoding="utf-8")
    try:
        os.symlink("../../outside/secret.txt", staging / "app" / "link.txt")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    report = PAS.scan_inputs([staging])
    assert report["inputs"][0]["kind"] == "directory"
    assert "link-entry" in _detectors(report, "review")
    assert "hugging-face-token" not in _detectors(report)
    assert report["verdict"] == "clean"


def test_refused_inputs_exit_three_without_paths(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    missing = tmp_path / ACCOUNT / "missing.zip"
    code, output = _run(["--input", str(missing)], capsys)
    assert code == PAS.EXIT_ERROR and "input_unreadable" in output
    _assert_value_free(output, str(tmp_path))

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    code, output = _run(["--input", str(tmp_path)], capsys)
    assert code == PAS.EXIT_ERROR and "input_is_broad_root" in output

    artifact = _write(tmp_path, "x.zip", _zip_bytes([("a.txt", b"x")]))
    code, output = _run(["--input", str(artifact), "--expect-sha256", "0" * 64], capsys)
    assert code == PAS.EXIT_ERROR and "sha256_mismatch" in output

    staging = tmp_path / "stage"
    staging.mkdir()
    code, output = _run(["--input", str(staging), "--report", str(staging / "r.json")], capsys)
    assert code == PAS.EXIT_ERROR and "report_inside_input" in output
    assert not (staging / "r.json").exists()

    link = tmp_path / "link.zip"
    try:
        os.symlink(artifact, link)
    except (OSError, NotImplementedError):
        return
    code, output = _run(["--input", str(link)], capsys)
    assert code == PAS.EXIT_ERROR and "input_is_link" in output


def test_errors_and_usage_never_print_exception_text_or_arguments(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def explode(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError(TOKEN + " " + USER_PATH)

    monkeypatch.setattr(PAS, "scan_inputs", explode)
    artifact = _write(tmp_path, "x.zip", _zip_bytes([("a.txt", b"x")]))
    code, output = _run(["--input", str(artifact)], capsys)
    assert code == PAS.EXIT_ERROR and "internal_error" in output
    _assert_value_free(output)

    with pytest.raises(SystemExit) as raised:
        PAS.main(["--bogus", USER_PATH])
    assert raised.value.code == PAS.EXIT_ERROR
    _assert_value_free(capsys.readouterr().err)


# --- sprint 2: pinned upstream notice (Rust std COPYRIGHT-library.html) ----------------


def test_pinned_notice_digest_matches_the_third_party_manifest() -> None:
    manifest = json.loads(
        (Path(__file__).parents[1] / "packaging" / "third_party" / "manifest.json").read_text(
            encoding="utf-8"
        )
    )
    digests = {
        digest
        for entry in manifest["components"]
        for name, digest in (entry.get("sysroot_files") or {}).items()
        if name.endswith("/COPYRIGHT-library.html")
    }
    assert digests and digests == set(PAS.PINNED_NOTICE_SHA256["copyright-library.html"])


def test_pinned_notice_only_downgrades_its_own_emails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    contributor = "contributor" + "@" + "upstream" + "project.test"
    notice = f"<li>Some crate by A. Person &lt;{contributor}&gt;</li>\n<p>{TOKEN}</p>\n".encode()
    digest = hashlib.sha256(notice).hexdigest()
    monkeypatch.setitem(PAS.PINNED_NOTICE_SHA256, "copyright-library.html", frozenset({digest}))

    pinned = PAS.scan_inputs(
        [
            _write(
                tmp_path,
                "pinned.zip",
                _zip_bytes([("THIRD_PARTY_LICENSES/rust/COPYRIGHT-library.html", notice)]),
            )
        ]
    )
    assert "pinned-license-notice-email" in _detectors(pinned, "info")
    assert "email-address" not in _detectors(pinned, "blocking")
    # Other detectors in the same pinned file are judged as usual (the token still blocks).
    assert pinned["verdict"] == "blocking"
    assert _detectors(pinned, "blocking")

    # Same name, other bytes (another address): blocking as before.
    other = notice.replace(contributor.encode(), EMAIL.encode())
    changed = PAS.scan_inputs(
        [
            _write(
                tmp_path,
                "changed.zip",
                _zip_bytes([("THIRD_PARTY_LICENSES/rust/COPYRIGHT-library.html", other)]),
            )
        ]
    )
    assert "email-address" in _detectors(changed, "blocking")
    assert "pinned-license-notice-email" not in _detectors(changed, "info")

    # Same bytes under another name: no exception.
    renamed = PAS.scan_inputs(
        [_write(tmp_path, "renamed.zip", _zip_bytes([("docs/notice.html", notice)]))]
    )
    assert "email-address" in _detectors(renamed, "blocking")
    assert "pinned-license-notice-email" not in _detectors(renamed, "info")


def test_empty_deflate_directory_is_not_a_directory_with_data(tmp_path: Path) -> None:
    """Sprint 2: .NET ZipArchive (build.ps1) stores an empty folder as an empty deflate
    stream (2 bytes, declared size 0). Only that exact shape is accepted."""
    empty = _raw_zip([{"name": "src/empty/", "content": b"", "method": 8}])
    report = PAS.scan_inputs([_write(tmp_path, "empty-dir.zip", empty)])
    assert report["verdict"] == "clean" and report["inputs"][0]["status"] == "complete"
    assert "empty-deflate-directory" in _detectors(report, "info")

    secret = TOKEN.encode()
    bad = {
        # empty stream followed by bytes inside the member region
        "trailing": {"name": "d/", "content": b"", "method": 8, "region": _deflate(b"") + secret},
        # declared empty but the stream decompresses to data
        "data": {"name": "d/", "content": secret, "method": 8, "file_size": 0},
        # stored (not deflate) bytes under a directory name
        "stored": {"name": "d/", "content": b"", "region": secret, "file_size": 0},
    }
    for label, entry in bad.items():
        result = PAS.scan_inputs([_write(tmp_path, f"bad-{label}.zip", _raw_zip([entry]))])
        assert "empty-deflate-directory" not in _detectors(result), label
        assert result["verdict"] != "clean", label
        assert "directory-entry-with-data" in _detectors(result, "blocking"), label
