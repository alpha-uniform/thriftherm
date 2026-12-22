"""Shared entity base classes."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.components.button import ButtonEntity
from homeassistant.components.climate import ClimateEntity
from homeassistant.components.datetime import DateTimeEntity
from homeassistant.components.number import NumberEntity
from homeassistant.components.select import SelectEntity
from homeassistant.components.sensor import SensorEntity
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import ChildDeviceInfo, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import ThrifthermCoordinator
from .entity_ids import OBJECT_IDS

_PLATFORMS = (
    (BinarySensorEntity, "binary_sensor"),
    (ButtonEntity, "button"),
    (ClimateEntity, "climate"),
    (DateTimeEntity, "datetime"),
    (NumberEntity, "number"),
    (SelectEntity, "select"),
    (SensorEntity, "sensor"),
)


def _platform_of(entity: object) -> str | None:
    for cls, domain in _PLATFORMS:
        if isinstance(entity, cls):
            return domain
    return None


class ThrifthermEntity(CoordinatorEntity[ThrifthermCoordinator]):
    _attr_has_entity_name = True

    def __init__(
        self, coordinator: ThrifthermCoordinator, key: str, room_key: str | None = None, unit_key: str | None = None
    ) -> None:
        """`unit_key`: the key of a further heat pump unit (indoor unit); its entities sit on a device of their own."""
        super().__init__(coordinator)
        self._entry_id = coordinator.entry.entry_id
        self._room_key = room_key
        self._unit_key = unit_key
        self._unit_name: str | None = None
        self._room_name: str | None = None
        if unit_key is not None:
            self._attr_unique_id = f"{self._entry_id}_heat_pump_{unit_key}_{key}"
            self._unit_name = next((u.name for u in coordinator.builder.heat_pump_units if u.key == unit_key), unit_key)
        elif room_key is None:
            self._attr_unique_id = f"{self._entry_id}_{key}"
        else:
            self._attr_unique_id = f"{self._entry_id}_{room_key}_{key}"
            self._room_name = next((r.name for r in coordinator.builder.rooms if r.key == room_key), room_key)
        coordinator.expected_unique_ids.add(self._attr_unique_id)

    def suggest_english_entity_id(self) -> None:
        """Propose a language-independent entity id.

        Only a proposal: an entity already in the registry keeps the id it has.
        Display names are untouched and still follow the user's language.
        """
        domain = _platform_of(self)
        translation_key = getattr(self, "_attr_translation_key", None)
        description = getattr(self, "entity_description", None)
        if translation_key is None and description is not None:
            translation_key = description.translation_key
        object_id = OBJECT_IDS.get(domain or "", {}).get(translation_key or "")
        if domain is None or object_id is None:
            return
        if self._unit_key is not None:
            prefix = f"{DOMAIN}_heat_pump_{self._unit_key}_"
        else:
            prefix = f"{DOMAIN}_{self._room_key}_" if self._room_key else f"{DOMAIN}_"
        self.entity_id = f"{domain}.{prefix}{object_id}"

    @property
    def device_info(self) -> DeviceInfo | ChildDeviceInfo:
        if self._unit_key is not None:
            return self._child_device(f"{self._entry_id}_heat_pump_{self._unit_key}", self._unit_name, "Heat pump unit")
        if self._room_key is None:
            return DeviceInfo(
                identifiers={(DOMAIN, self._entry_id)},
                name="Thriftherm",
                manufacturer="Thriftherm",
                model="Heating control",
            )
        return self._child_device(f"{self._entry_id}_room_{self._room_key}", self._room_name, "Room")

    def _child_device(self, identifier: str, name: str | None, model: str) -> DeviceInfo | ChildDeviceInfo:
        """A room's or a further heat pump unit's device: a child of the hub, called by its own name alone."""
        identifiers = {(DOMAIN, identifier)}
        # the hub device is created in async_setup_entry before any platform loads
        hub = dr.async_get(self.hass).async_get_device_by_identifier((DOMAIN, self._entry_id), self._entry_id) if self.hass else None
        if hub is not None:
            # Home Assistant 2026.11 names each thing once: a child of "Thriftherm" called after its room alone.
            # A room device from before (a device of its own, via_device to the hub) is converted in place: same id,
            # own name and area kept.
            return ChildDeviceInfo(identifiers=identifiers, name=name, parent_device_id=hub.id)
        return DeviceInfo(identifiers=identifiers, name=f"Thriftherm {name}", manufacturer="Thriftherm", model=model)

    @property
    def room(self):
        if self._room_key is None or not self.coordinator.data:
            return None
        return self.coordinator.data["rooms"].get(self._room_key)


class UnitEntity(ThrifthermEntity):
    """An entity of a further heat pump unit (an indoor unit after the first), on the device of that unit."""

    def __init__(self, coordinator: ThrifthermCoordinator, key: str, unit_key: str) -> None:
        super().__init__(coordinator, key, unit_key=unit_key)
        self.suggest_english_entity_id()

    @property
    def unit(self) -> dict[str, Any] | None:
        """What the last cycle made of the unit; none before the first cycle, or when it has none."""
        if not self.coordinator.data:
            return None
        return (self.coordinator.data.get("further_units") or {}).get(self._unit_key)


class SettingEntity(ThrifthermEntity):
    """Shows and changes the coordinator's own settings, not the result of the last cycle.

    It stays available when a cycle fails: Home Assistant skips unavailable entities in
    service calls, and the operating mode or a control must still be changeable then.
    """

    @property
    def available(self) -> bool:
        return True


def is_wanted(coordinator: ThrifthermCoordinator, description: Any, room: Any = None) -> bool:
    """Leave out what needs a heat pump, an own boiler, a heat source or an input the installation lacks.

    For an entity of a room, `room` is its configuration: an entity that needs something the
    room does not have (window contacts, a humidity sensor, the drying mode) would stay unknown.
    """
    needs_input = getattr(description, "needs_input", None)
    needs_one_of = getattr(description, "needs_one_of", ())
    room_needs = getattr(description, "room_needs", None)
    if room is not None and room_needs is not None and not getattr(room, room_needs):
        return False
    return (
        (coordinator.has_heat_pump or not getattr(description, "heat_pump_addon", False))
        and (coordinator.has_boiler or not getattr(description, "boiler_only", False))
        and (coordinator.has_heat_source or not getattr(description, "heat_source", False))
        and (needs_input is None or bool(coordinator.config.get(needs_input)))
        and (not needs_one_of or any(coordinator.config.get(key) for key in needs_one_of))
    )


class DescribedEntity(ThrifthermEntity):
    """Value and attributes come from the description: of the whole system, or of one room."""

    def __init__(self, coordinator: ThrifthermCoordinator, description: Any, room_key: str | None = None) -> None:
        super().__init__(coordinator, description.key, room_key)
        self.entity_description = description
        self.suggest_english_entity_id()

    def _source(self) -> Any:
        if self._room_key is None:
            return self.coordinator.data or None
        return self.room

    def _value(self) -> Any:
        source = self._source()
        return None if source is None else self.entity_description.value_fn(source)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        source = self._source()
        if source is None or self.entity_description.attr_fn is None:
            return None
        return self.entity_description.attr_fn(source)
