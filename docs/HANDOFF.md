# Handoff — state of the project (2026-12-04)

## Where we are
| Milestone | What | Status |
| --- | --- | --- |
| M0 | Format library: container, Oodle, world sections, population model, edit operations | Done |
| M1 | Read-only viewer: pywebview window, Leaflet map, herd markers, herd panel, calibration | Done, gate passed in game |
| M2 | Editing: heal, add (quick/advanced), remove, leader, move herd, undo/redo, safe save, backups | Done, gate passed in game (move + add confirmed) |
| M2.5 | Player marker (from save), fitness + age editing, bulk set fitness | Done, fitness edit confirmed in game |
| M3 | Population tools: grow / shrink / fitness, per species or all, preview = apply | Done, tested end to end on a save copy; in-game check pending |
| M4 | Single Windows exe, first-run setup (save + own map picture), Oodle lookup | Done, owner tried the exe 2026-12-04 |

514 tests (unit, real-save fixtures, Playwright UI against mock and real backend). Ruff clean.

## How it was built
Opus coordinated and reviewed; Sonnet wrote the main packets; Haiku did scaffolding, CLI and
lint. Each packet: contract in `docs/CONTRACTS.md` → own branch/worktree → tests on real saves →
Opus review (several real bugs were caught here, e.g. a refused save reported as success) →
merge → in-game gate. Keep working this way.

## Key findings (details in FORMAT.md)
- Per-animal state entries are 40 + 18k bytes and k reaches at least 15 (310 bytes). Until
  2026-12-04 the parser only tried k <= 11, so such saves took ~40 s to open and one entry
  boundary could be read wrong. Fixed in `population._walk_state` (`tests/test_state_walk.py`).
- The Steam build of the game ships **no** `oo2core_9_win64.dll` (Oodle is linked into the game
  exe; checked 2026-12-04). The editor runs on `pyooz` (GPLv3+), bundled in our exe. A DLL is
  used only if one is found in the game folder or named by `WOH2_OODLE_DLL` (that path has not
  been tried against a real DLL).
- Exe: `pip install -e .[build]`, `python packaging/build_exe.py` -> `dist/WoH2SaveEditor.exe`.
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
- Kilimaya (`Map02`): calibrated 2026-12-04 from three landmark saves (player position on the lodge,
  the far-west cabin and the far-east cabin, matched to pin positions on a stitched online terrain
  map, 3128 x 2343 px): `cm_per_px = 435.56`, `origin_px = (1333.8, 1170.1)`, residuals 11-25 m.
  Check: all 631 herds in a real save land inside the image. Image goes in `local/maps/kilimaya.png`
  (3 strips stitched; never committed). To recalibrate another map or image:
  `python -m woh2editor.landmark_fit --map Game_0/World_0/Map02 save1.nrgs:PX,PY save2.nrgs:PX,PY ...`
  (read-only; each save is made while standing on a recognisable spot). In-game gate pending.
- The Hub parses fine; no map image/calibration.

## Backlog (rough priority)
1. Game-style species icons on the map (white silhouettes already cut into `local/icons/`,
   tint per species, size by herd; toggle back to dots).
2. Overlapping-herd picker (a click in a dense area can open a neighbour).
3. In-game experiments: does mean fitness drive herd status? Is "quality" exactly the
   binocular fitness value?
4. Kilimaya: map and calibration done (landmark method); only the in-game gate is left.
5. Research: vehicle (`0x60be78f0`), discovered herds / exploration, money and skill points,
   tents, need zones / static herd icons. Build a save-diff tool first.
6. Update the removed-animals list when culling (not needed so far, keep watching).
7. Map picture: a user's own picture only gets an estimated calibration; nudging a differently
   framed one is slow. Two-point calibration (click two known spots) would fix that.

## Community release checklist
- [x] Licence: GPL-3.0-or-later for the whole project (decided 2026-12-04; needed because the exe
  bundles `pyooz`). `LICENSE` and `THIRD_PARTY_NOTICES.md` added; update the notices when a
  bundled dependency changes.
- [x] Public repo and downloads: https://github.com/Murdinand/woh2-editor (releases hold the exe; Nexus quarantined the exe upload).
  The release notes point to the `pyooz` source on PyPI.
- [ ] Map images and icons: the current ones come from a third-party online map and are for
      personal use only. Ship without them: let users supply their own image (stitch helper +
      auto-calibration), or derive a map from game files the user owns.
- [x] Oodle: no DLL is bundled (the game has none to load; see Key findings).
- [x] Third-party notices are bundled in the exe.
- [ ] Read the EULA of Way of the Hunter 2 itself (its Steam page did not load for us on
      2026-12-04). THQ Nordic's general EULA covers mods made with an SDK and says nothing about
      save editors. The disclaimer is in README, the zip's README.txt and the Nexus text.
- [x] Version safety: unknown save formats open read-only and show a format code to report.
- [x] Windows exe build + install steps (README).
- [x] Nexus page text (`docs/nexus/`), release files (`python packaging/make_release.py` ->
      `dist/release/`), version 0.9.0 beta, issue templates.
- [ ] Short video (optional); update the Nexus page from `docs/nexus/`. Commit to the public repo
      only with a GitHub noreply email. `docs/PROJECT_INSTRUCTIONS.md` stays local (git-ignored).
