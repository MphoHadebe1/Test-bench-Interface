"""Steps 2.4 and 2.10 check. Run from the project folder:

    python -m tests.test_bench_core
"""
import dataclasses
import logging
import os
import sys

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT)

import bench_core
import components
import config
import frame_assembler
import protocol
from bench_core import BenchCore, Event
from models import (Component, Direction, InfoKind, LinkCode, Message, MessageKind,
                    TestOutcome)

_failed = 0

ALL = list(Component)
OTHERS = [Component.STROBES, Component.GPS, Component.LIDAR]


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def check(name, condition):
    global _failed
    if condition:
        print(f"PASS  {name}")
    else:
        print(f"FAIL  {name}")
        _failed += 1


def rx(raw: bytes) -> Message:
    """Decode bytes the way the assembler would."""
    return protocol.decode(raw, direction=Direction.TO_PC)


def conn(strobes=0, gps=0, esc=0, lidar=0) -> Message:
    package = (strobes << 6) | (gps << 4) | (esc << 2) | lidar
    return rx(bytes([0x80, package, 0x80 ^ package]))


def data(component, info, value) -> Message:
    return rx(protocol.encode(Message(kind=MessageKind.DATA, component=component, info=info, value=value)))


def new():
    clock = FakeClock()
    core = BenchCore(clock=clock)
    events = []
    core.subscribe(events.append)
    return core, clock, events


def kinds(events):
    return [e.kind for e in events]


def main():
    print("test_bench_core.py (steps 2.4 and 2.10)")
    print()

    # --- Start ------------------------------------------------------------------
    core, clock, events = new()
    check("start: all four components are 00",
          all(core.link_code(c) == LinkCode.NONE for c in ALL))
    check("start: last connected is empty for all four", all(core.state(c).last_connected is None for c in ALL))
    check("start: no latest values, no history",
          all(core.state(c).latest == {} and len(core.state(c).history) == 0 for c in ALL))
    check("start: counters are zero and no events yet", core.counters.messages_to_pc == 0 and events == [])

    # --- Connection message 80 04 84 ---------------------------------------------
    m = rx(bytes([0x80, 0x04, 0x84]))
    core.receive(m)
    check("80 04 84: ESC/Motor becomes 01", core.link_code(Component.ESC_MOTOR) == LinkCode.RECEIVE_ONLY)
    check("  and gets a last-connected time", core.state(Component.ESC_MOTOR).last_connected == clock.now)
    check("  the other three stay 00",
          all(core.link_code(c) == LinkCode.NONE and core.state(c).last_connected is None for c in OTHERS))
    check("  events: message_added then component_changed for ESC/Motor only",
          kinds(events) == [bench_core.MESSAGE_ADDED, bench_core.COMPONENT_CHANGED]
          and events[1].component == Component.ESC_MOTOR
          and events[1].data["old"] == LinkCode.NONE and events[1].data["new"] == LinkCode.RECEIVE_ONLY)

    # --- A later connection message with ESC/Motor 11 ------------------------------
    clock.now += 5
    events.clear()
    core.receive(conn(esc=0b11))
    check("later message with ESC/Motor 11: becomes 11", core.link_code(Component.ESC_MOTOR) == LinkCode.BOTH)
    check("  last connected updated", core.state(Component.ESC_MOTOR).last_connected == clock.now)
    check("  component_changed raised with old 01 and new 11",
          events[1].data["old"] == LinkCode.RECEIVE_ONLY and events[1].data["new"] == LinkCode.BOTH)

    # Same message again: last connected moves, code stays
    clock.now += 5
    events.clear()
    core.receive(conn(esc=0b11))
    check("the same connection message again: last connected moves on",
          core.state(Component.ESC_MOTOR).last_connected == clock.now and core.link_code(Component.ESC_MOTOR) == LinkCode.BOTH)

    # --- A connection message that names several components ------------------------
    core, clock, events = new()
    core.receive(conn(strobes=0b01, gps=0b10, esc=0b11, lidar=0))
    changed = [e.component for e in events if e.kind == bench_core.COMPONENT_CHANGED]
    check("several components at once: Strobes 01, GPS 10, ESC/Motor 11, Lidar 00",
          (core.link_code(Component.STROBES), core.link_code(Component.GPS),
           core.link_code(Component.ESC_MOTOR), core.link_code(Component.LIDAR))
          == (LinkCode.RECEIVE_ONLY, LinkCode.SEND_ONLY, LinkCode.BOTH, LinkCode.NONE))
    check("  component_changed for the three that are connected, not for Lidar",
          set(changed) == {Component.STROBES, Component.GPS, Component.ESC_MOTOR})
    check("  Lidar has no last-connected time", core.state(Component.LIDAR).last_connected is None)

    # A component that drops back to 00 by message
    events.clear()
    core.receive(conn(esc=0b11))
    check("a component that falls back to 00: component_changed, last connected kept",
          core.link_code(Component.STROBES) == LinkCode.NONE
          and core.state(Component.STROBES).last_connected is not None
          and any(e.component == Component.STROBES and e.data["new"] == LinkCode.NONE for e in events))

    # --- A data message from ESC/Motor while 01 ----------------------------------------
    core, clock, events = new()
    core.receive(conn(esc=0b01))
    events.clear()
    clock.now += 1
    core.receive(data(Component.ESC_MOTOR, InfoKind.RPM, 1700))
    st = core.state(Component.ESC_MOTOR)
    check("data from ESC/Motor while 01: latest RPM is 1700", st.latest.get(InfoKind.RPM) == 1700)
    check("  history has one entry, no warning", len(st.history) == 1 and st.history[0].warning is None)
    check("  history text reads 'ESC/Motor RPM 1700'", st.history[0].text == "ESC/Motor RPM 1700")
    check("  value_updated is raised with the kind and value",
          kinds(events) == [bench_core.MESSAGE_ADDED, bench_core.VALUE_UPDATED,
                            bench_core.SERIES_UPDATED]
          and events[1].data == {"kind": InfoKind.RPM, "value": 1700})
    check("  the time of the latest value is kept", st.latest_time[InfoKind.RPM] == clock.now)

    core.receive(data(Component.ESC_MOTOR, InfoKind.RPM, 1800))
    check("a second reading replaces the latest and adds to the history",
          st.latest[InfoKind.RPM] == 1800 and len(st.history) == 2)

    # Data is applied at 11 too, but not at 10
    core, clock, events = new()
    core.receive(conn(esc=0b11))
    core.receive(data(Component.ESC_MOTOR, InfoKind.RPM, 5))
    check("data while 11: applied", core.state(Component.ESC_MOTOR).latest.get(InfoKind.RPM) == 5)
    core.receive(conn(esc=0b10))
    events.clear()
    core.receive(data(Component.ESC_MOTOR, InfoKind.RPM, 9))
    check("data while 10: not applied", core.state(Component.ESC_MOTOR).latest.get(InfoKind.RPM) == 5)
    check("  protocol_error raised", bench_core.PROTOCOL_ERROR in kinds(events))

    # --- A data message from GPS while 00 -----------------------------------------------
    core, clock, events = new()
    core.receive(data(Component.GPS, InfoKind.RPM, 42))
    st = core.state(Component.GPS)
    check("data from GPS while 00: NOT applied", st.latest == {} and st.latest_time == {})
    check("  protocol_error raised for GPS",
          bench_core.PROTOCOL_ERROR in kinds(events)
          and [e for e in events if e.kind == bench_core.PROTOCOL_ERROR][0].component == Component.GPS)
    check("  no value_updated", bench_core.VALUE_UPDATED not in kinds(events))
    check("  history shows a warning", len(st.history) == 1 and st.history[0].warning is not None
          and "00" in st.history[0].warning)
    check("  the not-applied counter went up", core.counters.data_not_applied == 1)

    # --- A message with a bad checksum -----------------------------------------------------
    core, clock, events = new()
    core.receive(conn(esc=0b01))
    core.receive(data(Component.ESC_MOTOR, InfoKind.RPM, 1700))
    before = (core.link_code(Component.ESC_MOTOR), dict(core.state(Component.ESC_MOTOR).latest),
              core.state(Component.ESC_MOTOR).last_connected)
    events.clear()
    bad = bytes([0x20, 0x80, 0x07, 0xD0, 0x00])   # RPM 2000 with a wrong checksum
    core.receive(rx(bad))
    after = (core.link_code(Component.ESC_MOTOR), dict(core.state(Component.ESC_MOTOR).latest),
             core.state(Component.ESC_MOTOR).last_connected)
    check("bad checksum data: counted", core.counters.bad_checksums == 1)
    check("  component state unchanged (link code, latest value, last connected)", before == after)
    check("  protocol_error raised", bench_core.PROTOCOL_ERROR in kinds(events) and bench_core.VALUE_UPDATED not in kinds(events))
    check("  history shows it with a warning",
          core.state(Component.ESC_MOTOR).history[-1].warning is not None)

    core.receive(rx(bytes([0x80, 0x0C, 0x00])))    # connection ESC/Motor 11, wrong checksum
    check("bad checksum connection message: counted, link code unchanged",
          core.counters.bad_checksums == 2 and core.link_code(Component.ESC_MOTOR) == LinkCode.RECEIVE_ONLY)

    # --- Link lost --------------------------------------------------------------------------
    core, clock, events = new()
    core.set_link(True)
    core.receive(conn(strobes=0b01, esc=0b11))
    stamp = core.state(Component.ESC_MOTOR).last_connected
    events.clear()
    clock.now += 60
    core.set_link(False)
    check("link lost: all four go to 00", all(core.link_code(c) == LinkCode.NONE for c in ALL))
    check("  last connected is kept", core.state(Component.ESC_MOTOR).last_connected == stamp
          and core.state(Component.STROBES).last_connected == stamp)
    check("  link_state raised first, then component_changed for the two that were connected",
          kinds(events) == [bench_core.LINK_STATE, bench_core.COMPONENT_CHANGED, bench_core.COMPONENT_CHANGED]
          and events[0].data["connected"] is False)
    events.clear()
    core.set_link(False)
    check("link lost again: no new events", events == [])
    core.set_link(True)
    check("link back: link_state raised, codes stay 00",
          kinds(events) == [bench_core.LINK_STATE] and events[0].data["connected"] is True
          and all(core.link_code(c) == LinkCode.NONE for c in ALL))

    # --- Counters ---------------------------------------------------------------------------
    core, clock, events = new()
    core.receive(conn(esc=0b11))
    core.receive(data(Component.ESC_MOTOR, InfoKind.RPM, 1))
    check("counters: messages and bytes received",
          core.counters.messages_to_pc == 2 and core.counters.bytes_to_pc == 3 + 5)
    sent = Message(kind=MessageKind.DATA, component=Component.ESC_MOTOR, info=InfoKind.THROTTLE, value=40)
    sent.raw = protocol.encode(sent)
    events.clear()
    core.record_sent(sent)
    check("record_sent: counted as to-micro, message_added, series_updated, test_started, in the component's history",
          core.counters.messages_to_micro == 1 and core.counters.bytes_to_micro == 5
          and kinds(events) == [bench_core.MESSAGE_ADDED, bench_core.SERIES_UPDATED,
                                bench_core.TEST_STARTED]
          and core.state(Component.ESC_MOTOR).history[-1].text == "ESC/Motor Throttle 40")
    check("  a sent message does not change the latest values or link codes",
          core.state(Component.ESC_MOTOR).latest == {InfoKind.RPM: 1}
          and core.link_code(Component.ESC_MOTOR) == LinkCode.BOTH)

    events.clear()
    core.report_malformed(frame_assembler.MalformedReport(frame_assembler.JUNK, b"\x00", clock.now))
    check("report_malformed: counted and protocol_error raised, no state change",
          core.counters.malformed_frames == 1 and kinds(events) == [bench_core.PROTOCOL_ERROR]
          and core.link_code(Component.ESC_MOTOR) == LinkCode.BOTH)

    # --- Events arrive in the order they happened ----------------------------------------------
    core, clock, events = new()
    second = []
    core.subscribe(second.append)
    core.set_link(True)
    core.receive(conn(esc=0b11))
    core.receive(data(Component.ESC_MOTOR, InfoKind.RPM, 100))
    core.receive(data(Component.GPS, InfoKind.RPM, 1))
    core.set_link(False)
    expected = [bench_core.LINK_STATE,
                bench_core.MESSAGE_ADDED, bench_core.COMPONENT_CHANGED,
                bench_core.MESSAGE_ADDED, bench_core.VALUE_UPDATED,
                bench_core.SERIES_UPDATED,
                bench_core.MESSAGE_ADDED, bench_core.PROTOCOL_ERROR,
                bench_core.LINK_STATE, bench_core.COMPONENT_CHANGED]
    check("a listener receives the events in the order they happened", kinds(events) == expected)
    check("  a second listener receives the same events", kinds(second) == expected)
    check("  event times never go backwards", all(a.time <= b.time for a, b in zip(events, events[1:])))

    third_seen = []
    def third(e):
        third_seen.append(e.kind)
    core.subscribe(third)
    core.unsubscribe(third)
    core.set_link(True)
    check("unsubscribe: the listener hears nothing more", third_seen == [])

    # A broken listener must not stop the others or the core
    core, clock, events = new()
    def broken(e):
        raise RuntimeError("listener bug")
    core.subscribe(broken)
    later = []
    core.subscribe(later.append)
    logging.disable(logging.CRITICAL)   # the error this check provokes is expected, keep the output clean
    try:
        core.receive(conn(esc=0b11))
    finally:
        logging.disable(logging.NOTSET)
    check("a listener that raises does not stop the others or the core",
          core.link_code(Component.ESC_MOTOR) == LinkCode.BOTH and len(later) == 2)

    # A listener that causes another event: order is kept
    core, clock, events = new()
    seen = []
    def chatty(e):
        seen.append(e.kind)
        if e.kind == bench_core.LINK_STATE and e.data["connected"]:
            core.receive(conn(esc=0b11))
    core.subscribe(chatty)
    core.set_link(True)
    check("an event raised inside a listener comes after the current one finishes",
          seen == [bench_core.LINK_STATE, bench_core.MESSAGE_ADDED, bench_core.COMPONENT_CHANGED])

    # --- History is bounded -----------------------------------------------------------------------
    core, clock, events = new()
    core.receive(conn(esc=0b01))
    for i in range(config.MESSAGE_HISTORY_MAX + 50):
        core.receive(data(Component.ESC_MOTOR, InfoKind.RPM, i))
    h = core.state(Component.ESC_MOTOR).history
    check("history keeps at most MESSAGE_HISTORY_MAX entries, the newest",
          len(h) == config.MESSAGE_HISTORY_MAX and h[-1].message.value == config.MESSAGE_HISTORY_MAX + 49)

    # =====================================================================================
    # Step 2.10: tests, timeouts and echo
    # =====================================================================================
    ESC = Component.ESC_MOTOR
    THROTTLE = InfoKind.THROTTLE
    RPM = InfoKind.RPM
    TIMEOUT = config.REPLY_TIMEOUT_S
    WINDOW = config.ECHO_WINDOW_S

    def ready(link=0b11, registry=None):
        """A bench with the link up and ESC/Motor at the given code, events cleared."""
        clock = FakeClock()
        core = BenchCore(clock=clock, registry=registry)
        events = []
        core.subscribe(events.append)
        core.set_link(True)
        core.receive(conn(esc=link))
        events.clear()
        return core, clock, events

    def sent_message(component, info, value):
        message = Message(kind=MessageKind.DATA, component=component, info=info, value=value)
        return protocol.decode(protocol.encode(message), direction=Direction.TO_CONVERTER)

    def send(core, value, component=ESC, info=THROTTLE):
        core.record_sent(sent_message(component, info, value))

    def rpm(core, value):
        core.receive(data(ESC, RPM, value))

    # --- A throttle value is sent: a pending test ---------------------------------------------
    core, clock, events = ready()
    send(core, 40)
    pending = core.pending_tests(ESC)
    check("2.10 send: one pending test for ESC/Motor and the throttle control",
          len(pending) == 1 and pending[0].component == ESC
          and pending[0].control_kind == THROTTLE and pending[0].value_sent == 40
          and pending[0].outcome == TestOutcome.PENDING and pending[0].time_sent == clock.now)
    check("  nothing pending for the other components",
          all(core.pending_tests(c) == [] for c in OTHERS) and core.pending_tests() == pending)
    check("  events: message_added, series_updated, then test_started carrying the same test",
          kinds(events) == [bench_core.MESSAGE_ADDED, bench_core.SERIES_UPDATED,
                            bench_core.TEST_STARTED]
          and events[0].data["test_id"] == pending[0].id and events[0].data["applied"] is True
          and events[2].data["test"] is pending[0] and events[2].component == ESC)
    check("  no counts yet: a pending test is not performed", core.state(ESC).tests_total == 0)

    # A sent message that is not a control opens no test
    core, clock, events = ready()
    send(core, 5, component=Component.GPS)
    send(core, 5, info=RPM)
    core.record_sent(rx(bytes([0x80, 0x0C, 0x8C])))     # a connection message sent raw
    check("a sent message that is not a control value opens no test",
          core.pending_tests() == [] and all(e.kind != bench_core.TEST_STARTED for e in events)
          and all(e.data.get("test_id") is None for e in events if e.kind == bench_core.MESSAGE_ADDED))

    # --- RPM feedback within the timeout: passed --------------------------------------------------
    core, clock, events = ready()
    send(core, 40)
    test = core.pending_tests(ESC)[0]
    clock.now += 0.25
    events.clear()
    rpm(core, 1600)
    check("feedback within REPLY_TIMEOUT_S: the test is passed",
          test.outcome == TestOutcome.PASSED and core.pending_tests() == [])
    check("  with its duration, the feedback kind and value and the reply time",
          abs(test.duration - 0.25) < 1e-9 and test.feedback_kind == RPM
          and test.feedback_value == 1600 and test.time_replied == clock.now)
    check("  counts: one performed, one passed", (core.state(ESC).tests_total,
          core.state(ESC).tests_passed, core.state(ESC).tests_no_reply) == (1, 1, 0))
    check("  the feedback is also applied as the latest RPM",
          core.state(ESC).latest[RPM] == 1600)
    check("  events: message_added (with the test id), value_updated, series_updated, "
          "test_finished, component_changed",
          kinds(events) == [bench_core.MESSAGE_ADDED, bench_core.VALUE_UPDATED,
                            bench_core.SERIES_UPDATED, bench_core.TEST_FINISHED,
                            bench_core.COMPONENT_CHANGED]
          and events[0].data["test_id"] == test.id and events[3].data["test"] is test)
    check("  the counts change is a component_changed with the code unchanged",
          events[4].data["old"] == events[4].data["new"] == LinkCode.BOTH)

    # --- A feedback the control does not expect --------------------------------------------------------
    extra = dataclasses.replace(
        components.PROFILES[ESC],
        feedback=(components.RPM, components.FeedbackSpec(THROTTLE, "Throttle reading", "%")))
    registry = dict(components.PROFILES)
    registry[ESC] = extra
    core, clock, events = ready(registry=registry)
    send(core, 40)
    test = core.pending_tests(ESC)[0]
    clock.now += 0.1
    events.clear()
    core.receive(data(ESC, THROTTLE, 55))        # an extra reading, not what the control expects
    check("an unexpected feedback kind is applied as a reading",
          core.state(ESC).latest[THROTTLE] == 55
          and [e.kind for e in events] == [bench_core.MESSAGE_ADDED, bench_core.VALUE_UPDATED,
                                           bench_core.SERIES_UPDATED])
    check("  but it does not close the test",
          test.outcome == TestOutcome.PENDING and core.pending_tests(ESC) == [test]
          and events[0].data["test_id"] is None)
    clock.now += 0.1
    rpm(core, 1600)
    check("  the expected RPM still closes it",
          test.outcome == TestOutcome.PASSED and abs(test.duration - 0.2) < 1e-9)

    # --- Feedback that cannot close a test --------------------------------------------------------------------
    core, clock, events = ready()
    events.clear()
    rpm(core, 1600)
    check("feedback with no test pending is just a reading",
          core.state(ESC).latest[RPM] == 1600 and core.state(ESC).tests_total == 0
          and all(e.kind != bench_core.TEST_FINISHED for e in events)
          and events[0].data["test_id"] is None)
    core, clock, events = ready(link=0b10)       # the PC may send but does not receive
    send(core, 40)
    rpm(core, 1600)
    check("feedback that is not applied (link 10) does not close the test",
          core.pending_tests(ESC) != [] and core.state(ESC).tests_total == 0
          and core.state(ESC).latest == {})
    core, clock, events = ready()
    core.receive(conn(esc=0b11, gps=0b11))
    send(core, 40)
    core.receive(data(Component.GPS, RPM, 7))
    check("feedback from another component does not close the test",
          len(core.pending_tests(ESC)) == 1 and core.state(ESC).tests_total == 0)

    # --- No feedback: no reply after REPLY_TIMEOUT_S ---------------------------------------------------------
    core, clock, events = ready()
    core.tick()
    check("tick() with nothing pending does nothing", events == [])
    send(core, 40)
    test = core.pending_tests(ESC)[0]
    clock.now = test.time_sent + TIMEOUT - 0.1
    core.tick()
    check("tick() before REPLY_TIMEOUT_S: still pending", test.outcome == TestOutcome.PENDING)
    clock.now = test.time_sent + TIMEOUT
    events.clear()
    core.tick()
    check("tick() at REPLY_TIMEOUT_S: the test is no reply",
          test.outcome == TestOutcome.NO_REPLY and core.pending_tests() == []
          and abs(test.duration - TIMEOUT) < 1e-9
          and test.feedback_kind is None and test.time_replied is None)
    check("  counts: one performed, none passed, one no reply", (core.state(ESC).tests_total,
          core.state(ESC).tests_passed, core.state(ESC).tests_no_reply) == (1, 0, 1))
    check("  events: test_finished then component_changed",
          kinds(events) == [bench_core.TEST_FINISHED, bench_core.COMPONENT_CHANGED]
          and events[0].data["test"] is test)
    events.clear()
    core.tick()
    check("  a later tick does not end it again", events == [] and core.state(ESC).tests_total == 1)

    core, clock, events = ready()
    send(core, 40)
    test = core.pending_tests(ESC)[0]
    clock.now += TIMEOUT + 0.5
    rpm(core, 1600)                              # too late, and tick() has not run
    check("a feedback after the timeout does not pass the test",
          test.outcome == TestOutcome.NO_REPLY and core.state(ESC).tests_passed == 0
          and core.state(ESC).latest[RPM] == 1600)

    # --- Two sends before any reply ------------------------------------------------------------------------------
    core, clock, events = ready()
    send(core, 10)
    clock.now += 0.1
    send(core, 20)
    first, second = core.pending_tests(ESC)
    check("two sends before any reply: two pending tests, oldest first",
          (first.value_sent, second.value_sent) == (10, 20) and first.id < second.id)
    clock.now += 0.1
    rpm(core, 400)
    check("the first feedback closes the OLDEST test",
          first.outcome == TestOutcome.PASSED and first.feedback_value == 400
          and second.outcome == TestOutcome.PENDING and core.pending_tests(ESC) == [second])
    clock.now += 0.1
    rpm(core, 800)
    check("the next feedback closes the next one",
          second.outcome == TestOutcome.PASSED and second.feedback_value == 800
          and core.pending_tests() == [])
    check("  durations come from each send",
          abs(first.duration - 0.2) < 1e-9 and abs(second.duration - 0.2) < 1e-9)

    # --- Counts after a mix of results --------------------------------------------------------------------------------
    core, clock, events = ready()
    send(core, 10); clock.now += 0.1; rpm(core, 1)                  # passed
    send(core, 20); clock.now += 0.1; rpm(core, 2)                  # passed
    send(core, 30); clock.now += TIMEOUT; core.tick()               # no reply
    send(core, 40); clock.now += 0.1; rpm(core, 4)                  # passed
    send(core, 50); core.set_link(False)                            # no reply (link lost)
    st = core.state(ESC)
    check("counts after a mix: total 5, passed 3, no reply 2",
          (st.tests_total, st.tests_passed, st.tests_no_reply) == (5, 3, 2))
    check("  the other components have no tests",
          all(core.state(c).tests_total == 0 and core.state(c).previous_test is None for c in OTHERS))

    # --- Previous-test summary ------------------------------------------------------------------------------------------------
    core, clock, events = ready()
    check("previous test: none before any test ends", core.state(ESC).previous_test is None)
    send(core, 40)
    sent_at = clock.now
    clock.now += 0.3
    rpm(core, 1600)
    prev = core.state(ESC).previous_test
    check("previous test holds value sent, feedback, outcome, duration and time",
          prev.value_sent == 40 and prev.feedback_value == 1600 and prev.feedback_kind == RPM
          and prev.outcome == TestOutcome.PASSED and abs(prev.duration - 0.3) < 1e-9
          and prev.time_sent == sent_at and prev.time_replied == clock.now)
    send(core, 60)
    clock.now += TIMEOUT
    core.tick()
    prev = core.state(ESC).previous_test
    check("the next test that ends replaces it",
          prev.value_sent == 60 and prev.outcome == TestOutcome.NO_REPLY)

    # --- Link lost with tests pending --------------------------------------------------------------------------------------------
    core, clock, events = ready()
    send(core, 10)
    clock.now += 0.2
    send(core, 20)
    first, second = core.pending_tests(ESC)
    clock.now += 0.3
    events.clear()
    core.set_link(False)
    check("link lost with tests pending: they end as no reply at once",
          first.outcome == TestOutcome.NO_REPLY and second.outcome == TestOutcome.NO_REPLY
          and core.pending_tests() == [] and core.state(ESC).tests_no_reply == 2)
    check("  with the time they had waited",
          abs(first.duration - 0.5) < 1e-9 and abs(second.duration - 0.3) < 1e-9)
    check("  events: link_state first, the tests, then the code going to 00",
          events[0].kind == bench_core.LINK_STATE
          and [e.kind for e in events].count(bench_core.TEST_FINISHED) == 2
          and events[-1].kind == bench_core.COMPONENT_CHANGED
          and events[-1].data["new"] == LinkCode.NONE)
    core.set_link(False)
    check("  losing an already lost link ends nothing more", core.state(ESC).tests_total == 2)

    # --- Echo ----------------------------------------------------------------------------------------------------------------------------
    core, clock, events = ready()
    send(core, 40)
    sent = sent_message(ESC, THROTTLE, 40)
    clock.now += WINDOW / 2
    events.clear()
    copy = rx(sent.raw)
    core.receive(copy)
    check("a received copy of the last sent message within ECHO_WINDOW_S is marked echo",
          copy.echo is True)
    check("  counted as an echo, and still counted as received",
          core.counters.echoes == 1 and core.counters.messages_to_pc == 2
          and core.counters.bytes_to_pc == 3 + 5)
    check("  not applied: no latest value, no value_updated",
          core.state(ESC).latest == {} and all(e.kind != bench_core.VALUE_UPDATED for e in events))
    check("  not feedback: the test stays pending and nothing finished",
          len(core.pending_tests(ESC)) == 1 and core.state(ESC).tests_total == 0
          and all(e.kind != bench_core.TEST_FINISHED for e in events))
    check("  shown: one message_added with applied False, and in the history",
          kinds(events) == [bench_core.MESSAGE_ADDED] and events[0].data["applied"] is False
          and events[0].message is copy and core.state(ESC).history[-1].message is copy
          and core.state(ESC).history[-1].warning is None)
    check("  no protocol error and no warning counted",
          core.counters.data_not_applied == 0 and core.counters.bad_checksums == 0)
    copy2 = rx(sent.raw)
    core.receive(copy2)
    check("  a second copy inside the window is also an echo (a repeated send echoes twice)",
          copy2.echo is True and core.counters.echoes == 2)
    rpm(core, 1600)
    check("  the real feedback still closes the test afterwards",
          core.state(ESC).tests_passed == 1 and core.state(ESC).latest == {RPM: 1600})

    core, clock, events = ready()
    send(core, 40)
    clock.now += WINDOW + 0.1
    late = rx(sent_message(ESC, THROTTLE, 40).raw)
    core.receive(late)
    check("the same bytes after the window are a normal message",
          late.echo is False and core.counters.echoes == 0
          and core.state(ESC).latest == {THROTTLE: 40})
    core, clock, events = ready()
    send(core, 40)
    core.receive(data(ESC, THROTTLE, 41))
    check("different bytes inside the window are not an echo",
          core.counters.echoes == 0 and core.state(ESC).latest == {THROTTLE: 41})
    core, clock, events = ready()
    core.receive(data(ESC, THROTTLE, 40))
    check("with nothing sent yet, nothing is an echo", core.counters.echoes == 0)

    # =====================================================================================
    # Step 2.12: the connection event says which components are newly connected
    # =====================================================================================
    clock = FakeClock()
    core = BenchCore(clock=clock)
    events = []
    core.subscribe(events.append)
    codes_seen_by_listener = []

    def probe(event):
        if event.kind == bench_core.MESSAGE_ADDED and "newly_connected" in event.data:
            codes_seen_by_listener.append(core.link_code(Component.ESC_MOTOR))

    core.subscribe(probe)

    def newly(message):
        """Receive a connection message, return its newly_connected list."""
        events.clear()
        core.receive(message)
        added = [e for e in events if e.kind == bench_core.MESSAGE_ADDED]
        return added[0].data.get("newly_connected") if added else "no event"

    core.set_link(True)
    check("a first connection message: the ESC/Motor is newly connected",
          newly(conn(esc=0b11)) == [Component.ESC_MOTOR])
    check("  the codes are already updated when that event is raised",
          codes_seen_by_listener == [LinkCode.BOTH])
    check("  and the component_changed events still follow the message_added",
          kinds(events) == [bench_core.MESSAGE_ADDED, bench_core.COMPONENT_CHANGED])
    check("the same message again: nobody newly connected", newly(conn(esc=0b11)) == [])
    check("a code that only changes (11 to 01): nobody newly connected",
          newly(conn(esc=0b01)) == [])
    check("  and 01 to 11 as well", newly(conn(esc=0b11)) == [])
    check("two components connecting at once, listed in the fixed component order",
          newly(conn(esc=0b11, strobes=0b01, gps=0b10))
          == [Component.STROBES, Component.GPS])
    check("a connection message where every component is 00: nobody newly connected",
          newly(conn()) == [])
    check("  the ESC/Motor is then newly connected again when it comes back",
          newly(conn(esc=0b01)) == [Component.ESC_MOTOR])
    core.set_link(False)
    core.set_link(True)
    check("after the link was lost and came back, a repeat connects it again",
          newly(conn(esc=0b01)) == [Component.ESC_MOTOR])
    good = conn(esc=0b11)
    bad = rx(good.raw[:-1] + bytes([good.raw[-1] ^ 0xFF]))
    bad_result = newly(bad)
    check("a connection message with a bad checksum is shown but carries no newly_connected",
          bad_result is None and kinds(events)[0] == bench_core.MESSAGE_ADDED
          and events[0].data["applied"] is False)
    events.clear()
    core.receive(data(Component.ESC_MOTOR, InfoKind.RPM, 5))
    check("data messages do not carry newly_connected",
          all("newly_connected" not in e.data for e in events))

    # --- Works with the real assembler -------------------------------------------------------------
    clock = FakeClock()
    asm = frame_assembler.FrameAssembler(clock=clock)
    core = BenchCore(clock=clock)
    for ev in asm.feed(bytes([0x80, 0x04, 0x84, 0x00, 0x20, 0x80, 0x06, 0xA4, 0x02])):
        if isinstance(ev, frame_assembler.MalformedReport):
            core.report_malformed(ev)
        else:
            core.receive(ev)
    check("assembler output fed straight in: 01, RPM 1700, one malformed report",
          core.link_code(Component.ESC_MOTOR) == LinkCode.RECEIVE_ONLY
          and core.state(Component.ESC_MOTOR).latest.get(InfoKind.RPM) == 1700
          and core.counters.malformed_frames == 1)

    print()
    if _failed:
        print(f"{_failed} check(s) FAILED")
        sys.exit(1)
    print("All checks passed")


if __name__ == "__main__":
    main()