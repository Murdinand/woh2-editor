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

---------------------------------------------------------------------------------------------
# M2 contracts — editing + safe save

Principles: nothing touches the save file until `save()`; every edit is one *batch* in a change
list with undo/redo; every save goes through the safety pipeline; unknown format = read-only.

## State model (M2-A, `src/woh2editor/session.py`, used by EditorApi)
- `EditSession(save_path)` owns the loaded `SaveFile`, one `MapEditor` per world chunk with a
  population, a `revision` int (starts 0, +1 after every successful batch / undo / redo), and the
  change list.
- After every batch the touched map is canonicalised: `pop.to_bytes()` → `Population.parse(...)`
  (so herd indices are always those of a fresh parse). Herd `index` values are therefore only
  valid for the `revision` that produced them. Every mutating API call takes `rev` and raises
  `StaleRevision` ("map changed, refresh") if it differs.
- Undo/redo: each batch stores, per touched chunk, the population bytes and next_animal_id before
  and after. Undo restores "before", redo restores "after". A new batch clears the redo stack.
- `changes()` → list of `{id, label, chunk, counts:{added, removed, healed, moved}, undone:bool}`
  newest last. Labels like "+8 Woods Bison to herd #27", "Healed 15 animals", "Moved herd #12 by 120 m".
- `dirty` = there is at least one applied (not undone) batch since the last save/open.

## EditorApi additions (M2-A). All mutating calls return `{rev, map: <get_map result>, herd?: <get_herd>, change}`.
```
get_state() -> {path, rev, dirty, read_only, read_only_reason, can_undo, can_redo,
                changes:[...], is_newest_save: bool, newest_save_path: str|null}
heal(chunk, rev, scope, target)     # scope: "map" | "herd" | "animals"; target: null | herd index | [ids]
add_animals(chunk, rev, herd, specs)   # specs: [{sex, adult, age?, template_id?, x_m?, y_m?, z_m?}]
quick_add(chunk, rev, herd, females, males, juveniles)   # convenience over add_animals
remove_animals(chunk, rev, ids)
set_leader(chunk, rev, herd, animal_id)
move_herd(chunk, rev, herd, dx_m, dy_m, dz_m=0)
grow_species(chunk, rev, species, mode, value, include, mix="herd")   # mode: "by_percent"|"by_count"|"to_range" (value=[lo,hi]) – preview in M2, full UI in M3
preview_grow(chunk, species, mode, value, include) -> {herds:[{index, add:{F,M,juvenile}}], before, after}  # no state change
undo(rev) / redo(rev) / discard_all(rev)
save(rev) -> {ok, path, backup, bytes_written, problems:[]}      # M2-B pipeline
list_backups() -> [{id, path, created, size, label}]
restore_backup(id) -> {ok, restored_from, safety_backup}          # backs up current file first
```
Errors: ValueError message is shown to the user verbatim, so make them human-readable.

## Safe save pipeline (M2-B, `src/woh2editor/safety.py`)
```python
def game_running() -> bool            # Windows: tasklist for WOTH2*.exe (also "WOTH2-Win64-Shipping.exe");
                                      # elsewhere False. Injectable for tests.
@dataclass class FileStamp: size, mtime_ns, sha1
def stamp(path) -> FileStamp
def fingerprint(save: SaveFile) -> dict   # container version, chunk names, per world chunk: section
                                          # hash/version list, population layout checks
KNOWN_FINGERPRINTS: set[str]              # digest of the stable parts; fixtures' fingerprint included
def check_editable(save_bytes) -> (bool, reason)   # round-trip byte-identical + population parse +
                                                   # fingerprint known -> editable; else read-only
class BackupStore:  # <app data>/backups/<save account>/<YYYYmmdd-HHMMSS>[_label].nrgs, keep last 20
    def backup(path, label="") -> Path; def list() ; def restore(id, target) ; def prune(keep=20)
def safe_write(path, data: bytes, opened_stamp: FileStamp, backups: BackupStore,
               game_running=game_running) -> SaveResult
```
safe_write order: (1) refuse if game running; (2) refuse if file stamp differs from opened_stamp
("the game saved since you opened it — reload"); (3) backup current file; (4) self-check `data`:
reload with SaveFile, verify()==[], every world population parses and validate()==[];
(5) atomic write (tmp + os.replace) ; (6) set mtime to now (Steam Cloud sees local as newest);
(7) return new stamp. Any failure before (5) writes nothing.

## UI (M2-C)
- Read-only banner when `read_only`; edit controls disabled.
- Top bar: Undo / Redo buttons, change counter ("3 changes"), Save button (primary, disabled when
  not dirty), Backups menu (list + restore with confirm).
- Herd panel actions: Heal herd; Add animals (quick: +F, +M, +juvenile number inputs; Advanced:
  table of rows sex/adult/age/template); row checkboxes + "Remove selected"; "Make leader" on a
  row; Move herd (toggle mode → drag the herd marker → Apply/Cancel, shows distance in m).
- Map-level: "Heal all on map" button.
- Change list drawer (bottom-left): items with labels; undone items struck through.
- Save flow: preview modal listing changes and per-species before/after counts → Confirm →
  result toast with backup path; errors shown in the modal.
- Warn on opening a save that is not the newest (`is_newest_save` false) and on opening another
  save / closing with unsaved changes (beforeunload + in-app confirm).
- After every mutating call, redraw from the returned map; keep the selected herd open by
  re-selecting the herd that contains the previously selected leader id (if any).

---------------------------------------------------------------------------------------------
# M2.5 contracts — player marker + fitness/age editing

## Core (`woh2save`)
- `world.PLAYER = 0xA1900FEF`; `world.read_player(world_chunk) -> PlayerPose | None`
  (`PlayerPose(x, y, z, yaw_deg)` in cm/degrees; None if section missing, empty or header
  bytes unexpected). Read-only — never write this section.
- `MapEditor.set_stats(ids, fitness: float | None = None, age: int | None = None)`:
  fitness 0.01..1.00 (stored in `Animal.quality`), age 0..60 and juveniles max 3; atomic.
- `MapEditor.set_fitness(herd, value: float | None = None, low: float | None = None,
  high: float | None = None)`: one value for all members, or uniform random in [low, high].
## API (`EditorApi`)
- `get_player(chunk) -> {x_m, y_m, z_m, yaw_deg, img:[px,py] | null} | null`
- `set_stats(chunk, rev, ids, fitness=None, age=None)` and
  `set_herd_fitness(chunk, rev, herd, value=None, low=None, high=None)` → usual
  `{rev, map, herd, change}`; labels "Set fitness 0.95 on 12 Wood Bison", "Age of #2071 → 8".
- `get_herd` members: add `fitness` (same value as `quality`, keep `quality` for compat) and the
  herd gets `mean_fitness`. `get_map` herds get `mean_fitness`.
## UI
- Player marker: distinct arrow (white with dark outline) pointing along yaw, drawn above herds,
  tooltip "You · x, y m · facing N/NE/...", toggle "Show me" (default on), button "Centre on me".
- Herd panel: column "Fitness" (2 decimals) editable in place (click → number input 0.01–1.00,
  Enter saves, Escape cancels); "Age" editable the same way. Header shows mean fitness.
- Bulk: "Set fitness…" acts on selected rows (or whole herd if none): value, or random range.
- Herd tooltip shows mean fitness.
- M2.5 amendment: `MapEditor.set_fitness(..., ids=None)` and `set_herd_fitness(..., ids=None)` take an
  optional subset of the herd's members (used by the "Set fitness..." dialog on selected rows);
  change `counts` gain an `edited` key; labels for one animal: "Fitness of #id -> 0.33".

---------------------------------------------------------------------------------------------
# M3 contracts — map-wide population and fitness tools

One dialog, three operations, always preview → apply. Every apply is ONE batch (single undo step).
Species selection: one, several, or all species on the map. Herd-type filter: mixed / bachelor /
single (default all). Juveniles never become leaders; leaders are only removed with their whole herd.

## Core (`woh2save.edits.MapEditor`)
- `grow_species` (exists): by_percent / by_count / to_range. Keep as is.
- NEW `shrink_species(species, *, by_percent=None, by_count=None, to_range=None,
  include=..., pick="random", min_herd_size=1, keep_juveniles_ratio=True) -> dict[herd_index, removed ids]`
  - by_percent / by_count: total animals to remove, spread over the species' herds in proportion
    to size (largest-remainder, like grow); to_range (lo, hi): herds above hi are cut to a random
    size in [lo, hi]; herds already in range are untouched.
  - pick: "random" | "oldest" | "lowest_fitness" | "highest_fitness" — which members go first.
  - Never removes a leader unless removing the whole herd is explicitly allowed
    (`allow_empty_herds=False` default → each herd keeps ≥ max(1, min_herd_size)).
  - Deterministic with the editor seed.
- NEW `adjust_fitness(species, *, mode, value=None, low=None, high=None, include=..., ids_filter=None)`
  - mode: "set" (value), "add" (value, may be negative), "multiply" (value), "random" (low, high),
    "raise_to_min" (value: every animal below value is set to value).
  - Result always clamped to 0.01..1.00. Returns {animal_id: (old, new)} for changed animals only.
- species argument everywhere accepts a key, a list of keys, or "*" (all species on the map).

## API (`EditorApi`), all with `rev` and the usual `{rev, map, change}` return
```
preview_population(chunk, op, species, params) -> {per_species:[{key, name, before:{F,M,juvenile,total,mean_fitness},
                      after:{...}}], herds_touched, animals_added, animals_removed, animals_changed}
apply_population(chunk, rev, op, species, params)
# op: "grow" | "shrink" | "fitness"; params carries mode/value/low/high/include/pick/... per op
get_species_summary(chunk) -> [{key, name, F, M, juvenile, total, herds, mean_fitness, min_fitness, max_fitness}]
```
Preview must not change state and must equal the apply result exactly (same RNG state copy).
Change labels: "+152 Wood Bison across 41 herds", "−20% Northwestern Wolf (−81 across 66 herds)",
"Fitness +0.10 on 517 Wood Bison", "Fitness ≥ 0.60 on 3 species (1,204 animals)".

## UI — "Population tools" dialog (top bar button, disabled when read-only)
- Left: species checklist with counts + mean fitness, "All" / "None".
- Operation tabs: Grow / Shrink / Fitness, each with its mode controls and plain-language help.
  Grow: by % | by count | herds to size range; mix "keep herd ratio".
  Shrink: by % | by count | herds down to size range; "remove first: random / oldest / lowest fitness / highest fitness"; minimum herd size.
  Fitness: set to | add | multiply | random between | raise everyone below X to X.
  Herd types: mixed / bachelor / single checkboxes (all three operations).
- Preview table (per species before → after: total, F/M/juv, mean fitness) updates on input
  (debounced); Apply is enabled only after a fresh preview; applying closes the dialog and shows the
  change in the change list; normal Save flow afterwards.

---------------------------------------------------------------------------------------------
# M4 contracts — packaging: single Windows exe, first-run setup, Oodle lookup

## Oodle (`woh2save`)
Way of the Hunter 2 (checked 2026-12-04, Steam build) ships **no** `oo2core_9_win64.dll`: Oodle is
linked into the game exe. So the DLL is optional and `pyooz` is what normally runs.
- `gamedir.find_game_dirs() -> list[Path]`: `$WOH2_GAME_DIR` if set, else the game folder in every
  Steam library (Steam path from the registry + `steamapps/libraryfolders.vdf`). Never raises.
- `gamedir.find_oodle_dll() -> Path | None`: `$WOH2_OODLE_DLL` if it is a file, else the first
  `oo2core_*_win64.dll` below a game folder.
- `get_backend(dll_path=None)`: explicit path -> ctypes. Otherwise a found DLL (silently skipped
  when it cannot be loaded), then `pyooz`. The DLL is never copied or bundled.

## Setup (`woh2editor.setup`, `EditorApi`)
- Settings live in `<app data>/settings.json`: `{setup_done: bool, save_path: str | null}`.
- `EditorApi(first_run=False)`; only the real app passes True.
- `default_save_path()`: the remembered save when it still exists, else the newest one found.
- `setup_status() -> {needed, save_path, auto_save_path, maps: [{chunk, display_name, has_image,
  image_size}]}`: one entry per built-in calibration (New Laurentia, Kilimaya), in chunk order.
- `set_map_image(path, chunk=New Laurentia) -> {has_image, image_size}`: PNG or JPEG only (checked by header). Copied to
  `<app data>/local/maps/<slug>.<ext>`; a calibration override is written for the image's size
  (same size as the built-in one: same numbers; otherwise scaled by width and centred), starting
  from the built-in calibration, to be fine-tuned with Calibrate.
- `finish_setup(save_path=None) -> {save_path}`: the file must exist; a path equal to the
  auto-found one is not remembered (so new accounts are still picked up). Sets `setup_done`.
- Desktop only (`desktop.DesktopApi`): `pick_save() -> str | null`, `pick_image() -> str | null`.

## UI
First start shows the setup dialog (save file, optional map picture, safety note, "Skip for now" /
"Finish"); the "Setup…" button reopens it. Not available in mock mode.

## Exe (`packaging/build_exe.py`)
`python packaging/build_exe.py` -> `dist/WoH2SaveEditor.exe` (one file, no console). Ships the web
UI without `web/mock`, the calibration JSON, Leaflet, `LICENSE` and `THIRD_PARTY_NOTICES.md`. Never ships map images, icons, saves or an
Oodle DLL. The exe name must not start with `WOTH2` (the game-running check).
