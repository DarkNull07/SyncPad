"""What the Laptops page does through the backend: sharing per laptop, the view window, what pairing was for, the cable."""
import json
import threading
import time

from test_link import two, wait  # noqa: F401  (two is a fixture)
from test_linkbackend import setup
from test_linkcode import of, pair2  # noqa: F401  (pair2 is a fixture)

from syncpad import linkinput as li
from syncpad import remotewin, webapp, wire
from syncpad.linkui import CONNECTED, FakeBackend, PeerInfo


def code_for(b, bb, a, monkeypatch, gb, **kw):
    monkeypatch.setattr(a.link, "discover", lambda t=1: [{"h": b.config.host_id.hex(), "addr": "127.0.0.1", "port": b.port}])
    bb.show_code({"control": True}, **kw)
    assert wait(lambda: of(gb, "code"))
    return of(gb, "code")[0].data["code"]


def windows(monkeypatch):
    opened = []

    class Win:
        def __init__(self, on_event):
            self.on_event = on_event

        def close(self):
            self.on_event("closed", {"why": "user"})

    def open_window(link, peer, monitor=None, view_only=False, on_event=lambda kind, data: None):
        opened.append((peer, view_only, on_event))
        on_event("open", {})
        return Win(on_event)
    monkeypatch.setattr(remotewin, "open_window", open_window)
    return opened


def test_paired_to_view_opens_the_window_and_shares_nothing(pair2, monkeypatch):
    a, b, ba, bb, ga, gb = pair2
    opened = windows(monkeypatch)
    ba.type_code(code_for(b, bb, a, monkeypatch, gb, intent="view"), "view")
    assert wait(lambda: opened)
    pid = b.config.host_id.hex()
    assert opened[0][:2] == (pid, False) and len(opened) == 1       # the laptop that showed the code opens nothing
    assert not ba.sharing(pid) and not bb.sharing(a.config.host_id.hex())
    assert of(ga, "paired")[0].peer.sharing is False
    assert wait(lambda: next(p for p in ba.peers()).viewing)
    opened[0][2]("closed", {"why": "refused"})
    p = ba.peers()[0]
    assert p.denied and not p.viewing and any("allow" in e.data for e in of(ga, "warn"))
    ba.open_window(pid, view_only=True)
    opened[1][2]("stats", {"fps": 60})                               # a picture came: it is allowed now
    assert opened[1][1] is True and not ba.peers()[0].denied
    ba.close_window(pid)
    assert not ba.peers()[0].viewing


def test_paired_to_share_turns_on_crossing(pair2, monkeypatch):
    a, b, ba, bb, ga, gb = pair2
    ba.settings["link_mode"] = "hotkey"
    ba.type_code(code_for(b, bb, a, monkeypatch, gb, intent="share"), "share")
    assert wait(lambda: of(ga, "paired") and of(gb, "paired"))
    assert ba.settings["link_mode"] == "edge" and ba.sharing(b.config.host_id.hex()) and bb.sharing(a.config.host_id.hex())


def test_an_older_remotewin_still_tells_when_it_closes(two, monkeypatch):
    *_, ba, bb, src, placed, events, c, s = setup(two)
    pid = two[1].config.host_id.hex()

    class Old:
        closed = threading.Event()
    monkeypatch.setattr(remotewin, "open_window", lambda link, peer, monitor=None: Old())
    try:
        w = ba.open_window(pid)
        assert ba.open_window(pid) is w and ba.peers()[0].viewing
        w.closed.set()
        assert wait(lambda: not ba.peers()[0].viewing)
    finally:
        ba.stop()
        bb.stop()


def test_sharing_off_keeps_the_mouse_here(two):
    a, b, ia, ib, ba, bb, src, *_ = setup(two)
    pid = b.config.host_id.hex()
    try:
        ba.set_share(pid, False)
        src.push(li.EDGE, 0, li.POS_ONE // 2)
        src.push(li.HOTKEY, li.HK_NEXT)
        src.push(li.HOTKEY, li.HK_TOGGLE)
        time.sleep(0.3)
        assert a.link.current is None and not ba.peers()[0].sharing
        ba.set_share(pid, True)
        src.push(li.EDGE, 0, li.POS_ONE // 2)
        assert wait(lambda: a.link.current is not None)
        ba.set_share(pid, False)                                    # the mouse comes back at once
        assert a.link.current is None
        json.dumps(ba.settings["link_share"])
    finally:
        ba.stop()
        bb.stop()


def test_the_arrow_keys_follow_the_desk(two):
    a, b, ia, ib, ba, bb, src, *_ = setup(two)
    pid = b.config.host_id.hex()
    try:
        assert ba._row([pid]) == ["local", pid]
        ba.arr.laptop(pid).ox -= 60                                 # now it stands on the left
        assert ba._row([pid]) == [pid, "local"]
        src.push(li.HOTKEY, li.HK_PREV)
        assert wait(lambda: a.link.current is not None)
        src.push(li.HOTKEY, li.HK_NEXT)
        assert wait(lambda: a.link.current is None)
    finally:
        ba.stop()
        bb.stop()


def test_a_refusal_shows_until_it_is_allowed(two):
    a, b, ia, ib, ba, bb, src, *_ = setup(two)
    pid = b.config.host_id
    try:
        b.config.set_host_perms(a.config.host_id, control=False)
        a.link.connect(pid)
        assert wait(lambda: ba.peers()[0].denied)
        b.config.set_host_perms(a.config.host_id, control=True)
        assert wait(lambda: a.link.connect(pid) and a.link.current is not None)
        assert wait(lambda: not ba.peers()[0].denied)
    finally:
        ba.stop()
        bb.stop()


def test_cable_words_come_from_link_or_not_at_all(two):
    *_, ba, bb, src, placed, events, c, s = setup(two)
    try:
        assert ba.cable() is None or isinstance(ba.cable(), dict)
        ba.link.cable = lambda: {"state": "waiting", "blocked": True}
        ba.link.allow_cable = lambda: (True, "Allowed")
        assert ba.cable()["blocked"] and ba.allow_cable() == (True, "Allowed")
        ba.link.cable = lambda: 1 / 0
        assert ba.cable() is None
    finally:
        ba.stop()
        bb.stop()


class App:
    """The parts of WebApp the Laptops page needs, without threads or a window."""
    share_with, _place, set_link_option = webapp.WebApp.share_with, webapp.WebApp._place, webapp.WebApp.set_link_option
    _load_layout, _save_layout = webapp.WebApp._load_layout, webapp.WebApp._save_layout
    link_state, _cable = webapp.WebApp.link_state, webapp.WebApp._cable

    def __init__(self):
        self.link, self.dirty = FakeBackend(), set()
        self.config = type("C", (), {"settings": {}, "save": lambda self: None})()
        self.peers = {p.id: p for p in self.link.peers()}
        self.arr = self._load_layout()


def test_the_map_only_has_laptops_that_share_and_remembers_places():
    a = App()
    pid = next(iter(a.peers))
    me = a.arr.local.bounds()
    lap = a.arr.laptop(pid)
    lap.ox -= lap.bounds()[2] - me[0]                              # to the left of this one
    left = lap.ox
    assert a.arr.valid()
    assert a.share_with(pid, False) and [l["id"] for l in a.link_state()["arrangement"]] == ["local"]
    assert a.share_with(pid, True) and a.arr.laptop(pid).ox == left
    st = json.loads(json.dumps(a.link_state()))
    assert st["options"]["edge"] is True and st["cable"]["ports"]["usb4"] and st["peers"][0]["via"] == "lan"
    webapp.Api.link_mode(type("X", (), {"_app": a})(), {"edge": False})
    assert a.config.settings["link_mode"] == "hotkey" and a.link_state()["options"]["edge"] is False


def test_nobody_stands_alone_when_the_one_between_leaves():
    a = App()
    mons = next(iter(a.peers.values())).monitors
    a.peers["far"] = far = PeerInfo("far", "Far", "", mons, CONNECTED, True)
    a._place(far)
    assert a.arr.valid() and len(a.arr.laptops) == 3
    a.share_with("fp-travel", False)
    assert a.arr.valid() and any(s.la == "far" for s in a.arr.segments())


def test_the_page_speaks_plainly():
    text = "".join((webapp.WEBUI / n).read_text("utf-8") for n in ("index.html", "app.js"))
    for word in (">Edge<", ">Hotkey<", ">Window<", "Remote window", "Hotkeys"):
        assert word not in text, word
    assert "id === 'remote'" in text and "The pointer crosses here" in text and "It can damage a port" in text
    assert wire.ST_DENIED
