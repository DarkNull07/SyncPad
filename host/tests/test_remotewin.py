"""Remote window: screen channel for a link peer, decoding, M_LABS placement, refusal."""
import json
import time

import pytest

from syncpad import remotewin, wire
from syncpad.remotewin import ScreenStream, WindowControl, fit, open_screen, to_target

from test_link import laptop, ready, two, wait  # noqa: F401  (fixtures)


def test_fit_letterboxes_and_maps_corners():
    assert fit(1920, 1080, 0, 40, 1000, 1000) == (0, 259, 1000, 562)
    assert fit(1080, 1920, 0, 0, 1000, 500) == (359, 0, 281, 500)
    mon = {"x": -1920, "y": 0, "w": 1920, "h": 1080}
    r = (10, 50, 960, 540)
    assert to_target(10, 50, r, mon) == (-1920, 0)
    assert to_target(969, 589, r, mon) == (-1, 1079)
    assert to_target(5000, -9, r, mon) == (-1, 0)           # clamped to the monitor


def test_unauthorized_refused(two):
    a, b, _, _ = two
    ready(a, b, control=False)
    route = a.link.controllers[b.config.host_id].route
    with pytest.raises((OSError, wire.WireError)):
        open_screen(a.config, b.config.host_id, *route, timeout=2)
    # over the internet bridge, control alone is not enough
    b.config.set_host_perms(a.config.host_id, control=True, internet=False)
    assert not remotewin.may_watch(b.config, a.config.host_id, ("127.0.0.2", 1), True)
    assert remotewin.may_watch(b.config, a.config.host_id, ("192.168.1.5", 1), True)
    b.config.set_host_perms(a.config.host_id, internet=True)
    assert remotewin.may_watch(b.config, a.config.host_id, ("127.0.0.2", 1), True)
    assert not remotewin.may_watch(b.config, a.config.host_id, ("192.168.1.5", 1), False)
    # a phone-style key on a host record is still refused for anything but link and screen
    assert not remotewin.may_watch(b.config, b"\0" * 8, None, True)


def test_screen_stream_starts_and_frames_decode(two):
    a, b, _, _ = two
    c = ready(a, b)
    ch, welcome = open_screen(a.config, b.config.host_id, *c.route)
    assert welcome.get("t") == "welcome"
    got = []
    s = ScreenStream(ch, welcome, 0, 1280, on_frame=lambda: got.append(1)).start()
    try:
        assert wait(lambda: s.latest is not None or s.mode == "ended", 20), "no picture within 20 s"
        if s.mode == "ended" and s.latest is None:
            pytest.skip(f"no picture on this machine: {s.error}")
        f = s.latest
        if f[0] == "nv12":
            _, data, stride, bh, w, h = f
            assert w > 0 and h > 0 and stride >= w and len(data) >= stride * bh * 3 // 2
            img = remotewin.nv12_image(data, stride, bh, w, h, 640, 360)
            assert img.size == (640, 360)
            lo, hi = img.convert("L").getextrema()
            assert hi > lo                                  # a real picture, not a flat fill
            conv = remotewin.Converter()
            try:
                bgrx = conv.convert(data, stride, bh, w, h, 640, 360)
            finally:
                conv.close()
            assert len(bgrx) == 640 * 360 * 4 and len(set(bgrx[::4][:20000])) > 1
            print(f"\nH.264 {w}x{h}, decode {sum(s.decode_ms) / len(s.decode_ms):.1f} ms")
        else:
            assert f[0] == "jpeg" and f[1][:2] == b"\xff\xd8"
        assert b.viewers == 1
    finally:
        s.close()
    assert wait(lambda: b.viewers == 0, 5)


def test_labs_lands_on_the_right_pixel(two):
    a, b, ia, ib = two
    c = ready(a, b)
    mon = {"x": 0, "y": 0, "w": 1920, "h": 1080}
    rect = (0, 40, 960, 540)
    ctl = WindowControl(a.link, b.config.host_id, lambda: rect, lambda: mon)
    assert ctl.click(480, 310, button=0)                     # middle of the picture
    assert a.link.window is ctl and a.link.current is c
    assert wait(lambda: b.link.target.active is not None)
    assert wait(lambda: ("btn", 0, True) in ib.log)
    assert ib.log[0] == ("to", *to_target(480, 310, rect, mon))
    ctl.button_up(0)
    assert wait(lambda: ("btn", 0, False) in ib.log)
    # captured deltas (1/256 px) become absolute positions through Link.feed
    assert a.link.feed(("move", 100 * 256, -50 * 256))
    want = to_target(580, 260, rect, mon)
    assert wait(lambda: tuple(ib.pos) == want), (ib.pos, want)
    assert ib.moved == [0, 0]                                # no relative motion in window mode
    # out of the picture with nothing held: control comes back
    assert a.link.feed(("move", 0, -400 * 256))
    assert not ctl.active and a.link.window is None and a.link.current is None
    assert wait(lambda: b.link.target.active is None)


def test_labs_refused_without_permission(two):
    a, b, ia, ib = two
    c = ready(a, b, control=False)
    mon = {"x": 0, "y": 0, "w": 1920, "h": 1080}
    ctl = WindowControl(a.link, b.config.host_id, lambda: (0, 0, 1920, 1080), lambda: mon)
    ctl.click(100, 100)
    c.absolute(500, 500)
    time.sleep(0.4)
    assert not any(e[0] == "to" for e in ib.log)
    ctl.check()
    assert wait(lambda: (ctl.check() or not ctl.active))
