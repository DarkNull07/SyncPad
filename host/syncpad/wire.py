"""Framing and encryption. See docs/PROTOCOL.md."""
import hashlib
import hmac
import socket
import struct
import threading

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAGIC = b"SPD1"
TCP_PORT = 47800
UDP_PORT = 47800
DISCOVERY_PORT = 47801
KIND_CONTROL, KIND_SCREEN, KIND_FILE, KIND_LINK = 1, 2, 3, 4
KIND_LINK_BULK = 5                            # a link session's second stream: clipboard data and files
KIND_MIRROR = 6                               # the phone's screen on the laptop: see mirror.py
KIND_LINK_BACK = 7                            # a laptop calling back because it was asked to (L_DIAL)
MAX_FRAME = 4 * 1024 * 1024
TAG = 16

M_STATE, M_BUTTON, M_UPING, M_FRAME, M_ACK, M_DATA = 0x01, 0x02, 0x09, 0x10, 0x12, 0x20
M_TOUCH, M_SCROLL = 0x13, 0x14                # laptop to phone, on KIND_MIRROR
M_SOUND = 0x15                                # phone to laptop, on KIND_MIRROR
MIRROR_SOUND = struct.Struct(">BBIBI")        # type, flags, number, codec, ms; then the data

STATE = struct.Struct(">BIiiii")
UDP_HEAD = struct.Struct(">IQ")
MIRROR_TOUCH = struct.Struct(">BBHHI")        # type, action (0 down 1 move 2 up 3 cancel), x, y of 65535, ms
MIRROR_SCROLL = struct.Struct(">BHHhh")       # type, x, y of 65535, dx, dy (120 a notch, up is positive)

# ---- laptop to laptop ("Link"). See docs/PROTOCOL.md, section Link.
LINK_VERSION = 1
(L_HELLO, L_LAYOUT, L_ENTER, L_LEAVE, L_EDGE, L_KEY, L_BTN, L_STATE,
 L_CLIP, L_CLIP_GET, L_RELEASE_ALL, L_PING, L_DRAG, L_DIAL, L_MOVE) = range(0x40, 0x4F)
M_LSTATE, M_LABS = 0x30, 0x31                 # UDP, controller to target
LSTATE = struct.Struct(">BIqqqqI")            # type, epoch, dx, dy (1/256 px), wheel, hwheel (1/120 notch), buttons
LABS = struct.Struct(">BIiiI")                # type, epoch, x, y (target virtual desktop px), buttons
L_ENTER_S = struct.Struct(">BIBiiH")          # type, epoch, edge, x, y, modifiers held
L_LEAVE_S = struct.Struct(">BIB")             # type, epoch, reason
L_EDGE_S = struct.Struct(">BIBHB")            # type, epoch, side, position 0..65535, monitor
L_KEY_S = struct.Struct(">BIIHB")             # type, epoch, seq, scancode (0x100 E0, 0x200 E1), down
L_BTN_S = struct.Struct(">BIIBB")             # type, epoch, seq, button, down
L_STATE_S = struct.Struct(">BIH")             # type, epoch, flags
L_PING_S = struct.Struct(">BBQQ")             # type, reply, sender ns, responder ns
EDGE_LEFT, EDGE_RIGHT, EDGE_TOP, EDGE_BOTTOM = 0, 1, 2, 3
ST_LOCKED, ST_SECURE, ST_ELEVATED, ST_INJECT_FAILED, ST_BLOCKED, ST_DENIED = 1, 2, 4, 8, 16, 32
LEAVE_USER, LEAVE_EDGE, LEAVE_PANIC, LEAVE_LOCKED, LEAVE_LOST, LEAVE_DENIED = 0, 1, 2, 3, 4, 5
SC_E0, SC_E1 = 0x100, 0x200
LINK_LABEL = b"syncpad-link1 "                # never equal to the phone labels, so keys never cross


class WireError(Exception):
    pass


def hkdf(key: bytes, salt: bytes, info: bytes, length: int = 32) -> bytes:
    prk = hmac.new(salt, key, hashlib.sha256).digest()
    out, block, i = b"", b"", 1
    while len(out) < length:
        block = hmac.new(prk, block + info + bytes([i]), hashlib.sha256).digest()
        out += block
        i += 1
    return out[:length]


class Keys:
    def __init__(self, psk: bytes, client_nonce: bytes, host_nonce: bytes):
        salt = client_nonce + host_nonce
        self.c2s, self.s2c, self.udp_c2s, self.udp_s2c = (
            hkdf(psk, salt, b"syncpad1 " + label)
            for label in (b"c2s", b"s2c", b"udp c2s", b"udp s2c"))


class LinkKeys:
    """Like Keys, for KIND_LINK sessions: c2s is controller to target."""

    def __init__(self, psk: bytes, client_nonce: bytes, host_nonce: bytes, bulk: bool = False):
        salt = client_nonce + host_nonce
        pre = LINK_LABEL + (b"bulk " if bulk else b"")
        self.c2s, self.s2c, self.udp_c2s, self.udp_s2c = (
            hkdf(psk, salt, pre + label)
            for label in (b"c2s", b"s2c", b"udp c2s", b"udp s2c"))


def nonce(counter: int) -> bytes:
    return b"\0\0\0\0" + counter.to_bytes(8, "big")


def recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray(n)
    view, got = memoryview(buf), 0
    while got < n:
        r = sock.recv_into(view[got:], n - got)
        if r == 0:
            raise WireError("closed")
        got += r
    return bytes(buf)


class Channel:
    """An encrypted, framed TCP connection. send() is thread safe."""

    def __init__(self, sock: socket.socket, send_key: bytes, recv_key: bytes,
                 max_recv: int = MAX_FRAME):
        self.sock = sock
        self._tx, self._rx = AESGCM(send_key), AESGCM(recv_key)
        self._tx_n = self._rx_n = 0
        self._lock = threading.Lock()
        self.max_recv = max_recv

    def send(self, data: bytes) -> None:
        head = struct.pack(">I", len(data) + TAG)
        with self._lock:
            body = self._tx.encrypt(nonce(self._tx_n), data, head)
            self._tx_n += 1
            self.sock.sendall(head + body)

    def recv(self) -> bytes:
        head = recv_exact(self.sock, 4)
        n = struct.unpack(">I", head)[0]
        if n < TAG or n > self.max_recv + TAG:
            raise WireError("bad frame length")
        body = recv_exact(self.sock, n)
        try:
            data = self._rx.decrypt(nonce(self._rx_n), body, head)
        except InvalidTag:
            raise WireError("authentication failed") from None
        self._rx_n += 1
        return data

    def close(self) -> None:
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()


class UdpCrypto:
    def __init__(self, sid: int, send_key: bytes, recv_key: bytes):
        self.sid = sid
        self._tx, self._rx = AESGCM(send_key), AESGCM(recv_key)
        self._seq = 0
        self._seen = 0

    def seal(self, data: bytes) -> bytes:
        self._seq += 1
        head = UDP_HEAD.pack(self.sid, self._seq)
        return head + self._tx.encrypt(nonce(self._seq), data, head)

    def open(self, packet: bytes):
        """Returns the plaintext, or None for anything forged, replayed or stale."""
        if len(packet) < UDP_HEAD.size + TAG:
            return None
        head = packet[:UDP_HEAD.size]
        _, seq = UDP_HEAD.unpack(head)
        if seq <= self._seen:
            return None
        try:
            data = self._rx.decrypt(nonce(seq), packet[UDP_HEAD.size:], head)
        except InvalidTag:
            return None
        self._seen = seq
        return data


def diff32(new: int, old: int) -> int:
    """Signed difference of two wrapping 32-bit counters."""
    return ((new - old + 0x80000000) & 0xFFFFFFFF) - 0x80000000


class Totals:
    """Turns running totals into deltas, ignoring duplicate and stale messages."""

    def __init__(self):
        self.q = None
        self.v = (0, 0, 0, 0)

    def update(self, q: int, x: int, y: int, sx: int, sy: int):
        if self.q is not None and diff32(q, self.q) <= 0:
            return None
        self.q = q
        new = (x, y, sx, sy)
        d = tuple(diff32(a, b) for a, b in zip(new, self.v))
        self.v = new
        return d


class LTotals:
    """M_LSTATE totals to whole pixels, per epoch. 64-bit totals never wrap, and pixels
    come from floor(total / 256), so fractions are never lost and nothing drifts."""

    def __init__(self):
        self.epoch = None
        self.v = (0, 0, 0, 0)

    def reset(self, epoch: int):
        self.epoch, self.v = epoch, (0, 0, 0, 0)

    def update(self, epoch: int, dx: int, dy: int, w: int, h: int):
        """(px, py, wheel, hwheel) to apply, or None for another epoch or an older total."""
        if epoch != self.epoch:
            return None
        ox, oy, ow, oh = self.v
        self.v = (dx, dy, w, h)
        return (dx >> 8) - (ox >> 8), (dy >> 8) - (oy >> 8), w - ow, h - oh
