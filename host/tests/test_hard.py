"""Hard use: everything at once, lines that drop at any moment, permissions that change meanwhile, and nonsense from paired devices."""
import hashlib
import json
import os
import random
import threading
import time

import pytest
from test_link import FakeInj, laptop, pair, ready, two, wait  # noqa: F401
from test_phones import One, first, nothing_left, srv, until  # noqa: F401

from syncpad import wire
from syncpad.link import Link

assert Link and FakeInj


# ---------------------------------------------------------------- laptop to laptop
def quiet(inj):
    return not inj.keys and not inj.buttons


def test_a_link_that_drops_all_the_time_leaves_nothing_held(two):  # noqa: F811
    a, b, ia, ib = two
    c = ready(a, b)
    ib.cursor = lambda: (960, 540)
    r, crossed, how = random.Random(int(os.environ.get("SEED", 11))), 0, None
    end = time.time() + 12
    while time.time() < end:
        if not wait(lambda: c.connected and b.link.target.sessions, 6):
            pytest.fail(f"it did not come back: {how} {c.connected} {c.state} {len(b.link.target.sessions)}")
        c.enter(wire.EDGE_LEFT, r.random())
        if wait(lambda: b.link.target.active is not None, 0.5):
            crossed += 1
            for _ in range(r.randint(1, 25)):
                c.key(r.choice([0x1D, 0x1E, 0x2A, 0x11D]), r.random() < .7)
                c.button(r.randint(0, 2), r.random() < .7)
                c.move(r.randint(-900, 900), r.randint(-900, 900))
        how = r.randint(0, 3)
        if how == 0:
            c.leave()
        elif how == 1:
            c.ch.close()
        elif how == 2:
            for s in list(b.link.target.sessions.values() if isinstance(b.link.target.sessions, dict) else b.link.target.sessions):
                getattr(s, "ch", s).close()
        else:
            c.leave()
            c.ch.close()
        if how in (1, 2):                       # the keys are still down there, so it goes on once the line is back; until the pointer goes home
            time.sleep(r.random() * .5)
            c.leave()
        assert wait(lambda: quiet(ib), 2), (how, ib.keys, ib.buttons, ib.log[-8:], b.link.target.active, c.entered, c.epoch, c.connected)
        assert wait(lambda: b.link.target.active is None, 2), (how, ib.log[-8:], c.entered, c.epoch, c.connected)
    assert crossed > 5, crossed
    # The line may break in the very moment the pointer goes over: then the person pushes again, and it has to work.
    assert wait(lambda: c.enter(wire.EDGE_LEFT, 0.5) and wait(lambda: b.link.target.active is not None, 1), 8), (c.entered, c.connected, c.state)
    c.key(0x1E, True)
    assert wait(lambda: ib.keys == {0x1E})


def test_taking_control_away_from_a_laptop_in_the_middle(two):  # noqa: F811
    a, b, ia, ib = two
    c = ready(a, b)
    ib.cursor = lambda: (960, 540)
    peer = a.config.host_id
    for _ in range(12):
        b.link.set_permissions(peer, control=True)
        assert wait(lambda: c.connected)
        time.sleep(0.02)
        c.leave()
        c.enter(wire.EDGE_LEFT, 0.5)
        assert wait(lambda: b.link.target.active is not None), "allowed, but not let in"
        c.key(0x1E, True)
        c.button(0, True)
        b.link.set_permissions(peer, control=False)
        assert wait(lambda: quiet(ib) and b.link.target.active is None, 2)
        n = len(ib.log)
        c.enter(wire.EDGE_LEFT, 0.5)
        c.key(0x2A, True)
        c.move(9999, 9999)
        time.sleep(0.05)
        assert quiet(ib) and all(e[0] == "release" for e in ib.log[n:])


def test_noise_from_a_paired_laptop(two):  # noqa: F811
    a, b, ia, ib = two
    c = ready(a, b, control=False)
    r = random.Random(5)
    junk = [None, True, -1, 1e300, "", "x" * 2000, [], {}, [[[]]], {"a": []}, 2 ** 70, "\ud83d"]
    for i in range(1500):
        if not c.connected and not wait(lambda: c.connected, 8):
            pytest.fail("the laptop did not take the link back")
        try:
            if i % 3:
                c.ch.send(json.dumps({"t": r.choice(["enter", "leave", "ping", "clip", "files", "file", "perms", "power", "view", "offer", "lock", "drag", "", None, 7]),
                                      **{k: r.choice(junk) for k in r.sample(["id", "s", "v", "side", "pos", "epoch", "name", "size", "list", "a", "why"], r.randint(0, 5))}}).encode())
            else:
                c.ch.send(bytes([r.randint(0, 255)]) + r.randbytes(r.randint(0, 60)))
        except OSError:
            pass
    assert quiet(ib) and not [e for e in ib.log if e[0] != "release"] and b.config.host_perms(a.config.host_id)["control"] is False
    assert wait(lambda: c.connected and b.link.target.sessions, 8)
    b.link.set_permissions(a.config.host_id, control=True)

    def works():
        c.enter(wire.EDGE_LEFT, 0.5)
        return wait(lambda: b.link.target.active is not None, 1)
    assert wait(works, 8)


# ---------------------------------------------------------------- phone to phone
def test_six_files_between_three_phones_over_bad_lines(srv):  # noqa: F811
    names = ["One", "Two", "Three"]
    ps = {n: One(srv, n) for n in names}
    until(lambda: all(len(p.others) == 2 for p in ps.values()))
    jobs = [(x, y) for x in names for y in names if x != y]
    blobs = {j: os.urandom(random.Random(str(j)).randint(200_000, 3_000_000)) for j in jobs}
    got, errors, why = {}, [], []

    def run(j):
        r, (x, y) = random.Random(str(j) + "x"), j
        name, blob = f"{x}-{y}.bin", blobs[j]
        try:
            ps[x].announce(y, (name, len(blob)), key=name)
            item = until(lambda: next((i for i in ps[y].items.values() if i["name"] == name), None), 15)
            ps[y].answer(item)

            def send():
                at, stop = 0, time.time() + 40
                while time.time() < stop:                               # drops a few times, and goes on where the laptop is
                    at = min(len(blob), at + r.randint(100_000, 1_200_000))
                    try:
                        f = ps[x].file()
                        f.sock.settimeout(20)
                        said = ps[x].put(f, item["id"], blob, upto=None if at >= len(blob) else at)
                        f.close()
                        if at >= len(blob) and said["t"] == "done":
                            return
                    except (OSError, wire.WireError) as e:              # like the app: again
                        why.append((j, "put", repr(e)[:80]))
                    time.sleep(0.02)
            sid = until(lambda: next((i for i in ps[x].items.values() if i["name"] == name), None), 15)
            item = {**item, "id": sid["id"]}
            t = threading.Thread(target=send)
            t.start()
            mine = item
            have, end = b"", time.time() + 40
            while len(have) < len(blob) and time.time() < end:
                try:
                    h = ps[y].get(mine["id"], have, stop=len(have) + r.randint(50_000, 900_000), saved=True)
                    if isinstance(h, (bytes, bytearray)) and len(h) >= len(have):
                        have = bytes(h)
                    else:
                        time.sleep(0.05)
                except (OSError, wire.WireError) as e:
                    why.append((j, "get", repr(e)[:80]))
                    time.sleep(0.05)
            got[j] = hashlib.sha256(have).digest() == hashlib.sha256(blob).digest()
            t.join(20)
        except BaseException as e:
            errors.append((j, repr(e)))
    ts = [threading.Thread(target=run, args=(j,)) for j in jobs]
    [t.start() for t in ts]
    [t.join(70) for t in ts]
    assert not errors, errors
    assert got == dict.fromkeys(jobs, True), why[-20:]


def test_a_phone_without_rights_can_still_send_to_another_phone(srv):  # noqa: F811
    """Phone to phone is not about this laptop. What a phone may do here does not change it, and it opens nothing here."""
    a, b = One(srv, "A phone", can=1), One(srv, "B phone", can=1)
    until(lambda: a.others and b.others)
    for p in (a, b):
        for k in ("control", "view", "files", "clip"):
            assert srv.rights.set(p.id, k, "no")
    blob = os.urandom(400_000)
    a.announce("B phone", ("x.bin", len(blob)))
    b.answer(first(b))
    sid = first(a)["id"]
    f = a.file()
    assert a.put(f, sid, blob)["t"] != "err"
    until(lambda: first(b)["state"] not in ("asking",))
    assert b.get(first(b)["id"]) == blob
    nothing_left(srv)
    assert srv.inp.log == []


# ---------------------------------------------------------------- all of it on one laptop
def test_phones_and_a_laptop_at_the_same_time(two, tmp_path):  # noqa: F811
    """B is driven by laptop A and by a phone, sends files to the phone and refuses a second phone, all at once."""
    a, b, ia, ib = two
    b.config.settings["save_dir"] = str(tmp_path / "in")
    c = ready(a, b)
    ib.cursor = lambda: (960, 540)
    ib.pos = [10 ** 6, 10 ** 6]
    good, bad = One(b, "Good", can=1), One(b, "Bad", can=1)
    b.rights.set(bad.id, "control", "no")
    b.rights.set(bad.id, "files", "no")
    c.enter(wire.EDGE_LEFT, 0.5)
    assert wait(lambda: b.link.target.active is not None)
    stop, want = time.time() + 6, [0, 0]
    errors = []

    def lap():
        r = random.Random(1)
        while time.time() < stop:
            d = r.randint(-300, 300)
            c.move(d, d)
            want[0] += d
            time.sleep(0.002)

    def typing(p, s):
        n = 0
        while time.time() < stop:
            p.ctl.send(t="text", s=s)
            p.ctl.ch.send(p.ctl.state(dx=1))
            n += 1
            time.sleep(0.004)
        want.append((s, n))

    def files():
        try:
            i = 0
            while time.time() < stop:
                blob = os.urandom(700_000)
                f = good.file()
                f.send(t="put", name=f"f{i}.bin", size=len(blob))
                assert f.recv()["t"] == "go"
                for k in range(0, len(blob), 60000):
                    f.ch.send(bytes([wire.M_DATA]) + blob[k:k + 60000])
                r = f.recv()
                assert r["t"] in ("saved", "done"), r
                f.close()
                assert (tmp_path / "in" / f"f{i}.bin").read_bytes() == blob
                i += 1
        except BaseException as e:
            errors.append(repr(e))
    ts = [threading.Thread(target=f, args=x) for f, x in ((lap, ()), (typing, (good, "g")), (typing, (bad, "b")), (files, ()))]
    [t.start() for t in ts]
    [t.join(30) for t in ts]
    assert not errors, errors
    sent = dict(want[2:])
    good.ctl.send(t="text", s="end")
    assert wait(lambda: ("text", "end") in b.inp.log)
    assert b.inp.log.count(("text", "g")) == sent["g"] > 300 and ("text", "b") not in b.inp.log and sent["b"] > 300
    assert wait(lambda: ib.moved[0] == want[0] >> 8), (ib.moved, want[0] >> 8)
    assert sum(e[1] for e in b.inp.log if e[0] == "move") == sent["g"]


@pytest.mark.parametrize("flag,state", [(wire.ST_DENIED, "connected"), (wire.ST_LOCKED, "locked")])
def test_a_no_that_arrives_while_control_starts(two, flag, state):  # noqa: F811
    """The answer overtakes the news that control began: the no stays, and nobody is shown in control."""
    from syncpad.link import L_STATE, L_STATE_S
    a, b, ia, ib = two
    c = ready(a, b)
    told = c._set

    def late(s):
        if s == "controlling":
            c._set = told
            c._message(L_STATE_S.pack(L_STATE, c.epoch, flag))
        told(s)
    c._set = late
    c.enter(wire.EDGE_LEFT, 0.5)
    assert not c.entered and c.state == state and c.flags & flag


# ---------------------------------------------------------------- Windows holding on to files
def held(path, seconds):
    """Somebody else, such as a virus scanner, has the file open for a while."""
    f = open(path, "rb")
    threading.Timer(seconds, f.close).start()


def test_a_scanner_holding_a_file_costs_only_a_moment(tmp_path):
    from syncpad.config import Config
    from syncpad.server import Server
    part = tmp_path / "x.part"
    part.write_bytes(b"hello")
    (tmp_path / "x.txt").write_bytes(b"older")
    held(part, 0.6)
    assert Server._place(part, tmp_path, "x.txt").name == "x (1).txt" and not part.exists()
    c = Config(tmp_path / "cfg")
    c.new_pairing()
    c.confirm(c.pair_id, c.pair_key, "Phone")
    held(c.path, 0.5)
    c.settings["theme"] = "dark"
    c.save()
    d = Config(tmp_path / "cfg")
    assert d.settings["theme"] == "dark" and len(d.devices) == 1


# ---------------------------------------------------------------- found by trying to break it before 0.16.0
def test_every_silence_lets_go_not_only_the_first(two):  # noqa: F811
    a, b, ia, ib = two
    c = ready(a, b)
    ib.cursor = lambda: (960, 540)
    c.enter(wire.EDGE_LEFT, 0.5)
    assert wait(lambda: b.link.target.active is not None)
    send = c._sendto
    for sc in (0x1E, 0x1F, 0x20):                           # somebody who only types: the pointer never moves
        c._sendto = send
        time.sleep(0.15)
        c.key(sc, True)
        assert wait(lambda: sc in ib.keys)
        c._sendto = lambda pkt, addr: None
        assert wait(lambda: not ib.keys, 1.0), sc


def test_control_ends_also_when_that_cannot_be_saved(two, monkeypatch):  # noqa: F811
    a, b, ia, ib = two
    c = ready(a, b)
    c.enter(wire.EDGE_LEFT, 0.5)
    assert wait(lambda: b.link.target.active is not None)
    c.key(0x1E, True)
    assert wait(lambda: ib.keys)

    def full():
        raise OSError("full")
    monkeypatch.setattr(b.config, "save", full)
    with pytest.raises(OSError):
        b.link.set_permissions(a.config.host_id, control=False)
    assert quiet(ib) and b.link.target.active is None and wait(lambda: not c.entered, 2)


def test_an_odd_number_does_not_end_the_link(two):  # noqa: F811
    a, b, ia, ib = two
    c = ready(a, b)
    s = next(iter(b.link.target.sessions.values()))
    from syncpad.link import L_LAYOUT
    for _ in range(3):
        s.send(bytes([L_LAYOUT]) + b'{"edges":[[1e999,1e999,1,2]],"monitors":1e999,"power":[1e999]}')
        s.send(bytes([L_LAYOUT]) + b'{"v":' + b"9" * 6000 + b"}")
    back = []
    c.on_return = lambda d, side, pos, mon=None: back.append(side)
    c.enter(wire.EDGE_LEFT, 0.5)
    assert wait(lambda: b.link.target.active is not None)
    b.link.target.panic()
    assert wait(lambda: not c.entered, 2)                    # it still hears what comes from there


def test_both_going_over_at_once_leaves_nobody_driving_both_ways(two):  # noqa: F811
    a, b, ia, ib = two
    c = ready(a, b)
    a.config.set_host_perms(b.config.host_id, control=True)
    b.link.connect(a.config.host_id)
    assert wait(lambda: b.link.controllers.get(a.config.host_id) is not None and b.link.controllers[a.config.host_id].connected, 6)
    d = b.link.controllers[a.config.host_id]
    for _ in range(8):
        d.leave()
        c.leave()
        assert wait(lambda: a.link.target.active is None and b.link.target.active is None)
        ts = [threading.Thread(target=x.enter, args=(wire.EDGE_LEFT, 0.5)) for x in (c, d)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        assert wait(lambda: not (c.entered and d.entered), 2)
        time.sleep(0.05)
        assert not (a.link.target.active and b.link.target.active)


def test_a_long_text_arrives_whole_or_not_at_all():
    from types import SimpleNamespace

    from syncpad.linkclip import LinkClip
    import io
    text, end = b"x" * 5000, {}
    c = LinkClip.__new__(LinkClip)
    for got, digest, want in ((text, hashlib.sha256(text).hexdigest(), True), (text[:4000], hashlib.sha256(text).hexdigest(), False), (text[:4000], None, True)):
        b = SimpleNamespace(buf=io.BytesIO(got), ok=None, ev=threading.Event())
        c._blobs = {("p", "id", "text"): b}
        c._blob_end("p", "id", "text", True, digest)
        assert b.ok is want and b.ev.is_set(), end
