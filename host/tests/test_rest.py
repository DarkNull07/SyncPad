"""A phone on which SyncPad is closed: it sleeps, so its silence is no reason to drop it, and it is called when it is missing."""
import json
import socket
import time

import pytest
from client import Phone

from syncpad import server as srv
from syncpad import wire
from syncpad.config import Config
from syncpad.winput import DryInput


def wait(ok, s=5.0):
    end = time.time() + s
    while not ok():
        assert time.time() < end, "timed out"
        time.sleep(0.02)


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setattr(srv, "IDLE_LIMIT", 0.4)
    monkeypatch.setattr(srv, "REST_TICK", 0.1)
    monkeypatch.setattr(srv, "REST_ASK", 0.5)
    monkeypatch.setattr(srv, "REST_GONE", 1.0)
    monkeypatch.setattr(srv, "KNOCK", 0.3)


@pytest.fixture
def host(tmp_path, quick):
    s = srv.Server(Config(tmp_path / "c.json"), DryInput(), port=0, discovery_port=0, bind="127.0.0.1", clipboard=False).start()
    yield s
    s.stop()


def rest(p, on=True):
    p.send(t="rest", v=on)
    while (m := p.recv())["t"] != "rest":
        pass
    assert m["v"] is on


def test_silence_ends_a_phone_that_is_awake_but_not_one_that_rests(host):
    p = Phone(host.config.pair_link(), host.port)
    assert p.welcome["rest"] == 1
    rest(p)
    p.sock.settimeout(3)
    for _ in range(3):                      # asked now and then, and an answer is enough
        assert p.recv() == {"t": "still"}
        p.send(t="still")
    assert len(host.all_sessions()) == 1
    rest(p, False)
    wait(lambda: not host.all_sessions(), 3)


def test_a_resting_phone_that_is_gone_is_noticed(host):
    p = Phone(host.config.pair_link(), host.port)
    rest(p)
    wait(lambda: not host.all_sessions(), 4)


def test_other_things_going_on_do_not_shorten_its_time(host):
    p = Phone(host.config.pair_link(), host.port)
    rest(p)
    p.sock.settimeout(3)
    assert p.recv() == {"t": "still"}
    end = time.time() + 0.6
    while time.time() < end:
        host._rest.set()
        time.sleep(0.005)
    assert len(host.all_sessions()) == 1


def test_held_keys_are_let_go_when_it_rests(host):
    p = Phone(host.config.pair_link(), host.port)
    p.send(t="key", k="shift", d=1)
    p.sync()
    s = host.all_sessions()[0]
    assert s.keys
    rest(p)
    assert not s.keys


def test_a_missing_phone_is_called_until_it_is_here(host, monkeypatch, tmp_path):
    ear = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    ear.bind(("127.0.0.1", 0))
    ear.settimeout(3)
    host.knock_port = ear.getsockname()[1]
    p = Phone(host.config.pair_link(), host.port)
    p.send(t="opt", stay=True)
    p.sync()
    assert "ip" not in host.config.devices[p.id]            # a cable or the internet has no address to call
    host.config.resting(p.id, "127.0.0.1")
    assert Config(tmp_path / "c.json").devices[p.id]["ip"] == "127.0.0.1"
    p.close()
    data = ear.recv(600)
    assert data.startswith(b"SPD!") and json.loads(data[4:])["h"] == host.config.host_id.hex()
    q = Phone(f"x://y?d={p.id.hex()}&k={p.key.hex()}", host.port)
    rest(q)
    ear.settimeout(0.05)
    try:
        while True:                                          # what was sent before it came
            ear.recv(600)
    except OSError:
        pass
    ear.settimeout(0.4)
    with pytest.raises(OSError):
        ear.recv(600)
    q.send(t="opt", stay=False)                              # switched off on the phone: never again
    q.sync()
    q.close()
    ear.settimeout(0.9)
    with pytest.raises(OSError):
        ear.recv(600)
    ear.close()


def test_a_resting_phone_is_not_woken_for_what_it_cannot_show(host):
    role = {"peer": "", "role": "idle"}
    host.link_role = lambda: dict(role)
    p, q = (Phone(host.config.pair_link(), host.port) for _ in range(2))
    rest(p)
    wait(lambda: any(s.quiet for s in host.all_sessions()))
    role["peer"] = "Other laptop"
    host._link_changed()
    q.sock.settimeout(3)
    assert q.recv() == {"t": "linkstate", "peer": "Other laptop", "role": "idle"}
    p.sock.settimeout(3)
    assert p.recv() == {"t": "still"}                       # nothing came before the usual question
    rest(p, False)
    assert p.recv() == {"t": "linkstate", "peer": "Other laptop", "role": "idle"}
    assert host._came.is_set()                              # and the lock is looked at again


def test_the_lock_is_not_watched_for_a_resting_phone(host):
    asked = []
    host.agent, host._helper_there = object(), lambda: True
    host.session_locked = lambda: asked.append(1) or len(asked) > 1
    p = Phone(host.config.pair_link(), host.port)
    rest(p)
    host.watch_lock()
    time.sleep(1.3)
    assert not asked
    rest(p, False)
    p.sock.settimeout(4)
    keep = time.time() + 4
    while time.time() < keep:                               # pings, as SyncPad sends them while it is open
        p.send(t="ping", ts=1)
        if (m := p.recv())["t"] == "locked":
            assert m["v"] is True
            break
        time.sleep(0.1)
    else:
        raise AssertionError("not told")
