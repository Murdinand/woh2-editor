# woh2-editor

A personal save editor for Way of the Hunter 2. The first target is the New Laurentia map. It edits the game's `SaveData.nrgs` files, for example to change animal herds and populations.

This is a personal project, not an official tool from the game's publisher.

## Status

M0: core library in progress. The goal of M0 is that unchanged saves rebuild byte for byte. No editing features are usable yet.

## Architecture

- Python core package `woh2save` handles the save container, world sections and population model. It is pure Python with no UI code.
- Desktop window `woh2editor` will be a pywebview app with HTML/JS and a Leaflet map. This arrives in M1.
- A PyInstaller exe for Windows will be built later.
- Oodle decompression uses the game's own `oo2core_9_win64.dll` from your installed copy of the game, or the optional `pyooz` package.

## Windows dev setup

```bat
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -e .[dev]
```

Oodle support for the game DLL needs Windows. Install the optional `pyooz` extra to decompress without the game DLL (a compiled Kraken decoder; also used by the tests): `pip install -e .[oodle]`.

## Run the editor

```bat
pip install -e .[ui]
python -m woh2editor
```

This opens the editor in a window. Use `python -m woh2editor --save <path>` to open a save at start. `--dev` opens the same UI in your browser instead (no pywebview needed):

```bat
python -m woh2editor --dev
```

To see what is in a save from the command line, run `woh2 info <save>`. It lists each map with its animal count, herd count and species table. `woh2 verify <save>` checks the file for problems. Both commands only read the save.

## Running tests

```bat
pytest
```

Tests that need real saves are skipped when no fixtures are found.

## Test saves

Real saves are not in this repository and must never be committed. Point the `WOH2_FIXTURES` environment variable at a folder holding copies of your `.nrgs` files:

```bat
set WOH2_FIXTURES=C:\woh2-fixtures
pytest
```

The expected file names are listed in `tests/conftest.py`. Use copies, not the live save folder.

## Lint and format

```bat
ruff check .
ruff format .
```

Settings are in `ruff.toml`. The `legacy/` folder is excluded.

## Safety rules

- Back up your saves before you write any edited file. Keep the backup until the edited save has loaded in the game and been saved again by it.
- Close the game before you edit or copy a save. Otherwise the game may overwrite your changes or read a half-written file.
- Steam Cloud can overwrite local edits with the cloud copy. Turn off Steam Cloud sync for the game while you test edits, or check the cloud copy after each session.
- Work on copies while testing. Do not run experiments on your only copy of a save.

## Documentation

- `docs/FORMAT.md` describes what is known about the save format.
- `docs/CONTRACTS.md` defines the M0 module interfaces.
- `docs/DEVELOPMENT.md` describes the team workflow and milestone gates.
- `legacy/` holds the discovery scripts that the new package replaces.
