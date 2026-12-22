"""On the laptop that is looked at: who is looking, may they, and the strip with a Stop button.

The server asks refusal() before it opens a screen channel for a paired laptop, tells the other side why if
not, and calls begin() for a channel that opened. While anybody looks, a small strip above the taskbar says
who, with Stop: that ends the picture and control at once and keeps that laptop out for 30 seconds.
A window that is "view only" says so when it opens; while every window of a laptop is view only,
LinkTarget refuses its L_ENTER (only_looking), whatever the other laptop sends.

On the screen channel, all JSON: from the window {"t":"stream"|"view", ..., "only":bool} and {"t":"lock"};
to it {"t":"refused","why"} instead of the welcome, {"t":"lost","locked","picture"} while video cannot see the
screen, and {"t":"bye","why"} before the channel is closed from here.
"""
from __future__ import annotations

import ctypes
import json
import threading
import time
from ctypes import byref, wintypes

IROH_FROM = "127.0.0.2"
OUT = 30.0                 # seconds a stopped laptop is kept out
BADGE = True               # the strip; tests turn it off


def refusal(config, device_id: bytes, addr, link) -> str:
    """Why paired laptop device_id may not look at this screen now, or "": off, permission, internet, stopped."""
    if not link or not config.settings.get("link_enabled"):
        return "off"
    perms = config.host_perms(device_id)
    if not perms.get("control"):
        return "permission"
    if addr and addr[0] == IROH_FROM and not perms.get("internet"):
        return "internet"
    target = getattr(link, "target", None)
    if target is not None and target.blocked.get(device_id, 0) > time.monotonic():
        return "stopped"
    return ""


class Watcher:
    """One open screen channel of a paired laptop."""

    def __init__(self, crowd, device_id, ch, addr, only):
        self.crowd, self.device_id, self.ch, self.addr, self.only = crowd, device_id, ch, addr, bool(only)
        self.name = crowd.config.devices.get(device_id, {}).get("name", "Laptop")
        self.since = time.time()
        self._told = 0.0
        self._leaving = False

    def send(self, **m):
        try:
            self.ch.send(json.dumps(m).encode())
        except OSError:
            pass

    def heard(self, m: dict):
        """A JSON message from the window (server thread)."""
        if "only" in m and m.get("t") in ("stream", "view"):
            self.only = bool(m["only"])
            self.crowd.only_changed(self.device_id)
        elif m.get("t") == "lock":
            if not self.crowd.only_looking(self.device_id) and self.crowd.config.host_perms(self.device_id).get("control"):
                lock_now()

    def lost(self, picture=False):
        """Video cannot see the screen (locked, or a Windows prompt). picture: the lock-screen helper shows it."""
        now = time.monotonic()
        if now - self._told >= 1.0:
            self._told = now
            self.send(t="lost", locked=bool(self.crowd.target.desktop() & 1), picture=bool(picture))

    def bye(self, why):
        """Says why and hangs up, without waiting: a line that takes nothing any more is cut after half a second."""
        if self._leaving:
            return
        self._leaving = True
        say = threading.Thread(target=self.send, kwargs={"t": "bye", "why": why}, daemon=True)

        def close():
            say.join(0.5)
            try:
                self.ch.close()
            except OSError:
                pass
        say.start()
        threading.Thread(target=close, daemon=True).start()

    def done(self):
        self.crowd.left(self)


class Crowd:
    """Everybody looking at this laptop."""

    def __init__(self, link):
        self.link, self.target, self.config = link, link.target, link.config
        self.watchers = []
        self._lock = threading.RLock()
        self._minding = False
        self.badge = None

    def begin(self, device_id, ch, addr, hello) -> Watcher:
        w = Watcher(self, device_id, ch, addr, hello.get("only"))
        with self._lock:
            self.watchers.append(w)
            if not self._minding:
                self._minding = True
                threading.Thread(target=self._mind, daemon=True, name="syncpad-viewers").start()
        self.target.audit.write(event="look", peer=device_id.hex(), name=w.name, only=w.only)
        return w

    def left(self, w):
        with self._lock:
            if w not in self.watchers:
                return
            self.watchers.remove(w)
        self.target.audit.write(event="looked", peer=w.device_id.hex(), name=w.name, secs=round(time.time() - w.since, 1))

    def only_looking(self, device_id) -> bool:
        """It has windows on this screen, and every one of them is view only."""
        with self._lock:
            mine = [w.only for w in self.watchers if w.device_id == device_id]
        return bool(mine) and all(mine)

    def only_changed(self, device_id):
        if not self.only_looking(device_id):
            return
        t = self.target
        with t._lock:
            if t.active is not None and t.active.device_id == device_id:
                t._end(t.active, "view only")

    def not_only(self, device_id):
        with self._lock:
            for w in self.watchers:
                if w.device_id == device_id:
                    w.only = False

    def stop(self, device_id=None) -> bool:
        """The person here wants it to end: everybody, or that laptop. True if anybody was looking."""
        with self._lock:
            out = [w for w in self.watchers if device_id in (None, w.device_id)]
        t = self.target
        with t._lock:
            for w in out:
                t.blocked[w.device_id] = time.monotonic() + OUT
            if t.active is not None and t.active.device_id in {w.device_id for w in out}:
                t.panic()
        for w in out:
            w.bye("stopped")
        return bool(out)

    def words(self) -> str:
        """What the strip says."""
        with self._lock:
            names = list(dict.fromkeys(w.name for w in self.watchers))
            ids = {w.device_id for w in self.watchers}
        if not names:
            return ""
        a = self.target.active
        if a is not None and a.device_id in ids and len(names) == 1:
            return f"{names[0]} sees and controls this laptop"
        return (f"{names[0]} sees this screen" if len(names) == 1 else f"{', '.join(names)} see this screen")

    def _mind(self):
        """While anybody looks: the strip, and permissions taken away meanwhile."""
        while True:
            with self._lock:
                now = list(self.watchers)
                if not now:
                    self._minding = False
                    if self.badge is not None:
                        self.badge.close()
                        self.badge = None
                    return
                if BADGE and self.badge is None:
                    self.badge = Badge(self)
                badge = self.badge
            for w in now:
                why = refusal(self.config, w.device_id, w.addr, self.link)
                if why:
                    w.bye(why)
            if badge is not None:
                badge.say(self.words())
            time.sleep(0.25)


_making = threading.Lock()


def crowd(link) -> Crowd:
    with _making:
        c = link.target.__dict__.get("crowd")
        if c is None:
            c = link.target.crowd = Crowd(link)
        return c


def begin(link, device_id, ch, addr, hello) -> Watcher:
    return crowd(link).begin(device_id, ch, addr, hello)


def only_looking(target, device_id) -> bool:
    c = getattr(target, "crowd", None)
    return c is not None and c.only_looking(device_id)


def not_only(target, device_id):
    """That laptop says its windows are not view only any more."""
    c = getattr(target, "crowd", None)
    if c is not None:
        c.not_only(device_id)


def stop_all(target) -> bool:
    c = getattr(target, "crowd", None)
    return c is not None and c.stop()


def lock_now():
    ctypes.WinDLL("user32").LockWorkStation()


# ======================================================================== the strip
class Badge:
    """"NAME sees this screen   [Stop]", on top of everything, bottom right. It never takes the keyboard,
    and is left out of the picture that goes to the other laptop. The screen stays on while it is there."""

    def __init__(self, crowd):
        self.crowd = crowd
        self.words, self.hwnd, self._shut = "", None, False
        threading.Thread(target=self._run, daemon=True, name="syncpad-viewer-strip").start()

    def say(self, words):
        if words and words != self.words:
            self.words = words
            if self.hwnd:
                from .viewchrome import u32
                u32.PostMessageW(self.hwnd, 0x8001, 0, 0)

    def close(self):
        self._shut = True
        if self.hwnd:
            from .viewchrome import u32
            u32.PostMessageW(self.hwnd, 0x10, 0, 0)

    def _run(self):
        from . import viewchrome as vc
        u = self.u = vc.u32
        self.vc = vc
        try:
            u.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
        except AttributeError:
            pass
        vc.register("SyncPadViewers", _badge_proc)
        self.t = vc.Theme(vc.dark_wanted(self.crowd.config))
        hwnd = u.CreateWindowExW(0x8 | 0x80 | 0x08000000, "SyncPadViewers", "SyncPad", 0x80000000 | 0x02000000,   # topmost, no taskbar, no activation
                                 0, 0, 10, 10, None, None, None, None)
        if not hwnd:
            return
        _badges[hwnd] = self
        self.dpi = u.GetDpiForWindow(hwnd) or 96
        self.f = vc.Fonts(self.dpi)
        self.stop = vc.Button(hwnd, "Stop", "Stop", kind="main")
        self.stop.back = self.t.deep
        u.SetWindowDisplayAffinity(hwnd, 0x11)
        try:
            corner = ctypes.c_uint32(2)
            ctypes.WinDLL("dwmapi").DwmSetWindowAttribute(wintypes.HWND(hwnd), 33, byref(corner), 4)
        except OSError:
            pass
        k32 = ctypes.WinDLL("kernel32")
        k32.SetThreadExecutionState.argtypes = (wintypes.DWORD,)
        k32.SetThreadExecutionState(0x80000003)                 # screen and laptop stay awake while somebody looks
        self.hwnd = hwnd
        self.place()
        u.ShowWindow(hwnd, 4 if not self._shut else 0)
        if self._shut:
            u.PostMessageW(hwnd, 0x10, 0, 0)
        msg = wintypes.MSG()
        while u.GetMessageW(byref(msg), None, 0, 0) > 0:
            u.TranslateMessage(byref(msg))
            u.DispatchMessageW(byref(msg))
        k32.SetThreadExecutionState(0x80000000)
        self.f.close()

    def size(self):
        k = self.dpi / 96
        bw = self.stop.width(self.f, k)
        return round(38 * k) + self.f.width(self.f.strong, self.words) + round(16 * k) + bw + round(8 * k), round(44 * k), bw

    def place(self):
        k, r = self.dpi / 96, wintypes.RECT()
        self.u.SystemParametersInfoW(0x30, 0, byref(r), 0)       # the main screen without the taskbar
        w, h, bw = self.size()
        x, y = r.right - w - round(20 * k), r.bottom - h - round(72 * k)      # above "Controlled by" (overlay.Badge)
        self.u.SetWindowPos(self.hwnd, -1, x, y, w, h, 0x10)
        self.stop.place(w - bw - round(8 * k), round(8 * k), bw, h - round(16 * k))
        self.u.InvalidateRect(self.hwnd, None, False)

    def draw(self, dc):
        vc, t, k = self.vc, self.t, self.dpi / 96
        w, h, _ = self.size()
        m = vc.Dib(w, h)
        vc.fill(m.dc, 0, 0, w, h, t.deep)
        with vc.Shapes(m.dc) as s:
            s.round(16 * k, h / 2 - 5 * k, 10 * k, 10 * k, 5 * k, t.acc)
        vc.text(m.dc, self.f.strong, self.words, round(38 * k), 0, w, h, t.barink)
        m.to(dc)
        m.close()

    def message(self, hwnd, msg, wp, lp):
        vc = self.vc
        if msg == 0x0F:
            ps = vc.PAINTSTRUCT()
            self.draw(self.u.BeginPaint(hwnd, byref(ps)))
            self.u.EndPaint(hwnd, byref(ps))
            return 0
        if msg == 0x2B:                                          # WM_DRAWITEM
            self.stop.paint(vc.DRAWITEM.from_address(lp), self.t, self.f, self.dpi / 96)
            return 1
        if msg == 0x111:                                         # the button
            threading.Thread(target=self.crowd.stop, daemon=True).start()
            return 0
        if msg == 0x21:                                          # a click does not take the keyboard away
            return 3
        if msg == 0x8001 or msg == 0x7E:                         # other words, another resolution
            self.place()
            return 0
        if msg == 0x2E0:
            self.dpi = wp & 0xFFFF
            self.f.close()
            self.f = vc.Fonts(self.dpi)
            self.place()
            return 0
        if msg == 0x10:
            _badges.pop(hwnd, None)
            self.hwnd = None
            self.u.DestroyWindow(hwnd)
            self.u.PostQuitMessage(0)
            return 0
        return None


_badges = {}


def _badge_proc(hwnd, msg, wp, lp):
    from .viewchrome import u32
    b = _badges.get(hwnd)
    if b is not None:
        try:
            r = b.message(hwnd, msg, wp, lp)
            if r is not None:
                return r
        except Exception:
            pass
    return u32.DefWindowProcW(hwnd, msg, wp, lp)
