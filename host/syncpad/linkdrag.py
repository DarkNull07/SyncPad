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

send() is the same without a drag: the window's "Send files". The offer then says "inbox": true, and the
files go to the other laptop's folder for received files; a file may name its folders ("dir"). That laptop
answers {"id","ended": "ok" | "no" | "failed"}. Laptops without the "resume" capability get a drag that was let go.
"""
import json
import os
import threading
import time
from pathlib import Path

from .linkclip import MAX_FILES, RESUME, Cancelled
from .wire import L_DRAG

FRESH = 1.5            # a file list seen on a strip this recently still goes along with a crossing
GHOST_WAIT = 120.0     # an undropped ghost goes away after this long
ANSWER_WAIT = 90.0     # nobody answered "may these files come in?"


def spread(paths) -> tuple:
    """Files and folders as (files, for each the folders it goes in)."""
    files, dirs = [], []
    for p in map(os.path.abspath, paths):
        if os.path.isfile(p):
            files.append(p)
            dirs.append("")
        elif os.path.isdir(p):
            base = os.path.dirname(p.rstrip("\\/"))
            for folder, subs, names in os.walk(p):
                # A junction could lead out of the folder, or round in circles.
                subs[:] = [d for d in subs if not os.path.islink(os.path.join(folder, d)) and not os.path.isjunction(os.path.join(folder, d))]
                for n in names:
                    files.append(os.path.join(folder, n))
                    dirs.append(os.path.relpath(folder, base).replace("\\", "/"))
                if len(files) > MAX_FILES:
                    raise ValueError(f"More than {MAX_FILES} files. Zip the folder first")
    return files, dirs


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
        self.inbox = {}             # (peer, offer id) -> Transfer coming in from send() over there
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

    def stayed(self):
        """Control did not go over after all, or came back without the edge: the card over there goes away."""
        with self._lock:
            out, self.out = self.out, None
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

    # ---- sending without a drag
    def send(self, peer, paths):
        """Files and folders to that laptop's folder for received files. The Transfer; ValueError says why not."""
        from .server import Transfer
        clip = getattr(self.link, "clip", None)
        if clip is None or not self.link.config.settings.get("link_files", True):
            raise ValueError("Sending files is off, under Laptops")
        if peer not in self.link.connected_peers():
            raise ValueError("That laptop is not connected")
        new = "resume" in self.link.caps_of(peer)
        files, dirs = spread(paths)
        if not files:
            raise ValueError("There is nothing in it to send")
        if not new and (any(dirs) or len(files) > 200):
            raise ValueError("Update SyncPad on the other laptop to send folders")
        oid, offer = clip.register_files(files, dirs, kind="send")
        name = os.path.basename(os.path.abspath(paths[0])) if len(paths) == 1 else f"{len(paths)} items" if any(dirs) else f"{len(files)} files"
        t = Transfer(name, offer["size"], True, "waiting")
        t.peer, t.count = peer, len(files)
        clip.sending[(peer, oid)] = t
        self.link.server.transfers.appendleft(t)
        self._send(peer, {"id": oid, "files": offer["files"], "size": offer["size"], "count": len(files), "inbox": True})
        if not new:
            self._send(peer, {"id": oid, "drop": True})
        threading.Thread(target=self._see_off, args=(peer, oid, t), daemon=True, name="syncpad-link-seeoff").start()
        return t

    def _see_off(self, peer, oid, t):
        """Until the transfer is over, however it ends."""
        clip, began, gone = self.link.clip, time.monotonic(), None
        while t.state in ("waiting", "active"):
            if self._stop.wait(0.25):
                break
            now = time.monotonic()
            gone = (gone or now) if peer not in self.link.connected_peers() else None
            t.stalled = gone is not None
            if t.cancelled:
                t.state, t.note = "failed", "Cancelled"
                self._send(peer, {"id": oid, "cancel": True})
            elif gone and now - gone > RESUME + 10 or t.state == "waiting" and now - began > ANSWER_WAIT:
                t.state, t.note = "failed", "Connection lost" if gone else "Nobody answered"
        t.stalled = False
        clip.sending.pop((peer, oid), None)
        clip.forget_offer(oid)
        with clip._lock:
            clip._runs.pop((peer, oid), None)

    def _ended(self, peer, oid, how):
        t = self.link.clip.sending.get((peer, oid)) if getattr(self.link, "clip", None) else None
        if t is None or t.state not in ("waiting", "active"):
            return
        if how == "ok":
            t.done, t.state = t.size, "done"
        else:
            t.note, t.state = {"no": "Declined", "stopped": "Stopped there"}.get(how, "Not saved there"), "failed"

    def _inbox(self, peer, offer):
        """Files another laptop sends from its window: into the folder for received files."""
        from .server import Transfer, safe_name
        clip, oid, files = self.link.clip, offer["id"], offer["files"]
        if self.link.config.host_perms(peer).get("files") is not True and not clip.on_ask(peer.hex(), offer):
            self._send(peer, {"id": oid, "ended": "no"})
            return
        tops = {str(f.get("dir", "")).split("/")[0] or f["name"] for f in files}
        t = Transfer(safe_name(tops.pop()) if len(tops) == 1 else f"{len(files)} files", offer["size"], False, "active")
        t.peer, t.count = peer, len(files)
        with self._lock:
            self.inbox[(peer, oid)] = t
        self.link.server.transfers.appendleft(t)

        def progress(done, total):
            t.done = done
        how = "failed"
        try:
            folder = self.link.server.save_dir()
            paths = clip.fetch(peer, oid, folder=folder, clipboard=False, on_progress=progress, cancelled=lambda: t.cancelled)
            if paths:
                t.done, how = t.size, "ok"
                t.path = paths[0] if len(paths) == 1 and not files[0].get("dir") else self._top(folder, paths)
        except Cancelled:
            how, t.note = "stopped", "Cancelled"
        except (OSError, ValueError, TypeError):
            pass
        with self._lock:
            self.inbox.pop((peer, oid), None)
        t.state = "done" if how == "ok" else "failed"
        self._send(peer, {"id": oid, "ended": how})
        if how == "ok":
            self.on_event(f"Received {t.name}")

    @staticmethod
    def _top(folder, paths):
        """What to open afterwards: the one folder that came, else the folder it is all in."""
        tops = {Path(p).relative_to(folder).parts[0] for p in paths}
        one = folder / tops.pop() if len(tops) == 1 else folder
        return one if one.is_dir() else folder

    # ---- a drag from the other laptop
    def on_message(self, peer, data):
        try:
            m = json.loads(data[1:])
        except ValueError:
            return
        if not isinstance(m, dict):
            return
        oid = str(m.get("id", ""))[:6]
        if "ended" in m:
            self._ended(peer, oid, str(m["ended"]))
            return
        if m.get("cancel") and (coming := self.inbox.get((peer, oid))) is not None:
            coming.cancelled = True
            return
        if isinstance(m.get("files"), list):
            files = [{"name": str(f.get("name", "file"))[:255], "size": max(0, int(f.get("size", 0))), **({"dir": str(f["dir"])[:1000]} if f.get("dir") else {})}
                     for f in m["files"][:MAX_FILES] if isinstance(f, dict)]
            if not files:
                return
            clip = getattr(self.link, "clip", None)
            if clip is None or not self._allowed(peer):
                if m.get("inbox"):
                    self._send(peer, {"id": oid, "ended": "no"})
                return
            offer = {"id": oid, "formats": ["files"], "files": files, "size": sum(f["size"] for f in files)}
            clip.keep(peer, oid, offer)
            if m.get("inbox"):
                threading.Thread(target=self._inbox, args=(peer, offer), daemon=True, name="syncpad-link-inbox").start()
                return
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
