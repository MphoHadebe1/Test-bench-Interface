"""
ui/controls.py - Controls for the protocol monitor.

Purpose:
    Connects the Clear, Pause, Save log and Auto-scroll buttons
    to the existing MonitorCore and LogTable.

Rules:
    - Pause affects only the displayed table.
    - MonitorCore continues receiving and counting bytes.
    - Resume reloads the rows from MonitorCore.
    - Clear uses MonitorCore.clear().
    - Save log writes the current core rows to a CSV file in logs/ (next to
      the exe when packaged, in the project folder otherwise). With nothing in
      the log it says so and writes no file. A Text cell that starts with
      = + - or @ gets a leading apostrophe so Excel cannot run it as a formula.
    - Auto-scroll uses the existing LogTable.auto_scroll property.
    - Pause / Resume and Auto-scroll On / Off change the button colour as
      well as the text (colours from ui/theme.py).
    - Rows are tracked by identity (the row object). With traffic in both
      directions two rows can be open at once, so "row_updated" may be for a
      row that is not the newest. It updates that row. An update for a row
      that is not on screen (cleared, or dropped past the limit) is ignored.
"""

import csv
import sys
from collections import deque
from datetime import datetime
from pathlib import Path
from tkinter import messagebox

import config
from ui import theme
from ui.log_table import format_time


def _logs_directory():
    """The folder Save log writes to.

    Run as a script: the logs/ folder in the project root. Run as a packaged
    app (PyInstaller exe): the logs/ folder next to the exe, because the
    program's own files are in a hidden or temporary folder.
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "logs"
    # controls.py is inside ui/, so parents[1] is the project root.
    return Path(__file__).resolve().parents[1] / "logs"


def _spreadsheet_safe(text):
    """Stop a spreadsheet from running a cell that starts like a formula."""
    if text[:1] in ("=", "+", "-", "@"):
        return "'" + text
    return text


class Controls:
    """Connects the footer buttons to the monitor."""

    def __init__(
        self,
        core,
        log_table,
        clear_button,
        pause_button,
        save_button,
        scroll_button,
    ):
        """
        Args:
            core: The MonitorCore instance.
            log_table: The LogTable instance.
            clear_button: The existing Clear button.
            pause_button: The existing Pause button.
            save_button: The existing Save log button.
            scroll_button: The existing Auto-scroll button.
        """
        self.core = core
        self.log_table = log_table

        self.clear_button = clear_button
        self.pause_button = pause_button
        self.save_button = save_button
        self.scroll_button = scroll_button

        self.paused = False

        # Track the rows currently represented in the table.
        # This also prevents duplicate rows when resuming while
        # events are waiting in the UI event queue.
        self._displayed_rows = deque()
        self._displayed_ids = set()

        for row in self.core.get_rows():
            self._remember_row(row)

        # Connect the existing buttons.
        self.clear_button.configure(command=self.clear)
        self.pause_button.configure(command=self.toggle_pause)
        self.save_button.configure(command=self.save_log)
        self.scroll_button.configure(command=self.toggle_auto_scroll)

        self._update_button_labels()

    # ----- button actions -----

    def clear(self):
        """Clear the core log and reset its counters."""
        self.core.clear()

    def toggle_pause(self):
        """Pause or resume the table display."""

        self.paused = not self.paused

        if not self.paused:
            # Reload everything received while the table was paused.
            self._reload_from_core()

        self._update_button_labels()

    def toggle_auto_scroll(self):
        """Turn automatic scrolling on or off."""

        self.log_table.auto_scroll = not self.log_table.auto_scroll

        if self.log_table.auto_scroll:
            # When enabled, immediately show the newest row.
            children = self.log_table.tree.get_children()

            if children:
                self.log_table.tree.see(children[-1])

        self._update_button_labels()

    def save_log(self):
        """Save the current core log as a CSV file in logs/."""

        rows = self.core.get_rows()

        if not rows:
            messagebox.showinfo(
                "Nothing to save",
                "The log is empty, so no file was written.",
                parent=self.clear_button.winfo_toplevel(),
            )
            return

        logs_directory = _logs_directory()

        try:
            logs_directory.mkdir(parents=True, exist_ok=True)

            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            file_path = logs_directory / f"protocol_log_{timestamp}.csv"

            with file_path.open(
                "w",
                newline="",
                encoding="utf-8-sig",
            ) as csv_file:

                writer = csv.writer(csv_file)

                writer.writerow([
                    "Time",
                    "Direction",
                    "Hex",
                    "Text",
                    "Length",
                ])

                for row in rows:
                    writer.writerow([
                        format_time(row.timestamp),
                        row.direction.value,
                        row.hex_text,
                        _spreadsheet_safe(row.text),
                        row.length,
                    ])

        except OSError as error:
            messagebox.showerror(
                "Save log failed",
                f"Could not save the log:\n{error}",
                parent=self.clear_button.winfo_toplevel(),
            )
            return

        messagebox.showinfo(
            "Log saved",
            f"Saved {len(rows)} rows to:\n{file_path}",
            parent=self.clear_button.winfo_toplevel(),
        )

    # ----- events from MonitorCore -----

    def handle_row_event(self, event_name, row):
        """
        Display a row event received from MonitorCore.

        While paused, these events are ignored by the table.
        The core still receives and stores the data.
        """

        if self.paused:
            return

        row_id = id(row)

        if event_name == "row_added":

            # A row may already have been loaded during Resume.
            if row_id in self._displayed_ids:
                return

            self.log_table.add_row(row)
            self._remember_row(row)

        elif event_name == "row_updated":

            # Any open row can grow (one per direction), so look the row up
            # by identity. A row that is not on screen (for example a late
            # event already queued when Resume or Clear ran) is ignored.
            if row_id in self._displayed_ids:
                self.log_table.update_row(row)

    def handle_cleared(self):
        """Clear the displayed table and its row tracking."""

        self.log_table.clear()

        self._displayed_rows.clear()
        self._displayed_ids.clear()

    # ----- helpers -----

    def _reload_from_core(self):
        """Replace the displayed rows with the current core log."""

        rows = self.core.get_rows()

        self.log_table.reload(rows)

        self._displayed_rows.clear()
        self._displayed_ids.clear()

        for row in rows:
            self._remember_row(row)

    def _remember_row(self, row):
        """Remember a displayed row without exceeding the log limit."""

        row_id = id(row)

        if row_id in self._displayed_ids:
            return

        if len(self._displayed_rows) >= config.MAX_LOG_ROWS:
            oldest = self._displayed_rows.popleft()
            self._displayed_ids.discard(id(oldest))

        self._displayed_rows.append(row)
        self._displayed_ids.add(row_id)

    def _update_button_labels(self):
        """Show the current state of the controls."""

        pause_colours = theme.BTN_RESUME if self.paused else theme.BTN_PAUSE
        self.pause_button.configure(
            text="Resume" if self.paused else "Pause",
            fg_color=pause_colours[0],
            hover_color=pause_colours[1],
        )

        scroll_on = self.log_table.auto_scroll
        scroll_colours = theme.BTN_SCROLL_ON if scroll_on else theme.BTN_SCROLL_OFF
        self.scroll_button.configure(
            text="Auto-scroll: On" if scroll_on else "Auto-scroll: Off",
            fg_color=scroll_colours[0],
            hover_color=scroll_colours[1],
        )