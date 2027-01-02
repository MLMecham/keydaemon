from __future__ import annotations

import re
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib  # type: ignore[no-redef]

from keydaemon._paths import macro_path, macros_dir
from keydaemon._types import COLOR_POLL_INTERVAL, LOOP_FOREVER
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
    TapAction,
    TypeAction,
    WaitAction,
    WaitForColorAction,
)
from keydaemon.guard import ensure_kill_key_unreachable


# ---------------------------------------------------------------------------
# Action string parser dispatch table — add new types here, nowhere else
# ---------------------------------------------------------------------------

def _parse_action(raw: str, source_path: Path, seen: set[str]) -> list[Action]:
    """Parse one action string into one or more Action objects."""
    parts = raw.split(":", 3)
    verb = parts[0].lower()

    if verb == "tap":
        key = parts[1]
        duration = float(parts[2]) if len(parts) > 2 else None
        return [TapAction(key=key, duration=duration)]

    if verb == "press":
        return [PressAction(key=parts[1])]

    if verb == "release":
        return [ReleaseAction(key=parts[1])]

    if verb == "type":
        return [TypeAction(text=":".join(parts[1:]))]

    if verb == "wait":
        return [WaitAction(seconds=float(parts[1]))]

    if verb == "click":
        button = parts[1] if len(parts) > 1 else "left"
        count = int(parts[2]) if len(parts) > 2 else 1
        return [ClickAction(button=button, count=count)]

    if verb == "move_to":
        coords = parts[1].split(",")
        x, y = int(coords[0]), int(coords[1])
        smooth = len(parts) > 2 and parts[2] == "smooth"
        return [MoveToAction(x=x, y=y, smooth=smooth)]

    if verb == "move_by":
        coords = parts[1].split(",")
        dx, dy = int(coords[0]), int(coords[1])
        smooth = len(parts) > 2 and parts[2] == "smooth"
        return [MoveByAction(dx=dx, dy=dy, smooth=smooth)]

    if verb == "scroll":
        amount = int(parts[1])
        horizontal = len(parts) > 2 and parts[2] == "horizontal"
        return [ScrollAction(amount=amount, horizontal=horizontal)]

    if verb == "wait_for_color":
        return [_parse_wait_for_color(raw, parts)]

    if verb == "if_color":
        return [_resolve_branches(_parse_if_color(raw, parts), source_path, seen)]

    if verb == "stop":
        if parts[1] == "self":
            return [SelfStopAction()]
        if parts[1] == "all":
            return [KillAllAction()]
        raise ValueError(f"Unknown stop target: {parts[1]!r} (use 'self' or 'all')")

    if verb == "do":
        return _load_do(parts[1], source_path, seen)

    raise ValueError(f"Unknown action verb: {verb!r} in {raw!r}")


def _parse_area(raw: str, parts: list[str]) -> tuple[int, int, tuple[int, int] | None]:
    """Parse 'x,y' (one pixel) or 'x,y,300x50' (an area and its size)."""
    found = re.fullmatch(
        r"\s*(-?\d+)\s*,\s*(-?\d+)\s*(?:,\s*(\d+)\s*[xX]\s*(\d+)\s*)?", parts[1]
    ) if len(parts) > 2 else None
    if not found:
        raise ValueError(
            f"Bad color check {raw!r} (expected a pixel like 120,980:#C0392B "
            f"or an area like 100,900,300x50:#C0392B)"
        )
    x, y, width, height = found.groups()
    return int(x), int(y), (int(width), int(height)) if width else None


def _parse_percent(text: str) -> float:
    return float(text.strip().removesuffix("%"))


def _parse_wait_for_color(raw: str, parts: list[str]) -> WaitForColorAction:
    """Parse 'wait_for_color:area:#hex', then any of min=30%, every=0.2 and a timeout."""
    x, y, size = _parse_area(raw, parts)
    options: dict[str, float] = {}
    for part in parts[3].split(":") if len(parts) > 3 else []:
        name, equals, value = part.partition("=")
        name = name.strip() if equals else "timeout"  # a plain number is the timeout
        try:
            if name not in ("timeout", "every", "min") or name in options:
                raise ValueError
            options[name] = _parse_percent(value) if name == "min" else float(value or part)
        except ValueError:
            raise ValueError(
                f"Bad wait_for_color option {part!r} in {raw!r} "
                f"(expected timeout=30, every=0.2 or min=30%, once each)"
            ) from None
    return WaitForColorAction(
        x=x, y=y, hex_color=parts[2], size=size, timeout=options.get("timeout"),
        min_percent=options.get("min"), every=options.get("every", COLOR_POLL_INTERVAL),
    )


def _parse_if_color(raw: str, parts: list[str]) -> IfColorAction:
    """Parse 'if_color:area:#hex:min=30%:then=branch:else=branch'.

    min and either branch can be left out. A branch is a macro's name or one step.
    """
    x, y, size = _parse_area(raw, parts)
    options: dict[str, str] = {}
    # A step has ":" in it too, so only split where the next option starts.
    rest = re.split(r":(?=\s*(?:then|else|min)\s*=)", parts[3]) if len(parts) > 3 else []
    for part in rest:
        name, _, value = part.partition("=")
        name = name.strip()
        if name not in ("then", "else", "min") or not value.strip() or name in options:
            raise ValueError(
                f"Bad if_color option {part!r} in {raw!r} (expected then=, else= or min=30%, "
                f"once each, where then and else are a macro name or one step like tap:h)"
            )
        options[name] = value.lstrip() if ":" in value else value.strip()
    return IfColorAction(
        x=x, y=y, hex_color=parts[2], size=size,
        min_percent=_parse_percent(options["min"]) if "min" in options else None,
        then=options.get("then"), otherwise=options.get("else"),
    )


def _resolve_branches(action: IfColorAction, source_path: Path, seen: set[str]) -> IfColorAction:
    """Load both branches' actions, with the same cycle and profile checks as do:."""
    def load(branch: str | None) -> tuple[Action, ...]:
        if not branch:
            return ()
        if ":" not in branch:
            return tuple(_load_do(branch, source_path, seen))
        if branch.lower().startswith("if_color:"):
            raise ValueError(
                f"An if_color can't go straight inside another: {branch!r}. "
                f"Save it as its own macro and use that macro's name"
            )
        return tuple(_parse_action(branch, source_path, seen))

    return replace(
        action,
        then_actions=load(action.then),
        otherwise_actions=load(action.otherwise),
    )


def _load_do(name: str, source_path: Path, seen: set[str]) -> list[Action]:
    """Resolve a 'do:name' reference — flattens inline at load time."""
    path = macro_path(name)
    key = str(path.resolve())
    if key in seen:
        raise ValueError(f"Circular do reference detected: {name!r}")
    seen = seen | {key}
    data = _read_toml(path)
    # Profiles declare their type in [trigger] or [meta] (see is_profile).
    trigger_type = (
        data.get("trigger", {}).get("type")
        or data.get("meta", {}).get("type")
        or "manual"
    )
    if trigger_type == "profile":
        raise ValueError(f"Cannot use 'do' with a profile macro: {name!r}")
    return _parse_sequence(data.get("actions", {}).get("sequence", []), path, seen)


def resolve_do_actions(actions: list[Action]) -> list[Action]:
    """Flatten DoAction refs (MacroBuilder.do) into the target macros' actions,
    and load the branches of IfColorActions (MacroBuilder.if_color).

    Python twin of the TOML ``do:`` verb, resolved with the same machinery.
    Called at .run() time so the target's *current* TOML is read — editing the
    target changes every macro that does it on their next run. Circular chains
    and profile targets are rejected exactly as in TOML loading.
    """
    resolved: list[Action] = []
    for action in actions:
        if isinstance(action, DoAction):
            resolved.extend(_load_do(action.name, macro_path(action.name), set()))
        elif isinstance(action, IfColorAction):
            path = macro_path(action.then or action.otherwise)
            resolved.append(_resolve_branches(action, path, set()))
        else:
            resolved.append(action)
    return resolved


def _parse_sequence(raw_list: list[str], source_path: Path, seen: set[str]) -> list[Action]:
    actions: list[Action] = []
    for raw in raw_list:
        actions.extend(_parse_action(raw, source_path, seen))
    return actions


def _read_toml(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"Macro file not found: {path}")
    with open(path, "rb") as f:
        return tomllib.load(f)


# ---------------------------------------------------------------------------
# Public load API
# ---------------------------------------------------------------------------

class LoadedMacro:
    """Result of loading a single macro TOML."""
    def __init__(
        self,
        name: str,
        trigger_type: str,
        actions: list[Action],
        interval: float | None,
        repeat_times: int,
        jitter: float,
        exit_key: str | None,
        expand_pattern: str | None,
        expand_replace: str | None,
        hotkey: str | None = None,
        hotkey_mode: str = "toggle",
        description: str = "",
        expansions: dict[str, str] | None = None,
    ) -> None:
        self.name = name
        self.trigger_type = trigger_type
        self.actions = actions
        self.interval = interval
        self.repeat_times = repeat_times
        self.jitter = jitter
        self.exit_key = exit_key
        self.expand_pattern = expand_pattern
        self.expand_replace = expand_replace
        self.hotkey = hotkey
        self.hotkey_mode = hotkey_mode
        self.description = description
        self.expansions = expansions or {}


def load_macro(name: str) -> LoadedMacro:
    path = macro_path(name)
    data = _read_toml(path)
    seen: set[str] = {str(path.resolve())}

    meta = data.get("meta", {})
    trigger = data.get("trigger", {})
    behavior = data.get("behavior", {})
    actions_data = data.get("actions", {})

    trigger_type = trigger.get("type", "manual")
    exit_key = meta.get("exit_key")

    if trigger_type == "expand":
        expand_actions = _parse_sequence(actions_data.get("sequence", []), path, seen)
        ensure_kill_key_unreachable(expand_actions, exit_key=exit_key, name=name)
        pattern = trigger.get("pattern")
        replace = behavior.get("replace")
        expansions = dict(data.get("expansions", {}))
        if not pattern and not expansions:
            raise ValueError(
                f"Macro {name!r}: an expand macro needs a pattern or an [expansions] entry"
            )

        # No pattern may appear inside any replacement — typing that
        # replacement would re-trigger an expansion forever.
        all_patterns = list(expansions) + ([pattern] if pattern else [])
        all_replacements = list(expansions.values()) + ([replace] if replace else [])
        for pat in all_patterns:
            for rep in all_replacements:
                if pat in rep:
                    raise ValueError(
                        f"Macro {name!r}: replacement text {rep!r} contains the "
                        f"trigger pattern {pat!r} — typing it would re-trigger "
                        f"an expansion forever"
                    )
        return LoadedMacro(
            name=name,
            trigger_type="expand",
            actions=expand_actions,
            interval=None,
            repeat_times=1,
            jitter=0.0,
            exit_key=exit_key,
            expand_pattern=pattern,
            expand_replace=replace,
            description=meta.get("description", ""),
            expansions=expansions,
        )

    repeat_raw = behavior.get("repeat", 1)
    repeat_times = LOOP_FOREVER if repeat_raw == -1 else int(repeat_raw)

    actions = _parse_sequence(actions_data.get("sequence", []), path, seen)
    ensure_kill_key_unreachable(
        actions,
        hotkey=trigger.get("hotkey"),
        exit_key=exit_key,
        name=name,
    )

    return LoadedMacro(
        name=name,
        trigger_type=trigger_type,
        actions=actions,
        interval=behavior.get("every"),
        repeat_times=repeat_times,
        jitter=float(behavior.get("jitter", 0.0)),
        exit_key=exit_key,
        expand_pattern=None,
        expand_replace=None,
        hotkey=trigger.get("hotkey"),
        hotkey_mode=trigger.get("mode", "toggle"),
        description=meta.get("description", ""),
    )


def load_profile(name: str) -> list[str]:
    """Load a profile TOML and return the list of macro names it references."""
    path = macro_path(name)
    data = _read_toml(path)
    trigger_type = data.get("meta", {}).get("type") or data.get("trigger", {}).get("type", "")
    if trigger_type != "profile":
        raise ValueError(f"{name!r} is not a profile (type = {trigger_type!r})")
    return data.get("macros", {}).get("run", [])


def is_enabled(name: str) -> bool:
    """False if `keydaemon disable` switched this macro or profile off."""
    path = macro_path(name)
    if not path.exists():
        return True  # loading it reports the missing file
    return _read_toml(path).get("meta", {}).get("enabled", True) is not False


def profile_exit_key(name: str) -> str | None:
    """The key that stops every macro in a profile, if it sets one."""
    exit_key = _read_toml(macro_path(name)).get("meta", {}).get("exit_key")
    ensure_kill_key_unreachable([], exit_key=exit_key, name=name)
    return exit_key


def list_macros() -> list[str]:
    """Return all macro names (without .toml) in the macros directory."""
    d = macros_dir()
    return [p.stem for p in sorted(d.glob("*.toml"))]


def is_profile(name: str) -> bool:
    path = macro_path(name)
    if not path.exists():
        return False
    data = _read_toml(path)
    t = data.get("meta", {}).get("type") or data.get("trigger", {}).get("type", "")
    return t == "profile"
