<p align="center">
  <img src="https://raw.githubusercontent.com/MLMecham/keydaemon/main/docs/assets/logos/KeyDaemon_NoBack.png" width="220" alt="KeyDaemon logo">
</p>

# keydaemon

A lightweight, programmable keyboard/mouse automation daemon for personal use — a clean Python API and CLI instead of a GUI macro recorder. It runs quietly in the background: text expansion, anti-AFK loops, form filling, autoclickers, drawing, and pixel-watching.

> **Not for** kernel-level anti-cheat games (Valorant, Fortnite, PUBG). **Fine for** Minecraft, singleplayer/private servers, productivity, and desktop automation.

---

## Install

You need [uv](https://docs.astral.sh/uv/getting-started/installation/). uv downloads Python for you if you don't have it.

```bash
uv tool install keydaemon
keydaemon --help
```

If the `keydaemon` command isn't found, run `uv tool update-shell` and open a new terminal. Already have Python? `pip install keydaemon` works too.

Built and tested on Windows first. Full guide: [mlmecham.github.io/keydaemon](https://mlmecham.github.io/keydaemon/)

---

## Quick start

### Without Python

```bash
keydaemon run autoclicker     # F6 starts and stops clicking, F8 quits
keydaemon new my_macro        # make your own: prints where the file is
keydaemon run my_macro
```

The new file lists every step a macro can use, commented out. Open it in any text editor and remove the first `#` on the lines you want.

### Python API — the fluent builder

To run a Python example, save it as `my_macro.py` and run:

```bash
uv run --with keydaemon my_macro.py
```

Everything is built with `keydaemon.macro()` and runs when you call `.run()`:

```python
import keydaemon

# Press space every 60s (±5s jitter) until you press F8:
keydaemon.macro().every(60).jitter(5).tap("space").loop().exit_key("f8").run().join()

# Hold shift, tap A, release shift:
keydaemon.macro().press("shift").tap("a").release("shift").run().join()

# Move, click, and type:
keydaemon.macro().move_to(234, 456).click().type("hello").run().join()
```

`.run()` starts the macro in the background and returns right away. **End your script with `.join()`**, or Python exits and takes the macro with it, possibly with a key still held down. On Windows, Ctrl+C can't interrupt `.join()`, so give looping macros an `exit_key`.

To stop from code instead:

```python
runner = keydaemon.macro().every(30).tap("space").loop().run()
runner.stop()          # stop this macro
keydaemon.stop_all()   # stop every macro this script started
```

### Autoclicker (toggle hotkey)

The autoclicker is armed behind a hotkey: it sits idle until you press the toggle key, clicks while on, and toggles off on the next press — the process stays alive the whole time.

```python
import keydaemon
keydaemon.preset("autoclicker").run().join()
```

- **F6** → start/stop clicking (hover your cursor over the target first)
- **F8** → quit

Run it straight from the preset file:

```bash
uv run --with keydaemon python -m keydaemon.presets.autoclicker
```

Or use the configurable script (clicks-per-second, button, double-click, keys) in [`examples/autoclicker.py`](https://github.com/MLMecham/keydaemon/blob/main/examples/autoclicker.py).

---

## Triggers — *when* a macro fires

| Trigger | How it starts | Builder / TOML |
|---|---|---|
| **Loop** | Immediately, on a timer | `.every(s).loop()`, `type = "loop"` |
| **Hotkey** | When you press a key (toggle or once) | `.hotkey(key, mode)`, `type = "manual"`, `hotkey`, `mode` |
| **Expand** | When you type a text pattern (bank many per macro) | `.expand(pattern, replace)` chained, `type = "expand"`, `[expansions]` |
| **Profile** | Starts several macros together | `type = "profile"`, `macros.run = [...]` |

### Hotkey toggle in detail

```python
# Press F6 to start the loop, press F6 again to stop. Esc quits the program.
keydaemon.macro().every(0.1).click("left").loop().hotkey("f6").exit_key("esc").run().join()
```

- `mode="toggle"` (default) — same key starts and stops, repeatedly.
- `mode="once"`: each press runs the macro through its `repeat` count, and presses are ignored until it finishes. Don't combine it with `.loop()`: the hotkey couldn't stop it.

Because the program stays armed between presses, the toggle key *is* your start button — there's no startup countdown to race.

---

## Tools — *what* a macro does (actions)

### Keyboard
| Builder | Description |
|---|---|
| `.tap("w")` | Press + release (random 40–80 ms hold by default) |
| `.tap("w", 0.15)` | Press + release with an explicit hold |
| `.press("shift")` | Press and hold (until released) |
| `.release("shift")` | Release a held key |
| `.type("hello world")` | Type a string |
| `.sequence(["w","a","s","d"])` | Tap several keys in order |

### Mouse
| Builder | Description |
|---|---|
| `.move_to(x, y)` | Teleport cursor to an absolute position (±5 px jitter) |
| `.move_by(dx, dy)` | Relative move (use while a button is held, for drags) |
| `.move_to(x, y, smooth=True)` | Curved, multi-step movement |
| `.click("left")` | Click at the current position |
| `.click("left", count=2)` | Double-click |
| `.scroll(3)` / `.scroll(-3)` | Scroll up / down |
| `.drag_to(x1,y1,x2,y2)` | Move, hold left, smooth-drag, release |

`press`/`release` work for both keys and mouse buttons (`"left"`, `"right"`, `"middle"`).

### Screen conditions
| Builder | Description |
|---|---|
| `.wait_for_color(x, y, "#3A7D44")` | Pause until the pixel matches a color |
| `.wait_for_color(x, y, "#3A7D44", timeout=30)` | Same, but give up after 30 s: the macro stops with an error |
| `.wait_for_color(x, y, "#3A7D44", every=0.2)` | Check every 0.2 s instead of every 0.5 s |
| `.if_color(x, y, "#3A7D44", then="heal", otherwise="tap:a")` | Check once, then run a saved macro or one step |
| `.if_color(x, y, "#C0392B", size=(300, 50), min_percent=30, otherwise="heal")` | Check an area: is at least 30% of it this color? |
| `.check("enemy", x, y, "#C0392B")` | Name a question about the screen, for the steps below |
| `.if_("enemy and not in_menu", "attack")` | Run a macro, a step or a list of steps if it's true. Add `within=20` to keep looking |
| `.else_if("in_menu", "tap:esc")` / `.else_("tap:w")` | Otherwise |
| `.repeat_steps(3, ["tap:e", "wait:0.5"])` / `.skip_rest()` | Repeat a few steps / skip to the next round |

### Timing & anti-detection
| Builder | Description |
|---|---|
| `.every(seconds)` | Delay between loop iterations |
| `.jitter(seconds)` | ± random wobble added to the interval |
| `.loop()` / `.loop(n)` | Run forever / `n` times |
| `.repeat(n)` | Alias for a finite count |

Tap durations and `move_to` landing points are randomized by default, so output isn't perfectly robotic.

---

## Stopping safely

keydaemon is built so a runaway thread can't survive. Every runner auto-registers in a global backstop, and `stop()` is idempotent and cascades to any child it owns.

| Key / call | Scope |
|---|---|
| `exit_key("esc")` | Stop this macro. In a profile file, it stops every macro in the profile |
| Toggle hotkey (e.g. `F6`) | Pause/resume the clicker (program stays alive) |
| **Ctrl + Shift + Alt + F12** | Emergency kill — stops **every** macro, always |
| `keydaemon.stop_all()` | Stop every macro in this Python program |
| `keydaemon stop` | Stop every macro started with `--detach` |

When a macro stops, only the keys and mouse buttons it was *holding* are released, so a plain clicker sends no stray events on stop.

---

## CLI

Macros live as TOML files in your OS data dir (`%LOCALAPPDATA%\keydaemon\keydaemon\macros\` on Windows).

```bash
keydaemon run my_macro              # run a macro or profile (Ctrl+C to stop)
keydaemon run my_macro --detach     # run in the background
keydaemon stop                      # stop all detached runs
keydaemon check fight              # show what a macro sees on the screen, without pressing anything
keydaemon list                      # list macros, and what each profile starts
keydaemon check fight               # show what a macro sees on the screen, pressing nothing
keydaemon new my_macro --type manual  # scaffold a hotkey macro (loop/expand/manual/profile)
keydaemon new my_session --macros a,b  # profile that runs several macros together
keydaemon capture my_macro          # click-to-record mouse positions
keydaemon capture my_macro --keys   # record key presses too (F10 when done)
keydaemon capture my_macro --color  # hover + F9 to record pixel colors
keydaemon capture my_macro --force  # record again over an existing macro
keydaemon disable my_macro          # keep a macro, but don't let it start (undo: enable)
```

A hotkey-toggle clicker as a TOML macro (`keydaemon new clicker --type manual`):

```toml
[trigger]
type = "manual"
hotkey = "f6"      # press to start/stop
mode = "toggle"

[behavior]
every = 0.1
jitter = 0.02
repeat = -1        # -1 = loop until toggled off

[actions]
sequence = ["click:left"]
```

---

## Built-in presets

| Preset | What it does |
|---|---|
| `autoclicker` | Toggle-hotkey left-clicker (F6 toggles, F8 quits) |
| `minecraft_afk` | Singleplayer anti-AFK: nudge forward/back/jump every ~4.5 min |

```python
keydaemon.preset("autoclicker").run().join()
keydaemon.preset("minecraft_afk").exit_key("f8").run().join()
```

---

## Examples

- [`examples/autoclicker.py`](https://github.com/MLMecham/keydaemon/blob/main/examples/autoclicker.py): configurable autoclicker (rate, button, keys)
- [`examples/flower.py`](https://github.com/MLMecham/keydaemon/blob/main/examples/flower.py): draws a rose-curve flower in a browser sketch app

Want to help? See [CONTRIBUTING.md](https://github.com/MLMecham/keydaemon/blob/main/CONTRIBUTING.md). Design notes and the roadmap are in [PLAN.md](https://github.com/MLMecham/keydaemon/blob/main/PLAN.md).

---

## Documentation site

The docs are an [MkDocs Material](https://squidfunk.github.io/mkdocs-material/) site (pages in `docs/`, config in `mkdocs.yml`).

```bash
uv sync --extra docs          # install the docs toolchain
uv run mkdocs serve           # live-reload preview at http://127.0.0.1:8000
uv run mkdocs build           # static site into site/
```

GitHub publishes the site on every push to `main`.
