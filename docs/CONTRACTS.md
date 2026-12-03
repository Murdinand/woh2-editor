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
