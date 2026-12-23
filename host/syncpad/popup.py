"""The popup in the corner: who sees or controls this laptop, with Stop, and short notes about links.

Three parts. Board decides what it says and for how long; it knows no windows and no clock of its own. Motion
is where the popup is on its way to: springs, so that it can turn round at any point without a jump. Popup is
the window, on a thread of its own that sleeps in GetMessage.

While somebody sees or controls this laptop the popup is always there. After a few seconds it shrinks to a small
pill with the name and Stop, and grows again for news or under the pointer.

Power: a frame timer runs only while something moves, well under half a second, and one-shot timers end what is
shown for a while. Otherwise nothing wakes the thread. Text and shapes are drawn once for each change; a frame
only moves, stretches and blends those pictures (UpdateLayeredWindow).

Clicks go through the popup to whatever is below, except on Stop. Stop is a real button in an invisible window of
its own above the picture, so screen readers can find and press it. Neither window ever takes the keyboard.
"""
from __future__ import annotations

import ctypes
import math
import os
import re
import threading
import time
from ctypes import byref, wintypes
from typing import NamedTuple

from .motion import Spring

SHOW = True                 # tests: no window at all
QUIET = False               # tests: a real window, far off every screen

GRACE = 1.6                 # a viewer that is gone this long is not just reconnecting
QUICK = 0.4                 # the pointer went home over the edge: its link is fine, so this is no dropout
FULL = 5.0                  # news is shown in full this long, then the sign rests as a small pill
HOVER = 3.0                 # and this long under the pointer; then it looks whether the pointer is still there
NOTE = 3.4                  # a note when nobody is there any more, or about a link from here
LEAST = 0.9                 # a note can be read this long before the next one takes its place
HOLD = 1.2                  # a lost link that is back sooner makes one note, not two
BACK = 120.0                # "connected again" is news this long after it broke
OFTEN = 20.0                # the pointer crossing to and fro sooner than this is not announced each time

EYE, MOUSE, CHECK, ALERT = "\uE890", "\uE962", "\uE73E", "\uE7BA"
NOBODY = "No laptop sees or controls this one now"


# ======================================================================== what it says
class Scene(NamedTuple):
    icon: str
    tone: str               # "on": somebody is there; "off": that is over; "warn"
    title: str
    sub: str
    small: str = ""         # what the small pill says
    stop: bool = False


class Facts(NamedTuple):
    """How things are right now."""
    seen: dict              # device id -> (name, view only), everybody who has this screen open
    driver: tuple | None    # (device id, name) in control
    alive: set = frozenset()                # ids whose link answers: they left on purpose
    why: object = lambda device_id: ""      # why that laptop may not be here: stopped, permission, off, internet


def _and(names):
    names = list(dict.fromkeys(names))
    return names[0] if len(names) == 1 else " and ".join(names) if len(names) == 2 else f"{len(names)} laptops"


def _see(names):
    return f"{_and(names)} {'sees' if len(set(names)) == 1 else 'see'} this screen"


def title(seen, driver) -> str:
    """seen: names by device id. driver: (device id, name) or None."""
    if driver:
        return f"{driver[1]} {'sees and controls' if set(seen) == {driver[0]} else 'controls'} this laptop"
    return _see(list(seen.values())) if seen else ""


ENDED = {"stopped": ("Stopped", "{} is kept out for 30 seconds"),
         "permission": ("{} was disconnected", "It isn't allowed to control this laptop any more"),
         "off": ("{} was disconnected", "Links between laptops are turned off"),
         "internet": ("{} was disconnected", "It isn't allowed to connect over the internet"),
         "lost": ("{} disconnected", NOBODY),
         "viewing": ("{} stopped viewing", NOBODY),
         "controlling": ("{} stopped controlling", NOBODY)}

NOTICES = tuple((re.compile(p, re.S), a, b) for p, a, b in (        # link.py's one line -> title and explanation
    (r"Link to (.+) lost, keys released", "Connection to {} lost", "Control is back here, and held keys were let go"),
    (r"(.+) locked, control returned", "{} was locked", "Control is back here"),
    (r"(.+) stopped control for 30 seconds", "{} stopped your control", "You can try again in 30 seconds"),
    (r"Turn on \"Can control this laptop\" on (.+)", "{} doesn't allow control yet", "Turn on \"Can control this laptop\" there"),
    (r"(.+) does not allow this yet\. .*", "{} doesn't allow this yet", "Turn on \"Can control this laptop\" there"),
    (r"Can't control admin window on (.+)", "This window on {} can't be controlled", "It runs as administrator"),
    (r"The connection to (.+) was lost, so its window closed", "Connection to {} lost", "Its window was closed"),
    (r"Panic: control returned, Link paused for 10 seconds()", "Control is back here", "Links are paused for 10 seconds"),
))
LOST = NOTICES[0][0]
CALM = ("Control released", "Link paused", "Link resumed")          # chosen here: a tick, not a warning


def split_notice(text):
    for rx, a, b in NOTICES:
        m = rx.fullmatch(text)
        if m:
            return a.format(m[1]), b
    head, _, rest = text.partition(". ")
    return head, rest


class Board:
    """What the popup says at a given moment. One thread."""

    def __init__(self):
        self.seen, self.going = {}, {}          # id -> (name, only); id -> when a missing one counts as gone
        self.driver, self.driver_going = None, None
        self.lost, self.ended, self.hush = {}, {}, {}       # id -> when it broke off, when its control last ended, this round is not news
        self.sub, self.full_until = None, 0.0
        self.note, self.note_since, self.note_until = None, 0.0, 0.0
        self.later = None                       # (when, scene, laptop's name): a note that waits
        self.broke = {}                         # name -> when the link from here to there broke

    # ---- who is there
    def look(self, f: Facts, now, over=lambda: False):
        """Takes in how things are. Returns (Scene or None, in full?). over(): the pointer rests on the popup."""
        was = bool(self.seen or self.driver)
        came, gone, first = [], [], None
        for i, (name, only) in f.seen.items():
            self.going.pop(i, None)
            if i not in self.seen:
                came.append(i)
            self.seen[i] = (name, only)
        for i in [i for i in self.seen if i not in f.seen]:
            why = f.why(i)
            if not why and now < self.going.setdefault(i, now + GRACE):
                continue
            self.going.pop(i, None)
            gone.append((i, self.seen.pop(i)[0], why or ("viewing" if i in f.alive else "lost")))
        cur = self.driver
        if f.driver:
            self.driver, self.driver_going = f.driver, None
            if cur is None or cur[0] != f.driver[0]:
                first = f.driver[0]
                self.hush[first] = now - self.ended.get(first, -OFTEN) < OFTEN and cur is None
                if cur is not None:
                    self.ended[cur[0]] = now
        elif cur is not None:
            i, why = cur[0], f.why(cur[0])
            if self.driver_going is None:       # stopped, but its picture is still being cut off: one note for both
                self.driver_going = now + ((1.0 if i in f.seen else 0) if why else QUICK if i in f.alive else GRACE)
            elif why and i not in f.seen:
                self.driver_going = now
            if now >= self._driver_due():
                self.driver, self.driver_going, self.ended[i] = None, None, now
                if not any(g[0] == i for g in gone):
                    gone.append((i, cur[1], why or ("controlling" if i in f.alive or i in self.seen else "lost")))
        for i, _, why in gone:
            if why == "lost":
                self.lost[i] = now
        if self.seen or self.driver:
            self._live(was, came, gone, first, cur, now)
        elif gone:
            i, name, why = gone[-1]
            if not (why == "controlling" and self.hush.get(i) and now >= self.full_until):
                a, b = (s.format(name) for s in ENDED[why])
                if why == "stopped" and (len(gone) > 1 or self.note and self.note.title == a and self.note.sub != b):
                    b = "They are kept out for 30 seconds"
                self._say(Scene(ALERT if why == "lost" else CHECK, "warn" if why == "lost" else "off", a, b), now, at_once=True)
        return self._now(now, over)

    def _live(self, was, came, gone, first, cur, now):
        self.note = None
        if self.later and self.later[2] is None:
            self.later = None
        if gone:
            i, name, why = gone[-1]
            if why == "controlling":
                if not self.hush.get(i):
                    self._news("It stopped controlling" if set(self.seen) == {i} else f"{name} stopped controlling", now)
            else:
                self._news(ENDED[why][0].format(name) if why != "stopped" else f"{name} was stopped", now)
        for i in came:
            back = now - self.lost.pop(i, -BACK) < BACK
            name = self.seen[i][0]
            if not was or len(self.seen) == 1:
                self._news("Connected again" if back else None, now)
            else:
                self._news(f"{name} is connected again" if back else f"{name} just started viewing", now)
        if first is not None and not self.hush[first]:
            back = now - self.lost.pop(first, -BACK) < BACK
            self._news(f"Took over from {cur[1]}" if cur else "Connected again" if back else None, now)

    def _news(self, sub, now):
        self.sub, self.full_until = sub, now + FULL

    def _driver_due(self):
        return max(self.driver_going, self.going.get(self.driver[0], 0))

    # ---- notes
    def _say(self, scene, now, at_once=False):
        if self.seen or self.driver:            # the sign and its Stop stay; the note is told in it
            self._news(scene.title, now)
            return
        if self.note == scene:                  # the same again: it stays a little longer
            self.note_until = now + NOTE
        elif self.note and not at_once and now < self.note_since + LEAST:
            self.later = (self.note_since + LEAST, scene, None)
        else:
            self.note, self.note_since, self.note_until, self.later = scene, now, now + NOTE, None

    def notice(self, text, now):
        """A line from the link layer, about control from here."""
        m = LOST.fullmatch(text)
        scene = Scene(*((CHECK, "off") if text in CALM else (ALERT, "warn")), *split_notice(text))
        if m:
            self.broke[m[1]] = now
            self.later = (now + HOLD, scene, m[1])
        else:
            self._say(scene, now)

    def back(self, name, now):
        """The link to that laptop is up."""
        t = self.broke.pop(name, None)
        if t is None:
            return
        if self.later and self.later[2] == name:
            self.later = None
            self._say(Scene(ALERT, "warn", f"Connection to {name} broke for a moment", "Control is back here"), now)
        elif now - t < BACK:
            self._say(Scene(CHECK, "on", f"{name} is connected again", "You can control it again"), now)

    def hover(self, now):
        self.full_until = max(self.full_until, now + HOVER)

    # ---- now, and when to look again
    def _now(self, now, over):
        if self.later and now >= self.later[0]:
            scene, self.later = self.later[1], None
            self._say(scene, now)
        if self.seen or self.driver:
            if now >= self.full_until and self.full_until and over():
                self.hover(now)
            full = now < self.full_until
            if not full:
                self.sub, self.full_until = None, 0.0
            return self._sign(), full
        if self.note and now >= self.note_until:
            if over():
                self.note_until = now + HOVER
            else:
                self.note = None
        return self.note, True

    def _sign(self):
        names, d = {i: n for i, (n, _) in self.seen.items()}, self.driver
        others = [n for i, n in names.items() if not d or i != d[0]]
        if d:
            sub = _see(others) + (" too" if d[0] in names else "") if others else "Ctrl+Alt+Esc stops it too"
        elif all(only for _, only in self.seen.values()):
            sub = "View only"
        else:
            sub = "Not controlling it now"
        small = d[1] if d else _and(names.values())
        return Scene(MOUSE if d else EYE, "on", title(names, d), self.sub or sub, small, True)

    def due(self):
        """When to look again by itself, or None."""
        t = list(self.going.values())
        if self.driver_going is not None:
            t.append(self._driver_due())
        if self.seen or self.driver:
            if self.full_until:
                t.append(self.full_until)
        elif self.note:
            t.append(self.note_until)
        if self.later:
            t.append(self.later[0])
        return min(t, default=None)


# ======================================================================== how it moves
class Motion:
    """presence 0..1 (fade and slide), width, height, and how much of each picture is seen."""

    IN, OUT, SIZE = (560, 39), (1500, 74), (560, 42)     # stiffness, damping: about 280, 150 and 250 ms
    LONGEST = 0.45                      # whatever happens it stands still after this

    def __init__(self):
        self.p, self.w, self.h = (Spring(0, *self.IN), *(Spring(0, *self.SIZE) for _ in "wh"))
        self.parts = {}                 # key -> [opacity, goal]
        self.left = 0.0                 # seconds this movement may still take

    @property
    def gone(self):
        return self.p.target == 0 and self.p.value <= 0

    def aim(self, shown, w=None, h=None, parts=(), still=False):
        """Turns to a new goal from wherever it is. still: no animation, as Windows was told."""
        fresh = self.gone               # nothing is on screen: only the way in is seen
        self.p.target, (self.p.k, self.p.c) = float(bool(shown)), self.IN if shown else self.OUT
        if shown:
            self.w.target, self.h.target = float(w), float(h)
            for k, v in self.parts.items():
                v[1] = 1.0 if k in parts else 0.0
            for k in parts:
                self.parts.setdefault(k, [0.0 if k[1:2] == ("hot",) else -0.3, 1.0])      # a little later: two texts are hardly ever seen at once
        self.left = self.LONGEST
        if fresh or still:
            self._land()
        if still:
            self.p.snap()
            self.left = 0.0

    def _land(self):
        self.w.snap()
        self.h.snap()
        self.parts = {k: [1.0, 1.0] for k, v in self.parts.items() if v[1]}

    def step(self, dt) -> bool:
        """One frame. False: it stands still."""
        self.left -= dt
        for s in (self.p, self.w, self.h):
            s.step(dt)
        for v in self.parts.values():   # the old words go quickly, the new ones come more softly
            v[0] = min(1.0, v[0] + dt / 0.17) if v[1] else max(0.0, v[0] - dt / 0.07)
        if self.p.target == 0 and self.p.value <= 0.01:
            self.p.snap()
        still = (abs(self.p.value - self.p.target) < 0.004 and abs(self.p.velocity) < 0.1 and self.w.done(0.4) and self.h.done(0.4)
                 and all(a == b for a, b in self.parts.values()))
        if still or self.left <= 0 or self.gone:
            self.p.snap()
            self._land()
            self.left = 0.0
            return False
        self.parts = {k: v for k, v in self.parts.items() if v[0] > 0 or v[1]}
        return True


# ======================================================================== the pictures
def _premultiplied(rgb, alpha):
    """BGRA bytes for UpdateLayeredWindow from an RGB picture and its mask."""
    from PIL import Image, ImageChops
    r, g, b = (ImageChops.multiply(c, alpha) for c in rgb.split())
    return Image.merge("RGBA", (b, g, r, alpha)).tobytes()


class Pictures:
    """Everything drawn for one theme and scale. Sizes are at 100 %, k makes them pixels."""

    PAD, ROUND, HIGH = 18, 16, 52       # room for the shadow, the corners, the height in full (small: two corners)
    WIDEST = 380                        # text

    def __init__(self, dark, dpi):
        from . import viewchrome as vc
        self.vc, self.dark, self.dpi, self.k = vc, dark, dpi, dpi / 96
        self.t = vc.Theme(dark)
        self.f = vc.Fonts(dpi, 4)       # grey smoothing: coloured fringes need a known background
        face = "Segoe Fluent Icons" if vc.sys.getwindowsversion().build >= 22000 else "Segoe MDL2 Assets"
        self.icons = {n: vc.g32.CreateFontW(-self.px(n), 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 4, 0, face) for n in (16, 12)}
        self.pad, self.r = self.px(self.PAD), self.px(self.ROUND)
        self.made = {}                  # key -> (Dib, side, distance from that side, y from the middle)
        self.skin = self._skin()

    def px(self, n):
        return round(n * self.k)

    def _dib(self, w, h, raw):
        d = self.vc.Dib(w, h)
        ctypes.memmove(d.bits, raw, len(raw))
        return d

    def _skin(self):
        """The card with its shadow, just corners and a middle that is stretched."""
        from PIL import Image, ImageChops, ImageDraw, ImageFilter
        c, m = self.pad + self.r, 4
        n = 2 * c + 2

        def shape(inset, dy=0):
            im = Image.new("L", (n * m, n * m), 0)
            a = (self.pad + inset) * m
            ImageDraw.Draw(im).rounded_rectangle((a, a + dy * m, n * m - 1 - a, n * m - 1 - a + dy * m), (self.r - inset) * m, fill=255)
            return im.resize((n, n), Image.Resampling.BOX)
        line = max(1, self.px(1))
        body, inner = shape(0), shape(line)
        far = shape(0, self.px(4)).filter(ImageFilter.GaussianBlur(self.px(6))).point(lambda v: v * (0.5 if self.dark else 0.24))
        t = self.t
        rgb = Image.composite(Image.new("RGB", (n, n), "#%06x" % t.card), Image.new("RGB", (n, n), "#%06x" % (0x45413A if self.dark else t.line)), inner)
        alpha = ImageChops.lighter(body, far)
        r, g, b = (ImageChops.multiply(ch, body) for ch in rgb.split())
        return self._dib(n, n, Image.merge("RGBA", (b, g, r, alpha)).tobytes())

    def _mask(self, w, h, draw):
        """White on black, drawn by Windows: how much of each pixel is covered."""
        from PIL import Image
        d = self.vc.Dib(w, h)
        draw(d.dc)
        raw = d.bytes()
        d.close()
        return Image.frombuffer("RGB", (w, h), raw, "raw", "BGRX").getchannel(1).copy()

    def text(self, font, words, rgb, x, y, widest=None):
        from PIL import Image
        w = min(self.f.width(font, words) + 2, widest or self.px(self.WIDEST))
        h = self.px(20)
        mask = self._mask(w, h, lambda dc: self.vc.text(dc, font, words, 0, 0, w, h, 0xFFFFFF))
        return self._dib(w, h, _premultiplied(Image.new("RGB", (w, h), "#%06x" % rgb), mask)), "l", x, y - h // 2

    def disc(self, d, glyph, size, face, ink, side, x, wide=None, label=None):
        """A round (or, with a label, long) button-like shape with an icon or a word on it."""
        from PIL import Image
        vc, w = self.vc, wide or d

        def shape(dc):
            with vc.Shapes(dc) as s:
                s.round(0, 0, w, d, d / 2, 0xFFFFFF)
        def square(dc):                 # Stop, when there is no room for the word
            with vc.Shapes(dc) as s:
                a = 7 * self.k
                s.round((d - a) / 2, (d - a) / 2, a, a, 1.5 * self.k, 0xFFFFFF)

        def words(dc):
            vc.text(dc, self.f.strong if label else self.icons[size], label or glyph, 0, 0, w, d, 0xFFFFFF, vc.CENTER)
        mask, on = self._mask(w, d, shape), self._mask(w, d, words if label or glyph else square)
        rgb = Image.composite(Image.new("RGB", (w, d), "#%06x" % ink), Image.new("RGB", (w, d), "#%06x" % face), on)
        return self._dib(w, d, _premultiplied(rgb, mask)), side, x, -(d // 2)

    def layout(self, s: Scene, full, hot=0):
        """(width, height, keys of the parts, Stop's (from the right, from the bottom, width, height) or None)."""
        t, f, px = self.t, self.f, self.px
        face, ink = {"on": (t.acc, t.accink), "warn": (t.warn, 0x0E0F0C)}.get(s.tone, (t.line, t.ink))
        parts = []

        def part(key, make):
            key = (full, *key)
            if key not in self.made:
                self.made[key] = make()
            parts.append(key)
            return self.made[key][0].w

        def stop(d, x, wide=None, label=None):          # under the pointer a lighter one lies over it
            for n, name in enumerate(("stop", "hot", "hot")):
                if n in (0, hot):
                    part((name, n), lambda: self.disc(d, "", 0, self.vc._mix(t.ink, t.card, 0.14 * n), t.card, "r", x, wide, label))
        if full:
            h = px(self.HIGH)
            part(("icon", s.icon, s.tone), lambda: self.disc(px(32), s.icon, 16, face, ink, "l", px(10)))
            w = part(("title", s.title), lambda: self.text(f.strong, s.title, t.ink, px(52), px(-8) if s.sub else 0))
            if s.sub:
                w = max(w, part(("sub", s.sub), lambda: self.text(f.body, s.sub, t.dim, px(52), px(9))))
            w += px(52)
            if not s.stop:
                return w + px(18), h, parts, None
            sw, sh = f.width(f.strong, "Stop") + px(30), px(32)
            stop(sh, px(10), sw, "Stop")
            return w + px(20) + sw + px(10), h, parts, (px(6), px(6), sw + px(4), h - px(10))       # and the corner the small one had
        h, d = 2 * self.r, px(20)
        part(("icon", s.icon, s.tone), lambda: self.disc(d, s.icon, 12, face, ink, "l", px(6)))
        w = part(("small", s.small), lambda: self.text(f.strong, s.small, t.ink, px(33), 0, px(200))) + px(33)
        stop(d, px(6))
        return w + px(10) + d + px(6), h, parts, (px(4), px(4), d + px(4), d + px(4))

    def draw(self, dib, m: Motion):
        """One frame into dib from its top left corner. Returns the size used."""
        vc, g, pad, k = self.vc, self.vc.g32, self.pad, self.pad + self.r
        w, h = max(round(m.w.value), 2 * self.r), max(round(m.h.value), 2 * self.r)
        W, H = w + 2 * pad, h + 2 * pad
        g.SetStretchBltMode(dib.dc, 3)
        s = self.skin
        for dx, dw, sx, sw in ((0, k, 0, k), (k, W - 2 * k, k, 2), (W - k, k, k + 2, k)):
            for dy, dh, sy, sh in ((0, k, 0, k), (k, H - 2 * k, k, 2), (H - k, k, k + 2, k)):
                if dw > 0 and dh > 0:
                    g.StretchBlt(dib.dc, dx, dy, dw, dh, s.dc, sx, sy, sw, sh, vc.COPY)
        end = max((x + p.w for p, side, x, _ in (self.made[i] for i, v in m.parts.items() if i in self.made and v[0] > 0) if side == "r"), default=0)
        for key, (seen, _) in m.parts.items():
            if key not in self.made or seen <= 0:
                continue
            p, side, x, y = self.made[key]
            room = p.w if side == "r" else min(p.w, w - x - end - self.px(8))      # words end where the card or Stop begins
            y = pad + h // 2 + y
            if room > 0:
                x = pad + (x if side == "l" else w - x - p.w)
                vc.blend(dib.dc, x, y, room, p.h, p.dc, round(255 * seen))
        return W, H

    def trim(self, keep):
        for key in [k for k in self.made if k not in keep]:
            self.made.pop(key)[0].close()

    def close(self):
        self.trim(())
        self.skin.close()
        self.f.close()
        for i in self.icons.values():
            self.vc.g32.DeleteObject(i)


# ======================================================================== the window
FRAME, LATER = 1, 2         # its timers
WAKE = 0x8001


class Popup:
    """facts() -> Facts, stop(ids) and dark() may be called on the popup's thread; stop runs on one of its own."""

    SLIDE = 14                          # px at 100 %: it rises this far as it fades in

    def __init__(self, facts, stop, dark, animated=None):
        self.facts, self.on_stop, self.dark, self.animated = facts, stop, dark, animated
        self.board, self.motion, self.pics = Board(), Motion(), None
        self.scene, self.full, self.hot = None, True, 0
        self.frame, self.stop_at, self.keys = None, None, ()
        self.timers, self.frames = set(), 0
        self.hwnd = self.hit = self.button = None
        self.awake = self.through = False
        self.size = (0, 0)
        self._todo, self._lock, self._shut = [], threading.Lock(), False
        self.thread = threading.Thread(target=self._run, daemon=True, name="syncpad-popup")
        self.thread.start()

    # ---- from any thread
    def tell(self, fn=None):
        """fn(board, now) on the popup's thread, then a look at the facts."""
        with self._lock:
            if fn:
                self._todo.append(fn)
            h = self.hwnd
        if h:
            from .viewchrome import u32
            u32.PostMessageW(h, WAKE, 0, 0)

    changed = tell

    def notice(self, text):
        self.tell(lambda b, now: b.notice(text, now))

    def back(self, name):
        """Called every second by every link: only news when that one had broken."""
        if name in self.board.broke:
            self.tell(lambda b, now: b.back(name, now))

    def close(self):
        self._shut = True
        if self.hwnd:
            from .viewchrome import u32
            u32.PostMessageW(self.hwnd, 0x10, 0, 0)

    # ---- its thread
    def _run(self):
        from . import viewchrome as vc
        self.vc, u = vc, vc.u32
        self.u = u
        try:
            u.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
        except AttributeError:
            pass
        vc.register("SyncPadPopup", _proc)
        vc.register("SyncPadPopupStop", _proc)
        style = 0x8 | 0x80 | 0x80000 | 0x08000000           # topmost, no taskbar, layered, no activation
        hwnd = u.CreateWindowExW(style | 0x20, "SyncPadPopup", "SyncPad", 0x80000000, 0, 0, 10, 10, None, None, None, None)
        self.hit = u.CreateWindowExW(style, "SyncPadPopupStop", "SyncPad", 0x80000000, 0, 0, 10, 10, hwnd, None, None, None)
        if not hwnd or not self.hit:
            return
        self.through = True
        _windows[hwnd] = _windows[self.hit] = self
        u.SetLayeredWindowAttributes(self.hit, 0, 1, 2)                # there for clicks, not for eyes
        self.button = u.CreateWindowExW(0, "BUTTON", "Stop", 0x50010000, 0, 0, 10, 10, self.hit, 1, None, None)
        self._button_proc = vc.WNDPROC(self._on_button)
        self._button_old = u.SetWindowLongPtrW(self.button, -4, ctypes.cast(self._button_proc, ctypes.c_void_p).value)
        for h in (hwnd, self.hit):
            u.SetWindowDisplayAffinity(h, 0x11)                        # not in the picture that goes to the other laptop
        with self._lock:
            self.hwnd = hwnd
        u.PostMessageW(hwnd, WAKE, 0, 0)                               # what was told before the window was there
        if self._shut:
            u.PostMessageW(hwnd, 0x10, 0, 0)
        msg = wintypes.MSG()
        while u.GetMessageW(byref(msg), None, 0, 0) > 0:
            u.DispatchMessageW(byref(msg))
        self._stay_awake(False)

    def look(self, redraw=False):
        """What is there to say now? Moves there, and sets the one timer for when it changes by itself."""
        with self._lock:
            todo, self._todo = self._todo, []
        b, now = self.board, time.monotonic()
        for fn in todo:
            fn(b, now)
        scene, full = b.look(self.facts(), now, self._over)
        self._stay_awake(bool(b.seen))
        due = b.due()
        self._timer(LATER, None if due is None else max(10, math.ceil((due - time.monotonic()) * 1000)))
        if redraw or (scene, full) != (self.scene, self.full):
            news = scene is not None and scene != self.scene
            self.scene, self.full = scene, full
            self._aim()
            if news:                                                   # above what came on top meanwhile; screen readers read it out
                self.u.SetWindowPos(self.hwnd, -1, 0, 0, 0, 0, 0x1 | 0x2 | 0x10)
                self.u.SetWindowTextW(self.hwnd, f"{scene.title}. {scene.sub}")
                self.u.NotifyWinEvent(2, self.hwnd, -4, 0)

    def _aim(self):
        s, m = self.scene, self.motion
        moving = self.animated() if self.animated else self.vc.animations()
        if s is None:
            m.aim(False, still=not moving)
            self.stop_at = None
        else:
            dark, dpi = bool(self.dark()), self.u.GetDpiForWindow(self.hwnd) or 96
            if self.pics is None or (self.pics.dark, self.pics.dpi) != (dark, dpi):
                if self.pics:
                    self.pics.close()
                    m.parts = {}
                self.pics = Pictures(dark, dpi)
            w, h, self.keys, self.stop_at = self.pics.layout(s, self.full, self.hot)
            m.aim(True, w, h, self.keys, still=not moving)
        self._feel()
        if m.left > 0:
            if FRAME not in self.timers:
                self._last = time.perf_counter()
                self._timer(FRAME, 15)
            self._draw()
        else:
            self._stand()

    def _timer(self, n, ms):
        if ms is not None:
            self.timers.add(n)
            self.u.SetTimer(self.hwnd, n, ms, None)
        elif n in self.timers:
            self.timers.discard(n)
            self.u.KillTimer(self.hwnd, n)

    def _tick(self):
        now = time.perf_counter()
        dt, self._last = min(now - self._last, 0.05), now
        if self.motion.step(dt):
            self._draw()
        else:
            self._stand()

    def _stand(self):
        """It stands still: no more frames, and nothing kept that is not needed."""
        self._timer(FRAME, None)
        if self.motion.gone:
            self.u.ShowWindow(self.hwnd, 0)
            for x in (self.pics, self.frame):
                if x:
                    x.close()
            self.pics = self.frame = None
            self.motion.parts, self.size = {}, (0, 0)
            return
        self._draw()
        self.pics.trim(self.motion.parts)

    # ---- where, and the picture
    def _corner(self):
        """The right bottom corner of the card: on the main screen, clear of the taskbar."""
        r = wintypes.RECT()
        self.u.SystemParametersInfoW(0x30, 0, byref(r), 0)
        gap = round(16 * (self.u.GetDpiForWindow(self.hwnd) or 96) / 96)
        away = 20000 if QUIET else 0
        return r.right - gap - away, r.bottom - gap - away

    def _draw(self):
        p, m = self.pics, self.motion
        if p is None:
            return
        need = [round(max(s.value, s.target)) + 2 * p.pad + p.px(12) for s in (m.w, m.h)]
        if self.frame is None or self.frame.w < need[0] or self.frame.h < need[1]:
            if self.frame:
                self.frame.close()
            self.frame = self.vc.Dib(*need)
        W, H = p.draw(self.frame, m)
        right, bottom = self._corner()
        x, y = right + p.pad - W, bottom + p.pad - H + round((1 - m.p.value) * self.SLIDE * p.k)
        self.size = (W, H)
        self.at = (x, y)
        self.frames += 1
        self.vc.layered(self.hwnd, x, y, W, H, self.frame.dc, round(255 * min(max(m.p.value, 0.0), 1.0)))
        if not self.u.IsWindowVisible(self.hwnd):
            self.u.SetWindowPos(self.hwnd, -1, 0, 0, 0, 0, 0x1 | 0x2 | 0x10 | 0x40)      # on top, not active

    def _feel(self):
        """Where the pointer matters: Stop, and all of the small pill, which grows as soon as it is touched."""
        u = self.u
        if self.stop_at is None:
            u.ShowWindow(self.hit, 0)
        else:
            r, b, w, h = self.stop_at
            right, bottom = self._corner()
            u.SetWindowPos(self.button, None, 0, 0, w, h, 0x4 | 0x10)
            u.SetWindowPos(self.hit, -1, right - r - w, bottom - b - h, w, h, 0x10 | 0x40)
        through = self.scene is None or self.full
        if through != self.through:
            self.through = through
            ex = u.GetWindowLongPtrW(self.hwnd, -20)
            u.SetWindowLongPtrW(self.hwnd, -20, ex | 0x20 if through else ex & ~0x20)

    def _over(self):
        if not self.size[0] or not self.u.IsWindowVisible(self.hwnd):
            return False
        p, pad = wintypes.POINT(), self.pics.pad if self.pics else 0
        self.u.GetCursorPos(byref(p))
        return pad <= p.x - self.at[0] < self.size[0] - pad and pad <= p.y - self.at[1] < self.size[1] - pad

    def _stay_awake(self, on):
        """Screen and laptop stay awake while somebody looks."""
        if on != self.awake:
            self.awake = on
            k = ctypes.WinDLL("kernel32")
            k.SetThreadExecutionState.argtypes = (wintypes.DWORD,)
            k.SetThreadExecutionState(0x80000003 if on else 0x80000000)

    # ---- messages
    def _hover(self):
        if self.scene is not None and not self.full:
            self.board.hover(time.monotonic())
            self.look()

    def _heat(self, hot):
        if hot != self.hot:
            self.hot = hot
            if self.stop_at is not None:
                self._aim()

    def _on_button(self, hwnd, msg, wp, lp):
        try:
            if msg == 0x200:                                           # the pointer moves over Stop
                self._hover()
                if not self.hot:
                    self.u.TrackMouseEvent(byref(self.vc.TRACK(ctypes.sizeof(self.vc.TRACK), 2, hwnd, 0)))
                    self._heat(1)
            elif msg in (0x201, 0x203):
                self._heat(2)
            elif msg in (0x202, 0x2A3, 0x215):                         # let go, left
                self._heat(1 if msg == 0x202 else 0)
        except Exception:
            pass
        return self.u.CallWindowProcW(self._button_old, hwnd, msg, wp, lp)

    def message(self, hwnd, msg, wp, lp):
        if msg == 0x111 and hwnd == self.hit:                          # Stop
            ids = [*self.board.seen, *([self.board.driver[0]] if self.board.driver else [])]
            threading.Thread(target=self.on_stop, args=(ids,), daemon=True).start()
            return 0
        if msg == 0x21:                                                # a click does not take the keyboard away
            return 3
        if hwnd != self.hwnd:
            return None
        if msg == 0x113:
            if wp == FRAME:
                self._tick()
            else:
                self._timer(LATER, None)
                self.look()
            return 0
        if msg == WAKE:
            self.look()
            return 0
        if msg == 0x200:
            self._hover()
            return 0
        if msg in (0x7E, 0x2E0, 0x1A, 0x31A):                          # resolution, scale, taskbar or theme changed
            if self.scene is not None:
                self.look(redraw=True)
            return 0
        if msg == 0x10:
            for n in list(self.timers):
                self._timer(n, None)
            for x in (self.pics, self.frame):
                if x:
                    x.close()
            self.pics = self.frame = None
            with self._lock:
                self.hwnd = None
            _windows.pop(hwnd, None)
            _windows.pop(self.hit, None)
            self.u.DestroyWindow(self.hit)
            self.u.DestroyWindow(hwnd)
            self.u.PostQuitMessage(0)
            return 0
        return None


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
            pass
    return u32.DefWindowProcW(hwnd, msg, wp, lp)


def ours_in_front() -> bool:
    """SyncPad's own window is being used: it says these things itself."""
    from .viewchrome import u32
    pid = wintypes.DWORD()
    u32.GetWindowThreadProcessId(u32.GetForegroundWindow(), byref(pid))
    return pid.value == os.getpid()
