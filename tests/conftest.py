"""Shared fixtures. Real saves live OUTSIDE git; point WOH2_FIXTURES at the folder.

Expected files (any subset; tests skip when none are present):
  s1_original.nrgs      first save seen (game-compressed)
  s2_pre_edit.nrgs      save the bison edit was based on
  s3_edited_stored.nrgs our edit (Map01 chunk written as stored Oodle blocks)
  s4_after_play1.nrgs   game re-save after loading the edit
  s5_after_5days.nrgs   game save 5 in-game days later
"""
import os
import pathlib

import pytest

FIXTURE_DIR = pathlib.Path(os.environ.get("WOH2_FIXTURES", "/home/claude/woh2-fixtures"))
SAVE_FILES = sorted(FIXTURE_DIR.glob("*.nrgs")) if FIXTURE_DIR.is_dir() else []


def pytest_generate_tests(metafunc):
    if "save_path" in metafunc.fixturenames:
        metafunc.parametrize("save_path", SAVE_FILES, ids=[p.stem for p in SAVE_FILES])


@pytest.fixture
def save_bytes(save_path):
    return save_path.read_bytes()


@pytest.fixture
def fixture_dir():
    if not SAVE_FILES:
        pytest.skip("no save fixtures; set WOH2_FIXTURES")
    return FIXTURE_DIR


def fixture(name: str) -> pathlib.Path:
    p = FIXTURE_DIR / name
    if not p.exists():
        pytest.skip(f"fixture {name} missing")
    return p
