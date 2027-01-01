"""Turning what someone did with the mouse and keyboard into macro steps."""
from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from keydaemon._types import GLOBAL_KILL_KEY
from keydaemon.guard import _combo_keys, _normalize_key

LONGEST_PAUSE = 2.0        # seconds; a longer one was probably someone thinking
LONG_HOLD = 0.2            # a key held at least this long keeps its hold time
DOUBLE_CLICK_TIME = 0.5    # clicks this close in time...
DOUBLE_CLICK_DISTANCE = 4  # ...and in pixels are one double-click

_SIMPLER = {"shift_l": "shift", "ctrl_l": "ctrl", "alt_l": "alt", "cmd_l": "cmd"}
_NUMPAD = {0x60 + digit: str(digit) for digit in range(10)}  # Windows key codes
_ARROWS = ("up", "down", "left", "right")
_KILL_COMBO = _combo_keys(GLOBAL_KILL_KEY)


def key_name(key: Any, canonical: Callable[[Any], Any]) -> str | None:
    """The name a macro step uses for a pynput key, or None if it has none.

    Characters are named by the key itself, so Shift+1 is shift and "1", not "!".
    """
    if key is None:  # pynput couldn't tell
        return None
    name = getattr(key, "name", None)
    if name is not None:
        return _SIMPLER.get(name, name)
    if getattr(key, "vk", None) in _NUMPAD:
        return _NUMPAD[key.vk]
    char = getattr(canonical(key), "char", None)
    if not char or not char.isprintable() or char == ":":  # ":" separates a step's parts
        return None
    return char.lower()


class Recorder:
    """Collects clicks and key presses, then turns them into steps."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._events: list[tuple[float, str, Any]] = []  # (when, "click"/"down"/"up", what)
        self._down: set[str] = set()
        self.clicks = 0
        self.keys = 0

    def click(self, x: int, y: int) -> None:
        self._events.append((self._clock(), "click", (int(x), int(y))))
        self.clicks += 1

    def key_down(self, name: str) -> bool:
        """Record a key press. False if it wasn't new, or is the emergency kill combo."""
        if name in self._down:
            return False  # held keys repeat
        if _KILL_COMBO <= {_normalize_key(k) for k in (*self._down, name)}:
            return False  # a macro may not press it
        self._events.append((self._clock(), "down", name))
        self._down.add(name)
        self.keys += 1
        return True

    def key_up(self, name: str) -> None:
        if name in self._down:  # not the Enter that started the recording
            self._events.append((self._clock(), "up", name))
            self._down.discard(name)

    def steps(self, pause: float | None = None) -> list[str]:
        """The recording as macro steps.

        `pause` is the wait between inputs in seconds. None keeps the real pauses, cut
        to LONGEST_PAUSE unless a key is being held, when the time matters.
        """
        for name in sorted(self._down):
            self.key_up(name)  # nothing may stay held after the macro
        events = sorted(self._events, key=lambda e: e[0])  # two threads add to it
        steps: list[str] = []
        ended = 0.0
        held_keys: set[str] = set()
        i = 0
        while i < len(events):
            when, kind, what = events[i]
            if steps:
                if pause is not None:
                    gap = pause
                elif held_keys:
                    gap = round(when - ended, 2)
                else:
                    gap = round(min(when - ended, LONGEST_PAUSE), 2)
                if gap > 0:
                    steps.append(f"wait:{gap:g}")
            ended = when
            if kind == "click":
                count = 1
                while i + 1 < len(events) and _same_click(events[i], events[i + 1]):
                    i += 1
                    count += 1
                ended = events[i][0]
                steps.append(f"move_to:{what[0]},{what[1]}")
                steps.append("click:left" if count == 1 else f"click:left:{count}")
            elif kind == "down" and i + 1 < len(events) and events[i + 1][1:] == ("up", what):
                i += 1
                ended = events[i][0]
                held = ended - when
                steps.append(f"tap:{what}:{held:.2f}" if held >= LONG_HOLD else f"tap:{what}")
            else:
                (held_keys.add if kind == "down" else held_keys.discard)(what)
                # In press: and release:, a plain "left" would be the mouse button.
                name = f"arrow_{what}" if what in _ARROWS else what
                steps.append(f"{'press' if kind == 'down' else 'release'}:{name}")
            i += 1
        return steps


def _same_click(first: tuple[float, str, Any], second: tuple[float, str, Any]) -> bool:
    return (
        second[1] == "click"
        and second[0] - first[0] <= DOUBLE_CLICK_TIME
        and all(abs(a - b) <= DOUBLE_CLICK_DISTANCE for a, b in zip(first[2], second[2]))
    )
