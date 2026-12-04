"""Fit a linear map calibration from landmark saves.  Read-only: never writes a save.

A landmark is a save made while the player stood on a spot you can find on the map image,
plus that spot's pixel position.  The player pose (world section ``0xa1900fef``) is the exact
world position, so two landmarks fix the calibration and a third checks it.

Model (same as ``calibration.MapCalibration``, orientation ``x_right_y_down``)::

    px = x_cm / cm_per_px + origin_px[0]
    py = y_cm / cm_per_px + origin_px[1]

With ``a = 1 / cm_per_px`` this is linear in ``(a, ox, oy)``, so ordinary least squares over
the 2N equations (one scale shared by both axes) solves it with no numpy.

Usage::

    python -m woh2editor.landmark_fit --map Game_0/World_0/Map02 \\
        lodge.nrgs:1305,647 west_cabin.nrgs:265,938 east_cabin.nrgs:2370,697

Prints a calibration JSON snippet (``cm_per_px`` and ``origin_px``) and each landmark's
residual in metres.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass

__all__ = ["Fit", "Landmark", "fit", "main"]


@dataclass
class Landmark:
    x_cm: float
    y_cm: float
    px: float
    py: float
    label: str = ""


@dataclass
class Fit:
    cm_per_px: float
    origin_px: tuple[float, float]
    residuals_m: list[float]


def _solve3(m: list[list[float]], v: list[float]) -> list[float]:
    """Solve a 3x3 system by Gaussian elimination with partial pivoting."""
    a = [[*row, v[i]] for i, row in enumerate(m)]
    for c in range(3):
        p = max(range(c, 3), key=lambda r: abs(a[r][c]))
        if abs(a[p][c]) < 1e-12:
            raise ValueError("the landmarks are degenerate (all at the same spot?)")
        a[c], a[p] = a[p], a[c]
        for r in range(3):
            if r != c:
                f = a[r][c] / a[c][c]
                a[r] = [x - f * y for x, y in zip(a[r], a[c], strict=True)]
    return [a[i][3] / a[i][i] for i in range(3)]


def fit(landmarks: Sequence[Landmark]) -> Fit:
    """Least-squares fit of (1/cm_per_px, ox, oy).  Needs two or more distinct landmarks."""
    if len(landmarks) < 2:
        raise ValueError("need at least two landmarks")
    # Rows [x, 1, 0] -> px and [y, 0, 1] -> py; solve the normal equations A^T A u = A^T b.
    rows: list[tuple[list[float], float]] = []
    for lm in landmarks:
        rows.append(([lm.x_cm, 1.0, 0.0], lm.px))
        rows.append(([lm.y_cm, 0.0, 1.0], lm.py))
    ata = [[sum(r[i] * r[j] for r, _ in rows) for j in range(3)] for i in range(3)]
    atb = [sum(r[i] * b for r, b in rows) for i in range(3)]
    a, ox, oy = _solve3(ata, atb)
    if not a > 0:
        raise ValueError("the fit gave a zero or negative scale; check that each pixel position "
                         "belongs to its save and that the image is not flipped")
    cpp = 1.0 / a
    res = []
    for lm in landmarks:
        ex = (lm.x_cm * a + ox - lm.px) * cpp / 100.0
        ey = (lm.y_cm * a + oy - lm.py) * cpp / 100.0
        res.append((ex * ex + ey * ey) ** 0.5)
    return Fit(cpp, (ox, oy), res)


def _landmark_from_save(path: str, map_chunk: str, pixel: str) -> Landmark:
    from woh2save.container import SaveFile
    from woh2save.world import WorldChunk, read_player

    px, py = (float(v) for v in pixel.split(","))
    pose = read_player(WorldChunk.parse(SaveFile.load(path).read(map_chunk)))
    if pose is None:
        raise ValueError(f"{path}: no player position in {map_chunk}")
    return Landmark(pose.x, pose.y, px, py, label=path)


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Fit a map calibration from landmark saves "
                                 "(read-only).")
    ap.add_argument("--map", required=True, help="world chunk, e.g. Game_0/World_0/Map02")
    ap.add_argument("pairs", nargs="+", help="SAVE:PX,PY  (pixel position of that landmark)")
    args = ap.parse_args(argv)
    try:
        lms = []
        for pair in args.pairs:
            path, _, pixel = pair.rpartition(":")
            lms.append(_landmark_from_save(path, args.map, pixel))
        result = fit(lms)
    except (ValueError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    for lm in lms:
        print(f"{lm.label}: world ({lm.x_cm / 100:.1f} m, {lm.y_cm / 100:.1f} m)"
              f" -> pixel ({lm.px:.0f}, {lm.py:.0f})")
    print(json.dumps({"cm_per_px": round(result.cm_per_px, 2),
                      "origin_px": [round(result.origin_px[0], 1), round(result.origin_px[1], 1)]}))
    for lm, r in zip(lms, result.residuals_m, strict=True):
        print(f"  residual {lm.label}: {r:.1f} m")
    if len(lms) == 2:
        print("  (two landmarks fit exactly; add a third to check the accuracy)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
