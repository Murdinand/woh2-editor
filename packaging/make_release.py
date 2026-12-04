"""Make the release files in ``dist/release``:  python packaging/make_release.py

``WoH2SaveEditor-<version>.zip``             what players download (run build_exe.py first)
``WoH2SaveEditor-<version>-source.zip``      the matching source code (the GPL asks for it)
``WoH2SaveEditor-<version>-nexus-link.zip``  text only, for a mod page that may not host an exe
"""
from __future__ import annotations

import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "dist" / "release"
RELEASES_URL = "https://github.com/Murdinand/woh2-editor/releases"
PLAYER_FILES = {
    "WoH2SaveEditor.exe": ROOT / "dist" / "WoH2SaveEditor.exe",
    "README.txt": ROOT / "packaging" / "README.txt",
    "LICENSE": ROOT / "LICENSE",
    "THIRD_PARTY_NOTICES.md": ROOT / "THIRD_PARTY_NOTICES.md",
}
# Notes that only concern the author's own machine.
NOT_IN_SOURCE = {"docs/PROJECT_INSTRUCTIONS.md"}
NOT_IN_SOURCE_DIRS = (".vscode/", "local/")
FORBIDDEN_SUFFIXES = (".nrgs", ".dll", ".jpg", ".jpeg", ".tgz", ".zip")


def source_files() -> list[str]:
    """Tracked and new files that git does not ignore, minus the private ones."""
    out = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
        cwd=ROOT, capture_output=True, check=True,
    ).stdout.decode("utf-8")
    names = sorted(n for n in out.split("\0") if n and (ROOT / n).is_file())
    return [n for n in names
            if n not in NOT_IN_SOURCE and not n.startswith(NOT_IN_SOURCE_DIRS)]


def check_source(names: list[str]) -> None:
    """Refuse to pack saves, DLLs or pictures (Leaflet's own icons are fine)."""
    bad = [n for n in names
           if n.lower().endswith(FORBIDDEN_SUFFIXES)
           or (n.lower().endswith(".png") and "/vendor/leaflet/" not in n)]
    if bad:
        raise SystemExit(f"refusing to pack: {bad}")


def write_zip(target: Path, files: dict[str, Path]) -> None:
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for name, path in files.items():
            z.write(path, name)
    print(f"{target}  ({target.stat().st_size:,} bytes, {len(files)} files)")


def main() -> int:
    version = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]
    missing = [str(p) for p in PLAYER_FILES.values() if not p.is_file()]
    if missing:
        raise SystemExit(f"missing: {missing} (run packaging/build_exe.py first)")
    names = source_files()
    check_source(names)
    OUT.mkdir(parents=True, exist_ok=True)
    base = f"WoH2SaveEditor-{version}"
    write_zip(OUT / f"{base}.zip", PLAYER_FILES)
    write_zip(OUT / f"{base}-source.zip", {f"{base}-source/{n}": ROOT / n for n in names})
    link = OUT / f"{base}-nexus-link.zip"
    with zipfile.ZipFile(link, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("DOWNLOAD.txt", f"WoH2 Save Editor is downloaded from GitHub:\n{RELEASES_URL}\n")
    print(link)
    return 0


if __name__ == "__main__":
    sys.exit(main())
