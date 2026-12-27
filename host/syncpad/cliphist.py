"""Clipboard history: what was copied on this laptop, its phones and its linked laptops.

Kept in memory. It goes to disk only when the owner wants it to stay after a restart, and for pinned
entries; then encrypted for this Windows account (DPAPI), in the settings folder's "clips" folder.
What a password manager marks as secret, and SyncPad's own pairing links and codes, never get in.

Everything that records is called from threads that must not wait (the clipboard watcher, a phone's
control channel, a laptop link), so it only queues; one worker thread does the work.
"""
import base64
import hashlib
import io
import json
import queue
import re
import secrets
import struct
import threading
import time
import unicodedata
from urllib.parse import urlsplit

from . import clipnote, winclip
from .config import _dpapi
from .system import patient

MAX_ENTRIES = 200
MAX_CHARS = 200_000                  # of one text; the rest is not kept
MAX_PICTURES = 40 * 1024 * 1024      # all pictures together, as PNG
MAX_PICTURE = 12 * 1024 * 1024       # one picture, as PNG
MAX_PIXELS = 50_000_000              # larger ones are not opened at all
MAX_PINS = 100
PIN_PICTURES = MAX_PICTURES - MAX_PICTURE       # so that a new picture always fits
THUMB = (360, 220)
MAX_THUMB = 80_000
FAR_PICTURE = 36 * 1024 * 1024       # a linked laptop's picture is fetched up to this size (a 4K bitmap)
FAR_PICTURE_NET = 6 * 1024 * 1024    # ... and up to this one when the link goes over the internet
FAR_WAIT = 30.0
SAVE_CHARS = 16_000_000              # text kept on disk; the newest and the pinned ones first
SAVE_AFTER = 2.0
LINK = re.compile(r"https?://[^\s<>\"\\\x00-\x20]{1,2040}", re.I)
OWN_LINK = re.compile(r"syncpad://", re.I)
OWN_CODE = re.compile(r"\s*[A-HJ-NP-Z2-9]{5}-[A-HJ-NP-Z2-9]{5}\s*")       # linkpair.CODE_ALPHABET
ID = re.compile(r"[0-9a-f]{16}")

PAGE = 30                            # entries in one answer to a phone
PREVIEW, PHONE_PREVIEW = 400, 240
PHONE_CHARS = 100_000                # Android's clipboard refuses much larger ones
PHONE_CHUNK = 8_000                  # characters in one message, so that nothing waits long behind it
OLD_PHONE_CHARS = 15_000
ASKS = 24                            # questions of one phone that may wait


def ours(text) -> bool:
    """A pairing link or code of SyncPad: as good as a password."""
    return bool(OWN_LINK.search(text) or OWN_CODE.fullmatch(text))


def link_of(text):
    """The web address when that is all there is, else None."""
    s = text.strip()
    if not LINK.fullmatch(s):
        return None
    try:
        return s if urlsplit(s).hostname else None
    except ValueError:
        return None


def clean_name(s, fallback="Phone") -> str:
    s = "".join(c for c in str(s)[:200] if unicodedata.category(c)[0] != "C")
    return " ".join(s.split())[:40] or fallback


def units(s) -> int:
    """Its length as Android and the page count it: UTF-16, where many emoji are two."""
    return len(s.encode("utf-16-le")) // 2


def text_key(text) -> str:
    return hashlib.sha256(b"t" + text.replace("\r\n", "\n").encode("utf-8", "replace")).hexdigest()


def open_picture(fmt, raw):
    """(png bytes, thumbnail bytes, width, height, key) or None when it is no picture we keep."""
    from PIL import Image
    if fmt == "dib":
        if len(raw) < 40:
            return None
        w, h = struct.unpack_from("<ii", raw, 4)
        if w <= 0 or not h or w * abs(h) > MAX_PIXELS:
            return None
        from .linkclip import dib_to_png
        raw = dib_to_png(raw)
    if len(raw) > MAX_PICTURE:
        return None
    im = Image.open(io.BytesIO(raw), formats=("PNG",))
    w, h = im.size
    if w * h > MAX_PIXELS or not w or not h:
        return None
    im.load()
    if im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info:
        im = im.convert("RGBA")
        flat = Image.new("RGB", im.size, "white")
        flat.paste(im, mask=im.getchannel("A"))
        im = flat
    else:
        im = im.convert("RGB")
    key = hashlib.sha256(b"p%dx%d" % (w, h))
    for y in range(0, h, 128):           # in strips: one big copy would hold up every other thread
        key.update(im.crop((0, y, w, min(h, y + 128))).tobytes())
    im.thumbnail(THUMB, reducing_gap=2.0)
    out = io.BytesIO()
    im.save(out, "JPEG", quality=76)
    return bytes(raw), out.getvalue(), w, h, key.hexdigest()


class Entry:
    __slots__ = ("id", "kind", "text", "png", "thumb", "w", "h", "key", "src", "at", "pin", "cut")

    def __init__(self, kind, key, src, at, text="", png=b"", thumb=b"", w=0, h=0, pin=False, cut=False, id=None):
        self.id, self.kind, self.key, self.src, self.at = id or secrets.token_hex(8), kind, key, src, at
        self.text, self.png, self.thumb, self.w, self.h, self.pin, self.cut = text, png, thumb, w, h, pin, cut


THIS = {"type": "this", "id": "this", "name": "This laptop"}


class History:
    """board: what reads and writes the clipboard (winclip), or None where it must not be touched."""

    def __init__(self, config, server=None, board=winclip, clock=time.time):
        self.config, self.server, self.board, self.clock = config, server, board, clock
        self.folder = config.folder / "clips"
        self.lock = threading.RLock()
        self.entries = []               # newest first
        self.watched = False            # the page is open: it gets every change
        self.on_change = lambda: None
        self.saved = True               # False: the last save failed
        self._quiet = {}                # key -> until when the watcher seeing it means nothing new
        self._last_peer = None          # the laptop whose copy was put on this clipboard last
        self._jobs = queue.Queue(maxsize=300)
        self._asks = queue.Queue(maxsize=400)
        self._threads = {}
        self._far, self._far_busy = None, False
        self._era = self._job_era = 0   # Clear and off start a new one: what was still on its way then stays out
        self._disk = threading.Lock()
        self._dirty = threading.Event()
        self._closed = False
        self._loaded = threading.Event()
        if self.folder.is_dir():
            self._do(self._load)
        else:
            self._loaded.set()

    # ---------------------------------------------------------------- switches
    @property
    def on(self) -> bool:
        return self.config.settings.get("hist_on", True) is not False

    @property
    def keep(self) -> bool:
        return self.config.settings.get("hist_keep", False) is True

    def set_on(self, on):
        self._loaded.wait(10)
        self.config.settings["hist_on"] = bool(on)
        self.config.save()
        if not on:
            with self.lock:
                self.entries = []
                self._era += 1
                self._quiet.clear()
            self._save_now()             # nothing is left: removes the folder
        self._changed(save=False)

    def set_keep(self, on):
        self._loaded.wait(10)
        self.config.settings["hist_keep"] = bool(on)
        self.config.save()
        self._save()
        self._changed(save=False)

    # ---------------------------------------------------------------- threads
    def _do(self, job, name="work"):
        q = self._jobs if name == "work" else self._asks
        with self.lock:
            if self._closed:
                return False
            if name not in self._threads:
                t = self._threads[name] = threading.Thread(target=self._run, args=(q,), daemon=True, name="syncpad-clips-" + name)
                t.start()
        try:
            q.put_nowait(job)
            return True
        except queue.Full:
            return False

    @staticmethod
    def _run(q):
        while True:
            job = q.get()
            try:
                job()
            except Exception:            # one odd copy must not end the history; its content is never logged
                pass
            finally:
                q.task_done()
                job = None               # do not hold on to what may be a big text

    def _take(self, job, era=None):
        """Something that was copied, for the worker."""
        era = self._era if era is None else era

        def run():
            self._job_era = era          # one worker, so it holds until the job has added its entry
            job()
        self._do(run)

    def flush(self):
        """Tests: everything recorded so far is in, every phone has its answers."""
        self._jobs.join()
        self._asks.join()

    def close(self):
        """SyncPad ends: what should be on disk is."""
        with self.lock:
            if self._closed:
                return
            self._closed = True
        if self._dirty.is_set() and self._loaded.is_set():
            self._save()
        with self._disk:                 # a save that was running is through: SyncPad may end now
            pass

    def _changed(self, save=True):
        if save:
            self._dirty.set()
            with self.lock:
                if not self._closed and "save" not in self._threads:
                    t = self._threads["save"] = threading.Thread(target=self._saver, daemon=True, name="syncpad-clips-save")
                    t.start()
        try:
            self.on_change()
        except Exception:
            pass
        self._ping()

    def _saver(self):
        while not self._closed:
            self._dirty.wait()
            time.sleep(SAVE_AFTER)
            if self._closed:
                return
            self._loaded.wait()
            if self._dirty.is_set():
                self._save()

    # ---------------------------------------------------------------- what comes in (never blocks)
    def copied(self, text):
        """The clipboard here has new text (winclip.Watcher; secrets are already left out)."""
        if self.on and text:
            src = self._peer_src(self._last_peer) if self._linked() and self._last_peer else THIS
            self._take(lambda: self._text(text, src, watcher=True))

    def looked(self):
        """The clipboard changed and has no text: maybe a picture. Read on the worker, not here."""
        if self.on and self.board and not self._linked():
            self._take(self._look)

    def from_phone(self, text, session=None, secret=False):
        if not self.on or not text:
            return
        if secret:
            return
        did = getattr(session, "device_id", b"")
        src = {"type": "phone", "id": did.hex() or "phone", "name": clean_name(getattr(session, "model", ""))}
        self._take(lambda: self._text(text, src))

    def from_laptop(self, clip, peer, oid, m):
        """An offer of a linked laptop that may use this clipboard (linkclip.LinkClip)."""
        self._last_peer = peer
        if not self.on:
            return
        fmts = m.get("formats", [])
        if "text" in fmts:
            if isinstance(m.get("text"), str):        # a longer one is seen when it reaches the clipboard
                text, src = m["text"], self._peer_src(peer)
                self._take(lambda: self._text(text, src))
        elif "image" in fmts:
            sizes = m.get("sizes")
            size = sizes.get("image", 0) if isinstance(sizes, dict) else 0
            if not isinstance(size, int) or not 0 < size <= self._far_limit(peer):
                return
            with self.lock:
                self._far = (clip, peer, oid, self._era)
                if self._far_busy:
                    return                            # that thread takes the newest one next
                self._far_busy = True
            threading.Thread(target=self._fetch, daemon=True, name="syncpad-clips-fetch").start()

    def _linked(self):
        """The clipboard holds what a linked laptop copied (reading it could fetch it from there)."""
        clip = getattr(getattr(self.server, "link", None), "clip", None)
        try:
            return bool(getattr(getattr(clip, "board", None), "owned", lambda: False)())
        except OSError:
            return False

    def _peer_src(self, peer):
        name = (self.config.devices.get(peer) or {}).get("name", "")
        return {"type": "laptop", "id": peer.hex(), "name": clean_name(name, "Laptop")}

    def _far_limit(self, peer):
        link = getattr(self.server, "link", None)
        try:
            if not link.bulk_up(peer):
                return 0                              # pictures would get in front of keys
            return FAR_PICTURE_NET if link._via(peer)[0] == "internet" else FAR_PICTURE
        except (AttributeError, TypeError, IndexError):
            return FAR_PICTURE

    def _fetch(self):
        while True:
            time.sleep(0.4)                           # several copies in a row: only the last one
            with self.lock:
                want, self._far = self._far, None
                if want is None or not self.on:
                    self._far_busy = False
                    return
            clip, peer, oid, era = want
            try:
                raw = clip.fetch_blob(peer, oid, "image", FAR_WAIT)
            except Exception:
                raw = None
            if raw:
                src = self._peer_src(peer)
                self._take(lambda raw=raw, src=src: self._picture("png", raw, src), era)

    # ---------------------------------------------------------------- on the worker
    def _text(self, text, src, watcher=False):
        cut = len(text) >= MAX_CHARS + (0 if watcher else 1)      # the watcher reads no more than that
        text = text[:MAX_CHARS].replace("\0", "").encode("utf-8", "replace").decode("utf-8")
        if not text.strip() or ours(text):
            return
        kind = "link" if link_of(text) else "text"
        self._add(Entry(kind, text_key(text), src, self.clock(), text=text, cut=cut), watcher)

    def _look(self):
        if self._linked():                            # since then: reading would fetch it from there
            return
        with clipnote.turn:
            got = self.board.get_picture()
        if got and not self._linked():
            self._picture(*got, THIS, watcher=True)

    def _picture(self, fmt, raw, src, watcher=False):
        got = open_picture(fmt, raw)
        if got:
            png, thumb, w, h, key = got
            self._add(Entry("picture", key, src, self.clock(), png=png, thumb=thumb, w=w, h=h), watcher)

    def _add(self, e, watcher):
        with self.lock:
            if not self.on or self._job_era != self._era:
                return
            now = time.monotonic()
            echo = watcher and self._quiet.pop(e.key, 0) > now       # put there by SyncPad a moment ago
            if not watcher:
                self._quiet = {k: t for k, t in self._quiet.items() if t > now}
                self._quiet[e.key] = now + 6
            old = next((x for x in self.entries if x.key == e.key), None)
            if old:
                self.entries.remove(old)
                old.at = e.at
                if not echo:
                    old.src = e.src
                e = old
            self.entries.insert(0, e)
            self._trim()
        self._changed()

    def _trim(self):
        def drop(which):
            for i in range(len(self.entries) - 1, -1, -1):
                if not self.entries[i].pin and which(self.entries[i]):
                    del self.entries[i]
                    return True
            return False
        while len(self.entries) > MAX_ENTRIES and drop(lambda e: True):
            pass
        while sum(len(e.png) for e in self.entries) > MAX_PICTURES and drop(lambda e: e.png):
            pass

    # ---------------------------------------------------------------- what a person does
    def get(self, eid):
        with self.lock:
            return next((e for e in self.entries if e.id == eid), None)

    def find(self, q):
        """The entries with every word of q in their text or source name, newest first."""
        words = str(q)[:200].lower().split()
        with self.lock:
            all_ = list(self.entries)
        if not words:
            return all_
        out = []
        for e in all_:
            hay = f"{e.text}\n{e.src['name']} {'picture image photo screenshot' if e.kind == 'picture' else ''}".lower()
            if all(w in hay for w in words):
                out.append(e)
        return out

    def copy(self, eid):
        """Puts it on this laptop's clipboard, like any copy made here."""
        e = self.get(eid)
        if e is None or self.board is None:
            return False
        with self.lock:
            self._quiet[e.key] = time.monotonic() + 6
        ok = self.board.set_picture(e.png) if e.kind == "picture" else self.board.set_text(e.text)
        with self.lock:
            if not ok:
                self._quiet.pop(e.key, None)
                return False
            if e in self.entries:
                self.entries.remove(e)
                self.entries.insert(0, e)
                e.at = self.clock()
        self._changed()
        return True

    def pin(self, eid, on):
        """None when done, or why not."""
        with self.lock:
            e = self.get(eid)
            if e is None:
                return "It is no longer in the history"
            if on and not e.pin:
                pins = [x for x in self.entries if x.pin]
                if len(pins) >= MAX_PINS:
                    return f"You can pin up to {MAX_PINS}. Unpin something first"
                if e.png and sum(len(x.png) for x in pins) + len(e.png) > PIN_PICTURES:
                    return "The pinned pictures take too much room. Unpin one first"
            e.pin = bool(on)
        self._changed()
        return None

    def delete(self, eid):
        with self.lock:
            e = self.get(eid)
            if e is None:
                return False
            self.entries.remove(e)
        self._changed()
        return True

    def clear(self, pinned=False):
        self._loaded.wait(10)
        with self.lock:
            self.entries = [] if pinned else [e for e in self.entries if e.pin]
            self._era += 1
        self._save_now()                 # gone from the disk before this returns
        self._changed(save=False)

    def targets(self):
        """Where an entry can go right now: connected phones, and laptops that share the clipboard."""
        s = self.server
        out, seen = [], set()
        for x in s.all_sessions() if s else []:
            if x.device_id not in seen and not x.closed:
                seen.add(x.device_id)
                out.append({"id": x.device_id.hex(), "type": "phone", "name": clean_name(x.model),
                            "max": PHONE_CHARS if x.hist else OLD_PHONE_CHARS})
        clip = getattr(getattr(s, "link", None), "clip", None)
        if clip is not None:
            for peer in clip.link.connected_peers():
                if clip._allowed(peer):
                    out.append({"id": peer.hex(), "type": "laptop", "name": self._peer_src(peer)["name"], "pictures": True})
        return out

    def send(self, eid, target):
        """(done, what to tell the person)."""
        e = self.get(eid)
        to = next((t for t in self.targets() if t["id"] == target), None)
        if e is None:
            return False, "It is no longer in the history"
        if to is None:
            return False, "That device is not connected any more"
        if to["type"] == "laptop":
            snap = {"image": ("png", e.png)} if e.kind == "picture" else {"text": e.text}
            ok = self.server.link.clip.offer_to(bytes.fromhex(target), snap)
        elif e.kind == "picture":
            return False, "Pictures can only be sent to a laptop"
        elif units(e.text) > to["max"]:
            return False, f"Too long for the phone: it takes up to {to['max']:,} characters"
        else:
            s = next((x for x in self.server.all_sessions() if x.device_id.hex() == target), None)
            if s is None:
                return False, "That phone is not connected any more"
            if units(e.text) <= OLD_PHONE_CHARS:
                s.send(t="clip", s=e.text)
            else:
                self._send_text(s, e, put=True)
            ok = True
        return (True, f"Sent to {to['name']}. Paste it there") if ok else (False, f"Could not reach {to['name']}")

    # ---------------------------------------------------------------- the page in the window
    @staticmethod
    def _preview(e, n):
        return e.text[:n + 200].strip()[:n]

    def view(self, e):
        d = {"id": e.id, "kind": e.kind, "at": e.at, "pin": e.pin, "src": e.src["name"], "type": e.src["type"], "sid": e.src["id"]}
        if e.kind == "picture":
            return {**d, "w": e.w, "h": e.h, "size": len(e.png)}
        return {**d, "s": self._preview(e, PREVIEW), "n": len(e.text), "cut": e.cut}

    def state(self):
        with self.lock:
            return {"on": self.on, "keep": self.keep, "saved": self.saved, "items": [self.view(e) for e in self.entries]}

    # ---------------------------------------------------------------- phones
    def told(self, session, m):
        """A phone's "hist" message, on its control channel: answered from another thread."""
        if not session.hist or not isinstance(m, dict):
            return
        op = m.get("op")
        if op == "close":
            session.hist_open = False
            return
        if op not in ("list", "get", "thumb"):
            return
        with self.lock:
            if session.hist_asks >= ASKS:
                return
            session.hist_asks += 1

        def job():
            try:
                self._answer(session, op, m)
            finally:
                with self.lock:
                    session.hist_asks -= 1
        if not self._do(job, "phone"):
            with self.lock:
                session.hist_asks -= 1

    def _answer(self, session, op, m):
        if session.closed or not self.server.rights.allows(session.device_id, "clip"):     # taken away while this waited
            return
        if not self.on:
            session.hist_open = op == "list" or session.hist_open
            session.send(t="hist", op="list", on=False)
            return
        if op == "list":
            session.hist_open = True
            start, n = m.get("from", 0), m.get("n", PAGE)
            start = start if type(start) is int and 0 <= start <= MAX_ENTRIES else 0
            n = n if type(n) is int and 0 < n <= PAGE else PAGE
            found, now = self.find(m.get("q", "")), self.clock()
            r = m.get("r", 0)
            session.send(t="hist", op="list", on=True, r=r if type(r) is int else 0, total=len(found),
                         items=[self._phone_view(e, now) for e in found[start:start + n]], **{"from": start})
            return
        e = self.get(m.get("id"))
        if e is None or (op == "get") != (e.kind != "picture"):
            session.send(t="hist", op="gone", id=str(m.get("id", ""))[:16])
        elif op == "thumb":
            session.send(t="hist", op="thumb", id=e.id, d=base64.b64encode(e.thumb).decode())
        else:
            self._send_text(session, e)

    def _phone_view(self, e, now):
        d = {"id": e.id, "k": e.kind, "src": e.src["name"], "st": e.src["type"], "ago": max(0, int(now - e.at)), "pin": e.pin}
        if e.kind == "picture":
            return {**d, "w": e.w, "h": e.h}
        return {**d, "s": self._preview(e, PHONE_PREVIEW), "n": units(e.text)}

    @staticmethod
    def _send_text(session, e, put=False):
        s = e.text.encode("utf-16-le")[:2 * PHONE_CHARS].decode("utf-16-le", "ignore")
        parts = [s[i:i + PHONE_CHUNK] for i in range(0, len(s), PHONE_CHUNK)]
        for i, part in enumerate(parts):
            if session.closed:
                return
            session.send(t="hist", op="text", id=e.id, i=i, of=len(parts), s=part, put=put, cut=len(e.text) > len(s))

    def _ping(self):
        """Phones looking at the list are told that it changed, never what is in it."""
        for s in self.server.all_sessions() if self.server else []:
            if getattr(s, "hist_open", False) and not s.hist_ping and self.server.rights.allows(s.device_id, "clip"):
                s.hist_ping = True

                def job(s=s):
                    s.hist_ping = False
                    if s.hist_open and not s.closed:
                        s.send(t="hist", op="changed", on=self.on)
                if not self._do(job, "phone"):
                    s.hist_ping = False

    # ---------------------------------------------------------------- on disk, encrypted
    def _write(self, name, data):
        tmp = self.folder / (name + ".tmp")
        tmp.write_bytes(_dpapi(data, True))
        patient(tmp.replace, self.folder / name, seconds=2.0)

    def _wipe(self, but=()):
        if not self.folder.is_dir():
            return
        stuck = None
        for f in self.folder.iterdir():
            if f.name not in but and re.fullmatch(r"(list|[0-9a-f]{16})\.bin(\.tmp)?", f.name):
                try:
                    f.unlink(missing_ok=True)
                except OSError as e:     # another program has it open: the others still go
                    stuck = e
        if stuck:
            raise stuck
        if not but:
            try:
                self.folder.rmdir()
            except OSError:
                pass                     # something in it is not ours

    def _save_now(self):
        """For what must be gone: a virus scanner or a backup may have a file open for a moment."""
        for _ in range(10):
            self._save()
            if self.saved:
                return
            time.sleep(0.1)

    def _save(self):
        with self._disk:
            self._dirty.clear()
            with self.lock:
                keep = [e for e in self.entries if self.keep or e.pin] if self.on else []
                room = SAVE_CHARS - sum(len(e.text) for e in keep if e.pin)
                rows, pics = [], []
                for e in keep:
                    if not e.pin:
                        room -= len(e.text)
                        if e.text and room < 0:
                            continue
                    rows.append({"id": e.id, "kind": e.kind, "key": e.key, "src": e.src, "at": e.at, "pin": e.pin, "cut": e.cut,
                                 "text": e.text, "w": e.w, "h": e.h, "thumb": base64.b64encode(e.thumb).decode()})
                    if e.png:
                        pics.append((e.id + ".bin", e.png))
            ok = True
            try:
                if not rows:
                    self._wipe()
                else:
                    self.folder.mkdir(parents=True, exist_ok=True)
                    for name, png in pics:
                        if not (self.folder / name).exists():
                            self._write(name, png)
                    # Row by row: in one go a big history would hold up every other thread, the pointer's too.
                    self._write("list.bin", b'{"v": 1, "items": [' + b", ".join(json.dumps(r).encode() for r in rows) + b"]}")
                    self._wipe({"list.bin", *(n for n, _ in pics)})
            except OSError:
                ok = False
        if ok != self.saved:
            self.saved = ok
            try:
                self.on_change()
            except Exception:
                pass

    def _load(self):
        try:
            got = self._read() if self.on else []
        except Exception:                # damaged, or from another Windows account: as if there were none
            got = []
        with self.lock:
            have = {e.key for e in self.entries}
            for e in got:
                if e.key not in have and len(self.entries) < MAX_ENTRIES:
                    have.add(e.key)
                    self.entries.append(e)
            self._trim()
        self._loaded.set()
        if not self.on:
            self._save()
        self._changed(save=False)

    def _read(self):
        def read(name, cap):
            f = self.folder / name
            if f.stat().st_size > cap:
                raise OSError("too large")
            return _dpapi(f.read_bytes(), False)
        out, room = [], MAX_PICTURES
        for r in json.loads(read("list.bin", 128 * 1024 * 1024))["items"][:MAX_ENTRIES]:
            try:
                src, text, at = r["src"], r["text"], float(r["at"])
                src = {"type": src["type"] if src["type"] in ("this", "phone", "laptop") else "this", "id": str(src["id"])[:32], "name": clean_name(src["name"], "Laptop")}
                pin = r["pin"] is True
                if not ID.fullmatch(r["id"]) or not (self.keep or pin) or not isinstance(text, str) or len(text) > MAX_CHARS or not 0 < at < 1e11:
                    continue
                if r["kind"] == "picture":
                    png, thumb = read(r["id"] + ".bin", MAX_PICTURE + 4096), base64.b64decode(r["thumb"])
                    if not png.startswith(b"\x89PNG") or len(thumb) > MAX_THUMB or len(png) > room or not isinstance(r["key"], str):
                        continue
                    room -= len(png)
                    out.append(Entry("picture", r["key"], src, at, png=png, thumb=thumb, w=int(r["w"]), h=int(r["h"]), pin=pin, id=r["id"]))
                elif text.strip() and not ours(text):
                    out.append(Entry("link" if link_of(text) else "text", text_key(text), src, at, text=text, pin=pin, cut=r["cut"] is True, id=r["id"]))
            except (KeyError, TypeError, ValueError, OSError, AttributeError):
                continue
        return out


def hook(server, emit):
    """The window: while its Clipboard history page is open, it gets every change."""
    h = getattr(server, "hist", None)
    if h is not None:
        h.on_change = lambda: h.watched and emit("clips", h.state())


class PageApi:
    """What the page may call (webapp.Api has these too). Every id comes from the page: looked up, never trusted."""

    @property
    def _hist(self):
        return getattr(self._app.server, "hist", None)

    def clips_open(self, on=True):
        h = self._hist
        if h is None:
            return None
        h.watched = bool(on)
        return h.state() if on else None

    def clips_search(self, q):
        """Ids only: the page has the previews, the whole texts are searched here."""
        return [e.id for e in self._hist.find(q)]

    def clips_text(self, eid):
        e = self._hist.get(eid)
        return e.text if e else None

    def clips_thumb(self, eid):
        e = self._hist.get(eid)
        return "data:image/jpeg;base64," + base64.b64encode(e.thumb).decode() if e and e.thumb else None

    def clips_picture(self, eid):
        e = self._hist.get(eid)
        return "data:image/png;base64," + base64.b64encode(e.png).decode() if e and e.png else None

    def clips_copy(self, eid):
        return self._hist.copy(eid)

    def clips_pin(self, eid, on):
        return self._hist.pin(eid, bool(on))

    def clips_delete(self, eid):
        return self._hist.delete(eid)

    def clips_clear(self, pinned=False):
        self._hist.clear(pinned is True)

    def clips_set(self, key, on):
        h = self._hist
        if key == "on":
            h.set_on(on is True)
        elif key == "keep":
            h.set_keep(on is True)
        return h.state()

    def clips_targets(self):
        return self._hist.targets()

    def clips_send(self, eid, target):
        ok, text = self._hist.send(eid, str(target))
        return {"ok": ok, "text": text}

    def clips_browse(self, eid):
        """Opens the entry's own address, never one the page gives."""
        e = self._hist.get(eid)
        url = link_of(e.text) if e and e.kind == "link" else None
        if not url:
            return False
        import webbrowser
        return bool(webbrowser.open(url))
