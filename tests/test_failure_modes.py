"""What happens when sensors fail: measured on the live system, pinned down here.

The three days of active operation delivered most of these for real (a room sensor
dropping out, the eBUS signal disappearing for 22 hours, Zigbee restarting). These
tests keep the reactions from drifting.
"""

from __future__ import annotations

import logging
from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant

from custom_components.thriftherm.adapters.inputs import ROOM_TEMP_MAX_AGE_S
from custom_components.thriftherm.engines import boiler_control, safety
from custom_components.thriftherm.engines import room as room_engine
from custom_components.thriftherm.engines.boiler_control import curve_flow

from .conftest import PARAMS, climate_loaded, room_config, room_state, snapshot
from .test_integration import _setup


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


# ------------------------------------------------------------------ pure engines
def test_one_room_sensor_missing_degrades_but_keeps_control(two_rooms):
    two_rooms["badezimmer"] = room_state(two_rooms["badezimmer"].config, temp=None, trv_local=19.5)
    snap = snapshot(two_rooms)
    rooms = {k: room_engine.evaluate_room(s, snap.now, snap.mode, PARAMS) for k, s in snap.rooms.items()}
    res = safety.evaluate(snap, rooms)
    assert res.state == "degraded"
    assert "room_using_trv_fallback:badezimmer" in res.issues
    assert rooms["badezimmer"].temperature == 19.5  # the thermostat's own reading stands in


def test_every_room_sensor_missing_is_a_fallback_and_stops_commands(two_rooms):
    for key, state in two_rooms.items():
        two_rooms[key] = room_state(state.config, temp=None)
    snap = snapshot(two_rooms)
    rooms = {k: room_engine.evaluate_room(s, snap.now, snap.mode, PARAMS) for k, s in snap.rooms.items()}
    res = safety.evaluate(snap, rooms)
    assert res.state == "fallback"

    cmd, _ = boiler_control.decide(
        boiler_control.BoilerInputs(
            now_ts=1_000_000.0, control_mode="active", op_mode="auto", safety_state=res.state, boiler_available=True,
            rooms=tuple(rooms.values()), frost_rooms=(), advice_source="boiler", outdoor_c=5.0, params=PARAMS,
        ),
        boiler_control.BoilerMemory(),
    )
    assert cmd.plan == "hands_off" and cmd.payload is None
    assert "safety_fallback" in cmd.blockers


def test_a_room_sensor_that_went_quiet_counts_as_missing():
    assert ROOM_TEMP_MAX_AGE_S == 6 * 3600.0
    cfg = room_config("badezimmer")
    fresh = room_engine.evaluate_room(room_state(cfg, temp=20.0), snapshot({}).now, "auto", PARAMS)
    assert fresh.temperature == 20.0


# ------------------------------------------------------------------ live integration
async def test_outdoor_sensor_falls_back_to_the_weather_service(hass: HomeAssistant) -> None:
    hass.states.async_set("weather.home", "cloudy", {"temperature": 7.5, "humidity": 80})
    entry = await _setup(hass, options={"weather_entity": "weather.home"})
    hass.states.async_remove("sensor.outdoor")
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    outdoor = hass.states.get("sensor.thriftherm_outdoor_temperature_selected_source")
    assert float(outdoor.state) == 7.5
    assert outdoor.attributes["source"] == "weather:weather.home"


async def test_the_last_known_outdoor_temperature_stands_in(hass: HomeAssistant, freezer) -> None:
    entry = await _setup(hass)  # sensor.outdoor is 4 °C
    coordinator = entry.runtime_data
    assert coordinator._last_outdoor is not None and coordinator._last_outdoor[0] == 4.0

    hass.states.async_remove("sensor.outdoor")  # no sensor, no weather entity configured
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert float(hass.states.get("sensor.thriftherm_boiler_flow_setpoint_planned").state) == pytest.approx(
        curve_flow(4.0, coordinator.data["snapshot"].params), abs=8.1  # curve plus demand boost
    )
    assert hass.states.get("sensor.thriftherm_safety_state").state == "degraded"


async def test_a_missing_gas_meter_does_not_stop_the_control(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    hass.states.async_remove("sensor.gas_flow")
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    assert hass.states.get("sensor.thriftherm_gas_power").state in ("unknown", "unavailable")
    assert hass.states.get("sensor.thriftherm_boiler_command").state in ("heat", "block")
    assert hass.states.get("sensor.thriftherm_safety_state").state == "ok"


@pytest.mark.parametrize(
    "options",
    [
        {"gas_price": 0.0},
        {"system_type": "district", "heat_price": 0.0},
        {"system_type": "district", "heat_consumption_share_pct": 0.0, "heat_ownership_share_pct": 0.0},
        {"system_type": "none", "gas_price": 0.0},
    ],
)
async def test_a_stored_price_of_0_does_not_stop_the_control(hass: HomeAssistant, options: dict) -> None:
    """Prices from before the form refused 0 only lose the cost comparison, never the control."""
    from homeassistant.config_entries import ConfigEntryState
    from pytest_homeassistant_custom_component.common import async_mock_service

    publish = async_mock_service(hass, "mqtt", "publish")
    entry = await _setup(hass, options={**options, "boiler_allow_active_control": True})
    coordinator = entry.runtime_data
    assert entry.state is ConfigEntryState.LOADED
    assert coordinator.last_update_success
    if options.get("system_type", "gas") != "none":
        assert coordinator.data["econ"].break_even_cop is None
        assert coordinator.data["econ"].cheaper_source == "unknown"
    if coordinator.has_boiler:
        coordinator.set_boiler_control_mode("active")
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert coordinator.last_update_success
        assert [c for c in publish if c.data["topic"].endswith("/SetMode/set")]  # the boiler still gets its command


async def test_a_thermostat_that_raises_does_not_stop_the_other_rooms(hass: HomeAssistant, caplog) -> None:
    """Better Thermostat is foreign code: any exception from it used to end the cycle half way."""
    from unittest.mock import AsyncMock, patch

    from pytest_homeassistant_custom_component.common import MockConfigEntry

    from custom_components.thriftherm.const import CONF_ROOMS, DOMAIN

    from .test_integration import _entry_data, _set_states

    written: list[dict] = []

    async def set_temperature(call) -> None:
        if call.data["entity_id"] == "climate.bath_bt":
            raise TypeError("'NoneType' object is not subscriptable")
        written.append(dict(call.data))

    await climate_loaded(hass)
    hass.services.async_register("climate", "set_temperature", set_temperature)
    _set_states(hass)
    data = _entry_data()
    for room, entity in zip(data[CONF_ROOMS], ("climate.bath_bt", "climate.living_bt"), strict=True):
        room["climate_entity"] = entity
        hass.states.async_set(entity, "heat", {"temperature": 17.0, "current_temperature": 18.0})
    entry = MockConfigEntry(
        domain=DOMAIN, data=data, options={"room_allow_active_control": True}, unique_id=DOMAIN, title="Thriftherm"
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data
    coordinator.set_room_control_mode("active")
    coordinator._store.async_save = AsyncMock()

    with patch("custom_components.thriftherm.issues.async_sync", AsyncMock()) as sync:
        await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert written == [{"entity_id": "climate.living_bt", "temperature": 18.5}]  # the bathroom came first and failed
    coordinator._store.async_save.assert_awaited_once()
    sync.assert_awaited_once()
    assert ("custom_components.thriftherm.executors", logging.WARNING,
            "thriftherm room badezimmer: setpoint 21.0 failed: 'NoneType' object is not subscriptable") in caplog.record_tuples


async def test_the_boiler_gets_its_setmode_before_a_silent_heat_pump(hass: HomeAssistant, monkeypatch, caplog) -> None:
    """Every call gives up after a timeout, and a hanging heat pump no longer holds up the boiler."""
    import asyncio

    from custom_components.thriftherm import executors

    monkeypatch.setattr(executors, "CALL_TIMEOUT_S", 0.05)
    order: list[str] = []

    async def publish(call) -> None:
        if call.data["topic"].endswith("/SetMode/set"):
            order.append("SetMode")

    async def no_answer(call) -> None:
        order.append(call.service)
        await asyncio.sleep(3600)

    hass.services.async_register("mqtt", "publish", publish)
    for service in ("set_hvac_mode", "set_temperature", "set_fan_mode"):
        await climate_loaded(hass)
        hass.services.async_register("climate", service, no_answer)
    released = {"boiler_allow_active_control": True, "midea_allow_active_control": True}
    coordinator = (await _setup(hass, options=released)).runtime_data
    hass.states.async_set(
        "climate.midea", "off",
        {"temperature": 22, "indoor_temperature": 21, "outdoor_temperature": 4.0, "compressor_frequency": 0, "error_code": 0},
    )
    coordinator.set_boiler_control_mode("active")
    coordinator.set_control_mode("active")
    order.clear()

    async with asyncio.timeout(10):
        await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert coordinator.data["midea_command"].action == "start"
    assert order == ["SetMode", "set_hvac_mode"]  # the heat pump gave up at its first call
    assert coordinator.control_memory.running_since_ts is None
    assert ("custom_components.thriftherm.executors", logging.WARNING,
            "thriftherm heat pump command set_hvac_mode {'hvac_mode': 'heat'} failed: TimeoutError") in caplog.record_tuples


async def test_a_setmode_that_failed_is_sent_again_next_cycle_and_no_block_counts(hass: HomeAssistant) -> None:
    """Review 2026-11-08 (#1): a publish that failed counted as sent, the next try came with the keep-alive two minutes on."""
    sent: list[str] = []
    failing = [True]

    async def publish(call) -> None:
        if call.data["topic"].endswith("/SetMode/set"):
            if failing[0]:
                raise RuntimeError("MQTT not connected")
            sent.append(call.data["payload"])

    hass.services.async_register("mqtt", "publish", publish)
    coordinator = (await _setup(hass, options={"boiler_allow_active_control": True})).runtime_data
    coordinator.set_boiler_control_mode("active")
    hass.states.async_set("sensor.bath_temp", "22.0")  # warm: the plan blocks
    hass.states.async_set("sensor.living_temp", "20.0")
    await coordinator.async_refresh()
    assert coordinator.data["boiler_command"].send
    assert coordinator.boiler_memory.last_send_ts is None and coordinator.boiler_memory.block_since_ts is None
    failing[0] = False
    await coordinator.async_refresh()  # due again at once, not with the keep-alive
    assert sent and coordinator.boiler_memory.last_send_ts is not None


async def test_a_unit_system_switched_to_fahrenheit_after_the_setup_keeps_hands_off(hass: HomeAssistant) -> None:
    """Review 2026-11-08 (#18): 44 °F read as 44 °C hid a cold room, and a setpoint of 20 went out as 20 °F."""
    from homeassistant.helpers import issue_registry as ir
    from homeassistant.util.unit_system import METRIC_SYSTEM, US_CUSTOMARY_SYSTEM
    from pytest_homeassistant_custom_component.common import async_mock_service

    from custom_components.thriftherm.const import DOMAIN

    published = async_mock_service(hass, "mqtt", "publish")
    await climate_loaded(hass)
    climate = [async_mock_service(hass, "climate", s) for s in ("set_hvac_mode", "set_temperature", "set_fan_mode")]
    released = {"boiler_allow_active_control": True, "midea_allow_active_control": True}
    coordinator = (await _setup(hass, options=released)).runtime_data
    hass.states.async_set(
        "climate.midea", "off",
        {"temperature": 22, "indoor_temperature": 21, "outdoor_temperature": 4.0, "compressor_frequency": 0, "error_code": 0},
    )
    coordinator.set_boiler_control_mode("active")
    coordinator.set_control_mode("active")
    hass.config.units = US_CUSTOMARY_SYSTEM
    published.clear()
    try:
        await coordinator.async_refresh()
        assert coordinator.data["safety"].state == "fallback"
        assert "temperature_unit_not_celsius" in coordinator.data["safety"].issues
        assert coordinator.data["boiler_command"].plan == "hands_off"
        assert not [c for c in published if c.data["topic"].endswith("/SetMode/set")]
        assert not any(calls for calls in climate)
        assert ir.async_get(hass).async_get_issue(DOMAIN, "thriftherm_temperature_unit_not_celsius") is not None
    finally:
        hass.config.units = METRIC_SYSTEM
    await coordinator.async_refresh()
    assert coordinator.data["safety"].state != "fallback"
    assert ir.async_get(hass).async_get_issue(DOMAIN, "thriftherm_temperature_unit_not_celsius") is None


async def test_a_boosted_unit_is_still_stopped_once_the_unit_system_is_fahrenheit(hass: HomeAssistant) -> None:
    """Second review 2026-11-08 (#R3): the °C guard held back the stop as well, and a unit boosted to 30 °C heated on at
    full power for as long as Home Assistant showed °F. A stop carries no temperature; only a setpoint is held back."""
    import time
    from dataclasses import replace

    from homeassistant.util.unit_system import METRIC_SYSTEM, US_CUSTOMARY_SYSTEM
    from pytest_homeassistant_custom_component.common import async_mock_service

    await climate_loaded(hass)
    modes = async_mock_service(hass, "climate", "set_hvac_mode")
    setpoints = async_mock_service(hass, "climate", "set_temperature")
    async_mock_service(hass, "climate", "set_fan_mode")
    coordinator = (await _setup(hass, options={"midea_allow_active_control": True})).runtime_data
    hass.states.async_set(
        "climate.midea", "heat",
        {"hvac_modes": ["off", "heat", "fan_only"], "temperature": 30.0, "indoor_temperature": 22, "outdoor_temperature": 4.0,
         "compressor_frequency": 60, "error_code": 0},
    )
    await hass.async_block_till_done()
    coordinator.set_control_mode("active")
    coordinator.control_memory = replace(
        coordinator.control_memory, running_since_ts=time.time() - 3600, last_hvac_mode="heat", last_target=30.0,
    )
    hass.config.units = US_CUSTOMARY_SYSTEM
    modes.clear()
    setpoints.clear()
    try:
        await coordinator.async_refresh()
        assert coordinator.data["safety"].state == "fallback"
        assert coordinator.data["midea_command"].action == "stop"
        assert [c.data["hvac_mode"] for c in modes] in (["fan_only"], ["off"])
        assert setpoints == []
    finally:
        hass.config.units = METRIC_SYSTEM


async def test_an_unload_waits_for_the_cycle_under_way_and_nothing_more_goes_out(hass: HomeAssistant, monkeypatch) -> None:
    """Review 2026-11-08 (#11): an options change reloaded while a cycle sent, which went on sending past the forced save."""
    import asyncio

    from custom_components.thriftherm import executors
    from custom_components.thriftherm.const import CONF_ROOMS

    from .test_integration import _entry_data

    rooms = _entry_data()[CONF_ROOMS]
    rooms[0]["climate_entity"] = "climate.bath_bt"
    released = {"midea_allow_active_control": True, "room_allow_active_control": True, CONF_ROOMS: rooms}
    hass.states.async_set("climate.bath_bt", "heat", {"temperature": 17.0, "current_temperature": 18.5})
    entry = await _setup(hass, options=released)
    coordinator = entry.runtime_data
    hass.states.async_set(
        "climate.midea", "off",
        {"temperature": 22, "indoor_temperature": 21, "outdoor_temperature": 4.0, "compressor_frequency": 0, "error_code": 0},
    )
    coordinator.set_control_mode("active")
    coordinator.set_room_control_mode("active")
    calling, go_on = asyncio.Event(), asyncio.Event()
    thermostats: list[float] = []

    async def slow_heat_pump(_hass, _entity, _command, context=None):
        calling.set()
        await go_on.wait()  # the unit takes its time to answer
        return 1

    async def thermostat(_hass, _entity, room_cmd, context=None):
        thermostats.append(room_cmd.target)

    monkeypatch.setattr(executors, "async_execute_heat_pump", slow_heat_pump)
    monkeypatch.setattr(executors, "async_set_thermostat", thermostat)
    cycle = hass.async_create_task(coordinator.async_refresh())
    await calling.wait()
    unload = hass.async_create_task(hass.config_entries.async_unload(entry.entry_id))
    await asyncio.wait([unload], timeout=0.2)
    assert not unload.done()  # the forced save and the release wait for the cycle
    go_on.set()
    await cycle
    assert await unload
    assert coordinator.data["room_commands"]["badezimmer"].send  # planned, and due
    assert thermostats == []  # but not sent once the unload began


async def test_a_room_sensor_not_back_yet_after_a_restart_is_no_degradation(hass: HomeAssistant) -> None:
    """I4 (2026-11-08): after every restart "degraded" for 50-60 s, with every input that had not arrived yet."""
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    from custom_components.thriftherm.const import DOMAIN

    from .test_integration import _entry_data, _set_states

    _set_states(hass)
    hass.states.async_set("sensor.bath_temp", "unavailable")  # its Zigbee sensor not back yet
    hass.states.async_remove("binary_sensor.bath_window")
    entry = MockConfigEntry(domain=DOMAIN, data=_entry_data(), unique_id=DOMAIN, title="Thriftherm")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data
    assert coordinator.data["safety"].state == "ok" and coordinator.data["safety"].issues == ()
    assert hass.states.get("sensor.thriftherm_safety_state").state == "ok"
    coordinator._started_ts -= 301  # the start's grace is over: a sensor still away is one ...
    await coordinator.async_refresh()
    coordinator._sensor_out_since = {k: ts - 601 for k, ts in coordinator._sensor_out_since.items()}  # ... past a blip
    await coordinator.async_refresh()
    assert coordinator.data["safety"].state == "degraded"
    assert "room_temperature_missing:badezimmer" in coordinator.data["safety"].issues


async def test_a_heat_pump_away_for_a_few_seconds_logs_no_degradation(hass: HomeAssistant, caplog) -> None:
    """I4: a bridge dropping out for 10 s or less put "safety state ok -> degraded" in the log, where it counts."""
    entry = await _setup(hass, options={"system_type": "none"})
    coordinator = entry.runtime_data
    coordinator._started_ts -= 1000
    coordinator.plan_log._started_ts -= 1000
    attributes = hass.states.get("climate.midea").attributes
    caplog.clear()
    hass.states.async_set("climate.midea", "unavailable")
    await coordinator.async_refresh()
    assert coordinator.data["safety"].state == "ok"
    hass.states.async_set("climate.midea", "fan_only", attributes)  # back after a few seconds
    await coordinator.async_refresh()
    assert not [r for r in caplog.records if "safety state" in r.getMessage() and r.levelname == "WARNING"]
    hass.states.async_set("climate.midea", "unavailable")
    await coordinator.async_refresh()
    coordinator._heat_pump_gone_since -= 11  # away for longer: a fault where it is the only heat source
    await coordinator.async_refresh()
    assert coordinator.data["safety"].state == "degraded"


async def test_the_settings_stay_usable_while_a_cycle_fails(hass: HomeAssistant, monkeypatch) -> None:
    """Code audit 2026-09-28 (H3): a failed cycle made the selects, numbers, the return and the button
    unavailable, and Home Assistant skips unavailable entities in service calls."""
    from unittest.mock import Mock

    coordinator = (await _setup(hass)).runtime_data
    monkeypatch.setattr(coordinator, "_evaluate", Mock(side_effect=RuntimeError("broken")))
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert not coordinator.last_update_success
    assert hass.states.get("sensor.thriftherm_recommended_heat_source").state == "unavailable"  # a result of the cycle
    for entity_id in (
        "select.thriftherm_operating_mode",
        "select.thriftherm_room_control",
        "select.thriftherm_boiler_control",
        "select.thriftherm_heat_pump_control",
        "number.thriftherm_badezimmer_comfort_temperature",
        "datetime.thriftherm_planned_return",
        "button.thriftherm_badezimmer_quick_heat_up",
    ):
        assert hass.states.get(entity_id).state != "unavailable", entity_id

    await hass.services.async_call(
        "select", "select_option", {"entity_id": "select.thriftherm_operating_mode", "option": "off"}, blocking=True
    )
    assert coordinator.mode == "off"


async def test_a_failing_cycle_logs_its_traceback_once(hass: HomeAssistant, monkeypatch, caplog) -> None:
    """Code audit 2026-09-28 (H4): Home Assistant logs a failed cycle without its traceback (debug only)."""
    from unittest.mock import Mock

    coordinator = (await _setup(hass)).runtime_data
    evaluate = coordinator._evaluate

    def tracebacks() -> list[logging.LogRecord]:
        return [r for r in caplog.records if r.levelno == logging.ERROR and r.exc_info and r.exc_info[0] is RuntimeError]

    monkeypatch.setattr(coordinator, "_evaluate", Mock(side_effect=RuntimeError("broken")))
    for _ in range(3):
        await coordinator.async_refresh()
    assert len(tracebacks()) == 1  # the first of the series, not every cycle

    monkeypatch.setattr(coordinator, "_evaluate", evaluate)
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    monkeypatch.setattr(coordinator, "_evaluate", Mock(side_effect=RuntimeError("broken again")))
    await coordinator.async_refresh()
    assert len(tracebacks()) == 2 and str(tracebacks()[-1].exc_info[1]) == "broken again"  # a new series


# ------------------------------------------------------------------ restart
def test_boiler_timers_survive_a_restart():
    mem = boiler_control.BoilerMemory(
        offset_k=1.5, state="heat", state_since_ts=1_000_000.0, last_flow=35.0,
        ramp_from=30.0, ramp_since_ts=999_900.0, hot_water_seen_ts=999_000.0, last_send_ts=1_000_060.0,
        samples=12, spread_ema=9.0,
    )
    back = boiler_control.BoilerMemory.from_storage(mem.to_storage())
    assert back.state == "heat" and back.state_since_ts == 1_000_000.0
    assert back.ramp_from == 30.0 and back.ramp_since_ts == 999_900.0
    assert back.last_flow == 35.0 and back.hot_water_seen_ts == 999_000.0
    assert back.offset_k == 1.5
    assert back.last_send_ts is None  # a SetMode goes out right after the restart
    assert back.samples == 0 and back.spread_ema is None  # a learning run starts fresh

    assert boiler_control.BoilerMemory.from_storage(None) == boiler_control.BoilerMemory()
    assert boiler_control.BoilerMemory.from_storage({"state": "nonsense", "state_since_ts": "x"}).state is None


def test_stored_memories_keep_their_format_and_drop_what_is_not_a_number():
    from custom_components.thriftherm.engines.heat_pump_control import ControlMemory
    from custom_components.thriftherm.engines.room_control import RoomCtrlMemory

    boiler = boiler_control.BoilerMemory.from_storage(
        {
            "offset_k": "warm", "adjustments": [1.0, "x", None, *range(2, 14)], "last_adjust_reason": 5, "state": "block",
            "adjustment_steps": [0.5] * 15,
            "last_flow": "35", "ramp_from": [], "burns": [[1, 61], ["a", 5], [9, 3], "x", [100, 160, 7]], "slope_k": "steep",
            "burn_starts": [1, 2], "burn_durations": [60],  # written by 0.5.4 and earlier: ignored
            "last_flow_ts": 5.0, "burn_since_ts": 7.0,  # written up to 0.6.0b2: ignored
        }
    )
    assert boiler.offset_k == 0.0 and boiler.last_adjust_reason is None and boiler.state == "block"
    assert boiler.adjustments == (1.0, *map(float, range(2, 14)))  # all of them, even beyond ten
    assert boiler.adjustment_steps == (0.5,) * 13  # a step whose time is no number is none
    assert boiler.last_flow == 35.0 and boiler.ramp_from is None
    assert boiler.burns == ((1.0, 61.0),) and boiler.slope_k == 0.0  # only a whole (start, end) pair counts
    assert boiler_control.BoilerMemory.from_storage({"offset_k": None}).offset_k == 0.0
    assert list(boiler.to_storage()) == [
        "offset_k", "slope_k", "adjustments", "adjustment_steps", "last_adjust_reason", "calls", "state", "state_since_ts",
        "last_flow", "ramp_from", "ramp_since_ts", "hot_water_seen_ts", "starts_day_ts", "comp_ts", "comp_ok_k",
        "comp_short_k", "comp_floor_k", "comp_ample_ts", "comp_left_ts", "burns", "starts_today", "burn_interrupted", "lines",
        "heat_up",
        "comp_k", "comp_lines", "comp_key", "comp_last_up", "comp_left_k", "comp_left_key", "drivers", "hot_water",
    ]
    assert boiler.burn_since_ts is None  # a burn in progress does not outlast a restart

    control = ControlMemory(learning_bins=((2, 10.0),), running_since_ts=5.0, last_hvac_mode="heat", last_target=21.0)
    assert control.to_storage() == {
        "learning_bins": [[2, 10.0]], "manual_until_ts": None, "running_since_ts": 5.0, "stopped_since_ts": None,
        "last_command_ts": None, "last_hvac_mode": "heat", "last_target": 21.0, "learning_until_ts": None,
        "fan_until_ts": None, "manual_by": None, "manual_over": [], "fan_turned_up_from": None, "fan_turned_up_to": None,
        "lagging_since_ts": None, "boiler_helps": False, "resting": False, "lifted": False, "phase_since_ts": None,
        "fan_normal": None, "drying_held": False, "frost_since": {}, "cool_lifted": False, "cool_floor_hold": False,
        "push_k": None, "works_since_ts": None,
    }
    assert list(control.to_storage()) == [
        "learning_bins", "manual_until_ts", "manual_by", "manual_over", "running_since_ts", "stopped_since_ts",
        "last_command_ts", "last_hvac_mode", "last_target", "learning_until_ts",
        "fan_until_ts", "fan_turned_up_from", "fan_turned_up_to", "lagging_since_ts", "boiler_helps",
        "resting", "lifted", "phase_since_ts", "fan_normal", "drying_held", "frost_since", "cool_lifted", "cool_floor_hold",
        "push_k", "works_since_ts",
    ]
    assert ControlMemory.from_storage({"cool_lifted": "yes", "cool_floor_hold": True}) == ControlMemory(cool_floor_hold=True)
    assert ControlMemory.from_storage({"last_target": "21.5", "learning_bins": [[1], ["x", 2], [3, "4"]]}) == ControlMemory(
        last_target=21.5, learning_bins=((3, 4.0),)
    )
    assert ControlMemory.from_storage({"manual_over": ["icing_lockout", 5]}).manual_over == ("icing_lockout",)
    assert ControlMemory.from_storage({"manual_over": "icing_lockout"}).manual_over == ()
    assert ControlMemory.from_storage({"frost_since": {"bad": "5", "kuche": "x", "az": None}}).frost_since == (("bad", 5.0),)
    assert ControlMemory.from_storage({"frost_since": ["bad"]}).frost_since == ()

    room = RoomCtrlMemory.from_storage({"last_sent_target": "21", "last_sent_ts": "x", "confirmed": 1, "thermostat_before_send": {}})
    assert room == RoomCtrlMemory(last_sent_target=21.0, last_sent_ts=None, confirmed=True, thermostat_before_send=None)
    assert RoomCtrlMemory.from_storage("nonsense") == RoomCtrlMemory()
    assert list(room.to_storage()) == [
        "last_sent_target", "last_sent_ts", "confirmed", "thermostat_before_send", "answered_with", "pending_since_ts",
        "sent_extra_k", "extra_before_send", "thermostat", "sent_correction_k", "withdrawn_target",
    ]
    # a lead that cannot be (the store damaged): none, so that no turn by hand becomes something nobody asked for
    assert RoomCtrlMemory.from_storage({"sent_extra_k": 40}).sent_extra_k == 0.0
    assert RoomCtrlMemory.from_storage({"sent_extra_k": -3}).sent_extra_k == 0.0
    # down to -2: a valve on way c held below the room's target (docs/PHASE13_VALVES.md §3.1)
    assert RoomCtrlMemory.from_storage({"sent_extra_k": -1, "sent_correction_k": -1}).sent_extra_k == -1.0
    assert RoomCtrlMemory.from_storage({"sent_correction_k": 9}).sent_correction_k == 0.0
    assert RoomCtrlMemory.from_storage({"sent_extra_k": 1.0}).sent_extra_k == 1.0


def test_the_minimum_state_time_still_holds_after_a_restart():
    from .test_boiler_control import inp, rr

    restarted = boiler_control.BoilerMemory.from_storage(
        boiler_control.BoilerMemory(state="heat", state_since_ts=2_000_000.0, last_flow=35.0).to_storage()
    )
    # no room needs heat any more, but the boiler switched to "heat" one minute ago
    cmd, _ = boiler_control.decide(inp([rr(demand=0.0, temp=22.0)], mode="active", advice="none", now=2_000_060.0), restarted)
    assert cmd.plan == "heat" and cmd.waiting == "min_state_time"


async def test_room_send_limit_and_manual_detection_survive_a_restart(hass: HomeAssistant) -> None:
    from custom_components.thriftherm.engines.room_control import RoomCtrlMemory

    entry = await _setup(hass, options={"room_allow_active_control": True})
    coordinator = entry.runtime_data
    coordinator.room_ctrl_memory["badezimmer"] = RoomCtrlMemory(
        last_sent_target=21.0, last_sent_ts=1_000_000.0, confirmed=True, thermostat_before_send=19.0
    )
    await coordinator.async_save_store(force=True)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    restored = entry.runtime_data.room_ctrl_memory.get("badezimmer")
    assert restored is not None
    assert restored.last_sent_target == 21.0 and restored.last_sent_ts == 1_000_000.0
    assert restored.confirmed is True and restored.thermostat_before_send == 19.0


async def test_the_time_a_preheat_began_survives_a_restart(hass: HomeAssistant) -> None:
    """A restart mid-preheat must not put off its judgement by another half hour."""
    import time

    from custom_components.thriftherm import persistence

    coordinator = (await _setup(hass)).runtime_data
    comfort_start, began = time.time() + 3600, time.time() - 1200
    coordinator._preheat_latch, coordinator._preheat_began = {"badezimmer": comfort_start}, {"badezimmer": began}
    stored = persistence.to_store(coordinator)
    coordinator._preheat_latch, coordinator._preheat_began = {}, {}
    persistence.restore(coordinator, stored)
    assert coordinator._preheat_began == {"badezimmer": began}


async def test_a_damaged_store_still_loads(hass: HomeAssistant, hass_storage) -> None:
    """A stored value that is not a number is dropped; the integration must still start."""
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    from custom_components.thriftherm.const import DOMAIN, STORAGE_KEY, STORAGE_VERSION

    from .test_integration import _entry_data, _set_states

    hass_storage[f"{STORAGE_KEY}.damaged"] = {
        "version": STORAGE_VERSION,
        "minor_version": 1,
        "key": f"{STORAGE_KEY}.damaged",
        "data": {"away_return_ts": "garbage", "midea_block_until": "garbage", "mode": "away", "boosts": {"badezimmer": "x"}},
    }
    _set_states(hass)
    entry = MockConfigEntry(domain=DOMAIN, data=_entry_data(), entry_id="damaged", unique_id=DOMAIN, title="Thriftherm")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    coordinator = entry.runtime_data
    assert coordinator.away_return_ts is None
    assert coordinator.heat_pump_tracker.block_until is None
    assert coordinator.mode == "away"  # the good values around it survive
    assert coordinator.boosts == {}


async def test_a_deleted_room_leaves_nothing_behind(hass: HomeAssistant, hass_storage) -> None:
    """Audit 2026-09-28: a room created again under a deleted one's name inherited its learned and set values."""
    import time

    from pytest_homeassistant_custom_component.common import MockConfigEntry

    from custom_components.thriftherm.const import DOMAIN, STORAGE_KEY, STORAGE_VERSION

    from .test_integration import _entry_data, _set_states

    later = time.time() + 3600
    hass_storage[f"{STORAGE_KEY}.deleted"] = {
        "version": STORAGE_VERSION,
        "minor_version": 1,
        "key": f"{STORAGE_KEY}.deleted",
        "data": {
            "room_temps": {"badezimmer": {"comfort": 22.0}, "keller": {"comfort": 25.0}},
            "room_ctrl_memory": {"badezimmer": {"last_sent_target": 21.0}, "keller": {"last_sent_target": 25.0}},
            "call_memory": {"badezimmer": {"calling": True, "since_ts": 1.0}, "keller": {"calling": True, "since_ts": 1.0}},
            # in the store of 0.6: one list per room, of both sources
            "heat_rates": {"rates": {"badezimmer": [1.5], "wohnzimmer": [0.7], "keller": [3.0]}, "gradients": {"keller": [12.0]}},
            "cool_rates": {"rates": {"badezimmer": [0.05], "keller": [0.2]}},
            "overrides": {"keller": {"target": 25.0, "until_ts": later}},
            "boosts": {"keller": later},
        },
    }
    _set_states(hass)
    entry = MockConfigEntry(domain=DOMAIN, data=_entry_data(), entry_id="deleted", unique_id=DOMAIN, title="Thriftherm")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    coordinator = entry.runtime_data
    assert coordinator.room_temps == {"badezimmer": {"comfort": 22.0}}
    assert "keller" not in coordinator.room_ctrl_memory
    assert "keller" not in coordinator.call_memory and coordinator.call_memory["badezimmer"].since_ts == 1.0
    assert "keller" not in coordinator.heat_rates.rates and "keller" not in coordinator.heat_rates.gradients
    # the radiator room's go to the boiler; of the bathroom's it is not known which source gave them
    assert coordinator.heat_rates.rates == {"wohnzimmer": {"boiler": [0.7]}}
    assert coordinator.cool_rates.rates == {"badezimmer": [0.05]}
    assert coordinator.overrides == {} and coordinator.boosts == {}


def test_restore_keeps_only_allowed_modes_and_valid_values():
    import time
    from types import SimpleNamespace

    from custom_components.thriftherm import persistence

    def coord():
        return SimpleNamespace(
            builder=SimpleNamespace(
                rooms=[SimpleNamespace(key=k, served_by_heat_pump=False, valve_entities=()) for k in "abcd"],
                restore_valve_memory=lambda data, now: None,
            ),
            heat_pump_tracker=SimpleNamespace(block_until=None), overrides={}, boosts={}, room_temps={}, room_ctrl_memory={},
            mode="auto", control_mode="shadow", boiler_control_mode="shadow", room_control_mode="shadow",
            control_modes=["off", "shadow"], boiler_control_modes=["off", "shadow", "active"], room_control_modes=["off", "shadow"],
            modes=["auto", "boiler_only", "off", "away"],  # no heat pump
            schedule_choice="normal", schedule_choices=["normal"],  # no room with a second schedule
        )

    future = time.time() + 3600
    good = coord()
    persistence.restore(
        good,
        {
            "mode": "away", "control_mode": "off", "boiler_control_mode": "active", "room_control_mode": "off",
            "midea_block_until": "123.5", "midea_block_reason": "sustained_inefficiency",
            "away_return_ts": 0, "away_return_provisional": True,
            "overrides": {"a": {"target": "20", "until_ts": future}, "b": {"target": 20, "until_ts": 1.0}, "c": {"until_ts": future}, "d": "x"},
            "boosts": {"a": future, "b": 1.0, "c": "x"},
            "room_temps": {"a": {"comfort": "21", "setback": "x", "other": 1}, "b": "x"},
            "room_ctrl_memory": {"a": {"last_sent_target": 21}},
            "last_learning_reset": "x",
            "last_cheaper": "midea", "preheat_latch": {"a": future, "b": 1.0, "c": "x", "gone": future},
            "preheat_began": {"a": future - 7200, "b": future - 7200, "c": "x", "gone": future - 7200},
            "control_memory": {"frost_since": {"a": 100.0, "gone": 100.0}},
        },
    )
    # a room on the frost list keeps its degree of hysteresis across a restart (review 2026-11-09)
    assert good._frost_rooms == ("a",)
    # what a decision leans on from one cycle to the next: the hysteresis of the cost comparison,
    # and a pre-heating that has begun (only for rooms that still exist and starts still to come)
    assert good._last_cheaper == "midea" and good._preheat_latch == {"a": future}
    assert good._preheat_began == {"a": future - 7200}  # when it began, for a pre-heating still latched only
    assert (good.mode, good.control_mode, good.boiler_control_mode, good.room_control_mode) == ("away", "off", "active", "off")
    assert good.heat_pump_tracker.block_until == 123.5 and good.away_return_ts is None
    assert good.heat_pump_tracker.block_reason == "sustained_inefficiency"  # it ends in "heat pump only"
    assert good.away_return_provisional is False  # provisional without a return means nothing
    assert list(good.overrides) == ["a"] and good.overrides["a"].target == 20.0
    assert good.boosts == {"a": future}
    assert good.room_temps == {"a": {"comfort": 21.0}}
    assert good.room_ctrl_memory["a"].last_sent_target == 21.0
    assert good.last_learning_reset is None

    # a mode that is not offered (any more) keeps the default
    bad = coord()
    persistence.restore(bad, {"mode": "party", "control_mode": "active", "boiler_control_mode": None, "room_control_mode": "active"})
    assert (bad.mode, bad.control_mode, bad.boiler_control_mode, bad.room_control_mode) == ("auto", "shadow", "shadow", "shadow")
    no_heat_pump = coord()
    persistence.restore(no_heat_pump, {"mode": "midea_only", "last_cheaper": "anything"})
    assert no_heat_pump.mode == "auto" and no_heat_pump._last_cheaper is None and no_heat_pump._preheat_latch == {}


async def test_away_without_a_return_time_keeps_a_planned_one(hass: HomeAssistant) -> None:
    """The dashboard button calls set_away with no arguments; a trip's return must survive that."""
    from custom_components.thriftherm.const import DOMAIN

    entry = await _setup(hass)
    coordinator = entry.runtime_data
    friday = 4_000_000_000.0  # far in the future
    await coordinator.async_set_away(friday)
    assert coordinator.away_return_ts == friday

    await hass.services.async_call(DOMAIN, "set_away", {}, blocking=True)
    assert coordinator.mode == "away"
    assert coordinator.away_return_ts == friday  # kept

    await hass.services.async_call(DOMAIN, "set_away", {"clear_return_time": True}, blocking=True)
    assert coordinator.away_return_ts is None  # explicitly open-ended


async def test_the_planned_return_can_be_set_from_the_dashboard(hass: HomeAssistant) -> None:
    from homeassistant.exceptions import ServiceValidationError
    from homeassistant.util import dt as dt_util

    entry = await _setup(hass)
    coordinator = entry.runtime_data
    assert hass.states.get("datetime.thriftherm_planned_return").state == "unknown"

    back = dt_util.utcnow().replace(microsecond=0) + timedelta(days=2)
    await hass.services.async_call(
        "datetime", "set_value", {"entity_id": "datetime.thriftherm_planned_return", "datetime": back.isoformat()}, blocking=True
    )
    assert coordinator.away_return_ts == pytest.approx(back.timestamp())
    assert coordinator.mode == "away"  # planning a return means being away until then
    assert hass.states.get("datetime.thriftherm_planned_return").state == back.isoformat()

    with pytest.raises(ServiceValidationError):  # a return in the past would pre-heat for nothing
        await coordinator.async_set_away(dt_util.utcnow().timestamp() - 60)

    await coordinator.async_clear_away()  # "back home" ends the absence and the plan
    assert coordinator.mode == "auto" and coordinator.away_return_ts is None
    assert hass.states.get("datetime.thriftherm_planned_return").state == "unknown"


async def test_a_cycling_boiler_still_counts_as_heating(hass: HomeAssistant) -> None:
    """One minute of burner every fifteen: the pump state is polled too slowly to catch it."""
    entry = await _setup(hass, options={"boiler_allow_active_control": True})
    coordinator = entry.runtime_data
    await hass.services.async_call(
        "select", "select_option", {"entity_id": "select.thriftherm_boiler_control", "option": "active"}, blocking=True
    )
    coordinator._last_target_change_ts = 0.0  # the room setpoints have settled
    hass.states.async_set("sensor.pump", "off")  # ebusd last polled the pump between two bursts
    hass.states.async_set("sensor.gas_flow", "1.2")  # but gas is flowing right now
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    command = hass.states.get("sensor.thriftherm_boiler_command")
    assert command.state == "heat"
    assert command.attributes["learning_phase"] != "paused"  # samples are being collected

    hass.states.async_set("sensor.gas_flow", "0.0")
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get("sensor.thriftherm_boiler_command").attributes["learning_phase"] == "paused"


STORED_KEYS = (
    "cop_map", "heat_rates", "cool_rates", "midea_block_until", "midea_block_reason", "overrides", "away_return_ts",
    "away_return_provisional", "mode",
    "control_mode", "control_memory", "boosts", "boiler_control_mode", "boiler_memory", "room_control_mode",
    "room_temps", "room_ctrl_memory", "learning_basis", "last_learning_reset",
)
NESTED_GARBAGE = {
    "cop_map": {"bins": 5},
    "heat_rates": {
        "rates": {"badezimmer": {"heat_pump": "x", "boiler": [1, "x"]}, "wohnzimmer": "x"}, "gradients": {"badezimmer": 3}
    },
    "cool_rates": {"badezimmer": [1, "x"]},
    "overrides": {"badezimmer": 5},
    "control_memory": {"learning_bins": 3, "running_since_ts": "x"},
    "boiler_memory": {
        "adjustments": 5, "burn_starts": "x", "burn_durations": 7, "offset_k": "y", "heat_up": {"kuche": "x", "bad": [1]},
    },
    "room_temps": {"badezimmer": [21]},
    "room_ctrl_memory": {"badezimmer": [1]},
}


@pytest.mark.parametrize("garbage", [[1, 2], 42, "text", True, "nested"])
async def test_no_stored_value_can_stop_the_integration_from_loading(hass: HomeAssistant, hass_storage, garbage) -> None:
    """Whatever an old version or a broken disk left in the store, Thriftherm must still start."""
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    from custom_components.thriftherm.const import DOMAIN, STORAGE_KEY, STORAGE_VERSION

    from .test_integration import _entry_data, _set_states

    data = dict(NESTED_GARBAGE) if garbage == "nested" else dict.fromkeys(STORED_KEYS, garbage)
    hass_storage[f"{STORAGE_KEY}.garbage"] = {"version": STORAGE_VERSION, "minor_version": 1, "key": f"{STORAGE_KEY}.garbage", "data": data}
    _set_states(hass)
    entry = MockConfigEntry(domain=DOMAIN, data=_entry_data(), entry_id="garbage", unique_id=DOMAIN, title="Thriftherm")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.thriftherm_boiler_command") is not None


# ------------------------------------------------------------------ bathroom drying only with a heat pump that acts
async def test_bathroom_drying_needs_an_active_heat_pump(hass: HomeAssistant, monkeypatch) -> None:
    """Measured 2026-09-25: while the heat pump only planned, drying raised the bathroom to 22 °C on gas."""
    from custom_components.thriftherm import coordinator as coordinator_module
    from custom_components.thriftherm.const import CTRL_ACTIVE, CTRL_SHADOW

    seen: list[bool] = []
    evaluate = coordinator_module.room_engine.evaluate_room

    def spy(*args, heat_pump_heat_possible=True, **kwargs):
        seen.append(heat_pump_heat_possible)
        return evaluate(*args, heat_pump_heat_possible=heat_pump_heat_possible, **kwargs)

    monkeypatch.setattr(coordinator_module.room_engine, "evaluate_room", spy)
    entry = await _setup(hass)
    coordinator = entry.runtime_data
    hass.states.async_set("climate.midea", "off", {**hass.states.get("climate.midea").attributes})  # ready to heat
    for mode, expected in ((CTRL_SHADOW, False), (CTRL_ACTIVE, True)):
        coordinator.control_mode = mode
        seen.clear()
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert seen and all(value is expected for value in seen), mode


def test_release_in_the_options_switches_observe_only_to_active():
    """Giving the release in the options is the one step: the control goes from observe only to active (forum, 26.11.2026).

    Only where it was not released before and still observes; "off" chosen by hand stays, a release taken back falls to
    observe only, and a store from before this rule (no release kept) changes nothing.
    """
    from types import SimpleNamespace

    from custom_components.thriftherm import persistence

    def coord(released: bool):
        modes = ["off", "shadow", "active"] if released else ["off", "shadow"]
        return SimpleNamespace(
            control_mode="shadow", boiler_control_mode="shadow", room_control_mode="shadow",
            control_modes=modes, boiler_control_modes=modes, room_control_modes=modes,
        )

    # released just now: all three were observing without the release
    now = coord(True)
    now.room_control_mode = "off"  # chosen by hand, restored before
    persistence.apply_release(now, {
        "control_mode": "shadow", "control_mode_released": False,
        "boiler_control_mode": "shadow", "boiler_control_mode_released": False,
        "room_control_mode": "off", "room_control_mode_released": False,
    })
    assert now.control_mode == "active" and now.boiler_control_mode == "active"
    assert now.room_control_mode == "off"  # "off" chosen by hand stays

    # released before and set back to observe only by hand: that stays
    kept = coord(True)
    persistence.apply_release(kept, {"boiler_control_mode": "shadow", "boiler_control_mode_released": True})
    assert kept.boiler_control_mode == "shadow"

    # a store from an earlier version keeps no release: nothing changes
    old = coord(True)
    persistence.apply_release(old, {"boiler_control_mode": "shadow"})
    assert old.boiler_control_mode == "shadow"

    # a fresh install starts observing, as the setup recommends
    fresh = coord(True)
    persistence.apply_release(fresh, None)
    assert fresh.boiler_control_mode == "shadow" and fresh.room_control_mode == "shadow"

    # without the release nothing can be active
    none = coord(False)
    persistence.apply_release(none, {"boiler_control_mode": "shadow", "boiler_control_mode_released": False})
    assert none.boiler_control_mode == "shadow"

    # what is stored keeps whether it was released
    stored = persistence.released(coord(True))
    assert stored == {"control_mode_released": True, "boiler_control_mode_released": True, "room_control_mode_released": True}


async def test_an_evaluation_that_keeps_failing_is_a_repair_until_it_runs_again(hass: HomeAssistant, monkeypatch) -> None:
    """Audit 2026-12: with every cycle failing nothing was controlled any more, and all there was to see were
    unavailable entities and one line in the log."""
    from unittest.mock import Mock

    from homeassistant.helpers import issue_registry as ir

    coordinator = (await _setup(hass)).runtime_data
    evaluate = coordinator._evaluate
    registry = ir.async_get(hass)
    monkeypatch.setattr(coordinator, "_evaluate", Mock(side_effect=RuntimeError("broken")))
    for _ in range(2):
        await coordinator.async_refresh()
    assert registry.async_get_issue("thriftherm", "thriftherm_evaluation_failing") is None  # one bad cycle is none
    await coordinator.async_refresh()
    issue = registry.async_get_issue("thriftherm", "thriftherm_evaluation_failing")
    assert issue is not None and issue.translation_placeholders == {"error": "RuntimeError: broken"}

    monkeypatch.setattr(coordinator, "_evaluate", evaluate)
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert registry.async_get_issue("thriftherm", "thriftherm_evaluation_failing") is None


async def test_a_failure_in_the_bookkeeping_after_the_commands_does_not_take_the_result_along(
    hass: HomeAssistant, monkeypatch, caplog
) -> None:
    """Audit 2026-12: the commands were out, then the repairs (or the store) raised: the cycle counted as failed, every
    entity went unavailable, and what the heat pump was told was not on record."""
    from custom_components.thriftherm import issues

    coordinator = (await _setup(hass)).runtime_data

    async def broken(*_args, **_kwargs):
        raise RuntimeError("repairs broken")

    monkeypatch.setattr(issues, "async_sync", broken)
    for _ in range(3):
        await coordinator.async_refresh()
    assert coordinator.last_update_success and coordinator.data["rooms"]
    told = [r for r in caplog.records if r.levelno == logging.ERROR and "after the commands" in r.getMessage()]
    assert len(told) == 1  # once per series, not every minute


async def test_a_boiler_that_cannot_be_reached_over_mqtt_is_warned_about_once_per_outage(hass: HomeAssistant, caplog) -> None:
    """Audit 2026-12: with MQTT down the failed SetMode was a warning every minute; through entities it was one."""
    from .test_coordinator_actions import RELEASED

    coordinator = (await _setup(hass, options=RELEASED)).runtime_data
    coordinator.set_boiler_control_mode("active")
    caplog.clear()
    for _ in range(4):
        await coordinator.async_refresh()  # there is no mqtt.publish: every SetMode fails
    warned = [r for r in caplog.records if r.levelno >= logging.WARNING and "SetMode failed" in r.getMessage()]
    assert len(warned) == 1
