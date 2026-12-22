"""Config and options flow for Thriftherm."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from functools import partial
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import UnitOfTemperature
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import selector

from . import boiler_profiles, learning_reset, texts
from .adapters import ebusd_detect
from .adapters.config import system_type_from_config
from .adapters.inputs import driven_by, entity_platform, valve_driver
from .config_schema import (
    BOILER_KEYS,
    FIRST_UNIT_CLEARED,
    FIRST_UNIT_KEYS,
    HEAT_PUMP_ACTION_ADD_GROUP,
    HEAT_PUMP_ACTION_ADD_UNIT,
    HEAT_PUMP_GROUP_PREFIX,
    HEAT_PUMP_KEYS,
    HEAT_PUMP_UNIT_PREFIX,
    OUTDOOR_KEYS,
    PARAMETER_KEYS,
    PRICE_KEYS,
    ROOM_ACTION_ADD,
    SYSTEM_KEYS,
    UNIT_EXTRA_KEYS,
    flatten_sections,
    has_heat_pump,
    heat_pump_unit_choices,
    keys_of,
    known_keys,
    lift_section_errors,
    merge_present,
    merge_prices,
    merge_step,
    next_free_key,
    room_from_input,
    room_options,
    schema_boiler,
    schema_heat_pump,
    schema_heat_pump_group,
    schema_heat_pump_tuning,
    schema_heat_pump_unit,
    schema_outdoor,
    schema_parameters,
    schema_prices,
    schema_room,
    schema_system,
    split_thermostat_or_valves,
    thermostat_or_valves_errors,
    validate_boiler,
    validate_heat_pump,
    validate_heat_pump_group,
    validate_heat_pump_tuning,
    validate_heat_pump_unit,
    validate_room,
)
from .const import (
    CONF_BOILER_FILL_DECLINED,
    CONF_BOILER_PROFILE,
    CONF_HEAT_PUMP_CLIMATE,
    CONF_HEAT_PUMP_COP_CORRECTION,
    CONF_HEAT_PUMP_COP_PROFILE,
    CONF_HEAT_PUMP_GROUP_NAME,
    CONF_HEAT_PUMP_GROUPS,
    CONF_HEAT_PUMP_MIN_OUTDOOR_TEMP,
    CONF_HEAT_PUMP_NAME,
    CONF_HEAT_PUMP_POWER,
    CONF_HEAT_PUMP_ROOM,
    CONF_HEAT_PUMP_UNITS,
    CONF_ROOM_CLIMATE,
    CONF_ROOM_COMFORT_TEMP,
    CONF_ROOM_DRYING,
    CONF_ROOM_DRYING_AUTO,
    CONF_ROOM_HEAT_PUMP,
    CONF_ROOM_HEAT_PUMP_UNIT,
    CONF_ROOM_KEY,
    CONF_ROOM_SETBACK_TEMP,
    CONF_ROOM_VALVES,
    CONF_ROOMS,
    CONFIG_VERSION,
    DEFAULT_HEAT_PUMP_MIN_OUTDOOR_TEMP,
    DEFAULT_ROOM_COMFORT_TEMP,
    DEFAULT_ROOM_SETBACK_TEMP,
    DOMAIN,
    FIRST_HEAT_PUMP_KEY,
    SYSTEM_GAS,
)
from .heat_pumps import offers_heat


# ---------------------------------------------------------------------------
# Boiler step (shared by config and options flow)
# ---------------------------------------------------------------------------
def _boiler_form(
    hass: HomeAssistant, current: Mapping[str, Any], user_input: Mapping[str, Any] | None = None
) -> tuple[dict[str, Any], vol.Schema, dict[str, str]]:
    """Search the ebusd entities; returns what was pre-filled, the form, and the sentence saying what was found.

    After a refused answer the form shows that answer again.
    """
    detection = ebusd_detect.detect(hass)
    fill = ebusd_detect.prefill(current, detection)
    name = boiler_profiles.profile(detection.profile).name if detection.profile else None
    summary = texts.detection_summary(name, detection.circuit, detection.found, detection.total, hass.config.language)
    # a field the user emptied is missing from the answer: neither its stored value nor a found one shows again
    answered = {} if user_input is None else {key: user_input.get(key) for key in BOILER_KEYS}
    return fill, schema_boiler({**current, **fill, **answered}), {"detected": summary}


def _merge_boiler(
    target: dict[str, Any], user_input: Mapping[str, Any], fill: Mapping[str, Any], current: Mapping[str, Any]
) -> None:
    """Apply the boiler step; the profile is stored only when the form took over a boiler found.

    A found value the user emptied is remembered, so the search does not offer it again; a field
    filled in after all is offered again when it is emptied the next time.
    """
    merge_step(target, BOILER_KEYS, user_input)
    if CONF_BOILER_PROFILE in fill:
        target[CONF_BOILER_PROFILE] = fill[CONF_BOILER_PROFILE]
    declined = {key for key in current.get(CONF_BOILER_FILL_DECLINED) or () if not user_input.get(key)}
    declined |= {key for key in fill if key in BOILER_KEYS and not user_input.get(key)}
    target[CONF_BOILER_FILL_DECLINED] = sorted(declined)


# ---------------------------------------------------------------------------
# Config flow
# ---------------------------------------------------------------------------
class ThrifthermConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = CONFIG_VERSION

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._rooms: list[dict[str, Any]] = []
        self._boiler_fill: dict[str, Any] = {}

    def _drives(self, climate: str) -> tuple[str, ...]:
        return driven_by(self.hass, climate)  # a room thermostat in front of the heat pump's unit is the unit

    def _driver(self, valve: str) -> str | None:
        return valve_driver(self.hass, valve)  # a valve Better Thermostat drives is no valve to drive directly

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return ThrifthermOptionsFlow()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self.hass.config.units.temperature_unit != UnitOfTemperature.CELSIUS:
            # every temperature, curve and limit is read and written as °C
            return self.async_abort(reason="celsius_only")
        if user_input is not None:
            merge_present(self._data, SYSTEM_KEYS, user_input)
            return await self.async_step_prices()
        return self.async_show_form(step_id="user", data_schema=schema_system(self._data))

    async def async_step_prices(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            merge_prices(self._data, PRICE_KEYS, user_input)
            return await self.async_step_boiler()
        return self.async_show_form(step_id="prices", data_schema=schema_prices(self._data))

    async def async_step_boiler(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if system_type_from_config(self._data) != SYSTEM_GAS:
            return await self.async_step_midea()
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = validate_boiler(user_input)
            if not errors:
                _merge_boiler(self._data, user_input, self._boiler_fill, self._data)
                return await self.async_step_midea()
        self._boiler_fill, schema, placeholders = _boiler_form(self.hass, self._data, user_input)
        return self.async_show_form(step_id="boiler", data_schema=schema, errors=errors, description_placeholders=placeholders)

    async def async_step_midea(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = validate_heat_pump(user_input)
            if not errors:
                merge_step(self._data, HEAT_PUMP_KEYS, user_input)
                return await self.async_step_outdoor()
        return self.async_show_form(step_id="midea", data_schema=schema_heat_pump({**self._data, **(user_input or {})}), errors=errors)

    async def async_step_outdoor(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            merge_step(self._data, OUTDOOR_KEYS, user_input)
            return await self.async_step_room()
        return self.async_show_form(step_id="outdoor", data_schema=schema_outdoor(self._data))

    async def async_step_room(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        climate = self.hass.states.get(self._data.get(CONF_HEAT_PUMP_CLIMATE) or "")
        heats = offers_heat(None if climate is None else climate.attributes.get("hvac_modes"))
        heat_pump = has_heat_pump(self._data) and heats
        cannot = has_heat_pump(self._data) and not heats
        if user_input is not None:
            form = schema_room(user_input, allow_add_another=True, heat_pump=heat_pump)
            user_input, refused = _room_answer(self.hass, form, user_input)
            errors = lift_section_errors(form, {**thermostat_or_valves_errors(validate_room(
                user_input, self._rooms, self._data.get(CONF_HEAT_PUMP_CLIMATE), self._drives, driver=self._driver
            )), **refused})
            if not errors:
                self._rooms.append(room_from_input(user_input))
                if user_input.get("add_another"):
                    return await self.async_step_room()
                self._data[CONF_ROOMS] = self._rooms
                # all of it in the options, where the options flow changes it (config version 3)
                return self.async_create_entry(title="Thriftherm", data={}, options=self._data)
        return self.async_show_form(
            step_id="room",
            data_schema=schema_room(user_input or {}, allow_add_another=True, heat_pump=heat_pump),
            errors=errors,
            description_placeholders={
                "count": str(len(self._rooms)),
                "cannot_heat": texts.heat_pump_form_label("cannot_heat_setup", self.hass.config.language) if cannot else "",
            },
        )


def _room_answer(
    hass: HomeAssistant, form: vol.Schema, user_input: Mapping[str, Any]
) -> tuple[dict[str, Any], dict[str, str]]:
    """The room form's answer flat, the one field sorted into thermostat or valves, and what that refuses."""
    return split_thermostat_or_valves(flatten_sections(form, user_input), lambda e: entity_platform(hass, e))


# the first outdoor unit's form, besides its name: stored in the flat keys under the same names
FIRST_GROUP_KEYS = (
    CONF_HEAT_PUMP_POWER, CONF_HEAT_PUMP_COP_PROFILE, CONF_HEAT_PUMP_COP_CORRECTION, CONF_HEAT_PUMP_MIN_OUTDOOR_TEMP,
)


def _stored(values: Mapping[str, Any]) -> dict[str, Any]:
    """The stored values a form shows: a cleared key is left out, so a required field gets its default."""
    return {k: v for k, v in values.items() if v is not None}


# ---------------------------------------------------------------------------
# Options flow
# ---------------------------------------------------------------------------
class ThrifthermOptionsFlow(OptionsFlow):
    def __init__(self) -> None:
        self._room_key: str | None = None
        self._heat_pump_key: str | None = None  # the key of the indoor or outdoor unit being edited, None: a new one
        self._boiler_fill: dict[str, Any] = {}
        # a new system type, held back until its prices (and boiler) are answered and saved with it
        self._system: dict[str, Any] = {}

    @property
    def _config(self) -> dict[str, Any]:
        return {**self.config_entry.data, **self.config_entry.options, **self._system}

    def _drives(self, climate: str) -> tuple[str, ...]:
        return driven_by(self.hass, climate)  # see ThrifthermConfigFlow._drives

    def _driver(self, valve: str) -> str | None:
        return valve_driver(self.hass, valve)  # see ThrifthermConfigFlow._driver

    def _save(self, changes: dict[str, Any]) -> ConfigFlowResult:
        options = known_keys({**self._config, **changes})
        return self.async_create_entry(title="", data=options)

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        options = ["system", "prices"]
        if system_type_from_config(self._config) == SYSTEM_GAS:
            options.append("boiler")
        options.append("air_conditioners")
        if has_heat_pump(self._config):
            options.append("midea_tuning")  # how they are run: nothing to set without one
        options += ["outdoor", "parameters", "rooms", "reset_learning"]
        return self.async_show_menu(step_id="init", menu_options=options)

    def _simple_step(
        self,
        step_id: str,
        user_input: dict[str, Any] | None,
        schema_fn: Callable[[Mapping[str, Any]], vol.Schema],
        keys: tuple[str, ...],
        merge: Callable[[dict[str, Any], tuple[str, ...], Mapping[str, Any]], None] = merge_step,
        validate: Callable[[Mapping[str, Any]], dict[str, str]] | None = None,
    ) -> ConfigFlowResult:
        """Show one group of fields, or merge the answer into the options and save."""
        errors: dict[str, str] | None = {} if validate else None
        if user_input is not None:
            user_input = flatten_sections(schema_fn(self._config), user_input)  # stored flat, whatever the headings
            if validate:
                errors = validate(user_input)
            if not errors:
                changes: dict[str, Any] = {}
                merge(changes, keys, user_input)
                return self._save(changes)
        # a field the user emptied is missing from the answer: it must not show its stored value again
        answered = {} if user_input is None else {key: user_input.get(key) for key in keys}
        return self.async_show_form(step_id=step_id, data_schema=schema_fn({**self._config, **answered}), errors=errors)

    async def async_step_system(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The system type decides which prices and boiler fields apply: those follow, then all is saved at once."""
        if user_input is not None:
            merge_step(self._system, SYSTEM_KEYS, user_input)
            return await self.async_step_prices()
        return self.async_show_form(step_id="system", data_schema=schema_system(self._config))

    async def async_step_prices(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None and self._system and system_type_from_config(self._config) == SYSTEM_GAS:
            merge_prices(self._system, PRICE_KEYS, user_input)  # held back as well, saved after the boiler step
            return await self.async_step_boiler()
        return self._simple_step("prices", user_input, schema_prices, PRICE_KEYS, merge=merge_prices)

    async def async_step_boiler(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Like a simple step, but fields still empty are pre-filled with the ebusd entities found."""
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = validate_boiler(user_input)
            if not errors:
                changes: dict[str, Any] = {}
                _merge_boiler(changes, user_input, self._boiler_fill, self._config)
                return self._save(changes)
        self._boiler_fill, schema, placeholders = _boiler_form(self.hass, self._config, user_input)
        return self.async_show_form(step_id="boiler", data_schema=schema, errors=errors, description_placeholders=placeholders)

    async def async_step_outdoor(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self._simple_step("outdoor", user_input, schema_outdoor, OUTDOOR_KEYS)

    async def async_step_midea_tuning(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        # the keys of the form as shown: cooling settings stored while cooling is hidden are left alone
        return self._simple_step(
            "midea_tuning", user_input, schema_heat_pump_tuning, keys_of(schema_heat_pump_tuning),
            validate=validate_heat_pump_tuning,
        )

    def _rows(self, key: str) -> list[dict[str, Any]]:
        """The further indoor units or outdoor units as stored; a damaged entry (no key) is left out, as the layout does."""
        return [dict(row) for row in self._config.get(key) or () if isinstance(row, Mapping) and row.get("key")]

    def _first_unit_name(self) -> str:
        """What the first indoor unit goes by: the name given, else the friendly name of its climate entity, else the entity."""
        config = self._config
        return str(config.get(CONF_HEAT_PUMP_NAME) or "").strip() or self._friendly_name(config.get(CONF_HEAT_PUMP_CLIMATE))

    def _friendly_name(self, entity: str | None) -> str:
        state = self.hass.states.get(entity) if entity else None
        return state.name if state is not None else str(entity or "")

    def _first_group_label(self) -> str:
        language = self.hass.config.language
        if name := str(self._config.get(CONF_HEAT_PUMP_GROUP_NAME) or "").strip():
            return texts.heat_pump_form_label("group", language, name)
        return texts.heat_pump_form_label("first_group", language, self._first_unit_name())

    def _unit_choices(self) -> list[selector.SelectOptionDict]:
        """The indoor units a room can be served by, each by its name."""
        return [
            selector.SelectOptionDict(value=FIRST_HEAT_PUMP_KEY, label=self._first_unit_name()),
            *(
                selector.SelectOptionDict(value=str(u["key"]), label=str(u.get("name") or u["key"]))
                for u in self._rows(CONF_HEAT_PUMP_UNITS)
            ),
        ]

    def _group_choices(self) -> list[selector.SelectOptionDict]:
        """The outdoor units a further indoor unit can belong to, each by its name."""
        first = str(self._config.get(CONF_HEAT_PUMP_GROUP_NAME) or "").strip() or self._first_group_label()
        return [
            selector.SelectOptionDict(value=FIRST_HEAT_PUMP_KEY, label=first),
            *(
                selector.SelectOptionDict(value=str(g["key"]), label=str(g.get("name") or g["key"]))
                for g in self._rows(CONF_HEAT_PUMP_GROUPS)
            ),
        ]

    async def async_step_air_conditioners(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """All air conditioners: edit or delete an indoor or outdoor unit, or add one."""
        units, groups = self._rows(CONF_HEAT_PUMP_UNITS), self._rows(CONF_HEAT_PUMP_GROUPS)
        configured = has_heat_pump(self._config)
        errors: dict[str, str] = {}
        if user_input is not None:
            choice, action = user_input["choice"], user_input["action"]
            if choice in (HEAT_PUMP_ACTION_ADD_UNIT, HEAT_PUMP_ACTION_ADD_GROUP):
                self._heat_pump_key = None
                return await (
                    self.async_step_heat_pump_unit() if choice == HEAT_PUMP_ACTION_ADD_UNIT else self.async_step_heat_pump_group()
                )
            is_unit = choice.startswith(HEAT_PUMP_UNIT_PREFIX)
            key = choice.removeprefix(HEAT_PUMP_UNIT_PREFIX if is_unit else HEAT_PUMP_GROUP_PREFIX)
            if action != "delete":
                self._heat_pump_key = key
                return await (self.async_step_heat_pump_unit() if is_unit else self.async_step_heat_pump_group())
            if is_unit and key == FIRST_HEAT_PUMP_KEY:
                if units:
                    errors["choice"] = "first_unit_in_use"  # the further ones are only there beside it
                elif groups:
                    errors["choice"] = "first_unit_groups_left"  # as is a further outdoor unit
                else:
                    return self._save({**FIRST_UNIT_CLEARED, CONF_ROOMS: self._rooms_without_unit(key)})
            elif is_unit:
                return self._save({
                    CONF_HEAT_PUMP_UNITS: [u for u in units if str(u["key"]) != key],
                    CONF_ROOMS: self._rooms_without_unit(key),
                })
            elif key == FIRST_HEAT_PUMP_KEY:
                errors["choice"] = "first_group_in_use"  # it goes with the first indoor unit
            elif any(str(u.get("group") or FIRST_HEAT_PUMP_KEY) == key for u in units):
                errors["choice"] = "group_in_use"  # its indoor units would have none
            else:
                return self._save({CONF_HEAT_PUMP_GROUPS: [g for g in groups if str(g["key"]) != key]})
        language = self.hass.config.language
        options = heat_pump_unit_choices(
            [
                *([(FIRST_HEAT_PUMP_KEY, self._first_unit_name())] if configured else []),
                *((str(u["key"]), str(u.get("name") or u["key"])) for u in units),
            ],
            [
                *([(FIRST_HEAT_PUMP_KEY, self._first_group_label())] if configured else []),
                *(
                    (str(g["key"]), texts.heat_pump_form_label("group", language, str(g.get("name") or g["key"])))
                    for g in groups
                ),
            ],
            add_group=configured,
        )
        schema = vol.Schema(
            {
                vol.Required("choice", default=HEAT_PUMP_ACTION_ADD_UNIT): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=options, mode=selector.SelectSelectorMode.DROPDOWN, translation_key="heat_pump_unit_choice"
                    )
                ),
                vol.Required("action", default="edit"): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=["edit", "delete"], mode=selector.SelectSelectorMode.LIST, translation_key="room_action"
                    )
                ),
            }
        )
        return self.async_show_form(step_id="air_conditioners", data_schema=schema, errors=errors)

    def _rooms_without_unit(self, key: str) -> list[dict[str, Any]]:
        """The rooms once the indoor unit `key` is deleted: its rooms are heated by the radiators again. They would name
        a unit that is not there, and the drying of a bathroom runs on the air conditioner (validate_room: it would
        silently never run). A room with no unit of its own is the first one's."""
        return [
            {
                **{k: v for k, v in r.items() if k not in (CONF_ROOM_HEAT_PUMP_UNIT, CONF_ROOM_DRYING_AUTO)},
                CONF_ROOM_HEAT_PUMP: False, CONF_ROOM_DRYING: False,
            }
            if (r.get(CONF_ROOM_HEAT_PUMP) or r.get(CONF_ROOM_DRYING))
            and str(r.get(CONF_ROOM_HEAT_PUMP_UNIT) or FIRST_HEAT_PUMP_KEY) == key
            else r
            for r in self._config.get(CONF_ROOMS, [])
        ]

    async def async_step_heat_pump_unit(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """One indoor unit. The first one, also the one added while there is none, is stored in the flat keys."""
        config = self._config
        units = self._rows(CONF_HEAT_PUMP_UNITS)
        key = self._heat_pump_key
        first = key == FIRST_HEAT_PUMP_KEY or (key is None and not has_heat_pump(config))
        if first:
            names = {field: config.get(stored) for field, stored in FIRST_UNIT_KEYS.items()}
            stored = _stored({**{k: config.get(k) for k in UNIT_EXTRA_KEYS}, **names})
        else:
            stored = next((u for u in units if str(u["key"]) == key), {}) if key else {}
        rooms = room_options(config.get(CONF_ROOMS, []))
        errors: dict[str, str] = {}
        if user_input is not None:
            others = units if first else [u for u in units if str(u["key"]) != key]
            errors = validate_heat_pump_unit(
                user_input, None if first else config.get(CONF_HEAT_PUMP_CLIMATE), others, config.get(CONF_ROOMS, []),
                self._drives,
                first_name="" if first or not has_heat_pump(config) else self._first_unit_name(),
                name_if_empty=self._friendly_name(user_input.get("climate")) if first else "",
                stored_climate=config.get(CONF_HEAT_PUMP_CLIMATE) if first else None,
            )
            if not errors:
                name = str(user_input.get("name") or "").strip()
                if first:
                    changes = {k: user_input.get(k) for k in UNIT_EXTRA_KEYS}
                    changes[CONF_HEAT_PUMP_NAME] = name or None
                    changes[CONF_HEAT_PUMP_CLIMATE] = user_input["climate"]
                    return self._save(changes)
                row = {
                    "key": key or next_free_key(units), "name": name, "climate": user_input["climate"],
                    "group": user_input["group"],
                    **{k: user_input[k] for k in UNIT_EXTRA_KEYS if user_input.get(k) not in (None, "")},
                }
                units = [row if str(u["key"]) == key else u for u in units] if key else [*units, row]
                return self._save({CONF_HEAT_PUMP_UNITS: units})
        shown = stored if user_input is None else user_input
        stored_key = FIRST_HEAT_PUMP_KEY if first else (key or "")
        silent = bool(shown.get("climate")) and not self._can_heat(stored_key, shown.get("climate"))
        # the pointer to the room form only while that form asks about the air conditioner at all
        assigned = not silent or self._offers_heat_pump_fields()
        language = self.hass.config.language
        return self.async_show_form(
            step_id="heat_pump_unit",
            data_schema=schema_heat_pump_unit(shown, [] if first else self._group_choices(), rooms, first),
            errors=errors,
            description_placeholders={
                "assigned": texts.heat_pump_form_label("assigned", language) if assigned else "",
                "cannot_heat": texts.heat_pump_form_label("cannot_heat", language) if silent else "",
            },
        )

    def _can_heat(self, key: str, climate: str | None) -> bool:
        """Whether the indoor unit `key` with this climate entity can heat, as far as known now: by the modes it names, else
        by those the control saw last."""
        state = self.hass.states.get(climate or "")
        modes = None if state is None else state.attributes.get("hvac_modes")
        if not set(modes or ()) - {"off"}:
            coordinator = getattr(self.config_entry, "runtime_data", None)
            units = getattr(coordinator, "heat_pump_units", ())
            modes = next((u.modes_seen for u in units if u.key == key), ())
        return offers_heat(modes)

    def _offers_heat_pump_fields(self) -> bool:
        """Whether the room form asks about the air conditioner: there is one that can heat. Where cooling is allowed it is
        asked for any: a room's unit cools it."""
        if not has_heat_pump(self._config):
            return False
        if getattr(getattr(self.config_entry, "runtime_data", None), "cooling_allowed", False):
            return True
        return self._can_heat(FIRST_HEAT_PUMP_KEY, self._config.get(CONF_HEAT_PUMP_CLIMATE)) or any(
            self._can_heat(str(u["key"]), u.get("climate")) for u in self._rows(CONF_HEAT_PUMP_UNITS)
        )

    def _room_unit_cannot_heat(self, room: Mapping[str, Any]) -> bool:
        """Whether the indoor unit of a stored room cannot heat."""
        if not has_heat_pump(self._config) or not room.get(CONF_ROOM_HEAT_PUMP):
            return False
        key = str(room.get(CONF_ROOM_HEAT_PUMP_UNIT) or FIRST_HEAT_PUMP_KEY)
        unit = next((u for u in self._rows(CONF_HEAT_PUMP_UNITS) if str(u["key"]) == key), None)
        if unit is None:  # the first one's, also for a unit that is not there
            return not self._can_heat(FIRST_HEAT_PUMP_KEY, self._config.get(CONF_HEAT_PUMP_CLIMATE))
        return not self._can_heat(key, unit.get("climate"))

    async def async_step_heat_pump_group(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """One outdoor unit. The first one is stored in the flat keys."""
        config = self._config
        groups = self._rows(CONF_HEAT_PUMP_GROUPS)
        key = self._heat_pump_key
        first = key == FIRST_HEAT_PUMP_KEY
        if first:
            stored = _stored({"name": config.get(CONF_HEAT_PUMP_GROUP_NAME), **{k: config.get(k) for k in FIRST_GROUP_KEYS}})
        else:
            stored = next((g for g in groups if str(g["key"]) == key), {}) if key else {}
        first_min = config.get(CONF_HEAT_PUMP_MIN_OUTDOOR_TEMP, DEFAULT_HEAT_PUMP_MIN_OUTDOOR_TEMP)
        errors: dict[str, str] = {}
        if user_input is not None:
            others = [g for g in groups if str(g["key"]) != key]
            if not first:
                others.append(
                    {"name": config.get(CONF_HEAT_PUMP_GROUP_NAME), CONF_HEAT_PUMP_POWER: config.get(CONF_HEAT_PUMP_POWER)}
                )
            errors = validate_heat_pump_group(user_input, others, name_required=not first)
            if not errors:
                name = str(user_input.get("name") or "").strip()
                if first:
                    changes = {k: user_input.get(k) for k in FIRST_GROUP_KEYS}
                    changes[CONF_HEAT_PUMP_GROUP_NAME] = name or None
                    return self._save(changes)
                row = {**user_input, "key": key or next_free_key(groups), "name": name}
                groups = [row if str(g["key"]) == key else g for g in groups] if key else [*groups, row]
                return self._save({CONF_HEAT_PUMP_GROUPS: groups})
        return self.async_show_form(
            step_id="heat_pump_group",
            data_schema=schema_heat_pump_group(stored if user_input is None else user_input, first_min, first),
            errors=errors,
        )

    async def async_step_parameters(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self._simple_step("parameters", user_input, schema_parameters, PARAMETER_KEYS)

    async def async_step_reset_learning(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Forget learned values after a change to the installation (nothing else is touched)."""
        config = self._config
        scopes = [
            s
            for s in learning_reset.SCOPES
            if (s != learning_reset.SCOPE_BOILER or system_type_from_config(config) == SYSTEM_GAS)
            and (s != learning_reset.SCOPE_HEAT_PUMP or has_heat_pump(config))
        ]
        rooms = room_options(config.get(CONF_ROOMS, []))
        errors: dict[str, str] = {}
        if user_input is not None:
            chosen = user_input.get("scope") or []
            coordinator = getattr(self.config_entry, "runtime_data", None)
            if not chosen:
                errors["scope"] = "no_scope"
            elif coordinator is None:
                return self.async_abort(reason="not_loaded")
            else:
                await coordinator.async_reset_learning(chosen, user_input.get("rooms") or None)
                return self.async_abort(reason="learning_reset")
        schema = vol.Schema(
            {
                vol.Required("scope", default=[]): selector.SelectSelector(
                    selector.SelectSelectorConfig(options=scopes, multiple=True, mode=selector.SelectSelectorMode.LIST, translation_key="learning_scope")
                ),
                vol.Optional("rooms"): selector.SelectSelector(
                    selector.SelectSelectorConfig(options=rooms, multiple=True, mode=selector.SelectSelectorMode.DROPDOWN)
                ),
            }
        )
        return self.async_show_form(step_id="reset_learning", data_schema=schema, errors=errors)

    async def async_step_rooms(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        rooms: list[dict[str, Any]] = list(self._config.get(CONF_ROOMS, []))
        if user_input is not None:
            choice = user_input["room"]
            action = user_input["action"]
            if choice == ROOM_ACTION_ADD:
                self._room_key = None
                return await self.async_step_room()
            if action == "delete":
                changes: dict[str, Any] = {CONF_ROOMS: [r for r in rooms if r[CONF_ROOM_KEY] != choice]}
                if self._config.get(CONF_HEAT_PUMP_ROOM) == choice:
                    changes[CONF_HEAT_PUMP_ROOM] = None  # the unit's room is gone; its form would refuse the old key
                units = self._rows(CONF_HEAT_PUMP_UNITS)
                if any(u.get(CONF_HEAT_PUMP_ROOM) == choice for u in units):
                    changes[CONF_HEAT_PUMP_UNITS] = [
                        {k: v for k, v in u.items() if not (k == CONF_HEAT_PUMP_ROOM and v == choice)} for u in units
                    ]
                return self._save(changes)
            self._room_key = choice
            return await self.async_step_room()
        options = [*room_options(rooms), selector.SelectOptionDict(value=ROOM_ACTION_ADD, label="+")]
        schema = vol.Schema(
            {
                vol.Required("room", default=ROOM_ACTION_ADD): selector.SelectSelector(
                    selector.SelectSelectorConfig(options=options, mode=selector.SelectSelectorMode.DROPDOWN, translation_key="room_choice")
                ),
                vol.Required("action", default="edit"): selector.SelectSelector(
                    selector.SelectSelectorConfig(options=["edit", "delete"], mode=selector.SelectSelectorMode.LIST, translation_key="room_action")
                ),
            }
        )
        return self.async_show_form(step_id="rooms", data_schema=schema)

    def _in_force(self, room: Mapping[str, Any]) -> dict[str, Any]:
        """The room with the comfort and setback temperatures that apply, as the form shows them.

        The numbers on the dashboard keep their values in the store, not in the room's options. Shown
        from the options, the form offered a comfort that no longer applied, and saved with only the
        setback changed it put that old comfort back (review 2026-10-13).
        """
        coordinator = getattr(self.config_entry, "runtime_data", None)
        shown = dict(room)
        if coordinator is None or self._room_key is None:
            return shown
        for key, kind in ((CONF_ROOM_COMFORT_TEMP, "comfort"), (CONF_ROOM_SETBACK_TEMP, "setback")):
            value = coordinator.room_temperature(self._room_key, kind)
            if value is not None:
                shown[key] = value
        return shown

    def _form_temperatures_win(self, before: Mapping[str, Any], after: Mapping[str, Any]) -> None:
        """A comfort or setback temperature changed here replaces the room's values set on the dashboard.

        The dashboard values are kept in the store and would otherwise win for good. Both go, so the
        pair the form checked (setback not above comfort) is the pair that applies. The reload after
        saving writes the store first.
        """
        coordinator = getattr(self.config_entry, "runtime_data", None)
        if coordinator is None:
            return
        defaults = {CONF_ROOM_COMFORT_TEMP: DEFAULT_ROOM_COMFORT_TEMP, CONF_ROOM_SETBACK_TEMP: DEFAULT_ROOM_SETBACK_TEMP}
        if any(float(after.get(key, default)) != float(before.get(key, default)) for key, default in defaults.items()):
            # the heating pair only: the cooling targets set on the dashboard are no field of this form
            for kind in ("comfort", "setback"):
                coordinator.room_temps.get(self._room_key, {}).pop(kind, None)

    async def async_step_room(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        rooms: list[dict[str, Any]] = list(self._config.get(CONF_ROOMS, []))
        stored = next((r for r in rooms if r[CONF_ROOM_KEY] == self._room_key), {}) if self._room_key else {}
        current = self._in_force(stored)
        heat_pump = self._offers_heat_pump_fields()  # without them the stored ticks stay as they are
        # the indoor units to choose from: only when there are further ones, else the form is as it always was
        units = self._unit_choices() if heat_pump and self._rows(CONF_HEAT_PUMP_UNITS) else ()
        cannot = self._room_unit_cannot_heat(stored)
        fields = partial(schema_room, allow_add_another=False, heat_pump=heat_pump, units=units, drying=not cannot)
        errors: dict[str, str] = {}
        if user_input is not None:
            form = fields(user_input)
            user_input, refused = _room_answer(self.hass, form, user_input)
            if not user_input.get(CONF_ROOM_HEAT_PUMP):
                user_input.pop(CONF_ROOM_HEAT_PUMP_UNIT, None)  # a room the heat pump does not serve has no indoor unit
            others = [r for r in rooms if r[CONF_ROOM_KEY] != self._room_key]
            further = [str(u["climate"]) for u in self._rows(CONF_HEAT_PUMP_UNITS) if u.get("climate")]
            errors = lift_section_errors(form, {**thermostat_or_valves_errors(validate_room(
                user_input, others, self._config.get(CONF_HEAT_PUMP_CLIMATE), self._drives, self._room_key, self._driver,
                heat_pump_climates=further,
            )), **refused})
            if not errors:
                # What the form does not show stays as it is stored: the cooling schedule while cooling is hidden,
                # "served by the heat pump" and the drying while no heat pump is entered. Built from the answer
                # alone, saving a room for any other reason dropped them (review 2026-11-13). A field that is
                # shown and was emptied is left out of the answer, and goes.
                shown = {
                    *keys_of(fields),
                    CONF_ROOM_CLIMATE, CONF_ROOM_VALVES,  # the one field for both
                }
                hidden = {k: v for k, v in stored.items() if k not in shown}
                if cannot and heat_pump and not user_input.get(CONF_ROOM_HEAT_PUMP):
                    # the drying not shown goes with the air conditioner: without one the form would refuse it later
                    hidden.pop(CONF_ROOM_DRYING, None)
                    hidden.pop(CONF_ROOM_DRYING_AUTO, None)
                room = {**hidden, **room_from_input(user_input, key=self._room_key)}
                if self._room_key is None:
                    rooms.append(room)
                else:
                    rooms = [room if r[CONF_ROOM_KEY] == self._room_key else r for r in rooms]
                    self._form_temperatures_win(current, room)
                return self._save({CONF_ROOMS: rooms})
        return self.async_show_form(
            step_id="room",
            data_schema=fields(user_input or current),
            errors=errors,
            description_placeholders={
                "count": str(len(rooms)),
                "cannot_heat": texts.heat_pump_form_label("cannot_heat", self.hass.config.language) if cannot else "",
            },
        )
