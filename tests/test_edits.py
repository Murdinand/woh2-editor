"""Packet D: MapEditor edits, on Map01 of the real s2_pre_edit save."""
from __future__ import annotations

import pytest
from conftest import fixture

from woh2save.container import SaveFile
from woh2save.edits import AddSpec, MapEditor
from woh2save.population import Population
from woh2save.world import POPULATION, WorldChunk

MAP = "Game_0/World_0/Map01"
BISON = "BisonBisonAthabascae"


def _editor(seed=1, name="s2_pre_edit.nrgs"):
    return MapEditor(SaveFile.load(fixture(name)), seed=seed)


@pytest.fixture
def ed():
    return _editor()


def _state(e):
    return (e.pop.to_bytes(), e.world.next_animal_id)


def _herd(e, kind, species=BISON):
    return next(h for h in e.herds_of_species(species) if e.herd_type(h) == kind)


# ------------------------------------------------------------------ queries

def test_queries(ed):
    c = ed.species_counts()[BISON]
    assert c["total"] == 303 and c["F"] + c["M"] == 303 and 0 < c["juvenile"] < 303
    hs = ed.herds_of_species(BISON)
    assert len(hs) == 41
    assert all({ed.pop.species_name(ed.pop.animal(m)) for m in h.members} == {BISON} for h in hs)
    assert ed.herds_of_species("NoSuchSpecies") == []
    assert {ed.herd_type(h) for h in hs} == {"mixed", "bachelor", "single"}


def test_bad_map_name():
    with pytest.raises(ValueError):
        MapEditor(SaveFile.load(fixture("s2_pre_edit.nrgs")), "Game_0/Nope")


# ------------------------------------------------------------------ heal

def test_heal(ed):
    wounded = [h.animal_id for h in ed.pop.health if h.wounded]
    n = ed.heal()
    assert n == len(wounded)
    assert not any(h.wounded for h in ed.pop.health)
    assert ed.pop.validate() == []
    assert ed.heal() == 0


def test_heal_subset_and_unknown(ed):
    wounded = [h.animal_id for h in ed.pop.health if h.wounded]
    if not wounded:
        pytest.skip("no wounded animals in fixture")
    assert ed.heal([wounded[0], wounded[0]]) == 1
    assert sum(h.wounded for h in ed.pop.health) == len(wounded) - 1
    before = _state(ed)
    with pytest.raises(ValueError):
        ed.heal([wounded[-1], 999999999])
    assert _state(ed) == before


# ------------------------------------------------------------------ add

def test_add_animals_basics(ed):
    herd = _herd(ed, "mixed")
    old_members = list(herd.members)
    leader = herd.members[0]
    nid = ed.world.next_animal_id
    n_before = len(ed.pop.animals)
    specs = [AddSpec("F"), AddSpec("M"), AddSpec("F", adult=False), AddSpec("M", adult=False)]
    ids = ed.add_animals(herd, specs)
    assert ids == [nid, nid + 1, nid + 2, nid + 3]
    assert ed.world.next_animal_id == nid + 4
    assert len(ed.pop.animals) == n_before + 4
    assert ed.pop.validate() == []
    assert herd.members[0] == leader and set(old_members) < set(herd.members)
    for i, s in zip(ids, specs, strict=True):
        a = ed.pop.animal(i)
        assert ed.pop.sex(a) == s.sex and a.adult == s.adult
        assert ed.pop.species_name(a) == BISON and ed.pop.herd_of(i) is herd
        assert 0.05 <= a.quality <= 0.95
        k = ed.pop.animals.index(a)
        assert ed.pop.state[k].data == bytes(14) + (4).to_bytes(4, "little") + bytes(18)
        assert not ed.pop.health[k].wounded and ed.pop.health[k].animal_id == i
    # adults before juveniles among the new ones, juveniles appended at the end
    assert herd.members[-2:] == ids[2:]


def test_add_adult_age_order_and_default_age():
    e = _editor()
    herd = _herd(e, "mixed")
    ids = e.add_animals(herd, [AddSpec("F") for _ in range(6)])
    for i in ids:
        assert e.pop.animal(i).age >= 3
    # each new adult sits after the leader, after every adult not older than it, and
    # before the first older adult (existing adults only)
    for i in ids:
        age, p = e.pop.animal(i).age, herd.members.index(i)
        assert p >= 1
        for m in herd.members[1:p]:
            a = e.pop.animal(m)
            assert a.flag == 1 and (a.age <= age or m in ids)


def test_add_explicit_age_location_template(ed):
    herd = _herd(ed, "mixed")
    t = next(ed.pop.animal(m) for m in herd.members
             if ed.pop.sex(ed.pop.animal(m)) == "F" and ed.pop.animal(m).flag == 1)
    (i,) = ed.add_animals(herd, [AddSpec("F", age=7, template_id=t.id,
                                         location=(1.0, 2.0, 3.0))])
    a = ed.pop.animal(i)
    assert a.age == 7 and a.transform.location == (1.0, 2.0, 3.0)
    assert a.transform.rotation == t.transform.rotation
    assert (a.config_idx, a.subspecies_idx) == (t.config_idx, t.subspecies_idx)


def test_add_default_location_near_herd_mate(ed):
    import math
    herd = _herd(ed, "mixed")
    ids = ed.add_animals(herd, [AddSpec("F") for _ in range(5)])
    old = [ed.pop.animal(m).transform.location for m in herd.members if m not in ids]
    for i in ids:
        x, y, z = ed.pop.animal(i).transform.location
        assert any(oz == z and 249.9 <= math.hypot(x - ox, y - oy) <= 900.1
                   for ox, oy, oz in old)


def test_add_uses_global_template_when_herd_lacks_class(ed):
    herd = _herd(ed, "bachelor")      # males only: a female must come from elsewhere on the map
    (i,) = ed.add_animals(herd, [AddSpec("F")])
    assert ed.pop.sex(ed.pop.animal(i)) == "F"
    assert ed.pop.validate() == []


def test_add_refusals(ed):
    herd = _herd(ed, "mixed")
    other = next(a for a in ed.pop.animals if ed.pop.species_name(a) != BISON)
    cases = [
        [],
        [AddSpec("X")],
        [AddSpec("f")],
        [AddSpec("F", age=-1)],
        [AddSpec("F", age=2.5)],
        [AddSpec("F", location=(1.0, 2.0))],
        [AddSpec("F", location=(float("nan"), 0.0, 0.0))],
        [AddSpec("F", template_id=123456789)],
        [AddSpec(ed.pop.sex(other), adult=other.adult, template_id=other.id)],   # species mixing
        [AddSpec("F"), AddSpec("Z")],                                             # second bad
        ["not a spec"],
    ]
    before = _state(ed)
    for specs in cases:
        with pytest.raises(ValueError):
            ed.add_animals(herd, specs)
        assert _state(ed) == before
    # template of wrong sex
    m = next(ed.pop.animal(x) for x in herd.members if ed.pop.sex(ed.pop.animal(x)) == "M")
    with pytest.raises(ValueError):
        ed.add_animals(herd, [AddSpec("F", template_id=m.id)])
    assert _state(ed) == before


def test_add_refuses_foreign_herd_and_stale_next_id(ed):
    other = _editor(2)
    with pytest.raises(ValueError):
        ed.add_animals(other.pop.herds[0], [AddSpec("F")])
    herd = _herd(ed, "mixed")
    ed.world.next_animal_id = 5
    with pytest.raises(ValueError):
        ed.add_animals(herd, [AddSpec("F")])


def test_add_no_template_anywhere_refuses():
    e = _editor()
    # a species with only one sex on the map would be needed; emulate by removing all bison F
    herd = _herd(e, "bachelor")
    females = [a.id for a in e.pop.animals
               if e.pop.species_name(a) == BISON and e.pop.sex(a) == "F"]
    herds = {id(e.pop.herd_of(f)): e.pop.herd_of(f) for f in females}
    for h in herds.values():
        # leaders cannot be removed alone; remove whole herd when needed
        e.remove_animals([m for m in h.members])
    with pytest.raises(ValueError, match="template"):
        e.add_animals(herd, [AddSpec("F")])


# ------------------------------------------------------------------ remove

def test_remove_animals(ed):
    herd = _herd(ed, "mixed")
    victims = herd.members[-2:]
    n = len(ed.pop.animals)
    ed.remove_animals(victims)
    assert len(ed.pop.animals) == n - 2
    assert len(ed.pop.health) == len(ed.pop.state) == n - 2
    assert not set(victims) & set(herd.members)
    assert ed.pop.validate() == []
    ed.pop.to_bytes()
    for v in victims:
        with pytest.raises(KeyError):
            ed.pop.animal(v)


def test_remove_leader_alone_refused(ed):
    herd = _herd(ed, "mixed")
    before = _state(ed)
    with pytest.raises(ValueError, match="leads"):
        ed.remove_animals([herd.members[0]])
    with pytest.raises(ValueError):
        ed.remove_animals([herd.members[-1], herd.members[0]])
    assert _state(ed) == before


def test_remove_whole_herd_including_leader(ed):
    herd = _herd(ed, "mixed")
    ids = list(herd.members)
    n = len(ed.pop.animals)
    ed.remove_animals(ids)
    assert len(ed.pop.animals) == n - len(ids)
    assert herd.members == []
    assert ed.pop.validate() == []
    reparsed = Population.parse(ed.pop.to_bytes())
    assert len(reparsed.animals) == n - len(ids)


def test_remove_unknown_and_empty(ed):
    herd = _herd(ed, "mixed")
    before = _state(ed)
    with pytest.raises(ValueError):
        ed.remove_animals([herd.members[-1], 987654321])
    with pytest.raises(ValueError):
        ed.remove_animals([])
    assert _state(ed) == before


# ------------------------------------------------------------------ leader

def test_set_leader(ed):
    herd = _herd(ed, "mixed")
    new = herd.members[2]
    order = [m for m in herd.members if m != new]
    ed.set_leader(herd, new)
    assert herd.members == [new] + order
    assert ed.pop.validate() == []
    assert Population.parse(ed.pop.to_bytes()).herds[herd.index].members[0] == new
    ed.set_leader(herd, new)   # no-op


def test_set_leader_refusals(ed):
    herd = _herd(ed, "mixed")
    outsider = _herd(ed, "bachelor").members[0]
    before = _state(ed)
    with pytest.raises(ValueError):
        ed.set_leader(herd, outsider)
    with pytest.raises(ValueError):
        ed.set_leader(herd, -5)
    assert _state(ed) == before


# ------------------------------------------------------------------ move

def test_move_herd(ed):
    herd = _herd(ed, "mixed")
    h0 = herd.transform.location
    locs = {m: ed.pop.animal(m).transform.location for m in herd.members}
    bystander = next(a for a in ed.pop.animals if a.id not in herd.members)
    b0 = bystander.transform.location
    ed.move_herd(herd, 100.0, -200.0, 5.0)
    assert herd.transform.location == pytest.approx((h0[0] + 100, h0[1] - 200, h0[2] + 5))
    for m, (x, y, z) in locs.items():
        assert ed.pop.animal(m).transform.location == pytest.approx((x + 100, y - 200, z + 5))
    assert ed.pop.animal(bystander.id).transform.location == b0
    assert ed.pop.validate() == []
    ed.move_herd(herd, 1.0, 1.0)
    assert herd.transform.location[2] == pytest.approx(h0[2] + 5)


def test_move_herd_refusals(ed):
    herd = _herd(ed, "mixed")
    before = _state(ed)
    with pytest.raises(ValueError):
        ed.move_herd(herd, float("inf"), 0)
    with pytest.raises(ValueError):
        ed.move_herd(herd, 0, float("nan"))
    with pytest.raises(ValueError):
        ed.move_herd(_editor(3).pop.herds[0], 1, 1)
    assert _state(ed) == before


# ------------------------------------------------------------------ grow

def _bison_total(e):
    return e.species_counts()[BISON]["total"]


def test_grow_by_count(ed):
    nid = ed.world.next_animal_id
    res = ed.grow_species(BISON, by_count=60)
    ids = sorted(i for v in res.values() for i in v)
    assert len(ids) == 60 and ids == list(range(nid, nid + 60))
    assert ed.world.next_animal_id == nid + 60 and _bison_total(ed) == 363
    assert ed.pop.validate() == []
    assert all(len(v) >= 1 for v in res.values())


def test_grow_by_count_fewer_than_herds(ed):
    res = ed.grow_species(BISON, by_count=5)
    assert len(res) == 5 and all(len(v) == 1 for v in res.values())


def test_grow_by_percent(ed):
    res = ed.grow_species(BISON, by_percent=10)
    assert sum(len(v) for v in res.values()) == round(303 * 0.10)
    assert ed.pop.validate() == []


def test_grow_to_range(ed):
    lo, hi = 12, 15
    small = {h.index for h in ed.herds_of_species(BISON) if len(h.members) < lo}
    big = {h.index: list(h.members) for h in ed.herds_of_species(BISON) if len(h.members) >= lo}
    assert small
    res = ed.grow_species(BISON, to_range=(lo, hi))
    assert set(res) == small
    for h in ed.herds_of_species(BISON):
        if h.index in small:
            assert lo <= len(h.members) <= hi
        else:
            assert h.members == big[h.index]
    assert ed.pop.validate() == []


def test_grow_include_filter(ed):
    kinds = {h.index: ed.herd_type(h) for h in ed.herds_of_species(BISON)}
    res = ed.grow_species(BISON, by_count=40, include={"bachelor"})
    assert res and all(kinds[i] == "bachelor" for i in res)
    for i in res:
        h = next(h for h in ed.pop.herds if h.index == i)
        assert all(ed.pop.sex(ed.pop.animal(m)) == "M" for m in h.members)
    res = ed.grow_species(BISON, by_count=40, include=["single"])
    assert all(kinds[i] == "single" for i in res)


def test_grow_keeps_herd_ratio(ed):
    herd = _herd(ed, "mixed")
    k = len(herd.members)
    ed.grow_species(BISON, to_range=(4 * k, 4 * k))   # only herds < 4k get grown to exactly 4k
    assert len(herd.members) == 4 * k
    ms = [ed.pop.animal(m) for m in herd.members]
    fem = sum(ed.pop.sex(a) == "F" for a in ms)
    assert fem >= 1 and any(a.flag == 1 for a in ms)


def test_grow_refusals(ed):
    before = _state(ed)
    bad = [
        dict(),
        dict(by_count=1, by_percent=5),
        dict(by_count=0), dict(by_count=-3), dict(by_count=2.5),
        dict(by_percent=0), dict(by_percent=-1), dict(by_percent=float("nan")),
        dict(to_range=(0, 5)), dict(to_range=(5, 3)), dict(to_range=(2,)),
        dict(to_range=(2.0, 4)),
        dict(by_count=3, include=set()), dict(by_count=3, include={"nope"}),
        dict(by_count=3, mix="random"),
    ]
    for kw in bad:
        with pytest.raises(ValueError):
            ed.grow_species(BISON, **kw)
    with pytest.raises(ValueError):
        ed.grow_species("NoSuchSpecies", by_count=3)
    assert _state(ed) == before


def test_grow_to_range_nothing_to_do(ed):
    assert ed.grow_species(BISON, to_range=(1, 1)) == {}


def test_grow_is_atomic(ed, monkeypatch):
    before = _state(ed)
    orig = ed.add_animals
    calls = []

    def flaky(herd, specs):
        if calls:
            raise ValueError("boom")
        calls.append(1)
        return orig(herd, specs)

    monkeypatch.setattr(ed, "add_animals", flaky)
    with pytest.raises(ValueError, match="boom"):
        ed.grow_species(BISON, by_count=20)
    assert calls and _state(ed) == before
    assert ed.pop.validate() == []


def test_add_is_atomic_on_late_failure(ed, monkeypatch):
    herd = _herd(ed, "mixed")
    before = _state(ed)
    members = list(herd.members)
    n = {"c": 0}
    orig = ed.rng.getrandbits

    def boom(k):
        n["c"] += 1
        if n["c"] == 2:
            raise RuntimeError("late failure")
        return orig(k)

    monkeypatch.setattr(ed.rng, "getrandbits", boom)
    with pytest.raises(RuntimeError):
        ed.add_animals(herd, [AddSpec("F"), AddSpec("M"), AddSpec("F")])
    assert herd.members == members and _state(ed) == before


def test_move_and_remove_atomic_on_failure(ed, monkeypatch):
    herd = _herd(ed, "mixed")
    before = _state(ed)
    monkeypatch.setattr(ed.pop, "validate", lambda: ["forced"])
    with pytest.raises(ValueError):
        ed.remove_animals(herd.members[-1:])
    monkeypatch.undo()
    assert _state(ed) == before


# ------------------------------------------------------------------ determinism

def _run(seed):
    e = _editor(seed)
    e.grow_species(BISON, by_count=30)
    e.add_animals(_herd(e, "mixed"), [AddSpec("F"), AddSpec("M", adult=False)])
    return e.pop.to_bytes()


def test_deterministic_with_seed():
    assert _run(42) == _run(42)
    assert _run(42) != _run(43)


# ------------------------------------------------------------------ commit / round trip

def test_commit_roundtrip(tmp_path):
    sf = SaveFile.load(fixture("s2_pre_edit.nrgs"))
    e = MapEditor(sf, seed=7)
    nid = e.world.next_animal_id
    herd = _herd(e, "mixed")
    e.heal()
    ids = e.add_animals(herd, [AddSpec("F"), AddSpec("M")])
    e.grow_species(BISON, by_count=10)
    e.remove_animals(herd.members[-1:] if herd.members[-1] not in ids else [ids[-1]])
    e.set_leader(herd, herd.members[1])
    e.move_herd(herd, 50.0, 50.0)
    e.commit()
    out = sf.to_bytes()
    re = SaveFile.load(out)
    assert re.verify() == []
    w = WorldChunk.parse(re.read(MAP))
    p = Population.parse(w.get(POPULATION).data)
    assert p.validate() == [] and p.to_bytes() == w.get(POPULATION).data
    assert w.next_animal_id == e.world.next_animal_id > nid
    assert len(p.animals) == len(e.pop.animals)
    assert p.herds[herd.index].members == herd.members
    assert not any(h.wounded for h in p.health)
    # a second editor over the reloaded save sees the same counts
    e2 = MapEditor(re)
    assert e2.species_counts() == e.species_counts()
    # other chunks untouched
    orig = SaveFile.load(fixture("s2_pre_edit.nrgs"))
    for n in orig.names():
        if n != MAP:
            assert orig.read(n) == re.read(n)
    p2 = tmp_path / "x.nrgs"
    re.save(p2)
    assert SaveFile.load(p2).verify() == []


def test_commit_refuses_inconsistent(ed):
    ed.pop.health.pop()
    with pytest.raises(ValueError):
        ed.commit()


# ------------------------------------------------------------------ bison reproduction

def test_bison_edit_reproduction():
    sf = SaveFile.load(fixture("s2_pre_edit.nrgs"))
    e = MapEditor(sf, seed=2026)
    first = e.world.next_animal_id
    before = e.species_counts()
    assert before[BISON]["total"] == 303
    others = {k: v for k, v in before.items() if k != BISON}
    herds = e.herds_of_species(BISON)
    touched = 0
    new_ids: list[int] = []
    for h in herds:
        has_f = any(e.pop.sex(e.pop.animal(m)) == "F" for m in h.members)
        if has_f:
            specs = ([AddSpec("F")] * 5 + [AddSpec("M")]
                     + [AddSpec("F", adult=False), AddSpec("M", adult=False)])
        else:
            specs = [AddSpec("M")] * 2
        new_ids += e.add_animals(h, specs)
        touched += 1
    assert touched == len(herds) == 41
    assert len(new_ids) == 220
    assert new_ids == list(range(first, first + 220))      # contiguous from old next id
    assert e.world.next_animal_id == first + 220
    assert e.species_counts()[BISON]["total"] == 523
    assert {k: v for k, v in e.species_counts().items() if k != BISON} == others
    assert e.pop.validate() == []
    e.commit()
    re = SaveFile.load(sf.to_bytes())
    assert re.verify() == []
    assert MapEditor(re).species_counts()[BISON]["total"] == 523
    assert MapEditor(re).world.next_animal_id == first + 220
