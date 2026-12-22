"""One heat pump as a list of one: its state in a group (outdoor unit) and a unit (indoor unit), docs/PHASE14_HEAT_PUMP_GROUPS.md.

Step 1 changes no behaviour: what is stored stays as it was, and the old names of the coordinator still reach the first
group and unit.
"""

from __future__ import annotations

import json
import time
from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from custom_components.thriftherm import persistence
from custom_components.thriftherm.const import STORAGE_KEY
from custom_components.thriftherm.engines import economics
from custom_components.thriftherm.engines.heat_pump_control import MANUAL_DETECT_GRACE_S, ControlMemory
from custom_components.thriftherm.engines.heat_pump_tracking import HeatPumpTracker
from custom_components.thriftherm.engines.learning import CopMap
from custom_components.thriftherm.models import HeatPumpCommand

from .conftest import climate_loaded
from .test_integration import _setup

RELEASED = {"midea_allow_active_control": True, "boiler_allow_active_control": True, "room_allow_active_control": True}
RUNNING = {"temperature": 22, "indoor_temperature": 21, "outdoor_temperature": 4.0, "compressor_frequency": 40, "error_code": 0,
           "hvac_modes": ["off", "heat", "fan_only"], "fan_modes": ["auto", "high", "full"], "fan_mode": "auto"}

# what the store holds today, key by key (persistence.to_store): step 1 must not add or drop one
STORED_KEYS = {
    "ac_cool_rates", "away_return_provisional", "away_return_ts", "balancing_run", "boiler_control_mode",
    "boiler_control_mode_released", "boiler_entities_held", "boiler_fault", "boiler_handed_back_flow", "boiler_load_log",
    "boiler_memory", "boiler_pump_share", "boiler_return", "boosts", "call_memory", "control_memory", "control_mode",
    "control_mode_released", "cool_overrides", "cool_precool_latch", "cool_rates", "cop_map", "drying_states", "flow_throttle",
    "free_run", "gas_split", "heat_pump_watch", "heat_rates", "heating_up", "last_cheaper", "last_learning_reset",
    "learning_basis", "midea_block_reason", "midea_block_until", "mode", "outdoor_hourly", "overrides", "preheat_began",
    "preheat_latch", "room_control_mode", "room_control_mode_released", "room_ctrl_memory", "room_temps", "schedule_choice",
    "season", "season_choice", "season_reason", "season_since_ts", "unit_modes_seen", "valve_ctrl_memory", "valve_memory",
}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


async def _answering(hass: HomeAssistant) -> None:
    """The climate services of a unit that does what it is asked."""
    await climate_loaded(hass)

    async def ok(call) -> None:
        return None

    for service in ("set_hvac_mode", "set_temperature", "set_fan_mode"):
        hass.services.async_register("climate", service, ok)


async def test_the_store_after_cycles_with_a_running_heat_pump_holds_today_s_keys_and_round_trips(
    hass: HomeAssistant, hass_storage, freezer
) -> None:
    """Characterization: the keys and the values of the heat pump's part, and a restore that gives them back."""
    await _answering(hass)
    entry = await _setup(hass, options=RELEASED)
    coordinator = entry.runtime_data
    hass.states.async_set("climate.midea", "heat", RUNNING)
    coordinator.set_control_mode("active")
    for _ in range(4):  # a few cycles a minute apart: a start, then the unit running at its setpoint
        await coordinator.async_refresh()
        freezer.tick(timedelta(seconds=60))
    assert coordinator.control_memory.running_since_ts is not None  # the unit counts as running
    await coordinator.async_save_store(force=True)

    saved = hass_storage[f"{STORAGE_KEY}.{entry.entry_id}"]["data"]
    assert set(saved) == STORED_KEYS
    assert saved["control_memory"] == coordinator.control_memory.to_storage()
    assert saved["cop_map"] == coordinator.cop_map.to_storage()
    assert saved["last_cheaper"] == coordinator._last_cheaper
    assert saved["midea_block_until"] == coordinator.heat_pump_tracker.block_until
    assert saved["unit_modes_seen"] == list(coordinator.unit_modes_seen)
    assert saved["heat_pump_watch"] == coordinator.heat_pump_watch()

    # restored into a coordinator, the same store comes out again
    restored = json.loads(json.dumps(saved))
    coordinator.load_log.clear()  # restore appends to the rows the running coordinator holds
    persistence.restore(coordinator, restored)
    assert json.loads(json.dumps(persistence.to_store(coordinator))) == saved


# ---------------------------------------------------------------------------------------- the structure


def _names() -> list[tuple[str, str, str, Any]]:
    """(old name on the coordinator, owner: group or unit, attribute on the owner, a value to put there)."""
    return [
        ("control_memory", "unit", "memory", ControlMemory(last_target=19.0)),
        ("_control_memory_before", "unit", "memory_before", ControlMemory(last_target=18.0)),
        ("cop_map", "group", "cop_map", CopMap()),
        ("heat_pump_tracker", "unit", "tracker", HeatPumpTracker()),
        ("_last_cheaper", "group", "last_cheaper", "boiler"),
        ("_source_hold", "group", "source_hold", economics.SourceHold("boiler", 5.0)),
        ("_heat_pump_call_failures", "unit", "call_failures", 3),
        ("_heat_pump_retry_ts", "unit", "retry_ts", 7.5),
        ("_heat_pump_gone_since", "unit", "gone_since", 9.0),
        ("unit_modes_seen", "unit", "modes_seen", ("heat", "cool")),
        ("_run_on_after_cooling", "unit", "run_on_after_cooling", True),
        ("_stored_heat_pump_watch", "unit", "stored_watch", {"entity": "climate.x"}),
    ]


async def test_a_coordinator_owns_one_group_and_one_unit_with_the_first_key(hass: HomeAssistant) -> None:
    from custom_components.thriftherm.heat_pumps import FIRST_KEY, HeatPumpGroup, HeatPumpUnit

    await _answering(hass)
    coordinator = (await _setup(hass, options=RELEASED)).runtime_data
    assert FIRST_KEY == "1"
    assert len(coordinator.heat_pump_groups) == 1 and len(coordinator.heat_pump_units) == 1
    group, unit = coordinator.heat_pump_groups[0], coordinator.heat_pump_units[0]
    assert isinstance(group, HeatPumpGroup) and isinstance(unit, HeatPumpUnit)
    assert group.key == unit.key == FIRST_KEY
    assert unit.group is group


@pytest.mark.parametrize(("old", "owner", "attribute", "value"), _names(), ids=[n[0] for n in _names()])
async def test_the_old_names_read_and_write_the_first_unit_or_group(
    hass: HomeAssistant, old: str, owner: str, attribute: str, value: Any
) -> None:
    from custom_components.thriftherm.heat_pumps import HeatPumpGroup, HeatPumpUnit

    await _answering(hass)
    coordinator = (await _setup(hass, options=RELEASED)).runtime_data
    first = coordinator.heat_pump_units[0] if owner == "unit" else coordinator.heat_pump_groups[0]
    # a second one that the old names must never touch
    other_group = HeatPumpGroup("2")
    other_unit = HeatPumpUnit("2", other_group)
    coordinator.heat_pump_groups.append(other_group)
    coordinator.heat_pump_units.append(other_unit)
    other = other_unit if owner == "unit" else other_group
    before = getattr(other, attribute)

    assert getattr(coordinator, old) is getattr(first, attribute)  # read
    setattr(coordinator, old, value)  # write by the old name
    assert getattr(first, attribute) is value and getattr(coordinator, old) is value
    assert getattr(other, attribute) is before  # the second is left alone
    replaced = type(value)() if old in ("cop_map", "heat_pump_tracker") else value
    setattr(first, attribute, replaced)  # write on the owner
    assert getattr(coordinator, old) is replaced


def test_two_groups_and_two_units_share_no_mutable_state() -> None:
    from custom_components.thriftherm.heat_pumps import HeatPumpGroup, HeatPumpUnit

    one, two = HeatPumpGroup("1"), HeatPumpGroup("2")
    assert one.cop_map is not two.cop_map
    one.last_cheaper = "boiler"
    one.source_hold = economics.SourceHold("heat_pump", 3.0)
    assert two.last_cheaper is None and two.source_hold == economics.SourceHold()

    first, second = HeatPumpUnit("1", one), HeatPumpUnit("2", two)
    assert first.group is one and second.group is two
    assert first.tracker is not second.tracker  # the run and the lockout are the unit's
    first.tracker.block_until = 12.0
    assert second.tracker.block_until is None
    first.memory = replace(first.memory, last_target=19.5)
    first.call_failures, first.retry_ts, first.gone_since = 2, 99.0, 5.0
    first.modes_seen, first.run_on_after_cooling = ("heat",), True
    first.stored_watch["entity"] = "climate.a"
    assert second.memory == ControlMemory() and second.memory_before == ControlMemory()
    assert (second.call_failures, second.retry_ts, second.gone_since) == (0, 0.0, None)
    assert second.modes_seen == () and second.run_on_after_cooling is False and second.stored_watch == {}


async def _failing_second_unit(hass: HomeAssistant):
    """A coordinator and a hand-made second unit, in its own group, whose climate entity does not answer."""
    from custom_components.thriftherm.heat_pumps import HeatPumpGroup, HeatPumpUnit

    await climate_loaded(hass)
    tries: list[tuple[str, str]] = []

    async def no_answer(call) -> None:
        tries.append((call.service, call.data["entity_id"]))
        raise HomeAssistantError("the unit did not answer")

    for service in ("set_hvac_mode", "set_temperature", "set_fan_mode"):
        hass.services.async_register("climate", service, no_answer)
    coordinator = (await _setup(hass, options=RELEASED)).runtime_data
    hass.states.async_set("climate.second", "off", {**RUNNING, "compressor_frequency": 0})
    group = HeatPumpGroup("2")
    unit = HeatPumpUnit("2", group)
    ago = time.time() - 7200
    unit.memory = ControlMemory(last_hvac_mode="off", last_command_ts=ago, stopped_since_ts=ago, last_target=17.0)
    unit.memory_before = unit.memory
    # as the cycle leaves it: the decision has moved the memory on as if the command went through
    unit.memory = replace(unit.memory, last_hvac_mode="heat", running_since_ts=time.time(), last_target=21.0)
    tries.clear()
    return coordinator, unit, tries


async def test_a_failed_start_of_a_second_unit_changes_only_that_unit(hass: HomeAssistant) -> None:
    coordinator, unit, tries = await _failing_second_unit(hass)
    first, group = coordinator.heat_pump_units[0], coordinator.heat_pump_groups[0]
    before_first = (first.memory, first.memory_before, first.call_failures, first.retry_ts)
    before_group = (first.tracker.block_until, group.last_cheaper, group.source_hold)
    rolled_back = replace(unit.memory_before, last_hvac_mode=None)
    cycle_ts = time.time()
    command = HeatPumpCommand(
        plan="heat", action="start", hvac_mode="heat", target_temp=21.0, fan_mode="auto", load="eco", reason="x"
    )

    await coordinator._async_send_unit_command(unit, "climate.second", command, cycle_ts)

    assert tries and all(entity == "climate.second" for _, entity in tries)
    assert unit.memory == rolled_back  # the start did not happen
    assert unit.call_failures == 1 and unit.retry_ts == cycle_ts + MANUAL_DETECT_GRACE_S
    assert (first.memory, first.memory_before, first.call_failures, first.retry_ts) == before_first
    assert (first.tracker.block_until, group.last_cheaper, group.source_hold) == before_group
    assert not any(entry.get("sent") for entry in coordinator.plan_log.command_log)

    # its next try waits, and a try that waits does not count as a failure
    tries.clear()
    await coordinator._async_send_unit_command(unit, "climate.second", command, cycle_ts + 30)
    assert tries == [] and unit.call_failures == 1 and unit.memory == rolled_back
    # and after the wait it is tried again, and the wait doubles
    await coordinator._async_send_unit_command(unit, "climate.second", command, cycle_ts + MANUAL_DETECT_GRACE_S + 1)
    assert tries and unit.call_failures == 2
    assert unit.retry_ts == cycle_ts + MANUAL_DETECT_GRACE_S + 1 + 2 * MANUAL_DETECT_GRACE_S
    assert first.call_failures == 0 and first.retry_ts == 0.0


async def test_a_stop_of_a_second_unit_that_failed_keeps_its_memory_as_decided(hass: HomeAssistant) -> None:
    coordinator, unit, tries = await _failing_second_unit(hass)
    decided = replace(unit.memory, last_hvac_mode="off", running_since_ts=None)
    unit.memory = decided
    command = HeatPumpCommand(plan="off", action="stop", hvac_mode="off", target_temp=None, fan_mode=None, load="eco", reason="x")

    await coordinator._async_send_unit_command(unit, "climate.second", command, time.time())

    assert tries
    assert unit.memory is decided and unit.call_failures == 0 and unit.retry_ts == 0.0
    assert coordinator.heat_pump_units[0].call_failures == 0
