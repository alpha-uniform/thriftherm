"""One list "Air conditioners" in the options: every indoor unit and every outdoor unit, the first included, with the
same fields (docs/PHASE14_HEAT_PUMP_GROUPS.md). The first ones are stored in the flat midea_* keys as ever."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import voluptuous as vol
from homeassistant.core import HomeAssistant

from custom_components.thriftherm import config_schema

from .test_config_flow import _fields, _open, _selector_options
from .test_heat_pump_units_form import GROUP_2, LAYOUT, UNIT_2, _submit, _to_unit_form
from .test_integration import _setup

COMPONENT = Path(config_schema.__file__).parent
UNIT_FIELDS = [
    "name", "climate", "group", "midea_room", "heat_pump_push_level", "midea_intake_temp", "midea_intake_rh",
    "midea_outlet_temp", "midea_airflow_curve", "midea_duct_factor",
]
GROUP_FIELDS = [
    "name", "midea_power", "heat_pump_cop_profile", "heat_pump_cop_correction_pct", "midea_min_outdoor_temp",
]
NO_UNIT = {"midea_climate": None}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


def _values(result) -> dict:
    """What the form shows: the default or the suggested value of each field."""
    shown = {}
    for marker in config_schema._markers(result["data_schema"]):
        description = marker.description or {}
        default = None if getattr(marker, "default", vol.UNDEFINED) is vol.UNDEFINED else marker.default()
        shown[str(marker)] = description.get("suggested_value", default)
    return shown


def _named(hass: HomeAssistant, name: str = "Wohnen") -> None:
    state = hass.states.get("climate.midea")
    hass.states.async_set("climate.midea", state.state, {**state.attributes, "friendly_name": name})


# ------------------------------------------------------------------ menu and list
@pytest.mark.parametrize("options", [{}, NO_UNIT])
async def test_the_menu_has_one_item_for_the_air_conditioners_always(hass: HomeAssistant, options) -> None:
    entry = await _setup(hass, options=options)
    menu = (await hass.config_entries.options.async_init(entry.entry_id))["menu_options"]
    assert "air_conditioners" in menu and "midea" not in menu and "heat_pump_units" not in menu
    assert ("midea_tuning" in menu) is (not options)
    if not options:
        assert menu[menu.index("air_conditioners") + 1] == "midea_tuning"


async def test_the_list_offers_every_unit_and_outdoor_unit_the_first_included(hass: HomeAssistant) -> None:
    entry = await _setup(hass, options=LAYOUT)
    _named(hass)
    result = await _open(hass, entry, "air_conditioners")
    assert result["step_id"] == "air_conditioners"
    assert _selector_options(result, "choice") == [
        {"value": "unit:1", "label": "Wohnen"},
        {"value": "unit:2", "label": "Gästezimmer"},
        {"value": "unit:3", "label": "Büro"},
        {"value": "group:1", "label": "Outdoor unit of Wohnen"},
        {"value": "group:2", "label": "Outdoor unit: Anbau"},
        {"value": "add-unit", "label": "+"},
        {"value": "add-group", "label": "+"},
    ]


async def test_the_first_ones_go_by_their_own_names_once_given(hass: HomeAssistant) -> None:
    hass.config.language = "de"
    entry = await _setup(hass, options={"midea_name": "Flur", "midea_group_name": "Balkon"})
    choices = _selector_options(await _open(hass, entry, "air_conditioners"), "choice")
    assert choices[:2] == [{"value": "unit:1", "label": "Flur"}, {"value": "group:1", "label": "Außengerät: Balkon"}]


async def test_without_a_name_and_a_state_the_first_is_its_entity(hass: HomeAssistant) -> None:
    hass.config.language = "de"
    entry = await _setup(hass, options={"midea_climate": "climate.gone"})
    choices = _selector_options(await _open(hass, entry, "air_conditioners"), "choice")
    assert choices[:2] == [
        {"value": "unit:1", "label": "climate.gone"}, {"value": "group:1", "label": "Außengerät von climate.gone"},
    ]


async def test_with_no_air_conditioner_the_list_offers_to_add_an_indoor_unit(hass: HomeAssistant) -> None:
    entry = await _setup(hass, options=NO_UNIT)
    result = await _open(hass, entry, "air_conditioners")
    assert _selector_options(result, "choice") == [{"value": "add-unit", "label": "+"}]


# ------------------------------------------------------------------ the indoor unit form
async def test_every_indoor_unit_has_the_same_fields(hass: HomeAssistant) -> None:
    entry = await _setup(hass, options=LAYOUT)
    further = await _to_unit_form(hass, entry, "unit:2")
    assert _fields(further) == UNIT_FIELDS
    first = await _to_unit_form(hass, entry, "unit:1")
    assert first["step_id"] == "heat_pump_unit"
    assert _fields(first) == [f for f in UNIT_FIELDS if f != "group"]  # fixed to the first outdoor unit


async def test_the_first_unit_shows_and_saves_the_flat_keys(hass: HomeAssistant) -> None:
    stored = {"midea_name": "Flur", "midea_room": "wohnzimmer", "midea_outlet_temp": "sensor.out", "midea_duct_factor": 0.8}
    entry = await _setup(hass, options=stored)
    result = await _to_unit_form(hass, entry, "unit:1")
    shown = _values(result)
    assert shown["name"] == "Flur" and shown["climate"] == "climate.midea" and shown["midea_room"] == "wohnzimmer"
    assert shown["midea_outlet_temp"] == "sensor.out" and shown["midea_duct_factor"] == 0.8
    result = await _submit(hass, result, {
        "climate": "climate.midea", "midea_intake_temp": "sensor.in", "midea_airflow_curve": "400:250,900:600",
        "midea_duct_factor": 0.7,
    })
    assert result["type"] == "create_entry", result.get("errors")
    await hass.async_block_till_done()
    assert {k: entry.options.get(k) for k in (
        "midea_name", "midea_climate", "midea_room", "midea_intake_temp", "midea_outlet_temp", "midea_airflow_curve",
        "midea_duct_factor",
    )} == {
        "midea_name": None, "midea_climate": "climate.midea", "midea_room": None, "midea_intake_temp": "sensor.in",
        "midea_outlet_temp": None, "midea_airflow_curve": "400:250,900:600", "midea_duct_factor": 0.7,
    }


async def test_editing_the_first_unit_leaves_the_outdoor_units_values(hass: HomeAssistant) -> None:
    stored = {"midea_power": "sensor.midea_power", "heat_pump_cop_correction_pct": 10, "midea_min_outdoor_temp": -12.0}
    entry = await _setup(hass, options=stored)
    result = await _to_unit_form(hass, entry, "unit:1")
    await _submit(hass, result, {"climate": "climate.midea"})
    await hass.async_block_till_done()
    assert {k: entry.runtime_data.config[k] for k in stored} == stored


async def test_a_further_unit_keeps_its_sensors_in_its_row(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    answer = {
        "name": "Büro", "climate": "climate.two", "group": "1", "midea_room": "wohnzimmer",
        "midea_intake_temp": "sensor.in", "midea_intake_rh": "sensor.rh", "midea_outlet_temp": "sensor.out",
        "midea_airflow_curve": "400:250,900:600", "midea_duct_factor": 0.9,
        "heat_pump_push_level": "strong",
    }
    result = await _to_unit_form(hass, entry, "add-unit")
    result = await _submit(hass, result, answer)
    assert result["type"] == "create_entry", result.get("errors")
    await hass.async_block_till_done()
    assert entry.options["heat_pump_units"] == [{"key": "2", **answer}]
    assert _values(await _to_unit_form(hass, entry, "unit:2")) == answer


@pytest.mark.parametrize("choice", ["unit:1", "unit:2"])
async def test_the_airflow_curve_of_every_unit_is_checked(hass: HomeAssistant, choice) -> None:
    entry = await _setup(hass, options={"heat_pump_units": [UNIT_2]})
    result = await _to_unit_form(hass, entry, choice)
    climate = "climate.midea" if choice == "unit:1" else "climate.two"
    answer = {"name": "X", "climate": climate, "midea_airflow_curve": "bad"}
    result = await _submit(hass, result, answer | ({"group": "1"} if choice == "unit:2" else {}))
    assert result["errors"] == {"midea_airflow_curve": "invalid_airflow_curve"}


@pytest.mark.parametrize(
    ("answer", "errors"),
    [
        ({"climate": "climate.two"}, {"climate": "unit_climate_used_twice"}),
        ({"climate": "climate.bath_trv"}, {"climate": "climate_is_heat_pump"}),
        ({"climate": "climate.midea", "name": "gästezimmer"}, {"name": "name_used_twice"}),
    ],
)
async def test_the_first_unit_is_checked_like_any_other(hass: HomeAssistant, answer, errors) -> None:
    entry = await _setup(hass, options={"heat_pump_units": [UNIT_2]})
    rooms = [
        {**r, "valve_entities": ["climate.bath_trv"]} if r["key"] == "badezimmer" else r for r in entry.runtime_data.config["rooms"]
    ]
    hass.config_entries.async_update_entry(entry, options={**entry.options, "rooms": rooms})
    await hass.async_block_till_done()
    result = await _to_unit_form(hass, entry, "unit:1")
    result = await _submit(hass, result, answer)
    assert result["errors"] == errors


async def test_a_further_unit_is_not_called_like_the_unnamed_first(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    _named(hass)
    result = await _to_unit_form(hass, entry, "add-unit")
    result = await _submit(hass, result, {"name": "wohnen", "climate": "climate.two", "group": "1"})
    assert result["errors"] == {"name": "name_used_twice"}


# ------------------------------------------------------------------ adding and deleting the first
async def test_the_first_indoor_unit_added_is_stored_in_the_flat_keys(hass: HomeAssistant) -> None:
    entry = await _setup(hass, options=NO_UNIT)
    result = await _to_unit_form(hass, entry, "add-unit")
    assert "group" not in _fields(result)
    result = await _submit(hass, result, {"name": "Flur", "climate": "climate.midea"})
    assert result["type"] == "create_entry", result.get("errors")
    await hass.async_block_till_done()
    assert entry.options["midea_climate"] == "climate.midea" and entry.options["midea_name"] == "Flur"
    assert not entry.options.get("heat_pump_units")
    result = await _to_unit_form(hass, entry, "group:1")
    assert result["step_id"] == "heat_pump_group"


async def test_the_first_unit_is_not_deleted_while_there_are_further_ones(hass: HomeAssistant) -> None:
    entry = await _setup(hass, options=LAYOUT)
    result = await _to_unit_form(hass, entry, "unit:1", "delete")
    assert result["step_id"] == "air_conditioners" and result["errors"] == {"choice": "first_unit_in_use"}
    assert entry.runtime_data.config["midea_climate"] == "climate.midea"


async def test_deleting_the_only_unit_clears_the_heat_pump_and_leaves_the_rooms(hass: HomeAssistant) -> None:
    stored = {
        "midea_name": "Flur", "midea_group_name": "Balkon", "midea_room": "wohnzimmer", "midea_outlet_temp": "sensor.out",
        "midea_intake_temp": "sensor.in", "midea_intake_rh": "sensor.rh", "midea_airflow_curve": "400:250,900:600",
        "midea_duct_factor": 0.8, "heat_pump_cop_correction_pct": 10, "midea_min_outdoor_temp": -12.0,
    }
    entry = await _setup(hass, options=stored)
    rooms = entry.runtime_data.config["rooms"]
    result = await _to_unit_form(hass, entry, "unit:1", "delete")
    assert result["type"] == "create_entry", result.get("errors")
    await hass.async_block_till_done()
    for key in (
        "midea_name", "midea_group_name", "midea_climate", "midea_power", "midea_room", "midea_intake_temp",
        "midea_intake_rh", "midea_outlet_temp", "midea_airflow_curve",
    ):
        assert entry.options[key] is None, key
    assert entry.options["midea_duct_factor"] == 1.0 and entry.options["heat_pump_cop_correction_pct"] == 0
    assert entry.options["midea_min_outdoor_temp"] == config_schema.DEFAULT_HEAT_PUMP_MIN_OUTDOOR_TEMP
    # its rooms are heated by the radiators again, as after deleting any other indoor unit
    assert [r["key"] for r in entry.options["rooms"]] == [r["key"] for r in rooms]
    assert not any(r.get("served_by_midea") or r.get("bathroom_drying_mode") for r in entry.options["rooms"])
    assert entry.runtime_data.has_heat_pump is False


async def test_the_first_outdoor_unit_is_not_deleted_while_it_has_its_unit(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    result = await _to_unit_form(hass, entry, "group:1", "delete")
    assert result["errors"] == {"choice": "first_group_in_use"}


async def test_deleting_a_room_clears_it_from_every_unit_standing_there(hass: HomeAssistant) -> None:
    unit = {**UNIT_2, "midea_room": "wohnzimmer"}
    entry = await _setup(hass, options={"heat_pump_units": [unit], "midea_room": "badezimmer"})
    result = await _open(hass, entry, "rooms")
    await hass.config_entries.options.async_configure(result["flow_id"], {"room": "wohnzimmer", "action": "delete"})
    await hass.async_block_till_done()
    assert entry.options["heat_pump_units"] == [UNIT_2] and entry.options.get("midea_room", "badezimmer") == "badezimmer"


# ------------------------------------------------------------------ the outdoor unit form
async def test_every_outdoor_unit_has_the_same_fields(hass: HomeAssistant) -> None:
    entry = await _setup(hass, options=LAYOUT)
    for choice in ("group:1", "group:2"):
        result = await _to_unit_form(hass, entry, choice)
        assert result["step_id"] == "heat_pump_group" and _fields(result) == GROUP_FIELDS, choice


async def test_the_first_outdoor_unit_shows_and_saves_the_flat_keys(hass: HomeAssistant) -> None:
    entry = await _setup(hass, options={"midea_min_outdoor_temp": -12.0, "midea_power": "sensor.midea_power"})
    result = await _to_unit_form(hass, entry, "group:1")
    shown = _values(result)
    assert shown["name"] is None and shown["midea_power"] == "sensor.midea_power" and shown["midea_min_outdoor_temp"] == -12.0
    answer = {"name": "Balkon", "heat_pump_cop_profile": "none", "heat_pump_cop_correction_pct": -15,
              "midea_min_outdoor_temp": -7.0}
    result = await _submit(hass, result, answer)
    assert result["type"] == "create_entry", result.get("errors")
    await hass.async_block_till_done()
    assert entry.options["midea_group_name"] == "Balkon" and entry.options["midea_power"] is None
    assert entry.options["heat_pump_cop_correction_pct"] == -15 and entry.options["midea_min_outdoor_temp"] == -7.0
    assert entry.runtime_data.config["midea_climate"] == "climate.midea"


@pytest.mark.parametrize(("choice", "meter"), [("group:1", "sensor.second"), ("group:2", "sensor.midea_power")])
async def test_a_meter_is_given_to_one_outdoor_unit_only(hass: HomeAssistant, choice, meter) -> None:
    group = {**GROUP_2, "midea_power": "sensor.second"}
    entry = await _setup(hass, options={"heat_pump_groups": [group], "midea_power": "sensor.midea_power"})
    result = await _to_unit_form(hass, entry, choice)
    answer = {"name": "Neu", "midea_power": meter, "heat_pump_cop_profile": "none", "heat_pump_cop_correction_pct": 0,
              "midea_min_outdoor_temp": -7.0}
    result = await _submit(hass, result, answer)
    assert result["errors"] == {"midea_power": "meter_used_twice"}


@pytest.mark.parametrize(("choice", "name"), [("group:1", "anbau"), ("group:2", "balkon")])
async def test_outdoor_units_have_names_of_their_own(hass: HomeAssistant, choice, name) -> None:
    entry = await _setup(hass, options={"heat_pump_groups": [GROUP_2], "midea_group_name": "Balkon"})
    result = await _to_unit_form(hass, entry, choice)
    answer = {"name": name, "heat_pump_cop_profile": "none", "heat_pump_cop_correction_pct": 0, "midea_min_outdoor_temp": -7.0}
    result = await _submit(hass, result, answer)
    assert result["errors"] == {"name": "name_used_twice"}


async def test_the_least_outdoor_temperature_is_no_field_of_the_fine_tuning(hass: HomeAssistant) -> None:
    entry = await _setup(hass, options={"midea_min_outdoor_temp": -12.0})
    result = await _open(hass, entry, "midea_tuning")
    assert "midea_min_outdoor_temp" not in _fields(result)
    await _submit(hass, result, {"switching": {}, "drying": {}, "cop": {}, "icing": {}})
    await hass.async_block_till_done()
    assert entry.options["midea_min_outdoor_temp"] == -12.0


# ------------------------------------------------------------------ names elsewhere
async def test_the_given_names_are_used_beside_further_units(hass: HomeAssistant) -> None:
    entry = await _setup(hass, options={"heat_pump_units": [UNIT_2], "midea_name": "Flur", "midea_group_name": "Balkon"})
    coordinator = entry.runtime_data
    coordinator.refresh_unit_names()
    assert coordinator.heat_pump_units[0].display_name == "Flur"
    assert coordinator.heat_pump_groups[0].display_name == "Balkon"


async def test_the_room_form_labels_the_units_by_name(hass: HomeAssistant) -> None:
    entry = await _setup(hass, options={"heat_pump_units": [UNIT_2], "midea_name": "Flur"})
    result = await _open(hass, entry, "rooms")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"room": "badezimmer", "action": "edit"})
    from homeassistant.data_entry_flow import section

    block = next(v for m, v in result["data_schema"].schema.items() if isinstance(v, section))
    marker = next(m for m in block.schema.schema if str(m) == "heat_pump_unit")
    assert block.schema.schema[marker].config["options"] == [
        {"value": "1", "label": "Flur"}, {"value": "2", "label": "Gästezimmer"},
    ]


# ------------------------------------------------------------------ wording
@pytest.mark.parametrize(
    ("name", "menu", "tuning", "refused"),
    [
        ("strings.json", "Air conditioners", "Air conditioners: fine tuning", "Delete the further indoor units first"),
        ("translations/en.json", "Air conditioners", "Air conditioners: fine tuning", "Delete the further indoor units first"),
        ("translations/de.json", "Klimageräte", "Klimageräte: Feineinstellung", "Lösche zuerst die weiteren Innengeräte"),
    ],
)
def test_the_forms_and_menus_speak_of_air_conditioners(name, menu, tuning, refused) -> None:
    data = json.loads((COMPONENT / name).read_text(encoding="utf-8"))
    options = data["options"]
    items = options["step"]["init"]["menu_options"]
    assert items["air_conditioners"] == menu and items["midea_tuning"] == tuning
    assert "midea" not in options["step"] and "heat_pump_units" not in options["step"]
    assert options["step"]["air_conditioners"]["title"] == menu
    assert options["error"]["first_unit_in_use"] == refused and options["error"]["meter_used_twice"]
    for step, schema in (
        ("heat_pump_unit", config_schema.schema_heat_pump_unit({}, [], [{"value": "r", "label": "R"}])),
        ("heat_pump_group", config_schema.schema_heat_pump_group({})),
    ):
        assert list(options["step"][step]["data"]) == [str(m) for m in schema.schema], step
    forms = json.dumps([data["config"], options, data["selector"]], ensure_ascii=False)
    for device in ("Wärmepumpe", "heat pump", "Heat pump"):
        assert device not in forms, device


async def test_the_diagnostics_name_the_first_outdoor_unit_as_given(hass: HomeAssistant) -> None:
    from custom_components.thriftherm.diagnostics import async_get_config_entry_diagnostics

    entry = await _setup(hass, options={"heat_pump_units": [UNIT_2], "midea_name": "Flur", "midea_group_name": "Balkon"})
    layout = (await async_get_config_entry_diagnostics(hass, entry))["heat_pump_layout"]
    assert layout["groups"][0]["name"] == "Balkon" and layout["units"][0]["name"] == "Flur"


async def test_a_stored_wrapper_in_front_of_a_room_thermostat_is_still_saved(hass: HomeAssistant, monkeypatch) -> None:
    """The first heat pump's form before the one list did not look at what its climate entity drives: a stored
    configuration it took is saved again as it is. A newly chosen wrapper like that is refused."""
    from custom_components.thriftherm import config_flow

    monkeypatch.setattr(config_flow, "driven_by", lambda _hass, climate: ("climate.bath_trv",)
                        if climate in ("climate.midea", "climate.wrapper") else ())
    entry = await _setup(hass)
    rooms = [
        {**r, "climate_entity": "climate.bath_trv"} if r["key"] == "badezimmer" else r
        for r in entry.runtime_data.config["rooms"]
    ]
    hass.config_entries.async_update_entry(entry, options={**entry.options, "rooms": rooms})
    await hass.async_block_till_done()
    result = await _to_unit_form(hass, entry, "unit:1")
    refused = await _submit(hass, result, {"climate": "climate.wrapper"})
    assert refused["errors"] == {"climate": "climate_is_heat_pump"}
    result = await _submit(hass, refused, {"climate": "climate.midea"})
    assert result["type"] == "create_entry", result.get("errors")
