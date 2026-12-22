"""Two laptops on a cable: adapters, discovery, choosing and changing routes, and calling back.

Loopback addresses stand in for networks: 127.0.0.1 is "Wi-Fi", 127.0.0.4/30 the cable (we are .5, the
other laptop is .6, played by a relay that can be pulled out)."""
import json
import os
import select
import socket
import threading
import time

import pytest
from test_link import laptop, pair, ready, two, wait  # noqa: F401  (two is a fixture)

from syncpad import link as linkmod
from syncpad import linkpair, netif, wire
from syncpad.config import Config
from syncpad.netif import Adapter

WIFI = Adapter("Wi-Fi", "Some Wi-Fi 6", "wifi", True, 300, [("127.0.0.1", 32)], True)
USB4 = Adapter("Ethernet 5", "USB4(TM) P2P Network Adapter", "usb4", True, 20000, [("127.0.0.5", 30)])
FAR = "127.0.0.6"


class Cable:
    """The other end of the cable: FAR:port leads to the laptop at 127.0.0.1:port until pulled."""

    def __init__(self, port):
        self.port, self.on, self.socks, self.lock, self.dialled = port, True, [], threading.Lock(), 0
        self.tcp = socket.socket()
        self.tcp.bind((FAR, port))
        self.tcp.listen(16)
        self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.udp.bind((FAR, port))
        self.packets = 0
        for fn in (self._accept, self._udp):
            threading.Thread(target=fn, daemon=True).start()

    def _accept(self):
        while self.on:
            try:
                a, _ = self.tcp.accept()
                self.dialled += 1
                b = socket.create_connection(("127.0.0.1", self.port))
            except OSError:
                return
            for s in (a, b):
                s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            with self.lock:
                self.socks += [a, b]
            threading.Thread(target=self._pump, args=(a, b), daemon=True).start()

    def _pump(self, a, b):
        try:
            while True:
                for s in select.select([a, b], [], [])[0]:
                    d = s.recv(65536)
                    if not d:
                        raise OSError
                    (b if s is a else a).sendall(d)
        except (OSError, ValueError):
            for s in (a, b):
                s.close()

    def _udp(self):
        while self.on:
            try:
                self.udp.sendto(self.udp.recvfrom(2048)[0], ("127.0.0.1", self.port))
                self.packets += 1
            except OSError:
                if not self.on:
                    return

    def pull(self):
        self.on = False
        self.tcp.close()
        self.udp.close()
        with self.lock:
            for s in self.socks:
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass


def networks(lk, *adapters):
    lk.net.source = lambda: list(adapters)
    lk.net.refresh()


@pytest.fixture
def plugged(two, monkeypatch):
    """a, b linked over "Wi-Fi", and plug() / pull() for a cable between them."""
    a, b, _, ib = two
    where = []                                       # what discovery finds
    bid = b.config.host_id.hex()
    monkeypatch.setattr(linkpair, "discover", lambda *x, **k: [
        {"h": bid, "name": "B", "fp": "", "addr": h, "port": b.port, "cable": True, "addrs": [(h, True, "127.0.0.5")]} for h in where])
    networks(a.link, WIFI)
    c = ready(a, b)
    assert c.via == "lan"
    ib.cursor = lambda: (960, 540)                  # never at an edge
    made = []

    def plug():
        made.append(Cable(b.port))
        where.append(FAR)
        networks(a.link, WIFI, USB4)
        return made[-1]

    def pull():
        where.clear()
        made[-1].pull()
        networks(a.link, WIFI)
    yield a, b, ib, c, plug, pull
    for m in made:
        m.pull()


# ---- adapters
def test_kinds_of_adapters():
    k = netif.classify
    assert k("USB4(TM) P2P Network Adapter", "USB4\\VIRTUAL&USB4NET\\1", 6) == "usb4"
    assert k("Thunderbolt(TM) Networking", None, 6) == "usb4"
    assert k("Realtek PCIe GbE Family Controller", "PCI\\VEN_10EC&DEV_8168\\1", 6) == "ethernet"
    assert k("ASIX USB to Gigabit Ethernet Family Adapter", "USB\\VID_0B95&PID_1790\\1", 6) == "ethernet"
    assert k("Realtek USB GbE Family Controller", "USB\\VID_0BDA&PID_8153\\1", 6) == "ethernet"
    assert k("Prolific PL27A1 USB 3.0 Host-to-Host", "USB\\VID_067B&PID_27A1\\1", 6) == "usb"
    assert k("USB Data Link Cable", "USB\\VID_1234&PID_0001\\1", 6) == "usb"
    assert k("Intel(R) Wi-Fi 6 AX201 160MHz", "PCI\\VEN_8086\\1", 71) == "wifi"
    for desc, pnp, t in (("Hyper-V Virtual Ethernet Adapter", "", 6), ("Wintun Userspace Tunnel", "ROOT\\WINTUN\\0000", 53),
                         ("Bluetooth Device (Personal Area Network)", "BTH\\MS_BTHPAN\\6", 6), ("TAP-Windows Adapter V9", None, 6),
                         ("Microsoft Wi-Fi Direct Virtual Adapter", "{5d}\\vwifimp_wfd\\4", 71), ("Some VPN", None, 6)):
        assert k(desc, pnp, t) == "virtual", desc


def test_what_counts_as_a_direct_cable():
    ll, lan = [("169.254.3.4", 16)], [("192.168.1.5", 24)]
    assert Adapter(type="ethernet", ipv4=ll).direct and Adapter(type="usb4", ipv4=ll).direct and Adapter(type="usb", ipv4=ll).direct
    assert not Adapter(type="ethernet", ipv4=lan, gateway=True).direct          # a router: the ordinary network
    assert not Adapter(type="ethernet", ipv4=ll, up=False).direct and not Adapter(type="ethernet").direct
    assert not Adapter(type="wifi", ipv4=ll).direct and not Adapter(type="virtual", ipv4=ll).direct


def test_real_adapters_of_this_computer():
    found = netif.adapters()
    assert all(isinstance(a, Adapter) for a in found)
    assert not [a for a in found if a.type != "virtual" and ("Hyper-V" in a.desc or "Wintun" in a.desc)]
    assert isinstance(netif.has_usb4(), bool) and netif.firewall() in ("allowed", "blocked", "closed")


def test_two_cables_are_told_apart():
    w = netif.Watcher(lambda: [Adapter("one", type="ethernet", mbps=1000, ipv4=[("169.254.1.1", 16)]),
                               Adapter("two", type="usb4", mbps=20000, ipv4=[("169.254.2.2", 16)]), WIFI])
    w.refresh()
    assert [a.name for a in w.cables()] == ["two", "one"]
    assert w.is_cable("169.254.9.9") and not w.is_cable("127.0.0.1", "127.0.0.1")
    assert w.owner("169.254.1.1").name == "one"


# ---- the firewall
def test_firewall_rules():
    exe = r"C:\Apps\SyncPad.exe"
    r = "v2.10|Action=%s|Active=TRUE|Dir=In|Protocol=%s|%sApp=c:\\apps\\syncpad.exe|Name=SyncPad|"
    say = lambda *rules, on=True: netif.firewall(exe, 47800, lambda: (on, list(rules)))
    public = [r % ("Allow", p, "Profile=Public|") for p in (6, 17)]
    private = [r % ("Allow", p, "Profile=Private|") for p in (6, 17)]
    assert say(*public) == "allowed" and say(*private) == "closed" and say() == "closed" and say(on=False) == "allowed"
    assert say(public[0]) == "closed"                                   # TCP alone is not enough
    assert say(*public, r % ("Block", 6, "Profile=Public|")) == "blocked"
    ours = [r % ("Allow", 6, "LPort=47800|RA4=169.254.0.0/255.255.0.0|"),
            r % ("Allow", 17, "LPort2_10=47800-47801|RA4=169.254.0.0/255.255.0.0|")]
    assert say(*ours) == "allowed"
    assert say(*[x.replace("169.254", "10.1") for x in ours]) == "closed"
    assert say(*[x.replace("TRUE", "FALSE") for x in public]) == "closed"


def test_allow_cable_is_narrow_and_asks_once(two, monkeypatch):
    a, _, _, _ = two
    asked = []
    monkeypatch.setattr(netif, "firewall", lambda *x, **k: "closed")
    monkeypatch.setattr(netif, "program", lambda: r"C:\Apps & more\SyncPad.exe")
    ok, _ = a.link.allow_cable(run=lambda p: asked.append(p) or 0)
    assert ok and len(asked) == 1
    cmd = asked[0]
    assert cmd.count("remoteip=169.254.0.0/16") == 2 and cmd.count(r'program="C:\Apps & more\SyncPad.exe"') == 2
    assert a.link.allow_cable(run=lambda p: -1) == (False, "Nothing was changed")
    monkeypatch.setattr(netif, "firewall", lambda *x, **k: "blocked")
    assert not a.link.allow_cable(run=lambda p: 1 / 0)[0]               # a rule that says no: nothing to run
    for bad in ('C:\\a"b\\s.exe', "C:\\%TEMP%\\s.exe", "s.exe"):
        with pytest.raises(ValueError):
            netif.allow_command(bad)


# ---- discovery
def test_discovery_asks_on_every_adapter(monkeypatch):
    one = lambda h: b"SPD!" + json.dumps({"h": h, "p": 47800, "caps": ["link"], "name": "x"}).encode()
    socks = []
    port = 0
    for ip, h in (("127.0.0.6", "aa" * 8), ("127.0.0.10", "aa" * 8), ("127.0.0.14", "bb" * 8)):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.bind((ip, port))
        port = s.getsockname()[1]
        socks.append(s)

        def answer(s=s, h=h):
            while True:
                try:
                    _, who = s.recvfrom(100)
                    if s.getsockname()[0] == "127.0.0.6":
                        time.sleep(0.05)                     # the cable answers last and is still preferred
                    s.sendto(one(h), who)
                except OSError:
                    return
        threading.Thread(target=answer, daemon=True).start()
    calls = {"127.0.0.5": ["127.0.0.6"], "127.0.0.9": ["127.0.0.10"], "127.0.0.13": ["127.0.0.14"], "127.0.0.17": ["127.0.0.18"]}
    asked = []
    monkeypatch.setattr(netif, "broadcasts", lambda ip, n: asked.append(ip) or calls[ip])
    mine = [Adapter("w", type="wifi", ipv4=[("127.0.0.9", 30)], gateway=True), Adapter("e", type="ethernet", ipv4=[("127.0.0.5", 30)]),
            Adapter("w2", type="ethernet", ipv4=[("127.0.0.13", 30)], gateway=True), Adapter("v", type="virtual", ipv4=[("127.0.0.17", 30)]),
            Adapter("gone", type="ethernet", ipv4=[("203.0.113.7", 24)], up=False)]
    try:
        found = {f["h"]: f for f in linkpair.discover(0.4, port=port, adapters=mine)}
        assert sorted(asked) == ["127.0.0.13", "127.0.0.5", "127.0.0.9"]     # never the virtual or unplugged one
        both = found["aa" * 8]
        assert both["addr"] == "127.0.0.6" and both["cable"]
        assert both["addrs"] == [("127.0.0.6", True, "127.0.0.5"), ("127.0.0.10", False, "127.0.0.9")]
        assert found["bb" * 8]["addr"] == "127.0.0.14" and not found["bb" * 8]["cable"]
        t = time.monotonic()
        assert linkpair.discover(3, port=port, adapters=mine, want="aa" * 8)
        assert time.monotonic() - t < 1                       # no need to sit the time out
    finally:
        for s in socks:
            s.close()


def test_broadcast_addresses():
    assert netif.broadcasts("169.254.7.8", 16) == ["169.254.255.255", "255.255.255.255"]
    assert netif.broadcasts("192.168.1.9", 24) == ["192.168.1.255", "255.255.255.255"]


# ---- addresses kept
def test_cable_addresses_are_kept_apart(tmp_path):
    c = Config(tmp_path / "c")
    c.add_host(b"h" * 8, b"k" * 32, "B", "", ["169.254.1.2", "192.168.1.9"])
    assert c.hosts()[b"h" * 8]["addrs"] == ["192.168.1.9"] and c.hosts()[b"h" * 8]["cable"] == ["169.254.1.2"]
    c.host_seen(b"h" * 8, "169.254.5.5")
    again = Config(tmp_path / "c").hosts()[b"h" * 8]
    assert again["cable"] == ["169.254.5.5", "169.254.1.2"] and again["addrs"] == ["192.168.1.9"]


# ---- routes
def test_a_dead_cable_address_delays_nothing(two, monkeypatch):
    a, b, _, _ = two
    monkeypatch.setattr(linkpair, "discover", lambda *x, **k: [])
    pair(a, b)
    a.link.controllers[b.config.host_id].stop()
    d = a.config.devices[b.config.host_id]
    for cable, nets in ((["169.254.77.77", "169.254.78.78"], (WIFI,)), ([FAR], (WIFI, USB4))):    # unplugged; plugged, nobody there
        d["cable"], d["addrs"] = cable, ["127.0.0.1"]
        networks(a.link, *nets)
        a.link.controllers.clear()
        t = time.monotonic()
        c = a.link._controller(b.config.host_id)
        assert wait(lambda: c.connected) and time.monotonic() - t < 1.0 and c.via == "lan"
        c.stop()


def test_a_cable_is_used_from_the_start(plugged):
    a, b, _, c, plug, _ = plugged
    c.stop()
    a.link.controllers.clear()
    cable = plug()
    c = a.link._controller(b.config.host_id)
    assert wait(lambda: c.connected) and c.via == "cable" and cable.dialled
    assert a.config.devices[b.config.host_id]["cable"] == [FAR]
    p = a.link.peers()[0]
    assert (p["via"], p["mbps"], p["wired"]) == ("cable", 20000, True)
    st = a.link.cable()
    assert (st["state"], st["kind"], st["name"], st["mbps"], st["blocked"]) == ("on", "usb4", "Ethernet 5", 20000, False)


def test_moves_to_the_cable_and_back_while_in_control(plugged):
    a, b, ib, c, plug, pull = plugged
    src = type("S", (), {"capture": lambda s, on: setattr(s, "on", on)})()
    a.link.attach_source(src)
    assert a.link.connect(b.config.host_id)
    assert wait(lambda: b.link.target.active is not None)
    c.key(0x1D, True)
    c.button(0, True)
    c.move(256 * 7, 256 * 3)
    assert wait(lambda: ib.keys == {0x1D} and ib.buttons == {0} and ib.moved == [7, 3])
    ib.log.clear()
    epoch, stop, sent = c.epoch, [], [0]

    def drag():
        while not stop:
            c.move(256, 0)
            sent[0] += 1
            time.sleep(0.005)
    t = threading.Thread(target=drag)
    t.start()
    t0 = time.monotonic()
    cable = plug()
    assert wait(lambda: c.via == "cable", 2.0) and time.monotonic() - t0 < 2.0
    for sc in (0x1E, 0x1F, 0x20):
        c.key(sc, True), c.key(sc, False)
    time.sleep(0.4)
    stop.append(1)
    t.join()
    assert wait(lambda: ib.moved == [7 + sent[0], 3])            # not one pixel lost
    assert c.epoch == epoch and c.entered and src.on and cable.packets
    assert ib.keys == {0x1D} and ib.buttons == {0}               # still dragging, Ctrl still down
    assert ("release",) not in ib.log and [e for e in ib.log if e[0] == "key"] == [
        ("key", s, d) for s in (0x1E, 0x1F, 0x20) for d in (True, False)]
    assert wait(lambda: len(b.link.target.sessions) == 1, 3)     # the old session is closed
    assert b.link.target.active is not None and ib.keys == {0x1D}
    c.button(0, False)
    assert wait(lambda: not ib.buttons)

    t0 = time.monotonic()
    pull()
    assert wait(lambda: c.connected and c.via == "lan" and c.entered, 2.0) and time.monotonic() - t0 < 2.0
    assert wait(lambda: b.link.target.active is not None and not ib.keys)      # Ctrl was let go, control goes on
    assert src.on and a.link.current is c and not c.down
    x = ib.moved[0]
    c.move(256 * 5, 0)
    assert wait(lambda: ib.moved[0] == x + 5)
    a.link.release()
    assert wait(lambda: b.link.target.active is None) and not src.on


def test_a_pulled_cable_is_noticed_before_the_silence(plugged):
    a, b, ib, c, plug, _ = plugged
    plug()
    assert wait(lambda: c.via == "cable", 2.5)
    t = time.monotonic()
    networks(a.link, WIFI)                                       # the adapter is gone, the connection says nothing yet
    assert wait(lambda: c.connected and c.via == "lan", 2.0) and time.monotonic() - t < 1.0


def test_a_key_still_on_the_old_route_is_not_lost(two):
    a, b, _, ib = two
    c = ready(a, b)
    c.enter(wire.EDGE_LEFT, 0.5)
    assert wait(lambda: b.link.target.active is not None)
    t, s = b.link.target, b.link.target.active
    c.key(0x1D, True)
    assert wait(lambda: ib.keys == {0x1D})
    new = linkmod._TSession(t, s.ch, linkmod.LinkKeys(b"k" * 32, b"n" * 16, b"m" * 16), s.device_id, s.name, s.addr)
    t.sessions[new.sid] = new
    # Three more events are on their way; two arrive in time, one never does.
    th = threading.Thread(target=t._take_over, args=(new, {"sid": s.sid, "epoch": s.epoch, "kseq": 4, "down": [["b", 1], ["k", 0x2A]]}))
    th.start()
    t.message(s, wire.L_KEY_S.pack(wire.L_KEY, s.epoch, 2, 0x1E, 1))
    t.message(s, wire.L_BTN_S.pack(wire.L_BTN, s.epoch, 3, 1, 1))
    th.join()
    assert t.active is new and ib.keys == {0x2A} and ib.buttons == {1}      # as the controller has it
    del t.sessions[new.sid]


def test_control_that_ended_meanwhile_is_not_taken_up_again(two):
    a, b, _, ib = two
    c = ready(a, b)
    back = []
    c.on_return = lambda *x: back.append(x)
    c.enter(wire.EDGE_LEFT, 0.5)
    assert wait(lambda: b.link.target.active is not None)
    s = b.link.target.active
    b.link.target.panic()
    b.link.target._take_over(s, {"sid": s.sid ^ 1, "epoch": s.epoch, "kseq": 0, "down": [["k", 0x1D]]})
    assert wait(lambda: back) and not c.entered and b.link.target.active is None and not ib.keys


def test_an_older_laptop_moves_once_control_is_over(plugged, monkeypatch):
    monkeypatch.setattr(linkmod, "CAPS", ["keys", "clip", "edge", "layout"])
    a, b, ib, c, plug, _ = plugged
    assert c.enter(wire.EDGE_LEFT, 0.5)
    c.key(0x1D, True)
    assert wait(lambda: ib.keys == {0x1D})
    plug()
    time.sleep(1.2)
    assert c.via == "lan" and c.entered and ib.keys == {0x1D}
    c.leave()
    assert wait(lambda: c.via == "cable", 2.5)


def test_unlocking_is_heard_after_moving_to_a_cable(plugged):
    a, b, _, c, plug, _ = plugged
    laptop.flags["B"] = wire.ST_LOCKED
    c.enter(wire.EDGE_LEFT, 0.5)
    assert wait(lambda: c.state == "locked")
    plug()
    assert wait(lambda: c.via == "cable" and len(b.link.target.sessions) == 1, 4) and c.state == "locked"
    laptop.flags["B"] = 0
    assert wait(lambda: c.state == "connected", 2)


def test_files_on_their_way_are_not_cut_off(plugged):
    a, b, _, c, plug, _ = plugged
    stop = []
    threading.Thread(target=lambda: [(setattr(c, "_bulk_at", time.monotonic()), time.sleep(0.05)) for _ in iter(lambda: bool(stop), True)],
                     daemon=True).start()
    time.sleep(0.1)
    plug()
    time.sleep(1.5)
    assert c.via == "lan"
    stop.append(1)
    assert wait(lambda: c.via == "cable", 4)


def test_control_ends_when_no_other_way_is_left(two):
    a, b, _, ib = two
    c = ready(a, b)
    c.finder = c.caller = None
    said, back = [], []
    c.on_notice, c.on_return = said.append, lambda *x: back.append(x)
    c.enter(wire.EDGE_LEFT, 0.5)
    c.key(0x1D, True)
    assert wait(lambda: ib.keys)
    c.port = 1
    t = time.monotonic()
    b.stop()
    assert wait(lambda: back, 3) and time.monotonic() - t < 2.5
    assert not c.entered and said and not ib.keys


# ---- one laptop's firewall lets nobody in
def test_a_blocked_laptop_calls_back(two, monkeypatch):
    a, b, _, ib = two
    monkeypatch.setattr(linkpair, "discover", lambda *x, **k: [])
    networks(a.link, Adapter("Ethernet", type="ethernet", mbps=1000, ipv4=[("127.0.0.1", 8)]))      # a's end of the cable
    networks(b.link, Adapter("Ethernet", type="ethernet", mbps=1000, ipv4=[("127.0.0.6", 8)]))
    pair(a, b)
    b.config.set_host_perms(a.config.host_id, control=True)
    a.link.controllers.pop(b.config.host_id).stop()
    a.config.devices[b.config.host_id].update(addrs=[], cable=[FAR], port=1)          # nothing answers there
    cb = b.link._controller(a.config.host_id)
    assert wait(lambda: cb.connected and "back" in a.link.caps.get(b.config.host_id, ()))
    ib.cursor = lambda: (960, 540)
    c = a.link._controller(b.config.host_id)
    assert wait(lambda: c.connected, 3) and c._door is not None and c.via == "cable"
    assert wait(lambda: c.bulk is not None, 4)                                       # through the door, as is the screen
    assert c.enter(wire.EDGE_LEFT, 0.5)
    c.key(0x1E, True)
    c.move(256 * 9, 0)
    assert wait(lambda: ib.moved == [9, 0] and ib.keys == {0x1E})
    time.sleep(0.4)
    assert ib.keys == {0x1E}                                                         # kept alive over TCP
    c.absolute(33, 44)
    assert wait(lambda: ("to", 33, 44) in ib.log)
    from syncpad.remotewin import open_screen
    ch, welcome = open_screen(a.config, b.config.host_id, *c.route)
    assert welcome["t"] == "welcome"
    ch.close()
    assert not a.link._calls


def test_nobody_calls_back_unasked(two, monkeypatch):
    a, b, _, _ = two
    ready(a, b)
    for token in (os.urandom(16), bytes(16)):
        s = socket.create_connection(("127.0.0.1", a.port), 3)
        s.sendall(wire.MAGIC + bytes([wire.KIND_LINK_BACK]) + b.config.host_id + token)
        s.settimeout(3)
        try:
            assert s.recv(1) == b""
        except ConnectionError:
            pass
        s.close()
    b.link.caps.clear()
    assert b.link.call(a.config.host_id) is None                                     # 0.8.3 does not know the question
    dialled = []
    monkeypatch.setattr(netif, "dial", lambda *x: dialled.append(x) or 1 / 0)
    for m in ({}, {"t": "zz", "a": [], "p": 1}, {"t": "00" * 16, "a": ["8.8.8.8", "x"], "p": 80}, {"t": "00" * 16, "a": [FAR], "p": 70000}):
        b.link.target.message(b.link.target.sessions[next(iter(b.link.target.sessions))], linkmod.pack_json(wire.L_DIAL, m)) \
            if m.get("t") == "00" * 16 else None
    time.sleep(0.5)
    assert not dialled                                                               # only nearby addresses, only real ports


def test_a_stranger_at_the_called_address_gets_nothing(two, monkeypatch):
    """The other laptop's home address may be somebody else's on the network this one is in now."""
    a, b, _, _ = two
    c = ready(a, b)
    asked, served = [], []
    b.link.on_pair_request = asked.append
    monkeypatch.setattr(b.link.target, "serve", lambda *x: served.append(x))
    stranger = socket.create_server(("127.0.0.9", 0))
    stranger.settimeout(3)
    me = a.config.host_id
    heads = [linkpair.HEAD.pack(linkpair.MAGIC, linkpair.VERSION, linkpair.MODE_SAS, os.urandom(8), bytes(15)),      # wants to pair
             wire.MAGIC + bytes([wire.KIND_LINK]) + os.urandom(8) + os.urandom(16),                                 # another laptop
             wire.MAGIC + bytes([wire.KIND_CONTROL]) + me + os.urandom(16),
             wire.MAGIC + bytes([wire.KIND_LINK_BACK]) + me + os.urandom(16)]
    for i, head in enumerate(heads):
        c.send(linkmod.pack_json(wire.L_DIAL, {"t": "11" * 16, "a": ["127.0.0.9"], "p": stranger.getsockname()[1]}))
        s, _ = stranger.accept()
        s.settimeout(3)
        assert wire.recv_exact(s, 29)[4] == wire.KIND_LINK_BACK
        s.sendall(head)
        try:
            assert s.recv(1) == b"", i
        except ConnectionError:
            pass
        s.close()
    stranger.close()
    assert not asked and not served


# ---- what the page shows
def test_cable_states(two, monkeypatch):
    a, b, _, _ = two
    k = a.link
    told = []
    k.on_cable = told.append
    networks(k, WIFI)
    st = k.cable()
    assert st["state"] == "none" and st["ports"] == {"usb4": False, "ethernet": False, "usb": True} and st["found"] == ""
    port = Adapter("Ethernet", type="ethernet", up=True)
    networks(k, WIFI, port)
    assert k.cable()["found"] == "no_address" and k.cable()["ports"]["ethernet"]
    port = Adapter("Ethernet", type="ethernet", mbps=1000, ipv4=[("169.254.1.2", 16)])
    networks(k, WIFI, port)
    monkeypatch.setattr(netif, "firewall", lambda *x, **y: "closed")
    k._net_tick()
    assert told[-1]["state"] == "waiting" and told[-1]["kind"] == "ethernet" and not told[-1]["blocked"]
    k.net.since -= 10
    k._net_tick()
    assert told[-1]["blocked"]
    networks(k, WIFI)
    k.net.peer_seen = True
    assert k.cable()["found"] == "usb4_no_network" and not k.cable()["blocked"]
