"""A minimal stand-in for ``woh2editor.safety`` with the same call shapes as the real module.
The real module is exercised end to end in tests/test_save_e2e.py."""
from __future__ import annotations

import os
import shutil
import types
from pathlib import Path

from conftest import fixture


def make_fake(tmp_path: Path, *, editable: bool = True, running: bool = False):
    mod = types.ModuleType("woh2editor.safety")
    store_dir = tmp_path / "fake-backups"
    mod.calls = []

    def stamp(path):
        st = os.stat(path)
        return (st.st_size, st.st_mtime_ns)

    def check_editable(data):
        return (True, "") if editable else (False, "unknown fingerprint")

    class BackupStore:
        def __init__(self, path=None):
            store_dir.mkdir(exist_ok=True)

        def backup(self, path, label=""):
            n = len(list(store_dir.glob("*.nrgs")))
            dest = store_dir / f"b{n:03d}{'_' + label if label else ''}.nrgs"
            shutil.copyfile(path, dest)
            return dest

        def list(self, save_path=None):
            return [{"id": p.stem, "path": str(p), "created": "2026-01-01 00:00:00",
                     "size": p.stat().st_size, "label": ""}
                    for p in sorted(store_dir.glob("*.nrgs"))]

        def restore(self, id, target):
            safety_backup = self.backup(target, "before-restore")
            shutil.copyfile(store_dir / f"{id}.nrgs", target)
            return {"restored_from": str(store_dir / f"{id}.nrgs"),
                    "safety_backup": str(safety_backup)}

    def safe_write(path, data, opened_stamp, backups):
        mod.calls.append(path)
        if running:
            return types.SimpleNamespace(ok=False, problems=["Close the game first"])
        if stamp(path) != opened_stamp:
            return types.SimpleNamespace(ok=False,
                                         problems=["the game saved since you opened it - reload"])
        b = backups.backup(path)
        tmp = Path(str(path) + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, path)
        return types.SimpleNamespace(ok=True, backup=str(b), bytes_written=len(data),
                                     problems=[], new_stamp=stamp(path))

    mod.stamp, mod.check_editable = stamp, check_editable
    mod.BackupStore, mod.safe_write = BackupStore, safe_write
    mod.game_running = lambda: running
    return mod


def copy_fixture(tmp_path: Path, name: str = "s2_pre_edit.nrgs") -> Path:
    dst = tmp_path / name
    shutil.copyfile(fixture(name), dst)
    return dst
