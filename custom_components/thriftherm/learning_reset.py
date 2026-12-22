"""What the controller has learned, and when that knowledge no longer applies.

Learned values describe the installation as it was: a heating curve correction
fits the radiators and the hydraulic balance, a COP table fits the unit and its
airflow, a heat-up rate fits a room's sensor and thermostat. When the user changes
exactly those settings, the old values would steer the new setup, so the affected
area is forgotten. Anything else is kept. A duct factor is not among them: the table
holds its heat without it and scales. It stays in the stored fingerprint only for an
older version, which compares it and would forget its table.

No Home Assistant imports: the comparison is plain data and unit-tested.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from typing import Any

from .adapters.config import heat_pump_layout
from .const import (
    CONF_BOILER_CURVE_COLD,
    CONF_BOILER_CURVE_WARM,
    CONF_HEAT_PUMP_AIRFLOW_CURVE,
    CONF_HEAT_PUMP_CLIMATE,
    CONF_HEAT_PUMP_DUCT_FACTOR,
    CONF_HEAT_PUMP_INTAKE_TEMP,
    CONF_HEAT_PUMP_OUTLET_TEMP,
    CONF_HEAT_PUMP_ROOM,
    CONF_ROOM_HEAT_PUMP,
    CONF_ROOM_HEAT_PUMP_UNIT,
    CONF_ROOM_KEY,
    CONF_ROOM_TEMP,
    CONF_ROOMS,
    DEFAULT_BOILER_CURVE_COLD,
    DEFAULT_BOILER_CURVE_WARM,
    DEFAULT_HEAT_PUMP_DUCT_FACTOR,
    FIRST_HEAT_PUMP_KEY,
)
from .engines.common import as_float

SCOPE_BOILER = "boiler"
SCOPE_HEAT_PUMP = "heat_pump"
SCOPE_ROOMS = "rooms"
SCOPES = (SCOPE_BOILER, SCOPE_HEAT_PUMP, SCOPE_ROOMS)

REASON_USER = "user"
REASON_CONFIGURATION = "configuration_changed"

_ROOM_PREFIX = "room:"
# a further outdoor unit's COP table (docs/PHASE14_HEAT_PUMP_GROUPS.md); the first one's is SCOPE_HEAT_PUMP
_GROUP_PREFIX = "heat_pump_group:"
# settings that invalidate nothing any more; a basis may carry them
# The room's thermostat left its fingerprint on 2026-11-15: a room put from Better Thermostat on its valves (or back)
# heats the same radiators, and its heat-up rates were forgotten. A basis stored with it still matches.
# The COP profile of a further outdoor unit only says what is assumed without a measurement: no table rests on it.
_RETIRED = {
    SCOPE_BOILER: ("flow_min", "flow_max"), SCOPE_HEAT_PUMP: ("duct_factor", "cop_profile"), SCOPE_ROOMS: ("thermostat",),
}


def _fingerprint(values: Mapping[str, Any]) -> str:
    return json.dumps(values, sort_keys=True, default=str)


def _as_float(value: Any, default: float) -> float:
    number = as_float(value)
    return default if number is None else number


def basis(config: Mapping[str, Any], stored: Any = None) -> dict[str, str]:
    """Fingerprint of the settings each learned area depends on.

    `stored`: the basis the learned values were stored with. An outdoor unit left without an indoor unit, or with several,
    keeps its fingerprint from there, so its table is checked against the unit it is measured on next.
    """
    rooms = [r for r in (config.get(CONF_ROOMS) or []) if r.get(CONF_ROOM_KEY)]
    result = {
        # the flow limits only cut the curve off; how far it is off for these radiators stays the same
        SCOPE_BOILER: _fingerprint(
            {
                "curve_cold": _as_float(config.get(CONF_BOILER_CURVE_COLD), DEFAULT_BOILER_CURVE_COLD),
                "curve_warm": _as_float(config.get(CONF_BOILER_CURVE_WARM), DEFAULT_BOILER_CURVE_WARM),
            }
        ),
        SCOPE_HEAT_PUMP: _fingerprint(
            {
                "climate": config.get(CONF_HEAT_PUMP_CLIMATE),
                "intake": config.get(CONF_HEAT_PUMP_INTAKE_TEMP),
                "outlet": config.get(CONF_HEAT_PUMP_OUTLET_TEMP),
                "airflow_curve": (config.get(CONF_HEAT_PUMP_AIRFLOW_CURVE) or "").replace(" ", ""),
                "duct_factor": _as_float(config.get(CONF_HEAT_PUMP_DUCT_FACTOR), DEFAULT_HEAT_PUMP_DUCT_FACTOR),
                "installed_in": config.get(CONF_HEAT_PUMP_ROOM),
                # what the first unit serves: a room of a further unit changes nothing the COP table learned
                "serves": sorted(
                    str(r[CONF_ROOM_KEY]) for r in rooms
                    if r.get(CONF_ROOM_HEAT_PUMP)
                    and str(r.get(CONF_ROOM_HEAT_PUMP_UNIT) or FIRST_HEAT_PUMP_KEY) == FIRST_HEAT_PUMP_KEY
                ),
            }
        ),
    }
    groups, units = heat_pump_layout(config)
    for group in groups[1:]:
        # By its indoor unit, the one it is measured on. With none, or several, the table keeps its fingerprint: nothing is
        # measured there, and which of several it was measured on says neither their order nor their number.
        members = [u for u in units if u.group == group.key]
        unit = members[0] if len(members) == 1 else None
        if unit is None:
            if isinstance(stored, Mapping) and _GROUP_PREFIX + group.key in stored:
                result[_GROUP_PREFIX + group.key] = stored[_GROUP_PREFIX + group.key]
            continue
        result[_GROUP_PREFIX + group.key] = _fingerprint(
            {
                "climate": unit.climate,
                "intake": unit.intake_temp,
                "outlet": unit.outlet_temp,
                "airflow_curve": unit.airflow_curve,
                "duct_factor": unit.duct_factor,
                "installed_in": unit.room,
                "serves": sorted(
                    str(r[CONF_ROOM_KEY]) for r in rooms
                    if r.get(CONF_ROOM_HEAT_PUMP) and str(r.get(CONF_ROOM_HEAT_PUMP_UNIT) or FIRST_HEAT_PUMP_KEY) == unit.key
                ),
            }
        )
    for room in rooms:
        result[_ROOM_PREFIX + str(room[CONF_ROOM_KEY])] = _fingerprint({"temperature": room.get(CONF_ROOM_TEMP)})
    return result


def _comparable(scope: str, fingerprint: Any) -> Any:
    """A fingerprint without the settings that invalidate nothing any more."""
    retired = _RETIRED.get(scope)
    if not retired or not isinstance(fingerprint, str):
        return fingerprint
    try:
        values = json.loads(fingerprint)
    except ValueError:
        return fingerprint
    if not isinstance(values, dict):
        return fingerprint
    return _fingerprint({k: v for k, v in values.items() if k not in retired})


def invalidated(stored: Any, current: Mapping[str, str]) -> tuple[set[str], set[str]]:
    """Scopes and rooms whose settings changed since the learned values were stored.

    Without a stored basis (first start of this version) nothing is invalidated:
    the values were learned on the setup that is configured now. A room that is
    new or was removed has nothing learned worth resetting.
    """
    if not isinstance(stored, Mapping):
        return set(), set()
    scopes = {
        s for s in (SCOPE_BOILER, SCOPE_HEAT_PUMP) if s in stored and _comparable(s, stored[s]) != _comparable(s, current.get(s))
    }
    rooms = {
        key[len(_ROOM_PREFIX):]
        for key, value in current.items()
        if key.startswith(_ROOM_PREFIX) and key in stored
        and _comparable(SCOPE_ROOMS, stored[key]) != _comparable(SCOPE_ROOMS, value)
    }
    if rooms:
        scopes.add(SCOPE_ROOMS)
    return scopes, rooms


def invalidated_groups(stored: Any, current: Mapping[str, str]) -> set[str]:
    """The further outdoor units whose settings changed since their COP tables were stored."""
    if not isinstance(stored, Mapping):
        return set()
    return {
        key[len(_GROUP_PREFIX):]
        for key, value in current.items()
        if key.startswith(_GROUP_PREFIX) and key in stored
        and _comparable(SCOPE_HEAT_PUMP, stored[key]) != _comparable(SCOPE_HEAT_PUMP, value)
    }


def normalise_scopes(scopes: Iterable[str] | None) -> tuple[str, ...]:
    chosen = set(SCOPES if scopes is None else scopes)
    return tuple(s for s in SCOPES if s in chosen)
