"""Turning recorded clicks and keys into steps, and the `capture` options."""
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from click.testing import CliRunner

from keydaemon import cli, loader
from keydaemon.actions import PressAction
from keydaemon.recorder import Recorder, key_name


def record(*events, **kwargs):
    """Steps for events like (0.0, "down", "a") and (1.5, "click", 10, 20)."""
    now = [0.0]
    r = Recorder(clock=lambda: now[0])
    for when, kind, *what in events:
        now[0] = when
        {"click": r.click, "down": r.key_down, "up": r.key_up}[kind](*what)
    return r.steps(**kwargs)


def test_clicks_and_keys_keep_their_order_and_pauses():
    assert record(
        (5.0, "click", 10, 20), (5.5, "down", "esc"), (5.55, "up", "esc"), (6.0, "click", 300, 40),
    ) == ["move_to:10,20", "click:left", "wait:0.5", "tap:esc", "wait:0.45",
          "move_to:300,40", "click:left"]


def test_held_combination():
    assert record(
        (0, "down", "ctrl"), (0.1, "down", "c"), (0.15, "up", "c"), (0.2, "up", "ctrl"), pause=0,
    ) == ["press:ctrl", "tap:c", "release:ctrl"]


def test_long_pause_is_cut_but_not_while_a_key_is_held():
    assert record((0, "click", 1, 1), (60, "click", 500, 1))[2] == "wait:2"
    assert record(
        (0, "down", "w"), (1, "down", "space"), (1.05, "up", "space"), (10, "up", "w"),
    ) == ["press:w", "wait:1", "tap:space", "wait:8.95", "release:w"]


def test_long_hold_keeps_its_time():
    assert record((0, "down", "w"), (3, "up", "w")) == ["tap:w:3.00"]


@pytest.mark.parametrize("pause, between", [(0, []), (0.01, ["wait:0.01"])])
def test_fixed_pause(pause, between):
    steps = record((0, "click", 1, 1), (9, "click", 500, 1), pause=pause)
    assert steps == ["move_to:1,1", "click:left", *between, "move_to:500,1", "click:left"]


@pytest.mark.parametrize("second, steps", [
    ((0.2, "click", 12, 21), ["move_to:10,20", "click:left:2"]),
    ((0.2, "click", 60, 20), ["move_to:10,20", "click:left", "wait:0.2", "move_to:60,20", "click:left"]),
    ((0.8, "click", 10, 20), ["move_to:10,20", "click:left", "wait:0.8", "move_to:10,20", "click:left"]),
])
def test_double_click(second, steps):
    assert record((0, "click", 10, 20), second) == steps


def test_repeats_and_keys_held_from_before_are_ignored():
    assert record((0, "up", "enter"), (1, "down", "a"), (1.5, "down", "a"), (1.6, "up", "a")) == [
        "tap:a:0.60"]


def test_a_key_still_held_at_the_end_is_released():
    assert record((0, "down", "shift"), (1, "click", 5, 5), pause=0)[-1] == "release:shift"


def test_held_arrows_are_not_mouse_buttons():
    steps = record((0, "down", "left"), (1, "down", "a"), (1.1, "up", "a"), (2, "up", "left"), pause=0)
    assert steps == ["press:arrow_left", "tap:a", "release:arrow_left"]
    ctrl = MagicMock()
    PressAction("arrow_left").execute(ctrl)
    ctrl.keyboard.press.assert_called_once_with(ctrl.Key.left)
    ctrl.mouse.press.assert_not_called()


def test_emergency_kill_combo_is_left_out():
    steps = record(*((0, "down", k) for k in ("ctrl", "shift_r", "alt", "f12")), pause=0)
    assert not any("f12" in s for s in steps)


@pytest.mark.parametrize("key, expected", [
    (SimpleNamespace(name="shift_l"), "shift"),
    (SimpleNamespace(name="esc"), "esc"),
    (SimpleNamespace(vk=0x67, char=None), "7"),     # number pad
    (SimpleNamespace(vk=0x41, char="A"), "a"),
    (SimpleNamespace(vk=1, char=":"), None),        # would break the step format
    (SimpleNamespace(vk=1, char=None), None),
    (None, None),
])
def test_key_names(key, expected):
    assert key_name(key, canonical=lambda k: k) == expected


# ---------------------------------------------------------------------------
# keydaemon capture
# ---------------------------------------------------------------------------

@pytest.fixture
def capture(tmp_path, monkeypatch):
    """Run `capture mine` while these keys are pressed, one after the other."""
    monkeypatch.setattr(cli, "macro_path", lambda name: tmp_path / f"{name}.toml")
    monkeypatch.setattr(loader, "macro_path", lambda name: tmp_path / f"{name}.toml")
    pressed = []

    def keyboard(on_press, on_release):
        def join():
            for name in pressed:
                key = SimpleNamespace(name=name) if len(name) > 1 else SimpleNamespace(char=name)
                if on_press(key) is False:
                    return
                on_release(key)
            pytest.fail("the recording never ended")

        listener = MagicMock(canonical=lambda k: k)
        listener.join = join
        return listener

    monkeypatch.setattr("pynput.keyboard.Listener", keyboard)

    def run(*args, keys):
        pressed[:] = keys
        return CliRunner().invoke(cli.main, ["capture", "mine", *args])
    return run


def test_keys_are_recorded_only_when_asked(capture, tmp_path):
    result = capture(keys=["a", "b", "esc"])
    assert "Nothing recorded" in result.output
    assert not (tmp_path / "mine.toml").exists()


def test_capture_keys_saves_a_macro_that_loads(capture):
    result = capture("--keys", "--pause", "0", keys=["esc", '"', "\\", ";", "f10"])
    assert result.exit_code == 0, result.output
    assert "passwords" in result.output
    assert [a.key for a in loader.load_macro("mine").actions] == ["esc", '"', "\\", ";"]


def test_stop_key_can_be_changed(capture):
    result = capture("--keys", "--stop-key", "F12", keys=["f10", "f12"])
    assert result.exit_code == 0, result.output
    assert [a.key for a in loader.load_macro("mine").actions] == ["f10"]


@pytest.mark.parametrize("args", [
    ["--color", "--keys"], ["--color", "--pause", "0"], ["--pause", "-1"], ["--stop-key", "nope"],
])
def test_bad_options_are_refused(capture, monkeypatch, args):
    monkeypatch.setattr("pynput.keyboard.Key", SimpleNamespace(esc=1))
    assert capture(*args, keys=["esc"]).exit_code == 2


def test_capture_asks_for_a_missing_name(capture, monkeypatch, tmp_path):
    capture("--keys", keys=["a", "f10"])  # sets the keys
    (tmp_path / "mine.toml").unlink()
    result = CliRunner().invoke(cli.main, ["capture", "--keys"], input="mine\n")
    assert result.exit_code == 0, result.output
    assert "Name for this macro" in result.output
    assert "keydaemon run mine, then press F6" in result.output
    assert len(loader.load_macro("mine").actions) == 1
