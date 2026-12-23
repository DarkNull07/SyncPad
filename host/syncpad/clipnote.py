"""Windows says when the clipboard changes (AddClipboardFormatListener), so nobody has to look several times a second.

One hidden message-only window on a thread of its own, made at the first use and shared by everybody who asks.
It never opens the clipboard: whoever is told looks for themselves.
"""
import ctypes
import threading
import time
from ctypes import wintypes

WM_CLIPBOARDUPDATE = 0x031D
SETTLE = 0.05           # the program that copied may open the clipboard once more right away: let it finish
LOOK = 10.0             # a look all the same, should Windows ever forget to say
POLL = 0.3              # how often to look when Windows cannot say

_lock = threading.Lock()
turn = threading.Lock()         # held while reading: the news wakes all of SyncPad's readers at once, and only one can have it open
_events = []
_hwnd = None            # the window, once it listens; 0: it could not be made


def changes() -> threading.Event:
    """An event of one's own, set each time the clipboard changes. For wait()."""
    global _hwnd
    ev = threading.Event()
    with _lock:
        _events.append(ev)
        if _hwnd is None:
            ready = threading.Event()
            threading.Thread(target=_run, args=(ready,), daemon=True, name="syncpad-clip-news").start()
            if not ready.wait(3) and _hwnd is None:
                _hwnd = 0
    return ev


def forget(ev):
    with _lock:
        if ev in _events:
            _events.remove(ev)


def wait(ev):
    """Sleeps until the clipboard may have changed. The caller compares the sequence number."""
    if ev.wait(LOOK if _hwnd else POLL):
        ev.clear()              # before looking: a change from now on is told again
        time.sleep(SETTLE)


def _tell():
    for ev in list(_events):
        ev.set()


def _run(ready):
    global _hwnd
    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

    class WNDCLASS(ctypes.Structure):
        _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                    ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HANDLE), ("hCursor", wintypes.HANDLE),
                    ("hbrBackground", wintypes.HANDLE), ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR)]
    u, k = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
    k.GetModuleHandleW.restype, k.GetModuleHandleW.argtypes = wintypes.HMODULE, (wintypes.LPCWSTR,)
    u.DefWindowProcW.restype, u.DefWindowProcW.argtypes = LRESULT, (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    u.CreateWindowExW.restype = wintypes.HWND
    u.CreateWindowExW.argtypes = (wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int, ctypes.c_int,
                                  ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID)
    u.AddClipboardFormatListener.argtypes = (wintypes.HWND,)
    u.GetMessageW.argtypes = (ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT)
    u.DispatchMessageW.argtypes = (ctypes.POINTER(wintypes.MSG),)

    def proc(hwnd, msg, wp, lp):
        if msg == WM_CLIPBOARDUPDATE:
            _tell()
            return 0
        return u.DefWindowProcW(hwnd, msg, wp, lp)
    keep = WNDPROC(proc)
    wc = WNDCLASS(lpfnWndProc=keep, hInstance=k.GetModuleHandleW(None), lpszClassName="SyncPadClipNews")
    u.RegisterClassW(ctypes.byref(wc))
    hwnd = u.CreateWindowExW(0, wc.lpszClassName, "", 0, 0, 0, 0, 0, wintypes.HWND(-3), None, wc.hInstance, None)    # HWND_MESSAGE
    _hwnd = hwnd if hwnd and u.AddClipboardFormatListener(hwnd) else 0
    ready.set()
    msg = wintypes.MSG()
    while _hwnd and u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        u.DispatchMessageW(ctypes.byref(msg))
    _hwnd = 0
