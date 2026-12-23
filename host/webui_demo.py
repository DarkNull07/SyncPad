"""The WebView2 window with a stub server and linkui.FakeBackend, for looking at it and for screenshots.

    host/.venv/Scripts/python host/webui_demo.py            # opens the window; close it to stop
    host/.venv/Scripts/python host/webui_demo.py --shots DIR # walks every section in both themes, saves PNGs, closes

Nothing here touches the real settings, the tray-less window is closed at the end, and no network is used.
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="syncpad-demo-")      # window.log goes here, not the real one

from syncpad import webapp  # noqa: E402
from syncpad.linkui import FakeBackend  # noqa: E402


class StubConfig:
    def __init__(self, theme):
        self.settings = {"usb": True, "clipsync": True, "remote": True, "updates": False, "theme": theme,
                         "window": "1040x700", "zoomed": False}
        self.devices = {b"\x01" * 16: {"name": "Pixel 8", "seen": time.time()}, b"\x02" * 16: {"name": "Pixel 8", "seen": time.time() - 200000},
                        b"\x03" * 16: {"name": "Galaxy S24", "seen": time.time() - 90000}}     # bytes, as in Config

    def pair_link(self, port):
        return f"syncpad://pair?h=demo-laptop&p={port}&k=0123456789abcdef"

    def save(self):
        pass

    def forget(self, did):
        self.devices.pop(did, None)


class StubSession:
    device_id, model, via, mirror, sound, cable = b"\x01" * 16, "Pixel 8", "Wi-Fi", 1, 1, False

    def close(self):
        pass


class StubTransfer:
    def __init__(self, name, state, done, size, to_phone):
        self.name, self.state, self.done, self.size, self.to_phone, self.path = name, state, done, size, to_phone, None


class StubServer:
    port = 47123
    remote = None
    clip = None
    viewers: list = []

    def __init__(self, link):
        self.link_backend = link
        self.on_change = self.on_event = self.on_record = self.on_alert = lambda *a: None
        mb = 1 << 20
        self.transfers = [StubTransfer("Holiday video.mp4", "active", 210 * mb, 512 * mb, True),
                          StubTransfer("Scan 2026-12-20.pdf", "done", 3 * mb, 3 * mb, False),
                          StubTransfer("Slides final.pptx", "waiting", 0, 18 * mb, True)]

    def all_sessions(self):
        return [StubSession()]

    def save_dir(self):
        return tempfile.gettempdir()

    def offer(self, p):
        pass

    def withdraw(self, t):
        self.transfers.remove(t)

    def stop(self):
        pass

    def phone_list(self, path):
        return {"name": "Phone storage", "parent": None, "items": [
            {"n": "DCIM", "d": True}, {"n": "Download", "d": True}, {"n": "Music", "d": True},
            {"n": "notes.txt", "s": 2048}, {"n": "IMG_2041.jpg", "s": 3_400_000}]}


class StubUsb:
    adb, waiting, ready, enabled = "adb", False, [], False
    on_change = None

    def pair(self, link):
        return True


def capture(app, path):
    """The window's pixels as they are on screen (it is in front while the demo runs)."""
    import ctypes
    from ctypes import wintypes
    from PIL import ImageGrab
    r = wintypes.RECT()
    ctypes.windll.user32.GetWindowRect(app.hwnd(), ctypes.byref(r))
    ImageGrab.grab(bbox=(r.left, r.top, r.right, r.bottom), all_screens=True).save(path)
    print("saved", path, flush=True)


def tour(app, out: Path):
    """Every section in both themes, then the moments that move."""
    out.mkdir(parents=True, exist_ok=True)
    while not app.page_ready:
        time.sleep(0.1)
    time.sleep(1.2)
    js = app.window.evaluate_js
    app.raise_window()

    def shot(name, wait=0.9):
        time.sleep(wait)
        capture(app, out / f"{name}.png")

    sections = ["home", "phones", "laptops", "files", "screen", "clip", "p2p", "settings"]
    for theme in ("dark", "light"):
        js(f"SP.theme.set('{theme}', null)")
        time.sleep(1.0)
        for s in sections:
            js(f"SP.go('{s}')")
            shot(f"{theme}-{s}")
        js("document.querySelector('#morebtn').click()")
        shot(f"{theme}-more", 0.6)
        js("document.body.click()")
        js("SP.pal.show(true)")
        shot(f"{theme}-palette", 0.5)
        js("document.querySelector('#palin').value='view';document.querySelector('#palin').dispatchEvent(new Event('input'))")
        shot(f"{theme}-palette-search", 0.4)
        js("SP.pal.show(false)")

    # the circular reveal, caught half way (light -> dark from the title bar's toggle)
    js("SP.go('home')")
    time.sleep(0.8)
    js("document.querySelector('#thm').click()")
    time.sleep(0.22)
    capture(app, out / "reveal-mid.png")
    time.sleep(1.0)
    capture(app, out / "reveal-end.png")

    # a monitor drag on the arrangement, with the edge glow, and the drop
    js("SP.go('laptops')")
    time.sleep(1.0)
    pos = js("(()=>{const e=document.querySelector('.lap.peer');const r=e.getBoundingClientRect();return [r.left+r.width/2,r.top+r.height/2]})()")
    js(f"""(()=>{{const e=document.querySelector('.lap.peer');const o={{bubbles:true,pointerId:1,button:0,clientX:{pos[0]},clientY:{pos[1]}}};
        e.setPointerCapture=()=>{{}};e.dispatchEvent(new PointerEvent('pointerdown',o));
        window.__drag=(dx,dy)=>e.dispatchEvent(new PointerEvent('pointermove',{{...o,clientX:{pos[0]}+dx,clientY:{pos[1]}+dy}}));
        window.__drop=(dx,dy)=>e.dispatchEvent(new PointerEvent('pointerup',{{...o,clientX:{pos[0]}+dx,clientY:{pos[1]}+dy}}));}})()""")
    for i in range(1, 13):
        js(f"__drag({-i * 6},{i * 9})")
        time.sleep(0.03)
    capture(app, out / "drag-mid.png")
    js("__drop(-72,108)")
    shot("drag-dropped", 1.2)

    # pairing: discover, pick, "------", the code from the "sas" event, paired
    js("document.querySelector('#l-add').click()")
    shot("pair-scan", 2.8)
    js("document.querySelector('#found [data-peer]').click()")
    shot("pair-waiting-code", 0.25)
    shot("pair-code", 1.0)
    shot("pair-done", 3.4)
    js("document.querySelector('[data-done]')?.click()")
    time.sleep(0.6)

    # permission on this laptop when another one asks, and an incoming file prompt
    from syncpad.linkui import LinkEvent, PeerInfo
    app.link.cb(LinkEvent("request", PeerInfo("fp-desk", "Desk PC", "192.168.1.10"), "482913"))
    shot("permission", 1.2)
    js("document.querySelector('[data-deny]').click()")
    time.sleep(0.6)
    got = {}
    threading.Thread(target=lambda: got.setdefault("ok", app.ask_file("fp-travel", {"files": [
        {"name": "Budget 2027.xlsx", "size": 240_000}, {"name": "Photo.jpg", "size": 2_400_000}]})), daemon=True).start()
    shot("file-offer", 1.2)
    js("document.querySelector('[data-ok]').click()")
    shot("file-accepted", 0.8)
    print("file offer answered:", got.get("ok"), flush=True)
    js("SP.go('laptops')")
    time.sleep(0.6)
    js("document.querySelector('#peerlist [data-view]').click()")
    time.sleep(0.4)
    print("open_window called for:", getattr(app.link, "opened", None), flush=True)
    app.q.put("quit")


def show_test(app):
    """What a second start does: "show" on app.q must bring the minimised window back to the front."""
    import ctypes
    while not app.page_ready:
        time.sleep(0.1)
    time.sleep(0.8)
    app.window.minimize()
    time.sleep(0.8)
    app.q.put("show")
    time.sleep(1.2)
    u = ctypes.windll.user32
    print("foreground is the window:", u.GetForegroundWindow() == app.hwnd(), "iconic:", bool(u.IsIconic(app.hwnd())), flush=True)
    app.q.put("quit")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shots", help="folder for screenshots; the window closes when done")
    ap.add_argument("--theme", default="dark")
    ap.add_argument("--show-test", action="store_true", help="minimise, ask to show like a second start, report, close")
    a = ap.parse_args()
    from syncpad.winput import set_dpi_aware
    set_dpi_aware()
    webapp.tidy = lambda: None
    webapp.WebApp._tray = lambda self: setattr(self, "tray", None)      # no icon left in the user's tray
    link = FakeBackend()
    app = webapp.WebApp(StubConfig(a.theme), StubServer(link), StubUsb())
    app.close_window = lambda: app.q.put("quit")
    if a.shots:
        threading.Thread(target=tour, args=(app, Path(a.shots)), daemon=True).start()
    if a.show_test:
        threading.Thread(target=show_test, args=(app,), daemon=True).start()
    app.run()


if __name__ == "__main__":
    main()
