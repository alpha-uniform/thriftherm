"""Thriftherm – demand-driven heating for Home Assistant.

Plans (and, once released, controls) an own gas boiler (over ebusd, or through
two entities), an optional
air-to-air heat pump and the room thermostats. Every controller starts in plan
only mode and writes nothing until active control is released and selected.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Collection
from contextlib import suppress
from dataclasses import replace

import voluptuous as vol
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import Event, HassJob, HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType
from homeassistant.loader import async_get_integration
from homeassistant.util import dt as dt_util

from .const import (
    CONF_DEFAULT_HEAT_RATE_HEAT_PUMP,
    CONF_SYSTEM_TYPE,
    CONFIG_VERSION,
    CTRL_ACTIVE,
    DEFAULT_DEFAULT_HEAT_RATE_HEAT_PUMP,
    DEFAULT_SYSTEM_TYPE,
    DOMAIN,
    COOLING_PLATFORMS,
    PLATFORMS,
    SERVICE_BOOST,
    SERVICE_CLEAR_AWAY,
    SERVICE_CLEAR_OVERRIDE,
    SERVICE_RESET_LEARNING,
    SERVICE_SET_AWAY,
    SERVICE_SET_OVERRIDE,
    SERVICE_START_BALANCING,
    SERVICE_STOP_BALANCING,
    STORAGE_KEY,
    STORAGE_VERSION,
)
from . import card, issues, learning_reset
from .config_schema import known_keys
from .coordinator import ThrifthermConfigEntry, ThrifthermCoordinator

_LOGGER = logging.getLogger(__name__)
# the option for a heating curve of its own per room, gone since 2026-11-13 (see async_setup_entry)
RETIRED_CURVE_PER_ROOM = "boiler_load_model"

# hass.data key: entry id -> (the heat pump climates, let-go) of an entry unloaded neither disabled nor yet deleted. A delete
# carries it out, and so does the next run of a reload that does not go on with that unit actively or fails to start.
PENDING_LET_GO = f"{DOMAIN}_pending_let_go"
# the run unloaded for a reload, until the next one is up: it hands back the valves the new one drives no more (§7)
PENDING_VALVES = f"{DOMAIN}_pending_valves"

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

SET_OVERRIDE_SCHEMA = vol.Schema(
    {
        vol.Required("room"): cv.string,
        vol.Required("temperature"): vol.All(vol.Coerce(float), vol.Range(min=5, max=30)),
        vol.Optional("duration_min"): vol.All(vol.Coerce(int), vol.Range(min=5, max=1440)),
    }
)
CLEAR_OVERRIDE_SCHEMA = vol.Schema({vol.Optional("room"): cv.string})
RESET_LEARNING_SCHEMA = vol.Schema(
    {
        vol.Optional("scope"): vol.All(cv.ensure_list, [vol.In(learning_reset.SCOPES)]),
        vol.Optional("rooms"): vol.All(cv.ensure_list, [cv.string]),
    }
)
SET_AWAY_SCHEMA = vol.Schema({vol.Optional("return_time"): cv.datetime, vol.Optional("clear_return_time"): cv.boolean})
# no fields: a return time meant for set_away is refused, not taken as an end of the absence (review 2026-11-08)
CLEAR_AWAY_SCHEMA = vol.Schema({})
START_BALANCING_SCHEMA = vol.Schema(
    {vol.Optional("until"): cv.datetime, vol.Optional("free_day_only"): cv.boolean, vol.Optional("at_once"): cv.boolean}
)
STOP_BALANCING_SCHEMA = vol.Schema({})
BOOST_SCHEMA = vol.Schema(
    {
        vol.Required("room"): cv.string,
        vol.Optional("duration_min"): vol.All(vol.Coerce(int), vol.Range(min=5, max=240)),
    }
)


def _coordinators(hass: HomeAssistant) -> list[ThrifthermCoordinator]:
    """Loaded coordinators; a service call without any is an error, not a silent no-op."""
    found = [entry.runtime_data for entry in hass.config_entries.async_entries(DOMAIN) if hasattr(entry, "runtime_data")]
    if not found:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="not_loaded")
    return found


def _require_room(coord: ThrifthermCoordinator, room: str) -> None:
    if room not in {r.key for r in coord.builder.rooms}:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="unknown_room", translation_placeholders={"room": room})


def _register_services(hass: HomeAssistant) -> None:
    if hass.services.has_service(DOMAIN, SERVICE_SET_OVERRIDE):
        return

    async def set_override(call: ServiceCall) -> None:
        for coord in _coordinators(hass):
            _require_room(coord, call.data["room"])
            await coord.async_set_override(call.data["room"], call.data["temperature"], call.data.get("duration_min"))

    async def clear_override(call: ServiceCall) -> None:
        for coord in _coordinators(hass):
            if "room" in call.data:
                # a wrong key would clear nothing and still report success, leaving the override in force
                _require_room(coord, call.data["room"])
            await coord.async_clear_override(call.data.get("room"))

    async def set_away(call: ServiceCall) -> None:
        rt = call.data.get("return_time")
        ts = None
        if rt is not None:
            if rt.tzinfo is None:
                rt = rt.replace(tzinfo=dt_util.get_default_time_zone())
            ts = rt.timestamp()  # the coordinator refuses a time in the past
        for coord in _coordinators(hass):
            await coord.async_set_away(ts, bool(call.data.get("clear_return_time")))

    async def clear_away(call: ServiceCall) -> None:
        for coord in _coordinators(hass):
            await coord.async_clear_away()

    async def boost(call: ServiceCall) -> None:
        for coord in _coordinators(hass):
            _require_room(coord, call.data["room"])
            await coord.async_boost(call.data["room"], call.data.get("duration_min"))

    async def reset_learning(call: ServiceCall) -> None:
        for coord in _coordinators(hass):
            await coord.async_reset_learning(call.data.get("scope"), call.data.get("rooms"))

    hass.services.async_register(DOMAIN, SERVICE_SET_OVERRIDE, set_override, schema=SET_OVERRIDE_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_CLEAR_OVERRIDE, clear_override, schema=CLEAR_OVERRIDE_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_SET_AWAY, set_away, schema=SET_AWAY_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_CLEAR_AWAY, clear_away, schema=CLEAR_AWAY_SCHEMA)
    # Months of learning gone with no undo: an administrator's call, not that of any household
    # account or a wall tablet's token (review 2026-11-08).
    async_register_admin_service(hass, DOMAIN, SERVICE_RESET_LEARNING, reset_learning, schema=RESET_LEARNING_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_BOOST, boost, schema=BOOST_SCHEMA)

    async def start_balancing(call: ServiceCall) -> None:
        until = call.data.get("until")
        if until is not None and until.tzinfo is None:
            until = until.replace(tzinfo=dt_util.get_default_time_zone())
        for coord in _coordinators(hass):
            if coord.has_boiler:
                await coord.async_start_balancing_run(
                    None if until is None else until.timestamp(), bool(call.data.get("free_day_only")),
                    bool(call.data.get("at_once")),
                )

    async def stop_balancing(call: ServiceCall) -> None:
        for coord in _coordinators(hass):
            await coord.async_stop_balancing_run()

    hass.services.async_register(DOMAIN, SERVICE_START_BALANCING, start_balancing, schema=START_BALANCING_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_STOP_BALANCING, stop_balancing, schema=STOP_BALANCING_SCHEMA)


# the default heat-up rate of heat pump rooms up to config version 3, see async_migrate_entry
OLD_DEFAULT_HEAT_RATE_HEAT_PUMP = 1.2


def _platforms(coordinator: ThrifthermCoordinator) -> list[str]:
    """The platforms of this entry: the climate platform only where a room has a room climate, so no one else loads it."""
    return [*PLATFORMS, *(COOLING_PLATFORMS if coordinator.room_climate_rooms else [])]


async def async_migrate_entry(hass: HomeAssistant, entry: ThrifthermConfigEntry) -> bool:
    """Bring an older config entry up to the current schema.

    Version 1 only ever described one kind of installation: an own gas boiler
    reachable over ebusd. Recording that explicitly lets later versions offer
    district heating and heat-pump-only setups without guessing.

    Version 3 keeps one copy. The options flow wrote everything into the
    options, so the data kept the values of the first setup and the keys of
    fields removed since. Both are merged the way they were read (the options
    win), leftovers dropped, and the data emptied.

    Version 4 holds the heat pump at its minimum. "Setpoint follows the rooms" and the setpoint
    offset are gone with the keys they were stored under; a configured offset is not carried over,
    since a setpoint above the rooms is what overheated them (seen 2026-10-29).
    The old default heat-up rate of heat pump rooms, 1.2 °C/h, becomes the new one, 0.5: that is
    what the unit gives at its minimum (0.46-0.66 measured 2026-10-29/30). Any other value was set
    on purpose and stays.
    """
    if entry.version > CONFIG_VERSION:
        # written by a newer version: running on data we do not understand is worse than not starting
        return False
    if entry.version == CONFIG_VERSION:
        return True
    data = {**entry.data}
    if entry.version < 2:
        data.setdefault(CONF_SYSTEM_TYPE, DEFAULT_SYSTEM_TYPE)
    merged = {**data, **entry.options}
    options = known_keys(merged)
    if entry.version < 4 and options.get(CONF_DEFAULT_HEAT_RATE_HEAT_PUMP) == OLD_DEFAULT_HEAT_RATE_HEAT_PUMP:
        options[CONF_DEFAULT_HEAT_RATE_HEAT_PUMP] = DEFAULT_DEFAULT_HEAT_RATE_HEAT_PUMP
    hass.config_entries.async_update_entry(entry, data={}, options=options, version=CONFIG_VERSION)
    _LOGGER.info("Thriftherm config entry migrated to version %s, dropped %s", CONFIG_VERSION, sorted(set(merged) - set(options)))
    return True


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register services once, so automations referencing them validate at startup; serve the dashboard card."""
    _register_services(hass)
    await card.async_register(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ThrifthermConfigEntry) -> bool:
    integration = await async_get_integration(hass, DOMAIN)
    version = str(integration.version) if integration.version else None
    # first: the dashboards keep the card while a failing first refresh makes the entry retry
    await card.async_load(hass, version)
    # a reload: the last run left the unit to this one, if this one goes on with it
    parked = hass.data.get(PENDING_LET_GO, {}).pop(entry.entry_id, None)
    before: ThrifthermCoordinator | None = hass.data.get(PENDING_VALVES, {}).pop(entry.entry_id, None)
    coordinator = ThrifthermCoordinator(hass, entry)
    try:
        await coordinator.async_start()
        if retired := sorted(set(entry.options) - set(known_keys(entry.options))):
            # An option that is no more goes without a new configuration version: that would keep everybody from going
            # back to the version before, for a key nothing reads. Dropped only once the start has got this far, so a
            # start that fails finds it again.
            if entry.options.get(RETIRED_CURVE_PER_ROOM) is False:
                # The curve per room (always on since 2026-11-13) was switched off here: the boiler heated on the common
                # correction, and the rooms' lines from before stayed in the store unused, often the very ones it was
                # switched off for. They are forgotten, so the flow stays as it was and every room starts from that correction.
                coordinator.boiler_memory = replace(coordinator.boiler_memory, lines={})
                await coordinator.async_save_store(force=True)
            hass.config_entries.async_update_entry(entry, options=known_keys(entry.options))
            _LOGGER.info("Thriftherm dropped options that are no more: %s", retired)
        # Unit by unit: a unit the new run goes on with keeps what the last run left it, one taken out or given another
        # climate entity is let go of, as is every unit where active control is taken away or the heat pump removed.
        active = coordinator.control_mode == CTRL_ACTIVE and coordinator.has_heat_pump
        goes_on = set(coordinator.heat_pump_entities) if active else set()
        if parked is not None and not set(parked[0]) <= goes_on:
            # Active control taken away, the heat pump removed or another unit chosen: nobody goes on with what the
            # last run left, and a quick heat-up stayed at 30 °C for good (verifier of 0.7.3b, #R1, #R8).
            let_go = parked[1]
            if not goes_on & set(parked[0]):
                parked = None
            await let_go(goes_on)  # on a failure later on, what is parked is let go of again: a unit set down stays so
        if before is not None and (left := set(before.valve_ctrl_memory) - coordinator.direct_valves):
            # a room put back on Better Thermostat or a valve taken out: the valve gets back what it had (§7)
            await before.async_hand_back_valves(only=left)
        await coordinator.async_config_entry_first_refresh()
    except Exception:
        if before is not None:
            with suppress(Exception):
                await before.async_hand_back_valves()  # this run never starts: nobody drives the valves
                # with the store: the next start tells this hand-back from a person's values by it (14.12.2026)
                await before.async_save_store(force=True)
        if parked is not None:
            await parked[1]()  # this run never starts: the unit is left to nobody, as on a disable
        elif coordinator.control_mode == CTRL_ACTIVE:
            # After a restart of Home Assistant nothing is parked, and every new try of the setup begins with a new
            # coordinator: a unit the last run left in a quick heat-up stayed at 30 °C for as long as the setup
            # failed (review 2026-11-13). What the store says is let go of, and the store told so.
            with suppress(Exception):
                await _let_go_later(coordinator)()
        raise
    entry.runtime_data = coordinator
    # Room devices are child devices of the hub. Platforms load concurrently, so the hub must
    # exist before any of them, or a room device registered first has no parent.
    # Its firmware field shows the installed version: which package runs was not to be seen anywhere.
    dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, entry.entry_id)},
        name="Thriftherm",
        manufacturer="Thriftherm",
        model="Heating control",
        sw_version=version,
    )
    _enable_gap_to_target(hass, entry)
    await hass.config_entries.async_forward_entry_setups(entry, _platforms(coordinator))
    _remove_stale_registry_entries(hass, entry, coordinator)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    # The coordinator schedules its next cycle only while someone listens. With every entity
    # disabled the control would stop; this listener keeps it running.
    entry.async_on_unload(coordinator.async_add_listener(lambda: None))

    async def _save_on_stop(_event: Event) -> None:
        # Home Assistant does not unload entries when it stops: without this, up to ten minutes
        # of learning and controller timers would be lost on every restart.
        await coordinator.async_save_store(force=True)
        # a boiler addressed through entities keeps a block for good once nothing commands it: handed back in stage 1
        # already, and here once more for a stop event that comes without one (it does nothing a second time)
        await coordinator.async_release_boiler(final=True)

    # not listen_once: its remover would log an error on an unload after the stop
    entry.async_on_unload(hass.bus.async_listen(EVENT_HOMEASSISTANT_STOP, _save_on_stop))

    async def _hand_back_on_shutdown() -> None:
        # stage 1 of the stop: valves, heat pump and a boiler through entities, before the integrations behind them go
        # down (review 2026-11-15, second round; audit 2026-12). The store is written after this, on the stop event.
        await coordinator.async_hand_back_on_shutdown()

    entry.async_on_unload(hass.async_add_shutdown_job(HassJob(_hand_back_on_shutdown)))
    _LOGGER.info("Thriftherm started (heat pump control: %s)", coordinator.control_mode)
    return True


def _remove_stale_registry_entries(hass: HomeAssistant, entry: ThrifthermConfigEntry, coordinator: ThrifthermCoordinator) -> None:
    """Drop entities and room devices the current configuration no longer provides.

    A deleted room, or a switch from own boiler to district heating, would
    otherwise leave devices and entities behind that the UI cannot remove.
    """
    ent_reg = er.async_get(hass)
    for reg_entry in er.async_entries_for_config_entry(ent_reg, entry.entry_id):
        if reg_entry.unique_id not in coordinator.expected_unique_ids:
            ent_reg.async_remove(reg_entry.entity_id)
    rooms = {r.key for r in coordinator.builder.rooms}
    units = _further_unit_keys(coordinator)
    dev_reg = dr.async_get(hass)
    # room devices are child devices since 0.7.4; one left from before may still be a device of its own
    devices = [*dr.async_entries_for_config_entry(dev_reg, entry.entry_id), *dr.async_child_entries_for_config_entry(dev_reg, entry.entry_id)]
    for device in devices:
        if not _device_still_provided(entry, device, rooms, units):
            dev_reg.async_remove_device(device.id)  # our room devices belong to this entry alone


def _further_unit_keys(coordinator: ThrifthermCoordinator) -> set[str]:
    """The keys of the further heat pump units (indoor units after the first): each has a device of its own."""
    return {u.key for u in coordinator.builder.heat_pump_units[1:]}


def _device_still_provided(
    entry: ThrifthermConfigEntry, device: dr.DeviceEntry | dr.ChildDeviceEntry, rooms: set[str], units: Collection[str] = ()
) -> bool:
    for domain, identifier in device.identifiers:
        if domain != DOMAIN:
            continue
        if identifier == entry.entry_id:
            return True
        prefix = f"{entry.entry_id}_room_"
        if identifier.startswith(prefix) and identifier[len(prefix):] in rooms:
            return True
        prefix = f"{entry.entry_id}_heat_pump_"
        if identifier.startswith(prefix) and identifier[len(prefix):] in units:
            return True
    return False


def _enable_gap_to_target(hass: HomeAssistant, entry: ThrifthermConfigEntry) -> None:
    """The gap of each room to its target in °C is on since 0.8.2 (it replaces the heat demand in percent for people to
    read); before, it was created off. One the integration left off is switched on; one a person switched off stays so."""
    registry = er.async_get(hass)
    for item in er.async_entries_for_config_entry(registry, entry.entry_id):
        if item.translation_key == "room_deviation" and item.disabled_by == er.RegistryEntryDisabler.INTEGRATION:
            registry.async_update_entity(item.entity_id, disabled_by=None)


async def async_remove_config_entry_device(hass: HomeAssistant, entry: ThrifthermConfigEntry, device: dr.DeviceEntry) -> bool:
    """Allow deleting devices of rooms that no longer exist; never the hub or a live room."""
    rooms = {r.key for r in entry.runtime_data.builder.rooms} if hasattr(entry, "runtime_data") else set()
    units = _further_unit_keys(entry.runtime_data) if hasattr(entry, "runtime_data") else set()
    return not _device_still_provided(entry, device, rooms, units)


async def async_unload_entry(hass: HomeAssistant, entry: ThrifthermConfigEntry) -> bool:
    if hasattr(entry, "runtime_data"):
        # first the cycle under way: what it sent belongs in the save, and nothing goes out after it
        await entry.runtime_data.async_stop_cycles()
        if entry.runtime_data.control_mode == CTRL_ACTIVE:
            # A quick heat-up or a drying would keep its setpoint for good, as a block would on the boiler: let go
            # when nothing runs after this one. Not on a reload, whose next run goes on with them: set down to
            # 17 °C there, the drying held the 17 after it, the unit stopped and started hard (second review
            # 2026-11-08). A delete unloads first as well, so the let-go waits for async_remove_entry.
            if entry.disabled_by is not None:
                await entry.runtime_data.async_let_go_of_heat_pump()
            else:
                hass.data.setdefault(PENDING_LET_GO, {})[entry.entry_id] = (
                    entry.runtime_data.heat_pump_entities,
                    _let_go_later(entry.runtime_data),
                )
        if entry.disabled_by is not None:
            await entry.runtime_data.async_hand_back_valves()  # concept §7
        else:  # a reload, or a delete (its hand-back waits for async_remove_entry)
            hass.data.setdefault(PENDING_VALVES, {})[entry.entry_id] = entry.runtime_data
        # learning and user state changed since the last periodic save must survive a restart
        await entry.runtime_data.async_save_store(force=True)
        await entry.runtime_data.async_release_boiler(final=True)
    unloaded = await hass.config_entries.async_unload_platforms(entry, _platforms(entry.runtime_data))
    if unloaded and entry.disabled_by is not None:
        # disabled: no cycle checks the repairs any more (a reload keeps them, its first cycle syncs)
        issues.async_clear(hass)
    return unloaded


def _let_go_later(coordinator: ThrifthermCoordinator) -> Callable[..., Awaitable[None]]:
    """The let-go of an unloaded run, carried out once it is clear that nothing goes on with the unit.

    The store it saved at the unload is saved again with what the let-go left: a run that starts from it after a
    failed setup finds the unit as it was left, not at 30 °C.
    """

    async def _let_go(keep: Collection[tuple[str, str | None]] = ()) -> None:
        """`keep`: the units (key and climate entity) the next run goes on with, and so are not let go of."""
        if keep:
            pairs = zip(coordinator.heat_pump_units, coordinator.heat_pump_entities, strict=True)
            units = [unit for unit, pair in pairs if pair not in keep]
            await asyncio.gather(*(coordinator.async_let_go_of_heat_pump(unit=u) for u in units))
        else:
            await coordinator.async_let_go_of_heat_pump()
        await coordinator.async_save_store(force=True)

    return _let_go


async def async_remove_entry(hass: HomeAssistant, entry: ThrifthermConfigEntry) -> None:
    """The entry is gone: so are its repairs, its stored learning and controller state, and the card's resource."""
    parked = hass.data.get(PENDING_LET_GO, {}).pop(entry.entry_id, None)
    if parked is not None:
        await parked[1]()
    if (before := hass.data.get(PENDING_VALVES, {}).pop(entry.entry_id, None)) is not None:
        await before.async_hand_back_valves()
    issues.async_clear(hass)
    await Store(hass, STORAGE_VERSION, f"{STORAGE_KEY}.{entry.entry_id}").async_remove()
    await card.async_remove_resource(hass)


async def _async_update_listener(hass: HomeAssistant, entry: ThrifthermConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
