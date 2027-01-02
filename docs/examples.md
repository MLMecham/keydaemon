# Examples

The workflow is always the same: **write it in Python, run it, and when you like it, `.save("name")` it** — that writes a TOML into your macros dir, and from then on it's a first-class CLI macro (`keydaemon run name`, `--detach`, `stop`, `list`). Saving again overwrites: your Python script is the source of truth.

```python
import keydaemon

macro = keydaemon.macro().every(60).jitter(5).tap("space").loop().exit_key("f8")
macro.save("anti_afk")  # → keydaemon run anti_afk, from any terminal
macro.run().join()      # try it right now; F8 quits
```

!!! note "End scripts with `.join()`"
    `.run()` starts the macro in the background and returns right away. **End your script with `.join()`**, or Python exits and takes the macro with it, possibly with a key still held down. On Windows, Ctrl+C can't interrupt `.join()`, so give looping macros an `exit_key`.

---

## Text expansion — a bank of snippets

What makes an expansion different from other macros is the **trigger**: a loop starts on a timer and a hotkey macro starts on one bound key, but an expansion fires when you *type a string* — anywhere, in any app. The trigger text is backspaced away and the replacement typed in its place. Typed triggers are unlimited: they cost zero key bindings, so you can bank as many as you want behind **one** listener:

```python
import keydaemon

(keydaemon.macro()
    .expand("///sig", "Your Name | you@example.com")
    .expand("///gg",  "good game, well played!")
    .expand("///brb", "be right back — grabbing food")
    .save("snippets"))
```

```bash
keydaemon run snippets --detach     # now it's a background service
```

```text
Running 'snippets' in background. PID: 12345
Emergency kill: <ctrl>+<shift>+<alt>+<f12>  (or: keydaemon stop snippets)
Logs: ...\keydaemon.log
```

The saved TOML *is* your snippet list — one readable file, edit it any time:

```toml
[trigger]
type = "expand"

[expansions]
"///sig" = "Your Name | you@example.com"
"///gg"  = "good game, well played!"
"///brb" = "be right back — grabbing food"
```

An expansion can also *run actions* instead of typing text — here, typing `///reload` erases itself and taps ++f5++:

```python
keydaemon.macro().tap("f5").wait(0.2).expand("///reload").exit_key("f8").run().join()
```

!!! tip "Pattern rules"
    Keep patterns lowercase: pressing a modifier key (like ++shift++) mid-pattern resets the match. Don't start one pattern with another: with both `///s` and `///sig`, the shorter one always fires first. And no pattern may appear inside any replacement in the bank (typing that replacement would re-trigger forever), so that is rejected at build time and at load time.

## Autoclicker

```python
import keydaemon

(keydaemon.macro()
    .times_per_second(4)      # rate in Hz — sugar for .every(0.25)
    .jitter(0.06)             # human-ish wobble
    .click("left")
    .loop()
    .hotkey("f6")             # press to start, press again to stop
    .exit_key("f8")           # press to quit entirely
    .run()
    .join())
```

Prefer to skip the script? It's already built in — `keydaemon run autoclicker` installs and runs the same thing, and [`examples/autoclicker.py`](https://github.com/MLMecham/keydaemon/blob/main/examples/autoclicker.py) is a fully configurable version (button, double-click, rate, keys).

## Minecraft anti-AFK

```python
import keydaemon

(keydaemon.macro()
    .every(270).jitter(30)    # every ~4.5 min, ±30s
    .tap("w").wait(0.1)       # step forward
    .tap("s").wait(0.05)      # step back
    .tap("space")             # jump
    .loop()
    .save("afk"))             # → keydaemon run afk --detach
```

Also built in: `keydaemon run minecraft_afk`.

!!! warning
    Singleplayer / private servers only. Don't take this near anti-cheat.

## Hold a key while a condition is met

```python
import keydaemon

# Sprint until the stamina pixel goes red, then let go and stop everything.
(keydaemon.macro()
    .press("shift")
    .wait_for_color(120, 980, "#C0392B")   # blocks until pixel matches
    .release("shift")
    .kill_all()                            # bail out of ALL automation
    .exit_key("f8")
    .run()
    .join())
```

`.kill_all()` (TOML: `stop:all`) is the sanctioned macro-side version of the emergency kill — see [Safety](safety.md).

## Choose what to do from a color

`.if_color()` checks a pixel once and runs one of two branches. Put it in a loop to keep checking:

```python
import keydaemon

keydaemon.macro().tap("h").save("heal")
keydaemon.macro().click().save("attack")

(keydaemon.macro()
    .if_color(120, 980, "#C0392B", then="heal", otherwise="attack")
    .every(0.5).loop()
    .exit_key("f8")
    .save("fight"))                        # → keydaemon run fight
```

In TOML that line is `"if_color:120,980:#C0392B:then=heal:else=attack"`. Leave out either side to do nothing in that case. For one step you don't need a saved macro: `then="tap:h"` works too. Saved macros follow the same rules as `.do()`: they are references, cycles are rejected, and a missing macro is reported before anything runs.

One pixel is easy to miss if something moves, so you can check an area instead. This heals when less than 30% of a health bar is still red:

```python
(keydaemon.macro()
    .if_color(100, 900, "#C0392B", size=(300, 50), min_percent=30, otherwise="tap:h")
    .every(0.5).loop()
    .exit_key("f8")
    .run()
    .join())
```

In TOML that line is `"if_color:100,900,300x50:#C0392B:min=30%:else=tap:h"`. Without a minimum, one matching pixel anywhere in the area is enough.

## Decide between several things

Name what to look for with `.check()`, then ask about it with `.if_()`, `.else_if()` and `.else_()`:

```python
import keydaemon

(keydaemon.macro()
    .check("in_menu", 800, 400, "#3B82F6", size=(200, 80), min_percent=50)
    .check("health_ok", 100, 900, "#3A7D44", size=(300, 50), min_percent=30)
    .check("enemy", 900, 300, "#C0392B", size=(400, 300), min_percent=1)
    .if_("in_menu", ["tap:esc", "next:round"])
    .if_("not health_ok", keydaemon.macro().tap("1").wait(1))
    .else_if("enemy", "attack")            # a saved macro
    .else_("tap:w")
    .every(0.5).loop()
    .exit_key("f8")
    .save("fight"))                        # → keydaemon run fight
```

What to run can be one step written as in a macro file, a saved macro's name, a list of steps, or another builder. `wait_up_to=20` keeps looking for up to 20 seconds, and `.repeat_steps(3, ...)` repeats a few steps. The [CLI guide](cli.md#checks-and-if-steps) explains the rules and shows the same thing in a macro file.

## Read the screen from Python

```python
from keydaemon.screen import get_pixel_hex, get_region

get_pixel_hex(120, 980)               # "#C0392B"
get_region(100, 960, 40, 20)          # 800 (r, g, b) pixels, left to right, top to bottom
```

Each call reads the screen once and returns; nothing keeps running in the background.

## Form filler

```python
import keydaemon

(keydaemon.macro()
    .move_to(430, 312).click().type("Jane")
    .tap("tab").type("Doe")
    .tap("tab").type("jane@example.com")
    .move_to(510, 640).click()             # submit
    .save("my_form"))                      # → keydaemon run my_form
```

Don't work out coordinates by hand. Run `keydaemon capture form_positions`, click each spot, and press ++esc++. Then copy the recorded `move_to` positions into your macro. To redo a recording, add `--force`. In Python, `keydaemon.screen.mouse_position()` tells you where the mouse is.

## Draw a flower

[`examples/flower.py`](https://github.com/MLMecham/keydaemon/blob/main/examples/flower.py) drags the mouse through a rose curve (`r = R·|cos(kθ)|`) in any browser sketch app — petal count, size, and speed are config constants at the top of the file.

```bash
uv run python examples/flower.py   # from a clone of the repository
```

## Under the hood: what `.save()` writes

`.save("signature")` produces an ordinary macro TOML — the same format `keydaemon new` scaffolds and the built-in presets install. Edit it by hand, or re-run your Python script to stamp it again:

```toml
[meta]
name = "signature"

[trigger]
type = "expand"

[expansions]
"///sig" = "Your Name | you@example.com"
```

## Compose macros with `.do()`

Macros can reference each other by name — `.do("open_inventory")` runs that saved macro's action sequence inline at that point, and TOML files write the same thing as `"do:open_inventory"`:

```python
import keydaemon

(keydaemon.macro()
    .do("open_inventory")     # runs open_inventory.toml's actions here
    .tap("3").click()
    .do("close_inventory")
    .every(30).loop()
    .save("farm_sequence"))
```

`.do()` stores a **reference, not a copy** — the target's TOML is read fresh on every `.run()`, and `.save()` writes `do:name` into the file. So editing `open_inventory` (by hand or by re-running its script) updates every macro that does it, automatically. Only the target's actions are inlined; its own timing (`every`/`repeat`) is ignored, cycles are rejected, and profiles can't be `do`'d.
