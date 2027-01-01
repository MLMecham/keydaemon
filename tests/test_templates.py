"""The files `keydaemon new` and `keydaemon capture` write."""
import inspect
import re
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from click.testing import CliRunner

from keydaemon import cli, loader

WITH_STEPS = ["loop", "manual", "expand"]


@pytest.fixture
def macros(tmp_path, monkeypatch):
    for module in (loader, cli):
        monkeypatch.setattr(module, "macro_path", lambda name: tmp_path / f"{name}.toml")
    for name in ("heal", "attack", "other_macro"):  # the macros the examples refer to
        (tmp_path / f"{name}.toml").write_text('[actions]\nsequence = ["tap:a"]\n')
    return tmp_path


def _new(macros, macro_type):
    result = CliRunner().invoke(cli.main, ["new", "mine", "--type", macro_type])
    assert result.exit_code == 0, result.output
    return macros / "mine.toml"


@pytest.mark.parametrize("macro_type", WITH_STEPS)
def test_new_file_loads_and_does_nothing_yet(macros, macro_type):
    _new(macros, macro_type)
    assert loader.load_macro("mine").actions == []


@pytest.mark.parametrize("macro_type", WITH_STEPS)
def test_every_example_works_once_uncommented(macros, macro_type):
    path = _new(macros, macro_type)
    text, count = re.subn(r'^    # "', '    "', path.read_text(encoding="utf-8"), flags=re.M)
    path.write_text(text, encoding="utf-8")
    assert count > 10
    assert len(loader.load_macro("mine").actions) == count


def test_examples_cover_every_step_the_loader_knows():
    known = set(re.findall(r'verb == "(\w+)"', inspect.getsource(loader._parse_action)))
    shown = set(re.findall(r'# "(\w+):', cli.STEP_EXAMPLES))
    assert shown == known


def test_expand_file_pattern_runs_its_steps_once_uncommented(macros):
    path = _new(macros, "expand")
    text = path.read_text(encoding="utf-8")
    text = text.replace('# pattern = "///go"', 'pattern = "///go"').replace('# "tap:space"', '"tap:space"')
    path.write_text(text, encoding="utf-8")
    lm = loader.load_macro("mine")
    assert lm.expand_pattern == "///go"
    assert len(lm.actions) == 1


def test_captured_clicks_replace_the_examples(macros, monkeypatch):
    left = object()

    def mouse_listener(on_click):
        on_click(10, 20, left, True)
        return MagicMock()

    monkeypatch.setattr("pynput.mouse.Button", SimpleNamespace(left=left))
    monkeypatch.setattr("pynput.mouse.Listener", mouse_listener)
    result = CliRunner().invoke(cli.main, ["capture", "mine"])
    assert result.exit_code == 0, result.output
    assert len(loader.load_macro("mine").actions) == 2  # move, then click
    assert "Remove the first #" not in (macros / "mine.toml").read_text(encoding="utf-8")
