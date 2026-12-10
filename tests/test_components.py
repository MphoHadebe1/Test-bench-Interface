"""Step 2.2 check. Run from the protocol_monitor folder:

    python -m tests.test_components

If the import path fails, run it directly:  python tests/test_components.py
"""
import os
import sys

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT)

from models import Component, InfoKind
import components

_failed = 0


def check(name, condition):
    global _failed
    if condition:
        print(f"PASS  {name}")
    else:
        print(f"FAIL  {name}")
        _failed += 1


def main():
    print("test_components.py (step 2.2)")
    print("  components.py loaded from:", components.__file__)
    print("  models.py loaded from:    ", sys.modules["models"].__file__)
    print()
    esc = Component.ESC_MOTOR
    spec = components.THROTTLE

    # --- ESC/Motor ------------------------------------------------------------
    ctl = components.controls(esc)
    check("ESC/Motor has exactly one control", len(ctl) == 1)
    check("that control is Throttle", ctl[0].kind == InfoKind.THROTTLE and ctl[0].label == "Throttle")
    check("Throttle expects RPM", ctl[0].expects == (InfoKind.RPM,))
    fb = components.feedback(esc)
    check("ESC/Motor feedback is RPM only", len(fb) == 1 and fb[0].kind == InfoKind.RPM)
    check("is_control: throttle yes, RPM no",
          components.is_control(esc, InfoKind.THROTTLE) and not components.is_control(esc, InfoKind.RPM))

    # --- The other three ------------------------------------------------------
    for comp in (Component.STROBES, Component.GPS, Component.LIDAR):
        check(f"{comp.value}: controls is an empty list, not an error", components.controls(comp) == ())
        check(f"{comp.value}: feedback is empty", components.feedback(comp) == ())

    # --- validate: throttle ---------------------------------------------------
    for v in (spec.minimum, 40, spec.maximum):
        ok, reason = components.validate(esc, InfoKind.THROTTLE, v)
        check(f"validate throttle {v}: ok", ok and reason == "")

    for v in (spec.minimum - 1, spec.maximum + 1, 1000):
        ok, reason = components.validate(esc, InfoKind.THROTTLE, v)
        check(f"validate throttle {v}: refused, reason names the range",
              (not ok) and str(spec.minimum) in reason and str(spec.maximum) in reason)

    ok, reason = components.validate(esc, InfoKind.THROTTLE, 12.5)
    check("validate throttle 12.5: refused (whole numbers only)", not ok and reason != "")
    ok, reason = components.validate(esc, InfoKind.THROTTLE, True)
    check("validate throttle True: refused", not ok)
    ok, reason = components.validate(esc, InfoKind.THROTTLE, "40")
    check("validate throttle '40': refused", not ok)

    # --- validate: RPM and the other components ---------------------------------
    ok, reason = components.validate(esc, InfoKind.RPM, 1700)
    check("validate ESC/Motor RPM: refused, feedback only", (not ok) and "feedback only" in reason)
    for comp in (Component.GPS, Component.STROBES, Component.LIDAR):
        for kind in InfoKind:
            ok, reason = components.validate(comp, kind, 1)
            check(f"validate {kind.value} for {comp.value}: refused, no user controls",
                  (not ok) and "no user controls defined yet" in reason)

    # --- CSV names ------------------------------------------------------------
    names = {
        Component.STROBES: "strobes.csv", Component.GPS: "gps.csv",
        Component.ESC_MOTOR: "esc_motor.csv", Component.LIDAR: "lidar.csv",
    }
    for comp, expected in names.items():
        check(f"CSV file name for {comp.value} is {expected}", components.csv_name(comp) == expected)

    # --- Every component has a profile ----------------------------------------
    check("every component has a profile", all(c in components.PROFILES for c in Component))

    # --- A test registry can be passed in (used by step 2.10) -----------------
    extra = components.FeedbackSpec(kind=InfoKind.THROTTLE, label="Extra", unit="")
    test_registry = dict(components.PROFILES)
    test_registry[esc] = components.ComponentProfile(esc, (spec,), (components.RPM, extra), "esc_motor.csv")
    check("a test registry with an extra reading works", len(components.feedback(esc, test_registry)) == 2)
    check("the real registry is unchanged by that", len(components.feedback(esc)) == 1)

    print()
    if _failed:
        print(f"{_failed} check(s) FAILED")
        sys.exit(1)
    print("All checks passed")


if __name__ == "__main__":
    main()