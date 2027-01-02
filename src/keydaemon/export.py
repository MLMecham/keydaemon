"""Serialize a MacroBuilder to macro TOML — the reverse of loader._parse_action.

Built-in presets are Python (MacroBuilder code), but the CLI runs only TOML
files from the macros directory. Rather than teaching the CLI a second dispatch
path, a preset is *installed*: its builder is serialized to a normal TOML file
the user can read, edit, and re-run like any hand-written macro. Regenerating
the file (keydaemon new <name> --from <preset> --force) resets it to defaults.

Python can express things TOML can't (computed values, per-action jitter
overrides). If a preset ever uses one of those, this
module raises rather than silently dropping the detail — such a preset must
stay Python-only.
"""
from __future__ import annotations

import re
from pathlib import Path

from keydaemon._paths import macro_path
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
from keydaemon.builder import MacroBuilder
from keydaemon.checks import Check
from keydaemon.loader import BRANCH_START


def _toml_str(value: str, context: str) -> str:
    if "\n" in value:
        raise ValueError(f"{context} contains a newline — not expressible in a macro TOML string")
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    escaped = re.sub(r"[\x00-\x1f\x7f]", lambda found: f"\\u{ord(found[0]):04X}", escaped)
    return f'"{escaped}"'


def _color_check_str(a: Check | WaitForColorAction | IfColorAction) -> str:
    """The part that says where to look, which color, and how much of it."""
    size = "" if a.size is None else f",{a.size[0]}x{a.size[1]}"
    options = "" if a.min_percent is None else f":min={a.min_percent}%"
    if a.tolerance is not None:
        options += f":tolerance={abs(a.tolerance)}"  # abs: -0.0 would be read as negative
    if a.method != COLOR_METHOD:
        options += f":method={a.method}"
    return f"{a.x},{a.y}{size}:{a.hex_color}{options}"


def _action_str(a: Action) -> str:
    """One Action back to the loader's string form (see loader._parse_action)."""
    if isinstance(a, TapAction):
        return f"tap:{a.key}" if a.duration is None else f"tap:{a.key}:{a.duration}"
    if isinstance(a, PressAction):
        return f"press:{a.key}"
    if isinstance(a, ReleaseAction):
        return f"release:{a.key}"
    if isinstance(a, TypeAction):
        return f"type:{a.text}"
    if isinstance(a, WaitAction):
        return f"wait:{a.seconds}"
    if isinstance(a, ClickAction):
        return f"click:{a.button}" if a.count == 1 else f"click:{a.button}:{a.count}"
    if isinstance(a, (MoveToAction, MoveByAction)):
        if not a.jitter:
            raise ValueError(
                "move with jitter=False can't be expressed in TOML — the loader "
                "has no syntax for it"
            )
        if isinstance(a, MoveToAction):
            base = f"move_to:{a.x},{a.y}"
        else:
            base = f"move_by:{a.dx},{a.dy}"
        return base + (":smooth" if a.smooth else "")
    if isinstance(a, ScrollAction):
        return f"scroll:{a.amount}" + (":horizontal" if a.horizontal else "")
    if isinstance(a, WaitForColorAction):
        s = f"wait_for_color:{_color_check_str(a)}"
        if a.every != COLOR_POLL_INTERVAL:
            s += f":every={a.every}"
        return s if a.timeout is None else f"{s}:{a.timeout}"
    if isinstance(a, IfColorAction):
        for branch in (a.then, a.otherwise):
            if branch and re.search(BRANCH_START, branch):
                raise ValueError(
                    f'the branch "{branch}" would be read as two branches. Save it as its own '
                    f"macro and use that macro's name"
                )
        s = f"if_color:{_color_check_str(a)}"
        if a.then:
            s += f":then={a.then}"
        return f"{s}:else={a.otherwise}" if a.otherwise else s
    if isinstance(a, SelfStopAction):
        return "stop:self"
    if isinstance(a, NextRoundAction):
        return "next:round"
    if isinstance(a, KillAllAction):
        return "stop:all"
    if isinstance(a, DoAction):
        # Saved as the reference, not a flattened copy — the loader inlines
        # the target's current actions at load time.
        return f"do:{a.name}"
    raise ValueError(f"Action {type(a).__name__} can't be expressed in TOML")


def _step_toml(step: object, indent: str) -> str:
    """One step as TOML. Steps in { } hold text, numbers, and lists of more steps."""
    if isinstance(step, TableStep):
        step = step.table
    if not isinstance(step, dict):
        return _toml_str(step if isinstance(step, str) else _action_str(step), "action")
    return "{ " + ", ".join(
        f"{key} = {_value_toml(value, indent)}" for key, value in step.items()
    ) + " }"


def _value_toml(value: object, indent: str) -> str:
    if isinstance(value, str):
        return _toml_str(value, "action")
    if not isinstance(value, list):
        return str(value).lower()  # a number, or true or false
    inner = indent + "    "
    steps = [_step_toml(step, inner) for step in value]
    one_line = "[" + ", ".join(steps) + "]"
    if len(one_line) <= 70 and "\n" not in one_line:
        return one_line
    # A list can go over several lines even inside { }, where nothing else can.
    return "\n".join(["[", *(f"{inner}{step}," for step in steps), f"{indent}]"])


def builder_to_toml(b: MacroBuilder, name: str, description: str = "") -> str:
    """Render a MacroBuilder as macro TOML that load_macro() reads back identically."""
    lines = ["[meta]", f"name = {_toml_str(name, 'name')}"]
    if description:
        lines.append(f"description = {_toml_str(description, 'description')}")
    if b._exit_key:
        lines.append(f'exit_key = "{b._exit_key}"')

    expansions: dict[str, str] = getattr(b, "_expansions", {}) or {}
    action_pattern = getattr(b, "_expand_pattern", None)
    is_expand = bool(expansions) or action_pattern is not None

    lines += ["", "[trigger]"]
    if is_expand:
        lines.append('type = "expand"')
        if action_pattern is not None:
            lines.append(f"pattern = {_toml_str(action_pattern, 'pattern')}")
        if expansions:
            lines += ["", "[expansions]"]
            for pattern, replacement in expansions.items():
                lines.append(
                    f"{_toml_str(pattern, 'pattern')} = {_toml_str(replacement, 'replacement')}"
                )
    elif b._hotkey:
        lines += ['type = "manual"', f'hotkey = "{b._hotkey}"', f'mode = "{b._hotkey_mode}"']
    else:
        lines.append('type = "loop"')

    if not is_expand:
        lines += ["", "[behavior]"]
        if b._interval is not None:
            lines.append(f"every = {b._interval}")
        if b._jitter:
            lines.append(f"jitter = {b._jitter}")
        lines.append(f"repeat = {-1 if b._repeat_times == LOOP_FOREVER else b._repeat_times}")

    if b._checks:
        lines += ["", "[checks]"]
        lines += [
            f"{name} = {_toml_str(_color_check_str(check), 'check')}"
            for name, check in b._checks.items()
        ]

    if not is_expand or action_pattern is not None:
        lines += ["", "[actions]", "sequence = ["]
        for a in b._actions:
            lines.append(f"    {_step_toml(a, '    ')},")
        lines += ["]", ""]
    else:
        lines.append("")
    return "\n".join(lines)


def install_preset(preset_name: str, as_name: str | None = None, force: bool = False) -> Path:
    """Materialize a built-in preset as a TOML file in the macros directory.

    as_name lets a preset be forked under a different macro name. Refuses to
    overwrite an existing file unless force=True (regeneration).
    """
    import importlib

    import keydaemon
    from keydaemon.presets import available

    names = available()
    if preset_name not in names:
        raise ValueError(
            f"No built-in preset named {preset_name!r}. Available: {', '.join(names)}"
        )
    as_name = as_name or preset_name
    path = macro_path(as_name)
    if path.exists() and not force:
        raise FileExistsError(f"{path} already exists (use --force to overwrite)")

    builder = keydaemon.preset(preset_name)
    mod = importlib.import_module(f"keydaemon.presets.{preset_name}")
    doc = mod.__doc__ or ""
    description = next((ln.strip() for ln in doc.splitlines() if ln.strip()), "")
    path.write_text(builder_to_toml(builder, name=as_name, description=description), encoding="utf-8")
    return path
