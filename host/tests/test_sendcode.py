"""Send with a code (sendcode.py): two sides in one process over real iroh, on loopback, without the internet."""
import asyncio
import os
import threading
import time

import pytest

from syncpad import sendcode as sc
from syncpad.remote import available, wait_until

pytestmark = pytest.mark.skipif(not available(), reason="iroh is not installed")


@pytest.fixture(scope="module")
def loop():
    from iroh import iroh_ffi as f
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()

    async def set_():
        f.uniffi_set_event_loop(asyncio.get_running_loop())
    asyncio.run_coroutine_threadsafe(set_(), loop).result(5)
    yield loop
    loop.call_soon_threadsafe(loop.stop)


class Net:
    """In place of remote.Remote: endpoints that know each other's addresses without asking anybody."""

    def __init__(self, loop):
        from iroh import iroh_ffi as f
        self._loop, self.f = loop, f

        async def bind():
            return await f.Endpoint.bind(self.options(alpns=[]))
        self._ep = asyncio.run_coroutine_threadsafe(bind(), loop).result(10)

    def options(self, **more):
        return self.f.EndpointOptions(preset=self.f.preset_minimal(), relay_mode=self.f.RelayMode.disabled(), **more)


class Side(sc.Codes):
    where = {}                                       # id -> addresses, instead of looking them up

    def __init__(self, loop, folder, name):
        self.net, self.events = Net(loop), []
        folder.mkdir()
        self.folder = folder
        super().__init__(lambda: self.net, lambda: folder, name, on_event=lambda *a: self.events.append(a))

    async def online(self, ep):
        port = next(a for a in ep.bound_sockets() if not a.startswith("[")).rsplit(":", 1)[1]
        self.where[str(ep.id())] = [f"127.0.0.1:{port}"]

    async def connect(self, rid):
        f = self.net.f
        return await asyncio.wait_for(self.net._ep.connect(f.EndpointAddr(f.EndpointId.from_string(rid), None, self.where.get(rid, ["127.0.0.1:9"])), sc.ALPN), 3)

    def one(self, id_):
        return self._find(id_)


@pytest.fixture
def two(loop, tmp_path):
    a, b = Side(loop, tmp_path / "a", "Studio"), Side(loop, tmp_path / "b", "Friend")
    yield a, b
    for s in (a, b):
        for x in list(s.all):
            s.stop(x.id)
    time.sleep(0.5)


def offer(a, paths, **k):
    s = a.one(a.offer([str(p) for p in paths], **k))
    assert wait_until(lambda: s.state == "ready", 10), s.why
    return s


def look(b, s):
    g = b.one(b.get(sc.pretty(s.code)))
    assert wait_until(lambda: g.state != "finding", 10) and g.state == "offered", (g.state, g.why)
    return g


def test_codes_are_read_from_whatever_people_paste():
    code = sc.new_code()
    p = sc.pretty(code)
    for t in (code, p, p.lower(), f" {p} ", f"https://x.app/get#{p}", f"https://x.app/get/#{code}", f"syncpad://get/{p}", f"Here: https://x.app/get#{p} bye"):
        assert sc.read_code(t) == code, t
    for t in ("", "ABCDE", "https://x.app/get", "syncpad://pair?v=1&h=ABCDEFGHJK", "ABCDEFGHJKL", "somethingelse at all"):
        assert sc.read_code(t) == "", t
    assert sc.key_of("ABCDEFGHJK").hex() == sc.key_of("ABCDEFGHJK").hex() != sc.key_of("ABCDEFGHJL").hex()


def test_names_from_elsewhere_stay_inside():
    assert sc.clean_path("../../a/b.txt") == ["a", "b.txt"] and sc.clean_path("C:\\x\\..\\y") == ["C", "x", "y"]
    assert sc.clean_path("") == ["file"] and sc.clean_path("a/CON.txt") == ["a", "file_CON.txt"] and ":" not in sc.clean_path("a:b")[0]


def test_a_folder_and_a_file(two, tmp_path):
    a, b = two
    d = tmp_path / "Trip"
    (d / "in" / "deep").mkdir(parents=True)
    big = os.urandom(9_000_000)
    (d / "big.bin").write_bytes(big)
    (d / "in" / "deep" / "é ü.txt").write_text("x")
    (d / "empty").write_bytes(b"")
    one = tmp_path / "run.exe"
    one.write_bytes(b"MZ")
    s = offer(a, [d, one])
    g = look(b, s)
    assert (g.who, g.count, g.size) == ("Studio", 4, 9_000_003) and list(b.folder.iterdir()) == []       # nothing before the yes
    assert wait_until(lambda: a.state()[0]["guests"][0]["here"], 3) and a.state()[0]["guests"][0]["name"] == "Friend" and not a.moving
    b.accept(g.id)
    assert wait_until(lambda: g.state == "done", 20), g.why
    assert (b.folder / "Trip/big.bin").read_bytes() == big and (b.folder / "Trip/in/deep/é ü.txt").read_text() == "x" and (b.folder / "Trip/empty").exists()
    assert "ZoneId=3" in open(f"{b.folder / 'run.exe'}:Zone.Identifier").read()
    assert sorted(p.name for p in b.folder.iterdir()) == ["Trip", "run.exe"] and b.events[0][1] == "Studio"
    assert wait_until(lambda: s.state == "done", 5) and a.events[0][1] == "Friend"                         # one person: used up
    x = b.one(b.get(s.code))
    x_ok = wait_until(lambda: x.state == "failed", 1)
    assert not x_ok or x.why in ("find", "late")


def test_the_same_name_is_not_overwritten(two, tmp_path):
    a, b = two
    (tmp_path / "n.txt").write_text("new")
    (b.folder / "n.txt").write_text("mine")
    s = offer(a, [tmp_path / "n.txt"], once=False, how="open")
    for want in ("n (1).txt", "n (2).txt"):
        g = look(b, s)
        b.accept(g.id)
        assert wait_until(lambda: g.state == "done", 10) and (b.folder / want).read_text() == "new"
    assert (b.folder / "n.txt").read_text() == "mine" and s.state == "ready" and s.view()["left"] is None


def test_a_file_held_by_another_program_loses_nothing(two, tmp_path, monkeypatch):
    a, b = two
    (tmp_path / "h.txt").write_text("held")
    s = offer(a, [tmp_path / "h.txt"], once=False, how="open")
    rename, held = os.rename, {}

    def busy(part, target):                          # each move, into the hidden folder and out of it, is refused twice
        n = held[str(part)] = held.get(str(part), 0) + 1
        if n < 3:
            raise PermissionError(13, "in use")
        return rename(part, target)
    monkeypatch.setattr(os, "rename", busy)
    g = look(b, s)
    b.accept(g.id)
    assert wait_until(lambda: g.state == "done", 15) and (b.folder / "h.txt").read_text() == "held"
    assert len(held) == 2 and set(held.values()) == {3}


def test_one_person_only(two, loop, tmp_path):
    a, b = two
    c = Side(loop, tmp_path / "c", "Other")
    (tmp_path / "f").write_bytes(b"1" * 100)
    s = offer(a, [tmp_path / "f"])
    g, h = look(b, s), look(c, s)                    # both may look; the first to download has it
    b.accept(g.id)
    assert wait_until(lambda: s.owner is not None, 5)
    c.accept(h.id)
    assert wait_until(lambda: h.state == "failed", 10) and h.why in ("taken", "stopped") and list(c.folder.iterdir()) == []


def test_wrong_code_stop_and_time_up(two, tmp_path, monkeypatch):
    a, b = two
    monkeypatch.setattr(sc, "FIND", 2)
    g = b.one(b.get("ABCDEFGHJK"))
    assert wait_until(lambda: g.state == "failed", 15) and g.why == "find"
    (tmp_path / "f").write_bytes(b"1")
    s = offer(a, [tmp_path / "f"])
    g = look(b, s)
    a.stop(s.id)
    assert wait_until(lambda: g.state == "failed", 10) and g.why == "stopped" and s.state == "over"
    s = offer(a, [tmp_path / "f"])
    g = look(b, s)
    s.until = time.time() - 1
    assert wait_until(lambda: g.state == "failed" and s.state == "over", 10) and g.why == "late"
    for bad in ("nope", "", s.code[:-1]):
        with pytest.raises(ValueError):
            b.get(bad)
    with pytest.raises(ValueError):
        a.offer([str(tmp_path / "missing")])


def _slow(monkeypatch, seconds=0.02):
    real = sc.Pace.send

    async def send(self, stream, d):
        await asyncio.sleep(seconds)
        await real(self, stream, d)
    monkeypatch.setattr(sc.Pace, "send", send)


def test_goes_on_after_a_dropout(two, tmp_path, monkeypatch):
    a, b = two
    _slow(monkeypatch)
    data = os.urandom(30_000_000)
    (tmp_path / "f").write_bytes(data)
    s = offer(a, [tmp_path / "f"])
    g = look(b, s)
    b.accept(g.id)
    assert wait_until(lambda: g.done > 5_000_000, 20)
    b._loop_close = b.net._loop.call_soon_threadsafe(g.conn.close, 0, b"")
    assert wait_until(lambda: g.stalled, 5)
    had = g.done
    assert wait_until(lambda: not g.stalled, 15) and g.done >= had
    assert wait_until(lambda: g.state == "done", 90), g.why          # a busy computer takes its time
    assert (b.folder / "f").read_bytes() == data


def test_goes_on_after_syncpad_was_closed(two, tmp_path, monkeypatch):
    a, b = two
    _slow(monkeypatch)
    (tmp_path / "d").mkdir()
    data = os.urandom(20_000_000)
    (tmp_path / "d/f").write_bytes(data)
    (tmp_path / "d/small").write_text("s")
    s = offer(a, [tmp_path / "d"])
    g = look(b, s)
    b.accept(g.id)
    assert wait_until(lambda: g.done > 6_000_000, 20)
    b.net._loop.call_soon_threadsafe(g.task.cancel)
    assert wait_until(lambda: g.task.done(), 5)
    b.all.clear()                                    # started again: it knows nothing but what is on the disk
    g = look(b, s)
    assert 4_000_000 < g.done < 20_000_000 and len(g.have) == 1
    b.accept(g.id)
    assert wait_until(lambda: g.state == "done", 30), g.why
    assert (b.folder / "d/f").read_bytes() == data and [p.name for p in b.folder.iterdir()] == ["d"]


def test_a_file_that_changed_does_not_stop_the_others(two, tmp_path):
    a, b = two
    for n in "xyz":
        (tmp_path / n).write_text(n * 10)
    s = offer(a, [tmp_path / n for n in "xyz"])
    (tmp_path / "x").write_text("other")
    (tmp_path / "y").unlink()
    g = look(b, s)
    b.accept(g.id)
    assert wait_until(lambda: g.state == "done", 10), g.why
    assert sorted(g.bad.values()) == ["changed", "read"] and [p.name for p in b.folder.iterdir()] == ["z"]


def test_no_room_and_stopping_leaves_nothing(two, tmp_path, monkeypatch):
    a, b = two
    _slow(monkeypatch)
    (tmp_path / "f").write_bytes(b"1" * 20_000_000)
    s = offer(a, [tmp_path / "f"], once=False)
    with monkeypatch.context() as m:
        m.setattr(sc, "SPARE", 1 << 60)
        g = look(b, s)
        b.accept(g.id)
        assert wait_until(lambda: g.state == "failed", 10) and g.why == "space"
    g = look(b, s)
    b.accept(g.id)
    assert wait_until(lambda: g.done > 1_000_000 and a.moving and b.moving, 10)
    b.stop(g.id)
    assert wait_until(lambda: list(b.folder.iterdir()) == [], 8) and wait_until(lambda: not a.moving, 5) and s.state == "ready"


def test_thousands_of_small_files(two, tmp_path):
    a, b = two
    d = tmp_path / "many"
    d.mkdir()
    for i in range(1500):
        (d / f"{i}.txt").write_text(str(i))
    s = offer(a, [d])
    g = look(b, s)
    t = time.time()
    b.accept(g.id)
    assert wait_until(lambda: g.state == "done", 60), g.why
    print("1500 files in", round(time.time() - t, 1))
    assert sum(1 for _ in (b.folder / "many").iterdir()) == 1500


def test_a_hostile_sender_and_a_hostile_guest(two, loop, tmp_path, monkeypatch):
    a, b = two
    (tmp_path / "f").write_text("ok")
    s = offer(a, [tmp_path / "f"], once=False)
    s.files = [(str(tmp_path / "f"), "..\\..\\..\\evil/../f:x.txt", 2, s.files[0][3])]
    g = look(b, s)
    b.accept(g.id)
    assert wait_until(lambda: g.state == "done", 10)
    assert not (tmp_path / "evil").exists() and all(b.folder in p.resolve().parents for p in b.folder.rglob("*"))

    async def rude():
        c = await b.connect(str(s.ep.id()))
        bi = await c.open_bi()
        await sc.put(bi.send(), {"a": "hello", "v": 1, "name": "x\n" * 99})
        await sc.take(bi.recv())
        out = []
        for m in ({"a": "get", "n": 1, "at": 0}, {"a": "get", "n": "f", "at": 0}, {"a": "get", "n": 0, "at": -1}, {"a": "list", "path": "C:/"}, b"{" * 50):
            t = await c.open_bi()
            await sc.put(t.send(), m)
            try:
                out.append(await asyncio.wait_for(sc.take(t.recv()), 3))
            except Exception as e:
                out.append(type(e).__name__)
        c.close(0, b"")
        return out
    got = asyncio.run_coroutine_threadsafe(rude(), loop).result(30)
    assert not any(isinstance(x, (dict, bytes)) for x in got), got
    assert s.state == "ready"


def test_taking_an_old_try_off_the_list_leaves_the_new_one_alone(two, tmp_path, monkeypatch):
    a, b = two
    (tmp_path / "f").write_bytes(os.urandom(300_000))
    s = offer(a, [tmp_path / "f"])
    old = sc.Fetch(b, s.code)
    old.state, old.why = "failed", "find"
    b.all.insert(0, old)
    g = look(b, s)
    b.accept(g.id)
    assert old not in b.all
    b.stop(old.id)                                                     # its row may still be on the page
    assert wait_until(lambda: g.state == "done", 15), g.why
    assert (b.folder / "f").read_bytes() == (tmp_path / "f").read_bytes()
