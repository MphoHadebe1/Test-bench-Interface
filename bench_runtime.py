"""
bench_runtime.py - Joins the serial threads to the bench, the commands and the CSV files

Purpose:
    Builds the backend pieces and connects them, so the console tool and the
    window both use one object. The serial threads only hand over bytes and
    connection changes; everything else is applied on the thread that calls
    process() (the UI thread in the app), so bench_core needs no locks.

What this file holds:
    - BenchRuntime, which owns:
        monitor      the MonitorCore (raw log, counters, connection state)
        assembler    the FrameAssembler (bytes -> whole messages)
        bench        the BenchCore (component state, events)
        series       the SeriesStore the bench feeds (also bench.series):
                     Throttle sent and RPM received as separate series
        navigator    the Navigator: which screen shows, told about every
                     applied connection message
        commands     the Commands (preview and send with the rules)
        component_log  the ComponentLog (one CSV per component)
        store        the BenchStore: last connected, tests and the previous
                     test of each component are loaded when the runtime is
                     built and saved (at the end of process()) after a test
                     ends or a component connects
      and offers:
        feed_bytes(data)       called by the serial reader thread for each
                               chunk: puts it in the raw log and queues it
        set_sender(function)   the function that sends bytes
                               (Connector.send); until it is set every send
                               is refused
        process()              apply everything queued, then do the timed
                               work (half messages, test timeouts, CSV
                               writes). Call it about every 50 ms.
        send(component, kind, value)
                               send a value through the rules; returns
                               (ok, reason); a refusal also raises a status
                               message
        send_raw(data)         send bytes with no rules (for wiring checks);
                               records them if they form a whole message
        add_status_listener(function)
                               called with one line of text for the user
                               (lines said before the first listener are
                               handed to it when it is added)
        close()                write everything still held to the CSV files

How the pieces are connected:
    serial reader thread -> feed_bytes -> raw log (immediately) and a queue
    watcher / serial threads -> the monitor's connection_state -> the queue
    process() takes the queue in order:
        bytes       -> assembler -> bench.receive / bench.report_malformed
        Connected   -> bench.set_link(True)
        anything else -> bench.set_link(False) and drop a half message
    bench events -> the component log: every link change, every message.
    bench events -> the navigator: every applied connection message, with
        the components it newly connected.

Tests and echo (step 2.10):
    The bench opens a test for every control value sent, closes it when its
    feedback arrives or when REPLY_TIMEOUT_S passes, and marks a received
    copy of the last sent message as an echo. This file only calls
    bench.tick() from process(), and writes the test id and the echo flag
    that the bench puts on each message event into the CSV: the sent row and
    the feedback row of one test carry the same test_id, and an echo row is
    flagged echo.

Threads:
    feed_bytes and the connection hook run on serial or watcher threads and
    only put things on a thread-safe queue. Everything else runs on the
    thread that calls process().

What this file does NOT do:
    It opens no port (main.py's Connector does), draws nothing and holds no
    component state of its own (the bench does).
"""

import queue
import time
from pathlib import Path

import config
import protocol
from bench_core import COMPONENT_CHANGED, MESSAGE_ADDED, TEST_FINISHED, BenchCore
from bench_store import BenchStore
from commands import Commands
from component_log import ComponentLog
from frame_assembler import FrameAssembler, MalformedReport
from models import ConnectionState, Direction, MessageKind
from monitor_core import MonitorCore
from navigator import Navigator
from series_store import SeriesStore


class BenchRuntime:
    """The backend, built and connected."""

    def __init__(self, clock=time.time, data_folder=None, state_file=None):
        """Build the backend.

        Args:
            clock: function returning wall-clock seconds, shared by every
                piece (tests pass a fake one).
            data_folder: where the component CSV files go; default is the
                data folder next to the program.
            state_file: the saved-state JSON file. Default: bench_state.json
                in data_folder when that is given, otherwise
                config.BENCH_STATE_FILE next to the program.
        """
        self._clock = clock
        self._events = queue.Queue()        # from the serial / watcher threads
        self._sender = None
        self._status_listeners = []
        self._status_backlog = []           # said before anyone was listening
        self._newly_connected = None        # set while a connection message is applied
        self._state_dirty = False           # something to save at the end of process()
        self._save_failed = False           # a status line was raised for a failed save

        self.monitor = MonitorCore(clock=clock)
        self.assembler = FrameAssembler(clock=clock)
        self.series = SeriesStore()
        self.bench = BenchCore(clock=clock, series=self.series)
        self.navigator = Navigator(clock=clock)
        self.commands = Commands(self.bench, self._send_bytes, clock=clock)
        self.component_log = ComponentLog(
            data_folder, clock=clock, on_status=self._status)

        if state_file is None and data_folder is not None:
            state_file = Path(data_folder) / Path(config.BENCH_STATE_FILE).name
        self.store = BenchStore(state_file)
        self.restored = self.store.load_into(self.bench)   # before any event is raised
        if self.store.problem:
            self._status(self.store.problem)

        self.monitor.add_listener(self._on_monitor_event)
        self.bench.subscribe(self._on_bench_event)

    # ----- called from the serial and watcher threads -----

    def feed_bytes(self, data):
        """Take a chunk the reader thread just received. Thread-safe."""
        self.monitor.on_bytes(data)
        self._events.put(("bytes", bytes(data)))

    def _on_monitor_event(self, name, data):
        """The monitor's connection state changed (any thread)."""
        if name == "connection_state":
            self._events.put(("connection", data))

    # ----- wiring -----

    def set_sender(self, send_bytes):
        """Set the function that sends bytes: takes bytes, returns (ok, reason)."""
        self._sender = send_bytes

    def add_status_listener(self, listener):
        """Call listener(text) for every status line. UI thread only.

        Lines raised before the first listener was added (for example a CSV
        file that was locked at start) are handed to it first.
        """
        self._status_listeners.append(listener)
        backlog, self._status_backlog = self._status_backlog, []
        for text in backlog:
            listener(text)

    def _status(self, text):
        if not self._status_listeners:
            self._status_backlog.append(text)
            del self._status_backlog[:-20]      # keep the newest 20
            return
        for listener in list(self._status_listeners):
            listener(text)

    def _send_bytes(self, data):
        if self._sender is None:
            return False, "Not connected. Nothing was sent."
        return self._sender(data)

    # ----- the UI-thread step -----

    def process(self):
        """Apply everything the serial threads queued, then do the timed work."""
        while True:
            try:
                item = self._events.get_nowait()
            except queue.Empty:
                break
            if item[0] == "bytes":
                self._deliver(self.assembler.feed(item[1]))
            else:
                self._connection_changed(item[1])

        self._deliver(self.assembler.poll())      # a half message that timed out
        self.bench.tick()                         # tests that ran out of time
        self.component_log.tick()
        self._save_state()                        # if a test ended or a component connected

    def _deliver(self, events):
        for event in events:
            if isinstance(event, MalformedReport):
                self.bench.report_malformed(event)
            else:
                self.bench.receive(event)
                if self._newly_connected is not None:
                    newly, self._newly_connected = self._newly_connected, None
                    self.navigator.connection(newly)

    def _connection_changed(self, state):
        if state == ConnectionState.CONNECTED:
            self.bench.set_link(True)
            return
        self.bench.set_link(False)              # also ends pending tests as no reply
        self._deliver(self.assembler.reset())

    # ----- sending -----

    def send(self, component, kind, value):
        """Send a control value through the rules.

        Args:
            component: a Component.
            kind: an InfoKind (for example THROTTLE).
            value: the number to send.

        Returns:
            (True, "") or (False, reason). A refusal also raises a status line.
        """
        ok, reason = self.commands.send_value(component, kind, value)
        if not ok:
            self._status(f"Send refused: {reason}")
            return False, reason
        return True, ""

    def send_raw(self, data):
        """Send bytes with none of the sending rules (for wiring checks).

        The bytes are recorded as a sent message if they form exactly one
        whole message.

        Returns:
            (True, "") or (False, reason). A refusal also raises a status line.
        """
        ok, reason = self._send_bytes(bytes(data))
        if not ok:
            self._status(f"Send refused: {reason}")
            return False, reason
        try:
            message = protocol.decode(bytes(data), direction=Direction.TO_CONVERTER,
                                      time=self._clock())
        except ValueError:
            self._status(f"Sent {len(data)} byte(s) that are not one whole "
                         "message: they are in the raw log only.")
            return True, ""
        self.bench.record_sent(message)
        return True, ""

    # ----- saved state (step 2.13) -----

    def _save_state(self):
        """Write bench_state.json if a test ended or a component connected.

        Done once at the end of process(), so a burst of finished tests is
        one write, not hundreds. A failed save raises ONE status line until
        a save works again, and the app carries on.
        """
        if not self._state_dirty:
            return
        self._state_dirty = False
        ok, reason = self.store.save(self.bench)
        if ok:
            self._save_failed = False
        elif not self._save_failed:
            self._save_failed = True
            self._status(reason)

    # ----- bench events -> the component log -----

    def _on_bench_event(self, event):
        if event.kind == TEST_FINISHED:
            self._state_dirty = True
        elif event.kind == COMPONENT_CHANGED:
            self.component_log.log_link(
                event.component, event.data["old"], event.data["new"],
                when=event.time, message=event.message)
        elif event.kind == MESSAGE_ADDED:
            message = event.message
            if message.kind == MessageKind.CONNECTION:
                if event.data.get("applied"):
                    self._state_dirty = True      # last connected changed
                # Told to the navigator once the bench has finished raising
                # this message's events (see _deliver), so a screen change
                # is never reported before the message that caused it.
                if "newly_connected" in event.data:
                    self._newly_connected = list(event.data["newly_connected"])
            elif event.component is not None:
                self._log_message(event)

    def _log_message(self, event):
        message = event.message
        warning = (message.direction == Direction.TO_PC
                   and message.kind == MessageKind.DATA
                   and message.checksum_ok
                   and not message.echo
                   and not event.data.get("applied", True))     # the bench did not apply it
        self.component_log.log_message(
            message, test_id=event.data.get("test_id"), warning=warning)

    # ----- shutdown -----

    def close(self):
        """Write everything still held to the CSV files and the saved state."""
        self.process()
        self._save_state()
        self.component_log.close()