import sys
import threading
import time
import types
from unittest.mock import MagicMock, patch

import pytest

from keydaemon.runner import (
    HotkeyRunner,
    Runner,
    _ALL_RUNNERS,
    make_runner,
    stop_all_runners,
)


# ---------------------------------------------------------------------------
# Runner lifecycle base — the no-runaway-threads guarantees
# ---------------------------------------------------------------------------

class _RecordingRunner(Runner):
    """Minimal Runner that logs the order its teardown fires."""

    def __init__(self, log, name):
        super().__init__()
        self._log = log
        self._name = name
        self._alive = True

    def _stop_self(self):
        self._log.append(self._name)
        self._alive = False

    @property
    def is_running(self):
        return self._alive


def test_runner_auto_registers_in_backstop():
    r = _RecordingRunner([], "r")
    assert r in _ALL_RUNNERS


def test_stop_is_idempotent():
    log = []
    r = _RecordingRunner(log, "r")
    r.stop()
    r.stop()
    r.stop()
    assert log == ["r"]  # _stop_self runs exactly once no matter how often stop() is called


def test_stop_cascades_children_before_parent():
    log = []
    parent = _RecordingRunner(log, "parent")
    parent.add_child(_RecordingRunner(log, "child_a"))
    parent.add_child(_RecordingRunner(log, "child_b"))
    parent.stop()
    assert log[-1] == "parent"
    assert set(log[:-1]) == {"child_a", "child_b"}  # both children torn down first


def test_stop_all_runners_sweeps_an_orphan():
    log = []
    # Owned by no profile, no parent. Keep the reference: the registry is weak.
    _orphan = _RecordingRunner(log, "orphan")
    stop_all_runners()
    assert "orphan" in log


def test_release_all_inputs_injects_nothing_when_no_button_held():
    # The autoclicker bug: a stop must not synthesize button-up events when
    # nothing is held, or a stray right-up pops the Ruffle context menu.
    from keydaemon import runner
    from keydaemon.actions import _held_mouse_buttons, _held_lock

    with _held_lock:
        _held_mouse_buttons.clear()
    with patch("pynput.mouse.Controller") as MockController:
        runner._release_all_inputs()
        MockController.assert_not_called()  # no controller built => no events sent


def test_release_all_inputs_releases_only_held_button():
    from keydaemon import runner
    from keydaemon.actions import _held_mouse_buttons, _held_lock

    with _held_lock:
        _held_mouse_buttons.clear()
        _held_mouse_buttons["left"] = {object()}
    runner._release_all_inputs()
    assert "left" not in _held_mouse_buttons  # released and cleared


def test_profile_stop_all_triggers_backstop_sweep():
    from keydaemon import profile

    log = []
    _r = _RecordingRunner(log, "swept")  # keep the reference: the registry is weak
    profile.stop_all()
    assert "swept" in log


def _hotkey(mode="toggle"):
    return HotkeyRunner(
        hotkey="f6", actions=[], interval=0.1, repeat_times=-1, jitter=0.0, mode=mode
    )


def test_invalid_mode_rejected():
    with pytest.raises(ValueError, match="Unknown hotkey mode"):
        HotkeyRunner(hotkey="f6", actions=[], interval=None, repeat_times=1, jitter=0.0, mode="bogus")


@patch("keydaemon.runner.DaemonRunner")
def test_toggle_first_press_starts_child(MockDR):
    hr = _hotkey()
    hr._on_activate()
    MockDR.return_value.start.assert_called_once()
    assert hr._child is MockDR.return_value


@patch("keydaemon.runner.DaemonRunner")
def test_toggle_second_press_stops_child(MockDR):
    MockDR.return_value.is_running = True
    hr = _hotkey()
    hr._on_activate()  # start
    hr._on_activate()  # running -> stop
    MockDR.return_value.stop.assert_called_once()
    assert hr._child is None


@patch("keydaemon.runner.DaemonRunner")
def test_toggle_builds_fresh_child_each_start(MockDR):
    # DaemonRunner can't be restarted, so each toggle-on must construct a new one.
    MockDR.return_value.is_running = True
    hr = _hotkey()
    hr._on_activate()  # start (build #1)
    hr._on_activate()  # stop
    MockDR.return_value.is_running = False  # now reports stopped
    hr._on_activate()  # start (build #2)
    assert MockDR.call_count == 2


@patch("keydaemon.runner.DaemonRunner")
def test_once_mode_fires_when_idle(MockDR):
    MockDR.return_value.is_running = False
    hr = _hotkey(mode="once")
    hr._on_activate()
    MockDR.return_value.start.assert_called_once()


@patch("keydaemon.runner.DaemonRunner")
def test_once_mode_ignores_press_while_running(MockDR):
    MockDR.return_value.is_running = True
    hr = _hotkey(mode="once")
    hr._on_activate()  # starts
    hr._on_activate()  # still running -> ignored, no stacking
    assert MockDR.call_count == 1


@patch("keydaemon.runner.DaemonRunner")
def test_stop_cascades_to_child_and_listener(MockDR):
    MockDR.return_value.is_running = True
    hr = _hotkey()
    hr._on_activate()  # start a child
    hr._listener = MagicMock()
    hr.stop()
    MockDR.return_value.stop.assert_called_once()
    hr._listener.stop.assert_called_once()
    assert hr._stopped is True


@patch("keydaemon.runner.DaemonRunner")
def test_activate_noop_after_stop(MockDR):
    hr = _hotkey()
    hr._listener = MagicMock()
    hr.stop()
    hr._on_activate()  # should do nothing once stopped
    MockDR.assert_not_called()


def test_start_normalizes_function_key():
    from pynput import keyboard  # MagicMock from conftest

    keyboard.GlobalHotKeys.reset_mock()
    hr = _hotkey()
    hr.start()
    registered = keyboard.GlobalHotKeys.call_args.args[0]
    assert "<f6>" in registered


def test_start_leaves_single_char_unwrapped():
    from pynput import keyboard

    keyboard.GlobalHotKeys.reset_mock()
    hr = HotkeyRunner(hotkey="a", actions=[], interval=None, repeat_times=1, jitter=0.0)
    hr.start()
    registered = keyboard.GlobalHotKeys.call_args.args[0]
    assert "a" in registered


# ---------------------------------------------------------------------------
# make_runner factory
# ---------------------------------------------------------------------------

class _FakeLoaded:
    def __init__(self, **kw):
        self.trigger_type = kw.get("trigger_type", "loop")
        self.actions = kw.get("actions", [])
        self.interval = kw.get("interval")
        self.repeat_times = kw.get("repeat_times", 1)
        self.jitter = kw.get("jitter", 0.0)
        self.expand_pattern = kw.get("expand_pattern")
        self.expand_replace = kw.get("expand_replace")
        self.hotkey = kw.get("hotkey")
        self.hotkey_mode = kw.get("hotkey_mode", "toggle")


def test_make_runner_builds_hotkey_runner():
    r = make_runner(_FakeLoaded(trigger_type="manual", hotkey="f6"))
    assert isinstance(r, HotkeyRunner)


def test_make_runner_builds_daemon_runner_without_hotkey():
    from keydaemon.runner import DaemonRunner

    r = make_runner(_FakeLoaded(trigger_type="loop"))
    assert isinstance(r, DaemonRunner)


def test_make_runner_builds_expand_runner():
    from keydaemon.runner import ExpandRunner

    r = make_runner(_FakeLoaded(trigger_type="expand", expand_pattern="///x", expand_replace="y"))
    assert isinstance(r, ExpandRunner)


# ---------------------------------------------------------------------------
# stop:self / stop:all tear the runner down properly (not just the loop)
# ---------------------------------------------------------------------------

def test_self_stop_action_stops_runner_and_releases_inputs():
    from keydaemon import actions as actions_mod
    from keydaemon.actions import PressAction, SelfStopAction
    from keydaemon.runner import DaemonRunner

    r = DaemonRunner(
        actions=[PressAction(key="left"), SelfStopAction()],
        interval=0.01,
        repeat_times=-1,  # would loop forever without the stop:self
    )
    r.start()
    r.join(timeout=2)
    assert not r.is_running
    assert r._stopped  # full runner stop, not just a dead thread
    with actions_mod._held_lock:
        assert actions_mod._held_mouse_buttons == {}  # held button was released


def test_finite_run_auto_stops_runner():
    from keydaemon.actions import WaitAction
    from keydaemon.runner import DaemonRunner

    r = DaemonRunner(actions=[WaitAction(seconds=0)], interval=None, repeat_times=1)
    r.start()
    r.join(timeout=2)
    assert r._stopped  # natural completion also runs the teardown path


def test_release_all_inputs_injects_nothing_when_no_key_held():
    from keydaemon import runner
    from keydaemon.actions import _held_keys, _held_lock

    with _held_lock:
        _held_keys.clear()
    with patch("pynput.keyboard.Controller") as MockController:
        runner._release_all_inputs()
        MockController.assert_not_called()  # no controller built => no events sent


def test_release_all_inputs_releases_only_held_key():
    from keydaemon import runner
    from keydaemon.actions import _held_keys, _held_lock

    with _held_lock:
        _held_keys.clear()
        _held_keys["shift"] = {object()}
    with patch("pynput.keyboard.Controller") as MockController:
        runner._release_all_inputs()
        MockController.return_value.release.assert_called_once()
    with _held_lock:
        assert _held_keys == {}  # released and cleared


def test_stop_releases_held_keyboard_key():
    # The stuck-shift bug: press("shift") then stop must release shift.
    from keydaemon import actions as actions_mod
    from keydaemon.actions import PressAction, WaitAction
    from keydaemon.runner import DaemonRunner

    with actions_mod._held_lock:
        actions_mod._held_keys.clear()
    r = DaemonRunner(
        actions=[PressAction(key="shift"), WaitAction(seconds=5)],
        interval=None,
        repeat_times=1,
    )
    r.start()
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        with actions_mod._held_lock:
            if "shift" in actions_mod._held_keys:
                break
        time.sleep(0.01)
    r.stop()
    with actions_mod._held_lock:
        assert actions_mod._held_keys == {}  # shift released on stop


@pytest.fixture
def keys(monkeypatch):
    """What keydaemon has pressed and not let go of, across every controller."""
    from keydaemon import actions, runner

    down = set()

    def controller():
        ctrl = MagicMock()
        ctrl.Key = ctrl.Button = object()  # nothing is a named key
        ctrl.keyboard.press.side_effect = down.add
        ctrl.keyboard.release.side_effect = down.discard
        return ctrl

    monkeypatch.setattr(runner, "_make_controller", controller)
    monkeypatch.setattr("pynput.keyboard.Key", types.SimpleNamespace(backspace="backspace"))
    monkeypatch.setattr("pynput.keyboard.Controller", lambda: controller().keyboard)
    actions._held_keys.clear()
    yield down
    actions._held_keys.clear()


def _holding(*names):
    """A started macro that presses `names` and then idles."""
    from keydaemon.actions import PressAction, WaitAction
    from keydaemon.runner import DaemonRunner

    armed = threading.Event()
    ready = MagicMock()
    ready.execute.side_effect = lambda *a: armed.set()
    r = DaemonRunner([*(PressAction(key=n) for n in names), ready, WaitAction(0)],
                     interval=60, repeat_times=-1)
    r.start()
    assert armed.wait(2)
    return r


def test_stopping_one_macro_leaves_the_others_keys_down(keys):
    clicker, walker = _holding("x"), _holding("w")
    clicker.stop()
    assert keys == {"w"}
    walker.stop()
    assert keys == set()


def test_shared_key_goes_up_with_its_last_holder(keys):
    first, second = _holding("w"), _holding("w")
    first.stop()
    assert keys == {"w"}
    second.stop()
    assert keys == set()


def test_stop_all_releases_every_macros_keys(keys):
    _runners = [_holding("x"), _holding("w")]  # keep references: the registry is weak
    stop_all_runners()
    assert keys == set()


def test_press_landing_after_the_stop_is_released(keys):
    from keydaemon.actions import PressAction
    from keydaemon.runner import DaemonRunner

    class StoppedJustBeforePressing:
        def execute(self, ctrl, stop_requested):
            r.stop()
            PressAction(key="w").execute(ctrl)

    r = DaemonRunner([StoppedJustBeforePressing()], interval=None, repeat_times=1)
    r.start()
    r.join(2)
    assert keys == set()


def test_expand_macro_releases_what_it_holds_on_stop(keys):
    from keydaemon.actions import PressAction
    from keydaemon.runner import ExpandRunner

    r = ExpandRunner(pattern="z", actions=[PressAction(key="w")])
    sys.modules["pynput.keyboard"].Listener.reset_mock()
    r.start()
    on_press = sys.modules["pynput.keyboard"].Listener.call_args.kwargs["on_press"]
    on_press(types.SimpleNamespace(char="z"))
    _settle(r)
    assert keys == {"w"}
    r.stop()
    assert keys == set()


# ---------------------------------------------------------------------------
# ExpandRunner matching — the bank, the rolling buffer, the erase-and-replace
# ---------------------------------------------------------------------------

def _settle(runner):
    """Wait until an ExpandRunner has dealt with everything typed so far."""
    handled = threading.Event()
    real_fire = runner._fire
    # An empty pattern marks the end of the queue; real matches before it still fire.
    runner._fire = lambda pattern, *a: real_fire(pattern, *a) if pattern else handled.set()
    runner._matches.put("")
    assert handled.wait(2)
    runner._fire = real_fire
    if runner._action_thread is not None:
        runner._action_thread.join(2)


def _arm(runner):
    """Start an ExpandRunner against mocked pynput; return (typist, kb_mock)."""
    kbmod = sys.modules["pynput.keyboard"]
    kbmod.Controller.reset_mock()
    kbmod.Listener.reset_mock()
    runner.start()
    on_press = kbmod.Listener.call_args.kwargs["on_press"]
    kb = kbmod.Controller.return_value
    kb.reset_mock()

    def typist(text):
        for ch in text:
            on_press(types.SimpleNamespace(char=ch))
        _settle(runner)

    def special_key():
        on_press(types.SimpleNamespace())  # no .char -> non-character key

    return typist, special_key, kb


def test_expand_bank_matches_each_pattern():
    from keydaemon.runner import ExpandRunner

    r = ExpandRunner(expansions={"///a": "Hello", "///b": "cool dudes only"})
    typist, _, kb = _arm(r)

    typist("some text ///a")
    kb.type.assert_called_once_with("Hello")

    kb.reset_mock()
    typist("///b")
    kb.type.assert_called_once_with("cool dudes only")
    r.stop()


def test_expand_erases_the_trigger():
    from keydaemon.runner import ExpandRunner

    r = ExpandRunner(expansions={"///sig": "x"})
    typist, _, kb = _arm(r)
    typist("///sig")
    # one backspace press per trigger character
    assert kb.press.call_count == len("///sig")
    r.stop()


def test_special_key_resets_the_match():
    from keydaemon.runner import ExpandRunner

    r = ExpandRunner(expansions={"///a": "Hello"})
    typist, special_key, kb = _arm(r)
    typist("///")
    special_key()      # e.g. an arrow key mid-pattern
    typist("a")
    kb.type.assert_not_called()
    r.stop()


def test_expand_action_pattern_fires_actions():
    from unittest.mock import MagicMock
    from keydaemon.runner import ExpandRunner

    action = MagicMock()
    r = ExpandRunner(pattern="///go", actions=[action])
    typist, _, kb = _arm(r)
    typist("///go")
    action.execute.assert_called_once()
    kb.type.assert_not_called()  # actions, not replacement text
    r.stop()


def test_expand_requires_something_to_do():
    from keydaemon.runner import ExpandRunner

    with pytest.raises(ValueError, match="requires expansions"):
        ExpandRunner(pattern="///x")  # pattern but no replace and no actions


class _Blocking:
    """An action that runs until told to finish."""

    def __init__(self):
        self.started, self.finish, self.runs = threading.Event(), threading.Event(), 0

    def execute(self, ctrl, stop_requested):
        self.runs += 1
        self.started.set()
        self.finish.wait(5)


def _press_keys(text):
    """Type into the listener like the OS would, without waiting for the result."""
    on_press = sys.modules["pynput.keyboard"].Listener.call_args.kwargs["on_press"]
    for ch in text:
        on_press(types.SimpleNamespace(char=ch))


def test_running_actions_do_not_block_the_listener_or_other_expansions():
    from keydaemon.runner import ExpandRunner

    action = _Blocking()
    r = ExpandRunner(pattern="//go", actions=[action], expansions={"//a": "Hello"})
    _, _, kb = _arm(r)
    typed = threading.Event()
    kb.type.side_effect = lambda text: typed.set()
    try:
        _press_keys("//go")  # would hang here if the actions ran on this thread
        assert action.started.wait(2)
        assert not action.finish.is_set()
        _press_keys("//a")
        assert typed.wait(2)  # expanded while the actions are still going
        kb.type.assert_called_once_with("Hello")
    finally:
        action.finish.set()
        kb.type.side_effect = None
        r.stop()


def test_retyping_a_trigger_while_it_runs_does_not_stack():
    from keydaemon.runner import ExpandRunner

    action = _Blocking()
    r = ExpandRunner(pattern="//go", actions=[action], expansions={"//a": "Hello"})
    typist, _, kb = _arm(r)
    try:
        _press_keys("//go")
        assert action.started.wait(2)
        erased = kb.press.call_count
        _press_keys("//go")
        action_thread = r._action_thread
        _press_keys("//a")  # handled after the retyped trigger
        deadline = time.monotonic() + 2
        while not kb.type.called and time.monotonic() < deadline:
            time.sleep(0.01)
        assert action.runs == 1
        assert kb.press.call_count == erased + len("//a")  # the retyped //go was left alone
        action.finish.set()
        action_thread.join(2)
        typist("//go")
        assert action.runs == 2  # free to fire again once finished
    finally:
        action.finish.set()
        r.stop()


def test_failed_expansion_does_not_disarm_the_rest(capsys):
    from keydaemon.runner import ExpandRunner

    r = ExpandRunner(expansions={"//a": "bad", "//b": "good"})
    typist, _, kb = _arm(r)
    kb.type.side_effect = [RuntimeError("cannot type that"), None]
    try:
        typist("//a")
        typist("//b")
        assert [c.args[0] for c in kb.type.call_args_list] == ["bad", "good"]
        assert "cannot type that" in capsys.readouterr().err
    finally:
        kb.type.side_effect = None
        r.stop()


def test_stop_self_in_an_action_trigger_stops_the_runner():
    from keydaemon.actions import SelfStopAction
    from keydaemon.runner import ExpandRunner

    after = MagicMock()
    r = ExpandRunner(pattern="//q", actions=[SelfStopAction(), after])
    _arm(r)
    _press_keys("//q")
    deadline = time.monotonic() + 2
    while not r._stopped and time.monotonic() < deadline:
        time.sleep(0.01)
    assert r._stopped
    r._action_thread.join(2)
    after.execute.assert_not_called()


def test_stop_ends_the_worker_thread():
    from keydaemon.runner import MACRO_THREAD_PREFIX, ExpandRunner

    r = ExpandRunner(expansions={"//a": "Hello"})
    _arm(r)
    name = f"{MACRO_THREAD_PREFIX}{r.token[:8]}-expand"
    (worker,) = [t for t in threading.enumerate() if t.name == name]
    r.stop()
    worker.join(2)
    assert not worker.is_alive()


def _hotkey_runs(actions):
    """A hotkey runner that isn't listening, and what it reports about its runs."""
    from keydaemon.runner import HotkeyRunner

    told = []
    r = HotkeyRunner("f6", actions, interval=None, repeat_times=1)
    r.on_run = told.append
    return r, told


def test_hotkey_macro_reports_every_run():
    from keydaemon.actions import WaitAction

    r, told = _hotkey_runs([WaitAction(0)])
    for _ in range(2):
        r._on_activate()
        r._child.join(timeout=2)
    assert told == ["started", "finished"] * 2


def test_hotkey_macro_reports_being_stopped():
    from keydaemon.actions import WaitAction

    r, told = _hotkey_runs([WaitAction(30)])
    r._on_activate()
    child = r._child
    r._on_activate()  # the same key stops it
    child.join(timeout=2)
    assert told == ["started", "stopped"]


def test_a_broken_report_does_not_stop_the_macro(capsys):
    r, _ = _hotkey_runs([MagicMock()])
    r.on_run = MagicMock(side_effect=OSError)
    r._on_activate()
    r._child.join(timeout=2)
    r._actions[0].execute.assert_called_once()


def test_profile_says_which_macro_ran(tmp_path, monkeypatch):
    from keydaemon import loader
    from keydaemon.profile import build_profile

    monkeypatch.setattr(loader, "macro_path", lambda name: tmp_path / f"{name}.toml")
    (tmp_path / "one.toml").write_text(
        '[trigger]\nhotkey = "f6"\n[actions]\nsequence = ["wait:0"]\n')
    (tmp_path / "team.toml").write_text('[meta]\ntype = "profile"\n[macros]\nrun = ["one"]\n')
    told = []
    p, _ = build_profile("team", on_run=lambda *args: told.append(args))
    p._runners[0]._on_activate()
    p._runners[0]._child.join(timeout=2)
    assert told == [("one", "started"), ("one", "finished")]
