import json
from pathlib import Path

import pytest

from woh2editor import paths
from woh2editor.calibration import builtin_maps_dir, load_calibrations, override_dir, save_override
from woh2editor.species import COMMON_NAMES, common_name

MAPS = Path(__file__).resolve().parents[1] / "src" / "woh2editor" / "maps"
CHUNK = "Game_0/World_0/Map01"


def cal():
    return load_calibrations([MAPS])[CHUNK]


def test_load_builtin_calibration():
    assert builtin_maps_dir() == MAPS
    c = cal()
    assert c.display_name == "New Laurentia"
    assert c.image_size == (2345, 1757)
    assert c.cm_per_px == 577.5
    assert c.origin_px == (932, 876)
    assert c.meta["accuracy_note"]


def test_formula_and_round_trip():
    c = cal()
    assert c.world_to_image(0, 0) == pytest.approx((932, 876))
    assert c.world_to_image(577.5 * 100, -577.5 * 10) == pytest.approx((1032, 866))
    for x, y in [(0, 0), (229133, 215402), (-400000, 300000)]:
        px, py = c.world_to_image(x, y)
        assert c.image_to_world(px, py) == pytest.approx((x, y))


def test_legacy_square_schema_converted(tmp_path):
    old = {"map_chunk": CHUNK, "image_size": [1558, 1556], "half_extent_cm": 510000,
           "center_offset_cm": [-17500, -5000]}
    (tmp_path / "old.json").write_text(json.dumps(old))
    c = load_calibrations([tmp_path])[CHUNK]
    w, h = c.image_size
    assert c.world_to_image(-17500, -5000) == pytest.approx((w / 2, w / 2))
    assert c.world_to_image(-17500 - 510000, -5000 - 510000) == pytest.approx((0, 0))


def test_later_dir_overrides_and_bad_files_skipped(tmp_path):
    d = tmp_path / "o"
    d.mkdir()
    data = json.loads((MAPS / "new_laurentia.json").read_text())
    data["cm_per_px"] = 600
    (d / "new_laurentia.json").write_text(json.dumps(data))
    (d / "junk.json").write_text("{not json")
    cals = load_calibrations([MAPS, d, tmp_path / "missing"])
    assert cals[CHUNK].cm_per_px == 600


def test_override_persisted_under_app_home(tmp_path, monkeypatch):
    monkeypatch.setenv("WOH2_EDITOR_HOME", str(tmp_path))
    assert paths.app_data_dir() == tmp_path
    save_override(cal().with_linear(600, 10, -20))
    f = override_dir() / "new_laurentia.json"
    assert f.is_file() and f.parent == tmp_path / "calibration"
    c = load_calibrations([MAPS, override_dir()])[CHUNK]
    assert (c.cm_per_px, c.origin_px) == (600, (10, -20))
    assert c.meta["accuracy_note"]


def test_species_names():
    assert COMMON_NAMES["BisonBisonAthabascae"] == "Wood Bison"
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


def test_kilimaya_calibration_shipped():
    c = load_calibrations([MAPS])["Game_0/World_0/Map02"]
    assert c.display_name == "Kilimaya"
    assert c.image_size == (3128, 2343)
    # The three landmark saves used for the fit (player position in cm -> map pixel).
    for (x, y), (px, py) in [((-14463.4, -229642.7), (1305, 647)),
                             ((-464363.0, -100924.0), (265, 938)),
                             ((452172.9, -205046.0), (2370, 697))]:
        gx, gy = c.world_to_image(x, y)
        assert abs(gx - px) < 7 and abs(gy - py) < 7  # about 30 m


def test_kilimaya_herds_inside_image(save_path):
    """Needs saves with Kilimaya herds (WOH2_FIXTURES); skipped when the save has none."""
    pytest.importorskip("ooz")
    from woh2save.container import SaveFile
    from woh2save.edits import MapEditor
    chunk = "Game_0/World_0/Map02"
    sf = SaveFile.load(save_path)
    if chunk not in sf.names():
        pytest.skip("no Kilimaya chunk")
    c = load_calibrations([MAPS])[chunk]
    herds = MapEditor(sf, chunk).pop.herds
    for h in herds:
        px, py = c.world_to_image(*h.transform.location[:2])
        assert 0 <= px < c.image_size[0] and 0 <= py < c.image_size[1]
