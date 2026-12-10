"""Step 2.3 check. Run from the project folder:

    python -m tests.test_frame_assembler
"""
import os
import random
import sys

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT)

import config
import frame_assembler
import protocol
from frame_assembler import FrameAssembler, MalformedReport
from models import Component, Direction, InfoKind, Message, MessageKind

CONNECTION = bytes([0x80, 0x04, 0x84])
DATA = bytes([0x20, 0x80, 0x06, 0xA4, 0x02])       # ESC/Motor RPM 1700
DATA2 = bytes([0x20, 0x80, 0x00, 0x64, 0xC4])       # ESC/Motor RPM 100

_failed = 0


class FakeClock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def check(name, condition):
    global _failed
    if condition:
        print(f"PASS  {name}")
    else:
        print(f"FAIL  {name}")
        _failed += 1


def messages(events):
    return [e for e in events if isinstance(e, Message)]


def reports(events):
    return [e for e in events if isinstance(e, MalformedReport)]


def new():
    clock = FakeClock()
    return FrameAssembler(clock=clock), clock


def main():
    print("test_frame_assembler.py (step 2.3)")
    print()

    # --- A whole message in one chunk ---------------------------------------
    a, clock = new()
    ev = a.feed(DATA)
    check("whole message in one chunk: one message", len(ev) == 1 and len(messages(ev)) == 1)
    m = ev[0]
    check("  decoded correctly (ESC/Motor RPM 1700)",
          (m.component, m.info, m.value, m.checksum_ok) == (Component.ESC_MOTOR, InfoKind.RPM, 1700, True))
    check("  marked To PC, stamped with the clock", m.direction == Direction.TO_PC and m.time == clock.now)
    check("  nothing left waiting", a.pending == 0)

    ev = a.feed(CONNECTION)
    check("a connection message in one chunk: one message",
          len(ev) == 1 and ev[0].kind == MessageKind.CONNECTION)

    # --- The same message one byte at a time ---------------------------------
    for name, frame in (("data", DATA), ("connection", CONNECTION)):
        a, clock = new()
        got = []
        counts = []
        for b in frame:
            got += a.feed(bytes([b]))
            counts.append(len(got))
        check(f"{name} message one byte at a time: one message, only after the last byte",
              len(got) == 1 and counts[:-1] == [0] * (len(frame) - 1) and counts[-1] == 1)
        check(f"  and it is the right message", got[0].raw == frame)

    # --- Two messages in one chunk -------------------------------------------
    a, clock = new()
    ev = a.feed(CONNECTION + DATA)
    check("two messages in one chunk: two messages, in order",
          len(ev) == 2 and ev[0].raw == CONNECTION and ev[1].raw == DATA)
    ev = a.feed(DATA + DATA2 + CONNECTION)
    check("three messages in one chunk: all three, in order",
          [e.raw for e in ev] == [DATA, DATA2, CONNECTION])

    # --- Junk -------------------------------------------------------------
    a, clock = new()
    ev = a.feed(b"\x00" + DATA)
    check("junk byte 00 before a message: one report then one message",
          len(ev) == 2 and isinstance(ev[0], MalformedReport) and isinstance(ev[1], Message))
    check("  the report is junk and holds the 00", ev[0].reason == frame_assembler.JUNK and ev[0].raw == b"\x00")
    check("  the message is intact", ev[1].raw == DATA)

    a, clock = new()
    ev = a.feed(b"\x00\x01\xFF\x03" + DATA)
    check("a run of several junk bytes is ONE report", len(reports(ev)) == 1 and len(messages(ev)) == 1
          and reports(ev)[0].raw == b"\x00\x01\xFF\x03")

    a, clock = new()
    ev = a.feed(DATA + b"\x00\x00" + CONNECTION)
    check("junk between two messages: message, report, message",
          [type(e).__name__ for e in ev] == ["Message", "MalformedReport", "Message"])

    a, clock = new()
    ev = a.feed(DATA + b"\x00")
    check("junk after a message: message then report", len(messages(ev)) == 1 and len(reports(ev)) == 1)

    a, clock = new()
    got = []
    for b in b"\x00" + DATA:
        got += a.feed(bytes([b]))
    check("junk then a message, one byte at a time: one report, one message",
          len(reports(got)) == 1 and len(messages(got)) == 1)

    # --- Right length, but not in the format ----------------------------------
    a, clock = new()
    ev = a.feed(bytes([0x20, 0x11, 0x00, 0x00, 0x31]) + DATA)
    check("unknown information byte: reported as unrecognised, next message still decodes",
          len(reports(ev)) == 1 and reports(ev)[0].reason == frame_assembler.UNRECOGNISED
          and len(messages(ev)) == 1)

    # --- Half a message, then silence -----------------------------------------
    a, clock = new()
    ev = a.feed(DATA[:3])
    check("half a message: nothing yet", ev == [] and a.pending == 3)
    clock.now += config.FRAME_TIMEOUT_S * 0.9
    check("  before the timeout: still waiting", a.poll() == [] and a.pending == 3)
    clock.now += config.FRAME_TIMEOUT_S * 0.5
    ev = a.poll()
    check("  past FRAME_TIMEOUT_S: one 'incomplete' report with the three bytes",
          len(ev) == 1 and ev[0].reason == frame_assembler.INCOMPLETE and ev[0].raw == DATA[:3])
    check("  buffer is empty afterwards", a.pending == 0)
    ev = a.feed(DATA2)
    check("  the next whole message still decodes", len(ev) == 1 and ev[0].raw == DATA2)

    # Timeout noticed when the next bytes arrive instead of by polling.
    a, clock = new()
    a.feed(DATA[:3])
    clock.now += config.FRAME_TIMEOUT_S + 0.1
    ev = a.feed(DATA2)
    check("timeout found when new bytes arrive: report, then the new message",
          len(ev) == 2 and ev[0].reason == frame_assembler.INCOMPLETE and ev[1].raw == DATA2)

    # The timer counts from the last byte, not from the first.
    a, clock = new()
    got = []
    for b in DATA:
        got += a.feed(bytes([b]))
        clock.now += config.FRAME_TIMEOUT_S * 0.8
    check("a slow message (each byte inside the timeout) still arrives whole",
          len(messages(got)) == 1 and len(reports(got)) == 0)

    # reset
    a, clock = new()
    a.feed(DATA[:2])
    ev = a.reset()
    check("reset: drops a half message and reports it", len(ev) == 1 and ev[0].reason == frame_assembler.INCOMPLETE
          and a.pending == 0)
    check("reset with nothing waiting: nothing", a.reset() == [])

    # --- Wrong checksum ---------------------------------------------------------
    a, clock = new()
    bad = DATA[:-1] + bytes([DATA[-1] ^ 0x01])
    ev = a.feed(bad)
    check("wrong checksum: delivered with checksum not OK", len(ev) == 1 and isinstance(ev[0], Message)
          and ev[0].checksum_ok is False)
    ev = a.feed(DATA)
    check("  and the next message is fine", len(ev) == 1 and ev[0].checksum_ok)

    # --- Other input types --------------------------------------------------------
    a, clock = new()
    check("bytearray input works", len(a.feed(bytearray(DATA))) == 1)
    check("empty feed returns nothing", a.feed(b"") == [])

    # --- 1000 valid messages cut at random points ---------------------------------
    rng = random.Random(7)
    sent = []
    for _ in range(1000):
        if rng.random() < 0.2:
            package = rng.randint(0, 255)
            frame = bytes([0x80, package, 0x80 ^ package])
        else:
            msg = Message(kind=MessageKind.DATA, component=rng.choice(list(Component)),
                          info=rng.choice(list(InfoKind)), value=rng.randint(0, 0xFFFF))
            frame = protocol.encode(msg)
        sent.append(frame)
    stream = b"".join(sent)

    a, clock = new()
    out = []
    pos = 0
    while pos < len(stream):
        size = rng.randint(1, 12)
        out += a.feed(stream[pos:pos + size])
        pos += size
    check("1000 valid messages cut at random points: all 1000 come out",
          len(messages(out)) == 1000 and len(reports(out)) == 0)
    check("  in order", [m.raw for m in messages(out)] == sent)
    check("  nothing left waiting", a.pending == 0)

    # The same stream with a junk byte slipped between some messages.
    noisy = b"".join((b"\x00" if i % 50 == 0 else b"") + f for i, f in enumerate(sent))
    a, clock = new()
    out = []
    pos = 0
    while pos < len(noisy):
        size = rng.randint(1, 12)
        out += a.feed(noisy[pos:pos + size])
        pos += size
    check("same stream with 20 junk bytes slipped in: all 1000 still come out, in order",
          [m.raw for m in messages(out)] == sent)
    check("  and the junk is reported", sum(len(r.raw) for r in reports(out)) == 20)

    print()
    if _failed:
        print(f"{_failed} check(s) FAILED")
        sys.exit(1)
    print("All checks passed")


if __name__ == "__main__":
    main()