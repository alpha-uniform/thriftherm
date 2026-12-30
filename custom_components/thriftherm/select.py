"""Operating mode and the three control-mode selects (off, observe only, active)."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import SEASON_AUTO
from .coordinator import ThrifthermConfigEntry, ThrifthermCoordinator
from .engines import pump_mode
from .entity import SettingEntity


async def async_setup_entry(hass: HomeAssistant, entry: ThrifthermConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    coordinator = entry.runtime_data
    entities: list[SelectEntity] = [ModeSelect(coordinator), ControlSelect(coordinator, "room_control", "mdi:thermostat", "room_")]
    if coordinator.has_boiler:
        entities.append(ControlSelect(coordinator, "boiler_control", "mdi:water-boiler", "boiler_"))
    if coordinator.has_pump_mode:
        entities.append(PumpModeSelect(coordinator))
    if coordinator.has_heat_pump:
        entities.append(ControlSelect(coordinator, "midea_control", "mdi:heat-pump-outline", ""))
    if coordinator.cooling_allowed:
        entities.append(SeasonSelect(coordinator))
    if len(coordinator.schedule_choices) > 1:
        entities.append(ScheduleSelect(coordinator))
    async_add_entities(entities)


class SeasonSelect(SettingEntity, SelectEntity):
    """Heating, cooling or automatic (docs/PHASE12_COOLING.md §2, §20.2). Cooling only where the unit offers it.

    The state is the choice; the attribute `season` is the season in force, which automatic decides.
    """

    _attr_translation_key = "season"
    _attr_icon = "mdi:sun-snowflake-variant"

    def __init__(self, coordinator: ThrifthermCoordinator) -> None:
        super().__init__(coordinator, "season")
        self.suggest_english_entity_id()

    @property
    def options(self) -> list[str]:
        offered = self.coordinator.seasons
        # the choice in force stays shown, also where the unit no longer offers cooling
        chosen = self.coordinator.season_choice
        return offered if chosen in offered else [*offered, chosen]

    @property
    def current_option(self) -> str:
        return self.coordinator.season_choice

    @property
    def extra_state_attributes(self) -> dict:
        coord = self.coordinator
        return {
            "season": coord.season,
            "since": coord.season_since_ts,
            "unit_can_cool": coord.unit_can_cool,
            "reason": coord.season_reason,
            "verdicts": coord.season_verdicts if coord.season_choice == SEASON_AUTO else None,
        }

    async def async_select_option(self, option: str) -> None:
        await self.coordinator.async_set_season(option)
        self.async_write_ha_state()


class ScheduleSelect(SettingEntity, SelectEntity):
    """Normal or second: rooms with a second schedule follow it, the others their usual one."""

    _attr_translation_key = "schedule"
    _attr_icon = "mdi:calendar-star"

    def __init__(self, coordinator: ThrifthermCoordinator) -> None:
        super().__init__(coordinator, "schedule")
        self.suggest_english_entity_id()

    @property
    def options(self) -> list[str]:
        return self.coordinator.schedule_choices

    @property
    def current_option(self) -> str:
        return self.coordinator.schedule_choice

    async def async_select_option(self, option: str) -> None:
        self.coordinator.set_schedule_choice(option)
        await self.coordinator.async_refresh()  # the rooms follow the other schedule at once


class ModeSelect(SettingEntity, SelectEntity):
    """Operating mode. Persisted by the coordinator's store, which is loaded before entities exist."""

    _attr_translation_key = "mode"
    _attr_icon = "mdi:tune"
    _unrecorded_attributes = frozenset({"heat_rates"})  # kept in the learning store

    def __init__(self, coordinator: ThrifthermCoordinator) -> None:
        super().__init__(coordinator, "mode")
        self.suggest_english_entity_id()

    @property
    def options(self) -> list[str]:
        return self.coordinator.modes

    @property
    def current_option(self) -> str:
        return self.coordinator.mode

    @property
    def extra_state_attributes(self) -> dict:
        return {
            "away_return_ts": self.coordinator.away_return_ts,
            "away_return_provisional": self.coordinator.away_return_provisional,
            "heat_rates": self.coordinator.heat_rates.to_dict(),
        }

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        # written the moment the mode or the return changes, by whichever action, not only when the cycle ends
        self.async_on_remove(self.coordinator.async_add_away_listener(self.async_write_ha_state))

    async def async_select_option(self, option: str) -> None:
        self.coordinator.set_mode(option)  # shows the new mode, and the return it drops, at once
        # immediate (non-debounced) refresh so the rooms follow the new mode at once
        await self.coordinator.async_refresh()


class ControlSelect(SettingEntity, SelectEntity):
    """Off / observe only (shadow) / active. "Active" appears only when released in the options.

    The heat pump, the boiler and the room thermostats each have one; they differ in
    which coordinator attributes they use: prefix "" for the heat pump, "boiler_", "room_".
    """

    def __init__(self, coordinator: ThrifthermCoordinator, key: str, icon: str, prefix: str) -> None:
        self._attr_translation_key = key
        self._attr_icon = icon
        self._prefix = prefix
        super().__init__(coordinator, key)
        self.suggest_english_entity_id()

    @property
    def options(self) -> list[str]:
        return getattr(self.coordinator, f"{self._prefix}control_modes")

    @property
    def current_option(self) -> str:
        return getattr(self.coordinator, f"{self._prefix}control_mode")

    @property
    def extra_state_attributes(self) -> dict:
        return {"active_control_released": getattr(self.coordinator, f"{self._prefix}allow_active")}

    async def async_select_option(self, option: str) -> None:
        getattr(self.coordinator, f"set_{self._prefix}control_mode")(option)
        self.async_write_ha_state()
        await self.coordinator.async_refresh()


class PumpModeSelect(SettingEntity, SelectEntity):
    """The boiler's pump mode (Vaillant d.18): shows what the boiler reports, written only when chosen here.

    In every control mode: it is the user's own action, and the setup has it before going active.
    """

    _attr_translation_key = "boiler_pump_mode"
    _attr_icon = "mdi:pump"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: ThrifthermCoordinator) -> None:
        super().__init__(coordinator, "boiler_pump_mode")
        self.suggest_english_entity_id()

    @property
    def available(self) -> bool:
        return self.coordinator.pump_mode is not None  # nothing to choose where the boiler does not report it

    @property
    def options(self) -> list[str]:
        offered, current = list(pump_mode.OFFERED), self.coordinator.pump_mode
        # another value in force (winter, eco, a bare number) is shown, and cannot be chosen anew once left
        return offered if current is None or current in offered else [*offered, current]

    @property
    def current_option(self) -> str | None:
        return self.coordinator.pump_mode

    async def async_select_option(self, option: str) -> None:
        await self.coordinator.async_set_pump_mode(option)
