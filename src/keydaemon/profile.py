from __future__ import annotations

import platform
import sys
import time
import weakref
from collections.abc import Callable
from functools import partial
from typing import TYPE_CHECKING, TypeAlias

from keydaemon import _windows
from keydaemon._keys import hotkey_string
from keydaemon._types import GLOBAL_KILL_KEY
from keydaemon.errors import MacroError, MissingMacroError

if TYPE_CHECKING:
    from keydaemon.loader import LoadedMacro
    from keydaemon.runner import DaemonRunner, ExpandRunner

_PROFILE_REGISTRY: weakref.WeakSet[Profile] = weakref.WeakSet()

RunnerLike: TypeAlias = "DaemonRunner | ExpandRunner"


class Profile:
    """
    Execution context — owns a set of runners, an exit key, and the global kill listener.
    Every macro runs inside a Profile (explicit or implicit).
    """

    def __init__(
        self,
        name: str = "default",
        exit_key: str | None = None,
        on_macro_exit: Callable[[str], None] | None = None,
    ) -> None:
        self.name = name
        self._exit_key = exit_key
        self._on_macro_exit = on_macro_exit  # told a macro's name when its exit key stops it
        self._runners: list[RunnerLike] = []
        self._macro_exits: list[tuple[str, str, RunnerLike]] = []  # (key, macro name, runner)
        self._kill_listener = None
        self.skipped: list[str] = []  # macros left out because they are disabled
        self.stopped_by: str | None = None  # "exit_key" or "kill_key" once one is pressed

    @property
    def exit_key(self) -> str | None:
        return self._exit_key

    def add_runner(
        self, runner: RunnerLike, name: str = "", exit_key: str | None = None
    ) -> None:
        """Add a runner. Its own `exit_key` stops only that runner; the profile's
        exit key stops all of them."""
        self._runners.append(runner)
        if exit_key:
            self._macro_exits.append((hotkey_string(exit_key), name, runner))

    def start(self) -> None:
        _check_macos_permissions()
        try:
            for runner in self._runners:
                runner.start()
            _PROFILE_REGISTRY.add(self)  # first, so the kill combo can reach it
            self._register_kill_listeners()
        except BaseException as e:
            self.stop()  # or the macros would go on with nothing to stop them
            if isinstance(e, ValueError):  # pynput doesn't have this key on this system
                raise MacroError(f"this computer can't listen for the key {e}") from e
            raise

    def stop(self) -> None:
        for runner in self._runners:
            runner.stop()
        if self._kill_listener is not None:
            try:
                self._kill_listener.stop()
            except Exception:
                pass

    def join(self, timeout: float | None = None) -> None:
        """Wait until every macro has stopped, or until `timeout` seconds pass."""
        deadline = None if timeout is None else time.monotonic() + timeout
        for runner in self._runners:
            runner.join(None if deadline is None else max(0.0, deadline - time.monotonic()))

    @property
    def is_running(self) -> bool:
        return any(r.is_running for r in self._runners)

    def _register_kill_listeners(self) -> None:
        def on_activate_exit() -> None:
            self.stopped_by = "exit_key"
            self.stop()

        # Macros sharing an exit key all stop on it. The profile's own key and the
        # kill key go in last, so they win if a macro uses the same one.
        by_key: dict[str, list[tuple[str, RunnerLike]]] = {}
        for key, macro_name, runner in self._macro_exits:
            by_key.setdefault(key, []).append((macro_name, runner))
        hotkeys = {
            key: (lambda targets=targets: self._stop_macros(targets))
            for key, targets in by_key.items()
        }
        if self._exit_key:
            hotkeys[hotkey_string(self._exit_key)] = on_activate_exit
        hotkeys[GLOBAL_KILL_KEY] = _kill_combo_pressed

        self._kill_listener = _windows.hotkey_listener(hotkeys)
        self._kill_listener.start()
        _windows.listen_for_kill_combo(_kill_combo_pressed)

    def _stop_macros(self, targets: list[tuple[str, RunnerLike]]) -> None:
        for name, runner in targets:
            if runner._stopped:
                continue  # already finished, or the key was pressed again
            runner.stop()
            if self._on_macro_exit is not None:
                self._on_macro_exit(name)


def build_profile(
    name: str,
    on_macro_exit: Callable[[str], None] | None = None,
    on_run: Callable[[str, str], None] | None = None,
    on_error: Callable[[str, Exception], None] | None = None,
) -> tuple[Profile, list[LoadedMacro]]:
    """Load a profile TOML into a Profile that is ready to start, plus its macros.

    `on_run` is told a hotkey macro's name and "started", "finished" or "stopped".
    `on_error` is told a macro's name and the error that ended it.
    Disabled macros are left out and listed in the profile's `skipped`.
    Shared by the CLI and keydaemon.load() so the two can't drift.
    """
    from keydaemon.loader import is_enabled, load_macro, load_profile, profile_exit_key
    from keydaemon.runner import HotkeyRunner, make_runner

    p = Profile(name=name, exit_key=profile_exit_key(name), on_macro_exit=on_macro_exit)
    loaded = []
    for macro_name in load_profile(name):
        if is_enabled(macro_name):
            try:
                loaded.append(load_macro(macro_name))
            except MissingMacroError as e:
                raise MissingMacroError(f"{name}.toml: {e}") from None
        else:
            p.skipped.append(macro_name)
    for lm in loaded:
        runner = make_runner(lm)
        if on_run is not None and isinstance(runner, HotkeyRunner):
            runner.on_run = partial(on_run, lm.name)
        if on_error is not None:
            runner.on_error = partial(on_error, lm.name)
        p.add_runner(runner, name=lm.name, exit_key=lm.exit_key)
    return p, loaded


def _kill_combo_pressed() -> None:
    for profile in list(_PROFILE_REGISTRY):
        if profile.is_running:
            profile.stopped_by = "kill_key"
    stop_all()


def stop_all() -> None:
    """
    Kill everything. Two independent passes so nothing can survive:

    1. Ordered teardown through the profile tree — stops runners the clean way
       (releases held inputs, stops listeners child-first).
    2. Flat backstop sweep of every runner ever created — catches anything the
       tree can't reach (e.g. a child whose owning profile was garbage collected,
       since _PROFILE_REGISTRY holds only weak references).

    Runner.stop() is idempotent, so a runner hit by both passes stops once.
    """
    for profile in list(_PROFILE_REGISTRY):
        profile.stop()
    from keydaemon.runner import stop_all_runners
    stop_all_runners()


def _check_macos_permissions() -> None:
    if platform.system() != "Darwin":
        return
    try:
        from pynput import keyboard
        # Attempt to create a controller — fails loudly if no accessibility access
        keyboard.Controller()
    except Exception:
        print(
            "\nError: keydaemon needs Accessibility permissions on macOS.\n"
            "Go to: System Settings → Privacy & Security → Accessibility\n"
            "Enable your terminal app, then re-run keydaemon.\n",
            file=sys.stderr,
        )
        sys.exit(1)
