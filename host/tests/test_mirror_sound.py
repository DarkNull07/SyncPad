"""The phone's sound on its way through the laptop: passed on as it is, bounded, and only when both sides want it."""
import json
import time

import pytest

from syncpad import mirror, wire
from test_mirror import Home, Screen, begin, is_, opened, srv, until  # noqa: F401


def packet(n, data=b"opus", flags=0, codec=1):
    return wire.MIRROR_SOUND.pack(wire.M_SOUND, flags, n, codec, n * 20) + data


def live(srv, sound=1):
    home, screen, st = begin(srv, Home(srv, sound=sound))
    return home, screen, opened(srv, st, screen), st


def sounds(page, count):
    out = []
    while len(out) < count:
        op, d = page.recv()
        if op == 2 and d[0] == wire.M_SOUND:
            out.append(d)
    return out


def test_passed_on_unchanged_and_answered(srv):
    home, screen, page, st = live(srv)
    assert st["sound"] == "off" and st["sound_set"] == {"on": False, "volume": 100, "mute": False}
    page.send(t="sound", v=True)
    screen.expect({"t": "sound", "v": True})
    screen.send(t="sound", s="ask")
    assert until(lambda: srv.mirror.state()["sound"] == "ask")
    screen.send(t="sound", s="on")
    assert until(lambda: srv.mirror.state()["sound"] == "on")
    sent = [packet(1, flags=1), packet(2, b"\0" * 400), packet(3), packet(4, codec=2), packet(5, b"", flags=2)]
    for d in sent:
        screen.ch.send(d)
    assert sounds(page, 5) == sent
    screen.expect({"t": "sound", "n": 5})
    stats = until(lambda: [d for k, d in srv.events if k == "mirror_stats" and d["sound"]], 3)
    assert stats[0]["sound"] == 5 and stats[0]["sound_left"] == 0
    page.send(t="sound", v=False)
    screen.expect({"t": "sound", "v": False})
    screen.ch.send(packet(6))
    screen.show(True)
    assert page.picture()[1] == 1                       # nothing more of the sound came first
    page.close()
    screen.close()
    home.close()


def test_malformed_sound_changes_nothing(srv):
    home, screen, page, _ = live(srv)
    page.send(t="sound", v=1)                           # not a yes
    page.send(t="sound")
    page.send(t="sound", v=True)
    screen.expect({"t": "sound", "v": True})
    for bad in (b"\x15", packet(1)[:9], packet(2, codec=9), packet(3, b"x" * 5000)):
        screen.ch.send(bad)
    screen.ch.send(packet(4))
    assert sounds(page, 1) == [packet(4)]
    screen.send(t="sound", s=["on"])
    assert until(lambda: srv.mirror.state()["sound"] == "error") and srv.mirror.state()["state"] == "live"
    page.close()
    screen.close()
    home.close()


def test_a_slow_page_gets_the_newest(srv):
    """Nothing here blocks or grows, and pictures and sound do not push each other out."""
    home, screen, page, _ = live(srv)
    show = srv.mirror.live
    show.sound_on = True
    with show.cv:                                       # the page takes nothing meanwhile
        for n in range(1, 41):
            show.heard_sound(packet(n))
        assert [wire.MIRROR_SOUND.unpack_from(d)[2] for d in show.sounds] == list(range(31, 41)) and show.sound_left == 30
        show._drop(7, time.monotonic())
        assert len(show.sounds) == show.SOUNDS
    assert [wire.MIRROR_SOUND.unpack_from(d)[2] for d in sounds(page, 10)] == list(range(31, 41))
    page.close()
    screen.close()
    home.close()


def test_stops_when_nobody_looks(srv, monkeypatch):
    home, screen, page, _ = live(srv)
    page.send(t="sound", v=True)
    screen.expect({"t": "sound", "v": True})
    page.send(t="pause", v=True)
    screen.expect({"t": "pause", "v": True})
    screen.ch.send(packet(1))
    end = time.monotonic() + 3
    while srv.mirror.live.sound_got < 1 and time.monotonic() < end:      # dropped before the pause is over
        time.sleep(0.005)
    page.send(t="pause", v=False)
    screen.expect({"t": "pause", "v": False})
    screen.ch.send(packet(2))
    assert sounds(page, 1) == [packet(2)]
    page.close()                                        # the page is gone: at once, not only with the pictures
    screen.expect({"t": "sound", "v": False})
    screen.close()
    home.close()


def test_an_old_answer_is_not_the_answer_to_a_new_question(srv):
    """"Ask again" after a no: any news before the phone answers would else show the old no again and switch the sound off."""
    home, screen, page, _ = live(srv)
    page.send(t="sound", v=True)
    screen.expect({"t": "sound", "v": True})
    screen.send(t="sound", s="denied")
    assert until(lambda: srv.mirror.state()["sound"] == "denied")
    page.send(t="sound", v=True)
    screen.expect({"t": "sound", "v": True})
    screen.send(t="geom", w=2400, h=1080)
    assert until(lambda: srv.mirror.state()["w"] == 2400) and srv.mirror.state()["sound"] == "off"
    page.close()
    screen.close()
    home.close()


def test_the_picture_may_be_back_before_the_phone_itself(srv):
    """After the laptop slept: the screen's own connection says whether there is sound, so nobody is told to update."""
    home, screen, page, _ = live(srv)
    for x in (page, screen, home):
        x.close()
    until(lambda: not srv.all_sessions())

    class Back(Screen):
        def send(self, **m):
            super().send(**m, **({"sound": 1} if m["t"] == "hello" else {}))

    back = Back(home, "", srv.port)
    page = opened(srv, is_(srv, "live"), back)
    assert srv.mirror.state()["sound"] == "off"
    page.send(t="sound", v=True)
    back.expect({"t": "sound", "v": True})
    page.close()
    back.close()


@pytest.mark.parametrize("sound, says", [(None, "app"), (0, "old"), ([1], "app")])
def test_a_phone_that_cannot_is_never_asked(srv, sound, says):
    home, screen, page, st = live(srv, sound)
    assert st["sound"] == says
    page.send(t="sound", v=True)
    page.send(t="nav", a="home")
    assert screen.next() == {"t": "nav", "a": "home"}   # not a word about sound
    page.close()
    screen.close()
    home.close()


def test_the_choice_is_kept(srv, tmp_path):
    srv.mirror.set_sound({"on": True, "volume": 40})
    srv.mirror.set_sound({"mute": True})
    for bad in ({"volume": "loud"}, {"on": 1}, {"volume": float("nan")}, {}, {"volume": True}, []):
        srv.mirror.set_sound(bad)
    assert srv.mirror.state()["sound_set"] == {"on": True, "volume": 40, "mute": True}
    kept = json.loads(srv.config.path.read_text("utf-8"))["settings"]
    assert (kept["sound_on"], kept["sound_volume"], kept["sound_mute"]) == (True, 40, True)
    srv.config.settings.update(sound_on="yes", sound_volume=4000)
    assert srv.mirror.state()["sound_set"] == {"on": False, "volume": 100, "mute": True}


def test_names_match_the_phone():
    assert mirror.SOUNDS == ("off", "ask", "denied", "partial", "on", "old", "error")
