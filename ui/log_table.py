"""
ui/log_table.py - The message log

Purpose:
    Shows one row per message: time, direction, hex, readable text and
    length. The rows come from monitor_core; this file only displays them.

What this file holds:
    - LogTable, a card body with a small title line ("Message log" and the
      number of rows shown), a table with a header, a scroll bar and the
      quiet empty state "No data on this link yet" while there are no rows:
        add_row(row)       a new MessageRecord from the core ("row_added")
        update_row(row)    this row grew because another chunk of its
                           direction arrived less than MESSAGE_GAP_S after
                           it ("row_updated"). The row is found by identity
                           (the row object), so it need not be the newest.
        clear()            empty the table ("cleared")
        reload(rows)       empty the table and show these rows again
                           (used at start-up and by Resume)
        auto_scroll        True keeps the newest row in view (the
                           Auto-scroll button turns this on and off)
    - Columns: Time (HH:MM:SS.mmm), Direction, Hex, Text, Length.
      The text is one size smaller than the rest of the window
      (theme.SIZE_LOG) with tighter rows, so more messages fit. Rows are
      striped, and the direction is coloured and carries an arrow.

Rules it follows:
    - It only displays what monitor_core published. It never opens a port,
      never formats bytes (the core already has hex_text and text from
      formatter.py) and never keeps the log itself; the core owns the log.
    - It shows at most config.MAX_LOG_ROWS rows. When a new row arrives
      past that limit, the oldest row is removed from the screen.
    - The arrow in the Direction cell is for the screen only. The saved CSV
      keeps the plain words (To PC, To micro).
    - Colours, fonts and spacing come from ui/theme.py.
    - All methods must be called on the UI thread (app_window does this
      after draining the event queue).

What this file does NOT do:
    It does not pause, save or count. controls.py does.
"""

from collections import deque
from datetime import datetime
from tkinter import ttk

import customtkinter as ctk

import config
from models import Direction
from ui import theme

# (key, title, width, stretch, anchor)
COLUMNS = [
    ("time", "Time", 135, False, "w"),
    ("direction", "Direction", 140, False, "w"),
    ("hex", "Hex", 300, True, "w"),
    ("text", "Text", 180, True, "w"),
    ("length", "Length", 85, False, "e"),
]

ROW_HEIGHT = 26
STYLE_NAME = "Log.Treeview"

# What the Direction cell shows, and the row tag that colours it.
_DIRECTION_TEXT = {
    Direction.TO_PC: "\u2190  To PC",
    Direction.TO_CONVERTER: "\u2192  To micro",
    Direction.BOTH: "\u2194  Both",
}
_DIRECTION_TAG = {
    Direction.TO_PC: "to_pc",
    Direction.TO_CONVERTER: "to_converter",
    Direction.BOTH: "both",
}


def format_time(timestamp):
    """Return a time of day to the millisecond, e.g. '14:03:07.042'.

    Args:
        timestamp: seconds since the epoch, as stored in a MessageRecord.
    """
    moment = datetime.fromtimestamp(timestamp)
    return f"{moment:%H:%M:%S}.{moment.microsecond // 1000:03d}"


def _row_values(row):
    """The five cell texts for one MessageRecord."""
    return (
        format_time(row.timestamp),
        _DIRECTION_TEXT[row.direction],
        row.hex_text,
        row.text,
        str(row.length),
    )


def _fixed_map(style, option):
    """Work around a Tk 8.6.9 bug that stops row tag colours from showing."""
    return [entry for entry in style.map("Treeview", query_opt=option)
            if entry[:2] != ("!disabled", "!selected")]


def _configure_style(scale):
    """Give the table the light look from theme.py, sized for the display scaling."""
    style = ttk.Style()
    style.theme_use("clam")     # the plain theme that can be fully recoloured
    style.map("Treeview", foreground=_fixed_map(style, "foreground"),
              background=_fixed_map(style, "background"))

    style.configure(
        STYLE_NAME, background=theme.SURFACE, fieldbackground=theme.SURFACE,
        foreground=theme.TEXT, borderwidth=0, relief="flat",
        rowheight=round(ROW_HEIGHT * scale), font=theme.mono_font(theme.SIZE_LOG))
    style.map(
        STYLE_NAME,
        background=[("selected", theme.BLUE_SOFT)],
        foreground=[("selected", theme.TEXT)])
    style.layout(STYLE_NAME, [("Treeview.treearea", {"sticky": "nswe"})])

    heading = f"{STYLE_NAME}.Heading"
    style.configure(
        heading, background=theme.TABLE_HEAD, foreground=theme.TEXT_MUTED,
        font=theme.ui_font(theme.SIZE_SMALL, bold=True),
        relief="flat", borderwidth=0, padding=(round(8 * scale), round(5 * scale)))
    style.map(heading, background=[("active", theme.TABLE_HEAD)])


class LogTable(ctk.CTkFrame):
    """The message log: title, header, rows, scroll bar and empty state."""

    def __init__(self, parent):
        """Build an empty table.

        Args:
            parent: the card that will hold the table. The caller places
                it with grid().
        """
        super().__init__(parent, fg_color="transparent")
        self._scale = self._get_widget_scaling()    # 1.0 at 100 percent display scaling
        _configure_style(self._scale)

        self.auto_scroll = True
        self._iids = deque()        # one tree item per row, oldest first
        self._rows = deque()        # the row objects, same order as _iids
        self._iid_by_row = {}       # id(row) -> tree item, to update by identity
        self._inserted = 0          # rows ever added; keeps the stripes steady
        self._row_count_text = None

        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        self._build_title_line()

        self.tree = ttk.Treeview(
            self, style=STYLE_NAME, show="headings", selectmode="browse",
            columns=[column[0] for column in COLUMNS])
        for key, title, width, stretch, anchor in COLUMNS:
            self.tree.heading(key, text=title, anchor=anchor)
            self.tree.column(key, width=round(width * self._scale),
                             minwidth=round(min(width, 70) * self._scale),
                             stretch=stretch, anchor=anchor)
        self.tree.tag_configure("odd", background=theme.SURFACE_ALT)
        self.tree.tag_configure("even", background=theme.SURFACE)
        for direction, tag in _DIRECTION_TAG.items():
            self.tree.tag_configure(
                tag, foreground=theme.LOG_TEXT)
        self.tree.grid(row=1, column=0, sticky="nsew")

        scrollbar = ctk.CTkScrollbar(
            self, orientation="vertical", command=self.tree.yview, width=12,
            fg_color="transparent", button_color=theme.BOX_OUTLINE,
            button_hover_color=theme.TEXT_FAINT)
        scrollbar.grid(row=1, column=1, sticky="ns", padx=(6, 0))
        self.tree.configure(yscrollcommand=scrollbar.set)

        self._build_empty_state()
        self._sync_empty_state()

    # ----- title line and empty state -----

    def _build_title_line(self):
        """Small title on the left, the number of rows on the right."""
        title = ctk.CTkFrame(self, fg_color="transparent")
        title.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        title.columnconfigure(0, weight=1)
        ctk.CTkLabel(
            title, text="Message log", text_color=theme.TEXT, anchor="w",
            font=theme.ui_font(theme.SIZE_BODY, bold=True)
        ).grid(row=0, column=0, sticky="w")
        self._row_count_label = ctk.CTkLabel(
            title, text="", text_color=theme.TEXT_MUTED, anchor="e",
            font=theme.ui_font(theme.SIZE_SMALL))
        self._row_count_label.grid(row=0, column=1, sticky="e")

    def _build_empty_state(self):
        """The quiet message shown in the middle while there are no rows."""
        self._empty = ctk.CTkFrame(self, fg_color=theme.SURFACE)
        ctk.CTkLabel(
            self._empty, text="No data on this link yet",
            text_color=theme.TEXT_MUTED,
            font=theme.ui_font(theme.SIZE_LARGE, bold=True)).pack()
        ctk.CTkLabel(
            self._empty, text="Bytes appear here as soon as the PC and the "
                              "converter start talking.",
            text_color=theme.TEXT_FAINT, font=theme.ui_font(12)
        ).pack(pady=(4, 0))

    def _sync_empty_state(self):
        """Show or hide the empty message and update the row count."""
        if self._iids:
            self._empty.place_forget()
        else:
            self._empty.place(relx=0.5, rely=0.58, anchor="center")

        count = len(self._iids)
        text = f"{count} row{'' if count == 1 else 's'}"
        if text != self._row_count_text:
            self._row_count_label.configure(text=text)
            self._row_count_text = text

    # ----- changes from the core -----

    def add_row(self, row):
        """Show a new row at the bottom.

        Args:
            row: a MessageRecord from the core.
        """
        self._insert(row)
        self._trim()
        self._sync_empty_state()
        self._scroll_to_newest()

    def update_row(self, row):
        """Refresh the row that grew, wherever it is in the table.

        The row is found by identity (the MessageRecord itself), because with
        traffic in both directions the row that grew may not be the newest.
        A row that is not on screen is ignored.

        Args:
            row: the MessageRecord that grew.
        """
        iid = self._iid_by_row.get(id(row))
        if iid is None:
            return
        self.tree.item(iid, values=_row_values(row))

    def clear(self):
        """Remove every row from the screen. The core's log is not touched."""
        if self._iids:
            self.tree.delete(*self._iids)
            self._iids.clear()
        self._rows.clear()
        self._iid_by_row.clear()
        self._inserted = 0
        self._sync_empty_state()

    def reload(self, rows):
        """Replace everything on screen with these rows.

        Args:
            rows: MessageRecords, oldest first (core.get_rows()).
        """
        self.clear()
        for row in rows:
            self._insert(row)
        self._trim()
        self._sync_empty_state()
        self._scroll_to_newest()

    # ----- helpers -----

    def _insert(self, row):
        stripe = "odd" if self._inserted % 2 else "even"
        self._inserted += 1
        iid = self.tree.insert(
            "", "end", values=_row_values(row),
            tags=(stripe, _DIRECTION_TAG[row.direction]))
        self._iids.append(iid)
        self._rows.append(row)
        self._iid_by_row[id(row)] = iid

    def _trim(self):
        """Drop the oldest rows from the screen past the display limit."""
        while len(self._iids) > config.MAX_LOG_ROWS:
            self.tree.delete(self._iids.popleft())
            old_row = self._rows.popleft()
            self._iid_by_row.pop(id(old_row), None)

    def _scroll_to_newest(self):
        if self.auto_scroll and self._iids:
            self.tree.see(self._iids[-1])