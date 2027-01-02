"""The key and mouse button names a macro can use, checked before it runs.

Written out here instead of read from pynput, whose list depends on the system and
can't be loaded at all without a display.
"""
from __future__ import annotations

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
    # Linux names any extra buttons button8, button9 and so on.
    if name in BUTTON_NAMES or (name.startswith("button") and name[6:].isdigit()):
        return
    raise ValueError(
        f'there is no mouse button called "{name}". Use left, right or middle'
    )


def check_hotkey(binding: str) -> None:
    """Raise ValueError unless `binding` is a key, or a combo such as <ctrl>+x."""
    if len(binding) == 1 or binding.lower() in KEY_NAMES:
        return
    for part in binding.split("+"):
        name = part[1:-1] if len(part) > 2 and part[0] == "<" and part[-1] == ">" else None
        if name is None and len(part) != 1:
            if part.lower() in KEY_NAMES:
                fixed = "+".join(f"<{p}>" if p in KEY_NAMES else p for p in binding.split("+"))
                raise ValueError(f'write key combos with < >, like "{fixed}"')
            check_key(part)
        if name is not None and not name.isdigit():  # <65> is a key code
            check_key(name.lower())
