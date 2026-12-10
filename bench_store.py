"""
bench_store.py - Saves and loads the part of the bench state that lives between runs

Purpose:
    Lets the overview cards still show "last connected", "tests performed"
    and "summary of the previous test" after the app is restarted
    (STRUCTURE.md section 11.8). The state goes to one JSON file,
    data/bench_state.json.

What this file holds:
    - BenchStore, built with:
        path     the JSON file. Default: config.BENCH_STATE_FILE, next to the
                 program (next to the exe when packaged).
        replace  function used to swap the finished temporary file into
                 place, default os.replace (tests pass one that fails)
        opener   function used to open the temporary file, default open
                 (tests pass one that fails half way through a write)
      with:
        save(bench)       write the state of the four components.
                          Returns (True, "") or (False, reason). It never raises.
        load()            read the file. Returns {Component: SavedComponent}.
                          A missing, empty or damaged file gives an empty
                          result, never an error. problem says why, if it was
                          damaged.
        load_into(bench)  load() and hand each component to
                          bench.restore_component(). Returns what was loaded.
        problem           text when the last load() found a damaged file or
                          part of one, otherwise "".
    - SavedComponent: what is kept for one component.

What is saved, per component:
    last connected time, the finished tests (at most TEST_HISTORY_MAX, the
    newest), the summary of the previous test, and the three test counts
    (performed, passed, no reply). The counts are kept as well because the
    tests list is capped, so the counts could not be worked out from it.
    Not saved: link codes (every component starts at 00), latest values,
    message history, series and counters. Tests still waiting for feedback
    are not saved: they end as no reply when the link is lost.

Rules it follows:
    - A save writes a temporary file next to the real one, flushes it to disk
      and then renames it over the real one. A crash or an error at any point
      leaves the old file whole, and the temporary file is removed.
    - A file that is missing, empty, not valid JSON or the wrong shape is
      treated as empty. A single bad component or test inside an otherwise
      good file is skipped and the rest is kept.
    - Times are saved as the numbers the bench used (seconds since the epoch).

Threads:
    UI thread only, like bench_core. It needs no locks.

What this file does NOT do:
    It decides nothing about when to save (bench_runtime does) and keeps no
    state of its own. It does not write the component CSV files or the raw log.
"""

import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import config
from models import Component, InfoKind, TestOutcome, TestRecord

FORMAT_VERSION = 1


@dataclass
class SavedComponent:
    """What is kept between runs for one component."""
    last_connected: Optional[float] = None
    tests: List[TestRecord] = field(default_factory=list)
    previous_test: Optional[TestRecord] = None
    tests_total: int = 0
    tests_passed: int = 0
    tests_no_reply: int = 0


def default_path() -> Path:
    """The state file: next to the program, or next to the exe when packaged."""
    if getattr(sys, "frozen", False):
        base = Path(sys.executable).resolve().parent
    else:
        base = Path(__file__).resolve().parent
    return base / config.BENCH_STATE_FILE


# ----- tests <-> plain dictionaries -----

def _test_to_dict(test: TestRecord) -> dict:
    return {
        "id": test.id,
        "control_kind": test.control_kind.name,
        "value_sent": test.value_sent,
        "time_sent": test.time_sent,
        "feedback_kind": test.feedback_kind.name if test.feedback_kind else None,
        "feedback_value": test.feedback_value,
        "time_replied": test.time_replied,
        "duration": test.duration,
        "outcome": test.outcome.name,
    }


def _number(value, allow_none=False):
    """A real number (not a bool), or None where None is allowed. Else ValueError."""
    if value is None and allow_none:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"not a number: {value!r}")
    return value


def _test_from_dict(component: Component, data) -> TestRecord:
    """Rebuild a finished test. Raises ValueError/KeyError/TypeError if it is bad."""
    outcome = TestOutcome[data["outcome"]]
    if outcome == TestOutcome.PENDING:
        raise ValueError("a pending test is not kept")
    feedback = data.get("feedback_kind")
    return TestRecord(
        id=int(_number(data["id"])),
        component=component,
        control_kind=InfoKind[data["control_kind"]],
        value_sent=int(_number(data["value_sent"])),
        time_sent=float(_number(data["time_sent"])),
        feedback_kind=InfoKind[feedback] if feedback is not None else None,
        feedback_value=_number(data.get("feedback_value"), allow_none=True),
        time_replied=_number(data.get("time_replied"), allow_none=True),
        duration=_number(data.get("duration"), allow_none=True),
        outcome=outcome,
    )


def _count(value) -> int:
    number = int(_number(value))
    if number < 0:
        raise ValueError("a count cannot be negative")
    return number


class BenchStore:
    """Reads and writes data/bench_state.json."""

    def __init__(self, path=None, replace=os.replace, opener=open):
        self._path = Path(path) if path is not None else default_path()
        self._replace = replace
        self._opener = opener
        self.problem = ""

    @property
    def path(self) -> Path:
        return self._path

    # ----- saving -----

    def save(self, bench) -> Tuple[bool, str]:
        """Write the state of the four components. Never raises.

        Args:
            bench: the BenchCore whose states are saved.

        Returns:
            (True, "") when the file was replaced, or (False, reason) when it
            could not be written. On failure the old file is untouched.
        """
        components = {}
        for component, state in bench.states.items():
            tests = list(state.tests)[-config.TEST_HISTORY_MAX:]
            previous = state.previous_test
            components[component.name] = {
                "last_connected": state.last_connected,
                "tests_total": state.tests_total,
                "tests_passed": state.tests_passed,
                "tests_no_reply": state.tests_no_reply,
                "previous_test": _test_to_dict(previous) if previous else None,
                "tests": [_test_to_dict(t) for t in tests],
            }
        text = json.dumps({"version": FORMAT_VERSION, "components": components},
                          indent=1)

        temporary = self._path.with_name(self._path.name + ".tmp")
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._opener(temporary, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            self._replace(temporary, self._path)
        except (OSError, ValueError, AttributeError) as error:
            self._remove(temporary)
            return False, f"The saved state could not be written ({error})."
        return True, ""

    @staticmethod
    def _remove(path: Path) -> None:
        try:
            path.unlink()
        except OSError:
            pass

    # ----- loading -----

    def load(self) -> Dict[Component, SavedComponent]:
        """Read the file. Missing or damaged gives an empty result, no error."""
        self.problem = ""
        try:
            raw = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        except (OSError, UnicodeDecodeError) as error:
            self.problem = f"The saved state could not be read ({error}). Starting empty."
            return {}
        if not raw.strip():
            return {}

        try:
            document = json.loads(raw)
            entries = document["components"]
            if not isinstance(entries, dict):
                raise TypeError("components is not an object")
        except (ValueError, KeyError, TypeError):
            self.problem = "The saved state file is damaged. Starting empty."
            return {}

        loaded: Dict[Component, SavedComponent] = {}
        skipped = 0
        for component in Component:
            entry = entries.get(component.name)
            if entry is None:
                continue
            try:
                loaded[component], bad = self._read_component(component, entry)
                skipped += bad
            except (ValueError, KeyError, TypeError):
                skipped += 1
        if skipped:
            self.problem = (f"Part of the saved state was damaged and skipped "
                            f"({skipped} item(s)).")
        return loaded

    @staticmethod
    def _read_component(component: Component, entry) -> Tuple[SavedComponent, int]:
        """One component's entry. Returns it and how many tests were skipped."""
        saved = SavedComponent(
            last_connected=_number(entry.get("last_connected"), allow_none=True),
            tests_total=_count(entry["tests_total"]),
            tests_passed=_count(entry["tests_passed"]),
            tests_no_reply=_count(entry["tests_no_reply"]),
        )
        skipped = 0
        previous = entry.get("previous_test")
        if previous is not None:
            try:
                saved.previous_test = _test_from_dict(component, previous)
            except (ValueError, KeyError, TypeError):
                skipped += 1
        for item in entry.get("tests", []):
            try:
                saved.tests.append(_test_from_dict(component, item))
            except (ValueError, KeyError, TypeError):
                skipped += 1
        saved.tests = saved.tests[-config.TEST_HISTORY_MAX:]
        return saved, skipped

    def load_into(self, bench) -> Dict[Component, SavedComponent]:
        """Load the file and hand each component's part to the bench."""
        loaded = self.load()
        for component, saved in loaded.items():
            bench.restore_component(
                component, saved.last_connected, saved.tests, saved.previous_test,
                saved.tests_total, saved.tests_passed, saved.tests_no_reply)
        return loaded