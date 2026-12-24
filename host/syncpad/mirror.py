"""The phone's screen on the laptop: the engine between the phone's channel (kind 6) and the page.

The phone sends H.264 (see docs/PROTOCOL.md, "Phone screen on the laptop"). This laptop does not decode it:
it hands each picture to the SyncPad window through a WebSocket on loopback, where the browser's own decoder
draws it, and carries acknowledgements, touches and typing back. When the page falls behind, pictures are
dropped up to the next key picture and never queued, so what shows is always recent.

Nothing that is typed, no picture and no sound is ever written to a log or a file, except the picture the person
takes with the camera button (Mirror.keep_picture).
"""
import base64
import hashlib
import hmac
import io
import json
import math
import secrets
import socket
import struct
import threading
import time
from collections import deque

from . import video, wire
from .wire import M_ACK, M_SCROLL, M_SOUND, M_TOUCH, MIRROR_SCROLL, MIRROR_SOUND, MIRROR_TOUCH, WireError

CONTROLS = ("shell", "addon", "off", "none")
NAV = ("back", "home", "recents", "notifications", "quick", "volup", "voldown")
MODS = ("ctrl", "shift", "alt")
WHYS = ("user", "locked", "replaced", "error")
SOUNDS = ("off", "ask", "denied", "partial", "on", "old", "error")     # what the phone says about its sound
DOWN, MOVE, UP, CANCEL = range(4)
CABLE_FIRST = "Connect the phone with a cable first"
PICTURE_MOST = 48 * 1024 * 1024      # bytes of one picture taken here, as PNG
BAD = (ValueError, TypeError, KeyError, AttributeError, OverflowError, struct.error, RecursionError)


def number(v, lo, hi):
    """A finite JSON number as an int within bounds. Anything else is refused, true and false too."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise ValueError("not a number")
    return max(lo, min(hi, int(v)))


# ================================================================ a small WebSocket server (RFC 6455)
class WsError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


TEXT, BINARY, CLOSE, PING, PONG = 1, 2, 8, 9, 10


class Ws:
    """One accepted WebSocket, the server's end. send() is thread safe, recv() is for one thread."""

    LIMIT = 256 * 1024          # a whole message from the page

    def __init__(self, sock, early=b""):
        self.sock, self._early, self._lock = sock, early, threading.Lock()

    def send(self, op, data):
        n = len(data)
        head = bytes([0x80 | op]) + (bytes([n]) if n < 126 else struct.pack(">BH", 126, n) if n < 65536
                                     else struct.pack(">BQ", 127, n))
        with self._lock:
            self.sock.sendall(head + data)

    def _read(self, n):
        out, self._early = self._early[:n], self._early[n:]
        return out + wire.recv_exact(self.sock, n - len(out)) if len(out) < n else out

    def recv(self):
        """The next text message, or None once the page said goodbye."""
        parts, size = None, 0
        while True:
            a, b = self._read(2)
            fin, op, n = a & 0x80, a & 15, b & 0x7F
            if a & 0x70 or not b & 0x80 or op not in (0, TEXT, BINARY, CLOSE, PING, PONG):
                raise WsError(1002)
            if op >= CLOSE and (n > 125 or not fin):
                raise WsError(1002)
            if n == 126:
                n = int.from_bytes(self._read(2), "big")
            elif n == 127:
                n = int.from_bytes(self._read(8), "big")
            if size + n > self.LIMIT:
                raise WsError(1009)
            mask = self._read(4)
            data = self._read(n)
            if n:
                key = (mask * (n // 4 + 1))[:n]
                data = (int.from_bytes(data, "big") ^ int.from_bytes(key, "big")).to_bytes(n, "big")
            if op == PING:
                self.send(PONG, data)
            elif op == CLOSE:
                try:
                    self.send(CLOSE, data[:2])
                except OSError:
                    pass
                return None
            elif op == BINARY:
                raise WsError(1003)
            elif op == TEXT or op == 0:
                if (op == TEXT) != (parts is None):
                    raise WsError(1002)
                parts = [data] if parts is None else [*parts, data]
                size += n
                if len(parts) > 1000:
                    raise WsError(1009)
                if fin:
                    try:
                        return b"".join(parts).decode("utf-8")
                    except UnicodeDecodeError:
                        raise WsError(1007) from None

    def close(self):
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()


class Door:
    """Listens on loopback for the page of one session. One page at a time; a key opens it once."""

    HANDSHAKE = 5.0
    WAITING = 4                 # connections that have not shown the key yet

    def __init__(self, on_page, on_key):
        self.on_page, self.on_key = on_page, on_key
        self.key, self.taken, self.closed = secrets.token_hex(16), False, False
        self.lock, self.socks = threading.Lock(), set()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            self.sock.bind(("127.0.0.1", 0))
            self.sock.listen(8)
        except OSError:
            self.sock.close()
            raise
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True, name="syncpad-mirror-door").start()

    def _accept(self):
        while True:
            try:
                s, addr = self.sock.accept()
            except OSError:
                return
            with self.lock:
                ok = not self.closed and addr[0] == "127.0.0.1" and len(self.socks) < self.WAITING + self.taken
                if ok:
                    self.socks.add(s)
            if ok:
                threading.Thread(target=self._serve, args=(s,), daemon=True, name="syncpad-mirror-page").start()
            else:
                s.close()

    def _serve(self, s):
        mine = False
        try:
            early = self._handshake(s)
            if early is None:
                return
            mine = True
            s.settimeout(None)
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 256 * 1024)       # little is hidden in here
            ws = Ws(s, early)
            try:
                self.on_page(ws)
            except WsError as e:
                ws.send(CLOSE, struct.pack(">H", e.code))
                s.shutdown(socket.SHUT_WR)
                s.settimeout(1)                     # closing with something unread would lose the reason
                end = time.monotonic() + 1
                while time.monotonic() < end and s.recv(65536):
                    pass
        except (OSError, WireError, ValueError):
            pass
        finally:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            s.close()
            with self.lock:
                self.socks.discard(s)
                if mine:
                    self.key, self.taken = secrets.token_hex(16), False
                    mine = not self.closed
            if mine:
                self.on_key()

    def _handshake(self, s):
        """What came after the request, once the page showed the key; None after refusing."""
        end, data = time.monotonic() + self.HANDSHAKE, b""
        while b"\r\n\r\n" not in data:
            left = end - time.monotonic()
            if left <= 0 or len(data) > 8192:
                return None
            s.settimeout(left)
            d = s.recv(4096)
            if not d:
                return None
            data += d
        head, _, early = data.partition(b"\r\n\r\n")
        first, *lines = head.decode("latin-1").split("\r\n")
        h = {}
        for line in lines:
            k, _, v = line.partition(":")
            h[k.strip().lower()] = v.strip()
        code = self._refusal(first.split(" "), h)
        if code:
            s.sendall(f"HTTP/1.1 {code}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode())
            return None
        accept = base64.b64encode(hashlib.sha1(
            h["sec-websocket-key"].encode("latin-1") + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest()).decode()
        try:
            s.sendall(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                       f"Sec-WebSocket-Accept: {accept}\r\n\r\n").encode())
        except OSError:
            with self.lock:
                self.taken = False
            raise
        return early

    def _refusal(self, first, h):
        if len(first) != 3 or first[0] != "GET" or first[2] != "HTTP/1.1":
            return "400 Bad Request"
        origin = h.get("origin")
        if origin is not None and origin != "null" and not origin.lower().startswith("file://"):
            return "403 Forbidden"                  # some website in a browser
        if h.get("host", "").lower() not in (f"127.0.0.1:{self.port}", f"localhost:{self.port}"):
            return "403 Forbidden"
        try:
            nonce = len(base64.b64decode(h.get("sec-websocket-key", ""), validate=True))
        except ValueError:
            nonce = 0
        if (h.get("upgrade", "").lower() != "websocket" or "upgrade" not in h.get("connection", "").lower()
                or h.get("sec-websocket-version") != "13" or nonce != 16):
            return "400 Bad Request"
        with self.lock:
            if not hmac.compare_digest(first[1].encode("latin-1"), b"/" + self.key.encode()):
                return "403 Forbidden"
            if self.taken or self.closed:
                return "409 Conflict"
            self.taken = True
        return None

    def close(self):
        with self.lock:
            self.closed = True
            socks = list(self.socks)
        self.sock.close()
        for s in socks:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            s.close()                               # on Windows a shutdown alone leaves a waiting recv() waiting


# ================================================================ one session
class Show:
    """One phone's screen while it is on: the phone's channel on one side, the page on the other."""

    QUEUED, QUEUED_BYTES = 12, 6 * 1024 * 1024      # pictures the page has not taken off our hands
    LATE = 1.5                  # s a picture may stay unanswered before the page counts as behind
    SYNC_EVERY = 1.0            # s between two requests for a key picture
    ALONE = 2.0                 # s without a page before the phone is told to rest
    SOUNDS, SOUND_BYTES = 10, 4096                  # packets of 20 ms that may wait for the page, and the largest one
    SOUND_ACK = 5               # packets for each answer to the phone

    def __init__(self, ch, device_id, rid, name, addr, m, on_key, hears=False):
        self.ch, self.device_id, self.rid, self.name, self.addr = ch, device_id, rid, name, addr
        self.w = self.h = 0
        self.size(m)
        self.locked = False
        self.set_control(m.get("control"))
        self.why = ""
        self.control_seen = time.monotonic()
        self.cv, self.closed = threading.Condition(), False
        self.page = None
        self.left_at = time.monotonic()
        self.queue, self.pending = deque(), 0       # (op, data, number or 0), bytes waiting
        self.hears = hears                          # this phone can send its sound
        self.sound, self.sound_on = "off", False    # what the phone says, what the page asked for
        self.sounds = deque()                       # apart from the pictures: neither waits for the other
        self.sound_got = self.sound_left = 0        # packets that came, and those the page was too slow for
        self.need_key = True                        # nothing may be shown before a key picture
        self.need_since = time.monotonic()
        self.out = {}                               # number -> when it came, for what the page has yet to answer
        self.sent = self.skipped = 0                # newest number given to the page, newest one dropped
        self.sync_at = -1e9
        self.page_paused = self.told_pause = False
        self._pause_lock = threading.Lock()
        self.held, self.at = False, (0, 0)
        self.began = time.monotonic()
        self.bytes, self.waits, self.ms, self.stat_at = 0, [], 0, time.monotonic()
        self.door = Door(self.serve_page, on_key)

    # ---- to the phone
    def tell(self, data):
        try:
            self.ch.send(data if isinstance(data, bytes) else json.dumps(data).encode())
        except OSError:
            pass                # the reading side notices and ends the session

    def ack(self, n):
        self.tell(struct.pack(">BI", M_ACK, n & 0xFFFFFFFF))

    def sync(self, every=None):
        now = time.monotonic()
        with self.cv:
            if now - self.sync_at < (self.SYNC_EVERY if every is None else every):
                return
            self.sync_at = now
        self.tell({"t": "sync"})

    def pause(self):
        """Tells the phone to rest or go on, whichever is right by now."""
        with self._pause_lock:
            with self.cv:
                want = self.page_paused if self.page else time.monotonic() - self.left_at >= self.ALONE
            if want != self.told_pause:
                self.told_pause = want
                self.tell({"t": "pause", "v": want})

    # ---- from the phone
    def size(self, m):
        w, h = number(m["w"], 0, 65535), number(m["h"], 0, 65535)
        if w and h:
            self.w, self.h = w, h

    def set_control(self, v):
        self.control = v if v in CONTROLS else "none"

    def geometry(self):
        return json.dumps({"t": "geom", "w": self.w, "h": self.h}).encode()

    def told(self, m):
        """JSON from the phone. True when the state changed; the session is over once `why` is set."""
        t = m.get("t")
        if t == "geom":
            self.size(m)
            with self.cv:
                if self.page:
                    self.queue.append((TEXT, self.geometry(), 0))
                    self.cv.notify_all()
            return True
        if t == "control":
            self.set_control(m.get("v"))
            return True
        if t == "locked":
            self.locked = m.get("v") is True
            return True
        if t == "sound":
            self.sound = m.get("s") if m.get("s") in SOUNDS else "error"
            return True
        if t == "bye":
            self.why = m.get("why") if m.get("why") in WHYS else "error"
        return False

    def heard_sound(self, d):
        """A packet of sound: on to the page as it is. When the page is slow the oldest go, so what plays stays recent."""
        _, _, n, codec, _ = MIRROR_SOUND.unpack_from(d)
        if codec not in (1, 2) or len(d) - MIRROR_SOUND.size > self.SOUND_BYTES:
            return
        with self.cv:
            self.bytes += len(d)
            self.sound_got += 1
            answer = self.sound_got % self.SOUND_ACK == 0
            if self.page and self.sound_on and not self.page_paused:
                if len(self.sounds) >= self.SOUNDS:
                    self.sounds.popleft()
                    self.sound_left += 1
                self.sounds.append(d)
                self.cv.notify_all()
        if answer:
            self.tell({"t": "sound", "n": n})

    def ask_sound(self, on):
        with self.cv:
            was, self.sound_on = self.sound_on, on and self.hears
            if on:
                self.sound = "off"                    # what the phone said before is no answer to this
            else:
                self.sounds.clear()
        if self.hears and (on or was):
            self.tell({"t": "sound", "v": on})

    def picture(self, d):
        _, flags, n, *_ = video.HEAD.unpack_from(d)
        if flags & video.ALIVE:
            self.ack(0)
            with self.cv:
                if self.page and not self.queue:
                    self.queue.append((BINARY, d, 0))
                    self.cv.notify_all()
            return
        if flags not in (0, video.KEY) or not n or len(d) == video.HEAD.size:
            return
        key = flags == video.KEY
        if key:
            body = d[video.HEAD.size:]
            try:
                d = d[:video.HEAD.size] + video.tidy_sps(body)
            except BAD:
                pass
        now, ask, ack = time.monotonic(), False, 0
        with self.cv:
            self.bytes += len(d)
            if not self.page or self.page_paused:
                self._drop(n, now)
            elif key:
                self._clear()                       # it replaces everything before it
                self.out.clear()
                self.need_key = False
            elif not self.need_key and (sum(1 for q in self.queue if q[2]) >= self.QUEUED or self.pending > self.QUEUED_BYTES
                                        or now - next(iter(self.out.values()), now) > self.LATE):
                self._drop(n, now)
                ask = True
            elif self.need_key:
                self._drop(n, now)
                ask = True
            if not self.need_key:
                self.queue.append((BINARY, d, n))
                self.pending += len(d)
                self.out[n] = now
                self.sent = n
                self.cv.notify_all()
            elif not self.out or not self.page:
                ack = self.skipped                  # the page owes nothing: the phone shall not wait for this one
        if ack:
            self.ack(ack)
        if ask:
            self.sync()

    def _clear(self):
        for q in self.queue:
            if q[2]:
                self.out.pop(q[2], None)
                self.skipped = max(self.skipped, q[2])
        self.queue = deque(q for q in self.queue if q[0] == TEXT)
        self.pending = 0

    def _drop(self, n, now):
        """Leaves out this picture, and with it all up to the next key picture."""
        if not self.need_key:
            self.need_key, self.need_since = True, now
        self._clear()
        self.skipped = max(self.skipped, n)

    # ---- the page
    def serve_page(self, ws):
        with self.cv:
            if self.closed:
                return
            self.page, self.page_paused = ws, False
            self.need_key, self.need_since = True, time.monotonic()
            self.out.clear()
            self.sent = 0
            self.queue = deque([(TEXT, self.geometry(), 0)])
            self.pending = 0
            self.sounds.clear()
        threading.Thread(target=self._write, args=(ws,), daemon=True, name="syncpad-mirror-write").start()
        try:
            self.pause()
            self.sync(0)
            while (text := ws.recv()) is not None:
                try:
                    self.heard(json.loads(text))
                except BAD:
                    continue
        finally:
            with self.cv:
                self.page, self.page_paused = None, False
                self.left_at = time.monotonic()
                self.need_key = True
                self._clear()
                self.out.clear()
                self.cv.notify_all()
            self.release()
            self.ask_sound(False)

    def _write(self, ws):
        try:
            while True:
                with self.cv:
                    self.cv.wait_for(lambda: self.queue or self.sounds or self.page is not ws or self.closed)
                    if self.page is not ws or self.closed:
                        return
                    op, data, n = (BINARY, self.sounds.popleft(), 0) if self.sounds else self.queue.popleft()
                    if n:
                        self.pending -= len(data)
                ws.send(op, data)
        except OSError:
            try:
                ws.sock.shutdown(socket.SHUT_RDWR)       # wakes the reader, which tidies up
            except OSError:
                pass
            ws.sock.close()

    def heard(self, m):
        t = m.get("t")
        if t == "ack":
            self._answered(number(m["n"], 0, 0xFFFFFFFF))
        elif t == "touch":
            self._touch(number(m["a"], -1, 4), number(m["x"], 0, 65535), number(m["y"], 0, 65535))
        elif t == "scroll":
            x, y = number(m["x"], 0, 65535), number(m["y"], 0, 65535)
            dx, dy = number(m.get("dx", 0), -32768, 32767), number(m.get("dy", 0), -32768, 32767)
            if dx or dy:
                self.tell(MIRROR_SCROLL.pack(M_SCROLL, x, y, dx, dy))
        elif t == "nav":
            if m.get("a") in NAV:
                self.tell({"t": "nav", "a": m["a"]})
        elif t == "text":
            s = m["s"]
            if isinstance(s, str):
                s = s.replace("\r\n", "\n").replace("\r", "\n")
                s = "".join(c for c in s if c in "\n\t" or (c >= " " and not "\ud800" <= c <= "\udfff" and c != "\x7f"))
                for i in range(0, len(s), 4000):         # a frame to the phone holds 64 KiB
                    self.tell({"t": "text", "s": s[i:i + 4000]})
        elif t == "key":
            k, mods = m["k"], m.get("m") or []
            if isinstance(k, str) and 0 < len(k) <= 24 and k.isprintable() and isinstance(mods, list):
                self.tell({"t": "key", "k": k, "m": [x for x in MODS if x in mods]})
        elif t == "sound" and isinstance(m["v"], bool):
            self.ask_sound(m["v"])
        elif t == "sync":
            with self.cv:                                # its decoder starts over: what it owes will never come
                self._clear()
                self.out.clear()
                self.need_key, self.need_since = True, time.monotonic()
            self.sync(0.25)
        elif t == "pause" and isinstance(m["v"], bool):
            with self.cv:
                self.page_paused = m["v"]
                self._clear()
                self.sounds.clear()
                self.out.clear()
                self.need_key, self.need_since = True, time.monotonic()
            if m["v"]:
                self.release()
            self.pause()
            if not m["v"]:
                self.sync(0)

    def _answered(self, n):
        now = time.monotonic()
        with self.cv:
            if not 0 < n <= self.sent:
                return
            if n in self.out:
                self.waits.append(now - self.out[n])
            for k in [k for k in self.out if k <= n]:
                del self.out[k]
            if not self.out and self.need_key:
                n = max(n, self.skipped)
        self.ack(n)

    # ---- touch
    def _touch(self, a, x, y):
        if a == DOWN and self.held:
            self.release()
        if a not in (DOWN, MOVE, UP, CANCEL) or (a != DOWN and not self.held):
            return
        self.held, self.at = a in (DOWN, MOVE), (x, y)
        ms = int((time.monotonic() - self.began) * 1000) & 0xFFFFFFFF
        self.tell(MIRROR_TOUCH.pack(M_TOUCH, a, x, y, ms))

    def release(self):
        if self.held:
            self._touch(CANCEL, *self.at)

    # ---- once a second
    def tick(self):
        self.pause()
        now, ack = time.monotonic(), 0
        with self.cv:
            stuck = self.page and not self.page_paused and self.need_key and now - self.need_since > 2 * self.SYNC_EVERY
            if stuck:                                    # the page will not answer what it got: start afresh
                self.out.clear()
                ack = self.skipped
        if ack:
            self.ack(ack)
        if stuck:
            self.sync()

    def stats(self):
        now = time.monotonic()
        with self.cv:
            waits, self.waits = self.waits, []
            size, self.bytes = self.bytes, 0
            took, self.stat_at = max(now - self.stat_at, 0.001), now
            if waits:
                self.ms = round(sum(waits) / len(waits) * 1000)
            return {"ms": self.ms, "kbps": round(size * 8 / 1000 / took), "sound": self.sound_got, "sound_left": self.sound_left}

    def close(self, stop=False):
        with self.cv:
            if self.closed:
                return
            self.closed = True
            self.cv.notify_all()
        self.door.close()
        if stop:
            self.tell({"t": "stop"})
        self.ch.close()


# ================================================================ what the window uses
class Asked:
    def __init__(self, session):
        self.rid, self.device_id = secrets.token_hex(4), session.device_id
        self.at = self.seen = time.monotonic()


class Mirror:
    """emit(kind, data) reaches the page, say(text) shows a toast. `starter` starts the cable helper: () -> (ok, message)."""

    GONE = 10.0                 # s the phone's control session may be missing
    ANSWER = 120.0              # s for the person to answer on the phone
    TICK = 1.0

    def __init__(self, server, emit, say):
        self.server, self.emit, self.say = server, emit, say
        self.starter = None
        self.lock = threading.RLock()
        self.emit_lock = threading.Lock()           # taken before `lock`, never while holding it
        self.picture_path = ""                      # the last one taken here
        self.live = self.asked = None
        self.outcome = None                         # (state, why) of the last session, until the next
        self.stale = False                          # the phone went away since that outcome
        self.last = None                            # (device id, rid) of the last session
        self.watching = self.setting = self.closed = False
        self.wake = threading.Event()

    # ---- what there is
    def _control(self, device_id=None):
        """The phone's control session: this phone's, or the newest one, those that can do this first."""
        all_ = [s for s in self.server.all_sessions() if device_id is None or s.device_id == device_id]
        return next((s for s in reversed(all_) if s.mirror), all_[-1] if all_ else None)

    def _phones(self):
        c = self.server.config
        with c.lock:
            return [{**v, "id": k.hex()} for k, v in c.devices.items() if v.get("kind") != "host"]

    def _known(self, device_id):
        c = self.server.config
        return device_id in c.devices and not c.is_host(device_id)

    def state(self):
        with self.lock:
            live, asked = self.live, self.asked
            out = {"state": "none", "name": "", "via": "", "why": "", "w": 0, "h": 0, "control": "none", "locked": False, "ws": None,
                   "sound": "off", "sound_set": self.sound_set(), "id": "", "tips": self.server.config.settings.get("mirror_tips") is not True}
            if live:
                s = self._control(live.device_id)
                out["sound"] = live.sound if live.hears else "old" if s and s.sound == 0 else "app"
                out.update(state="live", id=live.device_id.hex(), name=live.name, via=self._via(live.addr, s), w=live.w, h=live.h, control=live.control, locked=live.locked,
                           ws={"port": live.door.port, "key": live.door.key})
                return out
            s = self._control(asked.device_id if asked else None)
            why = self.outcome[1] if self.outcome else ""
            if s:
                out.update(state="ready" if s.mirror else "old", id=s.device_id.hex(), name=s.model, via=s.via)
                if asked:
                    out["state"] = "asking"
                elif self.outcome and s.mirror and not self.stale:
                    out.update(state=self.outcome[0], why=why)
                return out
            phones = self._phones()
            if phones:
                last = max(phones, key=lambda v: v.get("seen") or 0)
                out.update(state="asking" if asked else "away", id=last["id"], name=str(last["name"]), why="" if asked else why)
            return out

    def sound_set(self):
        """The person's choice for the sound: whether to play it here, how loud, and muted or not."""
        s = self.server.config.settings
        v = s.get("sound_volume")
        return {"on": s.get("sound_on") is True, "volume": v if type(v) is int and 0 <= v <= 100 else 100, "mute": s.get("sound_mute") is True}

    def tips_seen(self):
        """The three hints on how to use the phone from here are shown once."""
        c = self.server.config
        with c.lock:
            if c.settings.get("mirror_tips") is True:
                return
            c.settings["mirror_tips"] = True
        c.save()

    def set_sound(self, m):
        c, new = self.server.config, {}
        try:
            for k in ("on", "mute"):
                if isinstance(m.get(k), bool):
                    new["sound_" + k] = m[k]
            if "volume" in m:
                new["sound_volume"] = number(m["volume"], 0, 100)
        except BAD:
            return
        with c.lock:
            if not new or all(c.settings.get(k) == v for k, v in new.items()):
                return
            c.settings.update(new)
        c.save()

    def keep_picture(self, data):
        """The picture the page took of the phone (PNG, base64): saved where files from the phone go, and copied.
        {"name", "copied"}, or None when it is no picture or could not be saved."""
        from PIL import Image

        from . import winclip
        try:
            if not isinstance(data, str) or len(data) > PICTURE_MOST * 4 // 3 + 4:
                return None
            png = base64.b64decode(data, validate=True)
            im = Image.open(io.BytesIO(png), formats=("PNG",))
            if not 0 < im.width * im.height <= 50_000_000:
                return None
            im.load()                                   # whole, so that nothing broken is saved
            folder, name = self.server.save_dir(), time.strftime("Phone screen %Y-%m-%d %H.%M.%S")
            for i in range(1, 100):
                path = folder / f"{name}{f' ({i})' if i > 1 else ''}.png"
                try:
                    with open(path, "xb") as f:
                        f.write(png)
                    break
                except FileExistsError:
                    continue
            else:
                return None
        except (ValueError, OSError, SyntaxError, Image.DecompressionBombError):
            return None
        self.picture_path = str(path)
        try:
            copied = bool(winclip.set_picture(png))
        except (OSError, ValueError, MemoryError):
            copied = False
        return {"name": path.name, "copied": copied}

    @staticmethod
    def _via(addr, session):
        if addr[0] == "127.0.0.2":
            return "Internet"
        return "USB" if addr[0] == "127.0.0.1" or (session and session.cable) else "Wi-Fi"

    def _tell(self):
        with self.emit_lock:                        # in order: the page must end up with the newest
            try:
                self.emit("mirror", self.state())
            except Exception:
                pass

    def refresh(self):
        """Phones came, went or were forgotten, or the page wants the state again."""
        with self.lock:
            live, asked = self.live, self.asked
            s = self._control()
            if not s:
                self.stale = self.outcome is not None
            elif self.stale:
                self.outcome, self.stale = None, False
            forgotten = live and not self._known(live.device_id)
            if asked and not self._known(asked.device_id):
                self.asked = None
        if forgotten:
            self._finish(live, "", stop=True)
        else:
            self._tell()

    # ---- what the person does
    def start(self):
        ask = None
        with self.lock:
            if self.closed:
                return
            s = self._control()
            if not self.live and not self.asked:
                if s and s.mirror:
                    ask = self.asked = Asked(s)
                    self.outcome = None
                    self._watch()
                elif s:
                    self.say("Update SyncPad on the phone first")
                elif self._phones():
                    self.say("Open SyncPad on the phone first")
                else:
                    self.say("Pair a phone first")
        if ask:
            s.send(t="mirror", a="start", rid=ask.rid, w=1920, fps=60, far=s.via == "Internet")
        self._tell()

    def stop(self):
        with self.lock:
            live, asked = self.live, self.asked
            self.asked = self.outcome = None
            target = live or asked
        if live:
            self._finish(live, "", stop=True)
        if target:
            self._stop_phone(target.device_id)
        if not live:
            self._tell()

    def _stop_phone(self, device_id):
        s = self._control(device_id)
        if s:
            s.send(t="mirror", a="stop")

    def ask(self):
        """The person here would like to control the phone, whose own switch is off: the phone asks its person."""
        with self.lock:
            live = self.live
        if live:
            live.tell({"t": "ask"})

    def setup(self):
        """Starts the helper on a phone that hangs on a cable, so that it can be controlled."""
        with self.lock:
            if self.setting or self.closed:
                return
            self.setting = True
        threading.Thread(target=self._setup, daemon=True, name="syncpad-mirror-setup").start()

    def _setup(self):
        try:
            _, message = self.starter() if self.starter else (False, CABLE_FIRST)
        except Exception:
            message = "The phone could not be set up. Plug it in again and retry."
        finally:
            self.setting = False
        if message:
            self.say(str(message))
        self._tell()

    def close(self):
        with self.lock:
            self.closed = True
            live, asked = self.live, self.asked
            self.live = self.asked = None
        self.wake.set()
        if asked:
            self._stop_phone(asked.device_id)
        if live:
            live.close(stop=True)

    # ---- what the phone does
    def told(self, session, m):
        """`mirror` on the phone's control channel."""
        state, rid = m.get("state"), m.get("rid") or ""
        why = m.get("why") if m.get("why") in WHYS else ""
        if state not in ("asking", "denied", "stopped", "error") or not isinstance(rid, str):
            return
        over = None
        with self.lock:
            a, live = self.asked, self.live
            if a and a.device_id == session.device_id and rid == a.rid:
                a.seen = time.monotonic()
                if state == "asking":
                    a.at = a.seen
                    return
                self.asked = None
                self._outcome("denied" if state == "denied" else "stopped", why or ("user" if state == "denied" else "error"),
                              (a.device_id, a.rid))
            elif state in ("asking", "denied"):
                return
            elif live and live.device_id == session.device_id and rid == live.rid:
                over = live
            elif not live and self.last == (session.device_id, rid) and self.outcome == ("stopped", "lost") and why:
                self.outcome = ("stopped", why)     # the channel broke first; now it is clear why
            else:
                return
        if over:
            self._finish(over, why or "error")
        else:
            self._tell()

    def _outcome(self, state, why, last):
        self.outcome, self.last, self.stale = (state, why), last, False

    def serve(self, ch, device_id, name, addr, sound=None):
        """The phone's screen channel, for as long as it lasts. Runs on the connection's own thread."""
        ch.sock.settimeout(10)
        m = json.loads(ch.recv())
        rid = m.get("rid") or ""
        if m.get("t") != "mirror" or not isinstance(rid, str):
            return
        with self.lock:
            a, old, show = self.asked, self.live, None
            mine = a and a.device_id == device_id and hmac.compare_digest(rid.encode("utf-8", "replace"), a.rid.encode())
            if not self.closed and self._known(device_id) and (mine or not rid):
                s = self._control(device_id)
                show = Show(ch, device_id, rid, name, addr, m, self._tell, sound == 1 or bool(s and s.sound))
                self.live, self.asked, self.outcome = show, None, None
                self._watch()
        if not show:                                # late, made up, or no longer wanted
            ch.send(b'{"t":"stop"}')
            return
        if a and a.device_id != device_id:
            self._stop_phone(a.device_id)
        if old:
            other = old.device_id != device_id      # a phone that starts anew must not be told to stop
            old.close(stop=other)
            if other:
                self._stop_phone(old.device_id)
        why = "lost"
        try:
            self._tell()
            ch.sock.settimeout(15)                  # it shows a sign of life every 5 s
            while not show.why:
                d = ch.recv()
                try:
                    if d[:1] == b"{":
                        if show.told(json.loads(d)):
                            self._tell()
                    elif d[:1] == bytes([video.KIND]):
                        show.picture(d)
                    elif d[:1] == bytes([M_SOUND]):
                        show.heard_sound(d)
                except BAD:
                    continue
            why = show.why
        except (OSError, WireError):
            pass
        finally:
            self._finish(show, why)

    def _finish(self, show, why, stop=False):
        """Ends a session once, whoever notices first. No reason: the person here ended it."""
        with self.lock:
            mine = self.live is show
            if mine:
                self.live = None
                if why:
                    self._outcome("stopped", why, (show.device_id, show.rid))
        show.close(stop=stop and mine)
        if mine:
            self._tell()

    # ---- once a second while something is on
    def _watch(self):
        if not self.watching:
            self.watching = True
            threading.Thread(target=self._loop, daemon=True, name="syncpad-mirror-watch").start()

    def _loop(self):
        while True:
            self.wake.wait(self.TICK)
            with self.lock:
                live, a = self.live, self.asked
                if self.closed or not (live or a):
                    self.watching = False
                    return
            try:
                self._look(live, a)
            except Exception:
                pass                                # the next look is a second away

    def _look(self, live, a):
        now = time.monotonic()
        if a:
            if self._control(a.device_id):
                a.seen = now
            late = now - a.at > self.ANSWER
            if late or now - a.seen > self.GONE:
                with self.lock:
                    if self.asked is not a:
                        return
                    self.asked = None
                    self._outcome("stopped", "timeout" if late else "lost", (a.device_id, a.rid))
                self._stop_phone(a.device_id)
                self._tell()
        if live:
            if self._control(live.device_id):
                live.control_seen = now
            if not self._known(live.device_id):
                self._finish(live, "", stop=True)
            elif now - live.control_seen > self.GONE:
                self._finish(live, "lost", stop=True)
            else:
                live.tick()
                stats = live.stats()
                if self.live is live:
                    self.emit("mirror_stats", stats)
