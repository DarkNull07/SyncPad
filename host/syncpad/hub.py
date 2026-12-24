"""Devices at a glance: battery, what happened, permissions that end, and why a device is not connecting.

The window's pump calls Hub.tick(); everything here is worked out from what the server and Link already know, so
nothing else has to report to it. With the window closed the pump comes by every 10 seconds, and that is enough.
"""
from __future__ import annotations

import ctypes
import json
import threading
import time
from pathlib import Path

GRACE = 20.0            # seconds away before a device counts as gone: a short drop is no news
SESSION_GRACE = 60.0    # and before "until it disconnects" is over
HOUR = 3600
DURATIONS = ("always", "session", "hour")


# ======================================================================== battery
class _Power(ctypes.Structure):
    _fields_ = [("ac", ctypes.c_ubyte), ("flag", ctypes.c_ubyte), ("percent", ctypes.c_ubyte), ("saver", ctypes.c_ubyte),
                ("left", ctypes.c_uint32), ("full", ctypes.c_uint32)]


def battery():
    """{"battery": percent, "charging": plugged in} of this computer, or None if it has no battery."""
    p = _Power()
    try:
        if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(p)):
            return None
    except (AttributeError, OSError):
        return None
    if p.percent > 100 or p.flag == 255 or p.flag & 128:
        return None
    return {"battery": int(p.percent), "charging": p.ac == 1}


def health_of(m):
    """What another device says about itself, checked: it may say anything."""
    out = {}
    if not isinstance(m, dict):
        return out
    b = m.get("battery")
    if isinstance(b, int) and not isinstance(b, bool) and 0 <= b <= 100:
        out.update(battery=b, charging=m.get("charging") is True)
    r = m.get("rtt")
    if isinstance(r, (int, float)) and not isinstance(r, bool) and 0 <= r < 60_000:
        out["rtt"] = round(r)
    return out


# ======================================================================== the timeline
class Activity:
    """What happened, newest last, in activity.jsonl on this laptop only. Names and times, never contents."""

    KEEP = 500

    def __init__(self, path):
        self.path, self.lock = Path(path), threading.Lock()
        self.version, self._n = 0, None

    def add(self, kind, text, device="", name="", at=None):
        e = {"at": round(at or time.time(), 1), "kind": kind, "text": str(text)[:200], "dev": device, "name": str(name)[:60]}
        with self.lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(e, ensure_ascii=False) + "\n")
                self._n = (len(self._read()) if self._n is None else self._n + 1)
                if self._n > self.KEEP * 1.5:
                    keep = self._read()[-self.KEEP:]
                    tmp = self.path.with_suffix(".tmp")
                    tmp.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in keep), "utf-8")
                    tmp.replace(self.path)
                    self._n = len(keep)
            except OSError:
                return
            self.version += 1

    def _read(self):
        try:
            lines = self.path.read_text("utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            return []
        out = []
        for line in lines:
            try:
                e = json.loads(line)
                if isinstance(e, dict) and isinstance(e.get("at"), (int, float)):
                    out.append(e)
            except ValueError:
                pass
        return out

    def read(self, last=KEEP):
        """Newest first."""
        with self.lock:
            return self._read()[-last:][::-1]

    def clear(self):
        with self.lock:
            try:
                self.path.unlink(missing_ok=True)
            except OSError:
                return False
            self._n = 0
            self.version += 1
        return True


# ======================================================================== permissions that end
class Leases:
    """Permissions of paired laptops that hold for a while. config.py saves what was there before, so a restart
    or a crash ends them too. apply(device id, perms) must also end what is going on."""

    def __init__(self, config, apply, clock=time.time):
        self.config, self.apply, self.clock = config, apply, clock
        self.all = {}               # device id -> {"how", "until", "seen": was connected, "gone": since when}

    @staticmethod
    def after(perms):
        """What is left once it is over: whatever was there before, but no control, and files are asked for."""
        return {**perms, "control": False, "files": "ask" if perms.get("files") is True else perms.get("files", "ask")}

    def begin(self, device, how):
        """Everything allowed from now on ends by itself. False for an unknown laptop."""
        if how not in ("session", "hour"):
            self.end(device, keep=True)
            return True
        with self.config.lock:
            d = self.config.devices.get(device)
            if not d or d.get("kind") != "host":
                return False
            d.setdefault("base", self.after(d["perms"]))
            self.config.save()
        self.all[device] = {"how": how, "until": self.clock() + HOUR if how == "hour" else None, "seen": False, "gone": None}
        return True

    def end(self, device, keep=False):
        """keep: the person made it permanent."""
        gone = self.all.pop(device, None)
        with self.config.lock:
            d = self.config.devices.get(device)
            base = d.pop("base", None) if d else None
            if keep and base is not None:
                self.config.save()
        if base is not None and not keep:
            self.apply(device, base)
        return gone is not None

    def due(self, live):
        """Ends what is over. live: ids of the laptops that are connected now. Returns those that ended."""
        now, over = self.clock(), []
        for device, l in list(self.all.items()):
            if device not in self.config.devices:
                self.all.pop(device, None)
                continue
            if device in live:
                l["seen"], l["gone"] = True, None
            elif l["seen"] and l["gone"] is None:
                l["gone"] = now
            if (l["until"] is not None and now >= l["until"]) or (l["how"] == "session" and l["gone"] is not None and now - l["gone"] >= SESSION_GRACE):
                self.end(device)
                over.append(device)
        return over

    def state(self, device):
        l = self.all.get(device)
        if not l:
            return {"how": "always"}
        return {"how": l["how"], **({"mins": max(1, round((l["until"] - self.clock()) / 60))} if l["until"] else {})}


# ======================================================================== why is it not connecting?
def check(state, title, text="", fix=""):
    return {"state": state, "title": title, "text": text, "fix": fix}


LOCAL = {
    "unseen": ("It was not found on this network", "It may be off, asleep, on another Wi-Fi, or SyncPad is closed there."),
    "silent": ("It does not answer at its last address", "It may be off or asleep, or a firewall there keeps SyncPad out."),
    "refused": ("It is on this network, but SyncPad is not running there", "The computer answers, SyncPad does not."),
    "hungup": ("It answered and then hung up", "Most often this laptop was forgotten there, or Laptops is turned off there."),
    "other": ("Something else answers at its address", "Another program or device has that address now."),
    "network": ("This laptop could not reach that network", "Windows had no way to its last address."),
}


def diagnose_laptop(f):
    """The checks for a paired laptop, in the order they matter. f: the facts, see Hub.facts()."""
    n, out = f["name"], []
    if f["connected"]:
        way = {"cable": "over the cable", "lan": "over the local network", "internet": "over the internet"}.get(f["via"], "")
        out.append(check("ok", f"{n} is connected {way}".strip(), f"{f['rtt']} ms delay" if f["rtt"] is not None else ""))
        if f["via"] == "internet":
            out.append(check("bad", "It goes through a relay", "The two networks do not allow a direct path, so pictures and files are slow.",
                             "Use the same Wi-Fi, a cable, or a phone hotspot on one side.") if f["relay"] else check("ok", "It has a direct path"))
        return out
    if not f["enabled"]:
        return [check("bad", "Using other laptops is turned off here", "", "Pair it again, or turn Laptops on.")]
    if f["stopped"]:
        return [check("bad", "You disconnected it", f"SyncPad does not look for {n} until you say so.", "Press Connect.")]
    out.append(check("ok" if f["network"] else "bad", "This laptop is on a network" if f["network"] else "This laptop is on no network", "",
                     "" if f["network"] else "Connect to Wi-Fi or plug in a cable."))
    tried = f["tried"]
    local = next((k for k in ("refused", "hungup", "other", "silent", "network", "unseen") if k in tried.values()), None)
    if local:
        title, text = LOCAL[local]
        out.append(check("bad", title, text, {
            "refused": f"Open SyncPad on {n}.", "hungup": f"On {n}, open SyncPad and look under Laptops. If this laptop is not there, pair again.",
            "other": f"Open SyncPad on {n}. It is found again by itself."}.get(local, f"Wake {n}, open SyncPad there, and use the same Wi-Fi.")))
    else:
        out.append(check("unknown", "Still looking on this network", "Try again in a few seconds."))
    if not f["remote_here"]:
        out.append(check("bad", "This laptop is not reachable from other networks", "", "Settings: turn on “Reachable from other networks”."))
    elif not f["allowed_here"]:
        out.append(check("bad", f"The internet is not allowed for {n} here", "So it is only looked for nearby.", "Laptops, Options: turn on “Connect over the internet”, there too."))
    elif not f["known_far"]:
        out.append(check("bad", f"{n} has not told its internet address yet", "", "Connect once on the same Wi-Fi, or pair again with a code."))
    elif not f["online"]:
        out.append(check("bad", "This laptop is not online yet", "The internet or the relay does not answer.", "Check the internet connection here."))
    elif f["far"] == "hungup":
        out.append(check("bad", f"{n} was reached over the internet but said no", "", f"On {n}: Laptops, Options, turn on “Connect over the internet”."))
    elif f["far"]:
        out.append(check("bad", f"{n} was not found over the internet", "It is off, asleep or offline, or SyncPad is closed there.",
                         f"Open SyncPad on {n} and check “Reachable from other networks” in its Settings."))
    else:
        out.append(check("unknown", "Still looking over the internet"))
    return out


def diagnose_phone(f):
    n = f["name"]
    if f["connected"]:
        return [check("ok", f"{n} is connected", " · ".join(x for x in (f["via"], f"{f['rtt']} ms delay" if f["rtt"] is not None else "") if x))]
    out = [check("ok" if f["network"] else "bad", "This laptop is on a network" if f["network"] else "This laptop is on no network", "",
                 "" if f["network"] else "Connect to Wi-Fi, or use a cable.")]
    if f["firewall"] == "blocked":
        out.append(check("bad", "Windows keeps other devices out", "A firewall rule blocks SyncPad.", "Windows Security, Firewall: allow SyncPad."))
    out.append(check("bad", f"{n} has not called this laptop", f"The phone always starts the connection. Last seen: {f['last'] or 'never'}.", f"Open SyncPad on {n}, and use the same Wi-Fi if you can."))
    out.append({"ready": check("ok", "A phone is on the cable", "Open SyncPad on it."), "waiting": check("bad", "The phone on the cable waits for you", "", "Tap Allow on the phone.")}
               .get(f["usb"], check("unknown", "No phone on a cable")))
    out.append(check("ok", "This laptop can be found from other networks") if f["online"] else
               check("bad", "This laptop can't be found from other networks", "" if f["remote_here"] else "It is turned off in Settings.",
                     "Check the internet connection here." if f["remote_here"] else "Settings: turn on “Reachable from other networks”."))
    return out


def report(name, checks, version=""):
    """For the clipboard: no addresses, no keys."""
    mark = {"ok": "OK  ", "bad": "NO  ", "unknown": "?   "}
    lines = [f"SyncPad {version}: {name}", time.strftime("%Y-%m-%d %H:%M")]
    for c in checks:
        lines.append(mark[c["state"]] + c["title"] + (f". {c['text']}" if c["text"] else "") + (f" -> {c['fix']}" if c["fix"] else ""))
    return "\n".join(lines)


# ======================================================================== all of it, for the window
class Hub:
    ACTIONS = ("send", "clip", "view", "screen", "folder", "speed", "pause", "p2p", "code")
    FIRST = ("send", "clip", "view", "screen")
    WORDS = {"start": "started using this laptop", "end": "stopped using this laptop", "look": "opened this screen", "looked": "closed this screen"}

    def __init__(self, app, clock=time.time):
        self.app, self.config, self.server, self.clock = app, app.config, app.server, clock
        self.log = Activity(Path(app.config.folder) / "activity.jsonl")
        self.leases = Leases(app.config, self._apply, clock)
        self.here = {}                # device hex -> {"name", "via", "gone"}
        self.first = True
        self.moved = {}               # id(transfer) -> its state
        self.power, self._power_at = battery(), 0.0
        self._said = None
        self._seen = None
        self._notes = []
        link = getattr(app.server, "link", None)
        self.link = link
        if link is not None:
            link.power = self.power or {}
            link.target.audit.on_entry = self._notes.append

    # ---- what the app does for it
    def _apply(self, device, perms):
        if self.link is not None:
            self.link.set_permissions(device, **perms)
        else:
            self.config.set_host_perms(device, **perms)

    # ---- the pump
    def tick(self):
        """Returns True when the page has something new to show."""
        now = self.clock()
        self._battery(now)
        self._devices(now)
        self._files()
        while self._notes:
            self._note(self._notes.pop(0))
        for d in self.leases.due({bytes.fromhex(k) for k, v in self.here.items() if v["gone"] is None}):
            name = self.config.devices.get(d, {}).get("name", "A laptop")
            self.log.add("perm", "temporary permissions ended", d.hex(), name)
            self.app.say(f"{name}: temporary permissions ended")
            self.app.dirty.add("link")
        s = self.state()
        new, self._seen = s != self._seen, s
        return new

    def _battery(self, now):
        if now - self._power_at < 60:
            return
        self._power_at, self.power = now, battery()
        if self.link is not None and self.power != self._said:
            self._said = self.power
            self.link.tell_power(self.power or {})

    def _live(self):
        out = {}
        for s in self.server.all_sessions():
            out[s.device_id.hex()] = (s.model, s.via)
        for p in list(self.app.peers.values()):
            if p.status in ("connected", "control", "locked"):
                out[p.id] = (p.name, {"cable": "Cable", "lan": "Wi-Fi", "internet": "Internet"}.get(p.via, ""))
        return out

    def _devices(self, now):
        live = self._live()
        for k, (name, via) in live.items():
            old = self.here.get(k)
            if old is None and not self.first:
                self.log.add("on", "connected" + (f" over {via}" if via else ""), k, name)
            self.here[k] = {"name": name, "via": via or (old or {}).get("via", ""), "gone": None}
        for k, v in list(self.here.items()):
            if k in live:
                continue
            if v["gone"] is None:
                v["gone"] = now
            elif now - v["gone"] >= GRACE:
                self.log.add("off", "disconnected", k, v["name"], at=v["gone"])
                if now - v["gone"] >= SESSION_GRACE or bytes.fromhex(k) not in self.leases.all:
                    del self.here[k]
        self.first = False

    def _files(self):
        seen = {}
        for t in list(self.server.transfers):
            seen[id(t)] = t.state
            if t.state in ("done", "failed") and self.moved.get(id(t)) != t.state:
                d = t.peer or t.phone
                name = self.config.devices.get(d, {}).get("name", "") if d else ""
                self.log.add("file" if t.state == "done" else "bad", f"{t.name} {'sent' if t.to_phone else 'received'}" if t.state == "done"
                             else f"{t.name} not {'sent' if t.to_phone else 'received'}{': ' + t.note if t.note else ''}", d.hex() if d else "", name)
        self.moved = seen

    def _note(self, e):
        words = self.WORDS.get(e.get("event"))
        if words:
            self.log.add("use", words, e.get("peer", ""), e.get("name", ""))

    # ---- for the page
    def rtt(self, k):
        p = self.app.peers.get(k)
        return round(p.rtt_ms) if p is not None and p.rtt_ms is not None else None

    def state(self):
        dev = {}
        for s in self.server.all_sessions():
            dev[s.device_id.hex()] = dict(getattr(s, "health", {}))
        for k, p in list(self.app.peers.items()):
            d = bytes.fromhex(k) if _hex(k) else b""
            h = health_of(self.link.power_of(d)) if self.link is not None and d and p.status not in ("offline", "searching") else {}
            h.pop("rtt", None)
            dev[k] = {**h, "lease": self.leases.state(d)}
            r = self.rtt(k)
            if r is not None and p.status not in ("offline", "searching"):
                dev[k]["rtt"] = max(1, r if r < 20 else round(r / 5) * 5)       # steady enough to read
        return {"self": self.power, "dev": dev, "log": self.log.version, "actions": self.actions(), "relay": self._relay()}

    def _relay(self):
        """Ids of the laptops that are reached through a relay now."""
        fn, out = getattr(self.link, "relayed", None), []
        for k, p in list(self.app.peers.items()):
            r = self.config.devices.get(bytes.fromhex(k), {}).get("remote") if _hex(k) else ""
            if fn and r and p.via == "internet" and fn(r):
                out.append(k)
        return out

    def actions(self):
        a = self.config.settings.get("quick_actions")
        return [x for x in a if x in self.ACTIONS][:6] if isinstance(a, list) else list(self.FIRST)

    def set_actions(self, names):
        self.config.settings["quick_actions"] = list(dict.fromkeys(str(x) for x in names if x in self.ACTIONS))[:6]
        self.config.save()

    def lease(self, pid, how):
        d = bytes.fromhex(pid)
        if how not in DURATIONS or not self.leases.begin(d, how):
            return False
        name = self.config.devices[d].get("name", "")
        self.log.add("perm", {"always": "permissions kept for good", "session": "allowed until it disconnects", "hour": "allowed for 1 hour"}[how], pid, name)
        return True

    # ---- diagnosis
    def facts(self, pid):
        from .config import local_ips
        d = bytes.fromhex(pid)
        rec, s = self.config.devices.get(d), self.config.settings
        if rec is None:
            return None
        r = self.server.remote
        f = {"name": rec.get("name", "It"), "network": bool(local_ips()), "remote_here": bool(s.get("remote", True)), "online": bool(r and r.online and s.get("remote", True))}
        if rec.get("kind") == "host":
            p, c = self.app.peers.get(pid), self.link.controllers.get(d) if self.link is not None else None
            tried = dict(getattr(c, "tried", {}))
            net = getattr(self.link, "net", None)
            f.update(connected=bool(p and p.status not in ("offline", "searching")), via=p.via if p else "", rtt=self.rtt(pid), relay=pid in self._relay(),
                     enabled=bool(s.get("link_enabled")), stopped=c is None, tried={k: v for k, v in tried.items() if k != "internet"}, far=tried.get("internet"),
                     allowed_here=bool(rec.get("perms", {}).get("internet")), known_far=bool(rec.get("remote")))
            f["network"] = f["network"] or bool(net and net.cables())
        else:
            from . import netif
            live = next((x for x in self.server.all_sessions() if x.device_id == d), None)
            last = rec.get("seen", 0)
            f.update(connected=live is not None, via=live.via if live else "", rtt=getattr(live, "health", {}).get("rtt") if live else None,
                     firewall=netif.firewall(port=self.server.port), usb=self.app.status_state().get("usb"),
                     last=time.strftime("%d %b, %H:%M", time.localtime(last)) if last else "")
        return f

    def diagnose(self, pid):
        f = self.facts(pid) if _hex(pid) else None
        if f is None:
            return None
        host = "tried" in f
        checks = (diagnose_laptop if host else diagnose_phone)(f)
        return {"id": pid, "name": f["name"], "ok": f["connected"], "checks": checks}

    def look_again(self, pid):
        c = self.link.controllers.get(bytes.fromhex(pid)) if self.link is not None and _hex(pid) else None
        if c is not None:
            c.tried.clear()
            c.net_changed()


def _hex(s):
    try:
        return bool(bytes.fromhex(s))
    except (ValueError, TypeError):
        return False


class PageApi:
    """The page's calls. WebApp's Api has these too."""

    def hub_diagnose(self, pid, again=False):
        h = self._app.hub
        if again:
            h.look_again(str(pid))
        return h.diagnose(str(pid))

    def hub_report(self, pid):
        from . import __version__, winclip
        r = self._app.hub.diagnose(str(pid))
        return bool(r and winclip.set_text(report(r["name"], r["checks"], __version__)))

    def hub_activity(self):
        return self._app.hub.log.read(300)

    def hub_clear(self):
        return self._app.hub.log.clear()

    def hub_actions(self, names):
        self._app.hub.set_actions(list(names))

    def hub_lease(self, pid, how):
        ok = self._app.hub.lease(str(pid), str(how))
        self._app.dirty.add("link")
        return ok
