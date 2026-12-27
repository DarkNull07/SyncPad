import hashlib
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from syncpad import update
from syncpad.update import VERSIONED, Updater, newer, parse


def test_versions():
    assert newer("v0.3.1", "0.3.0") and newer("0.10.0", "0.9.9")
    assert not newer("0.3.0", "0.3.0") and not newer("0.2.9", "0.3.0") and not newer("nightly", "0.3.0")
    assert parse("v1.2.3") == (1, 2, 3)


def test_versioned_name():
    assert VERSIONED.fullmatch("SyncPad v0.3.0.exe")
    assert not VERSIONED.fullmatch("SyncPad.exe")


# ---- the download, from a server that behaves badly
FILE = os.urandom(3_000_000)
SUM = hashlib.sha256(FILE).hexdigest()


class Github:
    """The newest release and its files. [plan]: what happens to each request for the file, in turn; after that all goes well."""
    def __init__(self):
        self.plan, self.ranges, self.sums, self.data, self.ranged, self.api, self.page = [], [], SUM, FILE, True, 200, False
        self.asked = []
        self.hold = threading.Event()
        me = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def small(self, b, code=200):
                self.send_response(code)
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_HEAD(self):                      # the page of the newest release
                me.asked.append(self.path)
                self.send_response(302 if me.page else 503)
                if me.page:
                    self.send_header("Location", me.page if isinstance(me.page, str) else me.url + "/releases/tag/v9.0.0")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_GET(self):
                me.asked.append(self.path)
                if self.path.startswith("/releases/download/v9.0.0/"):
                    self.path = "/" + self.path.rsplit("/", 1)[1]
                if self.path == "/api":
                    a = [{"name": n, "browser_download_url": me.url + "/" + n, "size": len(me.data) if n.endswith("exe") else 90} for n in ("SyncPad.exe", "SHA256SUMS.txt")]
                    return self.small(json.dumps({"tag_name": "v9.0.0", "assets": a}).encode(), me.api)
                if self.path == "/SHA256SUMS.txt":
                    return self.small(f"{me.sums}  SyncPad.exe\n".encode())
                want = self.headers.get("Range")
                me.ranges.append(want)
                how = me.plan.pop(0) if me.plan else "well"
                if isinstance(how, int):
                    return self.small(b"no", how)
                at = int(want[6:-1]) if want and me.ranged else 0
                body = me.data[at:]
                self.send_response(206 if at else 200)
                if at:
                    self.send_header("Content-Range", f"bytes {at}-{len(me.data) - 1}/{len(me.data)}")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.close_connection = True
                try:
                    if how == "well":
                        self.wfile.write(body)
                    elif how == "damaged":
                        self.wfile.write(bytes(len(body)))
                    elif how == "cut":
                        self.wfile.write(body[:1_000_000])
                    elif how == "nothing":
                        pass
                    elif how == "stall":
                        self.wfile.write(body[:500_000])
                        me.hold.wait(20)
                    elif how == "crawl":
                        while body and not me.hold.wait(0.02):
                            self.wfile.write(body[:100])
                            body = body[100:]
                except OSError:
                    pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def hub(tmp_path, monkeypatch):
    g = Github()
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(update, "API", g.url + "/api")
    monkeypatch.setattr(update, "PAGE", g.url + "/releases/latest")
    monkeypatch.setattr(update, "PAUSES", (0.05, 0.05))
    monkeypatch.setattr(update, "STALL", 2.5)
    yield g
    g.hold.set()
    g.server.shutdown()
    g.server.server_close()


def updater():
    said = []
    u = Updater("1.0.0", lambda: said.append(u.state), on_progress=lambda: said.append(u.describe()))
    u.kind, u.said = "file", said
    return u


def until(ok, s=12):
    end = time.time() + s
    while not ok():
        assert time.time() < end, "timed out"
        time.sleep(0.01)


def whole(u):
    assert u.state == "ready", u.describe()
    assert u._staged.read_bytes() == FILE
    assert [p.name for p in u._staged.parent.iterdir()] == ["SyncPad.exe"]


def test_download(hub):
    u = updater()
    u.check()
    whole(u)
    assert u.said == ["checking", "downloading", "ready"] and hub.ranges == [None]
    # After a restart of SyncPad it is still there and is not fetched again.
    u = updater()
    u.check()
    whole(u)
    assert hub.ranges == [None]


def test_goes_on_where_it_broke_off(hub):
    hub.plan = ["cut", 503, "cut"]
    u = updater()
    u.check()
    whole(u)
    assert hub.ranges == [None, "bytes=1000000-", "bytes=1000000-", "bytes=2000000-"]


def test_goes_on_after_a_restart(hub):
    hub.plan = ["cut", "nothing", "nothing", "nothing"]
    u = updater()
    u.check()
    assert u.state == "failed" and "9.0.0 did not download: the connection" in u.describe() and u.button() == "Try again"
    u = updater()
    u.check()
    whole(u)
    assert hub.ranges[-1] == "bytes=1000000-"


def test_a_server_that_cannot_go_on_sends_all_again(hub):
    hub.plan, hub.ranged = ["cut"], False
    u = updater()
    u.check()
    whole(u)


def test_stalled_is_dropped(hub):
    hub.plan = ["stall"]
    u = updater()
    t = time.time()
    u.check()
    whole(u)
    assert time.time() - t < 6 and hub.ranges == [None, "bytes=500000-"]
    assert any("waiting for" in s for s in u.said)


def test_crawling_gets_a_new_connection(hub, monkeypatch):
    monkeypatch.setattr(update, "SLOW_FOR", 2)
    hub.plan = ["crawl"]
    u = updater()
    u.check()
    whole(u)
    assert len(hub.ranges) == 2 and hub.ranges[1] != "bytes=0-"


def test_slow_everywhere_goes_on(hub, monkeypatch):
    monkeypatch.setattr(update, "SLOW_FOR", 1)
    monkeypatch.setattr(update, "SLOW_TRIES", 1)
    monkeypatch.setattr(update, "STALL", 60)
    hub.plan = ["crawl", "crawl"]
    u = updater()
    threading.Thread(target=u.check, daemon=True).start()
    until(lambda: len(hub.ranges) == 2)
    time.sleep(2.5)
    assert len(hub.ranges) == 2 and u.state == "downloading" and "kB/s" in u.describe()
    u.cancel()


def test_cancel_and_again(hub):
    hub.plan = ["stall"]
    u = updater()
    u.check_now()
    until(lambda: u.done == 500_000)
    assert u.button() == "Cancel" and 0.16 < u.share() < 0.17
    t = time.time()
    u.cancel()
    assert u.state == "stopped" and u.button() == "Download" and "cancelled" in u.describe()
    until(lambda: not u._busy)
    assert time.time() - t < 2.5, "it does not wait for the network"
    # Not by itself, only when asked for.
    u.check()
    assert u.state == "stopped" and hub.ranges == [None]
    u.check_now()
    until(lambda: u.state == "ready")
    whole(u)
    assert hub.ranges == [None, "bytes=500000-"]


def test_asked_for_again_at_once(hub):
    hub.plan = ["stall"]
    u = updater()
    u.check_now()
    until(lambda: u.done == 500_000)
    u.cancel()
    u.check_now()
    u.check_now()
    until(lambda: u.state == "ready")
    whole(u)


def test_damaged(hub):
    hub.plan = ["damaged"]
    u = updater()
    u.check()
    whole(u)
    hub.plan, hub.sums = [], "0" * 64
    u = updater()
    u.check()
    assert u.state == "failed" and "damaged" in u.describe()
    assert not list((update.Path(update.os.environ["LOCALAPPDATA"]) / "SyncPad/update").iterdir())


def test_never_stays_on_downloading(hub, monkeypatch):
    """Whatever goes wrong: 0.12.0 could end its thread and say Downloading for ever."""
    u = updater()
    monkeypatch.setattr(u, "_fetch", lambda *a: 1 / 0)
    u.check()
    assert u.state == "failed" and not u._busy
    monkeypatch.setattr(u, "_fetch", lambda *a: (_ for _ in ()).throw(OSError(28, "full")))
    u.check()
    assert "the disk is full" in u.describe()


def test_the_limit_of_the_api_does_not_matter(hub):
    """60 questions an hour for each address, shared by everybody behind it: then it said "Could not reach GitHub"."""
    hub.page, hub.api = True, 403
    u = updater()
    u.check()
    whole(u)
    assert "/api" not in hub.asked and u.size == len(FILE)


@pytest.mark.parametrize("to", ["https://login.example/", "/releases", "{}/releases", "{}/releases/tag/nightly", "https://evil.example/releases/tag/v9.0.0", "{}/releases/tag/v9.0.0/../../x"])
def test_a_page_that_leads_elsewhere_is_not_believed(hub, to):
    """A hotel's sign-in page, a release with another kind of name: then the API is asked."""
    hub.page = to.format(hub.url)
    u = updater()
    u.check()
    whole(u)
    assert "/api" in hub.asked and not any("download" in p for p in hub.asked)


def test_it_says_what_is_wrong(hub, monkeypatch):
    hub.api = 403
    u = updater()
    u.check()
    assert u.state == "offline" and "busy" in u.describe()
    monkeypatch.setattr(update, "PAGE", "http://127.0.0.1:9/releases/latest")
    monkeypatch.setattr(update, "API", "http://127.0.0.1:9/api")
    u.check()
    assert u.state == "offline" and "Could not reach" in u.describe()


def test_when_it_looks_again(hub):
    hub.api = 500
    u = updater()
    u.check()
    assert u.state == "offline" and not u.due()
    u._last -= 16 * 60
    assert u.due()
    hub.api = 200
    u.check()
    assert u.state == "ready"
    u._last -= 16 * 60
    assert not u.due()
    hub.api = 500
    u.check()
    assert u.state == "ready", "what is downloaded can be installed offline"


def test_what_it_says():
    u = updater()
    u.state, u.latest, u.size, u.done, u.rate = "downloading", "9.0.0", 28_500_000, 12_100_000, 1_200_000.0
    assert u.describe() == "Downloading 9.0.0: 12.1 of 28.5 MB, 1.2 MB/s"
    u.rate = 30_000.0
    assert u.describe() == "Downloading 9.0.0: 12.1 of 28.5 MB, 30 kB/s, 9 min left"
    assert u.brief() == "Downloading 9.0.0: 42%"
    u.waiting = True
    assert u.describe().endswith("waiting for the connection") and u.brief().endswith("42%, waiting")


def test_only_cancel_cancels():
    """A double click on Check now must not end the download that it has just begun."""
    from types import SimpleNamespace

    from syncpad import ui, webapp
    did = []
    u = SimpleNamespace(state="downloading", cancel=lambda: did.append("cancel"), check_now=lambda: did.append("check"))
    app = SimpleNamespace(updater=u, dirty=set(), update_now=lambda: did.append("install"))
    webapp.WebApp.version_click(app, "current")
    webapp.WebApp.version_click(app, "downloading")
    u.state = "ready"
    webapp.WebApp.version_click(app, "ready")
    assert did == ["check", "cancel", "install"]
    did.clear()
    label = {"text": "Check now"}
    old = SimpleNamespace(updater=u, ver_btn=SimpleNamespace(cget=label.get), _version_click=lambda: did.append("click"))
    ui.App._version_button(old)
    label["text"] = "Cancel"
    ui.App._version_button(old)
    assert did == ["click", "cancel"]


def test_an_update_that_cannot_be_put_in_place_leaves_the_program(tmp_path, monkeypatch):
    exe = tmp_path / "SyncPad.exe"
    exe.write_bytes(b"running")
    monkeypatch.setattr(update.sys, "executable", str(exe))
    u = update.Updater("0.1.0")
    u.kind, u.state, u.latest, u._staged = "file", "ready", "0.2.0", tmp_path / "gone.exe"
    with pytest.raises(OSError):
        u.apply()
    assert exe.read_bytes() == b"running" and not (tmp_path / "SyncPad.old.exe").exists()
