"""
ui/diagram_panel.py - The PC and converter diagram

Purpose:
    Draws the link this app watches, two boxes joined by a line:

        [ PC ] ============ [ Converter ]

    The colours follow the connection state. A soft light runs along the
    line all the time, and when bytes move it speeds up and shows the
    direction.

What this file holds:
    - DiagramPanel, a drawing area with:
        refresh(core)       redraw the colours and caption from the core's
                            connection state ("connection_state" event)
        flash(direction)    make the light run in that direction for a
                            moment, then let it settle ("row_added" /
                            "row_updated")
    - Colours by connection state (all from ui/theme.py):
        Disconnected  grey boxes, a very faint slow light,
                      "Plug the converter into USB"
        Detected      still grey, a little brighter (port not open yet)
        Connected     green boxes, green line, a steady green light,
                      "Connected on COM4"
        Error         red boxes, red line; once the port is gone the
                      state is Disconnected and everything is grey again
    - The light on the line:
        resting       a slow glow sliding from the PC to the converter,
                      in the colour of the connection state
        bytes moving  fast bright streaks with an arrow head in the
                      direction of travel (cyan to the PC, violet to the
                      converter, both lanes for Both), plus a small label.
                      It eases in when bytes arrive and eases out
                      ARROW_FLASH_S seconds (config.py) after the last row.
    - A small status dot in each box that breathes while connected.

Quality:
    The tkinter canvas cannot smooth edges, so the shapes (boxes, line,
    light, arrow heads, dots) are drawn with Pillow at 3x size and scaled
    down, which gives clean anti-aliased edges and soft glows. The picture
    is shown as one image on the canvas; the words stay normal canvas text
    so they look like the rest of the window. Needs Pillow (requirements.txt).

Rules it follows:
    - It only displays what monitor_core published. The only things it
      remembers itself are the animation (which way the light runs and how
      bright it is), which is not app state.
    - The still picture (boxes) is built when the state or size changes;
      each animation frame copies it and draws the moving parts on top.
    - Colours, fonts and spacing come from ui/theme.py.
    - All methods must be called on the UI thread (app_window does this
      after draining the event queue).

What this file does NOT do:
    It reads no port and counts nothing.
"""

import math
import time
import tkinter as tk

import customtkinter as ctk
from PIL import Image, ImageDraw, ImageTk

import config
from ui import theme
from models import ConnectionState, Direction

# Diagram sizes (pixels)
BOX_W = 150
BOX_H = 72
DIAGRAM_H = 180
LINE_Y = 70
LINE_WIDTH = 3
LINE_INSET = 12         # gap between a box edge and the end of the line
LANE = 5                # lane offset when both directions are lit
ARROW_LEN = 14
SS = 3                  # the picture is drawn this many times bigger, then
                        # scaled down: that is what smooths the edges
RESTORE = 8             # pixels around a box that light never paints over

# Animation
FRAME_MS = 33           # about 30 frames a second
EASE_RATE = 9.0         # how quickly the traffic light fades in and out

REST_SPEED = 80.0       # pixels per second
REST_SPACING = 230.0    # distance between two lights
REST_TAIL = 70.0
ACTIVE_SPEED = 460.0
ACTIVE_SPACING = 120.0
ACTIVE_TAIL = 100.0
TAIL_STEPS = 28         # the tail is drawn as this many fading pieces
FADE_EDGE = 28.0        # a light fades in and out over this distance
GLOW_RINGS = 8          # soft halo around a light, drawn as rings

# How bright the resting light is for each connection state.
REST_STRENGTH = {
    ConnectionState.DISCONNECTED: 0.30,
    ConnectionState.DETECTED: 0.55,
    ConnectionState.CONNECTED: 1.0,
    ConnectionState.ERROR: 0.80,
}

# (box fill, box outline, box label, line) for each connection state.
# Detected stays grey: the boxes only turn green once the port is open.
_GREY_LOOK = (theme.BOX_FILL, theme.BOX_OUTLINE, theme.TEXT_MUTED,
              theme.LINE_REST)
LOOKS = {
    ConnectionState.DISCONNECTED: _GREY_LOOK,
    ConnectionState.DETECTED: _GREY_LOOK,
    ConnectionState.CONNECTED: (theme.GREEN_SOFT, theme.GREEN, theme.GREEN,
                                theme.LINE_CONNECTED),
    ConnectionState.ERROR: (theme.RED_SOFT, theme.RED, theme.RED,
                            theme.LINE_ERROR),
}


def box_positions(width):
    """Return the x of the PC box centre and the converter box centre."""
    middle = width / 2
    offset = max(BOX_W / 2 + 90, min(230, (width - 80) / 2 - BOX_W / 2))
    return middle - offset, middle + offset


def _box_rect(centre, margin=0):
    """A box as (x1, y1, x2, y2) in picture pixels (already x SS)."""
    return (round((centre - BOX_W / 2 - margin) * SS),
            round((LINE_Y - BOX_H / 2 - margin) * SS),
            round((centre + BOX_W / 2 + margin) * SS),
            round((LINE_Y + BOX_H / 2 + margin) * SS))


def _disc(draw, x, y, radius, fill):
    """A filled circle at (x, y), in diagram pixels."""
    draw.ellipse([(x - radius) * SS, (y - radius) * SS,
                  (x + radius) * SS, (y + radius) * SS], fill=fill)


def _line(draw, x1, y1, x2, y2, width, fill, round_ends=False):
    """A straight line in diagram pixels, optionally with round ends."""
    draw.line([x1 * SS, y1 * SS, x2 * SS, y2 * SS],
              fill=fill, width=max(1, round(width * SS)))
    if round_ends:
        _disc(draw, x1, y1, width / 2, fill)
        _disc(draw, x2, y2, width / 2, fill)


def build_base(width, connection):
    """Draw the still part of the picture: the two boxes.

    Args:
        width: canvas width in pixels.
        connection: the ConnectionState that decides the colours.

    Returns:
        A Pillow image, SS times bigger than the canvas.
    """
    image = Image.new("RGB", (width * SS, DIAGRAM_H * SS), theme.SURFACE)
    draw = ImageDraw.Draw(image)
    fill, outline, _label, _line_colour = LOOKS[connection]

    for centre in box_positions(width):
        if connection in (ConnectionState.CONNECTED, ConnectionState.ERROR):
            # a soft aura: rings that fade out from the box edge
            for i in range(7, 0, -1):
                draw.rounded_rectangle(
                    _box_rect(centre, i), radius=(14 + i) * SS,
                    outline=theme.mix(outline, theme.SURFACE,
                                      0.55 + 0.45 * (i / 8) ** 0.7),
                    width=SS + 1)
        draw.rounded_rectangle(
            _box_rect(centre), radius=14 * SS, fill=fill,
            outline=outline, width=max(1, round(1.4 * SS)))
        # a faint lighter edge along the top gives the box a little depth
        x1, y1, x2, _y2 = _box_rect(centre)
        draw.line([x1 + 14 * SS, y1 + 2 * SS, x2 - 14 * SS, y1 + 2 * SS],
                  fill=theme.mix(fill, "#FFFFFF", 0.07), width=SS)
    return image


def render_light(base, width, connection, lanes, shown, glow, now):
    """Draw the moving light over a copy of the still picture.

    Args:
        base: the image from build_base().
        width: canvas width in pixels.
        connection: the ConnectionState.
        lanes: [(sign, colour, y)] for each direction with bytes moving.
        shown: the Direction being shown (or None).
        glow: 0.0 resting to 1.0 fully lit.
        now: a clock in seconds, so the light moves.

    Returns:
        A Pillow image the size of the canvas.
    """
    image = base.copy()
    draw = ImageDraw.Draw(image)

    left, right = box_positions(width)
    start = left + BOX_W / 2 + LINE_INSET
    end = right - BOX_W / 2 - LINE_INSET
    length = end - start
    surface = theme.SURFACE

    fill, outline, _label, line = LOOKS[connection]
    rest_base = theme.mix(line, surface, 0.6)
    if lanes:
        base_colour = theme.mix(
            rest_base, theme.DIRECTION_COLORS[shown], glow * 0.8)
    else:
        base_colour = rest_base

    # Every light: (x, y, colour, strength, sign, tail, under, distance)
    lights = []
    rest_strength = REST_STRENGTH[connection] * (1 - glow)
    for p in DiagramPanel._positions(now, length, REST_SPEED, REST_SPACING):
        lights.append((start + p, LINE_Y, line, rest_strength, 1,
                       REST_TAIL, base_colour, p))
    if glow > 0.02:
        for sign, colour, y in lanes:
            under = base_colour if y == LINE_Y else surface
            for p in DiagramPanel._positions(
                    now, length, ACTIVE_SPEED, ACTIVE_SPACING):
                x = start + p if sign > 0 else end - p
                lights.append((x, y, colour, glow, sign, ACTIVE_TAIL,
                               under, p))

    def strength_of(light):
        edge = min(1.0, light[7] / FADE_EDGE, (length - light[7]) / FADE_EDGE)
        return light[3] * max(0.0, edge)

    # 1. soft glow around every light
    glows = [(light[0], light[1], light[2], strength_of(light))
             for light in lights]
    if lanes and glow > 0.05:
        for sign, colour, y in lanes:
            tip_x = end - ARROW_LEN / 2 if sign > 0 else start + ARROW_LEN / 2
            glows.append((tip_x, y, colour, glow * 0.8))
    for x, y, colour, s in glows:
        if s < 0.03:
            continue
        for i in range(GLOW_RINGS):
            radius = 16 - i * (11.0 / GLOW_RINGS)
            amount = 0.30 * s * ((i + 1) / GLOW_RINGS) ** 1.6
            _disc(draw, x, y, radius, theme.mix(surface, colour, amount))

    # 2. the line itself, with two faint wider copies for a soft edge
    width_now = LINE_WIDTH + 1.2 * glow     # a little bolder while lit
    for extra, amount in ((5, 0.16), (3, 0.36)):
        _line(draw, start, LINE_Y, end, LINE_Y, width_now + extra,
              theme.mix(surface, base_colour, amount), round_ends=True)
    _line(draw, start, LINE_Y, end, LINE_Y, width_now, base_colour,
          round_ends=True)

    # 3. smooth fading tails, then bright heads
    for light in lights:
        x, y, colour, _strength, sign, tail, under, _p = light
        s = strength_of(light)
        if s < 0.03:
            continue
        for j in range(TAIL_STEPS):
            a = x - sign * tail * j / TAIL_STEPS
            b = x - sign * tail * (j + 1.6) / TAIL_STEPS    # small overlap
            a = min(max(a, start), end)
            b = min(max(b, start), end)
            if abs(a - b) < 0.3:
                continue
            k = s * (1 - (j + 0.5) / TAIL_STEPS) ** 1.5
            # thickest next to the head, thinning to the line: a comet tail
            _line(draw, a, y, b, y, LINE_WIDTH + 1.6 * k,
                  theme.mix(under, colour, k))
    for light in lights:
        x, y, colour, _strength, _sign, _tail, under, _p = light
        s = strength_of(light)
        if s < 0.03:
            continue
        _disc(draw, x, y, 4.2, theme.mix(under, colour, min(1.0, s * 1.2)))
        _disc(draw, x, y, 2.4, theme.mix(
            under, theme.mix(colour, "#FFFFFF", 0.75), min(1.0, s * 1.3)))

    # 4. arrow heads, with softly rounded corners
    if lanes and glow > 0.05:
        half = 7 if len(lanes) == 1 else 5
        for sign, colour, y in lanes:
            tip, back = (end, end - ARROW_LEN) if sign > 0 else (
                start, start + ARROW_LEN)
            points = [(tip * SS, y * SS), (back * SS, (y - half) * SS),
                      (back * SS, (y + half) * SS)]
            arrow = theme.mix(rest_base, colour, glow)
            draw.polygon(points, fill=arrow)
            draw.line(points + [points[0]], fill=arrow, width=SS * 2,
                      joint="curve")

    # 5. keep light off the boxes, then the status dots
    for centre in (left, right):
        rect = _box_rect(centre, RESTORE)
        image.paste(base.crop(rect), rect[:2])
    if connection == ConnectionState.CONNECTED:
        breath = 0.55 + 0.45 * math.sin(now * 2.2)
        dot = theme.mix(fill, theme.GREEN, breath)
        halo = theme.mix(fill, theme.GREEN, 0.28 * breath)
    elif connection == ConnectionState.ERROR:
        dot, halo = theme.RED, theme.mix(fill, theme.RED, 0.28)
    else:
        dot, halo = outline, None
    for centre in (left, right):
        cx = centre + BOX_W / 2 - 14
        cy = LINE_Y - BOX_H / 2 + 14
        if halo is not None:
            _disc(draw, cx, cy, 6.5, halo)
        _disc(draw, cx, cy, 3.6, dot)

    return image.reduce(SS)


class DiagramPanel(ctk.CTkFrame):
    """Two boxes and the line between them."""

    def __init__(self, parent):
        """Build the diagram in its disconnected look and start the light.

        Args:
            parent: the card that will hold the diagram. The caller places
                it with grid().
        """
        super().__init__(parent, fg_color="transparent")
        self.columnconfigure(0, weight=1)

        self._connection = ConnectionState.DISCONNECTED
        self._port_name = None
        self._lit = None            # the Direction with bytes moving, or None
        self._shown_direction = None   # the Direction drawn; kept while it fades
        self._glow = 0.0            # 0 = resting, 1 = fully lit
        self._rest_job = None       # the pending "bytes stopped" timer
        self._animate_job = None    # the pending next animation frame
        self._last_step_time = time.monotonic()
        self._width = 0             # canvas width the picture was built for
        self._base = None           # the still picture (boxes), big size
        self._photo = None          # the picture on screen
        self._label_text = None     # the direction label shown, if any

        self.canvas = tk.Canvas(
            self, height=DIAGRAM_H, bg=theme.SURFACE, highlightthickness=0)
        self.canvas.grid(row=0, column=0, sticky="ew")
        self.canvas.bind("<Configure>", lambda event: self._render())

        self._animate_step()

    def destroy(self):
        """Stop the animation before the widget goes away."""
        for job in (self._rest_job, self._animate_job):
            if job is not None:
                try:
                    self.after_cancel(job)
                except tk.TclError:
                    pass
        self._rest_job = self._animate_job = None
        super().destroy()

    # ----- changes from the core -----

    def refresh(self, core):
        """Take the connection state and port name from the core.

        Args:
            core: the MonitorCore this diagram displays.
        """
        connection = core.connection_state
        port_name = core.port_name
        if connection != self._connection or port_name != self._port_name:
            self._connection = connection
            self._port_name = port_name
            self._render()

    def flash(self, direction):
        """Make the light run in a direction, then let it settle.

        Args:
            direction: the Direction of the bytes that just arrived.
        """
        if self._rest_job is not None:
            self.after_cancel(self._rest_job)
        self._lit = direction
        self._shown_direction = direction
        self._rest_job = self.after(
            int(config.ARROW_FLASH_S * 1000), self._rest)

    def _rest(self):
        """Bytes stopped: the traffic light fades out on its own."""
        self._rest_job = None
        self._lit = None

    # ----- animation -----

    def _animate_step(self):
        """One animation step: ease the glow, then draw the next picture."""
        now = time.monotonic()
        dt = min(0.1, now - self._last_step_time)
        self._last_step_time = now

        target = 1.0 if self._lit is not None else 0.0
        self._glow += (target - self._glow) * (1 - math.exp(-EASE_RATE * dt))
        if target == 0.0 and self._glow < 0.01:
            self._glow = 0.0
            self._shown_direction = None

        self._draw_light(now)
        self._animate_job = self.after(FRAME_MS, self._animate_step)

    # ----- drawing: the still parts (only when something changed) -----

    def _caption(self):
        """The sentence under the boxes for the current connection state."""
        if self._connection == ConnectionState.CONNECTED:
            if self._port_name:
                return f"Connected on {self._port_name}"
            return "Connected"
        if self._connection == ConnectionState.DETECTED:
            return "Converter detected"
        if self._connection == ConnectionState.ERROR:
            return "Connection error"
        return "Plug the converter into USB"

    def _render(self):
        """Rebuild the boxes and the words, then draw the light on top."""
        canvas = self.canvas
        canvas.delete("all")
        self._label_text = None
        width = canvas.winfo_width()
        if width < 100:
            self._base = None
            return

        self._width = width
        self._base = build_base(width, self._connection)
        self._photo = ImageTk.PhotoImage(
            Image.new("RGB", (width, DIAGRAM_H), theme.SURFACE),
            master=canvas)
        canvas.create_image(0, 0, anchor="nw", image=self._photo)

        _fill, _outline, label, _line = LOOKS[self._connection]
        left, right = box_positions(width)
        for centre, name in ((left, "PC"), (right, "Converter")):
            canvas.create_text(
                centre, LINE_Y + 4, text=name, fill=label,
                font=theme.ui_font(theme.SIZE_LARGE, bold=True))

        canvas.create_text(
            width / 2, LINE_Y + BOX_H / 2 + 30, text=self._caption(),
            fill=label if self._connection != ConnectionState.DISCONNECTED
            else theme.TEXT_MUTED,
            font=theme.ui_font(14))

        self._draw_light(time.monotonic())

    # ----- drawing: the moving light (every frame) -----

    def _lanes(self):
        """The lanes with bytes moving: (sign, colour, y) for each.

        sign is +1 for left to right (to the converter), -1 for right to
        left (to the PC).
        """
        to_pc = theme.DIRECTION_COLORS[Direction.TO_PC]
        to_converter = theme.DIRECTION_COLORS[Direction.TO_CONVERTER]
        if self._shown_direction == Direction.TO_PC:
            return [(-1, to_pc, LINE_Y)]
        if self._shown_direction == Direction.TO_CONVERTER:
            return [(1, to_converter, LINE_Y)]
        if self._shown_direction == Direction.BOTH:
            return [(1, to_converter, LINE_Y - LANE),
                    (-1, to_pc, LINE_Y + LANE)]
        return []

    @staticmethod
    def _positions(now, length, speed, spacing):
        """Distances from the start of the line where lights are now."""
        position = (now * speed) % spacing
        found = []
        while position <= length:
            found.append(position)
            position += spacing
        return found

    def _draw_light(self, now):
        """Draw this frame's picture and the direction label."""
        if self._base is None:
            return

        frame = render_light(
            self._base, self._width, self._connection, self._lanes(),
            self._shown_direction, self._glow, now)
        self._photo.paste(frame)

        # the small direction label above the line is normal canvas text
        if self._shown_direction is not None and self._glow > 0.05:
            colour = theme.mix(
                theme.SURFACE, theme.DIRECTION_COLORS[self._shown_direction],
                self._glow)
            self.canvas.delete("label")
            self.canvas.create_text(
                self._width / 2, LINE_Y - 24,
                text=self._shown_direction.value, fill=colour,
                font=theme.ui_font(theme.SIZE_SMALL, bold=True), tags="label")
            self._label_text = self._shown_direction
        elif self._label_text is not None:
            self.canvas.delete("label")
            self._label_text = None
