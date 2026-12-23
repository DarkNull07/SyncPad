"""Files and folders sent from the window: to a laptop (resumed when the connection breaks) and to a phone."""
import io
import json
import os
import threading
import time
import zipfile

import pytest
from client import Phone
from test_host import srv  # noqa: F401
from test_link import Board, ready, two, wait  # noqa: F401
from test_linkfiles import FakeNative

from syncpad import wire
from syncpad.linkclip import LinkClip, clean_dir
from syncpad.linkdrag import DragManager, spread
from syncpad.webapp import left_text


def sharing(a, b, tmp_path, files=True):
    ready(a, b)
    b.config.set_host_perms(a.config.host_id, files=files)
    for s, n in ((a, "A"), (b, "B")):
        s.config.settings["save_dir"] = str(tmp_path / n / "in")
        s.link.clip = LinkClip(s.link, Board(), tmp_path / n / "drop", poll=9).start()
        s.link.drag = DragManager(s.link, FakeNative(tmp_path / n / "desk")).start()
    a.link.clip.on_ask = b.link.clip.on_ask = lambda peer, offer: False
    assert wait(lambda: a.link.bulk_up(b.config.host_id))
    return a.link.drag, b.config.host_id, tmp_path / "B" / "in"


def over(t):
    return wait(lambda: t.state in ("done", "failed"), 20)


def test_a_folder_arrives_as_it_was_and_never_mixes_with_an_old_one(two, tmp_path):  # noqa: F811
    a, b, _, _ = two
    drag, to, inbox = sharing(a, b, tmp_path)
    src = tmp_path / "Trip"
    (src / "day 1").mkdir(parents=True)
    (src / "day 1" / "a.jpg").write_bytes(b"a" * 700_000)
    (src / "empty.txt").touch()
    for n in range(2):
        t = drag.send(to, [str(src)])
        assert over(t) and t.state == "done" and t.done == t.size == 700_000 and t.name == "Trip"
    for name in ("Trip", "Trip (1)"):
        assert (inbox / name / "day 1" / "a.jpg").read_bytes() == b"a" * 700_000
        assert (inbox / name / "empty.txt").stat().st_size == 0
    got = b.transfers[0]
    assert wait(lambda: got.state == "done") and got.path == inbox / "Trip (1)" and got.peer == a.config.host_id
    assert not list(inbox.rglob("*.syncpad-part")) and not b.link.drag.native.shown
    assert wait(lambda: not a.link.clip.sending) and not a.link.clip._offers


def test_goes_on_where_it_stopped_when_the_connection_breaks(two, tmp_path, monkeypatch):  # noqa: F811
    a, b, _, _ = two
    drag, to, inbox = sharing(a, b, tmp_path)
    f = tmp_path / "film.bin"
    f.write_bytes(os.urandom(1 << 20) * 60)
    asked, real = [], LinkClip._ask_files

    def ask(self, peer, oid, job):
        asked.append(job["done"])
        return real(self, peer, oid, job)
    monkeypatch.setattr(LinkClip, "_ask_files", ask)
    slow, data = threading.Event(), LinkClip._data
    monkeypatch.setattr(LinkClip, "_data", lambda self, p, d: (slow.is_set() or time.sleep(0.02), data(self, p, d))[1])
    t = drag.send(to, [str(f)])
    assert wait(lambda: t.done > 15 << 20, 10)
    c = a.link.controllers[to]
    c.ch.close()                                    # both streams gone, as when Wi-Fi drops
    c.bulk and c.bulk.close()
    slow.set()
    assert over(t) and t.state == "done"
    assert (inbox / "film.bin").read_bytes() == f.read_bytes()
    assert len(asked) >= 2 and asked[-1] > 0        # not from the start again


def test_a_file_that_changed_meanwhile_is_not_glued_together(two, tmp_path):  # noqa: F811
    a, b, _, _ = two
    drag, to, inbox = sharing(a, b, tmp_path)
    f = tmp_path / "x.bin"
    f.write_bytes(b"1" * 1000)
    clip = a.link.clip
    oid, offer = clip.register_files([f], kind="send")
    with clip._lock:
        clip._offers[oid][1]["stamps"] = {0: (1000, 1)}
    from syncpad.server import Transfer
    clip.sending[(to, oid)] = Transfer("x.bin", 1000, True, "active")
    b.link.clip.keep(a.config.host_id, oid, offer)
    assert b.link.clip.fetch(a.config.host_id, oid, folder=inbox, clipboard=False) is None
    assert not list(inbox.iterdir())


def test_declined_and_not_for_other_laptops(two, tmp_path):  # noqa: F811
    a, b, _, _ = two
    drag, to, inbox = sharing(a, b, tmp_path, files="ask")
    f = tmp_path / "x.txt"
    f.write_text("hi")
    t = drag.send(to, [str(f)])
    assert over(t) and (t.state, t.note) == ("failed", "Declined") and not inbox.exists()
    oid, offer = a.link.clip.register_files([f], kind="send")       # not being sent to b: it may not have it
    b.link.clip.keep(a.config.host_id, oid, offer)
    assert b.link.clip.fetch(a.config.host_id, oid, timeout=1, folder=inbox, clipboard=False) is None


@pytest.mark.parametrize("who", ["sender", "receiver"])
def test_stopped_from_either_side(two, tmp_path, monkeypatch, who):  # noqa: F811
    a, b, _, _ = two
    drag, to, inbox = sharing(a, b, tmp_path)
    data = LinkClip._data
    monkeypatch.setattr(LinkClip, "_data", lambda self, p, d: (time.sleep(0.02), data(self, p, d))[1])
    f = tmp_path / "x.bin"
    f.write_bytes(b"x" * (80 << 20))
    t = drag.send(to, [str(f)])
    assert wait(lambda: b.transfers and b.transfers[0].done > 0)
    r = b.transfers[0]
    (a.withdraw(t) if who == "sender" else b.withdraw(r))
    assert over(t) and over(r) and t.state == r.state == "failed"
    assert wait(lambda: not list(inbox.iterdir()))


def test_an_older_laptop_gets_files_but_no_folders(two, tmp_path, monkeypatch):  # noqa: F811
    a, b, _, _ = two
    drag, to, _ = sharing(a, b, tmp_path)
    monkeypatch.setattr(a.link, "caps_of", lambda d: set())
    monkeypatch.setattr(b.link, "caps_of", lambda d: set())
    sent = []
    monkeypatch.setattr(drag, "_send", lambda peer, m: sent.append(m))
    f = tmp_path / "x.txt"
    f.write_text("hi")
    t = drag.send(to, [str(f)])
    assert [("files" in m, m.get("drop")) for m in sent] == [(True, None), (False, True)]
    b.link.clip.keep(a.config.host_id, sent[0]["id"], sent[0])
    got = b.link.clip.fetch(a.config.host_id, sent[0]["id"], folder=tmp_path / "o", clipboard=False)
    assert got and got[0].read_text() == "hi" and over(t) and t.state == "done"
    (tmp_path / "dir").mkdir()
    (tmp_path / "dir" / "y").touch()
    with pytest.raises(ValueError, match="Update SyncPad"):
        drag.send(to, [str(tmp_path / "dir")])


def test_folder_names_from_another_laptop_stay_inside():
    assert clean_dir("../../Windows\\x/C:/con") == ("file_", "file_", "Windows", "x", "C", "file_con")


def test_spread_has_a_limit(tmp_path, monkeypatch):
    from syncpad import linkdrag
    monkeypatch.setattr(linkdrag, "MAX_FILES", 3)
    for i in range(5):
        (tmp_path / f"{i}").touch()
    with pytest.raises(ValueError):
        spread([str(tmp_path)])


def test_a_folder_to_the_phone_named_and_as_a_zip(srv, tmp_path):  # noqa: F811
    src = tmp_path / "Notes"
    src.mkdir()
    (src / "a.txt").write_text("hello")
    p = Phone(srv.config.pair_link(), srv.port)
    p.sync()
    assert srv.offer(str(src), p.id)
    m = p.recv()
    while m["t"] != "offer":
        m = p.recv()
    assert (m["name"], m["size"]) == ("Notes.zip", -1)
    q = Phone(f"syncpad://pair?d={p.id.hex()}&k={p.key.hex()}", srv.port, kind=wire.KIND_FILE)
    q.send(t="get", id=m["id"])
    assert q.recv()["size"] == -1
    raw = b""
    while (d := q.ch.recv())[0] == wire.M_DATA:
        raw += d[1:]
    assert json.loads(d) == {"t": "done", "size": len(raw)}
    q.send(t="saved")
    assert zipfile.ZipFile(io.BytesIO(raw)).read("Notes/a.txt") == b"hello"
    assert wait(lambda: srv.transfers[0].state == "done") and srv.transfers[0].phone == p.id


def test_time_left():
    assert [left_text(x) for x in (-1, 0.2, 59, 600, 7200)] == ["", "1 s left", "59 s left", "10 min left", "2.0 h left"]


def test_the_window_sends_to_the_device_it_was_dropped_on(tmp_path, monkeypatch):
    from test_webapp import _app
    app, server = _app(tmp_path / "cfg", monkeypatch)
    try:
        phone, laptop = b"\x01\xff" * 8, b"\x02\xfe" * 8
        sent, said = [], []

        class Drag:
            def send(self, peer, paths):
                sent.append((peer, paths))
                raise ValueError("That laptop is not connected")

            def stop(self):
                pass
        server.link.drag = Drag()
        app.say = lambda s, tone="info": said.append((s, tone))
        app.peers[laptop.hex()] = type("P", (), {"id": laptop.hex(), "name": "Studio", "status": "connected"})()
        f = tmp_path / "a.txt"
        f.write_text("x")
        app.send([str(f)], f"phone:{phone.hex()}")
        assert server.transfers[0].phone == phone and server.transfers[0].state == "waiting"
        app.send([str(f)], f"laptop:{laptop.hex()}")
        assert wait(lambda: ("That laptop is not connected", "warn") in said) and sent == [(laptop, [str(f)])]
        app.send([str(f)])                                   # dropped beside them: the only one that is there
        assert wait(lambda: len(sent) == 2)
        row = json.loads(json.dumps(app.transfers_state()))[0]
        assert row["dev"] == phone.hex() and not row["laptop"] and row["with"] == "phone"
    finally:
        app.quitting = True
        app.overlay.stop(wait=5)
        server.stop()
