"""Pairing two laptops for Link, and finding them on the network. See docs/PROTOCOL.md, Link pairing.

Both laptops show the same 6-digit code, made from an X25519 exchange; the person confirms on the
laptop that will be controlled (B). On different networks B shows a 10-character code that is typed on
A instead (2 minutes, one use, 5 tries); remote.py also turns it into the place where the two meet.
The code is used through CPace (a balanced PAKE on X25519), so someone watching or sitting in the
middle gets one guess per connection and nothing to test offline.
"""
import hashlib
import hmac
import json
import secrets
import select
import socket
import struct
import threading
import time

from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from . import netif, wire

MAGIC = b"SPDP"
HEAD = struct.Struct(">4sBB8s15s")       # magic, version, mode, A's host id, zero: 29 bytes, like a session head
VERSION = 2                               # 2: A commits to its keys first, so nobody in the middle can pick matching codes
MODE_SAS, MODE_CODE = 0, 1
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # 32 symbols, no I O 0 1
CODE_LEN, CODE_TTL, CODE_TRIES = 10, 120, 5
BRIDGE = "127.0.0.2"                      # remote.FROM: this connection came through the internet
CONFIRM_WAIT = 90


class PairError(Exception):
    pass


def public_of(secret: bytes) -> bytes:
    return X25519PrivateKey.from_private_bytes(secret).public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)


def fingerprint(pub: bytes) -> str:
    return hashlib.sha256(b"syncpad-link1 fp" + pub).hexdigest()[:16]


def format_fp(fp: str) -> str:
    return " ".join(fp[i:i + 4] for i in range(0, len(fp), 4)).upper()


def norm_code(code: str) -> str:
    return "".join(c for c in str(code).upper() if c in CODE_ALPHABET)


def _my_info(config, port) -> dict:
    """What each side says about itself, inside the authenticated exchange."""
    info = {"name": socket.gethostname(), "h": config.host_id.hex(), "p": port}
    if config.remote_id and config.settings.get("remote", True):
        info["r"] = config.remote_id
    return info


def _keep(config, peer_id, psk, name, peer_static, addrs, info, mine, code):
    """Stores the other laptop. Two that paired by code may be anywhere, so they may link through the internet."""
    remote = str(info.get("r", "")).strip().lower()
    if len(remote) != 64 or any(c not in "0123456789abcdef" for c in remote):
        remote = ""
    config.add_host(peer_id, psk, name, fingerprint(peer_static), addrs, int(info.get("p", wire.TCP_PORT)), remote=remote)
    if code and remote and mine.get("r"):
        config.set_host_perms(peer_id, internet=True)


def _mac(key, label, t):
    return hmac.new(key, wire.LINK_LABEL + label + t, hashlib.sha256).digest()


def _part(eph, static, info) -> bytes:
    body = json.dumps(info).encode()
    if len(body) > 2048:
        raise PairError("bad message")
    return eph + static + struct.pack(">H", len(body)) + body


def _commit(part: bytes) -> bytes:
    return hashlib.sha256(wire.LINK_LABEL + b"commit" + part).digest()


def _recv_part(sock):
    raw = wire.recv_exact(sock, 66)
    n = struct.unpack(">H", raw[64:])[0]
    if n > 2048:
        raise PairError("bad message")
    body = wire.recv_exact(sock, n)
    info = json.loads(body)
    if not isinstance(info, dict):
        raise PairError("bad message")
    return raw[:32], raw[32:64], info, raw + body


# ---- CPace on X25519 (draft-irtf-cfrg-cpace, X25519 instance), for the typed code.
# Why CPace and not a package: no SPAKE2 on PyPI that is both maintained against RFC 9382 and
# small enough to bundle, while CPace needs only a hash-to-curve map plus X25519, which the
# cryptography package already gives us constant-time (scalar clamping clears the cofactor). The map
# below (Elligator2, RFC 9380 section 6.7.1) runs on public-looking data derived from the code;
# Python big-int timing is not constant, which leaks at most to a process timing this one locally.
_P = 2 ** 255 - 19
_A = 486662


def _is_square(v: int) -> bool:
    return v == 0 or pow(v, (_P - 1) // 2, _P) == 1


def elligator2(r: int) -> int:
    """Curve25519 u-coordinate for field element r (RFC 9380 map_to_curve_elligator2, Z = 2)."""
    r %= _P
    d = (1 + 2 * r * r) % _P
    x1 = (-_A * pow(d, _P - 2, _P)) % _P if d else (-_A) % _P
    gx1 = (x1 * x1 * x1 + _A * x1 * x1 + x1) % _P
    return x1 if _is_square(gx1) else (-x1 - _A) % _P


def _lv(b: bytes) -> bytes:
    """prepend_len from the CPace draft (LEB128 length, then the bytes)."""
    n, out = len(b), b""
    while True:
        byte, n = n & 0x7F, n >> 7
        out += bytes([byte | (0x80 if n else 0)])
        if not n:
            return out + b


def cpace_generator(code: str, sid: bytes, ci: bytes = b"syncpad-link1") -> bytes:
    """The password-derived generator, as an X25519 public value (32 bytes little-endian)."""
    dsi = b"CPace255"
    prs = norm_code(code).encode()
    pad = bytes(max(0, 128 - len(_lv(dsi)) - len(_lv(prs)) - 1))
    h = hashlib.sha512(_lv(dsi) + _lv(prs) + _lv(pad) + _lv(ci) + _lv(sid)).digest()
    r = int.from_bytes(h[:32], "little") & ((1 << 255) - 1)
    return elligator2(r).to_bytes(32, "little")


class CPace:
    """One side of CPace: share() goes to the peer, finish(peer share) gives the shared secret."""

    def __init__(self, code: str, sid: bytes):
        self._y = X25519PrivateKey.generate()
        g = X25519PublicKey.from_public_bytes(cpace_generator(code, sid))
        self.share = self._y.exchange(g)              # y * G, clamped scalar

    def finish(self, peer_share: bytes) -> bytes:
        if len(peer_share) != 32 or peer_share == self.share:
            raise PairError("bad key")
        try:
            k = self._y.exchange(X25519PublicKey.from_public_bytes(peer_share))
        except ValueError as e:                      # small-order point: all-zero result
            raise PairError("bad key") from e
        if k == bytes(32):
            raise PairError("bad key")
        return k


class _CodeSecrets:
    """Mode 1 keys: from CPace's secret, the X25519 exchange and the whole transcript."""

    def __init__(self, shared, transcript, k, share_a, share_b):
        self.t = hashlib.sha256(transcript + share_a + share_b).digest()
        isk = wire.hkdf(k + shared, self.t, wire.LINK_LABEL + b"cpace isk")
        self.psk = wire.hkdf(isk, self.t, wire.LINK_LABEL + b"psk")
        self.proof = wire.hkdf(isk, self.t, wire.LINK_LABEL + b"proof")


class _Secrets:
    def __init__(self, shared, transcript, code=""):
        ikm = shared + norm_code(code).encode()
        self.t = transcript
        self.sas = "%06d" % (int.from_bytes(wire.hkdf(shared, transcript, wire.LINK_LABEL + b"sas", 4), "big") % 1_000_000)
        self.psk = wire.hkdf(ikm, transcript, wire.LINK_LABEL + b"psk")
        self.proof = wire.hkdf(ikm, transcript, wire.LINK_LABEL + b"proof")


def _exchange(sock, head, mine_eph, my_static_pub, my_info, initiator):
    eph_pub = mine_eph.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    mine = _part(eph_pub, my_static_pub, my_info)
    if initiator:
        sock.sendall(_commit(mine))
        peer_eph, peer_static, peer_info, b = _recv_part(sock)
        sock.sendall(mine)
        a = mine
    else:
        commit = wire.recv_exact(sock, 32)
        sock.sendall(mine)
        peer_eph, peer_static, peer_info, a = _recv_part(sock)
        if not hmac.compare_digest(commit, _commit(a)):
            raise PairError("bad key")
        b = mine
    shared = mine_eph.exchange(X25519PublicKey.from_public_bytes(peer_eph))
    if shared == bytes(32):
        raise PairError("bad key")
    t = hashlib.sha256(head + a + b).digest()
    return shared, t, peer_static, peer_info


class PairRequest:
    """One laptop asking to pair, waiting on this laptop's person. The UI shows name, sas, fp."""

    def __init__(self, rid, name, sas, fp, addr):
        self.id, self.name, self.sas, self.fp, self.addr = rid, name, sas, fp, addr
        self.answer = None
        self.done = threading.Event()


class Pairing:
    """B's side. Server hands it connections that start with MAGIC."""

    def __init__(self, config, on_request=lambda req: None, on_paired=lambda device_id, name, request_id: None,
                 port=wire.TCP_PORT):
        self.config, self.on_request, self.on_paired, self.port = config, on_request, on_paired, port
        self.on_cancel = lambda req: None
        self.on_code_dead = lambda: None        # too many wrong tries: a new code is needed
        self.on_code_lost = lambda: None        # it was right, but the connection broke before both had paired
        self._lock = threading.Lock()
        self.requests = {}
        self._code = None            # (code, until, tries left)

    # ---- the fallback code, shown on B
    def new_code(self) -> str:
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LEN))
        with self._lock:
            self._code = [code, time.time() + CODE_TTL, CODE_TRIES]
        return code[:CODE_LEN // 2] + "-" + code[CODE_LEN // 2:]

    def cancel_code(self):
        with self._lock:
            self._code = None

    def code_left(self) -> float:
        with self._lock:
            return max(0.0, self._code[1] - time.time()) if self._code else 0.0

    def confirm(self, request_id: str, accept: bool) -> bool:
        """The person on B accepted or refused. False if that request is gone."""
        req = self.requests.get(request_id)
        if req is None:
            return False
        req.answer = bool(accept)
        req.done.set()
        return True

    def serve(self, sock, head, addr):
        """Runs on the server's connection thread."""
        spent = False                                   # the code was used, but nobody is paired yet
        try:
            sock.settimeout(10)
            _, ver, mode, peer_id, _ = HEAD.unpack(head)
            if ver != VERSION or mode not in (MODE_SAS, MODE_CODE):
                return
            if mode == MODE_CODE and not self.code_left():
                sock.sendall(b"\x00")
                return
            sock.sendall(b"\x01")
            secret = self.config.link_secret()
            info = _my_info(self.config, self.port)
            shared, t, peer_static, peer_info = _exchange(
                sock, head, X25519PrivateKey.generate(), public_of(secret), info, initiator=False)
            name = str(peer_info.get("name", "Laptop"))[:60]
            if bytes.fromhex(str(peer_info.get("h", ""))) != peer_id:
                return
            if mode == MODE_SAS:
                k = _Secrets(shared, t)
                req = PairRequest(secrets.token_hex(4), name, k.sas, fingerprint(peer_static), addr[0])
                with self._lock:
                    if any(not r.done.is_set() for r in self.requests.values()):
                        sock.sendall(b"\x00")       # one at a time
                        return
                    self.requests[req.id] = req
                try:
                    self.on_request(req)
                    sock.settimeout(1)
                    end = time.time() + CONFIRM_WAIT
                    while not req.done.wait(0.25):
                        if time.time() > end:
                            break
                        try:                         # A gave up?
                            if sock.recv(1, socket.MSG_PEEK) == b"":
                                break
                        except socket.timeout:
                            pass
                    if not req.answer:
                        self.on_cancel(req)
                        sock.sendall(b"\x00")
                        return
                finally:
                    self.requests.pop(req.id, None)
                    req.done.set()
                sock.settimeout(10)
            else:
                with self._lock:
                    if not self._code or time.time() > self._code[1]:
                        return
                    code = self._code[0]
                share_a = wire.recv_exact(sock, 32)
                cp = CPace(code, t)
                sock.sendall(cp.share)
                k = _CodeSecrets(shared, t, cp.finish(share_a), share_a, cp.share)
                t = k.t
                proof = wire.recv_exact(sock, 32)
                right, dead = hmac.compare_digest(proof, _mac(k.proof, b"A code", t)), False
                with self._lock:
                    if not self._code or self._code[0] != code:
                        right = False                   # used, cancelled or replaced meanwhile
                    elif right:
                        self._code, spent = None, True  # works once
                    else:
                        self._code[2] -= 1
                        if self._code[2] <= 0:
                            self._code, dead = None, True
                if not right:
                    sock.sendall(b"\x00")
                    if dead:
                        self.on_code_dead()
                    return
            sock.sendall(b"\x01" + _mac(k.psk, b"B ok", t))
            if not hmac.compare_digest(wire.recv_exact(sock, 32), _mac(k.psk, b"A ok", t)):
                return
            _keep(self.config, peer_id, k.psk, name, peer_static, [] if addr[0] == BRIDGE else [addr[0]], peer_info, info,
                  mode == MODE_CODE)
            spent = False
            self.on_paired(peer_id, name, req.id if mode == MODE_SAS else "code")
        except (OSError, ValueError, KeyError, TypeError, PairError, wire.WireError, struct.error):
            pass
        finally:
            if spent:
                self.on_code_lost()


def pair_with(config, host, port=wire.TCP_PORT, code=None, on_sas=lambda sas, fp: None, my_port=wire.TCP_PORT,
              timeout=CONFIRM_WAIT + 5, cancel=None, bridged=False, source=None):
    """A's side: pairs with the laptop at host:port. Blocks until B's person answers.

    Without code, on_sas(sas, fingerprint) is called as soon as the 6-digit code is known, to show
    it while B's person compares. Returns (device_id, name). Raises PairError.
    cancel: an Event; setting it ends the attempt.
    bridged: host is this laptop's own end of an internet connection, not that laptop's address.
    source: our address to call from (default: the right one for a cable, else Windows decides).
    """
    code = norm_code(code) if code else ""
    if code and len(code) != CODE_LEN:
        raise PairError(f"The code has {CODE_LEN} letters and digits")
    mode = MODE_CODE if code else MODE_SAS
    if source is None and netif.is_link_local(host):       # several networks may use 169.254 addresses
        source = next((x for x in (a.source(host) for a in netif.adapters() if a.direct) if x), None)
    head = HEAD.pack(MAGIC, VERSION, mode, config.host_id, bytes(15))
    try:
        sock = netif.dial(host, port, 5, source)
    except OSError as e:
        raise PairError("Can't reach that laptop") from e
    try:
        sock.settimeout(10)
        sock.sendall(head)
        try:
            go = wire.recv_exact(sock, 1)
        except (OSError, wire.WireError) as e:
            raise PairError("Update SyncPad on both laptops, then pair again") from e
        if go != b"\x01":
            raise PairError("That laptop is not taking pairing codes now" if code else "That laptop refused")
        secret = config.link_secret()
        info = _my_info(config, my_port)
        shared, t, peer_static, peer_info = _exchange(
            sock, head, X25519PrivateKey.generate(), public_of(secret), info, initiator=True)
        fp = fingerprint(peer_static)
        if code:
            cp = CPace(code, t)
            sock.sendall(cp.share)
            share_b = wire.recv_exact(sock, 32)
            k = _CodeSecrets(shared, t, cp.finish(share_b), cp.share, share_b)
            t = k.t
            sock.sendall(_mac(k.proof, b"A code", t))
        else:
            k = _Secrets(shared, t)
            on_sas(k.sas, fp)
        end = time.time() + (min(timeout, 10) if code else timeout)      # nobody has to press anything for a code
        sock.settimeout(0.25)
        while True:
            if cancel is not None and cancel.is_set():
                raise PairError("Cancelled")
            if time.time() > end:
                raise PairError("No answer on the other laptop")
            try:
                ok = sock.recv(1)
                break
            except socket.timeout:
                continue
        if ok != b"\x01":
            raise PairError("Wrong code" if code else "Refused on the other laptop")
        sock.settimeout(10)
        if not hmac.compare_digest(wire.recv_exact(sock, 32), _mac(k.psk, b"B ok", t)):
            raise PairError("Pairing failed")
        sock.sendall(_mac(k.psk, b"A ok", t))
        peer_id = bytes.fromhex(str(peer_info.get("h", "")))
        if len(peer_id) != 8:
            raise PairError("Pairing failed")
        name = str(peer_info.get("name", "Laptop"))[:60]
        _keep(config, peer_id, k.psk, name, peer_static, [] if bridged else [host], peer_info, info, bool(code))
        try:                                # B hangs up once it has stored us; closing earlier could lose our last message
            sock.settimeout(5)
            sock.recv(1)
        except OSError:
            pass
        return peer_id, name
    except (OSError, ValueError, wire.WireError, struct.error) as e:
        raise PairError("Pairing failed") from e
    finally:
        sock.close()


# ---- discovery
def discovery_reply(config, port, link=True) -> bytes:
    """The SPD! body. Phones read h and p; laptops also caps, fp and name."""
    body = {"h": config.host_id.hex(), "p": port}
    if link:
        body.update(caps=["link"], fp=config.link_fingerprint(), name=socket.gethostname()[:60])
    return b"SPD!" + json.dumps(body).encode()


def _ask_everywhere(targets, adapters):
    """[(socket, [addresses to call], its adapter or None)]: one socket per address of ours, so the call goes
    out of every network and not only the one Windows likes best."""
    from . import netif
    out = []

    def add(ip, where, adapter):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            s.bind((ip, 0))
            s.setblocking(False)
            out.append((s, where, adapter))
        except OSError:                         # the address went away meanwhile
            s.close()
    if targets is not None:
        add("", targets, None)
        return out
    for a in netif.adapters() if adapters is None else adapters:
        if a.up and a.real:
            for ip, prefix in a.ipv4:
                add(ip, netif.broadcasts(ip, prefix), a)
    add("", ("255.255.255.255",), None)         # an overlay network Windows routes to
    return out


def discover(timeout=1.0, port=wire.DISCOVERY_PORT, targets=None, skip=None, adapters=None, want=None):
    """Laptops answering on this laptop's networks: [{h, name, fp, addr, port, cable, addrs}], each once.
    addr is its best address, a direct cable's first; addrs all of them as (address, cable, our address).
    targets: only these addresses. want: that laptop's id; stops soon after it answered."""
    socks = _ask_everywhere(targets, adapters)
    found, seen, first = {}, set(), None
    by_sock = {s: a for s, _, a in socks}

    def call():
        for s, where, _ in socks:
            for t in where:
                try:
                    s.sendto(b"SPD?", (t, port))
                except OSError:
                    pass
    try:
        call()
        start = time.monotonic()
        end, again = start + timeout, start + timeout / 2 if timeout >= 0.5 else None
        while True:
            now = time.monotonic()
            if again is not None and now >= again:          # Wi-Fi loses broadcasts easily
                call()
                again = None
            if now >= end or not socks or (first is not None and (found[want]["cable"] or now - first > 0.15)):
                break
            for s in select.select(list(by_sock), [], [], min(end - now, 0.05))[0]:
                try:
                    data, addr = s.recvfrom(2048)
                except OSError:
                    continue
                if not data.startswith(b"SPD!"):
                    continue
                try:
                    m = json.loads(data[4:])
                    if "link" not in m.get("caps", []) or m["h"] == skip:
                        continue
                    a = by_sock[s]
                    one = {"h": m["h"], "name": str(m.get("name", ""))[:60], "fp": str(m.get("fp", "")),
                           "addr": addr[0], "port": int(m.get("p", wire.TCP_PORT)), "cable": bool(a and a.direct), "addrs": []}
                    if len(bytes.fromhex(m["h"])) != 8 or not 0 < one["port"] < 65536:
                        continue
                except (ValueError, TypeError, KeyError, AttributeError):       # anyone may answer anything
                    continue
                h = m["h"]
                if (h, addr[0]) in seen and not (one["cable"] and not found[h]["cable"]):
                    continue
                seen.add((h, addr[0]))
                old = found.get(h)
                hit = (addr[0], one["cable"], s.getsockname()[0] if a else None)
                hits = [x for x in (old["addrs"] if old else []) if x[0] != addr[0]] + [hit]
                best = one if old is None or (one["cable"] and not old["cable"]) else old
                best["addrs"] = sorted(hits, key=lambda x: not x[1])
                found[h] = best
                if h == want and first is None:
                    first = time.monotonic()
    finally:
        for s in by_sock:
            s.close()
    return list(found.values())
