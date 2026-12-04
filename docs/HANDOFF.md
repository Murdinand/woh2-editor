# Handoff — state of the project (2026-12-04)

## Where we are
| Milestone | What | Status |
| --- | --- | --- |
| M0 | Format library: container, Oodle, world sections, population model, edit operations | Done |
| M1 | Read-only viewer: pywebview window, Leaflet map, herd markers, herd panel, calibration | Done, gate passed in game |
| M2 | Editing: heal, add (quick/advanced), remove, leader, move herd, undo/redo, safe save, backups | Done, gate passed in game (move + add confirmed) |
| M2.5 | Player marker (from save), fitness + age editing, bulk set fitness | Done, fitness edit confirmed in game |
| M3 | Population tools: grow / shrink / fitness, per species or all, preview = apply | Done, tested end to end on a save copy; in-game check pending |

514 tests (unit, real-save fixtures, Playwright UI against mock and real backend). Ruff clean.

## How it was built
Opus coordinated and reviewed; Sonnet wrote the main packets; Haiku did scaffolding, CLI and
lint. Each packet: contract in `docs/CONTRACTS.md` → own branch/worktree → tests on real saves →
Opus review (several real bugs were caught here, e.g. a refused save reported as success) →
merge → in-game gate. Keep working this way.

## Key findings (details in FORMAT.md)
- Saves are `NRGS` containers of Oodle-Kraken-compressed Unreal archives with CRC32s. We write
  edited chunks as *stored* Kraken blocks; the game accepts them and recompresses on its next save.
- Population section `0xcb8501e0` per map: herds (transform + member ids), 105-byte animal
  records, health entries, per-animal state, asset name table. Animal IDs are per map;
  `0xbde5d9da` is the next-ID counter.
- Herd positions are live (they move with the animals), not the static icons of the in-game map.
- Player pose: section `0xa1900fef` (transform, yaw only).
- Animal "quality" float 0.10–1.00 is fixed per animal; working name **fitness** (user confirmed
  editing it works in game). Wood Bison mean fitness was 0.39 vs ~0.55 for other species —
  likely why bison herds show "vulnerable". Test pending: raise bison fitness, check status.
- Added animals persist; the game later splits young bulls into their own groups.

## Maps
- New Laurentia (`Game_0/World_0/Map01`): calibrated on a stitched online terrain map,
  linear `cm_per_px = 577.5`, `origin_px = (932, 876)`, about ±20 m. Image in `local/maps/`.
- Kilimaya (`Map02`) and the Hub parse fine; no map image/calibration yet.

## Backlog (rough priority)
1. Game-style species icons on the map (white silhouettes already cut into `local/icons/`,
   tint per species, size by herd; toggle back to dots).
2. Overlapping-herd picker (a click in a dense area can open a neighbour).
3. In-game experiments: does mean fitness drive herd status? Is "quality" exactly the
   binocular fitness value?
4. Kilimaya: map image + calibration (same method: keep land animals out of water).
5. Research: vehicle (`0x60be78f0`), discovered herds / exploration, money and skill points,
   tents, need zones / static herd icons. Build a save-diff tool first.
6. Update the removed-animals list when culling (not needed so far, keep watching).
7. Packaging: PyInstaller exe, first-run wizard (find save, pick map image), Oodle via the
   player's own `oo2core_9_win64.dll`.

## Community release checklist
- [ ] Pick a licence (suggest MIT for code) and add `LICENSE`.
- [ ] Public GitHub repo (only code, docs, calibration JSON; never saves, screenshots or icons).
- [ ] Map images and icons: the current ones come from a third-party online map and are for
      personal use only. Ship without them: let users supply their own image (stitch helper +
      auto-calibration), or derive a map from game files the user owns.
- [ ] Oodle: never bundle the DLL; load it from the user's game folder.
- [ ] Read THQ Nordic / Nine Rocks Games EULA and modding stance; add a clear disclaimer
      ("unofficial, back up your saves, may break with game updates").
- [ ] Version safety: unknown save formats open read-only; publish how to report a new fingerprint.
- [ ] Windows exe build + install steps, screenshots, short video; Nexus Mods page + GitHub release.
- [ ] Issue templates (bug with save fingerprint, new game version).
