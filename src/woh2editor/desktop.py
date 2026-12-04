"""Desktop-window extras: native file dialogs on top of EditorApi."""
from __future__ import annotations

from .api import EditorApi

__all__ = ["DesktopApi"]


class DesktopApi(EditorApi):
    """EditorApi for the pywebview window.  Private attributes are not exposed to JavaScript."""

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self._window = None

    def _pick(self, file_types: tuple[str, ...]) -> str | None:
        if self._window is None:
            return None
        import webview

        dialogs = getattr(webview, "FileDialog", None)  # pywebview 6; older: OPEN_DIALOG
        kind = dialogs.OPEN if dialogs else webview.OPEN_DIALOG
        chosen = self._window.create_file_dialog(kind, file_types=file_types)
        return str(chosen[0]) if chosen else None

    def pick_save(self) -> str | None:
        return self._pick(("Way of the Hunter 2 save (*.nrgs)", "All files (*.*)"))

    def pick_image(self) -> str | None:
        return self._pick(("Pictures (*.png;*.jpg;*.jpeg)", "All files (*.*)"))
