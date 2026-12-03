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

---------------------------------------------------------------------------------------------
# M1 contracts — read-only viewer

Package `src/woh2editor`. Read-only in M1 (no writes to saves). UI = static files in
`src/woh2editor/web/` (vanilla JS + vendored Leaflet 1.9.4 in `web/vendor/leaflet/`).
Two transports, same API:
- desktop: pywebview window loads `web/index.html`; `js_api=EditorApi()` → JS calls
  `window.pywebview.api.<method>(...args)` (returns a Promise of JSON).
- dev/browser: `python -m woh2editor --dev` serves `web/` at http://127.0.0.1:8765 and
  `POST /api/<method>` with JSON body `{"args":[...]}` → JSON `{"ok":true,"result":...}` or
  `{"ok":false,"error":"message"}`.
JS must use one helper: `api(method, ...args)` that picks the transport.

## Calibration (`calibration.py`) — M1-A, amended in M1-D
Linear calibration (supports non-square images). `src/woh2editor/maps/<slug>.json` ships in the package
(see new_laurentia.json; `builtin_maps_dir()`), user overrides in `<app data>/calibration/`. Image path is
relative to the app data dir, then the repo root (`local/maps/...`), and may be missing (UI shows a grid).
Legacy JSON with `half_extent_cm`/`center_offset_cm` still loads (cm_per_px = 2E/w, origin = (E-o)/cm_per_px).
```python
@dataclass class MapCalibration: map_chunk, display_name, image, image_size(w,h), orientation,
    cm_per_px, origin_px(x,y), meta(dict, extra JSON keys)
    def world_to_image(self, x, y) -> (px, py)   # x_right_y_down: px = x/cm_per_px + origin_px[0], py = y/cm_per_px + origin_px[1]
    def image_to_world(self, px, py) -> (x, y)
def load_calibrations(dirs: list[Path]) -> dict[str, MapCalibration]   # key = map_chunk
```
User overrides (from the nudge control) saved to `<app data>/calibration/<slug>.json`
(app data = `%APPDATA%/woh2-editor` on Windows, `~/.woh2-editor` elsewhere; env
`WOH2_EDITOR_HOME` overrides).

## EditorApi (`api.py`) — M1-A. All methods return plain JSON types; raise → error string.
```
default_save_path() -> str | null   # %LOCALAPPDATA%/WOTH2/Saved/SaveGames/Account_*/SaveData.nrgs (newest)
open_save(path) -> {path, maps:[{chunk, display_name, animals, herds, calibrated}]}   # world chunks with a population
get_map(chunk) -> {
  chunk, display_name, image_size:[w,h] | null, has_image: bool,
  calibration:{cm_per_px, origin_px:[x,y]} | null,   # amended in M1-D
  species:[{key, name, F, M, juvenile, total, herds}],            # key = scientific e.g. BisonBisonAthabascae
  herds:[{index, species, name, size, F, M, juvenile, type, x_m, y_m, img:[px,py] | null}] }
get_map_image(chunk) -> "data:image/png;base64,..." | null
get_animal_points(chunk) -> [[id, herd_index | -1, px, py], ...]   # optional live-position layer
get_herd(chunk, index) -> {index, species, name, type, leader, x_m, y_m, z_m,
   members:[{id, sex, juvenile, flag, age, quality, seed, wounded, min_health, x_m, y_m, z_m, leader}]}
set_calibration(chunk, cm_per_px, origin_x_px, origin_y_px) -> {cm_per_px, origin_px} (persisted override)  # amended in M1-D
```
Units: metres in the API (cm / 100). type = single | bachelor | mixed (as MapEditor.herd_type).
`name` = common name from `species.py` (`COMMON_NAMES = {"BisonBisonAthabascae": "Woods Bison", ...}`,
fallback = scientific key split into words).
Dev server (`devserver.py`): `serve(api, port=8765, open_browser=False)` std-lib http.server, binds
127.0.0.1 only, serves only files under web/, rejects path traversal.

## Web UI (`web/index.html`, `web/app.js`, `web/style.css`) — M1-B
- Top bar: Open save (path text box prefilled from default_save_path + Open button; in pywebview
  also a native file dialog via `api('pick_save')` if present), map selector, species filter
  (checkbox list with counts, all/none), toggle "live animal positions".
- Map: Leaflet `L.CRS.Simple`, image overlay sized to image_size (grid fallback using a
  10 km x 10 km world box), zoom/pan, herd markers = circle markers coloured per species
  (stable palette), radius by herd size, tooltip "Woods Bison · 19 (12F 5M 2 juv)".
- Click herd → right side panel: header (name, type, size, leader id, position m), sortable table of
  members (id, sex, age, juvenile, health, quality, leader star). Wounded rows highlighted.
- Status bar: save path, animal total, cursor world coords (m) via image_to_world (JS port of the formula).
- Calibration nudge (small panel; amended in M1-D): scale (cm/px) ±0.5% / ±5%, origin x and y ±1 px / ±10 px,
  live redraw and a Save button → set_calibration.
- No framework, no build step, no external network (Leaflet vendored). Works at 1280x720+.
