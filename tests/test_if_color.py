"""if_color end to end: parsing, resolving, running, guarding, and saving."""
from unittest.mock import MagicMock, patch

import pytest

from keydaemon import export, loader
from keydaemon.actions import IfColorAction, KillAllAction, TapAction, _SelfStop
from keydaemon.builder import MacroBuilder
from keydaemon.guard import KillKeyError, ensure_kill_key_unreachable
from keydaemon.scheduler import run_scheduled


@pytest.fixture
def macros(tmp_path, monkeypatch):
    monkeypatch.setattr(loader, "macro_path", lambda name: tmp_path / f"{name}.toml")

    def write(**files):
        for name, sequence in files.items():
            (tmp_path / f"{name}.toml").write_text(
                f"[actions]\nsequence = {sequence!r}\n", encoding="utf-8"
            )
    return write


def _run(actions, matches):
    """Run one pass and return the keys that were pressed."""
    ctrl = MagicMock()
    ctrl.Key = object()  # no named keys: every key stays a plain string
    with (
        patch("keydaemon.screen.color_matches", return_value=matches) as read,
        patch("keydaemon.actions.time.sleep"),
    ):
        run_scheduled(actions, None, 1, 0.0, ctrl, lambda: False)
    assert read.call_count == 1
    return [c.args[0] for c in ctrl.keyboard.press.call_args_list]


@pytest.mark.parametrize("matches, keys", [(True, ["h", "z"]), (False, ["a", "z"])])
def test_runs_matching_branch_then_continues(macros, matches, keys):
    macros(
        main=["if_color:1,2:#FF0000:then=heal:else=attack", "tap:z"],
        heal=["tap:h"], attack=["tap:a"],
    )
    assert _run(loader.load_macro("main").actions, matches) == keys


@pytest.mark.parametrize("branch, matches", [("then=heal", False), ("else=heal", True)])
def test_missing_side_does_nothing(macros, branch, matches):
    macros(main=[f"if_color:1,2:#FF0000:{branch}"], heal=["tap:h"])
    actions = loader.load_macro("main").actions
    assert _run(actions, matches) == []
    assert _run(actions, not matches) == ["h"]


@pytest.mark.parametrize("raw", [
    "if_color:1,2:#FF0000",
    "if_color:1,2:#FF0000:heal",
    "if_color:1,2:#FF0000:then=",
    "if_color:1,2:#FF0000:then=heal:then=heal",
    "if_color:1,2:#FF0000:otherwise=heal",
    "if_color:1,2:#NOPE:then=heal",
])
def test_malformed_rejected_at_load(macros, raw):
    macros(main=[raw], heal=["tap:h"])
    with pytest.raises(ValueError):
        loader.load_macro("main")


def test_missing_branch_macro_rejected_at_load(macros):
    macros(main=["if_color:1,2:#FF0000:then=heal:else=ghost"], heal=["tap:h"])
    with pytest.raises(FileNotFoundError):
        loader.load_macro("main")


def test_cycle_through_branch_rejected(macros):
    macros(main=["if_color:1,2:#FF0000:then=heal"], heal=["do:main"])
    with pytest.raises(ValueError, match="Circular"):
        loader.load_macro("main")


def test_builder_branches_resolve_and_nest(macros):
    macros(heal=["if_color:3,4:#00FF00:else=potion"], potion=["tap:p"])
    builder = MacroBuilder().if_color(1, 2, "#FF0000", then="heal")
    (action,) = loader.resolve_do_actions(builder._actions)
    (nested,) = action.then_actions
    assert nested.otherwise_actions == (TapAction(key="p"),)
    assert action.otherwise_actions == ()


def test_unresolved_refuses_to_run():
    with pytest.raises(RuntimeError, match="Unresolved"):
        IfColorAction(1, 2, "#FF0000", then="heal").execute(MagicMock())


def test_stop_all_in_branch_ends_the_macro(macros):
    macros(main=["if_color:1,2:#FF0000:then=bail", "tap:z"], bail=["stop:all"])
    actions = loader.load_macro("main").actions
    assert actions[0].then_actions == (KillAllAction(),)
    with patch("keydaemon.profile.stop_all") as stop_all:
        assert _run(actions, True) == []
    stop_all.assert_called_once()


def test_self_stop_propagates_out_of_branch(macros):
    macros(main=["if_color:1,2:#FF0000:then=quit"], quit=["stop:self"])
    (action,) = loader.load_macro("main").actions
    with patch("keydaemon.screen.color_matches", return_value=True), pytest.raises(_SelfStop):
        action.execute(MagicMock())


def test_stop_request_halts_mid_branch():
    first, second = MagicMock(), MagicMock()
    action = IfColorAction(
        1, 2, "#FF0000", then="x", then_actions=(first, second), otherwise_actions=()
    )
    with patch("keydaemon.screen.color_matches", return_value=True):
        action.execute(MagicMock(), lambda: first.execute.called)
    first.execute.assert_called_once()
    second.execute.assert_not_called()


@pytest.mark.parametrize("side", ["then", "else"])
def test_kill_combo_through_either_branch_rejected(macros, side):
    macros(
        main=["press:ctrl", f"if_color:1,2:#FF0000:{side}=mods", "tap:f12"],
        mods=["press:shift", "press:alt"],
    )
    with pytest.raises(KillKeyError):
        loader.load_macro("main")


def test_guard_does_not_mix_exclusive_branches(macros):
    # No single path holds all four keys, so this is allowed.
    macros(
        main=["press:ctrl", "if_color:1,2:#FF0000:then=one:else=two", "tap:f12"],
        one=["press:shift"], two=["press:alt"],
    )
    loader.load_macro("main")


def test_guard_handles_many_branches(macros):
    macros(main=["if_color:1,2:#FF0000:then=one:else=two"] * 200, one=["press:shift"],
           two=["release:shift"])
    ensure_kill_key_unreachable(loader.load_macro("main").actions)


@pytest.mark.parametrize("sides", [
    {"then": "heal", "otherwise": "attack"}, {"then": "heal"}, {"otherwise": "attack"},
])
def test_saved_form_loads_back_the_same(macros, tmp_path, sides):
    macros(heal=["tap:h"], attack=["tap:a"])
    builder = MacroBuilder().if_color(1, 2, "#FF0000", **sides)
    (tmp_path / "main.toml").write_text(export.builder_to_toml(builder, "main"), encoding="utf-8")
    assert loader.load_macro("main").actions == loader.resolve_do_actions(builder._actions)


def test_custom_tolerance_cannot_be_saved():
    builder = MacroBuilder().if_color(1, 2, "#FF0000", then="heal", tolerance=30)
    with pytest.raises(ValueError, match="tolerance"):
        export.builder_to_toml(builder, "main")
