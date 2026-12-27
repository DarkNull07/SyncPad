"""The SyncPad window as a WebView2 page (Direction C), with the tray icon.

The page lives in syncpad/webui. Python keeps everything it did before; the
page asks through `Api` (window.pywebview.api) and hears back through one
batched call, SP.recv([...events]), made from the pump thread.

The window is made only when it is opened from the tray, and destroyed when it
is closed, so SyncPad in the tray costs no WebView2 process. Native overlays
(capture pill, edge glow, the "press the shortcut" card) stay Tk windows, run
on their own thread (see OverlayThread).

If WebView2 or pywebview is missing, or settings["ui"] == "classic", the old
tkinter window (ui.App) is used instead: see choose_app().
"""
from __future__ import annotations

import base64
import json
import os
import queue
import socket
import sys
import threading
import time
import winreg
from pathlib import Path

import segno

from . import __version__, cliphist, hub, sendcode, webframe
from .config import local_ips
from .fsapi import RUNNABLE
from .layout import Arrangement, Laptop, Monitor
from .phones import PageApi as PhonesApi
from .linkui import CONNECTED, CONTROL, OFFLINE, LinkEvent, NullBackend, PeerInfo
from .ui import autostart_enabled, icon_image, set_autostart, size_text
from .update import SITE, Updater, tidy

def webui_dir() -> Path:
    """Where index.html is: next to this file from source, syncpad/webui inside a PyInstaller bundle."""
    base = getattr(sys, "_MEIPASS", None)
    if getattr(sys, "frozen", False) and base:
        return Path(base).resolve() / "syncpad" / "webui"
    return Path(__file__).resolve().parent / "webui"


WEBUI = webui_dir()


def page_url() -> str:
    """A proper file:/// URL (spaces become %20). Handing pywebview a bare path made it guess, and Edge showed
    ERR_FILE_NOT_FOUND; an absolute file URI is loaded as is."""
    return (WEBUI / "index.html").resolve().as_uri()
EDGE_CLIENT = r"SOFTWARE\{}Microsoft\EdgeUpdate\Clients\{{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}}"
W, H, MIN_W, MIN_H = 1040, 700, 760, 560
DEFAULT_MON = Monitor("main", 0, 0, 1920, 1080, 96, True)


def log(msg):
    try:
        p = Path(os.environ.get("LOCALAPPDATA", ".")) / "SyncPad" / "window.log"
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except OSError:
        pass


# ================================================================ choosing a window
def webview2_version() -> str | None:
    """The installed WebView2 Runtime's version, or None. Same check Microsoft documents for installers."""
    for hive, wow in ((winreg.HKEY_LOCAL_MACHINE, "WOW6432Node\\"), (winreg.HKEY_LOCAL_MACHINE, ""), (winreg.HKEY_CURRENT_USER, "")):
        try:
            with winreg.OpenKey(hive, EDGE_CLIENT.format(wow)) as k:
                v = str(winreg.QueryValueEx(k, "pv")[0])
                if v and v != "0.0.0.0":
                    return v
        except OSError:
            pass
    return None


def web_available() -> bool:
    if not (WEBUI / "index.html").exists() or not webview2_version():
        return False
    try:
        import webview  # noqa: F401
        return True
    except Exception:
        return False


def choose_app(config, server, usb, hidden=False):
    """The new window when it can run, the classic one otherwise or when chosen in Settings."""
    if config.settings.get("ui", "web") != "classic" and web_available():
        return WebApp(config, server, usb, hidden=hidden)
    from .ui import App
    return App(config, server, usb, hidden=hidden)


# ================================================================ helpers
def qr_svg(link: str) -> str:
    qr = segno.make(link, error="l", micro=False)
    import io
    b = io.BytesIO()
    qr.save(b, kind="svg", scale=1, border=0, dark="#0E0F0C", light=None, xmldecl=False, svgns=True, nl=False)
    return "data:image/svg+xml;base64," + base64.b64encode(b.getvalue()).decode()


def mon_dict(m: Monitor) -> dict:
    return {"id": m.id, "x": m.x, "y": m.y, "w": m.w, "h": m.h, "dpi": m.dpi, "primary": m.primary, "label": m.label()}


def last_used(t: float) -> str:
    if not t:
        return "Paired"
    then, now = time.localtime(t), time.localtime()
    clock = time.strftime("%H:%M", then)
    if then[:3] == now[:3]:
        return f"Last used today, {clock}"
    if then[:3] == time.localtime(time.time() - 86400)[:3]:
        return f"Last used yesterday, {clock}"
    return "Last used " + time.strftime("%d %b", then).lstrip("0") + ("" if then[0] == now[0] else f" {then[0]}")


def left_text(s: float) -> str:
    """Time left, in the words one would use."""
    if s < 0 or s > 86400:
        return ""
    return f"{max(1, round(s))} s left" if s < 60 else f"{round(s / 60)} min left" if s < 5400 else f"{s / 3600:.1f} h left"


def peer_dict(p: PeerInfo) -> dict:
    return {"id": p.id, "name": p.name, "host": p.host, "status": p.status, "paired": p.paired, "rtt": p.rtt_ms,
            "perms": dict(p.perms, files={True: "yes", False: "no"}.get(p.perms.get("files", "ask"), "ask")), "monitors": [mon_dict(m) for m in p.monitors],
            "via": p.via, "mbps": p.mbps, "sharing": p.sharing, "viewing": p.viewing, "denied": p.denied, "used_by": p.used_by}


def arr_dict(arr: Arrangement) -> list:
    """Every laptop with its monitors' rectangles on the shared plane, inches."""
    out = []
    for l in arr.laptops:
        out.append({"id": l.id, "name": l.name, "local": l.local, "ox": l.ox, "oy": l.oy,
                    "rects": [dict(mon_dict(m), r=l.rect(m)) for m in l.monitors]})
    return out


class Inbox(queue.Queue):
    """A queue that also sets the pump's event, so that nobody has to look into it."""

    def __init__(self, wake):
        super().__init__()
        self.wake = wake

    def put(self, item, block=True, timeout=None):
        super().put(item, block, timeout)
        self.wake.set()


def phone_link_shown() -> bool:
    """Phone Link has its own panel beside the Start menu, and it is on."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Start\Companions\Microsoft.YourPhone_8wekyb3d8bbwe") as k:
            return winreg.QueryValueEx(k, "IsAvailable")[0] == 1 and winreg.QueryValueEx(k, "IsEnabled")[0] == 1
    except OSError:
        return False


class Marks(set):
    """What the page has to be told again. Marking something wakes the pump, except from the pump itself."""

    def __init__(self, nudge):
        super().__init__()
        self.nudge = nudge

    def add(self, x):
        super().add(x)
        self.nudge()

    def __ior__(self, more):
        super().__ior__(more)
        self.nudge()
        return self


# ================================================================ native overlays
class OverlayThread:
    """A hidden Tk root on its own thread, for overlay.py's click-through windows and the recording card."""

    def __init__(self):
        self.q: queue.Queue = queue.Queue()
        self.root = None
        self.caller = None
        self.overlays = None
        self.notice = None
        self._started = False

    def call(self, fn):
        """Runs fn(self) on the Tk thread."""
        if not self._started:
            self._started = True
            self._thread = threading.Thread(target=self._run, daemon=True, name="syncpad-overlays")
            self._thread.start()
        self._put(fn)

    def _put(self, fn):
        self.q.put(fn)
        if self.caller is not None:             # until then _run's first turn finds it
            self.caller.wake()

    def _run(self):
        import tkinter as tk
        from .overlay import Overlays
        from .tkcall import TkCall
        self.root = tk.Tk()
        self.root.withdraw()
        k = self.root.winfo_fpixels("1i") / 96
        self.overlays = Overlays(self.root, k)
        self.k = k

        def end():
            self.caller.close()
            self.overlays.close()
            self.root.destroy()

        def pump():
            try:
                while True:
                    fn = self.q.get_nowait()
                    if fn is None:
                        self.root.after(0, end)         # not from inside a call: it takes Tk away
                        return
                    try:
                        fn(self)
                    except Exception:
                        pass
            except queue.Empty:
                pass
        self.caller = TkCall(self.root, pump)
        self.root.mainloop()

    def recording(self, on):
        def go(o):
            import ctypes
            import tkinter as tk
            if o.notice:
                o.notice.destroy()
                o.notice = None
            if not on:
                return
            s = lambda n: round(n * o.k)
            n = o.notice = tk.Toplevel(o.root)
            n.overrideredirect(True)
            n.attributes("-topmost", True)
            n.configure(bg="#0C0C0A")
            w, h = s(420), s(104)
            n.geometry(f"{w}x{h}+{(n.winfo_screenwidth() - w) // 2}+{s(60)}")
            tk.Frame(n, bg="#C8F250").place(x=0, y=0, width=s(6), relheight=1)
            tk.Label(n, text="Press the shortcut now", font=("Segoe UI Semibold", 16), fg="#F2EFE6", bg="#0C0C0A").place(x=s(28), y=s(18))
            tk.Label(n, text="SyncPad on your phone is recording one key combination.", font=("Segoe UI", 10),
                     fg="#B5B0A3", bg="#0C0C0A").place(x=s(28), y=s(60))
            try:
                ctypes.windll.dwmapi.DwmSetWindowAttribute(int(n.frame(), 16), 33, ctypes.byref(ctypes.c_int(2)), 4)
            except (OSError, ValueError):
                pass
        self.call(go)

    def stop(self, wait=0):
        if self._started:
            self._put(None)
            if wait:
                self._thread.join(wait)


# ================================================================ the bridge
def intent_of(v):
    return v if v in ("share", "view") else None


class Api(PhonesApi, cliphist.PageApi, hub.PageApi, sendcode.PageApi):
    """Everything the page can ask for. Methods run on pywebview's worker threads; keep them short."""

    def __init__(self, app: "WebApp"):
        self._app = app

    # ---- start
    def init(self):
        return self._app.snapshot()

    def ready(self):
        """The page has its state and theme: only now does the window appear (no blank or error page is ever shown)."""
        a = self._app
        a.page_ready = True
        log("page ready")
        a._link_seen = None                      # what changed while the page was starting
        a.dirty |= {"link", "status", "devices", "settings"}
        for kind, data in list(a.waiting.values()):
            a.emit(kind, data)
        if a.go_to:
            a.emit("go", a.go_to)
            a.go_to = ""
        w = a.window
        if w:
            a.title_colors(a.dark)
            a.own_title()
            w.show()
            if a.maximized:
                w.maximize()
            a.raise_window()
        return True

    # ---- window
    def minimize(self):
        w = self._app.window
        w and w.minimize()

    def toggle_max(self):
        a = self._app
        if a.window:
            (a.window.restore if webframe.zoomed(a.hwnd()) else a.window.maximize)()
            a.zoom_changed()
        return a.maximized

    def close(self):
        self._app.close_window()

    def quit(self):
        self._app.q.put("quit")

    # ---- settings
    def set_setting(self, key, value):
        return self._app.set_setting(str(key), value)

    def set_theme(self, pref):
        if pref in ("light", "dark", "system"):
            self._app.config.settings["theme"] = pref
            self._app.config.save()
        return pref

    def theme_applied(self, dark):
        """The page painted light or dark (also when Windows switched and the preference is "system")."""
        self._app.dark = bool(dark)
        self._app.title_colors(bool(dark))
        return True

    def answer_file(self, ask_id, accept):
        """The Accept / Decline prompt for a file another laptop offers."""
        return self._app.answer_file(str(ask_id), bool(accept))

    def open_window(self, peer_id):
        return self.link_open_window(peer_id)

    # ---- phones and files
    def choose_files(self, target="send"):
        import webview
        w = self._app.window
        if not w:
            return []
        paths = w.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=True) or []
        if paths:
            self._app.send(list(paths), str(target or "send"))
        return len(paths)

    def send_paths(self, paths):
        self._app.send([str(p) for p in paths or []])

    def set_drop_target(self, target):
        self._app.drop_target = str(target or "send")

    def open_transfer(self, tid):
        t = self._app.transfer(tid)
        if t and t.path:
            self._app.open_path(t.path)

    def remove_transfer(self, tid):
        t = self._app.transfer(tid)
        if t and t.state in ("waiting", "active"):
            self._app.server.withdraw(t)
            self._app.dirty.add("transfers")

    def open_folder(self):
        os.startfile(self._app.server.save_dir())

    def start_settings(self):
        """Where Windows has the switch for Phone Link's panel."""
        os.startfile("ms-settings:personalization-start")

    def pair_usb(self):
        a = self._app
        ok = a.usb.pair(a.config.pair_link(a.server.port))
        a.say("Tap Pair on the phone" if ok else "Install the SyncPad app on the phone first")
        a.dirty.add("status")

    def copy_link(self):
        a = self._app
        from . import winclip
        link, clip = a.config.pair_link(a.server.port), a.server.clip
        if clip.put(link, secret=True) if clip else winclip.set_text(link, True):    # not synced to the phone, nor kept
            a.say("Link copied. Treat it like a password.")
        else:
            a.say("Could not reach the clipboard. Try again.")

    def device_can(self, did, key, level):
        """What a phone may do here (rights.py). did: hex, as the page has it."""
        try:
            return self._app.server.rights.set(bytes.fromhex(str(did)), str(key), str(level))
        except ValueError:
            return False

    def forget_device(self, did):
        self._app.forget(str(did))

    def speed_test(self):
        self._app.speed_test()

    def version_click(self, state=""):
        self._app.version_click(str(state))

    def update_now(self):
        self._app.update_now()

    def update_later(self):
        self._app.offered = self._app.updater.latest

    def event_click(self):
        self._app.event_click()

    def open_site(self):
        os.startfile(SITE)

    # ---- phone storage
    def phone_list(self, path=""):
        self._app.phone_job("list", path)

    def phone_open(self, path, name, size=-1):
        self._app.phone_job("open", path, name, size)

    def phone_save(self, items):
        for i in items or []:
            self._app.phone_job("save", i.get("path"), i.get("name"), i.get("size", -1))

    def phone_explorer(self):
        self._app.phone_job("explorer")

    # ---- laptops (LinkBackend)
    def link_discover(self):
        self._app.link.discover()

    def link_stop_discover(self):
        self._app.link.stop_discover()

    def link_start_pair(self, peer_id, intent="share"):
        return self._app.link.start_pair(str(peer_id), intent=intent_of(intent))

    def link_cancel_pair(self, peer_id):
        self._app.link.cancel_pair(str(peer_id))

    def link_confirm_pair(self, peer_id, accept, perms=None):
        a = self._app
        a.waiting.pop(str(peer_id), None)
        ok = a.link.confirm_pair(str(peer_id), bool(accept), perms if accept else None)
        a.say("Declined" if not accept else "That laptop stopped waiting. Pair again from there" if ok is False else "Pairing allowed")

    # ---- the phone's screen here
    def mirror_start(self):
        self._app.mirror.start()

    def mirror_stop(self):
        self._app.mirror.stop()

    def mirror_ask(self):
        self._app.mirror.ask()

    def mirror_sound(self, choice):
        self._app.mirror.set_sound(choice)

    def mirror_setup(self):
        self._app.mirror.setup()                   # returns at once; adb takes seconds

    def mirror_picture(self, data):
        return self._app.mirror.keep_picture(data)

    def mirror_picture_open(self):
        if self._app.mirror.picture_path:
            self._app.open_path(self._app.mirror.picture_path)

    def mirror_tips_seen(self):
        self._app.mirror.tips_seen()

    def link_show_code(self, perms=None, intent=None):
        """This laptop shows a code for one on another network; it arrives as a link_code event."""
        fn = getattr(self._app.link, "show_code", None)
        if fn is None:
            return False
        fn(dict(perms or {}), intent=intent_of(intent))
        return True

    def link_code_perms(self, perms):
        self._app.link.set_code_perms(dict(perms or {}))

    def link_cancel_code(self):
        self._app.waiting.pop("code", None)
        self._app.link.cancel_code()

    def link_type_code(self, code, intent="share"):
        fn = getattr(self._app.link, "type_code", None)
        if fn is None:
            return False
        fn(str(code)[:40], intent=intent_of(intent))
        return True

    def link_cancel_type(self):
        self._app.link.cancel_type()

    def link_copy_code(self, code):
        from . import winclip
        code, clip = str(code)[:20], self._app.server.clip
        return bool(clip.put(code, secret=True) if clip else winclip.set_text(code, True))

    def link_connect(self, peer_id):
        self._app.link.connect(str(peer_id))

    def link_release(self):
        self._app.link.release()

    def link_disconnect(self, peer_id=None):
        self._app.link.disconnect(peer_id)

    def link_forget(self, peer_id):
        self._app.link.forget(str(peer_id))

    def link_set_perms(self, peer_id, perms):
        a = self._app
        a.link.set_perms(str(peer_id), dict(perms))
        p = a.peers.get(peer_id)
        if p:
            p.perms = {**p.perms, **dict(perms)}
            a.dirty.add("link")

    def link_view(self, peer_id, view_only=False):
        """View and control: that laptop's screen in a window here (LinkBackend.open_window)."""
        a = self._app
        try:
            a.link.open_window(str(peer_id), view_only=bool(view_only))
        except Exception as e:
            a.say(f"Could not open its screen: {e}", "warn")
            return False
        return True

    def link_view_close(self, peer_id):
        fn = getattr(self._app.link, "close_window", None)
        fn and fn(str(peer_id))

    def link_open_window(self, peer_id):
        return self.link_view(peer_id)

    def link_share(self, peer_id, on):
        """Share mouse and keyboard with that laptop, on or off."""
        return self._app.share_with(str(peer_id), bool(on))

    def link_mode(self, opts):
        """{"edge": bool}: cross at the screen edge, or only with the keys."""
        return self._app.set_link_option("edge", bool((opts or {}).get("edge")))

    def link_allow_cable(self):
        """Windows asks (UAC); returns when the person has answered."""
        a = self._app
        fn = getattr(a.link, "allow_cable", None)
        ok, text = fn() if fn else (False, "")
        a.say(text or ("The cable is allowed" if ok else "The cable was not allowed"), "ok" if ok else "warn")
        a.dirty.add("link")
        return bool(ok)

    def link_move(self, lid, ox, oy):
        """The page dropped a laptop at (ox, oy) inches. Snapped here too, then saved; returns the final place."""
        return self._app.move_laptop(str(lid), float(ox), float(oy))

    def link_set_option(self, key, value):
        return self._app.set_link_option(str(key), value)


# ================================================================ the app
class WebApp:
    size_text = staticmethod(size_text)

    def __init__(self, config, server, usb, hidden=False):
        self.config, self.server, self.usb = config, server, usb
        self.hidden = hidden
        self.wake = threading.Event()           # something for the pump
        self.q: queue.Queue = Inbox(self.wake)
        self.out: list = []                     # events for the page, sent in one batch per tick
        self.out_lock = threading.Lock()
        self.dirty: set = Marks(self._nudge)
        self.small = False                      # the window is minimized
        self._next: dict = {}                   # when what is looked at now and then is due
        self._used = 0                          # counts the windows opened, for _tidy_later
        server.on_change = lambda: self.q.put("refresh")
        server.on_event = lambda s: self.q.put(("event", s))
        usb.on_change = lambda: self.q.put("refresh")
        server.on_record = lambda on: self.q.put(("record", on))
        server.on_alert = lambda s: self.q.put(("alert", s))
        if getattr(server, "rights", None):
            from . import asking
            asking.wire(server.rights)
            server.rights.on_change = lambda: self.q.put("refresh")         # a mark set from another thread can get lost
        from . import mirror, phonehelper
        self.mirror = server.mirror = mirror.Mirror(server, self.emit, self.say)     # the phone's screen in the window
        if getattr(server, "phones", None):
            server.phones.on_note = self.say
        self._p2p_seen = None
        self.keeper = phonehelper.Keeper(usb, config)
        self.mirror.starter = self.keeper.start
        cliphist.hook(server, self.emit)
        threading.Thread(target=self.keeper.run, daemon=True, name="syncpad-helper-keeper").start()
        tidy()
        self.helper_old = False
        threading.Thread(target=self._helper_check, daemon=True).start()
        if autostart_enabled():
            set_autostart(True)
        self.updater = Updater(__version__, lambda: self.q.put("refresh"), lambda: self.config.settings.get("updates", True),
                               lambda: self.q.put("update")).start()
        self.overlay = OverlayThread()
        # Laptop-to-laptop link: the server provides the backend (linkui.LinkBackend); until then nobody is found.
        self.link = getattr(server, "link_backend", None) or NullBackend()
        self.link_q: queue.Queue = queue.Queue()
        self.link.set_listener(self._link_in)
        self.asks: dict = {}
        self.waiting: dict = {}                 # questions the page has not answered: shown again when it opens
        self.dark = False
        clip = getattr(self.link, "clip", None)
        if clip is not None and hasattr(clip, "on_ask"):
            clip.on_ask = self.ask_file
        if hasattr(self.link, "attach_ui") and not isinstance(self.link, NullBackend):
            # Link's edge glow, capture pill and panic ring live on the overlay thread's hidden Tk root.
            self.overlay.call(lambda o: self.link.attach_ui(o.root, o.k))
        self.peers = {p.id: p for p in self.link.peers()}
        self.arr = self._load_layout()
        self.hub = hub.Hub(self)                # battery, timeline, temporary permissions, diagnosis
        if self.peers:
            self.link.set_layout(self.arr)      # one arrangement for the page and the crossing edges
        self.window = None
        self.page_ready = False
        self.codes = sendcode.Codes(lambda: server.remote if config.settings.get("remote", True) else None, server.save_dir, socket.gethostname(),
                                    self._codes_changed, self._code_done)
        self._codes_seen = []
        self.maximized = bool(config.settings.get("zoomed"))
        self.go_to = ""                         # the page the panel beside Start asked for
        self.panel = None
        self._panel()
        self.drop_target = "send"
        self.offered = None
        self.told = False
        self.speed_state: dict = {}
        self.event_text = ""
        self.event_until = 0.0
        self._seen_transfers = None
        self._link = None
        self._link_seen = None
        self._status = None
        self.load_failed = None
        self.want_show = threading.Event()
        self.quitting = False
        self.phone_jobs: queue.Queue = queue.Queue()
        self.temp = None
        threading.Thread(target=self._phone_worker, daemon=True, name="syncpad-phone").start()
        self.tray = None
        self._tray()
        self._pumping = threading.Thread(target=self._pump_loop, daemon=True, name="syncpad-pump")
        self._pumping.start()
        self._tidy_later(60)
        if not hidden:
            self.want_show.set()

    # ---------------------------------------------------------------- the panel beside the Start menu
    def _panel(self):
        """The phone beside the Start menu (startpanel.py). Follows its switch in Settings."""
        on, notes = bool(self.config.settings.get("startpanel", True)), getattr(self.server, "notes", None)
        if notes is None:
            return
        if self.panel is None and on:
            from . import startpanel, viewchrome
            notes.open = self._open_photo
            self.panel = startpanel.Panel(self.panel_facts, self._panel_do, lambda: viewchrome.dark_wanted(self.config),
                                          kept=self.config.settings.get("start_card"), keep=self._keep_card)
            notes.on_change = self.panel.changed
            notes.on_new = self._panel_news
        elif self.panel:
            self.panel.enable(on)
        notes.want(on)

    def _panel_news(self, device, note):
        """A call cannot wait until somebody opens Start. Messages can: the phone has made its sound for them."""
        if note.kind == "call" and not self.panel.shown:
            self.q.put(("alert", f"{note.title or 'Somebody'} is calling. Press the Windows key to answer or decline."))

    def _keep_card(self, card):
        self.config.settings["start_card"] = list(card)
        self.config.save()

    def panel_facts(self):
        """Everything the panel shows. On its thread, for every picture: only what is in memory."""
        from .startpanel import Facts
        s = self.server
        phones = {d: v for d, v in list(s.config.devices.items()) if v.get("kind") != "host"}
        if not phones:
            return Facts(name="")
        live = [x for x in s.all_sessions() if x.device_id in phones and not x.closed]
        one = next((x for x in live if x.notes), live[0] if live else None)
        d = one.device_id if one else max(phones, key=lambda k: phones[k].get("seen", 0))
        p, h = s.notes.of(d), (one.health if one else {})
        return Facts(device=d, name=phones[d].get("name", "Phone"), live=one is not None, way=one.via if one else "", rtt=h.get("rtt"), battery=h.get("battery"),
                     charging=bool(h.get("charging")), able=bool(one and one.notes), known=p.known, on=p.on, photos=p.photos, shots=list(p.shots), small=dict(p.small),
                     notes=p.rows() if one else [], icons=dict(p.icons), ringing=p.ringing)

    def _panel_do(self, what, *a):
        """Something was clicked in the panel. Never on its thread: some of it takes a moment."""
        threading.Thread(target=self._panel_done, args=(what, *a), daemon=True, name="syncpad-panel-do").start()

    def _panel_done(self, what, *a):
        n, d = self.server.notes, self.panel_facts().device
        if what == "opened":
            n.say(d, "photos")
        elif what == "ask":
            n.say(d, "ask")
        elif what == "ring":
            n.say(d, "ring", on=not n.of(d).ringing)
        elif what == "reply":
            n.reply(d, *a)
        elif what == "act":
            n.act(d, *a)
        elif what == "dismiss":
            n.dismiss(d, *a)
        elif what == "clear":
            n.clear(d)
        elif what == "photo":
            n.photo(d, *a)
        elif what == "drop":
            self.send(a[0], f"phone:{d.hex()}" if d else "send")
        elif what in ("screen", "send", "clips", "page"):
            self.open_page({"screen": "mirror", "send": "files", "clips": "clips"}.get(what) or a[0])

    def open_page(self, page):
        self.go_to = page
        self.q.put("show")
        if self.window and self.page_ready:
            self.emit("go", self.go_to)
            self.go_to = ""

    def _open_photo(self, path):
        if path is not None and Path(path).suffix.lower() in (".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".gif", ".avif", ".dng"):
            try:
                os.startfile(path)
            except OSError:
                self.say("There is no program that opens this photo", "warn")

    def _helper_check(self):
        from . import agent
        try:
            if agent.outdated():
                self.helper_old = True
                self.q.put("refresh")
        except Exception:
            pass

    # ---------------------------------------------------------------- window life
    def run(self):
        """Main thread: waits for "open", shows the window until it closes, repeats."""
        import webview
        webview.settings["DRAG_REGION_SELECTOR"] = ".drag"
        webview.settings["DRAG_REGION_DIRECT_TARGET_ONLY"] = True
        webview.settings["ALLOW_DOWNLOADS"] = False
        try:
            from webview.platforms import edgechromium
            webframe.native_drag(edgechromium)
        except Exception as e:
            log(f"dragging stays the simple way: {e!r}")
        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
        while True:
            self.want_show.wait()
            self.want_show.clear()
            if self.quitting:
                break
            self._used += 1
            self.small = False
            self._open_window(webview)
            self._tidy_later(20)
            if self.load_failed:
                self._fallback()
                return
            if self.quitting:
                break
        self._shutdown()

    def _fallback(self):
        """The page never came up: the classic window takes over for this run (and says why in the log)."""
        log(f"web window failed to load ({self.load_failed}); using the classic window")
        self.quitting = True
        self.wake.set()
        if self.tray:
            try:
                self.tray.stop()
            except Exception:
                pass
        self.overlay.stop(wait=5)       # its hidden Tk root would own the classic window's pictures
        self.mirror.close()             # the classic window has no place for the phone's screen
        self.server.mirror = None
        clip = getattr(self.link, "clip", None)
        if clip is not None and hasattr(clip, "on_ask"):
            clip.on_ask = None          # the classic window asks about files in its own way
        from .ui import App
        app = App(self.config, self.server, self.usb)
        self.q = app.q                  # a second start still asks here for the window
        app.run()

    def _open_window(self, webview):
        theme = self.config.settings.get("theme", "system")
        size = str(self.config.settings.get("window", ""))
        try:
            w, h = (max(MIN_W, int(v)) for v in size.split("x")) if "x" in size else (W, H)
        except ValueError:
            w, h = W, H
        # A plain path: pywebview turns it into a proper file:// URL (spaces included); no query string,
        # the theme comes from init() and the window is shown only once the page has painted with it.
        url = page_url()
        log(f"opening {url}")
        self.load_failed = None
        self.dark = self._dark(theme)
        bg = "#1A1916" if self.dark else "#F4F2EC"
        self.page_ready = False
        win = webview.create_window("SyncPad", url, js_api=Api(self), width=w, height=h, min_size=(MIN_W, MIN_H),
                                    easy_drag=False, background_color=bg, hidden=True)     # its title bar: webframe.py
        win.events.loaded += lambda: self._loaded(win)
        win.events.closed += lambda: self._closed(win)
        win.events.resized += lambda width, height: self._resized(width, height)
        self.window = win
        self.wake.set()                         # the pump keeps the page's pace from here on

        win.events.maximized += lambda: (self._minimized(False), self.zoom_changed())
        win.events.restored += lambda: (self._minimized(False), self.zoom_changed())
        win.events.minimized += lambda: self._minimized(True)

        def watchdog():
            time.sleep(12)
            if self.window is win and not self.page_ready and not self.quitting:
                self.load_failed = "no ready() from the page within 12 s"
                try:
                    win.destroy()
                except Exception:
                    pass
        threading.Thread(target=watchdog, daemon=True).start()
        icon = Path(sys.executable).with_name("syncpad.ico") if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent / "syncpad.ico"
        try:
            webview.start(gui="edgechromium", private_mode=True, icon=str(icon) if icon.exists() else None,
                          debug=bool(os.environ.get("SYNCPAD_DEVTOOLS")))
        except Exception as e:           # no WebView2 runtime, pythonnet trouble, ...
            self.load_failed = f"webview.start: {e!r}"
        self.window = None
        self.page_ready = False

    def _minimized(self, on):
        """Nobody sees the page: it is told less often, and may use less memory."""
        if on == self.small:
            return
        self.small = on
        self.wake.set()
        w = self.window

        def level():
            try:
                from Microsoft.Web.WebView2.Core import CoreWebView2MemoryUsageTargetLevel as Level
                w.native.browser.webview.CoreWebView2.MemoryUsageTargetLevel = Level.Low if on else Level.Normal
            except Exception:                   # an older WebView2 does not know it
                pass
        try:
            from System import Action
            w.native.BeginInvoke(Action(level))     # only the window's own thread may ask
        except Exception:
            pass

    def _tidy_later(self, seconds):
        """Some time after the start, and after a window was closed: what it took is of no more use."""
        used = self._used

        def later():
            if self.window is None and used == self._used and not self.quitting:
                self._tidy_memory()
        t = threading.Timer(seconds, later)
        t.daemon = True
        t.start()

    def _tidy_memory(self):
        """Gives back what the closed window leaves behind. Not while somebody controls something from or through here:
        what is needed again is read in again, which takes a moment."""
        import ctypes
        import gc
        gc.collect()
        try:
            if "clr" in sys.modules:
                import System
                System.Runtime.GCSettings.LargeObjectHeapCompactionMode = System.Runtime.GCLargeObjectHeapCompactionMode.CompactOnce
                for _ in range(2):
                    System.GC.Collect()
                    System.GC.WaitForPendingFinalizers()
        except Exception:
            pass
        link = getattr(self.link, "link", None)
        if any(not s.quiet for s in self.server.all_sessions()) or getattr(link, "current", None) or getattr(getattr(link, "target", None), "active", None):
            return
        try:
            k = ctypes.WinDLL("kernel32")
            k.GetCurrentProcess.restype = ctypes.c_void_p
            k.SetProcessWorkingSetSize.argtypes = (ctypes.c_void_p, ctypes.c_size_t, ctypes.c_size_t)
            k.SetProcessWorkingSetSize(k.GetCurrentProcess(), ctypes.c_size_t(-1).value, ctypes.c_size_t(-1).value)
        except OSError:
            pass

    @staticmethod
    def _dark(theme):
        if theme in ("dark", "light"):
            return theme == "dark"
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
                return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
        except OSError:
            return False

    def _loaded(self, win):
        try:
            from webview.dom import DOMEventHandler
            win.dom.document.events.drop += DOMEventHandler(self._dropped, prevent_default=True, stop_propagation=False)
        except Exception:
            pass
        self.q.put("refresh")

    def _dropped(self, e):
        try:
            files = e.get("dataTransfer", {}).get("files", [])
            names = [f.get("pywebviewFullPath") for f in files if f.get("pywebviewFullPath")]
        except Exception:
            names = []
        if names:
            self.q.put(("files", names, self.drop_target))

    def own_title(self):
        try:
            if not webframe.take_title(self.hwnd()):
                log("the page could not take the title bar's place")
        except Exception as e:
            log(f"title bar: {e!r}")

    def zoom_changed(self):
        """Also when Windows did it: dragged to the top, Win+Up, double click."""
        hwnd = self.hwnd()
        if not self.page_ready or not hwnd or webframe.user32.IsIconic(hwnd):
            return
        now = webframe.zoomed(hwnd)
        if now != self.maximized:
            self.maximized = now
            self.config.settings["zoomed"] = now
            self.config.save()
        self.emit("maximized", now)

    def _resized(self, width, height):
        hwnd = self.hwnd()
        size = webframe.size(hwnd) if self.page_ready else None       # what create_window takes, whatever the display's scale
        if size and size[0] >= MIN_W:
            self.config.settings["window"] = "%dx%d" % size

    def _closed(self, win):
        if self.window is win:
            self.window = None
        self.page_ready = False
        self.config.save()

    def close_window(self):
        """The window's ✕: back to the tray; the WebView2 process goes away with the window."""
        w = self.window
        self.config.save()
        if self.tray is None:
            self.q.put("quit")
            return
        if w:
            w.destroy()

    def show(self):
        w = self.window
        if w:
            self._minimized(False)
            try:
                w.show()                      # raise_window brings it back from the taskbar, as large as it was
                w.evaluate_js("window.focus()")
            except Exception:
                pass
            self.raise_window()
        else:
            self.want_show.set()

    def raise_window(self):
        """Brings the window to the front, also when a second launch asks (the "show" message on self.q)."""
        hwnd = self.hwnd()
        if not hwnd:
            return
        try:
            import ctypes
            u = ctypes.windll.user32
            if u.IsIconic(hwnd):
                u.ShowWindow(hwnd, 9)                 # SW_RESTORE
            fg = u.GetForegroundWindow()
            if fg == hwnd:
                return
            # Windows only lets the foreground's owner hand the foreground over: borrow its input queue for a
            # moment (for this thread and the window's), tap Alt, and lift the window above everything once.
            other = u.GetWindowThreadProcessId(fg, None) if fg else 0
            mine = {ctypes.windll.kernel32.GetCurrentThreadId(), u.GetWindowThreadProcessId(hwnd, None)}
            joined = [t for t in mine if other and t != other and u.AttachThreadInput(t, other, True)]
            u.keybd_event(0x12, 0, 0, 0)              # a tap of Alt lets a background process take the foreground
            u.keybd_event(0x12, 0, 2, 0)
            flags = 0x0001 | 0x0002 | 0x0040          # SWP_NOSIZE | SWP_NOMOVE | SWP_SHOWWINDOW
            u.SetWindowPos(hwnd, -1, 0, 0, 0, 0, flags)   # HWND_TOPMOST
            u.SetWindowPos(hwnd, -2, 0, 0, 0, 0, flags)   # HWND_NOTOPMOST: in front, but not pinned there
            u.BringWindowToTop(hwnd)
            u.SetForegroundWindow(hwnd)
            u.SetActiveWindow(hwnd)
            u.SetFocus(hwnd)
            for t in joined:
                u.AttachThreadInput(t, other, False)
        except Exception:
            pass

    def hwnd(self) -> int:
        """The window's own handle (never FindWindow by title: another "SyncPad" window could answer)."""
        w = self.window
        try:
            return int(w.native.Handle.ToInt64()) if w and w.native else 0
        except Exception:
            return 0

    def title_colors(self, dark: bool):
        """Keeps the native frame (border, Alt+Tab, snap preview) in the page's theme. Windows 11: caption and
        border colours; Windows 10 20H1+: immersive dark mode (19 on older builds)."""
        hwnd = self.hwnd()
        if not hwnd:
            return
        import ctypes
        dwm = ctypes.windll.dwmapi
        on = ctypes.c_int(1 if dark else 0)
        for attr in (20, 19):
            if dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(on), 4) == 0:
                break
        bgr = lambda h: ctypes.c_int(int(h[5:7] + h[3:5] + h[1:3], 16))
        cap = bgr("#090908" if dark else "#0E0F0C")     # the page's title bar (--deep)
        dwm.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(cap), 4)    # DWMWA_CAPTION_COLOR
        dwm.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(cap), 4)    # DWMWA_BORDER_COLOR
        txt = bgr("#F2EFE6")
        dwm.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(txt), 4)    # DWMWA_TEXT_COLOR

    def quit(self):
        self.quitting = True
        if self.window:
            try:
                self.window.destroy()
            except Exception:
                pass
        self.want_show.set()
        self.wake.set()

    def _shutdown(self):
        if self.tray:
            try:
                self.tray.stop()
            except Exception:
                pass
        self.overlay.stop()
        if self.panel:
            self.panel.close()
        if self.temp:
            import shutil
            shutil.rmtree(self.temp, ignore_errors=True)
        try:
            self.link.disconnect(None)
        except Exception:
            pass
        self.mirror.close()
        self.codes.close()
        if self.server.remote:
            self.server.remote.stop()
        self.server.stop()

    # ---------------------------------------------------------------- talking to the page
    def emit(self, kind, data=None):
        with self.out_lock:
            self.out.append({"k": kind, "d": data})
        self._nudge()

    def _nudge(self):
        """There is something for the page. The pump itself sends what it finds anyway."""
        if getattr(self, "window", None) and threading.current_thread() is not self._pumping:
            self.wake.set()

    def _codes_changed(self):
        self.wake.set()

    def _code_done(self, text, who, what, path):
        """A transfer with a code is through."""
        self.hub.log.add("file", what, "", who)
        if self.window:
            self.say(text, "ok")
        else:
            self.notify(text)

    def say(self, text, tone="info"):
        self.event_text, self.event_until = text, time.monotonic() + 6
        self.emit("toast", {"text": text if len(text) < 140 else text[:138] + "…", "tone": tone})

    def _flush(self):
        w = self.window
        with self.out_lock:
            batch, self.out = self.out, []
        if not batch or not w or not self.page_ready:
            if batch and not (w and self.page_ready):
                # Nothing to show them on; snapshot() rebuilds everything when the window opens.
                pass
            return
        try:
            w.evaluate_js(f"window.SP&&SP.recv({json.dumps(batch, default=str)})")
        except Exception:
            pass

    def snapshot(self):
        self._seen_transfers = None
        self._status = None
        self._link_seen = None
        return {
            "version": __version__,
            "theme": self.config.settings.get("theme", "system"),
            "settings": self.settings_state(),
            "status": self.status_state(),
            "qr": qr_svg(self.config.pair_link(self.server.port)),
            "devices": self.devices_state(),
            "transfers": self.transfers_state(),
            "update": self.update_state(),
            "speed": self.speed_state,
            "link": self.link_state(),
            "mirror": self.mirror.state(),
            "p2p": self.p2p_state(),
            "hub": self.hub.state(),
            "codes": self.codes.state(),
            "maximized": self.maximized,
            "webview2": webview2_version(),
        }

    # ---- state for the page
    def settings_state(self):
        s = self.config.settings
        try:
            from . import agent
            helper = agent.installed()
        except Exception:
            helper = False
        return {"usb": bool(s.get("usb")), "clipsync": bool(s.get("clipsync")), "remote": bool(s.get("remote", True)),
                "helper": bool(helper), "updates": bool(s.get("updates", True)), "autostart": autostart_enabled(),
                "startpanel": bool(s.get("startpanel", True)), "phonelink": phone_link_shown(), "ui": s.get("ui", "web"), "frozen": bool(getattr(sys, "frozen", False))}

    def status_state(self):
        live = self.server.all_sessions()
        st = {"connected": bool(live), "paired": any(d.get("kind") != "host" for d in list(self.config.devices.values())), "phone": "", "via": "", "viewing": bool(self.server.viewers)}
        if live:
            s = live[0]
            via = s.via
            if via == "Internet" and self.server.remote:
                route = dict((p, (kind, ms)) for p, kind, ms in self.server.remote.paths()).get(
                    self.config.devices.get(s.device_id, {}).get("remote", ""))
                if route:
                    via += ", direct" if route[0] == "direct" else ", through a relay"
            st["phone"], st["via"] = s.model, via
        ips = local_ips()
        r = self.server.remote
        on = self.config.settings.get("remote", True)
        st["away"] = "on" if r and r.online and on else "starting" if r and r.id and on else "off"
        st["address"] = (", ".join(ips[:2]) if ips else "No network")
        st["port"] = self.server.port
        u = self.usb
        st["usb"] = "noadb" if u.adb is None else "waiting" if u.waiting else "ready" if u.ready else "off"
        st["helper_old"] = self.helper_old
        return st

    def p2p_state(self):
        p = getattr(self.server, "phones", None)
        self._p2p_seen = p.state() if p else None
        return self._p2p_seen

    def devices_state(self):
        live = {s.device_id: s.via for s in self.server.all_sessions()}
        phones = [(d, v) for d, v in list(self.config.devices.items()) if v.get("kind") != "host"]
        newest: dict = {}
        for _, v in phones:
            newest[v.get("name")] = max(newest.get(v.get("name"), 0), v.get("seen", 0))
        # The ids are bytes and the page speaks JSON: they travel as hex (see forget).
        return [{"id": did.hex(), "name": d.get("name", "Phone")[:40], "live": did in live, "via": live.get(did, ""),
                 "last": last_used(d.get("seen", 0)), "can": self.server.rights.state(did) if getattr(self.server, "rights", None) else {},
                 # Phones from before they said who they are: the same model, not used since the other one was.
                 "old": did not in live and not d.get("uid") and newest[d.get("name")] - d.get("seen", 0) > 3600}
                for did, d in sorted(phones, key=lambda p: -p[1].get("seen", 0))]     # paired laptops have their own page

    def transfers_state(self):
        out = []
        now = time.monotonic()
        for t in list(self.server.transfers)[:40]:
            rate = self._rate(t, now)
            peer = t.peer.hex() if t.peer else ""
            left = (t.size - t.done) / rate if rate > 0 and t.size > t.done else -1
            out.append({"dev": peer or (t.phone.hex() if t.phone else ""), "laptop": bool(peer), "with": self.peers[peer].name if peer in self.peers else "laptop" if peer else "phone",
                        "note": t.note, "stalled": t.stalled, "count": t.count,
                        "rate": size_text(int(rate)) + "/s" if rate > 0 else "", "left": left_text(left),
                        "id": id(t), "name": t.name, "state": t.state, "done": t.done, "size": t.size, "to_phone": t.to_phone,
                        "has_path": bool(t.path), "sdone": size_text(t.done), "ssize": size_text(max(t.size, t.done))})
        return out

    @staticmethod
    def _rate(t, now):
        """Bytes a second lately, evened out so that the time left does not jump about."""
        if t.state != "active":
            t.mark, t.rate = None, 0.0
        elif t.mark is None or t.done < t.mark[1]:
            t.mark = (now, t.done)
        elif now - t.mark[0] >= 0.5:
            got = (t.done - t.mark[1]) / (now - t.mark[0])
            t.rate = got if not t.rate else t.rate * 0.7 + got * 0.3
            t.mark = (now, t.done)
        return t.rate

    def update_state(self):
        u = self.updater
        return {"state": u.state, "latest": u.latest, "text": u.describe(), "current": __version__,
                "button": u.button(), "busy": u.state == "checking", "share": u.share(), "helper_old": self.helper_old}

    def link_state(self):
        s = self.config.settings
        return {"peers": [peer_dict(p) for p in self.peers.values()], "arrangement": arr_dict(self.arr),
                "cable": self._cable(),
                "options": {"edge": str(s.get("link_mode", "edge")).lower() == "edge", "mode": str(s.get("link_mode", "edge")).capitalize(), "wait": f"{int(s.get('link_wait_ms', 40))} ms",
                            "clipboard": s.get("link_clip", True), "files": s.get("link_files", True),
                            "paused": bool(s.get("link_paused"))},
                "real": not isinstance(self.link, NullBackend)}

    def _cable(self):
        fn = getattr(self.link, "cable", None)
        try:
            return fn() if fn else None
        except Exception:
            return None

    # ---------------------------------------------------------------- pump
    def _link_in(self, e):
        self.link_q.put(e)
        if self.window or e.kind != "status":   # every laptop's status comes once a second, and shows only in the window
            self.wake.set()

    def _pump_loop(self):
        while not self.quitting:
            began = time.monotonic()
            try:
                self._pump()
            except Exception as e:      # one bad event must not stop the window updating
                try:
                    sys.stderr.write(f"pump: {e!r}\n")
                except Exception:
                    pass
            # News wakes it at once. By itself it looks only now and then, and with the window closed hardly ever.
            if self.window:
                self.wake.wait(self._pace())
                time.sleep(max(0.0, 0.1 - (time.monotonic() - began)))      # much news at once goes in one batch
            else:
                self.wake.wait(10.0)
            self.wake.clear()                   # before looking: what comes from now on wakes it again

    def _pace(self):
        """Seconds until the next look: numbers that run are followed closely."""
        if self.small:                          # nobody sees it: news still comes at once, and so does all of it when it is back
            return 10.0
        p = getattr(self.server, "phones", None)
        moving = self.codes.moving or any(t.state == "active" for t in list(self.server.transfers)) or (p is not None and any(not i.over for i in list(p.items)))
        return 0.12 if moving else 0.5

    def _due(self, what, seconds):
        now = time.monotonic()
        if now < self._next.get(what, 0):
            return False
        self._next[what] = now + seconds
        return True

    def _pump(self):
        try:
            while True:
                m = self.q.get_nowait()
                if m == "refresh":
                    self.dirty |= {"status", "devices", "update", "settings"}
                    self.mirror.refresh()
                elif m == "update":
                    self.dirty.add("update")
                elif m == "speed":
                    self.emit("speed", self.speed_state)
                elif m == "show":
                    self.show()
                elif m == "quit":
                    self.quit()
                    return
                elif m[0] == "alert":
                    self.notify(m[1])
                elif m[0] == "record":
                    self.overlay.recording(m[1])
                elif m[0] == "files":
                    if m[2] == "phone":
                        self.phone_send(m[1])
                    else:
                        self.send(m[1], m[2])
                elif m[0] == "link":
                    self._link_menu(m[1])
                elif m[0] == "event":
                    self.say(m[1])
        except queue.Empty:
            pass
        try:
            while True:
                self._link_event(self.link_q.get_nowait())
        except queue.Empty:
            pass
        if self.codes.all or self._codes_seen:
            self.codes.awake()
            if self.window and (now := self.codes.state()) != self._codes_seen:
                self._codes_seen = now
                self.emit("codes", now)
        news = self.hub.tick() if not self.window or self._due("hub", 0.95) else False
        if news and self.window:
            self.emit("hub", self.hub.state())
        link = self.config.pair_link(self.server.port) if self.window else self._link      # the page asks when it opens
        if link != self._link:
            self._link = link
            if self._link is not None:
                self.emit("qr", qr_svg(link))
        if not self.window:
            self._offer_update_closed()
            self.dirty.clear()
            with self.out_lock:
                self.out = [e for e in self.out if e["k"] == "toast"][-3:]
            return
        # Transfers: sent only when something in them changed.
        tr = self.transfers_state()
        sig = [(t["id"], t["state"], t["done"], t["rate"], t["stalled"]) for t in tr]
        if sig != self._seen_transfers:
            self._seen_transfers = sig
            self.emit("transfers", tr)
        st = self.status_state()
        if st != self._status or "status" in self.dirty:
            self._status = st
            self.emit("status", st)
        seen = self._p2p_seen
        if self.p2p_state() != seen:
            self.emit("p2p", self._p2p_seen)
        if "devices" in self.dirty:
            self.emit("devices", self.devices_state())
        if "update" in self.dirty or self._due("update", 18):
            self.emit("update", self.update_state())
            self._offer_update_open()
        if "settings" in self.dirty:
            self.emit("settings", self.settings_state())
        if "link" in self.dirty or self._due("link", 5):      # Windows tells of a new network, but not of a cable without one
            ls = self.link_state()
            if ls != self._link_seen:            # status repeats every second
                self._link_seen = ls
                self.emit("link", ls)
        self.dirty.clear()
        self._flush()

    def _offer_update_open(self):
        u = self.updater
        if u.state == "ready" and self.offered != u.latest and self.page_ready:
            self.offered = u.latest
            self.emit("offer_update", {"latest": u.latest})

    def _offer_update_closed(self):
        u = self.updater
        if u.state == "ready" and self.offered != u.latest and not self.told:
            self.told = True
            self.notify(f"SyncPad {u.latest} is ready. Open SyncPad to update.")

    # ---------------------------------------------------------------- link
    def _load_layout(self):
        raw = self.config.settings.get("link_layout")
        arr = None
        if raw:
            try:
                arr = Arrangement.from_json(raw) if isinstance(raw, str) else Arrangement.from_dict(raw)     # the classic window's
            except (ValueError, KeyError, TypeError):
                arr = None
        try:
            mons = self.link.local_monitors() or [DEFAULT_MON]
        except Exception:
            mons = [DEFAULT_MON]
        local = Laptop("local", "This laptop", mons, local=True)
        if arr is None:
            arr = Arrangement([local])
        else:
            arr.put(local)
        for p in self.peers.values():
            if p.sharing:
                arr.put(Laptop(p.id, p.name, p.monitors or [DEFAULT_MON]))
        for l in list(arr.laptops):
            if not l.local and not (l.id in self.peers and self.peers[l.id].sharing):
                arr.remove(l.id)
        return arr

    def share_with(self, pid, on):
        p = self.peers.get(pid)
        if p is None:
            return False
        fn = getattr(self.link, "set_share", None)
        if fn:
            fn(pid, on)
        p.sharing = on
        self._place(p)
        self._save_layout()
        self.dirty.add("link")
        return True

    def _place(self, p):
        """Only laptops that share the mouse stand on the map. One that leaves keeps its place for later."""
        places = self.config.settings.setdefault("link_places", {})
        have = next((l for l in self.arr.laptops if l.id == p.id), None)
        if not p.sharing:
            if have is not None:
                places[p.id] = [have.ox, have.oy]
                self.arr.remove(p.id)
        else:
            self.arr.put(Laptop(p.id, p.name, p.monitors or [DEFAULT_MON]))
            if have is None and p.id in places:
                lap = self.arr.laptop(p.id)
                new = lap.ox, lap.oy
                lap.ox, lap.oy = places[p.id]
                if not self.arr.valid():
                    lap.ox, lap.oy = new
        for l in list(self.arr.laptops):            # nobody may stand alone: the pointer could not get there
            if not l.local and not any(s.la == l.id for s in self.arr.segments()):
                self.arr.remove(l.id)
                self.arr.put(l)

    def _save_layout(self):
        self.config.settings["link_layout"] = self.arr.to_json()
        self.config.save()
        try:
            self.link.set_layout(self.arr)
        except Exception:
            pass

    def move_laptop(self, lid, ox, oy):
        try:
            lap = self.arr.laptop(lid)
        except KeyError:
            return None
        if lap.local:
            return None
        old = lap.ox, lap.oy
        lap.ox, lap.oy = ox, oy
        nx, ny, segs = self.arr.snap(lid, 0.6)
        lap.ox, lap.oy = nx, ny
        if self.arr.overlaps():
            lap.ox, lap.oy = old
        self._save_layout()
        self.dirty.add("link")
        return {"ox": lap.ox, "oy": lap.oy, "touching": bool(segs)}

    def set_link_option(self, key, value):
        s = self.config.settings
        if key == "edge":
            s["link_mode"] = "edge" if value else "hotkey"
            self.link.set_options({"mode": s["link_mode"]})
            self.dirty.add("link")
        elif key == "wait" and value in ("0 ms", "40 ms", "120 ms"):
            s["link_wait_ms"] = int(value.split()[0])
            self.link.set_options({"wait_ms": int(value.split()[0])})
        elif key == "clipboard":
            s["link_clip"] = bool(value)
            self.link.set_options({"clipboard": bool(value)})
        elif key == "files":
            s["link_files"] = bool(value)
            self.link.set_options({"files": bool(value)})
        elif key == "paused":
            s["link_paused"] = bool(value)
            self.link.set_options({"paused": bool(value)})
        else:
            return False
        self.config.save()
        return True

    def _link_event(self, e: LinkEvent):
        p = e.peer
        if e.kind == "found":
            self.emit("link_found", peer_dict(p))
            return
        if e.kind == "paired":
            if e.data:
                self.peers[p.id] = p
                self._place(p)
                self._save_layout()
                self.say(f"Paired with {p.name}", "ok")
            self.emit("link_paired", {"peer": peer_dict(p), "ok": bool(e.data)})
        elif e.kind == "status":
            old = self.peers.get(p.id)
            self.peers[p.id] = p
            if p.sharing and p.monitors and (not old or old.monitors != p.monitors):
                self.arr.put(Laptop(p.id, p.name, p.monitors))
        elif e.kind == "forgotten":
            self.peers.pop(p.id, None)
            self.arr.remove(p.id)
            self._save_layout()
            self.say(f"Forgot {p.name}")
        elif e.kind == "screens":
            self.arr.put(Laptop("local", "This laptop", e.data or [DEFAULT_MON], local=True))
        elif e.kind == "request_gone":
            self.waiting.pop(p.id, None)
            self.emit("link_request_gone", p.id)
        elif e.kind == "request":
            data = {"peer": peer_dict(p), "code": str(e.data)}
            self.waiting[p.id] = ("link_request", data)
            self.emit("link_request", data)
            if not self.window:
                self.notify(f"{p.name} wants to pair. Open SyncPad to answer.")
                self.q.put("show")
        elif e.kind == "sas":
            # start_pair() returned "------" at once; the real code follows when both laptops know it.
            self.emit("link_sas", {"peer": peer_dict(p) if p else None, "code": str(e.data or "")})
            return
        elif e.kind in ("code", "code_gone", "code_failed"):
            self.emit("link_" + e.kind, e.data)
            return
        elif e.kind == "file_offer":
            if e.data["id"] in self.asks:
                self.waiting[e.data["id"]] = ("file_offer", e.data)
                self.emit("file_offer", e.data)
            if not self.window:
                self.notify(f"{p.name if p else 'A laptop'} is sending files. Open SyncPad to answer.")
                self.q.put("show")
            return
        elif e.kind == "warn":
            self.say(str(e.data), "warn")
        self.dirty.add("link")

    # ---- incoming files from another laptop ("ask" permission)
    def ask_file(self, peer_id, offer, timeout=60.0) -> bool:
        """Called on the link's thread (linkclip.on_ask): shows Accept / Decline and waits for the answer."""
        ask_id = "%x" % (int(time.monotonic() * 1000) ^ id(offer))
        ev = threading.Event()
        self.asks[ask_id] = [ev, False]
        p = self.peers.get(peer_id)
        files = offer.get("files") if isinstance(offer, dict) else None
        files = [f for f in files or [] if isinstance(f, dict)]
        self._link_in(LinkEvent("file_offer", p, {
            "id": ask_id, "from": p.name if p else "A laptop", "names": [str(f.get("name", "file")) for f in files][:6],
            "count": len(files), "size": size_text(sum(int(f.get("size", 0) or 0) for f in files))}))
        ev.wait(timeout)
        if self.waiting.pop(ask_id, None) and not ev.is_set():
            self.emit("file_offer_gone", ask_id)
        return bool(self.asks.pop(ask_id, [None, False])[1])

    def answer_file(self, ask_id, accept):
        a = self.asks.get(ask_id)
        if not a:
            return False
        self.waiting.pop(ask_id, None)
        a[1] = accept
        a[0].set()
        return True

    def _told_in_tray(self, text):
        """Something chosen in the tray menu happened. With the window closed only the popup can say so."""
        fn = None if self.window else getattr(self.link, "notice", None)
        if fn:
            fn(text)
        else:
            self.say(text)

    def _link_menu(self, what):
        if what == "release":
            self.link.release()
            self._told_in_tray("Control released")
        elif what == "pause":
            on = not self.config.settings.get("link_paused")
            self.set_link_option("paused", on)
            self.dirty.add("link")
            self._told_in_tray("Link paused" if on else "Link resumed")
        elif what == "open":
            self.show()
            self.emit("go", "laptops")

    # ---------------------------------------------------------------- actions
    def set_setting(self, key, value):
        s, on = self.config.settings, bool(value)
        if key == "usb":
            s["usb"] = self.usb.enabled = on
        elif key == "clipsync":
            s["clipsync"] = on
        elif key == "remote":
            s["remote"] = on
            if not on and self.server.remote:
                for link in list(self.server.remote.links.values()):
                    link.close()
        elif key == "updates":
            s["updates"] = on
        elif key == "autostart":
            set_autostart(on)
        elif key == "startpanel":
            s["startpanel"] = on
            self._panel()
        elif key == "helper":
            self._set_helper(on)
            return self.settings_state()
        elif key == "ui":
            s["ui"] = "classic" if value == "classic" else "web"
            self.say("The classic window is used from the next start" if s["ui"] == "classic" else "The new window stays on")
        else:
            return self.settings_state()
        self.config.save()
        self.dirty |= {"settings", "status"}
        return self.settings_state()

    def _set_helper(self, on):
        """Installing or removing the helper needs administrator rights: Windows asks first."""
        from . import agent
        if not getattr(sys, "frozen", False):
            self.say("This works in the installed app, not when run from source", "warn")
        elif agent.start_elevated("--install-helper" if on else "--uninstall-helper",
                                  lambda ok, msg: self.q.put(("event", ("Done. SyncPad now works on the lock screen and in admin windows."
                                                                       if on else "Done. The lock-screen helper is removed.") if ok
                                                              else f"That did not work: {msg or 'see C:\\ProgramData\\SyncPad\\helper.log'}"))):
            self.say("Approve the Windows prompt")
        else:
            self.say("Not changed: the Windows prompt was declined", "warn")

        def later():
            for d in (4, 6, 15):
                time.sleep(d)
                self.dirty.add("settings")
        threading.Thread(target=later, daemon=True).start()

    def update_helper(self):
        from . import agent
        self.helper_old = False
        if agent.start_elevated("--install-helper", lambda ok, msg: self.q.put(("event", "Lock-screen helper updated" if ok else f"That did not work: {msg}"))):
            self.say("Approve the Windows prompt")
        else:
            self.helper_old = True
            self.say("Not changed: the Windows prompt was declined", "warn")
        self.dirty.add("update")

    def event_click(self):
        u = self.updater
        if self.helper_old:
            self.update_helper()
        elif u.state == "ready":
            self.update_now()
        elif u.state == "available":
            os.startfile(SITE + "/#download")

    def version_click(self, state=""):
        """[state]: what the window showed when it was clicked, so that only a click on Cancel cancels."""
        u = self.updater
        if state == "downloading":
            u.cancel()
        elif u.state == "ready":
            self.update_now()
        elif u.state == "available":
            os.startfile(SITE + "/#download")
        else:
            u.check_now()
            self.dirty.add("update")

    def update_now(self):
        try:
            if self.updater.apply():
                self.q.put("quit")
        except OSError:
            self.say("The update could not be installed. Get it from the website instead.", "warn")

    def speed_test(self):
        """Measured against Cloudflare's nearest server, like the phone's test."""
        if self.speed_state.get("phase") in ("ping", "download", "upload"):
            return
        from .speed import SpeedTest
        self.speed_state = {"phase": "ping"}
        self.emit("speed", self.speed_state)
        t = SpeedTest(lambda st: (setattr(self, "speed_state", dict(st)), self.q.put("speed")))
        threading.Thread(target=t.run, daemon=True, name="syncpad-speed").start()

    def transfer(self, tid):
        return next((t for t in list(self.server.transfers) if id(t) == int(tid)), None)

    def open_path(self, path):
        # Programs sent from the phone are shown in their folder, never run from here.
        p = Path(path)
        if p.suffix.lower() in RUNNABLE:
            os.startfile(p.parent)
        elif p.exists():
            os.startfile(p)
        else:
            self.say("That file has been moved or deleted", "warn")

    def send(self, paths, target="send"):
        """target: "phone:<id>" or "laptop:<id>", else whoever is there: the phone first."""
        paths = [str(p) for p in paths if os.path.exists(p)]
        if not paths:
            return
        kind, _, did = target.partition(":")
        if kind == "code":
            threading.Thread(target=self._offer_code, args=(paths,), daemon=True, name="syncpad-code").start()
            return
        if kind == "send" and not self.server.all_sessions():
            live = [p for p in self.peers.values() if p.status in ("connected", "control", "locked")]
            if len(live) == 1:
                kind, did = "laptop", live[0].id
        if kind == "laptop":
            threading.Thread(target=self._send_laptop, args=(paths, did), daemon=True, name="syncpad-send").start()
            return
        try:
            device = bytes.fromhex(did) if did else None
        except ValueError:
            device = None
        if did and device not in self.config.devices:       # forgotten meanwhile: never to another phone instead
            self.say("That phone is no longer paired", "warn")
            return
        sent = 0
        for p in paths:
            try:
                self.server.offer(p, device)
                sent += 1
            except OSError:
                self.say(f"Cannot read {os.path.basename(p)}", "warn")
        if sent and not self.server.all_sessions():
            self.say("It goes as soon as your phone connects")

    def _offer_code(self, paths):
        try:
            self.emit("code_new", self.codes.offer(paths))
        except ValueError as e:
            self.say(str(e), "warn")

    def _send_laptop(self, paths, did):
        """On its own thread: a big folder takes a moment to look through."""
        p = self.peers.get(did)
        drag = getattr(getattr(self.server, "link", None), "drag", None)
        try:
            if drag is None or p is None:
                raise ValueError("That laptop is not connected")
            drag.send(bytes.fromhex(did), paths)
        except (ValueError, OSError) as e:
            self.say(str(e) or "That could not be sent", "warn")

    def forget(self, did):
        """`did` is the id as the page has it: hex."""
        try:
            did = bytes.fromhex(did)
        except ValueError:
            return
        peer = self.config.devices.get(did, {}).get("remote", "")
        try:
            self.config.forget(did)
        except OSError:                         # not on the disk yet, but its connections end all the same
            self.say("The settings could not be saved. Forget the phone again.", "warn")
        if getattr(self.server, "rights", None):
            self.server.rights.forget(did)
            self.server.forgotten(did)
        if getattr(self.server, "notes", None):
            self.server.notes.forget(did)
        if peer and self.server.remote:
            self.server.remote.drop(peer)
        for s in self.server.all_sessions():
            if s.device_id == did:
                s.close()
        if getattr(self.server, "phones", None):
            self.server.phones.refresh()
        self.dirty |= {"devices", "status"}

    def notify(self, text):
        if self.tray:
            try:
                self.tray.notify(text, "SyncPad")
            except Exception:
                pass

    # ---------------------------------------------------------------- phone storage
    phone_path = ""

    def phone_job(self, kind, *args):
        self.phone_jobs.put((kind, args))

    def phone_send(self, paths):
        """Files dropped on the phone's folder go into it."""
        if not self.phone_path:
            self.say("Open a phone folder first, then drop files into it")
            return
        for p in paths:
            if os.path.isfile(p):
                self.phone_job("put", p, self.phone_path)
            else:
                self.say("Folders cannot be sent yet. Zip them first.", "warn")

    def _phone_worker(self):
        from .server import PhoneError
        while True:
            kind, args = self.phone_jobs.get()
            try:
                self._phone_do(kind, *args)
            except PhoneError as e:
                self.emit("phone_error", str(e)) if kind == "list" else self.say(str(e), "warn")
            except OSError as e:
                msg = e.strerror or "That did not work"
                self.emit("phone_error", msg) if kind == "list" else self.say(msg, "warn")
            except Exception as e:
                self.say(f"That did not work: {e}", "warn")

    def _phone_do(self, kind, *a):
        srv = self.server
        if kind == "list":
            path = a[0] or ""
            v = srv.phone_list(path)
            items = sorted((i for i in v.get("items", []) if isinstance(i, dict) and i.get("n")),
                           key=lambda i: (not i.get("d"), str(i["n"]).lower()))
            self.phone_path = path
            name = str(v.get("name") or path.rstrip("/").rsplit("/", 1)[-1]) if path else "Phone storage"
            self.emit("phone_list", {"path": path, "parent": v.get("parent"), "name": name[:60],
                                     "items": [{"n": str(i["n"]), "d": bool(i.get("d")), "s": int(i.get("s", -1) or -1),
                                                "t": i.get("t"), "p": i.get("p") or (path.rstrip("/") + "/" + str(i["n"]))} for i in items]})
        elif kind == "open":
            path, name, size = a
            import tempfile
            if self.temp is None:
                self.temp = Path(tempfile.mkdtemp(prefix="SyncPad-"))
            self.say(f"Opening {name}")
            got = srv.phone_get(path, str(name), int(size), self.temp)
            if got.suffix.lower() in RUNNABLE:
                os.startfile(got.parent)
            else:
                try:
                    os.startfile(got)
                except OSError:
                    os.startfile(got.parent)
        elif kind == "save":
            path, name, size = a
            got = srv.phone_get(path, str(name), int(size), srv.save_dir())
            self.say(f"Saved {got.name} to Downloads\\SyncPad", "ok")
        elif kind == "put":
            p, here = a
            srv.phone_put(Path(p), here)
            self.say(f"Sent {os.path.basename(p)}", "ok")
            if here == self.phone_path:
                self._phone_do("list", here)
        elif kind == "explorer":
            import subprocess
            from .phonetab import EXPLORER
            from .system import tool
            self.say("Looking for the phone in Windows")
            try:
                r = subprocess.run([tool("powershell.exe"), "-NoProfile", "-NonInteractive", "-Command", EXPLORER], capture_output=True,
                                   text=True, timeout=25, creationflags=0x08000000, stdin=subprocess.DEVNULL)
                ok = "ok" in r.stdout
            except subprocess.SubprocessError:
                ok = False
            if not ok:
                self.say("Plug the phone in and set its USB mode to File transfer")

    # ---------------------------------------------------------------- tray
    def _tray(self):
        self.tray = None
        try:
            import pystray
            self.tray = pystray.Icon("SyncPad", icon_image(), "SyncPad", pystray.Menu(
                pystray.MenuItem("Open SyncPad", lambda: self.q.put("show"), default=True),
                pystray.MenuItem("Phone panel", lambda: self.panel and self.panel.toggle(), visible=lambda item: self.panel is not None and self.panel.on),
                pystray.MenuItem("Laptops", pystray.Menu(
                    pystray.MenuItem("Release control", lambda: self.q.put(("link", "release"))),
                    pystray.MenuItem("Pause link", lambda: self.q.put(("link", "pause")),
                                     checked=lambda item: bool(self.config.settings.get("link_paused"))),
                    pystray.MenuItem("Arrange screens", lambda: self.q.put(("link", "open"))))),
                pystray.MenuItem("Quit", lambda: self.q.put("quit"))))
            self.tray.run_detached()
        except Exception:
            self.tray = None
