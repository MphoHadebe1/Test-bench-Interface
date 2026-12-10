"""Step 2.11 check. Run from the project folder:

    python -m tests.test_series_store

Checks series_store.py on its own, then the hook in bench_core that feeds it.
It opens no window and uses no COM port.
"""

import os
import sys

# Lets this file also run directly (python tests/test_series_store.py)
# by making the project folder importable.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bench_core  # noqa: E402
import config  # noqa: E402
import protocol  # noqa: E402
from bench_core import BenchCore  # noqa: E402
from models import Component, Direction, InfoKind, LinkCode, Message, MessageKind  # noqa: E402
from series_store import SeriesKey, SeriesStats, SeriesStore, Source  # noqa: E402

ESC = Component.ESC_MOTOR
OTHERS = [Component.STROBES, Component.GPS, Component.LIDAR]
THROTTLE = InfoKind.THROTTLE
RPM = InfoKind.RPM
RECEIVED = Source.RECEIVED
SENT = Source.SENT

_failed = []


def check(name, condition):
    print(("PASS  " if condition else "FAIL  ") + name)
    if not condition:
        _failed.append(name)


class FakeClock:
    def __init__(self, start=1000.0):
        self.now = start

    def __call__(self):
        return self.now


def data(component, info, value):
    message = Message(kind=MessageKind.DATA, component=component, info=info, value=value)
    return protocol.decode(protocol.encode(message), direction=Direction.TO_PC)


def sent(component, info, value):
    message = Message(kind=MessageKind.DATA, component=component, info=info, value=value)
    return protocol.decode(protocol.encode(message), direction=Direction.TO_CONVERTER)


def conn(esc=0, gps=0):
    package = (gps << 4) | (esc << 2)
    return protocol.decode(bytes([0x80, package, 0x80 ^ package]), direction=Direction.TO_PC)


def main():
    print("test_series_store.py (step 2.11)\n")

    # --- Throttle sent and RPM received: two separate series ---------------------------------------
    store = SeriesStore()
    store.add(ESC, THROTTLE, SENT, 1.0, 40)
    store.add(ESC, RPM, RECEIVED, 1.2, 1600)
    store.add(ESC, THROTTLE, SENT, 2.0, 50)
    store.add(ESC, RPM, RECEIVED, 2.2, 2000)
    check("throttle sent and RPM received are two separate series",
          store.series(ESC, THROTTLE, SENT) == [(1.0, 40), (2.0, 50)]
          and store.series(ESC, RPM, RECEIVED) == [(1.2, 1600), (2.2, 2000)])
    check("  the same kind from the other source is a different, empty series",
          store.series(ESC, THROTTLE, RECEIVED) == [] and store.series(ESC, RPM, SENT) == [])
    check("  points are in the order they were added, oldest first",
          [t for t, _ in store.series(ESC, THROTTLE, SENT)] == [1.0, 2.0])
    store.add(Component.GPS, RPM, RECEIVED, 9.0, 7)
    check("  another component's series are separate too",
          store.series(Component.GPS, RPM, RECEIVED) == [(9.0, 7)]
          and store.series(ESC, RPM, RECEIVED) == [(1.2, 1600), (2.2, 2000)])

    # --- available_series -----------------------------------------------------------------------------------
    check("available_series lists the kinds and sources that have data, with labels",
          store.available_series(ESC) == [SeriesKey(RPM, RECEIVED), SeriesKey(THROTTLE, SENT)]
          and [k.label for k in store.available_series(ESC)]
          == ["RPM (received)", "Throttle (sent)"])
    check("  a key unpacks as (kind, source)",
          [(k, s) for k, s in store.available_series(ESC)] == [(RPM, RECEIVED), (THROTTLE, SENT)])
    check("  only the component asked about",
          store.available_series(Component.GPS) == [SeriesKey(RPM, RECEIVED)])
    check("  a component with no data has none",
          store.available_series(Component.LIDAR) == [] and store.available_series(Component.STROBES) == [])
    store.add(ESC, THROTTLE, RECEIVED, 3.0, 55)
    check("  a new source for a kind adds its own entry, in a fixed order",
          store.available_series(ESC) == [SeriesKey(RPM, RECEIVED), SeriesKey(THROTTLE, RECEIVED),
                                          SeriesKey(THROTTLE, SENT)])
    mixed = SeriesStore()
    mixed.add(ESC, THROTTLE, RECEIVED, 1.0, 1)
    mixed.add(ESC, RPM, SENT, 1.0, 1)
    mixed.add(ESC, RPM, RECEIVED, 1.0, 1)
    check("  the order is by kind first, then received before sent",
          mixed.available_series(ESC) == [SeriesKey(RPM, RECEIVED), SeriesKey(RPM, SENT),
                                          SeriesKey(THROTTLE, RECEIVED)])
    fresh = SeriesStore()
    check("  a store with nothing in it lists nothing",
          all(fresh.available_series(c) == [] for c in Component))

    # --- More than SERIES_MAX_POINTS points ------------------------------------------------------------------------
    saved = config.SERIES_MAX_POINTS
    config.SERIES_MAX_POINTS = 100
    try:
        small = SeriesStore()
    finally:
        config.SERIES_MAX_POINTS = saved
    check("the limit defaults to config.SERIES_MAX_POINTS, read when the store is made",
          small.max_points == 100 and SeriesStore().max_points == saved == 5000)
    for i in range(250):
        small.add(ESC, RPM, RECEIVED, float(i), i * 10)
    points = small.series(ESC, RPM, RECEIVED)
    check("more than the limit: only the limit is kept", len(points) == 100)
    check("  the oldest are dropped and the newest kept",
          points[0] == (150.0, 1500) and points[-1] == (249.0, 2490))
    check("  what is kept is still in order and unbroken",
          [t for t, _ in points] == [float(i) for i in range(150, 250)])
    check("  the statistics cover only what is kept",
          small.stats(ESC, RPM, RECEIVED).count == 100
          and small.stats(ESC, RPM, RECEIVED).minimum == 1500)
    check("  a series at the limit still takes the next point",
          (small.add(ESC, RPM, RECEIVED, 250.0, 7), small.series(ESC, RPM, RECEIVED)[-1])[1] == (250.0, 7)
          and len(small.series(ESC, RPM, RECEIVED)) == 100)
    other = SeriesStore(max_points=3)
    for i in range(5):
        other.add(ESC, THROTTLE, SENT, float(i), i)
        other.add(ESC, RPM, RECEIVED, float(i), i)
    check("  the limit applies to each series, and max_points can be given",
          other.series(ESC, THROTTLE, SENT) == [(2.0, 2), (3.0, 3), (4.0, 4)]
          and other.series(ESC, RPM, RECEIVED) == [(2.0, 2), (3.0, 3), (4.0, 4)])

    # --- stats for a known set of points ----------------------------------------------------------------------------
    known = SeriesStore()
    for t, v in [(0.0, 10), (1.0, 40), (2.0, 20), (3.0, 30)]:
        known.add(ESC, RPM, RECEIVED, t, v)
    st = known.stats(ESC, RPM, RECEIVED)
    check("stats: count, latest, minimum, maximum and average are right",
          st.count == 4 and st.latest == 30 and st.minimum == 10 and st.maximum == 40
          and st.average == 25.0)
    check("  rate is points per second over the span (3 intervals in 3 s = 1.0)",
          st.rate == 1.0)
    check("  latest is the newest point, not the largest", st.latest != st.maximum)
    fast = SeriesStore()
    for i in range(11):
        fast.add(ESC, RPM, RECEIVED, i * 0.1, i)
    check("  rate for 11 points over 1 second is 10 per second",
          abs(fast.stats(ESC, RPM, RECEIVED).rate - 10.0) < 1e-9)
    negative = SeriesStore()
    for t, v in [(0.0, -5), (1.0, 5), (2.0, 0)]:
        negative.add(ESC, THROTTLE, SENT, t, v)
    st = negative.stats(ESC, THROTTLE, SENT)
    check("  negative and zero values are handled",
          st.minimum == -5 and st.maximum == 5 and st.average == 0.0 and st.latest == 0)
    one = SeriesStore()
    one.add(ESC, RPM, RECEIVED, 5.0, 123)
    st = one.stats(ESC, RPM, RECEIVED)
    check("  one point: count 1 and every value that point, rate not defined",
          st.count == 1 and st.latest == st.minimum == st.maximum == st.average == 123
          and st.rate is None)
    same_time = SeriesStore()
    same_time.add(ESC, RPM, RECEIVED, 5.0, 1)
    same_time.add(ESC, RPM, RECEIVED, 5.0, 3)
    st = same_time.stats(ESC, RPM, RECEIVED)
    check("  points sharing one time: no division by zero, rate not defined",
          st.count == 2 and st.average == 2.0 and st.rate is None)
    check("  stats do not change the series",
          known.series(ESC, RPM, RECEIVED) == [(0.0, 10), (1.0, 40), (2.0, 20), (3.0, 30)])

    # --- An empty series returns empty results, not an error -------------------------------------------------------------
    empty = SeriesStore()
    try:
        points = empty.series(ESC, RPM, RECEIVED)
        st = empty.stats(ESC, RPM, RECEIVED)
        available = empty.available_series(ESC)
        raised = False
    except Exception:       # noqa: BLE001 - the point is that nothing is raised
        raised = True
    check("an empty series raises nothing", not raised)
    check("  series() is an empty list and available_series() an empty list",
          points == [] and available == [])
    check("  stats() has count 0 and nothing else",
          st == SeriesStats() and st.count == 0 and st.latest is None and st.minimum is None
          and st.maximum is None and st.average is None and st.rate is None)
    check("  a series that was never added for another component is empty as well",
          known.series(Component.LIDAR, THROTTLE, SENT) == []
          and known.stats(Component.LIDAR, THROTTLE, SENT).count == 0)

    # --- The returned list is a copy -------------------------------------------------------------------------------------------
    copy = known.series(ESC, RPM, RECEIVED)
    copy.clear()
    check("changing the list that series() returned changes nothing in the store",
          len(known.series(ESC, RPM, RECEIVED)) == 4)

    # =====================================================================================
    # The hook in bench_core
    # =====================================================================================
    def ready(link=0b11):
        clock = FakeClock()
        core = BenchCore(clock=clock)
        events = []
        core.subscribe(events.append)
        core.set_link(True)
        core.receive(conn(esc=link))
        events.clear()
        return core, clock, events

    core, clock, events = ready()
    check("the bench has a series store of its own by default",
          isinstance(core.series, SeriesStore) and core.series.available_series(ESC) == [])
    mine = SeriesStore()
    check("  or uses the one it is given", BenchCore(series=mine).series is mine)

    core, clock, events = ready()
    t_sent = clock.now
    core.record_sent(sent(ESC, THROTTLE, 40))
    clock.now += 0.25
    t_rx = clock.now
    core.receive(data(ESC, RPM, 1600))
    check("a throttle sent and an RPM received become two separate series",
          core.series.series(ESC, THROTTLE, SENT) == [(t_sent, 40)]
          and core.series.series(ESC, RPM, RECEIVED) == [(t_rx, 1600)]
          and core.series.series(ESC, THROTTLE, RECEIVED) == []
          and core.series.series(ESC, RPM, SENT) == [])
    check("  available_series shows exactly those two",
          [k.label for k in core.series.available_series(ESC)]
          == ["RPM (received)", "Throttle (sent)"])
    check("  no other component got a series",
          all(core.series.available_series(c) == [] for c in OTHERS))
    updates = [e for e in events if e.kind == bench_core.SERIES_UPDATED]
    check("  each point raised series_updated with the kind, source and point",
          len(updates) == 2
          and (updates[0].component, updates[0].data["kind"], updates[0].data["source"],
               updates[0].data["point"]) == (ESC, THROTTLE, SENT, (t_sent, 40))
          and (updates[1].component, updates[1].data["kind"], updates[1].data["source"],
               updates[1].data["point"]) == (ESC, RPM, RECEIVED, (t_rx, 1600)))
    seen = []
    core2, clock2, _ = ready()
    core2.subscribe(lambda e: seen.append(len(core2.series.series(ESC, RPM, RECEIVED)))
                    if e.kind == bench_core.SERIES_UPDATED else None)
    core2.receive(data(ESC, RPM, 5))
    check("  a listener of series_updated finds the new point in the store", seen == [1])

    for i in range(3):
        clock.now += 1.0
        core.receive(data(ESC, RPM, 1000 + i))
    check("  every applied reading adds a point, in order",
          [v for _, v in core.series.series(ESC, RPM, RECEIVED)] == [1600, 1000, 1001, 1002])
    check("  and it matches the latest value the bench holds",
          core.series.stats(ESC, RPM, RECEIVED).latest == core.state(ESC).latest[RPM] == 1002)

    # What must NOT add a point
    core, clock, events = ready()
    core.record_sent(sent(ESC, THROTTLE, 40))
    events.clear()
    count = len(core.series.series(ESC, THROTTLE, RECEIVED))
    echo = data(ESC, THROTTLE, 40)
    core.receive(echo)
    check("an echo adds no point and raises no series_updated",
          echo.echo is True and core.series.series(ESC, THROTTLE, RECEIVED) == []
          and count == 0 and all(e.kind != bench_core.SERIES_UPDATED for e in events))

    core, clock, events = ready()
    good = data(ESC, RPM, 1600)
    bad = protocol.decode(good.raw[:-1] + bytes([good.raw[-1] ^ 0xFF]), direction=Direction.TO_PC)
    core.receive(bad)
    check("a bad checksum adds no point",
          core.series.series(ESC, RPM, RECEIVED) == []
          and all(e.kind != bench_core.SERIES_UPDATED for e in events))

    core, clock, events = ready(link=0b10)
    core.receive(data(ESC, RPM, 1600))
    check("data from a component whose link does not let the PC receive adds no point",
          core.series.series(ESC, RPM, RECEIVED) == []
          and core.series.available_series(ESC) == []
          and all(e.kind != bench_core.SERIES_UPDATED for e in events))

    core, clock, events = ready()
    core.receive(conn(esc=0b11))
    check("a connection message adds no point", core.series.available_series(ESC) == [])

    core, clock, events = ready()
    core.receive(data(Component.GPS, RPM, 5))
    check("data from a component that is not connected adds no point",
          core.series.available_series(Component.GPS) == [])

    core, clock, events = ready()
    core.record_sent(sent(ESC, THROTTLE, 40))
    core.record_sent(sent(ESC, THROTTLE, 60))
    core.set_link(False)
    check("sent points stay after the link is lost (the series is a record, not a state)",
          [v for _, v in core.series.series(ESC, THROTTLE, SENT)] == [40, 60]
          and core.series.stats(ESC, THROTTLE, SENT).count == 2)

    core, clock, events = ready()
    core.record_sent(sent(Component.GPS, THROTTLE, 5))
    check("a sent data message for any component is a sent point (it is what the PC sent)",
          core.series.series(Component.GPS, THROTTLE, SENT) == [(clock.now, 5)])

    core, clock, events = ready()
    core.record_sent(protocol.decode(bytes([0x80, 0x0C, 0x8C]), direction=Direction.TO_CONVERTER))
    check("a connection message sent raw adds no point",
          all(core.series.available_series(c) == [] for c in Component))

    # A real exchange over time
    core, clock, events = ready()
    for value in (10, 20, 30):
        core.record_sent(sent(ESC, THROTTLE, value))
        clock.now += 0.1
        core.receive(data(ESC, RPM, value * 40))
        clock.now += 0.4
    s_sent = core.series.stats(ESC, THROTTLE, SENT)
    s_rx = core.series.stats(ESC, RPM, RECEIVED)
    check("a real exchange: both series have three points, matching min, max and average",
          (s_sent.count, s_sent.minimum, s_sent.maximum, s_sent.average) == (3, 10, 30, 20.0)
          and (s_rx.count, s_rx.minimum, s_rx.maximum, s_rx.average) == (3, 400, 1200, 800.0))
    check("  the rate is one point every half second, i.e. 2 per second",
          abs(s_sent.rate - 2.0) < 1e-9 and abs(s_rx.rate - 2.0) < 1e-9)

    print()
    if _failed:
        print(f"{len(_failed)} check(s) FAILED")
        sys.exit(1)
    print("All checks passed")


if __name__ == "__main__":
    main()