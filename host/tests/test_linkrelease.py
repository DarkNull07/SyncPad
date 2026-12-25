"""Link role for the phone, and the files "ask" question."""
import threading
import types

from syncpad.link import Link
from syncpad.linkbackend import FileAsk


def bare_link():
    k = Link.__new__(Link)
    k.current, k.controllers = None, {}
    k.target = types.SimpleNamespace(controlled_by=lambda: None)
    k.on_change = lambda: None
    return k


def test_role_idle_and_controller():
    k = bare_link()
    assert k.role() == {"peer": "", "role": "idle"}
    c = types.SimpleNamespace(name="Desk", state="connected")
    k.controllers = {b"x": c}
    assert k.role() == {"peer": "Desk", "role": "idle"}
    k.current = c
    assert k.role() == {"peer": "Desk", "role": "controller"}


def test_role_target():
    k = bare_link()
    k.target = types.SimpleNamespace(controlled_by=lambda: (b"y", "Lap"))
    assert k.role() == {"peer": "Lap", "role": "target"}


def test_file_ask_answer_and_timeout():
    a = FileAsk({"files": [{"name": "a.txt", "size": 5}], "size": 5})
    assert a.summary() == "a.txt"
    threading.Timer(0.05, a.answer, (True,)).start()
    assert a.wait(2) is True
    b = FileAsk({"files": [{"name": "a"}, {"name": "b"}], "size": 3_000_000})
    assert b.wait(0.01) is False
    assert b.summary() == "2 files (3.0 MB)"


def test_server_sends_linkstate_once():
    from syncpad.server import Server
    sent = []
    s = Server.__new__(Server)
    s.link = types.SimpleNamespace(role=lambda: {"peer": "Desk", "role": "target"})
    s.all_sessions = lambda: [types.SimpleNamespace(quiet=False, send=lambda **m: sent.append(m))]
    s._link_changed()
    s._link_changed()
    assert sent == [{"t": "linkstate", "peer": "Desk", "role": "target"}]
