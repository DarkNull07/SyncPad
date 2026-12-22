"""The window's inside, as Windows is told: up to the top, and never over a taskbar that hides itself."""
from ctypes import wintypes

from syncpad import webframe


def test_the_page_gets_the_title_bars_place():
    r = wintypes.RECT(109, 131, 1391, 1041)              # Windows' own answer for a window at 100,100 to 1400,1050
    webframe.client(r, 100, False, 9)
    assert (r.left, r.top, r.right, r.bottom) == (109, 100, 1391, 1041)


def test_maximised_leaves_room_for_a_hidden_taskbar_on_any_edge():
    for edge, want in ((None, (0, 0, 1920, 1080)), (0, (2, 0, 1920, 1080)), (1, (0, 2, 1920, 1080)),
                       (2, (0, 0, 1918, 1080)), (3, (0, 0, 1920, 1078))):
        r = wintypes.RECT(0, 22, 1920, 1080)             # the window itself reaches 9 px over each side
        webframe.client(r, -9, True, 9, () if edge is None else (edge,))
        assert (r.left, r.top, r.right, r.bottom) == want


def test_no_window_is_no_problem():
    assert not webframe.zoomed(0) and webframe.size(0) is None and not webframe.take_title(0)
