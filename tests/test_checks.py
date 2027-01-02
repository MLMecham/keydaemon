"""[checks], and the if, else_if, else, repeat and next:round steps that use them."""
import itertools
import time
import warnings
from unittest.mock import MagicMock

import pytest

from keydaemon import loader, screen
from keydaemon.actions import (
    Branch, IfAction, KillAllAction, PressAction, ReleaseAction, RepeatAction, SelfStopAction,
    NextRoundAction, TapAction,
)
from keydaemon.builder import MacroBuilder
from keydaemon.checks import Check, parse_condition
from keydaemon.errors import MacroError, MissingMacroError
from keydaemon.guard import KillKeyError, ensure_kill_key_unreachable
from keydaemon.scheduler import run_scheduled

CHECKS = {name: Check(number, 0, "#FF0000") for number, name in enumerate("abcd")}
HEADER = "[checks]\n" + "".join(f'{name} = "{c.x},0:#FF0000"\n' for name, c in CHECKS.items())


@pytest.fixture
def macros(tmp_path, monkeypatch):
    """Write macro files with the checks a, b, c and d. Steps are written as in TOML."""
    monkeypatch.setattr(loader, "macro_path", lambda name: tmp_path / f"{name}.toml")
    monkeypatch.setattr("keydaemon._paths.macro_path", lambda name: tmp_path / f"{name}.toml")

    def write(header=HEADER, **files):
        for name, steps in files.items():
            (tmp_path / f"{name}.toml").write_text(
                f"{header}[actions]\nsequence = [\n{steps}\n]\n", encoding="utf-8"
            )
    return write


@pytest.fixture
def look(monkeypatch):
    """Choose which checks are true. Returns the names looked at, in order."""
    def choose(true="", later=""):
        looked = []

        def color_matches(x, *_):
            looked.append("abcd"[x])
            return "abcd"[x] in (true if len(looked) < 3 or not later else later)
        monkeypatch.setattr(screen, "color_matches", color_matches)
        return looked
    return choose


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    """Sleeping moves a pretend clock forward instead."""
    clock = [0.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds + 1e-9))
    return clock


def _load(name="main"):
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message=".*no step uses the check")
        return loader.load_macro(name).actions


def _keys(actions, rounds=1, interval=None):
    """Run the steps and return the keys that were tapped, as one string."""
    ctrl = MagicMock()
    ctrl.Key = object()
    run_scheduled(actions, interval, rounds, 0.0, ctrl, lambda: False)
    return "".join(c.args[0] for c in ctrl.keyboard.press.call_args_list)


# ---------------------------------------------------------------------------
# and, or, not
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("text, python", [
    ("a", "a"), ("not a", "not a"), ("not not a", "a"), ("a and b and c", "a and b and c"),
    ("a or b or c", "a or b or c"), ("not a and b", "(not a) and b"), ("not (a and b)", "not (a and b)"),
    ("a and (b or c)", "a and (b or c)"), ("(a and b) or c", "(a and b) or c"),
    ("not (a or not b) and (c or d)", "(not (a or not b)) and (c or d)"), ("((a))", "a"),
    ("a AND NOT b", "a and not b"), ("a Or(b)", "a or b"),
])
def test_conditions_mean_what_they_do_in_python(look, text, python):
    condition = parse_condition(text, CHECKS)
    for values in itertools.product([True, False], repeat=4):
        answers = dict(zip("abcd", values))
        look("".join(name for name in "abcd" if answers[name]))
        assert condition.is_true({}) is eval(python, {}, answers)


def test_looks_as_little_as_possible(look):
    looked = look(true="a")
    answers = {}
    assert parse_condition("a or b", CHECKS).is_true(answers)
    assert not parse_condition("b and c", CHECKS).is_true(answers)
    assert parse_condition("not b and a", CHECKS).is_true(answers)
    assert looked == ["a", "b"]


@pytest.mark.parametrize("text, problem", [
    ("", "needs the name of a check"), ("a and b or c", "put parentheses"), ("a or b and c", "put parentheses"),
    ("a b", '"a" and "b" need an and or an or'), ("a (b)", "need an and or an or"), ("a not b", "need an and or an or"),
    ("(a", "never closed"), ("(a b)", "need an and or an or"), ("a)", "without a ("), ("()", 'missing after "("'),
    ("a and", 'missing after "and"'), ("and a", "missing at the start"), ("not", 'missing after "not"'),
    ("a && b", '"&" can\'t be used'), ("a > 5", '">" can\'t be used'), ("!a", '"!" can\'t be used'),
    ("e", 'no check called "e"'), (5, "in quotes"), (True, "in quotes"),
])
def test_conditions_with_a_mistake(text, problem):
    with pytest.raises(ValueError) as caught:
        parse_condition(text, CHECKS)
    assert problem in str(caught.value)


def test_names_can_have_dashes_and_start_with_a_number():
    checks = {"bag-full": CHECKS["a"], "2nd": CHECKS["b"]}
    assert parse_condition("bag-full and 2nd", checks).checks == checks
    with pytest.raises(ValueError, match='Did you mean "bag-full"'):
        parse_condition("bagfull", checks)


# ---------------------------------------------------------------------------
# Which steps run
# ---------------------------------------------------------------------------

CHAIN = '{ if = "a", do = "tap:1" }, { else_if = "b", do = ["tap:2", "tap:3"] }, { else = "tap:4" }, "tap:z"'


@pytest.mark.parametrize("true, keys", [("a", "1z"), ("b", "23z"), ("ab", "1z"), ("", "4z")])
def test_only_the_first_match_runs(macros, look, true, keys):
    macros(main=CHAIN)
    look(true)
    assert _keys(_load()) == keys


@pytest.mark.parametrize("steps, true, keys", [
    # a new if starts a new group
    ('{ if = "a", do = "tap:1" }, { if = "a", do = "tap:2" }, { else = "tap:3" }', "a", "12"),
    ('{ if = "a", do = "tap:1" }, { if = "a", do = "tap:2" }, { else = "tap:3" }', "", "3"),
    # inside each other
    ('{ if = "a", do = [{ if = "b", do = "tap:1" }, { else = "tap:2" }, "tap:3"] }, { else = "tap:4" }', "a", "23"),
    ('{ if = "a", do = [{ if = "b", do = "tap:1" }, { else = "tap:2" }, "tap:3"] }, { else = "tap:4" }', "ab", "13"),
    ('{ if = "a", do = [] }, { else = "tap:4" }', "a", ""),
    # repeat, and next:round in it
    ('{ repeat = 3, do = "tap:1" }, "tap:z"', "", "111z"),
    ('{ repeat = 2, do = ["tap:1", { if = "a", do = "next:round" }, "tap:2"] }, "tap:z"', "a", "11z"),
    ('{ repeat = 2, do = ["tap:1", { if = "a", do = "next:round" }, "tap:2"] }, "tap:z"', "", "1212z"),
    ('{ repeat = 2, do = [{ repeat = 2, do = ["tap:1", "next:round", "tap:2"] }, "tap:3"] }', "", "113113"),
    ('"tap:1", "if_color:0,0:#FF0000:then=next:round", "tap:2"', "a", "1"),
])
def test_what_runs(macros, look, steps, true, keys):
    macros(main=steps)
    look(true)
    assert _keys(_load()) == keys


def test_skipping_a_round_of_the_macro_still_counts_and_waits(macros, no_waiting):
    macros(main='"tap:1", "next:round", "tap:2"')
    assert _keys(_load(), rounds=3, interval=10) == "111"
    assert 20 <= no_waiting[0] < 21


@pytest.mark.parametrize("how", ['"do:inner"', '{ if = "a", do = "inner" }', '"if_color:0,0:#FF0000:then=inner"'])
def test_skip_in_a_macro_run_by_another_only_ends_that_one(macros, look, how):
    macros(inner='"tap:1", { if = "a", do = "next:round" }, "tap:2"', main=f'{how}, "tap:z"')
    look("a")
    assert _keys(_load()) == "1z"


def test_stop_self_in_a_repeat_ends_the_macro(macros, look):
    macros(main='{ repeat = 3, do = ["tap:1", { if = "a", do = "stop:self" }] }, "tap:z"')
    look("a")
    assert _keys(_load(), rounds=5) == "1"


def test_a_macro_run_by_another_uses_its_own_checks(macros, look):
    macros(header='[checks]\na = "1,0:#FF0000"\n', inner='{ if = "a", do = "tap:1" }, { else = "tap:2" }')
    macros(main='{ if = "a", do = "inner" }')
    looked = look("a")
    assert _keys(_load()) == "2"  # its "a" looks where "b" does
    assert looked == ["a", "b"]


def test_a_text_trigger_can_skip(macros):
    from keydaemon.runner import ExpandRunner
    macros(main='"tap:1", "next:round", "tap:2"')
    runner = ExpandRunner(pattern="go", actions=_load())
    runner._ctrl = MagicMock()
    runner._run_actions()
    assert runner._ctrl.keyboard.press.call_count == 1
    assert not runner._stop_event.is_set()


# ---------------------------------------------------------------------------
# wait_up_to
# ---------------------------------------------------------------------------

WAITING = '{ if = "a", wait_up_to = 2, do = "tap:1" }, { else = "tap:2" }'


def test_within_gives_up_after_the_time(macros, look, no_waiting):
    macros(main=WAITING)
    looked = look("")
    assert _keys(_load()) == "2"
    assert looked == ["a"] * 5  # at 0, 0.5, 1, 1.5 and 2 seconds
    assert 2 <= no_waiting[0] < 2.2


def test_within_goes_on_as_soon_as_it_is_true(macros, look, no_waiting):
    macros(main=WAITING)
    look("", later="a")
    assert _keys(_load()) == "1"
    assert 1 <= no_waiting[0] < 1.2


def test_check_every_sets_how_often_it_looks(macros, look):
    macros(main=WAITING.replace("wait_up_to = 2", "wait_up_to = 2, check_every = 1"))
    looked = look("")
    _keys(_load())
    assert len(looked) == 3


def test_later_branches_use_the_last_look_and_not_an_old_one(macros, look):
    macros(main='{ if = "b and c", do = "tap:1" }, { else_if = "a", wait_up_to = 0.5, do = "tap:2" },'
                '{ else_if = "a or b", do = "tap:3" }')
    looked = look("b")
    assert _keys(_load()) == "3"
    assert looked == ["b", "c", "a", "a", "b"]


def test_stopping_while_it_looks_runs_nothing(look, no_waiting):
    look("")
    ctrl = MagicMock()
    step = IfAction((
        Branch(parse_condition("a", CHECKS), (TapAction("1"),), wait_up_to=60),
        Branch(None, (TapAction("2"),)),
    ))
    step.execute(ctrl, lambda: no_waiting[0] > 3)
    assert no_waiting[0] < 4
    ctrl.keyboard.press.assert_not_called()


def test_stopping_between_the_checks_of_one_condition(look):
    looked = look("")
    step = IfAction((Branch(parse_condition("not (a or b or c)", CHECKS), (TapAction("1"),)),))
    ctrl = MagicMock()
    step.execute(ctrl, lambda: len(looked) >= 2)
    assert looked == ["a", "b"]
    ctrl.keyboard.press.assert_not_called()


# ---------------------------------------------------------------------------
# Mistakes in a file
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("steps, problem", [
    ('"tap:a", { if = "e", do = "tap:1" }', 'main.toml, step 2 (if "e"): there is no check called "e"'),
    ('{ if = "a", do = ["tap:a", "tap:spce"] }', 'main.toml, step 1 (if "a"), step 2 ("tap:spce"): there is no key'),
    ('{ repeat = 2, do = [{ else = "tap:a" }] }', "step 1 (repeat 2), step 1 (else): else has to come right after"),
    ('{ if = "a", do = "tap:1" }, "tap:2", { else = "tap:3" }', "step 3 (else): else has to come right after"),
    ('{ if = "a", do = "tap:1" }, { else = "tap:2" }, { else_if = "b", do = "tap:3" }', "else_if has to come right after"),
    ('{ if = "a", do = "tap:1", else = "tap:2" }', "else needs its own { }"),
    ('{ if = "a", repeat = 2, do = "tap:1" }', "can't share one { }"),
    ('{ if = "a" }', "needs a do"), ('{ repeat = 2 }', "needs a do"), ('{ do = "tap:1" }', "needs if, else_if"),
    ('{ if = "a", do = [] }, { else = true }', "do is a step"), ('{ else = true, do = "tap:1" }', "right after it"), ("{ }", "needs if, else_if"),
    ('{ esle = "tap:1" }', 'Did you mean "else"?'), ('{ if = "a", do = "tap:1", wait_upto = 2 }', 'Did you mean "wait_up_to"?'),
    ('{ if = "a", do = 5 }', "do is a step"), ('{ if = "a", do = "" }', "do is a step"),
    ('{ if = "a", do = "tap:1", wait_up_to = "2" }', "without quotes"), ('{ if = "a", do = "tap:1", wait_up_to = 0 }', "above 0"),
    ('{ if = "a", do = "tap:1", wait_up_to = 2, check_every = 0 }', "above 0"),
    ('{ if = "a", do = "tap:1", check_every = 2 }', "needs a wait_up_to"), ('{ if = "a", then = "tap:1" }', 'Did you mean "do"?'),
    ('{ if = "a", do = "tap:1", wait_up_to = 2, every = 1 }', 'Did you mean "check_every"?'),
    ('{ times = 3, do = "tap:1" }', 'Did you mean "repeat"?'),
    ('{ repeat = 0, do = "tap:1" }', "from 1 up"), ('{ repeat = -1, do = "tap:1" }', "[behavior]"),
    ('{ repeat = 2.0, do = "tap:1" }', "from 1 up"), ('{ repeat = true, do = "tap:1" }', "from 1 up"),
    ('{ if = "a", do = "click" }', "click:left"), ('"heal"', "write do:heal"), ("5", "a step is text in quotes"),
    ('"next:rounds"', "next:round"), ('{ if = "a", do = "main" }', "Circular"),
])
def test_mistakes_say_what_is_wrong(macros, steps, problem):
    macros(heal='"tap:h"', main=steps)
    with pytest.raises(MacroError) as caught:
        _load()
    assert problem in str(caught.value)
    assert "\n" not in str(caught.value)


def _reads_new_toml():
    """TOML 1.1 allows line breaks anywhere in { }, and newer readers go by it."""
    try:
        return bool(loader.tomllib.loads("a = { b = 1,\nc = 2 }"))
    except loader.tomllib.TOMLDecodeError:
        return False


@pytest.mark.skipif(_reads_new_toml(), reason="this TOML reader allows it")
@pytest.mark.parametrize("steps", [
    '{ if = "a",\n do = "tap:1" }', '{ if = "a", # why\n do = "tap:1" }', '"{", { if = "a"\n, do = "tap:1" }',
    '{ if = "a", do = [\n"tap:1",\n],\n wait_up_to = 2 }',
])
def test_line_breaks_inside_a_step(macros, steps):
    macros(main=steps)
    with pytest.raises(MacroError, match="has to be on one line"):
        _load()


@pytest.mark.parametrize("steps", ['"tap:a", oops', '{ if = "a", do }', "{ if = 'a', do = [\n'tap:1',\n oops ] }"])
def test_other_toml_mistakes_do_not_blame_the_line_breaks(macros, steps):
    macros(main=steps)
    with pytest.raises(MacroError) as caught:
        _load()
    assert "one line" not in str(caught.value)


def test_a_missing_macro_in_a_branch(macros):
    macros(main='{ if = "a", do = "ghost" }')
    with pytest.raises(MissingMacroError, match='step 1 .if "a".: there is no macro called "ghost"'):
        _load()
    macros(main='{ if = "a", do = [{ repeat = 2, do = ["do:ghost"] }] }')
    with pytest.raises(MissingMacroError) as caught:
        _load()
    assert str(caught.value).startswith(
        'main.toml, step 1 (if "a"), step 1 (repeat 2), step 1 ("do:ghost"): there is no macro'
    )


@pytest.mark.parametrize("line, problem", [
    ('a = "1:#FF0000"', "a: write the place and color like 120,980:#C0392B"), ('a = "1,2"', "write the place"),
    ('a = "1,2:red"', '"red" is not a color'), ('a = "1,2:#FF0000:min=5%"', "only works with an area"),
    ('a = "1,2:#FF0000:max=5%"', "min=30%, tolerance=4 and method=hue"), ('a = "1,2:#FF0000:then=tap:a"', "isn't an option"),
    ("a = 5", "needs text in quotes"), ('and = "1,2:#FF0000"', "joins checks"), ('"a b" = "1,2:#FF0000"', "can only have letters"),
])
def test_mistakes_in_checks(macros, line, problem):
    macros(header=f"[checks]\n{line}\n", main='"tap:a"')
    with pytest.raises(MacroError) as caught:
        _load()
    assert "[checks]" in str(caught.value) and problem in str(caught.value)


def test_options_of_a_check(macros):
    macros(header='[checks]\na = "1,2,30x40:#3BF:min=5%:method=hue:tolerance=9"\n', main='{ if = "a", do = [] }')
    (action,) = _load()
    assert action.branches[0].condition.checks == {"a": Check(1, 2, "#3BF", (30, 40), 5, 9, "hue")}


def test_an_unused_check_gets_a_warning(macros):
    macros(main='{ if = "a or b", do = [{ if = "c", do = [] }] }')
    with pytest.warns(UserWarning) as caught:
        loader.load_macro("main")
    assert [str(w.message) for w in caught] == ['main.toml: no step uses the check "d".']


# ---------------------------------------------------------------------------
# The kill combo
# ---------------------------------------------------------------------------

def _if(*sides, other=None):
    branches = [Branch(parse_condition("a", CHECKS), tuple(side)) for side in sides]
    return IfAction(tuple(branches + ([Branch(None, tuple(other))] if other is not None else [])))


CTRL, SHIFT, ALT = PressAction("ctrl"), PressAction("shift"), PressAction("alt")
NO_CTRL, NO_SHIFT = ReleaseAction("ctrl"), ReleaseAction("shift")
F12 = TapAction("f12")


@pytest.mark.parametrize("actions, allowed", [
    ([_if([CTRL], [SHIFT]), ALT, F12], True),              # only one side runs
    ([_if([CTRL], [SHIFT]), _if([SHIFT]), ALT, F12], False),
    ([CTRL, SHIFT, _if([NO_CTRL]), ALT, F12], False),      # the if may be false
    ([CTRL, SHIFT, _if([NO_CTRL], other=[NO_SHIFT]), ALT, F12], True),
    ([_if([CTRL, SHIFT, ALT, SelfStopAction()]), F12], True),
    ([RepeatAction(1, (F12, CTRL, SHIFT, ALT))], True),
    ([RepeatAction(2, (F12, CTRL, SHIFT, ALT))], False),
    ([RepeatAction(3, (_if([F12], other=[_if([CTRL], [SHIFT], [ALT])]),))], True),
    ([RepeatAction(4, (_if([F12], other=[_if([CTRL], [SHIFT], [ALT])]),))], False),
    ([RepeatAction(2, (CTRL, SHIFT, _if([NextRoundAction()]), NO_CTRL)), ALT, F12], False),  # skips the release
    ([RepeatAction(2, (CTRL, SHIFT, NO_CTRL)), ALT, F12], True),
    ([CTRL, SHIFT, RepeatAction(1, (NO_CTRL,)), ALT, F12], True),   # it always runs
    ([CTRL, SHIFT, NextRoundAction(), ALT, F12], True),
    ([CTRL, SHIFT, _if([KillAllAction()], other=[NO_CTRL]), ALT, F12], True),
    ([RepeatAction(10**9, (CTRL, SHIFT, NO_CTRL)), ALT, F12], True),
])
def test_guard_follows_every_path(actions, allowed):
    if allowed:
        ensure_kill_key_unreachable(actions)
    else:
        with pytest.raises(KillKeyError):
            ensure_kill_key_unreachable(actions)


def test_guard_remembers_keys_held_past_a_skip():
    actions = [F12, CTRL, SHIFT, ALT, _if([NextRoundAction()]), NO_CTRL]
    ensure_kill_key_unreachable(actions)
    with pytest.raises(KillKeyError):
        ensure_kill_key_unreachable(actions, repeat_times=2)


def test_guard_sees_inside_files_and_saves(macros):
    steps = '{ if = "a", do = ["press:ctrl", "press:shift"] }, { repeat = 1, do = ["press:alt", "tap:f12"] }'
    macros(main=steps)
    with pytest.raises(KillKeyError):
        _load()
    builder = MacroBuilder().repeat_steps(1, ["press:ctrl", "press:shift", "press:alt", "tap:f12"])
    with pytest.raises(KillKeyError):
        builder.save("bad")


# ---------------------------------------------------------------------------
# From Python
# ---------------------------------------------------------------------------

def _everything():
    return (
        MacroBuilder()
        .check("a", 0, 0, "#FF0000")
        .check("b", 1, 0, "#FF0000", 7.5, size=(3, 4), min_percent=12.5, method="hue")
        .if_("a and not b", "tap:1", wait_up_to=2, check_every=0.25)
        .else_if("b", ["tap:2", 'type:say "hi" \\o/', "do:heal"])
        .else_(MacroBuilder().check("c", 2, 0, "#FF0000").if_("c", "heal").else_("next:round").tap("x", 0.1))
        .repeat_steps(3, MacroBuilder().tap("r").repeat_steps(2, [
            "press:shift", "wait:0.5", "type:a long enough step to need its own line", "release:shift",
        ]))
        .next_round()
    )


def test_python_and_toml_give_the_same_steps(macros):
    macros(heal='"tap:h"')
    builder = _everything()
    path = builder.save("main")
    assert loader.load_macro("main").actions == loader.resolve_do_actions(builder._actions, builder._checks)
    text = path.read_text(encoding="utf-8")
    assert '{ if = "a and not b", wait_up_to = 2, check_every = 0.25, do = "tap:1" },' in text
    assert max(map(len, text.splitlines())) < 120


def test_loading_and_saving_again_changes_nothing(macros, tmp_path):
    from keydaemon import load
    macros(heal='"tap:h"')
    text = _everything().save("main").read_text(encoding="utf-8")
    assert load("main").save("main").read_text(encoding="utf-8") == text


def test_python_mistakes(macros):
    with pytest.raises(MacroError, match='step 2 .else.: else has to come right after'):
        MacroBuilder().tap("a").else_("tap:b").save("main")
    with pytest.raises(MacroError, match='there is no check called "x"'):
        MacroBuilder().if_("x", "tap:b").save("main")
    with pytest.raises(ValueError, match='two different checks called "a"'):
        MacroBuilder().check("a", 1, 1, "#FFF").check("a", 2, 2, "#FFF")
    with pytest.raises(ValueError, match="joins checks"):
        MacroBuilder().check("or", 1, 1, "#FFF")


def test_lists_are_copied_and_tuples_work(macros):
    inner = ["tap:2"]
    steps = ["tap:1", {"repeat": 2, "do": inner}]
    builder = MacroBuilder().repeat_steps(1, steps).repeat_steps(2, ("tap:3",))
    steps.clear()
    inner.append("tap:x")
    assert _keys(loader.resolve_do_actions(builder._actions)) == "12233"


@pytest.mark.parametrize("inner", [
    MacroBuilder().tap("a").repeat(3), MacroBuilder().every(1), MacroBuilder().exit_key("f8"),
    MacroBuilder().hotkey("f6"), MacroBuilder().expand("x", "y"),
])
def test_settings_of_an_inner_builder_are_not_dropped_silently(inner):
    with pytest.raises(ValueError, match="use repeat_steps"):
        MacroBuilder().else_(inner)


def test_a_profile_cannot_be_an_inner_builder():
    from keydaemon import _ProfileBuilder
    with pytest.raises(ValueError, match="give its name"):
        MacroBuilder().else_(_ProfileBuilder("team"))


def test_deep_nesting_saves_quickly():
    from keydaemon.export import builder_to_toml
    builder = MacroBuilder().tap("a")
    for _ in range(40):
        builder = MacroBuilder().repeat_steps(2, builder)
    started = time.perf_counter()
    builder_to_toml(builder, "deep")
    assert time.perf_counter() - started < 1


@pytest.mark.parametrize("builder", [
    MacroBuilder().do("main"), MacroBuilder().if_color(1, 2, "#FFF", "main"),
    MacroBuilder().repeat_steps(2, [{"repeat": 2, "do": "main"}]),
])
def test_cannot_save_a_macro_that_runs_itself(macros, builder):
    macros(main='"tap:a"')
    with pytest.raises(MacroError, match="running itself"):
        builder.save("main")
    assert _load() == [TapAction("a")]


def test_control_characters_survive_saving(macros):
    builder = MacroBuilder().type("a\tb\r\x1b")
    builder.save("main")
    assert _load() == builder._actions


def test_mistakes_in_checks_from_python(macros):
    with pytest.raises(ValueError, match="text in quotes"):
        MacroBuilder().check(5, 1, 1, "#FFF")
    with pytest.raises(ValueError, match="too many"):
        parse_condition("not " * 5000 + "a", CHECKS)


def test_the_plans_example_loads(macros):
    from pathlib import Path
    plan = (Path(__file__).parent.parent / "PLAN.md").read_text(encoding="utf-8")
    example = plan.split("### How checks and if steps work")[1].split("```toml\n")[1].split("```")[0]
    macros(attack='"tap:q"', reel='"tap:r"')
    path = loader.macro_path("main")
    path.write_text(example, encoding="utf-8")
    assert len(loader.load_macro("main").actions) == 5
