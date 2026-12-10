"""
config.py - Settings for the protocol monitor

Purpose:
    One place for every fixed value the app uses, so nothing is typed
    directly into other files. To change the app's behaviour, change it here.

What this file holds:
    - Serial link settings: baud rate, data bits, parity, stop bits
    - Timing limits: message gap, idle limit, timeout
    - How to recognise the protocol converter (CH344 chip and USB IDs) and which
      of its four channels (A to D) to read
    - Display limit: the most log rows kept on screen
    - settings_label(): returns the link settings as text, e.g. "9600 8N1"

What this file does NOT do:
    It contains no logic, opens no window and touches no COM port.
"""

# --- Serial link settings (shown as "9600 8N1") ---
BAUD_RATE = 9600
DATA_BITS = 8
PARITY = "N"        # "N" none, "E" even, "O" odd
STOP_BITS = 1

# --- Timing, in seconds ---
MESSAGE_GAP_S = 0.050   # chunks closer than this belong to one message row
IDLE_LIMIT_S = 1.0      # no data for this long -> Idle
TIMEOUT_S = 5.0         # no data for this long -> Timeout

# --- How to recognise the converter ---
CONVERTER_CHIP = "CH344"      # looked for in the port description
CONVERTER_VID = 0x1A86        # CH344 USB vendor ID (WCH)
CONVERTER_PID = 0x55D5        # CH344 USB product ID
# The CH344 has four channels, A to D. Each is its own COM port with the same
# USB IDs, and the app reads one of them.
#   CONVERTER_CHANNEL  which channel to read: "A", "B", "C" or "D". It is found
#                      by its position on the USB device, so it still works if
#                      Windows gives the converter different COM numbers.
#   CONVERTER_COM_NAME None normally. Only set a port name, e.g. "COM5", to force
#                      one specific port; it then overrides CONVERTER_CHANNEL.
CONVERTER_CHANNEL = "D"
CONVERTER_COM_NAME = None

# --- Display ---
MAX_LOG_ROWS = 1000

# --- Window timing (added in Step 9) ---
UI_POLL_MS = 50         # how often the window ticks the core and drains events
STATUS_HOLD_S = 0.4     # how long Detected / Error stay on screen so they can be seen
ARROW_FLASH_S = 0.8     # how long the diagram light stays in "bytes moving" mode after the last row


def settings_label():
    """Return the link settings as one short label, e.g. '9600 8N1'."""
    return f"{BAUD_RATE} {DATA_BITS}{PARITY}{STOP_BITS}"

# ---------------------------------------------------------------------------
# Step 2.1: PASTE THESE LINES AT THE BOTTOM OF YOUR EXISTING config.py
# (STRUCTURE.md section 13). Settings only, no logic.
# ---------------------------------------------------------------------------

# Message assembly and tests
FRAME_TIMEOUT_S = 0.5        # discard a half message after this long
REPLY_TIMEOUT_S = 2.0        # a test with no feedback after this long is "no reply"
ECHO_WINDOW_S = 0.5          # a received copy of the last sent message within this time is an echo

# Sending
WRITE_TIMEOUT_S = 1.0        # a write that takes longer counts as a lost port
SEND_QUEUE_MAX = 100         # most messages waiting to be written
PORT_RETRY_S = 2.0           # delay between retries when the port is busy

# Limits kept in memory / on disk
SERIES_MAX_POINTS = 5000     # points kept per series
TEST_HISTORY_MAX = 200       # tests kept per component on disk
MESSAGE_HISTORY_MAX = 500    # messages kept per component in memory

# Files
BENCH_STATE_FILE = "data/bench_state.json"   # where the persistent state is saved
COMPONENT_DATA_FOLDER = "data"               # folder for the four component CSV files
COMPONENT_CSV_FLUSH_S = 1.0                  # how often buffered rows are written to disk
COMPONENT_CSV_BUFFER_MAX = 5000              # rows held in memory when a CSV file cannot be written