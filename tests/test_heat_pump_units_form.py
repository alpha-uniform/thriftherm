"""The forms for further air conditioners: indoor units and outdoor units (docs/PHASE14_HEAT_PUMP_GROUPS.md, #12)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import voluptuous as vol
from homeassistant.core import HomeAssistant

from custom_components.thriftherm import config_schema, const, texts

from .test_config_flow import _fields, _open, _selector_options, _submit_bathroom
from .test_integration import _answer, _setup


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture(autouse=True)
def cooling_shown(monkeypatch):
    monkeypatch.setattr(const, "COOLING_PREVIEW", True)


COMPONENT = Path(config_schema.__file__).parent
UNIT_2 = {"key": "2", "name": "Gästezimmer", "climate": "climate.two", "group": "1"}
UNIT_3 = {"key": "3", "name": "Büro", "climate": "climate.three", "group": "2"}
GROUP_2 = {
    "key": "2", "name": "Anbau", "heat_pump_cop_profile": "none", "heat_pump_cop_correction_pct": 5,
    "midea_min_outdoor_temp": -8.0,
}
LAYOUT = {"heat_pump_units": [UNIT_2, UNIT_3], "heat_pump_groups": [GROUP_2]}


async def _submit(hass, result, answer):
    return await hass.config_entries.options.async_configure(result["flow_id"], _answer(result, answer))


async def _to_unit_form(hass, entry, choice: str, action: str = "edit"):
    result = await _open(hass, entry, "air_conditioners")
    return await hass.config_entries.options.async_configure(result["flow_id"], {"choice": choice, "action": action})


# ------------------------------------------------------------------ the indoor unit form
async def test_the_unit_form_offers_the_outdoor_units_by_name(hass: HomeAssistant) -> None:
    entry = await _setup(hass, options=LAYOUT)
    result = await _to_unit_form(hass, entry, "add-unit")
    assert result["step_id"] == "heat_pump_unit"
    assert _selector_options(result, "group") == [
        {"value": "1", "label": "Outdoor unit of midea"},
        {"value": "2", "label": "Anbau"},
    ]


async def test_a_new_unit_takes_the_lowest_free_key_never_the_first(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    result = await _to_unit_form(hass, entry, "add-unit")
    result = await _submit(hass, result, {"name": "Gäste", "climate": "climate.two", "group": "1"})
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert entry.options["heat_pump_units"] == [
        {"key": "2", "name": "Gäste", "climate": "climate.two", "group": "1", "midea_duct_factor": 1.0,
         "heat_pump_push_level": "normal"}
    ]
    result = await _to_unit_form(hass, entry, "add-unit")
    result = await _submit(hass, result, {"name": "Büro", "climate": "climate.three", "group": "1"})
    await hass.async_block_till_done()
    assert [u["key"] for u in entry.options["heat_pump_units"]] == ["2", "3"]


async def test_a_key_freed_by_a_deletion_is_used_again(hass: HomeAssistant) -> None:
    entry = await _setup(hass, options=LAYOUT)
    await _to_unit_form(hass, entry, "unit:2", "delete")
    await hass.async_block_till_done()
    result = await _to_unit_form(hass, entry, "add-unit")
    await _submit(hass, result, {"name": "Neu", "climate": "climate.new", "group": "1"})
    await hass.async_block_till_done()
    assert sorted(u["key"] for u in entry.options["heat_pump_units"]) == ["2", "3"]


async def test_editing_a_unit_keeps_its_key_and_shows_its_values(hass: HomeAssistant) -> None:
    entry = await _setup(hass, options=LAYOUT)
    result = await _to_unit_form(hass, entry, "unit:3")
    shown = {str(m): m.default() for m in result["data_schema"].schema if m.default is not vol.UNDEFINED}
    assert shown["name"] == "Büro" and shown["group"] == "2"
    result = await _submit(hass, result, {"name": "Büro oben", "climate": "climate.three", "group": "1"})
    await hass.async_block_till_done()
    assert entry.options["heat_pump_units"][1] == {
        "key": "3", "name": "Büro oben", "climate": "climate.three", "group": "1", "midea_duct_factor": 1.0, "heat_pump_push_level": "normal",
    }


@pytest.mark.parametrize(
    ("answer", "errors"),
    [
        ({"name": "X", "climate": "climate.midea", "group": "1"}, {"climate": "unit_climate_used_twice"}),
        ({"name": "X", "climate": "climate.two", "group": "1"}, {"climate": "unit_climate_used_twice"}),
        ({"name": "X", "climate": "climate.bath_trv", "group": "1"}, {"climate": "climate_is_heat_pump"}),
        ({"name": "X", "climate": "climate.bath_valve", "group": "1"}, {"climate": "climate_is_heat_pump"}),
        ({"name": "  ", "climate": "climate.fresh", "group": "1"}, {"name": "name_required"}),
    ],
)
async def test_a_unit_that_is_something_else_already_or_has_no_name_is_refused(hass: HomeAssistant, answer, errors) -> None:
    entry = await _setup(hass, options={"heat_pump_units": [UNIT_2]})
    await _submit_bathroom(hass, entry, thermostat_or_valves=["climate.bath_trv"])  # the bathroom's thermostat
    result = await _to_unit_form(hass, entry, "add-unit")
    if answer["climate"] == "climate.bath_valve":
        entry_rooms = [{**r, "valve_entities": ["climate.bath_valve"], "climate_entity": None} if r["key"] == "badezimmer" else r
                       for r in entry.options["rooms"]]
        hass.config_entries.async_update_entry(entry, options={**entry.options, "rooms": entry_rooms})
    result = await _submit(hass, result, answer)
    assert result["errors"] == errors


async def test_editing_a_unit_does_not_refuse_its_own_climate(hass: HomeAssistant) -> None:
    entry = await _setup(hass, options=LAYOUT)
    result = await _to_unit_form(hass, entry, "unit:2")
    result = await _submit(hass, result, {"name": "Gästezimmer", "climate": "climate.two", "group": "1"})
    assert result["type"] == "create_entry"


# ------------------------------------------------------------------ the outdoor unit form
async def test_the_group_form_takes_the_first_groups_least_temperature(hass: HomeAssistant) -> None:
    entry = await _setup(hass, options={"midea_min_outdoor_temp": -12.0})
    result = await _to_unit_form(hass, entry, "add-group")
    assert result["step_id"] == "heat_pump_group"
    marker = next(m for m in result["data_schema"].schema if str(m) == "midea_min_outdoor_temp")
    assert marker.default() == -12.0
    schema = result["data_schema"].schema
    correction = schema[next(m for m in schema if str(m) == "heat_pump_cop_correction_pct")]
    assert (correction.config["min"], correction.config["max"], correction.config["step"]) == (-40, 40, 5)
    assert _selector_options(result, "heat_pump_cop_profile") == _selector_options(
        await _to_unit_form(hass, entry, "group:1"), "heat_pump_cop_profile"
    )


async def test_a_new_group_is_stored_with_the_lowest_free_key(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    result = await _to_unit_form(hass, entry, "add-group")
    answer = {"name": "Anbau", "heat_pump_cop_profile": "none", "heat_pump_cop_correction_pct": -10,
              "midea_min_outdoor_temp": -7.0}
    result = await _submit(hass, result, answer)
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert entry.options["heat_pump_groups"] == [{"key": "2", **answer}]


async def test_a_group_needs_a_name(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    result = await _to_unit_form(hass, entry, "add-group")
    answer = {"name": " ", "heat_pump_cop_profile": "none", "heat_pump_cop_correction_pct": 0, "midea_min_outdoor_temp": -7.0}
    result = await _submit(hass, result, answer)
    assert result["errors"] == {"name": "name_required"}


async def test_editing_a_group_keeps_its_key(hass: HomeAssistant) -> None:
    entry = await _setup(hass, options=LAYOUT)
    result = await _to_unit_form(hass, entry, "group:2")
    answer = {"name": "Neubau", "heat_pump_cop_profile": "none", "heat_pump_cop_correction_pct": 10,
              "midea_min_outdoor_temp": -6.0}
    await _submit(hass, result, answer)
    await hass.async_block_till_done()
    assert entry.options["heat_pump_groups"] == [{"key": "2", **answer}]


# ------------------------------------------------------------------ deleting
async def test_deleting_a_unit_hands_its_rooms_back_to_the_radiators(hass: HomeAssistant) -> None:
    entry = await _setup(hass, options=LAYOUT)
    rooms = [
        {**r, "served_by_midea": True, "heat_pump_unit": "2" if r["key"] == "badezimmer" else "3"}
        for r in entry.options["rooms"]
    ]
    hass.config_entries.async_update_entry(entry, options={**entry.options, "rooms": rooms})
    result = await _to_unit_form(hass, entry, "unit:2", "delete")
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert [u["key"] for u in entry.options["heat_pump_units"]] == ["3"]
    bath = next(r for r in entry.options["rooms"] if r["key"] == "badezimmer")
    living = next(r for r in entry.options["rooms"] if r["key"] == "wohnzimmer")
    assert bath["served_by_midea"] is False and "heat_pump_unit" not in bath
    assert living["served_by_midea"] is True and living["heat_pump_unit"] == "3"


async def test_a_group_with_a_unit_in_it_is_not_deleted(hass: HomeAssistant) -> None:
    entry = await _setup(hass, options=LAYOUT)
    result = await _to_unit_form(hass, entry, "group:2", "delete")
    assert result["type"] == "form" and result["step_id"] == "air_conditioners"
    assert result["errors"] == {"choice": "group_in_use"}
    assert entry.options["heat_pump_groups"] == [GROUP_2]


async def test_a_group_without_units_is_deleted(hass: HomeAssistant) -> None:
    entry = await _setup(hass, options={"heat_pump_units": [UNIT_2], "heat_pump_groups": [GROUP_2]})
    result = await _to_unit_form(hass, entry, "group:2", "delete")
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert entry.options["heat_pump_groups"] == [] and len(entry.options["heat_pump_units"]) == 1


# ------------------------------------------------------------------ the room form
def test_the_room_form_is_as_ever_without_further_units() -> None:
    assert _heat_pump_section(config_schema.schema_room({}, allow_add_another=False)) == [
        "served_by_midea", "bathroom_drying_mode", "bathroom_drying_automatic", "cooling_schedule_entity",
    ]


def _heat_pump_section(schema) -> list[str]:
    from homeassistant.data_entry_flow import section

    return next(
        [str(m) for m in value.schema.schema]
        for marker, value in schema.schema.items()
        if str(marker) == "heat_pump" and isinstance(value, section)
    )


async def test_the_room_form_offers_the_indoor_unit_only_with_further_units(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    result = await _open(hass, entry, "rooms")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"room": "badezimmer", "action": "edit"})
    assert "heat_pump_unit" not in _fields(result)
    entry = await _setup_again(hass, LAYOUT)
    result = await _open(hass, entry, "rooms")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"room": "badezimmer", "action": "edit"})
    fields = _fields(result)
    assert fields[fields.index("served_by_midea") + 1] == "heat_pump_unit"
    assert _heat_pump_choices(result) == [
        {"value": "1", "label": "midea"}, {"value": "2", "label": "Gästezimmer"}, {"value": "3", "label": "Büro"},
    ]


async def _setup_again(hass: HomeAssistant, options: dict):
    for entry in hass.config_entries.async_entries("thriftherm"):
        await hass.config_entries.async_remove(entry.entry_id)
    return await _setup(hass, options=options)


def _heat_pump_choices(result) -> list:
    from homeassistant.data_entry_flow import section

    block = next(v for m, v in result["data_schema"].schema.items() if isinstance(v, section))
    marker = next(m for m in block.schema.schema if str(m) == "heat_pump_unit")
    return list(block.schema.schema[marker].config["options"])


async def test_the_chosen_indoor_unit_is_stored_only_for_a_room_the_heat_pump_serves(hass: HomeAssistant) -> None:
    entry = await _setup(hass, options=LAYOUT)
    result = await _submit_bathroom(hass, entry, heat_pump_unit="3")
    assert result["type"] == "create_entry", result.get("errors")
    await hass.async_block_till_done()
    bath = next(r for r in entry.options["rooms"] if r["key"] == "badezimmer")
    assert bath["heat_pump_unit"] == "3" and bath["served_by_midea"] is True
    result = await _submit_bathroom(hass, entry, served_by_midea=False, heat_pump_unit="3")
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    bath = next(r for r in entry.options["rooms"] if r["key"] == "badezimmer")
    assert bath["served_by_midea"] is False and "heat_pump_unit" not in bath


async def test_the_indoor_unit_of_a_room_defaults_to_the_first(hass: HomeAssistant) -> None:
    entry = await _setup(hass, options=LAYOUT)
    result = await _open(hass, entry, "rooms")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"room": "badezimmer", "action": "edit"})
    from homeassistant.data_entry_flow import section

    block = next(v for m, v in result["data_schema"].schema.items() if isinstance(v, section))
    marker = next(m for m in block.schema.schema if str(m) == "heat_pump_unit")
    assert marker.default() == "1"


@pytest.mark.parametrize("thermostat", ["climate.two", "climate.three"])
async def test_a_room_thermostat_that_is_a_further_air_conditioner_is_refused(hass: HomeAssistant, thermostat) -> None:
    entry = await _setup(hass, options=LAYOUT)
    result = await _submit_bathroom(hass, entry, thermostat_or_valves=[thermostat])
    assert result["errors"] == {"thermostat_or_valves": "climate_is_heat_pump"}


def test_validate_room_knows_the_further_climates() -> None:
    room = {"name": "X", "temperature_sensor": "sensor.x", "climate_entity": "climate.two",
            "comfort_temp": 20.0, "setback_temp": 16.0}
    assert config_schema.validate_room(room, heat_pump_climates=("climate.two",)) == {"climate_entity": "climate_is_heat_pump"}
    assert config_schema.validate_room(room) == {}
    valves = {**room, "climate_entity": None, "valve_entities": ["climate.two"]}
    assert config_schema.validate_room(valves, heat_pump_climates=("climate.two",)) == {"valve_entities": "climate_is_heat_pump"}


# ------------------------------------------------------------------ wording
def test_the_new_keys_and_labels_exist_in_every_language() -> None:
    for name in ("strings.json", "translations/en.json", "translations/de.json"):
        data = json.loads((COMPONENT / name).read_text(encoding="utf-8"))
        steps = data["options"]["step"]
        assert list(steps["air_conditioners"]["data"]) == ["choice", "action"]
        assert steps["air_conditioners"]["title"] and len(steps["air_conditioners"]["description"]) > 100
        for step in ("heat_pump_unit", "heat_pump_group"):
            assert steps[step]["title"] and all(steps[step]["data"].values())
        for key in ("name_required", "unit_climate_used_twice", "group_in_use", "climate_is_heat_pump"):
            assert data["options"]["error"][key], (name, key)
        assert set(data["selector"]["heat_pump_unit_choice"]["options"]) == {"add-unit", "add-group"}
        room = steps["room"]["sections"]["heat_pump"]["data"]
        assert list(room)[:2] == ["served_by_midea", "heat_pump_unit"], name
        assert all(room.values())


def test_the_unit_labels_come_in_both_languages() -> None:
    assert texts.heat_pump_form_label("first_group", "de", name="Flur") == "Außengerät von Flur"
    assert texts.heat_pump_form_label("first_group", "en", name="Flur") == "Outdoor unit of Flur"
    assert texts.heat_pump_form_label("group", "de", name="Anbau") == "Außengerät: Anbau"
    assert texts.heat_pump_form_label("group", "en", name="Anbau") == "Outdoor unit: Anbau"
    assert texts.heat_pump_form_label("group", "fr", name="Anbau") == "Outdoor unit: Anbau"


# ------------------------------------------------------------------ review of step 4 (damaged rows, deletions, doubles)
async def test_a_row_without_a_key_does_not_break_the_forms(hass: HomeAssistant) -> None:
    entry = await _setup(hass, options={"heat_pump_units": [{"name": "x"}, UNIT_2], "heat_pump_groups": [{"name": "y"}]})
    result = await _open(hass, entry, "air_conditioners")
    assert [o["value"] for o in _selector_options(result, "choice")] == ["unit:1", "unit:2", "group:1", "add-unit", "add-group"]
    result = await _open(hass, entry, "rooms")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"room": "badezimmer", "action": "edit"})
    assert result["step_id"] == "room"


async def test_a_row_without_a_key_does_not_switch_the_room_form_to_the_unit_variant(hass: HomeAssistant) -> None:
    entry = await _setup(hass, options={"heat_pump_units": [{"name": "x"}]})
    result = await _open(hass, entry, "rooms")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"room": "badezimmer", "action": "edit"})
    assert "heat_pump_unit" not in _fields(result)


async def test_deleting_a_unit_also_ends_the_drying_of_its_rooms(hass: HomeAssistant) -> None:
    entry = await _setup(hass, options=LAYOUT)
    rooms = [
        {**r, "served_by_midea": True, "heat_pump_unit": "2", "bathroom_drying_mode": True, "bathroom_drying_automatic": True}
        if r["key"] == "badezimmer" else r
        for r in entry.options["rooms"]
    ]
    hass.config_entries.async_update_entry(entry, options={**entry.options, "rooms": rooms})
    result = await _to_unit_form(hass, entry, "unit:2", "delete")
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    bath = next(r for r in entry.options["rooms"] if r["key"] == "badezimmer")
    assert bath["served_by_midea"] is False
    assert not bath.get("bathroom_drying_mode") and "bathroom_drying_automatic" not in bath


@pytest.mark.parametrize("climate", ["climate.midea", "climate.two", "climate.bath_valve", "climate.bath_trv"])
def test_a_new_unit_whose_climate_drives_something_else_is_refused(climate) -> None:
    rooms = [{"climate_entity": "climate.bath_trv", "valve_entities": ["climate.bath_valve"]}]
    others = [{"key": "2", "climate": "climate.two"}]
    errors = config_schema.validate_heat_pump_unit(
        {"name": "X", "climate": "climate.better", "group": "1"}, "climate.midea", others, rooms,
        lambda entity: (climate,) if entity == "climate.better" else (),
    )
    assert errors == {"climate": "climate_is_heat_pump"}


@pytest.mark.parametrize("answer", [{"name": " gästezimmer "}, {"name": "Büro"}])
async def test_a_second_unit_with_a_name_taken_is_refused(hass: HomeAssistant, answer) -> None:
    entry = await _setup(hass, options=LAYOUT)
    result = await _to_unit_form(hass, entry, "add-unit")
    result = await _submit(hass, result, {**answer, "climate": "climate.fresh", "group": "1"})
    assert result["errors"] == {"name": "name_used_twice"}


async def test_a_second_group_with_a_name_taken_is_refused(hass: HomeAssistant) -> None:
    entry = await _setup(hass, options=LAYOUT)
    result = await _to_unit_form(hass, entry, "add-group")
    result = await _submit(hass, result, {"name": "anbau", "heat_pump_cop_profile": "none", "heat_pump_cop_correction_pct": 0,
                                          "midea_min_outdoor_temp": -8.0})
    assert result["errors"] == {"name": "name_used_twice"}


async def test_a_unit_may_keep_its_own_name_when_edited(hass: HomeAssistant) -> None:
    entry = await _setup(hass, options=LAYOUT)
    result = await _to_unit_form(hass, entry, "unit:2")
    result = await _submit(hass, result, {"name": "Gästezimmer", "climate": "climate.two", "group": "1"})
    assert result["type"] == "create_entry"
