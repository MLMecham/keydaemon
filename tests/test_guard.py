"""The emergency kill combo must be unreachable from any macro definition."""
import pytest

from keydaemon.actions import (
    ClickAction,
    IfColorAction,
    KillAllAction,
    PressAction,
    ReleaseAction,
    SelfStopAction,
    TapAction,
)
from keydaemon.builder import MacroBuilder
from keydaemon.guard import KillKeyError, ensure_kill_key_unreachable


def test_normal_macro_passes():
    ensure_kill_key_unreachable(
        [TapAction(key="space"), ClickAction()],
        hotkey="f6",
        exit_key="f8",
    )


def test_hotkey_binding_of_kill_combo_rejected():
    with pytest.raises(KillKeyError):
        ensure_kill_key_unreachable([], hotkey="<ctrl>+<shift>+<alt>+<f12>")


def test_exit_key_binding_of_kill_combo_rejected():
    with pytest.raises(KillKeyError):
        ensure_kill_key_unreachable([], exit_key="ctrl+shift+alt+f12")


def test_left_right_modifier_variants_rejected():
    with pytest.raises(KillKeyError):
        ensure_kill_key_unreachable([], hotkey="<ctrl_l>+<shift_r>+<alt_gr>+<f12>")


def test_synthesizing_combo_via_presses_rejected():
    actions = [
        PressAction(key="ctrl"),
        PressAction(key="shift"),
        PressAction(key="alt"),
        PressAction(key="f12"),
    ]
    with pytest.raises(KillKeyError):
        ensure_kill_key_unreachable(actions)


def test_tap_while_modifiers_held_rejected():
    actions = [
        PressAction(key="ctrl_l"),
        PressAction(key="shift"),
        PressAction(key="alt_r"),
        TapAction(key="f12"),
    ]
    with pytest.raises(KillKeyError):
        ensure_kill_key_unreachable(actions)


def test_release_breaks_the_combo():
    # Ctrl is released before f12 — never all four down at once.
    actions = [
        PressAction(key="ctrl"),
        PressAction(key="shift"),
        PressAction(key="alt"),
        ReleaseAction(key="ctrl"),
        TapAction(key="f12"),
    ]
    ensure_kill_key_unreachable(actions)


def test_partial_combo_is_fine():
    ensure_kill_key_unreachable([PressAction(key="ctrl"), TapAction(key="f12"),
                                 ReleaseAction(key="ctrl")])
    ensure_kill_key_unreachable([TapAction(key="f12")], hotkey="f12")


def test_sanctioned_stop_actions_pass():
    ensure_kill_key_unreachable([SelfStopAction(), KillAllAction()])


# ---------------------------------------------------------------------------
# A combo built up over several passes of a loop
# ---------------------------------------------------------------------------

def _one_more_key_each_pass():
    """Each pass presses one key of the combo, whichever check is true."""
    chain = ()
    for action in (TapAction("f12"), PressAction("alt"), PressAction("shift"), PressAction("ctrl")):
        chain = (IfColorAction(
            0, 0, "#FFFFFF", then="tap:a", then_actions=(action,), otherwise_actions=chain,
        ),)
    return list(chain)


@pytest.mark.parametrize("repeat_times, allowed", [(1, True), (3, True), (4, False), (-1, False)])
def test_combo_spread_over_passes(repeat_times, allowed):
    actions = _one_more_key_each_pass()
    if allowed:
        ensure_kill_key_unreachable(actions, repeat_times=repeat_times)
    else:
        with pytest.raises(KillKeyError):
            ensure_kill_key_unreachable(actions, repeat_times=repeat_times)


def test_looping_macro_that_lets_go_each_pass_is_fine():
    actions = [PressAction("ctrl"), PressAction("shift"), ReleaseAction("shift"), ReleaseAction("ctrl"),
               PressAction("alt"), TapAction("f12"), ReleaseAction("alt")]
    ensure_kill_key_unreachable(actions, repeat_times=-1)


@pytest.mark.parametrize("builder", [
    lambda: MacroBuilder().loop(), lambda: MacroBuilder().expand("///go"),
])
def test_builders_and_text_triggers_count_as_repeating(builder):
    macro = builder().tap("f12").press("ctrl").press("shift").press("alt")
    with pytest.raises(KillKeyError):
        macro.run()


@pytest.mark.parametrize("press, release, allowed", [
    ("shift_l", "shift_r", False),  # the left one is still down
    ("shift_r", "shift", False),
    ("shift_l", "shift", True),     # two names for the same key
    ("shift", "shift_l", True),
])
def test_left_and_right_keys_are_separate(press, release, allowed):
    actions = [PressAction("ctrl"), PressAction("alt_gr"), PressAction(press), ReleaseAction(release),
               TapAction("f12")]
    if allowed:
        ensure_kill_key_unreachable(actions)
    else:
        with pytest.raises(KillKeyError):
            ensure_kill_key_unreachable(actions)


def test_nothing_after_stop_self_counts():
    actions = [TapAction("f12"), PressAction("ctrl"), PressAction("shift"), PressAction("alt"), SelfStopAction()]
    ensure_kill_key_unreachable(actions, repeat_times=-1)
