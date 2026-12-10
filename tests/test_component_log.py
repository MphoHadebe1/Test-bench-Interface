"""
tests/test_component_log.py - Checks that component_log.py follows the rules

Purpose:
    Writes to a temporary folder with a fake clock, so the one second flush
    and the retry after a locked file are checked instantly. A file locked by
    Excel is simulated with an opener that refuses to open it.

How to run (from the protocol_monitor folder):
    python -m tests.test_component_log
    or, if that import path fails:
    python tests/test_component_log.py

What this file does NOT do:
    It opens no window and uses no COM port. It leaves nothing behind: the
    temporary folder is removed at the end.
"""

import csv
import os
import re
import sys
import tempfile
from pathlib import Path

# Lets this file also run directly (python tests/test_component_log.py)
# by making the project folder importable.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bench_core  # noqa: E402
import components  # noqa: E402
import config  # noqa: E402
import protocol  # noqa: E402
from bench_core import BenchCore  # noqa: E402
from component_log import COLUMNS, ComponentLog  # noqa: E402
from models import Component, Direction, LinkCode  # noqa: E402

ESC = Component.ESC_MOTOR
OTHERS = [Component.STROBES, Component.GPS, Component.LIDAR]
FLUSH = config.COMPONENT_CSV_FLUSH_S
TIME_FORMAT = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3}$")


class FakeClock:
    def __init__(self, start=1_000_000.0):
        self.now = start

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


def check(name, condition):
    assert condition, f"FAIL: {name}"
    print(f"PASS  {name}")


def read_rows(folder, component):
    """Every row of a component's file, read back with the csv module."""
    path = Path(folder) / components.csv_name(component)
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.reader(handle))


def data_rows(folder, component):
    return read_rows(folder, component)[1:]


def as_dict(row):
    return dict(zip(COLUMNS, row))


def rx(raw, clock=None):
    return protocol.decode(raw, direction=Direction.TO_PC,
                           time=clock() if clock else 0.0)


def tx(raw, clock=None):
    return protocol.decode(raw, direction=Direction.TO_CONVERTER,
                           time=clock() if clock else 0.0)


RPM_1700 = bytes([0x20, 0x80, 0x06, 0xA4, 0x02])      # BUILD_ORDER step 2.1
THROTTLE_40 = bytes([0x20, 0x20, 0x00, 0x28, 0x28])


def conn_message(strobes=0, gps=0, esc=0, lidar=0):
    package = (strobes << 6) | (gps << 4) | (esc << 2) | lidar
    return bytes([0x80, package, 0x80 ^ package])


class LockableOpener:
    """open(), except that chosen files refuse to open while locked."""

    def __init__(self):
        self.locked = set()          # file names that are "open in Excel"
        self.attempts = 0

    def __call__(self, path, mode="r", **kwargs):
        self.attempts += 1
        if Path(path).name in self.locked:
            raise PermissionError(13, "Permission denied", str(path))
        return open(path, mode, **kwargs)


def wire(bench, log):
    """What the runtime does with link changes: bench event -> log_link."""
    def on_event(event):
        if event.kind == bench_core.COMPONENT_CHANGED:
            log.log_link(event.component, event.data["old"], event.data["new"],
                         when=event.time, message=event.message)
    bench.subscribe(on_event)


def run():
    saved = (config.COMPONENT_CSV_BUFFER_MAX, config.COMPONENT_CSV_FLUSH_S)
    with tempfile.TemporaryDirectory() as tmp:
        try:
            run_in(tmp)
        finally:
            config.COMPONENT_CSV_BUFFER_MAX, config.COMPONENT_CSV_FLUSH_S = saved
    print("\nAll checks passed.")


def run_in(tmp):
    # 1. Start: four files, each with the header and no rows.
    folder = Path(tmp) / "run1" / "data"          # the folder does not exist yet
    clock = FakeClock()
    statuses = []
    log = ComponentLog(folder, clock=clock, on_status=statuses.append)
    for comp in Component:
        check(f"1. {components.csv_name(comp)} exists with only the header",
              read_rows(folder, comp) == [COLUMNS])
    check("1. the four file names", sorted(p.name for p in folder.iterdir())
          == ["esc_motor.csv", "gps.csv", "lidar.csv", "strobes.csv"])
    check("1. no status message", statuses == [])

    # 2. A received RPM message: one row in esc_motor.csv only.
    before = {c: (folder / components.csv_name(c)).read_bytes() for c in OTHERS}
    check("2. a received data message is kept", log.log_message(rx(RPM_1700, clock)))
    check("2. it waits in memory first", log.held(ESC) == 1
          and data_rows(folder, ESC) == [])
    clock.advance(FLUSH)
    log.tick()
    rows = data_rows(folder, ESC)
    check("2. one row in esc_motor.csv", len(rows) == 1)
    row = as_dict(rows[0])
    check("2. direction To PC, type data", row["direction"] == "To PC"
          and row["type"] == "data")
    check("2. information RPM, value 1700",
          row["information"] == "RPM" and row["value"] == "1700")
    check("2. raw hex", row["raw_hex"] == "20 80 06 A4 02")
    check("2. checksum yes, echo no, no test id",
          row["checksum_ok"] == "yes" and row["echo"] == "no" and row["test_id"] == "")
    check("2. the time has millisecond form", bool(TIME_FORMAT.match(row["time"])))
    check("2. the session has millisecond form", bool(TIME_FORMAT.match(row["session"])))
    check("2. the other three files are unchanged",
          all((folder / components.csv_name(c)).read_bytes() == before[c]
              for c in OTHERS))

    # 3. A sent throttle and its feedback share a test_id.
    log.log_message(tx(THROTTLE_40, clock), test_id=7)
    log.log_message(rx(RPM_1700, clock), test_id=7)
    log.close()
    rows = [as_dict(r) for r in data_rows(folder, ESC)]
    check("3. three rows in all", len(rows) == 3)
    check("3. the sent row is To micro with its test id",
          rows[1]["direction"] == "To micro" and rows[1]["information"] == "Throttle"
          and rows[1]["value"] == "40" and rows[1]["test_id"] == "7"
          and rows[1]["raw_hex"] == "20 20 00 28 28")
    check("3. the feedback row has the same test id",
          rows[2]["direction"] == "To PC" and rows[2]["test_id"] == "7")
    check("3. rows are in the order they happened",
          [r["direction"] for r in rows] == ["To PC", "To micro", "To PC"])
    check("3. close() writes at once, with no wait", log.held(ESC) == 0)
    check("3. after close nothing more is kept",
          log.log_message(rx(RPM_1700, clock)) is False)

    # 4. Link rows: only the components whose code changed.
    folder = Path(tmp) / "run4"
    clock = FakeClock()
    log = ComponentLog(folder, clock=clock)
    bench = BenchCore(clock=clock)
    wire(bench, log)
    bench.set_link(True)
    bench.receive(rx(conn_message(esc=0b01), clock))
    clock.advance(FLUSH)
    log.tick()
    rows = [as_dict(r) for r in data_rows(folder, ESC)]
    check("4. one link row in esc_motor.csv", len(rows) == 1)
    check("4. it is a link row: no direction, link code 01",
          rows[0]["type"] == "link" and rows[0]["direction"] == ""
          and rows[0]["information"] == "link" and rows[0]["value"] == "01")
    check("4. it carries the connection message",
          rows[0]["raw_hex"] == "80 04 84" and rows[0]["checksum_ok"] == "yes")
    check("4. no rows in the other three files",
          all(data_rows(folder, c) == [] for c in OTHERS))

    bench.receive(rx(conn_message(esc=0b11), clock))
    bench.receive(rx(conn_message(esc=0b11), clock))     # the same code again
    clock.advance(FLUSH)
    log.tick()
    rows = [as_dict(r) for r in data_rows(folder, ESC)]
    check("4. 01 -> 11 is a second link row, a repeat of 11 adds none",
          [r["value"] for r in rows] == ["01", "11"])

    bench.receive(rx(conn_message(gps=0b11, esc=0b11), clock))
    clock.advance(FLUSH)
    log.tick()
    check("4. a new component connecting adds a row to its file only",
          [r[5] for r in data_rows(folder, Component.GPS)] == ["11"]
          and len(data_rows(folder, ESC)) == 2)

    bench.set_link(False)
    clock.advance(FLUSH)
    log.tick()
    check("4. link lost: each connected component logs a change to 00",
          [r[5] for r in data_rows(folder, ESC)] == ["01", "11", "00"]
          and [r[5] for r in data_rows(folder, Component.GPS)] == ["11", "00"])
    check("4. the lost-link row has no message",
          as_dict(data_rows(folder, ESC)[2])["raw_hex"] == "")
    check("4. components that never connected stay empty",
          data_rows(folder, Component.STROBES) == []
          and data_rows(folder, Component.LIDAR) == [])
    check("4. log_link ignores a change from a code to itself",
          log.log_link(ESC, LinkCode.BOTH, LinkCode.BOTH) is False)
    log.close()

    # 5. A bad checksum and an echo are written, and flagged.
    folder = Path(tmp) / "run5"
    clock = FakeClock()
    log = ComponentLog(folder, clock=clock)
    bad = rx(RPM_1700[:-1] + bytes([RPM_1700[-1] ^ 0xFF]), clock)
    echo = rx(RPM_1700, clock)
    echo.echo = True
    log.log_message(bad)
    log.log_message(echo)
    log.log_message(rx(RPM_1700, clock), warning=True)
    log.close()
    rows = [as_dict(r) for r in data_rows(folder, ESC)]
    check("5. three rows written", len(rows) == 3)
    check("5. the bad checksum is flagged",
          rows[0]["checksum_ok"] == "no" and rows[0]["echo"] == "no"
          and rows[0]["type"] == "data")
    check("5. the echo is flagged",
          rows[1]["echo"] == "yes" and rows[1]["checksum_ok"] == "yes")
    check("5. a message that was not applied is a warning row",
          rows[2]["type"] == "warning" and rows[2]["value"] == "1700")

    # 6. Run again with the same files.
    folder = Path(tmp) / "run6"
    clock = FakeClock(1_000_000.0)
    first = ComponentLog(folder, clock=clock)
    first.log_message(rx(RPM_1700, clock))
    first.close()
    clock2 = FakeClock(1_000_500.0)
    second = ComponentLog(folder, clock=clock2)
    second.log_message(rx(RPM_1700, clock2))
    second.close()
    raw = (folder / "esc_motor.csv").read_text(encoding="utf-8")
    check("6. the header is written once", raw.count("session,time,direction") == 1)
    rows = [as_dict(r) for r in data_rows(folder, ESC)]
    check("6. old rows are kept and new ones added", len(rows) == 2)
    check("6. the two runs have different sessions",
          rows[0]["session"] != rows[1]["session"])
    check("6. an existing empty file gets its header",
          read_rows(folder, Component.GPS) == [COLUMNS])
    empty = Path(tmp) / "run6b"
    empty.mkdir()
    (empty / "gps.csv").write_bytes(b"")
    ComponentLog(empty, clock=clock)
    check("6. a zero-byte file gets the header too",
          read_rows(empty, Component.GPS) == [COLUMNS])

    # 7. A locked file: no crash, rows held, one message, then all written in order.
    folder = Path(tmp) / "run7"
    clock = FakeClock()
    opener = LockableOpener()
    statuses = []
    log = ComponentLog(folder, clock=clock, on_status=statuses.append, opener=opener)
    opener.locked.add("esc_motor.csv")
    for value in (10, 20, 30):
        message = rx(protocol.encode(_data(ESC, "RPM", value)), clock)
        log.log_message(message)
        clock.advance(0.1)
    clock.advance(FLUSH)
    log.tick()
    check("7. no crash while locked, rows are held", log.held(ESC) == 3
          and log.is_blocked(ESC))
    check("7. one status message that names the file",
          len(statuses) == 1 and "esc_motor.csv" in statuses[0])
    for _ in range(3):                      # several retries while still locked
        clock.advance(FLUSH)
        log.tick()
    check("7. still only one status message after more retries", len(statuses) == 1)
    check("7. the file has no rows yet", data_rows(folder, ESC) == [])
    log.log_message(rx(protocol.encode(_data(Component.GPS, "RPM", 5)), clock))
    clock.advance(FLUSH)
    log.tick()
    check("7. other components still write while this one is locked",
          len(data_rows(folder, Component.GPS)) == 1)
    attempts = opener.attempts
    clock.advance(FLUSH * 0.4)
    log.tick()
    check("7. no retry before the retry time", opener.attempts == attempts)
    opener.locked.clear()
    clock.advance(FLUSH)
    log.tick()
    check("7. after the lock is released all held rows are written, in order",
          [r[5] for r in data_rows(folder, ESC)] == ["10", "20", "30"])
    check("7. nothing is held and nothing was dropped",
          log.held(ESC) == 0 and log.dropped(ESC) == 0 and not log.is_blocked(ESC))
    check("7. still only one status message in total", len(statuses) == 1)
    opener.locked.add("esc_motor.csv")
    log.log_message(rx(protocol.encode(_data(ESC, "RPM", 40)), clock))
    clock.advance(FLUSH)
    log.tick()
    check("7. a second lock raises a second message", len(statuses) == 2)
    log.close()
    check("7. rows that cannot be written at close are counted as dropped",
          log.dropped(ESC) == 1)

    # 7b. A file that is locked when the program starts.
    folder = Path(tmp) / "run7b"
    folder.mkdir()
    opener = LockableOpener()
    opener.locked.add("lidar.csv")
    statuses = []
    log = ComponentLog(folder, clock=FakeClock(), on_status=statuses.append,
                       opener=opener)
    check("7b. a file that cannot be created at start does not stop the app",
          len(statuses) == 1 and "lidar.csv" in statuses[0])
    check("7b. the others were created",
          read_rows(folder, ESC) == [COLUMNS])

    # 8. More held rows than COMPONENT_CSV_BUFFER_MAX: the oldest are dropped.
    config.COMPONENT_CSV_BUFFER_MAX = 5
    folder = Path(tmp) / "run8"
    clock = FakeClock()
    opener = LockableOpener()
    log = ComponentLog(folder, clock=clock, opener=opener)
    opener.locked.add("esc_motor.csv")
    for value in range(1, 9):               # 8 rows, room for 5
        log.log_message(rx(protocol.encode(_data(ESC, "RPM", value)), clock))
    clock.advance(FLUSH)
    log.tick()
    check("8. only the newest 5 are held", log.held(ESC) == 5)
    check("8. the 3 dropped rows are counted", log.dropped(ESC) == 3)
    opener.locked.clear()
    clock.advance(FLUSH)
    log.tick()
    check("8. the newest 5 are written, oldest first",
          [r[5] for r in data_rows(folder, ESC)] == ["4", "5", "6", "7", "8"])
    check("8. other components have no drops",
          all(log.dropped(c) == 0 for c in OTHERS))
    config.COMPONENT_CSV_BUFFER_MAX = 5000

    # 9. Flush timing: within COMPONENT_CSV_FLUSH_S, and on close.
    folder = Path(tmp) / "run9"
    clock = FakeClock()
    log = ComponentLog(folder, clock=clock)
    log.log_message(rx(RPM_1700, clock))
    clock.advance(FLUSH * 0.5)
    log.tick()
    check("9. not written before the flush time", data_rows(folder, ESC) == [])
    clock.advance(FLUSH * 0.5)
    log.tick()
    check("9. written once COMPONENT_CSV_FLUSH_S has passed",
          len(data_rows(folder, ESC)) == 1)
    clock.advance(10)
    log.log_message(rx(RPM_1700, clock))
    clock.advance(FLUSH * 0.2)
    log.tick()
    check("9. a row after a quiet spell still waits its own second",
          len(data_rows(folder, ESC)) == 1)
    log.close()
    check("9. close() writes what is held", len(data_rows(folder, ESC)) == 2)

    # 10. Reading back with csv: every row has the header's column count.
    folder = Path(tmp) / "run10"
    clock = FakeClock()
    log = ComponentLog(folder, clock=clock)
    bench = BenchCore(clock=clock)
    wire(bench, log)
    bench.set_link(True)
    bench.receive(rx(conn_message(esc=0b11), clock))
    log.log_message(tx(THROTTLE_40, clock), test_id=1)
    log.log_message(rx(RPM_1700, clock), test_id=1)
    log.log_message(rx(RPM_1700, clock), warning=True)
    bench.set_link(False)
    log.close()
    every = [row for comp in Component for row in read_rows(folder, comp)]
    check("10. every row has as many columns as the header",
          all(len(row) == len(COLUMNS) for row in every))
    check("10. the header is the specified one", COLUMNS == [
        "session", "time", "direction", "type", "information", "value",
        "raw_hex", "checksum_ok", "echo", "test_id"])

    # 11. A connection message is not filed as component data.
    log = ComponentLog(Path(tmp) / "run11", clock=FakeClock())
    check("11. a connection message is not filed by log_message",
          log.log_message(rx(conn_message(esc=0b11))) is False)
    log.close()


def _data(component, kind, value):
    """A data Message ready to encode (RPM kind given by name)."""
    from models import InfoKind, Message, MessageKind
    return Message(kind=MessageKind.DATA, component=component,
                   info=InfoKind[kind], value=value)


if __name__ == "__main__":
    run()