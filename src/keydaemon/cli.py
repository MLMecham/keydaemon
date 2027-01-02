from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
import threading
import time
import traceback
import warnings
from pathlib import Path

import click

from keydaemon import _windows
from keydaemon._paths import macro_path, macros_dir, pid_file, pids_dir, log_file
from keydaemon._types import GLOBAL_KILL_KEY
from keydaemon.errors import MacroError

# How `keydaemon stop` ends a detached run: it creates a stop file, the run
# notices, releases whatever it is holding, and exits by itself. Killing the
# process from outside would leave those keys stuck down, so that is only the
# fallback for a run that doesn't exit in time.
RUN_POLL = 0.2        # how often a run checks that it should still be going
SHUTDOWN_GRACE = 1.0  # how long a run waits for a macro to finish its current step
STOP_TIMEOUT = 3.0    # how long `stop` waits before killing; must exceed the two above


# Every step a macro can use, commented out, so a new file teaches the format.
# The descriptions are comments too: removing a line's first # leaves valid TOML.
STEP_EXAMPLES = """\
    # Steps run from top to bottom. Remove the first # on a line to use it.
    # "tap:space",                      # press and let go of a key
    # "tap:w:2",                        # the same, but hold it for 2 seconds
    # "press:shift",                    # hold down a key, or a mouse button (left, right, middle)
    # "release:shift",                  # let go of it
    # "type:hello world",               # type some text
    # "wait:0.5",                       # pause, in seconds
    # "click:left",                     # click (left, right, middle)
    # "click:left:2",                   # double-click
    # "move_to:500,300",                # move the mouse to a spot on the screen
    # "move_by:-50,0",                  # move the mouse from where it is now
    # "scroll:-3",                      # scroll down 3 (3 scrolls up)
    # "wait_for_color:500,300:#3A7D44", # wait until that spot is this color
    # "wait_for_color:500,300:#3A7D44:every=0.2:30",  # look every 0.2 seconds, give up after 30
    # "if_color:500,300:#3A7D44:then=heal:else=tap:a",  # check a color, then run a macro or one step
    # "if_color:100,900,300x50:#C0392B:min=30%:else=heal",  # the same for an area: is 30% this color?
    # "do:other_macro",                 # run another macro's steps
    # "next:round",                     # skip to the next round
    # "stop:self",                      # stop this macro
    # "stop:all",                       # stop everything
    # There are also if, else and repeat steps:
    # https://mlmecham.github.io/keydaemon/cli/#checks-and-if-steps"""

MACRO_TEMPLATES = {
    "loop": """\
[meta]
name = "{name}"
description = ""
tags = []
enabled = true
start_on_boot = false

[trigger]
type = "loop"

[behavior]
every = 60       # seconds between runs
jitter = 5       # ± random seconds (anti-detection)
repeat = -1      # -1 = forever, N = run N times

[actions]
sequence = [
{steps}
]
""",
    "expand": """\
[meta]
name = "{name}"
description = ""
tags = []
enabled = true
start_on_boot = false

[trigger]
type = "expand"
# pattern = "///go"    # typing this runs the steps under [actions] instead

# Your snippet bank: type a pattern anywhere and it becomes the replacement.
# Add as many as you like — they all share one keyboard listener.
[expansions]
"///{name}" = "your replacement text here"
# "///sig" = "Your Name | you@example.com"
# "///gg"  = "good game, well played!"

# Only used by the pattern under [trigger].
[actions]
sequence = [
{steps}
]
""",
    "manual": """\
[meta]
name = "{name}"
description = ""
tags = []
enabled = true
start_on_boot = false

[trigger]
type = "manual"
hotkey = "f6"      # press this key to start/stop the sequence
mode = "toggle"    # "toggle" = press to start, press again to stop; "once" = one run per press (set repeat = 1)

[behavior]
every = 0.1        # seconds between repeats
jitter = 0.02      # ± random seconds
repeat = -1        # -1 = loop until toggled off, 1 = single pass, N = run N times

[actions]
sequence = [
{steps}
]
""",
    "profile": """\
[meta]
name = "{name}"
type = "profile"
exit_key = "f11"   # press this key to stop all macros in this profile
start_on_boot = false

[macros]
run = [
{macros}
]
""",
}


class _Commands(click.Group):
    """Shows a mistake in a macro as one sentence instead of a Python traceback."""

    def invoke(self, ctx: click.Context) -> object:
        try:
            return super().invoke(ctx)
        except MacroError as e:
            raise click.ClickException(str(e)) from None


@click.group(cls=_Commands)
@click.version_option(package_name="keydaemon")
def main() -> None:
    """keydaemon - background daemon for keyboard/mouse automation."""
    # Plain sentences instead of Python's file name, line number and source line.
    warnings.showwarning = lambda message, *_, **__: click.echo(f"Warning: {message}", err=True)


@main.command()
@click.argument("name")
@click.option("--detach", is_flag=True, help="Run in background (detached from terminal).")
@click.option("--stop-file", type=click.Path(path_type=Path), default=None, hidden=True)
def run(name: str, detach: bool, stop_file: Path | None) -> None:
    """Run a macro, profile, or built-in preset by name.

    TOML files in the macros directory always win; a built-in preset of that
    name is installed as a TOML on first run so it can be edited like any macro.
    """
    _ensure_macro_exists(name)
    _refuse_if_disabled(name)
    from keydaemon.loader import is_profile, load_macro
    from keydaemon.profile import Profile, build_profile
    from keydaemon.runner import DaemonRunner, HotkeyRunner, make_runner

    if detach:
        # Load it here first: a mistake would otherwise only show up in the log.
        build_profile(name) if is_profile(name) else load_macro(name)
        _run_detached(name)
        return

    def say_run(macro: str, what: str) -> None:
        click.echo(f"'{macro}' {what}.")

    failed: list[str] = []

    def say_error(macro: str, error: Exception) -> None:
        failed.append(macro)
        click.echo(f"Error: '{macro}' stopped early. {error}", err=True)
        if not isinstance(error, (TimeoutError, ValueError)):  # not something the macro did
            traceback.print_exception(type(error), error, error.__traceback__)

    def asked_to_stop() -> bool:
        return stop_file is not None and stop_file.exists()

    click.echo(f"Emergency kill: {GLOBAL_KILL_KEY}")

    running_profile = is_profile(name)
    if running_profile:
        p, loaded = build_profile(
            name,
            on_macro_exit=lambda macro: click.echo(f"Stopped '{macro}' (its exit key was pressed)."),
            on_run=say_run,
            on_error=say_error,
        )
        if asked_to_stop():
            return  # stopped while still loading: don't run a single step
        p.start()
        click.echo(f"Running profile '{name}' with {len(loaded)} macro(s). Ctrl+C to stop.")
        if p.exit_key:
            click.echo(f"Press {_fmt_key(p.exit_key)} to stop everything.")
        for skipped in p.skipped:
            click.echo(f"  {skipped}: skipped, it's disabled. Turn it on with: keydaemon enable {skipped}")
        for lm in loaded:
            controls = _controls_line(lm, in_profile=True)
            if controls:
                click.echo(f"  {lm.name}: {controls}")
    else:
        lm = load_macro(name)
        p = Profile(name=name, exit_key=lm.exit_key)
        runner = make_runner(lm)
        if isinstance(runner, HotkeyRunner):
            runner.on_run = lambda what: say_run(name, what)
        runner.on_error = lambda error: say_error(name, error)
        p.add_runner(runner)
        if asked_to_stop():
            return  # stopped while still loading: don't run a single step
        p.start()
        if lm.description:
            click.echo(lm.description)
        controls = _controls_line(lm)
        if controls:
            click.echo(controls)
        click.echo(f"Running '{name}'. Ctrl+C to stop.")

    try:
        while p.is_running and not asked_to_stop():
            time.sleep(RUN_POLL)
    except KeyboardInterrupt:
        click.echo("\nStopping...")
    else:
        if running_profile and not asked_to_stop():
            click.echo(_why_profile_closed(p, name))
    _shut_down(p)
    if failed and not running_profile and isinstance(runner, DaemonRunner):
        sys.exit(1)


def _why_profile_closed(profile, name: str) -> str:
    if profile.stopped_by == "exit_key":
        return f"Profile '{name}' closed: {_fmt_key(profile.exit_key)} was pressed."
    if profile.stopped_by == "kill_key":
        return f"Profile '{name}' closed: the emergency kill keys were pressed."
    return f"Profile '{name}' closed: all of its macros have stopped."


def _shut_down(profile) -> None:
    """Stop every macro, giving each a moment to finish the step it is on.

    Macro threads are daemon threads, so exiting right away could cut a tap off
    between its press and its release and leave that key down.
    """
    from keydaemon.profile import stop_all
    from keydaemon.runner import MACRO_THREAD_PREFIX, _release_all_inputs

    stop_all()
    deadline = time.monotonic() + SHUTDOWN_GRACE
    while time.monotonic() < deadline and (
        profile.is_running
        or any(t.name.startswith(MACRO_THREAD_PREFIX) for t in threading.enumerate())
    ):
        time.sleep(0.02)
    # A press: that was already under way when stop_all() ran lands after its sweep.
    _release_all_inputs()
    if _windows.unsure_releases():
        click.echo(
            "Stopped. An admin window is focused, so a key might still be held down. "
            "Click a normal window and keydaemon will let go of it."
        )


@main.command()
@click.argument("name")
@click.option("--delay", type=click.FloatRange(min=0, max=3600), default=0, metavar="SECONDS",
              help="Wait first, so you can switch to another window.")
@click.option("--save", type=click.Path(path_type=Path), metavar="FILE.png",
              help="Also save a screenshot of every monitor, to check again later with --image.")
@click.option("--image", type=click.Path(exists=True, dir_okay=False, path_type=Path), metavar="FILE",
              help="Look at a saved screenshot instead of the screen.")
def check(name: str, delay: float, save: Path | None, image: Path | None) -> None:
    """Show what a macro sees on the screen right now, and what it would do.

    Nothing is pressed or clicked. Every check is shown with its answer, how long it took
    and the numbers behind it, to help you choose min= and tolerance=.
    """
    from keydaemon.loader import is_profile, load_macro
    from keydaemon.report import describe
    from keydaemon.screen import Screenshot, read_sample

    if delay != delay:  # "nan" counts as a number
        raise click.UsageError("--delay needs a number of seconds.")
    if image and (save or delay):
        raise click.UsageError("--image looks at a saved file, so --save and --delay don't go with it.")
    if save and save.suffix.lower() != ".png":
        raise click.UsageError("--save needs a file name ending in .png, which keeps colors exact.")
    if save and save.exists():
        raise click.ClickException(f"{save} already exists.")
    if is_profile(name):
        raise click.ClickException(f"'{name}' is a profile. Check one of its macros instead.")
    load_macro(name)  # before waiting, in case there is a mistake in it
    if delay:
        click.echo(f"Looking in {delay:g} seconds...")
        time.sleep(delay)

    read = read_sample
    if image:
        try:
            shot, ours = Screenshot.open(image)
        except Exception:  # Pillow has many ways to say so
            raise click.ClickException(f"{image} isn't a picture that can be opened.") from None
        if not ours:
            click.echo(
                "Warning: keydaemon didn't take this screenshot, so positions are counted from its "
                "top-left corner. They're off if a monitor is left of or above your main one.",
                err=True,
            )
        read = shot.read_sample
    elif save:
        try:
            shot = Screenshot.take()
            with save.open("xb") as file:
                shot.save(file)
        except OSError as e:
            raise click.ClickException(f"Couldn't save {save}: {e.strerror or e}") from None
        click.echo(f"Saved {save}. It shows everything on your screens, so mind who you share it with.")
        read = shot.read_sample  # so that what is shown here is what the file has
    try:
        for line in describe(name, read, from_file=bool(image or save)):
            click.echo(line)
    except ValueError as e:
        raise click.ClickException(str(e)) from None


@main.command()
@click.argument("name", required=False)
def stop(name: str | None) -> None:
    """Stop a detached macro/profile by name, or all of them if no name given."""
    if name is not None:
        _stop_all_of([(pid_file(name), name)])
        return
    files = sorted(pids_dir().glob("*.pid"))
    if not files:
        click.echo("No running keydaemon processes found.")
        return
    _stop_all_of([(f, f.stem) for f in files])


@main.command(name="list")
def list_macros() -> None:
    """List all macros in the keydaemon data directory."""
    from keydaemon.loader import (
        check_file, is_enabled, is_profile, list_macros, load_profile,
    )
    names = list_macros()
    if not names:
        click.echo(f"No macros in {macros_dir()} — only built-in presets:")
    for name in names:
        tag = ""
        try:
            if is_profile(name):
                members = [
                    m if macro_path(m).exists() else f"{m} (missing)" for m in load_profile(name)
                ]
                tag = f" [profile: {', '.join(members) or 'empty'}]"
            if not is_enabled(name):
                tag += " [disabled]"
            if macro_path(name).exists():
                check_file(name)
        except MacroError as e:
            tag += f" [needs fixing: {e}]"
        pid = _read_pid(pid_file(name))
        if pid is not None:
            if _pid_alive(pid):
                tag += f" [running, PID {pid}]"
            else:
                pid_file(name).unlink(missing_ok=True)  # stale — process is gone
        click.echo(f"  {name}{tag}")
    from keydaemon.presets import available
    for pname in available():
        if pname not in names:
            click.echo(f"  {pname} [built-in preset - installs as TOML on first run]")


@main.command()
@click.argument("name")
@click.option("--type", "macro_type", default=None,
              type=click.Choice(["loop", "expand", "manual", "profile"]),
              help="Type of macro to scaffold (default: loop, or profile with --macros).")
@click.option("--macros", default=None, metavar="NAME,NAME,...",
              help="Make a profile that starts these macros together.")
@click.option("--from", "from_preset", default=None, metavar="PRESET",
              help="Generate from a built-in preset instead of a blank template.")
@click.option("--force", is_flag=True,
              help="Overwrite an existing macro file (e.g. to reset a preset to defaults).")
def new(
    name: str, macro_type: str | None, macros: str | None, from_preset: str | None, force: bool
) -> None:
    """Create a new macro file from a template or a built-in preset."""
    if macros is not None and (from_preset is not None or macro_type not in (None, "profile")):
        raise click.UsageError("--macros makes a profile; it can't be used with --from or another --type.")
    if from_preset is not None:
        from keydaemon.export import install_preset
        try:
            path = install_preset(from_preset, as_name=name, force=force)
        except (ValueError, FileExistsError) as e:
            click.echo(f"Error: {e}", err=True)
            sys.exit(1)
        click.echo(f"Created {path} from preset '{from_preset}'")
        return
    path = macro_path(name)
    if path.exists() and not force:
        click.echo(f"Error: {path} already exists (use --force to overwrite).", err=True)
        sys.exit(1)
    if macros is not None:
        macro_type = "profile"
        members = _check_members(name, macros)
        member_lines = "\n".join(f'    "{m}",' for m in members)
    else:
        members = []
        member_lines = '    # "macro_one",\n    # "macro_two",'
    content = MACRO_TEMPLATES[macro_type or "loop"].format(
        name=name, steps=STEP_EXAMPLES, macros=member_lines
    )
    path.write_text(content, encoding="utf-8")
    click.echo(f"Created {path}")
    if members:
        click.echo(f"Start {', '.join(members)} together with: keydaemon run {name}")


@main.command()
@click.argument("name", required=False)
@click.option("--color", "color_mode", is_flag=True, help="Record pixel color instead of click positions.")
@click.option("--force", is_flag=True,
              help="Replace an existing macro, e.g. to redo a recording.")
@click.option("--keys", is_flag=True, help="Record key presses too. They are saved as plain text.")
@click.option("--stop-key", default=None, metavar="KEY",
              help="Key that ends the recording (default: esc, or f10 with --keys).")
@click.option("--pause", type=click.FloatRange(min=0), default=None, metavar="SECONDS",
              help="Wait this long between inputs instead of as long as you did. 0 for no wait.")
@click.option("--checks", is_flag=True,
              help="On playback, wait for each spot to look the same before clicking it.")
@click.option("--pictures", type=click.Path(file_okay=False, path_type=Path), metavar="FOLDER",
              help="Save a screenshot of every monitor at each click, for keydaemon check --image.")
def capture(
    name: str | None, color_mode: bool, force: bool, keys: bool, stop_key: str | None,
    pause: float | None, checks: bool, pictures: Path | None,
) -> None:
    """Record mouse clicks, key presses or pixel colors into a macro file."""
    if color_mode and (keys or stop_key is not None or pause is not None or checks or pictures):
        raise click.UsageError(
            "--color can't be used with --keys, --stop-key, --pause, --checks or --pictures."
        )
    if pictures and pictures.exists() and any(pictures.iterdir()):
        raise click.ClickException(f"{pictures} already has files in it. Pick a new folder.")
    if name is None:
        name = click.prompt("Name for this macro").strip()
    path = macro_path(name)
    if path.exists() and not force:  # before recording, so no clicks are wasted
        click.echo(f"Error: {path} already exists (use --force to record over it).", err=True)
        sys.exit(1)
    if color_mode:
        _capture_color(name)
        return
    from pynput.keyboard import Key

    stop_key = (stop_key or ("f10" if keys else "esc")).lower()
    if len(stop_key) > 1 and not hasattr(Key, stop_key):
        raise click.UsageError(f"Unknown key for --stop-key: '{stop_key}'. Try one like f12.")
    _capture_inputs(name, keys, stop_key, pause, checks, pictures)


@main.command()
@click.argument("name")
def enable(name: str) -> None:
    """Let a disabled macro or profile run again."""
    _set_enabled(name, True)


@main.command()
@click.argument("name")
def disable(name: str) -> None:
    """Stop a macro or profile from being started, without deleting it."""
    _set_enabled(name, False)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _fmt_key(key: str) -> str:
    """Human display for a key binding: 'f6' -> 'F6', '<ctrl>+x' -> 'CTRL+X'."""
    return "+".join(part.strip("<>").upper() for part in key.split("+"))


def _controls_line(lm, in_profile: bool = False) -> str:
    """Describe a LoadedMacro's controls, derived from its actual bindings so
    the text can never disagree with what the keys really do."""
    parts: list[str] = []
    if lm.trigger_type == "expand":
        expansions = getattr(lm, "expansions", {}) or {}
        if expansions:
            parts.append(
                "Expansions armed: " + ", ".join(f"'{p}'" for p in expansions) + "."
            )
        if lm.expand_pattern:
            parts.append(f"Type '{lm.expand_pattern}' to trigger.")
    if lm.hotkey:
        if lm.hotkey_mode == "once":
            parts.append(f"Press {_fmt_key(lm.hotkey)} to fire once per press.")
        else:
            parts.append(f"Press {_fmt_key(lm.hotkey)} to start/stop.")
    elif lm.trigger_type != "expand":
        parts.append("Starts immediately.")
    if lm.exit_key:
        what = "stop only this macro" if in_profile else "quit"
        parts.append(f"Press {_fmt_key(lm.exit_key)} to {what}.")
    return " ".join(parts)


def _check_members(profile_name: str, macros: str) -> list[str]:
    """Parse `--macros a,b` and make sure a profile can run every one of them.

    Reports all problems at once and changes nothing if there are any.
    """
    from keydaemon.loader import is_profile, list_macros
    from keydaemon.presets import available

    members = list(dict.fromkeys(m.strip() for m in macros.split(",") if m.strip()))
    problems = [] if members else ["--macros needs at least one macro name."]
    missing = False
    for m in members:
        if m == profile_name:
            problems.append(f"'{m}' can't contain itself.")
        elif is_profile(m):
            problems.append(f"'{m}' is a profile, and a profile can only contain macros.")
        elif not macro_path(m).exists() and m not in available():
            problems.append(f"No macro named '{m}'.")
            missing = True
    if missing:
        usable = [n for n in list_macros() if n != profile_name and _is_macro(n)]
        usable += [n for n in available() if n not in usable]
        problems.append(f"Available: {', '.join(usable)}")
    if problems:
        click.echo("Error: " + "\n".join(problems), err=True)
        sys.exit(1)
    for m in members:
        _ensure_macro_exists(m)  # a built-in preset becomes a file the profile can load
    return members


def _is_macro(name: str) -> bool:
    from keydaemon.loader import is_profile

    try:
        return not is_profile(name)
    except MacroError:
        return False  # its own mistakes matter when it is used, not here


def _ensure_macro_exists(name: str) -> None:
    """Make sure `run` has a TOML to load: install the built-in preset of that
    name on first run, or exit with an error naming what IS available."""
    if macro_path(name).exists():
        return
    from keydaemon.presets import available

    presets = available()
    if name not in presets:
        click.echo(
            f"Error: no macro or built-in preset named '{name}'.\n"
            f"Macros dir: {macros_dir()}\n"
            f"Built-in presets: {', '.join(presets)}",
            err=True,
        )
        sys.exit(1)
    from keydaemon.export import install_preset

    path = install_preset(name)
    click.echo(f"First use of built-in preset '{name}' - installed {path}")
    click.echo(f"Edit that file to customize; reset it with: keydaemon new {name} --from {name} --force")


def _refuse_if_disabled(name: str) -> None:
    """Exit with an error if `name` is switched off, or is a profile whose macros all are."""
    from keydaemon.loader import is_enabled, is_profile, load_profile

    if not is_enabled(name):
        click.echo(f"Error: '{name}' is disabled. Turn it on with: keydaemon enable {name}", err=True)
        sys.exit(1)
    members = load_profile(name) if is_profile(name) else []
    if members and not any(is_enabled(m) for m in members):
        click.echo(f"Error: every macro in '{name}' is disabled: {', '.join(members)}", err=True)
        sys.exit(1)


def _run_detached(name: str) -> None:
    pf = pid_file(name)
    existing = _read_pid(pf)
    if existing is not None and _pid_alive(existing):
        click.echo(
            f"Error: '{name}' is already running (PID {existing}). "
            f"Stop it first: keydaemon stop {name}",
            err=True,
        )
        sys.exit(1)

    stop_file = _stop_file(pf)
    stop_file.unlink(missing_ok=True)  # left over from an interrupted `stop`
    cmd = [sys.executable, "-m", "keydaemon", "run", name, "--stop-file", str(stop_file)]
    log = log_file().open("a")
    if sys.platform == "win32":
        proc = subprocess.Popen(
            cmd,
            stdout=log,
            stderr=log,
            creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
        )
    else:
        proc = subprocess.Popen(cmd, stdout=log, stderr=log, start_new_session=True)
    pf.write_text(str(proc.pid))
    click.echo(f"Running '{name}' in background. PID: {proc.pid}")
    click.echo(f"Emergency kill: {GLOBAL_KILL_KEY}  (or: keydaemon stop {name})")
    click.echo(f"Logs: {log_file()}")


def _read_pid(pf: Path) -> int | None:
    if not pf.exists():
        return None
    try:
        return int(pf.read_text().strip())
    except (ValueError, OSError):
        return None


def _pid_alive(pid: int) -> bool:
    """True if a process with this PID is still running.

    NEVER use os.kill(pid, 0) on Windows — any sig other than the two console
    events calls TerminateProcess, i.e. it would KILL the process we're probing.
    """
    if sys.platform == "win32":
        import ctypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
            return bool(ok) and code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # exists, just not ours


def _kill_pid(pid: int) -> None:
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], check=False, capture_output=True)
    else:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass


def _stop_file(pf: Path) -> Path:
    """The file whose existence asks the run recorded in `pf` to shut down."""
    return pf.with_suffix(".stop")


def _stop_all_of(targets: list[tuple[Path, str]]) -> None:
    """Ask every run to stop first, then wait, so the waits overlap."""
    for pf, _ in targets:
        pid = _read_pid(pf)
        if pid is not None and _pid_alive(pid):
            _stop_file(pf).touch()
    deadline = time.monotonic() + STOP_TIMEOUT
    for pf, name in targets:
        _finish_stop(pf, name, deadline)


def _finish_stop(pf: Path, name: str, deadline: float) -> None:
    pid = _read_pid(pf)
    if pid is None:
        click.echo(f"No running process for '{name}'.")
        return
    if not _stop_file(pf).exists():
        click.echo(f"'{name}' was already stopped (cleaning up stale PID {pid}).")
    else:
        while (alive := _pid_alive(pid)) and time.monotonic() < deadline:
            time.sleep(0.05)
        if alive:
            _kill_pid(pid)
            click.echo(
                f"Force-stopped '{name}' (PID {pid}): it didn't shut down in time. "
                f"If a key or mouse button seems stuck, press it once."
            )
        else:
            click.echo(f"Stopped '{name}' (PID {pid}).")
    if _read_pid(pf) == pid:  # not if the same name was started again meanwhile
        pf.unlink(missing_ok=True)
        _stop_file(pf).unlink(missing_ok=True)


def _toml_string(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _write_recording(path: Path, name: str, steps: list[str]) -> None:
    """Save recorded steps as a hotkey macro that plays them once per press."""
    content = MACRO_TEMPLATES["manual"].format(
        name=name, steps="\n".join(f"    {_toml_string(s)}," for s in steps)
    )
    path.write_text(content.replace("repeat = -1 ", "repeat = 1  "), encoding="utf-8")


def _say_how_to_play(name: str) -> None:
    click.echo(f"To play it: keydaemon run {name}, then press F6.")


def _capture_inputs(
    name: str, keys: bool, stop_key: str, pause: float | None, checks: bool = False,
    pictures: Path | None = None,
) -> None:
    from pynput.keyboard import Listener as KBListener
    from pynput.mouse import Button, Listener

    from keydaemon.recorder import (
        CHECK_TIMEOUT, ClickPictures, ClickWatcher, Recorder, key_name,
    )

    recorder = Recorder()
    watcher = ClickWatcher(recorder, say=click.echo) if checks else None
    album = ClickPictures(pictures, say=click.echo) if pictures else None
    if pictures:
        try:
            pictures.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            raise click.ClickException(f"Can't make the folder {pictures}: {e.strerror}") from None
        click.echo("Saving a picture of all your screens at each click, so close anything private.")
    for helper in (watcher, album):
        if helper is not None:
            helper.start()

    if keys:
        click.echo(f"Recording clicks and keys. Press {_fmt_key(stop_key)} when done.")
        click.echo("Everything you type is saved as plain text, so don't type passwords.")
    else:
        click.echo(f"Click positions to record. Press {_fmt_key(stop_key)} when done.")

    def on_click(x, y, button, pressed):
        if pressed and button == Button.left:
            if album is not None:
                album.clicked()
            event = recorder.click(x, y)
            if watcher is not None:
                watcher.clicked(event)
            click.echo(f"  Recorded: click at ({x}, {y})")

    def on_press(key):
        pressed = key_name(key, kl.canonical)
        if pressed == stop_key:
            return False
        if keys and pressed is None:
            click.echo(f"  Can't record this key: {key}")
        elif keys and recorder.key_down(pressed):
            click.echo(f"  Recorded: {pressed}")

    def on_release(key):
        released = key_name(key, kl.canonical)
        if released is not None:
            recorder.key_up(released)

    kl = KBListener(on_press=on_press, on_release=on_release)
    with Listener(on_click=on_click), kl:
        kl.join()
    for helper in (album, watcher):  # the album first, so it takes no more pictures
        if helper is not None:
            helper.finish()
    if pictures and not album.saved and not any(pictures.iterdir()):
        pictures.rmdir()

    steps = recorder.steps(pause)
    if not steps:
        click.echo("Nothing recorded.")
        return

    path = macro_path(name)
    _write_recording(path, name, steps)
    what = f"{recorder.clicks} click(s)"
    if keys:
        what += f" and {recorder.keys} key press(es)"
    click.echo(f"Saved {what} to {path}")
    if checks:
        click.echo(
            f"Each click waits up to {CHECK_TIMEOUT} seconds for its spot to look the same, and the "
            f"macro stops if it doesn't."
        )
    if album is not None and album.saved:
        click.echo(f"Saved {album.saved} picture(s) in {pictures}. They can show private things.")
    _say_how_to_play(name)


def _capture_color(name: str) -> None:
    from pynput.keyboard import Listener, Key
    from keydaemon.screen import get_pixel_hex, mouse_position

    recorded: list[tuple[int, int, str]] = []

    click.echo("Hover over a pixel and press F9 to record its color. ESC when done.")

    def on_key(key):
        if key == Key.f9:
            x, y = mouse_position()
            hex_color = get_pixel_hex(x, y)
            recorded.append((x, y, hex_color))
            click.echo(f"  Recorded: {hex_color} at ({x}, {y})")
        elif key == Key.esc:
            return False

    with Listener(on_press=on_key) as kl:
        kl.join()

    if not recorded:
        click.echo("Nothing recorded.")
        return

    path = macro_path(name)
    _write_recording(path, name, [f"wait_for_color:{x},{y}:{c}" for x, y, c in recorded])
    click.echo(f"Saved {len(recorded)} color check(s) to {path}")
    _say_how_to_play(name)


def _with_enabled(text: str, value: bool) -> str:
    """The macro file `text` with [meta] enabled set, and everything else untouched."""
    line = f"enabled = {'true' if value else 'false'}"
    header = re.search(r"^[ \t]*\[[ \t]*meta[ \t]*\].*$", text, re.M)
    if header is None:
        return f"[meta]\n{line}\n\n{text}"
    before, rest = text[:header.end()], text[header.end():]
    next_table = re.search(r"^[ \t]*\[", rest, re.M)
    end = next_table.start() if next_table else len(rest)
    meta, found = re.subn(
        r"^([ \t]*)enabled[ \t]*=[ \t]*(?:true|false)", rf"\g<1>{line}", rest[:end], flags=re.M
    )
    return before + (meta if found else f"\n{line}{meta}") + rest[end:]


def _set_enabled(name: str, value: bool) -> None:
    path = macro_path(name)
    if not path.exists():
        click.echo(f"Error: macro '{name}' not found.", err=True)
        sys.exit(1)
    text = path.read_text(encoding="utf-8-sig")
    path.write_text(_with_enabled(text, value), encoding="utf-8")
    click.echo(f"{'Enabled' if value else 'Disabled'} '{name}'.")
