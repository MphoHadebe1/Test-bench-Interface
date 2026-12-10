"""
serial_link.py - Opens the converter's COM port, reads raw bytes and writes raw bytes

Purpose:
    The only file that touches the COM port. It opens the port found by
    port_watcher, reads whatever bytes arrive on a background thread and
    reports them exactly as received. Since step 2.6 it also writes: bytes
    handed to write() wait in a queue and a second background thread, the
    writer, sends them. It reports when the port is lost, whether the loss
    was found by the reader or by the writer.

What this file holds:
    - SerialLink, with:
        open()                  opens the port using the settings in config.py
        start(on_bytes, on_lost) starts the reader thread and the writer
                                 thread;
                                 on_bytes(data) gets each chunk of raw bytes,
                                 on_lost(reason) is called ONCE if the port
                                 disappears (cable pulled, converter reset)
                                 or a write fails or times out
        write(data, before_queue=None)
                                 puts bytes on the send queue and returns
                                 at once with (ok, reason). Nothing is
                                 written on this call. before_queue(data),
                                 if given, is called after every refusal
                                 check has passed and just before the bytes
                                 are queued; main.py uses it to record the
                                 sent bytes in the raw log BEFORE the writer
                                 can send them, so a fast reply can never
                                 appear above the message that caused it.
        stop()                  stops both threads, drops what is still
                                 queued and closes the port
        is_open, port_name      current state
        pending                 how many writes are waiting in the queue
    - Errors: PortBusyError (another program has the port) and
      PortOpenError (any other reason the port could not be opened)

Rules it follows:
    - write() never blocks on the port. A slow or stuck write only holds up
      the writer thread; reading carries on.
    - write() REFUSES (returns False and a reason, writes nothing) when the
      port is not open, the link is not started, the link was lost, there is
      nothing to send, or the queue already holds SEND_QUEUE_MAX writes.
    - The port is opened with write_timeout = WRITE_TIMEOUT_S. A write that
      raises an error, times out or is only partly written is a lost port:
      the queue is cleared, the port is closed, on_lost is called once, and
      every later write() is refused.
    - Bytes are written in the order write() accepted them.
    - on_lost is called at most once per open(), and never after stop().

Threads:
    Reader thread: reads and calls on_bytes. Writer thread: takes bytes from
    the queue and writes them. Both only move bytes. write() runs on the
    caller's thread (the UI thread in the app) and holds a short lock so a
    loss and a send cannot cross: after a loss is reported nothing new can
    be queued. on_bytes and on_lost run on the thread that found the news.

How to run it on its own (converter plugged in, from the protocol_monitor folder):
    python serial_link.py
    Prints the port and settings, then every chunk of bytes it receives.
    Press Ctrl+C to stop. Unplugging the cable prints "Port lost" and exits.

    Optional self-test with no second device: connect the converter's TX
    pin to its RX pin with a jumper wire, then run
        python serial_link.py --loopback
    It sends "Hello" once a second and you should see it come back.

What this file does NOT do:
    It does not format bytes, decode messages, decide Idle or Active, check
    link codes or draw anything. monitor_core, protocol and commands do that
    with what this file hands over. Whether a send is ALLOWED is not decided
    here; only whether it can be written.
"""

import queue
import sys
import threading

import serial

import config
from port_watcher import PortWatcher

# How long one read waits for data. Short, so stop() reacts quickly.
READ_TIMEOUT_S = 0.1

# How long the writer waits for something to send before it checks stop().
WRITER_POLL_S = 0.1


class PortOpenError(Exception):
    """The port could not be opened."""


class PortBusyError(PortOpenError):
    """The port exists but another program is already using it."""


def _default_factory(port_name, **settings):
    """Create the real pyserial port. Tests pass a fake in its place."""
    return serial.Serial(port=port_name, **settings)


def _looks_busy(message):
    """Return True if an open error means another program holds the port."""
    text = message.lower()
    hints = ("access is denied", "permissionerror", "permission denied",
             "busy", "errno 16", "errno 13")
    return any(hint in text for hint in hints)


class SerialLink:
    """One open COM port, the thread that reads it and the thread that writes it."""

    def __init__(self, port_name, serial_factory=None):
        """Prepare a link. Nothing is opened until open() is called.

        Args:
            port_name: the COM port, e.g. "COM3".
            serial_factory: function that creates the port object. Defaults
                to pyserial; tests pass a fake one.
        """
        self.port_name = port_name
        self._factory = serial_factory or _default_factory
        self._serial = None
        self._stop = threading.Event()
        self._thread = None             # the reader
        self._writer = None             # the writer
        self._outbox = queue.Queue(maxsize=config.SEND_QUEUE_MAX)
        self._send_lock = threading.Lock()   # guards "queue a write" vs "report a loss"
        self._lost_reported = False

    @property
    def is_open(self):
        """True while the port is open."""
        return self._serial is not None

    @property
    def pending(self):
        """How many writes are waiting in the send queue."""
        return self._outbox.qsize()

    def open(self):
        """Open the port with the settings from config.py.

        Raises:
            PortBusyError: another program is using the port.
            PortOpenError: the port could not be opened for another reason.
        """
        if self._serial is not None:
            return
        try:
            self._serial = self._factory(
                self.port_name,
                baudrate=config.BAUD_RATE,
                bytesize=config.DATA_BITS,
                parity=config.PARITY,
                stopbits=config.STOP_BITS,
                timeout=READ_TIMEOUT_S,
                write_timeout=config.WRITE_TIMEOUT_S,
            )
        except serial.SerialException as error:
            if _looks_busy(str(error)):
                raise PortBusyError(
                    f"{self.port_name} is busy. Another program is using it; "
                    "close that program and try again.") from error
            raise PortOpenError(
                f"Could not open {self.port_name}: {error}") from error
        except (OSError, ValueError) as error:
            raise PortOpenError(
                f"Could not open {self.port_name}: {error}") from error
        with self._send_lock:
            self._lost_reported = False
            self._clear_outbox()

    def start(self, on_bytes, on_lost):
        """Start reading and writing on background threads.

        Args:
            on_bytes: function taking one bytes chunk, called for each read.
            on_lost: function taking a reason string, called once if the
                port disappears or a write fails. Not called after stop().

        Raises:
            RuntimeError: open() has not been called.
        """
        if self._serial is None:
            raise RuntimeError("Call open() before start().")
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        port = self._serial
        self._thread = threading.Thread(
            target=self._read_loop, args=(port, on_bytes, on_lost), daemon=True)
        self._writer = threading.Thread(
            target=self._write_loop, args=(port, on_lost), daemon=True)
        self._thread.start()
        self._writer.start()

    # ----- reading -----

    def _read_loop(self, port, on_bytes, on_lost):
        reason = None
        while not self._stop.is_set() and not self._lost_reported:
            try:
                data = port.read(port.in_waiting or 1)
            except (serial.SerialException, OSError) as error:
                reason = str(error) or error.__class__.__name__
                break
            if data:
                on_bytes(data)
        if reason is not None:
            self._report_lost(reason, on_lost)

    # ----- writing -----

    def write(self, data, before_queue=None):
        """Queue bytes for the writer thread. Returns at once.

        Args:
            data: the bytes to send.
            before_queue: optional function taking the bytes. Called only if
                the send is accepted, just before the bytes go on the queue.

        Returns:
            (True, "") when the bytes are queued, or (False, reason) when
            the send is refused. A refused send writes nothing and does not
            call before_queue.
        """
        data = bytes(data)
        if not data:
            return False, "Nothing to send."
        with self._send_lock:
            if self._lost_reported:
                return False, "The port was lost. Nothing was sent."
            if self._serial is None or self._stop.is_set():
                return False, "The port is not open. Nothing was sent."
            if self._writer is None or not self._writer.is_alive():
                return False, "The link is not started. Nothing was sent."
            if self._outbox.full():
                return False, (f"The send queue is full "
                               f"({config.SEND_QUEUE_MAX} waiting). "
                               "Nothing was sent.")
            if before_queue is not None:
                before_queue(data)
            try:
                self._outbox.put_nowait(data)
            except queue.Full:      # cannot happen: only this method adds
                return False, "The send queue is full. Nothing was sent."
        return True, ""

    def _write_loop(self, port, on_lost):
        while not self._stop.is_set() and not self._lost_reported:
            try:
                data = self._outbox.get(timeout=WRITER_POLL_S)
            except queue.Empty:
                continue
            try:
                written = port.write(data)
            except (serial.SerialException, OSError) as error:
                reason = str(error) or error.__class__.__name__
                self._report_lost(f"Write failed: {reason}", on_lost)
                return
            if isinstance(written, int) and written < len(data):
                self._report_lost(
                    f"Write timed out: {written} of {len(data)} bytes written",
                    on_lost)
                return

    # ----- loss and shutdown -----

    def _report_lost(self, reason, on_lost):
        """Handle a lost port found by the reader or the writer. Once only."""
        with self._send_lock:
            if self._stop.is_set() or self._lost_reported:
                return
            self._lost_reported = True
            self._clear_outbox()
        self._close_port()
        on_lost(reason)

    def stop(self):
        """Stop both threads, drop queued writes and close the port.

        Safe to call more than once, and from the reader or writer thread.
        """
        self._stop.set()
        me = threading.current_thread()
        for thread in (self._thread, self._writer):
            if thread is not None and thread is not me:
                thread.join(timeout=2)
        self._close_port()
        with self._send_lock:
            self._clear_outbox()

    def _clear_outbox(self):
        try:
            while True:
                self._outbox.get_nowait()
        except queue.Empty:
            pass

    def _close_port(self):
        port, self._serial = self._serial, None
        if port is not None:
            try:
                port.close()
            except (serial.SerialException, OSError):
                pass    # already gone; nothing left to close


def main():
    """Open the converter's port and print every chunk of bytes received."""
    loopback = "--loopback" in sys.argv

    watcher = PortWatcher()
    watcher.poll()
    found = watcher.current
    if found is None:
        print("No converter found. Plug it in and run this again.")
        return

    link = SerialLink(found.port_name)
    try:
        link.open()
    except PortBusyError as error:
        print(f"Port busy: {error}")
        return
    except PortOpenError as error:
        print(error)
        return

    print(f"Port opened: {found.port_name} ({found.device_name}) "
          f"{config.settings_label()}")

    lost = threading.Event()

    def on_bytes(data):
        print(f"Received {len(data)} byte(s): {data!r}")

    def on_lost(reason):
        print(f"Port lost: {reason}")
        lost.set()

    link.start(on_bytes, on_lost)
    print("Reading... press Ctrl+C to stop."
          + (" Sending Hello once a second (--loopback)." if loopback else ""))

    try:
        while not lost.wait(1.0):
            if loopback:
                ok, reason = link.write(b"Hello")
                if not ok and not lost.is_set():
                    print(f"Send refused: {reason}")
    except KeyboardInterrupt:
        print("Stopped.")
    finally:
        link.stop()


if __name__ == "__main__":
    main()