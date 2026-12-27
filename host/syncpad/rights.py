"""What each phone may do on this laptop. One place decides, for every message, channel and file request.

Per phone and right: "yes" (by itself), "ask" (somebody at this laptop is asked first) or "no". A phone that pairs asks for
everything but the clipboard. Phones paired before 0.16 have no entry and keep what they could do. A yes "for now" is kept
in memory only and ends when the phone has been away for five minutes, or SyncPad ends.

Taking a right away works at once: what is held down is let go, the screen and file channels close. The question is asked in a
Windows dialog here (asking.py). A phone that may control the laptop can do whatever its person can, so also answer it.
"""
from __future__ import annotations

import json
import threading
import time

KEYS = ("control", "view", "files", "clip")
LEVELS = {"control": ("yes", "ask", "no"), "view": ("yes", "ask", "no"), "files": ("yes", "ask", "no"), "clip": ("yes", "no")}
NEW = {"control": "ask", "view": "ask", "files": "ask", "clip": "yes"}       # a phone that has just paired
OLD = dict.fromkeys(KEYS, "yes")                                             # paired before there were rights
WORDS = {"control": "use the mouse and keyboard of this laptop", "view": "see this laptop's screen", "files": "open this laptop's files",
         "clip": "use this laptop's clipboard"}
AWAY = 300                  # seconds after which a yes "for now" is over
REFUSED = 600               # after a no, that phone's use alone does not raise the question again
AGAIN = 20                  # but its person can ask for it, this often
NOTICE = 8                  # older apps are told in words, not with every movement


def clean(can) -> dict | None:
    """What the settings file says, or None for a phone from before. Anything odd counts as the careful answer."""
    if can is None:
        return None
    can = can if isinstance(can, dict) else {}
    return {k: can[k] if can.get(k) in LEVELS[k] else ("ask" if "ask" in LEVELS[k] else "no") for k in KEYS}


class Rights:
    def __init__(self, server):
        self.server, self.config = server, server.config
        self.lock = threading.RLock()
        self.now: dict[bytes, set] = {}             # allowed for now
        self.left: dict[bytes, float] = {}          # when its last connection ended
        self.asked: dict[tuple, float] = {}         # (phone, right) -> not again before
        self.open: list[tuple] = []                 # questions nobody has answered: (phone, rights)
        self.channels: list[tuple] = []             # (phone, right, channel) that end with the right
        self.told: dict[bytes, float] = {}
        self.on_ask = None                          # fn(device, name, keys): shows it; answer() brings the result
        self.on_change = lambda: None

    # ---- what holds
    def level(self, device, key) -> str:
        rec = self.config.devices.get(device)
        if rec is None or rec.get("kind") == "host" or key not in KEYS:
            return "no"
        can = rec.get("can")
        return OLD[key] if can is None else can.get(key, "no")

    def allows(self, device, key) -> bool:
        level = self.level(device, key)
        if level != "ask":
            return level == "yes"
        if key not in self.now.get(device, ()):
            return False
        left = self.left.get(device)
        return left is None or time.monotonic() - left <= AWAY

    def of(self, device) -> dict:
        return {k: self.level(device, k) for k in KEYS}

    def state(self, device) -> dict:
        """For the phone and the page: every level, and what is allowed for now."""
        return {**self.of(device), "now": [k for k in KEYS if self.level(device, k) == "ask" and self.allows(device, k)]}

    # ---- a phone wants something
    def want(self, session, key, ask=True) -> bool:
        """Whether session may do that now. If not, the phone hears why, and with "ask" the person here is asked."""
        if self.allows(session.device_id, key):
            return True
        if ask and self.level(session.device_id, key) == "ask":
            self.ask(session.device_id, (key,))
        if ask:
            self._tell_no(session, key)
        return False

    def _tell_no(self, session, key):
        now = time.monotonic()
        if session.can or now - self.told.get(session.device_id, -NOTICE) < NOTICE:
            return                              # its app shows the levels it was told
        self.told[session.device_id] = now
        session.send(t="notice", s=self._why(session.device_id, key))

    def _why(self, device, key) -> str:
        if any(d == device and key in ks for d, ks in list(self.open)):
            return "Answer the question on the laptop first"
        if self.level(device, key) == "ask":
            return "Unlock the laptop first, then ask again" if self.locked() else "This phone may not do that yet. Open SyncPad on the laptop, then Phones"
        return "This phone is not allowed to do that. Change it on the laptop: SyncPad, Phones"

    def ask(self, device, keys, again=False) -> bool:
        """Puts the question here, unless it is open already or was answered with no a while ago."""
        with self.lock:
            now = time.monotonic()
            keys = tuple(k for k in keys if self.level(device, k) == "ask" and not self.allows(device, k))
            if not keys or self.on_ask is None:
                return False
            if any(d == device and set(keys) & set(ks) for d, ks in self.open):
                return False
            if any(now < self.asked.get((device, k), 0) - (REFUSED - AGAIN if again else 0) for k in keys):
                return False
            if self.locked():
                return False
            self.open.append((device, keys))
            name = self.config.devices.get(device, {}).get("name", "")
        try:
            self.on_ask(device, name, keys)
        except Exception:                           # nobody sees it, so it must not count as open for ever
            self.answer(device, keys, "late")
            return False
        return True

    def locked(self) -> bool:
        """Nobody can answer on the lock screen, and the question must not wait behind it."""
        try:
            return bool(self.server.session_locked())
        except Exception:
            return False

    def stands(self, device, keys) -> bool:
        """Whether that question is still worth an answer."""
        return (device, tuple(keys)) in self.open and any(self.level(device, k) == "ask" and not self.allows(device, k) for k in keys)

    def answer(self, device, keys, how):
        """how: "always", "now", "late" when nobody was there, or anything else for no. Only for a question that was put."""
        with self.lock:
            if (device, tuple(keys)) not in self.open:
                return False
            self.open.remove((device, tuple(keys)))
            if device not in self.config.devices:       # forgotten meanwhile
                return False
            if how == "now":
                self.now.setdefault(device, set()).update(k for k in keys if self.level(device, k) == "ask")
                self.left.pop(device, None) if self._here(device) else self.left.setdefault(device, time.monotonic())
            elif how != "always":
                for k in keys:
                    self.asked[device, k] = time.monotonic() + (REFUSED - AGAIN if how == "late" else REFUSED)
        if how == "always":
            for k in keys:
                if self.level(device, k) == "ask":      # not over a "never" that was set meanwhile
                    self.set(device, k, "yes")
        else:
            self.tell(device)
            self.on_change()
        return True

    # ---- the person here decides
    def set(self, device, key, level) -> bool:
        if key not in KEYS or level not in LEVELS[key]:
            return False
        kept = True
        try:
            if not self.config.set_can(device, key, level):
                return False
        except OSError:                             # not on the disk, but it holds from now on: what is going on ends all the same
            kept = False
        with self.lock:
            self.now.get(device, set()).discard(key)
            self.asked.pop((device, key), None)
            if level != "ask":
                self.open = [(d, ks) for d, ks in self.open if not (d == device and key in ks and len(ks) == 1)]
        if level != "yes":
            self.end(device, key)
        self.tell(device)
        self.on_change()
        return kept

    def end(self, device, key):
        """Ends what is going on under that right."""
        if key == "control":
            for s in self.server.all_sessions():
                if s.device_id == device:
                    s.let_go()
        elif key == "clip":
            for s in self.server.all_sessions():
                if s.device_id == device:
                    s.hist_open = False
        with self.lock:
            mine = [c for c in self.channels if c[0] == device and c[1] == key]
        for _, _, ch in mine:
            ch.close()

    def forget(self, device):
        for k in KEYS:
            self.end(device, k)
        with self.lock:
            for d in (self.now, self.left, self.told):
                d.pop(device, None)
            self.asked = {k: v for k, v in self.asked.items() if k[0] != device}
            self.open = [o for o in self.open if o[0] != device]

    # ---- connections
    def _here(self, device):
        """In use, that is: a phone that only rests with SyncPad closed is away."""
        return any(s.device_id == device and not s.closed and not s.quiet for s in self.server.all_sessions())

    def came(self, device):
        over = self._over(device)           # not under the lock: letting go needs the connection's own
        with self.lock:
            self.left.pop(device, None)
        if over:
            self.tell(device)

    def gone(self, device):
        with self.lock:
            if self._here(device):
                return
            self.left[device] = time.monotonic()
            if self.now.get(device):
                t = threading.Timer(AWAY + 1, self._over, (device,))
                t.daemon = True
                t.start()

    def _over(self, device) -> bool:
        """Away for too long: what was allowed for now ends, also a picture that still runs."""
        with self.lock:
            left = self.left.get(device)
            if left is None or time.monotonic() - left <= AWAY:
                return False
            keys = [k for k in self.now.pop(device, ()) if self.level(device, k) == "ask"]
        for k in keys:
            self.end(device, k)
        if keys:
            self.on_change()
        return bool(keys)

    def paired(self, device):
        """Somebody at this laptop just showed that phone the code, so this is the moment to ask about all of it."""
        self.ask(device, ("control", "view", "files"))

    def tell(self, device):
        for s in self.server.all_sessions():
            if s.device_id == device and s.can:
                s.send(t="can", **self.state(device))

    def told_by(self, session, m):
        """{"t": "can", "ask": right}: the person at the phone would like to be allowed."""
        k = m.get("ask")
        if k in KEYS and not self.ask(session.device_id, (k,), again=True) and not self.allows(session.device_id, k):
            session.send(t="notice", s=self._why(session.device_id, k))

    # ---- channels
    def enter(self, device, key, ch) -> str:
        """"" when the channel may go on; it is closed when the right ends. Otherwise why not."""
        with self.lock:
            if self.allows(device, key):
                self.channels.append((device, key, ch))
                return ""
        level = self.level(device, key)
        if level == "ask":
            self.ask(device, (key,))
        return level

    def leave(self, ch):
        with self.lock:
            self.channels = [c for c in self.channels if c[2] is not ch]


def refuse(ch, why, new):
    """Older apps try again at once, so they wait a little for this answer."""
    if not new:
        time.sleep(1.5)
    ch.send(json.dumps({"t": "refused", "why": why}).encode())
