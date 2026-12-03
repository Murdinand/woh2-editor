"""M2 end to end through the UI with the REAL backend and safety pipeline, on a COPY of a save:
open -> quick-add to a Wood Bison herd -> undo/redo -> save via preview -> file on disk has it."""

import os
import pathlib
import shutil
import threading

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from woh2editor import devserver, safety  # noqa: E402
from woh2editor.api import EditorApi  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[2]
SHOTS = ROOT / "_shots"
FIXTURES = pathlib.Path(os.environ.get("WOH2_FIXTURES", "/home/claude/woh2-fixtures"))
SRC = FIXTURES / "s5_after_5days.nrgs"
CHUNK = "Game_0/World_0/Map01"

pytestmark = pytest.mark.skipif(not SRC.is_file(), reason="real save missing")


def totals(path):
    api = EditorApi()
    api.open_save(str(path))
    return {s["key"]: s["total"] for s in api.get_map(CHUNK)["species"]}


def test_edit_and_save_through_ui(tmp_path, monkeypatch):
    monkeypatch.setenv("WOH2_EDITOR_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(safety, "_list_processes", lambda: ["explorer.exe"])
    save = tmp_path / "SaveGames" / "Account_1" / "SaveData.nrgs"
    save.parent.mkdir(parents=True)
    shutil.copyfile(SRC, save)
    before = totals(save)

    api = EditorApi()
    server = devserver.make_server(api, port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/index.html"
    SHOTS.mkdir(exist_ok=True)
    errors = []
    with sync_api.sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception as e:
            pytest.skip(f"chromium unavailable: {e}")
        page = browser.new_page(viewport={"width": 1600, "height": 900})
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: m.type == "error"
                and "favicon" not in m.location.get("url", "") and errors.append(m.text))
        page.goto(url)
        page.fill("#save-path", str(save))
        page.click("#open-btn")
        page.wait_for_function("+document.getElementById('map').dataset.herdMarkers > 0")
        assert not page.locator("#save-btn").is_enabled()          # clean after open

        herds = api.get_map(CHUNK)["herds"]
        pts = {h["index"]: page.evaluate(f"window.__woh2.herdPoint({h['index']})") for h in herds}

        def isolated(h):
            x, y = pts[h["index"]]
            return all((x - ox) ** 2 + (y - oy) ** 2 > 22**2
                       for i, (ox, oy) in pts.items() if i != h["index"])

        herd = max((h for h in herds if h["species"] == "BisonBisonAthabascae"
                    and h["type"] == "mixed" and isolated(h)), key=lambda h: h["size"])
        # open the herd panel via the same code path a click uses
        
        x, y = page.evaluate(f"window.__woh2.herdPoint({herd['index']})")
        box = page.locator("#map").bounding_box()
        page.mouse.click(box["x"] + x, box["y"] + y)
        page.wait_for_selector("#herd-panel:not([hidden]) #herd-body tr")
        n0 = page.locator("#herd-body tr").count()
        assert "Wood Bison" in page.locator("#herd-title").inner_text()

        page.fill("#qa-f", "2")
        page.fill("#qa-m", "1")
        page.click("#qa-btn")
        page.wait_for_function(f"document.querySelectorAll('#herd-body tr').length === {n0 + 3}")
        page.click("#undo-btn")
        page.wait_for_function(f"document.querySelectorAll('#herd-body tr').length === {n0}")
        page.click("#redo-btn")
        page.wait_for_function(f"document.querySelectorAll('#herd-body tr').length === {n0 + 3}")
        assert page.locator("#save-btn").is_enabled()

        page.click("#save-btn")
        page.wait_for_selector("text=Save to file")
        page.screenshot(path=str(SHOTS / "m2_real_save_preview.png"))
        page.click("text=Save to file")
        page.wait_for_selector("#toast:has-text('Saved')")
        page.screenshot(path=str(SHOTS / "m2_real_after_save.png"))
        
        page.wait_for_function("document.getElementById('save-btn').disabled")
        browser.close()
    server.shutdown()

    assert errors == []
    after = totals(save)
    assert after["BisonBisonAthabascae"] == before["BisonBisonAthabascae"] + 3
    assert sum(after.values()) == sum(before.values()) + 3
    backups = list((tmp_path / "home" / "backups").rglob("*.nrgs"))
    assert len(backups) == 1 and backups[0].read_bytes() == SRC.read_bytes()
