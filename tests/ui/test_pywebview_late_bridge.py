"""Regression: in the desktop window pywebview injects window.pywebview AFTER the page starts.
The UI must wait for it. It used to fall back to HTTP, fail silently and leave the save
path empty."""
import functools
import http.server
import threading

import pytest

pw = pytest.importorskip("playwright.sync_api")

from woh2editor.paths import web_dir  # noqa: E402

LATE_BRIDGE = """
setTimeout(() => {
  window.pywebview = { api: {
    default_save_path: async () => 'C:/Saves/Account_1/SaveData.nrgs',
  }};
  window.dispatchEvent(new Event('pywebviewready'));
}, 400);
"""


def test_default_path_filled_when_bridge_arrives_late():
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(web_dir()))
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        with pw.sync_playwright() as p:
            try:
                browser = p.chromium.launch()
            except Exception as exc:  # chromium not installed
                pytest.skip(f"chromium unavailable: {exc}")
            page = browser.new_page()
            page.add_init_script(LATE_BRIDGE)
            page.goto(f"http://127.0.0.1:{httpd.server_address[1]}/index.html")
            page.wait_for_function(
                "document.getElementById('save-path').value.endsWith('SaveData.nrgs')",
                timeout=5000,
            )
            browser.close()
    finally:
        httpd.shutdown()
