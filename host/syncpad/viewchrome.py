"""The look of the viewing window and of the "somebody is looking" strip: plain Win32, no toolkit.

Real BUTTON controls that draw themselves, so Tab, Space and screen readers work as in any Windows program,
menus that carry their names for screen readers too, smooth shapes from GDI+, and icons from Windows' own
icon font, which are sharp at every scale. Colours: direction C in docs/design/README.md.
"""
from __future__ import annotations

import ctypes
import sys
from ctypes import POINTER, byref, c_float, c_int, c_uint32, c_void_p, wintypes

u32 = ctypes.WinDLL("user32", use_last_error=True)
g32 = ctypes.WinDLL("gdi32")
LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
H, I, U, R = wintypes.HANDLE, c_int, wintypes.UINT, POINTER(wintypes.RECT)


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("style", wintypes.UINT), ("lpfnWndProc", ctypes.c_void_p),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE),
                ("hIcon", wintypes.HICON), ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR), ("hIconSm", wintypes.HICON)]


class PAINTSTRUCT(ctypes.Structure):
    _fields_ = [("hdc", wintypes.HDC), ("fErase", wintypes.BOOL), ("rcPaint", wintypes.RECT),
                ("fRestore", wintypes.BOOL), ("fIncUpdate", wintypes.BOOL), ("rgbReserved", ctypes.c_byte * 32)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


class DRAWITEM(ctypes.Structure):
    _fields_ = [("type", U), ("id", U), ("item", U), ("action", U), ("state", U), ("hwnd", wintypes.HWND),
                ("dc", wintypes.HDC), ("rc", wintypes.RECT), ("data", ctypes.c_size_t)]


class MEASUREITEM(ctypes.Structure):
    _fields_ = [("type", U), ("id", U), ("item", U), ("w", U), ("h", U), ("data", ctypes.c_size_t)]


class MENUITEMINFO(ctypes.Structure):
    _fields_ = [("size", U), ("mask", U), ("type", U), ("state", U), ("id", U), ("sub", H), ("on", H), ("off", H),
                ("data", ctypes.c_size_t), ("text", wintypes.LPWSTR), ("cch", U), ("bmp", H)]


class MENUINFO(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("mask", wintypes.DWORD), ("style", wintypes.DWORD), ("cy", U), ("back", H),
                ("help", wintypes.DWORD), ("data", ctypes.c_size_t)]


class TRACK(ctypes.Structure):                  # TRACKMOUSEEVENT
    _fields_ = [("size", wintypes.DWORD), ("flags", wintypes.DWORD), ("hwnd", wintypes.HWND), ("hover", wintypes.DWORD)]


class MSAAMENU(ctypes.Structure):               # how an owner-drawn menu item tells screen readers its name
    _fields_ = [("signature", wintypes.DWORD), ("cch", wintypes.DWORD), ("text", wintypes.LPCWSTR)]


class TOOLINFO(ctypes.Structure):
    _fields_ = [("size", U), ("flags", U), ("hwnd", wintypes.HWND), ("id", ctypes.c_size_t), ("rc", wintypes.RECT),
                ("inst", H), ("text", wintypes.LPWSTR), ("param", ctypes.c_ssize_t), ("reserved", c_void_p)]


def _declare(dll, table):
    for name, res, *args in table:
        f = getattr(dll, name)
        f.restype, f.argtypes = res, args


_declare(u32, (
    ("DefWindowProcW", LRESULT, wintypes.HWND, U, wintypes.WPARAM, wintypes.LPARAM),
    ("CreateWindowExW", wintypes.HWND, wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, I, I, I, I,
     wintypes.HWND, H, H, c_void_p),
    ("SendMessageW", LRESULT, wintypes.HWND, U, wintypes.WPARAM, wintypes.LPARAM),
    ("PostMessageW", wintypes.BOOL, wintypes.HWND, U, wintypes.WPARAM, wintypes.LPARAM),
    ("GetDC", wintypes.HDC, wintypes.HWND), ("ReleaseDC", I, wintypes.HWND, wintypes.HDC),
    ("BeginPaint", wintypes.HDC, wintypes.HWND, c_void_p), ("EndPaint", wintypes.BOOL, wintypes.HWND, c_void_p),
    ("SetWindowPos", wintypes.BOOL, wintypes.HWND, wintypes.HWND, I, I, I, I, U),
    ("ShowWindow", wintypes.BOOL, wintypes.HWND, I), ("DestroyWindow", wintypes.BOOL, wintypes.HWND),
    ("IsIconic", wintypes.BOOL, wintypes.HWND), ("IsWindowVisible", wintypes.BOOL, wintypes.HWND),
    ("SetFocus", wintypes.HWND, wintypes.HWND), ("GetFocus", wintypes.HWND),
    ("GetForegroundWindow", wintypes.HWND), ("SetForegroundWindow", wintypes.BOOL, wintypes.HWND),
    ("SetCapture", wintypes.HWND, wintypes.HWND), ("ReleaseCapture", wintypes.BOOL),
    ("GetClientRect", wintypes.BOOL, wintypes.HWND, R), ("GetWindowRect", wintypes.BOOL, wintypes.HWND, R),
    ("ScreenToClient", wintypes.BOOL, wintypes.HWND, POINTER(wintypes.POINT)),
    ("ClientToScreen", wintypes.BOOL, wintypes.HWND, POINTER(wintypes.POINT)),
    ("InvalidateRect", wintypes.BOOL, wintypes.HWND, c_void_p, wintypes.BOOL),
    ("SetCursor", H, H), ("LoadCursorW", H, H, c_void_p), ("DestroyIcon", wintypes.BOOL, H),
    ("DrawIconEx", wintypes.BOOL, wintypes.HDC, I, I, H, I, I, U, H, U),
    ("SetTimer", ctypes.c_size_t, wintypes.HWND, ctypes.c_size_t, U, c_void_p),
    ("KillTimer", wintypes.BOOL, wintypes.HWND, ctypes.c_size_t),
    ("FillRect", I, wintypes.HDC, R, H), ("DrawTextW", I, wintypes.HDC, wintypes.LPCWSTR, I, R, U),
    ("GetDpiForWindow", U, wintypes.HWND), ("SetWindowTextW", wintypes.BOOL, wintypes.HWND, wintypes.LPCWSTR),
    ("EnableWindow", wintypes.BOOL, wintypes.HWND, wintypes.BOOL),
    ("GetWindowLongPtrW", ctypes.c_ssize_t, wintypes.HWND, I),
    ("SetWindowLongPtrW", ctypes.c_ssize_t, wintypes.HWND, I, ctypes.c_ssize_t),
    ("GetWindowPlacement", wintypes.BOOL, wintypes.HWND, c_void_p),
    ("SetWindowPlacement", wintypes.BOOL, wintypes.HWND, c_void_p),
    ("MonitorFromWindow", H, wintypes.HWND, wintypes.DWORD), ("GetMonitorInfoW", wintypes.BOOL, H, c_void_p),
    ("WindowFromPoint", wintypes.HWND, wintypes.POINT), ("GetIconInfo", wintypes.BOOL, H, c_void_p),
    ("SetWindowRgn", I, wintypes.HWND, H, wintypes.BOOL),
    ("CreatePopupMenu", H), ("DestroyMenu", wintypes.BOOL, H),
    ("InsertMenuItemW", wintypes.BOOL, H, U, wintypes.BOOL, c_void_p), ("SetMenuInfo", wintypes.BOOL, H, c_void_p),
    ("TrackPopupMenuEx", I, H, U, I, I, wintypes.HWND, c_void_p),
    ("SetWindowDisplayAffinity", wintypes.BOOL, wintypes.HWND, wintypes.DWORD),
    ("RegisterClassExW", wintypes.ATOM, c_void_p),
    ("SystemParametersInfoW", wintypes.BOOL, U, U, c_void_p, U),
    ("UpdateLayeredWindow", wintypes.BOOL, wintypes.HWND, wintypes.HDC, c_void_p, c_void_p, wintypes.HDC, c_void_p,
     wintypes.COLORREF, c_void_p, wintypes.DWORD),
    ("SetLayeredWindowAttributes", wintypes.BOOL, wintypes.HWND, wintypes.COLORREF, ctypes.c_ubyte, wintypes.DWORD),
    ("GetWindowDisplayAffinity", wintypes.BOOL, wintypes.HWND, c_void_p),
    ("CallWindowProcW", LRESULT, c_void_p, wintypes.HWND, U, wintypes.WPARAM, wintypes.LPARAM),
    ("TrackMouseEvent", wintypes.BOOL, c_void_p), ("GetCursorPos", wintypes.BOOL, c_void_p),
    ("GetWindowThreadProcessId", wintypes.DWORD, wintypes.HWND, c_void_p),
    ("NotifyWinEvent", None, wintypes.DWORD, wintypes.HWND, wintypes.LONG, wintypes.LONG),
))
_declare(g32, (
    ("CreateSolidBrush", H, wintypes.COLORREF), ("SelectObject", H, wintypes.HDC, H), ("DeleteObject", wintypes.BOOL, H),
    ("CreateCompatibleDC", wintypes.HDC, wintypes.HDC), ("DeleteDC", wintypes.BOOL, wintypes.HDC),
    ("CreateDIBSection", H, wintypes.HDC, c_void_p, U, POINTER(c_void_p), H, wintypes.DWORD),
    ("BitBlt", wintypes.BOOL, wintypes.HDC, I, I, I, I, wintypes.HDC, I, I, wintypes.DWORD),
    ("StretchBlt", wintypes.BOOL, wintypes.HDC, I, I, I, I, wintypes.HDC, I, I, I, I, wintypes.DWORD),
    ("SetStretchBltMode", I, wintypes.HDC, I),
    ("SetTextColor", wintypes.COLORREF, wintypes.HDC, wintypes.COLORREF), ("SetBkMode", I, wintypes.HDC, I),
    ("CreateFontW", H, I, I, I, I, I, *(wintypes.DWORD,) * 8, wintypes.LPCWSTR),
    ("GetTextExtentPoint32W", wintypes.BOOL, wintypes.HDC, wintypes.LPCWSTR, I, POINTER(wintypes.SIZE)),
    ("CreateRoundRectRgn", H, I, I, I, I, I, I), ("GdiFlush", wintypes.BOOL),
))

COPY = 0x00CC0020
ODT_MENU, ODT_BUTTON = 1, 4
SELECTED, GRAYED, DISABLED, CHECKED, FOCUSED = 1, 2, 4, 8, 16
LEFT, CENTER, RIGHT = 0, 1, 2


# ---- colours, 0xRRGGBB
class Theme:
    def __init__(self, dark):
        self.dark = dark
        self.deep, self.barink, self.bardim = (0x0C0C0A, 0xF2EFE6, 0xB5B0A3) if dark else (0x0E0F0C, 0xF4F2EC, 0xB5B0A3)
        self.barbtn, self.barhot, self.barline = (0x34312B, 0x474339, 0x34312B) if dark else (0x2A2B26, 0x3D3E37, 0x2A2B26)
        self.bg, self.card, self.line = (0x161512, 0x262420, 0x34312B) if dark else (0xF4F2EC, 0xFFFFFF, 0xE2DFD6)
        self.ink, self.dim = (0xF2EFE6, 0xA9A497) if dark else (0x0E0F0C, 0x6A6C63)
        self.acc, self.accink = (0xB9DE4C, 0x12150A) if dark else (0xC8F250, 0x0E0F0C)
        self.btn, self.btnhot, self.btnink = (0x34312B, 0x403C35, 0xF2EFE6) if dark else (0x0E0F0C, 0x2A2B26, 0xF4F2EC)
        self.around = 0x0D0C0A                          # beside the picture: dark in both, so the picture stands out
        self.warn = 0xFFB454


def dark_wanted(config) -> bool:
    """The theme chosen in Settings, else what Windows says."""
    pref = getattr(config, "settings", {}).get("theme", "system")
    if pref in ("dark", "light"):
        return pref == "dark"
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
    except OSError:
        return False


def ref(rgb):
    return (rgb & 0xFF) << 16 | rgb & 0xFF00 | rgb >> 16


# ---- GDI+, only for smooth shapes
class _Startup(ctypes.Structure):
    _fields_ = [("version", c_uint32), ("debug", c_void_p), ("nothread", wintypes.BOOL), ("nocodecs", wintypes.BOOL)]


_plus = None


def _gp():
    global _plus
    if _plus is None:
        d = ctypes.WinDLL("gdiplus")
        F, P = c_float, c_void_p
        _declare(d, (
            ("GdiplusStartup", I, P, P, P), ("GdipCreateFromHDC", I, wintypes.HDC, P), ("GdipDeleteGraphics", I, P),
            ("GdipSetSmoothingMode", I, P, I), ("GdipSetPixelOffsetMode", I, P, I),
            ("GdipCreatePath", I, I, P), ("GdipDeletePath", I, P), ("GdipAddPathArc", I, P, F, F, F, F, F, F),
            ("GdipClosePathFigure", I, P), ("GdipCreateSolidFill", I, c_uint32, P), ("GdipDeleteBrush", I, P),
            ("GdipFillPath", I, P, P, P), ("GdipCreatePen1", I, c_uint32, F, I, P), ("GdipDeletePen", I, P),
            ("GdipDrawPath", I, P, P, P), ("GdipDrawArc", I, P, P, F, F, F, F, F, F),
            ("GdipSetPenStartCap", I, P, I), ("GdipSetPenEndCap", I, P, I),
            ("GdipFillRectangle", I, P, P, F, F, F, F)))
        token = ctypes.c_size_t()
        d.GdiplusStartup(byref(token), byref(_Startup(1, None, False, False)), None)
        _plus = d
    return _plus


class Shapes:
    """with Shapes(dc) as s: s.round(...), s.ring(...), s.arc(...), s.shade(...)"""

    def __init__(self, dc):
        self.d, self.dc, self.g = _gp(), dc, c_void_p()

    def __enter__(self):
        self.d.GdipCreateFromHDC(self.dc, byref(self.g))
        self.d.GdipSetSmoothingMode(self.g, 4)
        self.d.GdipSetPixelOffsetMode(self.g, 4)
        return self

    def __exit__(self, *exc):
        self.d.GdipDeleteGraphics(self.g)

    def _path(self, x, y, w, h, r):
        p, d = c_void_p(), max(min(2 * r, w, h), 0.01)
        self.d.GdipCreatePath(0, byref(p))
        for ax, ay, at in ((x, y, 180), (x + w - d, y, 270), (x + w - d, y + h - d, 0), (x, y + h - d, 90)):
            self.d.GdipAddPathArc(p, ax, ay, d, d, at, 90)
        self.d.GdipClosePathFigure(p)
        return p

    def round(self, x, y, w, h, r, rgb, alpha=255):
        p, b = self._path(x, y, w, h, r), c_void_p()
        self.d.GdipCreateSolidFill(alpha << 24 | rgb, byref(b))
        self.d.GdipFillPath(self.g, b, p)
        self.d.GdipDeleteBrush(b)
        self.d.GdipDeletePath(p)

    def ring(self, x, y, w, h, r, rgb, width=1.0):
        p, pen, half = None, c_void_p(), width / 2
        p = self._path(x + half, y + half, w - width, h - width, max(r - half, 0))
        self.d.GdipCreatePen1(0xFF000000 | rgb, width, 2, byref(pen))
        self.d.GdipDrawPath(self.g, pen, p)
        self.d.GdipDeletePen(pen)
        self.d.GdipDeletePath(p)

    def arc(self, x, y, d, start, sweep, rgb, width):
        pen = c_void_p()
        self.d.GdipCreatePen1(0xFF000000 | rgb, width, 2, byref(pen))
        self.d.GdipSetPenStartCap(pen, 2)
        self.d.GdipSetPenEndCap(pen, 2)
        self.d.GdipDrawArc(self.g, pen, x, y, d, d, start, sweep)
        self.d.GdipDeletePen(pen)

    def shade(self, x, y, w, h, rgb, alpha):
        b = c_void_p()
        self.d.GdipCreateSolidFill(alpha << 24 | rgb, byref(b))
        self.d.GdipFillRectangle(self.g, b, x, y, w, h)
        self.d.GdipDeleteBrush(b)


# ---- text and pictures in memory
class Fonts:
    def __init__(self, dpi, smooth=5):
        """smooth: 5 for text on a known colour (ClearType), 4 for text that is blended later."""
        self.dpi = dpi
        new = sys.getwindowsversion().build >= 22000
        text, icon = ("Segoe UI Variable Text", "Segoe Fluent Icons") if new else ("Segoe UI", "Segoe MDL2 Assets")
        px = lambda pt: -round(pt * dpi / 72)
        mk = lambda pt, weight, face: g32.CreateFontW(px(pt), 0, 0, 0, weight, 0, 0, 0, 1, 0, 0, smooth, 0, face)
        self.title, self.body, self.strong = mk(10.5, 700, text), mk(9.5, 400, text), mk(9.5, 600, text)
        self.head = mk(16, 700, "Segoe UI Variable Display" if new else "Segoe UI")
        self.icon, self.small = mk(11, 400, icon), mk(7, 400, icon)
        self._dc = g32.CreateCompatibleDC(None)

    def width(self, font, text):
        old, s = g32.SelectObject(self._dc, font), wintypes.SIZE()
        g32.GetTextExtentPoint32W(self._dc, text, len(text), byref(s))
        g32.SelectObject(self._dc, old)
        return s.cx

    def lines(self, font, text, width):
        """The height of text wrapped to width."""
        old, r = g32.SelectObject(self._dc, font), wintypes.RECT(0, 0, width, 0)
        u32.DrawTextW(self._dc, text, -1, byref(r), 0x410 | 0x800)          # calculate, wrap, no prefix
        g32.SelectObject(self._dc, old)
        return r.bottom

    def close(self):
        for f in (self.title, self.body, self.strong, self.head, self.icon, self.small):
            g32.DeleteObject(f)
        g32.DeleteDC(self._dc)


def text(dc, font, s, x, y, w, h, rgb, align=LEFT, wrap=False):
    old = g32.SelectObject(dc, font)
    g32.SetBkMode(dc, 1)
    g32.SetTextColor(dc, ref(rgb))
    flags = align | 0x800 | (0x10 if wrap else 0x20 | 0x4 | 0x8000)          # no prefix; one line, centred, ellipsis
    u32.DrawTextW(dc, s, -1, byref(wintypes.RECT(int(x), int(y), int(x + w), int(y + h))), flags)
    g32.SelectObject(dc, old)


def fill(dc, x, y, w, h, rgb):
    if w > 0 and h > 0:
        b = g32.CreateSolidBrush(ref(rgb))
        u32.FillRect(dc, byref(wintypes.RECT(int(x), int(y), int(x + w), int(y + h))), b)
        g32.DeleteObject(b)


class Dib:
    """A picture in memory with a device context: top-down BGRX, w*4 bytes a row, at address `bits`."""

    def __init__(self, w, h):
        self.w, self.h = max(int(w), 1), max(int(h), 1)
        self.dc = g32.CreateCompatibleDC(None)
        bi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), self.w, -self.h, 1, 32, 0)
        p = c_void_p()
        self.bmp = g32.CreateDIBSection(self.dc, byref(bi), 0, byref(p), None, 0)
        if not self.bmp:
            g32.DeleteDC(self.dc)
            raise OSError("no memory for a picture")
        self.bits = p.value
        self._old = g32.SelectObject(self.dc, self.bmp)

    def to(self, dc, x=0, y=0):
        g32.BitBlt(dc, x, y, self.w, self.h, self.dc, 0, 0, COPY)

    def bytes(self):
        g32.GdiFlush()
        return ctypes.string_at(self.bits, self.w * self.h * 4)

    def close(self):
        if self.dc:
            g32.SelectObject(self.dc, self._old)
            g32.DeleteObject(self.bmp)
            g32.DeleteDC(self.dc)
            self.dc = None


_msimg = None


def blend(dc, x, y, w, h, src, alpha):
    """A premultiplied BGRA picture onto another one, all of it alpha/255."""
    global _msimg
    if _msimg is None:
        d = ctypes.WinDLL("msimg32")
        _declare(d, (("AlphaBlend", wintypes.BOOL, wintypes.HDC, I, I, I, I, wintypes.HDC, I, I, I, I, wintypes.DWORD),))
        _msimg = d
    _msimg.AlphaBlend(dc, x, y, w, h, src, 0, 0, w, h, alpha << 16 | 1 << 24)


def layered(hwnd, x, y, w, h, dc, alpha):
    """Shows a premultiplied BGRA picture as that layered window, at x, y."""
    how = (ctypes.c_ubyte * 4)(0, 0, alpha, 1)
    return u32.UpdateLayeredWindow(hwnd, None, byref(wintypes.POINT(x, y)), byref(wintypes.SIZE(w, h)), dc,
                                   byref(wintypes.POINT(0, 0)), 0, byref(how), 2)


# ---- window classes
_classes = {}


def register(name, proc, style=0, icon=None):
    if name not in _classes:
        fn = WNDPROC(proc)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(wc)
        wc.style = style
        wc.lpfnWndProc = ctypes.cast(fn, c_void_p)
        wc.hCursor = u32.LoadCursorW(None, 32512)
        wc.lpszClassName = name
        wc.hIcon = icon
        _classes[name] = fn
        u32.RegisterClassExW(byref(wc))
    return name


# ---- buttons
class Button:
    """A BUTTON control that draws itself as a pill. `label` is what is seen, `name` what a screen reader
    says and the tooltip shows. kind: "bar" (on the black bar), "main" (lime) or "plain" (on a card)."""

    ID = 100

    def __init__(self, parent, name, label="", icon="", kind="bar", menu=False):
        Button.ID += 1
        self.id, self.name, self.label, self.icon, self.kind, self.menu = Button.ID, name, label, icon, kind, menu
        self.on = False                     # lit
        self.wide = True                    # the label is shown
        self.hot = self.ring = False
        self.enabled = self.shown = True
        self.back = 0
        self.rect = (0, 0, 0, 0)
        self.hwnd = u32.CreateWindowExW(0, "BUTTON", name, 0x40000000 | 0x10000000 | 0x10000 | 0xB, 0, 0, 0, 0,   # child, visible, tab, owner draw
                                        parent, self.id, None, None)

    def say(self, name):
        if name != self.name:
            self.name = name
            u32.SetWindowTextW(self.hwnd, name)
            return True

    def width(self, f, k):
        w = 0
        if self.icon:
            w += round(17 * k)
        if self.label and (self.wide or not self.icon):
            w += f.width(f.strong, self.label) + (round(6 * k) if self.icon else 0)
        if self.menu:
            w += round(13 * k)
        return w + round((22 if self.label and self.wide else 16) * k)

    def place(self, x, y, w, h):
        self.rect = (x, y, w, h)
        u32.SetWindowPos(self.hwnd, None, x, y, w, h, 0x4 | 0x10)

    def show(self, on):
        if on != self.shown:
            self.shown = on
            u32.ShowWindow(self.hwnd, 5 if on else 0)

    def enable(self, on):
        if on != self.enabled:
            self.enabled = on
            u32.EnableWindow(self.hwnd, on)
            self.redraw()

    def redraw(self):
        u32.InvalidateRect(self.hwnd, None, False)

    def draw(self, dc, w, h, state, t: Theme, f: Fonts, k):
        """Into dc at 0, 0."""
        if self.kind == "bar":
            face, ink = (t.barhot if self.hot else t.barbtn), t.barink
        elif self.kind == "main":
            face, ink = t.acc, t.accink
        else:
            face, ink = (t.btnhot if self.hot else t.btn), t.btnink
        if self.on:
            face, ink = t.acc, t.accink
        if state & SELECTED:
            face = _mix(face, 0x000000 if self.on or self.kind == "main" else 0xFFFFFF, 0.12)
        if not self.enabled:
            ink = _mix(ink, face, 0.55)
        fill(dc, 0, 0, w, h, self.back)
        with Shapes(dc) as s:
            s.round(0, 0, w, h, h / 2, face)
            if self.ring and state & FOCUSED:
                s.ring(0, 0, w, h, h / 2, t.barink if self.on or self.kind == "main" else t.acc, max(2 * k, 2))
        show = self.label if self.wide or not self.icon else ""
        x = round((11 if show else 8) * k)
        if self.icon:
            text(dc, f.icon, self.icon, x, 0, round(17 * k), h, ink, CENTER)
            x += round((23 if show else 17) * k)
        if show and not self.icon:
            text(dc, f.strong, show, 0, 0, w, h, ink, CENTER)
        elif show:
            text(dc, f.strong, show, x, 0, w - x - round((24 if self.menu else 0) * k) + (round(8 * k) if self.menu else 0), h, ink)
        if self.menu:
            text(dc, f.small, "\uE70D", w - round((21 if show else 18) * k), 0, round(12 * k), h, ink, CENTER)

    def paint(self, d: DRAWITEM, t, f, k):
        w, h = d.rc.right - d.rc.left, d.rc.bottom - d.rc.top
        if w <= 0 or h <= 0:
            return
        m = Dib(w, h)
        self.draw(m.dc, w, h, d.state, t, f, k)
        m.to(d.dc, d.rc.left, d.rc.top)
        m.close()


def _mix(a, b, f):
    return sum(round((a >> s & 255) * (1 - f) + (b >> s & 255) * f) << s for s in (0, 8, 16))


class Tips:
    """Tooltips for buttons."""

    def __init__(self, parent, dark):
        self.parent = parent
        self.hwnd = u32.CreateWindowExW(8, "tooltips_class32", None, 0x80000000 | 1 | 2, 0, 0, 0, 0, parent, None, None, None)
        self.theme(dark)
        self._have = {}

    def theme(self, dark):
        try:
            ux = ctypes.WinDLL("uxtheme")
            ux.SetWindowTheme.argtypes = (wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR)
            ux.SetWindowTheme(self.hwnd, "DarkMode_Explorer" if dark else "Explorer", None)
        except OSError:
            pass

    def set(self, hwnd, words):
        if self._have.get(hwnd) == words:
            return
        t = TOOLINFO(ctypes.sizeof(TOOLINFO), 1 | 0x10, self.parent, hwnd)      # by window, watch it for us
        t.text = words
        u32.SendMessageW(self.hwnd, 0x432 if hwnd not in self._have else 0x439, 0, ctypes.addressof(t))
        self._have[hwnd] = words


# ---- menus
class Menu:
    """items: (id, words, note, on, enabled) or None for a line. pick() shows it and returns the id or 0;
    the owner window passes WM_MEASUREITEM and WM_DRAWITEM of type ODT_MENU to measure() and draw()."""

    def __init__(self, items, theme, fonts, k):
        self.items, self.t, self.f, self.k = items, theme, fonts, k
        self.notes = max((fonts.width(fonts.body, i[2]) for i in items if i and i[2]), default=0)
        self.words = max((fonts.width(fonts.body, i[1]) for i in items if i), default=0)
        self._keep = []

    def pick(self, hwnd, x, y):
        """x, y: the screen point under which the menu's right edge goes."""
        m = u32.CreatePopupMenu()
        back = g32.CreateSolidBrush(ref(self.t.card))
        u32.SetMenuInfo(m, byref(MENUINFO(ctypes.sizeof(MENUINFO), 0x2 | 0x10, 0x80000000, 0, back)))   # background, style: no check column
        for n, i in enumerate(self.items):
            info = MENUITEMINFO(ctypes.sizeof(MENUITEMINFO), 0x100 | 0x1 | 0x2 | 0x20)
            words = "" if i is None else i[1] + (f", {i[2]}" if i[2] else "")
            acc = MSAAMENU(0xAA0DF00D, len(words), words)
            self._keep.append(acc)
            info.type = 0x100 | (0x800 if i is None else 0)
            info.state = 0 if i is None else (8 if i[3] else 0) | (0 if i[4] else 3)
            info.id = 1000 + n
            info.data = ctypes.addressof(acc)
            u32.InsertMenuItemW(m, n, True, byref(info))
        try:
            got = u32.TrackPopupMenuEx(m, 0x100 | 0x8, x, y, hwnd, None)             # return the id, right-aligned
        finally:
            u32.DestroyMenu(m)
            g32.DeleteObject(back)
        return self.items[got - 1000][0] if got else 0

    def measure(self, s: MEASUREITEM):
        i, k = self.items[s.item - 1000], self.k
        s.w = round((52 + (24 if self.notes else 0)) * k) + self.words + self.notes
        s.h = round((9 if i is None else 32) * k)

    def draw(self, d: DRAWITEM):
        n = d.item - 1000
        if not 0 <= n < len(self.items):
            return
        w, h = d.rc.right - d.rc.left, d.rc.bottom - d.rc.top
        m = Dib(w, h)
        self.row(m.dc, n, w, h, bool(d.state & SELECTED))
        m.to(d.dc, d.rc.left, d.rc.top)
        m.close()

    def row(self, dc, n, w, h, hot):
        i, k, t, f = self.items[n], self.k, self.t, self.f
        fill(dc, 0, 0, w, h, t.card)
        if i is None:
            fill(dc, round(12 * k), h // 2, w - round(24 * k), max(1, round(k)), t.line)
            return
        _, words, note, on, enabled = i
        if hot and enabled:
            with Shapes(dc) as s:
                s.round(4 * k, 1 * k, w - 8 * k, h - 2 * k, 8 * k, t.line)
        ink = t.ink if enabled else _mix(t.dim, t.card, 0.4)
        if on:
            with Shapes(dc) as s:
                s.round(14 * k, h / 2 - 4 * k, 8 * k, 8 * k, 4 * k, t.acc if t.dark else t.ink)
        text(dc, f.body, words, round(32 * k), 0, w - round(40 * k), h, ink)
        if note:
            text(dc, f.body, note, 0, 0, w - round(16 * k), h, t.dim if enabled else ink, RIGHT)


def frame_colours(hwnd, t: Theme):
    """Windows 11: the title bar in the bar's colour; Windows 10: dark."""
    try:
        dwm = ctypes.WinDLL("dwmapi")
        dwm.DwmSetWindowAttribute.argtypes = (wintypes.HWND, wintypes.DWORD, c_void_p, wintypes.DWORD)
        for attr, val in ((20, 1), (35, ref(t.deep)), (36, ref(t.barink)), (34, ref(t.barline))):
            dwm.DwmSetWindowAttribute(hwnd, attr, byref(c_uint32(val)), 4)
    except OSError:
        pass


def animations() -> bool:
    on = wintypes.BOOL(True)
    u32.SystemParametersInfoW(0x1042, 0, byref(on), 0)          # "Show animations in Windows"
    return bool(on.value)
