"""End-to-end UI test against the real dev server + a real save (skips without fixtures/browser)."""

import json
import os
import pathlib
import threading

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from woh2editor import devserver  # noqa: E402
from woh2editor.api import EditorApi  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[2]
SHOTS = ROOT / "_shots"
FIXTURES = pathlib.Path(os.environ.get("WOH2_FIXTURES", "/home/claude/woh2-fixtures"))
SAVE = FIXTURES / "s5_after_5days.nrgs"
IMAGE = ROOT / "local" / "maps" / "new_laurentia.png"
CHUNK = "Game_0/World_0/Map01"

pytestmark = pytest.mark.skipif(
    not (SAVE.is_file() and IMAGE.is_file()), reason="real save or local map image missing"
)


def marker_count(page):
    return int(page.evaluate("document.getElementById('map').dataset.herdMarkers"))


def test_real_ui_flow(tmp_path, monkeypatch):
    monkeypatch.setenv("WOH2_EDITOR_HOME", str(tmp_path))
    api = EditorApi()
    server = devserver.make_server(api, port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/index.html"
    SHOTS.mkdir(exist_ok=True)
    errors = []
    try:
        with sync_api.sync_playwright() as p:
            try:
                browser = p.chromium.launch()
            except Exception as e:  # browser binary not installed
                pytest.skip(f"chromium unavailable: {e}")
            page = browser.new_page(viewport={"width": 1600, "height": 900})
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on(
                "console",
                lambda m: (
                    m.type == "error"
                    and "favicon" not in m.location.get("url", "")
                    # backends without the M2 session API answer 404; the UI falls back to read-only
                    and "get_state" not in m.location.get("url", "")
                    and errors.append(m.text)
                ),
            )
            page.goto(url)
            page.fill("#save-path", str(SAVE))
            page.click("#open-btn")
            page.wait_for_function(
                "document.getElementById('map').dataset.herdMarkers > 0", timeout=120000
            )

            # real image, not the grid
            page.wait_for_selector("img.leaflet-image-layer")
            assert (
                page.evaluate("document.querySelector('img.leaflet-image-layer').naturalWidth")
                == 2345
            )
            assert "no map image" not in page.locator("#st-animals").inner_text()
            assert page.locator(".grid-label").count() == 0
            # the wide image fits the window on load
            bounds = page.evaluate(
                """(() => {
                const r = document.querySelector('img.leaflet-image-layer').getBoundingClientRect();
                const m = document.getElementById('map').getBoundingClientRect();
                return [r.left >= m.left - 1, r.right <= m.right + 1,
                        r.top >= m.top - 1, r.bottom <= m.bottom + 1];
                })()"""
            )
            assert all(bounds), bounds

            herds = api.get_map(CHUNK)["herds"]
            assert marker_count(page) == len(herds) == 660
            page.screenshot(path=str(SHOTS / "real_overview.png"))

            # click an isolated Woods Bison herd
            pts = {
                h["index"]: page.evaluate(f"window.__woh2.herdPoint({h['index']})") for h in herds
            }

            def isolated(h):
                x, y = pts[h["index"]]
                return all(
                    (x - ox) ** 2 + (y - oy) ** 2 > 22**2
                    for i, (ox, oy) in pts.items()
                    if i != h["index"]
                )

            bison = [h for h in herds if h["name"] == "Woods Bison" and isolated(h)]
            assert bison, "no isolated Woods Bison herd"
            herd = max(bison, key=lambda h: h["size"])
            x, y = pts[herd["index"]]
            box = page.locator("#map").bounding_box()
            page.mouse.move(box["x"] + x, box["y"] + y)
            page.mouse.click(box["x"] + x, box["y"] + y)
            page.wait_for_selector("#herd-panel:not([hidden]) #herd-body tr")
            expected = len(api.get_herd(CHUNK, herd["index"])["members"])
            assert page.locator("#herd-body tr").count() == expected == herd["size"]
            assert "Woods Bison" in page.locator("#herd-title").inner_text()
            page.screenshot(path=str(SHOTS / "real_herd.png"))

            # live positions
            page.check("#live-toggle")
            n_pts = len(api.get_animal_points(CHUNK))
            page.wait_for_function(
                f"document.getElementById('map').dataset.livePoints == '{n_pts}'"
            )
            page.screenshot(path=str(SHOTS / "real_live.png"))

            # calibrate once and save
            page.click("#calib-btn")
            page.click('button[aria-label="Scale +0.5%"]')
            assert page.locator("#calib-save").is_enabled()
            page.click("#calib-save")
            page.wait_for_function("document.getElementById('calib-save').disabled")
            saved = json.loads((tmp_path / "calibration" / "new_laurentia.json").read_text())
            assert saved["cm_per_px"] == pytest.approx(577.5 * 1.005)
            assert saved["origin_px"] == [932, 876]
            assert marker_count(page) == 660
            browser.close()
    finally:
        server.shutdown()
    assert not errors, errors
