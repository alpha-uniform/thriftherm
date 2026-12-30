"""Diagnostics download for a Thriftherm config entry.

What a useful bug report needs is the shape of the installation and what the
engines made of it: which subsystems exist, what was planned and why, and what
has been learned so far. Nothing here is a credential, and entity ids have to stay
readable or the report is worthless. Only the people whose return ends away mode
are left out: the docs ask for the file in a public issue, and person.<first name>
has no place there (review 2026-11-08).
"""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from .const import CONF_AWAY_RETURN_PERSONS
from .coordinator import ThrifthermConfigEntry

TO_REDACT = {CONF_AWAY_RETURN_PERSONS}
REDACTED = "**REDACTED**"  # as Home Assistant's own diagnostics put it; its helper would make it a dependency


def _redacted(values: Any) -> dict[str, Any]:
    return {key: REDACTED if key in TO_REDACT and value else value for key, value in dict(values).items()}


def _command(obj: Any) -> dict[str, Any] | None:
    if obj is None:
        return None
    return {k: v for k, v in vars(obj).items() if not k.startswith("_")}


def _unit_report(unit: dict[str, Any]) -> dict[str, Any]:
    """What a unit's last cycle made of it, the first unit's and a further one's alike."""
    result = unit.get("result")
    return {
        "name": unit.get("name"),
        "group": unit.get("group"),
        "rooms": list(unit.get("rooms") or ()),
        "command": _command(unit.get("command")),
        "econ": _command(unit.get("econ")),
        "blocked": unit.get("blocked"),
        "resting": unit.get("resting"),
        "decision_cop": unit.get("decision_cop"),
        "decision_cop_basis": unit.get("decision_cop_basis"),
        "measured": unit.get("measured"),
        "gate_reasons": list(getattr(unit.get("cop"), "gate_reasons", ())),
        "run_state": getattr(result, "run_state", None),
        "heating_available": getattr(result, "heating_available", None),
        "defrost": _command(unit.get("defrost")),
    }


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: ThrifthermConfigEntry) -> dict[str, Any]:
    coordinator = getattr(entry, "runtime_data", None)
    if coordinator is None:
        # not loaded (its setup failed, or it is disabled): what there is, instead of an AttributeError
        return {"loaded": False, "entry": {"version": entry.version, "state": str(entry.state)}}
    data = coordinator.data or {}
    rooms = data.get("rooms") or {}
    report = {
        "entry": {
            "version": entry.version,
            "data": _redacted(entry.data),
            "options": _redacted(entry.options),
        },
        "installation": {
            "system_type": coordinator.system_type,
            "has_boiler": coordinator.has_boiler,
            "has_heat_source": coordinator.has_heat_source,
            "has_midea": coordinator.has_heat_pump,
            "cooling_allowed": coordinator.cooling_allowed,
            "rooms": [r.key for r in coordinator.builder.rooms],
        },
        "control": {
            "mode": coordinator.mode,
            "midea_control": coordinator.control_mode,
            "boiler_control": coordinator.boiler_control_mode,
            "room_control": coordinator.room_control_mode,
            "season": coordinator.season,
            "season_since_ts": coordinator.season_since_ts,
            "season_choice": coordinator.season_choice,
            "season_reason": coordinator.season_reason,
            "season_verdicts": coordinator.season_verdicts,
            "season_free_run": coordinator.free_run.to_storage(),
            "season_outdoor_hourly": coordinator.outdoor_hours.to_storage(),
            "unit_modes_seen": list(coordinator.unit_modes_seen),
            "setmode_topic": coordinator.boiler_setmode_topic if coordinator.has_boiler else None,
            "pump_mode": coordinator.pump_mode,
        },
        "plans": {
            "boiler": _command(data.get("boiler_command")),
            "midea": _command(data.get("midea_command")),
            "rooms": {key: _command(cmd) for key, cmd in (data.get("room_commands") or {}).items()},
        },
        "rooms": {
            key: {
                "target": getattr(result, "target", None),
                "target_reason": getattr(result, "target_reason", None),
                "demand": getattr(result, "demand", None),
                "heating_allowed": getattr(result, "heating_allowed", None),
                "cool_target": getattr(result, "cool_target", None),
                "cool_target_reason": getattr(result, "cool_target_reason", None),
                "cooling_allowed": getattr(result, "cooling_allowed", None),
                "issues": list(getattr(result, "issues", ()) or ()),
            }
            for key, result in rooms.items()
        },
        "learning": {
            "cop_map": coordinator.cop_map.to_storage(),
            "cop_map_by_outdoor_temp": data.get("cop_map"),  # with the COP of each band, for the shipped map (docs/PUBLISHING.md)
            "heat_rates": coordinator.heat_rates.to_dict(),
            "cool_rates": coordinator.cool_rates.to_dict(),
            "balance_hints": data.get("balance_hints"),
            "ac_cool_rates": coordinator.ac_cool_rates.to_dict(),
            "boiler_memory": coordinator.boiler_memory.to_storage(),
            # ts, outdoor, flow, return, spread, rooms calling, rooms able, burner share, curve correction used,
            # target minus actual per room
            "boiler_load_log": list(coordinator.load_log)[-120:],
        },
        "safety": _command(data.get("safety")),
    }
    groups, units = coordinator.builder.heat_pump_groups, coordinator.builder.heat_pump_units
    if coordinator.builder.params.heat_pump_off_by_forecast:  # preview: what each outdoor unit's meter showed
        of_group = coordinator.heat_pump_units
        report["rest_or_off"] = {
            g.key: g.meter.shown(sum(1 for u in of_group if u.group is g)) for g in coordinator.heat_pump_groups
        }
    if coordinator.has_heat_pump and data:
        coordinator.refresh_unit_names()
        advice = data.get("advice")
        report["first_unit"] = _unit_report({
            "name": coordinator.heat_pump_units[0].display_name,
            "group": coordinator.heat_pump_groups[0].key,
            "rooms": data.get("midea_rooms"),
            "command": data.get("midea_command"),
            "econ": data.get("econ"),
            "blocked": advice.blocked.get("midea") if advice else None,
            "resting": data.get("resting"),
            "decision_cop": data.get("decision_cop"),
            "decision_cop_basis": data.get("decision_cop_basis"),
            "measured": data.get("midea_measured"),
            "cop": data.get("cop"),
            "result": data.get("midea"),
            "defrost": data.get("defrost"),
        })
    if len(units) > 1:  # several heat pumps: what the further units do, and how they are laid out
        coordinator.refresh_unit_names()
        first_name, group_name = coordinator.heat_pump_units[0].display_name, coordinator.heat_pump_groups[0].display_name
        report["further_units"] = {key: _unit_report(unit) for key, unit in (data.get("further_units") or {}).items()}
        if len(groups) > 1:  # each further outdoor unit's own table; the first one's is "cop_map" above
            duct = {u.group: u.duct_factor for u in reversed(units[1:])}  # its first indoor unit's
            report["learning"]["cop_map_by_group"] = {
                g.key: {**g.cop_map.to_storage(), "by_outdoor_temp": g.cop_map.to_dict(duct.get(g.key, 1.0))}
                for g in coordinator.heat_pump_groups[1:]
            }
        metered = any(g.power_sensor for g in groups[1:])  # said only once a further outdoor unit has a meter
        report["heat_pump_layout"] = {
            "groups": [
                {
                    "key": g.key, "name": group_name if g.key == groups[0].key and group_name else g.name,
                    "cop_profile": g.cop_profile, "cop_correction_pct": g.cop_correction_pct,
                    "min_outdoor_temp": g.min_outdoor_temp,
                    **({"power_meter": bool(g.power_sensor)} if metered else {}),
                }
                for g in groups
            ],
            "units": [
                {
                    "key": u.key, "name": first_name if u.key == units[0].key and first_name else u.name,
                    "group": u.group, "climate": u.climate,
                }
                for u in units
            ],
        }
    return report
