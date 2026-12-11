"""*Boiler space heating active*: the burner for the heating, and the burner lockout that follows a heating run (S.8).

Mail 30.11.2026: before 0.8.0 the sensor showed heating time and burner lockout; since then only the burner.
"""

from types import SimpleNamespace

import pytest

from custom_components.thriftherm.binary_sensor import SYSTEM_BINARY

ACTIVE = next(d for d in SYSTEM_BINARY if d.key == "boiler_heating_active")


def _data(*, burner: bool = False, hot_water: bool = False, state: str | None = None) -> dict:
    return {"boiler_command": SimpleNamespace(burner_heating=burner, hot_water=hot_water), "boiler_state": state}


@pytest.mark.parametrize(
    ("burner", "hot_water", "state", "expected"),
    [
        (True, False, "heating", True),  # the burner heats
        (False, False, "burner_lockout", True),  # S.8: lockout after a heating run
        (False, False, "overrun", False),  # S.5-S.7: the pump runs on, no heating
        (False, False, "standby", False),
        (False, True, "burner_lockout", False),  # never together with hot water
        (False, False, None, False),  # no status code, no burner
        (True, False, None, True),  # no status code: the burner sign alone
    ],
)
def test_heating_active_shows_burner_and_lockout(burner, hot_water, state, expected):
    assert ACTIVE.value_fn(_data(burner=burner, hot_water=hot_water, state=state)) is expected
