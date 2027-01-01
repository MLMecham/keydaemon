"""Reading the screen. Positions are real pixels, the same ones mouse moves use.

(0, 0) is the top-left corner of the main monitor. Monitors to the left of it or
above it have negative positions.
"""
from __future__ import annotations

from keydaemon import _windows


def mouse_position() -> tuple[int, int]:
    """Where the mouse is now, as (x, y)."""
    from pynput.mouse import Controller
    with _windows.real_pixels():
        x, y = Controller().position
    return int(x), int(y)


def get_pixel_color(x: int, y: int) -> tuple[int, int, int]:
    """Return the RGB color of the pixel at screen coordinates (x, y)."""
    color = _windows.read_pixel(x, y)
    if color is not None:
        return color
    from PIL import ImageGrab
    img = ImageGrab.grab(bbox=(x, y, x + 1, y + 1), all_screens=True)
    return img.getpixel((0, 0))[:3]


def get_region(x: int, y: int, width: int, height: int) -> list[tuple[int, int, int]]:
    """Read a rectangle of the screen once, as a flat list of (r, g, b) pixels.

    (x, y) is the top-left corner. Pixels run left to right, then top to bottom,
    so ``result[row * width + col]`` is screen position (x + col, y + row). One grab covers the whole rectangle, so
    this is much cheaper than calling get_pixel_color() for each pixel.
    """
    if width <= 0 or height <= 0:
        raise ValueError(f"Region needs a positive width and height, got {width}x{height}")
    from PIL import ImageGrab
    img = ImageGrab.grab(bbox=(x, y, x + width, y + height), all_screens=True).convert("RGB")
    data = img.tobytes()
    return list(zip(data[0::3], data[1::3], data[2::3]))


def hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    """Convert a hex color string like '#3A7D44' or '3A7D44' to (r, g, b)."""
    hex_color = hex_color.lstrip("#")
    if len(hex_color) != 6:
        raise ValueError(f"Invalid hex color: {hex_color!r}")
    r = int(hex_color[0:2], 16)
    g = int(hex_color[2:4], 16)
    b = int(hex_color[4:6], 16)
    return (r, g, b)


def color_matches(x: int, y: int, hex_color: str, tolerance: int = 10) -> bool:
    """Return True if the pixel at (x, y) is within tolerance of hex_color."""
    target = hex_to_rgb(hex_color)
    actual = get_pixel_color(x, y)
    return all(abs(a - t) <= tolerance for a, t in zip(actual, target))


def get_pixel_hex(x: int, y: int) -> str:
    """Return the hex color string of the pixel at (x, y), e.g. '#3A7D44'."""
    r, g, b = get_pixel_color(x, y)
    return f"#{r:02X}{g:02X}{b:02X}"
