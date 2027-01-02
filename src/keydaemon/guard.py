"""Load-time protection for the emergency kill key.

GLOBAL_KILL_KEY is the one input that must always work: it is the user's
last resort when a macro floods the machine with synthetic events. Macros
therefore may not bind it as a hotkey/exit key, and may not synthesize the
combo by pressing its keys — either would shadow or hijack the escape hatch.

Macros that legitimately want kill semantics have sanctioned actions instead:
``stop:self`` / ``.stop_self()`` (this macro and its children) and
``stop:all`` / ``.kill_all()`` (every macro in the process).

Both the TOML loader and MacroBuilder.run() call ensure_kill_key_unreachable(),
so there is no path into a running macro that skips this check.
"""
from __future__ import annotations

from collections.abc import Iterable

from keydaemon._types import GLOBAL_KILL_KEY, LOOP_FOREVER
from keydaemon.actions import (
    Action,
    IfAction,
    IfColorAction,
    KillAllAction,
    PressAction,
    ReleaseAction,
    RepeatAction,
    SelfStopAction,
    NextRoundAction,
    TapAction,
)
from keydaemon.errors import MacroError

# Left/right variants count as the modifier itself — pynput's GlobalHotKeys
# treats <ctrl> as matching either physical key, so the guard must too.
_ALIASES = {
    "ctrl_l": "ctrl",
    "ctrl_r": "ctrl",
    "control": "ctrl",
    "shift_l": "shift",
    "shift_r": "shift",
    "alt_l": "alt",
    "alt_r": "alt",
    "alt_gr": "alt",
}


def _normalize_key(key: str) -> str:
    key = key.strip().lower().strip("<>")
    return _ALIASES.get(key, key)


def _combo_keys(combo: str) -> frozenset[str]:
    return frozenset(_normalize_key(part) for part in combo.split("+"))


_KILL_COMBO = _combo_keys(GLOBAL_KILL_KEY)
# Plain shift is the left one. Letting go of one side leaves the other held.
_SAME_KEY = {"ctrl_l": "ctrl", "control": "ctrl", "shift_l": "shift", "alt_l": "alt"}


def _physical_key(key: str) -> str:
    key = key.strip().lower().strip("<>")
    return _SAME_KEY.get(key, key)


class KillKeyError(MacroError):
    """A macro tried to bind or synthesize the emergency kill combo."""


def _reject(name: str, how: str) -> None:
    raise KillKeyError(
        f"Macro {name!r} {how} the emergency kill combo ({GLOBAL_KILL_KEY}). "
        f"That combo is reserved so it always works. To stop macros from "
        f"within a macro, use the 'stop:self' / 'stop:all' actions "
        f"(.stop_self() / .kill_all() in Python) instead."
    )


def ensure_kill_key_unreachable(
    actions: list[Action],
    *,
    hotkey: str | None = None,
    exit_key: str | None = None,
    name: str = "macro",
    repeat_times: int = 1,
) -> None:
    """Raise KillKeyError if a macro could bind or type GLOBAL_KILL_KEY.

    Checks two attack surfaces:
    1. Key bindings (hotkey / exit_key) that cover the whole kill combo.
    2. The action sequence: walks Press/Release/Tap tracking which keys are
       held, and rejects the moment all kill-combo keys would be down at once.
       Every side of an if is walked, whichever might run, and a
       repeating macro is walked again with whatever it may still be holding.
    """
    for label, binding in (("hotkey", hotkey), ("exit_key", exit_key)):
        if binding and _combo_keys(binding) >= _KILL_COMBO:
            _reject(name, f"binds its {label} to")

    states: set[frozenset[str]] = {frozenset()}
    passes = 0
    while repeat_times == LOOP_FOREVER or passes < repeat_times:
        before = states
        states = before.union(*_walk(actions, before, name))
        if states == before:
            break  # another pass can't hold anything new
        passes += 1


_States = set[frozenset[str]]  # every set of combo keys that could be held at some point


def _walk(actions: Iterable[Action], states: _States, name: str) -> tuple[_States, _States]:
    """Follow every path through `actions`, returning the possible held-key sets at the
    end, and those of the paths that left early through next:round.

    Only the combo's own keys are tracked, so branching can't blow up: there are
    at most 256 distinct states (left and right keys count separately) however many
    ifs exist. A path ends at stop:self or stop:all.
    """
    skipped: _States = set()
    for action in actions:
        if isinstance(action, (IfColorAction, IfAction)):
            if isinstance(action, IfColorAction):
                sides = [action.then_actions or (), action.otherwise_actions or ()]
            else:
                sides = [branch.actions for branch in action.branches]
                if action.branches[-1].condition is not None:
                    sides.append(())  # none of them may be true
            ends = [_walk(side, states, name) for side in sides]
            states = set().union(*(end for end, _ in ends))
            skipped = skipped.union(*(left for _, left in ends))
        elif isinstance(action, RepeatAction):
            states = _walk_rounds(action, states, name)
        elif isinstance(action, (PressAction, TapAction)):
            if _normalize_key(action.key) not in _KILL_COMBO:
                continue
            pressed = {held | {_physical_key(action.key)} for held in states}
            if any({_normalize_key(key) for key in held} >= _KILL_COMBO for held in pressed):
                _reject(name, "presses every key of")
            if isinstance(action, PressAction):
                states = pressed
        elif isinstance(action, ReleaseAction):
            states = {held - {_physical_key(action.key)} for held in states}
        elif isinstance(action, NextRoundAction):
            return set(), skipped | states
        elif isinstance(action, (SelfStopAction, KillAllAction)):
            return set(), skipped
    return states, skipped


def _walk_rounds(action: RepeatAction, states: _States, name: str) -> _States:
    """The possible held-key sets after every round of a repeat."""
    seen = [states]
    for done in range(1, action.times + 1):
        ends, skipped = _walk(action.actions, seen[-1], name)
        states = ends | skipped
        if states in seen:  # from here on it goes round in circles, so no need to go on
            first = seen.index(states)
            return seen[first + (action.times - done) % (done - first)]
        seen.append(states)
    return states
