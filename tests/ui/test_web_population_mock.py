"""Headless browser tests of the M3 "Population tools" dialog against the stateful JS mock."""

import functools
import http.server
import pathlib
import re
import threading

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

ROOT = pathlib.Path(__file__).resolve().parents[2]
WEB = ROOT / "src" / "woh2editor" / "web"
SHOTS = ROOT / "_shots"
BISON = "BisonBisonAthabascae"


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
        except Exception as e:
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


def num(text):
    return int(re.sub(r"[^\d-]", "", text))


def open_dialog(page):
    page.click("#pop-btn")
    page.wait_for_selector("#pop-dialog #pop-species li")


def select_only(page, name):
    page.click("#pop-sp-none")
    page.get_by_label(re.compile(rf"^{name},")).check()


def wait_preview(page):
    page.wait_for_function("document.getElementById('pop-apply').disabled === false", timeout=5000)


def row_cells(page, key):
    return page.locator(f"#pop-table tr[data-species={key}] td").all_inner_texts()


def species_total(page, key):
    return page.evaluate(
        "k => window.__woh2.api('get_species_summary', 'x').then(r => r.find(s => s.key === k).total)", key)


def mean_fit(page, key):
    return page.evaluate(
        "k => window.__woh2.api('get_species_summary', 'x').then(r => r.find(s => s.key === k).mean_fitness)", key)


def counter(page):
    return page.locator("#changes-btn").inner_text()


def wait_change(page, text):
    page.wait_for_function("t => document.getElementById('changes-btn').textContent === t", arg=text)


def test_grow_apply_undo(open_page):
    page = open_page()
    before = species_total(page, BISON)
    open_dialog(page)
    assert page.locator("#pop-apply").is_disabled()  # no preview yet
    select_only(page, "Woods Bison")
    page.fill("#pop-f-value", "20")
    wait_preview(page)
    cells = row_cells(page, BISON)
    assert "→" in cells[0]
    added = num(cells[0].split("→")[1]) - before
    assert added == round(before * 0.2)
    assert f"Animals added {added}" in page.locator("#pop-summary").inner_text().replace("\n", " ")
    assert page.locator("#pop-table tbody tr").count() == 1
    SHOTS.mkdir(exist_ok=True)
    page.screenshot(path=str(SHOTS / "m3_grow.png"))

    page.click("#pop-apply")
    page.wait_for_selector("#pop-dialog", state="detached")
    wait_change(page, "1 change")
    assert species_total(page, BISON) == before + added
    assert "Woods Bison" in page.locator("#toast").inner_text()
    page.click("#changes-btn")
    assert f"+{added} Woods Bison" in page.locator("#changes-list").inner_text()

    page.click("#undo-btn")
    wait_change(page, "No changes")
    assert species_total(page, BISON) == before


def test_shrink_count_oldest_first(open_page):
    page = open_page()
    before = species_total(page, BISON)
    open_dialog(page)
    select_only(page, "Woods Bison")
    page.click("#pop-tab-shrink")
    page.get_by_label("By count").check()
    page.fill("#pop-f-value", "12")
    page.select_option("#pop-pick", "oldest")
    page.fill("#pop-minherd", "3")
    wait_preview(page)
    assert num(row_cells(page, BISON)[0].split("→")[1]) == before - 12
    page.screenshot(path=str(SHOTS / "m3_shrink.png"))
    ages_before = page.evaluate(
        "Promise.all([0,1,2,3,4].map(i => window.__woh2.api('get_herd','x',i))).then(hs => hs.flatMap(h => h.members.map(m => m.age)))")
    page.click("#pop-apply")
    page.wait_for_selector("#pop-dialog", state="detached")
    wait_change(page, "1 change")
    assert species_total(page, BISON) == before - 12
    ages_after = page.evaluate(
        "Promise.all([0,1,2,3,4].map(i => window.__woh2.api('get_herd','x',i))).then(hs => hs.flatMap(h => h.members.map(m => m.age)))")
    assert sum(ages_after) / len(ages_after) < sum(ages_before) / len(ages_before)  # old ones went first
    assert "−12 Woods Bison" in page.locator("#toast").inner_text()


def test_fitness_raise_to_min_all_species(open_page):
    page = open_page()
    open_dialog(page)
    page.click("#pop-sp-all")
    page.click("#pop-tab-fitness")
    page.get_by_label("Raise everyone below X to X").check()
    page.fill("#pop-f-value", "0.6")
    wait_preview(page)
    rows = page.locator("#pop-table tbody tr")
    assert rows.count() == 6
    rose = 0
    for i in range(rows.count()):
        cell = rows.nth(i).locator("td").nth(4).inner_text()
        if "→" in cell:
            a, b = (float(x) for x in cell.split("→"))
            assert b > a
            rose += 1
    assert rose >= 1
    assert num(page.locator("#pop-summary").inner_text().split("changed")[1]) > 0
    page.screenshot(path=str(SHOTS / "m3_fitness.png"))
    before = mean_fit(page, BISON)
    page.click("#pop-apply")
    page.wait_for_selector("#pop-dialog", state="detached")
    wait_change(page, "1 change")
    assert mean_fit(page, BISON) >= before
    assert "Fitness ≥ 0.60 on 6 species" in page.locator("#toast").inner_text()


def test_invalid_inputs_disable_apply(open_page):
    page = open_page()
    open_dialog(page)
    page.fill("#pop-f-value", "20")
    wait_preview(page)
    page.fill("#pop-f-value", "501")
    assert page.locator("#pop-apply").is_disabled()
    assert "between 1 and 500" in page.locator("#pop-msg").inner_text()
    page.fill("#pop-f-value", "")
    assert "must be a number" in page.locator("#pop-msg").inner_text()
    page.get_by_label("Herds to size range").check()
    page.fill("#pop-f-low", "20")
    page.fill("#pop-f-high", "10")
    assert "must not be above" in page.locator("#pop-msg").inner_text()
    assert page.locator("#pop-apply").is_disabled()
    page.click("#pop-tab-fitness")
    page.fill("#pop-f-value", "1.5")
    assert "0.01 and 1.00" in page.locator("#pop-msg").inner_text()
    assert page.locator("#pop-apply").is_disabled()
    page.click("#pop-sp-none")
    assert "at least one species" in page.locator("#pop-msg").inner_text()
    page.wait_for_timeout(500)
    assert page.locator("#pop-apply").is_disabled()
    assert counter(page) == "No changes"


def test_input_change_invalidates_preview(open_page):
    page = open_page()
    open_dialog(page)
    page.fill("#pop-f-value", "10")
    wait_preview(page)
    page.fill("#pop-f-value", "30")
    assert page.locator("#pop-apply").is_disabled()  # stale until the new preview arrives
    wait_preview(page)
    page.get_by_label("Bachelor herds").uncheck()
    assert page.locator("#pop-apply").is_disabled()
    wait_preview(page)
    page.click("#pop-sp-none")
    page.click("#pop-sp-all")
    assert page.locator("#pop-apply").is_disabled()
    wait_preview(page)


def test_read_only_and_escape(open_page):
    page = open_page("mock=1&readonly=1")
    assert page.locator("#pop-btn").is_disabled()
    page = open_page()
    assert page.locator("#pop-btn").is_enabled()
    open_dialog(page)
    page.keyboard.press("Escape")
    page.wait_for_selector("#pop-dialog", state="detached")
    assert counter(page) == "No changes"
    assert page.evaluate("document.activeElement.id") == "pop-btn"
