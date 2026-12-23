"""Capture layer for SyncPad Link (one laptop controls another).

``LinkInput`` wraps ``syncpad_input.dll`` (native/syncpad_input), which runs the
low-level hooks, Raw Input, ClipCursor, edge detection, hotkeys, the panic chord
(hold Ctrl+Alt+Esc) and a heartbeat watchdog on its own TIME_CRITICAL thread, so
Python's GIL can never stall local input.

If the DLL is missing, ``FallbackLinkInput`` gives the same API in pure ctypes.
It is for development only: its hooks run under the GIL, so it can jitter and
Windows may drop the hooks if Python stalls longer than LowLevelHooksTimeout.
The panic chord and watchdog still release capture from the hook thread.
"""
from __future__ import annotations

import ctypes
import os
import sys
import threading
import time
from collections import deque
from contextlib import contextmanager
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

# event kinds (match syncpad_input.c)
MOVE, WHEEL, KEY, BTN, EDGE, HOTKEY, PANIC, RELEASED, LOCK = range(1, 10)
KIND_NAMES = {MOVE: "move", WHEEL: "wheel", KEY: "key", BTN: "btn", EDGE: "edge",
              HOTKEY: "hotkey", PANIC: "panic", RELEASED: "released", LOCK: "lock"}
# HOTKEY actions
HK_TOGGLE, HK_PREV, HK_NEXT = 1, 2, 3
# RELEASED reasons
R_API, R_PANIC, R_WATCHDOG, R_LOCK, R_STOP = 1, 2, 3, 4, 5
# edge sides
LEFT, RIGHT, TOP, BOTTOM = 0, 1, 2, 3
WHEEL_UNIT = 120 * 8      # one wheel notch in WHEEL events
POS_ONE = 65536           # EDGE pos scale
VK_SCROLL = 0x91
# What a capture takes. A viewing window has the mouse itself, and needs at most the keys Windows would keep.
OFF, ALL, KEYS = 0, 1, 2

_asked = threading.local()
taps = []                 # f(LinkEvent) -> True to keep a key or hotkey from going any further (remotewin)


@contextmanager
def capturing(what: int):
    """capture(True) called by this thread in here takes only that: OFF, ALL or KEYS."""
    old = getattr(_asked, "what", ALL)
    _asked.what = what
    try:
        yield
    finally:
        _asked.what = old


def _what(on) -> int:
    return getattr(_asked, "what", ALL) if on else OFF


def _tapped(events):
    if not taps:
        return events
    return [e for e in events if e.kind not in (KEY, HOTKEY) or not any(t(e) for t in list(taps))]


class SiConfig(ctypes.Structure):
    _fields_ = [("dwell_ms", ctypes.c_int), ("watchdog_ms", ctypes.c_int),
                ("panic_ms", ctypes.c_int), ("toggle_vk", ctypes.c_int),
                ("flags", ctypes.c_int)]


class SiEdge(ctypes.Structure):
    _fields_ = [("id", ctypes.c_int), ("side", ctypes.c_int), ("coord", ctypes.c_int),
                ("start", ctypes.c_int), ("end", ctypes.c_int)]


class SiEvent(ctypes.Structure):
    _fields_ = [("kind", ctypes.c_int), ("a", ctypes.c_int), ("b", ctypes.c_int),
                ("c", ctypes.c_int), ("time", ctypes.c_uint)]


@dataclass(frozen=True)
class LinkEvent:
    """kind: MOVE a=dx b=dy (1/256 px) | WHEEL a=v b=h (960 per notch) |
    KEY a=scancode(|0x100 E0, |0x200 E1) b=down c=vk | BTN a=0..4 b=down |
    EDGE a=edge id b=pos 0..65536 | HOTKEY a=action | PANIC | RELEASED a=reason | LOCK."""
    kind: int
    a: int = 0
    b: int = 0
    c: int = 0
    time: int = 0

    @property
    def name(self) -> str:
        return KIND_NAMES.get(self.kind, str(self.kind))


@dataclass(frozen=True)
class Edge:
    id: int
    side: int      # LEFT/RIGHT/TOP/BOTTOM
    coord: int     # x for LEFT/RIGHT, y for TOP/BOTTOM (virtual-desktop px)
    start: int
    end: int


def find_dll() -> Path | None:
    here = Path(__file__).resolve().parent
    cands = [here / "bin" / "syncpad_input.dll", here / "syncpad_input.dll"]
    mei = getattr(sys, "_MEIPASS", None)
    if mei:
        cands += [Path(mei) / "bin" / "syncpad_input.dll", Path(mei) / "syncpad_input.dll"]
    for p in cands:
        if p.is_file():
            return p
    return None


def _beats(src):
    """The heartbeat thread: ten signs of life a second for the watchdog while anything is captured, and for two
    seconds after capture was asked for. The watchdog only acts during capture, so without it the thread rests."""
    while not src._hb_stop.is_set():
        src._hb_on.wait()
        src._hb_on.clear()
        until = time.monotonic() + 2
        while not src._hb_stop.wait(0.1):
            if src.captured:
                until = time.monotonic() + 2
            elif time.monotonic() > until:
                break
            src.heartbeat()


class LinkInput:
    """Native capture. Use :func:`create` to get this or the fallback."""

    native = True
    jitter_prone = False

    def __init__(self, dll_path: str | os.PathLike | None = None):
        path = Path(dll_path) if dll_path else find_dll()
        if path is None:
            raise FileNotFoundError("syncpad_input.dll not found")
        self.path = path
        d = self._dll = ctypes.CDLL(str(path))
        d.si_version.restype = ctypes.c_int
        d.si_start.argtypes = [ctypes.POINTER(SiConfig)]
        d.si_start.restype = ctypes.c_int
        d.si_stop.restype = None
        d.si_capture.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int]
        d.si_capture.restype = ctypes.c_int
        d.si_captured.restype = ctypes.c_int
        d.si_set_edges.argtypes = [ctypes.POINTER(SiEdge), ctypes.c_int]
        d.si_set_edges.restype = ctypes.c_int
        d.si_set_hotkeys.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int]
        d.si_set_hotkeys.restype = ctypes.c_int
        d.si_heartbeat.restype = None
        d.si_dropped.restype = ctypes.c_int
        d.si_poll.argtypes = [ctypes.POINTER(SiEvent), ctypes.c_int, ctypes.c_int]
        d.si_poll.restype = ctypes.c_int
        self._buf = (SiEvent * 512)()
        self._hb_stop = threading.Event()
        self._hb_on = threading.Event()             # capture was asked for: signs of life are needed
        self._hb: threading.Thread | None = None
        self.started = False

    def version(self) -> int:
        return self._dll.si_version()

    def start(self, edges: list[Edge] | tuple = (), hotkeys: dict | None = None, *,
              dwell_ms: int = 0, watchdog_ms: int = 500, heartbeat: bool = True) -> bool:
        """hotkeys: {"toggle_vk": VK_SCROLL, "cycle": True, "panic_ms": 600}."""
        hk = {"toggle_vk": VK_SCROLL, "cycle": True, "panic_ms": 600, **(hotkeys or {})}
        cfg = SiConfig(dwell_ms, watchdog_ms, hk["panic_ms"], hk["toggle_vk"], 1 if hk["cycle"] else 0)
        if not self._dll.si_start(ctypes.byref(cfg)):
            return False
        self.started = True
        self.set_edges(edges)
        if heartbeat:
            self._hb_stop.clear()
            self._hb = threading.Thread(target=self._beat, name="link-heartbeat", daemon=True)
            self._hb.start()
        return True

    def _beat(self):
        _beats(self)

    def heartbeat(self):
        self._dll.si_heartbeat()

    def stop(self):
        self._hb_stop.set()
        self._hb_on.set()
        if self._hb:
            self._hb.join(1)
            self._hb = None
        self._dll.si_stop()
        self.started = False

    def capture(self, on: bool, x: int = 0, y: int = 0) -> bool:
        """Start (cursor parked and clipped at x,y) or end capture. Returns state. See capturing()."""
        what = _what(on)
        if what == KEYS and self.version() < 0x00010200:
            what = OFF                      # an older DLL knows only everything or nothing
        on = bool(self._dll.si_capture(what, int(x), int(y)))
        if what:
            self._hb_on.set()
        return on

    @property
    def captured(self) -> bool:
        return bool(self._dll.si_captured())

    def set_edges(self, edges) -> int:
        edges = list(edges)
        arr = (SiEdge * max(1, len(edges)))(*[SiEdge(e.id, e.side, e.coord, e.start, e.end) for e in edges])
        return self._dll.si_set_edges(arr, len(edges))

    def set_hotkeys(self, toggle_vk: int = VK_SCROLL, cycle: bool = True, panic_ms: int = 600):
        self._dll.si_set_hotkeys(toggle_vk, 1 if cycle else 0, panic_ms)

    def dropped(self) -> int:
        return self._dll.si_dropped()

    def poll(self, timeout: float = 0.0) -> list[LinkEvent]:
        n = self._dll.si_poll(self._buf, len(self._buf), int(timeout * 1000))
        b = self._buf
        return _tapped([LinkEvent(b[i].kind, b[i].a, b[i].b, b[i].c, b[i].time) for i in range(n)])

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.stop()


# ---------------------------------------------------------------------------
# pure-ctypes fallback (development only; jitter-prone)
# ---------------------------------------------------------------------------
_u32 = ctypes.WinDLL("user32", use_last_error=True) if os.name == "nt" else None
_k32 = ctypes.WinDLL("kernel32", use_last_error=True) if os.name == "nt" else None
LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)


class _MSLL(ctypes.Structure):
    _fields_ = [("pt", wintypes.POINT), ("mouseData", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]


class _KBLL(ctypes.Structure):
    _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]


if _u32 is not None:
    _u32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
    _u32.SetWindowsHookExW.restype = wintypes.HHOOK
    _u32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
    _u32.CallNextHookEx.restype = LRESULT
    _u32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
    _u32.ClipCursor.argtypes = [ctypes.POINTER(wintypes.RECT)]
    _u32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    _u32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
    _u32.SetTimer.restype = ctypes.c_size_t


class FallbackLinkInput:
    """Same API as LinkInput, hooks in Python. Moves are cursor deltas (accelerated)."""

    native = False
    jitter_prone = True

    def __init__(self):
        self._q: deque[LinkEvent] = deque(maxlen=8192)
        self._cv = threading.Condition()
        self._captured = OFF
        self._clip = (0, 0)
        self._edges: list[Edge] = []
        self._remote: set[int] = set()
        self._btn_remote: set[int] = set()
        self._mods = {"ctrl": False, "alt": False, "esc": False}
        self._panic_since = 0.0
        self._panic_done = False
        self._edge_hold = False
        self._hb = time.monotonic()
        self._edge_cur = None
        self._edge_since = 0.0
        self._edge_fired = False
        self._tid = 0
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self.started = False
        self.cfg = {"toggle_vk": VK_SCROLL, "cycle": True, "panic_ms": 600,
                    "dwell_ms": 0, "watchdog_ms": 500}
        self._hb_stop = threading.Event()
        self._hb_on = threading.Event()

    def version(self) -> int:
        return 0

    def _push(self, kind, a=0, b=0, c=0):
        with self._cv:
            self._q.append(LinkEvent(kind, a, b, c, _k32.GetTickCount()))
            self._cv.notify()

    def _release(self, reason):
        if self._captured:
            if self._captured == ALL:
                _u32.ClipCursor(None)
            self._edge_hold = True
            self._push(RELEASED, reason)          # before captured reads False: who sees that finds the reason
            self._captured = OFF
        self._panic_since = 0.0

    def _apply_clip(self):
        if self._captured == ALL:
            x, y = self._clip
            _u32.ClipCursor(ctypes.byref(wintypes.RECT(x, y, x + 1, y + 1)))

    def _mouse(self, code, wp, lp):
        if code == 0:
            m = _MSLL.from_address(lp)
            if not (m.flags & 0x3):
                btns = {0x201: (0, 1), 0x202: (0, 0), 0x204: (1, 1), 0x205: (1, 0),
                        0x207: (2, 1), 0x208: (2, 0)}
                if wp in (0x20B, 0x20C):
                    btns[wp] = (4 if (m.mouseData >> 16) == 2 else 3, 1 if wp == 0x20B else 0)
                bt = btns.get(wp)
                if self._captured == ALL:
                    if bt:
                        b, down = bt
                        if down or b in self._btn_remote:
                            (self._btn_remote.add if down else self._btn_remote.discard)(b)
                            self._push(BTN, b, down)
                            return 1
                    elif wp == 0x200:
                        x, y = self._clip
                        dx, dy = m.pt.x - x, m.pt.y - y
                        if dx or dy:
                            self._push(MOVE, dx * 256, dy * 256)
                        return 1
                    elif wp in (0x20A, 0x20E):
                        v = ctypes.c_short(m.mouseData >> 16).value * 8
                        self._push(WHEEL, v if wp == 0x20A else 0, v if wp == 0x20E else 0)
                        return 1
                    else:
                        return 1
                elif bt and not bt[1] and bt[0] in self._btn_remote:
                    self._btn_remote.discard(bt[0])
                    self._push(BTN, bt[0], 0)
                    return 1
                elif wp == 0x200 and not self._captured:
                    self._edge_check(m.pt.x, m.pt.y)
        return _u32.CallNextHookEx(None, code, wp, lp)

    def _edge_check(self, x, y):
        hit = None
        for e in self._edges:
            touch = {LEFT: x <= e.coord, RIGHT: x >= e.coord, TOP: y <= e.coord}.get(e.side, y >= e.coord)
            along = y if e.side in (LEFT, RIGHT) else x
            if touch and e.start <= along <= e.end:
                ln = e.end - e.start
                hit = (e.id, ((along - e.start) << 16) // ln if ln > 0 else 0)
                break
        if self._edge_hold:                   # just came back: leave the edge first
            if hit:
                hit = None
            else:
                self._edge_hold = False
        if (hit[0] if hit else None) != (self._edge_cur[0] if self._edge_cur else None):
            self._edge_since = time.monotonic()
            self._edge_fired = False
        self._edge_cur = hit
        self._edge_tick()

    def _edge_tick(self):
        if self._edge_cur and not self._edge_fired and not self._captured:
            if (time.monotonic() - self._edge_since) * 1000 >= self.cfg["dwell_ms"]:
                self._edge_fired = True
                self._push(EDGE, *self._edge_cur)

    def _key(self, code, wp, lp):
        if code == 0:
            k = _KBLL.from_address(lp)
            if not (k.flags & 0x12):  # injected
                down = not (k.flags & 0x80)
                vk = k.vkCode
                if vk in (0xA2, 0xA3, 0x11):
                    self._mods["ctrl"] = down
                elif vk in (0xA4, 0xA5, 0x12):
                    self._mods["alt"] = down
                elif vk == 0x1B:
                    self._mods["esc"] = down
                if all(self._mods.values()):
                    self._panic_since = self._panic_since or time.monotonic()
                else:
                    self._panic_since = 0.0
                    self._panic_done = False
                sc = (k.scanCode & 0xFF) | (0x100 if k.flags & 1 else 0)
                if vk == 0x13:
                    sc = 0x245
                if self.cfg["toggle_vk"] and vk == self.cfg["toggle_vk"]:
                    if down and ("hk", vk) not in self._remote:
                        self._push(HOTKEY, HK_TOGGLE)
                    (self._remote.add if down else self._remote.discard)(("hk", vk))
                    return 1
                if self.cfg["cycle"] and self._mods["ctrl"] and self._mods["alt"] and vk in (0x25, 0x27):
                    if down:
                        self._push(HOTKEY, HK_PREV if vk == 0x25 else HK_NEXT)
                    return 1
                if self._captured:
                    if down:
                        self._remote.add(sc)
                        self._push(KEY, sc, 1, vk)
                        return 1
                    if sc in self._remote:
                        self._remote.discard(sc)
                        self._push(KEY, sc, 0, vk)
                        return 1
                elif not down and sc in self._remote:
                    self._remote.discard(sc)
                    self._push(KEY, sc, 0, vk)
                    return 1
        return _u32.CallNextHookEx(None, code, wp, lp)

    def _tick(self):
        now = time.monotonic()
        if self._panic_since and not self._panic_done and (now - self._panic_since) * 1000 >= self.cfg["panic_ms"]:
            self._panic_done = True
            self._release(R_PANIC)
            self._push(PANIC)
        elif self._captured:
            if (now - self._hb) * 1000 >= self.cfg["watchdog_ms"]:
                self._release(R_WATCHDOG)
            else:
                self._apply_clip()
        self._edge_tick()

    def _run(self):
        self._tid = _k32.GetCurrentThreadId()
        self._mp, self._kp = HOOKPROC(self._mouse), HOOKPROC(self._key)
        hm = _u32.SetWindowsHookExW(14, self._mp, None, 0)
        hk = _u32.SetWindowsHookExW(13, self._kp, None, 0)
        _u32.SetTimer(None, 0, 50, None)
        self._ok = bool(hm and hk)
        self._ready.set()
        msg = wintypes.MSG()
        while self._ok and _u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x0400 + 2:
                break
            if msg.message == 0x0400 + 1:
                if msg.wParam:
                    self._remote.clear()
                    self._btn_remote.clear()
                    self._clip = (ctypes.c_short(msg.lParam & 0xFFFF).value,
                                  ctypes.c_short((msg.lParam >> 16) & 0xFFFF).value)
                    self._hb = time.monotonic()
                    if msg.wParam == ALL:
                        _u32.SetCursorPos(*self._clip)
                    elif self._captured == ALL:
                        _u32.ClipCursor(None)
                    self._captured = int(msg.wParam)
                    self._apply_clip()
                else:
                    self._release(R_API)
                self._cap_done.set()
                continue
            if msg.message == 0x0113:  # WM_TIMER
                self._tick()
                continue
            _u32.DispatchMessageW(ctypes.byref(msg))
        self._release(R_STOP)
        if hm:
            _u32.UnhookWindowsHookEx(hm)
        if hk:
            _u32.UnhookWindowsHookEx(hk)

    def start(self, edges=(), hotkeys=None, *, dwell_ms=0, watchdog_ms=500, heartbeat=True) -> bool:
        if self.started:
            return True
        self.cfg.update(hotkeys or {})
        self.cfg.update(dwell_ms=dwell_ms, watchdog_ms=watchdog_ms)
        self._edges = list(edges)
        self._cap_done = threading.Event()
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, name="link-hooks", daemon=True)
        self._thread.start()
        self._ready.wait(5)
        if not getattr(self, "_ok", False):
            return False
        self.started = True
        if heartbeat:
            self._hb_stop.clear()
            threading.Thread(target=self._beat, daemon=True).start()
        return True

    def _beat(self):
        _beats(self)

    def heartbeat(self):
        self._hb = time.monotonic()

    def stop(self):
        self._hb_stop.set()
        self._hb_on.set()
        if self._thread:
            _u32.PostThreadMessageW(self._tid, 0x0400 + 2, 0, 0)
            self._thread.join(3)
            self._thread = None
        _u32.ClipCursor(None)
        self._captured = OFF
        self.started = False

    def capture(self, on, x=0, y=0) -> bool:
        if not self.started:
            return False
        self._cap_done.clear()
        lp = (int(x) & 0xFFFF) | ((int(y) & 0xFFFF) << 16)
        _u32.PostThreadMessageW(self._tid, 0x0400 + 1, _what(on), lp)
        self._cap_done.wait(1)
        if _what(on):
            self._hb_on.set()
        return bool(self._captured)

    @property
    def captured(self) -> bool:
        return bool(self._captured)

    def set_edges(self, edges) -> int:
        self._edges = list(edges)[:32]
        self._edge_cur = None
        return len(self._edges)

    def set_hotkeys(self, toggle_vk=VK_SCROLL, cycle=True, panic_ms=600):
        self.cfg.update(toggle_vk=toggle_vk, cycle=cycle, panic_ms=panic_ms)

    def dropped(self) -> int:
        return 0

    def poll(self, timeout: float = 0.0) -> list[LinkEvent]:
        with self._cv:
            if not self._q and timeout > 0:
                self._cv.wait(timeout)
            out = list(self._q)
            self._q.clear()
        return _tapped(out)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.stop()


def create(prefer_native: bool = True):
    """LinkInput if the DLL is present, else FallbackLinkInput (jitter-prone)."""
    if prefer_native and find_dll() is not None:
        try:
            return LinkInput()
        except OSError:
            pass
    return FallbackLinkInput()
