"""Map calibration: world (cm) <-> map image pixels (linear; amended in M1-D)."""
from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from pathlib import Path

from .paths import app_data_dir

__all__ = ["MapCalibration", "builtin_maps_dir", "load_calibrations", "override_dir",
           "save_override"]


@dataclass
class MapCalibration:
    """Linear calibration: ``px = x_cm / cm_per_px + origin_px[0]`` (same for y)."""

    map_chunk: str
    display_name: str
    image: str
    image_size: tuple[int, int]
    orientation: str
    cm_per_px: float
    origin_px: tuple[float, float]
    slug: str = ""
    meta: dict = field(default_factory=dict)  # calibrated_from, accuracy_note, ... (passed through)

    def world_to_image(self, x: float, y: float) -> tuple[float, float]:
        """World cm -> pixel (x_right_y_down: image y grows with world y)."""
        return (x / self.cm_per_px + self.origin_px[0], y / self.cm_per_px + self.origin_px[1])

    def image_to_world(self, px: float, py: float) -> tuple[float, float]:
        return ((px - self.origin_px[0]) * self.cm_per_px,
                (py - self.origin_px[1]) * self.cm_per_px)

    def with_linear(self, cm_per_px: float, ox_px: float, oy_px: float) -> MapCalibration:
        return replace(self, cm_per_px=float(cm_per_px), origin_px=(float(ox_px), float(oy_px)))

    def to_json(self) -> dict:
        d = dict(self.meta)
        d.update({"map_chunk": self.map_chunk, "display_name": self.display_name,
                  "image": self.image, "image_size": list(self.image_size),
                  "orientation": self.orientation, "cm_per_px": self.cm_per_px,
                  "origin_px": list(self.origin_px)})
        return d


_KNOWN = {"map_chunk", "display_name", "image", "image_size", "orientation", "cm_per_px",
          "origin_px", "half_extent_cm", "center_offset_cm"}


def _from_json(d: dict, slug: str) -> MapCalibration:
    if d.get("orientation", "x_right_y_down") != "x_right_y_down":
        raise ValueError(f"unsupported orientation {d.get('orientation')!r}")
    w, h = d["image_size"]
    if "cm_per_px" in d:
        cpp = float(d["cm_per_px"])
        ox, oy = (float(v) for v in d["origin_px"])
    else:  # legacy square schema (half_extent_cm / center_offset_cm)
        e = float(d["half_extent_cm"])
        if e <= 0:
            raise ValueError("half_extent_cm must be positive")
        cox, coy = d["center_offset_cm"]
        cpp = 2 * e / int(w)
        ox, oy = (e - float(cox)) / cpp, (e - float(coy)) / cpp
    if not cpp > 0:
        raise ValueError("cm_per_px must be positive")
    return MapCalibration(
        map_chunk=d["map_chunk"], display_name=d.get("display_name") or d["map_chunk"],
        image=d.get("image", ""), image_size=(int(w), int(h)),
        orientation=d.get("orientation", "x_right_y_down"), cm_per_px=cpp,
        origin_px=(ox, oy), slug=slug,
        meta={k: v for k, v in d.items() if k not in _KNOWN})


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


def builtin_maps_dir() -> Path:
    """Calibrations shipped inside the package (``woh2editor/maps``)."""
    return Path(__file__).resolve().parent / "maps"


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
