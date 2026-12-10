"""
tests/fake_microcontroller.py - A pretend micro that looks like a serial port

Purpose:
    Lets the whole backend run with no converter and no real micro. It has
    the same read, write and close interface as a serial port, so
    serial_link and its writer thread run against it unchanged. It talks
    the real protocol, built with protocol.py, so if the byte layout changes
    this follows.

What this file holds:
    - FakeMicrocontroller, built with these options:
        esc_link       the ESC/Motor's link code in the connection message
                       (0b11 by default; 0b01 means the PC may only receive)
        link_codes     optional dict {Component: code} for the other
                       components; ESC/Motor comes from esc_link
        silent         True: never replies to anything
        echo           True: sends back every byte the PC writes, as the
                       converter does when its TX is wired to its RX
        bad_checksum   True: every reply has a wrong checksum
        half_message   True: every reply is cut to its first 3 bytes
        reply_delay    seconds between a throttle value and the RPM reply
                       (0.05 by default)
    - Behaviour:
        At start it sends one connection message with the link codes.
        When it receives a throttle value for the ESC/Motor it replies, after
        reply_delay, with an RPM message of RPM_PER_THROTTLE times the value.
        It ignores messages with a wrong checksum and anything else.
    - What a test can look at: received (the messages the micro got),
      written (the raw chunks it got), is_closed. unplug() simulates the
      cable being pulled: the next read raises, like a lost port.

Port interface (what serial_link uses): read(size), in_waiting, write(data),
close(), and a timeout attribute that bounds how long read() waits.

Threads:
    read() runs on the reader thread and write() on the writer thread, so
    the state is guarded by a lock. Replies are released by time, not by a
    thread of their own: read() hands over a reply once its time has come.

What this file does NOT do:
    It models only the ESC/Motor's throttle -> RPM reply. It has no motor, no
    other components and no timing beyond reply_delay.
"""

import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import serial  # noqa: E402

import protocol  # noqa: E402
from models import (Component, Direction, InfoKind, LinkCode, Message,  # noqa: E402
                    MessageKind)

RPM_PER_THROTTLE = 40       # the fake ESC/Motor answers throttle 40 with RPM 1600
POLL_S = 0.005              # how often read() looks for data that became due


class FakeMicrocontroller:
    """A serial-port-shaped fake of the micro and its ESC/Motor."""

    def __init__(self, esc_link=0b11, link_codes=None, silent=False, echo=False,
                 bad_checksum=False, half_message=False, reply_delay=0.05,
                 clock=time.monotonic):
        """Create the fake micro and queue its connection message.

        Args:
            esc_link: the ESC/Motor link code (int or LinkCode).
            link_codes: optional {Component: code} for other components.
            silent: never reply.
            echo: send back every byte the PC writes.
            bad_checksum: reply with a wrong checksum.
            half_message: reply with only the first 3 bytes.
            reply_delay: seconds before the RPM reply is released.
            clock: function returning seconds; only time ordering matters.
        """
        self.silent = silent
        self.echo = echo
        self.bad_checksum = bad_checksum
        self.half_message = half_message
        self.reply_delay = reply_delay
        self.timeout = 0.1              # how long read() waits for data

        self.received = []              # messages the micro understood, in order
        self.written = []               # raw chunks the PC wrote, in order

        self._clock = clock
        self._lock = threading.Lock()
        self._closed = False
        self._incoming = bytearray()    # bytes ready for read()
        self._scheduled = []            # (due time, bytes) waiting for their time
        self._rx = bytearray()          # bytes written by the PC, not yet a message

        codes = {Component.ESC_MOTOR: LinkCode(esc_link)}
        for component, code in (link_codes or {}).items():
            if component != Component.ESC_MOTOR:
                codes[component] = LinkCode(code)
        connection = Message(kind=MessageKind.CONNECTION, link_codes=codes)
        self._incoming += protocol.encode(connection)

    # ----- state for tests -----

    @property
    def is_closed(self):
        """True once close() or unplug() was called."""
        return self._closed

    def unplug(self):
        """Simulate the cable being pulled: the next read raises."""
        self.close()

    # ----- the serial port interface -----

    @property
    def in_waiting(self):
        """How many bytes read() can return right now."""
        with self._lock:
            self._release_due()
            return len(self._incoming)

    def read(self, size=1):
        """Return up to size bytes, waiting up to self.timeout for some."""
        end = self._clock() + self.timeout
        while True:
            with self._lock:
                if self._closed:
                    raise serial.SerialException("port closed")
                self._release_due()
                if self._incoming:
                    data = bytes(self._incoming[:size])
                    del self._incoming[:size]
                    return data
            if self._clock() >= end:
                return b""
            time.sleep(POLL_S)

    def write(self, data):
        """Take bytes from the PC. Returns how many were taken."""
        data = bytes(data)
        with self._lock:
            if self._closed:
                raise serial.SerialException("port closed")
            self.written.append(data)
            if self.echo:
                self._schedule(data, 0.0)
            self._rx.extend(data)
            self._cut_messages()
        return len(data)

    def close(self):
        """Close the port. Later reads and writes raise."""
        with self._lock:
            self._closed = True

    # ----- inside the micro -----

    def _schedule(self, data, delay):
        self._scheduled.append((self._clock() + delay, bytes(data)))

    def _release_due(self):
        """Move replies whose time has come to the bytes read() can return."""
        if not self._scheduled:
            return
        now = self._clock()
        due = [item for item in self._scheduled if item[0] <= now]
        if not due:
            return
        self._scheduled = [item for item in self._scheduled if item[0] > now]
        for _, data in sorted(due, key=lambda item: item[0]):
            self._incoming += data

    def _cut_messages(self):
        """Cut whole messages out of what the PC wrote and react to them."""
        buf = self._rx
        while buf:
            length = protocol.frame_length(bytes(buf))
            if length == protocol.NEED_MORE:
                return
            if length == protocol.INVALID:
                del buf[:1]
                continue
            frame = bytes(buf[:length])
            del buf[:length]
            try:
                message = protocol.decode(frame, direction=Direction.TO_CONVERTER)
            except ValueError:
                continue
            if message.checksum_ok:
                self.received.append(message)
                self._react(message)

    def _react(self, message):
        """Reply to a throttle value for the ESC/Motor."""
        if self.silent:
            return
        if (message.kind != MessageKind.DATA
                or message.component != Component.ESC_MOTOR
                or message.info != InfoKind.THROTTLE):
            return
        rpm = min(protocol.VALUE_MAX, message.value * RPM_PER_THROTTLE)
        reply = protocol.encode(Message(
            kind=MessageKind.DATA, component=Component.ESC_MOTOR,
            info=InfoKind.RPM, value=rpm))
        if self.bad_checksum:
            reply = reply[:-1] + bytes([reply[-1] ^ 0xFF])
        if self.half_message:
            reply = reply[:3]
        self._schedule(reply, self.reply_delay)