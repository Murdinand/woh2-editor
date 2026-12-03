import json
from pathlib import Path

import pytest

from woh2editor import paths
from woh2editor.calibration import load_calibrations, override_dir, save_override
from woh2editor.species import COMMON_NAMES, common_name

REPO = Path(__file__).resolve().parents[1]
CHUNK = "Game_0/World_0/Map01"


def cal():
    return load_calibrations([REPO / "maps"])[CHUNK]


def test_load_repo_calibration():
    c = cal()
    assert c.display_name == "New Laurentia"
    assert c.image_size == (1558, 1556)
    assert c.half_extent_cm == 510000
    assert c.center_offset_cm == (-17500, -5000)


def test_formula_and_round_trip():
    c = cal()
    w, h = c.image_size
    assert c.world_to_image(-17500, -5000) == pytest.approx((w / 2, h / 2))
    assert c.world_to_image(-17500 - 510000, -5000 - 510000) == pytest.approx((0, 0))
    for x, y in [(0, 0), (229133, 215402), (-400000, 300000)]:
        px, py = c.world_to_image(x, y)
        assert c.image_to_world(px, py) == pytest.approx((x, y))


def test_later_dir_overrides_and_bad_files_skipped(tmp_path):
    d = tmp_path / "o"
    d.mkdir()
    data = json.loads((REPO / "maps/new_laurentia.json").read_text())
    data["half_extent_cm"] = 400000
    (d / "new_laurentia.json").write_text(json.dumps(data))
    (d / "junk.json").write_text("{not json")
    cals = load_calibrations([REPO / "maps", d, tmp_path / "missing"])
    assert cals[CHUNK].half_extent_cm == 400000


def test_override_persisted_under_app_home(tmp_path, monkeypatch):
    monkeypatch.setenv("WOH2_EDITOR_HOME", str(tmp_path))
    assert paths.app_data_dir() == tmp_path
    save_override(cal().with_extent(123456, 10, -20))
    f = override_dir() / "new_laurentia.json"
    assert f.is_file() and f.parent == tmp_path / "calibration"
    c = load_calibrations([REPO / "maps", override_dir()])[CHUNK]
    assert (c.half_extent_cm, c.center_offset_cm) == (123456, (10, -20))


def test_species_names():
    assert COMMON_NAMES["BisonBisonAthabascae"] == "Woods Bison"
    assert common_name("SomeNewSpecies") == "Some New Species"


def test_species_cover_fixtures(fixture_dir):
    from woh2save.container import SaveFile
    from woh2save.population import Population
    from woh2save.world import POPULATION, WorldChunk
    s = SaveFile.load(fixture_dir / "s1_original.nrgs")
    for m in ("Map01", "Map02", "Hub"):
        pop = Population.parse(WorldChunk.parse(s.read(f"Game_0/World_0/{m}")).get(POPULATION).data)
        for k in {pop.species_name(a) for a in pop.animals}:
            assert k in COMMON_NAMES, k
