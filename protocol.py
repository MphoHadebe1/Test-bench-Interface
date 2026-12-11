"""protocol.py - the ONLY file that knows the byte layout (STRUCTURE.md section 5.7).

THIS IS THE PLACEHOLDER. Replace the inside with your real byte structuring
later; keep the function names and what they return, and nothing else in the
monitor needs to change.

Placeholder format
------------------
Connection message, 3 bytes:  header, package, checksum
    header   0x80  (first bit set, nothing else)
    package  four 2-bit link codes: Strobes | GPS | ESC/Motor | Lidar
             (bits 1-2, 3-4, 5-6, 7-8, first bit = most significant)

Data message, 5 bytes:  header, information, value (2 bytes big-endian), checksum
    header       one component bit:  GPS 0x40, ESC/Motor 0x20, Lidar 0x10, Strobes 0x08
    information  RPM 0x80 (first bit), Throttle 0x20 (third bit, a PLACEHOLDER:
                 the PDF defines no bit for it). The second bit (BERP) is unused.
    value        unsigned, 0 to 65535

Checksum: XOR of all the bytes before it.

Strictness: a first byte that is not exactly 0x80 or exactly one component bit
is INVALID. This keeps encode(decode(frame)) identical to the frame.
"""

from typing import List, Optional, Tuple

from models import Component, Direction, InfoKind, LinkCode, Message, MessageKind

# --- Results of frame_length ------------------------------------------------
NEED_MORE = -1   # the start looks valid but the message is not complete yet
INVALID = -2     # the first byte cannot start a message

# --- Sizes ------------------------------------------------------------------
CONNECTION_LENGTH = 3
DATA_LENGTH = 5
VALUE_MAX = 0xFFFF

# --- Header -----------------------------------------------------------------
HEADER_CONNECTION = 0x80
HEADER_BIT = {
    Component.GPS: 0x40,
    Component.ESC_MOTOR: 0x20,
    Component.LIDAR: 0x10,
    Component.STROBES: 0x08,
}
COMPONENT_FROM_HEADER = {bit: comp for comp, bit in HEADER_BIT.items()}

# --- Package: shift of each component's 2-bit link code ---------------------
PACKAGE_SHIFT = {
    Component.STROBES: 6,
    Component.GPS: 4,
    Component.ESC_MOTOR: 2,
    Component.LIDAR: 0,
}

# --- Information ------------------------------------------------------------
INFO_BIT = {
    InfoKind.RPM: 0x80,
    InfoKind.THROTTLE: 0x20,   # placeholder bit
}
INFO_FROM_BIT = {bit: kind for kind, bit in INFO_BIT.items()}


def checksum(payload: bytes) -> int:
    """XOR of the bytes before the checksum."""
    result = 0
    for b in payload:
        result ^= b
    return result


def fields(frame: bytes) -> List[Tuple[int, int, int, str]]:
    """The named bit fields of one whole message, so a screen can colour them.

    Each field is (byte index, first column, end column, name). Columns count
    from the left of the 8-bit text (column 0 is the most significant bit);
    end is exclusive. Names, following the PDF:
        connection message   "connection" (header), then "<component>_link"
                             for each 2-bit link code of the package
        data message         the component's header bit ("gps", "esc_motor",
                             "lidar", "strobes"), then the information bit
                             ("rpm", "throttle"), "value", "checksum"
    Component names are the Component member names in lower case.

    Returns an empty list when frame is not one whole message of this format.
    """
    frame = bytes(frame)
    length = frame_length(frame)
    if length < 0 or len(frame) != length:
        return []
    spans = []
    if frame[0] == HEADER_CONNECTION:
        spans.append((0, 0, 1, "connection"))
        for comp, shift in PACKAGE_SHIFT.items():
            spans.append((1, 6 - shift, 8 - shift, f"{comp.name.lower()}_link"))
    else:
        column = 8 - frame[0].bit_length()
        spans.append((0, column, column + 1, COMPONENT_FROM_HEADER[frame[0]].name.lower()))
        kind = INFO_FROM_BIT.get(frame[1])
        if kind is not None:
            column = 8 - frame[1].bit_length()
            spans.append((1, column, column + 1, kind.name.lower()))
        spans.append((2, 0, 8, "value"))
        spans.append((3, 0, 8, "value"))
    spans.append((length - 1, 0, 8, "checksum"))
    return spans


def frame_length(buffer: bytes) -> int:
    """Length of the first complete message at the start of buffer.

    Returns NEED_MORE when the start looks valid but is incomplete (or the
    buffer is empty), and INVALID when the first byte cannot start a message.
    """
    if len(buffer) == 0:
        return NEED_MORE
    first = buffer[0]
    if first == HEADER_CONNECTION:
        needed = CONNECTION_LENGTH
    elif first in COMPONENT_FROM_HEADER:
        needed = DATA_LENGTH
    else:
        return INVALID
    return needed if len(buffer) >= needed else NEED_MORE


def decode(frame: bytes, direction: Optional[Direction] = None, time: float = 0.0) -> Message:
    """Bytes (exactly one whole message) to a Message.

    A wrong checksum does NOT raise: the message comes back with
    checksum_ok False. Raises ValueError when the bytes are not one whole
    message of this format (bad header, wrong length, unknown information).
    """
    frame = bytes(frame)
    length = frame_length(frame)
    if length == INVALID:
        raise ValueError(f"first byte 0x{frame[0]:02X} cannot start a message")
    if length == NEED_MORE:
        raise ValueError("incomplete message")
    if len(frame) != length:
        raise ValueError(f"expected {length} bytes, got {len(frame)}")

    received = frame[-1]
    ok = received == checksum(frame[:-1])

    if frame[0] == HEADER_CONNECTION:
        package = frame[1]
        codes = {
            comp: LinkCode((package >> shift) & 0b11)
            for comp, shift in PACKAGE_SHIFT.items()
        }
        return Message(
            kind=MessageKind.CONNECTION, direction=direction, time=time, raw=frame,
            checksum_ok=ok, checksum_value=received, link_codes=codes,
        )

    info = INFO_FROM_BIT.get(frame[1])
    if info is None:
        raise ValueError(f"unknown information byte 0x{frame[1]:02X}")
    return Message(
        kind=MessageKind.DATA, direction=direction, time=time, raw=frame,
        checksum_ok=ok, checksum_value=received,
        component=COMPONENT_FROM_HEADER[frame[0]], info=info,
        value=(frame[2] << 8) | frame[3],
    )


def encode(message: Message) -> bytes:
    """A Message to bytes, with the checksum.

    Raises ValueError for anything it cannot encode. A message marked
    checksum_ok False is written with its stored checksum_value, so a decoded
    bad frame encodes back to the same bytes.
    """
    if message.kind == MessageKind.CONNECTION:
        codes = message.link_codes or {}
        package = 0
        for comp, shift in PACKAGE_SHIFT.items():
            code = LinkCode(codes.get(comp, LinkCode.NONE))
            package |= int(code) << shift
        body = bytes([HEADER_CONNECTION, package])

    elif message.kind == MessageKind.DATA:
        if message.component not in HEADER_BIT:
            raise ValueError("a data message needs a component")
        if message.info not in INFO_BIT:
            raise ValueError(f"cannot encode information kind {message.info}")
        value = message.value
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("value must be a whole number")
        if not 0 <= value <= VALUE_MAX:
            raise ValueError(f"value {value} does not fit in 2 bytes (0 to {VALUE_MAX})")
        body = bytes([
            HEADER_BIT[message.component],
            INFO_BIT[message.info],
            value >> 8,
            value & 0xFF,
        ])

    else:
        raise ValueError(f"unknown message kind {message.kind}")

    cs = checksum(body) if message.checksum_ok else (message.checksum_value & 0xFF)
    return body + bytes([cs])


def describe(message: Message) -> str:
    """Plain words, for example 'ESC/Motor RPM 1700'."""
    if message.kind == MessageKind.CONNECTION:
        codes = message.link_codes or {}
        parts = [
            f"{comp.value} {LinkCode(codes.get(comp, LinkCode.NONE)).bits}"
            for comp in PACKAGE_SHIFT
        ]
        text = "Connection: " + ", ".join(parts)
    else:
        text = f"{message.component.value} {message.info.value} {message.value}"
    if not message.checksum_ok:
        text += " (bad checksum)"
    return text