"""Constants for Thriftherm integration."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "thriftherm"
PLATFORMS: Final = ["sensor", "binary_sensor", "select", "button", "number", "datetime"]
COOLING_PLATFORMS: Final = ["climate"]  # the room climate of every room (docs/PHASE12_COOLING.md §3.6), since 2026-11-17
STORAGE_KEY: Final = "thriftherm.learning"
STORAGE_VERSION: Final = 1
# Minor: an older version with the same major version still loads the store (see persistence.migrate_store).
STORAGE_MINOR_VERSION: Final = 2

UPDATE_INTERVAL_S: Final = 60

# ---------------------------------------------------------------------------
# Operating modes
# ---------------------------------------------------------------------------
MODE_AUTO: Final = "auto"
MODE_BOILER_ONLY: Final = "boiler_only"
MODE_HEAT_PUMP_ONLY: Final = "midea_only"
MODE_OFF: Final = "off"
MODE_AWAY: Final = "away"
MODES: Final = [MODE_AUTO, MODE_BOILER_ONLY, MODE_HEAT_PUMP_ONLY, MODE_OFF, MODE_AWAY]

SOURCE_BOILER: Final = "boiler"
SOURCE_HEAT_PUMP: Final = "midea"
SOURCE_BOTH: Final = "both"
SOURCE_NONE: Final = "none"
SOURCE_UNKNOWN: Final = "unknown"

SAFETY_OK: Final = "ok"
SAFETY_DEGRADED: Final = "degraded"
SAFETY_FALLBACK: Final = "fallback"

AUTOMATION_OBSERVING: Final = "observing"
AUTOMATION_PLANNING: Final = "planning"
AUTOMATION_ACTIVE: Final = "active"

# Control modes shared by heat pump, boiler and room control. "shadow" computes and logs commands without sending them.
CTRL_OFF: Final = "off"
CTRL_SHADOW: Final = "shadow"
CTRL_ACTIVE: Final = "active"

# Planned Midea state published by the command sensor
HEAT_PUMP_PLAN_HEAT: Final = "heat"
HEAT_PUMP_PLAN_OFF: Final = "off"
HEAT_PUMP_PLAN_HANDS_OFF: Final = "hands_off"
HEAT_PUMP_PLAN_DISABLED: Final = "disabled"
HEAT_PUMP_PLAN_COOL: Final = "cool"  # cooling, docs/PHASE12_COOLING.md
HEAT_PUMP_PLANS: Final = [
    HEAT_PUMP_PLAN_HEAT, HEAT_PUMP_PLAN_OFF, HEAT_PUMP_PLAN_HANDS_OFF, HEAT_PUMP_PLAN_DISABLED, HEAT_PUMP_PLAN_COOL
]

# Boiler control (Phase 8): same three control modes as the Midea
BOILER_PLAN_HEAT: Final = "heat"
BOILER_PLAN_BLOCK: Final = "block"
BOILER_PLAN_HANDS_OFF: Final = "hands_off"
BOILER_PLAN_DISABLED: Final = "disabled"
BOILER_PLANS: Final = [BOILER_PLAN_HEAT, BOILER_PLAN_BLOCK, BOILER_PLAN_HANDS_OFF, BOILER_PLAN_DISABLED]

# Room control via the room thermostats
ROOM_PLAN_SET: Final = "set"
ROOM_PLAN_HOLD: Final = "hold"
ROOM_PLAN_HANDS_OFF: Final = "hands_off"
ROOM_PLAN_DISABLED: Final = "disabled"
ROOM_PLANS: Final = [ROOM_PLAN_SET, ROOM_PLAN_HOLD, ROOM_PLAN_HANDS_OFF, ROOM_PLAN_DISABLED]

# ---------------------------------------------------------------------------
# Config keys – general / prices
# ---------------------------------------------------------------------------
CONF_SYSTEM_TYPE: Final = "system_type"
SYSTEM_GAS: Final = "gas"  # own gas or oil boiler, consumption billed by meter
SYSTEM_DISTRICT: Final = "district"  # central heating / district heat, billed per kWh with an allocation key
SYSTEM_NONE: Final = "none"  # no central heat source: heat pump and room control only
SYSTEM_TYPES: Final = (SYSTEM_GAS, SYSTEM_DISTRICT, SYSTEM_NONE)
DEFAULT_SYSTEM_TYPE: Final = SYSTEM_GAS

CONFIG_VERSION: Final = 4  # 3: everything in the options, data empty; 4: no setpoint offset, no "follows the rooms"

CONF_ELECTRICITY_PRICE: Final = "electricity_price"
CONF_GAS_PRICE: Final = "gas_price"
# optional sensors that give the price live (a dynamic or monthly index tariff);
# the typed price stands in while they cannot be read
CONF_ELECTRICITY_PRICE_ENTITY: Final = "electricity_price_entity"
CONF_GAS_PRICE_ENTITY: Final = "gas_price_entity"
CONF_BOILER_EFFICIENCY: Final = "boiler_efficiency"
CONF_BOILER_EFFICIENCY_BY_RETURN: Final = "boiler_efficiency_by_return"  # a condensing boiler, issue #14
CONF_GAS_CALORIFIC_VALUE: Final = "gas_calorific_value_kwh_m3"
CONF_GAS_Z_FACTOR: Final = "gas_z_factor"

DEFAULT_ELECTRICITY_PRICE: Final = 0.306
DEFAULT_GAS_PRICE: Final = 0.0889
DEFAULT_BOILER_EFFICIENCY: Final = 0.84
DEFAULT_BOILER_EFFICIENCY_BY_RETURN: Final = False
DEFAULT_GAS_CALORIFIC_VALUE: Final = 11.45
DEFAULT_GAS_Z_FACTOR: Final = 0.9381

# District heating: the German Heizkostenverordnung splits the building's heat
# bill into a consumption share and a floor-area share. Only the consumption
# share reacts to what this flat actually uses; of the area share this flat
# carries its ownership fraction (Miteigentumsanteil). Saving one kWh therefore
# saves less than the headline price, which raises the break-even COP.
CONF_HEAT_PRICE: Final = "heat_price"
CONF_HEAT_CONSUMPTION_SHARE: Final = "heat_consumption_share_pct"
CONF_HEAT_OWNERSHIP_SHARE: Final = "heat_ownership_share_pct"

DEFAULT_HEAT_PRICE: Final = 0.12
DEFAULT_HEAT_CONSUMPTION_SHARE: Final = 70.0
DEFAULT_HEAT_OWNERSHIP_SHARE: Final = 0.0

# ---------------------------------------------------------------------------
# Config keys – boiler (ebusd) and gas meter
# ---------------------------------------------------------------------------
CONF_BOILER_FLOW_TEMP: Final = "boiler_flow_temp"
CONF_BOILER_RETURN_TEMP: Final = "boiler_return_temp"
CONF_BOILER_PUMP_STATE: Final = "boiler_pump_state"
# ebusd "Status01" calls its last field the pump, but it follows the heating demand: measured
# 2026-09-18 it read "off" while the pump ran audibly. The real pump is ebusd "WP" (d.10).
CONF_BOILER_PUMP_RUNNING: Final = "boiler_pump_running"
CONF_BOILER_STATE_NUMBER: Final = "boiler_state_number"  # ebusd "Statenumber": the S.xx on the display
# what the boiler's own status code says it burns for
BOILER_REPORTS_HEATING: Final = "heating"
BOILER_REPORTS_HOT_WATER: Final = "hot_water"
BOILER_REPORTS_FAULT: Final = "fault"
# overrun or burner lockout after a heating run: no gas, and the circuit is cooling back
BOILER_REPORTS_HEATING_AFTER: Final = "heating_after"
CONF_BOILER_HWC_MODE: Final = "boiler_hwc_mode"
CONF_BOILER_SIGNAL: Final = "boiler_signal"
# A boiler addressed through entities instead of ebusd (an OpenTherm gateway on an ESP, any
# integration that offers the two): a number for the flow setpoint and a switch for the heating.
# With both chosen nothing goes to ebusd.
CONF_BOILER_FLOW_SETPOINT_ENTITY: Final = "boiler_flow_setpoint_entity"
CONF_BOILER_HEATING_ENABLE_ENTITY: Final = "boiler_heating_enable_entity"
CONF_BOILER_REPEAT_FLOW: Final = "boiler_repeat_flow"  # send the flow every minute, as EMS-ESP needs it (issue #16)
CONF_BOILER_FLAME: Final = "boiler_flame"  # binary sensor: the burner is on
CONF_BOILER_CIRCULATION_L_H: Final = "boiler_circulation_l_h"
CONF_GAS_VOLUME: Final = "gas_volume"
CONF_GAS_FLOW: Final = "gas_flow"
CONF_BOILER_NOMINAL_INPUT_KW: Final = "boiler_nominal_input_kw"
CONF_BOILER_PUMP_POWER_W: Final = "boiler_pump_power_w"  # the heating pump: its electricity joins the price of boiler heat
# boiler fields the search had a value for and the user emptied all the same: not suggested again
CONF_BOILER_FILL_DECLINED: Final = "boiler_fill_declined"

DEFAULT_BOILER_CIRCULATION_L_H: Final = 860.0

# Boiler control via ebusd SetMode
CONF_BOILER_EBUS_CIRCUIT: Final = "boiler_ebus_circuit"
CONF_BOILER_PROFILE: Final = "boiler_profile"  # key into boiler_profiles.PROFILES; absent means Vaillant bai
CONF_BOILER_CURVE_COLD: Final = "boiler_curve_flow_at_minus10"
CONF_BOILER_CURVE_WARM: Final = "boiler_curve_flow_at_plus15"
CONF_BOILER_FLOW_MIN: Final = "boiler_flow_min"
CONF_BOILER_FLOW_MAX: Final = "boiler_flow_max"
CONF_BOILER_HOT_WATER_STANDBY: Final = "boiler_hot_water_standby"
CONF_BOILER_HOT_WATER_SCHEDULE: Final = "boiler_hot_water_schedule"  # schedule helper: hot water loaded in its blocks
CONF_BOILER_HOT_WATER_TEMP: Final = "boiler_hot_water_temp"  # everyday cylinder temperature; unset: the knob
CONF_BOILER_LEGIONELLA_DAY: Final = "boiler_legionella_day"  # off, daily or a weekday (engines/hot_water.py)
CONF_BOILER_LEGIONELLA_TIME: Final = "boiler_legionella_time"
CONF_BOILER_CYLINDER_TEMP: Final = "boiler_cylinder_temp"
CONF_BOILER_MAKES_HOT_WATER: Final = "boiler_makes_hot_water"  # off: a boiler for heating only (issue #11)
CONF_BOILER_CONDENSING: Final = "boiler_condensing"  # a condensing boiler: sent less above the curve at its limit
CONF_BOILER_HEAT_UP_RATE: Final = "boiler_heat_up_rate_k_h"
CONF_BOILER_SPREAD_MIN_ROOM_SHARE: Final = "boiler_spread_min_room_share"
CONF_BOILER_ALLOW_ACTIVE: Final = "boiler_allow_active_control"

DEFAULT_BOILER_EBUS_CIRCUIT: Final = "bai"
DEFAULT_BOILER_CURVE_COLD: Final = 55.0
DEFAULT_BOILER_CURVE_WARM: Final = 30.0
DEFAULT_BOILER_FLOW_MIN: Final = 30.0  # minimum of the atmoTEC (d.05)
DEFAULT_BOILER_FLOW_MAX: Final = 60.0  # below d.71 (75 °C)
DEFAULT_BOILER_REPEAT_FLOW: Final = False  # some gateways store every value they are sent
DEFAULT_BOILER_HOT_WATER_STANDBY: Final = True  # what the boiler does without us
LEGIONELLA_DAYS: Final = ("off", "daily", "mon", "tue", "wed", "thu", "fri", "sat", "sun")
DEFAULT_BOILER_LEGIONELLA_DAY: Final = "off"
DEFAULT_BOILER_LEGIONELLA_TIME: Final = "04:00:00"
DEFAULT_BOILER_MAKES_HOT_WATER: Final = True
DEFAULT_BOILER_CONDENSING: Final = True  # most boilers sold are; an old one is unticked
DEFAULT_BOILER_HEAT_UP_RATE: Final = 0.0  # off: the flow as before, curve and demand boost
DEFAULT_BOILER_SPREAD_MIN_ROOM_SHARE: Final = 0.5
DEFAULT_BOILER_ALLOW_ACTIVE: Final = False

# ---------------------------------------------------------------------------
# Config keys – Midea
# ---------------------------------------------------------------------------
CONF_HEAT_PUMP_CLIMATE: Final = "midea_climate"
CONF_HEAT_PUMP_POWER: Final = "midea_power"
CONF_HEAT_PUMP_INTAKE_TEMP: Final = "midea_intake_temp"
CONF_HEAT_PUMP_INTAKE_RH: Final = "midea_intake_rh"
CONF_HEAT_PUMP_OUTLET_TEMP: Final = "midea_outlet_temp"
CONF_HEAT_PUMP_AIRFLOW_CURVE: Final = "midea_airflow_curve"
# Further heat pumps (docs/PHASE14_HEAT_PUMP_GROUPS.md): the first group (outdoor unit) and the first unit (indoor unit) are
# "1" and come from the flat midea_* keys above; these lists hold the FURTHER ones, read by adapters/config.heat_pump_layout.
# A unit row: key, name, climate, group (the key of the group it belongs to). A group row: key, name, and the COP profile,
# the COP correction and the least outdoor temperature of the group (the same keys as the flat ones; a missing value is
# the default, and for the least outdoor temperature the first group's).
CONF_HEAT_PUMP_UNITS: Final = "heat_pump_units"
CONF_HEAT_PUMP_GROUPS: Final = "heat_pump_groups"
FIRST_HEAT_PUMP_KEY: Final = "1"  # the key of the first group and of the first unit

# ---------------------------------------------------------------------------
# Config keys – outdoor
# ---------------------------------------------------------------------------
CONF_OUTDOOR_TEMP_SENSORS: Final = "outdoor_temp_sensors"
CONF_OUTDOOR_RH_SENSOR: Final = "outdoor_rh_sensor"
CONF_WEATHER_ENTITY: Final = "weather_entity"

# ---------------------------------------------------------------------------
# Config keys – rooms
# ---------------------------------------------------------------------------
CONF_ROOMS: Final = "rooms"
CONF_ROOM_KEY: Final = "key"
CONF_ROOM_NAME: Final = "name"
CONF_ROOM_PRIORITY: Final = "priority"
CONF_ROOM_PREHEAT_MAX_MIN: Final = "preheat_max_min"  # longest preheat of a room; absent: four hours (PREHEAT_LEAD_MAX_S)
CONF_ROOM_TEMP: Final = "temperature_sensor"
CONF_ROOM_HUMIDITY: Final = "humidity_sensor"
CONF_ROOM_WINDOWS: Final = "window_sensors"
CONF_ROOM_CLIMATE: Final = "climate_entity"
# the room's radiator valves, driven by Thriftherm without a room thermostat in between (docs/PHASE13_VALVES.md)
CONF_ROOM_VALVES: Final = "valve_entities"
# how the valves of a room driven directly are controlled: the most exact way each can take, or Thriftherm's own
# controller on their opening (docs/PHASE13_VALVES.md §3.4, a preview)
CONF_ROOM_VALVE_CONTROL: Final = "valve_control"
VALVE_CONTROL_AUTO: Final = "auto"
VALVE_CONTROL_OPENING: Final = "opening"  # way d, no choice in the form since 2026-11-15; a value stored still applies
# a way forced for a test (review 2026-11-15 item 6): the offset (b) or the corrected setpoint (c)
VALVE_CONTROL_OFFSET: Final = "offset"
VALVE_CONTROL_SETPOINT: Final = "setpoint"
# how far above the room's target its thermostat is asked for while the boiler runs for the room (docs/PHASE13_VALVES.md §6)
CONF_ROOM_LEAD_K: Final = "thermostat_lead_k"
CONF_ROOM_SLOW_HEAT_UP: Final = "slow_heat_up"  # it may heat up slowly, never driving the flow (plan Abgleich §6a)
CONF_ROOM_HEAT_PUMP: Final = "served_by_midea"
CONF_ROOM_HEAT_PUMP_UNIT: Final = "heat_pump_unit"  # the key of the unit that serves the room; missing: the first
CONF_ROOM_GAIN_SENSORS: Final = "internal_gain_sensors"
CONF_ROOM_COMFORT_TEMP: Final = "comfort_temp"
CONF_ROOM_SETBACK_TEMP: Final = "setback_temp"
CONF_ROOM_SCHEDULE_WEEKDAY: Final = "schedule_weekday"
CONF_ROOM_SCHEDULE_WEEKEND: Final = "schedule_weekend"
CONF_ROOM_DRYING: Final = "bathroom_drying_mode"
CONF_ROOM_DRYING_AUTO: Final = "bathroom_drying_automatic"  # start by itself after a shower; off: only with the button
CONF_ROOM_SCHEDULE_ENTITY: Final = "schedule_entity"

ROOM_TEMP_RANGES: Final = {"comfort": (10.0, 28.0), "setback": (5.0, 25.0)}  # the room form and the number entities
DEFAULT_ROOM_COMFORT_TEMP: Final = 20.0
DEFAULT_ROOM_LEAD_K: Final = 0.5
ROOM_LEAD_MAX_K: Final = 1.0
DEFAULT_ROOM_SETBACK_TEMP: Final = 17.0
DEFAULT_SCHEDULE_WEEKDAY: Final = "06:00-22:00"
DEFAULT_SCHEDULE_WEEKEND: Final = "08:00-23:00"

# ---------------------------------------------------------------------------
# Config keys – control parameters (all editable in options flow)
# ---------------------------------------------------------------------------
CONF_SENSOR_MAX_AGE_MIN: Final = "sensor_max_age_min"
# room sensors that report only on a change (Shelly H&T: 1 K or 1 %): room temperatures hold up to the max. sensor age
CONF_ROOM_SENSORS_ON_CHANGE: Final = "room_sensors_report_on_change"
CONF_WINDOW_GRACE_S: Final = "window_grace_s"
# what a valve driven directly does while its window is open: off (the default, as Better and Versatile Thermostat do)
# or the frost limit (docs/PHASE13_VALVES.md §5.1)
CONF_WINDOW_VALVE_ACTION: Final = "window_valve_action"
# the band of a room's call for the boiler (engines/heat_call.py), a setting since 2026-11-15, named as Home Assistant's
# generic thermostat names it (review 2026-11-15 §3.8): the call begins this far below the target and ends this far above
CONF_TOLERANCE_BELOW_K: Final = "tolerance_below_k"
CONF_TOLERANCE_ABOVE_K: Final = "tolerance_above_k"
WINDOW_VALVE_OFF: Final = "off"
WINDOW_VALVE_FROST: Final = "frost"
CONF_FROST_TEMP: Final = "frost_protection_temp"
CONF_AWAY_TEMP: Final = "away_temp"
CONF_AWAY_RETURN_PERSONS: Final = "away_return_persons"  # person.* whose arrival home ends away mode
CONF_DEMAND_FULL_DELTA: Final = "demand_full_delta_k"
CONF_TREND_WEIGHT_H: Final = "trend_weight_h"
CONF_GAIN_THRESHOLD_W: Final = "internal_gain_threshold_w"
CONF_GAIN_FACTOR: Final = "internal_gain_factor_per_w"
CONF_BREAK_EVEN_MARGIN_ON: Final = "break_even_margin_on"
CONF_BREAK_EVEN_MARGIN_OFF: Final = "break_even_margin_off"
CONF_HEAT_PUMP_MIN_OUTDOOR_TEMP: Final = "midea_min_outdoor_temp"
CONF_COP_WARMUP_S: Final = "cop_warmup_s"
CONF_COP_MIN_POWER_W: Final = "cop_min_power_w"
CONF_COP_MIN_DELTA_T: Final = "cop_min_delta_t_k"
CONF_COP_MIN_SAMPLES: Final = "cop_min_samples"
CONF_COP_OUTLET_MAX_AGE_MIN: Final = "cop_outlet_max_age_min"
CONF_COP_INTAKE_MAX_AGE_MIN: Final = "cop_intake_max_age_min"
CONF_HEAT_PUMP_DUCT_FACTOR: Final = "midea_duct_factor"
CONF_HEAT_PUMP_COP_PROFILE: Final = "heat_pump_cop_profile"  # engines/cop_profiles.py
CONF_HEAT_PUMP_COP_CORRECTION: Final = "heat_pump_cop_correction_pct"  # shifts the estimate, never what the unit measured
CONF_HEAT_PUMP_ROOM: Final = "midea_room"  # room the unit itself stands in
# what the user calls the first indoor unit and the first outdoor unit; empty: the friendly name of the climate entity
CONF_HEAT_PUMP_NAME: Final = "midea_name"
CONF_HEAT_PUMP_GROUP_NAME: Final = "midea_group_name"
CONF_COP_SETTLE_MAX_K_PER_MIN: Final = "cop_settle_max_k_per_min"
CONF_ICING_BLOCK_MIN: Final = "icing_block_min"
CONF_DEFROST_COIL_RISE_K: Final = "defrost_coil_rise_k"
CONF_DEFROST_MAX_CYCLES_90MIN: Final = "defrost_max_cycles_90min"
CONF_ICING_COIL_DEPRESSION_K: Final = "icing_coil_depression_k"
CONF_DRYING_TARGET_TEMP: Final = "drying_target_temp"
CONF_DRYING_ABS_HUMIDITY_RISE: Final = "drying_abs_humidity_rise_g_m3"
CONF_DRYING_MAX_MIN: Final = "drying_max_min"
CONF_AWAY_DEWPOINT_MARGIN: Final = "away_dewpoint_margin_k"
CONF_PREHEAT_MARGIN_MIN: Final = "preheat_margin_min"
CONF_DEFAULT_HEAT_RATE_RADIATOR: Final = "default_heat_rate_radiator_k_h"
CONF_DEFAULT_HEAT_RATE_HEAT_PUMP: Final = "default_heat_rate_midea_k_h"
CONF_OVERRIDE_DEFAULT_MIN: Final = "override_default_min"
CONF_HEAT_PUMP_MIN_RUN_MIN: Final = "midea_min_run_min"
CONF_HEAT_PUMP_MIN_OFF_MIN: Final = "midea_min_off_min"
CONF_HEAT_PUMP_FAN_RUN_ON_MIN: Final = "midea_fan_run_on_min"  # fan only before switching off; 0: off at once
CONF_BOOST_DURATION_MIN: Final = "boost_duration_min"
CONF_HEAT_PUMP_LEARNING_RUNS: Final = "midea_learning_runs"
CONF_HEAT_PUMP_ALLOW_ACTIVE: Final = "midea_allow_active_control"
CONF_HEAT_PUMP_PUSH_LEVEL: Final = "heat_pump_push_level"  # how hard "pushes first" pushes; a unit row has it too
CONF_HEAT_PUMP_SHORTFALL: Final = "heat_pump_shortfall"  # when the heat pump alone is not enough
# cooling with the heat pump (docs/PHASE12_COOLING.md)
# Hidden until it is measured on a real unit in summer 2027: no option, no entity, a stored option has no effect.
COOLING_PREVIEW: Final = False
CONF_HEAT_PUMP_COOLING_ALLOWED: Final = "heat_pump_cooling_allowed"
CONF_COOL_AWAY_TEMP: Final = "cool_away_temp"
CONF_COOL_FLOOR_TEMP: Final = "cool_floor_temp"
CONF_HEAT_PUMP_COOL_SHORTFALL: Final = "heat_pump_cool_shortfall"  # a room that stays too warm: turned up, or quiet
CONF_HEAT_PUMP_COOL_FAN_STAGE: Final = "heat_pump_cool_fan_stage"
CONF_ROOM_COOLING_SCHEDULE_ENTITY: Final = "cooling_schedule_entity"
# a second schedule per room (simon42 #29, 2026-12-12), chosen for all rooms at once: all day at home, holidays, …
CONF_ROOM_SECOND_SCHEDULE_ENTITY: Final = "second_schedule_entity"
SCHEDULE_NORMAL: Final = "normal"
SCHEDULE_SECOND: Final = "second"
SCHEDULE_CHOICES: Final = [SCHEDULE_NORMAL, SCHEDULE_SECOND]
# stage 2 (docs/PHASE12_COOLING.md §20): cheap power, and the season chosen by how the rooms behave without heating or cooling
CONF_COOLING_CHEAP_POWER_ENTITY: Final = "cooling_cheap_power_entity"
CONF_COOLING_CHEAP_POWER_K: Final = "cooling_cheap_power_k"
CONF_COOLING_SEASON_FROM_C: Final = "cooling_season_from_c"
CONF_HEATING_SEASON_FROM_C: Final = "heating_season_from_c"
CONF_COOLING_SEASON_VETO_C: Final = "cooling_season_veto_c"
DEFAULT_COOLING_CHEAP_POWER_K: Final = 1.0
DEFAULT_COOLING_SEASON_FROM_C: Final = 18.0
DEFAULT_HEATING_SEASON_FROM_C: Final = 14.0
DEFAULT_COOLING_SEASON_VETO_C: Final = 12.0
CHEAP_POWER_DOMAINS: Final = ["binary_sensor", "input_boolean", "switch"]
CONF_HEAT_PUMP_FAN_STAGE: Final = "heat_pump_fan_stage"  # its fan stage in normal operation
# preview (#17): switch off instead of resting when the pause will be long, and what a rest draws (empty: learned)
CONF_HEAT_PUMP_OFF_BY_FORECAST: Final = "heat_pump_off_by_forecast"
CONF_HEAT_PUMP_REST_DRAW: Final = "heat_pump_rest_draw_w"
CONF_ROOM_ALLOW_ACTIVE: Final = "room_allow_active_control"
CONF_ROOM_ECHO_FILTER: Final = "room_echo_filter"  # ignore late radio echoes of Better Thermostat

# Zigbee room sensors report only on change; in a room at steady temperature
# three silent hours are normal (measured 2026-09-13, living room). A shorter
# limit discards a working sensor and falls back to the thermostat's own
# reading next to the radiator. A dead device shows up as unavailable anyway.
DEFAULT_SENSOR_MAX_AGE_MIN: Final = 720
DEFAULT_ROOM_SENSORS_ON_CHANGE: Final = False  # off: room temperatures hold six hours at most, as before 0.7.4
DEFAULT_WINDOW_GRACE_S: Final = 90
DEFAULT_FROST_TEMP: Final = 7.0
DEFAULT_AWAY_TEMP: Final = 15.0
DEFAULT_DEMAND_FULL_DELTA: Final = 2.0
DEFAULT_TREND_WEIGHT_H: Final = 0.5
DEFAULT_GAIN_THRESHOLD_W: Final = 150.0
DEFAULT_GAIN_FACTOR: Final = 0.001
DEFAULT_BREAK_EVEN_MARGIN_ON: Final = 0.10
DEFAULT_BREAK_EVEN_MARGIN_OFF: Final = 0.05
DEFAULT_HEAT_PUMP_MIN_OUTDOOR_TEMP: Final = -10.0  # manufacturer heating limit (midea.com)
DEFAULT_COP_WARMUP_S: Final = 600
DEFAULT_COP_MIN_POWER_W: Final = 150.0
DEFAULT_COP_MIN_DELTA_T: Final = 3.0
DEFAULT_COP_MIN_SAMPLES: Final = 12
# These sensors report on a change of 0.2 degrees, and Home Assistant drops their hourly report of an unchanged
# value: in steady heating 27 minutes without a report at the outlet, 108 at the intake (2026-10-31 to 11-02).
DEFAULT_COP_OUTLET_MAX_AGE_MIN: Final = 60
DEFAULT_COP_INTAKE_MAX_AGE_MIN: Final = 180
DEFAULT_HEAT_PUMP_DUCT_FACTOR: Final = 1.0
DEFAULT_HEAT_PUMP_COP_PROFILE: Final = "none"
DEFAULT_HEAT_PUMP_COP_CORRECTION: Final = 0
HEAT_PUMP_COP_CORRECTION_MAX: Final = 40.0  # percent, either way
DEFAULT_COP_SETTLE_MAX_K_PER_MIN: Final = 0.5
DEFAULT_ICING_BLOCK_MIN: Final = 120
DEFAULT_DEFROST_COIL_RISE_K: Final = 5.0
DEFAULT_DEFROST_MAX_CYCLES_90MIN: Final = 3
DEFAULT_ICING_COIL_DEPRESSION_K: Final = 8.0
DEFAULT_DRYING_TARGET_TEMP: Final = 22.0
DEFAULT_DRYING_ABS_HUMIDITY_RISE: Final = 2.5
DEFAULT_DRYING_MAX_MIN: Final = 60
DEFAULT_AWAY_DEWPOINT_MARGIN: Final = 3.0
DEFAULT_PREHEAT_MARGIN_MIN: Final = 20
DEFAULT_DEFAULT_HEAT_RATE_RADIATOR: Final = 0.8
DEFAULT_DEFAULT_HEAT_RATE_HEAT_PUMP: Final = 0.5  # held at its minimum: 0.46-0.66 °C/h measured 2026-10-29/30
DEFAULT_OVERRIDE_DEFAULT_MIN: Final = 120
DEFAULT_HEAT_PUMP_MIN_RUN_MIN: Final = 20
DEFAULT_HEAT_PUMP_MIN_OFF_MIN: Final = 10
DEFAULT_HEAT_PUMP_FAN_RUN_ON_MIN: Final = 15
DEFAULT_BOOST_DURATION_MIN: Final = 45
DEFAULT_HEAT_PUMP_LEARNING_RUNS: Final = True
DEFAULT_HEAT_PUMP_ALLOW_ACTIVE: Final = False
# When a heat pump room lags or its preheat runs late: the boiler adds the peak, the unit is set higher
# (without a central heat source always), or it stays at its least speed and the rooms take longer.
SHORTFALL_BOILER_HELPS: Final = "boiler_helps"
SHORTFALL_LIFT: Final = "lift"
SHORTFALL_SLOWER: Final = "slower"
SHORTFALL_ALONE: Final = "alone"
SHORTFALL_PUSH: Final = "push_first"  # engines/push.py
PUSH_LEVELS: Final = ("soft", "normal", "medium", "strong", "very_strong")  # engines/push.py
DEFAULT_PUSH_LEVEL: Final = "normal"
SHORTFALL_CHOICES: Final = (SHORTFALL_BOILER_HELPS, SHORTFALL_PUSH, SHORTFALL_LIFT, SHORTFALL_SLOWER, SHORTFALL_ALONE)
DEFAULT_HEAT_PUMP_SHORTFALL: Final = SHORTFALL_BOILER_HELPS
COOL_SHORTFALL_LIFT: Final = "lift"
COOL_SHORTFALL_QUIET: Final = "quiet"
COOL_SHORTFALL_CHOICES: Final = (COOL_SHORTFALL_LIFT, COOL_SHORTFALL_QUIET)
COOL_FAN_STAGE_CHOICES: Final = ("auto", "silent", "low", "medium", "high", "full")
DEFAULT_COOL_AWAY_TEMP: Final = 29.0
DEFAULT_COOL_FLOOR_TEMP: Final = 20.0
DEFAULT_COOL_COMFORT_TEMP: Final = 25.0
DEFAULT_COOL_OUTSIDE_TEMP: Final = 28.0
COOL_TEMP_RANGES: Final = {"cool_comfort": (20.0, 30.0), "cool_outside": (20.0, 32.0)}
SEASON_HEATING: Final = "heating"
SEASON_COOLING: Final = "cooling"
SEASON_AUTO: Final = "auto"  # a choice, never the season in force: heating or cooling by how the rooms behave (§20.2)
# The heat pump's fan stage in normal operation; "full" is its strongest, however the unit names it.
FAN_STAGE_CHOICES: Final = ("auto", "low", "medium", "high", "full")
DEFAULT_HEAT_PUMP_FAN_STAGE: Final = "auto"
DEFAULT_ROOM_ALLOW_ACTIVE: Final = False
DEFAULT_ROOM_ECHO_FILTER: Final = True

SERVICE_SET_OVERRIDE: Final = "set_override"
SERVICE_CLEAR_OVERRIDE: Final = "clear_override"
SERVICE_SET_AWAY: Final = "set_away"
SERVICE_CLEAR_AWAY: Final = "clear_away"
SERVICE_RESET_LEARNING: Final = "reset_learning"
SERVICE_BOOST: Final = "boost"
SERVICE_START_BALANCING: Final = "start_balancing_run"  # plan Abgleich §6
SERVICE_STOP_BALANCING: Final = "stop_balancing_run"

# Physical plausibility ranges for incoming readings
RANGE_ROOM_TEMP: Final = (-10.0, 45.0)
RANGE_HUMIDITY: Final = (0.0, 100.0)
RANGE_OUTDOOR_TEMP: Final = (-40.0, 50.0)
RANGE_FLOW_TEMP: Final = (0.0, 130.0)  # a boiler past 100 °C is a fault to report, not a value to throw away (issue #5)
RANGE_POWER_W: Final = (-50.0, 30000.0)
RANGE_GAS_FLOW_M3H: Final = (0.0, 10.0)

# Boiler pump states as published by ebusd (Vaillant bai Status01 pumpstate)
PUMP_STATE_HWC: Final = "hwc"
PUMP_STATE_ON: Final = "on"
PUMP_STATE_OVERRUN: Final = "overrun"

# Midea derived run states
HEAT_PUMP_UNAVAILABLE: Final = "unavailable"
HEAT_PUMP_OFF: Final = "off"
HEAT_PUMP_COOLING_USER: Final = "cooling_user"
HEAT_PUMP_FAN_ONLY: Final = "fan_only"
HEAT_PUMP_AUTO: Final = "auto"
HEAT_PUMP_HEATING_IDLE: Final = "heating_idle"
HEAT_PUMP_HEATING_WARMING_UP: Final = "heating_warming_up"
HEAT_PUMP_HEATING_STABLE: Final = "heating_stable"
HEAT_PUMP_DEFROSTING: Final = "defrosting"  # a defrost and the stop after it, part of the run (engines/heat_pump_tracking.py)
HEAT_PUMP_RUN_STATES: Final = [
    HEAT_PUMP_UNAVAILABLE,
    HEAT_PUMP_OFF,
    HEAT_PUMP_COOLING_USER,
    HEAT_PUMP_FAN_ONLY,
    HEAT_PUMP_AUTO,
    HEAT_PUMP_HEATING_IDLE,
    HEAT_PUMP_HEATING_WARMING_UP,
    HEAT_PUMP_HEATING_STABLE,
    HEAT_PUMP_DEFROSTING,
]
