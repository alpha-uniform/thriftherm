"""The entities of an installation with one further group and two further units, pinned like tests/test_entity_snapshot.py.

The first heat pump's entities are in the other snapshot and stay as they were; this one adds the devices and entities of
the further units. Record again with THRIFTHERM_UPDATE_SNAPSHOT=1 after an intended change and review the diff.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from homeassistant.core import HomeAssistant

from .test_entity_snapshot import FROZEN_AT, _collect
from .test_heat_pump_cycle import DEAR, _plant, _unit

SNAPSHOT = Path(__file__).parent / "snapshots" / "entities_units.json"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


async def test_entities_of_further_units_match_the_recorded_snapshot(hass: HomeAssistant, freezer) -> None:
    freezer.move_to(FROZEN_AT)
    plant = await _plant(
        hass, {"bath": (18.5, "1"), "bed": (17.0, "2"), "kitchen": (17.0, "3"), "living": (21.5, None)},
        units=[_unit("2", name="Bedroom"), _unit("3", group="2", name="Kitchen")], groups=[DEAR],
    )
    await plant.coordinator.async_refresh()
    await hass.async_block_till_done()
    current = _collect(hass, plant.entry)

    if os.environ.get("THRIFTHERM_UPDATE_SNAPSHOT"):
        SNAPSHOT.write_text(json.dumps(current, indent=1, sort_keys=True, ensure_ascii=False) + "\n")
    recorded = json.loads(SNAPSHOT.read_text()) if SNAPSHOT.exists() else {}
    assert recorded, "no snapshot recorded yet"
    assert current == recorded
    units = {k: v for k, v in current.items() if "_heat_pump_2_" in k or "_heat_pump_3_" in k}
    assert len(units) == 18
