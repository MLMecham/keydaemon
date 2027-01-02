# keydaemon — Implementation Plan

## What It Is

A lightweight, programmable input automation daemon for personal use. Target audience: developers and power users who want a clean Python API and CLI instead of GUI macro recorders like AutoHotkey. Runs silently in the background, non-blocking, minimal resource usage (<30MB RAM, ~0% CPU at idle).

**Not for:** kernel-level anti-cheat games (Valorant, Fortnite, PUBG).
**Fine for:** Minecraft, singleplayer games, productivity, private servers, desktop automation.

---

## Core Mental Model

**Everything runs inside a profile — explicit or implicit.**

```
Profile (execution context)
│   owns: thread registry + exit key + stop_all()
│
├── starts → Loop macro      (sequence on a timer, forever or N times)
├── starts → Listener        (watches for trigger, fires sequence or do)
└── starts → Manual macro    (waits to be called explicitly or via hotkey)
                    ↓
            all three compose via:
            do (inline sub-sequences, load-time flattened, no new thread)
```

Running a single macro is just an implicit single-macro profile:
```bash
keydaemon run afk_jump
# internally: Profile(macros=["afk_jump"], exit_key="f12").start()
```

The profile owns the thread registry. `stop_all()` and the exit key are the same operation — kill all threads registered to this profile.

---

## Architecture: Three Layers

```
Layer 1: keydaemon (Python package + CLI)   ← build now
         Engine: key/mouse output, timing, jitter, text expansion, TOML loading
         CLI: keydaemon run/stop/list/new/capture

Layer 2: GUI app                             ← future
         System tray, macro browser/editor, startup toggle

Layer 3: OS integration                      ← future (via GUI)
         Windows registry / macOS launchd start-on-boot
```

---

## Storage: Folder of TOML Files

Location is OS-appropriate via `platformdirs.user_data_dir("keydaemon")`:
- **Windows:** `%LOCALAPPDATA%\keydaemon\keydaemon`
- **macOS:** `~/Library/Application Support/keydaemon`
- **Linux:** `~/.local/share/keydaemon`

```
<user_data_dir>/keydaemon/
    macros/
        afk_jump.toml      ← loop macro
        autofill_a.toml    ← expand listener
        open_inventory.toml ← manual macro (used as do sub-sequence)
        farm_sequence.toml ← loop macro (uses do:open_inventory)
        minecraft.toml     ← profile (starts multiple macros concurrently)
        autoclicker.toml   ← installed built-in preset (generated on first run)
    pids/
        afk_jump.pid       ← one PID file per detached run
    keydaemon.log          ← detached-run output
```

TOML is human-readable, built into Python 3.11+ (`tomllib`), no database or server needed. One file per macro, editable in any text editor.

---

## TOML File Schemas

### Loop Macro
```toml
[meta]
name = "AFK Jump"
description = "Keeps you active in Minecraft singleplayer"
author = "MLMecham"
version = "1.0"
created = 2026-05-31
tags = ["minecraft", "gaming", "afk"]
enabled = true
start_on_boot = false      # reserved for GUI — ignored by CLI now

[trigger]
type = "loop"

[behavior]
every = 270                # seconds between runs
jitter = 30                # ± random seconds (anti-detection)
repeat = -1                # -1 = forever, N = run N times

[actions]
sequence = [
    "tap:space",
    "wait:0.1",
    "tap:w",
    "wait:0.05",
    "tap:s",
]
```

### Text Expansion Listener
```toml
[meta]
name = "Snippets"
tags = ["text", "productivity"]
enabled = true
start_on_boot = false

[trigger]
type = "expand"

# A bank: many snippets share ONE keyboard listener and match buffer.
[expansions]
"///a"   = "Hello"
"///b"   = "cool dudes only"
"///sig" = "Your Name | you@example.com"
```

Single-pattern sugar (equivalent to a one-entry bank), and the action-firing
variant — `pattern` with an `[actions]` sequence instead of replacement text:

```toml
[trigger]
type = "expand"
pattern = "///reload"

[actions]
sequence = ["tap:f5"]
```

No pattern may appear inside any replacement (it would re-trigger forever) —
rejected at load time. Python: chain `.expand(pattern, replace)` calls to
build the bank; `replace=None` marks the one action-firing pattern.

### Manual Macro (reusable sub-sequence)
```toml
[meta]
name = "Open Inventory"
tags = ["minecraft"]
enabled = true

[trigger]
type = "manual"
hotkey = "f6"              # optional: press F6 to trigger

[actions]
sequence = [
    "move_to:500,300",
    "click:left",
    "wait:0.5",
]
```

### Macro using `do`
```toml
[meta]
name = "Farm Sequence"
type = "loop"

[behavior]
every = 10
jitter = 2

[actions]
sequence = [
    "do:open_inventory",   # runs open_inventory.toml inline (flattened at load time)
    "wait:0.5",
    "tap:e",
    "do:close_inventory",
]
```

### Profile
```toml
[meta]
name = "Minecraft Session"
type = "profile"
exit_key = "f12"           # press F12 to kill all threads in this profile
start_on_boot = false      # reserved for GUI

[macros]
run = ["afk_jump", "autofill_a", "farm_sequence"]
```

---

## `do` Sub-Macro Rules

- Any macro with a sequence (loop, manual) can call `do`
- Expand listeners can use `do` as their action instead of `replace`
- Profiles cannot be `do`'d (they spawn threads — wrong tool)
- `do` is resolved at **load time** (flattened into the parent sequence)
- The runner never knows `do` existed — it just sees a flat action list
- Circular `do` detection handled in loader (track seen files, raise on cycle)
- Python twin: `.do("name")` on MacroBuilder stores a `DoAction` *reference*;
  `.run()` flattens it via `loader.resolve_do_actions()` (fresh read of the
  target's TOML, then the kill-key guard sees the combined sequence) and
  `.save()` writes it back as `do:name` — saved macros stay composable.
  Name-only by design: `.do(builder)` has no TOML representation.

---

## Action System

### Keyboard Actions
| Action syntax | Description |
|---|---|
| `tap:w` | Press + release instantly (~40–80ms random hold by default) |
| `tap:w:0.15` | Press + release with explicit 150ms hold |
| `press:shift` | Press and hold (until release) |
| `release:shift` | Release a held key |
| `type:hello world` | Type a string of text |

`tap` duration defaults to `random.uniform(0.04, 0.08)` — natural variance baked in, no extra config needed.

`press`/`release` work for both keyboard keys and mouse buttons — resolved internally.

### Mouse Actions
| Action syntax | Description |
|---|---|
| `move_to:234,456` | Absolute position (desktop apps, forms) |
| `move_by:-50,0` | Relative movement (games, camera control) |
| `move_to:234,456:smooth` | Incremental curved movement (many small steps) |
| `move_by:-200,0:smooth` | Smooth relative (natural aim movement in games) |
| `click:left` | Click at current position |
| `click:left:2` | Double click |
| `click:right` | Right click |
| `press:left` | Hold mouse button |
| `release:left` | Release mouse button |
| `scroll:3` | Scroll up 3 wheel clicks |
| `scroll:-3` | Scroll down 3 wheel clicks |
| `scroll:3:horizontal` | Horizontal scroll |

`drag_to` is sugar — implemented as `move_to + press:left + move_to:smooth + release:left` under the hood, no separate action class needed.

### Screen Condition Actions
| Action syntax | Description |
|---|---|
| `wait_for_color:234,456:#3A7D44` | Pause sequence until pixel at (234,456) matches color |
| `wait_for_color:234,456:#3A7D44:30` | Same, with 30 second timeout (raises if not met) |
| `if_color:234,456:#3A7D44:then=heal:else=attack` | Check once, then run one of two saved macros (either side optional) |

Implemented as `WaitForColorAction` — polls the pixel every 1 second, respects `stop_requested()` between checks, continues the sequence when the color matches. Reads single pixels with `GetPixel` on Windows (about 6 ms, against 75 to 220 ms for a screenshot), and with Pillow elsewhere.

Mouse and color positions are both real pixels on every monitor (`_windows.real_pixels()`). Scaling awareness is set per thread and only around those calls, because setting it for the whole process would resize the windows of a program that uses keydaemon.

Color capture via CLI:
```bash
keydaemon capture my_macro --color
# > Hover over the pixel to watch. Press F9 to record its color.
# > Recorded: #3A7D44 at (234, 456)
```

### Randomness / Anti-Detection
| Feature | How |
|---|---|
| Timing jitter | `jitter = 30` in TOML → `random.uniform(-30, 30)` added to `every` |
| Tap duration | Default `random.uniform(0.04, 0.08)` per tap |
| Position jitter | `move_to` lands within ±5px of target by default |
| Smooth movement | Many incremental `move_by` calls with slight curve |

---

## Module Structure

```
src/keydaemon/
    __init__.py            # Public API: macro(), preset(), load(), stop_all()
    __main__.py            # python -m keydaemon (--detach respawns through this)
    _types.py              # LOOP_FOREVER = -1, GLOBAL_KILL_KEY, shared constants
    _paths.py              # platformdirs wrapper — single source of truth for data dir paths
    actions.py             # Action dataclasses (input primitives, WaitForColorAction, stop actions)
    screen.py              # Pixel reading utility (Pillow wrapper)
    scheduler.py           # Timing/iteration loop (pure — no threads)
    runner.py              # Runner lifecycle base + DaemonRunner/ExpandRunner/HotkeyRunner
    profile.py             # Profile class — owns runners + exit key + global kill listener
    builder.py             # MacroBuilder fluent API
    loader.py              # TOML → LoadedMacro (resolves do at load time)
    guard.py               # Rejects macros that bind/synthesize the emergency kill combo
    export.py              # MacroBuilder → TOML (presets install as editable TOML files)
    cli.py                 # click CLI entry point
    presets/
        __init__.py        # available() — dynamic preset discovery
        autoclicker.py     # F6 toggle / F8 exit, ~4 cps (matches examples/autoclicker.py)
        minecraft_afk.py
```

**Dependency order (no cycles):**
`_types` → `_paths` → `screen` → `actions` → `scheduler` → `runner` → `profile` ← `loader` ← `cli`
`builder` → `actions`, `_types` (lazy import of `runner` inside `.run()`)
`guard` → `actions`, `_types` (called by `loader` and `builder.run()`)
`export` → `builder`, `actions` (called by `cli`)

---

## Kill Hierarchy

### Tier 1: Global Emergency Kill
- Always enforced across ALL running profiles simultaneously (each process
  listens for it and kills itself)
- `Ctrl+Shift+Alt+F12` — complex enough to never hit accidentally
- **Hardcoded, never configurable** — it is the user's last resort and must
  always work
- **Unreachable from macros** (`guard.py`, enforced at both TOML load and
  builder `.run()`): a macro may not bind the combo as hotkey/exit_key, and
  may not synthesize it by holding its keys (press/release simulation catches
  this, left/right modifier variants included). Raises `KillKeyError`.
- Printed at startup:
```
> Emergency kill: Ctrl+Shift+Alt+F12  (or: keydaemon stop)
```

### Tier 2: Sanctioned Kill Actions (macros CAN invoke kill semantics)

The hardware combo is reserved, but the *behavior* is available through
explicit actions — built for conditional macros ("if the screen goes red,
kill all automation"):

**A) User-facing exit key** — real keypress, stops this macro's profile:
```toml
[meta]
exit_key = "f6"
```

**B) `stop:self`** (`.stop_self()` in Python) — the macro stops its own
runner and any children, releasing all held inputs. No keypress involved;
implemented as clean control flow through the runner's cascading teardown.

**C) `stop:all`** (`.kill_all()` in Python) — every macro in the process
stops, same effect as the hardware kill combo:
```toml
sequence = [
    "wait_for_color:234,456:#3A7D44",
    "click:left",
    "stop:all",
]
```

### Full Kill Reference
```
Ctrl+Shift+Alt+F12        → kills ALL profiles (always enforced, unbindable)
exit_key = "f6"           → kills this macro's profile (optional)
stop:self                 → macro stops itself + children (releases inputs)
stop:all                  → macro kills everything in the process
keydaemon stop            → CLI: kill every detached run (sweeps pids/)
keydaemon stop minecraft  → CLI: kill one detached run by name
```

Any stop path releases held inputs: mouse buttons AND keyboard keys are
tracked while held (`press:` without `release:`) and swept on stop, so a
stopped macro never leaves Shift stuck down. `keydaemon stop` asks a detached
run to shut down by creating `pids/<name>.stop`, which the run polls for. Only a
run that doesn't exit within 3 seconds is killed from outside. Being killed from
outside (that way or in Task Manager) is the one case that can leave a key down.

### Admin windows (Windows only, `_windows.py`)
While a window running as administrator is focused, Windows hides keys from a normal
keydaemon and drops its input without an error. Tested with Task Manager: no clicks, no
mouse movement, and a blocked key release leaves the key down.
- **Kill combo:** also registered with `RegisterHotKey`, which does hear it there. Only
  one process can own a combo, so the owner signals the rest through a named event.
  Exit keys don't get this, because it would take F8 away from every other program.
- **Releases:** repeated once a normal window is focused, if the key is still down. The
  process doesn't exit before that.
- **Hotkey state:** pynput misses releases there, so remembered keys are checked with
  Windows on each key press.
- **No setting to stop or pause macros there.** They can't do anything in an admin window
  and the kill combo works, so it would only end long AFK runs by accident.

---

## CLI Commands

```bash
keydaemon run afk_jump               # blocks terminal (Ctrl+C to stop)
keydaemon run afk_jump --detach      # background process, writes pids/afk_jump.pid
keydaemon run minecraft              # runs all macros in profile
keydaemon run autoclicker            # built-in preset: installs autoclicker.toml
                                     #   on first run, then runs it like any macro
keydaemon stop                       # stop every detached run (sweeps pids/)
keydaemon stop minecraft             # stop one detached run by name
keydaemon list                       # all macros + [running, PID] + built-in presets
keydaemon enable afk_jump
keydaemon disable autofill_a
keydaemon new my_macro               # scaffold loop macro (default)
keydaemon new my_macro --type expand|manual|profile
keydaemon new turbo --from autoclicker         # fork a preset under a new name
keydaemon new autoclicker --from autoclicker --force   # reset preset to defaults
keydaemon capture my_form_macro      # click-to-record mouse positions
keydaemon capture my_macro --color   # hover+F9 to record pixel color
```

`run` prints each macro's controls at startup, derived from its real bindings
("Press F6 to start/stop. Press F8 to quit.") plus its `meta.description`.

**Presets are TOML factories:** built-in presets live as Python modules, but
the CLI only ever runs TOML. First run of a preset materializes an editable
TOML into the macros dir (via `export.builder_to_toml`); the user's file wins
from then on. `--from`/`--force` regenerate or fork. A preset that uses
Python-only features (computed values etc.) fails serialization loudly and
stays Python-only.

---

## Python API

```python
import keydaemon

keydaemon.macro().every(60).jitter(10).tap("space").loop().run()
keydaemon.macro().move_by(-50, 0, smooth=True).tap("w").run()
keydaemon.macro().press("shift").tap("a").release("shift").run()
keydaemon.macro().move_to(234, 456).click().type("hello").run()

keydaemon.load("afk_jump").run()
keydaemon.load("minecraft").run()
keydaemon.preset("minecraft_afk").run()

runner = keydaemon.macro().every(30).tap("space").run()
runner.stop()
keydaemon.stop_all()
```

---

## Dependencies

```toml
dependencies = [
    "pynput>=1.7.6",       # keyboard/mouse control and listening
    "click>=8.0",           # CLI framework
    "Pillow>=10.0",         # pixel color reading (wait_for_color)
    "platformdirs>=4.0",    # OS-appropriate data directory
    "tomli>=2.0; python_version < '3.11'",  # TOML parsing backport
]
```

---

## Platform Notes

**macOS:** pynput requires Accessibility permissions. Detected at startup with a clear error message pointing to System Settings.

**TOML dates:** `created = 2026-05-31` is parsed as `datetime.date`, not `str`. Loader handles both.

**`--detach`:** Spawns `python -m keydaemon run <name>`, writes `pids/<name>.pid`
(one per name — concurrent detached runs coexist; a second run of the same name
is refused), logs to `keydaemon.log`. Liveness probing on Windows uses ctypes
`OpenProcess` — never `os.kill(pid, 0)`, which TerminateProcess-es the target.

---

## Roadmap

**Goal:** a light tool that reacts to the screen and is easy to make macros with. TOML is the saved format; Python is for logic.

A macro is a list of steps, and some steps make choices. The command line, `capture`, the GUI and
Python all read and write that same list.

### 0.4.0, making choices
1. **Fixes first.**
   - The emergency stop check walks a macro once, so a loop that holds one more key of the combo on
     each pass gets through. It has to follow repeats too.
   - A text trigger macro that hits an error can leave a key held down.
   - Mistakes in a macro file give one clear sentence instead of a Python error.
   - Misspelled settings are reported instead of ignored.
2. **A throwaway chart page.** One HTML file that shows three macros (a loop with branches, a
   30-step recording, and a long if/else chain) top to bottom, left to right, and as a plain list.
   It tests the file format below and decides whether the GUI is worth building. Not shipped.
3. **Matching.** `tolerance` moves to hextol's 0 to 100 scale. The default of 4 matches the same colors
   as 10 out of 255 did. `method=` picks `channel` (the default), `euclidean`, `hue` and so on, and hue
   gets its own default tolerance. Tests record the expected answers for each method, a scheduled run
   tries the newest hextol, and the requirement gets an upper limit again (`<0.5`).
4. Done: **checks and if steps,** described below.
5. **Name review, then release.** Renaming is free until then. A fresh pair of eyes (an agent that hadn't
   seen the project) read an example file and understood most of it. It suggested `wait_up_to` for
   `within`, `next:round` for `next:round`, and `min_area` for `min`. Undecided; a person's view would help.

### 0.5.0, seeing what a macro sees
6. Done: **`keydaemon check`** presses nothing. It shows:
   - each check's answer and the number behind it, such as "no: needs 30%, found 12%"
   - the answer for the whole `and` / `or` / `not` line, and which branch would run
   - how long each check takes, so several small boxes can be compared with one big one
   - all of that for the live screen, or for a saved screenshot. keydaemon takes the screenshots, because
     a monitor above or to the left of the main one shifts the positions in ordinary ones
7. Done: **`capture --checks`.** Each click saves its color and a box around it, and waits for it on
   playback. Saving a picture at each click is off by default, because it can show private things. It
   writes `wait_for_color` steps, which say what they were waiting for when they give up.

### The GUI, if the chart page proves useful
It is a builder and a debugger for the same files.
8. **View only:** `keydaemon show`, with each check's answer and timing on the chart.
9. **Recordings:** step through the saved pictures, seeing each click and which checks were true.
10. **The editor.**
    - Steps are added with + buttons and the chart arranges itself. There are no free arrows: a part that
      two branches share is a saved macro, shown in both places.
    - Runs of plain steps fold into one shape that opens in place. A saved macro opens in its own tab.
    - A panel lists the checks, linked to the boxes that use them.
    - Saving edits the original file, keeping its comments and settings (`tomlkit`). Today's export code
      would lose comments, and would turn a disabled macro back on.
    - React in its own window, built ahead of time so nobody needs Node. It is a second package in this
      repo, installed with `pip install "keydaemon[gui]"`.
    - Its local server answers only this computer, and needs a secret made fresh at each start.

### How checks and if steps work
Names here are drafts until the name review.

```toml
[checks]
in_menu    = "800,400,200x80:#3B82F6:min=50%"
health_ok  = "100,900,300x50:#3A7D44:min=30%"
enemy      = "900,300,400x300:#C0392B:min=1%"
bite       = "900,500,60x60:#C0392B:min=5%"

[actions]
sequence = [
    "tap:f",
    { if = "in_menu", do = ["tap:esc", "next:round"] },
    { if = "not health_ok", do = ["tap:1", "wait:1"] },
    { else_if = "enemy", do = "attack" },
    { else = "tap:w" },
    { if = "bite", wait_up_to = 20, do = "reel" },
    { repeat = 3, do = ["tap:e", "wait:0.5"] },
]
```

- **`if`, `else_if`, `else`:** only the first match runs, then the list carries on. `do` is a step, a saved
  macro's name, or a list that can hold more ifs.
- **`and`, `or`, `not`** join check names. Mixing `and` with `or` needs parentheses. Looking stops as soon as
  the answer is known, and each check is read at most once per decision.
- **`wait_up_to = 20`** looks for up to 20 seconds. Running out of time is the same as "no". Each look reads
  the checks again, and a later `else_if` goes by the last look. `check_every = 0.1` sets how often it
  looks.
- **`repeat = 3`** repeats a section. It takes whole numbers from 1 up, not forever.
- **`next:round`** is `continue` in a for loop: skip to the next round of the nearest repeat, or of the macro.
  The round counts, and the macro still waits for `every`. In a macro run by another, it ends only that
  macro, so a macro means the same thing wherever it is used. `stop:self` there still stops both, as before.
- **Checks belong to their file.** A macro run by another uses its own.
- **`max=` is left out.** `not health_ok` does the same job. Either one is also true when the bar isn't on
  the screen at all, so pair it with a check that the game is showing.
- The one-line `if_color:` and `wait_for_color:` steps keep working. They share `min=`, `tolerance=` and
  `method=` with checks, but get no other new options.

### Later, when a macro needs it
- `restart`: try a macro that doesn't loop again, stopping after 10 tries by default.
- A cooldown that doesn't pause everything else. Until then, `wait` inside `do` covers it.
- Moving to the spot where a color was found, and window-relative positions (Windows first).
- Ignoring one-frame flickers: several matching reads in a row.
- A run log, and `keydaemon status` (what is armed, on which key, and conflicts).
- Watchers that stop or start other macros, an input lock with mouse return, and hold mode.
- A Windows installer for people who don't use Python.
- Faster comparisons: let Pillow count the colors first, then numpy or Rust. Not a GPU, because small boxes
  would spend longer travelling to it than being compared.

### What hextol owns, and what keydaemon owns
**Rule:** hextol judges colors it is handed. It has no screen, clock or input. keydaemon reads the
screen, waits, remembers earlier frames, and clicks.

**Built on hextol as it is:**
1. Done: `color_matches` uses hextol, with `method="channel"` and a tolerance of 4. That gives
   the same answers as before. hextol's own defaults don't: they call `#F0F0F0` white.
2. Done: `get_region` copies only the box on Windows. A 300x150 box went from about 230 ms to 20 ms.
3. Later: find a color in a box and click it. Move with `jitter=False`, or a small target can be missed.
   Keep boxes to about 800x600, because a search can't be interrupted partway.

**hextol's list.** Add one only when its trigger happens, and group them into 0.5.0:

| Item | Trigger |
|---|---|
| Bug: a 2px border beats a small button in `find_color` | Done in 0.4.1 |
| Bug: an empty image matches under `all`, and crashes under `average` | Done in 0.4.1 |
| Bug: GUI tests skip with "no display available" when Tcl fails to read its own files | Done in 0.4.1 |
| `find_all`, with the size of each patch | Find-and-click meets two matches, or clicks a stray pixel |
| `explain` for regions: average distance, and the share of pixels that passed | `keydaemon check` starts |
| `closest`: best match from a named list | A second macro needs it |
| How different two regions are | The first "wait until this changes" macro |
| `matches_across` | Counting matches in a row proves too simple, twice |
| Faster searches of photo-like regions | A real box takes over about 250 ms |

**Split or moved:**
- **Flicker:** keydaemon counts matching reads in a row. It owns the timing, and needs no new hextol
  function for it. `wait_for_color` takes `every=` for how often to look.
- **Area changed:** hextol compares two regions. keydaemon keeps the earlier one and decides when to look.
- **Explain:** hextol gives the numbers, and keydaemon words the message.

### Suggested cut: everything below is optional
Each stage is its own release, and nothing in Core may depend on it.
- **Stage 6, polish:** only run in a focused app (starts fresh on return), undo for expansions, and date and clipboard snippets.
- **Stage 7, sharing:** macro gallery that shows every step first, and start on boot with a tray icon.
- **Stage 8, live view:** a dashboard and an MCP server, both thin layers over `status`, `check` and the run log.
- The MCP is a separate optional install, read-only at first: it can see macros but not press keys.

### Unscheduled
- keydaemon: controller triggers (reading only), image search, mouse resume, and Mac and Linux window support.
- hextol: circles, and a numpy fast path. The rest is in the list above.
- Not planned: password vaults and a mid-macro pause.
- `.do(builder, as_name=...)`: accept another MacroBuilder by saving it as its own TOML first.
