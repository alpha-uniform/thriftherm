"""The boiler control and the rooms' calls in a closed loop with a simple model of two rooms (audit 2026-12).

One node per room: it loses heat to outside in proportion to the difference, and its radiator gives off heat in
proportion to the flow above the room while the boiler heats and the room's valve is open. That is no building: no
pipes, no burner, no sun. It answers one question only - does the control, left alone with rooms that follow it, hold them without
chattering and within its limits - and nothing it shows is a measurement of a real heating.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from custom_components.thriftherm.engines import heat_call
from custom_components.thriftherm.engines.boiler_control import MIN_STATE_S, decide
from custom_components.thriftherm.engines.boiler_memory import BoilerInputs, BoilerMemory

from .conftest import PARAMS, room_result

START = 2_000_000.0
STEP_S = 60.0
LOSS_W_K = 100.0  # to outside, per kelvin of difference
RADIATOR_W_K = 120.0  # from the flow, per kelvin above the room: enough for -10 °C at the curve's 55 °C
CAPACITY_J_K = 3.0e6  # a time constant of about eight hours
VALVE_SHUT_K = 0.3
TARGETS = {"bad": 21.0, "wohnen": 20.0}


def _run(hours: float, outdoor, start_c: float = 17.0):
    """The loop minute by minute; what it returns: the rooms' temperatures, every plan and every flow sent."""
    temps = dict.fromkeys(TARGETS, start_c)
    calls = {key: heat_call.CallMemory() for key in TARGETS}
    mem, plans, flows, history = BoilerMemory(), [], [], []
    for minute in range(int(hours * 60)):
        now = START + minute * STEP_S
        out_c = outdoor(minute / 60.0) if callable(outdoor) else outdoor
        rooms = []
        for key, target in TARGETS.items():
            seen = round(temps[key], 1)  # sensors report tenths
            demand = min(max((target - seen) / 2.0, 0.0), 1.0)
            room = room_result(key, target, seen, demand=demand)
            state, calls[key] = heat_call.update(room, calls[key], now, call_on_k=PARAMS.call_on_k, call_off_k=PARAMS.call_off_k)
            rooms.append(replace(room, boiler_call=state))
        # the advisor's part, as far as it goes without a heat pump: the boiler while a room calls for it
        advice = "boiler" if any(r.boiler_call == heat_call.CALL_CALLING for r in rooms) else "none"
        cmd, mem = decide(
            BoilerInputs(now, "active", "auto", "ok", True, tuple(rooms), (), advice, out_c, PARAMS, learning_allowed=False),
            mem,
        )
        plans.append(cmd.plan)
        flows.append(cmd.flow_setpoint if cmd.plan == "heat" else None)
        for key, target in TARGETS.items():
            # the room's valve: open below its target, shut VALVE_SHUT_K above it
            open_ = temps[key] < target + VALVE_SHUT_K
            gain = RADIATOR_W_K * max(cmd.flow_setpoint - temps[key], 0.0) if cmd.plan == "heat" and open_ else 0.0
            temps[key] += (gain - LOSS_W_K * (temps[key] - out_c)) * STEP_S / CAPACITY_J_K
        history.append(dict(temps))
    return history, plans, flows


def _switches(plans) -> int:
    return sum(1 for before, after in zip(plans, plans[1:], strict=False) if before != after)


@pytest.mark.parametrize("outdoor_c", [-10.0, 0.0, 8.0])
def test_two_rooms_are_brought_to_their_targets_and_held_without_chattering(outdoor_c):
    history, plans, flows = _run(36, outdoor_c)
    for temps in history[18 * 60:]:  # the second half: held
        for key, target in TARGETS.items():
            assert target - 1.0 <= temps[key] <= target + 1.5, (key, temps[key])
    assert all(PARAMS.boiler_flow_min <= f <= PARAMS.boiler_flow_max for f in flows if f is not None)
    # A change of release and block at most once per minimum time of a state. This light room crosses the 0.2 K band
    # of a call in minutes, so in mild weather the minimum time is what limits the switching here (measured in the
    # audit: 32, 58 and 122 changes in 18 hours at -10, 0 and 8 °C); a real room, with its walls and the water in its
    # radiators, is far slower.
    assert _switches(plans) <= 36 * 3600 / MIN_STATE_S


def test_with_rooms_that_stay_above_their_targets_the_boiler_is_never_released():
    history, plans, _ = _run(12, 23.0, start_c=22.0)  # as warm outside as inside: nothing cools below its target
    assert set(plans) == {"block"}


def test_a_falling_outdoor_temperature_raises_the_flow_and_the_rooms_stay_held():
    history, plans, flows = _run(36, lambda h: 8.0 - 0.5 * h, start_c=20.0)  # from 8 °C down to -10 °C
    early = [f for f in flows[: 6 * 60] if f is not None]
    late = [f for f in flows[30 * 60:] if f is not None]
    assert late and (not early or max(late) > max(early))
    for key, target in TARGETS.items():
        assert history[-1][key] >= target - 1.0


def test_a_flow_never_rises_faster_than_the_ramp_allows_once_it_heats():
    from custom_components.thriftherm.engines.boiler_control import RAMP_UP_K, RAMP_WINDOW_S

    _, _, flows = _run(12, -5.0)
    window = int(RAMP_WINDOW_S / STEP_S)
    for i in range(len(flows) - window):
        first, last = flows[i], flows[i + window]
        if first is not None and last is not None and all(f is not None for f in flows[i:i + window]):
            assert last - first <= 2 * RAMP_UP_K + 1e-6, (i, first, last)
