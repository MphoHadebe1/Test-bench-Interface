"""
tests/test_component_screen.py - Checks the middle panel of the component screen (step 3.5)

Purpose:
    Part A proves the pure helpers of ui/component_screen.py with no window:
    how a typed value is read, how a history entry becomes a Messages line,
    and how the test line reads.
    Part B builds the real screen against a real BenchRuntime (no port, a fake
    sender) and drives it like a user: it types values, presses Send, and feeds
    in the micro's replies. It needs a display; with none (a server without a
    screen) it says so and skips, and Part A still decides pass or fail.
    On Linux without a screen, run it as:  xvfb-run -a python -m tests.test_component_screen

How to run (from the protocol_monitor folder):
    python -m tests.test_component_screen
    or, if that import path fails:
    python tests/test_component_screen.py

What this file does NOT do:
    It uses no COM port and no converter. CSV files and the saved state go to
    a temporary folder that is removed afterwards.
"""

import os
import sys
import tempfile

# Lets this file also run directly by making the project folder importable.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import protocol  # noqa: E402
from bench_core import HistoryEntry  # noqa: E402
from models import (Component, Direction, InfoKind, Message,  # noqa: E402
                    MessageKind, TestOutcome, TestRecord)
from ui import component_screen as cs  # noqa: E402

ESC = Component.ESC_MOTOR
THROTTLE_40_HEX = "20 20 00 28 28"
THROTTLE_40_BITS = "00100000 00100000 00000000 00101000 00101000"

_failed = []


def check(name, condition):
    print(("PASS  " if condition else "FAIL  ") + name)
    if not condition:
        _failed.append(name)


# ----- helpers for part B -----

def conn(strobes=0, gps=0, esc=0, lidar=0):
    package = (strobes << 6) | (gps << 4) | (esc << 2) | lidar
    return protocol.decode(bytes([0x80, package, 0x80 ^ package]),
                           direction=Direction.TO_PC, time=0.0)


def rpm(value):
    body = bytes([0x20, 0x80, value >> 8, value & 0xFF])
    return protocol.decode(body + bytes([protocol.checksum(body)]),
                           direction=Direction.TO_PC, time=0.0)


def box_text(screen):
    return screen._messages.get("1.0", "end")


# ----- part A: pure helpers -----

def part_a():
    check("A1. '40' is read as the number 40", cs.parse_value("40") == 40)
    check("A1. spaces around a number are ignored", cs.parse_value("  7 ") == 7)
    check("A1. a negative number is read as a number", cs.parse_value("-5") == -5)
    check("A1. '40.5' stays text, so the preview can refuse it",
          cs.parse_value("40.5") == "40.5")
    check("A1. '4_0' stays text (Python's int() would accept it)",
          cs.parse_value("4_0") == "4_0")
    check("A1. empty and words stay text",
          cs.parse_value("") == "" and cs.parse_value("abc") == "abc")

    sent = protocol.decode(bytes.fromhex("2020002828"),
                           direction=Direction.TO_CONVERTER, time=1_700_000_000.0)
    when, arrow, rest, kind = cs.conversation_parts(
        HistoryEntry(1_700_000_000.0, sent, protocol.describe(sent)))
    check("A2. a sent message has the right arrow", arrow == cs.ARROW_TO_MICRO)
    check("A2. it names the direction and the message",
          "To micro" in rest and "ESC/Motor Throttle 40" in rest)
    check("A2. it is a normal line, with a time of day to the millisecond",
          kind == cs.LINE_NORMAL and len(when) == len("22:13:20.000"))

    got = protocol.decode(bytes([0x20, 0x80, 0x06, 0xA4, 0x20 ^ 0x80 ^ 0x06 ^ 0xA4]),
                          direction=Direction.TO_PC, time=0.0)
    _, arrow, rest, kind = cs.conversation_parts(
        HistoryEntry(0.0, got, protocol.describe(got)))
    check("A2. a received message has the left arrow", arrow == cs.ARROW_TO_PC)
    check("A2. it reads 'To PC ... RPM 1700'", "To PC" in rest and "RPM 1700" in rest)

    bad = protocol.decode(bytes([0x20, 0x80, 0x06, 0xA4, 0x00]),
                          direction=Direction.TO_PC, time=0.0)
    _, _, rest, kind = cs.conversation_parts(
        HistoryEntry(0.0, bad, protocol.describe(bad), "Bad checksum, not applied"))
    check("A2. a bad checksum is a red line that carries its warning",
          kind == cs.LINE_BAD and "Bad checksum" in rest)

    echo = protocol.decode(bytes.fromhex("2020002828"),
                           direction=Direction.TO_PC, time=0.0)
    echo.echo = True
    _, _, _, kind = cs.conversation_parts(HistoryEntry(0.0, echo, "x (echo)"))
    check("A2. an echo is its own kind", kind == cs.LINE_ECHO)

    _, _, rest, kind = cs.conversation_parts(
        HistoryEntry(0.0, got, "GPS RPM 1", "GPS sent data while its link is 00, not applied"))
    check("A2. data that was not applied is an amber warning line",
          kind == cs.LINE_WARNING and "not applied" in rest)

    _, arrow, _, _ = cs.conversation_parts(HistoryEntry(0.0, None, "note"))
    check("A2. an entry with no message still makes a line", arrow == "\u00b7")

    text, kind = cs.result_line(0, None)
    check("A3. no test yet", text == "No test yet" and kind == cs.TEST_NONE)
    text, kind = cs.result_line(1, None)
    check("A3. one pending test", "Waiting" in text and kind == cs.TEST_PENDING)
    text, kind = cs.result_line(3, None)
    check("A3. several pending tests are counted", "3 tests" in text)
    passed = TestRecord(1, ESC, InfoKind.THROTTLE, 40, 100.0, InfoKind.RPM, 1600,
                        100.06, 0.06, TestOutcome.PASSED)
    text, kind = cs.result_line(0, passed)
    check("A3. a passed test shows the card's summary",
          kind == cs.TEST_PASSED and text == "Throttle 40 \u2192 RPM 1600, Passed, 0.06 s")
    silent = TestRecord(2, ESC, InfoKind.THROTTLE, 40, 200.0, duration=2.0,
                        outcome=TestOutcome.NO_REPLY)
    text, kind = cs.result_line(0, silent)
    check("A3. a test with no reply says so",
          kind == cs.TEST_NO_REPLY and "No reply" in text)
    text, kind = cs.result_line(1, passed)
    check("A3. a pending test wins over the previous one", kind == cs.TEST_PENDING)


# ----- part B: the real screen -----

def part_b():
    import customtkinter as ctk
    import tkinter
    from bench_runtime import BenchRuntime

    try:
        root = ctk.CTk()
    except tkinter.TclError as error:
        print(f"SKIP  part B needs a display ({error})")
        return
    root.withdraw()

    with tempfile.TemporaryDirectory() as folder:
        runtime = BenchRuntime(data_folder=folder)
        written = []
        runtime.set_sender(lambda data: (written.append(bytes(data)) or True, ""))
        bench = runtime.bench
        bench.set_link(True)
        bench.receive(conn(esc=0b11))

        screen = cs.ComponentScreen(root, lambda: None, runtime)
        screen.pack(fill="both", expand=True)
        screen.show_component(ESC)

        def redraw():
            screen.refresh(bench.states)
            root.update()

        redraw()
        row = screen._rows[0]
        label = lambda widget: widget.cget("text")  # noqa: E731

        # B1. The controls come from the profile.
        check("B1. the ESC/Motor has exactly one control row, Throttle",
              len(screen._rows) == 1 and row.spec.kind == InfoKind.THROTTLE)
        check("B1. it starts at the profile's default", row.var.get() == "0")
        check("B1. the RPM reading is there and empty", label(screen._readings[InfoKind.RPM][0]) == cs.NO_VALUE)

        # B2. The bits follow the value and equal preview().
        row.var.set("40")
        redraw()
        preview = runtime.commands.preview(ESC, InfoKind.THROTTLE, 40)
        check("B2. the bits shown equal what preview() returns",
              label(screen._bits) == f"{preview.hex_text}\n{preview.bits}")
        check("B2. and they are the known bytes",
              THROTTLE_40_HEX in label(screen._bits) and THROTTLE_40_BITS in label(screen._bits))
        check("B2. Send is enabled (link 11, value ok)", row.send_button.cget("state") == "normal")
        check("B2. no reason is shown", label(screen._note) == "")

        # B3. Slider and number box follow each other.
        row._slider_moved(55)
        check("B3. moving the slider writes the number box", row.var.get() == "55")
        row.var.set("70")
        check("B3. typing a number moves the slider", round(row.slider.get()) == 70)
        row.var.set("40")

        # B4. A value outside the range, text, or empty: reason shown, Send off.
        for typed, needle in (("150", "between 0 and 100"), ("-1", "between 0 and 100"),
                              ("abc", "whole number"), ("", "whole number"),
                              ("40.5", "whole number")):
            row.var.set(typed)
            redraw()
            check(f"B4. '{typed}': Send disabled and the reason says '{needle}'",
                  row.send_button.cget("state") == "disabled"
                  and needle in label(screen._note) and label(screen._bits) == "")
        row.var.set("40")

        # B5. Send: the bytes go out, a To micro line appears, a test is pending.
        redraw()
        row.send_button.invoke()
        redraw()
        check("B5. exactly the previewed bytes were written", written == [preview.raw])
        check("B5. the Messages box shows a green-arrow To micro line",
              cs.ARROW_TO_MICRO in box_text(screen) and "To micro" in box_text(screen)
              and "ESC/Motor Throttle 40" in box_text(screen))
        check("B5. the test line says it is waiting", "Waiting" in label(screen._test_label))

        # B6. The micro's feedback: reading, arrow, test passed.
        bench.receive(rpm(1600))
        redraw()
        check("B6. the RPM reading updates", label(screen._readings[InfoKind.RPM][0]) == "1600 rpm")
        check("B6. a To PC line with the left arrow is added",
              cs.ARROW_TO_PC in box_text(screen) and "RPM 1600" in box_text(screen))
        check("B6. the test line says Passed", "Passed" in label(screen._test_label))
        check("B6. each message is drawn once: two lines so far",
              len(box_text(screen).strip().split("\n")) == 2)

        # B7. No reply after the timeout.
        row.send_button.invoke()
        redraw()
        bench.set_link(False)           # ends the pending test as no reply, at once
        redraw()
        check("B7. a lost link ends the test as no reply", "No reply" in label(screen._test_label))

        # B8. Link lost: Send disabled and the reason says the link is not Connected.
        check("B8. Send is disabled when the link is lost",
              row.send_button.cget("state") == "disabled")
        check("B8. the reason says so", "not Connected" in label(screen._note))
        before = len(written)
        row.send_button.invoke()
        check("B8. pressing a disabled Send writes nothing", len(written) == before)

        # B9. Link 01 (PC receives only): Send disabled, reason names the link.
        bench.set_link(True)
        bench.receive(conn(esc=0b01))
        redraw()
        check("B9. at link 01 Send is disabled", row.send_button.cget("state") == "disabled")
        check("B9. the reason names the link bits", "01" in label(screen._note)
              and "may not send" in label(screen._note))
        check("B9. the bits are still shown (preview ignores the link)",
              THROTTLE_40_HEX in label(screen._bits))
        bench.receive(conn(esc=0b10))
        redraw()
        check("B9. at link 10 Send is enabled again", row.send_button.cget("state") == "normal")

        # B10. A refusal from the backend is written on the screen.
        runtime.set_sender(lambda data: (False, "The send queue is full (100 waiting). Nothing was sent."))
        before = bench.counters.messages_to_micro
        row.send_button.invoke()
        redraw()
        check("B10. a backend refusal is shown", "queue is full" in label(screen._note))
        check("B10. nothing was recorded", bench.counters.messages_to_micro == before)
        row.var.set("41")
        redraw()
        check("B10. editing the value clears the old refusal", label(screen._note) == "")
        runtime.set_sender(lambda data: (written.append(bytes(data)) or True, ""))

        # B11. Components with no controls.
        for other in (Component.STROBES, Component.GPS, Component.LIDAR):
            screen.show_component(other)
            redraw()
            texts = [w.cget("text") for w in screen._controls_frame.winfo_children()]
            check(f"B11. {other.value}: 'No user controls defined yet' and no Send control",
                  texts == ["No user controls defined yet"] and screen._rows == [])
            check(f"B11. {other.value}: no bits and no link note", label(screen._bits) == ""
                  and label(screen._note) == "")

        # B12. Switching back rebuilds the ESC/Motor and its messages.
        screen.show_component(ESC)
        redraw()
        check("B12. the ESC/Motor controls are back", len(screen._rows) == 1)
        check("B12. its earlier messages are drawn again", "ESC/Motor Throttle 40" in box_text(screen))

        # B13. Data from a component whose link does not let the PC receive (10)
        # is shown with its warning; then a fast stream stays bounded.
        bench.receive(rpm(7))
        redraw()
        check("B13. data at link 10 is shown with 'not applied'",
              "RPM 7   ! ESC/Motor sent data while its link is 10, not applied" in box_text(screen))
        check("B13. and the RPM reading did not change", label(screen._readings[InfoKind.RPM][0]) == "1600 rpm")
        bench.receive(conn(esc=0b11))
        for value in range(cs.SHOWN_MESSAGES + 50):
            bench.receive(rpm(value))
        redraw()
        lines = box_text(screen).strip().split("\n")
        check("B13. the Messages box keeps exactly SHOWN_MESSAGES lines",
              len(lines) == cs.SHOWN_MESSAGES)
        check("B13. the newest line is the last one",
              lines[-1].endswith(f"RPM {cs.SHOWN_MESSAGES + 49}"))

        runtime.close()
    root.destroy()


def main():
    part_a()
    part_b()
    print()
    if _failed:
        print(f"{len(_failed)} check(s) FAILED")
        sys.exit(1)
    print("All checks passed")


if __name__ == "__main__":
    main()