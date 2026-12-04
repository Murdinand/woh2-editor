"""Safe save pipeline: game-running check, change detection, backups, verified atomic write.

Everything here protects the user's real save file, so every path errs on the side of refusing.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from woh2save.container import SaveFile
from woh2save.population import ANIMAL_SIZE, Population
from woh2save.world import POPULATION, WorldChunk

from .paths import app_data_dir

__all__ = [
    "KNOWN_FINGERPRINTS", "BackupStore", "FileStamp", "SaveResult", "check_editable",
    "fingerprint", "game_running", "safe_write", "stamp",
]

GAME_IMAGE_PREFIX = "woth2"

ProcessLister = Callable[[], list[str]]


# ---------------------------------------------------------------- game running
def _list_processes() -> list[str]:
    """Image names of running processes (Windows only; empty list elsewhere or on failure)."""
    if os.name != "nt":
        return []
    try:
        out = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True,
            timeout=15, check=False, stdin=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,  # no console flash from the exe
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    names = []
    for line in out.splitlines():
        line = line.strip()
        if line.startswith('"'):
            names.append(line[1:].split('"', 1)[0])
    return names


def game_running(lister: ProcessLister | None = None) -> bool:
    """True when a process whose image name starts with ``WOTH2`` (any case) is running."""
    try:
        names = (lister or _list_processes)()
    except Exception:  # noqa: BLE001 - never block on a broken lister
        return False
    return any(n.lower().startswith(GAME_IMAGE_PREFIX) for n in names)


# ---------------------------------------------------------------- stamps
@dataclass(frozen=True)
class FileStamp:
    size: int
    mtime_ns: int
    sha1: str


def stamp(path: str | os.PathLike) -> FileStamp:
    p = Path(path)
    data = p.read_bytes()
    st = p.stat()
    return FileStamp(len(data), st.st_mtime_ns, hashlib.sha1(data).hexdigest())


# ---------------------------------------------------------------- fingerprint
def _world_chunks(save: SaveFile) -> list[tuple[str, WorldChunk]]:
    out = []
    for name in save.names():
        if "World_0/" not in name:
            continue
        out.append((name, WorldChunk.parse(save.read(name))))
    return out


def fingerprint(save: SaveFile) -> dict:
    """Stable structural facts of a save plus a ``digest`` of them.

    Only things that do not change with gameplay: container version, chunk names, each world
    chunk's ordered (section hash, section version) list, and the population layout facts.
    """
    top_version = int.from_bytes(save.header[8:12], "little")
    worlds: dict[str, list[list[int]]] = {}
    populations: dict[str, dict] = {}
    for name, wc in _world_chunks(save):
        worlds[name] = [[s.hash, s.version] for s in wc.sections]
        if any(s.hash == POPULATION for s in wc.sections):
            pop = Population.parse(wc.get(POPULATION).data)
            populations[name] = {"group_count_present": pop.group_count > 0,
                                 "animal_record_size": ANIMAL_SIZE}
    stable = {
        "top_version": top_version,
        "chunk_names": sorted(save.names()),
        "world_sections": worlds,
        "populations": populations,
    }
    canon = json.dumps(stable, sort_keys=True, separators=(",", ":"))
    return {**stable, "digest": hashlib.sha1(canon.encode()).hexdigest()}


# To add a newly seen (verified-good) game version: run
#   python -c "import sys; from woh2save.container import SaveFile; from woh2editor.safety import
#   fingerprint; print(fingerprint(SaveFile.load(sys.argv[1]))['digest'])" <SaveData.nrgs>
# on a save the game itself wrote, confirm the game loads our edits of that format, then add the
# digest to the set below.
KNOWN_FINGERPRINTS: set[str] = {
    "a68d2e16b842681e4463002d66e5bc52afebfbc3",  # all five fixture saves
}


# ---------------------------------------------------------------- editability
def check_editable(save_bytes: bytes) -> tuple[bool, str]:
    """(True, "") only when this exact format is understood and round-trips perfectly."""
    data = bytes(save_bytes)
    try:
        save = SaveFile.load(data)
    except Exception:  # noqa: BLE001
        return False, ("The editor could not read this file as a Way of the Hunter 2 save "
                       "- opened read-only.")
    try:
        if save.to_bytes() != data:
            return False, ("This save is laid out differently from what the editor expects "
                           "- opened read-only.")
        if save.verify():
            return False, ("This save failed its integrity checks (it may be damaged) "
                           "- opened read-only.")
        for name, wc in _world_chunks(save):
            for s in wc.sections:
                if s.hash != POPULATION:
                    continue
                pop = Population.parse(s.data)
                if pop.to_bytes() != s.data:
                    return False, ("The animal data in this save isn't fully understood by the "
                                   f"editor (map {name.rsplit('/', 1)[-1]}) - opened read-only.")
        digest = fingerprint(save)["digest"]
    except Exception:  # noqa: BLE001
        return False, ("The animal data in this save isn't fully understood by the editor "
                       "- opened read-only.")
    if digest not in KNOWN_FINGERPRINTS:
        return False, ("This save's format (game version) isn't one the editor knows "
                       f"yet, so it opened read-only. Format code to report: {digest[:12]}")
    return True, ""


# ---------------------------------------------------------------- backups
_LABEL_BAD = re.compile(r"[^A-Za-z0-9_-]")
_NAME_RE = re.compile(r"^(\d{8}-\d{6})(?:_([A-Za-z0-9_-]*?))?(?:-(\d+))?\.nrgs$")


def _label_of(name: str) -> str:
    stem = name[:-5] if name.endswith(".nrgs") else name
    if len(stem) > 15 and stem[15] == "_":
        label = stem[16:]
    else:
        label = ""
    return re.sub(r"-\d+$", "", label) if label else ""


class BackupStore:
    """``<root>/<save account or file stem>/<YYYYmmdd-HHMMSS>[_label].nrgs``."""

    def __init__(self, root: str | os.PathLike | None = None) -> None:
        self.root = Path(root) if root is not None else app_data_dir() / "backups"

    @staticmethod
    def _subfolder_name(save_path: Path) -> str:
        parent = save_path.resolve().parent.name
        if parent.startswith("Account_"):
            return parent
        return _LABEL_BAD.sub("_", save_path.stem) or "save"

    def _dir_for(self, save_path: str | os.PathLike) -> Path:
        return self.root / self._subfolder_name(Path(save_path))

    def backup(self, path: str | os.PathLike, label: str = "") -> Path:
        """Copy ``path`` into the store (never overwriting) and return the backup path."""
        src = Path(path)
        d = self._dir_for(src)
        d.mkdir(parents=True, exist_ok=True)
        base = datetime.now().strftime("%Y%m%d-%H%M%S")
        clean = _LABEL_BAD.sub("", label.replace(" ", "_"))
        if clean:
            base += "_" + clean
        n = 0
        while True:
            dest = d / (f"{base}.nrgs" if n == 0 else f"{base}-{n}.nrgs")
            try:
                with open(dest, "xb") as out, open(src, "rb") as f:
                    shutil.copyfileobj(f, out)
                    out.flush()
                    os.fsync(out.fileno())
                break
            except FileExistsError:
                n += 1
        return dest

    def list(self, save_path: str | os.PathLike | None = None) -> list[dict]:
        """Backups newest first: ``{id, path, created, size, label}``.

        With ``save_path`` only that save's folder is listed, otherwise every folder.
        """
        dirs = ([self._dir_for(save_path)] if save_path is not None
                else sorted(p for p in self.root.glob("*") if p.is_dir()))
        items = []
        for d in dirs:
            if not d.is_dir():
                continue
            for p in d.glob("*.nrgs"):
                if not p.is_file():
                    continue
                st = p.stat()
                items.append({
                    "id": p.name, "path": str(p), "size": st.st_size,
                    "created": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
                    "label": _label_of(p.name), "_mtime": st.st_mtime_ns,
                })
        items.sort(key=lambda i: (i["_mtime"], i["id"]), reverse=True)
        for i in items:
            del i["_mtime"]
        return items

    def _find(self, backup_id: str, target: str | os.PathLike | None) -> Path:
        if backup_id != Path(backup_id).name or not backup_id.endswith(".nrgs"):
            raise ValueError("That backup id is not valid.")
        dirs = ([self._dir_for(target)] if target is not None
                else [p for p in self.root.glob("*") if p.is_dir()])
        for d in dirs:
            p = d / backup_id
            if p.is_file():
                return p
        raise ValueError("That backup no longer exists.")

    def restore(self, backup_id: str, target: str | os.PathLike) -> dict:
        """Back up ``target`` (label ``before-restore``) then copy the backup over it."""
        src = self._find(backup_id, target)
        tgt = Path(target)
        safety = self.backup(tgt, "before-restore") if tgt.exists() else None
        fd, tmp = tempfile.mkstemp(prefix=".woh2restore-", dir=str(tgt.resolve().parent))
        try:
            with os.fdopen(fd, "wb") as out, open(src, "rb") as f:
                shutil.copyfileobj(f, out)
                out.flush()
                os.fsync(out.fileno())
            os.replace(tmp, tgt)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        now = time.time()
        os.utime(tgt, (now, now))
        return {"restored_from": str(src), "safety_backup": str(safety) if safety else None}

    def prune(self, keep: int = 20, save_path: str | os.PathLike | None = None) -> list[Path]:
        """Delete the oldest backups beyond ``keep`` per save folder; returns deleted paths.

        Never deletes the newest backup, nor a ``before-restore`` backup younger than a day.
        """
        keep = max(keep, 1)
        dirs = ([self._dir_for(save_path)] if save_path is not None
                else sorted(p for p in self.root.glob("*") if p.is_dir()))
        deleted: list[Path] = []
        now = time.time()
        for d in dirs:
            files = []
            for p in d.glob("*.nrgs"):
                if p.is_file():
                    st = p.stat()
                    files.append((st.st_mtime_ns, p.name, p, st.st_mtime))
            files.sort(reverse=True)
            for _m, name, p, mtime in files[keep:]:
                if p == files[0][2]:
                    continue
                if _label_of(name) == "before-restore" and now - mtime < 86400:
                    continue
                try:
                    p.unlink()
                    deleted.append(p)
                except OSError:
                    pass
        return deleted


# ---------------------------------------------------------------- safe write
@dataclass
class SaveResult:
    ok: bool
    path: str
    backup: str | None = None
    bytes_written: int = 0
    new_stamp: FileStamp | None = None
    problems: list[str] = field(default_factory=list)


def _self_check(data: bytes) -> list[str]:
    try:
        sf = SaveFile.load(data)
        probs = list(sf.verify())
        if probs:
            return [f"Self-check failed: {p}" for p in probs[:5]]
        for name, wc in _world_chunks(sf):
            for s in wc.sections:
                if s.hash == POPULATION:
                    pop = Population.parse(s.data)
                    probs += [f"{name}: {p}" for p in pop.validate()]
        return [f"Self-check failed: {p}" for p in probs[:5]]
    except Exception as exc:  # noqa: BLE001
        return [f"Self-check failed: the edited save could not be read back ({exc})."]


def safe_write(
    path: str | os.PathLike,
    data: bytes,
    opened_stamp: FileStamp,
    backups: BackupStore,
    game_running: Callable[[], bool] = game_running,
) -> SaveResult:
    """Write ``data`` over ``path`` through the full safety pipeline (see CONTRACTS.md)."""
    p = Path(path)
    res = SaveResult(ok=False, path=str(p))

    def refuse(msg: str) -> SaveResult:
        res.problems.append(msg)
        return res

    try:
        # 1. game running
        if game_running():
            return refuse("Way of the Hunter 2 is running. Close the game, then save again.")
        # 2. file changed since opened
        try:
            current = stamp(p)
        except OSError as exc:
            return refuse(f"The save file can't be read ({exc}).")
        # Compare content only: Steam Cloud / AV scanners can touch mtime without changing bytes.
        if (current.size, current.sha1) != (opened_stamp.size, opened_stamp.sha1):
            return refuse("The game saved since you opened it - reload the save, then redo "
                          "your edits.")
        # 3. backup
        data = bytes(data)
        bkp = backups.backup(p, "pre-edit")
        res.backup = str(bkp)
        # 4. self-check
        probs = _self_check(data)
        if probs:
            res.problems.extend(probs)
            return res
        # 5. atomic write
        fd, tmp = tempfile.mkstemp(prefix=".woh2edit-", dir=str(p.resolve().parent))
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, p)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        # 6. mtime to now
        now = time.time()
        os.utime(p, (now, now))
        # 7. new stamp
        res.new_stamp = stamp(p)
        res.bytes_written = len(data)
        res.ok = True
        try:
            backups.prune()
        except Exception:  # noqa: BLE001 - pruning is housekeeping only
            pass
        return res
    except Exception as exc:  # noqa: BLE001
        res.ok = False
        res.bytes_written = 0
        res.new_stamp = None
        return refuse(f"The save was not written ({exc}). Your original file is untouched.")
