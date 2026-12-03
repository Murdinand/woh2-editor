import struct
import sys
import zlib

import pytest

ooz = pytest.importorskip("ooz")

from woh2save.container import COMPRESSED, RAW, SaveFile, SaveFormatError  # noqa: E402
from woh2save.oodle import OodleUnavailable, get_backend, stored_stream  # noqa: E402


def test_roundtrip_bytes(save_bytes):
    assert SaveFile.load(save_bytes).to_bytes() == save_bytes


def test_load_from_path(save_path, save_bytes):
    assert SaveFile.load(save_path).to_bytes() == save_bytes


def test_verify_clean(save_bytes):
    assert SaveFile.load(save_bytes).verify() == []


def test_names_and_kinds(save_bytes):
    sf = SaveFile.load(save_bytes)
    names = sf.names()
    assert names[-1] == "SaveFile::StringTable"
    assert len(names) == len(set(names))
    assert "Game_0/World_0/Map01" in names
    assert sf.chunks[-1].kind is None and not sf.chunks[-1].wrapped
    for c in sf.chunks[:-1]:
        assert c.wrapped and c.kind in (COMPRESSED, RAW)


def test_read_all_chunks(save_bytes):
    sf = SaveFile.load(save_bytes)
    for n in sf.names():
        data = sf.read(n)
        c = sf._find(n)
        if c.kind == COMPRESSED:
            assert struct.unpack_from("<II", c.raw, 24) == (zlib.crc32(data), len(data))


@pytest.mark.parametrize("which", ["compressed", "raw"])
def test_write_read_roundtrip(save_bytes, which):
    sf = SaveFile.load(save_bytes)
    kind = COMPRESSED if which == "compressed" else RAW
    cands = [c.name for c in sf.chunks if c.kind == kind]
    if not cands:
        pytest.skip(f"no {which} chunk")
    name = cands[-1] if kind == RAW else [n for n in cands if "Map01" in n][0]
    orig = {n: sf.read(n) for n in sf.names()}
    sf.write(name, orig[name])
    assert sf.verify() == []
    out = sf.to_bytes()
    sf2 = SaveFile.load(out)
    assert sf2.verify() == []
    assert sf2.read(name) == orig[name]
    for n in orig:
        assert sf2.read(n) == orig[n]


def test_write_changed_payload(save_bytes):
    sf = SaveFile.load(save_bytes)
    name = "Game_0/World_0/Map01"
    data = bytearray(sf.read(name))
    data[100] ^= 0xFF
    data += b"tail"
    sf.write(name, bytes(data))
    sf2 = SaveFile.load(sf.to_bytes())
    assert sf2.read(name) == bytes(data)
    assert sf2.verify() == []
    assert len(sf2.to_bytes()) % 4096 == 0


def test_save_atomic(save_bytes, tmp_path):
    sf = SaveFile.load(save_bytes)
    p = tmp_path / "out.nrgs"
    sf.save(p)
    assert p.read_bytes() == save_bytes
    assert [x.name for x in tmp_path.iterdir()] == ["out.nrgs"]


def test_verify_catches_flipped_byte(save_bytes):
    sf = SaveFile.load(save_bytes)
    c = next(c for c in sf.chunks if c.kind == COMPRESSED)
    bad = bytearray(save_bytes)
    # locate chunk bytes in file and flip one deep in the payload
    pos = save_bytes.find(c.raw)
    assert pos > 0
    bad[pos + len(c.raw) // 2] ^= 0x01
    problems = SaveFile.load(bytes(bad)).verify()
    assert problems


def test_verify_catches_flipped_header_crc(save_bytes):
    bad = bytearray(save_bytes)
    bad[4] ^= 0x01
    assert any("top-level crc" in p for p in SaveFile.load(bytes(bad)).verify())


def test_verify_catches_payload_crc(save_bytes):
    sf = SaveFile.load(save_bytes)
    name = "Game_0/World_0/Map01"
    c = sf._find(name)
    raw = bytearray(c.raw)
    raw[24] ^= 0x01  # payload crc field
    raw[4:8] = struct.pack("<I", zlib.crc32(bytes(raw[8:])))
    c.raw = bytes(raw)
    problems = sf.verify()
    assert any("payload crc" in p for p in problems)


@pytest.mark.parametrize("n", [0, 1, 0x40000, 0x40001, 0x20000 * 3 + 5])
def test_stored_stream_decodes(n):
    raw = bytes((i * 7 + 3) & 0xFF for i in range(n))
    s = stored_stream(raw)
    assert len(s) == n + 2 * (-(-n // 0x40000))
    if n == 0:
        assert s == b""
        return
    be = get_backend()
    if n <= 0x40000:
        assert be.decompress(s, n) == raw
    else:
        # one Kraken stream per 0x40000 slice is what the game consumes per UE block
        out = b"".join(
            be.decompress(stored_stream(raw[i:i + 0x40000]), len(raw[i:i + 0x40000]))
            for i in range(0, n, 0x40000)
        )
        assert out == raw


def test_stored_stream_multiblock_as_single_stream():
    raw = bytes(range(256)) * 1100  # > 0x40000
    assert get_backend().decompress(stored_stream(raw), len(raw)) == raw


def test_malformed_inputs():
    with pytest.raises(SaveFormatError, match="offset 0"):
        SaveFile.load(b"XXXX" + bytes(0x40))
    with pytest.raises(SaveFormatError):
        SaveFile.load(b"NRGS")
    hdr = bytearray(0x40)
    hdr[:4] = b"NRGS"
    struct.pack_into("<I", hdr, 12, 10**6)
    struct.pack_into("<II", hdr, 0x18, 0x3619636B, 1)
    with pytest.raises(SaveFormatError, match="0x0c"):
        SaveFile.load(bytes(hdr))


def test_truncated_save(save_bytes):
    with pytest.raises(SaveFormatError):
        SaveFile.load(save_bytes[: len(save_bytes) // 2])


@pytest.mark.skipif(sys.platform == "win32", reason="non-Windows behaviour")
def test_ctypes_backend_unavailable_off_windows():
    with pytest.raises(OodleUnavailable):
        get_backend("oo2core_9_win64.dll")


@pytest.mark.skipif(sys.platform != "win32", reason="needs Windows Oodle DLL")
def test_ctypes_backend_windows():
    import os

    dll = os.environ.get("OODLE_DLL")
    if not dll:
        pytest.skip("set OODLE_DLL to oo2core_9_win64.dll")
    raw = b"hello world" * 100
    assert get_backend(dll).decompress(stored_stream(raw), len(raw)) == raw
