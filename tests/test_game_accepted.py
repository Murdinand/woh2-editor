"""Cross-check: rebuilding our 2026-12-03 edit with the library must reproduce the exact
file the game loaded (s3_edited_stored = s2_pre_edit with only Map01 replaced)."""
from conftest import fixture

from woh2save.container import SaveFile

MAP01 = "Game_0/World_0/Map01"


def test_rebuild_matches_game_accepted_edit():
    pre = SaveFile.load(fixture("s2_pre_edit.nrgs"))
    edited_bytes = fixture("s3_edited_stored.nrgs").read_bytes()
    edited = SaveFile.load(edited_bytes)
    pre.write(MAP01, edited.read(MAP01))
    assert pre.verify() == []
    assert pre.to_bytes() == edited_bytes
