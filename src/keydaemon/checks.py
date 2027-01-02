"""Named questions about the screen, and the and / or / not lines that join them."""
from __future__ import annotations

import re
import warnings
from collections.abc import Callable
from dataclasses import dataclass

from keydaemon._types import COLOR_AREA_LARGE, COLOR_METHOD
from keydaemon.errors import did_you_mean

_WORDS = ("and", "or", "not")
_NAME = r"[A-Za-z0-9_-]+"  # what TOML allows without quotes


def check_color(
    hex_color: str, size: tuple[int, int] | None, min_percent: float | None,
    tolerance: float | None, method: str,
) -> None:
    """Report a bad color check when the macro is made, not partway through a run."""
    from hextol.distance import METHODS

    from keydaemon.screen import hex_to_rgb
    try:
        hex_to_rgb(hex_color)
    except ValueError:
        raise ValueError(f'"{hex_color}" is not a color. Write it like #3A7D44') from None
    if not isinstance(method, str) or method not in METHODS:
        raise ValueError(
            f'there is no method called "{method}". Use one of: {", ".join(METHODS)}.'
            f"{did_you_mean(str(method), METHODS)}"
        )
    if tolerance is not None:
        number = isinstance(tolerance, (int, float)) and not isinstance(tolerance, bool)
        if not number or not 0 <= tolerance <= 100:
            raise ValueError(f"tolerance goes from 0 (the exact color) to 100, got {tolerance!r}")
    if size is not None:
        width, height = size
        if width <= 0 or height <= 0:
            raise ValueError(f"The area to check needs a width and height above 0, got {width}x{height}")
        if width * height > COLOR_AREA_LARGE:
            warnings.warn(
                f"Checking a {width}x{height} area can take a second or more each time, and the "
                f"macro can't stop partway through a check. A smaller area is faster.",
                stacklevel=4,
            )
    if min_percent is not None:
        if size is None:
            raise ValueError("min only works with an area, like 100,900,300x50")
        if not 0 < min_percent <= 100:
            raise ValueError(f"min must be above 0% and at most 100%, got {min_percent:g}%")


@dataclass(frozen=True)
class Check:
    """A yes or no question: is this color at this place on the screen?"""
    x: int
    y: int
    hex_color: str
    size: tuple[int, int] | None = None  # (width, height) of an area; None = one pixel
    min_percent: float | None = None  # how much of the area must match; None = any pixel
    tolerance: float | None = None  # 0 to 100; None = the method's default
    method: str = COLOR_METHOD

    def __post_init__(self) -> None:
        check_color(self.hex_color, self.size, self.min_percent, self.tolerance, self.method)

    def matches(self) -> bool:
        from keydaemon.screen import color_matches
        return color_matches(
            self.x, self.y, self.hex_color, self.tolerance, self.size, self.min_percent,
            self.method,
        )


def check_name(name: str) -> None:
    """Raise ValueError unless a check can be called `name`."""
    if not isinstance(name, str):
        raise ValueError(f"a check's name is text in quotes, not {name!r}")
    if name.lower() in _WORDS:
        raise ValueError(f'a check can\'t be called "{name}", because that word joins checks')
    if not re.fullmatch(_NAME, name):
        raise ValueError(f'a check\'s name can only have letters, numbers, _ and -, not "{name}"')


@dataclass(frozen=True)
class Condition:
    """Check names joined with and, or, not and parentheses."""
    text: str
    # ("check", name), ("not", tree), or ("and" / "or", tree, tree, ...)
    tree: tuple
    checks: dict[str, Check]  # the ones it uses

    def is_true(
        self, answers: dict[str, bool], stop_requested: Callable[[], bool] = lambda: False
    ) -> bool:
        """Look at the screen as little as possible. `answers` has what was already seen.

        After a stop it doesn't look any more, and the result means nothing.
        """
        return self._answer(self.tree, answers, stop_requested)

    def _answer(
        self, tree: tuple, answers: dict[str, bool], stop_requested: Callable[[], bool]
    ) -> bool:
        kind, *parts = tree
        if kind == "check":
            name = parts[0]
            if name not in answers:
                if stop_requested():
                    return False
                answers[name] = self.checks[name].matches()
            return answers[name]
        if kind == "not":
            return not self._answer(parts[0], answers, stop_requested)
        return (all if kind == "and" else any)(
            self._answer(part, answers, stop_requested) for part in parts
        )


def parse_condition(text: str, checks: dict[str, Check]) -> Condition:
    """Read a line like "bag_full and not (in_menu or dead)", or raise ValueError."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError('it needs the name of a check in quotes, like "in_menu"')
    words = re.findall(rf"{_NAME}|\S", text)
    used: dict[str, Check] = {}
    position = 0

    def peek() -> str | None:
        word = words[position] if position < len(words) else None
        return word.lower() if word and word.lower() in _WORDS else word

    def take() -> str | None:
        nonlocal position
        word = peek()
        position += 1
        return word

    def joined() -> tuple:
        parts, joiner = [single()], None
        while peek() in ("and", "or"):
            word = take()
            if joiner not in (None, word):
                raise ValueError(
                    "put parentheses around the part that goes together when using both and "
                    'and or, like "a and (b or c)"'
                )
            joiner = word
            parts.append(single())
        return parts[0] if joiner is None else (joiner, *parts)

    def single() -> tuple:
        before = words[position - 1] if position else None
        word = take()
        if word == "not":
            return ("not", single())
        if word == "(":
            tree = joined()
            if peek() not in (")", None):
                unexpected()
            if take() is None:
                raise ValueError(f'a ( is never closed in "{text}"')
            return tree
        if word is None or word in ("and", "or", ")"):
            where = f'after "{before}"' if before else "at the start"
            raise ValueError(f'a check\'s name is missing {where} in "{text}"')
        if not re.fullmatch(_NAME, word):
            raise ValueError(f'"{word}" can\'t be used here. Join check names with and, or, not')
        if word not in checks:
            raise ValueError(
                f'there is no check called "{word}" under [checks].{did_you_mean(word, checks)}'
            )
        used[word] = checks[word]
        return ("check", word)

    def unexpected() -> None:
        word = words[position]
        if word == ")":
            raise ValueError(f'there is a ) without a ( in "{text}"')
        if word != "(" and not re.fullmatch(_NAME, word):
            raise ValueError(f'"{word}" can\'t be used here. Join check names with and, or, not')
        raise ValueError(f'"{words[position - 1]}" and "{word}" need an and or an or between them')

    try:
        tree = joined()
    except RecursionError:
        raise ValueError("there are too many ( or not inside each other") from None
    if peek() is not None:
        unexpected()
    return Condition(text, tree, used)
