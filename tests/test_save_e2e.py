"""End to end with the REAL safety module on a copy of a real save (never the fixture itself)."""
import shutil

import pytest
from conftest import fixture

from woh2editor import safety
from woh2editor.api import EditorApi

M1 = "Game_0/World_0/Map01"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("WOH2_EDITOR_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(safety, "_list_processes", lambda: ["explorer.exe"])
    save = tmp_path / "Account_1" / "SaveData.nrgs"
    save.parent.mkdir()
    shutil.copyfile(fixture("s5_after_5days.nrgs"), save)
    return save


def _bison_herd(api):
    m = api.get_map(M1)
    return next(h for h in m["herds"] if h["species"] == "BisonBisonAthabascae"
                and h["type"] == "mixed")


def test_edit_save_reload(env):
    original = env.read_bytes()
    api = EditorApi()
    st = api.open_save(str(env))
    assert not st["read_only"], st
    h = _bison_herd(api)
    r = api.quick_add(M1, st["rev"], h["index"], 2, 1, 1)
    assert r["herd"]["index"] == h["index"] or r["herd"]["leader"]
    res = api.save(r["rev"])
    assert res["ok"] and res["backup"]
    assert api.get_state()["dirty"] is False
    # backup holds the original, file holds the edit
    backups = api.list_backups()
    assert len(backups) == 1
    assert open(backups[0]["path"], "rb").read() == original
    api2 = EditorApi()
    api2.open_save(str(env))
    bison = next(s for s in api2.get_map(M1)["species"] if s["key"] == "BisonBisonAthabascae")
    assert bison["total"] == 517 + 4


def test_refuses_when_game_running(env, monkeypatch):
    original = env.read_bytes()
    api = EditorApi()
    st = api.open_save(str(env))
    r = api.quick_add(M1, st["rev"], _bison_herd(api)["index"], 1, 0, 0)
    monkeypatch.setattr(safety, "_list_processes", lambda: ["WOTH2-Win64-Shipping.exe"])
    with pytest.raises(ValueError, match="running"):
        api.save(r["rev"])
    assert env.read_bytes() == original
    assert api.get_state()["dirty"] is True


def test_refuses_when_file_changed_on_disk(env):
    api = EditorApi()
    st = api.open_save(str(env))
    r = api.quick_add(M1, st["rev"], _bison_herd(api)["index"], 1, 0, 0)
    shutil.copyfile(fixture("s4_after_play1.nrgs"), env)       # "the game saved meanwhile"
    changed = env.read_bytes()
    with pytest.raises(ValueError, match="saved since you opened"):
        api.save(r["rev"])
    assert env.read_bytes() == changed


def test_restore_backup(env):
    original = env.read_bytes()
    api = EditorApi()
    st = api.open_save(str(env))
    r = api.quick_add(M1, st["rev"], _bison_herd(api)["index"], 1, 0, 0)
    api.save(r["rev"])
    edited = env.read_bytes()
    assert edited != original
    bid = [b for b in api.list_backups() if "pre-edit" in b["id"]][0]["id"]
    out = api.restore_backup(bid)
    assert out["ok"] and env.read_bytes() == original
    labels = [b["id"] for b in api.list_backups()]
    assert any("before-restore" in x for x in labels)
