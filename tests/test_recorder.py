"""Turning recorded clicks and keys into steps, and the `capture` options."""
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from click.testing import CliRunner
from PIL import Image

from keydaemon import _windows, cli, loader, screen
from keydaemon.actions import PressAction
from keydaemon.recorder import ClickPictures, ClickWatcher, Recorder, key_name, wait_for_look


def record(*events, **kwargs):
    """Steps for events like (0.0, "down", "a") and (1.5, "click", 10, 20)."""
    now = [0.0]
    r = Recorder(clock=lambda: now[0])
    for when, kind, *what in events:
        now[0] = when
        {"click": r.click, "down": r.key_down, "up": r.key_up}[kind](*what)
    return r.steps(**kwargs)


def test_clicks_and_keys_keep_their_order_and_pauses():
    assert record(
        (5.0, "click", 10, 20), (5.5, "down", "esc"), (5.55, "up", "esc"), (6.0, "click", 300, 40),
    ) == ["move_to:10,20", "click:left", "wait:0.5", "tap:esc", "wait:0.45",
          "move_to:300,40", "click:left"]


def test_held_combination():
    assert record(
        (0, "down", "ctrl"), (0.1, "down", "c"), (0.15, "up", "c"), (0.2, "up", "ctrl"), pause=0,
    ) == ["press:ctrl", "tap:c", "release:ctrl"]


def test_long_pause_is_cut_but_not_while_a_key_is_held():
    assert record((0, "click", 1, 1), (60, "click", 500, 1))[2] == "wait:2"
    assert record(
        (0, "down", "w"), (1, "down", "space"), (1.05, "up", "space"), (10, "up", "w"),
    ) == ["press:w", "wait:1", "tap:space", "wait:8.95", "release:w"]


def test_long_hold_keeps_its_time():
    assert record((0, "down", "w"), (3, "up", "w")) == ["tap:w:3.00"]


@pytest.mark.parametrize("pause, between", [(0, []), (0.01, ["wait:0.01"])])
def test_fixed_pause(pause, between):
    steps = record((0, "click", 1, 1), (9, "click", 500, 1), pause=pause)
    assert steps == ["move_to:1,1", "click:left", *between, "move_to:500,1", "click:left"]


@pytest.mark.parametrize("second, steps", [
    ((0.2, "click", 12, 21), ["move_to:10,20", "click:left:2"]),
    ((0.2, "click", 60, 20), ["move_to:10,20", "click:left", "wait:0.2", "move_to:60,20", "click:left"]),
    ((0.8, "click", 10, 20), ["move_to:10,20", "click:left", "wait:0.8", "move_to:10,20", "click:left"]),
])
def test_double_click(second, steps):
    assert record((0, "click", 10, 20), second) == steps


def test_repeats_and_keys_held_from_before_are_ignored():
    assert record((0, "up", "enter"), (1, "down", "a"), (1.5, "down", "a"), (1.6, "up", "a")) == [
        "tap:a:0.60"]


def test_a_key_still_held_at_the_end_is_released():
    assert record((0, "down", "shift"), (1, "click", 5, 5), pause=0)[-1] == "release:shift"


def test_held_arrows_are_not_mouse_buttons():
    steps = record((0, "down", "left"), (1, "down", "a"), (1.1, "up", "a"), (2, "up", "left"), pause=0)
    assert steps == ["press:arrow_left", "tap:a", "release:arrow_left"]
    ctrl = MagicMock()
    PressAction("arrow_left").execute(ctrl)
    ctrl.keyboard.press.assert_called_once_with(ctrl.Key.left)
    ctrl.mouse.press.assert_not_called()


def test_emergency_kill_combo_is_left_out():
    steps = record(*((0, "down", k) for k in ("ctrl", "shift_r", "alt", "f12")), pause=0)
    assert not any("f12" in s for s in steps)


@pytest.mark.parametrize("key, expected", [
    (SimpleNamespace(name="shift_l"), "shift"),
    (SimpleNamespace(name="esc"), "esc"),
    (SimpleNamespace(vk=0x67, char=None), "7"),     # number pad
    (SimpleNamespace(vk=0x41, char="A"), "a"),
    (SimpleNamespace(vk=1, char=":"), None),        # would break the step format
    (SimpleNamespace(vk=1, char=None), None),
    (None, None),
])
def test_key_names(key, expected):
    assert key_name(key, canonical=lambda k: k) == expected


# ---------------------------------------------------------------------------
# keydaemon capture
# ---------------------------------------------------------------------------

@pytest.fixture
def capture(tmp_path, monkeypatch):
    """Run `capture mine` while these keys are pressed, one after the other."""
    monkeypatch.setattr(cli, "macro_path", lambda name: tmp_path / f"{name}.toml")
    monkeypatch.setattr(loader, "macro_path", lambda name: tmp_path / f"{name}.toml")
    pressed = []

    def keyboard(on_press, on_release):
        def join():
            for name in pressed:
                key = SimpleNamespace(name=name) if len(name) > 1 else SimpleNamespace(char=name)
                if on_press(key) is False:
                    return
                on_release(key)
            pytest.fail("the recording never ended")

        listener = MagicMock(canonical=lambda k: k)
        listener.join = join
        return listener

    monkeypatch.setattr("pynput.keyboard.Listener", keyboard)

    def run(*args, keys):
        pressed[:] = keys
        return CliRunner().invoke(cli.main, ["capture", "mine", *args])
    return run


def test_keys_are_recorded_only_when_asked(capture, tmp_path):
    result = capture(keys=["a", "b", "esc"])
    assert "Nothing recorded" in result.output
    assert not (tmp_path / "mine.toml").exists()


def test_capture_keys_saves_a_macro_that_loads(capture):
    result = capture("--keys", "--pause", "0", keys=["esc", '"', "\\", ";", "f10"])
    assert result.exit_code == 0, result.output
    assert "passwords" in result.output
    assert [a.key for a in loader.load_macro("mine").actions] == ["esc", '"', "\\", ";"]


def test_stop_key_can_be_changed(capture):
    result = capture("--keys", "--stop-key", "F12", keys=["f10", "f12"])
    assert result.exit_code == 0, result.output
    assert [a.key for a in loader.load_macro("mine").actions] == ["f10"]


@pytest.mark.parametrize("args", [
    ["--color", "--keys"], ["--color", "--pause", "0"], ["--pause", "-1"], ["--stop-key", "nope"],
])
def test_bad_options_are_refused(capture, monkeypatch, args):
    monkeypatch.setattr("pynput.keyboard.Key", SimpleNamespace(esc=1))
    assert capture(*args, keys=["esc"]).exit_code == 2


def test_capture_asks_for_a_missing_name(capture, monkeypatch, tmp_path):
    capture("--keys", keys=["a", "f10"])  # sets the keys
    (tmp_path / "mine.toml").unlink()
    result = CliRunner().invoke(cli.main, ["capture", "--keys"], input="mine\n")
    assert result.exit_code == 0, result.output
    assert "Name for this macro" in result.output
    assert "keydaemon run mine, then press F6" in result.output
    assert len(loader.load_macro("mine").actions) == 1


# ---------------------------------------------------------------------------
# --checks and --pictures
# ---------------------------------------------------------------------------

def _button(color="#3B82F6", text="white"):
    """11x11 pixels of a button, with some text on it."""
    image = Image.new("RGB", (11, 11), color)
    image.paste(text, (3, 3, 8, 8))
    return image


def test_waits_for_the_color_that_covers_most(tmp_path, monkeypatch):
    step = wait_for_look(_button(), 635, 507)
    assert step == "wait_for_color:635,507,11x11:#3B82F6:min=39%:every=0.1:10"  # 96 of 121 pixels
    monkeypatch.setattr(loader, "macro_path", lambda name: tmp_path / f"{name}.toml")
    (tmp_path / "main.toml").write_text(f'[actions]\nsequence = ["{step}"]')
    (action,) = loader.load_macro("main").actions
    for image, expected in [(_button(), True), (_button(text="#3B82F6"), True), (_button("#1D417B"), False)]:
        assert screen.sample_matches(image, action.hex_color, None, action.min_percent) is expected


def test_slightly_different_colors_count_together():
    gradient = Image.new("RGB", (11, 11))
    for x in range(11):
        gradient.paste((100 + x, 50, 50), (x, 0, x + 1, 11))
    assert ":min=50%:" in wait_for_look(gradient, 0, 0)


def test_noise_has_nothing_to_wait_for():
    noise = Image.new("RGB", (11, 11))
    noise.putdata([((i * 53) % 256, (i * 97) % 256, (i * 193) % 256) for i in range(121)])
    assert wait_for_look(noise, 0, 0) is None


@pytest.fixture
def watch(monkeypatch):
    """A watcher on a pretend screen, where what is at each place can change."""
    state = SimpleNamespace(now=100.0, mouse=(50, 50), color="red", reads=[], read_time=0.0)

    def read_sample(x, y, size):
        state.reads.append((x, y, *size))
        image = Image.new("RGB", size, state.color)
        state.now += state.read_time
        return image
    monkeypatch.setattr(screen, "mouse_position", lambda: state.mouse)
    monkeypatch.setattr(screen, "read_sample", read_sample)
    monkeypatch.setattr(_windows, "screen_bounds", lambda: (-100, 0, 200, 100))
    state.recorder = Recorder(clock=lambda: state.now)
    state.said = []
    state.watcher = ClickWatcher(state.recorder, say=state.said.append)
    return state


def test_uses_what_was_there_before_the_click(watch):
    watch.watcher._look()
    watch.now, watch.color = 100.1, "blue"  # the click changed it
    watch.watcher._handle(watch.recorder.click(51, 50))
    assert watch.recorder.steps() == [
        "move_to:51,50", "wait_for_color:45,45,11x11:#FF0000:min=50%:every=0.1:10", "click:left",
    ]


def test_a_look_that_ends_after_the_click_is_not_used(watch):
    watch.watcher._look()
    watch.now = 100.1
    click = watch.recorder.click(50, 50)
    watch.color, watch.read_time = "blue", 0.05
    watch.watcher._look()
    watch.watcher._handle(click)
    assert "#FF0000" in watch.recorder.steps()[1]


@pytest.mark.parametrize("now, x", [(101, 50), (100.1, 70)])
def test_says_so_if_that_was_long_ago_or_somewhere_else(watch, now, x):
    watch.watcher._look()
    watch.now, watch.color = now, "blue"
    watch.watcher._handle(watch.recorder.click(x, 50))
    assert watch.recorder.steps() == [f"move_to:{x},50", "click:left"]  # better none than a wrong one
    assert "Couldn't see that spot" in watch.said[0]


@pytest.mark.parametrize("at, area", [
    ((0, 0), (-5, 0, 11, 6)), ((-100, 99), (-100, 94, 6, 6)), ((99, 50), (94, 45, 6, 11)),
])
def test_never_reads_past_the_edge_of_the_screen(watch, at, area):
    watch.mouse = at
    watch.watcher._look()
    assert watch.reads == [area]


def test_double_click_waits_once(watch):
    watch.watcher._look()
    for when in (100.1, 100.3):
        watch.now = when
        watch.watcher._handle(watch.recorder.click(50, 50))
    steps = watch.recorder.steps()
    assert [s.split(":")[0] for s in steps] == ["move_to", "wait_for_color", "click"]
    assert steps[-1] == "click:left:2"


def test_a_failed_look_keeps_the_click(watch, monkeypatch):
    monkeypatch.setattr(screen, "read_sample", MagicMock(side_effect=OSError("no screen")))
    watch.watcher.start()
    time.sleep(0.2)
    watch.watcher.clicked(watch.recorder.click(50, 50))
    watch.watcher.finish()
    assert watch.recorder.steps() == ["move_to:50,50", "click:left"]
    assert "no screen" in watch.said[0]


@pytest.fixture
def album(tmp_path, monkeypatch):
    said, taken = [], []

    def take(cls):
        taken.append(time.monotonic())
        return SimpleNamespace(save=lambda file: (time.sleep(0.3), file.write(b"x")))
    monkeypatch.setattr(screen.Screenshot, "take", classmethod(take))
    pictures = ClickPictures(tmp_path, say=said.append)
    pictures.start()
    return SimpleNamespace(pictures=pictures, said=said, taken=taken, folder=tmp_path)


def test_pictures_are_taken_right_away_even_while_saving(album):
    clicks = []
    for _ in range(3):
        clicks.append(time.monotonic())
        album.pictures.clicked()
        time.sleep(0.05)
    album.pictures.finish()
    assert all(taken - clicked < 0.25 for clicked, taken in zip(clicks, album.taken))
    assert sorted(p.name for p in album.folder.iterdir()) == ["click-1.png", "click-2.png", "click-3.png"]
    assert album.pictures.saved == 3 and album.said == []


def test_no_picture_is_taken_after_the_end(album):
    for _ in range(12):
        album.pictures.clicked()
    time.sleep(0.05)
    ended = time.monotonic()
    album.pictures.finish()
    # One may have been waiting for room when the end came.
    assert all(taken <= ended + 0.01 for taken in album.taken)
    assert len(album.taken) < 12
    assert len(album.taken) + len(album.said) == 12


def test_half_a_picture_is_removed(tmp_path, monkeypatch):
    def save(file):
        file.write(b"half")
        raise OSError("disk full")
    monkeypatch.setattr(screen.Screenshot, "take", classmethod(lambda cls: SimpleNamespace(save=save)))
    said = []
    pictures = ClickPictures(tmp_path, say=said.append)
    pictures.start()
    pictures.clicked()
    time.sleep(0.1)
    pictures.finish()
    assert list(tmp_path.iterdir()) == [] and pictures.saved == 0
    assert "disk full" in said[0]


@pytest.fixture
def one_click(monkeypatch, tmp_path, watch):
    left = object()

    def mouse_listener(on_click):
        time.sleep(0.2)  # long enough to have looked, and to take a picture afterwards
        on_click(50, 50, left, True)
        on_click(50, 50, left, False)
        time.sleep(0.2)
        return MagicMock()
    monkeypatch.setattr("pynput.mouse.Button", SimpleNamespace(left=left))
    monkeypatch.setattr("pynput.mouse.Listener", mouse_listener)
    for module in (cli, loader):
        monkeypatch.setattr(module, "macro_path", lambda name: tmp_path / f"{name}.toml")
    shot = screen.Screenshot(Image.new("RGB", (200, 100)), (-100, 0))
    monkeypatch.setattr(screen.Screenshot, "take", classmethod(lambda cls: shot))
    return lambda *options: CliRunner().invoke(cli.main, ["capture", "mine", *options])


def test_checks_option(one_click):
    result = one_click("--checks")
    assert result.exit_code == 0, result.output
    assert "waits up to 10 seconds" in result.output
    assert len(loader.load_macro("mine").actions) == 3


def test_neither_happens_unless_asked(one_click, watch, tmp_path):
    one_click()
    assert len(loader.load_macro("mine").actions) == 2
    assert watch.reads == []
    assert [p.name for p in tmp_path.iterdir()] == ["mine.toml"]


def test_pictures_option(one_click, tmp_path):
    folder = tmp_path / "new" / "shots"
    result = one_click("--pictures", str(folder))
    assert result.exit_code == 0, result.output
    assert "close anything private" in result.output
    shot, ours = screen.Screenshot.open(folder / "click-1.png")
    assert ours and shot.corner == (-100, 0)
    assert len(loader.load_macro("mine").actions) == 2  # no checks unless asked
    again = one_click("--pictures", str(folder), "--force")
    assert again.exit_code == 1 and "already has files" in again.output


def test_a_folder_that_cannot_be_made(one_click, tmp_path):
    (tmp_path / "file").write_text("x")
    result = one_click("--pictures", str(tmp_path / "file" / "shots"))
    assert result.exit_code == 1 and "Can't make the folder" in result.output


def test_no_empty_folder_is_left(one_click, tmp_path, monkeypatch):
    monkeypatch.setattr("pynput.mouse.Listener", lambda on_click: MagicMock())
    one_click("--pictures", str(tmp_path / "shots"))
    assert list(tmp_path.iterdir()) == []


def test_color_mode_has_neither(one_click):
    assert one_click("--color", "--checks").exit_code == 2
    assert one_click("--color", "--pictures", "x").exit_code == 2
