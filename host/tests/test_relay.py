"""Which relay SyncPad calls home. Without internet: the relays here are small TLS servers with a delay."""
import asyncio
import socket
import ssl
import threading
import time

import pytest

from syncpad import remote


def test_the_nearest_is_taken():
    assert remote.pick_relay({"usa": .28, "singapore": .06, "europe": .17}) == "singapore"
    assert remote.pick_relay({}) is None
    assert remote.pick_relay({}, "singapore") == "singapore", "no network just now: nothing to say about it"


def test_the_one_in_use_stays_unless_another_is_clearly_nearer():
    assert remote.pick_relay({"a": .060, "b": .055}, "a") == "a"
    assert remote.pick_relay({"a": .280, "b": .055}, "a") == "b"
    assert remote.pick_relay({"b": .200}, "a") == "b", "it is gone"


@pytest.fixture
def relays(tmp_path, monkeypatch):
    """start(seconds) -> url of a server that takes that long to greet."""
    import datetime

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    key, now = ec.generate_private_key(ec.SECP256R1()), datetime.datetime.now(datetime.timezone.utc)
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "localhost")])
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(1)
            .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), False).sign(key, hashes.SHA256()))
    pem = tmp_path / "relay.pem"
    pem.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
                    + cert.public_bytes(serialization.Encoding.PEM))
    real = ssl.create_default_context
    monkeypatch.setattr(ssl, "create_default_context", lambda *a, **k: real(cafile=str(pem)))
    server, socks = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER), []
    server.load_cert_chain(pem)

    def start(seconds):
        s = socket.create_server(("127.0.0.1", 0))
        socks.append(s)

        def one(c):
            time.sleep(seconds)                 # the connection itself was quick, as when a network answers for the relay
            try:
                server.wrap_socket(c, server_side=True).close()
            except OSError:
                pass

        def run():
            while True:
                try:
                    c, _ = s.accept()
                except OSError:
                    return
                threading.Thread(target=one, args=(c,), daemon=True).start()
        threading.Thread(target=run, daemon=True).start()
        return f"https://localhost.:{s.getsockname()[1]}/"
    yield start
    for s in socks:
        s.close()


def test_relays_are_timed_by_their_greeting(relays):
    far, near = relays(.25), relays(.03)
    gone = socket.create_server(("127.0.0.1", 0))
    dead = f"https://localhost.:{gone.getsockname()[1]}/"
    gone.close()
    times = remote.relay_times([far, near, dead])
    assert set(times) == {far, near} and times[near] < .15 < times[far]
    assert remote.pick_relay(times) == near


class FakeEndpoint:
    def __init__(self):
        self.did, self.shut = [], False

    def is_closed(self):
        return self.shut

    async def insert_relay(self, c):
        self.did.append(("in", c.url))

    async def remove_relay(self, url):
        self.did.append(("out", url))


@pytest.mark.skipif(not remote.available(), reason="iroh is not installed")
def test_a_new_network_brings_a_new_relay_but_not_under_a_live_connection(monkeypatch):
    real, times = asyncio.sleep, {"usa": .05, "asia": .3}
    monkeypatch.setattr(remote, "relay_urls", lambda: ["usa", "asia"])
    monkeypatch.setattr(remote, "relay_times", lambda urls: dict(times))
    r = remote.Remote(None, 0)
    r.online, busy = True, [False]
    monkeypatch.setattr(r, "_relayed", lambda: busy[0])

    async def go():
        monkeypatch.setattr(remote.asyncio, "sleep", lambda s: real(0))
        r._look, ep = asyncio.Event(), FakeEndpoint()
        r.relay = await r._nearest()
        assert r.relay == "usa"
        t = asyncio.ensure_future(r._stay_near(ep))
        r._look.set()
        await real(.1)
        assert ep.did == [], "still the nearest"
        times.update(usa=.3, asia=.05)
        busy[0] = True
        r._look.set()
        await real(.1)
        assert ep.did == [], "somebody is connected through it"
        busy[0] = False
        r._look.set()
        await real(.1)
        assert ep.did == [("in", "asia"), ("out", "usa")] and r.relay == "asia", "the new one first"
        t.cancel()
    asyncio.run(go())


class FakeConn:
    def __init__(self, relay):
        self.relay = relay

    def paths(self):
        from types import SimpleNamespace as N
        return [N(is_selected=False, is_relay=not self.relay, rtt_ms=5), N(is_selected=True, is_relay=self.relay, rtt_ms=90)]


def test_knows_who_is_reached_through_a_relay():
    from types import SimpleNamespace as N
    r = remote.Remote(None, 0)
    r.links[1] = N(peer="a", conn=FakeConn(True), closed=False)
    r.dials["b"] = N(rid="b", conn=FakeConn(False), closed=False)
    r.dials["c"] = N(rid="c", conn=None, closed=False)
    assert r.relayed("a") and not r.relayed("b") and not r.relayed("c") and not r.relayed("nobody")
    r.dials["a"] = N(rid="a", conn=FakeConn(False), closed=False)
    assert not r.relayed("a"), "one of the two ways is direct"


def test_the_window_says_when_it_is_a_relay():
    from syncpad.remotewin import stats_line
    assert stats_line("internet", 20, 120, relay=True).startswith("Internet (relay)")
    assert stats_line("internet", 30, 40).startswith("Internet \u00b7")


class Line:
    """A relay connection whose queue shows in its round trip."""

    def __init__(self, bps):
        self.bps, self.now, self.free, self.relay = bps, 0.0, 0.0, True

    def paths(self):
        from types import SimpleNamespace as N
        return [N(is_selected=True, is_relay=self.relay, rtt_ms=int(100 + 1000 * max(0, self.free - self.now)))]


@pytest.mark.parametrize("bps", [400_000, 3_000_000])
def test_a_file_keeps_the_relay_free_for_the_pointer(bps):
    line = Line(bps)
    p, moved, worst = remote.Pace(line, clock=lambda: line.now), 0, 0.0
    while line.now < 60:
        wait = p.due(p.PIECE)
        line.free = max(line.free, line.now) + p.PIECE * 8 / bps
        line.now += max(wait, .001)
        moved += p.PIECE * 8
        worst = max(worst, line.free - line.now)
    assert worst < .5 and moved / 60 > bps * .5, (worst, moved / 60)


def test_a_file_on_a_direct_path_is_not_held_back():
    line, got = Line(1e6), []
    line.relay = False

    class Stream:
        async def write_all(self, d):
            got.append(len(d))
    asyncio.run(remote.Pace(line).send(Stream(), bytes(60_000)))
    assert got == [60_000]
