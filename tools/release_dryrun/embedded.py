"""Exact layout of the payloads embedded in a built exe or installer (sprint 2, #145 review P1).

The raw artifact scan cannot read PyInstaller's CArchive in ``utteran-gui.exe`` or the Inno
Setup data in the installer, so a blocking match there is only explained when this module
can prove *where* it sits: inside one validated compressed stream whose decoded bytes do not
contain the matched value (an accidental match in compressed bytes), or inside a stored
PyInstaller entry whose decoded copy is scanned and attributed in the same gate. Anything
else (headers, tables of contents, gaps, the PE image itself, bytes after the archive or past
``TotalSize``, a stream that does not decode, a value that is also in the decoded text) stays
unexplained, so the gate fails instead of guessing.

Layouts, read with the standard library only (no extractor, nothing is run):

* PyInstaller 6 CArchive: cookie ``MEI\\014\\013\\012\\013\\016`` + ``!8sIIII64s`` at the end,
  table of contents ``!IIIIBc`` + padded name; compressed entries are single zlib streams.
  The PYZ entry (stored) is ``PYZ\\0`` + magic + ``!i`` TOC offset + 5 zero bytes, then
  one zlib stream per module up to the TOC.
* Inno Setup 6.7 (``Shared.Struct.pas``, ``Compression.Base.pas``, ``SetupLdr.dpr``):
  offset table ``rDlPtS\\xcd\\xe6\\xd7\\x7b\\x0b\\x2a`` v2 with CRC in the loader's resources;
  ``setup.e32`` and the ``setup-0`` data are compressed blocks (header CRC, ``Int64`` stored
  size, compressed flag, then 4096-byte chunks each with a CRC32) holding LZMA1 (5 props
  bytes + raw stream); ``setup-1`` is a run of ``zlb\\x1a`` chunks holding LZMA2 (1 props
  byte + raw stream) up to ``TotalSize``.

Inside LZMA data the proof can also be structural. LZMA1 has no stored form, so the bytes of
an Inno compressed block after its header are range-coder output (with the block's chunk
CRCs and the 5 props bytes in between). An LZMA2 stream is a run of chunks (``.xz`` format):
``0x01``/``0x02`` uncompressed chunks hold literal bytes, ``0x80``..``0xFF`` LZMA chunks hold
range-coded packed data, ``0x00`` ends it. The chunk walk must end exactly where the decoder
ended; a match entirely inside the packed data of one LZMA chunk cannot be a stored copy of
anything. The data of an uncompressed chunk is a literal copy of the decoded bytes, that is
of the files compiled into the installer: a value there is explained only when the same
value was found and attributed in the scan of exactly those files (the installer payload
mirror of the same build). Anywhere else (a chunk header) the decoded-bytes rule holds.

Only fixed kind codes and integer offsets leave this module; never names or values.
"""

from __future__ import annotations

import lzma
import struct
import zlib
from collections.abc import Callable, Container
from dataclasses import dataclass, field

PYI_COOKIE = b"MEI\x0c\x0b\x0a\x0b\x0e"
PYI_COOKIE_FORMAT = "!8sIIII64s"
PYI_TOC_ENTRY = "!IIIIBc"
PYZ_MAGIC = b"PYZ\0"
PYZ_HEADER = 17
INNO_TABLE_ID = b"rDlPtS\xcd\xe6\xd7\x7b\x0b\x2a"
INNO_TABLE_FORMAT = "<12sIqqIiqqIi"
INNO_SETUP_ID = b"Inno Setup Setup Data ("
INNO_SETUP0_PREFIX = 64 + 4 + 49  # TSetupID, CRC, packed TSetupEncryptionHeader
INNO_CHUNK = 4096
INNO_ZLIB_ID = b"zlb\x1a"
MAX_DECODED = 1024**3


@dataclass
class Region:
    """One byte range of the artifact. ``decode`` returns the decoded bytes, or ``None``
    when the stream does not decode completely (then the region proves nothing)."""

    kind: str
    start: int
    end: int
    family: str
    decode: Callable[[], bytes | None] | None = None
    range_coded: bool = False
    literal: bool = False
    _decoded: bytes | None = field(default=None, repr=False)
    _done: bool = field(default=False, repr=False)

    @property
    def stored(self) -> bool:
        return self.decode is None and not self.range_coded and not self.literal

    def decoded(self) -> bytes | None:
        if self.decode is None:
            return None
        if not self._done:
            self._decoded = self.decode()
            self._done = True
        return self._decoded


@dataclass
class Layout:
    regions: list[Region]
    findings: list[str]


def pe_overlay_start(data: bytes) -> int | None:
    try:
        (pe_offset,) = struct.unpack_from("<I", data, 0x3C)
        if data[pe_offset : pe_offset + 4] != b"PE\0\0":
            return None
        coff = pe_offset + 4
        sections, optional_size = struct.unpack_from("<H12xH", data, coff + 2)
        table = coff + 20 + optional_size
        end = 0
        for index in range(sections):
            raw_size, raw_pointer = struct.unpack_from("<II", data, table + index * 40 + 16)
            end = max(end, raw_pointer + raw_size)
        return end or None
    except struct.error:
        return None


# --------------------------------------------------------------------------- PyInstaller


def _zlib_whole(data: bytes, expected: int | None) -> bytes | None:
    """``data`` is exactly one complete zlib stream (and of ``expected`` length)."""
    try:
        engine = zlib.decompressobj()
        out = engine.decompress(data, MAX_DECODED)
        if not engine.eof or engine.unused_data or engine.unconsumed_tail:
            return None
    except zlib.error:
        return None
    if expected is not None and len(out) != expected:
        return None
    return out


def _zlib_prefix(data: bytes, start: int, end: int) -> int | None:
    """Length of the complete zlib stream that starts at ``start`` (within ``end``)."""
    try:
        engine = zlib.decompressobj()
        engine.decompress(data[start:end], MAX_DECODED)
        if not engine.eof or engine.unconsumed_tail:
            return None
    except zlib.error:
        return None
    return (end - start) - len(engine.unused_data)


def _pyz_regions(data: bytes, start: int, end: int, findings: list[str]) -> list[Region]:
    if data[start : start + 4] != PYZ_MAGIC or end - start < PYZ_HEADER:
        findings.append("pyz_header_invalid")
        return []
    (toc_offset,) = struct.unpack_from("!i", data, start + 8)
    toc = start + toc_offset
    if not start + PYZ_HEADER <= toc <= end or data[start + 12 : start + PYZ_HEADER] != b"\0" * 5:
        findings.append("pyz_header_invalid")
        return []
    regions: list[Region] = []
    position = start + PYZ_HEADER
    while position < toc:
        length = _zlib_prefix(data, position, toc)
        if not length:
            findings.append("pyz_stream_invalid")
            break
        chunk = data[position : position + length]
        regions.append(
            Region(
                "pyinstaller-pyz-entry",
                position,
                position + length,
                "pyinstaller",
                lambda chunk=chunk: _zlib_whole(chunk, None),
            )
        )
        position += length
    return regions


def pyinstaller_layout(data: bytes) -> Layout:
    findings: list[str] = []
    cookie = data.rfind(PYI_COOKIE)
    if cookie < 0 or cookie + struct.calcsize(PYI_COOKIE_FORMAT) > len(data):
        return Layout([], ["pyinstaller_cookie_missing"])
    _magic, length, toc_offset, toc_length, _pyvers, _lib = struct.unpack_from(
        PYI_COOKIE_FORMAT, data, cookie
    )
    cookie_end = cookie + struct.calcsize(PYI_COOKIE_FORMAT)
    start = cookie_end - length
    overlay = pe_overlay_start(data)
    if start < 0 or overlay is None or start != overlay:
        findings.append("pyinstaller_archive_not_at_overlay")
    if cookie_end != len(data):
        findings.append("pyinstaller_trailing_bytes")
    toc = start + toc_offset
    if start < 0 or not start <= toc <= toc + toc_length <= cookie:
        return Layout([], [*findings, "pyinstaller_toc_invalid"])
    regions: list[Region] = []
    position = toc
    header = struct.calcsize(PYI_TOC_ENTRY)
    while position < toc + toc_length:
        try:
            entry_length, offset, stored, size, flag, typecode = struct.unpack_from(
                PYI_TOC_ENTRY, data, position
            )
        except struct.error:
            findings.append("pyinstaller_toc_invalid")
            break
        if entry_length < header or position + entry_length > toc + toc_length:
            findings.append("pyinstaller_toc_invalid")
            break
        position += entry_length
        if typecode == b"o":  # runtime option: no data
            continue
        entry_start, entry_end = start + offset, start + offset + stored
        if not start <= entry_start <= entry_end <= toc:
            findings.append("pyinstaller_entry_out_of_range")
            continue
        if flag:
            chunk = data[entry_start:entry_end]
            regions.append(
                Region(
                    "pyinstaller-zlib-entry",
                    entry_start,
                    entry_end,
                    "pyinstaller",
                    lambda chunk=chunk, size=size: _zlib_whole(chunk, size),
                )
            )
        elif typecode == b"z":
            regions += _pyz_regions(data, entry_start, entry_end, findings)
        else:
            regions.append(
                Region("pyinstaller-stored-entry", entry_start, entry_end, "pyinstaller")
            )
    return Layout(regions, findings)


# --------------------------------------------------------------------------- Inno Setup


def _crc(data: bytes) -> int:
    return zlib.crc32(data) & 0xFFFFFFFF


def _inno_block(data: bytes, start: int) -> tuple[int, bool, bytes] | None:
    """(end, compressed, payload without chunk CRCs) of one compressed block, CRCs checked."""
    try:
        header_crc, stored, compressed = struct.unpack_from("<Iq?", data, start)
    except struct.error:
        return None
    if _crc(data[start + 4 : start + 13]) != header_crc or stored < 0:
        return None
    position, end = start + 13, start + 13 + stored
    if end > len(data):
        return None
    parts: list[bytes] = []
    while position < end:
        if end - position < 5:
            return None
        (chunk_crc,) = struct.unpack_from("<I", data, position)
        chunk = data[position + 4 : min(position + 4 + INNO_CHUNK, end)]
        if _crc(chunk) != chunk_crc:
            return None
        parts.append(chunk)
        position += 4 + len(chunk)
    return end, compressed, b"".join(parts)


def _lzma1(payload: bytes, expected: int | None) -> bytes | None:
    if len(payload) < 5:
        return None
    props = payload[0]
    lc, rest = props % 9, props // 9
    lp, pb = rest % 5, rest // 5
    (dict_size,) = struct.unpack_from("<I", payload, 1)
    if pb > 4 or lc + lp > 4:
        return None
    try:
        engine = lzma.LZMADecompressor(
            lzma.FORMAT_RAW,
            filters=[
                {
                    "id": lzma.FILTER_LZMA1,
                    "lc": lc,
                    "lp": lp,
                    "pb": pb,
                    "dict_size": max(dict_size, 4096),
                }
            ],
        )
        out = engine.decompress(payload[5:], MAX_DECODED)
    except lzma.LZMAError:
        return None
    if engine.unused_data:
        return None
    if expected is not None:
        if len(out) < expected:
            return None
        out = out[:expected]
    return out or None


def _range_coded_block(start: int, end: int) -> Region:
    """The bytes of an LZMA1 compressed block after its header, first chunk CRC and props."""
    return Region("inno-lzma1-range-coded", start + 13 + 4 + 5, end, "inno-setup", range_coded=True)


def _lzma2_packed(data: bytes, start: int, end: int) -> list[Region] | None:
    """Packed-data ranges of the LZMA chunks (and literal data ranges of the uncompressed
    chunks) of the LZMA2 stream in ``data[start:end]``.

    ``None`` unless the chunk walk is well formed and its end marker is the last byte."""
    packed: list[Region] = []
    position = start
    while position < end:
        control = data[position]
        if control == 0x00:
            return packed if position + 1 == end else None
        if control in (0x01, 0x02):
            if position + 3 > end:
                return None
            (size,) = struct.unpack_from(">H", data, position + 1)
            first = position + 3
            position = first + size + 1
            packed.append(Region("inno-lzma2-stored", first, position, "inno-setup", literal=True))
        elif control >= 0x80:
            header = 6 if control >= 0xC0 else 5
            if position + header > end:
                return None
            (size,) = struct.unpack_from(">H", data, position + 3)
            first = position + header
            position = first + size + 1
            packed.append(
                Region("inno-lzma2-packed", first, position, "inno-setup", range_coded=True)
            )
        else:
            return None
        if position > end:
            return None
    return None


def _lzma2_dict(prop: int) -> int | None:
    if prop > 40:
        return None
    return 0xFFFFFFFF if prop == 40 else (2 | (prop & 1)) << (prop // 2 + 11)


def _lzma2_chunk(data: bytes, start: int, end: int) -> tuple[int, bytes] | None:
    """(end, decoded) of the ``zlb\\x1a`` LZMA2 chunk at ``start``."""
    if data[start : start + 4] != INNO_ZLIB_ID or start + 5 > end:
        return None
    dict_size = _lzma2_dict(data[start + 4])
    if dict_size is None:
        return None
    try:
        engine = lzma.LZMADecompressor(
            lzma.FORMAT_RAW,
            filters=[{"id": lzma.FILTER_LZMA2, "dict_size": max(dict_size, 4096)}],
        )
        out = engine.decompress(data[start + 5 : end], MAX_DECODED)
    except lzma.LZMAError:
        return None
    if engine.eof:
        return end - len(engine.unused_data), out
    if engine.needs_input and not engine.unused_data:
        return end, out  # no end marker: the stream runs to the end of setup-1
    return None


def _cached(value: bytes | None) -> Callable[[], bytes | None]:
    return lambda: value


def _certificate_table(data: bytes) -> tuple[int, int]:
    """(offset, size) of the PE Authenticode table (a file offset), or (0, 0)."""
    try:
        (pe_offset,) = struct.unpack_from("<I", data, 0x3C)
        optional = pe_offset + 24
        (magic,) = struct.unpack_from("<H", data, optional)
        directory = optional + (96 if magic == 0x10B else 112) + 4 * 8
        offset, size = struct.unpack_from("<II", data, directory)
    except struct.error:
        return 0, 0
    return (offset, size) if size else (0, 0)


def inno_layout(data: bytes) -> Layout:
    findings: list[str] = []
    overlay = pe_overlay_start(data)
    if overlay is None:
        return Layout([], ["inno_pe_invalid"])
    first = data.find(INNO_TABLE_ID, 0, overlay)
    if first < 0 or data.find(INNO_TABLE_ID, first + 1, overlay) >= 0:
        return Layout([], ["inno_offset_table_missing"])
    try:
        fields = struct.unpack_from(INNO_TABLE_FORMAT, data, first)
    except struct.error:
        return Layout([], ["inno_offset_table_missing"])
    _id, version, total, offset_exe, size_exe, _crc_exe, offset0, offset1, _pad, table_crc = fields
    if version != 2 or _crc(data[first : first + 60]) != table_crc & 0xFFFFFFFF:
        return Layout([], ["inno_offset_table_invalid"])
    # Nothing may follow TotalSize except a signed build's Authenticode table (and the
    # zero padding before it). This build is unsigned, so the file ends at TotalSize.
    cert_offset, cert_size = _certificate_table(data)
    if cert_size:
        tail_ok = (
            total <= cert_offset < total + 8
            and data[total:cert_offset] == b"\0" * (cert_offset - total)
            and cert_offset + cert_size == len(data)
        )
    else:
        tail_ok = total == len(data)
    if not tail_ok:
        findings.append("inno_size_mismatch")
    end = min(total, len(data))
    starts = sorted({offset_exe, offset0, offset1})
    if len(starts) != 3 or starts[0] < overlay or starts[-1] >= end:
        return Layout([], [*findings, "inno_offsets_invalid"])

    def limit(start: int) -> int:
        later = [s for s in starts if s > start]
        return later[0] if later else end

    regions: list[Region] = []
    block = _inno_block(data, offset_exe)
    if block is None or not block[1] or block[0] > limit(offset_exe):
        findings.append("inno_setup_e32_invalid")
    else:
        regions.append(
            Region(
                "inno-setup-e32",
                offset_exe,
                block[0],
                "inno-setup",
                lambda payload=block[2], size=size_exe: _lzma1(payload, size),
            )
        )
        if regions[-1].decoded() is not None:
            regions.append(_range_coded_block(offset_exe, block[0]))
    if data[offset0 : offset0 + len(INNO_SETUP_ID)] != INNO_SETUP_ID:
        findings.append("inno_setup0_invalid")
    else:
        position = offset0 + INNO_SETUP0_PREFIX
        for _index in range(2):
            block = _inno_block(data, position)
            if block is None or not block[1] or block[0] > limit(offset0):
                findings.append("inno_setup0_invalid")
                break
            regions.append(
                Region(
                    "inno-setup0-block",
                    position,
                    block[0],
                    "inno-setup",
                    lambda payload=block[2]: _lzma1(payload, None),
                )
            )
            if regions[-1].decoded() is not None:
                regions.append(_range_coded_block(position, block[0]))
            position = block[0]
    position, setup1_end = offset1, limit(offset1)
    while position < setup1_end:
        chunk = _lzma2_chunk(data, position, setup1_end)
        if chunk is None:
            findings.append("inno_setup1_invalid")
            break
        regions.append(
            Region("inno-setup1-chunk", position, chunk[0], "inno-setup", _cached(chunk[1]))
        )
        packed = _lzma2_packed(data, position + 5, chunk[0])
        if packed is None:
            findings.append("inno_setup1_chunks_invalid")
        else:
            regions += packed
        position = chunk[0]
    return Layout(regions, findings)


# --------------------------------------------------------------------------- matches


def occurrences(data: bytes, needle: bytes) -> list[int]:
    found: list[int] = []
    position = data.find(needle)
    while position >= 0:
        found.append(position)
        position = data.find(needle, position + 1)
    return found


def explain(
    layout: Layout, data: bytes, needle: bytes, attributed: Container[bytes] = ()
) -> tuple[str, list[tuple[str, int]]]:
    """Bucket for one matched value and value-free evidence ``[(region kind, offset)]``.

    Every occurrence of the value must lie inside one region that proves it: range-coded
    LZMA bytes, a compressed stream that decodes completely without containing the value,
    a stored PyInstaller entry, or the literal data of an LZMA2 uncompressed chunk when
    ``attributed`` (values found and explained in the scan of the very files compiled into
    the installer) holds the value. One occurrence anywhere else makes the value
    unexplained; the evidence then names the first failing occurrence with a fixed reason
    code (``not-found``, ``outside-regions``, ``literal-not-attributed:<kind>``,
    ``value-in-decoded:<kind>``, ``not-decodable:<kind>``).
    """
    offsets = occurrences(data, needle)
    if not offsets:
        return "unexplained", [("not-found", -1)]
    evidence: list[tuple[str, int]] = []
    buckets: set[str] = set()
    for offset in offsets:
        inside = [r for r in layout.regions if r.start <= offset and offset + len(needle) <= r.end]
        coded = next((r for r in inside if r.range_coded), None)
        if coded is not None:
            buckets.add(f"compressed-coincidence:{coded.family}")
            evidence.append((coded.kind, offset))
            continue
        literal = next((r for r in inside if r.literal), None)
        if literal is not None:
            if needle not in attributed:
                return "unexplained", [(f"literal-not-attributed:{literal.kind}", offset)]
            buckets.add(f"stored-copy-of-attributed-payload:{literal.family}")
            evidence.append((literal.kind, offset))
            continue
        region = inside[0] if inside else None
        if region is None:
            return "unexplained", [("outside-regions", offset)]
        if region.stored:
            buckets.add("pyinstaller-stored-entry")
        else:
            decoded = region.decoded()
            if decoded is None:
                return "unexplained", [(f"not-decodable:{region.kind}", offset)]
            if needle in decoded:
                return "unexplained", [(f"value-in-decoded:{region.kind}", offset)]
            buckets.add(f"compressed-coincidence:{region.family}")
        evidence.append((region.kind, offset))
    bucket = buckets.pop() if len(buckets) == 1 else "unexplained"
    return bucket, evidence
