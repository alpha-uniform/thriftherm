"""What the coordinator's user actions do: allowed modes, log lines, memory resets, saving."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import replace
from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.common import async_mock_service

from custom_components.thriftherm.coordinator import ThrifthermCoordinator
from custom_components.thriftherm.engines.boiler_control import BoilerMemory
from custom_components.thriftherm.engines.heat_pump_control import ControlMemory
from custom_components.thriftherm.engines.room_control import RoomCtrlMemory
from custom_components.thriftherm.models import Override, SettingChange

from .conftest import climate_loaded
from .test_integration import _setup

RELEASED = {"midea_allow_active_control": True, "boiler_allow_active_control": True, "room_allow_active_control": True}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


async def test_allowed_control_modes_follow_the_release(hass: HomeAssistant) -> None:
    coordinator = (await _setup(hass)).runtime_data
    assert coordinator.control_modes == ["off", "shadow"]
    assert coordinator.boiler_control_modes == ["off", "shadow"]
    assert coordinator.room_control_modes == ["off", "shadow"]
    coordinator.config.update(RELEASED)
    assert coordinator.control_modes == ["off", "shadow", "active"]
    assert coordinator.boiler_control_modes == ["off", "shadow", "active"]
    assert coordinator.room_control_modes == ["off", "shadow", "active"]
    assert coordinator.control_modes is not coordinator.control_modes  # a fresh list every time


@pytest.mark.parametrize(
    ("options", "missing"), [({"midea_climate": None}, "midea_only"), ({"system_type": "none"}, "boiler_only")]
)
async def test_operating_modes_follow_the_installation(hass: HomeAssistant, hass_storage, options: dict, missing: str) -> None:
    """A mode without its heat source (heat pump only without a heat pump, boiler only without one) heats nothing."""
    from homeassistant.exceptions import ServiceValidationError
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    from custom_components.thriftherm.const import DOMAIN, STORAGE_KEY, STORAGE_VERSION

    from .test_integration import _entry_data, _set_states

    # stored while the installation still had that source
    key = f"{STORAGE_KEY}.modes"
    hass_storage[key] = {"version": STORAGE_VERSION, "minor_version": 1, "key": key, "data": {"mode": missing}}
    _set_states(hass)
    entry = MockConfigEntry(
        domain=DOMAIN, data=_entry_data(), options=options, entry_id="modes", unique_id=DOMAIN, title="Thriftherm"
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data

    assert coordinator.mode == "auto"
    assert missing not in coordinator.modes and {"auto", "off", "away"} <= set(coordinator.modes)
    assert hass.states.get("select.thriftherm_operating_mode").attributes["options"] == coordinator.modes
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            "select", "select_option", {"entity_id": "select.thriftherm_operating_mode", "option": missing}, blocking=True
        )
    with pytest.raises(ValueError, match=f"^mode {missing} not offered$"):
        coordinator.set_mode(missing)
    assert coordinator.mode == "auto"


@pytest.mark.parametrize(
    ("setter", "label"),
    [("set_control_mode", "midea"), ("set_boiler_control_mode", "boiler"), ("set_room_control_mode", "room")],
)
async def test_a_mode_that_is_not_released_is_refused(hass: HomeAssistant, setter: str, label: str) -> None:
    coordinator = (await _setup(hass)).runtime_data
    with pytest.raises(ValueError, match=f"^{label} control mode active not allowed$"):
        getattr(coordinator, setter)("active")


async def test_switching_control_modes_logs_resets_and_marks_the_store(hass: HomeAssistant, caplog) -> None:
    coordinator = (await _setup(hass, options=RELEASED)).runtime_data
    coordinator.control_memory = ControlMemory(running_since_ts=1.0, last_hvac_mode="heat", learning_bins=((0, 1.0),))
    coordinator.boiler_memory = BoilerMemory(last_payload="auto;x", last_send_ts=5.0, offset_k=1.5)
    coordinator.room_ctrl_memory["badezimmer"] = RoomCtrlMemory(last_sent_target=21.0)
    coordinator._store_dirty = False
    caplog.clear()

    with caplog.at_level(logging.WARNING, logger="custom_components.thriftherm.coordinator"):
        coordinator.set_control_mode("shadow")  # unchanged: nothing happens
        coordinator.set_boiler_control_mode("shadow")
        coordinator.set_room_control_mode("shadow")
        assert caplog.messages == [] and coordinator._store_dirty is False
        assert coordinator.room_ctrl_memory

        coordinator.set_control_mode("active")
        coordinator.set_boiler_control_mode("off")
        coordinator.set_room_control_mode("active")

    assert caplog.messages == [
        "thriftherm: midea control shadow -> active",
        "thriftherm: boiler control shadow -> off",
        "thriftherm: room control shadow -> active",
    ]
    assert (coordinator.control_mode, coordinator.boiler_control_mode, coordinator.room_control_mode) == ("active", "off", "active")
    assert coordinator.control_memory.running_since_ts is None and coordinator.control_memory.learning_bins == ((0, 1.0),)
    assert coordinator.boiler_memory.last_payload is None and coordinator.boiler_memory.last_send_ts is None
    assert coordinator.boiler_memory.offset_k == 1.5
    assert coordinator.room_ctrl_memory == {}
    assert coordinator._store_dirty is True


async def test_every_user_action_saves_and_refreshes(hass: HomeAssistant) -> None:
    coordinator = (await _setup(hass)).runtime_data
    coordinator._store.async_save = AsyncMock()
    coordinator.async_refresh = AsyncMock(wraps=coordinator.async_refresh)
    actions = [
        lambda: coordinator.async_set_room_temperature("badezimmer", "comfort", 21.5),
        lambda: coordinator.async_boost("badezimmer", 10),
        lambda: coordinator.async_set_override("badezimmer", 22.0, 30),
        lambda: coordinator.async_clear_override("badezimmer"),
        lambda: coordinator.async_set_away(None),
        lambda: coordinator.async_clear_away(),
    ]
    for action in actions:
        coordinator._store.async_save.reset_mock()
        coordinator.async_refresh.reset_mock()
        await action()
        coordinator.async_refresh.assert_awaited_once()
        coordinator._store.async_save.assert_awaited_once()  # the action marked the store dirty
        assert coordinator._store_dirty is False


async def test_override_and_manual_changes_use_the_default_duration(hass: HomeAssistant) -> None:
    coordinator = (await _setup(hass, options={"override_default_min": 45, **RELEASED})).runtime_data
    await coordinator.async_set_override("badezimmer", 22.0, None)
    override = coordinator.overrides["badezimmer"]
    assert override.until_ts - override.set_at_ts == 45 * 60.0 and override.by == "action"

    coordinator.overrides.clear()
    coordinator.room_control_mode = "active"
    coordinator.room_ctrl_memory["wohnzimmer"] = RoomCtrlMemory(last_sent_target=18.5, confirmed=True)
    snapshot = coordinator.data["snapshot"]
    room = replace(snapshot.rooms["wohnzimmer"], trv_target_temp=20.0, thermostat_change=SettingChange(990.0, "device"))
    snapshot = replace(snapshot, rooms={**snapshot.rooms, "wohnzimmer": room})
    adopted = coordinator._adopt_manual_thermostat_changes(snapshot, 1000.0)
    assert coordinator.overrides["wohnzimmer"] == Override(20.0, 1000.0 + 45 * 60.0, 1000.0, "device")
    assert adopted.rooms["wohnzimmer"].override == coordinator.overrides["wohnzimmer"]


async def test_ebusd_topics(hass: HomeAssistant) -> None:
    publish = async_mock_service(hass, "mqtt", "publish")
    coordinator = (await _setup(hass, options={"boiler_ebus_circuit": " bai2 "})).runtime_data
    assert coordinator.boiler_setmode_topic == "ebusd/bai2/SetMode/set"
    publish.clear()
    coordinator._ebus_priority_ts = None
    await coordinator._async_keep_boiler_readings_fresh(0.0, 1_000_000.0)
    assert [(c.data["topic"], c.data["payload"]) for c in publish] == [
        ("ebusd/bai2/FlowTemp/get", "?1"),
        ("ebusd/bai2/ReturnTemp/get", "?1"),
        ("ebusd/bai2/Status01/get", "?1"),
        ("ebusd/bai2/WP/get", "?1"),
        ("ebusd/bai2/Statenumber/get", "?1"),
    ]


async def _off_for_two_hours(hass: HomeAssistant, unit: dict, answer, **learned) -> ThrifthermCoordinator:
    """The unit off for two hours under active control; every call to it goes to `answer`."""
    await climate_loaded(hass)
    for service in ("set_hvac_mode", "set_temperature", "set_fan_mode"):
        hass.services.async_register("climate", service, answer)
    coordinator = (await _setup(hass, options=RELEASED)).runtime_data
    hass.states.async_set("climate.midea", "off", unit)
    coordinator.set_control_mode("active")
    ago = time.time() - 7200
    coordinator.control_memory = ControlMemory(last_hvac_mode="off", last_command_ts=ago, stopped_since_ts=ago, **learned)
    return coordinator


@pytest.mark.parametrize("failing", ["set_hvac_mode", "set_temperature"])
async def test_a_failed_heat_pump_command_does_not_count_as_carried_out(hass: HomeAssistant, freezer, failing: str) -> None:
    """Kept as sent, the start would read as a change by hand two minutes later: 3 h hands off."""
    # the unit shows another setpoint than the one asked for: one it has already is not sent again
    unit = {"temperature": 20, "indoor_temperature": 21, "outdoor_temperature": 4.0, "compressor_frequency": 0, "error_code": 0}
    answering = {"ok": False}
    sent: list[tuple[str, dict]] = []

    async def climate_service(call) -> None:
        if call.service == failing and not answering["ok"]:
            raise HomeAssistantError("the unit did not answer")
        sent.append((call.service, dict(call.data)))
        if call.service == "set_hvac_mode":
            hass.states.async_set("climate.midea", call.data["hvac_mode"], unit)

    coordinator = await _off_for_two_hours(hass, unit, climate_service)
    long_ago = coordinator.control_memory.last_command_ts

    await coordinator.async_refresh()
    assert coordinator.data["midea_command"].action == "start"
    assert coordinator.control_memory.running_since_ts is None  # the start did not happen
    assert coordinator.control_memory.last_command_ts == long_ago
    assert coordinator.plan_log.command_log[-1]["sent"] is False  # the unit did not answer

    answering["ok"] = True
    sent.clear()
    freezer.tick(timedelta(seconds=180))
    await coordinator.async_refresh()
    # sent again, not taken for a hand on the remote; a unit the first call did switch to heating
    # is taken over and only gets what is still missing
    assert coordinator.data["midea_command"].action == ("start" if failing == "set_hvac_mode" else "adjust")
    target = coordinator.data["midea_command"].target_temp
    assert ("set_temperature", {"entity_id": "climate.midea", "temperature": target}) in sent
    assert hass.states.get("climate.midea").state == "heat"
    assert coordinator.control_memory.running_since_ts is not None and coordinator.control_memory.last_hvac_mode == "heat"
    if failing == "set_hvac_mode":
        # the second try is the same command and is not put on record again: the first entry has to say it went out
        starts = [entry for entry in coordinator.data["command_log"] if entry["action"] == "start"]
        assert len(starts) == 1 and starts[-1]["sent"] is True
        assert starts[-1]["ts"] == round(time.time())  # at the time it went out, not at the first try


async def test_the_heat_pump_setpoint_goes_last_and_an_unchanged_fan_mode_is_not_sent(hass: HomeAssistant) -> None:
    """Seen 2026-10-11: setpoint, then fan mode right after it, and the unit kept its old setpoint."""
    from custom_components.thriftherm import executors
    from custom_components.thriftherm.models import HeatPumpCommand

    sent: list[tuple[str, dict]] = []

    async def climate_service(call) -> None:
        sent.append((call.service, {k: v for k, v in call.data.items() if k != "entity_id"}))

    for service in ("set_hvac_mode", "set_temperature", "set_fan_mode"):
        await climate_loaded(hass)
        hass.services.async_register("climate", service, climate_service)
    command = HeatPumpCommand(plan="heat", action="adjust", hvac_mode="heat", target_temp=18.0, fan_mode="auto", load="eco", reason="x")

    hass.states.async_set("climate.unit", "heat", {"temperature": 23, "fan_mode": "auto"})
    assert await executors.async_execute_heat_pump(hass, "climate.unit", command)
    assert sent == [("set_temperature", {"temperature": 18.0})]

    sent.clear()
    hass.states.async_set("climate.unit", "heat", {"temperature": 23, "fan_mode": "high"})
    assert await executors.async_execute_heat_pump(hass, "climate.unit", command)
    assert sent == [("set_fan_mode", {"fan_mode": "auto"}), ("set_temperature", {"temperature": 18.0})]


async def test_the_setpoint_waits_until_the_unit_shows_the_fan_stage(hass: HomeAssistant, monkeypatch) -> None:
    """Seen 2026-10-13: a drying asked for "full" and 22 °C in one go, and the unit stayed on "auto".

    The Midea sends its whole state with every call, as it knew it before the call: the setpoint
    right after the fan stage took the old fan stage along. A setpoint the unit has is not sent.
    """
    from custom_components.thriftherm import executors
    from custom_components.thriftherm.models import HeatPumpCommand

    monkeypatch.setattr(executors, "SHOWN_WAIT_S", 5.0)
    unit = "climate.unit"
    shown_at_setpoint: list[str] = []

    async def set_fan_mode(call) -> None:
        async def answer() -> None:  # the unit shows it a moment later
            await asyncio.sleep(0.3)
            hass.states.async_set(unit, "heat", {**hass.states.get(unit).attributes, "fan_mode": call.data["fan_mode"]})

        hass.async_create_task(answer())

    async def set_temperature(call) -> None:
        shown_at_setpoint.append(hass.states.get(unit).attributes["fan_mode"])

    await climate_loaded(hass)
    hass.services.async_register("climate", "set_fan_mode", set_fan_mode)
    hass.services.async_register("climate", "set_temperature", set_temperature)
    heat = {"plan": "heat", "hvac_mode": "heat", "load": "eco", "reason": "x"}
    command = HeatPumpCommand(action="adjust", target_temp=22.0, fan_mode="full", **heat)

    hass.states.async_set(unit, "heat", {"temperature": 18.5, "fan_mode": "auto", "fan_modes": ["auto", "full"]})
    assert await executors.async_execute_heat_pump(hass, unit, command)
    assert shown_at_setpoint == ["full"]

    shown_at_setpoint.clear()
    hass.states.async_set(unit, "heat", {"temperature": 22.0, "fan_mode": "auto", "fan_modes": ["auto", "full"]})
    assert await executors.async_execute_heat_pump(hass, unit, command)
    assert shown_at_setpoint == []  # the fan stage alone
    await hass.async_block_till_done()
    assert hass.states.get(unit).attributes["fan_mode"] == "full"


async def test_a_unit_gets_only_modes_and_fan_stages_it_offers(hass: HomeAssistant) -> None:
    """Home Assistant refuses the others, and a refused call ended the whole command."""
    from custom_components.thriftherm import executors
    from custom_components.thriftherm.models import HeatPumpCommand

    await climate_loaded(hass)
    sent = {name: async_mock_service(hass, "climate", name) for name in ("set_hvac_mode", "set_fan_mode", "set_temperature")}
    unit = "climate.other_unit"
    hass.states.async_set(unit, "off", {"hvac_modes": ["off", "heat", "cool"], "fan_modes": ["1", "2", "3"], "fan_mode": "2"})
    heat = {"plan": "heat", "hvac_mode": "heat", "load": "eco", "reason": "x"}
    start = HeatPumpCommand(action="start", target_temp=21.0, fan_mode="auto", **heat)
    assert await executors.async_execute_heat_pump(hass, unit, start)
    assert sent["set_fan_mode"] == [] and sent["set_temperature"][-1].data["temperature"] == 21.0  # no "auto" there
    off = {"plan": "off", "target_temp": None, "fan_mode": None, "load": None, "reason": "x"}
    stop = HeatPumpCommand(action="stop", hvac_mode="fan_only", **off)
    assert await executors.async_execute_heat_pump(hass, unit, stop)
    assert sent["set_hvac_mode"][-1].data["hvac_mode"] == "off"  # no fan-only there: switched off at once

    midea = "climate.midea_like"
    offers = {"hvac_modes": ["off", "heat", "fan_only"], "fan_modes": ["auto", "high", "full"], "fan_mode": "auto"}
    hass.states.async_set(midea, "heat", offers)
    assert await executors.async_execute_heat_pump(hass, midea, stop)
    assert sent["set_hvac_mode"][-1].data == {"entity_id": midea, "hvac_mode": "fan_only"}
    adjust = HeatPumpCommand(action="adjust", target_temp=22.0, fan_mode="full", **heat)
    assert await executors.async_execute_heat_pump(hass, midea, adjust)
    assert sent["set_fan_mode"][-1].data == {"entity_id": midea, "fan_mode": "full"}


async def test_a_unit_without_fan_stages_is_started_with_its_setpoint(hass: HomeAssistant) -> None:
    """Home Assistant refuses a fan stage to a unit without any, and the refused call ended the start before its setpoint."""
    from homeassistant.exceptions import ServiceNotSupported

    unit = {"hvac_modes": ["off", "heat"], "temperature": 18, "indoor_temperature": 21, "outdoor_temperature": 4.0,
            "compressor_frequency": 0, "error_code": 0}
    sent: list[str] = []

    async def climate_service(call) -> None:
        if call.service == "set_fan_mode":  # what Home Assistant does for an entity without fan stages
            raise ServiceNotSupported("climate", "set_fan_mode", call.data["entity_id"])
        sent.append(call.service)
        if call.service == "set_hvac_mode":
            hass.states.async_set("climate.midea", call.data["hvac_mode"], unit)

    coordinator = await _off_for_two_hours(hass, unit, climate_service)
    await coordinator.async_refresh()

    assert coordinator.data["midea_command"].action == "start"
    assert "set_temperature" in sent
    assert coordinator.control_memory.running_since_ts is not None


UNIT = {"temperature": 22, "indoor_temperature": 21, "outdoor_temperature": 4.0, "compressor_frequency": 0, "error_code": 0,
        "hvac_modes": ["off", "heat", "fan_only"], "fan_modes": ["auto", "high", "full"], "fan_mode": "auto"}


async def test_a_start_that_keeps_failing_is_not_tried_again_every_cycle(hass: HomeAssistant, freezer) -> None:
    """Sent again each cycle, every try held the cycle up for its timeout; and each was on record as sent."""
    tries: list[str] = []

    async def no_answer(call) -> None:
        tries.append(call.service)
        raise HomeAssistantError("the unit did not answer")

    coordinator = await _off_for_two_hours(hass, UNIT, no_answer)
    tries.clear()
    for _ in range(4):  # four cycles, a minute apart
        await coordinator.async_refresh()
        freezer.tick(timedelta(seconds=60))
    assert len(tries) == 2  # at once, and again after two minutes: not four times
    assert coordinator.control_memory.running_since_ts is None  # and the unit does not count as running
    log = [entry for entry in coordinator.plan_log.command_log if entry["action"] == "start"]
    assert len(log) == 1 and log[0]["sent"] is False  # on record once, and not as sent
    for _ in range(4):  # the next try comes after four more minutes
        await coordinator.async_refresh()
        freezer.tick(timedelta(seconds=60))
    assert len(tries) == 3


async def test_the_boiler_heats_a_room_of_the_heat_pump_while_a_failed_start_waits_for_its_next_try(
    hass: HomeAssistant, freezer
) -> None:
    """The next try waits 2, 4, 8 ... minutes; planned as heating all that time, the unit kept the boiler blocked."""
    async def no_answer(call) -> None:
        raise HomeAssistantError("the unit did not answer")

    async_mock_service(hass, "mqtt", "publish")
    coordinator = await _off_for_two_hours(hass, UNIT, no_answer)
    hass.states.async_set("sensor.living_temp", "19.0")  # only the bathroom is cold, and the unit serves it
    coordinator.set_boiler_control_mode("active")
    plans = []
    for _ in range(11):  # ten minutes, past the boiler's minimum time in a state, with tries after 2 and 6 minutes
        await coordinator.async_refresh()
        plans.append(coordinator.data["boiler_command"].plan)
        freezer.tick(timedelta(seconds=60))

    assert hass.states.get("climate.midea").state == "off"  # the unit never started
    assert coordinator.data["midea_command"].action == "start"  # and is held back until its next try
    assert coordinator.data["rooms"]["badezimmer"].boiler_call == "calling"
    # also not blocked by a try that fails again: the block would last the boiler's minimum time in a state
    assert plans == ["heat"] * 11


async def test_a_learning_reset_made_while_a_heat_pump_command_fails_stays_reset(hass: HomeAssistant) -> None:
    """The failed command put the memory back as it was before the cycle, and the learned bins came back with it."""
    entered, release = asyncio.Event(), asyncio.Event()

    async def slow_no_answer(call) -> None:
        entered.set()
        await release.wait()
        raise HomeAssistantError("the unit did not answer")

    coordinator = await _off_for_two_hours(hass, UNIT, slow_no_answer, learning_bins=((0, time.time() - 99),))
    cycle = hass.async_create_task(coordinator.async_refresh())
    await asyncio.wait_for(entered.wait(), 5)  # the start is on its way, and the unit takes its time
    reset = hass.async_create_task(coordinator.async_reset_learning(["heat_pump"]))
    await asyncio.sleep(0)
    assert coordinator.control_memory.learning_bins == ()  # forgotten at once
    release.set()
    await cycle
    await reset
    await hass.async_block_till_done()

    assert coordinator.data["midea_command"].action == "start"
    assert coordinator.plan_log.command_log[-1]["sent"] is False  # the start did fail
    assert coordinator.last_learning_reset["scopes"] == ["heat_pump"]
    assert coordinator.control_memory.learning_bins == ()


async def test_a_stop_that_went_through_although_it_reported_a_failure_ends_switched_off(hass: HomeAssistant, freezer) -> None:
    """Rolled back, the unit stayed in fan only for good: its own run-on was taken for somebody's mode."""
    lost = {"answers": 1}

    cold = {**UNIT, "indoor_temperature": 17}  # it cannot rest below its own reading: warm rooms stop it

    async def set_mode(call) -> None:
        hass.states.async_set("climate.midea", call.data["hvac_mode"], cold, context=call.context)  # the unit does switch
        if lost["answers"]:
            lost["answers"] -= 1
            raise HomeAssistantError("no answer from the unit")

    await climate_loaded(hass)
    hass.services.async_register("climate", "set_hvac_mode", set_mode)
    coordinator = (await _setup(hass, options={**RELEASED, "midea_fan_run_on_min": 15})).runtime_data
    hass.states.async_set("climate.midea", "heat", cold)
    coordinator.set_control_mode("active")
    now = time.time()
    long_ago = now - 7200
    heating = {"last_hvac_mode": "heat", "last_target": 22.0}
    coordinator.control_memory = ControlMemory(running_since_ts=long_ago, last_command_ts=long_ago, **heating)
    hass.states.async_set("sensor.bath_temp", "24.0")  # warm enough: the unit is to stop
    await coordinator.async_refresh()
    assert coordinator.data["midea_command"].action == "stop"
    assert hass.states.get("climate.midea").state == "fan_only" and coordinator.control_memory.fan_until_ts is not None

    freezer.tick(timedelta(minutes=16))
    await coordinator.async_refresh()
    assert hass.states.get("climate.midea").state == "off"  # the run-on was ours, and it is finished
    assert coordinator.data["midea_command"].reason != "manual_mode_fan_only"


async def test_a_unit_switched_off_by_hand_dries_no_room_while_it_is_left_alone(hass: HomeAssistant) -> None:
    """During the time in hand nothing is sent to the unit: a drying would raise the target for the radiator."""
    coordinator = (await _setup(hass, options=RELEASED)).runtime_data
    hass.states.async_set("climate.midea", "off", UNIT)
    coordinator.set_control_mode("active")
    await coordinator.async_refresh()
    assert coordinator.data["midea"].heating_available is True
    coordinator.control_memory = replace(coordinator.control_memory, manual_until_ts=time.time() + 3600, manual_by="person")
    await coordinator.async_refresh()
    assert coordinator.data["midea"].heating_available is False
    hass.states.async_set("climate.midea", "heat", UNIT)  # left heating by hand: it can dry
    await coordinator.async_refresh()
    assert coordinator.data["midea"].heating_available is True


async def test_our_own_fan_only_is_still_ours_after_a_restart(hass: HomeAssistant) -> None:
    """The "off" after the fan run-on, not taken by the unit, and a restart more than two minutes later:
    nothing told any more that nobody had touched it, and the unit stayed in fan only as somebody's mode."""
    from custom_components.thriftherm import persistence

    coordinator = (await _setup(hass, options=RELEASED)).runtime_data
    hass.states.async_set("climate.midea", "fan_only", UNIT)
    coordinator.set_control_mode("active")
    now = time.time()
    off_sent = ControlMemory(stopped_since_ts=now - 1500, last_command_ts=now - 600, last_hvac_mode="off")
    stored = {"entity": "climate.midea", "since": now - 3600, "last": ["fan_only", 22], "change": None}

    coordinator.control_memory = off_sent  # as today after the restart: watched since the start only
    await coordinator.async_refresh()
    assert coordinator.data["midea_command"].reason == "manual_mode_fan_only"

    coordinator.control_memory = off_sent  # with what the store kept: the unit stands as last seen, nobody touched it
    coordinator._stored_heat_pump_watch = dict(stored)
    coordinator._resume_heat_pump_watch()
    await coordinator.async_refresh()
    command = coordinator.data["midea_command"]
    assert (command.action, command.hvac_mode, command.reason) == ("stop", "off", "not_carried_out")
    assert persistence.to_store(coordinator)["heat_pump_watch"]["since"] == now - 3600  # and the watch goes on

    coordinator.control_memory = off_sent  # the unit was off when last seen: somebody chose fan only meanwhile
    coordinator._stored_heat_pump_watch = {**stored, "last": ["off", 22]}
    coordinator._resume_heat_pump_watch()
    await coordinator.async_refresh()
    assert coordinator.data["midea_command"].reason == "manual_mode_fan_only"


# ---- what the test day of 2026-10-13 showed --------------------------------------------------------


async def _climate_calls(hass: HomeAssistant) -> dict[str, list]:
    await climate_loaded(hass)
    return {name: async_mock_service(hass, "climate", name) for name in ("set_hvac_mode", "set_fan_mode", "set_temperature")}


async def test_a_fan_stage_chosen_by_hand_stays_when_a_setpoint_goes_out(hass: HomeAssistant) -> None:
    """Seen 2026-10-13: "full" chosen by hand stayed for 45 minutes, until the next setpoint of ours put "auto" back."""
    sent = await _climate_calls(hass)
    coordinator = (await _setup(hass, options=RELEASED)).runtime_data
    hass.states.async_set("climate.midea", "heat", {**UNIT, "temperature": 20, "fan_mode": "full"})
    coordinator.set_control_mode("active")
    long_ago = time.time() - 7200
    coordinator.control_memory = ControlMemory(
        running_since_ts=long_ago, last_command_ts=long_ago, last_hvac_mode="heat", last_target=20.0
    )
    await coordinator.async_refresh()
    command = coordinator.data["midea_command"]
    # the hold is set once (its own reading 21 °C, its compressor standing: half a degree above)
    assert (command.action, command.target_temp, command.fan_mode) == ("adjust", 21.5, None)
    assert [call.data["temperature"] for call in sent["set_temperature"]] == [21.5] and sent["set_fan_mode"] == []
    assert coordinator.data["command_log"][-1]["fan"] is None and coordinator.control_memory.manual_until_ts is None


async def test_a_unit_not_loaded_yet_after_a_restart_keeps_its_run_and_gets_nothing_sent(hass: HomeAssistant) -> None:
    """Seen 2026-10-13 after three restarts: taken over anew, an "adjust" to what it had already, the lift clock reset."""
    sent = await _climate_calls(hass)
    coordinator = (await _setup(hass, options=RELEASED)).runtime_data
    coordinator.set_control_mode("active")
    long_ago = time.time() - 7200
    running = ControlMemory(
        running_since_ts=long_ago, last_command_ts=long_ago, phase_since_ts=long_ago,  # its hold, set two hours ago
        last_hvac_mode="heat", last_target=22.0,
    )
    coordinator.control_memory = running
    hass.states.async_set("climate.midea", "unavailable")  # its entity is not loaded yet
    await coordinator.async_refresh()
    assert coordinator.data["midea_command"].reason == "midea_unavailable" and coordinator.control_memory == running
    hass.states.async_set("climate.midea", "heat", UNIT)  # back as it was left: 22 °C
    await coordinator.async_refresh()
    assert coordinator.data["midea_command"].action == "none"
    memory = coordinator.control_memory
    assert (memory.running_since_ts, memory.phase_since_ts) == (long_ago, long_ago)  # the same run, the same hold
    assert not any(entry["sent"] for entry in coordinator.data["command_log"]) and not any(sent.values())


async def test_the_boiler_does_not_take_over_a_room_while_the_running_unit_is_not_loaded_yet(hass: HomeAssistant) -> None:
    """Review 2026-10-14: the unit's run was kept, but the boiler was switched to heat for the bathroom it serves,
    and held there for its minimum time in state after the unit was back."""
    await _climate_calls(hass)
    async_mock_service(hass, "mqtt", "publish")
    coordinator = (await _setup(hass, options=RELEASED)).runtime_data
    coordinator.set_control_mode("active")
    coordinator.set_boiler_control_mode("active")
    long_ago = time.time() - 7200
    coordinator.control_memory = ControlMemory(
        running_since_ts=long_ago, last_command_ts=long_ago, phase_since_ts=long_ago,
        last_hvac_mode="heat", last_target=22.0,
    )
    coordinator.boiler_memory = replace(coordinator.boiler_memory, state="block", state_since_ts=0.0)
    hass.states.async_set("sensor.bath_temp", "20.4")  # 0.6 K below its 21 °C: it calls
    hass.states.async_set("sensor.living_temp", "19.0")
    hass.states.async_set("climate.midea", "unavailable")  # the rooms are known, the unit's entity is not loaded yet
    await coordinator.async_refresh()
    boiler = coordinator.data["boiler_command"]
    assert (boiler.plan, boiler.blockers) == ("hands_off", ("waiting_for_room_data",))
    assert coordinator.boiler_memory.state == "block"  # what was in force before the restart stays

    hass.states.async_set("climate.midea", "heat", UNIT)  # back, heating as before
    await coordinator.async_refresh()
    assert coordinator.data["midea_command"].plan == "heat" and coordinator.data["boiler_command"].plan == "block"


async def test_a_unit_run_by_hand_is_left_alone_while_the_room_sensors_have_not_arrived_after_a_restart(
    hass: HomeAssistant,
) -> None:
    """Review 2026-11-08 (#R5): the unit loaded before the Zigbee room sensors, every room unknown made the safety fall
    back, and the change by hand to heat was ended and the unit stopped. A sensor that was there and went away counts."""
    sent = await _climate_calls(hass)
    coordinator = (await _setup(hass, options=RELEASED)).runtime_data
    coordinator.set_control_mode("active")
    hass.states.async_set("climate.midea", "heat", {**UNIT, "compressor_frequency": 28})
    for sensor in ("sensor.bath_temp", "sensor.living_temp"):
        hass.states.async_set(sensor, "unknown")
    await hass.async_block_till_done()
    now = time.time()
    held = ControlMemory(manual_until_ts=now + 3600, manual_by="person", last_command_ts=now - 600)
    coordinator.control_memory = held
    coordinator._arrived = set()  # as right after a restart: nothing has reported yet
    for calls in sent.values():
        calls.clear()
    await coordinator.async_refresh()
    assert coordinator.data["safety"].state == "fallback"
    command = coordinator.data["midea_command"]
    assert (command.plan, command.reason) == ("hands_off", "manual_takeover") and not any(sent.values())
    assert coordinator.control_memory.manual_until_ts is not None  # the hold stands

    coordinator._arrived = {"room:badezimmer", "room:wohnzimmer"}  # they had reported, and went away again
    await coordinator.async_refresh()
    command = coordinator.data["midea_command"]
    assert (command.action, command.blockers) == ("stop", ("safety_fallback",))


async def test_a_dropout_of_the_running_unit_long_after_the_start_changes_nothing(hass: HomeAssistant) -> None:
    """Review 2026-11-08 (#R6): one cycle with the unit away, long after the start, forgot its run, switched the boiler to
    heat for the bathroom it serves, and the next cycle took the unit over anew and set it."""
    sent = await _climate_calls(hass)
    async_mock_service(hass, "mqtt", "publish")
    coordinator = (await _setup(hass, options=RELEASED)).runtime_data
    coordinator.set_control_mode("active")
    coordinator.set_boiler_control_mode("active")
    coordinator._started_ts -= 3600  # the start's grace is long over
    long_ago = time.time() - 7200
    running = ControlMemory(
        running_since_ts=long_ago, last_command_ts=long_ago, phase_since_ts=long_ago, last_hvac_mode="heat", last_target=22.0,
    )
    coordinator.control_memory = running
    coordinator.boiler_memory = replace(coordinator.boiler_memory, state="block", state_since_ts=0.0)
    hass.states.async_set("sensor.bath_temp", "20.4")  # 0.6 K below its 21 °C: it calls
    hass.states.async_set("sensor.living_temp", "19.0")
    hass.states.async_set("climate.midea", "unavailable")  # its bridge drops out
    await coordinator.async_refresh()
    assert coordinator.data["midea_command"].reason == "midea_unavailable" and coordinator.control_memory == running
    assert coordinator.data["safety"].state != "fallback" and coordinator.boiler_memory.state == "block"

    hass.states.async_set("climate.midea", "heat", UNIT)  # back as it was left: 22 °C
    await coordinator.async_refresh()
    memory = coordinator.control_memory
    assert (memory.running_since_ts, memory.phase_since_ts) == (long_ago, long_ago)  # the same run, the same hold
    assert not sent["set_temperature"] and not sent["set_hvac_mode"]
    assert coordinator.data["midea_command"].plan == "heat" and coordinator.data["boiler_command"].plan == "block"


async def test_a_command_the_unit_has_all_of_already_is_not_on_record_as_sent(hass: HomeAssistant) -> None:
    """The record of commands lists what went out: an "adjust" without a call stood there as sent."""
    sent = await _climate_calls(hass)
    coordinator = (await _setup(hass, options=RELEASED)).runtime_data
    hass.states.async_set("climate.midea", "heat", {**UNIT, "temperature": 21.5})  # the hold: its own 21 °C + half a degree
    coordinator.set_control_mode("active")
    # running, and what was sent is not known (so a command the unit had not carried out is forgotten)
    coordinator.control_memory = ControlMemory(running_since_ts=time.time() - 7200, last_hvac_mode="heat")
    await coordinator.async_refresh()
    assert (coordinator.data["midea_command"].action, coordinator.data["midea_command"].target_temp) == ("adjust", 21.5)
    assert not any(sent.values()) and [entry for entry in coordinator.data["command_log"] if entry["action"] == "adjust"] == []
    assert coordinator.control_memory.last_target == 21.5  # carried out all the same: the unit shows it


async def test_a_heat_pump_that_runs_through_is_named_instead_of_no_room_needing_heat(hass: HomeAssistant) -> None:
    """Read as a fault three times on 2026-10-13: "no room needs heat" while the unit heated, as it is to.

    Held at its least speed it runs through whenever the rooms are warm but not warm enough to rest (2026-10-30).
    """
    await _climate_calls(hass)
    coordinator = (await _setup(hass, options=RELEASED)).runtime_data
    hass.states.async_set("climate.midea", "heat", {**UNIT, "temperature": 20})
    hass.states.async_set("sensor.bath_temp", "21.2")  # every room warm: none calls
    hass.states.async_set("sensor.living_temp", "19.0")
    coordinator.set_control_mode("active")
    long_ago = time.time() - 7200
    coordinator.control_memory = ControlMemory(
        running_since_ts=long_ago, phase_since_ts=long_ago, last_command_ts=long_ago, last_hvac_mode="heat", last_target=20.0
    )
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert (coordinator.data["midea_command"].plan, coordinator.data["midea_command"].action) == ("heat", "none")
    shown = hass.states.get("sensor.thriftherm_decision_reason").attributes
    assert "heat_pump_runs_through" in shown["reason_codes"] and "no_demand" not in shown["reason_codes"]
    assert "heat pump runs through, setpoint 20.0 °C" in shown["reasons"]

    coordinator.set_control_mode("shadow")  # it only plans while the boiler really acts: no room needs heat, as before
    coordinator.set_boiler_control_mode("active")
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert "no_demand" in hass.states.get("sensor.thriftherm_decision_reason").attributes["reason_codes"]


async def test_a_living_room_whose_radiator_stays_cold_learns_no_heat_up_rate_from_the_sun(hass: HomeAssistant, freezer) -> None:
    """In "heat pump only" the unit heats the bathroom and the boiler is blocked: the living room gets no heat."""
    await _climate_calls(hass)
    async_mock_service(hass, "mqtt", "publish")
    coordinator = (await _setup(hass, options=RELEASED)).runtime_data
    hass.states.async_set("climate.midea", "heat", UNIT)
    coordinator.set_control_mode("active")
    coordinator.set_boiler_control_mode("active")
    coordinator.set_mode("midea_only")
    hass.states.async_set("sensor.bath_temp", "21.0")  # nothing calls the unit yet
    await coordinator.async_refresh()
    for step, living in enumerate(("17.0", "17.2", "17.4", "17.6", "17.8", "17.9")):
        freezer.tick(timedelta(minutes=10))
        hass.states.async_set("sensor.bath_temp", "20.6", {"step": step})  # the bathroom calls the unit
        hass.states.async_set("sensor.living_temp", living)  # the afternoon sun warms the living room
        hass.states.async_set("sensor.outdoor", "4.0", {"step": step})
        await coordinator.async_refresh()
        assert coordinator.data["advice"].source == "midea" and coordinator.data["boiler_command"].plan == "block"
    freezer.tick(timedelta(minutes=10))
    hass.states.async_set("sensor.bath_temp", "21.0")  # the bathroom got there: no source is advised any more
    await coordinator.async_refresh()
    assert "wohnzimmer" not in coordinator.heat_rates.rates  # it was 1.08 K/h, with its radiator cold all along




async def test_a_heat_up_counts_for_the_heat_pump_only_with_the_compressor_running_and_no_boost(
    hass: HomeAssistant, freezer
) -> None:
    """Its rates are learned at the least speed it is held at, the one a preheat plans with: neither in the first
    minutes of a run, which may boost, nor in a quick heat-up at 650-930 W."""
    from custom_components.thriftherm.engines.learning import HEAT_BY_HEAT_PUMP

    await _climate_calls(hass)
    async_mock_service(hass, "mqtt", "publish")
    coordinator = (await _setup(hass, options=RELEASED)).runtime_data
    coordinator.set_control_mode("active")
    coordinator.set_boiler_control_mode("active")
    coordinator.set_mode("midea_only")
    hass.states.async_set("climate.midea", "heat", {**UNIT, "temperature": 20, "compressor_frequency": 24})
    hass.states.async_set("sensor.bath_temp", "20.0")
    await coordinator.async_refresh()
    assert coordinator.data["midea_command"].plan == "heat"
    assert "badezimmer" not in coordinator.heat_rates.episodes  # its compressor just started

    freezer.tick(timedelta(minutes=10))
    hass.states.async_set("sensor.bath_temp", "20.1")
    await coordinator.async_refresh()
    assert coordinator.data["boiler_command"].plan == "block"  # the radiators are shut by now
    assert coordinator.heat_rates.episodes["badezimmer"].source == HEAT_BY_HEAT_PUMP
    assert "wohnzimmer" not in coordinator.heat_rates.episodes  # the unit does not reach it, its radiator is cold

    freezer.tick(timedelta(minutes=1))
    await coordinator.async_boost("badezimmer", 30)
    assert coordinator.data["midea_command"].load == "boost"
    assert "badezimmer" not in coordinator.heat_rates.episodes


async def test_preheat_plans_with_the_rate_of_the_source_expected_to_heat(hass: HomeAssistant, monkeypatch) -> None:
    """The heat pump's pace where it will heat the room: as the cheaper source last cycle, or the only one allowed."""
    from custom_components.thriftherm.engines import room as room_engine
    from custom_components.thriftherm.engines.learning import CoolRateStats, HeatRateStats

    seen = {}
    evaluate = room_engine.evaluate_room

    def recording(state, *args, **kwargs):
        seen[state.config.key] = state
        return evaluate(state, *args, **kwargs)

    monkeypatch.setattr(room_engine, "evaluate_room", recording)
    coordinator = (await _setup(hass, options=RELEASED)).runtime_data
    coordinator.heat_rates = HeatRateStats(
        rates={"badezimmer": {"boiler": [0.3] * 3, "heat_pump": [0.6]}, "wohnzimmer": {"boiler": [0.9] * 3}}
    )
    hass.states.async_set("climate.midea", "heat", {**UNIT, "temperature": 20})
    coordinator.set_control_mode("active")

    async def planned(cheaper: str) -> dict:
        coordinator._last_cheaper = cheaper
        await coordinator.async_refresh()
        return {key: (state.heat_rate_k_h, state.preheat_by_heat_pump) for key, state in seen.items()}

    assert await planned("midea") == {"badezimmer": (0.6, True), "wohnzimmer": (0.9, False)}
    assert (await planned("boiler"))["badezimmer"] == (0.3, False)
    coordinator.set_mode("midea_only")
    assert (await planned("boiler"))["badezimmer"] == (0.6, True)
    coordinator.set_mode("boiler_only")
    assert (await planned("midea"))["badezimmer"] == (0.3, False)
    coordinator.set_mode("auto")
    coordinator.set_control_mode("shadow")  # it only plans, the boiler heats
    assert (await planned("midea"))["badezimmer"] == (0.3, False)

    # with its heating power known, onto the weather: 4 °C outside, 18.5 °C in the bathroom
    coordinator.set_control_mode("active")
    coordinator.heat_rates.gradients = {"badezimmer": {"heat_pump": [15.0]}}
    coordinator.cool_rates = CoolRateStats(rates={"badezimmer": [0.02]})
    assert (await planned("midea"))["badezimmer"] == (pytest.approx(0.6 + 0.02 * 15.0 - 0.02 * 14.5, abs=0.001), True)

async def test_the_heat_pump_control_judges_a_preheat_from_when_it_began_and_at_its_pace_since(
    hass: HomeAssistant, monkeypatch, freezer
) -> None:
    """Its planned start moves towards now while it climbs, and the trend reaches back before it began (review
    2026-10-30): the time it began and its pace since must reach the control, cycle after cycle."""
    from custom_components.thriftherm.engines import heat_pump_control
    from custom_components.thriftherm.engines import room as room_engine

    comfort_start = time.time() + 3 * 3600
    evaluate = room_engine.evaluate_room

    def preheating(state, *args, **kwargs):
        result = evaluate(state, *args, **kwargs)
        return replace(result, preheat_for_ts=comfort_start) if state.config.key == "badezimmer" else result

    seen = []
    decide = heat_pump_control.decide
    monkeypatch.setattr(room_engine, "evaluate_room", preheating)
    monkeypatch.setattr(heat_pump_control, "decide", lambda inp, mem: seen.append(inp) or decide(inp, mem))
    coordinator = (await _setup(hass, options=RELEASED)).runtime_data
    began = time.time()
    for minutes in range(0, 36, 5):
        hass.states.async_set("sensor.bath_temp", str(round(18.5 + minutes / 60 * 0.5, 1)))  # 18.5 °C at the set-up
        await coordinator.async_refresh()
        freezer.tick(timedelta(minutes=5))
    bath = next(r for r in seen[-1].rooms if r.key == "badezimmer")
    assert bath.preheat_began_ts == pytest.approx(began, abs=1.0)
    assert bath.preheat_pace_k_per_h == pytest.approx(0.5, abs=0.15)


async def test_the_heat_pump_control_is_told_whether_the_boiler_can_help_and_whether_the_unit_defrosts(
    hass: HomeAssistant, monkeypatch
) -> None:
    """In "heat pump only" no boiler adds the peak: the unit itself is set higher for a lagging room."""
    from custom_components.thriftherm.engines import heat_pump_control

    seen = []
    decide = heat_pump_control.decide
    monkeypatch.setattr(heat_pump_control, "decide", lambda inp, mem: seen.append(inp) or decide(inp, mem))
    coordinator = (await _setup(hass, options=RELEASED)).runtime_data
    await coordinator.async_refresh()
    assert seen[-1].boiler_can_help is True
    assert seen[-1].defrosting is coordinator.data["defrost"].suspected is False
    coordinator.set_mode("midea_only")
    await coordinator.async_refresh()
    assert seen[-1].boiler_can_help is False
    coordinator.set_mode("auto")
    coordinator.heat_pump_tracker.defrost = lambda *args, **kwargs: (replace(coordinator.data["defrost"], suspected=True), False)
    await coordinator.async_refresh()
    assert seen[-1].defrosting is True


async def test_without_a_central_heat_source_no_boiler_can_help_the_heat_pump(hass: HomeAssistant, monkeypatch) -> None:
    """Without radiators a lagging room has the unit itself set higher, whatever the mode."""
    from custom_components.thriftherm.engines import heat_pump_control

    seen = []
    decide = heat_pump_control.decide
    monkeypatch.setattr(heat_pump_control, "decide", lambda inp, mem: seen.append(inp) or decide(inp, mem))
    coordinator = (await _setup(hass, options={**RELEASED, "system_type": "none"})).runtime_data
    await coordinator.async_refresh()
    assert coordinator.mode == "auto" and seen[-1].boiler_can_help is False


@pytest.mark.parametrize(("system", "source"), [("none", False), ("gas", True)])
async def test_the_rooms_in_frost_protection_reach_the_heat_pump_control(
    hass: HomeAssistant, monkeypatch, system: str, source: bool
) -> None:
    """Review 2026-11-08: without a central heat source nothing heated a room at 4 °C in summer mode."""
    from custom_components.thriftherm.engines import heat_pump_control

    seen = []
    decide = heat_pump_control.decide
    monkeypatch.setattr(heat_pump_control, "decide", lambda inp, mem: seen.append(inp) or decide(inp, mem))
    coordinator = (await _setup(hass, options={**RELEASED, "system_type": system})).runtime_data
    hass.states.async_set("sensor.bath_temp", "4.0")
    coordinator.set_mode("off")
    await coordinator.async_refresh()
    assert (seen[-1].has_heat_source, seen[-1].frost_rooms) == (source, ("badezimmer",))


@pytest.mark.parametrize(
    ("system", "shortfall", "mode", "boiler_can_help", "may_lift", "at_floor"),
    [
        ("gas", "boiler_helps", "auto", True, True, False),
        ("gas", "lift", "auto", False, True, False),
        ("gas", "slower", "auto", True, False, True),  # the boiler helps from half a degree below
        ("gas", "boiler_helps", "midea_only", False, True, False),  # no boiler in this mode: lifted as before
        ("gas", "slower", "midea_only", False, False, False),
        ("district", "slower", "auto", True, False, True),
        ("none", "slower", "auto", False, True, False),  # no central heat source: always lifted, whatever is set
        ("none", "boiler_helps", "auto", False, True, False),
        ("gas", "alone", "auto", False, False, False),  # at its least power, and the boiler never helps
        ("district", "alone", "auto", False, False, False),
        ("gas", "alone", "midea_only", False, False, False),
        ("none", "alone", "auto", False, True, False),
        ("gas", "push_first", "auto", True, True, False),  # and the boiler only after half an hour (engines/push.py)
        ("gas", "push_first", "midea_only", False, True, False),
        ("none", "push_first", "auto", False, True, False),
    ],
)
async def test_the_option_for_a_shortfall_decides_whether_the_boiler_helps_or_the_unit_is_set_higher(
    hass: HomeAssistant, monkeypatch, system: str, shortfall: str, mode: str, boiler_can_help: bool, may_lift: bool,
    at_floor: bool,
) -> None:
    """And a heat pump preheat starts at most four hours ahead whatever is chosen (review 2026-10-30): planned up to twelve
    hours ahead where no boiler helps, the rooms stood below 21 at the least speed all night, the setback gone."""
    from custom_components.thriftherm.engines import heat_pump_control
    from custom_components.thriftherm.engines import room as room_engine

    seen, states = [], {}
    decide, evaluate = heat_pump_control.decide, room_engine.evaluate_room
    monkeypatch.setattr(heat_pump_control, "decide", lambda inp, mem: seen.append(inp) or decide(inp, mem))
    def recording(state, *args, **kwargs):
        states[state.config.key] = state
        return evaluate(state, *args, **kwargs)

    monkeypatch.setattr(room_engine, "evaluate_room", recording)
    options = {**RELEASED, "system_type": system, "heat_pump_shortfall": shortfall}
    coordinator = (await _setup(hass, options=options)).runtime_data
    coordinator.set_mode(mode)
    await coordinator.async_refresh()
    assert (seen[-1].boiler_can_help, seen[-1].may_lift, seen[-1].help_at_floor) == (boiler_can_help, may_lift, at_floor)
    four_hours = room_engine.PREHEAT_LEAD_MAX_HEAT_PUMP_S
    assert room_engine.lead_max_s(replace(states["badezimmer"], preheat_by_heat_pump=True)) == four_hours


@pytest.mark.parametrize(("chosen", "stage"), [({}, "auto"), ({"heat_pump_fan_stage": "full"}, "full")])
async def test_the_fan_stage_chosen_for_normal_operation_reaches_the_heat_pump_control(
    hass: HomeAssistant, monkeypatch, chosen: dict, stage: str
) -> None:
    from custom_components.thriftherm.engines import heat_pump_control

    seen = []
    decide = heat_pump_control.decide
    monkeypatch.setattr(heat_pump_control, "decide", lambda inp, mem: seen.append(inp) or decide(inp, mem))
    coordinator = (await _setup(hass, options={**RELEASED, **chosen})).runtime_data
    await coordinator.async_refresh()
    assert seen[-1].params.heat_pump_fan_stage == stage


@pytest.mark.parametrize(("shortfall", "helps"), [(None, True), ("lift", False), ("slower", True), ("alone", False)])
async def test_the_boiler_heats_a_heat_pump_room_it_helps_from_two_tenths_below_its_target(
    hass: HomeAssistant, shortfall: str | None, helps: bool
) -> None:
    """It was said to help while the room did not call: the boiler started only at 0.3 below (simulation 2026-10-30).
    With the unit set higher it never helps, also not from a help left on record; warming up slower, a help begun at
    half a degree below holds until the room is there."""
    await _climate_calls(hass)
    async_mock_service(hass, "mqtt", "publish")
    chosen = {} if shortfall is None else {"heat_pump_shortfall": shortfall}
    coordinator = (await _setup(hass, options={**RELEASED, **chosen})).runtime_data
    hass.states.async_set("climate.midea", "heat", {**UNIT, "temperature": 20, "compressor_frequency": 24})
    hass.states.async_set("sensor.bath_temp", "20.8")  # 0.2 below its 21 °C: no call of its own yet
    hass.states.async_set("sensor.living_temp", "19.0")
    coordinator.set_control_mode("active")
    coordinator.set_boiler_control_mode("active")
    long_ago = time.time() - 7200
    running = ControlMemory(
        running_since_ts=long_ago, phase_since_ts=long_ago, last_command_ts=long_ago, last_hvac_mode="heat", last_target=20.0
    )
    coordinator.control_memory = running
    coordinator.call_memory = {}  # the call the set-up's 18.5 °C began is over
    await coordinator.async_refresh()
    assert coordinator.data["rooms"]["badezimmer"].boiler_call == "idle"
    coordinator.control_memory = replace(running, boiler_helps=True, lagging_since_ts=long_ago)  # it lags since
    await coordinator.async_refresh()
    assert coordinator.data["rooms"]["badezimmer"].boiler_call == ("calling" if helps else "idle")
    assert coordinator.data["midea_command"].delivers is not helps
    if helps:
        assert coordinator.data["boiler_command"].plan == "heat"


@pytest.mark.parametrize(("shortfall", "helps"), [("slower", True), ("alone", False)])
async def test_with_the_heat_pump_alone_the_boiler_leaves_its_rooms_to_it_and_heats_only_the_others(
    hass: HomeAssistant, shortfall: str, helps: bool
) -> None:
    """2026-11-02: 20 burner starts by morning for a preheating bathroom, and the mode "heat pump only" left the
    living room without any heat. Here only the rooms the unit does not serve call the boiler."""
    await _climate_calls(hass)
    async_mock_service(hass, "mqtt", "publish")
    coordinator = (await _setup(hass, options={**RELEASED, "heat_pump_shortfall": shortfall})).runtime_data
    hass.states.async_set("climate.midea", "heat", {**UNIT, "temperature": 20, "compressor_frequency": 24})
    hass.states.async_set("sensor.bath_temp", "19.5")  # far below its 21 °C
    hass.states.async_set("sensor.living_temp", "21.0")
    coordinator.set_control_mode("active")
    coordinator.set_boiler_control_mode("active")
    long_ago = time.time() - 7200
    coordinator.control_memory = ControlMemory(
        running_since_ts=long_ago, phase_since_ts=long_ago, last_command_ts=long_ago, last_hvac_mode="heat", last_target=20.0
    )
    coordinator.call_memory = {}
    await coordinator.async_refresh()
    assert coordinator.mode == "auto"
    assert coordinator.control_memory.boiler_helps is helps
    await coordinator.async_refresh()
    assert coordinator.data["midea_command"].plan == "heat"
    assert coordinator.data["midea_command"].delivers is not helps
    assert (coordinator.data["boiler_command"].reason == "room_demand") is helps
    assert coordinator.data["midea_command"].target_temp == 20.0  # not set higher

    hass.states.async_set("sensor.living_temp", "15.0")  # a room only the boiler heats
    await coordinator.async_refresh()
    await coordinator.async_refresh()
    assert coordinator.data["boiler_command"].reason == "room_demand"
    assert coordinator.data["rooms"]["wohnzimmer"].boiler_call == "calling"
    assert coordinator.data["midea_command"].plan == "heat"


async def _running_unit(hass: HomeAssistant, shortfall: str, **options):
    await _climate_calls(hass)
    async_mock_service(hass, "mqtt", "publish")
    coordinator = (await _setup(hass, options={**RELEASED, "heat_pump_shortfall": shortfall, **options})).runtime_data
    hass.states.async_set("climate.midea", "heat", {**UNIT, "temperature": 20, "compressor_frequency": 24})
    coordinator.set_control_mode("active")
    coordinator.set_boiler_control_mode("active")
    long_ago = time.time() - 7200
    coordinator.control_memory = ControlMemory(
        running_since_ts=long_ago, phase_since_ts=long_ago, last_command_ts=long_ago, last_hvac_mode="heat", last_target=20.0
    )
    coordinator.call_memory = {}
    return coordinator


@pytest.mark.parametrize(("shortfall", "set_by"), [("alone", "wohnzimmer"), ("lift", "badezimmer")])
async def test_with_the_heat_pump_alone_its_rooms_do_not_set_the_flow_of_a_boiler_running_for_another(
    hass: HomeAssistant, shortfall: str, set_by: str
) -> None:
    """Review 2026-11-02: the bathroom, slow at the least power by choice, set a flow 6.5 degrees hotter for the living
    room's run, its slow rise taught the curve to go up, and it counted towards the load class."""
    coordinator = await _running_unit(hass, shortfall)
    hass.states.async_set("sensor.bath_temp", "19.0")
    hass.states.async_set("sensor.living_temp", "18.1")
    await coordinator.async_refresh()
    await coordinator.async_refresh()
    assert coordinator.data["boiler_command"].reason == "room_demand"
    assert coordinator.data["boiler_command"].flow_set_by == set_by
    assert coordinator.data["midea_command"].plan == "heat"


@pytest.mark.parametrize(("shortfall", "sent"), [("alone", 21.0), ("lift", 21.5)])
async def test_with_the_heat_pump_alone_its_rooms_do_not_heat_along(
    hass: HomeAssistant, monkeypatch, shortfall: str, sent: float
) -> None:
    """Heating along raised the bathroom's thermostat by half a degree, for gas heat while the unit was the cheaper source."""
    from custom_components.thriftherm.engines import room_control

    sent_targets, decide = {}, room_control.decide
    def recording(room, mode, res, *args, **kwargs):
        sent_targets[room] = res.target
        return decide(room, mode, res, *args, **kwargs)

    monkeypatch.setattr(room_control, "decide", recording)
    coordinator = await _running_unit(hass, shortfall)
    hass.states.async_set("sensor.bath_temp", "20.8")
    hass.states.async_set("sensor.living_temp", "15.0")
    await coordinator.async_refresh()
    await coordinator.async_refresh()
    assert coordinator.data["boiler_command"].plan == "heat"
    assert sent_targets["badezimmer"] == sent


async def test_with_the_heat_pump_alone_a_dearer_unit_leaves_its_rooms_to_the_boiler(hass: HomeAssistant) -> None:
    coordinator = await _running_unit(hass, "alone", electricity_price=2.0)
    hass.states.async_set("sensor.bath_temp", "19.0")
    hass.states.async_set("sensor.living_temp", "21.0")
    await coordinator.async_refresh()
    await coordinator.async_refresh()
    assert coordinator.data["boiler_command"].reason == "room_demand"
    assert coordinator.data["boiler_command"].flow_set_by == "badezimmer"


async def test_a_room_the_heat_pump_heats_with_no_room_calling_learns_no_cool_down(hass: HomeAssistant) -> None:
    """Held at its least speed the compressor runs for hours with no room calling: the slow drift is no cool-down."""
    await _climate_calls(hass)
    async_mock_service(hass, "mqtt", "publish")
    coordinator = (await _setup(hass, options=RELEASED)).runtime_data
    hass.states.async_set("climate.midea", "heat", {**UNIT, "temperature": 20, "compressor_frequency": 24})
    hass.states.async_set("sensor.bath_temp", "20.9")
    hass.states.async_set("sensor.living_temp", "19.0")
    coordinator.call_memory = {}
    coordinator.set_control_mode("active")
    coordinator.set_boiler_control_mode("active")
    coordinator.boiler_memory = BoilerMemory()  # the heat the set-up's 18.5 °C asked for is over
    long_ago = time.time() - 7200
    coordinator.control_memory = ControlMemory(
        running_since_ts=long_ago, phase_since_ts=long_ago, last_command_ts=long_ago, last_hvac_mode="heat", last_target=20.0
    )
    await coordinator.async_refresh()
    assert (coordinator.data["advice"].source, coordinator.data["boiler_command"].plan) == ("none", "block")
    assert "badezimmer" not in coordinator.cool_rates.episodes
    assert "wohnzimmer" in coordinator.cool_rates.episodes  # its radiator is cold: it cools


async def test_a_heat_pump_resting_for_gas_cheaper_says_so_instead_of_no_room_needing_heat(hass: HomeAssistant) -> None:
    """Seen 2026-10-31: four stops for "gas cheaper" showed "no room needs heat" with the bathroom at 19.9/20."""
    await _climate_calls(hass)
    coordinator = (await _setup(hass, options={**RELEASED, "electricity_price": 1.5})).runtime_data
    hass.states.async_set("climate.midea", "heat", {**UNIT, "temperature": 20, "compressor_frequency": 24})
    hass.states.async_set("sensor.bath_temp", "21.2")  # wanted warm, none calls
    hass.states.async_set("sensor.living_temp", "19.0")
    coordinator.set_control_mode("active")
    long_ago = time.time() - 7200
    coordinator.control_memory = ControlMemory(
        running_since_ts=long_ago, phase_since_ts=long_ago, last_command_ts=long_ago, last_hvac_mode="heat", last_target=20.0
    )
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    command = coordinator.data["midea_command"]
    assert (command.plan, command.target_temp, command.reason) == ("heat", 17.0, "gas_cheaper")
    assert coordinator.control_memory.resting
    shown = hass.states.get("sensor.thriftherm_decision_reason").attributes
    assert "heat_pump_gas_cheaper" in shown["reason_codes"] and "no_demand" not in shown["reason_codes"]
    assert "central heating cheaper, the heat pump pauses" in shown["reasons"]


async def test_a_resting_heat_pump_is_not_said_to_run_through(hass: HomeAssistant) -> None:
    """At the floor of 17 °C the compressor rests: "runs through, setpoint 17 °C" beside it read as a contradiction."""
    await _climate_calls(hass)
    coordinator = (await _setup(hass, options=RELEASED)).runtime_data
    hass.states.async_set("climate.midea", "heat", {**UNIT, "temperature": 17})
    hass.states.async_set("sensor.bath_temp", "21.6")
    hass.states.async_set("sensor.living_temp", "19.0")
    coordinator.set_control_mode("active")
    long_ago = time.time() - 7200
    coordinator.control_memory = ControlMemory(
        running_since_ts=long_ago, phase_since_ts=long_ago, last_command_ts=long_ago, last_hvac_mode="heat", last_target=17.0,
        resting=True,
    )
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert (coordinator.data["midea_command"].plan, coordinator.data["midea_command"].target_temp) == ("heat", 17.0)
    codes = hass.states.get("sensor.thriftherm_decision_reason").attributes["reason_codes"]
    assert "heat_pump_runs_through" not in codes and "no_demand" in codes


async def test_a_radiator_room_plans_its_preheat_with_its_median_rate_in_any_weather(hass: HomeAssistant, monkeypatch) -> None:
    """The heating curve raises the flow in frost: projected onto the weather as the heat pump's least speed is, a leaky
    radiator room fell to the floor of 0.1 an hour and was held at comfort all night."""
    from custom_components.thriftherm.engines import room as room_engine
    from custom_components.thriftherm.engines.learning import CoolRateStats, HeatRateStats

    seen = {}
    evaluate = room_engine.evaluate_room

    def recording(state, *args, **kwargs):
        seen[state.config.key] = state
        return evaluate(state, *args, **kwargs)

    monkeypatch.setattr(room_engine, "evaluate_room", recording)
    coordinator = (await _setup(hass, options=RELEASED)).runtime_data
    coordinator.heat_rates = HeatRateStats(
        rates={"wohnzimmer": {"boiler": [0.55] * 3}}, gradients={"wohnzimmer": {"boiler": [10.0] * 3}}
    )
    coordinator.cool_rates = CoolRateStats(rates={"wohnzimmer": [0.04]})
    hass.states.async_set("sensor.outdoor", "-5.0")
    await coordinator.async_refresh()
    assert seen["wohnzimmer"].heat_rate_k_h == 0.55
    # 16.11.: the bedroom planned 5.6 hours of preheat on 0.196 K/h from one heat-up at a cycling boiler. Until three
    # are learned the default stands in for those missing, and the median is planned with: one heat-up moves nothing.
    coordinator.heat_rates = HeatRateStats(rates={"wohnzimmer": {"boiler": [0.196]}})
    await coordinator.async_refresh()
    assert seen["wohnzimmer"].heat_rate_k_h == 0.8
    coordinator.heat_rates = HeatRateStats(rates={"wohnzimmer": {"boiler": [0.196, 0.25]}})
    await coordinator.async_refresh()
    assert seen["wohnzimmer"].heat_rate_k_h == 0.25


async def test_the_heat_up_learning_is_told_how_far_each_room_is_below_its_target(hass: HomeAssistant, monkeypatch) -> None:
    """A room well below its target is heating up, however slowly (16.11., the bathroom at a cycling boiler), while the
    burner ran lately (review 2026-11-18)."""
    coordinator = (await _setup(hass, options=RELEASED)).runtime_data
    now = time.time()
    coordinator.boiler_memory = replace(coordinator.boiler_memory, burns=((now - 900.0, now - 600.0),))
    told = {}
    observe = coordinator.heat_rates.observe

    def recording(room, ts, temp, source, window_open, outdoor=None, short_k=None, flow=None):
        told[room] = (temp, short_k)
        return observe(room, ts, temp, source, window_open, outdoor, short_k=short_k, flow=flow)

    monkeypatch.setattr(coordinator.heat_rates, "observe", recording)
    await coordinator.async_refresh()
    rooms = coordinator.data["rooms"]
    assert told and any(short is not None for _, short in told.values())
    for key, (temp, short) in told.items():
        assert short == (None if temp is None else round(rooms[key].target - temp, 2))


async def test_a_heat_up_by_the_boiler_is_told_the_flow_the_rooms_get(hass: HomeAssistant, monkeypatch) -> None:
    """Plan Abgleich §4.1: a rate measured on a high flow hides a weak radiator; the heat pump's heat-ups get none."""
    from custom_components.thriftherm.engines.learning import HEAT_BY_BOILER

    coordinator = (await _setup(hass, options=RELEASED)).runtime_data
    told = {}
    observe = coordinator.heat_rates.observe

    def recording(room, ts, temp, source, window_open, outdoor=None, short_k=None, flow=None):
        told[room] = (source, flow)
        return observe(room, ts, temp, source, window_open, outdoor, short_k=short_k, flow=flow)

    monkeypatch.setattr(coordinator.heat_rates, "observe", recording)
    await coordinator.async_refresh()
    assert told and all(flow is None for _, flow in told.values())  # observe only: the boiler follows its own knob
    coordinator.boiler_control_mode = "active"
    await coordinator.async_refresh()
    cmd = coordinator.data["boiler_command"]
    assert told
    for room, (source, flow) in told.items():
        given = source == HEAT_BY_BOILER and room not in cmd.throttle_rooms  # a valve open in part: not that flow
        assert flow == (cmd.flow_for_rooms if given else None)


async def test_the_boiler_control_is_told_how_far_each_valve_may_open(hass: HomeAssistant, monkeypatch) -> None:
    """Review 27.11.: the opening was set only after the boiler had decided, so "fully open" never reached it."""
    from custom_components.thriftherm.engines import boiler_control

    coordinator = (await _setup(hass, options=RELEASED)).runtime_data
    monkeypatch.setattr(coordinator, "_valve_openings", lambda: {"wohnzimmer": 100.0})
    seen = {}
    decide = boiler_control.decide

    def recording(inp, mem):
        seen.update({r.key: r.valve_opening_pct for r in inp.rooms})
        return decide(inp, mem)

    monkeypatch.setattr(boiler_control, "decide", recording)
    await coordinator.async_refresh()
    assert seen == {"badezimmer": None, "wohnzimmer": 100.0}


async def test_the_cop_is_told_when_a_quick_heat_up_runs_the_unit_above_its_least_speed(hass: HomeAssistant, monkeypatch) -> None:
    """The COP map stands for the speed the unit is held at; a quick heat-up at 650-930 W must not enter it."""
    from custom_components.thriftherm.engines.heat_pump_tracking import HeatPumpTracker

    seen = []
    cop = HeatPumpTracker.cop

    def told(self, *args, **kwargs):
        seen.append(kwargs.get("above_minimum"))
        return cop(self, *args, **kwargs)

    monkeypatch.setattr(HeatPumpTracker, "cop", told)
    await _climate_calls(hass)
    coordinator = (await _setup(hass, options=RELEASED)).runtime_data
    hass.states.async_set("climate.midea", "heat", {**UNIT, "temperature": 20, "compressor_frequency": 24})
    hass.states.async_set("sensor.bath_temp", "20.0")
    await coordinator.async_refresh()
    assert seen[-1] is None
    await coordinator.async_boost("badezimmer", 30)
    assert seen[-1] == "quick_heat_up"


async def test_the_cop_is_told_when_a_lift_runs_the_unit_above_its_least_speed(hass: HomeAssistant, monkeypatch) -> None:
    """Release check 2026-10-30: a lifted run must not enter the COP map either."""
    from custom_components.thriftherm.engines.heat_pump_tracking import HeatPumpTracker

    seen = []
    cop = HeatPumpTracker.cop

    def told(self, *args, **kwargs):
        seen.append(kwargs.get("above_minimum"))
        return cop(self, *args, **kwargs)

    monkeypatch.setattr(HeatPumpTracker, "cop", told)
    await _climate_calls(hass)
    coordinator = (await _setup(hass, options=RELEASED)).runtime_data
    hass.states.async_set("climate.midea", "heat", {**UNIT, "temperature": 20, "compressor_frequency": 24})
    hass.states.async_set("sensor.bath_temp", "20.0")
    coordinator.control_memory = replace(coordinator.control_memory, lifted=True)
    await coordinator.async_refresh()
    assert seen[-1] == "lift"


async def test_the_heat_pump_command_shows_its_hold(hass: HomeAssistant) -> None:
    """What it is held at and whether it rests; the eco offset and the learned aim are gone."""
    await _climate_calls(hass)
    coordinator = (await _setup(hass, options=RELEASED)).runtime_data
    hass.states.async_set("climate.midea", "heat", {**UNIT, "temperature": 20})
    hass.states.async_set("sensor.bath_temp", "21.2")
    coordinator.set_control_mode("active")
    long_ago = time.time() - 7200
    coordinator.control_memory = ControlMemory(
        running_since_ts=long_ago, phase_since_ts=long_ago, last_command_ts=long_ago, last_hvac_mode="heat", last_target=20.0
    )
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    shown = hass.states.get("sensor.thriftherm_heat_pump_command").attributes
    assert (shown["resting"], shown["latched_setpoint_c"], shown["boiler_helps"]) == (False, 20.0, False)
    assert "eco_offset_k" not in shown and "aim_k" not in shown
    learning = hass.states.get("sensor.thriftherm_learning_state").attributes
    assert "midea_aim_k" not in learning and "midea_eco_offset_k" not in learning


@pytest.mark.parametrize(
    ("change", "boiler_source"), [({}, True), ({"thermostat_heating": False}, False), ({"valve_unable": "exercise"}, False)]
)
async def test_a_slow_heat_up_is_learned_only_where_the_radiator_can_heat(
    hass: HomeAssistant, monkeypatch, change: dict, boiler_source: bool
) -> None:
    """Review 2026-11-18: well below its target a room's slow pace counts since 3b1bed8, also where its valve was shut or
    being exercised: a drift of 0.2 K in six hours by the sun was stored as 0.1 K/h of the boiler. The boiler is its
    source only where its radiator can heat, as for the heating curve (boiler_load.counts)."""
    from custom_components.thriftherm.engines import room as room_engine
    from custom_components.thriftherm.engines.learning import HEAT_BY_BOILER

    evaluate = room_engine.evaluate_room

    def changed(state, *args, **kwargs):
        res = evaluate(state, *args, **kwargs)
        return replace(res, demand=0.6, **change) if state.config.key == "wohnzimmer" else res

    monkeypatch.setattr(room_engine, "evaluate_room", changed)
    coordinator = (await _setup(hass, options=RELEASED)).runtime_data
    told = {}
    observe = coordinator.heat_rates.observe

    def recording(room, ts, temp, source, window_open, outdoor=None, short_k=None, flow=None):
        told[room] = source
        return observe(room, ts, temp, source, window_open, outdoor, short_k=short_k, flow=flow)

    monkeypatch.setattr(coordinator.heat_rates, "observe", recording)
    await coordinator.async_refresh()
    assert (told.get("wohnzimmer") == HEAT_BY_BOILER) is boiler_source


def test_a_room_counts_as_heating_up_behind_its_target_only_while_the_burner_ran_lately() -> None:
    from custom_components.thriftherm import coordinator as module

    assert module._burned_within(((1000.0, 1100.0),), 4000.0)
    assert not module._burned_within(((1000.0, 1100.0),), 5000.0)
    assert not module._burned_within((), 5000.0)


def test_a_write_sequence_sent_in_part_keeps_the_memory_of_what_was_sent():
    """Review 2026-11-18: a further valve's opening went out, its setpoint was held back, and the whole memory went back
    to before: the 30 % shown next cycle was taken for the person's value, the real 100 were lost."""
    from custom_components.thriftherm import coordinator as module
    from custom_components.thriftherm.engines import valve_plan as vp

    before = vp.ValveMemory(setpoint_c=21.0, setpoint_ts=1.0)
    nxt = vp.ValveMemory(opening_pct=30.0, opening_ts=100.0, opening_before=100.0, opening_prev=100.0, setpoint_c=22.0,
                         setpoint_ts=100.0, exercise_ts=50.0)
    opening = vp.Write("number.v_heating_valve_position", "number", "set_value", 30.0, vp.OPENING_MEMO)
    kept = module._memory_after_part(before, nxt, [opening])
    assert (kept.opening_pct, kept.opening_ts, kept.opening_before, kept.opening_prev) == (30.0, 100.0, 100.0, 100.0)
    assert (kept.setpoint_c, kept.setpoint_ts, kept.exercise_ts) == (21.0, 1.0, 50.0)  # held back: as before
    assert module._memory_after_part(before, nxt, []) == replace(before, exercise_ts=50.0)


def test_what_was_seen_of_a_valves_position_at_rest_is_kept_where_its_plan_went_out_in_part():
    """Shut, or set by a person: read at the valve, no write stands for it. Lost with a plan held back, a person's
    value was taken for one of before and written over."""
    from custom_components.thriftherm import coordinator as module
    from custom_components.thriftherm.engines import valve_plan as vp

    before = vp.ValveMemory(closing_ts=1.0, closing_before=70.0)
    nxt = replace(before, closing_seen=True, closing_by_hand=True, setpoint_c=22.0)
    assert module._memory_after_part(before, nxt, []) == replace(before, closing_seen=True, closing_by_hand=True)
    # the top of a pair found while Thriftherm limits the valve goes with what the valve was left with
    limited = vp.ValveMemory(opening_pct=20.0, opening_ts=1.0, opening_before=50.0)
    found = replace(limited, closing_ts=2.0, closing_before=50.0, opening_left=50.0, opening_before=100.0)
    assert module._memory_after_part(limited, found, []) == found


async def test_the_balancing_hints_are_built_from_what_was_learned(hass: HomeAssistant) -> None:
    """Plan Abgleich §4: each room's reserve from its heat-ups by the boiler and its cool-down, shown at the learning
    state; a room with too few heat-ups says how many there are."""
    from custom_components.thriftherm.engines.learning import CoolRateStats, HeatRateStats

    coordinator = (await _setup(hass, options=RELEASED)).runtime_data
    coordinator.heat_rates = HeatRateStats(
        rates={"wohnzimmer": {"boiler": [0.5] * 6}, "badezimmer": {"boiler": [0.3] * 2}},
        gradients={"wohnzimmer": {"boiler": [15.0] * 6}, "badezimmer": {"boiler": [15.0] * 2}},
    )
    coordinator.cool_rates = CoolRateStats(rates={"wohnzimmer": [0.02] * 6, "badezimmer": [0.03] * 6})
    await coordinator.async_refresh()
    rows = {row["room"]: row for row in coordinator.data["balance_hints"]["rooms"]}
    assert rows["wohnzimmer"]["measure"] == "reserve_k_flow_unknown" and rows["wohnzimmer"]["value"] == 40.0
    assert rows["badezimmer"] == {"room": "badezimmer", "tip": "too_few_data", "episodes": 2, "needed": 5,
                                  "heat_pump_too": True}  # the heat pump serves the bathroom here
    shown = hass.states.get("sensor.thriftherm_learning_state").attributes["balance_hints"]
    assert shown["note"] == "other_heat_sources" and {row["room"] for row in shown["rooms"]} == {"Wohnzimmer", "Badezimmer"}


async def test_a_quick_heat_up_with_the_boiler_teaches_no_room_a_heat_up_rate(hass: HomeAssistant, freezer) -> None:
    """Audit 2026-12: since the quick heat-up raises the boiler's flow by 15 K, every room the boiler heats in it rose
    faster than it will with the curve's flow; the rate went into the rooms' preheating all the same."""
    from custom_components.thriftherm.engines.learning import HEAT_BY_BOILER

    await _climate_calls(hass)
    async_mock_service(hass, "mqtt", "publish")
    coordinator = (await _setup(hass, options=RELEASED)).runtime_data
    coordinator.set_boiler_control_mode("active")
    coordinator.set_mode("boiler_only")
    for bath, living in (("19.0", "19.0"), ("19.1", "19.1")):
        hass.states.async_set("sensor.bath_temp", bath)
        hass.states.async_set("sensor.living_temp", living)
        await coordinator.async_refresh()
        freezer.tick(timedelta(minutes=10))
    assert coordinator.data["boiler_command"].plan == "heat"
    assert {e.source for e in coordinator.heat_rates.episodes.values()} == {HEAT_BY_BOILER}

    await coordinator.async_boost("badezimmer", 30)
    assert coordinator.data["rooms"]["badezimmer"].boost_active
    assert coordinator.heat_rates.episodes == {}
    for bath, living in (("19.8", "19.6"), ("20.6", "20.2")):
        freezer.tick(timedelta(minutes=10))
        hass.states.async_set("sensor.bath_temp", bath)
        hass.states.async_set("sensor.living_temp", living)
        await coordinator.async_refresh()
    assert coordinator.heat_rates.episodes == {} and coordinator.heat_rates.rates == {}


async def test_a_spot_price_changes_the_cheaper_source_only_after_the_hold(hass: HomeAssistant, freezer) -> None:
    """Review 14.12.2026: a price from a sensor moves every quarter hour; one dear quarter hour must not switch."""
    from datetime import timedelta

    from custom_components.thriftherm.engines.economics import PRICE_HOLD_S

    hass.states.async_set("sensor.power_price", "0.05", {"unit_of_measurement": "€/kWh"})
    coordinator = (await _setup(hass, options={"electricity_price_entity": "sensor.power_price"})).runtime_data
    await coordinator.async_refresh()
    assert coordinator.data["econ"].cheaper_source == "midea"
    hass.states.async_set("sensor.power_price", "1.5", {"unit_of_measurement": "€/kWh"})
    await coordinator.async_refresh()
    assert coordinator.data["econ"].cheaper_source == "midea"  # held
    assert coordinator.data["econ"].pending_source == "boiler"
    freezer.tick(timedelta(seconds=PRICE_HOLD_S + 60))
    await coordinator.async_refresh()
    assert coordinator.data["econ"].cheaper_source == "boiler"
    assert coordinator.data["econ"].pending_source is None
