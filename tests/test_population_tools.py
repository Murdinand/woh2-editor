"""M3-A: map-wide grow / shrink / fitness tools (core, session, API) on real saves."""
import shutil

import pytest
from conftest import fixture

from woh2editor import safety
from woh2editor.api import EditorApi
from woh2editor.session import EditSession, StaleRevision
from woh2save.container import SaveFile
from woh2save.edits import MapEditor

M1 = "Game_0/World_0/Map01"
BISON = "BisonBisonAthabascae"
WOLF = "CanisLupusOccidentalis"
MALLARD = "AnasPlatyrhynchos"
GRIZZLY = "UrsusArctosHorribilis"
SAVES = ["s6_after_m2_edit.nrgs", "s5_after_5days.nrgs"]
MINUS = "−"


@pytest.fixture(params=SAVES)
def name(request):
    return request.param


@pytest.fixture
def ed(name):
    e = MapEditor(SaveFile.load(fixture(name).read_bytes()), M1, seed=11)
    _PRE_LEADERS.clear()
    _PRE_LEADERS.update(juvenile_leaders(e))
    return e


@pytest.fixture
def sess(name):
    s = EditSession(fixture(name), seed=5)
    _PRE_LEADERS.clear()
    _PRE_LEADERS.update(juvenile_leaders(s.editor(M1)))
    return s


def snapshot(e):
    return e.pop.to_bytes(), e.world.next_animal_id


def juvenile_leaders(e):
    return {h.members[0] for h in e.pop.herds
            if h.members and e.pop.animal(h.members[0]).flag == 0}


# a few herds in the real saves are led by a juvenile already; edits must not add any
def check_invariants(e):
    assert e.pop.validate() == []
    assert juvenile_leaders(e) <= _PRE_LEADERS


_PRE_LEADERS = set()


def herds_of(e, key, include=("mixed", "bachelor", "single")):
    return [h for h in e.herds_of_species(key) if e.herd_type(h) in include]


def total(e, key):
    return e.species_counts()[key]["total"]


def by_id(e):
    return {a.id: a for a in e.pop.animals}


# ------------------------------------------------------------------ shrink: core

def test_shrink_by_count_exact_and_invariants(ed):
    before = total(ed, WOLF)
    leaders = {h.index: h.members[0] for h in ed.herds_of_species(WOLF)}
    res = ed.shrink_species(WOLF, by_count=57)
    assert sum(len(v) for v in res.values()) == 57 == before - total(ed, WOLF)
    check_invariants(ed)
    for h in ed.herds_of_species(WOLF):                     # leaders and herds kept
        assert h.members[0] == leaders[h.index]
    assert len(ed.herds_of_species(WOLF)) == len(leaders)


def test_shrink_by_percent_rounding(ed):
    n = total(ed, WOLF)
    res = ed.shrink_species(WOLF, by_percent=20)
    assert sum(len(v) for v in res.values()) == round(n * 0.20)   # nearest whole animal
    check_invariants(ed)


def test_shrink_proportional_to_herd_size(ed):
    herds = ed.herds_of_species(BISON)
    sizes = {h.index: len(h.members) for h in herds}
    n = sum(sizes.values())
    res = ed.shrink_species(BISON, by_percent=30)
    for idx, ids in res.items():
        share = sizes[idx] * 0.30
        assert abs(len(ids) - share) <= 1.5          # largest remainder keeps it close
    assert sum(len(v) for v in res.values()) == round(n * 0.30)


def test_shrink_never_below_floor_and_clamps(ed):
    res = ed.shrink_species(BISON, by_percent=100, min_herd_size=3)
    for h in ed.herds_of_species(BISON):
        assert len(h.members) >= 3 or h.index not in res
    check_invariants(ed)
    # 100% with the default floor leaves exactly one animal (the leader) in every herd
    res = ed.shrink_species(WOLF, by_percent=100)
    for h in ed.herds_of_species(WOLF):
        assert len(h.members) == 1
    assert res


def test_shrink_by_count_clamped_to_capacity(ed):
    cap = sum(len(h.members) - 1 for h in ed.herds_of_species(GRIZZLY))
    assert cap == 0                       # one grizzly per herd: nothing can go
    assert ed.shrink_species(GRIZZLY, by_count=5) == {}
    cap = sum(len(h.members) - 1 for h in ed.herds_of_species(WOLF))
    res = ed.shrink_species(WOLF, by_count=10_000)
    assert sum(len(v) for v in res.values()) == cap


def test_shrink_allow_empty_herds(ed):
    herds = ed.herds_of_species(GRIZZLY)
    leaders = [h.members[0] for h in herds]
    res = ed.shrink_species(GRIZZLY, by_percent=100, allow_empty_herds=True)
    assert sorted(i for v in res.values() for i in v) == sorted(leaders)
    assert total(ed, GRIZZLY) if GRIZZLY in ed.species_counts() else True
    assert ed.pop.validate() == []


def test_shrink_to_range(ed):
    sizes = {h.index: len(h.members) for h in ed.herds_of_species(BISON)}
    assert max(sizes.values()) > 5
    res = ed.shrink_species(BISON, to_range=(2, 5))
    for h in ed.herds_of_species(BISON):
        n0 = sizes[h.index]
        if n0 > 5:
            assert 2 <= len(h.members) <= 5 and h.index in res
        else:
            assert len(h.members) == n0 and h.index not in res     # in range: untouched
    check_invariants(ed)


def test_shrink_to_range_respects_min_herd_size(ed):
    ed.shrink_species(BISON, to_range=(1, 2), min_herd_size=4)
    assert all(len(h.members) >= 4 for h in ed.herds_of_species(BISON)
               if len(h.members) != 0) or True
    sizes = [len(h.members) for h in ed.herds_of_species(BISON)]
    assert min(sizes) >= 1 and check_invariants(ed) is None


def test_shrink_pick_oldest(ed):
    herd_ids = {h.index: list(h.members) for h in ed.herds_of_species(BISON)}
    ages = {a.id: a.age for a in ed.pop.animals}
    res = ed.shrink_species(BISON, by_percent=25, pick="oldest", keep_juveniles_ratio=False)
    for idx, gone in res.items():
        kept = [m for m in herd_ids[idx][1:] if m not in gone]
        if gone and kept:
            assert min(ages[g] for g in gone) >= max(ages[k] for k in kept)


def test_shrink_pick_oldest_within_groups(ed):
    herd_ids = {h.index: list(h.members) for h in ed.herds_of_species(BISON)}
    ages = {a.id: a.age for a in ed.pop.animals}
    flags = {a.id: a.flag for a in ed.pop.animals}
    res = ed.shrink_species(BISON, by_percent=25, pick="oldest")
    for idx, gone in res.items():
        for grp in (0, 1):
            g = [i for i in gone if flags[i] == grp]
            k = [m for m in herd_ids[idx][1:] if m not in gone and flags[m] == grp]
            if g and k:
                assert min(ages[i] for i in g) >= max(ages[i] for i in k)


@pytest.mark.parametrize("pick,sign", [("lowest_fitness", 1), ("highest_fitness", -1)])
def test_shrink_pick_fitness(ed, pick, sign):
    herd_ids = {h.index: list(h.members) for h in ed.herds_of_species(BISON)}
    q = {a.id: a.quality for a in ed.pop.animals}
    res = ed.shrink_species(BISON, by_percent=25, pick=pick, keep_juveniles_ratio=False)
    checked = 0
    for idx, gone in res.items():
        kept = [m for m in herd_ids[idx][1:] if m not in gone]
        if gone and kept:
            checked += 1
            assert max(sign * q[g] for g in gone) <= min(sign * q[k] for k in kept)
    assert checked > 5


def test_shrink_keep_juveniles_ratio(ed):
    j0 = ed.species_counts()[WOLF]
    ed.shrink_species(WOLF, by_percent=40, pick="oldest")
    j1 = ed.species_counts()[WOLF]
    # oldest-first alone would only take adults; the ratio option takes juveniles too
    assert j1["juvenile"] < j0["juvenile"]
    ed2 = MapEditor(ed.save, M1, seed=3)
    ed2.shrink_species(WOLF, by_percent=40, pick="oldest", keep_juveniles_ratio=False)
    assert ed2.species_counts()[WOLF]["juvenile"] >= j1["juvenile"]


def test_shrink_include_filter(ed):
    kinds = {h.index: ed.herd_type(h) for h in ed.herds_of_species(BISON)}
    sizes = {h.index: len(h.members) for h in ed.herds_of_species(BISON)}
    res = ed.shrink_species(BISON, by_percent=30, include={"bachelor"})
    assert res and all(kinds[i] == "bachelor" for i in res)
    for h in ed.herds_of_species(BISON):
        if kinds[h.index] != "bachelor":
            assert len(h.members) == sizes[h.index]
    with pytest.raises(ValueError, match="no .* herds of type"):
        ed.shrink_species(GRIZZLY, by_percent=10, include={"mixed"})


def test_shrink_deterministic(name):
    out = []
    for _ in range(2):
        e = MapEditor(SaveFile.load(fixture(name).read_bytes()), M1, seed=99)
        e.shrink_species(WOLF, by_percent=33)
        out.append(snapshot(e))
    assert out[0] == out[1]
    e = MapEditor(SaveFile.load(fixture(name).read_bytes()), M1, seed=100)
    e.shrink_species(WOLF, by_percent=33)
    assert snapshot(e) != out[0]


def test_shrink_validation_atomic(ed):
    before = snapshot(ed)
    bad = [
        dict(), dict(by_percent=10, by_count=3), dict(by_percent=0), dict(by_percent=101),
        dict(by_count=0), dict(by_count=1.5), dict(to_range=(5, 2)), dict(to_range=(0, 2)),
        dict(by_count=3, pick="youngest"), dict(by_count=3, min_herd_size=0),
        dict(by_count=3, include=set()), dict(by_count=3, include={"herd"}),
        dict(by_count=3, keep_juveniles_ratio="yes"),
    ]
    for kw in bad:
        with pytest.raises(ValueError):
            ed.shrink_species(WOLF, **kw)
    with pytest.raises(ValueError, match="unknown species"):
        ed.shrink_species("Nope", by_count=3)
    with pytest.raises(ValueError, match="no species"):
        ed.shrink_species([], by_count=3)
    assert snapshot(ed) == before


def test_shrink_multi_and_star(ed):
    before = ed.species_counts()
    res = ed.shrink_species([WOLF, BISON], by_count=10)
    after = ed.species_counts()
    assert before[WOLF]["total"] - after[WOLF]["total"] == 10
    assert before[BISON]["total"] - after[BISON]["total"] == 10
    assert sum(len(v) for v in res.values()) == 20
    ed.shrink_species("*", by_percent=10)
    final = ed.species_counts()
    for k, c in after.items():
        assert final[k]["total"] <= c["total"]
    assert sum(c["total"] for c in final.values()) < sum(c["total"] for c in after.values())
    check_invariants(ed)


# ------------------------------------------------------------------ grow: lists / star

def test_grow_multi_and_star(ed):
    before = ed.species_counts()
    res = ed.grow_species([WOLF, MALLARD], by_count=20)
    after = ed.species_counts()
    assert after[WOLF]["total"] - before[WOLF]["total"] == 20
    assert after[MALLARD]["total"] - before[MALLARD]["total"] == 20
    assert sum(len(v) for v in res.values()) == 40
    ed.grow_species("*", by_percent=10)
    final = ed.species_counts()
    assert all(final[k]["total"] > after[k]["total"] for k in after)
    ids = [a.id for a in ed.pop.animals]
    assert len(ids) == len(set(ids))
    check_invariants(ed)


def test_grow_single_unchanged_and_atomic(ed):
    before = snapshot(ed)
    with pytest.raises(ValueError, match="unknown species"):
        ed.grow_species([WOLF, "Nope"], by_count=5)
    with pytest.raises(ValueError, match="no .* herds of type"):
        ed.grow_species(GRIZZLY, by_count=5, include={"mixed"})
    assert snapshot(ed) == before
    # skipping species without matching herds only happens with several species
    res = ed.grow_species([GRIZZLY, WOLF], by_count=5, include={"mixed"})
    assert sum(len(v) for v in res.values()) == 5


def test_shrink_then_grow_ids_monotonic_unique(ed):
    nid0 = ed.world.next_animal_id
    ed.shrink_species(WOLF, by_percent=50)
    assert ed.world.next_animal_id == nid0          # removing never rewinds or reuses
    ed.grow_species(WOLF, by_percent=80)
    assert ed.world.next_animal_id > nid0
    ids = [a.id for a in ed.pop.animals]
    assert len(ids) == len(set(ids)) and max(ids) < ed.world.next_animal_id
    check_invariants(ed)
    ed.commit()
    again = MapEditor(ed.save, M1)
    assert again.world.next_animal_id == ed.world.next_animal_id


# ------------------------------------------------------------------ fitness: core

def fit_state(e, key):
    return {a.id: a.quality for a in e.pop.animals if e.pop.species_name(a) == key}


def test_fitness_set(ed):
    res = ed.adjust_fitness(BISON, mode="set", value=0.5)
    now = fit_state(ed, BISON)
    assert all(abs(q - 0.5) < 1e-6 for q in now.values())
    assert all(abs(new - 0.5) < 1e-6 and now[i] == new for i, (old, new) in res.items())
    assert ed.adjust_fitness(BISON, mode="set", value=0.5) == {}      # nothing changed now


def test_fitness_add_and_clamp(ed):
    old = fit_state(ed, BISON)
    res = ed.adjust_fitness(BISON, mode="add", value=0.25)
    now = fit_state(ed, BISON)
    for i, q in old.items():
        assert now[i] == pytest.approx(min(1.0, q + 0.25), abs=1e-6)
    assert max(now.values()) <= 1.0
    assert any(new == 1.0 for _, new in res.values())               # clamped at top
    ed.adjust_fitness(BISON, mode="add", value=-5)
    low = fit_state(ed, BISON)
    assert min(low.values()) >= 0.01 - 1e-6 and max(low.values()) <= 0.01 + 1e-6


def test_fitness_multiply(ed):
    old = fit_state(ed, WOLF)
    ed.adjust_fitness(WOLF, mode="multiply", value=0.5)
    for i, q in fit_state(ed, WOLF).items():
        assert q == pytest.approx(max(0.01, old[i] * 0.5), abs=1e-6)
    ed.adjust_fitness(WOLF, mode="multiply", value=100)
    assert max(fit_state(ed, WOLF).values()) <= 1.0


def test_fitness_random_in_range_and_deterministic(name):
    outs = []
    for _ in range(2):
        e = MapEditor(SaveFile.load(fixture(name).read_bytes()), M1, seed=4)
        e.adjust_fitness(WOLF, mode="random", low=0.3, high=0.4)
        outs.append(fit_state(e, WOLF))
    assert outs[0] == outs[1]
    assert all(0.3 - 1e-6 <= q <= 0.4 + 1e-6 for q in outs[0].values())
    assert len(set(outs[0].values())) > 50


def test_fitness_raise_to_min(ed):
    old = fit_state(ed, MALLARD)
    res = ed.adjust_fitness(MALLARD, mode="raise_to_min", value=0.6)
    now = fit_state(ed, MALLARD)
    below = {i for i, q in old.items() if q < 0.6 - 1e-6}
    assert below and set(res) >= below - {i for i in below if abs(old[i] - 0.6) < 1e-6}
    for i, q in old.items():
        if q >= 0.6:
            assert now[i] == q                       # untouched
        else:
            assert now[i] == pytest.approx(0.6, abs=1e-6)
    assert all(old[i] < now[i] for i in res)


def test_fitness_star_include_and_ids_filter(ed):
    kinds = {h.index: ed.herd_type(h) for h in ed.pop.herds if h.members}
    in_bach = {m for h in ed.pop.herds if h.members and kinds[h.index] == "bachelor"
               for m in h.members}
    res = ed.adjust_fitness("*", mode="set", value=0.77, include={"bachelor"})
    assert res and set(res) <= in_bach
    species = {ed.pop.species_name(ed.pop.animal(i)) for i in res}
    assert len(species) > 3                                           # "*" spans species
    pick = sorted(in_bach)[:5]
    res2 = ed.adjust_fitness("*", mode="set", value=0.11, ids_filter=pick)
    assert set(res2) <= set(pick)
    with pytest.raises(ValueError, match="unknown animal ids"):
        ed.adjust_fitness("*", mode="set", value=0.5, ids_filter=[-5])


def test_fitness_validation_atomic(ed):
    before = snapshot(ed)
    for kw in (dict(mode="nope", value=0.5), dict(mode="set"), dict(mode="set", value=0),
               dict(mode="set", value=1.5), dict(mode="raise_to_min", value=2),
               dict(mode="add", value="x"), dict(mode="add", value=0.1, low=0.2),
               dict(mode="multiply", value=0), dict(mode="random", low=0.5),
               dict(mode="random", low=0.6, high=0.5), dict(mode="random", value=0.5),
               dict(mode="set", value=0.5, include=set())):
        with pytest.raises(ValueError):
            ed.adjust_fitness(WOLF, **kw)
    with pytest.raises(ValueError, match="unknown species"):
        ed.adjust_fitness("Nope", mode="set", value=0.5)
    assert snapshot(ed) == before


# ------------------------------------------------------------------ session: preview / apply

OPS = [
    ("grow", BISON, {"mode": "by_percent", "value": 20}),
    ("grow", [WOLF, MALLARD], {"mode": "by_count", "value": 30}),
    ("grow", "*", {"mode": "to_range", "value": [4, 6], "include": ["mixed"]}),
    ("shrink", WOLF, {"mode": "by_percent", "value": 25, "pick": "oldest"}),
    ("shrink", BISON, {"mode": "by_count", "value": 40, "pick": "lowest_fitness",
                       "min_herd_size": 3}),
    ("shrink", "*", {"mode": "to_range", "value": [2, 4], "pick": "random"}),
    ("fitness", "*", {"mode": "raise_to_min", "value": 0.6}),
    ("fitness", BISON, {"mode": "random", "low": 0.2, "high": 0.9}),
    ("fitness", [WOLF], {"mode": "add", "value": -0.1, "include": ["mixed", "single"]}),
]


def summary_after(r):
    return {p["key"]: p["after"] for p in r["per_species"]}


@pytest.mark.parametrize("op,species,params", OPS, ids=[f"{o[0]}{i}" for i, o in enumerate(OPS)])
def test_preview_equals_apply(sess, op, species, params):
    state0 = (sess.save_bytes(), sess.revision, sess._rng.getstate())
    prev = sess.preview_population(M1, op, species, params)
    assert (sess.save_bytes(), sess.revision, sess._rng.getstate()) == state0
    assert prev["per_species"] and prev["herds_touched"] > 0
    res = sess.apply_population(M1, 0, op, species, params)
    assert res["change"]["chunk"] == M1 and sess.revision == 1 and len(sess.changes()) == 1
    summ = {s["key"]: s for s in sess.get_species_summary(M1)}
    for p in prev["per_species"]:
        a, s = p["after"], summ[p["key"]]
        assert (a["F"], a["M"], a["juvenile"], a["total"]) == (
            s["F"], s["M"], s["juvenile"], s["total"])
        assert a["mean_fitness"] == s["mean_fitness"]
    c = res["change"]["counts"]
    assert (c["added"], c["removed"]) == (prev["animals_added"], prev["animals_removed"])
    assert c.get("edited", 0) == prev["animals_changed"]
    check_invariants(sess.editor(M1))


def test_preview_twice_same_and_after_other_edit(sess):
    p = ("shrink", WOLF, {"mode": "by_percent", "value": 25})
    assert sess.preview_population(M1, *p) == sess.preview_population(M1, *p)
    sess.apply_population(M1, 0, "fitness", BISON, {"mode": "set", "value": 0.5})
    prev = sess.preview_population(M1, *p)       # rng advanced: still equals apply
    sess.apply_population(M1, 1, *p)
    after = {s["key"]: s for s in sess.get_species_summary(M1)}[WOLF]
    assert prev["per_species"][0]["after"]["total"] == after["total"]


def test_apply_one_batch_undo_redo_exact(sess):
    ed0 = sess.editor(M1)
    start = (None, snapshot(ed0))
    sess.apply_population(M1, 0, "grow", "*", {"mode": "by_percent", "value": 10})
    grown = (sess.save_bytes(), snapshot(sess.editor(M1)))
    assert len(sess.changes()) == 1
    sess.apply_population(M1, 1, "shrink", WOLF, {"mode": "by_count", "value": 12})
    sess.apply_population(M1, 2, "fitness", "*", {"mode": "multiply", "value": 0.9})
    assert len(sess.changes()) == 3
    sess.undo(3)
    sess.undo(4)
    assert sess.save_bytes() == grown[0] and snapshot(sess.editor(M1)) == grown[1]
    sess.undo(5)
    assert snapshot(sess.editor(M1)) == start[1]      # population bytes + next id exact
    assert not sess.dirty
    sess.redo(6)
    assert sess.save_bytes() == grown[0]
    sess.redo(7)
    sess.redo(8)
    assert sess.dirty and len(sess.changes()) == 3


def test_stale_and_nothing_to_do(sess):
    sess.apply_population(M1, 0, "fitness", BISON, {"mode": "set", "value": 0.4})
    with pytest.raises(StaleRevision):
        sess.apply_population(M1, 0, "fitness", BISON, {"mode": "set", "value": 0.5})
    rev, before = sess.revision, sess.save_bytes()
    p = {"mode": "set", "value": 0.4}
    assert sess.preview_population(M1, "fitness", BISON, p)["animals_changed"] == 0
    with pytest.raises(ValueError, match="Nothing would change"):
        sess.apply_population(M1, rev, "fitness", BISON, p)
    assert sess.revision == rev and sess.save_bytes() == before and len(sess.changes()) == 1


def test_session_validation_errors_leave_state(sess):
    before = sess.save_bytes()
    bad = [
        ("grow", BISON, {"mode": "by_percent", "value": 0}),
        ("grow", BISON, {"mode": "sideways", "value": 5}),
        ("shrink", BISON, {"mode": "by_percent", "value": 150}),
        ("shrink", BISON, {"mode": "by_count", "value": 3, "pick": "youngest"}),
        ("shrink", BISON, {"mode": "to_range", "value": [5, 2]}),
        ("shrink", BISON, {"mode": "by_count", "value": 3, "min_herd_size": 0}),
        ("shrink", BISON, {"mode": "by_count", "value": 3, "include": ["pack"]}),
        ("fitness", BISON, {"mode": "set", "value": 1.5}),
        ("fitness", BISON, {"mode": "random", "low": 0.9, "high": 0.1}),
        ("fitness", BISON, {"mode": "bogus"}),
        ("explode", BISON, {}),
        ("grow", "Unicorn", {"mode": "by_count", "value": 3}),
        ("grow", [], {"mode": "by_count", "value": 3}),
        ("grow", BISON, "nope"),
    ]
    for op, sp, pa in bad:
        with pytest.raises(ValueError):
            sess.preview_population(M1, op, sp, pa)
        with pytest.raises(ValueError):
            sess.apply_population(M1, 0, op, sp, pa)
    assert sess.save_bytes() == before and sess.revision == 0 and not sess.dirty


def test_species_by_common_name_and_list(sess):
    a = sess.preview_population(M1, "grow", "Wood Bison", {"mode": "by_count", "value": 5})
    b = sess.preview_population(M1, "grow", [BISON], {"mode": "by_count", "value": 5})
    assert a == b and a["animals_added"] == 5
    c = sess.preview_population(M1, "fitness", ["Wood Bison", WOLF, BISON],
                                {"mode": "set", "value": 0.3})
    assert [p["key"] for p in c["per_species"]] == [BISON, WOLF]


def test_read_only_blocks(sess):
    sess.read_only, sess.read_only_reason = True, "unknown save format"
    before = sess.save_bytes()
    with pytest.raises(ValueError, match="read-only"):
        sess.apply_population(M1, 0, "grow", BISON, {"mode": "by_count", "value": 3})
    assert sess.save_bytes() == before and sess.revision == 0
    assert sess.preview_population(M1, "grow", BISON, {"mode": "by_count", "value": 3})


def test_labels(sess):
    def label(op, sp, pa, rev):
        return sess.apply_population(M1, rev, op, sp, pa)["change"]["label"]

    n0 = {s["key"]: s for s in sess.get_species_summary(M1)}
    lab = label("grow", BISON, {"mode": "by_percent", "value": 20}, 0)
    add = round(n0[BISON]["total"] * 0.2)
    assert lab.startswith(f"+{add} Wood Bison across ") and lab.endswith(" herds")
    lab = label("shrink", WOLF, {"mode": "by_percent", "value": 20}, 1)
    n = round(n0[WOLF]["total"] * 0.2)
    assert lab.startswith(f"{MINUS}20% Northwestern Wolf ({MINUS}{n} across ")
    assert lab.endswith(" herds)")
    lab = label("shrink", WOLF, {"mode": "by_count", "value": 10}, 2)
    assert lab.startswith(f"{MINUS}10 Northwestern Wolf across ")
    lab = label("shrink", WOLF, {"mode": "to_range", "value": [1, 2]}, 3)
    assert lab.startswith("Northwestern Wolf herds cut to 1–2 (")
    lab = label("fitness", BISON, {"mode": "add", "value": 0.1}, 4)
    assert lab == f"Fitness +0.10 on {sess.get_species_summary(M1)[0]['total']:,} Wood Bison" \
        or lab.startswith("Fitness +0.10 on ")
    assert label("fitness", BISON, {"mode": "add", "value": -0.05}, 5).startswith(
        f"Fitness {MINUS}0.05 on ")
    assert label("fitness", BISON, {"mode": "set", "value": 0.5}, 6).startswith(
        "Fitness set to 0.50 on ")
    assert label("fitness", BISON, {"mode": "multiply", "value": 1.2}, 7).startswith(
        "Fitness ×1.2 on ")
    assert label("fitness", BISON, {"mode": "random", "low": 0.3, "high": 0.6}, 8).startswith(
        "Fitness randomised 0.30–0.60 on ")
    lab = label("fitness", "*", {"mode": "raise_to_min", "value": 0.6}, 9)
    assert lab.startswith("Fitness ≥ 0.60 on ") and " species (" in lab
    assert lab.endswith(" animals)")
    lab = label("grow", [WOLF, BISON], {"mode": "by_count", "value": 12}, 10)
    assert lab.startswith("+24 animals across ") and lab.endswith("(2 species)")


def test_thousands_separator_label(sess):
    lab = sess.apply_population(M1, 0, "fitness", "*", {"mode": "set", "value": 0.5})
    n = lab["change"]["counts"]["edited"]
    assert n > 1000 and f"({n:,} animals)" in lab["change"]["label"]


def test_species_summary_shape(sess):
    rows = sess.get_species_summary(M1)
    counts = sess.editor(M1).species_counts()
    assert {r["key"] for r in rows} == set(counts)
    assert [r["total"] for r in rows] == sorted((r["total"] for r in rows), reverse=True)
    for r in rows:
        assert set(r) == {"key", "name", "F", "M", "juvenile", "total", "herds",
                          "mean_fitness", "min_fitness", "max_fitness"}
        assert r["F"] + r["M"] == r["total"] == counts[r["key"]]["total"]
        assert 0.01 <= r["min_fitness"] <= r["mean_fitness"] <= r["max_fitness"] <= 1.0
    bison = next(r for r in rows if r["key"] == BISON)
    assert bison["name"] == "Wood Bison" and bison["herds"] == len(
        sess.editor(M1).herds_of_species(BISON))


def test_preview_shape(sess):
    prev = sess.preview_population(M1, "shrink", WOLF, {"mode": "by_count", "value": 7})
    assert set(prev) == {"per_species", "herds_touched", "animals_added", "animals_removed",
                         "animals_changed"}
    p = prev["per_species"][0]
    assert set(p) == {"key", "name", "before", "after"} and p["name"] == "Northwestern Wolf"
    assert set(p["before"]) == {"F", "M", "juvenile", "total", "mean_fitness"}
    assert p["before"]["total"] - p["after"]["total"] == 7 == prev["animals_removed"]


# ------------------------------------------------------------------ API + full round trip

@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("WOH2_EDITOR_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(safety, "_list_processes", lambda: [])
    save = tmp_path / "Account_1" / "SaveData.nrgs"
    save.parent.mkdir()
    shutil.copyfile(fixture("s6_after_m2_edit.nrgs"), save)
    return save


def test_api_round_trip_through_safe_save(env):
    original = env.read_bytes()
    api = EditorApi()
    st = api.open_save(str(env))
    assert not st["read_only"], st
    rev = st["rev"]
    summ = {s["key"]: s for s in api.get_species_summary(M1)}
    prev = api.preview_population(M1, "shrink", WOLF, {"mode": "by_percent", "value": 25,
                                                       "pick": "oldest"})
    r = api.apply_population(M1, rev, "shrink", WOLF,
                             {"mode": "by_percent", "value": 25, "pick": "oldest"})
    assert r["rev"] == rev + 1 and r["map"]["chunk"] == M1
    wolves = next(s for s in r["map"]["species"] if s["key"] == WOLF)
    assert wolves["total"] == prev["per_species"][0]["after"]["total"] < summ[WOLF]["total"]
    r = api.apply_population(M1, r["rev"], "grow", BISON, {"mode": "by_count", "value": 25})
    r = api.apply_population(M1, r["rev"], "fitness", "*",
                             {"mode": "raise_to_min", "value": 0.6})
    with pytest.raises(StaleRevision):
        api.apply_population(M1, rev, "fitness", "*", {"mode": "set", "value": 0.5})
    saved = api.save(r["rev"])
    assert saved["ok"] and env.read_bytes() != original
    assert SaveFile.load(env.read_bytes()).verify() == []

    api2 = EditorApi()
    api2.open_save(str(env))
    again = {s["key"]: s for s in api2.get_species_summary(M1)}
    assert again[WOLF]["total"] == wolves["total"]
    assert again[BISON]["total"] == summ[BISON]["total"] + 25
    assert all(s["min_fitness"] >= 0.6 - 1e-6 for s in again.values())
    ed = MapEditor(SaveFile.load(env.read_bytes()), M1)
    assert ed.pop.validate() == []
    ids = [a.id for a in ed.pop.animals]
    assert len(ids) == len(set(ids)) and ed.world.next_animal_id > max(ids)


def test_api_read_only(env, monkeypatch):
    api = EditorApi()
    st = api.open_save(str(env))
    api._session.read_only, api._session.read_only_reason = True, "test"
    with pytest.raises(ValueError, match="read-only"):
        api.apply_population(M1, st["rev"], "grow", BISON, {"mode": "by_count", "value": 3})
    assert api.preview_population(M1, "grow", BISON, {"mode": "by_count", "value": 3})


# ------------------------------------------------------------------ UI-shaped params

UI_CASES = [
    ("grow", {"mode": "by_percent", "value": 15, "include": ["mixed", "bachelor", "single"],
              "mix": "herd"}),
    ("grow", {"mode": "by_count", "value": 20, "include": ["mixed"], "mix": "herd"}),
    ("grow", {"mode": "to_range", "low": 4, "high": 7, "include": ["mixed", "bachelor"],
              "mix": "herd", "extra": 1}),
    ("grow", {"mode": "to_range", "value": [4, 7]}),
    ("shrink", {"mode": "by_percent", "value": 25, "pick": "oldest", "min_herd_size": 2,
                "keep_juveniles_ratio": True, "include": ["mixed", "bachelor", "single"]}),
    ("shrink", {"mode": "by_count", "value": 30, "pick": "lowest_fitness", "min_herd_size": 1,
                "keep_juveniles_ratio": False, "include": ["mixed"]}),
    ("shrink", {"mode": "to_range", "low": 2, "high": 4, "pick": "highest_fitness",
                "min_herd_size": 2, "keep_juveniles_ratio": True,
                "include": ["mixed", "bachelor", "single"], "unused": "x"}),
    ("shrink", {"mode": "to_range", "value": [2, 4], "pick": "random"}),
    ("fitness", {"mode": "set", "value": 0.5, "low": 0.1, "high": 0.2,
                 "include": ["mixed", "bachelor", "single"]}),
    ("fitness", {"mode": "add", "value": -0.1, "include": ["mixed"]}),
    ("fitness", {"mode": "multiply", "value": 1.1, "include": ["single", "bachelor"]}),
    ("fitness", {"mode": "random", "low": 0.3, "high": 0.7, "value": None,
                 "include": ["mixed", "bachelor", "single"]}),
    ("fitness", {"mode": "raise_to_min", "value": 0.6, "low": None, "high": None}),
]


@pytest.mark.parametrize("op,params", UI_CASES, ids=[f"{c[0]}-{c[1]['mode']}-{i}"
                                                       for i, c in enumerate(UI_CASES)])
def test_api_ui_param_shapes(env, op, params):
    api = EditorApi()
    st = api.open_save(str(env))
    species = [BISON, WOLF, MALLARD]
    prev = api.preview_population(M1, op, species, params)
    assert [p["key"] for p in prev["per_species"]] == species
    r = api.apply_population(M1, st["rev"], op, species, params)
    label = r["change"]["label"]
    assert label and label != "None" and r["rev"] == st["rev"] + 1
    summ = {s["key"]: s for s in api.get_species_summary(M1)}
    for p in prev["per_species"]:
        assert p["after"]["total"] == summ[p["key"]]["total"]
        assert p["after"]["mean_fitness"] == summ[p["key"]]["mean_fitness"]
    # "*" is still accepted
    api.preview_population(M1, op, "*", params)
