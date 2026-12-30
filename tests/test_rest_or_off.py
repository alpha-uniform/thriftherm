"""Preview "switch off instead of resting when the pause will be long" (#17): the forecast, what is learned from the
meter of an outdoor unit, the decision in the rest, and the whole through the coordinator."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from homeassistant.core import HomeAssistant

from custom_components.thriftherm import persistence
from custom_components.thriftherm.const import STORAGE_KEY
from custom_components.thriftherm.diagnostics import async_get_config_entry_diagnostics
from custom_components.thriftherm.engines import heat_pump_cooling, rest_or_off
from custom_components.thriftherm.engines.heat_pump_control import ControlMemory, decide
from custom_components.thriftherm.engines.rest_or_off import GroupMeter, RestOrOff, Rise, RoomOutlook
from custom_components.thriftherm.engines.room import parse_schedule

from .conftest import heat_pump_state, room_config, room_state
from .test_heat_pump_control import NOW, PARAMS, PAST_MIN_RUN, inp, off_heat_pump, rr
from .test_heat_pump_cooling import cin
from .test_heat_pump_cycle import DEAR, UNIT, _plant, _unit


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


# ------------------------------------------------------------------ forecast
def _room(**kw) -> RoomOutlook:
    values = {"temperature": 21.0, "resume_at": 17.0, "cool_k": 0.02, "outdoor": 1.0, "heat_rate_k_h": 0.5}
    return RoomOutlook(**{**values, **kw})


def test_the_pause_lasts_until_the_first_room_has_cooled_down() -> None:
    # 0.02 per hour at 20 K to outdoors: 0.4 K/h, 4 K to go
    assert rest_or_off.pause_h([_room()]) == pytest.approx(10.0)
    assert rest_or_off.pause_h([_room(), _room(resume_at=20.0)]) == pytest.approx(2.5)


def test_a_room_at_its_resume_temperature_gives_no_pause_and_one_that_cannot_cool_the_longest() -> None:
    assert rest_or_off.pause_h([_room(temperature=17.0)]) == 0.0
    assert rest_or_off.pause_h([_room(outdoor=25.0)]) == rest_or_off.PAUSE_MAX_H


def test_the_schedule_ends_the_pause_before_the_room_has_cooled() -> None:
    # comfort 21 in 8 h: heating starts margin and the way up (at the pace of a preheat) before it, the room cooled by then
    pause = rest_or_off.pause_h([_room(rises=(Rise(8 * 3600.0, 21.0),), margin_s=1800.0)])
    assert pause == pytest.approx(7.5 / (1 + 0.4 / 0.5))
    # no longer than the longest preheat of the room
    assert rest_or_off.pause_h(
        [_room(rises=(Rise(8 * 3600.0, 21.0),), margin_s=1800.0, lead_max_s=3600.0)]
    ) == pytest.approx(7.0)
    assert rest_or_off.pause_h([_room(rises=(Rise(600.0, 21.0),), margin_s=1800.0)]) == 0.0


def test_a_room_that_has_cooled_to_its_resume_temperature_needs_the_full_way_up() -> None:
    room = _room(temperature=18.0, resume_at=17.0, cool_k=0.1, rises=(Rise(10 * 3600.0, 21.0),))
    assert rest_or_off.pause_h([room]) == pytest.approx(1.0 / 1.7)


@pytest.mark.parametrize("missing", [{"cool_k": None}, {"outdoor": None}, {"temperature": None}])
def test_without_data_for_one_room_there_is_no_forecast(missing) -> None:
    assert rest_or_off.pause_h([_room(), _room(**missing)]) is None


def test_no_room_or_one_without_outlook_is_no_forecast() -> None:
    assert rest_or_off.pause_h([]) is None
    assert rest_or_off.pause_h([_room(), None]) is None


# ------------------------------------------------------------------ verdict
def _verdict(pause: float | None, draw: float = 10.0, cost: float = 80.0) -> RestOrOff:
    return RestOrOff(pause, draw, "default", cost, "default")


def test_off_only_when_resting_costs_more_than_a_start_and_a_fifth() -> None:
    assert _verdict(9.6).verdict == "rest"
    assert _verdict(9.7).verdict == "off"
    assert _verdict(None).verdict == "no_forecast"
    assert _verdict(48.0, draw=0.0).verdict == "rest"


# ------------------------------------------------------------------ the decision
RESTING = replace(PAST_MIN_RUN, resting=True, last_target=17.0)
AT_FLOOR = replace(heat_pump_state(), target_temp=17.0, compressor_hz=0.0)


def _decide(forecast, *, mem=RESTING, rooms=None, **kw):
    kw.setdefault("mode", "active")
    kw.setdefault("heat_pump", AT_FLOOR)
    given = replace(inp(rooms or [rr(temp=21.6)], **kw), rest_or_off=forecast)
    return decide(given, mem)


def test_a_long_pause_switches_a_resting_unit_off_with_the_fan_run_on_of_any_stop() -> None:
    command, mem = _decide(_verdict(12.0))
    assert (command.action, command.reason, command.hvac_mode) == ("stop", "off_long_pause", "fan_only")
    assert (mem.resting, mem.running_since_ts, mem.stopped_since_ts) == (False, None, NOW)


@pytest.mark.parametrize(
    "kw",
    [
        {"forecast": _verdict(9.0)},
        {"forecast": _verdict(None)},
        {"forecast": None},
        {"forecast": _verdict(12.0), "mode": "shadow"},
        {"forecast": _verdict(12.0), "defrosting": True},
        {"forecast": _verdict(12.0), "mem": replace(RESTING, defrost_until_ts=NOW + 60)},
        {"forecast": _verdict(12.0), "rooms": [rr(temp=21.6, drying=True)]},
        {"forecast": _verdict(12.0), "rooms": [rr(temp=23.0, drying=True)]},  # at its ceiling, still being dried
    ],
)
def test_otherwise_it_rests_on(kw) -> None:
    command, _ = _decide(kw.pop("forecast"), **kw)
    assert command.action != "stop" and command.reason != "off_long_pause"


def test_a_quick_heat_up_and_a_room_that_calls_go_before_the_forecast() -> None:
    command, _ = _decide(_verdict(12.0), rooms=[rr(temp=19.0, boost=True)])
    assert command.reason == "quick_heat_up"
    command, _ = _decide(_verdict(12.0), rooms=[rr(temp=20.8)])
    assert command.reason == "resumed_at_minimum"


def test_the_rest_is_entered_as_before_whatever_the_forecast() -> None:
    command, mem = _decide(_verdict(48.0), mem=PAST_MIN_RUN, heat_pump=replace(heat_pump_state(), target_temp=21.0))
    assert command.reason == "rooms_warm_compressor_rests" and mem.resting


# ------------------------------------------------------------------ learning
def _feed(meter: GroupMeter, start: float, minutes: int, watts: float | None, modes: dict, **kw) -> float:
    for minute in range(minutes):
        meter.observe(start + minute * 60.0, watts, modes, **kw)
    return start + minutes * 60.0


def test_the_rest_draw_is_learned_from_the_meter_while_all_rest_or_all_are_off() -> None:
    meter = GroupMeter("sensor.m")
    two_rest, two_off = {"1": "resting", "2": "resting"}, {"1": "off", "2": "off"}
    one_runs = {"1": "running", "2": "resting"}
    ts = _feed(meter, 0.0, 5, 400.0, one_runs)
    ts = _feed(meter, ts, 39, 34.0, two_rest)  # the first ten minutes are not steady yet
    assert meter.rest_extra_w(2) is None and len(meter.rest) == 29
    ts = _feed(meter, ts, 45, 10.0, two_off)
    assert meter.rest_extra_w(2) is None  # 29 samples of the rest only
    ts = _feed(meter, ts, 5, 400.0, one_runs)
    ts = _feed(meter, ts, 12, 34.0, two_rest)
    assert meter.rest_extra_w(2) == pytest.approx(12.0)
    assert rest_or_off.rest_draw(None, meter, 2) == (12.0, "learned")
    assert rest_or_off.rest_draw(25.0, meter, 2) == (25.0, "manual")
    assert rest_or_off.rest_draw(None, None, 2) == (10.0, "default")


def test_a_rest_before_the_first_compressor_run_is_not_learned_from() -> None:
    """A unit switched on draws less until its compressor has run once: only the rests after a run are what a pause
    costs (#17: about 10 W before, 21 to 35 W in every pause after)."""
    meter = GroupMeter("sensor.m")
    rest, off = {"1": "resting"}, {"1": "off"}
    ts = _feed(meter, 0.0, 45, 8.0, off)
    ts = _feed(meter, ts, 45, 10.0, rest)  # switched on, the compressor has not run yet
    assert not meter.rest
    ts = _feed(meter, ts, 10, 420.0, {"1": "running"})
    ts = _feed(meter, ts, 45, 28.0, rest)
    assert set(meter.rest) == {28.0} and meter.rest_extra_w(1) == pytest.approx(20.0)
    ts = _feed(meter, ts, 20, 8.0, off)  # off in between: the next rest waits for a run again
    ts = _feed(meter, ts, 45, 10.0, rest)
    assert set(meter.rest) == {28.0}
    ts = _feed(meter, ts + 1800.0, 45, 10.0, rest)  # after a gap nothing is known of a run
    assert set(meter.rest) == {28.0}


def test_a_compressor_that_shows_its_frequency_counts_as_a_run_too() -> None:
    meter = GroupMeter("sensor.m")
    rest = {"1": "resting"}
    ts = _feed(meter, 0.0, 5, 60.0, rest, compressor=True)  # a small unit, below what the meter alone tells a run by
    _feed(meter, ts, 45, 30.0, rest)
    assert set(meter.rest) == {30.0}


def test_rests_stored_before_they_waited_for_a_run_are_dropped() -> None:
    """Up to 0.10.0 both levels went into one median: those samples are not kept."""
    old = {"meter": "sensor.m", "rest": [10.0] * 40, "off": [8.0] * 40, "start": [90.0], "resume": [40.0]}
    back = GroupMeter.from_storage(old, "sensor.m")
    assert not back.rest and len(back.off) == 40 and list(back.start) == [90.0]
    meter = GroupMeter("sensor.m")
    ts = _feed(meter, 0.0, 10, 420.0, {"1": "running"})
    _feed(meter, ts, 45, 28.0, {"1": "resting"})
    again = GroupMeter.from_storage(json.loads(json.dumps(meter.to_storage())), "sensor.m")
    assert list(again.rest) == list(meter.rest) and again.rest


def test_only_steady_samples_count() -> None:
    meter = GroupMeter("sensor.m")
    rest = {"1": "resting"}
    _feed(meter, -1800.0, 30, 30.0, {"1": "running"})
    _feed(meter, 0.0, 30, 30.0, rest, defrost=True)
    _feed(meter, 1800.0, 30, None, rest)
    _feed(meter, 3600.0, 30, 30.0, rest, compressor=True)
    _feed(meter, 7200.0, 30, 30.0, {"1": "other"})
    assert not meter.rest and not meter.off and not meter.learned()


def test_only_the_last_sixty_samples_count() -> None:
    meter = GroupMeter("sensor.m")
    ts = _feed(meter, 0.0, 80, 100.0, {"1": "off"})
    _feed(meter, ts, 60, 5.0, {"1": "off"})
    assert len(meter.off) == 60 and set(meter.off) == {5.0}


def _run_from(meter: GroupMeter, ts: float, before: str, watts: float, others: dict | None = None) -> float:
    """Ten minutes before, then 25 minutes running at `watts`."""
    ts = _feed(meter, ts, 10, 8.0, {"1": before, **(others or {})})
    return _feed(meter, ts, 25, watts, {"1": "running", **(others or {})})


def test_the_start_cost_is_what_a_start_takes_more_than_a_resume_in_its_first_twenty_minutes() -> None:
    meter, ts = GroupMeter("sensor.m"), 0.0
    for _ in range(2):
        ts = _run_from(meter, ts, "off", 600.0)
        ts = _run_from(meter, ts, "resting", 300.0)
    assert rest_or_off.start_cost(meter) == (80.0, "default")
    ts = _run_from(meter, ts, "off", 600.0)
    ts = _run_from(meter, ts, "resting", 300.0)
    assert rest_or_off.start_cost(meter) == (pytest.approx(100.0), "learned")  # 200 Wh less 100 Wh


def test_the_start_cost_is_never_below_ten_watt_hours() -> None:
    meter, ts = GroupMeter("sensor.m"), 0.0
    for _ in range(3):
        ts = _run_from(meter, ts, "off", 300.0)
        ts = _run_from(meter, ts, "resting", 400.0)
    assert rest_or_off.start_cost(meter) == (10.0, "learned")


def test_a_window_with_a_second_unit_running_or_a_run_cut_short_does_not_count() -> None:
    meter = GroupMeter("sensor.m")
    ts = _run_from(meter, 0.0, "off", 600.0, {"2": "running"})
    ts = _feed(meter, ts, 10, 8.0, {"1": "off"})
    ts = _feed(meter, ts, 15, 600.0, {"1": "running"})
    _feed(meter, ts, 30, 8.0, {"1": "off"})
    assert not meter.start and not meter.resume


def test_what_was_learned_is_stored_and_dropped_with_another_meter() -> None:
    meter = GroupMeter("sensor.m")
    assert not meter.learned()
    ts = _run_from(meter, 0.0, "off", 600.0)
    _feed(meter, ts, 45, 8.0, {"1": "off"})
    data = json.loads(json.dumps(meter.to_storage()))
    back = GroupMeter.from_storage(data, "sensor.m")
    assert (list(back.off), list(back.start)) == (list(meter.off), list(meter.start))
    assert not GroupMeter.from_storage(data, "sensor.other").learned()
    damaged = GroupMeter.from_storage({"meter": "sensor.m", "off": ["x", None, -3, 7.0], "rest": "no"}, "sensor.m")
    assert list(damaged.off) == [7.0] and not damaged.rest


# ------------------------------------------------------------------ through the coordinator
EVENING = datetime(2026, 1, 14, 21, 0, tzinfo=UTC)
NIGHT = {"schedule_weekday": "06:00-22:00", "schedule_weekend": "06:00-22:00"}
METER = "sensor.second_meter"


async def _house(hass: HomeAssistant, freezer, options: dict, units=(), groups=(), rooms=None):
    """Every unit resting at its floor in the evening, its rooms warm."""
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to(EVENING)
    rooms = rooms or {"bed": (21.6, "1")}
    hass.states.async_set("sensor.outdoor", "4")
    plant = await _plant(
        hass, rooms, units=units, groups=groups, options={"outdoor_temp_sensors": ["sensor.outdoor"], **options}
    )
    coordinator = plant.coordinator
    coordinator.builder.rooms = tuple(
        replace(r, schedule_weekday=_windows(), schedule_weekend=_windows()) for r in coordinator.builder.rooms
    )
    for key in rooms:
        coordinator.cool_rates.rates[key] = [0.02]
    ago = EVENING.timestamp() - 7200
    for unit in coordinator.heat_pump_units:
        unit.memory = ControlMemory(
            running_since_ts=ago, phase_since_ts=ago, last_command_ts=ago, last_hvac_mode="heat", last_target=17.0, resting=True,
            stopped_since_ts=None,
        )
        hass.states.async_set(unit.cfg.climate, "heat", {**UNIT, "temperature": 17.0, "fan_mode": "auto"})
    return plant


def _windows():
    return parse_schedule(NIGHT["schedule_weekday"])


async def _minutes(plant, freezer, minutes: int, temperatures: dict, step: int = 1) -> None:
    for _ in range(0, minutes, step):
        for key, value in temperatures.items():
            plant.hass.states.async_set(f"sensor.room_{key}_temp", str(value), force_update=True)
        plant.hass.states.async_set("sensor.outdoor", "4", force_update=True)
        await plant.coordinator.async_refresh()
        await plant.hass.async_block_till_done()
        freezer.tick(timedelta(minutes=step))


def _commands(plant) -> list[tuple[str, str, str]]:
    return [(e.get("unit", "1"), e["action"], e["reason"]) for e in plant.coordinator.plan_log.command_log]


async def test_without_the_preview_the_night_is_rested_through_and_nothing_new_is_shown(
    hass: HomeAssistant, freezer, hass_storage
) -> None:
    plant = await _house(hass, freezer, {"heat_pump_rest_draw_w": 50.0, "midea_power": METER})
    hass.states.async_set(METER, "20")
    await _minutes(plant, freezer, 90, {"bed": 21.6})
    assert [c for c in _commands(plant) if c[1] == "stop"] == []
    assert hass.states.get("climate.midea").state == "heat"
    assert "rest_or_off" not in hass.states.get("sensor.thriftherm_heat_pump_command").attributes
    await plant.coordinator.async_save_store(force=True)
    assert "rest_or_off" not in hass_storage[f"{STORAGE_KEY}.{plant.entry.entry_id}"]["data"]
    report = await async_get_config_entry_diagnostics(hass, plant.entry)
    assert "rest_or_off" not in report


async def test_with_the_preview_a_long_night_setback_stops_once_and_the_morning_starts_as_ever(
    hass: HomeAssistant, freezer
) -> None:
    plant = await _house(hass, freezer, {"heat_pump_off_by_forecast": True, "heat_pump_rest_draw_w": 50.0})
    await _minutes(plant, freezer, 55, {"bed": 21.6})  # comfort until 22:00: a short pause, it rests
    command = hass.states.get("sensor.thriftherm_heat_pump_command")
    assert command.attributes["rest_or_off"]["verdict"] == "rest"
    assert [c for c in _commands(plant) if c[1] == "stop"] == []

    await _minutes(plant, freezer, 10, {"bed": 21.6})  # the setback: hours until the room calls again
    stops = [c for c in _commands(plant) if c[1] == "stop"]
    assert stops == [("1", "stop", "off_long_pause")]
    shown = plant.coordinator.data["midea_command"]
    assert shown.reason != "rooms_warm_compressor_rests"
    reasons = plant.coordinator.data["reason_texts"]
    assert any(t.startswith("Long pause: off instead of resting (about ") for t in reasons), reasons

    await _minutes(plant, freezer, 120, {"bed": 20.5})
    assert hass.states.get("climate.midea").state == "off"
    # shown for as long as it is off for that
    assert plant.coordinator.data["midea_command"].reason == "off_long_pause"
    assert any(t.startswith("Long pause") for t in plant.coordinator.data["reason_texts"])
    assert len([c for c in _commands(plant) if c[1] == "stop"]) == 1  # out of a long rest: off at once, no run-on

    freezer.move_to(EVENING + timedelta(hours=9, minutes=1))
    await _minutes(plant, freezer, 3, {"bed": 19.0})
    assert [c[1] for c in _commands(plant)][-1] in ("start", "adjust")
    assert [c for c in _commands(plant) if c[1] == "start"]
    assert hass.states.get("climate.midea").state == "heat"


async def test_without_a_learned_cool_down_there_is_no_forecast_and_it_rests(hass: HomeAssistant, freezer) -> None:
    plant = await _house(hass, freezer, {"heat_pump_off_by_forecast": True, "heat_pump_rest_draw_w": 200.0})
    plant.coordinator.cool_rates.rates.clear()
    await _minutes(plant, freezer, 90, {"bed": 21.6})
    attrs = hass.states.get("sensor.thriftherm_heat_pump_command").attributes["rest_or_off"]
    assert attrs == {
        "pause_h": None, "rest_draw_w": 200.0, "rest_basis": "manual", "start_cost_wh": 80.0, "start_basis": "default",
        "verdict": "no_forecast",
    }
    assert [c for c in _commands(plant) if c[1] == "stop"] == []


async def test_a_further_unit_learns_from_its_group_meter_and_is_switched_off_by_it(
    hass: HomeAssistant, freezer, hass_storage
) -> None:
    hass.states.async_set(METER, "40")
    rooms = {"bed": (21.6, "1"), "bath": (21.6, "3")}
    plant = await _house(
        hass, freezer, {"heat_pump_off_by_forecast": True}, units=[_unit("3", group="2", name="Kitchen")],
        groups=[{**DEAR, "midea_power": METER, "heat_pump_cop_correction_pct": 0}], rooms=rooms,
    )
    coordinator = plant.coordinator
    meter = coordinator.heat_pump_groups[1].meter
    meter.off.extend([8.0] * 40)
    for entity in (METER, "sensor.midea_power"):  # the compressors run first: only the rests after a run are learned from
        hass.states.async_set(entity, "400")
    await _minutes(plant, freezer, 2, {"bed": 21.6, "bath": 21.6})
    hass.states.async_set(METER, "40")
    hass.states.async_set("sensor.midea_power", "12.5")
    await _minutes(plant, freezer, 45, {"bed": 21.6, "bath": 21.6})
    assert len(meter.rest) >= 30
    attrs = hass.states.get("sensor.thriftherm_heat_pump_3_command").attributes["rest_or_off"]
    assert (attrs["rest_draw_w"], attrs["rest_basis"]) == (32.0, "learned")
    assert hass.states.get("sensor.thriftherm_heat_pump_command").attributes["rest_or_off"]["rest_basis"] == "default"

    await coordinator.async_save_store(force=True)
    saved = hass_storage[f"{STORAGE_KEY}.{plant.entry.entry_id}"]["data"]
    assert set(saved["rest_or_off"]) == {"1", "2"}  # a meter each
    persistence.restore(coordinator, json.loads(json.dumps(saved)))
    assert list(coordinator.heat_pump_groups[1].meter.rest) == saved["rest_or_off"]["2"]["rest"]
    report = await async_get_config_entry_diagnostics(hass, plant.entry)
    assert report["rest_or_off"]["2"]["rest_w"] == 40.0 and report["rest_or_off"]["2"]["off_w"] == 8.0

    await _minutes(plant, freezer, 40, {"bed": 21.6, "bath": 21.6})
    assert ("3", "stop", "off_long_pause") in _commands(plant)

    await coordinator.async_reset_learning(["heat_pump"])
    assert not coordinator.heat_pump_groups[1].meter.learned()


# ------------------------------------------------------------------ comfort without a gap
def _rises(windows: str, now: datetime) -> list[float]:
    """Hours from `now` to each rise the forecast of a room with these comfort windows looks at."""
    cfg = replace(room_config("bed"), schedule_weekday=parse_schedule(windows), schedule_weekend=parse_schedule(windows))
    found = rest_or_off.outlook(rr("bed", temp=21.6), room_state(cfg), now, "auto", None, PARAMS, -0.2, 0.02, 4.0)
    return [rise.in_s / 3600.0 for rise in found.rises]


@pytest.mark.parametrize(
    ("windows", "hour", "rises"),
    [
        ("00:00-23:59", 21, []),  # comfort for good: nothing rises at midnight
        ("06:00-12:00,12:00-22:00", 8, [22.0]),  # one block: the next rise is tomorrow's, not at noon
        ("06:00-22:00", 21, [9.0]),
        ("06:00-22:00", 23, [7.0]),
    ],
)
def test_a_comfort_window_that_follows_without_a_gap_is_no_rise(windows, hour, rises) -> None:
    assert _rises(windows, datetime(2026, 1, 14, hour, 0, tzinfo=UTC)) == pytest.approx(rises)


# ------------------------------------------------------------------ multi-split: what counts as a start and a resume
def _window_from(before: dict, after: dict) -> GroupMeter:
    meter = GroupMeter("sensor.m")
    _feed(meter, _feed(meter, 0.0, 10, 20.0, before), 25, 20.0, after)
    return meter


def test_a_unit_starting_while_another_rests_is_no_start_from_off() -> None:
    meter = _window_from({"1": "resting", "3": "off"}, {"1": "resting", "3": "running"})
    assert not meter.start and not meter.resume


def test_a_start_needs_every_unit_off_and_a_resume_the_running_unit_resting() -> None:
    assert len(_window_from({"1": "off", "3": "off"}, {"1": "off", "3": "running"}).start) == 1
    meter = _window_from({"1": "resting", "3": "off"}, {"1": "running", "3": "off"})
    assert len(meter.resume) == 1 and not meter.start


# ------------------------------------------------------------------ only runs of its own are learned from
async def test_a_run_started_by_hand_is_not_learned_from(hass: HomeAssistant, freezer) -> None:
    hass.states.async_set(METER, "8")
    plant = await _house(hass, freezer, {"heat_pump_off_by_forecast": True, "midea_power": METER})
    coordinator = plant.coordinator
    unit = coordinator.heat_pump_units[0]
    ago = EVENING.timestamp() - 7200
    unit.memory = ControlMemory(last_command_ts=ago, last_hvac_mode="off", stopped_since_ts=ago)
    hass.states.async_set(unit.cfg.climate, "off", {**UNIT, "temperature": 17.0})

    async def minutes(count: int, watts: str) -> None:
        for _ in range(count):
            hass.states.async_set(METER, watts, force_update=True)
            await _minutes(plant, freezer, 1, {"bed": 21.6})

    await minutes(15, "8")
    hass.states.async_set(unit.cfg.climate, "heat", {**UNIT, "temperature": 26.0})
    await minutes(25, "900")
    assert coordinator.data["midea_command"].reason == "manual_takeover"
    meter = coordinator.heat_pump_groups[0].meter
    assert not meter.start and not meter.resume


# ------------------------------------------------------------------ the text ends with a hand
PAUSED = ControlMemory(off_for_pause=True, stopped_since_ts=NOW - 7200, last_command_ts=NOW - 7200, last_hvac_mode="off")


@pytest.mark.parametrize(
    "heat_pump",
    [
        heat_pump_state(),  # switched on by hand
        off_heat_pump(hvac_mode="dry"),
    ],
)
def test_after_a_hand_on_the_unit_it_is_no_longer_off_for_the_pause(heat_pump) -> None:
    _, mem = _decide(_verdict(12.0), mem=PAUSED, heat_pump=heat_pump)
    assert not mem.off_for_pause


def test_a_unit_taken_over_or_let_go_is_no_longer_off_for_the_pause() -> None:
    taken = replace(PAUSED, last_hvac_mode=None, last_command_ts=None)  # found heating without a run on record
    _, mem = _decide(_verdict(None), mem=taken, heat_pump=heat_pump_state())
    assert mem.running_since_ts == NOW and not mem.off_for_pause
    _, mem = _decide(_verdict(None), mem=PAUSED, heat_pump=off_heat_pump(), mode="off")
    assert not mem.off_for_pause


def test_a_unit_that_stays_off_or_drops_out_keeps_saying_so() -> None:
    command, mem = _decide(_verdict(12.0), mem=PAUSED, heat_pump=off_heat_pump(), rooms=[rr(temp=21.6)])
    assert command.reason == "off_long_pause" and mem.off_for_pause
    _, mem = _decide(_verdict(12.0), mem=PAUSED, heat_pump=off_heat_pump(available=False))
    assert mem.off_for_pause


def test_the_cooling_season_forgets_it() -> None:
    _, mem = heat_pump_cooling.decide(cin([]), PAUSED)
    assert not mem.off_for_pause
