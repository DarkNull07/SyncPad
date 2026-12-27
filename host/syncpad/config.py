"""Paired devices and settings, stored per Windows user with DPAPI-protected keys."""
import ctypes
import json
import os
import secrets
import shutil
import socket
import threading
import time
from ctypes import wintypes
from pathlib import Path
from urllib.parse import quote

from . import rights, wire
from .system import patient

PAIR_TTL = 600
LINK_PERMS = {"control": False, "clipboard": True, "files": "ask", "internet": False}
LINK_HOTKEYS = {"switch": "scrolllock", "next": "ctrl+alt+right", "prev": "ctrl+alt+left",
                "panic": "ctrl+alt+esc"}


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi(data: bytes, protect: bool) -> bytes:
    crypt = ctypes.windll.crypt32
    buf = ctypes.create_string_buffer(data, len(data))
    src = _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out = _Blob()
    fn = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    if not fn(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(out)):
        raise OSError("DPAPI failed")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


def default_dir() -> Path:
    return Path(os.environ.get("APPDATA", Path.home())) / "SyncPad"


class Config:
    def __init__(self, folder: Path | None = None):
        self.folder = Path(folder) if folder else default_dir()
        self.path = self.folder / "config.json"
        self.lock = threading.RLock()
        self._backed = -1e9          # when the last good settings were put aside
        self.host_id = secrets.token_bytes(8)
        self.devices = {}   # id -> {"key": bytes, "name": str, "seen": float}
        self.settings = {"usb": True, "clipsync": False, "save_dir": "", "remote": True,
                         "link_enabled": False, "link_layout": {}, "link_hotkeys": dict(LINK_HOTKEYS),
                         "link_mode": "edge", "link_wait_ms": 40,
                         "link_clip": True, "link_files": True, "link_monitors": {}}
        self._remote_key = None
        self._link_key = None        # X25519 identity for laptop pairing; its fingerprint is shown and discovered
        self.remote_id = ""          # set once reachable from other networks; goes into the pairing code
        self._load()
        self.new_pairing()

    def _load(self):
        raw = self._read()
        if raw is None:
            self.save()
            return
        self.host_id = bytes.fromhex(raw["host_id"])
        self.settings.update(raw.get("settings", {}))
        for d, v in raw.get("devices", {}).items():
            try:
                key = _dpapi(bytes.fromhex(v["key"]), False)
            except (OSError, ValueError):
                continue   # config copied from another Windows account
            rec = {"key": key, "name": v["name"], "seen": v["seen"], "remote": v.get("remote", "")}
            if "can" in v and v.get("kind") != "host":
                rec["can"] = rights.clean(v["can"] if v["can"] is not None else {})
            if v.get("uid"):
                rec["uid"] = str(v["uid"])
            if v.get("ip"):
                rec["ip"] = str(v["ip"])
            if v.get("kind") == "host":
                perms = {**LINK_PERMS, **v.get("perms", {})}
                perms["files"] = {"yes": True, "no": False}.get(perms["files"], perms["files"])     # 0.8.0 saved the words
                rec.update(kind="host", perms=perms,
                           fp=v.get("fp", ""), port=int(v.get("port", wire.TCP_PORT)))
                rec["addrs"], rec["cable"] = _split_addrs(v.get("addrs", []), v.get("cable", []))
            self.devices[bytes.fromhex(d)] = rec
        try:
            self._remote_key = _dpapi(bytes.fromhex(raw["remote_key"]), False) if raw.get("remote_key") else None
        except (OSError, ValueError):
            self._remote_key = None
        try:
            self._link_key = _dpapi(bytes.fromhex(raw["link_key"]), False) if raw.get("link_key") else None
        except (OSError, ValueError):
            self._link_key = None

    def _read(self):
        """The settings, or the last good ones if the file was damaged (the power went, a disk error), or None."""
        for p in (self.path, self.path.with_suffix(".bak")):
            try:
                raw = json.loads(patient(p.read_text, "utf-8"))
                if isinstance(raw, dict) and len(bytes.fromhex(raw["host_id"])) == 8 and isinstance(raw.get("devices", {}), dict) and isinstance(raw.get("settings", {}), dict):
                    return raw
            except (OSError, ValueError, KeyError, TypeError):
                pass
        return None

    @staticmethod
    def _record(v):
        out = {"key": _dpapi(v["key"], True).hex(), "name": v["name"], "seen": v["seen"], "remote": v.get("remote", "")}
        if v.get("uid"):
            out["uid"] = v["uid"]
        if v.get("ip"):
            out["ip"] = v["ip"]
        if v.get("can") is not None:
            out["can"] = dict(v["can"])
        if v.get("kind") == "host":
            out.update(kind="host", perms=v.get("base") or v.get("perms", dict(LINK_PERMS)), fp=v.get("fp", ""),
                       addrs=v.get("addrs", []), cable=v.get("cable", []), port=v.get("port", wire.TCP_PORT))
        return out

    def _aside(self):
        """Keeps the settings as they are on the disk now. Also after a device was forgotten or a right taken away: the copy must not bring that back."""
        if self._sound(self.path):
            self._backed = time.monotonic()
            try:
                shutil.copyfile(self.path, self.path.with_suffix(".bak"))
            except OSError:
                pass

    @staticmethod
    def _sound(path) -> bool:
        try:
            return bool(json.loads(path.read_text("utf-8")).get("host_id"))
        except (OSError, ValueError, AttributeError):
            return False

    def save(self):
        with self.lock:
            data = {"host_id": self.host_id.hex(), "settings": self.settings, "devices": {
                d.hex(): self._record(v) for d, v in self.devices.items()}}
            if self._remote_key:
                data["remote_key"] = _dpapi(self._remote_key, True).hex()
            if self._link_key:
                data["link_key"] = _dpapi(self._link_key, True).hex()
            self.folder.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(json.dumps(data, indent=1))
                f.flush()
                os.fsync(f.fileno())                    # else a power cut can leave an empty file under the right name
            if time.monotonic() - self._backed > 60:
                self._aside()
            patient(tmp.replace, self.path, seconds=2.0)

    # ---- pairing
    def new_pairing(self):
        with self.lock:
            self.pair_id, self.pair_key = secrets.token_bytes(8), secrets.token_bytes(32)
            self.pair_until = time.time() + PAIR_TTL

    def pair_link(self, port=wire.TCP_PORT) -> str:
        with self.lock:
            if time.time() > self.pair_until - 30:
                self.new_pairing()
            return (f"syncpad://pair?v=1&h={self.host_id.hex()}&d={self.pair_id.hex()}"
                    f"&k={self.pair_key.hex()}&n={quote(socket.gethostname())}&p={port}"
                    f"&a={','.join(local_ips())}" + (f"&r={self.remote_id}" if self.remote_id and self.settings.get("remote", True) else ""))

    # ---- laptops (Link)
    def link_secret(self) -> bytes:
        """This laptop's long-lived X25519 private key, kept with DPAPI."""
        with self.lock:
            if not self._link_key:
                self._link_key = secrets.token_bytes(32)
                self.save()
            return self._link_key

    def link_fingerprint(self) -> str:
        from .linkpair import fingerprint, public_of
        return fingerprint(public_of(self.link_secret()))

    def hosts(self):
        """Paired laptops: {id: record}, copies."""
        with self.lock:
            return {d: dict(v, perms=dict(v["perms"])) for d, v in self.devices.items() if v.get("kind") == "host"}

    def is_host(self, device_id: bytes) -> bool:
        with self.lock:
            return self.devices.get(device_id, {}).get("kind") == "host"

    def add_host(self, device_id: bytes, key: bytes, name: str, fp: str, addrs=(), port=wire.TCP_PORT, remote=""):
        with self.lock:
            old = self.devices.get(device_id, {})
            perms = dict(old.get("base") or old.get("perms", LINK_PERMS)) if old.get("kind") == "host" else dict(LINK_PERMS)
            addrs, cable = _split_addrs(addrs, old.get("cable", []))
            self.devices[device_id] = {"key": key, "name": str(name)[:60], "seen": time.time(), "remote": remote or old.get("remote", ""),
                                       "kind": "host", "perms": perms, "fp": fp, "addrs": addrs, "cable": cable, "port": int(port)}
            self.settings["link_enabled"] = True        # Link stays off until the first pairing
            self.save()

    def host_perms(self, device_id: bytes) -> dict:
        with self.lock:
            d = self.devices.get(device_id)
            return dict(d["perms"]) if d and d.get("kind") == "host" else {}

    def set_host_perms(self, device_id: bytes, **perms):
        with self.lock:
            d = self.devices.get(device_id)
            if not d or d.get("kind") != "host":
                return False
            for k, v in perms.items():
                if k in LINK_PERMS:
                    d["perms"][k] = v
                    if v is False and "base" in d:          # temporary permissions (hub.Leases): a no outlasts them
                        d["base"][k] = v
            self.save()
            return True

    def host_seen(self, device_id: bytes, addr=None, cable=False):
        """cable: addr is that laptop's end of a direct cable (169.254.x.x always is)."""
        with self.lock:
            d = self.devices.get(device_id)
            if d and d.get("kind") == "host":
                d["seen"] = time.time()
                if addr and (cable or addr.startswith("169.254.")):
                    known = d.setdefault("cable", [])
                    if addr not in known:
                        d["cable"] = [addr] + known[:2]
                        self.save()
                elif addr and addr != "127.0.0.2" and addr not in d["addrs"]:      # that one is the internet bridge
                    d["addrs"] = [addr] + d["addrs"][:5]

    def key_for(self, device_id: bytes):
        with self.lock:
            if device_id in self.devices:
                return self.devices[device_id]["key"]
            if device_id == self.pair_id and time.time() < self.pair_until:
                return self.pair_key
            return None

    def confirm(self, device_id: bytes, key: bytes, name: str, uid: str = "") -> bool:
        """Called once a device proved it has its key. True if newly paired.

        uid tells one phone from another of the same model and outlives a reinstall: a phone that
        pairs again replaces its old entry instead of standing in the list twice."""
        with self.lock:
            new = device_id not in self.devices
            was, n = dict(self.devices.get(device_id, {})), len(self.devices)
            if new:
                # Only the live pairing offer may create a device: the offer can
                # have been used or replaced while this handshake was running.
                if device_id != self.pair_id:
                    raise wire.WireError("pairing offer no longer valid")
                self.devices[device_id] = {"key": key, "name": name, "seen": time.time(), "can": dict(rights.NEW)}
                self.new_pairing()
            else:
                self.devices[device_id].update(name=name, seen=time.time())
            uid = uid if len(uid) == 32 and all(c in "0123456789abcdef" for c in uid) else ""
            if uid:
                self.devices[device_id]["uid"] = uid
                for d in [d for d, v in self.devices.items() if d != device_id and v.get("uid") == uid and v.get("kind") != "host"]:
                    # A phone says itself who it is. So a no goes on for it, but it never takes over a yes.
                    old = self.devices.pop(d).get("can") or {}
                    if new:
                        self.devices[device_id]["can"].update({k: "no" for k, v in old.items() if v == "no"})
            d = self.devices[device_id]             # every file has a connection: not all of them are worth writing
            if new or len(self.devices) != n or (was.get("name"), was.get("uid")) != (name, d.get("uid")) or d["seen"] - was.get("seen", 0) > 60:
                self.save()
            return new

    def set_can(self, device_id: bytes, key: str, level: str) -> bool:
        """What a phone may do here; see rights.py."""
        with self.lock:
            d = self.devices.get(device_id)
            if d is None or d.get("kind") == "host":
                return False
            d["can"] = {**(d.get("can") or rights.OLD), key: level}
            self.save()
            self._aside()
            return True

    def resting(self, device_id: bytes, ip: str):
        """Where a phone that stays connected while SyncPad is closed there was last seen on this network; "" for one that does not."""
        with self.lock:
            d = self.devices.get(device_id)
            if d is not None and d.get("ip", "") != ip:
                d["ip"] = ip
                self.save()

    # ---- reaching this laptop from other networks
    def remote_secret(self) -> bytes:
        """This laptop's iroh identity. Kept, so paired phones can always find it."""
        with self.lock:
            if not self._remote_key:
                self._remote_key = secrets.token_bytes(32)
                self.save()
            return self._remote_key

    def set_remote(self, device_id: bytes, endpoint: str):
        """A phone tells us its iroh id over its encrypted, paired connection."""
        endpoint = str(endpoint).strip().lower()
        if len(endpoint) != 64 or any(c not in "0123456789abcdef" for c in endpoint):
            return
        with self.lock:
            d = self.devices.get(device_id)
            if d is not None and d.get("remote") != endpoint:
                d["remote"] = endpoint
                self.save()

    def remote_allowed(self, endpoint: str) -> bool:
        with self.lock:
            return bool(self.settings.get("remote", True)) and any(
                v.get("remote") == endpoint and (v.get("kind") != "host" or v["perms"].get("internet"))
                for v in self.devices.values())

    def forget(self, device_id: bytes):
        with self.lock:
            self.devices.pop(device_id, None)
            self.save()
            self._aside()


def _split_addrs(addrs, cable=()):
    """(addresses on ordinary networks, addresses at the end of a direct cable)."""
    addrs = [str(a) for a in addrs]
    far = [a for a in addrs if a.startswith("169.254.")]
    return [a for a in addrs if a not in far][:6], list(dict.fromkeys([*far, *map(str, cable)]))[:3]


_ips = (0.0, [])


def local_ips():
    """See _local_ips(). The window asks several times a second, so an answer holds for a moment."""
    global _ips
    at, ips = _ips
    if time.monotonic() - at > 1.5 or not ips:
        ips = _local_ips()
        _ips = time.monotonic(), ips
    return list(ips)


def _local_ips():
    """For the phone's pairing link. Laptops also use a direct cable's 169.254 addresses: netif.real_ips()."""
    ips = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))   # picks a route, sends nothing
        ips.append(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.append(info[4][0])
    except OSError:
        pass
    seen = []
    for ip in ips:
        if ip not in seen and not ip.startswith(("127.", "169.254.")):
            seen.append(ip)
    return seen[:6]
