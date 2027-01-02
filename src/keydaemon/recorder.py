"""Turning what someone did with the mouse and keyboard into macro steps."""
from __future__ import annotations

import queue
import threading
import time
from collections import Counter, deque
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from keydaemon import _windows
from keydaemon._types import COLOR_TOLERANCE, GLOBAL_KILL_KEY
from keydaemon.guard import _combo_keys, _normalize_key

if TYPE_CHECKING:
    from PIL import Image

LONGEST_PAUSE = 2.0        # seconds; a longer one was probably someone thinking
LONG_HOLD = 0.2            # a key held at least this long keeps its hold time
DOUBLE_CLICK_TIME = 0.5    # clicks this close in time...
DOUBLE_CLICK_DISTANCE = 4  # ...and in pixels are one double-click

CHECK_REACH = 5            # a check looks this many pixels to each side of a click
CHECK_LEAST = 3            # percent; a color with less than this could be anywhere
CHECK_TIMEOUT = 10         # seconds to wait for it on playback
WATCH_INTERVAL = 0.05      # seconds between looks at what is under the mouse
WATCH_MAX_AGE = 0.5        # older than this, what was seen may not be what was clicked
PICTURE_MAX_DELAY = 0.5    # seconds; later than this, a picture may show something else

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
        self._waits: dict[tuple, str] = {}  # a step to put before some of the clicks
        self.clicks = 0
        self.keys = 0

    def now(self) -> float:
        return self._clock()

    def click(self, x: int, y: int) -> tuple:
        """Record a click. The result stands for it in wait_before()."""
        event = (self._clock(), "click", (int(x), int(y)))
        self._events.append(event)
        self.clicks += 1
        return event

    def wait_before(self, click: tuple, step: str) -> None:
        """Run `step` once the mouse is in place, before clicking."""
        self._waits[click] = step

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
                first, count = i, 1
                while i + 1 < len(events) and _same_click(events[i], events[i + 1]):
                    i += 1
                    count += 1
                ended = events[i][0]
                steps.append(f"move_to:{what[0]},{what[1]}")
                if events[first] in self._waits:
                    steps.append(self._waits[events[first]])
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


def wait_for_look(image: Image.Image, left: int, top: int) -> str | None:
    """A step that waits until the area at (left, top) looks like `image` again.

    It asks for the color that covers most of the area, and for half as much of it as
    there is now, so that a little movement doesn't matter. None if no color covers
    enough to be worth waiting for.
    """
    from hextol.compare import match_mask
    from hextol.convert import rgb_to_hex

    data = image.tobytes()
    colors = Counter(zip(data[0::3], data[1::3], data[2::3]))

    def covers(color: tuple[int, int, int]) -> int:
        alike = match_mask(list(colors), color, COLOR_TOLERANCE, "channel")
        return sum(count for count, same in zip(colors.values(), alike) if same)

    color = max(colors, key=covers)
    percent = covers(color) * 50 // (image.width * image.height)
    if percent < CHECK_LEAST:
        return None
    return (
        f"wait_for_color:{left},{top},{image.width}x{image.height}:{rgb_to_hex(*color)}"
        f":min={percent}%:every=0.1:{CHECK_TIMEOUT}"
    )


class ClickWatcher(threading.Thread):
    """Remembers what was around each click just before it, as a step that waits for it.

    The area under the mouse is read all the time, because after a click it may already
    look pressed. This has its own thread: clicks are reported by a listener that holds up
    the mouse while it is busy.
    """

    def __init__(self, recorder: Recorder, say: Callable[[str], None] = print) -> None:
        super().__init__(daemon=True, name="keydaemon-capture")
        self._recorder = recorder
        self._say = say
        self._clicks: queue.SimpleQueue[tuple | None] = queue.SimpleQueue()
        # The last few looks: when each was done, where the mouse was, what was around it,
        # and that area's corner. One that ends after a click may show its effect.
        self._looks: deque[tuple[float, tuple[int, int], Image.Image, tuple[int, int]]]
        self._looks = deque(maxlen=4)
        self._problem = ""

    def clicked(self, click: tuple) -> None:
        self._clicks.put(click)

    def finish(self) -> None:
        """Wait until every click has its step."""
        self._clicks.put(None)
        self.join()

    def run(self) -> None:
        while True:
            try:
                click = self._clicks.get(timeout=WATCH_INTERVAL)
            except queue.Empty:
                try:
                    self._look()
                except Exception as e:
                    self._problem = f" ({e})"
                continue
            if click is None:
                return
            self._handle(click)

    def _handle(self, click: tuple) -> None:
        when, _, (x, y) = click
        for seen, (mouse_x, mouse_y), image, corner in reversed(self._looks):
            near = max(abs(x - mouse_x), abs(y - mouse_y)) <= DOUBLE_CLICK_DISTANCE
            if near and 0 <= when - seen <= WATCH_MAX_AGE:
                step = wait_for_look(image, *corner)
                if step is None:
                    self._say("  No color stands out there, so that click won't wait for one.")
                else:
                    self._recorder.wait_before(click, step)
                return
        self._say(
            f"  Couldn't see that spot before the click{self._problem}, so it won't wait for it. "
            f"Resting the mouse there for a moment first helps."
        )

    def _look(self) -> None:
        from keydaemon.screen import mouse_position, read_sample
        x, y = mouse_position()
        left, top, right, bottom = (
            x - CHECK_REACH, y - CHECK_REACH, x + CHECK_REACH + 1, y + CHECK_REACH + 1
        )
        bounds = _windows.screen_bounds()
        if bounds is not None:  # past the edge there is nothing to read
            left, top = max(left, bounds[0]), max(top, bounds[1])
            right, bottom = min(right, bounds[0] + bounds[2]), min(bottom, bounds[1] + bounds[3])
        image = read_sample(left, top, (right - left, bottom - top))
        self._looks.append((self._recorder.now(), (x, y), image, (left, top)))


class ClickPictures:
    """Saves a screenshot at each click, and never takes one after finish() is called."""

    def __init__(
        self, folder: Path, clock: Callable[[], float] = time.monotonic,
        say: Callable[[str], None] = print,
    ) -> None:
        self._folder = folder
        self._clock = clock
        self._say = say
        self._clicks: queue.SimpleQueue[tuple[int, float] | None] = queue.SimpleQueue()
        self._taken: queue.Queue[tuple[int, Any] | None] = queue.Queue(maxsize=3)  # they are big
        self._finished = threading.Event()
        self._count = 0
        self.saved = 0
        # Saving takes much longer than looking, so it can't be allowed to delay the next one.
        self._threads = [
            threading.Thread(target=work, daemon=True, name=f"keydaemon-{work.__name__}")
            for work in (self._take, self._save)
        ]

    def start(self) -> None:
        for thread in self._threads:
            thread.start()

    def clicked(self) -> None:
        self._count += 1
        self._clicks.put((self._count, self._clock()))

    def finish(self) -> None:
        """Wait until the pictures taken so far are saved."""
        self._finished.set()
        self._clicks.put(None)
        for thread in self._threads:
            thread.join()

    def _take(self) -> None:
        from keydaemon.screen import Screenshot
        while (click := self._clicks.get()) is not None:
            number, when = click
            if self._finished.is_set() or self._clock() - when > PICTURE_MAX_DELAY:
                self._say(f"  No picture of click {number}: still busy with the one before.")
                continue
            try:
                shot = Screenshot.take()
            except Exception as e:
                self._say(f"  Couldn't take a picture of click {number}: {e}")
                continue
            self._taken.put((number, shot))
        self._taken.put(None)

    def _save(self) -> None:
        while (taken := self._taken.get()) is not None:
            number, shot = taken
            path = self._folder / f"click-{number}.png"
            try:
                with path.open("xb") as file:
                    shot.save(file)
                self.saved += 1
            except Exception as e:
                self._say(f"  Couldn't save the picture of click {number}: {e}")
                if not isinstance(e, FileExistsError):
                    path.unlink(missing_ok=True)  # it is only part of a picture
