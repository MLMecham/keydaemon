"""Reading the screen. Positions are real pixels, the same ones mouse moves use.

(0, 0) is the top-left corner of the main monitor. Monitors to the left of it or
above it have negative positions.
"""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, BinaryIO

from hextol import is_match
from hextol.convert import hex_to_rgb

from keydaemon import _windows
from keydaemon._types import COLOR_METHOD, COLOR_TOLERANCE, HUE_TOLERANCE

if TYPE_CHECKING:
    from pathlib import Path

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
    return sample_matches(read_sample(x, y, size), hex_color, tolerance, min_percent, method)


def read_sample(
    x: int, y: int, size: tuple[int, int] | None = None
) -> tuple[int, int, int] | Image.Image:
    """One pixel as (r, g, b), or an area as an image."""
    return get_pixel_color(x, y) if size is None else _region_image(x, y, *size)


def sample_matches(
    sample: tuple[int, int, int] | Image.Image, hex_color: str, tolerance: float | None = None,
    min_percent: float | None = None, method: str = COLOR_METHOD,
) -> bool:
    """color_matches() for something that was already read."""
    return is_match(
        sample, hex_color, method=method,
        tolerance=default_tolerance(method) if tolerance is None else tolerance,
        aggregate="any" if min_percent is None else min_percent / 100,
    )


class Screenshot:
    """A picture of every monitor, which can be read at the same positions as the screen."""

    _CORNER = "keydaemon-corner"  # a note in the file: where its top-left corner is

    def __init__(
        self, image: Image.Image, corner: tuple[int, int] = (0, 0), whole: bool = True
    ) -> None:
        self.image = image
        self.corner = corner
        self.whole = whole  # False if there may have been more screen than it shows

    @classmethod
    def take(cls) -> Screenshot:
        bounds = _windows.screen_bounds()
        if bounds is not None:
            x, y, width, height = bounds
            return cls(_region_image(x, y, width, height), (x, y))
        from PIL import ImageGrab
        return cls(ImageGrab.grab(all_screens=True).convert("RGB"))

    def save(self, file: BinaryIO) -> None:
        from PIL.PngImagePlugin import PngInfo
        note = PngInfo()
        note.add_text(self._CORNER, "{},{}".format(*self.corner))
        self.image.save(file, format="PNG", pnginfo=note, compress_level=1)  # 1 is the fastest

    @classmethod
    def open(cls, path: str | Path) -> tuple[Screenshot, bool]:
        """The saved picture, and whether keydaemon took it, so that its corner is known."""
        from PIL import Image
        with Image.open(path) as image:
            corner = re.fullmatch(r"(-?\d+),(-?\d+)", str(image.info.get(cls._CORNER, "")))
            at = (int(corner[1]), int(corner[2])) if corner else (0, 0)
            shot = cls(image.convert("RGB"), at, whole=corner is not None)
        return shot, shot.whole

    def read_sample(
        self, x: int, y: int, size: tuple[int, int] | None = None
    ) -> tuple[int, int, int] | Image.Image:
        """Like read_sample() for the screen, which is black where there is no monitor.

        Outside a picture that may not show the whole screen, it raises ValueError.
        """
        left, top = x - self.corner[0], y - self.corner[1]
        width, height = size or (1, 1)
        outside = (
            left < 0 or top < 0
            or left + width > self.image.width or top + height > self.image.height
        )
        if outside and not self.whole:
            what = f"{x},{y}" + (f",{width}x{height}" if size else "")
            raise ValueError(f"{what} is outside the picture")
        area = self.image.crop((left, top, left + width, top + height))
        return area if size else area.getpixel((0, 0))


def get_pixel_hex(x: int, y: int) -> str:
    """Return the hex color string of the pixel at (x, y), e.g. '#3A7D44'."""
    r, g, b = get_pixel_color(x, y)
    return f"#{r:02X}{g:02X}{b:02X}"
