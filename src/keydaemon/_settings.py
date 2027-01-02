"""Checks the settings in a macro file, so a typo is reported instead of ignored.

A misspelled exit_key would otherwise leave a macro with no way to stop it. Names that
don't look like a typo, such as author, only get a warning.
"""
from __future__ import annotations

import warnings
from collections.abc import Callable
from typing import Any

from keydaemon._keys import check_hotkey
from keydaemon.errors import did_you_mean


def _anything(value: Any) -> None:
    pass


def _text(value: Any) -> None:
    if not isinstance(value, str):
        raise ValueError('needs text in quotes, like "this"')


def _yes_no(value: Any) -> None:
    if not isinstance(value, bool):
        raise ValueError("needs to be true or false, without quotes")


def _seconds(value: Any) -> None:
    number = isinstance(value, (int, float)) and not isinstance(value, bool)
    if not number or not 0 <= value < float("inf"):
        raise ValueError("needs a number of seconds, like 0.5, without quotes")


def _times(value: Any) -> None:
    if not isinstance(value, int) or isinstance(value, bool) or (value < 1 and value != -1):
        raise ValueError("needs a whole number of times, or -1 for forever")


def _binding(value: Any) -> None:
    _text(value)
    if value:
        check_hotkey(value)


def _list(value: Any) -> None:
    if not isinstance(value, list):
        raise ValueError("needs a list in square brackets, like [ ]")


def _names(value: Any) -> None:
    _list(value)
    if not all(isinstance(name, str) for name in value):
        raise ValueError('needs macro names in quotes, like ["fight", "heal"]')


def _one_of(*choices: str) -> Callable[[Any], None]:
    def check(value: Any) -> None:
        if value not in choices:
            close = did_you_mean(value, choices) if isinstance(value, str) else ""
            raise ValueError(f"needs to be one of: {', '.join(choices)}.{close}")
    return check


_TYPES = _one_of("loop", "manual", "expand", "profile")

# Every section and setting a macro file can have. None: any names are allowed.
_SETTINGS: dict[str, dict[str, Callable[[Any], None]] | None] = {
    "meta": {
        "name": _text, "description": _text, "type": _TYPES, "exit_key": _binding,
        "enabled": _yes_no, "tags": _anything, "start_on_boot": _yes_no,
    },
    "trigger": {
        "type": _TYPES, "hotkey": _binding, "mode": _one_of("toggle", "once"), "pattern": _text,
    },
    "behavior": {"every": _seconds, "jitter": _seconds, "repeat": _times, "replace": _text},
    "checks": None,
    "actions": {"sequence": _list},
    "expansions": None,
    "macros": {"run": _names},
}


def check_settings(data: dict[str, Any]) -> None:
    """Raise ValueError for the first setting that is misspelled, misplaced or has a bad value."""
    for section, settings in data.items():
        if section not in _SETTINGS:
            homes = [name for name, known in _SETTINGS.items() if known and section in known]
            if homes and not isinstance(settings, dict):
                raise ValueError(f'"{section}" has to go under [{homes[0]}]')
            what = f"section [{section}]" if isinstance(settings, dict) else f'setting "{section}"'
            _unknown(f"there is no {what}", did_you_mean(section, _SETTINGS))
            continue
        if not isinstance(settings, dict):
            raise ValueError(f"{section} needs to be a section, written [{section}]")
        known = _SETTINGS[section]
        for name, value in settings.items():
            if known is None:
                check = _text
            elif name in known:
                check = known[name]
            else:
                homes = [s for s, names in _SETTINGS.items() if names and name in names]
                hint = f" It goes under [{homes[0]}]" if homes else did_you_mean(name, known)
                _unknown(f'[{section}] has no setting called "{name}"', hint)
                continue
            try:
                check(value)
            except ValueError as e:
                raise ValueError(f"[{section}] {name}: {e}") from None


def _unknown(problem: str, hint: str) -> None:
    """A likely mistake is an error. Anything else may be a note, which does no harm."""
    if hint:
        raise ValueError(f"{problem}.{hint}")
    warnings.warn(f"{problem}, so it does nothing.", stacklevel=2)
