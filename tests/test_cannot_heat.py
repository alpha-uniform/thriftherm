"""An air conditioner that cannot heat (its climate entity offers no "heat"): never planned for heating, its rooms are
heated as if it were not there, and nothing is warned about."""

from __future__ import annotations

import json

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from custom_components.thriftherm import persistence, texts
from custom_components.thriftherm.const import (
    CONF_ROOM_CLIMATE,
    CONF_ROOM_DRYING,
    CONF_ROOM_DRYING_AUTO,
    CONF_ROOM_HEAT_PUMP,
    CONF_ROOM_HEAT_PUMP_UNIT,
    CONF_SYSTEM_TYPE,
    DOMAIN,
    SOURCE_UNKNOWN,
    SYSTEM_NONE,
)

from .test_config_flow import _fields, _open
from .test_heat_pump_cycle import UNIT, _cycles, _plant, _room, _unit
from .test_heat_pump_units_form import _submit, _to_unit_form
from .test_integration import _set_states, _setup

COOL = {**UNIT, "hvac_modes": ["off", "cool", "dry", "fan_only", "auto"]}
NO_MODES = {k: v for k, v in UNIT.items() if k != "hvac_modes"}
ROOMS = {"bath": (18.5, "1"), "living": (21.5, None)}
FURTHER_ROOMS = {"bath": (18.5, "2"), "living": (21.5, None)}
COMMAND = "sensor.thriftherm_heat_pump_command"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


async def _run(plant, freezer, n: int = 3) -> dict:
    await _cycles(plant, freezer, n)
    await plant.hass.async_block_till_done()
    return plant.coordinator.data


def _unit_issues(hass: HomeAssistant) -> list[str]:
    """The repair issues about a heat pump unit."""
    words = ("heat_pump", "airflow", "heat_stays")
    return [i for (domain, i) in ir.async_get(hass).issues if domain == "thriftherm" and any(w in i for w in words)]


# ------------------------------------------------------------------ never planned for heating
async def test_a_cooling_only_first_unit_is_never_asked_to_heat_and_the_boiler_heats_its_room(
    hass: HomeAssistant, freezer
) -> None:
    plant = await _plant(hass, ROOMS, states={"1": COOL})
    data = await _run(plant, freezer, 5)

    assert plant.calls == []
    command = data["midea_command"]
    assert (command.plan, command.action, command.reason) == ("off", "none", "cannot_heat")
    assert hass.states.get(COMMAND).state == "off" and hass.states.get(COMMAND).attributes["reason"] == "cannot_heat"
    assert data["midea"].heating_available is False
    assert hass.states.get("binary_sensor.thriftherm_heat_pump_available_for_heating").state == "off"
    assert hass.states.get("binary_sensor.thriftherm_heat_pump_blocked_for_heating").state == "off"
    assert data["advice"].blocked == {}
    assert data["boiler_command"].calling_rooms == 1 and data["boiler_command"].plan == "heat"
    assert data["econ"].cheaper_source == SOURCE_UNKNOWN and data["econ"].heat_pump_cost_per_kwh_thermal is None
    assert data["expected_cop"] is None and data["midea_measured"] is False
    assert _unit_issues(hass) == []


async def test_a_cooling_only_further_unit_leaves_its_room_to_the_boiler_and_the_first_one_heats_on(
    hass: HomeAssistant, freezer
) -> None:
    rooms = {"bath": (18.5, "1"), "bed": (17.0, "2"), "living": (21.5, None)}
    plant = await _plant(hass, rooms, units=[_unit("2")], states={"2": COOL})
    data = await _run(plant, freezer, 5)

    assert plant.asked("climate.second") == []
    second = data["further_units"]["2"]
    assert (second["command"].plan, second["command"].reason) == ("off", "cannot_heat")
    assert second["result"].heating_available is False and second["blocked"] is None
    assert second["rooms"] == ["bed"]  # still the room it is set up for, for cooling
    assert hass.states.get("binary_sensor.thriftherm_heat_pump_2_blocked").state == "off"
    assert hass.states.get("binary_sensor.thriftherm_heat_pump_2_available_for_heating").state == "off"
    assert data["midea_command"].reason != "cannot_heat"
    assert data["boiler_command"].calling_rooms >= 1
    assert not [i for i in _unit_issues(hass) if i.endswith("_2")]


async def test_without_a_central_heat_source_the_advice_says_the_unit_cannot_heat(hass: HomeAssistant, freezer) -> None:
    plant = await _plant(hass, ROOMS, states={"1": COOL}, options={CONF_SYSTEM_TYPE: SYSTEM_NONE})
    data = await _run(plant, freezer)

    codes = [r.code for r in data["advice"].reasons]
    assert "heat_pump_cannot_heat" in codes and "heat_pump_unavailable" not in codes
    assert plant.calls == []
    assert texts.render_reasons(data["advice"].reasons, "de", {})[0] == "Klimagerät kann nicht heizen"
    assert _unit_issues(hass) == []


async def test_without_a_central_heat_source_an_unreachable_unit_that_cannot_heat_degrades_nothing(
    hass: HomeAssistant, freezer
) -> None:
    plant = await _plant(hass, ROOMS, states={"1": COOL}, options={CONF_SYSTEM_TYPE: SYSTEM_NONE})
    await _run(plant, freezer)
    before = plant.coordinator.data["safety"].state
    hass.states.async_set("climate.midea", "unavailable", {})
    data = await _run(plant, freezer, 20)

    assert data["safety"].state == before
    assert "midea_unavailable" in data["safety"].issues  # still listed
    assert _unit_issues(hass) == []


# ------------------------------------------------------------------ what is known of the modes
async def test_an_unreachable_unit_keeps_the_modes_it_showed_last(hass: HomeAssistant, hass_storage, freezer) -> None:
    rooms = {"bath": (18.5, "1"), "bed": (17.0, "2")}
    plant = await _plant(hass, rooms, units=[_unit("2")], states={"1": COOL, "2": COOL})
    coordinator = plant.coordinator
    await _run(plant, freezer)
    for entity in ("climate.midea", "climate.second"):
        hass.states.async_set(entity, "unavailable", {})
    data = await _run(plant, freezer)

    assert data["midea_command"].reason == "cannot_heat"
    assert data["further_units"]["2"]["command"].reason == "cannot_heat"
    assert not any(coordinator.unit_can_heat(u) for u in coordinator.heat_pump_units)

    saved = json.loads(json.dumps(persistence.to_store(coordinator)))
    for unit in coordinator.heat_pump_units:
        unit.modes_seen = ()
    persistence.restore(coordinator, saved)
    assert not any(coordinator.unit_can_heat(u) for u in coordinator.heat_pump_units)


@pytest.mark.parametrize("attrs", [NO_MODES, {**UNIT, "hvac_modes": []}])
async def test_modes_that_were_never_seen_count_as_can_heat(hass: HomeAssistant, freezer, attrs) -> None:
    plant = await _plant(hass, ROOMS, states={"1": attrs})
    plant.coordinator.unit_modes_seen = ()
    data = await _run(plant, freezer)

    assert data["midea_command"].plan == "heat"
    assert ("climate.midea", "set_hvac_mode") in plant.calls or ("climate.midea", "set_temperature") in plant.calls


async def test_auto_and_heat_cool_alone_are_no_heating(hass: HomeAssistant, freezer) -> None:
    plant = await _plant(hass, ROOMS, states={"1": {**UNIT, "hvac_modes": ["off", "auto", "heat_cool", "cool"]}})
    data = await _run(plant, freezer)
    assert data["midea_command"].reason == "cannot_heat" and plant.calls == []


async def test_a_unit_that_later_shows_heat_is_planned_again(hass: HomeAssistant, freezer) -> None:
    plant = await _plant(hass, ROOMS, states={"1": COOL})
    await _run(plant, freezer)
    hass.states.async_set("climate.midea", "off", UNIT)
    data = await _run(plant, freezer)

    assert data["midea_command"].plan == "heat"
    assert ("climate.midea", "set_hvac_mode") in plant.calls


async def test_a_run_of_ours_is_stopped_once_the_unit_no_longer_offers_heat(hass: HomeAssistant, freezer) -> None:
    plant = await _plant(hass, ROOMS)
    await _run(plant, freezer)
    assert hass.states.get("climate.midea").state == "heat"
    state = hass.states.get("climate.midea")
    hass.states.async_set("climate.midea", "heat", {**state.attributes, "hvac_modes": COOL["hvac_modes"]})
    plant.calls.clear()
    data = await _run(plant, freezer, 5)

    assert hass.states.get("climate.midea").state == "off"
    assert plant.asked("climate.midea") == ["set_hvac_mode"]
    assert data["midea_command"].reason == "cannot_heat"


@pytest.mark.parametrize("mode", ["heat", "cool", "auto"])
async def test_one_running_by_hand_is_left_alone(hass: HomeAssistant, freezer, mode) -> None:
    plant = await _plant(hass, ROOMS, states={"1": COOL})
    hass.states.async_set("climate.midea", mode, COOL)
    data = await _run(plant, freezer, 5)

    assert plant.calls == []
    assert data["midea_command"].reason == "cannot_heat"


# ------------------------------------------------------------------ no drying, no preview
async def test_no_drying_and_no_off_preview_by_a_unit_that_cannot_heat(hass: HomeAssistant, freezer) -> None:
    plant = await _plant(hass, ROOMS, states={"1": COOL}, options={"heat_pump_off_by_forecast": True})
    await plant.coordinator.async_start_drying("bath")
    data = await _run(plant, freezer)

    assert data["rooms"]["bath"].drying.active is False
    assert "midea_rest_or_off" not in data
    assert plant.calls == []


# ------------------------------------------------------------------ forms
BATH = "badezimmer"


def _midea(hass: HomeAssistant, modes: list[str]) -> None:
    state = hass.states.get("climate.midea")
    hass.states.async_set("climate.midea", state.state, {**state.attributes, "hvac_modes": modes})


async def _room_form(hass: HomeAssistant, entry):
    result = await _open(hass, entry, "rooms")
    return await hass.config_entries.options.async_configure(result["flow_id"], {"room": BATH, "action": "edit"})


async def test_the_room_form_offers_the_tick_only_for_a_unit_that_can_heat(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    _midea(hass, ["off", "heat"])
    assert CONF_ROOM_HEAT_PUMP in _fields(await _room_form(hass, entry))
    _midea(hass, ["off", "cool"])
    fields = _fields(await _room_form(hass, entry))
    assert CONF_ROOM_HEAT_PUMP not in fields and CONF_ROOM_DRYING not in fields


async def test_saving_a_room_keeps_the_stored_tick(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    _midea(hass, ["off", "cool"])
    result = await _room_form(hass, entry)
    done = await _submit(hass, result, {
        "name": "Badezimmer", "temperature_sensor": "sensor.bath_temp", "comfort_temp": 22.0, "setback_temp": 17.0,
        "schedule_weekday": "00:00-23:59", "schedule_weekend": "00:00-23:59",
    })
    await hass.async_block_till_done()
    assert done["type"] == "create_entry", done
    room = next(r for r in entry.options["rooms"] if r["key"] == BATH)
    assert room[CONF_ROOM_HEAT_PUMP] is True and room["comfort_temp"] == 22.0


async def test_the_tick_is_offered_while_one_of_the_units_can_heat(hass: HomeAssistant, freezer) -> None:
    plant = await _plant(hass, ROOMS, units=[_unit("2")], states={"1": COOL})
    result = await _open(hass, plant.entry, "rooms")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"room": "bath", "action": "edit"})
    fields = _fields(result)
    assert CONF_ROOM_HEAT_PUMP in fields and CONF_ROOM_HEAT_PUMP_UNIT in fields


@pytest.mark.parametrize(("language", "line"), [
    ("de", "Dieses Gerät kann nicht heizen. Thriftherm nutzt es erst mit der Kühlfunktion."),
    ("en", "This unit cannot heat. Thriftherm will use it once cooling is available."),
])
async def test_the_unit_form_says_that_its_unit_cannot_heat(hass: HomeAssistant, language, line) -> None:
    hass.config.language = language
    entry = await _setup(hass)
    _midea(hass, ["off", "heat"])
    result = await _to_unit_form(hass, entry, "unit:1")
    assert result["description_placeholders"]["cannot_heat"] == ""
    _midea(hass, ["off", "cool"])
    result = await _to_unit_form(hass, entry, "unit:1")
    assert result["description_placeholders"]["cannot_heat"].strip() == line


async def test_the_card_shows_it_as_an_ordinary_reason() -> None:
    from pathlib import Path

    card = (Path(texts.__file__).parent / "frontend" / "thriftherm-card.js").read_text()
    ordinary = card.split("const ORDINARY_REASONS", 1)[1].split("]);", 1)[0]
    assert '"heat_pump_cannot_heat"' in ordinary
    assert texts.LABELS["de"]["cannot_heat"] == "Kann nicht heizen" and texts.LABELS["en"]["cannot_heat"] == "Cannot heat"


# ------------------------------------------------------------------ buttons
def _button(hass: HomeAssistant, room: str, kind: str) -> str:
    return hass.states.get(f"button.thriftherm_{room}_{kind}").state


async def test_no_button_offers_what_a_unit_that_cannot_heat_would_have_to_do(hass: HomeAssistant, freezer) -> None:
    plant = await _plant(hass, ROOMS, states={"1": COOL}, options={"rooms": [
        {**_room("bath", "1"), CONF_ROOM_DRYING: True}, _room("living", None),
    ]})
    await _run(plant, freezer)
    assert _button(hass, "bath", "dry_now") == "unavailable"
    assert _button(hass, "bath", "quick_heat_up") == "unavailable"  # no thermostat: the unit was its only source

    hass.states.async_set("climate.midea", "off", UNIT)  # it shows heat again
    await _run(plant, freezer)
    assert _button(hass, "bath", "dry_now") != "unavailable"
    assert _button(hass, "bath", "quick_heat_up") != "unavailable"


async def test_quick_heat_up_stays_for_a_room_with_a_thermostat(hass: HomeAssistant, freezer) -> None:
    hass.states.async_set("climate.bath_radiator", "heat", {"temperature": 20, "current_temperature": 19})
    plant = await _plant(hass, ROOMS, states={"1": COOL}, options={"rooms": [
        {**_room("bath", "1"), CONF_ROOM_CLIMATE: "climate.bath_radiator"}, _room("living", None),
    ]})
    await _run(plant, freezer)
    assert _button(hass, "bath", "quick_heat_up") != "unavailable"


# ------------------------------------------------------------------ a stop that was not carried out
async def test_a_stop_the_unit_did_not_carry_out_is_sent_again(hass: HomeAssistant, freezer) -> None:
    plant = await _plant(hass, ROOMS)
    await _run(plant, freezer)
    state = hass.states.get("climate.midea")
    hass.states.async_set("climate.midea", "heat", {**state.attributes, "hvac_modes": COOL["hvac_modes"]})

    async def ignored(call) -> None:
        plant.calls.append((call.data["entity_id"], call.service))

    hass.services.async_register("climate", "set_hvac_mode", ignored)
    plant.calls.clear()
    data = await _run(plant, freezer, 30)
    sent = plant.asked("climate.midea")
    assert set(sent) == {"set_hvac_mode"} and 2 <= len(sent) <= 6  # ever more rarely

    hass.services.async_register("climate", "set_hvac_mode", plant.answer)
    data = await _run(plant, freezer, 40)
    assert hass.states.get("climate.midea").state == "off"
    assert data["midea_command"].reason == "cannot_heat"
    hass.states.async_set("climate.midea", "heat", hass.states.get("climate.midea").attributes)  # now by hand
    plant.calls.clear()
    await _run(plant, freezer, 10)
    assert plant.calls == []


# ------------------------------------------------------------------ the form of a room whose unit cannot heat
async def test_the_room_form_of_a_unit_that_cannot_heat_has_no_drying_tick_and_says_why(
    hass: HomeAssistant, freezer
) -> None:
    hass.config.language = "en"
    plant = await _plant(hass, ROOMS, units=[_unit("2")], states={"2": COOL}, options={"rooms": [
        {**_room("bath", "2"), CONF_ROOM_DRYING: True}, _room("living", "1"),
    ]})

    async def form(room: str):
        result = await _open(hass, plant.entry, "rooms")
        return await hass.config_entries.options.async_configure(result["flow_id"], {"room": room, "action": "edit"})

    result = await form("living")
    assert CONF_ROOM_DRYING in _fields(result) and result["description_placeholders"]["cannot_heat"] == ""
    result = await form("bath")
    fields = _fields(result)
    assert CONF_ROOM_HEAT_PUMP in fields and CONF_ROOM_HEAT_PUMP_UNIT in fields
    assert CONF_ROOM_DRYING not in fields and CONF_ROOM_DRYING_AUTO not in fields
    assert result["description_placeholders"]["cannot_heat"].strip().startswith("This unit cannot heat.")

    answer = {
        "name": "Bath", "temperature_sensor": "sensor.room_bath_temp", "served_by_midea": True,
        CONF_ROOM_HEAT_PUMP_UNIT: "2", "comfort_temp": 22.0, "setback_temp": 17.0,
        "schedule_weekday": "00:00-23:59", "schedule_weekend": "00:00-23:59",
    }
    done = await _submit(hass, result, answer)
    await hass.async_block_till_done()
    assert done["type"] == "create_entry", done
    room = next(r for r in plant.entry.options["rooms"] if r["key"] == "bath")
    assert room[CONF_ROOM_DRYING] is True and room["comfort_temp"] == 22.0

    # unticked, the room has no air conditioner and no drying goes with it
    done = await _submit(hass, await form("bath"), {**answer, "served_by_midea": False})
    await hass.async_block_till_done()
    assert done["type"] == "create_entry", done
    room = next(r for r in plant.entry.options["rooms"] if r["key"] == "bath")
    assert not room.get(CONF_ROOM_DRYING)


# ------------------------------------------------------------------ setup, and the text of the unit form
@pytest.mark.parametrize(("modes", "silent"), [(["off", "cool"], True), (["off", "heat"], False)])
async def test_setup_says_that_the_air_conditioner_cannot_heat(hass: HomeAssistant, modes, silent) -> None:
    hass.config.language = "en"
    _set_states(hass)
    _midea(hass, modes)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"system_type": "none"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"electricity_price": 0.3})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"midea_climate": "climate.midea"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "room", result
    line = result["description_placeholders"]["cannot_heat"].strip()
    assert line == ("The air conditioner cannot heat. Thriftherm will use it once cooling is available." if silent else "")


async def test_the_unit_form_names_the_room_form_only_while_it_asks_there(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    _midea(hass, ["off", "heat"])
    result = await _to_unit_form(hass, entry, "unit:1")
    assert result["description_placeholders"]["assigned"]
    _midea(hass, ["off", "cool"])
    result = await _to_unit_form(hass, entry, "unit:1")
    assert result["description_placeholders"]["assigned"] == ""


async def test_a_list_of_nothing_but_off_says_nothing_about_heating(hass: HomeAssistant, freezer) -> None:
    """An integration still loading may list "off" alone: neither unable to heat, nor what it showed last."""
    plant = await _plant(hass, ROOMS, states={"1": {**UNIT, "hvac_modes": ["off"]}})
    data = await _run(plant, freezer)
    unit = plant.coordinator.heat_pump_units[0]
    assert plant.coordinator.unit_can_heat(unit) and data["midea_command"].reason != "cannot_heat"
    assert unit.modes_seen != ("off",)
