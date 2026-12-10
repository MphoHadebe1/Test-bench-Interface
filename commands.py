"""
commands.py - Preview and send a value to a component, with the sending rules

Purpose:
    The one place that decides whether the PC may send a value to a
    component, and how that value becomes bytes. The screens and the console
    tool call this file; they never build bytes or call the serial link
    themselves.

What this file holds:
    - Commands, built with:
        bench       the BenchCore (link codes, whether the link is
                    Connected, and where a sent message is recorded)
        send_bytes  a function taking bytes and returning (ok, reason).
                    In the app this is Connector.send, which records the
                    bytes in the raw log and queues them for the writer.
        clock       function returning the time in seconds (tests pass a
                    fake one)
        registry    optional component profiles, so a test can use its own
                    ranges; defaults to the real profiles in components.py
      with:
        preview(component, kind, value)
            Returns a Preview: whether the value is acceptable, the reason
            if not, and the message as bytes, hex and bits. It sends
            nothing, writes nothing and changes no state. It applies the
            profile rules (control, range) and encoding, but not the link
            rules, so the bits can be shown even while Send is disabled.
        link_refusal(component)
            Returns "" when the LINK allows the PC to send to this component
            right now, otherwise the reason. It looks only at the link (is it
            Connected, and does the component's link code let the PC send).
            The screens use it to disable Send; send_value uses the same
            function, so the rule lives in one place.
        send_value(component, kind, value)
            Checks every rule, encodes, sends, and records the sent
            message. Returns (True, "") or (False, reason). The bytes sent
            are exactly the bytes preview() returns for the same input.
    - Preview: the result of preview().

Rules it follows (STRUCTURE.md section 11.3). A send is refused, with a
reason and with nothing written or recorded, when:
    - the component or kind is not one that exists
    - the component has no user controls defined yet
    - the kind is not one of the component's controls (RPM is feedback only)
    - the value is not a whole number, is outside the control's range, or is
      not on its step
    - protocol.encode cannot encode the value
    - the link is not Connected
    - the component's link code does not let the PC send (00 or 01)
    - the writer queue is full
  Checks run in that order, so the reason names the first problem. Value
  and profile problems come before link problems because they stay wrong
  whatever the link does.
  An accepted send is recorded in the bench history as a To micro message,
  after the bytes were accepted by the sender and before anything the micro
  answers can be applied (both run on the UI thread, in that order).

Threads:
    UI thread only, like bench_core. The sender it calls is thread-safe.

What this file does NOT do:
    It opens no port, formats no log rows and draws nothing. It opens no test
    itself: the bench does that when it records the sent message.
    The byte layout is protocol.py's; the ranges are components.py's; the
    raw log row and the queue are the sender's (serial_link and main).
"""

import time
from dataclasses import dataclass
from typing import Callable, Optional, Tuple

import components
import protocol
from bench_core import BenchCore
from models import Component, Direction, InfoKind, Message, MessageKind


@dataclass
class Preview:
    """What a send would look like, without sending it."""
    ok: bool                            # False: this value could not be sent as it is
    reason: str = ""                    # why not, when ok is False
    raw: bytes = b""                    # the message bytes (empty when not ok)
    hex_text: str = ""                  # e.g. "20 20 00 28 28"
    bits: str = ""                      # e.g. "00100000 00100000 00000000 00101000 00101000"
    message: Optional[Message] = None   # the decoded message that would be sent


class Commands:
    """Checks, encodes and sends values to components."""

    def __init__(self, bench: BenchCore,
                 send_bytes: Callable[[bytes], Tuple[bool, str]],
                 clock: Callable[[], float] = time.time,
                 registry=None):
        """Create the command layer.

        Args:
            bench: the BenchCore that owns link codes and the sent history.
            send_bytes: function taking bytes and returning (ok, reason).
            clock: function returning the current time in seconds.
            registry: optional component profiles for tests.
        """
        self._bench = bench
        self._send_bytes = send_bytes
        self._clock = clock
        self._registry = registry

    # ----- preview -----

    def preview(self, component, kind, value) -> Preview:
        """Return the bits and bytes for this value without sending it.

        Never raises for a bad value: the result has ok False and a reason.

        Args:
            component: a Component.
            kind: an InfoKind, for example InfoKind.THROTTLE.
            value: the number the user chose.
        """
        if not isinstance(component, Component) or not isinstance(kind, InfoKind):
            return Preview(False, "Unknown component or information kind")

        allowed, reason = components.validate(component, kind, value, self._registry)
        if not allowed:
            return Preview(False, reason)

        now = self._clock()
        draft = Message(kind=MessageKind.DATA, direction=Direction.TO_CONVERTER,
                        time=now, component=component, info=kind, value=value)
        try:
            raw = protocol.encode(draft)
            message = protocol.decode(raw, direction=Direction.TO_CONVERTER, time=now)
        except (ValueError, TypeError) as error:
            return Preview(False,
                           f"Cannot encode {kind.value} {value} "
                           f"for {component.value}: {error}")

        return Preview(
            ok=True, raw=raw,
            hex_text=" ".join(f"{b:02X}" for b in raw),
            bits=" ".join(format(b, "08b") for b in raw),
            message=message)

    # ----- link rules -----

    def link_refusal(self, component) -> str:
        """Return why the link does not allow a send to this component.

        Looks only at the link, not at the value: the link must be Connected
        and the component's link code must let the PC send (10 or 11).

        Args:
            component: a Component.

        Returns:
            "" when the link allows sending, otherwise the reason.
        """
        if not self._bench.link_connected:
            return "The link is not Connected, so nothing can be sent."
        code = self._bench.link_code(component)
        if not code.pc_sends:
            return (f"{component.value} link is {code.bits} "
                    f"({code.words}): the PC may not send to it.")
        return ""

    # ----- send -----

    def send_value(self, component, kind, value) -> Tuple[bool, str]:
        """Check every rule, then send one value to a component.

        Args:
            component: a Component.
            kind: an InfoKind, for example InfoKind.THROTTLE.
            value: the number to send.

        Returns:
            (True, "") when the bytes were accepted for sending, or
            (False, reason) when the send was refused. A refused send
            writes nothing and records nothing.
        """
        built = self.preview(component, kind, value)
        if not built.ok:
            return False, built.reason

        refusal = self.link_refusal(component)
        if refusal:
            return False, refusal

        ok, reason = self._send_bytes(built.raw)
        if not ok:
            return False, reason or "The send was refused."

        self._bench.record_sent(built.message)
        return True, ""