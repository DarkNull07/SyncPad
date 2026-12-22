import sys
import threading
import time
from pathlib import Path

from syncpad import webapp
from syncpad.linkui import FakeBackend


def test_page_exists_and_url_is_a_real_file_uri():
    assert (webapp.WEBUI / "index.html").is_file()
    url = webapp.page_url()
    assert url.startswith("file:///") and " " not in url and url.endswith("/index.html")


def test_frozen_looks_inside_the_bundle(monkeypatch, tmp_path):
    base = tmp_path / "with space" / "_MEI123"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(base), raising=False)
    assert webapp.webui_dir() == base.resolve() / "syncpad" / "webui"
    assert "%20" in (webapp.webui_dir() / "index.html").as_uri()


def test_page_uses_no_network():
    for name in ("index.html", "app.css", "app.js"):
        text = (webapp.WEBUI / name).read_text("utf-8")
        assert "http://" not in text and "https://" not in text, name


def test_fake_pairing_gives_dashes_then_the_code():
    b = FakeBackend(paired=False)
    got = []
    b.set_listener(got.append)
    assert b.start_pair("fp-studio") == "------"
    deadline = time.time() + 6
    while time.time() < deadline and not any(e.kind == "paired" for e in got):
        time.sleep(0.05)
    kinds = [e.kind for e in got]
    assert kinds[0] == "sas" and len(str(got[0].data)) == 6 and "paired" in kinds


def test_file_offer_waits_for_the_answer():
    class A:
        peers = {}
        asks = {}
        link_q = __import__("queue").Queue()
    a = A()
    ask = webapp.WebApp.ask_file.__get__(a)
    a.answer_file = webapp.WebApp.answer_file.__get__(a)
    out = {}
    t = threading.Thread(target=lambda: out.setdefault("ok", ask("p", {"files": [{"name": "a.txt", "size": 3}]}, 5)))
    t.start()
    e = a.link_q.get(timeout=2)
    assert e.kind == "file_offer" and e.data["names"] == ["a.txt"]
    assert a.answer_file(e.data["id"], True)
    t.join(3)
    assert out["ok"] is True and not a.asks


def test_window_takes_the_backend_not_the_raw_link():
    """server.link is link.Link (no set_listener); linkbackend.install puts the UI's backend on server.link_backend."""
    import inspect
    src = inspect.getsource(webapp.WebApp.__init__)
    assert 'getattr(server, "link_backend", None)' in src and 'getattr(server, "link", None)' not in src
