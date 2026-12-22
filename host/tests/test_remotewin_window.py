"""The viewing window: places, quality, reconnecting, view only on both sides, letting go, keys, the Stop strip.

Windows are far off screen and never take the keyboard (remotewin.QUIET); the strip is not shown."""
import inspect
import json
import threading
import time
import types

import pytest

from syncpad import linkinput, remotewin, viewers, wire
from syncpad import link as linkmod
from syncpad import server as servermod
from syncpad.remotewin import WindowControl, clamp_pan, edge_push, explain, open_window, place, scancode, to_target, wish

from test_link import laptop, ready, two, wait  # noqa: F401  (fixtures)

remotewin.QUIET, viewers.BADGE = True, False

B_SIDE = "only_looking" in inspect.getsource(linkmod) and "viewers" in inspect.getsource(servermod)
b_side = pytest.mark.skipif(not B_SIDE, reason="server.py and link.py do not ask viewers.py yet")
MON = {"id": "one", "x": 0, "y": 0, "w": 1920, "h": 1080, "primary": True}
RIGHT = {"id": "two", "x": 1920, "y": -200, "w": 2560, "h": 1440}


class Picture:
    """A screen channel's far end that shows one drawn picture and hears what the window says."""

    def __init__(self):
        import io

        from PIL import Image
        from syncpad import video
        b = io.BytesIO()
        Image.new("RGB", (320, 180), "#3a6ea5").save(b, "JPEG")
        self.first = video.HEAD.pack(video.KIND, video.JPEG, 0, 100, 100, 320, 180, 1) + b.getvalue()
        self.said, self.q, self.open = [], [self.first], True
        self.sock = types.SimpleNamespace(settimeout=lambda t: None)

    def send(self, d):
        if not self.open:
            raise OSError("closed")
        if d[:1] == b"{":
            self.said.append(json.loads(d))

    def recv(self):
        while self.open:
            if self.q:
                return self.q.pop(0)
            time.sleep(0.005)
        raise OSError("closed")

    def close(self):
        self.open = False

    def tell(self, **m):
        self.q.append(json.dumps(m).encode())


@pytest.fixture
def window(two):
    """A window on B from A whose pictures come from Picture, and what happened to it."""
    a, b, ia, ib = two
    c = ready(a, b)
    c.welcome["monitors"] = [dict(MON), dict(RIGHT)]
    chans, events, asked = [], [], []

    def opener(config, d, host, port, only=False):
        asked.append(only)
        if box.refuse:
            raise remotewin.Refused(box.refuse)
        chans.append(Picture())
        return chans[-1], {"t": "welcome", "video": 2, "lock": 1}
    box = types.SimpleNamespace(a=a, b=b, ib=ib, c=c, chans=chans, events=events, asked=asked, refuse="")
    w = box.w = remotewin.RemoteWindow(a.link, b.config.host_id, screen=opener, on_event=lambda k, d: events.append((k, d)))
    w.open()
    assert wait(lambda: w.stream and w.stream.latest and w._front and not w._said)
    yield box
    w.close()
    assert w.closed.wait(3)


# ---- geometry
def test_actual_size_pans_and_clicks_land_on_the_exact_pixel():
    area = (0, 44, 1000, 600)
    assert place(1920, 1080, area, True, (300, 200)) == (-300, -156, 1920, 1080)
    assert place(800, 400, area, True, (50, 50)) == (100, 144, 800, 400)          # smaller: in the middle
    assert clamp_pan(1920, 1080, area, (5000, -3)) == (920, 0)
    r = place(2560, 1440, area, True, (700, 100))
    for px, py in ((0, 44), (999, 643), (123, 456)):
        assert to_target(px, py, r, RIGHT) == (1920 + 700 + px, -200 + 100 + py - 44)


@pytest.mark.parametrize("size", [(1920, 1036), (1280, 756), (3840, 2076), (701, 409)])
@pytest.mark.parametrize("mon", [MON, RIGHT, {"x": -1080, "y": -300, "w": 1080, "h": 1920}])
def test_fitted_every_corner_and_no_more_than_half_a_step_off(size, mon):
    r = place(mon["w"], mon["h"], (0, 44, *size))
    x, y, w, h = r
    assert to_target(x, y, r, mon) == (mon["x"], mon["y"])
    assert to_target(x + w - 1, y + h - 1, r, mon) == (mon["x"] + mon["w"] - 1, mon["y"] + mon["h"] - 1)
    got = to_target(x + w // 3, y + h // 3, r, mon)
    assert abs((got[0] - mon["x"]) / (mon["w"] - 1) - (w // 3) / (w - 1)) <= 0.51 / (mon["w"] - 1)


def test_the_edge_pushes_the_picture():
    area = (0, 40, 1000, 600)
    assert edge_push(500, 300, area, 28, 10) == (0, 0)
    assert edge_push(0, 639, area, 28, 10) == (-10, 10)


def test_monitors_have_one_order():
    from syncpad.screen import ordered
    mss = [{"left": 1920, "top": 0}, {"left": -1280, "top": 0}, {"left": 0, "top": 0}]
    assert [m["left"] for m in ordered(mss)] == [0, -1280, 1920]


# ---- quality
def test_quality_follows_the_way_there():
    assert wish("auto", "cable", 2560) == (2560, True) and wish("auto", "lan", 3840) == (2560, True)
    assert wish("auto", "internet", 1920) == (1920, False) and wish("auto", "lan", 1920, soft=True) == (1920, False)
    assert wish("sharp", "internet", 1920) == (1920, True) and wish("fast", "cable", 1920) == (1280, False)
    j = remotewin.Jam()
    assert not any(j.look(3) for _ in range(5)) and not j.look(200) and not j.look(4)       # one bad second is nothing
    assert [j.look(150) for _ in range(3)] == [False, False, True]
    assert all(j.look(4) for _ in range(14)) and not j.look(4)


def test_choosing_quality_and_monitor_tells_the_other_laptop(window):
    w, ch = window.w, window.chans[0]
    assert ch.said[0]["t"] == "stream" and ch.said[0]["sharp"] and ch.said[0]["w"] == 1920 and ch.said[0]["only"] is False
    w.do("set_quality", "fast")
    assert wait(lambda: ch.said[-1].get("w") == 1280 and ch.said[-1]["sharp"] is False)
    w.do("set_monitor", 1)
    assert wait(lambda: [m for m in ch.said if m["t"] == "view" and m["m"] == 1])
    assert w._monitor()["id"] == "two" and w._saved()["quality"] == "fast"


# ---- what it says
def test_every_state_says_what_to_do():
    for phase in ("connecting", "starting", "lost", "asleep", "missing", "locked", "secure", "off", "forgotten", "stopped"):
        title, text, _ = explain(phase, "Desk")
        assert title and text.endswith("."), phase
    assert "Can control this laptop" in explain("refused", "Desk", "permission")[1]
    assert "Connect over the internet" in explain("refused", "Desk", "internet")[1]
    assert explain("connecting", "Desk")[0] == "Connecting to Desk"


# ---- connection
def test_reconnects_by_itself_with_the_same_monitor_and_size(window):
    w = window.w
    w.do("set_monitor", 1)
    assert wait(lambda: w.mon_index == 1)
    size = w.client
    window.chans[0].close()
    assert wait(lambda: len(window.chans) == 2 and w.phase == "live" and w.stream.latest)
    assert window.chans[1].said[0]["m"] == 1 and w.client == size and w.frame is not None


def test_refused_says_why_and_try_again_works(window):
    w = window.w
    window.refuse = "stopped"
    window.chans[0].close()
    assert wait(lambda: w.phase == "stopped" and w._said and w._said[2])
    n = len(window.asked)
    time.sleep(0.5)
    assert len(window.asked) == n                               # not knocking until the person says so
    window.refuse = ""
    w.do("again")
    assert wait(lambda: w.phase == "live" and w.stream.latest and not w._said)


def test_locked_shows_and_goes(window):
    w, ch = window.w, window.chans[0]
    for _ in range(2):
        ch.tell(t="lost", locked=True, picture=False)
    assert wait(lambda: w._said and "locked" in w._said[0])
    ch.q.append(ch.first)
    assert wait(lambda: not w._said)


def test_moves_to_a_better_route_with_the_picture_staying(window):
    w = window.w
    window.c.route = ("127.0.0.1", 1)                          # as after a cable was plugged in
    assert wait(lambda: len(window.chans) == 2 and w.stream.latest)
    assert w.phase == "live" and not w._said


def test_events_one_window_each_and_closing_ends_everything(two):
    a, b, _, _ = two
    ready(a, b)
    events = []
    w = open_window(a.link, b.config.host_id.hex(), monitor=0, view_only=True, on_event=lambda k, d: events.append((k, d)))
    assert open_window(a.link, b.config.host_id, view_only=True) is w and w.view_only
    assert wait(lambda: b.viewers == 1, 10)
    w.close()
    assert w.closed.wait(3) and wait(lambda: events[-1] == ("closed", {"why": "user"})) and events[0] == ("open", {})
    assert wait(lambda: b.viewers == 0, 3) and b.link.target.active is None
    assert open_window(a.link, b.config.host_id) is not w
    remotewin._open[(id(a.link), b.config.host_id)].close()


# ---- control
def post(w, msg, wp=0, x=0, y=0):
    remotewin._u.PostMessageW(w.hwnd, msg, wp, (y & 0xFFFF) << 16 | x & 0xFFFF)


def test_mouse_keys_and_wheel_through_the_window(window):
    w, ib = window.w, window.ib
    x, y, vw, vh = w.video
    post(w, remotewin.WM_LBUTTONDOWN, 1, x + 200, y + 100)
    assert wait(lambda: ("btn", 0, True) in ib.log)
    assert ib.log[0] == ("to", *to_target(x + 200, y + 100, w.video, MON))
    post(w, remotewin.WM_MOUSEMOVE, 1, x + 320, y + 140)
    assert wait(lambda: tuple(ib.pos) == to_target(x + 320, y + 140, w.video, MON))
    post(w, remotewin.WM_MOUSEMOVE, 1, x - 500, y + 140)        # dragged out of the window: held at the edge
    assert wait(lambda: ib.pos[0] == 0)
    post(w, remotewin.WM_LBUTTONUP, 0, x - 500, y + 140)
    assert wait(lambda: ("btn", 0, False) in ib.log)
    remotewin._u.PostMessageW(w.hwnd, remotewin.WM_MOUSEWHEEL, (-30 & 0xFFFF) << 16, 0)     # a touchpad's small step
    assert wait(lambda: ib.wheel[0] == -30)
    remotewin._u.PostMessageW(w.hwnd, remotewin.WM_KEYDOWN, 0x27, 0x4D << 16 | 1 << 24)      # right arrow
    assert wait(lambda: ("key", 0x14D, True) in ib.log)


@pytest.mark.parametrize("end", ["focus", "minimised", "close", "view only"])
def test_nothing_stays_held(window, end):
    w, ib = window.w, window.ib
    x, y, _, _ = w.video
    post(w, remotewin.WM_LBUTTONDOWN, 1, x + 50, y + 50)
    remotewin._u.PostMessageW(w.hwnd, remotewin.WM_SYSKEYDOWN, 0x12, 0x38 << 16)
    assert wait(lambda: ib.keys == {0x38} and ib.buttons == {0})
    if end == "focus":
        post(w, remotewin.WM_KILLFOCUS)
    elif end == "minimised":
        post(w, remotewin.WM_SIZE, 1)
    elif end == "close":
        w.close()
    else:
        w.do("toggle_view", True)
    assert wait(lambda: not ib.keys and not ib.buttons)
    if end != "focus" and end != "minimised":                   # those two come back with the window
        assert not w.control.active and wait(lambda: window.b.link.target.active is None)


def test_control_resumes_after_a_dropout_but_not_after_letting_go(window):
    w, b = window.w, window.b
    x, y, _, _ = w.video
    post(w, remotewin.WM_LBUTTONDOWN, 1, x + 50, y + 50)
    post(w, remotewin.WM_LBUTTONUP, 0, x + 50, y + 50)
    assert wait(lambda: b.link.target.active is not None)
    old = window.c.ch
    old.close()                                                  # the link drops
    assert wait(lambda: window.c.connected and w.control.session not in (None, old) and w.control.active and b.link.target.active, 8)
    assert window.a.link.current is window.c and not window.ib.buttons
    window.a.link.release()                                      # Scroll Lock
    assert wait(lambda: not w.control.active)
    time.sleep(0.4)
    assert not w.control.active and window.a.link.window is None


def test_view_only_here(window):
    w, ib = window.w, window.ib
    w.do("toggle_view", True)
    assert wait(lambda: w.view_only and window.chans[0].said[-1].get("only") is True)
    x, y, _, _ = w.video
    post(w, remotewin.WM_LBUTTONDOWN, 1, x + 50, y + 50)
    remotewin._u.PostMessageW(w.hwnd, remotewin.WM_KEYDOWN, 0x41, 0x1E << 16)
    w.do("press", 0)
    time.sleep(0.3)
    assert not [e for e in ib.log if e[0] != "release"] and window.a.link.current is None


def test_crossing_the_edge_ends_view_only(window):
    w, a, b, c = window.w, window.a, window.b, window.c
    notes = []
    c.on_notice = notes.append
    w.do("toggle_view", True)
    assert wait(lambda: w.view_only and w.b_view.on)
    there = viewers.begin(b.link, a.config.host_id, Picture(), None, {"only": True})        # B holds that laptop to it
    try:
        for cross in (lambda: a.link.connect(b.config.host_id), lambda: a.link.enter_at(b.config.host_id, wire.EDGE_LEFT, 5, 5)):
            there.only = True
            w.do("toggle_view", True)
            assert wait(lambda: w.view_only and w.b_view.on)
            assert cross() and wait(lambda: b.link.target.active is not None)
            time.sleep(0.2)
            assert c.entered and not c.flags & wire.ST_DENIED and not notes
            assert wait(lambda: not w.view_only and not w.b_view.on and window.chans[0].said[-1].get("only") is False)
            a.link.release()
            assert wait(lambda: b.link.target.active is None)
    finally:
        there.done()


def test_modifiers_whose_key_up_never_came_are_let_go(window):
    w, ib = window.w, window.ib
    x, y, _, _ = w.video
    post(w, remotewin.WM_LBUTTONDOWN, 1, x + 50, y + 50)
    for sc in (0x1D, 0x38, 0x1E):                                # Ctrl, Alt and the letter A
        assert wait(lambda: w.control.key(sc, True))
    assert wait(lambda: ib.keys == {0x1D, 0x38, 0x1E})
    w.control.loose(lambda vk: vk == 0xA2)                       # Windows says only Ctrl is down
    assert wait(lambda: ib.keys == {0x1D, 0x1E}) and w.control.active


def test_closing_frees_the_pictures_and_the_decoder(window):
    w, made = window.w, []

    class Decoder:
        closed = False

        def __init__(self):
            made.append(self)

        def decode(self, data):
            return None

        def close(self):
            self.closed = True
    from syncpad import video
    ch = Picture()
    ch.q = [video.HEAD.pack(video.KIND, 1, 1, 0, 0, 2, 2, 1) + b"x"]
    s = remotewin.ScreenStream(ch, {"video": 2}, decoder=Decoder).start()
    assert wait(lambda: made)
    s.close()
    s.thread.join(3)
    assert made[0].closed
    w.do("toggle_fit")                                           # another size: both pictures have been made
    assert wait(lambda: w._back is not None)
    back, front = w._back, w._front
    w.close()
    assert w.closed.wait(3) and wait(lambda: back.dc is None and front.dc is None and w._front is None)


def test_menu_keys(window):
    w, ib = window.w, window.ib
    w.do("press", 0)
    keys = lambda: [e[1:] for e in ib.log if e[0] == "key"]
    assert wait(lambda: len(keys()) == 6)
    assert keys() == [(0x1D, True), (0x2A, True), (0x01, True), (0x01, False), (0x2A, False), (0x1D, False)]
    w.do("press", "lock")
    assert wait(lambda: {"t": "lock"} in window.chans[0].said)
    assert [i for i in w.key_items() if i and i[0] == "lock"][0][4]


def test_full_screen_takes_the_keyboard_only(window):
    w, a = window.w, window.a
    took = []
    a.link.source = types.SimpleNamespace(capture=lambda on: took.append(linkinput._what(on)))
    x, y, _, _ = w.video
    post(w, remotewin.WM_LBUTTONDOWN, 1, x + 50, y + 50)
    assert wait(lambda: took[-1:] == [linkinput.OFF])            # in a window Alt+Tab stays here
    remotewin._u.PostMessageW(w.hwnd, remotewin.WM_KEYDOWN, remotewin.VK_F11, 0x57 << 16)
    assert wait(lambda: w.full and took[-1:] == [linkinput.KEYS])
    assert w.video[:2] == (0, 0) and w.video[2:] == w.client
    f11 = linkinput.LinkEvent(linkinput.KEY, 0x57, 1, remotewin.VK_F11)
    assert linkinput._tapped([f11]) == []                        # taken before it goes to the other laptop
    assert wait(lambda: not w.full and took[-1:] == [linkinput.OFF])
    up = linkinput.LinkEvent(linkinput.KEY, 0x57, 0, remotewin.VK_F11)
    linkinput._tapped([up])                                      # after full screen has ended
    w.do("toggle_full")
    assert wait(lambda: w.full)
    linkinput._tapped([f11])                                     # and the first press works the next time too
    assert wait(lambda: not w.full)
    a.link.source = None


def test_scancodes():
    assert scancode(0x27, 0x4D << 16 | 1 << 24) == 0x14D and scancode(0x41, 0x1E << 16) == 0x1E
    assert scancode(0x13, 0x45 << 16) == 0x245 and scancode(0x90, 0x45 << 16 | 1 << 24) == 0x145


def test_buttons_have_names_for_screen_readers(window):
    import ctypes
    w = window.w
    names = []
    for b in w.buttons:
        buf = ctypes.create_unicode_buffer(100)
        ctypes.WinDLL("user32").GetWindowTextW(ctypes.c_void_p(b.hwnd), buf, 100)
        names.append(buf.value)
    assert w.b_mon.shown and names[0].startswith("Display 1 of 2")
    assert all(names) and "Picture quality: Automatic" in names and "Full screen (F11)" in names


def test_files_go_the_way_drags_go(window, tmp_path):
    a, b, w = window.a, window.b, window.w
    sent = []
    a.link.clip = types.SimpleNamespace(register_files=lambda p: ("abc123", {"files": [{"name": "n.txt", "size": 1}], "size": 1}), stop=lambda: None)
    a.link.send_to = lambda d, data, bulk=True: sent.append((data[0], json.loads(data[1:]))) or True
    f = tmp_path / "n.txt"
    f.write_text("x")
    assert w.send_files([str(f), str(tmp_path)]) == 1
    assert [s[0] for s in sent] == [wire.L_DRAG] * 2 and sent[0][1]["files"] and sent[1][1] == {"id": "abc123", "drop": True}
    a.link.clip = None


# ---- the laptop that is looked at
def fake_crowd(target_active=None):
    log = []
    t = types.SimpleNamespace(blocked={}, active=target_active, _lock=threading.RLock(), desktop=lambda: 1, panic=lambda: log.append("panic"),
                              _end=lambda s, why: log.append(why), audit=types.SimpleNamespace(write=lambda **k: log.append(k["event"])))
    cfg = types.SimpleNamespace(settings={"link_enabled": True}, devices={b"a": {"name": "Desk"}}, host_perms=lambda d: {"control": True})
    return viewers.crowd(types.SimpleNamespace(target=t, config=cfg)), log


def test_stop_ends_looking_and_control_and_keeps_out():
    c, log = fake_crowd(types.SimpleNamespace(device_id=b"a"))
    ch = Picture()
    said = ch.said
    w = c.begin(b"a", ch, None, {"only": False})
    assert c.words() == "Desk sees and controls this laptop" and not c.only_looking(b"a")
    assert viewers.stop_all(c.target)
    assert "panic" in log and wait(lambda: said[-1] == {"t": "bye", "why": "stopped"} and not ch.open)
    assert viewers.refusal(c.config, b"a", None, c.link) == "stopped"
    w.done()
    assert c.words() == "" and not viewers.stop_all(c.target)


def test_stop_does_not_wait_for_a_stalled_viewer():
    c, _ = fake_crowd()
    stuck, fine, go = Picture(), Picture(), threading.Event()
    stuck.send = lambda d: go.wait(5)
    ws = [c.begin(b"a", stuck, None, {}), c.begin(b"a", fine, None, {})]
    t = time.monotonic()
    assert viewers.stop_all(c.target) and time.monotonic() - t < 0.3
    assert wait(lambda: not fine.open, 0.4) and fine.said[-1]["t"] == "bye"
    assert wait(lambda: not stuck.open, 1.5)                    # cut off, though it never took the word
    go.set()
    for w in ws:
        w.done()


def test_view_only_ends_control_and_may_not_lock(monkeypatch):
    c, log = fake_crowd(types.SimpleNamespace(device_id=b"a"))
    locks = []
    monkeypatch.setattr(viewers, "lock_now", lambda: locks.append(1))
    w = c.begin(b"a", Picture(), None, {})
    w.heard({"t": "view", "only": True})
    assert "view only" in log and viewers.only_looking(c.target, b"a") and not viewers.only_looking(c.target, b"b")
    w.heard({"t": "lock"})
    assert not locks
    w.heard({"t": "view", "only": False})
    w.heard({"t": "lock"})
    assert locks == [1]
    w.done()


def test_permission_taken_away_ends_it():
    c, _ = fake_crowd()
    ch = Picture()
    w = c.begin(b"a", ch, None, {})
    c.config.host_perms = lambda d: {"control": False}
    assert wait(lambda: not ch.open and ch.said[-1]["why"] == "permission")
    w.done()


@b_side
def test_b_holds_a_view_only_window_to_it(two):
    a, b, _, ib = two
    c = ready(a, b)
    ch, welcome = remotewin.open_screen(a.config, b.config.host_id, *c.route, only=True)
    assert welcome.get("lock")
    assert wait(lambda: viewers.only_looking(b.link.target, a.config.host_id))
    ctl = WindowControl(a.link, b.config.host_id, lambda: (0, 0, 1920, 1080), lambda: MON)      # a window that lies
    ctl.click(100, 100)
    time.sleep(0.3)
    assert b.link.target.active is None and not [e for e in ib.log if e[0] in ("to", "btn")]
    ctl.check()
    ch.close()
    assert wait(lambda: not viewers.only_looking(b.link.target, a.config.host_id))
    assert wait(lambda: ctl.check() or ctl.click(100, 100)) and wait(lambda: b.link.target.active is not None)


@b_side
def test_refusal_says_why_and_stop_is_heard(two):
    a, b, _, _ = two
    c = ready(a, b, control=False)
    with pytest.raises(remotewin.Refused) as e:
        remotewin.open_screen(a.config, b.config.host_id, *c.route)
    assert e.value.why == "permission"
    b.config.set_host_perms(a.config.host_id, control=True)
    ch, _ = remotewin.open_screen(a.config, b.config.host_id, *c.route)
    assert wait(lambda: viewers.crowd(b.link).watchers)
    assert b.link.feed(("panic",)) is False                     # Ctrl+Alt+Esc there, with nobody in control
    assert json.loads(ch.recv()) == {"t": "bye", "why": "stopped"}
    with pytest.raises(remotewin.Refused) as e:
        remotewin.open_screen(a.config, b.config.host_id, *c.route)
    assert e.value.why == "stopped"
