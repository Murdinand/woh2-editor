# M0 contracts (Opus-owned — do not change signatures without asking)

Package: `src/woh2save` (pure Python 3.11+, no UI). Only std lib + optional `pyooz`.
Tests: `pytest`, fixtures via the `saves` fixture in `tests/conftest.py`.

## Packet A — container (`oodle.py`, `container.py`, `world.py`)

```python
# oodle.py
class OodleBackend(Protocol):
    def decompress(self, data: bytes, raw_size: int) -> bytes: ...

def get_backend(dll_path: str | os.PathLike | None = None) -> OodleBackend:
    """dll_path given -> ctypes backend over OodleLZ_Decompress from oo2core_9_win64.dll
    (Windows only). Otherwise try pyooz. Raise OodleUnavailable with a helpful message."""

def stored_stream(raw: bytes) -> bytes:
    """Kraken stream of stored blocks: for each 0x40000 slice: b'\\xCC\\x06' + slice."""

# container.py
COMPRESSED, RAW = 2, 1
class SaveFormatError(Exception): ...

@dataclass
class Chunk:
    name: str
    name_hash: int
    raw: bytes                 # exact bytes of the table entry (incl. NRGS header if any)
    @property
    def wrapped(self) -> bool  # starts with b'NRGS'
    @property
    def kind(self) -> int | None   # 2/1 for wrapped chunks, None for the string table

class SaveFile:
    @classmethod
    def load(cls, src: str | os.PathLike | bytes, oodle: OodleBackend | None = None) -> "SaveFile"
    header: bytes              # first 0x20 bytes as read
    chunks: list[Chunk]
    def names(self) -> list[str]
    def read(self, name: str) -> bytes          # decompressed / raw payload
    def write(self, name: str, data: bytes) -> None   # replace payload; kind-2 -> stored Oodle,
                                                       # block 0x20000, both CRCs updated
    def to_bytes(self) -> bytes                 # rebuild: table, align8, crc, size, 4096 pad
    def save(self, path) -> None                # atomic: write tmp then os.replace
    def verify(self) -> list[str]               # problems found (CRC mismatches etc.), [] if ok

# world.py
POPULATION = 0xCB8501E0
NEXT_ANIMAL_ID = 0xBDE5D9DA
@dataclass
class Section: hash: int; version: int; data: bytes
class WorldChunk:
    @classmethod
    def parse(cls, data: bytes) -> "WorldChunk"
    sections: list[Section]
    def get(self, h: int) -> Section
    def set(self, h: int, data: bytes) -> None
    def to_bytes(self) -> bytes
    @property next_animal_id: int  (get/set, writes only the first u32)
```
Acceptance (all fixtures): `SaveFile.load(b).to_bytes() == b`; `verify() == []`;
for every world chunk `WorldChunk.parse(x).to_bytes() == x`;
`write(name, read(name))` then reload -> `read(name)` identical and `verify() == []`;
compressed decode of a stored stream round-trips through pyooz.

## Packet B — population model (`population.py`)

Input/output is the population SECTION bytes only (no container code needed; tests may use
`legacy/nrgs.py` style helpers or Packet A once merged — prefer a tiny local helper in tests).

```python
@dataclass
class Transform: rotation: tuple[float,float,float,float]; location: tuple[float,float,float]; scale: tuple[float,float,float]

@dataclass
class Animal:
    transform: Transform
    id: int; quality: float; age: int; c: int; seed: int
    config_idx: int; subspecies_idx: int; flag: int
    @property adult -> bool  (flag == 1)
    def to_bytes(self) -> bytes   # 105 bytes

@dataclass
class HealthEntry:
    animal_id: int
    block: bytes      # the s bytes after the size field
    tail: bytes
    def part_values(self) -> list[float]
    @property wounded -> bool     # any part < 1.0 or tail[4:] not all zero
    def healed(self) -> "HealthEntry"
    def with_id(self, new_id: int) -> "HealthEntry"

@dataclass
class StateEntry: animal_id: int; data: bytes   # bytes after the id

@dataclass
class Herd:
    index: int              # order among located herds
    transform: Transform
    members: list[int]      # members[0] is the leader
    extra: int
@dataclass
class AssetTable: pairs: list[tuple[str, str]]   # (path, short_name); index = config/subspecies idx

class Population:
    @classmethod
    def parse(cls, data: bytes) -> "Population"
    group_count: int
    herds: list[Herd]                  # groups that have N>0
    animals: list[Animal]
    health: list[HealthEntry]          # same order as animals
    state: list[StateEntry]            # same order as animals
    assets: AssetTable
    def to_bytes(self) -> bytes        # opaque regions preserved; reflects edits to the lists
    def animal(self, id) -> Animal ; def herd_of(self, animal_id) -> Herd | None
    def species_name(self, a: Animal) -> str   # e.g. 'BisonBisonAthabascae'
    def sex(self, a: Animal) -> str            # 'F' / 'M' (from config short name suffix; Leucistic etc ok)
```
Edits allowed through the model (needed by packet D): change Animal fields, append/remove
animals+health+state together, change a herd's members list, change a herd transform.
Acceptance (all fixtures, every world chunk that has a population section — Map01, Map02, Hub,
MainMenu01 if present): `Population.parse(x).to_bytes() == x`; len(animals)==len(health)==len(state);
ids match in order; every herd member id exists; no animal in two herds; species counts for
Map01 of `s2_pre_edit` include 303 `BisonBisonAthabascae` and of `s3_edited_stored` 523.
Robustness test: mutate one herd (append an existing template-cloned animal with a new id) ->
to_bytes -> parse again -> consistent and the new id is present.

## Packet D — edit operations (`edits.py`)

High-level, safe edits on one map, built on container/world/population. Ports and generalises
`legacy/woh2edit.py::edit_population` (the method the game accepted on 2026-12-03).

```python
@dataclass
class AddSpec:
    sex: str                      # 'F' or 'M'
    adult: bool = True
    age: int | None = None        # None -> template age ±2 (adults min 3); juveniles keep template age
    template_id: int | None = None
    location: tuple[float, float, float] | None = None   # None -> 2.5–9 m from a random adult herd mate

class MapEditor:
    def __init__(self, save: SaveFile, map_name: str = "Game_0/World_0/Map01", seed: int | None = None)
    world: WorldChunk; pop: Population
    # queries
    def herds_of_species(self, species: str) -> list[Herd]
    def species_counts(self) -> dict[str, dict[str, int]]   # species -> {'F','M','juvenile','total'}
    # edits (all raise ValueError with a clear message on invalid input; nothing half-applied)
    def heal(self, animal_ids: Iterable[int] | None = None) -> int          # returns number healed
    def add_animals(self, herd: Herd, specs: list[AddSpec]) -> list[int]   # returns new ids
    def remove_animals(self, ids: Iterable[int]) -> None   # removes from animals/health/state + herd;
                                                           # refuses to remove a leader unless the whole herd goes
    def set_leader(self, herd: Herd, animal_id: int) -> None
    def move_herd(self, herd: Herd, dx: float, dy: float, dz: float = 0.0) -> None   # herd + members
    def grow_species(self, species: str, *, by_percent: float | None = None, by_count: int | None = None,
                     to_range: tuple[int, int] | None = None, include: set[str] = {"mixed", "bachelor", "single"},
                     mix: str = "herd") -> dict[int, list[int]]        # herd.index -> new ids
    def commit(self) -> None     # write population + next_animal_id back into the SaveFile chunk
```
Rules (from what the game accepted): template = random member of same species+sex+adult class in
the herd, else anywhere on the map; new animal: new id = next_animal_id (then increment),
quality ±0.08 clamped [0.05,0.95], new random seed, rotation copied, health = template's
health healed, state = template state's standard 36-byte form (14 zero, u32 4, 18 zero); adults
inserted after the leader in age order before juveniles, juveniles appended. Species mixing in a
herd is refused. Herd types: single = 1 member, bachelor = all males, mixed = has females.
grow by_percent/by_count distributes over that species' herds proportional to size, each chosen
herd at least 1; to_range fills herds below the range to a random size inside it; mix "herd" keeps
the herd's F/M/juvenile ratio. Deterministic with a seed.
Acceptance: unit tests for every method on fixtures (Map01 of s2_pre_edit), invariants via
`pop.validate()`, a full save round trip (load -> edits -> commit -> to_bytes -> reload -> verify
== [] and parse again), refusal cases, and a test reproducing the shape of the 2026-12-03 bison
edit (+5F +1M +2 juveniles to mixed herds, +2M to male groups => 303 -> 523 bison on s2).
