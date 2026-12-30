"""Boiler families Thriftherm can read and address over ebusd.

A profile names the ebusd messages behind each boiler value, the messages
worth polling fast, and the message that takes the heating command. Another
boiler family is one more row in `PROFILES`.

No Home Assistant imports.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from .const import (
    BOILER_REPORTS_HEATING,
    BOILER_REPORTS_FAULT,
    BOILER_REPORTS_HEATING_AFTER,
    BOILER_REPORTS_HOT_WATER,
    CONF_BOILER_FLOW_TEMP,
    CONF_BOILER_PUMP_RUNNING,
    CONF_BOILER_PUMP_STATE,
    CONF_BOILER_RETURN_TEMP,
    CONF_BOILER_STATE_NUMBER,
)


@dataclass(frozen=True)
class BoilerProfile:
    key: str
    name: str  # shown to the user, e.g. in the setup summary
    circuit: str  # ebusd circuit the boiler usually appears on
    roles: Mapping[str, tuple[str, str]]  # config key -> (ebusd message, field)
    fast_messages: tuple[str, ...]  # polled with high priority; read directly while gas burns, all the time without a gas meter
    setmode_message: str  # takes the flow temperature and heating block
    cylinder_message: str  # the cylinder temperature, read during a legionella run (engines/hot_water.py)
    heating_states: frozenset[int] = frozenset()  # status codes while the burner serves the heating circuit
    hot_water_states: frozenset[int] = frozenset()  # status codes while it makes hot water
    heating_after_states: frozenset[int] = frozenset()  # overrun and lockout after a heating run
    water_wait_states: frozenset[int] = frozenset()  # it waits, seeing too little water move through it
    fault_states: frozenset[int] = frozenset()  # those and the tests of its sensors that hold back the heating
    shown_states: Mapping[str, frozenset[int]] = field(default_factory=dict)  # the sensor "Boiler state": words for the codes
    pump_mode_message: str | None = None  # the pump mode (Vaillant d.18), read and, when the user chooses one, written

    def shown_state(self, state_number: int | None) -> str | None:
        """What the boiler does in plain words (BOILER_STATES), None without a code; a code not listed is "other"."""
        if state_number is None:
            return None
        return next((word for word, codes in self.shown_states.items() if state_number in codes), BOILER_STATE_OTHER)

    def reported_mode(self, state_number: int | None) -> str | None:
        """What the boiler itself says it burns for, None when the code does not tell."""
        if state_number in self.hot_water_states:
            return BOILER_REPORTS_HOT_WATER
        if state_number in self.heating_states:
            return BOILER_REPORTS_HEATING
        if state_number in self.heating_after_states:
            return BOILER_REPORTS_HEATING_AFTER
        if state_number in self.fault_states:
            return BOILER_REPORTS_FAULT
        return None


BOILER_STATE_OTHER = "other"
BOILER_STATES = [
    "standby", "starting", "heating", "overrun", "burner_lockout", "hot_water", "heating_blocked",
    "frost_protection", "waiting_for_water", "self_test", BOILER_STATE_OTHER,
]

PROFILES: dict[str, BoilerProfile] = {
    p.key: p
    for p in (
        BoilerProfile(
            key="vaillant_bai",
            name="Vaillant",
            circuit="bai",
            roles={
                CONF_BOILER_FLOW_TEMP: ("FlowTemp", "temp"),
                CONF_BOILER_RETURN_TEMP: ("ReturnTemp", "temp"),
                CONF_BOILER_PUMP_STATE: ("Status01", "pumpstate"),
                CONF_BOILER_PUMP_RUNNING: ("WP", "value"),  # the heating pump itself (d.10)
                CONF_BOILER_STATE_NUMBER: ("Statenumber", "value"),  # the S.xx display code
            },
            # ebusd reads its boiler values one after another, one every few seconds: with the
            # ~80 of the default configuration flow and return arrive only about every eight minutes.
            # These drive hot-water detection and learning. With priority they come five times
            # at 30 s spacing between two rounds of the rest (measured 2026-10-12, 35 others: a
            # 4-minute pause), so a shorter list still helps: see the setup guide, section 2.5.
            fast_messages=("FlowTemp", "ReturnTemp", "Status01", "WP", "Statenumber"),
            setmode_message="SetMode",
            cylinder_message="StorageTemp",
            pump_mode_message="HcPumpMode",
            # S.1–S.4 fan start, ignition, burner on for heating; S.10–S.17 tapping, S.20–S.27
            # cylinder loading. S.5–S.8 are overrun and lockout after a heating run: no gas, but
            # the return is still warmer than the flow (measured 2026-09-24..26: 19 of 20 "hot
            # water" alarms fell into S.7/S.8). S.0 and S.30+ say nothing.
            heating_states=frozenset(range(1, 5)),
            hot_water_states=frozenset({*range(11, 15), *range(21, 25)}),
            heating_after_states=frozenset(range(5, 9)),
            # S.53, S.54: waiting for too little water (spread or rise too large). S.96, S.98: testing its return and
            # flow sensors, the heating held back. S.97, the pressure sensor's test, comes before most starts.
            water_wait_states=frozenset({53, 54}),
            fault_states=frozenset({53, 54, 96, 98}),
            # what the display code says, for the sensor "Boiler state" (#7, mail 26.11.2026); S.30/S.31 are no heat
            # call from the controller or the heating blocked over the eBUS, S.34 frost protection
            shown_states={
                "standby": frozenset({0}),
                "starting": frozenset({1, 2, 3}),
                "heating": frozenset({4}),
                "overrun": frozenset({5, 6, 7}),
                "burner_lockout": frozenset({8}),
                "hot_water": frozenset({*range(10, 18), *range(20, 28)}),
                "heating_blocked": frozenset({30, 31}),
                "frost_protection": frozenset({34}),
                "waiting_for_water": frozenset({53, 54}),
                "self_test": frozenset({96, 97, 98}),
            },
        ),
    )
}
DEFAULT_PROFILE = "vaillant_bai"  # what every configuration stored before profiles existed means


def profile(key: object) -> BoilerProfile:
    """The profile stored under `key`; a missing or unknown key means the Vaillant bai profile."""
    found = PROFILES.get(key) if isinstance(key, str) else None
    return found or PROFILES[DEFAULT_PROFILE]
