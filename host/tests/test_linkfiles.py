"""Link: the bulk stream, rich clipboard with delayed rendering, dragging files across the edge, and
the code pairing PAKE. Two laptops on loopback; fakes for the clipboard and the OLE/ghost side."""
import hashlib
import io
import json
import struct
import sys
import threading
import time

import pytest

from test_link import Board, laptop, ready, two, wait  # noqa: F401  (two is a fixture)

from syncpad import linkpair, wire
from syncpad.linkclip import LinkClip, dib_to_png, png_to_dib
from syncpad.linkdrag import DragManager, NullNative


# ======================================================================== PAKE
def test_cpace_generator_is_on_the_curve_and_bound_to_code_and_session():
    p, A = 2 ** 255 - 19, 486662
    for code, sid in (("ABCD2345", b"s" * 32), ("ABCD2346", b"s" * 32), ("ABCD2345", b"t" * 32)):
        u = int.from_bytes(linkpair.cpace_generator(code, sid), "little")
        rhs = (u ** 3 + A * u * u + u) % p
        assert pow(rhs, (p - 1) // 2, p) in (0, 1)              # a point on Curve25519 (not the twist)
    g = {linkpair.cpace_generator(c, s) for c, s in (("ABCD2345", b"s"), ("ABCD2346", b"s"), ("ABCD2345", b"t"))}
    assert len(g) == 3
    assert linkpair.cpace_generator("abcd-2345", b"s") == linkpair.cpace_generator("ABCD2345", b"s")


def test_cpace_agrees_only_on_the_same_code():
    sid = b"x" * 32
    a, b = linkpair.CPace("ABCD2345", sid), linkpair.CPace("ABCD2345", sid)
    assert a.finish(b.share) == b.finish(a.share)
    c, d = linkpair.CPace("ABCD2345", sid), linkpair.CPace("ABCD2346", sid)
    assert c.finish(d.share) != d.finish(c.share)
    with pytest.raises(linkpair.PairError):
        a.finish(bytes(32))                                       # small-order point


def test_code_proof_needs_the_cpace_secret(two, monkeypatch):
    """Before CPace, A's proof was HMAC(HKDF(shared | code, T)): anyone in the middle (who knows
    shared) could test code guesses offline against it. Now the key also needs CPace's secret."""
    a, b, _, _ = two
    code = b.link.pair_code()
    ex, macs = [], []
    real_ex, real_mac = linkpair._exchange, linkpair._mac

    def spy_ex(*args, **kw):
        r = real_ex(*args, **kw)
        ex.append(r[:2])                                  # (shared, T) as each side saw it
        return r
    monkeypatch.setattr(linkpair, "_exchange", spy_ex)
    monkeypatch.setattr(linkpair, "_mac", lambda key, label, t: macs.append((key, label)) or real_mac(key, label, t))
    linkpair.pair_with(a.config, "127.0.0.1", b.port, code=code)
    assert a.config.host_id in b.config.hosts()
    assert a.config.devices[b.config.host_id]["key"] == b.config.devices[a.config.host_id]["key"]
    proof_keys = [k for k, label in macs if label == b"A code"]
    assert proof_keys
    for shared, t in ex:
        old = wire.hkdf(shared + linkpair.norm_code(code).encode(), t, wire.LINK_LABEL + b"proof")
        assert old not in proof_keys


# ======================================================================== bulk stream
def test_bulk_stream_opens_and_carries_clipboard_data(two, tmp_path):
    a, b, ia, ib = two
    c = ready(a, b)
    assert wait(lambda: c.bulk is not None and any(s.bulk for s in b.link.target.sessions.values()))
    assert a.link.bulk_up(b.config.host_id) and b.link.bulk_up(a.config.host_id)
    b.config.set_host_perms(a.config.host_id, files=True)
    ba, bb = Board(), Board()
    a.link.clip = LinkClip(a.link, ba, tmp_path / "da", poll=0.02).start()
    b.link.clip = LinkClip(b.link, bb, tmp_path / "db", poll=0.02).start()
    on_control = []
    send = c.ch.send
    c.ch.send = lambda d: (on_control.append(d[0]), send(d))[1]
    s = next(iter(b.link.target.sessions.values()))
    tsend = s.ch.send
    s.ch.send = lambda d: (on_control.append(d[0]), tsend(d))[1]
    f = tmp_path / "big.bin"
    f.write_bytes(bytes(range(256)) * 40_000)                     # 10 MB
    a.link.clip.offer("files", [str(f)])
    assert wait(lambda: bb.files, 10)
    assert bb.files[0].read_bytes() == f.read_bytes()
    assert wire.M_DATA not in on_control and wire.L_CLIP not in on_control and wire.L_CLIP_GET not in on_control


def test_keys_do_not_wait_behind_a_file(two, tmp_path):
    a, b, ia, ib = two
    c = ready(a, b)
    assert wait(lambda: c.bulk is not None)
    b.config.set_host_perms(a.config.host_id, files=True)
    a.link.clip = LinkClip(a.link, Board(), tmp_path / "da", poll=0.02).start()
    bb = Board()
    b.link.clip = LinkClip(b.link, bb, tmp_path / "db", poll=0.02).start()
    f = tmp_path / "huge.bin"
    f.write_bytes(b"\x5a" * (60 * 1024 * 1024))
    c.enter(wire.EDGE_LEFT, 0.5)
    assert wait(lambda: b.link.target.active is not None)
    a.link.clip.offer("files", [str(f)])
    time.sleep(0.15)                                                # the transfer is under way
    worst = 0.0
    for i in range(10):
        t0 = time.perf_counter()
        c.key(0x1E, True)
        assert wait(lambda: 0x1E in ib.keys, 2)
        c.key(0x1E, False)
        assert wait(lambda: 0x1E not in ib.keys, 2)
        worst = max(worst, time.perf_counter() - t0)
    assert worst < 0.25, worst
    assert wait(lambda: bb.files, 30)


def test_bulk_needs_a_live_session_of_the_same_laptop(two):
    a, b, _, _ = two
    c = ready(a, b)
    sid = int(c.welcome["sid"])
    from syncpad.link import connect_bulk
    with pytest.raises((OSError, wire.WireError, ValueError)):
        connect_bulk(a.config, b.config.host_id, "127.0.0.1", b.port, sid ^ 1).recv()


# ======================================================================== rich clipboard
class RichBoard(Board):
    """A clipboard with html/images and delayed rendering, like linkboard.WinBoard."""

    def __init__(self):
        super().__init__()
        self.snap = None
        self.delayed = None

    def get(self):
        return self.snap

    def copy(self, **snap):
        self.snap, self.n = snap, self.n + 1

    def set_delayed(self, formats, render, eager=None):
        self.delayed = (list(formats), render, dict(eager or {}))
        self.value = (eager or {}).get("text")
        self.n += 1


def _png(w=40, h=30):
    from PIL import Image
    im = Image.new("RGB", (w, h), (200, 242, 80))
    im.putpixel((3, 4), (1, 2, 3))
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


def test_html_and_image_are_promised_and_fetched_on_paste(two, tmp_path):
    a, b, _, _ = two
    ready(a, b)
    ba, bb = RichBoard(), RichBoard()
    a.link.clip = LinkClip(a.link, ba, tmp_path / "da", poll=0.02).start()
    b.link.clip = LinkClip(b.link, bb, tmp_path / "db", poll=0.02).start()
    html = b"Version:0.9\r\nStartHTML:0\r\n<html><body><!--StartFragment--><b>hi</b><!--EndFragment--></body></html>"
    dib = png_to_dib(_png())
    ba.copy(text="hi", html=html, image=("dib", dib))
    assert wait(lambda: bb.delayed is not None)
    fmts, render, eager = bb.delayed
    assert fmts == ["text", "html", "image"] and eager == {"text": "hi"} and bb.value == "hi"
    assert render("html") == html                                  # fetched only now
    png = render("image")
    from PIL import Image
    im = Image.open(io.BytesIO(png))
    assert im.size == (40, 30) and im.getpixel((3, 4))[:3] == (1, 2, 3)
    assert ba.n == 1                                               # no echo back to A


def test_big_text_is_delayed_small_text_is_eager(two, tmp_path):
    a, b, _, _ = two
    ready(a, b)
    ba, bb = RichBoard(), RichBoard()
    a.link.clip = LinkClip(a.link, ba, tmp_path / "da", poll=0.02).start()
    b.link.clip = LinkClip(b.link, bb, tmp_path / "db", poll=0.02).start()
    ba.copy(text="small")
    assert wait(lambda: bb.value == "small") and bb.delayed is None
    big = "é" * 900_000                                             # 1.8 MB as UTF-8
    ba.copy(text=big)
    assert wait(lambda: bb.delayed is not None)
    fmts, render, eager = bb.delayed
    assert fmts == ["text"] and not eager
    assert render("text").decode("utf-8") == big


def test_fetch_of_a_gone_offer_fails_fast(two, tmp_path):
    a, b, _, _ = two
    ready(a, b)
    a.link.clip = LinkClip(a.link, RichBoard(), tmp_path / "da", poll=0.02).start()
    b.link.clip = LinkClip(b.link, RichBoard(), tmp_path / "db", poll=0.02).start()
    t0 = time.monotonic()
    assert b.link.clip.fetch_blob(a.config.host_id, "zzzzzz", "html") is None
    assert time.monotonic() - t0 < 2


def test_dib_png_round_trip():
    png = _png(17, 9)
    back = dib_to_png(png_to_dib(png))
    from PIL import Image
    a, b = Image.open(io.BytesIO(png)).convert("RGB"), Image.open(io.BytesIO(back)).convert("RGB")
    assert a.size == b.size and a.tobytes() == b.tobytes()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows clipboard")
def test_real_clipboard_delayed_rendering_round_trip():
    """On this machine's clipboard: promises are rendered when read. The clipboard is restored."""
    from syncpad.linkboard import WinBoard
    from syncpad import winclip
    wb = WinBoard()
    saved = wb.get()
    try:
        asked = []
        html = b"Version:0.9\r\nStartHTML:0\r\n<b>x</b>"
        png = _png(8, 8)
        data = {"html": html, "image": png, "text": "delayed text ✓".encode("utf-8")}

        def render(fmt):
            asked.append(fmt)
            return data[fmt]
        assert wb.set_delayed(["text", "html", "image"], render)
        assert wb.owned()
        assert not asked
        got = {}
        t = threading.Thread(target=lambda: got.__setitem__("t", winclip.get_text()))
        t.start()
        t.join(10)
        assert got["t"] == "delayed text ✓" and asked == ["text"]
        snap = {}
        t = threading.Thread(target=lambda: snap.update(wb.get() or {}))
        t.start()
        t.join(10)
        assert snap["html"] == html and snap["image"] == ("png", png)
        eager = wb.set_delayed(["text", "image"], render, {"text": "now"})
        assert eager
        t = threading.Thread(target=lambda: got.__setitem__("t2", winclip.get_text()))
        t.start()
        t.join(10)
        assert got["t2"] == "now"
    finally:
        _restore(wb, saved)


def _restore(wb, saved):
    if not saved:
        wb.set_text("")
    elif saved.get("files"):
        wb.set_files(saved["files"])
    else:
        items = []
        from syncpad.linkboard import CF_DIB, CF_UNICODETEXT
        if saved.get("text"):
            items.append((CF_UNICODETEXT, saved["text"].encode("utf-16-le") + b"\0\0"))
        if saved.get("html"):
            items.append((wb.cf_html, saved["html"] + b"\0"))
        if saved.get("image"):
            kind, raw = saved["image"]
            items.append((wb.cf_png, raw) if kind == "png" else (CF_DIB, raw))
        wb._set(items)


# ======================================================================== drag across the edge
class FakeNative(NullNative):
    def __init__(self, folder):
        self.folder = folder
        self.shown, self.progress, self.done, self.hidden = [], [], [], 0
        self.up = None
        self.at = (100, 100)

    def start(self, on_enter, on_leave, on_drop):
        self.enter, self.leave, self.drop = on_enter, on_leave, on_drop

    def ghost_show(self, title, sub, count):
        self.shown.append((title, sub, count))

    def ghost_progress(self, frac, sub):
        self.progress.append(frac)

    def ghost_done(self, text, ok=True):
        self.done.append((text, ok))

    def ghost_hide(self):
        self.hidden += 1

    def watch_up(self, cb):
        self.up = cb

    def cursor(self):
        return self.at

    def folder_at(self, x, y):
        return str(self.folder)


def _drag_pair(a, b, tmp_path):
    na, nb = FakeNative(tmp_path / "A-folder"), FakeNative(tmp_path / "B-folder")
    a.link.clip = LinkClip(a.link, Board(), tmp_path / "da", poll=0.02).start()
    b.link.clip = LinkClip(b.link, Board(), tmp_path / "db", poll=0.02).start()
    a.link.drag = DragManager(a.link, na).start()
    b.link.drag = DragManager(b.link, nb).start()
    return na, nb


def test_drag_files_from_a_to_b(two, tmp_path):
    a, b, ia, ib = two
    c = ready(a, b)
    b.config.set_host_perms(a.config.host_id, files="ask")
    na, nb = _drag_pair(a, b, tmp_path)
    f1, f2 = tmp_path / "one.txt", tmp_path / "two.bin"
    f1.write_text("first")
    f2.write_bytes(bytes(range(256)) * 9000)
    na.enter([str(f1), str(f2)])                    # Explorer drag reaches A's edge strip
    assert a.link.connect(b.config.host_id.hex())   # the cursor crosses
    assert wait(lambda: nb.shown)
    assert nb.shown[0] == ("2 files", "2.2 MB", 2)
    assert wait(lambda: b.link.target.active is not None)
    na.drop()                                       # the person lets go: A's drag lands on the strip
    assert wait(lambda: nb.done, 5)
    assert nb.done[-1][1] and "2 files" in nb.done[-1][0]
    got = tmp_path / "B-folder"
    assert (got / "one.txt").read_text() == "first" and (got / "two.bin").read_bytes() == f2.read_bytes()
    assert nb.progress and nb.progress[-1] == 1.0
    assert not list((tmp_path / "db").glob("*")) if (tmp_path / "db").exists() else True


def test_drag_files_back_from_b_to_a(two, tmp_path):
    a, b, ia, ib = two
    c = ready(a, b)
    a.config.set_host_perms(b.config.host_id, files=True)
    na, nb = _drag_pair(a, b, tmp_path)
    f = tmp_path / "photo.jpg"
    f.write_bytes(b"\xff\xd8" + b"j" * 5000)
    c.enter(wire.EDGE_LEFT, 0.5)
    assert wait(lambda: b.link.target.active is not None)
    nb.enter([str(f)])                              # a drag on B reaches B's edge strip
    s = b.link.target.active
    b.link.target._edge_out(s)                      # B is about to send L_EDGE
    nb.drop()                                       # crossing back released B's button: ignored there
    assert wait(lambda: na.shown) and na.up is not None
    assert not nb.done and not na.done
    na.up()                                         # the person lets go on A
    assert wait(lambda: na.done, 5) and na.done[-1][1]
    assert (tmp_path / "A-folder" / "photo.jpg").read_bytes() == f.read_bytes()


def test_drag_refused_when_files_are_off(two, tmp_path):
    a, b, _, _ = two
    ready(a, b)
    b.config.set_host_perms(a.config.host_id, files=False)
    na, nb = _drag_pair(a, b, tmp_path)
    f = tmp_path / "x.txt"
    f.write_text("x")
    na.enter([str(f)])
    a.link.connect(b.config.host_id.hex())
    time.sleep(0.3)
    assert not nb.shown
    # and a forged fetch of a file this laptop never offered gets nothing
    assert b.link.clip.fetch(a.config.host_id, "abcdef") is None


def test_drag_cancelled_when_the_cursor_comes_back_first(two, tmp_path):
    a, b, _, _ = two
    ready(a, b)
    b.config.set_host_perms(a.config.host_id, files=True)
    na, nb = _drag_pair(a, b, tmp_path)
    f = tmp_path / "x.txt"
    f.write_text("x")
    na.enter([str(f)])
    a.link.connect(b.config.host_id.hex())
    assert wait(lambda: nb.shown)
    na.leave()                                      # the drag left A's strip without a drop
    assert wait(lambda: nb.hidden)
    assert not nb.done and not list((tmp_path / "B-folder").glob("*")) if (tmp_path / "B-folder").exists() else True


def test_stale_strip_list_does_not_go_along(two, tmp_path, monkeypatch):
    a, b, _, _ = two
    ready(a, b)
    b.config.set_host_perms(a.config.host_id, files=True)
    na, nb = _drag_pair(a, b, tmp_path)
    f = tmp_path / "x.txt"
    f.write_text("x")
    na.enter([str(f)])
    a.link.drag.over = (a.link.drag.over[0], time.monotonic() - 10)
    a.link.connect(b.config.host_id.hex())
    time.sleep(0.3)
    assert not nb.shown


@pytest.mark.skipif(sys.platform != "win32", reason="OLE")
def test_drop_target_reads_hdrop_through_com(tmp_path):
    """The hand-built IDropTarget, called through its vtable with a real IDataObject."""
    import ctypes
    from syncpad import windrag
    from syncpad.linkboard import WinBoard
    f = tmp_path / "dragged.txt"
    f.write_text("x")
    wb = WinBoard()
    saved = wb.get()
    seen = []
    try:
        assert wb.set_files([str(f)])
        windrag.ole32.OleInitialize(None)
        obj = ctypes.c_void_p()
        windrag.ole32.OleGetClipboard.argtypes = (ctypes.POINTER(ctypes.c_void_p),)
        assert windrag.ole32.OleGetClipboard(ctypes.byref(obj)) == 0
        t = windrag._DropTarget(lambda files: seen.append(files), lambda: seen.append("leave"),
                                lambda: seen.append("drop"))
        eff = ctypes.c_ulong(7)
        lp = ctypes.POINTER(ctypes.c_ulong)
        windrag._vcall(t.ptr, 3, windrag.HRESULT, (ctypes.c_void_p, obj.value), (ctypes.c_ulong, 1),
                       (ctypes.c_uint64, 0), (lp, ctypes.byref(eff)))
        assert seen[0] == [str(f)] and eff.value == windrag.DROPEFFECT_COPY
        windrag._vcall(t.ptr, 6, windrag.HRESULT, (ctypes.c_void_p, obj.value), (ctypes.c_ulong, 0),
                       (ctypes.c_uint64, 0), (lp, ctypes.byref(eff)))
        assert seen[-1] == "drop" and eff.value == windrag.DROPEFFECT_NONE
        windrag._release(obj.value)
    finally:
        _restore(wb, saved)


def test_folder_choice_desktop_fallback():
    from syncpad import windrag
    if sys.platform != "win32":
        pytest.skip("Windows")
    assert windrag.url_to_path("file:///C:/Users/x/My%20Docs") == "C:\\Users\\x\\My Docs"
    assert windrag.url_to_path("file://srv/share/a") == "\\\\srv\\share\\a"
    assert windrag.url_to_path("::{20D04FE0}") is None
    assert windrag.edge_strips([(0, 0, 100, 50), (100, 0, 100, 50)]) == [
        (0, 0, 2, 50), (0, 0, 100, 2), (0, 48, 100, 2), (198, 0, 2, 50), (100, 0, 100, 2), (100, 48, 100, 2)]
    img = windrag.render_card("a.txt", "1 KB", 1, 1.0, 0.5, "copy", appear=0.5)
    assert img.mode == "RGBA" and img.getchannel("A").getextrema()[1] > 0
