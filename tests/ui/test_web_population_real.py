"""M3 end to end: the Population tools dialog driving the REAL engine and safety pipeline on a
COPY of a real save. Grow bison, shrink wolves (oldest first), raise all fitness to >= 0.6,
save through the preview, reopen from disk and check every number."""

import os
import pathlib
import re
import shutil
import threading

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from woh2editor import devserver, safety  # noqa: E402
from woh2editor.api import EditorApi  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[2]
SHOTS = ROOT / "_shots"
FIXTURES = pathlib.Path(os.environ.get("WOH2_FIXTURES", "/home/claude/woh2-fixtures"))
SRC = FIXTURES / "s6_after_m2_edit.nrgs"
CHUNK = "Game_0/World_0/Map01"
BISON, WOLF = "BisonBisonAthabascae", "CanisLupusOccidentalis"

pytestmark = pytest.mark.skipif(not SRC.is_file(), reason="real save missing")


def summary(path):
    api = EditorApi()
    api.open_save(str(path))
    return {s["key"]: s for s in api.get_species_summary(CHUNK)}


def run_op(page, species, tab, mode_label, fields, pick=None):
    page.click("#pop-btn")
    page.wait_for_selector("#pop-dialog #pop-species li")
    if species == "*":
        page.click("#pop-sp-all")
    else:
        page.click("#pop-sp-none")
        page.get_by_label(re.compile(rf"^{species},")).check()
    page.click(f"#pop-tab-{tab}")
    page.get_by_label(mode_label).check()
    for k, v in fields.items():
        page.fill(f"#pop-f-{k}", str(v))
    if pick:
        page.select_option("#pop-pick", pick)
    page.wait_for_function("document.getElementById('pop-apply').disabled === false",
                           timeout=10000)
    page.click("#pop-apply")
    page.wait_for_selector("#pop-dialog", state="detached")


def test_population_tools_real_backend(tmp_path, monkeypatch):
    monkeypatch.setenv("WOH2_EDITOR_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(safety, "_list_processes", lambda: ["explorer.exe"])
    save = tmp_path / "SaveGames" / "Account_1" / "SaveData.nrgs"
    save.parent.mkdir(parents=True)
    shutil.copyfile(SRC, save)
    before = summary(save)

    api = EditorApi()
    server = devserver.make_server(api, port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/index.html"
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

        run_op(page, "Wood Bison", "grow", "By percent", {"value": 20})
        run_op(page, "Northwestern Wolf", "shrink", "By percent", {"value": 25}, pick="oldest")
        run_op(page, "*", "fitness", "Raise everyone below X to X", {"value": 0.6})
        page.wait_for_function(
            "document.getElementById('changes-btn').textContent.startsWith('3 change')")
        SHOTS.mkdir(exist_ok=True)

        page.click("#save-btn")
        page.wait_for_selector("text=Save to file")
        page.screenshot(path=str(SHOTS / "m3_real_save_preview.png"))
        page.click("text=Save to file")
        page.wait_for_selector("#toast:has-text('Saved')")
        browser.close()
    server.shutdown()

    assert errors == []
    after = summary(save)
    assert after[BISON]["total"] == before[BISON]["total"] + round(before[BISON]["total"] * 0.2)
    assert after[WOLF]["total"] == before[WOLF]["total"] - round(before[WOLF]["total"] * 0.25)
    for key, s in after.items():
        assert s["min_fitness"] >= 0.6 - 1e-6, (key, s["min_fitness"])
    untouched = set(before) - {BISON, WOLF}
    for key in untouched:
        assert after[key]["total"] == before[key]["total"], key
