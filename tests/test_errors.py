"""Mistakes in macro files: each gives one sentence that says where it is."""
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from click.testing import CliRunner

from keydaemon import _keys, cli, loader
from keydaemon.actions import PressAction, TapAction
from keydaemon.builder import MacroBuilder
from keydaemon.errors import MacroError, MissingMacroError


@pytest.fixture
def macros(tmp_path, monkeypatch):
    for module in (loader, cli):
        monkeypatch.setattr(module, "macro_path", lambda name: tmp_path / f"{name}.toml")
    return tmp_path


def _write(macros, text, name="fight"):
    (macros / f"{name}.toml").write_text(text, encoding="utf-8")


def _problem(macros, text):
    _write(macros, text)
    with pytest.raises(MacroError) as caught:
        loader.load_macro("fight")
    message = str(caught.value)
    assert message.startswith("fight.toml")
    assert "\n" not in message and "\u2014" not in message
    return message


@pytest.mark.parametrize("step, expected", [
    ("tap", "tap:space"),
    ("tap:", "tap:space"),
    ("tap:spce", 'no key called "spce". Did you mean "space"?'),
    ("tap:Space", 'Did you mean "space"?'),
    ("tap:ctrl+c", "more than one key"),
    ("tap:w:fast", "tap:w:2"),
    ("tap:w:1:2", "tap:w:2"),
    ("press:shfit", 'Did you mean "shift"?'),
    ("release:lft", 'Did you mean "left"?'),
    ("type", "type:hello"),
    ("wait:soon", "in seconds"),
    ("wait:-1", "in seconds"),
    ("click:lef", 'no mouse button called "lef"'),
    ("click:left:0", "at least once"),
    ("move_to:500", "move_to:500,300"),
    ("move_to:5,6:smoth", "move_to:500,300:smooth"),
    ("move_by:5.5,6", "move_by:-50,0"),
    ("scroll:down", "scroll:-3"),
    ("stop:now", "stop:self or stop:all"),
    ("do:ghost", 'no macro called "ghost"'),
    ("tpa:w", 'no step called "tpa". Did you mean "tap"?'),
    ("jump", 'no step called "jump"'),
    ("if_color:1,2:#FF0000", "something to run"),
    ("if_color:1,2:#FF0000:then=tpa:h", 'Did you mean "tap"?'),
    ("wait_for_color:1,2:#FF0000:evry=2", "every=0.2"),
    ("wait_for_color:somewhere:#FF0000", "wait_for_color:120,980:#C0392B"),
])
def test_bad_steps_say_which_step_and_what_to_write(macros, step, expected):
    message = _problem(macros, f'[actions]\nsequence = ["tap:a", "{step}"]\n')
    assert message.startswith(f'fight.toml, step 2 ("{step}"): ')
    assert expected in message


@pytest.mark.parametrize("text, expected", [
    ("[meta]\nexit_kye = 'f8'", '[meta] has no setting called "exit_kye". Did you mean "exit_key"?'),
    ("[behaviour]\nevery = 1", 'no section [behaviour]. Did you mean "behavior"?'),
    ("[meta]\nevery = 1", "It goes under [behavior]"),
    ("repeat = 3", '"repeat" has to go under [behavior]'),
    ("actions = 3", "written [actions]"),
    ("[behavior]\nevery = 'fast'", "[behavior] every: needs a number of seconds"),
    ("[behavior]\nevery = -1", "[behavior] every: needs a number of seconds"),
    ("[behavior]\nrepeat = 0", "-1 for forever"),
    ("[behavior]\nrepeat = 2.5", "-1 for forever"),
    ("[meta]\nenabled = 'false'", "true or false, without quotes"),
    ("[meta]\nexit_key = 'f99'", 'no key called "f99"'),
    ("[trigger]\nhotkey = 'ctrl+x'", 'like "<ctrl>+x"'),
    ("[trigger]\nmode = 'togle'", 'Did you mean "toggle"?'),
    ("[trigger]\ntype = 'lop'", 'Did you mean "loop"?'),
    ("[trigger]\ntype = 'expand'", "needs a pattern"),
    ("[actions]\nsequence = 'tap:a'", "needs a list"),
    ("[actions]\nsequence = [5]", "step 1: a step is text in quotes"),
    ("[actions\nsequence = []", "isn't valid TOML"),
])
def test_bad_settings_are_reported(macros, text, expected):
    assert expected in _problem(macros, text)


@pytest.mark.parametrize("binding", ["f6", "F6", "p", "+", "<f6>", "<ctrl>+x", "<ctrl>+<alt>+<f12>", "<65>", ""])
def test_working_hotkeys_are_accepted(macros, binding):
    _write(macros, f"[trigger]\nhotkey = '{binding}'")
    assert loader.load_macro("fight").hotkey == binding


def test_a_mistake_in_another_macro_names_that_file(macros):
    _write(macros, '[actions]\nsequence = ["tap"]', name="heal")
    _write(macros, '[actions]\nsequence = ["tap:a", "do:heal"]')
    with pytest.raises(MacroError, match=r"^heal\.toml, step 1"):
        loader.load_macro("fight")


def test_a_missing_macro_is_also_a_missing_file(macros):
    with pytest.raises(MissingMacroError) as caught:
        loader.load_macro("ghost")
    assert isinstance(caught.value, FileNotFoundError)
    assert str(caught.value).startswith('there is no macro called "ghost"')


def test_a_byte_order_mark_from_notepad_is_fine(macros):
    (macros / "fight.toml").write_bytes(b'\xef\xbb\xbf[meta]\r\nexit_key = "f8"\r\n')
    assert loader.load_macro("fight").exit_key == "f8"
    assert CliRunner().invoke(cli.main, ["disable", "fight"]).exit_code == 0
    assert not loader.is_enabled("fight")


def test_steps_that_worked_before_still_do(macros):
    steps = [
        "tap: ", "tap::", "tap:+:0.5", "tap:arrow_left", "press:left", "TAP:w", "type: a:b ",
        "click", "click:", "click:x1", "move_to: -5, 6 :smooth", "scroll:+3", "wait:.5",
    ]
    _write(macros, f"[actions]\nsequence = {steps!r}")
    actions = loader.load_macro("fight").actions
    assert [a.key for a in actions[:5]] == [" ", ":", "+", "arrow_left", "left"]
    assert actions[6].text == " a:b "
    assert len(actions) == len(steps)


def test_python_macros_are_checked_too():
    with pytest.raises(ValueError, match='Did you mean "space"'):
        MacroBuilder().tap("spce")
    with pytest.raises(ValueError, match="mouse button"):
        MacroBuilder().click("lef")


def test_every_key_name_has_a_hint():
    for name in _keys.KEY_NAMES:
        _keys.check_key(name)
        _keys.check_hotkey(name)


# ---------------------------------------------------------------------------
# On the command line
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("command", [["run", "fight"], ["run", "fight", "--detach"]])
def test_run_shows_the_sentence_and_no_traceback(macros, monkeypatch, command):
    _write(macros, '[actions]\nsequence = ["tap"]')
    started = MagicMock()
    monkeypatch.setattr(cli, "_run_detached", started)
    result = CliRunner().invoke(cli.main, command)
    assert result.exit_code == 1
    assert result.output.splitlines()[-1].startswith('Error: fight.toml, step 1 ("tap"): ')
    assert "Traceback" not in result.output
    started.assert_not_called()


def test_a_profile_names_itself_when_a_macro_is_missing(macros):
    _write(macros, '[meta]\ntype = "profile"\n[macros]\nrun = ["ghost"]', name="team")
    result = CliRunner().invoke(cli.main, ["run", "team"])
    assert 'Error: team.toml: there is no macro called "ghost"' in result.output


def test_list_survives_a_broken_file(macros, monkeypatch, tmp_path):
    monkeypatch.setattr(loader, "macros_dir", lambda: macros)
    monkeypatch.setattr(cli, "pid_file", lambda name: tmp_path / f"{name}.pid")
    _write(macros, "[meta", name="broken")
    _write(macros, "", name="fine")
    output = CliRunner().invoke(cli.main, ["list"]).output
    assert "broken [needs fixing: broken.toml isn't valid TOML" in output
    assert "\n  fine\n" in output


def test_an_error_while_running_is_one_sentence(macros, monkeypatch):
    _write(macros, '[actions]\nsequence = ["wait_for_color:1,2:#FF0000:0.01"]')
    monkeypatch.setattr("keydaemon.screen.color_matches", lambda *a: False)
    monkeypatch.setattr("keydaemon.runner._make_controller", MagicMock)
    result = CliRunner().invoke(cli.main, ["run", "fight"])
    assert result.exit_code == 1
    assert "Error: 'fight' stopped early. Pixel at (1,2) did not match" in result.output
    assert "Traceback" not in result.output


def test_an_unexpected_error_keeps_its_traceback(macros, monkeypatch, capfd):
    _write(macros, '[actions]\nsequence = ["tap:a"]')
    monkeypatch.setattr("keydaemon.runner._make_controller", MagicMock)
    monkeypatch.setattr(TapAction, "execute", MagicMock(side_effect=OSError("broken")))
    result = CliRunner().invoke(cli.main, ["run", "fight"])
    assert result.exit_code == 1
    assert "'fight' stopped early. broken" in result.output
    assert "Traceback" in result.output + capfd.readouterr().err


# ---------------------------------------------------------------------------
# A text trigger that fails partway
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("fails, held", [(True, set()), (False, {"w"})])
def test_a_text_trigger_lets_go_only_if_it_fails(monkeypatch, fails, held):
    from keydaemon import runner
    from keydaemon.actions import _held_keys

    broken = SimpleNamespace(execute=MagicMock(side_effect=TimeoutError("too slow")))
    monkeypatch.setattr(runner, "_make_controller", MagicMock)
    macro = runner.ExpandRunner(pattern="z", actions=[PressAction("w"), *([broken] if fails else [])])
    errors = []
    macro.on_error = errors.append
    try:
        macro._run_actions()
        assert set(_held_keys) == held
        assert [str(e) for e in errors] == (["too slow"] if fails else [])
    finally:
        macro.stop()
    assert not _held_keys
