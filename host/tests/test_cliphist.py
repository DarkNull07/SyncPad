"""Clipboard history: the store, the file it keeps, its messages to phones, and what the page may ask.
Nothing here touches the real clipboard."""
import base64
import ctypes
import io
import json
import threading
import time

import pytest
from client import Phone
from PIL import Image
from test_link import laptop, pair, ready, wait

from syncpad import cliphist, clipnote, linkclip, webapp, winclip
from syncpad.cliphist import History
from syncpad.config import Config
from syncpad.server import Server
from syncpad.winput import DryInput


class Clipboard:
    """winclip, as far as the history uses it."""

    def __init__(self):
        self.text = self.png = self.picture = None
        self.reads = 0

    def set_text(self, s, secret=False):
        self.text = s
        return True

    def set_picture(self, png):
        self.png = png
        return True

    def get_picture(self):
        self.reads += 1
        return self.picture


class PhoneSession:
    device_id, model = b"\x01" * 8, "Pixel 8"


def png(color=(200, 242, 80), size=(40, 30), noise=False):
    im = Image.effect_noise(size, 90).convert("RGB") if noise else Image.new("RGB", size, color)
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


def store(tmp_path, **settings):
    c = Config(tmp_path / "cfg")
    c.settings.update(settings)
    return History(c, board=Clipboard())


def texts(h):
    h.flush()
    return [e.text for e in h.entries]


@pytest.fixture
def h(tmp_path):
    return store(tmp_path)


# ======================================================================== the store
def test_newest_first_and_a_repeat_moves_up(h):
    for s in ("one", "two", "three", "one"):
        h.copied(s)
    assert texts(h) == ["one", "three", "two"]
    first = h.entries[-1]
    h.copied("two")
    assert texts(h) == ["two", "one", "three"] and h.entries[0].id == first.id


def test_a_repeat_with_other_line_ends_is_the_same(h):
    h.from_phone("a\nb", PhoneSession())
    h.copied("a\r\nb")
    assert len(texts(h)) == 1


def test_kinds(h):
    for s in (" https://example.com/a?b=c ", "http://example.com", "see https://example.com", "javascript:alert(1)", "file:///C:/x",
              "https://", "https://a b", "https://example.com\nhttps://example.org", "ftp://example.com", 'https://e.com/"onclick'):
        h.copied(s)
    h.flush()
    assert [e.kind for e in reversed(h.entries)] == ["link", "link"] + ["text"] * 8


def test_limits_drop_the_oldest_but_never_a_pin(h):
    h.copied("keep me")
    h.flush()
    assert h.pin(h.entries[0].id, True) is None
    for i in range(cliphist.MAX_ENTRIES + 20):
        h.copied(f"text {i}")
        if i % 100 == 0:
            h.flush()
    got = texts(h)
    assert len(got) == 200 and got[0] == "text 219" and got[-1] == "keep me" and "text 20" not in got and "text 21" in got


def test_long_text_is_cut(h):
    h.from_phone("x" * 200_001)
    h.from_phone("y" * 200_000)
    h.flush()
    y, x = h.entries
    assert len(x.text) == len(y.text) == 200_000 and x.cut and not y.cut
    h.copied("z" * 200_000)             # winclip reads no further, so there was probably more
    h.flush()
    assert h.entries[0].cut


def test_pins_are_limited(h, monkeypatch):
    monkeypatch.setattr(cliphist, "MAX_PINS", 2)
    for s in "abc":
        h.copied(s)
    h.flush()
    ids = [e.id for e in h.entries]
    assert h.pin(ids[0], True) is None and h.pin(ids[1], True) is None and "up to 2" in h.pin(ids[2], True)
    assert h.pin(ids[0], True) is None and h.pin(ids[0], False) is None and h.pin(ids[2], True) is None
    assert h.pin("nope", True)


def test_pictures_together_stay_under_the_limit(h, monkeypatch):
    pics = [png(size=(80, 80), noise=True) for _ in range(5)]
    monkeypatch.setattr(cliphist, "MAX_PICTURES", len(pics[0]) * 3 + 200)
    h.copied("a text stays")
    for p in pics:
        h.board.picture = ("png", p)
        h.looked()
        h.flush()
    assert [e.kind for e in h.entries] == ["picture"] * 3 + ["text"] and h.entries[0].png == pics[4]


def test_picture_here_from_png_and_dib(h):
    p = png()
    h.board.picture = ("png", p)
    h.looked()
    h.flush()
    e = h.entries[0]
    assert (e.kind, e.w, e.h, e.png) == ("picture", 40, 30, p)
    assert Image.open(io.BytesIO(e.thumb)).size == (40, 30)
    h.board.picture = ("dib", linkclip.png_to_dib(p))        # the same picture in the other format
    h.looked()
    h.flush()
    assert len(h.entries) == 1


def test_odd_pictures_are_ignored(h, monkeypatch):
    import struct
    huge = struct.pack("<IiiHHIIiiII", 40, 100_000, 100_000, 1, 32, 0, 0, 0, 0, 0, 0)
    for got in (None, ("png", b"not a picture"), ("png", png()[:60]), ("dib", b"\0" * 10), ("dib", huge), ("png", b"GIF89a" + b"\0" * 50)):
        h.board.picture = got
        h.looked()
        h.flush()
    monkeypatch.setattr(cliphist, "MAX_PIXELS", 100)
    h.board.picture = ("png", png())
    h.looked()
    h.flush()
    assert h.entries == []
    h.copied("still works")
    assert texts(h) == ["still works"]


# ======================================================================== secrets
@pytest.mark.parametrize("s", ["syncpad://pair?v=1&h=00&k=11", "Here: SyncPad://pair?v=1", "ABCDE-FGH23", " ABCDE-FGH23\n", "", "  \n"])
def test_own_links_and_codes_never_get_in(h, s):
    h.copied(s)
    h.from_phone(s, PhoneSession())
    h.from_laptop(None, b"\x02" * 8, "aa", {"formats": ["text"], "text": s})
    assert texts(h) == []


def test_the_real_pairing_link_and_code_are_recognised(tmp_path):
    from syncpad.linkpair import Pairing
    c = Config(tmp_path)
    assert cliphist.ours(c.pair_link(1234))
    assert all(cliphist.ours(Pairing(c).new_code()) for _ in range(50))


def test_a_secret_from_the_phone_is_not_stored_and_marked_on_the_clipboard(tmp_path):
    srv = Server(Config(tmp_path), DryInput(), port=0, discovery_port=0, bind="127.0.0.1", clipboard=False).start()
    puts = []
    srv.clip = type("W", (), {"put": lambda self, s, secret=False: puts.append((s, secret))})()
    try:
        p = Phone(srv.config.pair_link(), srv.port)
        p.send(t="clip", s="hunter2", secret=True)
        p.send(t="clip", s="hello")
        p.sync()
        assert texts(srv.hist) == ["hello"] and puts == [("hunter2", True), ("hello", False)]
        assert srv.hist.entries[0].src == {"type": "phone", "id": p.id.hex(), "name": "TestPhone"}
    finally:
        srv.clip = None
        srv.stop()


def test_the_watcher_passes_on_no_secret(monkeypatch):
    """What is marked reaches neither on_text nor the picture reader's result."""
    seq, seen, other = [1], [], threading.Event()
    monkeypatch.setattr(winclip, "sequence", lambda: seq[0])
    monkeypatch.setattr(winclip, "get_text", lambda skip_secrets=False: None if skip_secrets else "secret")
    w = winclip.Watcher(seen.append)
    w.on_other = other.set
    w.start()
    time.sleep(0.1)
    seq[0] = 2
    clipnote._tell()
    assert other.wait(3) and seen == []


def test_pictures_marked_as_secret_are_not_read(monkeypatch):
    class U:
        def __init__(self):
            self.read = []

        def IsClipboardFormatAvailable(self, f):
            return True

        def GetClipboardData(self, f):
            self.read.append(f)

        def OpenClipboard(self, _):
            return 1

        def CloseClipboard(self):
            return 1
    u = U()
    monkeypatch.setattr(winclip, "u32", u)
    assert winclip.get_picture() is None and u.read == []


class FakeUser32:
    """The clipboard's own calls, on real memory but not on the real clipboard."""

    def __init__(self):
        self.on, self.closed = {}, 0

    def OpenClipboard(self, _):
        return 1

    def CloseClipboard(self):
        self.closed += 1

    def EmptyClipboard(self):
        self.on = {}

    def SetClipboardData(self, cf, h):
        n, p = winclip.k32.GlobalSize(h), winclip.k32.GlobalLock(h)
        self.on[cf] = ctypes.string_at(p, n)
        winclip.k32.GlobalUnlock(h)
        return h

    def IsClipboardFormatAvailable(self, cf):
        return cf in self.on

    def GetClipboardData(self, cf):
        d = self.on.get(cf)
        if d is None:
            return None
        h = winclip.k32.GlobalAlloc(2, len(d))
        ctypes.memmove(winclip.k32.GlobalLock(h), d, len(d))
        winclip.k32.GlobalUnlock(h)
        return h


def test_what_goes_on_the_clipboard_and_comes_back(monkeypatch):
    u = FakeUser32()
    monkeypatch.setattr(winclip, "u32", u)
    assert winclip.set_text("h\u00e9llo") and winclip.get_text(skip_secrets=True) == "h\u00e9llo" and winclip.get_picture() is None
    assert len(u.on) == 1
    assert winclip.set_text("hunter2", secret=True) and winclip.get_text() == "hunter2" and winclip.get_text(skip_secrets=True) is None
    p = png()
    assert winclip.set_picture(p) and winclip.get_text() is None
    assert winclip.get_picture() == ("png", p)
    del u.on[winclip._PNG]
    kind, dib = winclip.get_picture()
    assert kind == "dib" and cliphist.open_picture("dib", dib)[4] == cliphist.open_picture("png", p)[4]
    u.on[winclip._EXCLUDE[0]] = b"1"
    assert winclip.get_picture() is None


# ======================================================================== on disk
def files(h):
    return sorted(f.name for f in h.folder.iterdir()) if h.folder.exists() else []


def saved(h):
    h.flush()
    h._save()
    return files(h)


def again(h):
    n = History(Config(h.config.folder), board=Clipboard())
    assert n._loaded.wait(10)
    n.flush()
    return n


def test_memory_only_unless_asked(h):
    h.copied("not on disk")
    assert saved(h) == [] and texts(again(h)) == []


def test_pins_stay_after_a_restart_and_are_encrypted(h):
    h.copied("gone after a restart")
    h.copied("pinned words")
    h.board.picture = ("png", png())
    h.looked()
    h.flush()
    for e in h.entries[:2]:
        assert h.pin(e.id, True) is None
    names = saved(h)
    assert len(names) == 2 and "list.bin" in names
    for f in h.folder.iterdir():
        raw = f.read_bytes()
        assert b"pinned" not in raw and b"PNG" not in raw and base64.b64encode(b"pinned words") not in raw
    n = again(h)
    assert [(e.kind, e.text, e.pin) for e in n.entries] == [("picture", "", True), ("text", "pinned words", True)]
    assert n.entries[0].png == h.entries[0].png and n.entries[0].thumb == h.entries[0].thumb
    n.clear(pinned=True)
    assert files(n) == [] and not n.folder.exists()


def test_keep_after_a_restart(h):
    h.copied("a")
    h.copied("b")
    h.flush()
    h.set_keep(True)
    n = again(h)
    assert texts(n) == ["b", "a"] and n.keep
    n.pin(n.entries[1].id, True)
    n.set_keep(False)                      # what is not pinned leaves the disk at once
    m = again(n)
    assert texts(m) == ["a"]
    m.clear()
    assert texts(m) == ["a"] and files(m) == ["list.bin"]


def test_it_saves_by_itself_and_when_it_ends(h, monkeypatch):
    monkeypatch.setattr(cliphist, "SAVE_AFTER", 0.05)
    h.set_keep(True)
    h.copied("soon on disk")
    assert wait(lambda: files(h) == ["list.bin"], 5)
    monkeypatch.setattr(cliphist, "SAVE_AFTER", 60)
    n = again(h)
    n.copied("the last one")
    n.flush()
    n.close()
    assert texts(again(n)) == ["the last one", "soon on disk"]


@pytest.mark.parametrize("damage", ["short", "noise", "empty", "json", "list", "rows"])
def test_a_damaged_file_is_ignored(h, damage):
    h.copied("x")
    h.flush()
    h.set_keep(True)
    f = h.folder / "list.bin"
    raw = f.read_bytes()
    f.write_bytes({"short": raw[:-9], "noise": bytes(range(256)) * 9, "empty": b"", "json": cliphist._dpapi(b"{", True), "list": cliphist._dpapi(b"[]", True),
                   "rows": cliphist._dpapi(json.dumps({"items": [None, 5, {}, {"id": "../../x", "kind": "picture", "src": {}}, {"id": 4}]}).encode(), True)}[damage])
    n = again(h)
    assert texts(n) == []
    n.copied("new")
    assert texts(n) == ["new"] and saved(n) == ["list.bin"] and texts(again(n)) == ["new"]


def test_a_missing_picture_file_costs_only_that_picture(h):
    h.board.picture = ("png", png())
    h.looked()
    h.copied("t")
    h.flush()
    h.set_keep(True)
    next(f for f in h.folder.iterdir() if f.name != "list.bin").unlink()
    assert texts(again(h)) == ["t"]


def test_only_our_own_files_are_removed(h):
    h.folder.mkdir(parents=True)
    (h.folder / "notes.txt").write_text("mine")
    h.clear(pinned=True)
    assert files(h) == ["notes.txt"]


def test_a_disk_that_fails_is_told(h, monkeypatch):
    h.set_keep(True)
    monkeypatch.setattr(cliphist, "_dpapi", lambda *a: (_ for _ in ()).throw(OSError()))
    h.copied("x")
    h.flush()
    h._save()
    assert h.state()["saved"] is False and texts(h) == ["x"]


def test_off_empties_and_records_nothing(h):
    h.copied("a")
    h.flush()
    h.pin(h.entries[0].id, True)
    assert saved(h) == ["list.bin"]
    h.set_on(False)
    assert h.entries == [] and files(h) == []
    h.copied("b")
    h.from_phone("c", PhoneSession())
    h.board.picture = ("png", png())
    h.looked()
    assert texts(h) == [] and h.board.reads == 0
    n = again(h)
    assert not n.on
    n.set_on(True)
    n.copied("d")
    assert texts(n) == ["d"]


# ======================================================================== other devices
def test_names_from_devices_are_cleaned(h):
    s = PhoneSession()
    s.model = "Pi\u202exel\n\0 8<b>" + "x" * 99
    h.from_phone("hi", s)
    h.flush()
    assert h.entries[0].src["name"] == ("Pixel 8<b>" + "x" * 99)[:40]
    s.model = "\u200b"
    h.from_phone("ho", s)
    h.flush()
    assert h.entries[0].src["name"] == "Phone"


def test_odd_text_can_always_be_sent_on(h):
    h.from_phone("a\0b\ud800c", PhoneSession())
    h.flush()
    json.dumps(h.state()).encode()
    assert h.entries[0].text == "ab?c"


@pytest.mark.parametrize("m", [{}, {"formats": None}, {"formats": ["text"], "text": 5}, {"formats": ["image"]}, {"formats": ["image"], "sizes": {"image": "9"}},
                               {"formats": ["image"], "sizes": {"image": 10 ** 12}}, {"formats": ["image"], "sizes": {"image": -1}}])
def test_odd_offers_are_ignored(h, m):
    class Clip:
        def fetch_blob(self, *a):
            raise AssertionError("must not be fetched")
    try:
        h.from_laptop(Clip(), b"\x02" * 8, "aa", m)
    except TypeError:
        pass                                  # LinkClip.on_message drops the message
    time.sleep(0.05)
    assert texts(h) == [] and not h._far_busy


class Board:
    """A linked laptop's clipboard: text and pictures with delayed rendering, like linkboard.WinBoard."""

    def __init__(self):
        self.n, self.snap, self.text, self.promised, self.mine = 0, None, None, None, False

    def seq(self):
        return self.n

    def owned(self):
        return self.mine

    def get(self):
        return self.snap

    def copy(self, **snap):
        self.snap, self.mine, self.n = snap, False, self.n + 1

    def set_text(self, s):
        self.text, self.mine, self.n = s, True, self.n + 1

    def set_delayed(self, formats, render, eager=None):
        self.promised, self.mine, self.n = (formats, render, eager), True, self.n + 1


@pytest.fixture
def linked(tmp_path):
    a, b = [type("L", (), dict(zip(("srv", "link", "inj"), laptop(tmp_path, n))))() for n in "ab"]
    for x in (a, b):
        x.config, x.port, x.hist, x.board = x.srv.config, x.srv.port, x.srv.hist, Board()
        x.hist.board = Clipboard()
    ready(a, b)                                    # pairs them, once: a second time changes the key under a live link
    for x in (a, b):
        x.link.clip = linkclip.LinkClip(x.link, x.board, tmp_path / "drop", poll=0.02).start()
    yield a, b
    a.srv.stop()
    b.srv.stop()


def test_text_from_a_linked_laptop(linked):
    a, b = linked
    a.board.copy(text="from the other one")
    assert wait(lambda: b.board.text)
    b.hist.copied("from the other one")            # what winclip.Watcher then sees here
    assert texts(b.hist) == ["from the other one"]
    src = b.hist.entries[0].src
    assert src["type"] == "laptop" and src["id"] == a.config.host_id.hex() and src["name"]
    b.board.mine = False
    b.hist.copied("typed here")
    b.hist.flush()
    assert b.hist.entries[0].src["type"] == "this"


def test_a_picture_from_a_linked_laptop_is_fetched_once(linked):
    a, b = linked
    p = png(size=(300, 200), noise=True)
    a.board.copy(image=("png", p))
    assert wait(lambda: b.hist.entries, 8)
    e = b.hist.entries[0]
    assert e.kind == "picture" and e.png == p and e.src["type"] == "laptop"
    b.hist.looked()                                # the watcher sees it: must not read the promise
    b.hist.flush()
    assert b.hist.board.reads == 0
    assert b.board.promised[1]("image") == p       # and a paste still works


def test_a_paste_while_the_history_fetches_gets_whole_bytes(linked):
    a, b = linked
    p = png(size=(700, 500), noise=True)
    oid = a.link.clip._remember("clip", {"image": ("png", p)})
    got = []
    ts = [threading.Thread(target=lambda: got.append(b.link.clip.fetch_blob(a.config.host_id, oid, "image"))) for _ in range(4)]
    [t.start() for t in ts]
    [t.join(12) for t in ts]
    assert len(got) == 4 and all(g == p for g in got)


def test_clipboard_not_allowed_means_no_history(linked):
    a, b = linked
    b.config.set_host_perms(a.config.host_id, clipboard=False)
    a.board.copy(text="private")
    time.sleep(0.3)
    assert texts(b.hist) == [] and b.hist.targets() == []


def test_send_to_a_linked_laptop(linked):
    a, b = linked
    p = png()
    a.hist.copied("for you")
    a.hist.board.picture = ("png", p)
    a.hist.looked()
    a.hist.flush()
    pic, text = a.hist.entries
    to = b.config.host_id.hex()
    assert [(t["id"], t["type"]) for t in a.hist.targets()] == [(to, "laptop")]
    ok, said = a.hist.send(text.id, to)
    assert ok and wait(lambda: b.board.text == "for you"), said
    assert a.hist.send(pic.id, to)[0] and wait(lambda: b.board.promised)
    assert b.board.promised[1]("image") == p
    assert not a.hist.send(text.id, "ff" * 8)[0] and not a.hist.send("nope", to)[0]


# ======================================================================== phones
class NewPhone(Phone):
    """One that said it knows the history."""

    def send(self, **m):
        super().send(**({**m, "hist": 1} if m.get("t") == "hello" else m))

    def ask(self, **m):
        self.send(t="hist", **m)
        return self.hist()

    def hist(self):
        while (m := self.recv())["t"] != "hist":
            pass
        return m


@pytest.fixture
def srv(tmp_path):
    s = Server(Config(tmp_path / "cfg"), DryInput(), port=0, discovery_port=0, bind="127.0.0.1", clipboard=False).start()
    s.hist.board = Clipboard()
    yield s
    s.stop()


def test_the_phone_gets_pages_previews_and_whole_texts(srv):
    for i in range(45):
        srv.hist.copied(f"text {i} " + "é" * 500)
    srv.hist.board.picture = ("png", png())
    srv.hist.looked()
    srv.hist.flush()
    p = NewPhone(srv.config.pair_link(), srv.port)
    assert p.welcome["hist"] == 1
    a = p.ask(op="list", r=7)
    assert (a["on"], a["r"], a["from"], a["total"], len(a["items"])) == (True, 7, 0, 46, 30)
    pic, first = a["items"][:2]
    assert pic["k"] == "picture" and (pic["w"], pic["h"]) == (40, 30) and "s" not in pic
    assert len(first["s"]) == 240 and first["n"] == 508 and first["src"] == "This laptop" and first["ago"] >= 0
    b = p.ask(**{"op": "list", "from": 30})
    assert len(b["items"]) == 16 and not {x["id"] for x in a["items"]} & {x["id"] for x in b["items"]}
    assert p.ask(op="get", id=first["id"])["s"] == "text 44 " + "é" * 500
    assert Image.open(io.BytesIO(base64.b64decode(p.ask(op="thumb", id=pic["id"])["d"]))).size == (40, 30)
    assert [x["s"][:7] for x in p.ask(op="list", q="TEXT 12")["items"]] == ["text 12"]
    assert p.ask(op="get", id="0" * 16) == {"t": "hist", "op": "gone", "id": "0" * 16}


def test_a_long_text_comes_in_parts(srv):
    s = "".join(chr(0x4E00 + i % 5000) for i in range(130_000))
    srv.hist.copied(s)
    srv.hist.flush()
    p = NewPhone(srv.config.pair_link(), srv.port)
    m = p.ask(op="get", id=srv.hist.entries[0].id)
    parts = [m] + [p.hist() for _ in range(m["of"] - 1)]
    assert [x["i"] for x in parts] == list(range(13)) and m["cut"] and "".join(x["s"] for x in parts) == s[:100_000]
    assert all(len(json.dumps(x)) < 60_000 for x in parts)


def test_an_old_phone_hears_nothing_of_it(srv):
    p = Phone(srv.config.pair_link(), srv.port)
    p.send(t="hist", op="list")
    srv.hist.copied("a")
    srv.hist.flush()
    p.send(t="ping", ts=1)
    seen = []
    while not seen or seen[-1]["t"] != "pong":
        seen.append(p.recv())
    assert not any(m["t"] in ("hist", "clip") for m in seen)


def test_the_phone_is_told_of_changes_only_while_it_looks(srv):
    p = NewPhone(srv.config.pair_link(), srv.port)
    srv.hist.copied("before")
    srv.hist.flush()
    p.sync()                                            # sync() would swallow it, so nothing came: see below
    assert p.ask(op="list")["total"] == 1
    srv.hist.copied("secret words")
    assert p.hist() == {"t": "hist", "op": "changed", "on": True}
    srv.hist.set_on(False)
    assert p.hist() == {"t": "hist", "op": "changed", "on": False}
    assert p.ask(op="list") == {"t": "hist", "op": "list", "on": False}
    assert p.ask(op="get", id="x")["on"] is False
    p.send(t="hist", op="close")
    p.sync()
    srv.hist.set_on(True)
    srv.hist.copied("x")
    srv.hist.flush()
    assert p.ask(op="list")["op"] == "list"


@pytest.mark.parametrize("m", [{}, {"op": 5}, {"op": "drop"}, {"op": "list", "from": -4, "n": 10 ** 9, "q": {"a": 1}, "r": "x"}, {"op": "list", "from": True, "n": "9"},
                               {"op": "get"}, {"op": "get", "id": ["x"]}, {"op": "thumb", "id": 7}])
def test_odd_questions(srv, m):
    srv.hist.copied("a")
    srv.hist.flush()
    p = NewPhone(srv.config.pair_link(), srv.port)
    p.send(t="hist", **m)
    p.sync()
    srv.hist.flush()
    assert p.ask(op="list")["t"] == "hist" and len(srv.hist.entries) == 1


def test_a_phone_that_asks_too_much_waits(srv):
    class S:
        hist, hist_open, hist_ping, hist_asks, closed, sent = True, False, False, 0, False, 0

        def send(self, **m):
            time.sleep(0.01)
            self.sent += 1
    s = S()
    for _ in range(500):
        srv.hist.told(s, {"op": "list"})
    srv.hist.flush()
    assert s.sent <= cliphist.ASKS + 4 and s.hist_asks == 0


def test_send_to_phones(srv):
    srv.hist.copied("short")
    srv.hist.copied("l" * 20_000)
    srv.hist.copied("v" * 100_001)
    srv.hist.board.picture = ("png", png())
    srv.hist.looked()
    srv.hist.flush()
    pic, very, long, short = [e.id for e in srv.hist.entries]
    p = NewPhone(srv.config.pair_link(), srv.port)
    p.sync()
    old = Phone(srv.config.pair_link(), srv.port)
    old.sync()
    new_id, old_id = p.id.hex(), old.id.hex()
    assert {t["id"] for t in srv.hist.targets()} == {new_id, old_id}
    assert srv.hist.send(short, old_id)[0] and old.recv() == {"t": "clip", "s": "short"}
    assert not srv.hist.send(long, old_id)[0] and not srv.hist.send(very, new_id)[0] and not srv.hist.send(pic, new_id)[0]
    ok = []
    t = threading.Thread(target=lambda: ok.append(srv.hist.send(long, new_id)[0]))
    t.start()
    parts = [p.hist() for _ in range(3)]
    t.join(5)
    assert ok == [True] and all(x["put"] for x in parts) and "".join(x["s"] for x in parts) == "l" * 20_000


def test_history_works_with_clipboard_sync_off(srv):
    """Nothing goes to the phone by itself, and this laptop's copies are kept all the same."""
    srv.config.settings["clipsync"] = False
    p = NewPhone(srv.config.pair_link(), srv.port)
    srv._clip_changed("mine")
    srv.hist.flush()
    p.send(t="ping", ts=1)
    seen = []
    while not seen or seen[-1]["t"] != "pong":
        seen.append(p.recv())
    assert not any(m["t"] == "clip" for m in seen) and texts(srv.hist) == ["mine"]


# ======================================================================== the page
class App:
    def __init__(self, srv):
        self.server, self.out = srv, []

    def emit(self, kind, data):
        self.out.append((kind, json.loads(json.dumps(data))))


def test_the_page_api(srv, monkeypatch):
    app = App(srv)
    api = webapp.Api(app)
    cliphist.hook(srv, app.emit)
    srv.hist.copied("nobody looks")
    srv.hist.flush()
    assert app.out == []
    assert [i["s"] for i in api.clips_open()["items"]] == ["nobody looks"]
    srv.hist.copied("https://example.com/x")
    srv.hist.copied("needle at the end " + "x" * 5000 + " haystack")
    srv.hist.flush()
    kind, d = app.out[-1]
    assert kind == "clips" and d["on"] and not d["keep"] and [i["kind"] for i in d["items"]] == ["text", "link", "text"]
    long, link, first = d["items"]
    assert len(long["s"]) == 400 and long["n"] == 5027 and (long["src"], long["type"], long["sid"]) == ("This laptop", "this", "this")
    assert api.clips_search("HAYSTACK needle") == [long["id"]] and api.clips_search("nothing") == []
    assert api.clips_text(long["id"]).endswith("haystack") and api.clips_text("no") is None
    # a copy goes on the clipboard, and up in the list; the watcher then sees nothing new
    assert api.clips_copy(first["id"]) and srv.hist.board.text == "nobody looks" and srv.hist.entries[0].id == first["id"]
    assert not api.clips_copy("no") and not api.clips_copy(None)
    opened = []
    monkeypatch.setattr("webbrowser.open", lambda u: opened.append(u) or True)
    assert api.clips_browse(link["id"]) and not api.clips_browse(long["id"]) and opened == ["https://example.com/x"]
    assert api.clips_pin(link["id"], True) is None and api.clips_delete(long["id"]) and not api.clips_delete(long["id"])
    api.clips_clear(False)
    assert [e.id for e in srv.hist.entries] == [link["id"]]
    api.clips_clear(True)
    assert srv.hist.entries == []
    assert api.clips_set("keep", True)["keep"] and not api.clips_set("on", False)["on"] and api.clips_set("save_dir", True)["on"] is False
    n = len(app.out)
    api.clips_open(False)
    srv.hist.set_on(True)
    assert len(app.out) == n and api.clips_targets() == [] and api.clips_send("x", "y")["ok"] is False


def test_pictures_for_the_page(srv):
    api = webapp.Api(App(srv))
    p = png()
    srv.hist.board.picture = ("png", p)
    srv.hist.looked()
    srv.hist.flush()
    i = api.clips_open()["items"][0]
    assert (i["kind"], i["w"], i["h"], i["size"]) == ("picture", 40, 30, len(p)) and len(json.dumps(i)) < 400
    assert api.clips_picture(i["id"]) == "data:image/png;base64," + base64.b64encode(p).decode()
    assert api.clips_thumb(i["id"]).startswith("data:image/jpeg;base64,") and api.clips_text(i["id"]) == ""
    assert api.clips_copy(i["id"]) and srv.hist.board.png == p


def test_a_copy_from_the_history_keeps_where_it_came_from(srv):
    srv.hist.from_phone("from the phone", PhoneSession())
    srv.hist.flush()
    srv.hist.copy(srv.hist.entries[0].id)
    srv._clip_changed("from the phone")
    srv.hist.flush()
    assert srv.hist.entries[0].src["type"] == "phone"
    srv._clip_changed("from the phone")           # and later a real copy here
    srv.hist.flush()
    assert srv.hist.entries[0].src["type"] == "this"


def test_the_window_without_a_history(tmp_path):
    assert webapp.Api(App(object())).clips_open() is None
    cliphist.hook(object(), print)


def test_searching_a_full_history_is_quick(h):
    for i in range(200):
        h._text(f"{i} " + "Lorem ipsum " * 16_000, cliphist.THIS)
    t = time.perf_counter()
    assert len(h.find("199 ipsum")) == 1
    assert time.perf_counter() - t < 1.5
    assert len(json.dumps(h.state())) < 200_000


# ======================================================================== found when it was joined with the rest
def test_what_was_on_its_way_does_not_come_back_after_clear(h):
    """A linked laptop's picture takes a while to arrive. Clear, or off and on again, in the meantime: it stays out."""
    go, asked = threading.Event(), threading.Event()

    class Clip:
        def fetch_blob(self, *a):
            asked.set()
            go.wait(5)
            return png()
    for forget in (h.clear, lambda: (h.set_on(False), h.set_on(True))):
        go.clear(), asked.clear()
        h.from_laptop(Clip(), b"\x02" * 8, "aa", {"formats": ["image"], "sizes": {"image": 900}})
        assert asked.wait(3)
        forget()
        go.set()
        assert wait(lambda: not h._far_busy)
        assert texts(h) == []
    h._take(lambda: (h.clear(), h._text("read before, added after", cliphist.THIS)))
    assert texts(h) == []
    h.copied("a new one")
    assert texts(h) == ["a new one"]


def test_clear_removes_what_another_program_has_open(h):
    h.set_keep(True)
    h.copied("hello")
    h.board.picture = ("png", png())
    h.looked()
    h.flush()
    h._save()
    files = sorted(h.folder.iterdir())
    assert len(files) == 2
    f = open(files[0], "rb")                    # Windows: cannot be deleted now
    threading.Timer(0.3, f.close).start()
    h.clear(pinned=True)
    assert not h.folder.exists() and h.saved


def test_closing_waits_for_a_save_that_runs(h, monkeypatch):
    h.set_keep(True)
    h.copied("last words")
    h.flush()
    slow, inside, write = threading.Event(), threading.Event(), h._write
    monkeypatch.setattr(h, "_write", lambda *a: (inside.set(), slow.wait(3), write(*a)))
    threading.Thread(target=h._save, daemon=True).start()
    assert inside.wait(3)
    threading.Timer(0.3, slow.set).start()
    h.close()
    assert [e.text for e in History(h.config, board=None)._read()] == ["last words"]


def test_a_promise_that_came_while_the_worker_was_busy_is_not_read(h, monkeypatch):
    h.looked()
    h.flush()
    assert h.board.reads == 1
    monkeypatch.setattr(h, "_linked", iter([False, True, True]).__next__)       # the other laptop's copy came right after
    h.looked()
    h.flush()
    assert h.board.reads == 1


def test_sizes_that_are_no_table_are_ignored(h):
    h.from_laptop(None, b"\x02" * 8, "aa", {"formats": ["image"], "sizes": [1]})
    assert texts(h) == []


def test_lengths_for_the_phone_are_as_android_counts(srv):
    """An emoji is two there. Counted as one, a cut text looked whole and was copied cut."""
    p = NewPhone(srv.config.pair_link(), srv.port)
    s = "\U0001F600" * 200
    srv.hist.copied(s)
    srv.hist.flush()
    i = p.ask(op="list")["items"][0]
    assert i["n"] == 400
    big = "\U0001F600" * 60_000                  # more than Android takes, in fewer characters than the limit
    srv.hist.copied(big)
    srv.hist.flush()
    eid = srv.hist.entries[0].id
    p.send(t="hist", op="get", id=eid)
    got, m = "", {"i": 0, "of": 2}
    while m["i"] < m["of"] - 1:
        if (new := p.hist())["op"] == "text":
            m, got = new, got + new["s"]
    assert m["cut"] and cliphist.units(got) == cliphist.PHONE_CHARS and big.startswith(got)
    assert not srv.hist.send(eid, p.id.hex())[0]


def test_a_secret_of_the_laptop_stays_one_on_the_phone(srv, monkeypatch):
    """The phone may fetch it by hand, but must know, or it comes back as an ordinary copy."""
    p = NewPhone(srv.config.pair_link(), srv.port)
    srv.clip = type("W", (), {"put": lambda *a: None})()
    now = ["hunter2", True]
    monkeypatch.setattr(winclip, "get_text", lambda skip_secrets=False: None if skip_secrets and now[1] else now[0])

    def fetch():
        p.send(t="clipget")
        while (m := p.recv())["t"] != "clip":
            pass
        return m
    try:
        assert fetch() == {"t": "clip", "s": "hunter2", "asked": True, "secret": True}
        now[:] = ["hello", False]
        assert fetch() == {"t": "clip", "s": "hello", "asked": True}
    finally:
        srv.clip = None
