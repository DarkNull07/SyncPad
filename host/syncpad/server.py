"""Connections, sessions and everything a paired phone may ask for."""
import ctypes
import ipaddress
import json
import os
import queue
import secrets
import select
import socket
import struct
import subprocess
import threading
import time
from collections import deque
from pathlib import Path

from . import cliphist, gamepad, winclip, wire
from .config import local_ips
from .fsapi import FsSession, zip_to
from .recorder import Recorder
from .rights import refuse
from .system import patient, tool
from .winput import VK, DryInput, Pointer, WinInput, key_name
from .wire import (KIND_CONTROL, KIND_FILE, KIND_LINK, KIND_LINK_BACK, KIND_LINK_BULK, KIND_MIRROR, KIND_SCREEN, LinkKeys, M_BUTTON, M_DATA, M_FRAME,
                   M_STATE, M_UPING, MAGIC, STATE, Channel, Keys, Totals, UdpCrypto, WireError)

IDLE_LIMIT = 4.0
REST_TICK, REST_ASK, REST_GONE = 10, 45, 40     # a resting phone: seconds between looks, silence before it is asked, wait for its answer
KNOCK = 30                  # seconds between two calls to a resting phone that is not here
MAX_PEERS, MAX_PER_PEER = 64, 16       # connections at once, in all and from one address
CHUNK = 256 * 1024
RESERVED = {"con", "prn", "aux", "nul", *(f"{p}{i}" for p in ("com", "lpt") for i in range(1, 10))}


class Transfer:
    """One file moving either way, for the window to show."""

    def __init__(self, name, size, to_phone, state):
        self.name, self.size, self.to_phone, self.state = name, size, to_phone, state
        self.done, self.path = 0, None      # state: waiting, active, done, failed
        self.phone = None                   # the one phone it goes to (device id); None: the first that connects
        self.peer = None                    # the laptop it goes to or comes from (device id), when it is not a phone
        self.count = 1
        self.note = ""                      # why it failed, in a few words
        self.cancelled = self.stalled = False       # stopped by the person; waiting for the connection to come back
        self.mark = None                    # (time, done) and bytes a second, for the window
        self.rate = 0.0


def safe_name(name: str) -> str:
    name = str(name).replace("\\", "/").split("/")[-1]
    name = "".join(c for c in name if c >= " " and c not in '<>:"|?*').strip(" .")[:150].strip(" .")
    if not name or name.split(".")[0].lower() in RESERVED:
        name = "file_" + name
    return name


_SHARED = ipaddress.ip_network("100.64.0.0/10")      # carrier NAT and private overlay networks


def local_peer(ip: str) -> bool:
    """Discovery answers only nearby addresses, so it cannot be used to flood someone else."""
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if any(a in ipaddress.ip_network(n) for n in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24")):
        return False
    return a.is_private or a.is_loopback or a.is_link_local or a in _SHARED


def clamp(v, lo, hi):
    return lo if v < lo else hi if v > hi else v


def _drop(part):
    """What arrived of a file that did not make it."""
    try:
        patient(part.unlink, True)
    except OSError:
        pass


class PhoneError(Exception):
    """Shown to the person as is."""


class PhoneSilent(PhoneError):
    """Not there, or no answer: trying again may help."""


class PhoneReply:
    """The phone's answer to ask(): a header, and a channel to stream over."""

    def __init__(self, ch, head):
        self.ch, self.head, self.finished = ch, head, threading.Event()

    def close(self):
        self.finished.set()          # lets the connection's own thread close the socket

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


# What a message needs (rights.py). The others only say something about the phone itself.
NEEDS = {**dict.fromkeys(("key", "combo", "text", "abs", "zoom", "pad", "record", "open", "sys", "unlock"), "control"), **dict.fromkeys(("clip", "clipget", "hist"), "clip")}


class Session:
    """One phone's control connection."""

    def __init__(self, server, ch: Channel, keys: Keys, device_id: bytes, model: str, addr):
        self.server, self.ch, self.device_id, self.model = server, ch, device_id, model
        self.sid = secrets.randbits(32)
        self.udp = UdpCrypto(self.sid, keys.udp_s2c, keys.udp_c2s)
        self.udp_used = False
        self.addr = addr
        self.lock = threading.RLock()
        self.inp = server.inp
        self.pointer = Pointer(self.inp, self.lock)
        self.totals = Totals()
        self.buttons, self.keys = set(), set()
        self.pad = None
        self.clipsync = True
        self.cable = False
        self.mirror = False         # this phone's app can show its screen here
        self.can = False            # its app knows about rights (rights.py)
        self.notes = False          # it can show its notifications and photos here (notes.py)
        self.p2p = False            # it can send to other phones and take from them
        self.hist = self.hist_open = self.hist_ping = False     # it knows the clipboard history; looks at it now
        self.hist_asks = 0
        self.sound = None           # 1: it can send its sound too, 0: its Android cannot, None: its app is older
        self.health = {}            # its battery and delay, as it last said (hub.health_of)
        self.quiet = False          # SyncPad is closed there: the phone sleeps and only answers (see Server._rest_loop)
        self.heard, self.asked = time.monotonic(), 0.0     # asked: when, or 0 once it answered
        self.closed = False
        self._early, self._early_lock = [], threading.Lock()     # said by others before the welcome went out

    @property
    def via(self):
        # Tethering over a cable looks like any network from here; the phone knows better.
        if self.addr[0] == "127.0.0.2":
            return "Internet"
        return "USB" if self.addr[0] == "127.0.0.1" or self.cable else "Wi-Fi"

    def send(self, **m):
        data = json.dumps(m).encode()
        try:
            with self._early_lock:
                if self._early is not None:
                    if m.get("t") != "welcome":        # the phone hangs up if anything comes before it
                        self._early.append(data)
                        return
                    rest, self._early = self._early, None
                    for d in [data, *rest]:
                        self.ch.send(d)
                    return
            self.ch.send(data)
        except OSError:
            pass

    # ---- binary
    def binary(self, data: bytes):
        kind = data[0]
        if kind not in (M_STATE, M_BUTTON) or len(data) < STATE.size:
            return
        with self.lock:
            if self.closed:
                return
            d = self.totals.update(*STATE.unpack_from(data)[1:])          # also when it may not: later nothing jumps
            click = kind == M_BUTTON and len(data) >= STATE.size + 2
            if not self.server.rights.allows(self.device_id, "control"):
                if d and any(d) or click and data[STATE.size + 1]:
                    self.server.rights.want(self, "control")
                return
            if d:
                dx, dy, sx, sy = d
                if dx or dy:
                    self.pointer.add(dx, dy)
                if sy:
                    self.inp.wheel(sy)
                if sx:
                    self.inp.hwheel(sx)
            if click:
                # Applied even if a later state overtook it: a click must never be lost.
                self.pointer.flush()
                self.button(data[STATE.size], bool(data[STATE.size + 1]))

    def button(self, b: int, down: bool):
        if b > 4 or (b in self.buttons) == down:
            return
        (self.buttons.add if down else self.buttons.discard)(b)
        self.inp.button(b, down)

    def key(self, k: str, down: bool):
        if k not in VK:
            return
        if down:
            self.keys.add(k)
        elif k not in self.keys:
            return
        else:
            self.keys.discard(k)
        self.inp.key(k, down)

    def combo(self, names):
        known = [key_name(k) for k in names][:6]
        if None in known:
            # Pressing the rest would do something else: Win+typo opens Start.
            self.send(t="notice", s=f"There is no key called {str(names[known.index(None)])[:20]}")
            return
        names = list(dict.fromkeys(known))
        fresh = [k for k in names if k not in self.keys]
        for k in fresh:
            self.key(k, True)
        for k in reversed(fresh):
            self.key(k, False)

    def let_go(self):
        """It may not control this laptop any more: nothing stays held, no gamepad stays plugged in."""
        with self.lock:
            self.release_held()
            self.pointer.flush()
            if self.pad:
                try:
                    self.pad.close()
                except Exception:
                    pass
                self.pad = None
        if getattr(self, "recording", False):
            self.server.recorder.cancel()

    def release_held(self):
        with self.lock:
            for b in list(self.buttons):
                self.button(b, False)
            for k in list(self.keys):
                self.key(k, False)

    def rest(self, on):
        """The phone sleeps between messages, so its silence means nothing for a while. On the thread that reads from it."""
        self.quiet = on
        try:
            # Nobody may hang on a phone that is gone: reading has no limit now, writing keeps one.
            self.ch.sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDTIMEO, 10_000 if on else 0)
            self.ch.sock.settimeout(None if on else IDLE_LIMIT)
        except OSError:
            return
        if on:
            self.release_held()
            self.server.rights.gone(self.device_id)
        else:
            self.server.rights.came(self.device_id)
        self.send(t="rest", v=on)
        self.server._rest.set()
        if not on:                              # what it was not woken for
            self.send(t="linkstate", **self.server.link_role())
            self.server._came.set()

    # ---- json
    @staticmethod
    def _means_it(t, m) -> bool:
        """Letting go, or a gamepad at rest, is no reason to ask somebody here."""
        if t == "key":
            return m.get("d", 2) != 0
        if t == "clip" or t == "hist" and m.get("op") == "close":     # sent by itself
            return False
        if t == "pad":
            return bool(m.get("b")) or any(abs(float(m.get(k, 0))) > 0.3 for k in ("lx", "ly", "rx", "ry", "lt", "rt"))
        return True

    def message(self, m: dict):
        t = m.get("t")
        if t == "ping":
            self.send(t="pong", ts=m.get("ts"))
            return
        if t == "rest":
            self.rest(m.get("v") is True)
            return
        if t == "still":
            return
        right = NEEDS.get(t)
        if right and not self.server.rights.want(self, right, self._means_it(t, m)):
            return
        with self.lock:
            if self.closed or right and not self.server.rights.allows(self.device_id, right):       # taken away meanwhile
                return
            if t == "key":
                k, d = key_name(m.get("k", "")) or "", m.get("d", 2)
                if d == 2 and k:
                    self.combo([k])
                else:
                    self.key(k, bool(d))
            elif t == "combo":
                self.combo([str(k) for k in m.get("keys", [])])
            elif t == "text":
                self.inp.text(str(m.get("s", ""))[:5000])
            elif t == "abs":
                self.absolute(m)
            elif t == "zoom":
                self.key("ctrl", True)
                self.inp.wheel(int(clamp(m.get("d", 0), -1200, 1200)))
                self.key("ctrl", False)
            elif t == "pad":
                if self.pad is None:
                    self.pad = gamepad.make(lambda k: self.key(k, True), lambda k: self.key(k, False),
                                            self.pointer.add, not isinstance(self.inp, DryInput))
                ax = [float(clamp(float(m.get(k, 0)), -1, 1)) for k in ("lx", "ly", "rx", "ry", "lt", "rt")]
                self.pad.update(int(m.get("b", 0)), *ax)
            elif t == "opt":
                if "pointer" in m:
                    self.pointer.raw = m["pointer"] == "raw"
                if "smooth" in m:
                    self.pointer.smooth = float(clamp(float(m["smooth"]), 0, 1))
                if "clipsync" in m:
                    self.clipsync = bool(m["clipsync"])
                if "stay" in m:
                    self.server.stays(self, m["stay"] is True)
        if t == "link":
            self.cable = bool(m.get("cable"))
            self.server.on_change()
        elif t == "record":
            threading.Thread(target=self._record, daemon=True).start()
        elif t == "recordstop" and getattr(self, "recording", False):
            self.server.recorder.cancel()
        elif t == "clip":
            self.server.put_clip(str(m.get("s", "")), self, m.get("secret") is True)
        elif t == "clipget":
            s, secret = self.server.get_clip()
            self.send(t="clip", s=s, asked=True, **({"secret": True} if secret else {}))
        elif t == "hist":
            self.server.hist.told(self, m)
        elif t == "open":
            self.server.open(str(m.get("v", "")), self)
        elif t == "sys":
            self.server.system(str(m.get("a", "")))
        elif t == "unlock":
            self.server.unlock(str(m.get("s", ""))[:128], self)
        elif t == "remote":
            self.server.config.set_remote(self.device_id, m.get("id", ""))
            self.server.phones.refresh()                # the other phones are told how to know this one
        elif t == "mirror" and self.server.mirror:
            self.server.mirror.told(self, m)
        elif t == "p2p":
            self.server.phones.told(self, m)
        elif t == "note":
            self.server.notes.told(self, m)
        elif t == "can":
            self.server.rights.told_by(self, m)
        elif t == "health":
            from .hub import health_of
            self.health = {**self.health, **health_of(m)}

    def _record(self):
        show = self.server.on_record
        if show is None:              # never read keys without something on screen saying so
            self.send(t="recorded", err="Open the SyncPad window on the laptop first")
            return
        if not self.server.recording.acquire(blocking=False):       # a second one would take the notice away from the first
            self.send(t="recorded", err="A shortcut is being recorded already")
            return
        try:
            self.recording = True
            show(True)
            keys = self.server.recorder.record()
        finally:
            show(False)
            self.recording = False
            self.server.recording.release()
        if keys and self.server.rights.allows(self.device_id, "control"):
            self.send(t="recorded", keys=keys)
        else:
            self.send(t="recorded", err="Nothing was recorded")

    def absolute(self, m):
        mons = self.server.monitors()
        mon = mons[int(clamp(int(m.get("m", 0)), 0, len(mons) - 1))]
        x, y = clamp(int(m["x"]), 0, 65535), clamp(int(m["y"]), 0, 65535)
        self.inp.move_to(mon["left"] + x * (mon["width"] - 1) // 65535,
                         mon["top"] + y * (mon["height"] - 1) // 65535)

    def close(self):
        with self.lock:
            if self.closed:
                return
            self.closed = True
            if getattr(self, "recording", False):
                self.server.recorder.cancel()
            if self.pad:
                try:
                    self.pad.close()
                except Exception:
                    pass
            self.release_held()
            self.pointer.close()
        self.ch.close()


def gone(sock) -> bool:
    """The other side has hung up. Reads nothing away."""
    try:
        return bool(select.select([sock], [], [], 0)[0]) and sock.recv(1, socket.MSG_PEEK) == b""
    except (OSError, ValueError):
        return True


class Server:
    def __init__(self, config, inp=None, port=wire.TCP_PORT, discovery_port=wire.DISCOVERY_PORT,
                 bind="0.0.0.0", clipboard=True, on_change=lambda: None, on_event=lambda s: None):
        self.config, self.inp = config, inp or WinInput()
        self.port, self.discovery_port, self.bind = port, discovery_port, bind
        self.on_change, self.on_event = on_change, on_event
        self.knock_port = wire.DISCOVERY_PORT        # where phones listen for this laptop
        self.sessions = {}
        self.slock = threading.Lock()
        self.offers = {}
        self.asks = {}
        self.recorder, self.recording = Recorder(), threading.Lock()
        self.on_alert = lambda s: None
        self.on_record = None                # the window's "press the shortcut now" notice
        self.dry = isinstance(self.inp, DryInput)
        self.safe_name = safe_name
        self.transfers = deque(maxlen=50)     # newest first
        self._mons = (0, None)
        self._capturer = None
        self._peers = {}
        self._plock = threading.Lock()
        self.viewers = 0                     # phones watching the screen right now
        self._ready = None                   # (stream, since): warmed up, for the next look at the screen
        self.clip = winclip.Watcher(self._clip_changed) if clipboard else None
        self.hist = cliphist.History(config, self, winclip if clipboard else None)
        if self.clip:
            self.clip.on_other = self.hist.looked
        self._stop = False
        self._rest = threading.Event()       # a phone rests, or one that did is missing: see _rest_loop()
        self._came = threading.Event()       # a phone connected, or stop(): see watch_lock()
        self._socks = []
        self._cable_socks = {}               # our address on a direct cable -> its discovery socket
        self.remote = None                   # set by the app: reaching this laptop from other networks
        self.agent = None                    # set by the app: the lock-screen helper (agent.Client)
        self.agent_eye = None                # a second connection to it, for pictures, so they never delay typing
        self.link_backend = None             # linkbackend.LinkBackend: what the Laptops tab and tray use
        self.link = None                     # link.Link, once enable_link() ran: laptops controlling laptops
        self.mirror = None                   # set by the app: mirror.Mirror, the phone's screen on this laptop
        from .rights import Rights
        self.rights = Rights(self)           # what each phone may do here
        from .phones import Phones
        self.phones = Phones(self)           # from one phone to another
        from .notes import Notes
        self.notes = Notes(self)             # a phone's notifications and photos, for the panel beside the Start menu
        from .agent import session_locked
        self.session_locked = session_locked

    # ---- the lock screen
    def watch_lock(self):
        """Tells phones when the laptop locks or unlocks, so they can offer to unlock it."""
        def loop():
            awake = lambda: [s for s in self.all_sessions() if not s.quiet]      # a phone with SyncPad closed shows it to nobody
            while not self._stop:
                if not awake():
                    self._came.wait()              # no phone to tell
                    self._came.clear()
                else:
                    time.sleep(1)
                if self.agent is None or not awake():
                    continue
                now = self.session_locked()
                if now is None or all(getattr(s, "told_locked", False) == now for s in awake()) \
                        or not self._helper_there():
                    continue
                for s in awake():
                    if getattr(s, "told_locked", False) != now:      # also a phone that connects while it is locked
                        s.told_locked = now
                        s.send(t="locked", v=now)
        threading.Thread(target=loop, daemon=True, name="syncpad-lock").start()

    # ---- phones that rest
    def stays(self, s, on):
        """The phone wants to stay connected while SyncPad is closed there, so it is called when it is missing."""
        if not on:
            self.config.resting(s.device_id, "")
        elif s.addr[0] not in ("127.0.0.1", "127.0.0.2") and local_peer(s.addr[0]):
            self.config.resting(s.device_id, s.addr[0])
        self._rest.set()

    def missing(self):
        """(device, address) of phones that want to be called and are not here."""
        now = time.monotonic()
        live = {s.device_id for s in self.all_sessions() if not s.asked or now - s.asked < REST_TICK}
        return [(d, r["ip"]) for d, r in list(self.config.devices.items()) if r.get("ip") and d not in live]

    def knock(self):
        """Tells phones that wait for this laptop that it is here. They sleep, and a packet to their address wakes them."""
        for _, ip in self.missing():
            try:
                self._udp.sendto(self._here(), (ip, self.knock_port))
            except OSError:
                pass

    def _rest_loop(self):
        """Asks a resting phone now and then whether it is still there, and calls one that is not."""
        knocked, soon, last = 0.0, 2, time.monotonic()
        while not self._stop:
            quiet = [s for s in self.all_sessions() if s.quiet]
            now = time.monotonic()
            slept, last = now - last > REST_TICK * 3, now
            for s in quiet:
                if s.asked and not slept:                   # this laptop was asleep: nobody could have answered
                    if now - s.asked > REST_GONE:
                        s.ch.close()
                elif slept or now - s.heard >= REST_ASK:
                    s.asked = now
                    s.send(t="still")
            away = self.missing()
            if away and (soon or now - knocked >= KNOCK):
                knocked, soon = now, max(0, soon - 1)       # twice in a row at the start: the first may get lost
                self.knock()
            if not quiet and not away:
                self._rest.wait()
                last = time.monotonic()
            self._rest.clear()
            self._rest.wait(REST_TICK)

    def unlock(self, secret, session):
        """Types the PIN or password the phone keeps, on the lock screen. Never stored here."""
        if not secret:
            return
        if not self._helper_there():
            session.send(t="notice", s="On the laptop, turn on SyncPad, Settings, Lock screen and admin windows")
            return
        if not self.session_locked():
            session.send(t="notice", s="The laptop is not locked")
            return
        threading.Thread(target=self._type_secret, args=(secret, session), daemon=True).start()

    def _helper_there(self):
        return self.agent is not None and self.agent.query() is not None

    def _type_secret(self, secret, session):
        tap = lambda k: (self.inp.key(k, True), self.inp.key(k, False))
        # Bring up the sign-in box: the clock picture lifts on any key. The box is on the secure desktop,
        # so the helper sees it arrive, and nothing secret is typed before that.
        for _ in range(4):
            if self.agent.query():
                break
            tap("space")
            end = time.time() + 1.5
            while time.time() < end and not self.agent.query():
                time.sleep(0.1)
        time.sleep(0.7)                # the box slides in and takes the keyboard
        if not (self.session_locked() and self.agent.query()):
            session.send(t="notice", s="The laptop's sign-in box did not appear. Try once more.")
            return
        self.inp.key("ctrl", True)     # clears anything half typed
        tap("a")
        self.inp.key("ctrl", False)
        tap("backspace")
        for ch in secret:
            low = ch.lower()
            if low.isascii() and low.isalnum():
                if ch != low:
                    self.inp.key("shift", True)
                tap(low)
                if ch != low:
                    self.inp.key("shift", False)
            else:
                self.inp.text(ch)
        tap("enter")

    def remote_ready(self, endpoint):
        """Phones already connected learn where to find this laptop when away."""
        if self.config.settings.get("remote", True):
            for s in self.all_sessions():
                s.send(t="here", r=endpoint)

    # ---- Link (laptop to laptop); the logic lives in link.py
    def enable_link(self, link=None, start=True):
        if link is None:
            from .link import Link
            link = Link(self.config, port=self.port)
        self.link = link
        link.on_change = self._link_changed
        link.attach(self)
        if start:
            link.start(clipboard=self.clip is not None)
        return link

    def link_role(self):
        try:
            return self.link.role() if self.link else {"peer": "", "role": "idle"}
        except Exception:
            return {"peer": "", "role": "idle"}

    def _link_changed(self):
        r = self.link_role()
        if r == getattr(self, "_last_role", None):
            return
        self._last_role = r
        for s in self.all_sessions():
            if not s.quiet:                     # it hears it when SyncPad is opened there
                s.send(t="linkstate", **r)

    # ---- lifecycle
    def start(self):
        # "Any port" (0) gives a free TCP number, whose UDP twin Windows may have set aside. Then try the next.
        for _ in range(0 if self.port else 300):
            try:
                return self._start()
            except PermissionError:
                pass
        return self._start()

    def _start(self):
        t = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            t.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            t.bind((self.bind, self.port))
            t.listen(16)
            u.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            u.bind((self.bind, t.getsockname()[1]))
        except OSError:
            t.close()                 # nothing half open, so a retry can succeed
            u.close()
            raise
        self.port = t.getsockname()[1]
        self._tcp, self._udp = t, u
        self._socks = [t, u]
        for fn in (self._accept_loop, self._udp_loop):
            threading.Thread(target=fn, daemon=True, name=fn.__name__).start()
        if self.discovery_port:
            d = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            d.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            d.bind((self.bind, self.discovery_port))
            self._socks.append(d)
            threading.Thread(target=self._discovery_loop, args=(d,), daemon=True).start()
        if self.clip:
            self.clip.start()
        self.phones.start()
        threading.Thread(target=self._rest_loop, daemon=True, name="syncpad-rest").start()
        return self

    def stop(self):
        self._stop = True
        self._came.set()
        self._rest.set()
        if getattr(self, "link_backend", None):
            self.link_backend.stop()
        if self.link:
            self.link.stop()
        if self.mirror:
            self.mirror.close()
        self.phones.stop()
        self.hist.close()
        for s in [*self._socks, *self._cable_socks.values()]:
            s.close()
        for s in self.all_sessions():
            s.close()
        if self._capturer:
            self._capturer.close()
        self._keep_stream(None)

    def pending(self, ip):
        with self._plock:
            return self._peers.get(ip, 0)

    def all_sessions(self):
        with self.slock:
            return list(self.sessions.values())

    # ---- loops
    def _accept_loop(self):
        while not self._stop:
            try:
                sock, addr = self._tcp.accept()
            except OSError:
                return
            with self._plock:
                n = self._peers.get(addr[0], 0)
                most = 40 if addr[0] == "127.0.0.2" else MAX_PER_PEER         # everybody paired who comes over the internet has that one
                full = n >= most or sum(self._peers.values()) >= MAX_PEERS
                if not full:
                    self._peers[addr[0]] = n + 1
            if full:
                sock.close()
                continue
            threading.Thread(target=self._client, args=(sock, addr), daemon=True).start()

    def adopt(self, sock, addr, device_id):
        """Serves a connection this laptop opened itself, for paired laptop device_id that asked to be called (L_DIAL).
        Somebody else may have that address on this network, so nothing but that laptop's own sessions is served."""
        with self._plock:
            self._peers[addr[0]] = self._peers.get(addr[0], 0) + 1
        self._client(sock, addr, device_id)

    def cable_sockets(self, ips):
        """Answers discovery from each of these addresses too: with two 169.254 networks, a reply from the
        everywhere socket can leave through the wrong one."""
        if self._stop or not self.discovery_port or self.bind != "0.0.0.0":
            return
        with self._plock:
            gone = [self._cable_socks.pop(ip) for ip in list(self._cable_socks) if ip not in ips]
            for ip in ips:
                if ip in self._cable_socks:
                    continue
                d = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                try:
                    d.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    d.bind((ip, self.discovery_port))
                except OSError:
                    d.close()
                    continue
                self._cable_socks[ip] = d
                threading.Thread(target=self._discovery_loop, args=(d,), daemon=True).start()
        for d in gone:
            d.close()

    def _udp_loop(self):
        while not self._stop:
            try:
                data, addr = self._udp.recvfrom(2048)
            except OSError:
                if self._stop:
                    return
                continue
            if len(data) < 12:
                continue
            s = self.sessions.get(int.from_bytes(data[:4], "big"))
            if s is None:
                if self.link:
                    self.link.target.udp(data, addr, self._udp)
                continue
            msg = s.udp.open(data)
            if not msg:
                continue
            try:
                if msg[0] == M_UPING and len(msg) == 9:
                    s.udp_used = True
                    self._udp.sendto(s.udp.seal(msg), addr)
                elif msg[0] == M_STATE:
                    s.binary(msg)
            except (OSError, struct.error, ValueError):
                continue

    def _discovery_loop(self, sock):
        while not self._stop:
            try:
                data, addr = sock.recvfrom(512)
            except OSError:
                if self._stop or sock.fileno() < 0:
                    return
                continue
            if data == b"SPD?" and local_peer(addr[0]):
                try:
                    sock.sendto(self._here(), addr)
                except OSError:
                    pass

    def _here(self):
        if self.link:
            from .linkpair import discovery_reply
            return discovery_reply(self.config, self.port)
        return b"SPD!" + json.dumps({"h": self.config.host_id.hex(), "p": self.port}).encode()

    # ---- one TCP connection
    def _client(self, sock, addr, wanted=None):
        """wanted: the only laptop served, on a connection opened from here (adopt)."""
        ch = None
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            sock.settimeout(5)
            head = wire.recv_exact(sock, 29)
            kind, device_id, cn = head[4], head[5:13], head[13:]
            if wanted is not None and (head[:4] != MAGIC or device_id != wanted or kind not in (KIND_LINK, KIND_LINK_BULK, KIND_SCREEN)):
                return
            if self.link and head[:4] == b"SPDP":
                self.link.pairing.serve(sock, head, addr)
                return
            if self.link and head[:4] == MAGIC and kind == KIND_LINK_BACK:
                if self.config.is_host(device_id):
                    self.link.called_back(device_id, cn, sock)      # takes the socket over if it was asked for
                return
            key = self.config.key_for(device_id) if head[:4] == MAGIC else None
            if key is None or kind not in (KIND_CONTROL, KIND_SCREEN, KIND_FILE, KIND_LINK, KIND_LINK_BULK, KIND_MIRROR):
                return
            if kind == KIND_MIRROR and (not self.mirror or device_id not in self.config.devices):
                return                          # pairing happens on the control channel only
            host, refused = self.config.is_host(device_id), ""
            linkish = kind in (KIND_LINK, KIND_LINK_BULK)
            if host and kind == KIND_SCREEN:    # a paired laptop's remote window: see remotewin.py
                from . import viewers
                refused = viewers.refusal(self.config, device_id, addr, self.link)
            elif linkish != host or (linkish and not self.link):
                return                          # laptops only use link sessions, phones never do
            hn = secrets.token_bytes(16)
            if kind == KIND_LINK_BULK:
                keys = LinkKeys(key, cn, hn, bulk=True)
            elif host:
                keys = LinkKeys(key, cn, hn)
            else:
                keys = Keys(key, cn, hn)
            ch = Channel(sock, keys.s2c, keys.c2s, 64 * 1024)
            sock.sendall(MAGIC + hn)
            hello = json.loads(ch.recv())       # fails unless the phone has the key
            if hello.get("t") != "hello":
                return
            if refused:                         # it proved who it is, so it may know why not
                ch.send(json.dumps({"t": "refused", "why": refused}).encode())
                return
            model = str(hello.get("model", "Phone"))[:60]
            if kind == KIND_LINK_BULK:
                if hello.get("role") == "host-link-bulk":
                    ch.max_recv = wire.MAX_FRAME
                    self.link.target.serve_bulk(ch, device_id, hello)
                return
            if kind == KIND_LINK:
                if hello.get("role") == "host-link":
                    ch.max_recv = wire.MAX_FRAME
                    self.link.target.serve(ch, keys, device_id, self.config.devices[device_id]["name"], addr)
                return
            if not host:
                before = set(self.config.devices)
                new = self.config.confirm(device_id, key, model, str(hello.get("uid", "")))
                for d in before - set(self.config.devices):         # the same phone under its old id: nothing of that goes on
                    self.rights.forget(d)
                    for x in self.all_sessions():
                        if x.device_id == d:
                            x.close()
                if new:
                    self.on_event(f"Paired with {model}")
                    self.on_alert(f"{model} is now paired")
                    self.rights.paired(device_id)
            if kind == KIND_CONTROL:
                self._control(ch, keys, device_id, model, addr, hello.get("mirror") in (1, True), hello.get("p2p") in (1, True), hello.get("hist") in (1, True), hello.get("sound"), hello.get("notes") in (1, True), hello.get("can") in (1, True))
            elif kind == KIND_MIRROR:
                ch.max_recv = wire.MAX_FRAME
                ch.send(b'{"t":"welcome","mirror":1,"sound":1}')
                self.mirror.serve(ch, device_id, model, addr, hello.get("sound"))
            else:
                if kind == KIND_SCREEN and not host and (why := self.rights.enter(device_id, "view", ch)):
                    refuse(ch, why, hello.get("can") in (1, True))
                    return
                if kind == KIND_FILE:
                    ch.max_recv = wire.MAX_FRAME
                ch.send(json.dumps({"t": "welcome", "video": 2, **({"lock": 1} if host else {})}).encode())
                if kind == KIND_SCREEN:
                    ch.looking = False
                    ch.watcher = viewers.begin(self.link, device_id, ch, addr, hello) if host else None
                    self._look(ch, True)
                    try:
                        self._screen(ch, device_id)
                    finally:
                        if ch.watcher:
                            ch.watcher.done()
                        self.rights.leave(ch)
                        self._look(ch, False)
                else:
                    self._file(ch, device_id)
        except (OSError, WireError, ValueError, AttributeError, KeyError, TypeError, RecursionError):
            pass
        finally:
            sock.close()
            if ch:
                self.rights.leave(ch)
            with self._plock:
                n = self._peers.get(addr[0], 1) - 1
                if n:
                    self._peers[addr[0]] = n
                else:
                    self._peers.pop(addr[0], None)

    def _control(self, ch, keys, device_id, model, addr, mirror=False, p2p=False, hist=False, sound=None, notes=False, can=False):
        s = Session(self, ch, keys, device_id, model, addr)
        s.mirror = mirror
        s.p2p, s.hist, s.notes, s.can = p2p, hist, notes, can
        s.sound = int(sound) if sound in (0, 1) else None
        with self.slock:
            old = [x for x in self.sessions.values() if x.device_id == device_id]
            self.sessions[s.sid] = s
        self.rights.came(device_id)     # once it is in the list: the old connection may end at this moment
        self._came.set()
        for x in old:          # the phone moved to another transport
            x.close()
        s.send(t="welcome", sid=s.sid, name=socket.gethostname(), udp=self.port,
               h=self.config.host_id.hex(), ips=local_ips(),
               r=self.remote.id if self.remote and self.config.settings.get("remote", True) else "",
               link=self.link_role(), p2p=1, hist=1, rest=1, notes=1, can=self.rights.state(device_id))
        for oid, (path, name, size, t) in list(self.offers.items()):
            if self._offered_to(t, device_id):
                s.send(t="offer", id=oid, name=name, size=size)
        self.phones.joined(s)
        self.notes.joined(s)
        self.on_change()
        ch.sock.settimeout(IDLE_LIMIT)
        try:
            while True:
                data = ch.recv()
                s.heard, s.asked = time.monotonic(), 0.0
                if not data:
                    continue
                try:
                    if data[0] == 0x7B:
                        s.message(json.loads(data))
                    else:
                        s.binary(data)
                except (ValueError, TypeError, KeyError, AttributeError, struct.error, RecursionError):
                    continue       # one malformed message must not drop the link
        finally:
            s.close()
            with self.slock:
                self.sessions.pop(s.sid, None)
            self.rights.gone(device_id)
            self._rest.set()
            self.phones.refresh()
            self.on_change()

    def _look(self, ch, on):
        """Keeps count of who is looking at the screen right now."""
        with self._plock:
            if ch.looking == on:
                return
            ch.looking = on
            self.viewers += 1 if on else -1
            idle = self.viewers == 0
        if idle and self._capturer:
            self._capturer.close()          # its process is only worth keeping while someone looks
        self.on_change()

    STREAM_KEPT = 120       # seconds a finished stream stays ready: starting one takes a second or more

    def _take_stream(self, options):
        from . import video
        with self._plock:
            kept, self._ready = self._ready, None
        if kept and kept[0].proc.is_alive():
            kept[0].start(options)
            return kept[0]
        return video.Stream(options)

    def _keep_stream(self, stream):
        """Holds on to one resting stream (or none), for a while."""
        with self._plock:
            old, self._ready = self._ready, (stream, time.monotonic()) if stream else None
        if old:
            old[0].close()
        if stream:
            t = threading.Timer(self.STREAM_KEPT, self._drop_stream, (stream,))
            t.daemon = True
            t.start()

    def _drop_stream(self, stream):
        with self._plock:
            if not self._ready or self._ready[0] is not stream or time.monotonic() - self._ready[1] < self.STREAM_KEPT - 1:
                return
            self._ready = None
        stream.close()

    def _relayed(self, device_id) -> bool:
        """Whether the internet route to this device goes through a relay, which carries very little."""
        d = self.config.devices.get(device_id) or {}
        return bool(self.remote and d.get("remote") and self.remote.relayed(d["remote"]))

    def _screen(self, ch, device_id=None):
        from .screen import Capturer
        if self._capturer is None:
            self._capturer = Capturer()
        ch.sock.settimeout(30)
        last = None
        while True:
            m = json.loads(ch.recv())
            if ch.watcher:
                ch.watcher.heard(m)
            if m.get("t") == "stream":
                if self._stream(ch, m, device_id):
                    return
                ch.send(b'{"t":"novideo"}')           # the phone goes on asking for pictures
                continue
            if m.get("t") != "next":
                continue
            w = int(clamp(int(m.get("w", 1280)), 320, 2560))
            q = int(clamp(int(m.get("q", 60)), 20, 90))
            # Phones that say "wait" accept an unchanged frame: just the cursor, no picture.
            wait = int(clamp(int(m.get("wait", 0)), 0, 1000))
            # The lock screen and UAC prompts are invisible to this process: the helper looks for it.
            if self.agent_eye and self.agent_eye.query():
                shot = self.agent_eye.capture(w, q, int(m.get("m", 0)))
                if shot:
                    cx, cy, fw, fh, mons, jpg = shot
                    if wait and last == jpg:
                        fw, fh, jpg = 0, 0, b""          # unchanged: just the cursor
                    else:
                        last = jpg
                    head = struct.pack(">BHHHHB", M_FRAME, cx, cy, fw, fh, mons)
                    if m.get("v") == 2:
                        head += struct.pack(">H", 0)
                    ch.send(head + jpg)
                    time.sleep(0.12)                      # a lock screen needs no more than eight frames a second
                    continue
            if isinstance(last, bytes):
                last = None                               # back on the ordinary desktop
            try:
                cx, cy, fw, fh, mons, jpg, state, waited = self._capturer.frame(w, q, int(m.get("m", 0)), last if wait else None, wait)
                last = state
            except OSError:
                time.sleep(0.5)
                cx, cy, fw, fh, mons, jpg, last, waited = 65535, 65535, 0, 0, 1, b"", None, 0
            head = struct.pack(">BHHHHB", M_FRAME, cx, cy, fw, fh, mons)
            if m.get("v") == 2:
                # How long it waited for a change, so the phone can tell the network's share of the time.
                head += struct.pack(">H", min(waited, 65535))
            ch.send(head + jpg)

    @staticmethod
    def _view(m):
        """What the phone wants to see, within reason."""
        far, sharp = bool(m.get("far")), bool(m.get("sharp"))
        top = (20 if sharp else 8) if far else (30 if sharp else 20)
        return {"monitor": int(clamp(int(m.get("m", 0)), 0, 15)), "width": int(clamp(int(m.get("w", 1920)), 640, 2560)),
                "sharp": sharp, "top": top * 1_000_000, "fps": 30 if far else 60, "rate": 2_500_000 if far else 12_000_000}

    def _stream(self, ch, m, device_id=None):
        """H.264 for as long as the phone looks. False if this laptop cannot, before anything was sent."""
        from . import video
        from .remote import RELAY_RATE
        far, options = bool(m.get("far")), self._view(m)
        relay = [far and self._relayed(device_id), time.monotonic()]
        if relay[0]:
            options["rate"] = RELAY_RATE
        stream = self._take_stream(options)
        over = threading.Event()
        resting = threading.Event()            # the phone turned to something else, and will be back
        shown = threading.Event()              # the phone has taken the last still picture

        def listen():
            try:
                ch.sock.settimeout(30)
                while True:
                    d = ch.recv()
                    if len(d) == 5 and d[0] == wire.M_ACK:
                        n = int.from_bytes(d[1:], "big")
                        stream.send("ack", n) if n else shown.set()
                        if far and time.monotonic() - relay[1] > 1:      # the direct path may be gone, or be there now
                            was, relay[:] = relay[0], [self._relayed(device_id), time.monotonic()]
                            if relay[0] and not was:
                                stream.send("slower", RELAY_RATE)
                        continue
                    r = json.loads(d)
                    if ch.watcher:
                        ch.watcher.heard(r)
                    if r.get("t") == "view":
                        v = self._view(r)
                        v.pop("rate"), v.pop("fps")
                        view.update(v)
                        stream.send("view", v)
                    elif r.get("t") == "key":
                        stream.send("key")
                    elif r.get("t") == "pause":
                        resting.set()
                        stream.send("pause", "phone")
                        self._look(ch, False)
                    elif r.get("t") == "resume":
                        self._look(ch, True)
                        shown.set()
                        again.set()
                        resting.clear()
                        stream.send("resume")
            except (OSError, WireError, ValueError, TypeError, KeyError, AttributeError):
                pass
            finally:
                over.set()
                stream.send("pause", "phone")       # also wakes the loop below

        again = threading.Event()              # back from a rest: the last still picture has to be sent anew
        view = self._view(m)
        ears = threading.Thread(target=listen, daemon=True, name="syncpad-screen-acks")
        try:
            first, end = None, time.monotonic() + 15
            while first is None and time.monotonic() < end:
                first = stream.get(0.25)
                if first is None and gone(ch.sock):      # closed before its first picture: nobody is watching
                    return True
            if first is None or first[0] == "none":
                return False
            ears.start()
            lost, last = first[0] == "lost", None
            while not over.is_set():
                got = stream.get(0.12 if lost and not resting.is_set() else 5)
                if again.is_set():
                    again.clear()
                    last = None
                if isinstance(got, bytes):
                    lost, last = False, None
                    ch.send(got)
                elif got is None:
                    if lost and not resting.is_set():
                        last = self._still(ch, view, last, shown)
                        if ch.watcher:
                            ch.watcher.lost(last is not None)
                    else:                      # a still screen: show the line is alive, and hear back
                        ch.send(video.HEAD.pack(video.KIND, video.ALIVE, 0, 65535, 65535, 0, 0, 0))
                elif got[0] == "lost":
                    lost = True
                elif got[0] == "none":
                    if not over.is_set():
                        ch.send(b'{"t":"novideo"}')
                        over.wait(3)
                    return True
            return True
        finally:
            if ears.ident:                     # started, so the line is over: nobody else may talk to the stream
                try:
                    ch.sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                ears.join(2)
            if not ears.ident or ears.is_alive() or self._stop or not stream.rest():
                stream.close()
            else:
                self._keep_stream(stream)

    def _still(self, ch, view, last, shown):
        """The lock screen or a UAC prompt as a picture: video cannot see it, the helper can."""
        from . import video
        shot = None
        if self.agent_eye and self.agent_eye.query():
            shot = self.agent_eye.capture(min(view["width"], 1280), 55, view["monitor"])
        if not shot or not shot[5] or (last is not None and not shown.wait(2)):
            return last
        cx, cy, w, h, mons, jpg = shot
        same = jpg == last
        if not same:
            shown.clear()
        ch.send(video.HEAD.pack(video.KIND, video.POINTER_ONLY if same else video.JPEG, 0, cx, cy, w, h, mons) + (b"" if same else jpg))
        return jpg

    # ---- files
    def save_dir(self) -> Path:
        d = self.config.settings.get("save_dir")
        p = Path(d) if d else Path.home() / "Downloads" / "SyncPad"
        p.mkdir(parents=True, exist_ok=True)
        return p

    def _file(self, ch, device_id):
        ch.sock.settimeout(30)
        m = json.loads(ch.recv())
        if m.get("t") == "put":
            path = self.receive(ch, m.get("name", "file"), int(m.get("size", -1)), self.save_dir())
            if m.get("photo"):
                self.notes.arrived(device_id, m["photo"], path)
        elif m.get("t") == "fs":
            ch.sock.settimeout(120)
            try:
                FsSession(ch, self, device_id).serve(m)
            finally:
                self.rights.leave(ch)
        elif m.get("t") == "reply":
            waiting = self.asks.pop(str(m.get("rid")), None)
            if waiting and waiting[0] == device_id:
                r = PhoneReply(ch, m)
                waiting[1].put(r)
                r.finished.wait()
        elif m.get("t") == "p2p":
            self.phones.serve(ch, device_id, m)
        elif m.get("t") == "get":
            self._send_offer(ch, str(m["id"]), device_id)

    def _offered_to(self, t, device_id):
        """With several phones connected, a file goes to one of them: the one it was offered to first."""
        if t.phone is None or t.phone not in self.config.devices:
            t.phone = device_id
        return t.phone == device_id

    def _send_offer(self, ch, oid, device_id):
        path, name, size, t = self.offers[oid]
        if not self._offered_to(t, device_id):
            return
        t.state, t.done = "active", 0
        try:
            def sent(n):
                t.done += n
                if t.cancelled:
                    raise WireError("cancelled")
            ch.send(json.dumps({"t": "go", "name": name, "size": size}).encode())
            if size < 0:                                # a folder, zipped on the way
                n, _ = zip_to(ch, path, sent)
                ch.send(json.dumps({"t": "done", "size": n}).encode())
            else:
                with open(path, "rb") as f:
                    while chunk := f.read(CHUNK):
                        ch.send(bytes([M_DATA]) + chunk)
                        sent(len(chunk))
                ch.send(b'{"t":"done"}')
            # The phone confirms it saved the file. Only then is the offer used up.
            if json.loads(ch.recv()).get("t") != "saved":
                raise WireError("not saved")
        except BaseException:
            if t.cancelled:
                self.offers.pop(oid, None)
                t.note = "Cancelled"
            t.state = "waiting" if Path(path).exists() and not t.cancelled else "failed"
            raise
        self.offers.pop(oid, None)
        t.state = "done"
        self.on_event(f"Sent {name}")

    def forgotten(self, device):
        """What waited for that phone goes to no other."""
        for o in list(self.offers.values()):
            if o[3].phone == device:
                self.withdraw(o[3])

    def withdraw(self, t: Transfer):
        """Not after all: takes back an offer, or stops a transfer that is under way."""
        if t.peer is not None or t.state == "active":
            t.cancelled = True
            return
        for oid, o in list(self.offers.items()):
            if o[3] is t and t.state == "waiting":
                self.offers.pop(oid, None)
                self.transfers.remove(t)

    # ---- asking the phone for its files
    def ask(self, op, timeout=12.0, device=None, **args):
        """device: which phone; otherwise the one that has been connected the longest."""
        live = [s for s in self.all_sessions() if device is None or s.device_id == device and not s.closed]
        if not live:
            raise PhoneSilent("Your phone is not connected" if device is None else "That phone is not connected")
        s, rid, q = live[0], secrets.token_hex(8), queue.Queue(1)
        self.asks[rid] = (s.device_id, q)
        s.send(t="ask", rid=rid, op=op, **args)
        try:
            r = q.get(timeout=timeout)
        except queue.Empty:
            raise PhoneSilent("Your phone did not answer" if device is None else "That phone did not answer") from None
        finally:
            self.asks.pop(rid, None)
        if r.head.get("err"):
            r.close()
            raise PhoneError(str(r.head["err"])[:200])
        return r

    def phone_list(self, path="", device=None):
        with self.ask("list", path=path, device=device) as r:
            return r.head

    def phone_get(self, path, name, size, folder: Path) -> Path:
        t = Transfer(safe_name(name), size, False, "active")
        self.transfers.appendleft(t)
        part = folder / f".{secrets.token_hex(6)}.part"
        try:
            with self.ask("get", path=path) as r:
                t.size = want = int(r.head["size"])
                with open(part, "xb") as f:
                    while (d := r.ch.recv())[:1] == bytes([M_DATA]):
                        f.write(d[1:])
                        t.done += len(d) - 1
                if t.done != want:
                    raise PhoneError("The file did not arrive complete")
            final = self._place(part, folder, t.name)
        except BaseException as e:
            t.state = "failed"
            _drop(part)
            if isinstance(e, (OSError, WireError, KeyError, ValueError)):
                raise PhoneError("The connection dropped") from None
            raise
        t.path, t.state = final, "done"
        return final

    def phone_put(self, file: Path, path):
        size = file.stat().st_size
        t = Transfer(file.name, size, True, "active")
        self.transfers.appendleft(t)
        try:
            with open(file, "rb") as f, self.ask("put", path=path, name=file.name, size=size) as r:
                while chunk := f.read(CHUNK):
                    r.ch.send(bytes([M_DATA]) + chunk)
                    t.done += len(chunk)
                r.ch.send(b'{"t":"done"}')
                if json.loads(r.ch.recv()).get("t") != "saved":
                    raise PhoneError("The phone could not save it")
        except BaseException as e:
            t.state = "failed"
            if isinstance(e, (OSError, WireError, ValueError)):
                raise PhoneError("The connection dropped") from None
            raise
        t.state = "done"

    def receive(self, ch, name, size, folder: Path):
        name = safe_name(name)
        part = folder / f".{secrets.token_hex(6)}.part"
        got = 0
        t = Transfer(name, size, False, "active")
        self.transfers.appendleft(t)
        try:
            with open(part, "xb") as f:
                ch.send(b'{"t":"go"}')
                while size < 0 or got < size:
                    data = ch.recv()
                    if data[:1] != bytes([M_DATA]) or t.cancelled:
                        break
                    f.write(data[1:])
                    got += len(data) - 1
                    t.done = got
            if size >= 0 and got != size or t.cancelled:
                t.note = "Cancelled" if t.cancelled else ""
                raise WireError("short file")
            final = self._place(part, folder, name)
        except BaseException:
            t.state = "failed"
            _drop(part)
            raise
        t.name, t.path, t.state = final.name, final, "done"
        ch.send(json.dumps({"t": "done", "name": final.name}).encode())
        self.on_event(f"Received {final.name}")
        return final

    @staticmethod
    def _place(part: Path, folder: Path, name: str) -> Path:
        stem, dot, ext = name.rpartition(".")
        if not stem:
            stem, dot, ext = name, "", ""
        for i in range(1000):
            target = folder / (name if i == 0 else f"{stem} ({i}){dot}{ext}")
            try:
                patient(os.rename, part, target)     # on Windows this never overwrites
                return target
            except FileExistsError:
                continue
        raise OSError("too many files with that name")

    def offer(self, path: str, device=None) -> bool:
        """A file, or a folder as a zip. device: to that phone, else the first one there is."""
        p = Path(path)
        oid = secrets.token_hex(6)
        name, size = (p.name + ".zip", -1) if p.is_dir() else (p.name, p.stat().st_size)
        t = Transfer(name, size, True, "waiting")
        t.phone = device
        self.offers[oid] = (p, name, size, t)
        self.transfers.appendleft(t)
        live = self.all_sessions()
        for s in live:
            if self._offered_to(t, s.device_id):         # the phone the window names, not every one that is here
                s.send(t="offer", id=oid, name=name, size=size)
        return bool(live)

    # ---- misc services
    def monitors(self):
        now = time.monotonic()
        if now - self._mons[0] > 5 or self._mons[1] is None:
            if isinstance(self.inp, DryInput):
                self._mons = (now, [{"left": 0, "top": 0, "width": 1920, "height": 1080}])
            else:
                from .screen import monitors
                self._mons = (now, monitors())
        return self._mons[1]

    def _clip_changed(self, s):
        self.hist.copied(s)
        if self.config.settings.get("clipsync", True):
            for x in self.all_sessions():
                if x.clipsync and self.rights.allows(x.device_id, "clip"):
                    x.send(t="clip", s=s[:15000])

    def put_clip(self, s, session=None, secret=False):
        self.hist.from_phone(s, session, secret)
        if self.clip and s:
            self.clip.put(s, secret)

    def get_clip(self):
        """(text, whether whoever copied it asked that nothing keeps it)."""
        s = (winclip.get_text() or "")[:15000] if self.clip else ""
        return s, bool(s) and winclip.get_text(skip_secrets=True) is None

    def open(self, value, session=None):
        value = value.strip()
        if not value:
            return
        self.on_event(f"Opening {value}")
        if isinstance(self.inp, DryInput):
            self.inp._rec("open", value)
            return
        try:
            os.startfile(os.path.expandvars(value))
        except OSError as e:
            if session:
                session.send(t="notice", s=f"Could not open {value}: {e.strerror or e}")

    def system(self, action):
        if isinstance(self.inp, DryInput):
            self.inp._rec("sys", action)
        elif action == "lock":
            ctypes.windll.user32.LockWorkStation()
        elif action == "monitor_off":
            ctypes.windll.user32.PostMessageW(0xFFFF, 0x0112, 0xF170, 2)
        elif action == "sleep":
            subprocess.Popen([tool("rundll32.exe"), "powrprof.dll,SetSuspendState", "0,1,0"],
                             creationflags=0x08000000)
