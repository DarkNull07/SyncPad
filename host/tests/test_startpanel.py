"""The phone beside the Start menu: what a phone may say, where the panel goes, and what a click does."""
import base64
import ctypes
import io
import threading
import time
from ctypes import wintypes

import pytest
from client import Phone
from PIL import Image

from syncpad import startmenu, startpanel, webapp
from syncpad.config import Config
from syncpad.notes import MOST, Note, clean
from syncpad.server import Server
from syncpad.winput import DryInput

K = "{:016x}".format


def wait(ok, s=5.0):
    end = time.time() + s
    while not ok():
        assert time.time() < end, "timed out"
        time.sleep(0.01)


def picture(size=48, kind="PNG"):
    b = io.BytesIO()
    Image.new("RGB", (size, size), "#3366aa").save(b, kind)
    return base64.b64encode(b.getvalue()).decode()


@pytest.fixture
def host(tmp_path):
    s = Server(Config(tmp_path / "c.json"), DryInput(), port=0, discovery_port=0, bind="127.0.0.1", clipboard=False).start()
    s.save_dir = lambda: tmp_path
    yield s
    s.stop()


def join(host, **hello):
    p = Phone(host.config.pair_link(), host.port, notes=1, **hello)
    p.sock.settimeout(4)
    return p


def asked(p, op):
    while True:
        m = p.recv()
        if m["t"] == "note" and m["op"] == op:
            return m


# ---- the phone's word
def test_nothing_is_taken_before_it_was_asked_for_and_allowed(host):
    p = join(host)
    assert p.welcome["notes"] == 1
    p.send(t="note", op="on", on=True)
    p.send(t="note", op="add", k=K(1), app="Chat", ti="Ada", tx="hello")
    p.sync()
    assert not host.notes.phones                             # the panel is off here
    host.notes.want(True)
    assert asked(p, "want")["on"] is True
    p.send(t="note", op="add", k=K(1), app="Chat", ti="Ada", tx="hello")
    p.sync()
    assert not host.notes.of(p.id).notes                     # its person has not allowed it
    p.send(t="note", op="on", on=True)
    p.send(t="note", op="add", k=K(1), app="Chat", ti="Ada", tx="hello", ic=K(9))
    p.sync()
    assert [n.title for n in host.notes.of(p.id).rows()] == ["Ada"]
    host.notes.want(False)
    assert not host.notes.phones                             # and gone with the switch


def test_a_phone_that_comes_later_is_asked_too(host):
    host.notes.want(True)
    assert asked(join(host), "want")["on"] is True
    old = Phone(host.config.pair_link(), host.port)          # an older app is left alone
    old.sync()
    assert host.notes.session(old.id) is None


def test_answers_and_buttons_reach_the_phone_only_for_what_is_there(host):
    host.notes.want(True)
    p = join(host)
    asked(p, "want")
    p.send(t="note", op="on", on=True)
    p.send(t="note", op="add", k=K(1), app="Chat", ti="Ada", re=1, li=[["Ada", "Coming?"]], ac=["Mute"], kind="msg", ago=5)
    p.send(t="note", op="add", k=K(2), app="Phone", ti="Ben", kind="call", ac=["Decline", "Answer"], ago=50)
    p.sync()
    n = host.notes
    assert [x.kind for x in n.of(p.id).rows()] == ["call", "msg"]                      # a call is on top, although older
    assert n.reply(p.id, K(1), "Yes\u202e!") and asked(p, "reply")["s"] == "Yes !"
    assert n.of(p.id).notes[K(1)].sent == ["Yes !"]
    assert n.act(p.id, K(2), 1) and asked(p, "act")["i"] == 1
    assert not n.reply(p.id, K(2), "x") and not n.act(p.id, K(1), 5) and not n.reply(p.id, K(7), "x") and not n.reply(p.id, K(1), "  ")
    n.clear(p.id)
    assert asked(p, "clear") and [x.kind for x in n.of(p.id).rows()] == ["call"]       # nobody clears a call away
    n.dismiss(p.id, K(2))
    assert asked(p, "dismiss")["k"] == K(2) and not n.of(p.id).notes


def test_what_makes_no_sense_is_left_out(host):
    host.notes.want(True)
    p = join(host)
    p.send(t="note", op="on", on=True, photos=True)
    for bad in ({"k": "../../x"}, {"k": K(1)[:-1]}, {"k": 5}, {}, {"k": K(1), "ago": "x"}, {"k": K(1), "li": [["a"]]}, {"k": K(1), "li": "ab"}, {"k": K(1), "ac": 5}):
        p.send(t="note", op="add", ti="x", **bad)
    p.send(t="note", op="photos", l=[{"id": "x"}])
    p.send(t="note", op="icon", h=K(1), d="not base64!")
    p.send(t="note", op="thumb", id=K(1), d=picture())       # not one of the listed ones
    p.sync()
    q = host.notes.of(p.id)
    assert not q.notes and not q.shots and not q.icons and not q.small
    for i in range(MOST + 20):
        p.send(t="note", op="add", k=K(i), ti=str(i), ago=0)
    p.sync()
    assert len(q.notes) == MOST and K(0) not in q.notes
    assert clean("a\u202eb\u0000c\nd", 9) == "a b c d" and clean("a\nb", 9, True) == "a\nb"
    long = Note({"k": K(1), "ti": "t" * 999, "tx": "x" * 9999, "ac": ["a" * 99] * 9, "li": [["w" * 99, "l" * 9999]] * 50})
    assert (len(long.title), len(long.text), len(long.acts), len(long.lines), len(long.lines[0][1])) == (120, 1500, 3, 8, 600)


def test_only_a_photo_that_was_asked_for_is_opened(host):
    opened = []
    host.notes.open = opened.append
    host.notes.want(True)
    p = join(host)
    p.send(t="note", op="on", on=True, photos=True)
    p.send(t="note", op="photos", l=[{"id": K(5), "ago": 3}, {"id": K(6), "ago": 9}])
    assert {asked(p, "thumb")["id"], asked(p, "thumb")["id"]} == {K(5), K(6)}
    p.send(t="note", op="thumb", id=K(5), d=picture(kind="JPEG"))
    p.sync()
    assert host.notes.of(p.id).small[K(5)][:2] == b"\xff\xd8"

    def send(pid):
        c = Phone("", host.port, kind=3, key=p.key, device=p.id)
        c.send(t="put", name="a.jpg", size=3, photo=pid)
        assert c.recv()["t"] == "go"
        c.ch.send(bytes([0x20]) + b"abc")
        assert c.recv()["t"] == "done"
        c.close()
    send(K(5))
    assert not opened                                        # it came by itself
    assert not host.notes.photo(p.id, K(8)) and host.notes.photo(p.id, K(5))
    assert asked(p, "photo")["id"] == K(5)
    send(K(5))
    wait(lambda: opened)
    send(K(5))                                               # once
    time.sleep(0.1)
    assert len(opened) == 1 and opened[0].read_bytes() == b"abc"


# ---- where
SEEN = [("ToggleButton", "SearchBoxToggleButton", (461, 117, 1142, 157), False), ("SemanticZoom", "TopLevelRoot", (421, 178, 1222, 923), False),
        ("", "UserControl", (486, 938, 1152, 988), False), ("Button", "ActionBarOverflowButton", (0, 0, 0, 0), True)]
LINK = ("NamedContainerAutomationPeer", "", (1229, 133, 1499, 924), False)
WORK = (0, 0, 1920, 1020)


def test_the_card_is_found_and_the_panel_stands_beside_it():
    card = startmenu.measure(SEEN)
    assert card == (420, 96, 1223, 1002)
    assert startmenu.place(card, WORK, 375, 1.25) == (1233, 96, 375, 906)
    with_link = startmenu.measure([*SEEN, LINK])
    assert with_link.right == 1500 and startmenu.place(with_link, WORK, 375, 1.25)[0] == 1510
    assert startmenu.measure(SEEN[:2]) is None               # another Start: nothing is guessed
    x, y, w, h = startmenu.place(None, WORK, 375, 1.25)
    assert x + w <= 1920 and y + h <= 1020 and y >= 0
    small = startmenu.Card(300, 40, 1100, 760)
    assert startmenu.place(small, (0, 0, 1280, 780), 280) == (12 + 0, 40, 280, 720) if 300 - 8 - 280 >= 8 else startmenu.place(small, (0, 0, 1280, 780), 300) is None


def test_it_moves_as_start_does():
    """Where the real Start was, picture by picture at 144 a second, in pixels from its place; 924 is below the taskbar's edge."""
    opening = [731, 600, 504, 428, 365, 311, 265, 225, 190, 160, 133, 109, 89, 71, 56, 43, 32, 22, 15, 9, 5, 2, 0]
    closing = [0, 2, 5, 10, 16, 24, 33, 45, 58, 74, 92, 113, 136, 164, 195, 230, 271, 318, 373, 438, 517, 616, 754]
    for i, px in enumerate(opening):
        assert abs(924 * (1 - startmenu.IN.at(startmenu.IN.after + 0.01472 + i / 144)) - px) < 4
    for i, px in enumerate(closing):
        assert abs(924 * startmenu.OUT.at(startmenu.OUT.after - 0.00489 + i / 144) - px) < 4
    for s in (startmenu.IN, startmenu.OUT):
        way = [s.at(i / 1000) for i in range(300)]
        assert way == sorted(way) and way[0] == 0 and way[-1] == 1


# ---- the panel
@pytest.fixture
def panel(monkeypatch):
    monkeypatch.setattr(startpanel, "SHOW", True)
    monkeypatch.setattr(startpanel, "QUIET", True)
    did, made = [], []

    def make(glass=False, **f):
        facts = startpanel.Facts(name="Studio phone", live=True, way="Wi-Fi", battery=50, able=True, known=True, on=True, photos=True, notes=[], shots=[], small={}, icons={}, **{})
        facts.update(f)
        p = startpanel.Panel(lambda: facts, lambda *a: did.append(a), lambda: True, place=lambda c, w, wide, k: (0, 0, wide, 800), animated=lambda: False, glass=lambda: glass)
        made.append(p)
        wait(lambda: p.hwnd)
        run(p, lambda: p.show(False))
        p.did, p.data = did, facts
        return p
    yield make
    for p in made:
        p.close()
        p.thread.join(3)
        assert not p.thread.is_alive()


def run(p, fn):
    done = threading.Event()
    p.call(lambda: (fn(), done.set()))
    assert done.wait(3)


def click(p, *what):
    def go():
        (l, t, r, b) = next(rect for rect, w in reversed(p.spots) if w[:len(what)] == what)
        for msg in (0x200, 0x201, 0x202):               # as Windows says it
            p.u.SendMessageW(p.hwnd, msg, 0, (t + b) // 2 << 16 | (l + r) // 2)
    run(p, go)


def test_a_click_does_what_it_says(panel):
    n = Note({"k": K(1), "app": "Chat", "ti": "Ada", "re": 1, "ac": ["Mute"], "li": [["Ada", "Coming?"]]})
    p = panel(notes=[n, Note({"k": K(2), "ti": "Ben", "kind": "call", "ac": ["Decline", "Answer"]})])
    click(p, "ring")
    click(p, "act", K(2), 1)
    click(p, "note", K(1))
    assert p.open_note == K(1)
    click(p, "act", K(1), 0)
    click(p, "write")
    wait(lambda: p.edit)

    def typed():
        p.u.SetWindowTextW(p.edit, "On my way")
        p.u.SendMessageW(p.edit, 0x102, 13, 0)
    run(p, typed)
    wait(lambda: ("reply", K(1), "On my way") in p.did)
    run(p, p.back)
    assert p.open_note == "" and p.shown and p.edit is None
    click(p, "dismiss", K(1))
    click(p, "screen")                                       # goes on in SyncPad's window, so the panel leaves
    assert not p.shown
    assert [d for d in p.did if d[0] != "reply"] == [("opened",), ("ring",), ("act", K(2), 1), ("act", K(1), 0), ("dismiss", K(1)), ("screen",)]


def test_start_keeps_the_keyboard_until_an_answer_is_typed(panel, monkeypatch):
    p = panel(notes=[Note({"k": K(1), "ti": "Ada", "re": 1, "li": [["Ada", "Coming?"]]})])
    run(p, p.hide)
    run(p, p._start_open)
    seen = []
    over = lambda *what: run(p, lambda: seen.append(list(p.spots))) or next(((l + r) // 2 + p.at[0], (t + b) // 2 + p.at[1]) for (l, t, r, b), w in seen[-1] if w == what)
    at = []
    monkeypatch.setattr(p.u, "GetCursorPos", lambda ref: (setattr(ref._obj, "x", at[-1][0]), setattr(ref._obj, "y", at[-1][1])))
    assert not p.u.GetWindowLongPtrW(p.hwnd, -20) & 0x08000000        # tried on a real Start: with it, no keyboard ever
    at.append(over("ring"))
    assert p.u.SendMessageW(p.hwnd, 0x21, 0, 0) == 3
    click(p, "note", K(1))
    at.append(over("write"))
    assert p.u.SendMessageW(p.hwnd, 0x21, 0, 0) == 1
    run(p, p._start_closed)                                  # that click closes Start
    assert p.shown
    click(p, "write")
    wait(lambda: p.edit)
    p.u.SendMessageW(p.hwnd, 0x6, 0, 0)                      # a click elsewhere
    wait(lambda: not p.shown)
    run(p, p._start_open)
    assert p.shown and p.under and p.edit is None and p.u.SendMessageW(p.hwnd, 0x21, 0, 0) == 3


def test_letting_go_elsewhere_is_no_click(panel):
    p = panel()

    def go():
        (l, t, r, b), _ = next(s for s in p.spots if s[1] == ("ring",))
        p.press(l + 5, t + 5)
        p.release(r + 40, b + 200)
    run(p, go)
    assert ("ring",) not in p.did


def test_every_state_is_drawn_and_leads_on(panel):
    for facts, there in (({"name": "", "live": False}, ("page", "phones")), ({"live": False}, None), ({"able": False, "known": False, "on": False}, None),
                         ({"on": False}, ("ask",)), ({"ringing": True, "battery": 3, "charging": True}, ("ring",))):
        p = panel(**facts)
        assert p.frames and (there is None or any(w == there for _, w in p.spots))
    p = panel(on=False)
    click(p, "ask")
    assert p.asked and ("ask",) in p.did


def test_the_words_can_be_read_whatever_is_behind_the_glass():
    for behind in range(0, 256, 5):
        grey, much = startpanel.tint(True, behind)
        assert behind * (1 - much) + grey * much <= 111 and 0.145 <= much < 1           # white words
        grey, much = startpanel.tint(False, behind)
        assert behind * (1 - much) + grey * much >= 189 and 0.45 <= much < 1            # black words
    assert startpanel.tint(True, 90) == (50, 0.145)                                     # as clear as that Start's where it can be


def test_on_glass_only_what_is_drawn_is_solid(panel):
    note = Note({"k": K(1), "ti": "Ada", "re": 1, "ic": K(3), "li": [["Ada", "Coming?"]]})
    p = panel(glass=True, notes=[note], icons={K(3): base64.b64decode(picture())})
    assert p.sheet and p.u.IsWindowVisible(p.under_it)                                  # Windows took it
    im = Image.frombuffer("RGBA", (p.frame.w, p.frame.h), p.frame.bytes(), "raw", "BGRA", 0, 1)
    assert im.getpixel((3, 3)) == (0, 0, 0, 0)                                          # nothing there: only the glass
    (l, t, r, b), _ = next(s for s in p.spots if s[1] == ("note", K(1)))
    assert 5 < im.getpixel((r - 40, b - 6))[3] < 60                                     # a card lets it through
    assert im.getpixel((l + 24, t + 24)) == (0x33, 0x66, 0xAA, 255)                     # a picture does not
    raw = p.frame.bytes()
    assert all(max(raw[i:i + 3]) <= raw[i + 3] + 1 for i in range(0, len(raw), 4 * 97))  # premultiplied, as Windows wants it
    run(p, p.hide)
    assert not p.u.IsWindowVisible(p.under_it)
    solid = panel(notes=[note])
    assert solid.sheet is None and not solid.u.IsWindowVisible(solid.under_it)
    assert solid.frame.bytes()[:3] == bytes((0x12, 0x15, 0x16))                         # without it: the plain colour


def test_where_windows_has_no_glass_the_panel_is_solid(panel, monkeypatch):
    from syncpad import glass

    def no(self, hwnd):
        raise OSError("not here")
    monkeypatch.setattr(glass.Glass, "__init__", no)
    p = panel(glass=True)
    assert p.shown and not p.look.glass and p.frame.bytes()[:3] == bytes((0x12, 0x15, 0x16))


def test_it_slides_in_and_out_and_can_turn_round(panel):
    p = panel()
    run(p, p.hide)
    assert not p.seen
    p.animated = lambda: True
    seen = []
    seat = p._seat
    p._seat = lambda: (seat(), seen.append((p.down_by, p.pacing is not None)))
    run(p, p._start_soon) if p.card else None
    run(p, p._start_open)
    wait(lambda: p.down_by == 0 and p.pacing is None)
    way = [d for d, _ in seen]
    assert len(way) > 5 and way == sorted(way, reverse=True) and way[0] > 300
    rect = wintypes.RECT()
    p.u.GetWindowRect(p.hwnd, ctypes.byref(rect))
    assert rect.bottom - rect.top == 800
    run(p, lambda: p._start_leaves(12345))
    wait(lambda: 5 < p.down_by < 500)
    run(p, p._start_open)                                    # the Windows key again, before it was gone
    wait(lambda: p.down_by == 0 and p.pacing is None)
    assert p.shown and p.seen
    run(p, lambda: p._start_leaves(12345))
    run(p, p._start_closed)
    wait(lambda: not p.seen)
    assert p.frame is None and p.pacing is None and not p.shown
    run(p, p._start_open)
    run(p, lambda: p._start_leaves(p.hwnd))                  # its own text field was clicked
    assert p.shown


def test_it_follows_start_however_long_that_hesitates(panel):
    p = panel()
    run(p, p.hide)
    p.card, p.animated = startmenu.Card(10, 10, 500, 700), lambda: True
    run(p, p._start_open)
    wait(lambda: p.pacing is None)
    p.watch.following = True
    run(p, lambda: p._start_leaves(12345))                   # an app was opened: Start is still there
    time.sleep(0.12)
    assert p.shown and p.down_by == 0
    far, began = p.floor - p.at[1], time.perf_counter() - startmenu.OUT.after
    where = lambda: far * startmenu.OUT.at(time.perf_counter() - began)
    apart = []
    while (off := where()) < far * 0.9:
        if off >= 1:
            run(p, lambda: p._start_moved(time.perf_counter(), where(), True))
            soon = far * startmenu.OUT.at(time.perf_counter() - began + p.beat * startpanel.AHEAD)
            apart.append(abs(p.down_by - soon))
        time.sleep(0.004)
    assert not p.shown and sorted(apart)[len(apart) // 2] < 60 and len(apart) > 8
    run(p, p._start_closed)
    wait(lambda: not p.seen)
    run(p, lambda: p._start_moved(time.perf_counter(), 50, True))                       # news that comes too late
    assert not p.seen and p.pacing is None


def test_a_late_start_catches_up_with_start(panel):
    p = panel()
    run(p, p.hide)
    p.card, p.animated = startmenu.Card(10, 10, 500, 700), lambda: True
    run(p, p._warm)
    assert p.look and p.frame is None and not p.seen and not p.shown                   # made, and nothing to see
    first = []
    seat = p._seat
    p._seat = lambda: (first.append(p.down_by), seat())
    p.watch.late = 0.1                                       # the event was told a tenth of a second late
    run(p, p._start_open)
    assert abs(first[0] - (p.floor - p.at[1]) * (1 - startmenu.IN.at(0.1 + 0.007 * startpanel.AHEAD))) < 40
    wait(lambda: p.pacing is None)
    assert p.down_by == 0


def test_drawn_beforehand_and_dropped_if_only_the_search_opened(panel):
    p = panel()
    run(p, p.hide)
    p.card = startmenu.Card(10, 10, 500, 700)
    run(p, p._start_soon)
    assert p.drawn and p.frame and not p.seen and not p.shown
    rect = wintypes.RECT()
    p.u.GetWindowRect(p.hwnd, ctypes.byref(rect))
    assert p.parked and p.u.IsWindowVisible(p.hwnd) and rect.top > 15000                # ready, where nobody can see or click it
    n = p.frames
    run(p, p._start_open)
    assert p.shown and p.frames == n                         # nothing is drawn while it should move
    run(p, p._start_closed)
    run(p, p._start_soon)
    wait(lambda: p.frame is None, 3)
    assert not p.parked and not p.u.IsWindowVisible(p.hwnd)


def test_long_lists_scroll_and_a_note_that_is_gone_closes_its_page(panel):
    notes = [Note({"k": K(i), "ti": f"Note {i}", "tx": "word " * 60, "ago": i}) for i in range(30)]
    p = panel(notes=notes, photos=False)
    run(p, lambda: p.wheel(-1200))
    assert p.scroll > 0
    run(p, lambda: p.wheel(-120 * 500))
    run(p, p.paint)
    assert any(w[0] == "note" and w[1] == K(29) for _, w in p.spots)
    p.data["notes"] = notes[:1]
    run(p, p.paint)
    wait(lambda: p.scroll == 0)
    click(p, "note", K(0))
    p.data["notes"] = []
    run(p, p.paint)
    assert p.open_note == ""


def test_closed_it_keeps_nothing_and_does_nothing(panel):
    p = panel(notes=[Note({"k": K(1), "ti": "x", "ic": K(3)})], icons={K(3): base64.b64decode(picture())})
    assert p._pics
    run(p, p.hide)
    assert not p._pics and p.frame is None and not p._timers
    n = p.frames
    p.changed()
    time.sleep(0.1)
    assert p.frames == n


def test_it_comes_with_start_unless_it_is_switched_off_or_no_phone_is_paired(panel):
    p = panel()
    run(p, p.hide)
    run(p, p._start_open)
    assert p.shown and p.under
    run(p, p._start_closed)
    assert not p.shown
    p.enable(False)
    run(p, p._start_open)
    assert not p.shown
    p.enable(True)
    p.data["name"] = ""
    run(p, p._start_open)
    assert not p.shown
    p.data["name"] = "Studio phone"
    run(p, p._start_open)
    run(p, lambda: p.click("pin"))
    run(p, p._start_closed)
    assert p.shown                                           # pinned: it stays


def test_the_first_time_it_waits_until_it_is_known_where_start_is(panel, monkeypatch):
    p = panel()
    run(p, p.hide)
    monkeypatch.setattr(startpanel, "QUIET", False)
    run(p, p._start_open)
    assert not p.shown
    monkeypatch.setattr(startpanel, "QUIET", True)
    p.watch.open = True
    kept = []
    p.keep = kept.append
    run(p, lambda: p._found(startmenu.Card(10, 10, 500, 700)))
    assert p.shown and p.under and kept == [(10, 10, 500, 700)]


# ---- in the app
def test_the_app_gives_the_panel_its_facts_and_does_what_it_wants(tmp_path, monkeypatch):
    from test_webapp import _app
    monkeypatch.setattr(startpanel, "SHOW", False)
    a, server = _app(tmp_path, monkeypatch)
    try:
        a.forget(next(iter(server.config.devices)).hex())
        assert a.panel is not None and a.panel_facts().name == "" and server.notes.wanted
        p = Phone(server.config.pair_link(), server.port, notes=1)
        p.sock.settimeout(4)
        asked(p, "want")
        p.send(t="health", battery=71, charging=True, rtt=6)
        p.send(t="note", op="on", on=True)
        p.send(t="note", op="add", k=K(1), ti="Ada", re=1)
        p.sync()
        f = a.panel_facts()
        assert (f.live, f.battery, f.charging, f.on, len(f.notes)) == (True, 71, True, True, 1)
        a._panel_done("reply", K(1), "hi")
        assert asked(p, "reply")["s"] == "hi"
        a._panel_done("ring")
        assert asked(p, "ring")["on"] is True
        said = []
        monkeypatch.setattr(a, "notify", said.append)
        p.send(t="note", op="add", k=K(3), ti="Eve", tx="Lunch?", new=1)
        p.send(t="note", op="add", k=K(2), ti="Ben", kind="call", ac=["Decline", "Answer"], new=1)
        wait(lambda: said)
        assert len(said) == 1 and said[0].startswith("Ben is calling")
        a._panel_done("screen")
        assert a.go_to == "mirror" and a.want_show.wait(3)
        opened = []
        monkeypatch.setattr(webapp.os, "startfile", opened.append, raising=False)
        a._open_photo(tmp_path / "x.exe")
        a._open_photo(tmp_path / "x.jpg")
        assert [x.name for x in opened] == ["x.jpg"]
        a.set_setting("startpanel", False)
        assert not server.notes.wanted and not a.settings_state()["startpanel"]
        a.forget(p.id.hex())
        assert a.panel_facts().name == ""
    finally:
        a.quitting = True
        a.wake.set()
        server.stop()
