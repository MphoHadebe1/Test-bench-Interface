"""
tests/test_render.py - Checks the smooth pictures of ui/render.py

Purpose:
    Proves, with no window, that the pictures are what the interface expects:
    the right size, transparent corners, anti-aliased edges (many levels of
    transparency, not two), the colour of each arrow for each link code, the
    trend line's last point and the header gradient from left to right.

How to run (from the protocol_monitor folder):
    python -m tests.test_render
    or, if that import path fails:
    python tests/test_render.py

What this file does NOT do:
    It opens no window and needs no display.
"""

import os
import sys

# Lets this file also run directly by making the project folder importable.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import ImageColor  # noqa: E402

from models import Component, LinkCode  # noqa: E402
from ui import render, theme  # noqa: E402

_failed = []


def check(name, condition):
    print(("PASS  " if condition else "FAIL  ") + name)
    if not condition:
        _failed.append(name)


def near(pixel, colour, tolerance=12):
    """True when an RGBA pixel is within tolerance of a '#RRGGBB' colour."""
    wanted = ImageColor.getrgb(colour)
    return all(abs(a - b) <= tolerance for a, b in zip(pixel[:3], wanted))


def main():
    size = render.BADGE * render.OUT
    for component in Component:
        tile = render.badge(component, True)
        check(f"{component.value} icon: the picture is {size} x {size}", tile.size == (size, size))
        check(f"{component.value} icon: the corners are transparent, the middle is not",
              tile.getpixel((0, 0))[3] == 0 and tile.getpixel((size // 2, size // 2))[3] > 0)
        alphas = {tile.getpixel((x, y))[3] for x in range(size) for y in range(size)}
        check(f"{component.value} icon: the edges are smoothed ({len(alphas)} levels of transparency)",
              len(alphas) > 20)
    check("a picture is made once and reused",
          render.badge(Component.GPS, True) is render.badge(Component.GPS, True))
    check("connected and not connected look different",
          render.badge(Component.GPS, True).tobytes() != render.badge(Component.GPS, False).tobytes())

    width, height = 304, 100
    pc = render.little_pc(Component.ESC_MOTOR, LinkCode.BOTH, width, height)
    check("the little PC is the size asked, times OUT",
          pc.size == (width * render.OUT, height * render.OUT))
    x = width * render.OUT // 2
    upper, lower = (18 + 22) * render.OUT, (18 + 46) * render.OUT        # the two arrow lines
    for link, up, down, name in ((LinkCode.BOTH, theme.GREEN, theme.GREEN, "11"),
                                 (LinkCode.NONE, theme.LINE_REST, theme.LINE_REST, "00"),
                                 (LinkCode.RECEIVE_ONLY, theme.LINE_REST, theme.GREEN, "01"),
                                 (LinkCode.SEND_ONLY, theme.GREEN, theme.LINE_REST, "10")):
        picture = render.little_pc(Component.ESC_MOTOR, link, width, height)
        check(f"link {name}: the to-micro arrow and the to-PC arrow have the right colours",
              near(picture.getpixel((x, upper)), up) and near(picture.getpixel((x, lower)), down))

    empty = render.trend([], 100, 40)
    check("an empty trend is only a baseline",
          sum(empty.getchannel("A").histogram()[1:]) < 0.1 * empty.width * empty.height)
    line = render.trend([6.0, 30.0, 50.0, 10.0, 94.0, 30.0], 100, 40)
    check("a trend line has its last point marked in the accent colour",
          near(line.getpixel((94 * render.OUT, 30 * render.OUT)), theme.ACCENT))
    check("the area under the trend line is filled",
          near(line.getpixel((50 * render.OUT, 35 * render.OUT)), theme.BLUE_SOFT))

    band = render.header(600, 60)
    check("the header is the size asked, times OUT", band.size == (600 * render.OUT, 60 * render.OUT))
    check("the header goes from the left blue to the right blue",
          near(band.getpixel((2, 2)), theme.HEADER_BG, 6)
          and near(band.getpixel((band.width - 2, band.height - 2)), theme.HEADER_BG2, 6))

    print()
    if _failed:
        print(f"{len(_failed)} check(s) FAILED")
        sys.exit(1)
    print("All checks passed")


if __name__ == "__main__":
    main()