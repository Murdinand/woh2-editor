"""EditSession: in-memory editing state (batches, undo/redo, change list) for one save.

Nothing here touches the file on disk.  Every mutating call is one *batch*: it runs a
``MapEditor`` edit, canonicalises the touched map (``pop.to_bytes()`` -> reparse, so herd
indices are those of a fresh parse) and records the population bytes + ``next_animal_id``
before and after, which is all undo/redo needs.  Herd ``index`` values are only valid for the
``revision`` that produced them; every mutating call takes ``rev`` and raises
:class:`StaleRevision` when it differs.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass
from pathlib import Path

from woh2save.container import SaveFile
from woh2save.edits import AddSpec, MapEditor
from woh2save.population import Herd
from woh2save.world import POPULATION, PlayerPose, WorldChunk, read_player

from .species import common_name

__all__ = ["EditSession", "StaleRevision"]

_HERD_TYPES = ("mixed", "bachelor", "single")


class StaleRevision(Exception):
    """The map changed since the caller last looked; refresh and retry."""


@dataclass
class _Batch:
    id: int
    label: str
    chunk: str
    counts: dict[str, int]
    before: tuple[bytes, int]       # (population section bytes, next_animal_id)
    after: tuple[bytes, int]


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _is_num(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _is_int(v: object) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


class EditSession:
    def __init__(self, save_path: str | Path, seed: int | None = None) -> None:
        self.path = str(save_path)
        self._rng = random.Random(seed)
        self._base_bytes = Path(self.path).read_bytes()
        self.read_only = False
        self.read_only_reason = ""
        self.revision = 0
        self._next_id = 1
        self._reload(self._base_bytes)

    # ------------------------------------------------------------------ loading

    def _reload(self, data: bytes) -> None:
        self.save = SaveFile.load(data)
        self._editors: dict[str, MapEditor] = {}
        for name in self.save.names():
            if "/World_" not in name:
                continue
            world = WorldChunk.parse(self.save.read(name))
            if any(sec.hash == POPULATION for sec in world.sections):
                self._editors[name] = self._make(name)
        self._batches: list[_Batch] = []
        self._pos = 0               # batches[:pos] are applied
        self._save_pos = 0          # value of _pos at the last save/open (-1: unreachable)

    def _make(self, chunk: str) -> MapEditor:
        ed = MapEditor(self.save, chunk)
        ed.rng = self._rng
        return ed

    # ------------------------------------------------------------------ queries

    @property
    def chunks(self) -> list[str]:
        return list(self._editors)

    def editor(self, chunk: str) -> MapEditor:
        ed = self._editors.get(chunk)
        if ed is None:
            raise ValueError(f"unknown map chunk {chunk!r}")
        return ed

    @property
    def dirty(self) -> bool:
        return self._pos != self._save_pos

    @property
    def can_undo(self) -> bool:
        return self._pos > 0

    @property
    def can_redo(self) -> bool:
        return self._pos < len(self._batches)

    def changes(self) -> list[dict]:
        return [self._entry(i) for i in range(len(self._batches))]

    def _entry(self, i: int) -> dict:
        b = self._batches[i]
        return {"id": b.id, "label": b.label, "chunk": b.chunk, "counts": dict(b.counts),
                "undone": i >= self._pos,
                "saved": self._save_pos >= 0 and i < self._save_pos}

    def save_bytes(self) -> bytes:
        """The complete edited file (every batch is already written into the SaveFile)."""
        return self.save.to_bytes()

    def mark_saved(self, data: bytes) -> None:
        """Call after ``data`` was written to disk: reset dirty, keep the undo history."""
        self._base_bytes = bytes(data)
        self._save_pos = self._pos

    # ------------------------------------------------------------------ guards

    def _check_rev(self, rev: int) -> None:
        if rev != self.revision:
            raise StaleRevision("map changed, refresh")

    def _require_editable(self) -> None:
        if self.read_only:
            why = f" ({self.read_only_reason})" if self.read_only_reason else ""
            raise ValueError(f"This save is read-only{why}; editing is disabled.")

    def _herd(self, ed: MapEditor, index: object) -> Herd:
        if not _is_int(index):
            raise ValueError(f"Invalid herd number {index!r}")
        for h in ed.pop.herds:
            if h.index == index and h.members:
                return h
        raise ValueError(f"Herd #{index} does not exist on this map")

    def _species_key(self, ed: MapEditor, species: str) -> str:
        counts = ed.species_counts()
        if species in counts:
            return species
        for key in counts:
            if common_name(key).lower() == str(species).lower():
                return key
        raise ValueError(f"There is no {species} on this map")

    def _herd_species(self, ed: MapEditor, herd: Herd) -> str:
        return ed.pop.species_name(ed.pop.animal(herd.members[0]))

    # ------------------------------------------------------------------ batch engine

    def _state(self, ed: MapEditor) -> tuple[bytes, int]:
        return ed.pop.to_bytes(), ed.world.next_animal_id

    def _restore(self, chunk: str, popbytes: bytes, nid: int) -> None:
        ed = self._editors[chunk]
        ed.world.set(POPULATION, popbytes)
        ed.world.next_animal_id = nid
        self.save.write(chunk, ed.world.to_bytes())
        self._editors[chunk] = self._make(chunk)

    def _apply(self, chunk: str, rev: int, op, hint=None) -> dict:
        """Run ``op(editor) -> (label, counts)`` as one batch.  ``hint`` is None, an animal id
        or a callable(editor) -> animal id, used to tell the caller which herd to show."""
        self._require_editable()
        self._check_rev(rev)
        ed = self.editor(chunk)
        before = self._state(ed)
        label, counts = op(ed)           # MapEditor edits roll themselves back on error
        try:
            ed.commit()
            new = self._make(chunk)      # canonicalise: reparse what we just wrote
            after = self._state(new)
        except BaseException:
            self._restore(chunk, *before)
            raise
        self._editors[chunk] = new
        del self._batches[self._pos:]
        if self._save_pos > self._pos:
            self._save_pos = -1          # the saved state was in the discarded redo tail
        full = {"added": 0, "removed": 0, "healed": 0, "moved": 0}
        full.update(counts)
        self._batches.append(_Batch(self._next_id, label, chunk, full, before, after))
        self._next_id += 1
        self._pos += 1
        self.revision += 1
        animal = hint(new) if callable(hint) else hint
        herd_hint = None
        if animal is not None:
            h = new.pop.herd_of(animal)
            herd_hint = h.index if h is not None and h.members else None
        return {"change": self._entry(len(self._batches) - 1), "herd": herd_hint}

    # ------------------------------------------------------------------ edits

    def heal(self, chunk: str, rev: int, scope: str, target=None) -> dict:
        self._require_editable()
        self._check_rev(rev)
        ed = self.editor(chunk)
        state: dict = {}
        if scope == "map":
            ids, where, state["hint"] = None, "", None
        elif scope == "herd":
            herd = self._herd(ed, target)
            ids, where = list(herd.members), f" in herd #{herd.index}"
            state["hint"] = herd.members[0]
        elif scope == "animals":
            if not isinstance(target, (list, tuple)) or not target or not all(
                    _is_int(t) for t in target):
                raise ValueError("Pick at least one animal to heal")
            ids, where, state["hint"] = list(target), "", target[0]
        else:
            raise ValueError(f"Unknown heal scope {scope!r} (use map, herd or animals)")

        def op(e: MapEditor):
            n = e.heal(ids)
            if n == 0:
                raise ValueError("No wounded animals to heal" + where)
            return f"Healed {_plural(n, 'animal')}{where}", {"healed": n}

        return self._apply(chunk, rev, op, hint=state["hint"])

    def _parse_spec(self, ed: MapEditor, herd: Herd, raw: object) -> AddSpec:
        if not isinstance(raw, dict):
            raise ValueError("Each animal to add must be an object with sex and adult")
        sex = raw.get("sex")
        if sex not in ("F", "M"):
            raise ValueError(f"Sex must be F or M, got {sex!r}")
        adult = raw.get("adult", True)
        if not isinstance(adult, bool):
            raise ValueError("'adult' must be true or false")
        age = raw.get("age")
        if age is not None and (not _is_int(age) or not 0 <= age <= 10_000):
            raise ValueError(f"Age must be a whole number between 0 and 10000, got {age!r}")
        loc = None
        xs = [raw.get(k) for k in ("x_m", "y_m", "z_m")]
        if xs[0] is not None or xs[1] is not None:
            if xs[0] is None or xs[1] is None:
                raise ValueError("Give both x_m and y_m for a position")
            if xs[2] is None:
                xs[2] = herd.transform.location[2] / 100.0
            if not all(_is_num(v) for v in xs):
                raise ValueError("Position must be numbers (metres)")
            loc = tuple(float(v) * 100.0 for v in xs)
        tid = raw.get("template_id")
        if tid is not None:
            if not _is_int(tid):
                raise ValueError(f"Template id must be a whole number, got {tid!r}")
            try:
                t = ed.pop.animal(tid)
            except KeyError:
                raise ValueError(f"Template animal {tid} does not exist on this map") from None
            hs, ts = self._herd_species(ed, herd), ed.pop.species_name(t)
            if ts != hs:
                raise ValueError(
                    f"Herd #{herd.index} is {common_name(hs)}; cannot add {common_name(ts)}")
            if ed.pop.sex(t) != sex or (t.flag == 1) != adult:
                raise ValueError(
                    f"Template animal {tid} is not a "
                    f"{'adult' if adult else 'juvenile'} {'female' if sex == 'F' else 'male'}")
        return AddSpec(sex=sex, adult=adult, age=age, template_id=tid, location=loc)

    def add_animals(self, chunk: str, rev: int, herd: int, specs: list) -> dict:
        self._require_editable()
        self._check_rev(rev)
        ed = self.editor(chunk)
        h = self._herd(ed, herd)
        if not isinstance(specs, (list, tuple)) or not specs:
            raise ValueError("Nothing to add: give at least one animal")
        species = {ed.pop.species_name(ed.pop.animal(m)) for m in h.members}
        if len(species) != 1:
            raise ValueError(f"Herd #{h.index} mixes several species; refusing to edit it")
        parsed = [self._parse_spec(ed, h, s) for s in specs]
        leader = h.members[0]
        name = common_name(next(iter(species)))

        def op(e: MapEditor):
            ids = e.add_animals(self._herd(e, herd), parsed)
            return (f"+{len(ids)} {name} to herd #{herd}", {"added": len(ids)})

        return self._apply(chunk, rev, op, hint=leader)

    def quick_add(self, chunk: str, rev: int, herd: int, females: int, males: int,
                  juveniles: int) -> dict:
        for label, v in (("females", females), ("males", males), ("juveniles", juveniles)):
            if not _is_int(v) or v < 0:
                raise ValueError(f"Number of {label} must be a whole number, 0 or more")
        if females + males + juveniles == 0:
            raise ValueError("Nothing to add: enter at least one animal")
        specs = ([{"sex": "F", "adult": True}] * females
                 + [{"sex": "M", "adult": True}] * males
                 + [{"sex": "F" if i % 2 == 0 else "M", "adult": False}
                    for i in range(juveniles)])
        return self.add_animals(chunk, rev, herd, specs)

    def remove_animals(self, chunk: str, rev: int, ids: list) -> dict:
        self._require_editable()
        self._check_rev(rev)
        ed = self.editor(chunk)
        if not isinstance(ids, (list, tuple)) or not ids or not all(_is_int(i) for i in ids):
            raise ValueError("Pick at least one animal to remove")
        gone = set(ids)
        known = {a.id: a for a in ed.pop.animals}
        unknown = sorted(gone - set(known))
        if unknown:
            raise ValueError(f"Unknown animal ids: {unknown[:10]}")
        for h in ed.pop.herds:
            if h.members and h.members[0] in gone and not set(h.members) <= gone:
                raise ValueError(
                    f"Animal {h.members[0]} leads herd #{h.index}; make another animal the "
                    "leader first, or remove the whole herd")
        names = {common_name(ed.pop.species_name(known[i])) for i in gone}
        what = next(iter(names)) if len(names) == 1 else "animal"
        # a surviving herd mate lets the UI keep the herd open
        hint = None
        for h in ed.pop.herds:
            if gone & set(h.members):
                left = [m for m in h.members if m not in gone]
                if left:
                    hint = left[0]
                break

        def op(e: MapEditor):
            e.remove_animals(gone)
            return f"Removed {_plural(len(gone), what)}", {"removed": len(gone)}

        return self._apply(chunk, rev, op, hint=hint)

    def set_leader(self, chunk: str, rev: int, herd: int, animal_id: int) -> dict:
        self._require_editable()
        self._check_rev(rev)
        ed = self.editor(chunk)
        h = self._herd(ed, herd)
        if animal_id not in h.members:
            raise ValueError(f"Animal {animal_id} is not a member of herd #{herd}")
        if h.members[0] == animal_id:
            raise ValueError(f"Animal {animal_id} already leads herd #{herd}")

        def op(e: MapEditor):
            e.set_leader(self._herd(e, herd), animal_id)
            return f"Made animal {animal_id} leader of herd #{herd}", {}

        return self._apply(chunk, rev, op, hint=animal_id)

    def move_herd(self, chunk: str, rev: int, herd: int, dx_m: float, dy_m: float,
                  dz_m: float = 0.0) -> dict:
        self._require_editable()
        self._check_rev(rev)
        ed = self.editor(chunk)
        h = self._herd(ed, herd)
        if not all(_is_num(v) for v in (dx_m, dy_m, dz_m)):
            raise ValueError("The move distances must be numbers (metres)")
        dist = math.sqrt(dx_m ** 2 + dy_m ** 2 + dz_m ** 2)
        if dist == 0:
            raise ValueError("The herd was not moved (distance is 0 m)")
        n = len(h.members)
        leader = h.members[0]

        def op(e: MapEditor):
            e.move_herd(self._herd(e, herd), dx_m * 100.0, dy_m * 100.0, dz_m * 100.0)
            return f"Moved herd #{herd} by {dist:.0f} m", {"moved": n}

        return self._apply(chunk, rev, op, hint=leader)

    # ------------------------------------------------------------------ player / fitness / age

    def get_player(self, chunk: str) -> PlayerPose | None:
        """The player's pose in ``chunk`` (None if the map has none); never edited."""
        return read_player(self.editor(chunk).world)

    @staticmethod
    def _fmt_fit(v: float) -> str:
        return f"{v:.2f}"

    def set_stats(self, chunk: str, rev: int, ids: list, fitness=None, age=None) -> dict:
        self._require_editable()
        self._check_rev(rev)
        ed = self.editor(chunk)
        if not isinstance(ids, (list, tuple)) or not ids or not all(_is_int(i) for i in ids):
            raise ValueError("Pick at least one animal")
        if fitness is None and age is None:
            raise ValueError("Enter a fitness and/or an age")
        if fitness is not None and not _is_num(fitness):
            raise ValueError("Fitness must be a number between 0.01 and 1.00")
        if age is not None and not _is_int(age):
            raise ValueError("Age must be a whole number between 0 and 60")
        uniq = list(dict.fromkeys(ids))
        known = {a.id: a for a in ed.pop.animals}
        unknown = [i for i in uniq if i not in known]
        if unknown:
            raise ValueError(f"Unknown animal ids: {unknown[:10]}")
        names = {common_name(ed.pop.species_name(known[i])) for i in uniq}
        what = next(iter(names)) if len(names) == 1 else "animal"
        if age is not None and fitness is None and len(uniq) == 1:
            label = f"Age of #{uniq[0]} \u2192 {age}"
        elif fitness is not None and age is None and len(uniq) == 1:
            label = f"Fitness of #{uniq[0]} \u2192 {self._fmt_fit(fitness)}"
        else:
            parts = []
            if fitness is not None:
                parts.append(f"fitness {self._fmt_fit(fitness)}")
            if age is not None:
                parts.append(f"age {age}")
            who = what if what != "animal" else ("animal" if len(uniq) == 1 else "animals")
            label = f"Set {' and '.join(parts)} on {len(uniq)} {who}"

        def op(e: MapEditor):
            n = e.set_stats(uniq, fitness=fitness, age=age)
            return label, {"edited": n}

        return self._apply(chunk, rev, op, hint=uniq[0])

    def set_herd_fitness(self, chunk: str, rev: int, herd: int, value=None, low=None,
                         high=None, ids=None) -> dict:
        self._require_editable()
        self._check_rev(rev)
        ed = self.editor(chunk)
        h = self._herd(ed, herd)
        for v in (value, low, high):
            if v is not None and not _is_num(v):
                raise ValueError("Fitness must be a number between 0.01 and 1.00")
        if ids is not None and (not isinstance(ids, (list, tuple)) or not ids
                                or not all(_is_int(i) for i in ids)):
            raise ValueError("Pick at least one animal")
        name = common_name(self._herd_species(ed, h))
        if value is not None:
            what = self._fmt_fit(value) if _is_num(value) else str(value)
        elif low is not None and high is not None:
            what = f"{self._fmt_fit(low)}-{self._fmt_fit(high)}"
        else:
            what = "?"
        leader = h.members[0]

        def op(e: MapEditor):
            cnt = e.set_fitness(self._herd(e, herd), value=value, low=low, high=high, ids=ids)
            return f"Set fitness {what} on {cnt} {name}", {"edited": cnt}

        return self._apply(chunk, rev, op, hint=leader)

    # ------------------------------------------------------------------ grow

    @staticmethod
    def _grow_kwargs(mode: str, value, include) -> dict:
        if mode == "by_percent":
            if not _is_num(value) or value <= 0:
                raise ValueError("Percent must be a number above 0")
            kw = {"by_percent": float(value)}
        elif mode == "by_count":
            if not _is_int(value) or value < 1:
                raise ValueError("Count must be a whole number, 1 or more")
            kw = {"by_count": int(value)}
        elif mode == "to_range":
            if (not isinstance(value, (list, tuple)) or len(value) != 2
                    or not all(_is_int(v) for v in value) or not 1 <= value[0] <= value[1]):
                raise ValueError("Range must be two whole numbers: low, high (1 <= low <= high)")
            kw = {"to_range": (int(value[0]), int(value[1]))}
        else:
            raise ValueError(f"Unknown grow mode {mode!r} (use by_percent, by_count or to_range)")
        inc = list(_HERD_TYPES) if include is None else include
        if (not isinstance(inc, (list, tuple, set, frozenset)) or not inc
                or not set(inc) <= set(_HERD_TYPES)):
            raise ValueError("Herd types to include must be some of: mixed, bachelor, single")
        kw["include"] = set(inc)
        return kw

    def preview_grow(self, chunk: str, species: str, mode: str, value, include=None) -> dict:
        """What ``grow_species`` would add right now.  Changes no state (the random generator
        is copied, so a following ``grow_species`` makes exactly this change)."""
        ed = self.editor(chunk)
        key = self._species_key(ed, species)
        kw = self._grow_kwargs(mode, value, include)
        tmp = MapEditor(self.save, chunk)
        tmp.rng = random.Random()
        tmp.rng.setstate(self._rng.getstate())
        before = ed.species_counts()[key]
        res = tmp.grow_species(key, **kw)
        herds = []
        for idx, ids in sorted(res.items()):
            add = {"F": 0, "M": 0, "juvenile": 0}
            for i in ids:
                a = tmp.pop.animal(i)
                add[tmp.pop.sex(a)] += 1
                if a.flag == 0:
                    add["juvenile"] += 1
            herds.append({"index": idx, "add": add})
        return {"herds": herds, "before": dict(before),
                "after": dict(tmp.species_counts()[key])}

    def grow_species(self, chunk: str, rev: int, species: str, mode: str, value,
                     include=None, mix: str = "herd") -> dict:
        self._require_editable()
        self._check_rev(rev)
        ed = self.editor(chunk)
        key = self._species_key(ed, species)
        kw = self._grow_kwargs(mode, value, include)
        name = common_name(key)

        def op(e: MapEditor):
            res = e.grow_species(key, mix=mix, **kw)
            n = sum(len(v) for v in res.values())
            if n == 0:
                raise ValueError(f"No {name} herds needed growing; nothing was changed")
            if mode == "by_percent":
                label = f"Grew {name} by {value:g}% (+{n})"
            elif mode == "by_count":
                label = f"Grew {name} by {_plural(n, 'animal')}"
            else:
                label = f"Grew {name} herds to {value[0]}-{value[1]} (+{n})"
            return label, {"added": n}

        return self._apply(chunk, rev, op)

    # ------------------------------------------------------------------ undo / redo

    def undo(self, rev: int) -> dict:
        self._require_editable()
        self._check_rev(rev)
        if self._pos == 0:
            raise ValueError("Nothing to undo")
        b = self._batches[self._pos - 1]
        self._restore(b.chunk, *b.before)
        self._pos -= 1
        self.revision += 1
        return {"change": self._entry(self._pos), "herd": None}

    def redo(self, rev: int) -> dict:
        self._require_editable()
        self._check_rev(rev)
        if self._pos >= len(self._batches):
            raise ValueError("Nothing to redo")
        b = self._batches[self._pos]
        self._restore(b.chunk, *b.after)
        self._pos += 1
        self.revision += 1
        return {"change": self._entry(self._pos - 1), "herd": None}

    def discard_all(self, rev: int) -> dict:
        """Throw away everything since the last save/open (history is cleared)."""
        self._require_editable()
        self._check_rev(rev)
        n = self._pos if self._save_pos < 0 else self._pos - self._save_pos
        self._reload(self._base_bytes)
        self.revision += 1
        change = {"id": None, "label": "Discarded all unsaved changes", "chunk": None,
                  "counts": {"added": 0, "removed": 0, "healed": 0, "moved": 0},
                  "undone": False, "saved": False, "discarded_batches": max(n, 0)}
        return {"change": change, "herd": None}
