"""Updates: compares this version with the newest GitHub release.

When a newer one exists, the matching download is fetched in the background,
checked against the release's SHA256SUMS.txt, and kept ready. Nothing changes
until the person chooses to restart; then the new copy takes this one's place.
Run from source, it only says that a new version exists.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

from .system import tool

REPO = "DarkNull07/SyncPad"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
SITE = "https://syncpad-dark.vercel.app"
EVERY = 6 * 3600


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


class Updater:
    def __init__(self, version, on_change=lambda: None, enabled=lambda: True):
        self.version, self.on_change, self.enabled = version, on_change, enabled
        self.latest = ""          # newest version found, if newer than this one
        self.state = ""           # "", "checking", "current", "available", "downloading", "ready", "failed", "offline"
        self.checked = 0.0        # when GitHub last answered
        self.kind = install_kind()
        self._staged = None
        self._busy = False
        self._last = 0.0

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="syncpad-update").start()
        return self

    def _loop(self):
        time.sleep(4)                  # just after start-up, so the window can say where it stands
        while True:
            if self.enabled() and time.time() - self._last > EVERY:
                self.check()
            time.sleep(300)

    def check_now(self):
        """From the window: look now, in the background."""
        if not self._busy and self.state not in ("downloading", "ready"):
            threading.Thread(target=self.check, daemon=True).start()

    def describe(self):
        """One line for the window: this version, and whether it is the newest."""
        ago = time.time() - self.checked
        when = "just now" if ago < 90 else f"{int(ago // 60)} min ago" if ago < 3600 else f"{int(ago // 3600)} h ago"
        return {
            "checking": "Checking for updates",
            "current": f"Up to date, checked {when}",
            "available": f"{self.latest} is out",
            "downloading": f"Downloading {self.latest}",
            "ready": f"{self.latest} is ready to install",
            "failed": f"{self.latest} did not download",
            "offline": "Could not reach GitHub",
        }.get(self.state, "Not checked yet")

    def check(self):
        if self._busy:
            return
        self._busy = True
        self._last = time.time()
        if self.state not in ("ready",):
            self._set("checking")
        try:
            with _get(API, agent=f"SyncPad/{self.version}") as r:
                rel = json.load(r)
            self.checked = time.time()
            tag = str(rel.get("tag_name", ""))
            if not newer(tag, self.version) or rel.get("draft") or rel.get("prerelease"):
                self._set("current")
                return
            self.latest = tag.lstrip("v")
            assets = {a.get("name"): a.get("browser_download_url") for a in rel.get("assets", [])}
            if not self.kind:
                self._set("available")
                return
            self._set("downloading")
            self._staged = self._download(assets)
            self._set("ready" if self._staged else "failed")
        except (OSError, ValueError):
            self._set("failed" if self.state == "downloading" else "offline")
        finally:
            self._busy = False

    def _set(self, s):
        self.state = s
        self.on_change()

    def _download(self, assets):
        name = "SyncPad.exe" if self.kind == "file" else "SyncPad-windows.zip"
        if name not in assets or "SHA256SUMS.txt" not in assets:
            return None
        with _get(assets["SHA256SUMS.txt"]) as r:
            sums = dict(reversed(line.split("  ", 1)) for line in r.read().decode("utf-8").splitlines() if "  " in line)
        want = sums.get(name)
        if not want:
            return None
        folder = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "SyncPad" / "update"
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True, exist_ok=True)
        dest = folder / name
        h = hashlib.sha256()
        with _get(assets[name], timeout=60) as r, open(dest, "wb") as f:
            while chunk := r.read(1 << 16):
                h.update(chunk)
                f.write(chunk)
        if h.hexdigest() != want:
            dest.unlink(missing_ok=True)
            return None
        if self.kind == "folder":
            with zipfile.ZipFile(dest) as z:
                for n in z.namelist():
                    if n.startswith("/") or ".." in Path(n).parts:
                        return None
                z.extractall(folder / "new")
            dest.unlink()
            app = folder / "new" / "SyncPad"
            return app if (app / "SyncPad.exe").exists() else None
        return dest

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
            shutil.move(str(self._staged), exe)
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
