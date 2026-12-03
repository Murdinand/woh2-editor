"""Private test helper: pull population section bytes out of a .nrgs without Packet A."""
from __future__ import annotations

import struct

import ooz

POP_HASH = 0xCB8501E0
NEXT_ID_HASH = 0xBDE5D9DA


def _u32(d, o):
    return struct.unpack_from("<I", d, o)[0]


def _i64(d, o):
    return struct.unpack_from("<q", d, o)[0]


def _ue_decompress(d: bytes, o: int) -> bytes:
    assert _u32(d, o) == 0x9E2A83C1 and _u32(d, o + 4) == 0x22222222
    comp_total_unc = _i64(d, o + 25)
    p = o + 33
    blocks = []
    tot = 0
    while tot < comp_total_unc:
        c, u = _i64(d, p), _i64(d, p + 8)
        blocks.append((c, u))
        tot += u
        p += 16
    out = []
    for c, u in blocks:
        out.append(ooz.decompress(d[p:p + c], u))
        p += c
    return b"".join(out)


def chunks(d: bytes) -> dict[str, bytes]:
    """name -> decompressed payload (kind 2), raw payload (kind 1) or raw entry (string table)."""
    assert d[:4] == b"NRGS"
    cnt = _u32(d, 0x1C)
    base = 0x20 + cnt * 16
    ents = [struct.unpack_from("<IIII", d, 0x20 + i * 16) for i in range(cnt)]
    _, _, es, eo = ents[-1]
    names = d[base + eo:base + eo + es].split(b"\0")[:cnt]
    out = {}
    for (_, _, sz, off), nm in zip(ents, names, strict=False):
        o = base + off
        if d[o:o + 4] == b"NRGS":
            kind = _u32(d, o + 8)
            out[nm.decode()] = (
                _ue_decompress(d, o + 32) if kind == 2 else d[o + 24:o + 24 + _u32(d, o + 12)]
            )
        else:
            out[nm.decode()] = d[o:o + sz]
    return out


def sections(world: bytes) -> dict[int, bytes]:
    assert _u32(world, 0) == 0x3619636B
    n = _u32(world, 4)
    base = 8 + n * 16
    res = {}
    for i in range(n):
        h, _v, s, off = struct.unpack_from("<IIII", world, 8 + i * 16)
        res[h] = world[base + off:base + off + s]
    return res


def population_sections(d: bytes) -> dict[str, bytes]:
    """chunk name -> population section bytes, for each world chunk having one."""
    res = {}
    for name, data in chunks(d).items():
        if "/World_" not in name or len(data) < 8 or _u32(data, 0) != 0x3619636B:
            continue
        sec = sections(data)
        if POP_HASH in sec:
            res[name] = sec[POP_HASH]
    return res


def next_animal_id(d: bytes, chunk_name: str) -> int | None:
    sec = sections(chunks(d)[chunk_name])
    return _u32(sec[NEXT_ID_HASH], 0) if NEXT_ID_HASH in sec else None
