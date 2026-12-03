"""CLI: ``woh2 info`` / ``woh2 verify`` on a real save, and the editor's argument parsing."""

from __future__ import annotations

import pytest
from conftest import fixture

from woh2editor.__main__ import DEFAULT_PORT, build_parser
from woh2save.cli import main

BISON = "BisonBisonAthabascae"


def test_info_lists_species(capsys):
    code = main(["info", str(fixture("s5_after_5days.nrgs"))])
    out = capsys.readouterr().out
    assert code == 0
    assert BISON in out
    assert "Map01" in out


def test_verify_reports_ok(capsys):
    code = main(["verify", str(fixture("s5_after_5days.nrgs"))])
    assert code == 0
    assert capsys.readouterr().out.strip() == "OK"


@pytest.mark.parametrize("command", ["info", "verify"])
def test_missing_file_exits_1(command, tmp_path, capsys):
    code = main([command, str(tmp_path / "missing.nrgs")])
    assert code == 1
    assert "error" in capsys.readouterr().err


def test_editor_parser_defaults():
    ns = build_parser().parse_args([])
    assert ns.dev is False
    assert ns.port == DEFAULT_PORT == 8765
    assert ns.save is None


def test_editor_parser_flags():
    ns = build_parser().parse_args(["--dev", "--port", "9001", "--save", "SaveData.nrgs"])
    assert ns.dev is True
    assert ns.port == 9001
    assert ns.save == "SaveData.nrgs"


def test_editor_parser_rejects_bad_port():
    with pytest.raises(SystemExit):
        build_parser().parse_args(["--port", "not-a-number"])
