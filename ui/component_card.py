"""
ui/component_card.py - One component's card on the Overview

Purpose:
    Shows the state of one component at a glance: its link code, when it
    last connected, how many tests it has run and how the previous one went.

What this file holds:
    - last_connected_text(timestamp)   "Never connected" or the date and time
    - previous_test_text(test)         "No tests yet" or one line such as
                                       "Throttle 40 -> RPM 1600, Passed, 0.06 s"
    - ComponentCard, a card (CTkFrame) with:
        refresh(state)   redraws from a bench_core.ComponentState. Only the
                         widgets whose text changed are touched, so calling
                         it every 50 ms does not flicker.
        set_badge(on)    lights the card (blue border and a "Just connected"
                         chip) for a component that connected while the user
                         was elsewhere.
        on_click         a click anywhere on the card calls on_click(component)
    - Shown values:
        link pill        the two link bits, coloured by theme.LINK_COLORS
        link words       LinkCode.words, e.g. "No connection"
        Last connected   kept when the link is lost (it is a history fact)
        Tests performed  total, with passed and no-reply counts once any ran
        Previous test    value sent, feedback and outcome, duration

What this file does NOT do:
    It reads nothing from the bench by itself (the caller passes the state)
    and does not listen for events. What a click does is decided by the caller.
"""

import customtkinter as ctk

from component_log import format_time
from models import TestOutcome
from ui import theme

ARROW = "\u2192"
LABEL_WIDTH = 120


def _bind_click(widget, handler):
    """Call handler() when widget or anything inside it is clicked."""
    widget.bind("<Button-1>", lambda _event: handler(), add="+")
    for child in widget.winfo_children():
        _bind_click(child, handler)


def last_connected_text(timestamp):
    """Return the last-connected time as text, or 'Never connected'."""
    return "Never connected" if timestamp is None else format_time(timestamp)


def previous_test_text(test):
    """Return a one-line summary of a finished TestRecord (None: no tests yet)."""
    if test is None:
        return "No tests yet"
    sent = f"{test.control_kind.value} {test.value_sent}"
    if test.outcome == TestOutcome.PASSED:
        return (f"{sent} {ARROW} {test.feedback_kind.value} "
                f"{test.feedback_value}, Passed, {test.duration:.2f} s")
    return f"{sent} {ARROW} No reply after {test.duration:.2f} s"


def tests_text(state):
    """Return 'N' or 'N (P passed, F no reply)' for a ComponentState."""
    if state.tests_total == 0:
        return "0"
    return (f"{state.tests_total} ({state.tests_passed} passed, "
            f"{state.tests_no_reply} no reply)")


class ComponentCard(ctk.CTkFrame):
    """The card of one component."""

    def __init__(self, parent, component, on_click=None):
        """Build the card showing a component that never connected.

        Args:
            parent: the frame that will hold the card (the caller grids it).
            component: the Component this card shows.
            on_click: function taking the Component, called when the card
                is clicked. None: the card is not clickable.
        """
        super().__init__(
            parent, fg_color=theme.SURFACE, border_width=1,
            border_color=theme.BORDER, corner_radius=theme.CARD_RADIUS)
        self.component = component
        self.columnconfigure(1, weight=1)
        self._shown = None      # what is on screen, so unchanged text is not redrawn
        self._badged = False

        top = ctk.CTkFrame(self, fg_color="transparent")
        top.grid(row=0, column=0, columnspan=2, sticky="ew",
                 padx=theme.CARD_PAD, pady=(theme.CARD_PAD, 4))
        top.columnconfigure(0, weight=1)
        ctk.CTkLabel(
            top, text=component.value, text_color=theme.TEXT, anchor="w",
            font=theme.ui_font(theme.SIZE_LARGE + 2, bold=True)
        ).grid(row=0, column=0, sticky="w")
        self._chip = ctk.CTkLabel(
            top, text="Just connected", corner_radius=12, height=26,
            fg_color=theme.BLUE_SOFT, text_color=theme.ACCENT,
            font=theme.ui_font(bold=True))
        self._chip.grid(row=0, column=1, sticky="e", padx=(0, 8))
        self._chip.grid_remove()
        self._pill = ctk.CTkLabel(
            top, corner_radius=12, height=26, width=84,
            font=theme.ui_font(bold=True))
        self._pill.grid(row=0, column=2, sticky="e")

        self._words = ctk.CTkLabel(
            self, anchor="w", font=theme.ui_font(),
            text_color=theme.TEXT_MUTED)
        self._words.grid(row=1, column=0, columnspan=2, sticky="w",
                         padx=theme.CARD_PAD, pady=(0, 10))

        self._values = {}
        for row, name in enumerate(
                ("Last connected", "Tests performed", "Previous test"), start=2):
            ctk.CTkLabel(
                self, text=name, anchor="nw", width=LABEL_WIDTH,
                text_color=theme.TEXT_FAINT, font=theme.ui_font(theme.SIZE_SMALL + 1)
            ).grid(row=row, column=0, sticky="nw",
                   padx=(theme.CARD_PAD, 0), pady=(3, 3 if row < 4 else theme.CARD_PAD))
            value = ctk.CTkLabel(
                self, anchor="nw", justify="left", wraplength=330,
                text_color=theme.TEXT, font=theme.ui_font())
            value.grid(row=row, column=1, sticky="nw",
                       padx=(8, theme.CARD_PAD), pady=(3, 3 if row < 4 else theme.CARD_PAD))
            self._values[name] = value
        if on_click is not None:
            _bind_click(self, lambda: on_click(component))

    def set_badge(self, on):
        """Light the card (True) or put it back to normal (False)."""
        if on == self._badged:
            return
        self._badged = on
        if on:
            self._chip.grid()
        else:
            self._chip.grid_remove()
        self.configure(border_color=theme.ACCENT if on else theme.BORDER)

    def refresh(self, state):
        """Redraw the card from a ComponentState."""
        link = state.link_code
        shown = (link, state.last_connected, state.tests_total,
                 state.tests_passed, state.tests_no_reply, state.previous_test)
        if shown == self._shown:
            return
        self._shown = shown

        background, text = theme.LINK_COLORS[link]
        self._pill.configure(text=f"link {link.bits}", fg_color=background,
                             text_color=text)
        self._words.configure(text=link.words)
        self._values["Last connected"].configure(
            text=last_connected_text(state.last_connected))
        self._values["Tests performed"].configure(text=tests_text(state))
        self._values["Previous test"].configure(
            text=previous_test_text(state.previous_test))