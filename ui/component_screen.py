"""
ui/component_screen.py - One component's event screen

Purpose:
    Opens when a component is focused (a connection message) or clicked on
    the Overview. Step 3.4 builds the left panel; the middle panel (controls
    and feedback, step 3.5), the message strip (3.6) and the analysis panel
    (3.7) are added to the space on its right.

What this file holds:
    - ComponentScreen, a frame with:
        show_component(component)  which component the screen is about
        refresh(states)            redraws the left panel from bench.states.
                                   Cheap to call every 50 ms: nothing is
                                   redrawn unless the state changed.
      and a header with a Back button and the component's name.
    - The left panel, one card with:
        the little PC     a PC box and the component's box. The upper
                          arrow (to micro) is green when the PC may send,
                          the lower arrow (to PC) when it may receive, grey
                          otherwise. The component's box turns green once
                          it is connected.
        link              the two link bits and the link code in words
        Last connected    kept when the link is lost
        Tests performed   total, with passed and no-reply counts
        Previous test     value sent, feedback and outcome, duration

What this file does NOT do:
    It reads no bench and listens to no events (app_window calls refresh()),
    sends nothing and decides no navigation: Back is handed to on_back.
"""

import tkinter

import customtkinter as ctk

from models import LinkCode
from ui import theme
from ui.component_card import last_connected_text, previous_test_text, tests_text

PANEL_WIDTH = 300
PC_WIDTH = PANEL_WIDTH - 2 * theme.CARD_PAD     # width of the little PC drawing
PC_HEIGHT = 112
BOX_W, BOX_H = 90, 64
MARGIN = 2                  # keeps the box outlines inside the canvas
BOX_TOP = 24


def _box(canvas, x1, y1, x2, y2, fill, outline, text):
    """Draw a rounded box with a centred label."""
    r = 12
    canvas.create_polygon(
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
        x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
        smooth=True, fill=fill, outline=outline, width=2)
    canvas.create_text((x1 + x2) / 2, (y1 + y2) / 2, text=text,
                       fill=theme.TEXT,
                       font=theme.ui_font(theme.SIZE_BODY - 2, bold=True))


def draw_little_pc(canvas, component, link):
    """Redraw the little PC for a component with a given LinkCode."""
    canvas.delete("all")
    connected = link != LinkCode.NONE
    left, right = MARGIN + BOX_W, PC_WIDTH - MARGIN - BOX_W
    _box(canvas, MARGIN, BOX_TOP, left, BOX_TOP + BOX_H,
         theme.BOX_FILL, theme.BOX_OUTLINE, "PC")
    _box(canvas, right, BOX_TOP, PC_WIDTH - MARGIN, BOX_TOP + BOX_H,
         theme.GREEN_SOFT if connected else theme.BOX_FILL,
         theme.GREEN if connected else theme.BOX_OUTLINE, component.value)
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


class ComponentScreen(ctk.CTkFrame):
    """The event screen of one component."""

    def __init__(self, parent, on_back):
        """Build the screen.

        Args:
            parent: the frame that holds the screen.
            on_back: function called (no arguments) when Back is pressed.
        """
        super().__init__(parent, fg_color="transparent")
        self.component = None
        self._shown = None      # what is drawn, so unchanged state is not redrawn
        self.columnconfigure(1, weight=1)
        self.rowconfigure(1, weight=1)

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

        later = self._card(1, (theme.GAP // 2, theme.PAD))
        ctk.CTkLabel(
            later, text="Controls, feedback and analysis: steps 3.5 to 3.7",
            text_color=theme.TEXT_MUTED, font=theme.ui_font(theme.SIZE_LARGE)
        ).place(relx=0.5, rely=0.5, anchor="center")

    # ----- layout -----

    def _card(self, column, padx):
        card = ctk.CTkFrame(
            self, fg_color=theme.SURFACE, border_width=1,
            border_color=theme.BORDER, corner_radius=theme.CARD_RADIUS)
        card.grid(row=1, column=column, sticky="nsew", padx=padx,
                  pady=(0, theme.PAD))
        return card

    def _build_left_panel(self):
        panel = self._card(0, (theme.PAD, theme.GAP // 2))
        panel.configure(width=PANEL_WIDTH)
        panel.grid_propagate(False)
        pad = theme.CARD_PAD

        self._canvas = tkinter.Canvas(
            panel, width=PC_WIDTH, height=PC_HEIGHT, bg=theme.SURFACE,
            highlightthickness=0)
        self._canvas.grid(row=0, column=0, padx=pad, pady=(pad, 8))

        top = ctk.CTkFrame(panel, fg_color="transparent")
        top.grid(row=1, column=0, sticky="ew", padx=pad, pady=(0, 12))
        self._pill = ctk.CTkLabel(
            top, corner_radius=12, height=26, width=84,
            font=theme.ui_font(bold=True))
        self._pill.pack(side="left")
        self._words = ctk.CTkLabel(
            top, text_color=theme.TEXT_MUTED, font=theme.ui_font(),
            anchor="w", justify="left", wraplength=PC_WIDTH - 96)
        self._words.pack(side="left", padx=8)

        self._values = {}
        for row, name in enumerate(
                ("Last connected", "Tests performed", "Previous test"), start=2):
            ctk.CTkLabel(
                panel, text=name, anchor="w", text_color=theme.TEXT_FAINT,
                font=theme.ui_font(theme.SIZE_SMALL + 1)
            ).grid(row=row, column=0, sticky="nw", padx=pad, pady=(4, 0))
            value = ctk.CTkLabel(
                panel, anchor="w", justify="left", wraplength=PC_WIDTH,
                text_color=theme.TEXT, font=theme.ui_font())
            value.grid(row=row, column=0, sticky="nw", padx=pad,
                       pady=(24, 0))
            self._values[name] = value
            panel.rowconfigure(row, minsize=60 if name == "Previous test" else 46)

    # ----- following the bench -----

    def show_component(self, component):
        """Make the screen about this component (Component enum member)."""
        if component == self.component:
            return
        self.component = component
        self._shown = None
        self._title.configure(text=component.value)

    def refresh(self, states):
        """Redraw the left panel from bench.states, if the state changed."""
        if self.component is None:
            return
        state = states[self.component]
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