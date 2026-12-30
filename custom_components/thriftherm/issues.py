"""Repair issues: make silent degradation visible.

Several conditions do not break the integration but quietly reduce it to less
than it promises — a room with no heating window never leaves setback, an
uncalibrated airflow curve means no COP is ever measured, a lost eBUS signal
means the boiler is back on its own knob. Each of those deserves a line in
Settings → Repairs instead of a value that silently stays empty.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util

from .config_schema import ROOM_KEY_RESERVED_ENDING
from .const import (
    CONF_BOILER_CYLINDER_TEMP,
    CONF_BOILER_STATE_NUMBER,
    CONF_ELECTRICITY_PRICE_ENTITY,
    CONF_GAS_PRICE_ENTITY,
    CONF_HEAT_PUMP_ROOM,
    CTRL_ACTIVE,
    DOMAIN,
    MODE_HEAT_PUMP_ONLY,
    MODE_OFF,
    SYSTEM_GAS,
)
from .engines import boiler as boiler_engine
from .engines import pump_mode
from .engines.hot_water import RESULT_TOO_COLD, RESULT_UNMEASURED

_ISSUE_PREFIX = "thriftherm_"
# After a restart the first evaluation runs before ebusd has republished its
# values; flagging that would put a repair entry up on every restart.
BOILER_UNAVAILABLE_GRACE_S = 600.0
# ebusd polls the status number among its other values, a round can take several minutes: half an hour without any
# value means it does not come (mail 30.11.2026: the ebusd name filter let it through once, then never again)
STATE_NUMBER_SILENT_GRACE_S = 1800.0


# A sensor, or a heat pump where nothing else heats, away this long is told as a repair: a battery change or a restart of
# its integration is over by then. Until the audit of 2026-12 these were attributes of the safety sensor only, and a
# room without a reading stayed cold without a word.
SENSOR_MISSING_GRACE_S = 1800.0
EVALUATION_FAILING_ISSUE = _ISSUE_PREFIX + "evaluation_failing"

SCHEDULE_MISSING_GRACE_S = 120.0  # the schedule integration may load after us

# The last hand-back of a boiler addressed through entities did not go through: it outlives the
# entry that raised it (disabled or deleted), so no cycle keeps it in step (review 2026-11-08).
HAND_BACK_ISSUE = _ISSUE_PREFIX + "boiler_not_handed_back"


def _sustained(coordinator: Any, key: str, active: bool, grace_s: float, pending: set[str] | None = None) -> bool:
    """True once a condition has held for `grace_s`; restarting the clock when it clears.

    A condition that holds but not yet for long enough is put into `pending`: undecided.
    """
    since_map = coordinator.issue_since
    if not active:
        since_map.pop(key, None)
        return False
    now = time.time()
    since = since_map.setdefault(key, now)
    held = now - since >= grace_s
    if not held and pending is not None:
        pending.add(key)
    return held


@dataclass(frozen=True)
class _Unit:
    """An indoor unit as the repairs see it; the first one's settings are the flat ones."""

    name: str | None  # what a text calls it; None where there is but one
    suffix: str  # ends the issue id: nothing for the first one
    installed_in: str | None
    duct_factor: float
    airflow_curve: tuple
    alone: bool  # the only one on its outdoor unit: only there the COP is measured
    away: str  # the safety issue that says it is away
    rooms: tuple  # the rooms it serves
    heats: bool  # it can heat: of one that cannot nothing is missing and nothing to set up


def _units(coordinator: Any) -> list[_Unit]:
    units = list(coordinator.heat_pump_units)
    keys = {unit.key for unit in units}
    served: dict[str, list[Any]] = {}
    for room in coordinator.builder.rooms:
        if room.served_by_heat_pump:  # a room whose unit is not there is the first one's, as the coordinator has it
            key = getattr(room, "heat_pump_unit", None)
            served.setdefault(key if key in keys else units[0].key, []).append(room)
    found = []
    for unit in units:
        first, cfg = unit is units[0], unit.cfg
        name = None if len(units) == 1 else unit.display_name or (unit.key if cfg is None else cfg.name)
        found.append(
            _Unit(
                name=name,
                suffix="" if first else f"_{unit.key}",
                # read from the configuration: on the first cycle after a start there is no data yet
                installed_in=coordinator.config.get(CONF_HEAT_PUMP_ROOM) if first else cfg.room,
                duct_factor=coordinator.builder.params.duct_factor if first else cfg.duct_factor,
                airflow_curve=coordinator.builder.params.airflow_curve if first else cfg.airflow_curve,
                alone=sum(1 for other in units if other.group is unit.group) == 1,
                away="midea_unavailable" if first else f"midea_unit_unavailable:{unit.key}",
                rooms=tuple(served.get(unit.key, ())),
                heats=getattr(coordinator, "unit_can_heat", lambda _unit: True)(unit),
            )
        )
    return found


def detect(
    hass: HomeAssistant, coordinator: Any, data: dict[str, Any] | None = None, pending: set[str] | None = None
) -> dict[str, dict[str, str]]:
    """Return the issues that currently apply, keyed by issue id.

    `data` is the result of the cycle that just ran; the coordinator publishes it only after
    the issues are synced. Reads state but touches no registry, so it stays straightforward to test.
    """
    found: dict[str, dict[str, str]] = {}
    data = data if data is not None else (coordinator.data or {})

    # the rooms that have cooling numbers (number.py): only their ids can collide with another room's
    cooled = {
        room.key: room.name
        for room in coordinator.builder.rooms
        if getattr(coordinator, "cooling_allowed", False) and getattr(room, "served_by_heat_pump", False)
    }
    for room in coordinator.builder.rooms:
        other = room.key[: -len(ROOM_KEY_RESERVED_ENDING)] if room.key.endswith(ROOM_KEY_RESERVED_ENDING) else None
        if other in cooled:
            # set up before the form refused such a name: the cooling comfort of the one and the heating comfort of
            # the other get the same unique id, and one of the two entities is missing (review 2026-11-13)
            found[f"room_names_collide_{room.key}"] = {
                "translation_key": "room_names_collide", "room": room.name, "other": cooled[other],
            }
        missing = bool(room.schedule_entity) and hass.states.get(room.schedule_entity) is None
        if _sustained(coordinator, f"schedule_missing_{room.key}", missing, SCHEDULE_MISSING_GRACE_S, pending):
            # the helper was deleted or renamed: the room silently falls back to
            # the text windows, which are usually empty once a helper was chosen
            found[f"schedule_missing_{room.key}"] = {
                "translation_key": "schedule_missing",
                "room": room.name,
                "entity_id": room.schedule_entity,
            }
        elif not missing and not room.schedule_entity and not room.schedule_weekday and not room.schedule_weekend:
            found[f"no_schedule_{room.key}"] = {"translation_key": "no_schedule", "room": room.name}
        # a second schedule that is gone: on it the room keeps its usual schedule without a word
        second_entity = getattr(room, "second_schedule_entity", None)
        gone = bool(second_entity) and hass.states.get(second_entity) is None
        if _sustained(coordinator, f"second_schedule_missing_{room.key}", gone, SCHEDULE_MISSING_GRACE_S, pending):
            found[f"second_schedule_missing_{room.key}"] = {
                "translation_key": "schedule_missing", "room": room.name, "entity_id": second_entity,
            }
        # a cooling schedule that is gone: the room is cooled to its comfort all day (docs/PHASE12_COOLING.md §3.2)
        cooling_entity = getattr(room, "cooling_schedule_entity", None)
        gone = bool(cooling_entity) and getattr(coordinator, "cooling_allowed", False) and hass.states.get(cooling_entity) is None
        if _sustained(coordinator, f"cooling_schedule_missing_{room.key}", gone, SCHEDULE_MISSING_GRACE_S, pending):
            found[f"cooling_schedule_missing_{room.key}"] = {
                "translation_key": "cooling_schedule_missing", "room": room.name, "entity_id": cooling_entity,
            }

    safety = data.get("safety")
    frost = tuple(getattr(safety, "frost_rooms", ()) or ()) if safety is not None else ()
    if frost and getattr(coordinator, "cooling_season", False):
        # The heat pump never heats in the cooling season, and without a boiler nothing does (§8): a person has to look.
        names = {room.key: room.name for room in coordinator.builder.rooms}
        found["frost_in_cooling_season"] = {
            "translation_key": "frost_in_cooling_season", "rooms": ", ".join(names.get(key, key) for key in frost),
        }
    if safety is not None and "temperature_unit_not_celsius" in safety.issues:
        found["temperature_unit_not_celsius"] = {"translation_key": "temperature_unit_not_celsius"}

    listed = tuple(getattr(safety, "issues", ()) or ()) if safety is not None else ()
    for room in coordinator.builder.rooms:
        blind = f"room_temperature_missing:{room.key}" in listed
        if _sustained(coordinator, f"room_temperature_missing_{room.key}", blind, SENSOR_MISSING_GRACE_S, pending):
            found[f"room_temperature_missing_{room.key}"] = {"translation_key": "room_temperature_missing", "room": room.name}
    # not where none was chosen: that is the setup, said in its form
    no_outdoor = any(i.startswith("outdoor_temperature_missing") and not i.endswith(":not_configured") for i in listed)
    if _sustained(coordinator, "outdoor_temperature_missing", no_outdoor, SENSOR_MISSING_GRACE_S, pending):
        found["outdoor_temperature_missing"] = {"translation_key": "outdoor_temperature_missing"}
    # a price sensor that gives no usable value: the typed price stands in, quietly (adapters/inputs.live_prices)
    prices = getattr(data.get("snapshot"), "prices", None)
    config = getattr(coordinator, "config", None) or {}
    for kind, key, used_from, typed in (
        ("electricity", CONF_ELECTRICITY_PRICE_ENTITY, "electricity_from", "electricity_eur_kwh"),
        ("gas", CONF_GAS_PRICE_ENTITY, "gas_from", "gas_eur_kwh"),
    ):
        sensor = config.get(key)
        if kind == "gas" and getattr(prices, "system_type", SYSTEM_GAS) != SYSTEM_GAS:
            sensor = None  # kept from a gas setup, not read for another system (review 14.12.2026)
        unusable = bool(sensor) and prices is not None and getattr(prices, used_from, None) is None
        if _sustained(coordinator, f"price_sensor_unusable_{kind}", unusable, SENSOR_MISSING_GRACE_S, pending):
            found[f"price_sensor_unusable_{kind}"] = {
                "translation_key": "price_sensor_unusable",
                "sensor": str(sensor),
                "price": f"{round(getattr(prices, typed), 4):g}",
            }
    # the heat pump away where nothing else heats: the mode that leaves the boiler blocked, or no other source at all
    alone = getattr(coordinator, "mode", None) == MODE_HEAT_PUMP_ONLY or not getattr(coordinator, "has_heat_source", True)
    # not in the mode Off, nor in the cooling season: nothing is to heat then, and a unit put away for the summer is no outage
    heating = getattr(coordinator, "mode", None) != MODE_OFF and not getattr(coordinator, "cooling_season", False)
    units = [u for u in _units(coordinator) if u.heats] if coordinator.has_heat_pump else []
    for unit in units:
        issue = f"heat_pump_unavailable_only_source{unit.suffix}"
        # beside further units, one without rooms leaves nothing to cool down
        away = alone and heating and unit.away in listed and (unit.name is None or bool(unit.rooms))
        if _sustained(coordinator, issue, away, SENSOR_MISSING_GRACE_S, pending):
            found[issue] = (
                {"translation_key": "heat_pump_unavailable_only_source"} if unit.name is None
                else {"translation_key": "heat_pump_unit_unavailable_only_source", "unit": unit.name}
            )

    rooms = data.get("rooms") or {}
    for room in coordinator.builder.rooms:
        result = rooms.get(room.key)
        if result is not None and "thermostat_silent" in result.issues:
            # a valve that fell out of the radio network keeps its last setpoint: the room
            # neither warms nor cools as planned, and only a restart of the valve helps
            found[f"thermostat_silent_{room.key}"] = {"translation_key": "thermostat_silent", "room": room.name}
        # A valve behind Better Thermostat that opens only more than 0.5 K below its setpoint (a TRVZB at −1): its room
        # stays below its target (seen 2026-11-15). Gone by itself once the valve is set finer.
        # A valve driven directly whose sensor selection or input is switched off in HA (seen 2026-11-15 at three
        # TRVZBT, nobody knew why): it cannot take the room's temperature and goes by its own sensor and an offset.
        switched_off = tuple(getattr(coordinator, "disabled_valve_entities", lambda _room: ())(room))
        if switched_off:
            found[f"valve_entities_disabled_{room.key}"] = {
                "translation_key": "valve_entities_disabled", "room": room.name, "entities": ", ".join(switched_off),
            }
        # A valve driven directly that a person set not to shut fully at rest (reported 30.11.2026): it keeps heating
        # its room whenever another one makes the boiler run. Gone by itself once it is set to shut.
        idle_open = tuple(getattr(coordinator, "idle_open_valves", lambda _room: ())(room))
        if idle_open:
            found[f"valve_idle_open_{room.key}"] = {
                "translation_key": "valve_idle_open", "room": room.name,
                "valves": ", ".join(valve for valve, _pct in idle_open), "open": f"{max(p for _v, p in idle_open):.0f}",
            }
        coarse = tuple(getattr(coordinator, "coarse_valves", lambda _room: ())(room))
        if coarse:
            found[f"valve_threshold_{room.key}"] = {
                "translation_key": "valve_threshold_coarse", "room": room.name,
                "valves": ", ".join(valve for valve, _k in coarse), "threshold": f"{max(k for _v, k in coarse):.1f}",
            }

    for unit in units:
        # One point draws no line. Beside further units a multi-split's is not asked for: its COP is never measured.
        if len(unit.airflow_curve) < 2 and (unit.name is None or unit.alone):
            found[f"airflow_not_calibrated{unit.suffix}"] = (
                {"translation_key": "airflow_not_calibrated"} if unit.name is None
                else {"translation_key": "airflow_not_calibrated_unit", "unit": unit.name}
            )
        elsewhere = [r for r in unit.rooms if r.key != unit.installed_in]
        # a duct factor at or above 1 means no ducts are fitted: the warm air
        # stays in the room the unit stands in, whatever it is meant to serve.
        # Without a room chosen for the unit nothing can be said: the setup asks for the unit
        # before the rooms exist, so a fresh installation has none yet.
        if unit.installed_in and elsewhere and unit.duct_factor >= 0.95:
            rooms_said = ", ".join(r.name for r in elsewhere)
            found[f"heat_stays_in_the_room{unit.suffix}"] = (
                {"translation_key": "heat_stays_in_the_room", "rooms": rooms_said} if unit.name is None
                else {"translation_key": "heat_stays_in_the_room_unit", "unit": unit.name, "rooms": rooms_said}
            )

    if coordinator.has_boiler:
        if getattr(coordinator, "boiler_control_mode", None) == CTRL_ACTIVE and getattr(coordinator, "has_pump_mode", False):
            mode = getattr(coordinator, "pump_mode", None)
            if mode is None and pending is not None:
                pending.add("pump_mode_post_run")  # not read yet: a notice the user ignored stays ignored over a restart
            elif mode == pump_mode.POST_RUN:
                found["pump_mode_post_run"] = {"translation_key": "pump_mode_post_run"}
        # a clear bottleneck (engines/flow_driver.clear_case): three weeks of one room setting the flow with its valve
        # fully open and a line far above the others'. Short of that it is only shown (a tenant often cannot touch it).
        clear = getattr(data.get("boiler_command"), "flow_driver_clear", None)
        if clear:
            names = {room.key: room.name for room in coordinator.builder.rooms}
            found[f"flow_driver_clear_{clear['room']}"] = {
                "translation_key": "flow_driver_clear", "room": names.get(clear["room"], clear["room"]),
                "above": f"{clear['above_median_k']:.1f}", "share": f"{100 * clear['hours_share']:.0f}",
            }
        boiler = data.get("boiler")
        unavailable = boiler is not None and getattr(boiler, "available", True) is False
        if _sustained(coordinator, "boiler_data_unavailable", unavailable, BOILER_UNAVAILABLE_GRACE_S, pending):
            found["boiler_data_unavailable"] = {"translation_key": "boiler_data_unavailable"}
        # the status number set up but silent while the rest of the boiler reads: Boiler state stays unknown, and the
        # burner and hot water go by the coarse Status01 (mail 30.11.2026)
        state_entity = coordinator.config.get(CONF_BOILER_STATE_NUMBER)
        silent = (
            bool(state_entity)
            and not getattr(coordinator, "boiler_entities", None)
            and boiler is not None
            and getattr(boiler, "available", False) is True
            and getattr(boiler, "state_number", None) is None
        )
        if _sustained(coordinator, "boiler_state_number_silent", silent, STATE_NUMBER_SILENT_GRACE_S, pending):
            found["boiler_state_number_silent"] = {
                "translation_key": "boiler_state_number_silent", "entity_id": str(state_entity),
            }
        cmd = data.get("boiler_command")
        if (
            getattr(coordinator, "boiler_control_mode", None) == CTRL_ACTIVE
            and not getattr(coordinator, "boiler_entities", None)
            and getattr(cmd, "legionella_chosen", False)
        ):
            if cmd.legionella_last_result == RESULT_TOO_COLD and cmd.legionella_last_peak_c is not None:
                found["legionella_too_cold"] = {
                    "translation_key": "legionella_too_cold", "peak": f"{cmd.legionella_last_peak_c:.1f}",
                }
            sensor = coordinator.config.get(CONF_BOILER_CYLINDER_TEMP)
            if cmd.legionella_last_result == RESULT_UNMEASURED and sensor:
                # nobody saw whether the cylinder got hot, while the everyday temperature relies on it
                found["legionella_unmeasured"] = {"translation_key": "legionella_unmeasured", "entity_id": str(sensor)}
        fault = getattr(coordinator, "boiler_fault", None)
        if boiler_engine.overheated(fault, time.time()):
            found["boiler_overheated"] = {
                "translation_key": "boiler_overheated",
                "flow": f"{fault.overheat_c:.0f}",
                "time": dt_util.as_local(dt_util.utc_from_timestamp(fault.overheat_ts)).strftime("%Y-%m-%d %H:%M"),
            }

    return found


def _ours(hass: HomeAssistant) -> set[str]:
    return {
        issue_id
        for (domain, issue_id) in ir.async_get(hass).issues
        if domain == DOMAIN and issue_id.startswith(_ISSUE_PREFIX) and issue_id != HAND_BACK_ISSUE
    }


def async_raise_hand_back(hass: HomeAssistant, number: str, switch: str) -> None:
    """The heating may stay blocked with nothing of ours left to lift it: say which entities to set by hand."""
    ir.async_create_issue(
        hass,
        DOMAIN,
        HAND_BACK_ISSUE,
        is_fixable=False,
        is_persistent=True,  # a restart before anybody read it must not hide it
        severity=ir.IssueSeverity.ERROR,
        translation_key="boiler_not_handed_back",
        translation_placeholders={"number": number, "switch": switch},
    )


def async_raise_evaluation_failing(hass: HomeAssistant, error: str) -> None:
    """Cycle after cycle fails: nothing is controlled, and all there is to see are unavailable entities. The next cycle
    that runs deletes it (async_sync: it is not among the issues that apply)."""
    ir.async_create_issue(
        hass,
        DOMAIN,
        EVALUATION_FAILING_ISSUE,
        is_fixable=False,
        severity=ir.IssueSeverity.ERROR,
        translation_key="evaluation_failing",
        translation_placeholders={"error": error},
    )


def async_clear_hand_back(hass: HomeAssistant) -> None:
    """The boiler's entities took a command of ours again: what the issue asked for is done."""
    ir.async_delete_issue(hass, DOMAIN, HAND_BACK_ISSUE)


def async_clear(hass: HomeAssistant) -> None:
    """Delete every issue of this integration, once nothing watches them any more (disabled or removed).

    Not on a reload: the next cycle keeps what still applies, and an issue deleted and created
    again would come back although the user had ignored it.
    """
    for issue_id in _ours(hass):
        ir.async_delete_issue(hass, DOMAIN, issue_id)


async def async_sync(hass: HomeAssistant, coordinator: Any, data: dict[str, Any] | None = None) -> None:
    """Create the issues that apply now and clear the ones that no longer do.

    An issue whose condition holds again but is still inside its grace time is left as it is:
    the first cycle after a restart used to delete it, and it came back minutes later although
    the user had ignored it.
    """
    pending: set[str] = set()
    current = detect(hass, coordinator, data, pending)
    existing = _ours(hass) - {_ISSUE_PREFIX + issue_id for issue_id in pending}
    for issue_id, info in current.items():
        full_id = _ISSUE_PREFIX + issue_id
        placeholders = {k: v for k, v in info.items() if k != "translation_key"}
        ir.async_create_issue(
            hass,
            DOMAIN,
            full_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=info["translation_key"],
            translation_placeholders=placeholders or None,
        )
        existing.discard(full_id)
    for stale in existing:
        ir.async_delete_issue(hass, DOMAIN, stale)
