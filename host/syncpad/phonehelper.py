"""Starts SyncPad's helper on a cabled phone, so the laptop can touch and type on it.

The helper is a class inside the installed app (android: control/ShellMain.kt). adb starts it as
Android's shell user and lets go of it, so it stays when the cable is unplugged, until the phone
restarts or SyncPad is updated. It only listens to the app, never to the network.
"""
import re
import subprocess
import time

PACKAGE = "dev.syncpad.app"
MAIN = "dev.syncpad.app.control.ShellMain"
NAME = "syncpad-control"
NOTE = "/data/local/tmp/syncpad-control.txt"      # where the helper says how it went
APK = re.compile(r"/[A-Za-z0-9/._=~+-]+\.apk")    # and nothing that means something to a shell
WAIT = 8.0

STARTED = "Your phone can be controlled now, also without the cable, until it restarts"
OPEN_APP = "Almost there: open SyncPad on the phone"
NO_ADB = "Android's USB tool (adb) was not found on this laptop"
NO_CABLE = "Connect the phone with a USB cable and turn on USB debugging"
APPROVE = "Allow USB debugging on the phone"
NOT_INSTALLED = "SyncPad is not installed on the phone"
TOO_OLD = "Update SyncPad on the phone, then try again"
SILENT = "The phone did not answer. Unplug the cable, plug it in and try again"
NOT_STARTED = "The helper did not start on the phone"
REFUSED = ("The phone does not let USB debugging touch the screen. In Developer options turn on "
           "\"USB debugging (Security settings)\" or \"Disable permission monitoring\", then try again")

# pidof, not pkill -f: that would also find the shell that runs this line.
STOP = (f"p=$(pidof {NAME}); if [ -n \"$p\" ]; then kill $p; sleep 0.3; "
        f"p=$(pidof {NAME}); [ -n \"$p\" ] && kill -9 $p; fi; rm -f {NOTE}; true")


def start_line(apk):
    """Everything is closed and it gets a session of its own, or it would end with adb's shell."""
    if not APK.fullmatch(apk):
        raise ValueError("odd path")
    return (f"s=nohup; command -v setsid >/dev/null && s=setsid; CLASSPATH='{apk}' "
            f"$s app_process /system/bin --nice-name={NAME} {MAIN} </dev/null >/dev/null 2>&1 &")


def _phones(usb):
    """(ready serials, somebody has to approve)"""
    ready, waiting = [], False
    for line in usb._run("devices").stdout.partition("\n")[2].splitlines():
        serial, _, state = line.strip().partition("\t")
        if state == "device":
            ready.append(serial)
        waiting |= state == "unauthorized"
    return ready, waiting


def _start(usb, serial, sleep, clock):
    def shell(line, timeout=10):
        return usb._run("-s", serial, "shell", line, timeout=timeout).stdout or ""

    listed = [l[8:].strip() for l in shell(f"pm path {PACKAGE}").splitlines() if l.startswith("package:")]
    apk = next((p for p in listed if p.endswith("/base.apk")), listed[0] if listed else "")
    if not apk:
        return False, NOT_INSTALLED
    if not APK.fullmatch(apk):
        return False, NOT_STARTED
    shell(STOP)
    shell(start_line(apk))
    end, said = clock() + WAIT, ""
    while clock() < end:
        sleep(0.4)
        said = shell(f"cat {NOTE} 2>/dev/null").strip()
        word = said.partition(" ")[0]
        if word == "ready":
            return True, STARTED
        if word == "refused":
            return False, REFUSED
    if said.startswith("waiting"):
        return True, OPEN_APP
    if not said and not shell(f"pidof {NAME}").strip():
        return False, TOO_OLD         # an app from before this has no helper in it, so it ends at once
    return False, NOT_STARTED + (f" ({said[6:150]})" if said.startswith("error ") else "")


def start(usb, sleep=time.sleep, clock=time.monotonic) -> tuple[bool, str]:
    """Starts it on the cabled phone. (worked, what to tell the person). Takes up to some ten seconds."""
    if not usb or not usb.adb:
        return False, NO_ADB
    try:
        ready, waiting = _phones(usb)
        if not ready:
            return False, APPROVE if waiting else NO_CABLE
        results = [_start(usb, s, sleep, clock) for s in ready]
        return next((r for r in results if r[0]), results[0])
    except subprocess.TimeoutExpired:
        return False, SILENT
    except OSError:
        return False, NO_ADB
