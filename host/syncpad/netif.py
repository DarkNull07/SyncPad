"""This laptop's network adapters: which are real, which are a cable straight to another laptop.

Two PCs get a network of their own from: a USB-C cable between two USB4 or Thunderbolt ports (Windows
adds a "USB4(TM) P2P Network Adapter"), an Ethernet cable (built-in ports or USB-to-Ethernet adapters),
and USB "link" or "bridge" cables whose driver is a network adapter. Nobody hands out addresses there,
so both ends take a link-local one (169.254.x.x). A plain USB cable never makes a network: a PC's USB
port is host only. See docs/PROTOCOL.md, Link, "Cable".
"""
import ctypes
import ipaddress
import os
import re
import socket
import sys
import threading
import time
import winreg
from ctypes import wintypes
from dataclasses import dataclass, field

LINK_LOCAL = ipaddress.ip_network("169.254.0.0/16")
WIRED = ("usb4", "ethernet", "usb")
_NET_KEY = r"SYSTEM\CurrentControlSet\Control\Network\{4D36E972-E325-11CE-BFC1-08002BE10318}\%s\Connection"
_FW_KEY = r"SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters\FirewallPolicy"
_USB4 = re.compile(r"usb4.*(p2p|network)|thunderbolt.*networking", re.I)
_BRIDGE = re.compile(r"\b(bridge|link|transfer|host.to.host|network) ?cable|host.to.host|usb.*(bridge|data ?link)|pl-?2[357][0a]?[12]", re.I)
_BRIDGE_IDS = ("VID_067B&PID_0000", "VID_067B&PID_0001", "VID_067B&PID_2501", "VID_067B&PID_25A1", "VID_067B&PID_27A1",
               "VID_050D&PID_258A")         # Prolific and Belkin host-to-host cables
_VIRTUAL = re.compile(r"hyper-v|virtual|vmware|virtualbox|wintun|tap-|wireguard|vpn|tunnel|bluetooth|loopback|miniport|"
                      r"pseudo|kernel debug|npcap|docker|zerotier|tailscale", re.I)


def is_link_local(ip) -> bool:
    try:
        return ipaddress.ip_address(ip) in LINK_LOCAL
    except (ValueError, TypeError):
        return False


@dataclass
class Adapter:
    name: str = ""
    desc: str = ""
    type: str = "other"                     # usb4, ethernet, usb (a link cable), wifi, virtual, other
    up: bool = True
    mbps: int = 0
    ipv4: list = field(default_factory=list)     # [(address, prefix length)]
    gateway: bool = False
    index: int = 0

    @property
    def wired(self):
        return self.type in WIRED

    @property
    def real(self):
        return self.type != "virtual"

    @property
    def direct(self):
        """Up, addressed, and leading to another computer rather than to a router."""
        return bool(self.up and self.ipv4 and self.wired and not self.gateway)

    def holds(self, ip) -> bool:
        return any(ip == a for a, _ in self.ipv4)

    def source(self, ip):
        """Our address in the network ip belongs to, or None."""
        for a, n in self.ipv4:
            try:
                if a != ip and ipaddress.ip_address(ip) in ipaddress.ip_network(f"{a}/{n}", strict=False):
                    return a
            except ValueError:
                pass
        return None


def classify(desc: str, pnp, iftype: int) -> str:
    """The kind of adapter, from its description, its plug and play id (None: unknown) and interface type.
    Windows marks the USB4 one as virtual, so it is recognised first."""
    pnp = pnp if pnp is None else pnp.upper()
    if (pnp or "").startswith("USB4\\") or _USB4.search(desc):
        return "usb4"
    if pnp is None:
        if _VIRTUAL.search(desc) or iftype not in (6, 71):
            return "virtual"
    elif not pnp.startswith(("PCI\\", "USB\\", "ACPI\\", "SD\\", "PCMCIA\\")) or _VIRTUAL.search(desc):
        return "virtual"
    if iftype == 71:
        return "wifi"
    if iftype != 6:
        return "other"
    if (pnp or "").startswith("USB\\") and (_BRIDGE.search(desc) or any(i in pnp for i in _BRIDGE_IDS)):
        return "usb"
    return "ethernet"


# ---- GetAdaptersAddresses
class _SOCKET_ADDRESS(ctypes.Structure):
    _fields_ = [("addr", ctypes.c_void_p), ("len", ctypes.c_int)]


class _UNICAST(ctypes.Structure):
    pass


_UNICAST._fields_ = [("Length", wintypes.ULONG), ("Flags", wintypes.DWORD), ("Next", ctypes.POINTER(_UNICAST)),
                     ("Address", _SOCKET_ADDRESS), ("PrefixOrigin", ctypes.c_int), ("SuffixOrigin", ctypes.c_int),
                     ("DadState", ctypes.c_int), ("Valid", wintypes.ULONG), ("Preferred", wintypes.ULONG),
                     ("Lease", wintypes.ULONG), ("Prefix", ctypes.c_ubyte)]


class _GATEWAY(ctypes.Structure):
    _fields_ = [("Length", wintypes.ULONG), ("Reserved", wintypes.DWORD), ("Next", ctypes.c_void_p), ("Address", _SOCKET_ADDRESS)]


class _ADAPTER(ctypes.Structure):
    pass


_ADAPTER._fields_ = [
    ("Length", wintypes.ULONG), ("IfIndex", wintypes.DWORD), ("Next", ctypes.POINTER(_ADAPTER)), ("AdapterName", ctypes.c_char_p),
    ("Unicast", ctypes.POINTER(_UNICAST)), ("Anycast", ctypes.c_void_p), ("Multicast", ctypes.c_void_p), ("Dns", ctypes.c_void_p),
    ("DnsSuffix", ctypes.c_wchar_p), ("Description", ctypes.c_wchar_p), ("FriendlyName", ctypes.c_wchar_p),
    ("Physical", ctypes.c_ubyte * 8), ("PhysicalLength", wintypes.ULONG), ("Flags", wintypes.ULONG), ("Mtu", wintypes.ULONG),
    ("IfType", wintypes.DWORD), ("OperStatus", ctypes.c_int), ("Ipv6IfIndex", wintypes.DWORD), ("Zones", wintypes.ULONG * 16),
    ("Prefix", ctypes.c_void_p), ("Transmit", ctypes.c_uint64), ("Receive", ctypes.c_uint64), ("Wins", ctypes.c_void_p),
    ("Gateway", ctypes.POINTER(_GATEWAY))]


def _ipv4(sa: _SOCKET_ADDRESS):
    raw = ctypes.string_at(sa.addr, 8) if sa.addr and sa.len >= 8 else b""
    return socket.inet_ntoa(raw[4:8]) if raw[:2] == b"\x02\x00" else None


_pnp_ids = {}                               # adapter GUID -> plug and play id


def _pnp(guid: str):
    if guid not in _pnp_ids:
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _NET_KEY % guid) as k:
                try:
                    _pnp_ids[guid] = str(winreg.QueryValueEx(k, "PnpInstanceID")[0])
                except FileNotFoundError:
                    _pnp_ids[guid] = ""         # Hyper-V and tunnels have none
        except OSError:
            return None                         # not there yet: asked again next time
    return _pnp_ids[guid]


def adapters() -> list:
    """Every IPv4 adapter Windows knows now, unplugged ones too. A few milliseconds."""
    try:
        fn = ctypes.WinDLL("iphlpapi").GetAdaptersAddresses
    except OSError:
        return []
    size = wintypes.ULONG(32 * 1024)
    for _ in range(4):
        buf = ctypes.create_string_buffer(size.value)
        r = fn(socket.AF_INET, 0x8E, None, buf, ctypes.byref(size))     # gateways; no anycast, multicast, DNS
        if r != 111:                                                    # ERROR_BUFFER_OVERFLOW
            break
    if r:
        return []
    out, p = [], ctypes.cast(buf, ctypes.POINTER(_ADAPTER))
    while p:
        a = p.contents
        p = a.Next
        if a.IfType == 24:                                              # loopback
            continue
        ips, u = [], a.Unicast
        while u:
            if u.contents.DadState == 4:                                # settled: earlier it cannot be used
                ip = _ipv4(u.contents.Address)
                if ip:
                    ips.append((ip, u.contents.Prefix))
            u = u.contents.Next
        desc = a.Description or ""
        speed = a.Transmit if a.Transmit != 0xFFFFFFFFFFFFFFFF else 0
        out.append(Adapter(a.FriendlyName or "", desc, classify(desc, _pnp((a.AdapterName or b"").decode()), a.IfType),
                           a.OperStatus == 1, int(speed // 1_000_000), ips, bool(a.Gateway), a.IfIndex))
    return out


def real_ips(found=None) -> list:
    """Our addresses other laptops may reach, a direct cable's first. Phones get config.local_ips() instead."""
    found = adapters() if found is None else found
    return [ip for a in sorted(found, key=lambda a: not a.direct) if a.up and a.real for ip, _ in a.ipv4]


def broadcasts(ip, prefix) -> list:
    """Where to call out from that address: its own network, and "everyone here"."""
    try:
        own = str(ipaddress.ip_network(f"{ip}/{prefix}", strict=False).broadcast_address)
    except ValueError:
        own = "255.255.255.255"
    return list(dict.fromkeys([own, "255.255.255.255"]))


def dial(host, port, timeout=3.0, source=None):
    """A TCP connection, from our address `source` when several networks look alike (169.254.x.x does)."""
    s = socket.create_connection((host, port), timeout, source_address=(source, 0) if source else None)
    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    return s


# ---- what this laptop has
def _devices(service: str, present=True) -> list:
    """Plug and play ids of the devices one driver service runs."""
    try:
        cm = ctypes.WinDLL("cfgmgr32")
        n = wintypes.ULONG()
        flags = 0x2 | (0x100 if present else 0)                          # by service, present ones
        if cm.CM_Get_Device_ID_List_SizeW(ctypes.byref(n), service, flags) or n.value < 2:
            return []
        buf = ctypes.create_unicode_buffer(n.value)
        if cm.CM_Get_Device_ID_ListW(service, buf, n, flags):
            return []
        return [x for x in buf[:].split("\0") if x]
    except OSError:
        return []


_usb4 = None


def has_usb4() -> bool:
    """A USB4 or Thunderbolt controller, so a USB-C to USB-C cable to another such laptop makes a network."""
    global _usb4
    if _usb4 is None:
        # Older Thunderbolt controllers vanish while nothing is plugged in, so their absence says nothing.
        _usb4 = bool(_devices("Usb4HostRouter") or _devices("nhi", False) or _devices("tbthostcontroller", False))
    return _usb4


def usb4_peer() -> bool:
    """Windows sees another computer at the other end of a USB4 cable, working network or not."""
    return bool(_devices("usb4p2pnetadapter"))


# ---- the firewall, read only
def program() -> str:
    """The exe Windows Firewall sees (for a venv's python that is the base python)."""
    buf = ctypes.create_unicode_buffer(1024)
    k = ctypes.WinDLL("kernel32")
    k.GetModuleFileNameW.argtypes = (wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD)
    return buf.value if k.GetModuleFileNameW(None, buf, 1024) else sys.executable


def _firewall_rules():
    """(firewall on for public networks, [rule strings])."""
    rules, on = [], True
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _FW_KEY + r"\PublicProfile") as k:
        on = bool(winreg.QueryValueEx(k, "EnableFirewall")[0])
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _FW_KEY + r"\FirewallRules") as k:
        for i in range(winreg.QueryInfoKey(k)[1]):
            rules.append(str(winreg.EnumValue(k, i)[1]))
    return on, rules


def firewall(exe=None, port=47800, read=_firewall_rules) -> str:
    """"allowed", "blocked" (a rule says no) or "closed" (no rule, so no) for others calling this program
    over a direct cable. Windows counts such an unidentified network as a public one."""
    exe = os.path.normcase(exe or program())
    try:
        on, rules = read()
    except OSError:
        return "allowed"                        # can't tell: never bother the person with a guess
    if not on:
        return "allowed"
    ok = {"6": False, "17": False}
    for r in rules:
        if "|App=" not in r:
            continue
        parts = [p.partition("=")[::2] for p in r.split("|") if "=" in p]
        f = dict(parts)
        if f.get("Dir") != "In" or f.get("Active", "").upper() != "TRUE":
            continue
        if os.path.normcase(os.path.expandvars(f["App"])) != exe:
            continue
        profiles = [v for k, v in parts if k == "Profile"]
        ports = [v for k, v in parts if k.startswith("LPort")]
        far = [v for k, v in parts if k == "RA4"]
        if profiles and "Public" not in profiles:
            continue
        if ports and not any(_in_range(port, p) for p in ports):
            continue
        if far and not any(v.startswith("169.254.") or v == "LocalSubnet" for v in far):
            continue
        protos = [f["Protocol"]] if f.get("Protocol") else list(ok)
        if f.get("Action") == "Block":
            if any(p in ok for p in protos):
                return "blocked"
        elif f.get("Action") == "Allow":
            for p in protos:
                if p in ok:
                    ok[p] = True
    return "allowed" if all(ok.values()) else "closed"


def _in_range(port, text) -> bool:
    lo, _, hi = text.partition("-")
    try:
        return int(lo) <= port <= int(hi or lo)
    except ValueError:
        return False


RULE = "SyncPad direct cable"


def allow_command(exe, port=47800) -> str:
    """cmd.exe's parameters for the two rules: this program, SyncPad's ports, only link-local callers."""
    if any(c in exe for c in '"%\r\n') or not os.path.isabs(exe):
        raise ValueError("SyncPad's folder has a name Windows Firewall can't be given")
    netsh = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "netsh.exe")
    one = (f'"{netsh}" advfirewall firewall add rule name="{RULE}" dir=in action=allow program="{exe}" '
           f'protocol=%s localport=%s remoteip=169.254.0.0/16 profile=any')
    return f'/d /s /c "{one % ("TCP", port)} && {one % ("UDP", f"{port}-{port + 1}")}"'


def run_elevated(params: str) -> int:
    """Runs cmd.exe with these parameters as administrator: one Windows prompt. Its exit code, or -1 if declined."""
    from .agent import SHELLEXECUTEINFO
    k = ctypes.WinDLL("kernel32")
    k.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    k.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    k.CloseHandle.argtypes = (wintypes.HANDLE,)
    cmd = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "cmd.exe")
    info = SHELLEXECUTEINFO(cbSize=ctypes.sizeof(SHELLEXECUTEINFO), fMask=0x40, lpVerb="runas", lpFile=cmd,
                            lpParameters=params, nShow=0)
    if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(info)) or not info.hProcess:
        return -1
    try:
        if k.WaitForSingleObject(info.hProcess, 60_000):
            return -2
        code = wintypes.DWORD()
        k.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
        return code.value
    finally:
        k.CloseHandle(info.hProcess)


# ---- keeping an eye on it
class Watcher:
    """The adapters now, looked at again at once when Windows says that an address or an adapter changed, and
    every couple of seconds for a while after that or while somebody looks at the cable's state (look()).
    source: () -> [Adapter]; the tests give their own."""

    QUIET = 30.0                             # seconds between looks when nothing is going on

    def __init__(self, source=None, every=2.0):
        self.source, self.every = source, every
        self.adapters = []
        self.usb4 = False
        self.peer_seen = False               # a USB4 cable to another computer is in, says Windows
        self.since = 0.0                     # when a direct cable came up (monotonic)
        self.on_change = lambda: None
        self.on_tick = lambda: None
        self._wake = threading.Event()
        self._run = False
        self._keen = 0.0                     # until then (monotonic) every couple of seconds
        self._after = False                  # one more look after the next one
        self._looked = 0.0                   # when it last looked
        self._page = 0.0                     # until then somebody looks at the page
        self._ask_peer = 0.0                 # when to ask for peer_seen again
        self._cb = self._handle = None

    def start(self):
        if not self._run:
            self._run = True
            self._keen = time.monotonic() + 30
            threading.Thread(target=self._loop, daemon=True, name="syncpad-net").start()
            if self.source is None:
                threading.Thread(target=self._listen, daemon=True, name="syncpad-net-change").start()
                self._listen_adapters()
        return self

    def stop(self):
        self._run = False
        self._wake.set()
        h, self._handle = self._handle, None
        if h:
            ctypes.WinDLL("iphlpapi").CancelMibChangeNotify2(h)

    def look(self):
        """Somebody wants to know: a look now. They ask again while they are interested."""
        now = time.monotonic()
        first, self._page = self._page < now, now + 10
        if first or self._keen < now and now - self._looked > 1.5:
            self._wake.set()

    def _listen_adapters(self):
        """A cable that is in but has no address yet: Windows calls when an adapter comes, goes or changes."""
        def changed(ctx, row, kind):
            self._news()
        try:
            lib = ctypes.WinDLL("iphlpapi")
            kind = ctypes.WINFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int)
            lib.NotifyIpInterfaceChange.argtypes = (ctypes.c_ushort, kind, ctypes.c_void_p, ctypes.c_ubyte, ctypes.POINTER(wintypes.HANDLE))
            lib.CancelMibChangeNotify2.argtypes = (wintypes.HANDLE,)
            self._cb, h = kind(changed), wintypes.HANDLE()
            if lib.NotifyIpInterfaceChange(socket.AF_INET, self._cb, None, 0, ctypes.byref(h)) == 0:
                self._handle = h
        except (OSError, AttributeError):
            pass

    def _news(self):
        # Windows also calls every few seconds on a Wi-Fi where nothing of interest changes. So this means a look now and one
        # more for what follows in a moment; a real change is what makes it look often for a while (refresh).
        self._after = True
        self._wake.set()

    def _listen(self):
        try:
            wait = ctypes.WinDLL("iphlpapi").NotifyAddrChange
            while self._run and wait(None, None) == 0:      # sleeps until an IPv4 address comes or goes
                self._news()
                time.sleep(0.05)
        except OSError:
            pass

    def _loop(self):
        while self._run:
            try:
                self.refresh()
                self.on_tick()
            except Exception:                               # the next look may go better
                pass
            quick, self._after = self.source is not None or self._after or time.monotonic() < self._keen, False
            self._wake.wait(self.every if quick else self.QUIET)
            self._wake.clear()

    def refresh(self):
        self._looked = time.monotonic()
        new = (self.source or adapters)()
        if self.source is None:
            if not new:                      # unplugged adapters are listed too: Windows did not answer
                return False
            self.usb4 = has_usb4()
        had, state = bool(self.cables()), lambda l: [(a.name, a.type, a.up, a.ipv4, a.gateway) for a in l if a.real]
        changed = state(new) != state(self.adapters)
        if self.source is None:
            # Most of a look's time goes into this question, and only the page shows the answer.
            now = time.monotonic()
            if not self.usb4 or any(a.type == "usb4" and a.up for a in new):
                self.peer_seen = False
            elif changed or now < self._page or now >= self._ask_peer:
                self.peer_seen, self._ask_peer = usb4_peer(), now + 10
        self.adapters = new
        if self.cables() and not had:
            self.since = time.monotonic()
        if changed:
            self._keen = time.monotonic() + 30
            self.on_change()
        return changed

    def cables(self):
        """Direct cables that are up, the fastest first."""
        return sorted((a for a in self.adapters if a.direct), key=lambda a: -a.mbps)

    def owner(self, ip):
        """Our adapter with that address."""
        return next((a for a in self.adapters if ip and a.holds(ip)), None)

    def toward(self, ip):
        """(adapter, our address) in the same network as ip, a direct cable first."""
        for a in sorted(self.adapters, key=lambda a: not a.direct):
            src = a.source(ip) if a.up and a.real else None
            if src:
                return a, src
        return None, None

    def is_cable(self, peer_ip, local_ip=None) -> bool:
        a = self.owner(local_ip) or self.toward(peer_ip)[0]
        return a.direct if a else is_link_local(peer_ip)
