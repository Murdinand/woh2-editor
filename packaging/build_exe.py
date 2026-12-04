"""Build ``dist/WoH2SaveEditor.exe``:  python packaging/build_exe.py   (needs ``.[build]``).

The file list is explicit on purpose.  The source tree can hold things that must never ship
(``local/`` map pictures and icons, the big mock map image, save copies), so only the web UI
(without its mock backend), the calibration JSON and the licence files are collected.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "src" / "woh2editor"
# Not starting with "WOTH2": the editor treats such a process as the running game.
NAME = "WoH2SaveEditor"
LEGAL_FILES = ("LICENSE", "THIRD_PARTY_NOTICES.md")


def data_files() -> list[tuple[Path, str]]:
    """(source file, folder inside the exe) for everything shipped besides Python code."""
    files = [p for p in (APP / "web").rglob("*")
             if p.is_file() and "mock" not in p.relative_to(APP / "web").parts]
    files += (APP / "maps").glob("*.json")
    shipped = [(p, p.parent.relative_to(ROOT / "src").as_posix()) for p in sorted(files)]
    return shipped + [(ROOT / name, ".") for name in LEGAL_FILES]


def pyinstaller_args() -> list[str]:
    args = [
        str(ROOT / "packaging" / "launch.py"),
        "--name", NAME,
        "--onefile", "--noconsole", "--noconfirm", "--clean",
        "--paths", str(ROOT / "src"),
        "--distpath", str(ROOT / "dist"),
        "--workpath", str(ROOT / "build"),
        "--specpath", str(ROOT / "build"),
        "--hidden-import", "woh2editor.safety",  # imported by name in api.py
        "--hidden-import", "ooz",                # pyooz, imported on first use
    ]
    for source, target in data_files():
        args += ["--add-data", f"{source}{os.pathsep}{target}"]
    return args


def main() -> int:
    import PyInstaller.__main__

    PyInstaller.__main__.run(pyinstaller_args())
    print(f"built {ROOT / 'dist' / (NAME + '.exe')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
