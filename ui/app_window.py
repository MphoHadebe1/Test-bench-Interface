"""
ui/app_window.py - The main window and its screen container

Purpose:
    The window of the test bench. It shows ONE screen at a time under a
    blue header band, and calls the backend every UI_POLL_MS.

What this file holds:
    - AppWindow, a 1200 x 880 white window titled "Protocol monitor":
        header band   a smooth blue gradient (ui/render.py) with the logo, the
                      title and two navigation buttons: Overview and
                      Raw link view (the open screen is the white button)
        screens       Overview   the 2x2 component cards (OverviewScreen)
                      Component  the component's event screen (left and middle panels)
                      Raw link   the Phase 1 monitor, unchanged: status
                                 bar, diagram, message log, controls and
                                 counters (STRUCTURE.md section 12.3)
      show(name) raises one screen. The Overview is showing at start. All
      screens stay alive while hidden, so the raw log keeps filling.
    - Navigation: the window follows runtime.navigator. A card click or
      Back goes to the navigator, which says which screen shows (manual
      choice always wins); when it focuses a component by itself, or lights
      badges, the window follows. While the Raw link view is open an
      automatic focus does not pull the user away from it.
    - The poll: every UI_POLL_MS, on the UI thread, the window calls
      core.tick() and runtime.process() (which applies what the serial
      threads queued, times out tests and flushes the CSV files), then
      drains its event queue and redraws the raw view panels.
    - The event queue: one listener on the monitor core only puts
      (event, data) on a queue.Queue, so it is safe from any thread.

What this file does NOT do:
    It reads no port, decodes no bytes and keeps no log, counters or
    component state. It never opens a port: main.py wires the connector.
"""

import queue

import customtkinter as ctk

import config
import navigator
from ui import render, theme
from ui.controls import Controls
from ui.component_screen import ComponentScreen
from ui.counters import CountersDisplay
from ui.diagram_panel import DiagramPanel
from ui.log_table import LogTable
from ui.overview_screen import OverviewScreen
from ui.status_bar import StatusBar

OVERVIEW, COMPONENT, RAW = "overview", "component", "raw"
NAV_BUTTONS = ((OVERVIEW, "Overview"), (RAW, "Raw link view"))
HEADER_HEIGHT = 60


class AppWindow(ctk.CTk):
    """The monitor window."""

    def __init__(self, runtime):
        """Build the window and start following the backend.

        Args:
            runtime: the BenchRuntime. The window reads runtime.monitor and
                calls runtime.process(); it never changes the connection.
        """
        ctk.set_appearance_mode(theme.APPEARANCE_MODE)
        super().__init__(fg_color=theme.BG)

        self.runtime = runtime
        self.core = runtime.monitor
        self._events = queue.Queue()
        self.core.add_listener(self._on_core_event)

        self.title(theme.WINDOW_TITLE)
        self.geometry(f"{theme.WINDOW_WIDTH}x{theme.WINDOW_HEIGHT}")
        self.minsize(theme.WINDOW_MIN_WIDTH, theme.WINDOW_MIN_HEIGHT)

        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)      # the screens take the spare height

        self._build_header()
        self._build_screens()
        self.show(OVERVIEW)
        runtime.navigator.subscribe(self._on_navigator_event)

        self._poll()

    # ----- screens -----

    def _build_header(self):
        """The gradient band (a picture from ui/render.py) with the navigation on top."""
        self._header = ctk.CTkFrame(self, height=HEADER_HEIGHT, corner_radius=0,
                                    fg_color=theme.HEADER_BG)
        self._header.grid(row=0, column=0, sticky="ew")
        self._header_art = ctk.CTkLabel(self._header, text="", fg_color="transparent")
        self._header_art.place(x=0, y=0, relwidth=1, relheight=1)
        self._header_job = None
        self._header.bind("<Configure>", self._paint_header)
        self._nav = {}
        for number, (name, text) in enumerate(reversed(NAV_BUTTONS)):
            button = ctk.CTkButton(
                self._header, text=text, width=130, height=34,
                corner_radius=theme.BUTTON_RADIUS, border_width=0,
                font=theme.ui_font(bold=True),
                command=self._go_overview if name == OVERVIEW else lambda: self.show(RAW))
            button.place(relx=1.0, x=-(theme.PAD + number * 142), rely=0.5, anchor="e")
            self._nav[name] = button

    def _paint_header(self, _event):
        """The band changed size: draw it again once the resizing settles."""
        if self._header_job is not None:
            self.after_cancel(self._header_job)
        self._header_job = self.after(60, self._draw_header)

    def _draw_header(self):
        self._header_job = None
        width = max(1, round(self._header.winfo_width() / self._header._get_widget_scaling()))
        self._header_art.configure(image=render.ctk_image(
            render.header(width, HEADER_HEIGHT), width, HEADER_HEIGHT))

    def _build_screens(self):
        holder = ctk.CTkFrame(self, fg_color="transparent")
        holder.grid(row=1, column=0, sticky="nsew")
        holder.columnconfigure(0, weight=1)
        holder.rowconfigure(0, weight=1)

        raw = ctk.CTkFrame(holder, fg_color="transparent")
        raw.columnconfigure(0, weight=1)
        raw.rowconfigure(2, weight=1)       # the log takes the spare height
        self._screens = {
            OVERVIEW: OverviewScreen(holder, self._open_component),
            COMPONENT: ComponentScreen(holder, self._go_overview, self.runtime),
            RAW: raw,
        }
        for screen in self._screens.values():
            screen.grid(row=0, column=0, sticky="nsew")

        self.overview = self._screens[OVERVIEW]
        self.component_screen = self._screens[COMPONENT]
        self._build_status_bar(raw)
        self._build_diagram(raw)
        self._build_log(raw)
        self._build_footer(raw)

    def show(self, name):
        """Raise one screen (OVERVIEW, COMPONENT or RAW) and mark its button."""
        self._screens[name].tkraise()
        self._current = name
        marked = OVERVIEW if name == COMPONENT else name   # a component is under Overview
        for key, button in self._nav.items():
            background, text = theme.NAV_ACTIVE if key == marked else theme.NAV_IDLE
            button.configure(
                fg_color=background, text_color=text,
                hover_color=background if key == marked else theme.NAV_IDLE_HOVER)

    # ----- navigation -----

    def _open_component(self, component):
        """A card was clicked."""
        self.runtime.navigator.open_component(component)
        self._follow_navigator()

    def _go_overview(self):
        """Back, or the Overview button."""
        self.runtime.navigator.back()
        self._follow_navigator()

    def _follow_navigator(self):
        """Show the screen the navigator says is open."""
        selected = self.runtime.navigator.selected
        if selected is None:
            self.show(OVERVIEW)
        else:
            self.component_screen.show_component(selected)
            self.show(COMPONENT)

    def _on_navigator_event(self, event):
        """The navigator changed screen or badges. UI thread."""
        if event.kind == navigator.BADGES_CHANGED:
            self.overview.set_badges(event.data["badges"])
        elif event.kind == navigator.SCREEN_CHANGED:
            if self._current == RAW and event.data["reason"] == "automatic":
                return      # never pull the user away from the raw view
            self._follow_navigator()

    # ----- core events -> UI thread -----

    def _on_core_event(self, name, data):
        """Listener for monitor_core. May run on any thread: queue only."""
        self._events.put((name, data))

    def _poll(self):
        """Every UI_POLL_MS: tick the core, drain the queue, redraw."""
        self.core.tick()
        self.runtime.process()
        events = []
        try:
            while True:
                events.append(self._events.get_nowait())
        except queue.Empty:
            pass
        for name, data in events:
            self._handle_event(name, data)
        self.counters.refresh()
        self.overview.refresh(self.runtime.bench.states)
        self.component_screen.refresh(self.runtime.bench.states)

        self.after(config.UI_POLL_MS, self._poll)

    def _handle_event(self, name, data):
        """Tell the right panel to redraw. Runs on the UI thread."""
        if name == "connection_state":
            self.status_bar.refresh(self.core)
            self.diagram.refresh(self.core)
        elif name == "comm_state":
            self.status_bar.refresh(self.core)
        elif name in ("row_added", "row_updated"):
            self.controls.handle_row_event(name, data)
            self.diagram.flash(data.direction)
        elif name == "cleared":
            self.controls.handle_cleared()      # counters follow on the next tick

    # ----- helpers -----

    def _card(self, parent, row, top=0, bottom=theme.GAP):
        card = ctk.CTkFrame(
            parent, fg_color=theme.SURFACE, border_width=1,
            border_color=theme.BORDER, corner_radius=theme.CARD_RADIUS)
        card.grid(row=row, column=0, sticky="nsew",
                  padx=theme.PAD, pady=(top, bottom))
        return card

    def _button(self, parent, text, colours, width=100):
        """A solid button. colours is a (normal, hover) pair from theme.py."""
        return ctk.CTkButton(
            parent, text=text, width=width, height=theme.BUTTON_HEIGHT,
            corner_radius=theme.BUTTON_RADIUS, fg_color=colours[0],
            hover_color=colours[1], text_color=theme.BUTTON_TEXT,
            border_width=0, font=theme.ui_font(bold=True))

    # ----- raw link view: 1. status bar -----

    def _build_status_bar(self, parent):
        self.status_bar = StatusBar(parent)
        self.status_bar.grid(row=0, column=0, sticky="nsew",
                             padx=theme.PAD, pady=(theme.PAD, theme.GAP))
        self.status_bar.refresh(self.core)

    # ----- 2. diagram -----

    def _build_diagram(self, parent):
        card = self._card(parent, 1)
        card.columnconfigure(0, weight=1)
        self.diagram = DiagramPanel(card)
        self.diagram.grid(row=0, column=0, sticky="ew",
                          padx=theme.CARD_PAD, pady=theme.CARD_PAD // 2)
        self.diagram.refresh(self.core)

    # ----- 3. message log -----

    def _build_log(self, parent):
        card = self._card(parent, 2)
        card.columnconfigure(0, weight=1)
        card.rowconfigure(0, weight=1)

        self.log_table = LogTable(card)
        self.log_table.grid(row=0, column=0, sticky="nsew",
                            padx=theme.CARD_PAD, pady=theme.CARD_PAD)
        self.log_table.reload(self.core.get_rows())

    # ----- 4. controls and 5. counters -----

    def _build_footer(self, parent):
        footer = ctk.CTkFrame(parent, fg_color="transparent")
        footer.grid(row=3, column=0, sticky="ew",
                    padx=theme.PAD, pady=(0, theme.PAD))

        footer.columnconfigure(1, weight=1)     # the counters take the rest

        buttons = ctk.CTkFrame(footer, fg_color="transparent")
        buttons.grid(row=0, column=0, sticky="w")
        self.clear_button = self._button(buttons, "Clear", theme.BTN_CLEAR)
        self.pause_button = self._button(buttons, "Pause", theme.BTN_PAUSE)
        self.save_button = self._button(
            buttons, "Save log", theme.BTN_SAVE, width=104)
        self.scroll_button = self._button(
            buttons, "Auto-scroll", theme.BTN_SCROLL_ON, width=150)
        for button in (self.clear_button, self.pause_button,
                       self.save_button, self.scroll_button):
            button.pack(side="left", padx=(0, 8))

        self.counters_label = ctk.CTkLabel(
            footer, anchor="e", text_color=theme.TEXT_MUTED,
            font=theme.ui_font(12),
            text="To PC 0        To micro 0        Last byte \u2014")
        self.counters_label.grid(row=0, column=1, sticky="e", padx=(16, 0))

        self.controls = Controls(
            core=self.core,
            log_table=self.log_table,
            clear_button=self.clear_button,
            pause_button=self.pause_button,
            save_button=self.save_button,
            scroll_button=self.scroll_button,
        )

        self.counters = CountersDisplay(
            core=self.core,
            label=self.counters_label,
        )

        self.counters.refresh()