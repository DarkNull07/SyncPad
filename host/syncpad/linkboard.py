"""The Windows clipboard for Link: text, HTML, images and files, with delayed rendering.

What another laptop copied goes on this clipboard as promises (SetClipboardData with no data). A
hidden window owns them; when a program pastes, Windows sends it WM_RENDERFORMAT and only then the
bytes are fetched from the other laptop. Text up to 1 MB arrives with the offer and is put on eagerly.
"""
import ctypes
import struct
import threading
import time
from ctypes import wintypes
from pathlib import Path

from . import clipnote

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

CF_DIB, CF_UNICODETEXT, CF_HDROP = 8, 13, 15
WM_DESTROY, WM_CLOSE = 0x0002, 0x0010
WM_RENDERFORMAT, WM_RENDERALLFORMATS, WM_DESTROYCLIPBOARD = 0x0305, 0x0306, 0x0307
WM_APP_CALL = 0x8000 + 7
GMEM_MOVEABLE = 0x0002
MAX_TEXT_CHARS = 3_000_000
MAX_BLOB = 64 * 1024 * 1024
RENDER_ALL_WAIT = 3.0


class _WNDCLASS(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR)]


def _dlls():
    u = ctypes.WinDLL("user32", use_last_error=True)
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    sh = ctypes.WinDLL("shell32")
    u.GetClipboardData.restype = wintypes.HANDLE
    u.GetClipboardData.argtypes = (wintypes.UINT,)
    u.SetClipboardData.restype = wintypes.HANDLE
    u.SetClipboardData.argtypes = (wintypes.UINT, wintypes.HANDLE)
    u.OpenClipboard.argtypes = (wintypes.HWND,)
    u.GetClipboardOwner.restype = wintypes.HWND
    u.IsClipboardFormatAvailable.argtypes = (wintypes.UINT,)
    u.RegisterClipboardFormatW.argtypes = (wintypes.LPCWSTR,)
    u.RegisterClipboardFormatW.restype = wintypes.UINT
    u.DefWindowProcW.restype = LRESULT
    u.DefWindowProcW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    u.CreateWindowExW.restype = wintypes.HWND
    u.CreateWindowExW.argtypes = (wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                  ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND,
                                  wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID)
    u.RegisterClassW.argtypes = (ctypes.POINTER(_WNDCLASS),)
    u.SendMessageW.restype = LRESULT
    u.SendMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    u.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    u.GetMessageW.argtypes = (ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT)
    u.DispatchMessageW.argtypes = (ctypes.POINTER(wintypes.MSG),)
    u.TranslateMessage.argtypes = (ctypes.POINTER(wintypes.MSG),)
    u.DestroyWindow.argtypes = (wintypes.HWND,)
    k.GlobalAlloc.restype = wintypes.HGLOBAL
    k.GlobalAlloc.argtypes = (wintypes.UINT, ctypes.c_size_t)
    k.GlobalFree.argtypes = (wintypes.HGLOBAL,)
    k.GlobalLock.restype = ctypes.c_void_p
    k.GlobalLock.argtypes = (wintypes.HGLOBAL,)
    k.GlobalUnlock.argtypes = (wintypes.HGLOBAL,)
    k.GlobalSize.restype = ctypes.c_size_t
    k.GlobalSize.argtypes = (wintypes.HGLOBAL,)
    k.GetModuleHandleW.restype = wintypes.HMODULE
    k.GetModuleHandleW.argtypes = (wintypes.LPCWSTR,)
    sh.DragQueryFileW.argtypes = (wintypes.HANDLE, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT)
    sh.DragQueryFileW.restype = wintypes.UINT
    return u, k, sh


def _global(k, data: bytes):
    h = k.GlobalAlloc(GMEM_MOVEABLE, max(len(data), 1))
    if not h:
        return None
    p = k.GlobalLock(h)
    ctypes.memmove(p, data, len(data))
    k.GlobalUnlock(h)
    return h


def _read_global(k, h, cap=MAX_BLOB):
    n = k.GlobalSize(h)
    if not n or n > cap:
        return None
    p = k.GlobalLock(h)
    if not p:
        return None
    try:
        return ctypes.string_at(p, n)
    finally:
        k.GlobalUnlock(h)


def hdrop_bytes(paths) -> bytes:
    """CF_HDROP: a DROPFILES header, then the paths, double-NUL ended."""
    body = ("\0".join(str(p) for p in paths) + "\0\0").encode("utf-16-le")
    return struct.pack("<IiiII", 20, 0, 0, 0, 1) + body


def encode_for(fmt_name: str, data: bytes) -> bytes:
    """What goes in the HGLOBAL for one of our formats: text as UTF-16 + NUL, html + NUL."""
    if fmt_name == "text":
        return data.decode("utf-8", "replace")[:MAX_TEXT_CHARS].encode("utf-16-le") + b"\0\0"
    if fmt_name == "html":
        return data + b"\0"
    if fmt_name == "dib":
        from .linkclip import png_to_dib
        return png_to_dib(data)
    return data


class WinBoard:
    """Clipboard for LinkClip. get() -> {"files"} or {"text","html","image"}; set_delayed for promises."""

    def __init__(self):
        self.u, self.k, self.sh = _dlls()
        u = self.u
        self.cf_html = u.RegisterClipboardFormatW("HTML Format")
        self.cf_png = u.RegisterClipboardFormatW("PNG")
        self._exclude = [u.RegisterClipboardFormatW(n) for n in (
            "ExcludeClipboardContentFromMonitorProcessing", "Clipboard Viewer Ignore")]
        self._history = u.RegisterClipboardFormatW("CanIncludeInClipboardHistory")
        self._lazy = {}              # clipboard format -> ("text"|"html"|"image"|"dib", our name)
        self._render = None
        self._cache = {}
        self._lock = threading.Lock()
        self._calls = []
        self.hwnd = None
        ready = threading.Event()
        threading.Thread(target=self._thread, args=(ready,), daemon=True, name="syncpad-link-board").start()
        ready.wait(3)

    # ---- the owner window
    def _thread(self, ready):
        u, k = self.u, self.k
        self._proc = WNDPROC(self._wndproc)
        wc = _WNDCLASS()
        wc.lpfnWndProc = self._proc
        wc.hInstance = k.GetModuleHandleW(None)
        wc.lpszClassName = "SyncPadLinkBoard%d" % id(self)
        u.RegisterClassW(ctypes.byref(wc))
        self.hwnd = u.CreateWindowExW(0, wc.lpszClassName, "SyncPad Link clipboard", 0, 0, 0, 0, 0,
                                      None, None, wc.hInstance, None)
        ready.set()
        msg = wintypes.MSG()
        while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            u.TranslateMessage(ctypes.byref(msg))
            u.DispatchMessageW(ctypes.byref(msg))

    def _wndproc(self, hwnd, msg, wp, lp):
        try:
            if msg == WM_APP_CALL:
                with self._lock:
                    calls, self._calls = self._calls, []
                for fn, box in calls:
                    try:
                        box["r"] = fn()
                    except Exception as e:      # noqa: BLE001 - handed back to the caller
                        box["e"] = e
                    box["ev"].set()
                return 0
            if msg == WM_RENDERFORMAT:
                self._render_one(int(wp))
                return 0
            if msg == WM_RENDERALLFORMATS:
                if self.u.OpenClipboard(hwnd):
                    try:
                        if self.u.GetClipboardOwner() == hwnd:
                            for cf in list(self._lazy):
                                self._render_one(cf, RENDER_ALL_WAIT)
                    finally:
                        self.u.CloseClipboard()
                return 0
            if msg == WM_DESTROYCLIPBOARD:
                self._lazy, self._render, self._cache = {}, None, {}
                return 0
        except Exception:                       # noqa: BLE001 - never raise into Windows
            return 0
        return self.u.DefWindowProcW(hwnd, msg, wp, lp)

    def _call(self, fn, timeout=15.0):
        """Runs fn on the window's thread (clipboard ownership belongs to it)."""
        if self.hwnd is None:
            raise OSError("no clipboard window")
        if threading.current_thread().name == "syncpad-link-board":
            return fn()
        box = {"ev": threading.Event()}
        with self._lock:
            self._calls.append((fn, box))
        self.u.PostMessageW(self.hwnd, WM_APP_CALL, 0, 0)
        if not box["ev"].wait(timeout):
            raise OSError("clipboard window busy")
        if "e" in box:
            raise box["e"]
        return box.get("r")

    def _render_one(self, cf, timeout=None):
        entry = self._lazy.get(cf)
        render = self._render
        if entry is None or render is None:
            return
        source, ours = entry
        data = self._cache.get(source)
        if data is None:
            data = render(source) if timeout is None else _with_timeout(render, source, timeout)
            if data is None:
                return
            self._cache[source] = data
        try:
            body = encode_for(ours, data)
        except Exception:                       # noqa: BLE001 - a bad image just doesn't paste
            return
        h = _global(self.k, body)
        if h and not self.u.SetClipboardData(cf, h):
            self.k.GlobalFree(h)

    def _open(self, hwnd=None):
        for _ in range(25):
            if self.u.OpenClipboard(hwnd):
                return True
            time.sleep(0.01)
        return False

    # ---- what LinkClip calls
    def seq(self):
        return self.u.GetClipboardSequenceNumber()

    def changes(self):
        """An event Windows sets when the clipboard changes (clipnote)."""
        return clipnote.changes()

    def owned(self):
        return self.hwnd is not None and self.u.GetClipboardOwner() == self.hwnd

    def _secret(self):
        u, k = self.u, self.k
        if any(u.IsClipboardFormatAvailable(f) for f in self._exclude):
            return True
        if u.IsClipboardFormatAvailable(self._history):
            h = u.GetClipboardData(self._history)
            raw = _read_global(k, h, 64) if h else None
            if raw and len(raw) >= 4 and not struct.unpack_from("<I", raw)[0]:
                return True
        return False

    def get(self):
        u, k = self.u, self.k
        if not self._open():
            return None
        try:
            if self._secret():
                return None
            if u.IsClipboardFormatAvailable(CF_HDROP):
                files = self._files()
                if files:
                    return {"files": files}
            out = {}
            if u.IsClipboardFormatAvailable(CF_UNICODETEXT):
                h = u.GetClipboardData(CF_UNICODETEXT)
                p = k.GlobalLock(h) if h else None
                if p:
                    try:
                        out["text"] = ctypes.wstring_at(p)[:MAX_TEXT_CHARS]
                    finally:
                        k.GlobalUnlock(h)
            if u.IsClipboardFormatAvailable(self.cf_html):
                h = u.GetClipboardData(self.cf_html)
                raw = _read_global(k, h) if h else None
                if raw:
                    out["html"] = raw.split(b"\0", 1)[0]
            if u.IsClipboardFormatAvailable(self.cf_png):
                h = u.GetClipboardData(self.cf_png)
                raw = _read_global(k, h) if h else None
                if raw:
                    out["image"] = ("png", raw)
            if "image" not in out and u.IsClipboardFormatAvailable(CF_DIB):
                h = u.GetClipboardData(CF_DIB)
                raw = _read_global(k, h) if h else None
                if raw:
                    out["image"] = ("dib", raw)       # turned into PNG only if someone pastes it
            return {a: b for a, b in out.items() if b} or None
        finally:
            u.CloseClipboard()

    def _files(self):
        h = self.u.GetClipboardData(CF_HDROP)
        if not h:
            return None
        n = self.sh.DragQueryFileW(h, 0xFFFFFFFF, None, 0)
        out = []
        for i in range(min(n, 200)):
            buf = ctypes.create_unicode_buffer(32768)
            self.sh.DragQueryFileW(h, i, buf, 32768)
            if Path(buf.value).is_file():
                out.append(buf.value)
        return out

    def _set(self, items):
        """items: [(clipboard format, bytes)] put on eagerly, replacing everything."""
        def run():
            if not self._open(self.hwnd):
                return False
            try:
                self.u.EmptyClipboard()
                self._lazy, self._render, self._cache = {}, None, {}
                ok = True
                for cf, body in items:
                    h = _global(self.k, body)
                    if not h or not self.u.SetClipboardData(cf, h):
                        if h:
                            self.k.GlobalFree(h)
                        ok = False
                return ok
            finally:
                self.u.CloseClipboard()
        return self._call(run)

    def set_text(self, s):
        return self._set([(CF_UNICODETEXT, s[:MAX_TEXT_CHARS].encode("utf-16-le", "ignore") + b"\0\0")])

    def set_files(self, paths):
        return self._set([(CF_HDROP, hdrop_bytes(paths))])

    def set_delayed(self, formats, render, eager=None):
        """Promises formats ("text", "html", "image"); render(name) -> bytes fetches one when pasted.
        eager: {"text": str} put on now."""
        eager = eager or {}

        def run():
            if not self._open(self.hwnd):
                return False
            try:
                self.u.EmptyClipboard()
                lazy, self._cache = {}, {}
                if "text" in eager:
                    h = _global(self.k, eager["text"][:MAX_TEXT_CHARS].encode("utf-16-le", "ignore") + b"\0\0")
                    if h and not self.u.SetClipboardData(CF_UNICODETEXT, h):
                        self.k.GlobalFree(h)
                for f in formats:
                    if f in eager:
                        continue
                    if f == "text":
                        lazy[CF_UNICODETEXT] = ("text", "text")
                    elif f == "html":
                        lazy[self.cf_html] = ("html", "html")
                    elif f == "image":
                        lazy[self.cf_png] = ("image", "png")
                        lazy[CF_DIB] = ("image", "dib")
                self._lazy, self._render = lazy, render
                for cf in lazy:
                    self.u.SetClipboardData(cf, None)
                return True
            finally:
                self.u.CloseClipboard()
        return self._call(run)

    def close(self):
        if self.hwnd:
            self.u.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)


def _with_timeout(fn, arg, timeout):
    box = {}
    t = threading.Thread(target=lambda: box.__setitem__("r", fn(arg)), daemon=True)
    t.start()
    t.join(timeout)
    return box.get("r")
