"""What must not get lost now that SyncPad sleeps until something happens (see test_idle.py)."""
import threading
import time
from types import SimpleNamespace

from test_idle import SOON, Clip, app  # noqa: F401  (app is a fixture)
from test_link import Board, ready, two, wait  # noqa: F401  (two is a fixture)
from test_linkbackend import FakeOverlays, drain, setup

from syncpad import clipnote, wire, winclip
from syncpad.linkclip import LinkClip


def test_files_from_a_laptop_ask_at_once_with_the_window_closed(app):  # noqa: F811
    """The question ends by itself after a minute: ten seconds of it must not pass unseen."""
    out = []
    threading.Thread(target=lambda: out.append(app.ask_file("ab", {"files": [{"name": "a.txt", "size": 3}]}, 5)), daemon=True).start()
    assert app.want_show.wait(SOON) and len(app.waiting) == 1
    app.answer_file(next(iter(app.waiting)), True)
    assert wait(lambda: out == [True], SOON)


def test_the_classic_window_is_asked_about_files_when_it_takes_over(app, monkeypatch):  # noqa: F811
    """The page never came up: nobody would see a question put to it."""
    from syncpad import ui
    asked = []

    class Classic:
        def __init__(self, *a):
            asked.append(app.link.clip.on_ask)
            self.q = app.q

        def run(self):
            pass
    monkeypatch.setattr(ui, "App", Classic)
    app.link.clip = SimpleNamespace(on_ask=app.ask_file)
    app.load_failed = "test"
    app._fallback()
    assert asked == [None]


def test_text_from_the_phone_never_goes_back_to_it(monkeypatch):
    """It reaches the clipboard while the watcher is about to read what was copied here a moment before."""
    clip, got = Clip(monkeypatch), []
    w = winclip.Watcher(got.append)

    def read(skip_secrets=False):
        if clip.text == "made here":
            t = threading.Thread(target=w.put, args=("from the phone",))
            t.start()
            t.join(2)                               # the phone's connection must not wait for this read either
            assert not t.is_alive()
        return clip.text
    monkeypatch.setattr(winclip, "get_text", read)
    w.start()
    time.sleep(0.1)
    clip.put("made here")
    time.sleep(0.5)
    assert "from the phone" not in got
    clip.put("made here later")
    assert wait(lambda: got[-1:] == ["made here later"], SOON)


def test_our_own_readers_take_turns(monkeypatch):
    """One piece of news wakes them all. Excel may take a second to hand over a picture of the cells, and while one
    of them has the clipboard open the others cannot read it."""
    clip, seen, offers, opened = Clip(monkeypatch), [], [], threading.Lock()
    mine = []                                       # readers other tests left behind must not queue up here too

    def read(took, tries=20):
        for _ in range(tries):                      # as winclip and linkboard try
            if opened.acquire(blocking=False):
                try:
                    time.sleep(took)
                    return clip.text
                finally:
                    opened.release()
            time.sleep(0.01)
        return None
    monkeypatch.setattr(winclip, "get_text", lambda skip_secrets=False: read(0.6) if threading.current_thread() in mine else None)

    class NewsBoard(Board):
        def changes(self):
            return clipnote.changes()

        def seq(self):
            return clip.n

        def get(self):
            text = read(0.6, 25)
            return {"text": text} if text else None

    class Link:
        config = None

        def connected_peers(self):
            return []
    c = LinkClip(Link(), NewsBoard(), "x")
    c.offer_snapshot = offers.append
    c.start()
    w = winclip.Watcher(seen.append)
    mine.append(w)
    w.start()
    time.sleep(0.1)
    try:
        clip.put("a table")
        assert wait(lambda: seen == ["a table"] and offers == [{"text": "a table"}], 3)
    finally:
        c.stop()


def test_the_classic_windows_link_is_marked_and_never_synced(monkeypatch):
    from syncpad.ui import App
    put, said = [], []

    class A:
        _link = "syncpad://pair"

        class server:
            class clip:
                put = staticmethod(lambda s, secret=False: put.append((s, secret)) or True)
        say = said.append
    monkeypatch.setattr(winclip, "set_text", lambda *a: 1 / 0)
    App.copy_link(A())
    assert put == [("syncpad://pair", True)] and "Link copied" in said[0]


def test_the_glow_is_back_and_the_pill_gone_with_the_pointer(two):  # noqa: F811
    a, b, ia, ib, ba, bb, src, placed, events, c, s = setup(two)
    ov = FakeOverlays()
    ba._cursor, ba.overlays = lambda: (1917, 500), ov
    a.link.attach_source(ba)
    ba.source = src
    threading.Thread(target=ba._glow_loop, args=(ba.root,), daemon=True).start()

    def near():
        drain(ba, ov)
        return [x[2] for x in ov.calls if x[0] == "near"]
    try:
        assert wait(near, SOON)
        for _ in range(3):
            assert a.link.connect(b.config.host_id, wire.EDGE_LEFT, 0.5)
            time.sleep(0.15)                        # it rests by now
            near()
            ov.calls.clear()
            a.link.release()
            t = time.monotonic()
            assert wait(near, 2) and any(x[0] == "released" for x in ov.calls)
            assert time.monotonic() - t < 0.2
    finally:
        ba.stop()
        bb.stop()


def test_held_keys_are_let_go_after_every_rest(two):  # noqa: F811
    """Nobody was in control for a while, so both sides sleep. A key that is held, and then silence."""
    a, b, ia, ib = two
    c = ready(a, b)
    send = c._sendto
    for _ in range(3):
        time.sleep(0.6)
        assert c.enter(wire.EDGE_LEFT, 0.5) and c.key(0x1E, True)
        assert wait(lambda: ib.keys == {0x1E}, SOON)
        time.sleep(0.6)
        assert ib.keys == {0x1E}                    # the signs of life came, though the pointer lay still
        c._sendto = lambda pkt, addr: None
        t = time.monotonic()
        assert wait(lambda: not ib.keys, 1)
        assert time.monotonic() - t < 0.6
        c._sendto = send
        c.leave()
        assert wait(lambda: b.link.target.active is None, SOON)
