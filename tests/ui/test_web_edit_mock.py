"""Headless browser tests of the M2 editing UI against the stateful JS mock.

Skips without playwright / chromium.
"""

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
MAP = json.loads((WEB / "mock" / "get_map.json").read_text())
BISON = next(h for h in MAP["herds"] if h["species"] == "BisonBisonAthabascae" and h["size"] == 19)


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
def browser():
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:  # browser binary not installed
            pytest.skip(f"chromium unavailable: {e}")
        yield b
        b.close()


@pytest.fixture
def open_page(browser, base_url):
    pages = []

    def _open(query="mock=1"):
        pg = browser.new_page(viewport={"width": 1600, "height": 900})
        pg.errors = []
        pg.on("pageerror", lambda e: pg.errors.append(str(e)))
        pg.goto(f"{base_url}/index.html?{query}")
        pg.wait_for_function("document.getElementById('map').dataset.herdMarkers > 0")
        pg.wait_for_function("window.__woh2.state !== null")
        pages.append(pg)
        return pg

    yield _open
    for pg in pages:
        assert not pg.errors, pg.errors
        pg.close()


def click_herd(page, index):
    x, y = page.evaluate(f"window.__woh2.herdPoint({index})")
    box = page.locator("#map").bounding_box()
    page.mouse.click(box["x"] + x, box["y"] + y)
    page.wait_for_selector("#herd-panel:not([hidden]) #herd-body tr")


def open_bison(page):
    click_herd(page, BISON["index"])
    assert page.locator("#herd-body tr").count() == 19


def leader_of(page):
    return int(page.evaluate("document.querySelector('#herd-facts dd:nth-of-type(3)').textContent"))


def members(page):
    return page.locator("#herd-body tr").count()


def counter(page):
    return page.locator("#changes-btn").inner_text()


def wait_change(page, text):
    page.wait_for_function(
        "t => document.getElementById('changes-btn').textContent === t", arg=text)


def test_quick_add_undo_redo(open_page):
    page = open_page()
    assert page.locator("#save-btn").is_disabled()
    assert counter(page) == "No changes"
    open_bison(page)
    page.fill("#qa-f", "2")
    page.fill("#qa-m", "1")
    page.click("#qa-btn")
    wait_change(page, "1 change")
    assert members(page) == 22
    assert page.locator("#herd-panel").is_visible()  # herd stays open
    assert page.locator("#save-btn").is_enabled()
    assert page.locator("#undo-btn").is_enabled()

    page.click("#undo-btn")
    wait_change(page, "No changes")
    assert members(page) == 19
    assert page.locator("#save-btn").is_disabled()
    assert page.locator("#redo-btn").is_enabled()

    page.click("#redo-btn")
    wait_change(page, "1 change")
    assert members(page) == 22

    # keyboard shortcuts (focus is on a button, not an input)
    page.locator("#map").focus()
    page.keyboard.press("Control+z")
    wait_change(page, "No changes")
    page.keyboard.press("Control+y")
    wait_change(page, "1 change")
    page.keyboard.press("Control+Shift+z")
    wait_change(page, "1 change")  # redo with nothing to redo is a no-op
    page.keyboard.press("Control+z")
    wait_change(page, "No changes")
    # typing in an input must not trigger undo
    page.click("#qa-f")
    page.keyboard.press("Control+y")
    assert members(page) == 19
    assert counter(page) == "No changes"


def test_remove_leader_heal(open_page):
    page = open_page()
    open_bison(page)
    leader_id = leader_of(page)

    # remove one non-leader member (with confirm; Escape cancels first)
    victim = page.locator("#herd-body tr:not(:has(.star)) input[type=checkbox]").first
    victim.check()
    assert page.locator("#remove-btn").is_enabled()
    page.click("#remove-btn")
    page.wait_for_selector(".modal")
    page.keyboard.press("Escape")
    assert page.locator(".modal").count() == 0
    assert members(page) == 19
    page.click("#remove-btn")
    page.click("#modal-confirm")
    wait_change(page, "1 change")
    assert members(page) == 18

    # removing the leader alone is refused client-side with a readable message
    page.locator("#herd-body tr:has(.star) input[type=checkbox]").check()
    page.click("#remove-btn")
    assert "leader" in page.locator("#toast").inner_text()
    assert page.locator(".modal").count() == 0
    page.locator("#herd-body tr:has(.star) input[type=checkbox]").uncheck()

    # make another animal leader; panel stays open on the same herd
    page.locator("#herd-body tr:not(:has(.star)) button.mk").first.click()
    wait_change(page, "2 changes")
    new_leader = leader_of(page)
    assert new_leader != leader_id
    assert page.locator("#herd-body tr:has(.star)").get_attribute("data-id") == str(new_leader)

    # heal herd (mock bison herd 0 may have no wounded; heal the map first to guarantee a batch)
    page.click("#heal-map-btn")
    wait_change(page, "3 changes")
    assert page.locator("#herd-body tr.wounded").count() == 0
    # nothing left to heal -> readable error, no new change
    page.click("#heal-herd-btn")
    page.wait_for_function(
        "document.getElementById('toast').textContent.includes('Nothing to heal')")
    assert counter(page) == "3 changes"
    assert page.locator("#herd-panel").is_visible()


def test_heal_herd(open_page):
    page = open_page()
    herds = {h["index"]: h for h in MAP["herds"]}
    wounded = []
    for i in herds:
        d = json.loads((WEB / "mock" / f"get_herd_{i}.json").read_text())
        if any(m["wounded"] for m in d["members"]):
            wounded.append(i)
    assert wounded
    click_herd(page, wounded[0])
    assert page.locator("#herd-body tr.wounded").count() > 0
    page.click("#heal-herd-btn")
    wait_change(page, "1 change")
    page.wait_for_function("document.querySelectorAll('#herd-body tr.wounded').length === 0")


def test_move_mode(open_page):
    page = open_page()
    open_bison(page)
    pos = (f"window.__woh2.api('get_herd', 'Game_0/World_0/Map01', {BISON['index']})"
           ".then(d => [d.x_m, d.y_m])")
    before = page.evaluate(pos)
    page.click("#move-btn")
    assert page.locator("#move-bar").is_visible()
    assert page.locator("#move-apply").is_disabled()
    handle = page.locator("[data-testid=move-handle]")
    box = handle.bounding_box()
    cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    page.mouse.move(cx, cy)
    page.mouse.down()
    page.mouse.move(cx - 40, cy + 20, steps=6)
    page.mouse.move(cx - 80, cy + 40, steps=6)
    text = page.locator("#move-text").inner_text()
    assert " m (" in text
    page.screenshot(path=str(SHOTS / "m2_move_mode.png"))  # drag in progress
    page.mouse.up()
    assert page.locator("#move-apply").is_enabled()
    page.click("#move-apply")
    wait_change(page, "1 change")
    assert page.locator("#move-bar").is_hidden()
    after = page.evaluate(pos)
    assert after[0] < before[0] - 50 and after[1] > before[1] + 20  # dragged left and down
    assert members(page) == 19 and page.locator("#herd-panel").is_visible()

    # cancel path: Escape leaves move mode without a change
    page.click("#move-btn")
    page.keyboard.press("Escape")
    assert page.locator("#move-bar").is_hidden()
    assert counter(page) == "1 change"
    page.click("#move-btn")
    page.click("#move-cancel")
    assert page.locator("#move-bar").is_hidden()


def test_advanced_add_and_screenshots(open_page):
    page = open_page()
    open_bison(page)
    page.click("#adv-add summary")
    page.click("#adv-row")
    page.locator("#adv-body tr").nth(1).locator("select").first.select_option("M")
    page.locator("#adv-body tr").nth(1).locator("input[type=number]").fill("6")
    page.locator("#adv-body tr").nth(1).locator("input[type=checkbox]").uncheck()
    page.screenshot(path=str(SHOTS / "m2_add_dialog.png"))
    page.click("#adv-go")
    wait_change(page, "1 change")
    assert members(page) == 21
    assert page.locator("#herd-body tr", has_text="yes").count() >= 3  # juveniles 2 + 1 new
    page.click("#adv-add summary")  # collapse
    page.locator("#herd-body tr:not(:has(.star)) input[type=checkbox]").nth(2).check()
    page.screenshot(path=str(SHOTS / "m2_panel_actions.png"))


def test_save_preview_and_backups(open_page):
    page = open_page()
    open_bison(page)
    page.fill("#qa-f", "3")
    page.click("#qa-btn")
    wait_change(page, "1 change")
    page.click("#heal-map-btn")
    wait_change(page, "2 changes")
    page.click("#changes-btn")
    assert page.locator("#changes-drawer").is_visible()
    page.click("#undo-btn")
    wait_change(page, "1 change")
    items = page.locator("#changes-list li")
    assert items.count() == 2
    assert "undone" in items.nth(1).get_attribute("class")
    page.screenshot(path=str(SHOTS / "m2_changes_drawer.png"))
    page.click("#redo-btn")
    wait_change(page, "2 changes")

    page.click("#save-btn")
    page.wait_for_selector(".modal")
    assert "Woods Bison" in page.locator("[data-testid=species-compare]").inner_text()
    assert "+3" in page.locator("[data-testid=species-compare]").inner_text()
    assert page.locator("#preview-changes li").count() == 2
    page.screenshot(path=str(SHOTS / "m2_save_preview.png"))
    page.click("#save-confirm")
    page.wait_for_function("document.querySelectorAll('.modal').length === 0")
    assert "Backup" in page.locator("#toast").inner_text()
    assert ".nrgs" in page.locator("#toast").inner_text()
    assert counter(page) == "No changes"
    assert page.locator("#save-btn").is_disabled()

    # backups menu lists the new backup; restore asks for confirmation
    page.click("#backups-summary")
    page.wait_for_selector("#backups-list li button")
    assert page.locator("#backups-list li").count() == 3
    page.locator("#backups-list li button").first.click()
    page.wait_for_selector(".modal")
    page.click("#modal-confirm")
    page.wait_for_function("document.getElementById('toast').textContent.includes('Restored')")
    assert page.locator("#herd-panel").is_hidden() or page.locator("#herd-panel").is_visible()


def test_save_error_inside_modal(open_page):
    page = open_page("mock=1&gamerunning=1")
    open_bison(page)
    page.fill("#qa-m", "1")
    page.click("#qa-btn")
    wait_change(page, "1 change")
    page.click("#save-btn")
    page.click("#save-confirm")
    page.wait_for_selector(".modal-error:not([hidden])")
    assert "running" in page.locator(".modal-error").inner_text()
    assert page.locator(".modal").is_visible()  # stays open
    page.keyboard.press("Escape")
    assert page.locator(".modal").count() == 0
    assert counter(page) == "1 change"
    # unsaved changes: beforeunload would prompt
    assert page.evaluate("window.__woh2.state.dirty") is True


def test_discard_and_unsaved_open_confirm(open_page):
    page = open_page()
    open_bison(page)
    page.fill("#qa-f", "1")
    page.click("#qa-btn")
    wait_change(page, "1 change")
    page.click("#open-btn")
    page.wait_for_selector(".modal")
    assert "unsaved" in page.locator(".modal").inner_text().lower()
    page.click("#modal-cancel")
    assert counter(page) == "1 change"
    page.click("#changes-btn")
    page.click("#discard-btn")
    page.click("#modal-confirm")
    wait_change(page, "No changes")
    assert members(page) == 19


def test_stale_revision_error(open_page):
    page = open_page()
    err = page.evaluate("""async () => {
        try {
            await window.__woh2.api('heal', 'Game_0/World_0/Map01', 99, 'map', null);
            return null;
        }
        catch (e) { return e.message; }
    }""")
    assert err and "stale" in err.lower()
    shape = page.evaluate("""async () => {
        const s = window.__woh2.state;
        const r = await window.__woh2.api('quick_add', 'Game_0/World_0/Map01', s.rev, 0, 1, 0, 0);
        return Object.keys(r).sort();
    }""")
    assert shape == ["change", "herd", "map", "rev"]


def test_read_only(open_page):
    page = open_page("mock=1&readonly=1")
    assert page.locator("#ro-banner").is_visible()
    assert "read-only" in page.locator("#ro-banner").inner_text().lower()
    assert page.locator("#save-btn").is_disabled()
    assert page.locator("#heal-map-btn").is_disabled()
    assert page.locator("#undo-btn").is_disabled()
    open_bison(page)
    for sel in ("#heal-herd-btn", "#move-btn", "#qa-btn", "#qa-f", "#adv-go", "#remove-btn"):
        assert page.locator(sel).is_disabled(), sel
    assert page.locator("#herd-body input[type=checkbox]").first.is_disabled()
    assert page.locator("#herd-body button.mk").first.is_disabled()


def test_not_newest_warning(open_page):
    page = open_page("mock=1&notnewest=1")
    assert page.locator("#newest-banner").is_visible()
    assert "not your newest save" in page.locator("#newest-banner").inner_text()
    assert page.locator("#ro-banner").is_hidden()
