"""Buttons: quick heat-up per room, drying where a room has it, and back to automatic for everything changed by hand.

The boost raises the room to its comfort temperature ahead of schedule. That
works through Better Thermostat just as well as through the heat pump, so the
button belongs to every room we can actually influence — not only to the ones
the Midea serves.
"""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import ThrifthermConfigEntry, ThrifthermCoordinator
from .entity import SettingEntity


async def async_setup_entry(hass: HomeAssistant, entry: ThrifthermConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    coordinator = entry.runtime_data
    buttons: list[ButtonEntity] = [
        BoostButton(coordinator, room.key)
        for room in coordinator.builder.rooms
        if room.climate_entity or (coordinator.has_heat_pump and room.served_by_heat_pump)
    ]
    if coordinator.has_heat_pump:
        # where the drying mode is switched on: the automatic waits for a shower, the button does not
        dried = [r for r in coordinator.builder.rooms if r.bathroom_drying and r.served_by_heat_pump]
        buttons.extend(DryingButton(coordinator, r.key) for r in dried)
    buttons.append(ResumeButton(coordinator))  # an override can be set by action in any installation
    if coordinator.has_boiler:
        buttons.extend((BalancingStartButton(coordinator), BalancingStopButton(coordinator)))
    async_add_entities(buttons)


class ResumeButton(SettingEntity, ButtonEntity):
    """Back to automatic: ends every override of a room and the heat pump's time in hand at once.

    One action for whatever was changed by hand, wherever: on a thermostat, on the heat pump,
    with quick heat-up. The same as the action `clear_override` without a room.
    """

    _attr_translation_key = "resume_automatic"
    _attr_icon = "mdi:autorenew"

    def __init__(self, coordinator: ThrifthermCoordinator) -> None:
        super().__init__(coordinator, "resume_automatic")
        self.suggest_english_entity_id()

    async def async_press(self) -> None:
        await self.coordinator.async_clear_override(None)


class BalancingStartButton(SettingEntity, ButtonEntity):
    """Start a balancing run tonight (plan Abgleich §6); the sensor *Balancing run* says what it does or why it cannot."""

    _attr_translation_key = "balancing_start"
    _attr_icon = "mdi:tune-vertical"

    def __init__(self, coordinator: ThrifthermCoordinator) -> None:
        super().__init__(coordinator, "balancing_start")
        self.suggest_english_entity_id()

    async def async_press(self) -> None:
        await self.coordinator.async_start_balancing_run()


class BalancingStopButton(SettingEntity, ButtonEntity):
    """End a balancing run at once; the schedules apply again, nothing is taken."""

    _attr_translation_key = "balancing_stop"
    _attr_icon = "mdi:stop-circle-outline"

    def __init__(self, coordinator: ThrifthermCoordinator) -> None:
        super().__init__(coordinator, "balancing_stop")
        self.suggest_english_entity_id()

    async def async_press(self) -> None:
        await self.coordinator.async_stop_balancing_run()


class BoostButton(SettingEntity, ButtonEntity):
    """Heat the room to its comfort temperature ahead of schedule.

    With a heat pump serving the room it also runs it at full power.
    """

    _attr_translation_key = "room_boost"
    _attr_icon = "mdi:fire"

    def __init__(self, coordinator: ThrifthermCoordinator, room_key: str) -> None:
        super().__init__(coordinator, "boost", room_key)
        self.suggest_english_entity_id()

    @property
    def available(self) -> bool:
        # In the cooling season nothing heats (docs/PHASE12_COOLING.md §2.3)
        if self.coordinator.cooling_season:
            return False
        # nor in a room whose only source is an air conditioner that cannot heat
        room = next(r for r in self.coordinator.builder.rooms if r.key == self._room_key)
        return bool(room.climate_entity) or room.direct or self.coordinator.heated_by_unit(room)

    async def async_press(self) -> None:
        await self.coordinator.async_boost(self._room_key, None)


class DryingButton(SettingEntity, ButtonEntity):
    """Dry the room now: the heat pump's strongest fan and the drying temperature, for the time limit of a drying.

    For what the humidity trigger does not see or sees late: laundry, a wet floor, the end of a
    long shower. Back to automatic ends it.
    """

    _attr_translation_key = "room_drying"
    _attr_icon = "mdi:water-off-outline"

    def __init__(self, coordinator: ThrifthermCoordinator, room_key: str) -> None:
        super().__init__(coordinator, "drying", room_key)
        self.suggest_english_entity_id()

    @property
    def available(self) -> bool:
        # an air conditioner that cannot heat does not dry; its modes can change while running
        room = next(r for r in self.coordinator.builder.rooms if r.key == self._room_key)
        return self.coordinator.heated_by_unit(room)

    async def async_press(self) -> None:
        await self.coordinator.async_start_drying(self._room_key)
