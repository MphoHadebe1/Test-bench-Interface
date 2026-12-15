"""
ui/render.py - Smooth pictures for the interface, drawn with Pillow

Purpose:
    tkinter's canvas draws shapes with hard, stair-stepped edges and does not
    follow Windows display scaling. Everything in the interface that is a
    picture (the component icons, the little PC, the trend line, the header)
    is drawn here instead: each picture is painted K times bigger than it
    is shown, scaled down with a smoothing filter, and handed to a label as
    a CTkImage, which scales it again to the screen. The result has
    anti-aliased edges and stays sharp at 125, 150 and 200 percent scaling.

What this file holds:
    - badge(component, connected)            the component's icon on a rounded
                                             tile, green once connected
    - little_pc(component, link, w, h)       the PC and the component with an
                                             arrow each way (green = allowed)
    - trend(coords, w, h)                    a filled trend line from canvas
                                             coordinates (see plot_coords in
                                             component_screen.py)
    - header(width, height)                  the gradient band with the logo
                                             and the title
    - ctk_image(picture, w, h)               wraps a picture for a CTkLabel
    Sizes are in logical pixels. The pictures come back OUT times bigger;
    badge, little_pc and header are cached because they repeat.

What this file does NOT do:
    It makes no widgets and reads no state: callers pass what to draw. It
    needs no display, so it can be tested without a window.
"""

import math
from functools import lru_cache

import customtkinter as ctk
from PIL import Image, ImageDraw, ImageFont

from models import Component, LinkCode
from ui import theme

OUT = 2             # pixels made per logical pixel; CTkImage scales to the screen
SS = 4              # drawn this much bigger again, then smoothed down
K = OUT * SS
BADGE = 56          # the icon tile, logical pixels

_FONTS = {False: ("segoeui.ttf", "arial.ttf", "DejaVuSans.ttf"),
          True: ("segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf")}


@lru_cache(maxsize=None)
def _font(size, bold):
    """A TrueType font of this pixel size: Segoe UI on Windows, else a fallback."""
    for name in _FONTS[bold]:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


class _Canvas:
    """A transparent picture drawn in logical pixels, K times bigger inside."""

    def __init__(self, width, height):
        self.width, self.height = width, height
        self.image = Image.new("RGBA", (width * K, height * K), (0, 0, 0, 0))
        self.draw = ImageDraw.Draw(self.image)

    def box(self, x1, y1, x2, y2, fill, outline=None, radius=12, width=2):
        self.draw.rounded_rectangle(
            [x1 * K, y1 * K, x2 * K, y2 * K], radius=radius * K, fill=fill,
            outline=outline, width=round(width * K))

    def polygon(self, points, fill):
        self.draw.polygon([value * K for value in points], fill=fill)

    def oval(self, cx, cy, radius, fill=None, outline=None, width=0):
        self.draw.ellipse([(cx - radius) * K, (cy - radius) * K,
                           (cx + radius) * K, (cy + radius) * K],
                          fill=fill, outline=outline, width=round(width * K))

    def line(self, points, fill, width):
        """A line through flat [x1, y1, x2, y2, ...] with round ends and joints."""
        self.draw.line([value * K for value in points], fill=fill,
                       width=round(width * K), joint="curve")
        for x, y in zip(points[::2], points[1::2]):
            self.oval(x, y, width / 2, fill=fill)

    def arc(self, cx, cy, radius, start, end, fill, width):
        """An arc from start to end degrees (clockwise from 3 o'clock), round ends."""
        outer = radius + width / 2          # Pillow draws the stroke inside the box
        self.draw.arc([(cx - outer) * K, (cy - outer) * K, (cx + outer) * K,
                       (cy + outer) * K], start, end, fill=fill, width=round(width * K))
        for angle in (start, end):
            x = cx + radius * math.cos(math.radians(angle))
            y = cy + radius * math.sin(math.radians(angle))
            self.oval(x, y, width / 2, fill=fill)

    def text(self, x, y, text, size, fill, bold=False, anchor="mm"):
        self.draw.text((x * K, y * K), text, font=_font(round(size * K), bold),
                       fill=fill, anchor=anchor)

    def done(self):
        """The finished picture, OUT times the logical size, edges smoothed."""
        return self.image.resize((self.width * OUT, self.height * OUT), Image.LANCZOS)


def ctk_image(picture, width, height):
    """Wrap a picture from this module for a CTkLabel (sizes are logical pixels)."""
    return ctk.CTkImage(light_image=picture, dark_image=picture, size=(width, height))


# ----- icons -----

def _icon(canvas, component, cx, cy, colour, background):
    """Draw a component's icon, about 32 logical pixels high, centred on (cx, cy)."""
    if component == Component.STROBES:              # a flash
        canvas.polygon([cx + 4, cy - 16, cx - 9, cy + 3, cx - 1, cy + 3, cx - 5, cy + 16,
                        cx + 9, cy - 4, cx + 1, cy - 4], colour)
    elif component == Component.GPS:                # a location pin
        canvas.polygon([cx - 9, cy - 2, cx + 9, cy - 2, cx, cy + 16], colour)
        canvas.oval(cx, cy - 5, 11, fill=colour)
        canvas.oval(cx, cy - 5, 4, fill=background)
    elif component == Component.ESC_MOTOR:          # a cog
        for step in range(8):
            angle = step * math.pi / 4
            canvas.line([cx + 9 * math.cos(angle), cy + 9 * math.sin(angle),
                         cx + 15 * math.cos(angle), cy + 15 * math.sin(angle)], colour, 5)
        canvas.oval(cx, cy, 11, outline=colour, width=4)
        canvas.oval(cx, cy, 3, fill=colour)
    else:                                           # Lidar: a sensor sending beams
        y = cy + 9
        canvas.oval(cx, y, 4, fill=colour)
        for radius in (11, 18):
            canvas.arc(cx, y, radius, 215, 325, colour, 3)


@lru_cache(maxsize=None)
def badge(component, connected):
    """The component's icon on a rounded tile (green when connected), BADGE logical px."""
    fill = theme.GREEN_SOFT if connected else theme.BOX_FILL
    colour = theme.GREEN if connected else theme.GREY
    canvas = _Canvas(BADGE, BADGE)
    canvas.box(2, 2, BADGE - 2, BADGE - 2, fill,
               theme.GREEN if connected else theme.BOX_OUTLINE, radius=12, width=2)
    _icon(canvas, component, BADGE / 2, BADGE / 2 - 3, colour, fill)
    return canvas.done()


# ----- the little PC -----

_BOX_W, _BOX_H, _MARGIN, _BOX_TOP = 90, 64, 2, 18


def _arrow(canvas, x1, x2, y, colour):
    """A horizontal arrow from x1 to x2 with a solid head."""
    sign = 1 if x2 > x1 else -1
    canvas.line([x1, y, x2 - sign * 8, y], colour, 3)
    canvas.polygon([x2, y, x2 - sign * 11, y - 6, x2 - sign * 11, y + 6], colour)


@lru_cache(maxsize=None)
def little_pc(component, link, width, height):
    """The PC and the component with an arrow each way; green arrows are allowed."""
    connected = link != LinkCode.NONE
    canvas = _Canvas(width, height)
    left, right = _MARGIN + _BOX_W, width - _MARGIN - _BOX_W
    bottom = _BOX_TOP + _BOX_H
    canvas.box(_MARGIN, _BOX_TOP, left, bottom, theme.BOX_FILL, theme.BOX_OUTLINE)
    canvas.text((_MARGIN + left) / 2, _BOX_TOP + _BOX_H / 2, "PC", 15, theme.TEXT, bold=True)
    fill = theme.GREEN_SOFT if connected else theme.BOX_FILL
    colour = theme.GREEN if connected else theme.GREY
    canvas.box(right, _BOX_TOP, width - _MARGIN, bottom, fill,
               theme.GREEN if connected else theme.BOX_OUTLINE)
    middle = (right + width - _MARGIN) / 2
    _icon(canvas, component, middle, _BOX_TOP + 24, colour, fill)
    canvas.text(middle, _BOX_TOP + 52, component.value, 11, theme.TEXT, bold=True)
    for y, label_y, text, active, start, end in (
            (_BOX_TOP + 22, _BOX_TOP + 8, "To micro", link.pc_sends, left + 8, right - 8),
            (_BOX_TOP + 46, _BOX_TOP + 58, "To PC", link.pc_receives, right - 8, left + 8)):
        shade = theme.GREEN if active else theme.LINE_REST
        _arrow(canvas, start, end, y, shade)
        canvas.text(width / 2, label_y, text, 12, shade)
    return canvas.done()


# ----- the trend line -----

def trend(coords, width, height):
    """A filled trend line from flat canvas coordinates, with a dot on the last point."""
    canvas = _Canvas(width, height)
    canvas.line([4, height - 3, width - 4, height - 3], theme.BORDER, 1)
    if len(coords) >= 4:
        canvas.polygon(list(coords) + [coords[-2], height - 3, coords[0], height - 3],
                       theme.BLUE_SOFT)
        canvas.line(coords, theme.ACCENT, 2)
    if coords:
        canvas.oval(coords[-2], coords[-1], 5, fill=theme.BG)
        canvas.oval(coords[-2], coords[-1], 3.5, fill=theme.ACCENT)
    return canvas.done()


# ----- the header band -----

@lru_cache(maxsize=8)
def header(width, height):
    """The gradient band with the signal logo and the title, left aligned."""
    mask = Image.linear_gradient("L").rotate(90)    # black on the left, white on the right
    mask = mask.resize((width * OUT, height * OUT), Image.BILINEAR)
    image = Image.composite(Image.new("RGBA", mask.size, theme.HEADER_BG2),
                            Image.new("RGBA", mask.size, theme.HEADER_BG), mask)
    canvas = _Canvas(420, height)
    x, y = theme.PAD, height / 2
    canvas.oval(x + 19, y, 19, fill="#FFFFFF")
    canvas.line([x + 6, y + 2, x + 13, y + 2, x + 17, y - 10, x + 22, y + 10,
                 x + 26, y - 2, x + 32, y - 2], theme.HEADER_BG, 3)
    canvas.text(x + 52, y, theme.WINDOW_TITLE, theme.SIZE_LARGE + 2,
                theme.HEADER_TEXT, bold=True, anchor="lm")
    image.alpha_composite(canvas.done(), (0, 0))
    return image