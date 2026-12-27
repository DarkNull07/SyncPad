"""Blurred glass behind a window, as clear as on a Start menu with a thin tint. Windows' ready-made acrylic is no use for that: it
pulls everything behind to one brightness. This is the part it is made of, the blur alone (Windows.UI.Composition's host
backdrop), with a tint of our own, in a window that has nothing else and lies right under the one with the words.

Plain COM calls; the numbers are places in the interfaces' tables (windows.ui.composition.h). One thread, with a message loop.
"""
from __future__ import annotations

import ctypes
import threading
import uuid
from ctypes import byref, wintypes

V = ctypes.c_void_p
F2, F3 = ctypes.c_float * 2, ctypes.c_float * 3
STYLE = 0x8 | 0x80 | 0x20 | 0x08000000 | 0x00200000         # topmost, no taskbar, clicks go through, never active, no picture of its own


class _Options(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("thread", ctypes.c_int), ("apartment", ctypes.c_int)]


class _Pair(ctypes.Structure):                              # Vector2, by value
    _fields_ = [("x", ctypes.c_float), ("y", ctypes.c_float)]


def _guid(s):
    return (ctypes.c_byte * 16)(*uuid.UUID(s).bytes_le)


def _call(p, i, *a, types=()):
    table = ctypes.cast(ctypes.cast(p, ctypes.POINTER(V))[0], ctypes.POINTER(V))
    return ctypes.WINFUNCTYPE(ctypes.HRESULT, V, *types)(table[i])(p, *a)


def _as(p, iid):
    out = V()
    _call(p, 0, _guid(iid), byref(out), types=(V, V))
    return out


def _make(p, i, *a, types=()):
    out = V()
    _call(p, i, *a, byref(out), types=(*types, V))
    return out


_mine = threading.local()                                   # a thread's compositor lives as long as the thread


def _compositor():
    if not hasattr(_mine, "c"):
        ctypes.WinDLL("ole32").CoInitializeEx(None, 2)
        queue = V()
        make = ctypes.WinDLL("CoreMessaging").CreateDispatcherQueueController
        make.restype, make.argtypes = ctypes.HRESULT, (_Options, V)
        make(_Options(12, 2, 0), byref(queue))              # on this thread
        rt = ctypes.WinDLL("combase")
        rt.WindowsCreateString.argtypes = (wintypes.LPCWSTR, ctypes.c_uint32, V)
        rt.RoActivateInstance.restype, rt.RoActivateInstance.argtypes = ctypes.HRESULT, (V, V)
        name, words, it = V(), "Windows.UI.Composition.Compositor", V()
        rt.WindowsCreateString(words, len(words), byref(name))
        rt.RoActivateInstance(name, byref(it))
        _mine.queue, _mine.c = queue, _as(it, "b403ca50-7f8c-4e83-985f-cc45060036d8")
    return _mine.c


def _drop(p):
    table = ctypes.cast(ctypes.cast(p, ctypes.POINTER(V))[0], ctypes.POINTER(V))
    ctypes.WINFUNCTYPE(ctypes.c_ulong, V)(table[2])(p)


class Glass:
    """The blur and its tint in window hwnd (made with STYLE). OSError where Windows cannot."""

    def __init__(self, hwnd):
        self.hwnd = hwnd
        ctypes.windll.dwmapi.DwmSetWindowAttribute(wintypes.HWND(hwnd), 17, byref(ctypes.c_int(1)), 4)      # may see what is behind
        c = _compositor()
        self.target = _make(_as(c, "29e691fa-4567-4dca-b319-d0f207eb6807"), 3, wintypes.HWND(hwnd), 0, types=(wintypes.HWND, wintypes.BOOL))
        self.root = _make(c, 9)                                                                                     # a container
        self.root_visual = self._visual(self.root)
        _call(_as(self.root, "3052b611-56c3-4c3e-8bf3-f6e1ad473f06"), 11, _Pair(1, 0), types=(_Pair,))              # as wide; how high: cut()
        children = _make(_as(self.root, "02f6bc74-ed20-4773-afe6-d49b4a93db32"), 6)
        blur = _make(_as(c, "c9dd8ef0-6eb1-4e3c-a658-675d9c64d4ab"), 6)
        self._sprite(children, _as(blur, "ab0d7608-30c0-40e9-b568-b60a6bd1fb46"))
        self.children, self.tint = children, None
        _call(_as(self.target, "a1bea8ba-d726-4663-8129-6b5e7927ffa6"), 7, self.root_visual, types=(V,))

    @staticmethod
    def _visual(p):
        v = _as(p, "117e202d-a859-4c89-873b-c2aa566788e3")
        _call(_as(p, "3052b611-56c3-4c3e-8bf3-f6e1ad473f06"), 11, _Pair(1, 1), types=(_Pair,))                   # as large as the window
        return v

    def _sprite(self, children, brush):
        s = _make(_compositor(), 22)
        _call(_as(s, "08e05581-1ad1-4f97-9757-402d76e4233b"), 7, brush, types=(V,))
        _call(children, 9, self._visual(s), types=(V,))                                                           # on top
        return _as(s, "08e05581-1ad1-4f97-9757-402d76e4233b")

    def colour(self, grey, much):
        argb = ctypes.c_uint32(grey << 24 | grey << 16 | grey << 8 | round(255 * much))                           # Color is A, R, G, B in bytes
        made = _make(_compositor(), 8, argb, types=(ctypes.c_uint32,))
        brush = _as(made, "ab0d7608-30c0-40e9-b568-b60a6bd1fb46")
        if self.tint is None:
            self.tint = self._sprite(self.children, brush)
        else:
            _call(self.tint, 7, brush, types=(V,))
        _drop(brush)                                        # the sprite holds it
        _drop(made)

    def cut(self, h):
        """Only the upper h pixels of the window are glass."""
        _call(self.root_visual, 36, _Pair(0, h), types=(_Pair,))
