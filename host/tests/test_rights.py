"""What each phone may do on this laptop, and that there is no way round it."""
import json
import os
import random
import socket
import struct
import threading
import time

import pytest
from client import Phone
from conftest import REAL_NEW
from test_files import Fs
from test_host import moved, phone, srv  # noqa: F401

from syncpad import asking, rights, wire
from syncpad.config import Config
from syncpad.server import Server
from syncpad.winput import DryInput

ORDERS = [dict(t="key", k="a"), dict(t="key", k="a", d=1), dict(t="combo", keys=["win", "r"]), dict(t="text", s="hello"), dict(t="abs", x=9, y=9),
          dict(t="zoom", d=120), dict(t="pad", b=1, lx=1), dict(t="open", v="calc"), dict(t="sys", a="lock"), dict(t="unlock", s="1234"), dict(t="record")]


def until(ok, s=5.0):
    end = time.time() + s
    while not ok():
        assert time.time() < end, "waited too long"
        time.sleep(0.01)


@pytest.fixture
def strict(srv, monkeypatch):  # noqa: F811
    """The real first values, and somebody who is asked. srv.asked: what; answers come from the test."""
    monkeypatch.setitem(rights.NEW, "control", "ask")
    for k, v in REAL_NEW.items():
        monkeypatch.setitem(rights.NEW, k, v)
    srv.asked = []
    srv.rights.on_ask = lambda d, name, keys: srv.asked.append((d, keys))
    srv.rights.locked = lambda: False
    return srv


def attack(p):
    """Everything that would move something on the laptop, over each way there is."""
    for m in ORDERS:
        p.send(**m)
    p.ch.send(p.state(dx=50, dy=50))
    p.ch.send(p.state(dx=5, kind=wire.M_BUTTON) + bytes([0, 1]))
    for _ in range(5):
        p.us.sendto(p.udp.seal(p.state(dx=9, sy=120)), p.uaddr)
    time.sleep(0.15)
    p.ch.send(p.state(dx=1) + b"")
    p.sync()


def again(srv, p, **k):  # noqa: F811
    return Phone("", srv.port, key=p.key, device=p.id, **k)


# ---------------------------------------------------------------- who is asked, and what a phone has before that
def test_a_new_phone_can_do_nothing_yet(strict):
    p = phone(strict, can=1)
    assert p.welcome["can"] == {"control": "ask", "view": "ask", "files": "ask", "clip": "yes", "now": []}
    attack(p)
    assert strict.inp.log == []
    assert strict.asked == [(p.id, ("control", "view", "files"))]            # once, not for each message
    s = again(strict, p, kind=wire.KIND_SCREEN, can=1)
    assert s.welcome == {"t": "refused", "why": "ask"}
    with pytest.raises((wire.WireError, OSError)):
        s.send(t="next", w=800, q=50)
        s.ch.recv()
        s.ch.recv()


def test_phones_from_before_keep_everything(tmp_path):
    c = Config(tmp_path)
    c.new_pairing()
    did, key = c.pair_id, c.pair_key
    c.confirm(did, key, "Old")
    raw = json.loads(c.path.read_text())
    del raw["devices"][did.hex()]["can"]
    c.path.write_text(json.dumps(raw))
    s = Server(Config(tmp_path), DryInput(), port=0, discovery_port=0, bind="127.0.0.1", clipboard=False).start()
    try:
        p = Phone("", s.port, key=key, device=did)
        p.send(t="text", s="x")
        p.sync()
        assert ("text", "x") in s.inp.log and p.welcome["can"]["control"] == "yes"
        assert s.rights.set(did, "control", "no") and Config(tmp_path).devices[did]["can"] == {**rights.OLD, "control": "no"}
    finally:
        s.stop()


def test_always_now_and_no(strict):
    p = phone(strict, can=1)
    d, keys = strict.asked.pop()
    assert strict.rights.answer(d, keys, "now") and not strict.rights.answer(d, keys, "always")      # only the first counts
    p.sync()
    p.send(t="text", s="now")
    p.sync()
    assert strict.inp.log == [("text", "now")] and strict.config.devices[d]["can"]["control"] == "ask"
    p.close()
    until(lambda: not strict.all_sessions())
    p = again(strict, p, can=1)                                                         # a short break is no end
    assert p.welcome["can"]["now"] == ["control", "view", "files"]
    p.close()
    until(lambda: d in strict.rights.left and not strict.all_sessions())
    strict.rights.left[d] -= rights.AWAY + 1
    p = again(strict, p, can=1)
    assert p.welcome["can"]["now"] == []
    p.send(t="text", s="later")
    p.sync()
    assert strict.inp.log == [("text", "now")] and strict.asked == [(d, ("control",))]
    strict.rights.answer(d, ("control",), "no")
    for _ in range(20):
        p.send(t="text", s="later")
    p.sync()
    assert strict.asked == [(d, ("control",))]                                            # not nagged after a no
    p.send(t="can", ask="control")
    p.sync()
    assert len(strict.asked) == 1                                                         # not at once either
    strict.rights.asked[d, "control"] -= rights.AGAIN + 1
    p.send(t="can", ask="control")
    p.sync()
    assert len(strict.asked) == 2
    strict.rights.answer(d, ("control",), "always")
    p.send(t="text", s="yes")
    p.sync()
    assert strict.inp.log[-1] == ("text", "yes") and strict.config.devices[d]["can"]["control"] == "yes"


def test_an_answer_does_not_undo_what_was_set_meanwhile(strict):
    p = phone(strict)
    d, keys = strict.asked.pop()
    strict.rights.set(d, "control", "no")
    assert strict.rights.stands(d, keys)
    strict.rights.answer(d, keys, "always")
    assert strict.rights.of(d) == {"control": "no", "view": "yes", "files": "yes", "clip": "yes"}
    p.close()


def test_a_phone_cannot_answer_or_ask_for_more(strict):
    p = phone(strict, can=1)
    for m in (dict(ask="everything"), dict(ask=["control"]), dict(control="yes"), dict(how="always"), dict(ask=None), dict(ask={"a": 1}), dict(set="control", v="yes")):
        p.send(t="can", **m)
    p.sync()
    assert strict.rights.of(p.id) == REAL_NEW and len(strict.asked) == 1 and strict.inp.log == []


def test_nobody_is_asked_behind_the_lock_screen(strict):
    strict.rights.locked = lambda: True
    p = phone(strict)
    p.send(t="text", s="x")
    p.sync()
    assert strict.asked == [] and strict.inp.log == []
    strict.rights.locked = lambda: False
    p.send(t="text", s="x")
    p.sync()
    assert len(strict.asked) == 1


def test_what_the_phone_is_told_is_true(strict):
    """It says "answer on the laptop" only while there is something to answer."""
    p = phone(strict, can=1)

    def ask():
        p.send(t="can", ask="view")
        p.send(t="ping", ts=1)
        said = []
        while (m := p.recv())["t"] != "pong":
            if m["t"] == "notice":
                said.append(m["s"])
        return said
    assert "Answer the question" in ask()[0]                  # the one from pairing is still open
    d, keys = strict.asked.pop()
    strict.rights.answer(d, keys, "no")
    assert "may not do that yet" in ask()[0] and not strict.asked
    strict.rights.asked.clear()
    strict.rights.locked = lambda: True
    assert "Unlock the laptop" in ask()[0] and not strict.asked
    strict.rights.locked = lambda: False
    assert ask() == [] and strict.asked == [(d, ("view",))]


def test_resting_hands_ask_nobody(strict):
    p = phone(strict)
    strict.asked.clear()
    strict.rights.open.clear()
    p.send(t="key", k="a", d=0)
    p.send(t="pad", b=0, lx=0.01)
    p.send(t="clip", s="x")
    p.ch.send(p.state())
    p.ch.send(p.state(kind=wire.M_BUTTON) + bytes([0, 0]))
    p.sync()
    assert strict.asked == []


def test_older_apps_are_told_in_words_and_not_all_the_time(srv):  # noqa: F811
    p = phone(srv)
    srv.rights.set(p.id, "control", "no")
    said = []
    for _ in range(50):
        p.send(t="text", s="x")
    p.send(t="ping", ts=1)
    while (m := p.recv())["t"] != "pong":
        said.append(m)
    assert [m["t"] for m in said] == ["notice"] and "not allowed" in said[0]["s"]


# ---------------------------------------------------------------- taking it away
def test_no_means_no_over_every_way(srv):  # noqa: F811
    a, b = phone(srv, model="A"), phone(srv, model="B")
    srv.rights.set(b.id, "control", "no")
    attack(b)
    assert srv.inp.log == []
    a.send(t="text", s="mine")
    a.sync()
    assert srv.inp.log == [("text", "mine")]                                              # the other phone does not notice


def test_what_is_held_is_let_go_at_once(srv):  # noqa: F811
    p = phone(srv, can=1)
    p.send(t="key", k="shift", d=1)
    p.send(t="pad", b=1, lx=1)
    p.ch.send(p.state(kind=wire.M_BUTTON) + bytes([0, 1]))
    p.sync()
    srv.rights.set(p.id, "control", "no")
    held = {}
    for e in srv.inp.log:
        if e[0] in ("key", "button"):
            held[e[:2]] = e[2]
    assert held and not any(held.values())
    n = len(srv.inp.log)
    p.send(t="key", k="shift", d=0)
    attack(p)
    assert len(srv.inp.log) == n
    srv.rights.set(p.id, "control", "yes")
    p.ch.send(p.state(dx=3))
    p.sync()
    time.sleep(0.1)
    assert moved(srv) == (3, 0)                                   # what it did in between is not made up for


def test_the_screen_goes_dark_at_once(srv):  # noqa: F811
    p = phone(srv, can=1)
    s = again(srv, p, kind=wire.KIND_SCREEN)
    assert s.welcome["t"] == "welcome"
    s.sock.settimeout(12)
    s.send(t="next", w=800, q=50)
    assert s.ch.recv()[0] == wire.M_FRAME
    srv.rights.set(p.id, "view", "no")
    with pytest.raises((wire.WireError, OSError)):
        while True:
            s.send(t="next", w=800, q=50)
            s.ch.recv()
    until(lambda: not srv.viewers and not srv.rights.channels)
    t = time.time()
    assert again(srv, p, kind=wire.KIND_SCREEN, can=1).welcome == {"t": "refused", "why": "no"} and time.time() - t < 1
    p.send(t="ping", ts=2)                                        # the connection itself stays


def test_files_stop_in_the_middle(srv, tmp_path):  # noqa: F811
    big = tmp_path / "big.bin"
    big.write_bytes(os.urandom(1 << 20) * 60)
    link = srv.config.pair_link()
    fs = Fs(srv, link)
    fs.p.ch.max_recv = 1 << 24
    assert json.loads(fs.raw("get", path=str(big)))["t"] == "go"
    did = next(iter(srv.config.devices))
    srv.rights.set(did, "files", "no")
    got = 0
    with pytest.raises((wire.WireError, OSError)):
        while True:
            got += len(fs.p.ch.recv())
    assert got < big.stat().st_size


def test_every_file_request_is_checked(srv, tmp_path):  # noqa: F811
    (tmp_path / "a.txt").write_text("secret")
    fs = Fs(srv, srv.config.pair_link())
    did = next(iter(srv.config.devices))
    srv.rights.set(did, "files", "no")
    fs = Phone("", srv.port, key=srv.config.devices[did]["key"], device=did, kind=wire.KIND_FILE)
    a = str(tmp_path / "a.txt")
    for op, more in (("roots", {}), ("list", dict(path=str(tmp_path))), ("search", dict(path=str(tmp_path), q="a")), ("thumb", dict(path=a)), ("text", dict(path=a)),
                     ("open", dict(path=a)), ("reveal", dict(path=a)), ("mkdir", dict(path=str(tmp_path), name="x")), ("rename", dict(path=a, name="b")), ("trash", dict(path=a)),
                     ("get", dict(path=a)), ("put", dict(path=str(tmp_path), name="n", size=1)), (None, {}), ("ROOTS", {}), ([], {})):
        fs.send(t="fs", op=op, **more)
        r = fs.recv()
        assert r["t"] == "err" and "secret" not in str(r), op
    assert sorted(x.name for x in tmp_path.iterdir() if x.name not in ("cfg", "in")) == ["a.txt"] and srv.inp.log == []
    srv.rights.set(did, "files", "yes")
    srv.rights.set(did, "control", "no")
    fs.send(t="fs", op="text", path=a)
    assert fs.recv()["s"] == "secret"
    fs.send(t="fs", op="open", path=a)                                                     # looking is not starting things
    assert "open things" in fs.recv()["s"] and srv.inp.log == []


def test_the_clipboard_stays_here(srv, monkeypatch):  # noqa: F811
    monkeypatch.setattr(srv, "get_clip", lambda: ("secret", False))
    put = []
    monkeypatch.setattr(srv, "put_clip", lambda *a: put.append(a))
    srv.config.settings["clipsync"] = True
    a, b = phone(srv, model="A", hist=1), phone(srv, model="B", hist=1)
    srv.rights.set(b.id, "clip", "no")
    srv._clip_changed("copied here")
    for p in (a, b):
        p.send(t="clipget")
        p.send(t="hist", op="list")
        p.send(t="clip", s="from " + p.id.hex())
        p.send(t="ping", ts=5)
        got = []
        while (m := p.recv())["t"] != "pong":
            got.append(m)
        assert ("copied here" in str(got) and "secret" in str(got)) == (p is a)
        assert b is not p or not any(m["t"] in ("clip", "hist") for m in got)
    assert [x[0] for x in put] == ["from " + a.id.hex()]


def test_switching_while_three_phones_hammer(srv):  # noqa: F811
    """Whatever the timing: after the last no, nothing is held and nothing comes any more."""
    phones = [phone(srv, model=f"P{i}", can=1) for i in range(3)]
    stop = threading.Event()

    def hammer(p):
        r = random.Random(p.id)
        while not stop.is_set():
            k = r.choice("abcdef")
            p.send(t="key", k=k, d=r.randint(0, 1))
            p.ch.send(p.state(dx=1, kind=wire.M_BUTTON) + bytes([r.randint(0, 2), r.randint(0, 1)]))
            p.send(t="pad", b=r.randint(0, 7), lx=r.random())
            p.us.sendto(p.udp.seal(p.state(dx=1)), p.uaddr)

    def read(p):
        try:
            while True:
                p.ch.recv()
        except (OSError, wire.WireError):
            pass
    ts = [threading.Thread(target=f, args=(p,), daemon=True) for p in phones for f in (hammer, read)]
    [t.start() for t in ts]
    end = time.time() + 6
    r = random.Random(1)
    while time.time() < end:
        srv.rights.set(r.choice(phones).id, "control", r.choice(["yes", "no", "ask"]))
        time.sleep(0.002)
    for p in phones:
        srv.rights.set(p.id, "control", "no")
    n = len(srv.inp.log)
    held = {}
    for e in list(srv.inp.log):
        if e[0] in ("key", "button"):
            held[e[:2]] = e[2]
    assert n > 200 and not any(held.values()), {k for k, v in held.items() if v}
    time.sleep(0.4)
    assert len(srv.inp.log) == n
    stop.set()
    assert all(not s.buttons and not s.keys and s.pad is None for s in srv.all_sessions()) and len(srv.all_sessions()) == 3


# ---------------------------------------------------------------- who is who
def test_pairing_again_keeps_a_no_and_gives_no_yes(strict):
    uid = "ab" * 16
    p = phone(strict, uid=uid)
    strict.rights.set(p.id, "control", "yes")
    strict.rights.set(p.id, "files", "no")
    q = phone(strict, uid=uid)                                                             # says it is the same phone
    assert p.id not in strict.config.devices
    assert strict.rights.of(q.id) == {**REAL_NEW, "files": "no"}


def test_a_known_phone_cannot_take_over_another(strict):
    """An already paired phone that claims another's id does not get its rights."""
    a, b = phone(strict, uid="aa" * 16, model="A"), phone(strict, uid="bb" * 16, model="B")
    strict.rights.set(a.id, "control", "yes")
    c = again(strict, b, uid="aa" * 16, model="B")
    assert strict.rights.of(b.id)["control"] == "ask"
    attack(c)
    assert strict.inp.log == []


def test_laptops_have_their_own_permissions(srv):  # noqa: F811
    did = os.urandom(8)
    srv.config.add_host(did, os.urandom(32), "LAPTOP", "fp")
    assert not srv.rights.set(did, "control", "yes") and not any(srv.rights.allows(did, k) for k in rights.KEYS)
    assert not srv.rights.allows(os.urandom(8), "control")


def test_odd_settings_count_as_careful(tmp_path):
    c = Config(tmp_path)
    ids = []
    for can in ({}, None, "yes", [], {"control": "YES", "view": True, "files": 1, "clip": "ask"}, {"control": "yes"}):
        c.new_pairing()
        ids.append((c.pair_id, can))
        c.confirm(c.pair_id, c.pair_key, "P")
    raw = json.loads(c.path.read_text())
    for d, can in ids:
        raw["devices"][d.hex()]["can"] = can
    c.path.write_text(json.dumps(raw))
    d = Config(tmp_path).devices
    for i, _ in ids[:5]:
        assert d[i]["can"] == {"control": "ask", "view": "ask", "files": "ask", "clip": "no"}
    assert d[ids[5][0]]["can"]["control"] == "yes"


@pytest.mark.parametrize("rest", [b"", b"\0" * 900, b'{"host_id": "', b'{"host_id": 5}', b"[]", b"null"])
def test_a_damaged_settings_file_loses_no_phone(tmp_path, rest):
    c = Config(tmp_path)
    c.new_pairing()
    did = c.pair_id
    c.confirm(did, c.pair_key, "Phone")
    c.new_pairing()
    gone = c.pair_id
    c.confirm(gone, c.pair_key, "Gone")
    assert c.set_can(did, "control", "no")
    c.forget(gone)
    c.path.write_bytes(rest)
    d = Config(tmp_path)
    assert d.host_id == c.host_id and d.devices[did]["can"]["control"] == "no" and gone not in d.devices


# ---------------------------------------------------------------- hostile and broken phones
def test_noise_from_a_paired_phone_does_nothing(strict):
    r = random.Random(7)
    p = phone(strict, can=1)
    junk = [None, True, -1, 1e308, "", "a" * 3000, [], {}, [[[]]], {"a": {"b": []}}, "\ud83d", "\x00", 2 ** 70, "yes", "control"]
    kinds = [m["t"] for m in ORDERS] + ["can", "clip", "clipget", "hist", "opt", "link", "remote", "health", "note", "p2p", "mirror", "rest", "", None, 5, "welcome", "recordstop"]
    names = ["k", "d", "keys", "s", "x", "y", "m", "b", "lx", "v", "a", "ask", "op", "id", "path", "list", "pointer", "smooth", "clipsync", "stay", "cable", "data"]
    for i in range(3000):
        p.send(t=r.choice(kinds), **{n: r.choice(junk) for n in r.sample(names, r.randint(0, 6))})
        if i % 10 == 0:
            p.ch.send(bytes([r.choice([wire.M_STATE, wire.M_BUTTON, 0x7B, 0xFF])]) + r.randbytes(r.randint(0, 60)))
        if i % 50 == 0:
            p.send(t="rest", v=False)
            p.sync()
    p.sync()
    assert strict.inp.log == [] and strict.rights.of(p.id) == REAL_NEW and len(strict.all_sessions()) == 1


def test_noise_and_half_connections_from_the_network(srv):  # noqa: F811
    p = phone(srv)
    r = random.Random(3)
    slow = []
    for i in range(150):
        s = socket.create_connection(("127.0.0.1", srv.port), 3)
        kind = i % 5
        try:
            if kind == 0:
                s.sendall(r.randbytes(r.randint(1, 400)))
            elif kind == 1:
                s.sendall(wire.MAGIC + bytes([r.randint(0, 255)]) + r.randbytes(24))
            elif kind == 2:
                s.sendall(wire.MAGIC + bytes([r.choice([1, 2, 3, 4, 5, 6, 7])]) + p.id + r.randbytes(16) + r.randbytes(80))    # a known phone, without its key
            elif kind == 3:
                s.sendall(wire.MAGIC)
                slow.append(s)
                continue
        except OSError:
            pass
        s.close()
    u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    for _ in range(500):
        u.sendto(struct.pack(">I", next(iter(srv.sessions))) + r.randbytes(r.randint(0, 90)), ("127.0.0.1", srv.port))
    [s.close() for s in slow]
    p.send(t="text", s="still here")
    p.sync()
    assert srv.inp.log == [("text", "still here")]
    until(lambda: _reachable(srv, p))


def _reachable(srv, p):  # noqa: F811
    try:
        return again(srv, p).welcome["t"] == "welcome"
    except (OSError, wire.WireError, KeyError):
        return False


def test_reconnecting_like_mad(srv):  # noqa: F811
    """Two phones that keep moving between ways to connect, with keys held: one session each stays, nothing stays held."""
    ps = [phone(srv, model=f"P{i}") for i in range(2)]
    errors = []

    def go(p):
        try:
            for _ in range(60):
                p.send(t="key", k="w", d=1)
                q = again(srv, p)
                q.send(t="text", s="x")
                q.sync()
                p = q
        except Exception as e:
            errors.append(e)
    ts = [threading.Thread(target=go, args=(p,)) for p in ps]
    [t.start() for t in ts]
    [t.join(40) for t in ts]
    assert not errors
    until(lambda: len(srv.all_sessions()) <= 2)
    assert srv.inp.log.count(("text", "x")) == 120
    downs, ups = srv.inp.log.count(("key", "w", True)), srv.inp.log.count(("key", "w", False))
    assert downs == ups


# ---------------------------------------------------------------- the question itself
def test_the_question_names_the_phone_and_only_that():
    assert asking.words("Tab\u202eA\n\x07", ("control",))[0] == "Let TabA use the mouse and keyboard of this laptop?"
    head, text = asking.words("Phone", ("control", "view", "files"))
    assert head == "What may Phone do on this laptop?" and "see the screen and open its files" in text


def test_the_dialog_answers(monkeypatch):
    import ctypes
    monkeypatch.setattr(asking, "AWAY", True)
    u = ctypes.windll.user32
    for button, want in ((asking.ALWAYS, "always"), (asking.NO, "no")):
        name = os.urandom(4).hex()
        got = []
        t = threading.Thread(target=lambda: got.append(asking.ask(name, ("view",))))
        t.start()
        time.sleep(1.1)
        me, found = os.getpid(), []

        @ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_ssize_t)
        def each(h, _):
            pid = ctypes.c_ulong()
            u.GetWindowThreadProcessId(ctypes.c_void_p(h), ctypes.byref(pid))
            b = ctypes.create_unicode_buffer(20)
            u.GetClassNameW(ctypes.c_void_p(h), b, 20)
            if pid.value == me and b.value == "#32770":
                found.append(h)
            return 1
        u.EnumWindows(each, 0)
        assert found
        u.PostMessageW(ctypes.c_void_p(found[0]), asking.CLICK, button, 0)
        t.join(5)
        assert got == [want]


def test_questions_come_one_after_the_other(strict, monkeypatch):
    now, most, done = [0], [0], []

    def ask(name, keys, still):
        now[0] += 1
        most[0] = max(most[0], now[0])
        time.sleep(0.05)
        now[0] -= 1
        done.append(name)
        return "always"
    monkeypatch.setattr(asking, "ask", ask)
    monkeypatch.setattr(asking, "SHOW", True)
    asking.wire(strict.rights)
    ps = [phone(strict, model=f"P{i}") for i in range(4)]
    until(lambda: all(strict.rights.of(p.id)["control"] == "yes" for p in ps))
    assert most[0] == 1 and len(done) == 4


# ---------------------------------------------------------------- found by trying to break it before 0.16.0
def test_just_this_time_ends_while_the_phone_rests_with_syncpad_closed(strict):
    p = phone(strict, can=1)
    d, keys = strict.asked.pop()
    strict.rights.answer(d, keys, "now")
    s = again(strict, p, kind=wire.KIND_SCREEN, can=1)
    assert s.welcome["t"] == "welcome"
    p.send(t="rest", v=True)
    p.sync()
    strict.rights.left[d] -= rights.AWAY + 1
    p.send(t="text", s="hours later")
    p.sync()
    assert strict.inp.log == []
    strict.rights._over(d)                                          # what the timer does
    with pytest.raises((wire.WireError, OSError)):
        s.send(t="next", w=800, q=50)
        while True:
            s.ch.recv()


def test_a_second_recording_does_not_hide_the_first(srv, monkeypatch):  # noqa: F811
    shown, stop, reading = [], threading.Event(), []

    def record():
        reading.append(1)
        stop.wait(5)
        return ["ctrl", "s"]
    monkeypatch.setattr(srv.recorder, "record", record)
    monkeypatch.setattr(srv.recorder, "cancel", stop.set)
    srv.on_record = shown.append
    p = phone(srv, can=1)
    p.send(t="record")
    until(lambda: reading)
    p.send(t="record")
    while (m := p.recv())["t"] != "recorded":
        pass
    assert "already" in m["err"] and shown == [True]
    srv.rights.set(p.id, "control", "no")
    while (m := p.recv())["t"] != "recorded":
        pass
    assert "keys" not in m and shown == [True, False] and len(reading) == 1


def test_what_waited_for_a_forgotten_phone_goes_to_no_other(srv, tmp_path):  # noqa: F811
    a, b = phone(srv, model="A"), phone(srv, model="B")
    (tmp_path / "private.txt").write_text("x")
    srv.offer(str(tmp_path / "private.txt"), device=a.id)
    srv.config.forget(a.id)
    srv.rights.forget(a.id)
    srv.forgotten(a.id)
    b.close()
    until(lambda: all(s.device_id != b.id for s in srv.all_sessions()))
    b = again(srv, b)
    b.send(t="ping", ts=1)
    got = []
    while (m := b.recv())["t"] != "pong":
        got.append(m["t"])
    assert "offer" not in got


def test_a_no_holds_when_the_disk_does_not(srv, monkeypatch):  # noqa: F811
    p = phone(srv, can=1)
    p.send(t="key", k="shift", d=1)
    p.sync()

    def full():
        raise OSError("full")
    monkeypatch.setattr(srv.config, "save", full)
    assert srv.rights.set(p.id, "control", "no") is False               # the page says it was not kept
    assert srv.inp.log[-1] == ("key", "shift", False)
    p.send(t="text", s="x")
    p.sync()
    assert ("text", "x") not in srv.inp.log
