"""Regenerate the mock API JSON files (deterministic). Local dev helper, not imported by the app.

python3 make_mock.py                      # writes the small JSON mocks
python3 make_mock.py --image PNG_PATH     # also writes get_map_image.json (git-ignored, big)
"""

import base64
import json
import pathlib
import random
import sys

HERE = pathlib.Path(__file__).parent
CHUNK = "Game_0/World_0/Map01"
W, H = 1558, 1556
E_CM, OX_CM, OY_CM = 510000, -17500, -5000
SPECIES = [  # key, name, herd count, (min,max) size
    ("BisonBisonAthabascae", "Woods Bison", 5, (8, 24)),
    ("CervusCanadensis", "Elk", 5, (5, 16)),
    ("AlcesAlcesAmericana", "Moose", 4, (1, 5)),
    ("UrsusAmericanus", "Black Bear", 4, (1, 3)),
    ("OdocoileusVirginianus", "White-tailed Deer", 4, (4, 12)),
    ("CanisLupus", "Gray Wolf", 3, (3, 8)),
]


def to_img(x_m, y_m):
    px = (x_m * 100 - OX_CM + E_CM) / (2 * E_CM) * W
    py = (y_m * 100 - OY_CM + E_CM) / (2 * E_CM) * H
    return [round(px, 1), round(py, 1)]


def dump(name, obj):
    (HERE / f"{name}.json").write_text(json.dumps(obj, indent=1))


def main():
    rnd = random.Random(20261203)
    herds, details, species_tot = [], {}, {}
    idx = 0
    for key, name, n, (lo, hi) in SPECIES:
        cx, cy = rnd.uniform(-3000, 3000), rnd.uniform(-3000, 3000)
        for _ in range(n):
            size = 19 if (key.startswith("Bison") and idx == 0) else rnd.randint(lo, hi)
            if size == 19:
                F, M, J = 12, 5, 2
            elif size == 1:
                F, M, J = rnd.choice([(1, 0, 0), (0, 1, 0)])
            else:
                J = rnd.randint(0, max(0, size // 6))
                M = rnd.randint(0, (size - J) // 2)
                F = size - J - M
            htype = "single" if size == 1 else ("bachelor" if F == 0 else "mixed")
            x = max(-5000, min(5000, cx + rnd.gauss(0, 1800)))
            y = max(-5000, min(5000, cy + rnd.gauss(0, 1800)))
            x, y = round(x, 1), round(y, 1)
            herds.append(
                {
                    "index": idx,
                    "species": key,
                    "name": name,
                    "size": size,
                    "F": F,
                    "M": M,
                    "juvenile": J,
                    "type": htype,
                    "x_m": x,
                    "y_m": y,
                    "img": to_img(x, y),
                }
            )
            sexes = ["F"] * F + ["M"] * M + [rnd.choice("FM") for _ in range(J)]
            members = []
            for i, sx in enumerate(sexes):
                juv = i >= F + M
                wounded = rnd.random() < 0.08
                members.append(
                    {
                        "id": 100000 + idx * 100 + i,
                        "sex": sx,
                        "juvenile": juv,
                        "flag": rnd.choice([0, 0, 0, 1]),
                        "age": round(rnd.uniform(0.2, 0.9) if juv else rnd.uniform(2, 11), 1),
                        "quality": round(rnd.uniform(0.2, 1.0), 2),
                        "seed": rnd.randint(0, 2**31),
                        "wounded": wounded,
                        "min_health": round(rnd.uniform(0.3, 0.8) if wounded else 1.0, 2),
                        "x_m": round(x + rnd.gauss(0, 25), 1),
                        "y_m": round(y + rnd.gauss(0, 25), 1),
                        "z_m": round(rnd.uniform(40, 220), 1),
                        "leader": i == 0,
                    }
                )
            details[idx] = {
                "index": idx,
                "species": key,
                "name": name,
                "type": htype,
                "leader": members[0]["id"],
                "x_m": x,
                "y_m": y,
                "z_m": members[0]["z_m"],
                "members": members,
            }
            t = species_tot.setdefault(
                key,
                {"key": key, "name": name, "F": 0, "M": 0, "juvenile": 0, "total": 0, "herds": 0},
            )
            for k, v in (("F", F), ("M", M), ("juvenile", J), ("total", size), ("herds", 1)):
                t[k] += v
            idx += 1
    total = sum(h["size"] for h in herds)
    dump(
        "open_save",
        {
            "path": "C:/Users/Mock/AppData/Local/WOTH2/Saved/SaveGames/Account_0/SaveData.nrgs",
            "maps": [
                {
                    "chunk": CHUNK,
                    "display_name": "New Laurentia",
                    "animals": total,
                    "herds": len(herds),
                    "calibrated": True,
                }
            ],
        },
    )
    dump(
        "default_save_path",
        "C:/Users/Mock/AppData/Local/WOTH2/Saved/SaveGames/Account_0/SaveData.nrgs",
    )
    dump(
        "get_map",
        {
            "chunk": CHUNK,
            "display_name": "New Laurentia",
            "image_size": [W, H],
            "has_image": True,
            "calibration": {"half_extent_cm": E_CM, "center_offset_cm": [OX_CM, OY_CM]},
            "species": list(species_tot.values()),
            "herds": herds,
        },
    )
    dump("set_calibration", {"half_extent_cm": E_CM, "center_offset_cm": [OX_CM, OY_CM]})
    for i, d in details.items():
        dump(f"get_herd_{i}", d)
    pts = []
    for h in herds:
        for m in details[h["index"]]["members"]:
            pts.append([m["id"], h["index"], *to_img(m["x_m"], m["y_m"])])
    for j in range(60):
        pts.append(
            [
                900000 + j,
                -1,
                round(rnd.uniform(100, W - 100), 1),
                round(rnd.uniform(100, H - 100), 1),
            ]
        )
    dump("get_animal_points", pts)
    if "--image" in sys.argv:
        png = pathlib.Path(sys.argv[sys.argv.index("--image") + 1]).read_bytes()
        dump("get_map_image", "data:image/png;base64," + base64.b64encode(png).decode())
    print(f"{len(herds)} herds, {total} animals")


main()
