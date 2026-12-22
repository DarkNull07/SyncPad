"""Pairing two laptops by a typed code: over the network, and through iroh with no shared address."""
import asyncio
import json
import socket
import threading
import time

import pytest

from syncpad import linkbackend, linkpair, remote
from syncpad.linkpair import PairError
from test_link import laptop, wait


def events(server):
    b = linkbackend.install(server, input_factory=None)
    got = []
    b.cb = got.append
    return b, got


def of(got, kind):
    return [e for e in got if e.kind == kind]


@pytest.fixture
def pair2(tmp_path, monkeypatch):
    laptop.flags.clear()
    a, _, _ = laptop(tmp_path, "A")
    b, _, _ = laptop(tmp_path, "B")
    monkeypatch.setattr(linkpair, "discover", lambda *x, **k: [])       # two different networks
    ba, ga = events(a)
    bb, gb = events(b)
    yield a, b, ba, bb, ga, gb
    ba.stop()
    bb.stop()
    a.stop()
    b.stop()


def test_code_shape_and_meeting_point():
    k = remote.meeting_key("ABCDE23456")
    assert k == remote.meeting_key("ABCDE23456") != remote.meeting_key("ABCDE23457") and len(k) == 32
    assert len(remote.meeting_id(k)) == 64
    if remote.available():
        from iroh import iroh_ffi as f
        assert str(f.SecretKey.from_bytes(k).public()) == remote.meeting_id(k)


def test_code_on_the_same_network(pair2, monkeypatch):
    a, b, ba, bb, ga, gb = pair2
    monkeypatch.setattr(a.link, "discover", lambda t=1: [{"h": b.config.host_id.hex(), "addr": "127.0.0.1", "port": b.port}])
    bb.show_code({"control": True, "clipboard": False, "files": "ask"})
    assert wait(lambda: of(gb, "code"))
    d = of(gb, "code")[0].data
    assert len(d["code"]) == 11 and d["anywhere"] is False and 100 < d["seconds"] <= 120
    ba.type_code("AAAAA-AAAAA")
    assert wait(lambda: of(ga, "code_failed")) and of(ga, "code_failed")[0].data == "Wrong code"
    ba.type_code(d["code"].lower())
    assert wait(lambda: of(ga, "paired") and of(gb, "paired"))
    assert [e.data for e in of(gb, "code_gone")] == ["used"]
    p = b.config.host_perms(a.config.host_id)
    assert (p["control"], p["clipboard"], p["files"], p["internet"]) == (True, False, "ask", False)     # as chosen beside the code
    assert not b.link.pairing.code_left()


def test_too_many_wrong_codes_end_it(pair2, monkeypatch):
    a, b, ba, bb, ga, gb = pair2
    monkeypatch.setattr(a.link, "discover", lambda t=1: [{"h": b.config.host_id.hex(), "addr": "127.0.0.1", "port": b.port}])
    bb.show_code()
    assert wait(lambda: of(gb, "code"))
    for i in range(5):
        ba.type_code("AAAAA-AAAAA")
        assert wait(lambda: len(of(ga, "code_failed")) == i + 1)
    assert wait(lambda: [e.data for e in of(gb, "code_gone")] == ["tries"])
    ba.type_code(of(gb, "code")[0].data["code"])
    assert wait(lambda: len(of(ga, "code_failed")) == 6) and not a.config.hosts()


def test_code_runs_out_and_can_be_cancelled(pair2, monkeypatch):
    _, b, _, bb, _, gb = pair2
    monkeypatch.setattr(linkpair, "CODE_TTL", 1)
    bb.show_code()
    assert wait(lambda: [e.data for e in of(gb, "code_gone")] == ["time"], 4)
    monkeypatch.setattr(linkpair, "CODE_TTL", 60)
    bb.show_code()
    assert wait(lambda: len(of(gb, "code")) == 2)
    bb.cancel_code()
    time.sleep(0.4)
    assert not b.link.pairing.code_left() and len(of(gb, "code_gone")) == 1


def test_bad_code_is_said_at_once(pair2):
    _, _, ba, _, ga, _ = pair2
    ba.type_code("abc")
    assert wait(lambda: of(ga, "code_failed")) and "10" in of(ga, "code_failed")[0].data


class SameLoop(remote.Remote):
    """A second laptop in this process: iroh's Python binding has one event loop per process."""

    def __init__(self, config, port, other):
        super().__init__(config, port)
        self._loop = other._loop
        asyncio.run_coroutine_threadsafe(self._serve(), self._loop)


@pytest.mark.skipif(not remote.available(), reason="iroh is not installed")
def test_code_from_another_network(pair2):
    """Needs the internet: only the code is shared, no address, and Link then connects through iroh."""
    a, b, ba, bb, ga, gb = pair2
    ra = remote.Remote(a.config, a.port).start()
    assert remote.wait_until(lambda: ra.id, 10), ra.error
    rb = SameLoop(b.config, b.port, ra)
    try:
        if not remote.wait_until(lambda: rb.id and ra.online, 12):
            pytest.skip("no internet")
        for s, r, k in ((a, ra, ba), (b, rb, bb)):
            s.remote = k.remote = r
            s.link.dialer = r.dial
        bb.show_code({"control": True})
        assert wait(lambda: of(gb, "code"), 20)
        d = of(gb, "code")[0].data
        assert d["anywhere"] is True
        ba.type_code(d["code"])
        assert wait(lambda: of(ga, "paired") or of(ga, "code_failed"), 40)
        assert not of(ga, "code_failed"), of(ga, "code_failed")[0].data
        assert wait(lambda: of(gb, "paired"))
        ca, cb = a.config.hosts()[b.config.host_id], b.config.hosts()[a.config.host_id]
        assert ca["key"] == cb["key"] and ca["addrs"] == cb["addrs"] == []          # no loopback address kept
        assert (ca["remote"], cb["remote"]) == (rb.id, ra.id)
        assert ca["perms"]["internet"] and cb["perms"]["internet"] and cb["perms"]["control"] and not ca["perms"]["control"]
        c = a.link.controllers[b.config.host_id]
        assert wait(lambda: c.connected and c.via == "internet", 25)
        # The meeting point is gone, and never let anything but the code exchange through.
        assert wait(lambda: bb._code is None)
    finally:
        rb.id and asyncio.run_coroutine_threadsafe(rb._ep.close(), ra._loop)
        ra.stop()


def test_meeting_point_only_takes_the_code_exchange():
    link = remote.PairLink.__new__(remote.PairLink)
    assert link.may_open(b"SPDP" + bytes([2, 1]) + bytes(23))
    assert not link.may_open(b"SPDP" + bytes([2, 0]) + bytes(23))           # the 6-digit way needs the list
    assert not link.may_open(b"SPD1" + bytes([4]) + bytes(24)) and not link.trusted()


def test_a_code_works_once_even_when_typed_twice_at_once(pair2):
    a, b, *_ = pair2
    code, out = b.link.pair_code(), []

    def go():
        try:
            out.append(linkpair.pair_with(a.config, "127.0.0.1", b.port, code=code))
        except PairError as e:
            out.append(e)
    ts = [threading.Thread(target=go) for _ in range(3)]
    [t.start() for t in ts]
    [t.join(10) for t in ts]
    assert sum(isinstance(x, tuple) for x in out) == 1


def test_a_waits_until_b_has_stored_it(pair2, monkeypatch):
    """Closing right after the last message could lose it on a bad connection: only A would be paired then."""
    a, b, *_ = pair2
    real, stored = linkpair._keep, []

    def slow(config, *args):
        if config is b.config:
            time.sleep(0.6)
        real(config, *args)
        stored.append(config)
    monkeypatch.setattr(linkpair, "_keep", slow)
    linkpair.pair_with(a.config, "127.0.0.1", b.port, code=b.link.pair_code())
    assert stored == [a.config, b.config]


def test_a_used_code_does_not_stay_on_screen_when_the_connection_breaks(pair2, monkeypatch):
    a, b, _, bb, _, gb = pair2
    bb.show_code()
    assert wait(lambda: of(gb, "code"))
    real = linkpair._mac
    monkeypatch.setattr(linkpair, "_mac", lambda key, label, t: b"" if label == b"A ok" else real(key, label, t))
    monkeypatch.setattr(linkpair, "_keep", lambda *x: (_ for _ in ()).throw(OSError()))        # A dies there
    with pytest.raises(PairError):
        linkpair.pair_with(a.config, "127.0.0.1", b.port, code=of(gb, "code")[0].data["code"])
    assert wait(lambda: [e.data for e in of(gb, "code_gone")] == ["lost"])
    assert not of(gb, "paired")


def test_a_laptop_nearby_that_stalls_does_not_hold_it_up(pair2, monkeypatch):
    a, b, ba, bb, ga, gb = pair2
    dead = socket.create_server(("127.0.0.1", 0))                      # takes the connection and never answers
    near = [{"addr": "127.0.0.1", "port": p} for p in (dead.getsockname()[1], b.port)]
    monkeypatch.setattr(a.link, "discover", lambda t=1: near)
    bb.show_code()
    assert wait(lambda: of(gb, "code"))
    start = time.monotonic()
    ba.type_code(of(gb, "code")[0].data["code"])
    assert wait(lambda: of(ga, "paired")) and time.monotonic() - start < 3
    real = ba._type_nearby
    monkeypatch.setattr(ba, "_type_nearby", lambda code, cancel: real(code, cancel, 0.5))
    near.pop()
    ba.type_code("AAAAA-AAAAA")                                        # only the stalling one: told soon, not after 95 s
    assert wait(lambda: of(ga, "code_failed"), 4)
    dead.close()


def test_strange_discovery_answers(monkeypatch):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    good = {"h": "00" * 8, "p": 5, "caps": ["link"]}

    def answer():
        _, who = s.recvfrom(64)
        for m in ([], {"caps": ["link"]}, dict(good, h=7), dict(good, h="zz"), dict(good, p="x"), dict(good, p=70000), dict(good, caps=None), good):
            s.sendto(b"SPD!" + json.dumps(m).encode(), who)
        s.sendto(b"SPD!{", who)
    threading.Thread(target=answer, daemon=True).start()
    found = linkpair.discover(0.5, port=s.getsockname()[1], targets=("127.0.0.1",))
    s.close()
    assert [f["port"] for f in found] == [5]


def test_whatever_goes_wrong_the_page_hears_of_it(pair2, monkeypatch):
    a, _, ba, _, ga, _ = pair2
    monkeypatch.setattr(a.link, "discover", lambda t=1: 1 / 0)
    ba.type_code("AAAAA-AAAAA")
    assert wait(lambda: of(ga, "code_failed"))
