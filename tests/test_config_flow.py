"""Config and options flow: which fields each step shows and what it stores.

These pin today's behaviour so the flow code can be simplified without the
stored options drifting: a key that a step forgets to clear, or a default
that changes, would silently alter the running configuration.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
import voluptuous as vol
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt as dt_util

from custom_components.thriftherm import config_schema, const
from custom_components.thriftherm.const import DOMAIN

from .test_ebusd_detect import _add, _boiler, _gas_volume, _rename
from .test_integration import _answer, _entry_data, _set_states, _setup


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture(autouse=True)
def cooling_shown(monkeypatch):
    """The forms are tested complete, the cooling section included; test_cooling_preview.py covers it hidden."""
    monkeypatch.setattr(const, "COOLING_PREVIEW", True)


BOILER_FIELDS = [
    "boiler_flow_temp", "boiler_return_temp", "boiler_pump_state", "boiler_pump_running", "boiler_state_number",
    "boiler_hwc_mode", "boiler_flame", "boiler_signal", "boiler_circulation_l_h", "gas_volume", "gas_flow",
    "boiler_nominal_input_kw", "boiler_pump_power_w", "boiler_ebus_circuit",
    "boiler_flow_setpoint_entity", "boiler_heating_enable_entity", "boiler_repeat_flow",
    "boiler_curve_flow_at_minus10", "boiler_curve_flow_at_plus15", "boiler_flow_min", "boiler_flow_max",
    "boiler_heat_up_rate_k_h", "boiler_makes_hot_water", "boiler_hot_water_standby",
    "boiler_hot_water_schedule", "boiler_hot_water_temp", "boiler_legionella_day", "boiler_legionella_time",
    "boiler_cylinder_temp", "boiler_condensing",
    "boiler_spread_min_room_share",
    "boiler_allow_active_control",
]
OUTDOOR_FIELDS = ["outdoor_temp_sensors", "outdoor_rh_sensor", "weather_entity"]
# in the order of the form; the sections' fields follow where their heading stands
PARAMETER_DEFAULTS = {
    "override_default_min": 120.0, "boost_duration_min": 45.0, "away_temp": 15.0, "away_return_persons": None,
    "frost_protection_temp": 7.0,
    "window_grace_s": 90.0, "window_valve_action": "off", "preheat_margin_min": 20.0,
    "default_heat_rate_radiator_k_h": 0.8,
    "room_allow_active_control": False, "room_echo_filter": True,
    "tolerance_below_k": 0.3, "tolerance_above_k": -0.1,
    "demand_full_delta_k": 2.0, "trend_weight_h": 0.5, "internal_gain_threshold_w": 150.0,
    "internal_gain_factor_per_w": 0.001, "sensor_max_age_min": 720.0, "room_sensors_report_on_change": False,
    "away_dewpoint_margin_k": 3.0,
}
PARAMETER_SECTIONS = {
    "windows_preheat": ["window_grace_s", "window_valve_action", "preheat_margin_min", "default_heat_rate_radiator_k_h"],
    "release": ["room_allow_active_control", "room_echo_filter"],
    "expert": [
        "tolerance_below_k", "tolerance_above_k",
        "demand_full_delta_k", "trend_weight_h", "internal_gain_threshold_w", "internal_gain_factor_per_w",
        "sensor_max_age_min", "room_sensors_report_on_change", "away_dewpoint_margin_k",
    ],
}
TUNING_DEFAULTS = {
    "midea_allow_active_control": False, "default_heat_rate_midea_k_h": 0.5,
    "heat_pump_shortfall": "boiler_helps", "heat_pump_fan_stage": "auto",
    "heat_pump_off_by_forecast": False, "heat_pump_rest_draw_w": None,
    "break_even_margin_on": 0.1, "break_even_margin_off": 0.05, "midea_min_run_min": 20.0, "midea_min_off_min": 10.0,
    "midea_fan_run_on_min": 15.0, "midea_learning_runs": True,
    "heat_pump_cooling_allowed": False, "cool_away_temp": 29.0, "cool_floor_temp": 20.0, "heat_pump_cool_shortfall": "lift",
    "heat_pump_cool_fan_stage": "auto",
    "cooling_cheap_power_entity": None, "cooling_cheap_power_k": 1.0, "cooling_season_from_c": 18.0,
    "heating_season_from_c": 14.0, "cooling_season_veto_c": 12.0,
    "drying_target_temp": 22.0, "drying_abs_humidity_rise_g_m3": 2.5, "drying_max_min": 60.0,
    "cop_warmup_s": 600.0, "cop_min_power_w": 150.0, "cop_min_delta_t_k": 3.0, "cop_min_samples": 12.0,
    "cop_settle_max_k_per_min": 0.5, "cop_outlet_max_age_min": 60.0, "cop_intake_max_age_min": 180.0,
    "icing_block_min": 120.0, "defrost_coil_rise_k": 5.0, "defrost_max_cycles_90min": 3.0, "icing_coil_depression_k": 8.0,
}
TUNING_SECTIONS = ["switching", "cooling", "drying", "cop", "icing"]
ROOM_CHOICES = [{"value": "badezimmer", "label": "Badezimmer"}, {"value": "wohnzimmer", "label": "Wohnzimmer"}]


def _fields(result) -> list[str]:
    """The fields of a form in its order; those of a section stand where its heading does."""
    return [str(marker) for marker in config_schema._markers(result["data_schema"])]


def _headings(result) -> dict[str, bool]:
    """The sections of a form, and whether each one starts folded."""
    from homeassistant.data_entry_flow import section

    return {
        str(marker): value.options["collapsed"]
        for marker, value in result["data_schema"].schema.items()
        if isinstance(value, section)
    }


def _selector_options(result, field: str) -> list:
    marker = next(m for m in result["data_schema"].schema if str(m) == field)
    return list(result["data_schema"].schema[marker].config["options"])


async def _open(hass: HomeAssistant, entry, step: str):
    result = await hass.config_entries.options.async_init(entry.entry_id)
    return await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": step})


async def _first(hass: HomeAssistant, entry, kind: str):
    """The form of the first indoor unit (`unit`) or the first outdoor unit (`group`)."""
    result = await _open(hass, entry, "air_conditioners")
    return await hass.config_entries.options.async_configure(result["flow_id"], {"choice": f"{kind}:1", "action": "edit"})


# ------------------------------------------------------------------ field groups
def test_step_keys_are_exactly_the_fields_they_clear():
    """merge_step clears every key of the group that the form left empty; the groups must not drift."""
    assert config_schema.SYSTEM_KEYS == ("system_type",)
    assert config_schema.PRICE_KEYS == (
        "electricity_price", "electricity_price_entity", "gas_price", "gas_price_entity", "boiler_efficiency",
        "boiler_efficiency_by_return",
        "gas_calorific_value_kwh_m3", "gas_z_factor", "heat_price", "heat_consumption_share_pct", "heat_ownership_share_pct",
    )
    assert config_schema.BOILER_KEYS == tuple(BOILER_FIELDS)
    assert config_schema.HEAT_PUMP_KEYS == (
        "midea_climate", "midea_power", "midea_intake_temp", "midea_intake_rh", "midea_outlet_temp",
        "midea_airflow_curve", "midea_duct_factor", "heat_pump_cop_profile", "heat_pump_cop_correction_pct", "midea_room",
    )
    assert config_schema.OUTDOOR_KEYS == tuple(OUTDOOR_FIELDS)
    assert config_schema.PARAMETER_KEYS == tuple(PARAMETER_DEFAULTS)
    assert tuple(TUNING_DEFAULTS) == config_schema.HEAT_PUMP_TUNING_KEYS


def test_every_key_the_code_reads_is_kept():
    """Saving drops unknown keys; every top-level key in const.py must survive, room fields live in the rooms."""
    from custom_components.thriftherm import const

    room_fields = {str(k) for k in config_schema._markers(config_schema.schema_room({}, allow_add_another=False))}
    room_fields |= {const.CONF_ROOM_KEY, const.CONF_ROOM_CLIMATE, const.CONF_ROOM_VALVES}  # stored from the one field
    keys = {value for name, value in vars(const).items() if name.startswith("CONF_")}
    assert keys - room_fields == config_schema.CONFIG_KEYS


async def test_options_save_drops_keys_of_removed_fields(hass: HomeAssistant) -> None:
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    from .test_integration import LEFTOVERS

    _set_states(hass)
    options = {**_entry_data(), "system_type": "gas", **LEFTOVERS}
    entry = MockConfigEntry(domain=DOMAIN, data={}, options=options, unique_id=DOMAIN, title="Thriftherm", version=3)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    result = await _open(hass, entry, "outdoor")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"outdoor_temp_sensors": ["sensor.outdoor"]})
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert entry.options == {**_entry_data(), "system_type": "gas", "outdoor_rh_sensor": None, "weather_entity": None}


# ------------------------------------------------------------------ options steps
async def test_options_system_step_asks_for_prices_and_boiler_before_saving(hass: HomeAssistant) -> None:
    """Audit 2026-09-28: a switch saved at once, so district heating never got its prices."""
    entry = await _setup(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["menu_options"] == [
        "system", "prices", "boiler", "air_conditioners", "midea_tuning", "outdoor", "parameters", "rooms", "reset_learning",
    ]
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "system"})
    assert result["step_id"] == "system" and _fields(result) == ["system_type"]
    assert result["errors"] is None
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"system_type": "district"})
    assert result["step_id"] == "prices"
    assert _fields(result) == [
        "electricity_price", "electricity_price_entity", "heat_price", "heat_consumption_share_pct", "heat_ownership_share_pct"
    ]
    assert entry.options["system_type"] == "gas"  # nothing saved yet
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"electricity_price": 0.3, "heat_price": 0.15})
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert entry.options == {
        **_entry_data(), "system_type": "district", "electricity_price": 0.3, "heat_price": 0.15,
        "heat_consumption_share_pct": 70.0, "heat_ownership_share_pct": 0.0,
        "electricity_price_entity": None,  # the form showed the field and it stayed empty
    }

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert "boiler" not in result["menu_options"]  # no own boiler to configure

    # back to an own boiler: its prices, then the boiler step, then one save
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "system"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"system_type": "gas"})
    assert result["step_id"] == "prices" and "gas_price" in _fields(result)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"electricity_price": 0.3, "gas_price": 0.1})
    assert result["step_id"] == "boiler" and entry.options["system_type"] == "district"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {**_prefilled(result), "boiler_flow_min": 40.0})
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert entry.options["system_type"] == "gas" and entry.options["gas_price"] == 0.1
    assert entry.options["heat_price"] == 0.15 and entry.options["boiler_flow_min"] == 40.0


async def test_options_prices_step_keeps_fields_it_did_not_show(hass: HomeAssistant) -> None:
    entry = await _setup(hass, options={"system_type": "district", "gas_price": 0.2})
    result = await _open(hass, entry, "prices")
    assert _fields(result) == [
        "electricity_price", "electricity_price_entity", "heat_price", "heat_consumption_share_pct", "heat_ownership_share_pct"
    ]
    assert result["errors"] is None
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"electricity_price": 0.3})
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert entry.options["gas_price"] == 0.2  # survives a switch back to gas
    assert entry.options["heat_price"] == 0.12 and entry.options["heat_ownership_share_pct"] == 0.0
    assert "boiler_efficiency" not in entry.options


@pytest.mark.parametrize(
    ("options", "user_input"),
    [
        ({}, {"gas_price": 0.0}),
        ({"system_type": "district"}, {"heat_price": 0.0}),
        ({"system_type": "district"}, {"heat_consumption_share_pct": 0.0, "heat_ownership_share_pct": 0.0}),
    ],
)
async def test_options_prices_step_refuses_a_price_of_0(hass: HomeAssistant, options: dict, user_input: dict) -> None:
    """Nothing to compare against: the cost comparison would fail in every cycle."""
    from homeassistant.data_entry_flow import InvalidData

    entry = await _setup(hass, options=options)
    result = await _open(hass, entry, "prices")
    with pytest.raises(InvalidData):
        await hass.config_entries.options.async_configure(result["flow_id"], {"electricity_price": 0.3, **user_input})


async def test_options_boiler_step_clears_what_was_left_empty(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    result = await _open(hass, entry, "boiler")
    assert result["step_id"] == "boiler" and _fields(result) == BOILER_FIELDS
    assert result["errors"] == {}
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"boiler_flow_temp": "sensor.flow2"})
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert {k: entry.options[k] for k in BOILER_FIELDS} == {
        "boiler_flow_temp": "sensor.flow2", "boiler_return_temp": None, "boiler_pump_state": None,
        "boiler_pump_running": None, "boiler_state_number": None, "boiler_hwc_mode": None, "boiler_flame": None,
        "boiler_signal": None,
        "boiler_circulation_l_h": 860.0, "gas_volume": None, "gas_flow": None, "boiler_nominal_input_kw": None,
        "boiler_pump_power_w": None,
        "boiler_ebus_circuit": "bai",
        "boiler_flow_setpoint_entity": None, "boiler_heating_enable_entity": None, "boiler_repeat_flow": False,
        "boiler_curve_flow_at_minus10": 55.0, "boiler_curve_flow_at_plus15": 30.0, "boiler_flow_min": 30.0,
        "boiler_flow_max": 60.0, "boiler_heat_up_rate_k_h": 0.0,
        "boiler_makes_hot_water": True, "boiler_hot_water_standby": True,
        "boiler_hot_water_schedule": None, "boiler_hot_water_temp": None, "boiler_cylinder_temp": None,
        "boiler_legionella_day": "off", "boiler_legionella_time": "04:00:00",
        "boiler_condensing": True, "boiler_spread_min_room_share": 0.5,
        "boiler_allow_active_control": False,
    }
    assert entry.options["midea_climate"] == "climate.midea"  # other groups untouched


# ------------------------------------------------------------------ boiler found over ebusd
def _prefilled(result) -> dict:
    """What the form shows filled in, i.e. what the frontend sends back when the user only confirms."""
    shown = {}
    for marker in config_schema._markers(result["data_schema"]):  # flat: wrap it in `_answer` for a form with headings
        if marker.description and "suggested_value" in marker.description:
            shown[str(marker)] = marker.description["suggested_value"]
        elif marker.default is not vol.UNDEFINED:
            shown[str(marker)] = marker.default()
    return shown


async def _config_flow_to_boiler(hass: HomeAssistant):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"system_type": "gas"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "boiler"
    return result


async def _confirm_boiler_and_finish(hass: HomeAssistant, result, boiler: dict) -> dict:
    """Send the boiler step, skip heat pump and outdoor, add one room; returns the stored options."""
    _set_states(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], boiler)
    assert result["step_id"] == "midea"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    room = {"name": "Bad", "temperature_sensor": "sensor.bath_temp", "add_another": False}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], _answer(result, room))
    assert result["type"] == "create_entry" and result["data"] == {}
    await hass.async_block_till_done()
    return result["options"]


async def test_config_flow_fills_in_the_boiler_found(hass: HomeAssistant) -> None:
    found = _boiler(hass)
    found["boiler_flow_temp"] = _rename(hass, found["boiler_flow_temp"], "sensor.vorlauf")
    signal = _add(hass, "binary_sensor", "eas_signal", original_device_class="connectivity")
    _gas_volume(hass, "sensor.gas_meter_volume")
    result = await _config_flow_to_boiler(hass)
    assert result["description_placeholders"] == {"detected": "Found: Vaillant (bai), 5 of 5 values — please check."}
    shown = _prefilled(result)
    assert {k: shown.get(k) for k in BOILER_FIELDS if k in found or k in ("boiler_signal", "gas_volume", "gas_flow")} == {
        **found, "boiler_signal": signal, "gas_volume": "sensor.gas_meter_volume", "gas_flow": None,
    }
    assert shown["boiler_ebus_circuit"] == "bai" and shown["boiler_flow_min"] == 30.0

    data = await _confirm_boiler_and_finish(hass, result, shown)  # the user only confirms
    assert data["boiler_profile"] == "vaillant_bai" and data["boiler_ebus_circuit"] == "bai"
    assert {k: data[k] for k in found} == found
    assert data["boiler_signal"] == signal and data["gas_volume"] == "sensor.gas_meter_volume" and data["gas_flow"] is None


async def test_config_flow_names_a_partial_find_in_german(hass: HomeAssistant) -> None:
    hass.config.language = "de"
    _boiler(hass, "bai2", roles=("boiler_flow_temp", "boiler_return_temp", "boiler_state_number"))
    result = await _config_flow_to_boiler(hass)
    assert result["description_placeholders"] == {"detected": "Gefunden: Vaillant (bai2), 3 von 5 Werten – bitte prüfen."}
    shown = _prefilled(result)
    assert shown["boiler_ebus_circuit"] == "bai2"
    assert "boiler_pump_state" not in shown and shown["boiler_state_number"] == "sensor.heating_ebusd_bai2_statenumber_value"


async def test_config_flow_without_ebusd_asks_for_the_entities(hass: HomeAssistant) -> None:
    result = await _config_flow_to_boiler(hass)
    assert result["description_placeholders"] == {"detected": "No ebusd boiler found — select the entities yourself."}
    assert _prefilled(result) == {
        "boiler_circulation_l_h": 860.0, "boiler_ebus_circuit": "bai", "boiler_curve_flow_at_minus10": 55.0,
        "boiler_curve_flow_at_plus15": 30.0, "boiler_flow_min": 30.0, "boiler_flow_max": 60.0,
        "boiler_heat_up_rate_k_h": 0.0, "boiler_repeat_flow": False,
        "boiler_makes_hot_water": True, "boiler_hot_water_standby": True, "boiler_condensing": True,
        "boiler_legionella_day": "off", "boiler_legionella_time": "04:00:00",
        "boiler_spread_min_room_share": 0.5,
        "boiler_allow_active_control": False,
    }
    data = await _confirm_boiler_and_finish(hass, result, _prefilled(result))
    assert "boiler_profile" not in data and data["boiler_flow_temp"] is None  # nothing found, nothing stored


async def test_options_boiler_step_fills_only_empty_fields(hass: HomeAssistant) -> None:
    entry = await _setup(hass)  # flow, return, Status01, signal and gas flow are configured
    found = _boiler(hass)
    _add(hass, "binary_sensor", "eas_signal", original_device_class="connectivity")
    _gas_volume(hass, "sensor.gas_meter_volume")
    result = await _open(hass, entry, "boiler")
    assert result["description_placeholders"] == {"detected": "Found: Vaillant (bai), 5 of 5 values — please check."}
    shown = _prefilled(result)
    assert {k: shown.get(k) for k in BOILER_FIELDS[:11] if k not in ("boiler_circulation_l_h", "boiler_flame")} == {
        "boiler_flow_temp": "sensor.flow", "boiler_return_temp": "sensor.return", "boiler_pump_state": "sensor.pump",
        "boiler_pump_running": found["boiler_pump_running"], "boiler_state_number": found["boiler_state_number"],
        "boiler_hwc_mode": None, "boiler_signal": "binary_sensor.ebus",
        "gas_volume": "sensor.gas_meter_volume", "gas_flow": "sensor.gas_flow",
    }
    result = await hass.config_entries.options.async_configure(result["flow_id"], shown)
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert entry.options["boiler_flow_temp"] == "sensor.flow" and entry.options["boiler_pump_running"] == found["boiler_pump_running"]
    assert "boiler_profile" not in entry.options  # the configured boiler was only completed


async def test_options_boiler_step_leaves_a_configured_boiler_alone(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    _boiler(hass, "bai2")  # a boiler on another circuit than the configured one
    result = await _open(hass, entry, "boiler")
    assert result["description_placeholders"] == {"detected": "Found: Vaillant (bai2), 5 of 5 values — please check."}
    shown = _prefilled(result)
    assert shown["boiler_ebus_circuit"] == "bai"
    for key in ("boiler_pump_running", "boiler_state_number"):
        assert key not in shown  # still empty: not taken from the other boiler


COLD, WARM = "boiler_curve_flow_at_minus10", "boiler_curve_flow_at_plus15"
REFUSED_BOILER = [
    ({COLD: 30.0, WARM: 35.0}, COLD, "curve_inverted"),
    ({"boiler_flow_min": 50.0, "boiler_flow_max": 45.0}, "boiler_flow_min", "flow_min_above_max"),
    (
        {"boiler_hot_water_temp": 50.0, "boiler_cylinder_temp": "sensor.cylinder"},
        "boiler_legionella_day", "legionella_day_needed",
    ),
    ({"boiler_hot_water_temp": 59.5, "boiler_legionella_day": "sun"}, "boiler_cylinder_temp", "cylinder_sensor_needed"),
]


@pytest.mark.parametrize(("bad", "field", "error"), REFUSED_BOILER)
async def test_options_boiler_step_refuses_an_inverted_curve_or_swapped_limits(hass: HomeAssistant, bad, field, error) -> None:
    # audit 2026-09-28: swapped limits pinned the flow to 35 °C and blocked the learning both ways
    entry = await _setup(hass)
    before = dict(entry.options)
    result = await _open(hass, entry, "boiler")
    good = _prefilled(result)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {**good, **bad})
    assert result["step_id"] == "boiler" and result["errors"] == {field: error}
    assert {k: _prefilled(result)[k] for k in bad} == bad  # the answer is shown again
    assert entry.options == before  # nothing saved
    result = await hass.config_entries.options.async_configure(result["flow_id"], good)
    assert result["type"] == "create_entry"


@pytest.mark.parametrize(("bad", "field", "error"), REFUSED_BOILER)
async def test_config_flow_boiler_step_refuses_an_inverted_curve_or_swapped_limits(hass: HomeAssistant, bad, field, error):
    result = await _config_flow_to_boiler(hass)
    good = _prefilled(result)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {**good, **bad})
    assert result["step_id"] == "boiler" and result["errors"] == {field: error}
    data = await _confirm_boiler_and_finish(hass, result, good)
    assert data["boiler_flow_min"] == 30.0 and data["boiler_curve_flow_at_minus10"] == 55.0


@pytest.mark.parametrize(
    "answer",
    [
        {"boiler_hot_water_temp": 60.0},
        {"boiler_hot_water_temp": 50.0, "boiler_legionella_day": "daily", "boiler_cylinder_temp": "sensor.cylinder"},
    ],
)
async def test_options_boiler_step_takes_the_hot_water_fields_and_clears_them_again(hass: HomeAssistant, answer) -> None:
    entry = await _setup(hass)
    hass.states.async_set("sensor.cylinder", "55")
    answer = {**answer, "boiler_hot_water_schedule": "schedule.hot_water", "boiler_legionella_time": "02:30:00"}
    result = await _open(hass, entry, "boiler")
    good = _prefilled(result)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {**good, **answer})
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert {k: entry.options[k] for k in answer} == answer
    result = await _open(hass, entry, "boiler")
    assert {k: _prefilled(result)[k] for k in answer} == answer
    result = await hass.config_entries.options.async_configure(result["flow_id"], good)
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert [entry.options[k] for k in ("boiler_hot_water_schedule", "boiler_hot_water_temp", "boiler_cylinder_temp")] == [
        None, None, None,
    ]


async def test_options_outdoor_step_clears_what_was_left_empty(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    result = await _open(hass, entry, "outdoor")
    assert result["step_id"] == "outdoor" and _fields(result) == OUTDOOR_FIELDS
    assert result["errors"] is None
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"weather_entity": "weather.home"})
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert {k: entry.options[k] for k in OUTDOOR_FIELDS} == {
        "outdoor_temp_sensors": None, "outdoor_rh_sensor": None, "weather_entity": "weather.home",
    }


async def test_options_parameters_step_fills_defaults(hass: HomeAssistant) -> None:
    """The values of everyday use on top, the rest under headings; stored flat as before."""
    entry = await _setup(hass)
    result = await _open(hass, entry, "parameters")
    assert result["step_id"] == "parameters" and _fields(result) == list(PARAMETER_DEFAULTS)
    assert _headings(result) == {"windows_preheat": False, "release": False, "expert": True}
    assert result["errors"] is None
    answer = {"frost_protection_temp": 8, "windows_preheat": {}, "release": {}, "expert": {"demand_full_delta_k": 1.5}}
    result = await hass.config_entries.options.async_configure(result["flow_id"], answer)
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    changed = {"frost_protection_temp": 8.0, "demand_full_delta_k": 1.5}
    assert {k: entry.options[k] for k in PARAMETER_DEFAULTS} == {**PARAMETER_DEFAULTS, **changed}
    assert not set(PARAMETER_SECTIONS) & set(entry.options)  # a heading is no setting
    assert not set(TUNING_DEFAULTS) & set(entry.options)  # the heat pump's values are not this form's to clear


async def test_options_parameters_take_the_persons_whose_arrival_ends_away(hass: HomeAssistant) -> None:
    """Next to the away temperature: any number of people, and none clears it again."""
    entry = await _setup(hass)
    result = await _open(hass, entry, "parameters")
    marker = next(m for m in result["data_schema"].schema if str(m) == "away_return_persons")
    config = result["data_schema"].schema[marker].config
    assert config["domain"] == ["person"] and config["multiple"] is True
    answer = {"away_return_persons": ["person.alex", "person.sam"], "windows_preheat": {}, "release": {}, "expert": {}}
    result = await hass.config_entries.options.async_configure(result["flow_id"], answer)
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert entry.options["away_return_persons"] == ["person.alex", "person.sam"]

    result = await _open(hass, entry, "parameters")
    shown = next(m for m in result["data_schema"].schema if str(m) == "away_return_persons")
    assert shown.description == {"suggested_value": ["person.alex", "person.sam"]}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"windows_preheat": {}, "release": {}, "expert": {}}
    )
    await hass.async_block_till_done()
    assert entry.options["away_return_persons"] is None


async def test_options_heat_pump_tuning_has_its_own_form(hass: HomeAssistant) -> None:
    """22 of the 37 control parameters concerned the heat pump only, spread over three places of one list."""
    entry = await _setup(hass, options={**_entry_data(), "midea_min_run_min": 30.0, "cop_min_samples": 20.0})
    result = await _open(hass, entry, "midea_tuning")
    assert result["step_id"] == "midea_tuning" and _fields(result) == list(TUNING_DEFAULTS)
    assert _headings(result) == {"switching": False, "cooling": True, "drying": True, "cop": True, "icing": True}
    shown = {str(m): None if m.default is vol.UNDEFINED else m.default() for m in config_schema._markers(result["data_schema"])}
    assert shown == {**TUNING_DEFAULTS, "midea_min_run_min": 30.0, "cop_min_samples": 20.0}  # what is stored, also in a section
    answer = {
        "midea_allow_active_control": True, "switching": {"midea_min_off_min": 12},
        "cooling": {}, "drying": {}, "cop": {}, "icing": {},
    }
    result = await hass.config_entries.options.async_configure(result["flow_id"], answer)
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    changed = {"midea_allow_active_control": True, "midea_min_run_min": 30.0, "midea_min_off_min": 12.0, "cop_min_samples": 20.0}
    assert {k: entry.options.get(k) for k in TUNING_DEFAULTS} == {**TUNING_DEFAULTS, **changed}
    assert not set(TUNING_SECTIONS) & set(entry.options)


async def test_options_offer_the_heat_pump_tuning_only_with_a_heat_pump(hass: HomeAssistant) -> None:
    entry = await _setup(hass, options={**_entry_data(), "midea_climate": None})
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert "air_conditioners" in result["menu_options"] and "midea_tuning" not in result["menu_options"]


def test_every_field_and_heading_of_the_two_forms_has_its_wording():
    """A field inside a section takes its label from the section; one left in the step's own list shows its key."""
    import json
    from pathlib import Path

    from homeassistant.data_entry_flow import section

    component = Path(config_schema.__file__).parent
    for name in ("strings.json", "translations/en.json", "translations/de.json"):
        steps = json.loads((component / name).read_text(encoding="utf-8"))["options"]["step"]
        forms = {"parameters": config_schema.schema_parameters, "midea_tuning": config_schema.schema_heat_pump_tuning}
        for step, schema_fn in forms.items():
            texts = steps[step]
            assert texts["title"] and texts["description"] and step in steps["init"]["menu_options"]
            top, sections = [], {}
            for marker, value in schema_fn({}).schema.items():
                if isinstance(value, section):
                    sections[str(marker)] = [str(m) for m in value.schema.schema]
                else:
                    top.append(str(marker))
            assert list(texts["data"]) == top, (name, step)
            assert {k: list(v["data"]) for k, v in texts["sections"].items()} == sections, (name, step)
            assert all(v["name"] for v in texts["sections"].values())


async def test_options_midea_step_validates_and_offers_the_rooms(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    result = await _first(hass, entry, "unit")
    assert result["step_id"] == "heat_pump_unit" and result["errors"] == {}
    assert _selector_options(result, "midea_room") == ROOM_CHOICES
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"climate": "climate.midea", "midea_airflow_curve": "bad"}
    )
    assert result["errors"] == {"midea_airflow_curve": "invalid_airflow_curve"}
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"climate": "climate.midea"})
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert entry.options["midea_outlet_temp"] is None and entry.options["midea_room"] is None


async def test_the_cop_correction_sits_below_the_profile_and_is_saved(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    result = await _first(hass, entry, "group")
    fields = _fields(result)
    assert fields.index("heat_pump_cop_correction_pct") == fields.index("heat_pump_cop_profile") + 1
    marker = next(m for m in result["data_schema"].schema if str(m) == "heat_pump_cop_correction_pct")
    config = result["data_schema"].schema[marker].config
    assert (config["min"], config["max"], config["step"], config["unit_of_measurement"]) == (-40, 40, 5, "%")
    assert marker.default() == 0
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"heat_pump_cop_correction_pct": -15})
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert entry.options["heat_pump_cop_correction_pct"] == -15
    assert entry.runtime_data.builder.params.heat_pump_cop_correction_pct == -15.0
    result = await _first(hass, entry, "group")
    assert _prefilled(result)["heat_pump_cop_correction_pct"] == -15  # kept as shown
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()
    assert entry.options["heat_pump_cop_correction_pct"] == -15  # left out: the shown value stays, as for the neighbours


async def test_room_choices_in_rooms_and_reset_steps(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    result = await _open(hass, entry, "rooms")
    assert _selector_options(result, "room") == [*ROOM_CHOICES, {"value": "add-room", "label": "+"}]
    result = await _open(hass, entry, "reset_learning")
    assert _selector_options(result, "rooms") == ROOM_CHOICES


async def test_deleting_the_heat_pump_room_clears_it(hass: HomeAssistant) -> None:
    # audit 2026-09-28: the heat pump form refused itself while it still pointed at the deleted room
    entry = await _setup(hass, options={"midea_room": "wohnzimmer"})
    result = await _open(hass, entry, "rooms")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"room": "badezimmer", "action": "delete"})
    await hass.async_block_till_done()
    assert entry.options["midea_room"] == "wohnzimmer"  # another room: left alone
    result = await _open(hass, entry, "rooms")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"room": "wohnzimmer", "action": "delete"})
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert entry.options["rooms"] == [] and entry.options["midea_room"] is None


# ------------------------------------------------------------------ duplicate rooms
async def test_options_refuses_a_second_room_with_the_same_name(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    room = {"name": "Badezimmer", "priority": 2, "temperature_sensor": "sensor.x", "comfort_temp": 21.0, "setback_temp": 17.0}
    result = await _open(hass, entry, "rooms")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"room": "add-room", "action": "edit"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], _answer(result, {**room, "schedule_weekday": "x"}))
    assert result["errors"] == {"base": "invalid_schedule", "name": "duplicate_room"}

    # editing a room under its own name is no duplicate
    result = await _open(hass, entry, "rooms")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"room": "badezimmer", "action": "edit"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], _answer(result, room))
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert [(r["key"], r["priority"]) for r in entry.options["rooms"]] == [("badezimmer", 2), ("wohnzimmer", 3)]


async def test_config_flow_refuses_a_second_room_with_the_same_name(hass: HomeAssistant) -> None:
    _set_states(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"system_type": "none"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"electricity_price": 0.3})
    assert result["step_id"] == "midea"  # no boiler step without an own boiler
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "room"
    room = {"name": "Bad", "temperature_sensor": "sensor.x", "add_another": True}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], _answer(result, room))
    result = await hass.config_entries.flow.async_configure(result["flow_id"], _answer(result, {**room, "name": "bad"}))
    assert result["errors"] == {"name": "duplicate_room"}
    assert result["description_placeholders"] == {"count": "1", "cannot_heat": ""}


async def _submit_bathroom(hass: HomeAssistant, entry, **changes):
    """Edit the bathroom in the options; a change to None leaves that field empty."""
    room = {
        "name": "Badezimmer", "priority": 1, "temperature_sensor": "sensor.bath_temp", "humidity_sensor": "sensor.bath_rh",
        "window_sensors": ["binary_sensor.bath_window"], "served_by_midea": True, "comfort_temp": 21.0, "setback_temp": 17.0,
        "schedule_weekday": "00:00-23:59", "schedule_weekend": "00:00-23:59",
    }
    result = await _open(hass, entry, "rooms")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"room": "badezimmer", "action": "edit"})
    answer = {k: v for k, v in {**room, **changes}.items() if v is not None}
    return await hass.config_entries.options.async_configure(result["flow_id"], _answer(result, answer))


async def test_options_refuses_renaming_a_room_to_another_rooms_name(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    result = await _submit_bathroom(hass, entry, name="Wohnzimmer")
    assert result["errors"] == {"name": "duplicate_room"}


async def test_a_room_thermostat_that_is_the_heat_pump_or_another_rooms_is_refused(hass: HomeAssistant) -> None:
    # review 2026-11-08: room control and heat pump control wrote the same unit, each taking the other's
    # setpoint for a hand at the device, and the unit ran above its least power
    entry = await _setup(hass)
    result = await _submit_bathroom(hass, entry, thermostat_or_valves=["climate.midea"])
    assert result["errors"] == {"thermostat_or_valves": "climate_is_heat_pump"}
    await _edit_bathroom(hass, entry, thermostat_or_valves=["climate.bath_trv"])
    result = await _open(hass, entry, "rooms")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"room": "add-room", "action": "edit"})
    room = {"name": "Küche", "temperature_sensor": "sensor.x", "thermostat_or_valves": ["climate.bath_trv"]}
    result = await hass.config_entries.options.async_configure(result["flow_id"], _answer(result, room))
    assert result["errors"] == {"thermostat_or_valves": "climate_used_twice"}
    result = await hass.config_entries.options.async_configure(result["flow_id"], _answer(result, {**room, "thermostat_or_valves": ["climate.kitchen_trv"]}))
    assert result["type"] == "create_entry"
    await _edit_bathroom(hass, entry, thermostat_or_valves=["climate.bath_trv"])  # its own thermostat again: no second room


async def test_the_heat_pump_that_is_a_rooms_thermostat_is_refused(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    await _edit_bathroom(hass, entry, thermostat_or_valves=["climate.bath_trv"])
    result = await _first(hass, entry, "unit")
    answer = {**_prefilled(result), "climate": "climate.bath_trv"}
    result = await hass.config_entries.options.async_configure(result["flow_id"], answer)
    assert result["errors"] == {"climate": "climate_is_heat_pump"}


def _register_better_thermostat(hass: HomeAssistant, object_id: str, drives: str) -> None:
    from homeassistant.helpers import entity_registry as er
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    bt = MockConfigEntry(domain="better_thermostat", options={"thermostat": [{"trv": drives}]})
    bt.add_to_hass(hass)
    er.async_get(hass).async_get_or_create("climate", "better_thermostat", object_id, suggested_object_id=object_id, config_entry=bt)


async def test_a_room_thermostat_around_the_heat_pump_is_refused(hass: HomeAssistant) -> None:
    # review 2026-11-08 (#R16): Better Thermostat in front of the unit passed, and room control wrote the unit
    # through it against heat pump control
    entry = await _setup(hass)
    _register_better_thermostat(hass, "bt_midea", "climate.midea")
    _register_better_thermostat(hass, "bt_bath", "climate.bath_trv")
    result = await _submit_bathroom(hass, entry, thermostat_or_valves=["climate.bt_midea"])
    assert result["errors"] == {"thermostat_or_valves": "climate_is_heat_pump"}
    await _edit_bathroom(hass, entry, thermostat_or_valves=["climate.bt_bath"])
    result = await _first(hass, entry, "unit")
    answer = {**_prefilled(result), "climate": "climate.bath_trv"}
    result = await hass.config_entries.options.async_configure(result["flow_id"], answer)
    assert result["errors"] == {"climate": "climate_is_heat_pump"}


def test_the_climate_check_asks_what_a_room_thermostat_drives():
    drives = {"climate.bt": ("climate.unit",)}.get
    room = {"name": "Schlafzimmer", "climate_entity": "climate.bt"}
    assert config_schema.validate_room(room, (), "climate.unit", lambda e: drives(e, ())) == {"climate_entity": "climate_is_heat_pump"}
    assert config_schema.validate_room(room, (), "climate.other", lambda e: drives(e, ())) == {}
    assert config_schema.validate_room(room, (), "climate.unit") == {}  # nothing to ask: the entities alone
    heat_pump = {"midea_climate": "climate.unit"}
    assert config_schema.validate_heat_pump(heat_pump, [room], lambda e: drives(e, ())) == {"midea_climate": "climate_is_heat_pump"}
    assert config_schema.validate_heat_pump(heat_pump, [room]) == {}


@pytest.mark.parametrize("circuit", ["bai/", "bai/x", "+", "#", "b ai", ""])
async def test_an_ebus_circuit_that_is_no_single_topic_level_is_refused(hass: HomeAssistant, circuit: str) -> None:
    # review 2026-11-08: '+' or '#' made every SetMode publish fail while the control was active, '/' built another path
    entry = await _setup(hass)
    result = await _open(hass, entry, "boiler")
    good = _prefilled(result)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {**good, "boiler_ebus_circuit": circuit})
    assert result["step_id"] == "boiler" and result["errors"] == {"boiler_ebus_circuit": "invalid_ebus_circuit"}
    result = await hass.config_entries.options.async_configure(result["flow_id"], {**good, "boiler_ebus_circuit": " bai2 "})
    assert result["type"] == "create_entry"


@pytest.mark.parametrize(
    ("changes", "errors"),
    [
        ({"served_by_midea": False}, {"base": "drying_needs_heat_pump"}),  # under a heading that may be folded
        ({"humidity_sensor": None}, {"humidity_sensor": "drying_needs_humidity"}),
        ({}, None),
    ],
)
async def test_bathroom_drying_needs_the_heat_pump_and_a_humidity_sensor(hass: HomeAssistant, changes: dict, errors) -> None:
    # audit 2026-09-28: without either, drying was accepted and silently never ran
    entry = await _setup(hass)
    result = await _submit_bathroom(hass, entry, bathroom_drying_mode=True, **changes)
    if errors is None:
        assert result["type"] == "create_entry"
    else:
        assert result["errors"] == errors


# ------------------------------------------------------------------ comfort and setback from two places
async def _edit_bathroom(hass: HomeAssistant, entry, **changes) -> None:
    result = await _submit_bathroom(hass, entry, **changes)
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()


async def test_a_temperature_changed_in_the_room_form_wins_over_the_dashboard(hass: HomeAssistant) -> None:
    """Audit 2026-09-28: once a value was set on the dashboard, a change in the room form never applied."""
    entry = await _setup(hass)
    await entry.runtime_data.async_set_room_temperature("badezimmer", "setback", 16.0)
    await entry.runtime_data.async_set_room_temperature("wohnzimmer", "comfort", 20.0)

    await _edit_bathroom(hass, entry, priority=2, setback_temp=16.0)  # temperatures as shown: the dashboard value stays
    assert entry.runtime_data.room_temperature("badezimmer", "setback") == 16.0

    await _edit_bathroom(hass, entry, priority=2, comfort_temp=22.0)
    coordinator = entry.runtime_data  # reloaded
    assert coordinator.room_temperature("badezimmer", "comfort") == 22.0
    assert coordinator.room_temperature("badezimmer", "setback") == 17.0  # the pair the form checked
    assert coordinator.room_temperature("wohnzimmer", "comfort") == 20.0  # other rooms keep theirs
    assert hass.states.get("number.thriftherm_badezimmer_setback_temperature").state == "17.0"


async def test_the_room_form_shows_and_keeps_the_temperatures_in_force(hass: HomeAssistant) -> None:
    """Review 2026-10-13: the form showed the comfort of the options after the dashboard had changed it, and saved
    with only the setback changed, it put that old comfort back."""
    entry = await _setup(hass)
    await entry.runtime_data.async_set_room_temperature("badezimmer", "comfort", 22.5)
    result = await _open(hass, entry, "rooms")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"room": "badezimmer", "action": "edit"})
    shown = _prefilled(result)
    assert (shown["comfort_temp"], shown["setback_temp"]) == (22.5, 17.0)

    result = await hass.config_entries.options.async_configure(result["flow_id"], _answer(result, {**shown, "setback_temp": 16.0}))
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    coordinator = entry.runtime_data  # reloaded
    assert coordinator.room_temperature("badezimmer", "comfort") == 22.5
    assert coordinator.room_temperature("badezimmer", "setback") == 16.0
    room = next(r for r in entry.options["rooms"] if r["key"] == "badezimmer")
    assert (room["comfort_temp"], room["setback_temp"]) == (22.5, 16.0)  # the options now say what applies


async def test_setup_stops_on_a_fahrenheit_installation(hass: HomeAssistant) -> None:
    # every temperature, curve and limit is taken as °C
    from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM

    hass.config.units = US_CUSTOMARY_SYSTEM
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["type"] == "abort" and result["reason"] == "celsius_only"


# ------------------------------------------------------------------ services
async def test_room_services_reject_an_unknown_room(hass: HomeAssistant) -> None:
    await _setup(hass)
    for service, data in (("set_override", {"temperature": 20}), ("boost", {})):
        with pytest.raises(ServiceValidationError) as err:
            await hass.services.async_call(DOMAIN, service, {"room": "keller", **data}, blocking=True)
        assert err.value.translation_key == "unknown_room"
        assert err.value.translation_placeholders == {"room": "keller"}


async def test_boost_service_starts_a_quick_heat_up(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    await hass.services.async_call(DOMAIN, "boost", {"room": "badezimmer", "duration_min": 30}, blocking=True)
    assert entry.runtime_data.boosts["badezimmer"] == pytest.approx(dt_util.utcnow().timestamp() + 1800, abs=5)


async def test_set_away_service_checks_and_localises_the_return_time(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    coordinator = entry.runtime_data
    past = (dt_util.now() - timedelta(hours=1)).replace(tzinfo=None, microsecond=0)
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(DOMAIN, "set_away", {"return_time": past.isoformat()}, blocking=True)
    assert err.value.translation_key == "return_time_in_past"
    assert coordinator.mode == "auto" and coordinator.away_return_ts is None

    # a time without zone is meant in the zone of the installation
    later = (dt_util.now() + timedelta(days=1)).replace(tzinfo=None, microsecond=0)
    await hass.services.async_call(DOMAIN, "set_away", {"return_time": later.isoformat()}, blocking=True)
    assert coordinator.mode == "away"
    assert coordinator.away_return_ts == later.replace(tzinfo=dt_util.get_default_time_zone()).timestamp()


def test_heat_pump_ticks_appear_only_with_a_heat_pump():
    # bathroom drying runs on the heat pump; without one the tick could never do anything
    from custom_components.thriftherm.config_schema import schema_room
    from custom_components.thriftherm.const import CONF_ROOM_DRYING, CONF_ROOM_HEAT_PUMP

    def fields(heat_pump: bool) -> set[str]:
        return {str(key) for key in config_schema._markers(schema_room({}, allow_add_another=False, heat_pump=heat_pump))}

    assert {CONF_ROOM_DRYING, CONF_ROOM_HEAT_PUMP} <= fields(True)
    assert not {CONF_ROOM_DRYING, CONF_ROOM_HEAT_PUMP} & fields(False)


async def test_a_boiler_through_entities_needs_the_setpoint_and_the_switch(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    setpoint, switch = "boiler_flow_setpoint_entity", "boiler_heating_enable_entity"
    for only, at in ((setpoint, switch), (switch, setpoint)):
        result = await _open(hass, entry, "boiler")
        entity = "number.flow_setpoint" if only == "boiler_flow_setpoint_entity" else "switch.heating"
        result = await hass.config_entries.options.async_configure(result["flow_id"], {only: entity})
        assert result["type"] == "form" and result["errors"] == {at: "boiler_entities_incomplete"}
    result = await _open(hass, entry, "boiler")
    both = {"boiler_flow_setpoint_entity": "number.flow_setpoint", "boiler_heating_enable_entity": "switch.heating"}
    result = await hass.config_entries.options.async_configure(result["flow_id"], both)
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert {k: entry.options[k] for k in both} == both


# ------------------------------------------------------------------ review 2026-10-13
@pytest.mark.parametrize("curve", ["0:0,900:600", "600:450", "600:450,600:500", "400:0,900:600", "-100:50,900:600"])
async def test_an_airflow_curve_the_engine_cannot_use_is_refused(hass: HomeAssistant, curve: str) -> None:
    """A curve starting at 0 rpm was accepted and stopped every cycle with a division by zero."""
    entry = await _setup(hass)
    result = await _first(hass, entry, "unit")
    answer = {"climate": "climate.midea", "midea_airflow_curve": curve}
    result = await hass.config_entries.options.async_configure(result["flow_id"], answer)
    assert result["errors"] == {"midea_airflow_curve": "invalid_airflow_curve"}
    answer = {"climate": "climate.midea", "midea_airflow_curve": "400:250,900:600"}
    result = await hass.config_entries.options.async_configure(result["flow_id"], answer)
    assert result["type"] == "create_entry"


async def test_a_field_emptied_before_a_refused_answer_stays_empty(hass: HomeAssistant) -> None:
    entry = await _setup(hass, options={"midea_outlet_temp": "sensor.out"})
    result = await _first(hass, entry, "unit")
    assert _prefilled(result)["midea_outlet_temp"] == "sensor.out"
    # the outlet sensor emptied (so missing from the answer) and the curve mistyped
    answer = {"climate": "climate.midea", "midea_airflow_curve": "bad"}
    result = await hass.config_entries.options.async_configure(result["flow_id"], answer)
    assert result["errors"] == {"midea_airflow_curve": "invalid_airflow_curve"}
    shown = _prefilled(result)
    assert "midea_outlet_temp" not in shown and shown["midea_airflow_curve"] == "bad"  # the answer, not the stored value
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"climate": "climate.midea"})
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert entry.options["midea_outlet_temp"] is None


async def test_a_second_setup_is_refused_by_home_assistant_itself(hass: HomeAssistant) -> None:
    """The manifest says single_config_entry; no unique id is needed for that."""
    await _setup(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["type"] == "abort" and result["reason"] == "single_instance_allowed"


async def test_the_numbers_take_what_the_room_form_takes(hass: HomeAssistant) -> None:
    await _setup(hass)
    comfort = hass.states.get("number.thriftherm_badezimmer_comfort_temperature")
    setback = hass.states.get("number.thriftherm_badezimmer_setback_temperature")
    assert (comfort.attributes["min"], comfort.attributes["max"]) == (10.0, 28.0)
    assert (setback.attributes["min"], setback.attributes["max"]) == (5.0, 25.0)
    call = {"entity_id": "number.thriftherm_badezimmer_setback_temperature", "value": 8}
    await hass.services.async_call("number", "set_value", call, blocking=True)  # was refused: below 10
    assert hass.states.get("number.thriftherm_badezimmer_setback_temperature").state == "8.0"


async def test_a_found_value_the_user_emptied_is_not_offered_again(hass: HomeAssistant) -> None:
    """The search filled every empty field on every visit: a gas meter taken out came back with the next save."""
    entry = await _setup(hass)
    _boiler(hass)
    _gas_volume(hass, "sensor.gas_meter_volume")
    result = await _open(hass, entry, "boiler")
    shown = _prefilled(result)
    assert shown["gas_volume"] == "sensor.gas_meter_volume"  # found and offered
    answer = {key: value for key, value in shown.items() if key != "gas_volume"}  # the user empties it
    result = await hass.config_entries.options.async_configure(result["flow_id"], answer)
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert entry.options["gas_volume"] is None and entry.options["boiler_fill_declined"] == ["gas_volume"]

    result = await _open(hass, entry, "boiler")
    shown = _prefilled(result)
    assert "gas_volume" not in shown  # left empty, as the user left it
    assert shown["boiler_pump_running"] == entry.options["boiler_pump_running"]  # the rest is as stored
    by_hand = {**shown, "gas_volume": "sensor.gas_meter_volume"}
    result = await hass.config_entries.options.async_configure(result["flow_id"], by_hand)
    await hass.async_block_till_done()
    assert entry.options["gas_volume"] == "sensor.gas_meter_volume" and entry.options["boiler_fill_declined"] == []



def test_every_choice_of_the_heat_pump_tuning_has_its_wording():
    """A choice without its wording shows its key in the form."""
    import json
    from pathlib import Path

    from homeassistant.helpers.selector import SelectSelector

    component = Path(config_schema.__file__).parent
    selects = {
        str(marker): value.config for marker, value in config_schema.schema_heat_pump_tuning({}).schema.items()
        if isinstance(value, SelectSelector)
    }
    assert list(selects) == ["heat_pump_shortfall", "heat_pump_fan_stage"]
    for name in ("strings.json", "translations/en.json", "translations/de.json"):
        data = json.loads((component / name).read_text(encoding="utf-8"))
        for config in selects.values():
            worded = data["selector"][config["translation_key"]]["options"]
            assert list(worded) == list(config["options"]) and all(worded.values()), name
        described = data["options"]["step"]["midea_tuning"]["data_description"]
        assert set(selects) <= set(described) and all(described[k] for k in selects), name


def test_the_room_form_offers_the_longest_preheat_and_leaves_it_empty():
    keys = {str(k): k for k in config_schema._markers(config_schema.schema_room({}, False))}
    assert "preheat_max_min" in keys and keys["preheat_max_min"].default is vol.UNDEFINED
    filled = {str(k): k for k in config_schema._markers(config_schema.schema_room({"preheat_max_min": 45}, False))}
    assert filled["preheat_max_min"].description == {"suggested_value": 45}


def test_a_new_room_whose_name_ends_in_cool_is_refused() -> None:
    """Review 2026-11-13 (K13): its heating comfort would get the unique id of the cooling comfort of a room named
    without the ending ("Bad cool" and "Bad"). A room that has such a key already can still be saved."""
    room = {"name": "Bad cool", "temperature_sensor": "sensor.x", "comfort_temp": 21.0, "setback_temp": 17.0}
    assert config_schema.validate_room(room) == {"name": "room_name_ends_in_cool"}
    assert config_schema.validate_room({**room, "name": "Bad-Cool"}) == {"name": "room_name_ends_in_cool"}
    assert config_schema.validate_room({**room, "name": "Pool"}) == {}
    assert config_schema.validate_room({**room, "name": "Cool"}) == {}  # no room it could collide with
    assert config_schema.validate_room(room, room_key="bad_cool") == {}  # an existing room: told by a repair instead
    # the other way round: a new "Bad" beside a room that is "Bad cool" already
    there = [{"key": "bad_cool", "name": "Bad cool"}]
    assert config_schema.validate_room({**room, "name": "Bad"}, there) == {"name": "room_name_before_cool"}
    assert config_schema.validate_room({**room, "name": "Flur"}, there) == {}


async def test_a_room_that_ends_in_cool_already_can_still_be_saved_in_the_options(hass: HomeAssistant) -> None:
    """Set up before the form refused the name: its key stays, and saving it for any other reason is not blocked."""
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    _set_states(hass)
    data = _entry_data()
    data["rooms"][1].update({"key": "wohnen_cool", "name": "Wohnen cool"})
    entry = MockConfigEntry(domain=DOMAIN, data=data, unique_id=DOMAIN, title="Thriftherm")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    result = await _open(hass, entry, "rooms")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"room": "wohnen_cool", "action": "edit"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], _answer(result, {**_prefilled(result), "priority": 7}))

    assert result["type"] == "create_entry", result.get("errors")
    await hass.async_block_till_done()
    saved = next(r for r in entry.options["rooms"] if r["key"] == "wohnen_cool")
    assert saved["priority"] == 7


def test_the_refusal_and_the_repair_have_wording_in_every_language() -> None:
    import json
    from pathlib import Path

    component = Path(config_schema.__file__).parent
    for name in ("strings.json", "translations/en.json", "translations/de.json"):
        data = json.loads((component / name).read_text(encoding="utf-8"))
        for key in ("room_name_ends_in_cool", "room_name_before_cool"):
            assert data["config"]["error"][key] and data["options"]["error"][key], (name, key)
        issue = data["issues"]["room_names_collide"]
        assert "{room}" in issue["title"] + issue["description"] and "{other}" in issue["description"], name


def test_the_own_controller_on_the_opening_is_no_choice_any_more_a_test_may_force_a_way():
    """Review 2026-11-15 §3.5: way d is not offered; item 6: offset or corrected setpoint forced for a test."""
    schema = config_schema.schema_room({}, allow_add_another=False).schema["advanced"].schema.schema
    marker = next(m for m in schema if str(m) == "valve_control")
    assert list(schema[marker].config["options"]) == ["auto", "offset", "setpoint"]
    # a room stored with way d opens with the default, so that the form can be saved
    schema = config_schema.schema_room({"valve_control": "opening"}, allow_add_another=False)
    assert next(m for m in config_schema._markers(schema) if str(m) == "valve_control").default() == "auto"


async def test_status02_hwcmode_is_neither_found_nor_kept_as_hot_water_running(hass: HomeAssistant) -> None:
    """Status02 hwcmode is the hot water mode, not a run (0.8.1): the search leaves it out, and one stored before
    is not shown again, else the form, which takes binary sensors only, could not be saved."""
    entry = await _setup(hass, options={"boiler_hwc_mode": "sensor.heating_ebusd_bai_status02_hwcmode"})
    _boiler(hass)
    _add(hass, "sensor", "ebusd_bai_Status02_hwcmode")
    result = await _open(hass, entry, "boiler")
    shown = _prefilled(result)
    assert "boiler_hwc_mode" not in shown
    result = await hass.config_entries.options.async_configure(result["flow_id"], shown)
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert entry.options.get("boiler_hwc_mode") is None


# ------------------------------------------------------------------ room form under headings (0.8.1)
ROOM_OPEN = [
    "name", "temperature_sensor", "humidity_sensor", "window_sensors", "thermostat_or_valves",
    "schedule_entity", "comfort_temp", "setback_temp",
]
ROOM_SECTIONS = {
    "heat_pump": ["served_by_midea", "bathroom_drying_mode", "bathroom_drying_automatic", "cooling_schedule_entity"],
    "times": ["schedule_weekday", "schedule_weekend", "preheat_max_min", "second_schedule_entity"],
    "advanced": ["priority", "internal_gain_sensors", "thermostat_lead_k", "slow_heat_up", "valve_control"],
}


def _room_layout(schema) -> tuple[list[str], dict[str, list[str]]]:
    from homeassistant.data_entry_flow import section

    top, sections = [], {}
    for marker, value in schema.schema.items():
        if isinstance(value, section):
            sections[str(marker)] = [str(m) for m in value.schema.schema]
        else:
            top.append(str(marker))
    return top, sections


def test_the_room_form_shows_the_usual_open_and_folds_the_rare():
    """About 20 fields in one list: what every room needs stands open, the rest under folded headings."""
    top, sections = _room_layout(config_schema.schema_room({}, allow_add_another=True))
    assert top == [*ROOM_OPEN, "add_another"] and sections == ROOM_SECTIONS
    top, sections = _room_layout(config_schema.schema_room({}, allow_add_another=False, heat_pump=False))
    assert top == ROOM_OPEN and sections == {k: v for k, v in ROOM_SECTIONS.items() if k != "heat_pump"}
    folded = lambda cur: {  # noqa: E731
        str(m): v.options["collapsed"] for m, v in config_schema.schema_room(cur, False).schema.items() if str(m) in ROOM_SECTIONS
    }
    assert folded({}) == {"heat_pump": True, "times": True, "advanced": True}
    assert folded({"served_by_midea": True})["heat_pump"] is False  # a room the heat pump serves shows it


async def test_a_room_answered_under_headings_is_stored_flat(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    result = await _open(hass, entry, "rooms")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"room": "add-room", "action": "edit"})
    answer = {
        "name": "Flur", "temperature_sensor": "sensor.x", "comfort_temp": 20.0, "setback_temp": 16.0,
        "heat_pump": {"served_by_midea": False, "bathroom_drying_mode": False, "bathroom_drying_automatic": True},
        "times": {"schedule_weekday": "06:00-22:00", "schedule_weekend": "08:00-23:00"},
        "advanced": {"priority": 4, "thermostat_lead_k": 0.0, "slow_heat_up": True, "valve_control": "auto"},
    }
    result = await hass.config_entries.options.async_configure(result["flow_id"], answer)
    assert result["type"] == "create_entry", result.get("errors")
    await hass.async_block_till_done()
    room = next(r for r in entry.options["rooms"] if r["key"] == "flur")
    assert (room["priority"], room["schedule_weekday"], room["served_by_midea"]) == (4, "06:00-22:00", False)
    assert room["slow_heat_up"] is True
    from custom_components.thriftherm.adapters.config import room_configs_from_config

    flur = next(r for r in room_configs_from_config(entry.options["rooms"]) if r.key == "flur")
    assert flur.slow_heat_up is True
    assert not set(ROOM_SECTIONS) & set(room)


async def test_a_refused_field_under_a_folded_heading_is_told_above_the_form(hass: HomeAssistant) -> None:
    """A folded heading hides the message at its field: it stands at the top, and the answer is shown again."""
    entry = await _setup(hass)
    result = await _open(hass, entry, "rooms")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"room": "add-room", "action": "edit"})
    answer = {
        "name": "Flur", "temperature_sensor": "sensor.x", "comfort_temp": 20.0, "setback_temp": 16.0,
        "heat_pump": {}, "times": {"schedule_weekday": "6-22", "schedule_weekend": "08:00-23:00"}, "advanced": {},
    }
    result = await hass.config_entries.options.async_configure(result["flow_id"], answer)
    assert result["errors"] == {"base": "invalid_schedule"}
    shown = {str(m): m for m in config_schema._markers(result["data_schema"])}
    assert shown["schedule_weekday"].default() == "6-22" and shown["name"].default() == "Flur"


def test_every_field_and_heading_of_the_room_form_has_its_wording():
    import json
    from pathlib import Path

    component = Path(config_schema.__file__).parent
    for name in ("strings.json", "translations/en.json", "translations/de.json"):
        data = json.loads((component / name).read_text(encoding="utf-8"))
        for flow, add in (("config", True), ("options", False)):
            texts = data[flow]["step"]["room"]
            # the options form also words the indoor unit it offers with further air conditioners (test_heat_pump_units_form.py)
            units = [{"value": "1", "label": "First"}] if flow == "options" else ()
            top, sections = _room_layout(config_schema.schema_room({}, allow_add_another=add, units=units))
            assert list(texts["data"]) == top, (name, flow)
            assert {k: list(v["data"]) for k, v in texts["sections"].items()} == sections, (name, flow)
            assert all(v["name"] and all(v["data"].values()) for v in texts["sections"].values()), (name, flow)


# ------------------------------------------------------------------ one field for thermostat or valves (0.8.1)
def _register_valve(hass: HomeAssistant, object_id: str, platform: str = "mqtt") -> str:
    """A radiator valve itself, as Zigbee2MQTT or ZHA enter it."""
    from homeassistant.helpers import entity_registry as er

    return er.async_get(hass).async_get_or_create("climate", platform, object_id, suggested_object_id=object_id).entity_id


def _bathroom(entry) -> dict:
    return next(r for r in entry.options["rooms"] if r["key"] == "badezimmer")


async def test_a_better_thermostat_in_the_one_field_is_the_room_thermostat(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    _register_better_thermostat(hass, "bt_bath", "climate.bath_trv")
    await _edit_bathroom(hass, entry, thermostat_or_valves=["climate.bt_bath"])
    room = _bathroom(entry)
    assert room["climate_entity"] == "climate.bt_bath" and not room.get("valve_entities")
    assert "thermostat_or_valves" not in room


@pytest.mark.parametrize("platform", ["mqtt", "zha", "zwave_js", "homematicip_cloud"])
async def test_a_bare_valve_in_the_one_field_is_driven_directly(hass: HomeAssistant, platform: str) -> None:
    entry = await _setup(hass)
    valves = [_register_valve(hass, "bath_valve_1", platform), _register_valve(hass, "bath_valve_2", platform)]
    await _edit_bathroom(hass, entry, thermostat_or_valves=valves)
    room = _bathroom(entry)
    assert room["valve_entities"] == valves and not room.get("climate_entity")


async def test_two_room_thermostats_or_one_with_a_valve_are_refused(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    _register_better_thermostat(hass, "bt_bath", "climate.bath_trv")
    _register_better_thermostat(hass, "bt_bath_2", "climate.bath_trv_2")
    valve = _register_valve(hass, "bath_valve")
    result = await _submit_bathroom(hass, entry, thermostat_or_valves=["climate.bt_bath", valve])
    assert result["errors"] == {"thermostat_or_valves": "valves_and_thermostat"}
    result = await _submit_bathroom(hass, entry, thermostat_or_valves=["climate.bt_bath", "climate.bt_bath_2"])
    assert result["errors"] == {"thermostat_or_valves": "two_room_thermostats"}


async def test_a_stored_room_shows_its_thermostat_or_valves_in_the_one_field(hass: HomeAssistant) -> None:
    data = _entry_data()
    data["rooms"][0]["climate_entity"] = "climate.bt_bath"
    data["rooms"][1]["valve_entities"] = ["climate.living_valve_1", "climate.living_valve_2"]
    entry = await _setup(hass, options=data)
    for key, shown in (("badezimmer", ["climate.bt_bath"]), ("wohnzimmer", ["climate.living_valve_1", "climate.living_valve_2"])):
        result = await _open(hass, entry, "rooms")
        result = await hass.config_entries.options.async_configure(result["flow_id"], {"room": key, "action": "edit"})
        assert _prefilled(result)["thermostat_or_valves"] == shown
        assert not {"climate_entity", "valve_entities"} & set(_fields(result))


async def test_a_bare_valve_stored_as_thermostat_becomes_a_valve_when_the_room_is_saved(hass: HomeAssistant) -> None:
    """Wanted: as a thermostat it was left the window and everything else; nothing changes until the room is saved."""
    _set_states(hass)
    valve = _register_valve(hass, "bath_valve")
    data = _entry_data()
    data["rooms"][0]["climate_entity"] = valve
    entry = await _setup(hass, options=data)
    assert _bathroom(entry)["climate_entity"] == valve
    result = await _open(hass, entry, "rooms")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"room": "badezimmer", "action": "edit"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], _answer(result, _prefilled(result)))
    assert result["type"] == "create_entry", result.get("errors")
    await hass.async_block_till_done()
    room = _bathroom(entry)
    assert room["valve_entities"] == [valve] and "climate_entity" not in room


def test_the_switches_that_release_writing_say_what_off_means_and_the_heat_pump_step_where_its_room_is_set():
    """Audit 2026-12: "observe only" was said in the label alone, at the foot of a long form; the room the heat pump
    stands in cannot be chosen before rooms exist, and the first setup did not say where it is chosen later."""
    import json
    from pathlib import Path

    component = Path(config_schema.__file__).parent
    for name in ("strings.json", "translations/en.json", "translations/de.json"):
        texts = json.loads((component / name).read_text(encoding="utf-8"))
        for flow, step, key in (
            ("config", "boiler", "boiler_allow_active_control"),
            ("options", "boiler", "boiler_allow_active_control"),
            ("options", "midea_tuning", "midea_allow_active_control"),
        ):
            assert texts[flow]["step"][step]["data_description"].get(key), (name, flow, step, key)
        first_setup = texts["config"]["step"]["midea"]["description"]
        assert ("after the rooms" in first_setup) or ("nach dem Anlegen der Räume" in first_setup), name
