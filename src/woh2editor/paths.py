"""Locations: app data dir, repo root, default save."""
from __future__ import annotations

import os
import sys
from pathlib import Path


def app_data_dir() -> Path:
    """``$WOH2_EDITOR_HOME`` if set, else ``%APPDATA%/woh2-editor`` on Windows,
    ``~/.woh2-editor`` elsewhere.  Not created here."""
    env = os.environ.get("WOH2_EDITOR_HOME")
    if env:
        return Path(env)
    if os.name == "nt" and os.environ.get("APPDATA"):
        return Path(os.environ["APPDATA"]) / "woh2-editor"
    return Path.home() / ".woh2-editor"


def is_frozen() -> bool:
    """True inside the packaged exe."""
    return bool(getattr(sys, "frozen", False))


def repo_root() -> Path:
    """First ancestor of this file holding ``pyproject.toml`` (source checkout; holds ``local/``)
    (falls back to the grand-parent of ``src``)."""
    here = Path(__file__).resolve()
    for p in here.parents:
        if (p / "pyproject.toml").is_file():
            return p
    return here.parents[2]


def web_dir() -> Path:
    return Path(__file__).resolve().parent / "web"


def default_save_path() -> str | None:
    """Newest ``%LOCALAPPDATA%/WOTH2/Saved/SaveGames/Account_*/SaveData.nrgs`` or None."""
    base = os.environ.get("LOCALAPPDATA")
    if not base:
        return None
    root = Path(base) / "WOTH2" / "Saved" / "SaveGames"
    try:
        found = [p for p in root.glob("Account_*/SaveData.nrgs") if p.is_file()]
        return str(max(found, key=lambda p: p.stat().st_mtime)) if found else None
    except OSError:
        return None
