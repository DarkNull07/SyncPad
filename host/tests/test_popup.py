"""The popup: what it says when, how it moves, and that it sleeps while nothing moves.

The board and the motion are tested with a clock of our own. The real window (QUIET) is far off every screen."""
import ctypes
import inspect
import re
import threading
import time
import types
from ctypes import wintypes

import pytest

from syncpad import link as linkmod
from syncpad import popup, viewers
from syncpad.popup import BACK, FULL, GRACE, HOLD, HOVER, LEAST, NOTE, OFTEN, QUICK, Board, Facts, Motion, Popup

from test_link import ready, two, wait  # noqa: F401  (two is a fixture)

A, B = b"a", b"b"
NAMES = {A: "Travel laptop", B: "Desk PC"}


class Desk:
    """A board, a clock, and who is there."""

    def __init__(self):
        self.b, self.now = Board(), 1000.0
        self.seen, self.driver, self.alive, self.why, self.over = {}, None, {A, B}, {}, False
        self.scene = self.full = None

    def look(self):
        f = Facts({i: (NAMES[i], only) for i, only in self.seen.items()}, (self.driver, NAMES[self.driver]) if self.driver else None,
                  self.alive, lambda i: self.why.get(i, ""))
        self.scene, self.full = self.b.look(f, self.now, lambda: self.over)
        return (self.scene.title, self.scene.sub) if self.scene else None

    def go(self, secs):
        """Lets time pass, looking only when the board asked for it, as the window does."""
        end, said = self.now + secs, [(self.scene.title, self.scene.sub) if self.scene else None]
        for _ in range(200):
            due = self.b.due()
            if due is None or due > end:
                break
            assert due >= self.now - 0.001
            self.now = max(due, self.now) + 0.001
            said.append(self.look())
        else:
            raise AssertionError("it looks again and again")
        self.now = max(end, self.now)
        self.said = [b for a, b in zip(said, said[1:]) if a != b]        # what came up on the way
        return self.look()


@pytest.fixture
def d():
    return Desk()


SEES = ("Travel laptop sees this screen", "Not controlling it now")
DRIVES = ("Travel laptop sees and controls this laptop", "Ctrl+Alt+Esc stops it too")


# ---- the updates
def test_viewing_from_start_to_end(d):
    assert d.look() is None and d.b.due() is None
    d.seen = {A: False}
    assert d.look() == SEES and d.full and d.scene.stop
    assert d.go(FULL + 1) == SEES and not d.full and d.scene.stop and d.scene.small == "Travel laptop"
    assert d.b.due() is None                                    # it may stay for hours: nothing to wait for
    d.seen = {}
    assert d.look() == SEES                                     # perhaps it only reconnects
    assert d.go(GRACE + 0.1) == ("Travel laptop stopped viewing", popup.NOBODY) and not d.scene.stop
    assert d.go(NOTE) is None and d.b.due() is None


def test_view_only_is_said_and_follows(d):
    d.seen = {A: True}
    assert d.look() == ("Travel laptop sees this screen", "View only")
    d.seen = {A: False}
    assert d.look() == SEES


def test_control_starts_and_ends_while_viewing(d):
    d.seen = {A: False}
    d.look()
    d.go(60)
    d.driver = A
    assert d.look() == DRIVES and d.full                        # at once, and full again
    d.go(60)
    assert not d.full and d.scene.icon == popup.MOUSE
    d.driver = None
    d.look()
    assert d.go(QUICK + 0.1) == ("Travel laptop sees this screen", "It stopped controlling") and d.full and d.scene.stop
    assert d.go(FULL) == SEES


def test_control_without_a_window(d):
    d.driver = A
    assert d.look() == ("Travel laptop controls this laptop", "Ctrl+Alt+Esc stops it too") and d.scene.stop
    d.go(60)
    d.driver = None
    d.look()
    assert d.go(QUICK + 0.1) == ("Travel laptop stopped controlling", popup.NOBODY)


def test_window_closed_while_controlling_is_one_update(d):
    d.seen, d.driver = {A: False}, A
    d.look()
    d.go(60)
    d.driver = None                                             # these two come a moment apart
    d.look()
    d.now += 0.2
    d.seen = {}
    d.look()
    assert d.go(GRACE + 0.1) == ("Travel laptop stopped viewing", popup.NOBODY)
    assert d.said == [("Travel laptop stopped viewing", popup.NOBODY)]


def test_several_at_once(d):
    d.seen = {A: False}
    d.look()
    d.go(60)
    d.seen = {A: False, B: True}
    assert d.look() == ("Travel laptop and Desk PC see this screen", "Desk PC just started viewing") and d.full
    d.driver = A
    assert d.look() == ("Travel laptop controls this laptop", "Desk PC sees this screen too")
    d.driver = B                                                # the last one to come wins
    assert d.look() == ("Desk PC controls this laptop", "Took over from Travel laptop")
    d.driver = None
    d.look()
    d.go(1)
    d.seen = {B: True}
    d.look()
    assert d.go(GRACE + 0.1) == ("Desk PC sees this screen", "Travel laptop stopped viewing") and d.scene.stop
    assert popup.title({1: "A", 2: "B", 3: "C"}, None) == "3 laptops see this screen"
    assert popup.title({1: "A"}, (2, "B")) == "B controls this laptop"


def test_connection_lost_and_back(d):
    d.seen = {A: False}
    d.look()
    d.go(60)
    d.seen, d.alive = {}, set()
    d.look()
    assert d.go(GRACE + 0.1) == ("Travel laptop disconnected", popup.NOBODY) and d.scene.tone == "warn"
    d.go(20)
    d.seen, d.alive = {A: False}, {A}
    assert d.look() == ("Travel laptop sees this screen", "Connected again") and d.full
    assert d.go(FULL + 0.1) == SEES


def test_a_short_dropout_is_not_seen(d):
    d.seen, d.driver = {A: False}, A
    d.look()
    d.go(60)
    before = d.scene, d.full
    d.seen, d.driver, d.alive = {}, None, set()
    d.look()
    d.go(1.2)
    d.seen, d.driver, d.alive = {A: False}, A, {A}
    d.look()
    d.go(5)
    assert d.said == [] and (d.scene, d.full) == before and d.b.due() is None


def test_stop_is_confirmed_once(d):
    d.seen, d.driver = {A: False}, A
    d.look()
    d.go(60)
    d.driver, d.why = None, {A: "stopped"}                      # control ends at once, the picture a moment later
    assert d.look() == DRIVES
    d.now += 0.05
    d.seen = {}
    assert d.look() == ("Stopped", "Travel laptop is kept out for 30 seconds") and d.scene.tone == "off"
    d.go(NOTE + 0.1)
    assert d.scene is None


def test_stop_during_a_dropout_and_for_two(d):
    d.seen = {A: False, B: False}
    d.look()
    d.seen, d.why = {}, {A: "stopped", B: "stopped"}
    assert d.look() == ("Stopped", "They are kept out for 30 seconds")
    e = Desk()
    e.seen = {A: False, B: False}
    e.look()
    e.why, e.seen = {A: "stopped", B: "stopped"}, {B: False}    # their lines end one after the other
    assert e.look() == ("Desk PC sees this screen", "Travel laptop was stopped") and e.scene.stop
    e.seen = {}
    assert e.look()[0] == "Stopped"


@pytest.mark.parametrize("why, sub", [("permission", "It isn't allowed to control this laptop any more"),
                                      ("off", "Links between laptops are turned off"),
                                      ("internet", "It isn't allowed to connect over the internet")])
def test_permission_taken_away(d, why, sub):
    d.seen = {A: False}
    d.look()
    d.seen, d.why = {}, {A: why}
    assert d.look() == ("Travel laptop was disconnected", sub)


# ---- merging
def test_crossing_to_and_fro_is_announced_once(d):
    """The pointer goes over the edge and back all the time: the sign is there each time, but small and without a word."""
    d.driver = A
    d.look()
    d.go(60)
    d.driver = None
    d.look()
    d.go(QUICK + NOTE + 1)
    assert d.scene is None
    for _ in range(3):
        d.now += 2
        d.driver = A
        assert d.look() and not d.full and d.scene.stop         # still an honest sign, at once
        d.go(3)
        d.driver = None
        d.look()
        assert d.go(QUICK + 0.1) is None and d.said == [None]
    d.now += OFTEN
    d.driver = A
    assert d.look() and d.full


def test_quick_return_changes_nothing(d):
    d.driver = A
    d.look()
    d.go(60)
    d.driver = None
    d.look()
    d.now += QUICK / 2
    d.driver = A
    d.look()
    assert d.go(10) and d.said == []


def test_notes_wait_for_each_other_and_only_the_last_is_kept(d):
    d.b.notice("Travel laptop locked, control returned", d.now)
    assert d.look() == ("Travel laptop was locked", "Control is back here")
    d.now += 0.1
    d.b.notice("Can't control admin window on Desk PC", d.now)
    d.b.notice("Travel laptop stopped control for 30 seconds", d.now)
    assert d.look()[0] == "Travel laptop was locked"
    d.go(LEAST)
    assert d.said == [("Travel laptop stopped your control", "You can try again in 30 seconds")]
    for _ in range(5):                                          # pushing against the same edge again and again
        d.now += 1
        d.b.notice("Travel laptop stopped control for 30 seconds", d.now)
        assert d.look()[0] == "Travel laptop stopped your control"
    assert d.go(NOTE + 0.1) is None


def test_a_note_never_takes_the_sign_away(d):
    d.seen = {A: False}
    d.look()
    d.go(60)
    d.b.notice("Desk PC locked, control returned", d.now)
    assert d.look() == ("Travel laptop sees this screen", "Desk PC was locked") and d.scene.stop and d.full
    e = Desk()
    e.b.notice("Desk PC locked, control returned", e.now)
    e.look()
    e.seen = {A: False}
    assert e.look() == SEES and e.scene.stop


def test_a_link_from_here_breaks_and_comes_back(d):
    lost = "Link to Travel laptop lost, keys released"
    d.b.notice(lost, d.now)
    assert d.look() is None
    assert d.go(HOLD + 0.1) == ("Connection to Travel laptop lost", "Control is back here, and held keys were let go")
    d.go(10)
    d.b.back("Travel laptop", d.now)
    assert d.look() == ("Travel laptop is connected again", "You can control it again")
    d.go(10)
    d.b.back("Travel laptop", d.now)                            # every second from then on: not news
    assert d.look() is None
    d.b.notice(lost, d.now)
    d.look()
    d.now += 0.5
    d.b.back("Travel laptop", d.now)                            # one note for both
    assert d.look() == ("Connection to Travel laptop broke for a moment", "Control is back here")
    d.go(10)
    assert d.said == [None]
    d.b.notice(lost, d.now)
    d.go(BACK + 1)
    d.b.back("Travel laptop", d.now)
    assert d.look() is None


def test_every_line_of_the_link_has_words():
    """link.py's texts are matched here: a changed one must not fall through unnoticed."""
    said = re.findall(r'on_notice\(f"((?:[^"\\]|\\.)*)"\)', inspect.getsource(linkmod))
    assert len(said) == 5
    for s in said:
        s = re.sub(r"\{.*?\}", "Travel laptop", s).replace('\\"', '"')
        title, sub = popup.split_notice(s)
        assert title != s and "Travel laptop" in title and sub, s
    assert popup.split_notice("Copied files don't cross. Drag them over instead") == ("Copied files don't cross", "Drag them over instead")
    assert popup.split_notice("Link paused") == ("Link paused", "")


# ---- full and small
def test_hover_brings_it_back_and_it_stays_under_the_pointer(d):
    d.seen = {A: False}
    d.look()
    d.go(60)
    d.b.hover(d.now)
    d.over = True
    assert d.look() == SEES and d.full
    d.go(HOVER * 3)
    assert d.full
    d.over = False
    d.go(HOVER + 0.1)
    assert not d.full and d.b.due() is None


# ---- motion
def run(m, secs=1.0, dt=0.0156):
    n = 0
    while m.left > 0 and n * dt < secs:
        n += 1
        if not m.step(dt):
            break
    return n * dt


def test_it_comes_softly_and_leaves_faster():
    m = Motion()
    m.aim(True, 300, 52, ["a"])
    assert m.p.value == 0 and m.w.value == 300 and m.parts == {"a": [1.0, 1.0]}     # the card comes as it is
    came = run(m)
    assert 0.18 <= came <= 0.33 and m.p.value == 1 and m.left == 0
    m.aim(False)
    left = run(m)
    assert left < came * 0.75 and m.gone and m.left == 0


def test_turned_round_midway_without_a_jump():
    m = Motion()
    m.aim(True, 300, 52, ["a"])
    for _ in range(5):
        m.step(0.0156)
    at, speed = m.p.value, m.p.velocity
    assert 0.1 < at < 0.95 and speed > 0
    m.aim(False)
    assert (m.p.value, m.p.velocity) == (at, speed)
    m.step(0.001)
    assert abs(m.p.value - at) < 0.03
    m.step(0.0156)
    at = m.p.value
    m.aim(True, 200, 32, ["b"])                                 # and back again, with other words
    assert m.p.value == at and m.w.value == 300 and m.parts["a"][0] == 1.0
    last, seen = m.w.value, m.parts["a"][0]
    while m.step(0.0156):
        assert abs(m.w.value - last) < 30 and abs(m.parts.get("a", [0])[0] - seen) < 0.3
        last, seen = m.w.value, m.parts.get("a", [0])[0]
    assert m.w.value == 200 and m.parts == {"b": [1.0, 1.0]} and m.p.value == 1


def test_words_turn_round_midway_too():
    m = Motion()
    m.aim(True, 300, 52, ["a"])
    run(m)
    m.aim(True, 400, 52, ["b"])
    m.step(0.0156)
    m.step(0.0156)
    a = m.parts["a"][0]
    assert 0 < a < 1
    m.aim(True, 300, 52, ["a"])
    assert m.parts["a"] == [a, 1.0]
    run(m)
    assert m.parts == {"a": [1.0, 1.0]} and m.w.value == 300


def test_it_never_moves_longer_than_half_a_second():
    m = Motion()
    m.aim(True, 300, 52, ["a"])
    run(m)
    m.w.velocity = 1e6
    m.aim(True, 9000, 900, ["b"])
    assert run(m) < 0.5 and m.w.value == 9000


def test_animations_off_means_there_or_not():
    m = Motion()
    m.aim(True, 300, 52, ["a"], still=True)
    assert m.p.value == 1 and m.left == 0
    m.aim(True, 200, 32, ["b"], still=True)
    assert m.w.value == 200 and m.parts == {"b": [1.0, 1.0]} and m.left == 0
    m.aim(False, still=True)
    assert m.gone and m.left == 0


# ---- the window
class World:
    def __init__(self, animated=True):
        self.f, self.stopped = Facts({}, None, {A}), []
        self.p = Popup(lambda: self.f, self.stopped.append, lambda: False, animated=lambda: animated)
        assert wait(lambda: self.p.hwnd)

    def set(self, seen=None, driver=None):
        self.f = Facts(seen or {}, driver, {A})
        self.p.changed()

    def until(self, cond, t=3.0):
        """cond is true, and the popup's thread is through with what made it so."""
        ok, done = wait(cond, t), threading.Event()
        self.p.tell(lambda b, now: done.set())
        return ok and done.wait(2)

    def still(self):
        return self.until(lambda: True) and self.until(lambda: popup.FRAME not in self.p.timers and self.p.motion.left == 0, 2)


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setattr(popup, "QUIET", True)
    monkeypatch.setattr(popup, "FULL", 0.6)
    monkeypatch.setattr(popup, "NOTE", 0.6)
    monkeypatch.setattr(popup, "GRACE", 0.1)
    made = []

    def make(**k):
        made.append(World(**k))
        return made[-1]
    yield make
    for w in made:
        w.p.close()
        w.p.thread.join(2)
        assert not w.p.thread.is_alive()


def switches(tid):
    """How often that thread has run so far."""
    from test_idle import TOGETHER
    ns = {}
    exec("import ctypes, os\nfrom ctypes import wintypes as W\n" + TOGETHER[TOGETHER.index("class T("):TOGETHER.index("app.link.link.net")], ns)
    return ns["switches"]()[tid]


def test_no_timer_and_no_wakeup_once_it_is_still(world):
    w = world()
    p, u = w.p, w.p.u
    tid = p.thread.native_id
    w.set({A: ("Travel laptop", False)})
    assert w.until(lambda: p.scene is not None and u.IsWindowVisible(p.hwnd)) and popup.LATER in p.timers
    assert w.until(lambda: not p.full, 2) and w.still()            # the small pill, for as long as somebody looks
    time.sleep(0.1)
    assert not p.timers and u.IsWindowVisible(p.hwnd) and u.IsWindowVisible(p.hit)
    frames, min_runs = p.frames, None
    for _ in range(3):                                          # a busy computer may interrupt it: the quietest of three
        n = switches(tid)
        time.sleep(1)
        n = switches(tid) - n
        min_runs = n if min_runs is None else min(n, min_runs)
    assert min_runs == 0 and p.frames == frames
    w.set()
    assert w.until(lambda: p.scene is None, 3) and w.still()
    assert not p.timers and not u.IsWindowVisible(p.hwnd) and not u.IsWindowVisible(p.hit) and p.frame is None


def test_a_movement_is_short_and_not_too_many_frames(world):
    w = world()
    w.set({A: ("Travel laptop", False)})
    assert w.until(lambda: w.p.scene) and w.still()
    assert 6 <= w.p.frames <= 32                                # 0.45 s at 60 to 65 a second, and the first and last one


def test_animations_off_draws_once(world):
    w = world(animated=False)
    w.set({A: ("Travel laptop", False)})
    assert w.until(lambda: w.p.scene and w.p.frames)
    assert w.p.frames == 1 and popup.FRAME not in w.p.timers and w.p.u.IsWindowVisible(w.p.hwnd)
    w.set()
    assert w.until(lambda: w.p.scene is None, 3) and w.until(lambda: not w.p.u.IsWindowVisible(w.p.hwnd))


def test_the_window_takes_no_focus_and_no_clicks_but_on_stop(world):
    w = world()
    p, u = w.p, w.p.u
    w.set({A: ("Travel laptop", False)})
    assert w.until(lambda: p.full and u.IsWindowVisible(p.hwnd)) and w.still()
    for h in (p.hwnd, p.hit):
        ex = u.GetWindowLongPtrW(h, -20)
        assert ex & 0x08000000 and ex & 0x8 and ex & 0x80           # never active, on top, not in the taskbar
        a = wintypes.DWORD()
        u.GetWindowDisplayAffinity(h, ctypes.byref(a))
        assert a.value == 0x11                                      # not in the picture the other laptop gets
    assert u.GetWindowLongPtrW(p.hwnd, -20) & 0x20                  # clicks go through the card
    r, s = wintypes.RECT(), wintypes.RECT()
    u.GetWindowRect(p.hwnd, ctypes.byref(r))
    u.GetWindowRect(p.hit, ctypes.byref(s))
    assert r.right < 0 and r.left < s.left and s.right < r.right and r.top < s.top and s.bottom < r.bottom
    assert u.SendMessageW(p.hit, 0x21, 0, 0) == 3
    assert u.GetForegroundWindow() not in (p.hwnd, p.hit)
    assert w.until(lambda: not p.full, 2) and w.still()
    assert not u.GetWindowLongPtrW(p.hwnd, -20) & 0x20              # the pill feels the pointer
    u.PostMessageW(p.hwnd, 0x200, 0, 0)
    assert w.until(lambda: p.full) and u.GetWindowLongPtrW(p.hwnd, -20) & 0x20
    u.PostMessageW(p.button, 0xF5, 0, 0)                            # what a screen reader does: BM_CLICK
    assert w.until(lambda: w.stopped == [[A]])


def test_changes_in_quick_succession_end_right(world):
    w = world()
    a = {A: ("Travel laptop", False)}
    for i in range(30):
        w.set(a if i % 2 else {}, (A, "Travel laptop") if i % 3 == 0 else None)
        time.sleep(0.01)
    w.set(a, (A, "Travel laptop"))
    assert w.until(lambda: w.p.scene and w.p.scene.title == DRIVES[0]) and w.still()
    assert w.p.motion.p.value == 1


# ---- together with the rest
def test_stop_in_the_popup_ends_control_and_keeps_out(two):  # noqa: F811
    a, b, _, _ = two
    c = ready(a, b)
    who = a.config.host_id
    crowd = viewers.crowd(b.link)
    assert c.enter(0, 0.5) and wait(lambda: b.link.target.active is not None)
    f = crowd.facts()
    assert f.driver[0] == who and not f.seen and who in f.alive and f.why(who) == ""
    crowd.stop_here([who])
    assert wait(lambda: not c.entered)
    f = crowd.facts()
    assert f.driver is None and f.why(who) == "stopped"
    assert crowd.popup is None                                      # tests show nothing


def test_permissions_changed_here_are_looked_at_at_once(monkeypatch):
    monkeypatch.setattr(viewers, "LOOK", 30)
    from test_remotewin_window import Picture, fake_crowd
    others = set(threading.enumerate())           # left behind by tests before this one
    c, _ = fake_crowd()
    ch = Picture()
    w = c.begin(b"a", ch, None, {})
    time.sleep(0.1)
    c.config.host_perms = lambda d: {"control": False}
    viewers.changed(c.target)
    assert wait(lambda: not ch.open, 1) and ch.said[-1]["why"] == "permission"
    w.done()
    assert c.facts().why(b"a") == "permission" and not c.facts().seen
    assert wait(lambda: not [t for t in threading.enumerate() if t.name == "syncpad-viewers" and t not in others], 1)


def test_a_note_goes_to_the_page_and_to_the_popup_unless_the_page_is_in_front(two, monkeypatch):  # noqa: F811
    from syncpad.linkbackend import LinkBackend
    a, _, _, _ = two
    ba, page, notes = LinkBackend(a.link, input_factory=None, monitors=lambda: []), [], []
    ba.set_listener(lambda e: page.append(e.data))
    monkeypatch.setattr(viewers.crowd(a.link), "sign", lambda: types.SimpleNamespace(notice=notes.append))
    monkeypatch.setattr(popup, "ours_in_front", lambda: False)
    a.link.on_notice("Travel laptop locked, control returned")
    assert page == notes == ["Travel laptop locked, control returned"]
    monkeypatch.setattr(popup, "ours_in_front", lambda: True)
    a.link.on_notice("Travel laptop stopped control for 30 seconds")
    assert len(page) == 2 and len(notes) == 1
