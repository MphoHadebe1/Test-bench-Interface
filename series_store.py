"""
series_store.py - Bounded time series per component, with statistics

Purpose:
    Keeps the values the bench has seen over time, so the analysis panel can
    plot a command against its response (STRUCTURE.md section 11.7). For the
    ESC/Motor the Throttle that was SENT and the RPM that was RECEIVED are
    two separate series, so they can be drawn together.

What this file holds:
    - Source: RECEIVED (the micro sent it) or SENT (the PC sent it).
    - SeriesKey: a (kind, source) pair that names one series, with a label
      such as "Throttle (sent)" or "RPM (received)".
    - SeriesStats: count, latest, minimum, maximum, average and rate of one
      series.
    - SeriesStore, with:
        add(component, kind, source, time, value)
            Keep one point. When a series already holds max_points points
            the oldest is dropped, so the newest are always kept.
        available_series(component)
            The SeriesKeys that have at least one point, in a fixed order
            (information kind, then received before sent).
        series(component, kind, source)
            The points as a list of (time, value), oldest first, at most
            max_points of them. It is a copy: changing it changes nothing.
        stats(component, kind, source)
            The SeriesStats of the points held.

Rules it follows:
    - A series that has no points is not an error: series() is an empty
      list, available_series() leaves it out, and stats() has count 0 and
      None for everything else.
    - Statistics cover the points HELD (at most max_points), not everything
      ever seen, so they always match what is plotted.
    - rate is points per second over the time the held points span:
      (count - 1) / (last time - first time). It is None when there are
      fewer than two points or they all share one time.
    - max_points defaults to config.SERIES_MAX_POINTS, read when the store is
      created.

Threads:
    UI thread only, like bench_core, which feeds it. It needs no locks.

What this file does NOT do:
    It decides nothing about which messages count: bench_core adds a point
    for a data message that was applied (received) or sent, and for nothing
    else. It draws nothing and writes nothing to disk.
"""

from collections import deque
from dataclasses import dataclass
from enum import Enum
from typing import Deque, Dict, List, NamedTuple, Optional, Tuple

import config
from models import Component, InfoKind


class Source(Enum):
    """Where a value came from."""
    RECEIVED = "Received"
    SENT = "Sent"


class SeriesKey(NamedTuple):
    """Names one series of a component: an information kind from one source."""
    kind: InfoKind
    source: Source

    @property
    def label(self) -> str:
        """For a menu or a legend, e.g. 'Throttle (sent)'."""
        return f"{self.kind.value} ({self.source.value.lower()})"


@dataclass
class SeriesStats:
    """Statistics of the points held in one series."""
    count: int = 0
    latest: Optional[float] = None
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    average: Optional[float] = None
    rate: Optional[float] = None        # points per second; None if not defined


_KIND_ORDER = {kind: i for i, kind in enumerate(InfoKind)}
_SOURCE_ORDER = {source: i for i, source in enumerate(Source)}


class SeriesStore:
    """All the series of the four components."""

    def __init__(self, max_points: Optional[int] = None):
        """Create an empty store.

        Args:
            max_points: most points kept per series. Default is
                config.SERIES_MAX_POINTS, read now.
        """
        self.max_points = config.SERIES_MAX_POINTS if max_points is None else max_points
        self._series: Dict[Tuple[Component, InfoKind, Source], Deque[Tuple[float, float]]] = {}

    def add(self, component: Component, kind: InfoKind, source: Source,
            time: float, value: float) -> None:
        """Keep one point. The oldest point goes if the series is full."""
        key = (component, kind, source)
        points = self._series.get(key)
        if points is None:
            points = self._series[key] = deque(maxlen=self.max_points)
        points.append((time, value))

    def available_series(self, component: Component) -> List[SeriesKey]:
        """The series of this component that have data."""
        keys = [SeriesKey(kind, source)
                for (comp, kind, source), points in self._series.items()
                if comp == component and points]
        return sorted(keys, key=lambda k: (_KIND_ORDER[k.kind], _SOURCE_ORDER[k.source]))

    def series(self, component: Component, kind: InfoKind,
               source: Source) -> List[Tuple[float, float]]:
        """The points of one series as (time, value), oldest first. A copy."""
        return list(self._series.get((component, kind, source), ()))

    def stats(self, component: Component, kind: InfoKind, source: Source) -> SeriesStats:
        """Count, latest, minimum, maximum, average and rate of one series."""
        points = self._series.get((component, kind, source))
        if not points:
            return SeriesStats()
        values = [value for _, value in points]
        span = points[-1][0] - points[0][0]
        rate = (len(points) - 1) / span if len(points) >= 2 and span > 0 else None
        return SeriesStats(
            count=len(points),
            latest=values[-1],
            minimum=min(values),
            maximum=max(values),
            average=sum(values) / len(values),
            rate=rate,
        )