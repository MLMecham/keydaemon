from __future__ import annotations

import random
import threading
import time
import warnings
from dataclasses import dataclass
from typing import Callable, Protocol

from keydaemon import _windows
from keydaemon._keys import check_button, check_key
from keydaemon._types import (
    MOUSE_BUTTONS,
    POSITION_JITTER_PX,
    SMOOTH_STEP_DELAY,
    SMOOTH_STEPS,
    TAP_DURATION_MAX,
    TAP_DURATION_MIN,
    TAP_STOP_CHECK,
    COLOR_METHOD,
    COLOR_POLL_FAST,
    COLOR_POLL_INTERVAL,
)
from keydaemon.checks import Condition, check_color


class InputController(Protocol):
    """Structural protocol — tests inject a mock without subclassing."""
    keyboard: object
    mouse: object
    Key: object
    Button: object


def _resolve_key(name: str, Key: object) -> object:
    """Map a string key name to a pynput Key or raw string.

    arrow_left and friends are the arrow keys, for press: and release:, where a plain
    "left" or "right" means the mouse button.
    """
    if name in ("arrow_up", "arrow_down", "arrow_left", "arrow_right"):
        name = name[len("arrow_"):]
    resolved = getattr(Key, name, None)
    if resolved is None and len(name) > 1:
        raise ValueError(f'This computer has no "{name}" key.')
    return resolved if resolved is not None else name


def _resolve_button(name: str, Button: object) -> object:
    resolved = getattr(Button, name, None)
    if resolved is None:
        raise ValueError(f"Unknown mouse button: {name!r}")
    return resolved


# Inputs currently held down (a press: with no matching release: yet).
# A stop releases ONLY these — releasing something that was never pressed injects
# a spurious "up" event, and a stray right-button-up makes apps like the Ruffle
# Flash player open their right-click context menu. A plain clicker holds
# nothing, so its stop must release nothing.
#
# Each input maps to who is holding it: the controllers that pressed it (every
# runner has its own). A runner's stop gives up only its own holds, and an input
# goes up once nobody holds it, so stopping one macro leaves the others' keys
# alone. An explicit release: always lets go, whoever pressed. Taps are NOT tracked: a tap always completes its own
# press→release on its thread, so releasing it from the stop path would inject
# exactly the kind of spurious key-up this mechanism exists to avoid.
_held_mouse_buttons: dict[str, set[object]] = {}
_held_keys: dict[str, set[object]] = {}
_held_lock = threading.Lock()


# ---------------------------------------------------------------------------
# Keyboard actions
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class TapAction:
    key: str
    duration: float | None = None  # None = random default

    def __post_init__(self) -> None:
        check_key(self.key)

    def execute(self, ctrl: InputController, stop_requested: Callable[[], bool] = lambda: False) -> None:
        k = _resolve_key(self.key, ctrl.Key)
        hold = self.duration if self.duration is not None else random.uniform(TAP_DURATION_MIN, TAP_DURATION_MAX)
        landed = _windows.focused_window() != "admin"  # a blocked press needs no second release
        ctrl.keyboard.press(k)
        # Long holds (tap:w:5) sleep in steps, so a stop releases the key promptly.
        while hold > 0 and not stop_requested():
            step = min(hold, TAP_STOP_CHECK)
            time.sleep(step)
            hold -= step
        if landed:
            _windows.let_go(lambda: ctrl.keyboard.release(k), self.key)
        else:
            ctrl.keyboard.release(k)


@dataclass(frozen=True)
class PressAction:
    key: str

    def __post_init__(self) -> None:
        check_key(self.key, also=MOUSE_BUTTONS)

    def execute(self, ctrl: InputController, stop_requested: Callable[[], bool] = lambda: False) -> None:
        if self.key in MOUSE_BUTTONS:
            btn = _resolve_button(self.key, ctrl.Button)
            ctrl.mouse.press(btn)
            with _held_lock:
                _held_mouse_buttons.setdefault(self.key, set()).add(ctrl)
        else:
            ctrl.keyboard.press(_resolve_key(self.key, ctrl.Key))
            with _held_lock:
                _held_keys.setdefault(self.key, set()).add(ctrl)


@dataclass(frozen=True)
class ReleaseAction:
    key: str

    def __post_init__(self) -> None:
        check_key(self.key, also=MOUSE_BUTTONS)

    def execute(self, ctrl: InputController, stop_requested: Callable[[], bool] = lambda: False) -> None:
        if self.key in MOUSE_BUTTONS:
            btn = _resolve_button(self.key, ctrl.Button)
            _windows.let_go(lambda: ctrl.mouse.release(btn), self.key, mouse=True)
            with _held_lock:
                _held_mouse_buttons.pop(self.key, None)
        else:
            key = _resolve_key(self.key, ctrl.Key)
            _windows.let_go(lambda: ctrl.keyboard.release(key), self.key)
            with _held_lock:
                _held_keys.pop(self.key, None)


@dataclass(frozen=True)
class TypeAction:
    text: str

    def execute(self, ctrl: InputController, stop_requested: Callable[[], bool] = lambda: False) -> None:
        ctrl.keyboard.type(self.text)


@dataclass(frozen=True)
class WaitAction:
    seconds: float

    def execute(self, ctrl: InputController, stop_requested: Callable[[], bool] = lambda: False) -> None:
        from keydaemon.scheduler import _interruptible_sleep  # runtime import avoids a cycle
        _interruptible_sleep(self.seconds, stop_requested)


# ---------------------------------------------------------------------------
# Mouse actions
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class MoveToAction:
    x: int
    y: int
    smooth: bool = False
    jitter: bool = True

    @_windows.real_pixels()
    def execute(self, ctrl: InputController, stop_requested: Callable[[], bool] = lambda: False) -> None:
        tx = self.x + (random.randint(-POSITION_JITTER_PX, POSITION_JITTER_PX) if self.jitter else 0)
        ty = self.y + (random.randint(-POSITION_JITTER_PX, POSITION_JITTER_PX) if self.jitter else 0)
        cx, cy = ctrl.mouse.position
        if self.smooth:
            for i in range(1, SMOOTH_STEPS + 1):
                if stop_requested():
                    return
                t = i / SMOOTH_STEPS
                t_curved = t * t * (3 - 2 * t)
                nx = int(cx + (tx - cx) * t_curved)
                ny = int(cy + (ty - cy) * t_curved)
                # use move() so SendInput fires WM_MOUSEMOVE (required for drag in apps)
                ctrl.mouse.move(nx - cx, ny - cy)
                cx, cy = nx, ny
                time.sleep(SMOOTH_STEP_DELAY)
        else:
            # SetCursorPos for non-drawing teleport (before button press).
            # Use move_by() when button is held — it sends SendInput which generates drag events.
            ctrl.mouse.position = (tx, ty)


@dataclass(frozen=True)
class MoveByAction:
    dx: int
    dy: int
    smooth: bool = False
    jitter: bool = True  # disable for precise drawing

    @_windows.real_pixels()
    def execute(self, ctrl: InputController, stop_requested: Callable[[], bool] = lambda: False) -> None:
        jdx = self.dx + (random.randint(-2, 2) if self.jitter else 0)
        jdy = self.dy + (random.randint(-2, 2) if self.jitter else 0)
        if self.smooth:
            done_x = done_y = 0
            for i in range(1, SMOOTH_STEPS + 1):
                if stop_requested():
                    return
                t = i / SMOOTH_STEPS
                t_curved = t * t * (3 - 2 * t)
                step_x = int(jdx * t_curved) - done_x
                step_y = int(jdy * t_curved) - done_y
                ctrl.mouse.move(step_x, step_y)
                done_x += step_x
                done_y += step_y
                time.sleep(SMOOTH_STEP_DELAY)
        else:
            ctrl.mouse.move(jdx, jdy)


@dataclass(frozen=True)
class ClickAction:
    button: str = "left"
    count: int = 1

    def __post_init__(self) -> None:
        check_button(self.button)
        if self.count < 1:
            raise ValueError(f"it has to click at least once, not {self.count} times")

    def execute(self, ctrl: InputController, stop_requested: Callable[[], bool] = lambda: False) -> None:
        btn = _resolve_button(self.button, ctrl.Button)
        ctrl.mouse.click(btn, self.count)


@dataclass(frozen=True)
class ScrollAction:
    amount: int
    horizontal: bool = False

    def execute(self, ctrl: InputController, stop_requested: Callable[[], bool] = lambda: False) -> None:
        if self.horizontal:
            ctrl.mouse.scroll(self.amount, 0)
        else:
            ctrl.mouse.scroll(0, self.amount)


# ---------------------------------------------------------------------------
# Screen condition actions
# ---------------------------------------------------------------------------

def _check_every(every: float) -> None:
    if not every > 0:
        raise ValueError(f"every must be above 0 seconds, got {every:g}")
    if every < COLOR_POLL_FAST:
        warnings.warn(
            f"Checking a color every {every:g}s can use a lot of CPU. "
            f"{COLOR_POLL_FAST:g}s or more is easier on your computer.",
            stacklevel=4,
        )


def _run_steps(
    actions: tuple[Action, ...], ctrl: InputController, stop_requested: Callable[[], bool]
) -> None:
    for action in actions:
        if stop_requested():
            return
        action.execute(ctrl, stop_requested)


@dataclass(frozen=True)
class WaitForColorAction:
    x: int
    y: int
    hex_color: str
    timeout: float | None = None  # seconds; None = wait forever
    tolerance: float | None = None  # 0 to 100; None = the method's default
    size: tuple[int, int] | None = None  # (width, height) of an area; None = one pixel
    min_percent: float | None = None  # how much of the area must match; None = any pixel
    every: float = COLOR_POLL_INTERVAL  # seconds between looks
    method: str = COLOR_METHOD  # how colors are compared, see screen.color_matches

    def __post_init__(self) -> None:
        check_color(
            self.hex_color, self.size, self.min_percent, self.tolerance, self.method
        )
        _check_every(self.every)

    def execute(self, ctrl: InputController, stop_requested: Callable[[], bool] = lambda: False) -> None:
        from keydaemon.scheduler import _interruptible_sleep  # runtime import avoids a cycle
        from keydaemon.screen import color_matches
        started = time.monotonic()
        while not stop_requested():
            if color_matches(
                self.x, self.y, self.hex_color, self.tolerance, self.size, self.min_percent,
                self.method,
            ):
                return
            pause = self.every
            if self.timeout is not None:
                left = started + self.timeout - time.monotonic()
                if left <= 0:
                    what = "Pixel" if self.size is None else "The {}x{} area".format(*self.size)
                    raise TimeoutError(
                        f"{what} at ({self.x},{self.y}) did not match {self.hex_color!r} "
                        f"within {self.timeout}s"
                    )
                pause = min(pause, left)
            _interruptible_sleep(pause, stop_requested)


@dataclass(frozen=True)
class IfColorAction:
    """Check a pixel or an area once, then run one of two branches.

    ``then`` and ``otherwise`` are each a saved macro's name or one step such as
    ``tap:h`` (a ":" tells them apart); a side left as None does nothing. Like DoAction they are references: the loader fills in
    ``then_actions`` / ``otherwise_actions`` before anything runs, so a missing
    macro in either branch fails at load time rather than mid-run.
    """
    x: int
    y: int
    hex_color: str
    then: str | None = None
    otherwise: str | None = None
    tolerance: float | None = None  # 0 to 100; None = the method's default
    then_actions: tuple[Action, ...] | None = None
    otherwise_actions: tuple[Action, ...] | None = None
    size: tuple[int, int] | None = None  # (width, height) of an area; None = one pixel
    min_percent: float | None = None  # how much of the area must match; None = any pixel
    method: str = COLOR_METHOD

    def __post_init__(self) -> None:
        check_color(
            self.hex_color, self.size, self.min_percent, self.tolerance, self.method
        )
        if not self.then and not self.otherwise:
            raise ValueError("if_color needs something to run: then, otherwise (TOML: else), or both")

    def execute(self, ctrl: InputController, stop_requested: Callable[[], bool] = lambda: False) -> None:
        from keydaemon.screen import color_matches
        if self.then_actions is None or self.otherwise_actions is None:
            raise RuntimeError(
                "Unresolved if_color branches: a resolution step was skipped before running"
            )
        matched = color_matches(
            self.x, self.y, self.hex_color, self.tolerance, self.size, self.min_percent,
            self.method,
        )
        _run_steps(self.then_actions if matched else self.otherwise_actions, ctrl, stop_requested)


@dataclass(frozen=True)
class Branch:
    """One side of an IfAction."""
    condition: Condition | None  # None: the else, which needs nothing to be true
    actions: tuple[Action, ...]
    wait_up_to: float | None = None  # seconds to keep looking; None = look once
    every: float = COLOR_POLL_INTERVAL  # seconds between looks

    def __post_init__(self) -> None:
        if self.wait_up_to is not None and not self.wait_up_to > 0:
            raise ValueError(f"wait_up_to must be above 0 seconds, got {self.wait_up_to:g}")
        _check_every(self.every)

    def is_chosen(self, answers: dict[str, bool], stop_requested: Callable[[], bool]) -> bool:
        """Whether to run this side. `answers` is shared by all sides of the same if."""
        from keydaemon.scheduler import _interruptible_sleep  # runtime import avoids a cycle
        started = time.monotonic()
        while not stop_requested():
            if self.condition is None or self.condition.is_true(answers, stop_requested):
                return True
            left = started + (self.wait_up_to or 0) - time.monotonic()
            if left <= 0:
                return False
            _interruptible_sleep(min(self.every, left), stop_requested)
            answers.clear()  # look again, instead of remembering
        return False


@dataclass(frozen=True)
class IfAction:
    """An if step with any else_if and else after it. Runs the first side that is true."""
    branches: tuple[Branch, ...]

    def execute(self, ctrl: InputController, stop_requested: Callable[[], bool] = lambda: False) -> None:
        answers: dict[str, bool] = {}
        for branch in self.branches:
            if branch.is_chosen(answers, stop_requested):
                _run_steps(branch.actions, ctrl, stop_requested)
                return


# ---------------------------------------------------------------------------
# Control actions
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class RepeatAction:
    """Run some steps several times. next:round inside goes on to the next round."""
    times: int
    actions: tuple[Action, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.times, int) or isinstance(self.times, bool) or self.times < 1:
            raise ValueError(
                "repeat needs a whole number from 1 up. To repeat the whole macro forever, "
                "put repeat = -1 under [behavior]"
            )

    def execute(self, ctrl: InputController, stop_requested: Callable[[], bool] = lambda: False) -> None:
        for _ in range(self.times):
            if stop_requested():
                return
            try:
                _run_steps(self.actions, ctrl, stop_requested)
            except _NextRound:
                pass


@dataclass(frozen=True)
class NextRoundAction:
    """Skip to the next round of the nearest repeat, or of the macro."""

    def execute(self, ctrl: InputController, stop_requested: Callable[[], bool] = lambda: False) -> None:
        raise _NextRound()


class _NextRound(Exception):
    """Raised by NextRoundAction, and caught by whatever is repeating the steps."""


# ---------------------------------------------------------------------------
# Stopping
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class SelfStopAction:
    """Stop the macro this action runs in (and any children of its runner)."""

    def execute(self, ctrl: InputController, stop_requested: Callable[[], bool] = lambda: False) -> None:
        # Control flow, not a signal: the scheduler catches _SelfStop and exits
        # its loop, then the owning runner's thread wrapper calls runner.stop()
        # — cascading to children and releasing held inputs.
        raise _SelfStop()


@dataclass(frozen=True)
class KillAllAction:
    """Stop every macro in the process — same effect as the emergency kill key.

    This is the sanctioned way for a macro to invoke the global kill (the
    hardware combo itself is reserved and unbindable; see keydaemon.guard).
    Exists so conditional macros can bail out of everything, e.g.
    "if the screen goes red, kill all automation".
    """

    def execute(self, ctrl: InputController, stop_requested: Callable[[], bool] = lambda: False) -> None:
        from keydaemon.profile import stop_all  # runtime import avoids a cycle
        stop_all()
        # stop_all() already latched our own stop event, but raising makes the
        # exit immediate and unconditional rather than waiting for the next check.
        raise _SelfStop()


class _SelfStop(Exception):
    """Clean-exit control flow raised by SelfStopAction / KillAllAction."""


# ---------------------------------------------------------------------------
# Composition
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class DoAction:
    """Reference to another saved macro's action sequence (builder ``.do()``).

    A reference, never executed: MacroBuilder.run() flattens it into the
    target's actions via loader.resolve_do_actions() before any runner sees
    it, and .save() writes it back as a ``do:<name>`` string (the TOML loader
    flattens that form itself at load time).
    """
    name: str

    def execute(self, ctrl: InputController, stop_requested: Callable[[], bool] = lambda: False) -> None:
        raise RuntimeError(
            f"Unresolved do-reference to macro {self.name!r} — a resolution "
            "step was skipped before running"
        )


@dataclass(frozen=True)
class TableStep:
    """An if, else_if, else or repeat step as a macro file has it (builder ``.if_()``).

    A reference like DoAction: the loader turns it into an IfAction or RepeatAction
    before anything runs, and .save() writes it back as it is.
    """
    table: dict

    def execute(self, ctrl: InputController, stop_requested: Callable[[], bool] = lambda: False) -> None:
        raise RuntimeError("Unresolved step: a resolution step was skipped before running")


# ---------------------------------------------------------------------------
# Union type
# ---------------------------------------------------------------------------

Action = (
    TapAction
    | PressAction
    | ReleaseAction
    | TypeAction
    | WaitAction
    | MoveToAction
    | MoveByAction
    | ClickAction
    | ScrollAction
    | WaitForColorAction
    | IfColorAction
    | IfAction
    | RepeatAction
    | NextRoundAction
    | SelfStopAction
    | KillAllAction
    | DoAction
    | TableStep
)
