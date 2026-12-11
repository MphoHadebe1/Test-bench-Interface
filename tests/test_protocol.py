"""Step 2.1 check. Run from the protocol_monitor folder:

    python -m tests.test_protocol

If the import path fails, run it directly:  python tests/test_protocol.py
"""
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import protocol
from models import Component, InfoKind, LinkCode, Message, MessageKind

CONNECTION_EXAMPLE = bytes([0x80, 0x04, 0x84])
DATA_EXAMPLE = bytes([0x20, 0x80, 0x06, 0xA4, 0x02])
THROTTLE_40 = bytes([0x20, 0x20, 0x00, 0x28, 0x28])

_failed = 0


def check(name, condition):
    global _failed
    if condition:
        print(f"PASS  {name}")
    else:
        print(f"FAIL  {name}")
        _failed += 1


def raises(fn, *args):
    try:
        fn(*args)
    except ValueError:
        return True
    return False


def main():
    # --- Decode connection message 80 04 84 ---------------------------------
    m = protocol.decode(CONNECTION_EXAMPLE)
    check("connection example is a connection message", m.kind == MessageKind.CONNECTION)
    check("connection example: ESC/Motor is 01", m.link_codes[Component.ESC_MOTOR] == LinkCode.RECEIVE_ONLY)
    check("connection example: Strobes, GPS, Lidar are 00",
          all(m.link_codes[c] == LinkCode.NONE for c in (Component.STROBES, Component.GPS, Component.LIDAR)))
    check("connection example: checksum OK", m.checksum_ok)

    # --- Decode data message 20 80 06 A4 02 ---------------------------------
    m = protocol.decode(DATA_EXAMPLE)
    check("data example is a data message", m.kind == MessageKind.DATA)
    check("data example: ESC/Motor, RPM, 1700",
          (m.component, m.info, m.value) == (Component.ESC_MOTOR, InfoKind.RPM, 1700))
    check("data example: checksum OK", m.checksum_ok)

    # --- Encode ESC/Motor throttle 40 ---------------------------------------
    msg = Message(kind=MessageKind.DATA, component=Component.ESC_MOTOR, info=InfoKind.THROTTLE, value=40)
    encoded = protocol.encode(msg)
    check("encode throttle 40 = 20 20 00 28 28", encoded == THROTTLE_40)
    back = protocol.decode(encoded)
    check("throttle 40 decodes back to the same message",
          (back.component, back.info, back.value, back.checksum_ok)
          == (Component.ESC_MOTOR, InfoKind.THROTTLE, 40, True))

    # --- Changing the last byte gives a bad checksum -------------------------
    for name, frame in (("connection", CONNECTION_EXAMPLE), ("data", DATA_EXAMPLE), ("throttle", THROTTLE_40)):
        bad = frame[:-1] + bytes([frame[-1] ^ 0x01])
        check(f"{name}: changed last byte -> checksum not OK", not protocol.decode(bad).checksum_ok)
        check(f"{name}: a bad frame still encodes back to the same bytes",
              protocol.encode(protocol.decode(bad)) == bad)

    # --- encode(decode(frame)) returns the same bytes ------------------------
    for name, frame in (("connection", CONNECTION_EXAMPLE), ("data", DATA_EXAMPLE), ("throttle", THROTTLE_40)):
        check(f"{name}: encode(decode(frame)) == frame", protocol.encode(protocol.decode(frame)) == frame)

    # Every possible package byte, and a spread of data values, round trip.
    ok = True
    for package in range(256):
        frame = bytes([0x80, package, 0x80 ^ package])
        ok &= protocol.encode(protocol.decode(frame)) == frame
    check("all 256 connection packages round trip", ok)

    rng = random.Random(1)
    ok = True
    for _ in range(500):
        comp = rng.choice(list(Component))
        info = rng.choice(list(InfoKind))
        value = rng.randint(0, 0xFFFF)
        raw = protocol.encode(Message(kind=MessageKind.DATA, component=comp, info=info, value=value))
        d = protocol.decode(raw)
        ok &= (d.component, d.info, d.value, d.checksum_ok) == (comp, info, value, True)
        ok &= protocol.encode(d) == raw
    check("500 random data messages round trip", ok)

    # --- frame_length --------------------------------------------------------
    check("frame_length: full connection message = 3", protocol.frame_length(CONNECTION_EXAMPLE) == 3)
    check("frame_length: full data message = 5", protocol.frame_length(DATA_EXAMPLE) == 5)
    check("frame_length: partial connection = NEED_MORE", protocol.frame_length(b"\x80\x04") == protocol.NEED_MORE)
    check("frame_length: partial data = NEED_MORE", protocol.frame_length(b"\x20\x80\x06\xA4") == protocol.NEED_MORE)
    check("frame_length: single header byte = NEED_MORE", protocol.frame_length(b"\x20") == protocol.NEED_MORE)
    check("frame_length: empty buffer = NEED_MORE", protocol.frame_length(b"") == protocol.NEED_MORE)
    check("frame_length: first byte 00 = INVALID", protocol.frame_length(b"\x00\x80\x06") == protocol.INVALID)
    check("frame_length: other unusable first bytes = INVALID",
          all(protocol.frame_length(bytes([b, 0, 0, 0, 0])) == protocol.INVALID for b in (0x01, 0x03, 0x60, 0xC0, 0xA0, 0xFF)))
    check("frame_length: bytes after the first message are ignored",
          protocol.frame_length(CONNECTION_EXAMPLE + DATA_EXAMPLE) == 3)

    # --- describe ------------------------------------------------------------
    check("describe: 'ESC/Motor RPM 1700'", protocol.describe(protocol.decode(DATA_EXAMPLE)) == "ESC/Motor RPM 1700")
    check("describe: throttle", protocol.describe(protocol.decode(THROTTLE_40)) == "ESC/Motor Throttle 40")
    check("describe: connection",
          protocol.describe(protocol.decode(CONNECTION_EXAMPLE))
          == "Connection: Strobes 00, GPS 00, ESC/Motor 01, Lidar 00")
    bad = DATA_EXAMPLE[:-1] + b"\x00"
    check("describe: bad checksum is mentioned", "bad checksum" in protocol.describe(protocol.decode(bad)))

    # --- Fields, for colouring a message (step 3.6) ----------------------------
    conn_fields = protocol.fields(CONNECTION_EXAMPLE)
    check("fields: a connection message has the header bit, four link codes and the checksum",
          conn_fields == [(0, 0, 1, "connection"), (1, 0, 2, "strobes_link"),
                          (1, 2, 4, "gps_link"), (1, 4, 6, "esc_motor_link"),
                          (1, 6, 8, "lidar_link"), (2, 0, 8, "checksum")])
    check("fields: a data message has the component bit, the information bit, the value and the checksum",
          protocol.fields(THROTTLE_40) == [(0, 2, 3, "esc_motor"), (1, 2, 3, "throttle"),
                                           (2, 0, 8, "value"), (3, 0, 8, "value"),
                                           (4, 0, 8, "checksum")])
    check("fields: the RPM information bit is the first column",
          (1, 0, 1, "rpm") in protocol.fields(DATA_EXAMPLE))
    check("fields: each component header bit is the column the PDF shows",
          [protocol.fields(protocol.encode(Message(
              kind=MessageKind.DATA, component=c, info=InfoKind.RPM, value=1)))[0][1:]
           for c in (Component.GPS, Component.ESC_MOTOR, Component.LIDAR, Component.STROBES)]
          == [(1, 2, "gps"), (2, 3, "esc_motor"), (3, 4, "lidar"), (4, 5, "strobes")])
    check("fields: not a whole message gives an empty list",
          protocol.fields(b"") == [] and protocol.fields(b"\x80\x04") == []
          and protocol.fields(b"\x00\x00\x00") == [])

    # --- Things that must be refused ------------------------------------------
    too_big = Message(kind=MessageKind.DATA, component=Component.ESC_MOTOR, info=InfoKind.THROTTLE, value=70000)
    check("encode: value too big raises ValueError", raises(protocol.encode, too_big))
    negative = Message(kind=MessageKind.DATA, component=Component.ESC_MOTOR, info=InfoKind.THROTTLE, value=-1)
    check("encode: negative value raises ValueError", raises(protocol.encode, negative))
    no_comp = Message(kind=MessageKind.DATA, info=InfoKind.RPM, value=1)
    check("encode: missing component raises ValueError", raises(protocol.encode, no_comp))
    check("decode: wrong length raises ValueError", raises(protocol.decode, DATA_EXAMPLE + b"\x00"))
    check("decode: invalid first byte raises ValueError", raises(protocol.decode, b"\x00\x00\x00"))
    check("decode: unknown information byte raises ValueError", raises(protocol.decode, bytes([0x20, 0x11, 0, 0, 0x31])))

    print()
    if _failed:
        print(f"{_failed} check(s) FAILED")
        sys.exit(1)
    print("All checks passed")


if __name__ == "__main__":
    main()