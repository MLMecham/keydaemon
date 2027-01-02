"""`keydaemon check`, and the screenshots it can look at."""
import io

import pytest
from click.testing import CliRunner
from PIL import Image

from keydaemon import _windows, cli, loader, report, screen
from keydaemon.checks import Check
from keydaemon.screen import Screenshot

RED, BLUE = (255, 0, 0), (0, 0, 255)


@pytest.fixture
def picture():
    """A white 100x100 picture with 30 red pixels at the top left, one of them slightly off."""
    image = Image.new("RGB", (100, 100), "white")
    image.paste(RED, (0, 0, 10, 3))
    image.putpixel((0, 0), (255, 9, 0))
    return Screenshot(image)


def _examine(picture, *args, **options):
    return report.examine(Check(*args, **options), picture.read_sample)


@pytest.mark.parametrize("options, matched, detail", [
    (dict(size=(10, 10), min_percent=30), True, "needs 30%, found 30%"),
    (dict(size=(10, 10), min_percent=30, tolerance=0), False, "needs 30%, found 29%"),
    (dict(size=(10, 10), min_percent=31), False, "needs 31%, found 30%"),
    (dict(size=(10, 10)), True, "found 30 matching pixels (30%)"),
    (dict(size=(1, 1)), True, "found 1 matching pixel (100%)"),
    (dict(), True, "found #FF0900, 3.5 away from #FF0000 (up to 4 is fine)"),
    (dict(tolerance=3.5), False, "found #FF0900, 3.53 away from #FF0000 (up to 3.5 is fine)"),
    (dict(tolerance=3.52, method="channel"), False, "3.53 away from #FF0000 (up to 3.52 is fine)"),
])
def test_numbers_behind_an_answer(picture, options, matched, detail):
    found = _examine(picture, 0, 0, "#FF0000", **options)
    assert found.matched is matched
    assert detail in found.detail


def test_closest_color_when_nothing_matches(picture):
    picture.image.putpixel((52, 51), (0, 0, 240))
    found = _examine(picture, 50, 50, "#0000FF", size=(10, 5))
    assert found.detail == (
        "needs 1 matching pixel, found 0. The closest color is #0000F0, 5.9 away (up to 4 is fine)"
    )


@pytest.mark.parametrize("share, needed, shown", [
    (29.9996, 30, "29.9996%"), (30.0, 30, "30%"), (0.004, None, "0.004%"), (0, None, "0%"),
    (12.345, 5, "12.3%"), (99.99, 100, "99.99%"),
])
def test_rounding_never_hides_the_reason(share, needed, shown):
    assert report._percent(share, needed) == shown


# ---------------------------------------------------------------------------
# The command
# ---------------------------------------------------------------------------

@pytest.fixture
def check(tmp_path, monkeypatch, picture):
    """Write a macro and check it against the picture. red and white are true, blue isn't."""
    for module in (loader, cli):
        monkeypatch.setattr(module, "macro_path", lambda name: tmp_path / f"{name}.toml")
    monkeypatch.setattr(screen, "read_sample", picture.read_sample)
    (tmp_path / "heal.toml").write_text('[actions]\nsequence = ["tap:h"]')

    def run(steps, *options, name="main"):
        (tmp_path / "main.toml").write_text(
            '[checks]\nred = "5,1:#FF0000"\nwhite = "50,50,10x10:#FFF:min=90%"\nblue = "5,1:#0000FF"\n'
            f"[actions]\nsequence = [\n{steps}\n]\n", encoding="utf-8",
        )
        return CliRunner().invoke(cli.main, ["check", name, *options])
    return run


def _decisions(result):
    assert result.exit_code == 0, result.output
    return [line[2:] for line in result.output.split("What it would do now:\n")[1].splitlines()]


def test_shows_every_check_once(check):
    output = check('{ if = "red or white or blue", do = [] }, "if_color:5,1:#FF0000:then=heal"').output
    assert [line.split()[:2] for line in output.splitlines()[1:4]] == [["red", "yes"], ["white", "yes"], ["blue", "no"]]
    assert output.splitlines()[4].split()[:3] == ["step", "2", "yes"]
    assert " ms " in output


@pytest.mark.parametrize("steps, expected", [
    ('{ if = "blue", do = "tap:a" }, { else_if = "red and not blue", do = ["tap:b", "wait:1"] }, { else = "heal" }', [
        'step 1  if "blue": no', 'step 2  else_if "red and not blue": yes -> tap:b, wait:1',
        "step 3  else: not asked, because step 2 runs",
    ]),
    ('{ if = "blue", do = "tap:a" }, { else = "heal" }', ['step 1  if "blue": no', "step 2  else -> do:heal"]),
    ('"tap:a", { if = "red", do = [{ if = "blue", do = "tap:b" }, "tap:c"] }', [
        'step 2  if "red": yes -> if ..., tap:c', '  step 2.1  if "blue": no',
    ]),
    ('{ if = "red", do = "next:round" }, { if = "blue", do = "tap:b" }', [
        'step 1  if "red": yes -> next:round', "next:round: the steps after this don't run",
    ]),
    ('{ repeat = 2, do = [{ if = "red", do = "next:round" }, { if = "blue", do = [] }] }, { if = "blue", do = [] }', [
        "step 1  repeat 2 times:", '  step 1.1  if "red": yes -> next:round', "  next:round: the steps after this don't run",
        'step 2  if "blue": no',
    ]),
    ('{ repeat = 2, do = [{ if = "red", do = "stop:self" }] }, { if = "blue", do = [] }', [
        "step 1  repeat 2 times:", '  step 1.1  if "red": yes -> stop:self', "  stop:self: the steps after this don't run",
    ]),
    ('{ if = "blue", wait_up_to = 20, do = "tap:b" }', ['step 1  if "blue": no right now, but it keeps looking for 20 s']),
    ('"wait_for_color:5,1:#0000FF", "if_color:5,1:#0000FF:then=heal"', [
        "step 1  wait_for_color: no, would wait", "step 2  if_color: no -> nothing",
    ]),
    ('"tap:a", "stop:self", { if = "red", do = [] }', []),
])
def test_says_what_would_run(check, steps, expected):
    result = check(steps)
    if expected:
        assert _decisions(result) == expected
    else:
        assert "What it would do now" not in result.output


def test_macro_that_never_looks(check, tmp_path):
    assert "doesn't look at the screen" in check("", name="heal").output


@pytest.mark.parametrize("steps, options, problem", [
    ('{ if = "green", do = [] }', [], 'no check called "green"'),
    ("", ["--save", "a.jpg"], ".png"), ("", ["--save", "a.png", "--image", "pyproject.toml"], "don't go with it"),
    ("", ["--image", "pyproject.toml"], "isn't a picture"), ("", ["--delay", "nan"], "number of seconds"),
    ("", ["--save", "no/such/folder/a.png"], "Couldn't save"),
])
def test_problems_are_one_sentence(check, steps, options, problem):
    result = check(steps, *options)
    assert result.exit_code != 0
    assert problem in result.output and "Traceback" not in result.output


def test_pictures_that_do_not_open(check, tmp_path, monkeypatch):
    def broken(path):
        raise SyntaxError("broken PNG file")
    monkeypatch.setattr(Image, "open", broken)
    assert "isn't a picture" in check("", "--image", "pyproject.toml").output


def test_a_screen_that_cannot_be_read(check, monkeypatch):
    def fail(*_):
        raise OSError("screen grab failed")
    monkeypatch.setattr(screen, "read_sample", fail)
    result = check('{ if = "red", do = [] }')
    assert result.exit_code == 1 and "red: screen grab failed" in result.output


def test_unused_checks_are_mentioned_once(check):
    assert check("").output.count('no step uses the check "red"') == 1


@pytest.fixture
def saved(tmp_path, check):
    def write(name, steps):
        (tmp_path / f"{name}.toml").write_text(
            f'[checks]\nred = "5,1:#0000FF"\n[actions]\nsequence = [{steps}]')
    return write


def test_follows_saved_macros_with_their_own_checks(check, saved):
    saved("fight", '"tap:x", { if = "red", do = "tap:a" }, { else = "next:round" }')
    result = check('"do:fight", { if = "red", do = "tap:b" }')
    assert _decisions(result) == [
        "step 1  do:fight:", '  step 2  if "red": no', "  step 3  else -> next:round",
        "  next:round: the steps after this don't run", 'step 2  if "red": yes -> tap:b',
    ]
    assert [line.split()[:3] for line in result.output.splitlines() if "fight: red" in line] == [["fight:", "red", "no"]]


@pytest.mark.parametrize("first", [
    '"do:panic"', '{ if = "red", do = "panic" }', '{ repeat = 2, do = ["do:panic"] }',
    '"if_color:5,1:#FF0000:then=panic"',
])
def test_a_saved_macro_can_stop_everything(check, saved, first):
    saved("panic", '"tap:a", "stop:self"')
    decisions = _decisions(check(f'{{ if = "blue", do = [] }}, {first}, {{ if = "red", do = "tap:b" }}'))
    assert decisions[-1].strip() == "stop:self: the steps after this don't run"
    assert not any("tap:b" in line for line in decisions)


def test_a_color_step_as_the_branch_of_another(check):
    result = check('"if_color:5,1:#FF0000:then=wait_for_color:50,50:#00FF00:5:else=tap:a"')
    assert _decisions(result) == [
        "step 1  if_color: yes -> wait_for_color:50,50:#00FF00:5", "  step 1.1  wait_for_color: no, would wait",
    ]
    assert "  step 1 then  no " in result.output


def test_nothing_is_pressed(check, monkeypatch):
    monkeypatch.setattr("keydaemon.runner._make_controller", lambda: pytest.fail("made a controller"))
    check('"tap:a", { if = "red", do = ["tap:b", "stop:all"] }')


# ---------------------------------------------------------------------------
# Screenshots
# ---------------------------------------------------------------------------

def test_saved_screenshot_keeps_positions_left_of_the_main_monitor(tmp_path, picture):
    picture.corner = (-100, -50)
    path = tmp_path / "shot.png"
    with path.open("wb") as file:
        picture.save(file)
    shot, ours = Screenshot.open(path)
    assert ours
    assert shot.read_sample(-95, -49) == RED
    assert shot.read_sample(-95, -49, (2, 1)).getpixel((1, 0)) == RED
    # Where there is no monitor, the screen reads as black too.
    assert shot.read_sample(-101, 0) == shot.read_sample(-95, 50) == (0, 0, 0)
    assert shot.read_sample(-1, 0, (2, 1)).tobytes() == b"\xff\xff\xff\0\0\0"


def test_outside_a_picture_from_elsewhere(picture):
    picture.whole = False
    for outside in [(-1, 0), (0, 100), (95, 0, (6, 1))]:
        with pytest.raises(ValueError, match="outside"):
            picture.read_sample(*outside)


def test_save_then_image_gives_the_same_answers(check, tmp_path, monkeypatch, picture):
    monkeypatch.setattr(Screenshot, "take", classmethod(lambda cls: picture))
    path = str(tmp_path / "shot.png")
    steps = '{ if = "red", do = "heal" }'
    saved, again = check(steps, "--save", path), check(steps, "--image", path)
    assert _decisions(saved) == _decisions(again) == ['step 1  if "red": yes -> do:heal']
    assert "Warning" not in again.output
    assert "already exists" in check(steps, "--save", path).output


def test_other_pictures_get_a_warning(check, tmp_path):
    path = tmp_path / "other.png"
    Image.new("RGB", (100, 100)).save(path)
    assert "keydaemon didn't take this screenshot" in check('{ if = "red", do = [] }', "--image", str(path)).output


def test_take_covers_every_monitor(monkeypatch):
    monkeypatch.setattr(_windows, "screen_bounds", lambda: (-30, -20, 60, 40))
    read = []
    monkeypatch.setattr(screen, "_region_image", lambda *area: read.append(area) or Image.new("RGB", area[2:]))
    shot = Screenshot.take()
    assert read == [(-30, -20, 60, 40)]
    assert shot.corner == (-30, -20)
    shot.save(io.BytesIO())
