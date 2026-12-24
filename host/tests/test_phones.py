"""Phone to phone: two phones against the real server."""
import hashlib
import os
import threading
import time

import pytest
from client import Phone

from syncpad import phones, wire
from syncpad.config import Config
from syncpad.server import Server
from syncpad.winput import DryInput

DATA = b"\x20"


@pytest.fixture
def srv(tmp_path):
    c = Config(tmp_path / "cfg")
    c.settings["save_dir"] = str(tmp_path / "in")
    s = Server(c, DryInput(), port=0, discovery_port=0, bind="127.0.0.1", clipboard=False)
    s.phones.folder = tmp_path / "passing"
    s.phones.on_note = lambda *a: None
    s.start()
    yield s
    s.stop()
    assert not (tmp_path / "passing").exists()


class One:
    """One phone: its control connection is read all the time, as the app does."""

    def __init__(self, srv, model, p2p=1, **more):
        self.srv, self.model, self.p2p, self.more = srv, model, p2p, more
        self.link = srv.config.pair_link()
        self.connect()

    def connect(self):
        self.said, self.items, self.others, self.on = [], {}, {}, None
        self.ctl = Phone(self.link, self.srv.port, model=self.model, **({"p2p": 1} if self.p2p else {}), **self.more)
        self.id = self.ctl.id
        self.alive = True
        threading.Thread(target=self._read, args=(self.ctl,), daemon=True).start()
        threading.Thread(target=self._ping, args=(self.ctl,), daemon=True).start()

    def _ping(self, c):
        try:
            while self.ctl is c and self.alive:
                c.send(t="ping", ts=1)
                time.sleep(0.5)
        except OSError:
            pass

    def _read(self, c):
        try:
            while True:
                m = c.recv()
                if m["t"] == "pong":
                    continue
                self.said.append(m)
                if m["t"] == "phones":
                    self.on, self.others = m["on"], {o["name"]: o for o in m["list"]}
                elif m["t"] == "p2p" and m["a"] == "items":
                    self.items.update({i["id"]: i for i in m["items"]})
        except (OSError, wire.WireError, ValueError):
            pass

    def away(self):
        self.alive = False
        self.ctl.close()
        until(lambda: self.srv.phones._live(self.id) is None)

    def file(self):
        return Phone(self.link, self.srv.port, kind=wire.KIND_FILE, model=self.model)

    def ask(self, **m):
        f = self.file()
        f.send(t="p2p", **m)
        return f, f.recv()

    def announce(self, to, *files, key="k1"):
        return self.ask(a="send", to=self.others[to]["h"], key=key, files=[{"name": n, "size": s} for n, s in files])

    def put(self, f, id, blob, upto=None, step=60000):
        f.send(t="p2p", a="put", id=id)
        go = f.recv()
        if go["t"] != "go":
            return go
        for i in range(go["at"], len(blob) if upto is None else upto, step):
            f.ch.send(DATA + blob[i:min(i + step, len(blob) if upto is None else upto)])
        return f.recv() if upto is None else go

    def get(self, id, have=b"", stop=None, saved=True):
        f = self.file()
        f.send(t="p2p", a="get", id=id, at=len(have))
        head = f.recv()
        if head["t"] != "go":
            return head
        assert head["at"] == len(have)
        while (d := f.ch.recv())[:1] == DATA:
            have += d[1:]
            if stop and len(have) >= stop:
                f.close()
                return have
        if b'"done"' not in d:
            return d
        if saved:
            f.send(t="saved")
        return have

    def answer(self, item, ok=True, **m):
        self.ctl.send(t="p2p", a="answer", b=item["b"], ok=ok, **m)


def until(ok, seconds=6):
    end = time.monotonic() + seconds
    while not (v := ok()):
        assert time.monotonic() < end, "timed out"
        time.sleep(0.01)
    return v


@pytest.fixture
def two(srv):
    a, b = One(srv, "Pixel 8"), One(srv, "Second phone")
    until(lambda: "Second phone" in a.others and "Pixel 8" in b.others)
    return a, b


def first(phone, state=None):
    return until(lambda: next((i for i in phone.items.values() if state in (None, i["state"])), None))


def nothing_left(srv):
    return until(lambda: not srv.phones.folder.exists() or not list(srv.phones.folder.iterdir()))


def test_the_list_says_names_and_connected_only(srv, two):
    a, b = two
    o = a.others["Second phone"]
    assert set(o) == {"h", "name", "live", "auto"} and o["live"] and not o["auto"]
    assert len(o["h"]) == 8 and o["h"] not in (b.id.hex(), srv.config.devices[b.id]["key"].hex()[:8])
    c = One(srv, "Pixel 8")
    until(lambda: len(a.others) == 2 and len(c.others) == 2)
    assert set(c.others) == {"Pixel 8", "Second phone"} and set(a.others) == {"Pixel 8 (2)", "Second phone"}
    assert c.others["Second phone"]["h"] != o["h"]                          # each phone has words of its own
    b.away()
    until(lambda: not a.others["Second phone"]["live"])
    assert a.others["Second phone"]["h"] == o["h"]
    said = str(a.said + c.said)
    for d, v in srv.config.devices.items():
        assert d.hex() not in said and v["key"].hex() not in said


def test_phones_that_know_each_other_directly_can_tell(srv, two):
    """The hint matches for a phone that has the other's id. Neither the id nor anything else of it is told."""
    a, b = two
    rid = hashlib.sha256(b"a key").hexdigest()
    b.ctl.send(t="remote", id=rid)
    until(lambda: a.others["Second phone"].get("r"))
    assert a.others["Second phone"]["r"] == hashlib.sha256(b"syncpad-phone " + rid.encode()).hexdigest()[:16]
    assert rid not in str(a.said) and "r" not in b.others["Pixel 8"]
    assert phones.hint("") == phones.hint(None) == phones.hint("A" * 64) == phones.hint(rid + "\n") == ""
    a.ctl.send(t="remote", id=rid[::-1])
    until(lambda: b.others["Pixel 8"].get("r"))
    # A batch that was meant to go directly keeps the name it has there. Only the receiver needs it.
    d = "ab" * 16
    f, ok = a.ask(a="send", to=a.others["Second phone"]["h"], key="k", files=[{"name": "x", "size": 3}], d=d)
    i = first(b, "asking")
    assert (i["d"], i["r"]) == (d, b.others["Pixel 8"]["r"])
    assert "d" not in until(lambda: a.items.get(ok["ids"][0]))
    assert a.ask(a="send", to=a.others["Second phone"]["h"], key="k", files=[{"name": "x", "size": 3}], d=d)[1] == ok       # said twice, once there
    for bad in ("../x", "AB" * 8, 5, ["ab"], "a" * 33, "", None):
        _, ok = a.ask(a="clip", to=a.others["Second phone"]["h"], s="hi", key=f"z{bad}", d=bad)
        assert "d" not in until(lambda: b.items.get(ok["ids"][0]))


def test_a_file_goes_across_identical(srv, two):
    a, b = two
    blob = os.urandom(3_000_000)
    f, ok = a.announce("Second phone", ("holiday.jpg", len(blob)))
    assert a.put(f, ok["ids"][0], blob) == {"t": "done"}
    i = first(b, "asking")
    assert (i["who"], i["name"], i["size"], i["dir"], i["kind"]) == ("Pixel 8", "holiday.jpg", len(blob), "in", "file")
    assert b.get(i["id"])["t"] == "err"                                   # not before the person said yes
    b.answer(i)
    until(lambda: b.items[i["id"]]["state"] == "accepted")
    assert hashlib.sha256(b.get(i["id"])).digest() == hashlib.sha256(blob).digest()
    until(lambda: a.items[i["id"]]["state"] == "done")
    row = srv.phones.state()["items"][0]
    assert (row["state"], row["from"], row["to"], row["given"]) == ("done", "Pixel 8", "Second phone", len(blob))
    nothing_left(srv)
    assert b.get(i["id"])["t"] == "err"                                   # and only once


def test_it_flows_while_it_arrives(srv, two):
    a, b = two
    blob = os.urandom(1_000_000)
    f, ok = a.announce("Second phone", ("a.bin", len(blob)))
    i = first(b, "asking")
    b.answer(i)
    until(lambda: b.items[i["id"]]["state"] == "accepted")
    out = []
    t = threading.Thread(target=lambda: out.append(b.get(i["id"])))
    f.send(t="p2p", a="put", id=i["id"])
    assert f.recv() == {"t": "go", "at": 0, "full": False}
    t.start()
    f.ch.send(DATA + blob[:400_000])
    until(lambda: srv.phones.state()["items"][0]["given"] == 400_000)     # there before the rest was sent
    f.ch.send(DATA + blob[400_000:])
    assert f.recv() == {"t": "done"}
    t.join(5)
    assert out[0] == blob


def test_decline_and_always(srv, two):
    a, b = two
    f, ok = a.announce("Second phone", ("a.txt", 5), ("b.txt", 5))
    a.put(f, ok["ids"][0], b"hello")
    i = first(b, "asking")
    b.answer(i, False)
    until(lambda: {x["state"] for x in a.items.values()} == {"declined"})
    nothing_left(srv)
    assert a.put(a.file(), ok["ids"][1], b"hello")["t"] == "err"
    f, ok = a.announce("Second phone", ("c.txt", 5), key="k2")
    i = until(lambda: b.items.get(ok["ids"][0]))
    b.answer(i, True, always=True)
    until(lambda: b.others["Pixel 8"]["auto"])
    _, ok = a.announce("Second phone", ("d.txt", 0), key="k3")
    assert until(lambda: b.items.get(ok["ids"][0]))["state"] == "accepted"
    _, ok = b.announce("Pixel 8", ("e.txt", 0))                            # one way only
    assert until(lambda: a.items.get(ok["ids"][0]))["state"] == "asking"
    until(lambda: Config(srv.config.folder).settings.get("p2p_always") == {b.id.hex(): [a.id.hex()]})
    b.ctl.send(t="p2p", a="always", h=b.others["Pixel 8"]["h"], v=False)
    until(lambda: not b.others["Pixel 8"]["auto"])


def test_it_waits_for_a_phone_that_is_away(srv, two):
    a, b = two
    b.away()
    blob = os.urandom(200_000)
    f, ok = a.announce("Second phone", ("later.bin", len(blob)))
    assert a.put(f, ok["ids"][0], blob) == {"t": "done"}
    a.away()                                                              # the sender may go: it is all here
    b.connect()
    i = first(b, "asking")
    b.answer(i)
    until(lambda: b.items[i["id"]]["state"] == "accepted")
    assert b.get(i["id"]) == blob
    a.connect()
    assert first(a)["state"] == "done"                                    # told when it comes back


def test_an_offer_does_not_wait_for_ever(srv, two, monkeypatch):
    a, b = two
    f, ok = a.announce("Second phone", ("x", 3))
    a.put(f, ok["ids"][0], b"abc")
    srv.phones.items[0].born -= phones.LIFE + 1
    until(lambda: a.items and first(a)["why"] == "expired")
    nothing_left(srv)


def test_clipboard_text_is_never_on_the_disk(srv, two):
    a, b = two
    text = "s3cret-Käse 🧀 " * 400
    f, ok = a.ask(a="clip", to=a.others["Second phone"]["h"], key="c", s=text)
    i = first(b, "asking")
    assert i["kind"] == "clip" and i["size"] == len(text) and "s3cret" not in str(b.said) + str(srv.phones.state())
    b.answer(i)
    until(lambda: b.items[i["id"]]["state"] == "accepted")
    g, m = b.ask(a="get", id=i["id"])
    assert m == {"t": "text", "s": text}
    g.send(t="saved")
    until(lambda: a.items[i["id"]]["state"] == "done")
    assert not srv.phones.folder.exists() and srv.phones.items[0].text is None
    assert a.ask(a="clip", to=a.others["Second phone"]["h"], key="d", s="x" * (phones.MAX_TEXT + 1))[1]["t"] == "err"


@pytest.mark.parametrize("who", ["sender", "receiver", "laptop"])
def test_cancel_from_each_side(srv, two, who):
    a, b = two
    blob = os.urandom(2_000_000)
    f, ok = a.announce("Second phone", ("a.bin", len(blob)))
    a.put(f, ok["ids"][0], blob, upto=1_000_000)
    i = first(b, "asking")
    b.answer(i)
    until(lambda: b.items[i["id"]]["state"] == "accepted")
    out = []
    t = threading.Thread(target=lambda: out.append(b.get(i["id"])))
    t.start()
    until(lambda: srv.phones.state()["items"][0]["given"] >= 900_000)
    if who == "laptop":
        srv.phones.cancel(i["b"])
    else:
        (a if who == "sender" else b).ctl.send(t="p2p", a="cancel", id=i["id"])
    for p in (a, b):
        until(lambda: p.items[i["id"]]["state"] == "cancelled" and p.items[i["id"]]["why"] == who)
    t.join(5)
    assert b'"err"' in out[0]
    f.close()
    nothing_left(srv)
    assert a.put(a.file(), i["id"], blob)["t"] == "err"


def test_a_dropout_on_either_side_goes_on_where_it_was(srv, two):
    a, b = two
    blob = os.urandom(1_500_000)
    f, ok = a.announce("Second phone", ("a.bin", len(blob)))
    a.put(f, ok["ids"][0], blob, upto=600_000)
    until(lambda: srv.phones.items[0].got == 600_000)
    f.close()
    a.away()
    i = first(b, "asking")
    b.answer(i)
    until(lambda: b.items[i["id"]]["state"] == "accepted")
    have = b.get(i["id"], stop=300_000)
    b.away()
    a.connect()
    b.connect()
    f, again = a.ask(a="send", to="whatever", key="k1", files=[])          # said twice: the same one
    assert again["ids"] == ok["ids"]
    f.send(t="p2p", a="put", id=i["id"])
    assert f.recv() == {"t": "go", "at": 600_000, "full": False}
    f.ch.send(DATA + blob[600_000:])
    assert f.recv() == {"t": "done"}
    assert b.get(i["id"], have) == blob
    until(lambda: a.items[i["id"]]["state"] == "done")


def test_saved_is_believed_when_its_line_dropped(srv, two):
    a, b = two
    f, ok = a.announce("Second phone", ("a.txt", 3))
    a.put(f, ok["ids"][0], b"abc")
    i = first(b, "asking")
    b.ctl.send(t="p2p", a="saved", id=i["id"])                             # nothing of it went out yet
    b.answer(i)
    until(lambda: b.items[i["id"]]["state"] == "accepted")
    b.ctl.send(t="p2p", a="saved", id=i["id"])
    time.sleep(0.2)
    assert srv.phones.items[0].state == "accepted"
    assert b.get(i["id"], saved=False) == b"abc"
    b.ctl.send(t="p2p", a="saved", id=i["id"])
    until(lambda: a.items[i["id"]]["state"] == "done")


def test_a_sender_that_never_comes_back(srv, two, monkeypatch):
    a, b = two
    monkeypatch.setattr(phones, "QUIET", 0.3)
    f, ok = a.announce("Second phone", ("a.bin", 100))
    a.put(f, ok["ids"][0], bytes(100), upto=50)
    f.close()
    until(lambda: a.items and first(a)["why"] == "dropped")
    nothing_left(srv)


def test_no_room_on_the_laptop(srv, two, monkeypatch):
    a, b = two
    real = phones.free_space
    monkeypatch.setattr(phones, "free_space", lambda d: phones.KEEP_FREE + 1000)
    assert "free space" in a.announce("Second phone", ("big", 2000))[1]["s"] and not srv.phones.items
    f, ok = a.announce("Second phone", ("ok", 900), key="k2")
    assert ok["t"] == "ok" and a.announce("Second phone", ("more", 900), key="k3")[1]["t"] == "err"     # counts what is on its way
    monkeypatch.setattr(phones, "free_space", real)
    f, ok = a.announce("Second phone", ("unknown size", -1), key="k4")
    monkeypatch.setattr(phones, "free_space", lambda d: 0)
    f.send(t="p2p", a="put", id=ok["ids"][0])
    f.recv()
    with pytest.raises((OSError, wire.WireError)):
        for _ in range(100):
            f.ch.send(DATA + bytes(256 * 1024))
        f.recv()
    until(lambda: ok["ids"][0] in a.items and a.items[ok["ids"][0]]["why"] == "full")
    monkeypatch.setattr(phones, "free_space", real)


def test_unknown_size_and_too_many_bytes(srv, two):
    a, b = two
    f, ok = a.announce("Second phone", ("cloud.pdf", -1), ("liar.bin", 10), ("empty", 0))
    f.send(t="p2p", a="put", id=ok["ids"][0])
    assert f.recv()["t"] == "go"
    f.ch.send(DATA + b"12345")
    f.send()
    assert f.recv() == {"t": "done"} and a.put(f, ok["ids"][2], b"") == {"t": "done"}
    i = first(b, "asking")
    b.answer(i)
    until(lambda: b.items[ok["ids"][2]]["state"] == "accepted")
    assert b.get(ok["ids"][0]) == b"12345" and b.get(ok["ids"][2]) == b""
    f.send(t="p2p", a="put", id=ok["ids"][1])
    f.recv()
    f.ch.send(DATA + bytes(11))
    until(lambda: a.items[ok["ids"][1]]["why"] == "changed")
    assert until(lambda: srv.phones.state()["items"][0]["arrived"] == 2) and srv.phones.state()["items"][0]["state"] == "part"


@pytest.mark.parametrize("name,want", [("../../x.exe", "x.exe"), ("C:\\Windows\\a.dll", "a.dll"), ("photo\u202egpj.exe", "photogpj.exe"),
                                       ("a\0b\nc", "abc"), ("", "file_"), ("con.txt", "file_con.txt"), ("..", "file_"),
                                       ("x" * 300 + ".jpeg", "x" * 115 + ".jpeg"), ("\ud800a", "a"), (["l"], "['l']"), ("<b>&", "b&")])
def test_name_tricks(srv, two, name, want):
    a, b = two
    _, ok = a.announce("Second phone", (name, 1))
    assert first(b)["name"] == want and srv.phones.items[0].file.parent == srv.phones.folder
    assert srv.phones.items[0].file.name == ok["ids"][0] + ".part"


def test_phone_names_are_cleaned(srv):
    a = One(srv, "Pixel 8")
    One(srv, "\u202e<img src=x>\n" + "y" * 90)
    until(lambda: len(a.others) == 1)
    n = next(iter(a.others))
    assert "\u202e" not in n and "\n" not in n and len(n) <= 40


def test_a_phone_can_only_name_what_it_was_given(srv, two):
    a, b = two
    c = One(srv, "Tablet")
    until(lambda: len(c.others) == 2 and len(a.others) == 2)
    srv.config.add_host(b"\x07" * 8, b"h" * 32, "Travel laptop", "fp")
    srv.phones.refresh()
    time.sleep(0.2)
    assert "Travel laptop" not in str(a.said)
    for h in (b.id.hex(), b.others["Pixel 8"]["h"], c.others["Second phone"]["h"], (b"\x07" * 8).hex(), "", None, [], 5):
        assert a.ask(a="send", to=h, key="", files=[{"name": "x", "size": 1}])[1]["t"] == "err"
    f, ok = a.announce("Second phone", ("x", 3))
    id = ok["ids"][0]
    first(b)
    # a third phone knows the id by some accident: nothing works
    assert c.put(c.file(), id, b"abc")["t"] == "err" and c.get(id)["t"] == "err"
    c.ctl.send(t="p2p", a="cancel", id=id)
    c.ctl.send(t="p2p", a="answer", b=first(b)["b"], ok=True, always=True)
    a.ctl.send(t="p2p", a="answer", b=first(b)["b"], ok=True)              # nor may the sender answer itself
    c.ctl.send(t="p2p", a="saved", id=id)
    time.sleep(0.3)
    assert srv.phones.items[0].state == "asking" and not c.items
    with pytest.raises(phones.Refused):
        srv.phones.send(a.id, b"\x07" * 8, [{"path": "/x", "name": "x", "size": 1}])
    assert a.get(id)["t"] == "err"                                        # the sender cannot fetch it either


def test_bad_messages_do_no_harm(srv, two):
    a, b = two
    h = a.others["Second phone"]["h"]
    for m in ({"a": "send", "to": h}, {"a": "send", "to": h, "files": []}, {"a": "send", "to": h, "files": [{"name": "x", "size": 1}] * 51},
              {"a": "clip", "to": h, "s": ""}, {"a": "clip", "to": h, "s": 5}, {"a": "put"}, {"a": "get", "id": 5}, {"a": "nope"}, {}):
        f = a.file()
        f.send(t="p2p", key="", **m)
        assert f.recv()["t"] == "err", m
    for files in ("abc", [5], [{"name": "x", "size": True}], [{"name": "x", "size": -2}], [{"name": "x", "size": 1 << 60}], [{"name": "x", "size": "9"}]):
        f = a.file()
        f.send(t="p2p", a="send", to=h, key="", files=files)
        with pytest.raises((OSError, wire.WireError)):
            assert f.recv()["t"] == "err"
            raise OSError
    for m in ({"a": "answer", "b": []}, {"a": "cancel", "id": {}}, {"a": "always", "h": []}, {"a": 5}, {}):
        a.ctl.send(t="p2p", **m)
    a.announce("Second phone", ("ok", 1), key="last")
    assert first(b)["name"] == "ok" and len(srv.phones.items) == 1


def test_there_is_a_limit_to_what_waits(srv, two):
    a, b = two
    for n in range(4):
        assert a.announce("Second phone", *[("x", 1)] * 50, key=str(n))[1]["t"] == "ok"
    assert "Too much" in a.announce("Second phone", ("x", 1), key="5")[1]["s"]
    until(lambda: len(b.items) == 200)


def test_the_owners_switch(srv, two):
    a, b = two
    assert a.on
    f, ok = a.announce("Second phone", ("x", 3))
    h = a.others["Second phone"]["h"]
    srv.phones.set_on(False)
    until(lambda: a.on is False and b.on is False and not a.others)
    until(lambda: a.items and first(a)["why"] == "off")
    assert "turned off" in a.ask(a="send", to=h, key="z", files=[{"name": "x", "size": 1}])[1]["s"]
    with pytest.raises(phones.Refused):
        srv.phones.send(a.id, b.id, [{"path": "/x", "name": "x", "size": 1}])
    until(lambda: Config(srv.config.folder).settings["p2p_on"] is False)
    srv.phones.set_on(True)
    until(lambda: a.others)


def test_an_older_app_hears_nothing_new(srv):
    a, b = One(srv, "Pixel 8"), One(srv, "Old phone", p2p=0)
    time.sleep(0.4)
    assert not b.said and "Old phone" not in a.others                     # it could not take anything
    assert [p["old"] for p in srv.phones.state()["phones"]] == [False, True]
    b.ctl.send(t="p2p", a="answer", b="x", ok=True)
    b.ctl.send(t="text", s="still works")
    until(lambda: ("text", "still works") in srv.inp.log)
    with pytest.raises(phones.Refused, match="newest"):
        srv.phones.send(a.id, b.id, [{"path": "/x", "name": "x", "size": 1}])
    b.p2p = 1                                                             # and updated
    b.away()
    b.connect()
    until(lambda: "Old phone" in a.others and b.others)
    b.away()                                                              # one it was sent to turns out to be too old
    _, ok = a.announce("Old phone", ("x", 0))
    b.p2p = 0
    b.connect()
    until(lambda: a.items.get(ok["ids"][0], {}).get("why") == "old")


def test_forgetting_a_phone_ends_what_it_had(srv, two):
    a, b = two
    f, ok = a.announce("Second phone", ("x", 3))
    srv.phones.set_always(b.id, a.id, True)
    a.put(f, ok["ids"][0], b"abc")
    srv.config.forget(b.id)
    srv.phones.refresh()
    until(lambda: not a.others and first(a)["why"] == "unpaired")
    nothing_left(srv)
    until(lambda: not srv.config.settings["p2p_always"])


# ---- started on the laptop

def serve_asks(phone, files, cut=None, say_at=True):
    """The phone lets the laptop read its files. cut: hang up once after so many bytes."""
    cuts = [cut] if cut else []

    def loop():
        done = 0
        while phone.alive:
            asks = [m for m in list(phone.said) if m["t"] == "ask"]
            for m in asks[done:]:
                f = phone.file()
                if m["path"] not in files:
                    f.send(t="reply", rid=m["rid"], err="Turn on Phone files on your phone")
                    continue
                blob, at = files[m["path"]], m.get("at", 0)
                f.send(t="reply", rid=m["rid"], size=len(blob), **({"at": at} if say_at else {}))
                end = cuts.pop() if cuts else len(blob)
                for i in range(at, end, 60000):
                    f.ch.send(DATA + blob[i:min(i + 60000, end)])
                if end == len(blob):
                    f.send(t="done")
                f.close() if end < len(blob) else None
            done = len(asks)
            time.sleep(0.02)
    threading.Thread(target=loop, daemon=True).start()


def test_the_laptop_starts_it(srv, two):
    a, b = two
    blobs = {"/dcim/1.jpg": os.urandom(700_000), "/dcim/2.jpg": os.urandom(5), "/dcim/3.jpg": b""}
    serve_asks(a, blobs, cut=300_000)                                     # and it survives a drop
    srv.phones.send(a.id, b.id, [{"path": p, "name": p, "size": len(v)} for p, v in blobs.items()])
    until(lambda: len(b.items) == 3)
    b.answer(first(b))
    until(lambda: all(i["state"] == "accepted" for i in b.items.values()))
    for i in list(b.items.values()):
        assert b.get(i["id"]) == blobs["/dcim/" + i["name"]]
    until(lambda: srv.phones.state()["items"][0]["state"] == "done")


def test_the_phone_does_not_let_the_laptop_read(srv, two):
    a, b = two
    notes = []
    srv.phones.on_note = lambda text, tone="info": notes.append(text)
    files = {}
    serve_asks(a, files)
    srv.phones.send(a.id, b.id, [{"path": "/x", "name": "x", "size": 3}])
    until(lambda: srv.phones.state()["items"][0]["why"] == "refused")
    assert notes == ["Turn on Phone files on your phone"]
    files["/x"] = b"abc"
    srv.phones.retry(srv.phones.state()["items"][0]["id"])
    assert until(lambda: len(srv.phones.state()["items"]) == 2 and srv.phones.state()["items"][0]["got"] == 3)


def test_retry_asks_the_sending_phone(srv, two):
    a, b = two
    f, ok = a.announce("Second phone", ("x", 3))
    b.answer(first(b), False)
    until(lambda: first(a)["state"] == "declined")
    batch = srv.phones.state()["items"][0]["id"]
    assert "Pixel 8" in srv.phones.retry(batch)
    until(lambda: {"t": "p2p", "a": "again", "ids": ok["ids"]} in a.said)
    assert "Pixel 8" in srv.phones.ask_clip(a.id, b.id)
    until(lambda: {"t": "p2p", "a": "wantclip", "h": a.others["Second phone"]["h"], "name": "Second phone"} in a.said)
    a.away()
    for fn in (lambda: srv.phones.retry(batch), lambda: srv.phones.ask_clip(a.id, b.id)):
        with pytest.raises(phones.Refused, match="Open SyncPad"):
            fn()
    srv.phones.clear()
    assert not srv.phones.state()["items"]


def test_leftovers_go_at_the_next_start(srv, tmp_path):
    left = tmp_path / "other"
    left.mkdir()
    (left / "old.part").write_bytes(b"x")
    p = phones.Phones(srv, left)
    p.start()
    assert not left.exists()
    # one folder per installation: a second one never clears the first one's
    assert phones.Phones(srv).folder.name == "phones-" + srv.config.host_id.hex()


# ---- several phones at once

def test_two_phones_work_side_by_side(srv, two, tmp_path):
    a, b = two
    a.ctl.send(t="text", s="from a")
    b.ctl.send(t="text", s="from b")
    until(lambda: {("text", "from a"), ("text", "from b")} <= set(srv.inp.log))
    serve_asks(a, {"/a": b"A"})
    serve_asks(b, {"/b": b"B"})
    for d, path, want in ((a.id, "/a", b"A"), (b.id, "/b", b"B")):
        with srv.ask("get", device=d, path=path) as r:
            assert r.ch.recv() == DATA + want
    # a file the laptop sends goes to one of them, not to both
    src = tmp_path / "x.txt"
    src.write_text("hi")
    srv.offer(str(src))
    offer = until(lambda: [m for m in a.said if m["t"] == "offer"])[0]
    time.sleep(0.2)
    assert not [m for m in b.said if m["t"] == "offer"]
    f = b.file()
    f.send(t="get", id=offer["id"])
    with pytest.raises((OSError, wire.WireError)):
        f.recv()
    b.away()
    b.connect()
    time.sleep(0.2)
    assert not [m for m in b.said if m["t"] == "offer"]


def test_the_page_gets_plain_data(srv, two, monkeypatch):
    import json
    from types import SimpleNamespace
    a, b = two
    a.announce("Second phone", ("x", 3))
    st = json.loads(json.dumps(srv.phones.state()))
    assert st["on"] and [p["live"] for p in st["phones"]] == [True, True] and st["items"][0]["state"] == "asking"
    said = []
    api = phones.PageApi()
    api._app = SimpleNamespace(server=srv, say=lambda t, tone="info": said.append(t))
    assert api.p2p_send("zz", "", []) is False and api.p2p_send(a.id.hex(), a.id.hex(), [{"path": "/x", "size": 1}]) is False
    assert said == ["That did not work", phones.AGAIN_TEXT]
    b.away()
    assert "not connected" in api.p2p_browse(b.id.hex())["err"]
    monkeypatch.setattr(srv, "phone_list", lambda path, device: {"name": "DCIM", "parent": "", "items": [{"n": "b.txt", "s": 3}, {"n": "Z", "d": True}, 5]})
    v = api.p2p_browse(a.id.hex(), "/sd/DCIM/")
    assert [i["n"] for i in v["items"]] == ["Z", "b.txt"] and v["items"][1]["p"] == "/sd/DCIM/b.txt"


def test_sensitive_text_stays_marked(srv, two):
    a, b = two
    for key, more in (("c1", {"secret": True}), ("c2", {})):
        a.ask(a="clip", to=a.others["Second phone"]["h"], key=key, s=key, **more)
        i = until(lambda: next((i for i in b.items.values() if i["state"] == "asking"), None))
        b.answer(i)
        until(lambda: b.items[i["id"]]["state"] == "accepted")
        g, m = b.ask(a="get", id=i["id"])
        assert m == {"t": "text", "s": key, **more}
        g.send(t="saved")
        until(lambda: b.items[i["id"]]["state"] == "done")


def test_a_refusal_is_said_once_for_all_files(srv, two, monkeypatch):
    from syncpad.server import PhoneError
    a, b = two
    said = []
    srv.phones.on_note = lambda text, tone="info": said.append(text)

    def no(*args, **kw):
        raise PhoneError("Turn on Phone files on your phone")
    monkeypatch.setattr(srv, "ask", no)
    srv.phones.send(a.id, b.id, [{"path": f"/x/{n}", "name": f"{n}.jpg", "size": 5} for n in range(20)])
    until(lambda: all(i.over for i in srv.phones.items))
    assert said == ["Turn on Phone files on your phone"]


def test_a_night_asleep_is_not_the_phones_fault(srv, two):
    a, b = two
    blob = os.urandom(300_000)
    f, ok = a.announce("Second phone", ("x.bin", len(blob)))
    a.put(f, ok["ids"][0], blob, upto=120_000)
    f.close()
    i = srv.phones.items[0]
    until(lambda: not srv.phones.lines[a.id] and i.got == 120_000)
    with srv.phones.lock:                       # the clock went on while the laptop slept
        i.touched -= 9000
        srv.phones.heard[a.id] -= 9000
        srv.phones.watched = time.monotonic() - 9000
    time.sleep(phones.TICK * 2)
    assert not i.over
    assert a.put(a.file(), i.id, blob)["t"] == "done"


def test_nothing_stays_on_the_disk_when_syncpad_ends_mid_file(srv, two):
    a, b = two
    f, ok = a.announce("Second phone", ("x.bin", 300_000))
    a.put(f, ok["ids"][0], b"x" * 300_000, upto=120_000)          # and then the phone is silent, its line still open
    until(lambda: srv.phones.items[0].got == 120_000)
    srv.stop()
    assert not srv.phones.folder.exists()
