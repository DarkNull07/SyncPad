"""Text clipboard access and change watching."""
import ctypes
import threading
import time
from ctypes import wintypes

from . import clipnote

u32 = ctypes.WinDLL("user32", use_last_error=True)
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
u32.GetClipboardData.restype = wintypes.HANDLE
u32.GetClipboardData.argtypes = (wintypes.UINT,)
u32.SetClipboardData.restype = wintypes.HANDLE
u32.SetClipboardData.argtypes = (wintypes.UINT, wintypes.HANDLE)
u32.OpenClipboard.argtypes = (wintypes.HWND,)
k32.GlobalAlloc.restype = wintypes.HGLOBAL
k32.GlobalAlloc.argtypes = (wintypes.UINT, ctypes.c_size_t)
k32.GlobalFree.argtypes = (wintypes.HGLOBAL,)
k32.GlobalLock.restype = ctypes.c_void_p
k32.GlobalLock.argtypes = (wintypes.HGLOBAL,)
k32.GlobalUnlock.argtypes = (wintypes.HGLOBAL,)
k32.GlobalSize.restype = ctypes.c_size_t
k32.GlobalSize.argtypes = (wintypes.HGLOBAL,)

CF_DIB, CF_UNICODETEXT = 8, 13
MAX_CHARS = 200_000
# Password managers mark secrets with these so that tools like this one skip them.
_EXCLUDE = [u32.RegisterClipboardFormatW(n) for n in (
    "ExcludeClipboardContentFromMonitorProcessing", "Clipboard Viewer Ignore")]
_HISTORY = u32.RegisterClipboardFormatW("CanIncludeInClipboardHistory")
_PNG = u32.RegisterClipboardFormatW("PNG")
MAX_PICTURE = 210 * 1024 * 1024     # bytes of an uncompressed picture (50 megapixels)


def _open():
    for _ in range(20):
        if u32.OpenClipboard(None):
            return True
        time.sleep(0.01)
    return False


def sequence() -> int:
    return u32.GetClipboardSequenceNumber()


def _secret() -> bool:
    """With the clipboard open: whoever copied this asked that nothing keeps it."""
    if any(u32.IsClipboardFormatAvailable(f) for f in _EXCLUDE):
        return True
    if u32.IsClipboardFormatAvailable(_HISTORY):
        h = u32.GetClipboardData(_HISTORY)
        p = k32.GlobalLock(h) if h else None
        if p:
            allowed = ctypes.cast(p, ctypes.POINTER(wintypes.DWORD))[0]
            k32.GlobalUnlock(h)
            return not allowed
    return False


def get_text(skip_secrets=False):
    if not _open():
        return None
    try:
        if skip_secrets and _secret():
            return None
        h = u32.GetClipboardData(CF_UNICODETEXT)
        if not h:
            return None
        p = k32.GlobalLock(h)
        if not p:
            return None
        try:
            return ctypes.wstring_at(p)[:MAX_CHARS]
        finally:
            k32.GlobalUnlock(h)
    finally:
        u32.CloseClipboard()


def get_picture():
    """("png" | "dib", bytes) when there is a picture and nobody marked it as secret, else None. Not for a hot path."""
    if not (u32.IsClipboardFormatAvailable(_PNG) or u32.IsClipboardFormatAvailable(CF_DIB)) or not _open():
        return None
    try:
        if _secret():
            return None
        for name, cf in (("png", _PNG), ("dib", CF_DIB)):
            h = u32.GetClipboardData(cf) if u32.IsClipboardFormatAvailable(cf) else None
            n = k32.GlobalSize(h) if h else 0
            p = k32.GlobalLock(h) if 0 < n <= MAX_PICTURE else None
            if p:
                try:
                    return name, ctypes.string_at(p, n)
                finally:
                    k32.GlobalUnlock(h)
        return None
    finally:
        u32.CloseClipboard()


def _put(items) -> bool:
    """[(format, bytes)] instead of what is there. True when the first one is on the clipboard."""
    handles = []
    for cf, data in items:
        h = k32.GlobalAlloc(0x0002, len(data))
        if h:
            p = k32.GlobalLock(h)
            ctypes.memmove(p, data, len(data))
            k32.GlobalUnlock(h)
        handles.append((cf, h))
    if not handles[0][1] or not _open():
        for _, h in handles:
            if h:
                k32.GlobalFree(h)
        return False
    try:
        u32.EmptyClipboard()
        done = [bool(h and u32.SetClipboardData(cf, h)) for cf, h in handles]      # Windows owns the memory now
        for (_, h), ok in zip(handles, done):
            if h and not ok:
                k32.GlobalFree(h)
        return done[0]
    finally:
        u32.CloseClipboard()


def set_text(s: str, secret=False) -> bool:
    """secret: marked so that nothing keeps it, neither Windows nor any clipboard history."""
    return _put([(CF_UNICODETEXT, (s[:MAX_CHARS] + "\0").encode("utf-16-le", "ignore")),
                 *([(_EXCLUDE[0], b"\1"), (_HISTORY, b"\0" * 4)] if secret else [])])


def set_picture(png: bytes) -> bool:
    from .linkclip import png_to_dib
    return _put([(CF_DIB, png_to_dib(png)), (_PNG, png)])


class Watcher(threading.Thread):
    """Calls on_text(s) when some other program changes the clipboard text."""

    def __init__(self, on_text):
        super().__init__(daemon=True, name="syncpad-clip")
        self.on_text = on_text
        self.on_other = lambda: None     # the clipboard changed and has no text (or a secret)
        self.seq = sequence()
        self.lock = threading.Lock()
        self.mine = None                 # what put() wrote since run() last looked

    def put(self, s: str, secret=False) -> bool:
        with self.lock:                  # Windows tells run() about it before set_text() is back
            if not set_text(s, secret):
                return False
            self.seq = sequence()        # our own write must not echo back
            self.mine = None if secret else s[:MAX_CHARS]
            return True

    def run(self):
        news = clipnote.changes()
        while True:
            clipnote.wait(news)
            with self.lock:
                n = sequence()
                if n == self.seq:
                    continue
                self.seq, self.mine = n, None
            with clipnote.turn:
                s = get_text(skip_secrets=True)
            if s and s == self.mine:     # put() was quicker than this look
                continue
            if s:
                self.on_text(s)
            else:
                self.on_other()
