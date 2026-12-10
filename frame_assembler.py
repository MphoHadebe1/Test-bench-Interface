"""frame_assembler.py - cuts the incoming byte stream into whole messages
(STRUCTURE.md sections 5.7 and 11.11).

feed() takes whatever bytes the reader thread just got and returns a list, in
order, of:
    Message          a whole message, decoded by protocol.decode (a message
                     with a wrong checksum is still delivered, with
                     checksum_ok False)
    MalformedReport  bytes that were dropped, with the reason

Handles messages arriving in pieces, several messages in one read, and junk
between messages. A half message is dropped (and reported as "incomplete")
once nothing has arrived for FRAME_TIMEOUT_S.

The assembler is given a clock, so tests move time by hand and never wait.
It does no locking: call it from one thread only (the UI thread).
"""

import time as _time
from dataclasses import dataclass
from typing import Callable, List, Optional, Union

import config
import protocol
from models import Direction, Message

# --- Reasons a MalformedReport can carry -----------------------------------
JUNK = "junk"                  # bytes that cannot start a message
INCOMPLETE = "incomplete"      # half a message, then silence (or the port was lost)
UNRECOGNISED = "unrecognised"  # right length, but the content is not in the format


@dataclass
class MalformedReport:
    """Bytes the assembler dropped."""
    reason: str
    raw: bytes
    time: float

    @property
    def hex(self) -> str:
        return " ".join(f"{b:02X}" for b in self.raw)

    def describe(self) -> str:
        return f"Malformed ({self.reason}): {self.hex}"


Event = Union[Message, MalformedReport]


class FrameAssembler:
    def __init__(self, clock: Callable[[], float] = _time.monotonic,
                 timeout: Optional[float] = None,
                 direction: Direction = Direction.TO_PC):
        self._clock = clock
        self._timeout = config.FRAME_TIMEOUT_S if timeout is None else timeout
        self._direction = direction
        self._buffer = bytearray()
        self._last_rx = 0.0   # when bytes last arrived

    @property
    def pending(self) -> int:
        """How many bytes are waiting for the rest of their message."""
        return len(self._buffer)

    def feed(self, data: bytes = b"") -> List[Event]:
        """Give the assembler new bytes. Returns the events they produce.

        feed(b"") only checks the timeout, so it also works as poll().
        """
        now = self._clock()
        events: List[Event] = []

        # A half message that has been waiting too long is dropped first,
        # so the new bytes start fresh.
        if self._buffer and now - self._last_rx > self._timeout:
            events.append(MalformedReport(INCOMPLETE, bytes(self._buffer), now))
            self._buffer.clear()

        if data:
            self._buffer.extend(data)
            self._last_rx = now
            self._cut(events, now)
        return events

    def poll(self) -> List[Event]:
        """Check the timeout without new bytes."""
        return self.feed(b"")

    def reset(self) -> List[Event]:
        """Drop anything waiting (for example when the port is lost)."""
        events: List[Event] = []
        if self._buffer:
            events.append(MalformedReport(INCOMPLETE, bytes(self._buffer), self._clock()))
            self._buffer.clear()
        return events

    # -- internals ----------------------------------------------------------
    def _cut(self, events: List[Event], now: float) -> None:
        buf = self._buffer
        while buf:
            length = protocol.frame_length(bytes(buf))

            if length == protocol.NEED_MORE:
                return  # a valid start, wait for the rest

            if length == protocol.INVALID:
                # Drop the whole run of bytes that cannot start a message,
                # as one report.
                i = 1
                while i < len(buf) and protocol.frame_length(bytes(buf[i:i + 1])) == protocol.INVALID:
                    i += 1
                events.append(MalformedReport(JUNK, bytes(buf[:i]), now))
                del buf[:i]
                continue

            frame = bytes(buf[:length])
            del buf[:length]
            try:
                events.append(protocol.decode(frame, direction=self._direction, time=now))
            except ValueError:
                events.append(MalformedReport(UNRECOGNISED, frame, now))