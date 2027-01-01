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


@pytest.fixture
def one_click(monkeypatch):
    """Make `capture` see one left-click at 10,20, then finish."""
    left = object()

    def mouse_listener(on_click):
        on_click(10, 20, left, True)
        return MagicMock()

    monkeypatch.setattr("pynput.mouse.Button", SimpleNamespace(left=left))
    monkeypatch.setattr("pynput.mouse.Listener", mouse_listener)


def test_captured_clicks_replace_the_examples(macros, one_click):
    result = CliRunner().invoke(cli.main, ["capture", "mine"])
    assert result.exit_code == 0, result.output
    lm = loader.load_macro("mine")
    assert len(lm.actions) == 2  # move, then click
    assert lm.repeat_times == 1  # one press plays it once
    assert "Remove the first #" not in (macros / "mine.toml").read_text(encoding="utf-8")


@pytest.mark.parametrize("mode", [[], ["--color"]])
def test_capture_keeps_an_existing_macro(macros, one_click, mode):
    before = (macros / "heal.toml").read_text()
    result = CliRunner().invoke(cli.main, ["capture", "heal", *mode])
    assert result.exit_code == 1
    assert "--force" in result.output
    assert "Press ESC" not in result.output  # refused before recording anything
    assert (macros / "heal.toml").read_text() == before


def test_capture_force_records_over_it(macros, one_click):
    result = CliRunner().invoke(cli.main, ["capture", "heal", "--force"])
    assert result.exit_code == 0, result.output
    assert len(loader.load_macro("heal").actions) == 2


# ---------------------------------------------------------------------------
# new --macros: bundle existing macros into a profile
# ---------------------------------------------------------------------------

@pytest.fixture
def bundle(macros, monkeypatch):
    from keydaemon import export

    monkeypatch.setattr(export, "macro_path", lambda name: macros / f"{name}.toml")
    monkeypatch.setattr(loader, "macros_dir", lambda: macros)
    return lambda *args: CliRunner().invoke(cli.main, ["new", *args])


def test_macros_option_writes_a_profile(bundle):
    result = bundle("team", "--macros", "heal, attack,heal")
    assert result.exit_code == 0, result.output
    assert loader.load_profile("team") == ["heal", "attack"]  # spaces and repeats dropped
    assert "keydaemon run team" in result.output


def test_macros_option_installs_a_builtin_preset(bundle, macros):
    result = bundle("team", "--type", "profile", "--macros", "heal,autoclicker")
    assert result.exit_code == 0, result.output
    assert loader.load_macro("autoclicker").hotkey == "f6"


def test_every_bad_name_is_reported_and_nothing_is_written(bundle, macros):
    bundle("other_team", "--macros", "heal")
    before = sorted(p.name for p in macros.iterdir())
    result = bundle("team", "--macros", "heal,hael,other_team,team,autoclicker")
    assert result.exit_code == 1
    assert "No macro named 'hael'" in result.output
    assert "'other_team' is a profile" in result.output
    assert "'team' can't contain itself" in result.output
    assert "Available: attack, heal, other_macro, autoclicker" in result.output
    assert sorted(p.name for p in macros.iterdir()) == before


@pytest.mark.parametrize("args", [
    ["--macros", "heal", "--type", "loop"],
    ["--macros", "heal", "--from", "autoclicker"],
    ["--macros", " , "],
])
def test_macros_option_misuse_is_rejected(bundle, macros, args):
    result = bundle("team", *args)
    assert result.exit_code != 0
    assert not (macros / "team.toml").exists()


def test_profile_without_macros_option_still_gets_the_examples(bundle, macros):
    assert bundle("team", "--type", "profile").exit_code == 0
    assert loader.load_profile("team") == []
    assert '# "macro_one"' in (macros / "team.toml").read_text(encoding="utf-8")


def test_list_shows_what_each_profile_starts(bundle, macros, monkeypatch):
    monkeypatch.setattr(cli, "pid_file", lambda name: macros / f"{name}.pid")
    bundle("team", "--macros", "heal,attack")
    bundle("blank", "--type", "profile")
    (macros / "attack.toml").unlink()
    result = CliRunner().invoke(cli.main, ["list"])
    assert result.exit_code == 0, result.output
    assert "team [profile: heal, attack (missing)]" in result.output
    assert "blank [profile: empty]" in result.output
