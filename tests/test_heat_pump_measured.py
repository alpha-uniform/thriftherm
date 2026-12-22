"""The COP is measured on every outdoor unit with a single indoor unit (docs/PHASE14_HEAT_PUMP_GROUPS.md): that
unit's sensors and its outdoor unit's meter, a COP table and a learning-reset fingerprint of its own."""

from __future__ import annotations

import json
import time
from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant

from custom_components.thriftherm import learning_reset, persistence, texts
from custom_components.thriftherm.adapters.config import heat_pump_layout
from custom_components.thriftherm.adapters.inputs import SnapshotBuilder
from custom_components.thriftherm.const import DOMAIN, SERVICE_RESET_LEARNING
from custom_components.thriftherm.diagnostics import async_get_config_entry_diagnostics
from custom_components.thriftherm.engines import safety
from custom_components.thriftherm.engines.learning import COP_BAND_LEARNED_S, CopBand

from .test_heat_pump_cycle import UNIT, _plant, _unit
from .test_heat_pump_readings import START, _build, _config, _second
from .test_safety_units import _results
from .test_snapshot_builder import _set_states

METER = "sensor.second_meter"
SENSORS = {
    "midea_intake_temp": "sensor.second_intake", "midea_intake_rh": "sensor.second_rh",
    "midea_outlet_temp": "sensor.second_outlet", "midea_airflow_curve": "300:200,900:700", "midea_duct_factor": 0.8,
}
ROOMS = {"bath": (21.5, "1"), "bed": (18.0, "2"), "living": (21.5, None)}
RUNNING = {**UNIT, "temperature": 24, "compressor_frequency": 30, "indoor_fan_speed": 500}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


def _full_unit(**changes) -> dict:
    return {**_unit("2", group="2", name="Bedroom"), **SENSORS, **changes}


GROUP = {"key": "2", "name": "Annex", "midea_power": METER}


def _sensors(hass: HomeAssistant, watts: str = "400", unit: str = "W") -> None:
    # force_update: a report of an unchanged value keeps the reading fresh
    for entity, value in (("sensor.second_intake", "20.0"), ("sensor.second_rh", "45"), ("sensor.second_outlet", "34.0")):
        hass.states.async_set(entity, value, force_update=True)
    hass.states.async_set(METER, watts, {"unit_of_measurement": unit}, force_update=True)


async def _measuring(hass: HomeAssistant, units=None, groups=None):
    plant = await _plant(hass, ROOMS, units=units or [_full_unit()], groups=groups or [GROUP])
    plant.coordinator.set_control_mode("shadow")
    return plant


async def _run(hass: HomeAssistant, plant, freezer, minutes: int) -> None:
    for _ in range(minutes):
        _sensors(hass)
        hass.states.async_set("climate.second", "heat", RUNNING, force_update=True)
        await plant.coordinator.async_refresh()
        freezer.tick(timedelta(seconds=60))


def _band(coordinator, group: int = 1, cop: float = 3.0) -> int:
    cop_map = coordinator.heat_pump_groups[group].cop_map
    idx = cop_map.bin_of(4.0)
    cop_map.bands[idx] = CopBand(heat_wh=1000.0 * cop, electricity_wh=1000.0, run_s=COP_BAND_LEARNED_S + 1, last_ts=time.time())
    return idx


# ------------------------------------------------------------------ configuration and readings
def test_a_further_unit_s_sensors_and_airflow_come_from_its_row() -> None:
    _, units = heat_pump_layout({
        "midea_climate": "climate.one", "heat_pump_units": [_full_unit(), _unit("3")], "heat_pump_groups": [GROUP],
    })
    second = units[1]
    assert (second.intake_temp, second.intake_rh, second.outlet_temp) == (
        "sensor.second_intake", "sensor.second_rh", "sensor.second_outlet"
    )
    assert second.airflow_curve == ((300.0, 200.0), (900.0, 700.0)) and second.duct_factor == 0.8
    assert (units[2].intake_temp, units[2].airflow_curve, units[2].duct_factor) == (None, (), 1.0)
    damaged = heat_pump_layout({
        "midea_climate": "climate.one", "heat_pump_units": [_full_unit(midea_airflow_curve="nonsense")],
        "heat_pump_groups": [GROUP],
    })[1]
    assert damaged[1].airflow_curve == ()


async def test_a_further_unit_alone_is_read_from_its_sensors_and_its_outdoor_unit_s_meter(hass: HomeAssistant, freezer) -> None:
    freezer.move_to(START)
    _set_states(hass)
    _sensors(hass)
    hass.states.async_set("climate.second", "heat", RUNNING)
    builder = SnapshotBuilder(hass, _config([_full_unit()], [GROUP]))
    unit = _build(builder).further_heat_pumps["2"]
    assert (unit.intake_temp.value, unit.intake_rh.value, unit.outlet_temp.value) == (20.0, 45.0, 34.0)
    assert unit.plug_power.entity_id == METER and unit.plug_power.value == 400.0
    assert not builder.watched_entities() & {METER, "sensor.second_intake", "sensor.second_outlet"}


async def test_a_meter_of_several_units_is_no_unit_s_own(hass: HomeAssistant, freezer) -> None:
    freezer.move_to(START)
    _set_states(hass)
    _sensors(hass)
    builder = SnapshotBuilder(hass, _config([_full_unit(), _second("3", "climate.third", "2")], [GROUP]))
    snapshot = _build(builder)
    unit = snapshot.further_heat_pumps["2"]
    assert unit.plug_power.entity_id is None and unit.intake_temp.valid
    assert snapshot.group_power["2"].value == 400.0


# ------------------------------------------------------------------ measuring
async def test_the_cop_of_a_further_outdoor_unit_with_one_unit_is_measured(hass: HomeAssistant, freezer) -> None:
    plant = await _measuring(hass)
    coordinator = plant.coordinator
    await _run(hass, plant, freezer, 30)
    further = coordinator.data["further_units"]["2"]

    cop = further["cop"]
    assert cop.value is not None and cop.gate_reasons == () and cop.electrical_power_w == 400.0
    assert cop.airflow_m3h == pytest.approx((200 + 500 * 200 / 600) * 0.8, abs=0.1)  # its own curve and duct factor
    assert (further["decision_cop"], further["decision_cop_basis"]) == (cop.value, "measured")
    second = coordinator.heat_pump_groups[1]
    assert second.cop_map.bands and second.cop_map.measured_with["airflow_curve"] == "300:200,900:700"
    assert coordinator.cop_map.bands == {}  # the first group's table is its own

    state = hass.states.get("sensor.thriftherm_heat_pump_2_cop")
    assert float(state.state) == pytest.approx(cop.value)
    assert state.attributes["basis"] == "measured" and state.attributes["measured_cop"] == cop.value
    assert state.attributes["gate_reasons"] == [] and state.attributes["samples"] == cop.samples
    assert state.attributes["duct_factor"] == 0.8 and state.attributes["cop_map_by_outdoor_temp"]
    assert state.attributes["group_power_w"] == 400.0


async def test_the_learned_band_of_a_further_outdoor_unit_decides_at_rest(hass: HomeAssistant) -> None:
    plant = await _measuring(hass)
    _band(plant.coordinator, cop=2.2)
    await plant.coordinator.async_refresh()
    further = plant.coordinator.data["further_units"]["2"]
    assert (further["decision_cop"], further["decision_cop_basis"]) == (pytest.approx(1.76), "learned")  # held without its duct factor
    assert further["econ"].cheaper_source == "boiler"
    assert plant.coordinator.data["decision_cop_basis"] == "prior"  # not the first group's


@pytest.mark.parametrize("missing", ["midea_intake_temp", "midea_intake_rh", "midea_outlet_temp", "midea_airflow_curve"])
async def test_without_one_of_the_sensors_it_is_not_measured(hass: HomeAssistant, missing) -> None:
    unit = {k: v for k, v in _full_unit().items() if k != missing}
    plant = await _measuring(hass, units=[unit])
    await plant.coordinator.async_refresh()
    further = plant.coordinator.data["further_units"]["2"]
    assert further["cop"].gate_reasons == ("not_measured",)
    assert "measured_cop" not in hass.states.get("sensor.thriftherm_heat_pump_2_cop").attributes


@pytest.mark.parametrize(("meter", "watts", "expected"), [
    (None, "400", 600.0),  # no meter: the unit's own reading
    (METER, "400", 400.0),  # the meter comes first
    (METER, "unavailable", 600.0),  # a meter that says nothing gives way to the unit's own reading
])
async def test_a_unit_alone_is_measured_by_its_meter_else_by_its_own_power(
    hass: HomeAssistant, freezer, meter, watts, expected
) -> None:
    plant = await _measuring(hass, groups=[GROUP if meter else {"key": "2", "name": "Annex"}])
    for _ in range(30):
        _sensors(hass, watts)
        hass.states.async_set("climate.second", "heat", {**RUNNING, "realtime_power": 600}, force_update=True)
        await plant.coordinator.async_refresh()
        freezer.tick(timedelta(seconds=60))
    further = plant.coordinator.data["further_units"]["2"]
    assert further["measured"] is True and further["cop"].gate_reasons == ()
    assert further["cop"].electrical_power_w == expected


async def test_without_a_meter_and_without_its_own_power_the_gates_say_so(hass: HomeAssistant, freezer) -> None:
    plant = await _measuring(hass, groups=[{"key": "2"}])
    await _run(hass, plant, freezer, 30)
    assert "electrical_power_missing" in plant.coordinator.data["further_units"]["2"]["cop"].gate_reasons


async def test_a_multi_split_group_is_not_measured_whatever_its_sensors(hass: HomeAssistant) -> None:
    plant = await _measuring(hass, units=[_full_unit(), _unit("3", group="2")])
    await plant.coordinator.async_refresh()
    for key in ("2", "3"):
        assert plant.coordinator.data["further_units"][key]["cop"].gate_reasons == ("not_measured",)


# ------------------------------------------------------------------ store
async def test_the_table_of_a_further_outdoor_unit_is_kept_over_a_restart(hass: HomeAssistant) -> None:
    plant = await _measuring(hass)
    coordinator = plant.coordinator
    idx = _band(coordinator)
    saved = json.loads(json.dumps(persistence.to_store(coordinator)))
    assert saved["heat_pump_groups"]["2"]["cop_map"]["bands"] and saved["cop_map"]["bands"] == {}
    coordinator.heat_pump_groups[1].cop_map.bands = {}
    persistence.restore(coordinator, saved)
    assert idx in coordinator.heat_pump_groups[1].cop_map.bands


@pytest.mark.parametrize("service_scope", [["heat_pump"], None])
async def test_the_reset_clears_the_table_of_every_outdoor_unit(hass: HomeAssistant, service_scope) -> None:
    plant = await _measuring(hass)
    coordinator = plant.coordinator
    _band(coordinator)
    _band(coordinator, group=0)
    data = {} if service_scope is None else {"scope": service_scope}
    await hass.services.async_call(DOMAIN, SERVICE_RESET_LEARNING, data, blocking=True)
    assert [g.cop_map.bands for g in coordinator.heat_pump_groups] == [{}, {}]
    assert coordinator.heat_pump_groups[1].cop_map.measured_with["airflow_curve"] == "300:200,900:700"


# ------------------------------------------------------------------ learning reset by configuration
def _basis(units=(), groups=(), **changes) -> dict[str, str]:
    return learning_reset.basis({**_config(units, groups), **changes})


def test_a_further_outdoor_unit_has_a_fingerprint_of_its_own_and_the_first_s_stays() -> None:
    plain = learning_reset.basis(_config())
    both = _basis([_full_unit()], [GROUP])
    assert both["heat_pump"] == plain["heat_pump"]
    assert set(both) - set(plain) == {"heat_pump_group:2"}
    values = json.loads(both["heat_pump_group:2"])
    assert values["climate"] == "climate.second" and values["serves"] == [] and "cop_profile" not in values


@pytest.mark.parametrize(("changes", "group_changes", "invalid"), [
    ({"midea_airflow_curve": "300:250,900:700"}, {}, True),
    ({"midea_room": "bed"}, {}, True),
    ({"midea_outlet_temp": "sensor.other"}, {}, True),
    ({"climate": "climate.third"}, {}, True),
    ({}, {"heat_pump_cop_profile": "other"}, False),  # only what is assumed without a measurement
    ({"midea_duct_factor": 0.6}, {}, False),  # the table holds its heat without it
    ({"name": "Other"}, {"name": "Elsewhere", "heat_pump_cop_correction_pct": 5}, False),
])
def test_what_forgets_the_table_of_a_further_outdoor_unit(changes, group_changes, invalid) -> None:
    stored = _basis([_full_unit()], [GROUP])
    current = _basis([_full_unit(**changes)], [{**GROUP, **group_changes}])
    assert learning_reset.invalidated_groups(stored, current) == ({"2"} if invalid else set())
    assert learning_reset.invalidated(stored, current) == (set(), set())


def test_a_basis_stored_with_the_cop_profile_forgets_nothing() -> None:
    current = _basis([_full_unit()], [GROUP])
    values = {**json.loads(current["heat_pump_group:2"]), "cop_profile": "none"}
    stored = {**current, "heat_pump_group:2": json.dumps(values, sort_keys=True)}
    assert learning_reset.invalidated_groups(stored, current) == set()


def test_a_second_unit_on_the_outdoor_unit_keeps_its_table() -> None:
    stored = _basis([_full_unit()], [GROUP])
    current = _basis([_full_unit(), _unit("3", group="2")], [GROUP])
    assert learning_reset.invalidated_groups(stored, current) == set()
    assert learning_reset.invalidated_groups(None, current) == set()


@pytest.mark.parametrize("changed", ["2", "1"])
async def test_a_changed_setup_forgets_the_table_of_that_outdoor_unit_only(hass: HomeAssistant, hass_storage, changed) -> None:
    plant = await _measuring(hass)
    coordinator = plant.coordinator
    _band(coordinator)
    _band(coordinator, group=0)
    await coordinator.async_save_store(force=True)
    options = dict(plant.entry.options)
    if changed == "2":
        options["heat_pump_units"] = [_full_unit(midea_airflow_curve="300:250,900:700")]
    else:
        options["midea_outlet_temp"] = "sensor.other_outlet"
    hass.config_entries.async_update_entry(plant.entry, options=options)
    await hass.config_entries.async_reload(plant.entry.entry_id)
    await hass.async_block_till_done()
    first, second = plant.entry.runtime_data.heat_pump_groups
    assert (bool(first.cop_map.bands), bool(second.cop_map.bands)) == ((True, False) if changed == "2" else (False, True))
    assert plant.entry.runtime_data.last_learning_reset["scopes"] == ["heat_pump"]


# ------------------------------------------------------------------ safety
def _issues(hass: HomeAssistant, freezer, watts: str, unit: str = "W", **kwargs) -> tuple[str, ...]:
    freezer.move_to(START)
    _set_states(hass)
    _sensors(hass, watts, unit)
    builder = SnapshotBuilder(hass, _config([_full_unit()], [GROUP]))
    snapshot = _build(builder)
    return safety.evaluate(snapshot, _results(snapshot), meter_units={"2": "2"}, **kwargs).issues


@pytest.mark.parametrize(("watts", "unit", "issue"), [
    ("400", "W", None),
    ("unavailable", "W", "midea_unit_power_sensor_invalid:2:unavailable"),
    ("400", "VA", "midea_unit_power_sensor_wrong_unit:2:VA"),
])
async def test_an_unusable_meter_of_a_further_outdoor_unit_is_listed(hass: HomeAssistant, freezer, watts, unit, issue) -> None:
    found = [i for i in _issues(hass, freezer, watts, unit) if "power_sensor" in i]
    assert found == ([] if issue is None else [issue])


async def test_a_meter_that_has_not_arrived_yet_is_no_fault(hass: HomeAssistant, freezer) -> None:
    assert not [i for i in _issues(hass, freezer, "unavailable", arrived=frozenset({"outdoor"})) if "power_sensor" in i]


def test_the_issues_of_a_further_meter_name_the_unit_in_both_languages() -> None:
    for language in ("de", "en"):
        said = texts.SAFETY_ISSUES[language]
        assert "{unit}" in said["midea_unit_power_sensor_invalid"]
        assert "{unit}" in said["midea_unit_power_sensor_wrong_unit"] and "{code}" in said["midea_unit_power_sensor_wrong_unit"]


async def test_the_coordinator_lists_the_meter_of_a_further_outdoor_unit(hass: HomeAssistant) -> None:
    plant = await _measuring(hass)
    hass.states.async_set(METER, "unavailable")
    plant.coordinator._started_ts = 0.0
    await plant.coordinator.async_refresh()
    assert "midea_unit_power_sensor_invalid:2:unavailable" in plant.coordinator.data["safety"].issues


# ------------------------------------------------------------------ diagnostics
async def test_the_diagnostics_hold_the_table_of_every_outdoor_unit(hass: HomeAssistant) -> None:
    plant = await _measuring(hass)
    _band(plant.coordinator)
    await plant.coordinator.async_refresh()
    report = json.loads(json.dumps(await async_get_config_entry_diagnostics(hass, plant.entry), default=str))
    assert report["learning"]["cop_map_by_group"]["2"]["bands"]
    assert report["further_units"]["2"]["gate_reasons"] and report["further_units"]["2"]["measured"] is True


@pytest.mark.parametrize(("changes", "kept"), [({}, True), ({"climate": "climate.third"}, False)])
async def test_the_table_of_an_outdoor_unit_left_without_a_unit_is_checked_when_one_returns(
    hass: HomeAssistant, hass_storage, changes, kept
) -> None:
    plant = await _measuring(hass)
    _band(plant.coordinator)
    await plant.coordinator.async_save_store(force=True)

    async def configured(units) -> None:
        hass.config_entries.async_update_entry(plant.entry, options={**plant.entry.options, "heat_pump_units": units})
        await hass.config_entries.async_reload(plant.entry.entry_id)
        await hass.async_block_till_done()

    await configured([])
    await plant.entry.runtime_data.async_save_store(force=True)
    await configured([_full_unit(**changes)])
    assert bool(plant.entry.runtime_data.heat_pump_groups[1].cop_map.bands) is kept
