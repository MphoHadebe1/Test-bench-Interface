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

import re
import tkinter
from types import SimpleNamespace

import customtkinter as ctk
import matplotlib
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure

import components
from component_log import format_time
from models import Direction, LinkCode, MessageKind, TestOutcome
from ui import render, theme
from ui.component_card import last_connected_text, previous_test_text, tests_text
from ui.message_strip import MessageStrip

LEFT_WIDTH = 340            # the link and status column
MID_WIDTH = 380             # the controls and feedback column
PC_WIDTH = LEFT_WIDTH - 2 * theme.CARD_PAD      # width of the little PC drawing
PC_HEIGHT = 100
SPARK_POINTS = 60           # values in the feedback trend line
SPARK_HEIGHT = 56
SPARK_WIDTH = MID_WIDTH - 2 * theme.CARD_PAD    # the trend line fills the card
PANEL_MIN_HEIGHT = 520      # the panels need this much; the strip gets the rest
PLOT_DELAY_MS = 200         # the plot is redrawn at most this often
MARKER_LIMIT = 80           # a series with this many points or fewer also gets dots
NO_VALUE = "\u2014"         # shown for a reading that has not arrived yet

# The plot uses Segoe UI where it exists, else a font matplotlib ships with.
matplotlib.rcParams.update({"font.family": "sans-serif", "axes.unicode_minus": False,
                            "font.sans-serif": ["Segoe UI", "Inter", "DejaVu Sans"]})

# Kinds of test line.
TEST_NONE, TEST_PENDING, TEST_PASSED, TEST_NO_REPLY = "none", "pending", "passed", "no_reply"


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


def spark_points(history, kind):
    """The newest received, applied values of one kind as (time, value), oldest first."""
    points = []
    for entry in reversed(history):
        message = entry.message
        if (message is not None and message.kind == MessageKind.DATA
                and message.info == kind and message.direction == Direction.TO_PC
                and message.checksum_ok and not message.echo and not entry.warning):
            points.append((entry.time, message.value))
            if len(points) == SPARK_POINTS:
                break
    points.reverse()
    return points


def spark_coords(points):
    """Canvas coordinates of (time, value) points for the trend line picture."""
    if not points:
        return []
    values = [value for _time, value in points]
    return plot_coords(points, points[0][0], points[-1][0], min(values), max(values),
                       (6, 8, SPARK_WIDTH - 6, SPARK_HEIGHT - 8))


def section_card(parent, title):
    """A bordered card with a bold title.

    Returns (card, body): grid the card where it belongs and pack the
    contents into body.
    """
    pad = theme.CARD_PAD
    card = ctk.CTkFrame(parent, fg_color=theme.SURFACE, border_width=1,
                        border_color=theme.BORDER, corner_radius=theme.CARD_RADIUS)
    card.columnconfigure(0, weight=1)
    card.rowconfigure(1, weight=1)
    head = ctk.CTkFrame(card, fg_color="transparent")
    head.grid(row=0, column=0, sticky="ew", padx=pad, pady=(pad - 4, 8))
    ctk.CTkLabel(head, text=title, text_color=theme.TEXT,
                 font=theme.ui_font(theme.SIZE_BODY + 2, bold=True)).pack(side="left")
    body = ctk.CTkFrame(card, fg_color="transparent")
    body.grid(row=1, column=0, sticky="nsew", padx=pad, pady=(0, pad))
    return card, body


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
        self._figure = Figure(dpi=self.winfo_fpixels("1i"), facecolor=theme.SURFACE,
                              layout="constrained")
        self._plot = FigureCanvasTkAgg(self._figure, master=self)
        self._plot_widget = self._plot.get_tk_widget()
        self._plot_widget.configure(bg=theme.SURFACE, highlightthickness=0, height=170)
        self._plot_widget.grid(row=2, column=0, sticky="nsew", padx=pad, pady=(6, 0))
        self._stats = ctk.CTkFrame(self, fg_color="transparent")
        self._stats.grid(row=3, column=0, sticky="ew", padx=pad, pady=(6, pad))
        self._stats.columnconfigure(0, weight=1)
        self._empty = ctk.CTkLabel(
            self, text="No data yet for this component.\nValues appear here as "
                       "they are sent or received.",
            justify="center", text_color=theme.TEXT_MUTED, font=theme.ui_font(),
            wraplength=240)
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
            for widget in (self._choices, self._plot_widget, self._stats):
                widget.grid_remove()
            self._empty.place(relx=0.5, rely=0.5, anchor="center")
            return
        self._empty.place_forget()
        self._choices.grid()
        self._plot_widget.grid()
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

    @staticmethod
    def _style(axis, grid=True):
        """Light axes: white plot area, pale frame and grid, muted tick labels."""
        axis.set_facecolor(theme.BG)
        for spine in axis.spines.values():
            spine.set_color(theme.BORDER)
        axis.tick_params(labelsize=9, color=theme.BORDER, labelcolor=theme.TEXT_MUTED)
        axis.margins(x=0.04, y=0.12)
        if grid:
            axis.grid(True, color=theme.BORDER, linewidth=0.8)

    def _draw_series(self, shown):
        """Plot the chosen series: the first against the left axis, the rest the right."""
        figure = self._figure
        figure.clear()
        left = figure.add_subplot(111)
        self._style(left)
        if not shown:
            left.set_xticks([])
            left.set_yticks([])
            left.text(0.5, 0.5, "Tick a series to plot it.", transform=left.transAxes,
                      ha="center", va="center", color=theme.TEXT_MUTED, fontsize=10)
        else:
            t0 = min(points[0][0] for _row, points, _stats in shown)
            right = None
            for number, (row, points, _stats) in enumerate(shown):
                axis = left
                if number:
                    if right is None:
                        right = left.twinx()
                        self._style(right, grid=False)
                    axis = right
                axis.plot([time - t0 for time, _value in points],
                          [value for _time, value in points], color=row.colour,
                          linewidth=2, solid_joinstyle="round", markersize=4.5,
                          marker="o" if len(points) <= MARKER_LIMIT else None)
                if number < 2:              # each axis wears the colour of its series
                    axis.tick_params(axis="y", labelcolor=row.colour)
            left.set_xlabel("seconds", color=theme.TEXT_MUTED, fontsize=9)
        self._plot.draw_idle()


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
        self.columnconfigure(2, weight=1)
        self.rowconfigure(1, minsize=PANEL_MIN_HEIGHT)      # panels keep their height
        self.rowconfigure(2, weight=1)                      # the strip takes the rest

        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, columnspan=3, sticky="ew",
                    padx=theme.PAD, pady=(theme.PAD, theme.GAP))
        self.back_button = ctk.CTkButton(
            header, text="\u2190 Back", width=100, height=theme.BUTTON_HEIGHT,
            corner_radius=theme.BUTTON_RADIUS, border_width=0,
            fg_color=theme.BTN_SAVE[0], hover_color=theme.BTN_SAVE[1],
            text_color=theme.BUTTON_TEXT, font=theme.ui_font(bold=True),
            command=on_back)
        self.back_button.pack(side="left")
        self._badge = ctk.CTkLabel(header, text="", width=render.BADGE, height=render.BADGE)
        self._badge.pack(side="left", padx=(18, 12))
        self._title = ctk.CTkLabel(
            header, text_color=theme.TEXT,
            font=theme.ui_font(theme.SIZE_LARGE + 12, bold=True))
        self._title.pack(side="left")

        self._build_left_panel()

        self._strip = MessageStrip(self)
        self._strip.grid(row=2, column=0, columnspan=3, sticky="nsew",
                         padx=theme.PAD, pady=(0, theme.PAD))

        self._analysis = AnalysisPanel(self, runtime.bench.series)
        self._analysis.grid(row=1, column=2, sticky="nsew",
                            padx=(theme.GAP // 2, theme.PAD), pady=(0, theme.PAD))

    # ----- layout -----

    def _column(self, column, padx):
        """A column of two stacked cards; the lower one takes the spare height."""
        frame = ctk.CTkFrame(self, fg_color="transparent")
        frame.grid(row=1, column=column, sticky="nsew", padx=padx, pady=(0, theme.PAD))
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(1, weight=1)
        return frame

    def _build_left_panel(self):
        """Two columns of cards: link and status, then controls and feedback."""
        pad = theme.CARD_PAD
        left = self._column(0, (theme.PAD, theme.GAP // 2))
        middle = self._column(1, (theme.GAP // 2, theme.GAP // 2))
        gap = (0, theme.GAP)

        # --- link: the little PC, the link bits and the link in words ---
        card, body = section_card(left, "Link")
        card.grid(row=0, column=0, sticky="nsew", pady=gap)
        self._pc_label = ctk.CTkLabel(body, text="", width=PC_WIDTH, height=PC_HEIGHT)
        self._pc_label.pack(pady=(0, 6))
        top = ctk.CTkFrame(body, fg_color="transparent")
        top.pack(fill="x")
        self._pill = ctk.CTkLabel(
            top, corner_radius=14, height=30, width=92, font=theme.ui_font(bold=True))
        self._pill.pack(side="left")
        self._words = ctk.CTkLabel(
            top, text_color=theme.TEXT_MUTED, font=theme.ui_font(), anchor="w",
            justify="left", wraplength=PC_WIDTH - 110)
        self._words.pack(side="left", padx=10)

        # --- status: when it connected and how the tests went ---
        card, body = section_card(left, "Status")
        card.grid(row=1, column=0, sticky="nsew")
        self._values = {}
        for name in ("Last connected", "Tests performed", "Previous test"):
            ctk.CTkLabel(body, text=name, anchor="w", text_color=theme.TEXT_FAINT,
                         font=theme.ui_font(theme.SIZE_SMALL, bold=True)
                         ).pack(fill="x", pady=(6, 0))
            value = ctk.CTkLabel(
                body, anchor="w", justify="left", wraplength=PC_WIDTH,
                text_color=theme.TEXT, font=theme.ui_font(theme.SIZE_BODY))
            value.pack(fill="x")
            self._values[name] = value

        # --- controls: what the user sends, and the bits that will go out ---
        card, body = section_card(middle, "Controls")
        card.grid(row=0, column=0, sticky="nsew", pady=gap)
        ctk.CTkFrame(body, width=MID_WIDTH - 2 * pad, height=1,
                     fg_color="transparent").pack()         # sets the column width
        self._controls_frame = ctk.CTkFrame(body, fg_color="transparent")
        self._controls_frame.pack(fill="x")
        self._controls_frame.columnconfigure(0, weight=1)
        self._bits = ctk.CTkLabel(
            body, anchor="w", justify="left", text_color=theme.TEXT,
            font=theme.mono_font(theme.SIZE_SMALL), wraplength=MID_WIDTH - 2 * pad)
        self._bits.pack(fill="x", pady=(4, 0))
        self._note = ctk.CTkLabel(
            body, anchor="w", justify="left", text_color=theme.RED,
            font=theme.ui_font(theme.SIZE_BODY), wraplength=MID_WIDTH - 2 * pad)

        # --- feedback: what the micro sends back, and the test it answers ---
        card, body = section_card(middle, "Feedback")
        card.grid(row=1, column=0, sticky="nsew")
        self._feedback_frame = ctk.CTkFrame(body, fg_color="transparent")
        self._feedback_frame.pack(fill="x")
        self._feedback_frame.columnconfigure(0, weight=1)
        self._test_label = ctk.CTkLabel(
            body, anchor="w", justify="left", font=theme.ui_font(theme.SIZE_BODY, bold=True),
            wraplength=MID_WIDTH - 2 * pad)
        self._test_label.pack(fill="x", pady=(6, 0))

    # ----- controls and feedback: built from the profile -----

    def _rebuild_for_component(self):
        """Build the controls and the readings of the current component."""
        for frame in (self._controls_frame, self._feedback_frame):
            for child in frame.winfo_children():
                child.destroy()
        self._rows, self._readings, self._sparks = [], {}, {}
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
        self._sparks = {}
        for index, spec in enumerate(readings):
            top = 3 * index
            ctk.CTkLabel(
                self._feedback_frame, text=spec.label.upper(), anchor="w",
                text_color=theme.TEXT_FAINT, font=theme.ui_font(theme.SIZE_SMALL, bold=True)
            ).grid(row=top, column=0, sticky="w")
            when = ctk.CTkLabel(
                self._feedback_frame, anchor="e", text_color=theme.TEXT_FAINT,
                font=theme.ui_font(theme.SIZE_SMALL))
            when.grid(row=top, column=1, sticky="e")
            value = ctk.CTkLabel(
                self._feedback_frame, anchor="w", text_color=theme.TEXT,
                font=theme.mono_font(theme.SIZE_LARGE + 14, bold=True))
            value.grid(row=top + 1, column=0, columnspan=2, sticky="w")
            spark = ctk.CTkLabel(self._feedback_frame, text="", width=SPARK_WIDTH,
                                 height=SPARK_HEIGHT)
            spark.grid(row=top + 2, column=0, columnspan=2, sticky="w", pady=(2, 4))
            self._sparks[spec.kind] = [spark, []]
            self._draw_spark(spec.kind)
            self._readings[spec.kind] = (value, when, spec)

        self._strip.clear()
        self._update_preview()

    def _draw_spark(self, kind):
        """Redraw one reading's trend line from its stored points."""
        spark, points = self._sparks[kind]
        spark.configure(image=render.ctk_image(
            render.trend(spark_coords(points), SPARK_WIDTH, SPARK_HEIGHT),
            SPARK_WIDTH, SPARK_HEIGHT))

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
            self._note.pack(fill="x", after=self._bits)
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
            self._pc_label.configure(image=render.ctk_image(
                render.little_pc(self.component, link, PC_WIDTH, PC_HEIGHT),
                PC_WIDTH, PC_HEIGHT))
            self._badge.configure(image=render.ctk_image(
                render.badge(self.component, link != LinkCode.NONE),
                render.BADGE, render.BADGE))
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
            points = spark_points(history, kind)
            if points != self._sparks[kind][1]:
                self._sparks[kind][1] = points
                self._draw_spark(kind)

        text, kind = result_line(pending, state.previous_test)
        colour = {TEST_PENDING: theme.ACCENT, TEST_PASSED: theme.GREEN,
                  TEST_NO_REPLY: theme.AMBER}.get(kind, theme.TEXT_MUTED)
        self._test_label.configure(text=text, text_color=colour)
        self._strip.refresh(history)
        self._analysis.refresh()