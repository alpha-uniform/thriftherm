"""The snapshot with further indoor units: each one's own reading state, and no compressor frequency in a shared group."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.thriftherm.adapters.inputs import SnapshotBuilder
from custom_components.thriftherm.const import (
    CONF_HEAT_PUMP_GROUPS,
    CONF_HEAT_PUMP_MIN_OUTDOOR_TEMP,
    CONF_HEAT_PUMP_UNITS,
    CONF_ROOM_HEAT_PUMP_UNIT,
)
from custom_components.thriftherm.models import SettingChange

from .test_integration import _entry_data, _set_states

START = datetime(2026, 1, 15, 12, 0, tzinfo=dt_util.UTC)
RUNNING = {"temperature": 22, "indoor_temperature": 21, "outdoor_temperature": 4.0, "compressor_frequency": 40,
           "indoor_fan_speed": 500, "realtime_power": 300.0, "error_code": 0, "hvac_modes": ["off", "heat"]}


def _config(units=(), groups=()) -> dict:
    config = _entry_data()
    config[CONF_HEAT_PUMP_UNITS] = list(units)
    config[CONF_HEAT_PUMP_GROUPS] = list(groups)
    return config


def _build(builder: SnapshotBuilder, **kwargs):
    return builder.build("auto", overrides={}, drying_states={}, away_return_ts=None, boosts={}, room_temps={}, **kwargs)


def _second(key="2", climate="climate.second", group="1") -> dict:
    return {"key": key, "name": "Second", "climate": climate, "group": group}


async def test_with_one_unit_there_are_no_further_states(hass: HomeAssistant, freezer) -> None:
    freezer.move_to(START)
    _set_states(hass)
    snapshot = _build(SnapshotBuilder(hass, _entry_data()))
    assert dict(snapshot.further_heat_pumps) == {}
    assert snapshot.heat_pump.configured


async def test_a_further_unit_is_read_from_its_climate_with_no_sensors(hass: HomeAssistant, freezer) -> None:
    freezer.move_to(START)
    _set_states(hass)
    hass.states.async_set("climate.second", "heat", {**RUNNING, "compressor_frequency": 0, "target_temp_step": 0.5,
                                                    "fan_modes": ["auto", "high"], "fan_mode": "auto", "error_code": 7})
    builder = SnapshotBuilder(hass, _config([_second(group="2")], [{"key": "2"}]))  # its own group: the frequency is its own
    snapshot = _build(builder)
    state = snapshot.further_heat_pumps["2"]
    assert (state.available, state.hvac_mode, state.target_temp) == (True, "heat", 22.0)
    assert (state.indoor_temp, state.error_code) == (21.0, 7)
    assert (state.fan_modes, state.fan_mode) == (("auto", "high"), "auto")
    assert (state.target_temp_step, state.hvac_modes) == (0.5, ("off", "heat"))
    assert state.compressor_hz == 0.0 and state.compressor_running_s is None
    # power, intake, outlet and humidity are readings that are not configured, as when the key is empty
    for reading in (state.plug_power, state.intake_temp, state.intake_rh, state.outlet_temp):
        assert (reading.entity_id, reading.value, reading.valid, reading.reason) == (None, None, False, "not_configured")
    assert state.configured and state.realtime_power_w == 300.0
    # the first unit keeps its sensors
    assert snapshot.heat_pump.plug_power.entity_id == "sensor.midea_power"


async def test_a_further_unit_that_is_not_there_is_unavailable(hass: HomeAssistant, freezer) -> None:
    freezer.move_to(START)
    _set_states(hass)
    snapshot = _build(SnapshotBuilder(hass, _config([_second(group="2")], [{"key": "2"}])))
    state = snapshot.further_heat_pumps["2"]
    assert (state.available, state.hvac_mode) == (False, None) and state.configured


async def test_each_unit_counts_its_own_run(hass: HomeAssistant, freezer) -> None:
    freezer.move_to(START)
    _set_states(hass)
    hass.states.async_set("climate.midea", "heat", RUNNING)
    hass.states.async_set("climate.second", "heat", {**RUNNING, "compressor_frequency": 0})
    builder = SnapshotBuilder(hass, _config([_second(group="2")], [{"key": "2"}]))
    _build(builder)
    freezer.move_to(START + timedelta(seconds=60))
    snapshot = _build(builder)
    assert snapshot.heat_pump.compressor_running_s == 60.0
    assert snapshot.further_heat_pumps["2"].compressor_running_s is None
    freezer.move_to(START + timedelta(seconds=120))
    hass.states.async_set("climate.second", "heat", {**RUNNING, "compressor_frequency": 30})
    snapshot = _build(builder)
    assert snapshot.heat_pump.compressor_running_s == 120.0 and snapshot.further_heat_pumps["2"].compressor_running_s == 0.0
    # the histories are apart too: two samples of the first, one of the second
    assert [s.compressor_hz for s in snapshot.heat_pump.history] == [40.0, 40.0, 40.0]
    assert [s.compressor_hz for s in snapshot.further_heat_pumps["2"].history] == [0.0, 0.0, 30.0]


async def test_a_dropout_of_the_second_unit_does_not_end_the_run_of_the_first(hass: HomeAssistant, freezer) -> None:
    freezer.move_to(START)
    _set_states(hass)
    hass.states.async_set("climate.midea", "heat", RUNNING)
    hass.states.async_set("climate.second", "heat", {**RUNNING})
    builder = SnapshotBuilder(hass, _config([_second(group="2")], [{"key": "2"}]))
    _build(builder)
    hass.states.async_set("climate.second", "unavailable")
    freezer.move_to(START + timedelta(seconds=5))
    snapshot = _build(builder)
    assert snapshot.further_heat_pumps["2"].available is False
    assert snapshot.further_heat_pumps["2"].compressor_running_s == 5.0  # kept through a dropout, as the first
    assert snapshot.heat_pump.compressor_running_s == 5.0
    freezer.move_to(START + timedelta(seconds=60))
    snapshot = _build(builder)
    assert snapshot.further_heat_pumps["2"].compressor_running_s is None  # gone for good
    assert snapshot.heat_pump.compressor_running_s == 60.0


async def test_in_a_group_of_two_units_no_unit_shows_the_frequency_of_the_compressor(hass: HomeAssistant, freezer) -> None:
    freezer.move_to(START)
    _set_states(hass)
    hass.states.async_set("climate.midea", "heat", RUNNING)
    hass.states.async_set("climate.second", "heat", RUNNING)
    builder = SnapshotBuilder(hass, _config([_second()]))  # both in the group 1
    _build(builder)
    freezer.move_to(START + timedelta(seconds=60))
    snapshot = _build(builder)
    for state in (snapshot.heat_pump, snapshot.further_heat_pumps["2"]):
        assert state.compressor_hz is None and state.compressor_running_s is None
        assert all(sample.compressor_hz is None for sample in state.history) and len(state.history) == 2
        assert state.fan_rpm == 500.0 and state.realtime_power_w == 300.0  # what is the unit's own stays


async def test_a_group_of_one_unit_keeps_its_frequency_next_to_another_group(hass: HomeAssistant, freezer) -> None:
    freezer.move_to(START)
    _set_states(hass)
    hass.states.async_set("climate.midea", "heat", RUNNING)
    hass.states.async_set("climate.second", "heat", RUNNING)
    builder = SnapshotBuilder(hass, _config([_second(group="2")], [{"key": "2"}]))
    snapshot = _build(builder)
    assert snapshot.heat_pump.compressor_hz == 40.0 and snapshot.further_heat_pumps["2"].compressor_hz == 40.0


async def test_the_changes_are_those_of_each_climate_and_the_watch_is_the_same(hass: HomeAssistant, freezer) -> None:
    freezer.move_to(START)
    _set_states(hass)
    hass.states.async_set("climate.second", "heat", RUNNING)
    builder = SnapshotBuilder(hass, _config([_second(group="2")], [{"key": "2"}]))
    change = SettingChange(START.timestamp(), "person", setpoint=True)
    snapshot = _build(builder, setting_changes={"climate.second": change}, settings_watched_since_ts=123.0)
    assert snapshot.further_heat_pumps["2"].setting_change == change and snapshot.heat_pump.setting_change is None
    assert snapshot.further_heat_pumps["2"].settings_watched_since_ts == 123.0 == snapshot.heat_pump.settings_watched_since_ts


async def test_the_climates_of_further_units_are_watched(hass: HomeAssistant) -> None:
    builder = SnapshotBuilder(hass, _config([_second(), _second("3", "climate.third")]))
    watched = builder.watched_entities()
    assert {"climate.midea", "climate.second", "climate.third"} <= watched
    assert "climate.second" not in SnapshotBuilder(hass, _entry_data()).watched_entities()


async def test_rooms_name_their_unit_and_those_of_a_missing_unit_are_served_by_none(hass: HomeAssistant) -> None:
    config = _config([_second(group="2")], [{"key": "2"}])
    config["rooms"][1].update({"served_by_midea": True, CONF_ROOM_HEAT_PUMP_UNIT: "2"})
    builder = SnapshotBuilder(hass, config)
    assert {r.key: (r.served_by_heat_pump, r.heat_pump_unit) for r in builder.rooms} == {
        "badezimmer": (True, "1"), "wohnzimmer": (True, "2"),
    }
    config["rooms"][1][CONF_ROOM_HEAT_PUMP_UNIT] = "7"
    builder = SnapshotBuilder(hass, config)
    assert {r.key: (r.served_by_heat_pump, r.heat_pump_unit) for r in builder.rooms}["wohnzimmer"] == (False, None)
    # no heat pump: every room is a radiator room
    config = {k: v for k, v in config.items() if k != "midea_climate"}
    assert all(not r.served_by_heat_pump and r.heat_pump_unit is None for r in SnapshotBuilder(hass, config).rooms)


async def test_the_layout_of_the_builder_follows_the_config(hass: HomeAssistant) -> None:
    config = _config([_second(group="2")], [{"key": "2", CONF_HEAT_PUMP_MIN_OUTDOOR_TEMP: -20}])
    builder = SnapshotBuilder(hass, config)
    assert [g.key for g in builder.heat_pump_groups] == ["1", "2"] and builder.heat_pump_groups[1].min_outdoor_temp == -20.0
    assert [u.key for u in builder.heat_pump_units] == ["1", "2"]
    assert SnapshotBuilder(hass, {}).heat_pump_units == ()


@pytest.mark.parametrize("units", [[], [_second()]])
async def test_the_first_unit_is_read_the_same_with_or_without_the_others(hass: HomeAssistant, freezer, units) -> None:
    freezer.move_to(START)
    _set_states(hass)
    hass.states.async_set("climate.midea", "heat", {**RUNNING, "compressor_frequency": 0})
    snapshot = _build(SnapshotBuilder(hass, _config(units, [{"key": "2"}] if units else [])))
    first = snapshot.heat_pump
    assert (first.hvac_mode, first.target_temp, first.configured) == ("heat", 22.0, True)
    # the meter is the unit's own reading only while it is alone on its outdoor unit
    meter = snapshot.group_power["1"] if units else first.plug_power
    assert meter.value == 12.5 and (first.plug_power.entity_id is None) is bool(units)
