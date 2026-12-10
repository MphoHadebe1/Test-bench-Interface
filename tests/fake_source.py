"""
tests/fake_source.py - Made-up bytes for testing without a converter

Purpose:
    Lets us build and test the monitor before the converter is plugged in.
    It produces chunks of bytes the same way a serial port would, and can
    pause between them. Later steps (monitor_core and its test) feed these
    chunks into the app instead of real data.

What this file holds:
    - SAMPLE_CHUNKS: a short list of made-up chunks, including the Hello
      bytes used in the formatter test
    - stream(pause_s): hands out the chunks one at a time, waiting pause_s
      seconds between them (0 = no waiting)

How to run (from the protocol_monitor folder):
    python -m tests.fake_source
    or, if that import path fails:
    python tests/fake_source.py

What this file does NOT do:
    It uses no COM port, opens no window and decides nothing. It only
    produces bytes.
"""

import os
import sys
import time

# Lets this file also run directly (python tests/fake_source.py)
# by making the project folder importable.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from formatter import format_bytes  # noqa: E402

SAMPLE_CHUNKS = [
    b"Hello",        # plain text
    b"\r\n",         # carriage return + line feed
    b"\x00",         # a zero byte
    b"OK\r\n",       # a short reply
    b"\xff\xfe",     # bytes that are not text
]


def stream(pause_s=0.0):
    """Hand out the sample chunks one at a time, like a serial port would.

    Args:
        pause_s: seconds to wait after each chunk (0 means no waiting).

    Yields:
        One bytes chunk at a time.
    """
    for chunk in SAMPLE_CHUNKS:
        yield chunk
        if pause_s > 0:
            time.sleep(pause_s)


def main():
    """Print every chunk with its hex and readable text, then finish."""
    print(f"Fake source: {len(SAMPLE_CHUNKS)} chunks")
    for number, chunk in enumerate(stream(pause_s=0.2), start=1):
        hex_text, text = format_bytes(chunk)
        print(f"chunk {number}: {hex_text:<16} {text}")
    print("Done.")


if __name__ == "__main__":
    main()