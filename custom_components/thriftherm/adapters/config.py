"""Translate raw config-entry dictionaries into typed model objects."""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping
from dataclasses import replace
from datetime import time
from typing import Any

from ..const import (
    CONF_AWAY_DEWPOINT_MARGIN,
    CONF_AWAY_TEMP,
    CONF_BOILER_CURVE_COLD,
    CONF_BOILER_CURVE_WARM,
    CONF_BOILER_EFFICIENCY,
    CONF_BOILER_CONDENSING,
    CONF_BOILER_FLOW_MAX,
    CONF_BOILER_FLOW_MIN,
    CONF_BOILER_HEAT_UP_RATE,
    CONF_BOILER_HOT_WATER_SCHEDULE,
    CONF_BOILER_HOT_WATER_STANDBY,
    CONF_BOILER_HOT_WATER_TEMP,
    CONF_BOILER_LEGIONELLA_DAY,
    CONF_BOILER_LEGIONELLA_TIME,
    CONF_BOILER_MAKES_HOT_WATER,
    CONF_BOILER_SPREAD_MIN_ROOM_SHARE,
    CONF_BREAK_EVEN_MARGIN_OFF,
    CONF_BREAK_EVEN_MARGIN_ON,
    CONF_COP_INTAKE_MAX_AGE_MIN,
    CONF_COP_MIN_DELTA_T,
    CONF_COP_MIN_POWER_W,
    CONF_COP_MIN_SAMPLES,
    CONF_COP_OUTLET_MAX_AGE_MIN,
    CONF_COP_SETTLE_MAX_K_PER_MIN,
    CONF_COP_WARMUP_S,
    CONF_DEFAULT_HEAT_RATE_HEAT_PUMP,
    CONF_DEFAULT_HEAT_RATE_RADIATOR,
    CONF_DEFROST_COIL_RISE_K,
    CONF_DEFROST_MAX_CYCLES_90MIN,
    CONF_DEMAND_FULL_DELTA,
    CONF_DRYING_ABS_HUMIDITY_RISE,
    CONF_DRYING_MAX_MIN,
    CONF_DRYING_TARGET_TEMP,
    CONF_ELECTRICITY_PRICE,
    CONF_FROST_TEMP,
    CONF_GAIN_FACTOR,
    CONF_GAIN_THRESHOLD_W,
    CONF_GAS_CALORIFIC_VALUE,
    CONF_GAS_PRICE,
    CONF_GAS_Z_FACTOR,
    CONF_HEAT_CONSUMPTION_SHARE,
    CONF_HEAT_OWNERSHIP_SHARE,
    CONF_HEAT_PRICE,
    CONF_HEAT_PUMP_AIRFLOW_CURVE,
    CONF_HEAT_PUMP_CLIMATE,
    CONF_HEAT_PUMP_COP_CORRECTION,
    CONF_HEAT_PUMP_COP_PROFILE,
    CONF_HEAT_PUMP_DUCT_FACTOR,
    CONF_HEAT_PUMP_PUSH_LEVEL,
    CONF_HEAT_PUMP_ROOM,
    CONF_HEAT_PUMP_OUTLET_TEMP,
    CONF_HEAT_PUMP_INTAKE_RH,
    CONF_HEAT_PUMP_INTAKE_TEMP,
    CONF_HEAT_PUMP_FAN_RUN_ON_MIN,
    CONF_HEAT_PUMP_FAN_STAGE,
    CONF_HEAT_PUMP_OFF_BY_FORECAST,
    CONF_HEAT_PUMP_REST_DRAW,
    CONF_HEAT_PUMP_GROUPS,
    CONF_HEAT_PUMP_LEARNING_RUNS,
    CONF_HEAT_PUMP_MIN_OFF_MIN,
    CONF_HEAT_PUMP_MIN_OUTDOOR_TEMP,
    CONF_HEAT_PUMP_POWER,
    CONF_HEAT_PUMP_MIN_RUN_MIN,
    CONF_HEAT_PUMP_UNITS,
    CONF_ICING_BLOCK_MIN,
    CONF_ICING_COIL_DEPRESSION_K,
    CONF_OVERRIDE_DEFAULT_MIN,
    CONF_PREHEAT_MARGIN_MIN,
    CONF_ROOM_CLIMATE,
    CONF_ROOM_COMFORT_TEMP,
    CONF_ROOM_COOLING_SCHEDULE_ENTITY,
    CONF_ROOM_SECOND_SCHEDULE_ENTITY,
    CONF_ROOM_DRYING,
    CONF_ROOM_DRYING_AUTO,
    CONF_ROOM_GAIN_SENSORS,
    CONF_ROOM_HEAT_PUMP,
    CONF_ROOM_HEAT_PUMP_UNIT,
    CONF_ROOM_HUMIDITY,
    CONF_ROOM_KEY,
    CONF_ROOM_LEAD_K,
    CONF_ROOM_SLOW_HEAT_UP,
    CONF_ROOM_NAME,
    CONF_ROOM_PREHEAT_MAX_MIN,
    CONF_ROOM_PRIORITY,
    CONF_ROOM_SCHEDULE_ENTITY,
    CONF_ROOM_SCHEDULE_WEEKDAY,
    CONF_ROOM_SCHEDULE_WEEKEND,
    CONF_ROOM_SENSORS_ON_CHANGE,
    CONF_ROOM_SETBACK_TEMP,
    CONF_ROOM_TEMP,
    CONF_ROOM_VALVE_CONTROL,
    CONF_ROOM_VALVES,
    CONF_ROOM_WINDOWS,
    CONF_SENSOR_MAX_AGE_MIN,
    CONF_SYSTEM_TYPE,
    CONF_TREND_WEIGHT_H,
    CONF_WINDOW_GRACE_S,
    CONF_TOLERANCE_ABOVE_K,
    CONF_TOLERANCE_BELOW_K,
    CONF_WINDOW_VALVE_ACTION,
    DEFAULT_AWAY_DEWPOINT_MARGIN,
    DEFAULT_AWAY_TEMP,
    DEFAULT_BOILER_CURVE_COLD,
    DEFAULT_BOILER_CURVE_WARM,
    DEFAULT_BOILER_EFFICIENCY,
    DEFAULT_BOILER_CONDENSING,
    DEFAULT_BOILER_FLOW_MAX,
    DEFAULT_BOILER_FLOW_MIN,
    DEFAULT_BOILER_HEAT_UP_RATE,
    DEFAULT_BOILER_HOT_WATER_STANDBY,
    DEFAULT_BOILER_LEGIONELLA_DAY,
    DEFAULT_BOILER_LEGIONELLA_TIME,
    LEGIONELLA_DAYS,
    DEFAULT_BOILER_MAKES_HOT_WATER,
    DEFAULT_BOILER_SPREAD_MIN_ROOM_SHARE,
    DEFAULT_BREAK_EVEN_MARGIN_OFF,
    DEFAULT_BREAK_EVEN_MARGIN_ON,
    DEFAULT_COP_INTAKE_MAX_AGE_MIN,
    DEFAULT_COP_MIN_DELTA_T,
    DEFAULT_COP_MIN_POWER_W,
    DEFAULT_COP_MIN_SAMPLES,
    DEFAULT_COP_OUTLET_MAX_AGE_MIN,
    DEFAULT_COP_SETTLE_MAX_K_PER_MIN,
    DEFAULT_COP_WARMUP_S,
    DEFAULT_DEFAULT_HEAT_RATE_HEAT_PUMP,
    DEFAULT_DEFAULT_HEAT_RATE_RADIATOR,
    DEFAULT_DEFROST_COIL_RISE_K,
    DEFAULT_DEFROST_MAX_CYCLES_90MIN,
    DEFAULT_DEMAND_FULL_DELTA,
    DEFAULT_DRYING_ABS_HUMIDITY_RISE,
    DEFAULT_DRYING_MAX_MIN,
    DEFAULT_DRYING_TARGET_TEMP,
    DEFAULT_ELECTRICITY_PRICE,
    DEFAULT_FROST_TEMP,
    DEFAULT_GAIN_FACTOR,
    DEFAULT_GAIN_THRESHOLD_W,
    DEFAULT_GAS_CALORIFIC_VALUE,
    DEFAULT_GAS_PRICE,
    DEFAULT_GAS_Z_FACTOR,
    DEFAULT_HEAT_CONSUMPTION_SHARE,
    DEFAULT_HEAT_OWNERSHIP_SHARE,
    DEFAULT_HEAT_PRICE,
    DEFAULT_HEAT_PUMP_COP_CORRECTION,
    DEFAULT_HEAT_PUMP_COP_PROFILE,
    DEFAULT_HEAT_PUMP_DUCT_FACTOR,
    DEFAULT_PUSH_LEVEL,
    DEFAULT_HEAT_PUMP_FAN_RUN_ON_MIN,
    DEFAULT_HEAT_PUMP_FAN_STAGE,
    DEFAULT_HEAT_PUMP_LEARNING_RUNS,
    DEFAULT_HEAT_PUMP_MIN_OFF_MIN,
    DEFAULT_HEAT_PUMP_MIN_OUTDOOR_TEMP,
    DEFAULT_HEAT_PUMP_MIN_RUN_MIN,
    DEFAULT_ICING_BLOCK_MIN,
    DEFAULT_ICING_COIL_DEPRESSION_K,
    DEFAULT_OVERRIDE_DEFAULT_MIN,
    DEFAULT_PREHEAT_MARGIN_MIN,
    DEFAULT_ROOM_COMFORT_TEMP,
    DEFAULT_ROOM_LEAD_K,
    DEFAULT_ROOM_SENSORS_ON_CHANGE,
    DEFAULT_ROOM_SETBACK_TEMP,
    DEFAULT_SCHEDULE_WEEKDAY,
    DEFAULT_SCHEDULE_WEEKEND,
    DEFAULT_SENSOR_MAX_AGE_MIN,
    DEFAULT_SYSTEM_TYPE,
    DEFAULT_TREND_WEIGHT_H,
    DEFAULT_WINDOW_GRACE_S,
    FIRST_HEAT_PUMP_KEY,
    ROOM_LEAD_MAX_K,
    SYSTEM_TYPES,
    VALVE_CONTROL_OFFSET,
    VALVE_CONTROL_OPENING,
    VALVE_CONTROL_SETPOINT,
    WINDOW_VALVE_FROST,
    HEAT_PUMP_COP_CORRECTION_MAX,
)
from ..engines.cop import parse_airflow_curve
from ..engines.room import parse_schedule
from ..models import HeatPumpGroupConfig, HeatPumpUnitConfig, Parameters, Prices, RoomConfig


def _as_tuple(value: Any) -> tuple[str, ...]:
    if not value:
        return ()
    if isinstance(value, str):
        return (value,)
    return tuple(str(v) for v in value if v)


def _minutes_as_s(value: Any) -> float | None:
    """A number of minutes in seconds; None where none is set. 0 is a value: no preheat at all."""
    try:
        return None if value in (None, "") else float(value) * 60.0
    except (TypeError, ValueError):
        return None


def _lead_k(value: Any) -> float:
    """A room's lead at its thermostat: in half degrees from 0 to ROOM_LEAD_MAX_K, the default where none is stored."""
    try:
        lead = float(value)
    except (TypeError, ValueError):
        return DEFAULT_ROOM_LEAD_K
    if not math.isfinite(lead):
        return DEFAULT_ROOM_LEAD_K
    return min(max(round(lead * 2.0) / 2.0, 0.0), ROOM_LEAD_MAX_K)


def room_configs_from_config(rooms: list[Mapping[str, Any]], unit_keys: Collection[str] | None = None) -> tuple[RoomConfig, ...]:
    """The rooms as configured. `unit_keys`: the keys of the heat pump units there are (heat_pump_layout); a room that names
    another one is served by none. Without it a room is read as it says, which is the first unit where it names none."""
    out: list[RoomConfig] = []
    for raw in rooms:
        served = bool(raw.get(CONF_ROOM_HEAT_PUMP, False))
        unit = str(raw.get(CONF_ROOM_HEAT_PUMP_UNIT) or FIRST_HEAT_PUMP_KEY) if served else None
        if unit is not None and unit_keys is not None and unit not in unit_keys:
            served, unit = False, None
        # Valves and a room thermostat both stored (by hand, or a form of before): what it did before, no valve written
        thermostat = raw.get(CONF_ROOM_CLIMATE) or None
        valves = () if thermostat else tuple(dict.fromkeys(_as_tuple(raw.get(CONF_ROOM_VALVES))))
        out.append(
            RoomConfig(
                key=str(raw[CONF_ROOM_KEY]),
                name=str(raw.get(CONF_ROOM_NAME, raw[CONF_ROOM_KEY])),
                priority=int(raw.get(CONF_ROOM_PRIORITY, 5)),
                temperature_sensor=raw.get(CONF_ROOM_TEMP) or None,
                humidity_sensor=raw.get(CONF_ROOM_HUMIDITY) or None,
                window_sensors=_as_tuple(raw.get(CONF_ROOM_WINDOWS)),
                climate_entity=thermostat or (valves[0] if valves else None),
                served_by_heat_pump=served,
                heat_pump_unit=unit,
                internal_gain_sensors=_as_tuple(raw.get(CONF_ROOM_GAIN_SENSORS)),
                comfort_temp=float(raw.get(CONF_ROOM_COMFORT_TEMP, DEFAULT_ROOM_COMFORT_TEMP)),
                setback_temp=float(raw.get(CONF_ROOM_SETBACK_TEMP, DEFAULT_ROOM_SETBACK_TEMP)),
                schedule_weekday=parse_schedule(raw.get(CONF_ROOM_SCHEDULE_WEEKDAY, DEFAULT_SCHEDULE_WEEKDAY)),
                schedule_weekend=parse_schedule(raw.get(CONF_ROOM_SCHEDULE_WEEKEND, DEFAULT_SCHEDULE_WEEKEND)),
                bathroom_drying=bool(raw.get(CONF_ROOM_DRYING, False)),
                drying_automatic=bool(raw.get(CONF_ROOM_DRYING_AUTO, True)),
                schedule_entity=raw.get(CONF_ROOM_SCHEDULE_ENTITY) or None,
                cooling_schedule_entity=raw.get(CONF_ROOM_COOLING_SCHEDULE_ENTITY) or None,
                second_schedule_entity=raw.get(CONF_ROOM_SECOND_SCHEDULE_ENTITY) or None,
                preheat_max_s=_minutes_as_s(raw.get(CONF_ROOM_PREHEAT_MAX_MIN)),
                lead_k=_lead_k(raw.get(CONF_ROOM_LEAD_K)),
                slow_heat_up=raw.get(CONF_ROOM_SLOW_HEAT_UP) is True,
                valve_entities=valves,
                valve_opening=bool(valves) and raw.get(CONF_ROOM_VALVE_CONTROL) == VALVE_CONTROL_OPENING,
                valve_force=raw.get(CONF_ROOM_VALVE_CONTROL) if valves and raw.get(CONF_ROOM_VALVE_CONTROL) in (
                    VALVE_CONTROL_OFFSET, VALVE_CONTROL_SETPOINT
                ) else None,
            )
        )
    out.sort(key=lambda r: r.priority)
    return tuple(out)


def system_type_from_config(config: Mapping[str, Any]) -> str:
    value = config.get(CONF_SYSTEM_TYPE)
    return value if value in SYSTEM_TYPES else DEFAULT_SYSTEM_TYPE


def prices_from_config(config: Mapping[str, Any]) -> Prices:
    def num(key: str, default: float) -> float:
        """Read a number, treating a cleared field like a missing one."""
        value = config.get(key)
        return default if value is None else float(value)

    return Prices(
        electricity_eur_kwh=num(CONF_ELECTRICITY_PRICE, DEFAULT_ELECTRICITY_PRICE),
        gas_eur_kwh=num(CONF_GAS_PRICE, DEFAULT_GAS_PRICE),
        boiler_efficiency=num(CONF_BOILER_EFFICIENCY, DEFAULT_BOILER_EFFICIENCY),
        gas_calorific_kwh_m3=num(CONF_GAS_CALORIFIC_VALUE, DEFAULT_GAS_CALORIFIC_VALUE),
        gas_z_factor=num(CONF_GAS_Z_FACTOR, DEFAULT_GAS_Z_FACTOR),
        system_type=system_type_from_config(config),
        heat_eur_kwh=num(CONF_HEAT_PRICE, DEFAULT_HEAT_PRICE),
        heat_consumption_share_pct=num(CONF_HEAT_CONSUMPTION_SHARE, DEFAULT_HEAT_CONSUMPTION_SHARE),
        heat_ownership_share_pct=num(CONF_HEAT_OWNERSHIP_SHARE, DEFAULT_HEAT_OWNERSHIP_SHARE),
    )


def _call_band(config: Mapping[str, Any]) -> dict[str, float]:
    """The band of a room's call; the one of before where none is stored or it makes no band (an end before the start)."""
    from ..engines.heat_call import CALL_OFF_K, CALL_ON_K

    try:
        on = float(config.get(CONF_TOLERANCE_BELOW_K, CALL_ON_K))
        off = -float(config.get(CONF_TOLERANCE_ABOVE_K, -CALL_OFF_K))
    except (TypeError, ValueError):
        return {"call_on_k": CALL_ON_K, "call_off_k": CALL_OFF_K}
    # narrow on purpose (review 2026-11-15 §3.8): below 0.2 to 0.5, above −0.1 (the end of before) to 0.5
    if not (math.isfinite(on) and math.isfinite(off)) or off >= on or not 0.2 <= on <= 0.5 or not -0.5 <= off <= 0.1:
        return {"call_on_k": CALL_ON_K, "call_off_k": CALL_OFF_K}
    return {"call_on_k": on, "call_off_k": off}


def _cop_correction(config: Mapping[str, Any]) -> float:
    """The shift of the estimated COP in percent; a stored 0 stays 0, anything unreadable is no shift."""
    try:
        value = float(config.get(CONF_HEAT_PUMP_COP_CORRECTION, DEFAULT_HEAT_PUMP_COP_CORRECTION))
    except (TypeError, ValueError):
        return float(DEFAULT_HEAT_PUMP_COP_CORRECTION)
    if not math.isfinite(value):
        return float(DEFAULT_HEAT_PUMP_COP_CORRECTION)
    return max(-HEAT_PUMP_COP_CORRECTION_MAX, min(HEAT_PUMP_COP_CORRECTION_MAX, value))


def _number(value: Any, default: float) -> float:
    """A number as it is stored; anything unreadable is the default."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _rest_draw(value: Any) -> float | None:
    """The extra draw while resting as entered; None where the field is empty or unreadable."""
    number = _number(value, -1.0)
    return number if number >= 0 else None


def _rows(value: Any) -> list[Mapping[str, Any]]:
    """The rows of a stored list that are rows: a damaged entry is skipped, never raises."""
    return [row for row in value if isinstance(row, Mapping)] if isinstance(value, (list, tuple)) else []


def _key(value: Any) -> str:
    """A key as text; none where it is empty."""
    return "" if value is None else str(value).strip()


def _airflow_curve(value: Any) -> tuple[tuple[float, float], ...]:
    """A further unit's curve; a damaged one is none (the form refuses it, its COP is then not measured)."""
    try:
        return parse_airflow_curve(value)
    except (ValueError, TypeError, AttributeError):
        return ()


def heat_pump_layout(config: Mapping[str, Any]) -> tuple[tuple[HeatPumpGroupConfig, ...], tuple[HeatPumpUnitConfig, ...]]:
    """The groups (outdoor units) and units (indoor units) of the heat pumps, the first of each first.

    The first group and unit are "1" and come from the flat midea_* keys; the lists of further ones count only while the
    first is configured. A malformed row (no key, no climate, the first one's key, a key twice, a group that is not there,
    a climate used twice) is skipped. A group's value that is missing is the default; its least outdoor temperature
    the first group's.
    """
    climate = _key(config.get(CONF_HEAT_PUMP_CLIMATE))
    if not climate:
        return (), ()
    first_min = _number(config.get(CONF_HEAT_PUMP_MIN_OUTDOOR_TEMP), DEFAULT_HEAT_PUMP_MIN_OUTDOOR_TEMP)
    groups = [
        HeatPumpGroupConfig(
            FIRST_HEAT_PUMP_KEY, FIRST_HEAT_PUMP_KEY,
            str(config.get(CONF_HEAT_PUMP_COP_PROFILE) or DEFAULT_HEAT_PUMP_COP_PROFILE), _cop_correction(config), first_min,
            _key(config.get(CONF_HEAT_PUMP_POWER)) or None,
        )
    ]
    for row in _rows(config.get(CONF_HEAT_PUMP_GROUPS)):
        key = _key(row.get("key"))
        if not key or key in {g.key for g in groups}:
            continue
        groups.append(
            HeatPumpGroupConfig(
                key, _key(row.get("name")) or key, str(row.get(CONF_HEAT_PUMP_COP_PROFILE) or DEFAULT_HEAT_PUMP_COP_PROFILE),
                _cop_correction(row), _number(row.get(CONF_HEAT_PUMP_MIN_OUTDOOR_TEMP), first_min),
                _key(row.get(CONF_HEAT_PUMP_POWER)) or None,
            )
        )
    units = [HeatPumpUnitConfig(FIRST_HEAT_PUMP_KEY, climate, climate, FIRST_HEAT_PUMP_KEY)]
    for row in _rows(config.get(CONF_HEAT_PUMP_UNITS)):
        key, entity = _key(row.get("key")), _key(row.get("climate"))
        group = _key(row.get("group")) or FIRST_HEAT_PUMP_KEY
        if not key or not entity or key in {u.key for u in units} or entity in {u.climate for u in units}:
            continue
        if group not in {g.key for g in groups}:
            continue
        units.append(
            HeatPumpUnitConfig(
                key, _key(row.get("name")) or entity, entity, group,
                intake_temp=_key(row.get(CONF_HEAT_PUMP_INTAKE_TEMP)) or None,
                intake_rh=_key(row.get(CONF_HEAT_PUMP_INTAKE_RH)) or None,
                outlet_temp=_key(row.get(CONF_HEAT_PUMP_OUTLET_TEMP)) or None,
                airflow_curve=_airflow_curve(row.get(CONF_HEAT_PUMP_AIRFLOW_CURVE)),
                duct_factor=_number(row.get(CONF_HEAT_PUMP_DUCT_FACTOR), DEFAULT_HEAT_PUMP_DUCT_FACTOR),
                room=_key(row.get(CONF_HEAT_PUMP_ROOM)) or None,
                push_level=str(row.get(CONF_HEAT_PUMP_PUSH_LEVEL) or DEFAULT_PUSH_LEVEL),
            )
        )
    return tuple(groups), tuple(units)


def group_parameters(params: Parameters, group: HeatPumpGroupConfig) -> Parameters:
    """The parameters a group is decided by: its COP profile and correction and its least outdoor temperature.

    The first group is the one the flat keys describe: the very same object."""
    if group.key == FIRST_HEAT_PUMP_KEY:
        return params
    return replace(
        params,
        heat_pump_cop_profile=group.cop_profile,
        heat_pump_cop_correction_pct=group.cop_correction_pct,
        heat_pump_min_outdoor_temp=group.min_outdoor_temp,
    )


def _legionella_day(value: Any) -> str:
    return value if value in LEGIONELLA_DAYS else DEFAULT_BOILER_LEGIONELLA_DAY


def _legionella_time(value: Any) -> time:
    try:
        return time.fromisoformat(str(value))
    except ValueError:
        return time.fromisoformat(DEFAULT_BOILER_LEGIONELLA_TIME)


def parameters_from_config(config: Mapping[str, Any]) -> Parameters:
    def f(key: str, default: float) -> float:
        return float(config.get(key, default))

    return Parameters(
        sensor_max_age_s=f(CONF_SENSOR_MAX_AGE_MIN, DEFAULT_SENSOR_MAX_AGE_MIN) * 60.0,
        room_sensors_on_change=bool(config.get(CONF_ROOM_SENSORS_ON_CHANGE, DEFAULT_ROOM_SENSORS_ON_CHANGE)),
        window_grace_s=f(CONF_WINDOW_GRACE_S, DEFAULT_WINDOW_GRACE_S),
        window_valve_off=config.get(CONF_WINDOW_VALVE_ACTION) != WINDOW_VALVE_FROST,
        **_call_band(config),
        frost_temp=f(CONF_FROST_TEMP, DEFAULT_FROST_TEMP),
        away_temp=f(CONF_AWAY_TEMP, DEFAULT_AWAY_TEMP),
        demand_full_delta_k=f(CONF_DEMAND_FULL_DELTA, DEFAULT_DEMAND_FULL_DELTA),
        trend_weight_h=f(CONF_TREND_WEIGHT_H, DEFAULT_TREND_WEIGHT_H),
        gain_threshold_w=f(CONF_GAIN_THRESHOLD_W, DEFAULT_GAIN_THRESHOLD_W),
        gain_factor_per_w=f(CONF_GAIN_FACTOR, DEFAULT_GAIN_FACTOR),
        break_even_margin_on=f(CONF_BREAK_EVEN_MARGIN_ON, DEFAULT_BREAK_EVEN_MARGIN_ON),
        break_even_margin_off=f(CONF_BREAK_EVEN_MARGIN_OFF, DEFAULT_BREAK_EVEN_MARGIN_OFF),
        heat_pump_min_outdoor_temp=f(CONF_HEAT_PUMP_MIN_OUTDOOR_TEMP, DEFAULT_HEAT_PUMP_MIN_OUTDOOR_TEMP),
        cop_warmup_s=f(CONF_COP_WARMUP_S, DEFAULT_COP_WARMUP_S),
        cop_min_power_w=f(CONF_COP_MIN_POWER_W, DEFAULT_COP_MIN_POWER_W),
        cop_min_delta_t_k=f(CONF_COP_MIN_DELTA_T, DEFAULT_COP_MIN_DELTA_T),
        cop_outlet_max_age_s=f(CONF_COP_OUTLET_MAX_AGE_MIN, DEFAULT_COP_OUTLET_MAX_AGE_MIN) * 60.0,
        cop_intake_max_age_s=f(CONF_COP_INTAKE_MAX_AGE_MIN, DEFAULT_COP_INTAKE_MAX_AGE_MIN) * 60.0,
        cop_min_samples=int(f(CONF_COP_MIN_SAMPLES, DEFAULT_COP_MIN_SAMPLES)),
        airflow_curve=parse_airflow_curve(config.get(CONF_HEAT_PUMP_AIRFLOW_CURVE)),
        duct_factor=f(CONF_HEAT_PUMP_DUCT_FACTOR, DEFAULT_HEAT_PUMP_DUCT_FACTOR),
        heat_pump_cop_profile=str(config.get(CONF_HEAT_PUMP_COP_PROFILE) or DEFAULT_HEAT_PUMP_COP_PROFILE),
        heat_pump_cop_correction_pct=_cop_correction(config),
        cop_settle_max_k_per_min=f(CONF_COP_SETTLE_MAX_K_PER_MIN, DEFAULT_COP_SETTLE_MAX_K_PER_MIN),
        icing_block_min=f(CONF_ICING_BLOCK_MIN, DEFAULT_ICING_BLOCK_MIN),
        defrost_coil_rise_k=f(CONF_DEFROST_COIL_RISE_K, DEFAULT_DEFROST_COIL_RISE_K),
        defrost_max_cycles_90min=int(f(CONF_DEFROST_MAX_CYCLES_90MIN, DEFAULT_DEFROST_MAX_CYCLES_90MIN)),
        icing_coil_depression_k=f(CONF_ICING_COIL_DEPRESSION_K, DEFAULT_ICING_COIL_DEPRESSION_K),
        drying_target_temp=f(CONF_DRYING_TARGET_TEMP, DEFAULT_DRYING_TARGET_TEMP),
        drying_abs_humidity_rise_g_m3=f(CONF_DRYING_ABS_HUMIDITY_RISE, DEFAULT_DRYING_ABS_HUMIDITY_RISE),
        drying_max_s=f(CONF_DRYING_MAX_MIN, DEFAULT_DRYING_MAX_MIN) * 60.0,
        away_dewpoint_margin_k=f(CONF_AWAY_DEWPOINT_MARGIN, DEFAULT_AWAY_DEWPOINT_MARGIN),
        preheat_margin_s=f(CONF_PREHEAT_MARGIN_MIN, DEFAULT_PREHEAT_MARGIN_MIN) * 60.0,
        default_heat_rate_radiator_k_h=f(CONF_DEFAULT_HEAT_RATE_RADIATOR, DEFAULT_DEFAULT_HEAT_RATE_RADIATOR),
        default_heat_rate_heat_pump_k_h=f(CONF_DEFAULT_HEAT_RATE_HEAT_PUMP, DEFAULT_DEFAULT_HEAT_RATE_HEAT_PUMP),
        heat_pump_min_run_s=f(CONF_HEAT_PUMP_MIN_RUN_MIN, DEFAULT_HEAT_PUMP_MIN_RUN_MIN) * 60.0,
        heat_pump_min_off_s=f(CONF_HEAT_PUMP_MIN_OFF_MIN, DEFAULT_HEAT_PUMP_MIN_OFF_MIN) * 60.0,
        manual_hold_s=f(CONF_OVERRIDE_DEFAULT_MIN, DEFAULT_OVERRIDE_DEFAULT_MIN) * 60.0,
        heat_pump_fan_run_on_s=f(CONF_HEAT_PUMP_FAN_RUN_ON_MIN, DEFAULT_HEAT_PUMP_FAN_RUN_ON_MIN) * 60.0,
        heat_pump_learning_runs=bool(config.get(CONF_HEAT_PUMP_LEARNING_RUNS, DEFAULT_HEAT_PUMP_LEARNING_RUNS)),
        heat_pump_off_by_forecast=config.get(CONF_HEAT_PUMP_OFF_BY_FORECAST) is True,
        heat_pump_rest_draw_w=_rest_draw(config.get(CONF_HEAT_PUMP_REST_DRAW)),
        heat_pump_fan_stage=str(config.get(CONF_HEAT_PUMP_FAN_STAGE) or DEFAULT_HEAT_PUMP_FAN_STAGE),
        boiler_curve_flow_cold=f(CONF_BOILER_CURVE_COLD, DEFAULT_BOILER_CURVE_COLD),
        boiler_curve_flow_warm=f(CONF_BOILER_CURVE_WARM, DEFAULT_BOILER_CURVE_WARM),
        boiler_flow_min=f(CONF_BOILER_FLOW_MIN, DEFAULT_BOILER_FLOW_MIN),
        boiler_flow_max=f(CONF_BOILER_FLOW_MAX, DEFAULT_BOILER_FLOW_MAX),
        boiler_hot_water_standby=bool(config.get(CONF_BOILER_HOT_WATER_STANDBY, DEFAULT_BOILER_HOT_WATER_STANDBY)),
        boiler_hot_water_schedule=bool(config.get(CONF_BOILER_HOT_WATER_SCHEDULE)),
        boiler_hot_water_temp=_number(config.get(CONF_BOILER_HOT_WATER_TEMP), 0.0) or None,
        boiler_legionella_day=_legionella_day(config.get(CONF_BOILER_LEGIONELLA_DAY)),
        boiler_legionella_time=_legionella_time(config.get(CONF_BOILER_LEGIONELLA_TIME)),
        boiler_makes_hot_water=bool(config.get(CONF_BOILER_MAKES_HOT_WATER, DEFAULT_BOILER_MAKES_HOT_WATER)),
        boiler_condensing=bool(config.get(CONF_BOILER_CONDENSING, DEFAULT_BOILER_CONDENSING)),
        boiler_heat_up_rate_k_h=max(f(CONF_BOILER_HEAT_UP_RATE, DEFAULT_BOILER_HEAT_UP_RATE), 0.0),
        boiler_spread_min_room_share=f(CONF_BOILER_SPREAD_MIN_ROOM_SHARE, DEFAULT_BOILER_SPREAD_MIN_ROOM_SHARE),
    )
