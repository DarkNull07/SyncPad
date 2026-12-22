"""Springs and easing shared by the Link UI and overlays.

Springs are interruptible: change `target` mid-flight and the motion bends
towards it with its velocity kept, which is what makes drags feel physical.
"""
from __future__ import annotations

import ctypes
import math
import sys
import time

STIFFNESS, DAMPING = 380.0, 32.0
FRAME_MS = 8
DEBUG = False


class Spring:
    """A damped spring on one number. step(dt) advances it; done() says it has settled."""

    def __init__(self, value=0.0, stiffness=STIFFNESS, damping=DAMPING, mass=1.0):
        self.value = self.target = float(value)
        self.velocity = 0.0
        self.k, self.c, self.m = stiffness, damping, mass

    def step(self, dt: float) -> float:
        # Small fixed sub-steps keep it stable whatever the frame time.
        n = max(1, math.ceil(dt / 0.004))
        h = dt / n
        for _ in range(n):
            a = (-self.k * (self.value - self.target) - self.c * self.velocity) / self.m
            self.velocity += a * h
            self.value += self.velocity * h
        return self.value

    def done(self, eps=0.01) -> bool:
        return abs(self.value - self.target) < eps and abs(self.velocity) < eps * 10

    def snap(self, v=None):
        if v is not None:
            self.target = float(v)
        self.value, self.velocity = self.target, 0.0


def spring(stiffness=STIFFNESS, damping=DAMPING, value=0.0) -> Spring:
    return Spring(value, stiffness, damping)


def _bezier(x1, y1, x2, y2):
    def coord(t, a, b):
        return 3 * a * t * (1 - t) ** 2 + 3 * b * t * t * (1 - t) + t ** 3

    def solve(x):
        if x <= 0:
            return 0.0
        if x >= 1:
            return 1.0
        lo, hi = 0.0, 1.0
        for _ in range(30):
            mid = (lo + hi) / 2
            if coord(mid, x1, x2) < x:
                lo = mid
            else:
                hi = mid
        return coord((lo + hi) / 2, y1, y2)
    return solve


ease_out = _bezier(.23, 1, .32, 1)          # the site's --ease


def lerp(a, b, t):
    return a + (b - a) * t


def mix(c1: str, c2: str, t: float) -> str:
    """Blends two #rrggbb colours."""
    t = min(1.0, max(0.0, t))
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(round(x + (y - x) * t) for x, y in zip(a, b))


_reduced = None


def reduced_motion(refresh=False) -> bool:
    """True when Windows has 'Animation effects' turned off (SPI_GETCLIENTAREAANIMATION)."""
    global _reduced
    if _reduced is not None and not refresh:
        return _reduced
    on = ctypes.c_int(1)
    if sys.platform == "win32":
        try:
            ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(on), 0)
        except (OSError, AttributeError):
            pass
    _reduced = not bool(on.value)
    return _reduced


class Ticker:
    """Runs callbacks on a Tk after(8) loop, but only while something is moving.

    add(fn) registers fn(dt) -> bool; returning False removes it. When nothing
    is left the loop stops, so an idle window costs nothing.
    """

    def __init__(self, root):
        self.root, self.fns, self.job, self.last, self._ran = root, [], None, 0.0, []

    def add(self, fn):
        if fn not in self.fns:
            self.fns.append(fn)
        if self.job is None:
            self.last = time.perf_counter()
            self.job = self.root.after(FRAME_MS, self._tick)

    def _tick(self):
        now = time.perf_counter()
        dt, self.last = min(now - self.last, 0.05), now
        keep = []
        self._ran = list(self.fns)
        for fn in self._ran:
            try:
                if fn(dt):
                    keep.append(fn)
            except Exception:
                if DEBUG:
                    import traceback
                    traceback.print_exc()
                # a destroyed widget must not stop the others
        self.fns = keep + [f for f in self.fns if f not in keep and f not in self._ran]
        self.job = self.root.after(FRAME_MS, self._tick) if self.fns else None

    def cancel(self):
        if self.job:
            try:
                self.root.after_cancel(self.job)
            except Exception:
                pass
        self.job, self.fns = None, []
