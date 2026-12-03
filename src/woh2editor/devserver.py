"""Dev/browser transport: serves web/ and exposes EditorApi as ``POST /api/<method>``."""
from __future__ import annotations

import json
import mimetypes
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .paths import web_dir

mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")
_MAX_BODY = 1 << 20


def _make_handler(api, root: Path):
    root = root.resolve()
    lock = threading.Lock()   # the API caches state; serialise calls

    class Handler(BaseHTTPRequestHandler):
        server_version = "woh2-dev"

        def log_message(self, fmt, *args):  # quiet
            pass

        def _host_ok(self) -> bool:
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]")
            return host in ("127.0.0.1", "localhost", "::1")

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, obj) -> None:
            self._send(code, json.dumps(obj).encode("utf-8"), "application/json")

        def do_GET(self):  # noqa: N802
            if not self._host_ok():
                return self._send(403, b"forbidden", "text/plain")
            raw = unquote(urlsplit(self.path).path)
            rel = raw.lstrip("/") or "index.html"
            if "\x00" in rel or "\\" in rel or ".." in rel.split("/"):
                return self._send(404, b"not found", "text/plain")
            f = (root / rel).resolve()
            if not f.is_relative_to(root) or not f.is_file():
                return self._send(404, b"not found", "text/plain")
            ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
            self._send(200, f.read_bytes(), ctype)

        def do_POST(self):  # noqa: N802
            if not self._host_ok():
                return self._json(403, {"ok": False, "error": "forbidden"})
            path = urlsplit(self.path).path
            if not path.startswith("/api/"):
                return self._json(404, {"ok": False, "error": "not found"})
            name = path[len("/api/"):]
            fn = None if (not name or name.startswith("_")) else getattr(api, name, None)
            if not callable(fn):
                return self._json(404, {"ok": False, "error": f"unknown method {name!r}"})
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if n > _MAX_BODY:
                    raise ValueError("request body too large")
                body = json.loads(self.rfile.read(n) or b"{}")
                args = body.get("args", []) if isinstance(body, dict) else []
                if not isinstance(args, list):
                    raise ValueError("args must be a list")
                with lock:
                    result = fn(*args)
                self._json(200, {"ok": True, "result": result})
            except Exception as e:  # noqa: BLE001 - reported to the client
                self._json(200, {"ok": False, "error": str(e) or type(e).__name__})

    return Handler


def make_server(api, port: int = 8765, root: Path | None = None) -> ThreadingHTTPServer:
    """Bound (127.0.0.1 only) but not yet serving; ``port=0`` picks a free port."""
    return ThreadingHTTPServer(("127.0.0.1", port), _make_handler(api, root or web_dir()))


def serve(api, port: int = 8765, open_browser: bool = False) -> None:
    srv = make_server(api, port)
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    print(f"woh2-editor dev server on {url}  (Ctrl+C to stop)")
    if open_browser:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
