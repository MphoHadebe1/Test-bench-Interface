"""
tests/test_commands.py - Checks that commands.py follows the sending rules

Purpose:
    Proves, with no hardware and no window, that preview() and send_value()
    give the same bytes, refuse every send the rules forbid without writing
    or recording anything, and record an accepted send in the bench history.
    The last checks run the whole chain once: Commands -> Connector ->
    writer thread -> a fake port, and the raw log.

How to run (from the protocol_monitor folder):
    python -m tests.test_commands
    or, if that import path fails:
    python tests/test_commands.py

What this file does NOT do:
    It opens no window and uses no COM port or converter.
"""

import os
import sys
import time
from dataclasses import replace
from types import SimpleNamespace

# Lets this file also run directly (python tests/test_commands.py)
# by making the project folder importable.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import components  # noqa: E402
import config  # noqa: E402
import protocol  # noqa: E402
from bench_core import BenchCore  # noqa: E402
from commands import Commands  # noqa: E402
from models import Component, Direction, InfoKind, LinkCode  # noqa: E402

ESC = Component.ESC_MOTOR
THROTTLE = InfoKind.THROTTLE
RPM = InfoKind.RPM

THROTTLE_40 = bytes([0x20, 0x20, 0x00, 0x28, 0x28])     # from BUILD_ORDER step 2.1


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def check(name, condition):
    assert condition, f"FAIL: {name}"
    print(f"PASS  {name}")


class FakeSender:
    """Stands in for Connector.send: records what it is given."""

    def __init__(self, bench=None):
        self.sent = []
        self.refuse = None          # a reason string makes it refuse
        self.bench = bench
        self.sent_when_recorded = []   # bench sent count at the moment of each call

    def __call__(self, data):
        if self.bench is not None:
            self.sent_when_recorded.append(self.bench.counters.messages_to_micro)
        if self.refuse is not None:
            return False, self.refuse
        self.sent.append(bytes(data))
        return True, ""


def conn(strobes=0, gps=0, esc=0, lidar=0):
    package = (strobes << 6) | (gps << 4) | (esc << 2) | lidar
    return protocol.decode(bytes([0x80, package, 0x80 ^ package]),
                           direction=Direction.TO_PC)


def make(link_connected=True, **codes):
    """A bench, a fake sender and a Commands over them."""
    clock = FakeClock()
    bench = BenchCore(clock=clock)
    if link_connected:
        bench.set_link(True)
    bench.receive(conn(**codes))
    sender = FakeSender(bench)
    return bench, sender, Commands(bench, sender, clock=clock), clock


def sent_history(bench, component):
    return [e for e in bench.state(component).history
            if e.message is not None and e.message.direction == Direction.TO_CONVERTER]


def untouched(bench, sender, before):
    """True when nothing was sent and the bench did not count a sent message."""
    return (sender.sent == [] and bench.counters.messages_to_micro == before
            and sent_history(bench, ESC) == [])


def run():
    # 1. Preview gives the bytes, hex and bits, and sends nothing.
    bench, sender, cmd, clock = make(esc=0b11)
    p = cmd.preview(ESC, THROTTLE, 40)
    check("1. preview of throttle 40 is ok", p.ok and p.reason == "")
    check("1. preview bytes", p.raw == THROTTLE_40)
    check("1. preview hex", p.hex_text == "20 20 00 28 28")
    check("1. preview bits",
          p.bits == "00100000 00100000 00000000 00101000 00101000")
    check("1. preview message decodes back to the same value",
          p.message.component == ESC and p.message.info == THROTTLE
          and p.message.value == 40 and p.message.checksum_ok
          and p.message.direction == Direction.TO_CONVERTER
          and p.message.raw == p.raw)
    check("1. preview sends and records nothing",
          sender.sent == [] and bench.counters.messages_to_micro == 0)

    # 2. Throttle with link 10 or 11 is accepted; bytes equal the preview.
    for code in (0b10, 0b11):
        bench, sender, cmd, clock = make(esc=code)
        before = cmd.preview(ESC, THROTTLE, 40)
        ok, reason = cmd.send_value(ESC, THROTTLE, 40)
        check(f"2. accepted with link {code:02b}", ok and reason == "")
        check(f"2. bytes sent equal preview, link {code:02b}",
              sender.sent == [before.raw] == [THROTTLE_40])

    # 3. Link 01 and link 00: refused with a reason, nothing written.
    for code in (0b01, 0b00):
        bench, sender, cmd, clock = make(esc=code)
        ok, reason = cmd.send_value(ESC, THROTTLE, 40)
        check(f"3. refused with link {code:02b}", not ok and reason != "")
        check(f"3. reason names the link code {code:02b}",
              f"{code:02b}" in reason and "ESC/Motor" in reason)
        check(f"3. nothing written or recorded, link {code:02b}",
              untouched(bench, sender, 0))

    # 4. The link not Connected: refused, even if a code says 11.
    bench, sender, cmd, clock = make(link_connected=False, esc=0b11)
    check("4. the test bench holds code 11 without a connected link",
          bench.link_code(ESC) == LinkCode.BOTH and not bench.link_connected)
    ok, reason = cmd.send_value(ESC, THROTTLE, 40)
    check("4. refused when the link is not Connected",
          not ok and "not connected" in reason.lower())
    check("4. nothing written or recorded", untouched(bench, sender, 0))
    bench.set_link(True)
    ok, _ = cmd.send_value(ESC, THROTTLE, 40)
    check("4. the same send works once the link is Connected", ok)

    # 5. RPM sent to the ESC/Motor: refused, feedback only.
    bench, sender, cmd, clock = make(esc=0b11)
    ok, reason = cmd.send_value(ESC, RPM, 1700)
    check("5. RPM to ESC/Motor refused as feedback only",
          not ok and "feedback only" in reason)
    check("5. nothing written or recorded", untouched(bench, sender, 0))

    # 6. Throttle outside its range: refused, with the range in the reason.
    spec = components.control_for(ESC, THROTTLE)
    for bad in (spec.maximum + 1, spec.minimum - 1, 65535, -1):
        ok, reason = cmd.send_value(ESC, THROTTLE, bad)
        check(f"6. throttle {bad} refused",
              not ok and str(spec.minimum) in reason and str(spec.maximum) in reason)
    ok, _ = cmd.send_value(ESC, THROTTLE, spec.minimum)
    check("6. the lowest allowed value is accepted", ok)
    ok, _ = cmd.send_value(ESC, THROTTLE, spec.maximum)
    check("6. the highest allowed value is accepted", ok)
    sender.sent.clear()
    for odd in (12.5, "40", None, True):
        ok, reason = cmd.send_value(ESC, THROTTLE, odd)
        check(f"6. non-integer {odd!r} refused", not ok and reason != "")
    check("6. nothing written for any refused value", sender.sent == [])

    # 7. Anything sent to GPS, Strobes or Lidar: refused, no user controls.
    for comp in (Component.GPS, Component.STROBES, Component.LIDAR):
        for kind in (THROTTLE, RPM):
            bench, sender, cmd, clock = make(strobes=3, gps=3, esc=3, lidar=3)
            ok, reason = cmd.send_value(comp, kind, 10)
            check(f"7. {comp.value} {kind.value} refused",
                  not ok and "no user controls" in reason)
            check(f"7. nothing written for {comp.value} {kind.value}",
                  sender.sent == [] and bench.counters.messages_to_micro == 0)
    check("7. preview for GPS is not ok",
          cmd.preview(Component.GPS, THROTTLE, 10).ok is False)

    # 8. A value that protocol.encode rejects: refused, readable reason.
    wide = components.ControlSpec(
        kind=THROTTLE, label="Throttle", unit="%", minimum=0, maximum=100000,
        step=1, default=0, expects=(RPM,))
    registry = dict(components.PROFILES)
    registry[ESC] = replace(components.PROFILES[ESC], controls=(wide,))
    clock = FakeClock()
    bench = BenchCore(clock=clock)
    bench.set_link(True)
    bench.receive(conn(esc=0b11))
    sender = FakeSender(bench)
    cmd = Commands(bench, sender, clock=clock, registry=registry)
    ok, reason = cmd.send_value(ESC, THROTTLE, 70000)
    check("8. an unencodable value is refused with a readable reason",
          not ok and "70000" in reason and "ESC/Motor" in reason)
    check("8. nothing written or recorded", untouched(bench, sender, 0))
    check("8. preview refuses it too, without raising",
          cmd.preview(ESC, THROTTLE, 70000).ok is False)
    ok, _ = cmd.send_value(ESC, THROTTLE, 65535)
    check("8. the largest value that does encode is accepted", ok)

    # 9. A full writer queue: refused, nothing recorded.
    bench, sender, cmd, clock = make(esc=0b11)
    sender.refuse = "The send queue is full (100 waiting). Nothing was sent."
    ok, reason = cmd.send_value(ESC, THROTTLE, 40)
    check("9. a full writer queue refuses the send, with its reason",
          not ok and "full" in reason)
    check("9. a send the sender refused is not recorded",
          bench.counters.messages_to_micro == 0
          and sent_history(bench, ESC) == [])

    # 9b. link_refusal: the link rules alone, for the screens (step 3.5).
    for code, allowed in ((0b00, False), (0b01, False), (0b10, True), (0b11, True)):
        bench, sender, cmd, clock = make(esc=code)
        reason = cmd.link_refusal(ESC)
        check(f"9b. link_refusal for ESC/Motor link {code:02b}: "
              f"{'allowed' if allowed else 'refused with a reason'}",
              (reason == "") == allowed)
    bench, sender, cmd, clock = make(esc=0b01)
    check("9b. the reason names the component and its link bits",
          "ESC/Motor" in cmd.link_refusal(ESC) and "01" in cmd.link_refusal(ESC))
    bench, sender, cmd, clock = make(link_connected=False, esc=0b11)
    check("9b. a link that is not Connected is refused",
          "not Connected" in cmd.link_refusal(ESC))
    bench, sender, cmd, clock = make(esc=0b11)
    check("9b. GPS is at 00 in that bench, so the link refuses it",
          cmd.link_refusal(Component.GPS) != "")
    bench, sender, cmd, clock = make(esc=0b01)
    ok, reason = cmd.send_value(ESC, THROTTLE, 40)
    check("9b. send_value gives the same reason link_refusal does",
          not ok and reason == cmd.link_refusal(ESC))
    sender.refuse = ""
    ok, reason = cmd.send_value(ESC, THROTTLE, 40)
    check("9. a refusal with no reason still gets a reason",
          not ok and reason != "")

    # 10. An accepted send is recorded in the bench history, To micro.
    bench, sender, cmd, clock = make(esc=0b11)
    clock.now = 1234.5
    ok, _ = cmd.send_value(ESC, THROTTLE, 40)
    history = sent_history(bench, ESC)
    check("10. the sent message is in the bench history", len(history) == 1)
    msg = history[0].message
    check("10. direction is To micro", msg.direction == Direction.TO_CONVERTER)
    check("10. it holds the bytes, the value and the time",
          msg.raw == THROTTLE_40 and msg.value == 40 and msg.info == THROTTLE
          and msg.time == 1234.5)
    check("10. the history line reads in plain words",
          history[0].text == "ESC/Motor Throttle 40" and history[0].warning is None)
    check("10. the bench counts it", bench.counters.messages_to_micro == 1
          and bench.counters.bytes_to_micro == 5)
    check("10. it was recorded after the sender took the bytes",
          sender.sent_when_recorded == [0])
    cmd.send_value(ESC, THROTTLE, 41)
    check("10. a second send is a second entry",
          len(sent_history(bench, ESC)) == 2
          and bench.counters.messages_to_micro == 2)

    # 11. Wrong argument types are refused, not raised.
    bench, sender, cmd, clock = make(esc=0b11)
    for args in (("ESC/Motor", THROTTLE, 5), (ESC, "Throttle", 5), (None, None, 5)):
        ok, reason = cmd.send_value(*args)
        check(f"11. bad argument types {args[:2]!r} refused", not ok and reason != "")
    check("11. nothing written", sender.sent == [])

    # 12. The whole chain: Commands -> Connector -> writer thread -> fake port.
    from main import Connector
    from monitor_core import MonitorCore
    from port_watcher import DETECTED
    from serial_link import SerialLink
    from tests.test_serial_link import FakePort, wait_for

    saved_hold, saved_queue = config.STATUS_HOLD_S, config.SEND_QUEUE_MAX
    config.STATUS_HOLD_S = 0
    found = SimpleNamespace(port_name="FAKE", device_name="Fake")
    try:
        port = FakePort()
        raw_log = MonitorCore()
        connector = Connector(
            raw_log, link_factory=lambda name: SerialLink(
                name, serial_factory=lambda n, **s: port))
        connector.on_port_event(DETECTED, found)
        bench = BenchCore()
        bench.set_link(True)
        bench.receive(conn(esc=0b11))
        cmd = Commands(bench, connector.send)

        expected = cmd.preview(ESC, THROTTLE, 40).raw
        ok, reason = cmd.send_value(ESC, THROTTLE, 40)
        check("12. send_value works through the real connector", ok and reason == "")
        check("12. the fake port received exactly the previewed bytes",
              wait_for(lambda: port.written == [expected]))
        rows = raw_log.get_rows()
        check("12. the raw log has a To micro row with those bytes",
              len(rows) == 1 and rows[0].direction == Direction.TO_CONVERTER
              and rows[0].raw == expected)
        check("12. the bench history has the same message",
              sent_history(bench, ESC)[0].message.raw == expected)
        connector.shutdown()

        ok, reason = cmd.send_value(ESC, THROTTLE, 41)
        check("12. after shutdown the connector refuses, and nothing is recorded",
              not ok and bench.counters.messages_to_micro == 1)

        # A really full queue (a slow port, a queue of 1).
        config.SEND_QUEUE_MAX = 1
        port = FakePort(write_delay=0.3)
        raw_log = MonitorCore()
        connector = Connector(
            raw_log, link_factory=lambda name: SerialLink(
                name, serial_factory=lambda n, **s: port))
        connector.on_port_event(DETECTED, found)
        bench = BenchCore()
        bench.set_link(True)
        bench.receive(conn(esc=0b11))
        cmd = Commands(bench, connector.send)
        ok_a, _ = cmd.send_value(ESC, THROTTLE, 10)
        port.write_started.wait(1.0)
        ok_b, _ = cmd.send_value(ESC, THROTTLE, 20)
        ok_c, reason = cmd.send_value(ESC, THROTTLE, 30)
        check("12. a full queue refuses the third send",
              ok_a and ok_b and not ok_c and "full" in reason.lower())
        check("12. only the two accepted sends are recorded in the bench",
              bench.counters.messages_to_micro == 2)
        check("12. only the two accepted sends are in the raw log",
              b"".join(r.raw for r in raw_log.get_rows())
              == cmd.preview(ESC, THROTTLE, 10).raw + cmd.preview(ESC, THROTTLE, 20).raw)
        check("12. and only those two are written, in order",
              wait_for(lambda: port.written == [cmd.preview(ESC, THROTTLE, 10).raw,
                                                cmd.preview(ESC, THROTTLE, 20).raw],
                       timeout=2.0))
        connector.shutdown()
    finally:
        config.STATUS_HOLD_S, config.SEND_QUEUE_MAX = saved_hold, saved_queue

    print("\nAll checks passed.")


if __name__ == "__main__":
    run()