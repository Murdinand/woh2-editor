"""Packet B: population section model, tested against every real fixture save."""
from __future__ import annotations

import copy
import functools
import struct

import _extract as E
import pytest
from conftest import fixture

from woh2save.population import (
    Animal,
    AssetTable,
    HealthEntry,
    Herd,
    Population,
    StateEntry,
    Transform,
)

ONE3 = struct.pack("<3d", 1.0, 1.0, 1.0)
BISON = "BisonBisonAthabascae"


@functools.cache
def _sections(path) -> dict[str, bytes]:
    return E.population_sections(path.read_bytes())


@pytest.fixture
def pops(save_path):
    secs = _sections(save_path)
    assert secs, "no population sections found in fixture"
    return secs


def _each(pops):
    for name, raw in pops.items():
        yield name, raw, Population.parse(raw)


def _map01(name):
    raw = _sections(fixture(name))["Game_0/World_0/Map01"]
    return raw, Population.parse(raw)


# ------------------------------------------------------------------ acceptance

def test_fixture_has_expected_world_chunks(pops):
    # every fixture carries these three maps' populations
    for want in ("Map01", "Map02", "Hub"):
        assert any(k.endswith(want) for k in pops), want


def test_roundtrip_byte_identical(pops):
    for name, raw, pop in _each(pops):
        assert pop.to_bytes() == raw, name


def test_lengths_and_id_order(pops):
    for name, _raw, pop in _each(pops):
        assert len(pop.animals) == len(pop.health) == len(pop.state) > 0, name
        for a, h, s in zip(pop.animals, pop.health, pop.state, strict=True):
            assert a.id == h.animal_id == s.animal_id, name
        ids = [a.id for a in pop.animals]
        assert len(set(ids)) == len(ids), name


def test_herd_invariants(pops):
    for name, _raw, pop in _each(pops):
        ids = {a.id for a in pop.animals}
        seen = {}
        for hi, h in enumerate(pop.herds):
            assert h.index == hi and h.members, name
            assert h.leader == h.members[0]
            for m in h.members:
                assert m in ids, (name, m)
                assert m not in seen, (name, m, "in two herds")
                seen[m] = hi
        assert len(pop.herds) <= pop.group_count
        for a in pop.animals[:50]:
            assert pop.herd_of(a.id) is (pop.herds[seen[a.id]] if a.id in seen else None)
        assert pop.validate() == []


def test_all_groups_accounted_for(pops):
    """Independent check: number of (1,1,1) scale triples in the group region == group_count,
    and every group with members was located as a herd."""
    for name, raw, pop in _each(pops):
        a0 = raw.find(pop.animals[0].to_bytes())
        assert a0 > 4
        region = raw[4:a0 - 4]
        assert struct.unpack_from("<I", raw, a0 - 4)[0] == len(pop.animals)
        assert region.count(ONE3) == pop.group_count, name
        assert 0 < len(pop.herds) <= pop.group_count


def test_animal_records_sane(pops):
    for _name, _raw, pop in _each(pops):
        n = len(pop.assets.pairs)
        for a in pop.animals:
            assert a.c == 1
            assert a.config_idx < n and a.subspecies_idx < n
            assert a.transform.scale == (1.0, 1.0, 1.0)
            assert a.flag in (0, 1, 3, 4)
            assert len(a.to_bytes()) == 105
            assert pop.sex(a) in ("F", "M")
            assert pop.species_name(a) in pop.assets.short(a.subspecies_idx)
            assert pop.assets.short(a.config_idx).startswith("DA_AnimalConfig_")
            assert pop.assets.short(a.subspecies_idx).startswith("DA_AnimalSubspecies_")


def test_health_and_state_shapes(pops):
    for name, _raw, pop in _each(pops):
        for h in pop.health:
            s = len(h.block)
            assert struct.unpack_from("<I", h.block, 6)[0] == s - 10
            assert struct.unpack_from("<I", h.block, 11)[0] == s - 15
            assert len(h.tail) >= 28
            assert h.part_values()
            if not h.wounded:
                assert len(h.tail) == 28 and not any(h.tail[4:])
        for st in pop.state:
            total = len(st.data) + 4
            assert total >= 40 and (total - 40) % 18 == 0, (name, total)
            assert struct.unpack_from("<I", st.data, 14)[0] == 4


def test_asset_table(pops):
    for _name, raw, pop in _each(pops):
        assert pop.assets.pairs
        assert all(p.startswith("/Game/") for p, _ in pop.assets.pairs)
        assert AssetTable(pop.assets.pairs).to_bytes() in raw


def test_bison_counts():
    for fx, expect in (("s2_pre_edit.nrgs", 303), ("s3_edited_stored.nrgs", 523)):
        raw, pop = _map01(fx)
        assert sum(pop.species_name(a) == BISON for a in pop.animals) == expect


def test_leucistic_sex_and_species():
    raw, pop = _map01("s2_pre_edit.nrgs")
    names = {pop.assets.short(a.config_idx) for a in pop.animals}
    leu = [n for n in names if n.endswith("Leucistic")]
    for a in pop.animals:
        if pop.assets.short(a.config_idx) in leu:
            assert pop.sex(a) == "M"
            assert pop.species_name(a) == "CervusCanadensisNelsoni"
            return
    pytest.skip("no leucistic animal in fixture")


def test_animal_lookup():
    raw, pop = _map01("s2_pre_edit.nrgs")
    a = pop.animals[100]
    assert pop.animal(a.id) is a
    with pytest.raises(KeyError):
        pop.animal(-5)


# ------------------------------------------------------------------ hardening

def test_state_entries_not_fooled_by_ids_inside_data():
    """s2 Map01 contains a state entry that legacy measured as 17 + 63 bytes."""
    raw, pop = _map01("s2_pre_edit.nrgs")
    lens = {len(s.data) + 4 for s in pop.state}
    assert lens <= {40, 58}
    assert 17 not in lens and 63 not in lens


def test_state_and_health_with_planted_next_ids_still_parse():
    raw, pop = _map01("s2_pre_edit.nrgs")
    # long state entry (58) with the NEXT animal's id planted at offset 40 (a decoy boundary)
    i = next(k for k, s in enumerate(pop.state) if len(s.data) == 54 and k + 3 < len(pop.state))
    nid = pop.state[i + 1].animal_id
    d = bytearray(pop.state[i].data)
    struct.pack_into("<I", d, 36, nid)       # entry offset 40
    pop.state[i] = StateEntry(pop.state[i].animal_id, bytes(d))
    # wounded health tail carrying the next id value inside it
    j = next(k for k, h in enumerate(pop.health) if len(h.tail) == 46)
    t = bytearray(pop.health[j].tail)
    struct.pack_into("<I", t, 8, pop.health[j + 1].animal_id if j + 1 < len(pop.health) else 0)
    pop.health[j] = HealthEntry(pop.health[j].animal_id, pop.health[j].block, bytes(t))
    out = pop.to_bytes()
    again = Population.parse(out)
    assert [s.data for s in again.state] == [s.data for s in pop.state]
    assert [(h.block, h.tail) for h in again.health] == [(h.block, h.tail) for h in pop.health]
    assert again.to_bytes() == out


def test_parse_rejects_garbage():
    with pytest.raises(ValueError):
        Population.parse(b"\x00" * 64)
    with pytest.raises(ValueError):
        Population.parse(bytes(range(256)) * 40)


# ------------------------------------------------------------------ edits

def test_heal():
    raw, pop = _map01("s2_pre_edit.nrgs")
    wounded = [i for i, h in enumerate(pop.health) if h.wounded]
    assert len(wounded) == 15
    assert all(len(pop.health[i].tail) == 46 for i in wounded)
    before = copy.deepcopy(pop.health)
    for i in wounded:
        h = pop.health[i].healed()
        assert not h.wounded and len(h.tail) == 28
        assert h.tail[:4] == before[i].tail[:4] and not any(h.tail[4:])
        assert len(h.block) == len(before[i].block)
        assert all(v == 1.0 for v in h.part_values())
        assert h.healed() == h
        pop.health[i] = h
    out = pop.to_bytes()
    assert len(out) == len(raw) - 15 * 18
    again = Population.parse(out)
    assert not any(h.wounded for h in again.health)
    for i, (a, b) in enumerate(zip(before, again.health, strict=True)):
        if i not in wounded:
            assert a == b


def test_healthy_entry_heal_is_identity(pops):
    for _name, _raw, pop in _each(pops):
        for h in pop.health:
            if not h.wounded:
                assert h.healed() == h


def test_with_id():
    raw, pop = _map01("s2_pre_edit.nrgs")
    h = pop.health[3]
    h2 = h.with_id(999999)
    assert h2.animal_id == 999999 and h2.block == h.block and h2.tail == h.tail


def _herd_with(pop, size):
    return next(h for h in pop.herds if len(h.members) >= size)


def test_members_edit_append_remove_reorder():
    raw, pop = _map01("s2_pre_edit.nrgs")
    outside = [a.id for a in pop.animals if pop.herd_of(a.id) is None]
    h = _herd_with(pop, 4)
    old = list(h.members)
    # reorder (new leader), remove one, append one outside of any herd
    h.members = [old[2], old[0], old[3]]          # old[1] removed, new leader
    if outside:
        h.members.append(outside[0])
    out = pop.to_bytes()
    again = Population.parse(out)
    assert again.herds[h.index].members == h.members
    assert again.herds[h.index].leader == old[2]
    assert len(out) == len(raw) + 4 * (len(h.members) - len(old))
    # everything else untouched
    for k, (x, y) in enumerate(zip(pop.herds, again.herds, strict=True)):
        assert x == y, k
    assert again.animals == pop.animals
    # undo -> byte identical
    again.herds[h.index].members = old
    assert again.to_bytes() == raw


def test_herd_transform_edit():
    raw, pop = _map01("s2_pre_edit.nrgs")
    h = pop.herds[5]
    loc = h.transform.location
    h.transform = Transform(
        h.transform.rotation, (loc[0] + 100.0, loc[1], loc[2]), h.transform.scale
    )
    again = Population.parse(pop.to_bytes())
    assert again.herds[5].transform.location[0] == loc[0] + 100.0
    assert len(again.herds) == len(pop.herds)


def test_clone_animal_into_herd_with_new_id(save_path):
    secs = _sections(save_path)
    raw = secs["Game_0/World_0/Map01"]
    pop = Population.parse(raw)
    nid = E.next_animal_id(save_path.read_bytes(), "Game_0/World_0/Map01")
    base = max(a.id for a in pop.animals)
    nid = max(nid or 0, base + 1)
    herd = next(h for h in pop.herds if len(h.members) >= 2)
    src = pop.animal(herd.members[1])
    i = pop.animals.index(src)
    new = copy.deepcopy(src)
    new.id = nid
    new.transform = Transform(src.transform.rotation,
                              (src.transform.location[0] + 300.0, *src.transform.location[1:]),
                              src.transform.scale)
    pop.animals.append(new)
    pop.health.append(pop.health[i].with_id(nid))
    pop.state.append(StateEntry(nid, pop.state[i].data))
    herd.members.append(nid)
    out = pop.to_bytes()
    again = Population.parse(out)
    assert len(again.animals) == len(Population.parse(raw).animals) + 1
    assert again.animals[-1].id == nid and again.animals[-1] == new
    assert again.health[-1].animal_id == nid and again.state[-1].animal_id == nid
    assert again.herd_of(nid).index == herd.index
    assert again.herd_of(nid).members == herd.members
    assert again.validate() == []
    assert again.to_bytes() == out


def test_remove_animal_everywhere():
    raw, pop = _map01("s2_pre_edit.nrgs")
    victim = pop.herds[10].members[-1]
    i = [a.id for a in pop.animals].index(victim)
    del pop.animals[i], pop.health[i], pop.state[i]
    pop.herds[10].members.remove(victim)
    again = Population.parse(pop.to_bytes())
    assert victim not in {a.id for a in again.animals}
    assert again.herd_of(victim) is None


# ------------------------------------------------------------------ serialize-time validation

def test_to_bytes_validation_errors():
    raw, pop = _map01("s2_pre_edit.nrgs")

    def fresh():
        return Population.parse(raw)

    p = fresh()
    p.animals.append(copy.deepcopy(p.animals[0]))
    with pytest.raises(ValueError):
        p.to_bytes()
    p = fresh()
    p.health.pop()
    with pytest.raises(ValueError):
        p.to_bytes()
    p = fresh()
    p.state.pop()
    with pytest.raises(ValueError):
        p.to_bytes()
    p = fresh()
    p.state[0], p.state[1] = p.state[1], p.state[0]
    with pytest.raises(ValueError):
        p.to_bytes()
    p = fresh()
    p.health[0] = p.health[0].with_id(1)
    with pytest.raises(ValueError):
        p.to_bytes()
    p = fresh()
    p.herds[0].members.append(123456789)  # unknown id
    with pytest.raises(ValueError):
        p.to_bytes()
    p = fresh()
    p.herds[0].members.append(p.herds[1].members[0])  # id in two herds
    with pytest.raises(ValueError):
        p.to_bytes()
    p = fresh()
    p.herds.pop()
    with pytest.raises(ValueError):
        p.to_bytes()
    assert fresh().to_bytes() == raw


def test_dataclass_basics():
    t = Transform((0.0, 0.0, 0.0, 1.0), (1.0, 2.0, 3.0), (1.0, 1.0, 1.0))
    a = Animal(t, 7, 0.5, 3, 1, 99, 4, 5, 1)
    assert a.adult and len(a.to_bytes()) == 105
    assert Animal.from_bytes(a.to_bytes()) == a
    assert not Animal(t, 7, 0.5, 3, 1, 99, 4, 5, 0).adult
    assert Herd(0, t, [1, 2], 5).leader == 1
