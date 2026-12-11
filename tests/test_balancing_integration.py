"""The balancing run in the coordinator (plan Abgleich §6): targets over the schedules, a paused learning, the end."""

from __future__ import annotations

from dataclasses import replace

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.thriftherm import persistence
from custom_components.thriftherm.const import CONF_ROOMS, CTRL_ACTIVE, DOMAIN
from custom_components.thriftherm.engines import balancing_run as br
from custom_components.thriftherm.engines.boiler_load import LoadLine

from .test_integration import _entry_data, _set_states


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


RELEASED = {"midea_allow_active_control": True, "boiler_allow_active_control": True, "room_allow_active_control": True}


async def _three_rooms(hass: HomeAssistant):
    """The bathroom the heat pump serves, and two rooms the boiler heats: those two take part."""
    _set_states(hass)
    data = _entry_data()
    kitchen = {**data[CONF_ROOMS][1], "key": "kueche", "name": "Küche", "temperature_sensor": "sensor.kitchen_temp"}
    data[CONF_ROOMS].append(kitchen)
    hass.states.async_set("sensor.kitchen_temp", "18.5")
    hass.states.async_set("sensor.living_temp", "18.5")
    entry = MockConfigEntry(domain=DOMAIN, data=data, options=RELEASED, unique_id=DOMAIN, title="Thriftherm")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data
    coordinator.boiler_control_mode = CTRL_ACTIVE
    coordinator._local_hour = lambda ts: 23.0  # at night
    await coordinator.async_refresh()
    return coordinator


async def test_a_run_at_night_sets_the_boiler_rooms_to_comfort_over_their_schedules_and_pauses_the_learning(
    hass: HomeAssistant,
) -> None:
    coordinator = await _three_rooms(hass)
    assert coordinator.balancing_rooms() == ("wohnzimmer", "kueche")
    await coordinator.async_start_balancing_run()
    await coordinator.async_refresh()
    assert coordinator.balancing.phase == br.PREPARING, coordinator.balancing.reason
    assert {k: (o.target, o.by) for k, o in coordinator.overrides.items()} == {
        "wohnzimmer": (18.5, "balancing_run"), "kueche": (18.5, "balancing_run"),
    }
    rooms = coordinator.data["rooms"]
    assert rooms["wohnzimmer"].target_reason == "balancing_run" and rooms["badezimmer"].target_reason != "balancing_run"
    assert "balancing_run" in coordinator.data["learning_blocked_by"]
    assert hass.states.get("sensor.thriftherm_balancing_run").state == br.PREPARING

    await hass.services.async_call(DOMAIN, "stop_balancing_run", {}, blocking=True)
    await coordinator.async_refresh()
    assert coordinator.balancing.phase == br.IDLE and coordinator.balancing.log[-1]["reason"] == "stopped"
    assert not coordinator.overrides and "balancing_run" not in coordinator.data["learning_blocked_by"]


async def test_back_to_automatic_ends_the_run_as_a_change_by_hand(hass: HomeAssistant) -> None:
    coordinator = await _three_rooms(hass)
    await coordinator.async_start_balancing_run()
    await coordinator.async_refresh()
    await coordinator.async_clear_override(None)
    await coordinator.async_refresh()
    assert coordinator.balancing.phase == br.IDLE and coordinator.balancing.reason == "target_changed"


async def test_a_run_refused_says_why(hass: HomeAssistant) -> None:
    coordinator = await _three_rooms(hass)
    coordinator.boiler_control_mode = "shadow"
    await hass.services.async_call(DOMAIN, "start_balancing_run", {}, blocking=True)
    assert coordinator.balancing.phase == br.IDLE and coordinator.balancing.reason == "boiler_control_not_active"
    state = hass.states.get("sensor.thriftherm_balancing_run")
    assert state.attributes["reason"] == "boiler_control_not_active"


async def test_a_restart_ends_a_run_and_its_targets_and_keeps_the_log(hass: HomeAssistant) -> None:
    coordinator = await _three_rooms(hass)
    await coordinator.async_start_balancing_run()
    await coordinator.async_refresh()
    stored = persistence.to_store(coordinator)
    coordinator.overrides.clear()
    coordinator.balancing = br.Run()
    persistence.restore(coordinator, stored)
    assert coordinator.overrides == {} and coordinator.balancing.phase == br.IDLE


async def test_what_a_run_found_is_taken_into_the_lines(hass: HomeAssistant) -> None:
    coordinator = await _three_rooms(hass)
    lines = {f"{cls}:{room}": LoadLine(level_k=level, hours=10.0)
             for cls in ("single", "few", "majority") for room, level in (("wohnzimmer", 8.0), ("kueche", 2.0))}
    coordinator.boiler_memory = replace(coordinator.boiler_memory, lines=lines)
    outdoor = coordinator.data["outdoor_c"]
    run = br.Run(phase=br.RECOVERING, rooms=("wohnzimmer", "kueche"), until_ts=9e12, phase_since_ts=0.0,
                 start_outdoor_c=outdoor, hi_c=40.0, lo_c=38.0, stage=4, failed=True, critical="wohnzimmer")
    coordinator.balancing = run
    coordinator._sync_balancing_overrides(0.0, {"wohnzimmer": 18.5, "kueche": 18.5})
    hass.states.async_set("sensor.living_temp", "18.5")
    await coordinator.async_refresh()
    assert coordinator.balancing.reason == "done", coordinator.balancing.reason
    assert coordinator.boiler_memory.last_adjust_reason == "balancing_run"
    cls = coordinator.boiler_memory.class_in_use or "majority"
    line = coordinator.boiler_memory.lines[f"{cls}:wohnzimmer"]
    assert line.probe_trial and line.level_k < 8.0
    assert coordinator.balancing.log[-1]["result"]["critical"] == "wohnzimmer"


# ------------------------------------------------------------------ review 27.11. (Fable)
async def test_a_run_begins_with_no_room_calling_and_reckons_with_the_curve_and_the_highest_line(hass: HomeAssistant) -> None:
    """Pressed at night in the setback, the boiler blocked: the flow that holds is the curve and the highest line."""
    coordinator = await _three_rooms(hass)
    # the boiler blocked, nothing sent for the rooms: the last command has no flow
    coordinator.data["boiler_command"] = replace(coordinator.data["boiler_command"], flow_for_rooms=None, plan="block")
    inputs = coordinator._balancing_inputs(0.0)
    assert inputs.normal_flow_c is not None and inputs.normal_flow_c >= coordinator.builder.params.boiler_flow_min
    assert inputs.load_class is not None


async def test_a_room_changed_by_hand_or_heating_up_quickly_takes_no_part(hass: HomeAssistant) -> None:
    coordinator = await _three_rooms(hass)
    await coordinator.async_set_override("kueche", 21.0, 60)
    assert coordinator.balancing_rooms() == ("wohnzimmer",)
    await coordinator.async_clear_override(None)
    coordinator.boosts["kueche"] = 9e12
    assert coordinator.balancing_rooms() == ("wohnzimmer",)


async def test_forgetting_what_the_boiler_learned_forgets_the_runs_too(hass: HomeAssistant) -> None:
    coordinator = await _three_rooms(hass)
    coordinator.balancing = br.Run(log=({"ts": 1.0, "reason": "done"},))
    await coordinator.async_reset_learning(["boiler"])
    assert coordinator.balancing.log == ()


async def test_in_the_mode_heat_pump_only_no_run_can_begin(hass: HomeAssistant) -> None:
    """Audit 2026-12: the run's fixed flow released the boiler, which that mode keeps blocked whatever a room asks."""
    coordinator = await _three_rooms(hass)
    assert not coordinator._balancing_inputs(0.0).boiler_blocked_by_mode
    coordinator.set_mode("midea_only")
    assert coordinator._balancing_inputs(0.0).boiler_blocked_by_mode


async def test_at_once_begins_by_evening_even_over_a_run_waiting_for_its_night(hass: HomeAssistant) -> None:
    coordinator = await _three_rooms(hass)
    coordinator._local_hour = lambda ts: 19.5
    await coordinator.async_start_balancing_run()
    assert coordinator.balancing.phase == br.WAITING
    await hass.services.async_call(DOMAIN, "start_balancing_run", {"at_once": True}, blocking=True)
    await coordinator.async_refresh()
    assert coordinator.balancing.phase == br.PREPARING, coordinator.balancing.reason
