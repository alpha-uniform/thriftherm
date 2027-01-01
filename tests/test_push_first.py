"""The shortfall option "air conditioner pushes first, boiler helps later" (engines/push.py)."""

from __future__ import annotations

import time
from dataclasses import replace

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import async_mock_service

from custom_components.thriftherm.adapters.config import heat_pump_layout
from custom_components.thriftherm.const import DEFAULT_PUSH_LEVEL, PUSH_LEVELS
from custom_components.thriftherm.engines import advisor, heat_pump_control, push, room_control
from custom_components.thriftherm.engines.heat_pump_control import ControlMemory, decide
from custom_components.thriftherm.engines.room import trend_k_per_h

from .conftest import heat_pump_state
from .test_coordinator_actions import UNIT, _running_unit
from .test_heat_pump_control import NOW, inp, off_heat_pump, rr
from .test_heat_pump_cycle import _cycles, _plant
from .test_integration import _entry_data


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


# a unit without a compressor frequency, setpoint 20, held for an hour
HELD = ControlMemory(
    running_since_ts=NOW - 3600, phase_since_ts=NOW - 3600, last_command_ts=NOW - 3600, last_hvac_mode="heat", last_target=20.0
)


def unit(own: float | None = 21.5, setpoint: float = 20.0, step: float | None = 1.0):
    return replace(
        heat_pump_state(compressor_hz=None, running_s=None), indoor_temp=own, target_temp=setpoint, target_temp_step=step
    )


def pushed(rooms, mem=HELD, *, now=NOW, heat_pump=None, level="normal", watts=None, rises=None, **kw):
    kw.setdefault("cheaper", True)
    found = inp(rooms, mode="active", now=now, heat_pump=heat_pump or unit(), **kw)
    return decide(replace(found, push=True, push_level=level, group_power_w=watts, rises=rises), mem)


def test_the_setpoint_follows_its_own_reading_while_the_room_is_short():
    """Seen in use: 18.4 °C in the room for a target of 20, its own reading 21.5: it stopped itself after five minutes."""
    cmd, mem = pushed([rr(temp=18.4, target=20.0)])
    assert (cmd.action, cmd.target_temp, cmd.reason) == ("adjust", 24.0, "pushed_for_the_room")  # 21.5 + 2 at most, in degrees
    assert cmd.delivers and mem.lifted  # not learned as its least speed
    # ten minutes on its reading is higher, and the setpoint goes along
    cmd, mem = pushed([rr(temp=18.7, target=20.0)], mem, now=NOW + 600, heat_pump=unit(23.0, 24.0))
    assert (cmd.action, cmd.target_temp) == ("adjust", 25.0)


def test_it_keeps_its_setpoint_as_the_room_gets_there_and_rests_once_it_is_warm():
    high = replace(HELD, last_target=26.0, push_k=0.4)
    cmd, mem = pushed([rr(temp=20.2, target=20.0)], high, heat_pump=unit(25.0, 26.0))
    assert (cmd.action, cmd.target_temp, mem.push_k) == ("none", 26.0, 0.0)  # nothing is left of the push
    cmd, mem = pushed([rr(temp=20.6, target=20.0)], mem, now=NOW + 1200, heat_pump=unit(25.0, 26.0))
    assert (cmd.target_temp, mem.resting) == (17.0, True)


def test_a_step_every_ten_minutes_and_no_beep_for_a_small_change():
    cmd, mem = pushed([rr(temp=19.9, target=20.0)], replace(HELD, last_target=22.0), heat_pump=unit(21.5, 22.0))
    assert (cmd.action, cmd.target_temp, mem.push_step_ts) == ("none", 22.0, NOW)
    cmd, mem = pushed([rr(temp=18.0, target=20.0)], mem, now=NOW + 540, heat_pump=unit(21.5, 22.0))
    assert cmd.action == "none"
    cmd, mem = pushed([rr(temp=18.0, target=20.0)], mem, now=NOW + 600, heat_pump=unit(21.5, 22.0))
    assert cmd.action == "adjust"


def test_the_coldest_room_counts():
    rooms = [rr("bad", temp=21.0, target=21.0), rr("buero", temp=18.0, target=20.0)]
    assert pushed(rooms)[0].target_temp == 24.0


def test_no_change_during_a_change_by_hand_a_defrost_or_with_an_unknown_reading():
    cold = [rr(temp=18.0, target=20.0)]
    assert pushed(cold, replace(HELD, manual_until_ts=NOW + 600))[0].plan == "hands_off"
    assert pushed(cold, defrosting=True)[0].action == "none"
    cmd, _ = pushed(cold, heat_pump=unit(None))
    assert (cmd.action, cmd.target_temp) == ("none", 20.0)


def test_the_boiler_helps_only_after_half_an_hour():
    lagging = [rr(temp=18.0, target=20.0, trend=0.1)]
    mem = HELD
    for minute in range(0, 30):
        cmd, mem = pushed(lagging, mem, now=NOW + 60 * minute, heat_pump=unit(21.5, mem.last_target))
        assert cmd.delivers, minute
    cmd, mem = pushed(lagging, mem, now=NOW + 1800, heat_pump=unit(21.5, mem.last_target))
    assert not cmd.delivers and mem.boiler_helps
    assert mem.last_target > 20.0  # and it is pushed on
    cmd, mem = pushed([rr(temp=20.0, target=20.0)], mem, now=NOW + 1860, heat_pump=unit(21.5, mem.last_target))
    assert cmd.delivers  # until every room is there
    # with no boiler to help it is pushed alone
    alone = replace(HELD, lagging_since_ts=NOW - 7200)
    assert pushed(lagging, alone, boiler=False)[0].delivers


def test_the_boiler_helps_a_room_far_below_its_target_that_rises_too_slowly():
    """Seen in a test: from 17 to 20 degrees at 0.7 K/h without the boiler, still short hours later."""

    def helped(temp, trend, target=20.0, **kw):
        mem = HELD
        for minute in (0, 10, 20, 30):
            room = rr(temp=temp, target=target, trend=trend, **kw)
            _, mem = pushed([room], mem, now=NOW + 60 * minute, heat_pump=unit(21.5, mem.last_target))
        return mem.boiler_helps

    assert helped(18.0, 0.8)  # two and a half hours to go
    assert helped(19.0, 0.8)
    assert not helped(18.0, 2.5)  # there within the hour
    assert not helped(19.2, 0.4)  # less than a degree: left to the unit
    # rising fast enough before the half hour is over, it starts over
    _, mem = pushed([rr(temp=18.0, target=20.0, trend=0.8)])
    assert mem.lagging_since_ts == NOW
    _, mem = pushed([rr(temp=18.5, target=20.0, trend=2.0)], mem, now=NOW + 1200, heat_pump=unit(21.5, mem.last_target))
    assert mem.lagging_since_ts is None
    # with the other choices only a room that barely rises counts, as before
    found = inp([rr(temp=18.0, target=20.0, trend=0.8)], mode="active", heat_pump=unit(), cheaper=True)
    assert decide(found, HELD)[1].lagging_since_ts is None


def test_the_meter_shows_a_unit_that_stopped_itself_and_half_a_degree_is_added():
    """The rule is the same for every unit: held a little further above its reading after each stop, 4 degrees at most."""
    cold, mem = [rr(temp=19.7, target=21.0)], replace(HELD, last_target=23.0, push_step_ts=NOW - 60, works_since_ts=NOW - 400)
    seen = []
    for minute in range(60):  # runs of five minutes, pauses of three: too short to be seen as standing
        watts = 500.0 if minute % 8 < 5 else 25.0
        cmd, mem = pushed(cold, mem, now=NOW + 60 * minute, heat_pump=unit(21.0, mem.last_target), watts=watts)
        seen.append(mem.push_more_k)
    assert seen == sorted(seen) and 0.5 in seen and seen[-1] <= 4.0
    assert mem.last_target == 25.0  # 21 + 4
    # the next run begins without it
    _, mem = pushed([rr(temp=21.6, target=21.0)], mem, now=NOW + 9000, heat_pump=unit(21.0, 25.0), watts=500.0)
    assert mem.resting
    cmd, mem = pushed([rr(temp=20.4, target=21.0)], mem, now=NOW + 9900, heat_pump=unit(20.0, 17.0), watts=25.0)
    assert (cmd.reason, cmd.target_temp, mem.push_more_k) == ("resumed_at_minimum", 21.0, 0.0)


def test_a_unit_that_stops_itself_with_the_room_nearly_there_rests():
    """Seen in a test: 44 minutes, stopped by itself at 20.8 for 21, and two short runs for the last bit."""
    ran = replace(HELD, last_target=29.0, stopped_ts=NOW - 59, idle_since_ts=NOW - 59)
    for short, rests in ((0.2, True), (0.3, True), (0.4, False)):
        cmd, mem = pushed([rr(temp=21.0 - short, target=21.0)], ran, heat_pump=unit(28.0, 29.0), watts=25.0)
        assert mem.resting is rests, short
        assert (cmd.target_temp == 17.0) is rests, short
    # and it starts again once the room is half a degree short
    _, mem = pushed([rr(temp=20.8, target=21.0)], ran, heat_pump=unit(28.0, 29.0), watts=25.0)
    _, mem = pushed([rr(temp=20.6, target=21.0)], mem, now=NOW + 1200, heat_pump=unit(21.0, 17.0), watts=25.0)
    assert mem.resting
    cmd, mem = pushed([rr(temp=20.5, target=21.0)], mem, now=NOW + 1260, heat_pump=unit(21.0, 17.0), watts=25.0)
    assert (cmd.reason, mem.resting) == ("resumed_at_minimum", False)
    # stopped a moment ago, its compressor not started yet, or at work: no stop of its own
    moment = replace(ran, stopped_ts=NOW - 20, idle_since_ts=NOW - 20)
    assert not pushed([rr(temp=20.8, target=21.0)], moment, heat_pump=unit(28.0, 29.0), watts=25.0)[1].resting
    waits = replace(HELD, last_target=29.0, stopped_ts=NOW - 9000, idle_since_ts=NOW - 9000)
    assert not pushed([rr(temp=20.8, target=21.0)], waits, heat_pump=unit(21.0, 29.0), watts=25.0)[1].resting
    assert not pushed([rr(temp=20.8, target=21.0)], ran, heat_pump=unit(28.0, 29.0), watts=500.0)[1].resting


def test_a_unit_taken_over_or_whose_start_was_lost_is_pushed_at_once():
    """Seen in use: the cloud lost the setpoint of a start, and the unit was set a degree below its reading."""
    taken = replace(HELD, last_target=None)
    cmd, _ = pushed([rr(temp=19.9, target=20.5)], taken, heat_pump=unit(20.5, 17.0, 0.5))
    assert (cmd.action, cmd.target_temp) == ("adjust", 21.5)
    cmd, _ = pushed([rr(temp=20.0, target=20.0)], taken, heat_pump=unit(20.5, 17.0, 0.5))
    assert cmd.target_temp == 21.0
    cmd, _ = pushed([rr(temp=20.6, target=20.0)], replace(taken, phase_since_ts=NOW - 60), heat_pump=unit(20.5, 24.0, 0.5))
    assert cmd.target_temp == 19.5  # warm already: its least speed for the rest of the minimum run


def test_how_hard_it_pushes_is_the_only_difference_between_units():
    assert push.LEVELS.keys() == set(PUSH_LEVELS) and DEFAULT_PUSH_LEVEL in push.LEVELS
    above = {k: [round(push.from_reading(short, 20.0, 0.0, True, k)[0] - 20.0, 2) for short in (0.0, 0.5, 3.0)] for k in PUSH_LEVELS}
    assert above == {"soft": [0.5, 1.0, 1.0], "normal": [0.5, 1.0, 2.0], "medium": [1.0, 1.0, 2.5], "strong": [1.5, 1.5, 3.0], "very_strong": [3.0, 3.0, 3.5]}
    assert push.from_reading(1.0, 20.0, 0.0, True, "of an older version") == push.from_reading(1.0, 20.0, 0.0, True)
    kept = ControlMemory.from_storage(replace(HELD, push_k=1.5).to_storage())
    assert kept.push_k == 1.5 and ControlMemory.from_storage({"push_k": "x"}).push_k is None


def test_a_very_strong_push_stays_three_degrees_above_the_reading_and_follows_it():
    """The long runs of 2026-10-24: 3 degrees above what the bridge shows, from 22.9 up to 28.3, 110 minutes without a stop."""
    cold = [rr(temp=19.6, target=21.0)]
    off = replace(off_heat_pump(compressor_hz=None), indoor_temp=19.6, target_temp_step=1.0)
    cmd, mem = pushed(cold, ControlMemory(), heat_pump=off, level="very_strong")
    assert (cmd.action, cmd.target_temp) == ("start", 23.0)  # seen in use: at 24 it drew 1310 W and stopped after 8 minutes
    sent, setpoint = [], 23.0
    for minute, shown in enumerate([19.6 + 0.2 * m for m in range(45)], start=1):
        shown = round(shown, 1)
        cmd, mem = pushed(cold, mem, now=NOW + 60 * minute, heat_pump=unit(shown, setpoint), level="very_strong", watts=500.0)
        if cmd.action != "none":
            sent.append(cmd.target_temp)
            setpoint = cmd.target_temp
        if minute > 3 and setpoint < 29.0:
            assert 1.5 <= setpoint - shown <= 4.0, minute
    assert sent == sorted(sent) and sent[-1] == 29.0 and len(sent) <= 9


def test_a_setpoint_too_far_above_its_reading_comes_down():
    cold, mem = [rr(temp=19.7, target=21.0)], replace(HELD, last_target=27.0, push_step_ts=NOW - 600)
    assert pushed(cold, mem, heat_pump=unit(21.9, 27.0), level="very_strong", watts=900.0)[0].target_temp == 25.0
    # up to four degrees it is held: not lowered in a run
    assert pushed(cold, mem, heat_pump=unit(23.0, 27.0), level="very_strong", watts=900.0)[0].action == "none"


def _room_and_unit(at_the_coil: bool, hours: int = 12) -> tuple[float, float, int]:
    """A room of 19 °C with a unit whose thermostat reads 1.2 degrees above it standing and 5 running, in whole degrees."""
    room, inside, gap, runs, setpoint, mode = 19.0, 20.2, 1.2, False, 17.0, "off"
    mem, commands, readings = ControlMemory(), 0, []
    for minute in range(hours * 60):
        # behind an infrared bridge the reading shows a part of the rise the unit's own thermostat measures
        reading = round(inside * 2) / 2 if at_the_coil else round(room + 0.7 * (inside - room), 1)
        shown = replace(unit(reading, setpoint), hvac_mode=mode)
        cmd, mem = pushed(
            [rr(temp=round(room, 1), target=20.5)], mem, now=NOW + 60 * minute, heat_pump=shown,
            level="normal" if at_the_coil else "very_strong",
            watts=400.0 if runs else 25.0, boiler=False,
        )
        if cmd.action != "none":
            commands, mode, setpoint = commands + 1, cmd.hvac_mode, cmd.target_temp or setpoint
        runs = mode == "heat" and (inside < setpoint + 1.0 if runs else inside <= setpoint - 0.5)
        gap += ((5.0 if runs else 1.2) - gap) / 20
        kw = max(0.7, min(3.5, 1.0 + 0.8 * (setpoint - inside))) if runs else 0.0
        room += (kw - 0.12 * (room - 9.0)) * 0.015
        inside += (room + gap - inside) / 6
        readings.append(room - 20.5)
    settled = readings[4 * 60:]
    return min(settled), max(settled), commands


@pytest.mark.parametrize("at_the_coil", [True, False])
def test_the_room_is_held_although_the_unit_measures_warmer_air(at_the_coil: bool):
    low, high, commands = _room_and_unit(at_the_coil)
    assert low > -0.5 and high < 0.6 and commands <= 35


async def test_the_option_reaches_the_control_and_moves_the_unit(hass: HomeAssistant, monkeypatch) -> None:
    seen, decided = [], heat_pump_control.decide
    monkeypatch.setattr(heat_pump_control, "decide", lambda i, mem: seen.append(i) or decided(i, mem))
    coordinator = await _running_unit(hass, "push_first")
    hass.states.async_set("climate.midea", "heat", {**UNIT, "temperature": 20, "compressor_frequency": None})
    hass.states.async_set("sensor.bath_temp", "18.0")
    hass.states.async_set("sensor.living_temp", "21.0")
    coordinator.control_memory = replace(coordinator.control_memory, last_command_ts=time.time() - 900)
    await coordinator.async_refresh()
    assert (seen[-1].push, seen[-1].push_level, seen[-1].boiler_can_help) == (True, "normal", True)
    assert coordinator.data["midea_command"].reason == "pushed_for_the_room"
    other = await _running_unit(hass, "boiler_helps")
    await other.async_refresh()
    assert not seen[-1].push


def test_each_unit_has_its_own_push_level() -> None:
    rows = [{"key": "2", "climate": "climate.two", "heat_pump_push_level": "very_strong"}, {"key": "3", "climate": "climate.three"}]
    _, units = heat_pump_layout({"midea_climate": "climate.one", "heat_pump_units": rows})
    assert [u.push_level for u in units] == ["normal", "very_strong", "normal"]


@pytest.mark.parametrize("to_rooms_target", [False, True])
async def test_a_pushed_unit_is_not_left_at_its_high_setpoint_when_the_control_lets_go(
    hass: HomeAssistant, to_rooms_target: bool
) -> None:
    """Seen in a test: setpoint 25 and its own reading 24.5, so no lift on record, stayed at 25 for a target of 20.5."""
    low = 21.0 if to_rooms_target else 17.0
    for shortfall, setpoint, mem, sent in (
        ("push_first", 25.0, {"lifted": False}, [low]),
        ("push_first", 27.0, {"lifted": True}, [low]),
        ("push_first", low, {}, []),  # as low already
        ("push_first", 17.0, {"resting": True}, []),
        ("push_first", 25.0, {"manual_until_ts": time.time() + 600}, []),
        ("boiler_helps", 25.0, {}, []),  # as before
    ):
        coordinator = await _running_unit(hass, shortfall)
        calls = async_mock_service(hass, "climate", "set_temperature")
        shown = {**UNIT, "temperature": setpoint, "current_temperature": 24.5, "compressor_frequency": None}
        hass.states.async_set("climate.midea", "heat", shown)
        coordinator.control_memory = replace(coordinator.control_memory, last_target=setpoint, **mem)
        await coordinator.async_let_go_of_heat_pump(to_rooms_target=to_rooms_target)
        assert [c.data["temperature"] for c in calls] == sent, (shortfall, setpoint, mem)


def test_a_unit_at_rest_or_off_starts_half_a_degree_below_the_target():
    """Fewer, longer runs: a multi-split at its least speed still outheats a mild day (seen in use)."""
    rests = replace(HELD, resting=True, last_target=17.0)
    for short, resumes in ((0.0, False), (0.4, False), (0.5, True)):
        _, mem = pushed([rr(temp=20.0 - short, target=20.0)], rests, heat_pump=unit(20.0, 17.0))
        assert mem.resting is not resumes, short
        cmd, _ = pushed([rr(temp=20.0 - short, target=20.0)], ControlMemory(), heat_pump=off_heat_pump())
        assert (cmd.action == "start") is resumes, short
    # while it waits, the boiler is not called for the room
    cmd, mem = pushed([rr(temp=19.6, target=20.0, trend=-0.2)], rests, now=NOW + 7200, heat_pump=unit(20.0, 17.0))
    assert cmd.delivers and mem.resting
    # a running one goes on until it is half a degree too warm
    _, mem = pushed([rr(temp=20.4, target=20.0)])
    assert not mem.resting


def test_a_run_begins_a_degree_above_its_reading_and_is_set_anew_before_it_stops_itself():
    """Seen in use: set 22 at a reading of 21.6, the compressor started only eleven minutes later, after the step to 23."""
    rests = replace(HELD, resting=True, last_target=17.0)
    cmd, mem = pushed([rr(temp=19.4, target=20.0)], rests, heat_pump=unit(21.6, 17.0))
    assert (cmd.reason, cmd.target_temp) == ("resumed_at_minimum", 23.0)
    shown = unit(23.0, 23.0)  # its reading is there already
    assert pushed([rr(temp=19.5, target=20.0)], mem, now=NOW + 120, heat_pump=shown)[0].action == "none"
    cmd, _ = pushed([rr(temp=19.5, target=20.0)], mem, now=NOW + 180, heat_pump=shown)
    assert (cmd.action, cmd.target_temp) == ("adjust", 24.0)


def test_the_minimum_run_counts_from_the_real_start_of_the_compressor():
    warm = [rr(temp=20.6, target=20.0)]
    begun = replace(HELD, phase_since_ts=NOW - 1500, last_target=22.0)
    late = replace(begun, works_since_ts=NOW - 600)
    assert not pushed(warm, late, heat_pump=unit(21.5, 22.0), watts=1200.0)[1].resting
    assert pushed(warm, replace(late, works_since_ts=NOW - 1200), heat_pump=unit(21.5, 22.0), watts=1200.0)[1].resting
    assert pushed(warm, begun, heat_pump=unit(21.5, 22.0))[1].resting  # no meter: from the command
    # another unit of the outdoor unit ran before: from its own command
    fresh = replace(begun, phase_since_ts=NOW - 300, works_since_ts=NOW - 9000)
    assert not pushed(warm, fresh, heat_pump=unit(21.5, 22.0), watts=1200.0)[1].resting


def test_a_room_not_yet_cold_enough_for_a_start_is_not_left_to_the_boiler():
    """Seen in use: 0.49 below its target a room called the boiler, half a degree starts the air conditioner. The
    boiler warmed the room and the air conditioner, the cheaper source, never ran."""
    off = off_heat_pump(compressor_hz=None)

    def source(short, **kw):
        cmd, _ = pushed([rr(temp=round(20.0 - short, 2), target=20.0)], kw.pop("mem", ControlMemory()), heat_pump=off, **kw)
        return cmd, advisor.boiler_source("midea", cmd.plan, "active", "active", cmd.delivers, cmd.starts_soon)

    for short in (0.3, 0.4, 0.49):
        cmd, by = source(short)
        assert (cmd.action, by) == ("none", "midea"), short
    cmd, by = source(0.5)
    assert (cmd.action, by) == ("start", "midea")
    # dearer than gas: the boiler heats
    cmd, by = source(0.4, cheaper=False, advice="boiler")
    assert (cmd.starts_soon, by) == (False, "boiler")
    # the pause after a stop is ten minutes: no boiler run for it
    cmd, by = source(0.8, mem=ControlMemory(stopped_since_ts=NOW - 60))
    assert (cmd.waiting, by) == ("min_off_time", "midea")
    # nor for the minutes its fan runs on after the stop
    blows = ControlMemory(stopped_since_ts=NOW - 60, last_command_ts=NOW - 60, last_hvac_mode="fan_only", fan_until_ts=NOW + 240)
    fan = replace(off, hvac_mode="fan_only")
    for kw, wanted in (({}, "midea"), ({"cheaper": False, "advice": "boiler"}, "boiler"), ({"op": "boiler_only"}, "boiler")):
        cmd, _ = pushed([rr(temp=19.2, target=20.0)], blows, heat_pump=fan, **kw)
        assert cmd.reason == "fan_run_on", kw
        assert advisor.boiler_source("midea", cmd.plan, "active", "active", cmd.delivers, cmd.starts_soon) == wanted, kw
    # held by hand it does not start by itself
    cmd, by = source(0.4, mem=ControlMemory(manual_until_ts=NOW + 600))
    assert (cmd.plan, by) == ("hands_off", "boiler")


def test_a_room_that_warms_fast_ends_the_minimum_run_early():
    """Seen in use: half a degree too warm eleven minutes after the start, a degree seven minutes later, and the
    minimum run of twenty held it on, while the other unit of the outdoor unit went on for its room anyway."""

    def rests(ran_min, over, **kw):
        mem = replace(HELD, phase_since_ts=NOW - 60 * ran_min - 120, works_since_ts=NOW - 60 * ran_min, last_target=22.0)
        _, mem = pushed([rr(temp=20.0 + over, target=20.0)], mem, heat_pump=unit(23.5, 22.0), watts=1900.0, **kw)
        return mem.resting

    assert not rests(11, 0.5)  # alone the compressor would stop: a little further
    assert not rests(11, 0.6)
    assert rests(11, 0.7)
    assert not rests(9, 0.7)
    assert rests(20, 0.5)
    mem = replace(HELD, phase_since_ts=NOW - 780, works_since_ts=NOW - 660, last_target=22.0)
    found = inp([rr(temp=20.5, target=20.0)], mode="active", now=NOW, heat_pump=unit(23.5, 22.0), cheaper=True)
    for shared in (False, True):
        now_is = replace(found, push=True, group_power_w=1900.0, compressor_shared=shared)
        assert decide(now_is, mem)[1].resting is shared
    # the compressor runs on without it: a fifth of a degree above the target, after five minutes
    for ran_min, over, rested in ((6, 0.2, True), (6, 0.1, False), (4, 0.3, False)):
        mem = replace(HELD, phase_since_ts=NOW - 60 * ran_min, works_since_ts=NOW - 9000, last_target=22.0)
        found = inp([rr(temp=20.0 + over, target=20.0)], mode="active", now=NOW, heat_pump=unit(21.5, 22.0), cheaper=True)
        now_is = replace(found, push=True, group_power_w=1900.0, compressor_shared=True)
        assert decide(now_is, mem)[1].resting is rested, (ran_min, over)


def test_a_reload_in_a_run_does_not_begin_its_minimum_run_anew():
    """Seen in use: a level saved in the options, and the warm room went on heating for ten minutes."""
    mem = replace(HELD, phase_since_ts=NOW - 900, works_since_ts=NOW - 840, last_target=22.0)
    warm = [rr(temp=20.8, target=20.0)]
    back = ControlMemory.from_storage(mem.to_storage())
    assert pushed(warm, back, heat_pump=unit(23.5, 22.0), watts=1900.0)[1].resting
    # stopped while nobody looked: forgotten
    assert pushed(warm, back, heat_pump=unit(23.5, 22.0), watts=25.0)[1].works_since_ts is None


@pytest.mark.parametrize(
    ("bath", "helps", "price", "sent"),
    [
        ("20.0", False, None, 19.0),  # its unit heats it: the radiator stays two degrees below
        ("20.8", False, None, 19.0),  # no heating along either
        ("20.0", True, None, 21.0),  # the boiler helps: the radiator is back
        ("20.0", False, 2.0, 21.0),  # gas is cheaper
    ],
)
async def test_the_radiator_of_a_room_its_unit_heats_stays_shut_until_the_boiler_helps(
    hass: HomeAssistant, monkeypatch, bath: str, helps: bool, price: float | None, sent: float
) -> None:
    """Seen in use: the boiler ran for other rooms and warmed the living room along with its air conditioner."""
    sent_targets, decided = {}, room_control.decide

    def recording(room, mode, res, *args, **kwargs):
        sent_targets[room] = res.target
        return decided(room, mode, res, *args, **kwargs)

    monkeypatch.setattr(room_control, "decide", recording)
    coordinator = await _running_unit(hass, "push_first", **({} if price is None else {"electricity_price": price}))
    if helps:
        coordinator.control_memory = replace(coordinator.control_memory, boiler_helps=True)
    hass.states.async_set("sensor.bath_temp", bath)
    hass.states.async_set("sensor.living_temp", "15.0")
    await coordinator.async_refresh()
    await coordinator.async_refresh()
    assert coordinator.data["boiler_command"].plan == "heat"
    assert sent_targets["badezimmer"] == sent
    assert coordinator.data["rooms"]["badezimmer"].target in (21.0, 21.5)  # the room's own target is what is shown


async def test_a_radiator_kept_shut_for_the_unit_gets_the_rooms_target_back_as_the_control_lets_go(hass: HomeAssistant) -> None:
    hass.states.async_set("climate.bath_bt", "heat", {"temperature": 21.0, "current_temperature": 20.0})
    bath, living = _entry_data()["rooms"]
    coordinator = await _running_unit(hass, "push_first", rooms=[{**bath, "climate_entity": "climate.bath_bt"}, living])
    coordinator.set_room_control_mode("active")
    hass.states.async_set("sensor.bath_temp", "20.0")
    await coordinator.async_refresh()
    cfg = next(r for r in coordinator.builder.rooms if r.key == "badezimmer")
    own = coordinator.own_target("badezimmer")
    mem = coordinator.room_ctrl_memory["badezimmer"]
    assert (mem.last_sent_target, mem.sent_extra_k) == (own - 2.0, -2.0)
    # a click up on the knob is a wish above the room's own target
    assert room_control.without_extra(mem.last_sent_target + 0.5, replace(mem, confirmed=True)) == own + 0.5
    hass.states.async_set(cfg.climate_entity, "heat", {"temperature": own - 2.0, "min_temp": 5, "max_temp": 30})
    for back in (
        lambda: coordinator.async_let_go_of_heat_pump(),
        lambda: _switched_off(hass, coordinator),
    ):
        coordinator.room_ctrl_memory["badezimmer"] = mem
        calls = async_mock_service(hass, "climate", "set_temperature")
        await back()
        assert [c.data["temperature"] for c in calls if c.data["entity_id"] == cfg.climate_entity] == [own]


async def _switched_off(hass: HomeAssistant, coordinator) -> None:
    coordinator.set_room_control_mode("off")
    await hass.async_block_till_done()


@pytest.mark.parametrize(("mode", "lit"), [("auto", False), ("boiler_only", True)])
async def test_the_boiler_is_not_lit_while_the_fan_runs_on_and_the_unit_heats_again_after_it(
    hass: HomeAssistant, freezer, mode: str, lit: bool
) -> None:
    """Seen in a test: in fan only the unit was "not ready to heat", and the boiler ran for its rooms, whose radiators
    were kept shut."""
    plant = await _plant(hass, {"bath": (19.9, "1"), "living": (21.5, None)}, options={"heat_pump_shortfall": "push_first"})
    coordinator = plant.coordinator
    coordinator.set_boiler_control_mode("active")
    await _cycles(plant, freezer, 3)
    assert hass.states.get("climate.midea").state == "heat"
    coordinator.set_mode("off")
    await _cycles(plant, freezer, 1)
    assert hass.states.get("climate.midea").state == "fan_only"
    coordinator.set_mode(mode)
    seen = []
    for _ in range(16):
        await _cycles(plant, freezer, 1)
        seen.append((coordinator.data["midea_command"].reason, coordinator.data["boiler_command"].reason))
    assert "fan_run_on" in {reason for reason, _ in seen}
    assert any(boiler == "room_demand" for _, boiler in seen) is lit
    assert hass.states.get("climate.midea").state == ("off" if lit else "heat")


# ------------------------------------------------------------------ how fast a room rises counts from the beginning of the run


def _office(minute: int, *, slope: float, sensor: int | None = None) -> tuple[tuple[float, float], ...]:
    """A room that cooled at 0.4 K/h until its run began at NOW, then rose `slope` K/h; seen every minute through its sensor.

    `sensor`: one that speaks every half hour or once it is more than 0.3 degrees off, last so many minutes before the run."""
    points, said, said_at = [], None, 0
    for m in range(-90, minute + 1):
        value = 19.3 - 0.4 * m / 60 if m < 0 else 19.3 + slope * m / 60
        if sensor is not None and m != -sensor and said is not None and m - said_at < 30 and abs(value - said) <= 0.3:
            value = said
        elif sensor is not None:
            said, said_at = round(value, 2), m
            value = said
        points.append((NOW + 60 * m, value))
    return tuple(points)


def _helped_at(slope: float, *, target: float = 20.0, sensor: int | None = None, until: int = 90) -> int | None:
    """The minute of the run in which the boiler begins to help."""
    mem = replace(HELD, running_since_ts=NOW, phase_since_ts=NOW)
    for minute in range(until):
        now, history = NOW + 60 * minute, _office(minute, slope=slope, sensor=sensor)
        room = rr(temp=round(history[-1][1], 2), target=target, trend=trend_k_per_h(history, now))
        rises = {room.key: push.rise_since(history, NOW, now)}
        _, mem = pushed([room], mem, now=now, heat_pump=unit(21.5, mem.last_target), rises=rises)
        if mem.boiler_helps:
            return minute
    return None


def test_a_room_that_had_cooled_down_is_judged_since_its_run_began():
    """Seen in use: 17 to 20 degrees, 0.28 up in half an hour, and the boiler came since the 90 minutes still fell."""
    assert trend_k_per_h(_office(30, slope=0.56), NOW + 1800) < 0.0
    assert _helped_at(0.56) is None
    # one its unit does not get up is helped after half an hour, as before
    assert _helped_at(0.1) == 30
    assert _helped_at(-0.1) == 30
    # and so is one far below its target that needs longer than an hour
    assert _helped_at(0.7, target=22.0) == 30


@pytest.mark.parametrize("sensor", [None, 0, 5, 10, 17, 24, 29])
def test_a_room_that_rises_fast_enough_is_left_to_its_unit_whatever_its_sensor(sensor):
    for slope in (0.4, 0.56, 1.0):
        assert _helped_at(slope, sensor=sensor) is None, slope


@pytest.mark.parametrize("sensor", [0, 5, 10, 17, 24, 29])
def test_a_slow_sensor_does_not_keep_the_boiler_from_a_room_that_lags(sensor):
    assert 30 <= _helped_at(0.1, sensor=sensor) <= 60
    assert 30 <= _helped_at(0.7, target=21.3, sensor=sensor) <= 60


def test_a_sensor_that_says_nothing_new_is_waited_for_an_hour_at_most():
    flat = tuple((NOW + 60 * m, 19.3) for m in range(-90, 61))
    assert push.rise_since(flat[:-1], NOW, NOW + 59 * 60) is None
    assert push.rise_since(flat, NOW, NOW + 3600) == 0.0


def test_the_rise_of_a_run_is_not_known_too_early_or_without_a_run():
    history = _office(24, slope=0.6)
    assert push.rise_since(history, NOW, NOW + 24 * 60) is None
    assert push.rise_since(history, None, NOW + 24 * 60) is None
    assert push.rise_since((), NOW, NOW + 7200) is None
    assert push.rise_since(_office(80, slope=0.6), NOW, NOW + 80 * 60) == pytest.approx(0.6)


async def test_the_coordinator_hands_over_the_rise_since_the_run_began(hass: HomeAssistant, freezer) -> None:
    coordinator = await _running_unit(hass, "push_first")
    unit_ = coordinator.heat_pump_units[0]
    snapshot = coordinator.data["snapshot"]
    key = next(iter(snapshot.rooms))
    now = time.time()
    history = tuple((now - 60 * m, 20.0 - m / 60) for m in range(40, -1, -1))
    rooms = {**snapshot.rooms, key: replace(snapshot.rooms[key], temperature_history=history)}
    snapshot = replace(snapshot, rooms=rooms)
    unit_.memory = replace(unit_.memory, running_since_ts=now - 9000, phase_since_ts=now - 2400, resting=False)
    assert coordinator._rises_in_run(unit_, snapshot, [key], now)[key] == pytest.approx(1.0)
    unit_.memory = replace(unit_.memory, resting=True)
    assert coordinator._rises_in_run(unit_, snapshot, [key], now) == {key: None}


def _looks(mem: ControlMemory, temp: float, watts: list[float | None], begun: float = NOW) -> ControlMemory:
    """One look a minute at a unit in its run, its room at `temp` for a target of 20."""
    for minute, draw in enumerate(watts):
        _, mem = pushed([rr(temp=temp, target=20.0)], mem, now=begun + minute * 60, heat_pump=unit(22.0, 24.0), watts=draw)
    return mem


RUNNING = replace(HELD, last_target=24.0, works_since_ts=NOW - 900, stopped_ts=NOW - 1000)  # running again after a short try


def test_a_meter_that_drops_out_for_a_moment_is_no_stop():
    """Seen in use: a unit that ran at 530 W with its room 0.28 short was sent to rest, its meter silent for 86 seconds."""
    mem = _looks(RUNNING, 19.72, [500.0, None, None, 500.0])
    assert not mem.resting and mem.works_since_ts == NOW - 900
    assert _looks(RUNNING, 19.72, [500.0, 20.0, 20.0]).resting  # a low reading is one


def test_a_meter_gone_for_longer_is_as_none():
    mem = _looks(RUNNING, 19.72, [500.0] + [None] * 8)
    assert (mem.works_since_ts, mem.idle_since_ts, mem.stopped_ts, mem.resting) == (None, None, None, False)
    assert _looks(mem, 20.6, [None], NOW + 1500).resting  # the minimum run counts from its start command then
