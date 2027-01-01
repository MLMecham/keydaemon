"""Exit keys inside a profile: one macro's own, the profile's, and the kill key."""
import pytest
from click.testing import CliRunner
from pynput import keyboard  # MagicMock from conftest

import keydaemon
from keydaemon import cli, loader
from keydaemon._types import GLOBAL_KILL_KEY
from keydaemon.guard import KillKeyError
from keydaemon.profile import build_profile


@pytest.fixture
def macros(tmp_path, monkeypatch):
    for module in (loader, cli):
        monkeypatch.setattr(module, "macro_path", lambda name: tmp_path / f"{name}.toml")

    def write(profile_key=None, **exit_keys):
        """Write one looping macro per name, and a profile "team" that runs them all."""
        for name, key in exit_keys.items():
            meta = f'[meta]\nexit_key = "{key}"\n' if key else ""
            (tmp_path / f"{name}.toml").write_text(
                f'{meta}[trigger]\ntype = "loop"\n[behavior]\nevery = 60\nrepeat = -1\n'
                '[actions]\nsequence = ["wait:0"]\n'
            )
        key_line = f'exit_key = "{profile_key}"\n' if profile_key else ""
        (tmp_path / "team.toml").write_text(
            f'[meta]\ntype = "profile"\n{key_line}[macros]\nrun = {list(exit_keys)}\n'
        )
    return write


def _start(on_macro_exit=None):
    """Start the profile; return it and what each registered key does."""
    p, _ = build_profile("team", on_macro_exit=on_macro_exit)
    p.start()
    return p, keyboard.GlobalHotKeys.call_args.args[0]


def _stopped(p):
    return [r._stopped for r in p._runners]


def test_macro_key_stops_only_that_macro(macros):
    macros(one="f8", two="f9", three=None)
    told = []
    p, keys = _start(told.append)
    keys["<f8>"]()
    assert _stopped(p) == [True, False, False]
    keys["<f8>"]()  # a second press has nothing left to stop
    assert told == ["one"]
    p.stop()


def test_shared_macro_key_stops_every_macro_using_it(macros):
    macros(one="f8", two="f8", three="f9")
    p, keys = _start()
    keys["<f8>"]()
    assert _stopped(p) == [True, True, False]
    p.stop()


@pytest.mark.parametrize("profile_key", ["f11", "f8"])  # f8: same key as a macro's own
def test_profile_key_stops_everything(macros, profile_key):
    macros(profile_key=profile_key, one="f8", two=None)
    p, keys = _start()
    keys[f"<{profile_key}>"]()
    assert _stopped(p) == [True, True]
    assert p.stopped_by == "exit_key"


def test_profile_cannot_take_the_kill_key(macros):
    macros(profile_key=GLOBAL_KILL_KEY, one=None)
    with pytest.raises(KillKeyError):
        build_profile("team")


def test_python_load_honors_profile_exit_key(macros):
    macros(profile_key="f11", one="f8", two=None)
    p = keydaemon.load("team").run()
    keyboard.GlobalHotKeys.call_args.args[0]["<f11>"]()
    assert _stopped(p) == [True, True]


@pytest.mark.parametrize("press, expected", [
    (["<f8>", "<f9>"], ["Stopped 'one'", "Stopped 'two'", "closed: all of its macros have stopped"]),
    (["<f11>"], ["closed: F11 was pressed"]),
    ([GLOBAL_KILL_KEY], ["closed: the emergency kill keys were pressed"]),
])
def test_terminal_says_why_the_profile_closed(macros, monkeypatch, press, expected):
    macros(profile_key="f11", one="f8", two="f9")

    def press_keys(_seconds):  # the run loop's first sleep: everything is armed by now
        while press:
            keyboard.GlobalHotKeys.call_args.args[0][press.pop(0)]()
        real_sleep(0.01)

    real_sleep = cli.time.sleep
    monkeypatch.setattr(cli, "RUN_POLL", -1)
    monkeypatch.setattr(cli.time, "sleep", lambda s: press_keys(s) if s == -1 else real_sleep(s))
    result = CliRunner().invoke(cli.main, ["run", "team"])

    assert result.exit_code == 0, result.output
    assert "Press F11 to stop everything." in result.output
    assert "Press F8 to stop only this macro." in result.output
    for line in expected:
        assert line in result.output
    assert result.output.count("closed:") == 1
