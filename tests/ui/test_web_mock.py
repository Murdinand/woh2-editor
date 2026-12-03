"""Headless browser test of the web UI against the JSON mocks (skips without playwright)."""

import functools
import http.server
import json
import pathlib
import threading

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

ROOT = pathlib.Path(__file__).resolve().parents[2]
WEB = ROOT / "src" / "woh2editor" / "web"
SHOTS = ROOT / "_shots"


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


@pytest.fixture(scope="module")
def base_url():
    handler = functools.partial(_Quiet, directory=str(WEB))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.fixture(scope="module")
def page(base_url):
    with sync_api.sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception as e:  # browser binary not installed
            pytest.skip(f"chromium unavailable: {e}")
        pg = browser.new_page(viewport={"width": 1600, "height": 900})
        errors = []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(base_url + "/index.html?mock=1")
        pg.wait_for_function("document.getElementById('map').dataset.herdMarkers > 0")
        pg.errors = errors
        yield pg
        browser.close()


def marker_count(page):
    return int(page.evaluate("document.getElementById('map').dataset.herdMarkers"))


def click_herd(page, index):
    x, y = page.evaluate(f"window.__woh2.herdPoint({index})")
    box = page.locator("#map").bounding_box()
    page.mouse.click(box["x"] + x, box["y"] + y)


def test_ui_flow(page):
    herds = json.loads((WEB / "mock" / "get_map.json").read_text())["herds"]
    SHOTS.mkdir(exist_ok=True)
    assert marker_count(page) == len(herds)
    page.screenshot(path=str(SHOTS / "1_overview.png"))

    # click the largest herd (canvas marker: click its screen position)
    biggest = max(herds, key=lambda h: h["size"])
    click_herd(page, biggest["index"])
    page.wait_for_selector("#herd-panel:not([hidden]) #herd-body tr")
    assert page.locator("#herd-body tr").count() == biggest["size"]
    assert biggest["name"] in page.locator("#herd-title").inner_text()
    page.screenshot(path=str(SHOTS / "2_herd_panel.png"))

    # Escape closes the panel
    page.keyboard.press("Escape")
    assert page.locator("#herd-panel").is_hidden()

    # species filter hides markers
    page.click("#species-summary")
    first = page.locator("#species-list input").first
    key = first.get_attribute("data-key")
    expect = len(herds) - sum(1 for h in herds if h["species"] == key)
    first.uncheck()
    assert marker_count(page) == expect
    page.click("#sp-all")
    assert marker_count(page) == len(herds)
    page.keyboard.press("Escape")  # closes menu

    # calibration panel + live nudge moves markers
    page.click("#calib-btn")
    assert page.locator("#calib-panel").is_visible()
    before = page.evaluate(f"window.__woh2.herdPoint({biggest['index']})")
    page.click('button[aria-label="Origin x +10 px"]')
    after = page.evaluate(f"window.__woh2.herdPoint({biggest['index']})")
    assert after[0] == pytest.approx(
        before[0] + 10 * page.evaluate("2 ** window.__woh2.map.getZoom()"), abs=0.5)
    assert page.locator("#calib-save").is_enabled()
    page.screenshot(path=str(SHOTS / "3_calibration.png"))
    page.click("#calib-save")
    page.wait_for_function("document.getElementById('calib-save').disabled")
    assert not page.errors
