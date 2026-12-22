"""The Laptops tab: arrange screens, pair another laptop, and see who drives whom.

The UI talks only to a `LinkBackend` (below). `FakeBackend` makes it run on
its own:  python -m syncpad.linkui --demo   (add --empty to start unpaired).

Backends may call the listener from any thread; the tab queues events and
handles them on the Tk thread in pump().
"""
from __future__ import annotations

import ctypes
import math
import queue
import random
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from dataclasses import dataclass, field, replace
from typing import Callable, Protocol

from PIL import Image, ImageDraw, ImageFilter, ImageTk

from . import motion
from .layout import Arrangement, Laptop, Monitor, enumerate_monitors
from .motion import Spring, ease_out, mix

BG, S1, S2, S3 = "#0D0E10", "#191B1E", "#22252A", "#30353B"
INK, DIM, ACCENT, ON_ACCENT, WARN = "#F1F3F2", "#8D949A", "#C8F250", "#12150A", "#FFB454"
FONT, SEMI = "Segoe UI", "Segoe UI Semibold"
WAITS = {"Easy": 0, "Normal": 40, "Firm": 120}      # ms at the screen edge before the pointer crosses
SNAP_PX = 24


# ================================================================ backend interface
SEARCHING, CONNECTED, CONTROL, LOCKED, OFFLINE = "searching", "connected", "control", "locked", "offline"


@dataclass
class PeerInfo:
    id: str                              # the peer's host fingerprint
    name: str
    host: str = ""                       # address shown in lists, e.g. "192.168.1.20"
    monitors: list[Monitor] = field(default_factory=list)
    status: str = OFFLINE                # one of the five states above
    paired: bool = False
    rtt_ms: float | None = None
    perms: dict = field(default_factory=dict)   # {"control": bool, "clipboard": bool, "files": "ask"|"yes"|"no"}
    via: str = ""                        # "cable", "lan", "internet", or "" while not connected
    mbps: int = 0                        # speed of the adapter it is reached over, 0 if unknown
    sharing: bool = True                 # this laptop's mouse and keyboard may go there
    viewing: bool = False                # its screen is open in a window here
    denied: bool = False                 # it refused the last time: its person has to allow it
    used_by: bool = False                # its mouse is on this laptop now


@dataclass
class LinkEvent:
    """What a backend tells the UI. kind is one of:

    found      peer=PeerInfo        discovery saw a laptop (repeat to update it)
    status     peer=PeerInfo        a paired laptop's status/monitors changed
    paired     peer=PeerInfo        pairing finished; data=True if B accepted, False if declined
    ask        peer=PeerInfo        files are coming and its permission is "ask"; data=linkbackend.FileAsk -> answer(bool)
    request    peer=PeerInfo        (on B) A asks to pair/control; data=6-digit code -> answer with confirm_pair()
    sas        peer=PeerInfo        (on A) the 6-digit code for a pairing start_pair() began
    code       data={code, seconds, of, anywhere}   the code show_code() asked for, ready to be typed elsewhere
    code_gone  data=why             that code ended: "used", "time", "tries" or "lost" (connection)
    code_failed data=why            the code typed here did not pair, in words for the person
    file_offer peer=PeerInfo        files arriving with "ask" permission; data={id, from, names, count, size}
    forgotten  peer=PeerInfo
    warn       data=str             e.g. "Travel laptop locked, control returned"
    """
    kind: str
    peer: PeerInfo | None = None
    data: object = None


class LinkBackend(Protocol):
    def set_listener(self, cb: Callable[[LinkEvent], None]) -> None: ...
    def local_monitors(self) -> list[Monitor]: ...
    def peers(self) -> list[PeerInfo]: ...                       # paired laptops
    def discover(self) -> None: ...                              # start scanning; results arrive as "found"
    def stop_discover(self) -> None: ...
    def start_pair(self, peer_id: str) -> str: ...               # returns at once; the code follows as a "sas" event
    def cancel_pair(self, peer_id: str) -> None: ...
    def confirm_pair(self, peer_id: str, accept: bool, perms: dict | None = None) -> None: ...   # B's answer
    def connect(self, peer_id: str) -> None: ...
    def release(self) -> None: ...                               # give the cursor back to this laptop, stay connected
    def disconnect(self, peer_id: str | None = None) -> None: ...  # None: every peer; also releases control
    def forget(self, peer_id: str) -> None: ...
    def set_perms(self, peer_id: str, perms: dict) -> None: ...
    def set_layout(self, layout: Arrangement) -> None: ...
    def set_options(self, opts: dict) -> None: ...               # mode, wait_ms, clipboard, files
    def open_window(self, peer_id: str, view_only: bool = False) -> None: ...   # its screen in a window here
    # Optional, looked up with getattr: set_share(id, on), close_window(id), cable(), allow_cable()


class NullBackend:
    """Used until the real link backend exists: shows this laptop's screens, finds nobody."""

    def __init__(self):
        self.cb = lambda e: None

    def set_listener(self, cb):
        self.cb = cb

    def local_monitors(self):
        return enumerate_monitors()

    def peers(self):
        return []

    def discover(self):
        pass

    def stop_discover(self):
        pass

    def start_pair(self, peer_id, intent="share"):
        return "------"

    def cancel_pair(self, peer_id):
        pass

    def confirm_pair(self, peer_id, accept, perms=None):
        pass

    def connect(self, peer_id):
        pass

    def release(self):
        pass

    def disconnect(self, peer_id=None):
        pass

    def forget(self, peer_id):
        pass

    def set_perms(self, peer_id, perms):
        pass

    def set_layout(self, layout):
        pass

    def set_options(self, opts):
        pass

    def open_window(self, peer_id, view_only=False):
        pass


# ================================================================ fake backend
class FakeBackend:
    """Pretends to be a network of laptops, with believable delays."""

    def show_code(self, perms=None, intent=None):
        self._later(1.2, lambda: self.cb(LinkEvent("code", data={"code": "K7QXM-4RPTB", "seconds": 118, "of": 120, "anywhere": True})))

    def type_code(self, code, intent="share"):
        self._later(1.5, lambda: self.cb(LinkEvent("code_failed", data="No laptop is showing this code")))

    def set_code_perms(self, perms): pass
    def cancel_code(self): pass
    def cancel_type(self): pass

    def __init__(self, paired=True):
        self.cb = lambda e: None
        self._peers: dict[str, PeerInfo] = {}
        self._timers: list[threading.Timer] = []
        if paired:
            p = PeerInfo("fp-travel", "Travel laptop", "192.168.1.24",
                         [Monitor("\\\\.\\DISPLAY1", 0, 0, 2880, 1800, 192, True)], CONNECTED, True, 3.1,
                         {"control": True, "clipboard": True, "files": "ask"}, via="lan")
            self._peers[p.id] = p
        self.layout = None
        self.options = {}

    def _later(self, s, fn):
        t = threading.Timer(s, fn)
        t.daemon = True
        t.start()
        self._timers.append(t)

    def set_listener(self, cb):
        self.cb = cb

    def local_monitors(self):
        return enumerate_monitors()

    def peers(self):
        return [p for p in self._peers.values() if p.paired]

    def discover(self):
        found = [PeerInfo("fp-studio", "Studio PC", "192.168.1.31", [Monitor("\\\\.\\DISPLAY1", 0, 0, 3840, 2160, 144, True)]),
                 PeerInfo("fp-surface", "Surface Go", "192.168.1.40", [Monitor("\\\\.\\DISPLAY1", 0, 0, 1920, 1280, 144, True)]),
                 PeerInfo("fp-travel2", "Travel laptop", "192.168.1.24", [Monitor("\\\\.\\DISPLAY1", 0, 0, 2880, 1800, 192, True)])]
        for i, p in enumerate(found):
            if p.id not in self._peers:
                self._later(0.9 + i * 0.8, lambda p=p: self.cb(LinkEvent("found", p)))

    def stop_discover(self):
        pass

    def start_pair(self, peer_id, intent="share"):
        """Like the real backend: "------" at once, the code a moment later as a "sas" event, then "paired"."""
        code = "%06d" % random.randrange(10 ** 6)
        info = next((q for q in self.discover_cache() if q.id == peer_id), None) or PeerInfo(peer_id, "Laptop")
        self._later(0.8, lambda: self.cb(LinkEvent("sas", info, code)))

        def done():
            p = next((q for q in self.discover_cache() if q.id == peer_id), None) or PeerInfo(peer_id, "Laptop")
            p.paired, p.status, p.perms = True, CONNECTED, {"control": True, "clipboard": True, "files": "ask"}
            p.via, p.sharing = "lan", intent == "share"
            self._peers[p.id] = p
            self.cb(LinkEvent("paired", p, True))
        self._later(4.0, done)
        return "------"

    def discover_cache(self):
        return [PeerInfo("fp-studio", "Studio PC", "192.168.1.31", [Monitor("\\\\.\\DISPLAY1", 0, 0, 3840, 2160, 144, True)]),
                PeerInfo("fp-surface", "Surface Go", "192.168.1.40", [Monitor("\\\\.\\DISPLAY1", 0, 0, 1920, 1280, 144, True)]),
                PeerInfo("fp-travel2", "Travel laptop", "192.168.1.24", [Monitor("\\\\.\\DISPLAY1", 0, 0, 2880, 1800, 192, True)])]

    def cancel_pair(self, peer_id):
        pass

    def confirm_pair(self, peer_id, accept, perms=None):
        pass

    def _set(self, pid, status, delay=0.0):
        def go():
            p = self._peers.get(pid)
            if p:
                p.status = status
                self.cb(LinkEvent("status", p))
        self._later(delay, go) if delay else go()

    def connect(self, peer_id):
        self._set(peer_id, SEARCHING)
        self._set(peer_id, CONNECTED, 1.6)

    def release(self):
        for p in list(self._peers.values()):
            if p.status == CONTROL:
                self._set(p.id, CONNECTED)

    def disconnect(self, peer_id=None):
        for pid in ([peer_id] if peer_id else list(self._peers)):
            self._set(pid, OFFLINE)

    def forget(self, peer_id):
        p = self._peers.pop(peer_id, None)
        if p:
            self.cb(LinkEvent("forgotten", p))

    def set_perms(self, peer_id, perms):
        if peer_id in self._peers:
            self._peers[peer_id].perms = dict(perms)

    def set_layout(self, layout):
        self.layout = layout.to_json()

    def set_options(self, opts):
        self.options.update(opts)

    def _change(self, peer_id, **now):
        p = self._peers.get(peer_id)
        if p:
            self._peers[peer_id] = p = replace(p, **now)
            self.cb(LinkEvent("status", p))

    def open_window(self, peer_id, view_only=False):
        self.opened = getattr(self, "opened", []) + [peer_id]
        self._change(peer_id, viewing=True)

    def close_window(self, peer_id):
        self._change(peer_id, viewing=False)

    def set_share(self, peer_id, on):
        self._change(peer_id, sharing=bool(on))

    def cable(self):
        return {"state": "none", "kind": "", "name": "", "mbps": 0, "usb4": True, "blocked": False,
                "ports": {"usb4": True, "ethernet": False, "usb": True}}

    def allow_cable(self):
        return True, "Allowed"


# ================================================================ drawing kit
class Kit:
    """The same drawing helpers ui.App uses, so the tab looks native in it."""

    def __init__(self, root, k):
        self.root, self.k = root, k
        self._images = {}
        self.ticker = motion.Ticker(root)

    def s(self, n):
        return round(n * self.k)

    def shape(self, w, h, r, fill, under=BG, outline=None, ow=1.5, dash=None):
        key = ("shape", round(w), round(h), r, fill, under, outline, ow, dash)
        if key not in self._images:
            m = 4
            pw, ph = max(1, self.s(w)), max(1, self.s(h))
            im = Image.new("RGB", (pw * m, ph * m), under)
            d = ImageDraw.Draw(im)
            rad = self.s(r) * m
            if outline:
                lw = max(1, int(ow * self.k * m))
                d.rounded_rectangle((0, 0, pw * m - 1, ph * m - 1), rad, fill=outline)
                d.rounded_rectangle((lw, lw, pw * m - 1 - lw, ph * m - 1 - lw), max(0, rad - lw), fill=fill)
            else:
                d.rounded_rectangle((0, 0, pw * m - 1, ph * m - 1), rad, fill=fill)
            self._images[key] = ImageTk.PhotoImage(im.resize((pw, ph), Image.Resampling.LANCZOS))
        return self._images[key]

    def text(self, parent, text="", size=10, color=INK, semi=False, **kw):
        return tk.Label(parent, text=text, bg=kw.pop("bg", BG), fg=color, font=(SEMI if semi else FONT, size),
                        justify="left", anchor="w", bd=0, padx=0, pady=0, **kw)

    def button(self, parent, text, cmd, w, h=44, primary=False, under=BG):
        idle, over = (ACCENT, "#D8FA6E") if primary else (S2, S3)
        b = tk.Label(parent, text=text, compound="center", bd=0, bg=under, cursor="hand2",
                     fg=ON_ACCENT if primary else INK, font=(SEMI, 10))
        b.enabled = True
        b.label = text

        def paint(fill):
            b.config(image=self.shape(w, h, 14, fill, under))

        def enable(on, label=None):
            b.enabled = on
            if label:
                b.label = label
            b.config(fg=(ON_ACCENT if primary else INK) if on else DIM, cursor="hand2" if on else "arrow", text=b.label)
            paint(idle if on else S1)

        def press(e):
            # Press: scale to .965 over 60 ms, done by shrinking the image a touch.
            if b.enabled:
                b.config(image=self.shape(w * .965, h * .965, 13.5, S3 if not primary else "#AFD63E", under))
        b.bind("<Enter>", lambda e: b.enabled and paint(over))
        b.bind("<Leave>", lambda e: b.enabled and paint(idle))
        b.bind("<Button-1>", press)
        b.bind("<ButtonRelease-1>", lambda e: b.enabled and (paint(over), cmd()))
        b.enable = enable
        paint(idle)
        return b

    def animate(self, step, ms=200, ease=ease_out):
        """step(0..1) every 8 ms for ms milliseconds (instantly with reduced motion)."""
        if motion.reduced_motion():
            ms = 1
        start = time.perf_counter()

        def tick(dt):
            t = min(1.0, (time.perf_counter() - start) * 1000 / ms)
            try:
                step(ease(t))
            except tk.TclError:
                return False
            return t < 1
        if tick(0):
            self.ticker.add(tick)
        return tick

    def segmented(self, parent, w, h, names, current, on_pick, size=10, under=BG):
        """Pills whose highlight slides to the one picked, like the main tabs."""
        c = tk.Canvas(parent, width=self.s(w), height=self.s(h), bg=under, highlightthickness=0, bd=0, cursor="hand2")
        c.create_image(0, 0, image=self.shape(w, h, h * .3, S1, under), anchor="nw")
        tw = (w - 8) / len(names)
        i = names.index(current) if current in names else 0
        ind = c.create_image(self.s(4 + i * tw), self.s(4), image=self.shape(int(tw), h - 8, (h - 8) * .29, S3, S1), anchor="nw")
        texts = {n: c.create_text(self.s(4 + j * tw + tw / 2), self.s(h / 2), text=n, font=(SEMI, size), fill=INK if n == current else DIM)
                 for j, n in enumerate(names)}
        state = {"cur": current}

        def show(name):
            j = names.index(name)
            x0, x1 = c.coords(ind)[0], self.s(4 + j * tw)
            old = state["cur"]
            state["cur"] = name

            def step(p):
                c.coords(ind, x0 + (x1 - x0) * p, self.s(4))
                for n, t in texts.items():
                    c.itemconfig(t, fill=mix(DIM, INK, p) if n == name else mix(INK, DIM, p) if n == old else DIM)
            self.animate(step, 220)

        def click(e):
            j = min(len(names) - 1, max(0, int((e.x / self.k - 4) // tw)))
            if names[j] != state["cur"]:
                show(names[j])
                on_pick(names[j])
        c.bind("<Button-1>", click)
        c.show = show
        return c

    def switch(self, parent, w, y, label, get, put, under=BG, x=4):
        self.text(parent, label, size=11, bg=under).place(x=self.s(x), y=self.s(y + 8))
        sw = tk.Label(parent, bg=under, bd=0, cursor="hand2")
        sw.place(x=self.s(w - 46), y=self.s(y + 7))

        def frame(pos):
            key = ("switch", round(pos * 8), under)
            if key not in self._images:
                m, pw, ph = 4, self.s(46), self.s(26)
                im = Image.new("RGB", (pw * m, ph * m), under)
                d = ImageDraw.Draw(im)
                q = round(pos * 8) / 8
                d.rounded_rectangle((0, 0, pw * m - 1, ph * m - 1), ph * m // 2, fill=mix(S3, ACCENT, q))
                r = ph * m * .36
                c = ph * m / 2 + (pw * m - ph * m) * q
                d.ellipse((c - r, ph * m / 2 - r, c + r, ph * m / 2 + r), fill=mix(DIM, ON_ACCENT, q))
                self._images[key] = ImageTk.PhotoImage(im.resize((pw, ph), Image.Resampling.LANCZOS))
            sw.config(image=self._images[key])

        def flip(e):
            put(not get())
            on = bool(get())
            self.animate(lambda t: frame(t if on else 1 - t), 180)
        sw.bind("<Button-1>", flip)
        frame(1 if get() else 0)
        return sw

    def modal(self, w, h):
        """A card over the main window, like the update offer."""
        n = tk.Toplevel(self.root)
        n.overrideredirect(True)
        n.attributes("-topmost", True)
        n.configure(bg=S1)
        W, H = self.s(w), self.s(h)
        self.root.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - W) // 2
        y = self.root.winfo_rooty() + max(self.s(40), (self.root.winfo_height() - H) // 2 - self.s(20))
        n.geometry(f"{W}x{H}+{x}+{y}")
        try:
            ctypes.windll.dwmapi.DwmSetWindowAttribute(int(n.frame(), 16), 33, ctypes.byref(ctypes.c_int(2)), 4)   # rounded
        except (OSError, ValueError):
            pass
        # Fade in and rise 10 px.
        n.attributes("-alpha", 0.0)

        def step(p):
            n.attributes("-alpha", p)
            n.geometry(f"+{x}+{y + round((1 - p) * self.s(10))}")
        self.animate(step, 240)
        return n

    def card_image(self, w, h, ring, lift=0.0, fill=S2, under=S1, dashed=False):
        """A monitor card, RGBA so its shadow falls on whatever is under it. lift 0..1."""
        q = round(lift * 6) / 6
        key = ("card", round(w), round(h), ring, q, fill, dashed)
        if key in self._images:
            return self._images[key]
        sc = 1 + 0.03 * q
        pad = self.s(16)
        pw, ph = max(4, self.s(w * sc)), max(4, self.s(h * sc))
        m = 3
        W, H = (pw + 2 * pad) * m, (ph + 2 * pad) * m
        im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        rad = self.s(9) * m
        if q > 0:
            sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            ImageDraw.Draw(sh).rounded_rectangle((pad * m, (pad + self.s(6) * q) * m, (pad + pw) * m, (pad + ph + self.s(6) * q) * m),
                                                 rad, fill=(0, 0, 0, round(150 * q)))
            sh = sh.filter(ImageFilter.GaussianBlur(self.s(8) * m * q))
            im.alpha_composite(sh)
        d = ImageDraw.Draw(im)
        lw = max(2, round(1.6 * self.k * m))
        box = (pad * m, pad * m, (pad + pw) * m - 1, (pad + ph) * m - 1)
        if dashed:
            d.rounded_rectangle(box, rad, fill=None, outline=ring, width=lw)
            # break the outline into dashes by painting gaps
            step = self.s(7) * m
            for x in range(box[0] + rad, box[2] - rad, step * 2):
                d.rectangle((x + step, box[1] - lw, x + 2 * step, box[1] + lw), fill=(0, 0, 0, 0))
                d.rectangle((x + step, box[3] - lw, x + 2 * step, box[3] + lw), fill=(0, 0, 0, 0))
            for y in range(box[1] + rad, box[3] - rad, step * 2):
                d.rectangle((box[0] - lw, y + step, box[0] + lw, y + 2 * step), fill=(0, 0, 0, 0))
                d.rectangle((box[2] - lw, y + step, box[2] + lw, y + 2 * step), fill=(0, 0, 0, 0))
        else:
            d.rounded_rectangle(box, rad, fill=ring)
            d.rounded_rectangle((box[0] + lw, box[1] + lw, box[2] - lw, box[3] - lw), max(0, rad - lw), fill=fill)
        img = ImageTk.PhotoImage(im.resize((pw + 2 * pad, ph + 2 * pad), Image.Resampling.LANCZOS))
        self._images[key] = img
        return img

    def finger(self, size, alpha=1.0, press=0.0):
        """The website's finger: a lime dot in a soft halo."""
        q, pq = round(alpha * 8) / 8, round(press * 4) / 4
        key = ("finger", size, q, pq)
        if key not in self._images:
            m = 4
            S = self.s(size) * m
            im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
            d = ImageDraw.Draw(im)
            c = S / 2
            halo = S * (.30 - .06 * pq)
            d.ellipse((c - halo, c - halo, c + halo, c + halo), fill=(200, 242, 80, round(76 * q)))
            core = S * .085
            d.ellipse((c - core, c - core, c + core, c + core), fill=(200, 242, 80, round(242 * q)))
            im = im.filter(ImageFilter.GaussianBlur(m * .6))
            self._images[key] = ImageTk.PhotoImage(im.resize((self.s(size), self.s(size)), Image.Resampling.LANCZOS))
        return self._images[key]


# ================================================================ status chip
CHIP = {SEARCHING: ("Searching", DIM, DIM, None), CONNECTED: ("Connected", ACCENT, DIM, None),
        CONTROL: ("In control", ON_ACCENT, ON_ACCENT, ACCENT), LOCKED: ("Locked", WARN, WARN, None),
        OFFLINE: ("Offline", S3, DIM, None)}


class Chip:
    """A status chip drawn on a canvas, cross-fading 200 ms between states."""

    def __init__(self, kit, canvas, x, y, state, tags=()):
        self.kit, self.c, self.state = kit, canvas, state
        self.x, self.y = x, y
        self.tags = tags
        self.mix = 1.0
        self.prev = state
        self.items = []
        self.phase = 0.0
        self._draw()

    def _colors(self, st):
        label, dot, fg, pill = CHIP[st]
        return label, dot, fg, pill or S1

    def _draw(self):
        for i in self.items:
            self.c.delete(i)
        k, s = self.kit, self.kit.s
        la, da, fa, pa = self._colors(self.prev)
        lb, db, fb, pb = self._colors(self.state)
        t = self.mix
        dot = mix(da, db, t)
        if self.state == SEARCHING:
            # Breathes once every 1.6 s.
            dot = mix(S3, DIM, .5 + .5 * math.sin(self.phase * 2 * math.pi / 1.6))
        fg, pill = mix(fa, fb, t), mix(pa, pb, t)
        label = lb if t > .5 else la
        width = tkfont.Font(family=SEMI, size=9).measure(label) / k.k + 30
        img = k.shape(width, 22, 11, pill, S1)
        self.items = [self.c.create_image(self.x, self.y, image=img, anchor="w", tags=self.tags)] if pill != S1 else []
        self.items += [self.c.create_oval(self.x + s(9), self.y - s(3.5), self.x + s(16), self.y + s(3.5), fill=dot, outline="", tags=self.tags),
                      self.c.create_text(self.x + s(22), self.y, text=label, anchor="w", font=(SEMI, 9), fill=fg, tags=self.tags)]

    def set(self, state):
        if state == self.state:
            return
        self.prev, self.state, self.mix = self.state, state, 0.0
        t0 = time.perf_counter()

        def tick(dt):
            self.mix = 1.0 if motion.reduced_motion() else min(1.0, (time.perf_counter() - t0) / 0.2)
            self.phase += dt
            try:
                self._draw()
            except tk.TclError:
                return False
            return self.mix < 1 or self.state == SEARCHING
        self.kit.ticker.add(tick)

    def pulse(self):
        if self.state == SEARCHING:
            def tick(dt):
                self.phase += dt
                try:
                    self._draw()
                except tk.TclError:
                    return False
                return self.state == SEARCHING
            self.kit.ticker.add(tick)


# ================================================================ the tab
class LinkTab:
    """Builds into any frame. host needs .root and .k (ui.App has both)."""

    def __init__(self, host, backend: LinkBackend, settings: dict | None = None, on_event=None, save=None):
        self.host, self.backend = host, backend
        self.save = save or (lambda: None)
        self.kit = Kit(host.root, host.k)
        self.s, self.k = self.kit.s, self.kit.k
        self.settings = settings if settings is not None else {}
        self.q: queue.Queue = queue.Queue()
        self.say = on_event or (lambda text: None)
        backend.set_listener(self.q.put)
        self.peers = {p.id: p for p in backend.peers()}
        self.arr = self._load_layout()
        self.page = None
        self.pair = None
        self.dialog = None
        self.toast_w = None
        self.hint_done = bool(self.settings.get("link_hint_done"))

    # ---- model
    def _load_layout(self):
        raw = self.settings.get("link_layout")
        arr = None
        if raw:
            try:
                arr = Arrangement.from_json(raw) if isinstance(raw, str) else Arrangement.from_dict(raw)
            except (ValueError, KeyError, TypeError):
                arr = None
        mons = self.backend.local_monitors()
        local = Laptop("local", "This laptop", mons, local=True)
        if arr is None:
            arr = Arrangement([local])
        else:
            arr.put(local)
        for p in self.peers.values():
            if p.sharing:
                arr.put(Laptop(p.id, p.name, p.monitors or [Monitor("main", 0, 0, 1920, 1080, 96, True)]))
        for l in list(arr.laptops):
            if not l.local and not (l.id in self.peers and self.peers[l.id].sharing):
                arr.remove(l.id)
        return arr

    def _save_layout(self):
        self.settings["link_layout"] = self.arr.to_dict()
        self.save()
        self.backend.set_layout(self.arr)

    # ---- page
    def build(self, parent, w, h):
        self.w, self.h = w, h
        p = self.page = tk.Frame(parent, bg=BG)
        ch = 180 if h < 560 else min(300, h - 310)
        self.ch = ch
        self.canvas = c = tk.Canvas(p, width=self.s(w), height=self.s(ch), bg=BG, highlightthickness=0, bd=0)
        c.place(x=0, y=0)
        c.bind("<ButtonPress-1>", self._press)
        c.bind("<B1-Motion>", self._drag)
        c.bind("<ButtonRelease-1>", self._release)
        c.bind("<Motion>", self._hover)
        y = ch + 8
        self.caption = self.kit.text(p, "", size=9, color=DIM)
        self.caption.place(x=self.s(4), y=self.s(y), width=self.s(w - 8))
        y += 26
        self.kit.switch(p, w, y, "Cross at the screen edge", lambda: str(self.settings.get("link_mode", "edge")).lower() == "edge", self._set_edge)
        y += 44
        self.kit.text(p, "How easily it crosses" if w >= 340 else "Crossing", size=11).place(x=self.s(4), y=self.s(y + 6))
        wait = next((n for n, ms in WAITS.items() if ms == int(self.settings.get("link_wait_ms", 40))), "Normal")
        ww = min(180, w - 90)
        self.wait = self.kit.segmented(p, ww, 34, list(WAITS), wait, self._set_wait, size=9)
        self.wait.place(x=self.s(w - ww), y=self.s(y))
        y += 42
        self.kit.text(p, "Go there · come back" if w >= 340 else "Keys", size=11).place(x=self.s(4), y=self.s(y + 4))
        hk = self.kit.text(p, "Ctrl+Alt+← →   ·   Scroll Lock" if w >= 300 else "Ctrl+Alt+← →", size=9, color=DIM)
        hk.config(anchor="e")
        x0 = 160 if w >= 340 else 60
        hk.place(x=self.s(x0), y=self.s(y + 7), width=self.s(w - x0 - 4))
        y += 34
        self.kit.switch(p, w, y, "Share clipboard", lambda: self.settings.get("link_clip", True), self._set_clip)
        y += 40
        self.kit.switch(p, w, y, "Send files between laptops" if w >= 300 else "Share files", lambda: self.settings.get("link_files", True), self._set_files)
        third = (w - 20) // 3
        self.add_btn = self.kit.button(p, "Add laptop", self.open_pair, third, primary=True)
        self.add_btn.place(x=0, y=self.s(h - 46))
        self.act_btn = self.kit.button(p, "Connect", self._act, third)
        self.act_btn.place(x=self.s(third + 10), y=self.s(h - 46))
        self.win_btn = self.kit.button(p, "View and control" if w >= 360 else "View", self._window, third)
        self.win_btn.place(x=self.s(2 * third + 20), y=self.s(h - 46))
        self.drag = None
        self.springs: dict[str, tuple[Spring, Spring]] = {}
        self.drawn: dict[str, tuple[float, float]] = {}
        self.chips: dict[str, Chip] = {}
        self.glow = 0.0
        self.snapped = []
        self.hover = None
        self._fit()
        self._draw()
        self._buttons()
        if self.peers and not self.hint_done:
            p.after(700, self.ghost_hint)
        return p

    def shown(self):
        pass

    def _fit(self):
        """Chooses the inch-to-pixel scale so everything fits. Not changed during a drag."""
        laps = self.arr.laptops
        bs = [l.bounds() for l in laps]
        x0, y0 = min(b[0] for b in bs), min(b[1] for b in bs)
        x1, y1 = max(b[2] for b in bs), max(b[3] for b in bs)
        if not self.peers:
            lb = self.arr.local.bounds()
            x1 += (lb[2] - lb[0]) * .78 + .6          # room for the "add" placeholder
        pad = 26
        cw, ch = self.s(self.w - 2 * pad), self.s(self.ch - 2 * pad - (30 if len(laps) < 3 else 48))
        self.sc = min(cw / max(1e-6, x1 - x0), ch / max(1e-6, y1 - y0), self.s(16))
        self.ox = (self.s(self.w) - (x1 - x0) * self.sc) / 2 - x0 * self.sc
        self.oy = self.s(pad + 2) + (ch - (y1 - y0) * self.sc) / 2 - y0 * self.sc

    def X(self, inch):
        return self.ox + inch * self.sc

    def Y(self, inch):
        return self.oy + inch * self.sc

    def _draw(self):
        c, s, kit = self.canvas, self.s, self.kit
        c.delete("all")
        self.chips = {}
        c.create_image(0, 0, image=kit.shape(self.w, self.ch, 20, S1), anchor="nw", tags="bg")
        self.cards = {}
        for lap in self.arr.laptops:
            self._draw_laptop(lap)
        if not self.peers:
            lb = self.arr.local.bounds()
            pw, ph = (lb[2] - lb[0]) * .78, (lb[3] - lb[1]) * .78
            cx, cy = self.X(lb[2] + .6 + pw / 2), self.Y(lb[1] + ph / 2)
            img = kit.card_image(pw * self.sc / self.k, ph * self.sc / self.k, S3, dashed=True)
            c.create_image(cx, cy, image=img, tags=("add",))
            c.create_text(cx, cy - s(8), text="+", font=(FONT, 18), fill=DIM, tags=("add", "addt"))
            c.create_text(cx, cy + s(16), text="Add laptop", font=(SEMI, 9), fill=DIM, tags=("add", "addt"))
            c.tag_bind("add", "<Enter>", lambda e: c.itemconfig("addt", fill=INK))
            c.tag_bind("add", "<Leave>", lambda e: c.itemconfig("addt", fill=DIM))
            self.caption.config(text="Pair another laptop to move your mouse and keyboard onto it." if self.w >= 380
                                else "Pair a laptop to share your mouse.")
        else:
            self.caption.config(text="Drag the screens to match your desk. They snap where edges meet." if self.w >= 380
                                else "Drag the screens to match your desk.")
        c.tag_raise("lap")
        self._draw_segments()
        if self.drag:
            c.tag_raise("lap:" + self.drag["id"])

    def _draw_laptop(self, lap):
        c, s, kit = self.canvas, self.s, self.kit
        tag = "lap:" + lap.id
        ring = ACCENT if lap.local else DIM
        lift = self.drag["lift"] if self.drag and self.drag["id"] == lap.id else 0.0
        for m in lap.monitors:
            l, t, r, b = lap.rect(m)
            cx, cy = self.X((l + r) / 2), self.Y((t + b) / 2)
            wpx, hpx = (r - l) * self.sc / self.k, (b - t) * self.sc / self.k
            hov = self.hover == lap.id and not lap.local
            img = kit.card_image(wpx, hpx, ring if not hov else mix(DIM, INK, .5), lift)
            it = c.create_image(cx, cy, image=img, tags=("lap", tag, "card"))
            self.cards[it] = (lap.id, m.id, wpx, hpx, ring)
            f8 = tkfont.Font(family=FONT, size=8)
            room = s(wpx) - s(14)
            if hpx > 30:
                if f8.measure(m.label()) <= room:
                    txt = m.label()
                elif f8.measure(f"{m.w}×{m.h}") <= room and hpx > 44:
                    txt = f"{m.w}×{m.h}\n{m.scale}%"
                else:
                    txt = f"{m.scale}%"
                c.create_text(cx, cy + (s(-2) if m.primary else 0), text=txt, justify="center",
                              font=(FONT, 8 if wpx < 120 else 9), fill=DIM, tags=("lap", tag))
            if m.primary and hpx > 46:
                c.create_oval(cx - s(2.5), cy + s(12), cx + s(2.5), cy + s(17), fill=ring if lap.local else S3, outline="", tags=("lap", tag))
        l, t, r, b = lap.bounds()
        ly = self.Y(b) + s(16)
        name = lap.name if len(lap.name) < 18 else lap.name[:16] + "…"
        if lap.local:
            c.create_text(self.X((l + r) / 2), ly, text=name, font=(SEMI, 9), fill=DIM, tags=("lap", tag))
        else:
            fw = tkfont.Font(family=SEMI, size=9)
            st = self.peers.get(lap.id).status if lap.id in self.peers else OFFLINE
            cw = fw.measure(CHIP[st][0]) + s(30)
            total = fw.measure(name) + s(8) + cw
            mid = self.X((l + r) / 2)
            if total <= (r - l) * self.sc + s(24):
                x0 = mid - total / 2
                c.create_text(x0, ly, text=name, font=(SEMI, 9), fill=INK, anchor="w", tags=("lap", tag))
                cx0, cy0 = x0 + fw.measure(name) + s(8), ly
            else:
                # Narrow: the chip goes under the name.
                c.create_text(mid, ly, text=name, font=(SEMI, 9), fill=INK, tags=("lap", tag))
                cx0, cy0 = mid - cw / 2, ly + s(22)
            self.chips[lap.id] = ch = Chip(kit, c, cx0, cy0, st, tags=("lap", tag))
            ch.pulse()
        self.drawn[lap.id] = (lap.ox, lap.oy)

    def _draw_segments(self):
        c, s = self.canvas, self.s
        c.delete("seg")
        segs = [x for x in self.arr.segments() if x.la < x.lb] if not self.drag else self.snapped
        g = self.glow if self.drag else 0.0
        for sg in segs:
            if sg.edge in ("left", "right"):
                co = (self.X(sg.at), self.Y(sg.lo) + s(4), self.X(sg.at), self.Y(sg.hi) - s(4))
            else:
                co = (self.X(sg.lo) + s(4), self.Y(sg.at), self.X(sg.hi) - s(4), self.Y(sg.at))
            if g > 0:
                c.create_line(*co, width=s(11), fill=mix(S1, ACCENT, .12 * g), capstyle="round", tags="seg")
                c.create_line(*co, width=s(7), fill=mix(S1, ACCENT, .28 * g), capstyle="round", tags="seg")
            c.create_line(*co, width=max(2, s(3)), fill=mix(mix(S1, ACCENT, .9), ACCENT, g), capstyle="round", tags="seg")
        c.tag_raise("seg")

    # ---- dragging
    def _hit(self, e):
        for it in reversed(self.canvas.find_overlapping(e.x, e.y, e.x, e.y)):
            if it in self.cards:
                return self.cards[it][0]
            if "add" in self.canvas.gettags(it):
                return "+add"
        return None

    def _hover(self, e):
        if self.drag:
            return
        h = self._hit(e)
        h = h if h and h != "local" and h != "+add" else None
        self.canvas.config(cursor="fleur" if h else "hand2" if self._hit(e) == "+add" else "")
        if h != self.hover:
            self.hover = h
            self._draw()

    def _press(self, e):
        self._stop_hint()
        lid = self._hit(e)
        if lid == "+add":
            self.open_pair()
            return
        if not lid or lid == "local":
            return
        lap = self.arr.laptop(lid)
        self.drag = {"id": lid, "mx": e.x, "my": e.y, "ox": lap.ox, "oy": lap.oy, "lift": 0.0, "snap": False, "settling": False}
        sx, sy = self.springs.get(lid) or (Spring(lap.ox), Spring(lap.oy))
        sx.snap(lap.ox), sy.snap(lap.oy)
        self.springs[lid] = (sx, sy)
        self.snapped = []
        t0 = time.perf_counter()

        def lift(dt):
            if not self.drag:
                return False
            self.drag["lift"] = 1.0 if motion.reduced_motion() else ease_out(min(1.0, (time.perf_counter() - t0) / 0.12))
            self._redraw_lap(lid)
            return self.drag["lift"] < 1
        self.kit.ticker.add(lift)

    def _drag(self, e):
        d = self.drag
        if not d:
            return
        lid = d["id"]
        lap = self.arr.laptop(lid)
        # Keep it on the canvas.
        b = lap.bounds()
        bw, bh = b[2] - b[0], b[3] - b[1]
        rx = d["ox"] + (e.x - d["mx"]) / self.sc
        ry = d["oy"] + (e.y - d["my"]) / self.sc
        minx, maxx = (0 - self.ox) / self.sc - (b[0] - lap.ox), (self.s(self.w) - self.ox) / self.sc - bw - (b[0] - lap.ox)
        miny, maxy = (0 - self.oy) / self.sc - (b[1] - lap.oy), (self.s(self.ch - 24) - self.oy) / self.sc - bh - (b[1] - lap.oy)
        rx, ry = min(max(rx, minx), maxx), min(max(ry, miny), maxy)
        lap.ox, lap.oy = rx, ry
        nx, ny, segs = self.arr.snap(lid, SNAP_PX * self.k / self.sc)
        snap = bool(segs) and not self._overlapping(lid, nx, ny)
        lap.ox, lap.oy = (nx, ny) if snap else (rx, ry)
        sx, sy = self.springs[lid]
        sx.target, sy.target = lap.ox, lap.oy
        if snap != d["snap"]:
            d["snap"] = snap
            d["settling"] = True
            self.snapped = segs if snap else []
            if snap:
                t0 = time.perf_counter()

                def glow(dt):
                    if not self.drag:
                        return False
                    self.glow = ease_out(min(1.0, (time.perf_counter() - t0) / 0.16))
                    self._draw_segments()
                    return self.glow < 1
                self.glow = 0.0
                self.kit.ticker.add(glow)
            else:
                self.glow = 0.0
        elif snap:
            self.snapped = segs
        if not d["settling"]:
            sx.snap(), sy.snap()
        self._draw_segments()
        self.kit.ticker.add(self._spring_tick)

    def _overlapping(self, lid, x, y):
        lap = self.arr.laptop(lid)
        old = lap.ox, lap.oy
        lap.ox, lap.oy = x, y
        bad = self.arr.overlaps()
        lap.ox, lap.oy = old
        return bad

    def _spring_tick(self, dt):
        moving = False
        for lid, (sx, sy) in list(self.springs.items()):
            if motion.reduced_motion():
                sx.snap(), sy.snap()
            else:
                sx.step(dt), sy.step(dt)
            px, py = self.drawn.get(lid, (sx.value, sy.value))
            dx, dy = (sx.value - px) * self.sc, (sy.value - py) * self.sc
            if abs(dx) + abs(dy) > 0.05:
                try:
                    self.canvas.move("lap:" + lid, dx, dy)
                except tk.TclError:
                    return False
                self.drawn[lid] = (px + dx / self.sc, py + dy / self.sc)
            if sx.done(0.004) and sy.done(0.004):
                if self.drag and self.drag["id"] == lid:
                    self.drag["settling"] = False
            else:
                moving = True
        return moving

    def _redraw_lap(self, lid):
        c = self.canvas
        lap = self.arr.laptop(lid)
        sx, sy = self.springs.get(lid, (Spring(lap.ox), Spring(lap.oy)))
        real = lap.ox, lap.oy
        lap.ox, lap.oy = sx.value, sy.value
        c.delete("lap:" + lid)
        for it in [i for i, v in self.cards.items() if v[0] == lid]:
            del self.cards[it]
        self._draw_laptop(lap)
        lap.ox, lap.oy = real
        c.tag_raise("seg")
        c.tag_raise("lap:" + lid)

    def _release(self, e):
        d = self.drag
        if not d:
            return
        lid = d["id"]
        lap = self.arr.laptop(lid)
        sx, sy = self.springs[lid]
        if self.arr.valid():
            self._save_layout()
            moved = abs(lap.ox - d["ox"]) + abs(lap.oy - d["oy"]) > 1e-3
            if moved:
                self.say("Layout saved")
        else:
            # Spring back to where it was.
            lap.ox, lap.oy = d["ox"], d["oy"]
            sx.target, sy.target = lap.ox, lap.oy
            self.say("Screens need to touch along an edge")
        self.drag = None
        self.snapped = []
        t0 = time.perf_counter()

        def drop(dt):
            p = 1 - ease_out(min(1.0, (time.perf_counter() - t0) / 0.14))
            self._drop_lift = p
            return p > 0
        self.kit.ticker.add(self._spring_tick)

        def settle(dt):
            if self.drag:
                return False
            if all(a.done(0.004) and b.done(0.004) for a, b in self.springs.values()):
                self._draw()
                self._flash_segments()
                return False
            return True
        self.kit.ticker.add(settle)
        self._redraw_lap(lid)

    def _flash_segments(self):
        """After a good drop the shared edge flashes to full lime and settles."""
        t0 = time.perf_counter()
        c = self.canvas

        def step(dt):
            p = min(1.0, (time.perf_counter() - t0) / 0.42)
            g = 1 - ease_out(p)
            c.delete("seg")
            for sg in [x for x in self.arr.segments() if x.la < x.lb]:
                if sg.edge in ("left", "right"):
                    co = (self.X(sg.at), self.Y(sg.lo) + self.s(4), self.X(sg.at), self.Y(sg.hi) - self.s(4))
                else:
                    co = (self.X(sg.lo) + self.s(4), self.Y(sg.at), self.X(sg.hi) - self.s(4), self.Y(sg.at))
                if g > 0.02:
                    c.create_line(*co, width=self.s(11), fill=mix(S1, ACCENT, .14 * g), capstyle="round", tags="seg")
                    c.create_line(*co, width=self.s(7), fill=mix(S1, ACCENT, .3 * g), capstyle="round", tags="seg")
                c.create_line(*co, width=max(2, self.s(3)), fill=mix(mix(S1, ACCENT, .9), ACCENT, g), capstyle="round", tags="seg")
            c.tag_raise("seg")
            return p < 1
        if not motion.reduced_motion():
            self.kit.ticker.add(step)

    # ---- ghost hand
    def ghost_hint(self):
        """A finger drags the other laptop's screens a little, twice, then fades."""
        peers = [l for l in self.arr.laptops if not l.local]
        if not peers or self.drag or motion.reduced_motion() or not self.page:
            return
        lap = peers[-1]
        c, s = self.canvas, self.s
        l, t, r, b = lap.bounds()
        x0, y0 = self.X((l + r) / 2), self.Y((t + b) / 2)
        # Nudge down if there is room under it, else up; out and back, like a hand testing the fit.
        room_below = self.s(self.ch) - (self.Y(b) + s(40))
        dx, dy = 0, (s(22) if room_below > s(22) else -s(22))
        ghost_img = self.kit.card_image((r - l) * self.sc / self.k, (b - t) * self.sc / self.k, mix(S1, ACCENT, .5), dashed=True)
        self._hint = {"t0": time.perf_counter()}
        ghost = c.create_image(x0, y0, image=ghost_img, state="hidden", tags="hint")
        fing = c.create_image(x0, y0, image=self.kit.finger(56), tags="hint")
        self._hint["items"] = (ghost, fing)
        period = 1.9

        def step(dt):
            if not self._hint:
                return False
            t = time.perf_counter() - self._hint["t0"]
            n, u = divmod(t, period)
            if n >= 2:
                c.delete("hint")
                self._hint = None
                self.hint_done = True
                self.settings["link_hint_done"] = True
                self.save()
                return False
            # 0-.18 appear, .18-.3 press, .3-1.15 move out, 1.15-1.35 lift, 1.35-1.9 fade
            if u < .18:
                a, pr, mv = u / .18, 0, 0
            elif u < .3:
                a, pr, mv = 1, (u - .18) / .12, 0
            elif u < .8:
                a, pr, mv = 1, 1, ease_out((u - .3) / .5)
            elif u < 1.3:
                a, pr, mv = 1, 1, 1 - ease_out((u - .8) / .5)
            elif u < 1.45:
                a, pr, mv = 1, 1 - (u - 1.3) / .15, 0
            else:
                a, pr, mv = max(0, 1 - (u - 1.45) / .35), 0, 0
            try:
                c.itemconfig(fing, image=self.kit.finger(56, a, pr))
                c.coords(fing, x0 + dx * mv, y0 + dy * mv)
                c.itemconfig(ghost, state="normal" if pr > 0 else "hidden")
                c.coords(ghost, x0 + dx * mv, y0 + dy * mv)
                c.tag_raise("hint")
            except tk.TclError:
                return False
            return True
        self.kit.ticker.add(step)

    def _stop_hint(self):
        if getattr(self, "_hint", None):
            self._hint = None
            self.canvas.delete("hint")

    # ---- controls
    def _set_edge(self, on):
        self.settings["link_mode"] = "edge" if on else "hotkey"
        self.save()
        self.backend.set_options({"mode": self.settings["link_mode"]})
        self.say("Move the pointer past the edge of this screen to use the other laptop" if on
                 else "Ctrl+Alt+← → goes to the other laptop, Scroll Lock comes back")

    def _set_wait(self, name):
        self.settings["link_wait_ms"] = WAITS[name]
        self.save()
        self.backend.set_options({"wait_ms": WAITS[name]})

    def _set_clip(self, on):
        self.settings["link_clip"] = on
        self.save()
        self.backend.set_options({"clipboard": on})

    def _set_files(self, on):
        self.settings["link_files"] = on
        self.save()
        self.backend.set_options({"files": on})

    def _main_peer(self):
        return next(iter(self.peers.values()), None)

    def _buttons(self):
        if getattr(self, "win_btn", None) is not None:
            self.win_btn.enable(any(q.paired for q in self.peers.values()))
        p = self._main_peer()
        if not p:
            self.act_btn.enable(False, "Connect")
        elif p.status == CONTROL:
            self.act_btn.enable(True, "Release")
        elif p.status in (CONNECTED, LOCKED):
            self.act_btn.enable(True, "Disconnect")
        elif p.status == SEARCHING:
            self.act_btn.enable(True, "Stop")
        else:
            self.act_btn.enable(True, "Connect")

    def _act(self):
        p = self._main_peer()
        if not p:
            return
        if p.status == OFFLINE:
            self.backend.connect(p.id)
        elif p.status == CONTROL:
            self.backend.release()
        else:
            self.backend.disconnect(p.id)

    def open_window(self, peer_id):
        """View and control: that laptop's screen in a window here."""
        p = self.peers.get(peer_id)
        try:
            self.backend.open_window(peer_id)
            self.say(f"Opening {p.name if p else 'the laptop'}'s screen")
        except Exception as e:
            self.toast(f"Could not open the window: {e}")

    def _window(self):
        """One paired laptop opens at once; with more, a menu asks which."""
        paired = [q for q in self.peers.values() if q.paired]
        if len(paired) == 1:
            self.open_window(paired[0].id)
        elif paired:
            m = tk.Menu(self.page, tearoff=0)
            for q in paired:
                m.add_command(label=f"Open {q.name}", command=lambda i=q.id: self.open_window(i))
            b = self.win_btn
            try:
                m.tk_popup(b.winfo_rootx(), b.winfo_rooty() - self.s(28 * len(paired)))
            finally:
                m.grab_release()

    # ---- events
    def pump(self):
        try:
            while True:
                self.handle(self.q.get_nowait())
        except queue.Empty:
            pass

    def handle(self, e: LinkEvent):
        if e.kind == "found":
            if self.pair:
                self.pair.found(e.peer)
        elif e.kind == "paired":
            if e.data:
                self.peers[e.peer.id] = e.peer
                if e.peer.sharing:
                    self.arr.put(Laptop(e.peer.id, e.peer.name, e.peer.monitors or [Monitor("main", 0, 0, 1920, 1080, 96, True)]))
                self._save_layout()
            if self.pair:
                self.pair.paired(e.peer, bool(e.data))
        elif e.kind == "status":
            old = self.peers.get(e.peer.id)
            self.peers[e.peer.id] = e.peer
            if old and old.monitors != e.peer.monitors and e.peer.monitors and e.peer.sharing:
                self.arr.put(Laptop(e.peer.id, e.peer.name, e.peer.monitors))
                self._rebuild_canvas()
            elif e.peer.id in self.chips:
                self.chips[e.peer.id].set(e.peer.status)
            if old and old.status != LOCKED and e.peer.status == LOCKED:
                self.toast(f"{e.peer.name} locked, control returned")
            self._buttons()
        elif e.kind == "forgotten":
            self.peers.pop(e.peer.id, None)
            self.arr.remove(e.peer.id)
            self._save_layout()
            self._rebuild_canvas()
        elif e.kind == "request":
            self.permission(e.peer, str(e.data))
        elif e.kind == "sas":
            if self.pair:
                self.pair.set_code(e.peer, str(e.data))
        elif e.kind == "warn":
            self.toast(str(e.data))
        elif e.kind == "ask":
            self.ask_files(e.peer, e.data)

    def _rebuild_canvas(self):
        if not self.page:
            return
        self._fit()
        self.springs.clear()
        self._draw()
        self._buttons()

    # ---- toasts
    def toast(self, text, color=WARN):
        """A warning card that rises from the bottom of the window and leaves after 4 s."""
        root = self.kit.root
        if self.toast_w:
            try:
                self.toast_w.destroy()
            except tk.TclError:
                pass
        w = min(self.w, 380)
        f = self.toast_w = tk.Canvas(root, width=self.s(w), height=self.s(38), bg=BG, highlightthickness=0, bd=0)
        f.create_image(0, 0, image=self.kit.shape(w, 38, 12, S2, BG), anchor="nw")
        f.create_image(self.s(16), self.s(11), image=self.kit.shape(4, 16, 2, color, S2), anchor="nw")
        f.create_text(self.s(32), self.s(19), text=text, anchor="w", font=(FONT, 10), fill=INK, width=self.s(w - 44))
        root.update_idletasks()
        rw, rh = root.winfo_width(), root.winfo_height()
        x = (rw - self.s(w)) // 2
        y1 = rh - self.s(38 + 6)
        y0 = y1 + self.s(14)
        self.kit.animate(lambda p: f.place(x=x, y=round(y0 + (y1 - y0) * p)), 280)

        def leave():
            if self.toast_w is not f:
                return

            def step(p):
                f.place(x=x, y=round(y1 + (rh - y1) * p * p))
                if p >= 1:
                    f.destroy()
            self.kit.animate(step, 260, ease=lambda t: t)
        root.after(4000, leave)

    def ask_files(self, peer: PeerInfo, ask):
        """A card in the screen's corner, shown even with the window closed: may these files come in?"""
        kit, s = self.kit, self.s
        W, H = 340, 118
        n = tk.Toplevel(kit.root)
        n.overrideredirect(True)
        n.attributes("-topmost", True)
        n.configure(bg=S1)
        sw, sh = n.winfo_screenwidth(), n.winfo_screenheight()
        n.geometry(f"{s(W)}x{s(H)}+{sw - s(W) - s(16)}+{sh - s(H) - s(64)}")
        tk.Frame(n, bg=ACCENT).place(x=0, y=0, width=s(4), relheight=1)
        kit.text(n, f"{peer.name} is sending files", 11, semi=True, bg=S1).place(x=s(18), y=s(12))
        kit.text(n, ask.summary(), size=9, color=DIM, bg=S1, wraplength=s(W - 36)).place(x=s(18), y=s(38), width=s(W - 36))

        def answer(ok):
            ask.answer(ok)
            try:
                n.destroy()
            except tk.TclError:
                pass
            self.say(f"Receiving files from {peer.name}" if ok else "Declined")
        half = (W - 46) // 2
        kit.button(n, "Decline", lambda: answer(False), half, h=36, under=S1).place(x=s(18), y=s(H - 48))
        kit.button(n, "Accept", lambda: answer(True), half, h=36, primary=True, under=S1).place(x=s(28 + half), y=s(H - 48))
        n.after(int(1000 * 58), lambda: answer(False) if n.winfo_exists() else None)
        return n

    # ---- pairing (on A)
    def open_pair(self):
        if self.pair and self.pair.alive():
            return
        self.pair = PairFlow(self)

    # ---- permission (on B)
    def permission(self, peer: PeerInfo, code: str):
        if self.dialog:
            try:
                self.dialog.destroy()
            except tk.TclError:
                pass
        kit, s = self.kit, self.s
        W, H = 400, 420
        n = self.dialog = kit.modal(W, H)
        tk.Frame(n, bg=ACCENT).place(x=0, y=0, width=s(5), relheight=1)
        kit.text(n, f"{peer.name} wants to pair", 15, semi=True, bg=S1).place(x=s(28), y=s(22))
        kit.text(n, "Check that this code matches the one on the other laptop.", color=DIM, bg=S1,
                 wraplength=s(340)).place(x=s(28), y=s(56), width=s(344))
        kit.text(n, f"{code[:3]} {code[3:]}", 30, semi=True, bg=S1).place(x=s(28), y=s(92))
        perms = {"control": False, "clipboard": True, "files": True}
        y = 160
        for key, label in (("control", "Can control this laptop"), ("clipboard", "Share clipboard"), ("files", "Ask before receiving files")):
            kit.switch(n, W - 28, y, label, lambda k=key: perms[k], lambda v, k=key: perms.__setitem__(k, v), under=S1, x=28)
            y += 44
        kit.text(n, "Turn on the first one to see and use this laptop from there. You can change this later.", size=9, color=DIM, bg=S1,
                 wraplength=s(340)).place(x=s(28), y=s(298), width=s(344))

        def answer(ok):
            self.backend.confirm_pair(peer.id, ok, {"control": perms["control"], "clipboard": perms["clipboard"],
                                                    "files": "ask" if perms["files"] else "yes"} if ok else None)
            n.destroy()
            self.dialog = None
            self.say(f"Paired with {peer.name}" if ok else "Declined")
        kit.button(n, "Deny", lambda: answer(False), 160, under=S1).place(x=s(28), y=s(H - 74))
        kit.button(n, "Allow", lambda: answer(True), 176, primary=True, under=S1).place(x=s(196), y=s(H - 74))

    def close(self):
        self.kit.ticker.cancel()
        for wdg in (self.pair and self.pair.win, self.dialog):
            try:
                if wdg:
                    wdg.destroy()
            except tk.TclError:
                pass


# ================================================================ add-laptop flow
class PairFlow:
    """Three cards in a modal: install, pick, match the code."""

    W, H = 420, 470

    def __init__(self, tab: LinkTab):
        self.tab, self.kit, self.s = tab, tab.kit, tab.s
        kit, s = self.kit, self.s
        self.win = n = kit.modal(self.W, self.H)
        n.bind("<Escape>", lambda e: self.cancel())
        tk.Frame(n, bg=ACCENT).place(x=0, y=0, width=s(5), relheight=1)
        self.dots = tk.Canvas(n, width=s(60), height=s(10), bg=S1, highlightthickness=0, bd=0)
        self.dots.place(x=s(self.W - 84), y=s(30))
        close = kit.text(n, "✕", 11, color=DIM, bg=S1, cursor="hand2")
        close.place(x=s(self.W - 30), y=s(22))
        close.bind("<Enter>", lambda e: close.config(fg=INK))
        close.bind("<Leave>", lambda e: close.config(fg=DIM))
        close.bind("<Button-1>", lambda e: self.cancel())
        self.body = tk.Frame(n, bg=S1)
        self.body.place(x=s(5), y=s(56), width=s(self.W - 5), height=s(self.H - 56))
        self.step = -1
        self.page = None
        self.peer = None
        self.rows = {}
        self.found_list = []
        self._dot_pos = 0.0
        self.go(0)

    def alive(self):
        try:
            return bool(self.win.winfo_exists())
        except tk.TclError:
            return False

    def cancel(self):
        if self.step == 2 and self.peer:
            self.tab.backend.cancel_pair(self.peer.id)
        self.tab.backend.stop_discover()
        try:
            self.win.destroy()
        except tk.TclError:
            pass

    def _dots(self, to):
        a = self._dot_pos

        def step(p):
            self._dot_pos = a + (to - a) * p
            c, s = self.dots, self.s
            c.delete("all")
            x = 0
            for i in range(3):
                wgt = max(0.0, 1 - abs(self._dot_pos - i))
                w = 6 + 14 * wgt
                c.create_image(s(x), s(2), image=self.kit.shape(w, 6, 3, mix(S3, ACCENT, wgt), S1), anchor="nw")
                x += w + 6
        self.kit.animate(step, 280)

    def go(self, i):
        """Slides the current card out to the left and the next in from the right."""
        old = self.page
        fwd = i > self.step
        self.step = i
        self._dots(i)
        new = [self._install, self._pick, self._code][i]()
        W = self.s(self.W - 5)
        d = self.s(28) * (1 if fwd else -1)

        def step(p):
            new.place(x=round(d * (1 - p)), y=0, width=W, relheight=1)
            if old:
                if p >= 1:
                    old.destroy()
                else:
                    old.place(x=round(-d * p * 2), y=0, width=W, relheight=1)
        new.place(x=d, y=0, width=W, relheight=1)
        new.lift()
        self.page = new
        self.kit.animate(step, 300)

    def _frame(self):
        return tk.Frame(self.body, bg=S1)

    # card 1
    def _install(self):
        kit, s = self.kit, self.s
        f = self._frame()
        kit.text(f, "Add a laptop", 16, semi=True, bg=S1).place(x=s(23), y=s(0))
        kit.text(f, "Install SyncPad on both laptops and keep them on the same network. Then this one can move its "
                    "mouse and keyboard onto the other.", color=DIM, bg=S1, wraplength=s(360)).place(x=s(23), y=s(38), width=s(370))
        c = tk.Canvas(f, width=s(370), height=s(170), bg=S1, highlightthickness=0, bd=0)
        c.place(x=s(23), y=s(110))
        # Two laptops and a pulse running between them.
        for cx, ring in ((96, ACCENT), (274, DIM)):
            c.create_image(s(cx), s(70), image=kit.card_image(124, 80, ring, under=S1))
            c.create_image(s(cx), s(122), image=kit.shape(150, 8, 4, S3, S1))
        dot = c.create_oval(0, 0, 0, 0, fill=ACCENT, outline="")
        t0 = time.perf_counter()

        def run(dt):
            try:
                u = ((time.perf_counter() - t0) / 1.6) % 1
                x = s(164 + 42 * ease_out(u))
                r = s(4)
                c.coords(dot, x - r, s(70) - r, x + r, s(70) + r)
                c.itemconfig(dot, fill=mix(S1, ACCENT, min(1, 4 * min(u, 1 - u) * 1.6)))
                return f.winfo_exists() and not motion.reduced_motion()
            except tk.TclError:
                return False
        self.kit.ticker.add(run)
        kit.text(f, "Get it at syncpad.app on the other laptop", size=9, color=DIM, bg=S1).place(x=s(23), y=s(292))
        kit.button(f, "Cancel", self.cancel, 150, under=S1).place(x=s(23), y=s(self.H - 56 - 74))
        kit.button(f, "Next", lambda: self.go(1), 200, primary=True, under=S1).place(x=s(183), y=s(self.H - 56 - 74))
        return f

    # card 2
    def _pick(self):
        kit, s = self.kit, self.s
        f = self._frame()
        kit.text(f, "Pick the other laptop", 16, semi=True, bg=S1).place(x=s(23), y=0)
        self.scan_line = kit.text(f, "Looking on this network…", color=DIM, bg=S1)
        self.scan_line.place(x=s(23), y=s(38), width=s(370))
        self.list = c = tk.Canvas(f, width=s(370), height=s(260), bg=S1, highlightthickness=0, bd=0)
        c.place(x=s(23), y=s(76))
        self.rows = {}
        self.found_list = []
        self._shimmer_t0 = time.perf_counter()
        self.kit.ticker.add(self._shimmer)
        c.bind("<Motion>", self._list_hover)
        c.bind("<Leave>", lambda e: self._list_hover(None))
        c.bind("<ButtonRelease-1>", self._list_click)
        self._hover_row = None
        kit.button(f, "Back", lambda: self.go(0), 150, under=S1).place(x=s(23), y=s(self.H - 56 - 74))
        self.tab.backend.discover()
        return f

    def _row_y(self, i):
        return i * 62

    def _shimmer(self, dt):
        """Placeholder rows with a soft band sweeping across while nothing is found yet."""
        c, s = self.list, self.s
        try:
            if not c.winfo_exists():
                return False
        except tk.TclError:
            return False
        c.delete("ph")
        n = len(self.found_list)
        if n >= 3:
            return False
        u = ((time.perf_counter() - self._shimmer_t0) / 1.4) % 1
        for i in range(n, min(3, n + 2)):
            y = self._row_y(i)
            c.create_image(0, s(y), image=self.kit.shape(370, 54, 14, S2, S1), anchor="nw", tags="ph")
            # the sweep: a brighter strip moving left to right across each bar
            for (bx, by, bw) in ((20, 16, 120), (20, 34, 80)):
                c.create_image(s(bx), s(y + by), image=self.kit.shape(bw, 7, 3.5, S3, S2), anchor="nw", tags="ph")
                bandx = bx - 40 + (bw + 80) * ((u + i * .12) % 1)
                lo, hi = max(bx, bandx), min(bx + bw, bandx + 40)
                if hi - lo > 4:
                    c.create_image(s(lo), s(y + by), image=self.kit.shape(hi - lo, 7, 3.5, "#3B4148", S3), anchor="nw", tags="ph")
        return not motion.reduced_motion() or n == 0

    def found(self, peer: PeerInfo):
        if not self.alive() or self.step != 1:
            return
        if any(p.id == peer.id for p in self.found_list):
            return
        self.found_list.append(peer)
        i = len(self.found_list) - 1
        c, s = self.list, self.s
        y = s(self._row_y(i))
        tag = f"row{i}"
        items = [c.create_image(0, y, image=self.kit.shape(370, 54, 14, S2, S1), anchor="nw", tags=(tag, "row")),
                 c.create_text(s(20), y + s(19), text=peer.name, anchor="w", font=(SEMI, 11), fill=S2, tags=(tag, "row", tag + "t")),
                 c.create_text(s(20), y + s(38), text=peer.host + ("   ·   " + peer.monitors[0].label() if peer.monitors else ""),
                               anchor="w", font=(FONT, 9), fill=S2, tags=(tag, "row", tag + "d")),
                 c.create_text(s(348), y + s(27), text="›", anchor="e", font=(FONT, 16), fill=S2, tags=(tag, "row", tag + "a"))]
        self.rows[tag] = (peer, items)
        self.scan_line.config(text=f"Found {len(self.found_list)}. Still looking…")

        def step(p):
            c.itemconfig(tag + "t", fill=mix(S2, INK, p))
            c.itemconfig(tag + "d", fill=mix(S2, DIM, p))
            c.itemconfig(tag + "a", fill=mix(S2, DIM, p))
            c.coords(items[0], 0, y + s(8) * (1 - p))
        self.kit.animate(step, 320)
        c.tag_raise("row")

    def _row_at(self, e):
        if e is None:
            return None
        i = int((e.y / self.k_()) // 62)
        tag = f"row{i}"
        return tag if tag in self.rows and (e.y / self.k_()) - i * 62 < 54 else None

    def k_(self):
        return self.kit.k

    def _list_hover(self, e):
        tag = self._row_at(e)
        if tag == self._hover_row:
            return
        c = self.list
        if self._hover_row in self.rows:
            c.itemconfig(self.rows[self._hover_row][1][0], image=self.kit.shape(370, 54, 14, S2, S1))
            c.itemconfig(self._hover_row + "a", fill=DIM)
        self._hover_row = tag
        if tag:
            c.itemconfig(self.rows[tag][1][0], image=self.kit.shape(370, 54, 14, S3, S1))
            c.itemconfig(tag + "a", fill=ACCENT)
        c.config(cursor="hand2" if tag else "")

    def _list_click(self, e):
        tag = self._row_at(e)
        if tag:
            self.peer = self.rows[tag][0]
            self.tab.backend.stop_discover()
            self.code = self.tab.backend.start_pair(self.peer.id)
            self.go(2)

    # card 3
    def _code(self):
        kit, s = self.kit, self.s
        f = self._frame()
        kit.text(f, "Match the code", 16, semi=True, bg=S1).place(x=s(23), y=0)
        kit.text(f, f"The same six digits are showing on {self.peer.name}. If they match, confirm there.",
                 color=DIM, bg=S1, wraplength=s(360)).place(x=s(23), y=s(38), width=s(370))
        self.digits = c = tk.Canvas(f, width=s(370), height=s(120), bg=S1, highlightthickness=0, bd=0)
        c.place(x=s(23), y=s(112))
        code = self.code
        self.digit_items = []
        x = 0
        for i, ch in enumerate(code):
            if i == 3:
                x += 18
            c.create_image(s(x), s(10), image=kit.shape(52, 72, 14, S2, S1), anchor="nw", tags="box")
            self.digit_items.append(c.create_text(s(x + 26), s(46), text=ch, font=(SEMI, 30), fill=S2))
            x += 58
        for i, it in enumerate(self.digit_items):
            # Digits arrive one after another.
            self.win.after(60 * i, lambda it=it: self.kit.animate(lambda p, it=it: c.itemconfig(it, fill=mix(S2, INK, p)), 260))
        self.wait_line = kit.text(f, f"Waiting for {self.peer.name}", color=DIM, bg=S1)
        self.wait_line.place(x=s(23), y=s(252), width=s(370))
        t0 = time.perf_counter()

        def dots(dt):
            try:
                if not f.winfo_exists() or self.step != 2 or getattr(self, "_done", False):
                    return False
                n = int((time.perf_counter() - t0) / .4) % 4
                self.wait_line.config(text=f"Waiting for {self.peer.name} to confirm" + "." * n)
                return True
            except tk.TclError:
                return False
        self._done = False
        self.kit.ticker.add(dots)
        kit.button(f, "Cancel", self.cancel, 150, under=S1).place(x=s(23), y=s(self.H - 56 - 74))
        return f

    def set_code(self, peer: PeerInfo, code: str):
        """The 6-digit code arrived (start_pair returns before it is known)."""
        if not self.alive() or not self.peer or peer.id != self.peer.id:
            return
        self.code = code
        for it, ch in zip(getattr(self, "digit_items", []), code):
            try:
                self.digits.itemconfig(it, text=ch)
            except tk.TclError:
                return

    def paired(self, peer: PeerInfo, ok: bool):
        if not self.alive() or self.step != 2:
            return
        self._done = True
        c = self.digits
        if ok:
            self.kit.animate(lambda p: [c.itemconfig(it, fill=mix(INK, ACCENT, p)) for it in self.digit_items], 260)
            self.wait_line.config(text=f"Paired with {peer.name}", fg=ACCENT)

            def finish():
                self.cancel()
                self.tab._rebuild_canvas()
                self.tab.say(f"Paired with {peer.name}. Drag its screens to where it sits.")
                self.tab.hint_done = False
                self.tab.page.after(400, self.tab.ghost_hint)
            self.win.after(900, finish)
        else:
            self.kit.animate(lambda p: [c.itemconfig(it, fill=mix(INK, WARN, p)) for it in self.digit_items], 260)
            self.wait_line.config(text=f"Declined on {peer.name}", fg=WARN)


# ================================================================ standalone demo
class _DemoHost:
    def __init__(self, root):
        self.root = root
        self.k = root.winfo_fpixels("1i") / 96


def demo(argv):
    """python -m syncpad.linkui --demo [--empty] [--shots DIR]"""
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except (OSError, AttributeError):
        pass
    root = tk.Tk()
    root.withdraw()
    host = _DemoHost(root)
    k = host.k
    root.title("SyncPad")
    root.configure(bg=BG)
    root.option_add("*Label.padX", 0)
    W, H, PAD = 400, 700, 20
    root.geometry(f"{round(W * k)}x{round(H * k)}+{round(80 * k)}+{round(60 * k)}")
    backend = FakeBackend(paired="--empty" not in argv)
    event = tk.Label(root, bg=BG, fg=DIM, font=(FONT, 9), anchor="w")
    say = lambda t: event.config(text=t)
    tab = LinkTab(host, backend, {}, on_event=say)
    kit = tab.kit
    kit.text(root, "SyncPad", size=18, semi=True).place(x=kit.s(PAD + 2), y=kit.s(16))
    dot = tk.Label(root, bg=BG, bd=0, image=kit.shape(9, 9, 4.5, ACCENT))
    dot.place(x=kit.s(PAD + 4), y=kit.s(58))
    kit.text(root, "Travel laptop connected" if tab.peers else "No laptop paired yet", color=DIM).place(x=kit.s(PAD + 22), y=kit.s(52))
    tabs = kit.segmented(root, W - 2 * PAD, 46, ("Share", "Phone", "Laptops", "Pair", "Settings"), "Laptops", lambda n: None)
    tabs.place(x=kit.s(PAD), y=kit.s(96))
    body = tk.Frame(root, bg=BG)
    pw, ph = W - 2 * PAD, H - 164 - 46
    body.place(x=kit.s(PAD), y=kit.s(164), width=kit.s(pw), height=kit.s(ph))
    tab.build(body, pw, ph).place(x=0, y=0, relwidth=1, relheight=1)
    event.place(x=kit.s(PAD + 4), y=kit.s(H - 34), width=kit.s(W - 2 * PAD - 8))
    root.update_idletasks()
    try:
        hwnd = int(root.frame(), 16)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(ctypes.c_int(1)), 4)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(ctypes.c_int(0x00100E0D)), 4)
    except (OSError, ValueError):
        pass
    root.deiconify()

    def loop():
        tab.pump()
        root.after(60, loop)
    loop()
    states = [SEARCHING, CONNECTED, CONTROL, LOCKED, OFFLINE]

    def cycle(e=None, to=None):
        import dataclasses
        p = tab._main_peer()
        if p:
            st = to or states[(states.index(p.status) + 1) % len(states)]
            q = dataclasses.replace(p, status=st)
            backend._peers[q.id] = q
            backend.cb(LinkEvent("status", q))
    root.bind("s", cycle)
    root.bind("p", lambda e: backend.cb(LinkEvent("request", PeerInfo("fp-desk", "Desk PC", "192.168.1.10"), "482913")))
    root.bind("w", lambda e: backend.cb(LinkEvent("warn", data="Can't control an admin window on Travel laptop")))
    root.bind("a", lambda e: tab.open_pair())
    root.bind("h", lambda e: tab.ghost_hint())

    if "--shots" in argv:
        out = argv[argv.index("--shots") + 1]
        _shots(root, tab, backend, out, cycle)
    root.mainloop()


def _shots(root, tab, backend, out, cycle):
    """Walks through the UI and saves window screenshots for review."""
    import os
    os.makedirs(out, exist_ok=True)
    root.attributes("-topmost", True)
    root.lift()

    def grab(name, win=None):
        """PrintWindow renders the window itself, so other windows on top don't matter."""
        w = win or root
        if root.state() != "normal":
            root.state("normal")
        w.update()
        u, g = ctypes.windll.user32, ctypes.windll.gdi32
        hwnd = int(w.frame(), 16) if win is None else int(w.frame(), 16)
        from ctypes import wintypes
        rc = wintypes.RECT()
        u.GetWindowRect(hwnd, ctypes.byref(rc))
        W, H = rc.right - rc.left, rc.bottom - rc.top
        hdc = u.GetWindowDC(hwnd)
        mdc = g.CreateCompatibleDC(hdc)
        bmp = g.CreateCompatibleBitmap(hdc, W, H)
        g.SelectObject(mdc, bmp)
        u.PrintWindow(hwnd, mdc, 2)
        buf = ctypes.create_string_buffer(W * H * 4)
        bi = (ctypes.c_uint32 * 10)(40, W, (-H) & 0xFFFFFFFF, 1 | (32 << 16), 0, 0, 0, 0, 0, 0)
        g.GetDIBits(mdc, bmp, 0, H, buf, bi, 0)
        g.DeleteObject(bmp), g.DeleteDC(mdc), u.ReleaseDC(hwnd, hdc)
        Image.frombuffer("RGBA", (W, H), buf, "raw", "BGRA", 0, 1).convert("RGB").save(os.path.join(out, name + ".png"))

    c = tab.canvas
    steps = []
    at = 0

    def add(ms, fn):
        nonlocal at
        at += ms
        steps.append((at, fn))

    def peer_card_center():
        for it, v in tab.cards.items():
            if v[0] != "local":
                x, y = c.coords(it)
                return int(x), int(y)
        return None

    def ev(kind, x, y):
        class E:
            pass
        e = E()
        e.x, e.y = x, y
        return e

    drag = {}

    def drag_start():
        p = peer_card_center()
        if p:
            drag["p"] = p
            tab._press(ev("p", *p))

    def drag_to(dx, dy):
        p = drag.get("p")
        if p:
            tab._drag(ev("m", p[0] + dx, p[1] + dy))

    def drag_end(dx, dy):
        p = drag.get("p")
        if p:
            tab._release(ev("r", p[0] + dx, p[1] + dy))

    add(900, lambda: grab("01_arrangement"))
    add(10, tab._stop_hint)
    add(200, drag_start)
    add(200, lambda: drag_to(tab.s(40), tab.s(40)))
    add(250, lambda: grab("02_dragging_free"))
    add(50, lambda: drag_to(tab.s(14), tab.s(8)))
    add(300, lambda: grab("03_snapped_glow"))
    add(50, lambda: drag_end(tab.s(14), tab.s(8)))
    add(600, lambda: grab("04_dropped"))
    add(50, lambda: cycle(to=SEARCHING))
    add(900, lambda: grab("05_status_searching"))
    add(50, lambda: cycle(to=CONTROL))
    add(400, lambda: grab("06_status_control"))
    add(50, lambda: cycle(to=LOCKED))
    add(450, lambda: grab("07_locked_toast"))
    add(50, tab.open_pair)
    add(600, lambda: grab("08_pair_install", tab.pair.win))
    add(50, lambda: tab.pair.go(1))
    add(700, lambda: grab("09_pair_scanning", tab.pair.win))
    add(2200, lambda: grab("10_pair_found", tab.pair.win))

    def pick():
        pf = tab.pair
        if pf.rows:
            pf.peer = pf.rows["row0"][0]
            pf.code = backend.start_pair(pf.peer.id)
            pf.go(2)
    add(100, pick)
    add(800, lambda: grab("11_pair_code", tab.pair.win))
    add(3000, lambda: grab("12_pair_done", tab.pair.win) if tab.pair.alive() else None)
    add(1600, lambda: grab("13_after_pair_hint"))
    add(100, lambda: backend.cb(LinkEvent("request", PeerInfo("fp-desk", "Desk PC", "192.168.1.10"), "482913")))
    add(700, lambda: grab("14_permission", tab.dialog))
    add(100, lambda: tab.dialog.destroy())
    add(600, root.destroy)
    for ms, fn in steps:
        root.after(ms, fn)


if __name__ == "__main__":
    if "--demo" in sys.argv:
        motion.DEBUG = True
        demo(sys.argv)
    else:
        print(__doc__)
