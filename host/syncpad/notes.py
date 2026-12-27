"""What a phone shows of itself here: its notifications, with answers to them, and its newest photos.

The phone decides. It sends nothing until its person switched that on for this laptop, and then only while the panel beside
the Start menu is on here ("want"). Everything is kept in memory only and is gone with SyncPad; none of it is written to a
log. All of it comes from another device, so every field is checked and cut to size. See docs/PROTOCOL.md, "Notifications and photos".
"""
import base64
import binascii
import re
import threading
import time
import unicodedata
from collections import OrderedDict

MOST = 60                   # notifications of one phone
LINES = 8                   # of one conversation
SHOTS = 12                  # newest photos
PICTURE = 40_000            # bytes of an icon or a small photo
WAIT = 90                   # seconds in which a photo that was asked for is opened when it arrives
KEY = re.compile(r"[0-9a-f]{16}")
BAD = (ValueError, TypeError, KeyError, AttributeError, OverflowError)


def clean(text, limit, lines=False):
    """Without characters that hide or reorder text: it was written by somebody else."""
    keep = "\n" if lines else ""
    out = "".join(c if c in keep or unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Zl", "Zp") or c == "\u200d" else " " for c in str(text or "")[:limit * 2])
    return (out if lines else " ".join(out.split())).strip()[:limit]


def _key(v):
    if not isinstance(v, str) or not KEY.fullmatch(v):
        raise ValueError("not a key")
    return v


def _picture(v):
    raw = base64.b64decode(v if isinstance(v, str) and len(v) < PICTURE * 4 // 3 + 8 else "", validate=True)
    if not raw or len(raw) > PICTURE:
        raise ValueError("no picture")
    return raw


class Note:
    """One notification. A conversation is one of these, with its last lines."""

    def __init__(self, m):
        self.key = _key(m["k"])
        self.app = clean(m.get("app"), 40) or "App"
        self.title = clean(m.get("ti"), 120)
        self.text = clean(m.get("tx"), 1500, True)
        self.kind = m.get("kind") if m.get("kind") in ("msg", "call") else "other"
        self.at = time.time() - min(max(float(m.get("ago", 0)), 0), 30 * 86400)
        self.icon = m["ic"] if isinstance(m.get("ic"), str) and KEY.fullmatch(m["ic"]) else ""
        self.reply = m.get("re") in (1, True)
        self.acts = [clean(a, 30) for a in (m.get("ac") or [])[:3]]
        self.lines = [(clean(who, 40), clean(text, 600, True)) for who, text in (m.get("li") or [])[-LINES:]]
        self.sent = []                  # what was answered from here and has not come back yet
        self.quiet = m.get("q") in (1, True)        # the phone made no sound for it


class Phone:
    """One phone's state here. Replaced as a whole when the phone starts over."""

    def __init__(self):
        self.on = self.photos = False   # what its person allows
        self.known = False              # it has said so
        self.notes: OrderedDict[str, Note] = OrderedDict()
        self.icons: dict[str, bytes] = {}
        self.shots: list[dict] = []
        self.small: dict[str, bytes] = {}
        self.ringing = False

    def rows(self):
        """Calls first, then the newest."""
        return sorted(self.notes.values(), key=lambda n: (n.kind != "call", -n.at))


class Notes:
    def __init__(self, server):
        self.server = server
        self.lock = threading.RLock()
        self.phones: dict[bytes, Phone] = {}
        self.wanted = False
        self.on_change = lambda: None
        self.on_new = lambda device, note: None         # something that made a sound on the phone
        self.open = lambda path: None
        self._asked: dict[tuple, float] = {}

    # ---- which phone
    def live(self):
        return [s for s in self.server.all_sessions() if s.notes and not s.closed]

    def session(self, device=None):
        """That phone, or the one that is here the longest."""
        return next((s for s in self.live() if device is None or s.device_id == device), None)

    def of(self, device) -> Phone:
        with self.lock:
            return self.phones.get(device) or Phone()

    def forget(self, device):
        with self.lock:
            self.phones.pop(device, None)
        self.on_change()

    # ---- to the phone
    def want(self, on):
        self.wanted = on
        if not on:
            with self.lock:
                self.phones.clear()
        for s in self.live():
            s.send(t="note", op="want", on=on)
        self.on_change()

    def joined(self, s):
        if s.notes and self.wanted:
            s.send(t="note", op="want", on=True)

    def say(self, device, op, **more):
        s = self.session(device)
        if s is None:
            return False
        s.send(t="note", op=op, **more)
        return True

    def reply(self, device, key, text):
        text = clean(text, 2000, True)
        with self.lock:
            n = self.of(device).notes.get(key)
            if not text or n is None or not n.reply:
                return False
            n.sent.append(text)
        ok = self.say(device, "reply", k=key, s=text)
        self.on_change()
        return ok

    def act(self, device, key, i):
        with self.lock:
            n = self.of(device).notes.get(key)
            if n is None or not 0 <= i < len(n.acts):
                return False
        return self.say(device, "act", k=key, i=i)

    def dismiss(self, device, key):
        with self.lock:
            self.of(device).notes.pop(key, None)
        self.on_change()
        return self.say(device, "dismiss", k=key)

    def clear(self, device):
        with self.lock:
            p = self.of(device)
            for k in [k for k, n in p.notes.items() if n.kind != "call"]:
                del p.notes[k]
        self.on_change()
        return self.say(device, "clear")

    def photo(self, device, pid):
        """The phone sends it like any file; it is opened when it is here."""
        if not any(x["id"] == pid for x in self.of(device).shots):
            return False
        self._asked[device, pid] = time.monotonic()
        return self.say(device, "photo", id=pid)

    def arrived(self, device, pid, path):
        """A file came that the phone calls the photo pid. Only one that was asked for here is opened."""
        at = self._asked.pop((device, str(pid)), None)
        if at is not None and time.monotonic() - at < WAIT:
            self.open(path)

    # ---- from the phone
    def told(self, s, m):
        if not s.notes or not self.wanted:
            return
        ask = []
        try:
            new = self._told(s, m, ask)
        except (*BAD, binascii.Error):
            return                          # one that makes no sense is left out
        if m.get("op") == "failed" and ask:
            self.server.on_alert("The phone could not send that answer. Open the app there")
            ask = []
        for q in ask:                       # without the lock: a phone that does not read would hold up everybody who needs it
            s.send(t="note", **q)
        self.on_change()
        if new is not None:
            self.on_new(s.device_id, new)

    def _told(self, s, m, ask):
        op = m.get("op")
        with self.lock:
            p = self.phones.setdefault(s.device_id, Phone())
            if op == "on":                  # what its person allows; everything there is follows
                p = self.phones[s.device_id] = Phone()
                p.known, p.on, p.photos = True, m.get("on") is True, m.get("photos") is True
            elif op == "add" and p.on:
                n = Note(m)
                old = p.notes.pop(n.key, None)
                p.notes[n.key] = n
                while len(p.notes) > MOST:
                    p.notes.popitem(last=False)
                if n.icon and n.icon not in p.icons:
                    ask.append({"op": "icon", "h": n.icon})
                fresh = m.get("new") in (1, True) and not n.quiet
                return n if fresh and (old is None or old.text != n.text or old.lines != n.lines) else None
            elif op == "failed":
                n = p.notes.get(_key(m.get("k")))
                if n is None or not n.sent:
                    return None
                n.sent.clear()                  # it stood there as if it had gone out
                ask.append(True)
            elif op == "gone":
                p.notes.pop(_key(m["k"]), None)
            elif op == "icon":
                if len(p.icons) < 80:
                    p.icons[_key(m["h"])] = _picture(m["d"])
            elif op == "photos" and p.photos:
                p.shots = [{"id": _key(x["id"]), "at": time.time() - max(float(x.get("ago", 0)), 0)} for x in m["l"][:SHOTS]]
                ids = {x["id"] for x in p.shots}
                p.small = {k: v for k, v in p.small.items() if k in ids}
                for i in ids - set(p.small):
                    ask.append({"op": "thumb", "id": i})
            elif op == "thumb":
                if any(x["id"] == m["id"] for x in p.shots):
                    p.small[_key(m["id"])] = _picture(m["d"])
            elif op == "ring":
                p.ringing = m.get("on") is True
        return None
