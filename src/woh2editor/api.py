"""EditorApi: JSON API shared by the pywebview and dev-server transports (view + edit + save)."""
from __future__ import annotations

import base64
import importlib
from pathlib import Path

from woh2save.edits import MapEditor

from . import paths, setup
from .calibration import (
    MapCalibration,
    builtin_maps_dir,
    load_calibrations,
    override_dir,
    save_override,
)
from .session import EditSession
from .species import common_name

SETUP_MAP = "Game_0/World_0/Map01"          # New Laurentia, the default for a new picture


def _m(cm: float) -> float:
    return round(cm / 100.0, 2)


class _MapData:
    def __init__(self, chunk: str, editor: MapEditor) -> None:
        self.chunk = chunk
        self.editor = editor
        pop = editor.pop
        self.herd_by_index = {h.index: h for h in pop.herds}
        self.herd_rows: list[dict] = []
        for h in pop.herds:
            if not h.members:
                continue
            members = [pop.animal(m) for m in h.members]
            f = sum(pop.sex(a) == "F" for a in members)
            fit = sum(a.quality for a in members) / len(members)
            self.herd_rows.append({
                "mean_fitness": round(fit, 4),
                "index": h.index, "species": pop.species_name(members[0]),
                "size": len(members), "F": f, "M": len(members) - f,
                "juvenile": sum(a.flag == 0 for a in members), "type": editor.herd_type(h),
                "x_cm": h.transform.location[0], "y_cm": h.transform.location[1]})
        self.species = editor.species_counts()


def _safety():
    """The safe-save module, or None when it is not available (imported lazily)."""
    try:
        return importlib.import_module("woh2editor.safety")
    except ImportError:
        return None


def _field(obj, name, default=None):
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


class EditorApi:
    def __init__(self, first_run: bool = False) -> None:
        self._first_run = first_run             # offer the setup dialog until it was done once
        self._path: str | None = None
        self._session: EditSession | None = None
        self._stamp = None                      # safety.FileStamp of the file as opened/saved
        self._maps: dict[str, tuple[int, _MapData]] = {}
        self._cals: dict[str, MapCalibration] | None = None

    # ---------------------------------------------------------------- internals
    def _calibrations(self) -> dict[str, MapCalibration]:
        if self._cals is None:
            self._cals = load_calibrations([builtin_maps_dir(), override_dir()])
        return self._cals

    def _need_session(self) -> EditSession:
        if self._session is None:
            raise RuntimeError("no save is open")
        return self._session

    def _map(self, chunk: str) -> _MapData:
        sess = self._need_session()
        cached = self._maps.get(chunk)
        if cached is None or cached[0] != sess.revision:
            cached = (sess.revision, _MapData(chunk, sess.editor(chunk)))
            self._maps[chunk] = cached
        return cached[1]

    def _image_file(self, cal: MapCalibration | None) -> Path | None:
        if cal is None or not cal.image:
            return None
        bases = [paths.app_data_dir()]
        if not paths.is_frozen():               # source checkout: also look in ./local
            bases.append(paths.repo_root())
        for base in bases:
            p = base / cal.image
            if p.is_file():
                return p
        return None

    def _display(self, chunk: str) -> str:
        cal = self._calibrations().get(chunk)
        return cal.display_name if cal else chunk.rsplit("/", 1)[-1]

    # ---------------------------------------------------------------- API
    def default_save_path(self) -> str | None:
        remembered = setup.load_settings().get("save_path")
        if remembered and Path(remembered).is_file():
            return str(remembered)
        return paths.default_save_path()

    # ---------------------------------------------------------------- first-run setup
    def _builtin_maps(self) -> dict[str, MapCalibration]:
        """The shipped calibrations: the maps a user can supply a picture for."""
        return load_calibrations([builtin_maps_dir()])

    def _setup_row(self, chunk: str, builtin: MapCalibration) -> dict:
        cal = self._calibrations().get(chunk) or builtin
        has_image = self._image_file(cal) is not None
        return {"chunk": chunk, "display_name": cal.display_name, "has_image": has_image,
                "image_size": list(cal.image_size) if has_image else None}

    def setup_status(self) -> dict:
        return {"needed": self._first_run and not setup.load_settings().get("setup_done"),
                "save_path": self.default_save_path(),
                "auto_save_path": paths.default_save_path(),
                "maps": [self._setup_row(c, cal)
                         for c, cal in sorted(self._builtin_maps().items())]}

    def set_map_image(self, path: str, chunk: str = SETUP_MAP) -> dict:
        builtin = self._builtin_maps().get(chunk)
        if builtin is None:
            raise ValueError(f"No map picture can be set for {chunk!r}")
        cal = setup.import_map_image(path, builtin)
        self._calibrations()[chunk] = cal
        return {"has_image": True, "image_size": list(cal.image_size)}

    def finish_setup(self, save_path: str | None = None) -> dict:
        changes: dict = {"setup_done": True}
        text = str(save_path or "").strip().strip('"')
        if text:
            chosen = Path(text)
            if not chosen.is_file():
                raise ValueError(f"Save file not found: {chosen}")
            auto = paths.default_save_path()
            # do not pin the auto-found save, so a newer account is still picked up later
            same = auto is not None and chosen.resolve() == Path(auto).resolve()
            changes["save_path"] = None if same else str(chosen)
        setup.save_settings(**changes)
        return {"save_path": self.default_save_path()}

    def open_save(self, path: str) -> dict:
        return self._open(str(path), 0)

    def _open(self, path: str, rev_start: int) -> dict:
        safety = _safety()
        stamp = safety.stamp(path) if safety is not None else None   # before reading the file
        sess = EditSession(path)
        sess.revision = rev_start
        if safety is None:
            sess.read_only, sess.read_only_reason = True, "safety module unavailable"
        else:
            ok, reason = safety.check_editable(sess.save_bytes())
            if not ok:
                sess.read_only, sess.read_only_reason = True, str(reason or "unknown save format")
        self._path, self._session, self._stamp, self._maps = path, sess, stamp, {}
        out = []
        for name in sess.chunks:
            md = self._map(name)
            out.append({"chunk": name, "display_name": self._display(name),
                        "animals": len(md.editor.pop.animals), "herds": len(md.herd_rows),
                        "calibrated": name in self._calibrations()})
        return {"path": path, "maps": out, "rev": sess.revision, "read_only": sess.read_only,
                "read_only_reason": sess.read_only_reason}

    def get_map(self, chunk: str) -> dict:
        md = self._map(chunk)
        cal = self._calibrations().get(chunk)
        herds = []
        per_species: dict[str, int] = {}
        for r in md.herd_rows:
            per_species[r["species"]] = per_species.get(r["species"], 0) + 1
            img = None
            if cal:
                img = [round(v, 1) for v in cal.world_to_image(r["x_cm"], r["y_cm"])]
            herds.append({"index": r["index"], "species": r["species"],
                          "name": common_name(r["species"]), "size": r["size"],
                          "F": r["F"], "M": r["M"], "juvenile": r["juvenile"],
                          "type": r["type"], "mean_fitness": r["mean_fitness"],
                          "x_m": _m(r["x_cm"]), "y_m": _m(r["y_cm"]), "img": img})
        species = [{"key": k, "name": common_name(k), "F": c["F"], "M": c["M"],
                    "juvenile": c["juvenile"], "total": c["total"],
                    "herds": per_species.get(k, 0)}
                   for k, c in sorted(md.species.items(), key=lambda kv: -kv[1]["total"])]
        return {
            "chunk": chunk, "display_name": self._display(chunk),
            "image_size": list(cal.image_size) if cal else None,
            "has_image": self._image_file(cal) is not None,
            "calibration": ({"cm_per_px": cal.cm_per_px, "origin_px": list(cal.origin_px)}
                            if cal else None),
            "species": species, "herds": herds}

    def get_player(self, chunk: str) -> dict | None:
        p = self._need_session().get_player(chunk)
        if p is None:
            return None
        cal = self._calibrations().get(chunk)
        img = [round(v, 1) for v in cal.world_to_image(p.x, p.y)] if cal else None
        return {"x_m": _m(p.x), "y_m": _m(p.y), "z_m": _m(p.z),
                "yaw_deg": round(p.yaw_deg, 1), "img": img}

    def get_map_image(self, chunk: str) -> str | None:
        f = self._image_file(self._calibrations().get(chunk))
        if f is None:
            return None
        mime = "image/jpeg" if f.suffix.lower() in (".jpg", ".jpeg") else "image/png"
        return f"data:{mime};base64," + base64.b64encode(f.read_bytes()).decode("ascii")

    def get_animal_points(self, chunk: str) -> list:
        md = self._map(chunk)
        cal = self._calibrations().get(chunk)
        if cal is None:
            return []
        pop = md.editor.pop
        herd_of = {m: h.index for h in pop.herds for m in h.members}
        pts = []
        for a in pop.animals:
            x, y, _ = a.transform.location
            px, py = cal.world_to_image(x, y)
            pts.append([a.id, herd_of.get(a.id, -1), round(px, 1), round(py, 1)])
        return pts

    def get_herd(self, chunk: str, index: int) -> dict:
        md = self._map(chunk)
        h = md.herd_by_index.get(int(index))
        if h is None or not h.members:
            raise ValueError(f"no herd {index} on {chunk}")
        pop = md.editor.pop
        health = {e.animal_id: e for e in pop.health}
        members = []
        for mid in h.members:
            a = pop.animal(mid)
            he = health.get(mid)
            vals = he.part_values() if he else []
            x, y, z = a.transform.location
            members.append({
                "id": a.id, "sex": pop.sex(a), "juvenile": a.flag == 0, "flag": a.flag,
                "age": a.age, "quality": a.quality,
                "fitness": a.quality, "seed": a.seed,
                "wounded": bool(he and he.wounded),
                "min_health": float(min(vals)) if vals else 1.0,
                "x_m": _m(x), "y_m": _m(y), "z_m": _m(z), "leader": mid == h.members[0]})
        sp = pop.species_name(pop.animal(h.members[0]))
        x, y, z = h.transform.location
        return {"index": h.index, "species": sp, "name": common_name(sp),
                "type": md.editor.herd_type(h), "leader": h.members[0],
                "mean_fitness": round(sum(m["fitness"] for m in members) / len(members), 4),
                "x_m": _m(x), "y_m": _m(y), "z_m": _m(z), "members": members}

    def set_calibration(self, chunk: str, cm_per_px: float, origin_x_px: float,
                        origin_y_px: float) -> dict:
        cal = self._calibrations().get(chunk)
        if cal is None:
            raise ValueError(f"map {chunk!r} has no calibration")
        if not float(cm_per_px) > 0:
            raise ValueError("cm_per_px must be positive")
        new = cal.with_linear(cm_per_px, origin_x_px, origin_y_px)
        save_override(new)
        self._calibrations()[chunk] = new
        return {"cm_per_px": new.cm_per_px, "origin_px": list(new.origin_px)}


    # ---------------------------------------------------------------- M2: state
    def _newest_save(self) -> tuple[bool, str | None]:
        """(is the open file the newest save of its SaveGames tree, newest path).  Files outside
        a ``SaveGames/Account_*/SaveData.nrgs`` tree count as newest."""
        if self._path is None:
            return True, None
        p = Path(self._path)
        if p.parent.parent.name != "SaveGames" or not p.parent.name.startswith("Account_"):
            return True, None
        try:
            found = [(q.stat().st_mtime_ns, q) for q in p.parent.parent.glob(
                "Account_*/SaveData.nrgs") if q.is_file()]
            if not found:
                return True, None
            mtime, newest = max(found, key=lambda t: t[0])
            mine = p.stat().st_mtime_ns
            same = newest.resolve() == p.resolve()
            return (same or mine >= mtime), str(newest)
        except OSError:
            return True, None

    def get_state(self) -> dict:
        sess = self._need_session()
        newest, newest_path = self._newest_save()
        return {"path": self._path, "rev": sess.revision, "dirty": sess.dirty,
                "read_only": sess.read_only, "read_only_reason": sess.read_only_reason,
                "can_undo": sess.can_undo and not sess.read_only,
                "can_redo": sess.can_redo and not sess.read_only,
                "changes": sess.changes(), "is_newest_save": newest,
                "newest_save_path": newest_path}

    # ---------------------------------------------------------------- M2: edits
    def _result(self, chunk: str | None, res: dict) -> dict:
        sess = self._need_session()
        out: dict = {"rev": sess.revision, "change": res["change"]}
        chunk = chunk or res["change"].get("chunk")
        if chunk:
            out["map"] = self.get_map(chunk)
            if res.get("herd") is not None:
                out["herd"] = self.get_herd(chunk, res["herd"])
        return out

    def heal(self, chunk: str, rev: int, scope: str, target=None) -> dict:
        return self._result(chunk, self._need_session().heal(chunk, rev, scope, target))

    def add_animals(self, chunk: str, rev: int, herd: int, specs: list) -> dict:
        return self._result(chunk, self._need_session().add_animals(chunk, rev, herd, specs))

    def quick_add(self, chunk: str, rev: int, herd: int, females: int, males: int,
                  juveniles: int) -> dict:
        return self._result(chunk, self._need_session().quick_add(
            chunk, rev, herd, females, males, juveniles))

    def remove_animals(self, chunk: str, rev: int, ids: list) -> dict:
        return self._result(chunk, self._need_session().remove_animals(chunk, rev, ids))

    def set_leader(self, chunk: str, rev: int, herd: int, animal_id: int) -> dict:
        return self._result(chunk, self._need_session().set_leader(
            chunk, rev, herd, animal_id))

    def move_herd(self, chunk: str, rev: int, herd: int, dx_m: float, dy_m: float,
                  dz_m: float = 0) -> dict:
        return self._result(chunk, self._need_session().move_herd(
            chunk, rev, herd, dx_m, dy_m, dz_m))

    def set_stats(self, chunk: str, rev: int, ids: list, fitness=None, age=None) -> dict:
        return self._result(chunk, self._need_session().set_stats(
            chunk, rev, ids, fitness, age))

    def set_herd_fitness(self, chunk: str, rev: int, herd: int, value=None, low=None,
                         high=None, ids=None) -> dict:
        return self._result(chunk, self._need_session().set_herd_fitness(
            chunk, rev, herd, value, low, high, ids))

    def grow_species(self, chunk: str, rev: int, species: str, mode: str, value,
                     include=None, mix: str = "herd") -> dict:
        return self._result(chunk, self._need_session().grow_species(
            chunk, rev, species, mode, value, include, mix))

    def preview_grow(self, chunk: str, species: str, mode: str, value, include=None) -> dict:
        return self._need_session().preview_grow(chunk, species, mode, value, include)

    def preview_population(self, chunk: str, op: str, species, params: dict) -> dict:
        return self._need_session().preview_population(chunk, op, species, params)

    def apply_population(self, chunk: str, rev: int, op: str, species, params: dict) -> dict:
        return self._result(chunk, self._need_session().apply_population(
            chunk, rev, op, species, params))

    def get_species_summary(self, chunk: str) -> list:
        self._need_session()
        return self._need_session().get_species_summary(chunk)

    def undo(self, rev: int) -> dict:
        return self._result(None, self._need_session().undo(rev))

    def redo(self, rev: int) -> dict:
        return self._result(None, self._need_session().redo(rev))

    def discard_all(self, rev: int) -> dict:
        sess = self._need_session()
        res = sess.discard_all(rev)
        return {"rev": sess.revision, "change": res["change"],
                "state": self.get_state()}

    # ---------------------------------------------------------------- M2: save / backups
    def _backups(self, safety):
        # BackupStore(root=None) -> <app data>/backups/<account folder>/...
        return safety.BackupStore()

    def save(self, rev: int) -> dict:
        sess = self._need_session()
        sess._require_editable()
        sess._check_rev(rev)
        safety = _safety()
        if safety is None:
            raise ValueError("Saving is unavailable: the safe-save module is missing")
        if not sess.dirty:
            raise ValueError("There are no unsaved changes to save")
        data = sess.save_bytes()
        res = safety.safe_write(self._path, data, self._stamp, self._backups(safety))
        if not _field(res, "ok", False):
            problems = list(_field(res, "problems", None) or []) or ["The save was not written."]
            raise ValueError(" ".join(problems))
        self._stamp = _field(res, "new_stamp") or safety.stamp(self._path)
        sess.mark_saved(data)
        backup = _field(res, "backup")
        return {"ok": True, "path": self._path,
                "backup": str(backup) if backup is not None else None,
                "bytes_written": _field(res, "bytes_written", len(data)),
                "problems": list(_field(res, "problems", None) or [])}

    def list_backups(self) -> list:
        self._need_session()
        safety = _safety()
        if safety is None:
            return []
        out = []
        for b in self._backups(safety).list(self._path):
            created = _field(b, "created")
            out.append({"id": _field(b, "id"), "path": str(_field(b, "path")),
                        "created": created if isinstance(created, (str, int, float, type(None)))
                        else str(created),
                        "size": _field(b, "size"), "label": _field(b, "label", "")})
        return out

    def restore_backup(self, id: str) -> dict:
        sess = self._need_session()
        safety = _safety()
        if safety is None:
            raise ValueError("Restoring is unavailable: the safe-save module is missing")
        if safety.game_running():
            raise ValueError("Close Way of the Hunter 2 before restoring a backup")
        store = self._backups(safety)
        match = next((b for b in store.list(self._path) if str(_field(b, "id")) == str(id)), None)
        if match is None:
            raise ValueError(f"No backup with id {id!r}")
        res = store.restore(id, self._path)          # takes its own "before-restore" backup
        safety_backup = _field(res, "safety_backup") if not isinstance(res, dict) \
            else res.get("safety_backup")
        self._open(self._path, sess.revision + 1)       # reload; old revisions go stale
        return {"ok": True, "restored_from": str(_field(match, "path")),
                "safety_backup": str(safety_backup)}


__all__ = ["EditorApi"]
