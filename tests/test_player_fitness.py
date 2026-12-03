"""M2.5: player pose reading, set_stats / set_fitness, session batches and API shapes."""
from __future__ import annotations

import math
import shutil
import struct

import pytest
from conftest import fixture

from woh2editor.api import EditorApi
from woh2editor.session import EditSession, StaleRevision
from woh2save.container import SaveFile
from woh2save.edits import MapEditor
from woh2save.population import ANIMAL_SIZE, Population
from woh2save.world import PLAYER, POPULATION, WorldChunk, read_player

M1 = "Game_0/World_0/Map01"
BISON = "BisonBisonAthabascae"


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    monkeypatch.setenv("WOH2_EDITOR_HOME", str(tmp_path))


def _editor(name="s2_pre_edit.nrgs", seed=3):
    return MapEditor(SaveFile.load(fixture(name)), M1, seed=seed)


def _herd(e, min_size=4):
    return next(h for h in e.herds_of_species(BISON)
                if e.herd_type(h) == "mixed" and len(h.members) >= min_size
                and any(e.pop.animal(m).flag == 0 for m in h.members))


# ------------------------------------------------------------------ read_player

@pytest.mark.parametrize("name, x, y, yaw", [
    ("s4_after_play1.nrgs", 2999.13, 3905.72, -103.0),
    ("s6_after_m2_edit.nrgs", 1905.70, 2955.28, -18.3),
])
def test_read_player(name, x, y, yaw):
    sf = SaveFile.load(fixture(name))
    p = read_player(WorldChunk.parse(sf.read(M1)))
    assert p is not None
    assert p.x / 100 == pytest.approx(x, abs=0.01)
    assert p.y / 100 == pytest.approx(y, abs=0.01)
    assert p.yaw_deg == pytest.approx(yaw, abs=0.05)
    assert -180 < p.yaw_deg <= 180


def test_read_player_missing_or_bad_header():
    w = WorldChunk.parse(SaveFile.load(fixture("s6_after_m2_edit.nrgs")).read(M1))
    sec = w.get(PLAYER)
    good = sec.data
    sec.data = b"\x02" + good[1:]                 # unexpected header
    assert read_player(w) is None
    sec.data = b""                                # empty section
    assert read_player(w) is None
    sec.data = good[:60]                          # truncated
    assert read_player(w) is None
    w.sections = [s for s in w.sections if s.hash != PLAYER]
    assert read_player(w) is None


def test_yaw_normalised():
    w = WorldChunk.parse(SaveFile.load(fixture("s6_after_m2_edit.nrgs")).read(M1))
    sec = w.get(PLAYER)
    for deg, want in ((190.0, -170.0), (-190.0, 170.0), (180.0, 180.0), (0.0, 0.0), (90.0, 90.0)):
        half = math.radians(deg) / 2
        data = bytearray(sec.data)
        struct.pack_into("<4d", data, 15, 0.0, 0.0, math.sin(half), math.cos(half))
        sec.data = bytes(data)
        assert read_player(w).yaw_deg == pytest.approx(want, abs=1e-6)


# ------------------------------------------------------------------ MapEditor.set_stats

def test_set_stats_values_and_isolation():
    e = _editor()
    h = _herd(e)
    ids = h.members[:3]
    before = {a.id: a for a in e.pop.animals}
    assert e.set_stats(ids, fitness=0.95, age=2 if before[ids[0]].flag == 0 else 7) == 3
    for a in e.pop.animals:
        old = before[a.id]
        if a.id in ids:
            assert a.quality == pytest.approx(0.95, abs=1e-6)
            assert a.transform == old.transform and a.seed == old.seed and a.flag == old.flag
        else:
            assert a == old


def test_set_stats_stores_exact_value_as_f32():
    e = _editor()
    i = _herd(e).members[0]
    e.set_stats([i], fitness=0.123456)
    again = Population.parse(e.pop.to_bytes())
    assert again.animal(i).quality == pytest.approx(0.123456, abs=1e-7)
    assert again.animal(i).quality == struct.unpack("<f", struct.pack("<f", 0.123456))[0]


@pytest.mark.parametrize("kwargs, msg", [
    ({"fitness": 0.0}, "between 0.01 and 1.00"),
    ({"fitness": 1.01}, "between 0.01 and 1.00"),
    ({"fitness": float("nan")}, "between 0.01 and 1.00"),
    ({"fitness": True}, "between 0.01 and 1.00"),
    ({"fitness": "0.5"}, "between 0.01 and 1.00"),
    ({"age": -1}, "between 0 and 60"),
    ({"age": 61}, "between 0 and 60"),
    ({"age": 3.5}, "between 0 and 60"),
    ({}, "fitness and/or an age"),
])
def test_set_stats_validation_is_atomic(kwargs, msg):
    e = _editor()
    ids = _herd(e).members[:2]
    before = e.pop.to_bytes()
    with pytest.raises(ValueError, match=msg):
        e.set_stats(ids, **kwargs)
    assert e.pop.to_bytes() == before


def test_set_stats_unknown_empty_and_juvenile_age():
    e = _editor()
    h = _herd(e)
    kid = next(m for m in h.members if e.pop.animal(m).flag == 0)
    adult = h.members[0]
    before = e.pop.to_bytes()
    with pytest.raises(ValueError, match="unknown animal ids"):
        e.set_stats([adult, 99999999], fitness=0.5)
    with pytest.raises(ValueError, match="no animal ids"):
        e.set_stats([], fitness=0.5)
    with pytest.raises(ValueError, match="juvenile cannot be older than 3"):
        e.set_stats([adult, kid], fitness=0.5, age=4)
    assert e.pop.to_bytes() == before
    e.set_stats([adult, kid], age=3)
    assert e.pop.animal(kid).age == 3


def test_set_fitness_value_and_range():
    e = _editor()
    h = _herd(e)
    assert e.set_fitness(h, value=0.7) == len(h.members)
    assert all(e.pop.animal(m).quality == pytest.approx(0.7, abs=1e-6) for m in h.members)
    assert e.set_fitness(h, low=0.2, high=0.4) == len(h.members)
    vals = [e.pop.animal(m).quality for m in h.members]
    assert all(0.2 - 1e-6 <= v <= 0.4 + 1e-6 for v in vals) and len(set(vals)) > 1
    sub = h.members[:2]
    e.set_fitness(h, value=0.33, ids=sub)
    assert [e.pop.animal(m).quality for m in sub] == [pytest.approx(0.33, abs=1e-6)] * 2
    assert e.pop.animal(h.members[2]).quality != pytest.approx(0.33, abs=1e-6)


@pytest.mark.parametrize("kwargs, msg", [
    ({}, "give a value, or both"),
    ({"low": 0.3}, "give a value, or both"),
    ({"value": 0.5, "low": 0.1, "high": 0.2}, "not both"),
    ({"low": 0.9, "high": 0.2}, "must not exceed"),
    ({"low": 0.0, "high": 0.5}, "between 0.01 and 1.00"),
    ({"value": 2}, "between 0.01 and 1.00"),
    ({"value": 0.5, "ids": [1]}, "not members of herd"),
])
def test_set_fitness_validation(kwargs, msg):
    e = _editor()
    h = _herd(e)
    before = e.pop.to_bytes()
    with pytest.raises(ValueError, match=msg):
        e.set_fitness(h, **kwargs)
    assert e.pop.to_bytes() == before


def test_roundtrip_only_edited_floats_change():
    e = _editor()
    h = _herd(e)
    raw_before = e.pop.to_bytes()
    pop0 = Population.parse(raw_before)
    kid = next(m for m in h.members if e.pop.animal(m).flag == 0)
    e.set_fitness(h, value=0.95)
    e.set_stats([kid], age=1)
    e.commit()
    raw_after = e.world.get(POPULATION).data
    # reparse from the written save
    e2 = MapEditor(SaveFile.load(e.save.to_bytes()), M1)
    for m in h.members:
        assert e2.pop.animal(m).quality == pytest.approx(0.95, abs=1e-6)
    assert e2.pop.animal(kid).age == 1
    assert e2.pop.validate() == []
    # byte-level: sizes equal, and every differing byte lies in a q (4) or age (4) field
    assert len(raw_after) == len(raw_before)
    diff = [i for i in range(len(raw_before)) if raw_before[i] != raw_after[i]]
    # locate the animal array by finding the first animal's record
    first = pop0.animals[0].to_bytes()
    base = raw_before.index(first)
    assert raw_after[:base] == raw_before[:base]
    ok = set()
    for i, a in enumerate(pop0.animals):
        off = base + i * ANIMAL_SIZE
        assert raw_before[off:off + ANIMAL_SIZE] == a.to_bytes()
        ok.update(range(off + 84, off + 88))       # f32 quality (after 80 + 4 id)
        ok.update(range(off + 88, off + 92))       # i32 age
    assert diff and set(diff) <= ok


# ------------------------------------------------------------------ session

@pytest.fixture
def sess():
    return EditSession(fixture("s2_pre_edit.nrgs"), seed=5)


def test_session_set_stats_label_undo_redo(sess):
    h = _herd(sess.editor(M1))
    adult = h.members[0]
    old = sess.editor(M1).pop.animal(adult).age
    base = sess.editor(M1).pop.to_bytes()
    res = sess.set_stats(M1, 0, [adult], age=old + 1 if old < 59 else 5)
    assert res["change"]["label"] == f"Age of #{adult} → {old + 1 if old < 59 else 5}"
    assert res["herd"] == h.index and sess.revision == 1 and sess.dirty
    after = sess.editor(M1).pop.to_bytes()
    assert after != base
    sess.undo(1)
    assert sess.editor(M1).pop.to_bytes() == base
    sess.redo(2)
    assert sess.editor(M1).pop.to_bytes() == after
    # the SaveFile carries it
    assert MapEditor(SaveFile.load(sess.save_bytes()), M1).pop.to_bytes() == after


def test_session_set_herd_fitness_labels(sess):
    h = _herd(sess.editor(M1))
    n = len(h.members)
    res = sess.set_herd_fitness(M1, 0, h.index, value=0.95)
    assert res["change"]["label"] == f"Set fitness 0.95 on {n} Wood Bison"
    assert res["change"]["counts"]["edited"] == n
    res = sess.set_herd_fitness(M1, 1, h.index, low=0.3, high=0.6)
    assert res["change"]["label"] == f"Set fitness 0.30-0.60 on {n} Wood Bison"
    ids = h.members[:2]
    res = sess.set_herd_fitness(M1, 2, h.index, value=0.5, ids=ids)
    assert res["change"]["label"] == "Set fitness 0.50 on 2 Wood Bison"
    res = sess.set_stats(M1, 3, h.members[:3], fitness=0.4)
    assert res["change"]["label"] == "Set fitness 0.40 on 3 Wood Bison"


def test_session_errors_and_guards(sess):
    h = _herd(sess.editor(M1))
    with pytest.raises(ValueError, match="between 0.01 and 1.00"):
        sess.set_herd_fitness(M1, 0, h.index, value=1.5)
    with pytest.raises(ValueError, match="between 0.01 and 1.00"):
        sess.set_stats(M1, 0, [h.members[0]], fitness="x")
    with pytest.raises(ValueError, match="Pick at least one"):
        sess.set_stats(M1, 0, [], fitness=0.5)
    with pytest.raises(ValueError, match="Unknown animal ids"):
        sess.set_stats(M1, 0, [123456789], fitness=0.5)
    with pytest.raises(ValueError, match="does not exist"):
        sess.set_herd_fitness(M1, 0, 10**6, value=0.5)
    assert sess.revision == 0 and not sess.dirty
    sess.set_stats(M1, 0, [h.members[0]], fitness=0.5)
    with pytest.raises(StaleRevision):
        sess.set_stats(M1, 0, [h.members[0]], fitness=0.6)
    with pytest.raises(StaleRevision):
        sess.set_herd_fitness(M1, 0, h.index, value=0.6)
    sess.read_only, sess.read_only_reason = True, "test"
    with pytest.raises(ValueError, match="read-only"):
        sess.set_stats(M1, 1, [h.members[0]], fitness=0.6)
    with pytest.raises(ValueError, match="read-only"):
        sess.set_herd_fitness(M1, 1, h.index, value=0.6)


# ------------------------------------------------------------------ API shapes

@pytest.fixture
def api():
    a = EditorApi()
    a.open_save(str(fixture("s6_after_m2_edit.nrgs")))
    return a


def test_api_get_player(api):
    p = api.get_player(M1)
    assert set(p) == {"x_m", "y_m", "z_m", "yaw_deg", "img"}
    assert p["x_m"] == pytest.approx(1905.70, abs=0.01)
    assert p["y_m"] == pytest.approx(2955.28, abs=0.01)
    assert p["yaw_deg"] == pytest.approx(-18.3, abs=0.1)
    cal = api._calibrations()[M1]
    px, py = cal.world_to_image(p["x_m"] * 100, p["y_m"] * 100)
    assert p["img"] == [pytest.approx(px, abs=0.2), pytest.approx(py, abs=0.2)]


def test_api_get_player_uncalibrated_and_no_session():
    with pytest.raises(RuntimeError):
        EditorApi().get_player(M1)
    a = EditorApi()
    a.open_save(str(fixture("s6_after_m2_edit.nrgs")))
    hub = a.get_player("Game_0/World_0/Hub")
    assert hub is None or hub["img"] is None


def test_api_fitness_fields_and_mean(api):
    m = api.get_map(M1)
    assert all(0 < h["mean_fitness"] <= 1 for h in m["herds"])
    herd = max(m["herds"], key=lambda h: h["size"])
    d = api.get_herd(M1, herd["index"])
    assert all(x["fitness"] == x["quality"] for x in d["members"])
    mean = sum(x["fitness"] for x in d["members"]) / len(d["members"])
    assert d["mean_fitness"] == pytest.approx(mean, abs=1e-3)
    assert herd["mean_fitness"] == pytest.approx(mean, abs=1e-3)


def test_api_set_stats_and_herd_fitness_shapes(api):
    m = api.get_map(M1)
    herd = max(m["herds"], key=lambda h: h["size"])
    d = api.get_herd(M1, herd["index"])
    res = api.set_herd_fitness(M1, 0, herd["index"], value=0.95)
    assert set(res) >= {"rev", "map", "herd", "change"} and res["rev"] == 1
    assert all(x["fitness"] == pytest.approx(0.95, abs=1e-6) for x in res["herd"]["members"])
    assert res["herd"]["mean_fitness"] == pytest.approx(0.95, abs=1e-3)
    mh = next(h for h in res["map"]["herds"] if h["index"] == res["herd"]["index"])
    assert mh["mean_fitness"] == pytest.approx(0.95, abs=1e-3)
    mid = d["members"][1]["id"]
    res = api.set_stats(M1, 1, [mid], fitness=0.11)
    got = next(x for x in res["herd"]["members"] if x["id"] == mid)
    assert got["fitness"] == pytest.approx(0.11, abs=1e-6)
    assert api.get_state()["can_undo"]
    res = api.undo(2)
    res = api.undo(res["rev"])
    assert api.get_herd(M1, herd["index"])["members"] == d["members"]


def test_api_save_roundtrip_all_members(tmp_path):
    from woh2editor import safety
    src = tmp_path / "SaveGames" / "Account_1" / "SaveData.nrgs"
    src.parent.mkdir(parents=True)
    shutil.copyfile(fixture("s6_after_m2_edit.nrgs"), src)
    a = EditorApi()
    a.open_save(str(src))
    herd = max(a.get_map(M1)["herds"], key=lambda h: h["size"])
    a.set_herd_fitness(M1, 0, herd["index"], value=0.95)
    orig = safety.game_running
    safety.game_running = lambda: False
    try:
        a.save(1)
    finally:
        safety.game_running = orig
    b = EditorApi()
    b.open_save(str(src))
    d = b.get_herd(M1, herd["index"])
    assert all(x["fitness"] == pytest.approx(0.95, abs=1e-6) for x in d["members"])
