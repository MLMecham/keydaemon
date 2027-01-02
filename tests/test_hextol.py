"""What keydaemon relies on hextol for, written down as plain numbers.

If a new hextol release changes one of these, saved macros would start matching
different colors. Don't just update the number: decide what should happen to them.
A weekly run on GitHub tries these against the newest hextol.
"""
import pytest
from hextol import is_match
from hextol.convert import hex_to_rgb
from hextol.distance import METHODS

from keydaemon.screen import default_tolerance

# How different two colors are, from 0 to 100.
DISTANCES = [
    # seen      wanted      channel euclidean weighted hue
    ("#3B82F6", "#3B82F6", 0.0, 0.0, 0.0, 0.0),
    ("#000000", "#FFFFFF", 100.0, 100.0, 100.0, 100.0),
    ("#F0F0F0", "#FFFFFF", 5.88, 5.88, 5.88, 5.88),
    ("#1D417B", "#3B82F6", 48.24, 32.22, 32.45, 0.11),  # the same blue in shadow
    ("#3B82F6", "#3A7D44", 69.8, 40.32, 38.74, 49.04),
    ("#C0392B", "#E74C3C", 15.29, 10.55, 10.44, 0.01),
    ("#FF0000", "#00FF00", 100.0, 81.65, 84.99, 66.67),
    ("#808080", "#3B82F6", 46.27, 30.95, 28.62, 100.0),  # gray has no hue
    ("#8A8A8A", "#808080", 3.92, 3.92, 3.92, 3.92),
    ("#0F0000", "#FF0000", 94.12, 54.34, 49.89, 100.0),  # too dark to have a hue
    ("#100000", "#FF0000", 93.73, 54.11, 49.7, 0.0),     # just bright enough
    ("#FF0026", "#FF2600", 14.9, 12.17, 12.17, 9.93),   # either side of red
]


def test_the_methods_are_the_ones_we_document():
    assert list(METHODS) == ["channel", "euclidean", "weighted", "hue"]


@pytest.mark.parametrize("seen, wanted, channel, euclidean, weighted, hue", DISTANCES)
def test_distances(seen, wanted, channel, euclidean, weighted, hue):
    expected = {"channel": channel, "euclidean": euclidean, "weighted": weighted, "hue": hue}
    for method, distance in expected.items():
        assert METHODS[method](hex_to_rgb(seen), hex_to_rgb(wanted)) == pytest.approx(distance, abs=0.01)


@pytest.mark.parametrize("method, just_in, just_out", [
    ("channel", "#0A0000", "#0B0000"),     # 10 and 11 out of 255
    ("euclidean", "#110000", "#120000"),
    ("weighted", "#150000", "#160000"),
    ("hue", "#FF2600", "#FF2700"),         # 9 degrees from red
])
def test_default_tolerances(method, just_in, just_out):
    target = "#FF0000" if method == "hue" else "#000000"
    tolerance = default_tolerance(method)
    assert is_match(just_in, target, tolerance, method)
    assert not is_match(just_out, target, tolerance, method)


def test_exact_colors_and_short_ones():
    from PIL import Image
    image = Image.new("RGB", (4, 4), "#33BBFF")
    assert is_match("#33BBFF", "#3BF", 0, "channel")
    assert is_match(image, "#3BF", 0, "channel", "any")
    assert is_match(image, "#33BBFF", 0, "channel", 1.0)
    assert not is_match(image, "#33BBFE", 0, "channel", "any")


@pytest.mark.parametrize("red, share, expected", [
    (0, "any", False), (1, "any", True), (29, 0.3, False), (30, 0.3, True), (99, 1.0, False),
])
def test_share_of_an_area(red, share, expected):
    from PIL import Image
    image = Image.new("RGB", (20, 5), "white")
    image.paste((255, 0, 0), (0, 0, 20, red // 20))
    for x in range(red % 20):
        image.putpixel((x, red // 20), (255, 0, 0))
    assert is_match(image, "#FF0000", 4, "channel", share) is expected
