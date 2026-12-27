"""SyncPad's panel beside the Start menu: the phone, its notifications with answers, its newest photos, and quick actions.

It comes and goes with Start (startmenu.py). It lies above Start's window and gets its own clicks, and as it never becomes the
active window by itself, Start stays open meanwhile. Only the text field needs the keyboard: a click there makes the panel
active, as with any window, and Start closes. Then, or opened from the tray, it goes with a click elsewhere unless it is pinned.

Glass: with Windows' transparency effects on, a second window right under this one is blurred glass (glass.py). For that every pixel here
needs its own transparency, which GDI does not give: a picture is drawn once on black and once on white, and the difference tells.

Power: closed there is no picture, no hook and no timer, only a thread that sleeps in GetMessage. Open it draws when
something changed. Text and shapes are Windows' own (viewchrome.py), pictures come from Pillow.
"""
from __future__ import annotations

import ctypes
import io
import sys
import threading
import time
from ctypes import byref, wintypes

from . import startmenu

SHOW = True                         # tests: no window
QUIET = False                       # tests: a real window, far off every screen
WIDE = 300
LATER, SPARE, WARM = 1, 2, 3        # timers
AHEAD = 2.3                         # pictures of the screen until a window that was moved is seen there; filmed beside Start
WAKE, FRAME = 0x8001, 0x8002
SCREEN, SEND, CLIP, RING = "\uE8EA", "\uE898", "\uE77F", "\uEA8F"
PIN, PINNED, GEAR, BACK, CLOSE, REPLY, PHONE, BELL = "\uE718", "\uE77A", "\uE713", "\uE72B", "\uE711", "\uE724", "\uE717", "\uE7E7"
BATTERY = [chr(0xE850 + i) for i in range(11)]          # empty to full
CHARGING = [chr(0xE85B + i) for i in range(10)] + ["\uEA93"]


def ago(at, now=None):
    s = max(0, (now or time.time()) - at)
    return "now" if s < 60 else f"{int(s // 60)} min" if s < 3600 else f"{int(s // 3600)} h" if s < 86400 else f"{int(s // 86400)} d"


def _clock():
    """A function that returns with each new picture of the screen."""
    try:
        f = ctypes.WinDLL("dcomp").DCompositionWaitForCompositorClock         # Windows 11
        f.argtypes, f.restype = (wintypes.UINT, ctypes.c_void_p, wintypes.DWORD), wintypes.DWORD
        return lambda: f(0, None, 50)
    except (OSError, AttributeError):
        flush = ctypes.windll.dwmapi.DwmFlush
        return lambda: flush() and time.sleep(0.008)


def glass_wanted() -> bool:
    """Windows 11 with "Transparency effects" on."""
    import winreg
    if sys.getwindowsversion().build < 22000:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return winreg.QueryValueEx(k, "EnableTransparency")[0] == 1
    except OSError:
        return False


def tint(dark, behind):
    """(grey, how much of it from 0 to 1) over the blur, for how bright it is behind on average (0 black to 255 white). As thin
    as on a Start menu of clear glass, and stronger only where the words could not be read otherwise."""
    if dark:
        return 50, max(0.145, (behind - 110) / (behind - 50) if behind > 110 else 0)
    return 243, max(0.45, (190 - behind) / (243 - behind) if behind < 190 else 0)


class Facts(dict):
    """What the panel shows about the phone: name, live, way, battery, charging, able, known, on, photos, ringing, calls to notes.Phone."""
    __getattr__ = dict.get


class Panel:
    """facts() -> Facts, do(what, *args) and dark() may be called on the panel's thread; do() must not block."""

    def __init__(self, facts, do, dark, place=None, kept=None, keep=lambda card: None, animated=None, glass=None):
        self.facts, self.do, self.dark, self.animated, self.keep = facts, do, dark, animated, keep
        self.place = place or startmenu.place
        self.glass = glass or glass_wanted
        self.behind, self.dress = 0, None       # how bright it is behind; what the window's glass was set to
        self.card = startmenu.Card(*kept) if kept else None
        self.hwnd = self.edit = None
        self.under_it = self.sheet = None       # the window with the glass, and the glass
        self.on = True                          # comes with Start
        self.shown = self.under = self.pinned = self.typing = False     # under: Start is open and covers it
        self._tries = 0
        self.at = (0, 0, 0, 0)
        self.floor, self.down_by = 0, 0.0       # the taskbar's edge, and how far down the panel is now
        self.way, self.began = (startmenu.OUT, 0.0, 0), 0.0
        self.seen = self.due = self.drawn = self.parked = False
        self.told = False                       # Start's own position has set the clock
        self.part = 0.0                         # how much of the way is done: never back, also when the clock is set
        self.pacing = None                      # stands for the thread that keeps time
        self.cut = 0                            # how much of the panel is drawn, from its top
        self.beat = 0.007                       # seconds from one picture of the screen to the next
        self.spots, self.hot, self.down = [], None, None
        self.open_note, self.asked, self.scroll, self.high = "", False, 0, 0
        self.view = None                        # the part that scrolls: (top, bottom)
        self.frame = self.look = None
        self._pics, self._timers, self._todo = {}, set(), []
        self._lock, self._shut, self._old = threading.Lock(), False, None
        self.frames, self._stale = 0, False
        if SHOW:
            self.thread = threading.Thread(target=self._run, daemon=True, name="syncpad-start-panel")
            self.thread.start()

    # ================================================================ from any thread
    def call(self, fn):
        with self._lock:
            self._todo.append(fn)
            h = self.hwnd
        if h:
            from .viewchrome import u32
            u32.PostMessageW(h, WAKE, 0, 0)

    def changed(self):
        """Something it shows is different. Costs nothing while it is closed."""
        if self.shown and not self._stale:          # one picture for all that came meanwhile
            self._stale = True
            self.call(self._fresh)

    def _fresh(self):
        self._stale = False
        if self.shown:
            self.paint()

    def enable(self, on):
        def go():
            self.on = on
            if not on:
                self.hide()
        self.call(go)

    def toggle(self):
        """From the tray: by itself, in the corner or where Start would have it."""
        self.call(lambda: self.hide() if self.shown and not self.under else self.show(False))

    def close(self):
        self._shut = True
        self.call(lambda: self.u.DestroyWindow(self.hwnd))

    # ================================================================ its thread
    def _run(self):
        from . import viewchrome as vc
        self.vc, self.u = vc, vc.u32
        u = self.u
        try:
            u.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
        except AttributeError:
            pass
        for name, args in (("SaveDC", (wintypes.HDC,)), ("RestoreDC", (wintypes.HDC, ctypes.c_int)), ("IntersectClipRect", (wintypes.HDC, *(ctypes.c_int,) * 4)),
                           ("SetBkColor", (wintypes.HDC, wintypes.COLORREF)), ("PatBlt", (wintypes.HDC, *(ctypes.c_int,) * 4, wintypes.DWORD))):
            getattr(vc.g32, name).argtypes = args
        self._edit_fn = vc.WNDPROC(self._on_edit)
        vc.register("SyncPadStartPanel", _proc, 0x20000)
        vc.register("SyncPadGlass", _proc)
        from .glass import STYLE
        self.under_it = u.CreateWindowExW(STYLE, "SyncPadGlass", None, 0x80000000, 0, 0, 10, 10, None, None, None, None)
        # Topmost, no taskbar, faded as a whole. Not WS_EX_NOACTIVATE: Windows would then never give it the keyboard while
        # Start is open. It says no click by click instead (WM_MOUSEACTIVATE).
        hwnd = u.CreateWindowExW(0x8 | 0x80 | 0x80000, "SyncPadStartPanel", "SyncPad", 0x80000000 | 0x02000000, 0, 0, 10, 10, self.under_it, None, None, None)     # always right above it
        if not hwnd:
            return
        _windows[hwnd] = self
        try:                                                    # round corners and their shadow, as Start has them
            for h in (hwnd, self.under_it):
                ctypes.windll.dwmapi.DwmSetWindowAttribute(wintypes.HWND(h), 33, byref(ctypes.c_int(2)), 4)
        except OSError:
            pass
        u.SetLayeredWindowAttributes(hwnd, 0, 255, 2)
        ctypes.windll.shell32.DragAcceptFiles(wintypes.HWND(hwnd), True)
        self.watch = startmenu.Watcher(self._start_open, self._start_closed, lambda card: self.call(lambda: self._found(card)), self._start_soon, self._start_leaves,
                                       lambda *a: self.call(lambda: self._start_moved(*a)))
        if not QUIET:
            self.watch.start()
        with self._lock:
            self.hwnd = hwnd
        u.PostMessageW(hwnd, WAKE, 0, 0)
        if not QUIET:
            self._timer(WARM, 2500)
        msg = wintypes.MSG()
        while u.GetMessageW(byref(msg), None, 0, 0) > 0:
            if msg.message == 0x100 and msg.wParam == 0x1B:     # Esc, also from the text field
                self.back()
                continue
            u.TranslateMessage(byref(msg))
            u.DispatchMessageW(byref(msg))
        self.watch.stop()

    # ================================================================ Start
    def _start_open(self):
        if self.card is None and not QUIET:         # the very first time: not before it is known where, so that it never jumps
            return
        if self.card and self._elsewhere():         # Start opens on another screen this time: _found() says where
            return
        if self.on and not (self.shown and not self.under and (self.pinned or self.typing)):
            self.show(True)

    def _elsewhere(self):
        at = getattr(self.watch, "_hwnd", None)
        if not at or QUIET:
            return False
        self.u.MonitorFromRect.restype = self.u.MonitorFromWindow.restype = wintypes.HANDLE
        return self.u.MonitorFromWindow(wintypes.HWND(at), 2) != self.u.MonitorFromRect(byref(wintypes.RECT(*self.card)), 2)

    def _start_closed(self):
        self.under = False
        if self.shown and not self.pinned and not self.typing:
            self.hide()

    def _found(self, card):
        if card and card != self.card:
            self.card = card
            self.keep(card)
            if self.shown and self.under:
                if self._put():
                    self.paint()
                    self._seat()
                else:
                    self.hide()                 # no room beside it any more
                    return
        if self.on and not self.shown and self.watch.open:
            self.show(True)                         # without a card in the corner above the clock

    # ================================================================ coming and going
    def _dpi(self):
        return self.u.GetDpiForWindow(self.hwnd) or 96

    def _work(self):
        """The screen Start is on, without the taskbar."""
        if self.card:
            info = (wintypes.DWORD * 10)(40)
            self.u.MonitorFromRect.restype = wintypes.HANDLE
            m = self.u.MonitorFromRect(byref(wintypes.RECT(*self.card)), 2)
            if m and self.u.GetMonitorInfoW(m, byref(info)):
                return tuple(ctypes.c_long(v).value for v in info[5:9])
        r = wintypes.RECT()
        self.u.SystemParametersInfoW(0x30, 0, byref(r), 0)
        return r.left, r.top, r.right, r.bottom

    def _put(self):
        """Works out where it belongs."""
        k = self._dpi() / 96
        work = self._work()
        at = self.place(self.card, work, round(WIDE * k), k)
        if at is None and not self.under:           # from the tray: in the corner then
            at = self.place(None, work, round(WIDE * k), k)
        if at is None:
            return False
        if QUIET:
            at = (at[0] - 20000, *at[1:])
        # Start's window ends 18 pixels (at 125 %) below its card, also where the taskbar hides itself and the screen goes on.
        self.at, self.floor = at, (at[1] + at[3] + round(14.4 * k) if self.card else work[3])
        return True

    def _seat(self):
        """Puts both windows there, as far down as the movement is. What is below the taskbar's edge is not seen, as with Start."""
        x, y, w, h = self.at
        y += round(self.down_by)
        high = min(h, self.floor - y)
        if high < 1:
            return
        flags = 0x10 | (0 if self.seen else 0x40)               # not active; seen from here on
        if self.dress and self.sheet:
            # Glass only moves, as another size for each picture makes Windows slow: its lower part is made transparent.
            was, self.cut = self.cut, high
            if was != high:
                self.sheet.cut(high)
                self.u.InvalidateRect(self.hwnd, byref(wintypes.RECT(0, max(0, min(was, high)), w, max(was, high))), False)
            self.u.SetWindowPos(self.under_it, self.hwnd, x, y, w, h, flags)
            self.u.SetWindowPos(self.hwnd, -1, x, y, w, h, flags)
            self.u.UpdateWindow(self.hwnd)
        else:
            self.cut = h
            self.u.SetWindowPos(self.hwnd, -1, x, y, w, high, flags)
        self.seen, self.parked = True, False

    def show(self, under):
        f = self.facts()
        if under and not f.name:                    # no phone is paired: there is nothing to show
            return
        self.under = under
        self.open_note, self.scroll = "", 0
        if not self.shown and not self.drawn and not self._prepare():
            self.under = False
            return
        if self.shown:
            self._put()
            self.paint()
        else:
            self.shown = True
            self.do("opened")
        self.drawn = False
        self._slide(startmenu.IN, self.watch.late if under else startmenu.IN.after)
        if not under:                               # so that it hears of a click elsewhere
            self._front()

    def _prepare(self):
        """Everything that takes a moment, before it is seen."""
        if not self._put():
            return False
        if not self.seen:
            self.behind = self._brightness()
        self.paint()
        return True

    def _warm(self):
        """The first time, fonts and glass take longer than Start needs to open. So they are made when SyncPad starts."""
        if self.on and self.card and not self.shown and not self.seen and self.facts().name and self._put():
            self.paint()
            self._drop()

    def _start_soon(self):
        """Start is about to open. Or only the search: then this was for nothing, and is dropped again."""
        if self.watch.open:
            if not self.shown:                      # it did not close after all
                self._start_open()
        elif self.on and self.card and not self.shown and self.facts().name:
            self.open_note, self.scroll = "", 0
            self.drawn = self._prepare()
            if self.drawn and not self.seen:
                self._park(True)
            self._timer(SPARE, 1500)

    def _park(self, on):
        """Shown, but far below the screen: Windows takes two pictures longer to show a window than to move one."""
        self.parked = on
        x, y, w, h = self.at
        for one in (self.under_it, self.hwnd) if self.dress else (self.hwnd,):
            self.u.SetWindowPos(one, None, x, y + 20000, w, h, 0x4 | 0x10 | (0x40 if on else 0x80))

    def _start_moved(self, when, off, out):
        """Start is there now. That sets the clock of our own way, which only fills in between what is told."""
        far = self.floor - self.at[1]
        if not self.under or not 0 < off < far or QUIET and not far:
            return
        if out and self.shown and not self.pinned and not self.typing:
            self.hide(0)
        how = self.way[0]
        if self.pacing is None or (how is startmenu.OUT) != out or self.way[1] not in (0.0, float(far)):
            return                                  # it turned round half way: its own way then
        began = when - how.when(off / far if out else 1 - off / far)
        self.began = began if not self.told else self.began + (began - self.began) * 0.35
        self.told = True

    def _start_leaves(self, hwnd):
        """Only where Start cannot be followed: how long it hesitates then depends on what closes it."""
        if self.watch.following:
            return
        if hwnd != self.hwnd and self.under and self.shown and not self.pinned and not self.typing:
            self.hide(self.watch.late)

    def hide(self, early=startmenu.OUT.after):
        """early: seconds of Start's own hesitation that are left out."""
        if self.shown:
            self.shown = self.typing = False
            self._field(None)
            self._slide(startmenu.OUT, early)

    def back(self):
        """Esc: out of a conversation, then away."""
        if self.open_note:
            self._enter("")
            self.paint()
        else:
            self.pinned = False
            self.hide()

    # ---- moving, a picture for each picture of the screen
    def _slide(self, how, early=0.0):
        """From wherever it is: it can turn round at any moment."""
        far = self.floor - self.at[1]
        if not self.seen:
            self.down_by = float(far)
        self.way, self.told, self.part = (how, self.down_by, far), False, 0.0
        if self.animated() if self.animated else self.vc.animations():
            self.began = time.perf_counter() - early
            self._glide()
            if not self.pacing:
                self.pacing = object()
                threading.Thread(target=self._pace, args=(self.pacing,), daemon=True, name="syncpad-panel-pace").start()
        else:
            self.began = -1e9
            self._glide()

    def _pace(self, mine):
        """Says when the screen has shown a picture and the next one is due, for as long as something moves."""
        wait = _clock()
        wait()
        last = time.perf_counter()
        while self.pacing is mine and self.hwnd:
            wait()
            now = time.perf_counter()
            self.beat, last = min(0.017, max(0.004, now - last)), now
            if not self.due:
                self.due = True
                self.u.PostMessageW(self.hwnd, FRAME, 0, 0)

    def _glide(self):
        self.due = False
        how, start, far = self.way
        if self.down_by == (0.0 if how is startmenu.IN else far) and not self.pacing and self.seen == (how is startmenu.IN):
            return
        p = how.at(time.perf_counter() - self.began + self.beat * AHEAD)    # where Start is when this picture is seen
        p = self.part = max(p, self.part)
        self.down_by = start * (1 - p) if how is startmenu.IN else start + (far - start) * p
        self._seat()
        if p < 1:
            return
        self.pacing = None
        if how is startmenu.OUT:
            self.u.ShowWindow(self.hwnd, 0)
            self.u.ShowWindow(self.under_it, 0)
            self.seen = False
            self._drop()

    def _drop(self, all=False):
        """Closed: nothing is kept that a new opening does not need at once. The fonts are, so that it is there in time."""
        for d in self._pics.values():
            d.close()
        self._pics.clear()
        if self.frame:
            self.frame.close()
        if self.look and all:
            self.look.close()
            self.look = None
        self.frame, self.drawn = None, False
        self.spots, self.hot, self.down, self.asked = [], None, None, False

    def _timer(self, n, ms):
        if ms is not None:
            self._timers.add(n)
            self.u.SetTimer(self.hwnd, n, ms, None)
        elif n in self._timers:
            self._timers.discard(n)
            self.u.KillTimer(self.hwnd, n)

    # ================================================================ the mouse
    def _spot(self, x, y):
        for (l, t, r, b), what in reversed(self.spots):
            if l <= x < r and t <= y < b:
                return what
        return None

    def move(self, x, y):
        hot = self._spot(x, y)
        if hot != self.hot:
            self.hot = hot
            self.paint()

    def press(self, x, y):
        self.down = self._spot(x, y)
        if self.down == ("write",):                 # at once: Start is closing already
            self.down = None
            return self._write()
        if self.down is not None:
            self.paint()

    def release(self, x, y):
        was, self.down = self.down, None
        if was is not None and was == self._spot(x, y):
            self.click(*was)
        if self.shown:
            self.paint()

    def wheel(self, turn):
        turn = -turn if self.open_note else turn                # a conversation starts at its end
        if self.view:
            most = max(0, self.high - (self.view[1] - self.view[0]))
            new = min(most, max(0, self.scroll - round(turn * 0.6 * self._dpi() / 96)))
            if new != self.scroll:
                self.scroll = new
                self.paint()

    def click(self, what, *a):
        if what == "pin":
            self.pinned = not self.pinned
        elif what == "note":
            self._enter(a[0])
        elif what == "back":
            self._enter("")
        elif what == "submit":
            self._submit()
        elif what == "ask":
            self.asked = True
            self.do("ask")
        elif what == "dismiss":
            if self.open_note == a[0]:
                self._enter("")
            self.do("dismiss", a[0])
        else:
            self.do(what, *a)
            if what in ("screen", "send", "page", "clips"):          # it goes on in SyncPad's window
                self.pinned = False
                self.hide()

    # ================================================================ an answer
    def _enter(self, key):
        self._field(None)
        self.open_note, self.scroll, self.typing = key, 0, False

    def _write(self):
        """The click made it active. No field without the keyboard: what is typed would go somewhere else."""
        self.typing, self._tries = True, 15
        self._take()

    def _take(self):
        self._timer(LATER, None)
        if not self.shown or not self.typing:
            return
        if not self._front():
            self._tries -= 1
            if self._tries > 0:                                 # Start is still closing
                return self._timer(LATER, 20)
            self.typing = False
            return
        self.paint()
        if self.edit:
            self.u.SetFocus(self.edit)

    def _front(self) -> bool:
        u = self.u
        if QUIET or u.GetForegroundWindow() == self.hwnd:
            return True
        u.SetForegroundWindow(self.hwnd)
        return u.GetForegroundWindow() == self.hwnd

    def _field(self, rect):
        """The text field where the picture has room for it, or none."""
        if rect is None:
            if self.edit:
                e, self.edit = self.edit, None
                self.u.DestroyWindow(e)
            return
        if not self.edit:
            # Layered, so that Windows keeps it opaque on glass.
            self.edit = self.u.CreateWindowExW(0x80000, "EDIT", "", 0x50000000 | 0x80, *rect, self.hwnd, 1, None, None)
            self.u.SetLayeredWindowAttributes(self.edit, 0, 255, 2)
            self._old = self.u.SetWindowLongPtrW(self.edit, -4, ctypes.cast(self._edit_fn, ctypes.c_void_p).value)
            self.u.SendMessageW(self.edit, 0x30, self.look.f.body, 0)
            self.u.SendMessageW(self.edit, 0xC5, 1900, 0)
        self.u.SetWindowPos(self.edit, None, *rect, 0x4 | 0x10)

    def _submit(self):
        if not self.edit:
            return
        n = self.u.GetWindowTextLengthW(self.edit)
        b = ctypes.create_unicode_buffer(n + 1)
        self.u.GetWindowTextW(self.edit, b, n + 1)
        if b.value.strip():
            self.do("reply", self.open_note, b.value)
            self.u.SetWindowTextW(self.edit, "")

    def _on_edit(self, hwnd, msg, wp, lp):
        if msg == 0x102 and wp == 13:                           # Enter sends, without the beep
            self.call(self._submit)
            return 0
        if msg == 0x102 and wp == 27:
            return 0
        return self.u.CallWindowProcW(self._old, hwnd, msg, wp, lp)

    # ================================================================ messages
    def message(self, hwnd, msg, wp, lp):
        if msg == WAKE:
            with self._lock:
                todo, self._todo = self._todo, []
            for fn in todo:
                try:
                    fn()
                except Exception:                               # the next one is not to blame
                    if QUIET:
                        raise
            return 0
        if msg == FRAME:
            self._glide()
            return 0
        if msg == 0x113:
            if wp == LATER:
                self._take()
            elif wp == WARM:
                self._timer(WARM, None)
                self._warm()
            elif wp == SPARE:
                self._timer(SPARE, None)
                if not self.shown and not self.seen:
                    self._park(False)
                    self._drop()
            return 0
        if msg == 0xF:
            ps = self.vc.PAINTSTRUCT()
            dc = self.u.BeginPaint(hwnd, byref(ps))
            if self.frame:
                self.frame.to(dc)
                if self.cut < self.frame.h:
                    self.vc.g32.PatBlt(dc, 0, self.cut, self.frame.w, self.frame.h - self.cut, 0x42)      # nothing, so the glass's own end
            self.u.EndPaint(hwnd, byref(ps))
            return 0
        if msg == 0x14:
            return 1
        if msg in (0x200, 0x201, 0x202):
            x, y = ctypes.c_short(lp & 0xFFFF).value, ctypes.c_short(lp >> 16 & 0xFFFF).value
            if msg == 0x200:
                self.u.TrackMouseEvent(byref(self.vc.TRACK(ctypes.sizeof(self.vc.TRACK), 2, hwnd, 0)))
                self.move(x, y)
            elif msg == 0x201:
                self.u.SetCapture(hwnd)
                self.press(x, y)
            else:
                self.u.ReleaseCapture()
                self.release(x, y)
            return 0
        if msg == 0x2A3:
            self.move(-1, -1)
            return 0
        if msg == 0x20A:
            self.wheel(ctypes.c_short(wp >> 16 & 0xFFFF).value)
            return 0
        if msg == 0x21:                                         # a click takes the keyboard from Start only for the text field
            p = wintypes.POINT()
            self.u.GetCursorPos(byref(p))
            on = not self.under or self._spot(p.x - self.at[0], p.y - self.at[1]) == ("write",)
            if on:
                self.typing = self.typing or self.under         # Start closes in a moment, and the panel stays
            return 1 if on else 3
        if msg == 0x6 and not wp & 0xFFFF and self.shown and not self.under and not self.pinned:        # something else was clicked
            self.typing = False
            self.call(self.hide)
            return 0
        if msg == 0x133:                                        # the text field's colours
            t = self.look.t
            self.vc.g32.SetTextColor(wp, self.vc.ref(t.ink))
            self.vc.g32.SetBkColor(wp, self.vc.ref(t.card))
            return self.look.field
        if msg == 0x233:                                        # files were dropped
            sh = ctypes.windll.shell32
            n = sh.DragQueryFileW(ctypes.c_void_p(wp), 0xFFFFFFFF, None, 0)
            paths = []
            for i in range(min(n, 200)):
                b = ctypes.create_unicode_buffer(32768)
                sh.DragQueryFileW(ctypes.c_void_p(wp), i, b, 32768)
                paths.append(b.value)
            sh.DragFinish(ctypes.c_void_p(wp))
            self.do("drop", paths)
            return 0
        if msg in (0x7E, 0x2E0, 0x1A, 0x31A) and self.shown:    # screen, scale, taskbar or theme changed
            if msg != 0x1A or wp in (0, 0x2F):
                if self._put():
                    self.paint()
                    self._seat()
            return 0
        if msg == 0x10:                                         # Alt+F4: away, not gone for good
            self.pinned = False
            self.hide()
            return 0
        if msg == 0x2:
            self.pacing = None
            self._drop(True)
            with self._lock:
                self.hwnd = None
            _windows.pop(hwnd, None)
            self.u.DestroyWindow(self.under_it)
            self.u.PostQuitMessage(0)
            return 0
        return None

    # ================================================================ the picture
    def paint(self):
        if not self.hwnd or not self.at[2]:
            return
        dark, glass, dpi, (_, _, w, h) = bool(self.dark()), bool(self.glass()), self._dpi(), self.at
        if self.look is None or (self.look.dark, self.look.glass, self.look.dpi) != (dark, glass, dpi):
            if self.look:
                self._drop(True)
            self.look = Look(self.vc, dark, dpi, glass)
        self._dress(dark, glass)
        if glass and self.dress is None:            # it became solid just now, and is drawn
            return
        if self.frame is None or (self.frame.w, self.frame.h) != (w, h):
            if self.frame:
                self.frame.close()
            self.frame = self.vc.Dib(w, h)
        facts = self.facts()
        self.spots = []
        Page(self, self.frame.dc, w, h, facts).draw(0 if glass else None)
        if glass:
            white = self.vc.Dib(w, h)
            self.spots = []
            Page(self, white.dc, w, h, facts).draw(0xFFFFFF)
            _see_through(self.frame, white)
            white.close()
        self.frames += 1
        self.u.InvalidateRect(self.hwnd, None, False)

    def _brightness(self):
        """How bright it is behind the panel on average, before it is there. Looked at once, as a few grey values, and not kept."""
        if QUIET or not self.glass():
            return 0
        n, dc = 4, self.u.GetDC(None)
        d = self.vc.Dib(n, 2 * n)
        try:
            self.vc.g32.SetStretchBltMode(d.dc, 4)
            self.vc.g32.StretchBlt(d.dc, 0, 0, n, 2 * n, dc, *self.at, self.vc.COPY)
            b = d.bytes()
            return sum((b[i] * 29 + b[i + 1] * 150 + b[i + 2] * 77) >> 8 for i in range(0, len(b), 4)) // (len(b) // 4)
        finally:
            d.close()
            self.u.ReleaseDC(None, dc)

    def _dress(self, dark, glass):
        """The glass under the panel, in the shade that suits. Where Windows cannot, the panel is solid from then on."""
        want = (dark, *tint(dark, self.behind)) if glass else None
        if want == self.dress:
            return
        self.dress = want
        if glass:
            try:
                from .glass import Glass
                self.sheet = self.sheet or Glass(self.under_it)
                self.sheet.colour(*want[1:])
            except (OSError, AttributeError):
                self.sheet, self.dress, self.glass = None, None, lambda: False
                return self.paint()
        edge = -1 if glass else 0                               # every pixel's own transparency counts
        d = ctypes.windll.dwmapi
        d.DwmExtendFrameIntoClientArea(wintypes.HWND(self.hwnd), byref((ctypes.c_int * 4)(edge, edge, edge, edge)))
        for h in (self.hwnd, self.under_it):
            d.DwmSetWindowAttribute(wintypes.HWND(h), 34, byref(wintypes.DWORD(0xFFFFFFFE if glass else 0xFFFFFFFF)), 4)      # no line around it
        self.u.ShowWindow(self.under_it, 8 if glass and self.seen else 0)

    def picture(self, key, raw, size, r):
        """A square picture with round corners, for viewchrome.blend, or None if it cannot be read."""
        key = (*key, size)
        if key not in self._pics:
            from PIL import Image, ImageChops, ImageDraw, ImageOps
            try:
                im = Image.open(io.BytesIO(raw), formats=("PNG", "JPEG"))
                if max(im.size) > 1024:             # a few kilobytes can unpack to a gigabyte
                    return None
                im = ImageOps.fit(im.convert("RGBA"), (size, size), Image.Resampling.LANCZOS)
            except Exception:
                return None
            mask = Image.new("L", (size * 4, size * 4), 0)
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, size * 4 - 1, size * 4 - 1), r * 4, fill=255)
            a = ImageChops.multiply(im.getchannel("A"), mask.resize((size, size), Image.Resampling.BOX))
            b, g, rd = (ImageChops.multiply(im.getchannel(c), a) for c in "BGR")
            d = self.vc.Dib(size, size)
            data = Image.merge("RGBA", (b, g, rd, a)).tobytes()
            ctypes.memmove(d.bits, data, len(data))
            self._pics[key] = d
        return self._pics[key]


def _see_through(black, white):
    """black becomes premultiplied BGRA: where the same picture on white is brighter, what is behind shows."""
    from PIL import Image, ImageChops
    size = (black.w, black.h)
    on = Image.frombuffer("RGBA", size, black.bytes(), "raw", "RGBA", 0, 1).split()
    other = Image.frombuffer("RGBA", size, white.bytes(), "raw", "RGBA", 0, 1).getchannel(1)
    raw = Image.merge("RGBA", (*on[:3], ImageChops.invert(ImageChops.subtract(other, on[1])))).tobytes()
    ctypes.memmove(black.bits, raw, len(raw))


class Look:
    """Colours and fonts for one theme and scale."""

    def __init__(self, vc, dark, dpi, glass=False):
        self.vc, self.dark, self.dpi, self.k, self.glass = vc, dark, dpi, dpi / 96, glass
        smooth = 4 if glass else 5              # coloured edges need a known background
        self.t, self.f = vc.Theme(dark), vc.Fonts(dpi, smooth)
        if glass:                               # neutral, as Start is; card is only for the text field
            self.t.ink, self.t.dim, self.t.card = (0xF5F5F3, 0xCBCAC5, 0x2B2B2A) if dark else (0x111110, 0x4B4B47, 0xFFFFFF)
        new = sys.getwindowsversion().build >= 22000
        face, icons = ("Segoe UI Variable Text", "Segoe Fluent Icons") if new else ("Segoe UI", "Segoe MDL2 Assets")
        mk = lambda px, weight, name: vc.g32.CreateFontW(-round(px * self.k), 0, 0, 0, weight, 0, 0, 0, 1, 0, 0, smooth, 0, name)
        self.name, self.cap, self.capb, self.big, self.mid = mk(20, 700, "Segoe UI Variable Display" if new else "Segoe UI"), mk(11.5, 400, face), mk(11.5, 600, face), mk(18, 400, icons), mk(14, 400, icons)
        self.field = vc.g32.CreateSolidBrush(vc.ref(self.t.card))
        self._heights = {}

    def lines(self, font, text, width):
        """The height of wrapped text. Windows takes longer to measure it than to draw it, and the same words come with every picture."""
        key = font, text, width
        if key not in self._heights:
            if len(self._heights) > 800:
                self._heights.clear()
            self._heights[key] = self.f.lines(font, text, width)
        return self._heights[key]

    def close(self):
        self.f.close()
        for x in (self.name, self.cap, self.capb, self.big, self.mid, self.field):
            self.vc.g32.DeleteObject(x)


class Page:
    """Draws one state of the panel and notes what can be clicked."""

    def __init__(self, panel, dc, w, h, facts):
        self.p, self.dc, self.w, self.h, self.x = panel, dc, w, h, facts
        self.l, self.vc = panel.look, panel.vc
        self.t, self.k = self.l.t, self.l.k
        self.clip = None

    def px(self, n):
        return round(n * self.k)

    # ---- pieces
    def text(self, font, s, x, y, w, h, rgb=None, align=0):
        self.vc.text(self.dc, font, s, x, y, w, h, self.t.ink if rgb is None else rgb, align)

    def words(self, font, s, x, y, w, lines, rgb):
        """Wrapped, at most so many lines, the last with an ellipsis. Returns its height."""
        one = self.l.lines(font, "Ag", w)
        h = min(self.l.lines(font, s, w), one * lines)
        g, u = self.vc.g32, self.vc.u32
        old = g.SelectObject(self.dc, font)
        g.SetBkMode(self.dc, 1)
        g.SetTextColor(self.dc, self.vc.ref(rgb))
        u.DrawTextW(self.dc, s, -1, byref(wintypes.RECT(int(x), int(y), int(x + w), int(y + h))), 0x10 | 0x800 | 0x8000 | 0x2000)
        g.SelectObject(self.dc, old)
        return h

    def spot(self, x, y, w, h, *what):
        t, b = y, y + h
        if self.clip:
            t, b = max(t, self.clip[0]), min(b, self.clip[1])
        if b > t:
            self.p.spots.append(((x, t, x + w, b), what))
        return self.p.hot == what, self.p.down == what

    def box(self, x, y, w, h, r, rgb, alpha=255):
        with self.vc.Shapes(self.dc) as s:
            s.round(x, y, w, h, r, rgb, alpha)

    def surface(self, x, y, w, h, r, base="card", lift=0.0):
        """Something to lie on, lift lighter under the pointer. On glass a breath of light, so that the glass goes on in it."""
        if self.l.glass:
            much = {"bg": 0.0, "card": 0.07 if self.l.dark else 0.42, "line": 0.13 if self.l.dark else 0.6}[base]
            self.box(x, y, w, h, r, 0xFFFFFF if self.l.dark or base != "bg" else self.t.ink, round(255 * min(1, much + lift)))
        else:
            self.box(x, y, w, h, r, self.vc._mix(getattr(self.t, base), self.t.ink, lift))

    def show(self, pic, x, y):
        self.vc.blend(self.dc, x, y, pic.w, pic.h, pic.dc, 255)

    def pill(self, label, x, y, w, h, *what, main=False):
        hot, down = self.spot(x, y, w, h, *what)
        t = self.t
        lift = 0.16 if down else 0.08 if hot else 0
        if main:
            self.box(x, y, w, h, h / 2, self.vc._mix(t.acc, t.accink, lift))
        else:
            self.surface(x, y, w, h, h / 2, "line", lift)
        self.text(self.l.capb, label, x, y, w, h, t.accink if main else t.ink, 1)

    def round_button(self, glyph, x, y, d, *what, lit=False):
        hot, down = self.spot(x, y, d, d, *what)
        if lit:
            self.box(x, y, d, d, d / 2, self.t.acc)
        elif hot or down:
            self.surface(x, y, d, d, d / 2, "bg", 0.16 if down else 0.1)
        self.text(self.l.mid, glyph, x, y, d, d, self.t.accink if lit else self.t.dim, 1)

    # ---- the whole
    def draw(self, back=None):
        """back: the colour under it, when that will be made transparent."""
        px, t = self.px, self.t
        self.vc.fill(self.dc, 0, 0, self.w, self.h, t.bg if back is None else back)
        n = next((n for n in self.x.notes or () if n.key == self.p.open_note), None)
        if self.p.open_note and n is None:              # it is gone on the phone
            self.p._enter("")
        if n is not None:
            return self.conversation(n)
        y = self.head(px(16))
        y = self.quick(y + px(14))
        if self.x.live and self.x.photos and self.x.shots:
            y = self.photos(y + px(16))
        self.list(y + px(16))

    def head(self, y):
        px, t, x, m = self.px, self.t, self.x, self.px(16)
        pw, ph = px(30), px(54)
        with self.vc.Shapes(self.dc) as s:              # a phone: lime when it is there
            s.round(m, y, pw, ph, px(7), t.acc if x.live else t.line)
            s.round(m + px(2), y + px(2), pw - px(4), ph - px(4), px(5.5), 0x0C0C0A)
            s.round(m + pw / 2 - px(4), y + px(5), px(8), px(2), px(1), 0x45413A)
            if x.live:
                s.round(m + pw / 2 - px(4), y + ph / 2 - px(4), px(8), px(8), px(4), t.acc)
        left, right = m + pw + px(12), self.w - m
        b = px(28)
        self.round_button(GEAR, right - b + px(6), y - px(4), b, "page", "settings")
        self.round_button(PINNED if self.p.pinned else PIN, right - 2 * b + px(4), y - px(4), b, "pin", lit=self.p.pinned)
        self.text(self.l.name, x.name or "SyncPad", left, y - px(2), right - left - 2 * b, px(28))
        way = " · ".join(v for v in (x.way, f"{x.rtt} ms" if x.rtt else "") if v)
        self.text(self.l.cap, way if x.live else "Looking for it" if x.name else "No phone yet", left, y + px(26), px(130), px(16), t.dim)
        if x.battery is not None and x.live:
            i = min(10, max(0, round(x.battery / 10)))
            low = x.battery <= 15 and not x.charging
            word = f"{x.battery}%"
            tw = self.l.f.width(self.l.capb, word)
            ink = (t.warn if t.dark else 0xB3261E) if low else t.ink
            self.text(self.l.big, (CHARGING if x.charging else BATTERY)[i], left - px(1), y + px(42), px(24), px(16), ink)
            self.text(self.l.capb, word, left + px(28), y + px(42), tw + px(4), px(16), ink)
        return y + px(60)

    def quick(self, y):
        px, t, m, gap, x = self.px, self.t, self.px(16), self.px(8), self.x
        w, h = (self.w - 2 * m - 3 * gap) // 4, px(62)
        tiles = [("Screen", SCREEN, "screen"), ("Send files", SEND, "send"), ("Clipboard", CLIP, "clips"), ("Stop" if x.ringing else "Ring", RING, "ring")]
        for i, (label, glyph, what) in enumerate(tiles):
            can = x.live and (what != "ring" or x.able)
            left = m + i * (w + gap)
            hot, down = self.spot(left, y, w, h, what) if can else (False, False)
            lit = what == "ring" and x.ringing
            ink = t.accink if lit else t.ink if can else t.dim
            lift = 0.14 if down else 0.08 if hot else 0
            if lit:
                self.box(left, y, w, h, px(14), self.vc._mix(t.acc, t.accink, lift))
            else:
                self.surface(left, y, w, h, px(14), "card", lift)
            self.text(self.l.big, glyph, left, y + px(10), w, px(22), ink, 1)
            self.text(self.l.cap, label, left, y + px(37), w, px(16), ink if lit else t.dim if not can else t.ink, 1)
        return y + h

    def title(self, words, y, more="", *what):
        px, m = self.px, self.px(16)
        self.text(self.l.capb, words, m, y, px(180), px(18), self.t.dim)
        if more:
            w = self.l.f.width(self.l.capb, more) + px(16)
            hot, _ = self.spot(self.w - m - w + px(8), y - px(3), w, px(24), *what)
            self.text(self.l.capb, more, self.w - m - w + px(8), y, w, px(18), self.t.ink if hot else self.t.dim, 1)
        return y + px(24)

    def photos(self, y):
        px, m, gap = self.px, self.px(16), self.px(8)
        y = self.title("Newest photos", y)
        d = (self.w - 2 * m - 3 * gap) // 4
        for i, s in enumerate(self.x.shots[:4]):
            left = m + i * (d + gap)
            hot, _ = self.spot(left, y, d, d, "photo", s["id"])
            raw = self.x.small.get(s["id"])
            pic = self.p.picture(("photo", s["id"]), raw, d, px(12)) if raw else None
            if pic:
                self.show(pic, left, y)
            else:
                self.surface(left, y, d, d, px(12))
            if hot:
                with self.vc.Shapes(self.dc) as sh:
                    sh.ring(left, y, d, d, px(12), self.t.acc, max(2, 2 * self.k))
        return y + d

    def list(self, y):
        px, t, m, x = self.px, self.t, self.px(16), self.x
        rows = [n for n in x.notes or ()] if x.live and x.on else []
        calm = [n for n in rows if n.kind != "call"]
        y = self.title("Notifications", y, "Clear" if calm else "", "clear")
        if not rows:
            return self.empty(y)
        top, bottom = y, self.h - px(12)
        self.p.view, self.clip = (top, bottom), (top, bottom)
        g = self.vc.g32
        saved = g.SaveDC(self.dc)
        g.IntersectClipRect(self.dc, 0, top, self.w, bottom)
        at = top - self.p.scroll
        for n in rows:
            h = self.call(n, at, m) if n.kind == "call" else self.row(n, at, m)
            at += h + px(8)
        g.RestoreDC(self.dc, saved)
        self.clip = None
        self.p.high = at + self.p.scroll - top
        most = max(0, self.p.high - (bottom - top))
        if self.p.scroll > most:                        # some are gone: no empty end
            self.p.scroll = most
            return self.p.call(self.p.paint)
        if most:                                        # how far down
            track = bottom - top
            bar = max(px(24), track * track // self.p.high)
            self.surface(self.w - px(6), top + (track - bar) * self.p.scroll // most, px(3), bar, px(1.5), "line", 0.1)

    def icon(self, n, x, y, d):
        raw = (self.x.icons or {}).get(n.icon)
        pic = self.p.picture(("icon", n.icon), raw, d, d // 4) if raw else None
        if pic:
            self.show(pic, x, y)
        else:
            self.surface(x, y, d, d, d / 4, "line")
            self.text(self.l.capb, n.app[:1].upper(), x, y, d, d, self.t.dim, 1)

    def row(self, n, y, m):
        px, t, l = self.px, self.t, self.l
        w, pad, d = self.w - 2 * m, px(10), px(28)
        said = n.sent[-1] if n.sent else (n.lines[-1][1] if n.lines else n.text)
        who = "You: " if n.sent else f"{n.lines[-1][0]}: " if n.lines and n.lines[-1][0] and n.lines[-1][0] != n.title else ""
        words, room = (who + said).replace("\n", " "), w - 2 * pad - d - px(10)
        one = l.lines(l.cap, "Ag", room)
        body = min(l.lines(l.cap, words, room), 2 * one) if words else 0
        h = max(px(48), px(10) + px(18) + body + px(10))
        if y + h <= self.clip[0] or y >= self.clip[1]:              # not in sight
            return h
        hot, down = self.spot(m, y, w, h, "note", n.key)
        close = self.spot(m + w - px(30), y + px(4), px(26), px(26), "dismiss", n.key)
        near = hot or close[0]
        self.surface(m, y, w, h, px(14), "card", 0.1 if down else 0.05 if near else 0)
        self.icon(n, m + pad, y + px(10), d)
        x = m + pad + d + px(10)
        when = "" if near else ago(n.at)
        tw = l.f.width(l.cap, when) + px(6) if when else px(22)
        self.text(l.capb, n.title or n.app, x, y + px(9), room - tw, px(18))
        if near:
            if close[0]:
                self.surface(m + w - px(30), y + px(4), px(26), px(26), px(13), "card", 0.16)
            self.text(l.f.small, CLOSE, m + w - px(30), y + px(4), px(26), px(26), t.ink if close[0] else t.dim, 1)
        else:
            self.text(l.cap, when, m + w - pad - tw, y + px(9), tw, px(18), t.dim, 2)
        if words:
            self.words(l.cap, words, x, y + px(28), room, 2, t.dim)
        return h

    def call(self, n, y, m):
        px, t, l = self.px, self.t, self.l
        w, h = self.w - 2 * m, px(92) if n.acts else px(54)
        self.box(m, y, w, h, px(14), t.acc)
        self.text(l.mid, PHONE, m + px(12), y + px(12), px(24), px(24), t.accink, 1)
        self.text(l.f.strong, n.title or "Call", m + px(44), y + px(8), w - px(56), px(18), t.accink)
        self.text(l.cap, n.text or n.app, m + px(44), y + px(26), w - px(56), px(16), t.accink)
        if n.acts:
            gap, bw = px(8), (w - px(24) - px(8) * (len(n.acts) - 1)) // len(n.acts)
            for i, a in enumerate(n.acts):
                x = m + px(12) + i * (bw + gap)
                hot, down = self.spot(x, y + px(52), bw, px(30), "act", n.key, i)
                self.box(x, y + px(52), bw, px(30), px(15), self.vc._mix(t.accink, 0xFFFFFF, 0.24 if down else 0.14 if hot else 0))
                self.text(l.capb, a, x, y + px(52), bw, px(30), 0xF2EFE6, 1)
        return h

    def empty(self, y):
        """Nothing to list: why, and what helps."""
        px, m, x = self.px, self.px(16), self.x
        self.p.view, self.p.high = None, 0
        button = None
        if not x.name:
            words, button = "Pair your phone in SyncPad first.", ("Open SyncPad", "page", "phones")
        elif not x.live:
            words = "Open SyncPad on the phone once. After that it stays connected, also when you close it."
        elif not x.able:
            words = "Update SyncPad on the phone to see its messages and photos here."
        elif not x.known:
            words = "Asking the phone\u2026"
        elif not x.on:
            words = "Look at your phone and allow it there." if self.p.asked else "Read and answer messages from any app here, and see who calls. Your phone asks you first."
            button = None if self.p.asked else ("Turn on", "ask")
        else:
            words = "Nothing new."
        h = self.words(self.l.cap, words, m, y, self.w - 2 * m, 5, self.t.dim)
        if button:
            self.pill(button[0], m, y + h + px(12), self.l.f.width(self.l.capb, button[0]) + px(32), px(32), *button[1:], main=True)

    def conversation(self, n):
        px, t, l, m = self.px, self.t, self.l, self.px(16)
        b = px(32)
        self.round_button(BACK, px(10), px(12), b, "back")
        self.icon(n, px(48), px(14), px(28))
        self.text(l.f.strong, n.title or n.app, px(86), px(10), self.w - px(86) - px(48), px(20))
        self.text(l.cap, f"{n.app} · {ago(n.at)}", px(86), px(29), self.w - px(86) - px(48), px(16), t.dim)
        self.round_button(CLOSE, self.w - b - px(10), px(12), b, "dismiss", n.key)
        low = self.h - px(14)
        if n.reply:
            fh = px(40)
            low -= fh
            self.box(m, low, self.w - 2 * m, fh, fh / 2, t.card)
            send = fh - px(8)
            if self.p.typing:
                eh = px(18)
                self.p._field((m + px(16), low + (fh - eh) // 2, self.w - 2 * m - px(16) - send - px(10), eh))
                hot, down = self.spot(self.w - m - send - px(4), low + px(4), send, send, "submit")
                self.box(self.w - m - send - px(4), low + px(4), send, send, send / 2, self.vc._mix(t.acc, t.accink, 0.16 if down else 0.08 if hot else 0))
                self.text(l.mid, REPLY, self.w - m - send - px(4), low + px(4), send, send, t.accink, 1)
            else:
                self.spot(m, low, self.w - 2 * m, fh, "write")
                self.text(l.cap, f"Reply to {n.title or n.app}", m + px(16), low, self.w - 2 * m - px(32), fh, t.dim)
            low -= px(10)
        acts = [(i, a) for i, a in enumerate(n.acts) if a]
        if acts:
            low -= px(32)
            gap, bw = px(8), (self.w - 2 * m - px(8) * (len(acts) - 1)) // len(acts)
            for j, (i, a) in enumerate(acts):
                self.pill(a, m + j * (bw + gap), low, bw, px(32), "act", n.key, i)
            low -= px(10)
        top = px(60)
        self.p.view, self.clip = (top, low), (top, low)
        lines = [(who, s, False) for who, s in (n.lines or [("", n.text)]) if s] + [("", s, True) for s in n.sent]
        wide = self.w - 2 * m - px(36)
        sizes = [(l.lines(l.cap, s, wide - px(24)), min(wide, max(l.f.width(l.cap, max(s.split("\n"), key=len)) + px(26), px(40)))) for _, s, _ in lines]
        names = [bool(who) and not mine and who != n.title and (i == 0 or lines[i - 1][0] != who) for i, (who, _, mine) in enumerate(lines)]
        total = sum(h + px(16) + px(6) + (px(18) if nm else 0) for (h, _), nm in zip(sizes, names))
        self.p.high = total
        most = max(0, total - (low - top))
        self.p.scroll = min(self.p.scroll, most)
        g = self.vc.g32
        saved = g.SaveDC(self.dc)
        g.IntersectClipRect(self.dc, 0, top, self.w, low)
        y = top - most + self.p.scroll if most else top         # the newest is in sight; the wheel goes back
        for (who, s, mine), (h, w), nm in zip(lines, sizes, names):
            if nm:
                self.text(l.capb, who, m + px(4), y, wide, px(16), t.dim)
                y += px(18)
            x = self.w - m - w if mine else m
            if mine:
                self.box(x, y, w, h + px(16), px(12), t.acc)
            else:
                self.surface(x, y, w, h + px(16), px(12))
            self.words(l.cap, s, x + px(12), y + px(8), w - px(22), 99, t.accink if mine else t.ink)
            y += h + px(22)
        g.RestoreDC(self.dc, saved)
        self.clip = None


_windows = {}


def _proc(hwnd, msg, wp, lp):
    from .viewchrome import u32
    p = _windows.get(hwnd)
    if p is not None:
        try:
            r = p.message(hwnd, msg, wp, lp)
            if r is not None:
                return r
        except Exception:
            if QUIET:
                import traceback
                traceback.print_exc()
    return u32.DefWindowProcW(hwnd, msg, wp, lp)
