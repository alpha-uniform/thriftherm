"""English object ids per translation key.

Home Assistant derives entity ids from the translated name in the system
language, so a German installation got `sensor.thriftherm_gunstigere_warmequelle`
and an English one something else entirely. Fixing the object id makes ids
identical everywhere — docs, issues and examples then work for everyone —
while display names still follow the user's language.

Generated from translations/en.json; tests/test_entity_ids.py keeps them in step.
"""

from __future__ import annotations

from typing import Final

# Ids kept when the English name was made clearer later: they stand in people's dashboards and automations.
KEPT_IDS: Final[dict[tuple[str, str], str]] = {
    ("sensor", "room_demand"): "heat_demand",  # 0.8.2: "Heat demand (internal estimate)"
    # a further heat pump unit's entities sit on its own device and are named after what they are there; the object id
    # carries the unit's key in front (entity.UnitEntity): sensor.thriftherm_heat_pump_2_command
    ("sensor", "heat_pump_unit_command"): "command",
    ("sensor", "heat_pump_unit_cop"): "cop",
    ("binary_sensor", "heat_pump_unit_blocked"): "blocked",
    ("binary_sensor", "heat_pump_unit_defrost_suspected"): "defrost_or_icing_suspected",
    ("binary_sensor", "heat_pump_unit_heating_available"): "available_for_heating",
    ("sensor", "heat_pump_unit_run_state"): "run_state",
    ("sensor", "heat_pump_unit_thermal_power"): "thermal_power",
    ("sensor", "heat_pump_unit_electrical_power"): "electrical_power",
    ("sensor", "heat_pump_unit_measured_cop"): "measured_cop",
}

OBJECT_IDS: Final[dict[str, dict[str, str]]] = {
    "sensor": {
        "midea_cop": "heat_pump_cop",
        "midea_thermal_power": "heat_pump_thermal_power",
        "midea_electrical_power": "heat_pump_electrical_power",
        "midea_airflow_estimate": "heat_pump_airflow_estimate",
        "midea_cost_per_kwh_thermal": "heat_cost_per_kwh_heat_pump",
        "gas_cost_per_kwh_thermal": "heat_cost_per_kwh_boiler",
        "break_even_cop": "break_even_cop",
        "cheaper_source": "cheaper_heat_source",
        "gas_power": "gas_power",
        "gas_energy": "gas_energy",
        "gas_energy_heating": "gas_for_heating",
        "gas_energy_hot_water": "gas_for_hot_water",
        "boiler_thermal_power_estimate": "boiler_thermal_power_estimate",
        "boiler_delta_t": "boiler_flow_return_spread",
        "boiler_burner_share": "boiler_burner_share",
        "boiler_starts_today": "boiler_heating_starts_today",
        "active_source_advice": "recommended_heat_source",
        "decision_reason": "decision_reason",
        "automation_state": "automation_state",
        "safety_state": "safety_state",
        "midea_run_state": "heat_pump_run_state",
        "outdoor_temperature": "outdoor_temperature_selected_source",
        "room_target": "target_temperature",
        "room_deviation": "deviation_from_target",
        "room_demand": "heat_demand",
        "room_trend": "temperature_trend",
        "room_dew_point": "dew_point",
        "room_abs_humidity": "absolute_humidity",
        "midea_command": "heat_pump_command",
        "heat_pump_unit_command": "command",
        "heat_pump_unit_cop": "cop",
        "heat_pump_unit_run_state": "run_state",
        "heat_pump_unit_thermal_power": "thermal_power",
        "heat_pump_unit_electrical_power": "electrical_power",
        "heat_pump_unit_measured_cop": "measured_cop",
        "boiler_command": "boiler_command",
        "boiler_state": "boiler_state",
        "boiler_flow_setpoint": "boiler_flow_setpoint_planned",
        "room_thermostat_plan": "thermostat_plan",
        "learning_state": "learning_state",
        "balancing_run": "balancing_run",
    },
    "binary_sensor": {
        "boiler_heating_active": "boiler_space_heating_active",
        "boiler_hwc_active": "boiler_hot_water_active",
        "boiler_available": "boiler_data_available",
        "midea_blocked": "heat_pump_blocked_for_heating",
        "midea_heating_available": "heat_pump_available_for_heating",
        "heat_pump_unit_blocked": "blocked",
        "heat_pump_unit_defrost_suspected": "defrost_or_icing_suspected",
        "heat_pump_unit_heating_available": "available_for_heating",
        "room_window_open": "window_open",
        "room_heating_allowed": "heating_allowed",
        "defrost_suspected": "defrost_or_icing_suspected",
        "override_active": "override_active",
        "room_drying_mode": "drying_mode",
    },
    "select": {
        "mode": "operating_mode",
        "midea_control": "heat_pump_control",
        "boiler_control": "boiler_control",
        "boiler_pump_mode": "boiler_pump_mode_d_18",
        "room_control": "room_control",
        "season": "season",
        "schedule": "schedule",
    },
    "button": {
        "room_boost": "quick_heat_up",
        "room_drying": "dry_now",
        "resume_automatic": "back_to_automatic",
        "balancing_start": "start_balancing_run",
        "balancing_stop": "stop_balancing_run",
    },
    "datetime": {
        "away_return": "planned_return",
    },
    "number": {
        "room_comfort_temp": "comfort_temperature",
        "room_setback_temp": "setback_temperature",
        "room_cool_comfort_temp": "cooling_comfort_temperature",
        "room_cool_outside_temp": "cooling_outside_schedule_temperature",
    },
    "climate": {
        "room_climate": "room_climate",
    },
}
