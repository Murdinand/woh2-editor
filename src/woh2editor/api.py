"""EditorApi: read-only JSON API shared by the pywebview and dev-server transports."""
from __future__ import annotations

import base64
from pathlib import Path

from woh2save.container import SaveFile
from woh2save.edits import MapEditor
from woh2save.world import POPULATION, WorldChunk

from . import paths
from .calibration import MapCalibration, load_calibrations, override_dir, save_override
from .species import common_name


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
            self.herd_rows.append({
                "index": h.index, "species": pop.species_name(members[0]),
                "size": len(members), "F": f, "M": len(members) - f,
                "juvenile": sum(a.flag == 0 for a in members), "type": editor.herd_type(h),
                "x_cm": h.transform.location[0], "y_cm": h.transform.location[1]})
        self.species = editor.species_counts()


class EditorApi:
    def __init__(self) -> None:
        self._path: str | None = None
        self._save: SaveFile | None = None
        self._maps: dict[str, _MapData] = {}
        self._cals: dict[str, MapCalibration] | None = None

    # ---------------------------------------------------------------- internals
    def _calibrations(self) -> dict[str, MapCalibration]:
        if self._cals is None:
            self._cals = load_calibrations([paths.repo_root() / "maps", override_dir()])
        return self._cals

    def _need_save(self) -> SaveFile:
        if self._save is None:
            raise RuntimeError("no save is open")
        return self._save

    def _map(self, chunk: str) -> _MapData:
        md = self._maps.get(chunk)
        if md is None:
            save = self._need_save()
            if chunk not in save.names():
                raise ValueError(f"unknown map chunk {chunk!r}")
            md = self._maps[chunk] = _MapData(chunk, MapEditor(save, chunk))
        return md

    def _image_file(self, cal: MapCalibration | None) -> Path | None:
        if cal is None or not cal.image:
            return None
        for base in (paths.app_data_dir(), paths.repo_root()):
            p = base / cal.image
            if p.is_file():
                return p
        return None

    def _display(self, chunk: str) -> str:
        cal = self._calibrations().get(chunk)
        return cal.display_name if cal else chunk.rsplit("/", 1)[-1]

    # ---------------------------------------------------------------- API
    def default_save_path(self) -> str | None:
        return paths.default_save_path()

    def open_save(self, path: str) -> dict:
        path = str(path)
        save = SaveFile.load(path)
        maps_data: dict[str, _MapData] = {}
        out = []
        for name in save.names():
            try:
                has_pop = WorldChunk.parse(save.read(name)).get(POPULATION) is not None
            except Exception:  # noqa: BLE001 - non-world chunks
                continue
            if not has_pop:
                continue
            md = _MapData(name, MapEditor(save, name))
            maps_data[name] = md
            out.append({"chunk": name, "display_name": self._display(name),
                        "animals": len(md.editor.pop.animals), "herds": len(md.herd_rows),
                        "calibrated": name in self._calibrations()})
        self._path, self._save, self._maps = path, save, maps_data
        return {"path": path, "maps": out}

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
                          "type": r["type"], "x_m": _m(r["x_cm"]), "y_m": _m(r["y_cm"]),
                          "img": img})
        species = [{"key": k, "name": common_name(k), "F": c["F"], "M": c["M"],
                    "juvenile": c["juvenile"], "total": c["total"],
                    "herds": per_species.get(k, 0)}
                   for k, c in sorted(md.species.items(), key=lambda kv: -kv[1]["total"])]
        return {
            "chunk": chunk, "display_name": self._display(chunk),
            "image_size": list(cal.image_size) if cal else None,
            "has_image": self._image_file(cal) is not None,
            "calibration": ({"half_extent_cm": cal.half_extent_cm,
                             "center_offset_cm": list(cal.center_offset_cm)} if cal else None),
            "species": species, "herds": herds}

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
                "age": a.age, "quality": a.quality, "seed": a.seed,
                "wounded": bool(he and he.wounded),
                "min_health": float(min(vals)) if vals else 1.0,
                "x_m": _m(x), "y_m": _m(y), "z_m": _m(z), "leader": mid == h.members[0]})
        sp = pop.species_name(pop.animal(h.members[0]))
        x, y, z = h.transform.location
        return {"index": h.index, "species": sp, "name": common_name(sp),
                "type": md.editor.herd_type(h), "leader": h.members[0],
                "x_m": _m(x), "y_m": _m(y), "z_m": _m(z), "members": members}

    def set_calibration(self, chunk: str, half_extent_cm: float, ox_cm: float,
                        oy_cm: float) -> dict:
        cal = self._calibrations().get(chunk)
        if cal is None:
            raise ValueError(f"map {chunk!r} has no calibration")
        if not float(half_extent_cm) > 0:
            raise ValueError("half_extent_cm must be positive")
        new = cal.with_extent(half_extent_cm, ox_cm, oy_cm)
        save_override(new)
        self._calibrations()[chunk] = new
        return {"half_extent_cm": new.half_extent_cm,
                "center_offset_cm": list(new.center_offset_cm)}


__all__ = ["EditorApi"]
