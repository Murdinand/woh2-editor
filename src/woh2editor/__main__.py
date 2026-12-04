"""``python -m woh2editor`` - start the save editor.

Default: a pywebview window (needs the ``ui`` extra).  ``--dev``: serve the same UI on
127.0.0.1 and open it in the browser (no pywebview needed).
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

WINDOW_TITLE = "WoH2 Save Editor"
WINDOW_SIZE = (1600, 950)
WINDOW_MIN_SIZE = (1100, 700)
DEFAULT_PORT = 8765


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="woh2editor",
        description="Save editor for Way of the Hunter 2.",
    )
    parser.add_argument(
        "--dev",
        action="store_true",
        help="serve the UI at http://127.0.0.1:PORT and open it in your browser",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_PORT,
        metavar="N",
        help=f"port for --dev (default {DEFAULT_PORT})",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="with --dev: do not open the browser",
    )
    parser.add_argument(
        "--save",
        metavar="PATH",
        help="open this SaveData.nrgs when the editor starts",
    )
    return parser


def _web_index() -> Path:
    return Path(__file__).resolve().parent / "web" / "index.html"


def _report_error(message: str) -> None:
    """Show a fatal error: the packaged exe has no console, so it needs a message box."""
    if getattr(sys, "frozen", False) and sys.platform == "win32":
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, message, WINDOW_TITLE, 0x10)  # error icon
    else:
        print(f"error: {message}", file=sys.stderr)


def _run_desktop(api) -> int:
    try:
        import webview  # pywebview, from the optional ``ui`` extra
    except ImportError:
        _report_error(
            "pywebview is not installed, so the desktop window cannot open.\n"
            "  Install it with:  pip install -e .[ui]\n"
            "  or run the browser version with:  python -m woh2editor --dev"
        )
        return 1
    api._window = webview.create_window(
        WINDOW_TITLE,
        str(_web_index()),
        js_api=api,
        width=WINDOW_SIZE[0],
        height=WINDOW_SIZE[1],
        min_size=WINDOW_MIN_SIZE,
    )
    try:
        webview.start()
    except Exception as exc:  # e.g. the WebView2 runtime is missing
        _report_error(f"The editor window could not open: {exc}")
        return 1
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    from .api import EditorApi  # imported late: the UI modules are optional for --help
    from .desktop import DesktopApi

    api = (EditorApi if args.dev else DesktopApi)(first_run=True)
    if args.save:
        try:
            api.open_save(args.save)
        except Exception as exc:  # report a bad path cleanly instead of a traceback
            _report_error(f"cannot open save {args.save}: {exc}")
            return 1

    if args.dev:
        from .devserver import serve

        serve(api, port=args.port, open_browser=not args.no_browser)
        return 0
    return _run_desktop(api)


if __name__ == "__main__":
    sys.exit(main())
