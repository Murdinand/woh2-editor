"""World chunk (MapNN / Hub / MainMenu01) section table."""
from __future__ import annotations

import math
import struct
from dataclasses import dataclass

from .container import SaveFormatError

__all__ = ["POPULATION", "NEXT_ANIMAL_ID", "PLAYER", "PlayerPose", "Section", "WorldChunk",
           "read_player"]

POPULATION = 0xCB8501E0
NEXT_ANIMAL_ID = 0xBDE5D9DA
PLAYER = 0xA1900FEF
TABLE_TAG = 0x3619636B
_PLAYER_HEADER = bytes.fromhex("01000000" "01" "01" "55000000" "01" "50000000")
_PLAYER_SIZE = 15 + 80


def _align8(x: int) -> int:
    return (x + 7) & ~7


@dataclass
class Section:
    """One section of a world chunk."""

    hash: int
    version: int
    data: bytes


class WorldChunk:
    """Parsed section table: ``u32 tag, u32 count, count*(hash, version, size, offset)``."""

    def __init__(self, sections: list[Section] | None = None, tag: int = TABLE_TAG) -> None:
        self.tag = tag
        self.sections: list[Section] = sections if sections is not None else []

    @classmethod
    def parse(cls, data: bytes) -> WorldChunk:
        """Parse world chunk bytes; raises SaveFormatError when malformed."""
        if len(data) < 8:
            raise SaveFormatError(f"world chunk too short ({len(data)} bytes) at offset 0")
        tag, count = struct.unpack_from("<II", data, 0)
        if tag != TABLE_TAG:
            raise SaveFormatError(f"bad section table tag 0x{tag:08x} at offset 0")
        base = 8 + count * 16
        if base > len(data):
            raise SaveFormatError(f"section table ({count} entries) overruns chunk at offset 8")
        sections = []
        for i in range(count):
            epos = 8 + i * 16
            h, ver, size, off = struct.unpack_from("<IIII", data, epos)
            if base + off + size > len(data):
                raise SaveFormatError(
                    f"section 0x{h:08x} (entry at offset {epos}) spans "
                    f"{base + off}..{base + off + size}, beyond chunk end {len(data)}"
                )
            sections.append(Section(h, ver, bytes(data[base + off:base + off + size])))
        return cls(sections, tag)

    def get(self, h: int) -> Section:
        """Return the first section with hash ``h``; KeyError if absent."""
        for s in self.sections:
            if s.hash == h:
                return s
        raise KeyError(f"section 0x{h:08x} not present")

    def set(self, h: int, data: bytes) -> None:
        """Replace the payload of section ``h`` (version unchanged); KeyError if absent."""
        self.get(h).data = bytes(data)

    def to_bytes(self) -> bytes:
        """Serialise: sections placed at align8 offsets, no trailing padding."""
        table = bytearray()
        body = bytearray()
        for s in self.sections:
            body += b"\0" * (_align8(len(body)) - len(body))
            table += struct.pack("<IIII", s.hash, s.version, len(s.data), len(body))
            body += s.data
        return struct.pack("<II", self.tag, len(self.sections)) + bytes(table) + bytes(body)

    @property
    def next_animal_id(self) -> int:
        """First u32 of the next-animal-id section."""
        return struct.unpack_from("<I", self.get(NEXT_ANIMAL_ID).data, 0)[0]

    @next_animal_id.setter
    def next_animal_id(self, value: int) -> None:
        sec = self.get(NEXT_ANIMAL_ID)
        if len(sec.data) < 4:
            raise SaveFormatError("next-animal-id section shorter than 4 bytes")
        sec.data = struct.pack("<I", value) + sec.data[4:]


@dataclass
class PlayerPose:
    """Player pawn pose: location in cm, yaw in degrees (0 = +X, positive toward +Y)."""

    x: float
    y: float
    z: float
    yaw_deg: float


def read_player(world: WorldChunk) -> PlayerPose | None:
    """Player pose from the world chunk, or None when the section is missing, empty or its
    header bytes are not the known ones.  Read-only: this section is never written."""
    try:
        data = world.get(PLAYER).data
    except KeyError:
        return None
    if len(data) < _PLAYER_SIZE or data[:15] != _PLAYER_HEADER:
        return None
    v = struct.unpack_from("<10d", data, 15)
    if not all(math.isfinite(f) for f in v):
        return None
    qz, qw = v[2], v[3]
    yaw = math.degrees(2.0 * math.atan2(qz, qw))
    yaw = (yaw + 180.0) % 360.0 - 180.0
    if yaw == -180.0:
        yaw = 180.0
    return PlayerPose(v[4], v[5], v[6], yaw)
