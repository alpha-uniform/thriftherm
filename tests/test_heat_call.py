"""Which rooms call the boiler, and which heat along: measured cases from 2026-09-24 to 26."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.thriftherm.engines import advisor, heat_call
from custom_components.thriftherm.engines.heat_call import CallMemory
from custom_components.thriftherm.engines.room import comfort_end, evaluate_room, parse_schedule
from custom_components.thriftherm.models import ScheduleState

from .conftest import PARAMS, room_config, room_result, room_state, snapshot

NOW = 2_000_000.0
HOUR = 3600.0


def rr(key="badezimmer", temp=20.0, target=21.0, reason="schedule_comfort", trend=None, allowed=True, demand=None, preheat=None):
    return room_result(
        key, target, temp, target_reason=reason, deviation_k=None if temp is None else round(temp - target, 2),
        demand=demand if demand is not None else (0.0 if temp is None else max(0.0, (target - temp) / 2.0)),
        trend_k_per_h=trend, window_open=not allowed, heating_allowed=allowed, preheat_start_ts=preheat,
    )


def step(room, mem, now=NOW, end=None, **kw):
    return heat_call.update(room, mem, now, end, **kw)


def at_rest(mem: CallMemory) -> bool:
    """No call runs and no stall holds; the target last seen and the last call that ended are kept."""
    return replace(mem, target=None, last=None, target_since_ts=None) == CallMemory()


# ------------------------------------------------------------------ hysteresis
def test_a_room_starts_calling_at_three_tenths_and_stops_at_one_tenth():
    state, mem = step(rr(temp=20.8), CallMemory())  # 0.2 K below: the old rule already called here
    assert state == "idle" and not mem.calling
    state, mem = step(rr(temp=20.7), mem)
    assert state == "calling" and mem.calling and mem.since_ts == NOW
    state, mem = step(rr(temp=20.85), mem, NOW + 60)  # still 0.15 K below: keeps calling
    assert state == "calling" and mem.since_ts == NOW
    state, mem = step(rr(temp=20.9), mem, NOW + 120)
    assert state == "idle" and at_rest(mem)


def test_a_lower_target_is_judged_again():
    # 2026-09-26 12:35: an override of 21.5 °C was lifted, the bathroom (20.8 °C) kept calling
    # for its 21.0 °C because the call had begun 0.7 K below the higher target
    _, mem = step(rr(temp=20.8, target=21.5, reason="override"), CallMemory(), NOW)
    assert mem.calling and mem.target == 21.5
    state, mem = step(rr(temp=20.8, target=21.0), mem, NOW + 60)
    assert state == "idle" and at_rest(mem)
    # still far enough below the lower target: a fresh call
    _, mem = step(rr(temp=20.4, target=21.5, reason="override"), CallMemory(), NOW)
    state, mem = step(rr(temp=20.4, target=21.0), mem, NOW + 60)
    assert state == "calling" and mem.since_ts == NOW + 60 and mem.target == 21.0
    # a higher target keeps the running call
    state, mem = step(rr(temp=20.5, target=22.0), mem, NOW + 120)
    assert state == "calling" and mem.since_ts == NOW + 60


# ------------------------------------------------------------------ stall
def test_a_room_that_hangs_just_below_target_counts_as_reached():
    # 2026-09-26: the bathroom sat at 20.7-20.8 °C from 08:54 to 11:32, the boiler fired 13 times
    _, mem = step(rr(temp=19.7), CallMemory(), NOW)
    state, mem = step(rr(temp=20.7, trend=0.1), mem, NOW + HOUR - 60)
    assert state == "calling"  # not an hour yet
    state, mem = step(rr(temp=20.8, trend=0.1), mem, NOW + HOUR)
    assert state == "stalled" and mem.stalled_target == 21.0 and not mem.calling

    # it stays reached while it drifts a little ...
    state, mem = step(rr(temp=20.6, trend=-0.1), mem, NOW + 2 * HOUR)
    assert state == "stalled"
    # ... and calls again once it has fallen half a degree below target
    state, mem = step(rr(temp=20.5, trend=-0.1), mem, NOW + 3 * HOUR)
    assert state == "calling" and mem.stalled_target is None


def test_a_room_still_rising_is_not_stalled():
    _, mem = step(rr(temp=19.7), CallMemory(), NOW)
    state, _ = step(rr(temp=20.8, trend=0.4), mem, NOW + HOUR)
    assert state == "calling"


def test_a_new_target_ends_the_stall():
    mem = CallMemory(stalled_target=21.0)
    state, mem = step(rr(temp=20.8, target=22.0), mem)
    assert state == "calling" and mem.stalled_target is None


def test_quick_heat_up_ignores_stall_and_end_of_comfort():
    _, mem = step(rr(temp=19.7, reason="boost"), CallMemory(), NOW)
    state, mem = step(rr(temp=20.8, trend=0.0, reason="boost"), mem, NOW + 2 * HOUR, end=NOW + 2 * HOUR + 600)
    assert state == "calling"
    state, _ = step(rr(temp=20.6, reason="schedule_comfort+boost"), CallMemory(stalled_target=21.0), NOW)
    assert state == "calling"


# ------------------------------------------------------------------ end of comfort
def test_no_call_in_the_last_half_hour_of_comfort():
    # 2026-09-25: a heating phase from 07:25:39 to 07:30:40, five minutes before the setback
    state, mem = step(rr(temp=20.0), CallMemory(calling=True, since_ts=NOW - 600), NOW, end=NOW + 25 * 60)
    assert state == "comfort_ending" and at_rest(mem)
    state, _ = step(rr(temp=20.0), CallMemory(), NOW, end=NOW + 45 * 60)
    assert state == "calling"
    # preheating and override are not a comfort window: no end rule
    state, _ = step(rr(temp=20.0, reason="schedule_preheat"), CallMemory(), NOW, end=NOW + 60)
    assert state == "calling"


def test_a_comfort_block_that_ended_a_moment_ago_starts_no_call_while_its_helper_has_not_switched_yet():
    # seen 2026-10-21 22:00 and 2026-10-22 07:30: the bedroom's schedule helper switched 15 ms before the
    # bathroom's. The cycle it set off still saw the bathroom's block running (21 °C, its end passed by
    # 15 ms), the bathroom called, and the boiler lit once for a target that fell to 17 °C seconds later.
    cfg = room_config("badezimmer", comfort=21.0, setback=17.0)
    end = datetime(2026, 10, 21, 20, 0, tzinfo=UTC)  # 22:00 in Berlin
    bath = replace(room_state(cfg, temp=20.5), schedule=ScheduleState(active=True, temperature=21.0, next_end=end))
    for late in (timedelta(milliseconds=15), timedelta(seconds=90)):
        res = evaluate_room(bath, end + late, "auto", PARAMS)
        assert (res.target, res.target_reason, res.comfort_end_ts) == (21.0, "schedule_comfort", end.timestamp())
        state, mem = heat_call.update(res, CallMemory(), (end + late).timestamp(), res.comfort_end_ts)
        assert state == "comfort_ending" and at_rest(mem)


def test_a_comfort_end_long_past_a_new_block_or_a_quick_heat_up_still_calls():
    # the grace after a comfort end covers the moment until the schedule helper switches, no longer
    state, _ = step(rr(temp=20.5), CallMemory(), NOW, end=NOW - heat_call.COMFORT_END_PASSED_S - 1)
    assert state == "calling"
    # a new block that has begun brings its own end, far enough ahead
    state, _ = step(rr(temp=20.5), CallMemory(), NOW, end=NOW + 2 * HOUR)
    assert state == "calling"
    # quick heat-up, drying and preheat ask for heat now, whatever the comfort end
    for reason in ("boost", "schedule_comfort+boost", "bathroom_drying", "schedule_preheat"):
        state, _ = step(rr(temp=20.5, reason=reason), CallMemory(), NOW, end=NOW - 0.015)
        assert state == "calling", reason


def test_comfort_end_of_text_windows():
    cfg = replace(room_config("badezimmer"), schedule_weekday=parse_schedule("05:15-07:30,17:30-22:00"))
    tz = UTC
    wednesday = datetime(2026, 9, 23, 18, 0, tzinfo=tz)
    assert comfort_end(cfg, wednesday) == datetime(2026, 9, 23, 22, 0, tzinfo=tz)
    assert comfort_end(cfg, wednesday.replace(hour=12)) is None
    # windows that meet are one; comfort around the clock never ends
    joined = replace(cfg, schedule_weekday=parse_schedule("17:30-22:00,22:00-23:00"))
    assert comfort_end(joined, wednesday) == datetime(2026, 9, 23, 23, 0, tzinfo=tz)
    always = replace(cfg, schedule_weekday=parse_schedule("00:00-23:59"), schedule_weekend=parse_schedule("00:00-23:59"))
    assert comfort_end(always, wednesday) is None


def test_comfort_end_of_a_schedule_helper():
    cfg = room_config("badezimmer")
    now = datetime(2026, 9, 23, 18, 0, tzinfo=UTC)
    end = now + timedelta(hours=4)
    assert comfort_end(cfg, now, ScheduleState(active=True, next_end=end)) == end
    assert comfort_end(cfg, now, ScheduleState(active=False, next_start=end)) is None


# ------------------------------------------------------------------ other states
def test_window_open_or_thermostat_off_never_calls():
    state, mem = step(rr(temp=18.0, allowed=False), CallMemory(calling=True, since_ts=NOW))
    assert state == "not_allowed" and at_rest(mem)


def test_without_a_temperature_the_room_does_not_call():
    # review 2026-11-08: the room's demand was to decide here, but without a temperature it has none
    # (room.demand); a demand handed in anyway is no reason to call
    state, mem = step(rr(temp=None, demand=0.4), CallMemory())
    assert state == "idle" and at_rest(mem)
    state, _ = step(rr(temp=None, demand=0.0), CallMemory())
    assert state == "idle"


def test_a_stall_outlasts_a_restart_whose_first_cycle_has_no_room_temperature():
    # the Zigbee sensors report one by one after a restart, the bathroom after 38 s
    _, mem = step(rr(temp=19.7), CallMemory(), NOW)
    state, mem = step(rr(temp=20.8, trend=0.1), mem, NOW + HOUR)
    assert state == "stalled"
    restored = CallMemory.from_storage(mem.to_storage())
    _, mem = step(rr(temp=None), restored, NOW + HOUR + 60)  # the room sensor has not reported since the restart
    state, mem = step(rr(temp=20.6, trend=None), mem, NOW + HOUR + 120)  # 0.4 K below: inside the stall's release
    assert state == "stalled" and mem.stalled_target == 21.0


def test_a_call_keeps_its_hysteresis_and_its_age_through_a_cycle_without_a_temperature():
    _, mem = step(rr(temp=20.6), CallMemory(), NOW)
    _, mem = step(rr(temp=None), mem, NOW + 60)
    state, mem = step(rr(temp=20.8), mem, NOW + 120)  # 0.2 K below: a running call goes on to 0.1 K
    assert state == "calling" and mem.since_ts == NOW


@pytest.mark.parametrize("stored", [None, 3, "x", {"calling": "yes", "since_ts": "a", "stalled_target": True}])
def test_stored_call_memory_that_is_not_valid_is_empty(stored):
    assert CallMemory.from_storage(stored) == CallMemory()


def test_call_memory_round_trip():
    mem = CallMemory(calling=True, since_ts=NOW, stalled_target=None, target=21.5)
    assert CallMemory.from_storage(mem.to_storage()) == mem
    stalled = CallMemory(stalled_target=21.0, stalled_helped=True)
    assert CallMemory.from_storage(stalled.to_storage()) == stalled


# ------------------------------------------------------------------ heat along
def test_rooms_heat_along_while_the_boiler_runs():
    rooms = {
        "badezimmer": rr("badezimmer", temp=19.7, target=21.0),  # calls
        "wohnzimmer": rr("wohnzimmer", temp=18.3, target=18.5),  # in comfort, just below
        "kuche": rr("kuche", temp=18.9, target=18.5),  # already above comfort
        "schlafzimmer": rr("schlafzimmer", temp=18.0, target=17.0, reason="schedule_setback", preheat=NOW + 1800),
        "arbeitszimmer": rr("arbeitszimmer", temp=18.0, target=17.0, reason="schedule_setback", preheat=NOW + 3 * HOUR),
    }
    states = {"badezimmer": "calling", "wohnzimmer": "idle", "kuche": "idle", "schlafzimmer": "idle", "arbeitszimmer": "idle"}
    comfort = {"badezimmer": 21.0, "wohnzimmer": 18.5, "kuche": 18.5, "schlafzimmer": 20.0, "arbeitszimmer": 18.5}
    out = heat_call.join(rooms, states, comfort, NOW)

    assert out["badezimmer"] is rooms["badezimmer"]
    assert (out["wohnzimmer"].target, out["wohnzimmer"].target_reason) == (19.0, "joined_boiler_run")
    assert out["wohnzimmer"].deviation_k == -0.7
    assert out["kuche"] is rooms["kuche"]
    # the bedroom would start preheating in half an hour: it starts now, with the bathroom
    assert (out["schlafzimmer"].target, out["schlafzimmer"].target_reason) == (20.0, "joined_preheat")
    assert out["arbeitszimmer"] is rooms["arbeitszimmer"]  # three hours away: not yet


def test_rooms_that_may_not_heat_do_not_join():
    rooms = {"wohnzimmer": rr("wohnzimmer", temp=18.0, target=18.5, allowed=False), "kuche": rr("kuche", temp=None, target=18.5)}
    out = heat_call.join(rooms, {}, {"wohnzimmer": 18.5, "kuche": 18.5}, NOW)
    assert out == rooms


def test_an_override_does_not_join():
    rooms = {"wohnzimmer": rr("wohnzimmer", temp=18.0, target=18.5, reason="override")}
    assert heat_call.join(rooms, {}, {"wohnzimmer": 18.5}, NOW) == rooms


def test_a_room_whose_thermostat_holds_its_valve_shut_does_not_heat_along():
    """Review 2026-10-30: raised by half a degree, the thermostat opened the valve that issue #3 keeps shut, and the
    next cycle the room called the boiler itself and lengthened the run."""
    rooms = {"wohnzimmer": replace(rr("wohnzimmer", temp=18.0, target=18.5), thermostat_heating=False)}
    states = {"wohnzimmer": heat_call.CALL_THERMOSTAT_IDLE}
    assert heat_call.join(rooms, states, {"wohnzimmer": 18.5}, NOW) == rooms


# ------------------------------------------------------------------ advisor
def _advise(rooms, calls, **kw):
    from custom_components.thriftherm.models import BoilerResult, CopResult, EconomicsResult, HeatPumpResult, SafetyResult

    states = {k: room_state(room_config(k)) for k in rooms}
    snap = snapshot(states)
    return advisor.advise(
        snap, rooms,
        EconomicsResult(cheaper_source="boiler", break_even_cop=3.0, heat_pump_cost_per_kwh_thermal=None,
                        gas_cost_per_kwh_thermal=0.1, saving_pct=None),
        CopResult(None, None, None, None, None, 0, ()),
        HeatPumpResult(run_state="off", electrical_power_w=None, electrical_power_source=None, heating_available=False),
        BoilerResult(available=True, hc_active=False, hwc_active=False, delta_t_k=None, thermal_power_estimate_w=None,
                     gas_power_w=0.0, gas_energy_kwh=None),
        SafetyResult(state="ok", issues=(), frost_rooms=()),
        boiler_calls=calls, **kw,
    )


def test_the_boiler_follows_the_calls_not_the_raw_demand():
    rooms = {"wohnzimmer": rr("wohnzimmer", temp=18.3, target=18.5, demand=0.1)}
    assert _advise(rooms, frozenset()).source == "none"
    assert _advise(rooms, frozenset({"wohnzimmer"})).source == "boiler"


def test_a_heat_pump_room_just_below_target_does_not_start_the_boiler():
    # 2026-09-26 12:20, right after the update: the bathroom (a heat pump room) at 20.8 °C of 21.0,
    # "warm enough" by its call state, still started the boiler through the heat pump path
    from custom_components.thriftherm.models import BoilerResult, CopResult, EconomicsResult, HeatPumpResult, SafetyResult

    rooms = {"badezimmer": rr("badezimmer", temp=20.8, target=21.0, demand=0.1)}
    states = {"badezimmer": room_state(room_config("badezimmer", heat_pump=True))}
    snap = snapshot(states)
    snap = replace(snap, heat_pump=replace(snap.heat_pump, configured=True))

    def advise(calls):
        return advisor.advise(
            snap, rooms,
            EconomicsResult(cheaper_source="midea", break_even_cop=2.9, heat_pump_cost_per_kwh_thermal=0.076,
                            gas_cost_per_kwh_thermal=0.106, saving_pct=28.0),
            CopResult(None, None, None, None, None, 0, ()),
            HeatPumpResult(run_state="off", electrical_power_w=None, electrical_power_source=None, heating_available=True),
            BoilerResult(available=True, hc_active=False, hwc_active=False, delta_t_k=None, thermal_power_estimate_w=None,
                         gas_power_w=0.0, gas_energy_kwh=None),
            SafetyResult(state="ok", issues=(), frost_rooms=()),
            boiler_calls=calls, heat_pump_acts=False,
        )

    assert advise(frozenset()).source == "none"
    assert advise(frozenset({"badezimmer"})).source in ("midea", "both")


def test_an_unknown_trend_after_a_restart_is_no_stall():
    # code review 2026-09-28: the call's start survives a restart, the trend needs half an hour
    _, mem = step(rr(temp=20.6), CallMemory())
    state, _ = step(rr(temp=20.8, trend=None), mem, NOW + 2 * HOUR)
    assert state == "calling"
    state, _ = step(rr(temp=20.8, trend=0.05), mem, NOW + 2 * HOUR)
    assert state == "stalled"


# ---- the thermostat's own word (issue #3, 2026-10-28) ----------------------------------------------------------
def test_a_room_whose_thermostat_reports_idle_does_not_call_the_boiler():
    """Thriftherm's call alone could start the boiler for a room whose valve its thermostat holds shut."""
    shut = replace(rr(temp=20.6), thermostat_heating=False)  # 0.4 K below: Thriftherm would call
    state, mem = step(shut, CallMemory())
    assert state == heat_call.CALL_THERMOSTAT_IDLE
    state, _ = step(replace(shut, thermostat_heating=True), mem, now=NOW + 60)
    assert state == heat_call.CALL_CALLING


def test_the_thermostat_heating_does_not_make_a_room_call_by_itself():
    """Thriftherm's own call stays in charge: a thermostat reporting heating inside the band calls nothing."""
    state, _ = step(replace(rr(temp=20.9), thermostat_heating=True), CallMemory())  # 0.1 K below: no call
    assert state == heat_call.CALL_IDLE


def test_a_thermostat_without_a_usable_hvac_action_changes_nothing():
    state, _ = step(replace(rr(temp=20.6), thermostat_heating=None), CallMemory())
    assert state == heat_call.CALL_CALLING


def test_the_hysteresis_runs_on_while_the_thermostat_holds_its_valve_shut():
    """Called from 0.3 K below, the call holds to 0.1 K below; an idle report in between pauses it, it does not end it."""
    state, mem = step(rr(temp=20.7), CallMemory())
    assert state == heat_call.CALL_CALLING
    state, mem = step(replace(rr(temp=20.8), thermostat_heating=False), mem, now=NOW + 60)
    assert state == heat_call.CALL_THERMOSTAT_IDLE
    state, _ = step(replace(rr(temp=20.8), thermostat_heating=True), mem, now=NOW + 120)
    assert state == heat_call.CALL_CALLING  # 0.2 K below, inside the band: the call that began goes on


# ---- the boiler adds the peak for a heat pump room that lags (2026-10-30) --------------------------------------
def test_a_room_the_boiler_helps_calls_from_two_tenths_below_until_its_target():
    """In the simulation of 2026-10-20 to 30 the rooms waited for the call at 0.3 below: 249 comfort minutes missed."""
    state, mem = heat_call.update(rr(temp=20.8), CallMemory(), NOW, None, helping=True)
    assert state == "calling"
    state, mem = heat_call.update(rr(temp=20.95), mem, NOW + 60, None, helping=True)
    assert state == "calling"  # within the tenth that ends a call otherwise
    state, mem = heat_call.update(rr(temp=21.0), mem, NOW + 120, None, helping=True)
    assert state == "idle" and not mem.calling
    state, _ = heat_call.update(rr(temp=21.0), CallMemory(), NOW + 180, None, helping=True)
    assert state == "idle"  # at its target a room does not begin to call either
    state, _ = step(rr(temp=20.8), CallMemory())  # without the help: not yet, as before
    assert state == "idle"


def test_a_heat_pump_room_the_boiler_helps_is_judged_stalled_only_after_two_hours():
    """Replayed 2026-10-30, 8 degrees colder: the bath, helped for an hour, was judged stalled 0.13 below its target,
    while the unit stayed at its least speed for it. Neither source added the peak. Never judged stalled, a room that
    hangs below its target (a sensor placed apart from the valve) had the boiler fire for one radiator all comfort
    long, the pattern of 2026-09 (review 2026-10-30)."""
    old = CallMemory(calling=True, since_ts=NOW - 2 * HOUR + 60, target=21.0)
    state, mem = heat_call.update(rr(temp=20.9, trend=0.05), old, NOW, None, helping=True)
    assert state == "calling" and mem.stalled_target is None
    state, mem = heat_call.update(rr(temp=20.9, trend=0.05), old, NOW + 60, None, helping=True)
    assert (state, mem.stalled_target) == ("stalled", 21.0)
    state, mem = heat_call.update(rr(temp=20.8, trend=0.05), mem, NOW + 120, None, helping=True)
    assert state == "stalled"  # the help it was judged under does not end it
    state, mem = heat_call.update(rr(temp=20.7, trend=0.05), mem, NOW + 180, None, helping=True)
    assert state == "calling"  # three tenths below, where a room the boiler does not help calls
    state, _ = heat_call.update(rr(temp=20.9, trend=0.2), old, NOW + 60, None, helping=True)
    assert state == "calling"  # still rising
    state, _ = heat_call.update(rr(temp=20.7, trend=0.05), old, NOW + 60, None, helping=True)
    assert state == "calling"  # three tenths below is no stall while helped
    state, mem = heat_call.update(rr(temp=20.75, trend=0.05), CallMemory(stalled_target=21.0), NOW, None, helping=True)
    assert state == "calling" and mem.stalled_target is None  # a stall from before the help ends with it


def test_a_helped_room_flickering_at_its_target_does_not_call_again_until_two_tenths_below():
    """Review 2026-10-30: a helped call from any shortfall switched the boiler with every 20.9/21.0 reading."""
    state, mem = heat_call.update(rr(temp=20.9), CallMemory(), NOW, None, helping=True)
    assert state == "idle"
    state, mem = heat_call.update(rr(temp=20.8), mem, NOW + 60, None, helping=True)
    assert state == "calling"
    state, mem = heat_call.update(rr(temp=20.95), mem, NOW + 120, None, helping=True)
    assert state == "calling"  # within the tenth that ends a call otherwise
    state, mem = heat_call.update(rr(temp=21.0), mem, NOW + 180, None, helping=True)
    assert state == "idle"
    state, mem = heat_call.update(rr(temp=20.9), mem, NOW + 240, None, helping=True)
    assert state == "idle"


def test_a_helped_room_calls_the_boiler_in_the_last_half_hour_of_comfort_too():
    """Replayed 2026-10-30, five degrees colder: with the unit held at its least speed for it, the bath fell to 0.5 K
    below its target from 07:01 to 07:29 while no call could go out. Let through, the comfort minutes missed fell
    from 71 to 53 in ten days at the same cost."""
    state, _ = heat_call.update(rr(temp=20.7), CallMemory(), NOW, NOW + 25 * 60, helping=True)
    assert state == "calling"
    state, _ = heat_call.update(rr(temp=20.7), CallMemory(), NOW, NOW + 25 * 60, helping=False)
    assert state == "comfort_ending"
    state, _ = heat_call.update(rr(temp=20.7), CallMemory(), NOW, NOW - 60, helping=True)
    assert state == "comfort_ending"  # its end just passed, the schedule helper not switched yet


def test_a_room_with_a_limited_preheat_calls_to_the_end_of_its_comfort_block():
    """Issue #6: a block of 30 minutes never called the boiler, and with the preheat cut short it stayed cold."""
    state, _ = step(rr(temp=20.0), CallMemory(), NOW, NOW + 1200.0)
    assert state == "comfort_ending"
    state, _ = step(replace(rr(temp=20.0), short_preheat=True), CallMemory(), NOW, NOW + 1200.0)
    assert state == "calling"


def test_a_room_with_a_limited_preheat_begins_no_new_call_in_the_last_minutes_of_its_block():
    """The burner lit once for nothing, the room back at its setback (review 2026-11-03). A running call goes on."""
    short = replace(rr(temp=20.0), short_preheat=True)
    state, _ = step(short, CallMemory(), NOW, NOW + 200.0)
    assert state == "comfort_ending"
    state, _ = step(short, CallMemory(calling=True, since_ts=NOW - 600.0, target=21.0), NOW, NOW + 200.0)
    assert state == "calling"


def test_a_room_with_a_limited_preheat_does_not_begin_early_with_another_rooms_run():
    """Limit 0 is "not at all": joining a run an hour ahead of its block heated it after all (review 2026-11-03)."""
    start = NOW + 1800.0
    setback = rr(temp=18.0, target=17.0, reason="schedule_setback", preheat=start)
    assert heat_call.join({"bad": setback}, {"bad": "idle"}, {"bad": 21.0}, NOW)["bad"].target == 21.0
    limited = replace(setback, short_preheat=True)
    assert heat_call.join({"bad": limited}, {"bad": "idle"}, {"bad": 21.0}, NOW)["bad"].target == 17.0


# ------------------------------------------------------------------ a room sensor that reports only on a change
def test_a_sensor_that_reports_only_on_a_change_keeps_its_room_calling_while_it_is_silent():
    # 2026-11-11, issue #7: Vera's Shelly (1 K threshold) reported 19.65 and was silent for 4.5 hours. Its silence
    # says the room is still below about 20.65: at 21 the heat was needed, a call cut after the planned warm-up left
    # the room cooler at the comfort start. The option only lets the reading hold longer, it cuts no call.
    from custom_components.thriftherm.models import SensorReading

    params = replace(PARAMS, room_sensors_on_change=True)
    start = datetime(2026, 11, 14, 9, 0, tzinfo=UTC)  # a Saturday: comfort 09:00-22:00
    base = replace(room_state(room_config("vera")), heat_rate_k_h=0.43)
    mem, states = CallMemory(), set()
    for minute in range(0, 5 * 60 + 1, 5):
        now = start + timedelta(minutes=minute)
        state = replace(base, temperature=SensorReading("sensor.shelly_vera", 19.65, 2040.0 + minute * 60.0, True))
        res = evaluate_room(state, now, "auto", params)
        assert res.target == 21.0 and res.temperature == 19.65
        call, mem = heat_call.update(res, mem, now.timestamp(), res.comfort_end_ts)
        states.add(call)
    assert states == {"calling"}  # beyond the planned warm-up (3.5 h) and the two hours alike


# ------------------------------------------------------------------ the call that ended, for the heating curve (2026-11-13)
def _call(first, last, minutes, *between, mem=None, **kw):
    """A call from the room `first` to the room `last` so many minutes later, with rooms seen in between."""
    _, mem = step(first, mem or CallMemory(target=first.target), NOW, **kw)
    for i, room in enumerate(between, 1):
        _, mem = step(room, mem, NOW + i * 60, **kw)
    return step(last, mem, NOW + minutes * 60, **kw)


def test_a_call_that_ends_at_its_target_says_how_far_the_room_rose_and_how_long_it_took():
    """What a cycling boiler's flow does shows in the pace of a holding call: from the call's start, three tenths
    below a target that stands, to its end a tenth below. The 90 minute trend saw heat-ups only (2026-10-23)."""
    state, mem = _call(rr(temp=20.7), rr(temp=20.9), 18, rr(temp=20.8))
    assert state == "idle" and not mem.calling
    assert mem.last == heat_call.EndedCall(NOW, NOW + 18 * 60, 20.7, 20.9)  # 0.2 K in 18 minutes: 0.67 K/h
    assert mem.last.spoiled is None and mem.last.pace_k_per_h == pytest.approx(0.667, abs=1e-3)
    assert _call(rr(temp=20.7), rr(temp=20.9), 60, rr(temp=20.8))[1].last.pace_k_per_h == pytest.approx(0.2)
    # a sensor in steps of 0.2 K rises twice as far in a call: the pace is the same
    assert _call(rr(temp=20.6), rr(temp=21.0), 36, rr(temp=20.8))[1].last.pace_k_per_h == pytest.approx(0.667, abs=1e-3)
    # it stays until the next call ends, and a call in progress has none of its own yet
    _, calling = step(rr(temp=20.7), mem, NOW + 3600)
    assert calling.calling and calling.last == mem.last and calling.start_c == 20.7


def test_a_call_that_is_one_step_of_the_sensor_has_no_pace():
    """Review 2026-11-13: a sensor in steps of 0.2 K and a target of 20.9 °C. The step down to 20.6 starts the call, the
    step up to 20.8 ends it: what lies between is how long the room was below 20.7, not a rise of 0.2 K."""
    low = rr(temp=20.6, target=20.9)
    state, mem = step(rr(temp=20.8, target=20.9), _call(low, low, 12, mem=CallMemory(target=20.9))[1], NOW + 780)
    assert state == "idle" and mem.last.spoiled == "one_step"
    assert _call(rr(temp=20.7), rr(temp=20.9), 18)[1].last.spoiled == "one_step"
    _, running = step(rr(temp=20.8), step(rr(temp=20.7), CallMemory(target=21.0))[1], NOW + 300)
    back = CallMemory.from_storage(running.to_storage())
    assert step(rr(temp=20.9), back, NOW + 1080)[1].last.spoiled is None  # the readings are kept through a restart


def test_a_call_that_began_with_a_new_target_or_far_below_it_is_a_heat_up_not_a_holding_call():
    # the target went from 19 to 21 °C with the room at 19.6: what its rise says is the demand boost's
    state, mem = _call(rr(temp=19.6), rr(temp=20.9), 60, rr(temp=20.2), mem=CallMemory(target=19.0))
    assert state == "idle" and mem.last.spoiled == "target"
    assert _call(rr(temp=20.7), rr(temp=20.9), 18, rr(temp=20.8), mem=CallMemory(target=20.5))[1].last.spoiled == "target"
    # a kelvin below a target that stood
    assert _call(rr(temp=20.0), rr(temp=20.9), 60, rr(temp=20.5))[1].last.spoiled == "heat_up"
    assert _call(rr(temp=20.5), rr(temp=20.9), 30, rr(temp=20.7))[1].last.spoiled is None  # half a kelvin: a coarse sensor's step
    # nothing known about the target before (the first cycle ever, or after an airing): no holding call either
    assert _call(rr(temp=20.7), rr(temp=20.9), 18, rr(temp=20.8), mem=CallMemory())[1].last.spoiled == "target"
    _, aired = step(rr(temp=20.4, allowed=False), CallMemory(target=21.0, target_since_ts=NOW - 9000))
    assert aired.target is None and aired.target_since_ts is None  # after a window the 90 minutes start over as well
    _, lower = step(rr(temp=20.2, target=20.5), step(rr(temp=20.7), CallMemory(target=21.0))[1], NOW + 600)
    assert lower.calling and lower.spoiled == "target" and lower.target_since_ts == NOW + 600  # lowered, and still below


@pytest.mark.parametrize(("between", "kw", "why"), [
    (rr(temp=20.8, target=21.5), {}, "target"),  # the target moved while it called
    (replace(rr(temp=20.8), boost_active=True, target_reason="boost"), {}, "boost"),
    (replace(rr(temp=20.8), thermostat_heating=False), {}, "valve_shut"),
    (rr(temp=20.8), {"helping": True}, "helped"),  # the heat pump heats the room as well
])
def test_a_call_in_which_something_else_moved_the_room_says_nothing(between, kw, why):
    _, mem = step(rr(temp=20.7), CallMemory(target=21.0))
    _, mem = heat_call.update(between, mem, NOW + 300, None, **kw)
    target = between.target
    _, mem = step(rr(temp=target - 0.05, target=target), mem, NOW + 18 * 60)
    assert not mem.calling and mem.last.spoiled == why


def test_how_long_a_rooms_target_has_stood_is_kept_with_its_call_and_through_a_restart():
    """The heating curve learns from a room once its target has stood for 90 minutes (boiler_load.counts). Kept in
    the coordinator alone, every restart and every save of the options cost those 90 minutes (review 2026-11-12)."""
    _, mem = step(rr(temp=21.0), CallMemory())  # seen for the first time: counted from now
    assert mem.target_since_ts == NOW
    _, mem = step(rr(temp=20.7), mem, NOW + 600)  # a call begins, runs and ends: the target stands
    _, mem = step(rr(temp=20.9), mem, NOW + 1200)
    assert mem.target_since_ts == NOW and not mem.calling
    _, ending = step(rr(temp=20.7), step(rr(temp=20.7), mem, NOW + 1300)[1], NOW + 1900, end=NOW + 2000)
    assert (ending.target, ending.target_since_ts) == (21.0, NOW)  # nor does the end of comfort move it
    back = CallMemory.from_storage(mem.to_storage())
    assert back.target_since_ts == NOW and step(rr(temp=21.0), back, NOW + 7200)[1].target_since_ts == NOW
    _, moved = step(rr(temp=21.0, target=21.5), back, NOW + 7200)  # the target moves
    assert moved.target_since_ts == NOW + 7200
    _, stalled = step(rr(temp=20.8, trend=0.0), step(rr(temp=20.7), mem, NOW + 2000)[1], NOW + 6000)
    assert stalled.stalled_target == 21.0 and stalled.target_since_ts == NOW  # a stall does not move it
    assert step(rr(temp=20.8, trend=0.0), stalled, NOW + 6060)[1].target_since_ts == NOW
    # a stall stored before the target was kept with it: seen once, then it stands
    old = CallMemory.from_storage({"stalled_target": 21.0})
    _, first = step(rr(temp=20.8, trend=0.0), old, NOW)
    _, second = step(rr(temp=20.8, trend=0.0), first, NOW + 60)
    assert (first.target, second.target_since_ts) == (21.0, NOW) and second == first


def test_a_call_that_does_not_end_at_its_target_has_no_pace():
    _, mem = step(rr(temp=20.7), CallMemory(target=21.0))
    state, shut = step(rr(temp=20.8, allowed=False), mem, NOW + 600)  # the window opens
    assert state == "not_allowed" and shut.last.spoiled == "not_allowed"
    state, stalled = step(rr(temp=20.8, trend=0.0), mem, NOW + 3700)
    assert state == "stalled" and stalled.last.spoiled == "stalled"
    state, ending = step(rr(temp=20.8), mem, NOW + 600, end=NOW + 900)  # the comfort window ends in five minutes
    assert state == "comfort_ending" and ending.last.spoiled == "comfort_end"
    state, lower = step(rr(temp=20.8, target=20.5), mem, NOW + 600)  # the target went down past the room
    assert state == "idle" and lower.last.spoiled == "target"


def test_a_call_keeps_where_it_began_through_a_restart():
    _, mem = step(rr(temp=20.7), CallMemory(target=21.0))
    back = CallMemory.from_storage(mem.to_storage())
    assert (back.since_ts, back.start_c, back.spoiled, back.target) == (NOW, 20.7, None, 21.0)
    _, back = step(rr(temp=20.8), back, NOW + 9 * 60)
    assert step(rr(temp=20.9), back, NOW + 18 * 60)[1].last.pace_k_per_h == pytest.approx(0.667, abs=1e-3)
    # stored before a call kept where it began: nobody knows how far the room rose
    old = CallMemory.from_storage({"calling": True, "since_ts": NOW, "target": 21.0})
    assert step(rr(temp=20.9), old, NOW + 18 * 60)[1].last is None
    spoiled = CallMemory.from_storage(replace(mem, spoiled="helped").to_storage())
    assert spoiled.spoiled == "helped" and CallMemory.from_storage({"spoiled": 5, "start_c": "x"}) == CallMemory()


# ------------------------------------------------------------------ the band as a setting (2026-11-15)
def test_the_band_of_the_call_can_be_set_wider_against_cycling():
    """Decided 2026-11-15: ±0.5 against cycling. The call begins 0.5 below the target and ends 0.5 above it."""
    band = {"call_on_k": 0.5, "call_off_k": -0.5}
    state, mem = step(rr(temp=20.6), CallMemory(), **band)
    assert state == "idle"  # 0.4 K below: not yet
    state, mem = step(rr(temp=20.5), mem, **band)
    assert state == "calling"
    state, mem = step(rr(temp=21.4), mem, NOW + 60, **band)
    assert state == "calling"  # above the target, within the band
    state, mem = step(rr(temp=21.5), mem, NOW + 120, **band)
    assert state == "idle"


def test_the_band_of_before_is_the_default():
    from custom_components.thriftherm.adapters.config import parameters_from_config

    params = parameters_from_config({})
    assert (params.call_on_k, params.call_off_k) == (heat_call.CALL_ON_K, heat_call.CALL_OFF_K)
    params = parameters_from_config({"tolerance_below_k": 0.2, "tolerance_above_k": -0.3})  # an end before the start
    assert (params.call_on_k, params.call_off_k) == (heat_call.CALL_ON_K, heat_call.CALL_OFF_K)


def test_the_band_is_two_tolerances_in_a_narrow_range():
    """Review 2026-11-15 §3.8: named as in Home Assistant, "tolerance below / above the target", in a narrow range."""
    from custom_components.thriftherm.adapters.config import parameters_from_config

    params = parameters_from_config({"tolerance_below_k": 0.5, "tolerance_above_k": 0.5})
    assert (params.call_on_k, params.call_off_k) == (0.5, -0.5)
    params = parameters_from_config({"tolerance_below_k": 0.3, "tolerance_above_k": 0.0})
    assert (params.call_on_k, params.call_off_k) == (0.3, 0.0)  # to the target, the default proposed for direct rooms
    for wrong in ({"tolerance_below_k": 1.0}, {"tolerance_above_k": 0.9}, {"tolerance_below_k": 0.1}):
        assert parameters_from_config(wrong).call_on_k == heat_call.CALL_ON_K


def test_a_wider_band_makes_no_hold_call_a_heat_up_for_the_learning():
    """Review 2026-11-15 §3.8: with the call beginning 0.5 below, every call counted as a heat-up (HOLD_START_K 0.5)."""
    state, mem = step(rr(temp=20.5), CallMemory(target=21.0), call_on_k=0.5, call_off_k=-0.5)
    assert state == "calling" and mem.spoiled is None
    state, mem = step(rr(temp=20.5), CallMemory(target=21.0))  # the band of before: 0.5 below is a heat-up
    assert mem.spoiled is None  # 0.5 is not past HOLD_START_K
    state, mem = step(rr(temp=20.4), CallMemory(target=21.0))
    assert mem.spoiled == "heat_up"
    state, mem = step(rr(temp=20.4), CallMemory(target=21.0), call_on_k=0.5, call_off_k=-0.5)
    assert mem.spoiled is None  # within the band's start + 0.2


def test_the_lagging_rule_follows_the_band():
    from custom_components.thriftherm.engines import boiler_load

    room = replace(rr(temp=20.7, trend=0.0), boiler_call="calling", calling_s=3600.0)
    assert boiler_load.lagging_rooms((room,))  # 0.3 below with the band of before: it does not get there
    assert not boiler_load.lagging_rooms((room,), lag_k=boiler_load.lag_deficit_k(0.5))  # within a band of 0.5


def test_a_reload_in_the_last_half_hour_of_comfort_loses_no_call():
    """16.11. 07:03:03: the options were saved and Thriftherm loaded anew, and until 07:30 no flow was planned. No call was
    lost: the bathroom and the bedroom had stood on comfort_ending since 07:00:44, before the reload, and the kitchen's call
    ended as it read 18.6 °C at a target of 18.5. A running call comes back from the store with its hysteresis."""
    end = NOW + 30 * 60  # comfort until 07:30, now 07:00
    reload = lambda mem: CallMemory.from_storage(mem.to_storage())  # noqa: E731 - the save of the unload, the load of the start
    _, bath = step(rr(temp=19.4, target=21.0), CallMemory(), NOW - 120, end)
    assert bath.calling
    state, bath = step(rr(temp=19.4, target=21.0), bath, NOW + 44, end)
    assert state == "comfort_ending"  # 07:00:44, the reload came later
    state, bath = step(rr(temp=19.4, target=21.0), reload(bath), NOW + 183, end)
    assert state == "comfort_ending"  # 07:03:03: as before the reload, no call lost and none begun
    # the kitchen in its setback: a call that runs keeps its hysteresis over a reload (a new one begins only 0.3 below)
    _, kitchen = step(rr("kuche", temp=18.2, target=18.5, reason="schedule_setback"), CallMemory(), NOW - 600)
    assert kitchen.calling
    state, _ = step(rr("kuche", temp=18.3, target=18.5, reason="schedule_setback"), reload(kitchen), NOW + 183)
    assert state == "calling"
    state, _ = step(rr("kuche", temp=18.3, target=18.5, reason="schedule_setback"), CallMemory(), NOW + 183)
    assert state == "idle"  # without the store it would have ended
    state, _ = step(rr("kuche", temp=18.6, target=18.5, reason="schedule_setback"), reload(kitchen), NOW + 183)
    assert state == "idle"  # 07:03:03: 18.6 at 18.5, the call ends as it should


def test_a_room_in_its_setback_heats_along_up_to_its_target_never_above():
    """Decided 16.11.: the kitchen at 18.4 of 18.5 and the living room just below do not call, while the boiler runs for the
    bathroom anyway. They heat along up to their setback target, not past it: no raised target, the valve driven
    directly opens until the target (coordinator), a thermostat of its own gets the target only."""
    rooms = {
        "badezimmer": rr("badezimmer", temp=19.4, target=20.0, reason="schedule_setback"),  # calls
        "kuche": rr("kuche", temp=18.4, target=18.5, reason="schedule_setback"),
        "wohnzimmer": rr("wohnzimmer", temp=18.5, target=18.5, reason="schedule_setback"),  # at its target
        "arbeitszimmer": rr("arbeitszimmer", temp=19.6, target=19.0, reason="schedule_setback"),  # above
    }
    states = {"badezimmer": "calling", "kuche": "idle", "wohnzimmer": "idle", "arbeitszimmer": "idle"}
    comfort = {"badezimmer": 21.0, "kuche": 19.5, "wohnzimmer": 20.0, "arbeitszimmer": 20.0}
    out = heat_call.join(rooms, states, comfort, NOW)
    assert out["badezimmer"] is rooms["badezimmer"]
    assert (out["kuche"].target, out["kuche"].target_reason) == (18.5, heat_call.JOINED_SETBACK)
    assert out["wohnzimmer"] is rooms["wohnzimmer"] and out["arbeitszimmer"] is rooms["arbeitszimmer"]
    # a thermostat of its own (Better Thermostat) gets the target only, no lead: it opens in part by itself
    lead = heat_call.lead_k("idle", out["kuche"], rooms["kuche"], 0.5, boiler_heats=True, left_to_unit=False)
    assert lead == 0.0


def test_a_room_heating_along_heats_to_its_own_target_one_preheating_early_to_the_comfort_it_pulls_forward():
    """16.11. 09:43: the study preheating early (joined_preheat) at 19.2 °C, 0.2 above its setback of 19, got its valve
    at 30 % as if it lacked a tenth: measured to its setback target, not to the comfort it heats up to."""
    own = rr("arbeitszimmer", temp=19.2, target=19.0, reason="schedule_setback", preheat=NOW + 1800)
    joined = heat_call.join({"arbeitszimmer": own}, {"arbeitszimmer": "idle"}, {"arbeitszimmer": 20.5}, NOW)["arbeitszimmer"]
    assert joined.target_reason == heat_call.JOINED_PREHEAT
    assert heat_call.heats_along_to(joined, own) == 20.5
    kitchen = rr("kuche", temp=18.3, target=18.5, reason="schedule_setback")
    along = heat_call.join({"kuche": kitchen}, {"kuche": "idle"}, {"kuche": 19.5}, NOW)["kuche"]
    assert heat_call.heats_along_to(along, kitchen) == 18.5  # up to its setback, never past it
    living = rr("wohnzimmer", temp=18.3, target=18.5)
    along = heat_call.join({"wohnzimmer": living}, {"wohnzimmer": "idle"}, {"wohnzimmer": 18.5}, NOW)["wohnzimmer"]
    assert heat_call.heats_along_to(along, living) == 18.5  # in comfort: until its own target, as the join ends there
    assert heat_call.heats_along_to(living, living) is None  # not heating along


def test_a_room_in_the_balancing_run_is_never_judged_stalled():
    """Night of 2026-11-30: the bath hung 0.3 K below its comfort, was judged stalled, the boiler blocked, and the run's
    preparation waited two hours for a room the control no longer heated."""
    _, mem = step(rr(temp=19.7, reason="balancing_run"), CallMemory(), NOW)
    state, mem = step(rr(temp=20.8, trend=0.1, reason="balancing_run"), mem, NOW + HOUR)
    assert state == "calling"
    state, _ = step(rr(temp=20.7, reason="balancing_run"), CallMemory(stalled_target=21.0), NOW)
    assert state == "calling"
