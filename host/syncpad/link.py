"""Link: one laptop's mouse and keyboard driving another. See docs/PROTOCOL.md, section Link.

A (controller) runs one LinkController per paired laptop it can reach. B (target) runs one
LinkTarget, fed by the server. Link ties both to a local input source and is what the UI calls.
"""
import ctypes
import json
import os
import queue
import random
import secrets
import socket
import struct
import threading
import time
from ctypes import wintypes
from pathlib import Path

from . import netif, wire
from .wire import (L_BTN, L_BTN_S, L_CLIP, L_CLIP_GET, L_DIAL, L_DRAG, L_EDGE, L_EDGE_S, L_ENTER, L_ENTER_S, L_HELLO, L_KEY,
                   L_KEY_S, L_LAYOUT, L_LEAVE, L_LEAVE_S, L_MOVE, L_PING, L_PING_S, L_RELEASE_ALL, L_STATE, L_STATE_S,
                   LABS, LSTATE, M_DATA, M_LABS, M_LSTATE, Channel, LinkKeys, LTotals, UdpCrypto, WireError)

TIMEOUT = 0.25            # nothing from the controller this long while in control: release everything
KEEPALIVE = 0.02          # 50 Hz
MIN_GAP = 0.001           # at most 1 kHz
PING_EVERY = 1.0
IDLE = 4.0                # TCP silence that ends a link connection
IDLE_CABLE = 2.5          # the same over a direct cable, which never stutters
RESUME = 1.5              # after a lost connection, control waits this long for another way
HEAD_START = 0.3          # a slower kind of route waits this long for a better one that is still trying
BUSY = 1.5                # clipboard data or files moved this recently: do not change routes
BRIDGE = "127.0.0.2"      # remote.FROM: a connection that came through the internet
CAPS = ["keys", "clip", "edge", "layout", "move", "back", "resume"]     # move: L_MOVE, back: L_DIAL, resume: files
# go on where they stopped, keep their folders, and can be sent without a drag (linkclip.py, linkdrag.py)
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
        self.on_entry = lambda e: None       # hub.py's timeline

    def write(self, **entry):
        self.on_entry(entry)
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
        self.power = {}            # its battery, from there too
        self.elevated = False
        self.held = set()          # buttons the controller holds down here
        self.late = None           # a push that overtook the button's release: looked at again then
        self.bulk = None           # the second stream (clipboard data, files), once A opened it
        self.keys = set()          # keys the controller holds down here
        try:
            self.local = ch.sock.getsockname()[0]
        except (OSError, AttributeError):
            self.local = ""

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
        self.driving = lambda device_id: False  # Link: this laptop controls that one
        self.is_cable = lambda peer_ip, local_ip: False      # Link: that address is at the end of a direct cable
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
        self._busy = threading.Event()        # _watch() has something to watch
        self.active = None            # the session in control
        self.blocked = {}             # device id -> monotonic time the block ends
        self.udp_port = wire.UDP_PORT
        self._lock = threading.RLock()
        self._stop = False
        self._flags = 0
        self.power = {}               # this laptop's battery, as hub.battery() has it
        self._told_locked = set()     # device ids that heard "locked" and not yet "unlocked"
        threading.Thread(target=self._watch, daemon=True, name="syncpad-link-watch").start()

    @property
    def active(self):
        return self._active

    @active.setter
    def active(self, s):
        self._active = s
        if s is not None:
            self._busy.set()                  # whoever sets it: from now on _watch() looks after held keys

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
                                "caps": CAPS, "power": self.power}).encode())
            self.config.host_seen(device_id, addr[0] if addr else None, bool(addr) and self.is_cable(addr[0], s.local))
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
                    (s.keys.add if down else s.keys.discard)(sc)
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
                    s.keys.clear()
                    self.inj.release_all()
        elif t == L_MOVE:
            self._take_over(s, unpack_json(data))
        elif t == L_PING:
            _, reply, ts, _ = L_PING_S.unpack(data)
            if not reply:
                s.send(L_PING_S.pack(L_PING, 1, ts, time.perf_counter_ns()))
        elif t == L_HELLO:
            m = unpack_json(data)
            if m.get("only") is False:                # its person takes control: its windows are not view only any more
                from .viewers import not_only
                not_only(self, s.device_id)
                return
            if isinstance(m.get("monitors"), list):
                s.monitors = m["monitors"]
            if isinstance(m.get("power"), dict):
                s.power = m["power"]
                if len(m) == 1:
                    return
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
            from .viewers import only_looking
            if only_looking(self, s.device_id):         # its window is view only: held to that here too
                flags |= wire.ST_DENIED
            if self.blocked.get(s.device_id, 0) > time.monotonic():
                flags |= wire.ST_BLOCKED
            if flags:
                s.epoch = epoch
                if flags & (wire.ST_LOCKED | wire.ST_SECURE):
                    self._told_locked.add(s.device_id)
                    self._busy.set()
                s.send(L_STATE_S.pack(L_STATE, epoch, flags))
                return
            if self.driving(s.device_id):              # both went over at the same moment: neither drives the one that drives it
                s.epoch = epoch
                s.send(L_LEAVE_S.pack(L_LEAVE, epoch, wire.LEAVE_USER))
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
            s.keys.clear()
            s.late = None
            s.last_rx = time.monotonic()
            self.active = s
            if x != KEEP and y != KEEP:
                self.inj.move_to(x, y)
            if fresh:
                s.started = time.time()
                self.audit.write(event="start", peer=s.device_id.hex(), name=s.name)
        self.on_status(self.status())

    def _take_over(self, s, m):
        """The laptop in control moved to a better route (L_MOVE): session s goes on where its old one was,
        same epoch, same totals, and what is held down stays held."""
        old = self.sessions.get(int(m["sid"]))
        epoch, kseq = int(m["epoch"]), int(m["kseq"])
        down = {(str(k), int(v)) for k, v in m.get("down", [])[:64]}
        if old is s or (old is not None and old.device_id != s.device_id):
            old = None
        end = time.monotonic() + TIMEOUT                 # its last keys may still be on the slower way
        while old is not None and self.active is old and old.kseq < kseq and time.monotonic() < end:
            time.sleep(0.002)
        with self._lock:
            s.epoch = epoch
            if old is None or self.active is not old or old.epoch != epoch:
                s.send(L_LEAVE_S.pack(L_LEAVE, epoch, wire.LEAVE_LOST))      # control ended meanwhile
                return
            s.totals, s.q, s.kseq, s.edge, s.edge_sent = old.totals, old.q, kseq, old.edge, old.edge_sent
            s.spans, s.monitors, s.started, s.stalled, s.elevated = old.spans, old.monitors, old.started, old.stalled, old.elevated
            s.late, s.entered, old.entered = old.late, True, False
            s.held, s.keys = {v for k, v in down if k == "b"}, {v for k, v in down if k == "k"}
            if not old.stalled:                          # else everything was let go: nothing is pressed again
                for v in old.keys ^ s.keys:
                    self.inj.key_scan(v, v in s.keys)
                for v in old.held ^ s.held:
                    self.inj.button(v, v in s.held)
            s.last_rx = time.monotonic()
            self.active = s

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
            s.stalled = False                # also when nothing moved: the next silence lets go again
            q = bq >> 8
            if s.q is not None and diff24(q, s.q) <= 0:
                return                       # older than a total already applied (UDP behind TCP)
            s.q = q
            d = s.totals.update(epoch, dx, dy, w, h)
            if d is None:
                return
            px, py, dw, dh = d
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
            if self.active is None and not self._told_locked:
                self._busy.wait()             # nobody is in control: nothing to let go of
                self._busy.clear()
                continue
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
                            self._told_locked.add(s.device_id)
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
            ids, self._told_locked = self._told_locked, set()          # by laptop: its session may be another one by now
            told = [s for s in self.sessions.values() if s.device_id in ids and self.active is not s]
        for s in told:
            s.send(L_STATE_S.pack(L_STATE, s.epoch, 0))
        if self._flags:
            self._flags = 0
            self.on_status(self.status())

    def drop(self, device_id: bytes):
        """That laptop is not paired any more: its control ends and its sessions close."""
        with self._lock:
            gone = [s for s in self.sessions.values() if s.device_id == device_id]
            a = self.active
            if a is not None and a.device_id == device_id:
                self._end(a, "forgotten")
                a.send(L_LEAVE_S.pack(L_LEAVE, a.epoch, wire.LEAVE_USER))
        for s in gone:
            s.ch.close()

    def stop(self):
        self._stop = True
        self._busy.set()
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


def _find_host(device_id: bytes, net=None):
    """[(address, port, our address)] of that laptop if it answers discovery on this laptop's networks, the best first."""
    from .linkpair import discover
    h = device_id.hex()
    f = next((f for f in discover(0.6, adapters=net.adapters if net and net.adapters else None, want=h) if f["h"] == h), None)
    if not f:
        return []
    return [(a[0], f["port"], a[2]) for a in f.get("addrs") or [(f["addr"], False, None)]]


def diff32(new, old):
    return wire.diff32(new & 0xFFFFFFFF, old & 0xFFFFFFFF)


# ======================================================================== A: controller
def knock(config, device_id: bytes, sock):
    """The first half of the handshake: that laptop knows us. Nothing starts there until greet()."""
    key = config.devices[device_id]["key"]
    cn = os.urandom(16)
    sock.sendall(wire.MAGIC + bytes([wire.KIND_LINK]) + config.host_id + cn)
    r = wire.recv_exact(sock, 20)
    if r[:4] != wire.MAGIC:
        raise WireError("not SyncPad")
    return LinkKeys(key, cn, r[4:])


def greet(sock, keys):
    """The second half: opens the session. (channel, keys, welcome)."""
    ch = Channel(sock, keys.c2s, keys.s2c)
    ch.send(json.dumps({"t": "hello", "role": "host-link", "model": socket.gethostname()[:60],
                        "v": wire.LINK_VERSION, "caps": CAPS}).encode())
    welcome = json.loads(ch.recv())
    if welcome.get("t") != "welcome":
        raise WireError("refused")
    return ch, keys, welcome


def connect(config, device_id: bytes, host: str, port: int, timeout=3.0, hello=None):
    """Opens an authenticated link session to a paired laptop: (channel, keys, welcome)."""
    config.devices[device_id]["key"]                    # unknown: KeyError before anything is dialled
    sock = netif.dial(host, port, timeout)
    try:
        return greet(sock, knock(config, device_id, sock))
    except BaseException:
        sock.close()
        raise


def why_not(e) -> str:
    """One word for a failed try, for hub.py."""
    if isinstance(e, ConnectionRefusedError):
        return "refused"
    if isinstance(e, TimeoutError):
        return "silent"
    if isinstance(e, WireError):
        return "other" if "not SyncPad" in str(e) else "hungup"
    if isinstance(e, ConnectionError):
        return "hungup"
    return "network"


CABLE, LAN, INTERNET = 0, 1, 2                          # better routes first


class Route:
    """One way to a laptop. back: that laptop called us, because we cannot call it (its firewall)."""

    def __init__(self, rank, host, port, local=None, udp=None, back=False):
        self.rank, self.host, self.port, self.local, self.udp, self.back = rank, host, port, local, udp, back
        self.via = ("cable", "lan", "internet")[rank]
        self.order = rank + (0.5 if back else 0)
        self.sock = self.keys = None

    def close(self):
        if self.sock is not None:
            self.sock.close()


class Door:
    """A loopback port that reaches a laptop which has to call us: every connection to it asks for one call.
    For what dials LinkController.route itself: the bulk stream and the remote window's screen channel."""

    def __init__(self, caller):
        self.caller = caller
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._loop, daemon=True, name="syncpad-link-door").start()

    def _loop(self):
        while True:
            try:
                a, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._join, args=(a,), daemon=True).start()

    def _join(self, a):
        b = self.caller()
        if b is None:
            a.close()
            return
        for s in (a, b):
            s.settimeout(None)
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        threading.Thread(target=self._pump, args=(b, a), daemon=True).start()
        self._pump(a, b)

    @staticmethod
    def _pump(a, b):
        try:
            while d := a.recv(256 * 1024):
                b.sendall(d)
        except OSError:
            pass
        for s in (a, b):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            s.close()

    def close(self):
        self.sock.close()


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
                 dialer=None, finder=None, net=None, caller=None):
        self.config, self.device_id = config, device_id
        self.finder = finder           # device id -> [(address, port[, our address])] now, or one, or None
        self.net = net or netif.Watcher(lambda: [])
        self.caller = caller           # cable only? -> a socket that laptop opened to us (Link.call), or None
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
        self.via = "lan"               # cable, lan or internet
        self.local = None              # our address of the live session
        self._local_known = False      # one of our adapters had it then
        self.route = None              # (host, tcp port) of the live session
        self._door = None              # Door, while that laptop has to call us
        self._edge = wire.EDGE_LEFT    # the side control last went in through
        self._gone = threading.Event() # the live session ended
        self._look = threading.Event() # the networks changed: look for a better route now
        self._bulk_at = 0.0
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
        self._ubound = ""              # the address it is bound to
        self._sendto = self._usock.sendto      # the tests drop packets here
        self.flags = 0
        self.power = {}                # this laptop's battery
        self.tried = {}                # way -> why the last try there failed: hub.diagnose_laptop() has the words

    # ---- lifecycle
    def start(self):
        if not self._run:
            self._run = True
            threading.Thread(target=self._connect_loop, daemon=True, name="syncpad-link-conn").start()
            threading.Thread(target=self._udp_loop, daemon=True, name="syncpad-link-udp").start()
            threading.Thread(target=self._better_loop, daemon=True, name="syncpad-link-route").start()
        return self

    def stop(self):
        self._run = False
        self.leave(wire.LEAVE_USER)
        ch = self.ch
        if ch:
            ch.close()
        self._wake.set()
        self._wake_conn.set()
        self._gone.set()
        self._look.set()
        self._set("offline")

    def net_changed(self):
        """A cable, Wi-Fi or another network came or went."""
        self._wake_conn.set()
        self._look.set()

    @property
    def connected(self):
        return self.ch is not None

    def _set(self, state):
        if state != self.state:
            self.state = state
            self._tell()

    def _tell(self):
        try:
            self.on_status(self.device_id, self.status())
        except Exception:
            pass

    def status(self):
        return {"id": self.device_id.hex(), "name": self.name, "state": self.state,
                "rtt_ms": round(self.rtt * 1000, 1) if self.rtt is not None else None, "flags": self.flags,
                "via": self.via}

    # ---- finding a way there
    def _connect_loop(self):
        delay = 1.0
        while self._run:
            self._wake_conn.clear()
            self._set("searching")
            s = self._race(20.0)
            if s is None:
                delay = 1.0 if self._wake_conn.wait(delay) else min(delay * 2, 15.0)
                continue
            delay = 1.0
            self._gone.clear()
            if not self._install(*s):
                continue
            while self._run:
                self._gone.wait()
                self._gone.clear()
                if self.ch is None and not self._resume():
                    break

    def _routes(self, go):
        """Every way there may be, tried by go(rank, delay, fn); fn returns a Route that got through, or None."""
        rec = self.config.devices.get(self.device_id, {})
        known = list(dict.fromkeys(a for a in [*self.addrs, *rec.get("addrs", [])] if a and not a.startswith("iroh:")))
        cables = self.net.cables()
        cabled = list(dict.fromkeys([*rec.get("cable", []), *(a for a in known if netif.is_link_local(a))]))
        for a in cables:                                # without a cable these addresses are not even tried
            for h in cabled:
                src = a.source(h)
                if src:
                    go(CABLE, 0, lambda h=h, src=src: self._knock(Route(CABLE, h, self.port, src)))
        lan = [h for h in known if not netif.is_link_local(h)]
        for h in lan:
            r = CABLE if self.net.is_cable(h) else LAN
            go(r, 0, lambda h=h, r=r: self._knock(Route(r, h, self.port)))
        best = CABLE if cables else LAN
        if self.finder:
            go(best, 0 if cables or not lan else 0.5, self._find)
        if self.caller:
            go(best, 0.1, self._called)
        if self.dialer and rec.get("remote") and rec.get("perms", {}).get("internet"):
            go(INTERNET, 0.4, lambda: self._far(rec["remote"]))

    def _knock(self, r, timeout=3.0):
        try:
            if r.sock is None:
                r.sock = netif.dial(r.host, r.port, timeout, r.local)
            r.sock.settimeout(timeout)
            r.keys = knock(self.config, self.device_id, r.sock)
            r.local = r.sock.getsockname()[0]
            return r
        except BaseException:
            r.close()
            raise

    def _find(self, worst):
        """That laptop's address changed, or it is on a cable: ask the networks where it is."""
        hits = self.finder(self.device_id) or []
        routes = []
        for hit in [hits] if isinstance(hits, tuple) else hits:
            host, port, src = (*hit, None)[:3]
            cable = self.net.is_cable(host, src)
            routes.append(Route(CABLE if cable else LAN, host, port or self.port, src if cable else None))
        for r in sorted(routes, key=lambda r: r.rank):
            if r.rank <= worst:
                try:
                    return self._knock(r, 1.5)
                except (OSError, WireError):
                    continue
        return None

    def _called(self, worst):
        sock = self.caller(self.device_id, worst == CABLE)
        if sock is None:
            return None
        host, local = sock.getpeername()[0], sock.getsockname()[0]
        r = Route(CABLE if self.net.is_cable(host, local) else LAN, host, self.port, local, back=True)
        r.sock = sock
        return self._knock(r)

    def _far(self, remote):
        at = self.dialer(remote)
        return self._knock(Route(INTERNET, at[0], at[1], udp=at[2]), 8.0) if at else None

    def _race(self, limit, worst=INTERNET):
        """Tries every way at once, so a dead address costs nothing, and opens a session over the best one
        that works: (route, channel, keys, welcome), or None. worst: no route of a slower kind than this."""
        lock, got, trying, over, idle = threading.Condition(), [], [], [], [0]

        def go(rank, delay, fn):
            if rank > worst:
                return
            me = [rank]
            trying.append(me)

            def run():
                r, bad = None, None
                try:
                    with lock:
                        if delay:                       # no longer than the others need to fail
                            idle[0] += 1
                            lock.notify_all()
                            lock.wait_for(lambda: over or idle[0] >= len(trying), delay)
                            idle[0] -= 1
                    if not over and self._run:
                        r = fn(worst) if fn in (self._find, self._called) else fn()
                        bad = "unseen" if r is None and fn != self._called else None
                except (OSError, WireError, ValueError, KeyError, TypeError, IndexError) as e:
                    bad = why_not(e)
                finally:
                    if bad and not over and worst == INTERNET:
                        self.tried["found" if fn == self._find else ("cable", "lan", "internet")[rank]] = bad
                    with lock:
                        trying[:] = [t for t in trying if t is not me]
                        if r is not None and not over and r.rank <= worst:
                            got.append(r)
                            r = None
                        lock.notify_all()
                    if r is not None:
                        r.close()
            jobs.append(run)

        jobs = []
        self._routes(go)
        for run in jobs:
            threading.Thread(target=run, daemon=True, name="syncpad-link-try").start()
        end, first = time.monotonic() + limit, None
        try:
            while True:
                with lock:
                    while True:
                        now = time.monotonic()
                        got.sort(key=lambda r: r.order)
                        if got:
                            first = first or now
                            if now >= first + HEAD_START or not any(t[0] < got[0].order for t in trying):
                                r = got.pop(0)
                                break
                        elif not trying or now >= end or not self._run or (worst == INTERNET and self._wake_conn.is_set()):
                            return None
                        lock.wait(0.05)
                try:
                    return (r, *greet(r.sock, r.keys))
                except (OSError, WireError, ValueError):
                    r.close()
        finally:
            with lock:
                over.append(True)
                lock.notify_all()
            for r in got:
                r.close()

    # ---- the live session, and moving it to another route
    def _busy(self):
        return time.monotonic() - self._bulk_at < BUSY

    def _install(self, r, ch, keys, welcome, moving=False) -> bool:
        """Makes this the live session. moving: from the present one, control and all."""
        door = Door(lambda: self.caller(self.device_id, r.rank == CABLE)) if r.back else None
        with self._lock:
            old, oldbulk, olddoor = self.ch, self.bulk, self._door
            if not self._run or moving and (old is None or self._busy() or
                                            (self.entered and "move" not in (welcome.get("caps") or []))):
                ch.close()                      # nothing to move, or not now: a later look gets another try
                if door:
                    door.close()
                return False
            on = moving and self.entered
            if on:
                self._flush_tcp()
                sid = (self.welcome or {}).get("sid")
            self.bulk, self._door = None, door
            self.welcome, self.via = welcome, r.via
            self.route = self._dial = ("127.0.0.1", door.port) if door else (r.host, r.port)
            self.local = None if r.udp else r.local
            self.udp = UdpCrypto(int(welcome["sid"]), keys.udp_c2s, keys.udp_s2c)
            # Its firewall lets no UDP in when it had to call us: pointer moves take the TCP connection then.
            self.uaddr = None if r.back else ("127.0.0.1", r.udp) if r.udp else (r.host, int(welcome.get("udp", r.port)))
            self._local_known = self.net.owner(self.local) is not None
            bind = r.local if r.rank == CABLE and not r.back else ""
            if bind != self._ubound:            # from the cable's own address, or it could leave through another 169.254 network
                try:
                    u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    u.bind((bind, 0))
                    self._usock, self._sendto, self._ubound = u, u.sendto, bind
                except OSError:
                    pass
            if not r.udp and not r.back:
                self.port = r.port
                if r.rank == LAN:
                    self.addrs = [r.host] + [a for a in self.addrs if a != r.host][:5]
            self.ch = ch
            self._look.set()                    # _better_loop: is there a better way than this one?
            if on:
                self._tcp(pack_json(L_MOVE, {"sid": sid, "epoch": self.epoch, "kseq": self.kseq, "down": sorted(self.down)}))
                self._dirty = True
        ch.sock.settimeout(IDLE_CABLE if r.rank == CABLE else IDLE)
        if not r.udp:
            self.config.host_seen(self.device_id, r.host, r.rank == CABLE)
        if isinstance(welcome.get("remote"), str):
            _set_remote(self.config, self.device_id, welcome["remote"])
        try:
            self._tcp(pack_json(L_HELLO, {**self.hello(), "caps": CAPS, "power": self.power}))
            if self.spans is not None:
                self._tcp(pack_json(L_LAYOUT, {"edges": self.spans}))
            self.on_hello(self.device_id, welcome)
        except Exception:
            pass
        sid = int(welcome["sid"])
        for name, fn, a in (("read", self._read, (ch,)), ("ping", self._ping_loop, (ch,)), ("bulk", self._bulk_loop, (ch, sid))):
            threading.Thread(target=fn, args=a, daemon=True, name="syncpad-link-" + name).start()
        self._wake.set()
        if moving:
            def later():                        # what that laptop still says on the old way is heard first
                time.sleep(1.0)
                old.close()
                for x in (oldbulk, olddoor):
                    if x is not None:
                        x.close()
            threading.Thread(target=later, daemon=True).start()
            self._tell()
        elif not self.entered and self.state in ("searching", "offline"):      # not over a "locked" it already heard
            self._set("connected")
        return True

    def _read(self, ch):
        """One session's frames, until it ends."""
        try:
            while self._run:
                data = ch.recv()
                if data:
                    try:
                        self._message(data)
                    except Exception:                    # whatever it says: without this thread nothing from there is heard any more
                        continue
        except (OSError, WireError):
            pass
        with self._lock:
            ours = self.ch is ch
            if ours:
                self.ch = self.udp = None
                bulk, self.bulk = self.bulk, None
                door, self._door = self._door, None
        ch.close()
        if ours:
            for x in (bulk, door):
                if x is not None:
                    x.close()
            self._gone.set()

    def _resume(self) -> bool:
        """The session broke. While in control, another route gets a moment to take over: the other laptop has
        let go of every key and button, and the pointer goes on from where it is."""
        had = self.entered
        s = self._race(RESUME, LAN) if had and self._run else None
        if s and self._install(*s):
            with self._lock:
                on, self.entered = self.entered, False
                self.down.clear()
                ok = on and self._begin(self._edge, KEEP, KEEP, 0)
            if ok:
                self._tell()
                self._wake.set()
                return True
            if not on:                          # the person left control meanwhile
                self._set("connected")
                return True
        with self._lock:
            self.entered = False
            self.down.clear()
        if had:
            self.on_notice(f"Link to {self.name} lost, keys released")
            self.on_return(self.device_id, None, None)
        if self.ch is not None:
            self._set("connected")
            return True
        self._set("searching" if self._run else "offline")
        return False

    def _better_loop(self):
        """While connected: drops a route whose network is gone, and moves to a cable (or home from the
        internet) as soon as that laptop answers there."""
        next_cable = next_lan = 0.0
        while self._run:
            # Once a second while there may be a better way; else only now and then, as net_changed() and
            # _install() say when something is new.
            seek = self.ch is not None and (self.via == "internet" or self.via != "cable" and bool(self.net.cables()))
            if self._look.wait(1.0 if seek else 10.0):
                self._look.clear()
                next_cable = next_lan = 0.0
            ch = self.ch
            if not self._run or ch is None:
                continue
            if self._local_known:
                a = self.net.owner(self.local)
                if a is None or not a.up:
                    ch.close()                          # the cable was pulled: no need to wait for silence
                    continue
            now = time.monotonic()
            if self._busy():
                continue
            s = None
            if self.via != "cable" and self.net.cables() and now >= next_cable:
                next_cable = now + (1.0 if now - self.net.since < 60 else 5.0)
                s = self._race(1.5, CABLE)
            elif self.via == "internet" and now >= next_lan:
                next_lan = now + 20.0
                s = self._race(4.0, LAN)
            if s:
                self._install(*s, moving=True)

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
                        if data[0] == M_DATA:
                            self._bulk_at = time.monotonic()
                        try:
                            self.on_message(self.device_id, data, self.send_bulk)
                        except Exception:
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
        if data[:1] == bytes([M_DATA]):
            self._bulk_at = time.monotonic()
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
                if isinstance(m.get("power"), dict):
                    self.welcome["power"] = m["power"]
                    if len(m) == 1:
                        return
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
            x, y = at if at else (self.entry_point(edge, pos) if pos is not None else (KEEP, KEEP))
            if not self._begin(edge, x, y, mods):
                return False
        if self.entered:                    # unless the answer was a quick no
            self._set("controlling")
            if not self.entered:            # it came just now: what it said counts, not this
                self._set("searching" if self.ch is None else "locked" if self.flags & (wire.ST_LOCKED | wire.ST_SECURE) else "connected")
        self._wake.set()
        return True

    def _begin(self, edge, x, y, mods) -> bool:
        """Caller holds the lock."""
        self.epoch = (self.epoch + 1) & 0xFFFFFFFF or 1
        self._edge = edge
        self._tot = [0, 0, 0, 0]
        self._q = 0
        self._mask = 0
        self._abs = None
        self.kseq = 0
        self.down.clear()
        self.flags = 0                      # before asking: the answer may be a quick no
        if not self._tcp(L_ENTER_S.pack(L_ENTER, self.epoch, edge, x, y, mods & 0xFFFF)):
            return False
        self.entered = True
        self._wake.set()                    # _udp_loop: the signs of life start now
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
            if self.entered and self.udp:
                msg = LABS.pack(M_LABS, self.epoch, x, y, self._mask & 0xFF)
                if self.uaddr is None:
                    self._tcp(msg)
                    return
                try:
                    self._sendto(self.udp.seal(msg), self.uaddr)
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
            self._wake.wait(KEEPALIVE if self.entered else None)
            self._wake.clear()
            with self._lock:
                if not self.entered or self.udp is None or self.ch is None:
                    continue
                now = time.perf_counter()
                if not (self._dirty or now - self._last_send >= KEEPALIVE):
                    continue
                addr = self.uaddr
                pkt = self._packet() if addr is None else self.udp.seal(self._packet())
                self._dirty = False
                self._last_send = now
                sendto, ch = self._sendto, self.ch
            try:
                sendto(pkt, addr) if addr is not None else ch.send(pkt)
            except (OSError, WireError, AttributeError):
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
        self.on_cable = lambda st: None               # cable() changed
        self.net = netif.Watcher()                    # this laptop's networks; runs between start() and stop()
        self.net.on_change = self._net_changed
        self.on_network = lambda: None               # the same news for whoever else wants it
        self.relayed = lambda remote_id: False       # whether the internet route to that laptop takes a relay
        self.net.on_tick = self._net_tick
        self.server = None
        self.caps = {}                      # device id -> what that laptop's SyncPad can do
        self.power = {}                     # this laptop's battery, see tell_power()
        self._calls = {}                    # token -> (device id, queue): calls asked for with L_DIAL
        self._calling = threading.Semaphore(8)
        self._fw = ("allowed", 0.0)         # what Windows Firewall says, and when it was read
        self._cable_told = None
        self.dialer = None                            # set by the server when iroh is available
        self.source = None
        self.controllers = {}               # device id -> LinkController
        self.window = None                  # remotewin.RemoteWindow in control: pointer moves go to it
        self.views = {}                     # device id -> the open remotewin.RemoteWindow on that laptop
        self.current = None                 # the controller in control
        self.last = None                    # for the switch hotkey
        self.paused_until = 0.0
        self.target = LinkTarget(config, inj, desktop, on_status=self._target_status,
                                 on_message=self._message, on_hello=self._called_in,
                                 **({"elevated": lambda: False, "monitors": lambda: []} if inj is not None else {}))
        self.pairing = Pairing(config, on_request=lambda r: self.on_pair_request(r),
                               on_paired=self._paired, port=port)
        self.target.is_cable = self.net.is_cable
        self.target.driving = lambda d: (c := self.controllers.get(d)) is not None and c.entered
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
        self.server = server
        self.target.udp_port = server.port

    def start(self, clipboard=True, drag=None):
        """drag: files dragged across the edge (needs the clipboard part); defaults to clipboard."""
        self._running = True
        self.net.start()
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
        self.net.stop()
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
            if self.drag is not None:
                self.drag.changed()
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
                                   on_hello=self._hello, net=self.net, caller=self.call,
                                   dialer=lambda rid: self.dialer(rid) if self.dialer else None,
                                   finder=lambda d: _find_host(d, self.net))
                c.power = self.power
                self.controllers[device_id] = c
                c.start()
            return c

    def _status(self, device_id, st):
        self.on_status(device_id.hex(), st)
        self._changed()
        self._tell_cable()

    def _hello(self, device_id, m):
        if isinstance(m.get("caps"), list):
            self.caps[device_id] = {str(c) for c in m["caps"][:32]}
        self.on_hello(device_id.hex(), m)

    def _called_in(self, device_id, m):
        """That laptop opened a session to us: it is there now, so ours need not wait for its next try."""
        self._hello(device_id, m)
        c = self.controllers.get(device_id)
        if c is not None and (not c.connected or c.via != "cable"):
            c.net_changed()

    # ---- cables and other networks
    def _net_changed(self):
        self.on_network()
        if self.server is not None:
            fn = getattr(self.server, "cable_sockets", None)
            if fn:
                fn([ip for a in self.net.cables() for ip, _ in a.ipv4])
        for c in list(self.controllers.values()):
            c.net_changed()

    def _net_tick(self):
        if self.net.cables() and time.monotonic() - self._fw[1] > 10:
            self._fw = (netif.firewall(port=self.port), time.monotonic())
        self._tell_cable()

    def _tell_cable(self):
        st = self.cable()
        if st != self._cable_told:
            self._cable_told = st
            try:
                self.on_cable(st)
            except Exception:
                pass
            self._changed()

    def _via(self, device_id):
        """(via, our adapter) of that laptop's session, whoever opened it. A cable wins."""
        out = []
        c = self.controllers.get(device_id)
        if c is not None and c.connected:
            out.append((c.via, None if c.via == "internet" else self.net.owner(c.local)))
        for s in list(self.target.sessions.values()):
            if s.device_id == device_id and s.addr:
                far = s.addr[0] == BRIDGE
                via = "internet" if far else "cable" if self.net.is_cable(s.addr[0], s.local) else "lan"
                out.append((via, None if far else self.net.owner(s.local)))
        if not out:
            return "", None
        return next((x for x in out if x[0] == "cable"), out[0])

    def cable(self):
        """The direct cable to another laptop, for the Laptops page. Cheap: nothing is asked of Windows here.

        state: none, waiting (a cable network is up, no paired laptop answers on it yet) or on. kind: usb4,
        ethernet (also a USB-to-Ethernet adapter) or usb (a USB link cable). ports: what this laptop can use.
        found: "" or why a cable that seems plugged in does not work: "usb4_no_network" (Windows sees a computer
        on USB4 but no network came up) or "no_address" (Windows is still giving the cable an address).
        blocked: Windows Firewall here lets nobody in over the cable; see allow_cable()."""
        net = self.net
        out = {"state": "none", "kind": "", "name": "", "mbps": 0, "usb4": net.usb4, "blocked": False, "found": "",
               "ports": {"usb4": net.usb4, "ethernet": any(a.type == "ethernet" for a in net.adapters), "usb": True}}
        used = [a for v, a in map(self._via, self.config.hosts()) if v == "cable"]
        a = next((a for a in used if a), None)
        cables = net.cables()
        if used:
            out["state"] = "on"
        elif cables:
            out["state"] = "waiting"
            out["blocked"] = self._fw[0] != "allowed" and time.monotonic() - net.since > 4
        elif any(x.wired and x.up and not x.ipv4 for x in net.adapters):
            out["found"] = "no_address"
        elif net.peer_seen:
            out["found"] = "usb4_no_network"
        a = a or (cables[0] if cables else None)
        if a:
            out.update(kind=a.type if a.wired else "ethernet", name=a.name, mbps=a.mbps)
        return out

    def allow_cable(self, run=None):
        """Asks Windows (one prompt) to let other laptops reach this program over direct cables, and nothing else.
        Only after the person clicked. Blocks until they answered. (ok, message)."""
        exe = netif.program()
        if netif.firewall(exe, self.port) == "blocked":        # a rule that says no beats one that says yes
            return False, ("Windows Firewall is set to block SyncPad. Open Windows Security, Firewall, "
                           "Allow an app through firewall, and tick SyncPad for private and public networks.")
        try:
            code = (run or netif.run_elevated)(netif.allow_command(exe, self.port))
        except (ValueError, OSError) as e:
            return False, str(e)
        self._fw = (netif.firewall(exe, self.port), time.monotonic())
        self._net_changed()
        self._tell_cable()
        if code == 0:
            return True, "SyncPad is allowed on direct cables"
        return False, "Nothing was changed" if code == -1 else "Windows did not add the rule"

    def call(self, device_id, cable=False, timeout=2.0):
        """Asks that laptop, over a session that is up, to open a connection to this one (its firewall may let
        nobody in). A socket on which it now serves us like a caller, or None. cable: over a direct cable only."""
        if "back" not in self.caps.get(device_id, ()):
            return None
        near = [ip for a in self.net.cables() for ip, _ in a.ipv4]
        addrs = near if cable else near + [ip for ip in netif.real_ips(self.net.adapters) if ip not in near]
        if not addrs:
            return None
        token, q = os.urandom(16), queue.Queue(1)
        self._calls[token] = (device_id, q)
        try:
            if not self.send_to(device_id, pack_json(L_DIAL, {"t": token.hex(), "a": addrs[:8], "p": self.port}), bulk=False):
                return None
            try:
                return q.get(timeout=timeout)
            except queue.Empty:                 # popped already: it is arriving at this very moment
                return None if self._calls.pop(token, None) else q.get(timeout=1)
        except queue.Empty:
            return None
        finally:
            self._calls.pop(token, None)

    def called_back(self, device_id, token, sock) -> bool:
        """The server: that laptop called because we asked. Takes the socket over."""
        want = self._calls.get(token)
        if want is None or want[0] != device_id or self._calls.pop(token, None) is None:
            return False
        want[1].put(socket.socket(fileno=sock.detach()))
        return True

    def _call_back(self, device_id, m):
        """That laptop asks to be called: open a connection to it and serve it as if it had called us."""
        token, port = bytes.fromhex(str(m["t"])), int(m["p"])
        addrs = [str(a) for a in m["a"][:8]]
        if len(token) != 16 or not 0 < port < 65536 or self.server is None or not self._calling.acquire(blocking=False):
            return
        from .server import local_peer
        lock, won = threading.Lock(), []

        def one(ip, source):
            try:
                if won or not local_peer(ip) or self.net.owner(ip):
                    return
                sock = netif.dial(ip, port, 1.5, source)
            except OSError:
                return
            with lock:
                mine = not won
                won.append(ip)
            if not mine:
                sock.close()
                return
            try:
                sock.sendall(wire.MAGIC + bytes([wire.KIND_LINK_BACK]) + self.config.host_id + token)
            except OSError:
                sock.close()
                return
            self.server.adopt(sock, (ip, port), device_id)

        def run():
            try:
                for ip in addrs:                        # the best first, the others a moment later
                    ours = [a.source(ip) for a in self.net.adapters if a.up and a.real and a.source(ip)]
                    for src in (ours if netif.is_link_local(ip) else [None]):
                        threading.Thread(target=one, args=(ip, src), daemon=True, name="syncpad-link-call").start()
                    time.sleep(0.1)
                    if won:
                        break
            finally:
                self._calling.release()
        threading.Thread(target=run, daemon=True, name="syncpad-link-calls").start()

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
        found = discover(timeout, skip=self.config.host_id.hex(), adapters=self.net.adapters or None)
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
            via, a = self._via(d)
            out.append({"via": via, "mbps": a.mbps if a else 0, "wired": bool(a and a.wired),
                        "id": d.hex(), "name": rec["name"], "fp": rec.get("fp", ""), "perms": rec["perms"],
                        "addrs": rec.get("addrs", []), "seen": rec.get("seen", 0), "state": st["state"],
                        "rtt_ms": st.get("rtt_ms"), "controls_me": bool(ctl and ctl[0] == d)})
        return out

    def set_permissions(self, peer, **perms):
        """control, clipboard (bool), files ('ask', True, False), internet (bool). Set on B."""
        d = bytes.fromhex(peer) if isinstance(peer, str) else peer
        try:
            ok = self.config.set_host_perms(d, **perms)
        finally:                                    # also when it could not be saved
            if perms.get("control") is False:
                with self.target._lock:             # an L_ENTER being answered right now is waited for
                    a = self.target.active
                    if a and a.device_id == d:
                        self.target._end(a, "permission")
                        a.send(L_LEAVE_S.pack(L_LEAVE, a.epoch, wire.LEAVE_USER))     # or its mouse stays caught there
            if perms.get("internet") is False:
                c = self.controllers.get(d)
                for ch in [c.ch] * (c is not None and c.via == "internet") + [s.ch for s in list(self.target.sessions.values()) if s.device_id == d and s.addr and s.addr[0] == BRIDGE]:
                    if ch is not None:
                        ch.close()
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
            if self.current is c:
                self.release()
            c.stop()
        self.config.forget(d)
        self.target.drop(d)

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
            w = self.views.get(c.device_id)
            if w is not None and w.view_only:       # the person crosses to it: they do not only want to look any more
                w.leave_view_only()
                c.send(pack_json(L_HELLO, {"only": False}))     # here, so it arrives before L_ENTER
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
            if side is None and self.drag is not None:
                self.drag.stayed()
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
                from .viewers import stop_all
                stop_all(self.target)           # somebody looks at this screen: that ends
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

    def tell_power(self, power: dict):
        """This laptop's battery changed: linked laptops show it."""
        self.power = self.target.power = power
        for c in list(self.controllers.values()):
            c.power = power
            if c.connected:
                c.send(pack_json(L_HELLO, {"power": power}))
        for s in list(self.target.sessions.values()):
            try:
                s.send(pack_json(L_HELLO, {"power": power}))
            except (OSError, WireError):
                pass

    def power_of(self, device_id: bytes) -> dict:
        """That laptop's battery as it last said."""
        c = self.controllers.get(device_id)
        if c is not None and c.connected and (c.welcome or {}).get("power"):
            return c.welcome["power"]
        return next((s.power for s in list(self.target.sessions.values()) if s.device_id == device_id and s.power), {})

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

    def caps_of(self, device_id: bytes) -> set:
        """What that laptop's SyncPad can do, whichever of the two called."""
        c = self.controllers.get(device_id)
        return set(self.caps.get(device_id, ())) | {str(x) for x in ((c.welcome if c else None) or {}).get("caps") or []}

    def stream_to(self, device_id: bytes):
        """The one stream files go on now: the bulk stream, else control. None: not connected."""
        c = self.controllers.get(device_id)
        if c is not None and c.connected:
            return c.bulk or c.ch
        for s in list(self.target.sessions.values()):
            if s.device_id == device_id:
                return s.bulk or s.ch
        return None

    def bulk_used(self, device_id: bytes):
        """Files are on their way: not the moment to move to another route."""
        c = self.controllers.get(device_id)
        if c is not None:
            c._bulk_at = time.monotonic()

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
        if data[0] == L_DIAL:
            self._call_back(device_id, unpack_json(data))
            return
        if data[0] == L_DRAG:
            if self.drag is not None:
                self.drag.on_message(device_id, data)
            return
        if self.clip:
            self.clip.on_message(device_id, data, lambda d: self.send_to(device_id, d) or reply(d))
