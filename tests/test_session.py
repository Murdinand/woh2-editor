import pytest
from conftest import fixture

from woh2editor.session import EditSession, StaleRevision
from woh2save.container import SaveFile
from woh2save.edits import MapEditor

M1 = "Game_0/World_0/Map01"
BISON = "BisonBisonAthabascae"


@pytest.fixture
def sess():
    return EditSession(fixture("s2_pre_edit.nrgs"), seed=7)


def state(s, chunk=M1):
    ed = s.editor(chunk)
    return ed.pop.to_bytes(), ed.world.next_animal_id


def herd_of(s, species=BISON, kind="mixed", min_size=3):
    ed = s.editor(M1)
    for h in ed.herds_of_species(species):
        if ed.herd_type(h) == kind and len(h.members) >= min_size:
            return h
    raise AssertionError("no herd")


def test_open_and_state(sess):
    assert sess.revision == 0 and not sess.dirty and not sess.can_undo and not sess.can_redo
    assert M1 in sess.chunks and sess.changes() == []
    assert sess.save_bytes() == fixture("s2_pre_edit.nrgs").read_bytes()


def test_stale_revision(sess):
    h = herd_of(sess)
    sess.quick_add(M1, 0, h.index, 1, 0, 0)
    with pytest.raises(StaleRevision, match="map changed, refresh"):
        sess.quick_add(M1, 0, h.index, 1, 0, 0)
    for call in (lambda: sess.heal(M1, 0, "map"), lambda: sess.undo(0), lambda: sess.redo(0),
                 lambda: sess.discard_all(0), lambda: sess.remove_animals(M1, 0, [1]),
                 lambda: sess.move_herd(M1, 0, h.index, 1, 1),
                 lambda: sess.set_leader(M1, 0, h.index, h.members[1]),
                 lambda: sess.grow_species(M1, 0, BISON, "by_count", 3)):
        with pytest.raises(StaleRevision):
            call()


def test_add_label_counts_and_bytes(sess):
    h = herd_of(sess)
    before_n = len(h.members)
    res = sess.add_animals(M1, 0, h.index, [{"sex": "F"}, {"sex": "M", "adult": False}])
    assert res["change"]["label"] == f"+2 Wood Bison to herd #{h.index}"
    assert res["change"]["counts"] == {"added": 2, "removed": 0, "healed": 0, "moved": 0}
    assert res["herd"] == h.index and sess.revision == 1 and sess.dirty
    assert len(sess.editor(M1).pop.herds[h.index].members) == before_n + 2
    # the SaveFile carries the edit: reload the full bytes
    again = MapEditor(SaveFile.load(sess.save_bytes()), M1)
    assert again.pop.to_bytes() == state(sess)[0]
    assert again.world.next_animal_id == state(sess)[1]
    assert SaveFile.load(sess.save_bytes()).verify() == []


def test_quick_add_split(sess):
    h = herd_of(sess)
    res = sess.quick_add(M1, 0, h.index, 2, 1, 3)
    assert res["change"]["counts"]["added"] == 6
    ed = sess.editor(M1)
    new = ed.pop.herds[h.index].members[-3:]       # juveniles are appended last
    assert [ed.pop.sex(ed.pop.animal(i)) for i in new] == ["F", "M", "F"]
    assert all(ed.pop.animal(i).flag == 0 for i in new)
    with pytest.raises(ValueError, match="at least one animal"):
        sess.quick_add(M1, 1, h.index, 0, 0, 0)
    with pytest.raises(ValueError, match="females"):
        sess.quick_add(M1, 1, h.index, -1, 0, 0)


def test_undo_redo_exact(sess):
    h = herd_of(sess)
    s0 = state(sess)
    sess.quick_add(M1, 0, h.index, 2, 0, 1)
    s1 = state(sess)
    sess.heal(M1, 1, "map")
    s2 = state(sess)
    assert s0 != s1 and s1 != s2
    sess.undo(2)
    assert state(sess) == s1 and sess.can_redo and sess.dirty
    sess.undo(3)
    assert state(sess) == s0 and not sess.dirty and not sess.can_undo
    sess.redo(4)
    assert state(sess) == s1
    sess.redo(5)
    assert state(sess) == s2 and sess.dirty
    assert sess.revision == 6
    with pytest.raises(ValueError, match="Nothing to redo"):
        sess.redo(6)
    sess.undo(6)
    sess.undo(7)
    with pytest.raises(ValueError, match="Nothing to undo"):
        sess.undo(8)


def test_redo_cleared_by_new_batch(sess):
    h = herd_of(sess)
    sess.quick_add(M1, 0, h.index, 1, 0, 0)
    sess.undo(1)
    assert sess.can_redo
    sess.quick_add(M1, 2, h.index, 0, 1, 0)
    assert not sess.can_redo
    assert len(sess.changes()) == 1 and sess.changes()[0]["label"].startswith("+1 ")
    with pytest.raises(ValueError, match="Nothing to redo"):
        sess.redo(sess.revision)


def test_change_list_flags(sess):
    h = herd_of(sess)
    sess.quick_add(M1, 0, h.index, 1, 0, 0)
    sess.quick_add(M1, 1, h.index, 0, 1, 0)
    sess.undo(2)
    ch = sess.changes()
    assert [c["undone"] for c in ch] == [False, True]
    assert ch[0]["id"] != ch[1]["id"] and ch[0]["chunk"] == M1


def test_heal_scopes_and_labels(sess):
    ed = sess.editor(M1)
    wounded = [h for h in ed.pop.health if h.wounded]
    assert len(wounded) >= 2
    wid = next(w.animal_id for w in wounded if ed.pop.herd_of(w.animal_id))
    herd = ed.pop.herd_of(wid)
    r = sess.heal(M1, 0, "animals", [wid])
    assert r["change"]["label"] == "Healed 1 animal"
    assert r["change"]["counts"]["healed"] == 1 and r["herd"] == herd.index
    with pytest.raises(ValueError, match="No wounded animals"):
        sess.heal(M1, 1, "animals", [wid])
    assert sess.revision == 1                       # a refused heal is not a batch
    others = [h for h in sess.editor(M1).pop.health if h.wounded]
    r = sess.heal(M1, 1, "map")
    assert r["change"]["label"] == f"Healed {len(others)} animals"
    assert not any(h.wounded for h in sess.editor(M1).pop.health)
    with pytest.raises(ValueError, match="scope"):
        sess.heal(M1, 2, "everything")


def test_heal_herd(sess):
    ed = sess.editor(M1)
    health = {h.animal_id: h for h in ed.pop.health}
    herd = next(h for h in ed.pop.herds if any(health[m].wounded for m in h.members))
    n = sum(health[m].wounded for m in herd.members)
    r = sess.heal(M1, 0, "herd", herd.index)
    assert r["change"]["label"] == f"Healed {n} animal{'s' if n != 1 else ''} in herd #{herd.index}"
    with pytest.raises(ValueError, match="does not exist"):
        sess.heal(M1, 1, "herd", 99999)


def test_remove_and_leader(sess):
    h = herd_of(sess)
    leader, second, third = h.members[:3]
    r = sess.remove_animals(M1, 0, [third])
    assert r["change"]["label"] == "Removed 1 Wood Bison"
    assert r["change"]["counts"]["removed"] == 1 and r["herd"] == h.index
    with pytest.raises(ValueError, match="leads herd"):
        sess.remove_animals(M1, 1, [leader])
    r = sess.set_leader(M1, 1, h.index, second)
    assert r["change"]["label"] == f"Made animal {second} leader of herd #{h.index}"
    assert sess.editor(M1).pop.herds[h.index].members[0] == second
    with pytest.raises(ValueError, match="already leads"):
        sess.set_leader(M1, 2, h.index, second)
    with pytest.raises(ValueError, match="not a member"):
        sess.set_leader(M1, 2, h.index, 1)
    sess.remove_animals(M1, 2, [leader])             # old leader is a plain member now
    with pytest.raises(ValueError, match="Unknown animal"):
        sess.remove_animals(M1, 3, [-5])


def test_remove_whole_herd_returns_no_herd(sess):
    ed = sess.editor(M1)
    h = next(h for h in ed.pop.herds if len(h.members) == 1)
    n_before = len([x for x in ed.pop.herds if x.members])
    r = sess.remove_animals(M1, 0, list(h.members))
    assert r["herd"] is None
    assert len([x for x in sess.editor(M1).pop.herds if x.members]) == n_before - 1


def test_move_herd(sess):
    h = herd_of(sess)
    x0 = h.transform.location[0]
    r = sess.move_herd(M1, 0, h.index, 3, 4)
    assert r["change"]["label"] == f"Moved herd #{h.index} by 5 m"
    assert r["change"]["counts"]["moved"] == len(h.members)
    h2 = sess.editor(M1).pop.herds[h.index]
    assert h2.transform.location[0] == pytest.approx(x0 + 300)
    with pytest.raises(ValueError, match="0 m"):
        sess.move_herd(M1, 1, h.index, 0, 0)
    with pytest.raises(ValueError, match="numbers"):
        sess.move_herd(M1, 1, h.index, "a", 0)


def test_friendly_errors(sess):
    ed = sess.editor(M1)
    h = herd_of(sess)
    wolf = next(a for a in ed.pop.animals if ed.pop.species_name(a) == "CanisLupusOccidentalis")
    sex = ed.pop.sex(wolf)
    with pytest.raises(ValueError) as e:
        sess.add_animals(M1, 0, h.index, [{"sex": sex, "template_id": wolf.id}])
    assert str(e.value) == f"Herd #{h.index} is Wood Bison; cannot add Northwestern Wolf"
    bad = [({"sex": "X"}, "Sex must be F or M"), ({"sex": "F", "age": -1}, "Age"),
           ({"sex": "F", "x_m": 1}, "both x_m and y_m"), ("nope", "must be an object"),
           ({"sex": "F", "template_id": -3}, "does not exist"),
           ({"sex": "F", "adult": "yes"}, "true or false")]
    for spec, msg in bad:
        with pytest.raises(ValueError, match=msg):
            sess.add_animals(M1, 0, h.index, [spec])
    with pytest.raises(ValueError, match="Nothing to add"):
        sess.add_animals(M1, 0, h.index, [])
    with pytest.raises(ValueError, match="does not exist"):
        sess.add_animals(M1, 0, 99999, [{"sex": "F"}])
    assert sess.revision == 0 and not sess.dirty


def test_add_with_position_and_age(sess):
    h = herd_of(sess)
    z = h.transform.location[2]
    r = sess.add_animals(M1, 0, h.index, [{"sex": "F", "age": 9, "x_m": 10, "y_m": 20}])
    ed = sess.editor(M1)
    new = ed.pop.animal(ed.world.next_animal_id - 1)
    assert new.age == 9 and new.transform.location == pytest.approx((1000.0, 2000.0, z))
    assert r["change"]["counts"]["added"] == 1


def test_read_only_blocks_everything(sess):
    sess.read_only, sess.read_only_reason = True, "unknown fingerprint"
    h = herd_of(sess)
    calls = [lambda: sess.heal(M1, 0, "map"),
             lambda: sess.add_animals(M1, 0, h.index, [{"sex": "F"}]),
             lambda: sess.quick_add(M1, 0, h.index, 1, 0, 0),
             lambda: sess.remove_animals(M1, 0, [h.members[1]]),
             lambda: sess.set_leader(M1, 0, h.index, h.members[1]),
             lambda: sess.move_herd(M1, 0, h.index, 1, 1),
             lambda: sess.grow_species(M1, 0, BISON, "by_count", 2),
             lambda: sess.undo(0), lambda: sess.redo(0), lambda: sess.discard_all(0)]
    for c in calls:
        with pytest.raises(ValueError, match="read-only.*unknown fingerprint"):
            c()
    assert sess.revision == 0 and not sess.dirty


def test_grow_and_preview_no_state_change(sess):
    s0, rev0 = state(sess), sess.revision
    pv = sess.preview_grow(M1, BISON, "by_count", 10)
    assert state(sess) == s0 and sess.revision == rev0 and not sess.changes()
    added = sum(sum(h["add"].values()) - h["add"]["juvenile"] for h in pv["herds"])
    assert added == 10                               # F + M counts every new animal
    assert pv["after"]["total"] - pv["before"]["total"] == 10
    r = sess.grow_species(M1, 0, BISON, "by_count", 10)
    assert r["change"]["label"] == "Grew Wood Bison by 10 animals"
    after = sess.editor(M1).species_counts()[BISON]
    assert after == pv["after"]                      # preview equals the real result
    assert sess.editor(M1).world.next_animal_id > s0[1]


def test_grow_modes_and_errors(sess):
    r = sess.grow_species(M1, 0, "Wood Bison", "by_percent", 10, ["mixed"])
    assert r["change"]["label"].startswith("Grew Wood Bison by 10%")
    r = sess.grow_species(M1, 1, BISON, "to_range", [20, 25], ["mixed", "bachelor"])
    assert "to 20-25" in r["change"]["label"]
    with pytest.raises(ValueError, match="nothing was changed"):
        sess.grow_species(M1, 2, BISON, "to_range", [1, 1])
    for args, msg in [((BISON, "by_count", 0), "Count"), ((BISON, "by_percent", -1), "Percent"),
                      ((BISON, "to_range", [5, 2]), "Range"), ((BISON, "weird", 1), "mode"),
                      (("Unicorn", "by_count", 1), "no Unicorn"),
                      ((BISON, "by_count", 1, ["herdy"]), "include")]:
        with pytest.raises(ValueError, match=msg):
            sess.grow_species(M1, 2, *args)
        with pytest.raises(ValueError, match=msg):
            sess.preview_grow(M1, *args)


def test_discard_all(sess):
    h = herd_of(sess)
    sess.quick_add(M1, 0, h.index, 1, 0, 0)
    sess.heal(M1, 1, "map")
    r = sess.discard_all(2)
    assert sess.revision == 3 and not sess.dirty and sess.changes() == []
    assert r["change"]["discarded_batches"] == 2
    assert sess.save_bytes() == fixture("s2_pre_edit.nrgs").read_bytes()
    with pytest.raises(StaleRevision):
        sess.undo(2)


def test_mark_saved_keeps_history(sess):
    h = herd_of(sess)
    sess.quick_add(M1, 0, h.index, 1, 0, 0)
    sess.mark_saved(sess.save_bytes())
    assert not sess.dirty and sess.can_undo and sess.changes()[0]["saved"] is True
    sess.undo(1)
    assert sess.dirty                                # differs from the saved file now
    sess.redo(2)
    assert not sess.dirty
    sess.heal(M1, 3, "map")
    assert sess.dirty
    sess.discard_all(4)
    assert state(sess)[1] != 0 and not sess.dirty    # back to the saved (edited) bytes


def test_bison_reproduction_via_quick_add(sess):
    ed = sess.editor(M1)
    assert ed.species_counts()[BISON]["total"] == 303
    others = {k: v for k, v in ed.species_counts().items() if k != BISON}
    herds = [(h.index, ed.herd_type(h) != "bachelor" and any(
        ed.pop.sex(ed.pop.animal(m)) == "F" for m in h.members))
        for h in ed.herds_of_species(BISON)]
    assert len(herds) == 41
    for idx, mixed in herds:
        if mixed:
            sess.quick_add(M1, sess.revision, idx, 5, 1, 2)
        else:
            sess.quick_add(M1, sess.revision, idx, 0, 2, 0)
    counts = sess.editor(M1).species_counts()
    assert counts[BISON]["total"] == 523
    assert {k: v for k, v in counts.items() if k != BISON} == others
    assert sess.editor(M1).pop.validate() == []
    re = SaveFile.load(sess.save_bytes())
    assert re.verify() == [] and MapEditor(re).species_counts()[BISON]["total"] == 523
    assert len(sess.changes()) == 41
