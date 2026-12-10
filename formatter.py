"""
formatter.py - Turns raw bytes into hex text and readable text

Purpose:
    Gives the log two views of the same data: the exact bytes in hex, and
    a human-readable version. The rest of the app calls this file and
    never formats bytes itself.

What this file holds:
    - to_hex(data):      b"Hello" -> "48 65 6C 6C 6F"
    - to_text(data):     b"Hello" -> "Hello"
                         b"\\r\\n"   -> "<CR><LF>"
                         b"\\x00"   -> "<NUL>"
                         b"\\xff"   -> "<0xFF>"
    - format_bytes(data): returns (hex_text, readable_text) together

Rules for readable text:
    - Printable ASCII (space to ~) is shown as the character itself.
    - Common control bytes are shown by name, e.g. <CR>, <LF>, <NUL>.
    - Any other byte (including values above 0x7F) is shown as <0xHH>,
      so nothing is ever hidden or lost.

What this file does NOT do:
    It reads no port, keeps no state and draws nothing.
"""

# Names for the control bytes people meet most often on serial links.
CONTROL_NAMES = {
    0x00: "NUL",
    0x07: "BEL",
    0x08: "BS",
    0x09: "TAB",
    0x0A: "LF",
    0x0D: "CR",
    0x1B: "ESC",
    0x7F: "DEL",
}


def to_hex(data):
    """Return the bytes as uppercase hex pairs separated by spaces.

    Args:
        data: the bytes to show.

    Returns:
        A string such as "48 65 6C 6C 6F", or "" for empty data.
    """
    return " ".join(f"{b:02X}" for b in data)


def to_text(data):
    """Return a readable version of the bytes, with nothing hidden.

    Args:
        data: the bytes to show.

    Returns:
        A string where printable characters appear as themselves and every
        other byte appears as <NAME> or <0xHH>.
    """
    parts = []
    for b in data:
        if 0x20 <= b <= 0x7E:
            parts.append(chr(b))
        elif b in CONTROL_NAMES:
            parts.append(f"<{CONTROL_NAMES[b]}>")
        else:
            parts.append(f"<0x{b:02X}>")
    return "".join(parts)


def format_bytes(data):
    """Return both views of the bytes at once.

    Args:
        data: the bytes to show.

    Returns:
        A tuple (hex_text, readable_text).
    """
    return to_hex(data), to_text(data)