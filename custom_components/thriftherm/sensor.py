"""Sensor entities for Thriftherm."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfEnergy, UnitOfPower, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import (
    AUTOMATION_ACTIVE,
    AUTOMATION_OBSERVING,
    AUTOMATION_PLANNING,
    BOILER_PLANS,
    CONF_BOILER_NOMINAL_INPUT_KW,
    CONF_BOILER_STATE_NUMBER,
    CONF_GAS_FLOW,
    CONF_GAS_VOLUME,
    ROOM_PLANS,
    CTRL_ACTIVE,
    CTRL_SHADOW,
    HEAT_PUMP_PLANS,
    HEAT_PUMP_RUN_STATES,
    SAFETY_DEGRADED,
    SAFETY_FALLBACK,
    SAFETY_OK,
    SOURCE_BOILER,
    SOURCE_BOTH,
    SOURCE_HEAT_PUMP,
    SOURCE_NONE,
    SOURCE_UNKNOWN,
    SYSTEM_GAS,
)
from . import texts
from .boiler_profiles import BOILER_STATES
from .coordinator import ThrifthermConfigEntry, ThrifthermCoordinator
from .engines import gas_split, heat_call
from .engines import balancing_run
from .engines.boiler_learning import PHASE_LEARNING, PHASE_PAUSED, PHASE_REFINING
from .entity import DescribedEntity, ThrifthermEntity, UnitEntity, is_wanted

Data = dict[str, Any]


@dataclass(frozen=True, kw_only=True)
class ThrifthermSensorDescription(SensorEntityDescription):
    value_fn: Callable[[Data], Any]
    attr_fn: Callable[[Data], dict[str, Any]] | None = None
    heat_pump_addon: bool = False  # only created when a Midea heat pump is configured
    boiler_only: bool = False  # needs an own boiler (on ebusd, or addressed through entities)
    heat_source: bool = False  # needs any central heat source to compare against
    needs_input: str | None = None  # config key of an optional input; without it the value would stay unknown
    needs_one_of: tuple[str, ...] = ()  # config keys of which one is enough
    room_needs: str | None = None  # for a room's entity: what the room must have (a field of its configuration)


def _cop_attrs(d: Data) -> dict[str, Any]:
    c = d["cop"]
    return {
        "raw_sample": c.raw,
        "samples": c.samples,
        "cycle_cop": c.cycle_cop,
        "gate_reasons": list(c.gate_reasons),
        "airflow_m3h": c.airflow_m3h,
        "duct_factor": d.get("duct_factor"),
        "expected_cop_at_current_outdoor": d.get("expected_cop"),
        "expected_cop_basis": d.get("expected_cop_basis"),
        "prior_calibration_factor": d.get("prior_calibration_factor"),
        "cop_map_by_outdoor_temp": d.get("cop_map"),
    }


def _automation_state(d: Data) -> str:
    modes = (d.get("control_mode"), d.get("boiler_control_mode"), d.get("room_control_mode"))
    if CTRL_ACTIVE in modes:
        return AUTOMATION_ACTIVE
    if CTRL_SHADOW in modes:
        return AUTOMATION_PLANNING
    return AUTOMATION_OBSERVING


def _legionella_attrs(c: Any) -> dict[str, Any]:
    ts = c.legionella_last_run_ts
    return {
        "legionella_last_run": None if ts is None else dt_util.as_local(dt_util.utc_from_timestamp(ts)).isoformat(),
        "legionella_last_peak_c": c.legionella_last_peak_c,
        "legionella_last_result": c.legionella_last_result,
    }


def _boiler_attrs(d: Data) -> dict[str, Any]:
    c = d["boiler_command"]
    return {
        "control_mode": d.get("boiler_control_mode"),
        "commands_sent": d.get("boiler_control_mode") == CTRL_ACTIVE,
        "setmode_payload": c.payload if d.get("boiler_setmode_topic") else None,
        "setmode_topic": d.get("boiler_setmode_topic"),
        "heating_blocked": c.disable_hc,
        "hot_water_plan": c.hot_water_plan,
        **(_legionella_attrs(c) if c.legionella_chosen else {}),
        "reason": c.reason,
        "blockers": list(c.blockers),
        "waiting": c.waiting,
        "heating_curve_flow": c.curve_flow,
        "learned_offset_k": c.offset_k,
        "flow_return_spread_k": c.spread_k,
        "learning_phase": c.learning_phase,
        "pump_running": d["boiler"].pump_running,
        "boiler_status": None if d["boiler"].state_number is None else f"S.{d['boiler'].state_number}",
        "recent_plans": d.get("boiler_log"),
    }


def _command_attrs(d: Data) -> dict[str, Any]:
    c = d["midea_command"]
    attrs = {
        "control_mode": d.get("control_mode"),
        "commands_sent": d.get("control_mode") == CTRL_ACTIVE,
        # which rooms this heat pump is supposed to serve, and where it stands
        "served_rooms": list(d.get("midea_rooms") or ()),
        "installed_in_room": d.get("midea_room"),
        "action": c.action,
        "target_temperature": c.target_temp,
        "fan_mode": c.fan_mode,
        "load": c.load,
        "reason": c.reason,
        "blockers": list(c.blockers),
        "waiting": c.waiting,
        "manual_until_ts": c.manual_until_ts,
        "manual_by": c.manual_by,
        "commands_not_carried_out": c.not_carried_out,
        "resting": d.get("resting"),
        "latched_setpoint_c": d.get("latched_setpoint_c"),
        "boiler_helps": not c.delivers,  # a served room lags: the boiler adds the peak, the unit stays at its least speed
        "starts_soon": c.starts_soon,  # off, but it heats its rooms once one is far enough below its target: they do not call the boiler
        "decision_cop": d.get("decision_cop"),
        "decision_cop_basis": d.get("decision_cop_basis"),
        "break_even_cop": getattr(d.get("econ"), "break_even_cop", None),
        "quick_heat_up_until": d.get("boosts"),
        "recent_commands": d.get("command_log"),
    }
    if d.get("midea_rest_or_off"):  # preview "off instead of resting": only while it is switched on
        attrs["rest_or_off"] = d["midea_rest_or_off"]
    if d.get("midea_unit_name"):  # named only beside further units: with one the attributes are as ever
        attrs["unit_name"] = d["midea_unit_name"]
    return attrs


def _unit_command_attrs(d: Data, unit: dict[str, Any]) -> dict[str, Any]:
    """A further unit's command as the first one's sensor tells it, with what names the unit and its group."""
    attrs = _command_attrs(
        {
            "control_mode": d.get("control_mode"),
            "midea_command": unit["command"],
            "midea_rooms": unit["rooms"],
            "resting": unit["resting"],
            "latched_setpoint_c": unit["latched_setpoint_c"],
            "decision_cop": unit["decision_cop"],
            "decision_cop_basis": unit["decision_cop_basis"],
            "econ": unit["econ"],
            "boosts": d.get("boosts"),
            "midea_rest_or_off": unit.get("rest_or_off"),
        }
    )
    del attrs["installed_in_room"], attrs["recent_commands"]  # the first unit's: where it stands, what was sent to it
    return {
        **attrs,
        "unit_name": unit["name"],
        # what the card names its cost line with: the first one's is a sensor of its own
        "heat_cost_eur_kwh": getattr(unit["econ"], "heat_pump_cost_per_kwh_thermal", None),
        "group": unit["group"],
        "group_name": unit["group_name"],
        "rooms": list(unit["rooms"]),
    }


def _iso(ts: float | None) -> str | None:
    return None if ts is None else dt_util.utc_from_timestamp(ts).isoformat()


def _named_hints(hints: dict | None, names: dict) -> dict | None:
    if hints is None:
        return None
    return {**hints, "rooms": [{**row, "room": names.get(row["room"], row["room"]), "room_key": row["room"]} for row in hints["rooms"]]}


def _balancing_attrs(d: Data) -> dict[str, Any]:
    """What the balancing run does now, and what the last runs found (plan Abgleich §6)."""
    run = d.get("balancing_run") or balancing_run.Run()
    names = d.get("room_names") or {}

    def named(entry: dict) -> dict:
        result = entry.get("result")
        if not result:
            return dict(entry, ts=_iso(entry.get("ts")))
        shown = {**result, "critical": names.get(result.get("critical"), result.get("critical")), "ts": _iso(result.get("ts"))}
        return dict(entry, ts=_iso(entry.get("ts")), result=shown)

    return {
        "rooms": [names.get(k, k) for k in run.rooms],
        "stage": run.stage,
        "flow_tested_c": run.test_c,
        "flow_holding_c": run.hi_c,
        "flow_failing_c": run.lo_c,
        "critical_room": names.get(run.critical, run.critical),
        "until": _iso(run.until_ts),
        "reason": run.reason,
        "last_runs": [named(entry) for entry in run.log],
    }


def _learning_attrs(d: Data) -> dict[str, Any]:
    c = d["boiler_command"]
    names = d.get("room_names") or {}
    paused = [*(d.get("learning_blocked_by") or []), *(["rooms_heating_up"] if c.heating_up else [])]
    return {
        "heating_curve_offset_k": c.offset_k,
        "heating_curve_level_k": c.offset_level_k,
        "heating_curve_slope_k": c.offset_slope_k,
        "adjustments_last_24h": c.adjustments_last_day,
        "moved_last_24h_k": c.moved_last_day_k,
        "boiler_limit_k": c.limit_comp_k,
        "flow_mean_c": c.flow_mean_c,
        "boiler_limit_learned_k": c.limit_learned,
        "last_adjustment_reason": c.last_adjust_reason,
        "held_back_because": c.held_back,
        "flow_return_spread_k": c.spread_k,
        "calling_rooms": c.calling_rooms,
        "rooms_total": c.rooms_total,
        "spread_rule": c.spread_rule,
        "load_class": c.load_class,
        "flow_set_by": names.get(c.flow_set_by, c.flow_set_by),
        # the flow each room would ask for itself, and the valves open in part because another room's flow is higher
        "room_flows_c": {names.get(k, k): v for k, v in (c.room_flows or {}).items()},
        "valves_in_part_by_flow_pct": {names.get(k, k): v for k, v in (d.get("valves_by_flow") or {}).items()},
        # what each room's opening on another room's flow was corrected by, learned (engines/flow_throttle.py)
        "valve_opening_learned_pct": {names.get(k, k): v for k, v in (d.get("flow_adjust") or {}).items()},
        "curve_by_load": c.curve_by_load,
        # the room that drove the flow in the last seven days, how far its line lay above the others' median and how often
        # its valve was fully open then (engines/flow_driver.py)
        "flow_driver": (
            None if c.flow_driver is None else {**c.flow_driver, "room": names.get(c.flow_driver["room"], c.flow_driver["room"])}
        ),
        "heat_up_extra_k": {names.get(k, k): v for k, v in (c.heat_up_k or {}).items()},
        "rooms_heating_up": [names.get(k, k) for k in c.heating_up],
        # nothing blocks it, but it only learns from a running burner
        "paused_because": paused or (["no_heating_run"] if c.learning_phase == "paused" else []),
        "paused_until": _iso(d.get("learning_paused_until_ts")),
        "setpoint_changed_in": [(d.get("room_names") or {}).get(k, k) for k in d.get("setpoint_changed_in") or []],
        "room_heat_up_rates": d.get("heat_rates"),
        "room_cooling_rates": d.get("cool_rates"),
        # how fast the air conditioner cools its rooms: only where cooling is allowed (docs/PHASE12_COOLING.md §20.3)
        **({"room_ac_cool_rates": d["ac_cool_rates"]} if d.get("ac_cool_rates") is not None else {}),
        "room_heating_power_k_h": d.get("heating_power"),
        # a ranking of the rooms' radiators by their reserve and a careful hint each (engines/balance_hints.py)
        "balance_hints": _named_hints(d.get("balance_hints"), names),
        "cop_bins": len(d.get("cop_map") or {}),
        "cop_basis": d.get("expected_cop_basis"),
        "last_reset": d.get("learning_reset"),
    }


def _reason_texts(d: Data) -> list[str]:
    if "reason_texts" in d:
        return list(d["reason_texts"])  # held while they say the same (plan_log.PlanLog.reasons)
    return texts.render_reasons(d["advice"].reasons, d.get("language"), d.get("room_names") or {})


def _reason_state(d: Data) -> str:
    return d.get("reason_state") or texts.fit_state(_reason_texts(d))


# Values that move with every cycle and serve the analysis rather than the control: they start
# disabled on a new installation (every change is a row in the recorder) and can be enabled.
_DETAIL = {"entity_registry_enabled_default": False, "entity_category": EntityCategory.DIAGNOSTIC}


def _rounded(value: float | None, digits: int) -> float | None:
    """A derived value only as fine as it means something, so it changes less often."""
    return None if value is None else round(value, digits)


def _price_attrs(d: Data) -> dict[str, Any]:
    """The prices the comparison used, and the sensor each came from (None: the typed price)."""
    snapshot = d.get("snapshot")
    prices = getattr(snapshot, "prices", None)
    if prices is None:
        return {}
    return {
        "electricity_price": prices.electricity_eur_kwh,
        "electricity_price_from": prices.electricity_from,
        "gas_price": prices.gas_eur_kwh,
        "gas_price_from": prices.gas_from,
        "boiler_efficiency": round(prices.boiler_efficiency, 3) if prices.system_type == SYSTEM_GAS else None,
        "boiler_return_expected": None if prices.boiler_return_c is None else round(prices.boiler_return_c, 1),
    }


def _desc(key: str, **kwargs: Any) -> ThrifthermSensorDescription:
    return ThrifthermSensorDescription(key=key, translation_key=key, **kwargs)


def _gas_energy(d: Data) -> float | None:
    """All the gas the meter has counted, in kWh.

    Counted up step by step once the control watches the meter: worked out anew from the
    reading and the calorific value, a new calorific value rescaled the whole total, and the
    statistics booked the difference as consumption of that hour.
    """
    counted = gas_split.meter_total_kwh(d["gas_split"])
    return d["boiler"].gas_energy_kwh if counted is None else round(counted, 3)


def _gas_split_attrs(d: Data) -> dict[str, Any]:
    split = d["gas_split"]
    share = gas_split.hot_water_share(split)
    return {
        "source": split.source,
        "hot_water_share_pct": None if share is None else round(share * 100.0, 1),
        "unassigned_kwh": round(split.unassigned_kwh, 2) if split.source == gas_split.SOURCE_METER else None,
    }


def _gas_split(key: str, field: str) -> ThrifthermSensorDescription:
    """Gas counted for one purpose: from the gas meter, or without one from the boiler's own counters."""
    return _desc(
        key,
        boiler_only=True,
        needs_one_of=(CONF_GAS_VOLUME, CONF_BOILER_NOMINAL_INPUT_KW),
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
        value_fn=lambda d: None if d["gas_split"].source is None else round(getattr(d["gas_split"], field), 3),
        attr_fn=_gas_split_attrs,
    )


def _room_desc(key: str, **kwargs: Any) -> ThrifthermSensorDescription:
    return ThrifthermSensorDescription(key=key, translation_key=f"room_{key}", **kwargs)


def _power(key: str, **kwargs: Any) -> ThrifthermSensorDescription:
    return _desc(
        key,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.WATT,
        **kwargs,
    )


SYSTEM_SENSORS: tuple[ThrifthermSensorDescription, ...] = (
    _desc(
        "midea_cop",
        heat_pump_addon=True,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        icon="mdi:heat-pump",
        value_fn=lambda d: d["cop"].value,
        attr_fn=_cop_attrs,
    ),
    _power(
        "midea_thermal_power",
        heat_pump_addon=True,
        value_fn=lambda d: d["cop"].thermal_power_w,
    ),
    _power(
        "midea_electrical_power",
        heat_pump_addon=True,
        value_fn=lambda d: d["midea"].electrical_power_w,
        attr_fn=lambda d: {"source": d["midea"].electrical_power_source},
    ),
    _desc(
        "midea_airflow_estimate",
        heat_pump_addon=True,
        **_DETAIL,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="m³/h",
        icon="mdi:fan",
        value_fn=lambda d: d["cop"].airflow_m3h,
    ),
    _desc(
        "midea_cost_per_kwh_thermal",
        heat_pump_addon=True,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="EUR/kWh",
        suggested_display_precision=4,
        icon="mdi:cash",
        value_fn=lambda d: d["econ"].heat_pump_cost_per_kwh_thermal,
    ),
    _desc(
        "gas_cost_per_kwh_thermal",
        heat_source=True,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="EUR/kWh",
        suggested_display_precision=4,
        icon="mdi:cash",
        value_fn=lambda d: d["econ"].gas_cost_per_kwh_thermal,
    ),
    _desc(
        "break_even_cop",
        heat_pump_addon=True,
        heat_source=True,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        icon="mdi:scale-balance",
        value_fn=lambda d: d["econ"].break_even_cop,
        attr_fn=lambda d: _price_attrs(d),
    ),
    _desc(
        "cheaper_source",
        heat_pump_addon=True,
        heat_source=True,
        device_class=SensorDeviceClass.ENUM,
        options=[SOURCE_HEAT_PUMP, SOURCE_BOILER, SOURCE_UNKNOWN],
        icon="mdi:swap-horizontal",
        value_fn=lambda d: d["econ"].cheaper_source,
        attr_fn=lambda d: {
            "saving_pct": d["econ"].saving_pct,
            "pending_source": d["econ"].pending_source,
            "pending_since": _iso(d["econ"].pending_since_ts),
        },
    ),
    _power(
        "gas_power",
        boiler_only=True,
        needs_input=CONF_GAS_FLOW,
        value_fn=lambda d: d["boiler"].gas_power_w,
    ),
    _desc(
        "gas_energy",
        boiler_only=True,
        needs_input=CONF_GAS_VOLUME,
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
        value_fn=_gas_energy,
    ),
    _gas_split("gas_energy_heating", "heating_kwh"),
    _gas_split("gas_energy_hot_water", "hot_water_kwh"),
    _power(
        "boiler_thermal_power_estimate",
        boiler_only=True,
        **_DETAIL,
        value_fn=lambda d: d["boiler"].thermal_power_estimate_w,
        attr_fn=lambda d: {"basis": "nominal_circulation_estimate"},
    ),
    _desc(
        "boiler_delta_t",
        boiler_only=True,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        icon="mdi:delta",
        **_DETAIL,
        value_fn=lambda d: _rounded(d["boiler"].delta_t_k, 1),
    ),
    _desc(
        "boiler_burner_share",
        boiler_only=True,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        suggested_display_precision=1,
        icon="mdi:fire-circle",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda d: round(d["boiler_command"].burner_share * 100.0, 1),
        attr_fn=lambda d: {
            "starts_last_hour": d["boiler_command"].burner_starts_last_hour,
            "flow_setpoint": d["boiler_command"].flow_setpoint,
        },
    ),
    _desc(
        "boiler_starts_today",
        boiler_only=True,
        # a counter that starts again each day: the statistics give the starts of every day
        state_class=SensorStateClass.TOTAL_INCREASING,
        icon="mdi:counter",
        value_fn=lambda d: d["boiler_command"].starts_today,
        attr_fn=lambda d: {
            "source": d["boiler_command"].starts_source,
            "short_runs_may_be_missed": d["boiler_command"].short_runs_may_be_missed,
        },
    ),
    _desc(
        "active_source_advice",
        device_class=SensorDeviceClass.ENUM,
        options=[SOURCE_BOILER, SOURCE_HEAT_PUMP, SOURCE_BOTH, SOURCE_NONE],
        icon="mdi:fire",
        value_fn=lambda d: d["advice"].source,
        attr_fn=lambda d: {"blocked": d["advice"].blocked, "observation_only": _automation_state(d) != AUTOMATION_ACTIVE},
    ),
    _desc(
        "decision_reason",
        icon="mdi:comment-question",
        value_fn=_reason_state,
        attr_fn=lambda d: {"reasons": _reason_texts(d), "reason_codes": [r.code for r in d["advice"].reasons]},
    ),
    _desc(
        "automation_state",
        device_class=SensorDeviceClass.ENUM,
        options=[AUTOMATION_OBSERVING, AUTOMATION_PLANNING, AUTOMATION_ACTIVE],
        icon="mdi:eye",
        value_fn=_automation_state,
    ),
    _desc(
        "learning_state",
        device_class=SensorDeviceClass.ENUM,
        options=[PHASE_LEARNING, PHASE_REFINING, PHASE_PAUSED],
        icon="mdi:school",
        value_fn=lambda d: d["boiler_command"].learning_phase,
        attr_fn=_learning_attrs,
    ),
    _desc(
        "balancing_run",
        boiler_only=True,
        device_class=SensorDeviceClass.ENUM,
        options=list(balancing_run.PHASES),
        icon="mdi:tune-vertical",
        value_fn=lambda d: (d.get("balancing_run") or balancing_run.Run()).phase,
        attr_fn=_balancing_attrs,
    ),
    _desc(
        "boiler_state",
        boiler_only=True,
        needs_input=CONF_BOILER_STATE_NUMBER,
        device_class=SensorDeviceClass.ENUM,
        options=BOILER_STATES,
        icon="mdi:list-status",
        # the S.xx of the boiler's display in plain words (#7, mail 26.11.2026)
        value_fn=lambda d: d["boiler_state"],
        attr_fn=lambda d: {"code": None if d["boiler"].state_number is None else f"S.{d['boiler'].state_number}"},
    ),
    _desc(
        "boiler_command",
        boiler_only=True,
        device_class=SensorDeviceClass.ENUM,
        options=BOILER_PLANS,
        icon="mdi:water-boiler",
        value_fn=lambda d: d["boiler_command"].plan,
        attr_fn=_boiler_attrs,
    ),
    _desc(
        "boiler_flow_setpoint",
        boiler_only=True,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        icon="mdi:thermometer-chevron-up",
        # what is sent; while the heating is blocked the flow the next run begins with (mail 30.11.2026)
        value_fn=lambda d: d["boiler_command"].flow_setpoint
        if d["boiler_command"].flow_setpoint is not None
        else d["boiler_command"].next_flow,
        attr_fn=lambda d: {"sent": d["boiler_command"].flow_setpoint is not None},
    ),
    _desc(
        "midea_command",
        heat_pump_addon=True,
        device_class=SensorDeviceClass.ENUM,
        options=HEAT_PUMP_PLANS,
        icon="mdi:heat-pump-outline",
        value_fn=lambda d: d["midea_command"].plan,
        attr_fn=_command_attrs,
    ),
    _desc(
        "safety_state",
        device_class=SensorDeviceClass.ENUM,
        options=[SAFETY_OK, SAFETY_DEGRADED, SAFETY_FALLBACK],
        icon="mdi:shield-check",
        value_fn=lambda d: d["safety"].state,
        attr_fn=lambda d: {"issues": list(d["safety"].issues), "frost_rooms": list(d["safety"].frost_rooms)},
    ),
    _desc(
        "midea_run_state",
        heat_pump_addon=True,
        device_class=SensorDeviceClass.ENUM,
        options=HEAT_PUMP_RUN_STATES,
        icon="mdi:air-conditioner",
        value_fn=lambda d: d["midea"].run_state,
        attr_fn=lambda d: {"issues": list(d["midea"].issues)},
    ),
    _desc(
        "outdoor_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        value_fn=lambda d: d.get("outdoor_c"),
        attr_fn=lambda d: {"source": d.get("outdoor_source")},
    ),
)


ROOM_SENSORS: tuple[ThrifthermSensorDescription, ...] = (
    _room_desc(
        "target",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        value_fn=lambda r: r.target,
        attr_fn=lambda r: {
            # where the measured temperature the control works with comes from: the room sensor, or the
            # valve standing in for it; a dashboard reads it there instead of a copy here in every row
            "temperature_entity": r.temperature_entity,
            "room_key": r.key,  # the key the heat pump's served_rooms and the actions name the room by
            "schedule_entity": r.schedule_entity,  # the weekly schedule helper, None with the plain time windows
            "reason": r.target_reason,
            "quick_heat_up": r.boost_active,
            "override_until_ts": r.override_until_ts,
            "override_by": r.override_by,
            "preheat_start_ts": r.preheat_start_ts,
            # what the schedule does next, for a dashboard: changes only when a block begins or ends
            "next_change_ts": r.next_change_ts,
            "next_target": r.next_target,
            # a room the heat pump may cool (docs/PHASE12_COOLING.md): its cooling target and why
            **({"cool_target": r.cool_target, "cool_reason": r.cool_target_reason} if r.cool_target_reason is not None else {}),
        },
    ),
    _room_desc(
        "deviation",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        icon="mdi:thermometer-lines",
        # the gap to the target in °C is what a person reads (0.8.2); on, where the heat demand in percent is a detail
        value_fn=lambda r: _rounded(r.deviation_k, 1),
    ),
    _room_desc(
        "demand",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        icon="mdi:radiator",
        # an estimated gap to the target, not a valve or an output (0.8.2): kept, as the call to the boiler and the
        # history go by it, but among the diagnostics
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda r: None if r.demand is None else round(r.demand * 100.0, 0),
        attr_fn=lambda r: {
            "issues": list(r.issues),
            "internal_gain_w": r.internal_gain_w,
            "boiler_call": r.boiler_call,
            # a room counted as reached calls the boiler again at or below this (engines/heat_call.py); measured
            # from the target the stall was accepted at, as heating along may have raised `target` by half a degree
            "calls_again_below": (
                round(r.stalled_target - heat_call.STALL_RELEASE_K, 1)
                if r.boiler_call == heat_call.CALL_STALLED and r.stalled_target is not None
                else None
            ),
            "valve_opening_pct": r.valve_opening_pct,  # how far its valves may open, for the card (0.8.2)
            # it may heat up slowly and gets no more flow than the other rooms ask for now (plan Abgleich §6a)
            "heats_slowly": r.flow_capped,
        },
    ),
    _room_desc(
        "trend",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="°C/h",
        icon="mdi:trending-up",
        **_DETAIL,
        value_fn=lambda r: _rounded(r.trend_k_per_h, 2),
    ),
    _room_desc(
        "dew_point",
        room_needs="humidity_sensor",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        **_DETAIL,
        value_fn=lambda r: _rounded(r.dew_point_c, 1),
    ),
    _room_desc(
        "abs_humidity",
        room_needs="humidity_sensor",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="g/m³",
        icon="mdi:water-percent",
        **_DETAIL,
        value_fn=lambda r: _rounded(r.abs_humidity_g_m3, 1),
    ),
)


async def async_setup_entry(hass: HomeAssistant, entry: ThrifthermConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    coordinator = entry.runtime_data
    entities: list[SensorEntity] = [DescribedSensor(coordinator, d) for d in SYSTEM_SENSORS if is_wanted(coordinator, d)]
    for room in coordinator.builder.rooms:
        entities.extend(DescribedSensor(coordinator, d, room.key) for d in ROOM_SENSORS if is_wanted(coordinator, d, room))
        if room.climate_entity:
            entities.append(ThermostatPlanSensor(coordinator, room.key))
    for unit in coordinator.builder.heat_pump_units[1:]:  # the further air conditioners: each its own device
        entities.extend((HeatPumpUnitCommandSensor(coordinator, unit.key), HeatPumpUnitCopSensor(coordinator, unit.key)))
        entities.append(HeatPumpUnitRunStateSensor(coordinator, unit.key))
        entities.extend(HeatPumpUnitValueSensor(coordinator, unit.key, kind) for kind in UNIT_VALUES)
    async_add_entities(entities)


class DescribedSensor(DescribedEntity, SensorEntity):
    entity_description: ThrifthermSensorDescription
    # long lists that repeat what the history of the state already holds, or the learning store
    _unrecorded_attributes = frozenset(
        {"recent_plans", "recent_commands", "cop_map_by_outdoor_temp", "reasons",
         "room_heat_up_rates", "room_cooling_rates", "room_heating_power_k_h", "balance_hints"}
    )

    @property
    def native_value(self) -> Any:
        return self._value()


class HeatPumpUnitCommandSensor(UnitEntity, SensorEntity):
    """What the integration hands to a further air conditioner (an indoor unit after the first)."""

    _attr_translation_key = "heat_pump_unit_command"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = HEAT_PUMP_PLANS
    _attr_icon = "mdi:heat-pump-outline"
    _unrecorded_attributes = frozenset({"reasons"})

    def __init__(self, coordinator: ThrifthermCoordinator, unit_key: str) -> None:
        super().__init__(coordinator, "command", unit_key)

    @property
    def native_value(self) -> Any:
        unit = self.unit
        return None if unit is None or unit["command"] is None else unit["command"].plan

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        unit = self.unit
        if unit is None or unit["command"] is None:
            return None
        return {"unit_key": self._unit_key, **_unit_command_attrs(self.coordinator.data, unit)}


class HeatPumpUnitRunStateSensor(UnitEntity, SensorEntity):
    """What a further unit is doing, as the first one's run state sensor tells it."""

    _attr_translation_key = "heat_pump_unit_run_state"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = HEAT_PUMP_RUN_STATES
    _attr_icon = "mdi:air-conditioner"

    def __init__(self, coordinator: ThrifthermCoordinator, unit_key: str) -> None:
        super().__init__(coordinator, "run_state", unit_key)

    @property
    def native_value(self) -> Any:
        unit = self.unit
        return None if unit is None else unit["result"].run_state

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        unit = self.unit
        return None if unit is None else {"issues": list(unit["result"].issues)}


class HeatPumpUnitCopSensor(UnitEntity, SensorEntity):
    """The COP the decision of a further unit's group goes by (its curve with the correction, or measured)."""

    _attr_translation_key = "heat_pump_unit_cop"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 2
    _attr_icon = "mdi:heat-pump"
    _unrecorded_attributes = frozenset({"cop_map_by_outdoor_temp"})

    def __init__(self, coordinator: ThrifthermCoordinator, unit_key: str) -> None:
        super().__init__(coordinator, "cop", unit_key)

    @property
    def native_value(self) -> Any:
        unit = self.unit
        return None if unit is None else unit["decision_cop"]

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        unit = self.unit
        if unit is None:
            return None
        power = {"group_power_w": unit["group_power_w"]} if "group_power_w" in unit else {}
        # where it is measured: what the first one's sensor tells, and the measurement of this moment
        measured = {**_cop_attrs(unit), "measured_cop": unit["cop"].value} if unit["measured"] else {}
        return {"basis": unit["decision_cop_basis"], **measured, **power}


# What the first air conditioner has sensors for, for each further one: kind -> (device class, unit, value)
UNIT_VALUES: dict[str, tuple[SensorDeviceClass | None, str | None, Callable[[dict[str, Any]], float | None]]] = {
    "thermal_power": (SensorDeviceClass.POWER, UnitOfPower.WATT, lambda unit: unit["cop"].thermal_power_w),
    "electrical_power": (SensorDeviceClass.POWER, UnitOfPower.WATT, lambda unit: unit["result"].electrical_power_w),
    "measured_cop": (None, None, lambda unit: unit["cop"].value),
}


class HeatPumpUnitValueSensor(UnitEntity, SensorEntity):
    """Thermal power, electrical power or measured COP of a further air conditioner; unknown where it is not measured."""

    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: ThrifthermCoordinator, unit_key: str, kind: str) -> None:
        self._kind = kind  # before the entity id is made of the translation key
        self._attr_translation_key = f"heat_pump_unit_{kind}"
        device_class, unit_of_measurement, _ = UNIT_VALUES[kind]
        self._attr_device_class = device_class
        self._attr_native_unit_of_measurement = unit_of_measurement
        if kind == "measured_cop":
            self._attr_suggested_display_precision = 2
            self._attr_icon = "mdi:heat-pump"
        super().__init__(coordinator, kind, unit_key)

    @property
    def native_value(self) -> Any:
        unit = self.unit
        return None if unit is None else UNIT_VALUES[self._kind][2](unit)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        unit = self.unit
        if unit is None or self._kind != "electrical_power":
            return None
        return {"source": unit["result"].electrical_power_source}


class ThermostatPlanSensor(ThrifthermEntity, SensorEntity):
    """What the integration hands to the room thermostat."""

    _attr_translation_key = "room_thermostat_plan"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ROOM_PLANS
    _attr_icon = "mdi:thermostat"

    def __init__(self, coordinator: ThrifthermCoordinator, room_key: str) -> None:
        super().__init__(coordinator, "thermostat_plan", room_key)
        self.suggest_english_entity_id()

    def _cmd(self):
        if not self.coordinator.data:
            return None
        return self.coordinator.data.get("room_commands", {}).get(self._room_key)

    @property
    def native_value(self) -> Any:
        cmd = self._cmd()
        return None if cmd is None else cmd.plan

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        cmd = self._cmd()
        if cmd is None:
            return None
        echo = (self.coordinator.data.get("echoes_ignored") or {}).get(self._room_key)
        return {
            "control_mode": self.coordinator.data.get("room_control_mode"),
            "setpoint": cmd.target,
            "thermostat_setpoint": cmd.thermostat_target,
            "lead_k": cmd.lead_k,
            "reason": cmd.reason,
            "commands_sent": self.coordinator.data.get("room_control_mode") == "active",
            # the last jump of the thermostat that was no hand on the knob: a late radio echo, or the setpoint a valve
            # shows by itself once switched on again after the window
            "echo_ignored_at": None if echo is None else dt_util.utc_from_timestamp(echo[0]).isoformat(),
            "echo_ignored_value": None if echo is None else echo[1],
        }
