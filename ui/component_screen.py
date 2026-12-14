"""
ui/component_screen.py - One component's event screen

Purpose:
    Opens when a component is focused (a connection message) or clicked on
    the Overview. The left panel holds the component's link, status,
    controls and feedback (steps 3.4 and 3.5); the right panel analyses the series (3.7). Under both runs the message
    strip (3.6, in ui/message_strip.py): the conversation with the component,
    in bits and in words, which takes the spare height.

What this file holds:
    - ComponentScreen, a frame with:
        show_component(component)  which component the screen is about; the
                                   controls and readings are rebuilt from
                                   that component's profile (components.py)
        refresh(states)            redraws from bench.states. Cheap to call
                                   every 50 ms: nothing is redrawn unless
                                   the state changed.
      and a header with a Back button and the component's name.
    - The left panel, ONE card, top to bottom in four sections:
        LINK       the little PC and the component's icon (the upper arrow,
                   to micro, is green when the PC may send; the lower
                   arrow, to PC, when it may receive; the component's box
                   is green once connected), the two link bits and the
                   link code in words
        STATUS     Last connected (kept when the link is lost), Tests
                   performed (total, passed, no reply) and Previous test
        CONTROLS   one row per control in the component's profile (for the
                   ESC/Motor: Throttle), each with a number box, a slider
                   and a Send button. A component with no controls says
                   "No user controls defined yet". Under them: the hex and
                   the bits of the message exactly as Commands.preview()
                   returns them, and the reason a value cannot be sent.
                   Send is enabled only when the value is valid AND the link
                   allows the PC to send (Commands.link_refusal). A refusal
                   from the backend is written under the bits too.
        FEEDBACK   one live reading per feedback kind in the profile (for
                   the ESC/Motor: RPM) and the test line: waiting for
                   feedback, passed or no reply
    - The right panel, AnalysisPanel, ANALYSIS: a check box for each series
      the component has data for (for the ESC/Motor: Throttle sent, RPM
      received), a plot of the ticked ones against time, and under it the
      latest, minimum, maximum, average, count and rate of each, read from
      bench.series. Each series is drawn on its own scale (the first on the
      left axis, the second on the right) so a command and its response can
      share one plot. With no data it shows one quiet sentence instead. The
      plot is redrawn at most every PLOT_DELAY_MS, however fast data arrives.
    - Pure helpers, tested without a window (tests/test_component_screen.py
      and tests/test_analysis_panel.py):
        parse_value(text)                   the number typed, or the text
        result_line(pending, previous)      the test line and its kind
        plot_coords(...)                    a series as canvas coordinates
        stats_text(stats)                   the two statistics lines

What this file does NOT do:
    It listens to no events and keeps no component state: app_window calls
    refresh(). It builds no bytes and decides no rules: every preview and
    send goes through runtime.commands and runtime.send, and every limit
    comes from components.py. Back is handed to on_back.
"""

import math
import re
import tkinter
from types import SimpleNamespace

import customtkinter as ctk

import components
from component_log import format_time
from models import Component, LinkCode, TestOutcome
from ui import theme
from ui.component_card import last_connected_text, previous_test_text, tests_text
from ui.message_strip import MessageStrip

PANEL_WIDTH = 340
PC_WIDTH = PANEL_WIDTH - 2 * theme.CARD_PAD     # width of the little PC drawing
PC_HEIGHT = 96
BOX_W, BOX_H = 90, 64
MARGIN = 2                  # keeps the box outlines inside the canvas
BOX_TOP = 24
PANEL_MIN_HEIGHT = 540      # the left panel needs this much; the strip gets the rest
PLOT_DELAY_MS = 200         # the plot is redrawn at most this often
PLOT_MARGIN = (46, 8, 46, 22)   # left, top, right, bottom around the plot box
MARKER_LIMIT = 80           # a series with this many points or fewer also gets dots
NO_VALUE = "\u2014"         # shown for a reading that has not arrived yet

# Kinds of test line.
TEST_NONE, TEST_PENDING, TEST_PASSED, TEST_NO_REPLY = "none", "pending", "passed", "no_reply"


def _box(canvas, x1, y1, x2, y2, fill, outline, text=None):
    """Draw a rounded box, with a centred label when text is given."""
    r = 12
    canvas.create_polygon(
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
        x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
        smooth=True, fill=fill, outline=outline, width=2)
    if text is not None:
        canvas.create_text((x1 + x2) / 2, (y1 + y2) / 2, text=text,
                           fill=theme.TEXT,
                           font=theme.ui_font(theme.SIZE_BODY - 2, bold=True))


def _icon(canvas, component, cx, cy, colour, background):
    """Draw the icon of a component, about 32 px high, centred on (cx, cy)."""
    if component == Component.STROBES:          # a flash
        canvas.create_polygon(
            cx + 4, cy - 16, cx - 9, cy + 3, cx - 1, cy + 3, cx - 5, cy + 16,
            cx + 9, cy - 4, cx + 1, cy - 4, fill=colour, outline=colour)
    elif component == Component.GPS:            # a location pin
        canvas.create_polygon(cx - 9, cy - 2, cx + 9, cy - 2, cx, cy + 16,
                              fill=colour, outline=colour)
        canvas.create_oval(cx - 11, cy - 16, cx + 11, cy + 6,
                           fill=colour, outline=colour)
        canvas.create_oval(cx - 4, cy - 9, cx + 4, cy - 1,
                           fill=background, outline=background)
    elif component == Component.ESC_MOTOR:      # a cog
        for step in range(8):
            angle = step * math.pi / 4
            canvas.create_line(
                cx + 9 * math.cos(angle), cy + 9 * math.sin(angle),
                cx + 15 * math.cos(angle), cy + 15 * math.sin(angle),
                fill=colour, width=5)
        canvas.create_oval(cx - 11, cy - 11, cx + 11, cy + 11,
                           outline=colour, width=4)
        canvas.create_oval(cx - 3, cy - 3, cx + 3, cy + 3,
                           fill=colour, outline=colour)
    else:                                       # Lidar: a sensor sending beams
        y = cy + 9
        canvas.create_oval(cx - 4, y - 4, cx + 4, y + 4,
                           fill=colour, outline=colour)
        for radius in (11, 18):
            canvas.create_arc(cx - radius, y - radius, cx + radius, y + radius,
                              start=35, extent=110, style="arc",
                              outline=colour, width=3)


def parse_value(text):
    """Return what the user typed as a whole number, or the text unchanged.

    Handing the text on (instead of guessing) lets Commands.preview() say
    why it cannot be sent: "must be a whole number".

    Args:
        text: the content of a number box.

    Returns:
        An int for text such as "40" or " -5 ", otherwise the stripped text.
    """
    cleaned = text.strip()
    if re.fullmatch(r"-?[0-9]+", cleaned):
        return int(cleaned)
    return cleaned


def result_line(pending, previous):
    """Return the test line for a component and what kind of line it is.

    Args:
        pending: how many tests are still waiting for feedback.
        previous: the component's previous finished TestRecord, or None.

    Returns:
        (text, kind) with kind TEST_PENDING, TEST_PASSED, TEST_NO_REPLY or
        TEST_NONE.
    """
    if pending:
        text = ("Waiting for feedback..." if pending == 1
                else f"Waiting for feedback ({pending} tests pending)...")
        return text, TEST_PENDING
    if previous is None:
        return "No test yet", TEST_NONE
    kind = TEST_PASSED if previous.outcome == TestOutcome.PASSED else TEST_NO_REPLY
    return previous_test_text(previous), kind


def number_text(value):
    """A statistic for display: whole numbers without a decimal point."""
    if value is None:
        return NO_VALUE
    return str(int(value)) if value == int(value) else f"{value:.1f}"


def stats_text(stats):
    """The two statistics lines of a SeriesStats."""
    rate = NO_VALUE if stats.rate is None else f"{stats.rate:.1f}/s"
    return (f"latest {number_text(stats.latest)}   min {number_text(stats.minimum)}"
            f"   max {number_text(stats.maximum)}\n"
            f"avg {number_text(stats.average)}   count {stats.count}   rate {rate}")


def plot_coords(points, t0, t1, low, high, box):
    """Turn a series into canvas coordinates.

    Args:
        points: [(time, value)], oldest first.
        t0, t1: the time range of the x axis.
        low, high: the value range of the y axis.
        box: (left, top, right, bottom) pixels of the plot area.

    Returns:
        A flat list [x1, y1, x2, y2, ...]. A series with more points than
        the box has pixel columns is cut down to the first, lowest, highest
        and last point of each column, so a spike is not lost. A zero time
        or value range puts the points in the middle of the box.
    """
    left, top, right, bottom = box
    x_scale = (right - left) / (t1 - t0) if t1 > t0 else 0.0
    y_scale = (bottom - top) / (high - low) if high > low else 0.0
    x_zero = left if x_scale else (left + right) / 2
    y_zero = bottom if y_scale else (top + bottom) / 2
    coords, column, bucket = [], None, []

    def flush():
        if bucket:
            ys = [y for _x, y in bucket]
            keep = {0, len(bucket) - 1, ys.index(min(ys)), ys.index(max(ys))}
            for index in sorted(keep):
                coords.extend(bucket[index])
        bucket.clear()

    cut = len(points) > 2 * (right - left)
    for time, value in points:
        x = x_zero + (time - t0) * x_scale
        y = y_zero - (value - low) * y_scale
        if cut:
            if int(x) != column:
                flush()
                column = int(x)
            bucket.append((x, y))
        else:
            coords.extend((x, y))
    flush()
    return coords


def draw_little_pc(canvas, component, link):
    """Redraw the little PC for a component with a given LinkCode."""
    canvas.delete("all")
    connected = link != LinkCode.NONE
    left, right = MARGIN + BOX_W, PC_WIDTH - MARGIN - BOX_W
    _box(canvas, MARGIN, BOX_TOP, left, BOX_TOP + BOX_H,
         theme.BOX_FILL, theme.BOX_OUTLINE, "PC")
    fill = theme.GREEN_SOFT if connected else theme.BOX_FILL
    _box(canvas, right, BOX_TOP, PC_WIDTH - MARGIN, BOX_TOP + BOX_H, fill,
         theme.GREEN if connected else theme.BOX_OUTLINE)
    middle = (right + PC_WIDTH - MARGIN) / 2
    _icon(canvas, component, middle, BOX_TOP + 24,
          theme.GREEN if connected else theme.GREY, fill)
    canvas.create_text(middle, BOX_TOP + 52, text=component.value,
                       fill=theme.TEXT, font=theme.ui_font(9, bold=True))
    for y, label_y, text, active, start, end in (
            (BOX_TOP + 22, BOX_TOP + 10, "To micro", link.pc_sends,
             left + 8, right - 8),
            (BOX_TOP + 46, BOX_TOP + 58, "To PC", link.pc_receives,
             right - 8, left + 8)):
        colour = theme.GREEN if active else theme.LINE_REST
        canvas.create_line(start, y, end, y, fill=colour, width=3,
                           arrow=tkinter.LAST, arrowshape=(10, 12, 5))
        canvas.create_text(PC_WIDTH / 2, label_y, text=text, fill=colour,
                           font=theme.ui_font(theme.SIZE_SMALL - 1))


class ControlRow(ctk.CTkFrame):
    """One control of a component: label, number box, unit, slider, Send.

    Built from a components.ControlSpec, so no screen code is written per
    control. It holds no rules: the number box accepts anything typed, and
    the screen asks Commands.preview() whether it can be sent.
    """

    def __init__(self, parent, spec, on_change, on_send):
        """Build the row.

        Args:
            parent: the frame that holds the row.
            spec: the components.ControlSpec this row shows.
            on_change: function taking this row, called when the value changes.
            on_send: function taking this row, called when Send is pressed.
        """
        super().__init__(parent, fg_color="transparent")
        self.spec = spec
        self._on_change = on_change
        self._syncing = False       # stops the box and the slider calling each other
        self.columnconfigure(0, weight=1)

        title = ctk.CTkFrame(self, fg_color="transparent")
        title.grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(
            title, text=spec.label, text_color=theme.TEXT, anchor="w",
            font=theme.ui_font(theme.SIZE_BODY + 1, bold=True)
        ).pack(side="left")
        ctk.CTkLabel(
            title, text=f"{spec.minimum} to {spec.maximum} {spec.unit}".rstrip(),
            text_color=theme.TEXT_FAINT, font=theme.ui_font(theme.SIZE_SMALL)
        ).pack(side="left", padx=(8, 0))

        self.var = tkinter.StringVar(value=str(spec.default))
        self.entry = ctk.CTkEntry(
            self, width=64, height=30, justify="right",
            textvariable=self.var, font=theme.mono_font(),
            text_color=theme.TEXT, fg_color=theme.BG, border_color=theme.BORDER)
        self.entry.grid(row=0, column=1, padx=(8, 4))
        ctk.CTkLabel(
            self, text=spec.unit, width=24, anchor="w",
            text_color=theme.TEXT_MUTED, font=theme.ui_font()
        ).grid(row=0, column=2)

        steps = max(1, (spec.maximum - spec.minimum) // max(1, spec.step))
        self.slider = ctk.CTkSlider(
            self, from_=spec.minimum, to=spec.minimum + steps * max(1, spec.step),
            number_of_steps=steps, command=self._slider_moved,
            button_color=theme.ACCENT, button_hover_color=theme.BTN_SAVE[1],
            progress_color=theme.ACCENT, fg_color=theme.BORDER)
        self.slider.set(spec.default)
        self.slider.grid(row=1, column=0, columnspan=2, sticky="ew",
                         pady=(6, 0), padx=(0, 8))

        self.send_button = ctk.CTkButton(
            self, text="Send", width=84, height=theme.BUTTON_HEIGHT - 4,
            corner_radius=theme.BUTTON_RADIUS, border_width=0,
            font=theme.ui_font(bold=True), text_color=theme.BUTTON_TEXT,
            text_color_disabled=theme.BUTTON_TEXT,
            command=lambda: on_send(self))
        self.send_button.grid(row=1, column=2, columnspan=2, pady=(6, 0))
        self._enabled = None
        self.set_send_enabled(False)
        self.var.trace_add("write", self._box_changed)

    # ----- value -----

    def value(self):
        """The value as typed: an int, or the text when it is not a number."""
        return parse_value(self.var.get())

    def _slider_moved(self, position):
        if self._syncing:
            return
        self._syncing = True
        self.var.set(str(int(round(position))))
        self._syncing = False
        self._on_change(self)

    def _box_changed(self, *_):
        if not self._syncing:
            self._syncing = True
            typed = self.value()
            if isinstance(typed, int):      # only a number the slider can show
                low, high = self.spec.minimum, self.spec.maximum
                self.slider.set(min(max(typed, low), high))
            self._syncing = False
        self._on_change(self)

    # ----- Send button -----

    def set_send_enabled(self, enabled):
        """Enable or disable Send (only touches the widget when it changes)."""
        if enabled == self._enabled:
            return
        self._enabled = enabled
        colours = theme.BTN_SAVE if enabled else (theme.LINE_REST, theme.LINE_REST)
        self.send_button.configure(
            state="normal" if enabled else "disabled",
            fg_color=colours[0], hover_color=colours[1])


class AnalysisPanel(ctk.CTkFrame):
    """The right card: choose series, see them plotted, read their statistics."""

    def __init__(self, parent, store):
        """Build an empty panel.

        Args:
            parent: the frame that will hold the card (the caller grids it).
            store: the bench's SeriesStore (bench.series). It is only read.
        """
        super().__init__(
            parent, fg_color=theme.SURFACE, border_width=1,
            border_color=theme.BORDER, corner_radius=theme.CARD_RADIUS)
        self._store = store             # (names like _canvas and _draw belong to CTkFrame)
        self.component = None
        self._rows = {}         # SeriesKey -> SimpleNamespace(var, box, stats, colour)
        self._later = None      # the pending redraw (an after id)
        pad = theme.CARD_PAD
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)
        ctk.CTkLabel(
            self, text="ANALYSIS", anchor="w", text_color=theme.TEXT_FAINT,
            font=theme.ui_font(theme.SIZE_SMALL, bold=True)
        ).grid(row=0, column=0, sticky="w", padx=pad, pady=(pad, 4))
        self._choices = ctk.CTkFrame(self, fg_color="transparent")
        self._choices.grid(row=1, column=0, sticky="ew", padx=pad)
        self._plot_canvas = tkinter.Canvas(self, bg=theme.SURFACE, highlightthickness=0,
                                      height=170)
        self._plot_canvas.grid(row=2, column=0, sticky="nsew", padx=pad, pady=(6, 0))
        self._plot_canvas.bind("<Configure>", lambda _e: self._redraw_soon())
        self._stats = ctk.CTkFrame(self, fg_color="transparent")
        self._stats.grid(row=3, column=0, sticky="ew", padx=pad, pady=(6, pad))
        self._stats.columnconfigure(0, weight=1)
        self._empty = ctk.CTkLabel(
            self, text="No data yet for this component.\nValues appear here as "
                       "they are sent or received.",
            justify="center", text_color=theme.TEXT_MUTED, font=theme.ui_font())
        self._empty.place(relx=0.5, rely=0.5, anchor="center")

    # ----- following the component -----

    def show_component(self, component):
        """Start again for another component (nothing ticked, nothing drawn)."""
        self.component = component
        for row in self._rows.values():
            row.box.destroy()
            row.stats.destroy()
        self._rows = {}
        self._redraw()

    def refresh(self):
        """The component's data may have changed: redraw soon, not at once."""
        if self._later is None:
            self._later = self.after(PLOT_DELAY_MS, self._redraw)

    def destroy(self):
        if self._later is not None:
            self.after_cancel(self._later)
            self._later = None
        super().destroy()

    def _redraw_soon(self):
        """The window or a check box changed: redraw at the next idle moment."""
        if self._later is None:
            self._later = self.after_idle(self._redraw)

    # ----- drawing -----

    def _sync_rows(self, available):
        """Add a check box and a statistics label for each new series."""
        for key in available:
            if key in self._rows:
                continue
            colour = theme.PLOT_COLORS[len(self._rows) % len(theme.PLOT_COLORS)]
            var = tkinter.BooleanVar(value=True)
            box = ctk.CTkCheckBox(
                self._choices, text=key.label, variable=var, command=self._redraw_soon,
                fg_color=colour, hover_color=colour, border_color=colour,
                text_color=theme.TEXT, font=theme.ui_font(), checkbox_width=18,
                checkbox_height=18)
            stats = ctk.CTkLabel(
                self._stats, anchor="w", justify="left", text_color=colour,
                font=theme.mono_font(theme.SIZE_LOG))
            self._rows[key] = SimpleNamespace(var=var, box=box, stats=stats,
                                              colour=colour)
        for number, key in enumerate(available):
            self._rows[key].box.grid(row=number, column=0, sticky="w", pady=1)

    def _redraw(self):
        """Redraw the choices, the plot and the statistics."""
        self._later = None
        if self.component is None:
            return
        available = self._store.available_series(self.component)
        self._sync_rows(available)
        if not available:
            for widget in (self._choices, self._plot_canvas, self._stats):
                widget.grid_remove()
            self._empty.place(relx=0.5, rely=0.5, anchor="center")
            return
        self._empty.place_forget()
        self._choices.grid()
        self._plot_canvas.grid()
        self._stats.grid()

        chosen = [key for key in available if self._rows[key].var.get()]
        shown = []
        for number, key in enumerate(available):
            row = self._rows[key]
            if key in chosen:
                points = self._store.series(self.component, key.kind, key.source)
                stats = self._store.stats(self.component, key.kind, key.source)
                row.stats.configure(text=f"{key.label}\n{stats_text(stats)}")
                row.stats.grid(row=number, column=0, sticky="w", pady=(0, 4))
                shown.append((row, points, stats))
            else:
                row.stats.grid_remove()
        self._draw_series(shown)

    def _draw_series(self, shown):
        """Draw the chosen series, each on its own scale."""
        canvas = self._plot_canvas
        canvas.delete("all")
        width, height = canvas.winfo_width(), canvas.winfo_height()
        left, top, right, bottom = PLOT_MARGIN
        if width < left + right + 40 or height < top + bottom + 40:
            return                          # not laid out yet: <Configure> redraws
        box = (left, top, width - right, height - bottom)
        canvas.create_rectangle(*box, outline=theme.BORDER, fill=theme.BG)
        if not shown:
            canvas.create_text(width / 2, height / 2, text="Tick a series to plot it.",
                               fill=theme.TEXT_MUTED, font=theme.ui_font())
            return
        mid = (box[1] + box[3]) / 2
        canvas.create_line(box[0], mid, box[2], mid, fill=theme.BORDER, dash=(2, 4))
        t0 = min(points[0][0] for _row, points, _s in shown)
        t1 = max(points[-1][0] for _row, points, _s in shown)
        for number, (row, points, stats) in enumerate(shown):
            coords = plot_coords(points, t0, t1, stats.minimum, stats.maximum, box)
            if len(coords) >= 4:
                canvas.create_line(coords, fill=row.colour, width=2, joinstyle="round")
            if len(points) <= MARKER_LIMIT:
                for x, y in zip(coords[::2], coords[1::2]):
                    canvas.create_oval(x - 3, y - 3, x + 3, y + 3,
                                       fill=row.colour, outline=row.colour)
            if number < 2:                  # the first series on the left axis, the second on the right
                x, anchor = (box[0] - 4, "e") if number == 0 else (box[2] + 4, "w")
                for y, value in ((box[1], stats.maximum), (box[3], stats.minimum)):
                    canvas.create_text(x, y, text=number_text(value), anchor=anchor,
                                       fill=row.colour, font=theme.mono_font(theme.SIZE_LOG))
        canvas.create_text(box[0], box[3] + 4, text="0 s", anchor="nw",
                           fill=theme.TEXT_MUTED, font=theme.ui_font(theme.SIZE_SMALL))
        canvas.create_text(box[2], box[3] + 4, text=f"{t1 - t0:.1f} s", anchor="ne",
                           fill=theme.TEXT_MUTED, font=theme.ui_font(theme.SIZE_SMALL))


class ComponentScreen(ctk.CTkFrame):
    """The event screen of one component."""

    def __init__(self, parent, on_back, runtime):
        """Build the screen.

        Args:
            parent: the frame that holds the screen.
            on_back: function called (no arguments) when Back is pressed.
            runtime: the BenchRuntime. The screen previews and sends through
                runtime.commands and runtime.send, and reads the link and
                the tests from runtime.bench. It never opens a port.
        """
        super().__init__(parent, fg_color="transparent")
        self._runtime = runtime
        self.component = None
        self._shown = None          # left panel as drawn, so unchanged state is not redrawn
        self._shown_middle = None   # feedback, strip and analysis as drawn
        self._rows = []             # the ControlRow of each control
        self._active_row = None     # the row whose bits are shown
        self._readings = {}         # {InfoKind: (value label, time label)}
        self._send_error = ""       # the last refusal from the backend
        self.columnconfigure(1, weight=1)
        self.rowconfigure(1, minsize=PANEL_MIN_HEIGHT)      # panels keep their height
        self.rowconfigure(2, weight=1)                      # the strip takes the rest

        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, columnspan=2, sticky="ew",
                    padx=theme.PAD, pady=(theme.PAD, theme.GAP))
        self.back_button = ctk.CTkButton(
            header, text="\u2190 Back", width=100, height=theme.BUTTON_HEIGHT,
            corner_radius=theme.BUTTON_RADIUS, border_width=0,
            fg_color=theme.BTN_SAVE[0], hover_color=theme.BTN_SAVE[1],
            text_color=theme.BUTTON_TEXT, font=theme.ui_font(bold=True),
            command=on_back)
        self.back_button.pack(side="left")
        self._title = ctk.CTkLabel(
            header, text_color=theme.TEXT,
            font=theme.ui_font(theme.SIZE_LARGE + 6, bold=True))
        self._title.pack(side="left", padx=16)

        self._build_left_panel()

        self._strip = MessageStrip(self)
        self._strip.grid(row=2, column=0, columnspan=2, sticky="nsew",
                         padx=theme.PAD, pady=(0, theme.PAD))

        self._analysis = AnalysisPanel(self, runtime.bench.series)
        self._analysis.grid(row=1, column=1, sticky="nsew",
                            padx=(theme.GAP // 2, theme.PAD), pady=(0, theme.PAD))

    # ----- layout -----

    def _card(self, column, padx):
        card = ctk.CTkFrame(
            self, fg_color=theme.SURFACE, border_width=1,
            border_color=theme.BORDER, corner_radius=theme.CARD_RADIUS)
        card.grid(row=1, column=column, sticky="nsew", padx=padx,
                  pady=(0, theme.PAD))
        return card

    def _section(self, panel, title):
        """Start a section of the left panel: a thin line and a small heading."""
        pad = theme.CARD_PAD
        ctk.CTkFrame(panel, height=1, fg_color=theme.BORDER).pack(
            fill="x", padx=pad, pady=(6, 0))
        ctk.CTkLabel(
            panel, text=title, anchor="w", height=18, text_color=theme.TEXT_FAINT,
            font=theme.ui_font(theme.SIZE_SMALL, bold=True)
        ).pack(fill="x", padx=pad, pady=(2, 0))

    def _build_left_panel(self):
        """One card, top to bottom: link, status, controls, feedback."""
        panel = self._card(0, (theme.PAD, theme.GAP // 2))
        panel.configure(width=PANEL_WIDTH)
        panel.pack_propagate(False)
        pad = theme.CARD_PAD

        # --- link: the little PC, the link bits and the link in words ---
        self._canvas = tkinter.Canvas(
            panel, width=PC_WIDTH, height=PC_HEIGHT, bg=theme.SURFACE,
            highlightthickness=0)
        self._canvas.pack(padx=pad, pady=(10, 2))

        top = ctk.CTkFrame(panel, fg_color="transparent")
        top.pack(fill="x", padx=pad)
        self._pill = ctk.CTkLabel(
            top, corner_radius=12, height=26, width=84,
            font=theme.ui_font(bold=True))
        self._pill.pack(side="left")
        self._words = ctk.CTkLabel(
            top, text_color=theme.TEXT_MUTED, font=theme.ui_font(),
            anchor="w", justify="left", wraplength=PC_WIDTH - 96)
        self._words.pack(side="left", padx=8)

        # --- status: when it connected and how the tests went ---
        self._section(panel, "STATUS")
        self._values = {}
        for name in ("Last connected", "Tests performed", "Previous test"):
            line = ctk.CTkFrame(panel, fg_color="transparent")
            line.pack(fill="x", padx=pad, pady=(0, 1))
            ctk.CTkLabel(
                line, text=name, width=108, anchor="w", text_color=theme.TEXT_MUTED,
                font=theme.ui_font(theme.SIZE_SMALL + 1)
            ).pack(side="left", anchor="n")
            value = ctk.CTkLabel(
                line, anchor="w", justify="left", wraplength=PC_WIDTH - 116,
                text_color=theme.TEXT, font=theme.ui_font(theme.SIZE_SMALL + 1))
            value.pack(side="left", fill="x", expand=True)
            self._values[name] = value

        # --- controls: what the user sends, and the bits that will go out ---
        self._section(panel, "CONTROLS")
        self._controls_frame = ctk.CTkFrame(panel, fg_color="transparent")
        self._controls_frame.pack(fill="x", padx=pad)
        self._controls_frame.columnconfigure(0, weight=1)
        self._bits = ctk.CTkLabel(
            panel, anchor="w", justify="left", text_color=theme.TEXT,
            font=theme.mono_font(theme.SIZE_SMALL), wraplength=PC_WIDTH)
        self._bits.pack(fill="x", padx=pad)
        self._note = ctk.CTkLabel(
            panel, anchor="w", justify="left", text_color=theme.RED,
            font=theme.ui_font(theme.SIZE_SMALL + 1), wraplength=PC_WIDTH)
        self._note_pad = pad        # the note is shown only when it has text

        # --- feedback: what the micro sends back, and the test it answers ---
        self._section(panel, "FEEDBACK")
        self._feedback_frame = ctk.CTkFrame(panel, fg_color="transparent")
        self._feedback_frame.pack(fill="x", padx=pad)
        self._test_label = ctk.CTkLabel(
            panel, anchor="w", justify="left", font=theme.ui_font(bold=True),
            wraplength=PC_WIDTH)
        self._test_label.pack(fill="x", padx=pad, pady=(2, 10))

    # ----- controls and feedback: built from the profile -----

    def _rebuild_for_component(self):
        """Build the controls and the readings of the current component."""
        for frame in (self._controls_frame, self._feedback_frame):
            for child in frame.winfo_children():
                child.destroy()
        self._rows, self._readings = [], {}
        self._active_row, self._send_error = None, ""

        specs = components.controls(self.component)
        if not specs:
            ctk.CTkLabel(
                self._controls_frame, text="No user controls defined yet",
                anchor="w", text_color=theme.TEXT_MUTED, font=theme.ui_font()
            ).grid(row=0, column=0, sticky="w", pady=4)
        for index, spec in enumerate(specs):
            row = ControlRow(self._controls_frame, spec,
                             self._value_changed, self._send)
            row.grid(row=index, column=0, sticky="ew", pady=(0, 6))
            self._rows.append(row)
        self._active_row = self._rows[0] if self._rows else None

        readings = components.feedback(self.component)
        if not readings:
            ctk.CTkLabel(
                self._feedback_frame, text="No readings defined yet",
                anchor="w", text_color=theme.TEXT_MUTED, font=theme.ui_font()
            ).grid(row=0, column=0, sticky="w", pady=4)
        for index, spec in enumerate(readings):
            ctk.CTkLabel(
                self._feedback_frame, text=spec.label, anchor="w",
                text_color=theme.TEXT_MUTED, font=theme.ui_font()
            ).grid(row=index, column=0, sticky="w")
            value = ctk.CTkLabel(
                self._feedback_frame, anchor="e", text_color=theme.TEXT,
                font=theme.mono_font(theme.SIZE_LARGE, bold=True))
            value.grid(row=index, column=1, sticky="e", padx=(16, 0))
            when = ctk.CTkLabel(
                self._feedback_frame, anchor="w", text_color=theme.TEXT_FAINT,
                font=theme.ui_font(theme.SIZE_SMALL))
            when.grid(row=index, column=2, sticky="w", padx=(12, 0))
            self._readings[spec.kind] = (value, when, spec)

        self._strip.clear()
        self._update_preview()

    # ----- controls: the user acts -----

    def _value_changed(self, row):
        """The user changed a value: show its bits and forget an old refusal."""
        self._active_row = row
        self._send_error = ""
        self._update_preview()

    def _send(self, row):
        """Send was pressed: the backend checks every rule and may refuse."""
        self._active_row = row
        ok, reason = self._runtime.send(self.component, row.spec.kind, row.value())
        self._send_error = "" if ok else reason
        self._update_preview()

    def _update_preview(self):
        """Show the bits for the active value, the reason it cannot be sent,
        and enable Send only for a row whose value and link both allow it."""
        commands = self._runtime.commands
        link_problem = commands.link_refusal(self.component)
        active_note = ""
        for row in self._rows:
            built = commands.preview(self.component, row.spec.kind, row.value())
            row.set_send_enabled(built.ok and not link_problem)
            if row is self._active_row:
                if built.ok:
                    self._bits.configure(text=f"{built.hex_text}\n{built.bits}")
                else:
                    self._bits.configure(text="")
                    active_note = built.reason
        if not self._rows:
            self._bits.configure(text="")
        # The first problem wins: a bad value, then the link, then the backend.
        note = active_note or (link_problem if self._rows else "") or self._send_error
        self._note.configure(text=note)
        if note:
            self._note.pack(fill="x", padx=self._note_pad, after=self._bits)
        else:
            self._note.pack_forget()

    # ----- following the bench -----

    def show_component(self, component):
        """Make the screen about this component (Component enum member)."""
        if component == self.component:
            return
        self.component = component
        self._shown = None
        self._shown_middle = None
        self._title.configure(text=component.value)
        self._rebuild_for_component()
        self._analysis.show_component(component)

    def refresh(self, states):
        """Redraw the left panel from bench.states, if the state changed."""
        if self.component is None:
            return
        state = states[self.component]
        self._refresh_middle(state)
        shown = (self.component, state.link_code, state.last_connected,
                 state.tests_total, state.tests_passed, state.tests_no_reply,
                 state.previous_test)
        if shown == self._shown:
            return
        previous_link = self._shown[1] if self._shown else None
        self._shown = shown

        link = state.link_code
        if link != previous_link:
            draw_little_pc(self._canvas, self.component, link)
        background, text = theme.LINK_COLORS[link]
        self._pill.configure(text=f"link {link.bits}", fg_color=background,
                             text_color=text)
        self._words.configure(text=link.words)
        self._values["Last connected"].configure(
            text=last_connected_text(state.last_connected))
        self._values["Tests performed"].configure(text=tests_text(state))
        self._values["Previous test"].configure(
            text=previous_test_text(state.previous_test))

    def _refresh_middle(self, state):
        """Redraw the middle panel from one ComponentState, if it changed."""
        bench = self._runtime.bench
        pending = len(bench.pending_tests(self.component))
        history = state.history
        last = history[-1] if history else None
        shown = (self.component, bench.link_connected, state.link_code,
                 tuple(state.latest_time.items()), pending, state.previous_test,
                 id(last), len(history))
        if shown == self._shown_middle:
            return
        link_changed = (self._shown_middle is None
                        or self._shown_middle[1:3] != shown[1:3])
        self._shown_middle = shown

        if link_changed:
            self._update_preview()      # Send follows the link
        for kind, (value, when, spec) in self._readings.items():
            if kind in state.latest:
                value.configure(text=f"{state.latest[kind]} {spec.unit}".rstrip())
                when.configure(text=format_time(state.latest_time[kind])[11:])
            else:
                value.configure(text=NO_VALUE)
                when.configure(text="")

        text, kind = result_line(pending, state.previous_test)
        colour = {TEST_PENDING: theme.ACCENT, TEST_PASSED: theme.GREEN,
                  TEST_NO_REPLY: theme.AMBER}.get(kind, theme.TEXT_MUTED)
        self._test_label.configure(text=text, text_color=colour)
        self._strip.refresh(history)
        self._analysis.refresh()