"""if_color end to end: parsing, resolving, running, guarding, and saving."""
from unittest.mock import MagicMock, patch

import pytest

from keydaemon import export, loader
from keydaemon.actions import IfColorAction, KillAllAction, TapAction, TypeAction, _SelfStop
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
    "if_color:1,2:#FF0000:then=nope:h",                      # no such step
    "if_color:1,2:#FF0000:then=if_color:1,2:#FF0000:else=heal",  # nested without a macro
    "if_color:1,2:#FF0000:min=30%:then=heal",                # min needs an area
    "if_color:1,2,30x5:#FF0000:min=0%:then=heal",
    "if_color:1,2,30x5:#FF0000:min=101%:then=heal",
    "if_color:1,2,30x5:#FF0000:min=lots:then=heal",
    "if_color:1,2,30x5:#FF0000:min=30%",                     # nothing to run
    "if_color:1,2,0x5:#FF0000:then=heal",
    "if_color:1,2,30:#FF0000:then=heal",
    "if_color:1:#FF0000:then=heal",
    "if_color:1,2:#FF0000:tolerance=101:then=heal",
    "if_color:1,2:#FF0000:tolerance=:then=heal",
    "if_color:1,2:#FF0000:method=hues:then=heal",
    "wait_for_color:1,2:#NOPE",
    "wait_for_color:1,2:#FF0000:soon",
    "wait_for_color:1,2:#FF0000:30:timeout=30",
    "wait_for_color:1,2:#FF0000:every=0",
    "wait_for_color:1,2:#FF0000:often=2",
    "wait_for_color:1,2:#FF0000:min=5%",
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


def test_tolerance_and_method_are_read_and_saved(macros, tmp_path):
    macros(heal=["tap:h"], main=[
        "if_color:1,2:#FF0000:tolerance=0:method=hue:then=heal",
        "wait_for_color:1,2:#FF0000:method=Weighted:30:tolerance=7.5",
        "wait_for_color:1,2:#FF0000",
    ])
    actions = loader.load_macro("main").actions
    assert [(a.method, a.tolerance) for a in actions] == [
        ("hue", 0), ("weighted", 7.5), ("channel", None),
    ]
    builder = (
        MacroBuilder()
        .if_color(1, 2, "#FF0000", "heal", tolerance=0, method="hue")
        .wait_for_color(1, 2, "#FF0000", 30, 7.5, method="weighted")
        .wait_for_color(1, 2, "#FF0000")
    )
    (tmp_path / "again.toml").write_text(export.builder_to_toml(builder, "again"), encoding="utf-8")
    assert loader.load_macro("again").actions == actions


@pytest.mark.parametrize("step", ["if_color:1,2:#1D417B:{}then=tap:h", "wait_for_color:1,2:#1D417B:{}1"])
@pytest.mark.parametrize("options, matches", [("", False), ("method=hue:", True), ("tolerance=50:", True)])
def test_the_step_passes_them_on(macros, monkeypatch, step, options, matches):
    """The screen shows a brighter version of the color the step asks for."""
    from keydaemon import screen
    macros(main=[step.format(options)])
    (action,) = loader.load_macro("main").actions
    monkeypatch.setattr(screen, "get_pixel_color", lambda x, y: (59, 130, 246))
    ctrl = MagicMock()
    with patch("keydaemon.actions.time.monotonic", side_effect=[0, 5, 5]):
        if "wait" in step and not matches:
            with pytest.raises(TimeoutError):
                action.execute(ctrl)
        else:
            action.execute(ctrl)
    if "if" in step:
        assert ctrl.keyboard.press.called is matches


@pytest.mark.parametrize("matches, keys", [(True, ["h"]), (False, ["a"])])
def test_branches_can_be_single_steps(macros, matches, keys):
    macros(main=["if_color:1,2:#FF0000:then=tap:h:0.01:else=tap:a"])
    assert _run(loader.load_macro("main").actions, matches) == keys


def test_a_step_keeps_its_own_colons(macros):
    macros(main=["if_color:1,2:#FF0000:then=type:at 10:30: go"])
    (action,) = loader.load_macro("main").actions
    assert action.then_actions == (TypeAction("at 10:30: go"),)


def test_kill_combo_through_a_single_step_rejected(macros):
    macros(main=["press:ctrl", "press:shift", "press:alt", "if_color:1,2:#FF0000:else=tap:f12"])
    with pytest.raises(KillKeyError):
        loader.load_macro("main")


def test_area_is_read_from_the_macro_file(macros):
    macros(main=[
        "if_color:-5,2,30x40:#FF0000:min=12.5%:then=tap:h",
        "wait_for_color:1,2,30x40:#FF0000:min=5:every=0.2:9",
    ])
    check, wait = loader.load_macro("main").actions
    assert (check.x, check.y, check.size, check.min_percent) == (-5, 2, (30, 40), 12.5)
    assert (wait.size, wait.min_percent, wait.every, wait.timeout) == ((30, 40), 5, 0.2, 9)


@pytest.mark.parametrize("red, min_percent, expected", [
    (0, None, False), (1, None, True), (29, 30, False), (30, 30, True), (99, 100, False),
])
def test_how_much_of_an_area_must_match(monkeypatch, red, min_percent, expected):
    from PIL import Image

    from keydaemon import screen
    image = Image.new("RGB", (20, 5), "white")
    for i in range(red):
        image.putpixel((i % 20, i // 20), (255, 0, 0))
    boxes = []
    monkeypatch.setattr(screen, "_region_image", lambda *box: boxes.append(box) or image)
    action = IfColorAction(
        7, 8, "#FF0000", then="tap:h", size=(20, 5), min_percent=min_percent,
        then_actions=(TapAction("h", 0),), otherwise_actions=(),
    )
    ctrl = MagicMock()
    action.execute(ctrl)
    assert ctrl.keyboard.press.called is expected
    assert boxes == [(7, 8, 20, 5)]


def test_area_options_load_back_the_same(tmp_path, macros):
    macros(heal=["tap:h"])
    builder = (
        MacroBuilder()
        .if_color(1, 2, "#FF0000", "heal", "click:left:2", size=(30, 40), min_percent=12.5)
        .wait_for_color(1, 2, "#FF0000", 9, size=(30, 40), min_percent=5, every=0.2)
        .wait_for_color(1, 2, "#FF0000")
    )
    (tmp_path / "main.toml").write_text(export.builder_to_toml(builder, "main"), encoding="utf-8")
    assert loader.load_macro("main").actions == loader.resolve_do_actions(builder._actions)


@pytest.mark.parametrize("raw, warning", [
    ("wait_for_color:1,2:#FF0000:every=0.01", "CPU"),
    ("if_color:1,2,1920x1080:#FF0000:then=tap:h", "smaller area"),
])
def test_slow_checks_warn_but_still_load(macros, raw, warning):
    macros(main=[raw])
    with pytest.warns(UserWarning, match=warning):
        loader.load_macro("main")


@pytest.mark.parametrize("branch", [
    "type:a:method=hue", "type:min=5", "wait_for_color:3,4:#FFF:method=hue:tolerance=9",
])
def test_options_inside_a_branch_belong_to_the_branch(macros, tmp_path, branch):
    from keydaemon.loader import resolve_do_actions
    builder = MacroBuilder().if_color(1, 2, "#FF0000", branch, branch, tolerance=7)
    (tmp_path / "main.toml").write_text(export.builder_to_toml(builder, "main"), encoding="utf-8")
    assert loader.load_macro("main").actions == resolve_do_actions(builder._actions)


def test_a_branch_that_looks_like_two_cannot_be_saved():
    builder = MacroBuilder().if_color(1, 2, "#FF0000", "type:a:else=b")
    with pytest.raises(ValueError, match="two branches"):
        export.builder_to_toml(builder, "main")


@pytest.mark.parametrize("step", ["then=heal:min=30%", "then=heal:methd=hue", "then=tap:h:tolerance=5"])
def test_options_after_a_branch_say_where_they_go(macros, step):
    macros(heal=["tap:h"], main=[f"if_color:1,2,3x3:#FF0000:{step}"])
    with pytest.raises(ValueError, match="go before then="):
        loader.load_macro("main")


@pytest.mark.parametrize("options", [
    {"method": None}, {"method": []}, {"tolerance": "5"}, {"tolerance": True}, {"tolerance": -1},
    {"tolerance": float("nan")},
])
def test_bad_values_from_python(options):
    with pytest.raises(ValueError, match="method|tolerance"):
        MacroBuilder().if_color(1, 2, "#FF0000", "heal", **options)
