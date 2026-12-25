"""In the tray SyncPad sleeps until something happens. These are the things that must still wake it at once,
and a budget for how often it may wake when nothing does."""
import ctypes
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from test_link import Board, two, wait  # noqa: F401  (two is a fixture)
from test_linkbackend import FakeOverlays, drain, setup
from test_webapp import _app

from syncpad import clipnote, linkinput, netif, windrag, winclip
from syncpad.linkclip import LinkClip
from syncpad.linkdrag import DragManager, NullNative
from syncpad.linkui import LinkEvent, PeerInfo

SOON = 0.5          # generous for a busy test computer; none of the slow fallback looks is this quick


# ---- the window's pump
@pytest.fixture
def app(tmp_path, monkeypatch):
    before = set(threading.enumerate())          # other tests leave pumps behind
    a, server = _app(tmp_path, monkeypatch)
    a.pumps = [t for t in threading.enumerate() if t.name == "syncpad-pump" and t not in before]
    time.sleep(0.3)                     # its first round is over: from here on it sleeps
    yield a
    a.quitting = True
    a.wake.set()
    a.overlay.stop(wait=5)
    server.stop()


def test_a_tray_command_opens_the_window_at_once(app):
    app.q.put("show")
    assert app.want_show.wait(SOON)


def test_a_refresh_reaches_the_pump_at_once(app, monkeypatch):
    seen = threading.Event()
    monkeypatch.setattr(app.mirror, "refresh", seen.set)
    app.server.on_change()
    assert seen.wait(SOON)


def test_a_link_event_is_handled_at_once(app):
    app._link_in(LinkEvent("status", PeerInfo("ab", "Travel laptop")))
    time.sleep(0.2)
    assert "ab" not in app.peers                    # every second from every laptop: not worth waking for
    app._link_in(LinkEvent("request", PeerInfo("cd", "Travel laptop"), "123456"))
    assert app.want_show.wait(SOON) and "cd" in app.waiting
    assert "ab" in app.peers                        # and nothing that came before is lost


def test_quit_ends_the_wait_and_the_pump(app):
    app.q.put("quit")
    assert app.want_show.wait(SOON) and app.quitting
    assert wait(lambda: app.pumps and not any(t.is_alive() for t in app.pumps), SOON)


def test_the_page_gets_its_pace_when_the_window_opens(app):
    got = []

    class Window:
        def evaluate_js(self, s):
            got.append(s)
    app.window, app.page_ready = Window(), True
    app.wake.set()                                  # as _open_window does
    time.sleep(0.3)
    got.clear()
    app.emit("maximized", True)                     # nothing wakes the pump for this one: it looks by itself
    assert wait(lambda: any("maximized" in s for s in got), SOON)
    app.window = None


# ---- the clipboard, without touching the real one
class Clip:
    """A clipboard for winclip.Watcher."""

    def __init__(self, monkeypatch):
        self.n, self.text = 1, ""
        monkeypatch.setattr(winclip, "sequence", lambda: self.n)
        monkeypatch.setattr(winclip, "get_text", lambda skip_secrets=False: self.text)
        monkeypatch.setattr(winclip, "set_text", lambda s, secret=False: self.put(s))

    def put(self, s, tell=True):
        self.text, self.n = s, self.n + 1
        if tell:
            clipnote._tell()
            time.sleep(0.15)                        # the news is quicker than the way back to put()
        return True


def test_windows_news_reaches_everybody():
    a, b = clipnote.changes(), clipnote.changes()
    try:
        assert clipnote._hwnd, "Windows does not tell; the slow way is used"
        u = ctypes.WinDLL("user32")
        u.PostMessageW(ctypes.c_void_p(clipnote._hwnd), clipnote.WM_CLIPBOARDUPDATE, None, None)
        assert a.wait(SOON) and b.wait(SOON)
    finally:
        clipnote.forget(a)
        clipnote.forget(b)


def test_a_copy_is_seen_at_once_and_our_own_is_not(monkeypatch):
    clip, got = Clip(monkeypatch), []
    w = winclip.Watcher(got.append)
    w.start()
    time.sleep(0.1)
    clip.put("from another program")
    assert wait(lambda: got == ["from another program"], SOON)
    w.put("from the phone")
    time.sleep(0.4)
    assert got == ["from another program"]


def test_a_copy_nobody_told_about_is_found_too(monkeypatch):
    monkeypatch.setattr(clipnote, "LOOK", 0.2)
    clip, got = Clip(monkeypatch), []
    winclip.Watcher(got.append).start()
    clip.put("lost news", tell=False)
    assert wait(lambda: got == ["lost news"], 2)


def test_the_laptops_clipboard_wakes_and_stops_at_once():
    class NewsBoard(Board):
        def changes(self):
            return clipnote.changes()

    class Link:
        config = None

        def connected_peers(self):
            return []
    board = NewsBoard()
    c = LinkClip(Link(), board, "x")
    got = []
    c.offer_snapshot = got.append
    c.start()
    time.sleep(0.1)
    board.set_text("hello")
    clipnote._tell()
    assert wait(lambda: got == [{"text": "hello"}], SOON)
    news = c._news
    c.stop()
    assert news not in clipnote._events


# ---- links between laptops
def test_signs_of_life_only_while_capturing():
    """The watchdog lets go after 500 ms of silence: they must be there at once, and all the time."""
    class Source:
        captured = False
        _hb_stop, _hb_on = threading.Event(), threading.Event()

        def __init__(self):
            self.beats = []

        def heartbeat(self):
            self.beats.append(time.monotonic())
    s = Source()
    t = threading.Thread(target=linkinput._beats, args=(s,), daemon=True)
    t.start()
    time.sleep(0.4)
    assert not s.beats
    for _ in range(2):                              # and again after a rest
        s.beats.clear()
        s.captured = True
        s._hb_on.set()
        t0 = time.monotonic()
        time.sleep(2.6)                             # longer than the two seconds it goes on by itself
        at = [t0, *s.beats, time.monotonic()]
        assert max(b - a for a, b in zip(at, at[1:])) < 0.45
        s.captured = False
        time.sleep(2.4)
        n = len(s.beats)
        time.sleep(0.4)
        assert len(s.beats) == n
    s._hb_stop.set()
    s._hb_on.set()
    t.join(1)
    assert not t.is_alive()


def test_edge_strips_hear_when_a_laptop_comes_and_goes():
    class Native(NullNative):
        wakes = 0

        def start(self, on_enter, on_leave, on_drop, wanted=None):
            self.wanted = wanted

        def wake(self):
            self.wakes += 1

    class Target:
        sessions = {}

    class Link:
        target, controllers = Target(), {}
    link, native = Link(), Native()
    d = DragManager(link, native).start()
    try:
        d.changed()
        assert not native.wanted() and native.wakes == 0
        link.target.sessions = {1: object()}
        d.changed()
        d.changed()
        assert native.wanted() and native.wakes == 1
        link.target.sessions = {}
        d.changed()
        assert not native.wanted() and native.wakes == 2
    finally:
        d.stop()


def test_edge_strips_look_at_the_button_only_while_wanted(monkeypatch):
    """No window comes up: showing the strips is only written down."""
    looks, shown, down, there = [], [], [0], [False]
    monkeypatch.setattr(windrag.EdgeStrips, "_rects", lambda self: [(-32000, -32000, 2, 50)])
    monkeypatch.setattr(windrag.u32, "GetAsyncKeyState", lambda vk: looks.append(1) or down[0])
    monkeypatch.setattr(windrag.u32, "SetWindowPos", lambda *a: shown.append(bool(a[-1] & windrag.SWP_SHOWWINDOW)))
    s = windrag.EdgeStrips()
    s.wanted = lambda: there[0]
    s.start(lambda f: None, lambda: None, lambda: None)
    try:
        time.sleep(0.6)
        assert not looks
        there[0] = True
        s.wake()
        assert wait(lambda: looks, SOON)
        down[0] = -0x8000
        assert wait(lambda: shown == [True], SOON)
        there[0] = False                            # the laptop went away in the middle of it
        s.wake()
        assert wait(lambda: shown == [True, False], SOON)
        n = len(looks)
        time.sleep(0.6)
        assert len(looks) == n
    finally:
        s.stop()


def test_the_drag_card_moves_only_while_it_is_there(monkeypatch):
    drawn, frames = [], []
    monkeypatch.setattr(windrag.Ghost, "_blit", lambda self, *a: drawn.append(1))
    real = windrag.Ghost._frame
    monkeypatch.setattr(windrag.Ghost, "_frame", lambda self: (frames.append(1), real(self)))
    g = windrag.Ghost()
    time.sleep(0.3)
    assert not frames
    for _ in range(2):                              # and again after a rest
        drawn.clear()
        g.show("Report.pdf", "2 MB", 1)
        assert wait(lambda: len(drawn) > 10, 2)
        g.hide()
        assert wait(lambda: not g.visible, 1)
        time.sleep(0.1)
        n = len(frames)
        time.sleep(0.3)
        assert len(frames) == n


def test_the_glow_follows_the_pointer_and_rests_during_control(two):  # noqa: F811
    a, b, ia, ib, ba, bb, src, placed, events, c, s = setup(two)
    at, ov = [(900, 500)], FakeOverlays()
    ba._cursor, ba.overlays = lambda: at[0], ov

    def near():
        drain(ba, ov)
        said = [x[2] for x in ov.calls if x[0] == "near"]           # edges set up anew hear the same once more
        return [d for i, d in enumerate(said) if not i or d != said[i - 1]]
    threading.Thread(target=ba._glow_loop, args=(ba.root,), daemon=True).start()
    try:
        assert wait(lambda: near() == [None], SOON)
        time.sleep(1.2)                             # the pointer lies still: looks get rarer, and say nothing
        assert near() == [None]
        at[0] = (1917, 500)
        assert wait(lambda: near() == [None, 2], SOON)
        a.link.current = c                          # in control: the edge is that laptop's business now
        time.sleep(0.3)
        at[0] = (1919, 500)
        time.sleep(0.3)
        assert near() == [None, 2]
        a.link.current = None
        ba._on_status(b.config.host_id.hex(), c.status())
        assert wait(lambda: near() == [None, 2, 0], SOON)
    finally:
        ba.stop()
        bb.stop()


def test_a_cable_is_seen_at_once(monkeypatch):
    found = []
    monkeypatch.setattr(netif, "adapters", lambda: list(found) or [netif.Adapter("Wi-Fi", type="wifi")])
    monkeypatch.setattr(netif, "has_usb4", lambda: False)
    looks, w = [], netif.Watcher()
    w.on_tick = lambda: looks.append(1)
    w.start()
    try:
        assert wait(lambda: looks, 1)
        w._keen = 0.0
        w._wake.set()                               # now it rests
        time.sleep(0.2)
        n = len(looks)
        time.sleep(2.3)
        assert len(looks) == n
        found.append(netif.Adapter("cable", type="ethernet", mbps=1000, ipv4=[("169.254.1.1", 16)]))
        w._news()                                   # Windows: something changed
        assert wait(w.cables, SOON)
        w._keen = 0.0
        w._wake.set()
        time.sleep(0.2)
        n = len(looks)
        w.look()                                    # the page is open
        assert wait(lambda: len(looks) > n, SOON)
    finally:
        w.stop()


# ---- all of it together, in a process of its own (Tk, and nothing else that runs in this one)
TOGETHER = r'''
import ctypes, os, shutil, sys, tempfile, threading, time
from ctypes import wintypes as W
tmp = tempfile.mkdtemp(prefix="syncpad-idle-")
os.environ["LOCALAPPDATA"] = os.environ["APPDATA"] = tmp
from syncpad import webapp, winclip, linkboard, linkbackend, windrag
from syncpad.config import Config
from syncpad.server import Server
from syncpad.usb import Usb
winclip.get_text = lambda skip_secrets=False: None
linkboard.WinBoard.get = lambda self: None
windrag.EdgeStrips._rects = lambda self: []
webapp.tidy = lambda: None
webapp.autostart_enabled = lambda: False
webapp.WebApp._tray = lambda self: None
c = Config(tmp)
c.settings["updates"] = False
s = Server(c, None, port=0, discovery_port=0, bind="127.0.0.1").start()
s.enable_link()
s.watch_lock()
linkbackend.install(s, input_factory=None)
u = Usb(s.port)
u.adb = None
app = webapp.WebApp(c, s, u, hidden=True)

ran = threading.Event()
while app.overlay.caller is None:
    time.sleep(.05)
time.sleep(1.5)
t0 = time.perf_counter()
app.overlay.call(lambda o: ran.set())
assert ran.wait(5)
print("tk", time.perf_counter() - t0)
ran.clear()
t0 = time.perf_counter()
s.link_backend.ui(lambda o: ran.set())
assert ran.wait(5)
print("ui", time.perf_counter() - t0)

class T(ctypes.Structure):
    _fields_ = [("times", ctypes.c_longlong * 3), ("wait", W.ULONG), ("start", ctypes.c_void_p), ("pid", ctypes.c_void_p),
                ("tid", ctypes.c_void_p), ("prio", W.LONG * 2), ("switches", W.ULONG), ("state", W.ULONG), ("reason", W.ULONG)]

def switches():
    """Every thread's context switches so far (SYSTEM_PROCESS_INFORMATION)."""
    n = 1 << 21
    while True:
        b = ctypes.create_string_buffer(n)
        if ctypes.WinDLL("ntdll").NtQuerySystemInformation(5, b, n, None) == 0:
            break
        n *= 2
    at, p = 0, ctypes.addressof(b)
    while True:
        step, threads = W.ULONG.from_address(p + at).value, W.ULONG.from_address(p + at + 4).value
        if (ctypes.c_void_p.from_address(p + at + 0x50).value or 0) == os.getpid():
            return {t.tid: t.switches for t in (T * threads).from_address(p + at + 0x100)}
        at += step

app.link.link.net._keen = 0
time.sleep(2.5)
best = 1e9
for _ in range(3):              # the quietest of three: a busy computer interrupts threads too
    a = switches()
    time.sleep(3)
    b = switches()
    best = min(best, sum(n - a.get(t, 0) for t, n in b.items()) / 3)
print("wakes", best)
t0 = time.perf_counter()
app.quitting = True
app.wake.set()
app._shutdown()
app.overlay._thread.join(5)
assert not app.overlay._thread.is_alive()
print("stop", time.perf_counter() - t0, flush=True)
shutil.rmtree(tmp, ignore_errors=True)
os._exit(0)
'''


def test_wakes_rarely_and_reacts_at_once():
    out = subprocess.run([sys.executable, "-c", TOGETHER], cwd=Path(__file__).resolve().parent.parent, capture_output=True,
                         text=True, timeout=60)
    got = dict(l.split() for l in out.stdout.splitlines())
    assert "stop" in got, out.stderr
    print(got)
    assert float(got["tk"]) < SOON and float(got["ui"]) < SOON and float(got["stop"]) < 2
    assert float(got["wakes"]) < 60                 # about 8 when this was written; 450 before


def test_the_other_computer_on_usb4_is_asked_for_when_it_matters(monkeypatch):
    """The slow part of a look: always for the open page, else now and then or when something changed."""
    asked, found = [], [netif.Adapter("Wi-Fi", type="wifi")]
    monkeypatch.setattr(netif, "adapters", lambda: list(found))
    monkeypatch.setattr(netif, "has_usb4", lambda: True)
    monkeypatch.setattr(netif, "usb4_peer", lambda: asked.append(1) or True)
    w = netif.Watcher()
    w.refresh()
    w.refresh()
    assert len(asked) == 1 and w.peer_seen
    w.look()
    w.refresh()
    w.refresh()
    assert len(asked) == 3
    w._page = 0.0
    found.append(netif.Adapter("cable", type="usb4", ipv4=[("169.254.1.1", 16)]))
    w.refresh()
    assert not w.peer_seen and len(asked) == 3      # its network is up: nothing to explain
    found.pop()
    w.refresh()
    assert w.peer_seen and len(asked) == 4


def test_the_window_is_told_at_once_and_otherwise_left_alone(app, monkeypatch):
    """News reaches the page without waiting for the next look, and nothing is computed eight times a second for nobody."""
    class Page:
        native, got = None, []

        def evaluate_js(self, s):
            self.got.append((time.monotonic(), s))
    rounds, pump = [], app._pump
    monkeypatch.setattr(app, "_pump", lambda: (rounds.append(1), pump()))
    page = app.window = Page()
    app.page_ready = True
    app.wake.set()
    time.sleep(1.5)
    n = len(rounds)
    time.sleep(3)
    assert len(rounds) - n <= 8
    t = time.monotonic()
    app.emit("probe", 1)
    assert wait(lambda: any("probe" in s for _, s in page.got), SOON)
    assert next(at for at, s in page.got if "probe" in s) - t < 0.3
    app.small = True                                        # minimized
    time.sleep(1.2)
    n = len(rounds)
    time.sleep(3)
    assert len(rounds) - n <= 4
    app.window = None


def test_a_closed_window_gives_its_memory_back_unless_somebody_is_at_work(app, monkeypatch):
    done = []
    monkeypatch.setattr(app, "_tidy_memory", lambda: done.append(1))
    app._tidy_later(0.05)
    assert wait(lambda: done, 1)
    app._tidy_later(0.2)
    app._used += 1                                          # opened again meanwhile
    time.sleep(0.4)
    assert len(done) == 1
