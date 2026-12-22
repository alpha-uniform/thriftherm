"""A power meter per outdoor unit (docs/PHASE14_HEAT_PUMP_GROUPS.md, #17 part M): the first group's is `midea_power`,
a further group's is optional in its form."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant

from custom_components.thriftherm.adapters.config import heat_pump_layout
from custom_components.thriftherm.adapters.inputs import SnapshotBuilder
from custom_components.thriftherm.diagnostics import async_get_config_entry_diagnostics

from .test_config_flow import _fields
from .test_heat_pump_cycle import DEAR, _plant, _unit
from .test_heat_pump_readings import RUNNING, START, _build, _config, _second
from .test_heat_pump_units_form import GROUP_2, LAYOUT, _submit, _to_unit_form
from .test_integration import _setup
from .test_snapshot_builder import _set_states

METER = "sensor.second_meter"
ROOMS = {"bath": (18.5, "1"), "bed": (17.0, "2"), "kitchen": (17.0, "3"), "living": (21.5, None)}
UNITS = [_unit("2", name="Bedroom"), _unit("3", group="2", name="Kitchen")]


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


def _metered(**states) -> list[dict]:
    return [{"key": "2", "midea_power": METER, **states}]


# ------------------------------------------------------------------ configuration
def test_each_group_has_its_own_meter_and_the_first_the_flat_one() -> None:
    base = {"midea_climate": "climate.one", "midea_power": "sensor.one"}
    groups, _ = heat_pump_layout(
        {**base, "heat_pump_groups": [*_metered(), {"key": "3", "midea_power": ""}, {"key": "4"}]}
    )
    assert [g.power_sensor for g in groups] == ["sensor.one", METER, None, None]
    assert heat_pump_layout({"midea_climate": "climate.one"})[0][0].power_sensor is None


async def test_the_group_form_takes_an_optional_power_sensor(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    result = await _to_unit_form(hass, entry, "add-group")
    assert "midea_power" in _fields(result)
    schema = result["data_schema"].schema
    field = schema[next(m for m in schema if str(m) == "midea_power")]
    assert field.config["domain"] == ["sensor"] and "device_class" not in field.config
    answer = {"name": "Anbau", "heat_pump_cop_profile": "none", "heat_pump_cop_correction_pct": 0,
              "midea_min_outdoor_temp": -7.0, "midea_power": METER}
    await _submit(hass, result, answer)
    await hass.async_block_till_done()
    assert entry.options["heat_pump_groups"] == [{"key": "2", **answer}]


async def test_the_meter_of_a_group_is_prefilled_and_can_be_cleared(hass: HomeAssistant) -> None:
    entry = await _setup(hass, options={**LAYOUT, "heat_pump_groups": [{**GROUP_2, "midea_power": METER}]})
    result = await _to_unit_form(hass, entry, "group:2")
    marker = next(m for m in result["data_schema"].schema if str(m) == "midea_power")
    assert marker.description == {"suggested_value": METER}
    answer = {k: v for k, v in GROUP_2.items() if k != "key"}
    await hass.config_entries.options.async_configure(result["flow_id"], answer)
    await hass.async_block_till_done()
    assert "midea_power" not in entry.options["heat_pump_groups"][0]


# ------------------------------------------------------------------ the reading
async def test_the_snapshot_reads_the_meters_of_further_groups_only(hass: HomeAssistant, freezer) -> None:
    freezer.move_to(START)
    _set_states(hass)
    hass.states.async_set(METER, "0.2", {"unit_of_measurement": "kW"})
    groups = [*_metered(), {"key": "3"}]
    builder = SnapshotBuilder(hass, _config([_second(group="2"), _second("3", "climate.third", "3")], groups))
    snapshot = _build(builder)
    assert set(snapshot.group_power) == {"2"}
    reading = snapshot.group_power["2"]
    assert (reading.entity_id, reading.value, reading.valid) == (METER, 200.0, True)
    assert snapshot.heat_pump.plug_power.entity_id == "sensor.midea_power"
    assert METER not in builder.watched_entities()  # a meter changes often: no early refresh, the first's neither
    assert "sensor.midea_power" not in builder.watched_entities()


async def test_without_a_further_meter_there_is_no_group_reading(hass: HomeAssistant, freezer) -> None:
    freezer.move_to(START)
    _set_states(hass)
    builder = SnapshotBuilder(hass, _config([_second(group="2")], [{"key": "2"}]))
    assert dict(_build(builder).group_power) == {}
    assert METER not in builder.watched_entities()


@pytest.mark.parametrize(("watts", "hz", "valid"), [("8", 0, True), ("8", 40, False), ("400", 0, False)])
async def test_a_quiet_meter_of_a_group_goes_by_the_rules_of_the_first(
    hass: HomeAssistant, freezer, watts, hz, valid
) -> None:
    freezer.move_to(START)
    _set_states(hass)
    hass.states.async_set("climate.second", "heat", {**RUNNING, "compressor_frequency": hz})
    hass.states.async_set(METER, watts)
    builder = SnapshotBuilder(hass, _config([_second(group="2")], _metered()))
    _build(builder)
    freezer.move_to(START + timedelta(seconds=600))
    reading = _build(builder).group_power["2"]
    assert (reading.valid, reading.reason) == (valid, None if valid else "stale")


# ------------------------------------------------------------------ shown
async def test_the_cop_sensor_of_a_unit_in_a_metered_group_shows_its_power(hass: HomeAssistant) -> None:
    plant = await _plant(hass, ROOMS, units=UNITS, groups=[{**DEAR, "midea_power": METER}, {"key": "3"}])
    hass.states.async_set(METER, "120")
    await plant.coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get("sensor.thriftherm_heat_pump_3_cop").attributes["group_power_w"] == 120.0
    # unit 2 shares the first outdoor unit: its meter is that unit's, not one indoor unit's
    assert hass.states.get("sensor.thriftherm_heat_pump_2_cop").attributes["group_power_w"] == 12.5

    hass.states.async_set(METER, "unavailable")
    await plant.coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get("sensor.thriftherm_heat_pump_3_cop").attributes["group_power_w"] is None

    report = json.loads(json.dumps(await async_get_config_entry_diagnostics(hass, plant.entry), default=str))
    assert [g["power_meter"] for g in report["heat_pump_layout"]["groups"]] == [True, True, False]  # the first has `midea_power`


async def test_without_a_further_meter_nothing_new_is_shown(hass: HomeAssistant) -> None:
    plant = await _plant(hass, ROOMS, units=UNITS, groups=[DEAR], options={"midea_power": "sensor.midea_power"})
    await plant.coordinator.async_refresh()
    await hass.async_block_till_done()
    assert "basis" in hass.states.get("sensor.thriftherm_heat_pump_3_cop").attributes
    assert "group_power_w" not in hass.states.get("sensor.thriftherm_heat_pump_3_cop").attributes
    report = await async_get_config_entry_diagnostics(hass, plant.entry)
    assert all("power_meter" not in g for g in report["heat_pump_layout"]["groups"])
