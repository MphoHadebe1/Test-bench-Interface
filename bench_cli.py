"""
bench_cli.py - Runs the whole backend from the console, with the fake micro or the real one

Purpose:
    Proves the backend works before any window exists: connect, send a value
    through the rules, get feedback, and write the CSV files. It prints what
    the bench sees, line by line, in the order it happens.

How to run (from the protocol_monitor folder):
    python bench_cli.py --fake --send esc throttle 40 --seconds 3
    python bench_cli.py --fake --esc-link 01 --send esc throttle 40 --seconds 3
    python bench_cli.py --send-raw "20 20 00 28 28" --seconds 3     (real converter)

Options:
    --fake                 use the fake micro (tests/fake_microcontroller.py)
                           instead of the real converter
    --silent               the fake micro never replies
    --echo                 the fake micro echoes every byte the PC writes
    --bad-checksum         the fake micro's replies have a wrong checksum
    --half-message         the fake micro's replies are cut short
    --esc-link CODE        the fake micro's ESC/Motor link code, two bits:
                           00, 01, 10 or 11 (default 11)
    --send COMPONENT KIND VALUE
                           send a value through the sending rules once the
                           first connection message has arrived, for example
                           --send esc throttle 40. A refusal is printed with
                           its reason.
    --send-raw "HEX BYTES" send bytes with no rules, as soon as the link is
                           connected, for example --send-raw "20 20 00 28 28"
    --seconds N            run for N seconds, then stop cleanly (default 5)
    --data-folder PATH     where the component CSV files go (default: the
                           data folder next to the program)

What it prints (one line each, with the seconds since start):
    Link connected / Link LOST
    To PC / To micro lines: the bytes in hex, and the plain-words reading;
        To micro lines also show the bits
    <component> link 00 -> 11 (words): a link code changed
    Latest <component> <kind> = <value>: a latest value updated
    Test N started / PASSED / NO REPLY: a sent control value and what came
        back (no reply is reported after REPLY_TIMEOUT_S, 2 s by default)
    Screen: ...: the navigator opened a component's screen by itself, or put
        a badge on components that connected (step 2.12)
    (echo) at the end of a To PC line: the PC received a copy of what it
        had just sent; it is counted but not applied
    ! ...: a bad checksum, malformed bytes, or data that was not applied
    Status: ...: a line meant for the user, for example Send refused

What this file does NOT do:
    It draws no window and keeps no state of its own. All of the work is done
    by bench_runtime and the pieces under it.
"""

import argparse
import re
import sys
import threading
import time
from types import SimpleNamespace

import bench_core
import navigator
from bench_runtime import BenchRuntime
from component_log import format_time
from main import Connector
from models import Component, Direction, InfoKind, MessageKind, TestOutcome
from port_watcher import DETECTED, PortWatcher
from serial_link import SerialLink

POLL_S = 0.02       # how often the console loop calls process()

COMPONENT_NAMES = {
    "esc": Component.ESC_MOTOR, "esc_motor": Component.ESC_MOTOR,
    "esc/motor": Component.ESC_MOTOR, "motor": Component.ESC_MOTOR,
    "strobes": Component.STROBES, "strobe": Component.STROBES,
    "gps": Component.GPS, "lidar": Component.LIDAR,
}
KIND_NAMES = {kind.value.lower(): kind for kind in InfoKind}


# ----- reading the command line -----

def _link_code(text):
    if not re.fullmatch(r"[01]{2}", text):
        raise argparse.ArgumentTypeError(
            f"{text!r} is not a link code: use two bits, 00, 01, 10 or 11")
    return int(text, 2)


def _hex_bytes(text):
    cleaned = text.replace(" ", "").replace(",", "")
    try:
        data = bytes.fromhex(cleaned)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not hex bytes") from None
    if not data:
        raise argparse.ArgumentTypeError("--send-raw needs at least one byte")
    return data


def parse_args(argv=None):
    """Read the command line. Exits with a message on a bad option."""
    parser = argparse.ArgumentParser(
        prog="bench_cli.py",
        description="Run the protocol monitor backend from the console.")
    parser.add_argument("--fake", action="store_true",
                        help="use the fake micro instead of the real converter")
    parser.add_argument("--silent", action="store_true",
                        help="the fake micro never replies")
    parser.add_argument("--echo", action="store_true",
                        help="the fake micro echoes every byte the PC writes")
    parser.add_argument("--bad-checksum", action="store_true",
                        help="the fake micro's replies have a wrong checksum")
    parser.add_argument("--half-message", action="store_true",
                        help="the fake micro's replies are cut short")
    parser.add_argument("--esc-link", type=_link_code, default=0b11, metavar="CODE",
                        help="the fake micro's ESC/Motor link code, e.g. 01")
    parser.add_argument("--send", nargs=3, metavar=("COMPONENT", "KIND", "VALUE"),
                        help="send a value through the rules, e.g. esc throttle 40")
    parser.add_argument("--send-raw", type=_hex_bytes, metavar='"HEX BYTES"',
                        help="send bytes with no rules")
    parser.add_argument("--seconds", type=float, default=5.0, metavar="N",
                        help="run for N seconds (default 5)")
    parser.add_argument("--data-folder", default=None, metavar="PATH",
                        help="where the component CSV files go")
    args = parser.parse_args(argv)

    if args.seconds <= 0:
        parser.error("--seconds must be more than 0")

    args.send_target = None
    if args.send is not None:
        name, kind_name, value_text = args.send
        component = COMPONENT_NAMES.get(name.lower())
        kind = KIND_NAMES.get(kind_name.lower())
        if component is None:
            parser.error(f"unknown component {name!r}: use one of "
                         + ", ".join(sorted(COMPONENT_NAMES)))
        if kind is None:
            parser.error(f"unknown kind {kind_name!r}: use one of "
                         + ", ".join(sorted(KIND_NAMES)))
        try:
            value = int(value_text)
        except ValueError:
            parser.error(f"the value must be a whole number, not {value_text!r}")
        args.send_target = (component, kind, value)
    return args


# ----- printing what the bench sees -----

class Printer:
    """Turns bench events and status lines into console lines."""

    def __init__(self, start_time):
        self._start = start_time
        self.connection_seen = False    # a good connection message has arrived

    def line(self, text):
        print(f"[{time.time() - self._start:5.2f}s] {text}", flush=True)

    def on_event(self, event):
        kind = event.kind
        message = event.message
        if kind == bench_core.LINK_STATE:
            self.line("Link connected" if event.data["connected"] else "Link LOST")
        elif kind == bench_core.MESSAGE_ADDED:
            self._message(event)
        elif kind == bench_core.COMPONENT_CHANGED:
            old, new = event.data["old"], event.data["new"]
            if old != new:
                self.line(f"{event.component.value} link {old.bits} -> "
                          f"{new.bits} ({new.words})")
        elif kind == bench_core.VALUE_UPDATED:
            self.line(f"Latest {event.component.value} "
                      f"{event.data['kind'].value} = {event.data['value']}")
        elif kind == bench_core.PROTOCOL_ERROR:
            self.line(f"! {event.text}")
        elif kind == bench_core.TEST_STARTED:
            test = event.data["test"]
            self.line(f"Test {test.id} started: {event.component.value} "
                      f"{test.control_kind.value} {test.value_sent}")
        elif kind == bench_core.TEST_FINISHED:
            self._test_finished(event.data["test"])
        if (kind == bench_core.MESSAGE_ADDED and message is not None
                and message.kind == MessageKind.CONNECTION and message.checksum_ok):
            self.connection_seen = True

    def _test_finished(self, test):
        what = f"{test.component.value} {test.control_kind.value} {test.value_sent}"
        if test.outcome == TestOutcome.PASSED:
            self.line(f"Test {test.id} PASSED: {what} -> {test.feedback_kind.value} "
                      f"{test.feedback_value} in {test.duration:.2f} s")
        else:
            self.line(f"Test {test.id} NO REPLY: {what}, nothing came back "
                      f"after {test.duration:.2f} s")

    def _message(self, event):
        message = event.message
        raw_hex = " ".join(f"{b:02X}" for b in message.raw)
        if message.direction == Direction.TO_CONVERTER:
            bits = " ".join(format(b, "08b") for b in message.raw)
            self.line(f"To micro  {raw_hex}  {event.text}")
            self.line(f"          bits {bits}")
        else:
            self.line(f"To PC     {raw_hex}  {event.text}")

    def on_navigator_event(self, event):
        if event.kind == navigator.FOCUS_COMPONENT:
            self.line(f"Screen: opened {event.component.value} (it just connected)")
        elif event.kind == navigator.BADGES_CHANGED:
            names = ", ".join(c.value for c in Component if c in event.data["badges"])
            self.line(f"Screen: badges on {names or 'nothing'}")

    def on_status(self, text):
        self.line(f"Status: {text}")

    def saved_state(self, states):
        """Say what was restored from the last run (data/bench_state.json)."""
        shown = False
        for component in Component:
            st = states[component]
            if st.last_connected is None and st.tests_total == 0:
                continue
            shown = True
            when = format_time(st.last_connected) if st.last_connected else "never"
            self.line(f"Saved state: {component.value} last connected {when}, "
                      f"{st.tests_total} test(s) performed "
                      f"({st.tests_passed} passed, {st.tests_no_reply} no reply)")
            test = st.previous_test
            if test is not None:
                what = f"{test.control_kind.value} {test.value_sent}"
                if test.outcome == TestOutcome.PASSED:
                    result = f"{test.feedback_kind.value} {test.feedback_value}, passed"
                else:
                    result = "no reply"
                self.line(f"Saved state: {component.value} previous test: "
                          f"{what} -> {result}, {test.duration:.2f} s, "
                          f"at {format_time(test.time_sent)}")
        if not shown:
            self.line("Saved state: nothing from an earlier run.")


# ----- the run -----

def run(args):
    """Run the backend for args.seconds and print what happens. Returns 0."""
    start = time.time()
    printer = Printer(start)

    runtime = BenchRuntime(data_folder=args.data_folder)
    runtime.bench.subscribe(printer.on_event)
    runtime.add_status_listener(printer.on_status)
    runtime.navigator.subscribe(printer.on_navigator_event)
    printer.saved_state(runtime.bench.states)

    micro = None
    watcher = None
    if args.fake:
        from tests.fake_microcontroller import FakeMicrocontroller
        micro = FakeMicrocontroller(
            esc_link=args.esc_link, silent=args.silent, echo=args.echo,
            bad_checksum=args.bad_checksum, half_message=args.half_message)

        def link_factory(name):
            return SerialLink(name, serial_factory=lambda n, **settings: micro)
    else:
        link_factory = SerialLink

    connector = Connector(runtime.monitor, link_factory=link_factory,
                          on_bytes=runtime.feed_bytes)
    runtime.set_sender(connector.send)

    send_pending = args.send_target is not None
    raw_pending = args.send_raw is not None

    try:
        if args.fake:
            printer.line("Starting with the fake micro "
                         f"(ESC/Motor link {args.esc_link:02b}).")
            found = SimpleNamespace(port_name="FAKE", device_name="Fake micro")
            threading.Thread(target=connector.on_port_event,
                             args=(DETECTED, found), daemon=True).start()
        else:
            printer.line("Looking for the converter...")
            watcher = PortWatcher()
            watcher.start(connector.on_port_event)

        deadline = start + args.seconds
        while time.time() < deadline:
            runtime.process()
            if send_pending and printer.connection_seen:
                send_pending = False
                component, kind, value = args.send_target
                runtime.send(component, kind, value)      # a refusal prints itself
            if raw_pending and runtime.bench.link_connected:
                raw_pending = False
                runtime.send_raw(args.send_raw)
            time.sleep(POLL_S)
    except KeyboardInterrupt:
        printer.line("Stopped by Ctrl+C.")
    finally:
        if watcher is not None:
            watcher.stop()
        connector.shutdown()
        runtime.process()           # anything that arrived just before the end
        for test in runtime.bench.pending_tests():
            printer.line(f"Test {test.id} was still waiting for feedback "
                         "when the run ended.")
        if send_pending:
            printer.line("Not sent: no connection message arrived "
                         "(the micro has not said which links are up).")
        if raw_pending:
            printer.line("Not sent: the link never connected.")
        runtime.close()

    counters = runtime.bench.counters
    states = runtime.bench.states.values()
    passed = sum(st.tests_passed for st in states)
    no_reply = sum(st.tests_no_reply for st in states)
    printer.line(f"Done. To PC: {counters.messages_to_pc} message(s), "
                 f"To micro: {counters.messages_to_micro} message(s), "
                 f"bad checksums: {counters.bad_checksums}, "
                 f"malformed: {counters.malformed_frames}, "
                 f"echoes: {counters.echoes}, "
                 f"tests: {passed} passed, {no_reply} no reply.")
    return 0


def main(argv=None):
    """Entry point: python bench_cli.py [options]."""
    return run(parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())