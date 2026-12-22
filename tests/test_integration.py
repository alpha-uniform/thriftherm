"""Integration tests against a real Home Assistant test instance."""

from __future__ import annotations

import time
from dataclasses import replace
from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed, async_mock_service

from custom_components.thriftherm.config_schema import ROOM_ACTION_ADD
from custom_components.thriftherm.const import (
    CONF_BOILER_FLOW_TEMP,
    CONF_BOILER_PUMP_RUNNING,
    CONF_BOILER_PUMP_STATE,
    CONF_BOILER_RETURN_TEMP,
    CONF_BOILER_SIGNAL,
    CONF_BOILER_STATE_NUMBER,
    CONF_GAS_FLOW,
    CONF_HEAT_PUMP_CLIMATE,
    CONF_HEAT_PUMP_POWER,
    CONF_OUTDOOR_TEMP_SENSORS,
    CONF_ROOM_HEAT_PUMP,
    CONF_ROOM_HUMIDITY,
    CONF_ROOM_KEY,
    CONF_ROOM_NAME,
    CONF_ROOM_PRIORITY,
    CONF_ROOM_TEMP,
    CONF_ROOM_WINDOWS,
    CONF_ROOMS,
    DOMAIN,
)
from custom_components.thriftherm.coordinator import ThrifthermCoordinator

from .conftest import climate_loaded


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


def _entry_data() -> dict:
    return {
        CONF_BOILER_FLOW_TEMP: "sensor.flow",
        CONF_BOILER_RETURN_TEMP: "sensor.return",
        CONF_BOILER_PUMP_STATE: "sensor.pump",
        CONF_BOILER_SIGNAL: "binary_sensor.ebus",
        CONF_GAS_FLOW: "sensor.gas_flow",
        CONF_HEAT_PUMP_CLIMATE: "climate.midea",
        CONF_HEAT_PUMP_POWER: "sensor.midea_power",
        CONF_OUTDOOR_TEMP_SENSORS: ["sensor.outdoor"],
        CONF_ROOMS: [
            {
                CONF_ROOM_KEY: "badezimmer",
                CONF_ROOM_NAME: "Badezimmer",
                CONF_ROOM_PRIORITY: 1,
                CONF_ROOM_TEMP: "sensor.bath_temp",
                CONF_ROOM_HUMIDITY: "sensor.bath_rh",
                CONF_ROOM_WINDOWS: ["binary_sensor.bath_window"],
                CONF_ROOM_HEAT_PUMP: True,
                "comfort_temp": 21.0,
                "setback_temp": 17.0,
                "schedule_weekday": "00:00-23:59",
                "schedule_weekend": "00:00-23:59",
            },
            {
                CONF_ROOM_KEY: "wohnzimmer",
                CONF_ROOM_NAME: "Wohnzimmer",
                CONF_ROOM_PRIORITY: 3,
                CONF_ROOM_TEMP: "sensor.living_temp",
                CONF_ROOM_HEAT_PUMP: False,
                "comfort_temp": 18.5,
                "setback_temp": 17.0,
                "schedule_weekday": "00:00-23:59",
                "schedule_weekend": "00:00-23:59",
            },
        ],
    }


def _answer(result, flat: dict) -> dict:
    """A flat answer as the frontend sends it: the fields under a heading inside that heading."""
    from homeassistant.data_entry_flow import section

    answer = dict(flat)
    for marker, value in result["data_schema"].schema.items():
        if isinstance(value, section):
            inner = {str(m) for m in value.schema.schema}
            answer[str(marker)] = {k: answer.pop(k) for k in list(answer) if k in inner}
    return answer


def _set_states(hass: HomeAssistant) -> None:
    hass.states.async_set("sensor.flow", "45.0", {"unit_of_measurement": "°C"})
    hass.states.async_set("sensor.return", "38.0", {"unit_of_measurement": "°C"})
    hass.states.async_set("sensor.pump", "on")
    hass.states.async_set("binary_sensor.ebus", "on")
    hass.states.async_set("sensor.gas_flow", "1.2")
    hass.states.async_set("sensor.midea_power", "12.5")
    hass.states.async_set("sensor.outdoor", "4.0")
    hass.states.async_set("sensor.bath_temp", "18.5")
    hass.states.async_set("sensor.bath_rh", "60")
    hass.states.async_set("binary_sensor.bath_window", "off")
    hass.states.async_set("sensor.living_temp", "17.0")
    hass.states.async_set(
        "climate.midea",
        "fan_only",
        {
            "hvac_modes": ["off", "cool", "heat", "fan_only"],
            "temperature": 22,
            "indoor_temperature": 21,
            "outdoor_temperature": 21.5,
            "compressor_frequency": 0,
            "indoor_fan_speed": 496,
            "realtime_power": 13.3,
            "error_code": 0,
        },
    )


async def _setup(hass: HomeAssistant, options: dict | None = None) -> MockConfigEntry:
    _set_states(hass)
    entry = MockConfigEntry(domain=DOMAIN, data=_entry_data(), options=options or {}, unique_id=DOMAIN, title="Thriftherm")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


@pytest.mark.parametrize("switched_off", [True, False])
async def test_the_retired_option_for_a_curve_per_room_is_dropped_from_a_stored_entry(
    hass: HomeAssistant, hass_storage, switched_off: bool
) -> None:
    """Decided 2026-11-13: every room has its own line of the heating curve, always. Switched off, nothing lowered a
    cycling boiler's common correction any more. What an entry still holds of the option goes as it loads, at the
    same configuration version, so nobody is kept from going back a version.

    Whoever had it switched off heated on the common correction, and the lines learned before stayed in the store
    unused, often the very ones the option was switched off for: they are forgotten once, so the flow stays as it was
    (review 2026-11-13: a line of +8 K came back and the flow went from 43.5 to 49.5 °C)."""
    from custom_components.thriftherm.const import CONFIG_VERSION, STORAGE_KEY, STORAGE_VERSION
    from custom_components.thriftherm.engines.boiler_load import LoadLine
    from custom_components.thriftherm.engines.boiler_memory import BoilerMemory
    from custom_components.thriftherm.models import Parameters

    _set_states(hass)
    kept = {**_entry_data(), "boiler_allow_active_control": True, "heat_pump_cooling_allowed": True}  # a hidden option too
    stored = {**kept, "boiler_load_model": not switched_off}
    entry = MockConfigEntry(domain=DOMAIN, data={}, options=stored, version=CONFIG_VERSION, unique_id=DOMAIN, title="Thriftherm")
    entry.add_to_hass(hass)
    memory = BoilerMemory(offset_k=2.0, slope_k=0.5, lines={"single:badezimmer": LoadLine(level_k=8.0, last_step_ts=1.0)})
    key = f"{STORAGE_KEY}.{entry.entry_id}"
    data = {"boiler_memory": memory.to_storage()}
    hass_storage[key] = {"version": STORAGE_VERSION, "minor_version": 1, "key": key, "data": data}
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert dict(entry.options) == kept and entry.version == CONFIG_VERSION  # everything else stays
    assert not hasattr(Parameters(), "boiler_load_model")
    learned = entry.runtime_data.boiler_memory
    assert (learned.offset_k, learned.slope_k) == (2.0, 0.5)  # the common correction is where every room starts
    assert set(learned.lines) == (set() if switched_off else {"single:badezimmer"})
    lines = hass_storage[key]["data"]["boiler_memory"]["lines"]
    assert set(lines) == (set() if switched_off else {"single:badezimmer"})  # and it is stored so
    assert hass.states.get("sensor.thriftherm_learning_state").attributes["curve_by_load"] is not None  # a curve per room


async def test_setup_creates_entities_and_observes(hass: HomeAssistant) -> None:
    await _setup(hass)

    advice = hass.states.get("sensor.thriftherm_recommended_heat_source")
    assert advice is not None
    assert advice.state == "boiler"  # midea in fan_only (user mode) -> blocked
    assert advice.attributes["observation_only"] is True

    reason = hass.states.get("sensor.thriftherm_decision_reason")
    assert reason is not None
    assert "heat_pump_unavailable" in reason.attributes["reason_codes"]

    be = hass.states.get("sensor.thriftherm_break_even_cop")
    assert be is not None
    assert float(be.state) == pytest.approx(2.89, abs=0.01)

    cop = hass.states.get("sensor.thriftherm_heat_pump_cop")
    assert cop is not None
    assert cop.state == "unknown"  # no calibration, no sensors -> unavailable value
    assert "airflow_curve_not_calibrated" in cop.attributes["gate_reasons"]

    safety = hass.states.get("sensor.thriftherm_safety_state")
    assert safety is not None
    assert safety.state == "ok"

    bath_demand = hass.states.get("sensor.thriftherm_badezimmer_heat_demand")
    assert bath_demand is not None
    assert float(bath_demand.state) == 100.0

    # a detail sensor: computed, but disabled until enabled, so it writes nothing to the recorder
    from homeassistant.helpers import entity_registry as er

    dew = er.async_get(hass).async_get("sensor.thriftherm_badezimmer_dew_point")
    assert dew is not None and dew.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert hass.states.get("sensor.thriftherm_badezimmer_dew_point") is None
    rooms = hass.config_entries.async_entries(DOMAIN)[0].runtime_data.data["rooms"]
    assert 10.0 < rooms["badezimmer"].dew_point_c < 11.5

    heating = hass.states.get("binary_sensor.thriftherm_boiler_space_heating_active")
    assert heating is not None and heating.state == "on"

    gas_power = hass.states.get("sensor.thriftherm_gas_power")
    assert gas_power is not None
    assert float(gas_power.state) == pytest.approx(12889, rel=0.01)
    assert hass.states.get("sensor.thriftherm_gas_energy") is None  # only the flow is configured

    mode = hass.states.get("select.thriftherm_operating_mode")
    assert mode is not None and mode.state == "auto"


async def test_window_open_and_mode_change(hass: HomeAssistant, freezer) -> None:
    await _setup(hass)
    hass.states.async_set("binary_sensor.bath_window", "on")
    await hass.async_block_till_done()
    # grace period not yet elapsed -> still closed from the engine's point of view
    win = hass.states.get("binary_sensor.thriftherm_badezimmer_window_open")
    assert win is not None and win.state == "off"

    freezer.tick(timedelta(seconds=120))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    win = hass.states.get("binary_sensor.thriftherm_badezimmer_window_open")
    assert win is not None and win.state == "on"
    allowed = hass.states.get("binary_sensor.thriftherm_badezimmer_heating_allowed")
    assert allowed is not None and allowed.state == "off"

    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": "select.thriftherm_operating_mode", "option": "off"},
        blocking=True,
    )
    await hass.async_block_till_done()
    advice = hass.states.get("sensor.thriftherm_recommended_heat_source")
    assert advice is not None and advice.state == "none"


async def test_sensor_failure_degrades_but_keeps_running(hass: HomeAssistant, freezer) -> None:
    await _setup(hass)
    hass.states.async_set("sensor.bath_temp", "unavailable")
    freezer.tick(timedelta(seconds=70))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.thriftherm_safety_state").state == "ok"  # a blip so far (safety.SENSOR_BLIP_S)
    freezer.tick(timedelta(seconds=600))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    safety = hass.states.get("sensor.thriftherm_safety_state")
    assert safety is not None and safety.state == "degraded"
    assert "room_temperature_missing:badezimmer" in safety.attributes["issues"]
    advice = hass.states.get("sensor.thriftherm_recommended_heat_source")
    assert advice is not None and advice.state == "boiler"  # living room still requests heat


async def test_config_flow_full_path(hass: HomeAssistant) -> None:
    _set_states(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["type"] == "form" and result["step_id"] == "user"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"system_type": "gas"})
    assert result["step_id"] == "prices"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"electricity_price": 0.306, "gas_price": 0.0889, "boiler_efficiency": 0.84, "gas_calorific_value_kwh_m3": 11.45, "gas_z_factor": 0.9381},
    )
    assert result["step_id"] == "boiler"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"boiler_flow_temp": "sensor.flow", "boiler_circulation_l_h": 860})
    assert result["step_id"] == "midea"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"midea_climate": "climate.midea", "midea_airflow_curve": "bad"})
    assert result["errors"] == {"midea_airflow_curve": "invalid_airflow_curve"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"midea_climate": "climate.midea"})
    assert result["step_id"] == "outdoor"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"outdoor_temp_sensors": ["sensor.outdoor"]})
    assert result["step_id"] == "room"
    room = {
        "name": "Badezimmer",
        "priority": 1,
        "temperature_sensor": "sensor.bath_temp",
        "served_by_midea": True,
        "comfort_temp": 21.0,
        "setback_temp": 17.0,
        "schedule_weekday": "05:15-07:30,17:30-22:00",
        "schedule_weekend": "09:00-22:00",
        "add_another": True,
    }
    result = await hass.config_entries.flow.async_configure(result["flow_id"], _answer(result, room))
    assert result["step_id"] == "room"
    bad = {**room, "name": "Küche", "schedule_weekday": "nonsense", "add_another": False}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], _answer(result, bad))
    assert result["errors"] == {"base": "invalid_schedule"}  # its heading may be folded
    good = {**bad, "schedule_weekday": "06:00-22:00", "served_by_midea": False}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], _answer(result, good))
    assert result["type"] == "create_entry"
    assert result["data"] == {}  # everything in the options (config version 3)
    assert [r[CONF_ROOM_KEY] for r in result["options"][CONF_ROOMS]] == ["badezimmer", "kuche"]
    await hass.async_block_till_done()

    # second instance is refused
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["type"] == "abort"


async def test_options_flow_edit_prices_and_delete_room(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] == "menu"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "prices"})
    assert result["step_id"] == "prices"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {"electricity_price": 0.40, "gas_price": 0.10, "boiler_efficiency": 0.84, "gas_calorific_value_kwh_m3": 11.45, "gas_z_factor": 0.9381},
    )
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    be = hass.states.get("sensor.thriftherm_break_even_cop")
    assert float(be.state) == pytest.approx(0.40 * 0.84 / 0.10, abs=0.01)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "rooms"})
    assert result["step_id"] == "rooms"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"room": "wohnzimmer", "action": "delete"})
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert [r[CONF_ROOM_KEY] for r in entry.options[CONF_ROOMS]] == ["badezimmer"]


async def test_options_flow_adds_a_room(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "rooms"})
    assert result["step_id"] == "rooms"
    # the "add" choice is a translated select value: hassfest wants [a-z0-9-_], no leading "_"
    assert ROOM_ACTION_ADD == "add-room"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"room": ROOM_ACTION_ADD, "action": "edit"})
    assert result["step_id"] == "room"
    kitchen = {"name": "Küche", "priority": 4, "temperature_sensor": "sensor.kitchen_temp", "comfort_temp": 21.0, "setback_temp": 17.0}
    result = await hass.config_entries.options.async_configure(result["flow_id"], _answer(result, kitchen))
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert [r[CONF_ROOM_KEY] for r in entry.options[CONF_ROOMS]] == ["badezimmer", "wohnzimmer", "kuche"]


async def test_services_override_and_away(hass: HomeAssistant, freezer) -> None:
    await _setup(hass)
    # override: bathroom to 23 °C for 30 min
    await hass.services.async_call(
        "thriftherm", "set_override", {"room": "badezimmer", "temperature": 23, "duration_min": 30}, blocking=True
    )
    await hass.async_block_till_done()
    target = hass.states.get("sensor.thriftherm_badezimmer_target_temperature")
    assert target is not None and float(target.state) == 23.0
    assert target.attributes["reason"] == "override"
    ov = hass.states.get("binary_sensor.thriftherm_override_active")
    assert ov is not None and ov.state == "on"

    # expires after 30 min
    freezer.tick(timedelta(minutes=31))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    target = hass.states.get("sensor.thriftherm_badezimmer_target_temperature")
    assert float(target.state) == 21.0
    assert hass.states.get("binary_sensor.thriftherm_override_active").state == "off"

    # away without return time -> away target
    await hass.services.async_call("thriftherm", "set_away", {}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get("select.thriftherm_operating_mode").state == "away"
    target = hass.states.get("sensor.thriftherm_badezimmer_target_temperature")
    assert float(target.state) == 15.0

    await hass.services.async_call("thriftherm", "clear_away", {}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get("select.thriftherm_operating_mode").state == "auto"

    # unknown room is rejected
    with pytest.raises(Exception):
        await hass.services.async_call(
            "thriftherm", "set_override", {"room": "keller", "temperature": 20}, blocking=True
        )


async def test_heat_pump_control_plans_only_by_default(hass: HomeAssistant) -> None:
    await _setup(hass)
    select = hass.states.get("select.thriftherm_heat_pump_control")
    assert select is not None and select.state == "shadow"
    assert select.attributes["options"] == ["off", "shadow"]  # "active" needs the release in the options
    assert hass.states.get("sensor.thriftherm_automation_state").state == "planning"
    command = hass.states.get("sensor.thriftherm_heat_pump_command")
    assert command is not None and command.state == "hands_off"  # the Midea runs fan-only by hand
    assert command.attributes["commands_sent"] is False
    with pytest.raises(Exception):
        await hass.services.async_call(
            "select", "select_option", {"entity_id": "select.thriftherm_heat_pump_control", "option": "active"}, blocking=True
        )


async def test_quick_heat_up_button(hass: HomeAssistant) -> None:
    await _setup(hass)
    button = hass.states.get("button.thriftherm_badezimmer_quick_heat_up")
    assert button is not None
    assert hass.states.get("button.thriftherm_wohnzimmer_quick_heat_up") is None  # radiator-only room
    await hass.services.async_call("button", "press", {"entity_id": "button.thriftherm_badezimmer_quick_heat_up"}, blocking=True)
    await hass.async_block_till_done()
    target = hass.states.get("sensor.thriftherm_badezimmer_target_temperature")
    assert target.attributes["quick_heat_up"] is True
    await hass.services.async_call("thriftherm", "clear_override", {"room": "badezimmer"}, blocking=True)
    await hass.async_block_till_done()
    target = hass.states.get("sensor.thriftherm_badezimmer_target_temperature")
    assert target.attributes["quick_heat_up"] is False


async def test_active_control_sends_commands(hass: HomeAssistant) -> None:
    await climate_loaded(hass)
    hvac_calls = async_mock_service(hass, "climate", "set_hvac_mode")
    temp_calls = async_mock_service(hass, "climate", "set_temperature")
    fan_calls = async_mock_service(hass, "climate", "set_fan_mode")
    entry = await _setup(hass, options={"midea_allow_active_control": True})
    hass.states.async_set(
        "climate.midea",
        "off",
        {"temperature": 22, "indoor_temperature": 21, "outdoor_temperature": 4.0, "compressor_frequency": 0, "error_code": 0,
         "fan_modes": ["auto", "high", "full"], "fan_mode": "high"},  # a unit with fan stages shows them
    )
    await hass.async_block_till_done()
    select = hass.states.get("select.thriftherm_heat_pump_control")
    assert "active" in select.attributes["options"]
    # shadow first: a plan, nothing sent
    await entry.runtime_data.async_refresh()
    command = hass.states.get("sensor.thriftherm_heat_pump_command")
    assert command.state == "heat" and not hvac_calls
    # a plan once started is remembered: reset memory so that "active" starts again
    from custom_components.thriftherm.engines.heat_pump_control import ControlMemory

    entry.runtime_data.control_memory = ControlMemory()
    await hass.services.async_call(
        "select", "select_option", {"entity_id": "select.thriftherm_heat_pump_control", "option": "active"}, blocking=True
    )
    await hass.async_block_till_done()
    assert [c.data["hvac_mode"] for c in hvac_calls] == ["heat"]
    assert temp_calls and temp_calls[-1].data["temperature"] == 21.5  # its own reading 21 °C + half a degree
    assert fan_calls and fan_calls[-1].data["fan_mode"] == "auto"
    assert hass.states.get("sensor.thriftherm_automation_state").state == "active"


async def test_boiler_only_without_heat_pump(hass: HomeAssistant) -> None:
    """Smart boiler control is the core; the Midea is an optional add-on."""
    _set_states(hass)
    data = {k: v for k, v in _entry_data().items() if k not in (CONF_HEAT_PUMP_CLIMATE, CONF_HEAT_PUMP_POWER)}
    entry = MockConfigEntry(domain=DOMAIN, data=data, unique_id=DOMAIN, title="Thriftherm")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    for entity_id in (
        "sensor.thriftherm_heat_pump_cop",
        "sensor.thriftherm_heat_pump_command",
        "sensor.thriftherm_break_even_cop",
        "select.thriftherm_heat_pump_control",
        "binary_sensor.thriftherm_heat_pump_blocked_for_heating",
        "button.thriftherm_badezimmer_quick_heat_up",
        "binary_sensor.thriftherm_badezimmer_drying_mode",
    ):
        assert hass.states.get(entity_id) is None, entity_id

    assert hass.states.get("sensor.thriftherm_safety_state").state == "ok"
    advice = hass.states.get("sensor.thriftherm_recommended_heat_source")
    assert advice.state == "boiler"  # the bathroom is a radiator room now
    reasons = hass.states.get("sensor.thriftherm_decision_reason").attributes["reasons"]
    assert not any("midea" in r for r in reasons)
    assert hass.states.get("sensor.thriftherm_heat_cost_per_kwh_boiler") is not None
    assert hass.states.get("select.thriftherm_operating_mode") is not None


async def test_boiler_control_plans_by_default_and_sends_when_active(hass: HomeAssistant) -> None:
    publish = async_mock_service(hass, "mqtt", "publish")
    await _setup(hass, options={"boiler_allow_active_control": True})
    select = hass.states.get("select.thriftherm_boiler_control")
    assert select is not None and select.state == "shadow"
    command = hass.states.get("sensor.thriftherm_boiler_command")
    assert command is not None and command.state == "heat"  # living room is cold, boiler advised
    assert command.attributes["setmode_payload"].startswith("auto;")
    assert command.attributes["setmode_payload"].endswith(";-;-;0;0;0;0;0;0")
    assert command.attributes["commands_sent"] is False
    setmode = [c for c in publish if c.data["topic"].endswith("/SetMode/set")]
    assert not setmode  # observe only; read requests to ebusd are allowed
    flow = hass.states.get("sensor.thriftherm_boiler_flow_setpoint_planned")
    assert flow is not None and 30.0 <= float(flow.state) <= 60.0

    await hass.services.async_call(
        "select", "select_option", {"entity_id": "select.thriftherm_boiler_control", "option": "active"}, blocking=True
    )
    await hass.async_block_till_done()
    setmode = [c for c in publish if c.data["topic"].endswith("/SetMode/set")]
    assert setmode, "SetMode must be published in active mode"
    call = setmode[-1]
    assert call.data["topic"] == "ebusd/bai/SetMode/set"
    assert call.data["retain"] is False
    assert call.data["payload"] == command.attributes["setmode_payload"]


async def test_boiler_active_needs_release(hass: HomeAssistant) -> None:
    await _setup(hass)
    select = hass.states.get("select.thriftherm_boiler_control")
    assert select.attributes["options"] == ["off", "shadow"]


async def test_room_control_plans_and_writes_thermostat(hass: HomeAssistant, freezer) -> None:
    await climate_loaded(hass)
    set_temp = async_mock_service(hass, "climate", "set_temperature")
    _set_states(hass)
    hass.states.async_set("climate.bath_bt", "heat", {"temperature": 17.0, "current_temperature": 18.5})
    data = _entry_data()
    data[CONF_ROOMS][0]["climate_entity"] = "climate.bath_bt"
    entry = MockConfigEntry(
        domain=DOMAIN, data=data, options={"room_allow_active_control": True}, unique_id=DOMAIN, title="Thriftherm"
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    select = hass.states.get("select.thriftherm_room_control")
    assert select is not None and select.state == "shadow" and "active" in select.attributes["options"]
    plan = hass.states.get("sensor.thriftherm_badezimmer_thermostat_plan")
    assert plan is not None and plan.state == "set" and plan.attributes["setpoint"] == 21.0
    assert not set_temp  # observe only
    assert hass.states.get("sensor.thriftherm_wohnzimmer_thermostat_plan") is None  # no thermostat configured

    await hass.services.async_call(
        "select", "select_option", {"entity_id": "select.thriftherm_room_control", "option": "active"}, blocking=True
    )
    await hass.async_block_till_done()
    assert set_temp and set_temp[-1].data == {"entity_id": "climate.bath_bt", "temperature": 21.0}

    # thermostat confirms, then someone turns it to 23 °C -> override instead of a fight
    hass.states.async_set("climate.bath_bt", "heat", {"temperature": 21.0, "current_temperature": 18.5})
    freezer.tick(timedelta(seconds=70))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    hass.states.async_set("climate.bath_bt", "heat", {"temperature": 23.0, "current_temperature": 18.5})
    freezer.tick(timedelta(seconds=70))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    target = hass.states.get("sensor.thriftherm_badezimmer_target_temperature")
    assert float(target.state) == 23.0 and target.attributes["reason"] == "override"

    # a thermostat switched off (summer) is left alone
    calls = len(set_temp)
    hass.states.async_set("climate.bath_bt", "off", {"temperature": 5.0})
    freezer.tick(timedelta(seconds=70))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert len(set_temp) == calls
    assert hass.states.get("sensor.thriftherm_badezimmer_thermostat_plan").state == "hands_off"


async def test_room_temperature_numbers_and_schedule_helper(hass: HomeAssistant, freezer) -> None:
    """Comfort/setback are adjustable at runtime, and a schedule helper drives the target."""
    _set_states(hass)
    far_ahead = (dt_util.now() + timedelta(days=2)).isoformat()
    hass.states.async_set("schedule.bath", "off", {"next_event": far_ahead})
    data = _entry_data()
    data[CONF_ROOMS][0]["schedule_entity"] = "schedule.bath"
    entry = MockConfigEntry(domain=DOMAIN, data=data, unique_id=DOMAIN, title="Thriftherm")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    comfort = hass.states.get("number.thriftherm_badezimmer_comfort_temperature")
    setback = hass.states.get("number.thriftherm_badezimmer_setback_temperature")
    assert comfort is not None and float(comfort.state) == 21.0
    assert setback is not None and float(setback.state) == 17.0

    # schedule is off -> setback, not the configured comfort window
    target = hass.states.get("sensor.thriftherm_badezimmer_target_temperature")
    assert float(target.state) == 17.0 and target.attributes["reason"] in ("schedule_setback", "schedule_preheat")

    # the slider changes the target without touching the configuration
    await hass.services.async_call(
        "number", "set_value", {"entity_id": "number.thriftherm_badezimmer_setback_temperature", "value": 18.5}, blocking=True
    )
    await hass.async_block_till_done()
    target = hass.states.get("sensor.thriftherm_badezimmer_target_temperature")
    assert float(target.state) == 18.5

    # an active block wins
    hass.states.async_set("schedule.bath", "on", {"temperature": 22.0})
    freezer.tick(timedelta(seconds=70))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    target = hass.states.get("sensor.thriftherm_badezimmer_target_temperature")
    assert float(target.state) == 22.0 and target.attributes["reason"] == "schedule_comfort"


async def test_on_second_at_home_follows_the_second_schedule_and_stays_chosen_over_a_restart(
    hass: HomeAssistant, freezer
) -> None:
    """Second schedule: rooms with one follow it, the others their usual one (simon42 #29)."""
    _set_states(hass)
    far_ahead = (dt_util.now() + timedelta(days=2)).isoformat()
    hass.states.async_set("schedule.bath", "off", {"next_event": far_ahead})
    hass.states.async_set("schedule.bath_on_second", "on", {"temperature": 22.0, "next_event": far_ahead})
    data = _entry_data()
    data[CONF_ROOMS][0]["schedule_entity"] = "schedule.bath"
    data[CONF_ROOMS][0]["second_schedule_entity"] = "schedule.bath_on_second"
    entry = MockConfigEntry(domain=DOMAIN, data=data, unique_id=DOMAIN, title="Thriftherm")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    choice = hass.states.get("select.thriftherm_schedule")
    assert choice is not None and choice.state == "normal"
    assert choice.attributes["options"] == ["normal", "second"]
    target = hass.states.get("sensor.thriftherm_badezimmer_target_temperature")
    assert float(target.state) == 17.0

    await hass.services.async_call(
        "select", "select_option", {"entity_id": "select.thriftherm_schedule", "option": "second"}, blocking=True
    )
    await hass.async_block_till_done()
    target = hass.states.get("sensor.thriftherm_badezimmer_target_temperature")
    assert float(target.state) == 22.0 and target.attributes["reason"] == "schedule_comfort"
    assert target.attributes["schedule_entity"] == "schedule.bath_on_second"
    assert "schedule.bath_on_second" in entry.runtime_data.builder.watched_entities()

    await entry.runtime_data.async_save_store(force=True)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("select.thriftherm_schedule").state == "second"

    await hass.services.async_call(
        "select", "select_option", {"entity_id": "select.thriftherm_schedule", "option": "normal"}, blocking=True
    )
    await hass.async_block_till_done()
    assert float(hass.states.get("sensor.thriftherm_badezimmer_target_temperature").state) == 17.0


async def test_without_a_second_schedule_in_any_room_there_is_no_schedule_choice(hass: HomeAssistant) -> None:
    _set_states(hass)
    entry = MockConfigEntry(domain=DOMAIN, data=_entry_data(), unique_id=DOMAIN, title="Thriftherm")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("select.thriftherm_schedule") is None


async def test_district_heating_creates_no_boiler_control(hass: HomeAssistant) -> None:
    """District heating has no boiler of ours to address, so none of it may appear."""
    _set_states(hass)
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={**_entry_data(), "system_type": "district", "heat_price": 0.12,
              "heat_consumption_share_pct": 70.0, "heat_ownership_share_pct": 5.0},
        options={},
        unique_id=DOMAIN,
        title="Thriftherm",
        version=2,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    coordinator = entry.runtime_data
    assert coordinator.has_boiler is False
    assert coordinator.has_heat_source is True
    # the select exists in a gas setup; here it must not
    assert hass.states.get("select.thriftherm_boiler_control") is None
    assert coordinator.boiler_control_modes == ["off"]
    assert coordinator.boiler_control_mode == "off"
    for gone in ("sensor.thriftherm_boiler_command", "sensor.thriftherm_gas_power",
                 "sensor.thriftherm_gas_energy", "binary_sensor.thriftherm_boiler_space_heating_active"):
        assert hass.states.get(gone) is None, gone
    # the cost comparison still works and uses the allocation key
    cost = hass.states.get("sensor.thriftherm_heat_cost_per_kwh_boiler")
    assert cost is not None and float(cost.state) == pytest.approx(0.12 * 0.715)


async def test_heat_pump_only_setup_drops_the_comparison(hass: HomeAssistant) -> None:
    _set_states(hass)
    entry = MockConfigEntry(
        domain=DOMAIN, data={**_entry_data(), "system_type": "none"}, options={},
        unique_id=DOMAIN, title="Thriftherm", version=2,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    coordinator = entry.runtime_data
    assert coordinator.has_boiler is False and coordinator.has_heat_source is False
    assert hass.states.get("sensor.thriftherm_heat_cost_per_kwh_boiler") is None
    assert hass.states.get("sensor.thriftherm_break_even_cop") is None


async def test_entry_from_version_1_is_migrated_to_an_own_boiler(hass: HomeAssistant) -> None:
    """A v1 entry only ever described an ebusd gas boiler; migration must say so."""
    _set_states(hass)
    entry = MockConfigEntry(domain=DOMAIN, data=_entry_data(), options={}, unique_id=DOMAIN,
                            title="Thriftherm", version=1)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.version == 4
    assert entry.data == {} and entry.options == {**_entry_data(), "system_type": "gas"}
    assert entry.runtime_data.has_boiler is True
    assert hass.states.get("sensor.thriftherm_boiler_command") is not None


# keys of fields removed before 0.4.0, still in the live entry on 2026-09-28
LEFTOVERS = {
    "boiler_dhw_setpoint": "sensor.dhw_setpoint", "boiler_flow_temp_desired": "sensor.flow_desired",
    "boiler_storage_temp": "sensor.storage", "fallback_room_temp": 19.0, "midea_energy": "sensor.midea_energy",
    "midea_outlet_rh": "sensor.midea_outlet_rh",
}


async def test_entry_from_version_2_keeps_one_copy_of_the_configuration(hass: HomeAssistant, hass_storage) -> None:
    """Like the live entry: the data froze at setup, every options save wrote a full copy into the options."""
    import json

    from custom_components.thriftherm import learning_reset
    from custom_components.thriftherm.config_schema import CONFIG_KEYS
    from custom_components.thriftherm.const import STORAGE_KEY, STORAGE_VERSION

    data = {**_entry_data(), "system_type": "gas", "boiler_flow_min": 30.0, "boiler_signal": "binary_sensor.adapter", **LEFTOVERS}
    rooms = [{**room, "schedule_entity": f"schedule.{room[CONF_ROOM_KEY]}"} for room in data[CONF_ROOMS]]
    options = {
        **data, "boiler_flow_min": 45.0, "boiler_signal": "binary_sensor.ebus", "boiler_allow_active_control": True,
        "midea_room": "wohnzimmer", "room_echo_filter": True, "sensor_max_age_min": 180.0, CONF_ROOMS: rooms,
    }
    read_before = {**data, **options}
    # learned on exactly this configuration; 0.4.0 still fingerprinted the flow limits
    basis = learning_reset.basis(read_before)
    basis["boiler"] = json.dumps({"curve_cold": 55.0, "curve_warm": 30.0, "flow_min": 45.0, "flow_max": 60.0}, sort_keys=True)
    hass_storage[f"{STORAGE_KEY}.live"] = {
        "version": STORAGE_VERSION, "minor_version": 1, "key": f"{STORAGE_KEY}.live",
        "data": {"learning_basis": basis, "boiler_memory": {"offset_k": 2.0},
                 "heat_rates": {"rates": {"badezimmer": {"heat_pump": [1.5]}}},
                 "control_memory": {"aim_k": -0.5, "learning_bins": [[0, 1.0]]}},  # an aim of an earlier build
    }
    _set_states(hass)
    entry = MockConfigEntry(
        domain=DOMAIN, data=data, options=options, entry_id="live", unique_id=DOMAIN, title="Thriftherm", version=2
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.version == 4 and entry.data == {}
    assert set(entry.options) == set(read_before) - set(LEFTOVERS)  # presence matters: a key holding None is no default
    assert {k: entry.options.get(k) for k in CONFIG_KEYS} == {k: read_before.get(k) for k in CONFIG_KEYS}
    assert entry.options["boiler_flow_min"] == 45.0 and entry.options[CONF_ROOMS] == rooms  # the options won
    coordinator = entry.runtime_data
    assert coordinator.last_learning_reset is None  # the migration forgets nothing learned
    assert coordinator.boiler_memory.offset_k == 2.0 and coordinator.control_memory.learning_bins == ((0, 1.0),)
    assert coordinator.heat_rates.rates == {"badezimmer": {"heat_pump": [1.5]}}


@pytest.mark.parametrize(("stored_rate", "migrated_rate"), [(1.2, 0.5), (0.8, 0.8), (None, None)])
async def test_config_v3_migration_drops_follow_and_offset_and_moves_the_old_heat_pump_rate_default(
    hass: HomeAssistant, stored_rate: float | None, migrated_rate: float | None
) -> None:
    """Version 4 holds the heat pump at its minimum: "follows the rooms" and the setpoint offset are gone.

    1.2 °C/h was the old default heat-up rate of heat pump rooms; at its minimum the PortaSplit heats the
    bath at 0.46-0.66 °C/h (measured 2026-10-29/30), so the old default becomes the new one. Any other
    value was set on purpose and stays.
    """
    rate = {} if stored_rate is None else {"default_heat_rate_midea_k_h": stored_rate}
    options = {**_entry_data(), "system_type": "gas", "midea_follow_rooms": True, "midea_setpoint_offset_k": 1.5, **rate}
    _set_states(hass)
    entry = MockConfigEntry(domain=DOMAIN, data={}, options=options, unique_id=DOMAIN, title="Thriftherm", version=3)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.version == 4 and entry.data == {}
    assert "midea_follow_rooms" not in entry.options and "midea_setpoint_offset_k" not in entry.options
    assert entry.options.get("default_heat_rate_midea_k_h") == migrated_rate
    assert entry.options[CONF_ROOMS] == options[CONF_ROOMS]  # the rest stays as it was


async def test_quick_heat_up_exists_for_every_controllable_room(hass: HomeAssistant) -> None:
    """The boost works through Better Thermostat too, so it is not a heat-pump privilege."""
    data = _entry_data()
    # give the living room a thermostat but no heat pump
    data[CONF_ROOMS][1]["climate_entity"] = "climate.living"
    hass.states.async_set("climate.living", "heat", {"temperature": 18.0, "current_temperature": 17.0})
    entry = MockConfigEntry(domain=DOMAIN, data=data, options={}, unique_id=DOMAIN, title="Thriftherm", version=2)
    _set_states(hass)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert hass.states.get("button.thriftherm_badezimmer_quick_heat_up") is not None
    assert hass.states.get("button.thriftherm_wohnzimmer_quick_heat_up") is not None


async def test_diagnostics_describe_the_installation_and_the_plans(hass: HomeAssistant) -> None:
    from custom_components.thriftherm.diagnostics import async_get_config_entry_diagnostics

    entry = await _setup(hass)
    diag = await async_get_config_entry_diagnostics(hass, entry)

    assert diag["installation"]["system_type"] == "gas"
    assert diag["installation"]["has_boiler"] is True
    assert diag["installation"]["rooms"] == ["badezimmer", "wohnzimmer"]
    assert diag["control"]["setmode_topic"].endswith("/SetMode/set")
    assert diag["plans"]["boiler"] is not None
    assert set(diag["rooms"]) == {"badezimmer", "wohnzimmer"}
    assert "target_reason" in diag["rooms"]["badezimmer"]
    assert "cop_map" in diag["learning"]


async def test_the_decision_reason_does_not_change_with_every_reading(hass: HomeAssistant) -> None:
    """I3 (2026-11-08): a tenth of a degree in a room, or the COP's third decimal, made a new state and a recorder row."""
    entry = await _setup(hass)
    before = hass.states.get("sensor.thriftherm_decision_reason")
    assert "Wohnzimmer 17.0 °C" in before.state
    hass.states.async_set("sensor.living_temp", "17.1")
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    after = hass.states.get("sensor.thriftherm_decision_reason")
    assert after.state == before.state and after.last_updated == before.last_updated
    assert after.attributes["reasons"] == before.attributes["reasons"]


async def test_diagnostics_name_no_person(hass: HomeAssistant) -> None:
    """Review 2026-11-08 (#13): posted to a public issue as the docs ask, the file carried person.<first name>."""
    import json

    from custom_components.thriftherm.diagnostics import async_get_config_entry_diagnostics

    entry = await _setup(hass, options={"away_return_persons": ["person.anna", "person.ben"]})
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert "person." not in json.dumps(diag, default=str)
    assert diag["entry"]["options"]["away_return_persons"] == "**REDACTED**"
    assert diag["entry"]["options"][CONF_BOILER_FLOW_TEMP] == "sensor.flow"  # the report needs the entity ids


async def test_repair_issues_appear_and_clear(hass: HomeAssistant) -> None:
    """A room without any heating window is a silent failure, so it gets a repair entry."""
    from homeassistant.helpers import issue_registry as ir

    data = _entry_data()
    # the living room points at a schedule helper that no longer exists
    data[CONF_ROOMS][1]["schedule_entity"] = "schedule.deleted_by_accident"
    _set_states(hass)
    entry = MockConfigEntry(domain=DOMAIN, data=data, options={}, unique_id=DOMAIN, title="Thriftherm", version=2)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    registry = ir.async_get(hass)
    # right after start the schedule integration may simply not be loaded yet: no repair
    assert registry.async_get_issue(DOMAIN, "thriftherm_schedule_missing_wohnzimmer") is None
    import time as _time

    entry.runtime_data.issue_since["schedule_missing_wohnzimmer"] = _time.time() - 600
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    issue = registry.async_get_issue(DOMAIN, "thriftherm_schedule_missing_wohnzimmer")
    assert issue is not None
    assert issue.translation_placeholders == {"room": "Wohnzimmer", "entity_id": "schedule.deleted_by_accident"}
    # the bathroom has working time windows, so it must not be flagged
    assert registry.async_get_issue(DOMAIN, "thriftherm_schedule_missing_badezimmer") is None
    assert registry.async_get_issue(DOMAIN, "thriftherm_no_schedule_badezimmer") is None

    # once the helper is back the issue has to disappear again
    hass.states.async_set("schedule.deleted_by_accident", "off", {"next_event": None})
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert registry.async_get_issue(DOMAIN, "thriftherm_schedule_missing_wohnzimmer") is None


async def test_repairs_and_the_store_go_with_the_entry(hass: HomeAssistant, hass_storage) -> None:
    """Code audit 2026-09-28 (H6): repairs stayed after disabling or deleting the entry, and its store stayed behind."""
    from homeassistant.config_entries import ConfigEntryDisabler
    from homeassistant.helpers import issue_registry as ir

    entry = await _setup(hass)
    registry = ir.async_get(hass)
    issue = "thriftherm_airflow_not_calibrated"  # the heat pump has no airflow curve
    assert registry.async_get_issue(DOMAIN, issue) is not None

    # a reload keeps it, and an ignored repair stays ignored
    ir.async_ignore_issue(hass, DOMAIN, issue, True)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert registry.async_get_issue(DOMAIN, issue).dismissed_version is not None

    assert await hass.config_entries.async_set_disabled_by(entry.entry_id, ConfigEntryDisabler.USER)
    await hass.async_block_till_done()
    assert registry.async_get_issue(DOMAIN, issue) is None
    assert await hass.config_entries.async_set_disabled_by(entry.entry_id, None)
    await hass.async_block_till_done()
    assert registry.async_get_issue(DOMAIN, issue) is not None  # enabled again, the first cycle finds it

    store = f"thriftherm.learning.{entry.entry_id}"
    assert store in hass_storage
    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert registry.async_get_issue(DOMAIN, issue) is None
    assert store not in hass_storage


async def test_warns_when_the_heat_pump_cannot_reach_the_rooms_it_serves(hass: HomeAssistant) -> None:
    """Ducts missing: the warm air stays where the unit stands, not in the bathroom."""
    from homeassistant.helpers import issue_registry as ir

    # the bathroom is served by the heat pump; the unit stands in the study, no ducts
    data = {**_entry_data(), "midea_room": "wohnzimmer", "midea_duct_factor": 1.0}
    _set_states(hass)
    entry = MockConfigEntry(domain=DOMAIN, data=data, options={}, unique_id=DOMAIN, title="Thriftherm", version=2)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    registry = ir.async_get(hass)
    issue = registry.async_get_issue(DOMAIN, "thriftherm_heat_stays_in_the_room")
    assert issue is not None
    assert issue.translation_placeholders == {"rooms": "Badezimmer"}

    command = hass.states.get("sensor.thriftherm_heat_pump_command")
    assert command is not None
    assert command.attributes["served_rooms"] == ["badezimmer"]
    assert command.attributes["installed_in_room"] == "wohnzimmer"


async def test_no_duct_warning_once_ducts_are_configured(hass: HomeAssistant) -> None:
    data = {**_entry_data(), "midea_room": "wohnzimmer", "midea_duct_factor": 0.75}
    _set_states(hass)
    entry = MockConfigEntry(domain=DOMAIN, data=data, options={}, unique_id=DOMAIN, title="Thriftherm", version=2)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    from homeassistant.helpers import issue_registry as ir

    assert ir.async_get(hass).async_get_issue(DOMAIN, "thriftherm_heat_stays_in_the_room") is None


async def test_entity_ids_are_english_on_a_german_installation(hass: HomeAssistant) -> None:
    """Display names follow the system language; entity ids must not."""
    await hass.config.async_update(language="de")
    await _setup(hass)

    boost = hass.states.get("button.thriftherm_badezimmer_quick_heat_up")
    assert boost is not None
    from homeassistant.helpers import entity_registry as er

    # the entity's own name, not the friendly_name attribute Home Assistant phases out since 2026.11
    assert er.async_get(hass).async_get(boost.entity_id).original_name == "Schnell aufheizen"  # still German to read
    assert hass.states.get("select.thriftherm_heat_pump_control") is not None
    assert hass.states.get("binary_sensor.thriftherm_badezimmer_window_open") is not None
    assert hass.states.get("number.thriftherm_wohnzimmer_comfort_temperature") is not None
    ours = [s.entity_id for s in hass.states.async_all() if s.entity_id.split(".", 1)[1].startswith("thriftherm_")]
    german = ("steuerung", "trocknungsmodus", "aufheizen", "solltemperatur", "komfort", "absenk", "fenster", "heizen")
    assert ours and not [e for e in ours if any(word in e for word in german)]



async def test_boiler_learning_waits_for_active_boiler_control(hass: HomeAssistant) -> None:
    """While only planning, the front knob sets the flow: learning an offset would be fiction."""
    await _setup(hass)
    state = hass.states.get("sensor.thriftherm_learning_state")
    assert state is not None
    assert "boiler_control_not_active" in state.attributes["paused_because"]


async def test_without_an_outdoor_temperature_the_heating_curve_learns_nothing(hass: HomeAssistant) -> None:
    """Review of the curve learning, finding 6: with no outdoor temperature a step would be split between level and
    slope as if it were mild, at a temperature there never was. A missing sensor pauses the learning already, as
    "safety restricted"; once the last known value has run out too (six hours), the pause names its cause, and it
    holds whatever the safety makes of the missing sensor."""
    entry = await _setup(hass, options={"boiler_allow_active_control": True})
    coordinator = entry.runtime_data
    coordinator.set_boiler_control_mode("active")
    coordinator._last_target_change_ts = 0.0
    hass.states.async_set("sensor.outdoor", "unavailable")
    await coordinator.async_refresh()
    # the last known value stands in; a sensor that is away degrades the safety, which pauses the learning by itself
    assert coordinator.data["outdoor_c"] == 4.0 and coordinator.data["learning_blocked_by"] == ["safety_degraded"]
    assert "outdoor_temperature_unknown" not in coordinator.data["learning_blocked_by"]
    coordinator._last_outdoor = None  # six hours later, or never known
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert coordinator.data["outdoor_c"] is None
    assert "outdoor_temperature_unknown" in coordinator.data["learning_blocked_by"]
    state = hass.states.get("sensor.thriftherm_learning_state")
    assert state.state == "paused" and "outdoor_temperature_unknown" in state.attributes["paused_because"]


async def test_learning_without_a_burner_run_says_why_it_waits(hass: HomeAssistant) -> None:
    """Nothing blocks the learning, but it only learns from a running burner (shown since 2026-10-03)."""
    entry = await _setup(hass, options={"boiler_allow_active_control": True})
    coordinator = entry.runtime_data
    await hass.services.async_call(
        "select", "select_option", {"entity_id": "select.thriftherm_boiler_control", "option": "active"}, blocking=True
    )
    coordinator._last_target_change_ts = 0.0
    hass.states.async_set("sensor.pump", "off")
    hass.states.async_set("sensor.gas_flow", "0")
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    state = hass.states.get("sensor.thriftherm_learning_state")
    assert state.state == "paused"
    assert coordinator.data["learning_blocked_by"] == []
    assert state.attributes["paused_because"] == ["no_heating_run"]


async def test_switching_heat_pump_control_starts_from_a_clean_run_state(hass: HomeAssistant) -> None:
    from custom_components.thriftherm.const import CONF_HEAT_PUMP_ALLOW_ACTIVE
    from custom_components.thriftherm.engines.heat_pump_control import ControlMemory

    entry = await _setup(hass, options={CONF_HEAT_PUMP_ALLOW_ACTIVE: True})
    coordinator = entry.runtime_data
    coordinator.control_memory = ControlMemory(
        running_since_ts=1.0, last_command_ts=1.0, last_hvac_mode="heat", learning_bins=((0, 1.0),)
    )
    coordinator.set_control_mode("active")
    assert coordinator.control_memory.running_since_ts is None
    assert coordinator.control_memory.last_hvac_mode is None
    assert coordinator.control_memory.learning_bins == ((0, 1.0),)



async def test_devices_and_entities_of_removed_rooms_are_cleaned_up(hass: HomeAssistant) -> None:
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er

    entry = await _setup(hass)
    dev_reg, ent_reg = dr.async_get(hass), er.async_get(hass)
    gone = dev_reg.async_get_or_create(config_entry_id=entry.entry_id, identifiers={(DOMAIN, f"{entry.entry_id}_room_gone")}, name="Thriftherm Gone")
    stale = ent_reg.async_get_or_create("sensor", DOMAIN, f"{entry.entry_id}_gone_target", config_entry=entry, device_id=gone.id)

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert ent_reg.async_get(stale.entity_id) is None
    device = dev_reg.async_get(gone.id)
    assert device is None or entry.entry_id not in device.config_entries
    assert hass.states.get("sensor.thriftherm_badezimmer_target_temperature") is not None  # live rooms untouched


async def test_a_room_gets_no_entity_for_what_it_does_not_have(hass: HomeAssistant) -> None:
    """They stayed unknown for good: a window sensor without contacts, a dew point without humidity, a drying nobody chose."""
    from homeassistant.helpers import entity_registry as er

    entry = await _setup(hass)  # the bathroom has a window contact and a humidity sensor, the living room neither
    ent_reg = er.async_get(hass)
    assert hass.states.get("binary_sensor.thriftherm_badezimmer_window_open") is not None
    assert ent_reg.async_get("sensor.thriftherm_badezimmer_dew_point") is not None  # off by default, but there
    assert hass.states.get("binary_sensor.thriftherm_wohnzimmer_window_open") is None
    assert ent_reg.async_get("sensor.thriftherm_wohnzimmer_dew_point") is None
    assert ent_reg.async_get("sensor.thriftherm_wohnzimmer_absolute_humidity") is None
    assert hass.states.get("binary_sensor.thriftherm_badezimmer_drying_mode") is None  # the drying mode is not switched on
    assert hass.states.get("binary_sensor.thriftherm_wohnzimmer_heating_allowed") is not None  # what every room has stays

    # entities an older version had created for such rooms go with the next start
    old = ent_reg.async_get_or_create("binary_sensor", DOMAIN, f"{entry.entry_id}_wohnzimmer_window_open", config_entry=entry)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert ent_reg.async_get(old.entity_id) is None


async def test_options_heat_pump_step_keeps_the_room_after_a_validation_error(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "air_conditioners"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"choice": "unit:1", "action": "edit"})
    assert "midea_room" in [str(k) for k in result["data_schema"].schema]
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"climate": "climate.midea", "midea_airflow_curve": "bad", "midea_duct_factor": 1.0}
    )
    assert result["errors"] == {"midea_airflow_curve": "invalid_airflow_curve"}
    assert "midea_room" in [str(k) for k in result["data_schema"].schema]


async def test_services_without_a_loaded_entry_raise(hass: HomeAssistant) -> None:
    from homeassistant.exceptions import ServiceValidationError

    from custom_components.thriftherm.const import SERVICE_CLEAR_AWAY

    entry = await _setup(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, SERVICE_CLEAR_AWAY, {}, blocking=True)


async def test_back_to_automatic_for_a_room_that_does_not_exist_is_refused(hass: HomeAssistant) -> None:
    """A wrong room must not pass as done: the override meant to end would stay in force unnoticed."""
    from homeassistant.exceptions import ServiceValidationError

    await _setup(hass)
    await hass.services.async_call(DOMAIN, "set_override", {"room": "badezimmer", "temperature": 23}, blocking=True)
    await hass.async_block_till_done()

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "clear_override", {"room": "Badezimmer"}, blocking=True)  # the name, not the key
    await hass.async_block_till_done()
    assert "badezimmer" in hass.states.get("binary_sensor.thriftherm_override_active").attributes["overrides"]


async def test_entry_from_a_newer_version_is_not_set_up(hass: HomeAssistant) -> None:
    _set_states(hass)
    entry = MockConfigEntry(domain=DOMAIN, data=_entry_data(), options={}, unique_id=DOMAIN, title="Thriftherm", version=5)
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)


async def test_setback_above_comfort_is_rejected(hass: HomeAssistant) -> None:
    from homeassistant.exceptions import ServiceValidationError

    entry = await _setup(hass)
    with pytest.raises(ServiceValidationError):
        await entry.runtime_data.async_set_room_temperature("badezimmer", "setback", 25.0)  # comfort is 21


async def test_comfort_below_setback_takes_the_setback_along(hass: HomeAssistant) -> None:
    """Turning comfort down like a room thermostat must work; the setback follows."""
    await _setup(hass)
    await hass.services.async_call(
        "number", "set_value", {"entity_id": "number.thriftherm_badezimmer_comfort_temperature", "value": 16.0}, blocking=True
    )
    await hass.async_block_till_done()
    assert float(hass.states.get("number.thriftherm_badezimmer_comfort_temperature").state) == 16.0
    assert float(hass.states.get("number.thriftherm_badezimmer_setback_temperature").state) == 16.0  # was 17
    assert float(hass.states.get("number.thriftherm_wohnzimmer_setback_temperature").state) == 17.0


async def test_the_learning_state_says_which_change_paused_it(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    entry.runtime_data._last_target_change_ts = 0.0  # the start itself is long past
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    attrs = hass.states.get("sensor.thriftherm_learning_state").attributes
    assert "setpoint_recently_changed" not in attrs["paused_because"]
    assert attrs["paused_until"] is None and attrs["setpoint_changed_in"] == []

    await hass.services.async_call(
        "number", "set_value", {"entity_id": "number.thriftherm_wohnzimmer_comfort_temperature", "value": 20.0}, blocking=True
    )
    await hass.async_block_till_done()
    attrs = hass.states.get("sensor.thriftherm_learning_state").attributes
    assert "setpoint_recently_changed" in attrs["paused_because"]
    assert attrs["setpoint_changed_in"] == ["Wohnzimmer"]
    until = dt_util.parse_datetime(attrs["paused_until"])
    assert 19 * 60 < (until - dt_util.utcnow()).total_seconds() <= 20 * 60


async def test_the_boiler_control_is_told_how_long_each_rooms_target_has_stood(hass: HomeAssistant, monkeypatch) -> None:
    """The curve learns from a room only once its target has stood for the trend's 90 minutes (boiler_load.counts)."""
    from custom_components.thriftherm import coordinator as coordinator_module

    entry = await _setup(hass)
    coordinator = entry.runtime_data
    seen: list[dict[str, float | None]] = []
    decide = coordinator_module.boiler_control.decide

    calls: list[dict] = []

    def watched(inp, mem):
        seen.append({r.key: r.target_steady_s for r in inp.rooms})
        calls.append({r.key: (r.calling_s, r.last_call) for r in inp.rooms})
        return decide(inp, mem)

    monkeypatch.setattr(coordinator_module.boiler_control, "decide", watched)
    await coordinator.async_refresh()
    # what a room's call says reaches the boiler control too: how long it has run, and the last one that ended
    from custom_components.thriftherm.models import EndedCall

    assert all((calls[-1][key][0] is not None) == mem.calling for key, mem in coordinator.call_memory.items())
    ended = EndedCall(1.0, 2.0, 20.7, 20.9)
    coordinator.call_memory = {key: replace(mem, last=ended) for key, mem in coordinator.call_memory.items()}
    await coordinator.async_refresh()
    assert all(last == ended for _, last in calls[-1].values())
    # seen for the first time nobody knows since when: counted from then
    assert all(steady is not None and 0.0 <= steady < 60.0 for steady in seen[-1].values())
    long_ago = {key: replace(mem, target_since_ts=mem.target_since_ts - 7200.0) for key, mem in coordinator.call_memory.items()}
    coordinator.call_memory = long_ago  # the targets have stood for two hours
    await hass.services.async_call(
        "number", "set_value", {"entity_id": "number.thriftherm_wohnzimmer_comfort_temperature", "value": 20.0}, blocking=True
    )
    await hass.async_block_till_done()
    assert seen[-1]["wohnzimmer"] < 60.0 and seen[-1]["badezimmer"] > 5400.0

    # a restart, or saving the options, does not start the 90 minutes over
    await coordinator.async_save_store(force=True)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    monkeypatch.setattr(coordinator_module.boiler_control, "decide", watched)
    await entry.runtime_data.async_refresh()
    assert seen[-1]["badezimmer"] > 5400.0 and seen[-1]["wohnzimmer"] < 60.0


_HA_ATTRIBUTES = {"friendly_name", "icon", "device_class", "unit_of_measurement", "state_class", "options", "supported_features", "restored", "min", "max", "step", "mode"}
# a climate's own, named by Home Assistant (every room has a room climate since 2026-11-17)
_HA_ATTRIBUTES |= {"hvac_modes", "min_temp", "max_temp", "target_temp_step", "current_temperature", "temperature", "hvac_action"}
_HA_ATTRIBUTES |= {"temperature_unit"}  # since Home Assistant 2026.12


async def test_every_attribute_has_a_translated_name(hass: HomeAssistant) -> None:
    import json
    from pathlib import Path

    from homeassistant.helpers import entity_registry as er

    await _setup(hass)
    en = json.loads((Path(__file__).resolve().parent.parent / "custom_components" / "thriftherm" / "translations" / "en.json").read_text())
    registry = er.async_get(hass)
    missing = []
    for entry in er.async_entries_for_config_entry(registry, hass.config_entries.async_entries(DOMAIN)[0].entry_id):
        state = hass.states.get(entry.entity_id)
        if state is None:
            continue
        known = en["entity"].get(entry.domain, {}).get(entry.translation_key, {}).get("state_attributes", {})
        missing += [f"{entry.entity_id}.{attr}" for attr in state.attributes if attr not in _HA_ATTRIBUTES and attr not in known]
    assert missing == []


async def test_decision_reason_follows_the_home_assistant_language(hass: HomeAssistant) -> None:
    hass.config.language = "de"
    await _setup(hass)
    state = hass.states.get("sensor.thriftherm_decision_reason")
    assert state is not None
    assert "Badezimmer" in state.state or "Wohnzimmer" in state.state
    assert "target" not in state.state and "Soll" in state.state
    assert state.attributes["reason_codes"]


async def test_flow_and_return_are_kept_fresh_on_the_bus(hass: HomeAssistant) -> None:
    publish = async_mock_service(hass, "mqtt", "publish")
    entry = await _setup(hass)  # gas flow 1.2 m³/h: the burner is on
    calls = [(c.data["topic"], c.data["payload"]) for c in publish]
    assert ("ebusd/bai/FlowTemp/get", "?1") in calls and ("ebusd/bai/ReturnTemp/get", "?1") in calls
    assert ("ebusd/bai/FlowTemp/get", "") in calls  # direct read while burning
    assert not [c for c in publish if "SetMode" in c.data["topic"]]  # reading only, nothing written

    coordinator = entry.runtime_data
    now = coordinator._ebus_read_ts
    publish.clear()
    await coordinator._async_keep_boiler_readings_fresh(20000.0, now + 30)
    assert not publish  # at most once a minute, priority already set
    await coordinator._async_keep_boiler_readings_fresh(20000.0, now + 61)
    assert [c.data["payload"] for c in publish] == ["", "", "", "", ""]  # flow, return, status, pump, S.xx
    publish.clear()
    await coordinator._async_keep_boiler_readings_fresh(0.0, now + 200)
    assert not publish  # burner off: ebusd's own polling is enough
    await coordinator._async_keep_boiler_readings_fresh(0.0, now + 700)
    assert [c.data["payload"] for c in publish] == ["?1"] * 5  # priority renewed: survives an ebusd restart


async def test_without_a_gas_meter_the_boiler_values_are_read_all_the_time(hass: HomeAssistant) -> None:
    """Nothing else tells that the burner started, and ebusd's polling pauses for minutes."""
    publish = async_mock_service(hass, "mqtt", "publish")
    coordinator = (await _setup(hass)).runtime_data
    now = coordinator._ebus_read_ts
    publish.clear()
    await coordinator._async_keep_boiler_readings_fresh(None, now + 61)
    assert [(c.data["topic"], c.data["payload"]) for c in publish] == [
        ("ebusd/bai/FlowTemp/get", ""),
        ("ebusd/bai/ReturnTemp/get", ""),
        ("ebusd/bai/Status01/get", ""),
        ("ebusd/bai/WP/get", ""),
        ("ebusd/bai/Statenumber/get", ""),
    ]
    publish.clear()
    await coordinator._async_keep_boiler_readings_fresh(None, now + 90)
    assert not publish  # at most once a minute here too


async def test_flow_and_return_are_read_in_the_next_cycle_also_when_it_comes_a_millisecond_early(hass: HomeAssistant) -> None:
    """Home Assistant starts each cycle 60 s after the last, give or take a millisecond: once a minute must hold."""
    publish = async_mock_service(hass, "mqtt", "publish")
    coordinator = (await _setup(hass)).runtime_data  # gas flow 1.2 m³/h: the burner is on
    now = coordinator._ebus_read_ts
    publish.clear()
    await coordinator._async_keep_boiler_readings_fresh(20000.0, now + 59.999)
    assert [c.data["payload"] for c in publish] == [""] * 5  # flow, return, status, pump, S.xx


async def test_a_flapping_ebus_signal_does_not_stop_the_boiler_control(hass: HomeAssistant, freezer) -> None:
    entry = await _setup(hass, options={"boiler_allow_active_control": True})
    coordinator = entry.runtime_data
    assert hass.states.get("sensor.thriftherm_boiler_command").state != "hands_off"

    hass.states.async_set("binary_sensor.ebus", "off")  # one-second dropout of the adapter
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get("sensor.thriftherm_boiler_command").state != "hands_off"

    freezer.tick(timedelta(seconds=180))  # really gone: now the boiler is left to its knob
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    command = hass.states.get("sensor.thriftherm_boiler_command")
    assert command.state == "hands_off"
    assert "boiler_data_unavailable" in command.attributes["blockers"]

    hass.states.async_set("binary_sensor.ebus", "on")
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get("sensor.thriftherm_boiler_command").state != "hands_off"


async def test_a_short_burn_is_not_lost_between_cycles(hass: HomeAssistant) -> None:
    """The gas meter must wake the coordinator: a burn shorter than one cycle still counts."""
    entry = await _setup(hass)
    coordinator = entry.runtime_data

    watched = coordinator.builder.watched_entities()
    assert "sensor.gas_flow" in watched
    assert "sensor.pump" in watched

    hass.states.async_set("sensor.gas_flow", "0.0")
    await hass.async_block_till_done()
    assert coordinator.data["boiler"].gas_power_w == 0

    # the gas meter changing must start a cycle on its own, well inside one update interval
    hass.states.async_set("sensor.gas_flow", "1.4")
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=11))
    await hass.async_block_till_done()
    assert coordinator.data["boiler"].gas_power_w > 1000


async def test_the_boiler_control_works_without_a_gas_meter(hass: HomeAssistant) -> None:
    """The gas meter is optional: pump state, status code and temperatures carry the control."""
    publish = async_mock_service(hass, "mqtt", "publish")
    _set_states(hass)
    hass.states.async_set("sensor.statenumber", "31")
    data = {k: v for k, v in _entry_data().items() if k != CONF_GAS_FLOW}
    options = {"boiler_allow_active_control": True, CONF_BOILER_STATE_NUMBER: "sensor.statenumber"}
    entry = MockConfigEntry(domain=DOMAIN, data=data, options=options, unique_id=DOMAIN, title="Thriftherm")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data
    assert "sensor.gas_flow" not in coordinator.builder.watched_entities()

    assert hass.states.get("sensor.thriftherm_safety_state").state == "ok"
    await hass.services.async_call(
        "select", "select_option", {"entity_id": "select.thriftherm_boiler_control", "option": "active"}, blocking=True
    )
    await hass.async_block_till_done()
    command = hass.states.get("sensor.thriftherm_boiler_command")
    assert command.state == "heat"  # living room 17.0 °C, comfort 18.5 °C
    assert command.attributes["blockers"] == []
    setmode = [c for c in publish if c.data["topic"] == "ebusd/bai/SetMode/set"]
    assert setmode and setmode[-1].data["payload"] == command.attributes["setmode_payload"]
    assert ("ebusd/bai/FlowTemp/get", "?1") in [(c.data["topic"], c.data["payload"]) for c in publish]

    # without a meter the boiler's status code tells the learning that the burner heats (S.4)
    hass.states.async_set("sensor.statenumber", "4")
    coordinator._last_target_change_ts = 0.0
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get("sensor.thriftherm_learning_state").state != "paused"
    # sensors that could only ever say "unknown" are left out
    assert hass.states.get("sensor.thriftherm_gas_power") is None
    assert hass.states.get("sensor.thriftherm_gas_energy") is None

    # hot water comes from the boiler's own status code
    hass.states.async_set("sensor.statenumber", "14")
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.thriftherm_boiler_hot_water_active").state == "on"
    await coordinator.async_refresh()  # the pause reasons are gathered before this cycle's hot water check
    await hass.async_block_till_done()
    assert "hot_water_recent" in hass.states.get("sensor.thriftherm_learning_state").attributes["paused_because"]


async def test_the_real_pump_and_the_display_status_reach_the_boiler_sensor(hass: HomeAssistant) -> None:
    hass.states.async_set("sensor.wp", "on")
    hass.states.async_set("sensor.statenumber", "8")
    await _setup(hass, options={CONF_BOILER_PUMP_RUNNING: "sensor.wp", CONF_BOILER_STATE_NUMBER: "sensor.statenumber"})

    attrs = hass.states.get("sensor.thriftherm_boiler_command").attributes
    assert attrs["pump_running"] is True
    assert attrs["boiler_status"] == "S.8"


async def test_the_display_shows_what_the_control_uses(hass: HomeAssistant) -> None:
    """Code audit 2026-09-28 (K8): heating and hot water showed at once, "observation only" looked
    at the heat pump alone, and the outdoor sensor left out the last known value the curve uses."""
    hass.states.async_set("sensor.statenumber", "14")  # the boiler itself says: hot water
    entry = await _setup(hass, options={CONF_BOILER_STATE_NUMBER: "sensor.statenumber", "room_allow_active_control": True})
    assert hass.states.get("binary_sensor.thriftherm_boiler_hot_water_active").state == "on"
    assert hass.states.get("binary_sensor.thriftherm_boiler_space_heating_active").state == "off"

    advice = "sensor.thriftherm_recommended_heat_source"
    assert hass.states.get(advice).attributes["observation_only"] is True
    await hass.services.async_call(
        "select", "select_option", {"entity_id": "select.thriftherm_room_control", "option": "active"}, blocking=True
    )
    await hass.async_block_till_done()
    assert hass.states.get(advice).attributes["observation_only"] is False  # the room control acts

    outdoor = "sensor.thriftherm_outdoor_temperature_selected_source"
    assert float(hass.states.get(outdoor).state) == 4.0 and hass.states.get(outdoor).attributes["source"] == "sensor.outdoor"
    hass.states.async_set("sensor.outdoor", "unavailable")
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert float(hass.states.get(outdoor).state) == 4.0 and hass.states.get(outdoor).attributes["source"] == "last_known"


async def test_after_a_restart_the_boiler_waits_for_the_room_sensors(hass: HomeAssistant) -> None:
    _set_states(hass)
    hass.states.async_set("sensor.bath_temp", "unknown")
    hass.states.async_set("sensor.living_temp", "unknown")
    entry = MockConfigEntry(domain=DOMAIN, data=_entry_data(), unique_id=DOMAIN, title="Thriftherm")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    attrs = hass.states.get("sensor.thriftherm_boiler_command").attributes
    assert hass.states.get("sensor.thriftherm_boiler_command").state == "hands_off"
    assert "waiting_for_room_data" in attrs["blockers"]


async def test_rooms_heat_along_while_another_room_calls_the_boiler(hass: HomeAssistant) -> None:
    """The living room calls; the bathroom, 0.1 K below comfort, opens its radiator too."""
    entry = await _setup(hass)
    hass.states.async_set("sensor.bath_temp", "20.9")
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    assert hass.states.get("sensor.thriftherm_boiler_command").state == "heat"
    living = hass.states.get("sensor.thriftherm_wohnzimmer_heat_demand")
    assert living.attributes["boiler_call"] == "calling"
    bath_demand = hass.states.get("sensor.thriftherm_badezimmer_heat_demand")
    assert bath_demand.attributes["boiler_call"] == "idle"  # too close to comfort to call by itself
    bath = hass.states.get("sensor.thriftherm_badezimmer_target_temperature")
    assert float(bath.state) == 21.5 and bath.attributes["reason"] == "joined_boiler_run"
    assert hass.states.get("sensor.thriftherm_wohnzimmer_target_temperature").attributes["reason"] == "schedule_comfort"


async def test_a_stalled_room_heating_along_names_the_temperature_its_own_target_calls_again_at(hass: HomeAssistant) -> None:
    """The bathroom, stalled 0.2 K below its 21.0 °C, heats along to 21.5 °C while the living room calls:
    it calls the boiler again below 20.5 °C, not below 21.0 °C."""
    from custom_components.thriftherm.engines.heat_call import CallMemory

    entry = await _setup(hass)
    coordinator = entry.runtime_data
    coordinator.call_memory["badezimmer"] = CallMemory(stalled_target=21.0)
    hass.states.async_set("sensor.bath_temp", "20.8")
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    bath = hass.states.get("sensor.thriftherm_badezimmer_target_temperature")
    assert float(bath.state) == 21.5 and bath.attributes["reason"] == "joined_boiler_run"
    demand = hass.states.get("sensor.thriftherm_badezimmer_heat_demand").attributes
    assert demand["boiler_call"] == "stalled"
    assert demand["calls_again_below"] == 20.5


async def test_rooms_of_a_cooling_heat_pump_never_call_the_boiler(hass: HomeAssistant) -> None:
    """Cooling never collides with heating (code audit 2026-09-28, F8): the bathroom, served by the
    heat pump and 2.5 K below comfort, called the boiler while the heat pump cooled it."""
    _set_states(hass)
    midea = hass.states.get("climate.midea")
    hass.states.async_set("climate.midea", "cool", midea.attributes)
    hass.states.async_set("climate.bath_bt", "heat", {"temperature": 21.0, "current_temperature": 18.5})
    hass.states.async_set("sensor.living_temp", "19.0")  # warm enough: only the bathroom could call
    data = _entry_data()
    data[CONF_ROOMS][0]["climate_entity"] = "climate.bath_bt"
    entry = MockConfigEntry(domain=DOMAIN, data=data, options={}, unique_id=DOMAIN, title="Thriftherm")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data

    bath = coordinator.data["rooms"]["badezimmer"]
    assert bath.target == 17.0 and bath.target_reason == "heat_pump_cooling" and bath.boiler_call == "not_allowed"
    assert coordinator.data["advice"].source == "none"
    assert coordinator.data["boiler_command"].plan == "block"
    # blocked, the planned flow is the one the next run begins with, marked as not sent (mail 30.11.2026)
    planned = hass.states.get("sensor.thriftherm_boiler_flow_setpoint_planned")
    assert float(planned.state) == coordinator.data["boiler_command"].next_flow
    assert planned.attributes["sent"] is False
    assert hass.states.get("sensor.thriftherm_badezimmer_thermostat_plan").attributes["setpoint"] == 17.0

    # frost protection always applies
    hass.states.async_set("sensor.bath_temp", "5.0")
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert coordinator.data["advice"].source == "boiler"
    assert coordinator.data["boiler_command"].plan == "heat"


async def test_a_sent_setpoint_is_stored_at_once(hass: HomeAssistant, hass_storage) -> None:
    """2026-09-26: the store still held 21.0 while the thermostat had 21.5 from us; a restart
    took that for a change by hand. A sent setpoint is now written without waiting."""
    await climate_loaded(hass)
    async_mock_service(hass, "climate", "set_temperature")
    _set_states(hass)
    hass.states.async_set("climate.bath_bt", "heat", {"temperature": 17.0, "current_temperature": 18.5})
    data = _entry_data()
    data[CONF_ROOMS][0]["climate_entity"] = "climate.bath_bt"
    entry = MockConfigEntry(
        domain=DOMAIN, data=data, options={"room_allow_active_control": True}, unique_id=DOMAIN, title="Thriftherm"
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data
    await hass.services.async_call(
        "select", "select_option", {"entity_id": "select.thriftherm_room_control", "option": "active"}, blocking=True
    )
    await hass.async_block_till_done()

    # the thermostat forgot our value; the periodic save has just run, nothing else is pending
    from custom_components.thriftherm.engines.room_control import RoomCtrlMemory

    coordinator.room_ctrl_memory["badezimmer"] = RoomCtrlMemory()
    coordinator._store_dirty = False
    coordinator._last_store_save = time.time()
    stored = next(v for k, v in hass_storage.items() if k.startswith("thriftherm"))["data"]
    stored["room_ctrl_memory"] = {}

    await coordinator.async_refresh()
    await hass.async_block_till_done()
    stored = next(v for k, v in hass_storage.items() if k.startswith("thriftherm"))["data"]
    assert stored["room_ctrl_memory"]["badezimmer"]["last_sent_target"] == 21.0


async def test_state_is_saved_when_home_assistant_stops(hass: HomeAssistant) -> None:
    """Home Assistant does not unload entries on stop (code review 2026-09-28)."""
    from unittest.mock import AsyncMock

    from homeassistant.const import EVENT_HOMEASSISTANT_STOP

    entry = await _setup(hass)
    coordinator = entry.runtime_data
    coordinator.async_save_store = AsyncMock()
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    await hass.async_block_till_done()
    coordinator.async_save_store.assert_awaited_with(force=True)


async def test_the_control_keeps_running_with_every_entity_disabled(hass: HomeAssistant) -> None:
    from custom_components.thriftherm.const import PLATFORMS

    entry = await _setup(hass)
    assert await hass.config_entries.async_unload_platforms(entry, PLATFORMS)  # no entity listens any more
    assert entry.runtime_data._listeners  # our own listener still schedules the next cycle
    await entry.runtime_data.async_shutdown()  # the cycle timer would outlive the test


async def test_a_deleted_room_takes_its_device_along(hass: HomeAssistant) -> None:
    from homeassistant.helpers import device_registry as dr

    from custom_components.thriftherm import _remove_stale_registry_entries

    entry = await _setup(hass)
    coordinator = entry.runtime_data
    dev_reg = dr.async_get(hass)
    room_device = dev_reg.async_get_child_device_by_identifier((DOMAIN, f"{entry.entry_id}_room_wohnzimmer"), entry.entry_id)
    assert room_device is not None
    coordinator.builder.rooms = tuple(r for r in coordinator.builder.rooms if r.key != "wohnzimmer")
    _remove_stale_registry_entries(hass, entry, coordinator)
    assert dev_reg.async_get(room_device.id) is None
    assert dev_reg.async_get_device_by_identifier((DOMAIN, entry.entry_id), entry.entry_id) is not None  # the hub stays


async def test_the_curve_per_load_class_is_shown_recorded_and_kept(hass: HomeAssistant, hass_storage) -> None:
    """Which flow suits how many rooms: visible in the learning state, one row per cycle, and it survives a restart."""
    from dataclasses import replace

    from custom_components.thriftherm.engines.boiler_load import LoadLine

    entry = await _setup(hass, options={"boiler_allow_active_control": True})
    coordinator = entry.runtime_data
    await hass.services.async_call(
        "select", "select_option", {"entity_id": "select.thriftherm_boiler_control", "option": "active"}, blocking=True
    )
    attrs = hass.states.get("sensor.thriftherm_learning_state").attributes
    assert attrs["calling_rooms"] == 2 and attrs["rooms_total"] == 2 and attrs["spread_rule"] == "active"
    assert attrs["load_class"] == "majority" and attrs["curve_by_load"] == {}  # nothing learned yet
    assert coordinator.load_log and len(coordinator.load_log[-1]) == 10  # one compact row per cycle
    assert coordinator.load_log[-1][5:7] == [2, 2] and coordinator.load_log[-1][9] == [2.5, 1.5]  # target minus actual

    found = LoadLine(level_k=2.0, hours=30.0)
    lines = {
        "majority:badezimmer": found,
        "majority:wohnzimmer": found,
        "single:badezimmer": LoadLine(level_k=5.0, hours=12.0),
    }
    coordinator.boiler_memory = replace(coordinator.boiler_memory, offset_k=9.0, lines=lines)
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    attrs = hass.states.get("sensor.thriftherm_learning_state").attributes
    # the rooms' lines for the majority, not the common 9 K nor the bathroom's 5 K alone
    assert attrs["heating_curve_offset_k"] == 2.0
    by_load = attrs["curve_by_load"]
    assert by_load["majority:badezimmer"]["hours"] == 30.0 and by_load["single:badezimmer"]["level_k"] == 5.0

    await coordinator.async_save_store(force=True)
    stored = hass_storage[f"thriftherm.learning.{entry.entry_id}"]["data"]
    assert stored["boiler_memory"]["lines"]["single:badezimmer"]["level_k"] == 5.0 and stored["boiler_load_log"]
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.boiler_memory.lines["majority:badezimmer"].hours >= 30.0
    assert len(entry.runtime_data.load_log) >= len(stored["boiler_load_log"])


async def test_hot_water_within_the_hour_does_not_switch_the_whole_learning_off(hass: HomeAssistant, monkeypatch) -> None:
    """The hour is for the spread to settle; the boiler control holds the spread back itself.

    With the learning switched off for it, a combi boiler with its hourly keep-warm never learned.
    """
    import time

    from custom_components.thriftherm import coordinator as coordinator_module

    async_mock_service(hass, "mqtt", "publish")
    entry = await _setup(hass, options={"boiler_allow_active_control": True})
    coordinator = entry.runtime_data
    coordinator.set_boiler_control_mode("active")
    allowed: list[bool] = []
    decide = coordinator_module.boiler_control.decide

    def watched(inp, mem):
        allowed.append(inp.learning_allowed)
        return decide(inp, mem)

    monkeypatch.setattr(coordinator_module.boiler_control, "decide", watched)
    coordinator._last_target_change_ts = 0.0  # no setpoint moved lately
    coordinator.boiler_memory = replace(coordinator.boiler_memory, hot_water_seen_ts=time.time() - 600)
    await coordinator.async_refresh()
    assert allowed[-1] is True, coordinator.data["learning_blocked_by"]


# ---- a boiler addressed through entities instead of ebusd (e.g. OpenTherm on an ESP) -----

ENTITY_BOILER = {
    "boiler_allow_active_control": True,
    "boiler_flow_setpoint_entity": "input_number.boiler_flow",
    "boiler_heating_enable_entity": "switch.boiler_heating",
}


def _entity_boiler(hass: HomeAssistant, value: str = "35", heating: str = "on", step: float = 0.5) -> list[tuple[str, dict]]:
    """A number and a switch that take what they are sent; returns the calls made."""
    calls: list[tuple[str, dict]] = []
    limits = {"min": 20.0, "max": 80.0, "step": step}

    async def set_value(call) -> None:
        calls.append(("set_value", dict(call.data)))
        hass.states.async_set(call.data["entity_id"], str(call.data["value"]), hass.states.get(call.data["entity_id"]).attributes)

    async def turn(call) -> None:
        calls.append((call.service, dict(call.data)))
        hass.states.async_set(call.data["entity_id"], "on" if call.service == "turn_on" else "off")

    hass.services.async_register("input_number", "set_value", set_value)  # "number" is taken by the integration itself
    hass.services.async_register("homeassistant", "turn_on", turn)
    hass.services.async_register("homeassistant", "turn_off", turn)
    hass.states.async_set("input_number.boiler_flow", value, limits)
    hass.states.async_set("switch.boiler_heating", heating)
    return calls


async def test_a_boiler_through_entities_gets_number_and_switch_and_nothing_goes_to_ebusd(hass: HomeAssistant) -> None:
    published = async_mock_service(hass, "mqtt", "publish")
    calls = _entity_boiler(hass)
    await _setup(hass, options=ENTITY_BOILER)
    assert calls == []  # planning only: nothing is written
    command = hass.states.get("sensor.thriftherm_boiler_command")
    assert command.state == "heat"
    assert command.attributes["setmode_topic"] is None and command.attributes["setmode_payload"] is None

    active = {"entity_id": "select.thriftherm_boiler_control", "option": "active"}
    await hass.services.async_call("select", "select_option", active, blocking=True)
    await hass.async_block_till_done()
    planned = float(hass.states.get("sensor.thriftherm_boiler_flow_setpoint_planned").state)
    assert calls == [("set_value", {"entity_id": "input_number.boiler_flow", "value": planned})]  # the heating was on already
    assert published == []  # no SetMode, no read requests


async def test_a_block_only_switches_the_heating_off_and_a_release_sets_the_flow_first(hass: HomeAssistant) -> None:
    calls = _entity_boiler(hass)
    entry = await _setup(hass, options=ENTITY_BOILER)
    coordinator = entry.runtime_data
    coordinator.set_boiler_control_mode("active")
    hass.states.async_set("sensor.bath_temp", "22.0")
    hass.states.async_set("sensor.living_temp", "20.0")
    coordinator.boiler_memory = replace(coordinator.boiler_memory, state="block", state_since_ts=0.0)
    await coordinator.async_refresh()
    assert coordinator.data["boiler_command"].plan == "block"
    assert [c[0] for c in calls] == ["turn_off"]  # no flow while the heating is blocked (issue #16)
    assert hass.states.get("switch.boiler_heating").state == "off"

    calls.clear()
    coordinator.set_boiler_control_mode("shadow")  # the control lets go: the boiler must not stay blocked
    await coordinator.async_refresh()
    assert [c[0] for c in calls] == ["set_value", "turn_on"]
    assert hass.states.get("switch.boiler_heating").state == "on"
    calls.clear()
    await coordinator.async_refresh()
    assert calls == []  # handed back once


async def test_a_blocked_boiler_that_sets_its_flow_to_zero_is_left_alone_until_it_heats_again(hass: HomeAssistant) -> None:
    """Issue #16: EMS-ESP sets the flow to 0 while the heating is blocked, and the lowest flow went out every time."""
    calls = _entity_boiler(hass)
    coordinator = (await _blocked_entity_boiler(hass, calls)).runtime_data
    hass.states.async_set("input_number.boiler_flow", "0", {"min": 0.0, "max": 80.0, "step": 0.5})
    for _ in range(3):
        coordinator.boiler_memory = replace(coordinator.boiler_memory, last_send_ts=1.0)  # due again
        await coordinator.async_refresh()
        assert coordinator.data["boiler_command"].plan == "block" and coordinator.data["boiler_command"].send
    assert calls == []

    hass.states.async_set("sensor.living_temp", "15.0")
    hass.states.async_set("sensor.bath_temp", "15.0")
    coordinator.boiler_memory = replace(coordinator.boiler_memory, state_since_ts=0.0)
    await coordinator.async_refresh()
    assert coordinator.data["boiler_command"].plan == "heat"
    assert [c[0] for c in calls] == ["set_value", "turn_on"]
    assert calls[0][1]["value"] == coordinator.data["boiler_command"].flow_setpoint


REPEATING_BOILER = {**ENTITY_BOILER, "boiler_repeat_flow": True}


async def _minutes(hass: HomeAssistant, freezer, coordinator, n: int, temp: str) -> None:
    for _ in range(n):
        freezer.tick(60)
        for sensor in ("sensor.living_temp", "sensor.bath_temp"):
            hass.states.async_set(sensor, temp, force_update=True)
        await coordinator.async_refresh()


async def test_the_flow_is_repeated_every_minute_while_heating_where_the_boiler_forgets_it(hass: HomeAssistant, freezer) -> None:
    """Issue #16: behind EMS-ESP a boiler drops a flow that is not sent again, as a thermostat does every minute."""
    calls = _entity_boiler(hass)
    coordinator = (await _setup(hass, options=REPEATING_BOILER)).runtime_data
    coordinator.set_boiler_control_mode("active")
    await _minutes(hass, freezer, coordinator, 15, "15.0")
    calls.clear()
    await _minutes(hass, freezer, coordinator, 5, "15.0")
    assert [c[0] for c in calls] == ["set_value"] * 5  # although the number shows it already, and the switch is left alone
    assert calls[-1][1]["value"] == coordinator.data["boiler_command"].flow_setpoint
    calls.clear()
    for _ in range(4):
        freezer.tick(5)
        await coordinator.async_refresh()
    assert calls == []  # cycles in between do not flood the bus


async def test_without_the_option_a_flow_the_number_shows_is_not_written_again(hass: HomeAssistant, freezer) -> None:
    calls = _entity_boiler(hass)
    coordinator = (await _setup(hass, options=ENTITY_BOILER)).runtime_data
    coordinator.set_boiler_control_mode("active")
    await _minutes(hass, freezer, coordinator, 15, "15.0")
    calls.clear()
    await _minutes(hass, freezer, coordinator, 5, "15.0")
    assert calls == []


async def test_a_repeated_flow_stops_with_a_block_and_goes_out_again_after_the_switch(hass: HomeAssistant, freezer) -> None:
    """EMS-ESP sets the boiler's own maximum when the heating is released: our flow has to come after it."""
    calls = _entity_boiler(hass)
    coordinator = (await _setup(hass, options=REPEATING_BOILER)).runtime_data
    coordinator.set_boiler_control_mode("active")
    await _minutes(hass, freezer, coordinator, 30, "23.5")
    assert coordinator.data["boiler_command"].plan == "block"
    calls.clear()
    await _minutes(hass, freezer, coordinator, 5, "23.5")
    assert calls == []
    while coordinator.data["boiler_command"].plan == "block":
        await _minutes(hass, freezer, coordinator, 1, "15.0")
    assert [c[0] for c in calls] == ["set_value", "turn_on", "set_value"]
    assert calls[0][1] == calls[2][1]


async def test_a_repeated_flow_is_not_sent_while_only_observing(hass: HomeAssistant, freezer) -> None:
    calls = _entity_boiler(hass)
    coordinator = (await _setup(hass, options=REPEATING_BOILER)).runtime_data
    await _minutes(hass, freezer, coordinator, 5, "15.0")
    assert calls == []


async def test_a_block_goes_out_although_the_flow_number_is_away(hass: HomeAssistant) -> None:
    from custom_components.thriftherm import executors

    calls = _entity_boiler(hass, value="unavailable")
    assert await executors.async_send_boiler_entities(hass, "input_number.boiler_flow", "switch.boiler_heating", None, False)
    assert [c[0] for c in calls] == ["turn_off"]


async def test_the_hot_water_sensor_reaches_the_boiler_control(hass: HomeAssistant) -> None:
    """Issue #15: off is off; only a sensor that is away leaves it to the temperatures."""
    _entity_boiler(hass)
    hass.states.async_set("binary_sensor.boiler_tap", "off")
    hass.states.async_set("sensor.boiler_flow_now", "36", {"unit_of_measurement": "°C"})
    hass.states.async_set("sensor.boiler_return_now", "39", {"unit_of_measurement": "°C"})
    options = {**ENTITY_BOILER, "boiler_hwc_mode": "binary_sensor.boiler_tap",
               "boiler_flow_temp": "sensor.boiler_flow_now", "boiler_return_temp": "sensor.boiler_return_now"}
    coordinator = (await _setup(hass, options=options)).runtime_data
    assert coordinator.data["boiler_command"].hot_water is False
    hass.states.async_set("binary_sensor.boiler_tap", "unavailable")
    await coordinator.async_refresh()
    assert coordinator.data["boiler_command"].hot_water is True


async def test_a_failed_entity_command_is_tried_again_next_cycle(hass: HomeAssistant) -> None:
    calls = _entity_boiler(hass)
    entry = await _setup(hass, options=ENTITY_BOILER)
    coordinator = entry.runtime_data
    hass.states.async_set("input_number.boiler_flow", "unavailable")
    coordinator.set_boiler_control_mode("active")
    await coordinator.async_refresh()
    assert calls == [] and coordinator.boiler_memory.last_send_ts is None
    hass.states.async_set("input_number.boiler_flow", "35", {"min": 20.0, "max": 80.0, "step": 0.5})
    await coordinator.async_refresh()
    assert [c[0] for c in calls] == ["set_value"]


async def test_the_flow_is_fitted_to_the_number_entity(hass: HomeAssistant) -> None:
    from custom_components.thriftherm import executors

    calls = _entity_boiler(hass, step=1.0)
    hass.states.async_set("input_number.boiler_flow", "35", {"min": 30.0, "max": 45.0, "step": 1.0})
    assert await executors.async_send_boiler_entities(hass, "input_number.boiler_flow", "switch.boiler_heating", 41.5, True)
    assert await executors.async_send_boiler_entities(hass, "input_number.boiler_flow", "switch.boiler_heating", 60.0, True)
    assert [c[1]["value"] for c in calls] == [42.0, 45.0]  # on the step, within the limits


async def test_a_flow_number_shown_in_fahrenheit_gets_the_flow_in_fahrenheit(hass: HomeAssistant) -> None:
    """Review 2026-11-08 (#18): with the unit system switched, the hand-back's 60 °C would have gone out as 60 °F."""
    from custom_components.thriftherm import executors

    calls = _entity_boiler(hass)
    hass.states.async_set("input_number.boiler_flow", "95", {"min": 68.0, "max": 176.0, "step": 1.0, "unit_of_measurement": "°F"})
    assert await executors.async_send_boiler_entities(hass, "input_number.boiler_flow", "switch.boiler_heating", 60.0, True)
    assert [c[1]["value"] for c in calls] == [140.0]


async def _blocked_entity_boiler(hass: HomeAssistant, calls: list) -> MockConfigEntry:
    """An active control that has blocked the heating through the entities."""
    entry = await _setup(hass, options=ENTITY_BOILER)
    coordinator = entry.runtime_data
    coordinator.set_boiler_control_mode("active")
    hass.states.async_set("sensor.bath_temp", "22.0")
    hass.states.async_set("sensor.living_temp", "20.0")
    coordinator.boiler_memory = replace(coordinator.boiler_memory, state="block", state_since_ts=0.0)
    await coordinator.async_refresh()
    assert coordinator.data["boiler_command"].plan == "block" and hass.states.get("switch.boiler_heating").state == "off"
    calls.clear()
    return entry


async def _handed_back(hass: HomeAssistant, mode: str = "shadow") -> tuple[list, ThrifthermCoordinator]:
    """The blocked boiler handed back by a switch of the control to `mode`: the calls since the block, and the coordinator."""
    calls = _entity_boiler(hass)
    coordinator = (await _blocked_entity_boiler(hass, calls)).runtime_data
    coordinator.set_boiler_control_mode(mode)
    await coordinator.async_refresh()
    return calls, coordinator


async def test_the_boiler_is_handed_back_for_good_when_home_assistant_stops(hass: HomeAssistant) -> None:
    from homeassistant.const import EVENT_HOMEASSISTANT_STOP

    calls = _entity_boiler(hass)
    entry = await _blocked_entity_boiler(hass, calls)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    await hass.async_block_till_done()
    assert hass.states.get("switch.boiler_heating").state == "on"
    assert float(hass.states.get("input_number.boiler_flow").state) == 60.0  # the maximum, as a knob would stand
    calls.clear()
    await entry.runtime_data.async_refresh()  # a cycle that still runs after the stop must not block again
    assert calls == [] and hass.states.get("switch.boiler_heating").state == "on"


async def test_the_boiler_is_handed_back_when_the_entry_is_unloaded(hass: HomeAssistant) -> None:
    calls = _entity_boiler(hass)
    entry = await _blocked_entity_boiler(hass, calls)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert [c[0] for c in calls] == ["set_value", "turn_on"]


async def test_the_final_hand_back_comes_after_a_block_that_is_under_way(hass: HomeAssistant) -> None:
    """Review finding C10: a cycle that was writing a block when Home Assistant stopped left it behind for good."""
    import asyncio

    _entity_boiler(hass)
    coordinator = (await _setup(hass, options=ENTITY_BOILER)).runtime_data
    coordinator.set_boiler_control_mode("active")
    hass.states.async_set("sensor.bath_temp", "22.0")
    hass.states.async_set("sensor.living_temp", "20.0")
    coordinator.boiler_memory = replace(coordinator.boiler_memory, state="block", state_since_ts=0.0)
    switching, switched = asyncio.Event(), asyncio.Event()

    async def slow_turn_off(call) -> None:  # the gateway takes its time
        switching.set()
        await switched.wait()
        hass.states.async_set(call.data["entity_id"], "off")

    hass.services.async_register("homeassistant", "turn_off", slow_turn_off)
    cycle = hass.async_create_task(coordinator.async_refresh())
    await switching.wait()  # the cycle is switching the heating off
    release = hass.async_create_task(coordinator.async_release_boiler(final=True))
    await asyncio.wait([release], timeout=0.2)  # without waiting for the cycle, the hand-back is done by now
    switched.set()
    await cycle
    await release
    assert hass.states.get("switch.boiler_heating").state == "on"
    assert float(hass.states.get("input_number.boiler_flow").state) == 60.0


async def test_a_failing_evaluation_does_not_leave_the_heating_blocked(hass: HomeAssistant) -> None:
    calls = _entity_boiler(hass)
    entry = await _blocked_entity_boiler(hass, calls)
    coordinator = entry.runtime_data
    working = coordinator._evaluate

    def broken(snapshot):
        raise RuntimeError("boom")

    coordinator._evaluate = broken
    await coordinator.async_refresh()
    assert hass.states.get("switch.boiler_heating").state == "on"
    coordinator._evaluate = working
    await coordinator.async_refresh()
    assert hass.states.get("switch.boiler_heating").state == "off"  # and the control takes it back


async def test_a_hand_back_that_failed_is_made_up_after_a_reload(hass: HomeAssistant) -> None:
    calls = _entity_boiler(hass)
    entry = await _blocked_entity_boiler(hass, calls)
    hass.states.async_set("switch.boiler_heating", "unavailable")  # the gateway is away while the control lets go
    hass.config_entries.async_update_entry(entry, options={**entry.options, "boiler_allow_active_control": False})
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("select.thriftherm_boiler_control").state != "active"
    hass.states.async_set("switch.boiler_heating", "off")  # back, as the block left it
    await entry.runtime_data.async_refresh()
    assert hass.states.get("switch.boiler_heating").state == "on"


async def test_entities_the_control_never_commanded_are_left_alone(hass: HomeAssistant) -> None:
    calls = _entity_boiler(hass, heating="off")
    entry = await _setup(hass, options=ENTITY_BOILER)  # planning only
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert calls == [] and hass.states.get("switch.boiler_heating").state == "off"


async def test_a_handed_back_boiler_follows_the_curve_and_a_heating_switched_off_after_it_stays_off(hass: HomeAssistant) -> None:
    """Following the curve wrote the number and switched the heating on again with every move."""
    calls, coordinator = await _handed_back(hass)
    assert hass.states.get("switch.boiler_heating").state == "on"  # handed back
    mild = float(hass.states.get("input_number.boiler_flow").state)
    hass.states.async_set("switch.boiler_heating", "off")  # switched off by hand, for the summer
    calls.clear()
    hass.states.async_set("sensor.outdoor", "-10.0")
    await coordinator.async_refresh()
    assert [c[0] for c in calls] == ["set_value"]  # the flow follows, the switch is left alone
    assert float(hass.states.get("input_number.boiler_flow").state) > mild + 5.0
    assert hass.states.get("switch.boiler_heating").state == "off"


async def test_a_boiler_that_follows_the_curve_gets_the_maximum_when_home_assistant_stops(hass: HomeAssistant) -> None:
    """Review 2026-10-14: handed back while planning only, it kept the curve of a mild day once nothing followed it any more."""
    calls, coordinator = await _handed_back(hass)
    assert float(hass.states.get("input_number.boiler_flow").state) < 60.0  # handed back, on the curve
    hass.states.async_set("switch.boiler_heating", "off")  # switched off by hand meanwhile
    calls.clear()
    await coordinator.async_release_boiler(final=True)
    assert calls == [("set_value", {"entity_id": "input_number.boiler_flow", "value": 60.0})]  # the switch is left alone
    calls.clear()
    await coordinator.async_release_boiler(final=True)
    await coordinator.async_refresh()
    assert calls == []  # once, and nothing after it


async def test_a_control_switched_off_leaves_the_maximum_and_writes_nothing_more(hass: HomeAssistant) -> None:
    calls, coordinator = await _handed_back(hass, "off")
    assert hass.states.get("switch.boiler_heating").state == "on"
    assert float(hass.states.get("input_number.boiler_flow").state) == 60.0  # as a knob would stand
    calls.clear()
    hass.states.async_set("sensor.outdoor", "-10.0")
    await coordinator.async_refresh()
    assert calls == []


async def test_a_handed_back_boiler_gets_the_maximum_once_the_outdoor_temperature_is_long_gone(hass: HomeAssistant) -> None:
    _, coordinator = await _handed_back(hass)
    assert float(hass.states.get("input_number.boiler_flow").state) < 60.0  # the curve on a mild day
    hass.states.async_set("sensor.outdoor", "unavailable")
    value, seen = coordinator._last_outdoor
    coordinator._last_outdoor = (value, seen - 7 * 3600)  # seven hours without a reading
    await coordinator.async_refresh()
    assert float(hass.states.get("input_number.boiler_flow").state) == 60.0


async def test_a_boiler_that_cannot_be_reached_is_warned_about_once(hass: HomeAssistant, caplog) -> None:
    calls = _entity_boiler(hass)
    entry = await _blocked_entity_boiler(hass, calls)
    coordinator = entry.runtime_data
    hass.states.async_set("switch.boiler_heating", "unavailable")  # the gateway is away
    coordinator.set_boiler_control_mode("shadow")  # the hand-back is due every cycle until it goes through
    caplog.clear()
    for _ in range(4):
        await coordinator.async_refresh()

    def warned() -> int:
        return len([r for r in caplog.records if r.levelname == "WARNING" and "boiler command not sent" in r.getMessage()])

    assert warned() == 1
    hass.states.async_set("switch.boiler_heating", "off")
    await coordinator.async_refresh()  # back, and handed back
    assert hass.states.get("switch.boiler_heating").state == "on"
    coordinator.set_boiler_control_mode("active")
    hass.states.async_set("switch.boiler_heating", "unavailable")  # the next outage is warned about again
    caplog.clear()
    await coordinator.async_refresh()
    assert warned() == 1


async def test_the_thriftherm_device_shows_the_installed_version(hass: HomeAssistant) -> None:
    """Which package runs was not to be seen anywhere in Home Assistant (asked for after an install on 2026-10-14)."""
    import json
    from pathlib import Path

    from homeassistant.helpers import device_registry as dr

    entry = await _setup(hass)
    manifest = json.loads((Path(__file__).parent.parent / "custom_components" / "thriftherm" / "manifest.json").read_text())
    hub = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, entry.entry_id), entry.entry_id)
    assert hub is not None and hub.sw_version == manifest["version"]


async def test_the_boiler_heating_starts_of_the_day_are_a_sensor(hass: HomeAssistant) -> None:
    entry = await _setup(hass)

    state = hass.states.get("sensor.thriftherm_boiler_heating_starts_today")
    assert state is not None
    assert int(state.state) == entry.runtime_data.data["boiler_command"].starts_today == 0  # the test home burns at start
    hass.states.async_set("sensor.gas_flow", "0.0")  # the burn ends as a heating burn: now it is a start
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    state = hass.states.get("sensor.thriftherm_boiler_heating_starts_today")
    assert int(state.state) == entry.runtime_data.data["boiler_command"].starts_today == 1
    assert state.attributes["state_class"] == "total_increasing"  # a daily counter: the statistics give starts per day
    assert (state.attributes["source"], state.attributes["short_runs_may_be_missed"]) == ("gas_meter", False)


async def _final_hand_back_fails(hass: HomeAssistant, caplog, remove: bool = False) -> MockConfigEntry:
    """A blocked boiler whose gateway is away (and was away the cycle before) when the entry is disabled or deleted."""
    from homeassistant.config_entries import ConfigEntryDisabler

    calls = _entity_boiler(hass)
    entry = await _blocked_entity_boiler(hass, calls)
    hass.states.async_set("switch.boiler_heating", "unavailable")  # an ESPHome gateway reboots
    entry.runtime_data._boiler_send_failed = True  # its outage already warned about: the rest went to debug
    caplog.clear()
    if remove:
        assert await hass.config_entries.async_remove(entry.entry_id)
    else:
        assert await hass.config_entries.async_set_disabled_by(entry.entry_id, ConfigEntryDisabler.USER)
    await hass.async_block_till_done()
    assert hass.states.get("switch.boiler_heating").state == "unavailable"
    return entry


def _hand_back_issue(hass: HomeAssistant):
    from homeassistant.helpers import issue_registry as ir

    return ir.async_get(hass).async_get_issue(DOMAIN, "thriftherm_boiler_not_handed_back")


@pytest.mark.parametrize("remove", [False, True])
async def test_a_final_hand_back_that_failed_is_reported_and_made_up_once_the_gateway_is_back(
    hass: HomeAssistant, caplog, remove: bool
) -> None:
    """Review 2026-11-08 (#0): disabled or deleted while the gateway was away, the heating stayed blocked for good, logged on debug."""
    await _final_hand_back_fails(hass, caplog, remove)
    warned = [r for r in caplog.records if r.levelname in ("WARNING", "ERROR") and "switch.boiler_heating" in r.getMessage()]
    assert warned
    issue = _hand_back_issue(hass)
    assert issue is not None and issue.translation_placeholders["switch"] == "switch.boiler_heating"
    hass.states.async_set("switch.boiler_heating", "off")  # back, as the block left it
    await hass.async_block_till_done()
    assert hass.states.get("switch.boiler_heating").state == "on"
    assert float(hass.states.get("input_number.boiler_flow").state) == 60.0  # the maximum, as a knob would stand
    assert _hand_back_issue(hass) is None


async def test_a_new_start_of_the_entry_takes_over_a_hand_back_still_waited_for(hass: HomeAssistant, caplog) -> None:
    from homeassistant.config_entries import ConfigEntryDisabler

    entry = await _final_hand_back_fails(hass, caplog)
    assert await hass.config_entries.async_set_disabled_by(entry.entry_id, None)  # enabled again before it came back
    await hass.async_block_till_done()
    hass.states.async_set("switch.boiler_heating", "off")  # back, as the block left it
    await hass.async_block_till_done()
    await entry.runtime_data.async_refresh()
    # the control runs again and still blocks: the hand-back waited for is not its to make
    assert entry.runtime_data.data["boiler_command"].plan == "block"
    assert hass.states.get("switch.boiler_heating").state == "off"
    assert _hand_back_issue(hass) is None
    assert await hass.config_entries.async_set_disabled_by(entry.entry_id, ConfigEntryDisabler.USER)
    await hass.async_block_till_done()


async def test_an_entry_added_again_ends_the_hand_back_its_deleted_one_waited_for(hass: HomeAssistant, caplog) -> None:
    """Second review 2026-11-08 (#R4, #R23): deleted while the gateway was away and added again, the old entry's hand-back
    waited under its own id. The new block's own write set it off: heating on, flow at its maximum, against the block."""
    from custom_components.thriftherm.coordinator import HAND_BACK_RETRIES

    old = await _final_hand_back_fails(hass, caplog, remove=True)
    assert hass.data[HAND_BACK_RETRIES]
    calls = _entity_boiler(hass, heating="unavailable")
    new = await _setup(hass, options=ENTITY_BOILER)
    assert new.entry_id != old.entry_id
    coordinator = new.runtime_data
    coordinator.set_boiler_control_mode("active")
    hass.states.async_set("sensor.bath_temp", "22.0")
    hass.states.async_set("sensor.living_temp", "20.0")
    coordinator.boiler_memory = replace(coordinator.boiler_memory, state="block", state_since_ts=0.0)
    hass.states.async_set("switch.boiler_heating", "off")  # the gateway is back, as the block left it
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert coordinator.data["boiler_command"].plan == "block"
    assert hass.states.get("switch.boiler_heating").state == "off"
    assert not [c for c in calls if c[0] == "turn_on"]
    assert not hass.data[HAND_BACK_RETRIES]  # the new run commands the entities itself


async def test_an_entry_added_again_in_plan_only_leaves_the_hand_back_to_be_made_up(hass: HomeAssistant, caplog) -> None:
    """Verifier of 0.7.3b (#R4, #R23): the waiting ended as soon as any entry had the entities configured. One added
    again starts in Observe only with a fresh store and never writes them: the block stayed on the switch for good."""
    from custom_components.thriftherm.coordinator import HAND_BACK_RETRIES

    await _final_hand_back_fails(hass, caplog, remove=True)
    calls = _entity_boiler(hass, heating="unavailable")
    new = await _setup(hass, options=ENTITY_BOILER)
    assert new.runtime_data.boiler_control_mode == "shadow"
    assert hass.data[HAND_BACK_RETRIES]  # still waited for: this run writes nothing
    hass.states.async_set("switch.boiler_heating", "off")  # the gateway is back, as the block left it
    await hass.async_block_till_done()
    assert hass.states.get("switch.boiler_heating").state == "on"
    assert float(hass.states.get("input_number.boiler_flow").state) == 60.0
    assert [c for c in calls if c[0] == "turn_on"]
    assert _hand_back_issue(hass) is None
    assert not hass.data[HAND_BACK_RETRIES]


async def _boosting(hass: HomeAssistant, target: float = 30.0, drying: bool = False):
    """An active heat pump control left mid-way through a quick heat-up (or a drying): the unit at `target`."""
    entry = await _setup(hass, options={"midea_allow_active_control": True})
    coordinator = entry.runtime_data
    await climate_loaded(hass)
    set_temperature = async_mock_service(hass, "climate", "set_temperature")
    for service in ("set_hvac_mode", "set_fan_mode"):
        async_mock_service(hass, "climate", service)
    hass.states.async_set(
        "climate.midea", "heat",
        {"hvac_modes": ["off", "heat", "fan_only"], "temperature": target, "indoor_temperature": 22, "outdoor_temperature": 4.0,
         "compressor_frequency": 60, "error_code": 0},
    )
    await hass.async_block_till_done()  # the cycle this change starts, while still planning only
    coordinator.set_control_mode("active")
    coordinator.control_memory = replace(
        coordinator.control_memory, running_since_ts=time.time() - 600, last_hvac_mode="heat", last_target=target,
        drying_held=drying,
    )
    set_temperature.clear()
    return entry, coordinator, set_temperature


@pytest.mark.parametrize("mode", ["shadow", "off"])
async def test_leaving_active_control_sets_a_boosted_unit_down_to_its_floor(hass: HomeAssistant, mode: str) -> None:
    """Review 2026-11-08 (#32): switched to Observe only mid-way through a quick heat-up, the unit stayed at 30 °C for good."""
    _, coordinator, set_temperature = await _boosting(hass)
    coordinator.set_control_mode(mode)
    await hass.async_block_till_done()
    assert [c.data["temperature"] for c in set_temperature] == [17.0]


@pytest.mark.parametrize("remove", [False, True])
async def test_disabling_or_deleting_sets_a_drying_unit_down_to_its_floor(hass: HomeAssistant, remove: bool) -> None:
    from homeassistant.config_entries import ConfigEntryDisabler

    entry, _, set_temperature = await _boosting(hass, target=24.5, drying=True)
    if remove:
        assert await hass.config_entries.async_remove(entry.entry_id)
    else:
        assert await hass.config_entries.async_set_disabled_by(entry.entry_id, ConfigEntryDisabler.USER)
    await hass.async_block_till_done()
    assert [c.data["temperature"] for c in set_temperature] == [17.0]


async def test_a_reload_mid_way_through_a_drying_leaves_the_unit_to_the_next_run(hass: HomeAssistant) -> None:
    """Second review 2026-11-08 (#R1, #R8): every reload, an options change included, set a drying or a quick heat-up
    down to 17 °C. The drying held that 17 afterwards: the unit stopped itself, stood five minutes and started hard."""
    entry, coordinator, set_temperature = await _boosting(hass, target=24.5, drying=True)
    assert await hass.config_entries.async_unload(entry.entry_id)  # the first half of a reload
    assert set_temperature == []
    assert coordinator.control_memory.drying_held and coordinator.control_memory.last_target == 24.5


async def test_a_reload_mid_way_through_a_quick_heat_up_sends_nothing(hass: HomeAssistant) -> None:
    entry, coordinator, set_temperature = await _boosting(hass)
    coordinator.boosts["badezimmer"] = time.time() + 1800.0
    coordinator._store_dirty = True
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert set_temperature == []  # neither the floor nor 30 °C again
    assert entry.runtime_data.control_memory.last_target == 30.0


@pytest.mark.parametrize(
    "options",
    [
        {"midea_allow_active_control": False},  # active control taken away
        {"midea_allow_active_control": True, "midea_climate": "climate.other"},  # another unit
    ],
)
async def test_an_options_change_that_leaves_the_unit_to_nobody_sets_it_down_to_its_floor(
    hass: HomeAssistant, options: dict
) -> None:
    """Verifier of 0.7.3b (#R1, #R8): the let-go was dropped on every reload, also one whose next run does not go on
    with the unit. Active control taken away mid-way through a quick heat-up, the unit stayed at 30 °C for good."""
    entry, coordinator, set_temperature = await _boosting(hass)
    coordinator.boosts["badezimmer"] = time.time() + 1800.0
    coordinator._store_dirty = True
    hass.config_entries.async_update_entry(entry, options={**entry.options, **options})
    await hass.async_block_till_done()
    assert [c.data["temperature"] for c in set_temperature if c.data["entity_id"] == "climate.midea"] == [17.0]


async def test_a_reload_whose_setup_fails_sets_a_boosted_unit_down_to_its_floor(hass: HomeAssistant, monkeypatch) -> None:
    """Verifier of 0.7.3b (#R1): a reload whose next run never starts leaves the unit to nobody, as a disable would."""
    from homeassistant.exceptions import ConfigEntryNotReady

    entry, coordinator, set_temperature = await _boosting(hass)

    async def _fails(self) -> None:
        raise ConfigEntryNotReady("gone")

    monkeypatch.setattr(ThrifthermCoordinator, "async_config_entry_first_refresh", _fails)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert [c.data["temperature"] for c in set_temperature] == [17.0]
    monkeypatch.undo()


async def test_a_unit_let_go_when_disabled_is_found_as_left_when_enabled_again(hass: HomeAssistant) -> None:
    """Let go at 17 °C, the drying held that 17 when the entry ran again: the store keeps a drying no longer held."""
    from homeassistant.config_entries import ConfigEntryDisabler

    from custom_components.thriftherm.engines.heat_pump_control import ControlMemory

    entry, coordinator, set_temperature = await _boosting(hass, target=24.5, drying=True)
    assert await hass.config_entries.async_set_disabled_by(entry.entry_id, ConfigEntryDisabler.USER)
    await hass.async_block_till_done()
    assert [c.data["temperature"] for c in set_temperature] == [17.0]
    stored = ControlMemory.from_storage((await coordinator._store.async_load())["control_memory"])
    assert stored.last_target == 17.0 and not stored.drying_held  # a new run sends the drying's setpoint at once


async def test_a_unit_somebody_set_meanwhile_is_left_as_it_is_when_the_control_lets_go(hass: HomeAssistant) -> None:
    _, coordinator, set_temperature = await _boosting(hass)
    hass.states.async_set("climate.midea", "heat", {**hass.states.get("climate.midea").attributes, "temperature": 26.0})
    coordinator.set_control_mode("shadow")
    await hass.async_block_till_done()
    assert set_temperature == []


async def test_a_unit_held_at_its_least_speed_is_left_as_it_is_when_the_control_lets_go(hass: HomeAssistant) -> None:
    _, coordinator, set_temperature = await _boosting(hass, target=21.5)
    coordinator.set_control_mode("shadow")
    await hass.async_block_till_done()
    assert set_temperature == []


async def test_room_devices_are_child_devices_of_the_hub_named_after_the_room(hass: HomeAssistant) -> None:
    """Home Assistant 2026.11 names each thing once: the room device is a child of "Thriftherm" called "Wohnzimmer"."""
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er

    entry = await _setup(hass)
    dev_reg = dr.async_get(hass)
    hub = dev_reg.async_get_device_by_identifier((DOMAIN, entry.entry_id), entry.entry_id)
    room = dev_reg.async_get_child_device_by_identifier((DOMAIN, f"{entry.entry_id}_room_wohnzimmer"), entry.entry_id)
    assert hub is not None and room is not None
    assert room.parent_device_id == hub.id
    assert room.name == "Wohnzimmer"
    assert dev_reg.async_get_device_by_identifier((DOMAIN, f"{entry.entry_id}_room_wohnzimmer"), entry.entry_id) is None
    target = er.async_get(hass).async_get("sensor.thriftherm_wohnzimmer_target_temperature")
    assert target is not None and target.device_id == room.id


async def test_a_room_device_from_before_becomes_a_child_device_and_keeps_its_id_and_name(hass: HomeAssistant) -> None:
    """An update must not take away what the user gave the room device: its id (automations), own name and area."""
    from homeassistant.helpers import device_registry as dr

    entry = MockConfigEntry(domain=DOMAIN, data=_entry_data(), options={}, unique_id=DOMAIN, title="Thriftherm")
    entry.add_to_hass(hass)
    dev_reg = dr.async_get(hass)
    hub = dev_reg.async_get_or_create(config_entry_id=entry.entry_id, identifiers={(DOMAIN, entry.entry_id)}, name="Thriftherm")
    old = dev_reg.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, f"{entry.entry_id}_room_wohnzimmer")},
        name="Thriftherm Wohnzimmer",
        manufacturer="Thriftherm",
        model="Room",
        via_device_id=hub.id,
    )
    from homeassistant.helpers import area_registry as ar

    area = ar.async_get(hass).async_get_or_create("Wohnzimmer")  # Home Assistant 2026.12 takes only an area that exists
    assert area.id == "wohnzimmer"
    dev_reg.async_update_device(old.id, name_by_user="Thriftherm", area_id=area.id)
    # as after the restart that installs the update: the devices of the old run are no longer live
    dev_reg.async_config_entry_unloaded(entry.entry_id)
    _set_states(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    room = dev_reg.async_get_child_device_by_identifier((DOMAIN, f"{entry.entry_id}_room_wohnzimmer"), entry.entry_id)
    assert room is not None and room.id == old.id
    assert room.parent_device_id == hub.id
    assert room.name_by_user == "Thriftherm" and room.area_id == "wohnzimmer"
    assert room.name == "Wohnzimmer"


async def test_a_room_child_device_of_a_deleted_room_is_cleaned_up_on_reload(hass: HomeAssistant) -> None:
    from homeassistant.helpers import device_registry as dr

    entry = await _setup(hass)
    dev_reg = dr.async_get(hass)
    hub = dev_reg.async_get_device_by_identifier((DOMAIN, entry.entry_id), entry.entry_id)
    gone = dev_reg.async_get_or_create_child(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, f"{entry.entry_id}_room_gone")}, name="Gone", parent_device_id=hub.id
    )

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert dev_reg.async_get(gone.id) is None
    assert dev_reg.async_get_child_device_by_identifier((DOMAIN, f"{entry.entry_id}_room_badezimmer"), entry.entry_id) is not None


async def test_without_a_gas_meter_every_burn_the_status_number_shows_counts(hass: HomeAssistant, monkeypatch) -> None:
    """Decided 15.11.: a burn between two cycles counted no start. A change of the status number starts a cycle, but only
    where the burner goes on or off (a status number ticking through the codes of one run is no cycle each)."""
    async_mock_service(hass, "mqtt", "publish")
    hass.states.async_set("sensor.statenumber", "0")
    entry = await _setup(hass, options={"boiler_state_number": "sensor.statenumber", "gas_flow": None})
    coordinator = entry.runtime_data
    await coordinator.async_refresh()
    before = coordinator.data["boiler_command"].starts_today
    assert coordinator.data["boiler_command"].starts_source == "status_code"
    cycles = []
    real = coordinator.async_request_refresh

    async def counted() -> None:
        cycles.append(hass.states.get("sensor.statenumber").state)
        await coordinator.async_refresh()

    monkeypatch.setattr(coordinator, "async_request_refresh", counted)
    # a heating run (Vaillant S.1 to S.4), the pump's run-on, the lockout, rest: well within a minute
    for code in ("1", "2", "3", "4", "7", "8", "0"):
        hass.states.async_set("sensor.statenumber", code)
        await hass.async_block_till_done()
    assert cycles == ["1", "7"]  # on and off, nothing else
    assert coordinator.data["boiler_command"].starts_today == before + 1
    # the heating shown as active is the burner, by the same sign, and the lockout after its run (mail 30.11.2026)
    hass.states.async_set("sensor.statenumber", "4")
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.thriftherm_boiler_space_heating_active").state == "on"
    hass.states.async_set("sensor.statenumber", "7")  # the pump runs on: no heating
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.thriftherm_boiler_space_heating_active").state == "off"
    hass.states.async_set("sensor.statenumber", "8")  # the lockout after the run
    await coordinator.async_refresh()
    assert hass.states.get("binary_sensor.thriftherm_boiler_space_heating_active").state == "on"
    hass.states.async_set("sensor.statenumber", "0")
    await coordinator.async_refresh()
    assert hass.states.get("binary_sensor.thriftherm_boiler_space_heating_active").state == "off"
    monkeypatch.setattr(coordinator, "async_request_refresh", real)


async def test_every_room_has_a_room_climate_and_the_entity_ids_stay(hass: HomeAssistant) -> None:
    """Decided 2026-11-17: the living room with Better Thermostat had no room climate of Thriftherm's own. Every room has
    one now, heating only without cooling; no entity id that was there changes, the room climates only come along."""
    entry = await _setup(hass)
    coordinator = entry.runtime_data
    keys = [r.key for r in coordinator.builder.rooms]
    assert coordinator.room_climate_rooms == tuple(keys)
    for key in keys:
        state = hass.states.get(f"climate.thriftherm_{key}_room_climate")
        assert state is not None and state.attributes["hvac_modes"] == ["heat", "off"]
    assert hass.states.get("sensor.thriftherm_badezimmer_target_temperature") is not None


async def test_off_on_the_room_climate_holds_until_switched_on_and_on_ends_only_the_off(hass: HomeAssistant) -> None:
    """Decided 19.11. (review 2026-11-18): "off" on a room climate ended unseen after the override time (120 min), and
    "heat" or climate.turn_on ended a quick heat-up and a drying by hand as well. Off holds until switched on, the
    frost limit still guards it; on ends the off alone, and "heat" on a room not off changes nothing."""
    from custom_components.thriftherm.models import ROOM_OFF_UNTIL_TS, DryingState

    entry = await _setup(hass)
    coordinator = entry.runtime_data
    entity = "climate.thriftherm_wohnzimmer_room_climate"
    frost = coordinator.builder.params.frost_temp
    await hass.services.async_call("climate", "set_hvac_mode", {"entity_id": entity, "hvac_mode": "off"}, blocking=True)
    held = coordinator.overrides["wohnzimmer"]
    assert (held.target, held.until_ts) == (frost, ROOM_OFF_UNTIL_TS)
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(entity).state == "off"
    assert coordinator.data["rooms"]["wohnzimmer"].override_until_ts is None  # no end to show
    coordinator.boosts["wohnzimmer"] = time.time() + 3600.0
    drying = DryingState(True, time.time(), None, None, manual=True)
    coordinator.drying_states["wohnzimmer"] = drying
    changed = coordinator._async_changed
    coordinator._async_changed = AsyncMock()  # what "on" did, not what the next cycle makes of a drying here
    await hass.services.async_call("climate", "turn_on", {"entity_id": entity}, blocking=True)
    coordinator._async_changed = changed
    assert "wohnzimmer" not in coordinator.overrides
    assert "wohnzimmer" in coordinator.boosts and coordinator.drying_states["wohnzimmer"] is drying
    await coordinator.async_set_override("wohnzimmer", 22.5, None)
    await hass.services.async_call("climate", "set_hvac_mode", {"entity_id": entity, "hvac_mode": "heat"}, blocking=True)
    assert coordinator.overrides["wohnzimmer"].target == 22.5  # not off: heat changes nothing


@pytest.mark.parametrize("drying", [False, True])
async def test_a_stop_in_a_quick_heat_up_or_a_drying_leaves_the_unit_at_its_rooms_target(hass: HomeAssistant, drying) -> None:
    """Decided 19.11.: Home Assistant stopping mid-way through a quick heat-up or a drying left the unit at 30 °C (or held
    at 17) until it was back. In the stop's first stage the unit gets the room's normal target, and it is remembered."""
    _, coordinator, set_temperature = await _boosting(hass, drying=drying)
    target = coordinator.own_target("badezimmer")
    assert target is not None and target < 30.0
    for job in list(hass._shutdown_jobs):  # stage 1 of a stop
        if (task := hass.async_run_hass_job(job.job, *job.args)) is not None:
            await task
    await hass.async_block_till_done()
    assert [c.data["temperature"] for c in set_temperature] == [target]
    assert (coordinator.control_memory.last_target, coordinator.control_memory.drying_held) == (target, False)


async def test_the_release_in_the_options_is_the_one_step_to_active(hass: HomeAssistant) -> None:
    """Forum 26.11.2026: the release was given, the control still only observed. The release now switches it on."""
    entry = await _setup(hass)
    assert hass.states.get("select.thriftherm_boiler_control").state == "shadow"
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "boiler_allow_active_control": True, "room_allow_active_control": True}
    )
    await hass.async_block_till_done()  # the options reload the entry
    assert hass.states.get("select.thriftherm_boiler_control").state == "active"
    assert hass.states.get("select.thriftherm_room_control").state == "active"

    # observe only chosen afterwards stays, also across a reload
    await hass.services.async_call(
        "select", "select_option", {"entity_id": "select.thriftherm_boiler_control", "option": "shadow"}, blocking=True
    )
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("select.thriftherm_boiler_control").state == "shadow"
    assert hass.states.get("select.thriftherm_room_control").state == "active"


async def test_the_boiler_state_shows_what_the_boiler_does_in_plain_words(hass: HomeAssistant) -> None:
    """#7, mail 26.11.2026: the S.xx of the display as a state of its own, as an owner charted it himself."""
    hass.states.async_set("sensor.statenumber", "4")
    entry = await _setup(hass, options={CONF_BOILER_STATE_NUMBER: "sensor.statenumber"})
    state = hass.states.get("sensor.thriftherm_boiler_state")
    assert state.state == "heating" and state.attributes["code"] == "S.4"
    for code, shown in (("31", "heating_blocked"), ("8", "burner_lockout"), ("7", "overrun"), ("14", "hot_water"), ("0", "standby"),
                        ("97", "self_test"), ("2", "starting"), ("62", "other")):
        hass.states.async_set("sensor.statenumber", code)
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get("sensor.thriftherm_boiler_state").state == shown, code


async def test_without_a_status_number_there_is_no_boiler_state(hass: HomeAssistant) -> None:
    await _setup(hass)
    assert hass.states.get("sensor.thriftherm_boiler_state") is None


async def test_the_boiler_through_entities_is_handed_back_in_the_first_stage_of_a_stop(hass: HomeAssistant) -> None:
    """Audit 2026-12: the hand-back waited for EVENT_HOMEASSISTANT_STOP, on which the integrations behind the two
    entities go down themselves. It is in stage 1 now, with the valves; the stop event finds nothing left to do."""
    calls = _entity_boiler(hass)
    await _blocked_entity_boiler(hass, calls)
    calls.clear()
    for job in list(hass._shutdown_jobs):  # stage 1 of a stop
        if (task := hass.async_run_hass_job(job.job, *job.args)) is not None:
            await task
    assert [c[0] for c in calls] == ["set_value", "turn_on"]
    assert hass.states.get("switch.boiler_heating").state == "on"


async def test_a_hand_back_cut_off_in_the_first_stage_of_a_stop_is_made_up_on_the_stop_event(
    hass: HomeAssistant, monkeypatch
) -> None:
    """Review of the audit: the boiler's entities did not answer within the time of stage 1; the flag of the final
    hand-back stayed set, and the stop event, which has the time, did nothing any more."""
    import asyncio

    from homeassistant.const import EVENT_HOMEASSISTANT_STOP

    from custom_components.thriftherm import coordinator as coordinator_module

    calls = _entity_boiler(hass)
    await _blocked_entity_boiler(hass, calls)
    hang = asyncio.Event()

    async def a_number_that_does_not_answer(call) -> None:
        await hang.wait()

    hass.services.async_register("input_number", "set_value", a_number_that_does_not_answer)
    monkeypatch.setattr(coordinator_module, "SHUTDOWN_HAND_BACK_S", 0.05)
    for job in list(hass._shutdown_jobs):  # stage 1 of a stop
        if (task := hass.async_run_hass_job(job.job, *job.args)) is not None:
            await task
    assert hass.states.get("switch.boiler_heating").state == "off"  # cut off: still blocked
    hang.set()
    calls = _entity_boiler(hass, value=hass.states.get("input_number.boiler_flow").state, heating="off")
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    await hass.async_block_till_done()
    assert [c[0] for c in calls] == ["set_value", "turn_on"] and hass.states.get("switch.boiler_heating").state == "on"
