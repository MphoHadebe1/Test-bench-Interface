"""
tests/test_bench_runtime.py - Checks the runtime, the fake micro and the console run

Purpose:
    Runs the real chain (Connector, SerialLink and its two threads, the fake
    micro, BenchRuntime, the bench and the CSV files) and checks the order of
    events, the CSV rows, the refusals and a lost link. It also runs the
    console tool, bench_cli.py, with the two commands from step 2.9.

How to run (from the protocol_monitor folder):
    python -m tests.test_bench_runtime
    or, if that import path fails:
    python tests/test_bench_runtime.py

What this file does NOT do:
    It opens no window and uses no COM port. It waits for short real delays
    (the fake micro answers on a real thread), about 25 seconds in all.
"""

import contextlib
import csv
import io
import os
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

# Lets this file also run directly (python tests/test_bench_runtime.py)
# by making the project folder importable.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bench_cli  # noqa: E402
import bench_core  # noqa: E402
import components  # noqa: E402
import config  # noqa: E402
from bench_runtime import BenchRuntime  # noqa: E402
from main import Connector  # noqa: E402
from models import Component, ConnectionState, Direction, InfoKind, LinkCode  # noqa: E402
from navigator import Screen  # noqa: E402
from port_watcher import DETECTED  # noqa: E402
from serial_link import SerialLink  # noqa: E402
from tests.fake_microcontroller import FakeMicrocontroller  # noqa: E402

ESC = Component.ESC_MOTOR
OTHERS = [Component.STROBES, Component.GPS, Component.LIDAR]
THROTTLE = InfoKind.THROTTLE


def check(name, condition):
    assert condition, f"FAIL: {name}"
    print(f"PASS  {name}")


def pump(runtime, condition, timeout=3.0):
    """Call process() until condition() is true. Returns whether it became true."""
    end = time.time() + timeout
    while time.time() < end:
        runtime.process()
        if condition():
            return True
        time.sleep(0.01)
    runtime.process()
    return condition()


def settle(runtime, seconds):
    """Keep calling process() for a while (to see that nothing more happens)."""
    end = time.time() + seconds
    while time.time() < end:
        runtime.process()
        time.sleep(0.01)


class Rig:
    """A runtime wired to a fake micro through a real Connector and SerialLink."""

    def __init__(self, folder, **micro_options):
        self.micro = FakeMicrocontroller(**micro_options)
        self.runtime = BenchRuntime(data_folder=folder)
        self.events = []
        self.statuses = []
        self.runtime.bench.subscribe(self.events.append)
        self.runtime.add_status_listener(self.statuses.append)
        micro = self.micro
        self.connector = Connector(
            self.runtime.monitor,
            link_factory=lambda name: SerialLink(
                name, serial_factory=lambda n, **s: micro),
            on_bytes=self.runtime.feed_bytes)
        self.runtime.set_sender(self.connector.send)
        self.folder = folder

    def start(self):
        found = SimpleNamespace(port_name="FAKE", device_name="Fake micro")
        threading.Thread(target=self.connector.on_port_event,
                         args=(DETECTED, found), daemon=True).start()
        return pump(self.runtime,
                    lambda: self.runtime.bench.link_code(ESC) != LinkCode.NONE)

    def stop(self):
        self.connector.shutdown()
        self.runtime.close()

    def rows(self, component):
        path = Path(self.folder) / components.csv_name(component)
        with path.open(newline="", encoding="utf-8") as handle:
            return [dict(zip(HEADER, row)) for row in list(csv.reader(handle))[1:]]


HEADER = ["session", "time", "direction", "type", "information", "value",
          "raw_hex", "checksum_ok", "echo", "test_id"]


def kinds(events):
    """The bench events as short tags, in order."""
    tags = []
    for event in events:
        if event.kind == bench_core.LINK_STATE:
            tags.append("link:" + ("up" if event.data["connected"] else "down"))
        elif event.kind == bench_core.MESSAGE_ADDED:
            m = event.message
            if m.kind.name == "CONNECTION":
                tags.append("msg:connection")
            else:
                tags.append(f"msg:{m.direction.value}:{m.info.value}")
        elif event.kind == bench_core.VALUE_UPDATED:
            tags.append(f"latest:{event.data['kind'].value}")
        elif event.kind == bench_core.TEST_STARTED:
            tags.append("test:started")
        elif event.kind == bench_core.TEST_FINISHED:
            tags.append("test:" + event.data["test"].outcome.value)
        elif event.kind == bench_core.COMPONENT_CHANGED:
            if event.data["old"] != event.data["new"]:
                tags.append(f"code:{event.component.value}:{event.data['new'].bits}")
        elif event.kind == bench_core.PROTOCOL_ERROR:
            tags.append("error")
    return tags


def run():
    saved = (config.STATUS_HOLD_S, config.REPLY_TIMEOUT_S, config.COMPONENT_CSV_FLUSH_S)
    config.STATUS_HOLD_S = 0
    try:
        with tempfile.TemporaryDirectory() as tmp:
            run_in(tmp)
    finally:
        config.STATUS_HOLD_S, config.REPLY_TIMEOUT_S, config.COMPONENT_CSV_FLUSH_S = saved
    print("\nAll checks passed.")


def run_in(tmp):
    # 1. Connect, send a throttle, get feedback: events in order, CSV rows in order.
    rig = Rig(Path(tmp) / "r1")
    check("1. the fake micro's connection message is applied", rig.start())
    ok, reason = rig.runtime.send(ESC, THROTTLE, 40)
    check("1. the send is accepted", ok and reason == "")
    check("1. the feedback arrives", pump(
        rig.runtime, lambda: rig.runtime.bench.state(ESC).latest.get(InfoKind.RPM) is not None))
    check("1. events in order: link, connection, code, sent, test started, "
          "feedback, latest value, test passed",
          kinds(rig.events) == [
              "link:up", "msg:connection", "code:ESC/Motor:11",
              "msg:To micro:Throttle", "test:started", "msg:To PC:RPM",
              "latest:RPM", "test:Passed"])
    state = rig.runtime.bench.state(ESC)
    check("1. the test passed: counted, with its duration and the feedback",
          (state.tests_total, state.tests_passed, state.tests_no_reply) == (1, 1, 0)
          and state.previous_test.feedback_value == 1600
          and 0 < state.previous_test.duration < 1.0)
    check("1. latest RPM is the fake micro's answer (throttle 40 -> 1600)",
          rig.runtime.bench.state(ESC).latest[InfoKind.RPM] == 1600)
    nav = rig.runtime.navigator
    check("1. the navigator opened the ESC/Motor screen when it connected alone",
          nav.screen == Screen.COMPONENT and nav.selected == ESC and nav.badges == set())
    keys = rig.runtime.series.available_series(ESC)
    check("1. the series store has Throttle (sent) and RPM (received) as two series",
          [k.label for k in keys] == ["RPM (received)", "Throttle (sent)"]
          and rig.runtime.series is rig.runtime.bench.series)
    check("1. the micro received the bytes the preview showed",
          rig.micro.written == [rig.runtime.commands.preview(ESC, THROTTLE, 40).raw])
    rig.stop()
    rows = rig.rows(ESC)
    check("1. esc_motor.csv: link, To micro throttle, To PC RPM, in that order",
          [(r["type"], r["direction"], r["information"]) for r in rows]
          == [("link", "", "link"), ("data", "To micro", "Throttle"),
              ("data", "To PC", "RPM")])
    check("1. the last two rows share a test id",
          rows[1]["test_id"] != "" and rows[1]["test_id"] == rows[2]["test_id"])
    check("1. the link row says 11 and the rows carry the bytes",
          rows[0]["value"] == "11" and rows[1]["raw_hex"] == "20 20 00 28 28"
          and rows[2]["value"] == "1600")
    check("1. the other three CSV files have no data rows",
          all(rig.rows(c) == [] for c in OTHERS))

    # 2. A refused send: the link allows receiving only.
    rig = Rig(Path(tmp) / "r2", esc_link=0b01)
    rig.start()
    ok, reason = rig.runtime.send(ESC, THROTTLE, 40)
    check("2. the send is refused", not ok)
    check("2. the reason says the link allows receiving only",
          "01" in reason and "receives only" in reason)
    check("2. the refusal is also a status line",
          rig.statuses and rig.statuses[-1].startswith("Send refused:"))
    settle(rig.runtime, 0.3)
    check("2. nothing reached the micro", rig.micro.written == [])
    check("2. nothing was recorded as sent",
          rig.runtime.bench.counters.messages_to_micro == 0)
    rig.stop()
    check("2. the CSV has only the link row",
          [r["type"] for r in rig.rows(ESC)] == ["link"])

    # 2b. Two components connect in one message: the Overview stays, both are badged.
    rig = Rig(Path(tmp) / "r2b", link_codes={Component.GPS: 0b01})
    rig.start()
    settle(rig.runtime, 0.2)
    nav = rig.runtime.navigator
    check("2b. two newly connected components: the Overview stays",
          nav.screen == Screen.OVERVIEW and nav.selected is None)
    check("2b. both are badged", nav.badges == {ESC, Component.GPS})
    nav.open_component(ESC)
    nav.back()
    rig.runtime.send_raw(bytes([0x80, 0x0C, 0x8C]))      # a connection message sent raw
    check("2b. a connection message sent by the PC does not move the screen",
          nav.screen == Screen.OVERVIEW and nav.badges == {Component.GPS})
    rig.stop()

    # 2c. The link is lost and comes back: the component is newly connected again.
    rig = Rig(Path(tmp) / "r2c")
    rig.start()
    rig.runtime.navigator.back()
    rig.runtime.bench.set_link(False)
    rig.runtime.bench.set_link(True)
    rig.runtime.feed_bytes(bytes([0x80, 0x0C, 0x8C]))
    check("2c. after a lost link the same connection message focuses the ESC/Motor again",
          pump(rig.runtime, lambda: rig.runtime.navigator.selected == ESC))
    rig.stop()

    # 3. Sending with no sender set, and before the link is up.
    lonely = BenchRuntime(data_folder=Path(tmp) / "r3")
    ok, reason = lonely.send(ESC, THROTTLE, 40)
    check("3. no sender: refused with a reason", not ok and reason != "")
    lonely.close()

    # 4. Two quick sends: each feedback carries the id of its own send.
    rig = Rig(Path(tmp) / "r4")
    rig.start()
    rig.runtime.send(ESC, THROTTLE, 10)
    rig.runtime.send(ESC, THROTTLE, 20)
    check("4. both replies arrive", pump(
        rig.runtime, lambda: rig.runtime.bench.counters.messages_to_pc >= 3))
    rig.stop()
    rows = [r for r in rig.rows(ESC) if r["type"] == "data"]
    sent = [r for r in rows if r["direction"] == "To micro"]
    got = [r for r in rows if r["direction"] == "To PC"]
    check("4. the sends have different ids", sent[0]["test_id"] != sent[1]["test_id"])
    check("4. feedback ids follow the sends in order",
          [g["test_id"] for g in got] == [s["test_id"] for s in sent])
    check("4. 400 and 800 rpm", [g["value"] for g in got] == ["400", "800"])

    # 5. A silent micro: the send is recorded, no feedback, no id on a late reply.
    config.REPLY_TIMEOUT_S = 0.3
    rig = Rig(Path(tmp) / "r5", silent=True)
    rig.start()
    rig.runtime.send(ESC, THROTTLE, 40)
    settle(rig.runtime, 0.5)
    check("5. a silent micro: no feedback arrived",
          rig.runtime.bench.state(ESC).latest == {})
    rig.micro.silent = False            # now it answers, but too late for that send
    rig.micro._react(rig.micro.received[0])
    check("5. the test ends as no reply", pump(
        rig.runtime, lambda: rig.runtime.bench.state(ESC).tests_no_reply == 1))
    check("5. the late reply arrives", pump(
        rig.runtime, lambda: InfoKind.RPM in rig.runtime.bench.state(ESC).latest))
    check("5. the late reply did not pass the test",
          rig.runtime.bench.state(ESC).tests_passed == 0)
    rig.stop()
    rows = [r for r in rig.rows(ESC) if r["type"] == "data"]
    check("5. the sent row has an id, the late reply has none",
          rows[0]["test_id"] != "" and rows[1]["test_id"] == "")
    config.REPLY_TIMEOUT_S = 2.0

    # 6. Bad checksum reply: counted, flagged, no id.
    rig = Rig(Path(tmp) / "r6", bad_checksum=True)
    rig.start()
    rig.runtime.send(ESC, THROTTLE, 40)
    check("6. the bad reply is counted", pump(
        rig.runtime, lambda: rig.runtime.bench.counters.bad_checksums == 1))
    check("6. the latest value was not updated",
          rig.runtime.bench.state(ESC).latest == {})
    rig.stop()
    rows = [r for r in rig.rows(ESC) if r["type"] == "data"]
    check("6. the CSV row is flagged and has no test id",
          rows[1]["checksum_ok"] == "no" and rows[1]["test_id"] == "")

    # 7. Half a message: dropped after the frame timeout, reported once.
    rig = Rig(Path(tmp) / "r7", half_message=True)
    rig.start()
    rig.runtime.send(ESC, THROTTLE, 40)
    check("7. the half message is reported as malformed", pump(
        rig.runtime, lambda: rig.runtime.bench.counters.malformed_frames == 1,
        timeout=3.0))
    settle(rig.runtime, 0.6)
    check("7. it is reported once", rig.runtime.bench.counters.malformed_frames == 1)
    rig.stop()

    # 8. send_raw: whole message is recorded; junk is only in the raw log.
    rig = Rig(Path(tmp) / "r8")
    rig.start()
    raw = bytes([0x20, 0x20, 0x00, 0x28, 0x28])
    ok, _ = rig.runtime.send_raw(raw)
    check("8. a raw send is accepted with no rules", ok)
    check("8. it is recorded as a sent message",
          rig.runtime.bench.counters.messages_to_micro == 1)
    ok, _ = rig.runtime.send_raw(bytes([0xFF, 0xFF]))
    check("8. junk bytes are accepted too", ok)
    check("8. junk is not recorded as a message, and a status line says so",
          rig.runtime.bench.counters.messages_to_micro == 1
          and any("raw log only" in s for s in rig.statuses))
    rows = rig.runtime.monitor.get_rows()
    sent_in_raw_log = b"".join(
        r.raw for r in rows if r.direction == Direction.TO_CONVERTER)
    check("8. both are in the raw log as To micro, in order",
          sent_in_raw_log == raw + bytes([0xFF, 0xFF]))
    rig.stop()

    # 9. The cable is pulled: link lost, codes to 00, sends refused.
    rig = Rig(Path(tmp) / "r9")
    rig.start()
    rig.micro.unplug()
    check("9. the bench sees the link lost", pump(
        rig.runtime, lambda: not rig.runtime.bench.link_connected))
    check("9. the ESC/Motor link code is 00",
          rig.runtime.bench.link_code(ESC) == LinkCode.NONE)
    ok, reason = rig.runtime.send(ESC, THROTTLE, 40)
    check("9. a send after the loss is refused", not ok and reason != "")
    rig.stop()
    check("9. the CSV has the link going up then down",
          [r["value"] for r in rig.rows(ESC) if r["type"] == "link"] == ["11", "00"])

    # 9b. The cable is pulled with a test pending: it ends as no reply at once.
    rig = Rig(Path(tmp) / "r9b", silent=True)
    rig.start()
    rig.runtime.send(ESC, THROTTLE, 40)
    check("9b. a test is pending", len(rig.runtime.bench.pending_tests(ESC)) == 1)
    rig.micro.unplug()
    check("9b. the link is lost and the pending test ends as no reply", pump(
        rig.runtime, lambda: rig.runtime.bench.state(ESC).tests_no_reply == 1,
        timeout=1.5))
    check("9b. well before REPLY_TIMEOUT_S", rig.runtime.bench.state(
        ESC).previous_test.duration < config.REPLY_TIMEOUT_S)
    rig.stop()

    # 10. A status raised before anyone listens is handed over later.
    runtime = BenchRuntime(data_folder=Path(tmp) / "r10")
    runtime._status("said early")
    heard = []
    runtime.add_status_listener(heard.append)
    runtime._status("said later")
    check("10. the early status line is replayed to the first listener",
          heard == ["said early", "said later"])
    runtime.close()

    # 10b. Link 10: the PC may send but does not apply what comes back.
    rig = Rig(Path(tmp) / "r10b", esc_link=0b10)
    rig.start()
    ok, _ = rig.runtime.send(ESC, THROTTLE, 40)
    check("10b. the PC may send on link 10", ok)
    check("10b. the reply is counted as not applied", pump(
        rig.runtime, lambda: rig.runtime.bench.counters.data_not_applied == 1))
    check("10b. the latest value was not updated",
          rig.runtime.bench.state(ESC).latest == {})
    rig.stop()
    rows = [r for r in rig.rows(ESC) if r["direction"] == "To PC" and r["type"] != "link"]
    check("10b. the CSV row for it is a warning with no test id",
          len(rows) == 1 and rows[0]["type"] == "warning" and rows[0]["test_id"] == "")

    # 10c. An echoed throttle is not the feedback: only the RPM reply claims the test.
    rig = Rig(Path(tmp) / "r10c", echo=True)
    rig.start()
    rig.runtime.send(ESC, THROTTLE, 40)
    check("10c. the echo and the reply both arrive", pump(
        rig.runtime, lambda: rig.runtime.bench.counters.messages_to_pc >= 3))
    rig.stop()
    rows = [r for r in rig.rows(ESC) if r["type"] == "data"]
    check("10c. rows: sent, echoed throttle, RPM reply",
          [(r["direction"], r["information"]) for r in rows]
          == [("To micro", "Throttle"), ("To PC", "Throttle"), ("To PC", "RPM")])
    check("10c. the echoed throttle has no test id and is flagged echo",
          rows[1]["test_id"] == "" and rows[1]["echo"] == "yes"
          and rows[1]["type"] == "data" and rows[0]["echo"] == "no"
          and rows[2]["echo"] == "no")
    check("10c. the echo is counted, and not applied",
          rig.runtime.bench.counters.echoes == 1
          and InfoKind.THROTTLE not in rig.runtime.bench.state(ESC).latest)
    check("10c. the test passed on the RPM reply",
          rig.runtime.bench.state(ESC).tests_passed == 1)
    check("10c. the RPM reply carries the id of the send",
          rows[2]["test_id"] == rows[0]["test_id"] != "")

    # 11. The console run, step 2.9 commands.
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = bench_cli.main(["--fake", "--send", "esc", "throttle", "40",
                               "--seconds", "1.5",
                               "--data-folder", str(Path(tmp) / "cli1")])
    text = out.getvalue()
    check("11. the console run ends cleanly", code == 0 and "Done." in text)
    order = ["Link connected", "Connection: Strobes 00, GPS 00, ESC/Motor 11",
             "Screen: opened ESC/Motor (it just connected)",
             "To micro  20 20 00 28 28", "bits 00100000 00100000 00000000 00101000 00101000",
             "To PC     20 80 06 40 E6", "Latest ESC/Motor RPM = 1600",
             "Test 1 PASSED: ESC/Motor Throttle 40 -> RPM 1600", "Done."]
    positions = [text.find(item) for item in order]
    check("11. every expected line is there", all(p >= 0 for p in positions))
    check("11. in the order of the pass criteria", positions == sorted(positions))
    with (Path(tmp) / "cli1" / "esc_motor.csv").open(newline="") as handle:
        rows = list(csv.reader(handle))[1:]
    check("11. CSV: link, To micro throttle, To PC RPM, same test id on the last two",
          [(r[3], r[2]) for r in rows] == [("link", ""), ("data", "To micro"), ("data", "To PC")]
          and rows[1][9] != "" and rows[1][9] == rows[2][9])
    for name in ("gps", "lidar", "strobes"):
        with (Path(tmp) / "cli1" / f"{name}.csv").open(newline="") as handle:
            check(f"11. {name}.csv has no data rows", len(list(csv.reader(handle))) == 1)

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        bench_cli.main(["--fake", "--esc-link", "01", "--send", "esc", "throttle", "40",
                        "--seconds", "1.5", "--data-folder", str(Path(tmp) / "cli2")])
    text = out.getvalue()
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        bench_cli.main(["--fake", "--silent", "--send", "esc", "throttle", "40",
                        "--seconds", "3.5", "--data-folder", str(Path(tmp) / "cli6")])
    check("11. a silent micro: the test ends with NO REPLY after about 2 seconds",
          "Test 1 NO REPLY: ESC/Motor Throttle 40" in out.getvalue()
          and "after 2.0" in out.getvalue() and "PASSED" not in out.getvalue())
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        bench_cli.main(["--fake", "--echo", "--send", "esc", "throttle", "40",
                        "--seconds", "1.5", "--data-folder", str(Path(tmp) / "cli7")])
    check("11. with an echoing micro the echo is marked and counted",
          "ESC/Motor Throttle 40 (echo)" in out.getvalue()
          and "echoes: 1" in out.getvalue() and "PASSED" in out.getvalue())
    check("11. with link 01 the console says the send was refused, and why",
          "Send refused" in text and "receives only" in text)
    check("11. and nothing was sent", "To micro  " not in text)
    # (the real-converter path needs hardware, so it is not run here)

    # 12. Command line errors exit with a message and run nothing.
    for argv in (["--send", "foo", "throttle", "1"], ["--esc-link", "5"],
                 ["--send", "esc", "throttle", "x"], ["--send-raw", "zz"],
                 ["--seconds", "0"]):
        err = io.StringIO()
        try:
            with contextlib.redirect_stderr(err):
                bench_cli.parse_args(argv)
            check(f"12. {argv} is refused", False)
        except SystemExit as exit_:
            check(f"12. {argv} is refused with a message",
                  exit_.code == 2 and "error" in err.getvalue())


if __name__ == "__main__":
    run()