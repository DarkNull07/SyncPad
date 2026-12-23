"""Link: two laptops on loopback, with a fake injector instead of SendInput."""
import random
import socket
import threading
import time

import pytest

from syncpad import link as linkmod
from syncpad import wire
from syncpad.config import Config
from syncpad.link import Link, LinkController, connect
from syncpad.linkclip import LinkClip
from syncpad.linkpair import PairError, pair_with
from syncpad.server import Server
from syncpad.winput import DryInput, ScanInput, abs_coords


class FakeInj:
    def __init__(self):
        self.pos = [960, 540]
        self.keys, self.buttons, self.log = set(), set(), []
        self.moved = [0, 0]
        self.wheel = [0, 0]
        self.lock = threading.Lock()

    def screen(self):
        return (0, 0, 1920, 1080)

    def cursor(self):
        return tuple(self.pos)

    def move_rel(self, dx, dy):
        with self.lock:
            self.moved[0] += dx
            self.moved[1] += dy
            self.pos = [min(max(self.pos[0] + dx, 0), 1919), min(max(self.pos[1] + dy, 0), 1079)]

    def move_to(self, x, y):
        self.pos = [x, y]
        self.log.append(("to", x, y))

    def key_scan(self, sc, down):
        (self.keys.add if down else self.keys.discard)(sc)
        self.log.append(("key", sc, down))

    def button(self, b, down):
        (self.buttons.add if down else self.buttons.discard)(b)
        self.log.append(("btn", b, down))

    def wheel_hr(self, v, horizontal=False):
        self.wheel[1 if horizontal else 0] += v

    def release_all(self):
        n = len(self.keys) + len(self.buttons)
        self.keys.clear()
        self.buttons.clear()
        self.log.append(("release",))
        return n


class Board:
    def __init__(self):
        self.n, self.value, self.files = 0, None, None

    def seq(self):
        return self.n

    def get(self):
        return ("text", self.value) if self.value else None

    def set_text(self, s):
        self.value, self.n = s, self.n + 1

    def set_files(self, paths):
        self.files, self.n = paths, self.n + 1


def wait(cond, t=3.0):
    end = time.time() + t
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


def laptop(tmp_path, name):
    c = Config(tmp_path / name)
    inj = FakeInj()
    for _ in range(200):         # port 0 picks a free TCP port; the same UDP port may be taken
        try:
            srv = Server(c, DryInput(), port=0, discovery_port=0, bind="127.0.0.1", clipboard=False).start()
            break
        except OSError:
            time.sleep(0.05)
    else:
        raise OSError("no free port pair")
    lk = Link(c, inj=inj, desktop=lambda: laptop.flags.get(name, 0))
    srv.enable_link(lk, start=False)
    lk._running = True
    return srv, lk, inj


laptop.flags = {}


def pair(a, b, accept=True):
    """a pairs with b by the 6-digit code; returns (sas on a, sas on b)."""
    seen = {}

    def req(r):
        seen["b"] = r.sas
        threading.Thread(target=lambda: (wait(lambda: "a" in seen), b.link.pair_confirm(r.id, accept)), daemon=True).start()
    b.link.on_pair_request = req
    try:
        a.link.pair_start("127.0.0.1", b.port, on_sas=lambda sas, fp: seen.__setitem__("a", sas))
    except PairError:
        if accept:
            raise
    return seen.get("a"), seen.get("b")


@pytest.fixture
def two(tmp_path):
    laptop.flags.clear()
    a, la, ia = laptop(tmp_path, "A")
    b, lb, ib = laptop(tmp_path, "B")
    yield a, b, ia, ib
    a.stop()
    b.stop()


def ready(a, b, control=True):
    sa, sb = pair(a, b)
    assert sa and sa == sb
    b.config.set_host_perms(a.config.host_id, control=control)
    c = a.link.controllers[b.config.host_id]
    assert wait(lambda: c.connected and b.link.target.sessions)
    return c


def test_pairing_sas_matches_and_stores_both_sides(two):
    a, b, _, _ = two
    sa, sb = pair(a, b)
    assert sa == sb and len(sa) == 6
    ra, rb = a.config.hosts()[b.config.host_id], b.config.hosts()[a.config.host_id]
    assert ra["key"] == rb["key"]
    assert rb["perms"]["control"] is False                      # off until turned on, on B
    assert a.config.settings["link_enabled"] and b.config.settings["link_enabled"]
    assert ra["fp"] == b.config.link_fingerprint()
    again = Config(b.config.folder)
    assert again.hosts()[a.config.host_id]["key"] == rb["key"]
    assert rb["key"].hex() not in b.config.path.read_text()


def test_pairing_refused_on_b(two):
    a, b, _, _ = two
    pair(a, b, accept=False)
    assert not a.config.hosts() and not b.config.hosts()


def test_fallback_code(two):
    a, b, _, _ = two
    code = b.link.pair_code()
    for _ in range(4):
        with pytest.raises(PairError):
            pair_with(a.config, "127.0.0.1", b.port, code="AAAAA-AAAAA")
    pair_with(a.config, "127.0.0.1", b.port, code=code.lower())
    assert a.config.host_id in b.config.hosts()
    with pytest.raises(PairError):                             # one use only
        pair_with(a.config, "127.0.0.1", b.port, code=code)


def test_fallback_code_five_tries(two):
    a, b, _, _ = two
    code = b.link.pair_code()
    for _ in range(5):
        with pytest.raises(PairError):
            pair_with(a.config, "127.0.0.1", b.port, code="AAAAA-AAAAA")
    with pytest.raises(PairError):
        pair_with(a.config, "127.0.0.1", b.port, code=code)


def test_unpaired_and_unauthorized_rejected(two, tmp_path):
    a, b, ia, ib = two
    stranger = Config(tmp_path / "C")
    stranger.add_host(b.config.host_id, b"k" * 32, "B", "")
    with pytest.raises((wire.WireError, OSError)):
        connect(stranger, b.config.host_id, "127.0.0.1", b.port)
    c = ready(a, b, control=False)
    assert c.enter(wire.EDGE_LEFT, 0.5)
    assert wait(lambda: c.flags & wire.ST_DENIED)
    assert not c.entered and b.link.target.active is None
    c.key(0x1E, True)
    time.sleep(0.1)
    assert not ib.keys and not ib.log


def test_phone_key_cannot_open_link_and_laptop_cannot_be_phone(two):
    a, b, _, _ = two
    ready(a, b)
    from client import Phone
    link = b.config.pair_link()
    Phone(link, b.port).sync()
    phone_id = [d for d, v in b.config.devices.items() if v.get("kind") != "host"][0]
    with pytest.raises((wire.WireError, OSError, KeyError)):
        connect(b.config, phone_id, "127.0.0.1", b.port)        # a phone's key as a laptop
    key = b.config.devices[a.config.host_id]["key"]
    with pytest.raises((wire.WireError, OSError)):
        Phone(link, b.port, key=key, device=a.config.host_id)   # a laptop as a phone


def test_motion_no_drift_with_loss(two):
    a, b, ia, ib = two
    c = ready(a, b)
    rnd = random.Random(7)
    send = c._sendto
    c._sendto = lambda pkt, addr: None if rnd.random() < 0.05 else send(pkt, addr)
    assert c.enter(wire.EDGE_LEFT, 0.5)
    assert wait(lambda: b.link.target.active is not None)
    ib.pos = [10**6, 10**6]
    ib.cursor = lambda: (960, 540)                              # never at an edge
    want = [0, 0]
    for i in range(2000):
        dx, dy = rnd.randint(-300, 300), rnd.randint(-300, 300)
        c.move(dx, dy)
        want[0] += dx
        want[1] += dy
        if i % 50 == 0:
            c.wheel(15, -3)
        time.sleep(0.0005)
    expect = (want[0] >> 8, want[1] >> 8)
    assert wait(lambda: tuple(ib.moved) == expect), (ib.moved, expect)
    assert ib.wheel == [15 * 40, -3 * 40]


def test_keys_and_stuck_key_release_on_disconnect(two):
    a, b, ia, ib = two
    c = ready(a, b)
    c.enter(wire.EDGE_LEFT, 0.5)
    assert wait(lambda: b.link.target.active is not None)
    assert ib.log[0] == ("to", 0, 540)
    assert c.key(0x1D, True) and c.key(0x11D, True) and c.button(0, True)
    assert wait(lambda: ib.keys == {0x1D, 0x11D} and ib.buttons == {0})
    assert not c.key(0x2A, False)                              # pressed before crossing: stays local
    c.config = Config(a.config.folder / "nobody")               # no way back in
    c.ch.close()                                                # the link drops
    assert wait(lambda: not ib.keys and not ib.buttons, 1.0)
    assert wait(lambda: b.link.target.active is None)


def test_stuck_key_release_on_timeout(two, monkeypatch):
    a, b, ia, ib = two
    c = ready(a, b)
    c.enter(wire.EDGE_LEFT, 0.5)
    assert wait(lambda: b.link.target.active is not None)
    c.key(0x1E, True)
    assert wait(lambda: ib.keys == {0x1E})
    c._sendto = lambda pkt, addr: None                         # UDP keepalives stop
    t0 = time.time()
    assert wait(lambda: not ib.keys, 1.0)
    assert time.time() - t0 < 0.6


def test_epoch_reset(two):
    a, b, ia, ib = two
    c = ready(a, b)
    ib.cursor = lambda: (960, 540)
    c.enter(wire.EDGE_LEFT, 0.5)
    assert wait(lambda: b.link.target.active is not None)
    c.move(256 * 10, 0)
    assert wait(lambda: ib.moved == [10, 0])
    c.leave()
    assert wait(lambda: b.link.target.active is None)
    e1 = c.epoch
    c.enter(wire.EDGE_LEFT, 0.5)
    assert c.epoch == e1 + 1
    assert wait(lambda: b.link.target.active is not None)
    c.move(256 * 5, 256 * 2)                                    # totals start again from zero
    assert wait(lambda: ib.moved == [15, 2])
    s = b.link.target.active
    stale = wire.LSTATE.pack(wire.M_LSTATE, e1, 256 * 100, 0, 0, 0, 99 << 8)
    b.link.target.message(s, stale)                             # an old epoch's totals are ignored
    time.sleep(0.05)
    assert ib.moved == [15, 2]


def test_edge_returns_control(two):
    a, b, ia, ib = two
    c = ready(a, b)
    back = []
    a.link.current = c
    a.link._returned = lambda d, side, pos, mon=None: back.append((side, pos))
    c.on_return = a.link._returned
    c.enter(wire.EDGE_LEFT, 0.25)
    assert wait(lambda: b.link.target.active is not None)
    c.move(-256 * 5000, 0)
    assert wait(lambda: back)
    assert back[0][0] == wire.EDGE_LEFT and abs(back[0][1] - 0.25) < 0.01
    assert not c.entered and b.link.target.active is None


def test_lock_returns_control(two):
    a, b, ia, ib = two
    c = ready(a, b)
    c.enter(wire.EDGE_LEFT, 0.5)
    assert wait(lambda: b.link.target.active is not None)
    c.key(0x1E, True)
    assert wait(lambda: ib.keys)
    laptop.flags["B"] = wire.ST_LOCKED
    assert wait(lambda: c.state == "locked")
    assert not ib.keys and not c.entered
    assert not c.enter(wire.EDGE_LEFT, 0.5) or wait(lambda: c.flags & wire.ST_LOCKED)


def test_panic_on_target_blocks(two):
    a, b, ia, ib = two
    c = ready(a, b)
    c.enter(wire.EDGE_LEFT, 0.5)
    assert wait(lambda: b.link.target.active is not None)
    assert b.link.feed(("panic",))
    assert wait(lambda: c.flags & wire.ST_BLOCKED and not c.entered)
    c.flags = 0
    c.enter(wire.EDGE_LEFT, 0.5)
    assert wait(lambda: c.flags & wire.ST_BLOCKED)
    assert b.link.target.active is None
    log = b.link.target.audit.read()
    assert log[-1]["event"] == "end" and log[-1]["reason"] == "panic"


def test_feed_adapter_and_loop_guard(two):
    a, b, ia, ib = two
    c = ready(a, b)
    ib.cursor = lambda: (960, 540)
    a.config.settings["link_layout"] = {"edges": {"right": b.config.host_id.hex()}}
    assert a.link.feed({"kind": "edge", "edge": "right", "pos": 0.5})
    assert a.link.current is c
    assert wait(lambda: b.link.target.active is not None)
    assert ib.log[0] == ("to", 0, 540)                         # right of A is B's left edge
    assert a.link.feed(("move", 512, 256))
    assert a.link.feed(("key", 0x1E, True)) and a.link.feed(("key", 0x1E, False))
    assert wait(lambda: ib.moved == [2, 1] and ("key", 0x1E, False) in ib.log)
    # B may not drive A back while A drives B
    b.config.set_host_perms(a.config.host_id, control=True)
    a.config.set_host_perms(b.config.host_id, control=True)
    cb = b.link.controllers.get(a.config.host_id) or b.link._controller(a.config.host_id)
    assert wait(lambda: cb.connected)
    assert not b.link.connect(a.config.host_id.hex())
    assert a.link.feed(("hotkey", "switch"))                    # back to A
    assert a.link.current is None
    assert wait(lambda: b.link.target.active is None)


def test_clipboard_text_round_trip(two, tmp_path):
    a, b, ia, ib = two
    ready(a, b)
    ba, bb = Board(), Board()
    a.link.clip = LinkClip(a.link, ba, tmp_path / "da", poll=0.02).start()
    b.link.clip = LinkClip(b.link, bb, tmp_path / "db", poll=0.02).start()
    ba.set_text("hello from A ✓")
    assert wait(lambda: bb.value == "hello from A ✓")
    bb.set_text("and back")
    assert wait(lambda: ba.value == "and back")
    big = "x" * 1_500_000                                        # fetched, not sent with the offer
    ba.set_text(big)
    assert wait(lambda: bb.value == big, 5)


def test_clipboard_files(two, tmp_path):
    a, b, ia, ib = two
    ready(a, b)
    b.config.set_host_perms(a.config.host_id, files=True)
    ba, bb = Board(), Board()
    a.link.clip = LinkClip(a.link, ba, tmp_path / "da", poll=0.02).start()
    b.link.clip = LinkClip(b.link, bb, tmp_path / "db", poll=0.02).start()
    f = tmp_path / "report.bin"
    f.write_bytes(bytes(range(256)) * 3000)
    a.link.clip.offer("files", [str(f)])
    assert wait(lambda: bb.files, 5)
    assert bb.files[0].read_bytes() == f.read_bytes()
    assert bb.files[0].parent == tmp_path / "db"


def test_clipboard_permission_off(two, tmp_path):
    a, b, ia, ib = two
    ready(a, b)
    b.config.set_host_perms(a.config.host_id, clipboard=False)
    ba, bb = Board(), Board()
    a.link.clip = LinkClip(a.link, ba, tmp_path / "da", poll=0.02).start()
    b.link.clip = LinkClip(b.link, bb, tmp_path / "db", poll=0.02).start()
    ba.set_text("secret")
    time.sleep(0.3)
    assert bb.value is None


def test_rtt_and_discovery_reply(two):
    a, b, _, _ = two
    c = ready(a, b)
    assert wait(lambda: c.rtt is not None, 3)
    from syncpad.linkpair import discovery_reply
    import json
    body = json.loads(discovery_reply(b.config, b.port)[4:])
    assert body["caps"] == ["link"] and body["fp"] == b.config.link_fingerprint() and body["p"] == b.port


def test_scan_input_tracks_and_releases():
    sent = []
    si = ScanInput(send=lambda *i: sent.extend(i))
    si.key_scan(0x11D, True)                                    # right Ctrl: E0
    si.key_scan(0x2A, True)
    si.button(1, True)
    si.key_scan(0x30, False)                                    # never pressed: nothing sent
    assert len(sent) == 3
    assert sent[0].ki.wScan == 0x1D and sent[0].ki.dwFlags & 0x0001 and sent[0].ki.dwFlags & 0x0008
    assert si.release_all() == 3 and not si.keys and not si.buttons
    assert len(sent) == 6
    si.key_scan(0x245, True)                                    # Pause, E1: as its virtual key
    assert sent[-1].ki.wVk == 0x13
    si.wheel_hr(30)
    assert sent[-1].mi.mouseData == 30 and sent[-1].mi.dwFlags == 0x0800


def test_abs_coords_hit_exact_pixel():
    vs = (-1920, -200, 3840, 1280)
    for x, y in [(-1920, -200), (0, 0), (1919, 1079), (100, 7)]:
        ax, ay = abs_coords(x, y, vs)
        assert ax * vs[2] // 65536 + vs[0] == x and ay * vs[3] // 65536 + vs[1] == y


def test_battery_reaches_the_other_laptop_both_ways(two):
    a, b, _, _ = two
    ready(a, b)
    ida, idb = a.config.host_id, b.config.host_id
    a.link.tell_power({"battery": 41, "charging": True})
    b.link.tell_power({"battery": 80, "charging": False})
    assert wait(lambda: b.link.power_of(ida).get("battery") == 41 and a.link.power_of(idb).get("battery") == 80)
    assert a.link.controllers[idb].welcome.get("sid"), "the rest of what it said stays"
    a.link.tell_power({"battery": 40, "charging": False})
    assert wait(lambda: b.link.power_of(ida) == {"battery": 40, "charging": False})


def test_failed_tries_leave_their_reason(two):
    a, b, _, _ = two
    c = ready(a, b)
    b.stop()
    assert wait(lambda: not c.connected, 10) and wait(lambda: c.tried.get("lan") in ("refused", "silent"), 12), c.tried


def test_an_hour_that_ends_stops_control_at_once(two):
    """hub.Leases on a live connection: control ends, the laptops stay connected, and control cannot start again."""
    from syncpad.hub import Leases
    a, b, _, _ = two
    c, ida, now = ready(a, b, control=False), a.config.host_id, [1000.0]
    leases = Leases(b.config, lambda d, p: b.link.set_permissions(d, **p), lambda: now[0])
    assert leases.begin(ida, "hour") and b.link.set_permissions(ida, control=True)
    assert wait(lambda: c.enter(wire.EDGE_LEFT, 0.5)) and wait(lambda: b.link.target.active is not None)
    now[0] += 3601
    assert leases.due({ida}) == [ida]
    assert wait(lambda: b.link.target.active is None and not c.entered) and c.connected
    c.enter(wire.EDGE_LEFT, 0.5)
    assert not wait(lambda: b.link.target.active is not None, 1)
