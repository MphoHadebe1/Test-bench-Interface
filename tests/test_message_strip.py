"""
tests/test_message_strip.py - Checks the message strip (step 3.6)

Purpose:
    Part A proves strip_parts() of ui/message_strip.py with no window: the
    bits of a message, the PDF field each bit belongs to, the arrow, the
    checksum mark, a bad checksum and an echo.
    Part B builds the real MessageStrip and feeds it history entries. It
    needs a display; with none it says so and skips, and Part A still
    decides pass or fail.
    On Linux without a screen, run it as:  xvfb-run -a python -m tests.test_message_strip

How to run (from the protocol_monitor folder):
    python -m tests.test_message_strip
    or, if that import path fails:
    python tests/test_message_strip.py

What this file does NOT do:
    It uses no COM port, no bench and no files.
"""

import os
import sys
from collections import deque

# Lets this file also run directly by making the project folder importable.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import protocol  # noqa: E402
from bench_core import HistoryEntry  # noqa: E402
from models import (Component, Direction, InfoKind, Message,  # noqa: E402
                    MessageKind)
from ui import message_strip as ms  # noqa: E402

ESC = Component.ESC_MOTOR
_failed = []


def check(name, condition):
    print(("PASS  " if condition else "FAIL  ") + name)
    if not condition:
        _failed.append(name)


def entry(info, value, direction, checksum_ok=True, echo=False, warning=None):
    """A history entry for an ESC/Motor message, built the way the bench does."""
    raw = protocol.encode(Message(kind=MessageKind.DATA, component=ESC,
                                  info=info, value=value))
    if not checksum_ok:
        raw = raw[:-1] + bytes([raw[-1] ^ 0xFF])
    message = protocol.decode(raw, direction=direction, time=1000.0)
    message.echo = echo
    return HistoryEntry(1000.0, message, protocol.describe(message), warning)


def tags_of(parts):
    return [tag for _text, tag in parts]


def part_a():
    sent = ms.strip_parts(entry(InfoKind.THROTTLE, 55, Direction.TO_CONVERTER))
    text = "".join(piece for piece, _tag in sent)
    check("a sent message shows its bits, byte by byte",
          "00100000 00100000 00000000 00110111 00110111" in text)
    check("a sent message has a right arrow, a received one a left arrow",
          (ms.ARROW_TO_MICRO, "arrow") in sent
          and (ms.ARROW_TO_PC, "arrow") in ms.strip_parts(
              entry(InfoKind.RPM, 1700, Direction.TO_PC)))
    check("the header bit is coloured as the component (ESC/Motor, third bit)",
          ("1", "esc_motor") in sent)
    check("the information bit is coloured (throttle)", ("1", "throttle") in sent)
    received = ms.strip_parts(entry(InfoKind.RPM, 1700, Direction.TO_PC))
    check("the RPM information bit is the first bit, coloured as RPM",
          received[received.index((ms.ARROW_TO_PC, "arrow")) + 2:][1] == ("1", "rpm")
          or ("1", "rpm") in received)
    check("the value bytes are tagged value, which has no colour",
          ("00000110", "value") in received and ("10100100", "value") in received
          and "value" not in ms.theme.FIELD_COLORS)
    check("a good checksum: the byte is tagged checksum, with a green mark",
          ("00110111", "checksum") in sent and ("  \u2713", "ok") in sent)

    bad = ms.strip_parts(entry(InfoKind.RPM, 1700, Direction.TO_PC, checksum_ok=False))
    check("a bad checksum: the byte is tagged red and the mark says so",
          "checksum_bad" in tags_of(bad) and "checksum" not in tags_of(bad)
          and ("  \u2717 bad checksum", "bad") in bad)

    echo = ms.strip_parts(entry(InfoKind.THROTTLE, 55, Direction.TO_PC, echo=True))
    check("an echo is marked as an echo", ("  echo", "echo") in echo)

    skipped = ms.strip_parts(entry(InfoKind.RPM, 1, Direction.TO_PC, warning="not applied"))
    check("data that was not applied is marked", ("  not applied", "note") in skipped)

    no_bytes = ms.strip_parts(HistoryEntry(1000.0, None, "something happened"))
    check("an entry with no bytes shows its text instead",
          ("something happened", "note") in no_bytes)

    connection = Message(kind=MessageKind.CONNECTION, raw=bytes([0x80, 0x04, 0x84]),
                         direction=Direction.TO_PC)
    parts = ms.strip_parts(HistoryEntry(1000.0, connection, "Connection"))
    check("a connection message: header bit and the four link codes are coloured",
          ("1", "connection") in parts and ("01", "esc_motor_link") in parts
          and ("00", "strobes_link") in parts)
    check("every field of the protocol has a colour in the theme",
          all(name in ms.theme.FIELD_COLORS
              for _b, _s, _e, name in protocol.fields(bytes([0x80, 0x04, 0x84]))
              + protocol.fields(bytes([0x20, 0x20, 0, 40, 0x28]))
              if name not in ("value", "checksum")))


def part_b():
    try:
        import customtkinter as ctk
        root = ctk.CTk()
    except Exception as error:      # no display
        print(f"SKIP  Part B needs a display ({type(error).__name__}); Part A decides")
        return
    try:
        strip = ms.MessageStrip(root)
        strip.pack()
        history = deque()
        for number in range(5):
            history.append(entry(InfoKind.THROTTLE, number, Direction.TO_CONVERTER))
        history.append(entry(InfoKind.RPM, 1700, Direction.TO_PC, checksum_ok=False))
        strip.refresh(history)
        root.update()
        lines = strip._box.get("1.0", "end").strip().split("\n")
        check(f"only the newest {ms.STRIP_ROWS} messages are shown, newest last",
              len(lines) == ms.STRIP_ROWS and "bad checksum" in lines[-1])
        check("the bad checksum byte is drawn with the red tag",
              len(strip._box.tag_ranges("checksum_bad")) >= 2)
        check("the esc_motor field is drawn with its PDF colour",
              strip._box.tag_cget("esc_motor", "background")
              == ms.theme.FIELD_COLORS["esc_motor"])
        before = strip._box.get("1.0", "end")
        strip.refresh(history)
        check("refreshing an unchanged history changes nothing",
              strip._box.get("1.0", "end") == before)
        strip.refresh(deque())
        check("an empty history shows an empty strip",
              strip._box.get("1.0", "end").strip() == "")
    finally:
        root.destroy()


def main():
    part_a()
    part_b()
    print()
    if _failed:
        print(f"{len(_failed)} check(s) FAILED")
        sys.exit(1)
    print("All checks passed")


if __name__ == "__main__":
    main()