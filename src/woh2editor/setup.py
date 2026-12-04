"""First-run setup: remembered settings and the user's own map picture.

The editor ships no map picture, so the user brings one.  Its size will differ from the
picture the built-in calibration was made on, so a starting calibration is estimated here and
fine-tuned with the editor's Calibrate panel.
"""
from __future__ import annotations

import json
import shutil
import struct
from dataclasses import replace
from pathlib import Path

from .calibration import MapCalibration, save_override
from .paths import app_data_dir

__all__ = ["estimate_calibration", "image_info", "import_map_image", "load_settings",
           "save_settings"]

_PNG = b"\x89PNG\r\n\x1a\n"
# JPEG "start of frame" markers carry the size; C4, C8 and CC are other segment types.
_JPEG_SOF = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}
_BAD_IMAGE = "That file is not a PNG or JPEG picture."


# ---------------------------------------------------------------- settings
def _settings_file() -> Path:
    return app_data_dir() / "settings.json"


def load_settings() -> dict:
    """The saved settings; empty when missing or unreadable."""
    try:
        data = json.loads(_settings_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_settings(**changes) -> dict:
    data = {**load_settings(), **changes}
    f = _settings_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(f)
    return data


# ---------------------------------------------------------------- pictures
def _jpeg_size(f) -> tuple[int, int]:
    f.seek(2)
    while True:
        byte = f.read(1)
        if not byte:
            break
        if byte != b"\xff":
            continue
        marker = f.read(1)
        while marker == b"\xff":  # fill bytes
            marker = f.read(1)
        if not marker:
            break
        m = marker[0]
        if m == 0x00 or m == 0x01 or 0xD0 <= m <= 0xD9:  # markers without a length
            continue
        head = f.read(2)
        if len(head) < 2:
            break
        length = struct.unpack(">H", head)[0]
        if m in _JPEG_SOF:
            body = f.read(5)  # precision, height, width
            if len(body) < 5:
                break
            h, w = struct.unpack(">HH", body[1:5])
            return w, h
        f.seek(max(length - 2, 0), 1)
    raise ValueError(_BAD_IMAGE)


def image_info(path: Path) -> tuple[str, int, int]:
    """(extension, width, height) of a PNG or JPEG, judged by its content, not its name."""
    try:
        with open(path, "rb") as f:
            head = f.read(24)
            if head[:8] == _PNG and head[12:16] == b"IHDR":
                ext, (w, h) = "png", struct.unpack(">II", head[16:24])
            elif head[:2] == b"\xff\xd8":
                ext, (w, h) = "jpg", _jpeg_size(f)
            else:
                raise ValueError(_BAD_IMAGE)
    except OSError as exc:
        raise ValueError(f"Could not read the picture: {exc}") from exc
    if w <= 0 or h <= 0:
        raise ValueError(_BAD_IMAGE)
    return ext, w, h


def estimate_calibration(base: MapCalibration, width: int, height: int) -> MapCalibration:
    """``base`` re-expressed for a picture of another size.

    Assumes the new picture spans the same world width as the reference one and shares its
    centre.  Exact for a resized copy of the reference; only a starting point otherwise.
    """
    base_w, base_h = base.image_size
    k = width / base_w
    return replace(
        base,
        image_size=(width, height),
        cm_per_px=base.cm_per_px / k,
        origin_px=(base.origin_px[0] * k, base.origin_px[1] * k + (height - base_h * k) / 2),
    )


def import_map_image(source: str, base: MapCalibration) -> MapCalibration:
    """Copy the user's picture into the app data folder and save a calibration for it."""
    src = Path(str(source).strip().strip('"'))
    if not src.is_file():
        raise ValueError(f"Picture not found: {src}")
    ext, w, h = image_info(src)
    slug = base.slug or base.map_chunk.rsplit("/", 1)[-1].lower()
    relative = f"local/maps/{slug}.{ext}"
    dest = app_data_dir() / relative
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not (dest.exists() and dest.samefile(src)):
        tmp = dest.with_name(dest.name + ".tmp")
        shutil.copyfile(src, tmp)
        tmp.replace(dest)
    cal = replace(estimate_calibration(base, w, h), image=relative, slug=slug,
                  meta={"calibrated_from": "estimate for a user-supplied picture"})
    save_override(cal)
    return cal
