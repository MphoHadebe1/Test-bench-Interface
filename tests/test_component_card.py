"""Step 3.2 check. Run from the project folder:

    python -m tests.test_component_card

Checks the text the Overview cards show, from real bench state. It opens no
window and uses no COM port.
"""

import os
import sys

# Lets this file also run directly by making the project folder importable.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bench_core import BenchCore  # noqa: E402
from models import (Component, InfoKind, LinkCode, TestOutcome,  # noqa: E402
                    TestRecord)
from ui.component_card import (last_connected_text, previous_test_text,  # noqa: E402
                               tests_text)

_failed = []


def check(name, condition):
    print(("PASS  " if condition else "FAIL  ") + name)
    if not condition:
        _failed.append(name)


def main():
    bench = BenchCore()
    state = bench.states[Component.ESC_MOTOR]
    check("never connected, no tests: the quiet defaults",
          state.link_code == LinkCode.NONE
          and last_connected_text(state.last_connected) == "Never connected"
          and tests_text(state) == "0"
          and previous_test_text(state.previous_test) == "No tests yet")

    passed = TestRecord(1, Component.ESC_MOTOR, InfoKind.THROTTLE, 40, 100.0,
                        InfoKind.RPM, 1600, 100.06, 0.06, TestOutcome.PASSED)
    check("a passed test shows value, feedback, outcome and duration",
          previous_test_text(passed)
          == "Throttle 40 \u2192 RPM 1600, Passed, 0.06 s")
    silent = TestRecord(2, Component.ESC_MOTOR, InfoKind.THROTTLE, 40, 200.0,
                        duration=2.0, outcome=TestOutcome.NO_REPLY)
    check("a test with no reply says so",
          previous_test_text(silent)
          == "Throttle 40 \u2192 No reply after 2.00 s")

    state.tests_total, state.tests_passed, state.tests_no_reply = 3, 2, 1
    check("test counts show passed and no-reply",
          tests_text(state) == "3 (2 passed, 1 no reply)")
    check("a time is shown as date and time",
          len(last_connected_text(1_700_000_000.0)) == len("2023-11-14 22:13:20.000"))

    print()
    if _failed:
        print(f"{len(_failed)} check(s) FAILED")
        sys.exit(1)
    print("All checks passed")


if __name__ == "__main__":
    main()