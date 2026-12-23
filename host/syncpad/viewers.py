"""On the laptop that is looked at: who is looking, may they, and the popup with a Stop button.

The server asks refusal() before it opens a screen channel for a paired laptop, tells the other side why if
not, and calls begin() for a channel that opened. While anybody looks or controls, the popup (popup.py) above the
taskbar says who, with Stop: that ends the picture and control at once and keeps that laptop out for 30 seconds.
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

from . import popup

IROH_FROM = "127.0.0.2"
OUT = 30.0                 # seconds a stopped laptop is kept out
BADGE = True               # the popup; tests turn it off
LOOK = 1.0                 # how often permissions are looked at while somebody watches; changes made here are told at once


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
        self.why = ""                    # why we ended it

    def send(self, **m):
        try:
            self.ch.send(json.dumps(m).encode())
        except OSError:
            pass

    def heard(self, m: dict):
        """A JSON message from the window (server thread)."""
        if "only" in m and m.get("t") in ("stream", "view"):
            if self.only != bool(m["only"]):
                self.only = bool(m["only"])
                self.crowd.changed()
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
        self._leaving, self.why = True, why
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
        self._news = threading.Event()       # something changed: _mind looks now
        self._why = {}                       # device id -> why its last channel was ended from here
        self.popup = None

    # ---- the popup
    def changed(self):
        """Somebody came or went, or a permission changed. The popup looks for itself."""
        self._news.set()
        if self.popup is not None or self.watchers or self.target.active is not None:
            p = self.sign()
            if p is not None:
                p.changed()

    def sign(self):
        """The popup, made when there is something to say for the first time. None in tests."""
        if not (BADGE and popup.SHOW):
            return None
        with self._lock:
            if self.popup is None:
                from .viewchrome import dark_wanted
                self.popup = popup.Popup(self.facts, self.stop_here, lambda: dark_wanted(self.config))
            return self.popup

    def facts(self) -> popup.Facts:
        """How things are now: asked on the popup's thread, so what it shows is never an old message."""
        with self._lock:
            seen = {}
            for w in self.watchers:
                seen[w.device_id] = (w.name, w.only and seen.get(w.device_id, ("", True))[1])
        a, now = self.target.active, time.monotonic()
        alive = {s.device_id for s in list(getattr(self.target, "sessions", {}).values()) if now - s.last_rx < 1.8}     # it pings every second
        return popup.Facts(seen, (a.device_id, a.name) if a is not None else None, alive, self._reason)

    def _reason(self, device_id):
        return self._why.get(device_id) or refusal(self.config, device_id, None, self.link)

    def stop_here(self, ids=()):
        """Stop in the popup: everybody who looks, whoever is in control, and a laptop that just dropped out."""
        t = self.target
        with t._lock:
            for i in ids:
                t.blocked[i] = time.monotonic() + OUT
            if t.active is not None:
                t.panic()
        self.stop()
        self.changed()

    def begin(self, device_id, ch, addr, hello) -> Watcher:
        w = Watcher(self, device_id, ch, addr, hello.get("only"))
        with self._lock:
            self.watchers.append(w)
            self._why.pop(device_id, None)
            if not self._minding:
                self._minding = True
                threading.Thread(target=self._mind, daemon=True, name="syncpad-viewers").start()
        self.target.audit.write(event="look", peer=device_id.hex(), name=w.name, only=w.only)
        self.changed()
        return w

    def left(self, w):
        with self._lock:
            if w not in self.watchers:
                return
            self.watchers.remove(w)
            if w.why:
                self._why[w.device_id] = w.why
        self.changed()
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
        self.changed()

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
        """What the popup says about those who look, "" for nobody."""
        with self._lock:
            names = {w.device_id: w.name for w in self.watchers}
        a = self.target.active
        return popup.title(names, (a.device_id, names[a.device_id]) if a is not None and a.device_id in names else None)

    def _mind(self):
        """While anybody looks: permissions taken away meanwhile."""
        while True:
            self._news.clear()                      # before looking: what comes from now on is looked at too
            with self._lock:
                now = list(self.watchers)
                if not now:
                    self._minding = False
                    return
            for w in now:
                why = refusal(self.config, w.device_id, w.addr, self.link)
                if why:
                    w.bye(why)
            self._news.wait(LOOK)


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


def changed(target):
    """Who controls this laptop, or what the others may do here, changed."""
    c = getattr(target, "crowd", None)
    if c is not None:
        c.changed()


def stop_all(target) -> bool:
    c = getattr(target, "crowd", None)
    return c is not None and c.stop()


def lock_now():
    ctypes.WinDLL("user32").LockWorkStation()
