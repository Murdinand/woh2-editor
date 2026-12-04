"""Find the installed game and, if there is one, an Oodle DLL.  Read-only; never raises."""
from __future__ import annotations

import os
import re
from pathlib import Path

__all__ = ["GAME_FOLDER", "find_game_dirs", "find_oodle_dll", "steam_libraries"]

GAME_FOLDER = "Way of the Hunter 2"
_DLL_PATTERN = "oo2core_*_win64.dll"
_VDF_PATH = re.compile(r'"path"\s+"((?:[^"\\]|\\.)*)"')


def _steam_root() -> Path | None:
    try:
        import winreg
    except ImportError:  # not Windows
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            return Path(winreg.QueryValueEx(key, "SteamPath")[0])
    except OSError:
        return None


def steam_libraries(root: Path) -> list[Path]:
    """The Steam folder itself plus every library listed in ``libraryfolders.vdf``."""
    libs = [root]
    try:
        text = (root / "steamapps" / "libraryfolders.vdf").read_text("utf-8", errors="replace")
    except OSError:
        return libs
    for raw in _VDF_PATH.findall(text):
        # VDF escapes backslashes: "G:\\Games\\Steam"
        p = Path(raw.replace("\\\\", "\\"))
        if p not in libs:
            libs.append(p)
    return libs


def find_game_dirs() -> list[Path]:
    """``$WOH2_GAME_DIR`` if set, else the game folder in every Steam library."""
    env = os.environ.get("WOH2_GAME_DIR")
    if env:
        candidates = [Path(env)]
    else:
        root = _steam_root()
        libs = steam_libraries(root) if root else []
        candidates = [lib / "steamapps" / "common" / GAME_FOLDER for lib in libs]
    found = []
    for p in candidates:
        try:
            if p.is_dir():
                found.append(p)
        except OSError:
            continue
    return found


def find_oodle_dll() -> Path | None:
    """``$WOH2_OODLE_DLL`` if it is a file, else an Oodle DLL inside a game folder.

    The current Steam build of the game has no such DLL (Oodle is linked into the game exe),
    so this normally returns None and ``pyooz`` is used.
    """
    env = os.environ.get("WOH2_OODLE_DLL")
    if env and Path(env).is_file():
        return Path(env)
    for game in find_game_dirs():
        try:
            hit = next((p for p in sorted(game.rglob(_DLL_PATTERN)) if p.is_file()), None)
        except OSError:
            continue
        if hit:
            return hit
    return None
