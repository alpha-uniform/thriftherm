"""What the coordinator keeps of each heat pump between cycles (docs/PHASE14_HEAT_PUMP_GROUPS.md).

A group is one outdoor unit: the COP table it learns, and the choice between it and the boiler. A unit is one indoor unit,
a climate entity in a group: the tracking of its run and defrosts, the memory of its control and of its commands. The
coordinator holds a list of each (the first ones are "1", from the flat keys); the old attributes of the coordinator are
properties onto the first (`first_of`).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from .const import FIRST_HEAT_PUMP_KEY
from .engines import economics
from .engines.heat_pump_control import ControlMemory
from .engines.heat_pump_tracking import HeatPumpTracker
from .engines.learning import CopMap
from .engines.rest_or_off import GroupMeter, RestOrOff
from .models import (
    Advice,
    CopResult,
    DefrostResult,
    EconomicsResult,
    HeatPumpCommand,
    HeatPumpGroupConfig,
    HeatPumpResult,
    HeatPumpState,
    HeatPumpUnitConfig,
    Parameters,
)

FIRST_KEY = FIRST_HEAT_PUMP_KEY  # the key of the first group and the first unit


def offers_heat(modes: Sequence[str]) -> bool:
    """An indoor unit can heat unless its known modes lack "heat": "auto" or "heat_cool" alone are not what Thriftherm
    heats with. No modes known counts as can heat, and so does "off" alone: an integration still loading may list just that."""
    return not set(modes or ()) - {"off"} or "heat" in modes


@dataclass(eq=False)
class HeatPumpGroup:
    """One outdoor unit."""

    key: str
    cop_map: CopMap = field(default_factory=CopMap)
    last_cheaper: str | None = None
    source_hold: economics.SourceHold = field(default_factory=economics.SourceHold)  # a switch by a price from a sensor, waiting
    cfg: HeatPumpGroupConfig | None = None  # as configured; None for one made by hand
    display_name: str | None = None  # the first group in a text beside further units: its unit's name
    meter: GroupMeter = field(default_factory=lambda: GroupMeter(None))  # learned for the preview (engines/rest_or_off.py)


@dataclass(eq=False)
class HeatPumpUnit:
    """One indoor unit, in a group."""

    key: str
    group: HeatPumpGroup
    tracker: HeatPumpTracker = field(default_factory=HeatPumpTracker)  # its run, its defrosts and its lockout
    memory: ControlMemory = field(default_factory=ControlMemory)
    memory_before: ControlMemory = field(default_factory=ControlMemory)  # as it was before this cycle's plan, see _forget
    call_failures: int = 0  # starts or adjustments in a row whose call failed
    retry_ts: float = 0.0  # no further try before then
    gone_since: float | None = None  # when the heat pump last went away, while it is
    modes_seen: tuple[str, ...] = ()  # the unit's modes as last seen: unreachable is no reason to heat
    run_on_after_cooling: bool = False  # the fan runs on after a cooling run: no heat, whatever the season says now
    stored_watch: dict[str, Any] = field(default_factory=dict)  # from the store, until the watch is taken up again
    cfg: HeatPumpUnitConfig | None = None  # as configured; None for one made by hand
    display_name: str | None = None  # the first unit's friendly name beside further units (its config name is the entity)


def first_of(holder: str, attribute: str) -> property:
    """A property onto `attribute` of the first of the list `holder` (heat_pump_groups or heat_pump_units): the old name."""

    def get(self: Any) -> Any:
        return getattr(getattr(self, holder)[0], attribute)

    def put(self: Any, value: Any) -> None:
        setattr(getattr(self, holder)[0], attribute, value)

    return property(get, put)


def build(
    groups: Sequence[HeatPumpGroupConfig], units: Sequence[HeatPumpUnitConfig]
) -> tuple[list[HeatPumpGroup], list[HeatPumpUnit]]:
    """The groups and units for a layout (adapters/config.heat_pump_layout). Without a heat pump one of each, as ever."""
    if not units:
        group = HeatPumpGroup(FIRST_KEY)
        return [group], [HeatPumpUnit(FIRST_KEY, group)]
    made = {cfg.key: HeatPumpGroup(cfg.key, cfg=cfg, meter=GroupMeter(cfg.power_sensor)) for cfg in groups}
    return list(made.values()), [HeatPumpUnit(cfg.key, made[cfg.group], cfg=cfg) for cfg in units]


@dataclass(eq=False)
class UnitRun:
    """One unit's part of a cycle, from what it reads to the command it gets: kept from stage to stage by the coordinator."""

    unit: HeatPumpUnit
    params: Parameters  # its group's
    state: HeatPumpState
    mode: str  # the control mode the unit is run in this cycle
    res: HeatPumpResult | None = None
    defrost: DefrostResult | None = None
    room_keys: list[str] = field(default_factory=list)  # the rooms it serves
    gone_s: float | None = None
    possible: bool = False  # it may heat now (the rooms' heat_pump_heat_possible)
    measured: bool = False  # its group's COP is measured: one unit on it, with the first group's sensors
    cop: CopResult | None = None
    econ: EconomicsResult | None = None
    estimate: float | None = None
    estimate_basis: str | None = None
    decision_cop: float | None = None
    decision_basis: str | None = None
    advice: Advice | None = None
    blocked: str | None = None
    command: HeatPumpCommand | None = None
    rest_or_off: RestOrOff | None = None  # preview: what a rest of it is judged by
    start_failing: bool = False  # its start failed and waits for the next try
    # what the learning of the rooms it serves goes by
    heats: bool = False  # its advice names the heat pump
    cools: bool = False  # it takes heat out of its rooms
    compressor_heats: bool = False
    at_minimum: bool = False

    @property
    def name(self) -> str:
        """What the unit is called in a text: its display name, else the name it was given, else its key."""
        return self.unit.display_name or (self.unit.key if self.unit.cfg is None else self.unit.cfg.name)

    @property
    def group_name(self) -> str:
        """What its group (the outdoor unit) is called in a text."""
        group = self.unit.group
        return group.display_name or (group.key if group.cfg is None else group.cfg.name)
