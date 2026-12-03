import os
import time

import pytest

pytest.importorskip("ooz")

from conftest import fixture  # noqa: E402

from woh2editor import safety  # noqa: E402
from woh2editor.safety import (  # noqa: E402
    KNOWN_FINGERPRINTS,
    BackupStore,
    check_editable,
    fingerprint,
    safe_write,
    stamp,
)
from woh2save.container import SaveFile  # noqa: E402
from woh2save.population import Population  # noqa: E402
from woh2save.world import POPULATION, WorldChunk  # noqa: E402

NOT_RUNNING = lambda: False  # noqa: E731


@pytest.fixture
def save(tmp_path):
    src = fixture("s2_pre_edit.nrgs")
    d = tmp_path / "SaveGames" / "Account_7656119"
    d.mkdir(parents=True)
    p = d / "SaveData.nrgs"
    p.write_bytes(src.read_bytes())
    return p


@pytest.fixture
def store(tmp_path):
    return BackupStore(tmp_path / "backups")


def run(save, store, data=None, gr=NOT_RUNNING, st=None):
    data = save.read_bytes() if data is None else data
    return safe_write(save, data, st or stamp(save), store, game_running=gr)


# ---- game_running
def test_game_running_lister():
    assert safety.game_running(lambda: ["explorer.exe", "WOTH2-Win64-Shipping.exe"])
    assert safety.game_running(lambda: ["woth2.exe"])
    assert not safety.game_running(lambda: ["explorer.exe"])
    assert not safety.game_running(lambda: (_ for _ in ()).throw(OSError("x")))


@pytest.mark.skipif(os.name == "nt", reason="non-Windows behaviour")
def test_game_running_false_off_windows():
    assert safety.game_running() is False


# ---- fingerprint / check_editable
def test_fingerprint_known_and_stable(save_bytes):
    a = fingerprint(SaveFile.load(save_bytes))
    b = fingerprint(SaveFile.load(save_bytes))
    assert a == b
    assert a["digest"] in KNOWN_FINGERPRINTS


def test_check_editable_fixtures(save_bytes):
    assert check_editable(save_bytes) == (True, "")


def test_check_editable_byte_flip():
    data = bytearray(fixture("s2_pre_edit.nrgs").read_bytes())
    data[len(data) // 2] ^= 0xFF
    ok, reason = check_editable(bytes(data))
    assert not ok and reason
    assert not check_editable(b"garbage")[0]


def _tampered(mutate_pop=None, mutate_version=None):
    sf = SaveFile.load(fixture("s2_pre_edit.nrgs").read_bytes())
    name = "Game_0/World_0/Map01"
    wc = WorldChunk.parse(sf.read(name))
    sec = wc.get(POPULATION)
    if mutate_pop:
        sec.data = mutate_pop(sec.data)
    if mutate_version:
        sec.version = mutate_version
    sf.write(name, wc.to_bytes())
    return sf.to_bytes()


def test_check_editable_tampered_population():
    # truncated population: no longer parses/round-trips
    ok, reason = check_editable(_tampered(lambda d: d[: len(d) // 2]))
    assert not ok and "read-only" in reason
    # a chunk of bytes cut out of the middle
    ok, reason = check_editable(_tampered(lambda d: d[: len(d) // 3] + d[len(d) // 3 + 500:]))
    assert not ok and "read-only" in reason


def test_check_editable_changed_population_version():
    ok, reason = check_editable(_tampered(mutate_version=13))
    assert not ok and "format (game version)" in reason


def test_check_editable_unknown_fingerprint(monkeypatch):
    monkeypatch.setattr(safety, "KNOWN_FINGERPRINTS", set())
    ok, reason = check_editable(fixture("s2_pre_edit.nrgs").read_bytes())
    assert not ok and "format (game version)" in reason


# ---- safe_write
def test_happy_path(save, store):
    old = save.read_bytes()
    os.utime(save, (1_000_000, 1_000_000))
    old_stamp = stamp(save)
    res = run(save, store, old, st=old_stamp)
    assert res.ok and res.problems == []
    assert save.read_bytes() == old
    assert res.bytes_written == len(old)
    assert res.new_stamp == stamp(save)
    assert abs(save.stat().st_mtime - time.time()) < 60
    assert open(res.backup, "rb").read() == old
    assert not [p for p in save.parent.iterdir() if p.name.startswith(".woh2")]


def test_edited_bytes_written(save, store):
    sf = SaveFile.load(save.read_bytes())
    name = "Game_0/World_0/Map01"
    wc = WorldChunk.parse(sf.read(name))
    pop = Population.parse(wc.get(POPULATION).data)
    wc.set(POPULATION, pop.to_bytes())
    sf.write(name, wc.to_bytes())
    new = sf.to_bytes()
    old = save.read_bytes()
    res = run(save, store, new)
    assert res.ok and save.read_bytes() == new
    assert open(res.backup, "rb").read() == old


def test_refuse_game_running(save, store):
    before = save.read_bytes()
    res = run(save, store, gr=lambda: True)
    assert not res.ok and "running" in res.problems[0]
    assert save.read_bytes() == before and store.list() == []


def test_refuse_stamp_changed(save, store):
    st = stamp(save)
    save.write_bytes(save.read_bytes() + b"\0" * 4096)
    before = save.read_bytes()
    res = run(save, store, before, st=st)
    assert not res.ok and "reload" in res.problems[0]
    assert save.read_bytes() == before and store.list() == []


def test_refuse_selfcheck_failure(save, store):
    before = save.read_bytes()
    bad = bytearray(before)
    bad[len(bad) // 2] ^= 0xFF
    res = run(save, store, bytes(bad))
    assert not res.ok and res.problems and res.bytes_written == 0
    assert save.read_bytes() == before
    assert not [p for p in save.parent.iterdir() if p.name.startswith(".woh2")]


def test_exception_during_write_leaves_original(save, store, monkeypatch):
    before = save.read_bytes()

    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(safety.os, "replace", boom)
    res = run(save, store, before)
    assert not res.ok and "disk full" in res.problems[0]
    assert save.read_bytes() == before
    assert [p.name for p in save.parent.iterdir()] == ["SaveData.nrgs"]


# ---- BackupStore
def test_backup_naming_and_collisions(save, store):
    a = store.backup(save)
    b = store.backup(save)
    c = store.backup(save, "my label!/x")
    assert a.parent.name == "Account_7656119"
    assert a.read_bytes() == save.read_bytes()
    assert a != b and a.name != b.name
    assert c.name.endswith("_my_labelx.nrgs")
    assert len({a, b, c}) == 3
    assert len(store.list()) == 3


def test_backup_folder_uses_stem_without_account(tmp_path, store):
    f = tmp_path / "Mine.nrgs"
    f.write_bytes(b"x")
    assert store.backup(f).parent.name == "Mine"


def _make(store, save, n, label=""):
    paths = []
    for i in range(n):
        p = store.backup(save, label)
        t = 1_700_000_000 + i * 10
        os.utime(p, (t, t))
        paths.append(p)
    return paths


def test_list_newest_first(save, store):
    ps = _make(store, save, 3)
    ids = [i["id"] for i in store.list()]
    assert ids == [p.name for p in reversed(ps)]
    assert {"id", "path", "created", "size", "label"} <= set(store.list()[0])


def test_prune_keeps_newest_and_limit(save, store):
    ps = _make(store, save, 25)
    store.prune(keep=20)
    left = {p.name for p in ps if p.exists()}
    assert len(left) == 20 and ps[-1].name in left and ps[0].name not in left
    store.prune(keep=0)  # never deletes the newest
    assert ps[-1].exists()


def test_prune_spares_recent_before_restore(save, store):
    old = _make(store, save, 3)
    keepme = store.backup(save, "before-restore")
    now = time.time()
    os.utime(keepme, (now - 3600, now - 3600))
    for i, p in enumerate(old):
        os.utime(p, (now - 10_000 + i, now - 10_000 + i))
    newest = store.backup(save)
    os.utime(newest, (now, now))
    store.prune(keep=1)
    assert keepme.exists() and newest.exists()
    assert not any(p.exists() for p in old)
    old_day = now - 2 * 86400
    os.utime(keepme, (old_day, old_day))
    store.prune(keep=1)
    assert not keepme.exists()


def test_restore_creates_safety_backup(save, store):
    original = save.read_bytes()
    b = store.backup(save)
    save.write_bytes(original + b"\0" * 4096)
    changed = save.read_bytes()
    info = store.restore(b.name, save)
    assert save.read_bytes() == original
    assert open(info["safety_backup"], "rb").read() == changed
    assert "before-restore" in info["safety_backup"]
    with pytest.raises(ValueError):
        store.restore("../evil.nrgs", save)
    with pytest.raises(ValueError):
        store.restore("19990101-000000.nrgs", save)


def test_default_root(monkeypatch, tmp_path):
    monkeypatch.setenv("WOH2_EDITOR_HOME", str(tmp_path))
    assert BackupStore().root == tmp_path / "backups"


def test_mtime_only_change_is_not_a_conflict(tmp_path):
    import os
    import shutil

    from conftest import fixture

    from woh2editor.safety import BackupStore, safe_write, stamp

    target = tmp_path / "Account_1" / "SaveData.nrgs"
    target.parent.mkdir()
    shutil.copy(fixture("s5_after_5days.nrgs"), target)
    opened = stamp(target)
    os.utime(target, (opened.mtime_ns / 1e9 + 120, opened.mtime_ns / 1e9 + 120))
    res = safe_write(target, target.read_bytes(), opened, BackupStore(tmp_path / "bk"),
                     game_running=lambda: False)
    assert res.ok, res.problems
