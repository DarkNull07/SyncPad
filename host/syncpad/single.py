"""One SyncPad at a time: starting it again brings the running one's window to the front."""
import ctypes
import threading
from ctypes import wintypes

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.CreateEventW.restype = k32.OpenEventW.restype = wintypes.HANDLE
k32.CreateEventW.argtypes = wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR
k32.OpenEventW.argtypes = wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR
k32.SetEvent.argtypes = k32.CloseHandle.argtypes = (wintypes.HANDLE,)
k32.WaitForSingleObject.argtypes = wintypes.HANDLE, wintypes.DWORD


def _name(port):
    return f"Local\\SyncPad.Show.{port}"            # per signed-in user, and per port for a second copy on purpose


def show_running(port, hidden=False) -> bool:
    """True if SyncPad already runs here. Its window then opens, unless this start was meant to stay hidden."""
    h = k32.OpenEventW(2, False, _name(port))       # EVENT_MODIFY_STATE
    if not h:
        return False
    if not hidden:
        # Only the program the person just started may put a window in front; pass that right on.
        ctypes.windll.user32.AllowSetForegroundWindow(-1)
        k32.SetEvent(h)
    k32.CloseHandle(h)
    return True


def listen(port, show):
    """Calls show() whenever SyncPad is started again. Lasts as long as this process."""
    h = k32.CreateEventW(None, False, False, _name(port))
    if not h:
        return

    def wait():
        while k32.WaitForSingleObject(h, 0xFFFFFFFF) == 0:
            show()
    threading.Thread(target=wait, daemon=True, name="syncpad-single").start()
