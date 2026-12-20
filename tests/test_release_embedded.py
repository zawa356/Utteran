"""#145 review P1: raw exe/installer hits are explained only by the exact embedded layout.

Synthetic PE images with a PyInstaller CArchive or Inno Setup 6.7 data, built here byte by
byte (no PyInstaller, no Inno Setup). Mail addresses are assembled at runtime.
"""

from __future__ import annotations

import lzma
import marshal
import struct
import sys
import zlib
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "tools"))

from release_dryrun import attribution, embedded
from release_dryrun.privacy_gate import _scanner

SECTION_AT = 0x400
SECTION_SIZE = 0x200
OVERLAY = SECTION_AT + SECTION_SIZE


def _mail(user: str = "someone") -> bytes:
    return user.encode() + b"@" + b"private" + b"mail.test"


def pe_image(section: bytes = b"") -> bytearray:
    """A minimal PE32+ image with one section of SECTION_SIZE raw bytes at SECTION_AT."""
    image = bytearray(OVERLAY)
    image[0:2] = b"MZ"
    struct.pack_into("<I", image, 0x3C, 0x40)
    image[0x40:0x44] = b"PE\0\0"
    struct.pack_into("<HHIIIHH", image, 0x44, 0x8664, 1, 0, 0, 0, 240, 0x22)
    optional = 0x58
    struct.pack_into("<H", image, optional, 0x20B)
    table = optional + 240
    image[table : table + 8] = b".rsrc\0\0\0"
    struct.pack_into("<IIII", image, table + 8, SECTION_SIZE, 0x1000, SECTION_SIZE, SECTION_AT)
    image[SECTION_AT : SECTION_AT + len(section)] = section
    return image


# --------------------------------------------------------------------------- PyInstaller


def carchive(entries: list[tuple[bytes, bool, bytes]], *, pyz: list[bytes] | None = None) -> bytes:
    """PKG bytes: entries (name, compress, data), optional PYZ of zlib streams, TOC, cookie."""
    body = bytearray()
    toc = bytearray()

    def add(name: bytes, flag: int, typecode: bytes, stored: bytes, size: int) -> None:
        offset = len(body)
        body.extend(stored)
        padded = name + b"\0" * (16 - len(name) % 16)
        toc.extend(
            struct.pack("!IIIIBc", 18 + len(padded), offset, len(stored), size, flag, typecode)
        )
        toc.extend(padded)

    for name, compress, data in entries:
        stored = zlib.compress(data) if compress else data
        add(name, int(compress), b"x", stored, len(data))
    if pyz is not None:
        streams = b"".join(zlib.compress(item) for item in pyz)
        toc_offset = 17 + len(streams)
        archive = b"PYZ\0" + b"\x01\x02\x03\x04" + struct.pack("!i", toc_offset) + b"\0" * 5
        archive += streams + marshal.dumps([("m", (0, 17, 0))])
        add(b"PYZ.pyz", 0, b"z", archive, len(archive))
    toc_offset = len(body)
    body.extend(toc)
    length = len(body) + 88
    cookie = struct.pack(
        "!8sIIII64s", embedded.PYI_COOKIE, length, toc_offset, len(toc), 312, b"python312.dll"
    )
    return bytes(body) + cookie


def gui_exe(pkg: bytes, *, tail: bytes = b"") -> bytes:
    return bytes(pe_image()) + pkg + tail


def test_pyinstaller_layout_reads_entries_pyz_streams_and_toc() -> None:
    pkg = carchive(
        [(b"data.bin", True, b"hello " * 100), (b"plain.txt", False, b"stored")],
        pyz=[b"module one" * 20, b"module two" * 20],
    )
    layout = embedded.pyinstaller_layout(gui_exe(pkg))
    assert layout.findings == []
    kinds = [region.kind for region in layout.regions]
    assert kinds == [
        "pyinstaller-zlib-entry",
        "pyinstaller-stored-entry",
        "pyinstaller-pyz-entry",
        "pyinstaller-pyz-entry",
    ]
    assert layout.regions[0].decoded() == b"hello " * 100
    assert layout.regions[3].decoded() == b"module two" * 20


def test_an_accidental_match_in_compressed_bytes_is_explained_only_there() -> None:
    plain = bytes(range(256)) * 40
    data = gui_exe(carchive([(b"data.bin", True, plain)]))
    layout = embedded.pyinstaller_layout(data)
    region = layout.regions[0]
    # A byte run of the compressed stream that the decoded bytes do not contain.
    needle = next(
        data[i : i + 6]
        for i in range(region.start + 2, region.end - 6)
        if data[i : i + 6] not in plain and data.count(data[i : i + 6]) == 1
    )
    bucket, evidence = embedded.explain(layout, data, needle)
    assert bucket == "compressed-coincidence:pyinstaller"
    assert evidence == [("pyinstaller-zlib-entry", data.find(needle))]
    # The same bytes in the PE image itself are not inside any embedded region.
    image = bytearray(data)
    image[SECTION_AT : SECTION_AT + 6] = needle
    assert embedded.explain(layout, bytes(image), needle) == (
        "unexplained",
        [("outside-regions", SECTION_AT)],
    )


@pytest.fixture
def ctx(tmp_path: Path) -> attribution.Context:
    root = tmp_path / "checkout"
    root.mkdir()
    return attribution.Context(root, _scanner())


def _exe_buckets(ctx: attribution.Context, data: bytes) -> tuple[set[str], dict]:
    evidence: dict = {}
    counts = attribution.attribute_file(
        ctx, data, name=None, kind="raw-exe", flavor="installer", evidence=evidence
    )
    assert counts, "the synthetic value must be a blocking match"
    return {bucket for _detector, bucket in counts}, evidence


def test_plain_text_after_the_section_end_is_not_a_compressed_payload(
    ctx: attribution.Context,
) -> None:
    """The review's reproduction: a mail address right after the last PE section."""
    bare = bytes(pe_image()) + b"\0" * 8 + _mail() + b"\0" * 32
    buckets, evidence = _exe_buckets(ctx, bare)
    assert buckets == {"unexplained"}
    assert "pyinstaller_cookie_missing" in evidence["layout_findings"]
    raw = attribution.attribute_file(ctx, bare, name=None, kind="raw-installer", flavor="installer")
    assert {bucket for _d, bucket in raw} == {"unexplained"}


def test_plain_text_appended_after_the_archive_or_in_its_toc_stays_unexplained(
    ctx: attribution.Context,
) -> None:
    pkg = carchive([(b"data.bin", True, b"x" * 500)])
    buckets, evidence = _exe_buckets(ctx, gui_exe(pkg, tail=b" " + _mail()))
    assert buckets == {"unexplained"}
    assert "pyinstaller_trailing_bytes" in evidence["layout_findings"]
    named = carchive([(b"a-" + _mail(), True, b"x" * 500)])  # value in the TOC names
    buckets, evidence = _exe_buckets(ctx, gui_exe(named))
    assert buckets == {"unexplained"}
    assert evidence["layout_findings"] == []


def test_a_value_stored_uncompressed_inside_a_zlib_entry_is_not_a_coincidence(
    ctx: attribution.Context,
) -> None:
    text = b"contact " + _mail() + b" end"
    stored_block = zlib.compress(text, 0)  # level 0: the value is plain inside the stream
    assert _mail() in stored_block
    body = stored_block
    toc = (
        struct.pack("!IIIIBc", 18 + 16, 0, len(body), len(text), 1, b"x") + b"data.bin" + b"\0" * 8
    )
    cookie = struct.pack(
        "!8sIIII64s", embedded.PYI_COOKIE, len(body) + len(toc) + 88, len(body), len(toc), 312, b"p"
    )
    buckets, _evidence = _exe_buckets(ctx, gui_exe(body + toc + cookie))
    assert buckets == {"unexplained"}


def test_a_value_in_a_stored_entry_is_left_to_the_payload_scan(ctx: attribution.Context) -> None:
    pkg = carchive([(b"notes.txt", False, b"by " + _mail())])
    buckets, evidence = _exe_buckets(ctx, gui_exe(pkg))
    assert buckets == {"pyinstaller-stored-entry"}
    assert evidence["matches"][0]["regions"][0]["kind"] == "pyinstaller-stored-entry"
    assert _mail().decode() not in repr(evidence)


# --------------------------------------------------------------------------- Inno Setup


def _lzma1_payload(data: bytes) -> bytes:
    lc, lp, pb = 3, 0, 2
    dict_size = 1 << 16
    raw = lzma.compress(
        data,
        format=lzma.FORMAT_RAW,
        filters=[{"id": lzma.FILTER_LZMA1, "lc": lc, "lp": lp, "pb": pb, "dict_size": dict_size}],
    )
    return bytes([(pb * 5 + lp) * 9 + lc]) + struct.pack("<I", dict_size) + raw


def _block(payload: bytes) -> bytes:
    chunks = b"".join(
        struct.pack("<I", zlib.crc32(payload[i : i + 4096])) + payload[i : i + 4096]
        for i in range(0, len(payload), 4096)
    )
    header = struct.pack("<q?", len(chunks), True)
    return struct.pack("<I", zlib.crc32(header)) + header + chunks


def _setup1(data: bytes) -> bytes:
    raw = lzma.compress(
        data, format=lzma.FORMAT_RAW, filters=[{"id": lzma.FILTER_LZMA2, "dict_size": 2 << 20}]
    )
    return embedded.INNO_ZLIB_ID + bytes([18]) + raw


def inno_installer(*, setup1: bytes, tail: bytes = b"", total_delta: int = 0) -> bytes:
    exe_plain = b"setup.e32 " * 300
    setup0 = embedded.INNO_SETUP_ID + b"6.7.0)"
    setup0 = setup0.ljust(64, b"\0") + b"\0" * (4 + 49)
    setup0 += _block(_lzma1_payload(b"header " * 200)) + _block(_lzma1_payload(b"files " * 50))
    exe_block = _block(_lzma1_payload(exe_plain))
    offset1 = OVERLAY
    offset0 = offset1 + len(setup1)
    offset_exe = offset0 + len(setup0)
    total = offset_exe + len(exe_block) + total_delta
    table = struct.pack(
        "<12sIqqIiqqI",
        embedded.INNO_TABLE_ID,
        2,
        total,
        offset_exe,
        len(exe_plain),
        0,
        offset0,
        offset1,
        0,
    )
    table += struct.pack("<I", zlib.crc32(table))
    return bytes(pe_image(table)) + setup1 + setup0 + exe_block + tail


def test_inno_layout_covers_setup1_setup0_and_the_loader_exactly() -> None:
    data = inno_installer(setup1=_setup1(b"payload file bytes " * 500))
    layout = embedded.inno_layout(data)
    assert layout.findings == []
    assert [r.kind for r in layout.regions if not r.range_coded] == [
        "inno-setup-e32",
        "inno-setup0-block",
        "inno-setup0-block",
        "inno-setup1-chunk",
    ]
    coded = [r.kind for r in layout.regions if r.range_coded]
    assert coded.count("inno-lzma1-range-coded") == 3 and "inno-lzma2-packed" in coded
    assert layout.regions[0].decoded() == b"setup.e32 " * 300
    chunk = next(r for r in layout.regions if r.kind == "inno-setup1-chunk")
    assert chunk.decoded() == b"payload file bytes " * 500
    assert layout.regions[0].end == len(data)


def test_inno_accidental_match_is_bound_to_one_chunk_and_offset() -> None:
    plain = bytes(range(256)) * 60
    data = inno_installer(setup1=_setup1(plain))
    layout = embedded.inno_layout(data)
    packed = next(r for r in layout.regions if r.kind == "inno-lzma2-packed")
    needle = next(
        data[i : i + 6]
        for i in range(packed.start, packed.end - 6)
        if data[i : i + 6] not in plain and data.count(data[i : i + 6]) == 1
    )
    assert embedded.explain(layout, data, needle) == (
        "compressed-coincidence:inno-setup",
        [("inno-lzma2-packed", data.find(needle))],
    )


def test_inno_appended_text_and_a_wrong_total_size_are_unexplained(
    ctx: attribution.Context,
) -> None:
    clean = inno_installer(setup1=_setup1(b"x" * 1000))
    assert embedded.inno_layout(clean).findings == []
    appended = inno_installer(setup1=_setup1(b"x" * 1000), tail=b" " + _mail())
    evidence: dict = {}
    counts = attribution.attribute_file(
        ctx, appended, name=None, kind="raw-installer", flavor="installer", evidence=evidence
    )
    assert {bucket for _d, bucket in counts} == {"unexplained"}
    assert "inno_size_mismatch" in evidence["layout_findings"]
    # Text placed between the setup-0 header and its blocks breaks the block structure.
    data = bytearray(inno_installer(setup1=_setup1(b"x" * 1000)))
    start = OVERLAY + len(_setup1(b"x" * 1000)) + 64 + 4
    data[start : start + len(_mail())] = _mail()
    layout = embedded.inno_layout(bytes(data))
    assert embedded.explain(layout, bytes(data), _mail())[0] == "unexplained"


def test_inno_plain_text_in_setup1_instead_of_lzma2_is_unexplained(
    ctx: attribution.Context,
) -> None:
    data = inno_installer(setup1=embedded.INNO_ZLIB_ID + bytes([18]) + b"plain " + _mail())
    evidence: dict = {}
    counts = attribution.attribute_file(
        ctx, data, name=None, kind="raw-installer", flavor="installer", evidence=evidence
    )
    assert {bucket for _d, bucket in counts} == {"unexplained"}
    assert "inno_setup1_invalid" in evidence["layout_findings"]


def test_inno_lzma2_packed_data_proves_a_match_but_an_uncompressed_chunk_does_not(
    ctx: attribution.Context,
) -> None:
    """An LZMA2 uncompressed chunk holds literal bytes: a value there is the payload's own
    text (also in the decoded bytes) and stays unexplained; packed LZMA data proves itself."""
    import random

    noise = random.Random(7).randbytes(20000)  # incompressible: stored in uncompressed chunks
    data = inno_installer(setup1=_setup1(noise[:9000] + b" " + _mail() + b" " + noise[9000:]))
    layout = embedded.inno_layout(data)
    assert layout.findings == []
    bucket, evidence = embedded.explain(layout, data, _mail())
    assert bucket == "unexplained"
    assert evidence[0][0] == "literal-not-attributed:inno-lzma2-stored"
    counts = attribution.attribute_file(
        ctx, data, name=None, kind="raw-installer", flavor="installer"
    )
    assert {b for _d, b in counts} == {"unexplained"}
    # The same literal is explained only when the scan of the files compiled into the
    # installer found and attributed exactly this value.
    assert embedded.explain(layout, data, _mail(), {_mail()}) == (
        "stored-copy-of-attributed-payload:inno-setup",
        [("inno-lzma2-stored", data.find(_mail()))],
    )
    assert embedded.explain(layout, data, _mail(), {_mail("other")})[0] == "unexplained"
    counts = attribution.attribute_file(
        ctx,
        data,
        name=None,
        kind="raw-installer",
        flavor="installer",
        attributed=frozenset({_mail()}),
    )
    assert {b for _d, b in counts} == {"stored-copy-of-attributed-payload:inno-setup"}

    text = b"payload file bytes, numbered " + b" ".join(b"%d" % i for i in range(3000))
    data = inno_installer(setup1=_setup1(text))
    layout = embedded.inno_layout(data)
    packed = [r for r in layout.regions if r.kind == "inno-lzma2-packed"]
    assert packed and all(r.range_coded for r in packed)
    needle = next(
        data[i : i + 5]
        for i in range(packed[0].start, packed[0].end - 5)
        if data.count(data[i : i + 5]) == 1
    )
    # Even if the decoded text happened to contain the same bytes, a match inside the
    # range-coded data of an LZMA chunk is not a stored copy.
    chunk = next(r for r in layout.regions if r.kind == "inno-setup1-chunk")
    chunk._decoded, chunk._done = text + needle, True
    assert embedded.explain(layout, data, needle)[0] == "compressed-coincidence:inno-setup"
    without_packed = embedded.Layout(
        [r for r in layout.regions if not (r.range_coded or r.literal)], []
    )
    assert embedded.explain(without_packed, data, needle)[1][0][0] == (
        "value-in-decoded:inno-setup1-chunk"
    )


def test_unexplained_evidence_names_the_reason_without_the_value() -> None:
    data = gui_exe(carchive([(b"data.bin", True, b"x" * 500)]))
    layout = embedded.pyinstaller_layout(data)
    assert embedded.explain(layout, data, b"absent-bytes") == ("unexplained", [("not-found", -1)])
    assert embedded.explain(layout, data, b"MZ")[1][0][0] == "outside-regions"


def test_payload_values_accept_only_attributed_values_or_zip_compressed_bytes(
    tmp_path: Path,
) -> None:
    """Literal installer data is explained only by what the payload mirror proves."""
    import io
    import zipfile as zf

    mirror = tmp_path / "mirror"
    text = b"module text " + b" ".join(b"%d" % i for i in range(4000))
    buffer = io.BytesIO()
    with zf.ZipFile(buffer, "w", zf.ZIP_DEFLATED) as archive:
        archive.writestr("lib.pyc", text)
    zipped = buffer.getvalue()
    (mirror / "_internal").mkdir(parents=True)
    (mirror / "_internal" / "base_library.zip").write_bytes(zipped)
    (mirror / "notes.txt").write_bytes(b"plain " + _mail("plain"))
    needle = next(
        zipped[i : i + 6]
        for i in range(60, len(zipped) - 200)
        if zipped[i : i + 6] not in text and zipped.count(zipped[i : i + 6]) == 1
    )
    values = attribution.PayloadValues(mirror, frozenset({_mail("known")}))
    assert _mail("known") in values  # attributed by the mirror scan
    assert needle in values  # only inside a deflated member's compressed bytes
    assert _mail("plain") not in values  # raw text of a scanned file, never attributed
    assert _mail("absent") not in values
    assert needle not in attribution.PayloadValues(None, frozenset())


def test_payload_values_accept_a_copyright_line_only_where_the_scanner_exempts_it(
    tmp_path: Path,
) -> None:
    """A literal copy of a license file's copyright line is the scanner's own non-blocking
    case in that file, and only for a verified notice folder; elsewhere it stays open."""
    mirror = tmp_path / "mirror"
    line = b"Copyright (c) 2020 Upstream Author <" + _mail("author") + b">\n"
    notice = mirror / "THIRD_PARTY_LICENSES" / "pkg" / "LICENSE.txt"
    notice.parent.mkdir(parents=True)
    notice.write_bytes(b"MIT License\n\n" + line)
    scanner = _scanner()
    verified = attribution.PayloadValues(mirror, frozenset(), scanner, notices_verified=True)
    assert _mail("author") in verified
    assert verified.reasons[_mail("author")] == "mirror-proven"
    unverified = attribution.PayloadValues(mirror, frozenset(), scanner, notices_verified=False)
    assert _mail("author") not in unverified
    assert unverified.reasons[_mail("author")] == "unattributed-in-file:inside-match:license"
    (mirror / "notes.txt").write_bytes(line)  # same line, not a license file
    again = attribution.PayloadValues(mirror, frozenset(), scanner, notices_verified=True)
    assert _mail("author") not in again
    assert _mail("absent") not in again and again.reasons[_mail("absent")] == "not-in-mirror"


def test_payload_values_accept_a_fragment_of_an_attributed_value_cut_by_a_chunk(
    tmp_path: Path,
) -> None:
    """An LZMA2 chunk boundary can cut a literal: the raw match is then part of a longer
    scanner match of the mirror file, explained only if that whole value is attributed."""
    mirror = tmp_path / "mirror"
    full = _mail("upstream.author")
    (mirror / "_internal").mkdir(parents=True)
    (mirror / "_internal" / "lib.dll").write_bytes(b"\x00credit " + full + b"\x00")
    fragment = full[len(b"upstream.") :]  # what a match starting at the chunk data finds
    scanner = _scanner()
    attributed = attribution.PayloadValues(mirror, frozenset({full}), scanner)
    assert fragment in attributed and attributed.reasons[fragment] == "mirror-proven"
    unattributed = attribution.PayloadValues(mirror, frozenset(), scanner)
    assert fragment not in unattributed
    assert unattributed.reasons[fragment] == "unattributed-in-file:inside-match:other"


def test_values_proven_in_the_exe_are_handed_to_the_installer_literal_check(
    ctx: attribution.Context, tmp_path: Path
) -> None:
    """The installer compiles utteran-gui.exe; LZMA2 stores its incompressible bytes as
    literal data. A value proven inside the exe's layout explains that copy, nothing else."""
    mirror = tmp_path / "mirror"
    mirror.mkdir()
    (mirror / "utteran-gui.exe").write_bytes(gui_exe(carchive([(b"n.txt", False, _mail())])))
    explained: set[tuple[bytes, str]] = set()
    counts, _ = attribution.attribute_tree(
        ctx, mirror, kind="staging", flavor="installer", explained_out=explained
    )
    assert set(counts) == {("email-address", "pyinstaller-stored-entry")}
    assert explained == {(_mail(), "pyinstaller-stored-entry")}
    values = attribution.PayloadValues(mirror, frozenset(n for n, _b in explained))
    assert _mail() in values and _mail("other") not in values
