"""When the Start menu opens and closes, and where its card is on the screen.

Windows says so itself: Start's window is always there, only cloaked, and a WinEvent comes the moment that changes. So
nothing is looked at in between. The window covers the whole screen; the card in it is found with UI Automation, on a
thread of its own because Start may take a while to answer. It slides in for half a second, so its place is read again after
that, and kept for the next time. How it slides was measured on Windows 11 (opening, closing). Another panel beside it (Phone Link's) counts as part of the card: ours stands next to it.
"""
from __future__ import annotations

import ctypes
import os
import threading
import time
import uuid
from ctypes import byref, wintypes
from typing import NamedTuple

HOST, SEARCH = "startmenuexperiencehost.exe", "searchhost.exe"          # the second has the keyboard while Start is open
FRONT, CLOAKED, UNCLOAKED = 0x3, 0x8017, 0x8018
SETTLED = 0.5                       # Start stands still this long after it opened
V = ctypes.c_void_p
EVENT = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND, wintypes.LONG, wintypes.LONG, wintypes.DWORD, wintypes.DWORD)


class Slide(NamedTuple):
    """One of Start's movements: seconds after its event, how long, and the curve."""
    after: float
    lasts: float
    curve: tuple

    def when(self, p):
        """Seconds after the event at which it is that far."""
        lo, hi = self.after, self.after + self.lasts
        for _ in range(12):
            t = (lo + hi) / 2
            if self.at(t) < p:
                lo = t
            else:
                hi = t
        return (lo + hi) / 2

    def at(self, t):
        """How far it is t seconds after the event, 0 to 1."""
        x = min(1.0, max(0.0, (t - self.after) / self.lasts))
        if x in (0.0, 1.0):
            return x
        (x1, y1, x2, y2), lo, hi = self.curve, 0.0, 1.0
        for _ in range(18):
            s = (lo + hi) / 2
            if 3 * (1 - s) ** 2 * s * x1 + 3 * (1 - s) * s * s * x2 + s ** 3 < x:
                lo = s
            else:
                hi = s
        return min(1.0, max(0.0, 3 * (1 - s) ** 2 * s * y1 + 3 * (1 - s) * s * s * y2 + s ** 3))


# Read every few milliseconds from the real one, and fitted to 1.2 and 0.5 pixels. From below the taskbar's edge and back.
# IN counts from "Start is there" (UNCLOAKED), OUT from another window coming to the front: "Start is gone" comes only at its end.
IN = Slide(0.0125, 0.1828, (0.095, -0.132, 0.0, 1.031))
OUT = Slide(0.046, 0.15626, (1.0, 0.062, 0.951, 1.093))


class Card(NamedTuple):
    left: int
    top: int
    right: int
    bottom: int


def measure(parts) -> Card | None:
    """The card from what is in Start's window: [(class, automation id, (l, t, r, b), hidden)], outermost only.
    The distances to the card's edge are those of Windows 11's Start, in parts of the search box's height."""
    seen = {i: r for _, i, r, off in parts if i and not off and r[2] > r[0] and r[3] > r[1]}
    root, search, user = seen.get("TopLevelRoot"), seen.get("SearchBoxToggleButton"), seen.get("UserControl")
    if not (root and search and user):
        return None
    k = (search[3] - search[1]) / 40
    left, top, right, bottom = root[0] - 1, search[1] - round(21 * k), root[2] + 1, user[3] + round(14 * k)
    for name, i, r, off in parts:
        if not i and not off and name == "NamedContainerAutomationPeer" and r[0] >= right - 2 and r[2] - r[0] > 100 * k:
            right = max(right, r[2] + 1)                    # another app's panel
    return Card(left, top, right, bottom) if bottom - top > 200 * k else None


def place(card: Card | None, work, w, k=1.0):
    """(x, y, w, h) for a panel w wide beside the card, else in the corner above the clock, or None without room.
    work: (left, top, right, bottom) of the screen without the taskbar."""
    gap, edge = round(8 * k), round(12 * k)
    if card is None:
        h = min(round(720 * k), work[3] - work[1] - 2 * edge)
        return work[2] - edge - w, work[3] - edge - h, w, h
    h = card.bottom - card.top
    if card.right + gap + w <= work[2] - gap:
        return card.right + gap, card.top, w, h
    if card.left - gap - w >= work[0] + gap:
        return card.left - gap - w, card.top, w, h
    return None


class _Automation:
    """Just enough of UI Automation, without a library for it. Used on one thread."""

    def __init__(self):
        ole = ctypes.WinDLL("ole32")
        ole.CoInitializeEx(None, 0)
        guid = lambda s: (ctypes.c_byte * 16)(*uuid.UUID(s).bytes_le)
        self.a, self.walk = V(), V()
        ole.CoCreateInstance.restype = ctypes.HRESULT
        ole.CoCreateInstance(guid("ff48dba4-60ef-4201-aa87-54103eef594e"), None, 1, guid("30cbe57d-d9d0-452a-ab13-7ac5ac4825ee"), byref(self.a))
        self._call(self.a, 14, byref(self.walk), types=(V,))              # ControlViewWalker

    @staticmethod
    def _call(p, i, *a, types=()):
        table = ctypes.cast(ctypes.cast(p, ctypes.POINTER(V))[0], ctypes.POINTER(V))
        return ctypes.WINFUNCTYPE(ctypes.HRESULT, V, *types)(table[i])(p, *a)

    def _drop(self, p):
        if p.value:
            table = ctypes.cast(ctypes.cast(p, ctypes.POINTER(V))[0], ctypes.POINTER(V))
            ctypes.WINFUNCTYPE(ctypes.c_ulong, V)(table[2])(p)

    def _word(self, e, i):
        s = V()
        self._call(e, i, byref(s), types=(V,))
        if not s.value:
            return ""
        out = ctypes.wstring_at(s.value)
        ctypes.WinDLL("oleaut32").SysFreeString(s)
        return out

    def child(self, hwnd, name):
        """The part of a window with that automation id, or None."""
        top, e = V(), V()
        self._call(self.a, 6, hwnd, byref(top), types=(wintypes.HWND, V))
        try:
            self._call(self.walk, 4, top, byref(e), types=(V, V))
            while e.value:
                if self._word(e, 29) == name:
                    return e
                nxt = V()
                self._call(self.walk, 6, e, byref(nxt), types=(V, V))
                self._drop(e)
                e = nxt
            return None
        finally:
            self._drop(top)

    def top(self, e):
        """Where its upper edge is, or None while it is not seen."""
        r = wintypes.RECT()
        self._call(e, 43, byref(r), types=(V,))
        return r.top if r.bottom > r.top else None

    def parts(self, hwnd):
        out, top, e = [], V(), V()
        self._call(self.a, 6, hwnd, byref(top), types=(wintypes.HWND, V))
        try:
            self._call(self.walk, 4, top, byref(e), types=(V, V))
            while e.value and len(out) < 40:
                r, off, nxt = wintypes.RECT(), wintypes.BOOL(), V()
                self._call(e, 43, byref(r), types=(V,))
                self._call(e, 38, byref(off), types=(V,))
                out.append((self._word(e, 30), self._word(e, 29), (r.left, r.top, r.right, r.bottom), bool(off.value)))
                self._call(self.walk, 6, e, byref(nxt), types=(V, V))
                self._drop(e)
                e = nxt
        finally:
            self._drop(e)
            self._drop(top)
        return out


class Watcher:
    """start() on a thread with a message loop: opened() and closed() come there, soon() some 20 ms before it opens (or when only the
    search does), and leaving(hwnd) when another window came to the front and Start will close. moved(when, off, out) comes on a
    thread of its own while Start slides: so many pixels from its place, on its way out or in. found(card) comes on another one,
    with None when this Start looks different and its card cannot be told."""

    def __init__(self, opened, closed, found, soon=lambda: None, leaving=lambda hwnd: None, moved=lambda when, off, out: None):
        self.opened, self.closed, self.found, self.soon, self.leaving, self.moved = opened, closed, found, soon, leaving, moved
        self.open = False
        self.late = 0.0                     # seconds since what is told just now happened, if this thread was busy meanwhile
        self._names = {}
        self._hwnd = None
        self._root = self._rest = None      # the part of Start that is followed, and where it stands still
        self.following = False              # moved() tells everything
        self._ask, self._stop = threading.Event(), False
        self._hooks = []

    def start(self):
        u = ctypes.WinDLL("user32")
        u.SetWinEventHook.restype = wintypes.HANDLE
        u.SetWinEventHook.argtypes = (wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE, EVENT, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD)
        self._fn = EVENT(self._event)
        self._hooks = [u.SetWinEventHook(a, b, None, self._fn, 0, 0, 0) for a, b in ((FRONT, FRONT), (CLOAKED, UNCLOAKED))]
        threading.Thread(target=self._read, daemon=True, name="syncpad-start-card").start()

    def stop(self):
        self._stop = True
        self._ask.set()
        for h in self._hooks:
            ctypes.WinDLL("user32").UnhookWinEvent(wintypes.HANDLE(h))
        self._hooks = []

    def _program(self, hwnd):
        u, k, pid = ctypes.windll.user32, ctypes.WinDLL("kernel32"), wintypes.DWORD()
        u.GetWindowThreadProcessId(wintypes.HWND(hwnd), byref(pid))
        if pid.value not in self._names:
            if len(self._names) > 200:
                self._names.clear()
            k.OpenProcess.restype = wintypes.HANDLE
            h, name, n = wintypes.HANDLE(k.OpenProcess(0x1000, False, pid.value)), ctypes.create_unicode_buffer(400), wintypes.DWORD(400)
            if h.value:
                k.QueryFullProcessImageNameW(h, 0, name, byref(n))
                k.CloseHandle(h)
            self._names[pid.value] = os.path.basename(name.value).lower()
        return self._names[pid.value]

    def _event(self, hook, event, hwnd, obj, child, thread, when):
        try:
            if obj or not hwnd:
                return
            behind = (ctypes.windll.kernel32.GetTickCount() - when) & 0xFFFFFFFF
            self.late = (behind - 8) / 1000 if 16 <= behind < 2000 else 0.0         # Windows counts in steps of 16 ms
            if event == FRONT:
                if self._program(hwnd) == SEARCH:
                    self.soon()
                elif self.open and self._program(hwnd) != HOST:
                    self.leaving(hwnd)
                return
            if self._program(hwnd) != HOST:
                return
            name = ctypes.create_unicode_buffer(40)
            ctypes.windll.user32.GetClassNameW(wintypes.HWND(hwnd), name, 40)
            if name.value != "Windows.UI.Core.CoreWindow":
                return
            now = event == UNCLOAKED
            if now != self.open:
                self.open = now
                if now:
                    self._hwnd = hwnd
                    self._ask.set()
                (self.opened if now else self.closed)()
        except Exception:                   # a hook must never break what called it
            pass

    def _read(self):
        """While Start is open: where it is, to follow it, and once it stands still, its card."""
        auto = None
        while not self._stop:
            self._ask.wait()
            self._ask.clear()
            if self._stop:
                return
            try:
                auto = auto or _Automation()
                self._follow(auto)
            except OSError:                 # Start was restarted, or is busy
                auto, self._root = None, None
                if self.open:
                    self.found(None)
            self.following = False

    def _follow(self, auto):
        began, looked, last = time.perf_counter(), False, None
        while self.open and not self._stop:
            if self._root is None:
                self._root = auto.child(self._hwnd, "TopLevelRoot")
            if self._root is not None:
                a = time.perf_counter()
                top = auto.top(self._root)
                b = time.perf_counter()
                if top is None:
                    if last:                # it is out of sight
                        return
                elif self._rest is not None:
                    self.following = True
                    off = max(0, top - self._rest)
                    if off != last and (off or last):
                        self.moved((a + b) / 2, off, last is not None and off > last)
                    last = off
            if not looked and time.perf_counter() - began > SETTLED:
                looked = True
                card = measure(auto.parts(self._hwnd))
                self._rest = auto.top(self._root) if self._root is not None else None
                if self.open:
                    self.found(card)
                if self._root is None:          # another Start: nothing to follow
                    return
            time.sleep(0.004 if last or not looked else 0.008)
