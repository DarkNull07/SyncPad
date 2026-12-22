"""Link: one laptop's mouse and keyboard driving another. See docs/PROTOCOL.md, section Link.

A (controller) runs one LinkController per paired laptop it can reach. B (target) runs one
LinkTarget, fed by the server. Link ties both to a local input source and is what the UI calls.
"""
import ctypes
import json
import os
import random
import secrets
import socket
import struct
import threading
import time
from ctypes import wintypes
from pathlib import Path

from . import wire
from .wire import (L_BTN, L_BTN_S, L_CLIP, L_CLIP_GET, L_DRAG, L_EDGE, L_EDGE_S, L_ENTER, L_ENTER_S, L_HELLO, L_KEY,
                   L_KEY_S, L_LAYOUT, L_LEAVE, L_LEAVE_S, L_PING, L_PING_S, L_RELEASE_ALL, L_STATE, L_STATE_S,
                   LABS, LSTATE, M_DATA, M_LABS, M_LSTATE, Channel, LinkKeys, LTotals, UdpCrypto, WireError)

TIMEOUT = 0.25            # nothing from the controller this long while in control: release everything
KEEPALIVE = 0.02          # 50 Hz
MIN_GAP = 0.001           # at most 1 kHz
PING_EVERY = 1.0
IDLE = 4.0                # TCP silence that ends a link connection
PANIC_BLOCK = 30.0        # panic on the target blocks that controller this long
PANIC_PAUSE = 10.0        # panic on the controller pauses Link this long
KEEP = -0x80000000        # L_ENTER x/y: leave the target's cursor where it is
STOP_FLAGS = wire.ST_LOCKED | wire.ST_SECURE | wire.ST_BLOCKED | wire.ST_DENIED


def diff24(new: int, old: int) -> int:
    return ((new - old + 0x800000) & 0xFFFFFF) - 0x800000


def pack_json(kind: int, obj) -> bytes:
    return bytes([kind]) + json.dumps(obj).encode()


def unpack_json(data: bytes):
    m = json.loads(data[1:])
    if not isinstance(m, dict):
        raise ValueError("not an object")
    return m


# ---- the target's desktop: locked, secure desktop
def desktop_flags() -> int:
    """ST_LOCKED and ST_SECURE as Windows reports them now. Polled; needs no window."""
    flags = 0
    try:
        from .agent import session_locked
        if session_locked():
            flags |= wire.ST_LOCKED
    except (OSError, AttributeError, ImportError):
        pass
    try:
        u = ctypes.WinDLL("user32", use_last_error=True)
        u.OpenInputDesktop.restype = wintypes.HANDLE
        u.OpenInputDesktop.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        h = u.OpenInputDesktop(0, False, 0x0001)        # DESKTOP_READOBJECTS
        if not h:
            flags |= wire.ST_SECURE                       # Winlogon or a UAC prompt has the input
        else:
            try:
                buf = ctypes.create_unicode_buffer(64)
                n = wintypes.DWORD()
                if u.GetUserObjectInformationW(h, 2, buf, ctypes.sizeof(buf), ctypes.byref(n)) and buf.value.lower() != "default":
                    flags |= wire.ST_SECURE
            finally:
                u.CloseDesktop(h)
    except (OSError, AttributeError):
        pass
    return flags


def _integrity(handle_process) -> int:
    """The mandatory integrity RID of a process handle's token, or -1."""
    a = ctypes.WinDLL("advapi32", use_last_error=True)
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    tok = wintypes.HANDLE()
    if not a.OpenProcessToken(handle_process, 0x0008, ctypes.byref(tok)):     # TOKEN_QUERY
        return -1
    try:
        n = wintypes.DWORD()
        a.GetTokenInformation(tok, 25, None, 0, ctypes.byref(n))              # TokenIntegrityLevel
        if not n.value:
            return -1
        buf = ctypes.create_string_buffer(n.value)
        if not a.GetTokenInformation(tok, 25, buf, n, ctypes.byref(n)):
            return -1
        sid = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]
        a.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
        a.GetSidSubAuthorityCount.argtypes = (ctypes.c_void_p,)
        a.GetSidSubAuthority.restype = ctypes.POINTER(wintypes.DWORD)
        a.GetSidSubAuthority.argtypes = (ctypes.c_void_p, wintypes.DWORD)
        count = a.GetSidSubAuthorityCount(sid)[0]
        return int(a.GetSidSubAuthority(sid, count - 1)[0])
    finally:
        k.CloseHandle(tok)


def foreground_elevated() -> bool:
    """True when the window that has the keyboard runs at a higher integrity level than this
    process: Windows drops input sent to it (UIPI), so the controller is told."""
    try:
        u = ctypes.WinDLL("user32", use_last_error=True)
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype = wintypes.HANDLE
        k.GetCurrentProcess.restype = wintypes.HANDLE
        u.GetForegroundWindow.restype = wintypes.HWND
        hwnd = u.GetForegroundWindow()
        if not hwnd:
            return False
        pid = wintypes.DWORD()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value or pid.value == os.getpid():
            return False
        h = k.OpenProcess(0x1000, False, pid.value)                          # QUERY_LIMITED_INFORMATION
        if not h:
            return ctypes.get_last_error() == 5                               # access denied: protected or elevated
        try:
            theirs = _integrity(h)
        finally:
            k.CloseHandle(h)
        mine = _integrity(k.GetCurrentProcess())
        return theirs > mine >= 0
    except (OSError, AttributeError, ValueError):
        return False


def local_monitors():
    """This laptop's monitors as plain dicts, for L_HELLO and the welcome."""
    try:
        from dataclasses import asdict
        from .layout import enumerate_monitors
        return [asdict(m) for m in enumerate_monitors()]
    except Exception:
        return []


class Audit:
    """Every link session: who, when, how long. JSON lines next to config.json."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()

    def write(self, **entry):
        entry.setdefault("at", time.strftime("%Y-%m-%d %H:%M:%S"))
        try:
            with self._lock:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(entry) + "\n")
        except OSError:
            pass

    def read(self, last=100):
        try:
            lines = self.path.read_text("utf-8").splitlines()[-last:]
        except OSError:
            return []
        out = []
        for line in lines:
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
        return out


# ======================================================================== B: target
class _TSession:
    def __init__(self, target, ch, keys, device_id, name, addr):
        self.target, self.ch, self.device_id, self.name, self.addr = target, ch, device_id, name, addr
        while True:
            self.sid = secrets.randbits(32)
            if self.sid and self.sid not in target.sessions:
                break
        self.udp = UdpCrypto(self.sid, keys.udp_s2c, keys.udp_c2s)
        self.totals = LTotals()
        self.q = None
        self.epoch = 0
        self.kseq = 0
        self.entered = False
        self.edge = wire.EDGE_LEFT
        self.edge_sent = False
        self.last_rx = time.monotonic()
        self.stalled = False
        self.started = 0.0
        self.spans = None          # return edges from the controller's layout: [side, coord, start, end]
        self.monitors = []         # the controller's monitors, from its L_HELLO
        self.elevated = False
        self.held = set()          # buttons the controller holds down here
        self.late = None           # a push that overtook the button's release: looked at again then
        self.bulk = None           # the second stream (clipboard data, files), once A opened it

    def send(self, data: bytes):
        try:
            self.ch.send(data)
        except (OSError, WireError):
            pass

    def send_bulk(self, data: bytes):
        """Big things go on the bulk stream so keys never queue behind them; control until it is up."""
        b = self.bulk
        if b is not None:
            try:
                b.send(data)
                return
            except (OSError, WireError):
                self.bulk = None
        self.send(data)


class LinkTarget:
    """B's side. inj needs move_rel, move_to, key_scan, button, wheel_hr, release_all, cursor, screen
    (winput.ScanInput). Only one controller is in control at a time; the last to enter wins."""

    def __init__(self, config, inj=None, desktop=desktop_flags, audit=None, on_status=lambda st: None,
                 on_message=lambda device_id, data, reply: None, monitors=local_monitors, elevated=foreground_elevated,
                 on_hello=lambda device_id, hello: None):
        self.on_edge_out = lambda s: None       # called just before L_EDGE goes out (drag back)
        self.dragging_files = lambda: False     # True while an Explorer drag is on this laptop's edge
        if inj is None:
            from .winput import ScanInput
            inj = ScanInput()
        self.config, self.inj, self.desktop = config, inj, desktop
        self.audit = audit or Audit(Path(config.folder) / "link_audit.log")
        self.on_status, self.on_message = on_status, on_message
        self.monitors, self.elevated, self.on_hello = monitors, elevated, on_hello
        self.sessions = {}            # sid -> _TSession
        self.active = None            # the session in control
        self.blocked = {}             # device id -> monotonic time the block ends
        self.udp_port = wire.UDP_PORT
        self._lock = threading.RLock()
        self._stop = False
        self._flags = 0
        self._told_locked = set()     # sids that heard "locked" and not yet "unlocked"
        threading.Thread(target=self._watch, daemon=True, name="syncpad-link-watch").start()

    # ---- status
    def controlled_by(self):
        a = self.active
        return (a.device_id, a.name) if a else None

    def status(self):
        a = self.active
        return {"controlled": bool(a), "by": a.name if a else "", "id": a.device_id.hex() if a else "",
                "flags": self._flags, "peers": [s.name for s in list(self.sessions.values())]}

    # ---- one connection, on the server's thread
    def serve(self, ch: Channel, keys, device_id: bytes, name: str, addr):
        s = _TSession(self, ch, keys, device_id, name, addr)
        with self._lock:
            self.sessions[s.sid] = s
        try:
            vs = self.inj.screen()
            ch.send(json.dumps({"t": "welcome", "v": wire.LINK_VERSION, "sid": s.sid, "udp": self.udp_port,
                                "name": socket.gethostname(), "screen": list(vs),
                                "monitors": self.monitors(), "remote": getattr(self.config, "remote_id", ""),
                                "caps": ["keys", "clip", "edge", "layout"]}).encode())
            self.config.host_seen(device_id, addr[0] if addr else None)
            self.on_status(self.status())
            ch.sock.settimeout(IDLE)
            while not self._stop:
                data = ch.recv()
                if data:
                    try:
                        self.message(s, data)
                    except (ValueError, TypeError, KeyError, struct.error, RecursionError):
                        continue
        finally:
            with self._lock:
                self.sessions.pop(s.sid, None)
                if self.active is s:
                    self._end(s, "lost")
            if s.bulk is not None:
                s.bulk.close()
            self.on_status(self.status())

    def serve_bulk(self, ch: Channel, device_id: bytes, hello: dict):
        """The bulk stream for a session this laptop already has with that laptop (server thread)."""
        try:
            s = self.sessions.get(int(hello.get("sid", 0)))
        except (TypeError, ValueError):
            return
        if s is None or s.device_id != device_id:
            return
        old, s.bulk = s.bulk, ch
        if old is not None:
            old.close()
        try:
            ch.send(json.dumps({"t": "welcome", "bulk": 1}).encode())
            ch.sock.settimeout(None)            # quiet for hours is fine; it closes with the session
            while not self._stop and s.sid in self.sessions:
                data = ch.recv()
                if data:
                    try:
                        self.on_message(s.device_id, data, s.send_bulk)
                    except (ValueError, TypeError, KeyError, struct.error, RecursionError):
                        continue
        except (OSError, WireError):
            pass
        finally:
            if s.bulk is ch:
                s.bulk = None
            ch.close()

    def message(self, s: _TSession, data: bytes):
        t = data[0]
        s.last_rx = time.monotonic()
        if t == M_LSTATE:
            self._lstate(s, data)
        elif t == M_LABS:
            self._labs(s, data)
        elif t == L_KEY:
            _, epoch, seq, sc, down = L_KEY_S.unpack(data)
            with self._lock:
                if self.active is s and epoch == s.epoch and seq > s.kseq:
                    s.kseq = seq
                    self.inj.key_scan(sc, bool(down))
        elif t == L_BTN:
            _, epoch, seq, b, down = L_BTN_S.unpack(data)
            with self._lock:
                if self.active is s and epoch == s.epoch and seq > s.kseq:
                    s.kseq = seq
                    (s.held.add if down else s.held.discard)(b)
                    self.inj.button(b, bool(down))
                    push, s.late = s.late, None
                    if push and not down and not s.held:
                        self._edge_check(s, *push)
        elif t == L_ENTER:
            self._enter(s, *L_ENTER_S.unpack(data)[1:])
        elif t == L_LEAVE:
            _, epoch, reason = L_LEAVE_S.unpack(data)
            with self._lock:
                if self.active is s and epoch == s.epoch:
                    self._end(s, "leave")
        elif t == L_RELEASE_ALL:
            with self._lock:
                if self.active is s:
                    s.held.clear()
                    self.inj.release_all()
        elif t == L_PING:
            _, reply, ts, _ = L_PING_S.unpack(data)
            if not reply:
                s.send(L_PING_S.pack(L_PING, 1, ts, time.perf_counter_ns()))
        elif t == L_HELLO:
            m = unpack_json(data)
            if isinstance(m.get("monitors"), list):
                s.monitors = m["monitors"]
            if isinstance(m.get("remote"), str):
                _set_remote(self.config, s.device_id, m["remote"])
            self.on_hello(s.device_id, m)
        elif t == L_LAYOUT:
            m = unpack_json(data)
            spans = []
            for e in m.get("edges", [])[:64]:
                side, coord, a, z = (int(v) for v in e[:4])
                if side in (wire.EDGE_LEFT, wire.EDGE_RIGHT, wire.EDGE_TOP, wire.EDGE_BOTTOM) and a <= z:
                    spans.append((side, coord, a, z))
            s.spans = spans if "edges" in m else None
        else:
            self.on_message(s.device_id, data, s.send)

    def udp(self, packet: bytes, addr, sock):
        """A packet from the server's UDP loop whose sid is a link session. True if it was one."""
        s = self.sessions.get(int.from_bytes(packet[:4], "big"))
        if s is None:
            return False
        msg = s.udp.open(packet)
        if not msg:
            return True
        s.last_rx = time.monotonic()
        try:
            if msg[0] == M_LSTATE and len(msg) == LSTATE.size:
                self._lstate(s, msg)
            elif msg[0] == M_LABS and len(msg) == LABS.size:
                self._labs(s, msg)
            elif msg[0] == wire.M_UPING and len(msg) == 9:
                sock.sendto(s.udp.seal(msg), addr)
        except (OSError, struct.error):
            pass
        return True

    def _labs(self, s, msg):
        _, epoch, x, y, _ = LABS.unpack(msg)
        with self._lock:
            if self.active is s and epoch == s.epoch:
                self.inj.move_to(x, y)

    # ---- control
    def _enter(self, s, epoch, edge, x, y, mods):
        with self._lock:
            if diff32(epoch, s.epoch) <= 0:
                return
            perms = self.config.host_perms(s.device_id)
            flags = self.desktop() & (wire.ST_LOCKED | wire.ST_SECURE)
            if not self.config.settings.get("link_enabled") or not perms.get("control"):
                flags |= wire.ST_DENIED
            if self.blocked.get(s.device_id, 0) > time.monotonic():
                flags |= wire.ST_BLOCKED
            if flags:
                s.epoch = epoch
                if flags & (wire.ST_LOCKED | wire.ST_SECURE):
                    self._told_locked.add(s.sid)
                s.send(L_STATE_S.pack(L_STATE, epoch, flags))
                return
            old = self.active
            if old is not None and old is not s:       # last one wins
                self._end(old, "taken")
                old.send(L_LEAVE_S.pack(L_LEAVE, old.epoch, wire.LEAVE_USER))
            fresh = self.active is not s
            s.epoch, s.entered, s.edge, s.edge_sent, s.stalled = epoch, True, edge, False, False
            s.totals.reset(epoch)
            s.q = None
            s.kseq = 0
            s.held.clear()
            s.late = None
            s.last_rx = time.monotonic()
            self.active = s
            if x != KEEP and y != KEEP:
                self.inj.move_to(x, y)
            if fresh:
                s.started = time.time()
                self.audit.write(event="start", peer=s.device_id.hex(), name=s.name)
        self.on_status(self.status())

    def _end(self, s, reason):
        """Caller holds the lock."""
        self.inj.release_all()
        s.entered = False
        if self.active is s:
            self.active = None
            self.audit.write(event="end", peer=s.device_id.hex(), name=s.name, reason=reason,
                             secs=round(time.time() - s.started, 1))
            threading.Thread(target=self.on_status, args=(self.status(),), daemon=True).start()

    def _lstate(self, s, msg):
        _, epoch, dx, dy, w, h, bq = LSTATE.unpack(msg)
        with self._lock:
            if self.active is not s or epoch != s.epoch:
                return
            q = bq >> 8
            if s.q is not None and diff24(q, s.q) <= 0:
                return                       # older than a total already applied (UDP behind TCP)
            s.q = q
            d = s.totals.update(epoch, dx, dy, w, h)
            if d is None:
                return
            px, py, dw, dh = d
            if s.stalled:
                s.stalled = False
            if px or py:
                self.inj.move_rel(px, py)
                s.late = (px, py) if s.held and not bq & 0xFF else None
                if not bq & 0xFF or self.dragging_files():       # a press may still be behind this packet
                    self._edge_check(s, px, py)
            if dw:
                self.inj.wheel_hr(dw)
            if dh:
                self.inj.wheel_hr(dh, True)

    def _edge_check(self, s, px, py):
        if s.edge_sent or (s.held and not self.dragging_files()):
            return
        at = self.inj.cursor()
        if at is None:
            return
        x, y = at
        if s.spans is not None:
            for i, (side, coord, a, z) in enumerate(s.spans):
                vertical = side in (wire.EDGE_LEFT, wire.EDGE_RIGHT)
                along = y if vertical else x
                if not a <= along <= z:
                    continue
                hit = ((side == wire.EDGE_LEFT and x <= coord and px < 0) or
                       (side == wire.EDGE_RIGHT and x >= coord and px > 0) or
                       (side == wire.EDGE_TOP and y <= coord and py < 0) or
                       (side == wire.EDGE_BOTTOM and y >= coord and py > 0))
                if hit:
                    frac = (along - a) / max(z - a, 1)
                    s.edge_sent = True
                    self._edge_out(s)
                    s.send(L_EDGE_S.pack(L_EDGE, s.epoch, side, int(min(max(frac, 0.0), 1.0) * 65535), i & 0xFF))
                    self._end(s, "edge")
                    return
            return
        vx, vy, vw, vh = self.inj.screen()
        side = s.edge
        hit = ((side == wire.EDGE_LEFT and x <= vx and px < 0) or
               (side == wire.EDGE_RIGHT and x >= vx + vw - 1 and px > 0) or
               (side == wire.EDGE_TOP and y <= vy and py < 0) or
               (side == wire.EDGE_BOTTOM and y >= vy + vh - 1 and py > 0))
        if not hit:
            return
        along = (y - vy) / max(vh - 1, 1) if side in (wire.EDGE_LEFT, wire.EDGE_RIGHT) else (x - vx) / max(vw - 1, 1)
        s.edge_sent = True
        self._edge_out(s)
        s.send(L_EDGE_S.pack(L_EDGE, s.epoch, side, int(min(max(along, 0.0), 1.0) * 65535), 0xFF))
        self._end(s, "edge")

    def _edge_out(self, s):
        try:
            self.on_edge_out(s)
        except Exception:
            pass

    def panic(self):
        """Ctrl+Alt+Esc on this laptop: control stops now and that laptop is kept out for 30 s."""
        with self._lock:
            s = self.active
            self.inj.release_all()
            if s is None:
                return False
            self.blocked[s.device_id] = time.monotonic() + PANIC_BLOCK
            s.send(L_STATE_S.pack(L_STATE, s.epoch, wire.ST_BLOCKED))
            self._end(s, "panic")
            return True

    def _watch(self):
        tick = 0
        while not self._stop:
            time.sleep(0.05)
            tick += 1
            s = self.active
            if tick % 10 == 0 and self._told_locked:
                self._unlocked()
            if s is None:
                continue
            now = time.monotonic()
            with self._lock:
                if self.active is s and not s.stalled and now - s.last_rx > TIMEOUT:
                    s.stalled = True
                    self.inj.release_all()
            if tick % 5 == 0:
                try:
                    elev = bool(self.elevated())
                except Exception:
                    elev = False
                if elev != s.elevated:
                    s.elevated = elev
                    if elev:
                        s.send(L_STATE_S.pack(L_STATE, s.epoch, wire.ST_ELEVATED))
                flags = self.desktop() & (wire.ST_LOCKED | wire.ST_SECURE)
                if flags != self._flags:
                    self._flags = flags
                    self.on_status(self.status())
                if flags:
                    with self._lock:
                        if self.active is s:
                            self._told_locked.add(s.sid)
                            s.send(L_STATE_S.pack(L_STATE, s.epoch, flags))
                            self._end(s, "locked")

    def send_screens(self):
        m = {"screen": list(self.inj.screen()), "monitors": self.monitors()}
        for s in list(self.sessions.values()):
            s.send(pack_json(L_HELLO, m))

    def _unlocked(self):
        """Laptops that were told this one is locked hear when it is not any more."""
        if self.desktop() & (wire.ST_LOCKED | wire.ST_SECURE):
            return
        with self._lock:
            sids, self._told_locked = self._told_locked, set()
            told = [s for s in self.sessions.values() if s.sid in sids and self.active is not s]
        for s in told:
            s.send(L_STATE_S.pack(L_STATE, s.epoch, 0))
        if self._flags:
            self._flags = 0
            self.on_status(self.status())

    def stop(self):
        self._stop = True
        with self._lock:
            if self.active:
                self._end(self.active, "stopped")
            sessions = list(self.sessions.values())
        for s in sessions:
            try:
                s.ch.close()
            except OSError:
                pass


def _set_remote(config, device_id: bytes, rid: str):
    """Remembers a paired laptop's iroh endpoint id, so it can be reached from other networks."""
    rid = rid.strip()[:80]
    with config.lock:
        d = config.devices.get(device_id)
        if d is not None and d.get("kind") == "host" and rid and d.get("remote") != rid:
            d["remote"] = rid
            config.save()


def _find_host(device_id: bytes):
    """(address, port) of that laptop if it answers discovery on this network."""
    from .linkpair import discover
    h = device_id.hex()
    f = next((f for f in discover(0.6) if f["h"] == h), None)
    return (f["addr"], f["port"]) if f else None


def diff32(new, old):
    return wire.diff32(new & 0xFFFFFFFF, old & 0xFFFFFFFF)


# ======================================================================== A: controller
def connect(config, device_id: bytes, host: str, port: int, timeout=3.0, hello=None):
    """Opens an authenticated link session to a paired laptop: (channel, keys, welcome)."""
    key = config.devices[device_id]["key"]
    sock = socket.create_connection((host, port), timeout)
    try:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.settimeout(timeout)
        cn = os.urandom(16)
        sock.sendall(wire.MAGIC + bytes([wire.KIND_LINK]) + config.host_id + cn)
        r = wire.recv_exact(sock, 20)
        if r[:4] != wire.MAGIC:
            raise WireError("not SyncPad")
        keys = LinkKeys(key, cn, r[4:])
        ch = Channel(sock, keys.c2s, keys.s2c)
        ch.send(json.dumps({"t": "hello", "role": "host-link", "model": socket.gethostname()[:60],
                            "v": wire.LINK_VERSION, "caps": ["keys", "clip", "edge", "layout"]}).encode())
        welcome = json.loads(ch.recv())
        if welcome.get("t") != "welcome":
            raise WireError("refused")
        return ch, keys, welcome
    except BaseException:
        sock.close()
        raise


def connect_bulk(config, device_id: bytes, host: str, port: int, sid: int, timeout=5.0):
    """Opens the bulk stream that goes with link session sid: a second authenticated TCP connection,
    so clipboard data and files never sit in front of keys and clicks."""
    key = config.devices[device_id]["key"]
    sock = socket.create_connection((host, port), timeout)
    try:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.settimeout(timeout)
        cn = os.urandom(16)
        sock.sendall(wire.MAGIC + bytes([wire.KIND_LINK_BULK]) + config.host_id + cn)
        r = wire.recv_exact(sock, 20)
        if r[:4] != wire.MAGIC:
            raise WireError("not SyncPad")
        keys = LinkKeys(key, cn, r[4:], bulk=True)
        ch = Channel(sock, keys.c2s, keys.s2c)
        ch.send(json.dumps({"t": "hello", "role": "host-link-bulk", "sid": int(sid)}).encode())
        welcome = json.loads(ch.recv())
        if welcome.get("t") != "welcome":
            raise WireError("refused")
        sock.settimeout(None)
        return ch
    except BaseException:
        sock.close()
        raise


class LinkController:
    """A's side for one paired laptop. Reconnects by itself while running."""

    def __init__(self, config, device_id: bytes, on_status=lambda device_id, st: None,
                 on_return=lambda device_id, side, pos: None, on_message=lambda device_id, data, reply: None,
                 on_notice=lambda s: None, addrs=None, port=None, hello=None, on_hello=lambda device_id, m: None,
                 dialer=None, finder=None):
        self.config, self.device_id = config, device_id
        self.finder = finder           # device id -> (address, port) on this network now, or None
        self._wake_conn = threading.Event()
        rec = config.devices.get(device_id, {})
        self.name = rec.get("name", "Laptop")
        self.addrs = list(addrs or rec.get("addrs", []))
        self.port = port or rec.get("port", wire.TCP_PORT)
        self.on_status, self.on_return, self.on_message, self.on_notice = on_status, on_return, on_message, on_notice
        self.hello = hello or (lambda: {"monitors": local_monitors(), "remote": getattr(config, "remote_id", "")})
        self.on_hello = on_hello
        self.dialer = dialer           # remote id -> (host, tcp port, udp port) on loopback, or None
        self.spans = None              # return edges on the target, sent as L_LAYOUT
        self.via = "lan"
        self.route = None              # (host, tcp port) of the live session
        self.state = "offline"         # offline, searching, connected, controlling, locked
        self.ch = self.udp = self.welcome = None
        self.bulk = None               # the session's bulk stream
        self._dial = None              # (host, port) the session was opened on
        self.uaddr = None
        self.rtt = None                # seconds, smoothed
        self.offset = 0                # target clock minus ours, ns, rough
        self.epoch = 0
        self.entered = False
        self.kseq = 0
        self.down = set()              # ("k", sc) and ("b", b) sent down this epoch
        self._tot = [0, 0, 0, 0]
        self._q = 0
        self._mask = 0
        self._abs = None               # the last absolute position (remote window)
        self._dirty = False
        self._last_send = 0.0
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._run = False
        self._usock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sendto = self._usock.sendto      # the tests drop packets here
        self.flags = 0

    # ---- lifecycle
    def start(self):
        if not self._run:
            self._run = True
            threading.Thread(target=self._connect_loop, daemon=True, name="syncpad-link-conn").start()
            threading.Thread(target=self._udp_loop, daemon=True, name="syncpad-link-udp").start()
        return self

    def stop(self):
        self._run = False
        self.leave(wire.LEAVE_USER)
        ch = self.ch
        if ch:
            ch.close()
        self._wake.set()
        self._wake_conn.set()
        self._set("offline")

    @property
    def connected(self):
        return self.ch is not None

    def _set(self, state):
        if state != self.state:
            self.state = state
            try:
                self.on_status(self.device_id, self.status())
            except Exception:
                pass

    def status(self):
        return {"id": self.device_id.hex(), "name": self.name, "state": self.state,
                "rtt_ms": round(self.rtt * 1000, 1) if self.rtt is not None else None, "flags": self.flags,
                "via": self.via}

    def _connect_loop(self):
        delay = 1.0
        while self._run:
            self._set("searching")
            ok = False
            for host in self._candidates():
                if not self._run:
                    return
                udp = None
                try:
                    if host.startswith("iroh:"):
                        r = self.dialer(host[5:]) if self.dialer else None
                        if not r:
                            continue
                        h, tcp, udp = r
                        ch, keys, welcome = connect(self.config, self.device_id, h, tcp, timeout=8.0)
                        self._dial = self.route = (h, tcp)
                    else:
                        ch, keys, welcome = connect(self.config, self.device_id, host, self.port)
                        self._dial = self.route = (host, self.port)      # remote windows open their screen channel here
                except (OSError, WireError, ValueError, KeyError):
                    continue
                ok = True
                delay = 1.0
                self.via = "internet" if udp else "lan"
                self._session(ch, keys, welcome, host, udp)
                break
            if not ok and self._run and self._look_around():
                continue
            if not ok:
                self._wake_conn.wait(delay)
                self._wake_conn.clear()
                delay = min(delay * 2, 15.0)

    def _look_around(self):
        """That laptop's address changed: ask the network where it is. True when a new address turned up."""
        if not self.finder:
            return False
        try:
            at = self.finder(self.device_id)
        except OSError:
            return False
        if not at or (at[0] in self._candidates() and at[1] in (0, self.port)):
            return False
        if at[0] in self.addrs:
            self.addrs.remove(at[0])
        self.addrs.insert(0, at[0])
        del self.addrs[6:]
        self.port = at[1] or self.port
        return True

    def _candidates(self):
        """LAN addresses first, then the internet route if both laptops allow it."""
        rec = self.config.devices.get(self.device_id, {})
        out = list(dict.fromkeys(a for a in [*self.addrs, *rec.get("addrs", [])] if a and not a.startswith("iroh:")))
        if self.dialer and rec.get("remote") and rec.get("perms", {}).get("internet"):
            out.append("iroh:" + rec["remote"])
        return out

    def _session(self, ch, keys, welcome, host, udp=None):
        with self._lock:
            self.ch, self.welcome = ch, welcome
            self.udp = UdpCrypto(int(welcome["sid"]), keys.udp_c2s, keys.udp_s2c)
            self.uaddr = ("127.0.0.1", udp) if udp else (host, int(welcome.get("udp", self.port)))
            self.epoch = 0
        if not udp:
            if host in self.addrs:
                self.addrs.remove(host)
            self.addrs.insert(0, host)
            self.config.host_seen(self.device_id, host)
        if isinstance(welcome.get("remote"), str):
            _set_remote(self.config, self.device_id, welcome["remote"])
        try:
            self._tcp(pack_json(L_HELLO, self.hello()))
            if self.spans is not None:
                self._tcp(pack_json(L_LAYOUT, {"edges": self.spans}))
            self.on_hello(self.device_id, welcome)
        except Exception:
            pass
        self._set("connected")
        pinger = threading.Thread(target=self._ping_loop, args=(ch,), daemon=True)
        pinger.start()
        threading.Thread(target=self._bulk_loop, args=(ch, int(welcome["sid"])), daemon=True,
                         name="syncpad-link-bulk").start()
        try:
            ch.sock.settimeout(IDLE)
            while self._run:
                data = ch.recv()
                if data:
                    try:
                        self._message(data)
                    except (ValueError, TypeError, KeyError, struct.error, RecursionError):
                        continue
        except (OSError, WireError):
            pass
        finally:
            was = self.entered
            with self._lock:
                self.entered = False
                self.down.clear()
                self.ch = self.udp = None
                bulk, self.bulk = self.bulk, None
            ch.close()
            if bulk is not None:
                bulk.close()
            if was:
                self.on_notice(f"Link to {self.name} lost, keys released")
                self.on_return(self.device_id, None, None)
            self._set("searching" if self._run else "offline")

    def _bulk_loop(self, ch, sid):
        """Keeps the bulk stream open while control session ch lives; its frames go to on_message."""
        while self._run and self.ch is ch:
            dial = self._dial
            try:
                b = connect_bulk(self.config, self.device_id, dial[0], dial[1], sid) if dial else None
            except (OSError, WireError, ValueError, KeyError, TypeError):
                b = None
            if b is None:
                time.sleep(2.0)
                continue
            if self.ch is not ch:
                b.close()
                return
            self.bulk = b
            try:
                while self._run and self.ch is ch:
                    data = b.recv()
                    if data:
                        try:
                            self.on_message(self.device_id, data, self.send_bulk)
                        except (ValueError, TypeError, KeyError, struct.error, RecursionError):
                            continue
            except (OSError, WireError):
                pass
            finally:
                if self.bulk is b:
                    self.bulk = None
                b.close()
            time.sleep(0.5)

    def send_bulk(self, data: bytes) -> bool:
        """Clipboard data and files: the bulk stream, or control while it is not up."""
        b = self.bulk
        if b is not None:
            try:
                b.send(data)
                return True
            except (OSError, WireError):
                self.bulk = None
        return self._tcp(data)

    def send(self, data: bytes) -> bool:
        """A small frame on the control stream."""
        return self._tcp(data)

    def _ping_loop(self, ch):
        while self._run and self.ch is ch:
            self._tcp(L_PING_S.pack(L_PING, 0, time.perf_counter_ns(), 0))
            time.sleep(PING_EVERY)

    def _message(self, data):
        t = data[0]
        if t == L_PING:
            _, reply, ts, theirs = L_PING_S.unpack(data)
            if reply:
                now = time.perf_counter_ns()
                rtt = (now - ts) / 1e9
                self.rtt = rtt if self.rtt is None else self.rtt * 0.8 + rtt * 0.2
                self.offset = theirs - (ts + now) // 2
                try:
                    self.on_status(self.device_id, self.status())
                except Exception:
                    pass
            else:
                self._tcp(L_PING_S.pack(L_PING, 1, ts, time.perf_counter_ns()))
        elif t == L_EDGE:
            _, epoch, side, pos, mon = L_EDGE_S.unpack(data)
            if epoch == self.epoch and self.entered:
                self._local_leave()
                self.on_return(self.device_id, side, pos / 65535, None if mon == 0xFF else mon)
        elif t == L_STATE:
            _, epoch, flags = L_STATE_S.unpack(data)
            self.flags = flags
            if flags & STOP_FLAGS and epoch == self.epoch:
                self._local_leave()
                if flags & wire.ST_LOCKED or flags & wire.ST_SECURE:
                    self._set("locked")
                    self.on_notice(f"{self.name} locked, control returned")
                elif flags & wire.ST_BLOCKED:
                    self.on_notice(f"{self.name} stopped control for 30 seconds")
                elif flags & wire.ST_DENIED:
                    self.on_notice(f"Turn on \"Can control this laptop\" on {self.name}")
                self.on_return(self.device_id, None, None)     # also when it refused before enter() returned
            elif not flags and self.state == "locked":
                self._set("connected")
            elif flags & wire.ST_ELEVATED:
                self.on_notice(f"Can't control admin window on {self.name}")
        elif t == L_LEAVE:
            _, epoch, _ = L_LEAVE_S.unpack(data)
            if epoch == self.epoch and self.entered:
                self._local_leave()
                self.on_return(self.device_id, None, None)
        elif t in (L_HELLO, L_LAYOUT):
            m = unpack_json(data)
            if t == L_HELLO and self.welcome:
                for k in ("screen", "monitors"):
                    if isinstance(m.get(k), list):
                        self.welcome[k] = m[k]
                self.on_hello(self.device_id, self.welcome)
        else:
            self.on_message(self.device_id, data, self._tcp)

    def _tcp(self, data: bytes) -> bool:
        ch = self.ch
        if ch is None:
            return False
        try:
            ch.send(data)
            return True
        except (OSError, WireError):
            return False

    send = _tcp

    # ---- control
    def screen(self):
        w = self.welcome or {}
        s = w.get("screen") or [0, 0, 1920, 1080]
        return tuple(int(v) for v in s)

    def monitors(self):
        return list((self.welcome or {}).get("monitors") or [])

    def send_layout(self, spans):
        """Return edges on the target, [side, coord, start, end] in its pixels; None: its whole screen."""
        self.spans = None if spans is None else [list(map(int, e)) for e in spans]
        self._tcp(pack_json(L_LAYOUT, {} if self.spans is None else {"edges": self.spans}))

    def entry_point(self, edge: int, pos: float):
        """Where the cursor lands on the target, entering through its edge `edge` at 0..1 along it."""
        vx, vy, vw, vh = self.screen()
        pos = min(max(pos, 0.0), 1.0)
        if edge in (wire.EDGE_LEFT, wire.EDGE_RIGHT):
            x = vx if edge == wire.EDGE_LEFT else vx + vw - 1
            return x, vy + round(pos * (vh - 1))
        y = vy if edge == wire.EDGE_TOP else vy + vh - 1
        return vx + round(pos * (vw - 1)), y

    def enter(self, edge: int, pos=None, mods=0, at=None) -> bool:
        """Takes control of the target. edge: the target's side the cursor comes in through."""
        with self._lock:
            if self.ch is None:
                return False
            if self.entered:
                return True
            self.epoch = (self.epoch + 1) & 0xFFFFFFFF or 1
            self._tot = [0, 0, 0, 0]
            self._q = 0
            self._mask = 0
            self._abs = None
            self.kseq = 0
            self.down.clear()
            x, y = at if at else (self.entry_point(edge, pos) if pos is not None else (KEEP, KEEP))
            if not self._tcp(L_ENTER_S.pack(L_ENTER, self.epoch, edge, x, y, mods & 0xFFFF)):
                return False
            self.entered = True
            self.flags = 0
        self._set("controlling")
        self._wake.set()
        return True

    def leave(self, reason=wire.LEAVE_USER):
        with self._lock:
            if not self.entered:
                return
            self._flush_tcp()
            self._release_held()
            self._tcp(L_LEAVE_S.pack(L_LEAVE, self.epoch, reason))
            self.entered = False
            self.down.clear()
        self._set("connected" if self.ch else self.state)

    def _local_leave(self):
        with self._lock:
            self.entered = False
            self.down.clear()
        self._set("connected" if self.ch else "searching")

    def _release_held(self):
        for kind, v in sorted(self.down):
            self.kseq += 1
            if kind == "k":
                self._tcp(L_KEY_S.pack(L_KEY, self.epoch, self.kseq, v, 0))
            else:
                self._tcp(L_BTN_S.pack(L_BTN, self.epoch, self.kseq, v, 0))
        self.down.clear()

    def release_all(self):
        with self._lock:
            self.down.clear()
            self._tcp(bytes([L_RELEASE_ALL]))

    def move(self, dx_q8: int, dy_q8: int):
        with self._lock:
            if not self.entered:
                return False
            self._tot[0] += int(dx_q8)
            self._tot[1] += int(dy_q8)
            self._q = (self._q + 1) & 0xFFFFFF
            self._dirty = True
        self._wake.set()
        return True

    def wheel(self, v: int, h: int = 0):
        with self._lock:
            if not self.entered:
                return False
            self._tot[2] += int(v)
            self._tot[3] += int(h)
            self._q = (self._q + 1) & 0xFFFFFF
            self._dirty = True
        self._wake.set()
        return True

    def key(self, sc: int, down: bool) -> bool:
        """True if the key went to the target. A key pressed before crossing keeps its key-up local."""
        with self._lock:
            if not self.entered:
                return False
            k = ("k", sc)
            if not down and k not in self.down:
                return False
            if down:
                self.down.add(k)
            else:
                self.down.discard(k)
            self.kseq += 1
            self._tcp(L_KEY_S.pack(L_KEY, self.epoch, self.kseq, sc, 1 if down else 0))
            return True

    def button(self, b: int, down: bool) -> bool:
        with self._lock:
            if not self.entered:
                return False
            k = ("b", b)
            if not down and k not in self.down:
                return False
            if down:
                self.down.add(k)
                self._mask |= 1 << b
            else:
                self.down.discard(k)
                self._mask &= ~(1 << b)
            self._flush_tcp()            # the click lands where the pointer was
            if self._abs:
                self._tcp(LABS.pack(M_LABS, self.epoch, *self._abs, self._mask & 0xFF))
            self.kseq += 1
            self._tcp(L_BTN_S.pack(L_BTN, self.epoch, self.kseq, b, 1 if down else 0))
            return True

    def absolute(self, x: int, y: int):
        """Remote window mode: a position on the target's virtual desktop."""
        with self._lock:
            self._abs = (x, y)
            if self.entered and self.udp and self.uaddr:
                try:
                    self._sendto(self.udp.seal(LABS.pack(M_LABS, self.epoch, x, y, self._mask & 0xFF)), self.uaddr)
                except OSError:
                    pass

    def _packet(self):
        return LSTATE.pack(M_LSTATE, self.epoch, *self._tot, (self._q << 8) | (self._mask & 0xFF))

    def _flush_tcp(self):
        if self._q:
            self._tcp(self._packet())
            self._dirty = False

    def _udp_loop(self):
        while self._run:
            self._wake.wait(KEEPALIVE)
            self._wake.clear()
            with self._lock:
                if not self.entered or self.udp is None:
                    continue
                now = time.perf_counter()
                if not (self._dirty or now - self._last_send >= KEEPALIVE):
                    continue
                pkt = self.udp.seal(self._packet())
                self._dirty = False
                self._last_send = now
                addr = self.uaddr
            try:
                self._sendto(pkt, addr)
            except OSError:
                pass
            time.sleep(MIN_GAP)


# ======================================================================== the two together
def _norm(ev):
    """An input event as (kind, args). Accepts tuples ("move", dx, dy), dicts {"kind": ...},
    or objects with .kind and .args (what linkinput produces)."""
    if isinstance(ev, tuple):
        return ev[0], tuple(ev[1:])
    if isinstance(ev, dict):
        k = ev["kind"]
        names = _FIELDS.get(k, ())
        return k, tuple(ev.get(n) for n in names)
    k = ev.kind
    args = getattr(ev, "args", None)
    if args is None:
        args = tuple(getattr(ev, n, None) for n in _FIELDS.get(k, ()))
    return k, tuple(args)


_FIELDS = {"move": ("dx", "dy"), "wheel": ("v", "h"), "key": ("sc", "down"), "btn": ("b", "down"),
           "edge": ("edge", "pos"), "hotkey": ("action",), "panic": (), "released": ("reason",)}
# Our screen edge left through -> the target's edge entered through.
OPPOSITE = {wire.EDGE_LEFT: wire.EDGE_RIGHT, wire.EDGE_RIGHT: wire.EDGE_LEFT,
            wire.EDGE_TOP: wire.EDGE_BOTTOM, wire.EDGE_BOTTOM: wire.EDGE_TOP}
EDGE_NAMES = {"left": wire.EDGE_LEFT, "right": wire.EDGE_RIGHT, "top": wire.EDGE_TOP, "bottom": wire.EDGE_BOTTOM}


class Link:
    """Everything Link on this laptop; what the UI and tray call.

    Status reaches the UI through on_status(peer_id_hex, status_dict) for paired laptops,
    on_target(status_dict) when this laptop is or stops being controlled, on_notice(text) for
    warnings, and on_pair_request(PairRequest) when another laptop asks to pair.
    """

    def __init__(self, config, inj=None, desktop=desktop_flags, port=wire.TCP_PORT):
        from .linkpair import Pairing
        self.config, self.port = config, port
        self.on_status = lambda peer, st: None
        self.on_target = lambda st: None
        self.on_notice = lambda s: None
        self.on_pair_request = lambda req: None
        self.on_paired = lambda peer, name, request_id=None: None   # request_id: B's PairRequest.id, None for codes
        self.on_hello = lambda peer, m: None          # a laptop's monitors arrived (either role)
        self.on_ask = lambda peer, offer: False       # files from a laptop set to "ask": True to take them
        self.on_change = lambda: None                 # the server: role() may differ, tell the phones
        self.on_returned = None                       # (peer, side, pos, mon) -> True if handled
        self.dialer = None                            # set by the server when iroh is available
        self.source = None
        self.controllers = {}               # device id -> LinkController
        self.window = None                  # remotewin.RemoteWindow in control: pointer moves go to it
        self.current = None                 # the controller in control
        self.last = None                    # for the switch hotkey
        self.paused_until = 0.0
        self.target = LinkTarget(config, inj, desktop, on_status=self._target_status,
                                 on_message=self._message, on_hello=lambda d, m: self.on_hello(d.hex(), m),
                                 **({"elevated": lambda: False, "monitors": lambda: []} if inj is not None else {}))
        self.pairing = Pairing(config, on_request=lambda r: self.on_pair_request(r),
                               on_paired=self._paired, port=port)
        self.target.on_edge_out = lambda s: self._drag_out(s.device_id)
        self.target.dragging_files = lambda: self.drag is not None and self.drag.on_edge()
        self.clip = None
        self.drag = None                    # linkdrag.DragManager: files dragged across the edge
        self._lock = threading.RLock()
        self._take_lock = threading.RLock()
        self._running = False

    # ---- lifecycle
    def attach(self, server):
        """Called by Server.enable_link once the server listens."""
        self.port = self.pairing.port = server.port
        self.target.udp_port = server.port

    def start(self, clipboard=True, drag=None):
        """drag: files dragged across the edge (needs the clipboard part); defaults to clipboard."""
        self._running = True
        if clipboard and self.clip is None:
            from .linkclip import LinkClip
            self.clip = LinkClip(self)
            self.clip.on_ask = lambda peer, offer: self.on_ask(peer, offer)
            self.clip.start()
        if (clipboard if drag is None else drag) and self.clip is not None and self.drag is None:
            from .linkdrag import DragManager
            self.drag = DragManager(self).start()
        for d in self.config.hosts():
            self._controller(d)
        return self

    def stop(self):
        self._running = False
        for c in list(self.controllers.values()):
            c.stop()
        self.target.stop()
        if self.clip:
            self.clip.stop()
        if self.drag:
            self.drag.stop()

    def _target_status(self, st):
        d = self.drag
        if d is not None:
            try:
                d.controlled(st)
            except Exception:
                pass
        self.on_target(st)
        self._changed()

    def _changed(self):
        try:
            self.on_change()
        except Exception:
            pass

    def role(self):
        """What the phones show: {"peer": name, "role": "controller" | "target" | "idle"}."""
        c = self.current
        if c is not None:
            return {"peer": c.name, "role": "controller"}
        t = self.target.controlled_by()
        if t:
            return {"peer": t[1], "role": "target"}
        for c in list(self.controllers.values()):
            if c.state in ("connected", "controlling"):
                return {"peer": c.name, "role": "idle"}
        return {"peer": "", "role": "idle"}

    def _controller(self, device_id):
        with self._lock:
            c = self.controllers.get(device_id)
            if c is None and self._running:
                c = LinkController(self.config, device_id, on_status=self._status, on_return=self._returned,
                                   on_message=self._message, on_notice=lambda s: self.on_notice(s),
                                   on_hello=lambda d, m: self.on_hello(d.hex(), m),
                                   dialer=lambda rid: self.dialer(rid) if self.dialer else None, finder=_find_host)
                self.controllers[device_id] = c
                c.start()
            return c

    def _status(self, device_id, st):
        self.on_status(device_id.hex(), st)
        self._changed()

    def _paired(self, device_id, name, request_id=None):
        self._controller(device_id)
        self.on_paired(device_id.hex(), name, request_id)

    # ---- pairing (UI)
    def pair_start(self, host, port=wire.TCP_PORT, code=None, on_sas=lambda sas, fp: None, cancel=None,
                   bridged=False):
        """On A: pair with the laptop at host. Blocks (run it on a thread). Returns peer id hex."""
        from .linkpair import pair_with
        device_id, name = pair_with(self.config, host, port, code=code, on_sas=on_sas, my_port=self.port,
                                    cancel=cancel, bridged=bridged)
        self._controller(device_id)
        return device_id.hex()

    def pair_confirm(self, request_id, accept=True):
        """On B: the person matched the 6-digit code (or refused)."""
        return self.pairing.confirm(request_id, accept)

    def pair_code(self):
        """On B: a fresh code to type on the other laptop, good for 2 minutes and 5 tries."""
        return self.pairing.new_code()

    def discover(self, timeout=1.0):
        from .linkpair import discover
        paired = {d.hex() for d in self.config.hosts()}
        found = discover(timeout, skip=self.config.host_id.hex())
        for f in found:
            f["paired"] = f["h"] in paired
        return found

    def peers(self):
        """Paired laptops for the Laptops tab."""
        out = []
        ctl = self.target.controlled_by()
        for d, rec in self.config.hosts().items():
            c = self.controllers.get(d)
            st = c.status() if c else {"state": "offline", "rtt_ms": None, "flags": 0}
            out.append({"id": d.hex(), "name": rec["name"], "fp": rec.get("fp", ""), "perms": rec["perms"],
                        "addrs": rec.get("addrs", []), "seen": rec.get("seen", 0), "state": st["state"],
                        "rtt_ms": st.get("rtt_ms"), "controls_me": bool(ctl and ctl[0] == d)})
        return out

    def set_permissions(self, peer, **perms):
        """control, clipboard (bool), files ('ask', True, False), internet (bool). Set on B."""
        d = bytes.fromhex(peer) if isinstance(peer, str) else peer
        ok = self.config.set_host_perms(d, **perms)
        if ok and perms.get("control") is False:
            ctl = self.target.controlled_by()
            if ctl and ctl[0] == d:
                with self.target._lock:
                    if self.target.active:
                        self.target._end(self.target.active, "permission")
        return ok

    def set_enabled(self, on: bool):
        self.config.settings["link_enabled"] = bool(on)
        self.config.save()
        if not on:
            self.release("disabled")

    def forget(self, peer):
        d = bytes.fromhex(peer) if isinstance(peer, str) else peer
        with self._lock:
            c = self.controllers.pop(d, None)
        if c:
            c.stop()
        self.config.forget(d)

    def connect(self, peer, edge=wire.EDGE_LEFT, pos=0.5):
        """Hotkey or tray: take control of that laptop now."""
        d = bytes.fromhex(peer) if isinstance(peer, str) else peer
        c = self.controllers.get(d) or self._controller(d)
        return self._enter(c, edge, pos)

    def release(self, reason="user"):
        """Tray Release: control comes back here."""
        c = self.current
        if c:
            c.leave(wire.LEAVE_PANIC if reason == "panic" else wire.LEAVE_USER)
        self._returned(c.device_id if c else None, None, None)

    def status(self):
        c = self.current
        return {"enabled": bool(self.config.settings.get("link_enabled")), "controlling": c.name if c else "",
                "controlling_id": c.device_id.hex() if c else "", "target": self.target.status(),
                "paused": max(0.0, self.paused_until - time.monotonic())}

    # ---- input from linkinput
    def attach_source(self, source):
        """source.on_event is set to feed(). Optional source methods: capture(on), place(side, pos)."""
        self.source = source
        try:
            source.on_event = self.feed
        except AttributeError:
            pass

    def _enter(self, c, edge, pos):
        if c is None or time.monotonic() < self.paused_until:
            return False
        if not self.config.settings.get("link_enabled"):
            return False
        ctl = self.target.controlled_by()
        if ctl and ctl[0] == c.device_id:
            return False                       # loop guard: never drive the laptop that drives us
        return self._take(c, lambda: c.enter(edge, pos))

    def _take(self, c, enter) -> bool:
        """Control goes to c. It may refuse (locked, not allowed) before enter() even returns, so c is
        current first, and the mouse is only captured while c really has control."""
        with self._take_lock:
            old = self.current
            if old is not None and old is not c:
                old.leave()
            self._drag_out(c.device_id)
            self.current = c
            if not enter():
                self.current = None             # the old one was left above
                self._capture(False)
                self._changed()
                return False
            self.last = c
            self._capture(True)
            if self.current is not c or not c.entered:
                if self.current is c:
                    self.current = None
                if self.current is None:
                    self._capture(False)
                self._changed()
                return False
        self._changed()
        return True

    def _capture(self, on):
        fn = getattr(self.source, "capture", None)
        if fn:
            try:
                fn(on)
            except Exception:
                pass

    def enter_at(self, peer, edge: int, x: int, y: int) -> bool:
        """Takes control with the cursor landing on that pixel of the target (from layout.cross)."""
        d = bytes.fromhex(peer) if isinstance(peer, str) else peer
        c = self.controllers.get(d)
        if c is None or time.monotonic() < self.paused_until or not self.config.settings.get("link_enabled"):
            return False
        ctl = self.target.controlled_by()
        if ctl and ctl[0] == d:
            return False
        if c.ch is None:
            return False
        return self._take(c, lambda: c.enter(edge, at=(int(x), int(y))))

    def _returned(self, device_id, side, pos, mon=None):
        if self.current and (device_id is None or self.current.device_id == device_id):
            self.current = None
            self._capture(False)
            self._changed()
            if side is not None and self.on_returned is not None:
                try:
                    if self.on_returned(device_id.hex() if device_id else "", side, pos, mon):
                        return
                except Exception:
                    pass
            place = getattr(self.source, "place", None)
            if place and side is not None:
                try:
                    place(side, pos)
                except Exception:
                    pass

    def feed(self, ev) -> bool:
        """One input event. True when it went to another laptop (the source swallows it)."""
        kind, a = _norm(ev)
        c = self.current
        if kind == "panic":
            if self.target.active is not None:
                self.target.panic()             # B's own person pressed it
            elif c is None:
                return False                    # nobody controls anything: the keys mean nothing here
            if c:
                c.release_all()
                c.leave(wire.LEAVE_PANIC)
            self._returned(None, None, None)
            self.paused_until = max(self.paused_until, time.monotonic() + PANIC_PAUSE)
            return True
        if kind == "released":
            if c:
                c.leave(wire.LEAVE_USER)
                self._returned(None, None, None)
            return False
        if kind == "hotkey":
            return self._hotkey(a[0])
        if kind == "edge":
            edge = EDGE_NAMES.get(a[0], a[0])
            layout = self.config.settings.get("link_layout")
            peer = (layout if isinstance(layout, dict) else {}).get("edges", {}).get(
                {v: k for k, v in EDGE_NAMES.items()}.get(edge, ""), "")
            if c is None and peer:
                d = bytes.fromhex(peer)
                return self._enter(self.controllers.get(d), OPPOSITE.get(edge, edge), a[1] if a[1] is not None else 0.5)
            return False
        if c is None:
            return False
        if kind == "move":
            w = self.window
            if w is not None and w.device_id == c.device_id:
                return w.move(a[0], a[1])   # absolute positions inside the remote window
            return c.move(a[0], a[1])
        if kind == "wheel":
            return c.wheel(a[0], a[1] or 0)
        if kind == "key":
            return c.key(a[0], bool(a[1]))
        if kind == "btn":
            return c.button(a[0], bool(a[1]))
        return False

    def _hotkey(self, action) -> bool:
        if action == "release":
            self.release()
            return True
        if action == "switch":
            if self.current:
                self.release()
            else:
                ready = [c for c in list(self.controllers.values()) if c.connected]
                if ready:                       # the last one used, if it is still there
                    self._enter(self.last if self.last in ready else ready[0], wire.EDGE_LEFT, 0.5)
            return True
        if action in ("next", "prev"):
            ready = [c for c in self.controllers.values() if c.connected]
            if not ready:
                return True
            order = [None] + ready                   # None is this laptop
            i = order.index(self.current) if self.current in order else 0
            nxt = order[(i + (1 if action == "next" else -1)) % len(order)]
            if nxt is None:
                self.release()
            else:
                self._enter(nxt, wire.EDGE_LEFT if action == "next" else wire.EDGE_RIGHT, 0.5)
            return True
        return False

    def screens_changed(self):
        """A monitor was plugged in, removed or changed here: linked laptops get the new picture."""
        for c in list(self.controllers.values()):
            if c.connected:
                c.send(pack_json(L_HELLO, c.hello()))
        self.target.send_screens()

    # ---- clipboard, files and other messages, either direction
    def send_to(self, device_id: bytes, data: bytes, bulk: bool = True) -> bool:
        """To that laptop on whichever session is up: bulk stream by default, control if bulk=False."""
        c = self.controllers.get(device_id)
        if c and c.connected and (c.send_bulk(data) if bulk else c.send(data)):
            return True
        for s in list(self.target.sessions.values()):
            if s.device_id == device_id:
                (s.send_bulk if bulk else s.send)(data)
                return True
        return False

    def bulk_up(self, device_id: bytes) -> bool:
        """True when a bulk stream to that laptop is open."""
        c = self.controllers.get(device_id)
        if c is not None and c.bulk is not None:
            return True
        return any(s.device_id == device_id and s.bulk is not None for s in list(self.target.sessions.values()))

    def _drag_out(self, device_id):
        """Control is about to cross to that laptop (or back to it): files being dragged go along."""
        d = self.drag
        if d is not None:
            try:
                d.crossing(device_id)
            except Exception:
                pass

    def connected_peers(self):
        ids = {d for d, c in self.controllers.items() if c.connected}
        ids |= {s.device_id for s in list(self.target.sessions.values())}
        return ids

    def _message(self, device_id, data, reply):
        if data[0] == L_DRAG:
            if self.drag is not None:
                self.drag.on_message(device_id, data)
            return
        if self.clip:
            self.clip.on_message(device_id, data, lambda d: self.send_to(device_id, d) or reply(d))
