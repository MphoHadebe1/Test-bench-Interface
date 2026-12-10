"""Step 2.13 check. Run from the project folder:

    python -m tests.test_bench_store

Checks bench_store.py on its own, then the hooks in bench_core and
bench_runtime. It opens no window and uses no COM port. Files go in a
temporary folder.
"""

import json
import os
import sys
import tempfile
from pathlib import Path

# Lets this file also run directly (python tests/test_bench_store.py)
# by making the project folder importable.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
import protocol  # noqa: E402
from bench_core import BenchCore  # noqa: E402
from bench_runtime import BenchRuntime  # noqa: E402
from bench_store import BenchStore  # noqa: E402
from models import (Component, ConnectionState, Direction, InfoKind, LinkCode,  # noqa: E402
                    Message, MessageKind, TestOutcome)

ESC = Component.ESC_MOTOR
OTHERS = [Component.STROBES, Component.GPS, Component.LIDAR]
THROTTLE = InfoKind.THROTTLE
RPM = InfoKind.RPM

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


def data(component, info, value, direction=Direction.TO_PC):
    message = Message(kind=MessageKind.DATA, component=component, info=info, value=value)
    return protocol.decode(protocol.encode(message), direction=direction)


def conn(esc=0):
    package = esc << 2
    return protocol.decode(bytes([0x80, package, 0x80 ^ package]), direction=Direction.TO_PC)


def run_test(clock, core, value, reply=None):
    """Send a throttle value, then answer with RPM (or let it time out)."""
    core.record_sent(data(ESC, THROTTLE, value, Direction.TO_CONVERTER))
    clock.now += 0.25
    if reply is None:
        clock.now += config.REPLY_TIMEOUT_S
        core.tick()
    else:
        core.receive(data(ESC, RPM, reply))


def busy_bench(clock):
    """A bench with the ESC/Motor connected and a mix of finished tests."""
    core = BenchCore(clock=clock)
    core.set_link(True)
    core.receive(conn(0b11))
    clock.now += 1
    run_test(clock, core, 40, 1600)
    clock.now += 1
    run_test(clock, core, 50)                 # no reply
    clock.now += 1
    run_test(clock, core, 60, 2400)
    return core


def summary(state):
    """What the store must bring back, as plain comparable values."""
    return (state.last_connected, list(state.tests), state.previous_test,
            state.tests_total, state.tests_passed, state.tests_no_reply)


def main():
    print("test_bench_store.py (step 2.13)\n")
    tmp = Path(tempfile.mkdtemp(prefix="bench_store_"))

    # --- Save, then load: everything comes back unchanged -------------------------------------
    clock = FakeClock()
    core = busy_bench(clock)
    path = tmp / "state.json"
    store = BenchStore(path)
    ok, reason = store.save(core)
    check("save: reports success", ok and reason == "")
    check("save: the file exists and is valid JSON", json.loads(path.read_text("utf-8"))["version"] == 1)
    check("save: no temporary file is left behind", not (tmp / "state.json.tmp").exists())

    fresh = BenchCore(clock=FakeClock())
    loaded = BenchStore(path).load_into(fresh)
    check("load: the ESC/Motor is restored", ESC in loaded)
    check("load: last connected comes back unchanged",
          fresh.state(ESC).last_connected == core.state(ESC).last_connected
          and fresh.state(ESC).last_connected is not None)
    check("load: the tests list comes back unchanged, in order",
          list(fresh.state(ESC).tests) == list(core.state(ESC).tests)
          and [t.value_sent for t in fresh.state(ESC).tests] == [40, 50, 60])
    check("load: the previous-test summary comes back unchanged",
          fresh.state(ESC).previous_test == core.state(ESC).previous_test
          and fresh.state(ESC).previous_test.feedback_value == 2400)
    check("load: the outcomes come back (passed, no reply, passed)",
          [t.outcome for t in fresh.state(ESC).tests]
          == [TestOutcome.PASSED, TestOutcome.NO_REPLY, TestOutcome.PASSED])
    check("load: the counts come back (3 performed, 2 passed, 1 no reply)",
          (fresh.state(ESC).tests_total, fresh.state(ESC).tests_passed,
           fresh.state(ESC).tests_no_reply) == (3, 2, 1))
    check("load: the whole state matches", summary(fresh.state(ESC)) == summary(core.state(ESC)))
    check("load: the other three components stay empty",
          all(fresh.state(c).last_connected is None and fresh.state(c).tests_total == 0
              and fresh.state(c).previous_test is None for c in OTHERS))
    check("load: a restored component is not connected (link 00)",
          fresh.link_code(ESC) == LinkCode.NONE and not fresh.link_connected)
    check("load: nothing is pending and no latest value is invented",
          fresh.pending_tests() == [] and fresh.state(ESC).latest == {})

    # --- A restored bench carries on ------------------------------------------------------------
    clock2 = FakeClock(5000.0)
    fresh2 = BenchCore(clock=clock2)
    BenchStore(path).load_into(fresh2)
    fresh2.set_link(True)
    fresh2.receive(conn(0b11))
    run_test(clock2, fresh2, 70, 2800)
    check("carry on: a new test gets an id after the restored ones",
          fresh2.state(ESC).previous_test.id == 4)
    check("carry on: counts add to the restored ones", fresh2.state(ESC).tests_total == 4
          and fresh2.state(ESC).tests_passed == 3)

    # --- Series and latest values are not saved --------------------------------------------------
    check("not saved: the series start empty", fresh.series.available_series(ESC) == [])

    # --- More than TEST_HISTORY_MAX tests: only the newest are kept ---------------------------
    clock = FakeClock()
    core = BenchCore(clock=clock)
    core.set_link(True)
    core.receive(conn(0b11))
    many = config.TEST_HISTORY_MAX + 15
    for n in range(many):
        run_test(clock, core, n % 101, 1000 + n)
    check("limit: the bench itself keeps at most TEST_HISTORY_MAX tests",
          len(core.state(ESC).tests) == config.TEST_HISTORY_MAX)
    big = tmp / "big.json"
    BenchStore(big).save(core)
    saved = json.loads(big.read_text("utf-8"))["components"]["ESC_MOTOR"]
    check("limit: the file holds at most TEST_HISTORY_MAX tests",
          len(saved["tests"]) == config.TEST_HISTORY_MAX)
    again = BenchCore(clock=FakeClock())
    BenchStore(big).load_into(again)
    ids = [t.id for t in again.state(ESC).tests]
    check("limit: the newest are the ones kept", ids[-1] == many and ids[0] == many - config.TEST_HISTORY_MAX + 1)
    check("limit: the counts still say how many were ever performed",
          again.state(ESC).tests_total == many)

    # A file with too many tests (edited by hand) is cut to the newest on load
    doc = json.loads(big.read_text("utf-8"))
    extra = dict(doc["components"]["ESC_MOTOR"]["tests"][0])
    doc["components"]["ESC_MOTOR"]["tests"] = [dict(extra, id=-n) for n in range(1, 400)] \
        + doc["components"]["ESC_MOTOR"]["tests"]
    (tmp / "long.json").write_text(json.dumps(doc), "utf-8")
    cut = BenchStore(tmp / "long.json").load()[ESC]
    check("limit: a too-long file is cut to the newest on load",
          len(cut.tests) == config.TEST_HISTORY_MAX and cut.tests[-1].id == many)

    # --- A missing file ---------------------------------------------------------------------------
    missing = BenchStore(tmp / "nothing_here.json")
    check("missing file: load gives an empty result, no error", missing.load() == {} and missing.problem == "")
    empty_bench = BenchCore(clock=FakeClock())
    missing.load_into(empty_bench)
    check("missing file: the bench starts empty",
          all(empty_bench.state(c).last_connected is None and empty_bench.state(c).tests_total == 0
              for c in Component))
    check("missing file: loading creates nothing", not (tmp / "nothing_here.json").exists())

    # --- An empty file ---------------------------------------------------------------------------
    (tmp / "empty.json").write_text("", "utf-8")
    check("empty file: starts empty, no error",
          BenchStore(tmp / "empty.json").load() == {} and BenchStore(tmp / "empty.json").problem == "")

    # --- A damaged file ---------------------------------------------------------------------------
    for label, text in [
        ("not JSON", "{this is not json"),
        ("cut off half way", path.read_text("utf-8")[:60]),
        ("a list instead of an object", "[1, 2, 3]"),
        ("no components", '{"version": 1}'),
        ("components is not an object", '{"version": 1, "components": 5}'),
        ("random bytes", None),
    ]:
        bad = tmp / "bad.json"
        if text is None:
            bad.write_bytes(bytes(range(256)))
        else:
            bad.write_text(text, "utf-8")
        damaged = BenchStore(bad)
        try:
            result = damaged.load()
            raised = False
        except Exception:
            result, raised = None, True
        check(f"damaged file ({label}): starts empty, no error", not raised and result == {})
        check(f"damaged file ({label}): the reason is given", damaged.problem != "")

    # One bad test inside a good file: only that test is skipped
    doc = json.loads(path.read_text("utf-8"))
    doc["components"]["ESC_MOTOR"]["tests"][1]["outcome"] = "EXPLODED"
    doc["components"]["GPS"] = {"tests_total": "many"}          # a whole bad component
    (tmp / "part.json").write_text(json.dumps(doc), "utf-8")
    partial = BenchStore(tmp / "part.json")
    got = partial.load()
    check("partly damaged: the good tests are kept",
          [t.value_sent for t in got[ESC].tests] == [40, 60])
    check("partly damaged: the bad component is skipped", Component.GPS not in got)
    check("partly damaged: the rest of the file is still used",
          got[ESC].last_connected == core_last if (core_last := json.loads(path.read_text('utf-8'))
          ["components"]["ESC_MOTOR"]["last_connected"]) else False)
    check("partly damaged: the problem is reported", partial.problem != "")

    # A pending test or a negative count is never accepted
    doc = json.loads(path.read_text("utf-8"))
    doc["components"]["ESC_MOTOR"]["tests"][0]["outcome"] = "PENDING"
    doc["components"]["ESC_MOTOR"]["tests_passed"] = -1
    (tmp / "odd.json").write_text(json.dumps(doc), "utf-8")
    check("odd values: a negative count skips that component",
          ESC not in BenchStore(tmp / "odd.json").load())

    # --- A crash during saving: the old file is still whole --------------------------------------
    clock = FakeClock()
    core = busy_bench(clock)
    safe = tmp / "safe.json"
    BenchStore(safe).save(core)
    before = safe.read_text("utf-8")
    run_test(clock, core, 80, 3200)            # the state moves on

    def failing_replace(source, target):
        raise OSError("the power went out")

    s1 = BenchStore(safe, replace=failing_replace)
    ok, reason = s1.save(core)
    check("crash at the rename: the save reports failure with a reason", not ok and "power" in reason)
    check("crash at the rename: the old file is untouched", safe.read_text("utf-8") == before)
    check("crash at the rename: the temporary file is removed", not (tmp / "safe.json.tmp").exists())

    class HalfWriter:
        """A file that takes half the text, then fails, like a full disk."""

        def __init__(self, real):
            self._real = real

        def __enter__(self):
            self._real.__enter__()
            return self

        def __exit__(self, *exc):
            return self._real.__exit__(*exc)

        def write(self, text):
            self._real.write(text[: len(text) // 2])
            self._real.flush()
            raise OSError("disk full")

        def __getattr__(self, name):
            return getattr(self._real, name)

    s2 = BenchStore(safe, opener=lambda *a, **k: HalfWriter(open(*a, **k)))
    ok, reason = s2.save(core)
    check("crash while writing: the save reports failure", not ok and "disk full" in reason)
    check("crash while writing: the old file is untouched and loads fully",
          safe.read_text("utf-8") == before and BenchStore(safe).load()[ESC].tests_total == 3)
    check("crash while writing: the half-written temporary file is removed",
          not (tmp / "safe.json.tmp").exists())

    ok, _ = BenchStore(safe).save(core)
    check("a later save works and replaces the file",
          ok and BenchStore(safe).load()[ESC].tests_total == 4)

    # A folder that cannot be made is a failed save, not a crash
    blocker = tmp / "blocker"
    blocker.write_text("a file where a folder should be", "utf-8")
    ok, reason = BenchStore(blocker / "inside" / "state.json").save(core)
    check("an impossible path is a failed save, not an exception", not ok and reason != "")

    # A missing folder is made
    ok, _ = BenchStore(tmp / "new_folder" / "state.json").save(core)
    check("a missing folder is created on save", ok and (tmp / "new_folder" / "state.json").exists())

    # --- bench_runtime: saved when a test ends and when a component connects -------------------
    folder = tmp / "runtime"
    clock = FakeClock(2000.0)
    runtime = BenchRuntime(clock=clock, data_folder=folder)
    state_file = folder / "bench_state.json"
    check("runtime: the state file sits next to the CSV files", runtime.store.path == state_file)
    check("runtime: nothing is saved before anything happens",
          not state_file.exists() and runtime.restored == {})
    sent = []
    runtime.set_sender(lambda b: (sent.append(b), (True, ""))[1])

    runtime.monitor.set_connection(ConnectionState.CONNECTED)
    runtime.process()
    check("runtime: a link alone saves nothing", not state_file.exists())

    runtime.feed_bytes(bytes([0x80, 0b00001100, 0x80 ^ 0b00001100]))
    runtime.process()
    check("runtime: a component connecting saves the state", state_file.exists())
    first = BenchStore(state_file).load()
    check("runtime: ... with its last connected time",
          first[ESC].last_connected == 2000.0 and first[ESC].tests_total == 0)

    ok, _ = runtime.send(ESC, THROTTLE, 40)
    runtime.process()
    stamp = state_file.read_text("utf-8")
    check("runtime: sending a value (test still pending) saves nothing new",
          BenchStore(state_file).load()[ESC].tests_total == 0)
    clock.now += 0.3
    runtime.feed_bytes(protocol.encode(Message(kind=MessageKind.DATA, component=ESC,
                                               info=RPM, value=1600)))
    runtime.process()
    after = BenchStore(state_file).load()[ESC]
    check("runtime: a test finishing saves the state",
          after.tests_total == 1 and after.previous_test.feedback_value == 1600)

    runtime.send(ESC, THROTTLE, 55)
    clock.now += config.REPLY_TIMEOUT_S + 0.1
    runtime.process()
    check("runtime: a test ending as no reply saves the state too",
          BenchStore(state_file).load()[ESC].tests_no_reply == 1)
    runtime.close()

    # --- Restart: the second run reports the first run's state --------------------------------
    clock2 = FakeClock(9000.0)
    second = BenchRuntime(clock=clock2, data_folder=folder)
    st = second.bench.state(ESC)
    check("restart: last connected is back", st.last_connected == 2000.0)
    check("restart: tests performed are back", (st.tests_total, st.tests_passed, st.tests_no_reply) == (2, 1, 1))
    check("restart: the previous-test summary is back",
          st.previous_test.value_sent == 55 and st.previous_test.outcome == TestOutcome.NO_REPLY)
    check("restart: the link is still 00 until the micro says otherwise",
          second.bench.link_code(ESC) == LinkCode.NONE)
    second.close()
    check("restart: closing without news does not change the saved file",
          BenchStore(state_file).load()[ESC].tests_total == 2)

    # A damaged state file never stops the runtime, and says so once
    (folder / "bench_state.json").write_text("{ broken", "utf-8")
    lines = []
    damaged_run = BenchRuntime(clock=FakeClock(), data_folder=folder)
    damaged_run.add_status_listener(lines.append)
    check("runtime: a damaged state file starts empty",
          damaged_run.bench.state(ESC).tests_total == 0 and damaged_run.bench.state(ESC).last_connected is None)
    check("runtime: ... and the user is told, once", len(lines) == 1 and "damaged" in lines[0])
    damaged_run.close()

    # A save that fails raises ONE status line, then the app carries on
    class BlockedStore(BenchStore):
        def save(self, bench):
            return False, "The saved state could not be written (locked)."

    blocked = BenchRuntime(clock=FakeClock(3000.0), data_folder=tmp / "blocked_run")
    blocked.store = BlockedStore(tmp / "blocked_run" / "bench_state.json")
    notes = []
    blocked.add_status_listener(notes.append)
    blocked.monitor.set_connection(ConnectionState.CONNECTED)
    blocked.process()
    blocked.feed_bytes(bytes([0x80, 0b00001100, 0x80 ^ 0b00001100]))
    blocked.process()
    blocked.feed_bytes(bytes([0x80, 0b00001100, 0x80 ^ 0b00001100]))
    blocked.process()
    check("a failing save raises one status line, not one per attempt",
          len(notes) == 1 and "locked" in notes[0])
    check("a failing save does not stop the app",
          blocked.bench.link_code(ESC) == LinkCode.BOTH)
    blocked.close()

    print()
    if _failed:
        print(f"{len(_failed)} check(s) FAILED:")
        for name in _failed:
            print("  -", name)
        sys.exit(1)
    print("All checks passed.")


if __name__ == "__main__":
    main()