"""Reading the screen. Positions are real pixels, the same ones mouse moves use.

(0, 0) is the top-left corner of the main monitor. Monitors to the left of it or
above it have negative positions.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from hextol import is_match
from hextol.convert import hex_to_rgb

from keydaemon import _windows
from keydaemon._types import COLOR_METHOD, COLOR_TOLERANCE, HUE_TOLERANCE

if TYPE_CHECKING:
    from PIL import Image

__all__ = [
    "color_matches", "default_tolerance", "get_pixel_color", "get_pixel_hex", "get_region", "hex_to_rgb",
    "mouse_position",
]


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
    so ``result[row * width + col]`` is screen position (x + col, y + row). The
    rectangle is read in one go, so this is much cheaper than calling
    get_pixel_color() for each pixel.
    """
    data = _region_image(x, y, width, height).tobytes()
    return list(zip(data[0::3], data[1::3], data[2::3]))


def _region_image(x: int, y: int, width: int, height: int) -> Image.Image:
    """A rectangle of the screen as an RGB image."""
    if width <= 0 or height <= 0:
        raise ValueError(f"Region needs a positive width and height, got {width}x{height}")
    data = _windows.read_region(x, y, width, height)
    if data is not None:
        from PIL import Image
        return Image.frombytes("RGB", (width, height), data, "raw", "BGRX")
    from PIL import ImageGrab
    return ImageGrab.grab(bbox=(x, y, x + width, y + height), all_screens=True).convert("RGB")


def default_tolerance(method: str) -> float:
    """How close a color has to be when a macro doesn't say, from 0 to 100."""
    return HUE_TOLERANCE if method == "hue" else COLOR_TOLERANCE


def color_matches(
    x: int, y: int, hex_color: str, tolerance: float | None = None,
    size: tuple[int, int] | None = None, min_percent: float | None = None,
    method: str = COLOR_METHOD,
) -> bool:
    """Whether the pixel at (x, y) is close to hex_color.

    ``tolerance`` goes from 0 (exactly that color) to 100. ``method`` is how the
    difference is measured: "channel" (red, green and blue must each be close),
    "euclidean", "weighted" or "hue" (ignores brightness). See hextol's documentation.

    With ``size``, (width, height), it checks the area whose top-left corner is (x, y):
    one matching pixel is enough, or ``min_percent`` of them if that is given.
    """
    sample = get_pixel_color(x, y) if size is None else _region_image(x, y, *size)
    return is_match(
        sample, hex_color, method=method,
        tolerance=default_tolerance(method) if tolerance is None else tolerance,
        aggregate="any" if min_percent is None else min_percent / 100,
    )


def get_pixel_hex(x: int, y: int) -> str:
    """Return the hex color string of the pixel at (x, y), e.g. '#3A7D44'."""
    r, g, b = get_pixel_color(x, y)
    return f"#{r:02X}{g:02X}{b:02X}"
