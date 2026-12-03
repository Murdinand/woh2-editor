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
