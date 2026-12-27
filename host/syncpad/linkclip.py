"""Clipboard and file transfer between linked laptops. See docs/PROTOCOL.md, Link clipboard.

A copy sends an offer (L_CLIP) naming the formats it has: text, html, image, files. Text up to 1 MB
rides along; everything else is fetched with L_CLIP_GET only when it is needed. On Windows the
receiver puts html, images and big text on its clipboard with delayed rendering, so the bytes cross
only when something actually pastes. All of this goes on the session's bulk stream (link.py), never
in front of keys. Files land in %TEMP%/SyncPad/drop (clipboard) or in a chosen folder (drag).
"""
import hashlib
import io
import json
import os
import secrets
import struct
import tempfile
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import clipnote
from .wire import L_CLIP, L_CLIP_GET, M_DATA, WireError

EAGER = 1_000_000            # text this size or less is sent with the offer
MAX_TEXT = 3_000_000         # fits a 4 MiB frame as JSON
MAX_BLOB = 64 * 1024 * 1024  # html or image bytes
AUTO_FILES = 64 * 1024 * 1024
CHUNK = 256 * 1024           # bulk stream frames; keys use the other stream
SLOW_CHUNK = 16 * 1024       # when only the control stream is up
DATA_HEAD = struct.Struct(">B6sH")   # M_DATA, offer id, index: a file, or one of BLOB
BLOB = {"text": 0xFF01, "html": 0xFF02, "image": 0xFF03}
BLOB_FMT = {v: k for k, v in BLOB.items()}
KEEP_OFFERS = 8              # this laptop's newest offers that can still be fetched
FETCH_WAIT = 10.0            # a paste waits this long for the other laptop
KEEP_PENDING = 32            # other laptops' newest offers that can still be fetched here
QUIET = 30.0                 # files stop arriving for this long: give up
STALL = 8.0                  # ... for this long: ask for the rest again (only from laptops that can go on)
RESUME = 120.0               # a laptop that left has this long to come back before its files are given up
SMALL = 1024 * 1024          # files up to this size are read ahead, several at once (READERS)
READERS = 8                  # Windows looks a file over when it is first read, ~10 ms each: too slow one by one
MAX_FILES = 5000             # in one go, folders included


def drop_dir() -> Path:
    return Path(os.environ.get("TEMP", tempfile.gettempdir())) / "SyncPad" / "drop"


def WinClipboard():
    """The real clipboard (linkboard.WinBoard): text, html, images, files, delayed rendering."""
    from .linkboard import WinBoard
    return WinBoard()


def dib_to_png(dib: bytes) -> bytes:
    """CF_DIB (a BMP without its 14-byte file header) to PNG."""
    from PIL import Image
    hsize = struct.unpack_from("<I", dib, 0)[0]
    bits = struct.unpack_from("<H", dib, 14)[0]
    comp = struct.unpack_from("<I", dib, 16)[0]
    used = struct.unpack_from("<I", dib, 32)[0] if hsize >= 36 else 0
    colors = used or (1 << bits if bits <= 8 else 0)
    masks = 12 if comp == 3 and hsize == 40 else 0          # BI_BITFIELDS after a v1 header
    off = 14 + hsize + masks + colors * 4
    bmp = b"BM" + struct.pack("<IHHI", 14 + len(dib), 0, 0, off) + dib
    im = Image.open(io.BytesIO(bmp))
    im.load()
    if bits == 32 and im.mode in ("RGB", "RGBX"):
        im = im.convert("RGB")
    out = io.BytesIO()
    im.save(out, "PNG", optimize=False, compress_level=3)
    return out.getvalue()


def png_to_dib(png: bytes) -> bytes:
    from PIL import Image
    im = Image.open(io.BytesIO(png))
    im = im.convert("RGB")
    out = io.BytesIO()
    im.save(out, "BMP")
    return out.getvalue()[14:]


def snapshot_of(got):
    """board.get() may give a dict or the older ("text"|"files", value) pair."""
    if not got:
        return None
    if isinstance(got, dict):
        return {k: v for k, v in got.items() if v} or None
    kind, value = got
    return {kind: value} if value else None


class _Blob:
    def __init__(self):
        self.buf = io.BytesIO()
        self.ev = threading.Event()
        self.ok = False


class Cancelled(Exception):
    pass


def clean_dir(value) -> tuple:
    """The folders above a file, as another laptop named them: safe names only, never out of the target."""
    from .server import safe_name
    return tuple(safe_name(p) for p in str(value or "").replace("\\", "/").split("/") if p.strip())[:40]


class LinkClip:
    """link: a link.Link (or anything with config, connected_peers(), send_to(id, data))."""

    def __init__(self, link, board=None, folder=None, poll=0.3):
        self.link, self.board = link, board if board is not None else WinClipboard()
        self.folder = Path(folder) if folder else drop_dir()
        self.poll = poll
        self.on_ask = lambda peer_id, offer: False        # files: "ask" permission; UI answers True to fetch
        self.on_event = lambda s: None
        self._offers = OrderedDict()   # id -> (kind "clip"|"drag", snapshot) of this laptop's offers
        self._seq = None
        self._stop = False
        self._news = None              # clipnote's event, when the board has one; else it is asked every `poll` seconds
        self._pending = {}             # (peer, id) -> offer from that laptop
        self._incoming = {}            # (peer, id, i) -> [file, path, got, size, name, job]
        self._jobs = {}                # (peer, id) -> file job
        self._blobs = {}               # (peer, id, fmt) -> _Blob
        self._runs = {}                # (peer, id) -> the newest run asked for; older ones stop
        self.sending = {}              # (peer, id) -> server.Transfer, for the window
        self._closers = ThreadPoolExecutor(8, "syncpad-link-file")      # closing and naming a file takes Windows ~10 ms
        self._lock = threading.Lock()

    def start(self):
        try:
            self._seq = self.board.seq()
        except OSError:
            self._seq = None
        if hasattr(self.board, "changes"):
            self._news = self.board.changes()
        threading.Thread(target=self._loop, daemon=True, name="syncpad-link-clip").start()
        return self

    def stop(self):
        self._stop = True
        if self._news is not None:
            clipnote.forget(self._news)
            self._news.set()

    def _allowed(self, peer_id, what="clipboard"):
        st = self.link.config.settings
        if what == "clipboard" and not st.get("link_clip", True):
            return False
        if what == "files" and not st.get("link_files", True):
            return False
        return bool(self.link.config.host_perms(peer_id).get(what))

    def _send(self, peer, data):
        return self.link.send_to(peer, data)

    def _chunk(self, peer):
        up = getattr(self.link, "bulk_up", None)
        return CHUNK if up is None or up(peer) else SLOW_CHUNK

    # ---- local copies
    def _loop(self):
        while not self._stop:
            if self._news is None:
                time.sleep(self.poll)
            else:
                clipnote.wait(self._news)
                if self._stop:
                    return
            try:
                n = self.board.seq()
            except OSError:
                continue
            if n == self._seq:
                continue
            self._seq = n
            try:
                if getattr(self.board, "owned", lambda: False)():
                    continue                        # our own delayed data, from the other laptop
                with clipnote.turn:
                    got = snapshot_of(self.board.get())
            except OSError:
                got = None
            if got:
                try:
                    self.offer_snapshot(got)
                except Exception:                   # one odd copy must not end clipboard sharing
                    pass

    def offer(self, kind, value):
        """Tells every connected laptop allowed the clipboard about a new copy here."""
        return self.offer_snapshot({kind: value})

    def _remember(self, kind, snap):
        oid = secrets.token_hex(3)
        with self._lock:
            self._offers[oid] = (kind, snap)
            old = [k for k, v in self._offers.items() if v[0] != "send"]       # one being sent stays until it is through
            for k in old[:-KEEP_OFFERS]:
                del self._offers[k]
        return oid

    def forget_offer(self, oid):
        with self._lock:
            self._offers.pop(oid, None)

    def describe(self, oid, snap):
        """The offer JSON for a snapshot."""
        m = {"id": oid, "formats": []}
        if snap.get("files"):
            m["formats"], m["files"] = ["files"], []
            dirs = snap.get("dirs") or [""] * len(snap["files"])
            for p, d in zip([Path(p) for p in snap["files"]], dirs):
                try:
                    size = p.stat().st_size
                except OSError:                     # gone since it was copied; fetching it fails cleanly
                    size = 0
                m["files"].append({"name": p.name, "size": size, **({"dir": d} if d else {})})
            m["size"] = sum(f["size"] for f in m["files"])
            return m
        sizes = {}
        if snap.get("text"):
            raw = snap["text"].encode("utf-8")
            m["formats"].append("text")
            m["size"], m["hash"] = len(raw), hashlib.sha256(raw).hexdigest()[:16]
            if len(raw) <= EAGER:
                m["text"] = snap["text"]
        if snap.get("html"):
            m["formats"].append("html")
            sizes["html"] = len(snap["html"])
        if snap.get("image"):
            m["formats"].append("image")
            img = snap["image"]
            sizes["image"] = len(img[1] if isinstance(img, tuple) else img)
        if sizes:
            m["sizes"] = sizes
        return m

    def offer_snapshot(self, snap):
        oid = self._remember("clip", snap)
        data = bytes([L_CLIP]) + json.dumps(self.describe(oid, snap)).encode()
        for peer in self.link.connected_peers():
            if self._allowed(peer):
                self._send(peer, data)
        return oid

    def offer_to(self, peer, snap) -> bool:
        """One entry of the clipboard history to one laptop, which puts it on its clipboard."""
        if peer not in self.link.connected_peers() or not self._allowed(peer):
            return False
        return self._send(peer, bytes([L_CLIP]) + json.dumps(self.describe(self._remember("clip", snap), snap)).encode()) is not False

    def register_files(self, paths, dirs=None, kind="drag"):
        """A drag: these files may be fetched by id (L_CLIP_GET fmt files) without a clipboard offer.
        dirs: for each file the folders it goes in; kind "send": kept until forget_offer()."""
        oid = self._remember(kind, {"files": [str(p) for p in paths], "dirs": dirs})
        with self._lock:
            kind, snap = self._offers[oid]
        m = self.describe(oid, snap)
        snap["sizes"] = [f["size"] for f in m["files"]]
        return oid, m

    # ---- messages from a laptop
    def on_message(self, peer_id, data, reply):
        t = data[0]
        try:
            if t == L_CLIP:
                self._offer_in(peer_id, json.loads(data[1:]), reply)
            elif t == L_CLIP_GET:
                self._get(peer_id, json.loads(data[1:]), reply)
            elif t == M_DATA:
                self._data(peer_id, data)
        except (ValueError, KeyError, TypeError, OSError, struct.error):
            pass

    def _mark_own(self):
        try:
            self._seq = self.board.seq()      # our own write must not echo back
        except OSError:
            pass

    def _put_text(self, s):
        self.board.set_text(s)
        self._mark_own()

    def _offer_in(self, peer, m, reply):
        if not isinstance(m, dict):
            return
        oid = str(m.get("id", ""))[:6]
        if m.get("end"):                    # a file or blob finished
            if "fmt" in m:
                self._blob_end(peer, oid, str(m["fmt"]), bool(m.get("ok", True)), m.get("hash"))
            else:
                self._file_end(peer, oid, int(m.get("i", 0)))
            return
        if "data" in m:                     # big text, older peers
            b = self._blobs.get((peer, oid, "text"))
            if b is not None:
                b.buf.write(str(m["data"])[:MAX_TEXT].encode("utf-8"))
                b.ok = True
                b.ev.set()
            elif self._allowed(peer):
                self._put_text(str(m["data"])[:MAX_TEXT])
            return
        fmts = [f for f in m.get("formats", []) if f in ("text", "html", "image", "files")]
        if "files" in fmts:
            if not self._allowed(peer) or not self._allowed(peer, "files"):
                return
            self.keep(peer, oid, m)
            ask = self.link.config.host_perms(peer).get("files") is not True
            if not ask and int(m.get("size", 0)) > AUTO_FILES:
                getattr(self.link, "on_notice", lambda s: None)("Copied files over 64 MB don't cross by themselves. Drag them over instead")
                return
            # On its own thread: the answer may take a minute, and keys share this one.
            threading.Thread(target=self._files_in, args=(peer, oid, m, ask), daemon=True).start()
            return
        if not fmts or not self._allowed(peer):
            return
        self.keep(peer, oid, m)
        hist = getattr(getattr(self.link, "server", None), "hist", None)
        if hist is not None:
            hist.from_laptop(self, peer, oid, m)
        eager = {"text": str(m["text"])} if "text" in m else {}
        lazy = [f for f in fmts if f not in eager]
        delayed = getattr(self.board, "set_delayed", None)
        if not lazy:
            self._put_text(eager["text"])
        elif delayed is not None:
            delayed(fmts, lambda fmt: self.fetch_blob(peer, oid, fmt), eager)
            self._mark_own()
        elif "text" in fmts:                # no delayed rendering here: fetch big text now
            if "text" in eager:
                self._put_text(eager["text"])
            elif int(m.get("size", 0)) <= MAX_TEXT:
                def get():
                    raw = self.fetch_blob(peer, oid, "text")
                    if raw is not None:
                        self._put_text(raw.decode("utf-8", "replace"))
                threading.Thread(target=get, daemon=True).start()

    def keep(self, peer, oid, m):
        with self._lock:
            self._pending.pop((peer, oid), None)
            self._pending[(peer, oid)] = m
            while len(self._pending) > KEEP_PENDING:
                self._pending.pop(next(iter(self._pending)))

    def _files_in(self, peer, oid, m, ask):
        try:
            if not ask or self.on_ask(peer.hex(), m):
                self.fetch(peer, oid)
        except (OSError, ValueError, TypeError):
            pass

    def _there(self, peer):
        fn = getattr(self.link, "connected_peers", None)
        return fn is None or peer in fn()

    def fetch_blob(self, peer, oid, fmt, timeout=FETCH_WAIT):
        """The bytes of one format of that laptop's offer (text as UTF-8), or None. Blocks."""
        peer = bytes.fromhex(peer) if isinstance(peer, str) else peer
        with self._lock:
            b = self._blobs.get((peer, oid, fmt))
            mine = b is None                # a paste and the history may want the same one: it crosses once
            if mine:
                b = self._blobs[(peer, oid, fmt)] = _Blob()
        try:
            if mine and not self._send(peer, bytes([L_CLIP_GET]) + json.dumps({"id": oid, "fmt": fmt}).encode()):
                b.ev.set()
                return None
            if not b.ev.wait(timeout) or not b.ok:
                return None
            return b.buf.getvalue()
        finally:
            if mine:
                with self._lock:
                    self._blobs.pop((peer, oid, fmt), None)

    def _blob_end(self, peer, oid, fmt, ok, digest=None):
        b = self._blobs.get((peer, oid, fmt))
        if b is not None:       # a part lost with a broken stream, or of an earlier paste that gave up: nothing rather than damaged
            b.ok = ok and (digest is None or hashlib.sha256(b.buf.getvalue()).hexdigest() == digest)
            b.ev.set()

    # ---- files in
    def _resumes(self, peer):
        fn = getattr(self.link, "caps_of", None)
        return fn is not None and "resume" in fn(peer)

    def _ask_files(self, peer, oid, job):
        """Asks for what is still missing. A laptop that can go on where it stopped gets a new run id for it:
        its data carries that id, so anything late from before the connection broke is recognised and dropped."""
        if not job["resumes"]:
            return self._send(peer, bytes([L_CLIP_GET]) + json.dumps({"id": oid, "fmt": "files"}).encode()) is not False
        run = secrets.token_hex(3)
        with job["lock"], self._lock:
            for i, st in enumerate(job["files"]):
                self._incoming.pop((peer, job["run"], i), None)
                if not st[6]:
                    self._incoming[(peer, run, i)] = st
            job["run"], job["rx"] = run, time.monotonic()
            want = {str(i): st[2] for i, st in enumerate(job["files"]) if not st[6]}
        return self._send(peer, bytes([L_CLIP_GET]) + json.dumps({"id": oid, "fmt": "files", "run": run, "from": want}).encode()) is not False

    def fetch(self, peer, oid, timeout=None, folder=None, clipboard=True, on_progress=None, cancelled=lambda: False):
        """Fetches an offer's files into folder (default: the drop folder). Paths or None.

        clipboard: put them on this clipboard as files. on_progress(done bytes, total bytes).
        Goes on where it stopped when the connection breaks and comes back. Raises Cancelled."""
        peer = bytes.fromhex(peer) if isinstance(peer, str) else peer
        dest = Path(folder) if folder else self.folder
        with self._lock:
            m = self._pending.get((peer, oid))
            if m is None or not m.get("files"):
                return None
            files = [(str(f.get("name", "file")), max(0, int(f.get("size", 0) or 0)), clean_dir(f.get("dir"))) for f in m["files"]]
            job = {"ev": threading.Event(), "paths": [None] * len(files), "dest": dest, "tops": {}, "lock": threading.Lock(),
                   "resumes": self._resumes(peer), "run": oid, "files": [],
                   "total": sum(f[1] for f in files), "done": 0, "cb": on_progress, "t": 0.0, "rx": time.monotonic()}
            self._jobs[(peer, oid)] = job
        ok = stopped = False
        try:
            dest.mkdir(parents=True, exist_ok=True)
            for i, (name, size, sub) in enumerate(files):
                # the file (opened when its first bytes come), its path, bytes so far, size, name, job, finished, folders
                st = [None, dest / f".{secrets.token_hex(6)}.syncpad-part", 0, size, name, job, False, sub]
                job["files"].append(st)
                with self._lock:
                    self._incoming[(peer, oid, i)] = st
            if self._ask_files(peer, oid, job):
                began, asked, gone, seen = time.monotonic(), time.monotonic(), None, 0
                while not (ok := job["ev"].wait(0.25)):
                    now = time.monotonic()
                    if cancelled():
                        stopped = True
                        break
                    if self.link.config.host_perms(peer).get("files") is False:      # turned off meanwhile
                        self._send(peer, bytes([L_CLIP_GET]) + json.dumps({"id": oid, "fmt": "files", "stop": True}).encode())
                        break
                    if timeout and now - began > timeout:
                        break
                    if job["done"] != seen:
                        seen, asked = job["done"], now
                    if not self._there(peer):
                        gone = gone or now
                        if now - gone > (RESUME if job["resumes"] else 5.0):
                            break             # the laptop left and did not come back
                    elif job["resumes"] and (gone or now - max(job["rx"], asked) > STALL):
                        if not gone and now - max(job["rx"], began) > QUIET + STALL:
                            break             # it is there, and asking again did not help
                        rx, asked = now if gone else job["rx"], now
                        gone = None
                        self._ask_files(peer, oid, job)
                        job["rx"] = rx
                    elif gone is None and now - job["rx"] > QUIET:
                        break
        finally:
            with job["lock"], self._lock:
                self._jobs.pop((peer, oid), None)
                for k in [k for k, st in self._incoming.items() if st[5] is job]:
                    del self._incoming[k]
                stale = [st for st in job["files"] if not st[6]]
            for st in stale:                  # not finished: drop the halves
                if st[0]:
                    st[0].close()
                st[1].unlink(missing_ok=True)
        if stopped:
            self._send(peer, bytes([L_CLIP_GET]) + json.dumps({"id": oid, "fmt": "files", "stop": True}).encode())
            raise Cancelled
        if not ok:
            return None
        paths = job["paths"]
        if paths and all(paths):
            if clipboard:
                try:
                    self.board.set_files(paths)
                    self._mark_own()
                except (OSError, AttributeError):
                    pass
                self.on_event(f"Copied {len(paths)} file{'s' if len(paths) != 1 else ''} from the other laptop")
            return paths
        return None

    def _data(self, peer, data):
        _, oid, i = DATA_HEAD.unpack_from(data)
        oid = oid.decode("ascii", "replace")
        chunk = data[DATA_HEAD.size:]
        if i in BLOB_FMT:
            b = self._blobs.get((peer, oid, BLOB_FMT[i]))
            if b is not None and b.buf.tell() + len(chunk) <= MAX_BLOB:
                b.buf.write(chunk)
            return
        with self._lock:
            st = self._incoming.get((peer, oid, i))
        if st is None:
            return
        job = st[5]
        with job["lock"]:
            if self._incoming.get((peer, oid, i)) is not st or st[2] + len(chunk) > st[3]:
                return                        # asked for again meanwhile, or more than was offered
            try:
                if st[0] is None:
                    st[0] = open(st[1], "wb")
                st[0].write(chunk)
            except OSError:                   # the disk is full, the folder is gone
                job["paths"][i] = ""
                job["ev"].set()
                return
            st[2] += len(chunk)
            job["done"] += len(chunk)
        job["rx"] = time.monotonic()
        now = time.monotonic()
        if job["cb"] and (now - job["t"] > 0.05 or job["done"] >= job["total"]):
            job["t"] = now
            try:
                job["cb"](job["done"], job["total"])
            except Exception:
                pass

    def _file_end(self, peer, oid, i):
        with self._lock:
            st = self._incoming.pop((peer, oid, i), None)
            if st is not None:
                st[6] = True
        if st is not None:
            st[5]["rx"] = time.monotonic()
            self._closers.submit(self._finish, st, i)

    @staticmethod
    def _folder(job, sub):
        """Where a file of a sent folder goes. The folder itself is new each time, never mixed into an old one."""
        if not sub:
            return job["dest"]
        with job["lock"]:
            top = job["tops"].get(sub[0])
            n = 0
            while top is None:
                top = job["dest"] / (sub[0] if not n else f"{sub[0]} ({n})")
                try:
                    top.mkdir()
                except FileExistsError:
                    top, n = None, n + 1
                    if n > 999:
                        raise
            job["tops"][sub[0]] = top
        to = top.joinpath(*sub[1:])
        to.mkdir(parents=True, exist_ok=True)
        return to

    def _finish(self, st, i):
        from .server import Server, safe_name
        f, part, got, size, name, job, _, sub = st
        path = None
        try:
            if f:
                f.close()
            elif got == size:
                part.touch()                  # an empty file
            if got == size:
                path = Server._place(part, self._folder(job, sub), safe_name(name))
        except OSError:
            path = None
        if path is None:
            try:
                part.unlink(missing_ok=True)
            except OSError:
                pass
        with self._lock:
            job["paths"][i] = path or ""
            if all(p is not None for p in job["paths"]):
                job["ev"].set()

    # ---- serving this laptop's offers
    def _get(self, peer, m, reply):
        oid, fmt = str(m.get("id", "")), str(m.get("fmt", ""))
        with self._lock:
            mine = self._offers.get(oid)
        if not mine:
            if fmt in BLOB:
                reply(bytes([L_CLIP]) + json.dumps({"id": oid, "fmt": fmt, "end": True, "ok": False}).encode())
            return
        kind, snap = mine
        if kind in ("drag", "send"):
            if kind == "send" and (peer, oid) not in self.sending:
                return                              # these go to one laptop, not to whoever asks
            if fmt != "files" or self.link.config.host_perms(peer).get("files") is False:
                return
        elif not self._allowed(peer) or (fmt == "files" and not self._allowed(peer, "files")):
            return
        if fmt == "files" and (m.get("stop") or m.get("run")):
            with self._lock:
                self._runs[(peer, oid)] = run = str(m.get("run", ""))[:6]
            if len(run) == 6 and run.isascii() and isinstance(m.get("from"), dict) and snap.get("files"):
                threading.Thread(target=self._send_run, args=(peer, oid, run, snap, m["from"]), daemon=True, name="syncpad-link-send").start()
        elif fmt == "files" and snap.get("files"):
            threading.Thread(target=self._send_files, args=(peer, oid, snap["files"], reply), daemon=True).start()
        elif fmt in BLOB:
            threading.Thread(target=self._send_blob, args=(peer, oid, fmt, snap, reply), daemon=True).start()

    def _blob_bytes(self, fmt, snap):
        v = snap.get(fmt)
        if not v:
            return None
        if fmt == "text":
            return v.encode("utf-8")[:MAX_TEXT * 2]
        if fmt == "image" and isinstance(v, tuple):
            kind, raw = v
            if kind == "dib":
                png = dib_to_png(raw)
                snap["image"] = ("png", png)        # once
                return png
            return raw
        return bytes(v)

    def _send_blob(self, peer, oid, fmt, snap, reply):
        try:
            raw = self._blob_bytes(fmt, snap)
        except (OSError, ValueError, struct.error):
            raw = None
        ok = raw is not None and len(raw) <= MAX_BLOB
        if ok:
            step = self._chunk(peer)
            for at in range(0, len(raw), step):
                reply(DATA_HEAD.pack(M_DATA, oid.encode(), BLOB[fmt]) + raw[at:at + step])
        reply(bytes([L_CLIP]) + json.dumps({"id": oid, "fmt": fmt, "end": True, "ok": ok, **({"hash": hashlib.sha256(raw).hexdigest()} if ok else {})}).encode())

    def _send_run(self, peer, oid, run, snap, want):
        """The missing parts of the files, all on one stream: what arrives is then always a beginning without
        holes. If the stream breaks this ends, and the other laptop asks for the rest (fetch)."""
        t = self.sending.get((peer, oid))
        wanted = {int(i): max(0, int(at)) for i, at in want.items()}
        paths, stamps = snap["files"], snap.setdefault("stamps", {})
        sizes = snap.get("sizes") or [0] * len(paths)
        for _ in range(12):                        # just connected: the stream for files is up in a moment
            if getattr(self.link, "bulk_up", lambda p: True)(peer):
                break
            time.sleep(0.25)
        ch, step = self.link.stream_to(peer), self._chunk(peer)
        if ch is None:
            return
        if t is not None:
            t.state, t.done = "active", max(0, t.size - sum(sizes[i] - at for i, at in wanted.items() if i < len(paths)))

        def current():
            return self._runs.get((peer, oid)) == run and not (t is not None and t.cancelled)
        order = [i for i in sorted(wanted) if i < len(paths)]
        ahead, readers = {}, ThreadPoolExecutor(READERS, "syncpad-link-read") if len(order) > 1 else None

        def opened(i):
            """The file, a small one already in memory, and what it was when it was opened."""
            f = open(paths[i], "rb")
            s = os.fstat(f.fileno())
            if s.st_size > SMALL:
                return f, s
            with f:
                return io.BytesIO(f.read()), s
        try:
            for at, i in enumerate(order):
                if readers:
                    for j in order[at:at + READERS * 2]:
                        if j not in ahead:
                            ahead[j] = readers.submit(opened, j)
                try:
                    f, s = ahead[i].result() if readers else opened(i)
                    ahead[i] = None
                    with f:
                        # Changed since the first part went: the halves would not fit together.
                        same = stamps.setdefault(i, (s.st_size, s.st_mtime_ns)) == (s.st_size, s.st_mtime_ns)
                        f.seek(wanted[i])
                        while same and (b := f.read(step)):
                            if not current():
                                return
                            ch.send(DATA_HEAD.pack(M_DATA, run.encode(), i) + b)
                            self.link.bulk_used(peer)
                            if t is not None:
                                t.done += len(b)
                            if step == SLOW_CHUNK:
                                time.sleep(0.0005)       # let control frames in
                except OSError:
                    if self.link.stream_to(peer) is not ch:
                        return                           # the stream, not the file
                ch.send(bytes([L_CLIP]) + json.dumps({"id": run, "i": i, "end": True}).encode())
        except (OSError, WireError):
            pass
        finally:
            if readers:
                readers.shutdown(cancel_futures=True)
                for got in ahead.values():               # stopped half way: what was read ahead is let go
                    if got is not None and not got.cancelled() and got.exception() is None:
                        got.result()[0].close()

    def _send_files(self, peer, oid, paths, reply):
        step = self._chunk(peer)
        t = self.sending.get((peer, oid))
        if t is not None:
            t.state = "active"
        for i, p in enumerate(paths):
            try:
                with open(p, "rb") as f:
                    while True:
                        b = f.read(step)
                        if not b:
                            break
                        if not self._there(peer):
                            return                   # nobody left to send to
                        if t is not None:
                            if t.cancelled:
                                return
                            t.done += len(b)
                        reply(DATA_HEAD.pack(M_DATA, oid.encode(), i) + b)
                        if step == SLOW_CHUNK and getattr(self.link, "current", None):
                            time.sleep(0.0005)       # let control frames in
            except OSError:
                pass
            reply(bytes([L_CLIP]) + json.dumps({"id": oid, "i": i, "end": True}).encode())
        if t is not None:
            t.state = "done"                             # a laptop from before "resume" does not say more
