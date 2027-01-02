import subprocess
import sys
import threading
import time

import pytest
from click.testing import CliRunner

from keydaemon import cli


def _pid_setup(tmp_path, monkeypatch):
    """Point the CLI's pid machinery at a temp dir."""
    monkeypatch.setattr(cli, "pids_dir", lambda: tmp_path)
    monkeypatch.setattr(cli, "pid_file", lambda name: tmp_path / f"{name}.pid")
    monkeypatch.setattr(cli, "STOP_TIMEOUT", 0)  # fake processes never exit by themselves
    return tmp_path


def test_python_dash_m_entrypoint_works():
    # --detach respawns via `python -m keydaemon`; this used to crash with
    # "No module named keydaemon.__main__" and orphan a corpse PID.
    result = subprocess.run(
        [sys.executable, "-m", "keydaemon", "--help"],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0
    assert "keydaemon" in result.stdout


def test_stop_by_name_kills_only_that_pid(tmp_path, monkeypatch):
    _pid_setup(tmp_path, monkeypatch)
    (tmp_path / "afk.pid").write_text("111")
    (tmp_path / "clicker.pid").write_text("222")
    killed = []
    monkeypatch.setattr(cli, "_pid_alive", lambda pid: True)
    monkeypatch.setattr(cli, "_kill_pid", killed.append)

    result = CliRunner().invoke(cli.main, ["stop", "afk"])

    assert result.exit_code == 0
    assert killed == [111]
    assert not (tmp_path / "afk.pid").exists()
    assert (tmp_path / "clicker.pid").exists()  # untouched


def test_stop_without_name_sweeps_all(tmp_path, monkeypatch):
    _pid_setup(tmp_path, monkeypatch)
    (tmp_path / "afk.pid").write_text("111")
    (tmp_path / "clicker.pid").write_text("222")
    killed = []
    monkeypatch.setattr(cli, "_pid_alive", lambda pid: True)
    monkeypatch.setattr(cli, "_kill_pid", killed.append)

    result = CliRunner().invoke(cli.main, ["stop"])

    assert result.exit_code == 0
    assert sorted(killed) == [111, 222]
    assert list(tmp_path.glob("*.pid")) == []


def test_stop_unknown_name_reports_nothing_running(tmp_path, monkeypatch):
    _pid_setup(tmp_path, monkeypatch)
    result = CliRunner().invoke(cli.main, ["stop", "ghost"])
    assert result.exit_code == 0
    assert "No running process for 'ghost'" in result.output


def test_stop_cleans_stale_pid_without_killing(tmp_path, monkeypatch):
    _pid_setup(tmp_path, monkeypatch)
    (tmp_path / "afk.pid").write_text("111")
    killed = []
    monkeypatch.setattr(cli, "_pid_alive", lambda pid: False)
    monkeypatch.setattr(cli, "_kill_pid", killed.append)

    result = CliRunner().invoke(cli.main, ["stop", "afk"])

    assert killed == []  # dead process: nothing to kill
    assert not (tmp_path / "afk.pid").exists()  # but the stale file is removed
    assert "already stopped" in result.output


def test_detach_writes_per_name_pid_file(tmp_path, monkeypatch):
    _pid_setup(tmp_path, monkeypatch)
    monkeypatch.setattr(cli, "log_file", lambda: tmp_path / "log.txt")
    monkeypatch.setattr(cli, "macro_path", lambda n: tmp_path / f"{n}.toml")
    monkeypatch.setattr("keydaemon.loader.macro_path", lambda n: tmp_path / f"{n}.toml")
    (tmp_path / "afk.toml").write_text("")  # the macro exists

    class FakeProc:
        pid = 4242

    monkeypatch.setattr(cli.subprocess, "Popen", lambda *a, **k: FakeProc())
    result = CliRunner().invoke(cli.main, ["run", "afk", "--detach"])

    assert result.exit_code == 0
    assert (tmp_path / "afk.pid").read_text() == "4242"


def test_detach_refuses_second_run_of_same_name(tmp_path, monkeypatch):
    _pid_setup(tmp_path, monkeypatch)
    monkeypatch.setattr(cli, "macro_path", lambda n: tmp_path / f"{n}.toml")
    monkeypatch.setattr("keydaemon.loader.macro_path", lambda n: tmp_path / f"{n}.toml")
    (tmp_path / "afk.toml").write_text("")  # the macro exists
    (tmp_path / "afk.pid").write_text("111")
    monkeypatch.setattr(cli, "_pid_alive", lambda pid: True)

    result = CliRunner().invoke(cli.main, ["run", "afk", "--detach"])

    assert result.exit_code == 1
    assert "already running" in result.output
    assert (tmp_path / "afk.pid").read_text() == "111"  # not clobbered


def test_list_shows_running_status(tmp_path, monkeypatch):
    _pid_setup(tmp_path, monkeypatch)
    from keydaemon import loader
    monkeypatch.setattr(loader, "list_macros", lambda: ["afk", "clicker"])
    monkeypatch.setattr(loader, "is_profile", lambda name: False)
    (tmp_path / "afk.pid").write_text("111")
    monkeypatch.setattr(cli, "_pid_alive", lambda pid: True)

    result = CliRunner().invoke(cli.main, ["list"])

    assert "afk [running, PID 111]" in result.output
    assert "clicker" in result.output
    assert "clicker [running" not in result.output


def test_run_unknown_name_errors_and_names_presets(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "macro_path", lambda n: tmp_path / f"{n}.toml")
    result = CliRunner().invoke(cli.main, ["run", "ghost"])
    assert result.exit_code == 1
    assert "no macro or built-in preset named 'ghost'" in result.output
    assert "autoclicker" in result.output  # tells the user what IS available


def test_run_preset_installs_toml_first(monkeypatch, tmp_path):
    # `run autoclicker` with no TOML must materialize it, then run it. Stub the
    # actual run machinery — we only care about the install-on-first-run step.
    monkeypatch.setattr(cli, "macro_path", lambda n: tmp_path / f"{n}.toml")
    from keydaemon import export
    monkeypatch.setattr(export, "macro_path", lambda n: tmp_path / f"{n}.toml")

    installed = tmp_path / "autoclicker.toml"

    import keydaemon.loader as loader_mod
    import keydaemon.profile as profile_mod

    class FakeProfile:
        def __init__(self, *a, **k): ...
        def add_runner(self, r): ...
        def start(self): ...
        is_running = False

    monkeypatch.setattr(loader_mod, "macro_path", lambda n: tmp_path / f"{n}.toml")
    monkeypatch.setattr(profile_mod, "Profile", FakeProfile)

    result = CliRunner().invoke(cli.main, ["run", "autoclicker"])

    assert result.exit_code == 0, result.output
    assert installed.exists()
    assert "installed" in result.output
    # second run: file already there, no reinstall message
    result2 = CliRunner().invoke(cli.main, ["run", "autoclicker"])
    assert "installed" not in result2.output


def test_new_from_preset(monkeypatch, tmp_path):
    from keydaemon import export
    monkeypatch.setattr(export, "macro_path", lambda n: tmp_path / f"{n}.toml")

    result = CliRunner().invoke(cli.main, ["new", "myclicky", "--from", "autoclicker"])
    assert result.exit_code == 0
    assert (tmp_path / "myclicky.toml").exists()

    # refuses overwrite without --force
    result = CliRunner().invoke(cli.main, ["new", "myclicky", "--from", "autoclicker"])
    assert result.exit_code == 1
    assert "already exists" in result.output

    result = CliRunner().invoke(cli.main, ["new", "myclicky", "--from", "autoclicker", "--force"])
    assert result.exit_code == 0


def test_list_shows_uninstalled_presets(tmp_path, monkeypatch):
    _pid_setup(tmp_path, monkeypatch)
    from keydaemon import loader
    monkeypatch.setattr(loader, "list_macros", lambda: [])
    result = CliRunner().invoke(cli.main, ["list"])
    assert result.exit_code == 0
    assert "autoclicker [built-in preset" in result.output
    assert "minecraft_afk [built-in preset" in result.output


def test_list_hides_preset_shadowed_by_toml(tmp_path, monkeypatch):
    _pid_setup(tmp_path, monkeypatch)
    from keydaemon import loader
    monkeypatch.setattr(loader, "list_macros", lambda: ["autoclicker"])
    monkeypatch.setattr(loader, "is_profile", lambda name: False)
    result = CliRunner().invoke(cli.main, ["list"])
    assert result.output.count("autoclicker") == 1  # the TOML entry, no preset dup


def test_controls_line_toggle_hotkey_and_exit():
    from keydaemon.loader import LoadedMacro
    lm = LoadedMacro(
        name="x", trigger_type="manual", actions=[], interval=0.25,
        repeat_times=-1, jitter=0.0, exit_key="f8", expand_pattern=None,
        expand_replace=None, hotkey="f6", hotkey_mode="toggle",
    )
    assert cli._controls_line(lm) == "Press F6 to start/stop. Press F8 to quit."


def test_controls_line_expand_pattern():
    from keydaemon.loader import LoadedMacro
    lm = LoadedMacro(
        name="x", trigger_type="expand", actions=[], interval=None,
        repeat_times=1, jitter=0.0, exit_key=None, expand_pattern="///sig",
        expand_replace="hi", hotkey=None,
    )
    assert cli._controls_line(lm) == "Type '///sig' to trigger."


def test_controls_line_immediate_loop():
    from keydaemon.loader import LoadedMacro
    lm = LoadedMacro(
        name="x", trigger_type="loop", actions=[], interval=5.0,
        repeat_times=-1, jitter=0.0, exit_key=None, expand_pattern=None,
        expand_replace=None, hotkey=None,
    )
    assert cli._controls_line(lm) == "Starts immediately."


def test_fmt_key():
    assert cli._fmt_key("f6") == "F6"
    assert cli._fmt_key("<ctrl>+x") == "CTRL+X"


def test_stop_asks_first_and_does_not_kill_a_run_that_exits(tmp_path, monkeypatch):
    _pid_setup(tmp_path, monkeypatch)
    monkeypatch.setattr(cli, "STOP_TIMEOUT", 5)
    (tmp_path / "afk.pid").write_text("111")
    killed = []
    # The run exits as soon as it sees its stop file.
    monkeypatch.setattr(cli, "_pid_alive", lambda pid: not (tmp_path / "afk.stop").exists())
    monkeypatch.setattr(cli, "_kill_pid", killed.append)

    result = CliRunner().invoke(cli.main, ["stop", "afk"])

    assert killed == []
    assert "Stopped 'afk'" in result.output
    assert list(tmp_path.iterdir()) == []  # pid file and stop file both gone


def test_stop_says_so_when_it_has_to_kill(tmp_path, monkeypatch):
    _pid_setup(tmp_path, monkeypatch)
    (tmp_path / "afk.pid").write_text("111")
    monkeypatch.setattr(cli, "_pid_alive", lambda pid: True)
    monkeypatch.setattr(cli, "_kill_pid", lambda pid: None)

    result = CliRunner().invoke(cli.main, ["stop", "afk"])

    assert "Force-stopped 'afk'" in result.output
    assert list(tmp_path.iterdir()) == []


def test_stop_all_asks_every_run_before_waiting(tmp_path, monkeypatch):
    _pid_setup(tmp_path, monkeypatch)
    monkeypatch.setattr(cli, "STOP_TIMEOUT", 5)
    (tmp_path / "afk.pid").write_text("111")
    (tmp_path / "clicker.pid").write_text("222")
    # Neither exits until both have been asked.
    monkeypatch.setattr(cli, "_pid_alive", lambda pid: len(list(tmp_path.glob("*.stop"))) < 2)
    killed = []
    monkeypatch.setattr(cli, "_kill_pid", killed.append)
    monkeypatch.setattr(cli, "_finish_stop", lambda pf, name, deadline: killed.extend(
        [] if not cli._pid_alive(0) else [name]))

    CliRunner().invoke(cli.main, ["stop"])

    assert killed == []


def test_detach_clears_a_stale_stop_file_and_passes_it_on(tmp_path, monkeypatch):
    _pid_setup(tmp_path, monkeypatch)
    monkeypatch.setattr(cli, "log_file", lambda: tmp_path / "log.txt")
    monkeypatch.setattr("keydaemon.loader.macro_path", lambda n: tmp_path / f"{n}.toml")
    monkeypatch.setattr(cli, "macro_path", lambda n: tmp_path / f"{n}.toml")
    (tmp_path / "afk.toml").write_text("")
    (tmp_path / "afk.stop").touch()  # would end the new run instantly
    commands = []

    class FakeProc:
        pid = 4242

    monkeypatch.setattr(cli.subprocess, "Popen", lambda cmd, **k: commands.append(cmd) or FakeProc())
    CliRunner().invoke(cli.main, ["run", "afk", "--detach"])

    assert not (tmp_path / "afk.stop").exists()
    assert commands[0][-2:] == ["--stop-file", str(tmp_path / "afk.stop")]


@pytest.mark.parametrize("trigger", ['type = "loop"', 'type = "manual"\nhotkey = "f6"'])
@pytest.mark.parametrize("step", ["press:shift", "tap:shift:30"])
def test_stop_file_ends_run_and_releases_held_key(tmp_path, monkeypatch, trigger, step):
    from unittest.mock import MagicMock

    from keydaemon import loader, runner
    from keydaemon.runner import HotkeyRunner

    macro = tmp_path / "hold.toml"
    macro.write_text(
        f'[trigger]\n{trigger}\n[behavior]\nevery = 60\nrepeat = -1\n'
        f'[actions]\nsequence = ["{step}"]\n'
    )
    monkeypatch.setattr(cli, "macro_path", lambda n: macro)
    monkeypatch.setattr(loader, "macro_path", lambda n: macro)

    down = threading.Event()
    log = []
    keyboard = MagicMock()
    keyboard.press.side_effect = lambda k: (log.append("down"), down.set())
    keyboard.release.side_effect = lambda k: log.append("up")
    ctrl = MagicMock(keyboard=keyboard)
    monkeypatch.setattr(runner, "_make_controller", lambda: ctrl)
    monkeypatch.setattr("pynput.keyboard.Controller", lambda: keyboard)

    stop_file = tmp_path / "hold.stop"

    def press_hotkey_then_ask_to_stop():
        if "hotkey" in trigger:
            while not (armed := [r for r in list(runner._ALL_RUNNERS)
                                 if isinstance(r, HotkeyRunner) and r._listener and not r._stopped]):
                time.sleep(0.01)
            armed[0]._on_activate()
        down.wait(5)
        stop_file.touch()

    helper = threading.Thread(target=press_hotkey_then_ask_to_stop, daemon=True)
    helper.start()
    start = time.monotonic()
    result = CliRunner().invoke(cli.main, ["run", "hold", "--stop-file", str(stop_file)])

    assert result.exit_code == 0, result.output
    assert log == ["down", "up"]
    assert time.monotonic() - start < 5


@pytest.mark.parametrize("is_profile", [False, True])
def test_stop_during_startup_runs_no_steps(tmp_path, monkeypatch, is_profile):
    from unittest.mock import MagicMock

    from keydaemon import loader, runner

    macro = tmp_path / "typer.toml"
    macro.write_text('[trigger]\ntype = "loop"\n[actions]\nsequence = ["type:hello"]\n')
    monkeypatch.setattr(cli, "macro_path", lambda n: macro)
    monkeypatch.setattr(loader, "macro_path", lambda n: macro)
    monkeypatch.setattr(loader, "is_profile", lambda n: is_profile)
    monkeypatch.setattr(loader, "load_profile", lambda n: ["typer"])
    make_controller = MagicMock()
    monkeypatch.setattr(runner, "_make_controller", make_controller)
    stop_file = tmp_path / "typer.stop"
    stop_file.touch()

    result = CliRunner().invoke(cli.main, ["run", "typer", "--stop-file", str(stop_file)])

    assert result.exit_code == 0, result.output
    make_controller.assert_not_called()  # no controller, so no input was sent


def test_stop_keeps_the_pid_file_of_a_run_started_meanwhile(tmp_path, monkeypatch):
    _pid_setup(tmp_path, monkeypatch)
    monkeypatch.setattr(cli, "STOP_TIMEOUT", 5)
    pf = tmp_path / "afk.pid"
    pf.write_text("111")
    checks = iter([True, False])

    def alive(pid):
        running = next(checks)
        if not running:
            pf.write_text("222")  # restarted just as the old run exited
        return running

    monkeypatch.setattr(cli, "_pid_alive", alive)
    CliRunner().invoke(cli.main, ["stop", "afk"])

    assert pf.read_text() == "222"


class _IdleProfile:
    is_running = False


def test_shut_down_releases_a_press_that_lands_after_the_sweep(monkeypatch):
    from unittest.mock import MagicMock

    from keydaemon import actions, profile

    with actions._held_lock:
        actions._held_keys.clear()
    keyboard = MagicMock()
    monkeypatch.setattr("pynput.keyboard.Controller", lambda: keyboard)
    monkeypatch.setattr(profile, "stop_all", lambda: actions._held_keys.update(a={object()}))

    cli._shut_down(_IdleProfile())

    keyboard.release.assert_called_once()
    assert actions._held_keys == {}


def test_shut_down_waits_for_a_macro_thread_to_finish_its_step():
    from keydaemon.runner import MACRO_THREAD_PREFIX

    finished = threading.Event()
    threading.Thread(
        target=lambda: (time.sleep(0.2), finished.set()),
        name=f"{MACRO_THREAD_PREFIX}test", daemon=True,
    ).start()

    cli._shut_down(_IdleProfile())

    assert finished.is_set()
