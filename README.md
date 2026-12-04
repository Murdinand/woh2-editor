# WoH2 Save Editor

An unofficial save editor for **Way of the Hunter 2**. It opens your save (`SaveData.nrgs`), shows every herd on a map of the reserve, and lets you edit herds, animals, fitness and whole populations. It then writes a valid save back, with a backup made first.

> **Unofficial tool.** This project is not made, supported or endorsed by Nine Rocks Games or THQ Nordic. Editing saves can break them, and a game update can change the save format at any time. **Back up your saves before you use it.**

## What it does

**Map and viewing**
- Every herd of the selected map, drawn at its live position (herds move with their animals, so this is not the static in-game map icons).
- Your player position from the save, with a "Centre on me" button.
- A herd panel per herd: each animal's sex, age, fitness, health and leader flag.
- A species filter and a per-map species summary.

**Editing**
- Heal one herd, or every wounded animal on the map.
- Add animals to a herd: a quick add (number of females and males) or an advanced add (row by row).
- Remove selected animals, change the herd leader, and move a whole herd on the map.
- Edit fitness and age per animal, or set the fitness of a whole herd at once.
- Population tools: grow or shrink a species (or all species) and change fitness map-wide. The preview shows exactly what will be applied.
- Undo and redo (Ctrl+Z / Ctrl+Y), a change list, and "Discard all" until you save.

**Safety**
- A backup of the save is made before every write. Backups can be listed and restored from the editor.
- The editor refuses to save while the game is running, or when the save changed on disk after you opened it.
- Every written file is checked before it replaces your save, and the write is atomic (no half-written files).
- Save formats the editor has not been tested on open read-only.

## Supported maps

| Map | Status |
| --- | --- |
| New Laurentia | Fully supported: viewing, editing, map calibration |
| Kilimaya | Save data reads fine; map calibration included (about 25 m accuracy), bring your own picture |
| Hub | Save data reads fine; not a hunting map |

## Project status

| Milestone | What | Status |
| --- | --- | --- |
| M0 | Save format library: container, Oodle, world sections, population model | Done |
| M1 | Read-only viewer: window, map, herd markers, herd panel, calibration | Done, checked in game |
| M2 | Editing: heal, add, remove, leader, move herd, undo/redo, safe save, backups | Done, checked in game |
| M2.5 | Player marker, fitness and age editing, herd fitness | Done, checked in game |
| M3 | Population tools: grow, shrink, fitness per species or for all | Done; in-game check pending |

Edits that have been confirmed to load and survive the game's own re-save: moving a herd, adding animals and changing fitness. The game later splits added young males into their own groups, as it does for its own animals.

## Requirements

- Windows 10 or 11 with the Microsoft Edge WebView2 Runtime (already part of Windows 11 and of up-to-date Windows 10).
- Way of the Hunter 2, installed.

## Installation

1. Download `WoH2SaveEditor-<version>.zip` from [Releases](https://github.com/Murdinand/woh2-editor/releases) and extract it to a folder of your choice. Nothing is installed, and you do not need Python. Do not put it in the game folder, and do not use a mod manager: it is a program of its own.
   Then run `WoH2SaveEditor.exe`.
2. The exe is not code-signed, so Windows SmartScreen may warn you the first time: choose **More info**, then **Run anyway**, if you trust where you downloaded it from. Some antivirus programs also flag unsigned single-file Python programs.
3. The setup window opens on the first start. It fills in your newest save (`%LOCALAPPDATA%\WOTH2\Saved\SaveGames\Account_*\SaveData.nrgs`). Use **Browse** to pick another one.
4. Optionally choose your own map picture (see below), then press **Finish**. The **Setup…** button brings this window back later.

To remove the editor, delete the exe. Its settings and your backups stay in `%APPDATA%\woh2-editor\`.

### Running from source

```bat
git clone https://github.com/Murdinand/woh2-editor.git
cd woh2-editor
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -e .[ui,oodle]
python -m woh2editor
```

`python -m woh2editor --save <path>` opens a specific save, and `--dev` opens the editor in your web browser instead of its own window.

To build the exe yourself: `pip install -e .[build]`, then `python packaging/build_exe.py`. The result is `dist\WoH2SaveEditor.exe`.

### Map image

The editor does not include a map picture of the reserve, because the available ones belong to other people. Without an image the herds are drawn on a grid, which still works for editing. To see a real map behind the herds:

1. Get a top-down PNG or JPEG picture of New Laurentia or Kilimaya.
2. Open **Setup…**, choose the picture in that map's field and press **Finish**.
3. Use **Calibrate** to line the herds up with the picture, then press **Save** in that panel. A picture that is framed very differently from a full overhead view of the reserve can take many steps to line up.

A helper to stitch and calibrate a map automatically is planned.

### Oodle decompression

Way of the Hunter 2 compresses its saves with Oodle, and the game does not ship an Oodle DLL. The editor reads saves with [pyooz](https://pypi.org/project/pyooz/) (GPLv3 or later), an open-source decompressor that is built into the exe. If you set `WOH2_OODLE_DLL` to an `oo2core_9_win64.dll` of your own, it is used instead. No Oodle DLL is shipped with this editor.

## How to use it safely

1. **Close the game** before you open a save you want to edit.
2. **Turn off Steam Cloud** for the game while you test edits, or Steam may replace your edited save with the cloud copy.
3. Make your edits, then press **Save**. A backup is made first.
4. Start the game and load the save. Keep the backup until the game has loaded the edited save and saved it again itself.
5. If anything looks wrong, restore the backup from the editor.

Backups are stored in `%APPDATA%\woh2-editor\backups\`, one folder per save account.

## Command-line tools

These only read the save:

```bat
woh2 info <save>     :: maps, animal and herd counts, species table
woh2 verify <save>   :: checks the file for problems
```

## Reporting problems

When the game updates and the editor opens your save read-only, or a save will not open, please [open an issue](https://github.com/Murdinand/woh2-editor/issues) (or use the mod page's Bugs tab) with the message the editor shows, including the format code if there is one, and your game version. Do not attach your save unless you are asked to, and never attach a save you cannot afford to lose.

---

## For developers

### Layout

- `src/woh2save/`: the save format library, pure Python with no UI. Container and CRCs, Oodle, world sections, population model, and every edit operation (`MapEditor`).
- `src/woh2editor/`: the app. `api.py` is the only thing the UI calls; `session.py` holds the change list and undo/redo; `safety.py` holds the safe-save pipeline, backups and format fingerprints; `web/` is the vanilla JS UI with a vendored Leaflet.
- `legacy/`: the original discovery scripts, for reference only.
- `local/` (git-ignored): personal map images and icons. Never commit these.

### Dev setup

```bat
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -e .[ui,dev]
```

### Tests

```bat
set WOH2_FIXTURES=C:\woh2-fixtures
pytest
```

`WOH2_FIXTURES` points at a folder of **copies** of real `.nrgs` saves; the expected file names are in `tests/conftest.py`. Tests that need real saves are skipped without it. UI tests use Playwright against both the mock and the real backend.

Real saves are never committed to this repository.

### Lint and format

```bat
ruff check src tests packaging
ruff format .
```

### Documentation

- `docs/HANDOFF.md`: current state, findings, backlog and release checklist. Start here.
- `docs/FORMAT.md`: everything known about the save format, with confidence levels.
- `docs/CONTRACTS.md`: the interfaces for every milestone.
- `docs/DEVELOPMENT.md`: workflow and milestone gates.

## Licence

Copyright (C) 2026 the WoH2 Save Editor authors.

This program is free software: you can redistribute it and/or modify it under the terms of the GNU General Public License as published by the Free Software Foundation, either version 3 of the License, or (at your option) any later version. It is distributed in the hope that it will be useful, but **without any warranty**; without even the implied warranty of merchantability or fitness for a particular purpose. See [LICENSE](LICENSE) for the full text.

Components bundled in the exe, and their licences, are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
