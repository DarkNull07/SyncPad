"""Link capture layer: struct layouts, DLL lifecycle, capture toggle and watchdog.

No real input is synthesised. Capture is held at most ~0.7 s and always undone in finally.
"""
import ctypes
import time

import pytest

from syncpad import linkinput as li

pytestmark = pytest.mark.skipif(li.find_dll() is None, reason="syncpad_input.dll not built")


def _cursor():
    p = ctypes.wintypes.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


def _clip_is_free():
    r = ctypes.wintypes.RECT()
    ctypes.windll.user32.GetClipCursor(ctypes.byref(r))
    vw = ctypes.windll.user32.GetSystemMetrics(78)
    return (r.right - r.left) > 1 or vw <= 1


def test_struct_layouts():
    assert ctypes.sizeof(li.SiConfig) == 20
    assert ctypes.sizeof(li.SiEdge) == 20
    assert ctypes.sizeof(li.SiEvent) == 20
    assert li.SiEvent.time.offset == 16
    assert li.SiEdge.end.offset == 16


def test_dll_loads_and_version():
    d = li.LinkInput()
    assert d.version() == 0x00010200
    for name in ("si_start", "si_stop", "si_capture", "si_set_edges", "si_poll",
                 "si_heartbeat", "si_set_hotkeys", "si_version", "si_captured"):
        assert hasattr(d._dll, name)


def test_start_stop_poll_empty():
    d = li.LinkInput()
    try:
        assert d.start([li.Edge(1, li.RIGHT, 100000, 0, 100)], {"toggle_vk": 0, "cycle": False})
        assert d.set_edges([li.Edge(i, li.LEFT, -100000, 0, 10) for i in range(40)]) == 32
        assert not d.captured
        t = time.perf_counter()
        assert d.poll(0.05) == [] or all(e.kind != li.EDGE for e in d.poll(0))
        assert time.perf_counter() - t >= 0.04
    finally:
        d.stop()
    d.stop()  # idempotent


def test_capture_toggle_and_watchdog():
    d = li.LinkInput()
    x, y = _cursor()
    try:
        assert d.start((), {"toggle_vk": 0, "cycle": False}, heartbeat=False)
        d.heartbeat()
        assert d.capture(True, x, y) is True
        assert d.captured
        assert d.capture(False) is False
        evs = d.poll(0.2)
        assert li.LinkEvent(li.RELEASED, li.R_API) in [li.LinkEvent(e.kind, e.a) for e in evs]
        assert _clip_is_free()

        # watchdog: no heartbeat -> released within ~500 ms (+50 ms timer)
        t0 = time.perf_counter()
        assert d.capture(True, x, y)
        deadline = t0 + 1.5
        while d.captured and time.perf_counter() < deadline:
            time.sleep(0.01)
        dt = time.perf_counter() - t0
        assert not d.captured
        assert 0.45 <= dt <= 0.8, dt
        evs = d.poll(0.2)
        assert any(e.kind == li.RELEASED and e.a == li.R_WATCHDOG for e in evs)
        assert _clip_is_free()
    finally:
        d.capture(False)
        d.stop()
        ctypes.windll.user32.ClipCursor(None)


@pytest.mark.parametrize("make", [li.LinkInput, li.FallbackLinkInput])
def test_keys_only_leaves_the_mouse_alone(make):
    d = make()
    try:
        assert d.start((), {"toggle_vk": 0, "cycle": False}, watchdog_ms=120, heartbeat=False)
        d.heartbeat()
        with li.capturing(li.KEYS):
            assert d.capture(True, 5, 5)
        assert d.captured and _clip_is_free()             # the pointer is not parked
        with li.capturing(li.OFF):
            assert not d.capture(True, 5, 5)
        assert not d.captured
        with li.capturing(li.KEYS):
            assert d.capture(True)
        time.sleep(0.25)                                  # the watchdog gives the keyboard back too
        assert not d.captured
    finally:
        d.stop()


def test_taps_take_keys_before_anybody_else():
    evs = [li.LinkEvent(li.KEY, 0x57, 1, 0x7A), li.LinkEvent(li.KEY, 0x1E, 1, 0x41), li.LinkEvent(li.WHEEL, 960)]
    tap = lambda e: e.kind == li.KEY and e.c == 0x7A
    li.taps.append(tap)
    try:
        assert li._tapped(evs) == evs[1:]
    finally:
        li.taps.remove(tap)
    assert li._tapped(evs) == evs


def test_heartbeat_thread_keeps_capture():
    d = li.LinkInput()
    x, y = _cursor()
    try:
        assert d.start((), {"toggle_vk": 0, "cycle": False}, heartbeat=True)
        assert d.capture(True, x, y)
        time.sleep(0.7)
        assert d.captured
    finally:
        d.capture(False)
        d.stop()
        ctypes.windll.user32.ClipCursor(None)
    assert not d.captured


def test_stop_releases_capture():
    d = li.LinkInput()
    x, y = _cursor()
    try:
        assert d.start((), {"toggle_vk": 0, "cycle": False})
        assert d.capture(True, x, y)
    finally:
        d.stop()
        ctypes.windll.user32.ClipCursor(None)
    assert not d.captured


def test_fallback_same_api_and_watchdog():
    f = li.FallbackLinkInput()
    assert f.jitter_prone and not f.native
    x, y = _cursor()
    try:
        assert f.start((), {"toggle_vk": 0, "cycle": False}, heartbeat=False)
        f.heartbeat()
        assert f.capture(True, x, y)
        assert f.capture(False) is False
        t0 = time.perf_counter()
        assert f.capture(True, x, y)
        while f.captured and time.perf_counter() - t0 < 1.5:
            time.sleep(0.01)
        assert not f.captured
        assert any(e.kind == li.RELEASED and e.a == li.R_WATCHDOG for e in f.poll(0.1))
    finally:
        f.stop()
        ctypes.windll.user32.ClipCursor(None)


def test_create_prefers_native():
    assert li.create().native
    assert not li.create(prefer_native=False).native
