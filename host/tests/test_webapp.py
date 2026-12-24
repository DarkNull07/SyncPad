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
    for name in ("index.html", "app.css", "app.js", "desk.css", "desk.js", "hub.css", "hub.js", "mirror.css", "mirror.js", "sound.js", "phones2.css", "phones2.js"):
        text = (webapp.WEBUI / name).read_text("utf-8")
        assert "http://" not in text and "https://" not in text, name


def test_the_phone_screen_page_asks_only_for_what_there_is():
    import re
    text = "".join((webapp.WEBUI / n).read_text("utf-8") for n in ("mirror.js", "sound.js"))
    asked = set(re.findall(r"(?:H\.api|call)\('(\w+)'", text))
    assert {"mirror_start", "mirror_picture", "mirror_picture_open", "mirror_tips_seen", "choose_files", "open_folder"} <= asked
    assert not [n for n in asked if not callable(getattr(webapp.Api, n, None))]


def test_every_wallpaper_of_the_phone_screen_page_is_there():
    import re
    names = re.search(r"const WALLS = \[(.*?)\]", (webapp.WEBUI / "mirror.js").read_text("utf-8")).group(1).replace("'", "").split(", ")
    assert len(names) > 1 and sorted(names) == sorted(p.stem for p in (webapp.WEBUI / "walls").glob("*.webp"))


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
        waiting = {}
        link_q = __import__("queue").Queue()
        _link_in = link_q.put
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


def _app(tmp_path, monkeypatch):
    """The real app state on the real Config and Server, without the window."""
    from syncpad import linkbackend
    from syncpad.config import Config
    from syncpad.server import Server
    from syncpad.usb import Usb
    monkeypatch.setattr(webapp, "autostart_enabled", lambda: False)
    monkeypatch.setattr(webapp.WebApp, "_tray", lambda self: None)
    config = Config(str(tmp_path))
    config.settings["updates"] = False
    config.devices[b"\x01\xff" * 8] = {"key": b"k" * 32, "name": "Phone", "seen": 0.0, "remote": ""}
    config.add_host(b"\x02\xfe" * 8, b"h" * 32, "Studio", "fp")
    server = Server(config, None, port=0, discovery_port=0, bind="127.0.0.1", clipboard=False)
    server.start()
    linkbackend.install(server, input_factory=None)
    usb = Usb(server.port)
    usb.enabled = False
    return webapp.WebApp(config, server, usb, hidden=True), server


def test_the_page_can_read_the_real_state(tmp_path, monkeypatch):
    """Device ids are bytes in Config: 0.8.0 sent them as they were, and no paired laptop got its window."""
    import json
    app, server = _app(tmp_path, monkeypatch)
    try:
        snap = json.loads(json.dumps(app.snapshot()))
        assert [d["name"] for d in snap["devices"]] == ["Phone"] and snap["status"]["paired"]
        webapp.Api(app).forget_device(snap["devices"][0]["id"])
        assert list(app.config.devices) == [b"\x02\xfe" * 8]
        webapp.Api(app).forget_device("not an id")
        assert not app.status_state()["paired"]
    finally:
        app.quitting = True
        app.overlay.stop(wait=5)
        server.stop()


def test_classic_window_after_the_overlays():
    """The overlays' hidden Tk root must be gone, or the classic window's icon belongs to it and it crashes."""
    import subprocess
    code = ("import sys, time; from syncpad.webapp import OverlayThread; import tkinter as tk; from PIL import Image, ImageTk\n"
            "o = OverlayThread(); o.call(lambda o: None)\n"
            "while not o.root: time.sleep(.05)\n"
            "time.sleep(.3); o.stop(wait=5); assert tk._default_root is None\n"
            "r = tk.Tk(); r.withdraw(); r.iconphoto(True, ImageTk.PhotoImage(Image.new('RGBA', (16, 16)))); r.update(); r.destroy(); print('fine')")
    out = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).resolve().parent.parent, capture_output=True, text=True, timeout=30)
    assert "fine" in out.stdout, out.stderr
