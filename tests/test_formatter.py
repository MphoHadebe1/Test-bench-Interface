"""
tests/test_formatter.py - Checks that formatter.py gives the right output

Purpose:
    Feeds known bytes to the formatter and compares the result with the
    answer we expect. If every check passes, it prints PASS for each and
    finishes. If one fails, it stops and shows which one.

How to run (from the protocol_monitor folder):
    python -m tests.test_formatter
    or, if that import path fails:
    python tests/test_formatter.py

What this file does NOT do:
    It opens no window and uses no COM port or converter.
"""

import os
import sys

# Lets this file also run directly (python tests/test_formatter.py)
# by making the project folder importable.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from formatter import format_bytes, to_hex, to_text  # noqa: E402

# (name, input bytes, expected hex, expected text)
CASES = [
    ("Hello",          b"Hello",       "48 65 6C 6C 6F", "Hello"),
    ("CR LF",          b"\r\n",        "0D 0A",          "<CR><LF>"),
    ("Zero byte",      b"\x00",        "00",             "<NUL>"),
    ("Tab",            b"\x09",        "09",             "<TAB>"),
    ("Non-text byte",  b"\xff",        "FF",             "<0xFF>"),
    ("Unnamed control", b"\x01",       "01",             "<0x01>"),
    ("Mixed",          b"OK\r\n",      "4F 4B 0D 0A",    "OK<CR><LF>"),
    ("Empty",          b"",            "",               ""),
]


def run():
    for name, data, want_hex, want_text in CASES:
        got_hex, got_text = format_bytes(data)
        assert got_hex == want_hex, f"{name}: hex {got_hex!r} != {want_hex!r}"
        assert got_text == want_text, f"{name}: text {got_text!r} != {want_text!r}"
        assert to_hex(data) == want_hex
        assert to_text(data) == want_text
        print(f"PASS  {name:<16} {got_hex:<16} {got_text}")
    print(f"\nAll {len(CASES)} checks passed.")


if __name__ == "__main__":
    run()