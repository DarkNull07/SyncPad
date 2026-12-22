"""Where every laptop's screens sit, and where the cursor lands when it crosses.

Each laptop reports its monitors in its own virtual-desktop pixels with their
DPI. The arrangement places laptops on one shared plane measured in physical
inches, so a 4K screen at 150 % lines up with a 1080p screen at 100 %.

A *segment* is a stretch of edge where a monitor of one laptop touches a
monitor of another. Pushing the cursor through a segment crosses over; the rest
of the edge is a dead zone. `cross()` maps (monitor, edge, position) on one
laptop to an absolute virtual-desktop pixel on the other, and works both ways.
"""
from __future__ import annotations

import ctypes
import json
import sys
from ctypes import wintypes
from dataclasses import asdict, dataclass, field

EDGES = ("left", "right", "top", "bottom")
OPPOSITE = {"left": "right", "right": "left", "top": "bottom", "bottom": "top"}
TOUCH = 0.06          # inches: edges this close count as touching
MIN_SEGMENT = 0.25    # inches: shorter overlaps are ignored (too fiddly to hit)


@dataclass
class Monitor:
    id: str                 # stable per laptop, e.g. "\\\\.\\DISPLAY1"
    x: int                  # virtual-desktop pixels, top-left
    y: int
    w: int
    h: int
    dpi: int = 96
    primary: bool = False
    name: str = ""

    @property
    def scale(self) -> int:
        return round(self.dpi * 100 / 96)

    def label(self) -> str:
        return f"{self.w}×{self.h} · {self.scale}%"


@dataclass
class Laptop:
    id: str
    name: str
    monitors: list[Monitor]
    ox: float = 0.0         # where this laptop sits on the shared plane, inches
    oy: float = 0.0
    local: bool = False

    @property
    def ref_dpi(self) -> float:
        """The DPI that lays this laptop's own monitors out relative to each other."""
        p = next((m for m in self.monitors if m.primary), self.monitors[0] if self.monitors else None)
        return float(p.dpi) if p else 96.0

    def rect(self, m: Monitor) -> tuple[float, float, float, float]:
        """A monitor's rectangle on the shared plane, inches: (left, top, right, bottom)."""
        d = self.ref_dpi
        l, t = self.ox + m.x / d, self.oy + m.y / d
        return l, t, l + m.w / m.dpi, t + m.h / m.dpi

    def bounds(self) -> tuple[float, float, float, float]:
        rs = [self.rect(m) for m in self.monitors]
        return min(r[0] for r in rs), min(r[1] for r in rs), max(r[2] for r in rs), max(r[3] for r in rs)

    def monitor(self, mid: str) -> Monitor:
        for m in self.monitors:
            if m.id == mid:
                return m
        raise KeyError(mid)


@dataclass(frozen=True)
class Segment:
    """Where monitor `a` of laptop `la` touches monitor `b` of laptop `lb`.

    `edge` is a's side. `lo`..`hi` is the shared span on the plane, inches,
    along y for left/right edges and along x for top/bottom ones.
    """
    la: str
    a: str
    edge: str
    lb: str
    b: str
    lo: float
    hi: float
    at: float               # the edge's position on the other axis, inches

    def flipped(self) -> "Segment":
        return Segment(self.lb, self.b, OPPOSITE[self.edge], self.la, self.a, self.lo, self.hi, self.at)


@dataclass
class Landing:
    laptop: str
    monitor: str
    x: int                  # absolute virtual-desktop pixel on that laptop
    y: int
    edge: str               # the edge of the target monitor the cursor enters through


@dataclass
class Arrangement:
    laptops: list[Laptop] = field(default_factory=list)

    # ---- access
    def laptop(self, lid: str) -> Laptop:
        for l in self.laptops:
            if l.id == lid:
                return l
        raise KeyError(lid)

    @property
    def local(self) -> Laptop | None:
        return next((l for l in self.laptops if l.local), None)

    def put(self, laptop: Laptop) -> None:
        """Adds or replaces a laptop, keeping its old place if it had one."""
        for i, l in enumerate(self.laptops):
            if l.id == laptop.id:
                laptop.ox, laptop.oy = l.ox, l.oy
                self.laptops[i] = laptop
                self._keep_touching(laptop, l.bounds(), laptop.bounds())
                return
        if self.laptops and not laptop.local:
            # New laptops go to the right of everything, tops aligned.
            r = max(l.bounds()[2] for l in self.laptops)
            t = min(l.bounds()[1] for l in self.laptops)
            b = laptop.bounds()
            laptop.ox += r - b[0]
            laptop.oy += t - b[1]
        self.laptops.append(laptop)

    def _keep_touching(self, laptop, old, new) -> None:
        """Its screens changed size: whoever sat against an edge stays against that edge."""
        if old == new:
            return
        near = 0.05
        if laptop.local:
            for o in self.laptops:
                b = o.bounds()
                if o is laptop:
                    continue
                if b[0] >= old[2] - near:
                    o.ox += new[2] - old[2]
                elif b[2] <= old[0] + near:
                    o.ox += new[0] - old[0]
                elif b[1] >= old[3] - near:
                    o.oy += new[3] - old[3]
                elif b[3] <= old[1] + near:
                    o.oy += new[1] - old[1]
            return
        me = next((l.bounds() for l in self.laptops if l.local), None)
        if me is None:
            return
        if old[2] <= me[0] + near:                # it sits on the left: its right side stays put
            laptop.ox += old[2] - new[2]
        elif old[3] <= me[1] + near and old[0] < me[2] - near:
            laptop.oy += old[3] - new[3]

    def remove(self, lid: str) -> None:
        self.laptops = [l for l in self.laptops if l.id != lid]

    # ---- geometry
    def segments(self) -> list[Segment]:
        """Every shared stretch of edge between monitors of different laptops, both directions."""
        out = []
        ls = self.laptops
        for i, la in enumerate(ls):
            for lb in ls[i + 1:]:
                for a in la.monitors:
                    ra = la.rect(a)
                    for b in lb.monitors:
                        rb = lb.rect(b)
                        for s in _touch(la.id, a.id, ra, lb.id, b.id, rb):
                            out += [s, s.flipped()]
        return out

    def overlaps(self) -> bool:
        """True if monitors of different laptops cover each other."""
        ls = self.laptops
        for i, la in enumerate(ls):
            for lb in ls[i + 1:]:
                for a in la.monitors:
                    l1, t1, r1, b1 = la.rect(a)
                    for b in lb.monitors:
                        l2, t2, r2, b2 = lb.rect(b)
                        if min(r1, r2) - max(l1, l2) > TOUCH and min(b1, b2) - max(t1, t2) > TOUCH:
                            return True
        return False

    def valid(self) -> bool:
        """Nothing overlaps and every laptop touches at least one other."""
        if self.overlaps():
            return False
        if len(self.laptops) < 2:
            return True
        touching = {s.la for s in self.segments()}
        return all(l.id in touching for l in self.laptops)

    def dead_zones(self, lid: str, mid: str, edge: str) -> list[tuple[float, float]]:
        """The parts of a monitor's edge (inches on the plane) that lead nowhere."""
        lap = self.laptop(lid)
        l, t, r, b = lap.rect(lap.monitor(mid))
        lo, hi = (t, b) if edge in ("left", "right") else (l, r)
        spans = sorted((s.lo, s.hi) for s in self.segments() if s.la == lid and s.a == mid and s.edge == edge)
        out, cur = [], lo
        for a, z in spans:
            if a > cur + 1e-9:
                out.append((cur, a))
            cur = max(cur, z)
        if cur < hi - 1e-9:
            out.append((cur, hi))
        return out

    def edge_pixels(self, lid: str) -> list[tuple[str, str, int, int]]:
        """For a laptop's input hook: (monitor, edge, from_px, to_px) spans that cross over, in its own pixels."""
        lap = self.laptop(lid)
        out = []
        for s in self.segments():
            if s.la != lid:
                continue
            m = lap.monitor(s.a)
            l, t, _, _ = lap.rect(m)
            if s.edge in ("left", "right"):
                a, z = m.y + (s.lo - t) * m.dpi, m.y + (s.hi - t) * m.dpi
            else:
                a, z = m.x + (s.lo - l) * m.dpi, m.x + (s.hi - l) * m.dpi
            out.append((s.a, s.edge, int(round(a)), int(round(z)) - 1))
        return out

    def cross(self, lid: str, mid: str, edge: str, pos: int) -> Landing | None:
        """The cursor leaves monitor `mid` of laptop `lid` through `edge` at pixel `pos`.

        `pos` is the absolute virtual-desktop coordinate along the edge (y for
        left/right, x for top/bottom). Returns where it lands, or None in a dead zone.
        """
        lap = self.laptop(lid)
        m = lap.monitor(mid)
        l, t, _, _ = lap.rect(m)
        vertical = edge in ("left", "right")
        # Pixel centre -> inches on the plane.
        inch = (t + (pos + 0.5 - m.y) / m.dpi) if vertical else (l + (pos + 0.5 - m.x) / m.dpi)
        best = None
        for s in self.segments():
            if s.la == lid and s.a == mid and s.edge == edge and s.lo - 1e-9 <= inch <= s.hi + 1e-9:
                best = s
                break
        if best is None:
            return None
        tl = self.laptop(best.lb)
        n = tl.monitor(best.b)
        nl, nt, _, _ = tl.rect(n)
        enter = OPPOSITE[edge]
        if vertical:
            y = n.y + int((inch - nt) * n.dpi)
            y = min(max(y, n.y), n.y + n.h - 1)
            x = n.x if enter == "left" else n.x + n.w - 1
        else:
            x = n.x + int((inch - nl) * n.dpi)
            x = min(max(x, n.x), n.x + n.w - 1)
            y = n.y if enter == "top" else n.y + n.h - 1
        return Landing(tl.id, n.id, x, y, enter)

    def snap(self, lid: str, threshold: float) -> tuple[float, float, list[Segment]]:
        """The nearest place within `threshold` inches where laptop `lid` touches another.

        Snaps the touching axis flush, then the other axis to a matching
        top/bottom or left/right edge if one is also close. Returns the new
        offset and the segments it would make (empty if nothing was in reach).
        """
        me = self.laptop(lid)
        others = [l for l in self.laptops if l.id != lid]
        best = None   # (distance, dx, dy)
        mine = [me.rect(m) for m in me.monitors]
        theirs = [o.rect(m) for o in others for m in o.monitors]
        for (l1, t1, r1, b1) in mine:
            for (l2, t2, r2, b2) in theirs:
                # side by side: needs vertical overlap (after snapping) to matter
                for dx in (l2 - r1, r2 - l1):
                    if abs(dx) <= threshold and min(b1, b2) - max(t1, t2) > -threshold:
                        dy = _align(t1, b1, t2, b2, threshold)
                        d = abs(dx)
                        if best is None or d < best[0]:
                            best = (d, dx, dy)
                for dy in (t2 - b1, b2 - t1):
                    if abs(dy) <= threshold and min(r1, r2) - max(l1, l2) > -threshold:
                        dx = _align(l1, r1, l2, r2, threshold)
                        d = abs(dy)
                        if best is None or d < best[0]:
                            best = (d, dx, dy)
        if best is None:
            return me.ox, me.oy, []
        ox, oy = me.ox + best[1], me.oy + best[2]
        old = me.ox, me.oy
        me.ox, me.oy = ox, oy
        segs = [s for s in self.segments() if s.la == lid]
        me.ox, me.oy = old
        if not segs:
            return me.ox, me.oy, []
        return ox, oy, segs

    # ---- saving
    def to_dict(self) -> dict:
        return {"v": 1, "laptops": [dict(asdict(l), monitors=[asdict(m) for m in l.monitors]) for l in self.laptops]}

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), separators=(",", ":"))

    @classmethod
    def from_dict(cls, d: dict) -> "Arrangement":
        laps = []
        for l in d.get("laptops", []):
            mons = [Monitor(**{k: v for k, v in m.items() if k in Monitor.__dataclass_fields__}) for m in l.get("monitors", [])]
            laps.append(Laptop(l["id"], l.get("name", ""), mons, float(l.get("ox", 0)), float(l.get("oy", 0)), bool(l.get("local", False))))
        return cls(laps)

    @classmethod
    def from_json(cls, s: str) -> "Arrangement":
        return cls.from_dict(json.loads(s))


def _align(a0, a1, b0, b1, threshold):
    """Shift that lines up the nearer pair of ends (start-start or end-end), or 0 if neither is close."""
    opts = [b0 - a0, b1 - a1]
    o = min(opts, key=abs)
    return o if abs(o) <= threshold else 0.0


def _touch(la, a, ra, lb, b, rb):
    l1, t1, r1, b1 = ra
    l2, t2, r2, b2 = rb
    out = []
    lo, hi = max(t1, t2), min(b1, b2)
    if hi - lo >= MIN_SEGMENT:
        if abs(r1 - l2) <= TOUCH:
            out.append(Segment(la, a, "right", lb, b, lo, hi, (r1 + l2) / 2))
        elif abs(l1 - r2) <= TOUCH:
            out.append(Segment(la, a, "left", lb, b, lo, hi, (l1 + r2) / 2))
    lo, hi = max(l1, l2), min(r1, r2)
    if hi - lo >= MIN_SEGMENT:
        if abs(b1 - t2) <= TOUCH:
            out.append(Segment(la, a, "bottom", lb, b, lo, hi, (b1 + t2) / 2))
        elif abs(t1 - b2) <= TOUCH:
            out.append(Segment(la, a, "top", lb, b, lo, hi, (t1 + b2) / 2))
    return out


# ---- this laptop's monitors
class _MONITORINFOEXW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD), ("szDevice", wintypes.WCHAR * 32)]


def enumerate_monitors() -> list[Monitor]:
    """This laptop's monitors in true pixels with their DPI. Ids are the display device names."""
    if sys.platform != "win32":
        return [Monitor("main", 0, 0, 1920, 1080, 96, True)]
    u = ctypes.WinDLL("user32")
    try:
        shcore = ctypes.WinDLL("shcore")
    except OSError:
        shcore = None
    # Per-monitor-aware for this thread only, so sizes are real pixels whatever the process is.
    old = None
    try:
        u.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        u.SetThreadDpiAwarenessContext.argtypes = (ctypes.c_void_p,)
        old = u.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
    except AttributeError:
        pass
    out: list[Monitor] = []
    PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

    def cb(h, hdc, rc, lp):
        info = _MONITORINFOEXW()
        info.cbSize = ctypes.sizeof(info)
        if not u.GetMonitorInfoW(h, ctypes.byref(info)):
            return True
        r = info.rcMonitor
        dpi = 96
        if shcore:
            dx, dy = wintypes.UINT(), wintypes.UINT()
            if shcore.GetDpiForMonitor(h, 0, ctypes.byref(dx), ctypes.byref(dy)) == 0:
                dpi = dx.value
        out.append(Monitor(info.szDevice, r.left, r.top, r.right - r.left, r.bottom - r.top, dpi, bool(info.dwFlags & 1)))
        return True
    try:
        u.EnumDisplayMonitors.argtypes = (wintypes.HDC, ctypes.c_void_p, PROC, wintypes.LPARAM)
        u.GetMonitorInfoW.argtypes = (wintypes.HMONITOR, ctypes.c_void_p)
        u.EnumDisplayMonitors(None, None, PROC(cb), 0)
    finally:
        if old:
            u.SetThreadDpiAwarenessContext(ctypes.c_void_p(old))
    out.sort(key=lambda m: (not m.primary, m.x, m.y))
    return out or [Monitor("main", 0, 0, 1920, 1080, 96, True)]
