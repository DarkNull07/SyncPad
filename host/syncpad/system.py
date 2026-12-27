"""Full paths to Windows' own programs, so a file planted nearby is never run instead."""
import os
import time

ROOT = os.environ.get("SystemRoot", r"C:\Windows")
_WHERE = {"explorer.exe": "", "rundll32.exe": "System32", "cmd.exe": "System32", "powershell.exe": r"System32\WindowsPowerShell\v1.0"}


def tool(name: str) -> str:
    return os.path.join(ROOT, _WHERE[name], name)


def patient(fn, *a, seconds=6.0):
    """fn(*a), again for a while when Windows says no: a virus scanner may have a file open that was written just now."""
    end = time.monotonic() + seconds
    while True:
        try:
            return fn(*a)
        except PermissionError:
            if time.monotonic() > end:
                raise
            time.sleep(0.1)
