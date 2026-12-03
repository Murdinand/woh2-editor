"""SaveData.nrgs top-level container and NRGS chunks (see docs/FORMAT.md sections 1-2)."""
from __future__ import annotations

import os
import struct
import tempfile
import zlib
from dataclasses import dataclass

from .oodle import OodleBackend, OodleUnavailable, get_backend, stored_stream

__all__ = ["COMPRESSED", "RAW", "SaveFormatError", "Chunk", "SaveFile"]

COMPRESSED, RAW = 2, 1
MAGIC = b"NRGS"
TABLE_TAG = 0x3619636B
UE_MAGIC = (0x9E2A83C1, 0x22222222)
UE_BLOCK = 0x20000
COMPRESSOR_OODLE = 2
PAGE = 4096


class SaveFormatError(Exception):
    """Malformed or unsupported save data; messages include the byte offset."""


def _align8(x: int) -> int:
    return (x + 7) & ~7


@dataclass
class Chunk:
    """One table entry: exact bytes plus its name and (opaque) name hash."""

    name: str
    name_hash: int
    raw: bytes

    @property
    def wrapped(self) -> bool:
        """True when the entry starts with an NRGS header."""
        return self.raw[:4] == MAGIC

    @property
    def kind(self) -> int | None:
        """2 compressed / 1 raw for wrapped chunks, None for the string table."""
        if not self.wrapped:
            return None
        return struct.unpack_from("<I", self.raw, 8)[0]


def _check_wrapped(raw: bytes, name: str) -> int:
    if len(raw) < 24 or raw[:4] != MAGIC:
        raise SaveFormatError(f"chunk {name!r}: missing NRGS header at its offset 0")
    kind = struct.unpack_from("<I", raw, 8)[0]
    if kind not in (COMPRESSED, RAW):
        raise SaveFormatError(f"chunk {name!r}: unknown kind {kind} at chunk offset 8")
    size = struct.unpack_from("<I", raw, 12)[0]
    if 24 + size != len(raw):
        raise SaveFormatError(
            f"chunk {name!r}: header size {size} does not match entry length {len(raw)} "
            "(chunk offset 12)"
        )
    return kind


def _ue_decode(buf: bytes, pos: int, backend: OodleBackend, label: str) -> bytes:
    """Decode a UE compressed archive starting at ``pos`` in ``buf``."""
    if pos + 33 > len(buf):
        raise SaveFormatError(f"{label}: truncated archive header at offset {pos}")
    m1, m2, block, comp, total_c, total_u = struct.unpack_from("<IIqBqq", buf, pos)
    if (m1, m2) != UE_MAGIC:
        raise SaveFormatError(f"{label}: bad archive magic {m1:08x}/{m2:08x} at offset {pos}")
    if comp != COMPRESSOR_OODLE:
        raise SaveFormatError(f"{label}: unsupported compressor {comp} at offset {pos + 16}")
    if block <= 0 or total_c < 0 or total_u < 0:
        raise SaveFormatError(f"{label}: invalid sizes in archive header at offset {pos + 8}")
    p = pos + 33
    blocks: list[tuple[int, int]] = []
    seen = 0
    while seen < total_u:
        if p + 16 > len(buf):
            raise SaveFormatError(f"{label}: truncated block table at offset {p}")
        c, u = struct.unpack_from("<qq", buf, p)
        if c < 0 or u <= 0:
            raise SaveFormatError(f"{label}: invalid block entry ({c}, {u}) at offset {p}")
        blocks.append((c, u))
        seen += u
        p += 16
    if seen != total_u:
        raise SaveFormatError(
            f"{label}: block sizes sum to {seen}, header says {total_u} (offset {pos + 24})"
        )
    if sum(c for c, _ in blocks) != total_c:
        raise SaveFormatError(
            f"{label}: compressed block sizes disagree with header total {total_c} "
            f"(offset {pos + 17})"
        )
    out = []
    for c, u in blocks:
        if p + c > len(buf):
            raise SaveFormatError(f"{label}: block data overruns chunk at offset {p}")
        piece = backend.decompress(buf[p:p + c], u)
        if len(piece) != u:
            raise SaveFormatError(
                f"{label}: block at offset {p} decoded to {len(piece)} bytes, expected {u}"
            )
        out.append(piece)
        p += c
    return b"".join(out)


def _ue_encode(data: bytes) -> bytes:
    parts = [data[i:i + UE_BLOCK] for i in range(0, len(data), UE_BLOCK)]
    comp = [stored_stream(x) for x in parts]
    head = struct.pack(
        "<IIqBqq", *UE_MAGIC, UE_BLOCK, COMPRESSOR_OODLE, sum(map(len, comp)), len(data)
    )
    table = b"".join(struct.pack("<qq", len(c), len(x)) for c, x in zip(comp, parts, strict=True))
    return head + table + b"".join(comp)


def _seal(header24: bytes, kind: int, payload: bytes) -> bytes:
    """Build a wrapped chunk, copying the 8 reserved bytes from ``header24``."""
    body = struct.pack("<II", kind, len(payload)) + header24[16:24] + payload
    return MAGIC + struct.pack("<I", zlib.crc32(body)) + body


class SaveFile:
    """A loaded SaveData.nrgs."""

    def __init__(
        self, header: bytes, chunks: list[Chunk], oodle: OodleBackend | None = None
    ) -> None:
        self.header = header
        self.chunks = chunks
        self._oodle = oodle
        self._src: bytes | None = None  # as-loaded bytes while unmodified

    # ---- loading ----
    @classmethod
    def load(cls, src: str | os.PathLike | bytes, oodle: OodleBackend | None = None) -> SaveFile:
        """Parse a save from a path or from bytes; raises SaveFormatError when malformed."""
        if isinstance(src, (bytes, bytearray, memoryview)):
            d = bytes(src)
        else:
            with open(src, "rb") as f:
                d = f.read()
        if len(d) < 0x20:
            raise SaveFormatError(f"file too short ({len(d)} bytes) for header at offset 0")
        if d[:4] != MAGIC:
            raise SaveFormatError(f"bad magic {d[:4]!r} at offset 0")
        size = struct.unpack_from("<I", d, 12)[0]
        tag, count = struct.unpack_from("<II", d, 0x18)
        if tag != TABLE_TAG:
            raise SaveFormatError(f"bad table tag 0x{tag:08x} at offset 0x18")
        if 24 + size > len(d):
            raise SaveFormatError(
                f"declared body size {size} exceeds file length {len(d)} (offset 0x0c)"
            )
        base = 0x20 + count * 16
        if count == 0 or base > 24 + size:
            raise SaveFormatError(f"invalid chunk count {count} at offset 0x1c")
        ents = [struct.unpack_from("<IIII", d, 0x20 + i * 16) for i in range(count)]
        for i, (_h, _z, sz, off) in enumerate(ents):
            if base + off + sz > 24 + size:
                raise SaveFormatError(
                    f"table entry {i} (offset {0x20 + i * 16}) spans "
                    f"{base + off}..{base + off + sz} "
                    f"beyond body end {24 + size}"
                )
        _, _, st_size, st_off = ents[-1]
        names = d[base + st_off:base + st_off + st_size].split(b"\0")
        if len(names) < count:
            raise SaveFormatError(
                f"string table at offset {base + st_off} holds {len(names)} names, expected {count}"
            )
        chunks = []
        for i, (h, _z, sz, off) in enumerate(ents):
            raw = d[base + off:base + off + sz]
            try:
                name = names[i].decode("utf-8")
            except UnicodeDecodeError as exc:
                raise SaveFormatError(f"name {i} in string table is not UTF-8: {exc}") from exc
            chunks.append(Chunk(name, h, raw))
        sf = cls(d[:0x20], chunks, oodle)
        sf._src = d
        return sf

    # ---- access ----
    def _backend(self) -> OodleBackend:
        if self._oodle is None:
            self._oodle = get_backend()
        return self._oodle

    def _find(self, name: str) -> Chunk:
        for c in self.chunks:
            if c.name == name:
                return c
        raise KeyError(name)

    def names(self) -> list[str]:
        """Chunk names in table order."""
        return [c.name for c in self.chunks]

    def read(self, name: str) -> bytes:
        """Payload of a chunk: decompressed (kind 2), raw (kind 1), or entry bytes
        (string table)."""
        c = self._find(name)
        if not c.wrapped:
            return c.raw
        kind = _check_wrapped(c.raw, name)
        if kind == RAW:
            return c.raw[24:]
        if len(c.raw) < 32:
            raise SaveFormatError(
                f"chunk {name!r}: compressed payload truncated at chunk offset 24"
            )
        crc, ulen = struct.unpack_from("<II", c.raw, 24)
        data = _ue_decode(c.raw, 32, self._backend(), f"chunk {name!r}")
        if len(data) != ulen:
            raise SaveFormatError(
                f"chunk {name!r}: decoded {len(data)} bytes, header says {ulen} (chunk offset 28)"
            )
        return data

    def write(self, name: str, data: bytes) -> None:
        """Replace a payload. Kind 2 becomes stored Oodle blocks (0x20000); CRCs are updated."""
        c = self._find(name)
        data = bytes(data)
        self._src = None
        if not c.wrapped:
            c.raw = data
            return
        kind = _check_wrapped(c.raw, name)
        if kind == RAW:
            c.raw = _seal(c.raw, RAW, data)
        else:
            payload = struct.pack("<II", zlib.crc32(data), len(data)) + _ue_encode(data)
            c.raw = _seal(c.raw, COMPRESSED, payload)

    # ---- serialisation ----
    def to_bytes(self) -> bytes:
        """Rebuild the file: table, align8 chunks, size, crc, zero-pad to 4096."""
        count = len(self.chunks)
        table = bytearray()
        body = bytearray()
        for c in self.chunks:
            table += struct.pack("<IIII", c.name_hash, 0, len(c.raw), len(body))
            body += c.raw
            body += b"\0" * (_align8(len(body)) - len(body))
        if self.chunks:
            body = body[:len(body) - (_align8(len(self.chunks[-1].raw)) - len(self.chunks[-1].raw))]
        hdr = bytearray(self.header[:0x20])
        struct.pack_into("<I", hdr, 0x1C, count)
        out = hdr + table + body
        size = len(out) - 24
        struct.pack_into("<I", out, 12, size)
        struct.pack_into("<I", out, 4, zlib.crc32(bytes(out[8:24 + size])))
        out += b"\0" * ((-len(out)) % PAGE)
        return bytes(out)

    def save(self, path: str | os.PathLike) -> None:
        """Atomically write to ``path`` (temp file in the same directory, then os.replace)."""
        data = self.to_bytes()
        directory = os.path.dirname(os.path.abspath(path))
        fd, tmp = tempfile.mkstemp(prefix=".woh2save-", dir=directory)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    # ---- verification ----
    def verify(self) -> list[str]:
        """Return a list of problems (CRC mismatches, bad sizes ...); empty when consistent."""
        problems: list[str] = []
        src = self._src
        if src is not None:
            # Unmodified since load: check the top level as it was stored.
            size = struct.unpack_from("<I", src, 12)[0]
            crc = struct.unpack_from("<I", src, 4)[0]
            if crc != zlib.crc32(src[8:24 + size]):
                problems.append(f"top-level crc 0x{crc:08x} mismatch (offset 0x04)")
            if len(src) % PAGE:
                problems.append(f"file length {len(src)} is not a multiple of 4096")
            if any(src[24 + size:]):
                problems.append(f"non-zero padding after offset {24 + size}")
            if self.to_bytes() != src:
                problems.append("file layout differs from canonical serialisation")
        for c in self.chunks:
            if not c.wrapped:
                continue
            try:
                kind = _check_wrapped(c.raw, c.name)
            except SaveFormatError as exc:
                problems.append(str(exc))
                continue
            crc = struct.unpack_from("<I", c.raw, 4)[0]
            if crc != zlib.crc32(c.raw[8:]):
                problems.append(f"chunk {c.name!r}: chunk crc mismatch (stored 0x{crc:08x})")
            if kind != COMPRESSED:
                continue
            try:
                data = self.read(c.name)
            except OodleUnavailable as exc:
                problems.append(f"chunk {c.name!r}: payload crc not checked: {exc}")
                continue
            except (SaveFormatError, RuntimeError) as exc:
                problems.append(f"chunk {c.name!r}: cannot decompress: {exc}")
                continue
            pcrc, plen = struct.unpack_from("<II", c.raw, 24)
            if plen != len(data):
                problems.append(f"chunk {c.name!r}: uncompressed length {plen} != {len(data)}")
            if pcrc != zlib.crc32(data):
                problems.append(f"chunk {c.name!r}: payload crc mismatch (stored 0x{pcrc:08x})")
        return problems
