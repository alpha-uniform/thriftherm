"""Hot water through the coordinator: the schedule helper, the legionella run over a restart, the warning."""

from __future__ import annotations

import time
from dataclasses import replace

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import async_mock_service

from custom_components.thriftherm.const import DOMAIN, STORAGE_KEY
from custom_components.thriftherm.engines.hot_water import HotWaterMemory

from .test_integration import ENTITY_BOILER, _entity_boiler, _setup

OPTIONS = {
    "boiler_allow_active_control": True,
    "boiler_hot_water_schedule": "schedule.hot_water",
    "boiler_hot_water_temp": 50.0,
    "boiler_legionella_day": "daily",
    "boiler_legionella_time": "04:00:00",
    "boiler_cylinder_temp": "sensor.cylinder",
}
ISSUE = "thriftherm_legionella_too_cold"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


async def _active(hass: HomeAssistant, options: dict = OPTIONS):
    publish = async_mock_service(hass, "mqtt", "publish")
    hass.states.async_set("schedule.hot_water", "off")
    hass.states.async_set("sensor.cylinder", "45", {"unit_of_measurement": "°C"})
    entry = await _setup(hass, options=options)
    entry.runtime_data.set_boiler_control_mode("active")
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    return entry, publish


def _sent(publish) -> tuple[str, str]:
    """(hwctempdesired, disablehwcload) of the last SetMode published."""
    parts = [c for c in publish if c.data["topic"].endswith("/SetMode/set")][-1].data["payload"].split(";")
    return parts[2], parts[6]


def _attrs(hass: HomeAssistant):
    return hass.states.get("sensor.thriftherm_boiler_command").attributes


async def _run_due(coordinator) -> None:
    mem = coordinator.boiler_memory
    coordinator.boiler_memory = replace(mem, hot_water=HotWaterMemory(served_due_ts=0.0, plan="daily 04:00:00"))
    await coordinator.async_refresh()


async def test_the_schedule_helper_switches_what_is_sent(hass: HomeAssistant) -> None:
    entry, publish = await _active(hass)
    coordinator = entry.runtime_data
    assert "schedule.hot_water" in coordinator.builder.watched_entities()
    assert _sent(publish) == ("50.0", "1") and _attrs(hass)["hot_water_plan"] == "schedule_off"
    assert "legionella_last_result" in _attrs(hass)
    hass.states.async_set("schedule.hot_water", "on")
    await coordinator.async_refresh()
    assert _sent(publish) == ("50.0", "0") and _attrs(hass)["hot_water_plan"] == "schedule_on"
    hass.states.async_set("schedule.hot_water", "unavailable")
    await coordinator.async_refresh()
    assert _attrs(hass)["hot_water_plan"] == "allowed"


async def test_a_run_begins_again_after_a_restart_and_survives_a_learning_reset(hass: HomeAssistant, hass_storage) -> None:
    entry, publish = await _active(hass)
    coordinator = entry.runtime_data
    await _run_due(coordinator)
    assert _sent(publish) == ("-", "0")
    started = coordinator.boiler_memory.hot_water.started_ts
    assert started is not None
    stored = hass_storage[f"{STORAGE_KEY}.{entry.entry_id}"]["data"]["boiler_memory"]["hot_water"]
    assert stored["started_ts"] == started  # saved at once, not with the next save in ten minutes

    await coordinator.async_reset_learning(["boiler"])
    assert coordinator.boiler_memory.hot_water.started_ts == started

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data
    await coordinator.async_refresh()
    assert coordinator.boiler_memory.hot_water.started_ts >= started
    assert _attrs(hass)["hot_water_plan"] == "legionella_run"


async def test_a_run_too_cold_is_warned_about_until_one_gets_hot(hass: HomeAssistant) -> None:
    entry, _ = await _active(hass)
    coordinator = entry.runtime_data
    await _run_due(coordinator)

    async def end_run() -> None:
        mem = coordinator.boiler_memory
        hot = replace(mem.hot_water, started_ts=time.time() - 7300, seen_ts=time.time() - 60)
        coordinator.boiler_memory = replace(mem, hot_water=hot)
        await coordinator.async_refresh()

    await end_run()
    issue = ir.async_get(hass).async_get_issue(DOMAIN, ISSUE)
    assert issue is not None and issue.translation_placeholders == {"peak": "45.0"}
    assert _attrs(hass)["legionella_last_result"] == "too_cold" and _attrs(hass)["legionella_last_peak_c"] == 45.0
    assert "T" in _attrs(hass)["legionella_last_run"]

    hass.states.async_set("sensor.cylinder", "61", {"unit_of_measurement": "°C"})
    await _run_due(coordinator)
    await end_run()
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE) is None


async def test_a_boiler_through_entities_is_not_affected(hass: HomeAssistant) -> None:
    async_mock_service(hass, "mqtt", "publish")
    _entity_boiler(hass)
    hass.states.async_set("schedule.hot_water", "off")
    entry = await _setup(hass, options={**ENTITY_BOILER, **OPTIONS})
    coordinator = entry.runtime_data
    coordinator.set_boiler_control_mode("active")
    await _run_due(coordinator)
    assert coordinator.boiler_memory.hot_water == HotWaterMemory()
    assert _attrs(hass)["hot_water_plan"] is None and "legionella_last_result" not in _attrs(hass)


async def test_without_an_option_nothing_is_remembered(hass: HomeAssistant) -> None:
    entry, publish = await _active(hass, {"boiler_allow_active_control": True})
    assert _sent(publish) == ("-", "0")
    assert entry.runtime_data.boiler_memory.hot_water == HotWaterMemory()
    assert "legionella_last_result" not in _attrs(hass)


async def test_a_run_without_a_reading_from_the_sensor_is_told(hass: HomeAssistant) -> None:
    """Below 60 °C day to day only the sensor shows that the run works: dead, it must not pass in silence."""
    entry, _ = await _active(hass)
    coordinator = entry.runtime_data
    hass.states.async_set("sensor.cylinder", "unavailable")
    await _run_due(coordinator)
    mem = coordinator.boiler_memory
    over = replace(mem.hot_water, started_ts=time.time() - 7300, seen_ts=time.time() - 60)
    coordinator.boiler_memory = replace(mem, hot_water=over)
    await coordinator.async_refresh()
    issue = ir.async_get(hass).async_get_issue(DOMAIN, "thriftherm_legionella_unmeasured")
    assert issue is not None and issue.translation_placeholders == {"entity_id": "sensor.cylinder"}
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE) is None


async def test_the_cylinder_is_read_every_minute_during_a_run_only(hass: HomeAssistant) -> None:
    entry, publish = await _active(hass)
    coordinator = entry.runtime_data
    topic = "ebusd/bai/StorageTemp/get"
    assert not [c for c in publish if c.data["topic"] == topic]
    await _run_due(coordinator)
    now = time.time()
    coordinator._cylinder_read_ts = 0.0
    publish.clear()
    for later in (0, 30, 61):
        await coordinator._async_keep_boiler_readings_fresh(0.0, now + later)
    assert [c.data["payload"] for c in publish if c.data["topic"] == topic] == ["", ""]
