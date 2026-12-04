# CLAUDE.md — woh2-editor

A save editor for **Way of the Hunter 2** (Unreal Engine 5, early access). It opens the game's
save (`SaveData.nrgs`), shows every herd on a map of the reserve, and edits herds, animals,
fitness and whole populations, then writes a valid save back with backups.

Read these before changing anything:
- `docs/HANDOFF.md` — current state, findings, backlog, release checklist. Start here.
- `docs/FORMAT.md` — everything known about the save format, with confidence levels.
- `docs/CONTRACTS.md` — the binding interfaces for every milestone (M0–M3, M2.5).
- `docs/DEVELOPMENT.md` — team workflow and milestone gates.

## Layout
- `src/woh2save/` — format library, no UI: `container.py` (NRGS file + chunks + CRCs),
  `oodle.py` (decompress via game DLL or pyooz; write as stored Kraken blocks), `world.py`
  (section table, next-animal-id, player pose), `population.py` (herds, animals, health,
  state), `edits.py` (MapEditor: all edit operations), `cli.py` (`woh2 info|verify`).
- `src/woh2editor/` — the app: `api.py` (EditorApi, the only thing the UI calls),
  `session.py` (change list, undo/redo, revisions), `safety.py` (safe save pipeline, backups,
  format fingerprint), `calibration.py` + `maps/*.json`, `species.py`, `devserver.py`,
  `__main__.py`, `web/` (index.html, app.js, style.css, vendored Leaflet, mock backend).
- `legacy/` — the original discovery scripts. Reference only, never imported.
- `local/` (git-ignored) — personal map images and species icons. Never commit.

## Commands
```bat
py -3.12 -m venv .venv && .venv\Scripts\activate && pip install -e .[ui,dev]
python -m woh2editor            # desktop window (pywebview)
python -m woh2editor --dev      # same UI in the browser via the dev server
woh2 info <save>                # species table per map
pytest                          # needs WOH2_FIXTURES=<folder of .nrgs copies>; UI tests need playwright
ruff check src tests
```

## Rules that protect people's saves (non-negotiable)
- Never write to a real save outside `safety.safe_write` (game-running check, changed-on-disk
  check by content, backup, self-check, atomic write, mtime bump for Steam Cloud).
- Unknown save formats open read-only (`safety.check_editable`). Add a fingerprint to
  `KNOWN_FINGERPRINTS` only after the game has loaded an edit made on that format.
- Every container/population change must keep the byte-exact round trip on all fixtures.
- Real saves are test fixtures by copy only (`WOH2_FIXTURES`); never commit `.nrgs` files,
  map screenshots or icons.

## Conventions
- Python 3.11+, std lib only in `src/` (pyooz/pywebview optional). Type hints, small modules.
- Every mutating API call takes `rev` and returns `{rev, map, herd?, change}`; ValueError
  messages are shown to the user verbatim, so write them for gamers.
- One edit = one batch = one undo step. Preview must equal apply (copy the RNG state).
- UI: vanilla JS, no build step, no network; escape all inserted text; keyboard Escape order
  inline edit → modal → panel.
- Work in packets: contract in `docs/CONTRACTS.md` first, branch per packet, tests with real
  fixtures, full suite + ruff green before merge, milestone gates checked in game.
