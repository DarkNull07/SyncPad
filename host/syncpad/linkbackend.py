"""The real backend behind the Laptops tab: linkui.LinkBackend on top of link.Link.

It also drives the input layer (linkinput) and the on-screen overlays:

    linkinput events -> edge spans from layout.Arrangement -> layout.cross() -> Link.enter_at()
    Link.feed() while controlling; panic, hotkeys and the watchdog come from the input layer
    return edges on the target come from the same arrangement (sent as L_LAYOUT) and land
    back through layout.cross() on this laptop, or chain on to a third laptop.

Everything that touches Tk happens on the Tk thread: overlay calls are queued, and tkcall wakes that
thread for them once attach_ui() ran. Without a UI (tests, console) they are dropped.
"""
from __future__ import annotations

import ctypes
import inspect
import queue
import threading
import time
from dataclasses import asdict

from . import viewers, wire
from .layout import Arrangement, Laptop, Monitor, enumerate_monitors
from .linkui import CONNECTED, CONTROL, LOCKED, OFFLINE, SEARCHING, LinkEvent, PeerInfo

LOCAL = "local"                  # the arrangement's id for this laptop (linkui uses the same)
STATES = {"offline": OFFLINE, "searching": SEARCHING, "connected": CONNECTED, "controlling": CONTROL,
          "locked": LOCKED}
SIDE = {"left": wire.EDGE_LEFT, "right": wire.EDGE_RIGHT, "top": wire.EDGE_TOP, "bottom": wire.EDGE_BOTTOM}
SIDE_NAME = {v: k for k, v in SIDE.items()}
PANIC_SC = {0x1D, 0x38, 0x01}    # Ctrl, Alt, Esc (left or right: E0 bit masked off)
PANIC_MS = 600
GLOW_PX = 48                     # the edge glow starts this close to a shared edge


def edge_coord(m: Monitor, side: str) -> int:
    return {"left": m.x, "right": m.x + m.w - 1, "top": m.y, "bottom": m.y + m.h - 1}[side]


def monitor_of(d) -> Monitor | None:
    try:
        return Monitor(**{k: v for k, v in d.items() if k in Monitor.__dataclass_fields__})
    except (TypeError, AttributeError):
        return None


def _cursor():
    try:
        pt = (ctypes.c_long * 2)()
        if ctypes.windll.user32.GetCursorPos(pt):
            return pt[0], pt[1]
    except (OSError, AttributeError):
        pass
    return None


def _set_cursor(x, y):
    try:
        ctypes.windll.user32.SetCursorPos(int(x), int(y))
    except (OSError, AttributeError):
        pass


def _buttons_down():
    """A mouse button is held on this laptop."""
    try:
        return any(ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000 for vk in (1, 2, 4))
    except (OSError, AttributeError):
        return False


ASK_TIMEOUT = 60.0


class FileAsk:
    """One "may these files come in?" question; answer() from the UI, wait() on LinkClip's thread."""

    def __init__(self, offer):
        self.offer = offer
        files = offer.get("files") or []
        self.names = [str(f.get("name", "")) for f in files if isinstance(f, dict)]
        self.size = int(offer.get("size", 0) or 0)
        self._done = threading.Event()
        self.ok = False

    def answer(self, ok):
        if not self._done.is_set():
            self.ok = bool(ok)
            self._done.set()

    def wait(self, timeout):
        self._done.wait(timeout)
        self.answer(False)                 # unanswered counts as no
        return self.ok

    def summary(self):
        n = len(self.names)
        what = self.names[0] if n == 1 else f"{n} files" if n else "Files"
        mb = self.size / 1e6
        return what + (f" ({mb:.1f} MB)" if mb >= 0.1 else "")


class AskHook:
    """LinkBackend.clip: the window (webapp) sets on_ask(peer_id, offer, timeout) -> bool to answer
    "may these files come in?" itself; left None, the tkinter window's toast (LinkEvent "ask") asks."""

    def __init__(self):
        self.on_ask = None


class LinkBackend:
    """linkui.LinkBackend for a running link.Link.

    input_factory: () -> object with linkinput's API (start, stop, poll, capture, set_edges,
    set_hotkeys); None turns input off (the default in tests). monitors: () -> [Monitor].
    """

    def __init__(self, link, input_factory=None, monitors=enumerate_monitors, cursor=_cursor,
                 set_cursor=_set_cursor, buttons=_buttons_down):
        self.link, self.config = link, link.config
        self._buttons = buttons
        self.settings = self.config.settings
        self.cb = lambda e: None
        self.input_factory, self._monitors, self._cursor, self._set_cursor = input_factory, monitors, cursor, set_cursor
        self.arr: Arrangement | None = None
        self.edges = {}              # input edge id -> (monitor id, side, from px, to px), on this laptop
        self.returns = {}            # peer hex -> [(monitor id, side, from px, to px)] on that laptop
        self.found = {}              # peer hex -> discovery record
        self.stopped = set()         # peers the person disconnected
        self._pending_perms = {}     # B: request id -> perms chosen when its person accepted
        self._requests = {}
        self._pairs = {}             # peer hex -> cancel Event
        self.remote = None           # remote.Remote, for pairing with a laptop on another network
        self._code = None            # the code on screen here: {code, until, meeting}
        self._code_intent = None     # what that code is for, "share" or "view"
        self._typing = None          # cancel Event of a code typed here
        self._discovering = threading.Event()
        self.windows = {}            # peer hex -> its open "View and control" window (None while it opens)
        self._refused = set()        # peers that did not allow their screen to be seen
        self.source = None
        self._poller = None
        self._run = False
        self._held = set()
        self._panic_t = None
        self.ui_q: queue.Queue = queue.Queue()
        self.overlays = None
        self.root = None
        self._caller = None          # tkcall.TkCall on self.root
        self._ring = False           # the panic ring is being drawn
        self._pill = False           # the overlays were told that another laptop is controlled
        self._glow_on = threading.Event()    # the edges or who is in control changed: _glow_loop looks again
        self._glow_told = {}         # input edge id -> the distance its glow last heard
        link.on_status = self._on_status
        link.on_target = self._on_target
        link.on_notice = self.notice
        link.on_pair_request = self._on_request
        link.pairing.on_cancel = self._on_request_gone
        link.pairing.on_code_dead = lambda: self._code_over("tries")
        link.pairing.on_code_lost = lambda: self._code_over("lost")
        link.on_paired = self._on_paired
        link.on_hello = self._on_hello
        link.on_returned = self._on_returned
        if self.settings.get("link_paused"):
            link.paused_until = float("inf")
        self.clip = AskHook()
        link.on_ask = self._ask
        share = self.settings.setdefault("link_share", {})
        for d in self.config.hosts():
            share.setdefault(d.hex(), True)      # paired before there was a choice: they shared
        self._load_layout()

    # ================================================================ lifecycle
    def start(self):
        """Starts the input layer when Link is on and a laptop is paired."""
        self._run = True
        self._input_update()
        threading.Thread(target=self._watch_screens, daemon=True, name="syncpad-link-screens").start()
        return self

    def _watch_screens(self, every=3.0):
        """Docking, a new resolution, another monitor: the shared edges move with it."""
        known = self.local_monitors()
        while self._run:
            time.sleep(every)
            mons = self.local_monitors()
            if mons and mons != known and self.link.current is None:
                known = mons
                self.screens_changed(mons)

    def screens_changed(self, mons):
        if self.arr is not None:
            try:
                name = self.arr.laptop(LOCAL).name
            except KeyError:
                name = "This laptop"
            self.arr.put(Laptop(LOCAL, name, mons, local=True))
        self._edges_update()
        self.link.screens_changed()
        self._emit(LinkEvent("screens", data=mons))

    def stop(self):
        self._run = False
        self._stop_input()
        self.ui(lambda o: o.close())
        self._glow_on.set()

    def attach_ui(self, root, k=1.0):
        """Call from the Tk thread once the window exists: the overlays, and what wakes that thread for them."""
        from .overlay import Overlays
        from .tkcall import TkCall
        if self._caller is not None:
            self._caller.close()
        self.root = root
        try:
            self.overlays = Overlays(root, k)
        except Exception:
            self.overlays = None
        self._ring = False
        self._caller = TkCall(root, self._drain)
        self._push_glows()
        if self.overlays:
            threading.Thread(target=self._glow_loop, args=(root,), daemon=True, name="syncpad-link-glow").start()

    def ui(self, fn):
        """Runs fn(overlays) on the Tk thread, if there is one."""
        if self.root is not None:
            self.ui_q.put(fn)
            c = self._caller
            if c is not None:        # attach_ui() is still at it: the first turn finds this
                c.wake()

    def _drain(self):
        try:
            while True:
                fn = self.ui_q.get_nowait()
                if self.overlays:
                    try:
                        fn(self.overlays)
                    except Exception:
                        pass
        except queue.Empty:
            pass
        if self._panic_t is not None and self.overlays and not self._ring:
            self._ring = True
            self._panic_ring()

    def _panic_ring(self):
        """Fills the ring 60 times a second, only while the keys are held."""
        t = self._panic_t
        try:
            if t is None:
                self._ring = False
                return
            self.overlays.panic(min(1.0, (time.monotonic() - t) * 1000 / PANIC_MS))
            self.root.after(16, self._panic_ring)
        except Exception:
            self._ring = False

    def _glow_loop(self, root):
        """Watches the pointer for the edge glow, on a thread of its own: the Tk thread only hears of changes.
        Rests without shared edges and during control, and looks less often while the pointer lies still."""
        last, moved = None, 0.0
        while self._run and self.root is root:
            if self.link.current is not None or not self.edges:
                self._glow_told = {}
                self._glow_on.wait(1.0 if self.edges else None)      # its end is told too; this is only to be sure
                self._glow_on.clear()
                continue
            at, now = self._cursor(), time.monotonic()
            if at != last:
                last, moved = at, now
            if at is not None:
                try:
                    self._glow_near(*at)
                except Exception:                                    # the edges changed under it: the next look is right
                    pass
            still = now - moved
            time.sleep(0.016 if still < 1 else 0.1 if still < 5 else 0.25)

    def _glow_near(self, x, y):
        told = self._glow_told
        for i, (mid, side, a, z) in list(self.edges.items()):
            m = self._local_monitor(mid)
            if m is None:
                continue
            along = y if side in ("left", "right") else x
            if not a - GLOW_PX <= along <= z + GLOW_PX:
                d = None
            else:
                c = edge_coord(m, side)
                d = abs((x if side in ("left", "right") else y) - c)
            d = d if d is not None and d <= GLOW_PX else None
            if told.get(i, -1) != d:
                told[i] = d
                self.ui(lambda o, i=i, d=d: o.near(i, d))

    def _emit(self, e):
        try:
            self.cb(e)
        except Exception:
            pass

    def notice(self, text):
        """A line for the person: in SyncPad's window, and in the popup unless that window is in use right now."""
        self._emit(LinkEvent("warn", data=text))
        from . import popup
        p = viewers.crowd(self.link).sign()
        if p is not None and not popup.ours_in_front():
            p.notice(text)

    # ================================================================ linkui.LinkBackend
    def set_listener(self, cb):
        self.cb = cb

    def local_monitors(self):
        try:
            return list(self._monitors())
        except Exception:
            return []

    def peers(self):
        return [self._peer(p) for p in self.link.peers()]

    def discover(self):
        if self._discovering.is_set():
            return
        self._discovering.set()

        def run():
            end = time.monotonic() + 30
            while self._discovering.is_set() and time.monotonic() < end:
                try:
                    found = self.link.discover(1.0)
                except OSError:
                    found = []
                for f in found:
                    if f.get("paired"):
                        continue
                    self.found[f["h"]] = f
                    self._emit(LinkEvent("found", PeerInfo(f["h"], f.get("name") or "Laptop", f.get("addr", ""))))
            self._discovering.clear()
        threading.Thread(target=run, daemon=True, name="syncpad-link-discover").start()

    def stop_discover(self):
        self._discovering.clear()

    def start_pair(self, peer_id, intent="share"):
        """Starts pairing on a thread and returns at once with "------". The 6-digit code follows as a
        LinkEvent("sas", peer, code) as soon as both laptops know it; "paired" ends the attempt.
        intent: what the person wants the other laptop for, "share" or "view" (see _paired_for)."""
        f = self.found.get(peer_id)
        if f is None:
            self._emit(LinkEvent("paired", PeerInfo(peer_id, "Laptop"), False))
            return "------"
        cancel = threading.Event()
        self._pairs[peer_id] = cancel

        def sas(code, fp):
            self._emit(LinkEvent("sas", PeerInfo(peer_id, f.get("name") or "Laptop", f.get("addr", "")), code))

        def run():
            from .linkpair import PairError
            ok, why = False, ""
            try:
                self.link.pair_start(f["addr"], f.get("port", wire.TCP_PORT), on_sas=sas, cancel=cancel)
                ok = True
            except (PairError, OSError) as err:
                why = str(err)
            self._pairs.pop(peer_id, None)
            if ok:
                self._paired_for(peer_id, intent)
            p = next((x for x in self.peers() if x.id == peer_id), None) or PeerInfo(peer_id, f.get("name", "Laptop"))
            if why.startswith("Update SyncPad"):
                self._emit(LinkEvent("warn", data=why))
            self._emit(LinkEvent("paired", p, ok))
            self._input_update()
            if ok and intent == "view":
                self.open_window(peer_id)
        threading.Thread(target=run, daemon=True, name="syncpad-link-pair").start()
        return "------"

    def cancel_pair(self, peer_id):
        ev = self._pairs.pop(peer_id, None)
        if ev:
            ev.set()

    # ---- pairing by a typed code, also from another network
    def anywhere(self) -> bool:
        return bool(self.remote and self.remote.id and self.settings.get("remote", True))

    def show_code(self, perms=None, intent=None):
        """This laptop shows a code. It arrives as LinkEvent("code", data={code, seconds, anywhere}) once the
        other laptop can find it; "code_gone" says why it ended (used, time, tries)."""
        self.cancel_code()
        self.set_code_perms(perms)
        self._code_intent = intent
        mine = self._code = {"code": "", "until": 0.0, "meeting": None}

        def run():
            from .linkpair import CODE_TTL, norm_code
            code = self.link.pair_code()
            meeting = self.remote.meet(norm_code(code)) if self.anywhere() else None
            if self._code is not mine:                 # cancelled meanwhile
                if meeting:
                    meeting.close()
                return
            left = self.link.pairing.code_left()
            mine.update(code=code, until=time.time() + left, meeting=meeting)
            self._emit(LinkEvent("code", data={"code": code, "seconds": round(left), "of": CODE_TTL, "anywhere": meeting is not None}))
            while self._code is mine and time.time() < mine["until"]:
                time.sleep(0.25)
            if self._code is mine:
                self._code_over("time")
        threading.Thread(target=run, daemon=True, name="syncpad-link-code").start()

    def set_code_perms(self, perms):
        """What the laptop that types the code may do here."""
        self._pending_perms["code"] = dict(perms or {})

    def cancel_code(self):
        now, self._code = self._code, None
        self.link.pairing.cancel_code()
        if now and now["meeting"]:
            threading.Timer(2, now["meeting"].close).start()       # the last bytes of a pairing still pass through it

    def _code_over(self, why):
        if self._code is not None:
            self.cancel_code()
            self._emit(LinkEvent("code_gone", data=why))

    def type_code(self, code, intent="share"):
        """The code another laptop shows was typed here. Ends in LinkEvent("paired") or ("code_failed", data=why).
        intent "view" then opens that laptop's screen, "share" turns on crossing at the screen edge."""
        from .linkpair import CODE_LEN, PairError, norm_code
        code = norm_code(code)
        self.cancel_type()
        cancel = self._typing = threading.Event()

        def attempt(host, port, bridged=False):
            return self.link.pair_start(host, port, code=code, cancel=cancel, bridged=bridged)

        def run():
            pid, why = None, ""
            try:
                if len(code) != CODE_LEN:
                    raise PairError(f"The code has {CODE_LEN} letters and digits")
                pid, why = self._type_nearby(code, cancel)     # on the same network it is quicker, and needs no internet
                if pid is None and not cancel.is_set():
                    if not self.anywhere():
                        raise PairError(why or "That laptop is not on this network. Turn on Connect from anywhere to reach it")
                    d = self.remote.find(code, cancel)
                    if d is None:
                        raise PairError(why or "No laptop is showing this code. Check it, and that the other laptop is online")
                    try:
                        pid = attempt("127.0.0.1", d.tcp_port, bridged=True)
                    finally:
                        d.close()
            except (PairError, OSError) as e:
                why = str(e)
            except Exception as e:                             # the page must hear something, whatever it was
                why = f"That did not work ({type(e).__name__})"
            if self._typing is cancel:
                self._typing = None
            if cancel.is_set() and pid is None:
                return
            if pid is None:
                self._emit(LinkEvent("code_failed", data=why))
                return
            self._paired_for(pid, intent)
            self._emit(LinkEvent("paired", self._peer_by_id(pid) or PeerInfo(pid, "Laptop", paired=True), True))
            self._input_update()
            if intent == "view":
                self.open_window(pid)
        threading.Thread(target=run, daemon=True, name="syncpad-link-type").start()

    def _type_nearby(self, code, cancel, limit=6.0):
        """Tries the laptops on this network all at once: one that stalls must not hold up the others or the internet."""
        from .linkpair import PairError
        near, stop, out = self.link.discover(0.8)[:16], threading.Event(), []

        def one(f):
            try:
                out.append((self.link.pair_start(f["addr"], f["port"], code=code, cancel=stop), ""))
            except PairError as e:
                out.append((None, str(e) if str(e) == "Wrong code" else ""))
            except Exception:
                out.append((None, ""))
        for f in near:
            threading.Thread(target=one, args=(f,), daemon=True, name="syncpad-link-near").start()
        end = time.time() + limit
        while len(out) < len(near) and time.time() < end and not cancel.is_set() and not any(p for p, _ in out):
            time.sleep(0.03)
        stop.set()
        return next((p for p, _ in out if p), None), next((w for _, w in out if w), "")

    def cancel_type(self):
        ev, self._typing = self._typing, None
        if ev:
            ev.set()

    def confirm_pair(self, peer_id, accept, perms=None):
        """On B: peer_id is the request id from the "request" event."""
        if accept:
            self._pending_perms[peer_id] = dict(perms or {})
        self._requests.pop(peer_id, None)
        return self.link.pair_confirm(peer_id, accept)

    def connect(self, peer_id):
        self.stopped.discard(peer_id)
        try:
            self.link._controller(bytes.fromhex(peer_id))
        except ValueError:
            pass

    # ---- share mouse and keyboard, per laptop
    def sharing(self, peer_id) -> bool:
        """This laptop's mouse and keyboard may go to that laptop (at the edge or with the keys)."""
        return bool(self.settings.get("link_share", {}).get(peer_id, True))

    def set_share(self, peer_id, on):
        self.settings.setdefault("link_share", {})[peer_id] = bool(on)
        cur = self.link.current
        if on:
            self.connect(peer_id)
        elif cur is not None and cur.device_id.hex() == peer_id and self.link.window is None:
            self.link.release()
        self.config.save()
        self._edges_update()
        self._tell(peer_id)

    def _paired_for(self, peer_id, intent):
        """What the person wanted when they paired. A laptop that only allowed it starts with sharing off."""
        share = self.settings.setdefault("link_share", {})
        if intent == "share":
            share[peer_id] = True
            self.settings["link_mode"] = "edge"
        else:
            share.setdefault(peer_id, False)
        self.config.save()
        self._edges_update()

    # ---- view and control
    def open_window(self, peer_id, view_only=False):
        """That laptop's screen in a window here, used by clicking into it. One window per laptop."""
        from . import remotewin
        if peer_id in self.stopped:
            self.connect(peer_id)
        kw, params = {}, inspect.signature(remotewin.open_window).parameters
        if "view_only" in params:
            kw["view_only"] = bool(view_only)
        if "on_event" in params:
            kw["on_event"] = lambda kind, data=None: self._window_event(peer_id, kind, data or {})
        elif peer_id in self.windows:
            return self.windows[peer_id]
        self.windows.setdefault(peer_id, None)
        try:
            w = remotewin.open_window(self.link, peer_id, **kw)
        except Exception:
            self.windows.pop(peer_id, None)
            raise
        if peer_id in self.windows:                # it may have closed again already
            self.windows[peer_id] = w
        if "on_event" not in kw and getattr(w, "closed", None) is not None:
            threading.Thread(target=lambda: (w.closed.wait(), self._window_event(peer_id, "closed", {})),
                             daemon=True, name="syncpad-link-view").start()
        self._tell(peer_id)
        return w

    def close_window(self, peer_id):
        w = self.windows.get(peer_id)
        if w is not None:
            w.close()

    def _window_event(self, peer_id, kind, data):
        if kind == "closed":
            self.windows.pop(peer_id, None)
            why, p = data.get("why"), self._peer_by_id(peer_id)
            name = p.name if p else "The other laptop"
            if why == "refused":
                self._refused.add(peer_id)
                self.notice(f"{name} does not allow this yet. Turn on \"Can control this laptop\" there")
            elif why == "lost":
                self.notice(f"The connection to {name} was lost, so its window closed")
        elif kind == "stats":                      # once a second: only news when a picture proves it is allowed
            if peer_id not in self._refused:
                return
            self._refused.discard(peer_id)
        self._tell(peer_id)

    def _tell(self, peer_id):
        p = self._peer_by_id(peer_id)
        if p is not None:
            self._emit(LinkEvent("status", p))

    # ---- a cable between the laptops (link.py knows; an older one does not)
    def cable(self):
        """{"state", "kind", "name", "mbps", "usb4", "ports", "blocked"}, or None when nothing is known."""
        net = getattr(self.link, "net", None)
        if net is not None:
            net.look()                        # somebody is looking at the page: news of a cable is quick then
        try:
            c = self.link.cable()
            return dict(c) if isinstance(c, dict) else None
        except Exception:
            return None

    def allow_cable(self):
        """Windows asks once, then direct cable networks may reach SyncPad. Blocks until it is answered."""
        fn = getattr(self.link, "allow_cable", None)
        if fn is None:
            return False, "This version cannot do that"
        try:
            ok, text = fn()
            return bool(ok), str(text or "")
        except Exception as e:
            return False, f"That did not work ({type(e).__name__})"

    def release(self):
        self.link.release()

    def _ask(self, pid, offer, timeout=ASK_TIMEOUT):
        """On LinkClip's thread: files from a laptop whose permission is "ask". Blocks until the person
        answers the toast (LinkEvent "ask", data=FileAsk), or declines after timeout."""
        hook = self.clip.on_ask
        if hook is not None:
            try:
                return bool(hook(pid, offer, timeout))
            except Exception:
                return False
        if self.root is None:
            return False                   # nobody to ask
        p = self._peer_by_id(pid)
        a = FileAsk(offer)
        self._emit(LinkEvent("ask", peer=p or PeerInfo(pid, "A laptop"), data=a))
        return a.wait(timeout)

    def disconnect(self, peer_id=None):
        ids = [peer_id] if peer_id else [d.hex() for d in list(self.link.controllers)]
        if self.link.current is not None and (peer_id is None or self.link.current.device_id.hex() == peer_id):
            self.link.release()
        for pid in ids:
            self.stopped.add(pid)
            with self.link._lock:
                c = self.link.controllers.pop(bytes.fromhex(pid), None)
            if c:
                c.stop()
            self._on_status(pid, {"state": "offline"})

    def forget(self, peer_id):
        p = next((x for x in self.peers() if x.id == peer_id), PeerInfo(peer_id, "Laptop"))
        self.link.forget(peer_id)
        for key in ("link_monitors", "link_share", "link_places"):
            self.settings.get(key, {}).pop(peer_id, None)
        self._refused.discard(peer_id)
        self.close_window(peer_id)
        self._emit(LinkEvent("forgotten", p))
        self._input_update()

    def set_perms(self, peer_id, perms):
        known = {k: v for k, v in perms.items() if k in ("control", "clipboard", "files", "internet")}
        if "files" in known:                   # the windows say "yes" / "no"
            known["files"] = {"yes": True, "no": False}.get(known["files"], known["files"])
        self.link.set_permissions(peer_id, **known)
        viewers.changed(self.link.target)

    def set_layout(self, layout):
        self.arr = layout
        self._edges_update()

    def set_options(self, opts):
        if "mode" in opts:
            self.settings["link_mode"] = "edge" if str(opts["mode"]).lower() == "edge" else "hotkey"
            self._edges_update()
        if "wait_ms" in opts:
            self.settings["link_wait_ms"] = int(opts["wait_ms"])
            self._restart_input()
        if "clipboard" in opts:
            self.settings["link_clip"] = bool(opts["clipboard"])
        if "files" in opts:
            self.settings["link_files"] = bool(opts["files"])
        if "paused" in opts:
            self.link.paused_until = float("inf") if opts["paused"] else 0.0
            if opts["paused"]:
                self.link.release()
        if "enabled" in opts:
            self.link.set_enabled(bool(opts["enabled"]))
            self._input_update()
            viewers.changed(self.link.target)
        self.config.save()

    # ================================================================ peers
    def _peer(self, rec) -> PeerInfo:
        pid = rec["id"]
        st = STATES.get(rec.get("state"), OFFLINE)
        if st in (OFFLINE, SEARCHING) and any(s.device_id.hex() == pid for s in list(self.link.target.sessions.values())):
            st = CONNECTED                 # it reached us; our way to it may still be coming up
        if pid in self.stopped:
            st = OFFLINE
        c = self.link.controllers.get(bytes.fromhex(pid))
        via = rec.get("via")
        if via is None:                    # an older link.py only tells the internet from the rest
            via = getattr(c, "via", "") if c is not None and c.connected else ""
        return PeerInfo(pid, rec["name"], (rec.get("addrs") or [""])[0], self._peer_monitors(pid), st, True,
                        rec.get("rtt_ms"), dict(rec.get("perms", {})), via=via if st in (CONNECTED, CONTROL, LOCKED) else "",
                        mbps=int(rec.get("mbps") or 0), sharing=self.sharing(pid), viewing=pid in self.windows,
                        denied=pid in self._refused or bool(c is not None and getattr(c, "flags", 0) & wire.ST_DENIED),
                        used_by=bool(rec.get("controls_me")))

    def _peer_monitors(self, pid):
        raw = None
        c = self.link.controllers.get(bytes.fromhex(pid))
        if c is not None and c.monitors():
            raw = c.monitors()
        if not raw:
            for s in list(self.link.target.sessions.values()):
                if s.device_id.hex() == pid and s.monitors:
                    raw = s.monitors
        if not raw:
            raw = self.settings.get("link_monitors", {}).get(pid) or []
        out = [m for m in (monitor_of(d) for d in raw) if m is not None]
        if not out and c is not None and c.welcome:
            vx, vy, vw, vh = c.screen()
            out = [Monitor("main", vx, vy, vw, vh, 96, True)]
        return out

    def _peer_by_id(self, pid):
        return next((self._peer(r) for r in self.link.peers() if r["id"] == pid), None)

    def _on_status(self, pid, st):
        if st.get("state") == "controlling":       # it let us in: an old refusal is history
            self._refused.discard(pid)
            c = self.link.controllers.get(bytes.fromhex(pid))
            if c is not None and c.entered:
                c.flags &= ~wire.ST_DENIED
        p = self._peer_by_id(pid)
        if p is not None:
            self._emit(LinkEvent("status", p))
        if st.get("state") in ("connected", "controlling"):
            sign = viewers.crowd(self.link).popup
            if sign is not None:
                sign.back(st.get("name", ""))
        if st.get("state") == "controlling":
            self._controlling(p)
        elif self.link.current is None:
            self._panic_t = None
            if self._pill:                     # status repeats every second: only the first one has news
                self._pill = False
                self.ui(lambda o: o.released())
            self._glow_on.set()

    def _on_hello(self, pid, m):
        mons = m.get("monitors")
        if isinstance(mons, list) and mons:
            store = self.settings.setdefault("link_monitors", {})
            if store.get(pid) != mons:
                store[pid] = mons
                self.config.save()
                if self.arr is not None:
                    try:
                        self.arr.laptop(pid)
                        p = self._peer_by_id(pid)
                        if p:
                            self.arr.put(Laptop(pid, p.name, p.monitors))
                            self._edges_update()
                    except KeyError:
                        pass
        p = self._peer_by_id(pid)
        if p is not None:
            self._emit(LinkEvent("status", p))
        c = self.link.controllers.get(bytes.fromhex(pid))
        if c is not None and pid in self.returns:
            spans = self._return_spans(pid)
            if spans != c.spans:
                c.send_layout(spans)

    def _on_target(self, st):
        viewers.crowd(self.link).changed()         # the popup says who, with Stop
        pid = st.get("id")
        if pid:
            p = self._peer_by_id(pid)
            if p:
                self._emit(LinkEvent("status", p))

    def _on_request(self, req):
        self._requests[req.id] = req
        self._emit(LinkEvent("request", PeerInfo(req.id, req.name, req.addr or ""), req.sas))

    def _on_request_gone(self, req):
        """The other laptop gave up, or nobody answered in time."""
        if self._requests.pop(req.id, None) is not None:
            self._pending_perms.pop(req.id, None)
            self._emit(LinkEvent("request_gone", PeerInfo(req.id, req.name)))

    def _on_paired(self, pid, name, request_id=None):
        perms = self._pending_perms.pop(request_id, None) if request_id else None
        if perms:
            self.set_perms(pid, perms)
        self._paired_for(pid, self._code_intent if request_id == "code" else None)
        if request_id == "code":
            self._code_over("used")
        p = self._peer_by_id(pid) or PeerInfo(pid, name, paired=True)
        self._emit(LinkEvent("paired", p, True))
        self._input_update()

    # ================================================================ layout
    def _load_layout(self):
        raw = self.settings.get("link_layout")
        try:
            if isinstance(raw, str) and raw:
                self.arr = Arrangement.from_json(raw)
            elif isinstance(raw, dict) and raw.get("laptops"):
                self.arr = Arrangement.from_dict(raw)
        except (ValueError, KeyError, TypeError):
            self.arr = None
        if self.arr is not None:
            try:
                local = self.arr.laptop(LOCAL)
                mons = self.local_monitors()
                if mons:
                    self.arr.put(Laptop(LOCAL, local.name, mons, local=True))
            except KeyError:
                pass

    def _local_monitor(self, mid):
        try:
            return self.arr.laptop(LOCAL).monitor(mid)
        except (KeyError, AttributeError):
            return None

    def _primary_rect(self):
        mons = self.local_monitors()
        p = next((m for m in mons if m.primary), mons[0] if mons else None)
        return (p.x, p.y, p.w, p.h) if p else (0, 0, 1920, 1080)

    def _return_spans(self, pid):
        out = []
        try:
            lap = self.arr.laptop(pid)
        except (KeyError, AttributeError):
            return None
        for mid, side, a, z in self.returns.get(pid, []):
            m = lap.monitor(mid)
            out.append([SIDE[side], edge_coord(m, side), a, z])
        return out

    def _mode(self):
        """"edge", or "hotkey" for keys only. 0.8 also saved "window", which had the keys off: now it means keys only."""
        return "edge" if str(self.settings.get("link_mode", "edge")).lower() == "edge" else "hotkey"

    def _hotkeys_update(self):
        """With no laptop to share with, Ctrl+Alt+arrows stay with the programs here; Scroll Lock still brings control back."""
        fn = getattr(self.source, "set_hotkeys", None)
        if fn is not None:
            try:
                fn(cycle=any(self.sharing(d.hex()) for d in self.config.hosts()), panic_ms=PANIC_MS)
            except Exception:
                pass

    def _edges_update(self):
        """Recomputes this laptop's crossing edges and every peer's return edges."""
        from .linkinput import Edge
        self.edges, self.returns = {}, {}
        arr = self.arr
        mode = self._mode()
        if arr is not None and mode == "edge":
            try:
                spans = arr.edge_pixels(LOCAL)
            except KeyError:
                spans = []
            for i, s in enumerate(spans):
                self.edges[i] = s
            for lap in arr.laptops:
                if not lap.local and self.sharing(lap.id):
                    self.returns[lap.id] = arr.edge_pixels(lap.id)
        for d, c in list(self.link.controllers.items()):
            pid = d.hex()
            spans = self._return_spans(pid) if pid in self.returns else None
            if mode != "edge":
                spans = []                # hotkey mode: nothing on the target leads back by itself
            try:
                c.send_layout(spans)
            except Exception:
                pass
        src = self.source
        if src is not None:
            try:
                src.set_edges(self._input_edges())
            except Exception:
                pass
            self._hotkeys_update()
        self._push_glows()

    def _input_edges(self):
        from .linkinput import BOTTOM, LEFT, RIGHT, TOP, Edge
        sides = {"left": LEFT, "right": RIGHT, "top": TOP, "bottom": BOTTOM}
        out = []
        for i, (mid, side, a, z) in self.edges.items():
            m = self._local_monitor(mid)
            if m is not None:
                out.append(Edge(i, sides[side], edge_coord(m, side), a, z))
        return out

    def _push_glows(self):
        spans = []
        for i, (mid, side, a, z) in self.edges.items():
            m = self._local_monitor(mid)
            if m is None:
                continue
            rect = (m.x, a, m.w, z - a + 1) if side in ("left", "right") else (a, m.y, z - a + 1, m.h)
            spans.append((i, rect, side))
        self.ui(lambda o: o.set_edges(spans))
        self._glow_told = {}
        self._glow_on.set()

    # ================================================================ input
    def _wanted(self):
        return (self._run and self.input_factory is not None and bool(self.settings.get("link_enabled"))
                and bool(self.config.hosts()))

    def _input_update(self):
        if self._wanted():
            if self.source is None:
                self._start_input()
        else:
            self._stop_input()

    def _restart_input(self):
        if self.source is not None:
            self._stop_input()
            self._input_update()

    def _start_input(self):
        self._edges_update()
        try:
            src = self.input_factory()
            ok = src.start(self._input_edges(), {"panic_ms": PANIC_MS},
                           dwell_ms=int(self.settings.get("link_wait_ms", 40)), watchdog_ms=500)
        except Exception:
            ok = False
        if not ok:
            return False
        self.source = src
        self._hotkeys_update()
        self.link.attach_source(self)
        self._poller = threading.Thread(target=self._poll, args=(src,), daemon=True, name="syncpad-link-input")
        self._poller.start()
        return True

    def _stop_input(self):
        src, self.source = self.source, None
        if src is None:
            return
        try:
            src.capture(False)
        except Exception:
            pass
        try:
            src.stop()
        except Exception:
            pass

    # Link calls these (attach_source)
    def capture(self, on):
        if not on:
            self._glow_on.set()           # the pointer is back here: not only with the next status, a second later
            if self._pill and self.link.current is None:
                self._pill = False
                self.ui(lambda o: o.released())
        src = self.source
        if src is None:
            return
        if on:
            at = self._cursor() or (0, 0)
            src.capture(True, at[0], at[1])
        else:
            src.capture(False)
            self._held.clear()
            self._panic_t = None

    def place(self, side, pos):
        pass                              # returns land through _on_returned

    def _poll(self, src):
        while self.source is src:
            try:
                evs = src.poll(1.0)           # back at once when something happens, and when src stops
            except Exception:
                time.sleep(0.05)
                continue
            for ev in evs:
                try:
                    self.handle_input(ev)
                except Exception:
                    pass

    def handle_input(self, ev):
        """One linkinput.LinkEvent (kind, a, b, c)."""
        from . import linkinput as li
        k = ev.kind
        if k == li.MOVE:
            self.link.feed(("move", ev.a, ev.b))
        elif k == li.WHEEL:
            self.link.feed(("wheel", ev.a // 8, ev.b // 8))       # 960 per notch -> 120 per notch
        elif k == li.KEY:
            sc = ev.a & 0xFF
            if ev.b:
                self._held.add(sc)
                if PANIC_SC <= self._held and self._panic_t is None and self.link.current is not None:
                    self._panic_t = time.monotonic()
                    self.ui(lambda o: None)               # starts the ring
            else:
                self._held.discard(sc)
                if sc in PANIC_SC:
                    self._panic_t = None
                    self.ui(lambda o: o.panic(0))
            self.link.feed(("key", ev.a, bool(ev.b)))
        elif k == li.BTN:
            self.link.feed(("btn", ev.a, bool(ev.b)))
        elif k == li.EDGE:
            self.crossed(ev.a, ev.b / li.POS_ONE)
        elif k == li.HOTKEY:
            action = {li.HK_TOGGLE: "switch", li.HK_NEXT: "next", li.HK_PREV: "prev"}.get(ev.a)
            if action:
                self.switch(action)
        elif k == li.PANIC:
            self._panic_t = None
            controlled = self.link.target.active is not None
            if self.link.feed(("panic",)):
                self.ui(lambda o: (o.panic(0), o.released()))
                if controlled:                    # the popup says so by itself
                    self._emit(LinkEvent("warn", data="Control stopped. That laptop is kept out for 30 seconds"))
                else:
                    self.notice("Panic: control returned, Link paused for 10 seconds")
        elif k == li.RELEASED:                # R_PANIC: the PANIC event comes right behind it
            if ev.a in (li.R_WATCHDOG, li.R_LOCK) and self.link.current is not None:
                self.link.feed(("released", "watchdog"))
        elif k == li.LOCK:
            if self.link.current is not None:
                self.link.release()

    def _row(self, ids):
        """This laptop and those, as they stand on the desk from left to right."""
        def x(pid):
            try:
                l, _, r, _ = self.arr.laptop(pid).bounds()
                return (l + r) / 2
            except (KeyError, AttributeError):
                return float("inf")
        mid = x(LOCAL) if x(LOCAL) != float("inf") else 0.0
        return sorted([LOCAL, *ids], key=lambda i: (mid, 0) if i == LOCAL else (x(i), 1))

    def switch(self, action):
        """Scroll Lock ("switch") or Ctrl+Alt+arrow ("next" is to the right), among the laptops that share the mouse."""
        link, cur = self.link, self.link.current
        ready = {d.hex(): c for d, c in list(link.controllers.items()) if c.connected and self.sharing(d.hex())}
        if action == "switch":
            if cur is not None:
                link.release()
            elif ready:
                link._enter(link.last if link.last in ready.values() else next(iter(ready.values())), wire.EDGE_LEFT, 0.5)
            return
        row = self._row(ready)
        here = cur.device_id.hex() if cur is not None else LOCAL
        to = row[((row.index(here) if here in row else row.index(LOCAL)) + (1 if action == "next" else -1)) % len(row)]
        if to == here:
            return
        if to == LOCAL:
            link.release()
        else:
            link._enter(ready[to], wire.EDGE_LEFT if action == "next" else wire.EDGE_RIGHT, 0.5)

    def crossed(self, edge_id, frac):
        """The input layer saw the cursor push through edge `edge_id` at 0..1 along it."""
        e = self.edges.get(edge_id)
        if e is None or self.arr is None or self.link.current is not None:
            return False
        if self._buttons() and not self._files_dragged():
            return False                      # selecting text or moving a window: that stays on this laptop
        mid, side, a, z = e
        px = a + round(frac * (z - a))
        land = self.arr.cross(LOCAL, mid, side, px)
        if land is None or land.laptop in self.stopped or not self.sharing(land.laptop):
            return False
        ok = self.link.enter_at(land.laptop, SIDE[land.edge], land.x, land.y)
        self._glow_told = {}
        if ok:
            self.ui(lambda o: o.crossed(edge_id))
        return ok

    def _files_dragged(self, wait=0.25):
        """An Explorer drag is on our edge. Its drop target hears of it a moment after the cursor is there."""
        d = self.link.drag
        end = time.monotonic() + wait
        while d is not None and self._buttons():
            if d.on_edge():
                return True
            if time.monotonic() > end:
                break
            time.sleep(0.01)
        return False

    def _on_returned(self, pid, side, pos, mon):
        """The target says the cursor pushed through one of its return edges."""
        spans = self.returns.get(pid)
        if mon is None or self.arr is None or not spans or mon >= len(spans):
            return False
        mid, s, a, z = spans[mon]
        px = a + round(pos * (z - a))
        land = self.arr.cross(pid, mid, s, px)
        if land is None:
            return False
        if land.laptop == LOCAL:
            self._set_cursor(land.x, land.y)
            return True
        return self.link.enter_at(land.laptop, SIDE[land.edge], land.x, land.y)

    def _controlling(self, p):
        if p is None or self.link.window is not None:     # the viewing window itself shows who is controlled
            return
        rect = self._primary_rect()
        mons = [(m.x, m.y, m.w, m.h) for m in self.local_monitors()]
        name = p.name
        self._pill = True
        self.ui(lambda o: o.controlling(name, rect, mons, dim=True, back="Scroll Lock"))


def install(server, input_factory="auto"):
    """Turns Link on in a server and returns the backend the Laptops tab should use."""
    link = server.link or server.enable_link()
    if server.remote is not None:
        link.dialer = server.remote.dial
        link.on_network = server.remote.net_changed
        link.relayed = server.remote.relayed
    if input_factory == "auto":
        from .linkinput import create
        input_factory = create
    backend = LinkBackend(link, input_factory=input_factory)
    backend.remote = server.remote
    server.link_backend = backend
    return backend.start()
