"""What `keydaemon check` shows: each check's answer, and what the if steps would do.

Nothing here presses a key or moves the mouse.
"""
from __future__ import annotations

import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

from keydaemon import screen
from keydaemon.actions import Action, DoAction, IfColorAction, TableStep, WaitForColorAction
from keydaemon.checks import Check, parse_condition
from keydaemon.loader import load_references, own_step

# Reads a pixel (size None) or an area: the live screen, or a saved screenshot.
Reader = Callable[[int, int, "tuple[int, int] | None"], Any]


@dataclass(frozen=True)
class Finding:
    """What one check saw."""
    matched: bool
    detail: str
    seconds: float  # reading the screen and comparing, as a macro would


def examine(check: Check, read: Reader) -> Finding:
    """Answer a check the way a macro would, and work out the numbers behind it."""
    from hextol.compare import distances
    from hextol.convert import rgb_to_hex

    tolerance = check.tolerance
    if tolerance is None:
        tolerance = screen.default_tolerance(check.method)
    started = time.perf_counter()
    sample = read(check.x, check.y, check.size)
    matched = screen.sample_matches(
        sample, check.hex_color, tolerance, check.min_percent, check.method
    )
    seconds = time.perf_counter() - started

    if check.size is None:
        away = distances(sample, check.hex_color, check.method)
        detail = (
            f"found {rgb_to_hex(*sample)}, {_away(away, tolerance)} away from "
            f"{check.hex_color} (up to {tolerance:g} is fine)"
        )
        return Finding(matched, detail, seconds)
    every = distances(sample, check.hex_color, check.method)
    matching = sum(away <= tolerance for away in every)
    share = _percent(matching / len(every) * 100, check.min_percent)
    if check.min_percent is None:
        pixels = "1 matching pixel" if matching == 1 else f"{matching} matching pixels"
        detail = f"needs 1 matching pixel, found {matching}" if not matching else f"found {pixels} ({share})"
    else:
        detail = f"needs {check.min_percent:g}%, found {share}"
    if not matching:
        closest = min(range(len(every)), key=every.__getitem__)
        width = check.size[0]
        color = rgb_to_hex(*sample.getpixel((closest % width, closest // width)))
        detail += (
            f". The closest color is {color}, {_away(every[closest], tolerance)} away "
            f"(up to {tolerance:g} is fine)"
        )
    return Finding(matched, detail, seconds)


def _percent(share: float, needed: float | None) -> str:
    """Enough decimals that it never looks like it is on the other side of `needed`."""
    for digits in range(1, 7):
        shown = round(share, digits)
        if (shown > 0) == (share > 0) and (
            needed is None or (shown >= needed) == (share >= needed)
        ):
            break
    return f"{shown:.{digits}f}".rstrip("0").rstrip(".") + "%"


def _away(distance: float, tolerance: float) -> str:
    """The same for a distance and its tolerance."""
    for digits in range(1, 7):
        shown = round(distance, digits)
        if (shown <= tolerance) == (distance <= tolerance):
            break
    return f"{shown:.{digits}f}".rstrip("0").rstrip(".")


def describe(name: str, read: Reader, from_file: bool = False) -> Iterator[str]:
    """The lines `keydaemon check` prints for a macro that load_macro() has no problem with."""
    macros = _Macros()
    rows = list(_rows(name, macros))
    if not rows:
        yield f"{name} doesn't look at the screen: it has no checks and no color steps."
        return

    yield f"Checks in {name}" + (
        " (the times leave out reading the screen, about 20 ms more each):" if from_file else ":"
    )
    with suppress(ValueError, OSError):
        examine(rows[0][1], read)  # the first look is slower than the rest, so don't time it
    found: dict[Check, Finding] = {}
    width = max(len(label) for label, _ in rows)
    for label, check in rows:
        if check not in found:
            try:
                found[check] = examine(check, read)
            except (ValueError, OSError) as e:
                raise ValueError(f"{label}: {e}") from None
        finding = found[check]
        answer = "yes" if finding.matched else "no"
        yield f"  {label:{width}}  {answer:3}  {finding.seconds * 1000:4.0f} ms  {finding.detail}"

    steps, checks = macros.get(name)
    lines, _ = _Walk(checks, found, macros).steps(steps, "  ")
    if lines:
        yield ""
        yield "What it would do now:"
        yield from lines


class _Macros:
    """The steps and checks of a macro and of those it runs, each read once."""

    def __init__(self) -> None:
        self._read: dict[str, tuple[list[Action], dict[str, Check]]] = {}

    def get(self, name: str) -> tuple[list[Action], dict[str, Check]]:
        if name not in self._read:
            self._read[name] = load_references(name)
        return self._read[name]


def _rows(name: str, macros: _Macros) -> Iterator[tuple[str, Check]]:
    """Every check and color step of a macro and the ones it runs, with a label for each."""
    todo, done = [name], set()
    while todo:
        macro = todo.pop(0)
        if macro in done:
            continue
        done.add(macro)
        steps, checks = macros.get(macro)
        start = "" if macro == name else f"{macro}: "
        for check_name, check in checks.items():
            yield start + check_name, check
        for label, step in _every_step(steps):
            if isinstance(step, DoAction):
                todo.append(step.name)
            else:
                yield start + label, _check_of(step)


def _every_step(
    steps: Iterable[Any], where: str = "step "
) -> Iterator[tuple[str, IfColorAction | WaitForColorAction | DoAction]]:
    """Every step that looks at a color or runs a macro, with a label such as "step 3.1"."""
    for number, raw in enumerate(steps, start=1):
        step, label = own_step(raw), f"{where}{number}"
        if isinstance(step, (IfColorAction, WaitForColorAction, DoAction)):
            yield label, step
        if isinstance(step, IfColorAction):
            for word, branch in (("then", step.then), ("else", step.otherwise)):
                for _, inner in _every_step(_inside({"do": branch}) if branch else []):
                    yield f"{label} {word}", inner
        elif isinstance(step, TableStep):
            yield from _every_step(_inside(step.table), f"{label}.")


def _check_of(step: IfColorAction | WaitForColorAction) -> Check:
    return Check(
        step.x, step.y, step.hex_color, step.size, step.min_percent, step.tolerance, step.method
    )


def _inside(table: dict[str, Any]) -> list[Any]:
    """The steps in a { }. A saved macro's name becomes the step that runs it."""
    do = table["else"] if "else" in table else table["do"]
    if isinstance(do, str):
        return [do if ":" in do else f"do:{do.strip()}"]
    return do


class _Walk:
    """Follows a macro's steps, using the answers that were found."""

    def __init__(
        self, checks: dict[str, Check], found: dict[Check, Finding], macros: _Macros
    ) -> None:
        self._checks = checks
        self._found = found
        self._macros = macros

    def steps(
        self, steps: Iterable[Any], indent: str, where: str = ""
    ) -> tuple[list[str], str | None]:
        """Lines for the steps that decide something, and the step that ends the round."""
        lines: list[str] = []
        chosen: str | None = None  # the step of the current if that would run
        for number, raw in enumerate(steps, start=1):
            step, place = own_step(raw), f"{where}{number}"
            ends = None
            if isinstance(step, IfColorAction):
                matched = self._found[_check_of(step)].matched
                branch = step.then if matched else step.otherwise
                inside = _inside({"do": branch}) if branch else []
                lines.append(
                    f"{indent}step {place}  if_color: {'yes' if matched else 'no'}{_runs(inside)}"
                )
                more, ends = self.steps(inside, indent + "  ", f"{place}.")
                lines += more
            elif isinstance(step, WaitForColorAction):
                matched = self._found[_check_of(step)].matched
                what = "yes, goes on right away" if matched else "no, would wait"
                lines.append(f"{indent}step {place}  wait_for_color: {what}")
            elif isinstance(step, DoAction):
                inner, checks = self._macros.get(step.name)
                more, ends = _Walk(checks, self._found, self._macros).steps(inner, indent + "  ")
                if more:
                    lines += [f"{indent}step {place}  do:{step.name}:", *more]
                if ends == "next:round":  # it only ends that macro
                    ends = None
            elif isinstance(step, TableStep):
                more, chosen, ends = self._table(step.table, place, indent, chosen)
                lines += more
            elif isinstance(raw, str) and _ender(raw):
                return lines, _ender(raw)
            elif isinstance(step, Action) and not isinstance(raw, str) and _ender(step):
                return lines, _ender(step)
            if ends:
                if not (lines and lines[-1].lstrip().startswith(ends)):  # not said further in
                    lines.append(f"{indent}{ends}: the steps after this don't run")
                return lines, ends
        return lines, None

    def _table(
        self, table: dict[str, Any], place: str, indent: str, chosen: str | None
    ) -> tuple[list[str], str | None, str | None]:
        inside = _inside(table)
        if "repeat" in table:
            lines, ends = self.steps(inside, indent + "  ", f"{place}.")
            head = [f"{indent}step {place}  repeat {table['repeat']} times:"] if lines else []
            return head + lines, None, None if ends == "next:round" else ends

        kind = next(kind for kind in ("if", "else_if", "else") if kind in table)
        if kind == "if":
            chosen = None
        label = f"{indent}step {place}  {kind}" + ("" if kind == "else" else f' "{table[kind]}"')
        if chosen is not None:
            return [f"{label}: not asked, because step {chosen} runs"], chosen, None
        if kind != "else":
            condition = parse_condition(table[kind], self._checks)
            answers = {name: self._found[check].matched for name, check in self._checks.items()}
            if not condition.is_true(answers):
                wait = f" right now, but it keeps looking for {table['wait_up_to']:g} s" if "wait_up_to" in table else ""
                return [f"{label}: no{wait}"], None, None
            label += ": yes"
        lines, ends = self.steps(inside, indent + "  ", f"{place}.")
        return [f"{label}{_runs(inside)}", *lines], place, ends


def _ender(step: Any) -> str | None:
    """"next:round", "stop:self" or "stop:all" if that is what the step is."""
    from keydaemon.actions import KillAllAction, SelfStopAction, NextRoundAction

    if isinstance(step, str):
        step = own_step(step)
    kinds = {NextRoundAction: "next:round", SelfStopAction: "stop:self", KillAllAction: "stop:all"}
    return kinds.get(type(step))


def _runs(steps: list[Any]) -> str:
    """ -> followed by a short version of some steps."""
    names = []
    for step in steps:
        if isinstance(step, (str, dict)):
            names.append(step if isinstance(step, str) else f"{next(iter(step))} ...")
    text = ", ".join(names) or "nothing"
    return " -> " + (text if len(text) <= 60 else text[:57] + "...")
