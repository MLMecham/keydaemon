from __future__ import annotations

import re
import sys
import warnings
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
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
    Branch,
    ClickAction,
    DoAction,
    IfAction,
    IfColorAction,
    KillAllAction,
    MoveByAction,
    MoveToAction,
    PressAction,
    ReleaseAction,
    RepeatAction,
    ScrollAction,
    SelfStopAction,
    NextRoundAction,
    TableStep,
    TapAction,
    TypeAction,
    WaitAction,
    WaitForColorAction,
)
from keydaemon._settings import check_settings
from keydaemon.checks import Check, check_name, parse_condition
from keydaemon.errors import MacroError, MissingMacroError, did_you_mean
from keydaemon.guard import ensure_kill_key_unreachable


@dataclass(frozen=True)
class _Source:
    """Where some steps come from, and what they can use."""
    path: Path | None = None  # None: from Python
    seen: frozenset[str] = frozenset()  # the files being loaded, to notice a circle
    checks: dict[str, Check] = field(default_factory=dict)
    lookup: bool = True  # False: leave out the macros it runs, which may not exist yet
    used: set[str] = field(default_factory=set)  # the checks its steps asked about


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
    "next": (r"\s*(round)\s*", "next:round"),
    "do": (r"([^:]*[^:\s][^:]*)", "do:heal, with the name of a macro"),
}
_COLOR_STEPS = ("wait_for_color", "if_color")


def _parse_action(raw: str, source: _Source) -> list[Action]:
    """Parse one action string into one or more Action objects.

    Raises ValueError saying what is wrong with it; _parse_steps adds where it is.
    """
    verb = raw.partition(":")[0].strip().lower()
    if verb in _COLOR_STEPS:
        parts = raw.split(":", 3)
        if verb == "wait_for_color":
            return [_parse_wait_for_color(raw, parts)]
        return [_resolve_branches(_parse_if_color(raw, parts), source)]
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
    if verb == "next":
        return [NextRoundAction()]
    return _load_do(args[0].strip(), source)


def _step_args(raw: str) -> tuple[str | None, ...]:
    """The values after the verb of a simple step, or ValueError if it is written wrong."""
    verb, colon, rest = raw.partition(":")
    verb = verb.strip().lower()
    if verb not in _STEP_FORMS:
        hint = did_you_mean(verb, [*_STEP_FORMS, *_COLOR_STEPS])
        if not colon and raw.strip() and macro_path(raw.strip()).exists():
            hint = f" To run the macro with that name, write do:{raw.strip()}"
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


def _parse_area(
    raw: str, parts: list[str], start: str | None = None
) -> tuple[int, int, tuple[int, int] | None]:
    """Parse 'x,y' (one pixel) or 'x,y,300x50' (an area and its size).

    `start` is what an example in an error begins with.
    """
    start = f"{parts[0]}:" if start is None else start
    found = re.fullmatch(
        r"\s*(-?\d+)\s*,\s*(-?\d+)\s*(?:,\s*(\d+)\s*[xX]\s*(\d+)\s*)?", parts[1]
    ) if len(parts) > 2 else None
    if not found:
        raise ValueError(
            f"write the place and color like {start}120,980:#C0392B for a pixel, "
            f"or {start}100,900,300x50:#C0392B for an area"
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


def _parse_check(raw: str) -> Check:
    """Parse 'area:#hex', then any options."""
    parts = ["", *raw.split(":", 2)]
    x, y, size = _parse_area(raw, parts, start="")
    options: dict[str, Any] = {}
    for part in parts[3].split(":") if len(parts) > 3 else []:
        _read_option(part, _COLOR_OPTIONS, options, "min=30%, tolerance=4 and method=hue")
    return Check(
        x=x, y=y, hex_color=parts[2].strip(), size=size, min_percent=options.get("min"),
        tolerance=options.get("tolerance"), method=options.get("method", COLOR_METHOD),
    )


def _read_checks(data: dict[str, Any], where: str) -> dict[str, Check]:
    """A macro file's [checks], by name. `where` goes at the start of an error."""
    checks = {}
    for name, raw in data.get("checks", {}).items():
        try:
            check_name(name)
            checks[name] = _parse_check(raw)
        except ValueError as e:
            raise MacroError(f"{where}[checks] {name}: {e}") from None
    return checks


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


def _resolve_branches(action: IfColorAction, source: _Source) -> IfColorAction:
    """Load both branches' actions, with the same cycle and profile checks as do:."""
    def load(branch: str | None) -> tuple[Action, ...]:
        if not branch:
            return ()
        if ":" not in branch:
            return tuple(_load_do(branch, source))
        if branch.lower().startswith("if_color:"):
            raise ValueError(
                "an if_color can't go straight inside another. Save the inner one as its own "
                "macro and use that macro's name"
            )
        try:
            return tuple(_parse_action(branch, source))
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


def _load_do(name: str, source: _Source) -> list[Action]:
    """The steps of the macro `name`, to run as part of another one."""
    path = macro_path(name)
    key = str(path.resolve())
    if key in source.seen:
        raise ValueError(f'Circular macros: "{name}" would end up running itself')
    if not source.lookup:
        return []
    data = _read_toml(path)
    # Profiles declare their type in [trigger] or [meta] (see is_profile).
    trigger_type = (
        data.get("trigger", {}).get("type")
        or data.get("meta", {}).get("type")
        or "manual"
    )
    if trigger_type == "profile":
        raise ValueError(f'"{name}" is a profile, and a step can only run a macro')
    inner = _Source(path, source.seen | {key}, _read_checks(data, f"{path.name}: "))
    actions = _parse_steps(data.get("actions", {}).get("sequence", []), inner, f"{path.name}, ")
    # Its next:round must end this macro and not the one running it, and one round of a
    # repeat does just that.
    return [RepeatAction(1, tuple(actions))] if _can_skip(actions) else actions


def _can_skip(actions: Iterable[Action]) -> bool:
    """Whether a next:round in `actions` would reach whatever is running them."""
    for action in actions:
        if isinstance(action, NextRoundAction):
            return True
        if isinstance(action, IfColorAction):
            sides = [action.then_actions or (), action.otherwise_actions or ()]
        elif isinstance(action, IfAction):
            sides = [branch.actions for branch in action.branches]
        else:
            continue
        if any(_can_skip(side) for side in sides):
            return True
    return False


def resolve_do_actions(
    actions: list[Action], checks: dict[str, Check] | None = None, lookup: bool = True
) -> list[Action]:
    """Turn a MacroBuilder's steps into ones that can run: the steps of the macros that
    .do() and .if_color() name, and the if and repeat steps.

    Python twin of the TOML ``do:`` verb, resolved with the same machinery.
    Called at .run() time so the target's *current* TOML is read — editing the
    target changes every macro that does it on their next run. Circular chains
    and profile targets are rejected exactly as in TOML loading.

    With lookup=False, the steps of other macros are left out.
    """
    return _parse_steps(actions, _Source(checks=checks or {}, lookup=lookup))


def _parse_steps(items: Iterable[Any], source: _Source, where: str = "") -> list[Action]:
    """Parse a list of steps: text, tables such as { if = ... }, or Actions from Python.

    `where` goes before the step's number in an error, such as "fight.toml, ".
    """
    actions: list[Action] = []
    group: list[Branch] | None = None  # the if that an else_if or else here belongs to
    for number, item in enumerate(items, start=1):
        place = f"{where}step {number}"
        table = item.table if isinstance(item, TableStep) else item
        if isinstance(item, str):
            place += f' ("{item}")'
        elif isinstance(table, dict):
            place += _table_label(table)
        try:
            if not isinstance(table, dict):
                group = None
                actions.extend(_parse_plain(item, source))
                continue
            kind = _table_kind(table)
            if kind == "repeat":
                group = None
                steps = tuple(_parse_do(table["do"], source, place))
                actions.append(RepeatAction(table["repeat"], steps))
                continue
            if kind == "if":
                group = []
                actions.append(IfAction(()))  # replaced below, once for each side
            elif group is None:
                raise ValueError(f"{kind} has to come right after an if or else_if step")
            group.append(_parse_branch(table, kind, source, place))
            actions[-1] = IfAction(tuple(group))
            if kind == "else":
                group = None
        except MissingMacroError as e:
            if str(e).startswith(place):  # from a list inside this step
                raise
            raise MissingMacroError(f"{place}: {e}") from None
        except MacroError:
            raise  # a step further in, which already says where
        except ValueError as e:
            raise MacroError(f"{place}: {e}") from None
    return actions


def _parse_plain(item: Any, source: _Source) -> list[Action]:
    """Any step that isn't a table."""
    if isinstance(item, str):
        return _parse_action(item, source)
    if isinstance(item, DoAction):
        return _load_do(item.name, source)
    if isinstance(item, IfColorAction):
        return [_resolve_branches(item, source)]
    if isinstance(item, Action):
        return [item]
    raise ValueError('a step is text in quotes, like "tap:space", or an if or repeat in { }')


# Each kind of step in { }, and everything it can have.
_TABLE_KEYS = {
    "if": ("if", "do", "wait_up_to", "check_every"),
    "else_if": ("else_if", "do", "wait_up_to", "check_every"),
    "else": ("else",),
    "repeat": ("repeat", "do"),
}


def _table_label(table: dict[str, Any]) -> str:
    """How an error names a step in { }."""
    for kind in _TABLE_KEYS:
        if kind in table:
            value = table[kind]
            if kind == "else":
                return " (else)"
            return f' ({kind} "{value}")' if isinstance(value, str) else f" ({kind} {value})"
    return ""


def _table_kind(table: dict[str, Any]) -> str:
    """Which kind of step a table is, or ValueError if its parts don't belong together."""
    kinds = [kind for kind in _TABLE_KEYS if kind in table]
    if not kinds:
        words = {word for keys in _TABLE_KEYS.values() for word in keys}
        hints = [_key_hint(key, words) for key in table if key not in words]
        raise ValueError(
            "a step in { } needs if, else_if, else or repeat."
            + next((hint for hint in hints if hint), "")
        )
    kind = kinds[0]
    if "repeat" in kinds and len(kinds) > 1:
        raise ValueError("an if and a repeat can't share one { }. Put one inside the other's do")
    if len(kinds) > 1:
        raise ValueError(
            f'{kinds[1]} needs its own {{ }} after this one, like {{ else = "tap:w" }}'
        )
    for key in table:
        if key not in _TABLE_KEYS[kind]:
            if kind == "else":
                raise ValueError('else has its steps right after it, like { else = "tap:w" }')
            raise ValueError(
                f"{kind} can't have {key}.{_key_hint(key, _TABLE_KEYS[kind])} "
                f"It can have {', '.join(_TABLE_KEYS[kind][1:])}"
            )
    if kind != "else" and "do" not in table:
        raise ValueError('it needs a do with what to run, like do = "tap:w"')
    return kind


def _key_hint(key: str, known: Iterable[str]) -> str:
    """did_you_mean() that also knows words people may bring from elsewhere."""
    other = {"then": "do", "every": "check_every", "timeout": "wait_up_to", "wait_up_to": "wait_up_to", "times": "repeat", "elif": "else_if"}
    return f' Did you mean "{other[key]}"?' if other.get(key) in known else did_you_mean(key, known)


def _parse_branch(table: dict[str, Any], kind: str, source: _Source, place: str) -> Branch:
    if kind == "else":
        return Branch(None, tuple(_parse_do(table["else"], source, place)))
    condition = parse_condition(table[kind], source.checks)
    source.used.update(condition.checks)
    timing = {}
    for name in ("wait_up_to", "check_every"):
        value = table.get(name)
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{name} needs a number of seconds, like {name} = 5, without quotes")
        timing["every" if name == "check_every" else name] = value
    if "every" in timing and "wait_up_to" not in timing:
        raise ValueError("check_every is how often to look during wait_up_to, so it needs a wait_up_to too")
    return Branch(condition, tuple(_parse_do(table["do"], source, place)), **timing)


def _parse_do(do: Any, source: _Source, place: str) -> list[Action]:
    """What a do = or else = runs: one step, a macro's name, or a list of steps."""
    if isinstance(do, (list, tuple)):
        return _parse_steps(do, source, f"{place}, ")
    if not isinstance(do, str) or not do.strip():
        raise ValueError('do is a step like "tap:w", the name of a macro, or a list of steps in [ ]')
    if ":" in do:
        return _parse_action(do, source)
    try:
        return _load_do(do.strip(), source)
    except MissingMacroError as e:
        if do.strip() == "click" and not macro_path("click").exists():
            raise ValueError("write click:left. Without a : it means a macro called click") from None
        raise e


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
        raise MacroError(f"{path.name} isn't valid TOML: {e}{_toml_hint(text, str(e))}") from None
    if not check:
        return data
    try:
        check_settings(data)
    except ValueError as e:
        raise MacroError(f"{path.name}: {e}") from None
    return data


def _toml_hint(text: str, problem: str) -> str:
    """Explain the one rule of TOML that if steps make easy to break."""
    found = re.search(r"at line (\d+), column (\d+)", problem)
    if found is None:
        return ""
    line, column = int(found[1]), int(found[2])
    lines = text.splitlines()[:line]
    if not lines:
        return ""
    before = re.sub(r'"[^"\n]*"|#.*', "", "\n".join([*lines[:-1], lines[-1][:column - 1]]))
    inside = before.rpartition("{")[2] if before.count("{") > before.count("}") else ""
    at_line_end = not lines[-1][column - 1:].partition("#")[0].strip()
    if not ("\n" in inside or at_line_end) or inside.count("[") > inside.count("]"):
        return ""
    return ". Everything in { } has to be on one line, except inside a list in [ ]"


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
    source = _Source(path, frozenset({str(path.resolve())}), _read_checks(data, f"{path.name}: "))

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
        expand_actions = _load_sequence(actions_data, source)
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

    actions = _load_sequence(actions_data, source)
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


def _load_sequence(actions_data: dict[str, Any], source: _Source) -> list[Action]:
    actions = _parse_steps(actions_data.get("sequence", []), source, f"{source.path.name}, ")
    for check in source.checks:
        if check not in source.used:
            warnings.warn(f'{source.path.name}: no step uses the check "{check}".', stacklevel=3)
    return actions


def load_references(name: str) -> tuple[list[Action], dict[str, Check]]:
    """A macro's steps and checks for a MacroBuilder, with the macros it runs left as names."""
    path = macro_path(name)
    data = _read_toml(path)
    steps = [own_step(raw) for raw in data.get("actions", {}).get("sequence", [])]
    return steps, _read_checks(data, f"{path.name}: ")


def own_step(raw: Any) -> Action:
    """One step without looking inside it or reading the macros it runs."""
    if isinstance(raw, dict):
        return TableStep(raw)
    if not isinstance(raw, str):
        return raw
    verb = raw.partition(":")[0].strip().lower()
    if verb == "do":
        return DoAction(_step_args(raw)[0].strip())
    if verb == "if_color":
        return _parse_if_color(raw, raw.split(":", 3))
    (action,) = _parse_action(raw, _Source())
    return action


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


def check_saved(text: str, path: Path) -> None:
    """Raise MacroError if `text` couldn't be loaded back as a macro file.

    Macros it refers to may not exist yet, so those aren't looked up.
    """
    data = tomllib.loads(text)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # the builder already gave them
            check_settings(data)
            itself = frozenset({str(path.resolve())})
            source = _Source(seen=itself, checks=_read_checks(data, ""), lookup=False)
            _parse_steps(data.get("actions", {}).get("sequence", []), source)
    except ValueError as e:
        raise MacroError(f"{path.name} can't be saved: {e}") from None
