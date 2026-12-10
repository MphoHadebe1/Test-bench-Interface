"""
ui/status_bar.py - The status card at the top of the window

Purpose:
    Shows the live state of the link in one card: the title and link
    settings on the first line, then the connection pill, the port name,
    the device name and the communication state on the second line.

What this file holds:
    - StatusBar, a white card (CTkFrame) with:
        refresh(core)   redraws the card from monitor_core. Only widgets
                        whose value changed are touched, so calling it
                        every 50-100 ms does not flicker.
    - Shown values:
        pill            "Disconnected", "Detected", "Connected" or "Error",
                        with a matching dot and colours from theme.PILL_COLORS
        Port            the COM name (e.g. "COM4"), or "\u2014" when there is none
        Device          the converter name, or "\u2014" when there is none
        Communication   Idle, Active or Timeout, coloured by theme.COMM_COLORS
        link settings   "9600 8N1", always from config.settings_label()

Rules it follows:
    - It only reads from monitor_core. It never changes the state, never
      opens a port and never talks to the reader thread.
    - Every colour and font comes from ui/theme.py.
    - Empty values use the quiet placeholder "\u2014", never a blank.

What this file does NOT do:
    It does not listen for events. app_window drains the event queue and
    calls refresh() on the UI thread.
"""

import customtkinter as ctk

import config
from ui import theme
from models import CommState, ConnectionState

PLACEHOLDER = "\u2014"     # the em dash used for "nothing yet"
DOT = "\u25CF"             # the dot in front of the connection word
_UNSET = object()           # "nothing drawn yet": the first refresh draws everything


class StatusBar(ctk.CTkFrame):
    """The connection and communication status card."""

    def __init__(self, parent):
        """Build the card showing a disconnected, idle link.

        Args:
            parent: the window (or frame) that will hold the card.
                The caller places it with grid().
        """
        super().__init__(
            parent, fg_color=theme.SURFACE, border_width=1,
            border_color=theme.BORDER, corner_radius=theme.CARD_RADIUS)
        self.columnconfigure(0, weight=1)

        # what is on screen now, so refresh() only touches what changed
        self._shown_connection = _UNSET
        self._shown_port = _UNSET
        self._shown_device = _UNSET
        self._shown_comm = _UNSET

        self._build_title_line()
        self._build_fields_line()

        self.refresh(None)      # start from the same look as the empty window

    # ----- layout -----

    def _build_title_line(self):
        """First line: title on the left, link settings on the right."""
        top = ctk.CTkFrame(self, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew",
                 padx=theme.CARD_PAD, pady=(theme.CARD_PAD, 6))
        top.columnconfigure(0, weight=1)

        ctk.CTkLabel(
            top, text=theme.WINDOW_TITLE, text_color=theme.TEXT, anchor="w",
            font=theme.ui_font(theme.SIZE_LARGE, bold=True)
        ).grid(row=0, column=0, sticky="w")

        self.link_value = ctk.CTkLabel(
            top, text=config.settings_label(), text_color=theme.TEXT_MUTED,
            anchor="e", font=theme.mono_font(theme.SIZE_BODY, bold=True))
        self.link_value.grid(row=0, column=1, sticky="e")

    def _build_fields_line(self):
        """Second line: pill, port, device, communication."""
        fields = ctk.CTkFrame(self, fg_color="transparent")
        fields.grid(row=1, column=0, sticky="ew",
                    padx=theme.CARD_PAD, pady=(0, theme.CARD_PAD))
        fields.columnconfigure(2, weight=1)     # the device name gets the room

        self.pill = ctk.CTkLabel(
            fields, text="", width=150, height=32, corner_radius=16,
            font=theme.ui_font(theme.SIZE_BODY, bold=True))
        self.pill.grid(row=0, column=0, sticky="w", padx=(0, 28))

        self.port_value = self._field(fields, 1, "Port")
        self.device_value = self._field(fields, 2, "Device")
        self.comm_value = self._field(fields, 3, "Communication")

    @staticmethod
    def _field(parent, column, caption):
        """One small caption with its value underneath. Returns the value label."""
        box = ctk.CTkFrame(parent, fg_color="transparent")
        box.grid(row=0, column=column, sticky="w", padx=(0, 28))
        ctk.CTkLabel(
            box, text=caption, text_color=theme.TEXT_MUTED, anchor="w",
            font=theme.ui_font(theme.SIZE_SMALL)).pack(anchor="w")
        label = ctk.CTkLabel(
            box, text="", text_color=theme.TEXT, anchor="w",
            font=theme.ui_font(theme.SIZE_BODY, bold=True))
        label.pack(anchor="w")
        return label

    # ----- redraw -----

    def refresh(self, core):
        """Redraw the card from the monitor core.

        Args:
            core: the MonitorCore, or None to show the disconnected, idle
                look (used once while the card is being built).
        """
        if core is None:
            connection = ConnectionState.DISCONNECTED
            port = device = None
            comm = CommState.IDLE
        else:
            connection = core.connection_state
            port = core.port_name
            device = core.device_name
            comm = core.comm_state

        if connection != self._shown_connection:
            background, text_colour = theme.PILL_COLORS[connection]
            self.pill.configure(
                text=f"{DOT}  {connection.value}",
                fg_color=background, text_color=text_colour)
            self._shown_connection = connection

        if port != self._shown_port:
            self.port_value.configure(text=port or PLACEHOLDER)
            self._shown_port = port

        if device != self._shown_device:
            self.device_value.configure(text=device or PLACEHOLDER)
            self._shown_device = device

        if comm != self._shown_comm:
            self.comm_value.configure(
                text=comm.value, text_color=theme.COMM_COLORS[comm])
            self._shown_comm = comm