"""
monitor_core.py - The brain of the protocol monitor

Purpose:
    The only place that stores the app's state. It receives chunks of bytes,
    decides what they mean (Idle, Active, Timeout), tags their direction,
    groups chunks into log rows and keeps the counters. Every other file
    asks this one; none of them keeps its own copy of the state.

What this file holds:
    - MonitorCore, with:
        on_bytes(data, direction)  a chunk arrived (default direction: To PC)
        tick()                     call about every 100 ms; moves the
                                   communication state to Idle or Timeout
                                   when the link goes quiet
        set_connection(...)        records Detected / Connected / Error /
                                   Disconnected plus the port and device name
        get_rows()                 the log rows, oldest first (a row is
                                   identified by the row object itself;
                                   "row_updated" can be for any open row,
                                   not only the newest)
        clear()                    empties the log and resets the counters
        add_listener(fn)           fn(event, data) is called on changes:
                                   "row_added", "row_updated", "comm_state",
                                   "connection_state", "cleared"
    - Attributes: connection_state, comm_state, port_name, device_name,
      last_direction, counters

Rules it follows:
    - Before any bytes the communication state is Idle.
    - A chunk makes the state Active and counts the bytes.
    - Silence of IDLE_LIMIT_S gives Idle; silence of TIMEOUT_S gives Timeout.
    - One row is kept open per direction. A chunk joins the open row of its
      own direction when it comes less than MESSAGE_GAP_S after the last
      chunk of that direction; otherwise it starts a new row. Chunks of the
      other direction in between do not break the row.
    - The last time seen is recorded separately for each direction.
    - A row never grows past MAX_ROW_BYTES, so a non-stop stream still
      produces separate rows.
    - The log keeps at most MAX_LOG_ROWS rows; the oldest are dropped.

Threads:
    on_bytes is safe to call from the serial reading thread. Listeners are
    called on the thread that made the change, so the UI must hand events
    over to its own thread before touching the screen.

What this file does NOT do:
    It reads no port and draws nothing. It uses the clock it is given, so
    tests can run without waiting.
"""

import threading
import time
from collections import deque

import config
from formatter import format_bytes
from models import CommState, ConnectionState, Counters, Direction, MessageRecord

# A row is closed once it reaches this many bytes, even if bytes keep coming.
MAX_ROW_BYTES = 512


class MonitorCore:
    """Holds the monitor's state and applies the rules above."""

    def __init__(self, clock=time.time):
        """Create an empty monitor.

        Args:
            clock: function returning the current time in seconds. Tests
                pass a fake clock so they do not have to wait.
        """
        self._clock = clock
        self._lock = threading.RLock()
        self._listeners = []
        self._rows = deque(maxlen=config.MAX_LOG_ROWS)
        self._open_rows = {}        # Direction -> the row still allowed to grow

        self.connection_state = ConnectionState.DISCONNECTED
        self.comm_state = CommState.IDLE
        self.port_name = None
        self.device_name = None
        self.last_direction = None
        self.counters = Counters()

    # ----- listeners -----

    def add_listener(self, callback):
        """Register a function to be told about changes.

        Args:
            callback: function taking (event_name, data).
        """
        self._listeners.append(callback)

    def _emit(self, events):
        for name, data in events:
            for callback in list(self._listeners):
                callback(name, data)

    # ----- connection -----

    def set_connection(self, state, port_name=None, device_name=None):
        """Record the connection state.

        Args:
            state: a ConnectionState value.
            port_name: e.g. "COM3". Kept as given; cleared on Disconnected.
            device_name: e.g. "FT232R". Kept as given; cleared on Disconnected.
        """
        events = []
        with self._lock:
            if port_name is not None:
                self.port_name = port_name
            if device_name is not None:
                self.device_name = device_name
            if state == ConnectionState.DISCONNECTED:
                self.port_name = None
                self.device_name = None
            if state != self.connection_state:
                self.connection_state = state
                events.append(("connection_state", state))
        self._emit(events)

    # ----- data -----

    def on_bytes(self, data, direction=Direction.TO_PC):
        """Handle one chunk of bytes.

        Args:
            data: the bytes that arrived.
            direction: a Direction value; defaults to To PC.
        """
        if not data:
            return
        events = []
        with self._lock:
            now = self._clock()
            row = self._open_rows.get(direction)
            last_time = self._last_time(direction)

            joins_open_row = (
                row is not None
                and last_time is not None
                and now - last_time < config.MESSAGE_GAP_S
                and row.length + len(data) <= MAX_ROW_BYTES
            )

            if joins_open_row:
                row.raw = row.raw + bytes(data)
                row.hex_text, row.text = format_bytes(row.raw)
                row.length = len(row.raw)
                events.append(("row_updated", row))
            else:
                hex_text, text = format_bytes(data)
                row = MessageRecord(now, direction, bytes(data),
                                    hex_text, text, len(data))
                self._rows.append(row)
                self._open_rows[direction] = row
                self._count_message(direction)
                events.append(("row_added", row))

            self._count_bytes(direction, len(data))
            self._set_last_time(direction, now)
            self.last_direction = direction
            events += self._set_comm(CommState.ACTIVE)
        self._emit(events)

    def tick(self):
        """Check the silence timers. Call this about every 100 ms."""
        events = []
        with self._lock:
            last_time = self.counters.last_data_time
            if last_time is None:
                return
            silence = self._clock() - last_time
            if silence >= config.TIMEOUT_S:
                new_state = CommState.TIMEOUT
            elif silence >= config.IDLE_LIMIT_S:
                new_state = CommState.IDLE
            else:
                new_state = CommState.ACTIVE
            events = self._set_comm(new_state)
        self._emit(events)

    # ----- log -----

    def get_rows(self):
        """Return the log rows, oldest first, as a new list."""
        with self._lock:
            return list(self._rows)

    def clear(self):
        """Empty the log and reset the counters. The connection is untouched."""
        events = [("cleared", None)]
        with self._lock:
            self._rows.clear()
            self._open_rows.clear()
            self.counters.reset()
            self.last_direction = None
            events += self._set_comm(CommState.IDLE)
        self._emit(events)

    # ----- helpers -----

    def _last_time(self, direction):
        """When a chunk of this direction was last seen (None if never)."""
        if direction == Direction.TO_PC:
            return self.counters.last_to_pc_time
        if direction == Direction.TO_CONVERTER:
            return self.counters.last_to_micro_time
        times = [t for t in (self.counters.last_to_pc_time,
                             self.counters.last_to_micro_time) if t is not None]
        return max(times) if times else None

    def _set_last_time(self, direction, now):
        if direction in (Direction.TO_PC, Direction.BOTH):
            self.counters.last_to_pc_time = now
        if direction in (Direction.TO_CONVERTER, Direction.BOTH):
            self.counters.last_to_micro_time = now

    def _set_comm(self, state):
        if state != self.comm_state:
            self.comm_state = state
            return [("comm_state", state)]
        return []

    def _count_bytes(self, direction, n):
        if direction in (Direction.TO_PC, Direction.BOTH):
            self.counters.bytes_to_pc += n
        if direction in (Direction.TO_CONVERTER, Direction.BOTH):
            self.counters.bytes_to_converter += n

    def _count_message(self, direction):
        if direction in (Direction.TO_PC, Direction.BOTH):
            self.counters.messages_to_pc += 1
        if direction in (Direction.TO_CONVERTER, Direction.BOTH):
            self.counters.messages_to_converter += 1