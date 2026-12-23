"""Dragging files from one laptop's Explorer across the edge onto the other (Link phase 5).

Where the drag starts, thin invisible OLE drop targets sit on the screen edges while the left button
is down (windrag.EdgeStrips). An Explorer drag reaching one tells us its files (CF_HDROP). When the
cursor then crosses, the file list goes to the other laptop as L_DRAG on the control stream; that
laptop shows a ghost card following its cursor. On the drop it picks the folder under the cursor
(an Explorer window's folder, else the Desktop) and fetches the files on the bulk stream, showing
progress on the card.

Both ways work:
  A -> B: A's drag loop is still running when the button comes up on A (A's OS saw the press, so the
          release stays on A, see LinkController.key). The parked cursor sits on our edge strip, so the
          drop lands on it: A sends L_DRAG {"drop"} and B drops at its own cursor.
  B -> A: the drag runs on B (injected press). Crossing back, B releases everything, which ends B's
          drag on its strip (ignored). A's OS never saw that press, so the release on A is caught by a
          low-level mouse hook while the ghost is up.

L_DRAG JSON: {"id","files":[{"name","size"}],"size","count"} | {"id","drop":true} | {"id","cancel":true}
"""
import json
import os
import threading
import time
from pathlib import Path

from .wire import L_DRAG

FRESH = 1.5            # a file list seen on a strip this recently still goes along with a crossing
GHOST_WAIT = 120.0     # an undropped ghost goes away after this long


def human_size(n: int) -> str:
    n = float(n)
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{int(n)} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def summary(files) -> tuple:
    """Card title and size line for an offer's file list."""
    n = len(files)
    title = str(files[0]["name"]) if n == 1 else f"{n} files"
    return title, human_size(sum(int(f.get("size", 0)) for f in files))


class NullNative:
    """No windows: what tests and non-Windows use unless they pass their own."""

    def start(self, on_enter, on_leave, on_drop):
        pass

    def stop(self):
        pass

    def ghost_show(self, title, sub, count):
        pass

    def ghost_progress(self, frac, sub):
        pass

    def ghost_done(self, text, ok=True):
        pass

    def ghost_hide(self):
        pass

    def watch_up(self, cb):
        pass

    def cursor(self):
        return (0, 0)

    def folder_at(self, x, y):
        return None

    def desktop(self):
        return str(Path.home() / "Desktop")


class DragManager:
    def __init__(self, link, native=None):
        self.link = link
        if native is None:
            try:
                from .windrag import WinDragNative
                native = WinDragNative()
            except (OSError, AttributeError, ImportError):
                native = NullNative()
        self.native = native
        self._lock = threading.RLock()
        self.over = None            # (files, time) of an Explorer drag on our edge strip, here
        self.out = None             # (peer, offer id): our drag went across
        self.inc = None             # {peer, id, offer, dropped, t}: a drag that came here
        self.on_event = lambda s: None
        self._stop = threading.Event()
        self._came = threading.Event()      # self.inc was set, or stop()
        self._near = False                  # what the strips last heard from anybody()

    def on_edge(self) -> bool:
        """Files are being dragged and the drag is on this laptop's edge right now."""
        over = self.over
        return bool(over and over[0] and time.monotonic() - over[1] <= FRESH)

    def _allowed(self, peer) -> bool:
        cfg = self.link.config
        return bool(cfg.settings.get("link_files", True)) and bool(cfg.host_perms(peer).get("files", "ask"))

    def _controls_us(self, peer) -> bool:
        t = getattr(self.link, "target", None)
        by = t.controlled_by() if t is not None else None
        return bool(by and by[0] == peer)

    def _we_control(self, peer) -> bool:
        c = getattr(self.link, "controllers", {}).get(peer)
        return c is not None and bool(getattr(c, "entered", False))

    def start(self):
        more = {"wanted": self.anybody} if hasattr(self.native, "wake") else {}
        self.native.start(self._strip_enter, self._strip_leave, self._strip_drop, **more)
        threading.Thread(target=self._reaper, daemon=True, name="syncpad-link-drag").start()
        return self

    def stop(self):
        self._stop.set()
        self._came.set()
        self.native.stop()
        self.native.ghost_hide()

    def anybody(self) -> bool:
        """A laptop is connected, whoever called: files may be dragged there."""
        t = getattr(self.link, "target", None)
        return bool(t is not None and t.sessions) or any(
            c.connected for c in list(getattr(self.link, "controllers", {}).values()))

    def changed(self):
        """A laptop may have come or gone: the edge strips only look at the mouse while one is there."""
        near = self.anybody()
        if near != self._near:
            self._near = near
            wake = getattr(self.native, "wake", None)
            if wake:
                wake()

    # ---- the drag on this laptop (edge strips)
    def _strip_enter(self, files):
        with self._lock:
            self.over = ([str(f) for f in files if os.path.isfile(f)][:200], time.monotonic())

    def _strip_leave(self):
        with self._lock:
            out, self.out, self.over = self.out, None, None
        if out:
            self._send(out[0], {"id": out[1], "cancel": True})

    def _strip_drop(self):
        """Our edge strip got the drop. On the controller that is the person letting go over there."""
        with self._lock:
            out, self.out, self.over = self.out, None, None
        if not out:
            return
        cur = getattr(self.link, "current", None)
        if cur is not None and cur.device_id == out[0]:
            self._send(out[0], {"id": out[1], "drop": True})
        # Otherwise this laptop is the target and crossing back released the button (B -> A): the
        # drop on the other side comes from that laptop's own mouse hook.

    def crossing(self, peer):
        """Control is crossing to (or back to) that laptop. Files being dragged go along."""
        with self._lock:
            self._hide_incoming()
            over = self.over
            if not over or not over[0] or time.monotonic() - over[1] > FRESH:
                return
            if not self._allowed(peer):
                return
            clip = getattr(self.link, "clip", None)
            if clip is None:
                return
            oid, offer = clip.register_files(over[0])
            self.out = (peer, oid)
        self._send(peer, {"id": oid, "files": offer["files"], "size": offer["size"], "count": len(offer["files"])})

    def _send(self, peer, m):
        self.link.send_to(peer, bytes([L_DRAG]) + json.dumps(m).encode(), bulk=False)

    # ---- a drag from the other laptop
    def on_message(self, peer, data):
        try:
            m = json.loads(data[1:])
        except ValueError:
            return
        if not isinstance(m, dict):
            return
        oid = str(m.get("id", ""))[:6]
        if isinstance(m.get("files"), list):
            files = [{"name": str(f.get("name", "file"))[:255], "size": int(f.get("size", 0))}
                     for f in m["files"][:200] if isinstance(f, dict)]
            if not files:
                return
            clip = getattr(self.link, "clip", None)
            if clip is None or not self._allowed(peer):
                return
            offer = {"id": oid, "formats": ["files"], "files": files, "size": sum(f["size"] for f in files)}
            with clip._lock:
                clip._pending[(peer, oid)] = offer
            with self._lock:
                self.inc = {"peer": peer, "id": oid, "offer": offer, "dropped": False, "t": time.monotonic(),
                            "ours": self._we_control(peer)}
            self._came.set()
            title, size = summary(files)
            self.native.ghost_show(title, size, len(files))
            self.native.watch_up(self._local_up)
        elif m.get("drop"):
            self.drop(peer, oid, sure=self._controls_us(peer))
        elif m.get("cancel"):
            with self._lock:
                if self.inc and self.inc["id"] == oid and not self.inc["dropped"]:
                    self._hide_incoming()

    def _local_up(self):
        """The left button came up here while the ghost was showing."""
        with self._lock:
            inc = self.inc
        # Only a drag that crossed with the person's own mouse: a click must never accept anybody's files.
        if inc and not inc["dropped"] and (inc["ours"] or self._controls_us(inc["peer"])):
            self.drop(inc["peer"], inc["id"])

    def controlled(self, st):
        """LinkTarget status: control went back to the other laptop before a drop, so hide the ghost."""
        if not st.get("controlled"):
            with self._lock:
                inc = self.inc
                if inc and not inc["dropped"] and (getattr(self.link, "current", None) is None):
                    # B side of A -> B: A took the cursor back; its drag goes on over there.
                    if time.monotonic() - inc["t"] > 0.3:
                        self._hide_incoming()

    def _hide_incoming(self):
        inc, self.inc = self.inc, None
        if inc and not inc["dropped"]:
            self.native.watch_up(None)
            self.native.ghost_hide()

    def drop(self, peer, oid, sure=True):
        """sure: the drop came from whoever has the mouse here. Otherwise the "ask" permission decides."""
        with self._lock:
            inc = self.inc
            if not inc or inc["id"] != oid or inc["peer"] != peer or inc["dropped"]:
                return False
            inc["dropped"] = True
        self.native.watch_up(None)
        x, y = self.native.cursor()
        try:
            folder = self.native.folder_at(x, y)
        except Exception:
            folder = None
        folder = folder or self.native.desktop()
        threading.Thread(target=self._fetch, args=(inc, folder, sure), daemon=True, name="syncpad-link-dropfetch").start()
        return True

    def _fetch(self, inc, folder, sure=True):
        clip = self.link.clip
        if not sure and self.link.config.host_perms(inc["peer"]).get("files") is not True:
            if not clip.on_ask(inc["peer"].hex(), inc["offer"]):
                self.native.ghost_hide()
                with self._lock:
                    if self.inc is inc:
                        self.inc = None
                return
        title, size = summary(inc["offer"]["files"])
        where = Path(folder).name or str(folder)
        self.native.ghost_progress(0.0, f"Copying to {where}")

        def progress(done, total):
            self.native.ghost_progress(done / max(total, 1), f"{human_size(done)} of {human_size(total)}")
        try:
            paths = clip.fetch(inc["peer"], inc["id"], folder=folder, clipboard=False, on_progress=progress)
        except OSError:                     # the folder is read-only, the disk is full
            paths = None
        n = len(inc["offer"]["files"])
        if paths:
            text = f"Copied {title if n == 1 else f'{n} files'} to {where}"
            self.native.ghost_done(text, True)
            self.on_event(text)
        else:
            self.native.ghost_done("Couldn't copy the files", False)
        with self._lock:
            if self.inc is inc:
                self.inc = None
        self.last = paths

    def _reaper(self):
        while not self._stop.is_set():
            if self.inc is None:                        # nothing on its way here: nothing to give up on
                self._came.wait()
                self._came.clear()
                continue
            if self._stop.wait(1.0):
                return
            with self._lock:
                inc = self.inc
                if inc and not inc["dropped"] and time.monotonic() - inc["t"] > GHOST_WAIT:
                    self._hide_incoming()
