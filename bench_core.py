"""bench_core.py - the only owner of component state (STRUCTURE.md section 11).

It applies messages, counts problems and raises events. It knows nothing
about the serial port, the window or the files: those listen to its events.

Step 2.4 covers: link codes, last connected, latest values, history,
counters and the events. Step 2.10 adds tests, timeouts and echo:

- A TEST is a control value the PC sent plus the micro's feedback
  (STRUCTURE.md 11.4). record_sent() opens a pending test for a control
  message. The next applied data message from the same component whose kind
  the control expects closes the OLDEST pending test of that component and
  control as passed, with its duration. A test with no feedback after
  config.REPLY_TIMEOUT_S ends as no reply: tick() (call it about every
  50 ms) closes them, and so does a lost link, at once. A feedback that
  arrives after the timeout is a normal reading and does not pass the test.
  Each component counts tests performed (passed + no reply; a pending test
  is not performed yet) and keeps the previous test.
- SERIES (step 2.11, STRUCTURE.md 11.7): every data message that was applied
  adds a point to the (component, kind, received) series, and every data
  message the PC sent adds a point to the (component, kind, sent) series,
  both in a SeriesStore (bench.series). A bad checksum, an echo, data that
  was not allowed and connection messages add nothing. Each point raises
  series_updated.
- ECHO (STRUCTURE.md 11.5): a received message with the same bytes as the
  last sent message, within config.ECHO_WINDOW_S of it, is marked echo
  (message.echo = True). It is counted, shown in the history and the events,
  and NOT applied: no latest value, no test closed, no warning.

Threading: call it from the UI thread only. It needs no locks.

Clock: pass the same wall clock (time.time) that the frame assembler uses.
Tests pass a fake clock and never wait.
"""

import logging
import time as _time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Deque, Dict, List, Optional

import components
import config
import protocol
from frame_assembler import MalformedReport
from models import (Component, InfoKind, LinkCode, Message, MessageKind,
                    TestOutcome, TestRecord)
from series_store import SeriesStore, Source

log = logging.getLogger(__name__)

# --- Event kinds (STRUCTURE.md section 11.10) --------------------------------
LINK_STATE = "link_state"                # the connection state changed
COMPONENT_CHANGED = "component_changed"  # a link code, last connected or counts changed
MESSAGE_ADDED = "message_added"          # any message, sent or received
VALUE_UPDATED = "value_updated"          # a latest value changed
PROTOCOL_ERROR = "protocol_error"        # bad checksum, malformed frame, or data not allowed
TEST_STARTED = "test_started"            # a control value was sent (data["test"])
TEST_FINISHED = "test_finished"          # a test ended passed or no reply (data["test"])
SERIES_UPDATED = "series_updated"        # a series got a point (data kind, source, point)
# focus_component is raised by navigator.py (step 2.12), not by the bench.
#
# Every message_added event carries data["applied"] (True when the message
# changed state or was a sent message, False for a bad checksum, an echo or
# data that was not allowed) and data["test_id"] (the test a sent message
# opened, or the test a feedback message closed, otherwise None).
#
# The message_added event of an applied connection message also carries
# data["newly_connected"]: the components whose link code went from 00 to
# something else because of it, in the fixed component order (the navigator
# uses it). The codes of all four components are already updated when the
# event is raised.


@dataclass
class Event:
    kind: str
    time: float
    component: Optional[Component] = None
    message: Optional[Message] = None
    text: str = ""
    data: Dict[str, Any] = field(default_factory=dict)


@dataclass
class HistoryEntry:
    """One line of a component's message history."""
    time: float
    message: Optional[Message]
    text: str
    warning: Optional[str] = None   # set when the message was NOT applied, and why


@dataclass
class BenchCounters:
    """Messages, bytes and problems seen by the bench (STRUCTURE.md section 10)."""
    messages_to_pc: int = 0
    messages_to_micro: int = 0
    bytes_to_pc: int = 0
    bytes_to_micro: int = 0
    bad_checksums: int = 0
    malformed_frames: int = 0
    echoes: int = 0
    data_not_applied: int = 0   # data from a component that may not send


@dataclass
class ComponentState:
    component: Component
    link_code: LinkCode = LinkCode.NONE
    last_connected: Optional[float] = None
    latest: Dict[InfoKind, int] = field(default_factory=dict)
    latest_time: Dict[InfoKind, float] = field(default_factory=dict)
    history: Deque[HistoryEntry] = field(
        default_factory=lambda: deque(maxlen=config.MESSAGE_HISTORY_MAX))
    # Tests (step 2.10): tests_total = tests_passed + tests_no_reply.
    tests_total: int = 0
    tests_passed: int = 0
    tests_no_reply: int = 0
    previous_test: Optional[TestRecord] = None
    # Every finished test, oldest first, at most TEST_HISTORY_MAX (step 2.13).
    tests: Deque[TestRecord] = field(
        default_factory=lambda: deque(maxlen=config.TEST_HISTORY_MAX))


def _hex(raw: bytes) -> str:
    return " ".join(f"{b:02X}" for b in raw)


class BenchCore:
    def __init__(self, clock: Callable[[], float] = _time.time, registry=None,
                 series: Optional[SeriesStore] = None):
        """Create the bench.

        Args:
            clock: function returning wall-clock seconds.
            registry: optional component profiles (tests use their own to
                try a control whose feedback includes an extra reading).
            series: the SeriesStore to feed; a new one is made if not given.
                It is available afterwards as bench.series.
        """
        self._clock = clock
        self._registry = registry
        self.series: SeriesStore = series if series is not None else SeriesStore()
        self._pending: Dict[Component, List[TestRecord]] = {c: [] for c in Component}
        self._next_test_id = 1
        self._last_sent: Optional[Message] = None       # for echo detection
        self._last_sent_time: float = 0.0
        self._states: Dict[Component, ComponentState] = {c: ComponentState(c) for c in Component}
        self.counters = BenchCounters()
        self.link_connected = False
        self._listeners: List[Callable[[Event], None]] = []
        self._queue: List[Event] = []
        self._dispatching = False

    # -- reading state -------------------------------------------------------
    def state(self, component: Component) -> ComponentState:
        return self._states[component]

    @property
    def states(self) -> Dict[Component, ComponentState]:
        return self._states

    def link_code(self, component: Component) -> LinkCode:
        return self._states[component].link_code

    def pending_tests(self, component: Optional[Component] = None) -> List[TestRecord]:
        """The tests still waiting for feedback, oldest first.

        Args:
            component: only this component's tests; default is all four
                (ordered by the time they were sent).
        """
        if component is not None:
            return list(self._pending[component])
        every = [t for tests in self._pending.values() for t in tests]
        return sorted(every, key=lambda t: t.id)

    def restore_component(self, component: Component, last_connected: Optional[float],
                          tests: List[TestRecord], previous_test: Optional[TestRecord],
                          tests_total: int, tests_passed: int, tests_no_reply: int) -> None:
        """Put back what bench_store saved in an earlier run (step 2.13).

        Call it before the first message is applied. It raises no events.
        The link code stays 00: a restored component is not connected until
        the micro says so. New test ids carry on after the highest restored id.
        """
        st = self._states[component]
        st.last_connected = last_connected
        st.tests.clear()
        st.tests.extend(tests)
        st.previous_test = previous_test
        st.tests_total = tests_total
        st.tests_passed = tests_passed
        st.tests_no_reply = tests_no_reply
        known = [t.id for t in tests] + ([previous_test.id] if previous_test else [])
        if known:
            self._next_test_id = max(self._next_test_id, max(known) + 1)

    # -- events --------------------------------------------------------------
    def subscribe(self, listener: Callable[[Event], None]) -> None:
        """Listeners receive every event, in the order the events happened."""
        if listener not in self._listeners:
            self._listeners.append(listener)

    def unsubscribe(self, listener: Callable[[Event], None]) -> None:
        if listener in self._listeners:
            self._listeners.remove(listener)

    def _emit(self, what: str, component: Optional[Component] = None,
              message: Optional[Message] = None, text: str = "", **data: Any) -> None:
        self._queue.append(Event(what, self._clock(), component, message, text, data))
        if self._dispatching:
            return  # a listener caused this event: it is delivered after the current one
        self._dispatching = True
        try:
            while self._queue:
                event = self._queue.pop(0)
                for listener in list(self._listeners):
                    try:
                        listener(event)
                    except Exception:
                        log.exception("a bench event listener failed")
        finally:
            self._dispatching = False

    # -- link ----------------------------------------------------------------
    def set_link(self, connected: bool) -> None:
        """The converter port is open (True) or lost (False)."""
        changed = connected != self.link_connected
        self.link_connected = connected
        if changed:
            self._emit(LINK_STATE, text="Connected" if connected else "Link lost", connected=connected)
        if not connected:
            # Tests still waiting for feedback can never get it now.
            self._expire(self._clock(), everything=True)
            # Every component goes to 00. Last connected is kept.
            for comp, st in self._states.items():
                if st.link_code != LinkCode.NONE:
                    old, st.link_code = st.link_code, LinkCode.NONE
                    self._emit(COMPONENT_CHANGED, comp, text="Link lost", old=old, new=LinkCode.NONE)

    # -- received messages -----------------------------------------------------
    def receive(self, message: Message) -> None:
        """Apply one message received from the micro."""
        now = self._clock()
        c = self.counters
        c.messages_to_pc += 1
        c.bytes_to_pc += len(message.raw)

        # Tests that ran out of time end first, so a late feedback cannot pass them.
        self._expire(now)

        if self._is_echo(message, now):
            self._receive_echo(message, now)
        elif not message.checksum_ok:
            self._receive_bad_checksum(message, now)
        elif message.kind == MessageKind.CONNECTION:
            self._receive_connection(message, now)
        else:
            self._receive_data(message, now)

    def _receive_bad_checksum(self, message: Message, now: float) -> None:
        self.counters.bad_checksums += 1
        comp = message.component if message.kind == MessageKind.DATA else None
        if comp is not None:
            self._states[comp].history.append(
                HistoryEntry(now, message, protocol.describe(message), "Bad checksum, not applied"))
        text = f"Bad checksum, message ignored: {_hex(message.raw)}"
        self._emit(MESSAGE_ADDED, comp, message, protocol.describe(message),
                   applied=False, test_id=None)
        self._emit(PROTOCOL_ERROR, comp, message, text)

    def _receive_connection(self, message: Message, now: float) -> None:
        # All four components are updated first, so every listener sees the
        # new state whichever event it is told about.
        changes = []
        newly_connected = []
        for comp in Component:   # fixed order, so events are predictable
            st = self._states[comp]
            new = message.link_codes.get(comp, LinkCode.NONE)
            old = st.link_code
            st.link_code = new
            if new != LinkCode.NONE:
                st.last_connected = now
            if old == LinkCode.NONE and new != LinkCode.NONE:
                newly_connected.append(comp)
            if new != LinkCode.NONE or old != new:
                changes.append((comp, old, new))
        self._emit(MESSAGE_ADDED, None, message, protocol.describe(message),
                   applied=True, test_id=None, newly_connected=newly_connected)
        for comp, old, new in changes:
            self._emit(COMPONENT_CHANGED, comp, message,
                       f"Link {old.bits} -> {new.bits}", old=old, new=new)

    def _receive_data(self, message: Message, now: float) -> None:
        comp = message.component
        st = self._states[comp]
        text = protocol.describe(message)

        if not st.link_code.pc_receives:
            warning = f"{comp.value} sent data while its link is {st.link_code.bits}, not applied"
            st.history.append(HistoryEntry(now, message, text, warning))
            self.counters.data_not_applied += 1
            self._emit(MESSAGE_ADDED, comp, message, text, applied=False, test_id=None)
            self._emit(PROTOCOL_ERROR, comp, message, warning)
            return

        st.latest[message.info] = message.value
        st.latest_time[message.info] = now
        st.history.append(HistoryEntry(now, message, text))
        self.series.add(comp, message.info, Source.RECEIVED, now, message.value)
        test = self._match_test(comp, message.info)
        if test is not None:
            self._pending[comp].remove(test)
            test.feedback_kind = message.info
            test.feedback_value = message.value
            test.time_replied = now
            self._close_test(test, TestOutcome.PASSED, now)
        self._emit(MESSAGE_ADDED, comp, message, text, applied=True,
                   test_id=test.id if test else None)
        self._emit(VALUE_UPDATED, comp, message, text, kind=message.info, value=message.value)
        self._emit(SERIES_UPDATED, comp, message, text, kind=message.info,
                   source=Source.RECEIVED, point=(now, message.value))
        if test is not None:
            self._announce_finished(test)

    # -- malformed bytes from the assembler ---------------------------------------
    def report_malformed(self, report: MalformedReport) -> None:
        self.counters.malformed_frames += 1
        self._emit(PROTOCOL_ERROR, None, None, report.describe(), report=report)

    # -- sent messages --------------------------------------------------------------
    def record_sent(self, message: Message) -> None:
        """Record a message the PC sent, and open a test if it is a control value.

        A test is opened for a data message that is one of its component's
        controls and expects feedback. The message_added event comes first
        (with the new test's id in data["test_id"]), then series_updated for
        the sent series, then test_started.
        """
        now = self._clock()
        self.counters.messages_to_micro += 1
        self.counters.bytes_to_micro += len(message.raw)
        self._last_sent = message
        self._last_sent_time = now
        comp = message.component if message.kind == MessageKind.DATA else None
        text = protocol.describe(message)
        if comp is not None:
            self._states[comp].history.append(HistoryEntry(now, message, text))
            self.series.add(comp, message.info, Source.SENT, now, message.value)

        test = self._open_test(message, now)
        self._emit(MESSAGE_ADDED, comp, message, text, applied=True,
                   test_id=test.id if test else None)
        if comp is not None:
            self._emit(SERIES_UPDATED, comp, message, text, kind=message.info,
                       source=Source.SENT, point=(now, message.value))
        if test is not None:
            self._emit(TEST_STARTED, comp, message,
                       f"{comp.value} {test.control_kind.value} {test.value_sent}: waiting for feedback",
                       test=test)

    # -- tests -----------------------------------------------------------------------
    def tick(self) -> None:
        """End the tests that have waited REPLY_TIMEOUT_S. Call about every 50 ms."""
        self._expire(self._clock())

    def _open_test(self, message: Message, now: float) -> Optional[TestRecord]:
        if message.kind != MessageKind.DATA or message.component is None:
            return None
        control = components.control_for(message.component, message.info, self._registry)
        if control is None or not control.expects:
            return None
        test = TestRecord(id=self._next_test_id, component=message.component,
                          control_kind=message.info, value_sent=message.value,
                          time_sent=now)
        self._next_test_id += 1
        self._pending[message.component].append(test)
        return test

    def _match_test(self, component: Component, info: InfoKind) -> Optional[TestRecord]:
        """The oldest pending test of this component whose control expects this feedback."""
        for test in self._pending[component]:
            control = components.control_for(component, test.control_kind, self._registry)
            if control is not None and info in control.expects:
                return test
        return None

    def _expire(self, now: float, everything: bool = False) -> None:
        """End pending tests as no reply: the timed-out ones, or all of them."""
        for comp in Component:
            pending = self._pending[comp]
            while pending and (everything
                               or now - pending[0].time_sent >= config.REPLY_TIMEOUT_S):
                self._finish(pending.pop(0), TestOutcome.NO_REPLY, now)

    def _finish(self, test: TestRecord, outcome: TestOutcome, now: float) -> None:
        """Close a test (already removed from pending) and tell everyone."""
        self._close_test(test, outcome, now)
        self._announce_finished(test)

    def _close_test(self, test: TestRecord, outcome: TestOutcome, now: float) -> None:
        """Record the outcome, the duration and the counts. Raises no events."""
        test.outcome = outcome
        test.duration = now - test.time_sent
        st = self._states[test.component]
        st.tests_total += 1
        if outcome == TestOutcome.PASSED:
            st.tests_passed += 1
        else:
            st.tests_no_reply += 1
        st.previous_test = test
        st.tests.append(test)

    def _announce_finished(self, test: TestRecord) -> None:
        """Raise test_finished, then component_changed for the new counts."""
        st = self._states[test.component]
        outcome = test.outcome
        what = f"{test.component.value} {test.control_kind.value} {test.value_sent}"
        if outcome == TestOutcome.PASSED:
            text = (f"{what}: Passed, {test.feedback_kind.value} "
                    f"{test.feedback_value} after {test.duration:.2f} s")
        else:
            text = f"{what}: No reply after {test.duration:.2f} s"
        self._emit(TEST_FINISHED, test.component, None, text, test=test)
        # The counts changed, so the component card needs a refresh.
        code = st.link_code
        self._emit(COMPONENT_CHANGED, test.component, None,
                   f"Tests {st.tests_total} (passed {st.tests_passed}, "
                   f"no reply {st.tests_no_reply})", old=code, new=code)

    # -- echo ---------------------------------------------------------------------------
    def _is_echo(self, message: Message, now: float) -> bool:
        return (self._last_sent is not None
                and message.raw == self._last_sent.raw
                and now - self._last_sent_time <= config.ECHO_WINDOW_S)

    def _receive_echo(self, message: Message, now: float) -> None:
        """Our own message came back: show it and count it, apply nothing."""
        message.echo = True
        self.counters.echoes += 1
        comp = message.component if message.kind == MessageKind.DATA else None
        text = protocol.describe(message) + " (echo)"
        if comp is not None:
            self._states[comp].history.append(HistoryEntry(now, message, text))
        self._emit(MESSAGE_ADDED, comp, message, text, applied=False, test_id=None)