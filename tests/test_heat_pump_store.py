"""What the store keeps of further heat pump units and groups, and the basis of the learning that ignores them."""

from __future__ import annotations

import json

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.thriftherm import learning_reset, persistence
from custom_components.thriftherm.const import (
    CONF_HEAT_PUMP_GROUPS,
    CONF_HEAT_PUMP_UNITS,
    CONF_ROOM_HEAT_PUMP,
    CONF_ROOM_HEAT_PUMP_UNIT,
    DOMAIN,
    SOURCE_HEAT_PUMP,
)
from custom_components.thriftherm.coordinator import ThrifthermCoordinator
from custom_components.thriftherm.engines.heat_pump_control import ControlMemory
from custom_components.thriftherm.engines.learning import CopMap

from .conftest import climate_loaded
from .test_integration import _entry_data, _setup

RUNNING = {"temperature": 22, "indoor_temperature": 21, "outdoor_temperature": 4.0, "compressor_frequency": 40, "error_code": 0,
           "hvac_modes": ["off", "heat"]}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


def _second(key="2", climate="climate.second", group="1") -> dict:
    return {"key": key, "name": "Second", "climate": climate, "group": group}


async def _coordinator(hass: HomeAssistant, units, groups=()):
    await climate_loaded(hass)
    hass.states.async_set("climate.second", "heat", RUNNING)
    hass.states.async_set("climate.third", "heat", RUNNING)
    entry = await _setup(hass, options={CONF_HEAT_PUMP_UNITS: list(units), CONF_HEAT_PUMP_GROUPS: list(groups)})
    return entry.runtime_data


def _filled(coordinator) -> None:
    """Something of every kind in the second unit and group."""
    unit = coordinator.heat_pump_units[1]
    unit.memory = ControlMemory(last_target=19.5, last_hvac_mode="heat")
    unit.tracker.block_until = 5000.0
    unit.tracker.block_reason = "icing"
    coordinator._last_settings["climate.second"] = ("heat", 22)
    coordinator._settings_watched_since_ts = 1000.0
    coordinator.heat_pump_groups[-1].last_cheaper = SOURCE_HEAT_PUMP


async def test_one_unit_writes_none_of_the_new_keys(hass: HomeAssistant) -> None:
    coordinator = await _coordinator(hass, [])
    saved = persistence.to_store(coordinator)
    assert "heat_pump_units" not in saved and "heat_pump_groups" not in saved


async def test_two_units_in_one_group_write_the_units_only(hass: HomeAssistant) -> None:
    coordinator = await _coordinator(hass, [_second()])
    saved = persistence.to_store(coordinator)
    assert set(saved["heat_pump_units"]) == {"2"} and "heat_pump_groups" not in saved


async def test_a_further_group_without_a_further_unit_writes_the_groups_only(hass: HomeAssistant) -> None:
    coordinator = await _coordinator(hass, [], [{"key": "2"}])
    saved = persistence.to_store(coordinator)
    assert saved["heat_pump_groups"] == {"2": {"last_cheaper": None, "cop_map": CopMap().to_storage()}} and "heat_pump_units" not in saved


async def test_the_second_unit_and_group_are_stored_beside_the_first(hass: HomeAssistant) -> None:
    coordinator = await _coordinator(hass, [_second(group="2")], [{"key": "2"}])
    _filled(coordinator)
    saved = json.loads(json.dumps(persistence.to_store(coordinator)))
    stored = saved["heat_pump_units"]["2"]
    assert set(stored) == {"climate", "control_memory", "watch", "block_until", "block_reason", "modes_seen"}
    assert stored["climate"] == "climate.second"
    assert stored["control_memory"] == coordinator.heat_pump_units[1].memory.to_storage()
    assert stored["watch"] == coordinator.heat_pump_watch(coordinator.heat_pump_units[1])
    assert stored["watch"]["entity"] == "climate.second" and stored["watch"]["last"] == ["heat", 22]
    assert (stored["block_until"], stored["block_reason"]) == (5000.0, "icing")
    assert saved["heat_pump_groups"]["2"]["last_cheaper"] == SOURCE_HEAT_PUMP
    # the first one is stored as ever
    assert saved["control_memory"] == coordinator.control_memory.to_storage() and "midea_block_until" in saved


async def test_the_further_units_come_back_when_still_configured_with_the_same_climate(hass: HomeAssistant) -> None:
    coordinator = await _coordinator(hass, [_second(group="2")], [{"key": "2"}])
    _filled(coordinator)
    saved = json.loads(json.dumps(persistence.to_store(coordinator)))

    again = await _coordinator_again(hass, [_second(group="2")], [{"key": "2"}])
    persistence.restore(again, saved)
    unit, group = again.heat_pump_units[1], again.heat_pump_groups[1]
    assert unit.memory == ControlMemory.from_storage(saved["heat_pump_units"]["2"]["control_memory"])
    assert unit.memory.last_target == 19.5
    assert (unit.tracker.block_until, unit.tracker.block_reason) == (5000.0, "icing")
    assert unit.stored_watch == saved["heat_pump_units"]["2"]["watch"]
    assert group.last_cheaper == SOURCE_HEAT_PUMP
    # the first group's is its own
    assert again.heat_pump_groups[0].last_cheaper == saved["last_cheaper"] and again.heat_pump_units[0].memory != unit.memory
    # stored again, it is what it was; the watch is taken up only when the listeners start
    again_saved = json.loads(json.dumps(persistence.to_store(again)))
    assert again_saved["heat_pump_groups"] == saved["heat_pump_groups"]
    assert {k: {**v, "watch": None} for k, v in again_saved["heat_pump_units"].items()} == {
        k: {**v, "watch": None} for k, v in saved["heat_pump_units"].items()
    }


_AGAIN = iter(range(100))


async def _coordinator_again(hass, units, groups):
    """A second coordinator on a config of its own, as a restart with another configuration makes it."""
    config = {**_entry_data(), CONF_HEAT_PUMP_UNITS: list(units), CONF_HEAT_PUMP_GROUPS: list(groups)}
    entry = MockConfigEntry(domain=DOMAIN, data=config, unique_id=f"again-{next(_AGAIN)}", title="Thriftherm")
    entry.add_to_hass(hass)
    return ThrifthermCoordinator(hass, entry)


async def test_a_unit_with_another_climate_or_no_key_any_more_starts_fresh(hass: HomeAssistant) -> None:
    coordinator = await _coordinator(hass, [_second(group="2")], [{"key": "2"}])
    _filled(coordinator)
    saved = json.loads(json.dumps(persistence.to_store(coordinator)))

    other = await _coordinator_again(hass, [_second(climate="climate.third", group="2")], [{"key": "2"}])
    persistence.restore(other, saved)
    unit = other.heat_pump_units[1]
    assert unit.memory == ControlMemory() and unit.tracker.block_until is None and unit.stored_watch == {}
    assert other.heat_pump_groups[1].last_cheaper == SOURCE_HEAT_PUMP  # the group is the same one

    gone = await _coordinator_again(hass, [_second(key="5", group="3")], [{"key": "3"}])
    persistence.restore(gone, saved)
    assert gone.heat_pump_units[1].memory == ControlMemory() and gone.heat_pump_groups[1].last_cheaper is None

    alone = await _coordinator_again(hass, [], [])
    persistence.restore(alone, saved)  # the further ones are gone: nothing to put them in, and nothing raises
    assert len(alone.heat_pump_units) == 1 and "heat_pump_units" not in persistence.to_store(alone)


@pytest.mark.parametrize(
    "junk",
    [None, "x", 5, [], {"2": None}, {"2": "x"}, {"2": {"climate": "climate.second", "control_memory": "x", "watch": 5,
                                                          "block_until": "x", "block_reason": 7}}, {7: {}}],
)
async def test_a_damaged_entry_for_a_further_unit_is_dropped_and_never_raises(hass: HomeAssistant, junk) -> None:
    coordinator = await _coordinator(hass, [_second(group="2")], [{"key": "2"}])
    persistence.restore(coordinator, {"heat_pump_units": junk, "heat_pump_groups": junk})
    unit = coordinator.heat_pump_units[1]
    assert unit.memory == ControlMemory() and unit.tracker.block_until is None and unit.tracker.block_reason is None
    assert coordinator.heat_pump_groups[1].last_cheaper is None and unit.stored_watch == {}


async def test_the_frost_list_is_taken_from_the_memories_of_all_units(hass: HomeAssistant) -> None:
    coordinator = await _coordinator(hass, [_second(group="2")], [{"key": "2"}])
    saved = {
        "control_memory": {"frost_since": {"badezimmer": 100.0}},
        "heat_pump_units": {"2": {"climate": "climate.second", "control_memory": {"frost_since": {"wohnzimmer": 90.0, "gone": 1.0,
                                                                                                    "badezimmer": 95.0}}}},
    }
    persistence.restore(coordinator, saved)
    assert coordinator._frost_rooms == ("badezimmer", "wohnzimmer")


def test_the_basis_of_the_learning_names_only_the_rooms_of_the_first_unit() -> None:
    config = _entry_data()
    config["rooms"][1].update({CONF_ROOM_HEAT_PUMP: True, CONF_ROOM_HEAT_PUMP_UNIT: "2"})
    before = learning_reset.basis(_entry_data())
    after = learning_reset.basis(config)
    assert json.loads(before["heat_pump"])["serves"] == ["badezimmer"]
    assert after == before  # a room of the second unit changes nothing the first learned
    config["rooms"][1][CONF_ROOM_HEAT_PUMP_UNIT] = "1"
    assert json.loads(learning_reset.basis(config)["heat_pump"])["serves"] == ["badezimmer", "wohnzimmer"]
    config["rooms"][1][CONF_ROOM_HEAT_PUMP_UNIT] = ""
    assert json.loads(learning_reset.basis(config)["heat_pump"])["serves"] == ["badezimmer", "wohnzimmer"]
