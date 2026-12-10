"""
component_log.py - One CSV file per component, written as data arrives

Purpose:
    Keeps a permanent record of everything that happens to each component:
    every message sent to it or received from it, and every change of its
    link code. Each component has its own file, so the ESC/Motor's data is
    never mixed with the GPS's. STRUCTURE.md section 11.9 is the spec.

What this file holds:
    - ComponentLog, built with:
        folder     where the four files live. Default: config.COMPONENT_DATA_FOLDER,
                   next to the program (next to the exe when packaged).
        clock      function returning the time in seconds (tests pass a fake one)
        on_status  function taking one line of text, called when a file cannot
                   be written (the runtime turns it into a status_message)
        opener     function used to open files, default open (tests pass one
                   that simulates a file locked by Excel)
      with:
        log_message(message, test_id=None, warning=False)
            One data message, sent or received, under its component. A bad
            checksum or an echo is written too, and flagged. warning=True
            marks a message that was NOT applied (for example data from a
            component whose link does not let the PC receive). Connection
            messages are not filed here: they belong to no single component
            and arrive as link changes. Returns True if a row was kept.
        log_link(component, old, new, when=None, message=None)
            One link row, only if the code really changed (old != new).
            Returns True if a row was kept.
        tick()    call about every 50 ms: writes what is due
        flush()   write everything held, now
        close()   flush and stop; rows that still cannot be written are dropped
        path(component), held(component), dropped(component), is_blocked(component)
    - COLUMNS: the header of every file.

Columns:
    session, time, direction, type, information, value, raw_hex,
    checksum_ok, echo, test_id
    - session: when this run of the app started, so runs can be told apart
    - time: date and time to the millisecond
    - direction: To PC or To micro (blank for a link row)
    - type: data, link or warning
    - information: RPM, Throttle ... or the word link
    - value: the number, or the two-bit link code for a link row (e.g. 11)
    - raw_hex: the message bytes; blank for a link row with no message
    - checksum_ok, echo: yes or no (blank for a link row with no message)
    - test_id: the test a sent value and its feedback belong to, so they can
      be joined; blank when there is none

Rules it follows:
    - Files are appended, never rewritten. The header is written once: when
      the file is new or empty. Starting again on the same files adds rows
      under the old ones, with a new session.
    - All four files are created with their header when the log starts.
    - Rows are held in memory and written when the oldest held row of a file
      has waited COMPONENT_CSV_FLUSH_S, and on close(). A crash loses about
      a second at most. Each write is one write call, so a failed write does
      not leave half a batch to be written twice.
    - A file that cannot be written (Excel locks an open CSV on Windows) never
      stops the app: its rows are kept in order, ONE status message is raised
      for the episode, and the write is retried every COMPONENT_CSV_FLUSH_S.
      When the lock is released all held rows are written, oldest first.
    - At most COMPONENT_CSV_BUFFER_MAX rows are held per file. Past that the
      oldest are dropped and counted (dropped(component)).

Threads:
    UI thread only, like bench_core. It needs no locks.

What this file does NOT do:
    It does not decide what is worth logging, decode bytes or keep component
    state. The runtime calls it from bench events. It does not write the raw
    log (the Save log button) or bench_state.json.
"""

import csv
import io
import sys
import time
from collections import deque
from datetime import datetime
from pathlib import Path

import components
import config
from models import Component, MessageKind

COLUMNS = ["session", "time", "direction", "type", "information", "value",
           "raw_hex", "checksum_ok", "echo", "test_id"]


def _default_folder():
    """The data folder: next to the program, or next to the exe when packaged."""
    if getattr(sys, "frozen", False):
        base = Path(sys.executable).resolve().parent
    else:
        base = Path(__file__).resolve().parent
    return base / config.COMPONENT_DATA_FOLDER


def format_time(timestamp):
    """Return date and time to the millisecond, e.g. '2026-12-03 14:03:07.042'."""
    moment = datetime.fromtimestamp(timestamp)
    return f"{moment:%Y-%m-%d %H:%M:%S}.{moment.microsecond // 1000:03d}"


def _hex(raw):
    return " ".join(f"{b:02X}" for b in raw)


def _yes_no(flag):
    return "yes" if flag else "no"


class ComponentLog:
    """Four CSV files, one per component, with the rules above."""

    def __init__(self, folder=None, clock=time.time, on_status=None, opener=open):
        """Create the folder and the four files, then be ready to log.

        Args:
            folder: where the files go (str or Path). Default: the data folder.
            clock: function returning the current time in seconds.
            on_status: function taking one line of text for the user.
            opener: function like open(), used for every file write.
        """
        self._folder = Path(folder) if folder is not None else _default_folder()
        self._clock = clock
        self._on_status = on_status
        self._opener = opener
        self._closed = False
        self._session = format_time(clock())

        self._pending = {c: deque() for c in Component}   # rows held, oldest first
        self._due = {c: None for c in Component}          # when to try writing next
        self._blocked = {c: False for c in Component}     # a status message was raised
        self._dropped = {c: 0 for c in Component}

        for component in Component:     # make every file now, with its header
            self._attempt(component)

    # ----- reading state -----

    def path(self, component):
        """The CSV file of this component."""
        return self._folder / components.csv_name(component)

    def held(self, component):
        """How many rows are waiting in memory to be written."""
        return len(self._pending[component])

    def dropped(self, component):
        """How many rows were dropped because the file could not be written."""
        return self._dropped[component]

    def is_blocked(self, component):
        """True while the last write to this file failed."""
        return self._blocked[component]

    # ----- logging -----

    def log_message(self, message, test_id=None, warning=False):
        """Keep one data message under its component's file.

        Args:
            message: a Message. Only data messages with a component are filed.
            test_id: the id of the test this message belongs to, if any.
            warning: True when the message was not applied to the state.

        Returns:
            True if a row was kept, False if the message is not filed here.
        """
        if (self._closed or message.kind != MessageKind.DATA
                or message.component is None):
            return False
        when = message.time if message.time else self._clock()
        row = [
            self._session,
            format_time(when),
            message.direction.value if message.direction is not None else "",
            "warning" if warning else "data",
            message.info.value if message.info is not None else "",
            "" if message.value is None else str(message.value),
            _hex(message.raw),
            _yes_no(message.checksum_ok),
            _yes_no(message.echo),
            "" if test_id is None else str(test_id),
        ]
        self._add(message.component, row)
        return True

    def log_link(self, component, old, new, when=None, message=None):
        """Keep one link row, but only if the link code changed.

        Args:
            component: the Component whose code changed.
            old: its link code before (a LinkCode).
            new: its link code now (a LinkCode).
            when: the time of the change; default is now.
            message: the connection message that caused it, if any.

        Returns:
            True if a row was kept, False if old and new are the same.
        """
        if self._closed or old == new:
            return False
        row = [
            self._session,
            format_time(when if when else self._clock()),
            "",
            "link",
            "link",
            new.bits,
            _hex(message.raw) if message is not None else "",
            _yes_no(message.checksum_ok) if message is not None else "",
            _yes_no(message.echo) if message is not None else "",
            "",
        ]
        self._add(component, row)
        return True

    # ----- writing -----

    def tick(self):
        """Write what is due. Call about every 50 ms."""
        if self._closed:
            return
        now = self._clock()
        for component in Component:
            due = self._due[component]
            if due is not None and now >= due:
                self._attempt(component)

    def flush(self):
        """Try to write every held row now."""
        for component in Component:
            if self._pending[component] or self._due[component] is not None:
                self._attempt(component)

    def close(self):
        """Write everything held and stop. Rows that still fail are dropped."""
        if self._closed:
            return
        self.flush()
        for component in Component:
            pending = self._pending[component]
            self._dropped[component] += len(pending)
            pending.clear()
            self._due[component] = None
        self._closed = True

    # ----- helpers -----

    def _add(self, component, row):
        pending = self._pending[component]
        pending.append(row)
        while len(pending) > config.COMPONENT_CSV_BUFFER_MAX:
            pending.popleft()
            self._dropped[component] += 1
        if self._due[component] is None:
            self._due[component] = self._clock() + config.COMPONENT_CSV_FLUSH_S

    def _attempt(self, component):
        """Write the header (if the file is new or empty) and every held row.

        Returns True when everything was written, False when the file could
        not be written (the rows stay held and a retry is scheduled).
        """
        path = self.path(component)
        pending = self._pending[component]
        count = len(pending)
        try:
            self._folder.mkdir(parents=True, exist_ok=True)
            needs_header = (not path.exists()) or path.stat().st_size == 0
            text = self._format(pending, needs_header)
            if text:
                with self._opener(path, "a", newline="", encoding="utf-8") as handle:
                    handle.write(text)
        except OSError as error:
            self._due[component] = self._clock() + config.COMPONENT_CSV_FLUSH_S
            self._report_blocked(component, error)
            return False

        for _ in range(count):
            pending.popleft()
        self._due[component] = None
        self._blocked[component] = False
        return True

    @staticmethod
    def _format(rows, with_header):
        """The text to append: the header if needed, then the rows."""
        if not rows and not with_header:
            return ""
        buffer = io.StringIO(newline="")
        writer = csv.writer(buffer)
        if with_header:
            writer.writerow(COLUMNS)
        writer.writerows(rows)
        return buffer.getvalue()

    def _report_blocked(self, component, error):
        """Raise ONE status message per episode of a file that cannot be written."""
        if self._blocked[component]:
            return
        self._blocked[component] = True
        name = components.csv_name(component)
        if isinstance(error, PermissionError):
            text = (f"{name} is open in another program. Close it: the rows "
                    "are held and will be written when it is free.")
        else:
            text = f"{name} cannot be written ({error}). The rows are held."
        if self._on_status is not None:
            self._on_status(text)