"""Things that went wrong in the first Link release (0.8.0) and must not come back."""
import json
import socket
import threading
import time
from pathlib import Path

import pytest
from test_link import Board, laptop, pair, ready, two, wait  # noqa: F401  (two is a fixture)
from test_linkbackend import A1, B1, FakeSource, setup
from test_linkfiles import _drag_pair

from syncpad import linkinput as li
from syncpad import linkpair, remote, webapp, wire
from syncpad.layout import Monitor
from syncpad.linkbackend import LinkBackend
from syncpad.linkclip import LinkClip


class Capture:
    """An input source that only remembers whether this laptop's mouse is taken away."""

    def __init__(self, slow=0.0):
        self.on, self.slow = False, slow

    def capture(self, on):
        if on:
            time.sleep(self.slow)
        self.on = on


# ---- the mouse is never left captured with nobody controlled
def test_refused_control_gives_the_mouse_back(two):
    a, b, _, _ = two
    c = ready(a, b, control=False)                       # B says no, faster than A captures
    src = Capture(slow=0.15)
    a.link.attach_source(src)
    a.link.connect(b.config.host_id)
    assert wait(lambda: a.link.current is None and not src.on)
    time.sleep(0.2)
    assert a.link.current is None and not src.on and not c.entered


def test_switch_to_a_laptop_that_is_gone_gives_the_mouse_back(two):
    a, b, _, _ = two
    c = ready(a, b)
    src = Capture()
    a.link.attach_source(src)
    assert a.link.connect(b.config.host_id) and src.on

    class Gone:
        device_id, name, connected, entered, ch = b"x" * 8, "Gone", False, False, None

        def enter(self, *k, **kw):
            return False
    assert not a.link._enter(Gone(), 0, 0.5)
    assert a.link.current is None and not src.on
    assert wait(lambda: b.link.target.active is None) and not c.entered


def test_switch_hotkey_skips_a_forgotten_laptop(two):
    a, b, _, _ = two
    c = ready(a, b)

    class Old:
        connected = False
    a.link.last = Old()
    a.link.feed(("hotkey", "switch"))
    assert a.link.current is c


def test_panic_keys_mean_nothing_while_idle(two):
    a, b, _, _ = two
    ready(a, b)
    assert not a.link.feed(("panic",)) and a.link.paused_until == 0
    a.link.paused_until = float("inf")                   # paused by hand: panic must not shorten it
    a.link.current = None
    b.link.paused_until = 0.0
    assert not a.link.feed(("panic",)) and a.link.paused_until == float("inf")


def test_panic_on_the_controlled_laptop(two):
    a, b, _, _ = two
    ready(a, b)
    a.link.connect(b.config.host_id)
    assert wait(lambda: b.link.target.active is not None)
    bb = LinkBackend(b.link, input_factory=None, monitors=lambda: [B1])
    said = []
    bb.set_listener(lambda e: said.append(e.data) if e.kind == "warn" else None)
    bb.handle_input(li.LinkEvent(li.PANIC))
    assert b.link.target.active is None and "30 seconds" in said[-1]
    assert wait(lambda: a.link.current is None)
    n = len(said)
    bb.handle_input(li.LinkEvent(li.PANIC))              # held again with nobody in control
    assert len(said) == n


# ---- state and connection
def test_unlocked_laptop_is_connected_again(two):
    a, b, _, _ = two
    c = ready(a, b)
    a.link.connect(b.config.host_id)
    assert wait(lambda: b.link.target.active is not None)
    laptop.flags["B"] = wire.ST_LOCKED
    assert wait(lambda: c.state == "locked")
    laptop.flags["B"] = 0
    assert wait(lambda: c.state == "connected")


def test_a_new_address_is_found(two, monkeypatch):
    from syncpad.link import LinkController
    a, b, _, _ = two
    pair(a, b)
    a.config.devices[b.config.host_id]["addrs"] = []
    asked = []
    c = LinkController(a.config, b.config.host_id, addrs=["127.0.0.9"], port=1,
                       finder=lambda d: asked.append(d) or ("127.0.0.1", b.port))
    c.start()
    try:
        assert wait(lambda: c.connected, 6) and asked[0] == b.config.host_id
    finally:
        c.stop()


def test_holding_a_button_stays_on_the_laptop(two):
    a, b, _, ib = two
    c = ready(a, b)
    c.enter(wire.EDGE_LEFT, 0.5)
    assert wait(lambda: b.link.target.active is not None)
    c.button(0, True)
    c.move(-50 * 256, 0)
    assert wait(lambda: ib.moved[0] <= -50)
    time.sleep(0.1)
    assert b.link.target.active is not None and c.entered  # selecting text up to the edge
    c.button(0, False)
    c.move(-5 * 256, 0)
    assert wait(lambda: b.link.target.active is None and not c.entered)


def test_button_held_does_not_cross_from_here(two):
    s = setup(two)
    ba, src = s[4], s[6]
    try:
        ba._buttons = lambda: True
        assert not ba.crossed(0, 0.5)
        ba._buttons = lambda: False
        assert ba.crossed(0, 0.5)
        assert src.captures[-1][0]
    finally:
        ba.stop()


def test_screens_that_change_move_the_edges(two):
    a, b, _, _, ba, bb, src, _, _, c, sess = setup(two)
    try:
        ba.screens_changed([Monitor("A1", 0, 0, 2560, 1440, 96, True)])
        assert src.edges[0].coord == 2559
        assert wait(lambda: sess.monitors != [])
        b.link.target.monitors = lambda: [dict(id="B1", x=0, y=0, w=1280, h=720, dpi=96, primary=True, name="")]
        b.link.screens_changed()
        assert wait(lambda: c.monitors()[0]["w"] == 1280)
        assert wait(lambda: sess.spans[0][3] <= 719)      # B's way back fits its new height
    finally:
        ba.stop()


def test_old_window_mode_means_keys_only(two):
    s = setup(two)
    a, ba = s[0], s[4]
    try:
        ba.settings["link_mode"] = "window"          # saved by 0.8
        ba._edges_update()
        assert ba._mode() == "hotkey" and not ba.edges
        ba.handle_input(li.LinkEvent(li.HOTKEY, li.HK_TOGGLE))
        assert a.link.current is not None
    finally:
        ba.stop()


def test_remote_window_click_carries_its_place(two):
    a, b, _, ib = two
    c = ready(a, b)
    c.enter(wire.EDGE_LEFT, at=(10, 10))
    assert wait(lambda: b.link.target.active is not None)
    c._sendto = lambda *k: None                          # every pointer packet is lost
    c.absolute(700, 400)
    c.button(0, True)
    assert wait(lambda: ("btn", 0, True) in ib.log)
    assert ib.log.index(("to", 700, 400)) < ib.log.index(("btn", 0, True))


# ---- pairing
def test_nobody_in_the_middle_can_change_the_keys_afterwards(two, monkeypatch):
    a, b, _, _ = two
    asked = []
    b.link.on_pair_request = asked.append
    monkeypatch.setattr(linkpair, "_commit", lambda part: bytes(32))
    s = socket.create_connection(("127.0.0.1", b.port), 5)
    monkeypatch.undo()
    b.link.on_pair_request = asked.append
    try:
        s.sendall(linkpair.HEAD.pack(linkpair.MAGIC, linkpair.VERSION, 0, a.config.host_id, bytes(15)))
        assert wire.recv_exact(s, 1) == b"\x01"
        s.sendall(b"\x11" * 32)                          # a promise the keys below do not keep
        linkpair._recv_part(s)
        s.sendall(linkpair._part(linkpair.public_of(b"\x07" * 32), linkpair.public_of(b"\x08" * 32),
                                 {"name": "Mallory", "h": a.config.host_id.hex(), "p": 1}))
        s.settimeout(3)
        assert s.recv(1) == b"" and not asked
    finally:
        s.close()


def test_a_request_that_was_given_up_goes_away(two):
    a, b, _, _ = two
    bb = LinkBackend(b.link, input_factory=None, monitors=lambda: [B1])
    kinds, cancel = [], threading.Event()
    bb.set_listener(lambda e: (kinds.append(e.kind), cancel.set() if e.kind == "request" else None))
    with pytest.raises(linkpair.PairError):
        a.link.pair_start("127.0.0.1", b.port, cancel=cancel)
    assert wait(lambda: "request_gone" in kinds)


# ---- clipboard and files
def test_asking_about_files_does_not_hold_up_the_keys(two, tmp_path):
    a, b, _, _ = two
    ready(a, b)
    a.link.clip = LinkClip(a.link, Board(), tmp_path / "da", poll=9)
    b.link.clip = LinkClip(b.link, Board(), tmp_path / "db", poll=9)
    answer, asked = threading.Event(), threading.Event()
    b.link.clip.on_ask = lambda peer, offer: (asked.set(), answer.wait(5))[1]
    f = tmp_path / "x.txt"
    f.write_text("hi")
    data = bytes([wire.L_CLIP]) + json.dumps(a.link.clip.describe(a.link.clip._remember("clip", {"files": [str(f)]}),
                                                                 {"files": [str(f)]})).encode()
    t = time.monotonic()
    b.link.clip.on_message(a.config.host_id, data, lambda d: None)
    assert time.monotonic() - t < 0.5 and asked.wait(2)
    answer.set()
    assert wait(lambda: b.link.clip.board.files)
    assert Path(b.link.clip.board.files[0]).read_text() == "hi"


def test_copied_file_that_vanished_and_many_offers(two, tmp_path):
    a, b, _, _ = two
    clip = LinkClip(a.link, Board(), tmp_path / "d", poll=9)
    assert clip.describe("abcdef", {"files": [str(tmp_path / "gone.txt")]})["files"] == [{"name": "gone.txt", "size": 0}]
    for i in range(100):
        clip.keep(b"p", "%06d" % i, {})
    assert len(clip._pending) == 32 and (b"p", "000099") in clip._pending


def test_fetch_gives_up_when_the_laptop_leaves(two, tmp_path):
    a, b, _, _ = two
    clip = LinkClip(a.link, Board(), tmp_path / "d", poll=9)
    clip.keep(b"nobody!!", "abcdef", {"files": [{"name": "x", "size": 5}, {}]})
    t = time.monotonic()
    assert clip.fetch(b"nobody!!", "abcdef") is None
    assert time.monotonic() - t < 8 and not list((tmp_path / "d").iterdir())


def test_files_setting_off_means_none(two, tmp_path):
    a, b, _, _ = two
    ready(a, b)
    b.config.set_host_perms(a.config.host_id, files=True)
    b.config.settings["link_files"] = False
    clip = LinkClip(b.link, Board(), tmp_path / "d", poll=9)
    got = []
    clip.fetch = lambda *k, **kw: got.append(k)
    clip.on_message(a.config.host_id, bytes([wire.L_CLIP]) + json.dumps(
        {"id": "abcdef", "formats": ["files"], "files": [{"name": "x", "size": 1}], "size": 1}).encode(), None)
    time.sleep(0.1)
    assert not got


def test_a_laptop_without_control_cannot_drop_files_unasked(two, tmp_path):
    a, b, _, _ = two
    ready(a, b, control=False)                           # files: "ask", as after pairing
    na, nb = _drag_pair(a, b, tmp_path)
    asked = []
    b.link.clip.on_ask = lambda peer, offer: asked.append(offer) or False
    f = tmp_path / "evil.txt"
    f.write_text("no")
    oid, offer = a.link.clip.register_files([str(f)])
    a.link.drag._send(b.config.host_id, {"id": oid, "files": offer["files"], "size": 2, "count": 1})
    assert wait(lambda: nb.shown)
    nb.up()                                              # an ordinary click by B's person accepts nothing
    a.link.drag._send(b.config.host_id, {"id": oid, "drop": True})
    assert wait(lambda: asked) and wait(lambda: b.link.drag.inc is None)
    assert not nb.done and not (tmp_path / "B-folder").exists()


def test_bulk_data_yields_to_keys_on_the_internet():
    assert remote.PRIORITY[wire.KIND_LINK_BULK] < remote.PRIORITY[wire.KIND_LINK]


# ---- what the window shows
def test_words_the_page_uses_for_permissions(two):
    a, b, _, _ = two
    ready(a, b)
    bb = LinkBackend(b.link, input_factory=None, monitors=lambda: [B1])
    pid = a.config.host_id
    bb.set_perms(pid.hex(), {"files": "yes"})
    assert b.config.host_perms(pid)["files"] is True
    p = next(p for p in bb.peers() if p.id == pid.hex())
    assert webapp.peer_dict(p)["perms"]["files"] == "yes"
    bb.set_perms(pid.hex(), {"files": "ask"})
    assert b.config.host_perms(pid)["files"] == "ask"


def test_overlays_ignore_repeated_status():
    from syncpad.overlay import Overlays

    class Pill:
        n = hidden = 0

        def show(self, *a):
            self.n += 1

        def hide(self):
            self.hidden += 1
    o = Overlays.__new__(Overlays)
    o.pill, o.dim, o.badge, o._driving, o._driven = Pill(), None, None, None, None
    for _ in range(5):
        o.controlling("B", (0, 0, 10, 10), dim=False)
    assert o.pill.n == 1
    o.released()
    o.released()
    assert o.pill.hidden == 1


# ---- the same phone, paired again
def test_a_phone_that_pairs_again_replaces_its_old_entry(tmp_path):
    from syncpad.config import Config
    c = Config(tmp_path / "c")
    uid = "ab" * 16

    def pair_phone(u, name="Phone X"):
        d, k = c.pair_id, c.pair_key
        assert c.confirm(d, k, name, u)
        return d
    first, other = pair_phone(uid), pair_phone("cd" * 16)
    again = pair_phone(uid)
    assert set(c.devices) == {other, again} and first not in c.devices
    assert not c.confirm(again, b"", "Phone X", uid)                  # just connecting changes nothing
    assert set(Config(tmp_path / "c").devices) == {other, again}
    assert Config(tmp_path / "c").devices[again]["uid"] == uid
    plain = pair_phone("")                                            # an older app says nothing: never guess
    junk = pair_phone("not a hash")
    assert set(c.devices) == {other, again, plain, junk} and "uid" not in c.devices[junk]


def test_old_pairings_are_pointed_out():
    class S:
        def all_sessions(self):
            return []

    class C:
        now = time.time()
        devices = {b"\1": {"name": "Phone X", "seen": now - 90000}, b"\2": {"name": "Phone X", "seen": now},
                   b"\3": {"name": "Phone Y", "seen": now - 90000}, b"\4": {"name": "B", "seen": now, "kind": "host"}}

    class A:
        server, config = S(), C()
    got = webapp.WebApp.devices_state(A())
    assert [(d["id"], d["old"]) for d in got] == [("02", False), ("01", True), ("03", False)] or \
        [(d["id"], d["old"]) for d in got] == [("02", False), ("03", False), ("01", True)]
    assert got[0]["last"].startswith("Last used today") and json.dumps(got)


def test_resized_screens_keep_their_neighbour():
    from syncpad.layout import Arrangement, Laptop
    arr = Arrangement([Laptop("local", "A", [A1], local=True)])
    arr.put(Laptop("b", "B", [B1]))
    assert arr.edge_pixels("local")
    for w, h in ((3840, 2160), (1366, 768), (1920, 1080)):
        arr.put(Laptop("local", "A", [Monitor("A1", 0, 0, w, h, 96, True)], local=True))
        assert [s[1] for s in arr.edge_pixels("local")] == ["right"] and not arr.overlaps()
    arr.put(Laptop("b", "B", [Monitor("B1", 0, 0, 2560, 1440, 96, True)]))
    assert [s[1] for s in arr.edge_pixels("local")] == ["right"] and not arr.overlaps()


def test_a_push_that_overtakes_the_release_still_returns(two):
    a, b, _, ib = two
    c = ready(a, b)
    c.enter(wire.EDGE_LEFT, 0.5)
    t = b.link.target
    assert wait(lambda: t.active is not None)
    s = t.active
    c.button(0, True)
    assert wait(lambda: s.held == {0})
    ib.pos = [0, 540]
    ib.cursor = lambda: (0, 540)
    t._lstate(s, wire.LSTATE.pack(wire.M_LSTATE, s.epoch, -5 * 256, 0, 0, 0, (1000 << 8)))      # sent after the release, here first
    assert t.active is s and s.late
    c.button(0, False)
    assert wait(lambda: t.active is None and not c.entered)


def test_nothing_reaches_a_phone_before_the_welcome():
    from syncpad.server import Session
    s = Session.__new__(Session)
    got = []
    s.ch = type("Ch", (), {"send": lambda self, d: got.append(json.loads(d)["t"])})()
    s._early, s._early_lock = [], threading.Lock()
    s.send(t="linkstate", role="idle")
    assert got == []
    s.send(t="welcome", sid=1)
    s.send(t="offer")
    assert got == ["welcome", "linkstate", "offer"]


def test_forgetting_a_laptop_ends_its_control(two):  # noqa: F811
    a, b, _, ib = two
    c = ready(a, b)
    assert a.link.connect(b.config.host_id) and wait(lambda: b.link.target.active is not None)
    c.key(0x1D, True)
    assert wait(lambda: ib.keys == {0x1D})
    b.link.forget(a.config.host_id)
    assert b.link.target.active is None and not ib.keys
    assert wait(lambda: not b.link.target.sessions and not c.entered and a.link.current is None)
    c.key(0x1E, True)
    a.link.connect(b.config.host_id)
    time.sleep(0.5)
    assert b.link.target.active is None and not ib.keys and not b.link.target.sessions
