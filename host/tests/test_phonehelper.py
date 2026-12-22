"""Starting the helper on a cabled phone, with an adb that only pretends."""
import subprocess
from types import SimpleNamespace

import pytest

from syncpad import phonehelper as ph

BASE = "/data/app/~~aB1_-x==/dev.syncpad.app-Zz9==/base.apk"


class Usb:
    adb = "adb"

    def __init__(self, devices="A1\tdevice\n", path=f"package:{BASE}\n", note="ready 19\n", pid=""):
        self.devices, self.path, self.note, self.pid, self.lines = devices, path, note, pid, []

    def _run(self, *args, timeout=8):
        if args == ("devices",):
            out = self.devices if isinstance(self.devices, Exception) else "List of devices attached\n" + self.devices
        else:
            assert args[0] == "-s" and args[2] == "shell" and len(args) == 4
            line = args[3]
            self.lines.append(line)
            out = (self.path if line.startswith("pm path") else self.note if line.startswith("cat ")
                   else self.pid if line.startswith("pidof") else "")
        if isinstance(out, Exception):
            raise out
        return SimpleNamespace(stdout=out, stderr="", returncode=0)


def start(usb):
    now = [0.0]
    return ph.start(usb, sleep=lambda s: now.__setitem__(0, now[0] + s), clock=lambda: now[0])


def test_it_starts_and_lives_on():
    usb = Usb()
    assert start(usb) == (True, ph.STARTED)
    path, stop, run, _ = usb.lines
    assert "pidof syncpad-control" in stop and "rm -f" in stop
    assert f"CLASSPATH='{BASE}'" in run and "dev.syncpad.app.control.ShellMain" in run
    assert run.endswith("</dev/null >/dev/null 2>&1 &") and "setsid" in run


@pytest.mark.parametrize("usb, want", [
    (Usb(devices=""), (False, ph.NO_CABLE)),
    (Usb(devices="A1\toffline\n"), (False, ph.NO_CABLE)),
    (Usb(devices="A1\tunauthorized\n"), (False, ph.APPROVE)),
    (Usb(path=""), (False, ph.NOT_INSTALLED)),
    (Usb(note="waiting 19\n"), (True, ph.OPEN_APP)),
    (Usb(note="refused 19 no permission\n"), (False, ph.REFUSED)),
    (Usb(note=""), (False, ph.TOO_OLD)),
    (Usb(note="", pid="4242\n"), (False, ph.NOT_STARTED)),
    (Usb(note="error java.lang.X\n"), (False, ph.NOT_STARTED + " (java.lang.X)")),
    (Usb(path=subprocess.TimeoutExpired("adb", 8)), (False, ph.SILENT)),
])
def test_what_the_person_is_told(usb, want):
    assert start(usb) == want


def test_no_adb():
    usb = Usb()
    usb.adb = None
    assert start(usb) == (False, ph.NO_ADB) and start(None) == (False, ph.NO_ADB)
    usb = Usb(devices=FileNotFoundError())
    assert start(usb) == (False, ph.NO_ADB)


@pytest.mark.parametrize("bad", ["/data/a'b.apk", "/data/$(reboot).apk", "/data/a b.apk", "/data/a.apk;reboot", "x.apk", "/a\n.apk"])
def test_an_odd_path_never_reaches_the_shell(bad):
    usb = Usb(path=f"package:{bad}\n")
    assert not start(usb)[0]
    assert len(usb.lines) == 1
    with pytest.raises(ValueError):
        ph.start_line(bad)


def test_split_apk_and_two_phones():
    usb = Usb(path=f"package:/data/app/x/split_config.apk\npackage:{BASE}\n")
    assert start(usb)[0] and BASE in usb.lines[2]
    usb = Usb(devices="A1\tdevice\nB2\tdevice\nC3\tunauthorized\n")
    assert start(usb)[0] and sum("CLASSPATH" in l for l in usb.lines) == 2
