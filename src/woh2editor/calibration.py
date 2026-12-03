"""Map calibration: world (cm) <-> map image pixels."""
from __future__ import annotations

import json
from dataclasses import dataclass, replace
from pathlib import Path

from .paths import app_data_dir

__all__ = ["MapCalibration", "load_calibrations", "override_dir", "save_override"]


@dataclass
class MapCalibration:
    map_chunk: str
    display_name: str
    image: str
    image_size: tuple[int, int]
    orientation: str
    half_extent_cm: float
    center_offset_cm: tuple[float, float]
    slug: str = ""

    def world_to_image(self, x: float, y: float) -> tuple[float, float]:
        """World cm -> pixel (x_right_y_down: image y grows with world y)."""
        w, h = self.image_size
        ox, oy = self.center_offset_cm
        e = self.half_extent_cm
        return ((x - ox + e) / (2 * e) * w, (y - oy + e) / (2 * e) * h)

    def image_to_world(self, px: float, py: float) -> tuple[float, float]:
        w, h = self.image_size
        ox, oy = self.center_offset_cm
        e = self.half_extent_cm
        return (px / w * 2 * e - e + ox, py / h * 2 * e - e + oy)

    def with_extent(self, half_extent_cm: float, ox_cm: float, oy_cm: float) -> MapCalibration:
        return replace(self, half_extent_cm=float(half_extent_cm),
                       center_offset_cm=(float(ox_cm), float(oy_cm)))

    def to_json(self) -> dict:
        return {"map_chunk": self.map_chunk, "display_name": self.display_name,
                "image": self.image, "image_size": list(self.image_size),
                "orientation": self.orientation, "half_extent_cm": self.half_extent_cm,
                "center_offset_cm": list(self.center_offset_cm)}


def _from_json(d: dict, slug: str) -> MapCalibration:
    if d.get("orientation", "x_right_y_down") != "x_right_y_down":
        raise ValueError(f"unsupported orientation {d.get('orientation')!r}")
    e = float(d["half_extent_cm"])
    if e <= 0:
        raise ValueError("half_extent_cm must be positive")
    ox, oy = d["center_offset_cm"]
    w, h = d["image_size"]
    return MapCalibration(
        map_chunk=d["map_chunk"], display_name=d.get("display_name") or d["map_chunk"],
        image=d.get("image", ""), image_size=(int(w), int(h)),
        orientation=d.get("orientation", "x_right_y_down"), half_extent_cm=e,
        center_offset_cm=(float(ox), float(oy)), slug=slug)


def load_calibrations(dirs: list[Path]) -> dict[str, MapCalibration]:
    """Read ``*.json`` from each dir in order; later dirs override earlier ones per map chunk.
    Unreadable / invalid files are skipped.  Key = map_chunk."""
    out: dict[str, MapCalibration] = {}
    for d in dirs:
        d = Path(d)
        if not d.is_dir():
            continue
        for f in sorted(d.glob("*.json")):
            try:
                cal = _from_json(json.loads(f.read_text(encoding="utf-8")), f.stem)
            except (OSError, ValueError, KeyError, TypeError):
                continue
            out[cal.map_chunk] = cal
    return out


def override_dir() -> Path:
    return app_data_dir() / "calibration"


def save_override(cal: MapCalibration) -> Path:
    """Persist ``cal`` as ``<app data>/calibration/<slug>.json``."""
    d = override_dir()
    d.mkdir(parents=True, exist_ok=True)
    slug = cal.slug or cal.map_chunk.rsplit("/", 1)[-1].lower()
    p = d / f"{slug}.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(cal.to_json(), indent=2), encoding="utf-8")
    tmp.replace(p)
    return p
