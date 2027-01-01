"""Admin windows: releases that get blocked, keys pynput forgets to let go of, and
the emergency kill combo. Focus is faked, and no test sends input."""
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from keydaemon import _windows, actions, cli, profile, runner
from keydaemon._types import GLOBAL_KILL_KEY
from keydaemon.actions import PressAction, ReleaseAction, TapAction

only_windows = pytest.mark.skipif(sys.platform != "win32", reason="needs Windows")


@pytest.fixture
def focus(monkeypatch):
    """Set focus.now to choose the focused window. Ends any repeat thread afterwards."""
    state = SimpleNamespace(now="normal")
    monkeypatch.setattr(_windows, "focused_window", lambda: state.now)
    monkeypatch.setattr(_windows, "_POLL", 0.01)
    yield state
    state.now = "normal"
    _settle()


@pytest.fixture
def released(monkeypatch):
    """What gets let go of a second time, without touching the real keyboard."""
    again = []
    monkeypatch.setattr(
        _windows, "_release_if_stuck", lambda name, mouse: again.append((name, mouse))
    )
    return again


def _settle():
    deadline = time.monotonic() + 2
    while _windows._repeater is not None and time.monotonic() < deadline:
        time.sleep(0.005)
    assert _windows._repeater is None


def test_normal_release_is_not_repeated(focus, released):
    TapAction("a", duration=0).execute(MagicMock())
    ReleaseAction("shift").execute(MagicMock())
    assert not _windows.unsure_releases()
    assert released == []


@pytest.mark.parametrize("step, expected", [
    (ReleaseAction("shift"), ("shift", False)),
    (ReleaseAction("left"), ("left", True)),    # the mouse button
])
def test_release_in_admin_window_is_repeated_once_back(focus, released, step, expected):
    focus.now = "admin"
    step.execute(MagicMock())
    time.sleep(0.05)
    assert released == []  # pointless while it would be blocked
    focus.now = "none"     # e.g. the lock screen
    time.sleep(0.05)
    assert released == []
    focus.now = "normal"
    _settle()
    assert released == [expected]


def test_tap_caught_by_an_admin_window_is_repeated(focus, released):
    ctrl = MagicMock()
    ctrl.keyboard.press.side_effect = lambda key: setattr(focus, "now", "admin")
    TapAction("left", duration=0).execute(ctrl)
    focus.now = "normal"
    _settle()
    assert released == [("left", False)]  # the arrow key, not the mouse button


def test_tap_that_never_landed_is_not_repeated(focus, released):
    focus.now = "admin"
    TapAction("a", duration=0).execute(MagicMock())
    assert not _windows.unsure_releases()


def test_stopping_a_macro_in_an_admin_window_repeats_its_releases(focus, released):
    ctrl = MagicMock()
    PressAction("shift").execute(ctrl)
    focus.now = "admin"
    runner._release_all_inputs(ctrl)
    assert _windows.unsure_releases()
    focus.now = "normal"
    _settle()
    assert released == [("shift", False)]


def test_release_is_kept_if_the_admin_window_comes_back(focus, monkeypatch):
    tries = []

    def release(name, mouse):
        tries.append(name)
        focus.now = "admin" if len(tries) == 1 else "normal"  # blocked the first time

    monkeypatch.setattr(_windows, "_release_if_stuck", release)
    focus.now = "admin"
    ReleaseAction("shift").execute(MagicMock())
    focus.now = "normal"
    time.sleep(0.05)
    assert _windows.unsure_releases()
    focus.now = "normal"
    _settle()
    assert tries == ["shift", "shift"]


@pytest.mark.parametrize("down, held_again, expected", [
    (True, False, 1),
    (False, False, 0),  # it did get through: a second one could open a menu somewhere
    (True, True, 0),    # another macro is holding it now
])
def test_only_a_stuck_key_is_released(monkeypatch, down, held_again, expected):
    keyboard = MagicMock()
    monkeypatch.setattr("pynput.keyboard.Controller", lambda: keyboard)
    monkeypatch.setattr(_windows, "_is_down", lambda vk: down)
    monkeypatch.setattr(actions, "_held_keys", {"shift": {1}} if held_again else {})
    _windows._release_if_stuck("shift", mouse=False)
    assert keyboard.release.call_count == expected


def test_cli_says_when_a_key_might_still_be_down(focus, released, capsys):
    focus.now = "admin"
    ReleaseAction("shift").execute(MagicMock())
    cli._shut_down(MagicMock(is_running=False))
    assert "Click a normal window" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# Kill combo
# ---------------------------------------------------------------------------

def test_windows_is_asked_for_the_same_kill_combo():
    assert GLOBAL_KILL_KEY == "<ctrl>+<shift>+<alt>+<f12>"
    assert (_windows._KILL_MODIFIERS & 0xF, _windows._KILL_VK) == (1 | 2 | 4, 0x7B)


def test_every_profile_listens_for_the_kill_combo(monkeypatch):
    listening = []
    monkeypatch.setattr(_windows, "listen_for_kill_combo", listening.append)
    fake = MagicMock(is_running=True)
    p = profile.Profile()
    p.add_runner(fake)
    p.start()
    listening[0]()
    assert p.stopped_by == "kill_key"
    fake.stop.assert_called()


def _fake_kill_api(event, wakes):
    """An api whose waits return `wakes` in turn, then end the loop."""
    api = MagicMock()
    api.CreateEventW.return_value = event
    api.PeekMessageW.return_value = 0
    api.RegisterHotKey.side_effect = [0, 1]
    api.MsgWaitForMultipleObjects.side_effect = [*wakes, SystemExit]
    return api


@only_windows
@pytest.mark.parametrize("event, wakes, kills", [
    (5, [258, 258], 0),   # nothing but timeouts
    (5, [0], 1),          # another process signalled
    (None, [0], 0),       # no event to wait on, so 0 isn't a signal
])
def test_kill_loop_reacts_only_to_a_signal(monkeypatch, event, wakes, kills):
    api = _fake_kill_api(event, wakes)
    monkeypatch.setattr(_windows, "_api", lambda: api)
    monkeypatch.setattr(_windows, "_KILL_SPREAD", 0)
    on_kill = MagicMock()
    with pytest.raises(SystemExit):
        _windows._kill_loop(on_kill)
    assert on_kill.call_count == kills
    assert api.ResetEvent.call_count == kills  # or the next run would be killed at once
    assert api.RegisterHotKey.call_count == 2  # refused once, so it asked again


@only_windows
def test_one_signal_reaches_every_waiting_loop(monkeypatch):
    real = _windows._api()
    shared = SimpleNamespace(**vars(real))
    shared.RegisterHotKey = lambda *args: 1  # don't claim the real combo
    monkeypatch.setattr(_windows, "_api", lambda: shared)
    monkeypatch.setattr(_windows, "_KILL_SPREAD", 0.2)
    name = f"Local\\keydaemon-test-{time.monotonic_ns()}"
    heard = [threading.Event(), threading.Event()]
    for e in heard:
        threading.Thread(target=_windows._kill_loop, args=(e.set, name), daemon=True).start()
    time.sleep(0.2)
    assert not any(e.is_set() for e in heard)
    real.SetEvent(real.CreateEventW(None, True, False, name))
    assert all(e.wait(2) for e in heard)


# ---------------------------------------------------------------------------
# The real Windows calls, and pynput's internals. Nothing here sends input.
# ---------------------------------------------------------------------------

@only_windows
def test_integrity_levels():
    api = _windows._api()
    own = _windows._own_level()
    assert own >= 0x1000
    assert _windows._integrity_level(api, api.GetCurrentProcessId()) == own
    assert _windows._integrity_level(api, 4) == _windows._PROTECTED  # the System process
    assert _windows._integrity_level(api, 3) is None  # never a process


@only_windows
def test_pynput_forgets_keys_that_are_no_longer_down():
    # In a new process, because the tests replace pynput with a mock.
    code = """
from keydaemon import _windows
from pynput.keyboard import Key, KeyCode
fired = []
listener = _windows.hotkey_listener({"<ctrl>+<f12>": lambda: fired.append(1), "p": list})
combo, letter = listener._hotkeys
down = {Key.ctrl.value.vk}
_windows._is_down = lambda vk: vk in down
f12 = KeyCode.from_vk(Key.f12.value.vk)
combo.press(Key.ctrl); letter.press(KeyCode.from_char("p"))
listener._event_filter(0x0100, None)
assert combo._state == {Key.ctrl}, combo._state   # really held: kept
assert not letter._state, letter._state
down.clear()                                      # let go of in an admin window
listener._event_filter(0x0100, None)
combo.press(f12)
assert not fired, "F12 alone fired the combo"
"""
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
