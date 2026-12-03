"""High-level, safe edits on one map (heal, add/remove animals, leaders, move, grow).

Built on container / world / population.  Every public edit validates its input first and
runs inside a transaction: if anything raises, the in-memory model is restored, so a
``ValueError`` never leaves the editor half-changed.  Nothing touches the SaveFile until
:meth:`MapEditor.commit`.

Entries in ``pop.animals/health/state`` are never mutated in place (they are replaced), so a
shallow snapshot of the lists plus each herd's fields is enough to roll back.
"""
from __future__ import annotations

import math
import random
from collections.abc import Iterable
from contextlib import contextmanager
from dataclasses import dataclass, replace

from .container import SaveFile
from .population import (
    Animal,
    Herd,
    Population,
    StateEntry,
    Transform,
)
from .world import POPULATION, WorldChunk

__all__ = ["AddSpec", "MapEditor"]

_STD_STATE = bytes(14) + (4).to_bytes(4, "little") + bytes(18)   # the 36 bytes after the id
_MAX_ID = 0x7FFFFFFF
_HERD_TYPES = frozenset({"mixed", "bachelor", "single"})


@dataclass
class AddSpec:
    """One animal to add.  ``age=None``: template age +-2 for adults (min 3), template age
    for juveniles.  ``location=None``: 2.5-9 m from a random adult herd mate."""

    sex: str
    adult: bool = True
    age: int | None = None
    template_id: int | None = None
    location: tuple[float, float, float] | None = None


def _is_int(x: object) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def _move(t: Transform, dx: float, dy: float, dz: float) -> Transform:
    x, y, z = t.location
    return Transform(t.rotation, (x + dx, y + dy, z + dz), t.scale)


class MapEditor:
    def __init__(self, save: SaveFile, map_name: str = "Game_0/World_0/Map01",
                 seed: int | None = None) -> None:
        self.save = save
        self.map_name = map_name
        self.rng = random.Random(seed)
        if map_name not in save.names():
            raise ValueError(f"no chunk named {map_name!r} in this save")
        self.world = WorldChunk.parse(save.read(map_name))
        try:
            data = self.world.get(POPULATION).data
        except KeyError:
            raise ValueError(f"chunk {map_name!r} has no population section") from None
        self.pop = Population.parse(data)

    # ------------------------------------------------------------ transaction

    @contextmanager
    def _txn(self):
        pop = self.pop
        snap = (list(pop.animals), list(pop.health), list(pop.state),
                [(h, list(h.members), h.transform, h.extra) for h in pop.herds],
                self.world.next_animal_id)
        try:
            yield
        except BaseException:
            pop.animals, pop.health, pop.state = snap[0], snap[1], snap[2]
            for h, members, tr, extra in snap[3]:
                h.members, h.transform, h.extra = members, tr, extra
            self.world.next_animal_id = snap[4]
            raise

    # ------------------------------------------------------------ helpers

    def _check_herd(self, herd: Herd) -> None:
        if not any(h is herd for h in self.pop.herds):
            raise ValueError("herd does not belong to this map's population")

    def _herd_species(self, herd: Herd) -> set[str]:
        return {self.pop.species_name(self.pop.animal(m)) for m in herd.members}

    @staticmethod
    def _cls(a: Animal) -> str | None:
        return "A" if a.flag == 1 else "J" if a.flag == 0 else None

    def herd_type(self, herd: Herd) -> str:
        """'single' (1 member), 'bachelor' (all males) or 'mixed' (has females)."""
        if len(herd.members) == 1:
            return "single"
        sexes = {self.pop.sex(self.pop.animal(m)) for m in herd.members}
        return "mixed" if "F" in sexes else "bachelor"

    # ------------------------------------------------------------ queries

    def herds_of_species(self, species: str) -> list[Herd]:
        """Non-empty herds whose members are all of ``species``."""
        return [h for h in self.pop.herds
                if h.members and self._herd_species(h) == {species}]

    def species_counts(self) -> dict[str, dict[str, int]]:
        """species -> {'F','M','juvenile','total'}.  F and M count every animal of that sex
        (F + M == total); 'juvenile' (flag 0) is the subset of those that are young."""
        out: dict[str, dict[str, int]] = {}
        for a in self.pop.animals:
            c = out.setdefault(self.pop.species_name(a),
                               {"F": 0, "M": 0, "juvenile": 0, "total": 0})
            c[self.pop.sex(a)] += 1
            c["total"] += 1
            if a.flag == 0:
                c["juvenile"] += 1
        return out

    # ------------------------------------------------------------ heal

    def heal(self, animal_ids: Iterable[int] | None = None) -> int:
        """Heal the given animals (all when None).  Returns how many were wounded."""
        pop = self.pop
        if animal_ids is None:
            targets = None
        else:
            targets = set(animal_ids)
            known = {a.id for a in pop.animals}
            unknown = sorted(targets - known)
            if unknown:
                raise ValueError(f"unknown animal ids: {unknown[:10]}")
        count = 0
        new_health = []
        for h in pop.health:
            if (targets is None or h.animal_id in targets) and h.wounded:
                new_health.append(h.healed())
                count += 1
            else:
                new_health.append(h)
        pop.health = new_health
        return count

    # ------------------------------------------------------------ add

    def _validate_spec(self, spec: AddSpec, species: str) -> None:
        if not isinstance(spec, AddSpec):
            raise ValueError(f"expected AddSpec, got {type(spec).__name__}")
        if spec.sex not in ("F", "M"):
            raise ValueError(f"invalid sex {spec.sex!r} (must be 'F' or 'M')")
        if spec.age is not None and (not _is_int(spec.age) or not 0 <= spec.age <= 10_000):
            raise ValueError(f"invalid age {spec.age!r}")
        if spec.location is not None:
            loc = spec.location
            if len(loc) != 3 or not all(
                    isinstance(v, (int, float)) and math.isfinite(v) for v in loc):
                raise ValueError(f"invalid location {loc!r}")
        if spec.template_id is not None:
            try:
                t = self.pop.animal(spec.template_id)
            except KeyError:
                raise ValueError(f"unknown template id {spec.template_id}") from None
            if self.pop.species_name(t) != species:
                raise ValueError(
                    f"template {t.id} is {self.pop.species_name(t)}, herd is {species}")
            if self.pop.sex(t) != spec.sex or self._cls(t) != ("A" if spec.adult else "J"):
                raise ValueError(f"template {t.id} does not match sex/adult of spec")

    def add_animals(self, herd: Herd, specs: list[AddSpec]) -> list[int]:
        """Clone template animals into ``herd``.  Returns the new ids (in spec order)."""
        specs = list(specs)
        if not specs:
            raise ValueError("no specs given")
        self._check_herd(herd)
        if not herd.members:
            raise ValueError("cannot add to an empty herd")
        species = self._herd_species(herd)
        if len(species) != 1:
            raise ValueError(f"herd mixes species {sorted(species)}; refusing to edit")
        (species,) = species
        for s in specs:
            self._validate_spec(s, species)
        pop = self.pop
        nid = self.world.next_animal_id
        top = max((a.id for a in pop.animals), default=0)
        if nid <= top:
            raise ValueError(f"next_animal_id {nid} does not exceed highest id {top}")
        if nid + len(specs) - 1 > _MAX_ID:
            raise ValueError("animal id space exhausted")

        members = [pop.animal(m) for m in herd.members]
        adults = [a for a in members if a.flag == 1] or members
        global_pool: dict[tuple[str, str], list[Animal]] | None = None

        def pick_template(spec: AddSpec) -> Animal:
            nonlocal global_pool
            if spec.template_id is not None:
                return pop.animal(spec.template_id)
            want = "A" if spec.adult else "J"
            local = [a for a in members
                     if pop.sex(a) == spec.sex and self._cls(a) == want]
            if local:
                return self.rng.choice(local)
            if global_pool is None:
                global_pool = {}
                for a in pop.animals:
                    if pop.species_name(a) == species and self._cls(a):
                        global_pool.setdefault((pop.sex(a), self._cls(a)), []).append(a)
            pool = global_pool.get((spec.sex, want))
            if not pool:
                raise ValueError(
                    f"no {species} template for sex={spec.sex} adult={spec.adult} on this map")
            return self.rng.choice(pool)

        with self._txn():
            ages = {a.id: a.age for a in members}
            flags = {a.id: a.flag for a in members}
            new_ids = []
            for spec in specs:
                t = pick_template(spec)
                if spec.location is not None:
                    loc = tuple(float(v) for v in spec.location)
                else:
                    anchor = self.rng.choice(adults)
                    ang = self.rng.uniform(0, 2 * math.pi)
                    dist = self.rng.uniform(250, 900)           # 2.5-9 m, cm units
                    ax, ay, az = anchor.transform.location
                    loc = (ax + dist * math.cos(ang), ay + dist * math.sin(ang), az)
                quality = min(0.95, max(0.05, t.quality + self.rng.uniform(-0.08, 0.08)))
                if spec.age is not None:
                    age = spec.age
                elif spec.adult:
                    age = max(3, t.age + self.rng.randint(-2, 2))
                else:
                    age = t.age
                seed = self.rng.getrandbits(32)
                a = replace(
                    t, id=nid, quality=quality, age=age, seed=seed,
                    flag=1 if spec.adult else 0,
                    transform=Transform(t.transform.rotation, loc, t.transform.scale))
                ti = next(i for i, x in enumerate(pop.animals) if x.id == t.id)
                pop.animals.append(a)
                pop.health.append(pop.health[ti].healed().with_id(nid))
                pop.state.append(StateEntry(nid, _STD_STATE))
                # herd order: leader, adults by age, juveniles last
                if spec.adult:
                    pos = 1
                    while (pos < len(herd.members) and flags.get(herd.members[pos]) == 1
                           and ages[herd.members[pos]] <= age):
                        pos += 1
                    herd.members.insert(pos, nid)
                else:
                    herd.members.append(nid)
                ages[nid], flags[nid] = age, a.flag
                new_ids.append(nid)
                nid += 1
            self.world.next_animal_id = nid
            problems = pop.validate()
            if problems:
                raise ValueError("edit would corrupt population: " + "; ".join(problems[:3]))
        return new_ids

    # ------------------------------------------------------------ remove / leader / move

    def remove_animals(self, ids: Iterable[int]) -> None:
        """Remove animals everywhere.  A herd's leader may only go if the whole herd goes."""
        pop = self.pop
        gone = set(ids)
        if not gone:
            raise ValueError("no ids given")
        unknown = sorted(gone - {a.id for a in pop.animals})
        if unknown:
            raise ValueError(f"unknown animal ids: {unknown[:10]}")
        for h in pop.herds:
            if h.members and h.members[0] in gone and not set(h.members) <= gone:
                raise ValueError(
                    f"animal {h.members[0]} leads herd {h.index}; remove the whole herd "
                    "or call set_leader first")
        with self._txn():
            keep = [i for i, a in enumerate(pop.animals) if a.id not in gone]
            pop.animals = [pop.animals[i] for i in keep]
            pop.health = [pop.health[i] for i in keep]
            pop.state = [pop.state[i] for i in keep]
            for h in pop.herds:
                if gone & set(h.members):
                    h.members = [m for m in h.members if m not in gone]
            problems = pop.validate()
            if problems:
                raise ValueError("edit would corrupt population: " + "; ".join(problems[:3]))

    def set_leader(self, herd: Herd, animal_id: int) -> None:
        """Make ``animal_id`` (already a member) the leader; others keep their order."""
        self._check_herd(herd)
        if animal_id not in herd.members:
            raise ValueError(f"animal {animal_id} is not a member of herd {herd.index}")
        herd.members = [animal_id] + [m for m in herd.members if m != animal_id]

    def move_herd(self, herd: Herd, dx: float, dy: float, dz: float = 0.0) -> None:
        """Translate the herd transform and all its members (Unreal units, cm)."""
        self._check_herd(herd)
        for v in (dx, dy, dz):
            if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v):
                raise ValueError(f"invalid offset {v!r}")
        pop = self.pop
        with self._txn():
            herd.transform = _move(herd.transform, dx, dy, dz)
            moved = set(herd.members)
            pop.animals = [
                replace(a, transform=_move(a.transform, dx, dy, dz)) if a.id in moved else a
                for a in pop.animals]

    # ------------------------------------------------------------ fitness / age

    @staticmethod
    def _check_fitness(v: object, what: str = "Fitness") -> float:
        if (isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)
                or not 0.01 <= v <= 1.0):
            raise ValueError(f"{what} must be a number between 0.01 and 1.00, got {v!r}")
        return float(v)

    def _replace_animals(self, changes: dict[int, dict]) -> None:
        pop = self.pop
        pop.animals = [replace(a, **changes[a.id]) if a.id in changes else a
                       for a in pop.animals]

    def set_stats(self, ids: Iterable[int], fitness: float | None = None,
                  age: int | None = None) -> int:
        """Set fitness (0.01-1.00, stored in ``Animal.quality`` as f32) and/or age (whole
        years 0-60, juveniles max 3) on the given animals.  Atomic.  Returns how many."""
        ids = list(ids)
        if not ids:
            raise ValueError("no animal ids given")
        if fitness is None and age is None:
            raise ValueError("give a fitness and/or an age to set")
        if fitness is not None:
            fitness = self._check_fitness(fitness)
        if age is not None and (not _is_int(age) or not 0 <= age <= 60):
            raise ValueError(f"Age must be a whole number between 0 and 60, got {age!r}")
        pop = self.pop
        by_id = {a.id: a for a in pop.animals}
        unknown = sorted(set(ids) - set(by_id))
        if unknown:
            raise ValueError(f"unknown animal ids: {unknown[:10]}")
        if age is not None and age > 3:
            kids = sorted(i for i in set(ids) if by_id[i].flag == 0)
            if kids:
                raise ValueError(
                    f"A juvenile cannot be older than 3 (animal {kids[0]}); "
                    "pick adults or an age of 3 or less")
        change: dict = {}
        if fitness is not None:
            change["quality"] = fitness
        if age is not None:
            change["age"] = age
        with self._txn():
            self._replace_animals({i: change for i in set(ids)})
        return len(set(ids))

    def set_fitness(self, herd: Herd, value: float | None = None, low: float | None = None,
                    high: float | None = None, ids: Iterable[int] | None = None) -> int:
        """Give every member of ``herd`` (or only the members listed in ``ids``) one fitness
        ``value``, or a uniform random fitness in [low, high].  Atomic.  Returns the number
        of animals changed."""
        self._check_herd(herd)
        if not herd.members:
            raise ValueError("cannot change an empty herd")
        targets = list(herd.members)
        if ids is not None:
            targets = list(dict.fromkeys(ids))
            if not targets:
                raise ValueError("no animal ids given")
            stray = sorted(set(targets) - set(herd.members))
            if stray:
                raise ValueError(f"animals {stray[:10]} are not members of herd {herd.index}")
        if value is not None:
            if low is not None or high is not None:
                raise ValueError("give either a value or a low/high range, not both")
            value = self._check_fitness(value)
            return self.set_stats(targets, fitness=value)
        if low is None or high is None:
            raise ValueError("give a value, or both a low and a high fitness")
        low = self._check_fitness(low, "Low fitness")
        high = self._check_fitness(high, "High fitness")
        if low > high:
            raise ValueError(f"Low fitness ({low:g}) must not exceed high fitness ({high:g})")
        with self._txn():
            self._replace_animals(
                {m: {"quality": self.rng.uniform(low, high)} for m in targets})
        return len(targets)

    # ------------------------------------------------------------ grow

    def grow_species(self, species: str, *, by_percent: float | None = None,
                     by_count: int | None = None, to_range: tuple[int, int] | None = None,
                     include: Iterable[str] = _HERD_TYPES,
                     mix: str = "herd") -> dict[int, list[int]]:
        """Grow all matching herds of ``species``.  Exactly one of by_percent / by_count /
        to_range.  by_percent (of the matching herds' animals) and by_count are totals spread
        over the matching herds proportional to size (each chosen herd gets at least 1);
        to_range tops herds smaller than ``lo`` up to a random size in [lo, hi].  New animals
        keep each herd's F/M/juvenile ratio (``mix="herd"``).  Returns herd.index -> new ids."""
        modes = [m for m in (by_percent, by_count, to_range) if m is not None]
        if len(modes) != 1:
            raise ValueError("give exactly one of by_percent, by_count, to_range")
        if by_percent is not None and (isinstance(by_percent, bool)
                                       or not isinstance(by_percent, (int, float))
                                       or not math.isfinite(by_percent) or by_percent <= 0):
            raise ValueError(f"by_percent must be a positive number, got {by_percent!r}")
        if by_count is not None and (not _is_int(by_count) or by_count < 1):
            raise ValueError(f"by_count must be an integer >= 1, got {by_count!r}")
        if to_range is not None:
            if (len(to_range) != 2 or not all(_is_int(v) for v in to_range)
                    or not 1 <= to_range[0] <= to_range[1]):
                raise ValueError(
                    f"to_range must be (lo, hi) ints with 1 <= lo <= hi, got {to_range!r}")
        include = set(include)
        if not include or not include <= _HERD_TYPES:
            raise ValueError(f"include must be a non-empty subset of {sorted(_HERD_TYPES)}")
        if mix != "herd":
            raise ValueError(f"unsupported mix {mix!r} (only 'herd')")
        if species not in self.species_counts():
            raise ValueError(f"unknown species {species!r}")
        herds = [h for h in self.herds_of_species(species) if self.herd_type(h) in include]
        if not herds:
            if to_range is not None:
                return {}
            raise ValueError(f"no {species} herds of type {sorted(include)} to grow")

        if to_range is not None:
            lo, hi = to_range
            plan = {}
            for h in herds:
                if len(h.members) < lo:
                    plan[h.index] = self.rng.randint(lo, hi) - len(h.members)
        else:
            total = by_count if by_count is not None else round(
                sum(len(h.members) for h in herds) * by_percent / 100.0)
            total = max(total, 1)
            plan = self._distribute(herds, total)

        result: dict[int, list[int]] = {}
        with self._txn():
            for h in herds:
                k = plan.get(h.index, 0)
                if k > 0:
                    result[h.index] = self.add_animals(h, self._ratio_specs(h, k))
        return result

    def _distribute(self, herds: list[Herd], total: int) -> dict[int, int]:
        n = len(herds)
        if total <= n:
            chosen = self.rng.sample(range(n), total)
            return {herds[i].index: 1 for i in sorted(chosen)}
        plan = {h.index: 1 for h in herds}
        rest = total - n
        size = sum(len(h.members) for h in herds)
        shares = [(rest * len(h.members) / size) for h in herds]
        for h, s in zip(herds, shares, strict=True):
            plan[h.index] += int(s)
        left = total - sum(plan.values())
        order = sorted(range(n), key=lambda i: (-(shares[i] - int(shares[i])), i))
        for i in order[:left]:
            plan[herds[i].index] += 1
        return plan

    def _ratio_specs(self, herd: Herd, k: int) -> list[AddSpec]:
        """k specs following the herd's (sex, adult/juvenile) composition (largest remainder)."""
        counts: dict[tuple[str, bool], int] = {}
        for m in herd.members:
            a = self.pop.animal(m)
            if self._cls(a):
                key = (self.pop.sex(a), a.flag == 1)
                counts[key] = counts.get(key, 0) + 1
        if not counts:
            raise ValueError(f"herd {herd.index} has no adult or juvenile members to copy")
        keys = sorted(counts, key=lambda c: (-counts[c], c))
        tot = sum(counts.values())
        raw = {c: k * counts[c] / tot for c in keys}
        alloc = {c: int(raw[c]) for c in keys}
        for c in sorted(keys, key=lambda c: -(raw[c] - int(raw[c])))[:k - sum(alloc.values())]:
            alloc[c] += 1
        specs = []
        for c in keys:
            specs += [AddSpec(sex=c[0], adult=c[1])] * alloc[c]
        # adults first, so juveniles don't change adult age ordering
        specs.sort(key=lambda s: not s.adult)
        return specs

    # ------------------------------------------------------------ commit

    def commit(self) -> None:
        """Write population and next_animal_id back into the SaveFile's map chunk."""
        data = self.pop.to_bytes()     # raises ValueError if the model is inconsistent
        top = max((a.id for a in self.pop.animals), default=0)
        if self.world.next_animal_id <= top:
            raise ValueError("next_animal_id does not exceed highest animal id")
        self.world.set(POPULATION, data)
        self.save.write(self.map_name, self.world.to_bytes())
