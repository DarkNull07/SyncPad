"""Phone to phone: files and clipboard text from one paired phone to another, through this laptop.

The sending phone uploads into a temporary file here, and the receiving phone reads that same file while it is
still growing. So it is as fast as passing the bytes straight on, a slow or absent receiver never holds up the
sender, and either side can lose its connection and go on where it was. See docs/PROTOCOL.md, "Phone to phone".

The receiving phone's person is asked first, unless they chose to always accept from that phone. Clipboard text
is kept in memory only. Neither text, file contents nor names are written to a log.
"""
import hashlib
import json
import re
import secrets
import shutil
import tempfile
import threading
import time
import unicodedata
from collections import Counter, OrderedDict
from pathlib import Path

from .wire import M_DATA, WireError

CHUNK = 256 * 1024
MAX_FILES = 50                  # in one send
MAX_WAITING = 200               # files on their way or waiting, in all
MAX_TEXT = 200_000              # characters of clipboard text
MAX_SIZE = 1 << 45
MAX_KEPT = 300                  # finished ones that are still listed
KEEP_FREE = 512 << 20           # of the laptop's disk
LIFE = 24 * 3600                # an offer nobody took
QUIET = 120                     # seconds the sending phone may be gone in the middle of a file
RECENT = 600                    # what ended this recently is told again to a phone that comes back
TICK = 0.7

ASKING, ACCEPTED, DONE, DECLINED, CANCELLED, FAILED = "asking", "accepted", "done", "declined", "cancelled", "failed"
OFF_TEXT = "Sending between phones is turned off on the laptop"
AGAIN_TEXT = "Choose the phone again"
BAD = (ValueError, TypeError, KeyError, AttributeError, RecursionError)


class Refused(Exception):
    """Shown to the person as is."""


def clean(text, limit):
    """One line without characters that hide, reorder or break text: names come from other devices."""
    text = "".join(c for c in str(text)[:2000] if unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Zl", "Zp"))
    return " ".join(text.split())[:limit]


def file_name(name):
    from .server import safe_name
    name = clean(str(name).replace("\\", "/").split("/")[-1], 1000)
    if len(name) > 120:
        stem, dot, ext = name.rpartition(".")
        name = stem[:119 - len(ext)] + dot + ext if stem and len(ext) <= 16 else name[:120]
    return safe_name(name)


def number(v, lo, hi):
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise ValueError("not a number")
    return v


def hint(remote):
    """How two phones that are also paired directly know each other here: nothing but a match can be told from it."""
    remote = str(remote or "")
    return hashlib.sha256(f"syncpad-phone {remote}".encode()).hexdigest()[:16] if re.fullmatch("[0-9a-f]{64}", remote) else ""


def free_space(folder):
    while not folder.exists():
        folder = folder.parent
    return shutil.disk_usage(folder).free


class Item:
    """One file, or one piece of clipboard text, on its way from src to dst (device ids)."""

    def __init__(self, lock, batch, src, dst, kind, name, size, text=None, path=None, file=None, secret=False, d=""):
        self.id, self.batch, self.src, self.dst, self.kind = secrets.token_hex(8), batch, src, dst, kind
        self.name, self.size, self.text, self.path, self.file = name, size, text, path, file      # path: on the sending phone, when the laptop fetches it
        self.secret = secret                            # text its app marked as sensitive: the other phone marks it too
        self.d = d                                      # the sending phone's word for the batch, which the other may know from the direct way
        self.state, self.why = ASKING, ""
        self.got = self.given = self.said = 0           # bytes that arrived here, went out, and were reported to the sender
        self.full = kind == "clip"
        self.born = self.touched = time.monotonic()
        self.ended, self.told = 0.0, set()
        self.taker = self.giver = None                  # the connection in charge; a newer one takes over
        self.writing = threading.Lock()
        self.more = threading.Condition(lock)

    @property
    def over(self):
        return self.state not in (ASKING, ACCEPTED)


class Phones:
    def __init__(self, server, folder=None):
        self.server = server
        # One folder per installation, so nothing else that runs here is ever touched.
        self.folder = Path(folder) if folder else Path(tempfile.gettempdir()) / "SyncPad" / f"phones-{server.config.host_id.hex()}"
        self.lock = threading.RLock()
        self.wake = threading.Condition(self.lock)
        self.items = []                                 # oldest first
        self.able = {}                                  # device -> its app can do this, as far as it said since this start
        self.handles, self.tags = {}, {}                # viewer -> {handle: phone}, (viewer, phone) -> handle
        self.keys = OrderedDict()                       # (device, key) -> ids: a repeated announcement is the same one
        self.changed, self.sent, self.trash = set(), {}, []
        self.watched = 0.0                              # when what waits was last looked after
        self.lanes = set()                              # the file connections themselves
        self.lines, self.heard = Counter(), {}          # file connections of each phone, and when the last one ended
        self.pulling, self.noted = set(), None
        self.news = self.saving = self.stopped = False
        self.thread = None
        self.on_note = lambda text, tone="info": None   # set by the window

    # ---- lifecycle
    def start(self):
        shutil.rmtree(self.folder, ignore_errors=True)          # left behind by a crash

    def stop(self):
        with self.lock:
            self.stopped = True
            for i in self.items:
                if not i.over:
                    self._end(i, CANCELLED, "laptop")
            self.wake.notify_all()
            lanes = list(self.lanes)
        for ch in lanes:                                        # a phone that is silent in the middle of a file would keep it open
            ch.close()
        for _ in range(20):                                     # until the connections let go of their files
            shutil.rmtree(self.folder, ignore_errors=True)
            if not self.folder.exists():
                break
            time.sleep(0.05)

    def _stir(self):
        """Something to tell or to look after. Called with the lock held."""
        self.news = True
        if self.thread is None and not self.stopped:
            self.thread = threading.Thread(target=self._run, daemon=True, name="syncpad-phones")
            self.thread.start()
        self.wake.notify_all()

    def refresh(self):
        """A phone came or went, or the list of paired phones changed."""
        with self.lock:
            self._stir()

    def joined(self, session):
        with self.lock:
            self.able[session.device_id] = session.p2p
            self._stir()

    # ---- the switch and the standing answers
    @property
    def on(self):
        return bool(self.server.config.settings.get("p2p_on", True))

    def set_on(self, on):
        with self.lock:
            self.server.config.settings["p2p_on"] = bool(on)
            if not on:
                for i in self.items:
                    if not i.over:
                        self._end(i, CANCELLED, "off")
            self.saving = True
            self._stir()

    def _trusted(self, dst, src):
        return src.hex() in self.server.config.settings.get("p2p_always", {}).get(dst.hex(), [])

    def set_always(self, dst, src, on):
        """dst's person said (or took back): take everything from src without asking."""
        with self.lock:
            every = dict(self.server.config.settings.get("p2p_always", {}))      # a new one: it may be being saved
            mine = [s for s in every.get(dst.hex(), []) if s != src.hex()] + ([src.hex()] if on else [])
            every.pop(dst.hex(), None)
            if mine:
                every[dst.hex()] = mine[-50:]
            self.server.config.settings["p2p_always"] = every
            if on:
                for i in self.items:
                    if i.state == ASKING and i.dst == dst and i.src == src:
                        self._accept(i)
            self.saving = True
            self._stir()

    # ---- who there is
    def _live(self, device):
        return next((s for s in reversed(self.server.all_sessions()) if s.device_id == device and not s.closed), None)

    def _phones(self):
        """{device: name}, each name different. Laptops are never in it."""
        c, live = self.server.config, {s.device_id for s in self.server.all_sessions()}
        with c.lock:
            all_ = [(d, clean(v.get("name", ""), 40) or "Phone", v.get("seen", 0), v.get("uid")) for d, v in c.devices.items() if v.get("kind") != "host"]
        newest = {}
        for _, name, seen, _ in all_:
            newest[name] = max(newest.get(name, 0), seen)
        # The same phone from before it said who it is: paired again since, and never coming back under that id.
        stale = {d for d, name, seen, uid in all_ if d not in live and not uid and newest[name] - seen > 3600}
        out, used = {}, Counter()
        for d, name, _, _ in all_:
            if d not in stale:
                used[name] += 1
                out[d] = name if used[name] == 1 else f"{name} ({used[name]})"
        return out

    def _tag(self, viewer, phone):
        """The word viewer uses for that phone. It means nothing to anybody else."""
        t = self.tags.get((viewer, phone))
        if t is None:
            t = self.tags[viewer, phone] = secrets.token_hex(4)
            self.handles.setdefault(viewer, {})[t] = phone
        return t

    def _list(self, viewer, phones):
        """What a phone is told about the others: a name, and connected or not."""
        if not self.on:
            return {"t": "phones", "on": False, "list": []}
        others = [d for d in phones if d != viewer and self.able.get(d) is not False][:30]
        live = {s.device_id for s in self.server.all_sessions()}
        return {"t": "phones", "on": True, "list": [{"h": self._tag(viewer, d), "name": phones[d], "live": d in live,
                                                     "auto": self._trusted(viewer, d), **self._hint(d)} for d in others]}

    def _hint(self, device):
        r = hint(self.server.config.devices.get(device, {}).get("remote"))
        return {"r": r} if r else {}

    def _view(self, i, device, phones):
        out = i.src == device
        return {"id": i.id, "b": i.batch, "dir": "out" if out else "in", "kind": i.kind, "name": i.name, "size": i.size,
                "who": phones.get(i.dst if out else i.src, "Phone"), "state": i.state, "why": i.why, "full": i.full, "given": i.given,
                **({"d": i.d, **self._hint(i.src)} if i.d and not out else {})}

    # ---- a new send
    def _add(self, src, dst, things, secret=False, d=""):
        """things: [(kind, name, size, text, path)]. Called with the lock held."""
        phones = self._phones()
        if not self.on:
            raise Refused(OFF_TEXT)
        if dst not in phones or src not in phones or src == dst:
            raise Refused(AGAIN_TEXT)
        if self.able.get(dst) is False:
            raise Refused(f"{phones[dst]} needs the newest SyncPad first")
        waiting = [i for i in self.items if not i.over]
        if len(waiting) + len(things) > MAX_WAITING:
            raise Refused("Too much is waiting already. Let some of it finish first")
        left = lambda size, got=0: max(0, size - got)
        want = sum(left(t[2]) for t in things if t[0] == "file")
        if want and want + sum(left(i.size, i.got) for i in waiting if i.kind == "file") + KEEP_FREE > free_space(self.folder):
            raise Refused("The laptop does not have enough free space for this")
        if sum(len(i.text or "") for i in waiting) > 10 * MAX_TEXT:
            raise Refused("Too much is waiting already. Let some of it finish first")
        batch, new = secrets.token_hex(8), []
        for kind, name, size, text, path in things:
            i = Item(self.lock, batch, src, dst, kind, name, size, text, path, secret=secret, d=d)
            i.file = self.folder / f"{i.id}.part"
            new.append(i)
            if self._trusted(dst, src):
                i.state = ACCEPTED
            self.changed.add(i)
        self.items += new
        over = [i for i in self.items if i.over]
        for i in over[:max(0, len(over) - MAX_KEPT)]:
            self.items.remove(i)
        self._stir()
        return new

    def _announced(self, device, m):
        """From the sending phone: these files, or this text, to that phone."""
        key = str(m.get("key", ""))[:32]
        with self.lock:
            if key and (device, key) in self.keys:
                return self.keys[device, key]
            dst = self.handles.get(device, {}).get(str(m.get("to")))
            if dst is None:
                raise Refused(AGAIN_TEXT if self.on else OFF_TEXT)
            if m["a"] == "clip":
                text = m.get("s")
                if not isinstance(text, str) or not text:
                    raise Refused("There is no text to send")
                if len(text) > MAX_TEXT:
                    raise Refused("That is too much text. Send it as a file")
                things = [("clip", "", len(text), text.encode("utf-8", "replace").decode("utf-8"), None)]
            else:
                files = m.get("files")
                if not isinstance(files, list) or not files:
                    raise Refused("Nothing to send")
                if len(files) > MAX_FILES:
                    raise Refused(f"Up to {MAX_FILES} files at once")
                things = [("file", file_name(f.get("name", "")), number(f.get("size", -1), -1, MAX_SIZE), None, None) for f in files]
            d = m.get("d")
            d = d if isinstance(d, str) and re.fullmatch("[0-9a-f]{8,32}", d) else ""
            ids = [i.id for i in self._add(device, dst, things, m.get("secret") is True, d)]
            if key:
                self.keys[device, key] = ids
                while len(self.keys) > 500:
                    self.keys.popitem(last=False)
            return ids

    # ---- how it ends
    def _accept(self, i):
        i.state = ACCEPTED
        i.touched = time.monotonic()
        self.changed.add(i)

    def _end(self, i, state, why=""):
        """Called with the lock held."""
        if i.over:
            return
        i.state, i.why, i.text, i.ended = state, why, None, time.monotonic()
        i.told.clear()
        if state == DONE:
            i.given = max(i.given, i.size)
        self.trash.append(i.file)
        self.changed.add(i)
        i.more.notify_all()
        self._stir()

    def end(self, i, state, why=""):
        with self.lock:
            self._end(i, state, why)

    def _sweep(self):
        left = []
        for f in self.trash:
            try:
                f.unlink(missing_ok=True)
            except OSError:
                left.append(f)              # a connection still has it open for a moment
        self.trash = left

    # ---- from the phones, on the control channel. Nothing here may wait.
    def told(self, session, m):
        if not session.p2p:
            return
        a, d = m.get("a"), session.device_id
        with self.lock:
            if a == "answer":
                mine = [i for i in self.items if i.batch == m.get("b") and i.dst == d and i.state == ASKING]
                for i in mine:
                    self._accept(i) if m.get("ok") is True else self._end(i, DECLINED)
                if mine and m.get("ok") is True and m.get("always") is True:
                    self.set_always(d, mine[0].src, True)
            elif a == "cancel":
                why = m.get("why")
                for i in self.items:
                    if i.over or not (i.id == m.get("id") or i.batch == m.get("b")):
                        continue
                    if i.src == d:
                        self._end(i, *((FAILED, why) if why in ("read", "changed") else (CANCELLED, "sender")))
                    elif i.dst == d:
                        self._end(i, *((FAILED, why) if why in ("space", "save") else (CANCELLED, "receiver")))
            elif a == "saved":              # said again, because the connection dropped right after the last byte
                for i in self.items:
                    if i.id == m.get("id") and i.dst == d and i.state == ACCEPTED and i.full and i.given >= i.got:
                        self._end(i, DONE)
            elif a == "always":
                src = self.handles.get(d, {}).get(str(m.get("h")))
                if src is not None:
                    self.set_always(d, src, m.get("v") is True)
            self._stir()

    # ---- from the phones, on a file connection of its own
    def serve(self, ch, device, m):
        with self.lock:
            self.lines[device] += 1
            self.lanes.add(ch)
        try:
            while m.get("t") == "p2p":
                a = m.get("a")
                try:
                    if a in ("send", "clip"):
                        ch.send(json.dumps({"t": "ok", "ids": self._announced(device, m)}).encode())
                    elif a == "put":
                        self._put(ch, device, m)
                    elif a == "get":
                        self._get(ch, device, m)
                    else:
                        raise Refused("Bad request")
                except Refused as e:
                    ch.send(json.dumps({"t": "err", "s": str(e)}).encode())
                ch.sock.settimeout(60)
                m = json.loads(ch.recv())
        finally:
            with self.lock:
                self.lines[device] -= 1
                self.lanes.discard(ch)
                self.heard[device] = time.monotonic()

    def _mine(self, m, **who):
        i = next((i for i in self.items if i.id == m.get("id") and all(getattr(i, k) == v for k, v in who.items())), None)
        if i is None or i.over:
            raise Refused("It was cancelled" if i is None or i.state == CANCELLED else "It is over")
        return i

    def _open(self, i):
        self.folder.mkdir(parents=True, exist_ok=True)
        try:
            f = open(i.file, "xb", buffering=0)
        except FileExistsError:
            f = open(i.file, "r+b", buffering=0)
        with self.lock:
            if i.over or self.stopped:
                f.close()
                self.trash.append(i.file)
                self._stir()
                raise WireError("over")
        return f

    def _write(self, i, me, f, data):
        """False once this connection is not the one to write any more."""
        with i.writing:
            with self.lock:
                if i.over or i.taker is not me:
                    return False
                at = i.got
                if i.size >= 0 and at + len(data) > i.size:
                    self._end(i, FAILED, "changed")
                    return False
            try:
                if at >> 23 != (at + len(data)) >> 23 and free_space(self.folder) < KEEP_FREE // 2:
                    raise OSError("full")
                f.seek(at)
                rest = memoryview(data)
                while rest:
                    rest = rest[f.write(rest):]
            except OSError:
                self.end(i, FAILED, "full")
                return False
            with self.lock:
                i.got = at + len(data)
                i.touched = time.monotonic()
                i.more.notify_all()
            return True

    def _filled(self, i, me):
        with self.lock:
            if i.over or i.taker is not me:
                return False
            i.size, i.full = i.got, True
            self.changed.add(i)
            i.more.notify_all()
            self._stir()
            return True

    def _put(self, ch, device, m):
        me = object()
        with self.lock:
            i = self._mine(m, src=device, kind="file", path=None)
            i.taker, i.touched = me, time.monotonic()
        with i.writing:                     # an older connection may be in the middle of a write
            at, full, size = i.got, i.full, i.size
        ch.sock.settimeout(30)
        ch.send(json.dumps({"t": "go", "at": at, "full": full}).encode())
        if not full:
            with self._open(i) as f:
                while size < 0 or i.got < size:
                    data = ch.recv()
                    if data[:1] != bytes([M_DATA]):
                        if size < 0:
                            break
                        raise WireError("short file")
                    if not self._write(i, me, f, data[1:]):
                        raise WireError("over")             # hang up: the phone is still sending and asks why next time
            if not self._filled(i, me):
                raise WireError("over")
        ch.send(b'{"t":"done"}')

    def _get(self, ch, device, m):
        me = object()
        with self.lock:
            i = self._mine(m, dst=device)
            if i.state != ACCEPTED:
                raise Refused("It was not accepted")
            i.giver, pos = me, min(number(m.get("at", 0), 0, MAX_SIZE), i.got)
            text = i.text
        ch.sock.settimeout(30)
        if i.kind == "clip":
            ch.send(json.dumps({"t": "text", "s": text, **({"secret": True} if i.secret else {})}).encode())
        else:
            ch.send(json.dumps({"t": "go", "name": i.name, "size": i.size, "at": pos}).encode())
            f = None
            try:
                while True:
                    with self.lock:
                        if i.got <= pos and not i.full and not i.over:
                            i.more.wait(4)
                        if i.over or i.giver is not me:
                            raise Refused("It was cancelled" if i.over else "Another connection took over")
                        got, full = i.got, i.full
                    if got > pos:
                        f = f or open(i.file, "rb", buffering=0)
                        f.seek(pos)
                        data = f.read(min(CHUNK, got - pos))
                        if not data:
                            raise WireError("short file")
                        ch.send(bytes([M_DATA]) + data)
                        pos = i.given = pos + len(data)
                    elif full:
                        break
                    else:
                        ch.send(bytes([M_DATA]))            # the sender is slow or away: this side is still here
            finally:
                if f:
                    f.close()
            ch.send(json.dumps({"t": "done", "size": pos}).encode())
        ch.sock.settimeout(60)
        if json.loads(ch.recv()).get("t") != "saved":
            raise WireError("not saved")
        self.end(i, DONE)

    # ---- what the window on the laptop starts
    def send(self, src, dst, files):
        """files: [{path, name, size}] on the phone src, which must allow the laptop to read them."""
        things = [("file", file_name(f.get("name", "")), number(int(f.get("size", -1)), -1, MAX_SIZE), None, str(f["path"])) for f in files or []]
        if not things:
            raise Refused("Nothing to send")
        if len(things) > MAX_FILES:
            raise Refused(f"Up to {MAX_FILES} files at once")
        with self.lock:
            self._add(src, dst, things)
            if src not in self.pulling:
                self.pulling.add(src)
                threading.Thread(target=self._pull, args=(src,), daemon=True, name="syncpad-phones-pull").start()

    def _pull(self, src):
        while True:
            with self.lock:
                i = next((i for i in self.items if i.src == src and i.path and not i.over and not i.full), None)
                if i is None or self.stopped:
                    self.pulling.discard(src)
                    return
            try:
                self._fetch(i)
            except Exception:
                self.end(i, FAILED, "dropped")

    def _fetch(self, i):
        from .server import PhoneError, PhoneSilent
        me = i.taker = object()
        end = time.monotonic() + 60
        while not i.over:
            try:
                with self.server.ask("get", device=i.src, path=i.path, at=i.got) as r:
                    size = number(r.head.get("size"), 0, MAX_SIZE)
                    if r.head.get("at", 0) != i.got or i.got and size != i.size:
                        return self.end(i, FAILED, "changed" if "at" in r.head else "dropped")      # an older app starts from the top
                    i.size = size
                    if size - i.got + KEEP_FREE // 2 > free_space(self.folder):
                        return self.end(i, FAILED, "full")
                    with self._open(i) as f:
                        while (data := r.ch.recv())[:1] == bytes([M_DATA]):
                            if not self._write(i, me, f, data[1:]):
                                return
                            end = time.monotonic() + 60
                    if i.got == size:
                        self._filled(i, me)
                        return
            except PhoneSilent:
                pass
            except PhoneError as e:
                note = i.batch, clean(e, 200)
                if note != self.noted:                      # once, not for each of 50 files
                    self.noted = note
                    self.on_note(note[1], "warn")
                return self.end(i, FAILED, "refused")
            except (OSError, WireError, *BAD):
                pass
            if time.monotonic() > end:
                return self.end(i, FAILED, "dropped")
            time.sleep(0.4)

    def ask_clip(self, src, dst):
        """Only the phone itself can read its clipboard, and only its person says yes."""
        phones, s = self._phones(), self._live(src)
        if not self.on:
            raise Refused(OFF_TEXT)
        if src not in phones or dst not in phones:
            raise Refused(AGAIN_TEXT)
        if s is None or not s.p2p:
            raise Refused(f"Open SyncPad on {phones[src]} first" if s is None else f"{phones[src]} needs the newest SyncPad first")
        with self.lock:
            tag = self._tag(src, dst)
        s.send(t="p2p", a="wantclip", h=tag, name=phones[dst])
        return f"Now tap Send on {phones[src]}"

    def cancel(self, batch):
        with self.lock:
            for i in self.items:
                if i.batch == batch:
                    self._end(i, CANCELLED, "laptop")

    def retry(self, batch):
        """What did not arrive goes again: fetched by the laptop, or sent by the phone it came from."""
        with self.lock:
            bad = [i for i in self.items if i.batch == batch and i.over and i.state != DONE]
            if not bad:
                raise Refused("It has arrived already")
            src, dst, names = bad[0].src, bad[0].dst, self._phones()
        if bad[0].path:
            self.send(src, dst, [{"path": i.path, "name": i.name, "size": i.size} for i in bad])
            return ""
        s = self._live(src)
        if s is None or not s.p2p:
            raise Refused(f"Open SyncPad on {names.get(src, 'the phone')} first")
        s.send(t="p2p", a="again", ids=[i.id for i in bad])
        return f"Asked {names.get(src, 'the phone')} to send it again"

    def clear(self):
        with self.lock:
            self.items = [i for i in self.items if not i.over or not i.told and time.monotonic() - i.ended < RECENT and self._live(i.src)]

    # ---- for the window
    def state(self):
        with self.lock:
            phones, on = self._phones(), self.on
            live = {s.device_id: s for s in self.server.all_sessions()}
            rows = OrderedDict()
            for i in self.items:
                rows.setdefault(i.batch, []).append(i)
            always = self.server.config.settings.get("p2p_always", {})
            pairs = [{"to": t.hex(), "from": f.hex(), "toName": phones[t], "fromName": phones[f]} for t in phones for f in phones if f.hex() in always.get(t.hex(), [])]
            return {"on": on, "always": pairs,
                    "phones": [{"id": d.hex(), "name": n, "live": d in live, "via": live[d].via if d in live else "",
                                "old": self.able.get(d) is False} for d, n in phones.items()],
                    "items": [self._row(r, phones) for r in reversed(rows.values())][:40]}

    @staticmethod
    def _row(r, phones):
        n = Counter(i.state for i in r)
        first = next((i for i in r if i.state not in (DONE, DECLINED)), r[0])
        state = ASKING if n[ASKING] else "moving" if n[ACCEPTED] else DONE if n[DONE] == len(r) else "part" if n[DONE] else first.state
        total = -1 if any(i.size < 0 for i in r) else sum(i.size for i in r)
        return {"id": r[0].batch, "from": phones.get(r[0].src, "A phone"), "to": phones.get(r[0].dst, "A phone"), "toId": r[0].dst.hex(), "fromId": r[0].src.hex(),
                "kind": r[0].kind, "name": r[0].name, "count": len(r), "arrived": n[DONE], "size": total, "got": sum(i.got for i in r),
                "given": sum(i.given for i in r), "full": all(i.full or i.over for i in r), "state": state, "why": first.why}

    # ---- the thread that tells phones what changed, and looks after what waits
    def _run(self):
        while not self.stopped:
            try:
                self._round()
            except Exception as e:                  # the next round goes on
                print(f"[phones] {type(e).__name__}", flush=True)
                time.sleep(TICK)

    def _round(self):
        with self.lock:
            if not self.news and not self.stopped:
                self.wake.wait(TICK if self.trash or any(not i.over for i in self.items) else None)
            if self.stopped:
                return
            self.news = False
            self._watch()
            self._sweep()
            letters, saving, self.saving = self._letters(), self.saving, False
        if saving:
            try:
                self.server.config.save()
            except OSError:
                pass
        for s, m in letters:
            s.send(**m)

    def _watch(self):
        now, c = time.monotonic(), self.server.config
        slept, self.watched = now - self.watched > 30, now          # the laptop did: the phones get their time to come back
        with c.lock:
            known = {d for d, v in c.devices.items() if v.get("kind") != "host"}
        always = c.settings.get("p2p_always", {})
        words = {d.hex() for d in known}
        kept = {t: k for t, v in always.items() if t in words and (k := [s for s in v if s in words])}
        if kept != always:
            c.settings["p2p_always"], self.saving = kept, True
        for i in self.items:
            if i.over:
                continue
            if slept:
                i.touched = now
            if i.src not in known or i.dst not in known:
                self._end(i, FAILED, "unpaired")
            elif self.able.get(i.dst) is False:
                self._end(i, FAILED, "old")
            elif now - i.born > LIFE:
                self._end(i, FAILED, "expired")
            elif not i.full and not i.path and not self.lines[i.src] and now - max(i.touched, self.heard.get(i.src, 0)) > QUIET:
                self._end(i, FAILED, "dropped")
        self.items = [i for i in self.items if not i.over or now - i.ended < LIFE]

    def _letters(self):
        now, phones, out, there = time.monotonic(), self._phones(), [], set()
        for s in self.server.all_sessions():
            if not s.p2p or s.closed:
                continue
            d = s.device_id
            there.add(s.sid)
            fresh, before = s.sid not in self.sent, self.sent.get(s.sid)
            who = self._list(d, phones)
            if who != before:
                self.sent[s.sid] = who
                out.append((s, who))
            mine = [i for i in self.items if d in (i.src, i.dst)]
            if fresh:
                tell = [i for i in mine if not i.over or now - i.ended < RECENT or d not in i.told]
            else:
                tell = [i for i in mine if i in self.changed or i.src == d and i.given != i.said and not i.over]
            for i in tell:
                if i.over:
                    i.told.add(d)
                if i.src == d:
                    i.said = i.given
            views = [self._view(i, d, phones) for i in tell]
            if fresh:                       # what is not in here is unknown to this laptop: it was started again
                out.append((s, {"t": "p2p", "a": "items", "ids": [i.id for i in mine], "items": views[:40]}))
                views = views[40:]
            for n in range(0, len(views), 40):
                out.append((s, {"t": "p2p", "a": "items", "items": views[n:n + 40]}))
        self.sent = {k: v for k, v in self.sent.items() if k in there}
        self.changed.clear()
        return out


# ================================================================ what the page may ask for (webapp.Api has these too)
class PageApi:
    """Methods for the "Phone to phone" page. They run on pywebview's worker threads."""

    def _p2p(self, fn):
        app = self._app
        try:
            text = fn(app.server.phones)
            if text:
                app.say(text)
            return True
        except Refused as e:
            app.say(str(e), "warn")
        except BAD:
            app.say("That did not work", "warn")
        return False

    def p2p_set(self, on):
        return self._p2p(lambda p: p.set_on(bool(on)))

    def p2p_send(self, src, dst, files):
        return self._p2p(lambda p: p.send(bytes.fromhex(src), bytes.fromhex(dst), files))

    def p2p_clip(self, src, dst):
        return self._p2p(lambda p: p.ask_clip(bytes.fromhex(src), bytes.fromhex(dst)))

    def p2p_cancel(self, batch):
        return self._p2p(lambda p: p.cancel(str(batch)))

    def p2p_retry(self, batch):
        return self._p2p(lambda p: p.retry(str(batch)))

    def p2p_clear(self):
        return self._p2p(lambda p: p.clear())

    def p2p_ask_again(self, dst, src):
        """Takes back "always accept"."""
        return self._p2p(lambda p: p.set_always(bytes.fromhex(dst), bytes.fromhex(src), False))

    def p2p_browse(self, src, path=""):
        """One folder of that phone, or {"err"}. Waits for the phone, on this call's own thread."""
        from .server import PhoneError
        path = str(path or "")
        try:
            v = self._app.server.phone_list(path, device=bytes.fromhex(src))
            items = sorted((i for i in v.get("items", []) if isinstance(i, dict) and i.get("n")), key=lambda i: (not i.get("d"), str(i["n"]).lower()))
            name = v.get("name") or path.rstrip("/").rsplit("/", 1)[-1] if path else "Phone storage"
            return {"path": path, "parent": v.get("parent"), "name": clean(name, 60), "items": [
                {"n": str(i["n"])[:300], "d": bool(i.get("d")), "s": int(i.get("s", -1)), "p": str(i.get("p") or path.rstrip("/") + "/" + str(i["n"]))}
                for i in items[:4000]]}
        except PhoneError as e:
            return {"err": clean(e, 200)}
        except (OSError, WireError, *BAD):
            return {"err": "The phone did not answer. Try again"}
