"""End to end on loopback: two laptops, fake injectors, a fake input source, the real layout.

A sits left of B. Pushing through A's right edge lands on B's left edge; pushing back
through B's left edge (a return edge A sent from the layout) lands on A's right edge.
"""
import queue
import threading
import time

from test_link import Board, laptop, pair, two, wait  # noqa: F401  (two is a fixture)

from syncpad import linkinput as li
from syncpad import viewers, wire
from syncpad.layout import Arrangement, Laptop, Monitor
from syncpad.linkbackend import LinkBackend
from syncpad.linkclip import LinkClip
from syncpad.linkui import CONTROL

A1 = Monitor("A1", 0, 0, 1920, 1080, 96, True)
B1 = Monitor("B1", 0, 0, 1920, 1080, 96, True)


class FakeSource:
    def __init__(self):
        self.q = queue.Queue()
        self.edges, self.captures, self.started, self.stopped = [], [], None, False

    def start(self, edges=(), hotkeys=None, *, dwell_ms=0, watchdog_ms=500, heartbeat=True):
        self.started = dict(hotkeys=hotkeys, dwell_ms=dwell_ms)
        self.edges = list(edges)
        return True

    def set_edges(self, edges):
        self.edges = list(edges)
        return len(self.edges)

    def capture(self, on, x=0, y=0):
        self.captures.append((bool(on), x, y))
        return bool(on)

    def poll(self, timeout=0.0):
        out = []
        try:
            out.append(self.q.get(timeout=timeout))
            while True:
                out.append(self.q.get_nowait())
        except queue.Empty:
            pass
        return out

    def push(self, kind, a=0, b=0, c=0):
        self.q.put(li.LinkEvent(kind, a, b, c))

    def stop(self):
        self.stopped = True


class FakeOverlays:
    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        return lambda *a, **k: self.calls.append((name,) + a)


def drain(backend, ov):
    while not backend.ui_q.empty():
        backend.ui_q.get_nowait()(ov)


def setup(two):
    a, b, ia, ib = two
    b.link.target.monitors = lambda: [dict(id="B1", x=0, y=0, w=1920, h=1080, dpi=96, primary=True, name="")]
    sa, sb = pair(a, b)
    assert sa and sa == sb
    b.config.set_host_perms(a.config.host_id, control=True, clipboard=True)
    bid = b.config.host_id.hex()
    src = FakeSource()
    placed = []
    ba = LinkBackend(a.link, input_factory=lambda: src, monitors=lambda: [A1], cursor=lambda: (1919, 500),
                     set_cursor=lambda x, y: placed.append((x, y)), buttons=lambda: False)     # not this computer's mouse
    bb = LinkBackend(b.link, input_factory=None, monitors=lambda: [B1])
    events = []
    bb.set_listener(events.append)
    ba.root = bb.root = object()             # queue overlay calls; the test drains them
    c = a.link.controllers[b.config.host_id]
    assert wait(lambda: c.connected and b.link.target.sessions)
    assert wait(lambda: [m.id for m in ba._peer_monitors(bid)] == ["B1"])
    peer = next(p for p in ba.peers() if p.id == bid)
    arr = Arrangement([Laptop("local", "A", [A1], local=True)])
    arr.put(Laptop(bid, peer.name, peer.monitors))       # new laptops go to the right, tops aligned
    ba.set_layout(arr)
    ba.start()
    assert src.started is not None
    s = next(iter(b.link.target.sessions.values()))
    assert wait(lambda: s.spans is not None)
    return a, b, ia, ib, ba, bb, src, placed, events, c, s


def test_edge_cross_return_panic(two):
    a, b, ia, ib, ba, bb, src, placed, events, c, s = setup(two)
    try:
        # A's crossing edge comes from the layout: right side of A1, whole height.
        assert [(e.side, e.coord, e.start, e.end) for e in src.edges] == [(li.RIGHT, 1919, 0, 1079)]
        # B was told its left edge leads back.
        assert s.spans == [(wire.EDGE_LEFT, 0, 0, 1079)]

        src.push(li.EDGE, 0, li.POS_ONE // 2)
        assert wait(lambda: b.link.target.active is not None)
        assert wait(lambda: ("to", 0, 540) in ib.log)
        assert src.captures[-1][0] is True
        assert wait(lambda: any(p.status == CONTROL for p in ba.peers()))
        ov = FakeOverlays()
        drain(ba, ov)
        assert any(n[0] == "controlling" for n in ov.calls) and any(n[0] == "crossed" for n in ov.calls)
        who = viewers.crowd(b.link).facts().driver       # what the popup on B shows
        assert who and who[0] == a.config.host_id

        # Keys and buttons go across while controlling.
        src.push(li.KEY, 0x1E, 1)
        assert wait(lambda: 0x1E in ib.keys)
        src.push(li.KEY, 0x1E, 0)
        assert wait(lambda: 0x1E not in ib.keys)

        # Back through B's left edge: lands on A's right edge, capture off.
        ib.pos = [0, 270]
        src.push(li.MOVE, -256 * 40, 0)
        assert wait(lambda: placed)
        assert placed[-1] == (1919, 270)
        assert a.link.current is None and src.captures[-1][0] is False
        assert wait(lambda: b.link.target.active is None)

        # Cross again, hold a key, then panic: B lets go of everything, A pauses Link.
        src.push(li.EDGE, 0, 0)
        assert wait(lambda: b.link.target.active is not None)
        src.push(li.KEY, 0x2A, 1)
        assert wait(lambda: 0x2A in ib.keys)
        src.push(li.PANIC)
        assert wait(lambda: not ib.keys and b.link.target.active is None)
        assert a.link.current is None and a.link.paused_until > time.monotonic()
        assert not ba.crossed(0, 0.5)                  # paused: no crossing
    finally:
        ba.stop()
        bb.stop()
    assert src.stopped


def test_hotkey_switch_and_release(two):
    a, b, ia, ib, ba, bb, src, placed, events, c, s = setup(two)
    try:
        src.push(li.HOTKEY, li.HK_TOGGLE)
        assert wait(lambda: b.link.target.active is not None)
        src.push(li.HOTKEY, li.HK_TOGGLE)
        assert wait(lambda: b.link.target.active is None and a.link.current is None)
    finally:
        ba.stop()
        bb.stop()


def test_clipboard_through_backend(two, tmp_path):
    a, b, ia, ib, ba, bb, src, placed, events, c, s = setup(two)
    try:
        xa, xb = Board(), Board()
        a.link.clip = LinkClip(a.link, xa, tmp_path / "da", poll=0.02).start()
        b.link.clip = LinkClip(b.link, xb, tmp_path / "db", poll=0.02).start()
        xa.set_text("copied on A")
        assert wait(lambda: xb.value == "copied on A")
        ba.set_options({"clipboard": False})
        xa.set_text("not shared")
        time.sleep(0.3)
        assert xb.value == "copied on A"
    finally:
        ba.stop()
        bb.stop()


def test_pairing_through_backends(tmp_path):
    a, la, ia = laptop(tmp_path, "A")
    b, lb, ib = laptop(tmp_path, "B")
    try:
        ba, bb = LinkBackend(la, monitors=lambda: [A1]), LinkBackend(lb, monitors=lambda: [B1])
        ea, eb = [], []
        ba.set_listener(ea.append)
        bb.set_listener(eb.append)
        bh = b.config.host_id.hex()
        ba.found[bh] = {"h": bh, "name": "B", "addr": "127.0.0.1", "port": b.port}

        def answer():
            assert wait(lambda: any(e.kind == "request" for e in eb))
            req = next(e for e in eb if e.kind == "request")
            bb.confirm_pair(req.peer.id, True, {"control": True, "clipboard": True, "files": "ask"})
        threading.Thread(target=answer, daemon=True).start()
        t0 = time.monotonic()
        assert ba.start_pair(bh) == "------"                     # returns at once, the code follows
        assert time.monotonic() - t0 < 0.2
        assert wait(lambda: any(e.kind == "sas" for e in ea), 5)
        code = next(e for e in ea if e.kind == "sas").data
        assert len(code) == 6 and code.isdigit()
        assert wait(lambda: any(e.kind == "request" for e in eb))
        req = next(e for e in eb if e.kind == "request")
        assert req.data == code
        assert wait(lambda: any(e.kind == "paired" and e.data for e in ea), 5)
        assert wait(lambda: any(e.kind == "paired" and e.data for e in eb), 5)
        assert b.config.host_perms(a.config.host_id)["control"] is True
    finally:
        a.stop()
        b.stop()


def test_permissions_follow_their_request(tmp_path):
    """B accepts two requests in turn; each pairing gets the permissions chosen for its own request."""
    from syncpad.linkpair import PairRequest
    b, lb, ib = laptop(tmp_path, "B")
    try:
        bb = LinkBackend(lb, monitors=lambda: [B1])
        got = {}
        bb.set_perms = lambda pid, perms: got.__setitem__(pid, perms)
        r1, r2 = PairRequest("r1", "One", "111111", "fp", "1.1.1.1"), PairRequest("r2", "Two", "222222", "fp", "1.1.1.2")
        bb._on_request(r1)
        bb._on_request(r2)
        bb.confirm_pair("r1", True, {"control": False})
        bb.confirm_pair("r2", True, {"control": True})
        bb._on_paired("aa" * 8, "Two", "r2")                    # the second finishes first
        bb._on_paired("bb" * 8, "One", "r1")
        bb._on_paired("cc" * 8, "Code", None)                   # code pairing: defaults, nothing popped
        assert got == {"aa" * 8: {"control": True}, "bb" * 8: {"control": False}}
    finally:
        b.stop()


def test_file_question_goes_to_the_window_hook(tmp_path):
    """webapp sets backend.clip.on_ask; without it (no Tk root, no hook) files from an "ask" laptop are refused."""
    b, lb, ib = laptop(tmp_path, "B")
    try:
        bb = LinkBackend(lb, monitors=lambda: [B1])
        offer = {"files": [{"name": "a.txt", "size": 3}]}
        assert bb._ask("aa" * 8, offer, timeout=0.01) is False
        seen = []
        bb.clip.on_ask = lambda pid, o, timeout: seen.append((pid, o)) or True
        assert bb._ask("aa" * 8, offer) is True
        assert seen == [("aa" * 8, offer)]
        bb.clip.on_ask = None
        events = []
        bb.set_listener(events.append)
        bb.root = object()                      # the tkinter window: asks through a FileAsk event
        assert bb._ask("aa" * 8, offer, timeout=0.01) is False
        assert events and events[-1].kind == "ask" and events[-1].data.names == ["a.txt"]
    finally:
        b.stop()
