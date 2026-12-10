"""
models.py - Names and data shapes for the protocol monitor

Purpose:
    Defines the words and the data shapes the whole app shares, so every
    file uses the same names for the same things.

What this file holds:
    - ConnectionState: Disconnected, Detected, Connected, Error
    - CommState: Idle, Active, Timeout
    - Direction: To PC, To micro (member TO_CONVERTER), Both
    - MessageRecord: one row in the log (time, direction, bytes, hex, text, length)
    - Counters: running totals of bytes and messages per direction, and the
      time the last data arrived

What this file does NOT do:
    It makes no decisions, reads no port and draws nothing. Other files
    (monitor_core, serial_link, the ui) use these names.
"""

from dataclasses import dataclass
from enum import Enum, IntEnum
from typing import Dict, Optional


from dataclasses import dataclass
from enum import Enum
from typing import Optional


class ConnectionState(Enum):
    DISCONNECTED = "Disconnected"
    DETECTED = "Detected"
    CONNECTED = "Connected"
    ERROR = "Error"


class CommState(Enum):
    IDLE = "Idle"
    ACTIVE = "Active"
    TIMEOUT = "Timeout"


class Direction(Enum):
    TO_PC = "To PC"
    TO_CONVERTER = "To micro"      # member name kept; the converter is only the wire
    BOTH = "Both"


@dataclass
class MessageRecord:
    """One row in the log."""
    timestamp: float          # seconds since the epoch
    direction: Direction
    raw: bytes
    hex_text: str             # e.g. "48 65 6C 6C 6F"
    text: str                 # e.g. "Hello"
    length: int               # number of bytes


@dataclass
class Counters:
    """Running totals shown in the footer."""
    bytes_to_pc: int = 0
    bytes_to_converter: int = 0
    messages_to_pc: int = 0
    messages_to_converter: int = 0
    last_to_pc_time: Optional[float] = None      # None until the first To PC chunk
    last_to_micro_time: Optional[float] = None   # None until the first To micro chunk

    @property
    def last_data_time(self):
        """The most recent chunk in either direction (None before the first)."""
        times = [t for t in (self.last_to_pc_time, self.last_to_micro_time)
                 if t is not None]
        return max(times) if times else None

    def reset(self):
        self.bytes_to_pc = 0
        self.bytes_to_converter = 0
        self.messages_to_pc = 0
        self.messages_to_converter = 0
        self.last_to_pc_time = None
        self.last_to_micro_time = None

        # ---------------------------------------------------------------------------
# Step 2.1: ADD TO YOUR EXISTING models.py
#
#  A. Make sure these imports are at the TOP of models.py (add what is missing):
#
#         from dataclasses import dataclass
#         from enum import Enum, IntEnum
#         from typing import Dict, Optional
#
#  B. PASTE everything from "class Component" down to the end at the BOTTOM
#     of models.py (after Direction, which already exists).
#
#  C. Two small edits to what you already have (see the notes at the end):
#         - Direction.TO_CONVERTER text becomes "To micro"
#         - Counters gets separate "last to PC" and "last to micro" times
# ---------------------------------------------------------------------------


class Component(Enum):
    """The four components on the test bench. The value is the display name."""
    STROBES = "Strobes"
    GPS = "GPS"
    ESC_MOTOR = "ESC/Motor"
    LIDAR = "Lidar"


class LinkCode(IntEnum):
    """Two-bit link code of one component (STRUCTURE.md section 5.5)."""
    NONE = 0b00          # no connection
    RECEIVE_ONLY = 0b01  # connected, only the PC receives
    SEND_ONLY = 0b10     # connected, only the PC sends
    BOTH = 0b11          # connected, both ways

    @property
    def pc_receives(self) -> bool:
        return self in (LinkCode.RECEIVE_ONLY, LinkCode.BOTH)

    @property
    def pc_sends(self) -> bool:
        return self in (LinkCode.SEND_ONLY, LinkCode.BOTH)

    @property
    def bits(self) -> str:
        return format(int(self), "02b")

    @property
    def words(self) -> str:
        return {
            LinkCode.NONE: "No connection",
            LinkCode.RECEIVE_ONLY: "Connected, PC receives only",
            LinkCode.SEND_ONLY: "Connected, PC sends only",
            LinkCode.BOTH: "Connected, both ways",
        }[self]


class InfoKind(Enum):
    """What a data value means. BERP is added once its meaning is known."""
    RPM = "RPM"
    THROTTLE = "Throttle"


class MessageKind(Enum):
    CONNECTION = "Connection"
    DATA = "Data"


@dataclass
class Message:
    """One message, sent or received (STRUCTURE.md section 10)."""
    kind: MessageKind
    direction: Optional["Direction"] = None   # To PC or To micro, set by the caller
    time: float = 0.0
    raw: bytes = b""
    checksum_ok: bool = True
    checksum_value: int = 0
    echo: bool = False
    # Connection message only:
    link_codes: Optional[Dict[Component, LinkCode]] = None
    # Data message only:
    component: Optional[Component] = None
    info: Optional[InfoKind] = None
    value: Optional[int] = None


class TestOutcome(Enum):
    PENDING = "Pending"
    PASSED = "Passed"
    NO_REPLY = "No reply"


@dataclass
class TestRecord:
    """A control value sent plus the micro's feedback (STRUCTURE.md section 11.4)."""
    id: int
    component: Component
    control_kind: InfoKind
    value_sent: int
    time_sent: float
    feedback_kind: Optional[InfoKind] = None
    feedback_value: Optional[int] = None
    time_replied: Optional[float] = None
    duration: Optional[float] = None
    outcome: TestOutcome = TestOutcome.PENDING


# ---------------------------------------------------------------------------
# Two edits to code you already have in models.py:
#
# 1. In the Direction enum, change the text of TO_CONVERTER to "To micro",
#    for example:   TO_CONVERTER = "To micro"
#    (keep the member name so old code keeps working).
#
# 2. In Counters, replace the single "last seen" time with two fields:
#        last_to_pc_time: Optional[float] = None
#        last_to_micro_time: Optional[float] = None
#    and update the one place in monitor_core.py that sets the old field
#    (that change is finished in step 2.5).
# ---------------------------------------------------------------------------