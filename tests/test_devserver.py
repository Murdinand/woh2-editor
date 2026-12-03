import http.client
import json
import threading

import pytest
from conftest import fixture

from woh2editor.api import EditorApi
from woh2editor.devserver import make_server


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setenv("WOH2_EDITOR_HOME", str(tmp_path))
    srv = make_server(EditorApi(), port=0)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield srv
    srv.shutdown()
    srv.server_close()


def req(srv, method, path, body=None):
    c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=20)
    c.request(method, path, body=json.dumps(body) if body is not None else None)
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, data


def call(srv, name, *args):
    st, data = req(srv, "POST", f"/api/{name}", {"args": list(args)})
    return st, json.loads(data)


def test_binds_loopback_only(server):
    assert server.server_address[0] == "127.0.0.1"


def test_two_api_calls(server):
    st, r = call(server, "open_save", str(fixture("s5_after_5days.nrgs")))
    assert st == 200 and r["ok"] and r["result"]["maps"][0]["animals"] > 0
    st, r = call(server, "get_herd", "Game_0/World_0/Map01", 0)
    assert r["ok"] and r["result"]["members"]


def test_exception_gives_error_json(server):
    st, r = call(server, "get_map", "Game_0/World_0/Map01")   # no save open
    assert r["ok"] is False and "no save" in r["error"]


def test_private_and_unknown_methods(server):
    for name in ("_need_save", "__init__", "nope"):
        st, r = call(server, name)
        assert st == 404 and r["ok"] is False


def test_static_files_and_traversal(server):
    st, data = req(server, "GET", "/vendor/leaflet/leaflet.css")
    assert st == 200 and data
    for p in ("/../pyproject.toml", "/%2e%2e/pyproject.toml", "/vendor/../../api.py",
              "/..%2fapi.py", "/nonexistent.js"):
        assert req(server, "GET", p)[0] == 404, p
    assert req(server, "GET", "/vendor")[0] == 404


def test_bad_host_rejected(server):
    c = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
    c.request("GET", "/", headers={"Host": "evil.example"})
    assert c.getresponse().status == 403
