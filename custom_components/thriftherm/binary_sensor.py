"""Binary sensor entities for Thriftherm."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import MODE_BOILER_ONLY, MODE_OFF
from .coordinator import ThrifthermConfigEntry, ThrifthermCoordinator
from .entity import DescribedEntity, UnitEntity, is_wanted
from .models import DefrostResult


@dataclass(frozen=True, kw_only=True)
class ThrifthermBinaryDescription(BinarySensorEntityDescription):
    value_fn: Callable[[Any], bool | None]
    attr_fn: Callable[[Any], dict[str, Any]] | None = None
    heat_pump_addon: bool = False  # only created when a Midea heat pump is configured
    boiler_only: bool = False  # needs an own boiler (on ebusd, or addressed through entities)
    room_needs: str | None = None  # for a room's entity: what the room must have (a field of its configuration)


def _desc(key: str, **kwargs: Any) -> ThrifthermBinaryDescription:
    return ThrifthermBinaryDescription(key=key, translation_key=key, **kwargs)


def _room_desc(key: str, **kwargs: Any) -> ThrifthermBinaryDescription:
    return ThrifthermBinaryDescription(key=key, translation_key=f"room_{key}", **kwargs)


def _defrost_attrs(defrost: DefrostResult) -> dict[str, Any]:
    return {
        "kind": defrost.kind,
        "indicators": list(defrost.indicators),
        "cycles_last_90min": defrost.cycles_last_90min,
        "block_reason": defrost.block_reason,
    }


SYSTEM_BINARY: tuple[ThrifthermBinaryDescription, ...] = (
    _desc(
        "boiler_heating_active",
        boiler_only=True,
        device_class=BinarySensorDeviceClass.RUNNING,
        # The burner for the heating, by the sign the starts are counted from (gas meter, status number, flame or pump;
        # decided 15.11.2026): ebusd's heating flag missed runs under a minute. Never together with hot water.
        # With a status code also the burner lockout after a heating run (S.8), as before 0.8.0 (mail 30.11.2026);
        # the starts stay counted by the burner alone.
        value_fn=lambda d: (d["boiler_command"].burner_heating or d.get("boiler_state") == "burner_lockout")
        and not d["boiler_command"].hot_water,
    ),
    _desc(
        "boiler_hwc_active",
        boiler_only=True,
        device_class=BinarySensorDeviceClass.RUNNING,
        icon="mdi:water-boiler",
        # ebusd's own flag is unreliable on some boilers; the controller's detection covers it
        # Without an ebusd sign (no Status01, no hot water sensor) the detection alone decides while the boiler reads,
        # not "unknown" (mail 01.12.2026); unknown only without boiler data.
        value_fn=lambda d: True
        if d["boiler_command"].hot_water
        else d["boiler"].hwc_active
        if d["boiler"].hwc_active is not None
        else (False if d["boiler"].available else None),
        attr_fn=lambda d: {"last_detected_ts": d["boiler_command"].hot_water_seen_ts},
    ),
    _desc(
        "boiler_available",
        boiler_only=True,
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        value_fn=lambda d: d["boiler"].available,
        attr_fn=lambda d: {"issues": list(d["boiler"].issues)},
    ),
    _desc(
        "midea_blocked",
        heat_pump_addon=True,
        device_class=BinarySensorDeviceClass.PROBLEM,
        # a problem only in a mode that uses the heat pump: unplugged in "boiler only" it was on all along (2026-10-21)
        value_fn=lambda d: "midea" in d["advice"].blocked and d["mode"] not in (MODE_OFF, MODE_BOILER_ONLY),
        attr_fn=lambda d: {"reason": d["advice"].blocked.get("midea")},
    ),
    _desc(
        "defrost_suspected",
        heat_pump_addon=True,
        device_class=BinarySensorDeviceClass.PROBLEM,
        value_fn=lambda d: d["defrost"].suspected,
        attr_fn=lambda d: _defrost_attrs(d["defrost"]),
    ),
    _desc(
        "override_active",
        icon="mdi:account-clock",
        value_fn=lambda d: bool(d.get("overrides")),
        attr_fn=lambda d: {
            "overrides": d.get("overrides"),
            "away_return_ts": d.get("away_return_ts"),
            "away_return_provisional": d.get("away_return_provisional", False),
        },
    ),
    _desc(
        "midea_heating_available",
        heat_pump_addon=True,
        icon="mdi:heat-pump-outline",
        value_fn=lambda d: d["midea"].heating_available,
    ),
)

ROOM_BINARY: tuple[ThrifthermBinaryDescription, ...] = (
    _room_desc(
        "window_open",
        room_needs="window_sensors",
        device_class=BinarySensorDeviceClass.WINDOW,
        value_fn=lambda r: r.window_open,
        attr_fn=lambda r: {"unknown": r.window_unknown},
    ),
    _room_desc(
        "heating_allowed",
        icon="mdi:radiator",
        value_fn=lambda r: r.heating_allowed,
        attr_fn=lambda r: {"midea_allowed": r.heat_pump_allowed},
    ),
    _room_desc(
        "drying_mode",
        heat_pump_addon=True,
        room_needs="bathroom_drying",
        device_class=BinarySensorDeviceClass.RUNNING,
        value_fn=lambda r: r.drying.active,
        attr_fn=lambda r: {
            "reason": r.drying_reason,
            "by_hand": r.drying.manual,  # started with the button: "back to automatic" ends it
            "started_ts": r.drying.started_ts,
            "baseline_abs_humidity_g_m3": r.drying.baseline_abs_humidity,
        },
    ),
)


async def async_setup_entry(hass: HomeAssistant, entry: ThrifthermConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    coordinator = entry.runtime_data
    entities: list[BinarySensorEntity] = [DescribedBinary(coordinator, d) for d in SYSTEM_BINARY if is_wanted(coordinator, d)]
    for room in coordinator.builder.rooms:
        entities.extend(DescribedBinary(coordinator, d, room.key) for d in ROOM_BINARY if is_wanted(coordinator, d, room))
    for unit in coordinator.builder.heat_pump_units[1:]:
        entities.extend((
            HeatPumpUnitBlocked(coordinator, unit.key),
            HeatPumpUnitDefrost(coordinator, unit.key),
            HeatPumpUnitAvailable(coordinator, unit.key),
        ))
    async_add_entities(entities)


class HeatPumpUnitBlocked(UnitEntity, BinarySensorEntity):
    """A further unit is kept from heating: by its group's lockout, a defrost or an icing lockout."""

    _attr_translation_key = "heat_pump_unit_blocked"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: ThrifthermCoordinator, unit_key: str) -> None:
        super().__init__(coordinator, "blocked", unit_key)

    @property
    def is_on(self) -> bool | None:
        unit = self.unit
        return None if unit is None else self._reason(unit) is not None

    def _reason(self, unit: dict[str, Any]) -> str | None:
        # as midea_blocked: a problem only in a mode that uses the heat pump, not one chosen on purpose ("boiler only")
        data = self.coordinator.data or {}
        return None if data.get("mode") in (MODE_OFF, MODE_BOILER_ONLY) else unit["blocked"]

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        unit = self.unit
        return None if unit is None else {"reason": self._reason(unit)}


class HeatPumpUnitDefrost(UnitEntity, BinarySensorEntity):
    """Defrost or icing suspected on a further unit, as the first one's sensor tells it."""

    _attr_translation_key = "heat_pump_unit_defrost_suspected"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: ThrifthermCoordinator, unit_key: str) -> None:
        super().__init__(coordinator, "defrost_suspected", unit_key)

    @property
    def is_on(self) -> bool | None:
        unit = self.unit
        return None if unit is None else unit["defrost"].suspected

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        unit = self.unit
        return None if unit is None else _defrost_attrs(unit["defrost"])


class HeatPumpUnitAvailable(UnitEntity, BinarySensorEntity):
    """Whether a further unit is ready to heat."""

    _attr_translation_key = "heat_pump_unit_heating_available"
    _attr_icon = "mdi:heat-pump-outline"

    def __init__(self, coordinator: ThrifthermCoordinator, unit_key: str) -> None:
        super().__init__(coordinator, "heating_available", unit_key)

    @property
    def is_on(self) -> bool | None:
        unit = self.unit
        return None if unit is None else unit["result"].heating_available


class DescribedBinary(DescribedEntity, BinarySensorEntity):
    entity_description: ThrifthermBinaryDescription

    @property
    def is_on(self) -> bool | None:
        return self._value()
