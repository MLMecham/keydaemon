"""The key and mouse button names a macro can use, checked before it runs.

Written out here instead of read from pynput, whose list depends on the system and
can't be loaded at all without a display.
"""
from __future__ import annotations

import re

from keydaemon.errors import did_you_mean

KEY_NAMES = frozenset(
    """
    alt alt_l alt_r alt_gr backspace caps_lock cmd cmd_l cmd_r ctrl ctrl_l ctrl_r delete down
    end enter esc home insert left menu num_lock page_down page_up pause print_screen right
    scroll_lock shift shift_l shift_r space tab up arrow_up arrow_down arrow_left arrow_right
    media_eject media_next media_play_pause media_previous media_stop media_volume_down
    media_volume_mute media_volume_up
    """.split()
) | {f"f{n}" for n in range(1, 25)}

BUTTON_NAMES = frozenset({"left", "right", "middle", "x1", "x2"})


def check_key(name: str, also: frozenset[str] | set[str] = frozenset()) -> None:
    """Raise ValueError unless `name` is one character, a named key, or in `also`."""
    if len(name) == 1 or name in KEY_NAMES or name in also:
        return
    if not name:
        raise ValueError("it needs a key, such as space or w")
    if "+" in name:
        raise ValueError(
            f'"{name}" is more than one key. Hold the first with press:, tap the other, '
            f"then let go with release:"
        )
    raise ValueError(
        f'there is no key called "{name}".{did_you_mean(name, KEY_NAMES | also)}'
    )


def check_button(name: str) -> None:
    """Raise ValueError unless `name` is a mouse button."""
    # Linux calls extra buttons button8 and so on, and counts scroll_up as one.
    if name in BUTTON_NAMES or re.fullmatch(r"button\d+|scroll_(up|down|left|right)", name):
        return
    raise ValueError(
        f'there is no mouse button called "{name}". Use left, right or middle'
    )


def check_hotkey(binding: str) -> None:
    """Raise ValueError unless `binding` is something pynput can listen for.

    That is one key (f6, p), a key code (65), or a combo with < > around every name
    longer than one character (<ctrl>+x).
    """
    if len(binding) == 1:
        return
    if "+" not in binding and "<" not in binding:
        _check_bindable(binding)
        return
    parts = _combo_parts(binding)
    for part in parts:
        if len(part) == 1:
            continue
        name = part[1:-1]
        if not (part.startswith("<") and part.endswith(">") and name):
            raise ValueError(
                f'write key combos with < > around the named keys, like "{_as_combo(binding)}"'
            )
        if len(name) == 1 and not name.isdigit():
            raise ValueError(f'"{name}" doesn\'t need < > around it')
        _check_bindable(name)
    if len({part.lower() for part in parts}) < len(parts):
        raise ValueError(f'"{binding}" has the same key in it twice')


def _check_bindable(name: str) -> None:
    if name.isdigit():  # a key code
        return
    if name.startswith("arrow_") and name in KEY_NAMES:  # only steps need the longer name
        raise ValueError(f'use "{name[6:]}" for that arrow key here')
    check_key(name.lower())


def _combo_parts(binding: str) -> list[str]:
    """Split at each +, except where the + is itself the key, as in <ctrl>++."""
    parts, start = [], 0
    for i, char in enumerate(binding):
        if char == "+" and i != start:
            parts.append(binding[start:i])
            start = i + 1
    return [*parts, binding[start:]]


def _as_combo(binding: str) -> str:
    """`binding` with brackets where they belong, or a stock example if it isn't clear."""
    names = [part.strip("<> ").lower() for part in _combo_parts(binding)]
    if not all(len(name) == 1 or name in KEY_NAMES for name in names):
        return "<ctrl>+x"
    return "+".join(name if len(name) == 1 else f"<{name}>" for name in names)


def hotkey_string(binding: str) -> str:
    """`binding` the way pynput wants it, where a lone f6 has to be <f6>."""
    alone = len(binding) > 1 and "+" not in binding and "<" not in binding
    return f"<{binding}>" if alone else binding
