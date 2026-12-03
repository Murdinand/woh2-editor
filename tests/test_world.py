import struct

import pytest

pytest.importorskip("ooz")

from woh2save.container import SaveFile, SaveFormatError
from woh2save.world import NEXT_ANIMAL_ID, POPULATION, WorldChunk


def world_names(sf):
    return [n for n in sf.names() if "World_0/" in n]


def test_world_chunks_exist(save_bytes):
    assert any(n.endswith("/Map01") for n in world_names(SaveFile.load(save_bytes)))


def test_parse_roundtrip(save_bytes):
    sf = SaveFile.load(save_bytes)
    for n in world_names(sf):
        x = sf.read(n)
        assert WorldChunk.parse(x).to_bytes() == x, n


def test_map01_sections(save_bytes):
    sf = SaveFile.load(save_bytes)
    w = WorldChunk.parse(sf.read("Game_0/World_0/Map01"))
    pop = w.get(POPULATION)
    assert pop.version == 12 and len(pop.data) > 1000
    nid = w.get(NEXT_ANIMAL_ID)
    assert len(nid.data) == 8
    assert w.next_animal_id == struct.unpack_from("<I", nid.data)[0]


def test_next_animal_id_setter_touches_first_u32_only(save_bytes):
    sf = SaveFile.load(save_bytes)
    w = WorldChunk.parse(sf.read("Game_0/World_0/Map01"))
    before = w.get(NEXT_ANIMAL_ID).data
    w.next_animal_id = 123456
    assert w.next_animal_id == 123456
    assert w.get(NEXT_ANIMAL_ID).data[4:] == before[4:]
    assert len(w.get(NEXT_ANIMAL_ID).data) == len(before)


def test_set_and_full_roundtrip_through_container(save_bytes):
    name = "Game_0/World_0/Map01"
    sf = SaveFile.load(save_bytes)
    w = WorldChunk.parse(sf.read(name))
    pop = w.get(POPULATION).data
    w.set(POPULATION, pop + b"\x00\x00")
    w.next_animal_id = w.next_animal_id + 5
    sf.write(name, w.to_bytes())
    sf2 = SaveFile.load(sf.to_bytes())
    assert sf2.verify() == []
    w2 = WorldChunk.parse(sf2.read(name))
    assert w2.get(POPULATION).data == pop + b"\x00\x00"
    assert w2.next_animal_id == w.next_animal_id
    assert [s.hash for s in w2.sections] == [s.hash for s in w.sections]
    assert [s.version for s in w2.sections] == [s.version for s in w.sections]


def test_get_missing_raises(save_bytes):
    w = WorldChunk.parse(SaveFile.load(save_bytes).read("Game_0/World_0/Map01"))
    with pytest.raises(KeyError):
        w.get(0x12345678)
    with pytest.raises(KeyError):
        w.set(0x12345678, b"")


def test_malformed():
    with pytest.raises(SaveFormatError, match="offset 0"):
        WorldChunk.parse(b"")
    with pytest.raises(SaveFormatError, match="tag"):
        WorldChunk.parse(b"\0" * 16)
    bad = struct.pack("<II", 0x3619636B, 1) + struct.pack("<IIII", 1, 1, 100, 0)
    with pytest.raises(SaveFormatError, match="offset 8"):
        WorldChunk.parse(bad)


def test_alignment_synthetic():
    w = WorldChunk.parse(WorldChunk().to_bytes())
    from woh2save.world import Section
    w.sections = [Section(1, 1, b"abc"), Section(2, 3, b"defgh")]
    out = w.to_bytes()
    w2 = WorldChunk.parse(out)
    assert [(s.hash, s.version, s.data) for s in w2.sections] == [(1, 1, b"abc"), (2, 3, b"defgh")]
    assert w2.to_bytes() == out
