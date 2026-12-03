import time

import pytest
from conftest import SAVE_FILES, fixture

from woh2editor.api import EditorApi
from woh2save.container import SaveFile
from woh2save.edits import MapEditor

M1 = "Game_0/World_0/Map01"


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    monkeypatch.setenv("WOH2_EDITOR_HOME", str(tmp_path))


@pytest.fixture
def api():
    a = EditorApi()
    a.open_save(str(fixture("s5_after_5days.nrgs")))
    return a


def test_open_save_every_fixture():
    if not SAVE_FILES:
        pytest.skip("no fixtures")
    for p in SAVE_FILES:
        r = EditorApi().open_save(str(p))
        assert [m["chunk"] for m in r["maps"]] == [
            "Game_0/World_0/Map01", "Game_0/World_0/Map02", "Game_0/World_0/Hub"]
        m1 = r["maps"][0]
        assert m1["display_name"] == "New Laurentia" and m1["calibrated"]
        assert m1["animals"] == len(MapEditor(SaveFile.load(p), M1).pop.animals)
        assert not r["maps"][1]["calibrated"]


def test_get_map_agrees_with_population(api):
    m = api.get_map(M1)
    ed = MapEditor(SaveFile.load(fixture("s5_after_5days.nrgs")), M1)
    counts = ed.species_counts()
    assert {s["key"] for s in m["species"]} == set(counts)
    for s in m["species"]:
        c = counts[s["key"]]
        assert (s["F"], s["M"], s["juvenile"], s["total"]) == (
            c["F"], c["M"], c["juvenile"], c["total"])
        assert s["herds"] == len(ed.herds_of_species(s["key"]))
    assert sum(s["total"] for s in m["species"]) == len(ed.pop.animals)
    assert len(m["herds"]) == len([h for h in ed.pop.herds if h.members])
    assert sum(h["size"] for h in m["herds"]) == len(ed.pop.animals)
    assert m["has_image"] in (True, False) and m["image_size"] == [2345, 1757]
    assert m["calibration"] == {"cm_per_px": 577.5, "origin_px": [932, 876]}
    for h in m["herds"]:
        assert h["F"] + h["M"] == h["size"] and h["type"] in ("single", "bachelor", "mixed")
        assert len(h["img"]) == 2
        assert h["img"][0] == pytest.approx(h["x_m"] * 100 / 577.5 + 932, abs=0.1)
        assert h["img"][1] == pytest.approx(h["y_m"] * 100 / 577.5 + 876, abs=0.1)
    assert m["species"][0]["name"] == "Woods Bison"


def test_uncalibrated_map(api):
    m = api.get_map("Game_0/World_0/Hub")
    assert m["calibration"] is None and m["image_size"] is None and not m["has_image"]
    assert all(h["img"] is None for h in m["herds"])
    assert api.get_map_image("Game_0/World_0/Hub") is None
    assert api.get_animal_points("Game_0/World_0/Hub") == []


def test_get_herd_matches_model(api):
    ed = MapEditor(SaveFile.load(fixture("s5_after_5days.nrgs")), M1)
    pop = ed.pop
    for herd in [h for h in pop.herds if len(h.members) > 3][:5]:
        d = api.get_herd(M1, herd.index)
        assert d["leader"] == herd.members[0] and d["type"] == ed.herd_type(herd)
        assert [m["id"] for m in d["members"]] == herd.members
        assert [m["leader"] for m in d["members"]].count(True) == 1
        health = {e.animal_id: e for e in pop.health}
        for m in d["members"]:
            a = pop.animal(m["id"])
            assert m["sex"] == pop.sex(a) and m["age"] == a.age and m["seed"] == a.seed
            assert m["juvenile"] == (a.flag == 0) and m["flag"] == a.flag
            assert m["quality"] == pytest.approx(a.quality)
            assert m["wounded"] == health[a.id].wounded
            assert m["x_m"] == pytest.approx(a.transform.location[0] / 100, abs=0.01)
    with pytest.raises(ValueError):
        api.get_herd(M1, 10**6)


def test_errors():
    a = EditorApi()
    with pytest.raises(RuntimeError):
        a.get_map(M1)
    a.open_save(str(fixture("s2_pre_edit.nrgs")))
    with pytest.raises(ValueError):
        a.get_map("Game_0/World_0/Nope")


def test_animal_points_and_image(api):
    pts = api.get_animal_points(M1)
    m = api.get_map(M1)
    assert len(pts) == sum(h["size"] for h in m["herds"])
    assert all(len(p) == 4 for p in pts)
    img = api.get_map_image(M1)
    assert img is None or img.startswith("data:image/png;base64,")
    assert (img is not None) == m["has_image"]


def test_image_lookup_app_data_first(api, tmp_path):
    assert not (tmp_path / "local/maps/new_laurentia.png").exists()
    (tmp_path / "local/maps").mkdir(parents=True)
    (tmp_path / "local/maps/new_laurentia.png").write_bytes(b"\x89PNGfake")
    assert api.get_map(M1)["has_image"]
    assert api.get_map_image(M1).startswith("data:image/png;base64,")


def test_set_calibration_persists(api, tmp_path):
    r = api.set_calibration(M1, 600, 100, -200)
    assert r == {"cm_per_px": 600.0, "origin_px": [100.0, -200.0]}
    assert api.get_map(M1)["calibration"] == r
    assert (tmp_path / "calibration/new_laurentia.json").is_file()
    b = EditorApi()
    b.open_save(str(fixture("s5_after_5days.nrgs")))
    assert b.get_map(M1)["calibration"] == r
    with pytest.raises(ValueError):
        api.set_calibration(M1, 0, 0, 0)
    with pytest.raises(ValueError):
        api.set_calibration("Game_0/World_0/Hub", 1, 0, 0)


def test_timing():
    t = time.perf_counter()
    a = EditorApi()
    a.open_save(str(fixture("s5_after_5days.nrgs")))
    a.get_map(M1)
    assert time.perf_counter() - t < 3
    t = time.perf_counter()
    a.get_map(M1)
    a.get_herd(M1, 0)
    assert time.perf_counter() - t < 0.5


# ------------------------------------------------------------------ M2: editing + save

import json  # noqa: E402
import os  # noqa: E402
import shutil  # noqa: E402
import sys  # noqa: E402

from fake_safety import copy_fixture, make_fake  # noqa: E402

from woh2editor.session import StaleRevision  # noqa: E402

BISON = "BisonBisonAthabascae"


@pytest.fixture
def safety(tmp_path, monkeypatch):
    mod = make_fake(tmp_path)
    monkeypatch.setitem(sys.modules, "woh2editor.safety", mod)
    return mod


@pytest.fixture
def eapi(safety, tmp_path):
    path = copy_fixture(tmp_path)
    a = EditorApi()
    a.open_save(str(path))
    a.test_path = path
    return a


def bison_herd(a, kind="mixed"):
    return next(h for h in a.get_map(M1)["herds"]
                if h["species"] == BISON and h["type"] == kind and h["size"] >= 3)


def test_get_state_initial(eapi):
    st = eapi.get_state()
    assert st["path"] == str(eapi.test_path) and st["rev"] == 0 and not st["dirty"]
    assert st["read_only"] is False and st["read_only_reason"] == ""
    assert (st["can_undo"], st["can_redo"], st["changes"]) == (False, False, [])
    assert st["is_newest_save"] is True and st["newest_save_path"] is None
    json.dumps(st)


def test_open_save_without_safety_module_is_read_only(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "woh2editor.safety", None)     # import -> ImportError
    a = EditorApi()
    r = a.open_save(str(copy_fixture(tmp_path)))
    assert r["read_only"] and r["read_only_reason"] == "safety module unavailable"
    st = a.get_state()
    assert st["read_only"] and st["read_only_reason"] == "safety module unavailable"
    h = bison_herd(a)
    with pytest.raises(ValueError, match="read-only.*safety module unavailable"):
        a.quick_add(M1, 0, h["index"], 1, 0, 0)
    with pytest.raises(ValueError, match="read-only"):
        a.heal(M1, 0, "map")
    with pytest.raises(ValueError, match="read-only"):
        a.save(0)
    assert a.list_backups() == []
    assert a.get_map(M1)["herds"]                                   # viewing still works


def test_unknown_format_is_read_only(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "woh2editor.safety", make_fake(tmp_path, editable=False))
    a = EditorApi()
    a.open_save(str(copy_fixture(tmp_path)))
    st = a.get_state()
    assert st["read_only"] and st["read_only_reason"] == "unknown fingerprint"
    assert not st["can_undo"]
    with pytest.raises(ValueError, match="read-only"):
        a.remove_animals(M1, 0, [1])


def test_mutations_return_shape_and_json(eapi):
    h = bison_herd(eapi)
    r = eapi.quick_add(M1, 0, h["index"], 2, 1, 2)
    json.dumps(r)
    assert r["rev"] == 1 and r["change"]["label"] == f"+5 Woods Bison to herd #{h['index']}"
    assert r["herd"]["index"] == h["index"] and r["herd"]["name"] == "Woods Bison"
    assert len(r["herd"]["members"]) == h["size"] + 5
    new = next(x for x in r["map"]["herds"] if x["index"] == h["index"])
    assert new["size"] == h["size"] + 5
    assert eapi.get_map(M1) == r["map"]                 # get_map follows the session
    st = eapi.get_state()
    assert st["dirty"] and st["can_undo"] and not st["can_redo"] and st["rev"] == 1
    assert st["changes"] == [r["change"]]


def test_every_edit_method(eapi):
    h = bison_herd(eapi)
    herd = eapi.get_herd(M1, h["index"])
    ids = [m["id"] for m in herd["members"]]
    r = eapi.add_animals(M1, 0, h["index"], [{"sex": "M"}, {"sex": "F", "adult": False}])
    assert r["change"]["counts"]["added"] == 2
    r = eapi.set_leader(M1, r["rev"], h["index"], ids[1])
    assert r["herd"]["leader"] == ids[1]
    r = eapi.move_herd(M1, r["rev"], h["index"], 10, 0)
    assert r["change"]["label"] == f"Moved herd #{h['index']} by 10 m"
    assert r["herd"]["x_m"] == pytest.approx(herd["x_m"] + 10, abs=0.01)
    r = eapi.remove_animals(M1, r["rev"], [ids[2]])
    assert ids[2] not in [m["id"] for m in r["herd"]["members"]]
    r = eapi.heal(M1, r["rev"], "map", None)
    assert r["change"]["label"].startswith("Healed ")
    r = eapi.grow_species(M1, r["rev"], BISON, "by_count", 5, ["mixed"])
    assert r["change"]["counts"]["added"] == 5 and "herd" not in r
    assert len(eapi.get_state()["changes"]) == 6
    undone = eapi.undo(r["rev"])
    assert undone["change"]["undone"] is True and "map" in undone
    redone = eapi.redo(undone["rev"])
    assert redone["change"]["undone"] is False
    final = eapi.discard_all(redone["rev"])
    assert final["state"]["changes"] == [] and not final["state"]["dirty"]


def test_stale_rev_raises_through_api(eapi):
    h = bison_herd(eapi)
    eapi.quick_add(M1, 0, h["index"], 1, 0, 0)
    with pytest.raises(StaleRevision):
        eapi.heal(M1, 0, "map")
    with pytest.raises(StaleRevision):
        eapi.save(0)


def test_preview_grow_does_not_change_state(eapi):
    before = eapi.get_map(M1)
    pv = eapi.preview_grow(M1, BISON, "by_percent", 10, ["mixed", "single"])
    json.dumps(pv)
    assert pv["after"]["total"] > pv["before"]["total"] and pv["herds"]
    assert eapi.get_map(M1) == before and eapi.get_state()["rev"] == 0
    assert not eapi.get_state()["dirty"]


def test_quick_add_bison_reproduction(eapi):
    m = eapi.get_map(M1)
    assert next(s for s in m["species"] if s["key"] == BISON)["total"] == 303
    rev = 0
    for h in [h for h in m["herds"] if h["species"] == BISON]:
        if h["type"] == "mixed":
            r = eapi.quick_add(M1, rev, h["index"], 5, 1, 2)
        else:
            r = eapi.quick_add(M1, rev, h["index"], 0, 2, 0)
        rev = r["rev"]
    assert next(s for s in r["map"]["species"] if s["key"] == BISON)["total"] == 523


def test_save_roundtrip_with_fake_safety(eapi, safety):
    h = bison_herd(eapi)
    r = eapi.quick_add(M1, 0, h["index"], 3, 0, 0)
    assert eapi.get_state()["dirty"]
    res = eapi.save(r["rev"])
    assert res["ok"] and res["path"] == str(eapi.test_path) and res["problems"] == []
    assert res["bytes_written"] == eapi.test_path.stat().st_size and res["backup"]
    assert os.path.exists(res["backup"])
    st = eapi.get_state()
    assert not st["dirty"] and st["can_undo"] and st["changes"][0]["saved"] is True
    # the written file re-opens with the edits present
    fresh = EditorApi()
    fresh.open_save(str(eapi.test_path))
    assert fresh.get_map(M1) == eapi.get_map(M1)
    nh = next(x for x in fresh.get_map(M1)["herds"] if x["index"] == h["index"])
    assert nh["size"] == h["size"] + 3
    assert SaveFile.load(eapi.test_path).verify() == []
    # a second save needs new changes; undo after a save makes it dirty again
    with pytest.raises(ValueError, match="no unsaved changes"):
        eapi.save(r["rev"])
    u = eapi.undo(r["rev"])
    assert eapi.get_state()["dirty"]
    eapi.save(u["rev"])
    assert next(x for x in EditorApi_open(eapi.test_path)["herds"]
                if x["index"] == h["index"])["size"] == h["size"]


def EditorApi_open(path):
    a = EditorApi()
    a.open_save(str(path))
    return a.get_map(M1)


def test_save_refused_when_file_changed_underneath(eapi):
    h = bison_herd(eapi)
    r = eapi.quick_add(M1, 0, h["index"], 1, 0, 0)
    with open(eapi.test_path, "ab") as f:
        f.write(b"x")                                   # "the game saved since you opened it"
    size = eapi.test_path.stat().st_size
    with pytest.raises(ValueError, match="game saved since"):
        eapi.save(r["rev"])
    assert eapi.test_path.stat().st_size == size and eapi.get_state()["dirty"]


def test_backups_list_and_restore(eapi):
    original = eapi.test_path.read_bytes()
    h = bison_herd(eapi)
    r = eapi.quick_add(M1, 0, h["index"], 1, 0, 0)
    saved = eapi.save(r["rev"])
    edited = eapi.test_path.read_bytes()
    assert edited != original
    backups = eapi.list_backups()
    assert len(backups) == 1 and set(backups[0]) == {"id", "path", "created", "size", "label"}
    assert backups[0]["path"] == saved["backup"]
    out = eapi.restore_backup(backups[0]["id"])
    assert out["ok"] and out["restored_from"] == saved["backup"] and out["safety_backup"]
    assert eapi.test_path.read_bytes() == original
    assert len(eapi.list_backups()) == 2                # safety backup of the edited file
    st = eapi.get_state()
    assert not st["dirty"] and st["rev"] > r["rev"]     # session reloaded, old revs stale
    nh = next(x for x in eapi.get_map(M1)["herds"] if x["index"] == h["index"])
    assert nh["size"] == h["size"]
    with pytest.raises(ValueError, match="No backup"):
        eapi.restore_backup("nope")


def test_restore_refused_while_game_runs(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "woh2editor.safety", make_fake(tmp_path, running=True))
    a = EditorApi()
    a.open_save(str(copy_fixture(tmp_path)))
    with pytest.raises(ValueError, match="Close Way of the Hunter 2"):
        a.restore_backup("b000")


def test_is_newest_save_in_savegames_tree(safety, tmp_path):
    root = tmp_path / "WOTH2" / "Saved" / "SaveGames"
    old, new = root / "Account_1", root / "Account_2"
    old.mkdir(parents=True)
    new.mkdir()
    shutil.copyfile(fixture("s2_pre_edit.nrgs"), old / "SaveData.nrgs")
    shutil.copyfile(fixture("s2_pre_edit.nrgs"), new / "SaveData.nrgs")
    os.utime(old / "SaveData.nrgs", (1_000_000, 1_000_000))
    a = EditorApi()
    a.open_save(str(old / "SaveData.nrgs"))
    st = a.get_state()
    assert st["is_newest_save"] is False and st["newest_save_path"] == str(new / "SaveData.nrgs")
    b = EditorApi()
    b.open_save(str(new / "SaveData.nrgs"))
    assert b.get_state()["is_newest_save"] is True
    assert b.get_state()["newest_save_path"] == str(new / "SaveData.nrgs")

