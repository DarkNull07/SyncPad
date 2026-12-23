"""The screen as video: the pacing on its own, the encoder for real where there is one."""
import json
import os
import socket
import struct
import threading
import time

import pytest

from client import Phone
from syncpad import usb, video, wire
from syncpad.config import Config
from syncpad.server import Server
from syncpad.winput import DryInput


class Link:
    """A pretend network: so many bits a second, so much delay, and a queue when given too much."""

    def __init__(self, flow_args, mbit, delay):
        self.now, self.free = 0.0, 0.0
        self.flow = video.Flow(*flow_args, clock=lambda: self.now)
        self.bps, self.delay, self.way, self.n, self.worst = mbit * 1e6, delay, [], 0, 0.0

    def run(self, seconds, changing=lambda t: True):
        end, step = self.now + seconds, 1 / self.flow.fps
        sent = 0
        while self.now < end:
            self.now += step
            while self.way and self.way[0][0] <= self.now:
                self.flow.acked(self.way.pop(0)[1])
            self.flow.judge()
            if changing(self.now) and self.flow.clear():
                self.n += 1
                size = self.flow.rate / 8 / self.flow.fps
                self.free = max(self.free, self.now) + size * 8 / self.bps
                self.worst = max(self.worst, self.free - self.now)
                self.way.append((self.free + 2 * self.delay, self.n))
                self.flow.sent(self.n, size)
                sent += 1
        return sent / seconds


def test_flow_finds_the_speed_of_the_link():
    for mbit, delay in ((1.5, .04), (5, .03), (12, .06)):
        x = Link((2_500_000, 30, 20_000_000), mbit, delay)
        x.run(25)
        x.worst = 0
        fps = x.run(10)
        assert x.flow.rate < mbit * 1e6 * 1.35 and x.flow.rate > mbit * 1e6 * .4, (mbit, x.flow.rate)
        assert fps > 20 and x.worst < .3, (mbit, fps, x.worst)


def worst_age(mbit, delay, start, seconds=20):
    """The oldest picture anybody sees after the first two seconds, with an encoder that has a lowest rate."""
    now, free, way, n, last, ages = 0.0, 0.0, [], 0, -1.0, []
    f = video.Flow(start, 30, 8_000_000, clock=lambda: now)
    while now < seconds:
        now += .002
        while way and way[0][0] <= now:
            f.acked(way.pop(0)[1])
        f.judge()
        if now - last >= .9 * f.gap() and f.clear():
            n, last = n + 1, now
            size = 20_000 if n == 1 else max(f.rate, video.Encoder.FLOOR) / 8 / 30
            f.sent(n, size)
            free = max(free, now) + size * 8 / (mbit * 1e6)
            way.append((free + 2 * delay, n))
            if now > 2:
                ages.append(free + delay - now)
    return max(ages), len(ages) / (seconds - 2)


def test_pictures_do_not_pile_up_on_a_relay():
    from syncpad.remote import RELAY_RATE
    age, fps = worst_age(.4, .055, RELAY_RATE)
    assert age < .3 and fps > 10, (age, fps)
    age, fps = worst_age(8, .03, 2_500_000)
    assert age < .3 and fps > 25, "a good line keeps its full pace"


def test_a_slow_line_gets_fewer_pictures():
    f = video.Flow(8_000_000, 30)
    assert f.gap() == pytest.approx(1 / 30)
    f.slower(400_000)
    assert f.rate == 400_000 and f.gap() == pytest.approx(.05)
    f.slower(2_000_000)
    assert f.rate == 400_000, "it only ever slows down"


def test_size_is_held_through_short_dips():
    now = [0.0]
    s = video.Side(clock=lambda: now[0])
    assert s.pick(2e6, 1920) == 1920
    assert s.pick(3e5, 1920) == 1920, "a dip"
    now[0] = 1
    assert s.pick(2e6, 1920) == 1920
    s.pick(3e5, 1920)
    now[0] = 2.6
    assert s.pick(3e5, 1920) == 960
    s.pick(2e6, 1920)
    now[0] = 5
    assert s.pick(2e6, 1920) == 960
    now[0] = 7
    assert s.pick(2e6, 1920) == 1920
    assert s.pick(2e6, 1280) == 1280, "asked for: at once"


def test_flow_gives_way_when_the_link_gets_worse():
    x = Link((12_000_000, 60, 20_000_000), 50, .005)
    x.run(10)
    x.bps = 2e6
    x.run(6)
    x.worst = 0
    x.run(5)
    assert x.flow.rate < 3e6 and x.worst < .3


def test_flow_stops_sending_into_silence():
    now = [0.0]
    f = video.Flow(1e6, 30, clock=lambda: now[0])
    n = 0
    for _ in range(300):
        now[0] += 1 / 30
        if f.clear():
            n += 1
            f.sent(n, 4000)
        f.judge()
    assert n < 20 and f.rate < 1e6
    f.acked(n)
    assert f.clear()


def test_flow_is_not_raised_by_a_still_screen():
    x = Link((2_000_000, 30, 20_000_000), 50, .01)
    x.run(20, changing=lambda t: int(t * 30) % 30 == 0)
    assert x.flow.rate == 2_000_000


def test_width_follows_the_rate_without_flicker():
    assert video.fitting(12e6, 1920) == 1920 and video.fitting(1.5e6, 1920) == 1920 and video.fitting(3e5, 1920) == 960
    assert video.fitting(6e5, 1920, 1920) == 1280               # down at once
    assert video.fitting(1e6, 1920, 1280) == 1280               # up only with room to spare
    assert video.fitting(1.5e6, 1920, 1280) == 1920


def test_low_delay_header():
    # A plain header, 640x480, without the section that promises no reordering.
    bits = "01100111" + f"{66:08b}" + "0" * 8 + f"{30:08b}" + video._ue(0) + video._ue(0) + video._ue(2) + video._ue(1) + "0" \
        + video._ue(39) + video._ue(29) + "1" + "1" + "0" + "0" + "1"
    bits += "0" * (-len(bits) % 8)
    sps = int(bits, 2).to_bytes(len(bits) // 8, "big")
    new = video.low_delay_sps(sps)
    assert new != sps and new[:4] == sps[:4]
    assert video.low_delay_sps(new) == new                 # it now says so, and is read back the same
    real = bytes.fromhex("2764002aac2b403c0113f2e0281000000300100000078e84000b718000124f86f7be0ed0e195")
    assert video.low_delay_sps(real) == real
    assert video.low_delay_sps(b"\x67\x64") == b"\x67\x64"
    data = b"\0\0\0\1" + sps + b"\0\0\0\1\x68\x01\x02" + b"\0\0\1\x65\x88"
    assert [t for t, _, _ in video.nals(video.tidy_sps(data))] == [7, 8, 5]


@pytest.fixture
def srv(tmp_path):
    s = Server(Config(tmp_path), DryInput(), port=0, discovery_port=0, bind="127.0.0.1", clipboard=False).start()
    yield s
    s.stop()


def watch(srv, **want):
    link = srv.config.pair_link(srv.port)
    p = Phone(link, srv.port, kind=wire.KIND_SCREEN)
    p.sock.settimeout(20)
    assert p.welcome["video"] == 2
    p.send(t="stream", w=1920, m=0, **want)
    return p


def message(p):
    d = p.ch.recv()
    if d[0] == 0x7B:
        return json.loads(d)
    k, flags, n, *_, w, h, mons = video.HEAD.unpack_from(d)
    assert k == video.KIND
    return flags, n, w, h, d[video.HEAD.size:]


def hardware():
    try:
        s = video.Screen()
        try:
            video.Encoder(s, 1280, 30, 2_000_000).close()
        finally:
            s.close()
        return True
    except (video.Unavailable, video.Lost, OSError):
        return False


def test_stream_for_real(srv):
    if not hardware():
        pytest.skip("no video encoder here, or the laptop is locked")
    p = watch(srv)
    flags, n, w, h, data = message(p)
    while n == 0:
        flags, n, w, h, data = message(p)
    kinds = [t for t, _, _ in video.nals(data)]
    assert len(data) > 2000 or w < 800                      # a picture, not the black before the first one
    assert flags & video.KEY and n == 1 and 7 in kinds and 8 in kinds and 5 in kinds and w <= 1920
    for want in range(2, 6):                                 # a still picture is sharpened for a moment
        p.ch.send(struct.pack(">BI", wire.M_ACK, n))
        flags, n, *_ = message(p)
        while n == 0:
            flags, n, *_ = message(p)
        assert n == want and not flags & video.KEY
    p.send(t="key")                                          # the phone lost its decoder
    end = time.time() + 10
    while time.time() < end:
        flags, n, *_ = message(p)
        if n:
            p.ch.send(struct.pack(">BI", wire.M_ACK, n))
        if flags & video.KEY:
            break
    assert flags & video.KEY
    p.close()


def picture(p, seconds=10):
    """The next message with a picture in it, acknowledged."""
    end = time.time() + seconds
    while time.time() < end:
        flags, n, w, h, data = message(p)
        if n:
            p.ch.send(struct.pack(">BI", wire.M_ACK, n))
            return flags, n, w, data
    raise AssertionError("no picture")


def test_a_look_away_and_back(srv):
    """The phone changes tabs: nothing is sent meanwhile, and coming back takes no new process or encoder."""
    if not hardware():
        pytest.skip("no video encoder here, or the laptop is locked")
    p = watch(srv)
    picture(p)
    assert srv.viewers == 1
    p.send(t="pause")
    end = time.time() + 5
    while srv.viewers and time.time() < end:
        time.sleep(0.02)
    assert srv.viewers == 0
    p.sock.settimeout(1.5)
    try:
        while True:                                          # what was still under way
            message(p)
    except (OSError, wire.WireError):
        pass
    p.close()                                                # (the read above gave up half way, so start anew)
    end = time.time() + 5
    while not srv._ready and time.time() < end:
        time.sleep(0.02)
    pid = srv._ready[0].proc.pid
    t = time.perf_counter()
    p = watch(srv)
    flags, n, _, data = picture(p)
    took = time.perf_counter() - t
    assert flags & video.KEY and n == 1 and took < 0.8, took
    assert srv._ready is None
    p.send(t="pause")
    p.send(t="resume")
    while True:
        flags, n, _, data = picture(p)
        if flags & video.KEY:
            break
    assert {7, 8, 5} <= {t for t, _, _ in video.nals(data)}   # enough for a new decoder
    assert srv.viewers == 1
    p.close()
    end = time.time() + 5
    while not srv._ready and time.time() < end:
        time.sleep(0.02)
    assert srv._ready[0].proc.pid == pid


def test_sharper_picture_keeps_every_pixel():
    class Quiet:
        def __init__(self):
            self.said = []

        def send(self, m):
            self.said.append(m)

    class Enc:
        asked, built, live, rates = 1280, 2_500_000, True, ()

        def __init__(self, screen, width, fps, rate):
            self.asked = width

        def bitrate(self, *a):
            self.rates += (a,)

        def close(self):
            pass

    class Scr:
        size = 1920, 1080

    w = video._Worker(Quiet())
    o = {"monitor": 0, "width": 2560, "top": 20_000_000, "fps": 30, "rate": 2_500_000}
    real, video.Encoder = video.Encoder, Enc
    try:
        w.told(("start", {**o, "sharp": False}))
        w.screen = Scr()
        w.encoder()
        assert w.enc.asked == 1920
        w.flow.rate = 5e5
        w.encoder()
        assert w.enc.asked == 1920, "a short dip changes nothing"
        w.side.since -= 2
        w.encoder()
        assert w.enc.asked == 1280
        w.told(("view", {"sharp": True}))
        w.encoder()
        assert w.enc.asked == 1920                            # never more than there is
        e = w.enc
        w.dirty = False
        w.changed_at -= 1
        w.encoder()
        assert e.rates[-1][1] == 2                            # still: fewer pictures, each with a larger share
        w.dirty = True
        w.encoder()
        assert w.enc is e and e.rates[-1][1] == 1
    finally:
        video.Encoder = real


def test_encoder_follows_a_new_rate():
    """Intel's encoder says yes to a new rate and ignores it, unless it was set up for that."""
    if not hardware():
        pytest.skip("no video encoder here, or the laptop is locked")
    s = video.Screen()
    try:
        e = video.Encoder(s, 1920, 60, 2_500_000)
        for _ in range(3):
            e.encode()
        assert e.bitrate(8_000_000) or not e.live
        e.close()
    finally:
        s.close()


def test_falls_back_to_pictures(srv, monkeypatch):
    class None_(video.Stream):
        def __init__(self, options):
            pass

        def get(self, seconds):
            return "none", "no hardware encoder"

        def close(self):
            pass
    monkeypatch.setattr(video, "Stream", None_)
    p = watch(srv)
    assert message(p) == {"t": "novideo"}
    p.send(t="next", w=800, q=50)
    assert p.ch.recv()[0] == wire.M_FRAME
    assert srv._capturer._proc is not None
    p.close()
    end = time.time() + 5
    while srv._capturer._proc is not None and time.time() < end:
        time.sleep(0.05)
    assert srv._capturer._proc is None                      # not kept once nobody looks


def test_lock_screen_inside_a_stream(srv, monkeypatch):
    """Video is lost, the helper sees a sign-in box: its picture comes instead, one at a time."""
    class Gone(video.Stream):
        def __init__(self, options):
            self.said = False

        def get(self, seconds):
            if not self.said:
                self.said = True
                return ("lost",)
            time.sleep(0.01)

        def send(self, *m):
            pass

        def close(self):
            pass

    class Eye:
        n = 0

        def query(self):
            return 1

        def capture(self, w, q, m):
            Eye.n += 1
            return 5, 6, 1280, 720, 1, b"first" if Eye.n < 3 else b"second"
    monkeypatch.setattr(video, "Stream", Gone)
    srv.agent_eye = Eye()
    p = watch(srv)
    flags, n, w, h, data = message(p)
    assert flags == video.JPEG and n == 0 and (w, h) == (1280, 720) and data == b"first"
    p.ch.send(struct.pack(">BI", wire.M_ACK, 0))
    got = []
    while b"second" not in got:
        flags, n, w, h, data = message(p)
        got.append(data)
        if flags == video.POINTER_ONLY:
            assert data == b""
    p.close()


def test_usb_is_told_rather_than_asking(monkeypatch):
    """adb announces phones; nothing is started while nothing happens."""
    ls = socket.create_server(("127.0.0.1", 0))
    monkeypatch.setattr(usb, "ADB", ls.getsockname())
    monkeypatch.setattr(usb, "find_adb", lambda: "adb")
    ran = []

    class Done:
        returncode, stdout, stderr = 0, "", ""
    u = usb.Usb(1234)
    u._run = lambda *a, **k: ran.append(a) or Done
    u.start()
    c, _ = ls.accept()
    assert wire.recv_exact(c, 22) == b"0012host:track-devices"
    say = lambda s: c.sendall(f"{len(s):04x}{s}".encode())
    c.sendall(b"OKAY")
    say("")
    say("ABC\tunauthorized\n")
    until = lambda f: next((True for _ in range(200) if f() or time.sleep(0.02)), False)
    assert until(lambda: u.waiting == ["ABC"])
    say("ABC\tdevice\n")
    assert until(lambda: u.ready == ["ABC"] and not u.waiting)
    assert ran[-1] == ("-s", "ABC", "reverse", "tcp:1234", "tcp:1234")
    n = len(ran)
    time.sleep(0.5)
    assert len(ran) == n
    say("")
    assert until(lambda: u.ready == [])
    u.adb = None
    c.close()
    ls.close()
