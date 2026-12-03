"""``woh2`` command line: read-only checks on a save file.  Never writes a save."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from .container import SaveFile, SaveFormatError
from .edits import MapEditor
from .oodle import OodleUnavailable
from .world import POPULATION, WorldChunk


def _population_maps(save: SaveFile) -> list[str]:
    """Names of world chunks that carry a population section."""
    names = []
    for name in save.names():
        if "/World_" not in name:
            continue
        world = WorldChunk.parse(save.read(name))
        if any(s.hash == POPULATION for s in world.sections):
            names.append(name)
    return names


def _info(path: str) -> int:
    save = SaveFile.load(path)
    maps = _population_maps(save)
    if not maps:
        print("no world chunks with a population section")
        return 0
    for name in maps:
        ed = MapEditor(save, name)
        print(f"{name.rsplit('/', 1)[-1]}  ({name})")
        print(f"  animals: {len(ed.pop.animals)}")
        print(f"  herds: {len(ed.pop.herds)}")
        print(f"  next animal id: {ed.world.next_animal_id}")
        counts = ed.species_counts()
        rows = sorted(counts.items(), key=lambda kv: (-kv[1]["total"], kv[0]))
        width = max([len("Species")] + [len(k) for k in counts])
        print(f"  {'Species':<{width}}  {'F':>5} {'M':>5} {'Juv':>5} {'Total':>6} {'Herds':>6}")
        for species, c in rows:
            herds = len(ed.herds_of_species(species))
            print(
                f"  {species:<{width}}  {c['F']:>5} {c['M']:>5} {c['juvenile']:>5} "
                f"{c['total']:>6} {herds:>6}"
            )
        print()
    return 0


def _verify(path: str) -> int:
    problems = SaveFile.load(path).verify()
    if not problems:
        print("OK")
        return 0
    for problem in problems:
        print(problem)
    return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="woh2", description="Inspect WoH2 save files.")
    sub = parser.add_subparsers(dest="command", required=True)
    info = sub.add_parser("info", help="per-map animal, herd and species summary")
    info.add_argument("save", help="path to SaveData.nrgs")
    info.set_defaults(func=_info)
    verify = sub.add_parser("verify", help="check the save container for problems")
    verify.add_argument("save", help="path to SaveData.nrgs")
    verify.set_defaults(func=_verify)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args.save)
    except (OSError, SaveFormatError, OodleUnavailable, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
