"""The SyncPad window as a real Windows window whose title bar the page draws.

A bare borderless window covers the whole screen when maximised, so a taskbar that hides itself never comes up, and
it cannot be resized, snapped or shaken like others. So the window keeps its normal frame, and only the title bar's
place is given to the page. Everything runs on the window's own thread, except where said."""
from __future__ import annotations

import ctypes
from ctypes import wintypes as w

NCCALCSIZE, NCDESTROY, SETTINGCHANGE, POSCHANGING, POSCHANGED = 0x83, 0x82, 0x1A, 0x46, 0x47
SWP_FRAME = 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020       # nothing moves; the frame is worked out again
STRIP = 2                                                     # px left free for a taskbar that hides itself
_kept = {}                                                    # hwnd -> (callback, previous): must outlive the window

user32 = ctypes.WinDLL("user32")
LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
user32.CallWindowProcW.argtypes, user32.CallWindowProcW.restype = [ctypes.c_void_p, w.HWND, w.UINT, w.WPARAM, w.LPARAM], LRESULT
user32.SetWindowLongPtrW.argtypes, user32.SetWindowLongPtrW.restype = [w.HWND, ctypes.c_int, ctypes.c_void_p], ctypes.c_void_p
user32.SetWindowPos.argtypes = [w.HWND, w.HWND] + [ctypes.c_int] * 4 + [w.UINT]
user32.MonitorFromWindow.argtypes, user32.MonitorFromWindow.restype = [w.HWND, w.DWORD], w.HMONITOR
user32.GetWindowRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
user32.IsZoomed.argtypes = user32.IsIconic.argtypes = [w.HWND]
user32.ShowWindow.argtypes = [w.HWND, ctypes.c_int]
user32.GetSystemMetricsForDpi.argtypes = [ctypes.c_int, w.UINT]
user32.GetDpiForWindow.argtypes = [w.HWND]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", w.DWORD), ("rcMonitor", w.RECT), ("rcWork", w.RECT), ("dwFlags", w.DWORD)]


class WINDOWPOS(ctypes.Structure):
    _fields_ = [("hwnd", w.HWND), ("after", w.HWND), ("x", ctypes.c_int), ("y", ctypes.c_int), ("cx", ctypes.c_int),
                ("cy", ctypes.c_int), ("flags", w.UINT)]


class APPBARDATA(ctypes.Structure):
    _fields_ = [("cbSize", w.DWORD), ("hWnd", w.HWND), ("uCallbackMessage", w.UINT), ("uEdge", w.UINT), ("rc", w.RECT), ("lParam", w.LPARAM)]


user32.GetMonitorInfoW.argtypes = [w.HMONITOR, ctypes.POINTER(MONITORINFO)]
_bar = ctypes.WinDLL("shell32").SHAppBarMessage
_bar.argtypes, _bar.restype = [w.DWORD, ctypes.POINTER(APPBARDATA)], ctypes.c_size_t


def hiding_edges(monitor: w.RECT) -> list[int]:
    """The edges of this screen where a taskbar hides: 0 left, 1 top, 2 right, 3 bottom."""
    out = []
    for edge in range(4):
        d = APPBARDATA(cbSize=ctypes.sizeof(APPBARDATA), uEdge=edge, rc=monitor)
        if _bar(0xB, ctypes.byref(d)):                        # ABM_GETAUTOHIDEBAREX
            out.append(edge)
    return out


def client(rect, before_top: int, zoomed: bool, frame: int, edges=()):
    """Windows' idea of the inside (rect, changed in place) becomes the page's: up to the very top."""
    rect.top = before_top + (frame if zoomed else 0)          # a maximised window reaches over the screen by its frame
    if zoomed:
        for e in edges:
            if e == 0: rect.left += STRIP
            elif e == 1: rect.top += STRIP
            elif e == 2: rect.right -= STRIP
            else: rect.bottom -= STRIP


def _frame(hwnd):
    dpi = user32.GetDpiForWindow(hwnd) or 96
    return user32.GetSystemMetricsForDpi(33, dpi) + user32.GetSystemMetricsForDpi(92, dpi)     # sizing frame + padding


def _edges(hwnd):
    m = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
    return hiding_edges(m.rcMonitor) if user32.GetMonitorInfoW(user32.MonitorFromWindow(hwnd, 2), ctypes.byref(m)) else ()


def refresh(hwnd):
    user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, SWP_FRAME)


def take_title(hwnd) -> bool:
    """Any thread of this process, before the window is seen. True if the page has the title bar's place now."""
    if not hwnd or hwnd in _kept:
        return bool(hwnd)
    # Set before the window can call: between the swap and the next line a message may already arrive.
    user32.GetWindowLongPtrW.argtypes, user32.GetWindowLongPtrW.restype = [w.HWND, ctypes.c_int], ctypes.c_void_p
    before = ctypes.c_void_p(user32.GetWindowLongPtrW(hwnd, -4))

    state = [(False, False), False]                           # (maximised, minimised), and just changing between them

    def proc(h, msg, wp, lp):
        if msg == NCCALCSIZE and wp:
            rect = w.RECT.from_address(lp)                    # the first member of NCCALCSIZE_PARAMS
            top = rect.top
            r = user32.CallWindowProcW(before, h, msg, wp, lp)
            try:
                zoomed = bool(user32.IsZoomed(h))
                client(rect, top, zoomed, _frame(h) if zoomed else 0, _edges(h) if zoomed else ())
            except Exception:
                pass
            return r
        if msg == POSCHANGED:
            # Back from maximised or minimised, Windows Forms works out the size again and adds a title bar there is
            # not, so the window would grow each time. Windows itself has just put it back right: that stays.
            now = (bool(user32.IsZoomed(h)), bool(user32.IsIconic(h)))
            if now != state[0]:
                state[0], state[1] = now, True
                try:
                    return user32.CallWindowProcW(before, h, msg, wp, lp)
                finally:
                    state[1] = False
        elif msg == POSCHANGING and state[1]:
            WINDOWPOS.from_address(lp).flags |= 0x0001 | 0x0002
        r = user32.CallWindowProcW(before, h, msg, wp, lp)
        if msg == SETTINGCHANGE and user32.IsZoomed(h):       # the taskbar may hide itself from now on, or not
            refresh(h)
        elif msg == NCDESTROY:
            _gone.append(_kept.pop(h, None))                  # still running: freed with the next window
        return r

    cb = WNDPROC(proc)
    _gone.clear()
    old = user32.SetWindowLongPtrW(hwnd, -4, ctypes.cast(cb, ctypes.c_void_p))
    if not old:
        return False
    _kept[hwnd] = (cb, before)
    refresh(hwnd)
    return True


_gone = []


def zoomed(hwnd) -> bool:
    return bool(hwnd and user32.IsZoomed(hwnd))


def size(hwnd):
    """The window's size at 100 %, or None while it is maximised or minimised."""
    r = w.RECT()
    if not hwnd or user32.IsZoomed(hwnd) or user32.IsIconic(hwnd) or not user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return None
    k = (user32.GetDpiForWindow(hwnd) or 96) / 96
    return round((r.right - r.left) / k), round((r.bottom - r.top) / k)


def native_drag(edgechromium) -> None:
    """Lets the page's title bar move the window as Windows does it: snapping, and dragging a maximised window down.
    The page asks for it with `app-region: drag`; without this setting (an old WebView2) pywebview's own way stays."""
    E = edgechromium.EdgeChrome
    if getattr(E, "_syncpad", False):
        return
    real = E.on_webview_ready

    def ready(self, sender, args):
        try:
            sender.CoreWebView2.Settings.IsNonClientRegionSupportEnabled = True
        except Exception:
            pass
        real(self, sender, args)
    E.on_webview_ready, E._syncpad = ready, True
