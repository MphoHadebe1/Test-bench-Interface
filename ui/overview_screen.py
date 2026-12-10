"""
ui/overview_screen.py - The Overview: a 2x2 grid of component cards

Purpose:
    The first screen. One ComponentCard per component, in the order of the
    Component enum (Strobes, GPS / ESC/Motor, Lidar), so the state of the
    whole bench can be read at a glance.

What this file holds:
    - OverviewScreen, a transparent frame with:
        cards            {Component: ComponentCard}
        refresh(states)  redraws every card from bench.states. Cheap to call
                         every 50 ms: each card skips what did not change.

What this file does NOT do:
    It listens to nothing and holds no state: app_window calls refresh().
    Clicking a card and the "just connected" badge come in step 3.3.
"""

import customtkinter as ctk

from models import Component
from ui import theme
from ui.component_card import ComponentCard


class OverviewScreen(ctk.CTkFrame):
    """The 2x2 grid of component cards."""

    def __init__(self, parent):
        super().__init__(parent, fg_color="transparent")
        self.cards = {}
        for index, component in enumerate(Component):
            row, column = divmod(index, 2)
            self.rowconfigure(row, weight=1, uniform="row")
            self.columnconfigure(column, weight=1, uniform="column")
            card = ComponentCard(self, component)
            card.grid(
                row=row, column=column, sticky="nsew",
                padx=(theme.PAD, theme.GAP // 2) if column == 0
                else (theme.GAP // 2, theme.PAD),
                pady=(theme.PAD, 0) if row == 0 else (theme.GAP, theme.PAD))
            self.cards[component] = card

    def refresh(self, states):
        """Redraw every card. states is bench.states ({Component: ComponentState})."""
        for component, card in self.cards.items():
            card.refresh(states[component])