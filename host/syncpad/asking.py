"""The question on this laptop when a phone wants something it may not do by itself (rights.py). A plain Windows dialog, on a
thread of its own: it shows whether SyncPad's window is open or not. It does not take the keyboard from what is being typed, its
buttons wait a moment so that a click meant for something else decides nothing, and Enter or closing it means no."""
from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes

from . import rights

SHOW = True                 # tests: no window at all
AWAY = False                # tests: a real one, far off every screen
WAIT = 0.7                  # before the buttons work
LASTS = 60.0                # nobody is there: it goes, and that is no answer
ALWAYS, NOW, NO = 101, 102, 103
CREATED, CLICKED, TIMER, CONSTRUCTED = 0, 2, 4, 7
CLICK, ENABLE = 0x400 + 102, 0x400 + 111
SHORT = {"control": "use the mouse and keyboard", "view": "see the screen", "files": "open its files", "clip": "use the clipboard"}


class _Button(ctypes.Structure):
    _pack_, _layout_ = 1, "ms"
    _fields_ = [("id", ctypes.c_int), ("text", ctypes.c_wchar_p)]


_CALL = ctypes.WINFUNCTYPE(ctypes.c_long, wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t, ctypes.c_ssize_t)


class _Config(ctypes.Structure):
    _pack_, _layout_ = 1, "ms"
    _fields_ = [("size", wintypes.UINT), ("parent", wintypes.HWND), ("instance", ctypes.c_void_p), ("flags", ctypes.c_int),
                ("common", ctypes.c_int), ("title", ctypes.c_wchar_p), ("icon", ctypes.c_void_p), ("head", ctypes.c_wchar_p),
                ("text", ctypes.c_wchar_p), ("n", wintypes.UINT), ("buttons", ctypes.POINTER(_Button)), ("default", ctypes.c_int),
                ("n_radio", wintypes.UINT), ("radios", ctypes.c_void_p), ("radio", ctypes.c_int), ("check", ctypes.c_wchar_p),
                ("more", ctypes.c_wchar_p), ("more_open", ctypes.c_wchar_p), ("more_shut", ctypes.c_wchar_p),
                ("foot_icon", ctypes.c_void_p), ("foot", ctypes.c_wchar_p), ("call", _CALL), ("data", ctypes.c_ssize_t),
                ("width", wintypes.UINT)]


def words(name, keys):
    """(the question, what stands under it)."""
    name = "".join(c for c in str(name) if c.isprintable())[:40] or "A phone"
    if len(keys) == 1:
        return f"Let {name} {rights.WORDS[keys[0]]}?", "Always means without asking again. You can change it any time in SyncPad, Phones."
    parts = [SHORT[k] for k in keys]
    return (f"What may {name} do on this laptop?", f"It would like to {', '.join(parts[:-1])} and {parts[-1]}.\n\n"
            "Always means without asking again. You can set each of these in SyncPad, Phones.")


def ask(name, keys, still=lambda: True) -> str:
    """Blocks until somebody answers: "always", "now", "no", or "late". still(): whether the question still stands."""
    head, text = words(name, keys)
    user32 = ctypes.WinDLL("user32")
    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
    began, state = time.monotonic(), {"on": False, "late": False}

    def able(hwnd, on):
        for b in (ALWAYS, NOW, NO):
            user32.SendMessageW(hwnd, ENABLE, b, int(on))

    @_CALL
    def call(hwnd, msg, wp, lp, data):
        if msg == CONSTRUCTED:
            user32.SetWindowPos(hwnd, wintypes.HWND(-1), -20000 if AWAY else 0, 0, 0, 0, 0x0010 | 0x0001 | (0 if AWAY else 0x0002))     # above the rest
        elif msg == CREATED:
            able(hwnd, False)
        elif msg == TIMER:
            t = time.monotonic() - began
            if not state["on"] and t > WAIT:
                state["on"] = True
                able(hwnd, True)
            if t > LASTS or not still():
                state["late"] = state["on"] = True
                able(hwnd, True)
                user32.SendMessageW(hwnd, CLICK, NO, 0)
        elif msg == CLICKED and not state["on"]:
            return 1                                    # stays
        return 0

    buttons = (_Button * 3)(_Button(ALWAYS, "Always allow"), _Button(NOW, "Just this time"), _Button(NO, "Don't allow"))
    c = _Config(size=ctypes.sizeof(_Config), flags=0x0800 | 0x0008, title="SyncPad", icon=0xFFFD, head=head, text=text, n=3,       # with timer; closes like a no
                buttons=buttons, default=NO, call=call)
    got = ctypes.c_int()
    try:
        fn = ctypes.WinDLL("comctl32").TaskDialogIndirect
        fn.argtypes, fn.restype = [ctypes.c_void_p] * 4, ctypes.c_long
        if fn(ctypes.byref(c), ctypes.byref(got), None, None):
            raise OSError
    except (AttributeError, OSError):                   # no such dialog here
        r = user32.MessageBoxW(None, f"{text}\n\nYes: always\nNo: just this time\nCancel: do not allow", head, 0x3 | 0x20 | 0x200 | 0x40000 | 0x10000)
        got.value = {6: ALWAYS, 7: NOW}.get(r, NO)
    return "late" if state["late"] else {ALWAYS: "always", NOW: "now"}.get(got.value, "no")


def wire(r: rights.Rights):
    """From now on this laptop's person is asked. One question at a time: a second one covering it would be answered blindly."""
    turn = threading.Lock()

    def on_ask(device, name, keys):
        def job():
            how = "late"
            try:
                with turn:
                    if SHOW and r.stands(device, keys):
                        how = ask(name, keys, lambda: r.stands(device, keys))
            finally:                                    # whatever went wrong: a question left open could never be put again
                r.answer(device, keys, how)
        threading.Thread(target=job, daemon=True, name="syncpad-ask").start()
    r.on_ask = on_ask
