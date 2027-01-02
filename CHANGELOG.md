# Changelog

<!--next-version-placeholder-->

## v0.5.0 (01/01/2027)

- `keydaemon capture --checks` remembers the color around each click, and waits for it
  on playback before clicking. `--pictures <folder>` also saves a screenshot at each
  click. Both are off unless you ask for them.
- `keydaemon check <name>` shows what a macro sees on the screen and what it would do,
  without pressing anything: each check's answer, the numbers behind it, and how long it
  took. It can also save a screenshot and look at it again later.

## v0.4.0 (01/01/2027)

- Macros can decide between several things. Name what to look for under `[checks]`,
  then use the names in `if`, `else_if` and `else` steps, joined with `and`, `or` and
  `not`. `wait_up_to = 20` keeps looking for up to 20 seconds. See
  [Checks and if steps](https://mlmecham.github.io/keydaemon/cli/#checks-and-if-steps).
- `{ repeat = 3, do = [...] }` repeats a few steps, and `next:round` skips to the next
  round.
- All of that works from Python too: `.check()`, `.if_()`, `.else_if()`, `.else_()`,
  `.repeat_steps()` and `.next_round()`.
- `keydaemon.load("name").save("copy")` keeps `do:` steps as they are, instead of
  copying in the other macro's steps.
- Color matching now uses [hextol](https://github.com/MLMecham/hextol). Without a
  `tolerance` of your own, macros match the same colors as before.
- `keydaemon.screen.get_region` is much faster for small areas on Windows, because
  it no longer copies every monitor first.
- Colors can be written in the short form, like `#3BF`.
- `if_color` and `wait_for_color` can check an area instead of one pixel:
  `if_color:100,900,300x50:#C0392B:min=30%:else=heal`. Without `min`, one matching
  pixel is enough.
- `if_color` can run one step without a saved macro: `then=tap:h`.
- `wait_for_color` checks every 0.5 seconds instead of every second, and
  `every=0.2` changes that.
- **Changed: `tolerance` in Python now goes from 0 to 100** instead of 0 to 255, and
  the default is 4. That matches the same colors as the old default of 10. If you
  pass your own number, divide it by 2.55 and round up to one decimal.
- `if_color` and `wait_for_color` can set `tolerance=` in macro files too, and
  `method=` to choose how colors are compared: `channel` (as before), `euclidean`,
  `weighted`, or `hue`, which ignores brightness.
- Mistakes in a macro file are shown as one sentence that says which step or
  setting is wrong and how to write it, instead of a Python error.
- **Changed: misspelled settings are now errors.** keydaemon used to ignore names it
  didn't know, so a typo like `exit_kye` left a macro with no exit key. Other extra
  names, such as `author`, only give a warning.
- Key names, hotkeys and exit keys that can't work are caught before the macro runs.
  Combos no longer have to start with a `< >` key: `a+b` works as a hotkey.
- Python's `save()` refuses to write a file that couldn't be loaded back.
- `keydaemon run` ends with exit code 1 if the macro stopped because of an error.
- `keydaemon run --detach` reports mistakes right away instead of only in the log.
- `keydaemon list` still works when one of the files has a mistake in it.
- Fixed: a looping macro could build up the emergency kill combo by holding one more
  of its keys on each pass, or by mixing left and right keys. Those macros are now
  refused like any other.
- Fixed: a text trigger macro that stopped on an error could leave a key held down.
- Fixed: a `wait_for_color` timeout ran long, because time spent reading the screen
  wasn't counted.

## v0.3.0 (01/01/2027)

- **Changed: positions are now real screen pixels everywhere.** If your display
  scaling isn't 100%, positions you worked out yourself or got from
  `capture --color` will land somewhere else, and `move_by` distances are
  shorter. Record them again. Nothing changes at 100% scaling.
- `keydaemon capture --keys` records key presses as well as clicks. F10 ends the
  recording instead of Esc; `--stop-key` picks another key.
- `keydaemon capture` now records your pauses, and double-clicks as
  double-clicks. `--pause 0.05` uses a fixed pause instead, and `--pause 0` none.
- `keydaemon capture` asks for a name if you leave it out, and says how to play the
  recording.
- `keydaemon run` says when a hotkey macro starts, finishes or is stopped.
- `press:arrow_left` (and `arrow_right`, `arrow_up`, `arrow_down`) can hold an
  arrow key. `press:left` is the mouse button.
- Fixed: with display scaling on, color checks looked at a different spot than
  the one you pointed at, and recorded clicks played back in the wrong place.
- Fixed: color checks on a second monitor always saw black.
- Checking a pixel's color is about 12 times faster on Windows.
- `keydaemon.screen.mouse_position()`: where the mouse is, in the same positions
  that `move_to` and color checks use.

## v0.2.1 (01/01/2027)

- The emergency kill combo now works while an admin window such as Task Manager
  is focused. Before, Windows hid it from keydaemon there.
- Fixed: a key that a macro let go of while an admin window was focused could
  stay held down. keydaemon now lets go of it again once you're back in a normal
  window.
- Fixed: after you let go of a key in an admin window, keydaemon could think it
  was still held. F12 alone could then set off the emergency kill, or the next
  press of a hotkey could be ignored.

## v0.2.0 (01/01/2027)

First version on PyPI: `uv tool install keydaemon`.

- `.do("name")` on `MacroBuilder`: Python twin of the TOML `do:` verb.
  Stored as a reference: `.run()` reads the target macro's TOML fresh each
  time (edits to the target take effect on the next run) and flattens it
  before the kill-key guard, so a sub-macro can't smuggle in kill-combo keys;
  `.save()` writes `do:name` so saved macros stay composable.
- Fixed: `do:` targeting a profile declared via `[meta] type = "profile"`
  (rather than `[trigger]`) silently flattened to zero actions instead of
  being rejected.
- `if_color:x,y:#hex:then=macro:else=macro` (Python: `.if_color(x, y, color,
  then=, otherwise=)`): check a pixel once and run one of two saved macros.
  Either side can be left out. Both are loaded up front, so missing macros and
  cycles are reported before anything runs, and the kill-key guard checks every
  path through them.
- `keydaemon.screen.get_region(x, y, width, height)`: read a rectangle of the
  screen in one grab, as a flat list of `(r, g, b)` pixels.
- Fixed: macros on an interval could crash at random with `ValueError: sleep
  length must be non-negative`.
- Fixed: `keydaemon stop` could leave a detached macro's keys or mouse buttons
  held down, because it killed the process from outside. It now asks the run to
  shut down, which releases them, and only kills it if it doesn't exit within
  3 seconds.
- Fixed: `keydaemon.load()` ignored a saved macro's hotkey and text triggers, so
  `.run()` started its actions right away instead of waiting for them.
- Fixed: exit keys did nothing inside a profile. A macro's `exit_key` now stops
  just that macro, and the profile's own `exit_key` stops all of them. The
  terminal says which macro was stopped and why the profile closed.
- Long taps (`tap:w:5`) now let go within half a second of a stop instead of
  holding for the full time.
- Fixed: stopping one macro, or toggling it off, also let go of keys and mouse
  buttons that other macros were holding. Each macro now releases only its own.
- Fixed: while a text trigger was typing or running its actions, every key press
  on the whole system lagged. That work now happens off the keyboard listener.
  Typing an action trigger again while its actions are still running does
  nothing.
- `keydaemon new` files now list every step a macro can use, commented out with
  a short description, so you can build one without opening the docs.
- `keydaemon new my_session --macros autoclicker,snippets` makes a profile from
  macros you already have, and tells you if a name doesn't exist.
- `keydaemon list` shows which macros each profile starts, and marks any whose
  file is missing.
- Fixed: `keydaemon disable` had no effect. A disabled macro or profile now
  won't start with `keydaemon run`, profiles skip it, and `keydaemon list` marks
  it.
- `keydaemon capture` no longer replaces an existing macro unless you add
  `--force`, and what it records now plays once per press instead of repeating.
- Fixed: smooth `move_by` ignored up and down movement.
- Fixed: a macro in the middle of a long `wait:` didn't stop until the wait was
  over. It now stops almost right away.
- Fixed: a profile started from Python had no `.join()`, so
  `keydaemon.load("my_session").run().join()` crashed.
- The startup message no longer suggests `keydaemon stop` for runs it can't
  reach.

## v0.1.0 (16/07/2026)

First release of `keydaemon` — a lightweight, programmable input automation
daemon: a clean Python API and CLI alternative to GUI macro recorders like
AutoHotkey. Loop macros, text expansion, hotkey-armed sequences, and pixel
color conditions, defined in TOML files or a fluent Python builder.

### Engine
- Fluent `MacroBuilder` API: taps, holds, typing, mouse movement (teleport,
  relative, smooth), clicks, scrolling, drag sugar, `wait_for_color` pixel
  conditions, timing jitter throughout for natural variance.
- TOML macro files (one per macro) with `do:` sub-macro composition,
  flattened at load time with cycle detection.
- Runner lifecycle tree: every runner auto-registers in a global backstop,
  `stop()` is idempotent and cascades children-first — runaway threads are
  impossible by construction.
- Hotkey trigger (`toggle` / `once` modes): arm a macro behind a global
  hotkey; the process stays alive between presses.

### Safety
- Emergency kill combo (`Ctrl+Shift+Alt+F12`) stops everything, always.
  Hardcoded and unreachable from macros: the loader and builder reject any
  macro that binds it or synthesizes it by holding its keys.
- Sanctioned kill actions instead: `stop:self` (this macro + its children)
  and `stop:all` (everything in the process), also as `.stop_self()` /
  `.kill_all()` in Python.
- Every stop path releases held inputs — mouse buttons and keyboard keys are
  tracked while held and swept on stop; no stuck Shift key, and no spurious
  release events for inputs that were never held.

### CLI
- `keydaemon run <name>` for macros, profiles, and built-in presets — a
  preset installs itself as an editable TOML on first run, and prints its
  controls ("Press F6 to start/stop. Press F8 to quit.") derived from its
  actual bindings.
- `--detach` background runs with one PID file per name: concurrent detached
  macros, `keydaemon stop <name>` for one, bare `keydaemon stop` for all,
  stale PID cleanup, refusal to double-start a name.
- `keydaemon list` shows macros, profiles, live running status with PID, and
  uninstalled built-in presets.
- `keydaemon new <name>` templates (loop/expand/manual/profile), plus
  `--from <preset>` to fork a preset under any name and `--force` to reset
  one to defaults.
- `keydaemon capture` records mouse click positions or pixel colors into a
  macro file.

### Presets
- `autoclicker` — F6 toggles ~4 cps left-clicking with timing jitter, F8 quits.
- `minecraft_afk` — anti-AFK step/jump every ~4.5 minutes (singleplayer use).
