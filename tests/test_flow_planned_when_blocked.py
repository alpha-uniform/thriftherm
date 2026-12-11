"""*Boiler flow setpoint (planned)* while the heating is blocked: the flow the next heating run begins with (mail 30.11.2026).

Before, the sensor was unknown as long as no room called: nothing is sent then.
"""

from dataclasses import replace

from custom_components.thriftherm.engines.boiler_control import decide
from custom_components.thriftherm.engines.boiler_memory import BoilerMemory

from .test_boiler_control import PARAMS, inp, rr


def test_blocked_shows_the_curve_as_next_flow():
    cmd, _ = decide(inp([rr(demand=0.0)], advice="none", outdoor=5.0), BoilerMemory())
    assert cmd.plan == "block" and cmd.flow_setpoint is None  # nothing is sent
    assert cmd.next_flow == 40.0  # the curve at 5 °C outdoor


def test_next_flow_includes_what_was_learned():
    mem = replace(BoilerMemory(), offset_k=2.3)
    cmd, _ = decide(inp([rr(demand=0.0)], advice="none", outdoor=5.0), mem)
    assert cmd.next_flow == 42.5  # rounded to half degrees, as it is sent


def test_next_flow_within_the_limits():
    cold = replace(PARAMS, boiler_flow_max=50.0)
    cmd, _ = decide(inp([rr(demand=0.0)], advice="none", outdoor=-15.0, params=cold), BoilerMemory())
    assert cmd.next_flow == 50.0


def test_heating_needs_no_next_flow():
    cmd, _ = decide(inp([rr(demand=0.5)], outdoor=5.0), BoilerMemory())
    assert cmd.flow_setpoint == 44.0 and cmd.next_flow is None


def test_hands_off_plans_nothing():
    cmd, _ = decide(inp([rr()], available=False), BoilerMemory())
    assert cmd.next_flow is None
