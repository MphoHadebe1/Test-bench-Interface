"""Step 2.12 check. Run from the project folder:

    python -m tests.test_navigator

Checks navigator.py on its own, then wired to the real bench so the
"newly connected" lists come from real connection messages. It opens no
window and uses no COM port.
"""

import logging
import os
import sys

# Lets this file also run directly (python tests/test_navigator.py)
# by making the project folder importable.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bench_core  # noqa: E402
import navigator  # noqa: E402
import protocol  # noqa: E402
from bench_core import BenchCore  # noqa: E402
from models import Component, Direction  # noqa: E402
from navigator import Navigator, Screen  # noqa: E402

STROBES = Component.STROBES
GPS = Component.GPS
ESC = Component.ESC_MOTOR
LIDAR = Component.LIDAR

_failed = []


def check(name, condition):
    print(("PASS  " if condition else "FAIL  ") + name)
    if not condition:
        _failed.append(name)


def kinds(events):
    return [e.kind for e in events]


def make():
    """A navigator and the list of events it raises."""
    nav = Navigator()
    events = []
    nav.subscribe(events.append)
    return nav, events


def conn(strobes=0, gps=0, esc=0, lidar=0):
    package = (strobes << 6) | (gps << 4) | (esc << 2) | lidar
    return protocol.decode(bytes([0x80, package, 0x80 ^ package]), direction=Direction.TO_PC)


def main():
    print("test_navigator.py (step 2.12)\n")

    # --- Start ----------------------------------------------------------------------------------
    nav, events = make()
    check("start: the Overview is showing", nav.screen == Screen.OVERVIEW)
    check("  nothing selected", nav.selected is None)
    check("  no badges", nav.badges == set() and not any(nav.is_badged(c) for c in Component))
    check("  no events", events == [])

    # --- One component newly connected: focus it ---------------------------------------------------------
    nav, events = make()
    nav.connection([ESC])
    check("one newly connected component: its screen opens",
          nav.screen == Screen.COMPONENT and nav.selected == ESC)
    check("  events: focus_component, then screen_changed (automatic)",
          kinds(events) == [navigator.FOCUS_COMPONENT, navigator.SCREEN_CHANGED]
          and events[0].component == ESC and events[1].component == ESC
          and events[1].data["reason"] == "automatic")
    check("  no badge for the component that was opened", nav.badges == set())
    for comp in Component:
        n, e = make()
        n.connection([comp])
        check(f"  works for {comp.value}", n.selected == comp and n.screen == Screen.COMPONENT)

    # --- Several newly connected: stay on the Overview and mark them ------------------------------------------
    nav, events = make()
    nav.connection([ESC, GPS])
    check("several newly connected: the Overview stays",
          nav.screen == Screen.OVERVIEW and nav.selected is None)
    check("  those components are marked, and only those",
          nav.badges == {ESC, GPS} and nav.is_badged(ESC) and not nav.is_badged(LIDAR))
    check("  one badges_changed event, no focus, no screen change",
          kinds(events) == [navigator.BADGES_CHANGED]
          and events[0].data["badges"] == {ESC, GPS})
    nav.connection([ESC, GPS])
    check("  the same two again changes nothing and raises nothing", len(events) == 1)
    nav.connection([LIDAR])
    check("  a later single connection on the Overview still focuses it",
          nav.selected == LIDAR and nav.badges == {ESC, GPS})

    # --- Nothing newly connected ------------------------------------------------------------------------------------
    nav, events = make()
    nav.connection([])
    check("no newly connected component (a repeat connection message): no change",
          nav.screen == Screen.OVERVIEW and nav.badges == set() and events == [])
    nav.connection([ESC])
    events.clear()
    nav.connection([])
    check("  also when a component screen is showing",
          nav.selected == ESC and events == [])

    # --- On a component screen another component connects ----------------------------------------------------------------
    nav, events = make()
    nav.open_component(ESC)
    events.clear()
    nav.connection([GPS])
    check("on a component screen another component connects: no switch",
          nav.screen == Screen.COMPONENT and nav.selected == ESC)
    check("  that component gets a badge", nav.badges == {GPS} and nav.is_badged(GPS))
    check("  only a badges_changed event is raised",
          kinds(events) == [navigator.BADGES_CHANGED] and events[0].data["badges"] == {GPS})
    nav.connection([LIDAR, STROBES])
    check("  several connect: still no switch, all of them badged",
          nav.selected == ESC and nav.badges == {GPS, LIDAR, STROBES})

    nav, events = make()
    nav.open_component(ESC)
    events.clear()
    nav.connection([ESC])
    check("the component already open connecting again (after a lost link) needs no badge and no change",
          nav.selected == ESC and nav.badges == set() and events == [])
    nav.connection([ESC, GPS])
    check("  several including the open one: the others are badged, the open one is not",
          nav.selected == ESC and nav.badges == {GPS})

    # --- Manual choice wins; the badge clears when the component is opened ------------------------------------------------------
    nav, events = make()
    nav.connection([ESC, GPS, LIDAR])
    check("setup: three badges on the Overview", nav.badges == {ESC, GPS, LIDAR})
    events.clear()
    nav.open_component(GPS)
    check("the user opens a component: its screen shows",
          nav.screen == Screen.COMPONENT and nav.selected == GPS)
    check("  its badge clears, the others stay", nav.badges == {ESC, LIDAR})
    check("  events: screen_changed (manual), then badges_changed",
          kinds(events) == [navigator.SCREEN_CHANGED, navigator.BADGES_CHANGED]
          and events[0].data["reason"] == "manual" and events[1].data["badges"] == {ESC, LIDAR})
    events.clear()
    nav.back()
    check("Back: the Overview, nothing selected",
          nav.screen == Screen.OVERVIEW and nav.selected is None)
    check("  the other badges stay", nav.badges == {ESC, LIDAR})
    check("  one screen_changed event (manual) with no component",
          kinds(events) == [navigator.SCREEN_CHANGED] and events[0].component is None
          and events[0].data["reason"] == "manual")
    events.clear()
    nav.back()
    check("  Back on the Overview does nothing", events == [] and nav.screen == Screen.OVERVIEW)
    nav.open_component(ESC)
    check("  opening the next component clears its badge too",
          nav.badges == {LIDAR} and nav.selected == ESC)
    events.clear()
    nav.open_component(ESC)
    check("  opening the screen already showing does nothing", events == [])
    nav.open_component(LIDAR)
    check("  opening another component from a component screen switches (manual wins)",
          nav.selected == LIDAR and nav.badges == set())
    nav.back()

    # Back, then a connection that is not new: the user's choice stands
    nav, events = make()
    nav.connection([ESC])                 # focused
    nav.back()
    events.clear()
    nav.connection([])                    # a repeat connection message
    check("after Back, a repeat connection message does not pull the user back",
          nav.screen == Screen.OVERVIEW and events == [])

    # A badge set while elsewhere clears when focus opens that component
    nav, events = make()
    nav.connection([ESC, GPS])            # badges on the Overview
    nav.open_component(LIDAR)             # the user is on Lidar
    nav.back()
    nav.connection([ESC])                 # ESC "newly" connected again, one component, on the Overview
    check("a badged component that connects again alone, with the Overview showing, is focused",
          nav.selected == ESC and nav.badges == {GPS})

    # --- Input handling ------------------------------------------------------------------------------------------------------------------
    nav, events = make()
    nav.connection([ESC, ESC, GPS, GPS])
    check("repeats in the list are one component each", nav.badges == {ESC, GPS})
    nav, events = make()
    nav.connection(iter([GPS]))
    check("any iterable works", nav.selected == GPS)
    nav, events = make()
    try:
        nav.open_component("ESC/Motor")
        raised = False
    except TypeError:
        raised = True
    check("open_component with something that is not a Component raises TypeError",
          raised and nav.screen == Screen.OVERVIEW)
    copy = nav.badges
    copy.add(ESC)
    check("badges returns a copy", nav.badges == set())

    # --- Listeners --------------------------------------------------------------------------------------------------------------------------
    nav = Navigator()
    seen = []

    def broken(event):
        raise RuntimeError("a bad listener")

    nav.subscribe(broken)
    nav.subscribe(seen.append)
    nav.subscribe(seen.append)            # the same listener twice is one listener
    logging.disable(logging.CRITICAL)     # the error this provokes is expected
    try:
        nav.connection([ESC])
    finally:
        logging.disable(logging.NOTSET)
    check("a listener that raises does not stop the others or the navigator",
          nav.selected == ESC and kinds(seen) == [navigator.FOCUS_COMPONENT, navigator.SCREEN_CHANGED])
    nav.unsubscribe(seen.append)
    logging.disable(logging.CRITICAL)
    try:
        nav.back()
    finally:
        logging.disable(logging.NOTSET)
    check("an unsubscribed listener hears nothing more", len(seen) == 2)
    nav.unsubscribe(seen.append)          # not an error to do it twice

    clock_times = []
    nav = Navigator(clock=lambda: 42.0)
    nav.subscribe(lambda e: clock_times.append(e.time))
    nav.connection([ESC])
    check("events carry the clock's time", clock_times == [42.0, 42.0])

    # =====================================================================================
    # With the real bench: the newly connected lists come from real connection messages
    # =====================================================================================
    def wired():
        bench = BenchCore()
        nav = Navigator()
        nav_events = []
        nav.subscribe(nav_events.append)

        def on_bench(event):
            if (event.kind == bench_core.MESSAGE_ADDED
                    and "newly_connected" in event.data):
                nav.connection(event.data["newly_connected"])

        bench.subscribe(on_bench)
        bench.set_link(True)
        return bench, nav, nav_events

    bench, nav, nav_events = wired()
    check("bench: nothing has connected, so the Overview is showing",
          nav.screen == Screen.OVERVIEW and nav.selected is None)
    bench.receive(conn(esc=0b11))
    check("bench: a connection message that connects only the ESC/Motor focuses it",
          nav.selected == ESC and nav.screen == Screen.COMPONENT)
    n_events = len(nav_events)
    bench.receive(conn(esc=0b11))
    check("bench: the same connection message again: no focus change, no event",
          nav.selected == ESC and len(nav_events) == n_events)
    bench.receive(conn(esc=0b01))
    bench.receive(conn(esc=0b11))
    check("bench: a code that only changes (11 -> 01 -> 11) is not newly connected",
          nav.selected == ESC and len(nav_events) == n_events and nav.badges == set())
    bench.receive(conn(esc=0b11, gps=0b01))
    check("bench: on the ESC/Motor screen the GPS connects: no switch, a badge on GPS",
          nav.selected == ESC and nav.badges == {GPS})
    nav.back()
    check("bench: Back keeps the badge", nav.screen == Screen.OVERVIEW and nav.badges == {GPS})
    nav.open_component(GPS)
    check("bench: opening the GPS clears its badge", nav.selected == GPS and nav.badges == set())
    nav.back()

    # Several at once, from the Overview, after a lost link
    bench.set_link(False)
    bench.set_link(True)
    bench.receive(conn(esc=0b11, lidar=0b10))
    check("bench: after the link was lost, two components connect at once: they are badged",
          nav.screen == Screen.OVERVIEW and nav.badges == {ESC, LIDAR})
    bench.set_link(False)
    bench.set_link(True)
    nav.open_component(STROBES)
    bench.receive(conn(strobes=0b11))
    check("bench: the open component connecting again after a lost link needs no badge",
          nav.selected == STROBES and nav.badges == {ESC, LIDAR})
    nav.back()
    bench.set_link(False)
    bench.set_link(True)
    bench.receive(conn(gps=0b11))
    check("bench: after a lost link one component connecting alone from the Overview is focused",
          nav.selected == GPS)

    # A bad checksum connection message connects nobody
    bench, nav, nav_events = wired()
    good = conn(esc=0b11)
    bad = protocol.decode(good.raw[:-1] + bytes([good.raw[-1] ^ 0xFF]), direction=Direction.TO_PC)
    bench.receive(bad)
    check("bench: a connection message with a bad checksum does not focus anything",
          nav.screen == Screen.OVERVIEW and nav_events == [])

    print()
    if _failed:
        print(f"{len(_failed)} check(s) FAILED")
        sys.exit(1)
    print("All checks passed")


if __name__ == "__main__":
    main()