"""components.py - the profile of each component (STRUCTURE.md section 6.1).

Data only. To add a control or a reading later, add ONE entry below.
The screens build their controls and readings from these profiles, and
commands.py checks every send against them.

The throttle's unit and range are placeholders (a percentage, 0 to 100).
Change them in THROTTLE below when you decide the real values.
"""

from dataclasses import dataclass
from typing import Dict, Optional, Tuple

from models import Component, InfoKind


@dataclass(frozen=True)
class ControlSpec:
    """One thing the user adjusts. The PC sends it to the micro."""
    kind: InfoKind
    label: str
    unit: str
    minimum: int
    maximum: int
    step: int
    default: int
    expects: Tuple[InfoKind, ...]   # feedback kinds that answer this control


@dataclass(frozen=True)
class FeedbackSpec:
    """One reading the micro sends back."""
    kind: InfoKind
    label: str
    unit: str


@dataclass(frozen=True)
class ComponentProfile:
    component: Component
    controls: Tuple[ControlSpec, ...]
    feedback: Tuple[FeedbackSpec, ...]
    csv_name: str


# --- Controls and readings -------------------------------------------------
THROTTLE = ControlSpec(
    kind=InfoKind.THROTTLE, label="Throttle", unit="%",
    minimum=0, maximum=100, step=1, default=0,
    expects=(InfoKind.RPM,),
)
RPM = FeedbackSpec(kind=InfoKind.RPM, label="RPM", unit="rpm")

# --- The registry ----------------------------------------------------------
PROFILES: Dict[Component, ComponentProfile] = {
    Component.STROBES: ComponentProfile(Component.STROBES, (), (), "strobes.csv"),
    Component.GPS: ComponentProfile(Component.GPS, (), (), "gps.csv"),
    Component.ESC_MOTOR: ComponentProfile(Component.ESC_MOTOR, (THROTTLE,), (RPM,), "esc_motor.csv"),
    Component.LIDAR: ComponentProfile(Component.LIDAR, (), (), "lidar.csv"),
}


# --- Helpers ---------------------------------------------------------------
# Every helper takes an optional `registry`, so a test can pass its own
# profiles (for example one with an extra reading) without touching PROFILES.

def profile(component: Component, registry: Optional[Dict[Component, ComponentProfile]] = None) -> ComponentProfile:
    return (registry if registry is not None else PROFILES)[component]


def controls(component: Component, registry=None) -> Tuple[ControlSpec, ...]:
    """The controls of a component. Empty (not an error) when it has none."""
    return profile(component, registry).controls


def feedback(component: Component, registry=None) -> Tuple[FeedbackSpec, ...]:
    """The readings a component sends back. Empty when none are defined."""
    return profile(component, registry).feedback


def control_for(component: Component, kind: InfoKind, registry=None) -> Optional[ControlSpec]:
    """The control of this kind, or None."""
    for spec in controls(component, registry):
        if spec.kind == kind:
            return spec
    return None


def is_control(component: Component, kind: InfoKind, registry=None) -> bool:
    return control_for(component, kind, registry) is not None


def is_feedback(component: Component, kind: InfoKind, registry=None) -> bool:
    return any(spec.kind == kind for spec in feedback(component, registry))


def csv_name(component: Component, registry=None) -> str:
    return profile(component, registry).csv_name


def validate(component: Component, kind: InfoKind, value, registry=None) -> Tuple[bool, str]:
    """Check one send against the profile.

    Returns (True, "") when allowed, or (False, reason) when refused.
    This checks the profile only. The link-code rule is in commands.py.
    """
    name = component.value
    if not controls(component, registry):
        return False, f"{name} has no user controls defined yet"

    spec = control_for(component, kind, registry)
    if spec is None:
        if is_feedback(component, kind, registry):
            return False, f"{kind.value} is feedback only for {name}, it cannot be sent"
        return False, f"{kind.value} is not a control of {name}"

    if isinstance(value, bool) or not isinstance(value, int):
        return False, f"{spec.label} must be a whole number"
    if not spec.minimum <= value <= spec.maximum:
        return False, f"{spec.label} must be between {spec.minimum} and {spec.maximum} {spec.unit}".rstrip()
    if spec.step > 1 and (value - spec.minimum) % spec.step != 0:
        return False, f"{spec.label} must go up in steps of {spec.step} from {spec.minimum}"
    return True, ""