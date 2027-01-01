<p align="center">
  <img src="assets/logos/KeyDaemon_NoBack.png" width="260" alt="KeyDaemon — the daemon key">
</p>

# keydaemon

**A lightweight, programmable keyboard/mouse automation daemon** — a clean Python API and CLI instead of a GUI macro recorder. It runs quietly in the background: autoclickers, anti-AFK loops, text expansion, form filling, drawing, and pixel-watching.

!!! warning "Know where to point it"
    **Not for** kernel-level anti-cheat games (Valorant, Fortnite, PUBG).
    **Fine for** Minecraft, singleplayer/private servers, productivity, and desktop automation.

---

## Install

You need [Git](https://git-scm.com) and [uv](https://docs.astral.sh/uv/getting-started/installation/). uv downloads Python for you if you don't have it.

```bash
uv tool install git+https://github.com/MLMecham/keydeamon
keydaemon --help
```

If the `keydaemon` command isn't found, run `uv tool update-shell` and open a new terminal.

Built and tested on Windows first. Most of it should also work on macOS and Linux; macOS asks for Accessibility permission.

## The first 30 seconds

```bash
keydaemon run autoclicker
```

```text
First use of built-in preset 'autoclicker' - installed ...\macros\autoclicker.toml
Edit that file to customize; reset it with: keydaemon new autoclicker --from autoclicker --force
Emergency kill: <ctrl>+<shift>+<alt>+<f12>  (or: keydaemon stop)
Autoclicker preset.
Press F6 to start/stop. Press F8 to quit.
Running 'autoclicker'. Ctrl+C to stop.
```

Hover over your target, press ++f6++, and the daemon clicks ~4×/second with human-ish jitter until you press ++f6++ again. ++f8++ quits. The preset installed itself as an ordinary TOML file — edit it to make it yours.

## Make your own without Python

```bash
keydaemon new my_macro     # prints where the file is
keydaemon run my_macro
```

The new file lists every step a macro can use, commented out. Open it in any text editor and remove the first `#` on the lines you want. The [CLI guide](cli.md#toml-anatomy) explains the rest of the file.

## Build in Python, run from the CLI

Write a macro with the fluent builder, try it, then `.save()` it — that writes an ordinary TOML into your macros dir, and it becomes a first-class CLI macro:

```python
import keydaemon

# Hotkey-armed clicker: F6 toggles, F8 quits. Try it:
clicker = keydaemon.macro().every(0.1).click("left").loop().hotkey("f6").exit_key("f8")
clicker.run().join()

# Like it? Make it permanent:
clicker.save("clicker")
```

```bash
keydaemon run clicker            # from any terminal, from now on
keydaemon run clicker --detach   # or as a background process
```

To run a Python example, save it as `my_macro.py` and run:

```bash
uv run --with git+https://github.com/MLMecham/keydeamon my_macro.py
```

!!! note "End scripts with `.join()`"
    `.run()` starts the macro in the background and returns right away. **End your script with `.join()`**, or Python exits and takes the macro with it, possibly with a key still held down. On Windows, Ctrl+C can't interrupt `.join()`, so give looping macros an `exit_key`.

Saving again overwrites the file: your Python script is the source of truth. The file it writes is easy to read and edit by hand:

```toml
[meta]
name = "clicker"
exit_key = "f8"

[trigger]
type = "manual"
hotkey = "f6"
mode = "toggle"

[behavior]
every = 0.1
repeat = -1

[actions]
sequence = ["click:left"]
```

[More recipes — expansion, anti-AFK, form filling :material-arrow-right:](examples.md){ .md-button }

## Triggers — *when* a macro fires

| Trigger | How it starts | Builder / TOML |
|---|---|---|
| **Loop** | Immediately, on a timer | `.every(s).loop()`, `type = "loop"` |
| **Hotkey** | When you press a key (toggle or once) | `.hotkey(key, mode)`, `type = "manual"`, `hotkey`, `mode` |
| **Expand** | When you type a text pattern (bank many per macro) | `.expand(pattern, replace)` chained, `type = "expand"`, `[expansions]` |
| **Profile** | Starts several macros together | `type = "profile"`, `macros.run = [...]` |

## The daemon always lets go

Automation that injects input needs a way out that *cannot fail*. keydaemon's kill hierarchy is the core of its design — a reserved hardware combo no macro can bind or fake, sanctioned `stop:self` / `stop:all` actions for macros that need to bail out, and held-input tracking so a stopped macro never leaves a key stuck down.

[Read the safety model :material-arrow-right:](safety.md){ .md-button .md-button--primary }

## Where things live

```text
<user_data_dir>/keydaemon/     # %LOCALAPPDATA%\keydaemon\keydaemon on Windows
    macros/                    # one TOML per macro — presets install here too
    pids/                      # one PID file per detached run
    keydaemon.log              # output from --detach runs
```
