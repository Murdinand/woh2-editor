"""Oodle (Kraken) decompression backends and a stored-block stream builder."""
from __future__ import annotations

import functools
import os
import sys
from typing import Protocol

from .gamedir import find_oodle_dll

__all__ = ["OodleBackend", "OodleUnavailable", "OodleError", "get_backend", "stored_stream"]

STORED_BLOCK = 0x40000
_SAFE_PADDING = 64


class OodleUnavailable(RuntimeError):
    """No usable Oodle decompressor could be found."""


class OodleError(RuntimeError):
    """The Oodle backend failed to decode a stream."""


class OodleBackend(Protocol):
    """Anything able to decode one Kraken stream of known decoded size."""

    def decompress(self, data: bytes, raw_size: int) -> bytes: ...


class _PyoozBackend:
    def __init__(self, module) -> None:
        self._ooz = module

    def decompress(self, data: bytes, raw_size: int) -> bytes:
        if raw_size == 0:
            return b""
        try:
            out = self._ooz.decompress(bytes(data), raw_size)
        except Exception as exc:  # pyooz raises assorted types
            raise OodleError(f"pyooz failed to decode {len(data)} bytes: {exc}") from exc
        if len(out) != raw_size:
            raise OodleError(f"pyooz returned {len(out)} bytes, expected {raw_size}")
        return bytes(out)


class _CtypesBackend:
    """Calls OodleLZ_Decompress from oo2core_9_win64.dll (Windows only)."""

    def __init__(self, dll_path: str | os.PathLike) -> None:
        import ctypes

        if sys.platform != "win32":
            raise OodleUnavailable("the ctypes Oodle backend only works on Windows")
        try:
            self._lib = ctypes.CDLL(os.fspath(dll_path))
            fn = self._lib.OodleLZ_Decompress
        except (OSError, AttributeError) as exc:
            raise OodleUnavailable(
                f"cannot load OodleLZ_Decompress from {dll_path}: {exc}"
            ) from exc
        c = ctypes
        fn.restype = c.c_int64
        fn.argtypes = [
            c.c_void_p, c.c_int64, c.c_void_p, c.c_int64,
            c.c_int, c.c_int, c.c_int,
            c.c_void_p, c.c_int64, c.c_void_p, c.c_void_p, c.c_void_p, c.c_int64,
            c.c_int,
        ]
        self._fn = fn
        self._ctypes = c

    def decompress(self, data: bytes, raw_size: int) -> bytes:
        if raw_size == 0:
            return b""
        c = self._ctypes
        src = c.create_string_buffer(bytes(data), len(data))
        dst = c.create_string_buffer(raw_size + _SAFE_PADDING)
        n = self._fn(src, len(data), dst, raw_size, 1, 0, 0, None, 0, None, None, None, 0, 3)
        if n != raw_size:
            raise OodleError(f"OodleLZ_Decompress returned {n}, expected {raw_size}")
        return dst.raw[:raw_size]


@functools.lru_cache(maxsize=1)
def _installed_dll_backend() -> OodleBackend | None:
    """Backend over an installed Oodle DLL, or None.  Looked up once per run."""
    if sys.platform != "win32":
        return None
    path = find_oodle_dll()
    if path is None:
        return None
    try:
        return _CtypesBackend(path)
    except OodleUnavailable:
        return None


def get_backend(dll_path: str | os.PathLike | None = None) -> OodleBackend:
    """Return an Oodle backend.

    With ``dll_path`` use the ctypes backend over ``oo2core_9_win64.dll`` (Windows only).
    Otherwise use a DLL found by :func:`~woh2save.gamedir.find_oodle_dll` when there is a
    loadable one, and ``pyooz`` when not. Raises :class:`OodleUnavailable`.
    """
    if dll_path is not None:
        return _CtypesBackend(dll_path)
    found = _installed_dll_backend()
    if found is not None:
        return found
    try:
        import ooz
    except ImportError as exc:
        raise OodleUnavailable(
            "no Oodle backend available: install pyooz (pip install pyooz) or pass "
            "dll_path pointing at oo2core_9_win64.dll (Windows)"
        ) from exc
    return _PyoozBackend(ooz)


def stored_stream(raw: bytes) -> bytes:
    """Kraken stream of stored blocks: for each 0x40000 slice, ``b'\\xCC\\x06' + slice``."""
    return b"".join(
        b"\xcc\x06" + raw[i:i + STORED_BLOCK] for i in range(0, len(raw), STORED_BLOCK)
    )
