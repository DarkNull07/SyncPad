"""The phone's screen on the laptop: a pretend phone on one side, a pretend page on the other."""
import base64
import json
import os
import socket
import struct
import threading
import time

import pytest

from client import Phone
from syncpad import mirror, remote, video, wire
from syncpad.config import Config
from syncpad.mirror import Mirror
from syncpad.server import Server
from syncpad.winput import DryInput

SPS = bytes.fromhex("2764002aac2b403c0113f2e0281000000300100000078e84000b718000124f86f7be0ed0e195")
KEYDATA = b"\0\0\0\1" + SPS + b"\0\0\0\1\x68\x01\x02" + b"\0\0\0\1\x65\x88\x80"
OTHER = b"\0\0\0\1\x41\x9a\x01"


def until(f, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if v := f():
            return v
        time.sleep(0.01)
    raise AssertionError("it did not happen")


class Page:
    """The window's WebSocket, as a browser speaks it."""

    def __init__(self, ws, key=None, origin="null", path=None, **extra):
        self.s = socket.create_connection(("127.0.0.1", ws["port"]), 5)
        h = {"Host": f"127.0.0.1:{ws['port']}", "Upgrade": "websocket", "Connection": "Upgrade", "Sec-WebSocket-Version": "13",
             "Sec-WebSocket-Key": base64.b64encode(os.urandom(16)).decode(), "Sec-WebSocket-Extensions": "permessage-deflate"}
        if origin is not None:
            h["Origin"] = origin
        h.update({k.replace("_", "-"): v for k, v in extra.items()})
        self.s.sendall((f"GET /{key or ws['key']} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in h.items()) + "\r\n").encode())
        got = b""
        while b"\r\n\r\n" not in got:
            d = self.s.recv(1)
            if not d:
                break
            got += d
        self.status = int(got.split(b" ")[1]) if got else 0

    def frame(self, op, data, fin=True, masked=True):
        n, m = len(data), os.urandom(4)
        size = bytes([n | 128 * masked]) if n < 126 else struct.pack(">BH", 126 | 128 * masked, n) if n < 65536 \
            else struct.pack(">BQ", 127 | 128 * masked, n)
        body = m + bytes(b ^ m[i & 3] for i, b in enumerate(data)) if masked else data
        self.s.sendall(bytes([op | 128 * fin]) + size + body)

    def send(self, **m):
        self.frame(1, json.dumps(m).encode())

    def recv(self):
        a, n = wire.recv_exact(self.s, 2)
        n = int.from_bytes(wire.recv_exact(self.s, 2 if n == 126 else 8), "big") if n > 125 else n
        return a & 15, wire.recv_exact(self.s, n)

    def picture(self):
        """(flags, number, data) of the next picture."""
        while True:
            op, d = self.recv()
            if op == 2:
                k, flags, n, *_ = video.HEAD.unpack_from(d)
                assert k == video.KIND
                return flags, n, d[video.HEAD.size:]

    def close(self):
        self.s.close()


class Screen(Phone):
    """The phone's side of the picture channel."""

    def __init__(self, home, rid, port, control="shell", w=1080, h=2400):
        super().__init__(home.link, port, kind=wire.KIND_MIRROR, key=home.key, device=home.id)
        assert self.welcome == {"t": "welcome", "mirror": 1, "sound": 1}
        self.sock.settimeout(5)
        self.n, self.w, self.h = 0, w, h
        self.send(t="mirror", rid=rid, w=w, h=h, control=control)

    def show(self, key=False, data=None, n=None):
        self.n = self.n + 1 if n is None else n
        self.ch.send(video.HEAD.pack(video.KIND, int(key), self.n, 65535, 65535, self.w, self.h, 1) + (data or (KEYDATA if key else OTHER)))
        return self.n

    def next(self):
        d = self.ch.recv()
        return json.loads(d) if d[:1] == b"{" else d

    def expect(self, want):
        """The next message that fits, skipping acks and requests on the way."""
        end = time.monotonic() + 5
        while time.monotonic() < end:
            got = self.next()
            if (want(got) if callable(want) else got == want):
                return got
        raise AssertionError("not received")


def ack(n):
    return struct.pack(">BI", wire.M_ACK, n)


class Home(Phone):
    def __init__(self, srv, mirror=1, sound=None):
        self.link, self.has, self.sound = srv.config.pair_link(srv.port), mirror, sound
        super().__init__(self.link, srv.port)

    def send(self, **m):
        if m["t"] == "hello" and self.has:
            m["mirror"] = self.has
        if m["t"] == "hello" and self.sound is not None:
            m["sound"] = self.sound
        super().send(**m)

    def told(self):
        self.sock.settimeout(3)
        while (m := self.recv())["t"] != "mirror":
            pass
        return m


@pytest.fixture
def srv(tmp_path):
    s = Server(Config(tmp_path), DryInput(), port=0, discovery_port=0, bind="127.0.0.1", clipboard=False).start()
    s.events, s.said = [], []
    s.mirror = Mirror(s, lambda k, d: s.events.append((k, d)), s.said.append)
    s.on_change = s.mirror.refresh
    yield s
    s.stop()
    end = time.monotonic() + 5                                 # no thread outlives its session
    while left := [t.name for t in threading.enumerate() if t.name.startswith("syncpad-mirror")]:
        assert time.monotonic() < end, left
        time.sleep(0.02)


def is_(srv, state):
    return until(lambda: (st := srv.mirror.state())["state"] == state and st)


def begin(srv, home=None):
    home = home or Home(srv)
    is_(srv, "ready")
    srv.mirror.start()
    rid = home.told()["rid"]
    screen = Screen(home, rid, srv.port)
    return home, screen, is_(srv, "live")


def opened(srv, st, screen):
    page = Page(st["ws"])
    assert page.status == 101
    screen.expect({"t": "sync"})
    return page


def test_both_directions(srv):
    assert srv.mirror.state()["state"] == "none"
    home = Home(srv)
    st = is_(srv, "ready")
    assert st["name"] == "TestPhone" and st["via"] == "USB" and st["ws"] is None
    srv.mirror.start()
    m = home.told()
    assert m == {"t": "mirror", "a": "start", "rid": m["rid"], "w": 1920, "fps": 60, "far": False} and len(m["rid"]) == 8
    home.send(t="mirror", state="asking", rid=m["rid"])
    assert is_(srv, "asking")["why"] == ""
    p = Screen(home, m["rid"], srv.port)
    st = is_(srv, "live")
    assert (st["w"], st["h"], st["control"], len(st["ws"]["key"])) == (1080, 2400, "shell", 32)
    page = opened(srv, st, p)
    assert page.recv() == (1, b'{"t": "geom", "w": 1080, "h": 2400}')
    p.show(True)
    assert page.picture() == (1, 1, KEYDATA)
    p.show()
    assert page.picture() == (0, 2, OTHER)
    page.send(t="ack", n=2)
    assert p.next() == ack(2)
    p.ch.send(video.HEAD.pack(video.KIND, video.ALIVE, 0, 65535, 65535, 0, 0, 1))
    assert p.next() == ack(0) and page.picture() == (8, 0, b"")
    p.w, p.h = 2400, 1080
    p.send(t="geom", w=2400, h=1080)
    p.show(True)
    assert json.loads(page.recv()[1]) == {"t": "geom", "w": 2400, "h": 1080} and page.picture()[:2] == (1, 3)
    p.send(t="control", v="off")
    until(lambda: srv.mirror.state()["control"] == "off" and srv.mirror.state()["w"] == 2400)

    page.send(t="touch", a=1, x=5, y=5)                       # nothing is down yet
    page.send(t="touch", a=0, x=100, y=65535)
    page.send(t="touch", a=1, x=70000.7, y=-3)
    page.send(t="touch", a=2, x=7, y=8)
    got = [wire.MIRROR_TOUCH.unpack(p.next()) for _ in range(3)]
    assert [g[:4] for g in got] == [(0x13, 0, 100, 65535), (0x13, 1, 65535, 0), (0x13, 2, 7, 8)]
    assert got[0][4] <= got[2][4] < 60_000
    page.send(t="scroll", x=1, y=2, dx=0, dy=-120)
    assert p.next() == b"\x14" + struct.pack(">HHhh", 1, 2, 0, -120)
    page.send(t="nav", a="back")
    page.send(t="text", s="né \U0001f600\r\nx\x00")
    page.send(t="key", k="Enter", m=["alt", "ctrl", "meta"])
    assert p.next() == {"t": "nav", "a": "back"}
    assert p.next() == {"t": "text", "s": "né \U0001f600\nx"}
    assert p.next() == {"t": "key", "k": "Enter", "m": ["ctrl", "alt"]}
    page.send(t="text", s="\U0001f600" * 9000)                # a long paste arrives whole, in frames that fit
    assert "".join(p.next()["s"] for _ in range(3)) == "\U0001f600" * 9000

    stats = until(lambda: [d for k, d in srv.events if k == "mirror_stats" and d["kbps"] >= 0], 3)
    assert set(stats[0]) == {"ms", "kbps", "sound", "sound_left"}
    p.send(t="bye", why="locked")
    assert is_(srv, "stopped")["why"] == "locked"
    until(lambda: any(k == "mirror" and d["state"] == "stopped" for k, d in srv.events))


def test_stop_from_the_laptop(srv):
    home, p, st = begin(srv)
    page = opened(srv, st, p)
    srv.mirror.stop()
    assert srv.mirror.state()["state"] == "ready"
    assert home.told()["a"] == "stop"
    p.expect({"t": "stop"})
    with pytest.raises((OSError, wire.WireError)):
        while True:
            p.next()
    with pytest.raises((OSError, wire.WireError)):
        while True:
            page.recv()
    with pytest.raises(OSError):
        Page(st["ws"])


def test_reasons_from_the_control_channel(srv):
    home = Home(srv)
    is_(srv, "ready")
    srv.mirror.start()
    rid = home.told()["rid"]
    home.send(t="mirror", state="denied", rid="00000000", why="user")      # about some other request
    home.sync()
    assert srv.mirror.state()["state"] == "asking"
    home.send(t="mirror", state="denied", rid=rid, why="user")
    assert is_(srv, "denied")["why"] == "user"
    p = Screen(home, rid, srv.port)                            # the request is over: too late
    assert p.next() == {"t": "stop"}
    assert srv.mirror.state()["state"] == "denied"
    home, p, st = begin_again(srv, home)
    p.close()                                                  # broke, and the reason comes a little later
    assert is_(srv, "stopped")["why"] == "lost"
    home.send(t="mirror", state="stopped", rid=st, why="user")
    until(lambda: srv.mirror.state()["why"] == "user")


def begin_again(srv, home):
    srv.mirror.start()
    rid = home.told()["rid"]
    p = Screen(home, rid, srv.port)
    is_(srv, "live")
    return home, p, rid


def test_only_sessions_asked_for_or_started_on_the_phone(srv):
    home = Home(srv)
    is_(srv, "ready")
    p = Screen(home, "12345678", srv.port)
    assert p.next() == {"t": "stop"} and srv.mirror.state()["state"] == "ready"
    p = Screen(home, "", srv.port, control="made up")
    st = is_(srv, "live")
    assert st["control"] == "none"
    page = opened(srv, st, p)
    # A new one replaces it, without the phone being told to stop.
    q = Screen(home, "", srv.port, w=720, h=1600)
    until(lambda: srv.mirror.state()["w"] == 720)
    with pytest.raises((OSError, wire.WireError)):
        while True:
            assert p.next() != {"t": "stop"}
    with pytest.raises((OSError, wire.WireError)):
        while True:
            page.recv()
    st = srv.mirror.state()
    assert st["state"] == "live"
    page = opened(srv, st, q)
    q.show(True)
    assert page.picture()[1] == 1
    # Another phone's replaces it as well, and this one is told.
    other = Home(srv)
    r = Screen(other, "", srv.port, w=600, h=1200)
    until(lambda: srv.mirror.state()["w"] == 600)
    q.expect({"t": "stop"})
    assert home.told()["a"] == "stop"
    r.close()


def test_who_may_open_the_page(srv):
    home, p, st = begin(srv)
    ws = st["ws"]
    assert Page(ws, key="0" * 32).status == 403
    assert Page(ws, origin="https://example.com").status == 403
    assert Page(ws, Host="evil.example:80").status == 403
    assert Page(ws, Sec_WebSocket_Version="8").status == 400
    assert srv.mirror.state()["ws"] == ws
    page = Page(ws, origin="file://")
    assert page.status == 101
    assert Page(ws).status == 409                              # one at a time
    assert srv.mirror.state()["ws"] == ws                      # nothing changes under the page that is there
    p.show(True)
    assert page.picture()[1] == 1
    page.close()
    new = until(lambda: (w := srv.mirror.state()["ws"])["key"] != ws["key"] and w)
    until(lambda: any(k == "mirror" and d["ws"] == new for k, d in srv.events))
    assert Page(ws).status == 403                              # a key works once
    assert Page(new, origin=None).status == 101


def test_a_page_that_did_not_get_through_can_try_again(srv):
    home, p, st = begin(srv)
    ws = st["ws"]
    socket.create_connection(("127.0.0.1", ws["port"]), 5).close()             # gone before it showed the key
    assert Page(ws, Sec_WebSocket_Version="8").status == 400
    srv.mirror.start()                                         # what is on stays on, with the key the page has
    assert srv.mirror.state()["ws"] == ws and srv.mirror.state()["state"] == "live"
    page = opened(srv, st, p)
    p.show(True)
    assert page.picture()[1] == 1


def test_laptops_strangers_and_old_phones(srv):
    laptop = os.urandom(8)
    srv.config.add_host(laptop, b"k" * 32, "Other", "f" * 16)
    link = srv.config.pair_link(srv.port)
    for a in (dict(device=laptop, key=b"k" * 32), {}):         # a laptop; and a pairing code nobody used yet
        with pytest.raises((OSError, wire.WireError)):
            Phone(link, srv.port, kind=wire.KIND_MIRROR, **a)
    assert srv.mirror.state()["state"] == "none"
    home = Home(srv, mirror=0)
    assert is_(srv, "old")["name"] == "TestPhone"
    srv.mirror.start()
    assert srv.said == ["Update SyncPad on the phone first"] and srv.mirror.state()["state"] == "old"
    home.close()
    assert is_(srv, "away")["name"] == "TestPhone"
    srv.mirror.start()
    assert srv.said[-1] == "Open SyncPad on the phone first"
    srv.mirror = None                                          # an app that does not have this
    with pytest.raises((OSError, wire.WireError)):
        Phone(home.link, srv.port, kind=wire.KIND_MIRROR, key=home.key, device=home.id)


def test_page_that_falls_behind_gets_a_key_picture_next(srv, monkeypatch):
    monkeypatch.setattr(mirror.Show, "LATE", 0.2)
    home, p, st = begin(srv)
    page = opened(srv, st, p)
    p.show(True)
    p.show()
    assert [page.picture()[1] for _ in range(2)] == [1, 2]
    time.sleep(0.3)                                            # neither is answered
    p.show()                                                   # 3: left out
    p.expect({"t": "sync"})
    p.show()                                                   # 4: left out as well, since 3 is missing
    page.send(t="ack", n=2)
    p.expect(ack(4))                                           # the phone need not wait for those
    p.show()                                                   # 5: still nothing to build on
    p.expect(ack(5))
    p.show(True)
    p.show()
    assert [page.picture()[:2] for _ in range(2)] == [(1, 6), (0, 7)]
    page.send(t="ack", n=7)
    p.expect(ack(7))


def test_page_that_does_not_read_costs_nothing(srv):
    home, p, st = begin(srv)
    page = opened(srv, st, p)
    show = srv.mirror.live
    p.show(True)
    for _ in range(60):
        p.show(data=OTHER + os.urandom(200_000))
    until(lambda: show.need_key)
    assert len(show.queue) <= show.QUEUED + 1 and show.pending <= show.QUEUED_BYTES + 300_000
    last = p.show(True)
    p.show()
    got = []
    while not got or got[-1][1] <= last:
        got.append(page.picture()[:2])
    for (f, n), (g, m) in zip(got, got[1:]):
        assert m == n + 1 or g == 1                            # after a gap only a key picture
    assert got[-2:] == [(1, last), (0, last + 1)] and len(got) < 62


def test_page_with_a_new_decoder(srv):
    home, p, st = begin(srv)
    page = opened(srv, st, p)
    p.show(True)
    page.picture()
    time.sleep(0.3)
    page.send(t="sync")
    p.expect({"t": "sync"})
    p.show()
    p.expect(ack(2))
    p.show(True)
    assert page.picture()[:2] == (1, 3)


def test_page_goes_away_with_a_finger_down(srv, monkeypatch):
    monkeypatch.setattr(mirror.Show, "ALONE", 0.2)
    monkeypatch.setattr(Mirror, "TICK", 0.1)
    home, p, st = begin(srv)
    page = opened(srv, st, p)
    page.send(t="touch", a=0, x=10, y=20)
    page.send(t="touch", a=1, x=30, y=40)
    assert p.expect(lambda m: m[:2] == b"\x13\x01")
    page.s.close()
    d = p.expect(lambda m: m[:1] == b"\x13")
    assert wire.MIRROR_TOUCH.unpack(d)[:4] == (0x13, 3, 30, 40)
    p.expect({"t": "pause", "v": True})                        # nobody looks: the phone may rest
    st = is_(srv, "live")
    page = Page(st["ws"])
    p.expect({"t": "pause", "v": False})
    p.expect({"t": "sync"})
    page.send(t="touch", a=0, x=1, y=2)
    page.send(t="pause", v=True)                               # minimised
    p.expect(lambda m: m[:2] == b"\x13\x03")
    p.expect({"t": "pause", "v": True})
    page.send(t="pause", v=False)
    p.expect({"t": "pause", "v": False})
    p.expect({"t": "sync"})


def test_malformed_input(srv):
    home, p, st = begin(srv)
    page = opened(srv, st, p)
    for d in (b"", b"[]", b"3", b"{", b"null", b'{"t":"touch","a":0}', b'{"t":"touch","a":true,"x":1,"y":1}',
              b'{"t":"touch","a":0,"x":NaN,"y":1}', b'{"t":"touch","a":0,"x":Infinity,"y":1}', b'{"t":"touch","a":7,"x":1,"y":1}',
              b'{"t":"scroll","x":"1","y":1}', b'{"t":"nav","a":"reboot"}', b'{"t":"nav","a":[]}', b'{"t":"text","s":5}',
              b'{"t":"text","s":"\\ud800"}', b'{"t":"key","k":""}', b'{"t":"key","k":"a","m":"ctrl"}', b'{"t":"pause","v":1}',
              b'{"t":"ack","n":99}', b'{"t":"ack"}', b'{"t":[]}', b"[" * 5000):
        page.frame(1, d)
    page.frame(9, b"hey")                                      # a ping, and a message in three parts
    assert (10, b"hey") in [page.recv() for _ in range(2)]
    page.frame(1, b'{"t":"na', fin=False)
    page.frame(9, b"")
    page.frame(0, b'v","a":"ho', fin=False)
    page.frame(0, b'me"}')
    assert p.next() == {"t": "nav", "a": "home"}
    for d in (b"[]", b"{", b'{"t":"geom"}', b'{"t":"geom","w":"a","h":1}', b"\x11", b"\x11" * 14, b"\x99abc", b"",
              video.HEAD.pack(video.KIND, 2, 9, 0, 0, 0, 0, 0) + b"x", video.HEAD.pack(video.KIND, 1, 0, 0, 0, 0, 0, 0) + b"x"):
        p.ch.send(d)
    p.show(True, data=b"\0\0\1\x67\x64")                       # a header cut short goes through as it is
    while page.recv()[0] != 2:
        pass
    assert is_(srv, "live")

    def refused(code, *frame, **how):
        new = until(lambda: (s := srv.mirror.state()["ws"]) and not srv.mirror.live.door.taken and s)
        x = Page(new)
        x.frame(*frame, **how)
        while (got := x.recv())[0] != 8:
            pass
        assert got[1] == struct.pack(">H", code)
        x.close()

    page.frame(8, b"")
    refused(1002, 1, b"{}", masked=False)
    refused(1003, 2, b"abc")
    refused(1007, 1, b"\xff\xfe")
    refused(1002, 0, b"abc")
    refused(1002, 9, b"abc", fin=False)
    refused(1002, 3, b"abc")
    refused(1009, 1, b"a" * (mirror.Ws.LIMIT + 1))
    assert is_(srv, "live")


def test_ends_when_the_phone_is_gone(srv, monkeypatch):
    monkeypatch.setattr(Mirror, "GONE", 0.4)
    monkeypatch.setattr(Mirror, "TICK", 0.05)
    home, p, st = begin(srv)
    home.close()
    until(lambda: srv.mirror.state()["state"] == "away")
    assert srv.mirror.state()["why"] == "lost"
    p.expect({"t": "stop"})
    monkeypatch.setattr(Mirror, "ANSWER", 0.3)
    home = Home(srv)
    until(lambda: srv.mirror.state()["state"] != "away")
    srv.mirror.start()
    assert is_(srv, "stopped")["why"] == "timeout"


def test_page_that_hangs_keeps_no_thread(srv):
    """The page neither reads nor closes; the fixture looks for what is left."""
    home, p, st = begin(srv)
    srv.kept = [opened(srv, st, p), Page.__new__(Page)]
    srv.kept[1].s = socket.create_connection(("127.0.0.1", st["ws"]["port"]))      # never says a word
    p.show(True)
    for _ in range(40):
        p.show(data=OTHER + os.urandom(100_000))
    p.close()
    is_(srv, "stopped")


def test_forgotten_phone(srv):
    home, p, st = begin(srv)
    srv.config.forget(home.id)
    srv.mirror.refresh()
    p.expect({"t": "stop"})
    assert srv.mirror.live is None


def test_setup(srv):
    srv.mirror.setup()
    until(lambda: srv.said == ["Connect the phone with a cable first"])
    until(lambda: not srv.mirror.setting)
    srv.mirror.starter = lambda: (True, "Ready")
    srv.mirror.setup()
    until(lambda: srv.said[-1] == "Ready")
    srv.mirror.starter = lambda: 1 / 0
    until(lambda: not srv.mirror.setting)
    srv.mirror.setup()
    until(lambda: len(srv.said) == 3)


def test_real_pictures_and_priority(srv):
    assert remote.PRIORITY[wire.KIND_MIRROR] == 0
    try:
        screen = video.Screen()
        try:
            enc = video.Encoder(screen, 1280, 30, 2_000_000)
        except BaseException:
            screen.close()
            raise
    except (video.Unavailable, video.Lost, OSError):
        pytest.skip("no video encoder here, or the laptop is locked")
    try:
        data, key = enc.encode(True)
        for _ in range(10):
            if data:
                break
            data, key = enc.encode(True)
    finally:
        enc.close()
        screen.close()
    assert key
    home, p, st = begin(srv)
    page = opened(srv, st, p)
    p.show(True, data=data)
    flags, n, got = page.picture()
    assert flags == 1 and [t for t, _, _ in video.nals(got)] == [t for t, _, _ in video.nals(data)] and got == video.tidy_sps(data)


def test_asking_the_phone_for_control(srv):
    srv.mirror.ask()                                     # nothing is shown: nothing happens
    home, screen, st = begin(srv)
    srv.mirror.ask()
    screen.expect({"t": "ask"})
    screen.send(t="control", v="shell")
    assert until(lambda: srv.mirror.state()["control"] == "shell")
    screen.close()
    home.close()


def test_a_locked_phone_is_said_and_unsaid(srv):
    home, screen, st = begin(srv)
    assert srv.mirror.state()["locked"] is False
    screen.send(t="locked", v=True)
    assert until(lambda: srv.mirror.state()["locked"] is True) and srv.mirror.state()["state"] == "live"
    screen.send(t="locked", v="no")
    assert until(lambda: srv.mirror.state()["locked"] is False)
    screen.close()
    home.close()


# ================================================================ what the page keeps on this laptop
def test_a_picture_taken_here_is_saved_and_copied(srv, tmp_path, monkeypatch):
    import io

    from PIL import Image

    from syncpad import winclip
    copied = []
    monkeypatch.setattr(winclip, "set_picture", lambda png: copied.append(png) or True)
    monkeypatch.setattr(mirror.time, "strftime", lambda *_: "Phone screen now")
    srv.config.settings["save_dir"] = str(tmp_path / "got")
    b = io.BytesIO()
    Image.new("RGB", (108, 240), "teal").save(b, "PNG")
    data = base64.b64encode(b.getvalue()).decode()
    one, two = srv.mirror.keep_picture(data), srv.mirror.keep_picture(data)
    assert one == {"name": "Phone screen now.png", "copied": True} and two["name"] == "Phone screen now (2).png"      # never over another one
    assert (tmp_path / "got" / one["name"]).read_bytes() == b.getvalue() == copied[0] and srv.mirror.picture_path.endswith(two["name"])
    monkeypatch.setattr(winclip, "set_picture", lambda png: False)
    assert srv.mirror.keep_picture(data)["copied"] is False


def test_only_a_whole_picture_is_saved(srv, tmp_path):
    import io

    from PIL import Image
    srv.config.settings["save_dir"] = str(tmp_path / "got")
    b, j = io.BytesIO(), io.BytesIO()
    Image.effect_noise((64, 64), 90).save(b, "PNG")
    Image.new("RGB", (8, 8)).save(j, "JPEG")
    for bad in (None, 7, "", "%%%", base64.b64encode(b"MZ" * 40).decode(), base64.b64encode(j.getvalue()).decode(), base64.b64encode(b.getvalue()[:900]).decode()):
        assert srv.mirror.keep_picture(bad) is None
    assert not list((tmp_path / "got").glob("*")) and srv.mirror.picture_path == ""


def test_the_hints_are_shown_once_and_the_page_knows_the_phone(srv):
    home, _, st = begin(srv)
    assert st["tips"] is True and st["id"] == home.id.hex()
    srv.mirror.tips_seen()
    assert srv.mirror.state()["tips"] is False
    assert json.loads(srv.config.path.read_text("utf-8"))["settings"]["mirror_tips"] is True
    home.sock.close()
    until(lambda: (s := srv.mirror.state())["state"] != "live" and s["id"] == home.id.hex())      # files can wait for it
