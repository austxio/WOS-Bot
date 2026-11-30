import pytest

from coords import (
    ClientArea,
    CoordError,
    absolute_mouse_coords,
    map_point,
    point_in_child_client,
    unaware_client_to_physical,
)
from wininput import make_lparam, plan_click, plan_swipe, MK_LBUTTON, WM_LBUTTONDOWN


PORTRAIT = ClientArea(100, 200, 563, 1024)


def test_normalized_corners_and_center():
    origin = map_point(PORTRAIT, 0, 0, normalized=True)
    end = map_point(PORTRAIT, 1, 1, normalized=True)
    center = map_point(PORTRAIT, 0.5, 0.5, normalized=True)
    assert (origin.client_x, origin.client_y) == (0, 0)
    assert (end.client_x, end.client_y) == (562, 1023)
    assert center.client_x == 281
    assert center.client_y == 512


def test_pixels_pass_through_and_reject_outside():
    point = map_point(PORTRAIT, 120.4, 339.6)
    assert (point.client_x, point.client_y) == (120, 340)
    assert (point.screen_x, point.screen_y) == (220, 540)
    with pytest.raises(CoordError):
        map_point(PORTRAIT, 563, 10)
    with pytest.raises(CoordError):
        map_point(PORTRAIT, -1, 10)
    with pytest.raises(CoordError):
        map_point(PORTRAIT, 1.5, 0.2, normalized=True)


def test_window_move_changes_screen_point_only():
    moved = ClientArea(400, 50, 563, 1024)
    before = map_point(PORTRAIT, 120, 340)
    after = map_point(moved, 120, 340)
    assert (before.client_x, before.client_y) == (after.client_x, after.client_y) == (120, 340)
    assert (before.screen_x, before.screen_y) == (220, 540)
    assert (after.screen_x, after.screen_y) == (520, 390)


def test_resize_keeps_normalized_relative_position():
    small = map_point(PORTRAIT, 0.25, 0.75, normalized=True)
    large = map_point(ClientArea(100, 200, 844, 1536), 0.25, 0.75, normalized=True)
    assert small.client_x / (PORTRAIT.width - 1) == pytest.approx(0.25, abs=0.002)
    assert large.client_x / 843 == pytest.approx(0.25, abs=0.002)
    assert small.screen_x != large.screen_x
    assert small.screen_y == large.screen_y or small.client_y != large.client_y


def test_dpi_aware_points_are_not_scaled_again():
    # 150% display: the unaware logical client would be about 375x683.
    # After per-monitor awareness the rect is already the physical 563x1024.
    physical = ClientArea(150, 300, 563, 1024)
    point = map_point(physical, 100, 200)
    assert (point.screen_x, point.screen_y) == (250, 500)
    wrong = unaware_client_to_physical(100, 200, (150, 300), 1.5)
    assert (point.screen_x, point.screen_y) != wrong
    assert wrong == (int(round(150 * 1.5)) + 150, int(round(300 * 1.5)) + 300)


def test_sendinput_absolute_coords_cover_a_monitor_left_of_primary():
    assert absolute_mouse_coords(0, 0, 0, 0, 1920, 1080) == (0, 0)
    assert absolute_mouse_coords(1919, 1079, 0, 0, 1920, 1080) == (65535, 65535)
    left, _top = absolute_mouse_coords(-1920, 100, -1920, 0, 3840, 1080)
    assert left == 0
    primary, _ = absolute_mouse_coords(0, 100, -1920, 0, 3840, 1080)
    assert primary > left


def test_child_client_point_and_lparam():
    local = point_in_child_client((100, 80), (100, 120), 10, 50)
    assert local == (10, 10)
    assert make_lparam(-1, 5) == (5 << 16) | 0xFFFF
    click = plan_click(10, 20)
    assert len(click) == 3
    assert click[1].msg == WM_LBUTTONDOWN
    assert click[1].wparam == MK_LBUTTON
    swipe = plan_swipe(0, 0, 30, 0, 3)
    assert swipe[0].lparam == make_lparam(0, 0)
    assert swipe[-2].lparam == make_lparam(30, 0)
    assert swipe[-1].wparam == 0
