"""On-screen signs while one laptop drives another. None of them take clicks or focus.

* EdgeGlow: a lime strip on a shared edge. Brightens as the cursor nears it,
  flashes on crossing.
* CapturePill: "Controlling B · Scroll Lock to return", top centre. Slides in,
  shrinks to a dot after 2.5 s, and fills a ring while the panic chord is held.
* Badge: "Controlled by A" in a corner of the laptop being driven.
* Dim: darkens the controller's screens a little while it is away.

All windows are Tk Toplevels made WS_EX_LAYERED | TRANSPARENT | NOACTIVATE |
TOPMOST | TOOLWINDOW, so the mouse passes through and the taskbar never shows them.
Coordinates are true pixels (the process is per-monitor DPI aware).
"""
from __future__ import annotations

import ctypes
import time
import tkinter as tk
import tkinter.font as tkfont
from ctypes import wintypes

from PIL import Image, ImageDraw, ImageTk

from . import motion
from .motion import ease_out, mix

BG, S1, S2, S3 = "#0D0E10", "#191B1E", "#22252A", "#30353B"
INK, DIM, ACCENT, WARN = "#F1F3F2", "#8D949A", "#C8F250", "#FFB454"
FONT, SEMI = "Segoe UI", "Segoe UI Semibold"
KEY = "#010203"              # transparent colour for rounded corners

GWL_EXSTYLE = -20
WS_EX = 0x00080000 | 0x00000020 | 0x08000000 | 0x00000008 | 0x00000080   # LAYERED TRANSPARENT NOACTIVATE TOPMOST TOOLWINDOW


def click_through(win: tk.Toplevel) -> None:
    win.update_idletasks()
    try:
        u = ctypes.windll.user32
        u.GetWindowLongPtrW.restype = ctypes.c_ssize_t
        u.GetWindowLongPtrW.argtypes = (wintypes.HWND, ctypes.c_int)
        u.SetWindowLongPtrW.restype = ctypes.c_ssize_t
        u.SetWindowLongPtrW.argtypes = (wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t)
        h = int(win.frame(), 16)
        u.SetWindowLongPtrW(h, GWL_EXSTYLE, u.GetWindowLongPtrW(h, GWL_EXSTYLE) | WS_EX)
    except (OSError, ValueError, AttributeError, tk.TclError):
        pass


def _bare(root, alpha=0.0, key=False) -> tk.Toplevel:
    w = tk.Toplevel(root)
    w.withdraw()
    w.overrideredirect(True)
    w.attributes("-topmost", True)
    w.attributes("-alpha", alpha)
    w.configure(bg=KEY if key else BG)
    if key:
        w.attributes("-transparentcolor", KEY)
    return w


class _Fade:
    """Animates a window's alpha with the site's easing, interruptibly."""

    def __init__(self, win, ticker):
        self.win, self.ticker, self.value = win, ticker, 0.0
        self.a = self.b = 0.0
        self.t0, self.ms = 0.0, 1

    def to(self, target, ms):
        if motion.reduced_motion():
            ms = 1
        self.a, self.b, self.t0, self.ms = self.value, target, time.perf_counter(), max(1, ms)
        self.ticker.add(self._tick)

    def _tick(self, dt):
        t = min(1.0, (time.perf_counter() - self.t0) * 1000 / self.ms)
        self.value = self.a + (self.b - self.a) * ease_out(t)
        try:
            if self.value <= 0.004:
                self.win.withdraw()
            else:
                if self.win.state() == "withdrawn":
                    self.win.deiconify()
                    click_through(self.win)
                self.win.attributes("-alpha", self.value)
        except tk.TclError:
            return False
        return t < 1


class EdgeGlow:
    """A glow along one edge span. rect is (x, y, w, h) in screen pixels, side is which edge."""

    NEAR_PX, PEAK = 8, 0.6

    def __init__(self, root, ticker, rect, side, k=1.0):
        self.win = _bare(root)
        x, y, w, h = rect
        th = max(4, round(6 * k))
        if side in ("left", "right"):
            gx = x if side == "left" else x + w - th
            geo, size = (gx, y, th, h), (th, h)
        else:
            gy = y if side == "top" else y + h - th
            geo, size = (x, gy, w, th), (w, th)
        self.win.geometry("%dx%d+%d+%d" % (geo[2], geo[3], geo[0], geo[1]))
        im = Image.new("RGB", size, BG)
        d = ImageDraw.Draw(im)
        # Brightest on the very edge, falling off inwards.
        for i in range(th):
            c = mix(ACCENT, "#2a3310", (i / max(1, th - 1)) ** 1.4)
            if side == "left":
                d.line((i, 0, i, size[1]), fill=c)
            elif side == "right":
                d.line((th - 1 - i, 0, th - 1 - i, size[1]), fill=c)
            elif side == "top":
                d.line((0, i, size[0], i), fill=c)
            else:
                d.line((0, th - 1 - i, size[0], th - 1 - i), fill=c)
        self._img = ImageTk.PhotoImage(im)
        tk.Label(self.win, image=self._img, bd=0, bg=BG).place(x=0, y=0)
        self.fade = _Fade(self.win, ticker)
        self._near = None

    def near(self, distance_px):
        """The cursor is this far from the edge (None when it isn't heading there)."""
        target = 0.0 if distance_px is None or distance_px > self.NEAR_PX else self.PEAK * (1 - distance_px / (self.NEAR_PX + 1))
        if self._near is None or abs(target - self._near) > 0.03:
            self._near = target
            self.fade.to(target, 90)

    def flash(self):
        self.fade.value = 1.0
        try:
            self.win.deiconify()
            click_through(self.win)
            self.win.attributes("-alpha", 1.0)
        except tk.TclError:
            pass
        self._near = 0.0
        self.fade.to(0.0, 260)

    def destroy(self):
        try:
            self.win.destroy()
        except tk.TclError:
            pass


def _pill_image(w, h, k, fill=S1, ring=None):
    m = 4
    im = Image.new("RGB", (w * m, h * m), KEY)
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((0, 0, w * m - 1, h * m - 1), h * m // 2, fill=fill, outline=S3, width=max(1, round(k * m)))
    return ImageTk.PhotoImage(im.resize((w, h), Image.Resampling.LANCZOS))


class CapturePill:
    """Top centre of a monitor: which laptop is being driven and how to come back."""

    def __init__(self, root, ticker, monitor_rect, k=1.0):
        self.root, self.ticker, self.k = root, ticker, k
        self.mx, self.my, self.mw, _ = monitor_rect
        self.win = _bare(root, key=True)
        self.c = tk.Canvas(self.win, bg=KEY, highlightthickness=0, bd=0)
        self.c.place(x=0, y=0, relwidth=1, relheight=1)
        self.h = round(40 * k)
        self.full_w = 0
        self.width = motion.Spring(0, stiffness=300, damping=30)
        self.slide = 0.0
        self.t0 = 0.0
        self.alpha = 0.0
        self.panic = 0.0
        self._collapse = None
        self.text = ""
        self._imgs = {}

    def show(self, name, back="Scroll Lock"):
        self.text = f"Controlling {name}  ·  {back} to return"
        tw = tkfont.Font(family=SEMI, size=10).measure(self.text)
        self.full_w = tw + round(58 * self.k)
        self.width.snap(self.full_w)
        self.t0 = time.perf_counter()
        self.win.geometry("%dx%d+%d+%d" % (self.full_w, self.h + 4, self.mx + (self.mw - self.full_w) // 2, self.my + round(12 * self.k)))
        self.win.deiconify()
        click_through(self.win)
        self.ticker.add(self._tick)
        if self._collapse:
            self.root.after_cancel(self._collapse)
        self._collapse = self.root.after(2500, self.collapse)

    def collapse(self):
        self._collapse = None
        if self.panic <= 0:
            self.width.target = self.h
            self.ticker.add(self._tick)

    def expand(self):
        self.width.target = self.full_w
        self.ticker.add(self._tick)

    def hold(self, progress):
        """The panic chord has been held for this fraction of its 600 ms (0 when let go)."""
        self.panic = max(0.0, min(1.0, progress))
        if self.panic > 0:
            self.expand()
        elif not self._collapse:
            self._collapse = self.root.after(1200, self.collapse)
        self.ticker.add(self._tick)

    def hide(self):
        self.t0 = -1
        self.ticker.add(self._tick)

    def _img(self, w):
        w = max(self.h, int(w))
        if w not in self._imgs:
            if len(self._imgs) > 120:
                self._imgs.clear()
            self._imgs[w] = _pill_image(w, self.h, self.k)
        return self._imgs[w]

    def _tick(self, dt):
        rm = motion.reduced_motion()
        if self.t0 < 0:
            self.alpha = max(0.0, self.alpha - dt / 0.18)
            if self.alpha <= 0:
                self.win.withdraw()
                return False
        else:
            t = 1.0 if rm else min(1.0, (time.perf_counter() - self.t0) / 0.28)
            e = ease_out(t)
            self.alpha, self.slide = e, (1 - e) * -14 * self.k
        if rm:
            self.width.snap()
        else:
            self.width.step(dt)
        w = self.width.value
        c = self.c
        c.delete("all")
        x0 = (self.full_w - w) / 2
        y0 = 2 + self.slide
        c.create_image(x0, y0, image=self._img(w), anchor="nw")
        dot_x = x0 + self.h / 2
        r = 4.5 * self.k
        cy = y0 + self.h / 2
        c.create_oval(dot_x - r, cy - r, dot_x + r, cy + r, fill=ACCENT, outline="")
        if self.panic > 0:
            R = 11 * self.k
            c.create_oval(dot_x - R, cy - R, dot_x + R, cy + R, outline=S3, width=max(2, round(2 * self.k)))
            c.create_arc(dot_x - R, cy - R, dot_x + R, cy + R, start=90, extent=-359.9 * self.panic, style="arc",
                         outline=WARN, width=max(2, round(2.5 * self.k)))
        if w > self.full_w * 0.7:
            a = (w - self.full_w * 0.7) / (self.full_w * 0.3)
            c.create_text(dot_x + 16 * self.k, cy, text=self.text, anchor="w", font=(SEMI, 10), fill=mix(S1, INK, a))
        try:
            self.win.attributes("-alpha", max(0.01, self.alpha * 0.97))
        except tk.TclError:
            return False
        return not (self.width.done(0.5) and (self.t0 < 0 or time.perf_counter() - self.t0 > 0.3))

    def destroy(self):
        try:
            self.win.destroy()
        except tk.TclError:
            pass


class Badge:
    """'Controlled by A' in the bottom-right corner of the driven laptop's primary screen."""

    def __init__(self, root, ticker, monitor_rect, k=1.0):
        self.root, self.k = root, k
        self.win = _bare(root, key=True)
        self.rect = monitor_rect
        self.fade = _Fade(self.win, ticker)
        self.dot = None
        self.lbl = tk.Label(self.win, bd=0, bg=KEY, compound="center", fg=INK, font=(SEMI, 10))
        self.lbl.place(x=0, y=0)

    def show(self, name):
        text = f"Controlled by {name}"
        fnt = tkfont.Font(family=SEMI, size=10)
        w, h = fnt.measure(text) + round(52 * self.k), round(36 * self.k)
        self._img = _pill_image(w, h, self.k)
        self.lbl.config(image=self._img, text="     " + text)
        # A lime dot drawn into the label via a small canvas overlay.
        if self.dot is not None:
            self.dot.destroy()
        self.dot = dot = tk.Canvas(self.win, width=round(10 * self.k), height=round(10 * self.k), bg=S1, highlightthickness=0, bd=0)
        dot.create_oval(1, 1, round(9 * self.k), round(9 * self.k), fill=ACCENT, outline="")
        dot.place(x=round(16 * self.k), y=(h - round(10 * self.k)) // 2)
        mx, my, mw, mh = self.rect
        self.win.geometry("%dx%d+%d+%d" % (w, h, mx + mw - w - round(20 * self.k), my + mh - h - round(64 * self.k)))
        self.fade.to(0.96, 200)

    def hide(self):
        self.fade.to(0.0, 200)

    def destroy(self):
        try:
            self.win.destroy()
        except tk.TclError:
            pass


class Dim:
    """A 12 % shade over each of this laptop's screens."""

    def __init__(self, root, ticker, monitor_rects, amount=0.12):
        self.amount = amount
        self.rects = tuple(monitor_rects)
        self.wins = []
        self.fades = []
        for (x, y, w, h) in monitor_rects:
            win = _bare(root)
            win.configure(bg="#000000")
            win.geometry("%dx%d+%d+%d" % (w, h, x, y))
            self.wins.append(win)
            self.fades.append(_Fade(win, ticker))

    def show(self):
        for f in self.fades:
            f.to(self.amount, 220)

    def hide(self):
        for f in self.fades:
            f.to(0.0, 180)

    def destroy(self):
        for w in self.wins:
            try:
                w.destroy()
            except tk.TclError:
                pass


class Overlays:
    """Owns every overlay for one laptop. The link controller drives it."""

    def __init__(self, root, k=1.0):
        self.root, self.k = root, k
        self.ticker = motion.Ticker(root)
        self.glows: dict[tuple, EdgeGlow] = {}
        self.pill = self.badge = self.dim = None
        self._driving = self._driven = None      # what is on screen now: status repeats every second

    def set_edges(self, spans):
        """spans: [(key, (x, y, w, h), side)] for each shared edge span on this laptop."""
        for g in self.glows.values():
            g.destroy()
        self.glows = {key: EdgeGlow(self.root, self.ticker, rect, side, self.k) for key, rect, side in spans}

    def near(self, key, distance_px):
        g = self.glows.get(key)
        if g:
            g.near(distance_px)

    def crossed(self, key):
        g = self.glows.get(key)
        if g:
            g.flash()

    def controlling(self, name, monitor_rect, monitors=(), dim=True, back="Scroll Lock"):
        now = (name, tuple(monitor_rect), tuple(monitors), dim, back)
        if now == self._driving:
            return
        old, self._driving = self._driving, now
        if old and old[1] != now[1] and self.pill:        # the screens changed under them
            self.pill.destroy()
            self.pill = None
        if self.dim and (not dim or self.dim.rects != now[2]):
            self.dim.destroy()
            self.dim = None
        if self.pill is None:
            self.pill = CapturePill(self.root, self.ticker, monitor_rect, self.k)
        self.pill.show(name, back)
        if dim and monitors:
            if self.dim is None:
                self.dim = Dim(self.root, self.ticker, monitors)
            self.dim.show()

    def panic(self, progress):
        if self.pill:
            self.pill.hold(progress)

    def released(self):
        if self._driving is None:
            return
        self._driving = None
        if self.pill:
            self.pill.hide()
        if self.dim:
            self.dim.hide()

    def controlled_by(self, name, monitor_rect):
        now = (name, tuple(monitor_rect))
        if now == self._driven:
            return
        self._driven = now
        if self.badge is not None and tuple(self.badge.rect) != now[1]:
            self.badge.destroy()
            self.badge = None
        if self.badge is None:
            self.badge = Badge(self.root, self.ticker, monitor_rect, self.k)
        self.badge.show(name)

    def free(self):
        self._driven = None
        if self.badge:
            self.badge.hide()

    def close(self):
        self.ticker.cancel()
        for g in self.glows.values():
            g.destroy()
        for o in (self.pill, self.badge, self.dim):
            if o:
                o.destroy()


if __name__ == "__main__":
    # A short show of every overlay on the primary screen.
    from .layout import enumerate_monitors
    root = tk.Tk()
    root.withdraw()
    ms = enumerate_monitors()
    p = ms[0]
    rect = (p.x, p.y, p.w, p.h)
    ov = Overlays(root, p.dpi / 96)
    ov.set_edges([("r", (p.x, p.y + p.h // 4, p.w, p.h // 2), "right")])
    seq = [(300, lambda: ov.near("r", 6)), (700, lambda: ov.near("r", 1)), (1100, lambda: ov.crossed("r")),
           (1200, lambda: ov.controlling("Travel laptop", rect, [(m.x, m.y, m.w, m.h) for m in ms])),
           (4200, lambda: ov.panic(0.3)), (4500, lambda: ov.panic(0.7)), (4800, lambda: ov.panic(0)),
           (5200, lambda: ov.controlled_by("Desk PC", rect)), (7500, ov.released), (7600, ov.free), (8400, root.destroy)]
    for ms_, fn in seq:
        root.after(ms_, fn)
    root.mainloop()
