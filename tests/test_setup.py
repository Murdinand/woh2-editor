"""M4: first-run setup, user map pictures, Oodle lookup, exe file list.  No real saves needed."""
import importlib.util
import pathlib
import struct

import pytest

from woh2editor import paths, setup
from woh2editor.api import SETUP_MAP, EditorApi
from woh2save import gamedir

ROOT = pathlib.Path(__file__).resolve().parents[1]
KILIMAYA = "Game_0/World_0/Map02"


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("WOH2_EDITOR_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    monkeypatch.setattr(paths, "repo_root", lambda: tmp_path / "no-repo")
    return tmp_path


def png(path, w, h):
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + struct.pack(">I4sII", 13, b"IHDR", w, h) + bytes(9))
    return path


def jpg(path, w, h):
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + bytes(14)
    sof = b"\xff\xc2" + struct.pack(">HBHHB", 11, 8, h, w, 1) + bytes(3)
    path.write_bytes(b"\xff\xd8" + app0 + sof + b"\xff\xd9")
    return path


def newest_save(tmp_path):
    p = tmp_path / "localappdata" / "WOTH2" / "Saved" / "SaveGames" / "Account_1" / "SaveData.nrgs"
    p.parent.mkdir(parents=True)
    p.write_bytes(b"x")
    return p


def test_image_info_goes_by_content(tmp_path):
    assert setup.image_info(png(tmp_path / "a.jpg", 640, 480)) == ("png", 640, 480)
    assert setup.image_info(jpg(tmp_path / "b.png", 800, 600)) == ("jpg", 800, 600)


@pytest.mark.parametrize("data", [b"", b"hello", b"\xff\xd8\xff\xd9", b"\x89PNG\r\n\x1a\n"])
def test_image_info_rejects_other_files(tmp_path, data):
    p = tmp_path / "x.png"
    p.write_bytes(data)
    with pytest.raises(ValueError):
        setup.image_info(p)


def test_same_size_picture_keeps_builtin_calibration(tmp_path):
    api = EditorApi()
    base = api._builtin_maps()[SETUP_MAP]
    api.set_map_image(str(png(tmp_path / "map.png", *base.image_size)))
    cal = EditorApi()._calibrations()[SETUP_MAP]      # reloaded from disk
    assert cal.cm_per_px == pytest.approx(base.cm_per_px)
    assert cal.origin_px == pytest.approx(base.origin_px)
    rows = {m["chunk"]: m for m in EditorApi().setup_status()["maps"]}
    assert rows[SETUP_MAP]["has_image"] and not rows[KILIMAYA]["has_image"]


def test_each_map_gets_its_own_picture(tmp_path):
    api = EditorApi()
    base = api._builtin_maps()[KILIMAYA]
    api.set_map_image(str(png(tmp_path / "k.png", *base.image_size)), KILIMAYA)
    cals = EditorApi()._calibrations()
    assert cals[KILIMAYA].image == "local/maps/kilimaya.png"
    assert cals[KILIMAYA].cm_per_px == pytest.approx(base.cm_per_px)
    assert cals[SETUP_MAP].cm_per_px == pytest.approx(api._builtin_maps()[SETUP_MAP].cm_per_px)
    assert [m["has_image"] for m in api.setup_status()["maps"]] == [False, True]
    with pytest.raises(ValueError, match="No map picture"):
        api.set_map_image(str(tmp_path / "k.png"), "Game_0/World_0/Hub")


def test_other_size_picture_is_scaled_and_not_compounded(tmp_path):
    api = EditorApi()
    base = api._builtin_maps()[SETUP_MAP]
    w, h = base.image_size
    big = str(jpg(tmp_path / "map.jpg", w * 2, h * 2))
    for _ in range(2):
        assert api.set_map_image(big)["image_size"] == [w * 2, h * 2]
    cal = api._calibrations()[SETUP_MAP]
    assert cal.image.endswith(".jpg")
    # a world point lands on the same spot of the resized picture
    x, y = base.world_to_image(1000.0, -2000.0)
    assert cal.world_to_image(1000.0, -2000.0) == pytest.approx((2 * x, 2 * y))


def test_setup_needed_only_on_first_run():
    assert not EditorApi().setup_status()["needed"]
    api = EditorApi(first_run=True)
    assert api.setup_status()["needed"]
    api.finish_setup(None)
    assert not EditorApi(first_run=True).setup_status()["needed"]


def test_chosen_save_is_remembered_but_auto_found_one_is_not(tmp_path):
    auto = newest_save(tmp_path)
    api = EditorApi()
    api.finish_setup(str(auto))
    assert setup.load_settings()["save_path"] is None
    other = tmp_path / "copy.nrgs"
    other.write_bytes(b"y")
    assert api.finish_setup(f'"{other}"')["save_path"] == str(other)   # "Copy as path" quotes
    other.unlink()
    assert api.default_save_path() == str(auto)


def test_missing_files_are_refused(tmp_path):
    api = EditorApi(first_run=True)
    with pytest.raises(ValueError, match="not found"):
        api.finish_setup(str(tmp_path / "nope.nrgs"))
    with pytest.raises(ValueError, match="not found"):
        api.set_map_image(str(tmp_path / "nope.png"))
    assert api.setup_status()["needed"]


def test_steam_libraries_and_dll_lookup(tmp_path, monkeypatch):
    root = tmp_path / "Steam"
    (root / "steamapps").mkdir(parents=True)
    other = tmp_path / "Lib"
    escaped = str(other).replace("\\", "\\\\")
    (root / "steamapps" / "libraryfolders.vdf").write_text(f'"0"\n{{\n  "path"  "{escaped}"\n}}\n')
    assert gamedir.steam_libraries(root) == [root, other]

    monkeypatch.delenv("WOH2_OODLE_DLL", raising=False)
    monkeypatch.setattr(gamedir, "_steam_root", lambda: root)
    monkeypatch.delenv("WOH2_GAME_DIR", raising=False)
    game = other / "steamapps" / "common" / gamedir.GAME_FOLDER
    game.mkdir(parents=True)
    assert gamedir.find_game_dirs() == [game]
    assert gamedir.find_oodle_dll() is None
    dll = game / "WOTH2" / "Binaries" / "Win64" / "oo2core_9_win64.dll"
    dll.parent.mkdir(parents=True)
    dll.write_bytes(b"")
    assert gamedir.find_oodle_dll() == dll


def test_exe_file_list_ships_nothing_private():
    spec = importlib.util.spec_from_file_location("build_exe", ROOT / "packaging" / "build_exe.py")
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    sources = [p for p, _ in build.data_files()]
    assert all(p.is_file() for p in sources)
    app = paths.web_dir().parent
    assert {p.name for p in sources if not p.is_relative_to(app)} == set(build.LEGAL_FILES)
    shipped = [p.relative_to(app).as_posix() for p in sources if p.is_relative_to(app)]
    assert "web/index.html" in shipped and "maps/new_laurentia.json" in shipped
    assert not [s for s in shipped if "mock" in s or "local/" in s
                or s.endswith((".nrgs", ".dll", ".jpg"))]
    assert all(s.startswith("web/vendor/leaflet/") for s in shipped if s.endswith(".png"))
    assert not build.NAME.lower().startswith("woth2")


def test_source_zip_leaves_private_files_out():
    spec = importlib.util.spec_from_file_location("rel", ROOT / "packaging" / "make_release.py")
    rel = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rel)
    rel.check_source(["src/woh2editor/web/vendor/leaflet/images/layers.png", "README.md"])
    for bad in ("local/maps/map.png", "x/SaveData.nrgs", "oo2core_9_win64.dll"):
        with pytest.raises(SystemExit):
            rel.check_source([bad])
