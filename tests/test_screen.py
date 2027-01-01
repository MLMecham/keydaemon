from unittest.mock import MagicMock, patch
import pytest
from keydaemon.screen import hex_to_rgb, color_matches, get_pixel_hex, get_region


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


def test_get_pixel_hex_format():
    with patch("keydaemon.screen.get_pixel_color", return_value=(255, 0, 128)):
        result = get_pixel_hex(0, 0)
    assert result == "#FF0080"


def test_get_region_returns_pixels_in_screen_order():
    from PIL import Image
    img = Image.new("RGBA", (3, 2))
    for py in range(2):
        for px in range(3):
            img.putpixel((px, py), (px, py, 7, 255))
    with patch("PIL.ImageGrab.grab", return_value=img) as grab:
        region = get_region(10, 20, 3, 2)
    grab.assert_called_once_with(bbox=(10, 20, 13, 22))
    assert region == [(0, 0, 7), (1, 0, 7), (2, 0, 7), (0, 1, 7), (1, 1, 7), (2, 1, 7)]


@pytest.mark.parametrize("size", [(0, 5), (5, 0), (-1, 5)])
def test_get_region_rejects_empty_size(size):
    with pytest.raises(ValueError, match="positive"):
        get_region(0, 0, *size)
