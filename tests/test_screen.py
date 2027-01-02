import sys
from contextlib import contextmanager
from unittest.mock import MagicMock, patch

import pytest
from keydaemon import _windows
from keydaemon.actions import MoveByAction, MoveToAction
from keydaemon.screen import (
    color_matches, get_pixel_color, get_pixel_hex, get_region, hex_to_rgb, mouse_position,
)


def test_hex_to_rgb_with_hash():
    assert hex_to_rgb("#3A7D44") == (58, 125, 68)


def test_hex_to_rgb_without_hash():
    assert hex_to_rgb("FF0000") == (255, 0, 0)


def test_hex_to_rgb_invalid():
    with pytest.raises(ValueError):
        hex_to_rgb("ZZZ")


def test_color_matches_exact():
    with patch("keydaemon.screen.get_pixel_color", return_value=(58, 125, 68)):
        assert color_matches(0, 0, "#3A7D44", tolerance=0)


def test_color_matches_within_tolerance():
    with patch("keydaemon.screen.get_pixel_color", return_value=(60, 127, 70)):
        assert color_matches(0, 0, "#3A7D44", tolerance=5)


def test_color_not_matches_outside_tolerance():
    with patch("keydaemon.screen.get_pixel_color", return_value=(200, 0, 0)):
        assert not color_matches(0, 0, "#3A7D44", tolerance=10)


def test_tolerance_is_the_same_0_to_255_scale_it_always_was():
    for tolerance in range(256):
        for off in (tolerance, tolerance + 1):
            if off <= 255:
                for pixel, target in (((off, 0, 0), "#000000"), ((255, 255 - off, 255), "#FFFFFF")):
                    with patch("keydaemon.screen.get_pixel_color", return_value=pixel):
                        assert color_matches(0, 0, target, tolerance) is (off == tolerance)


def test_light_gray_is_not_white():
    with patch("keydaemon.screen.get_pixel_color", return_value=(240, 240, 240)):
        assert not color_matches(0, 0, "#FFFFFF")


def test_get_pixel_hex_format():
    with patch("keydaemon.screen.get_pixel_color", return_value=(255, 0, 128)):
        result = get_pixel_hex(0, 0)
    assert result == "#FF0080"


def test_get_region_returns_pixels_in_screen_order(monkeypatch):
    from PIL import Image
    monkeypatch.setattr(_windows, "read_region", lambda *box: None)
    img = Image.new("RGBA", (3, 2))
    for py in range(2):
        for px in range(3):
            img.putpixel((px, py), (px, py, 7, 255))
    with patch("PIL.ImageGrab.grab", return_value=img) as grab:
        region = get_region(10, 20, 3, 2)
    grab.assert_called_once_with(bbox=(10, 20, 13, 22), all_screens=True)
    assert region == [(0, 0, 7), (1, 0, 7), (2, 0, 7), (0, 1, 7), (1, 1, 7), (2, 1, 7)]


def test_get_region_turns_windows_colors_the_right_way_around(monkeypatch):
    boxes = []

    def read(*box):
        boxes.append(box)
        return bytes([3, 2, 1, 0, 6, 5, 4, 0])  # blue, green, red, unused

    monkeypatch.setattr(_windows, "read_region", read)
    with patch("PIL.ImageGrab.grab") as grab:
        assert get_region(-10, 20, 2, 1) == [(1, 2, 3), (4, 5, 6)]
    assert boxes == [(-10, 20, 2, 1)]
    grab.assert_not_called()


@pytest.mark.parametrize("size", [(0, 5), (5, 0), (-1, 5)])
def test_get_region_rejects_empty_size(size):
    with pytest.raises(ValueError, match="positive"):
        get_region(0, 0, *size)


def test_pixel_color_falls_back_to_a_screenshot_of_every_monitor(monkeypatch):
    from PIL import Image
    monkeypatch.setattr(_windows, "read_pixel", lambda x, y: None)
    with patch("PIL.ImageGrab.grab", return_value=Image.new("RGB", (1, 1), (1, 2, 3))) as grab:
        assert get_pixel_color(-5, 7) == (1, 2, 3)
    grab.assert_called_once_with(bbox=(-5, 7, -4, 8), all_screens=True)


# ---------------------------------------------------------------------------
# Real pixels: every position has to be read and set with scaling awareness on
# ---------------------------------------------------------------------------

@pytest.fixture
def aware(monkeypatch):
    """aware() is whether the code is inside a real_pixels() block right now."""
    depth = []

    @contextmanager
    def block():
        depth.append(1)
        try:
            yield
        finally:
            depth.pop()

    monkeypatch.setattr(_windows, "real_pixels", block)
    return lambda: bool(depth)


class Mouse:
    """A mouse that records whether each position was used inside real_pixels()."""
    def __init__(self, aware):
        self.aware, self.uses, self.at = aware, [], (5, 6)

    @property
    def position(self):
        self.uses.append(self.aware())
        return self.at

    @position.setter
    def position(self, value):
        self.uses.append(self.aware())
        self.at = value


def test_mouse_position_is_in_real_pixels(aware, monkeypatch):
    mouse = Mouse(aware)
    monkeypatch.setattr("pynput.mouse.Controller", lambda: mouse)
    assert mouse_position() == (5, 6)
    assert mouse.uses == [True]


@pytest.mark.skipif(sys.platform != "win32", reason="needs Windows")
def test_moves_are_in_real_pixels_and_leave_the_thread_as_it_was():
    api = _windows._api()
    u = api.ctypes.windll.user32
    u.GetThreadDpiAwarenessContext.restype = api.ctypes.c_void_p
    u.GetAwarenessFromDpiAwarenessContext.argtypes = [api.ctypes.c_void_p]

    def mode():  # 2: real pixels on every monitor
        return u.GetAwarenessFromDpiAwarenessContext(u.GetThreadDpiAwarenessContext())

    before = mode()
    for action in (
        MoveToAction(900, 9, jitter=False), MoveByAction(3, 4, jitter=False),
        MoveToAction(9, 9, smooth=True), MoveByAction(9, 9, smooth=True),
    ):
        mouse = Mouse(lambda: mode() == 2)
        mouse.move = lambda dx, dy: mouse.uses.append(mode() == 2)
        with patch("keydaemon.actions.time.sleep"):
            action.execute(MagicMock(mouse=mouse))
        assert mouse.uses and all(mouse.uses)
        assert mode() == before


@pytest.mark.skipif(sys.platform != "win32", reason="needs Windows")
def test_reading_off_every_monitor_is_not_a_color():
    assert _windows.read_pixel(-30000, -30000) is None


@pytest.mark.skipif(sys.platform != "win32", reason="needs Windows")
def test_a_region_off_every_monitor_is_black():
    assert _windows.read_region(-30000, -30000, 3, 2) in (None, bytes(24))
