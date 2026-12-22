"""Pairing two laptops by a typed code: over the network, and through iroh with no shared address."""
import asyncio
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
