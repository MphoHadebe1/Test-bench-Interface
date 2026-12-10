"""
tests/test_serial_link.py - Checks that serial_link.py and Connector.send follow the rules

Purpose:
    Runs SerialLink and the Connector against a fake port, so the writer
    thread, the send queue and the lost-port handling are proven with no
    converter and no window. The fake port can loop bytes back, write
    slowly, fail, time out or write only part of a message.

How to run (from the protocol_monitor folder):
    python -m tests.test_serial_link
    or, if that import path fails:
    python tests/test_serial_link.py

What this file does NOT do:
    It opens no window and uses no COM port or converter. It waits only for
    short real delays (the writer runs on a real thread), about 5 seconds
    in all.
"""

import os
import sys
import threading
import time
from types import SimpleNamespace

# Lets this file also run directly (python tests/test_serial_link.py)
# by making the project folder importable.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import serial  # noqa: E402

import config  # noqa: E402
from main import Connector  # noqa: E402
from models import ConnectionState, Direction  # noqa: E402
from monitor_core import MonitorCore  # noqa: E402
from port_watcher import DETECTED  # noqa: E402
from serial_link import READ_TIMEOUT_S, SerialLink  # noqa: E402


def check(name, condition):
    assert condition, f"FAIL: {name}"
    print(f"PASS  {name}")


def wait_for(condition, timeout=2.0):
    """Wait until condition() is true. Returns whether it became true."""
    end = time.time() + timeout
    while time.time() < end:
        if condition():
            return True
        time.sleep(0.005)
    return condition()


class FakePort:
    """Looks like a pyserial port: read, write, in_waiting, close."""

    def __init__(self, loopback=False, write_delay=0.0):
        self.loopback = loopback        # bytes written come back to read()
        self.write_delay = write_delay  # seconds each write takes
        self.fail_write = None          # an exception to raise on write
        self.short_write = None         # return this many bytes written
        self.written = []               # every chunk written, in order
        self.closed = False
        self.write_started = threading.Event()
        self._incoming = bytearray()
        self._cond = threading.Condition()

    @property
    def in_waiting(self):
        with self._cond:
            return len(self._incoming)

    def feed(self, data):
        """Make bytes arrive, as if the micro sent them."""
        with self._cond:
            self._incoming += data
            self._cond.notify_all()

    def read(self, size=1):
        end = time.time() + READ_TIMEOUT_S
        with self._cond:
            while not self._incoming and not self.closed:
                left = end - time.time()
                if left <= 0:
                    return b""
                self._cond.wait(left)
            if self.closed:
                raise serial.SerialException("port closed")
            data = bytes(self._incoming[:size])
            del self._incoming[:size]
            return data

    def write(self, data):
        self.write_started.set()
        if self.fail_write is not None:
            raise self.fail_write
        if self.write_delay:
            time.sleep(self.write_delay)
        if self.closed:
            raise serial.SerialException("port closed")
        if self.short_write is not None:
            return self.short_write
        self.written.append(bytes(data))
        if self.loopback:
            self.feed(data)
        return len(data)

    def close(self):
        with self._cond:
            self.closed = True
            self._cond.notify_all()


class Recorder:
    """Collects what the link reports."""

    def __init__(self):
        self.received = bytearray()
        self.lost = []

    def on_bytes(self, data):
        self.received += data

    def on_lost(self, reason):
        self.lost.append(reason)


def make_link(port, started=True):
    """A SerialLink over the fake port, opened and (by default) started."""
    link = SerialLink("FAKE", serial_factory=lambda name, **settings: port)
    recorder = Recorder()
    link.open()
    if started:
        link.start(recorder.on_bytes, recorder.on_lost)
    return link, recorder


def run():
    saved_queue_max = config.SEND_QUEUE_MAX
    saved_hold = config.STATUS_HOLD_S

    # 1. Send ABC over a loopback port: it comes back to the reader.
    port = FakePort(loopback=True)
    link, rec = make_link(port)
    ok, reason = link.write(b"ABC")
    check("1. write() accepts the bytes", ok and reason == "")
    check("1. ABC comes back to the reader",
          wait_for(lambda: bytes(rec.received) == b"ABC"))
    link.stop()

    # 2. Three sends in a row are written in the same order.
    port = FakePort()
    link, rec = make_link(port)
    for chunk in (b"one", b"two", b"three"):
        link.write(chunk)
    check("2. three sends are written in order",
          wait_for(lambda: port.written == [b"one", b"two", b"three"]))
    link.stop()

    # 3. A slow write does not block write() or reading.
    port = FakePort(write_delay=0.5)
    link, rec = make_link(port)
    start = time.perf_counter()
    ok, _ = link.write(b"slow")
    elapsed = time.perf_counter() - start
    check("3. write() returns in under 10 ms with a 0.5 s port",
          ok and elapsed < 0.010)
    check("3. the writer has started the slow write",
          port.write_started.wait(1.0))
    fed_at = time.perf_counter()
    port.feed(b"Z")
    got_it = wait_for(lambda: bytes(rec.received) == b"Z", timeout=0.4)
    check("3. reading is not blocked by the slow write",
          got_it and time.perf_counter() - fed_at < 0.3)
    check("3. the slow write still finishes",
          wait_for(lambda: port.written == [b"slow"], timeout=1.5))
    link.stop()

    # 4. A write that raises an error is a lost port.
    port = FakePort(write_delay=0.0)
    port.fail_write = serial.SerialException("write failed")
    link, rec = make_link(port)
    for chunk in (b"a", b"b", b"c"):
        link.write(chunk)
    check("4. on_lost is called after the failed write",
          wait_for(lambda: len(rec.lost) == 1))
    check("4. the reason names the write failure",
          "write failed" in rec.lost[0].lower())
    check("4. the queue is cleared", link.pending == 0)
    check("4. the port is closed", port.closed and not link.is_open)
    ok, reason = link.write(b"later")
    check("4. a later send is refused with a reason", not ok and reason != "")
    time.sleep(0.3)         # the reader would report it too, if it could
    check("4. on_lost is called only once", len(rec.lost) == 1)
    check("4. nothing was written", port.written == [])
    link.stop()

    # 4b. A write timeout is a lost port too.
    port = FakePort()
    port.fail_write = serial.SerialTimeoutException("Write timeout")
    link, rec = make_link(port)
    link.write(b"x")
    check("4b. a write timeout is a lost port",
          wait_for(lambda: len(rec.lost) == 1))
    link.stop()

    # 4c. A write that only partly happens is a lost port too.
    port = FakePort()
    port.short_write = 1
    link, rec = make_link(port)
    link.write(b"xyz")
    check("4c. a partly written message is a lost port",
          wait_for(lambda: len(rec.lost) == 1))
    link.stop()

    # 4d. A lost port found by the reader also refuses later sends, once.
    port = FakePort()
    link, rec = make_link(port)
    port.close()            # the read now fails, as when the cable is pulled
    check("4d. the reader reports the loss once",
          wait_for(lambda: len(rec.lost) == 1))
    ok, _ = link.write(b"x")
    check("4d. a send after the loss is refused", not ok)
    time.sleep(0.3)
    check("4d. still one report", len(rec.lost) == 1)
    link.stop()

    # 5. Send while closed: refused with a reason, nothing written.
    port = FakePort()
    link = SerialLink("FAKE", serial_factory=lambda name, **s: port)
    ok, reason = link.write(b"x")
    check("5. refused before open()", not ok and reason != "")
    link.open()
    ok, reason = link.write(b"x")
    check("5. refused when open but not started", not ok and reason != "")
    rec = Recorder()
    link.start(rec.on_bytes, rec.on_lost)
    link.stop()
    ok, reason = link.write(b"x")
    check("5. refused after stop()", not ok and reason != "")
    ok, reason = link.write(b"")
    check("5. an empty send is refused", not ok)
    time.sleep(0.2)
    check("5. nothing was written", port.written == [])
    check("5. on_lost is not called after stop()", rec.lost == [])

    # 6. Send with a full queue: refused with a reason.
    config.SEND_QUEUE_MAX = 2
    try:
        port = FakePort(write_delay=0.2)
        link, rec = make_link(port)
        link.write(b"A")                            # the writer takes this one
        port.write_started.wait(1.0)
        ok_b, _ = link.write(b"B")
        ok_c, _ = link.write(b"C")
        ok_d, reason = link.write(b"D")
        check("6. two sends fit in a queue of 2", ok_b and ok_c)
        check("6. the next send is refused, with the queue named",
              not ok_d and "full" in reason.lower())
        check("6. only the accepted sends are written, in order",
              wait_for(lambda: port.written == [b"A", b"B", b"C"], timeout=2.0))
        time.sleep(0.2)
        check("6. the refused send was never written",
              port.written == [b"A", b"B", b"C"])
        link.stop()
    finally:
        config.SEND_QUEUE_MAX = saved_queue_max

    # 6b. before_queue runs only for accepted sends, before they are queued.
    port = FakePort()
    link, rec = make_link(port)
    seen = []
    link.write(b"ok", before_queue=lambda d: seen.append((d, link.pending)))
    link.stop()
    ok, _ = link.write(b"no", before_queue=lambda d: seen.append((d, -1)))
    check("6b. before_queue ran once, before the bytes were queued",
          seen == [(b"ok", 0)] and not ok)

    # 7. Raw log after a send: the To micro row comes before any reply row.
    config.STATUS_HOLD_S = 0
    try:
        core = MonitorCore()
        port = FakePort(loopback=True)
        connector = Connector(
            core, link_factory=lambda name: SerialLink(
                name, serial_factory=lambda n, **s: port))

        ok, reason = connector.send(b"ABC")
        check("7. send is refused before the link is Connected",
              not ok and reason != "")
        check("7. a refused send records nothing and writes nothing",
              core.get_rows() == [] and port.written == [])

        connector.on_port_event(
            DETECTED, SimpleNamespace(port_name="FAKE", device_name="Fake"))
        check("7. the connector connects",
              core.connection_state == ConnectionState.CONNECTED)
        ok, reason = connector.send(b"ABC")
        check("7. send is accepted when Connected", ok and reason == "")
        check("7. the reply row arrives",
              wait_for(lambda: len(core.get_rows()) == 2))
        rows = core.get_rows()
        check("7. the To micro row is first",
              rows[0].direction == Direction.TO_CONVERTER
              and rows[0].raw == b"ABC")
        check("7. the reply row is second",
              rows[1].direction == Direction.TO_PC and rows[1].raw == b"ABC")
        check("7. the sent bytes were written",
              wait_for(lambda: port.written == [b"ABC"]))
        connector.shutdown()
        ok, _ = connector.send(b"ABC")
        check("7. send is refused after shutdown", not ok)

        # 7b. A full queue through the Connector records nothing for the refusal.
        config.SEND_QUEUE_MAX = 1
        core = MonitorCore()
        port = FakePort(write_delay=0.2)
        connector = Connector(
            core, link_factory=lambda name: SerialLink(
                name, serial_factory=lambda n, **s: port))
        connector.on_port_event(
            DETECTED, SimpleNamespace(port_name="FAKE", device_name="Fake"))
        connector.send(b"A")
        port.write_started.wait(1.0)
        ok_b, _ = connector.send(b"B")
        ok_c, reason = connector.send(b"C")
        sent_rows = [r for r in core.get_rows()
                     if r.direction == Direction.TO_CONVERTER]
        sent_bytes = b"".join(r.raw for r in sent_rows)
        check("7b. a full queue refuses the send, with a reason",
              ok_b and not ok_c and reason != "")
        check("7b. the refused send is not in the raw log",
              sent_bytes == b"AB")
        connector.shutdown()

        # 7c. A failed write goes through the Connector as a lost port.
        core = MonitorCore()
        port = FakePort()
        connector = Connector(
            core, link_factory=lambda name: SerialLink(
                name, serial_factory=lambda n, **s: port))
        connector.on_port_event(
            DETECTED, SimpleNamespace(port_name="FAKE", device_name="Fake"))
        port.fail_write = serial.SerialException("write failed")
        connector.send(b"X")
        check("7c. a failed write disconnects the app",
              wait_for(lambda: core.connection_state
                       == ConnectionState.DISCONNECTED))
        ok, _ = connector.send(b"Y")
        check("7c. sends are refused after the loss", not ok)
        connector.shutdown()
    finally:
        config.SEND_QUEUE_MAX = saved_queue_max
        config.STATUS_HOLD_S = saved_hold

    print("\nAll checks passed.")


if __name__ == "__main__":
    run()