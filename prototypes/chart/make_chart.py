"""Draws the macros in macros/ as one web page: python make_chart.py, then open chart.html.

A throwaway test of two things: whether a flow chart is a good way to read a macro, and
whether the draft file format (checks, if, repeat, next:round) holds up. It reads the
files itself, because keydaemon can't run that format yet.
"""
from __future__ import annotations

import ast
import json
import sys
from pathlib import Path
from typing import Any

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

HERE = Path(__file__).parent
FIRST = ["collect", "fight", "recording"]  # the three worth comparing; the rest are helpers


def condition(text: str) -> Any:
    """'a and not b' as nested lists: ["and", "a", ["not", "b"]]."""
    def convert(node: ast.expr) -> Any:
        if isinstance(node, ast.Name):
            return node.id
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            return ["not", convert(node.operand)]
        if isinstance(node, ast.BoolOp):
            word = "and" if isinstance(node.op, ast.And) else "or"
            return [word, *map(convert, node.values)]
        raise ValueError(f"can't read the condition {text!r}")
    return convert(ast.parse(text, mode="eval").body)


def describe(step: str) -> dict[str, Any]:
    verb, _, rest = step.partition(":")
    parts = rest.split(":")
    if verb == "do":
        return {"t": "macro", "name": rest}
    if step == "next:round":
        return {"t": "skip"}
    if verb == "stop":
        return {"t": "stop", "text": "Stop this macro" if rest == "self" else "Stop everything"}
    key = parts[0].capitalize()
    text = {
        "tap": lambda: f"Tap {key}" + (f" for {parts[1]} s" if len(parts) > 1 else ""),
        "press": lambda: f"Hold {key}",
        "release": lambda: f"Let go of {key}",
        "type": lambda: f'Type "{rest}"',
        "wait": lambda: f"Wait {rest} s",
        "click": lambda: {"2": "Double-click"}.get(parts[-1], "Click")
        + (f" {parts[0]}" if parts[0] not in ("", "left") else ""),
        "move_to": lambda: f"Move to {parts[0].replace(',', ', ')}",
        "move_by": lambda: f"Move by {parts[0].replace(',', ', ')}",
        "scroll": lambda: f"Scroll {rest}",
    }[verb]()
    seconds = float(parts[-1]) if verb == "wait" or (verb == "tap" and len(parts) > 1) else 0
    return {"t": "step", "verb": verb, "text": text, "seconds": seconds}


def body(do: Any) -> list[dict[str, Any]]:
    """What `do` can hold: a saved macro's name, one step, or a list."""
    if isinstance(do, str):
        return [describe(do if ":" in do or do == "click" else f"do:{do}")]
    return sequence(do)


def sequence(items: list[Any]) -> list[dict[str, Any]]:
    nodes: list[dict[str, Any]] = []
    for item in items:
        if isinstance(item, str):
            nodes.append(describe(item))
        elif "if" in item and "else" in item:
            raise ValueError("else needs its own { } after the if")
        elif "repeat" in item:
            nodes.append({"t": "repeat", "times": item["repeat"], "body": body(item["do"])})
        elif "if" in item or "else_if" in item:
            text = item.get("if", item.get("else_if"))
            branch = {
                "cond": text, "expr": condition(text), "wait_up_to": item.get("wait_up_to"),
                "body": body(item["do"]),
            }
            if "if" in item:
                nodes.append({"t": "if", "branches": [branch]})
            else:
                nodes[-1]["branches"].append(branch)
        else:
            nodes[-1]["branches"].append({"cond": None, "body": body(item["else"])})
    return nodes


def check(text: str) -> dict[str, str]:
    place, color, *options = text.split(":")
    least = [option[4:] for option in options if option.startswith("min=")]
    return {"place": place, "color": color, "min": "".join(least)}


def read(path: Path) -> dict[str, Any]:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    return {
        "name": path.stem,
        "main": path.stem in FIRST,
        "description": data.get("meta", {}).get("description", ""),
        "exit_key": data.get("meta", {}).get("exit_key"),
        "hotkey": data.get("trigger", {}).get("hotkey"),
        "every": data.get("behavior", {}).get("every"),
        "repeat": data.get("behavior", {}).get("repeat", 1),
        "checks": {name: check(text) for name, text in data.get("checks", {}).items()},
        "body": sequence(data["actions"]["sequence"]),
    }


def main() -> None:
    paths = sorted(
        HERE.glob("macros/*.toml"),
        key=lambda p: (FIRST.index(p.stem) if p.stem in FIRST else len(FIRST), p.stem),
    )
    data = json.dumps([read(p) for p in paths]).replace("<", "\\u003c")
    page = (HERE / "template.html").read_text(encoding="utf-8").replace("/*MACROS*/[]", data)
    (HERE / "chart.html").write_text(page, encoding="utf-8", newline="\n")
    print(f"Wrote {HERE / 'chart.html'} with {len(paths)} macros")


if __name__ == "__main__":
    main()
