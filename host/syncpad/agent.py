"""Input where Windows normally refuses it: the lock screen, UAC prompts and admin windows.

Windows keeps ordinary programs from typing into those (the secure desktop and
higher-integrity windows). Remote-desktop tools get past it the same way this does:

  helper   SyncPadHelper.exe --helper, started at boot by Task Scheduler as SYSTEM, in
           session 0. It keeps one agent running in the session at the console.
  agent    SyncPadHelper.exe --agent, the same file as SYSTEM in that session. It follows
           whichever desktop has the keyboard (Default, or Winlogon when locked or a UAC
           prompt is up) and replays input there. It does nothing else.
  client   the normal SyncPad app. Every SendInput it would do goes to the agent instead.

The helper is installed into Program Files, which only administrators can change, so
nobody can swap the file that runs as SYSTEM. The agent listens on loopback only and
talks only to a client that proves it holds the key in ProgramData, which only SYSTEM,
administrators and the user who installed it can read. Both sides prove themselves
with HMACs over fresh nonces, so the key never crosses the connection. The agent
accepts only mouse and keyboard events, checked one by one.
"""
import ctypes
import hashlib
import hmac
import os
import re
import secrets
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path

PORT = 47802
TASK = "SyncPad Helper"
DATA = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "SyncPad"
KEY = DATA / "agent.key"
HOME = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "SyncPad"
EXE = HOME / "SyncPadHelper.exe"
MAX_EVENTS = 128

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
adv = ctypes.WinDLL("advapi32", use_last_error=True)
u32 = ctypes.WinDLL("user32", use_last_error=True)

# Handles are 64-bit: every call that takes or returns one must say so, or ctypes cuts them to 32 bits.
H, PH, DW = wintypes.HANDLE, ctypes.POINTER(wintypes.HANDLE), wintypes.DWORD
k32.GetCurrentProcess.restype = H
k32.WaitForSingleObject.argtypes = (H, DW)
k32.WaitForSingleObject.restype = DW
k32.TerminateProcess.argtypes = (H, wintypes.UINT)
k32.CloseHandle.argtypes = (H,)
k32.GetExitCodeProcess.argtypes = (H, ctypes.POINTER(DW))
k32.WTSGetActiveConsoleSessionId.restype = DW
k32.ProcessIdToSessionId.argtypes = (DW, ctypes.POINTER(DW))
adv.OpenProcessToken.argtypes = (H, DW, PH)
adv.DuplicateTokenEx.argtypes = (H, DW, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, PH)
adv.SetTokenInformation.argtypes = (H, ctypes.c_int, ctypes.c_void_p, DW)
adv.AdjustTokenPrivileges.argtypes = (H, wintypes.BOOL, ctypes.c_void_p, DW, ctypes.c_void_p, ctypes.c_void_p)
adv.LookupPrivilegeValueW.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p)
u32.OpenInputDesktop.restype = H
u32.OpenInputDesktop.argtypes = (DW, wintypes.BOOL, DW)
u32.SetThreadDesktop.argtypes = (H,)
u32.CloseDesktop.argtypes = (H,)
u32.GetUserObjectInformationW.argtypes = (H, ctypes.c_int, ctypes.c_void_p, DW, ctypes.POINTER(DW))


def _tool(name):
    return os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", name)


# The helper's own version. Raise it when the helper or agent below changes, or how the app talks to
# them: only then does the app ask to update the copy in Program Files, which needs a Windows prompt.
HELPER = 1
VERSION = DATA / "helper.version"
FIRST = "caf3d07eb5de874167225a18b0a9ae1df8d44277226d5ad6ccb0f6a23d591f2f"      # the 0.5.5 app, whose helper is version 1 but left no version file


def session_locked():
    """Whether Windows says this session is locked; None when it does not say. Needs no helper, and is
    right on the clock picture too, before the sign-in box shows, and while a UAC prompt is up."""
    w = ctypes.WinDLL("wtsapi32", use_last_error=True)
    w.WTSQuerySessionInformationW.argtypes = (H, DW, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(DW))
    w.WTSFreeMemory.argtypes = (ctypes.c_void_p,)
    p, n = ctypes.c_void_p(), DW()
    if not w.WTSQuerySessionInformationW(None, 0xFFFFFFFF, 25, ctypes.byref(p), ctypes.byref(n)):     # WTSSessionInfoEx
        return None
    try:
        if n.value < 20:
            return None
        flags = ctypes.c_int32.from_address(p.value + 16).value      # after Level, padding, SessionId, SessionState
        return {0: True, 1: False}.get(flags)
    finally:
        w.WTSFreeMemory(p)


# ---- client side, in the normal app
def installed() -> bool:
    return KEY.exists()


def _proof(key, who, a, b):
    return hmac.new(key, who + a + b, hashlib.sha256).digest()


class Client:
    """The normal app's way to the agent. send() returns False when it is not there."""

    def __init__(self):
        self.sock = None
        self.lock = threading.Lock()
        self._next_try = 0.0
        self.locked = False

    def _connect(self):
        if time.time() < self._next_try:
            return None
        self._next_try = time.time() + 3
        try:
            key = KEY.read_bytes()
            s = socket.create_connection(("127.0.0.1", PORT), timeout=1)
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            cn = secrets.token_bytes(16)
            s.sendall(cn)
            r = _recv(s, 48)
            an, theirs = r[:16], r[16:]
            if not hmac.compare_digest(theirs, _proof(key, b"agent", cn, an)):
                s.close()                  # something else is on the port: send it nothing
                return None
            s.sendall(_proof(key, b"client", cn, an))
            s.settimeout(2)
            self.sock = s
            return s
        except OSError:
            return None

    def send(self, raw: bytes) -> bool:
        with self.lock:
            s = self.sock or self._connect()
            if s is None:
                return False
            try:
                s.sendall(struct.pack(">BH", 1, len(raw)) + raw)
                return True
            except OSError:
                self.close()
                return False

    def query(self):
        """True when the lock screen or a UAC prompt has the keyboard; None when unknown."""
        with self.lock:
            s = self.sock or self._connect()
            if s is None:
                return None
            try:
                s.sendall(struct.pack(">BH", 2, 0))
                self.locked = _recv(s, 1) == b"\x01"
                return self.locked
            except OSError:
                self.close()
                return None

    def capture(self, width: int, quality: int, monitor: int):
        """The lock screen or UAC prompt, which this process cannot see:
        (cursor x, cursor y, width, height, monitors, jpeg), or None."""
        with self.lock:
            s = self.sock or self._connect()
            if s is None:
                return None
            try:
                s.sendall(struct.pack(">BHHBB", 3, 4, width, quality, monitor))
                n = struct.unpack(">I", _recv(s, 4))[0]
                if not n:
                    return None
                b = _recv(s, n)
                return (*struct.unpack(">HHHHB", b[:9]), b[9:])
            except OSError:
                self.close()
                return None

    def close(self):
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass
        self.sock = None


def _recv(s, n):
    b = b""
    while len(b) < n:
        d = s.recv(n - len(b))
        if not d:
            raise OSError("closed")
        b += d
    return b


# ---- install and remove, run elevated from the Settings switch
LOG = DATA / "helper.log"


def log(msg: str):
    """What the helper did, for when something does not work. No secrets are ever written here."""
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
    except OSError:
        pass


class SHELLEXECUTEINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("fMask", wintypes.ULONG), ("hwnd", wintypes.HWND), ("lpVerb", wintypes.LPCWSTR),
                ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR), ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int),
                ("hInstApp", wintypes.HINSTANCE), ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                ("dwHotKey", wintypes.DWORD), ("hIcon", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]


def start_elevated(arg: str, done=lambda ok, msg: None) -> bool:
    """Asks Windows (a UAC prompt) to run this app with the given job, as administrator.
    Calls done(ok, message) from another thread once it has finished."""
    if not getattr(sys, "frozen", False):
        return False
    user = os.environ.get("USERDOMAIN", "") + "\\" + os.environ.get("USERNAME", "")
    result = Path(os.environ.get("TEMP", str(Path.home()))) / f"syncpad-helper-{os.getpid()}.txt"
    result.unlink(missing_ok=True)
    info = SHELLEXECUTEINFO(cbSize=ctypes.sizeof(SHELLEXECUTEINFO), fMask=0x40, lpVerb="runas", lpFile=sys.executable,
                            lpParameters=f'{arg} "{user}" --result "{result}"', nShow=0)
    if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(info)) or not info.hProcess:
        return False                       # declined at the Windows prompt

    def wait():
        k32.WaitForSingleObject(info.hProcess, 120_000)
        code = wintypes.DWORD()
        k32.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
        k32.CloseHandle(info.hProcess)
        msg = result.read_text("utf-8").strip() if result.exists() else ""
        result.unlink(missing_ok=True)
        done(code.value == 0, msg)
    threading.Thread(target=wait, daemon=True).start()
    return True


def outdated() -> bool:
    """The helper in Program Files is another version than this app needs (only the installed app can tell)."""
    if not (getattr(sys, "frozen", False) and installed() and EXE.exists()):
        return False
    try:
        if VERSION.exists():
            return VERSION.read_text("utf-8").strip() != str(HELPER)
        return HELPER != 1 or _digest(EXE).hex() != FIRST
    except OSError:
        return False


def _digest(p: Path) -> bytes:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while b := f.read(1 << 20):
            h.update(b)
    return h.digest()


def install(user: str):
    if not re.fullmatch(r"[\w .\-]{1,64}\\[\w .\-$]{1,64}", user):
        raise ValueError("bad user name")
    log(f"installing for {user} from {sys.executable}")
    stop_running()
    HOME.mkdir(parents=True, exist_ok=True)
    # The old helper takes a moment to let go of its file. A running exe can be renamed, not overwritten.
    for i in range(20):
        try:
            if EXE.exists():
                old = EXE.with_suffix(".old")
                old.unlink(missing_ok=True)
                EXE.rename(old)
            shutil.copy2(sys.executable, EXE)
            break
        except OSError:
            if i == 19:
                raise
            time.sleep(0.5)
    _busy(EXE.with_suffix(".old"))         # removes the old copy once nothing holds it
    DATA.mkdir(parents=True, exist_ok=True)
    KEY.write_bytes(secrets.token_bytes(32))
    VERSION.write_text(str(HELPER), "utf-8")
    # Only SYSTEM, administrators and this user may read the key.
    # The folder's rights carry on to files made later, such as the log; the key gets its own.
    for target, rights in ((DATA, ("*S-1-5-18:(OI)(CI)F", "*S-1-5-32-544:(OI)(CI)F", f"{user}:(OI)(CI)RX")),
                           (KEY, ("*S-1-5-18:F", "*S-1-5-32-544:F", f"{user}:R"))):
        r = subprocess.run([_tool("icacls.exe"), str(target), "/inheritance:r", "/grant:r", *rights],
                           capture_output=True, text=True, creationflags=0x08000000)
        if r.returncode:
            raise OSError(f"icacls: {(r.stdout + r.stderr).strip()[:200]}")
    # Spelled out, because a plain schtasks task gets Windows' defaults: it does not start on battery,
    # is stopped after three days, and runs below normal priority, which would delay typing too.
    xml = DATA / "task.xml"
    xml.write_text(TASK_XML.format(exe=EXE), "utf-16")
    r = subprocess.run([_tool("schtasks.exe"), "/Create", "/F", "/TN", TASK, "/XML", str(xml)],
                       capture_output=True, text=True, creationflags=0x08000000)
    xml.unlink(missing_ok=True)
    if r.returncode:
        raise OSError(f"schtasks: {(r.stdout + r.stderr).strip()[:200]}")
    subprocess.run([_tool("schtasks.exe"), "/Run", "/TN", TASK], capture_output=True, creationflags=0x08000000)
    log("installed and started")


TASK_XML = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>SyncPad: lets your paired phone type on the lock screen, UAC prompts and admin windows.</Description></RegistrationInfo>
  <Triggers><BootTrigger><Enabled>true</Enabled></BootTrigger></Triggers>
  <Principals><Principal id="System"><UserId>S-1-5-18</UserId><RunLevel>HighestAvailable</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings><StopOnIdleEnd>false</StopOnIdleEnd><RestartOnIdle>false</RestartOnIdle></IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>4</Priority>
    <RestartOnFailure><Interval>PT1M</Interval><Count>999</Count></RestartOnFailure>
  </Settings>
  <Actions Context="System"><Exec><Command>{exe}</Command><Arguments>--helper</Arguments></Exec></Actions>
</Task>
"""


def uninstall():
    subprocess.run([_tool("schtasks.exe"), "/Delete", "/F", "/TN", TASK], capture_output=True, creationflags=0x08000000)
    stop_running()
    shutil.rmtree(DATA, ignore_errors=True)
    for _ in range(10):
        shutil.rmtree(HOME, ignore_errors=True)
        if not HOME.exists():
            break
        time.sleep(0.5)


def _busy(p: Path) -> bool:
    try:
        if p.exists():
            p.unlink()
        return False
    except OSError:
        return True


def stop_running():
    subprocess.run([_tool("schtasks.exe"), "/End", "/TN", TASK], capture_output=True, creationflags=0x08000000)
    subprocess.run([_tool("taskkill.exe"), "/F", "/IM", EXE.name], capture_output=True, creationflags=0x08000000)


# ---- the helper, in session 0: keeps an agent in the console session
class STARTUPINFO(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR), ("lpDesktop", wintypes.LPWSTR), ("lpTitle", wintypes.LPWSTR),
                ("dwX", wintypes.DWORD), ("dwY", wintypes.DWORD), ("dwXSize", wintypes.DWORD), ("dwYSize", wintypes.DWORD),
                ("dwXCountChars", wintypes.DWORD), ("dwYCountChars", wintypes.DWORD), ("dwFillAttribute", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD),
                ("lpReserved2", ctypes.c_void_p), ("hStdInput", wintypes.HANDLE), ("hStdOutput", wintypes.HANDLE), ("hStdError", wintypes.HANDLE)]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [("hProcess", wintypes.HANDLE), ("hThread", wintypes.HANDLE), ("dwProcessId", wintypes.DWORD), ("dwThreadId", wintypes.DWORD)]


def _enable(token, name):
    class LUID(ctypes.Structure):
        _fields_ = [("Low", wintypes.DWORD), ("High", wintypes.LONG)]

    class TP(ctypes.Structure):
        _fields_ = [("Count", wintypes.DWORD), ("Luid", LUID), ("Attr", wintypes.DWORD)]
    luid = LUID()
    if adv.LookupPrivilegeValueW(None, name, ctypes.byref(luid)):
        tp = TP(1, luid, 2)
        adv.AdjustTokenPrivileges(token, False, ctypes.byref(tp), 0, None, None)


def _spawn_agent(session):
    me = wintypes.HANDLE()
    if not adv.OpenProcessToken(k32.GetCurrentProcess(), 0xF01FF, ctypes.byref(me)):
        raise OSError(ctypes.get_last_error(), "OpenProcessToken")
    for p in ("SeTcbPrivilege", "SeAssignPrimaryTokenPrivilege", "SeIncreaseQuotaPrivilege"):
        _enable(me, p)
    tok = wintypes.HANDLE()
    if not adv.DuplicateTokenEx(me, 0x02000000, None, 2, 1, ctypes.byref(tok)):
        raise OSError(ctypes.get_last_error(), "DuplicateTokenEx")
    sid = wintypes.DWORD(session)
    if not adv.SetTokenInformation(tok, 12, ctypes.byref(sid), 4):
        raise OSError(ctypes.get_last_error(), "SetTokenInformation")
    si = STARTUPINFO()
    si.cb = ctypes.sizeof(si)
    si.lpDesktop = "winsta0\\default"
    pi = PROCESS_INFORMATION()
    cmd = ctypes.create_unicode_buffer(f'"{EXE}" --agent')
    adv.CreateProcessAsUserW.argtypes = (H, wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, wintypes.BOOL, DW,
                                         ctypes.c_void_p, wintypes.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p)
    # No window, and above normal priority: typing should never wait behind other work.
    if not adv.CreateProcessAsUserW(tok, str(EXE), cmd, None, None, False, 0x08000000 | 0x8000, None, str(HOME), ctypes.byref(si), ctypes.byref(pi)):
        raise OSError(ctypes.get_last_error(), "CreateProcessAsUserW")
    k32.CloseHandle(pi.hThread)
    k32.CloseHandle(tok)
    k32.CloseHandle(me)
    return pi.hProcess


def helper():
    log(f"helper running as {os.environ.get('USERNAME', '?')}")
    proc, session, last_error = None, None, ""
    while True:
        s = k32.WTSGetActiveConsoleSessionId()
        alive = proc is not None and k32.WaitForSingleObject(proc, 0) == 0x102
        if s != 0xFFFFFFFF and (not alive or s != session):
            if alive:
                k32.TerminateProcess(proc, 0)
            try:
                proc, session = _spawn_agent(s), s
                log(f"agent started in session {s}")
            except OSError as e:
                if str(e) != last_error:               # once per kind of failure, not every two seconds
                    log(f"could not start the agent in session {s}: {e}")
                    last_error = str(e)
                proc = None
        time.sleep(2)


# ---- the agent, as SYSTEM in the user's session
def _input_desktop():
    """The desktop that has the keyboard now, and whether it is the secure one."""
    h = u32.OpenInputDesktop(0, False, 0x10000000)      # GENERIC_ALL
    if not h:
        return None, False
    name = ctypes.create_unicode_buffer(64)
    u32.GetUserObjectInformationW(h, 2, name, ctypes.sizeof(name), None)
    return h, name.value.lower() != "default"


def _real_keys(inputs):
    """The secure desktop ignores "Unicode" characters, so they become the keys that type them."""
    from .winput import KEYUP, UNICODE, _key
    u32.VkKeyScanW.argtypes = (ctypes.c_wchar,)
    u32.VkKeyScanW.restype = ctypes.c_short
    out = []
    for i in inputs:
        if i.type != 1 or not i.ki.dwFlags & UNICODE:
            out.append(i)
            continue
        if i.ki.dwFlags & KEYUP:
            continue                          # its key-up went out with the key-down
        r = u32.VkKeyScanW(chr(i.ki.wScan))
        vk, mods = r & 0xFF, (r >> 8) & 0xFF
        if r == -1 or vk == 0xFF:
            continue                          # not on this keyboard layout
        hold = [k for bit, k in ((1, 0xA0), (2, 0xA2), (4, 0xA4)) if mods & bit]      # shift, ctrl, alt
        out += [_key(k, True) for k in hold] + [_key(vk, True), _key(vk, False)] + [_key(k, False) for k in reversed(hold)]
    return out


def _capture(width, quality, monitor):
    """A picture of the desktop this thread is on, with the cursor, as JPEG."""
    import io

    import mss
    from PIL import Image

    from .screen import ordered
    with mss.MSS() as grab:                   # made here, after moving to the desktop, so it sees that one
        mons = ordered(grab.monitors[1:] or grab.monitors)
        m = mons[min(max(monitor, 0), len(mons) - 1)]
        shot = grab.grab(m)
    img = Image.frombuffer("RGB", shot.size, shot.bgra, "raw", "BGRX", 0, 1)
    if img.width > width:
        img = img.resize((width, round(img.height * width / img.width)), Image.Resampling.BILINEAR, reducing_gap=1.5)
    out = io.BytesIO()
    img.save(out, "JPEG", quality=quality, subsampling=2)
    p = wintypes.POINT()
    ok = u32.GetCursorPos(ctypes.byref(p))
    fx = (p.x - m["left"]) * 65535 // max(m["width"] - 1, 1) if ok else 65535
    fy = (p.y - m["top"]) * 65535 // max(m["height"] - 1, 1) if ok else 65535
    if not (0 <= fx <= 65535 and 0 <= fy <= 65535):
        fx = fy = 65535
    return struct.pack(">HHHHB", fx, fy, img.width, img.height, len(mons)) + out.getvalue()


def _session():
    s = wintypes.DWORD()
    k32.ProcessIdToSessionId(os.getpid(), ctypes.byref(s))
    return s.value


def _valid(raw: bytes, size: int) -> bool:
    """Mouse and keyboard events only, and a sane number of them."""
    if not raw or len(raw) % size or len(raw) // size > MAX_EVENTS:
        return False
    return all(struct.unpack_from("<I", raw, o)[0] in (0, 1) for o in range(0, len(raw), size))


def agent():
    from .winput import INPUT, user32
    size = ctypes.sizeof(INPUT)
    key = KEY.read_bytes()
    log(f"agent running in session {_session()}")
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    srv.bind(("127.0.0.1", PORT))
    srv.listen(4)
    lock = threading.Lock()

    def follow(current):
        """Moves this thread to whichever desktop has the keyboard. Returns whether it is the secure one."""
        h, secure = _input_desktop()
        if h:
            u32.SetThreadDesktop(h)
            if current[0]:
                u32.CloseDesktop(current[0])
            current[0] = h
        return secure

    def serve(c):
        current = [None]                       # each connection's thread keeps its own desktop
        try:
            c.settimeout(5)
            cn = _recv(c, 16)
            an = secrets.token_bytes(16)
            c.sendall(an + _proof(key, b"agent", cn, an))
            if not hmac.compare_digest(_recv(c, 32), _proof(key, b"client", cn, an)):
                return
            c.settimeout(None)
            while True:
                kind, n = struct.unpack(">BH", _recv(c, 3))
                body = _recv(c, n) if n else b""
                if kind == 3 and n == 4:
                    # Outside the lock, so a picture never holds up typing from another connection.
                    secure = follow(current)
                    try:
                        w, q, m = struct.unpack(">HBB", body)
                        pic = _capture(w, min(max(q, 20), 90), m) if secure else b""
                    except Exception as e:
                        log(f"capture failed: {e}")
                        pic = b""
                    c.sendall(struct.pack(">I", len(pic)) + pic)
                    continue
                with lock:
                    secure = follow(current)
                    if kind == 1 and _valid(body, size):
                        arr = (INPUT * (n // size)).from_buffer_copy(body)
                        if secure:
                            arr = _real_keys(list(arr))
                            arr = (INPUT * len(arr))(*arr)
                        user32.SendInput(len(arr), arr, size)
                    elif kind == 2:
                        c.sendall(b"\x01" if secure else b"\x00")
        except OSError:
            pass
        finally:
            c.close()

    while True:
        c, _ = srv.accept()
        threading.Thread(target=serve, args=(c,), daemon=True).start()
