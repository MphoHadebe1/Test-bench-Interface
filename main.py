"""
main.py - Starts the protocol monitor

Purpose:
    The one file you run to open the app:
        python main.py            with the real converter
        python main.py --fake     with the fake micro, no hardware needed

What it does (Steps 9, 2.6 and 3.1):
    Builds the BenchRuntime (the whole backend) and the window, starts the
    port watcher (or, with --fake, the fake micro), and connects the pieces:
        port appeared  -> core: Detected -> open the port -> core: Connected
        bytes received -> runtime.feed_bytes(data)     (reader thread:
                          raw log now, bench on the UI thread)
        bytes sent     -> core.on_bytes(data, To micro) then the writer queue
        port lost      -> core: Error -> core: Disconnected
                          (a failed or timed-out write counts as a lost port)
    The window calls runtime.process() every 50 ms and only reads from the
    backend; it never opens a port. Closing the window stops the watcher,
    closes the port and flushes the CSV files and the saved state.

What this file holds:
    - Connector: the small piece of glue that opens and closes the
      SerialLink in response to watcher events, and reports every change
      to the core. It holds the open link so it can be closed; it keeps no
      app state (the core owns all of that).
        send(data)   records the bytes in the raw log as a To micro row
                     FIRST, then queues them for the writer thread. Returns
                     (ok, reason). It refuses, and records nothing, when the
                     link is not Connected or the send queue is full.

Threads:
    Connector methods run on the watcher thread or the serial threads, and
    send() runs on the caller's thread (the UI thread). They only call core
    methods, which are thread-safe, and link methods, which are too. They
    never touch the window.

What this file does NOT do:
    It holds no settings and draws nothing. It does not check link codes,
    component profiles or value ranges: commands.py does that (step 2.7)
    before it calls send().
"""

import argparse
import threading
import time
from types import SimpleNamespace

import config
from bench_runtime import BenchRuntime
from models import ConnectionState, Direction
from monitor_core import MonitorCore
from port_watcher import DETECTED, PortWatcher
from serial_link import PortOpenError, SerialLink


class Connector:
    """Opens the port when the converter appears and reports the result."""

    def __init__(self, core, link_factory=SerialLink, on_bytes=None):
        """Create a connector.

        Args:
            core: the MonitorCore that is told about every change.
            link_factory: function taking a port name and returning a
                SerialLink. Tests pass one that builds a link over a fake
                port.
            on_bytes: function taking each chunk of received bytes, called on
                the reader thread. Default: core.on_bytes (the raw log only).
                bench_runtime passes its own, which also queues the bytes for
                the bench.
        """
        self._core = core
        self._link_factory = link_factory
        self._on_bytes = on_bytes if on_bytes is not None else core.on_bytes
        self._link = None
        self._state_lock = threading.Lock()     # guards self._link
        self._teardown_lock = threading.Lock()  # one loss is shown at a time
        self._closing = False

    # ----- events from the watcher -----

    def on_port_event(self, event, port):
        """Handle a watcher event. Runs on the watcher thread.

        Args:
            event: DETECTED or LOST from port_watcher.
            port: the ConverterPort the event is about.
        """
        if event == DETECTED:
            self._connect(port)
        else:
            self._lost(None)

    # ----- connect -----

    def _connect(self, port):
        core = self._core
        with self._state_lock:
            if self._closing or self._link is not None:
                return

        core.set_connection(
            ConnectionState.DETECTED, port.port_name, port.device_name)
        time.sleep(config.STATUS_HOLD_S)    # long enough to be seen

        link = self._link_factory(port.port_name)
        try:
            link.open()
        except PortOpenError as error:
            # Step 2.15 puts this text on screen and retries; for now it
            # goes to the terminal.
            print(error)
            core.set_connection(ConnectionState.ERROR)
            return

        with self._state_lock:
            if self._closing:
                link.stop()
                return
            self._link = link

        # Connected is announced before reading starts, so no received byte
        # can be seen before the app knows the link is up.
        core.set_connection(ConnectionState.CONNECTED)
        link.start(self._on_bytes, lambda reason: self._lost(link, reason))

    # ----- sending -----

    def send(self, data):
        """Send bytes to the micro. Returns at once; the writer thread writes.

        The bytes are recorded in the raw log as a To micro row first and
        only then queued, so a fast reply can never appear above the message
        that caused it.

        Args:
            data: the bytes to send.

        Returns:
            (True, "") when the bytes were recorded and queued, or
            (False, reason) when the send was refused. A refused send
            records nothing and writes nothing.
        """
        with self._state_lock:
            link = self._link
        if (link is None
                or self._core.connection_state != ConnectionState.CONNECTED):
            return False, "Not connected. Nothing was sent."
        return link.write(
            data,
            before_queue=lambda sent: self._core.on_bytes(
                sent, Direction.TO_CONVERTER))

    # ----- loss -----

    def _lost(self, link, reason=None):
        """The port went away.

        Args:
            link: the SerialLink that reported the loss, or None when the
                watcher reports it. Ignored if that link was already handled.
            reason: text from the serial link (not shown yet).
        """
        core = self._core
        with self._state_lock:
            current = self._link
            if link is not None and current is not link:
                return          # already handled by the other path
            self._link = None

        if current is not None:
            current.stop()      # safe from the reader or writer thread itself

        with self._teardown_lock:
            if self._closing:
                return
            if current is not None:
                core.set_connection(ConnectionState.ERROR)
                time.sleep(config.STATUS_HOLD_S)
            core.set_connection(ConnectionState.DISCONNECTED)

    # ----- shutdown -----

    def shutdown(self):
        """Close the port when the window closes. Shows nothing."""
        with self._state_lock:
            self._closing = True
            link, self._link = self._link, None
        if link is not None:
            link.stop()


def main(argv=None):
    """Open the window and keep it open until it is closed."""
    parser = argparse.ArgumentParser(prog="main.py")
    parser.add_argument("--fake", action="store_true",
                        help="run against the fake micro, with no hardware")
    args = parser.parse_args(argv)

    # Imported here so the Connector can be tested without a display.
    from ui.app_window import AppWindow

    link_factory = SerialLink
    if args.fake:
        from tests.fake_microcontroller import FakeMicrocontroller
        micro = FakeMicrocontroller()

        def link_factory(name):
            return SerialLink(name, serial_factory=lambda n, **kw: micro)

    runtime = BenchRuntime()
    connector = Connector(runtime.monitor, link_factory=link_factory,
                          on_bytes=runtime.feed_bytes)
    runtime.set_sender(connector.send)
    window = AppWindow(runtime)
    watcher = None if args.fake else PortWatcher()

    def on_close():
        if watcher is not None:
            watcher.stop()
        connector.shutdown()
        runtime.close()                 # flush the CSV files and the state
        window.destroy()

    window.protocol("WM_DELETE_WINDOW", on_close)
    if args.fake:
        found = SimpleNamespace(port_name="FAKE", device_name="Fake micro")
        threading.Thread(target=connector.on_port_event,
                         args=(DETECTED, found), daemon=True).start()
    else:
        watcher.start(connector.on_port_event)

    window.mainloop()


if __name__ == "__main__":
    main()