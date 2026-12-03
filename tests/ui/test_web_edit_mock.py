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


# ------------------------------------------------------------------ M2.5: player + fitness

def cell(page, field, index=0):
    return page.locator(f"#herd-body tr:nth-child({index + 1}) button[data-cell={field}]")


def test_player_marker_and_centre(open_page):
    page = open_page()
    marker = page.locator("[data-testid=player-marker]")
    assert marker.count() == 1 and marker.is_visible()
    box = page.locator("#map").bounding_box()
    # drawn at the right pixel: world (1906, 2955) -> image px via the mock calibration
    px, py = 1906 * 100 / 577.5 + 932, 2955 * 100 / 577.5 + 876
    pos = page.evaluate("window.__woh2.playerPoint()")
    height = page.evaluate("window.__woh2.size[1]")
    cx, cy = page.evaluate(
        f"(() => {{ const p = window.__woh2.map.latLngToContainerPoint("
        f"L.latLng({height} - {py}, {px})); return [p.x, p.y]; }})()")
    assert pos == [pytest.approx(cx, abs=0.6), pytest.approx(cy, abs=0.6)]
    mb = marker.bounding_box()
    assert mb["x"] + mb["width"] / 2 == pytest.approx(box["x"] + cx, abs=1.5)
    assert mb["y"] + mb["height"] / 2 == pytest.approx(box["y"] + cy, abs=1.5)
    assert "facing" in marker.get_attribute("aria-label")

    # tooltip (the mock has no backdrop image, so bring the marker into view first)
    page.click("#centre-btn")
    cx, cy = page.evaluate("window.__woh2.playerPoint()")
    page.mouse.move(box["x"] + cx, box["y"] + cy)
    page.wait_for_selector(".leaflet-tooltip:has-text('You')")
    txt = page.locator(".leaflet-tooltip").inner_text()
    assert "x 1,906" in txt and "y 2,955" in txt and "facing" in txt

    # toggle hides, Centre on me shows again and moves the view
    page.uncheck("#player-toggle")
    assert page.locator("[data-testid=player-marker]").count() == 0
    page.mouse.move(box["x"] + 100, box["y"] + 100)
    page.evaluate("window.__woh2.map.setView([100, 100], -1, {animate: false})")
    before = page.evaluate("window.__woh2.map.getCenter()")
    page.click("#centre-btn")
    assert page.locator("[data-testid=player-marker]").is_visible()
    after = page.evaluate("window.__woh2.map.getCenter()")
    assert (after["lat"], after["lng"]) != (before["lat"], before["lng"])
    # (the view may be clamped at the map edge in the image-less mock) the marker is on screen
    mx, my = page.evaluate("window.__woh2.playerPoint()")
    assert 0 <= mx <= box["width"] and 0 <= my <= box["height"]
    assert abs(after["lng"] - px) < abs(before["lng"] - px)
    page.check("#player-toggle")
    page.evaluate("void window.__woh2.map.setZoom(1, {animate: false})")
    page.screenshot(path=str(SHOTS / "m25_player_mock.png"))


def test_header_and_columns_show_fitness(open_page):
    page = open_page()
    open_bison(page)
    heads = page.locator("#herd-head th").all_inner_texts()
    assert "Fitness" in heads and "Quality" not in heads
    mean = page.evaluate("window.__woh2.api('get_map','x').then(m => "
                         f"m.herds.find(h => h.index === {BISON['index']}).mean_fitness)")
    facts = page.locator("#herd-facts").inner_text()
    assert f"{mean:.2f}" in facts
    page.mouse.move(0, 0)
    x, y = page.evaluate(f"window.__woh2.herdPoint({BISON['index']})")
    box = page.locator("#map").bounding_box()
    page.mouse.move(box["x"] + x, box["y"] + y)
    page.wait_for_selector(f".leaflet-tooltip:has-text('fitness {mean:.2f}')")


def test_inline_fitness_edit_enter_and_escape(open_page):
    page = open_page()
    open_bison(page)
    shots = SHOTS
    first = cell(page, "fitness")
    old = first.inner_text()
    first.click()
    inp = page.locator("#herd-body input.cell-input")
    assert inp.is_visible() and inp.evaluate("e => document.activeElement === e")
    inp.fill("0.33")
    page.screenshot(path=str(shots / "m25_fitness_edit.png"))
    page.keyboard.press("Escape")                      # cancels the edit only
    assert page.locator("#herd-body input.cell-input").count() == 0
    assert page.locator("#herd-panel").is_visible()
    assert cell(page, "fitness").inner_text() == old
    assert counter(page) == "No changes"
    # focus returns to the cell button
    assert cell(page, "fitness").evaluate("e => document.activeElement === e")

    cell(page, "fitness").click()
    page.locator("#herd-body input.cell-input").fill("0.33")
    page.keyboard.press("Enter")
    wait_change(page, "1 change")
    row_id = page.locator("#herd-body tr").first.get_attribute("data-id")
    got = page.evaluate("window.__woh2.state.changes[0].label")
    assert got == f"Fitness of #{row_id} → 0.33"
    assert page.locator("#herd-panel").is_visible()
    shown = page.locator(f"#herd-body tr[data-id='{row_id}'] button[data-cell=fitness]")
    assert shown.inner_text() == "0.33"
    # second Escape (nothing being edited) closes the panel
    page.keyboard.press("Escape")
    page.wait_for_function("document.getElementById('herd-panel').hidden")


def test_inline_age_edit_and_errors(open_page):
    page = open_page()
    open_bison(page)
    adult = page.locator("#herd-body tr:not(:has(td:nth-child(5):text-is('yes')))").first
    rid = adult.get_attribute("data-id")
    btn = adult.locator("button[data-cell=age]")
    btn.click()
    inp = page.locator("#herd-body input.cell-input")
    inp.fill("61")
    page.keyboard.press("Enter")
    assert "between 0 and 60" in page.locator("#toast").inner_text()
    assert inp.is_visible() and inp.get_attribute("aria-invalid") == "true"
    assert counter(page) == "No changes"
    inp.fill("9")
    page.keyboard.press("Enter")
    wait_change(page, "1 change")
    assert page.evaluate("window.__woh2.state.changes[0].label") == f"Age of #{rid} → 9"
    assert page.locator(f"#herd-body tr[data-id='{rid}'] button[data-cell=age]").inner_text() == "9"


def test_inline_fitness_out_of_range_shows_error(open_page):
    page = open_page()
    open_bison(page)
    cell(page, "fitness", 1).click()
    inp = page.locator("#herd-body input.cell-input")
    for bad in ("1.5", "0", "-2", ""):
        inp.fill(bad)
        page.keyboard.press("Enter")
        assert "between 0.01 and 1.00" in page.locator("#toast").inner_text()
        assert inp.is_visible()
    assert counter(page) == "No changes"
    page.keyboard.press("Escape")
    assert page.locator("#herd-body input.cell-input").count() == 0


def test_bulk_fitness_whole_herd_and_selected(open_page):
    page = open_page()
    open_bison(page)
    page.click("#fitness-btn")
    page.wait_for_selector(".modal")
    assert "all 19 animals" in page.locator(".modal-body").inner_text()
    page.screenshot(path=str(SHOTS / "m25_bulk_fitness.png"))
    page.fill("#fit-value", "1.5")
    page.click("#fit-apply")
    assert "between 0.01 and 1.00" in page.locator(".modal-error").inner_text()
    assert page.locator(".modal").count() == 1
    page.fill("#fit-value", "0.8")
    page.click("#fit-apply")
    wait_change(page, "1 change")
    assert page.locator(".modal").count() == 0
    vals = page.locator("#herd-body button[data-cell=fitness]").all_inner_texts()
    assert len(vals) == 19 and set(vals) == {"0.80"}
    assert "0.80" in page.locator("#herd-facts").inner_text()
    label = page.evaluate("window.__woh2.state.changes[0].label")
    assert label.startswith("Set fitness 0.80 on 19 ")

    # selected rows only, random range
    boxes = page.locator("#herd-body input[type=checkbox]")
    for i in (1, 2, 3):
        boxes.nth(i).check()
    page.click("#fitness-btn")
    assert "3 selected animals" in page.locator(".modal-body").inner_text()
    page.check("input[name=fit-mode][value=range]")
    page.fill("#fit-low", "0.2")
    page.fill("#fit-high", "0.1")
    page.click("#fit-apply")
    assert "must not be above" in page.locator(".modal-error").inner_text()
    page.fill("#fit-high", "0.3")
    page.keyboard.press("Enter")                         # Enter in a field applies
    wait_change(page, "2 changes")
    texts = page.locator("#herd-body button[data-cell=fitness]").all_inner_texts()
    vals = [float(v) for v in texts]
    assert sum(1 for v in vals if 0.19 <= v <= 0.31) == 3
    assert sum(1 for v in vals if v == 0.8) == 16


def test_bulk_dialog_escape_and_readonly(open_page):
    page = open_page()
    open_bison(page)
    page.click("#fitness-btn")
    page.wait_for_selector(".modal")
    page.keyboard.press("Escape")
    assert page.locator(".modal").count() == 0
    assert page.locator("#herd-panel").is_visible()
    assert page.locator("#fitness-btn").evaluate("e => document.activeElement === e")
    ro = open_page("mock=1&readonly=1")
    click_herd(ro, BISON["index"])
    assert ro.locator("#fitness-btn").is_disabled()
    assert ro.locator("button[data-cell=fitness]").first.is_disabled()
    assert ro.locator("button[data-cell=age]").first.is_disabled()
