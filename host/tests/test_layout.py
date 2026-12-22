"""The arrangement of laptops and the maths of crossing between them."""
import itertools

import pytest

from syncpad import motion
from syncpad.layout import Arrangement, Laptop, Monitor, enumerate_monitors

DPIS = (96, 120, 144, 192)          # 100, 125, 150, 200 %


def side_by_side(dpi_a, dpi_b, wa=(1920, 1080), wb=(1920, 1080)):
    a = Laptop("A", "Desk", [Monitor("a1", 0, 0, *wa, dpi=dpi_a, primary=True)], local=True)
    b = Laptop("B", "Travel", [Monitor("b1", 0, 0, *wb, dpi=dpi_b, primary=True)])
    arr = Arrangement([a])
    arr.put(b)
    return arr


def test_new_laptop_goes_right_tops_aligned():
    arr = side_by_side(96, 144)
    a, b = arr.laptops
    assert b.bounds()[0] == pytest.approx(a.bounds()[2])
    assert b.bounds()[1] == pytest.approx(a.bounds()[1])
    assert arr.valid()


@pytest.mark.parametrize("da,db", list(itertools.product(DPIS, DPIS)))
def test_crossing_roundtrip_within_one_pixel(da, db):
    arr = side_by_side(da, db, (2560, 1600), (1920, 1200))
    a, b = arr.laptops
    ma, mb = a.monitors[0], b.monitors[0]
    shared_hi = min(a.rect(ma)[3], b.rect(mb)[3])
    for y in range(0, ma.h, 7):
        if (y + 0.5) / ma.dpi > shared_hi:
            assert arr.cross("A", "a1", "right", y) is None          # dead zone below the smaller screen
            continue
        land = arr.cross("A", "a1", "right", y)
        assert land and land.laptop == "B" and land.x == 0 and land.edge == "left"
        # Same physical height on both screens.
        assert abs((land.y + 0.5) / db - (y + 0.5) / da) <= 1 / min(da, db) + 1e-9
        back = arr.cross("B", "b1", "left", land.y)
        assert back and back.x == ma.w - 1
        assert abs(back.y - y) <= 1


def test_4k_at_150_lines_up_with_1080p_at_100():
    arr = side_by_side(144, 96, (3840, 2160), (1920, 1080))
    # 3840/144 = 26.7 in wide; 2160/144 = 15 in tall; 1080/96 = 11.25 in tall
    land = arr.cross("A", "a1", "right", 720)        # 5 in down
    assert land.y == pytest.approx(480, abs=1)       # 5 in down at 96 dpi
    assert arr.cross("A", "a1", "right", 2000) is None


def test_dead_zones_and_edge_pixels():
    arr = side_by_side(96, 96, (1920, 1080), (1280, 720))
    dz = arr.dead_zones("A", "a1", "right")
    assert len(dz) == 1 and dz[0][0] == pytest.approx(7.5) and dz[0][1] == pytest.approx(11.25)
    assert arr.dead_zones("A", "a1", "left") == [(0.0, 11.25)]
    spans = arr.edge_pixels("A")
    assert spans == [("a1", "right", 0, 719)]


def test_three_monitors_mixed_orientation():
    a = Laptop("A", "Desk", [
        Monitor("m1", 0, 0, 1920, 1080, 96, True),
        Monitor("m2", 1920, -420, 1080, 1920, 96),          # portrait, to the right
        Monitor("m3", -2560, 0, 2560, 1440, 120),
    ], local=True)
    b = Laptop("B", "Laptop", [Monitor("b1", 0, 0, 2880, 1800, 192, True)])
    arr = Arrangement([a])
    arr.put(b)
    # B was placed right of the portrait monitor, tops aligned with it.
    land = arr.cross("A", "m2", "right", -420)
    assert land and land.laptop == "B" and land.y == 0
    assert arr.cross("A", "m1", "right", 500) is None       # m1's right edge touches A's own m2, not B
    back = arr.cross("B", "b1", "left", land.y)
    assert back.monitor == "m2" and back.x == 1920 + 1080 - 1 and abs(back.y - (-420)) <= 1
    assert arr.valid()


def test_monitor_left_of_primary_negative_coords():
    a = Laptop("A", "Desk", [Monitor("m1", 0, 0, 1920, 1080, 96, True), Monitor("m0", -1600, 200, 1600, 900, 96)], local=True)
    b = Laptop("B", "Left", [Monitor("b1", 0, 0, 1920, 1080, 144, True)])
    arr = Arrangement([a, b])
    bl = b.bounds()
    al = a.bounds()
    b.ox, b.oy = al[0] - (bl[2] - bl[0]), a.rect(a.monitor("m0"))[1]
    land = arr.cross("A", "m0", "left", 200)
    assert land and land.monitor == "b1" and land.x == 1919 and land.y == 0
    back = arr.cross("B", "b1", "right", 0)
    assert back.monitor == "m0" and back.x == -1600 and back.y == 200


def test_top_and_bottom_edges():
    a = Laptop("A", "Desk", [Monitor("a1", 0, 0, 1920, 1080, 120, True)], local=True)
    b = Laptop("B", "Above", [Monitor("b1", 0, 0, 1920, 1080, 96, True)])
    arr = Arrangement([a, b])
    b.oy = -1080 / 96
    land = arr.cross("A", "a1", "top", 100)
    assert land.edge == "bottom" and land.y == 1079 and abs(land.x - round(100.5 / 120 * 96)) <= 1
    back = arr.cross("B", "b1", "bottom", land.x)
    assert back.y == 0 and abs(back.x - 100) <= 1


def test_snapping_pulls_flush_and_aligns_tops():
    arr = side_by_side(96, 144)
    b = arr.laptop("B")
    b.ox += 0.3
    b.oy += 0.2
    assert not arr.segments()
    ox, oy, segs = arr.snap("B", 0.5)
    assert segs
    b.ox, b.oy = ox, oy
    assert b.bounds()[0] == pytest.approx(arr.laptop("A").bounds()[2])
    assert b.bounds()[1] == pytest.approx(arr.laptop("A").bounds()[1])
    assert arr.valid()


def test_snapping_out_of_reach_and_overlap_invalid():
    arr = side_by_side(96, 96)
    b = arr.laptop("B")
    b.ox += 3
    assert arr.snap("B", 0.5)[2] == []
    assert not arr.valid()                 # not touching
    b.ox -= 8
    assert arr.overlaps() and not arr.valid()


def test_json_roundtrip():
    arr = side_by_side(120, 192)
    arr.laptop("B").oy = 1.25
    again = Arrangement.from_json(arr.to_json())
    assert again.to_dict() == arr.to_dict()
    assert again.local.id == "A"
    assert again.cross("A", "a1", "right", 300) == arr.cross("A", "a1", "right", 300)


def test_put_keeps_place():
    arr = side_by_side(96, 96)
    arr.laptop("B").oy = 2.0
    arr.put(Laptop("B", "Renamed", [Monitor("b1", 0, 0, 2560, 1440, 144, True)]))
    assert arr.laptop("B").oy == 2.0 and arr.laptop("B").name == "Renamed"


def test_enumerate_monitors_real():
    ms = enumerate_monitors()
    assert ms and ms[0].w > 0 and ms[0].dpi >= 96
    assert len({m.id for m in ms}) == len(ms)


# ---- motion
def test_spring_settles_near_220ms():
    s = motion.Spring(0.0)
    s.target = 1.0
    t, settled = 0.0, None
    while t < 1.0:
        s.step(1 / 120)
        t += 1 / 120
        if settled is None and s.done():
            settled = t
    assert s.value == pytest.approx(1.0, abs=1e-3)
    assert 0.15 < settled < 0.45


def test_ease_out_matches_bezier():
    assert motion.ease_out(0) == 0 and motion.ease_out(1) == 1
    assert motion.ease_out(0.5) > 0.85             # this curve front-loads heavily
    xs = [motion.ease_out(i / 20) for i in range(21)]
    assert xs == sorted(xs)


def test_reduced_motion_is_bool():
    assert isinstance(motion.reduced_motion(), bool)
