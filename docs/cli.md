# CLI Guide

The CLI runs macros defined as TOML files in your OS data directory (`%LOCALAPPDATA%\keydaemon\keydaemon\macros\` on Windows). One file per macro, editable in any text editor.

```bash
keydaemon --help            # every command
keydaemon <command> --help  # details for one
```

To open the macros folder in PowerShell:

```powershell
explorer "$env:LOCALAPPDATA\keydaemon\keydaemon\macros"
```

## Running things

```bash
keydaemon run my_macro               # foreground — Ctrl+C to stop
keydaemon run my_macro --detach      # background process
keydaemon run my_session             # a profile: starts all its macros together
keydaemon run autoclicker            # a built-in preset (see below)
```

Every run prints the macro's controls, derived from its **actual** bindings — edit `hotkey = "f6"` to `"f9"` in the TOML and the startup message says ++f9++ automatically:

```text
Emergency kill: <ctrl>+<shift>+<alt>+<f12>
Autoclicker preset.
Press F6 to start/stop. Press F8 to quit.
Running 'autoclicker'. Ctrl+C to stop.
```

A loop macro starts as soon as you run it, in whichever window is focused, so switch to the right window quickly or use a hotkey macro instead.

!!! note "Known quirk: your last command reappears after you quit"
    keydaemon listens to keys but doesn't block them, so keys pressed while its terminal is focused also reach the terminal, which acts on them once keydaemon closes. In PowerShell, ++f8++ brings back your last command, so quitting with ++f8++ can leave it typed at the prompt. It doesn't run unless you press ++enter++; press ++esc++ to clear it. To avoid it, pick another `exit_key` or press it while a different window is focused. For the same reason, don't type commands into that terminal while keydaemon is running.

## Built-in presets install as TOML

The CLI only ever runs TOML — presets are *factories* for TOML files. The first `keydaemon run autoclicker` generates `autoclicker.toml` into your macros dir and runs it; from then on **your file wins**, so customizing a preset is just editing a file.

```bash
keydaemon new turbo --from autoclicker           # fork a preset under a new name
keydaemon new autoclicker --from autoclicker --force   # reset one to defaults
```

| Preset | What it does |
|---|---|
| `autoclicker` | ++f6++ toggles ~4 cps left-clicking (with jitter), ++f8++ quits |
| `minecraft_afk` | Singleplayer anti-AFK: step forward/back + jump every ~4.5 min |

## Stopping and listing

```bash
keydaemon list            # macros, what each profile starts, what's running, presets
keydaemon check fight     # what a macro sees on the screen now, without pressing anything
keydaemon stop clicker    # stop one detached run
keydaemon stop            # stop all detached runs
keydaemon disable clicker # keep a macro, but don't let it start
keydaemon enable clicker  # let it start again
```

`keydaemon stop` only reaches runs started with `--detach`. Stop a foreground run with its exit key, Ctrl+C in its terminal, or the emergency kill keys.

A disabled macro or profile won't start with `keydaemon run`, and profiles skip it. Disabling doesn't stop one that is already running. Python scripts and `do:` steps can still use it.

Detached runs get one PID file each (`pids/<name>.pid`), so they coexist and stop independently. Starting the same name twice is refused. Stale PID files (process already gone) are cleaned automatically.

## Creating macros

```bash
keydaemon new my_macro                  # blank loop macro (default)
keydaemon new my_macro --type manual    # hotkey-armed macro
keydaemon new my_macro --type expand    # text expansion
keydaemon new my_session --macros a,b   # profile: run several macros together
keydaemon capture my_macro              # click-to-record mouse positions
keydaemon capture my_macro --keys       # record key presses too
keydaemon capture my_macro --color      # hover + F9 to record pixel colors
keydaemon capture my_macro --force      # record again over an existing macro
```

A new file lists every step you can use, commented out. Remove the first `#` on a line to use it.

### Recording clicks and keys

`keydaemon capture my_macro` records where you left-click until you press ++esc++. Your clicks are real, so don't click Submit unless you mean it.

To record what you press as well, add `--keys`. ++f10++ then ends the recording, so that ++esc++ can be part of it. If you need ++f10++ itself, pick another key with `--stop-key f12`.

!!! warning "Don't type passwords while recording keys"
    Everything you type is saved in the macro file as plain text. That's why keys are only recorded when you ask for it.

Your pauses are recorded too, so menus and slow programs get time to keep up. Pauses over 2 seconds are cut to 2, unless you're holding a key. To use the same pause everywhere instead, add `--pause 0.05`, or `--pause 0` for none. Programs that lag can miss inputs that come too fast.

Only left clicks are recorded, and not drags, scrolling or other mouse movement.

#### Waiting until something is there

A recording normally clicks whether or not the button has shown up. With `--checks`, it also remembers the color around each click, and waits for it on playback:

```
"move_to:640,512",
"wait_for_color:635,507,11x11:#3B82F6:min=41%:every=0.1:10",
"click:left",
```

If the color isn't there within 10 seconds, the macro stops and says which one it missed. It looks for the color that covers most of the area, and needs half as much of it as there was. You can change any of that in the file, or copy the part after `wait_for_color:` (without `every=0.1:10`) into [a check](#checks-and-if-steps) to use it in an `if`.

This works best for buttons and icons that always look the same. Leave it off for spots that change, such as a moving game world. Rest the mouse on each spot for a moment before clicking, so that there's time to see it. Capture tells you if there wasn't.

It only remembers the color that covers the most. For a link on a white page that's the white, which an empty page has too.

To see afterwards what the screen looked like, add `--pictures my_folder`. It saves a screenshot of every monitor at each click (very fast clicks can miss theirs), which `keydaemon check my_macro --image my_folder/click-1.png` can read.

!!! warning "Pictures show everything on your screens"
    They are only saved when you ask for them, and only to the folder you give. Each can be several megabytes, or more than 10 with several monitors. Close anything private first, and look at them before sharing them.

If a macro with that name exists, capture refuses. Made a mistake? Run it again with `--force` to record over it.

To play a recording, run `keydaemon run my_macro`. That only gets it ready: it plays once each time you press ++f6++, and the terminal says when it starts and finishes. To repeat until you press ++f6++ again, set `repeat = -1`.

### Profiles

A profile starts several macros at once. Make one from macros you already have:

```bash
keydaemon new my_session --macros autoclicker,snippets
keydaemon run my_session
```

That writes this file, which you can edit later to add or remove macros:

```toml
[meta]
name = "my_session"
type = "profile"
exit_key = "f11"           # optional: press to stop every macro in the profile

[macros]
run = [
    "autoclicker",
    "snippets",
]
```

Each macro's own `exit_key` stops only that macro, and the rest keep running. If two macros share an exit key, it stops both. When the last one stops, the profile closes and says why.

## TOML anatomy

```toml
[meta]
name = "AFK Jump"
description = "Keeps you active in Minecraft singleplayer"  # printed at startup
exit_key = "f8"            # optional: press to stop this macro

[trigger]
type = "loop"              # loop | manual | expand | profile
# hotkey = "f6"            # manual only: arm behind a hotkey
# mode = "toggle"          # toggle (press start/press stop) or once

# expand only — a bank of snippets, all sharing one keyboard listener:
# [expansions]
# "///sig" = "Your Name | you@example.com"
# "///gg"  = "good game, well played!"

[behavior]
every = 270                # seconds between runs
jitter = 30                # ± random seconds (anti-detection)
repeat = -1                # -1 = forever, N = run N times (left out: once)

[actions]
sequence = [
    "tap:space",
    "wait:0.1",
    "tap:w",
]
```

### Action vocabulary

| Syntax | Does |
|---|---|
| `tap:w` / `tap:w:0.15` | Press + release (random 40–80 ms hold, or explicit) |
| `press:shift` / `release:shift` | Hold / release a key or mouse button |
| `type:hello world` | Type a string |
| `wait:0.5` | Pause |
| `click:left` / `click:left:2` | Click / double-click |
| `move_to:500,300` / `move_to:500,300:smooth` | Absolute cursor move (±5 px jitter) |
| `move_by:-50,0` | Relative move (drags, camera) |
| `scroll:3` / `scroll:-3` / `scroll:3:horizontal` | Scroll up / down / sideways |
| `wait_for_color:234,456:#3A7D44` / `...:#3A7D44:30` | Pause until a pixel matches. With a timeout, the macro stops with an error if it never does |
| `wait_for_color:234,456:#3A7D44:every=0.2` | The same, but check every 0.2 seconds instead of every 0.5 |
| `if_color:234,456:#3A7D44:then=heal:else=tap:a` | Check a pixel once, then run a saved macro (`heal`) or one step (`tap:a`). Either side is optional |
| `if_color:100,900,300x50:#C0392B:min=30%:else=heal` | Check an area instead (see below) |
| `stop:self` / `stop:all` | The macro stops itself / everything ([safety](safety.md)) |
| `do:other_macro` | Inline another macro's sequence (flattened at load, cycles rejected) |
| `next:round` | Skip to the next round of the nearest `repeat`, or of the macro |
| `{ if = "in_menu", do = "tap:esc" }` | Run something only if a check is true (see below) |
| `{ repeat = 3, do = ["tap:e", "wait:0.5"] }` | Repeat some steps |

### Checks and if steps

A **check** is a yes or no question about the screen: is this color at this place? Name your checks under `[checks]`, then use the names in `if` steps:

```toml
[checks]
in_menu   = "800,400,200x80:#3B82F6:min=50%"
health_ok = "100,900,300x50:#3A7D44:min=30%"
enemy     = "900,300,400x300:#C0392B:min=1%"
bite      = "900,500,60x60:#C0392B:min=5%"

[actions]
sequence = [
    { if = "in_menu", do = ["tap:esc", "next:round"] },
    { if = "not health_ok", do = ["tap:1", "wait:1"] },
    { else_if = "enemy", do = "attack" },
    { else = "tap:w" },
    { if = "bite", wait_up_to = 20, do = "reel" },
]
```

- **A check** is written like the start of an `if_color` step: a place, a color, and any of `min=`, `tolerance=` and `method=`. Its name can have letters, numbers, `_` and `-`.
- **`if`, `else_if` and `else`** go right after each other. Only the first one that's true runs, then the macro carries on with the next step.
- **`do`** is one step (`"tap:w"`), the name of a saved macro (`"attack"`), or a list of steps. A list can have more ifs in it. Inside a list, a saved macro is written `"do:attack"`.
- **`and`, `or` and `not`** join checks: `{ if = "enemy and not in_menu", do = "attack" }`. If you use both `and` and `or`, add parentheses: `"enemy and (health_ok or in_menu)"`.
- **`wait_up_to = 20`** keeps looking for up to 20 seconds. If it still isn't true by then, that counts as no, and any `else` runs. It looks every 0.5 seconds, or as often as you say with `check_every = 0.1`.
- **`next:round`** skips to the next round. Inside a `repeat` that's the next round of the repeat, and otherwise of the whole macro. The skipped round still counts, and the macro still waits for `every`. Keys that the skipped steps would have let go of stay held.

Each step in `{ }` has to be on one line, except that a list in `[ ]` can go over several lines.

!!! tip "Not seeing something isn't the same as seeing the opposite"
    `not health_ok` is also true when the health bar isn't on the screen at all, such as on a loading screen. Add a check that the game is showing: `"playing and not health_ok"`.

If a macro runs another one, each uses the checks in its own file. `next:round` only ends the macro it's written in, but `stop:self` stops the whole thing.

### Matching colors

A color matches if its red, green and blue are each close to the one you gave. Two options change that, on checks, `if_color` and `wait_for_color`:

- **`tolerance=8`** is how different it may be, from 0 (exactly that color) to 100. The default is 4, which allows each of red, green and blue to be off by 10 out of 255.
- **`method=hue`** changes how the difference is measured:

| Method | Good for | Default tolerance |
|---|---|---|
| `channel` (the default) | Exact colors, such as buttons and bars | 4 |
| `euclidean` | Roughly the same color | 4 |
| `weighted` | Like `euclidean`, but closer to how eyes see it | 4 |
| `hue` | The same color when it may be dimmed or in shadow | 5 |

`hue` ignores how bright and how vivid a color is, so a pale pink can match a deep red. Black, white and gray have no hue, so they only match grays about as light as they are.

In `if_color`, put these options before `then=` and `else=`.

For example: `if_color:120,980:#3B82F6:method=hue:then=tap:e`. The matching is done by [hextol](https://mlmecham.github.io/hextol/), which has a page for trying the methods out.

### Checking an area

Checks, `if_color` and `wait_for_color` can look at an area instead of one pixel. Give its top-left corner and then its size: `100,900,300x50` is 300 pixels wide and 50 tall.

- **Without `min`**, one matching pixel anywhere in the area is enough. A single stray pixel counts, so try `min=1%` if it matches when it shouldn't.
- **With `min=30%`**, at least 30% of the area has to match.

Smaller areas are faster. keydaemon warns you about areas bigger than 800x600, and about checking more often than every 0.05 seconds, but runs them anyway.

### Seeing what a macro sees

`keydaemon check` looks at the screen once and shows what your macro makes of it. It never presses or clicks anything:

```
> keydaemon check fight
Checks in fight:
  in_menu    no    22 ms  needs 50%, found 0%. The closest color is #5599C0, 21.2 away (up to 4 is fine)
  health_ok  no    21 ms  needs 30%, found 12.4%
  enemy      yes   58 ms  needs 1%, found 3.1%

What it would do now:
  step 1  if "in_menu": no
  step 2  if "not health_ok": yes -> tap:1, wait:1
  step 3  else_if "enemy": not asked, because step 2 runs
```

- **If a check says no when it should say yes**, compare the numbers. "Found 12.4%" when it needs 30% means `min` is too high or the area is too big. "21.2 away (up to 4 is fine)" means the color is different, so pick it again or raise `tolerance`.
- **If the macro runs others** with `do:`, their checks are listed too, with the macro's name in front.
- **The times** show how long each look takes. To find out whether one big area or several small ones is faster, add both as checks and compare.
- **`--delay 3`** waits 3 seconds first, so you can switch to the game.
- **`--save shot.png`** also saves a screenshot, and **`--image shot.png`** checks a macro against it later. That way you can adjust a check without having to get the game back into the same state. A screenshot shows everything that was on your monitors, so look at it before you share it.

Use screenshots taken with `--save`. keydaemon notes in them where your main monitor is, so positions on other monitors stay right.

### Screen positions

Positions are real screen pixels, so they match what you'd measure in a full screenshot. `0,0` is the top-left corner of your main monitor. Other monitors continue from there, and one to the left or above has negative positions, like `move_to:-500,300`.

The easiest way to get them is `keydaemon capture`, which works on every monitor.

!!! note "Positions depend on your screen setup"
    A saved position always means the same spot on the screen, but what's *at* that spot can move. If you change the display scaling or resolution, rearrange your monitors, or move a window, record the positions again. Macros that only press keys, or click wherever the mouse is, aren't affected.

### Key names

Letters, digits and symbols are written as themselves: `tap:w`, `tap:5`. Other keys have names, always in lowercase:

| Keys | Names |
|---|---|
| Common | `space` `enter` `tab` `backspace` `delete` `esc` |
| Held with others | `shift` `ctrl` `alt` `cmd` (the Windows key) |
| Arrows and moving around | `up` `down` `left` `right` `home` `end` `page_up` `page_down` `insert` |
| Function keys | `f1` to `f24` |
| Locks | `caps_lock` `num_lock` `scroll_lock` |
| Media | `media_play_pause` `media_next` `media_previous` `media_volume_up` `media_volume_down` `media_volume_mute` |

In `press:` and `release:`, `left` and `right` mean the mouse buttons. To hold an arrow key, use `arrow_left`, `arrow_right`, `arrow_up` or `arrow_down`.

For a `hotkey` or `exit_key` that combines keys, put the named ones in angle brackets: `hotkey = "<ctrl>+k"`.
