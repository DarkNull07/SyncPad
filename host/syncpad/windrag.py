"""Windows parts of dragging files across the edge: OLE drop targets on the screen edges, the ghost
card that follows the cursor, and which Explorer folder is under the cursor. Logic: linkdrag.py.

Everything here is ctypes. The drop targets and the ghost each live on their own thread with a
message loop. Colours are design direction C, dark (docs/design/README.md).
"""
import ctypes
import threading
import time
import uuid
from ctypes import wintypes
from pathlib import Path
from urllib.parse import unquote, urlparse

LRESULT = ctypes.c_ssize_t
HRESULT = ctypes.c_long
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

S_OK, E_NOINTERFACE = 0, 0x80004002 - (1 << 32)
CF_HDROP = 15
DROPEFFECT_NONE, DROPEFFECT_COPY = 0, 1
TYMED_HGLOBAL, DVASPECT_CONTENT = 1, 1
WS_POPUP = 0x80000000
WS_EX_TOPMOST, WS_EX_TOOLWINDOW, WS_EX_LAYERED = 0x8, 0x80, 0x80000
WS_EX_TRANSPARENT, WS_EX_NOACTIVATE = 0x20, 0x08000000
SWP_NOACTIVATE, SWP_SHOWWINDOW, SWP_HIDEWINDOW, SWP_NOSIZE, SWP_NOMOVE = 0x10, 0x40, 0x80, 0x1, 0x2
HWND_TOPMOST = wintypes.HWND(-1)
LWA_ALPHA = 0x2
ULW_ALPHA = 0x2
WM_TIMER, WM_APP_WAKE = 0x0113, 0x8000 + 11
WM_LBUTTONUP, WH_MOUSE_LL = 0x0202, 14
VK_LBUTTON, VK_RBUTTON, SM_SWAPBUTTON = 0x01, 0x02, 23
STRIP = 2               # px: the edge band that catches drags

# Design C, dark
BG, LINE, INK, DIM, ACC, ACCINK, TRACK = "#211F1B", "#34312B", "#F2EFE6", "#A9A497", "#B9DE4C", "#12150A", "#3A3731"
WARN = "#FFB454"


def _guid(s: str):
    return (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(s).bytes_le)


IID_IUnknown = uuid.UUID("00000000-0000-0000-C000-000000000046").bytes_le
IID_IDropTarget = uuid.UUID("00000122-0000-0000-C000-000000000046").bytes_le


class FORMATETC(ctypes.Structure):
    _fields_ = [("cfFormat", wintypes.WORD), ("ptd", ctypes.c_void_p), ("dwAspect", wintypes.DWORD),
                ("lindex", wintypes.LONG), ("tymed", wintypes.DWORD)]


class STGMEDIUM(ctypes.Structure):
    _fields_ = [("tymed", wintypes.DWORD), ("hGlobal", ctypes.c_void_p), ("pUnkForRelease", ctypes.c_void_p)]


class _WNDCLASS(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR)]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("pt", wintypes.POINT), ("mouseData", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_void_p)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


class VARIANT(ctypes.Structure):
    _fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort), ("r2", ctypes.c_ushort), ("r3", ctypes.c_ushort),
                ("lVal", ctypes.c_longlong), ("pad", ctypes.c_longlong)]


u32 = ctypes.WinDLL("user32", use_last_error=True)
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
ole32 = ctypes.WinDLL("ole32")
gdi32 = ctypes.WinDLL("gdi32")
shell32 = ctypes.WinDLL("shell32")
oleaut32 = ctypes.WinDLL("oleaut32")

u32.DefWindowProcW.restype = LRESULT
u32.DefWindowProcW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
u32.CreateWindowExW.restype = wintypes.HWND
u32.CreateWindowExW.argtypes = (wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND,
                                wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID)
u32.RegisterClassW.argtypes = (ctypes.POINTER(_WNDCLASS),)
u32.SetWindowPos.argtypes = (wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                             wintypes.UINT)
u32.SetLayeredWindowAttributes.argtypes = (wintypes.HWND, wintypes.COLORREF, ctypes.c_ubyte, wintypes.DWORD)
u32.GetMessageW.argtypes = (ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT)
u32.DispatchMessageW.argtypes = (ctypes.POINTER(wintypes.MSG),)
u32.TranslateMessage.argtypes = (ctypes.POINTER(wintypes.MSG),)
u32.PostThreadMessageW.argtypes = (wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
u32.SetTimer.argtypes = (wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p)
u32.SetTimer.restype = ctypes.c_size_t
u32.PeekMessageW.argtypes = (ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT)
u32.KillTimer.argtypes = (wintypes.HWND, ctypes.c_size_t)
u32.GetAsyncKeyState.restype = ctypes.c_short
u32.WindowFromPoint.argtypes = (wintypes.POINT,)
u32.WindowFromPoint.restype = wintypes.HWND
u32.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
u32.GetAncestor.restype = wintypes.HWND
u32.GetClassNameW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
u32.IsWindowVisible.argtypes = (wintypes.HWND,)
u32.SetWindowsHookExW.argtypes = (ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD)
u32.SetWindowsHookExW.restype = wintypes.HHOOK
u32.CallNextHookEx.argtypes = (wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
u32.CallNextHookEx.restype = LRESULT
u32.UnhookWindowsHookEx.argtypes = (wintypes.HHOOK,)
u32.UpdateLayeredWindow.argtypes = (wintypes.HWND, wintypes.HDC, ctypes.POINTER(wintypes.POINT),
                                    ctypes.POINTER(wintypes.SIZE), wintypes.HDC, ctypes.POINTER(wintypes.POINT),
                                    wintypes.COLORREF, ctypes.POINTER(BLENDFUNCTION), wintypes.DWORD)
u32.GetDC.restype = wintypes.HDC
u32.GetDC.argtypes = (wintypes.HWND,)
u32.ReleaseDC.argtypes = (wintypes.HWND, wintypes.HDC)
u32.GetDpiForWindow.argtypes = (wintypes.HWND,)
k32.GetModuleHandleW.restype = wintypes.HMODULE
k32.GetModuleHandleW.argtypes = (wintypes.LPCWSTR,)
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateCompatibleDC.argtypes = (wintypes.HDC,)
gdi32.CreateDIBSection.restype = wintypes.HBITMAP
gdi32.CreateDIBSection.argtypes = (wintypes.HDC, ctypes.c_void_p, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p),
                                   wintypes.HANDLE, wintypes.DWORD)
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.SelectObject.argtypes = (wintypes.HDC, wintypes.HGDIOBJ)
gdi32.DeleteObject.argtypes = (wintypes.HGDIOBJ,)
gdi32.DeleteDC.argtypes = (wintypes.HDC,)
ole32.RegisterDragDrop.argtypes = (wintypes.HWND, ctypes.c_void_p)
ole32.RevokeDragDrop.argtypes = (wintypes.HWND,)
ole32.ReleaseStgMedium.argtypes = (ctypes.POINTER(STGMEDIUM),)
ole32.CoCreateInstance.argtypes = (ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
                                   ctypes.POINTER(ctypes.c_void_p))
shell32.DragQueryFileW.argtypes = (ctypes.c_void_p, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT)
shell32.DragQueryFileW.restype = wintypes.UINT
shell32.SHGetFolderPathW.argtypes = (wintypes.HWND, ctypes.c_int, wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR)
oleaut32.SysFreeString.argtypes = (ctypes.c_void_p,)


def _per_monitor_dpi():
    try:
        u32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        u32.SetThreadDpiAwarenessContext.argtypes = (ctypes.c_void_p,)
        u32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
    except (AttributeError, OSError):
        pass


def _vcall(ptr, index, restype, *args):
    """Calls method `index` of the COM object at ptr. args: (ctype, value) pairs."""
    vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    proto = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *[a[0] for a in args])
    return proto(vtbl[index])(ptr, *[a[1] for a in args])


def _release(ptr):
    if ptr:
        _vcall(ptr, 2, wintypes.ULONG)


def _qi(ptr, iid: str):
    out = ctypes.c_void_p()
    g = _guid(iid)
    hr = _vcall(ptr, 0, HRESULT, (ctypes.c_void_p, ctypes.cast(g, ctypes.c_void_p)),
                (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(out)))
    return out.value if hr == 0 else None


def hdrop_files(data_object) -> list:
    """CF_HDROP paths from an IDataObject pointer."""
    fe = FORMATETC(CF_HDROP, None, DVASPECT_CONTENT, -1, TYMED_HGLOBAL)
    med = STGMEDIUM()
    hr = _vcall(data_object, 3, HRESULT, (ctypes.POINTER(FORMATETC), ctypes.byref(fe)),
                (ctypes.POINTER(STGMEDIUM), ctypes.byref(med)))
    if hr != 0:
        return []
    try:
        n = shell32.DragQueryFileW(med.hGlobal, 0xFFFFFFFF, None, 0)
        out = []
        for i in range(min(n, 200)):
            buf = ctypes.create_unicode_buffer(32768)
            shell32.DragQueryFileW(med.hGlobal, i, buf, 32768)
            out.append(buf.value)
        return out
    finally:
        ole32.ReleaseStgMedium(ctypes.byref(med))


# ======================================================================== drop target
class _DropTarget:
    """A static IDropTarget built by hand: a vtable of 7 callbacks and a pointer to it."""

    def __init__(self, on_enter, on_leave, on_drop):
        self.on_enter, self.on_leave, self.on_drop = on_enter, on_leave, on_drop
        self.files = []
        P = ctypes.WINFUNCTYPE
        lp = ctypes.POINTER(wintypes.DWORD)
        self._fns = [
            P(HRESULT, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(self._qi),
            P(wintypes.ULONG, ctypes.c_void_p)(lambda this: 1),
            P(wintypes.ULONG, ctypes.c_void_p)(lambda this: 1),
            P(HRESULT, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.c_uint64, lp)(self._enter),
            P(HRESULT, ctypes.c_void_p, wintypes.DWORD, ctypes.c_uint64, lp)(self._over),
            P(HRESULT, ctypes.c_void_p)(self._leave),
            P(HRESULT, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.c_uint64, lp)(self._drop),
        ]
        self._vtbl = (ctypes.c_void_p * 7)(*[ctypes.cast(f, ctypes.c_void_p) for f in self._fns])
        self._obj = ctypes.c_void_p(ctypes.addressof(self._vtbl))
        self.ptr = ctypes.addressof(self._obj)

    def _qi(self, this, riid, ppv):
        iid = ctypes.string_at(riid, 16)
        if iid in (IID_IUnknown, IID_IDropTarget):
            ppv[0] = this
            return S_OK
        ppv[0] = None
        return E_NOINTERFACE

    def _enter(self, this, data, keys, pt, effect):
        try:
            self.files = hdrop_files(data)
        except OSError:
            self.files = []
        effect[0] = DROPEFFECT_COPY if self.files else DROPEFFECT_NONE
        if self.files:
            _safe(self.on_enter, self.files)
        return S_OK

    def _over(self, this, keys, pt, effect):
        effect[0] = DROPEFFECT_COPY if self.files else DROPEFFECT_NONE
        if self.files:
            _safe(self.on_enter, self.files)        # keeps the list fresh while it sits on the edge
        return S_OK

    def _leave(self, this):
        self.files = []
        _safe(self.on_leave)
        return S_OK

    def _drop(self, this, data, keys, pt, effect):
        effect[0] = DROPEFFECT_NONE                 # nothing moves or copies here; the other laptop copies
        had, self.files = self.files, []
        if had:
            _safe(self.on_drop)
        return S_OK


def _safe(fn, *a):
    try:
        fn(*a)
    except Exception:                               # noqa: BLE001 - never raise into COM
        pass


def edge_strips(monitors):
    """Rects (x, y, w, h) along every monitor side that no other monitor touches."""
    out = []
    for m in monitors:
        x, y, w, h = m
        sides = [((x, y, STRIP, h), "l"), ((x + w - STRIP, y, STRIP, h), "r"),
                 ((x, y, w, STRIP), "t"), ((x, y + h - STRIP, w, STRIP), "b")]
        for rect, side in sides:
            touched = False
            for o in monitors:
                if o is m:
                    continue
                ox, oy, ow, oh = o
                vert = side in "lr"
                overlap = (min(y + h, oy + oh) > max(y, oy)) if vert else (min(x + w, ox + ow) > max(x, ox))
                if not overlap:
                    continue
                if (side == "l" and ox + ow == x) or (side == "r" and ox == x + w) or \
                        (side == "t" and oy + oh == y) or (side == "b" and oy == y + h):
                    touched = True
            if not touched:
                out.append(rect)
    return out


class EdgeStrips:
    """Invisible (alpha 1) topmost windows on the screen edges, shown only while the left button is
    down so they never take a normal click. They are OLE drop targets."""

    def __init__(self, monitors=None):
        self._monitors = monitors
        self._tid = None
        self._run = False
        self.target = None
        self._at, self._moved = None, 0.0   # where the pointer was, and since when
        self._down = False                  # the button, as _watch() saw it last
        self._news = threading.Event()
        self.wanted = lambda: True          # False: no laptop is there to drag to, so nothing is looked at

    def start(self, on_enter, on_leave, on_drop):
        self.target = _DropTarget(on_enter, on_leave, on_drop)
        self._run = True
        threading.Thread(target=self._thread, daemon=True, name="syncpad-link-strips").start()

    def stop(self):
        self._run = False
        self.wake()
        if self._tid:
            u32.PostThreadMessageW(self._tid, WM_APP_WAKE, 0, 0)

    def wake(self):
        """wanted() may say something else now."""
        self._news.set()

    def _watch(self):
        """Looks at the button. The windows' thread, for which every turn costs much more, only hears of changes."""
        told = 0.0
        while self._run:
            now, wanted = time.monotonic(), self.wanted()
            vk = VK_RBUTTON if u32.GetSystemMetrics(SM_SWAPBUTTON) else VK_LBUTTON
            down = wanted and bool(u32.GetAsyncKeyState(vk) & 0x8000)
            if down != self._down or wanted and now - told > 5:         # the monitors, now and then
                self._down, told = down, now
                u32.PostThreadMessageW(self._tid, WM_APP_WAKE, 0, 0)
            self._news.wait(self._pace(now) if wanted else 10)          # wake() says when that changes
            self._news.clear()

    def _pace(self, now):
        """Seconds until the next look at the button: quick while the pointer moves, as it does in a drag."""
        pt = wintypes.POINT()
        u32.GetCursorPos(ctypes.byref(pt))
        if (pt.x, pt.y) != self._at:
            self._at, self._moved = (pt.x, pt.y), now
        still = now - self._moved
        return 0.033 if still < 1 else 0.1 if still < 5 else 0.25

    def _rects(self):
        if self._monitors is not None:
            return edge_strips(self._monitors())
        from .layout import enumerate_monitors
        return edge_strips([(m.x, m.y, m.w, m.h) for m in enumerate_monitors()])

    def _thread(self):
        _per_monitor_dpi()
        self._tid = k32.GetCurrentThreadId()
        ole32.OleInitialize(None)
        self._proc = WNDPROC(lambda h, m, w, l: u32.DefWindowProcW(h, m, w, l))
        wc = _WNDCLASS()
        wc.lpfnWndProc = self._proc
        wc.hInstance = k32.GetModuleHandleW(None)
        wc.lpszClassName = "SyncPadLinkEdge"
        u32.RegisterClassW(ctypes.byref(wc))
        wins, rects, shown = [], [], False
        last_layout = 0.0
        msg = wintypes.MSG()
        u32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)              # from here on this thread can be told things
        threading.Thread(target=self._watch, daemon=True, name="syncpad-link-button").start()
        try:
            while self._run and u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_APP_WAKE and not msg.hWnd:
                    now = time.monotonic()
                    if now - last_layout > 4 and not shown:       # monitors change: rebuild now and then
                        last_layout = now
                        new = self._rects()
                        if new != rects:
                            for h in wins:
                                ole32.RevokeDragDrop(h)
                                u32.DestroyWindow(h)
                            rects, wins = new, []
                            for (x, y, w, h) in rects:
                                hw = u32.CreateWindowExW(WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_TOPMOST |
                                                         WS_EX_NOACTIVATE, wc.lpszClassName, "", WS_POPUP,
                                                         x, y, w, h, None, None, wc.hInstance, None)
                                u32.SetLayeredWindowAttributes(hw, 0, 1, LWA_ALPHA)
                                ole32.RegisterDragDrop(hw, self.target.ptr)
                                wins.append(hw)
                    down = self._down
                    if down != shown:
                        shown = down
                        flags = SWP_NOACTIVATE | SWP_NOMOVE | SWP_NOSIZE | (SWP_SHOWWINDOW if down else SWP_HIDEWINDOW)
                        for h in wins:
                            u32.SetWindowPos(h, HWND_TOPMOST, 0, 0, 0, 0, flags)
                    continue
                u32.TranslateMessage(ctypes.byref(msg))
                u32.DispatchMessageW(ctypes.byref(msg))
        finally:
            for h in wins:
                ole32.RevokeDragDrop(h)
                u32.DestroyWindow(h)
            ole32.OleUninitialize()


# ======================================================================== ghost card
def _font(size, semi=False):
    from PIL import ImageFont
    for name in (("seguisb.ttf", "segoeuib.ttf") if semi else ("segoeui.ttf",)) + ("arial.ttf",):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _ease_out(t):
    t = min(max(t, 0.0), 1.0)
    return 1 - (1 - t) ** 3


def render_card(title, sub, count, k=1.0, progress=None, state="drag", appear=1.0):
    """The ghost card as an RGBA PIL image (with its soft shadow). state: drag, copy, done, fail."""
    from PIL import Image, ImageDraw, ImageFilter
    s = lambda v: max(1, round(v * k))                               # noqa: E731
    W, H, pad = s(288), s(76), s(18)
    img = Image.new("RGBA", (W + pad * 2, H + pad * 2), (0, 0, 0, 0))
    sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle((pad, pad + s(6), pad + W, pad + H + s(6)), s(14), fill=(0, 0, 0, 150))
    img = Image.alpha_composite(img, sh.filter(ImageFilter.GaussianBlur(s(10))))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((pad, pad, pad + W - 1, pad + H - 1), s(14), fill=BG, outline=LINE, width=max(1, s(1)))
    # file tile: lime square with a folded page, count badge when more than one
    tx, ty, ts = pad + s(14), pad + s(16), s(44)
    tile = ACC if state != "fail" else WARN
    d.rounded_rectangle((tx, ty, tx + ts, ty + ts), s(10), fill=tile)
    px, py, pw, ph, fold = tx + s(14), ty + s(10), s(16), s(22), s(6)
    d.polygon([(px, py), (px + pw - fold, py), (px + pw, py + fold), (px + pw, py + ph), (px, py + ph)], fill=ACCINK)
    d.polygon([(px + pw - fold, py), (px + pw - fold, py + fold), (px + pw, py + fold)], fill=tile)
    if state == "done":
        d.line([(px + s(3), py + s(13)), (px + s(7), py + s(17)), (px + s(13), py + s(9))], fill=tile, width=s(2))
    if count > 1:
        r = s(10)
        cx, cy = tx + ts - s(2), ty + s(2)
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=INK, outline=BG, width=s(2))
        label = str(count) if count < 100 else "99+"
        f = _font(s(10), True)
        d.text((cx, cy), label, font=f, fill=BG, anchor="mm")
    x0 = tx + ts + s(14)
    maxw = pad + W - s(16) - x0
    ft, fs = _font(s(14), True), _font(s(12))
    t = title
    while d.textlength(t, font=ft) > maxw and len(t) > 4:
        t = t[:-2]
        if not t.endswith("…"):
            t = t[:-1] + "…"
    d.text((x0, pad + s(17)), t, font=ft, fill=INK)
    d.text((x0, pad + s(39)), sub, font=fs, fill=WARN if state == "fail" else DIM)
    if progress is not None and state in ("copy", "done"):
        by, bh = pad + H - s(14), s(4)
        d.rounded_rectangle((x0, by, pad + W - s(16), by + bh), s(2), fill=TRACK)
        fx = x0 + round((pad + W - s(16) - x0) * min(max(progress, 0.0), 1.0))
        if fx > x0 + bh:
            d.rounded_rectangle((x0, by, fx, by + bh), s(2), fill=ACC)
    if appear < 1.0:                                   # fade and grow in from 94 %
        a = _ease_out(appear)
        sc = 0.94 + 0.06 * a
        w2, h2 = max(1, round(img.width * sc)), max(1, round(img.height * sc))
        small = img.resize((w2, h2), Image.LANCZOS)
        out = Image.new("RGBA", img.size, (0, 0, 0, 0))
        out.paste(small, ((img.width - w2) // 2, (img.height - h2) // 2))
        alpha = out.getchannel("A").point(lambda v: int(v * a))
        out.putalpha(alpha)
        img = out
    return img


class Ghost:
    """A layered, click-through window that follows the cursor with a little lag (spring)."""

    def __init__(self):
        self._tid = None
        self._q = []
        self._lock = threading.Lock()
        self._ready = threading.Event()
        self.on_up = None
        threading.Thread(target=self._thread, daemon=True, name="syncpad-link-ghost").start()
        self._ready.wait(3)

    def post(self, fn):
        with self._lock:
            self._q.append(fn)
        if self._tid:
            u32.PostThreadMessageW(self._tid, WM_APP_WAKE, 0, 0)

    def _thread(self):
        _per_monitor_dpi()
        self._tid = k32.GetCurrentThreadId()
        self._proc = WNDPROC(lambda h, m, w, l: u32.DefWindowProcW(h, m, w, l))
        wc = _WNDCLASS()
        wc.lpfnWndProc = self._proc
        wc.hInstance = k32.GetModuleHandleW(None)
        wc.lpszClassName = "SyncPadLinkGhost"
        u32.RegisterClassW(ctypes.byref(wc))
        self.hwnd = u32.CreateWindowExW(WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_TOOLWINDOW |
                                        WS_EX_NOACTIVATE, wc.lpszClassName, "SyncPad drag", WS_POPUP,
                                        0, 0, 10, 10, None, None, wc.hInstance, None)
        self._hook = None
        self._hookproc = HOOKPROC(self._mouse)
        self.visible, self.state = False, None
        self.title, self.sub, self.count, self.progress = "", "", 1, None
        self.pos = None
        self.t_show = self.t_hide_at = 0.0
        self.fade_from = None
        self._img = None
        self._dirty = True
        self._k = 1.0
        self._ready.set()
        timer = 0                               # runs only while the card is on screen
        msg = wintypes.MSG()
        while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            with self._lock:
                q, self._q = self._q, []
            for fn in q:
                _safe(fn)
            frame = msg.message == WM_TIMER and not msg.hWnd
            if frame:
                _safe(self._frame)
            if self.visible and not timer:
                timer = u32.SetTimer(None, 0, 16, None)
            elif not self.visible and timer:
                u32.KillTimer(None, timer)
                timer = 0
            if frame:
                continue
            u32.TranslateMessage(ctypes.byref(msg))
            u32.DispatchMessageW(ctypes.byref(msg))

    def _mouse(self, code, wp, lp):
        if code >= 0 and wp == WM_LBUTTONUP and self.on_up is not None:
            cb = self.on_up
            threading.Thread(target=_safe, args=(cb,), daemon=True).start()
        return u32.CallNextHookEx(None, code, wp, lp)

    def set_hook(self, on):
        if on and self._hook is None:
            self._hook = u32.SetWindowsHookExW(WH_MOUSE_LL, self._hookproc, k32.GetModuleHandleW(None), 0)
        elif not on and self._hook is not None:
            u32.UnhookWindowsHookEx(self._hook)
            self._hook = None

    def _frame(self):
        if not self.visible:
            return
        from .motion import reduced_motion
        now = time.monotonic()
        pt = wintypes.POINT()
        u32.GetCursorPos(ctypes.byref(pt))
        try:
            self._k = max(1.0, u32.GetDpiForWindow(self.hwnd) / 96)
        except (AttributeError, OSError):
            self._k = 1.0
        target = (pt.x + 14 * self._k, pt.y + 10 * self._k)
        rm = reduced_motion()
        if self.pos is None or rm:
            self.pos = list(target)
        else:                                   # critically damped follow: about 60 ms behind
            a = 0.45
            self.pos[0] += (target[0] - self.pos[0]) * a
            self.pos[1] += (target[1] - self.pos[1]) * a
        appear = 1.0 if rm else min(1.0, (now - self.t_show) / 0.18)
        alpha = 255
        if self.t_hide_at and now >= self.t_hide_at:
            f = 1.0 if rm else (now - self.t_hide_at) / 0.22
            if f >= 1.0:
                self._hide_now()
                return
            alpha = int(255 * (1 - _ease_out(f)))
        if self._dirty or appear < 1.0:
            self._img = render_card(self.title, self.sub, self.count, self._k, self.progress, self.state, appear)
            self._dirty = appear < 1.0
        self._blit(self._img, int(self.pos[0]), int(self.pos[1]), alpha)

    def _blit(self, img, x, y, alpha):
        w, h = img.size
        pad = round(18 * self._k)
        x, y = x - pad, y - pad
        # premultiplied BGRA, top-down
        r, g, b, a = img.split()
        from PIL import Image, ImageChops
        r, g, b = (ImageChops.multiply(ch, a) for ch in (r, g, b))
        raw = Image.merge("RGBA", (b, g, r, a)).tobytes()
        screen = u32.GetDC(None)
        mem = gdi32.CreateCompatibleDC(screen)
        bi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        bits = ctypes.c_void_p()
        bmp = gdi32.CreateDIBSection(mem, ctypes.byref(bi), 0, ctypes.byref(bits), None, 0)
        try:
            ctypes.memmove(bits, raw, len(raw))
            old = gdi32.SelectObject(mem, bmp)
            blend = BLENDFUNCTION(0, 0, alpha, 1)
            u32.UpdateLayeredWindow(self.hwnd, screen, ctypes.byref(wintypes.POINT(x, y)),
                                    ctypes.byref(wintypes.SIZE(w, h)), mem, ctypes.byref(wintypes.POINT(0, 0)),
                                    0, ctypes.byref(blend), ULW_ALPHA)
            u32.SetWindowPos(self.hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                             SWP_NOACTIVATE | SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)
            gdi32.SelectObject(mem, old)
        finally:
            gdi32.DeleteObject(bmp)
            gdi32.DeleteDC(mem)
            u32.ReleaseDC(None, screen)

    def _hide_now(self):
        self.visible = False
        self.t_hide_at = 0.0
        self.set_hook(False)
        u32.ShowWindow(self.hwnd, 0)

    # ---- called from any thread
    def show(self, title, sub, count):
        def run():
            self.title, self.sub, self.count, self.progress, self.state = title, sub, count, None, "drag"
            self.visible, self.t_show, self.t_hide_at, self.pos, self._dirty = True, time.monotonic(), 0.0, None, True
        self.post(run)

    def update(self, progress=None, sub=None, state=None, hide_after=None):
        def run():
            if progress is not None:
                self.progress = progress
            if sub is not None:
                self.sub = sub
            if state is not None:
                self.state = state
            if hide_after is not None:
                self.t_hide_at = time.monotonic() + hide_after
            self._dirty = True
        self.post(run)

    def hide(self):
        self.post(lambda: setattr(self, "t_hide_at", time.monotonic()) if self.visible else None)

    def watch_up(self, cb):
        def run():
            self.on_up = cb
            self.set_hook(cb is not None)
        self.post(run)


# ======================================================================== Explorer folder under the cursor
CLSID_ShellWindows = "9BA05972-F6A8-11CF-A442-00A0C90A8F39"
IID_IShellWindows = "85CB6900-4D95-11CF-960C-0080C7F4EE85"
IID_IWebBrowser2 = "D30C1661-CDAF-11D0-8A3E-00C04FC9E26E"
IID_IServiceProvider = "6D5140C1-7436-11CE-8034-00AA006009FA"
SID_STopLevelBrowser = "4C96BE40-915C-11CF-99D3-00AA004AE837"
IID_IShellBrowser = "000214E2-0000-0000-C000-000000000046"


def desktop_dir() -> str:
    buf = ctypes.create_unicode_buffer(260)
    if shell32.SHGetFolderPathW(None, 0x10, None, 0, buf) == 0 and buf.value:
        return buf.value
    return str(Path.home() / "Desktop")


def _class(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(256)
    u32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def url_to_path(url: str):
    if not url.lower().startswith("file:"):
        return None
    p = urlparse(url)
    path = unquote(p.path)
    if p.netloc:                                           # \\server\share
        return "\\\\" + p.netloc + path.replace("/", "\\")
    if len(path) > 2 and path[0] == "/" and path[2] == ":":
        path = path[1:]
    return path.replace("/", "\\")


def explorer_folders():
    """[(top-level hwnd, tab hwnd or None, tab visible, folder path)] for open Explorer windows."""
    ole32.CoInitializeEx(None, 2)                           # apartment; fine if already initialised
    out = []
    sw = ctypes.c_void_p()
    hr = ole32.CoCreateInstance(ctypes.cast(_guid(CLSID_ShellWindows), ctypes.c_void_p), None, 0x17,
                                ctypes.cast(_guid(IID_IShellWindows), ctypes.c_void_p), ctypes.byref(sw))
    if hr != 0 or not sw.value:
        return out
    try:
        n = wintypes.LONG()
        _vcall(sw.value, 7, HRESULT, (ctypes.POINTER(wintypes.LONG), ctypes.byref(n)))
        for i in range(n.value):
            v = VARIANT()
            v.vt, v.lVal = 3, i                              # VT_I4
            disp = ctypes.c_void_p()
            if _vcall(sw.value, 8, HRESULT, (VARIANT, v), (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(disp))) != 0 \
                    or not disp.value:
                continue
            wb = _qi(disp.value, IID_IWebBrowser2)
            _release(disp.value)
            if not wb:
                continue
            try:
                h = ctypes.c_ssize_t()
                _vcall(wb, 37, HRESULT, (ctypes.POINTER(ctypes.c_ssize_t), ctypes.byref(h)))
                bstr = ctypes.c_void_p()
                _vcall(wb, 30, HRESULT, (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(bstr)))
                url = ctypes.wstring_at(bstr.value) if bstr.value else ""
                oleaut32.SysFreeString(bstr)
                tab, vis = None, True
                sp = _qi(wb, IID_IServiceProvider)
                if sp:
                    sb = ctypes.c_void_p()
                    if _vcall(sp, 3, HRESULT, (ctypes.c_void_p, ctypes.cast(_guid(SID_STopLevelBrowser), ctypes.c_void_p)),
                              (ctypes.c_void_p, ctypes.cast(_guid(IID_IShellBrowser), ctypes.c_void_p)),
                              (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(sb))) == 0 and sb.value:
                        th = wintypes.HWND()
                        if _vcall(sb.value, 3, HRESULT, (ctypes.POINTER(wintypes.HWND), ctypes.byref(th))) == 0:
                            tab, vis = th.value, bool(u32.IsWindowVisible(th))
                        _release(sb.value)
                    _release(sp)
                out.append((h.value, tab, vis, url_to_path(url)))
            finally:
                _release(wb)
    finally:
        _release(sw.value)
    return out


def folder_at(x, y, folders=explorer_folders):
    """The folder a drop at (x, y) should go to: the Explorer window there (its visible tab), the
    Desktop for the desktop itself, else None (the caller uses the Desktop)."""
    hwnd = u32.WindowFromPoint(wintypes.POINT(int(x), int(y)))
    root = u32.GetAncestor(hwnd, 2) if hwnd else None        # GA_ROOT
    if not root:
        return None
    cls = _class(root)
    if cls in ("Progman", "WorkerW"):
        return desktop_dir()
    if cls not in ("CabinetWClass", "ExploreWClass"):
        return None
    best = None
    for top, tab, vis, path in folders():
        if top == root and path and Path(path).is_dir():
            if vis:
                return path
            best = best or path
    return best


class WinDragNative:
    """linkdrag's native side on Windows."""

    def __init__(self):
        self.strips = EdgeStrips()
        self.ghost = Ghost()
        self.wake = self.strips.wake

    def start(self, on_enter, on_leave, on_drop, wanted=None):
        if wanted is not None:
            self.strips.wanted = wanted
        self.strips.start(on_enter, on_leave, on_drop)

    def stop(self):
        self.strips.stop()

    def ghost_show(self, title, sub, count):
        self.ghost.show(title, f"{sub} · Let go to copy here", count)

    def ghost_progress(self, frac, sub):
        self.ghost.update(progress=frac, sub=sub, state="copy")

    def ghost_done(self, text, ok=True):
        self.ghost.update(progress=1.0 if ok else None, sub=text, state="done" if ok else "fail",
                          hide_after=1.4 if ok else 2.4)

    def ghost_hide(self):
        self.ghost.hide()

    def watch_up(self, cb):
        self.ghost.watch_up(cb)

    def cursor(self):
        pt = wintypes.POINT()
        u32.GetCursorPos(ctypes.byref(pt))
        return pt.x, pt.y

    def folder_at(self, x, y):
        return folder_at(x, y)

    def desktop(self):
        return desktop_dir()
