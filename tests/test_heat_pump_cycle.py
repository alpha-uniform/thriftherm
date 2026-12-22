"""Several heat pump units through the real coordinator: one cycle after the other (docs/PHASE14_HEAT_PUMP_GROUPS.md, step 3).

A group is one outdoor unit, a unit is one indoor unit on it. The decision between the heat pump and the boiler is the
group's, the commands are each unit's.
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from custom_components.thriftherm import persistence
from custom_components.thriftherm.const import (
    CONF_HEAT_PUMP_GROUPS,
    CONF_HEAT_PUMP_MIN_OUTDOOR_TEMP,
    CONF_HEAT_PUMP_SHORTFALL,
    CONF_HEAT_PUMP_UNITS,
    CONF_ROOM_HEAT_PUMP,
    CONF_ROOM_HEAT_PUMP_UNIT,
    CONF_ROOM_KEY,
    CONF_ROOM_NAME,
    CONF_ROOM_PRIORITY,
    CONF_ROOM_TEMP,
    CONF_ROOMS,
    SOURCE_BOILER,
    SOURCE_BOTH,
    SOURCE_HEAT_PUMP,
    STORAGE_KEY,
)
from custom_components.thriftherm.engines import advisor, heat_pump_control
from custom_components.thriftherm.engines.heat_pump_control import MANUAL_DETECT_GRACE_S, ControlMemory
from custom_components.thriftherm.engines.learning import COP_BAND_LEARNED_S, CopBand

from .conftest import climate_loaded
from .test_integration import _setup

RELEASED = {"midea_allow_active_control": True, "boiler_allow_active_control": True, "room_allow_active_control": True}
UNIT = {"temperature": 18, "indoor_temperature": 21, "outdoor_temperature": 4.0, "compressor_frequency": 0, "error_code": 0,
        "hvac_modes": ["off", "heat", "fan_only"], "fan_modes": ["auto", "high", "full"], "fan_mode": "auto"}
CLIMATES = {"1": "climate.midea", "2": "climate.second", "3": "climate.third"}
# a group a heat pump is dearer than the boiler in: its COP estimate is 40 % below the model's
DEAR = {"key": "2", "name": "Dear", "heat_pump_cop_correction_pct": -40}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


def _unit(key: str, group: str = "1", name: str | None = None) -> dict:
    return {"key": key, "name": name or f"Unit {key}", "climate": CLIMATES[key], "group": group}


def _room(key: str, unit: str | None) -> dict:
    row = {
        CONF_ROOM_KEY: key, CONF_ROOM_NAME: key.title(), CONF_ROOM_PRIORITY: 2, CONF_ROOM_TEMP: f"sensor.room_{key}_temp",
        CONF_ROOM_HEAT_PUMP: unit is not None, "comfort_temp": 21.0, "setback_temp": 17.0,
        "schedule_weekday": "00:00-23:59", "schedule_weekend": "00:00-23:59",
    }
    if unit is not None:
        row[CONF_ROOM_HEAT_PUMP_UNIT] = unit
    return row


class Plant:
    """The units' climate entities, what was asked of each, and the coordinator over them."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.calls: list[tuple[str, str]] = []  # (entity, service)
        self.setpoints: list[tuple[str, float]] = []  # (entity, the setpoint it was asked for)
        self.failing: set[str] = set()  # entities that do not answer
        self.gate: dict[str, asyncio.Event] = {}  # an entity whose answer waits for its event
        self.coordinator: Any = None
        self.entry: Any = None

    async def answer(self, call) -> None:
        entity = call.data["entity_id"]
        self.calls.append((entity, call.service))
        if entity in self.gate:
            await self.gate[entity].wait()
        if entity in self.failing:
            raise HomeAssistantError("the unit did not answer")
        state = self.hass.states.get(entity)
        attrs = dict(state.attributes)
        mode = state.state
        if call.service == "set_hvac_mode":
            mode = call.data["hvac_mode"]
        elif call.service == "set_temperature":
            attrs["temperature"] = call.data["temperature"]
            self.setpoints.append((entity, call.data["temperature"]))
        elif call.service == "set_fan_mode":
            attrs["fan_mode"] = call.data["fan_mode"]
        self.hass.states.async_set(entity, mode, attrs, context=call.context)

    def asked(self, entity: str) -> list[str]:
        return [service for who, service in self.calls if who == entity]


async def _plant(
    hass: HomeAssistant, rooms: dict[str, tuple[float, str | None]], units=(), groups=(), options: dict | None = None,
    states: dict[str, dict] | None = None,
) -> Plant:
    """Rooms: key -> (temperature, the unit that serves it, None for radiators only). Every unit off for two hours."""
    plant = Plant(hass)
    await climate_loaded(hass)
    for service in ("set_hvac_mode", "set_temperature", "set_fan_mode"):
        hass.services.async_register("climate", service, plant.answer)
    for key, (temperature, _) in rooms.items():
        hass.states.async_set(f"sensor.room_{key}_temp", str(temperature))
    config = {
        **RELEASED, CONF_ROOMS: [_room(key, unit) for key, (_, unit) in rooms.items()],
        CONF_HEAT_PUMP_UNITS: list(units), CONF_HEAT_PUMP_GROUPS: list(groups), **(options or {}),
    }
    plant.entry = await _setup(hass, options=config)
    coordinator = plant.entry.runtime_data
    for key, entity in CLIMATES.items():
        attrs = (states or {}).get(key, UNIT)
        hass.states.async_set(entity, "off", attrs)
    coordinator.set_control_mode("active")
    ago = time.time() - 7200
    for unit in coordinator.heat_pump_units:
        unit.memory = ControlMemory(last_hvac_mode="off", last_command_ts=ago, stopped_since_ts=ago)
    plant.coordinator = coordinator
    plant.calls.clear()
    return plant


async def _cycles(plant: Plant, freezer, n: int, seconds: int = 60) -> None:
    for _ in range(n):
        await plant.coordinator.async_refresh()
        freezer.tick(timedelta(seconds=seconds))


# ---------------------------------------------------------------------------------------- (1) two groups, one unit each


async def test_two_groups_one_cheaper_than_gas_and_one_dearer_the_boiler_runs_for_the_dearer_ones_rooms_only(
    hass: HomeAssistant,
) -> None:
    plant = await _plant(
        hass, {"bath": (18.5, "1"), "bed": (17.0, "2"), "living": (21.5, None)},
        units=[_unit("2", group="2", name="Bedroom")], groups=[DEAR], options={CONF_HEAT_PUMP_SHORTFALL: "alone"},
    )
    await plant.coordinator.async_refresh()
    data = plant.coordinator.data

    assert data["econ"].cheaper_source == SOURCE_HEAT_PUMP  # the first group
    second = data["further_units"]["2"]
    assert second["econ"].cheaper_source == SOURCE_BOILER  # its group is dearer than gas
    assert data["midea_command"].action == "start" and hass.states.get("climate.midea").state == "heat"
    assert second["command"].action != "start"
    assert plant.asked("climate.second") == [] and hass.states.get("climate.second").state == "off"
    # one source for the boiler: it is wanted, for the bedroom only (the bath is left to its unit)
    assert data["advice"].source == SOURCE_BOTH
    boiler = data["boiler_command"]
    assert boiler.plan == "heat" and boiler.calling_rooms == 1
    assert data["rooms"]["bed"].boiler_call == "calling" and data["rooms"]["living"].boiler_call != "calling"



async def test_the_result_of_two_groups_keeps_the_first_unit_s_keys_and_names_the_further_ones(hass: HomeAssistant) -> None:
    plant = await _plant(
        hass, {"bath": (18.5, "1"), "bed": (17.0, "2"), "living": (21.5, None)},
        units=[_unit("2", group="2", name="Bedroom")], groups=[DEAR],
    )
    coordinator = plant.coordinator
    await coordinator.async_refresh()
    data = coordinator.data

    assert data["midea_rooms"] == ["bath"]  # the first unit's rooms
    further = data["further_units"]
    assert set(further) == {"2"}
    assert set(further["2"]) == {
        "name", "group", "group_name", "rooms", "result", "command", "econ", "decision_cop", "decision_cop_basis", "blocked",
        "resting", "latched_setpoint_c", "cop", "measured", "defrost",
    }
    assert (further["2"]["name"], further["2"]["group"], further["2"]["group_name"]) == ("Bedroom", "2", "Dear")
    assert further["2"]["rooms"] == ["bed"]
    assert further["2"]["decision_cop"] == pytest.approx(2.006) and further["2"]["decision_cop_basis"] == "prior"
    assert data["decision_cop"] == pytest.approx(3.344)
    # the choice is each group's own, and kept by it from cycle to cycle
    assert [g.last_cheaper for g in coordinator.heat_pump_groups] == [SOURCE_HEAT_PUMP, SOURCE_BOILER]
    # the merged advice says which unit a reason about the heat pump is about
    said = {r.code: dict(r.params).get("unit") for r in data["advice"].reasons if r.code.startswith("cop_")}
    assert said == {"cop_above_break_even": "midea", "cop_below_break_even": "Dear"}  # the economics are the group's


async def test_a_units_advice_counts_its_own_rooms_and_the_radiators_only(hass: HomeAssistant) -> None:
    """The bathroom is warm and its unit's group is the cheaper: nothing asks for it. The bedroom is cold and its group is
    the dearer: the boiler. The cheaper group must not be taken to heat the bedroom."""
    plant = await _plant(
        hass, {"bath": (21.5, "1"), "bed": (17.0, "2"), "living": (21.5, None)},
        units=[_unit("2", group="2", name="Bedroom")], groups=[DEAR],
    )
    await plant.coordinator.async_refresh()
    data = plant.coordinator.data
    assert data["advice"].source == SOURCE_BOILER
    codes = [(r.code, dict(r.params).get("unit")) for r in data["advice"].reasons]
    assert ("cop_below_break_even", "Dear") in codes  # said for the group
    assert not any(code in ("cop_above_break_even", "heat_pump_cheaper") for code, _ in codes)
    assert data["midea_command"].action == "none" and data["further_units"]["2"]["command"].action == "none"
    assert plant.calls == []


async def test_a_room_is_preheated_at_the_rate_of_its_own_unit_and_its_own_group(hass: HomeAssistant, freezer) -> None:
    plant = await _plant(
        hass, {"bath": (18.5, "1"), "bed": (17.0, "2"), "living": (21.5, None)},
        units=[_unit("2", group="2", name="Bedroom")], groups=[DEAR],
    )
    await _cycles(plant, freezer, 2)
    rooms = plant.coordinator.data["snapshot"].rooms
    assert rooms["bath"].preheat_by_heat_pump is True  # its group is the cheaper, and its unit may heat
    assert rooms["bed"].preheat_by_heat_pump is False  # its group is the dearer: the boiler heats it


async def test_with_both_groups_cheaper_the_boiler_is_blocked(hass: HomeAssistant, freezer) -> None:
    plant = await _plant(
        hass, {"bath": (18.5, "1"), "bed": (17.0, "2"), "living": (21.5, None)},
        units=[_unit("2", group="2", name="Bedroom")], groups=[{"key": "2"}], options={CONF_HEAT_PUMP_SHORTFALL: "alone"},
    )
    await plant.coordinator.async_refresh()
    data = plant.coordinator.data
    assert data["econ"].cheaper_source == data["further_units"]["2"]["econ"].cheaper_source == SOURCE_HEAT_PUMP
    assert data["midea_command"].action == data["further_units"]["2"]["command"].action == "start"
    assert data["advice"].source == SOURCE_HEAT_PUMP
    freezer.tick(timedelta(seconds=700))  # past the boiler's minimum time in a state
    await plant.coordinator.async_refresh()
    assert plant.coordinator.data["boiler_command"].plan == "block"  # nobody needs it


async def test_a_group_with_its_own_least_outdoor_temperature_blocks_its_unit_alone(hass: HomeAssistant) -> None:
    plant = await _plant(
        hass, {"bath": (18.5, "1"), "bed": (17.0, "2"), "living": (21.5, None)},
        units=[_unit("2", group="2", name="Bedroom")], groups=[{"key": "2", CONF_HEAT_PUMP_MIN_OUTDOOR_TEMP: 10.0}],
        options={CONF_HEAT_PUMP_SHORTFALL: "alone"},
    )
    await plant.coordinator.async_refresh()
    data = plant.coordinator.data
    assert data["midea_command"].action == "start"  # 4 °C outside is fine for the first group
    second = data["further_units"]["2"]
    assert second["blocked"] == "outdoor_too_cold" and second["command"].action == "none"
    assert plant.asked("climate.second") == []
    assert data["rooms"]["bed"].boiler_call == "calling" and data["boiler_command"].plan == "heat"
    assert data["boiler_command"].calling_rooms == 1


# ---------------------------------------------------------------------------------------- (2) one group, three units


async def test_three_units_on_one_outdoor_unit_start_and_rest_each_by_its_own_rooms(hass: HomeAssistant, freezer) -> None:
    plant = await _plant(
        hass, {"bath": (18.5, "1"), "bed": (22.5, "2"), "kitchen": (18.0, "3"), "living": (21.5, None)},
        units=[_unit("2", name="Bedroom"), _unit("3", name="Kitchen")],
    )
    coordinator = plant.coordinator
    first, second, third = coordinator.heat_pump_units
    assert first.group is second.group is third.group

    await coordinator.async_refresh()
    data = coordinator.data
    further = data["further_units"]
    actions = [data["midea_command"].action, further["2"]["command"].action, further["3"]["command"].action]
    assert actions == ["start", "none", "start"]
    assert hass.states.get("climate.midea").state == "heat" and hass.states.get("climate.third").state == "heat"
    assert hass.states.get("climate.second").state == "off" and plant.asked("climate.second") == []  # its room is warm
    assert [u.memory.running_since_ts is not None for u in coordinator.heat_pump_units] == [True, False, True]
    assert [entry.get("unit") for entry in coordinator.plan_log.command_log if entry["action"] == "start"] == [None, "3"]
    assert all(entry["sent"] for entry in coordinator.plan_log.command_log)

    # the bedroom turns cold, the bathroom warm: the second starts, the first rests, the third runs on
    hass.states.async_set("sensor.room_bath_temp", "22.5")
    hass.states.async_set("sensor.room_bed_temp", "18.0")
    plant.calls.clear()
    await _cycles(plant, freezer, 6, 600)  # past the minimum run time
    assert hass.states.get("climate.second").state == "heat"
    assert second.memory.running_since_ts is not None and not second.memory.resting
    assert first.memory.resting and first.memory.last_target == 17.0  # at its floor
    assert hass.states.get("climate.midea").attributes["temperature"] == 17.0
    assert not third.memory.resting and hass.states.get("climate.third").attributes["temperature"] == 21.5
    assert plant.asked("climate.third") == []  # nothing more was asked of it
    assert coordinator.data["further_units"]["2"]["resting"] is False
    assert coordinator.data["resting"] is True  # the first unit's, under the old key


async def test_the_cop_is_not_measured_on_a_group_with_several_units_and_the_estimate_decides(
    hass: HomeAssistant, monkeypatch
) -> None:
    seen: list[tuple[str, bool]] = []
    real = heat_pump_control.decide

    def spy(inp, mem):
        seen.append((inp.heat_pump.target_temp is not None and "x", inp.bin_learned))
        return real(inp, mem)

    plant = await _plant(
        hass, {"bath": (18.5, "1"), "bed": (17.0, "2"), "living": (21.5, None)}, units=[_unit("2", name="Bedroom")]
    )
    coordinator = plant.coordinator
    monkeypatch.setattr(heat_pump_control, "decide", spy)
    # a table from the time it had one indoor unit is kept, but is not updated on a multi-split and does not decide
    band = CopBand(heat_wh=2500.0, electricity_wh=1000.0, run_s=COP_BAND_LEARNED_S + 1, last_ts=time.time())
    coordinator.cop_map.bands[coordinator.cop_map.bin_of(4.0)] = band
    await coordinator.async_refresh()
    data = coordinator.data

    assert data["cop"].value is None and data["cop"].gate_reasons == ("not_measured",)
    assert data["decision_cop_basis"] == "prior" and data["decision_cop"] != pytest.approx(2.5)
    assert coordinator.heat_pump_units[0].tracker.cop_settled is False
    assert coordinator.heat_pump_units[0].tracker.band_interval is None
    assert coordinator.cop_map.bands == {coordinator.cop_map.bin_of(4.0): band}  # nothing was added
    assert all(learned for _, learned in seen) and len(seen) == 2  # no learning run begins for either unit


async def test_the_cop_of_a_group_with_one_unit_is_measured_as_before(hass: HomeAssistant, monkeypatch) -> None:
    seen: list[bool] = []
    real = heat_pump_control.decide

    def spy(inp, mem):
        seen.append(inp.bin_learned)
        return real(inp, mem)

    plant = await _plant(hass, {"bath": (18.5, "1"), "living": (21.5, None)}, options={
        "midea_intake_temp": "sensor.in", "midea_intake_rh": "sensor.rh", "midea_outlet_temp": "sensor.out",
        "midea_airflow_curve": "300:200,900:700",
    })
    monkeypatch.setattr(heat_pump_control, "decide", spy)
    await plant.coordinator.async_refresh()
    assert "not_measured" not in plant.coordinator.data["cop"].gate_reasons
    assert seen == [False]  # no band learned at 4 °C: a learning run may begin
    assert plant.coordinator.data["further_units"] == {}


async def test_a_lockout_of_one_unit_blocks_every_unit_of_its_group_and_no_other(hass: HomeAssistant) -> None:
    plant = await _plant(
        hass, {"bath": (18.5, "1"), "bed": (17.0, "2"), "kitchen": (17.0, "3"), "living": (21.5, None)},
        units=[_unit("2", name="Bedroom"), _unit("3", group="2", name="Kitchen")], groups=[{"key": "2"}],
    )
    coordinator = plant.coordinator
    coordinator.heat_pump_units[0].tracker.block_until = time.time() + 3600
    coordinator.heat_pump_units[0].tracker.block_reason = "icing_lockout_active"
    await coordinator.async_refresh()
    data = coordinator.data

    assert data["defrost"].block_reason == "icing_lockout_active"
    assert data["further_units"]["2"]["blocked"] == "icing_lockout_active"  # the reason is passed on
    assert data["further_units"]["3"]["blocked"] is None  # another group
    assert data["midea_command"].action != "start" and data["further_units"]["2"]["command"].action != "start"
    assert data["further_units"]["3"]["command"].action == "start"
    assert plant.asked("climate.midea") == [] and plant.asked("climate.second") == []
    assert coordinator.heat_pump_units[1].tracker.block_until is None  # kept by the unit that had it


# ---------------------------------------------------------------------------------------- (3) a call that fails


async def test_a_failing_call_of_one_unit_delays_and_rolls_back_that_unit_and_the_boiler_takes_over_its_rooms(
    hass: HomeAssistant, freezer
) -> None:
    plant = await _plant(
        hass, {"bath": (18.5, "1"), "bed": (17.0, "2"), "living": (21.5, None)}, units=[_unit("2", name="Bedroom")],
        options={CONF_HEAT_PUMP_SHORTFALL: "alone"},
    )
    coordinator = plant.coordinator
    first, second = coordinator.heat_pump_units
    plant.failing.add("climate.second")
    cycle_ts = time.time()

    await coordinator.async_refresh()
    data = coordinator.data
    assert data["midea_command"].action == "start" and data["further_units"]["2"]["command"].action == "start"
    assert plant.asked("climate.second") and hass.states.get("climate.midea").state == "heat"
    # only the second unit's start did not happen
    assert first.memory.running_since_ts is not None and first.call_failures == 0 and first.retry_ts == 0.0
    assert second.memory.running_since_ts is None and second.call_failures == 1
    assert second.retry_ts == pytest.approx(cycle_ts + MANUAL_DETECT_GRACE_S, abs=2)
    sent = {entry.get("unit"): entry["sent"] for entry in coordinator.plan_log.command_log if entry["action"] == "start"}
    assert sent == {None: True, "2": False}

    # its next try waits; meanwhile the boiler heats its room, and only that one (the first unit heats its own)
    freezer.tick(timedelta(seconds=60))
    plant.calls.clear()
    await coordinator.async_refresh()
    data = coordinator.data
    assert plant.asked("climate.second") == [] and second.call_failures == 1
    assert data["further_units"]["2"]["command"].action == "start"  # planned all the same, and held back
    assert data["boiler_command"].plan == "heat" and data["boiler_command"].calling_rooms == 1
    assert data["rooms"]["bed"].boiler_call == "calling"

    # it answers again: after the wait the start goes through, and the boiler is blocked once nobody needs it
    plant.failing.clear()
    freezer.tick(timedelta(seconds=MANUAL_DETECT_GRACE_S))
    await coordinator.async_refresh()
    assert second.memory.running_since_ts is not None and second.call_failures == 0
    assert hass.states.get("climate.second").state == "heat"
    freezer.tick(timedelta(seconds=700))  # past the boiler's minimum time in a state
    await coordinator.async_refresh()
    assert coordinator.data["boiler_command"].plan == "block"


# ---------------------------------------------------------------------------------------- (4) a hand


async def test_a_unit_changed_by_hand_is_left_alone_and_the_others_go_on(hass: HomeAssistant, freezer) -> None:
    plant = await _plant(
        hass, {"bath": (18.5, "1"), "bed": (18.0, "2"), "living": (21.5, None)}, units=[_unit("2", name="Bedroom")]
    )
    coordinator = plant.coordinator
    first, second = coordinator.heat_pump_units
    await _cycles(plant, freezer, 3)
    assert first.memory.running_since_ts is not None and second.memory.running_since_ts is not None

    # somebody turns the second unit up at its remote; later the bathroom is warm
    hass.states.async_set("climate.second", "heat", {**hass.states.get("climate.second").attributes, "temperature": 25})
    await hass.async_block_till_done()
    hass.states.async_set("sensor.room_bath_temp", "22.5")
    hass.states.async_set("sensor.room_bed_temp", "22.5")
    plant.calls.clear()
    await _cycles(plant, freezer, 6, 600)

    assert second.memory.manual_until_ts is not None and second.memory.manual_by == "device"
    assert plant.asked("climate.second") == [] and hass.states.get("climate.second").attributes["temperature"] == 25
    further = coordinator.data["further_units"]["2"]
    assert (further["command"].plan, further["command"].reason) == ("hands_off", "manual_takeover")
    assert first.memory.manual_until_ts is None and first.memory.resting  # the first goes on with its own: it rests
    assert hass.states.get("climate.midea").attributes["temperature"] == 17.0

    # back to automatic ends the time in hand of every unit
    await coordinator.async_clear_override(None)
    assert second.memory.manual_until_ts is None and second.memory.manual_by is None


# ---------------------------------------------------------------------------------------- (5) save and restore


async def test_three_units_are_saved_and_come_back_after_a_restart(hass: HomeAssistant, hass_storage, freezer) -> None:
    plant = await _plant(
        hass, {"bath": (18.5, "1"), "bed": (17.0, "2"), "kitchen": (19.0, "3"), "living": (21.5, None)},
        units=[_unit("2", name="Bedroom"), _unit("3", group="2", name="Kitchen")], groups=[DEAR],
    )
    coordinator, entry = plant.coordinator, plant.entry
    await _cycles(plant, freezer, 3)
    first, second, third = coordinator.heat_pump_units
    assert first.memory.running_since_ts is not None and second.memory.running_since_ts is not None
    assert third.memory.running_since_ts is None  # its group is dearer than gas
    third.tracker.block_until = time.time() + 7200
    third.tracker.block_reason = "icing_lockout_active"
    before = {u.key: u.memory for u in coordinator.heat_pump_units}
    cheaper = [g.last_cheaper for g in coordinator.heat_pump_groups]
    assert cheaper == [SOURCE_HEAT_PUMP, SOURCE_BOILER]
    await coordinator.async_save_store(force=True)

    stored = json.loads(json.dumps(hass_storage[f"{STORAGE_KEY}.{entry.entry_id}"]["data"]))
    assert set(stored["heat_pump_units"]) == {"2", "3"} and set(stored["heat_pump_groups"]) == {"2"}
    assert stored["heat_pump_units"]["2"]["control_memory"] == before["2"].to_storage()
    assert stored["heat_pump_units"]["3"]["block_until"] == third.tracker.block_until
    assert stored["heat_pump_units"]["2"]["watch"]["entity"] == "climate.second"
    assert stored["heat_pump_groups"]["2"]["last_cheaper"] == SOURCE_BOILER

    # a restart: the entry is loaded anew from what the store holds
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    again = entry.runtime_data
    assert again is not coordinator and len(again.heat_pump_units) == 3 and len(again.heat_pump_groups) == 2
    for unit in again.heat_pump_units:
        assert unit.memory.running_since_ts == before[unit.key].running_since_ts
        assert unit.memory.last_target == before[unit.key].last_target
        assert unit.memory.last_hvac_mode == before[unit.key].last_hvac_mode
    assert again.heat_pump_units[2].tracker.block_until == pytest.approx(third.tracker.block_until)
    assert again.heat_pump_units[2].tracker.block_reason == "icing_lockout_active"
    assert [g.last_cheaper for g in again.heat_pump_groups] == cheaper
    # and stored again as it was
    await again.async_save_store(force=True)
    saved = hass_storage[f"{STORAGE_KEY}.{entry.entry_id}"]["data"]
    assert set(saved["heat_pump_units"]) == {"2", "3"} and set(saved["heat_pump_groups"]) == {"2"}
    assert persistence.to_store(again)["heat_pump_units"]["2"]["climate"] == "climate.second"


# ---------------------------------------------------------------------------------------- (6) one unit only


async def test_with_one_unit_the_advice_is_not_merged_but_the_unit_s_own_and_there_are_no_further_units(
    hass: HomeAssistant, monkeypatch
) -> None:
    calls: list[tuple[list, Any]] = []
    real = advisor.merge

    def spy(advices):
        merged = real(advices)
        calls.append((list(advices), merged))
        return merged

    plant = await _plant(hass, {"bath": (18.5, "1"), "living": (21.5, None)})
    monkeypatch.setattr(advisor, "merge", spy)
    await plant.coordinator.async_refresh()
    data = plant.coordinator.data

    assert data["further_units"] == {}
    assert len(calls) == 1 and len(calls[0][0]) == 1
    (_, _, own), merged = calls[0][0][0], calls[0][1]
    assert merged is own and data["advice"] is own
    assert not any(dict(r.params).get("unit") for r in data["advice"].reasons)  # no reason names a unit
    assert data["snapshot"].further_heat_pumps == {}


# ---------------------------------------------------------------------------------------- the commands go side by side


async def test_a_unit_that_does_not_answer_does_not_hold_up_the_others(hass: HomeAssistant) -> None:
    plant = await _plant(
        hass, {"bath": (18.5, "1"), "bed": (17.0, "2"), "kitchen": (17.0, "3"), "living": (21.5, None)},
        units=[_unit("2", name="Bedroom"), _unit("3", name="Kitchen")],
    )
    plant.gate["climate.second"] = asyncio.Event()  # its call hangs until it is let go
    cycle = hass.async_create_task(plant.coordinator.async_refresh())
    for _ in range(100):  # the others are through while it still waits
        await asyncio.sleep(0)
        if hass.states.get("climate.midea").state == "heat" and hass.states.get("climate.third").state == "heat":
            break
    assert hass.states.get("climate.midea").state == "heat" and hass.states.get("climate.third").state == "heat"
    assert plant.asked("climate.second") and not cycle.done()
    plant.gate["climate.second"].set()
    await cycle
    assert hass.states.get("climate.second").state == "heat"
    assert all(u.memory.running_since_ts is not None for u in plant.coordinator.heat_pump_units)


async def test_a_failed_evaluation_puts_the_memory_of_every_unit_back(hass: HomeAssistant, monkeypatch) -> None:
    plant = await _plant(
        hass, {"bath": (18.5, "1"), "bed": (17.0, "2"), "kitchen": (17.0, "3"), "living": (21.5, None)},
        units=[_unit("2", name="Bedroom"), _unit("3", name="Kitchen")],
    )
    coordinator = plant.coordinator
    before = [unit.memory for unit in coordinator.heat_pump_units]
    real = coordinator._evaluate
    moved: list[Any] = []

    def broken(snapshot):
        real(snapshot)  # the decisions move each memory on as if their commands went out
        moved.extend(unit.memory for unit in coordinator.heat_pump_units)
        raise RuntimeError("the evaluation broke")

    monkeypatch.setattr(coordinator, "_evaluate", broken)
    await coordinator.async_refresh()
    assert all(after is not was for after, was in zip(moved, before, strict=True))
    assert [unit.memory for unit in coordinator.heat_pump_units] == before
    assert all(unit.memory is was for unit, was in zip(coordinator.heat_pump_units, before, strict=True))
    assert plant.calls == []  # and nothing went out


# ---------------------------------------------------------------------------------------- letting go


async def test_every_unit_is_let_go_of_when_the_control_leaves_active_or_home_assistant_stops(hass: HomeAssistant) -> None:
    plant = await _plant(
        hass, {"bath": (18.5, "1"), "bed": (17.0, "2"), "living": (21.5, None)}, units=[_unit("2", name="Bedroom")]
    )
    coordinator = plant.coordinator
    boosted = {**UNIT, "temperature": 30}
    now = time.time()

    def running_at_boost() -> None:
        for unit, entity in zip(coordinator.heat_pump_units, ("climate.midea", "climate.second"), strict=True):
            hass.states.async_set(entity, "heat", boosted)
            unit.memory = ControlMemory(
                running_since_ts=now - 300, last_hvac_mode="heat", last_target=30.0, last_command_ts=now - 300
            )
        plant.calls.clear()

    running_at_boost()
    await coordinator.async_let_go_of_heat_pump()
    assert hass.states.get("climate.midea").attributes["temperature"] == 17.0
    assert hass.states.get("climate.second").attributes["temperature"] == 17.0
    assert [u.memory.last_target for u in coordinator.heat_pump_units] == [17.0, 17.0]

    running_at_boost()
    coordinator.set_control_mode("shadow")  # the control leaves active: each unit's run is let go of after the cycle
    await hass.async_block_till_done()
    assert hass.states.get("climate.midea").attributes["temperature"] == 17.0
    assert hass.states.get("climate.second").attributes["temperature"] == 17.0

    # one unit alone, with its own memory
    coordinator.set_control_mode("active")
    running_at_boost()
    await coordinator.async_let_go_of_heat_pump(unit=coordinator.heat_pump_units[1])
    assert hass.states.get("climate.second").attributes["temperature"] == 17.0
    assert hass.states.get("climate.midea").attributes["temperature"] == 30


async def test_home_assistant_stopping_sets_each_unit_to_the_target_of_its_own_rooms(hass: HomeAssistant) -> None:
    plant = await _plant(
        hass, {"bath": (18.5, "1"), "bed": (17.0, "2"), "living": (21.5, None)}, units=[_unit("2", name="Bedroom")]
    )
    coordinator = plant.coordinator
    coordinator._own_targets = {"bath": 21.0, "bed": 19.0, "living": 22.0}
    now = time.time()
    for unit, entity in zip(coordinator.heat_pump_units, ("climate.midea", "climate.second"), strict=True):
        hass.states.async_set(entity, "heat", {**UNIT, "temperature": 30})
        unit.memory = ControlMemory(
            running_since_ts=now - 300, last_hvac_mode="heat", last_target=30.0, last_command_ts=now - 300
        )
    await coordinator.async_let_go_of_heat_pump(to_rooms_target=True)
    assert hass.states.get("climate.midea").attributes["temperature"] == 21.0
    assert hass.states.get("climate.second").attributes["temperature"] == 19.0


async def test_in_the_cooling_season_the_further_units_are_run_as_in_the_mode_off(hass: HomeAssistant, monkeypatch) -> None:
    from custom_components.thriftherm import const

    monkeypatch.setattr(const, "COOLING_PREVIEW", True)
    plant = await _plant(
        hass, {"bath": (25.0, "1"), "bed": (25.0, "2"), "living": (21.5, None)}, units=[_unit("2", name="Bedroom")],
        options={"heat_pump_cooling_allowed": True},
    )
    coordinator = plant.coordinator
    coordinator.season = "cooling"
    assert coordinator.cooling_season
    await coordinator.async_refresh()
    data = coordinator.data
    assert data["further_units"]["2"]["command"].plan == "disabled" and data["further_units"]["2"]["command"].action == "none"
    assert plant.asked("climate.second") == [] and hass.states.get("climate.second").state == "off"
    assert data["midea_command"].plan != "disabled"  # cooling stays with the first unit


async def test_a_further_unit_heating_when_the_season_turns_to_cooling_is_stopped_and_then_left_alone(
    hass: HomeAssistant, monkeypatch, freezer
) -> None:
    """Cooling stays with the first unit, but a heating run of ours on another is ended by the change of season, with its
    fan run-on, and not left to heat at its last setpoint for the whole summer."""
    from custom_components.thriftherm import const

    monkeypatch.setattr(const, "COOLING_PREVIEW", True)
    plant = await _plant(
        hass, {"bath": (25.0, "1"), "bed": (25.0, "2"), "living": (21.5, None)}, units=[_unit("2", name="Bedroom")],
        options={"heat_pump_cooling_allowed": True},
    )
    coordinator = plant.coordinator
    now = time.time()
    hass.states.async_set("climate.second", "heat", {**UNIT, "temperature": 21.0})
    coordinator.heat_pump_units[1].memory = ControlMemory(
        running_since_ts=now - 3600, last_hvac_mode="heat", last_target=21.0, last_command_ts=now - 3600
    )
    plant.calls.clear()
    coordinator.season = "cooling"
    await _cycles(plant, freezer, 1)
    assert coordinator.data["further_units"]["2"]["command"].action == "stop"
    assert "set_hvac_mode" in plant.asked("climate.second")
    assert hass.states.get("climate.second").state in ("off", "fan_only")
    assert coordinator.heat_pump_units[1].memory.running_since_ts is None
    # the run-on ends and the unit is off; after that nothing is asked of it, and it is never cooled
    await _cycles(plant, freezer, 30)
    assert hass.states.get("climate.second").state == "off"
    plant.calls.clear()
    await _cycles(plant, freezer, 3)
    assert plant.asked("climate.second") == []
    assert coordinator.data["further_units"]["2"]["command"].plan == "disabled"


async def test_a_further_unit_that_somebody_runs_by_hand_in_the_cooling_season_is_left_alone(
    hass: HomeAssistant, monkeypatch
) -> None:
    from custom_components.thriftherm import const

    monkeypatch.setattr(const, "COOLING_PREVIEW", True)
    plant = await _plant(
        hass, {"bath": (25.0, "1"), "bed": (25.0, "2"), "living": (21.5, None)}, units=[_unit("2", name="Bedroom")],
        options={"heat_pump_cooling_allowed": True},
    )
    coordinator = plant.coordinator
    hass.states.async_set("climate.second", "cool", {**UNIT, "temperature": 24.0})
    coordinator.season = "cooling"
    plant.calls.clear()
    await coordinator.async_refresh()
    assert plant.asked("climate.second") == [] and hass.states.get("climate.second").state == "cool"


async def test_a_unit_taken_out_of_the_configuration_is_let_go_of_by_the_reload(hass: HomeAssistant) -> None:
    plant = await _plant(
        hass, {"bath": (18.5, "1"), "bed": (17.0, "2"), "living": (21.5, None)}, units=[_unit("2", name="Bedroom")]
    )
    coordinator, entry = plant.coordinator, plant.entry
    now = time.time()
    for unit, entity in zip(coordinator.heat_pump_units, ("climate.midea", "climate.second"), strict=True):
        hass.states.async_set(entity, "heat", {**UNIT, "temperature": 30})
        unit.memory = ControlMemory(
            running_since_ts=now - 300, last_hvac_mode="heat", last_target=30.0, last_command_ts=now - 300
        )
    options = {key: value for key, value in entry.options.items() if key != CONF_HEAT_PUMP_UNITS}
    hass.config_entries.async_update_entry(entry, options=options)  # the second unit is gone: the entry loads anew
    await hass.async_block_till_done()
    assert len(entry.runtime_data.heat_pump_units) == 1
    # nobody goes on with the second unit, and nobody sets it down but the let-go of the run before
    assert hass.states.get("climate.second").attributes["temperature"] == 17.0


async def test_a_unit_added_by_the_reload_leaves_the_runs_of_the_units_that_stay_alone(hass: HomeAssistant) -> None:
    """The let-go of the run before is per unit: those that go on in the new run keep their quick heat-up."""
    plant = await _plant(
        hass, {"bath": (18.5, "1"), "bed": (17.0, "2"), "living": (21.5, None)}, units=[_unit("2", name="Bedroom")]
    )
    coordinator, entry = plant.coordinator, plant.entry
    now = time.time()
    for unit, entity in zip(coordinator.heat_pump_units, ("climate.midea", "climate.second"), strict=True):
        hass.states.async_set(entity, "heat", {**UNIT, "temperature": 30})
        unit.memory = ControlMemory(
            running_since_ts=now - 300, last_hvac_mode="heat", last_target=30.0, last_command_ts=now - 300
        )
    plant.calls.clear()
    plant.setpoints.clear()
    options = {**entry.options, CONF_HEAT_PUMP_UNITS: [_unit("2", name="Bedroom"), _unit("3", name="Study")]}
    hass.config_entries.async_update_entry(entry, options=options)  # a third unit: the entry loads anew
    await hass.async_block_till_done()
    assert len(entry.runtime_data.heat_pump_units) == 3
    # the two that stay were not set down by the let-go of the run before (the new run decides on its own: 17 is the let-go's)
    assert 17.0 not in {value for _entity, value in plant.setpoints}


async def test_a_unit_that_changes_its_climate_is_let_go_of_by_the_reload_and_the_others_are_not(hass: HomeAssistant) -> None:
    plant = await _plant(
        hass, {"bath": (18.5, "1"), "bed": (17.0, "2"), "living": (21.5, None)}, units=[_unit("2", name="Bedroom")]
    )
    coordinator, entry = plant.coordinator, plant.entry
    now = time.time()
    for unit, entity in zip(coordinator.heat_pump_units, ("climate.midea", "climate.second"), strict=True):
        hass.states.async_set(entity, "heat", {**UNIT, "temperature": 30})
        unit.memory = ControlMemory(
            running_since_ts=now - 300, last_hvac_mode="heat", last_target=30.0, last_command_ts=now - 300
        )
    plant.setpoints.clear()
    options = {**entry.options, CONF_HEAT_PUMP_UNITS: [{**_unit("2", name="Bedroom"), "climate": "climate.third"}]}
    hass.config_entries.async_update_entry(entry, options=options)
    await hass.async_block_till_done()
    # nobody goes on with the second unit's old entity: set down; the first unit is not
    assert ("climate.second", 17.0) in plant.setpoints and ("climate.midea", 17.0) not in plant.setpoints


async def test_a_learning_reset_forgets_what_every_unit_learned_and_leaves_what_protects_it(hass: HomeAssistant) -> None:
    plant = await _plant(
        hass, {"bath": (18.5, "1"), "bed": (17.0, "2"), "living": (21.5, None)}, units=[_unit("2", name="Bedroom")]
    )
    coordinator = plant.coordinator
    for unit in coordinator.heat_pump_units:
        unit.memory = replace(unit.memory, learning_bins=((0, 1.0),), learning_until_ts=time.time() + 600)
        unit.memory_before = unit.memory
        unit.tracker.cop_samples = [(time.time(), 3.0)]
    coordinator.heat_pump_units[1].tracker.block_until = time.time() + 3600
    await coordinator.async_reset_learning(["heat_pump"])
    for unit in coordinator.heat_pump_units:
        assert unit.memory.learning_bins == () and unit.memory.learning_until_ts is None
        assert unit.memory_before.learning_bins == () and unit.tracker.cop_samples == []
    assert coordinator.heat_pump_units[1].tracker.block_until is not None  # a lockout protects the unit and stays


# ---------------------------------------------------------------------------------------- the safety


async def test_a_further_unit_that_is_away_is_listed_by_its_key_and_degrades_nothing(hass: HomeAssistant) -> None:
    plant = await _plant(
        hass, {"bath": (18.5, "1"), "bed": (17.0, "2"), "living": (21.5, None)}, units=[_unit("2", name="Bedroom")]
    )
    coordinator = plant.coordinator
    coordinator._arrived = {"outdoor", "boiler_flow", "heat_pump", "heat_pump:2"}
    hass.states.async_set("climate.second", "unavailable")
    coordinator.heat_pump_units[1].gone_since = time.time() - 300
    await coordinator.async_refresh()
    safety = coordinator.data["safety"]
    assert "midea_unit_unavailable:2" in safety.issues and "midea_unavailable" not in safety.issues
    assert safety.state == "ok"
    # the first unit goes on: nothing of the second is asked, and the boiler is not blocked by its absence
    assert plant.asked("climate.second") == []
    assert coordinator.data["midea_command"].action == "start"
    assert coordinator.data["further_units"]["2"]["result"].run_state == "unavailable"
