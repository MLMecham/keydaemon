"""keydaemon.load(): the builder it returns must behave like the saved macro."""
import pytest

import keydaemon
from keydaemon import _paths, loader
from keydaemon.runner import DaemonRunner, ExpandRunner, HotkeyRunner, make_runner

ACTIONS = '[actions]\nsequence = ["tap:a"]\n'


@pytest.fixture
def macro(tmp_path, monkeypatch):
    for module in (loader, _paths):
        monkeypatch.setattr(module, "macro_path", lambda name: tmp_path / f"{name}.toml")

    def write(text):
        (tmp_path / "m.toml").write_text(text, encoding="utf-8")
    return write


def _settings(runner):
    """What a runner was configured with, leaving out its live state."""
    names = ("_hotkey", "_mode", "_actions", "_interval", "_repeat_times", "_jitter",
             "_expansions", "_pattern", "_action_pattern")
    return {n: getattr(runner, n) for n in names if hasattr(runner, n)}


MACROS = {
    "toggle": (HotkeyRunner, '[trigger]\ntype = "manual"\nhotkey = "f6"\n'
               '[behavior]\nevery = 2\njitter = 0.5\nrepeat = -1\n' + ACTIONS),
    "once": (HotkeyRunner, '[trigger]\ntype = "manual"\nhotkey = "f6"\nmode = "once"\n' + ACTIONS),
    "bank": (ExpandRunner, '[trigger]\ntype = "expand"\n[expansions]\n"//a" = "hi"\n"//b" = "yo"\n'),
    "pattern and replace": (ExpandRunner, '[trigger]\ntype = "expand"\npattern = "//a"\n'
                            '[behavior]\nreplace = "hi"\n'),
    "pattern and actions": (ExpandRunner, '[trigger]\ntype = "expand"\npattern = "//a"\n' + ACTIONS),
    "loop": (DaemonRunner, '[trigger]\ntype = "loop"\n[behavior]\nevery = 60\n' + ACTIONS),
}


@pytest.mark.parametrize("kind, text", MACROS.values(), ids=MACROS)
def test_load_runs_like_the_cli(macro, kind, text):
    macro(text)
    runner = keydaemon.load("m").run()
    try:
        assert type(runner) is kind
        assert _settings(runner) == _settings(make_runner(loader.load_macro("m")))
    finally:
        runner.stop()


@pytest.mark.parametrize("text", [t for _, t in MACROS.values()], ids=MACROS)
def test_load_then_save_keeps_the_trigger(macro, text):
    macro(text)
    before = _settings(make_runner(loader.load_macro("m")))
    keydaemon.load("m").save("m")
    assert _settings(make_runner(loader.load_macro("m"))) == before


def test_expand_macro_without_a_pattern_is_rejected(macro):
    # Must not fall back to running the actions right away.
    macro('[trigger]\ntype = "expand"\n' + ACTIONS)
    with pytest.raises(ValueError, match="pattern"):
        keydaemon.load("m")
