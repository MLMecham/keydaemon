"""What goes wrong with a macro, in words meant for whoever wrote it."""
from __future__ import annotations

from collections.abc import Iterable


class MacroError(ValueError):
    """A mistake in a macro file. The message says where it is and how to fix it."""


class MissingMacroError(MacroError, FileNotFoundError):
    """A macro that was asked for by name doesn't exist."""


def did_you_mean(word: str, known: Iterable[str]) -> str:
    """' Did you mean "tap"?' if something similar exists, otherwise nothing."""
    from difflib import get_close_matches

    close = get_close_matches(word.strip().lower(), list(known), n=1)
    return f' Did you mean "{close[0]}"?' if close else ""
