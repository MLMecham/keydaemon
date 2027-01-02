from __future__ import annotations

import re
import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib  # type: ignore[no-redef]

from keydaemon._paths import macro_path, macros_dir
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
    TapAction,
    TypeAction,
    WaitAction,
    WaitForColorAction,
)
from keydaemon._settings import check_settings
from keydaemon.errors import MacroError, MissingMacroError, did_you_mean
from keydaemon.guard import ensure_kill_key_unreachable


# ---------------------------------------------------------------------------
# Action string parser dispatch table — add new types here, nowhere else
# ---------------------------------------------------------------------------

_NUMBER = r"\s*((?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?|inf)\s*"
_WHOLE = r"\s*([-+]?\d+)\s*"
_KEY = r"(:|[^:]+)"  # tap:: taps the colon key

# What comes after the verb of each simple step, and an example for when it doesn't match.
_STEP_FORMS = {
    "tap": (rf"{_KEY}(?::{_NUMBER})?", "tap:space, or tap:w:2 to hold it for 2 seconds"),
    "press": (_KEY, "press:shift"),
    "release": (_KEY, "release:shift"),
    "type": (r"(.*)", "type:hello"),
    "wait": (_NUMBER, "wait:0.5, in seconds"),
    "click": (r"(?:\s*([^\s:]+)\s*(?::\s*(\d+)\s*)?)?", "click:left, or click:left:2"),
    "move_to": (rf"{_WHOLE},{_WHOLE}(?::\s*(smooth)\s*)?", "move_to:500,300 or move_to:500,300:smooth"),
    "move_by": (rf"{_WHOLE},{_WHOLE}(?::\s*(smooth)\s*)?", "move_by:-50,0 or move_by:-50,0:smooth"),
    "scroll": (rf"{_WHOLE}(?::\s*(horizontal)\s*)?", "scroll:-3 or scroll:3:horizontal"),
    "stop": (r"\s*(self|all)\s*", "stop:self or stop:all"),
    "do": (r"([^:]*[^:\s][^:]*)", "do:heal, with the name of a macro"),
}
_COLOR_STEPS = ("wait_for_color", "if_color")


def _parse_action(raw: str, source_path: Path, seen: set[str]) -> list[Action]:
    """Parse one action string into one or more Action objects.

    Raises ValueError saying what is wrong with it; _parse_sequence adds where it is.
    """
    verb = raw.partition(":")[0].strip().lower()
    if verb in _COLOR_STEPS:
        parts = raw.split(":", 3)
        if verb == "wait_for_color":
            return [_parse_wait_for_color(raw, parts)]
        return [_resolve_branches(_parse_if_color(raw, parts), source_path, seen)]
    args = _step_args(raw)

    if verb in ("tap", "press", "release"):
        key = args[0] if len(args[0]) == 1 else args[0].strip()  # one space is the space bar
        if verb == "tap":
            return [TapAction(key=key, duration=float(args[1]) if args[1] else None)]
        return [PressAction(key=key) if verb == "press" else ReleaseAction(key=key)]
    if verb == "type":
        return [TypeAction(text=args[0])]
    if verb == "wait":
        return [WaitAction(seconds=float(args[0]))]
    if verb == "click":
        return [ClickAction(button=args[0] or "left", count=int(args[1] or 1))]
    if verb == "move_to":
        return [MoveToAction(x=int(args[0]), y=int(args[1]), smooth=bool(args[2]))]
    if verb == "move_by":
        return [MoveByAction(dx=int(args[0]), dy=int(args[1]), smooth=bool(args[2]))]
    if verb == "scroll":
        return [ScrollAction(amount=int(args[0]), horizontal=bool(args[1]))]
    if verb == "stop":
        return [SelfStopAction() if args[0] == "self" else KillAllAction()]
    return _load_do(args[0].strip(), source_path, seen)


def _step_args(raw: str) -> tuple[str | None, ...]:
    """The values after the verb of a simple step, or ValueError if it is written wrong."""
    verb, colon, rest = raw.partition(":")
    verb = verb.strip().lower()
    if verb not in _STEP_FORMS:
        hint = did_you_mean(verb, [*_STEP_FORMS, *_COLOR_STEPS])
        raise ValueError(f'there is no step called "{verb}".{hint}')
    form, example = _STEP_FORMS[verb]
    found = re.fullmatch(form, rest, re.DOTALL)
    if found is None or not (colon or verb == "click"):
        raise ValueError(f"write it like {example}")
    return found.groups()


def _number(text: str) -> float:
    found = re.fullmatch(_NUMBER, text)
    if found is None:
        if re.fullmatch(_NUMBER, text.strip().removeprefix("-")):
            raise ValueError(f"{text.strip()} is below 0")
        raise ValueError(f'"{text.strip()}" is not a number')
    return float(found[1])


def _parse_area(raw: str, parts: list[str]) -> tuple[int, int, tuple[int, int] | None]:
    """Parse 'x,y' (one pixel) or 'x,y,300x50' (an area and its size)."""
    found = re.fullmatch(
        r"\s*(-?\d+)\s*,\s*(-?\d+)\s*(?:,\s*(\d+)\s*[xX]\s*(\d+)\s*)?", parts[1]
    ) if len(parts) > 2 else None
    if not found:
        raise ValueError(
            f"write the place and color like {parts[0]}:120,980:#C0392B for a pixel, "
            f"or {parts[0]}:100,900,300x50:#C0392B for an area"
        )
    x, y, width, height = found.groups()
    return int(x), int(y), (int(width), int(height)) if width else None


# Where an if_color's other branch starts. A step can't have this in it.
BRANCH_START = r":(?=\s*(?:then|else)\s*=)"

# What a color step can say after its color, and how each one is read.
_COLOR_OPTIONS = {
    "min": lambda text: _number(text.strip().removesuffix("%")),
    "tolerance": lambda text: _number(text),
    "method": lambda text: text.strip().lower(),
}


def _read_option(
    part: str, known: dict[str, Callable[[str], Any]], options: dict[str, Any], examples: str
) -> None:
    """Add one name=value part to `options`, or raise ValueError."""
    name, _, value = part.partition("=")
    name = name.strip()
    if name not in known:
        raise ValueError(
            f'"{part.strip()}" isn\'t an option it knows.{did_you_mean(name, known)} '
            f"It can have {examples}"
        )
    if name in options:
        raise ValueError(f"{name}= is in there twice")
    if not value.strip():
        raise ValueError(f"{name}= needs a value")
    options[name] = known[name](value)


def _parse_wait_for_color(raw: str, parts: list[str]) -> WaitForColorAction:
    """Parse 'wait_for_color:area:#hex', then any options and a timeout."""
    x, y, size = _parse_area(raw, parts)
    known = {**_COLOR_OPTIONS, "timeout": _number, "every": _number}
    options: dict[str, Any] = {}
    for part in parts[3].split(":") if len(parts) > 3 else []:
        if re.fullmatch(_NUMBER, part):
            part = f"timeout={part}"  # a plain number is the timeout
        _read_option(
            part, known, options,
            "a timeout such as 30, every=0.2, min=30%, tolerance=4 and method=hue",
        )
    return WaitForColorAction(
        x=x, y=y, hex_color=parts[2], size=size, timeout=options.get("timeout"),
        min_percent=options.get("min"), every=options.get("every", COLOR_POLL_INTERVAL),
        tolerance=options.get("tolerance"), method=options.get("method", COLOR_METHOD),
    )


def _parse_if_color(raw: str, parts: list[str]) -> IfColorAction:
    """Parse 'if_color:area:#hex:min=30%:then=branch:else=branch'.

    Every option and either branch can be left out. A branch is a macro's name or one step,
    which can have options of its own, so the if_color's options have to come first.
    """
    x, y, size = _parse_area(raw, parts)

    def branch(text: str) -> str:
        return text.lstrip() if ":" in text else text.strip()

    known = {**_COLOR_OPTIONS, "then": branch, "else": branch}
    options: dict[str, Any] = {}
    # A step has ":" in it too, so from the first branch on, only split at the other one.
    rest = parts[3] if len(parts) > 3 else ""
    first = re.search(r"(?:^|:)(?=\s*(?:then|else)\s*=)", rest)
    before, branches = (rest[:first.start()], rest[first.end():]) if first else (rest, "")
    found = [*(before.split(":") if before else []),
             *(re.split(BRANCH_START, branches) if branches else [])]
    for part in found:
        _read_option(
            part, known, options,
            "then= and else=, each with a macro name or one step like tap:h, and min=30%, "
            "tolerance=4 and method=hue",
        )
    return IfColorAction(
        x=x, y=y, hex_color=parts[2], size=size, min_percent=options.get("min"),
        then=options.get("then"), otherwise=options.get("else"),
        tolerance=options.get("tolerance"), method=options.get("method", COLOR_METHOD),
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
                "an if_color can't go straight inside another. Save the inner one as its own "
                "macro and use that macro's name"
            )
        try:
            return tuple(_parse_action(branch, source_path, seen))
        except MacroError:
            raise  # from a macro it runs
        except ValueError as e:
            if re.search(r":\s*\w+\s*=", branch):
                raise ValueError(f"{e}. Options such as min= go before then= and else=") from None
            raise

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
        raise ValueError(f'Circular macros: "{name}" would end up running itself')
    seen = seen | {key}
    data = _read_toml(path)
    # Profiles declare their type in [trigger] or [meta] (see is_profile).
    trigger_type = (
        data.get("trigger", {}).get("type")
        or data.get("meta", {}).get("type")
        or "manual"
    )
    if trigger_type == "profile":
        raise ValueError(f'"{name}" is a profile, and a step can only run a macro')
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
    for number, raw in enumerate(raw_list, start=1):
        where = f"{source_path.name}, step {number}"
        if not isinstance(raw, str):
            raise MacroError(f'{where}: a step is text in quotes, like "tap:space"')
        try:
            actions.extend(_parse_action(raw, source_path, seen))
        except MissingMacroError as e:
            raise MissingMacroError(f'{where} ("{raw}"): {e}') from None
        except MacroError:
            raise  # a step inside a macro this one runs, which already says where
        except ValueError as e:
            raise MacroError(f'{where} ("{raw}"): {e}') from None
    return actions


def _read_toml(path: Path, check: bool = True) -> dict[str, Any]:
    """Read a macro file, or raise MacroError if it has a mistake in it.

    With check=False, only a file that isn't TOML at all counts. Finding out what a
    file is shouldn't fail because of a setting that doesn't matter yet.
    """
    if not path.exists():
        raise MissingMacroError(f'there is no macro called "{path.stem}" in {path.parent}')
    try:
        text = path.read_bytes().decode("utf-8-sig")  # Notepad can add a mark at the start
    except UnicodeDecodeError:
        raise MacroError(f"{path.name} isn't saved as UTF-8 text") from None
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise MacroError(f"{path.name} isn't valid TOML: {e}") from None
    if not check:
        return data
    try:
        check_settings(data)
    except ValueError as e:
        raise MacroError(f"{path.name}: {e}") from None
    return data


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

    trigger_type = trigger.get("type") or meta.get("type") or "manual"
    exit_key = meta.get("exit_key")
    if trigger_type == "expand" and trigger.get("hotkey"):
        raise MacroError(f"{path.name}: a text trigger can't have a hotkey as well")
    if trigger_type != "expand" and trigger.get("pattern"):
        raise MacroError(f'{path.name}: [trigger] pattern needs type = "expand"')

    if trigger_type == "expand":
        expand_actions = _parse_sequence(actions_data.get("sequence", []), path, seen)
        # It can be typed again while still holding keys from last time.
        ensure_kill_key_unreachable(
            expand_actions, exit_key=exit_key, name=name, repeat_times=LOOP_FOREVER
        )
        pattern = trigger.get("pattern")
        replace = behavior.get("replace")
        expansions = dict(data.get("expansions", {}))
        if not pattern and not expansions:
            raise MacroError(
                f"{path.name}: a text trigger needs a pattern under [trigger], or a line "
                f"under [expansions]"
            )
        if pattern and not replace and not expand_actions:
            raise MacroError(
                f'{path.name}: typing "{pattern}" has nothing to do. Add steps under '
                f"[actions], or text to type instead with replace under [behavior]"
            )

        # No pattern may appear inside any replacement — typing that
        # replacement would re-trigger an expansion forever.
        all_patterns = list(expansions) + ([pattern] if pattern else [])
        all_replacements = list(expansions.values()) + ([replace] if replace else [])
        for pat in all_patterns:
            for rep in all_replacements:
                if pat in rep:
                    raise MacroError(
                        f'{path.name}: the replacement "{rep}" contains the pattern '
                        f'"{pat}", so typing it would re-trigger it forever'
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
        repeat_times=repeat_times,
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
        raise MacroError(f"{path.name} is a macro, not a profile")
    return data.get("macros", {}).get("run", [])


def is_enabled(name: str) -> bool:
    """False if `keydaemon disable` switched this macro or profile off."""
    path = macro_path(name)
    if not path.exists():
        return True  # loading it reports the missing file
    meta = _read_toml(path, check=False).get("meta")
    return not (isinstance(meta, dict) and meta.get("enabled") is False)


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
    data = _read_toml(path, check=False)
    sections = (data.get("meta"), data.get("trigger"))
    types = [s["type"] for s in sections if isinstance(s, dict) and s.get("type")]
    return types[:1] == ["profile"]


def check_file(name: str) -> None:
    """Raise MacroError if a macro or profile's settings have a mistake in them."""
    _read_toml(macro_path(name))


def check_saved(text: str, filename: str) -> None:
    """Raise MacroError if `text` couldn't be loaded back as a macro file.

    Macros it refers to may not exist yet, so those aren't looked up.
    """
    data = tomllib.loads(text)
    try:
        check_settings(data)
        for raw in data.get("actions", {}).get("sequence", []):
            if raw.partition(":")[0] not in _COLOR_STEPS:
                _step_args(raw)
    except ValueError as e:
        raise MacroError(f"{filename} can't be saved: {e}") from None
