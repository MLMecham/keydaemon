from __future__ import annotations

from copy import deepcopy
from typing import TYPE_CHECKING

from keydaemon._types import COLOR_METHOD, COLOR_POLL_INTERVAL, LOOP_FOREVER
from keydaemon.actions import (
    Action,
    ClickAction,
    DoAction,
    IfColorAction,
    KillAllAction,
    MoveByAction,
    MoveToAction,
    PressAction,
    ReleaseAction,
    ScrollAction,
    SelfStopAction,
    NextRoundAction,
    TableStep,
    TapAction,
    TypeAction,
    WaitAction,
    WaitForColorAction,
)

from keydaemon.checks import Check, check_name

if TYPE_CHECKING:
    from keydaemon.runner import DaemonRunner, ExpandRunner, HotkeyRunner


class MacroBuilder:
    """Fluent builder — accumulates state, does nothing until .run()."""

    def __init__(self) -> None:
        self._actions: list[Action] = []
        self._interval: float | None = None
        self._repeat_times: int = 1
        self._jitter: float = 0.0
        self._exit_key: str | None = None
        self._hotkey: str | None = None
        self._hotkey_mode: str = "toggle"
        self._expansions: dict[str, str] = {}
        self._expand_pattern: str | None = None  # action-mode pattern (no replace)
        self._checks: dict[str, Check] = {}

    # ------------------------------------------------------------------
    # Scheduling
    # ------------------------------------------------------------------

    def every(self, seconds: float) -> MacroBuilder:
        """Wait this many seconds between runs of the sequence. Combine with loop() or repeat()."""
        self._interval = seconds
        return self

    def times_per_second(self, n: float) -> MacroBuilder:
        """Set the loop rate as a frequency instead of a period.

        ``times_per_second(20)`` is sugar for ``every(1 / 20)``. Clickers and
        anti-AFK loops are easier to reason about in Hz than in seconds.
        """
        if n <= 0:
            raise ValueError(f"times_per_second needs a positive rate, got {n!r}")
        self._interval = 1.0 / n
        return self

    def jitter(self, seconds: float) -> MacroBuilder:
        """Vary the wait between runs by up to this many seconds either way."""
        self._jitter = seconds
        return self

    def loop(self, times: int = LOOP_FOREVER) -> MacroBuilder:
        """Repeat the sequence forever, or `times` times."""
        self._repeat_times = times
        return self

    def repeat(self, times: int) -> MacroBuilder:
        """Repeat the sequence `times` times."""
        self._repeat_times = times
        return self

    def exit_key(self, key: str) -> MacroBuilder:
        """Stop the macro for good when this key is pressed, for example "f8"."""
        self._exit_key = key
        return self

    def hotkey(self, key: str, mode: str = "toggle") -> MacroBuilder:
        """
        Arm this macro behind a hotkey instead of running immediately.

        mode="toggle" (default): press the key to start the loop, press again to
        stop it. mode="once": each press runs the macro through its repeat count,
        and presses are ignored until it finishes, so don't combine it with loop().
        The program stays alive between presses; use exit_key to quit entirely.
        """
        self._hotkey = key
        self._hotkey_mode = mode
        return self

    def expand(self, pattern: str, replace: str | None = None) -> MacroBuilder:
        """
        Trigger on typed text: whenever `pattern` is typed anywhere, the trigger
        text is erased and `replace` is typed in its place.

        Call repeatedly to build a *bank* — every entry shares one keyboard
        listener::

            keydaemon.macro().expand("///a", "Hello").expand("///b", "cool dudes only")

        With replace=None, typing the pattern runs this macro's action sequence
        instead of typing text (at most one such action pattern per macro).

        Patterns must be typed without modifier keys mid-pattern (lowercase);
        any special key resets the match buffer.
        """
        if replace is None:
            if self._expand_pattern is not None:
                raise ValueError(
                    "Only one action-firing expand pattern per macro — text "
                    "replacements (replace=...) can be banked without limit"
                )
            self._expand_pattern = pattern
        else:
            self._expansions[pattern] = replace
        # No pattern may appear inside any replacement (its own or another's) —
        # typing that replacement would re-trigger an expansion forever.
        for pat in [*self._expansions, *([self._expand_pattern] if self._expand_pattern else [])]:
            for rep in self._expansions.values():
                if pat in rep:
                    raise ValueError(
                        f"replacement text {rep!r} contains the trigger pattern "
                        f"{pat!r} — typing it would re-trigger an expansion forever"
                    )
        return self

    # ------------------------------------------------------------------
    # Keyboard actions
    # ------------------------------------------------------------------

    def tap(self, key: str, duration: float | None = None) -> MacroBuilder:
        """Press and let go of a key, holding it for `duration` seconds (default: a random 40-80 ms)."""
        self._actions.append(TapAction(key=key, duration=duration))
        return self

    def press(self, key: str) -> MacroBuilder:
        """Hold down a key, or a mouse button ("left", "right", "middle"), until release()."""
        self._actions.append(PressAction(key=key))
        return self

    def release(self, key: str) -> MacroBuilder:
        """Let go of a key or mouse button held by press()."""
        self._actions.append(ReleaseAction(key=key))
        return self

    def type(self, text: str) -> MacroBuilder:
        """Type some text."""
        self._actions.append(TypeAction(text=text))
        return self

    def wait(self, seconds: float) -> MacroBuilder:
        """Pause before the next step."""
        self._actions.append(WaitAction(seconds=seconds))
        return self

    def sequence(self, keys: list[str]) -> MacroBuilder:
        """Tap several keys in order."""
        for key in keys:
            self.tap(key)
        return self

    # ------------------------------------------------------------------
    # Mouse actions
    # ------------------------------------------------------------------

    def move_to(self, x: int, y: int, smooth: bool = False, jitter: bool = True) -> MacroBuilder:
        """Move the mouse to a spot on the screen. `jitter` lands within 5 pixels of it."""
        self._actions.append(MoveToAction(x=x, y=y, smooth=smooth, jitter=jitter))
        return self

    def move_by(self, dx: int, dy: int, smooth: bool = False, jitter: bool = True) -> MacroBuilder:
        """Move the mouse from where it is now. Works for drags while a button is held."""
        self._actions.append(MoveByAction(dx=dx, dy=dy, smooth=smooth, jitter=jitter))
        return self

    def click(self, button: str = "left", count: int = 1) -> MacroBuilder:
        """Click where the mouse is. count=2 double-clicks."""
        self._actions.append(ClickAction(button=button, count=count))
        return self

    def scroll(self, amount: int, horizontal: bool = False) -> MacroBuilder:
        """Scroll up by `amount` wheel clicks, or down if it is negative."""
        self._actions.append(ScrollAction(amount=amount, horizontal=horizontal))
        return self

    def drag_to(self, x1: int, y1: int, x2: int, y2: int) -> MacroBuilder:
        """Sugar: move to start, hold left, smooth move to end, release."""
        self._actions.append(MoveToAction(x=x1, y=y1))
        self._actions.append(PressAction(key="left"))
        self._actions.append(MoveToAction(x=x2, y=y2, smooth=True, jitter=False))
        self._actions.append(ReleaseAction(key="left"))
        return self

    # ------------------------------------------------------------------
    # Screen conditions
    # ------------------------------------------------------------------

    def wait_for_color(
        self,
        x: int,
        y: int,
        hex_color: str,
        timeout: float | None = None,
        tolerance: float | None = None,
        *,
        size: tuple[int, int] | None = None,
        min_percent: float | None = None,
        every: float = COLOR_POLL_INTERVAL,
        method: str = COLOR_METHOD,
    ) -> MacroBuilder:
        """Wait until a pixel matches a color, checking every half second.

        `every` changes how often it checks, in seconds.

        If `timeout` seconds pass first, the macro stops with an error.

        `tolerance` is how different the color may be, from 0 (exact) to 100. `method`
        is how that is measured: "channel" (each of red, green and blue), "euclidean",
        "weighted", or "hue", which ignores brightness. The default tolerance is 4, or
        5 for hue.

        `size=(width, height)` checks an area with its top-left corner at (x, y). One
        matching pixel is enough, or `min_percent=30` needs 30% of the area to match.
        """
        self._actions.append(
            WaitForColorAction(
                x=x, y=y, hex_color=hex_color, timeout=timeout, tolerance=tolerance,
                size=size, min_percent=min_percent, every=every, method=method,
            )
        )
        return self

    def if_color(
        self,
        x: int,
        y: int,
        hex_color: str,
        then: str | None = None,
        otherwise: str | None = None,
        tolerance: float | None = None,
        *,
        size: tuple[int, int] | None = None,
        min_percent: float | None = None,
        method: str = COLOR_METHOD,
    ) -> MacroBuilder:
        """Check a pixel once and run `then` if it matches, or `otherwise` if it
        doesn't. Leave one out to do nothing on that side. Each is a saved macro's
        name ("heal") or one step written as in a macro file ("tap:h").

        `size=(width, height)` checks an area with its top-left corner at (x, y). One
        matching pixel is enough, or `min_percent=30` needs 30% of the area to match.

        `tolerance` and `method` work as in wait_for_color.

        Never waits (see wait_for_color for that); put it in a loop to keep
        checking. Macro names are references resolved exactly like .do().
        """
        self._actions.append(
            IfColorAction(
                x=x, y=y, hex_color=hex_color, then=then, otherwise=otherwise, tolerance=tolerance,
                size=size, min_percent=min_percent, method=method,
            )
        )
        return self

    def check(
        self,
        name: str,
        x: int,
        y: int,
        hex_color: str,
        tolerance: float | None = None,
        *,
        size: tuple[int, int] | None = None,
        min_percent: float | None = None,
        method: str = COLOR_METHOD,
    ) -> MacroBuilder:
        """Name a yes or no question about the screen, for if_() and else_if() to ask.

        This isn't a step: nothing looks at the screen until one of those needs it. The
        other arguments work as in wait_for_color.
        """
        check_name(name)
        self._add_check(name, Check(
            x=x, y=y, hex_color=hex_color, size=size, min_percent=min_percent,
            tolerance=tolerance, method=method,
        ))
        return self

    def if_(
        self,
        condition: str,
        do: str | list | MacroBuilder,
        *,
        wait_up_to: float | None = None,
        check_every: float | None = None,
    ) -> MacroBuilder:
        """Run `do` if `condition` is true, such as "bag_full and not in_menu".

        `condition` joins names given to check() with and, or, not and parentheses. `do`
        is one step written as in a macro file ("tap:h"), a saved macro's name ("heal"),
        a list of steps, or another builder such as ``keydaemon.macro().tap("h")``, whose
        steps and checks are used.

        `wait_up_to` keeps looking for up to that many seconds, every half second unless
        `check_every` says otherwise. Running out of time is the same as not being true.
        """
        return self._add_if("if", condition, do, wait_up_to, check_every)

    def else_if(
        self,
        condition: str,
        do: str | list | MacroBuilder,
        *,
        wait_up_to: float | None = None,
        check_every: float | None = None,
    ) -> MacroBuilder:
        """Right after if_() or else_if(): run `do` if none before it ran and this is true."""
        return self._add_if("else_if", condition, do, wait_up_to, check_every)

    def else_(self, do: str | list | MacroBuilder) -> MacroBuilder:
        """Right after if_() or else_if(): run `do` if none of them ran."""
        self._actions.append(TableStep({"else": self._steps(do)}))
        return self

    def _add_if(
        self, kind: str, condition: str, do: str | list | MacroBuilder,
        wait_up_to: float | None, check_every: float | None,
    ) -> MacroBuilder:
        table = {
            kind: condition, "wait_up_to": wait_up_to, "check_every": check_every, "do": self._steps(do),
        }
        self._actions.append(TableStep({k: v for k, v in table.items() if v is not None}))
        return self

    def _steps(self, do: str | list | MacroBuilder) -> str | list:
        if not isinstance(do, MacroBuilder):
            # A copy, so that changing the list later doesn't change this macro.
            return deepcopy(list(do)) if isinstance(do, (list, tuple)) else do
        new = vars(MacroBuilder())
        extra = [name for name, value in vars(do).items()
                 if name not in ("_actions", "_checks") and value != new.get(name)]
        if extra:
            raise ValueError(
                "only the steps and checks of a builder can be used inside another one, and this "
                "one also has settings such as a hotkey, every() or repeat(). To repeat some "
                "steps, use repeat_steps(). To run a saved macro, give its name"
            )
        for name, check in do._checks.items():
            self._add_check(name, check)
        return list(do._actions)

    def _add_check(self, name: str, check: Check) -> None:
        if self._checks.get(name, check) != check:
            raise ValueError(f'there are two different checks called "{name}"')
        self._checks[name] = check

    # ------------------------------------------------------------------
    # Composition
    # ------------------------------------------------------------------

    def repeat_steps(self, times: int, do: str | list | MacroBuilder) -> MacroBuilder:
        """Run `do` several times at this point. It takes the same things as in if_().

        repeat() and loop() repeat the whole macro instead.
        """
        self._actions.append(TableStep({"repeat": times, "do": self._steps(do)}))
        return self

    def next_round(self) -> MacroBuilder:
        """Skip to the next round of the nearest repeat_steps(), or of the macro."""
        self._actions.append(NextRoundAction())
        return self

    def do(self, name: str) -> MacroBuilder:
        """Run the saved macro `name`'s action sequence at this point.

        Python twin of the TOML ``do:`` verb. Stored as a reference, not a
        copy: .run() reads the target's TOML fresh each time (editing the
        target changes every macro that does it), and .save() writes
        ``do:name`` so the reference survives in the file. Only the target's
        actions run — its own scheduling (every/repeat/jitter) is ignored.
        Circular references and profile targets are rejected at run time.
        """
        self._actions.append(DoAction(name=name))
        return self

    # ------------------------------------------------------------------
    # Control
    # ------------------------------------------------------------------

    def stop_self(self) -> MacroBuilder:
        """Stop this macro (and its runner's children) when reached."""
        self._actions.append(SelfStopAction())
        return self

    def kill_all(self) -> MacroBuilder:
        """Stop EVERY macro in the process when reached — the programmatic
        equivalent of the emergency kill key. Pair with conditions (e.g. a
        wait_for_color) to bail out of all automation when something looks wrong."""
        self._actions.append(KillAllAction())
        return self

    # ------------------------------------------------------------------
    # Execution
    # ------------------------------------------------------------------

    def run(self) -> DaemonRunner | HotkeyRunner | ExpandRunner:
        """Start the macro in the background and return its runner.

        End a script with ``.run().join()``: when Python exits, the macro dies with
        it, possibly with a key still held down.
        """
        from keydaemon.guard import ensure_kill_key_unreachable
        from keydaemon.loader import resolve_do_actions
        from keydaemon.runner import DaemonRunner, ExpandRunner, HotkeyRunner
        from keydaemon.profile import Profile

        # Flatten .do() refs first so the guard sees the real combined
        # sequence — a sub-macro must not be able to smuggle in kill-combo keys.
        actions = resolve_do_actions(self._actions, self._checks)
        ensure_kill_key_unreachable(
            actions, hotkey=self._hotkey, exit_key=self._exit_key,
            repeat_times=self._passes(),
        )
        if self._expansions or self._expand_pattern is not None:
            if self._hotkey is not None:
                raise ValueError("A macro can't have both an expand pattern and a hotkey")
            runner = ExpandRunner(
                pattern=self._expand_pattern,
                actions=actions if self._expand_pattern else None,
                expansions=self._expansions,
            )
        elif self._hotkey is not None:
            runner = HotkeyRunner(
                hotkey=self._hotkey,
                actions=actions,
                interval=self._interval,
                repeat_times=self._repeat_times,
                jitter=self._jitter,
                mode=self._hotkey_mode,
            )
        else:
            runner = DaemonRunner(
                actions=actions,
                interval=self._interval,
                repeat_times=self._repeat_times,
                jitter=self._jitter,
            )
        p = Profile(exit_key=self._exit_key)
        p.add_runner(runner)
        p.start()
        return runner

    def _passes(self) -> int:
        """How many times the steps can run while still holding keys from before."""
        return LOOP_FOREVER if self._expand_pattern is not None else self._repeat_times

    def save(self, name: str, description: str = ""):
        """
        Write this macro to the keydaemon macros directory as `<name>.toml`,
        overwriting any existing file of that name — the Python script is the
        source of truth, so running it stamps its current behavior over the TOML.

        The saved file is a first-class CLI macro: run it with
        ``keydaemon run <name>``, see it in ``keydaemon list``, detach it,
        stop it by name.

        Raises ValueError if the macro uses Python-only features that TOML
        can't express (the file is left untouched in that case).
        """
        from keydaemon._paths import macro_path
        from keydaemon.export import builder_to_toml
        from keydaemon.guard import ensure_kill_key_unreachable
        from keydaemon.loader import check_saved, resolve_do_actions

        ensure_kill_key_unreachable(
            resolve_do_actions(self._actions, self._checks, lookup=False), hotkey=self._hotkey, exit_key=self._exit_key, name=name,
            repeat_times=self._passes(),
        )
        text = builder_to_toml(self, name=name, description=description)
        path = macro_path(name)
        check_saved(text, path)
        path.write_text(text, encoding="utf-8")
        return path
