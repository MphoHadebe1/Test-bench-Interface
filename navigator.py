"""
navigator.py - Which screen is showing, and why

Purpose:
    Decides which screen the app shows: the Overview (the grid of four
    component cards) or one component's event screen. It follows
    STRUCTURE.md section 11.6, so the screen jumps to a component when that
    is helpful and never jumps while the user is busy on another screen.

What this file holds:
    - Screen: OVERVIEW or COMPONENT.
    - Navigator, with:
        screen          which screen is showing
        selected        the component whose screen is showing, or None on
                        the Overview
        badges          the components that connected while the user was
                        elsewhere (a copy, as a set)
        is_badged(component)
        open_component(component)
                        the user opened a component (clicked its card).
                        The badge of that component clears.
        back()          the user pressed Back: the Overview, nothing selected.
                        Badges stay until their component is opened.
        connection(newly_connected)
                        a connection message was applied. newly_connected is
                        the components whose link code went from 00 to
                        something else because of it (bench_core puts this
                        list on the message_added event of a connection
                        message). This applies the rules below.
        subscribe(listener) / unsubscribe(listener)
                        listener(event) is called for the events below. The
                        events are bench_core.Event objects, so the window
                        can treat them like the bench's own events.

Rules (a connection message), checked in this order:
    - Nothing newly connected (a repeat, or a code that only changed from
      01 to 11): nothing happens.
    - Exactly ONE newly connected and the Overview is showing: focus that
      component (open its screen).
    - Anything else: the screen does not change. Each newly connected
      component gets a badge, except the one whose screen is already open.
      That covers several at once, and any connection while a component
      screen is showing, so the screen never jumps under the user.
    - The user's own choice (open_component, back) always applies at once,
      and opening a component clears its badge, however the screen got there.

Events:
    focus_component   the navigator opened a component by itself
                      (component = the one opened)
    screen_changed    the screen changed, for any reason
                      (component = the selected one, or None for the Overview;
                      data["reason"] is "automatic" or "manual")
    badges_changed    the set of badges changed (data["badges"] is a copy)
    A listener that raises an error is logged and does not stop the others.

Threads:
    UI thread only, like bench_core, which tells it about connections. It
    needs no locks.

What this file does NOT do:
    It draws nothing and does not read the bench: it is told which
    components connected. It does not remember anything between runs.
"""

import logging
import time
from enum import Enum
from typing import Callable, Dict, Iterable, List, Optional, Set

from bench_core import Event
from models import Component

log = logging.getLogger(__name__)

FOCUS_COMPONENT = "focus_component"     # the navigator opened a component itself
SCREEN_CHANGED = "screen_changed"       # the screen changed, for any reason
BADGES_CHANGED = "badges_changed"       # the set of badges changed


class Screen(Enum):
    """What is showing."""
    OVERVIEW = "Overview"
    COMPONENT = "Component"


class Navigator:
    """The active screen, the selected component and the badges."""

    def __init__(self, clock: Callable[[], float] = time.time):
        """Start on the Overview with nothing selected and no badges.

        Args:
            clock: function returning seconds, used for event times.
        """
        self._clock = clock
        self._screen = Screen.OVERVIEW
        self._selected: Optional[Component] = None
        self._badges: Set[Component] = set()
        self._listeners: List[Callable[[Event], None]] = []

    # ----- reading the state -----

    @property
    def screen(self) -> Screen:
        """OVERVIEW or COMPONENT."""
        return self._screen

    @property
    def selected(self) -> Optional[Component]:
        """The component whose screen is showing, or None on the Overview."""
        return self._selected

    @property
    def badges(self) -> Set[Component]:
        """The components with a badge. A copy: changing it changes nothing."""
        return set(self._badges)

    def is_badged(self, component: Component) -> bool:
        """True if this component has a badge."""
        return component in self._badges

    # ----- listeners -----

    def subscribe(self, listener: Callable[[Event], None]) -> None:
        """Call listener(event) for every navigator event, in order."""
        if listener not in self._listeners:
            self._listeners.append(listener)

    def unsubscribe(self, listener: Callable[[Event], None]) -> None:
        if listener in self._listeners:
            self._listeners.remove(listener)

    def _emit(self, kind: str, component: Optional[Component] = None,
              text: str = "", **data) -> None:
        event = Event(kind, self._clock(), component, None, text, data)
        for listener in list(self._listeners):
            try:
                listener(event)
            except Exception:
                log.exception("a navigator listener failed")

    # ----- the user's choices -----

    def open_component(self, component: Component) -> None:
        """The user opened a component. Its badge clears.

        Raises:
            TypeError: component is not a Component.
        """
        if not isinstance(component, Component):
            raise TypeError(f"open_component needs a Component, not {component!r}")
        self._show(component, "manual")

    def back(self) -> None:
        """The user pressed Back: the Overview. Badges stay."""
        if self._screen == Screen.OVERVIEW:
            return
        self._screen = Screen.OVERVIEW
        self._selected = None
        self._emit(SCREEN_CHANGED, None, "Overview", reason="manual")

    # ----- a connection message -----

    def connection(self, newly_connected: Iterable[Component]) -> None:
        """A connection message was applied.

        Args:
            newly_connected: the components whose link code went from 00 to
                something else because of it. Order and repeats do not matter.
        """
        newly = set(newly_connected)
        ordered = [c for c in Component if c in newly]      # a fixed order
        if not ordered:
            return

        if len(ordered) == 1 and self._screen == Screen.OVERVIEW:
            component = ordered[0]
            self._emit(FOCUS_COMPONENT, component, f"{component.value} connected")
            self._show(component, "automatic")
            return

        # The screen stays. Mark what connected, except the open component.
        new_badges = {c for c in ordered if c != self._selected} - self._badges
        if new_badges:
            self._badges |= new_badges
            self._emit_badges()

    # ----- helpers -----

    def _show(self, component: Component, reason: str) -> None:
        """Show a component's screen and clear its badge."""
        changed = (self._screen != Screen.COMPONENT or self._selected != component)
        self._screen = Screen.COMPONENT
        self._selected = component
        if changed:
            self._emit(SCREEN_CHANGED, component, component.value, reason=reason)
        if component in self._badges:
            self._badges.discard(component)
            self._emit_badges()

    def _emit_badges(self) -> None:
        self._emit(BADGES_CHANGED, None, "", badges=set(self._badges))