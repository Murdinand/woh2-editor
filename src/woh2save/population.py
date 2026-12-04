"""Population section (hash 0xCB8501E0) model for Way of the Hunter 2 saves.

Input and output are the *section bytes only* (see docs/FORMAT.md section 4).

Layout, in order::

    u32 group_count
    group region      opaque runs interleaved with herd records
                      (transform 80 | u32 N | N*u32 members | u32 leader | u32 extra)
    u32 n | n * 105-byte animal records
    u32 n | n health entries   (u32 id | u32 s | s bytes block | tail)
    u32 n | n state entries    (u32 id | data)
    opaque tail: removed-animal list, asset name table, FName table

Parsing is validation-driven: every boundary that is not fixed-size (health tails,
state entries, herd records, the animal array itself) is located by testing candidate
positions against several independent invariants, never by searching for an id value
alone.  Everything we do not understand is carried as opaque bytes, so
``Population.parse(x).to_bytes() == x`` for untouched data.
"""
from __future__ import annotations

import re
import struct
from dataclasses import dataclass

__all__ = [
    "Transform", "Animal", "HealthEntry", "StateEntry", "Herd", "AssetTable", "Population",
    "ANIMAL_SIZE", "HEALTHY_TAIL_SIZE",
]

ANIMAL_SIZE = 105
HEALTHY_TAIL_SIZE = 28
_STATE_STD = 40            # u32 id + 36 bytes
_STATE_STEP = 18           # longer variants are 40 + 18*k; seen up to 310 (k = 15)
_STATE_MAX = 4096          # no entry longer than this is considered
_MAX_HEALTH_TAIL = 4096
_ONE3 = struct.pack("<3d", 1.0, 1.0, 1.0)
_ONE3_RE = re.compile(re.escape(_ONE3))
_PART_PREFIX = bytes.fromhex("0101090000000104000000")
_PART_RE = re.compile(re.escape(_PART_PREFIX))

_U32 = struct.Struct("<I")
_ANIMAL_TAIL = struct.Struct("<ifiiIHHB")   # id q age c seed config subspecies flag (25 bytes)


def _u32(b: bytes, o: int) -> int:
    return _U32.unpack_from(b, o)[0]


# ---------------------------------------------------------------- data classes

@dataclass
class Transform:
    rotation: tuple[float, float, float, float]
    location: tuple[float, float, float]
    scale: tuple[float, float, float]

    SIZE = 80

    @classmethod
    def from_bytes(cls, b: bytes, o: int = 0) -> Transform:
        v = struct.unpack_from("<10d", b, o)
        return cls(tuple(v[0:4]), tuple(v[4:7]), tuple(v[7:10]))

    def to_bytes(self) -> bytes:
        return struct.pack("<10d", *self.rotation, *self.location, *self.scale)


@dataclass
class Animal:
    transform: Transform
    id: int
    quality: float
    age: int
    c: int
    seed: int
    config_idx: int
    subspecies_idx: int
    flag: int

    @property
    def adult(self) -> bool:
        return self.flag == 1

    @classmethod
    def from_bytes(cls, b: bytes, o: int = 0) -> Animal:
        t = Transform.from_bytes(b, o)
        return cls(t, *_ANIMAL_TAIL.unpack_from(b, o + 80))

    def to_bytes(self) -> bytes:
        return self.transform.to_bytes() + _ANIMAL_TAIL.pack(
            self.id, self.quality, self.age, self.c, self.seed,
            self.config_idx, self.subspecies_idx, self.flag)


@dataclass
class HealthEntry:
    animal_id: int
    block: bytes       # the s bytes after the size field
    tail: bytes        # u32 state + (24 zero bytes when healthy); longer when wounded

    def part_values(self) -> list[float]:
        """Body-part health values (1.0 = intact), in block order."""
        return [struct.unpack_from("<f", self.block, m.end())[0]
                for m in _iter_parts(self.block)]

    @property
    def wounded(self) -> bool:
        return any(v < 1.0 for v in self.part_values()) or any(self.tail[4:])

    def healed(self) -> HealthEntry:
        """Every part value 1.0; tail keeps its first u32, rest zeroed (28 bytes total)."""
        blk = bytearray(self.block)
        for m in list(_iter_parts(self.block)):
            struct.pack_into("<f", blk, m.end(), 1.0)
        return HealthEntry(self.animal_id, bytes(blk), self.tail[:4] + bytes(HEALTHY_TAIL_SIZE - 4))

    def with_id(self, new_id: int) -> HealthEntry:
        return HealthEntry(new_id, self.block, self.tail)

    def to_bytes(self) -> bytes:
        return struct.pack("<II", self.animal_id, len(self.block)) + self.block + self.tail


def _iter_parts(block: bytes):
    """Non-overlapping body-part items; each item is prefix(11) + f32 (value at m.end())."""
    pos = 0
    while True:
        m = _PART_RE.search(block, pos)
        if m is None or m.end() + 4 > len(block):
            return
        yield m
        pos = m.end() + 4


@dataclass
class StateEntry:
    animal_id: int
    data: bytes        # bytes after the id

    def to_bytes(self) -> bytes:
        return _U32.pack(self.animal_id) + self.data


@dataclass
class Herd:
    index: int                 # order among located herds at parse time
    transform: Transform
    members: list[int]         # members[0] is the leader
    extra: int

    @property
    def leader(self) -> int | None:
        return self.members[0] if self.members else None

    def to_bytes(self) -> bytes:
        n = len(self.members)
        return (self.transform.to_bytes() + _U32.pack(n)
                + struct.pack(f"<{n}I", *self.members)
                + _U32.pack(self.members[0] if n else 0) + _U32.pack(self.extra))


@dataclass
class AssetTable:
    pairs: list[tuple[str, str]]   # (path, short_name); index = config/subspecies idx

    def short(self, idx: int) -> str:
        return self.pairs[idx][1]

    def to_bytes(self) -> bytes:
        out = [_U32.pack(len(self.pairs))]
        for pair in self.pairs:
            for s in pair:
                raw = s.encode("utf-8") + b"\0"
                out.append(struct.pack("<i", len(raw)) + raw)
        return b"".join(out)


# ---------------------------------------------------------------- low-level locators

def _parse_assets(b: bytes, p: int) -> tuple[AssetTable, int] | None:
    """Strictly parse an asset table whose pair count sits at p; returns (table, end) or None."""
    if p < 0 or p + 8 > len(b):
        return None
    n = _u32(b, p)
    if not 0 < n <= 4096:
        return None
    q = p + 4
    strs: list[str] = []
    for i in range(n * 2):
        if q + 4 > len(b):
            return None
        ln = struct.unpack_from("<i", b, q)[0]
        if not 2 <= ln <= 512 or q + 4 + ln > len(b):
            return None
        raw = b[q + 4:q + 4 + ln]
        if raw[-1] != 0 or not all(32 <= c < 127 for c in raw[:-1]):
            return None
        s = raw[:-1].decode("ascii")
        if i % 2 == 0 and not s.startswith("/Game/"):
            return None
        strs.append(s)
        q += 4 + ln
    return AssetTable([(strs[2 * i], strs[2 * i + 1]) for i in range(n)]), q


def _find_assets(b: bytes, start: int = 0) -> tuple[int, AssetTable, int]:
    """Locate the asset table: (offset of pair count, table, end offset)."""
    for m in re.finditer(rb"/Game/", b[start:]):
        p = start + m.start() - 8       # pair count, then first i32 length, then the path
        r = _parse_assets(b, p)
        if r is not None:
            return p, r[0], r[1]
    raise ValueError("asset name table not found")


def _animal_array_ok(b: bytes, cnt_off: int, limit: int, npairs: int) -> bool:
    n = _u32(b, cnt_off)
    s = cnt_off + 4
    if n == 0 or s + n * ANIMAL_SIZE > limit:
        return False
    for i in range(n):
        o = s + i * ANIMAL_SIZE
        if _u32(b, o + 92) != 1:
            return False
        cfg, sub = struct.unpack_from("<HH", b, o + 100)
        if cfg >= npairs or sub >= npairs:
            return False
        sc = struct.unpack_from("<3d", b, o + 56)
        if not all(0.5 < x < 2.0 for x in sc):
            return False
        q = struct.unpack_from("<4d", b, o)
        loc = struct.unpack_from("<3d", b, o + 32)
        if not all(abs(x) < 1e9 for x in q + loc):     # also rejects NaN
            return False
    return True


def _animal_array_candidates(b: bytes, limit: int, npairs: int):
    """Yield offsets of the u32 count of plausible animal arrays (best candidates first)."""
    seen = set()
    for m in _ONE3_RE.finditer(b, 0, limit):
        cnt = m.start() - 56 - 4
        if cnt >= 4 and cnt not in seen:
            seen.add(cnt)
            if _animal_array_ok(b, cnt, limit, npairs):
                yield cnt
    # fallback: any record whose c field == 1 (first record need not have scale exactly 1.0)
    for m in re.finditer(rb"\x01\x00\x00\x00", b[:limit]):
        cnt = m.start() - 92 - 4
        if cnt >= 4 and cnt not in seen:
            seen.add(cnt)
            if _animal_array_ok(b, cnt, limit, npairs):
                yield cnt


def _health_ok(b: bytes, p: int, animal_id: int, limit: int) -> int | None:
    """If a valid health entry for animal_id starts at p return the end of its block."""
    if p + 8 > limit or _u32(b, p) != animal_id:
        return None
    s = _u32(b, p + 4)
    if s < 16 or p + 8 + s > limit:
        return None
    k = p + 8
    if (_u32(b, k) != 1 or b[k + 4] != 1 or b[k + 5] != 1 or _u32(b, k + 6) != s - 10
            or b[k + 10] != 1 or _u32(b, k + 11) != s - 15):
        return None
    return k + s


def _walk_health(b: bytes, start: int, ids: list[int], limit: int):
    """Yield (entry_offsets, end_offset) candidates for the health array body (after its count).

    Each entry's tail length is found by validating the *next* entry (id AND inner size
    fields); ambiguity resolves to the shortest tail.  The end must be followed by the
    state-array header (u32 n, u32 ids[0]).
    """
    n = len(ids)
    if _health_ok(b, start, ids[0], limit) is None:
        return
    offs = [start]
    for i in range(n - 1):
        blk_end = _health_ok(b, offs[-1], ids[i], limit)
        if blk_end is None:
            return
        nxt = None
        for ln in range(4, _MAX_HEALTH_TAIL):
            if _health_ok(b, blk_end + ln, ids[i + 1], limit) is not None:
                nxt = blk_end + ln
                break
        if nxt is None:
            return
        offs.append(nxt)
    blk_end = _health_ok(b, offs[-1], ids[-1], limit)
    if blk_end is None:
        return
    for ln in range(4, _MAX_HEALTH_TAIL):
        e = blk_end + ln
        if e + 12 <= limit and _u32(b, e) == n and _u32(b, e + 4) == ids[0]:
            yield offs, e


def _walk_state(b: bytes, start: int, ids: list[int], table_off: int) -> list[int] | None:
    """Entry offsets (n + 1 values, last = end of array) of the state array body, or None.

    Entries are `u32 id + data`.  Standard totals are 40 + 18k.  A dynamic program over
    the whole array picks a chain of valid next-id positions that also ends exactly where
    the removed-animal list (u32 k + 12k bytes) meets the asset table.  Passes, in order:
    standard lengths + structural check (u32 4 at id+14), standard lengths, any length.
    """
    n = len(ids)
    # Every length the format allows, not just the ones seen so far: a missing one sends the
    # search to the any-length pass, which is very slow and can split entries in the wrong place
    # (the bytes inside an entry can look like the next animal id).
    std = range(_STATE_STD, _STATE_MAX, _STATE_STEP)

    def final_ok(pos: int) -> bool:
        return pos + 4 <= table_off and pos + 4 + 12 * _u32(b, pos) == table_off

    def last_len(pos: int, lengths) -> int | None:
        for ln in lengths:
            if final_ok(pos + ln):
                return ln
        return None

    def shape_ok(pos: int) -> bool:
        # every state entry seen has u32 4 at id+14..id+18 (14 bytes, u32 4, then the rest)
        return pos + 22 <= table_off and _u32(b, pos + 4 + 14) == 4

    for strict, lengths in ((True, std), (False, std), (False, range(8, _STATE_MAX))):
        if _u32(b, start) != ids[0] or (strict and not shape_ok(start)):
            continue
        prev: list[dict[int, int]] = [{start: -1}]
        for i in range(n - 1):
            cur: dict[int, int] = {}
            for pos in prev[-1]:
                for ln in lengths:
                    q = pos + ln
                    if (q + 4 <= table_off and q not in cur and _u32(b, q) == ids[i + 1]
                            and (not strict or shape_ok(q))):
                        cur[q] = pos
            if not cur:
                break
            prev.append(cur)
        else:
            for pos in prev[-1]:
                ln = last_len(pos, lengths)
                if ln is not None:
                    end = pos + ln
                    chain = [end, pos]
                    for lvl in range(len(prev) - 1, 0, -1):
                        pos = prev[lvl][pos]
                        chain.append(pos)
                    chain.reverse()
                    return chain
    return None


def _scan_herds(b: bytes, region_end: int, valid_ids: set[int]) -> list[tuple[int, Herd]]:
    """Find herd records inside [4, region_end): list of (start offset, Herd)."""
    found: list[tuple[int, Herd]] = []
    claimed: set[int] = set()
    cursor = 4
    for m in _ONE3_RE.finditer(b, 4 + 56, region_end):
        t = m.start() - 56
        if t < cursor:
            continue
        p = m.end()
        if p + 4 > region_end:
            continue
        cnt = _u32(b, p)
        if cnt == 0 or p + 4 + 4 * cnt + 8 > region_end:
            continue
        mem = list(struct.unpack_from(f"<{cnt}I", b, p + 4))
        leader, extra = struct.unpack_from("<2I", b, p + 4 + 4 * cnt)
        if leader != mem[0] or len(set(mem)) != cnt:
            continue
        if any(x not in valid_ids or x in claimed for x in mem):
            continue
        claimed.update(mem)
        found.append((t, Herd(len(found), Transform.from_bytes(b, t), mem, extra)))
        cursor = p + 4 + 4 * cnt + 8
    return found


# ---------------------------------------------------------------- the model

class Population:
    """Parsed population section.  Mutate the public lists/dataclasses, then ``to_bytes()``."""

    group_count: int
    herds: list[Herd]
    animals: list[Animal]
    health: list[HealthEntry]
    state: list[StateEntry]
    assets: AssetTable

    def __init__(self) -> None:
        self.group_count = 0
        self.herds = []
        self.animals = []
        self.health = []
        self.state = []
        self.assets = AssetTable([])
        self._segments: list[bytes | Herd] = []   # group region: opaque runs and herd records
        self._tail_pre = b""                      # removed list, up to the asset table
        self._tail_post = b""                     # FName table etc after the asset table
        self._index: dict[int, int] = {}

    # ---- parsing
    @classmethod
    def parse(cls, data: bytes) -> Population:
        b = bytes(data)
        self = cls()
        if len(b) < 8:
            raise ValueError("population section too short")
        self.group_count = _u32(b, 0)

        tbl_off, assets, tbl_end = _find_assets(b)
        self.assets = assets
        npairs = len(assets.pairs)

        last_err = "no animal array candidate"
        for cnt_off in _animal_array_candidates(b, tbl_off, npairs):
            try:
                self._parse_from_animals(b, cnt_off, tbl_off, tbl_end)
                return self
            except ValueError as e:      # candidate rejected, try the next one
                last_err = str(e)
        raise ValueError(f"cannot locate/parse population arrays: {last_err}")

    def _parse_from_animals(self, b: bytes, cnt_off: int, tbl_off: int, tbl_end: int) -> None:
        n = _u32(b, cnt_off)
        a0 = cnt_off + 4
        animals = [Animal.from_bytes(b, a0 + i * ANIMAL_SIZE) for i in range(n)]
        ids = [a.id for a in animals]
        if len(set(ids)) != n:
            raise ValueError("duplicate animal ids")
        a_end = a0 + n * ANIMAL_SIZE
        if a_end + 4 > tbl_off or _u32(b, a_end) != n:
            raise ValueError("health count mismatch")
        h0 = a_end + 4

        # h_offs is read after the loop, so it keeps its name (B007 does not see that use).
        for h_offs, h_end in _walk_health(b, h0, ids, tbl_off):  # noqa: B007
            s0 = h_end + 4
            s_offs = _walk_state(b, s0, ids, tbl_off)
            if s_offs is not None:
                break
        else:
            raise ValueError("health/state arrays do not validate")

        health = []
        for i in range(n):
            o = h_offs[i]
            sz = _u32(b, o + 4)
            e = h_offs[i + 1] if i + 1 < n else h_end
            health.append(HealthEntry(ids[i], b[o + 8:o + 8 + sz], b[o + 8 + sz:e]))
        state = [StateEntry(ids[i], b[s_offs[i] + 4:s_offs[i + 1]]) for i in range(n)]

        found = _scan_herds(b, cnt_off, set(ids))
        segments: list[bytes | Herd] = []
        cur = 4
        for t, herd in found:
            if t > cur:
                segments.append(b[cur:t])
            segments.append(herd)
            cur = t + Transform.SIZE + 4 + 4 * len(herd.members) + 8
        if cur < cnt_off:
            segments.append(b[cur:cnt_off])

        state_end = s_offs[-1]
        self.animals, self.health, self.state = animals, health, state
        self.herds = [h for _, h in found]
        self._segments = segments
        self._tail_pre = b[state_end:tbl_off]
        self._tail_post = b[tbl_end:]
        self._index = {}

    # ---- lookups
    def animal(self, id: int) -> Animal:
        i = self._index.get(id)
        if i is None or i >= len(self.animals) or self.animals[i].id != id:
            self._index = {a.id: k for k, a in enumerate(self.animals)}
            i = self._index.get(id)
            if i is None:
                raise KeyError(id)
        return self.animals[i]

    def herd_of(self, animal_id: int) -> Herd | None:
        for h in self.herds:
            if animal_id in h.members:
                return h
        return None

    def species_name(self, a: Animal) -> str:
        """e.g. 'BisonBisonAthabascae' (from the subspecies asset; config name as fallback)."""
        sub = self.assets.short(a.subspecies_idx)
        pre = "DA_AnimalSubspecies_"
        if sub.startswith(pre):
            return sub[len(pre):]
        parts = self.assets.short(a.config_idx).split("_")
        return parts[2] if len(parts) > 2 else parts[-1]

    def sex(self, a: Animal) -> str:
        """'F' or 'M' from the config short name (suffix tokens like _Leucistic are skipped)."""
        for tok in self.assets.short(a.config_idx).split("_")[3:]:
            if tok in ("F", "M"):
                return tok
        raise ValueError(f"no sex token in {self.assets.short(a.config_idx)!r}")

    # ---- validation / serialization
    def validate(self) -> list[str]:
        """Consistency problems that would make to_bytes() refuse (empty list = ok)."""
        probs = []
        na, nh, ns = len(self.animals), len(self.health), len(self.state)
        if not (na == nh == ns):
            probs.append(f"array lengths differ: animals={na} health={nh} state={ns}")
        else:
            for i, (a, h, s) in enumerate(
                zip(self.animals, self.health, self.state, strict=True)
            ):
                if not (a.id == h.animal_id == s.animal_id):
                    probs.append(
                        f"id order mismatch at {i}: animal {a.id} "
                        f"health {h.animal_id} state {s.animal_id}"
                    )
                    break
        ids = [a.id for a in self.animals]
        idset = set(ids)
        if len(idset) != len(ids):
            probs.append("duplicate animal ids")
        owner: dict[int, int] = {}
        for hi, h in enumerate(self.herds):
            if len(set(h.members)) != len(h.members):
                probs.append(f"herd {hi} lists a member twice")
            for m in h.members:
                if m not in idset:
                    probs.append(f"herd {hi} member {m} is not an animal")
                elif owner.setdefault(m, hi) != hi:
                    probs.append(f"animal {m} is in herds {owner[m]} and {hi}")
        seg_herds = [s for s in self._segments if isinstance(s, Herd)]
        if len(seg_herds) != len(self.herds) or any(
            a is not b for a, b in zip(seg_herds, self.herds, strict=True)
        ):
            probs.append(
                "herds list was reordered/added/removed; "
                "only editing existing herds is supported"
            )
        return probs

    def to_bytes(self) -> bytes:
        probs = self.validate()
        if probs:
            raise ValueError("; ".join(probs[:5]))
        n = len(self.animals)
        out = [_U32.pack(self.group_count)]
        for seg in self._segments:
            out.append(seg if isinstance(seg, bytes) else seg.to_bytes())
        out.append(_U32.pack(n))
        out.extend(a.to_bytes() for a in self.animals)
        out.append(_U32.pack(n))
        out.extend(h.to_bytes() for h in self.health)
        out.append(_U32.pack(n))
        out.extend(s.to_bytes() for s in self.state)
        out.append(self._tail_pre)
        out.append(self.assets.to_bytes())
        out.append(self._tail_post)
        return b"".join(out)
