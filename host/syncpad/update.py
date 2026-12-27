"""Updates: compares this version with the newest GitHub release.

When a newer one exists, the matching download is fetched in the background,
checked against the release's SHA256SUMS.txt, and kept ready. Nothing changes
until the person chooses to restart; then the new copy takes this one's place.
A download that breaks off, stalls or crawls is tried again and goes on where
it stopped, also after a restart of SyncPad. It can be cancelled at any time.
Run from source, it only says that a new version exists.
"""
import errno
import hashlib
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from .system import patient, tool

REPO = "DarkNull07/SyncPad"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
PAGE = f"https://github.com/{REPO}/releases/latest"        # leads to the newest release; unlike API it has no limit of 60 an hour for each address
SITE = "https://syncpad-dark.vercel.app"
EVERY = 6 * 3600
AGAIN = 15 * 60                 # after a check or a download that did not work
PAUSES = (1, 3, 8, 20, 40)      # between tries that got nothing; after the last one it has failed
STALL = 15                      # no byte for so long: the connection is dropped and made anew
SLOW, SLOW_FOR = 30_000, 20     # bytes a second, over so many seconds: a new connection may be faster
SLOW_TRIES = 3                  # after that it is simply a slow network


class Stopped(Exception):
    """The person cancelled."""


class Damaged(Exception):
    """All of it arrived, but it is not what was published."""


def parse(v: str):
    try:
        return tuple(int(x) for x in v.strip().lstrip("v").split(".")[:3])
    except ValueError:
        return ()


def newer(latest: str, current: str) -> bool:
    a, b = parse(latest), parse(current)
    return bool(a) and bool(b) and a > b


def install_kind():
    """'file' for the one-file exe, 'folder' for the zip's folder, '' when run from source."""
    if not getattr(sys, "frozen", False):
        return ""
    here = Path(sys.executable).resolve().parent
    return "folder" if Path(getattr(sys, "_MEIPASS", "")).resolve().parent == here else "file"


def _get(url, timeout=20, agent="SyncPad"):
    req = urllib.request.Request(url, headers={"User-Agent": agent, "Accept": "application/vnd.github+json"})
    return urllib.request.urlopen(req, timeout=timeout)


class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):
        return None


def _newest(agent):
    """(tag, {name: {"browser_download_url", "size"}}) of the newest release. An address shares its 60 questions an hour to
    GitHub's API with everybody behind it, so the ordinary page is asked first: where it leads names the version."""
    base = PAGE.removesuffix("latest")
    try:
        req = urllib.request.Request(PAGE, headers={"User-Agent": agent}, method="HEAD")
        with urllib.request.build_opener(_Stay).open(req, timeout=15) as r:
            to = r.headers.get("Location") or ""
    except urllib.error.HTTPError as e:              # so Python calls a redirect that is not followed
        to = e.headers.get("Location") or ""
        e.close()
    except (OSError, http.client.HTTPException):
        to = ""
    m = re.fullmatch(re.escape(base) + r"tag/(v?\d+(?:\.\d+){1,3})", to)
    if m:
        return m.group(1), {n: {"browser_download_url": f"{base}download/{m.group(1)}/{n}"} for n in ("SyncPad.exe", "SyncPad-windows.zip", "SHA256SUMS.txt")}
    with _get(API, agent=agent) as r:
        rel = json.load(r)
    if rel.get("draft") or rel.get("prerelease"):
        return "", {}
    return str(rel.get("tag_name", "")), {a.get("name"): a for a in rel.get("assets", [])}


class _Patient:
    """Reads a response, but looks up every second instead of waiting for as long as the network likes."""
    def __init__(self, r):
        self.r, self.raw = r, getattr(r.fp, "raw", None)
        try:
            self.raw._sock.settimeout(1.0)
        except (AttributeError, OSError):
            self.raw = None                # then the timeout of the whole connection has to do

    def read(self):
        """What has come, b"" at the end, None if nothing came for a second."""
        try:
            return self.r.read1(1 << 16)       # not read(): that waits until all of it is there
        except TimeoutError:
            if self.raw is None:
                raise
            self.raw._timeout_occurred = False     # Python would not read on after a timeout; here nothing was lost
            return None


def _reason(e) -> str:
    if isinstance(e, Damaged):
        return "the file arrived damaged"
    if isinstance(e, OSError) and e.errno == errno.ENOSPC:
        return "the disk is full"
    if isinstance(e, PermissionError):
        return "Windows did not let it be saved"
    if isinstance(e, urllib.error.HTTPError):
        return f"GitHub answered with error {e.code}"
    return "the connection kept breaking"


class Updater:
    """[on_change] on every new state; [on_progress] about once a second while downloading. Both on threads of their own."""
    def __init__(self, version, on_change=lambda: None, enabled=lambda: True, on_progress=None):
        self.version, self.on_change, self.enabled = version, on_change, enabled
        self.on_progress = on_progress or on_change
        self.latest = ""          # newest version found, if newer than this one
        self.state = ""           # "", "checking", "current", "available", "downloading", "ready", "failed", "stopped", "offline"
        self.checked = 0.0        # when GitHub last answered
        self.kind = install_kind()
        self.done = self.size = 0      # bytes of the download
        self.rate = 0.0                # bytes a second, lately
        self.why = ""                  # it failed because
        self.waiting = False           # between two tries, or nothing comes
        self._staged = None
        self._busy = False
        self._last = 0.0
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._again = False            # asked for while a cancelled download was still ending
        self._skip = ""                # this version was cancelled: not again until asked for
        self._conn = 0                 # counts the connections of a download
        self._drop = False             # the present one is too slow

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="syncpad-update").start()
        return self

    def _loop(self):
        time.sleep(4)                  # just after start-up, so the window can say where it stands
        while True:
            if self.enabled() and self.due():
                self.check()
            time.sleep(300)

    def due(self) -> bool:
        return time.time() - self._last > (AGAIN if self.state in ("failed", "offline") else EVERY)

    def check_now(self):
        """From the window: look now, in the background. A download that failed or was cancelled goes on."""
        with self._lock:
            if self.state in ("checking", "downloading", "ready"):
                return
            self._skip = ""
            if self._busy:
                self._again = True
                self.state = "checking"
            else:
                threading.Thread(target=self.check, daemon=True, name="syncpad-update-now").start()
        self.on_change()

    def cancel(self):
        """Stops the download. What has arrived is kept for the next time."""
        with self._lock:
            if self.state != "downloading":
                return
            self._stop.set()
            self._skip = self.latest
            self.state = "stopped"
        self.on_change()

    def describe(self):
        """One line for the window: this version, and whether it is the newest."""
        ago = time.time() - self.checked
        when = "just now" if ago < 90 else f"{int(ago // 60)} min ago" if ago < 3600 else f"{int(ago // 3600)} h ago"
        return {
            "checking": "Checking for updates",
            "current": f"Up to date, checked {when}",
            "available": f"{self.latest} is out",
            "downloading": self._progress(),
            "ready": f"{self.latest} is ready to install",
            "failed": f"{self.latest} did not download" + (f": {self.why}" if self.why else ""),
            "stopped": f"Download of {self.latest} cancelled",
            "offline": "GitHub is busy. SyncPad looks again by itself" if self.why == "busy" else "Could not reach GitHub. Is the internet there?",
        }.get(self.state, "Not checked yet")

    def _progress(self):
        s = f"Downloading {self.latest}"
        if self.size:
            s += f": {self.done / 1e6:.1f} of {self.size / 1e6:.1f} MB"
        if self.waiting:
            return s + ", waiting for the connection"
        if self.rate > 0 and self.size:
            left = (self.size - self.done) / self.rate
            s += f", {self.rate / 1e6:.1f} MB/s" if self.rate >= 1e5 else f", {max(1, round(self.rate / 1e3))} kB/s"
            if left >= 20:
                s += f", {round(left / 60)} min left" if left >= 90 else f", {round(left / 10) * 10} s left"
        return s

    def brief(self):
        """The same for the classic window, which has little room."""
        if self.state == "downloading":
            s = self.share()
            return f"Downloading {self.latest}" + (f": {s:.0%}" if s is not None else "") + (", waiting" if self.waiting else "")
        return f"{self.latest} did not download" if self.state == "failed" else self.describe()

    def button(self) -> str:
        """What a click does now, for both windows."""
        return {"ready": "Update now", "available": "Get it", "checking": "Checking", "downloading": "Cancel",
                "failed": "Try again", "stopped": "Download"}.get(self.state, "Check now")

    def share(self):
        """0 to 1 of the download, or None."""
        return min(1.0, self.done / self.size) if self.state == "downloading" and self.size else None

    def check(self):
        with self._lock:
            if self._busy:
                return
            self._busy = True
            self._stop.clear()
        while True:
            self._check()
            with self._lock:
                if not self._again:
                    self._busy = False
                    return
                self._again = False
                self._stop.clear()

    def _check(self):
        self._last = time.time()
        if self.state not in ("ready",):
            self._set("checking")
        try:
            tag, assets = _newest(f"SyncPad/{self.version}")
            self.checked = time.time()
            if not newer(tag, self.version):
                self._set("current")
                return
            latest = tag.lstrip("v")
            if self.state == "ready" and self.latest == latest:
                return
            self.latest = latest
            if not self.kind:
                self._set("available")
                return
            if self._skip == latest:
                self._set("stopped")
                return
            self.done = self.size = 0
            self.rate, self.why, self.waiting = 0.0, "", False
            self._set("downloading")
            self._staged = self._download(assets)
            self._set("ready" if self._staged else "failed")
        except Stopped:
            pass                       # cancel() has said so already
        except Exception as e:         # whatever it is, the window must never stay on "Downloading"
            if self.state == "downloading":
                self.why = _reason(e)
                self._set("failed")
            elif self.state != "ready":            # what is downloaded stays good without a connection
                self.why = "busy" if isinstance(e, urllib.error.HTTPError) else ""
                self._set("offline")

    def _set(self, s):
        with self._lock:
            if self._stop.is_set():
                return
            self.state = s
        self.on_change()

    def _download(self, assets):
        name = "SyncPad.exe" if self.kind == "file" else "SyncPad-windows.zip"
        if name not in assets or "SHA256SUMS.txt" not in assets:
            self.why = "the release is not complete yet"
            return None
        got = []
        self._tries(lambda: got.append(self._small(assets["SHA256SUMS.txt"]["browser_download_url"])) or True)
        sums = dict(reversed(line.split("  ", 1)) for line in got[-1].decode("utf-8").splitlines() if "  " in line)
        want = sums.get(name)
        if not want:
            self.why = "the release is not complete yet"
            return None
        folder = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "SyncPad" / "update"
        folder.mkdir(parents=True, exist_ok=True)
        dest, part = folder / name, folder / f"{name}.{want[:16]}.part"      # named after its content, so another version never goes on in it
        for p in folder.iterdir():
            if p not in (dest, part):
                shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)
        self.size = int(assets[name].get("size") or 0)
        if not (dest.exists() and _sha(dest) == want):                       # it may be there from before a restart
            dest.unlink(missing_ok=True)
            self._fetch(assets[name]["browser_download_url"], part)
            if _sha(part) != want:
                part.unlink(missing_ok=True)
                self.done = 0
                self._fetch(assets[name]["browser_download_url"], part)      # once more from the start
                if _sha(part) != want:
                    part.unlink(missing_ok=True)
                    raise Damaged
            patient(part.replace, dest)
        if self._stop.is_set():
            raise Stopped
        if self.kind == "folder":
            shutil.rmtree(folder / "new", ignore_errors=True)
            with zipfile.ZipFile(dest) as z:
                for n in z.namelist():
                    if n.startswith("/") or ".." in Path(n).parts:
                        return None
                z.extractall(folder / "new")
            dest.unlink()
            app = folder / "new" / "SyncPad"
            return app if (app / "SyncPad.exe").exists() else None
        return dest

    # ---- the download itself
    def _tries(self, once):
        """Calls [once] until it says it is through. Only tries that brought nothing count."""
        fails = 0
        while True:
            before, err = self.done, None
            try:
                if once():
                    self.waiting = False
                    return
            except (OSError, http.client.HTTPException) as e:
                if isinstance(e, PermissionError) or e.__class__ is OSError and e.errno == errno.ENOSPC:
                    raise                                  # trying again does not help
                err = e
            if self._stop.is_set():
                raise Stopped
            fails = 0 if self.done - before > 65536 else fails + 1
            if fails > len(PAUSES):
                raise err or OSError("nothing came")
            self.waiting, self.rate = True, 0.0
            if self._stop.wait(PAUSES[max(0, fails - 1)]):
                raise Stopped

    def _small(self, url):
        with _get(url) as r:
            return r.read()

    def _fetch(self, url, part):
        self._slow = 0
        ended = threading.Event()
        threading.Thread(target=self._watch, args=(ended,), daemon=True, name="syncpad-update-watch").start()
        try:
            self._tries(lambda: self._piece(url, part))
        finally:
            ended.set()

    def _piece(self, url, part) -> bool:
        """One connection: goes on behind what is there. True once the file is whole."""
        have = part.stat().st_size if part.exists() else 0
        if self.size and have >= self.size:
            self.done = have
            return True
        req = urllib.request.Request(url, headers={"User-Agent": "SyncPad", **({"Range": f"bytes={have}-"} if have else {})})
        try:
            r = urllib.request.urlopen(req, timeout=STALL)
        except urllib.error.HTTPError as e:
            e.close()
            if e.code == 416:                              # nothing behind that: the checksum tells whether it is whole
                self.done = have
                return True
            raise
        with r:
            on = r.status == 206 and r.headers.get("Content-Range", "").startswith(f"bytes {have}-")
            if have and not on:
                have = 0                                   # it sends everything again
            length = int(r.headers.get("Content-Length") or 0)
            total = have + length if length else self.size
            if total:
                self.size = total
            self.done, self._drop = have, False
            self._conn += 1
            body, heard = _Patient(r), time.monotonic()
            with open(part, "ab" if on else "wb") as f:
                while (chunk := body.read()) != b"":
                    if self._stop.is_set():
                        raise Stopped
                    if chunk:
                        f.write(chunk)
                        self.done += len(chunk)
                        self.waiting, heard = False, time.monotonic()
                    elif time.monotonic() - heard >= STALL:
                        raise TimeoutError("nothing comes any more")
                    elif time.monotonic() - heard >= min(3, STALL / 2):
                        self.waiting = True
                    if self._drop:
                        break
            return self.done >= total if total else True

    def _watch(self, ended):
        """Beside the download: measures it, and has a connection made anew that brings next to nothing."""
        conn, marks = None, []
        while not ended.wait(1.0) and not self._stop.is_set():
            now, done, c = time.monotonic(), self.done, self._conn
            if c != conn:                                  # another connection: measured afresh
                conn, marks = c, []
            marks = [m for m in marks if now - m[0] <= SLOW_FOR + 2] + [(now, done)]
            t, d = next(m for m in marks if now - m[0] <= 5)
            if now > t:
                self.rate = (done - d) / (now - t)
            t, d = marks[0]
            if self._slow < SLOW_TRIES and now - t >= SLOW_FOR and (done - d) / (now - t) < SLOW:
                self._slow += 1
                self._drop, marks = True, []
            self.on_progress()

    def apply(self) -> bool:
        """Puts the new copy in place and starts it. True means: quit now."""
        if self.state != "ready" or not self._staged:
            return False
        exe = Path(sys.executable).resolve()
        if self.kind == "file" and VERSIONED.fullmatch(exe.name):
            # "SyncPad v0.3.0.exe" becomes "SyncPad v0.3.1.exe" beside it; the new one tidies the old.
            new = exe.with_name(f"SyncPad v{self.latest}.exe")
            shutil.move(str(self._staged), new)
            subprocess.Popen([str(new), "--after-update"], close_fds=True)
            return True
        if self.kind == "file":
            old = exe.with_suffix(".old.exe")
            old.unlink(missing_ok=True)
            exe.rename(old)                      # Windows lets a running exe be renamed, not replaced
            try:
                shutil.move(str(self._staged), exe)
            except OSError:                      # never leave it without its program
                exe.unlink(missing_ok=True)
                old.rename(exe)
                raise
            subprocess.Popen([str(exe), "--after-update"], close_fds=True)
            return True
        here = exe.parent
        old = here.with_name(here.name + ".old")
        script = Path(self._staged).parent.parent / "swap.cmd"
        script.write_text(
            "@echo off\r\n"
            f":wait\r\ntasklist /FI \"PID eq {os.getpid()}\" | find \"{os.getpid()}\" >nul && (timeout /t 1 /nobreak >nul & goto wait)\r\n"
            f"rmdir /s /q \"{old}\" 2>nul\r\n"
            f"move \"{here}\" \"{old}\" >nul || (start \"\" \"{exe}\" & exit /b)\r\n"
            f"move \"{self._staged}\" \"{here}\" >nul || (move \"{old}\" \"{here}\" >nul & start \"\" \"{exe}\" & exit /b)\r\n"
            f"start \"\" \"{exe}\" --after-update\r\nrmdir /s /q \"{old}\"\r\n", "utf-8")
        subprocess.Popen([tool("cmd.exe"), "/c", str(script)], creationflags=0x08000000 | 0x00000008, close_fds=True)
        return True


def _sha(p: Path) -> str:
    with open(p, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


VERSIONED = re.compile(r"SyncPad v[\d.]+\.exe", re.I)


def tidy():
    """After an update, the previous copy is removed and shortcuts point at this one."""
    if install_kind() != "file":
        return
    exe = Path(sys.executable).resolve()
    old = [exe.with_suffix(".old.exe")]
    if VERSIONED.fullmatch(exe.name):
        old += [p for p in exe.parent.glob("SyncPad v*.exe") if p != exe and VERSIONED.fullmatch(p.name)
                and parse(p.stem.split(" v")[-1]) < parse(exe.stem.split(" v")[-1])]
    moved = False
    for p in old:
        try:
            if p.exists():
                p.unlink()
                moved = True
        except OSError:
            pass               # still closing; next time
    if moved:
        repoint(exe)


def repoint(exe: Path):
    """The Start menu shortcut follows the app to its new file name."""
    lnk = Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs/SyncPad.lnk"
    if not lnk.exists():
        return
    ps = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{lnk}');"
          f"$s.TargetPath='{exe}';$s.WorkingDirectory='{exe.parent}';$s.Save()")
    try:
        subprocess.run([tool("powershell.exe"), "-NoProfile", "-NonInteractive", "-Command", ps], timeout=20,
                       creationflags=0x08000000, stdin=subprocess.DEVNULL, capture_output=True)
    except (OSError, subprocess.SubprocessError):
        pass
