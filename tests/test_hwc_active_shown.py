"""*Boiler hot water active*: "off" while the boiler reads and nothing says hot water (mail 01.12.2026).

Without Status01 pumpstate and a hot water sensor, ebusd's own sign is None; the sensor stayed unknown although
Thriftherm's own detection ran and showed every tap.
"""

from types import SimpleNamespace

import pytest

from custom_components.thriftherm.binary_sensor import SYSTEM_BINARY

HWC = next(d for d in SYSTEM_BINARY if d.key == "boiler_hwc_active")


def _data(*, detected: bool, ebusd: bool | None, available: bool = True) -> dict:
    return {
        "boiler_command": SimpleNamespace(hot_water=detected, hot_water_seen_ts=None),
        "boiler": SimpleNamespace(hwc_active=ebusd, available=available),
    }


@pytest.mark.parametrize(
    ("detected", "ebusd", "available", "expected"),
    [
        (True, None, True, True),  # Thriftherm's own detection
        (False, True, True, True),  # ebusd says hot water
        (False, False, True, False),
        (False, None, True, False),  # no ebusd sign, the boiler reads: no hot water seen
        (False, None, False, None),  # no boiler data: unknown
    ],
)
def test_hot_water_active(detected, ebusd, available, expected):
    assert HWC.value_fn(_data(detected=detected, ebusd=ebusd, available=available)) is expected
