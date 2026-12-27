"""Send with a code: files of any size to somebody who is not paired, straight from this laptop to theirs.

The code gives both sides a key: the sender listens with it at an iroh endpoint of its own, only for this, and the
receiver dials its public id. What can be done there is in Share._ask: look at the list and fetch what is on it.
docs/PROTOCOL.md, "Send with a code".
"""
import asyncio
import hashlib
import json
import os
import re
import secrets
import shutil
import struct
import threading
import time
from pathlib import Path

from .linkpair import CODE_ALPHABET, norm_code
from .remote import Pace, meeting_id, route_of
from .server import Server, safe_name
from .system import patient

ALPN = b"syncpad-send/1"
CODE_LEN = 10
DATA = 0x20
FRAME, FRAME_SLOW = 256 * 1024 - 1, 16 * 1024 - 1
MAX_FRAME = 1 << 20
MAX_FILES, MAX_SIZE = 20_000, 1 << 45
AT_ONCE = 4                           # files at a time: many small ones would otherwise wait for each answer
BACK = 1 << 20                        # goes on this much before the end of a part found after a restart: the end may not have reached the disk
FIND, KEEP = 45, 15 * 60              # seconds to look for the sender, and to wait for it to come back
SPARE = 200 << 20                     # stays free on the disk
STALE = 3 * 86400
MOST = 20                             # people at one code
HOURS = {"hour": 1, "day": 24, "open": None}
STAGE = re.compile(r"\.syncpad-[0-9a-f]{16}")

WHY = {
    "find": "Nobody is there with this code. Check it, and that SyncPad is open on the other device",
    "taken": "This code was for one person, and somebody has used it",
    "late": "This code is not valid any more", "stopped": "The sender stopped it", "version": "Update SyncPad on this device",
    "gone": "The other device is not there any more", "space": "There is not enough room on this disk",
    "save": "The files could not be saved here", "changed": "The files changed on the other device", "read": "The other device could not read them",
    "bad": "The other device sent something SyncPad does not understand", "off": "Turn on “Reachable from other networks” in Settings",
    "net": "This laptop is not online",
}


def key_of(code: str) -> bytes:
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    return Scrypt(salt=ALPN, length=32, n=2 ** 15, r=8, p=1).derive(code.encode())


def new_code() -> str:
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LEN))


def pretty(code: str) -> str:
    return code[:CODE_LEN // 2] + "-" + code[CODE_LEN // 2:]


def link_of(code: str) -> str:
    """After the #, so that the website is never told the code."""
    from .update import SITE
    return f"{SITE}/get#{pretty(code)}"


def read_code(text: str) -> str:
    """The code in what somebody typed, pasted or scanned: the code itself or a link that ends with it. Or ""."""
    text = str(text)[:300].strip()
    m = re.search(r"(?:/get/?#|syncpad://get/)([A-Za-z0-9-]{10,14})(?:$|[^A-Za-z0-9-])", text)
    code = norm_code(m.group(1) if m else text)
    return code if len(code) == CODE_LEN and (m or len(text) <= 16) else ""


def clean_path(p) -> list:
    """The parts of a name from the other side, each safe on its own; nothing leads out of the folder it is put in."""
    parts = [x for x in str(p)[:2000].replace("\\", "/").split("/") if x.strip(" .")]
    return [safe_name(x) for x in parts[:32]] or ["file"]


def clean_who(s) -> str:
    return "".join(c for c in str(s) if c.isprintable()).strip()[:40] or "Somebody"


def long(p) -> str:
    """Paths of more than 260 characters, which folders from elsewhere may have."""
    p = os.path.abspath(p)
    return "\\\\?\\" + p if os.name == "nt" and not p.startswith("\\\\") else p


def whole(v, lo, hi):
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise ValueError("number")
    return v


# ---- frames: length u32, then JSON or 0x20 and bytes
async def put(send, m):
    d = m if isinstance(m, bytes) else json.dumps(m, ensure_ascii=False).encode()
    await send.write_all(struct.pack(">I", len(d)) + d)


async def take(recv):
    n = struct.unpack(">I", bytes(await recv.read_exact(4)))[0]
    if not 0 < n <= MAX_FRAME:
        raise ValueError("frame")
    d = bytes(await recv.read_exact(n))
    if d[0] == DATA:
        return d
    m = json.loads(d)
    if not isinstance(m, dict):
        raise ValueError("message")
    return m


class Over(Exception):
    """It ended for good; the word is a key of WHY."""


class Rate:
    def __init__(self):
        self.mark, self.now = None, 0.0

    def at(self, done, clock=time.monotonic):
        t = clock()
        if self.mark is None:
            self.mark = (t, done)
        elif t - self.mark[0] >= 1:
            v = max(0.0, (done - self.mark[1]) / (t - self.mark[0]))
            self.now = v if not self.now else self.now * 0.6 + v * 0.4
            self.mark = (t, done)
        return self.now


class Guest:
    """Somebody who came with the code."""

    def __init__(self, id_, name):
        self.id, self.name, self.done, self.files = id_, name, 0, 0
        self.conn = None
        self.finished = self.began = False
        self.rate = Rate()


class Share:
    """Files offered with a code, until it is stopped, used up or too old."""

    def __init__(self, codes, files, name, once=True, how="day"):
        self.codes, self.files, self.name = codes, files, name
        self.id, self.code = secrets.token_hex(6), new_code()
        self.size = sum(f[2] for f in files)
        self.state, self.why = "opening", ""         # opening, ready, done, over
        self.guests, self.owner = {}, None           # endpoint id -> Guest; who has it, with once
        self.set(once, how if how in HOURS else "day")
        self.ep = None

    @property
    def live(self):
        return self.state in ("opening", "ready")

    @property
    def busy(self):
        return any(g.conn is not None and g.began and not g.finished for g in self.guests.values())

    async def run(self):
        from iroh import iroh_ffi as f
        try:
            key = await asyncio.get_running_loop().run_in_executor(None, key_of, self.code)
            ep = self.ep = await f.Endpoint.bind(self.codes.options(alpns=[ALPN], secret_key=key))
            if self.live:
                await self.codes.online(ep)
        except Exception:
            return await self.end("net")
        if not self.live:
            return await self._close()
        self.state = "ready"
        self.codes.changed()
        watch = asyncio.ensure_future(self._watch())
        try:
            while self.live:
                inc = await ep.accept_next()
                if inc is None:
                    break
                asyncio.ensure_future(self._take(inc))
        except Exception:
            pass
        finally:
            watch.cancel()
            if self.live:
                await self.end("net")

    def set(self, once, how):
        """Changed while the code is shown. Somebody who has begun keeps it."""
        self.once = bool(once)
        self.owner = next((g.id for g in self.guests.values() if g.began), None) if self.once else None
        if how in HOURS:
            self.how, self.until = how, time.time() + HOURS[how] * 3600 if HOURS[how] else None

    async def _watch(self):
        while self.live:
            await asyncio.sleep(1)
            if self.until and time.time() > self.until and not self.busy:         # who is at it may finish
                await self.end("late")

    async def _take(self, inc):
        try:
            conn = await asyncio.wait_for(self._greet(inc), 15)
        except Exception:
            return
        guest = None
        try:
            bi = await asyncio.wait_for(conn.accept_bi(), 15)
            send, recv = bi.send(), bi.recv()
            m = await asyncio.wait_for(take(recv), 15)
            who = str(conn.remote_id())
            if not isinstance(m, dict) or m.get("a") != "hello":
                return
            why = "version" if m.get("v") != 1 else "taken" if self.owner not in (None, who) else \
                "late" if not self.live or (self.until and time.time() > self.until and who not in self.guests) or len(self.guests) >= MOST and who not in self.guests else ""
            if why:
                await put(send, {"a": "no", "why": why})
                await send.finish()
                await asyncio.sleep(1)
                return
            guest = self.guests.setdefault(who, Guest(who, ""))
            guest.name = clean_who(m.get("name"))
            old, guest.conn = guest.conn, conn
            if old is not None:
                old.close(0, b"newer")
            guest.send = send
            for part in self._pages():
                await put(send, {"a": "list", "from": self.codes.name, "count": len(self.files), "size": self.size, "items": part})
            self.codes.changed()
            streams = asyncio.ensure_future(self._streams(conn, guest))
            try:
                while True:
                    m = await take(recv)
                    if not isinstance(m, dict):
                        return
                    if m.get("a") == "at":
                        guest.done, guest.files = whole(m.get("n"), 0, MAX_SIZE), whole(m.get("files"), 0, MAX_FILES)
                    elif m.get("a") == "done" and (guest.began or not self.size):
                        bad = whole(m["bad"], 0, len(self.files)) if "bad" in m else 0
                        guest.done, guest.files, guest.finished = self.size, len(self.files) - bad, True
                        await put(send, {"a": "ok"})
                        self.codes.told(f"{guest.name} has {self.name}" + (f", but {bad} of {len(self.files)} files could not be sent" if bad else ""), guest.name, f"{self.name} sent with a code")
                        if self.once:
                            await asyncio.sleep(1)
                            await self.end("", "done")
                    self.codes.changed()
            finally:
                streams.cancel()
        except Exception:
            pass
        finally:
            if guest is not None and guest.conn is conn:
                guest.conn = None
                self.codes.changed()
            try:
                conn.close(0, b"")
            except Exception:
                pass

    def _pages(self):
        """The list in frames of less than 100 KB."""
        part, n = [], 0
        for _, rel, size, mtime in self.files:
            more = len(rel.encode()) + 60
            if part and n + more > 90_000:
                yield part
                part, n = [], 0
            part.append([rel[:1500], size, mtime // 10 ** 6])
            n += more
        yield part

    @staticmethod
    async def _greet(inc):
        return await (await inc.accept()).connect()

    async def _streams(self, conn, guest):
        while True:
            bi = await conn.accept_bi()
            asyncio.ensure_future(self._ask(conn, guest, bi))

    async def _ask(self, conn, guest, bi):
        """One stream: any number of "get", one after the other. This is all a guest can do."""
        send, recv, pace = bi.send(), bi.recv(), Pace(conn)
        try:
            while True:
                m = await take(recv)
                if not isinstance(m, dict) or m.get("a") != "get":
                    return
                n, at = whole(m.get("n"), 0, len(self.files) - 1), whole(m.get("at"), 0, MAX_SIZE)
                if self.owner not in (None, guest.id) or not self.live:
                    await put(send, {"a": "no", "why": "taken" if self.live else "stopped"})
                    continue
                if self.once:
                    self.owner = guest.id
                if not guest.began:
                    guest.began = True
                    self.codes.changed()
                await self._file(conn, send, pace, n, at)
        except Exception:
            pass
        finally:
            try:
                await send.finish()
            except Exception:
                pass

    async def _file(self, conn, send, pace, n, at):
        path, _, size, mtime = self.files[n]
        run = asyncio.get_running_loop().run_in_executor

        def opened():
            f = open(long(path), "rb")
            s = os.fstat(f.fileno())
            if s.st_size != size or s.st_mtime_ns != mtime or at > size:
                f.close()
                raise ValueError("changed")
            f.seek(at)
            return f
        try:
            f = await run(None, opened)
        except (OSError, ValueError) as e:
            return await put(send, {"a": "no", "why": "read" if isinstance(e, OSError) else "changed"})
        try:
            await put(send, {"a": "go", "size": size, "at": at})
            sha, left = hashlib.sha256(), size - at
            while left:
                want = min(left, FRAME_SLOW if route_of(conn)[0] == "relay" else FRAME)

                def read():
                    d = f.read(want)
                    sha.update(d)
                    return d
                try:
                    d = await run(None, read)
                except OSError:
                    return await put(send, {"a": "no", "why": "read"})
                if len(d) != want:
                    return await put(send, {"a": "no", "why": "changed"})
                left -= want
                await pace.send(send, struct.pack(">IB", want + 1, DATA) + d)
            now = await run(None, lambda: os.stat(long(path)).st_mtime_ns)
            await put(send, {"a": "end", "sha": sha.hexdigest()} if now == mtime else {"a": "no", "why": "changed"})
        finally:
            await run(None, f.close)

    async def end(self, why, state="over"):
        if not self.live:
            return
        self.state, self.why = state, why
        self.codes.changed()
        for g in list(self.guests.values()):
            if g.conn is not None:
                try:
                    await asyncio.wait_for(put(g.send, {"a": "over", "why": why or "stopped"}), 1)
                except Exception:
                    pass
        await asyncio.sleep(0.3)
        await self._close()

    async def _close(self):
        try:
            await self.ep.close()
        except Exception:
            pass

    def view(self):
        g = [{"name": x.name, "here": x.conn is not None, "began": x.began, "finished": x.finished, "done": min(x.done, self.size), "files": x.files,
              "rate": int(x.rate.at(x.done)) if x.conn is not None and x.began and not x.finished else 0,
              "slow": x.conn is not None and route_of(x.conn)[0] == "relay"} for x in self.guests.values()]
        return {"id": self.id, "dir": "out", "code": pretty(self.code), "name": self.name, "count": len(self.files), "size": self.size, "state": self.state,
                "why": WHY.get(self.why, ""), "once": self.once, "how": self.how, "left": max(0, int(self.until - time.time())) if self.until else None, "guests": g}


class Fetch:
    """What somebody offers with a code, on its way to the folder for received files."""

    def __init__(self, codes, code):
        self.codes, self.code, self.id = codes, code, secrets.token_hex(6)
        self.state, self.why = "finding", ""         # finding, offered, active, paused, done, failed
        self.who, self.name, self.size, self.count = "", "", 0, 0
        self.items, self.print = [], ""              # (parts of the path, size)
        self.have = set()                            # numbers that are saved
        self.bad = {}                                # number -> why it could not be sent
        self.moves = {}                              # number -> lock: a try from before a dropout may still be at it
        self.part = {}                               # number -> bytes so far, of those on their way
        self.kept = 0                                # bytes of the files that are saved
        self.path = None                             # what to open afterwards
        self.stalled = self.cancelled = False
        self.conn, self.send = None, None
        self.yes, self.task = None, None
        self.rate = Rate()
        self.stage = Path(codes.save_dir()) / (".syncpad-" + hashlib.sha256(ALPN + key_of(code)).hexdigest()[:16])

    @property
    def live(self):
        return self.state in ("finding", "offered", "active")

    @property
    def done(self):
        return self.kept + sum(self.part.values())

    # ---- the way there
    async def run(self):
        self.task, self.yes = asyncio.current_task(), asyncio.Event()
        lost, wait = time.monotonic(), 0.7
        try:
            while True:
                try:
                    await self._reach()
                    self.stalled = False
                    self.codes.changed()
                    await self._visit()
                    self.state = "done"
                    self.codes.told(f"{self.name} is here", self.who, f"{self.name} received with a code", self.path)
                    return
                except Over:
                    raise
                except ValueError:
                    raise Over("bad") from None
                except Exception:                    # iroh has one error for all of it: the connection is gone
                    if self.conn is not None:
                        lost, wait = time.monotonic(), 0.7
                    self._hang_up()
                if self.who:
                    self.stalled = True
                self.codes.changed()
                if time.monotonic() - lost > (KEEP if self.who else FIND):
                    raise Over("gone" if self.who else "find")
                await asyncio.sleep(wait)
                wait = min(wait * 1.6, 8)
        except Over as e:
            self.why = str(e)
            self.state = "paused" if self.why == "gone" and self.yes.is_set() else "failed"
            if self.state == "failed" and self.why != "save":      # what has arrived stays for another try
                await self._clear()
        except asyncio.CancelledError:
            pass
        except Exception:
            self.state, self.why = "failed", "save"
        finally:
            self.stalled = False
            self._hang_up()
            self.codes.changed()

    async def _reach(self):
        rid = await asyncio.get_running_loop().run_in_executor(None, lambda: meeting_id(key_of(self.code)))
        self.conn = await asyncio.wait_for(self.codes.connect(rid), 15)

    def _hang_up(self):
        c, self.conn = self.conn, None
        if c is not None:
            try:
                c.close(0, b"")
            except Exception:
                pass

    async def _visit(self):
        bi = await self.conn.open_bi()
        send, recv = bi.send(), bi.recv()
        await put(send, {"a": "hello", "v": 1, "name": self.codes.name})
        items, size = [], 0
        while True:
            m = await asyncio.wait_for(take(recv), 30)
            if not isinstance(m, dict):
                raise ValueError
            if m.get("a") in ("no", "over"):
                raise Over(m.get("why") if m.get("why") in WHY else "bad")
            if m.get("a") != "list" or not isinstance(m.get("items"), list) or not m["items"]:
                raise ValueError
            count = whole(m.get("count"), 1, MAX_FILES)
            who = clean_who(m.get("from"))
            for rel, n, at in m["items"]:
                items.append((str(rel)[:2000], whole(n, 0, MAX_SIZE), whole(at, -1 << 60, 1 << 60)))
                size += n
            if len(items) > count or size > MAX_SIZE:
                raise ValueError
            if len(items) == count:
                break
        same = hashlib.sha256(json.dumps(items).encode()).hexdigest()
        if self.print and same != self.print:
            raise Over("changed")
        if not self.print:
            self.who, self.size, self.count, self.print = who, size, count, same
            self.items = [(clean_path(rel), n) for rel, n, _ in items]
            tops = {p[0] for p, _ in self.items}
            self.name = next(iter(tops)) if len(tops) == 1 else f"{count} files"
            await self._run(self._look)
            self.state = "offered"
            self.codes.changed()
        ear = asyncio.ensure_future(self._hear(recv))
        try:
            await self._or(ear, self.yes.wait())
            if self.state != "active":
                await self._run(self._room)
                self.state = "active"
                self.codes.changed()
            await self._or(ear, self._fetch(send))
            await self._run(self._finish)
            try:
                await put(send, {"a": "done", "bad": len(self.bad)})
                await asyncio.wait_for(asyncio.shield(ear), 5)
            except Exception:                        # it is all here, whether the sender heard it or not
                pass
        finally:
            ear.cancel()

    async def _or(self, ear, work):
        """The work, unless the sender ends it or the connection goes."""
        work = asyncio.ensure_future(work)
        try:
            await asyncio.wait({ear, work}, return_when=asyncio.FIRST_COMPLETED)
            if work.done():
                return work.result()
            ear.result()
            raise ConnectionError
        finally:
            work.cancel()

    async def _hear(self, recv):
        while True:
            m = await take(recv)
            if isinstance(m, dict) and m.get("a") == "ok":
                return
            if isinstance(m, dict) and m.get("a") == "over":
                raise Over(m.get("why") if m.get("why") in WHY else "stopped")

    async def _fetch(self, send):
        todo = iter([n for n in range(self.count) if n not in self.have and n not in self.bad])

        async def tell():
            while True:
                await put(send, {"a": "at", "n": self.done, "files": len(self.have)})
                self.codes.changed()
                await asyncio.sleep(1)

        async def work():
            bi = await self.conn.open_bi()
            for n in todo:
                await self._one(bi, n)
        all_ = [asyncio.ensure_future(x) for x in [tell(), *(work() for _ in range(AT_ONCE))]]
        try:
            await asyncio.gather(*all_[1:])
        finally:
            for t in all_:
                t.cancel()
            await asyncio.gather(*all_, return_exceptions=True)

    async def _one(self, bi, n):
        size, file = self.items[n][1], self.stage / f"{n}.part"
        send, recv = bi.send(), bi.recv()
        f = await self._run(patient, open, long(file), "ab")
        try:
            at = min(f.tell(), size)
            if size:
                self.part[n] = at
                await put(send, {"a": "get", "n": n, "at": at})
                m = await take(recv)
                if isinstance(m, dict) and m.get("a") == "no":
                    return await self._refused(n, m)
                if not isinstance(m, dict) or m.get("a") != "go" or m.get("size") != size or m.get("at") != at:
                    raise ValueError
                sha = hashlib.sha256()
                while True:
                    d = await take(recv)
                    if isinstance(d, dict):
                        break
                    if at + len(d) - 1 > size:
                        raise ValueError

                    def write():
                        f.write(memoryview(d)[1:])
                        sha.update(memoryview(d)[1:])
                    await self._run(write)
                    at += len(d) - 1
                    self.part[n] = at
                if d.get("a") == "no":
                    return await self._refused(n, d)
                if d.get("a") != "end" or at != size or d.get("sha") != sha.hexdigest():
                    f.truncate(0)
                    raise ValueError
            await self._run(f.close)
            await self._run(self._keep, n, file)
            self.part.pop(n, None)
            self.kept += size
        finally:
            await self._run(f.close)

    async def _refused(self, n, m):
        if m.get("why") not in ("read", "changed"):
            raise Over(m.get("why") if m.get("why") in WHY else "bad")
        self.bad[n] = m["why"]                       # the others are still worth having
        self.part.pop(n, None)
        if len(self.bad) == self.count:
            raise Over(m["why"])

    # ---- the disk
    async def _run(self, fn, *a):
        try:
            return await asyncio.get_running_loop().run_in_executor(None, fn, *a)
        except OSError as e:
            raise Over("space" if getattr(e, "winerror", 0) in (39, 112) or e.errno == 28 else "save") from None

    def _look(self):
        """What is here already of these very files, from before SyncPad was closed."""
        note, log = self.stage / "what", self.stage / "done"
        if not note.is_file() or note.read_text("utf-8") != self.print:
            shutil.rmtree(long(self.stage), ignore_errors=True)
            return
        if log.is_file():
            self.have = {int(x) for x in log.read_text().split() if x.isdigit() and int(x) < self.count}
        self.kept = sum(self.items[n][1] for n in self.have)
        for p in self.stage.glob("*.part"):
            if p.stem.isdigit() and int(p.stem) < self.count and int(p.stem) not in self.have:
                size = max(0, min(p.stat().st_size, self.items[int(p.stem)][1]) - BACK)
                os.truncate(p, size)
                self.part[int(p.stem)] = size

    def _room(self):
        if shutil.disk_usage(self.stage.parent).free < self.size - self.done + SPARE:
            raise Over("space")
        self.stage.mkdir(exist_ok=True)
        if os.name == "nt":
            import ctypes
            ctypes.windll.kernel32.SetFileAttributesW(str(self.stage), 2)
        (self.stage / "what").write_text(self.print, "utf-8")

    def _keep(self, n, file):
        with self.moves.setdefault(n, threading.Lock()):
            if n not in self.have:
                self._move(n, file)

    def _move(self, n, file):
        parts = self.items[n][0]
        folder = self.stage.joinpath("tree", *parts[:-1])
        os.makedirs(long(folder), exist_ok=True)
        to = Server._place(Path(long(file)), Path(long(folder)), parts[-1])
        try:                                         # Windows asks before it starts a program from elsewhere
            with open(f"{to}:Zone.Identifier", "w") as z:
                z.write("[ZoneTransfer]\r\nZoneId=3\r\n")
        except OSError:
            pass
        with patient(open, self.stage / "done", "a") as f:
            f.write(f"{n}\n")
        self.have.add(n)

    def _finish(self):
        folder, tops = self.stage.parent, []
        for p in sorted((self.stage / "tree").iterdir()):
            tops.append(Server._place(p, folder, p.name))         # waits when a virus scanner still has one of the files open
        self.path = tops[0] if len(tops) == 1 else folder
        shutil.rmtree(long(self.stage), ignore_errors=True)

    async def _clear(self):
        await asyncio.get_running_loop().run_in_executor(None, lambda: shutil.rmtree(long(self.stage), ignore_errors=True))

    def view(self):
        first = [["/".join(p), n] for p, n in self.items[:200]]
        return {"id": self.id, "dir": "in", "code": pretty(self.code), "who": self.who, "name": self.name, "count": self.count, "size": self.size, "items": first,
                "state": self.state, "why": WHY.get(self.why, ""), "done": self.done, "files": len(self.have), "bad": len(self.bad), "stalled": self.stalled,
                "rate": int(self.rate.at(self.done)) if self.state == "active" and not self.stalled else 0,
                "slow": self.conn is not None and route_of(self.conn)[0] == "relay"}


class Codes:
    """All of it on this laptop. remote(): the running remote.Remote, or None. From any thread."""

    def __init__(self, remote, save_dir, name, on_change=lambda: None, on_event=lambda text, who, what, path: None):
        self.remote, self.save_dir, self.on_change, self.on_event = remote, save_dir, on_change, on_event
        self.name = clean_who(name)
        self.all = []                                # newest first
        self._awake = False
        self._lock = threading.Lock()

    # ---- what the two use
    def options(self, **more):
        return self.remote().options(**more)

    async def online(self, ep):
        await asyncio.wait_for(ep.online(), 20)

    async def connect(self, rid):
        from iroh import iroh_ffi as f
        return await self.remote()._ep.connect(f.EndpointAddr(f.EndpointId.from_string(rid), None, []), ALPN)

    def changed(self):
        self.on_change()

    def told(self, text, who, what, path=None):
        self.on_event(text, who, what, path)

    # ---- what the window asks
    def _start(self, thing):
        with self._lock:
            self.all.insert(0, thing)
            self.all = [x for i, x in enumerate(self.all) if i < 20 or x.live]
        asyncio.run_coroutine_threadsafe(thing.run(), self.remote()._loop)
        self.changed()
        return thing.id

    def _ready(self):
        r = self.remote()
        if r is None:
            raise ValueError(WHY["off"])
        if r._ep is None or r._loop is None or r._loop.is_closed():
            raise ValueError(WHY["net"])

    def offer(self, paths, once=True, how="day"):
        """The id of a new code for these files and folders; ValueError says why not."""
        from .linkdrag import spread
        self._ready()
        files, dirs = spread(paths)
        listed = []
        for p, d in zip(files, dirs):
            try:
                s = os.stat(long(p))
            except OSError:
                continue
            listed.append((p, f"{d}/{os.path.basename(p)}" if d else os.path.basename(p), s.st_size, s.st_mtime_ns))
        if not listed:
            raise ValueError("There is nothing in it to send")
        if len(listed) > MAX_FILES:
            raise ValueError(f"More than {MAX_FILES} files. Zip the folder first")
        name = os.path.basename(os.path.abspath(paths[0])) if len(paths) == 1 else f"{len(paths)} items" if any(dirs) else f"{len(listed)} files"
        return self._start(Share(self, listed, name, bool(once), how))

    def get(self, text):
        code = read_code(text)
        if not code:
            raise ValueError("That is not a SyncPad code. It has 10 letters and digits")
        self._ready()
        for x in self.all:
            if x.code == code and x.live:
                if isinstance(x, Share):
                    raise ValueError("That is this laptop's own code")
                return x.id
        with self._lock:                             # an earlier try has the same folder: taking its row away later would empty it
            self.all = [x for x in self.all if not (isinstance(x, Fetch) and x.code == code and x.state in ("paused", "failed"))]
        self._tidy()
        return self._start(Fetch(self, code))

    def _tidy(self):
        """Parts nobody came back for."""
        try:
            for p in Path(self.save_dir()).iterdir():
                if STAGE.fullmatch(p.name) and (p / "what").is_file() and time.time() - p.stat().st_mtime > STALE and not any(getattr(x, "stage", None) == p for x in self.all):
                    shutil.rmtree(long(p), ignore_errors=True)
        except OSError:
            pass

    def _find(self, id_):
        return next((x for x in list(self.all) if x.id == id_), None)

    def _soon(self, coro):
        r = self.remote()
        if r is None or r._loop is None or r._loop.is_closed():
            coro.close()
            return
        asyncio.run_coroutine_threadsafe(coro, r._loop)

    def accept(self, id_):
        x = self._find(id_)
        if isinstance(x, Fetch) and x.state == "offered":
            async def yes():
                x.yes.set()
            self._soon(yes())

    def again(self, id_):
        """Goes on with one that lost the sender."""
        x = self._find(id_)
        if isinstance(x, Fetch) and x.state == "paused":
            self._ready()
            x.state, x.why = "active", ""
            yes = x.yes

            async def run():
                task = asyncio.ensure_future(x.run())
                await asyncio.sleep(0)
                if yes.is_set():
                    x.yes.set()
                await task
            self._soon(run())

    def stop(self, id_):
        """Ends it, or takes one that is over off the list."""
        x = self._find(id_)
        if x is None:
            return
        if isinstance(x, Share) and x.live:
            self._soon(x.end("stopped"))
            return
        with self._lock:
            self.all.remove(x)
        if isinstance(x, Fetch) and x.state != "done":
            async def end():
                if x.task is not None and not x.task.done():
                    x.task.cancel()
                    await asyncio.wait([x.task], timeout=5)
                await x._clear()
            self._soon(end())
        self.changed()

    def close(self):
        """SyncPad goes. What came so far stays, to go on with the same code."""
        for x in list(self.all):
            if isinstance(x, Share) and x.live:
                self._soon(x.end("stopped"))
        self.awake(False)

    @property
    def moving(self):
        return any(x.busy if isinstance(x, Share) else x.state == "active" and not x.stalled for x in list(self.all))

    def awake(self, on=None):
        """Windows does not sleep in the middle of a transfer. Always from the same thread."""
        on = self.moving if on is None else on
        if on != self._awake and os.name == "nt":
            import ctypes
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000001 if on else 0x80000000)
        self._awake = on

    def state(self):
        return [x.view() for x in list(self.all)]


class PageApi:
    """For the window: every name starts with codes_."""

    def _codes(self, fn, *a):
        try:
            return {"id": fn(*a)}
        except ValueError as e:
            return {"error": str(e)}

    def codes_pick(self, folder=False):
        import webview
        w = self._app.window
        kind = webview.FileDialog.FOLDER if folder else webview.FileDialog.OPEN
        paths = w.create_file_dialog(kind, **({} if folder else {"allow_multiple": True})) if w else None
        return self._codes(self._app.codes.offer, list(paths)) if paths else None

    def codes_set(self, id_, once, how):
        x = self._app.codes._find(str(id_))
        if isinstance(x, Share) and x.live:
            x.set(once, str(how))

    def codes_get(self, text):
        return self._codes(self._app.codes.get, str(text))

    def codes_accept(self, id_):
        self._app.codes.accept(str(id_))

    def codes_again(self, id_):
        return self._codes(self._app.codes.again, str(id_))

    def codes_stop(self, id_):
        self._app.codes.stop(str(id_))

    def codes_qr(self, id_):
        from .webapp import qr_svg
        x = self._app.codes._find(str(id_))
        return {"qr": qr_svg(link_of(x.code)), "link": link_of(x.code)} if isinstance(x, Share) else None

    def codes_copy(self, id_, link=True):
        from . import winclip
        x, clip = self._app.codes._find(str(id_)), self._app.server.clip
        if x is None:
            return False
        text = link_of(x.code) if link else pretty(x.code)
        return bool(clip.put(text, secret=True) if clip else winclip.set_text(text, True))

    def codes_open(self, id_):
        """Shows what came in its folder; it never starts anything."""
        import subprocess
        x = self._app.codes._find(str(id_))
        if isinstance(x, Fetch) and x.path:
            if x.path != x.stage.parent and x.path.exists():
                subprocess.Popen(f'explorer /select,"{x.path}"')
            else:
                os.startfile(x.stage.parent)
