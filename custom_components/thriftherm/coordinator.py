"""Coordinator: one snapshot per cycle, all engines, one result set."""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from collections.abc import Collection, Callable, Iterable, Mapping
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_DOMAIN, ATTR_ENTITY_ID, ATTR_SERVICE_DATA, EVENT_CALL_SERVICE, UnitOfTemperature
from homeassistant.core import CALLBACK_TYPE, Context, Event, EventStateChangedData, HomeAssistant, State, callback
from homeassistant.exceptions import (
    ConfigEntryError,
    HomeAssistantError,
    ServiceValidationError,
    UnsupportedStorageVersionError,
)
from homeassistant.helpers.event import async_call_later, async_track_state_change_event
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from . import boiler_profiles, const, executors, issues, learning_reset, persistence
from .adapters.config import group_parameters, system_type_from_config
from .adapters.inputs import SnapshotBuilder, valve_driver, valve_view, whole_number
from .const import (
    CONF_BOILER_CYLINDER_TEMP,
    CONF_COOL_AWAY_TEMP,
    CONF_COOL_FLOOR_TEMP,
    CONF_COOLING_CHEAP_POWER_ENTITY,
    CONF_COOLING_CHEAP_POWER_K,
    CONF_COOLING_SEASON_FROM_C,
    CONF_COOLING_SEASON_VETO_C,
    CONF_HEATING_SEASON_FROM_C,
    CONF_HEAT_PUMP_INTAKE_RH,
    CONF_HEAT_PUMP_INTAKE_TEMP,
    CONF_HEAT_PUMP_OUTLET_TEMP,
    CONF_HEAT_PUMP_COOL_FAN_STAGE,
    CONF_HEAT_PUMP_COOL_SHORTFALL,
    CONF_HEAT_PUMP_COOLING_ALLOWED,
    COOL_SHORTFALL_CHOICES,
    COOL_SHORTFALL_LIFT,
    DEFAULT_PUSH_LEVEL,
    DEFAULT_COOL_AWAY_TEMP,
    DEFAULT_COOL_COMFORT_TEMP,
    DEFAULT_COOL_FLOOR_TEMP,
    DEFAULT_COOLING_CHEAP_POWER_K,
    DEFAULT_COOLING_SEASON_FROM_C,
    DEFAULT_COOLING_SEASON_VETO_C,
    DEFAULT_HEATING_SEASON_FROM_C,
    DEFAULT_COOL_OUTSIDE_TEMP,
    HEAT_PUMP_PLAN_COOL,
    SEASON_AUTO,
    SEASON_COOLING,
    SCHEDULE_CHOICES,
    SCHEDULE_SECOND,
    SCHEDULE_NORMAL,
    SEASON_HEATING,
    BOILER_REPORTS_FAULT,
    CONF_BOILER_FLOW_TEMP,
    CONF_BOILER_STATE_NUMBER,
    RANGE_FLOW_TEMP,
    CONF_AWAY_RETURN_PERSONS,
    CONF_BOILER_ALLOW_ACTIVE,
    CONF_BOILER_EBUS_CIRCUIT,
    CONF_BOILER_FLOW_SETPOINT_ENTITY,
    CONF_BOILER_EFFICIENCY_BY_RETURN,
    CONF_BOILER_HEATING_ENABLE_ENTITY,
    CONF_BOILER_REPEAT_FLOW,
    CONF_BOILER_NOMINAL_INPUT_KW,
    CONF_BOILER_PUMP_POWER_W,
    CONF_BOILER_PROFILE,
    CONF_BOOST_DURATION_MIN,
    CONF_GAS_FLOW,
    CONF_GAS_VOLUME,
    CONF_HEAT_PUMP_ALLOW_ACTIVE,
    CONF_HEAT_PUMP_CLIMATE,
    CONF_HEAT_PUMP_GROUP_NAME,
    CONF_HEAT_PUMP_NAME,
    CONF_HEAT_PUMP_ROOM,
    CONF_HEAT_PUMP_PUSH_LEVEL,
    CONF_HEAT_PUMP_SHORTFALL,
    CONF_OVERRIDE_DEFAULT_MIN,
    CONF_ROOM_ALLOW_ACTIVE,
    CONF_ROOM_ECHO_FILTER,
    BOILER_PLAN_BLOCK,
    BOILER_PLAN_HANDS_OFF,
    ROOM_PLAN_HOLD,
    BOILER_PLAN_HEAT,
    BOILER_REPORTS_HEATING,
    CTRL_ACTIVE,
    CTRL_OFF,
    CTRL_SHADOW,
    DEFAULT_BOILER_ALLOW_ACTIVE,
    DEFAULT_BOILER_EBUS_CIRCUIT,
    DEFAULT_BOOST_DURATION_MIN,
    DEFAULT_HEAT_PUMP_ALLOW_ACTIVE,
    DEFAULT_HEAT_PUMP_SHORTFALL,
    DEFAULT_OVERRIDE_DEFAULT_MIN,
    DEFAULT_ROOM_ALLOW_ACTIVE,
    DEFAULT_ROOM_ECHO_FILTER,
    DOMAIN,
    HEAT_PUMP_COOLING_USER,
    HEAT_PUMP_OFF,
    HEAT_PUMP_PLAN_HEAT,
    HEAT_PUMP_UNAVAILABLE,
    MODES,
    MODE_AUTO,
    MODE_AWAY,
    MODE_BOILER_ONLY,
    MODE_HEAT_PUMP_ONLY,
    MODE_OFF,
    PUMP_STATE_ON,
    SAFETY_DEGRADED,
    SAFETY_FALLBACK,
    SAFETY_OK,
    SHORTFALL_ALONE,
    SHORTFALL_BOILER_HELPS,
    SHORTFALL_PUSH,
    SHORTFALL_SLOWER,
    SOURCE_BOILER,
    SOURCE_BOTH,
    SOURCE_HEAT_PUMP,
    STORAGE_KEY,
    STORAGE_MINOR_VERSION,
    STORAGE_VERSION,
    SYSTEM_GAS,
    SYSTEM_NONE,
    UPDATE_INTERVAL_S,
)
from .engines import (
    hand,
    presence,
    advisor,
    boiler as boiler_engine,
    boiler_control,
    boiler_learning,
    boiler_load,
    flow_throttle,
    economics,
    gas_split,
    heat_call,
    hot_water,
    heat_pump as heat_pump_engine,
    heat_pump_control,
    boiler_efficiency,
    pump_share,
    push,
    room as room_engine,
    room_control,
    safety,
    valve_caps,
    valve_plan,
    valve_tpi,
)
from .engines import season as season_engine
from . import heat_pumps
from .heat_pumps import FIRST_KEY, HeatPumpGroup, HeatPumpUnit, UnitRun, first_of, offers_heat
from .engines.safety import HEAT_PUMP_DROPOUT_S, HEAT_PUMP_ISSUE_PREFIX
from .engines import cop_profiles
from .engines.learning import (
    HEAT_BY_BOILER,
    HEAT_BY_BOTH,
    HEAT_BY_HEAT_PUMP,
    HEAT_SOURCES,
    AcCoolRateStats,
    CoolRateStats,
    CopMap,
    HeatRateStats,
    ac_cool_learnable,
)
from .engines import balance_hints, balancing_run
from .engines.boiler_memory import BoilerInputs, BoilerMemory, correction, curve_flow
from .engines.common import as_float, round_half
from .models import SettingChange
from .engines.heat_pump_control import ControlInputs, ControlMemory
from .engines import heat_pump_cooling, rest_or_off, room_cooling
from .engines.room_control import RoomCtrlMemory
from .models import (
    ROOM_OFF_UNTIL_TS,
    Advice,
    BoilerCommand,
    BoilerResult,
    CopResult,
    DefrostResult,
    DryingState,
    EconomicsResult,
    HeatingSnapshot,
    HeatPumpCommand,
    HeatPumpResult,
    Override,
    Parameters,
    Reason,
    RoomCommand,
    RoomConfig,
    RoomResult,
    RoomState,
    SafetyResult,
    reason,
    Prices,
)
from .plan_log import PlanLog
from .pump_mode_ebusd import PumpMode

_LOGGER = logging.getLogger(__name__)

EBUS_PRIORITY_REFRESH_S = 600.0  # a restart of ebusd forgets the priority; renew it so a gap lasts minutes, not an hour
# Fresh values once a minute while gas is burning, all the time without a gas meter. Home Assistant starts the
# cycles 60 s apart give or take a few milliseconds, so a full 60 s would skip the read every other cycle.
EBUS_READ_WHILE_BURNING_S = 55.0
OUTDOOR_FALLBACK_MAX_AGE_S = 6 * 3600.0  # how long the last known outdoor temperature stands in
OUTDOOR_LAST_KNOWN = "last_known"  # the outdoor source shown while it does
# After a restart the Zigbee room sensors come back one by one (measured 2026-09-18: the bathroom
# after 38 s). Until they have, the boiler gets no command instead of a block decided on gaps.
ROOM_DATA_GRACE_S = 300.0
# The boiler's load log, one row a cycle: as many as are stored (`LOAD_LOG_STORED_ROWS`, about half a day).
# 1440 rows were kept, 720 stored and 120 shown in the diagnostics; nothing read the rest (measured 2026-10-23).
LOAD_LOG_ROWS = 720


STORE_SAVE_INTERVAL_S = 600.0
# a humidity load the bathroom gives notice of: warm seconds then are the shower's (docs/PHASE12_COOLING.md §20.2)
_HUMIDITY_LOAD_REASONS = (
    "drying_waiting_for_the_shower_to_end", "drying_waiting_for_open_window", "drying_waiting_for_the_heat_pump",
    "drying_started_humidity_load", "drying_active",
)
SETTING_PAIR_S = 15.0  # a setpoint and a mode changed this close may reach one cycle: its debouncer waits 10 s
SETPOINT_SETTLE_S = 1200.0  # after a setpoint change the rooms and their thermostats settle first
# How long an unload waits for the cycle under way: one call times out after 30 s, and none follows it
UNLOAD_WAIT_S = 120.0
# Stage 1 of a Home Assistant stop has 20 seconds for every shutdown job together (core.STOPPING_STAGE_SHUTDOWN_TIMEOUT):
# the wait for the cycle under way and the hand-back after it must fit, or the valves keep what Thriftherm set (audit 2026-12)
SHUTDOWN_CYCLE_WAIT_S = 4.0
SHUTDOWN_HAND_BACK_S = 12.0
EVALUATION_FAILURES_LET_GO = 3  # cycles in a row whose evaluation raised: the heat pump is let go of, as on Observe only

type ThrifthermConfigEntry = ConfigEntry["ThrifthermCoordinator"]


def _modes(allow_active: bool) -> list[str]:
    """Control modes on offer: "active" only once released in the options."""
    return [CTRL_OFF, CTRL_SHADOW, CTRL_ACTIVE] if allow_active else [CTRL_OFF, CTRL_SHADOW]


_GONE = ("unavailable", "unknown")
_BROAD_TARGETS = ("area_id", "device_id", "label_id", "floor_id")


@callback
def _is_climate_call(data: Any) -> bool:
    return data.get(ATTR_DOMAIN) == "climate"


def _runs_through(advice: Advice, setpoint: float | None) -> Advice:
    """The advice of a cycle in which the heat pump heats on with no room calling.

    Held at its least speed it does so by design, until the rooms are warm enough to rest. "No room
    needs heat" next to it was taken for a fault three times on the test day of 2026-10-13: the reason
    says that it runs through instead.
    """
    return _instead_of_no_demand(advice, reason("heat_pump_runs_through", target_c=setpoint))


def _instead_of_no_demand(advice: Advice, said: Reason) -> Advice:
    """The advice with "no room needs heat" put the way the heat pump control saw it."""
    return replace(advice, reasons=tuple(said if item.code == "no_demand" else item for item in advice.reasons))


# hass.data key: (flow number, heating switch) -> (entry id, remover) of a hand-back that waits for the boiler's
# entities to come back. Keyed by the entities, not the entry: an entry deleted and added again has a new id, and the
# old wait set off by the new block's own write switched the heating on against it (second review 2026-11-08).
HAND_BACK_RETRIES = f"{DOMAIN}_hand_back_retries"


def cancel_hand_back_retry(hass: HomeAssistant, entry_id: str, entities: tuple[str, str] | None = None) -> None:
    """A run starts that commands these entities, or one of the entry starts again: the waiting for them ends.

    The run of the entry finds in its store what the entities hold; a run of another entry commands them itself, and
    is only given `entities` when it does: one that plans only or is off never writes them (verifier of 0.7.3b).
    """
    retries: dict[tuple[str, str], tuple[str, Callable[[], None]]] = hass.data.get(HAND_BACK_RETRIES, {})
    for key in [k for k, (owner, _) in retries.items() if owner == entry_id or (entities and set(k) & set(entities))]:
        retries.pop(key)[1]()


COARSE_THRESHOLD_K = 0.5  # a valve opening further below its setpoint than this gets a hint behind Better Thermostat


def _radiator_can_heat(res: RoomResult) -> bool:
    """Whether the boiler's heat reaches the room's radiator, as for the heating curve (boiler_load.counts): not with its
    thermostat or valve saying it does not heat, nor with a valve driven directly being exercised or on a flat battery.
    Review 2026-11-18: a room well below its target drifting 0.2 K in six hours by the sun, its valve shut, was learned
    as 0.1 K/h of the boiler."""
    return res.thermostat_heating is not False and res.valve_unable is None


def balancing_hints(coordinator, boiler_cmd, outdoor: float | None) -> dict | None:
    """The balancing hints from what was learned (engines/balance_hints.py); None without a boiler."""
    if not coordinator.has_boiler:
        return None
    mem = coordinator.boiler_memory
    cls = mem.class_in_use or boiler_load.CLASS_MAJORITY
    driver = getattr(boiler_cmd, "flow_driver", None) or {}
    facts = []
    for room in coordinator.builder.rooms:
        key = room.key
        cool_k = coordinator.cool_rates.rate(key)
        facts.append(balance_hints.RoomFacts(
            key=key,
            episodes=len(coordinator.heat_rates.rates.get(key, {}).get(HEAT_BY_BOILER, [])),
            reserve_k=coordinator.heat_rates.reserve_k(key, HEAT_BY_BOILER, cool_k),
            rough=coordinator.heat_rates.rough_k_h_per_k(key, HEAT_BY_BOILER),
            cool_k=cool_k,
            cool_episodes=len(coordinator.cool_rates.rates.get(key, [])),
            # a room only the heat pump heats has no line of its own: it would count as "another room" in the median
            line_k=None if coordinator.heated_by_unit(room) and boiler_load.room_cell(cls, key) not in mem.lines
            else round(correction(mem, outdoor, boiler_load.room_cell(cls, key)), 2),
            direct=room.direct,
            valve_full_share=driver.get("valve_full_share") if driver.get("room") == key else None,
            heat_pump=coordinator.heated_by_unit(room),
            lag_share=line.lag_share if (line := mem.lines.get(boiler_load.room_cell(cls, key))) and line.hours > 0 else None,
            at_max=(getattr(boiler_cmd, "room_flows", None) or {}).get(key, -1e9) >= coordinator.builder.params.boiler_flow_max - 0.5,
        ))
    return balance_hints.hints(facts)


def _burned_within(burns: Iterable[tuple[float, float]], now_ts: float, within_s: float = 3600.0) -> bool:
    """Whether the burner ran in the last `within_s`: only then does a room well below its target count as heating up."""
    return any(end >= now_ts - within_s for _, end in burns)


def _memory_after_part(
    before: valve_plan.ValveMemory, nxt: valve_plan.ValveMemory, sent: Iterable[valve_plan.Write]
) -> valve_plan.ValveMemory:
    """A valve's memory where its plan went out in part: as before, but the exercise as planned (it goes by the room's
    setpoint whatever became of the writes, review 2026-11-15) and what the writes sent stand for (`Write.memo`):
    the opening sent and the setpoint held back, the opening was taken for the person's next cycle (review 2026-11-18).
    Its position at rest as well: shut or a person's is read at the valve, no write stands for it (30.11.2026)."""
    kept = replace(before, exercise_step=nxt.exercise_step, exercise_ts=nxt.exercise_ts, opened_ts=nxt.opened_ts,
                   given_back_ts=nxt.given_back_ts)  # the wait for a hand-back runs out whatever became of the writes
    kept = replace(kept, **{name: getattr(nxt, name) for name in valve_plan.CLOSING_MEMO})
    if nxt.opening_left != before.opening_left:
        kept = replace(kept, opening_before=nxt.opening_before)  # the top of the pair found goes with it
    fields = {name for write in sent for name in write.memo}
    return replace(kept, **{name: getattr(nxt, name) for name in fields}) if fields else kept


def _measures_the_room(issues: Iterable[str]) -> bool:
    """The room's temperature is what it is controlled by: its own sensor, or the valve in a room set up without one
    (2026-11-15). Not the valve standing in for a failed sensor."""
    return not any(
        i.startswith("using_trv_local_temperature") and i != "using_trv_local_temperature:not_configured" for i in issues
    )


def _exercise_hours(now: datetime) -> bool:
    """A valve exercise begins between 10 and 18 o'clock local time: its motor is heard (§5.6)."""
    return 10 <= dt_util.as_local(now).hour < 18


def _commanded_elsewhere(hass: HomeAssistant, entities: tuple[str, str]) -> bool:
    """A loaded entry commands one of these entities: what it writes is not ours to undo.

    Only one whose boiler control is active: an entry added again starts in Observe only with a fresh store and never
    hands back, and the block stayed on the switch for good (verifier of 0.7.3b, #R4, #R23).
    """
    for entry in hass.config_entries.async_loaded_entries(DOMAIN):
        coordinator = getattr(entry, "runtime_data", None)
        own = getattr(coordinator, "boiler_entities", None)
        if own and set(own) & set(entities) and getattr(coordinator, "boiler_control_mode", None) == CTRL_ACTIVE:
            return True
    return False


def retry_hand_back(hass: HomeAssistant, entry_id: str, entities: tuple[str, str], flow: float, heating_on: bool | None) -> None:
    """Hand the boiler back as soon as its entities come back, with no coordinator left to do it.

    Review 2026-11-08: disabled or deleted while an ESPHome gateway rebooted, the block stayed on
    the switch for good, and a deleted entry took the store with it that a reload makes it up from.
    Not tied to the entry: it ends when the hand-back went through or a run commands the entities again.
    """
    cancel_hand_back_retry(hass, entry_id, entities)
    trying = False

    def _mine() -> bool:
        held = hass.data.get(HAND_BACK_RETRIES, {}).get(entities)
        return held is not None and held[1] is remove

    async def _try() -> None:
        nonlocal trying
        if trying or not _mine():
            return
        if _commanded_elsewhere(hass, entities):
            cancel_hand_back_retry(hass, entry_id, entities)  # never over a running entry's command
            return
        trying = True
        try:
            sent = await executors.async_send_boiler_entities(hass, *entities, flow, heating_on, logging.DEBUG)
        finally:
            trying = False
        if sent and _mine():
            cancel_hand_back_retry(hass, entry_id, entities)
            issues.async_clear_hand_back(hass)
            _LOGGER.warning("thriftherm: boiler handed back after all (flow %.1f °C)", flow)

    @callback
    def _changed(_event: Event[EventStateChangedData]) -> None:
        hass.async_create_task(_try())

    remove = async_track_state_change_event(hass, list(entities), _changed)
    hass.data.setdefault(HAND_BACK_RETRIES, {})[entities] = (entry_id, remove)



def direct_margin(hass: HomeAssistant, cfg: RoomConfig, wants: bool, end_above_k: float, step: float) -> float:
    """What a room driven directly gets above its target (valve_plan.direct_on_top): by the coarsest of its valves (one
    left at the factory's 1 K opened below the call's start; review 2026-11-15, second round), in half degrees at least,
    as the setpoint goes out rounded to them (room_control.decide)."""
    threshold = max((valve_view(hass, valve).hysteresis_k for valve in cfg.valve_entities), default=0.0)
    return valve_plan.direct_on_top(wants, threshold, end_above_k, max(step, room_control.KNOB_STEP_K))

class ThrifthermCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Owns the state between cycles, runs the engines once per cycle and sends what is released."""

    def __init__(self, hass: HomeAssistant, entry: ThrifthermConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=UPDATE_INTERVAL_S),
            config_entry=entry,
        )
        self.entry = entry
        self.config: dict[str, Any] = {**entry.data, **entry.options}
        self.builder = SnapshotBuilder(hass, self.config)
        self.mode: str = MODE_AUTO
        self.schedule_choice: str = SCHEDULE_NORMAL  # normal or the rooms' second schedule (select.schedule)
        self.plan_log = PlanLog()
        # the heat pumps: groups (outdoor units) and units (indoor units), the first of each from the flat keys
        # (docs/PHASE14_HEAT_PUMP_GROUPS.md); the old names (heat_pump_tracker, control_memory ...) are properties onto the
        # first of each, see below
        built = heat_pumps.build(self.builder.heat_pump_groups, self.builder.heat_pump_units)
        self.heat_pump_groups, self.heat_pump_units = built
        self._prices_unusable = False  # warned once until the prices work again
        self._last_drying: dict[str, bool] = {}
        # room engine state
        self.overrides: dict[str, Override] = {}
        # the balancing run (engines/balancing_run.py): its state, and the result to take into the lines next cycle
        self.balancing = balancing_run.Run()
        self.drying_states: dict[str, DryingState] = {}
        self.away_return_ts: float | None = None
        # only the date of the return is picked yet (23:59 stands in for the time): away ends then, no pre-heating
        self.away_return_provisional = False
        # entities that show away mode and its return straight from here, written the moment either changes
        self._away_listeners: list[CALLBACK_TYPE] = []
        # the people whose arrival home ends away mode: each one's last known place (engines/presence.py)
        self._whereabouts: dict[str, str | None] = {}
        # learning
        self._store: Store = persistence.ThrifthermStore(
            hass, STORAGE_VERSION, f"{STORAGE_KEY}.{entry.entry_id}", minor_version=STORAGE_MINOR_VERSION
        )
        self.heat_rates = HeatRateStats()
        self.cool_rates = CoolRateStats()
        self.ac_cool_rates = AcCoolRateStats()  # how fast the unit cools each room it serves (docs/PHASE12_COOLING.md §20.3)
        self._last_store_save: float = 0.0
        self._store_dirty = False
        # heat pump control
        self.control_mode: str = CTRL_SHADOW
        self.boosts: dict[str, float] = {}
        # boiler control
        self.boiler_control_mode: str = CTRL_SHADOW
        self.boiler_memory = BoilerMemory()
        # what the boiler learning by load will be judged on: one compact row per cycle, half a day of them
        self.load_log: deque[list] = deque(maxlen=LOAD_LOG_ROWS)
        self.last_learning_reset: dict[str, Any] | None = None
        self.stored_basis: Any = None  # the settings the learned values were stored with (learning_reset.basis)
        # gas for heating and gas for hot water, counted apart (engines/gas_split.py)
        self.gas_split = gas_split.GasSplit()
        # the boiler pump's electricity per kWh of boiler heat, while its power is set (engines/pump_share.py)
        self.pump_share = pump_share.PumpShare()
        self.boiler_return = boiler_efficiency.BoilerReturn()  # its return while it burns, against the flow planned
        self.boiler_fault = boiler_engine.BoilerFault()  # signs of a fault of the boiler (issue #5)
        self._pump_last: tuple[float, float] | None = None  # (when, gas for heating then) at the last cycle
        # room control via the room thermostats
        self.room_control_mode: str = CTRL_SHADOW
        self.room_ctrl_memory: dict[str, RoomCtrlMemory] = {}
        # valves driven directly (docs/PHASE13_VALVES.md): what each was given, kept over a restart; what a cycle plans
        # goes in force once it is sent (`_valve_memory_next`)
        self.valve_ctrl_memory: dict[str, valve_plan.ValveMemory] = {}
        self._valve_unanswered: dict[tuple[str, str], tuple[int, float]] = {}  # a valve's write it did not show yet
        self._own_targets: dict[str, float] = {}  # each room's own target of the last cycle, before heating along
        self._no_exercise: set[str] = set()  # rooms in which no valve exercise may begin this cycle
        self._valve_memory_next: dict[str, valve_plan.ValveMemory] = {}
        # the rooms heating along last cycle and their valves' opening: a trial of the heating curve is judged by the
        # burner only while these stay as they were (boiler_learning.review_trials)
        self._heating_along: tuple[tuple[str, float], ...] = ()
        # when each room's valve was last open in part by the flow: not kept over a restart, a call counts anew after it
        self._valve_limited_ts: dict[str, float] = {}
        # how far each room's valve opens on another room's flow, as learned (engines/flow_throttle.py; stored)
        self.flow_throttle: dict[str, flow_throttle.Throttle] = {}
        # the rooms heating up to a raised target they have not reached yet (boiler_load.heating_up): the heating curve
        # learns from holding a temperature, not from heating up to it (16.11.)
        self._heating_up: set[str] = set()
        self._valve_corrected: dict[str, valve_plan.ValveMemory] = {}  # way c learned for a first valve this cycle
        self._valve_steps: dict[str, str | None] = {}  # the step of its exercise this cycle
        self._exercise_begun = False  # an exercise began this cycle: the next valve waits a cycle
        # a valve whose write failed waits 2, 4, 8 ... minutes, an hour at most (review 2026-11-15: 30 s timeouts a cycle)
        self._valve_retry: dict[str, tuple[int, float]] = {}  # valve -> (failures in a row, next try)
        # which rooms call the boiler (hysteresis, stall, end of comfort), kept over a restart
        self.call_memory: dict[str, heat_call.CallMemory] = {}
        # echo filter: setpoint changes of each room thermostat and the valves behind it
        self._valves: dict[str, tuple[str, tuple[str, ...]]] = {}  # room -> (thermostat, valves)
        # Who changed what we command (engines/hand.py): the contexts of our own service calls,
        # and the last change of mode or setpoint of every thermostat and of the heat pump.
        self._own_contexts: deque[str] = deque(maxlen=64)
        self._asked_contexts: deque[str] = deque(maxlen=64)  # service calls others made on what we command
        self._commanded: frozenset[str] = frozenset()
        self._last_settings: dict[str, tuple[str, Any]] = {}  # entity -> (mode, setpoint) when last reachable
        self._setting_changes: dict[str, SettingChange] = {}
        self._settings_watched_since_ts: float | None = None
        self._room_memory_before: dict[str, RoomCtrlMemory] = {}  # as it was before this cycle's plan
        # Knobs turned at the valves behind a room thermostat (room_control.knob_turn)
        self._valve_room: dict[str, str] = {}  # valve -> room
        # what was asked of the valves lately: (ts, context, valve or None for all, setpoint asked)
        self._valve_calls: deque[tuple[float, str, str | None, float | None]] = deque(maxlen=128)
        self._knob_turns: dict[str, tuple[float, float]] = {}  # room -> (ts, by how much), until the next cycle takes it
        self._knob_timer: CALLBACK_TYPE | None = None
        self._setpoints: dict[str, deque[tuple[float, float]]] = {}  # entity -> (ts, setpoint)
        self._setpoints_unsub: CALLBACK_TYPE | None = None
        self.echoes_ignored: dict[str, tuple[float, float]] = {}  # room -> (ts, value) of the last one
        self._preheat_latch: dict[str, float] = {}
        self._preheat_began: dict[str, float] = {}  # room -> when its preheat really began (engines/room.preheat_began)
        self.expected_unique_ids: set[str] = set()  # filled by the entities; the rest is stale
        self.issue_since: dict[str, float] = {}
        self._ebus_priority_ts: float | None = None
        self._boiler_send_failed = False  # the last write to a boiler through entities did not go through
        self._boiler_flow_sent_ts = 0.0  # when a flow last went to the boiler's number (repeated every minute where asked)
        self._ebus_signal_lost_since: float | None = None
        self._last_outdoor: tuple[float, float] | None = None  # (°C, timestamp) for sensor outages
        self._ebus_read_ts = 0.0
        self._cylinder_read_ts = 0.0
        self.pump_mode_link: PumpMode | None = None  # the boiler's d.18 over ebusd (async_start)
        # a boiler addressed through entities keeps what it was sent: None = not yet known this run
        self._boiler_entities_released: bool | None = None
        self._boiler_handed_back_flow: float | None = None
        self._boiler_let_go = False  # handed back for good: this coordinator commands no more
        self._unloading = False  # the entry is being unloaded: a cycle under way sends nothing more
        self._boiler_lock = asyncio.Lock()  # one write to the boiler's entities at a time
        self._started_ts = time.time()
        self._arrived: set[str] = set()  # the inputs that have reported since the start (engines/safety.arrivals)
        self._sensor_out_since: dict[str, float] = {}  # room sensors out, since when (engines/safety.outages)
        self._frost_rooms: tuple[str, ...] = ()
        self._last_room_plans: dict[str, tuple[str, float | None]] = {}
        self._last_targets: dict[str, float] = {}
        self._last_target_change_ts: float = 0.0
        self._last_target_change_rooms: tuple[str, ...] = ()  # whose setpoint started the learning pause
        self.room_temps: dict[str, dict[str, float]] = {}
        # cooling (docs/PHASE12_COOLING.md): the season chosen by hand, since when, the cooling overrides per room
        self.season: str = SEASON_HEATING  # the season in force
        self.season_since_ts: float | None = None  # its last real change, by hand or by the automatic
        # stage 2 (§20.2): the choice (heating, cooling or automatic), why the automatic chose, what it measures
        self.season_choice: str = SEASON_HEATING
        self.season_reason: str | None = None
        self.free_run = season_engine.FreeRunDays()
        self.outdoor_hours = season_engine.OutdoorHours()
        self._season_evaluated_ts: float | None = None
        self.cool_overrides: dict[str, Override] = {}
        self._cool_precool_latch: dict[str, float] = {}  # room -> the block start or return a begun pre-cool is for
        self._failed_cycles = 0  # cycles in a row whose evaluation raised
        self._bookkeeping_failed = False  # the store or the repairs raised after the last cycle's commands

    # the heat pump's state under its old names: the first group and the first unit
    heat_pump_tracker = first_of("heat_pump_units", "tracker")
    cop_map = first_of("heat_pump_groups", "cop_map")
    _last_cheaper = first_of("heat_pump_groups", "last_cheaper")
    _source_hold = first_of("heat_pump_groups", "source_hold")  # a switch by a price from a sensor, waiting (in memory only)
    control_memory = first_of("heat_pump_units", "memory")
    _control_memory_before = first_of("heat_pump_units", "memory_before")  # as it was before this cycle's plan, see _forget
    _heat_pump_call_failures = first_of("heat_pump_units", "call_failures")  # starts or adjustments in a row whose call failed
    _heat_pump_retry_ts = first_of("heat_pump_units", "retry_ts")  # no further try before then
    _heat_pump_gone_since = first_of("heat_pump_units", "gone_since")  # when the heat pump last went away, while it is
    unit_modes_seen = first_of("heat_pump_units", "modes_seen")  # the unit's modes as last seen: unreachable is no reason to heat
    _run_on_after_cooling = first_of("heat_pump_units", "run_on_after_cooling")  # the fan runs on after a cooling run
    _stored_heat_pump_watch = first_of("heat_pump_units", "stored_watch")  # from the store, until the watch is taken up again

    @property
    def room_climate_rooms(self) -> tuple[str, ...]:
        """The rooms with a room climate of Thriftherm's own (climate.py): every room. First those the heat pump cools,
        then every room driven directly (steered by Siri, 2026-11-15), since 2026-11-17 every room: the living room
        with Better Thermostat had none, and a target set there would have gone past Thriftherm."""
        return tuple(r.key for r in self.builder.rooms)

    def own_target(self, room: str) -> float | None:
        """The room's own target of the last cycle, before heating along raised it for the boiler's sake."""
        if room in self._own_targets:
            return self._own_targets[room]
        res = (self.data or {}).get("rooms", {}).get(room)
        return None if res is None else res.target

    @property
    def cooling_allowed(self) -> bool:
        """The options allow cooling with the heat pump."""
        return const.COOLING_PREVIEW and self.has_heat_pump and bool(self.config.get(CONF_HEAT_PUMP_COOLING_ALLOWED, False))

    @property
    def unit_can_cool(self) -> bool:
        """The heat pump offers a cooling mode, as far as its entity tells, or told when it was last reachable."""
        modes = self._unit_modes_now()
        return "cool" in (self.unit_modes_seen if modes is None else modes)

    def _unit_modes_now(self, unit: HeatPumpUnit | None = None) -> tuple[str, ...] | None:
        """The modes a unit's entity names now, the first unit's without one; None where it names none but "off"."""
        entity_id = self._entity_of(unit or self.heat_pump_units[0])
        state = self.hass.states.get(entity_id or "")
        modes = None if state is None else state.attributes.get("hvac_modes")
        return tuple(str(m) for m in modes) if set(modes or ()) - {"off"} else None

    def unit_can_heat(self, unit: HeatPumpUnit) -> bool:
        """Whether a unit can heat (heat_pumps.offers_heat), by its modes now or as it showed them last."""
        if not self.has_heat_pump:
            return True
        modes = self._unit_modes_now(unit)
        return offers_heat(unit.modes_seen if modes is None else modes)

    def heated_by_unit(self, room: RoomConfig) -> bool:
        """Whether an indoor unit heats the room: it serves it and can heat."""
        unit = self._unit_of_room(room)
        return unit is not None and self.unit_can_heat(unit)

    def _note_unit_modes(self) -> None:
        for unit in self.heat_pump_units:
            modes = self._unit_modes_now(unit)
            if modes is not None and modes != unit.modes_seen:
                unit.modes_seen = modes
                self._store_dirty = True

    @property
    def cooling_season(self) -> bool:
        """Thriftherm cools now: allowed, and the season chosen is cooling. Heating then holds the frost protection only."""
        return self.cooling_allowed and self.season == SEASON_COOLING

    @property
    def cool_floor(self) -> float:
        """The cooling floor of the options: no room is cooled below it."""
        return float(self.config.get(CONF_COOL_FLOOR_TEMP, DEFAULT_COOL_FLOOR_TEMP))

    @property
    def cheap_power(self) -> bool:
        """The user's own "power is cheap" entity is on (docs/PHASE12_COOLING.md §20.1); unreadable or missing is off."""
        entity_id = self.config.get(CONF_COOLING_CHEAP_POWER_ENTITY)
        state = self.hass.states.get(entity_id) if entity_id else None
        return state is not None and state.state == "on"

    @property
    def _cheap_k(self) -> float:
        """How much lower the cooling targets are now: only in the cooling season, only with cheap power."""
        if not (self.cooling_season and self.cheap_power):
            return 0.0
        return float(self.config.get(CONF_COOLING_CHEAP_POWER_K, DEFAULT_COOLING_CHEAP_POWER_K))

    @property
    def _cool_shortfall(self) -> str:
        chosen = self.config.get(CONF_HEAT_PUMP_COOL_SHORTFALL)
        return chosen if chosen in COOL_SHORTFALL_CHOICES else COOL_SHORTFALL_LIFT

    @property
    def seasons(self) -> list[str]:
        """The choices: heating, cooling and automatic, where cooling is allowed and the unit can cool."""
        if self.cooling_allowed and self.unit_can_cool:
            return [SEASON_HEATING, SEASON_COOLING, SEASON_AUTO]
        return [SEASON_HEATING]

    async def async_set_season(self, season: str) -> None:
        """Heating, cooling or automatic. Refused where cooling is not allowed or the unit cannot cool.

        Automatic keeps the season in force; the 72 hours it holds count from its last real change (§20.2).
        """
        if season not in self.seasons:
            return
        if season == self.season_choice and (season == SEASON_AUTO or season == self.season):
            return
        self.season_choice = season
        self._store_dirty = True
        if season != SEASON_AUTO:
            self.season_reason = None  # chosen by hand: the automatic's reason no longer holds
        if season == SEASON_AUTO:
            self._season_evaluated_ts = None  # judged at the next cycle
            _LOGGER.info("thriftherm season chosen automatically, %s in force", self.season)
        elif season != self.season:
            self._set_season(season, None)
        await self._async_changed()

    def _set_season(self, season: str, reason: str | None) -> None:
        self.season = season
        self.season_since_ts = time.time()
        self.season_reason = reason
        self._store_dirty = True
        _LOGGER.info("thriftherm season set to %s%s", season, f" ({reason})" if reason else "")

    @property
    def season_verdicts(self) -> list[str | None]:
        """The automatic's verdicts of the last three days, yesterday first (None: the day did not count)."""
        return [v for _, v in self.free_run.verdicts(dt_util.now())]

    def cool_temperature(self, room: str, kind: str) -> float:
        """The cooling comfort (`cool_comfort`) or the target outside the cooling schedule (`cool_outside`) of a room."""
        stored = self.room_temps.get(room, {}).get(kind)
        if stored is not None:
            return stored
        return DEFAULT_COOL_COMFORT_TEMP if kind == "cool_comfort" else DEFAULT_COOL_OUTSIDE_TEMP

    async def async_set_cool_temperature(self, room: str, kind: str, value: float) -> None:
        """As for heating, the other way round: outside the schedule never cooler than the comfort; the other follows."""
        temps = self.room_temps.setdefault(room, {})
        temps[kind] = float(value)
        if kind == "cool_comfort" and self.cool_temperature(room, "cool_outside") < value:
            temps["cool_outside"] = float(value)
        if kind == "cool_outside" and self.cool_temperature(room, "cool_comfort") > value:
            temps["cool_comfort"] = float(value)
        _LOGGER.info("thriftherm %s: %s temperature set to %.1f °C", room, kind, value)
        await self._async_changed()

    async def async_set_cool_override(self, room: str, temperature: float, duration_min: int | None) -> None:
        minutes = duration_min or self._override_default_min
        now = time.time()
        self.cool_overrides[room] = Override(float(temperature), now + minutes * 60.0, now, hand.ACTION)
        _LOGGER.info("thriftherm cooling override: %s -> %.1f °C for %d min", room, temperature, minutes)
        await self._async_changed()

    @property
    def room_allow_active(self) -> bool:
        return bool(self.config.get(CONF_ROOM_ALLOW_ACTIVE, DEFAULT_ROOM_ALLOW_ACTIVE))

    @property
    def room_control_modes(self) -> list[str]:
        return _modes(self.room_allow_active)

    @property
    def system_type(self) -> str:
        return system_type_from_config(self.config)

    @property
    def has_boiler(self) -> bool:
        """True only for an own boiler we can read and address, over ebusd or through entities.

        District heating and heat-pump-only installations have no boiler of
        their own, so no boiler command may ever be built or sent for them.
        """
        return self.system_type == SYSTEM_GAS

    @property
    def has_heat_source(self) -> bool:
        """True when there is a central heat source to compare the heat pump against."""
        return self.system_type != SYSTEM_NONE

    def left_to_heat_pump(self, room_keys, cheaper: bool, heats: bool, frost: bool) -> frozenset[str]:
        """The rooms of "heat pump alone" while the unit heats them as the cheaper source: the boiler is not theirs then.

        A burner run for another room still warms them through a valve open below target, but they set no flow, count
        for no load, teach the curve nothing (their slow rise is what was chosen) and do not heat along. Dearer, blocked
        or in frost the boiler is theirs again.
        """
        chosen = self.config.get(CONF_HEAT_PUMP_SHORTFALL)
        return frozenset(room_keys) if chosen == SHORTFALL_ALONE and self.has_heat_source and cheaper and heats and not frost else frozenset()

    def left_to_pushed(self, run, frost: bool) -> frozenset[str]:
        """The rooms of a unit that pushes first, while it heats them, rests between two runs or is about to start.

        Their radiators stay shut until the boiler helps: a burner run for another room warmed them along with the unit,
        and a room went a degree past its target within a quarter of an hour (seen in use)."""
        command = run.command
        acts = command.delivers if command.plan == HEAT_PUMP_PLAN_HEAT else command.starts_soon
        ours = self.pushes_first and self.has_heat_source and run.mode == CTRL_ACTIVE and not run.start_failing and not frost
        allowed = run.blocked in (None, run.res.run_state) and run.econ.cheaper_source == SOURCE_HEAT_PUMP
        return frozenset(run.room_keys) if ours and allowed and acts and not run.unit.memory.boiler_helps else frozenset()

    def shortfall(self, mode: str) -> tuple[bool, bool, bool]:
        """When a heat pump room lags or its preheat runs late: whether the boiler adds the peak, whether the
        unit may be set higher instead, and whether the boiler helps only at the comfort floor of "warm up slower"
        (the option "when the heat pump alone is not enough").

        Without a central heat source, or in the mode "heat pump only", there is no boiler to help; without one
        at all the unit is set higher whatever is chosen, else it would never catch up.
        """
        chosen = str(self.config.get(CONF_HEAT_PUMP_SHORTFALL) or DEFAULT_HEAT_PUMP_SHORTFALL)
        boiler_there = self.has_heat_source and mode != MODE_HEAT_PUMP_ONLY
        at_floor = boiler_there and chosen == SHORTFALL_SLOWER
        boiler_can_help = boiler_there and (chosen in (SHORTFALL_BOILER_HELPS, SHORTFALL_PUSH) or at_floor)
        least_power_only = chosen in (SHORTFALL_SLOWER, SHORTFALL_ALONE)
        return boiler_can_help, not self.has_heat_source or not least_power_only, at_floor

    @property
    def pushes_first(self) -> bool:
        """The option "air conditioner pushes first": its setpoint follows the room, the boiler helps later (engines/push.py)."""
        return self.config.get(CONF_HEAT_PUMP_SHORTFALL) == SHORTFALL_PUSH

    def _push_level(self, unit: HeatPumpUnit) -> str:
        """How hard "pushes first" pushes with this unit, for the rooms it serves."""
        if unit is self.heat_pump_units[0] or unit.cfg is None:
            return str(self.config.get(CONF_HEAT_PUMP_PUSH_LEVEL) or DEFAULT_PUSH_LEVEL)
        return unit.cfg.push_level

    def _group_watts(self, group: HeatPumpGroup, snapshot: HeatingSnapshot) -> float | None:
        """What an outdoor unit draws, by its meter: that of a single indoor unit is that unit's reading, a shared one the
        group's."""
        reading = snapshot.group_power.get(group.key)
        if reading is None and group is self.heat_pump_groups[0]:
            reading = snapshot.heat_pump.plug_power
        return reading.value_or_none if reading is not None and reading.valid else None

    @property
    def boiler_allow_active(self) -> bool:
        return self.has_boiler and bool(self.config.get(CONF_BOILER_ALLOW_ACTIVE, DEFAULT_BOILER_ALLOW_ACTIVE))

    @property
    def boiler_control_modes(self) -> list[str]:
        if not self.has_boiler:
            return [CTRL_OFF]
        return _modes(self.boiler_allow_active)

    @property
    def boiler_profile(self) -> boiler_profiles.BoilerProfile:
        return boiler_profiles.profile(self.config.get(CONF_BOILER_PROFILE))

    @property
    def boiler_entities(self) -> tuple[str, str] | None:
        """(flow setpoint number, heating switch) of a boiler addressed through entities, else None: ebusd."""
        setpoint = self.config.get(CONF_BOILER_FLOW_SETPOINT_ENTITY)
        enable = self.config.get(CONF_BOILER_HEATING_ENABLE_ENTITY)
        return (str(setpoint), str(enable)) if setpoint and enable else None

    @property
    def boiler_setmode_topic(self) -> str | None:
        if self.boiler_entities:
            return None
        return self._ebus_topic(self.boiler_profile.setmode_message, "set")

    def _ebus_topic(self, message: str, verb: str | None = None) -> str:
        """ebusd's topic of a message: with a verb the one to ask or write on, without the one it publishes on."""
        circuit = str(self.config.get(CONF_BOILER_EBUS_CIRCUIT) or DEFAULT_BOILER_EBUS_CIRCUIT).strip()
        topic = f"ebusd/{circuit}/{message}"
        return f"{topic}/{verb}" if verb else topic

    @property
    def has_pump_mode(self) -> bool:
        """A boiler over ebusd whose family has a pump mode; one addressed through entities has none."""
        return self.has_boiler and self.boiler_entities is None and self.boiler_profile.pump_mode_message is not None

    @property
    def pump_mode(self) -> str | None:
        """The pump mode the boiler reports (engines/pump_mode.py), None when unknown."""
        return None if self.pump_mode_link is None else self.pump_mode_link.mode

    async def async_set_pump_mode(self, mode: str) -> None:
        """The user chose a pump mode. The only caller of a write to it."""
        if self.pump_mode_link is None:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="pump_mode_not_readable")
        try:
            await self.pump_mode_link.async_choose(mode)
        finally:
            await self.async_request_refresh()  # the repair notice follows

    @property
    def has_heat_pump(self) -> bool:
        return self.builder.has_heat_pump

    @property
    def celsius(self) -> bool:
        """Home Assistant shows temperatures in °C, the only unit this control reads and writes.

        The setup refuses any other; a unit system switched after it keeps the control hands-off.
        """
        return self.hass.config.units.temperature_unit == UnitOfTemperature.CELSIUS

    @property
    def allow_active(self) -> bool:
        return bool(self.config.get(CONF_HEAT_PUMP_ALLOW_ACTIVE, DEFAULT_HEAT_PUMP_ALLOW_ACTIVE))

    @property
    def control_modes(self) -> list[str]:
        return _modes(self.allow_active)

    @property
    def modes(self) -> list[str]:
        """Operating modes on offer: "heat pump only" needs a heat pump, "boiler only" a central heat source.

        Either without its source would leave nothing to heat but the frost protection.
        """
        return [
            mode
            for mode in MODES
            if (mode != MODE_HEAT_PUMP_ONLY or self.has_heat_pump) and (mode != MODE_BOILER_ONLY or self.has_heat_source)
        ]

    @property
    def _override_default_min(self) -> int:
        return int(self.config.get(CONF_OVERRIDE_DEFAULT_MIN, DEFAULT_OVERRIDE_DEFAULT_MIN))

    # ------------------------------------------------------------------ lifecycle
    async def async_start(self) -> None:
        try:
            data = await self._store.async_load()
        except (NotImplementedError, UnsupportedStorageVersionError) as err:
            # written by a newer major version (a downgrade): not ours to read, and not to overwrite (audit 2026-12)
            raise ConfigEntryError(
                "The stored data was written by a newer version of Thriftherm. Install that version again, or delete "
                f"the file .storage/{self._store.key} to start without what was learned."
            ) from err
        if isinstance(data, dict):
            persistence.restore(self, data)
            stored_basis = self.stored_basis = data.get("learning_basis")
            basis = learning_reset.basis(self.config, stored_basis)
            scopes, rooms = learning_reset.invalidated(stored_basis, basis)
            groups = learning_reset.invalidated_groups(stored_basis, basis)
            if learning_reset.SCOPE_HEAT_PUMP in scopes:
                groups.add(heat_pumps.FIRST_KEY)
            if groups:
                scopes.add(learning_reset.SCOPE_HEAT_PUMP)
            if scopes:
                _LOGGER.warning("thriftherm: settings changed, forgetting learned %s %s", sorted(scopes), sorted(rooms))
                self._forget(scopes, rooms or None, learning_reset.REASON_CONFIGURATION, groups=groups)
            if stored_basis != basis:
                self._store_dirty = True
        # the release in the options is the one step: observe only goes active (forum, 26.11.2026)
        persistence.apply_release(self, data if isinstance(data, dict) else None)
        if changed := self._bind_cop_map():
            _LOGGER.warning("thriftherm: fan stage or airflow curve changed, the COP table starts anew")
            self._forget({learning_reset.SCOPE_HEAT_PUMP}, None, learning_reset.REASON_CONFIGURATION, groups=changed)
        if not self.has_boiler:
            # no own boiler: never plan or send a SetMode, whatever was stored
            self.boiler_control_mode = CTRL_OFF
        # This entry's waiting ends: its store tells what the entities hold. Another's only when this run commands them.
        commands = self.boiler_entities if self.boiler_control_mode == CTRL_ACTIVE else None
        cancel_hand_back_retry(self.hass, self.entry.entry_id, commands)
        watched = self.builder.watched_entities()
        if watched:
            self.entry.async_on_unload(async_track_state_change_event(self.hass, list(watched), self._on_watched_change))
        self._track_setpoints()
        signs = [e for e in (self.config.get(CONF_BOILER_FLOW_TEMP), self.config.get(CONF_BOILER_STATE_NUMBER)) if e]
        if self.has_boiler and signs:
            self.entry.async_on_unload(async_track_state_change_event(self.hass, signs, self._on_boiler_sign))
        self.entry.async_on_unload(self._untrack_setpoints)
        self.entry.async_on_unload(self._cancel_knob_timer)
        self._track_settings()
        self._track_persons()
        if self.has_pump_mode:
            topic = self._ebus_topic(self.boiler_profile.pump_mode_message)
            self.pump_mode_link = PumpMode(self.hass, topic, self.async_update_listeners)
            self.entry.async_on_unload(self.pump_mode_link.stop)

    def _track_persons(self) -> None:
        """Follow the people chosen for the return from away; where they are at the start is taken as it is."""
        persons = [str(p) for p in self.config.get(CONF_AWAY_RETURN_PERSONS) or []]
        if not persons:
            return
        for entity_id in persons:
            state = self.hass.states.get(entity_id)
            self._whereabouts[entity_id], _ = presence.follow(None, state.state if state is not None else None)
        self.entry.async_on_unload(async_track_state_change_event(self.hass, persons, self._on_person_change))

    @callback
    def _on_person_change(self, event: Event[EventStateChangedData]) -> None:
        """One of the chosen people came home while away: away ends as at a planned return, at once."""
        entity_id, new = event.data["entity_id"], event.data.get("new_state")
        # A person that just appeared (Home Assistant starting) has no place before it: no arrival.
        before = self._whereabouts.get(entity_id) if event.data.get("old_state") is not None else None
        self._whereabouts[entity_id], arrived = presence.follow(before, new.state if new is not None else None)
        if arrived and self.mode == MODE_AWAY:
            _LOGGER.info("thriftherm: %s came home, leaving away mode", entity_id)
            self._leave_away()
            self.hass.async_create_task(self.async_request_refresh())

    def _room_thermostats(self) -> frozenset[str]:
        return frozenset(room.climate_entity for room in self.builder.rooms if room.climate_entity)

    def _track_settings(self) -> None:
        """Record who changes the mode or the setpoint of what the control commands."""
        commanded = {room.climate_entity for room in self.builder.rooms if room.climate_entity}
        # the further valves of a room driven directly: a change asked meanwhile is not written over (review 2026-11-15)
        commanded.update(v for room in self.builder.rooms for v in room.valve_entities)
        if self.has_heat_pump:
            commanded.update(entity for unit in self.heat_pump_units if (entity := self._entity_of(unit)))
        if not commanded:
            return
        self._commanded = frozenset(commanded)
        for entity_id in commanded:
            state = self.hass.states.get(entity_id)
            if state is not None and state.state not in _GONE:
                self._last_settings[entity_id] = (state.state, state.attributes.get("temperature"))
        # their state changes are put on record by _on_watched_change: every commanded entity is watched
        self.entry.async_on_unload(self.hass.bus.async_listen(EVENT_CALL_SERVICE, self._on_climate_call, _is_climate_call))
        self._settings_watched_since_ts = time.time()
        self._resume_heat_pump_watch()

    def _entity_of(self, unit: HeatPumpUnit) -> str | None:
        """The climate entity of a unit: the first one's is read from the options as ever, a further one's from its config."""
        if unit is self.heat_pump_units[0]:
            return self.config.get(CONF_HEAT_PUMP_CLIMATE)
        return None if unit.cfg is None else unit.cfg.climate

    @property
    def heat_pump_entities(self) -> tuple[tuple[str, str | None], ...]:
        """Every unit's key with its climate entity, the first one's first: what a unit is, for a reload that goes on with it."""
        return tuple((unit.key, self._entity_of(unit)) for unit in self.heat_pump_units)

    def _resume_heat_pump_watch(self) -> None:
        """Take up the watch over the heat pumps' settings where the last run of Home Assistant left it, unit by unit.

        Whether a unit that differs from our last command was touched by somebody is told by
        what was seen since that command. A restart broke that off: an "off" after the fan
        run-on that the unit had not taken read, two minutes and a restart later, as somebody's
        fan-only mode, for good. If the unit stands as it was last seen, nothing happened in
        between and the watch goes on from when it began; if it does not, somebody changed it
        while nobody watched. The time the watch began is one for all of them: the first unit's.
        """
        for unit in self.heat_pump_units:
            self._resume_unit_watch(unit, first=unit is self.heat_pump_units[0])

    def _resume_unit_watch(self, unit: HeatPumpUnit, first: bool) -> None:
        stored, unit.stored_watch = unit.stored_watch, {}
        entity_id = self._entity_of(unit)
        last, since = stored.get("last"), stored.get("since")
        if not entity_id or stored.get("entity") != entity_id or not isinstance(since, (int, float)):
            return
        if not (isinstance(last, list) and len(last) == 2):
            return
        before, now = (last[0], last[1]), self._last_settings.get(entity_id)
        if now is None:
            self._last_settings[entity_id] = before  # away just now: judged when it is back, against what it had
        elif now != before:
            change = SettingChange(time.time(), hand.DEVICE, setpoint=before[1] != now[1], mode=before[0] != now[0])
            self._setting_changes[entity_id] = change
            return
        if first:
            self._settings_watched_since_ts = float(since)
        kept = stored.get("change")
        if isinstance(kept, dict) and isinstance(kept.get("ts"), (int, float)) and kept.get("origin") in (hand.OURS, *hand.SHOWN):
            self._setting_changes[entity_id] = SettingChange(
                float(kept["ts"]), kept["origin"], setpoint=kept.get("setpoint") is True, mode=kept.get("mode") is True
            )

    def heat_pump_watch(self, unit: HeatPumpUnit | None = None) -> dict[str, Any]:
        """What the store keeps of the watch over a unit's settings (the first one's by default)."""
        entity_id = self._entity_of(unit or self.heat_pump_units[0])
        last = self._last_settings.get(entity_id) if entity_id else None
        if last is None or self._settings_watched_since_ts is None:
            return {}
        change = self._setting_changes.get(entity_id)
        kept = None
        if change is not None:
            kept = {"ts": change.ts, "origin": change.origin, "setpoint": change.setpoint, "mode": change.mode}
        return {"entity": entity_id, "since": self._settings_watched_since_ts, "last": list(last), "change": kept}

    @callback
    def _on_climate_call(self, event: Event) -> None:
        """Remember a service call somebody else makes on an entity we command.

        An automation triggered by the clock carries neither a person nor a trigger; its call
        is all that tells the change it causes from one the device made itself.
        """
        ours = event.context.id in self._own_contexts
        data = event.data.get(ATTR_SERVICE_DATA) or {}
        targets = data.get(ATTR_ENTITY_ID)
        entities = [targets] if isinstance(targets, str) else list(targets or ())
        # A call that names entities counts when one of them is commanded: a thermostat wrapper
        # writing to its own valve names the valve, and must not be taken for somebody asking.
        # A call by area, device, label, floor or "all" may reach ours; whether it did shows in
        # the state change that carries its context.
        broad = "all" in entities or any(key in data for key in _BROAD_TARGETS)
        if not ours and (broad or any(entity in self._commanded for entity in entities)):
            self._asked_contexts.append(event.context.id)
        # What is asked of a valve behind a room thermostat (by that thermostat, or by anybody):
        # a setpoint that follows from it is no turn of the knob. That goes for calls in our own
        # context too: Better Thermostat passes the context of the call it received on to the
        # call it makes on its valve (adapters/generic.py of 1.9.3), and a valve that answers
        # after more than five seconds does so in a context of its own.
        asked = data.get("temperature")
        setpoint = float(asked) if isinstance(asked, (int, float)) and not isinstance(asked, bool) else None
        for valve in [None] if broad else [entity for entity in entities if entity in self._valve_room]:
            self._valve_calls.append((time.time(), event.context.id, valve, setpoint))
            # The room thermostat sets its valve again right after a turn of the knob: the turn
            # is its to judge. Taken over, its own target says so; written back over (Better
            # Thermostat with its child lock on), it is not ours to take over against it.
            room = self._valve_room.get(valve) if valve is not None and setpoint is not None else None
            if room is not None and self._knob_turns.pop(room, None) is not None:
                _LOGGER.info("thriftherm room %s: the room thermostat set %s after the turn, the turn is left to it", room, valve)

    def _note_setting_change(self, event: Event[EventStateChangedData]) -> SettingChange | None:
        """Put a change of mode or setpoint on record; returns the record made for this event, if any."""
        new, old = event.data.get("new_state"), event.data.get("old_state")
        if new is None or new.state in _GONE:
            return None
        setting = (new.state, new.attributes.get("temperature"))
        before = self._last_settings.get(new.entity_id)
        self._last_settings[new.entity_id] = setting
        ts = new.last_updated.timestamp()
        if old is None or old.state in _GONE:
            # Back from being unreachable: nobody's change in itself. But if the device returns with
            # another setting than it left with, somebody changed it meanwhile, at the device.
            if before is None or before == setting:
                return None
            if new.entity_id in self._room_thermostats():
                # A room thermostat or valve that comes back with another setpoint restarted (a valve after a change of
                # batteries comes with its factory 15 °C) or kept one of its own (Better Thermostat switched on again with
                # the 21 °C it had stored): neither is a hand (2026-11-13). The room gets ours again; a knob turned while
                # it was away is lost that way, turned again it counts (docs/PHASE13_VALVES.md §5.3).
                self._setting_changes.pop(new.entity_id, None)
                return None
            change = SettingChange(ts, hand.DEVICE, setpoint=before[1] != setting[1], mode=before[0] != setting[0])
            self._setting_changes[new.entity_id] = change
            return change
        mode, setpoint = new.state != old.state, setting[1] != old.attributes.get("temperature")
        if not mode and not setpoint:
            return None
        context = event.context
        origin = hand.origin(context.id, context.user_id, context.parent_id, self._own_contexts, self._asked_contexts)
        # A mode changed right behind a setpoint must not hide it: the cycle that judges them may come after both.
        previous = self._setting_changes.get(new.entity_id)
        if previous is not None and previous.setpoint and previous.origin != hand.OURS and ts - previous.ts <= SETTING_PAIR_S:
            setpoint = True
        change = SettingChange(ts, origin, setpoint=setpoint, mode=mode)
        self._setting_changes[new.entity_id] = change
        return change

    def _asked_meanwhile(self, entity_id: str, since_ts: float, setpoint_only: bool = False) -> bool:
        """Somebody asked for another setting in Home Assistant since this cycle read the states.

        The command about to go out was planned without it and would overwrite it without a
        trace; left unsent, the next cycle finds the change and takes it for what it is. A change
        of the same instant counts: had the plan known it, there would be nothing to send.
        """
        change = self._setting_changes.get(entity_id)
        if change is None or change.origin not in hand.DELIBERATE or (setpoint_only and not change.setpoint):
            return False
        return change.ts >= since_ts

    def _own_context(self) -> Context:
        """A context for a command of ours: the change it causes is then known as ours."""
        context = Context()
        self._own_contexts.append(context.id)
        return context

    def _track_setpoints(self) -> None:
        """Record every setpoint change of the room thermostats and the valves behind them.

        Run at the start and after every cycle: a valve that is replaced, and the room
        thermostat pointed at the new one, must be watched without a reload. Until this was
        looked up again, the echo filter and the knob kept listening to the valve that was gone.
        """
        valves_of: dict[str, tuple[str, tuple[str, ...]]] = {}
        for room in self.builder.rooms:
            if not room.climate_entity:
                continue
            behind = self.builder.valves_behind(room.climate_entity)
            valves = tuple(e for e in behind if e.startswith("climate.") and e != room.climate_entity)
            if valves:  # only a thermostat that drives other valves can echo
                valves_of[room.key] = (room.climate_entity, valves)
        if valves_of == self._valves:
            return
        self._untrack_setpoints()
        self._valves = valves_of
        self._valve_room = {valve: room for room, (_, valves) in valves_of.items() for valve in valves}
        tracked = {e for thermostat, valves in valves_of.values() for e in (thermostat, *valves)}
        self._setpoints = {entity_id: self._setpoints.get(entity_id, deque(maxlen=60)) for entity_id in tracked}
        self._knob_turns = {room: turn for room, turn in self._knob_turns.items() if room in valves_of}
        if tracked:
            self._setpoints_unsub = async_track_state_change_event(self.hass, list(tracked), self._on_setpoint_change)

    def _untrack_setpoints(self) -> None:
        if self._setpoints_unsub is not None:
            self._setpoints_unsub()
            self._setpoints_unsub = None

    def _cancel_knob_timer(self) -> None:
        if self._knob_timer is not None:
            self._knob_timer()
            self._knob_timer = None

    @callback
    def _on_setpoint_change(self, event: Event[EventStateChangedData]) -> None:
        new = event.data.get("new_state")
        old = event.data.get("old_state")
        if new is None:
            return
        value = new.attributes.get("temperature")
        if not isinstance(value, (int, float)) or (old is not None and old.attributes.get("temperature") == value):
            return
        history = self._setpoints.get(new.entity_id)
        if history is None:
            return
        ts = new.last_updated.timestamp()
        before = tuple(history)
        history.append((ts, float(value)))
        room = self._valve_room.get(new.entity_id)
        previous = old.attributes.get("temperature") if old is not None else None
        if room is None or old is None or old.state != new.state or not isinstance(previous, (int, float)):
            return
        # A valve's setpoint moved. With a service call behind it, it was commanded (by the room
        # thermostat in front of it, or by somebody in Home Assistant). Without one, somebody
        # turned its knob - unless it is the valve's late answer or a late echo.
        context = event.context
        recent = ts - room_control.ECHO_WINDOW_S
        calls = [call for call in self._valve_calls if call[2] in (None, new.entity_id) and call[0] >= recent]
        if context.user_id or context.parent_id or context.id in self._own_contexts or any(c[1] == context.id for c in calls):
            return
        asked = tuple(call[3] for call in calls if call[3] is not None)
        turned = room_control.knob_turn(float(previous), float(value), before, ts, asked)
        if turned is None:
            return
        self._knob_turns[room] = (ts, turned)  # the latest counts: each is measured from what the thermostat had set
        _LOGGER.info("thriftherm room %s: knob of %s turned by %+.1f K", room, new.entity_id, turned)
        # judged once the room thermostat has had its chance to pass the turn on by itself
        self._cancel_knob_timer()
        self._knob_timer = async_call_later(self.hass, room_control.KNOB_WAIT_S + 1.0, self._after_knob_turn)

    @callback
    def _after_knob_turn(self, _now: Any) -> None:
        self._knob_timer = None
        if self._knob_turns:
            self.hass.async_create_task(self.async_request_refresh())

    def _is_echo(self, room: str, value: float, now_ts: float) -> bool:
        """Whether a changed room thermostat only repeats a late echo of its own valve."""
        if not self.config.get(CONF_ROOM_ECHO_FILTER, DEFAULT_ROOM_ECHO_FILTER) or room not in self._valves:
            return False
        thermostat, valves = self._valves[room]
        jumps = [ts for ts, v in self._setpoints.get(thermostat, ()) if abs(v - value) < 0.05]
        changed_ts = jumps[-1] if jumps else now_ts
        valve_history = tuple(sorted(item for valve in valves for item in self._setpoints.get(valve, ())))
        return room_control.is_echo(value, valve_history, changed_ts)

    def _bind_cop_map(self, keys: Collection[str] | None = None) -> set[str]:
        """Tell each outdoor unit's COP table (of `keys`, or all) what it measures with: the airflow at its indoor unit.
        The keys of those whose data was measured with something else. A further outdoor unit with several indoor units
        keeps its table as it is: it is not measured there, and none of them is the one it was measured on."""
        changed = set()
        for group in self.heat_pump_groups:
            members = [u for u in self.heat_pump_units if u.group is group]
            if not members or (keys is not None and group.key not in keys):
                continue
            if len(members) > 1 and group is not self.heat_pump_groups[0]:  # the first one's lead is always unit 1
                continue
            lead = members[0]
            params = self._unit_params(self.builder.params, lead)
            if group.cop_map.bind(params.heat_pump_fan_stage, params.airflow_curve, params.duct_factor):
                changed.add(group.key)
        return changed

    def _unit_params(self, params: Parameters, unit: HeatPumpUnit) -> Parameters:
        """The parameters with the airflow at this unit: the first one's are the very ones given."""
        if unit is self.heat_pump_units[0] or unit.cfg is None:
            return params
        return replace(params, airflow_curve=unit.cfg.airflow_curve, duct_factor=unit.cfg.duct_factor)

    def _measurable(self, unit: HeatPumpUnit) -> bool:
        """Whether an indoor unit alone on its outdoor unit has what its COP is measured with. The first one: as ever,
        the gates say what is missing. The power is the meter's, else the unit's own reading, as for the first."""
        if unit is self.heat_pump_units[0]:
            return True
        return self._has_sensors(unit, self._unit_params(self.builder.params, unit))

    def _has_sensors(self, unit: HeatPumpUnit, params: Parameters) -> bool:
        """Whether an indoor unit has the sensors and the airflow curve its COP is measured with."""
        if unit is self.heat_pump_units[0]:
            sensors = [
                self.config.get(key) for key in (CONF_HEAT_PUMP_INTAKE_TEMP, CONF_HEAT_PUMP_INTAKE_RH, CONF_HEAT_PUMP_OUTLET_TEMP)
            ]
        else:
            cfg = unit.cfg
            sensors = [cfg.intake_temp, cfg.intake_rh, cfg.outlet_temp] if cfg else [None]
        return all(sensors) and len(params.airflow_curve) >= 2

    async def async_save_store(self, force: bool = False) -> None:
        now = time.time()
        if not force and not self._store_dirty and now - self._last_store_save < STORE_SAVE_INTERVAL_S:
            return
        self._last_store_save = now
        self._store_dirty = False
        await self._store.async_save(persistence.to_store(self))

    async def async_stop_cycles(self, wait_s: float | None = None) -> None:
        """No new cycle, and the one under way finished, before the entry saves and lets go.

        Review 2026-11-08: a reload for an options change ran while a cycle was sending. It went on
        sending past the forced save and the release, the room setpoints with the old modes, even
        after active control had just been taken back. From here it sends nothing more; the call
        that is out already ends by itself, within its timeout.
        """
        wait_s = UNLOAD_WAIT_S if wait_s is None else wait_s
        self._unloading = True
        await self.async_shutdown()
        try:
            async with asyncio.timeout(wait_s), self._debounced_refresh.async_lock():
                pass
        except TimeoutError:
            _LOGGER.warning("thriftherm: the cycle under way did not end within %.0f s, going on all the same", wait_s)

    async def async_hand_back_on_shutdown(self) -> None:
        """Stage 1 of a Home Assistant stop: everything Thriftherm holds goes back while the integrations behind it
        still run (on EVENT_HOMEASSISTANT_STOP MQTT and ZHA go down themselves), within the 20 seconds that stage has.

        A cycle hanging on a device that does not answer is not waited for longer than a moment: it sends nothing
        more. The valves driven directly get back what they had (§7), a unit mid-way through a quick heat-up or a
        drying the rooms' normal target instead of 30 °C or 17 (decided 19.11.), a boiler addressed through entities
        its release. Side by side, so that one device that does not answer does not use up the time of the others.
        """
        await self.async_stop_cycles(SHUTDOWN_CYCLE_WAIT_S)

        async def within(what: str, job: Any) -> bool:
            try:
                async with asyncio.timeout(SHUTDOWN_HAND_BACK_S):
                    await job
            except TimeoutError:
                _LOGGER.warning("thriftherm: handing back %s did not finish in the first stage of the stop", what)
                return False
            except Exception:  # noqa: BLE001 - one failing hand-back must not take the others along
                _LOGGER.exception("thriftherm: handing back %s failed", what)
                return False
            return True

        boiler_back, _, _ = await asyncio.gather(
            within("the boiler", self.async_release_boiler(final=True)),
            within("the valves", self.async_hand_back_valves()),
            within("the heat pump", self.async_let_go_of_heat_pump(to_rooms_target=True)),
        )
        if not boiler_back:
            # Cut off, it is not handed back: the stop event tries once more, with the time and the repair it has
            # (review of the audit: the flag of the final hand-back stayed set, and nothing made it up).
            self._boiler_let_go = False

    def _boiler_held(self, now_ts: float) -> bool:
        """Whether signs of a fault keep the boiler from a release it would get: not on its knob, not with one in force."""
        return (
            self.has_boiler
            and self.boiler_control_mode == CTRL_ACTIVE
            and self.boiler_memory.state != BOILER_PLAN_HEAT
            and boiler_engine.no_new_release(self.boiler_fault, now_ts)
        )

    def _note_boiler_signs(self, flow_c: float | None, waits_for_water: bool, now_ts: float) -> None:
        """Put signs of a boiler fault on record; the store only for what is new, not for each cycle a sign lasts."""
        before = self.boiler_fault
        self.boiler_fault = boiler_engine.watch_fault(before, flow_c, waits_for_water, now_ts)
        if self.boiler_fault == before:
            return
        ticks = replace(self.boiler_fault, seen_ts=before.seen_ts, overheat_last_ts=before.overheat_last_ts) == before
        if not ticks or before.seen_ts is None or now_ts - before.seen_ts >= STORE_SAVE_INTERVAL_S:
            self._store_dirty = True

    @callback
    def _on_boiler_sign(self, event: Event[EventStateChangedData]) -> None:
        """A flow or a status code between two cycles: 112.94 °C on 01.11. came just after one and was gone by the next."""
        new = event.data.get("new_state")
        if new is None:
            return
        now_ts = new.last_updated.timestamp()
        if new.entity_id == self.config.get(CONF_BOILER_FLOW_TEMP):
            try:
                value = float(new.state)
            except ValueError:
                return
            if RANGE_FLOW_TEMP[0] <= value <= RANGE_FLOW_TEMP[1]:
                self._note_boiler_signs(value, False, now_ts)
            return
        if not self.boiler_entities and whole_number(new.state) in self.boiler_profile.water_wait_states:
            self._note_boiler_signs(None, True, now_ts)
        if self._burner_turned(event.data.get("old_state"), new):
            # Without a gas meter the status number is the burner's best sign: a run between two cycles (under a
            # minute) counted no start (decided 15.11.2026). A cycle where the burner goes on or off, not for every code
            # it ticks through (as the gas flow, measured 3-13 Nov 2026)
            self.hass.async_create_task(self.async_request_refresh())

    def _burner_turned(self, old: State | None, new: State) -> bool:
        """The status number says the heating burner went on or off; only where it is the sign the burns go by."""
        if old is None or self.boiler_entities or self.config.get(CONF_GAS_FLOW):
            return False
        heating = self.boiler_profile.reported_mode
        return (heating(whole_number(old.state)) == BOILER_REPORTS_HEATING) != (
            heating(whole_number(new.state)) == BOILER_REPORTS_HEATING
        )

    def _gas_burns(self, flow_m3h: float) -> bool:
        """A gas flow that counts as the burner running, by the measure of the boiler control."""
        prices = self.builder.prices
        power = economics.gas_power_w(flow_m3h, prices.gas_z_factor, prices.gas_calorific_kwh_m3)
        return power > boiler_control.HOT_WATER_GAS_W

    def _valve_turned(self, old: State, new: State) -> bool:
        """A room thermostat that starts or stops heating, or is blocked or released by Better Thermostat 2.0, is heard
        at once: the boiler need not wait for the next cycle (issue #8). Its other attribute updates wait."""
        if not any(room.climate_entity == new.entity_id for room in self.builder.rooms):
            return False
        return any(old.attributes.get(key) != new.attributes.get(key) for key in ("hvac_action", "heating_blocked_by"))

    @callback
    def _on_watched_change(self, event: Event[EventStateChangedData]) -> None:
        old = event.data.get("old_state")
        new = event.data.get("new_state")
        # Who changed it has to be on record before the cycle this very change starts: that cycle
        # runs at once, ahead of any listener registered later. (Seen in a test: a unit switched
        # off while unreachable came back, and the cycle judged it before the change was noted.)
        noted = self._note_setting_change(event) if new is not None and new.entity_id in self._commanded else None
        # Attribute-only updates (e.g. the Midea climate refreshing every second) must not
        # trigger a cycle; only a changed state (window opened, hvac mode switched) does - and a
        # setpoint somebody else set on what we command. Reported 2026-10-12: a thermostat turned
        # by hand showed as an override only with the next cycle, up to a minute later.
        by_others = noted is not None and noted.origin != hand.OURS
        if old is not None and new is not None and old.state == new.state and not by_others and not self._valve_turned(old, new):
            return
        if old is not None and new is not None and new.entity_id == self.config.get(CONF_GAS_FLOW):
            # A burner that starts or stops is seen at once. A flow that is merely another one waits for the regular
            # cycle: measured 3-13 Nov 2026, it changed every twelve seconds while burning, each change a cycle, and
            # the log of the boiler's load held two and a half hours of a heating day instead of twelve. Burning is
            # what the engines take for it (above 1 kW), not a flow above nought: a meter that ramps or rests a
            # little above 0 would have its start told by the wrong step (review 2026-11-13).
            before, now = as_float(old.state), as_float(new.state)
            if before is not None and now is not None and self._gas_burns(before) == self._gas_burns(now):
                return
        self.hass.async_create_task(self.async_request_refresh())

    # ------------------------------------------------------------------ user actions
    async def _async_changed(self) -> None:
        """A user action changed stored state: keep it and show its effect at once."""
        self._store_dirty = True
        await self.async_refresh()

    @callback
    def async_add_away_listener(self, update: CALLBACK_TYPE) -> CALLBACK_TYPE:
        """Call update each time away mode or its planned return changes; returns the removal."""
        self._away_listeners.append(update)
        return lambda: self._away_listeners.remove(update)

    @callback
    def _async_show_away(self) -> None:
        """Write away mode and its return to the entities that show them now, not when the cycle ends.

        The cycle writes its entities only after its slow part: thermostat and heat pump commands,
        MQTT, the store. Home Assistant's date field computes what it sends from the state it shows,
        and *Planned return* reads the value against that state, so it has to be the current one.
        """
        for update in list(self._away_listeners):
            try:
                update()
            except Exception:  # showing must not break the action or the cycle
                _LOGGER.exception("thriftherm: could not show the away state")

    @property
    def schedule_choices(self) -> list[str]:
        """Normal and second, where a room has a second schedule; normal alone otherwise."""
        return SCHEDULE_CHOICES if any(r.second_schedule_entity for r in self.builder.rooms) else [SCHEDULE_NORMAL]

    def set_schedule_choice(self, choice: str) -> None:
        if choice not in self.schedule_choices:
            raise ValueError(f"schedule {choice} not offered")
        if choice != self.schedule_choice:
            _LOGGER.info("thriftherm: schedule changed %s -> %s", self.schedule_choice, choice)
            self.schedule_choice = choice
            self._store_dirty = True

    def set_mode(self, mode: str) -> None:
        if mode not in self.modes:
            raise ValueError(f"mode {mode} not offered")
        if mode != self.mode:
            _LOGGER.info("thriftherm: operating mode changed %s -> %s", self.mode, mode)
            self.mode = mode
            if mode != MODE_AWAY:
                self.away_return_ts = None
                self.away_return_provisional = False
            self._store_dirty = True
            self._async_show_away()

    def _switch_mode(self, label: str, current: str, mode: str, allowed: list[str]) -> bool:
        """Check and log a control-mode change; True when the caller has to apply it."""
        if mode not in allowed:
            raise ValueError(f"{label} control mode {mode} not allowed")
        if mode == current:
            return False
        _LOGGER.warning("thriftherm: %s control %s -> %s", label, current, mode)
        self._store_dirty = True
        return True

    def set_control_mode(self, mode: str) -> None:
        if self._switch_mode("midea", self.control_mode, mode, self.control_modes):
            was_active = self.control_mode == CTRL_ACTIVE
            self.control_mode = mode
            for unit in self.heat_pump_units:  # the control mode is one for all units
                left = unit.memory
                # a planned run never touched the unit; carrying it over looked like a manual change
                unit.memory = unit.memory.fresh_run_state()
                if was_active:
                    self.hass.async_create_task(self._async_let_go_after_the_cycle(left, unit.memory_before, unit))

    async def _async_let_go_after_the_cycle(
        self, mem: ControlMemory, before: ControlMemory, unit: HeatPumpUnit | None = None
    ) -> None:
        """Let go once the cycle under way has sent what it was sending.

        Review 2026-11-13: Observe only chosen while a quick heat-up's start went out found the unit not yet at 30 °C
        and left it; the cycle then sent the rest, and nobody set the unit down. `mem` is what that cycle planned,
        so the unit is judged against what it was really left with. `before` is the memory that plan began with: a
        cycle that had planned the end of a quick heat-up and could no longer send it left the unit as `before`
        says. Each let-go acts only on a unit that still stands as its memory left it, so at most one does.
        """
        async with self._debounced_refresh.async_lock():
            await self.async_let_go_of_heat_pump(mem, unit=unit)
            if before is not mem:
                await self.async_let_go_of_heat_pump(before, unit=unit)

    async def _async_let_go_of_cooling(self, mem: ControlMemory, entity_id: str, unit: HeatPumpUnit) -> None:
        """A cooling run of ours is switched off as the control lets go: left as it is, it would cool on for good, turned
        up perhaps, and below the floor (docs/PHASE12_COOLING.md §4.1). One somebody set meanwhile stays."""
        if mem.manual_until_ts is not None and mem.manual_until_ts > time.time():
            return
        state = self.hass.states.get(entity_id)
        if state is None or state.state != "cool" or state.attributes.get("temperature") != mem.last_target:
            return
        # Switched off, not left resting in cool: once the control is back, perhaps in the heating season, a unit found
        # in cool would be taken for one cooled by hand and left so for good (review 2026-11-12).
        command = HeatPumpCommand("off", "stop", "off", None, None, None, "control_let_go")
        if await executors.async_execute_heat_pump(self.hass, entity_id, command, self._own_context()):
            _LOGGER.info("thriftherm heat pump: cooling at %s °C as the control lets go, switched off", mem.last_target)
            if mem is unit.memory:
                unit.memory = replace(mem, running_since_ts=None, last_hvac_mode="off", stopped_since_ts=time.time())

    async def _async_let_go_of_run_on(self, mem: ControlMemory, entity_id: str, unit: HeatPumpUnit) -> None:
        """A fan run-on of ours is ended as the control lets go: its "off" is sent by an active control only, and the
        fan ran until the control was active again, for good after a disable or a delete (review 2026-11-13). A unit
        somebody set meanwhile stays."""
        state = self.hass.states.get(entity_id)
        if state is None or state.state != "fan_only":
            return
        command = HeatPumpCommand("off", "stop", "off", None, None, None, "control_let_go")
        if await executors.async_execute_heat_pump(self.hass, entity_id, command, self._own_context()):
            _LOGGER.info("thriftherm heat pump: fan running on as the control lets go, switched off")
            if unit.memory.fan_until_ts == mem.fan_until_ts:
                # also the memory a switch of the control began anew with: it kept the run-on on record
                unit.memory = replace(unit.memory, fan_until_ts=None, last_hvac_mode="off")

    async def async_hand_back_valves(
        self, only: set[str] | None = None, leaving: bool = False, sent: Mapping[str, float | None] | None = None
    ) -> None:
        """Give the valves driven directly back what they had (concept §7) as Thriftherm goes: disabled, deleted, Home
        Assistant stopping, active room control left (`leaving`), or (`only`) the valves a new configuration drives no
        more. Only where Thriftherm drove them, in active room control; never a valve Better or Versatile Thermostat drives
        again. A write that fails ends that valve's hand-back (it falls back by itself). `sent`: the setpoint last sent
        to each room's first valve, taken along where the room memory is cleared meanwhile (final review #4)."""
        if sent is None:
            sent = {key: mem.last_sent_target for key, mem in self.room_ctrl_memory.items()}
        if self.room_control_mode != CTRL_ACTIVE and not leaving:
            return
        async def one(valve: str, writes: list[valve_plan.Write]) -> None:
            for write in writes:  # a valve's own writes in their order
                if not await executors.async_write_valve(self.hass, valve, write, self._own_context()):
                    break

        jobs = []
        for valve, mem in list(self.valve_ctrl_memory.items()):
            if (only is not None and valve not in only) or valve_driver(self.hass, valve) is not None:
                continue
            cfg = next((r for r in self.builder.rooms if valve in r.valve_entities), None)
            first = cfg is not None and cfg.valve_entities[0] == valve
            ours_c = (sent.get(cfg.key) if cfg is not None else None) if first else mem.setpoint_c
            target = self._own_targets.get(cfg.key) if cfg is not None else None
            writes = list(valve_plan.hand_back(valve_view(self.hass, valve), mem, target, ours_c))
            jobs.append(one(valve, writes))
            # what went out is kept with the valve, whether it arrives or not: by it Thriftherm, back at the valve,
            # tells its own hand-back from a person's value (engines/valve_plan.py `_back_again`)
            self.valve_ctrl_memory[valve] = valve_plan.handed_back(mem, writes)
            self._valve_memory_next.pop(valve, None)  # a cycle still sending leaves the valve alone from here on
            self._store_dirty = True
        # the valves side by side: one that does not answer must not use up the time of the others (a stop has 12 s)
        await asyncio.gather(*jobs)

    @property
    def direct_valves(self) -> set[str]:
        """The valves this configuration drives directly."""
        return {v for cfg in self.builder.rooms if cfg.direct for v in cfg.valve_entities}

    def _unit_of_room(self, room: RoomConfig) -> HeatPumpUnit | None:
        """The unit that serves a room: none for a room of the radiators. A room that names no unit, or one that is not
        there, is the first unit's."""
        if not room.served_by_heat_pump or not self.heat_pump_units:
            return None
        return next((u for u in self.heat_pump_units if u.key == room.heat_pump_unit), self.heat_pump_units[0])

    def _rooms_of(self, unit: HeatPumpUnit) -> list[RoomConfig]:
        """The rooms a unit serves."""
        return [r for r in self.builder.rooms if self._unit_of_room(r) is unit]

    def _rooms_target(self, unit: HeatPumpUnit | None = None) -> float | None:
        """The normal target of the rooms the unit serves: the highest of their own (heating along not counted)."""
        served = [r.key for r in self._rooms_of(unit or self.heat_pump_units[0])]
        targets = [t for key in served if (t := self.own_target(key)) is not None]
        return max(targets) if targets else None

    async def async_let_go_of_heat_pump(
        self, mem: ControlMemory | None = None, to_rooms_target: bool = False, unit: HeatPumpUnit | None = None
    ) -> None:
        """Let go of the heat pump units, or of one: `unit` with the memory `mem` of it (the first unit's by default).

        Without either, every unit is let go of, side by side: one that does not answer must not hold up the others.
        """
        if mem is None and unit is None:
            await asyncio.gather(*(self._async_let_go_of_unit(u, u.memory, to_rooms_target) for u in self.heat_pump_units))
            if not to_rooms_target and self.room_control_mode == CTRL_ACTIVE:  # not for a restart: it goes on in a minute
                await self._async_radiators_back(self.room_ctrl_memory)
            return
        unit = unit or self.heat_pump_units[0]
        await self._async_let_go_of_unit(unit, unit.memory if mem is None else mem, to_rooms_target)

    async def _async_let_go_of_unit(self, unit: HeatPumpUnit, mem: ControlMemory, to_rooms_target: bool) -> None:
        """Set a unit our last command left above its least speed down to its floor, as the control lets go of it.

        Review 2026-11-08: switched to Observe only or Off, or unloaded, mid-way through a quick heat-up (30 °C, the
        fan high) or a drying, the unit kept heating to that setpoint for good: their time limits run here only.
        As the boiler is handed back on the same transitions, the unit gets one last setpoint, the lowest, where
        it rests. A unit held at its least speed is left as it is, and so is one somebody set meanwhile.
        """
        entity_id = self._entity_of(unit)
        boosted = mem.last_target is not None and mem.last_target >= heat_pump_control.BOOST_C
        if self.has_heat_pump and entity_id and mem.fan_until_ts is not None and mem.last_hvac_mode == "fan_only":
            await self._async_let_go_of_run_on(mem, entity_id, unit)
            return
        if self.has_heat_pump and entity_id and mem.running_since_ts is not None and mem.last_hvac_mode == "cool":
            await self._async_let_go_of_cooling(mem, entity_id, unit)
            return
        if not (self.has_heat_pump and entity_id and mem.running_since_ts is not None and mem.last_hvac_mode == "heat"):
            return
        # pushed for the room it follows its own reading, 4-5 degrees above the room after a while: whatever its distance to
        # that reading, nothing would bring it down any more (engines/push.py; seen in a test: left at 25 for 20.5)
        pushed = self.pushes_first and not mem.resting
        if not (boosted or mem.drying_held or pushed) or (mem.manual_until_ts is not None and mem.manual_until_ts > time.time()):
            return
        state = self.hass.states.get(entity_id)
        if state is None or state.state != "heat" or state.attributes.get("temperature") != mem.last_target:
            return  # not as we left it: somebody's now
        step = state.attributes.get("target_temp_step")
        step = step if isinstance(step, (int, float)) else None
        floor = heat_pump_control.to_step(heat_pump_control.SETPOINT_MIN, step)
        # Home Assistant stopping (decided 19.11.): the rooms' normal target, not the floor, and remembered
        if to_rooms_target and (aim := self._rooms_target(unit)) is not None:
            floor = max(heat_pump_control.to_step(aim, step), floor)
        if pushed and not boosted and mem.last_target <= floor:
            return  # already as low
        command = HeatPumpCommand("off", "adjust", None, floor, None, None, "control_let_go")
        # ... and its fan back to where the quick heat-up or the drying turned it up from, while it still shows their
        # stage: left on it, that stage read as one chosen by hand once the control was back (review 2026-11-13).
        # After the setpoint and apart from it: a fan stage the unit refuses must not keep it at 30 °C.
        fan = mem.fan_turned_up_from if state.attributes.get("fan_mode") == mem.fan_turned_up_to else None
        if await executors.async_execute_heat_pump(self.hass, entity_id, command, self._own_context()):
            if fan:
                back = HeatPumpCommand("off", "adjust", None, None, fan, None, "control_let_go")
                await executors.async_execute_heat_pump(self.hass, entity_id, back, self._own_context())
            _LOGGER.info("thriftherm heat pump: left at %.1f °C as the control lets go, set down to %.1f °C", mem.last_target, floor)
            if mem is unit.memory:
                # What the store keeps, and a new run finds: a drying still held at 17 °C stood on it until the unit
                # had stopped and stood five minutes, then started hard. Not held, it gets its setpoint at once.
                unit.memory = replace(mem, last_target=floor, drying_held=False)

    async def _async_radiators_back(self, memories: Mapping[str, RoomCtrlMemory]) -> None:
        """Give the room thermostats kept below the target for a pushing unit (left_to_pushed) the rooms' own targets:
        nobody would raise them again. Not one somebody turned meanwhile; valves driven directly have their own way back."""
        for cfg in self.builder.rooms:
            mem, own = memories.get(cfg.key), self._own_targets.get(cfg.key)
            state = self.hass.states.get(cfg.climate_entity) if cfg.climate_entity and not cfg.direct else None
            if mem is None or own is None or state is None or mem.sent_extra_k - mem.sent_correction_k >= 0.0:
                continue
            if state.attributes.get("temperature") != mem.last_sent_target:
                continue
            value = room_control.thermostat_setpoint(own, state.attributes.get("min_temp"), state.attributes.get("max_temp"))
            command = RoomCommand(cfg.key, "set", value, True, "control_let_go", mem.last_sent_target)
            await executors.async_set_thermostat(self.hass, cfg.climate_entity, command, self._own_context())
            if self.room_ctrl_memory.get(cfg.key) is mem:
                self.room_ctrl_memory[cfg.key] = replace(
                    mem, last_sent_target=value, last_sent_ts=time.time(), sent_extra_k=0.0, extra_before_send=0.0
                )

    def set_boiler_control_mode(self, mode: str) -> None:
        if self._switch_mode("boiler", self.boiler_control_mode, mode, self.boiler_control_modes):
            self.boiler_control_mode = mode
            if mode == CTRL_ACTIVE:
                cancel_hand_back_retry(self.hass, self.entry.entry_id, self.boiler_entities)  # this run commands them now
            # a fresh telegram right away when switching to active
            self.boiler_memory = replace(self.boiler_memory, last_payload=None, last_send_ts=None)

    def set_room_control_mode(self, mode: str) -> None:
        was_active = self.room_control_mode == CTRL_ACTIVE
        if was_active and mode != CTRL_ACTIVE and self.valve_ctrl_memory:
            # the valves driven directly get back what they had, with what was sent still known (§7, review #6)
            sent = {key: mem.last_sent_target for key, mem in self.room_ctrl_memory.items()}
            self.hass.async_create_task(self._async_hand_back_valves_after_the_cycle(sent))
        if was_active and mode != CTRL_ACTIVE:
            self.hass.async_create_task(self._async_radiators_back(dict(self.room_ctrl_memory)))
        if self._switch_mode("room", self.room_control_mode, mode, self.room_control_modes):
            self.room_control_mode = mode
            self.room_ctrl_memory.clear()

    async def _async_hand_back_valves_after_the_cycle(self, sent: Mapping[str, float | None]) -> None:
        """Hand the valves back once the cycle under way has sent what it was sending, as the heat pump is let go of
        (audit 2026-12: begun at once, a write of that cycle came after the hand-back and stayed on the valve)."""
        async with self._debounced_refresh.async_lock():
            await self.async_hand_back_valves(leaving=True, sent=sent)

    def room_temperature(self, room: str, kind: str) -> float | None:
        """Comfort or setback temperature: the adjusted value, else the configured one."""
        stored = self.room_temps.get(room, {}).get(kind)
        if stored is not None:
            return stored
        cfg = next((r for r in self.builder.rooms if r.key == room), None)
        if cfg is None:
            return None
        return cfg.comfort_temp if kind == "comfort" else cfg.setback_temp

    async def async_set_room_temperature(self, room: str, kind: str, value: float) -> None:
        other = self.room_temperature(room, "setback" if kind == "comfort" else "comfort")
        if kind == "setback" and other is not None and value > other:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="setback_above_comfort", translation_placeholders={"room": room}
            )
        temps = self.room_temps.setdefault(room, {})
        if kind == "comfort" and other is not None and value < other:
            # Turning comfort down is what a room thermostat does; the setback follows instead of
            # refusing it (from a template thermostat the refusal only reached the log).
            temps["setback"] = float(value)
            _LOGGER.info("thriftherm %s: setback temperature follows comfort down to %.1f °C", room, value)
        temps[kind] = float(value)
        _LOGGER.info("thriftherm %s: %s temperature set to %.1f °C", room, kind, value)
        await self._async_changed()

    async def async_boost(self, room: str, duration_min: int | None) -> None:
        minutes = duration_min or int(self.config.get(CONF_BOOST_DURATION_MIN, DEFAULT_BOOST_DURATION_MIN))
        self.boosts[room] = time.time() + minutes * 60.0
        _LOGGER.info("thriftherm quick heat-up: %s for %d min", room, minutes)
        await self._async_changed()

    async def async_set_override(self, room: str, temperature: float, duration_min: int | None) -> None:
        if self.cooling_season:
            if not any(r.key == room and r.served_by_heat_pump for r in self.builder.rooms):
                # nothing heats in the cooling season, and the room has no air conditioner to cool it
                raise ServiceValidationError(
                    translation_domain=DOMAIN, translation_key="no_override_in_cooling_season", translation_placeholders={"room": room}
                )
            await self.async_set_cool_override(room, temperature, duration_min)  # in the cooling season the cooling target
            return
        minutes = duration_min or self._override_default_min
        now = time.time()
        self.overrides[room] = Override(target=float(temperature), until_ts=now + minutes * 60.0, set_at_ts=now, by=hand.ACTION)
        _LOGGER.info("thriftherm override: %s -> %.1f °C for %d min", room, temperature, minutes)
        await self._async_changed()

    async def async_switch_room_off(self, room: str, cooling: bool = False) -> None:
        """"Off" on a room's climate: held until it is switched on again (decided 19.11.), at the frost limit, or not
        cooled. An override with no end shown (ROOM_OFF_UNTIL_TS)."""
        now = time.time()
        if cooling:
            self.cool_overrides[room] = Override(room_cooling.NO_COOLING_C, ROOM_OFF_UNTIL_TS, now, hand.ACTION)
        else:
            self.overrides[room] = Override(self.builder.params.frost_temp, ROOM_OFF_UNTIL_TS, now, hand.ACTION)
        _LOGGER.info("thriftherm room %s: switched off on its room climate", room)
        await self._async_changed()

    async def async_switch_room_on(self, room: str, cooling: bool = False) -> None:
        """Back on: its off ends, and only that (decided 19.11.: "heat" ended a quick heat-up and a drying as well)."""
        held = (self.cool_overrides if cooling else self.overrides).pop(room, None)
        if held is not None:
            _LOGGER.info("thriftherm room %s: switched on again on its room climate", room)
            await self._async_changed()

    # ------------------------------------------------------------------ the balancing run (plan Abgleich §6)
    def balancing_rooms(self) -> tuple[str, ...]:
        """The rooms a balancing run takes part in: those the boiler heats, not the heat pump; none changed by hand or
        heating up quickly now (review 27.11.: one such room ended every run at once)."""
        now = time.time()
        return tuple(
            r.key for r in self.builder.rooms
            if not (self.has_heat_pump and self.heated_by_unit(r))
            and not ((ov := self.overrides.get(r.key)) is not None and ov.by != balancing_run.TARGET_REASON and ov.until_ts > now)
            and not self.boosts.get(r.key, 0.0) > now
        )

    def _local_hour(self, ts: float) -> float:
        local = dt_util.as_local(dt_util.utc_from_timestamp(ts))
        return local.hour + local.minute / 60.0

    def _free_night(self, ts: float) -> bool:
        """The night now or the coming one is followed by a weekend day (public holidays are not known)."""
        local = dt_util.as_local(dt_util.utc_from_timestamp(ts))
        day = local if local.hour < balancing_run.NIGHT_UNTIL_H else local + timedelta(days=1)
        return day.weekday() >= 5

    def _balancing_inputs(self, now_ts: float, rooms: Mapping[str, RoomResult] | None = None) -> balancing_run.Inputs:
        data = self.data or {}
        rooms = rooms if rooms is not None else (data.get("rooms") or {})
        boiler = data.get("boiler")
        seen = self.boiler_memory.hot_water_seen_ts
        comfort = {
            r.key: float(self.room_temps.get(r.key, {}).get("comfort", r.comfort_temp)) for r in self.builder.rooms
        }
        params = self.builder.params
        return balancing_run.Inputs(
            now_ts=now_ts,
            local_hour=self._local_hour(now_ts),
            free_night=self._free_night(now_ts),
            rooms=tuple(rooms.values()),
            comfort=comfort,
            outdoor_c=data.get("outdoor_c"),
            hot_water=seen is not None and now_ts - seen < balancing_run.HOT_WATER_S,
            frost=bool(getattr(data.get("safety"), "frost_rooms", ())),
            boiler_ok=self.has_boiler and getattr(boiler, "available", False) is not False
            and not boiler_engine.overheated(self.boiler_fault, now_ts),
            control_active=self.boiler_control_mode == CTRL_ACTIVE,
            heating_season=not self.cooling_season,
            normal_flow_c=self._balancing_normal_flow(data.get("outdoor_c")),
            flow_min_c=params.boiler_flow_min,
            flow_max_c=params.boiler_flow_max,
            away=self.mode == MODE_AWAY,
            load_class=self.boiler_memory.class_in_use or boiler_load.CLASS_MAJORITY,
            # the run's fixed flow would release a boiler this mode keeps blocked (audit 2026-12)
            boiler_blocked_by_mode=self.mode == MODE_HEAT_PUMP_ONLY,
        )

    def _balancing_normal_flow(self, outdoor: float | None) -> float:
        """The flow that holds the rooms taking part: the curve and the highest of their lines, within the limits; not
        the flow sent last, which is none while no room calls (review 27.11.)."""
        params = self.builder.params
        mem = self.boiler_memory
        cls = mem.class_in_use or boiler_load.CLASS_MAJORITY
        rooms = self.balancing.rooms or self.balancing_rooms()
        line = max((correction(mem, outdoor, boiler_load.room_cell(cls, k)) for k in rooms), default=0.0)
        return round(min(max(curve_flow(outdoor, params, limited=False) + line, params.boiler_flow_min), params.boiler_flow_max), 1)

    async def async_start_balancing_run(
        self, until_ts: float | None = None, free_day_only: bool = False, at_once: bool = False,
    ) -> None:
        """The button or action: begin a balancing run tonight (or now, at night, or now when asked at once); refused
        with a reason shown. At once also starts a run that waits for its night; one under way is left alone."""
        now = time.time()
        if self.balancing.phase in balancing_run.ACTIVE or (self.balancing.phase != balancing_run.IDLE and not at_once):
            return
        # an end asked for holds; else the run takes as long as it needs (balancing_run.LONGEST_S)
        until = until_ts if until_ts is not None and until_ts > now else None
        self.balancing = balancing_run.start(
            self.balancing, self._balancing_inputs(now), self.balancing_rooms(), until, free_day_only, at_once
        )
        _LOGGER.info("thriftherm balancing run: %s", self.balancing.reason or self.balancing.phase)
        await self._async_changed()

    async def async_stop_balancing_run(self) -> None:
        if self.balancing.phase == balancing_run.IDLE:
            return
        self.balancing = balancing_run.stop(self.balancing, time.time())
        self._sync_balancing_overrides(time.time())
        _LOGGER.info("thriftherm balancing run stopped")
        await self._async_changed()

    def _sync_balancing_overrides(self, now_ts: float, targets: Mapping[str, float] | None = None) -> None:
        """The run's targets as overrides of the schedules (by BALANCING_BY), until it ends; gone once it has."""
        targets = targets if targets is not None else {}
        for key, ov in list(self.overrides.items()):
            if ov.by == balancing_run.TARGET_REASON and key not in targets:
                del self.overrides[key]
        until = self.balancing.until_ts or now_ts
        for key, target in targets.items():
            held = self.overrides.get(key)
            if held is not None and held.by != balancing_run.TARGET_REASON:
                continue  # a change by hand since: the run sees it and ends
            if held is None or held.target != target or held.until_ts != until:
                self.overrides[key] = Override(target, until, now_ts, balancing_run.TARGET_REASON)

    async def async_clear_override(self, room: str | None) -> None:
        """End what was changed by hand: one room's override, or everything and the heat pump's too."""
        if self.balancing.phase in balancing_run.ACTIVE and (room is None or room in self.balancing.rooms):
            # "back to automatic" ends a balancing run too: its targets are overrides of the schedules
            self.balancing = balancing_run.end(self.balancing, time.time(), "target_changed")
        if room is None:
            self.overrides.clear()
            self.cool_overrides.clear()
            self.boosts.clear()
            for unit in self.heat_pump_units:
                if unit.memory.manual_until_ts is not None:
                    # back to automatic: a unit left heating is taken over by the next cycle
                    unit.memory = replace(unit.memory, manual_until_ts=None, manual_by=None)
        else:
            self.overrides.pop(room, None)
            self.cool_overrides.pop(room, None)
            self.boosts.pop(room, None)
        for key, drying in self.drying_states.items():
            if drying.manual and room in (None, key):
                self.drying_states[key] = DryingState(ended_ts=drying.ended_ts)  # a drying asked for by hand ends too
        _LOGGER.info("thriftherm override cleared: %s", room or "all rooms")
        await self._async_changed()

    async def async_start_drying(self, room: str) -> None:
        """Dry a room now, for the time limit of a drying: the button, for when no shower started it."""
        before = self.drying_states.get(room, DryingState())
        self.drying_states[room] = DryingState(True, time.time(), before.baseline_abs_humidity, before.ended_ts, manual=True)
        _LOGGER.info("thriftherm %s: drying started by hand", room)
        await self._async_changed()

    async def async_set_away(self, return_ts: float | None, clear_return: bool = False, provisional: bool = False) -> None:
        """Switch to away mode. Without a return time a planned one is kept.

        The dashboard button calls this with no arguments; discarding a return
        time that was set for a trip would silently drop the pre-heating for it.
        A provisional return (only its date picked in Home Assistant's field)
        ends away mode like any other, but the rooms do not pre-heat for it;
        every return time that comes with a real time of day lifts that.
        """
        if return_ts is not None and return_ts <= time.time():
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="return_time_in_past")
        self.mode = MODE_AWAY
        if return_ts is not None:
            self.away_return_ts = return_ts
            self.away_return_provisional = provisional
        elif clear_return or (self.away_return_ts is not None and self.away_return_ts <= time.time()):
            self.away_return_ts = None
            self.away_return_provisional = False
        _LOGGER.info("thriftherm away mode set, return=%s provisional=%s", self.away_return_ts, self.away_return_provisional)
        self._async_show_away()
        await self._async_changed()

    @callback
    def _leave_away(self) -> None:
        """Back to Auto from away mode, at the planned return or when somebody comes home, and shown at once."""
        self.mode = MODE_AUTO
        self.away_return_ts = None
        self.away_return_provisional = False
        self._store_dirty = True
        self._async_show_away()

    async def async_clear_away(self) -> None:
        if self.mode == MODE_AWAY:
            self.mode = MODE_AUTO
        self.away_return_ts = None
        self.away_return_provisional = False
        _LOGGER.info("thriftherm away mode cleared")
        self._async_show_away()
        await self._async_changed()

    async def async_reset_learning(self, scopes: Iterable[str] | None = None, rooms: Iterable[str] | None = None) -> None:
        """Forget what was learned in the chosen areas; rooms narrows the room area."""
        chosen = learning_reset.normalise_scopes(scopes)
        room_keys = None if rooms is None else list(rooms)
        known = {r.key for r in self.builder.rooms}
        if room_keys is not None and (unknown := set(room_keys) - known):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="unknown_room", translation_placeholders={"room": ", ".join(sorted(unknown))}
            )
        self._forget(chosen, room_keys, learning_reset.REASON_USER, boiler_rooms=room_keys)
        _LOGGER.warning("thriftherm: learning data reset by user: %s %s", list(chosen), room_keys or "")
        await self.async_save_store(force=True)
        await self.async_refresh()

    def _forget(
        self, scopes: Iterable[str], rooms: Iterable[str] | None, reason: str, boiler_rooms: Iterable[str] | None = None,
        groups: Collection[str] | None = None,
    ) -> None:
        """`rooms` narrows the room area; `boiler_rooms` the boiler's curve to these rooms' lines (a reset by hand);
        `groups` the heat pump area to these outdoor units."""
        # Only learned values go. Run state, lockout timers of the controllers and
        # manual-change holds stay, so a reset can never make a unit cycle.
        scopes = set(scopes)
        if learning_reset.SCOPE_BOILER in scopes:
            self.boiler_memory = boiler_learning.reset(self.boiler_memory, boiler_rooms)
            if self.balancing.phase == balancing_run.IDLE:
                self.balancing = balancing_run.Run()  # the runs' log goes with the lines they set (plan Abgleich §6.4)
            # what a room still shows of its last call is forgotten with it, or it would be taken in again
            gone = None if boiler_rooms is None else set(boiler_rooms)
            self.call_memory = {
                key: replace(mem, last=None) if gone is None or key in gone else mem for key, mem in self.call_memory.items()
            }
        if learning_reset.SCOPE_HEAT_PUMP in scopes:
            chosen = [g for g in self.heat_pump_groups if groups is None or g.key in groups]
            for group in chosen:
                group.meter = rest_or_off.GroupMeter(group.meter.meter)  # what it showed (preview, engines/rest_or_off.py)
                group.cop_map = CopMap()
            self._bind_cop_map({g.key for g in chosen})
            forgotten = {"learning_bins": (), "learning_until_ts": None}
            for unit in (u for u in self.heat_pump_units if u.group in chosen):
                unit.tracker.reset()
                unit.memory = replace(unit.memory, **forgotten)
                # A cycle that waits for the unit's answer puts the memory from before its plan back when
                # the command fails: the learned values must not come back with it.
                unit.memory_before = replace(unit.memory_before, **forgotten)
        if learning_reset.SCOPE_ROOMS in scopes:
            self.heat_rates.forget(None if rooms is None else list(rooms))
            self.cool_rates.forget(None if rooms is None else list(rooms))
            self.ac_cool_rates.forget(None if rooms is None else list(rooms))
            self.flow_throttle = {} if rooms is None else {k: t for k, t in self.flow_throttle.items() if k not in rooms}
        narrowed = {learning_reset.SCOPE_ROOMS, learning_reset.SCOPE_BOILER}  # the areas the rooms named narrow
        self.last_learning_reset = {
            "scopes": [s for s in learning_reset.SCOPES if s in scopes],
            "rooms": sorted(rooms) if rooms is not None and scopes & narrowed else None,
            "reason": reason,
            "at": dt_util.utcnow().isoformat(timespec="seconds"),
        }
        self._store_dirty = True

    # ------------------------------------------------------------------ cycle
    async def _async_update_data(self) -> dict[str, Any]:
        memories_before = [(unit, unit.memory) for unit in self.heat_pump_units]
        try:
            now = time.time()
            self.overrides = {k: o for k, o in self.overrides.items() if o.until_ts > now}
            # the balancing run's targets for this cycle, from the run as the last cycle left it (or a start since)
            if self.balancing.phase in balancing_run.ACTIVE:
                self._sync_balancing_overrides(now, balancing_run.targets(self.balancing, self._balancing_inputs(now)))
            else:
                self._sync_balancing_overrides(now)
            self.boosts = {k: t for k, t in self.boosts.items() if t > now}
            if self.mode == MODE_AWAY and self.away_return_ts is not None and self.away_return_ts <= now:
                _LOGGER.info("thriftherm: return time reached, leaving away mode")
                self._leave_away()  # before the slow part of this cycle
            snapshot = self.builder.build(
                self.mode,
                overrides=self.overrides,
                drying_states=self.drying_states,
                # the return the rooms pre-heat for: none while it is provisional
                away_return_ts=None if self.away_return_provisional else self.away_return_ts,
                boosts=self.boosts,
                room_temps=self.room_temps,
                setting_changes=self._setting_changes,
                settings_watched_since_ts=self._settings_watched_since_ts,
                second_schedule=self.schedule_choice == SCHEDULE_SECOND,
            )
            self._track_setpoints()  # the build looked the valves up anew
            for unit in self.heat_pump_units:
                unit.memory_before = unit.memory  # the heat pump decision moves it on as if its command went through
            result = self._evaluate(snapshot)
        except Exception as err:  # surface to HA as UpdateFailed
            if self.last_update_success:
                # Home Assistant logs the message only, the traceback on debug: once per series here
                _LOGGER.exception("thriftherm: evaluation failed")
            # what the heat pump decisions planned did not go out
            for unit, memory in memories_before:
                unit.memory = memory
            self._failed_cycles += 1
            # nothing below runs: a boiler addressed through entities must not keep a block meanwhile
            await self.async_release_boiler()
            if self._failed_cycles == EVALUATION_FAILURES_LET_GO and self.control_mode == CTRL_ACTIVE and not self._unloading:
                # The time limits of a quick heat-up and of a drying run in the evaluation only: a unit left in one
                # heated on at 30 °C for as long as it failed (review 2026-11-13). Not at the first failure, which
                # would end every quick heat-up for one bad cycle.
                await self.async_let_go_of_heat_pump()
            if self._failed_cycles >= EVALUATION_FAILURES_LET_GO and not self._unloading:
                # nothing is controlled any more, and unavailable entities say nothing: a repair, until a cycle runs
                issues.async_raise_evaluation_failing(self.hass, f"{type(err).__name__}: {err}"[:200])
            raise UpdateFailed(f"evaluation failed: {err}") from err
        self._failed_cycles = 0
        # The executors never raise and give up after a timeout, so every command below is tried and
        # the store and the repairs still follow. The boiler goes first: a heat pump that does not
        # answer must not delay its SetMode.
        boiler_cmd: BoilerCommand = result["boiler_command"]
        if self.has_boiler and self.boiler_entities:
            await self._async_command_boiler_entities(boiler_cmd)
        elif self.has_boiler and self.boiler_control_mode == CTRL_ACTIVE and boiler_cmd.send and boiler_cmd.payload:
            sent = not self._unloading and await executors.async_send_setmode(
                self.hass, self.boiler_setmode_topic, boiler_cmd.payload, self._boiler_log_level
            )
            if not self._unloading:
                self._boiler_send_failed = not sent  # warned about once per outage, as on the entity path (audit 2026-12)
            if not sent:
                # Not carried out, as on the entity path: due again next cycle, and no block counts as in force,
                # or a changed telegram waited for the keep-alive (review 2026-11-08).
                self.boiler_memory = replace(self.boiler_memory, last_payload=None, last_send_ts=None, block_since_ts=None)
        cycle_ts = snapshot.now.timestamp()
        if self.control_mode == CTRL_ACTIVE and self.has_heat_pump:
            # every unit's command, the first one's from the result as ever; side by side, so that a unit that does not
            # answer holds up none of the others (each has its own memory, retry wait and failures)
            planned = [(self.heat_pump_units[0], result["midea_command"])] + [
                (unit, result["further_units"][unit.key]["command"])
                for unit in self.heat_pump_units[1:] if unit.key in result["further_units"]
            ]
            due = [(unit, entity, c) for unit, c in planned if (entity := self._entity_of(unit)) and c.action != "none"]
            if len(due) == 1:
                had_it_all = [await self._async_send_unit_command(*due[0], cycle_ts)]
            else:
                had_it_all = await asyncio.gather(*(self._async_send_unit_command(*item, cycle_ts) for item in due))
            if any(had_it_all):
                result["command_log"] = list(self.plan_log.command_log)  # nothing went out: the unit had it all
        if self.has_boiler and not self.boiler_entities and not self._unloading:
            await self._async_keep_boiler_readings_fresh(result["boiler"].gas_power_w, now)
        if self.pump_mode_link is not None and not self._unloading:
            await self.pump_mode_link.async_keep_known(now)
        if self.room_control_mode == CTRL_ACTIVE:
            climate_of = {r.key: r.climate_entity for r in self.builder.rooms}
            for room_cmd in result["room_commands"].values():
                entity = climate_of.get(room_cmd.room)
                if not (room_cmd.send and room_cmd.target is not None and entity):
                    continue
                if self.room_control_mode != CTRL_ACTIVE:
                    break  # left while the calls before were out
                # asked anew for each room: an unload may begin while the calls before it are out
                if self._writes_held(room_cmd.target) or self._asked_meanwhile(entity, cycle_ts, setpoint_only=True):
                    # planned without what somebody just asked for, or nothing may be written now: not sent,
                    # and not on record as sent
                    if room_cmd.room in self._room_memory_before:
                        self.room_ctrl_memory[room_cmd.room] = self._room_memory_before[room_cmd.room]
                    continue
                await executors.async_set_thermostat(self.hass, entity, room_cmd, self._own_context())
        if self.room_control_mode == CTRL_ACTIVE:
            await self._async_send_valves(result.get("valve_plans", {}), cycle_ts)
        # The commands are out: a failure in the bookkeeping after them must not turn the cycle into a failed one (every
        # entity unavailable, the result lost) - said once per series (audit 2026-12).
        try:
            await self.async_save_store()
            await issues.async_sync(self.hass, self, result)
        except Exception:  # noqa: BLE001
            if not self._bookkeeping_failed:
                _LOGGER.exception("thriftherm: saving or the repairs failed after the commands of the cycle")
            self._bookkeeping_failed = True
        else:
            self._bookkeeping_failed = False
        return result

    async def _async_send_unit_command(
        self, unit: HeatPumpUnit, entity_id: str, command: HeatPumpCommand, cycle_ts: float
    ) -> bool:
        """Send one unit's command, with the rollback and the retry wait of a call that fails; only `unit` changes.

        True when the unit had all of it already: nothing went out, and the record of commands says so.
        """
        nothing_sent = False
        stop = command.action == "stop"
        logged = None if unit.key == FIRST_KEY else unit.key  # the key its entries of the record carry
        if self._writes_held(command.target_temp) or self._asked_meanwhile(entity_id, cycle_ts):
            # planned without what somebody just asked for, or nothing may be written now: not sent,
            # and not on record as sent
            unit.memory = unit.memory_before
            self.plan_log.not_sent(logged)
        elif not stop and cycle_ts < unit.retry_ts:
            # a call failed lately: the next try waits, see below
            unit.memory = replace(unit.memory_before, last_hvac_mode=None)
            self.plan_log.not_sent(logged)
        elif (calls := await executors.async_execute_heat_pump(self.hass, entity_id, command, self._own_context())) is not None:
            unit.call_failures = 0
            if not calls:
                # The unit had all of it already: nothing went out, and the record of commands says
                # so. The memory keeps the command as carried out, the unit shows it.
                self.plan_log.nothing_sent(logged)
                nothing_sent = True
            else:
                self.plan_log.went_out(cycle_ts, logged)
        elif stop:
            # A stop reported as failed may have gone through all the same (the answer was lost,
            # the call timed out). The memory stays as decided, and it covers both: a unit
            # that did switch runs its fan on and is switched off, one that still heats is
            # asked again as not carried out. Rolled back, a unit that had switched stayed in
            # fan only for good, taken for a mode somebody had chosen.
            self.plan_log.not_sent(logged)
        else:
            # A start or an adjustment that failed did not happen: the memory goes back, or
            # the control would count the unit as running. A call that went through before
            # the failure leaves the unit's mode open, so no judgement about a change by hand
            # until a command goes through. The next try waits 2, 4, 8 ... minutes, an hour
            # at most: sent again every cycle, each try held the cycle up for its timeout.
            unit.memory = replace(unit.memory_before, last_hvac_mode=None)
            self.plan_log.not_sent(logged)
            wait = heat_pump_control.MANUAL_DETECT_GRACE_S * 2 ** min(unit.call_failures, 8)
            unit.retry_ts = cycle_ts + min(wait, heat_pump_control.RETRY_MAX_S)
            unit.call_failures += 1
        return nothing_sent

    def _writes_held(self, temperature: float | None) -> bool:
        """No command to the heat pump or the room thermostats now: the entry is being unloaded, or one with a
        temperature they would take our °C for another unit.

        A stop carries none: held back as well, a unit boosted to 30 °C heated on at full power for as long as
        Home Assistant showed °F (second review 2026-11-08).
        """
        return self._unloading or (temperature is not None and not self.celsius)

    def _holds_boiler(self, held: bool) -> None:
        """Remember across restarts whether the entities hold something of ours."""
        if self._boiler_entities_released is not (not held):
            self._boiler_entities_released = not held
            self._store_dirty = True

    async def _async_command_boiler_entities(self, cmd: BoilerCommand) -> None:
        """Carry out the plan on a boiler addressed through a number and a switch.

        A SetMode telegram runs out and the boiler returns to its knob; an entity keeps what
        it was sent. So whenever the control stops commanding (not active, no boiler data,
        waiting for the rooms) the boiler is handed back: heating on, flow from the plain curve,
        which keeps following the outdoor temperature while Home Assistant runs.
        """
        entities = self.boiler_entities
        if entities is None:
            return
        async with self._boiler_lock:  # see async_release_boiler
            if self._boiler_let_go:
                return
            active = self.boiler_control_mode == CTRL_ACTIVE
            if self._boiler_entities_released is None:
                self._holds_boiler(active)  # only an active control has left anything behind
            if active and cmd.plan in (BOILER_PLAN_HEAT, BOILER_PLAN_BLOCK):
                taking_over = self._boiler_entities_released  # what the entities hold is not ours: send whatever is due
                self._holds_boiler(True)
                # a little less than a cycle: one that comes early still counts, refreshes in between do not flood the bus
                now = time.time()
                repeat = bool(self.config.get(CONF_BOILER_REPEAT_FLOW)) and not cmd.disable_hc
                if cmd.send or taking_over or (repeat and now - self._boiler_flow_sent_ts >= UPDATE_INTERVAL_S - 10):
                    # Blocked, the switch alone: a gateway that sets the flow to 0 meanwhile (EMS-ESP) and a lowest flow
                    # sent again and again only overwrote each other (issue #16).
                    flow = None if cmd.disable_hc else cmd.flow_setpoint
                    if flow is None and not cmd.disable_hc:
                        flow = self.builder.params.boiler_flow_min
                    level = self._boiler_log_level
                    sent = await executors.async_send_boiler_entities(
                        self.hass, *entities, flow, not cmd.disable_hc, level, repeat
                    )
                    self._boiler_sent(sent)
                    self._boiler_flow_sent_ts = now
                    if not sent:
                        # not carried out: due again next cycle, and no block counts as in force
                        self.boiler_memory = replace(
                            self.boiler_memory, last_payload=None, last_send_ts=None, block_since_ts=None
                        )
                return
            off = self.boiler_control_mode == CTRL_OFF
            # A control that is switched off leaves the maximum behind, as a knob would stand, and
            # writes nothing more. One that only plans keeps the flow on the plain curve.
            flow = self.builder.params.boiler_flow_max if off else self._hand_back_flow()
            if not self._boiler_entities_released:
                await self._async_hand_back(flow)
            elif not off and self._boiler_handed_back_flow is not None and abs(flow - self._boiler_handed_back_flow) >= 1.0:
                # Only a boiler this control handed back follows the curve; entities it never
                # commanded are left alone. The switch was set once with the hand-back and is the
                # user's since: somebody who switches the heating off for the summer keeps it off.
                await self._async_hand_back(flow, heating_on=None)

    def _hand_back_flow(self) -> float:
        """The flow a handed-back boiler gets: the plain curve, the maximum when the outdoor temperature is unknown."""
        params = self.builder.params
        # the last known value stands in for six hours in the evaluation, and no longer here:
        # a curve value from a mild day would cap the boiler in the cold
        if self._last_outdoor is None or time.time() - self._last_outdoor[1] > OUTDOOR_FALLBACK_MAX_AGE_S:
            return params.boiler_flow_max
        return round_half(curve_flow(self._last_outdoor[0], params))

    @property
    def _boiler_log_level(self) -> int:
        """A boiler that cannot be reached is warned about once per outage, not every cycle."""
        return logging.DEBUG if self._boiler_send_failed else logging.WARNING

    def _boiler_sent(self, sent: bool) -> None:
        self._boiler_send_failed = not sent
        if sent:
            issues.async_clear_hand_back(self.hass)  # the entities take our commands again

    async def _async_hand_back(self, flow: float, heating_on: bool | None = True) -> bool:
        entities = self.boiler_entities
        if entities is None:
            return True
        sent = await executors.async_send_boiler_entities(self.hass, *entities, flow, heating_on, self._boiler_log_level)
        self._boiler_sent(sent)
        if sent:
            if not self._boiler_entities_released:
                _LOGGER.warning("thriftherm: boiler handed back (heating on, flow %.1f °C)", flow)
            self._holds_boiler(False)
            if self._boiler_handed_back_flow != flow:
                self._boiler_handed_back_flow = flow
                self._store_dirty = True
        return sent

    async def async_release_boiler(self, final: bool = False) -> None:
        """Hand a boiler addressed through entities back, if they hold something of ours.

        `final`: nothing of ours runs afterwards (Home Assistant stops, the entry is unloaded).
        The flow maximum is left behind then, as a knob would be: a curve value frozen on a mild
        day would cap the boiler in the cold. That goes for a boiler handed back earlier as well,
        whose flow has followed the curve since. No later cycle may command again, or a block sent
        after the hand-back would stay for good. That goes for a cycle under way as well: the
        hand-back waits until its write is done (review finding C10: a block written after it).
        """
        if self.boiler_entities is None or not self.has_boiler or self._boiler_let_go:
            return
        if final:
            self._boiler_let_go = True
        async with self._boiler_lock:
            flow_max = self.builder.params.boiler_flow_max
            heating_on: bool | None = True
            if self._boiler_entities_released is False:
                sent = await self._async_hand_back(flow_max if final else self._hand_back_flow())
            elif final and self._boiler_entities_released and self._boiler_handed_back_flow not in (None, flow_max):
                # Handed back earlier, it has followed the curve since, and nothing follows it once we stop.
                # The switch was the user's from the hand-back on and stays as it is.
                heating_on = None
                sent = await self._async_hand_back(flow_max, heating_on=None)
            else:
                sent = True  # never commanded: the entities are not ours to write
            if final and not sent:
                # Nothing of ours runs after this one: said loud, whatever the outage was logged at before,
                # put up as a repair, and made up as soon as the entities are back (review 2026-11-08).
                number, switch = self.boiler_entities
                _LOGGER.error(
                    "thriftherm: boiler not handed back, %s and %s did not take it; done as soon as they are back,"
                    " else switch %s on by hand",
                    number, switch, switch,
                )
                issues.async_raise_hand_back(self.hass, number, switch)
                retry_hand_back(self.hass, self.entry.entry_id, (number, switch), flow_max, heating_on)

    async def _async_keep_boiler_readings_fresh(self, gas_power_w: float | None, now: float) -> None:
        """Keep flow and return current: high poll priority always, direct reads while gas burns.

        Without a gas meter nothing but these very values tells that the burner has started, and
        between two priority rounds ebusd works through the rest of its list (minutes with the
        default list): they are then read once a minute all the time.
        """
        topics = [self._ebus_topic(name, "get") for name in self.boiler_profile.fast_messages]
        if self._ebus_priority_ts is None or now - self._ebus_priority_ts >= EBUS_PRIORITY_REFRESH_S:
            if all([await executors.async_request_ebus_read(self.hass, topic, "?1") for topic in topics]):
                self._ebus_priority_ts = now
        burning = gas_power_w is None or gas_power_w > boiler_control.HOT_WATER_GAS_W
        if burning and now - self._ebus_read_ts >= EBUS_READ_WHILE_BURNING_S:
            for topic in topics:
                await executors.async_request_ebus_read(self.hass, topic)
            self._ebus_read_ts = now
        # The cylinder's temperature decides whether a legionella run was hot enough, and ebusd's list comes to it only
        # every few minutes; read during the run alone, it costs the rest of the list nothing.
        if (
            self.config.get(CONF_BOILER_CYLINDER_TEMP)
            and hot_water.running(self.boiler_memory.hot_water)
            and now - self._cylinder_read_ts >= EBUS_READ_WHILE_BURNING_S
        ):
            await executors.async_request_ebus_read(self.hass, self._ebus_topic(self.boiler_profile.cylinder_message, "get"))
            self._cylinder_read_ts = now

    def _count_gas(self, snapshot: HeatingSnapshot, boiler_res: BoilerResult, now_ts: float, warm_start: bool = False) -> None:
        """Count the gas for heating and the gas for hot water apart, by what the installation has."""
        boiler = snapshot.boiler
        if not self.has_boiler:
            return
        if self.config.get(CONF_GAS_VOLUME):
            if not boiler.gas_volume_m3.valid:
                return  # the meter is away: its next reading is counted from the last one
            reported = None if self.boiler_entities else self.boiler_profile.reported_mode(boiler_res.state_number)
            seen = self.boiler_memory.hot_water_seen_ts
            hot_water = gas_split.hot_water_now(reported, bool(boiler_res.hwc_active), seen, now_ts, warm_start)
            prices = snapshot.prices
            kwh_per_m3 = economics.gas_energy_kwh(1.0, prices.gas_z_factor, prices.gas_calorific_kwh_m3)
            self.gas_split = gas_split.by_meter(self.gas_split, boiler.gas_volume_m3.value, kwh_per_m3, hot_water, now_ts)
            return
        try:
            nominal_kw = float(self.config.get(CONF_BOILER_NOMINAL_INPUT_KW) or 0.0)
        except (TypeError, ValueError):
            nominal_kw = 0.0
        if nominal_kw > 0.0 and (boiler.energy_sums_heating or boiler.energy_sums_hot_water):
            self.gas_split = gas_split.by_counters(
                self.gas_split, dict(boiler.energy_sums_heating), dict(boiler.energy_sums_hot_water), nominal_kw, now_ts
            )

    def _pump_power_w(self) -> float:
        try:
            return max(float(self.config.get(CONF_BOILER_PUMP_POWER_W) or 0.0), 0.0)
        except (TypeError, ValueError):
            return 0.0

    def _with_efficiency(self, prices: Prices, now_ts: float) -> Prices:
        """The prices with the efficiency a condensing boiler has at the return to expect now, where that is switched on."""
        params = self.builder.params
        if not (self.has_boiler and params.boiler_condensing and self.config.get(CONF_BOILER_EFFICIENCY_BY_RETURN)):
            return prices
        expected = boiler_efficiency.expected_return(self.boiler_return, now_ts)
        return replace(
            prices, boiler_efficiency=boiler_efficiency.efficiency(prices.boiler_efficiency, expected), boiler_return_c=expected
        )

    def _watch_return(self, snapshot: HeatingSnapshot, cmd: BoilerCommand, now_ts: float) -> None:
        """Follow the planned flow and, while the burner heats, where the return lies below it."""
        if not self.has_boiler:
            return
        planned = next((f for f in (cmd.flow_setpoint, cmd.next_flow, cmd.curve_flow) if f is not None), None)
        burning = cmd.burner_heating and not cmd.hot_water
        self.boiler_return = boiler_efficiency.track(
            self.boiler_return, now_ts, planned, snapshot.boiler.return_temp.value_or_none, burning
        )

    def _count_pump(self, snapshot: HeatingSnapshot, now_ts: float) -> None:
        """Add the boiler pump's running time and the boiler heat since the last cycle, while its power is set."""
        power = self._pump_power_w()
        if not self.has_boiler or power <= 0.0:
            self._pump_last = None
            return
        heating_gas = self.gas_split.heating_kwh
        last, self._pump_last = self._pump_last, (now_ts, heating_gas)
        if last is None:
            return
        heat = max(heating_gas - last[1], 0.0) * snapshot.prices.boiler_efficiency
        running = boiler_engine.pump_heating(snapshot.boiler)
        self.pump_share = pump_share.count(self.pump_share, now_ts - last[0], running, power, heat)

    def _with_preheat_rate(
        self, state: RoomState, mode: str, heat_pump_heat_possible: bool, outdoor: float | None,
        last_cheaper: str | None = None,
    ) -> RoomState:
        """The room with the heat-up rate its preheat is planned with: that of the source expected to heat it.

        That is the heat pump in a room it serves where it may heat now, and where it was the cheaper
        source last cycle or the only one; otherwise the boiler. A heat pump that only plans heats nothing.
        `heat_pump_heat_possible` and `last_cheaper` are those of the unit and group that serve the room.
        """
        by_heat_pump = (
            state.config.heated_by_heat_pump
            and heat_pump_heat_possible
            and (mode == MODE_HEAT_PUMP_ONLY or not self.has_heat_source or last_cheaper == SOURCE_HEAT_PUMP)
        )
        key = state.config.key
        if by_heat_pump:
            rate = self.heat_rates.planning_rate(
                key, HEAT_BY_HEAT_PUMP, self.cool_rates.rate(key), state.temperature.value_or_none, outdoor
            )
        else:
            # Projected onto the weather only at the heat pump's fixed least speed: a boiler's heating curve raises
            # the flow in frost, and a leaky radiator room fell to the floor of 0.1 an hour (review 2026-10-30).
            # Few heat-ups mixed with the default (learning.HEAT_RATE_TRUSTED): one at a cycling boiler had the
            # bedroom preheat 5.6 hours (16.11.).
            rate = self.heat_rates.trusted_rate(key, HEAT_BY_BOILER, self.builder.params.default_heat_rate_radiator_k_h)
        return replace(state, heat_rate_k_h=rate, preheat_by_heat_pump=by_heat_pump)

    def _heated_by_hand(self, room: str) -> bool:
        """Somebody turned up the room's thermostat since the cooling season began (a change by hand taken over), not an
        override from the heating season or one asked of Thriftherm itself."""
        held = self.overrides.get(room)
        since = self.season_since_ts or 0.0
        return held is not None and held.by != hand.ACTION and held.set_at_ts >= since and held.until_ts > time.time()

    def _with_cooling_targets(
        self, snapshot: HeatingSnapshot, rooms: dict[str, RoomResult], mode: str, cooling: bool, now_ts: float
    ) -> dict[str, RoomResult]:
        """The served rooms with their cooling targets (engines/room_cooling.py), shown in the heating season too.

        A room counts for the air conditioner only in the cooling season, with a reading and its window shut, and not
        while somebody heats it at its thermostat (a heating override taken from a change by hand): that one is theirs.
        """
        self.cool_overrides = {k: o for k, o in self.cool_overrides.items() if o.until_ts > now_ts}
        floor = self.cool_floor
        cheap_k = self._cheap_k if cooling else 0.0
        latch: dict[str, float] = {}
        out = dict(rooms)
        for cfg in self.builder.rooms:
            res = rooms.get(cfg.key)
            if res is None or not cfg.served_by_heat_pump:
                continue
            aim = room_cooling.cooling_target(
                room_cooling.CoolTargetInputs(
                    now=snapshot.now, mode=mode, temperature=res.temperature,
                    comfort=self.cool_temperature(cfg.key, "cool_comfort"),
                    outside=self.cool_temperature(cfg.key, "cool_outside"),
                    away=float(self.config.get(CONF_COOL_AWAY_TEMP, DEFAULT_COOL_AWAY_TEMP)), floor=floor,
                    schedule=self.builder.cool_schedule(cfg), override=self.cool_overrides.get(cfg.key),
                    away_return_ts=self.away_return_ts, away_provisional=self.away_return_provisional,
                    latch_ts=self._cool_precool_latch.get(cfg.key), margin_s=snapshot.params.preheat_margin_s,
                    cheap_k=cheap_k, rate_k_h=self.ac_cool_rates.rate(cfg.key),
                )
            )
            if aim.precool_for_ts is not None:
                latch[cfg.key] = aim.precool_for_ts
            heated_by_hand = cooling and self._heated_by_hand(cfg.key)
            reason = heat_pump_cooling.HEATED_BY_HAND if heated_by_hand else aim.reason
            allowed = (
                cooling and aim.target is not None and res.temperature is not None and not res.window_open and not heated_by_hand
            )
            out[cfg.key] = replace(
                res, cool_target=aim.target, cool_target_reason=reason,
                cooling_allowed=allowed,
            )
        if latch != self._cool_precool_latch:
            self._cool_precool_latch = latch
            self._store_dirty = True
        return out

    def _learn_ac_cooling(
        self, snapshot: HeatingSnapshot, rooms: dict[str, RoomResult], command: Any, active: bool, outdoor: float | None,
        now_ts: float,
    ) -> None:
        """How fast the unit cools each room it serves at its least speed (docs/PHASE12_COOLING.md §20.3)."""
        if not self.cooling_allowed:
            return
        unit = snapshot.heat_pump
        mem = self.control_memory
        own_cool_run = self.cooling_season and active and command.plan == HEAT_PUMP_PLAN_COOL and unit.hvac_mode == "cool"
        ran = heat_pump_control.ran_s(unit, mem, now_ts)
        cheap = self._cheap_k > 0.0
        for cfg in self.builder.rooms:
            res = rooms.get(cfg.key)
            # cooling stays with the first unit: the rooms of another are not cooled by what it does
            if res is None or self._unit_of_room(cfg) is not self.heat_pump_units[0]:
                continue
            own = res.temperature is not None and _measures_the_room(res.issues)
            learnable = own and ac_cool_learnable(
                own_cool_run=own_cool_run, resting=mem.resting, lifted=mem.cool_lifted, compressor_ran_s=ran,
                override=cfg.key in self.cool_overrides, window_open=bool(res.window_open), cheap_power=cheap,
            )
            episode = self.ac_cool_rates.episodes.get(cfg.key)
            learned = self.ac_cool_rates.observe(cfg.key, now_ts, res.temperature, outdoor, learnable)
            if learned is not None and episode is not None:
                _LOGGER.info("thriftherm learned cooling rate %s: %.2f K/h", cfg.key, learned)
                self._store_dirty = True

    def _observe_season(
        self, snapshot: HeatingSnapshot, rooms: dict[str, RoomResult], boiler_released: bool, active: bool,
        outdoor: float | None, now_ts: float,
    ) -> None:
        """The automatic season (docs/PHASE12_COOLING.md §20.2): measure the rooms, judge once an hour, frost at once.

        Only where cooling is allowed and automatic is chosen: otherwise nothing is measured and nothing stored.
        """
        if not self.cooling_allowed or self.season_choice != SEASON_AUTO:
            return
        unit = snapshot.heat_pump
        sample_unit = season_engine.UnitSample(
            hvac_mode=unit.hvac_mode, compressor_hz=unit.compressor_hz, resting=active and self.control_memory.resting,
            run_on_after_cooling=self._run_on_after_cooling,
        )
        samples = []
        for cfg in self.builder.rooms:
            res = rooms.get(cfg.key)
            if res is None:
                continue
            served = self._unit_of_room(cfg) is self.heat_pump_units[0] and self.has_heat_pump  # cooling: the first unit's
            own = res.temperature is not None and _measures_the_room(res.issues)
            op = season_engine.room_operation(
                served=served, unit=sample_unit, thermostat_heating=res.thermostat_heating,
                calling=res.boiler_call == "calling", boiler_released=boiler_released, drying=res.drying.active,
                window_open=res.window_open, own_reading=own,
            )
            load = res.drying.active or (res.drying_reason or "") in _HUMIDITY_LOAD_REASONS
            samples.append(
                season_engine.RoomSample(
                    key=cfg.key, contact=bool(cfg.window_sensors), served=served, heats=op.heats, cools=op.cools,
                    free=op.free, temperature=res.temperature,
                    heat_comfort=self.room_temperature(cfg.key, "comfort") or snapshot.params.frost_temp,
                    cool_comfort=self.cool_temperature(cfg.key, "cool_comfort"), load=load, drying=res.drying.active,
                )
            )
        self.free_run.observe(snapshot.now, samples)
        self.outdoor_hours.observe(now_ts, outdoor)
        frost = bool(self._frost_rooms)
        due = self._season_evaluated_ts is None or now_ts - self._season_evaluated_ts >= season_engine.EVALUATE_EVERY_S
        if not due and not (frost and self.season == SEASON_COOLING):
            return
        self._season_evaluated_ts = now_ts
        self._store_dirty = True  # what was measured goes into the store with the next save
        decision = season_engine.decide(
            season_engine.SeasonInputs(
                now_ts=now_ts, season=self.season, since_ts=self.season_since_ts,
                verdicts=self.free_run.verdicts(snapshot.now), outdoor_mean=self.outdoor_hours.mean(now_ts), frost=frost,
                unit_can_cool=self.unit_can_cool,
                cooling_from=float(self.config.get(CONF_COOLING_SEASON_FROM_C, DEFAULT_COOLING_SEASON_FROM_C)),
                heating_from=float(self.config.get(CONF_HEATING_SEASON_FROM_C, DEFAULT_HEATING_SEASON_FROM_C)),
                veto=float(self.config.get(CONF_COOLING_SEASON_VETO_C, DEFAULT_COOLING_SEASON_VETO_C)),
            )
        )
        if decision.changed:
            self._set_season(decision.season, decision.reason)
        elif decision.reason is not None:
            self.season_reason = decision.reason

    def _evaluate_heat_pump_unit(
        self, unit: HeatPumpUnit, snapshot: HeatingSnapshot, params: Parameters, now_ts: float
    ) -> tuple[HeatingSnapshot, HeatPumpResult, DefrostResult]:
        """One unit's run as the snapshot shows it: taken over, evaluated, in hand or not, defrosting, the state to show.

        The snapshot back has the run taken over; the unit's group keeps the tracking.
        """
        tracker = unit.tracker
        # a run found heating after a restart is no new start (review 2026-11-08)
        snapshot = replace(snapshot, heat_pump=tracker.taken_over(snapshot.heat_pump, params, now_ts))
        heat_pump_res: HeatPumpResult = heat_pump_engine.evaluate(snapshot.heat_pump, params)
        held = unit.memory.manual_until_ts is not None and unit.memory.manual_until_ts > now_ts
        if held and snapshot.heat_pump.hvac_mode != "heat":
            # During the time in hand nothing is sent: a unit somebody switched off heats no room.
            # A drying started on it would raise the target for the radiator (as on 2026-09-25).
            heat_pump_res = replace(heat_pump_res, heating_available=False)

        # --- defrost / icing -------------------------------------------------
        defrost_res, lockout_changed = tracker.defrost(
            snapshot, heat_pump_res.run_state, params, now_ts, boiler_held=self._boiler_held(now_ts)
        )
        if lockout_changed:
            self._store_dirty = True
        # a defrost shows as one, and the run goes on after it (review 2026-11-08)
        shown = tracker.run_state(snapshot.heat_pump, heat_pump_res.run_state, defrost_res, params, now_ts)
        heat_pump_res = replace(heat_pump_res, run_state=shown)
        return snapshot, heat_pump_res, defrost_res

    def _evaluate_heat_pump_group(
        self, group: HeatPumpGroup, unit: HeatPumpUnit, snapshot: HeatingSnapshot, heat_pump_res: HeatPumpResult,
        defrost_res: DefrostResult,
        params: Parameters, now_ts: float, *, served: tuple[RoomResult, ...], outdoor: float | None, cooling: bool,
        memory: ControlMemory, run_on_after_cooling: bool, measure: bool = True, heats: bool = True,
    ) -> tuple[CopResult, EconomicsResult, float | None, str | None, float | None, str | None]:
        """One group's COP, what the cost decision goes by, the choice between it and the boiler, and what it learns.

        Takes the memory and the run-on of the unit it is run by; what is kept stays in the group. Gives back the COP result,
        the economics, the estimate and what it is based on, the COP the decision went by and what that was based on.
        `measure` is False for a group the COP cannot be measured on (more than one unit on its outdoor unit, or one with
        no sensors): no settled COP, no stretch for the table, no learning run; the estimate decides.
        `heats` is False for a group none of whose units can heat: no COP to expect, nothing to compare.
        """
        # --- COP ---------------------------------------------------------------
        if measure:
            cop_res = unit.tracker.cop(
                snapshot,
                # in the cooling season, and in a fan run-on after cooling, the unit gives off no heat to measure
                replace(heat_pump_res, run_state=HEAT_PUMP_OFF) if cooling or run_on_after_cooling else heat_pump_res,
                defrost_res, params, now_ts,
                above_minimum=heat_pump_control.why_above_minimum(snapshot.heat_pump, served, memory),
            )
        else:
            cop_res = CopResult(None, None, None, None, None, 0, gate_reasons=("not_measured",))

        # --- economics: settled COP while running, else learned / prior estimate --------
        if outdoor is not None and heats:
            shipped = cop_profiles.profile(params.heat_pump_cop_profile)
            # A table learned while the outdoor unit had one indoor unit is not updated on a multi-split: it is kept, and
            # decides again once there is one unit. Meanwhile the curve and the correction decide.
            shared = sum(1 for u in self.heat_pump_units if u.group is group) > 1
            estimate, estimate_basis = (CopMap() if shared else group.cop_map).estimate(
                outdoor, params.duct_factor, shipped, correction_pct=params.heat_pump_cop_correction_pct
            )
        else:
            estimate, estimate_basis = None, None
        # Never the COP of a whole cycle, which the sensor may show (see HeatPumpTracker.cop).
        settled_cop = cop_res.value if measure and unit.tracker.cop_settled else None
        decision_cop = settled_cop if settled_cop is not None else estimate
        decision_basis = "measured" if settled_cop is not None else estimate_basis
        try:
            prices = snapshot.prices
            pump_kwh = pump_share.kwh_per_kwh(self.pump_share) if self._pump_power_w() > 0.0 else None
            if pump_kwh is not None:
                prices = replace(prices, boiler_pump_kwh_per_kwh=pump_kwh)
            econ: EconomicsResult = economics.evaluate(
                prices, decision_cop, params.break_even_margin_on, params.break_even_margin_off, group.last_cheaper
            )
            self._prices_unusable = False
        except (ValueError, ZeroDivisionError) as err:
            # A price of 0 (stored before the form refused it) must never stop the control:
            # no cost decision, while the boiler and the frost protection carry on.
            if not self._prices_unusable:
                _LOGGER.warning("thriftherm: prices cannot be used, no cost comparison until they are corrected: %s", err)
            self._prices_unusable = True
            econ = EconomicsResult(
                gas_cost_per_kwh_thermal=None,
                heat_pump_cost_per_kwh_thermal=None,
                break_even_cop=None,
                cheaper_source="unknown",
                saving_pct=None,
            )
        # a spot price moves every quarter hour: a switch it causes waits until it has held (review 14.12.2026)
        live = snapshot.prices.electricity_from is not None or snapshot.prices.gas_from is not None
        held, group.source_hold = economics.hold_source(econ.cheaper_source, group.last_cheaper, group.source_hold, now_ts, live)
        econ = replace(
            econ, cheaper_source=held, pending_source=group.source_hold.pending, pending_since_ts=group.source_hold.since_ts
        )
        if econ.cheaper_source != "unknown":
            group.last_cheaper = econ.cheaper_source

        if not measure:
            return cop_res, econ, estimate, estimate_basis, decision_cop, decision_basis
        learning_until = memory.learning_until_ts
        learning_run = learning_until is not None and learning_until > now_ts
        unit.tracker.track_efficiency(settled_cop, econ.break_even_cop, params, now_ts, learning=learning_run)

        # --- learning: COP table ---------------------------------------------------
        # Goes to the store with the next regular save: a restart loses ten minutes at most, of a sum of hours.
        interval = unit.tracker.band_interval
        if outdoor is not None and interval is not None:
            group.cop_map.add_interval(outdoor, *interval, now_ts, recheck=learning_run)
        return cop_res, econ, estimate, estimate_basis, decision_cop, decision_basis

    def _observe_meters(
        self, snapshot: HeatingSnapshot, rooms: dict[str, RoomResult], runs: list[UnitRun], now_ts: float
    ) -> None:
        """Preview "off instead of resting": what each outdoor unit's meter shows with its indoor units as the last cycle
        left them (engines/rest_or_off.GroupMeter). Only in active control: a planned rest is none."""
        if not snapshot.params.heat_pump_off_by_forecast or self.control_mode != CTRL_ACTIVE or not self.has_heat_pump:
            return
        of_unit = {run.unit.key: run for run in runs}
        for group in self.heat_pump_groups:
            if group.meter.meter is None:
                continue
            # the meter of a single indoor unit is that unit's reading, a shared one the group's
            reading = snapshot.group_power.get(group.key)
            if reading is None and group is self.heat_pump_groups[0]:
                reading = snapshot.heat_pump.plug_power
            modes: dict[str, str] = {}
            defrost = compressor = False
            for unit in self.heat_pump_units:
                if unit.group is not group:
                    continue
                run, mem = of_unit.get(unit.key), unit.memory
                modes[unit.key] = rest_or_off.OTHER
                if run is None or not run.state.available:
                    continue
                served = tuple(rooms[k] for k in run.room_keys if k in rooms)
                if run.state.hvac_mode == "off" and mem.fan_until_ts is None:
                    modes[unit.key] = rest_or_off.OFF
                elif run.state.hvac_mode == "heat" and mem.resting:
                    modes[unit.key] = rest_or_off.RESTING
                    # the outdoor unit's: on a multi-split no single indoor unit shows it (compressor_hz is None)
                    compressor = compressor or heat_pump_control.runs(run.state) or (run.state.group_compressor_hz or 0) > 0
                elif (
                    run.state.hvac_mode == "heat"
                    and mem.manual_until_ts is None and mem.running_since_ts is not None  # a run by hand is none of its own
                    and heat_pump_control.why_above_minimum(run.state, served, mem) is None
                ):
                    modes[unit.key] = rest_or_off.RUNNING
                defrost = defrost or run.defrost.suspected or (mem.defrost_until_ts or 0.0) > now_ts
            watts = None if reading is None else reading.value_or_none
            group.meter.observe(now_ts, watts, modes, defrost=defrost, compressor=compressor)

    def _rest_or_off(
        self, run: UnitRun, snapshot: HeatingSnapshot, rooms: dict[str, RoomResult], outdoor: float | None
    ) -> rest_or_off.RestOrOff | None:
        """Preview: the pause the unit's rooms promise, what a rest draws and what a start costs; None while it is off."""
        params = run.params
        if not params.heat_pump_off_by_forecast or not run.state.can_heat:
            return None
        group = run.unit.group
        units = sum(1 for u in self.heat_pump_units if u.group is group)
        resume_at = -push.START_BELOW_K if self.pushes_first else heat_pump_control.RESUME_AT_K
        # rooms nobody wants warm (away, mode off) call for no heat, as in heat_pump_control.wanted_rooms
        resting = heat_pump_control.RESTING_REASONS if self.has_heat_source else (heat_pump_control.HEAT_PUMP_COOLING_REASON,)
        outlooks = [
            rest_or_off.outlook(
                rooms[key], snapshot.rooms[key], snapshot.now, snapshot.mode, snapshot.away_return_ts, params,
                resume_at, self.cool_rates.rate(key), outdoor,
            )
            for key in run.room_keys
            if key in rooms and rooms[key].target_reason not in resting
        ]
        draw, draw_basis = rest_or_off.rest_draw(params.heat_pump_rest_draw_w, group.meter, units)
        cost, cost_basis = rest_or_off.start_cost(group.meter)
        return rest_or_off.RestOrOff(rest_or_off.pause_h(outlooks), draw, draw_basis, cost, cost_basis)

    def _rises_in_run(
        self, unit: HeatPumpUnit, snapshot: HeatingSnapshot, room_keys: list[str], now_ts: float
    ) -> dict[str, float | None]:
        """How fast each of the unit's rooms rises since its run began; nothing is known of it while the unit rests or is off."""
        mem = unit.memory
        since = None if mem.resting or mem.running_since_ts is None else mem.phase_since_ts or mem.running_since_ts
        return {k: push.rise_since(snapshot.rooms[k].temperature_history, since, now_ts) for k in room_keys if k in snapshot.rooms}

    def _decide_heat_pump_unit(
        self, unit: HeatPumpUnit, snapshot: HeatingSnapshot, rooms: dict[str, RoomResult], heat_pump_room_keys: list[str],
        params: Parameters, advice: Advice, heat_pump_res: HeatPumpResult, defrost_res: DefrostResult,
        safety_res: SafetyResult, econ: EconomicsResult, decision_cop: float | None, outdoor: float | None, now_ts: float,
        *, cooling: bool, heat_pump_mode: str, blocked: str | None, boiler_can_help: bool, may_lift: bool, boiler_held: bool,
        help_at_floor: bool, heat_pump_gone_s: float | None, starting: bool, measured: bool = True,
        forecast: rest_or_off.RestOrOff | None = None, group_power_w: float | None = None,
        compressor_shared: bool = False,
    ) -> HeatPumpCommand:
        """What one unit is to do now, cooling or heating: its command, and its memory moved on as if the command went out."""
        if cooling:
            unit_room = self.config.get(CONF_HEAT_PUMP_ROOM)
            # cooling stays with the first unit: a further one comes here only to end its heating run (no rooms to cool)
            cools = unit is self.heat_pump_units[0]
            command, unit.memory = heat_pump_cooling.decide(
                heat_pump_cooling.CoolInputs(
                    now_ts=now_ts, control_mode=heat_pump_mode, heat_pump=snapshot.heat_pump,
                    rooms=tuple(rooms[k] for k in heat_pump_room_keys if k in rooms) if cools else (), params=params,
                    floor=self.cool_floor,
                    shortfall=self._cool_shortfall, fan_stage=str(self.config.get(CONF_HEAT_PUMP_COOL_FAN_STAGE) or "auto"),
                    unit_window_open=cools and bool(unit_room in rooms and rooms[unit_room].window_open),
                    safety_state=safety_res.state, frost=bool(safety_res.frost_rooms), started_ts=self._started_ts,
                    heat_pump_gone_s=heat_pump_gone_s, season_since_ts=self.season_since_ts,
                    safety_pending=starting and safety_res.state == SAFETY_FALLBACK and bool(rooms)
                    and all(f"room:{key}" not in self._arrived for key, res in rooms.items() if res.temperature is None),
                ),
                unit.memory,
            )
        else:
            command, unit.memory = heat_pump_control.decide(
                ControlInputs(
                    now_ts=now_ts,
                    control_mode=heat_pump_mode,
                    op_mode=snapshot.mode,
                    heat_pump=snapshot.heat_pump,
                    run_state=heat_pump_res.run_state,
                    rooms=tuple(rooms[k] for k in heat_pump_room_keys if k in rooms),
                    advice_source=advice.source,
                    blocked_reason=(
                        None if blocked in (None, heat_pump_res.run_state, "mode_boiler_only", "outdoor_too_cold") else blocked
                    ),
                    safety_state=safety_res.state,
                    outdoor_c=outdoor,
                    expected_cop=decision_cop,
                    break_even_cop=econ.break_even_cop,
                    outdoor_bin=None if outdoor is None else CopMap.bin_of(outdoor),
                    # known and run in within a week: a band that says gas is measured again now and then (review 2026-11-08)
                    # where no COP is measured nothing is learned, and no run of it is begun
                    bin_learned=not measured
                    or (outdoor is not None and unit.group.cop_map.learned(outdoor, params.duct_factor, now_ts)),
                    params=params,
                    cheaper=econ.cheaper_source == SOURCE_HEAT_PUMP,
                    started_ts=self._started_ts,
                    defrosting=defrost_res.suspected,
                    # the radiators add the peak for a lagging room; without them the unit itself is set higher, or not
                    boiler_can_help=boiler_can_help,
                    may_lift=may_lift,
                    boiler_held=boiler_held,
                    help_at_floor=help_at_floor,  # "warm up slower": the boiler helps from half a degree below only
                    # without a central heat source the unit holds frost and away protection itself (review 2026-11-08)
                    has_heat_source=self.has_heat_source,
                    frost_rooms=safety_res.frost_rooms,
                    heat_pump_gone_s=heat_pump_gone_s,  # a dropout of its bridge keeps the run, as the safety bridges it
                    # also where cooling was taken back in its season: that is a change of season too
                    season_since_ts=self.season_since_ts,
                    rest_or_off=forecast,
                    push=self.pushes_first,
                    rises=self._rises_in_run(unit, snapshot, heat_pump_room_keys, now_ts) if self.pushes_first else None,
                    push_level=self._push_level(unit),
                    group_power_w=group_power_w,
                    compressor_shared=compressor_shared,
                    # every room unknown only because none has reported since the start: the unit is left as it is
                    safety_pending=starting
                    and safety_res.state == SAFETY_FALLBACK
                    and self.celsius
                    and bool(rooms)
                    and all(f"room:{key}" not in self._arrived for key, res in rooms.items() if res.temperature is None),
                ),
                unit.memory,
            )
        if command.action == "stop" and (cooling or command.reason == "season_ended"):
            # also the run of the cooling season that the heating control ends once the season is heating
            unit.run_on_after_cooling = True
        elif unit.memory.fan_until_ts is None:
            unit.run_on_after_cooling = False
        return command

    def refresh_unit_names(self) -> None:
        """The first unit and its group are called by the names the user gave them, else by the friendly name of the climate
        entity (else the entity), while there are further units: the config names the first one by its entity. With one unit
        nothing is named."""
        first = self.heat_pump_units[0]
        entity = self._entity_of(first)
        if len(self.heat_pump_units) < 2 or not entity:
            first.display_name = first.group.display_name = None
            return
        state = self.hass.states.get(entity)
        name = str(self.config.get(CONF_HEAT_PUMP_NAME) or "").strip()
        first.display_name = name or (state.name if state is not None else entity)
        first.group.display_name = str(self.config.get(CONF_HEAT_PUMP_GROUP_NAME) or "").strip() or first.display_name

    def _unit_runs(self, snapshot: HeatingSnapshot, params: Parameters) -> list[UnitRun]:
        """A run for each unit that has a reading this cycle, the first unit's first. Each is decided by the parameters of its
        group (its COP profile and correction, its least outdoor temperature); the first group's are the very ones given."""
        self.refresh_unit_names()
        runs = []
        for index, unit in enumerate(self.heat_pump_units):
            state = snapshot.heat_pump if index == 0 else snapshot.further_heat_pumps.get(unit.key)
            if state is not None:
                own = params if unit.group.cfg is None else group_parameters(params, unit.group.cfg)
                own = self._unit_params(own, unit)
                state = replace(state, can_heat=self.unit_can_heat(unit))
                runs.append(UnitRun(unit, own, state, self.control_mode if self.has_heat_pump else CTRL_OFF))
        return runs

    @staticmethod
    def _with_unit(snapshot: HeatingSnapshot, run: UnitRun, first: UnitRun) -> HeatingSnapshot:
        """The snapshot with the unit's reading as its heat pump."""
        return snapshot if run is first else replace(snapshot, heat_pump=run.state)

    @staticmethod
    def _lockout_by_group(runs: list[UnitRun]) -> None:
        """An icing or economic lockout of a unit blocks every unit of its group: they share the outdoor unit that ices up
        and the price of its heat. The reason is passed on."""
        for run in runs:
            if run.defrost.block_reason is None:
                continue
            for other in runs:
                if other.unit.group is run.unit.group and other.defrost.block_reason is None:
                    other.defrost = replace(
                        other.defrost, block_reason=run.defrost.block_reason, block_until_ts=run.defrost.block_until_ts
                    )

    def _run_of_room(self, cfg: RoomConfig, runs: list[UnitRun]) -> UnitRun:
        """The run of the unit that serves a room; the first one's for a room served by none."""
        owner = self._unit_of_room(cfg)
        return next((run for run in runs if run.unit is owner), runs[0])

    @staticmethod
    def _unit_view(snapshot: HeatingSnapshot, run: UnitRun, runs: list[UnitRun]) -> HeatingSnapshot:
        """The snapshot as one unit sees it: its own reading and its group's parameters, and every room but those another
        unit serves. With one unit the view is the snapshot itself."""
        if len(runs) == 1:
            return snapshot
        others = {key for other in runs if other is not run for key in other.room_keys}
        view = snapshot if run is runs[0] else replace(snapshot, heat_pump=run.state)
        return replace(view, params=run.params, rooms={k: s for k, s in snapshot.rooms.items() if k not in others})

    def _evaluate(self, snapshot: HeatingSnapshot) -> dict[str, Any]:
        params = snapshot.params
        now_ts = snapshot.now.timestamp()
        # In the cooling season the heating side runs as in the mode "off": frost protection only (docs/PHASE12_COOLING.md
        # §2.3). The mode chosen stays as it is and decides the cooling.
        chosen_mode = snapshot.mode
        cooling = self.cooling_season
        if cooling:
            snapshot = replace(snapshot, mode=MODE_OFF)
        snapshot = replace(snapshot, prices=self._with_efficiency(snapshot.prices, now_ts))
        snapshot = self._adopt_manual_thermostat_changes(snapshot, now_ts)
        signal_ok, self._ebus_signal_lost_since = boiler_engine.signal_with_grace(
            snapshot.boiler.signal_ok, self._ebus_signal_lost_since, now_ts
        )
        if signal_ok != snapshot.boiler.signal_ok:
            snapshot = replace(snapshot, boiler=replace(snapshot.boiler, signal_ok=signal_ok))
        if self._preheat_latch:
            snapshot = replace(
                snapshot,
                rooms={k: replace(s, preheat_latch_ts=self._preheat_latch.get(k)) for k, s in snapshot.rooms.items()},
            )
        if self.room_control_mode == CTRL_ACTIVE:
            # a setpoint a thermostat has not answered makes it silent (room.thermostat_is_silent); in Plan
            # only nothing is sent, and what was pending before says nothing. Behind Better Thermostat the
            # setpoint is answered by its valve reporting after it, not by Better Thermostat taking it at once.
            pending: dict[str, float | None] = {}
            for key, state in snapshot.rooms.items():
                mem = self.room_ctrl_memory.get(key)
                if mem is None:
                    continue
                if state.thermostat_wrapped:
                    heard = room_control.valve_heard(mem, state.thermostat_silent_s, now_ts)
                    if heard is not mem:
                        self.room_ctrl_memory[key] = mem = heard
                        self._store_dirty = True
                pending[key] = room_control.pending_since(mem, state.thermostat_wrapped)
            snapshot = replace(
                snapshot,
                rooms={k: replace(s, thermostat_pending_since_ts=pending.get(k)) for k, s in snapshot.rooms.items()},
            )
        # Every indoor unit has its run (docs/PHASE14_HEAT_PUMP_GROUPS.md): what it reads, what is decided on it, its command.
        # The first one is the one the snapshot's heat_pump holds; a unit without a reading this cycle is left out.
        self._note_unit_modes()
        runs = self._unit_runs(snapshot, params)
        snapshot = replace(snapshot, heat_pump=runs[0].state)  # with what the coordinator alone knows of it (can_heat)
        for run in runs:
            seen, run.res, run.defrost = self._evaluate_heat_pump_unit(
                run.unit, self._with_unit(snapshot, run, runs[0]), run.params, now_ts
            )
            run.state = seen.heat_pump
        self._lockout_by_group(runs)
        first = runs[0]
        snapshot = replace(snapshot, heat_pump=first.state)
        if len(runs) > 1:
            snapshot = replace(snapshot, further_heat_pumps={run.unit.key: run.state for run in runs[1:]})
        heat_pump_res, defrost_res = first.res, first.defrost
        for cfg in self.builder.rooms:  # each served room to the unit that serves it
            if cfg.served_by_heat_pump:
                self._run_of_room(cfg, runs).room_keys.append(cfg.key)
        # a room served by none is judged by the first unit's heat, as ever
        room_run = {cfg.key: self._run_of_room(cfg, runs) for cfg in self.builder.rooms}
        # the rooms of a unit that cannot heat are heated as if it were not there
        cold = {key for run in runs if not run.state.can_heat for key in run.room_keys}
        if cold:
            snapshot = replace(snapshot, rooms={
                key: replace(s, config=replace(s.config, unit_cannot_heat=True)) if key in cold else s
                for key, s in snapshot.rooms.items()
            })

        outdoor = snapshot.outdoor_temp.value_or_none
        if outdoor is not None:
            self._last_outdoor = (outdoor, now_ts)
        elif self._last_outdoor is not None and now_ts - self._last_outdoor[1] < OUTDOOR_FALLBACK_MAX_AGE_S:
            # neither sensor nor weather service: the weather does not jump, so the last
            # known value beats guessing, and after six hours the curve falls back to its middle
            outdoor = self._last_outdoor[0]
        for run in runs:
            outdoor_for_limit = outdoor if outdoor is not None else run.state.outdoor_temp
            run.possible = (
                self.has_heat_pump
                and run.res.heating_available
                and run.defrost.block_reason is None
                and snapshot.mode not in (MODE_OFF, MODE_BOILER_ONLY)
                # only a heat pump that really acts dries the bathroom: while it plans, the raised
                # target went to the radiator (measured 2026-09-25: 2 hours of gas at 22 °C)
                and self.control_mode == CTRL_ACTIVE
                and outdoor_for_limit is not None
                and outdoor_for_limit >= run.params.heat_pump_min_outdoor_temp
            )
        snapshot = replace(
            snapshot,
            rooms={
                key: self._while_exercised(
                    self._with_preheat_rate(
                        state, snapshot.mode, room_run[key].possible, outdoor, room_run[key].unit.group.last_cheaper
                    )
                )
                for key, state in snapshot.rooms.items()
            },
        )
        rooms: dict[str, RoomResult] = {
            key: room_engine.evaluate_room(
                state,
                snapshot.now,
                snapshot.mode,
                params,
                snapshot.away_return_ts,
                heat_pump_heat_possible=room_run[key].possible,
                heat_pump_cooling=room_run[key].res.run_state == HEAT_PUMP_COOLING_USER,
                cooling_season=cooling,
                frost=key in self._frost_rooms,  # last cycle's list: it is heated to where it leaves it
            )
            for key, state in snapshot.rooms.items()
        }
        rooms, self._preheat_began = room_engine.preheat_began(
            rooms, self._preheat_latch, self._preheat_began, now_ts,
            {key: state.temperature_history for key, state in snapshot.rooms.items()},
        )
        self._preheat_latch = {key: res.preheat_for_ts for key, res in rooms.items() if res.preheat_for_ts is not None}
        if self.cooling_allowed:
            rooms = self._with_cooling_targets(snapshot, rooms, chosen_mode, cooling, now_ts)
        for key, res in rooms.items():
            self.drying_states[key] = res.drying
            was = self._last_drying.get(key, False)
            if res.drying.active != was:
                _LOGGER.info("thriftherm bathroom drying %s: %s (%s)", key, "started" if res.drying.active else "ended", res.drying_reason)
                self._last_drying[key] = res.drying.active

        if self.has_boiler:
            waits_for_water = not self.boiler_entities and snapshot.boiler.state_number in self.boiler_profile.water_wait_states
            self._note_boiler_signs(snapshot.boiler.flow_temp.value_or_none, waits_for_water, now_ts)
        no_new_release = boiler_engine.no_new_release(self.boiler_fault, now_ts)
        boiler_held = self._boiler_held(now_ts)
        starting = now_ts - self._started_ts < ROOM_DATA_GRACE_S
        if starting:
            self._arrived |= safety.arrivals(snapshot, rooms)
        for run in runs:
            gone = run.state.configured and not run.state.available
            run.unit.gone_since = (run.unit.gone_since or now_ts) if gone else None
            run.gone_s = None if run.unit.gone_since is None else now_ts - run.unit.gone_since
        heat_pump_gone_s = first.gone_s
        # a room sensor out for a moment is no fault yet (safety.SENSOR_BLIP_S): the valve's reading stands in quietly
        self._sensor_out_since, brief = safety.outages(self._sensor_out_since, snapshot, now_ts)
        safety_res: SafetyResult = safety.evaluate(
            snapshot, rooms, self._frost_rooms, boiler_overheated=boiler_engine.overheated(self.boiler_fault, now_ts),
            celsius=self.celsius,
            # inputs that have not arrived after a start are no fault yet; the boiler waits for them as long
            arrived=frozenset(self._arrived) if starting else None,
            heat_pump_gone_s=heat_pump_gone_s,
            brief=brief,
            further_gone_s={run.unit.key: run.gone_s for run in runs[1:]},
            # a further outdoor unit's meter is named after its first indoor unit
            meter_units={run.unit.group.key: run.unit.key for run in reversed(runs[1:])},
        )
        self._frost_rooms = safety_res.frost_rooms
        boiler_res: BoilerResult = boiler_engine.evaluate(snapshot.boiler, snapshot.prices)

        # --- COP, economics, learning: COP table (see _evaluate_heat_pump_group) -----------------------
        # once for each group, whatever its units: the choice between it and the boiler is the group's. The COP is measured
        # where it has but one unit on its outdoor unit, and that one has the sensors for it (_measurable).
        heat_pump_room_keys = first.room_keys
        for group in self.heat_pump_groups:
            members = [run for run in runs if run.unit.group is group]
            if not members:
                continue
            lead = members[0]
            alone = sum(1 for u in self.heat_pump_units if u.group is group) == 1
            heats = any(run.state.can_heat for run in members)
            measured = alone and heats and self._measurable(lead.unit)
            made = self._evaluate_heat_pump_group(
                group, lead.unit, self._with_unit(snapshot, lead, first), lead.res, lead.defrost, lead.params, now_ts,
                served=tuple(rooms[k] for k in lead.room_keys if k in rooms), outdoor=outdoor, cooling=cooling,
                memory=lead.unit.memory, run_on_after_cooling=lead.unit.run_on_after_cooling, measure=measured, heats=heats,
            )
            for run in members:
                run.measured = measured
                run.cop, run.econ, run.estimate, run.estimate_basis, run.decision_cop, run.decision_basis = made
        cop_res, econ, estimate, estimate_basis, decision_cop, decision_basis = (
            first.cop, first.econ, first.estimate, first.estimate_basis, first.decision_cop, first.decision_basis
        )

        # --- boiler calls: hysteresis, stalled rooms, end of the comfort window ------------
        call_states: dict[str, str] = {}
        # A served room the boiler helps calls from two tenths below: the heat pump control's word of the last cycle,
        # a minute old at most. Called only at 0.3 K below, the boiler stood idle while it was said to help. A help
        # on record from before the option or the mode changed counts no more.
        boiler_can_help, may_lift, help_at_floor = self.shortfall(snapshot.mode)
        boiler_can_help = boiler_can_help and not boiler_held  # no peak to promise from a boiler held back
        # the rooms of each unit whose control said the boiler helps, united
        helped = {k for run in runs if run.unit.memory.boiler_helps and boiler_can_help for k in run.room_keys}
        for key, res in rooms.items():
            before = self.call_memory.get(key, heat_call.CallMemory())
            up = boiler_load.heating_up(
                key in self._heating_up, before.target, res, params.call_off_k,
                steady_s=None if before.target_since_ts is None else now_ts - before.target_since_ts,
            )
            self._heating_up = (self._heating_up | {key}) if up else (self._heating_up - {key})
            state, memory = heat_call.update(
                res, self.call_memory.get(key, heat_call.CallMemory()), now_ts, res.comfort_end_ts, helping=key in helped,
                call_on_k=params.call_on_k, call_off_k=params.call_off_k,
            )
            if memory != self.call_memory.get(key):
                self._store_dirty = True
            self.call_memory[key] = memory
            call_states[key] = state
        rooms = {
            key: replace(
                res, boiler_call=call_states[key], stalled_target=self.call_memory[key].stalled_target,
                last_call=self.call_memory[key].last,
                calling_s=now_ts - since if (since := self.call_memory[key].since_ts) is not None else None,
                heating_up=key in self._heating_up,
                target_steady_s=None if (stood := self.call_memory[key].target_since_ts) is None else now_ts - stood,
            )
            for key, res in rooms.items()
        }
        heat_pump_mode = self.control_mode if self.has_heat_pump else CTRL_OFF
        # while the heat pump only plans and the boiler really heats, its cost edge decides nothing
        heat_pump_acts = heat_pump_mode == CTRL_ACTIVE or self.boiler_control_mode != CTRL_ACTIVE
        # Cooling stays with the first unit: in the cooling season the others are run as in the mode "off" (no command)
        # A heating run of ours on one of them, or its fan run-on, is ended by the change of season first (as for the first).
        ending = {
            id(run) for run in runs[1:]
            if cooling and heat_pump_mode != CTRL_OFF and (
                run.unit.memory.fan_until_ts is not None
                or (run.unit.memory.last_hvac_mode == "heat" and run.state.hvac_mode == "heat")
            )
        }
        for run in runs[1:]:
            run.mode = CTRL_OFF if cooling else heat_pump_mode

        # --- advice, for each unit on its own view: its rooms and the rooms of the radiators, its group's economics -----
        boiler_calls = frozenset(k for k, state in call_states.items() if state == heat_call.CALL_CALLING)

        def advise(run: UnitRun, res: HeatPumpResult) -> Advice:
            view = self._unit_view(snapshot, run, runs)
            return advisor.advise(
                view,
                rooms if len(runs) == 1 else {k: r for k, r in rooms.items() if k in view.rooms},
                run.econ,
                run.cop,
                res,
                boiler_res,
                safety_res,
                heat_pump_block_reason=run.defrost.block_reason,
                decision_cop=run.decision_cop,
                decision_cop_basis=run.decision_basis,
                boiler_calls=boiler_calls,
                heat_pump_acts=heat_pump_acts,
            )

        for run in runs:
            run.advice = advise(run, run.res)

        # --- midea control (phase 7): shadow or active --------------------------------------
        self._observe_meters(snapshot, rooms, runs, now_ts)
        for run in runs:
            run.blocked = run.advice.blocked.get("midea")
            run.rest_or_off = self._rest_or_off(run, snapshot, rooms, outdoor)
            run.command = self._decide_heat_pump_unit(
                run.unit, self._unit_view(snapshot, run, runs), rooms, run.room_keys, run.params, run.advice, run.res,
                run.defrost, safety_res, run.econ, run.decision_cop, outdoor, now_ts,
                cooling=cooling and (run is first or id(run) in ending),
                heat_pump_mode=heat_pump_mode if id(run) in ending else run.mode, blocked=run.blocked, boiler_can_help=boiler_can_help, may_lift=may_lift,
                boiler_held=boiler_held, help_at_floor=help_at_floor, heat_pump_gone_s=run.gone_s, starting=starting,
                # no learning run where nothing can be measured, the first unit included
                measured=run.measured and self._has_sensors(run.unit, run.params), forecast=run.rest_or_off,
                group_power_w=self._group_watts(run.unit.group, snapshot),
                compressor_shared=any(
                    other is not run and other.unit.group is run.unit.group and other.mode == CTRL_ACTIVE
                    and other.unit.memory.running_since_ts is not None and not other.unit.memory.resting for other in runs
                ),
            )
            if run.command.starts_soon and not run.res.heating_available:
                # its own fan run-on, in fan only: said not to be ready, it gave its rooms to the boiler for those minutes
                run.advice = advise(run, replace(run.res, heating_available=True))
            if self.plan_log.heat_pump(
                run.command, now_ts, self.control_mode == CTRL_ACTIVE, None if run is first else run.unit.key
            ):
                self._store_dirty = True
            if run.command.plan == HEAT_PUMP_PLAN_HEAT and heat_pump_acts and not run.unit.memory.resting:
                # resting at the floor no room needs heat, as it says (review 2026-10-30: "runs through, setpoint 17 °C")
                run.advice = _runs_through(run.advice, run.command.target_temp)
            elif run.command.reason == "off_long_pause" and heat_pump_acts:
                run.advice = _instead_of_no_demand(run.advice, reason("off_long_pause", hours=run.rest_or_off.pause_h))
            elif run.command.reason == "gas_cheaper" and heat_pump_acts:
                # Seen 2026-10-31: "no room needs heat" with the bathroom at 19.9/20, the unit stopped (now: resting)
                # for gas cheaper
                run.advice = _instead_of_no_demand(run.advice, reason("heat_pump_gas_cheaper"))
        command = first.command
        # the advice of the installation: the units' own, merged (the very one with a single unit)
        advice: Advice = advisor.merge([(run.name, run.group_name, run.advice) for run in runs])

        # --- learning guard: never learn while setpoints move or special modes run ---------------
        changed = [key for key, res in rooms.items() if self._last_targets.get(key) != res.target]
        if changed:
            # rooms seen for the first time (after a start) changed nothing a user did
            moved = tuple(key for key in changed if key in self._last_targets)
            for key in changed:
                self._last_targets[key] = rooms[key].target
            self._last_target_change_ts = now_ts
            self._last_target_change_rooms = moved
        learning_blocked: list[str] = []
        # The heat pump's own faults (switched-off plug, no heat pump at all) say nothing about
        # the boiler: measured 2026-09-26, "midea_unavailable" alone paused the learning for 31 h.
        boiler_issues = [i for i in safety_res.issues if not i.startswith(HEAT_PUMP_ISSUE_PREFIX)]
        if safety_res.state == SAFETY_FALLBACK or (safety_res.state != SAFETY_OK and boiler_issues):
            learning_blocked.append(f"safety_{safety_res.state}")
        elif brief:
            learning_blocked.append(f"safety_{SAFETY_DEGRADED}")  # a sensor blip is no message yet, but no lesson either
        settling = now_ts - self._last_target_change_ts < SETPOINT_SETTLE_S
        if settling:
            learning_blocked.append("setpoint_recently_changed")
        if cooling:
            learning_blocked.append("cooling_season")
        if outdoor is None and self.has_boiler:
            # no outdoor temperature, and the last known one has run out: a step of the curve would be put at a
            # temperature there never was (review of the curve learning 2026-11-12, finding 6)
            learning_blocked.append("outdoor_temperature_unknown")
        if any(r.boost_active for r in rooms.values()):
            learning_blocked.append("quick_heat_up")
        if any(r.drying.active for r in rooms.values()):
            learning_blocked.append("drying_mode")
        if self.boiler_control_mode != CTRL_ACTIVE:
            # while only planning, the front knob sets the flow: the offset changes nothing
            learning_blocked.append("boiler_control_not_active")
        reported = None if self.boiler_entities else self.boiler_profile.reported_mode(boiler_res.state_number)
        if no_new_release or reported == BOILER_REPORTS_FAULT:
            learning_blocked.append("boiler_fault")  # a flow of 100 °C and a room that stays cold say nothing about the curve
        # the balancing run, one step with this cycle's rooms (engines/balancing_run.py): it pauses the learning, may send
        # its flow and keep every valve fully open, and ends with a result taken into the lines below
        run_result = None
        run_out = balancing_run.Out()
        if self.balancing.phase != balancing_run.IDLE:
            self.balancing, run_out = balancing_run.step(self.balancing, self._balancing_inputs(now_ts, rooms))
            run_result = run_out.result
        if run_out.learning_paused:
            learning_blocked.append("balancing_run")
        learning_allowed = not learning_blocked
        # For an hour after hot water the circuit's spread says nothing, and the boiler control
        # holds the spread back itself for that long. What the rooms show stays evidence: with
        # the whole learning switched off for that hour, a combi boiler with its hourly keep-warm,
        # or a household that taps hot water more often than that, never learned.
        seen = self.boiler_memory.hot_water_seen_ts
        hot_water_recent = seen is not None and now_ts - seen < boiler_control.HOT_WATER_HOLDOFF_S

        # --- boiler control: observe only or active ----------------------------------------------
        # Right after a start, a heat pump whose run is kept while its entity is not loaded yet
        # counts as data still missing, like a room sensor that has not reported: the advice would
        # name the boiler for the rooms the unit serves, and the boiler would hold that for its
        # minimum time in state once the unit is back (review 2026-10-14). The same for a dropout of
        # its bridge at any time, whose run is kept as well (review 2026-11-08).
        # (each unit on its own, then united: one unit's run that is away says nothing of another's)
        pending_runs = [
            run for run in runs if run.res.run_state == HEAT_PUMP_UNAVAILABLE and run.unit.memory.running_since_ts is not None
        ]
        heat_pump_pending = bool(pending_runs)
        pending_in_dropout = any(run.gone_s is not None and run.gone_s <= HEAT_PUMP_DROPOUT_S for run in pending_runs)
        # After a failed call a start is held back for 2, 4, 8 ... minutes (see _async_update_data)
        # and planned again every cycle: counted as heating, it kept the boiler blocked for the
        # whole wait while nothing heated the rooms the unit serves. It counts once a call went through.
        for run in runs:
            run.start_failing = run.mode == CTRL_ACTIVE and run.command.action == "start" and run.unit.call_failures > 0
        left_to_unit = frozenset().union(*(
            self.left_to_heat_pump(
                run.room_keys,
                run.econ.cheaper_source == SOURCE_HEAT_PUMP,
                run.blocked is None and run.command.plan == HEAT_PUMP_PLAN_HEAT and heat_pump_acts and not run.start_failing,
                bool(safety_res.frost_rooms),
            )
            for run in runs
        ))
        # ... and those a unit pushing first heats, whose radiators stay shut as well
        shut_for_unit = frozenset().union(*(self.left_to_pushed(run, bool(safety_res.frost_rooms)) for run in runs))
        left_to_unit |= shut_for_unit
        # how far each room's valves may open: "fully open" for the room that drives the flow (engines/flow_driver.py)
        openings_now = self._valve_openings()
        hot_water_before = self.boiler_memory.hot_water
        hot_water_due = None if self.boiler_entities else hot_water.due(
            hot_water_before, dt_util.as_local(snapshot.now), params.boiler_legionella_day, params.boiler_legionella_time
        )
        boiler_cmd, self.boiler_memory = boiler_control.decide(
            BoilerInputs(
                now_ts=now_ts,
                day_start_ts=dt_util.start_of_local_day(dt_util.as_local(snapshot.now)).timestamp(),
                control_mode=self.boiler_control_mode,
                op_mode=snapshot.mode,
                safety_state=safety_res.state,
                boiler_available=boiler_res.available,
                room_data_pending=(
                    now_ts - self._started_ts < ROOM_DATA_GRACE_S
                    and (heat_pump_pending or any(r.temperature is None for r in rooms.values()))
                )
                or pending_in_dropout,
                rooms=tuple(
                    replace(
                        replace(res, boiler_call=heat_call.CALL_IDLE) if key in left_to_unit
                        # limited by the flow a while ago: its slow rise says nothing about the flow yet (boiler_load.counts)
                        else replace(res, valve_limited_s=round(max(now_ts - self._valve_limited_ts[key], 0.0), 1))
                        if key in self._valve_limited_ts else res,
                        valve_opening_pct=openings_now.get(key),
                    )
                    for key, res in rooms.items()
                ),
                frost_rooms=safety_res.frost_rooms,
                # each unit's advice by what it will do; one that does not deliver brings the boiler in for its rooms, and
                # another that does is not stopped by it
                advice_source=advisor.merge_sources([
                    advisor.boiler_source(
                        run.advice.source, run.command.plan, run.mode, self.boiler_control_mode,
                        run.command.delivers and not run.start_failing, run.command.starts_soon,
                    )
                    for run in runs
                ]),
                outdoor_c=outdoor,
                params=params,
                flow_c=snapshot.boiler.flow_temp.value_or_none,
                return_c=snapshot.boiler.return_temp.value_or_none,
                gas_power_w=boiler_res.gas_power_w,
                # the status codes are those of an ebusd profile; a boiler addressed through entities has none
                reported_mode=None if self.boiler_entities else self.boiler_profile.reported_mode(boiler_res.state_number),
                status_known=not self.boiler_entities and boiler_res.state_number is not None,
                # The coarsest burner sign, for installations with neither a gas meter nor a status
                # code; the learning ranks the three itself (boiler_learning.flame). The boiler's own
                # flame sign (OpenTherm) where there is one, else the pump state.
                burner_heating=(
                    snapshot.boiler.flame if snapshot.boiler.flame is not None else snapshot.boiler.pump_state == "on"
                )
                and not bool(boiler_res.hwc_active),
                hot_water_active=bool(boiler_res.hwc_active),
                hot_water_sign={"on": True, "off": False}.get(snapshot.boiler.hwc_mode or ""),
                heating_pump_on=(
                    snapshot.boiler.pump_running
                    if snapshot.boiler.pump_running is not None
                    else None if snapshot.boiler.pump_state is None else snapshot.boiler.pump_state == PUMP_STATE_ON
                ),
                learning_allowed=learning_allowed,
                forced_flow_c=run_out.flow_c,
                free_valves=not run_out.valves_limited,
                no_new_release=no_new_release,
                heating_along=self._heating_along,
                hot_water_ours=not self.boiler_entities,
                hot_water_due_ts=hot_water_due,
                hot_water_schedule_on=None if self.boiler_entities else snapshot.boiler.hot_water_schedule_on,
                cylinder_c=None if self.boiler_entities else snapshot.boiler.cylinder_temp.value_or_none,
            ),
            self.boiler_memory,
        )
        # a run started, got hot or ended: saved at once, or a restart would lose or repeat it (peak and last cycle can wait)
        unhurried = {"peak_c": None, "seen_ts": None}
        if replace(hot_water_before, **unhurried) != replace(self.boiler_memory.hot_water, **unhurried):
            self._store_dirty = True
        if hot_water_recent and boiler_cmd.learning_phase == boiler_learning.PHASE_PAUSED:
            learning_blocked.append("hot_water_recent")  # shown as what the paused learning waits for
        if run_result is not None and self.has_boiler:
            # what the run found: the critical room's line, the others capped at it (balancing_run.apply_result)
            cls = self.boiler_memory.class_in_use or boiler_load.CLASS_MAJORITY
            setter = getattr((self.data or {}).get("boiler_command"), "flow_set_by", None) or boiler_cmd.flow_set_by
            if setter is None and self.balancing_rooms():
                # nothing set the flow at the end: the room with the highest line among those taking part
                setter = max(self.balancing_rooms(), key=lambda k: correction(self.boiler_memory, outdoor, boiler_load.room_cell(cls, k)))
            self.boiler_memory = balancing_run.apply_result(self.boiler_memory, run_result, boiler_cmd.curve_flow, cls, setter)
            _LOGGER.info("thriftherm balancing run found %s", run_result)
            self._store_dirty = True
        self.plan_log.boiler(boiler_cmd, now_ts, self.boiler_control_mode == CTRL_ACTIVE)
        self._count_gas(snapshot, boiler_res, now_ts, boiler_cmd.warm_start)
        self._count_pump(snapshot, now_ts)
        self._watch_return(snapshot, boiler_cmd, now_ts)
        if self.has_boiler:
            flow_c, return_c = snapshot.boiler.flow_temp.value_or_none, snapshot.boiler.return_temp.value_or_none
            self.load_log.append([
                round(now_ts), outdoor, flow_c, return_c,
                None if flow_c is None or return_c is None else round(flow_c - return_c, 2),
                boiler_cmd.calling_rooms, boiler_cmd.rooms_total, round(boiler_cmd.burner_share, 3),
                boiler_cmd.offset_k,
                # target minus actual per room, in the order of the configured rooms
                [None if res.temperature is None else round(res.target - res.temperature, 2) for res in rooms.values()],
            ])

        # --- heat along: while the boiler runs anyway, more open radiators mean fewer starts ---
        self._own_targets = {key: res.target for key, res in rooms.items()}  # what a valve handed back gets (§7)
        sent_rooms = rooms
        if boiler_cmd.plan == BOILER_PLAN_HEAT:
            comfort = {
                key: state.config.comfort_temp if state.schedule_next_temp is None else state.schedule_next_temp
                for key, state in snapshot.rooms.items()
            }
            joining = {key: res for key, res in rooms.items() if key not in left_to_unit}
            sent_rooms = {**rooms, **heat_call.join(joining, call_states, comfort, now_ts)}
        # a room its unit heats keeps its own target, only its radiator gets less
        thermostat_rooms = {
            k: replace(r, target=r.target - push.RADIATOR_BELOW_K) if k in shut_for_unit else r for k, r in sent_rooms.items()
        }

        # No valve exercise begins in a room whose window is open or that calls, nor while the boiler heats: its "shut"
        # would close a radiator the boiler heats for (concept §5.6; final review 2026-11-15 #6).
        heating = boiler_cmd.plan == BOILER_PLAN_HEAT
        self._no_exercise = {
            k for k, r in rooms.items() if heating or r.window_open or call_states.get(k) == heat_call.CALL_CALLING
        }

        # --- room control via the room thermostats ----------------------------------------------
        room_commands: dict[str, RoomCommand] = {}
        self._valve_corrected, self._valve_steps, self._exercise_begun = {}, {}, False
        for cfg in self.builder.rooms:
            state = snapshot.rooms.get(cfg.key)
            res = thermostat_rooms.get(cfg.key)
            if state is None or res is None:
                continue
            before = self._room_memory(cfg.key, cfg.climate_entity)
            self._room_memory_before[cfg.key] = before
            # the lead (heat_call.lead_k): while the boiler runs for the room, its thermostat should not throttle early
            own = rooms.get(cfg.key)
            ours = self.boiler_control_mode == CTRL_ACTIVE
            # the boiler waits for its data (restart, ebusd gap): the lead the thermostat has is held, not sent anew
            waiting = (
                ours and boiler_cmd.plan == BOILER_PLAN_HANDS_OFF
                and set(boiler_cmd.blockers) <= {"waiting_for_room_data", "boiler_data_unavailable"}
            )
            # a room on its own controller keeps the target at its valves: their own control is the net (§3.4)
            lead = 0.0 if own is None or cfg.valve_opening else heat_call.lead_k(
                call_states.get(cfg.key, heat_call.CALL_IDLE), res, own, cfg.lead_k,
                # Only while the boiler is ours to run: in "observe only" it goes by its own knob (review 2026-11-13)
                boiler_cmd.plan == BOILER_PLAN_HEAT and ours, cfg.key in left_to_unit,
                leading=before.sent_extra_k - before.sent_correction_k > 0.0,
                held_k=before.sent_extra_k - before.sent_correction_k if waiting else None,
            )
            if cfg.direct and not cfg.valve_opening:
                # one rule for a valve driven directly (review 2026-11-15 §3.4): wanting heat, safely above where it
                # shuts; else the target. The lead of a room thermostat is no number of its own here.
                # Only where a call starts a burner Thriftherm runs (decided 15.11.): with district heating, no central heat
                # source or a boiler only observed, the valve is the one thing that controls the room. It gets the target
                # and controls by the room's reading by itself, as behind Better Thermostat.
                wants = self.has_boiler and ours and cfg.key not in shut_for_unit and (
                    call_states.get(cfg.key) == heat_call.CALL_CALLING or (own is not None and res.target > own.target)
                    # heating along in the setback up to its own target (decided 16.11.): open until the target
                    or res.target_reason in heat_call.JOINED_REASONS
                )
                # a room the boiler helps calls until the target (heat_call: HELP_ON_K .. 0.0)
                end_above = 0.0 if cfg.key in helped else -params.call_off_k
                lead = direct_margin(self.hass, cfg, wants, end_above, state.thermostat_step or 0.5)
            elif cfg.climate_entity and self.has_boiler and ours and cfg.key not in shut_for_unit and call_states.get(cfg.key) == heat_call.CALL_CALLING:
                # A valve opens only its hysteresis below its setpoint: while the room calls, the larger of it and the lead
                # on top, not both (2026-11-15). 0 for Better or Versatile Thermostat, whose device has no such entity.
                lead = valve_plan.on_top_while_calling(lead, valve_view(self.hass, cfg.climate_entity).hysteresis_k)
            # not learned while the window is open: cold air at the room sensor (review 2026-11-15)
            correction = self._valve_correction(cfg, res.target, snapshot.now) if cfg.direct and not res.window_open else 0.0
            hold, hold_reason = None, "window_open_frost"
            # no Better Thermostat to shut its valves while the window is open (§5.1): off, or the frost limit
            # A room on the frost list is heated whatever its window says (half an hour after it opened, or a contact
            # stuck on "open"): the boiler is released for it, so its valve must take the heat. Off or at the frost
            # limit it stayed below where it leaves the list, with the boiler released for good (audit 2026-12).
            in_frost = cfg.key in safety_res.frost_rooms
            window_off = (
                cfg.direct and bool(res.window_open) and not in_frost and params.window_valve_off and self._valves_go_off(cfg)
            )
            hvac_mode = state.trv_hvac_mode
            if cfg.direct and not window_off and hvac_mode == "off":
                valve_memory = self.valve_ctrl_memory.get(cfg.valve_entities[0])
                if valve_memory is not None and valve_memory.off_by_window:
                    hvac_mode = "heat"  # its own off of the window: switched on again this cycle (engines/valve_plan.py)
            if cfg.direct and res.window_open and not window_off:
                hold = params.frost_temp + (safety.FROST_HYSTERESIS_K + room_engine.FROST_TARGET_ABOVE_K if in_frost else 0.0)
            elif cfg.direct and not res.window_open and (step := self._valve_exercise(cfg, state, snapshot.now)) is not None:
                # moved, so that it does not stick (§5.6): the ends of its range
                low, high = state.thermostat_min_temp or 5.0, state.thermostat_max_temp or 30.0
                hold, hold_reason = (high if step == "open" else low), "valve_exercise"
            room_cmd, self.room_ctrl_memory[cfg.key] = room_control.decide(
                cfg.key,
                self.room_control_mode,
                res,
                bool(cfg.climate_entity),
                hvac_mode,
                state.trv_target_temp,
                now_ts,
                before,
                state.thermostat_own_target,
                min_temp=state.thermostat_min_temp,
                max_temp=state.thermostat_max_temp,
                step=state.thermostat_step,
                wrapped=state.thermostat_wrapped,
                held_by_hand=cooling and self._heated_by_hand(cfg.key),
                lead_k=lead,
                own_c=None if own is None else own.target,
                hold_c=hold,
                correction_k=correction,
                hold_reason=hold_reason,
            )
            if window_off:
                # the valves are switched off by their plans (engines/valve_plan.py): no setpoint meanwhile
                room_cmd = RoomCommand(cfg.key, ROOM_PLAN_HOLD, None, False, "window_open_off", state.trv_target_temp)
                self.room_ctrl_memory[cfg.key] = before
            after = self.room_ctrl_memory[cfg.key]
            if after.thermostat != cfg.climate_entity:
                self.room_ctrl_memory[cfg.key] = after = replace(after, thermostat=cfg.climate_entity)
            if (after.last_sent_target, after.sent_extra_k, after.sent_correction_k) != (
                before.last_sent_target, before.sent_extra_k, before.sent_correction_k
            ):
                # A sent setpoint must survive a restart at once: measured 2026-09-26, the store
                # still held 21.0 while the thermostat had 21.5 from us, and the restart took it
                # for a change by hand (a two-hour override).
                self._store_dirty = True
            room_commands[cfg.key] = room_cmd
            plan = (room_cmd.plan, room_cmd.target)
            if plan != self._last_room_plans.get(cfg.key) and room_cmd.plan == "set":
                _LOGGER.info(
                    "thriftherm room %s %s: %.1f °C (%s)",
                    cfg.key,
                    "command" if self.room_control_mode == CTRL_ACTIVE else "plan (not sent)",
                    room_cmd.target,
                    room_cmd.reason,
                )
            self._last_room_plans[cfg.key] = plan

        # rooms that want heat now, for way d: they call, or heat along (heat_call.join)
        opening_rooms = {r.key for r in self.builder.rooms if r.valve_opening}
        wanting = {
            k for k, r in rooms.items()
            if k not in shut_for_unit and (
                call_states.get(k) == heat_call.CALL_CALLING or (k in sent_rooms and sent_rooms[k].target > r.target)
                or (k in sent_rooms and sent_rooms[k].target_reason in heat_call.JOINED_REASONS)
                # on its own controller a valve says idle because of our small opening (TRVZB: unreliable): no lock-out
                or (call_states.get(k) == heat_call.CALL_THERMOSTAT_IDLE and k in opening_rooms))
        }
        windows_open = {k for k, r in rooms.items() if r.window_open}
        # off where every valve of the room offers it; one that heats only gets the frost limit (final review #1)
        # never a room on the frost list: the boiler is released for it, its valve takes the heat (audit 2026-12)
        aired = windows_open - set(safety_res.frost_rooms)
        windows_off = {r.key for r in self.builder.rooms if r.key in aired and params.window_valve_off and self._valves_go_off(r)}
        # heating along, not calling: a valve with an opening limit opens in part (valve_plan.join_opening)
        joined = {
            k: to for k, r in sent_rooms.items()
            if k in rooms and k not in shut_for_unit and call_states.get(k) != heat_call.CALL_CALLING
            and (to := heat_call.heats_along_to(r, rooms[k])) is not None
        }
        # calling, but another room sets a flow higher than this one needs: the same limit, by the share of its
        # radiator's output it needs (valve_plan.flow_share). Only by a flow Thriftherm sends itself.
        by_flow: dict[str, tuple[float, float]] = {}
        if boiler_cmd.plan == BOILER_PLAN_HEAT and self.boiler_control_mode == CTRL_ACTIVE and boiler_cmd.room_flows:
            by_flow = {
                k: (boiler_cmd.room_flows[k], boiler_cmd.flow_for_rooms) for k in boiler_cmd.throttle_rooms
                if k in boiler_cmd.room_flows and boiler_cmd.flow_for_rooms is not None and k not in joined
                and k not in left_to_unit and call_states.get(k) == heat_call.CALL_CALLING
            }
        valve_plans = self._plan_valves(
            snapshot, room_commands,
            {k: thermostat_rooms[k].target if k in shut_for_unit else r.target for k, r in rooms.items()}, wanting, windows_off, windows_open,
            joined, by_flow,
        )
        self._heating_along = tuple(sorted((k, self._opening_along(k)) for k in joined))
        valves_by_flow = {k: pct for k in sorted(by_flow) if (pct := self._opening_along(k)) < 100.0}
        self._valve_limited_ts = {
            **{k: ts for k, ts in self._valve_limited_ts.items() if now_ts - ts < boiler_load.LAG_MIN_CALL_S},
            **dict.fromkeys(valves_by_flow, now_ts),
        }
        # what came of the opening teaches the next one: fallen behind its limited valve, more; gone on past its target
        # after a call that ended limited, less
        for cfg in self.builder.rooms:
            if not cfg.direct or cfg.valve_opening or (res := rooms.get(cfg.key)) is None:
                continue
            was = self.flow_throttle.get(cfg.key, flow_throttle.Throttle())
            sent = sent_rooms.get(cfg.key)
            now_is = flow_throttle.follow(
                was, calling=call_states.get(cfg.key) == heat_call.CALL_CALLING, limited=cfg.key in valves_by_flow,
                behind=cfg.key in boiler_cmd.throttle_behind,
                target=res.target, room_c=res.temperature, now_ts=now_ts,
                disturbed=cfg.key in joined or cfg.key in shut_for_unit or cfg.key in windows_open or (sent is not None and sent.target > res.target),
            )
            if now_is != was:
                self.flow_throttle[cfg.key] = now_is
                self._store_dirty = self._store_dirty or now_is.adjust_pct != was.adjust_pct

        # --- learning: heat-up rates (heating = a source that reaches the room is on) ----
        # Another room's call heats nothing here: a radiator gets the boiler's heat only where it may open,
        # and the unit reaches only the rooms it serves. The sun warming the living room while the unit
        # heated the bathroom and the boiler was blocked was learned as its heat-up rate, and its real
        # cool-downs were cut off. The boiler's plan already holds the mode and a unit that cannot deliver;
        # with the boiler on its own knob (control off, hands off) the advice is the best guess.
        if boiler_cmd.plan in (BOILER_PLAN_HEAT, BOILER_PLAN_BLOCK):
            boiler_heats = boiler_cmd.plan == BOILER_PLAN_HEAT
        else:
            boiler_heats = advice.source in (SOURCE_BOILER, SOURCE_BOTH)
        # Each source's rates apart: the heat pump's only at the least speed a preheat plans with, the
        # boiler's only where the unit's compressor does not run in the room as well (a unit that shows
        # no frequency counts as running in heat mode, unless it rests at the lowest setpoint).
        # Each room is judged by the unit that serves it.
        for run in runs:
            unit_state, memory = run.state, run.unit.memory
            run.heats = run.advice.source in (SOURCE_HEAT_PUMP, SOURCE_BOTH)
            # cool or dry, ours or by hand, and the fan running on after cooling: the unit takes heat out of its rooms
            # Also where cooling is not allowed: cooled by hand on a summer evening, a room's fall was learned as its heat
            # loss to outside, several times too large (review 2026-11-13, decided: wherever there is a heat pump).
            run.cools = self.has_heat_pump and (
                unit_state.hvac_mode in ("cool", "dry")
                or ((cooling or run.unit.run_on_after_cooling) and unit_state.hvac_mode == "fan_only")
            )
            run.compressor_heats = self.has_heat_pump and unit_state.can_heat and heat_pump_control.compressor_heats(
                unit_state, memory, run.mode == CTRL_ACTIVE
            )
            run.at_minimum = run.mode == CTRL_ACTIVE and heat_pump_control.heats_at_minimum(
                run.command, memory, unit_state, tuple(rooms[k] for k in run.room_keys if k in rooms), now_ts
            )
        # only where the boiler heats a room in its quick heat-up: one the heat pump alone runs raises no flow
        quick_flow = self.boiler_control_mode == CTRL_ACTIVE and boiler_heats and any(
            r.boost_active and r.heating_allowed and (r.demand or 0.0) > 0.0 for r in rooms.values()
        )
        for key, res in rooms.items():
            by_boiler = boiler_heats and res.heating_allowed
            served_by = room_run[key]
            in_its_rooms = key in served_by.room_keys
            reached = by_boiler or (served_by.heats and in_its_rooms)
            # a shower warms the bathroom by itself within minutes; that is not a heat-up rate
            wants = (res.demand or 0.0) > 0.0 and not res.drying.active
            heating = reached and wants
            by_heat_pump = served_by.compressor_heats and in_its_rooms
            source = None
            if wants and by_boiler and _radiator_can_heat(res):
                source = HEAT_BY_BOTH if by_heat_pump else HEAT_BY_BOILER
            elif wants and by_heat_pump and served_by.at_minimum:
                source = HEAT_BY_HEAT_PUMP
            # the valve's own reading stands in for a failed room sensor, but it sits at the radiator: rates learned
            # from it would not be the room's. A room set up without a sensor is controlled by it, and learns by it.
            measured = res.temperature if _measures_the_room(res.issues) else None
            if run_out.learning_paused and key in self.balancing.rooms:
                # the run's fixed flows are no ordinary heat-ups (plan Abgleich §6.4): nothing is booked from them
                self.heat_rates.episodes.pop(key, None)
                continue
            if quick_flow and source in (HEAT_BY_BOILER, HEAT_BY_BOTH):
                # nor from a quick heat-up, whose flow is 15 K above the line for every room the boiler heats: the
                # rate would plan the rooms' preheating too short (audit 2026-12). The cool-down below is not touched.
                self.heat_rates.episodes.pop(key, None)
                source = None
            episode = self.heat_rates.episodes.get(key)
            # behind its target, a room heats up only while something heats it: with the boiler, its burner ran lately
            fired = source != HEAT_BY_BOILER or _burned_within(self.boiler_memory.burns, now_ts)
            short = None if measured is None or not fired else round(res.target - measured, 2)
            # the flow the rooms get, for a reserve taken to one flow (plan Abgleich §4.1); none for the heat pump or both
            # only what the boiler was told, with the valve open as set: under "observe only" it follows its knob, and a
            # valve open in part takes less than that flow (review 27.11.)
            given = (
                source == HEAT_BY_BOILER and self.boiler_control_mode == CTRL_ACTIVE and key not in boiler_cmd.throttle_rooms
            )
            flow = boiler_cmd.flow_for_rooms if given else None
            learned = self.heat_rates.observe(
                key, now_ts, measured, source, bool(res.window_open), outdoor, short_k=short, flow=flow
            )
            if learned is not None and episode is not None:
                _LOGGER.info("thriftherm learned heat-up rate %s from the %s: %.2f K/h", key, episode.source, learned)
                self._store_dirty = True
            # how fast the room loses heat: the basis for a setback that really saves
            # Held at its least speed the compressor runs for hours with no room calling (2026-10-30): its rooms
            # drift slowly then, and that is no cool-down.
            # A room the air conditioner cools loses no heat to outside, whatever the gradient (docs/PHASE12_COOLING.md §7.1).
            cooled_by_unit = served_by.cools and in_its_rooms
            cooled = self.cool_rates.observe(
                key, now_ts, measured, outdoor, heating or by_heat_pump or cooled_by_unit, bool(res.window_open)
            )
            if cooled is not None:
                _LOGGER.info("thriftherm learned cool-down coefficient %s: %.4f per h", key, cooled)
                self._store_dirty = True

        self._observe_season(snapshot, rooms, boiler_heats, heat_pump_mode == CTRL_ACTIVE, outdoor, now_ts)
        self._learn_ac_cooling(snapshot, rooms, command, heat_pump_mode == CTRL_ACTIVE, outdoor, now_ts)

        self.plan_log.changes(advice, safety_res)
        for run in runs:
            self.plan_log.defrost(
                run.defrost, None if run is first else run.unit.key, run.name if len(runs) > 1 else None
            )
        room_names = {r.key: r.name for r in self.builder.rooms}
        reason_state, reason_texts = self.plan_log.reasons(advice, self.hass.config.language, room_names, now_ts)

        # how far each room's valves may open, for the card (0.8.2)
        openings = self._valve_openings()
        # ... and which of them may heat up slowly and are held to the others' flow now (plan Abgleich §6a)
        capped = set(getattr(boiler_cmd, "slow_capped", ()) or ())
        sent_rooms = {
            k: replace(r, valve_opening_pct=openings.get(k), flow_capped=k in capped) for k, r in sent_rooms.items()
        }

        return {
            "snapshot": snapshot,  # what the cycle read; nothing in the integration uses it, the tests look at it
            "mode": snapshot.mode,  # the operating mode the cycle ran in, the advice's own
            "rooms": sent_rooms,
            "safety": safety_res,
            "boiler": boiler_res,
            # the display code in plain words; a boiler addressed through entities has no code
            "boiler_state": None if self.boiler_entities else self.boiler_profile.shown_state(boiler_res.state_number),
            "gas_split": self.gas_split,
            "midea": heat_pump_res,
            "cop": cop_res,
            "econ": econ,
            "defrost": defrost_res,
            "advice": advice,
            "cop_map": self.cop_map.to_dict(params.duct_factor),
            "expected_cop": estimate,
            "duct_factor": params.duct_factor,
            # what the heating curve and the heat pump limits use, the last known value included
            "outdoor_c": outdoor,
            "outdoor_source": snapshot.outdoor_temp_source or (OUTDOOR_LAST_KNOWN if outdoor is not None else None),
            "midea_rooms": heat_pump_room_keys,
            "midea_room": self.config.get(CONF_HEAT_PUMP_ROOM),
            "overrides": {k: {"target": o.target, "until_ts": o.until_ts} for k, o in self.overrides.items()},
            "away_return_ts": self.away_return_ts,
            "away_return_provisional": self.away_return_provisional,
            "heat_rates": self.heat_rates.to_dict(),
            "cool_rates": self.cool_rates.to_dict(),
            "balance_hints": balancing_hints(self, boiler_cmd, outdoor),
            "balancing_run": self.balancing,
            "ac_cool_rates": self.ac_cool_rates.to_dict() if self.cooling_allowed else None,  # hidden with cooling
            "heating_power": {
                r.key: by_source
                for r in self.builder.rooms
                if (
                    by_source := {
                        source: value
                        for source in HEAT_SOURCES
                        if (value := self.heat_rates.heating_power_k_h(r.key, source, self.cool_rates.rate(r.key))) is not None
                    }
                )
            },
            "expected_cop_basis": estimate_basis,
            "decision_cop": decision_cop,
            "decision_cop_basis": decision_basis,
            "prior_calibration_factor": self.cop_map.calibration_factor(params.duct_factor),
            "midea_command": command,
            "midea_measured": first.measured,
            **({} if runs[0].rest_or_off is None else {"midea_rest_or_off": runs[0].rest_or_off.shown()}),
            "midea_unit_name": first.name if len(self.heat_pump_units) > 1 else None,
            # the further units, each with its group's economics and its own command; empty with one unit
            "further_units": {
                run.unit.key: {
                    "name": run.name,
                    "group": run.unit.group.key,
                    "group_name": run.group_name,
                    "rooms": list(run.room_keys),
                    "result": run.res,
                    "defrost": run.defrost,
                    "command": run.command,
                    "econ": run.econ,
                    "decision_cop": run.decision_cop,
                    "decision_cop_basis": run.decision_basis,
                    "blocked": run.blocked,
                    "cop": run.cop,
                    "measured": run.measured,
                    # the further words of its COP sensor, as the first one's, where its COP is measured
                    **(
                        {
                            "duct_factor": run.params.duct_factor,
                            "expected_cop": run.estimate,
                            "expected_cop_basis": run.estimate_basis,
                            "prior_calibration_factor": run.unit.group.cop_map.calibration_factor(run.params.duct_factor),
                            "cop_map": run.unit.group.cop_map.to_dict(run.params.duct_factor),
                        }
                        if run.measured
                        else {}
                    ),
                    "resting": run.unit.memory.resting,
                    "latched_setpoint_c": heat_pump_control.latched_setpoint(run.unit.memory),
                    **({} if run.rest_or_off is None else {"rest_or_off": run.rest_or_off.shown()}),
                    # only where the meter is the outdoor unit's: a further one's, or one several indoor units share
                    **(
                        {"group_power_w": snapshot.group_power[run.unit.group.key].value_or_none}
                        if run.unit.group.key in snapshot.group_power
                        else {}
                    ),
                }
                for run in runs[1:]
            },
            "control_mode": heat_pump_mode,
            # the hold at its least speed: whether it rests, the setpoint held
            "resting": self.control_memory.resting,
            "latched_setpoint_c": heat_pump_control.latched_setpoint(self.control_memory),
            "command_log": list(self.plan_log.command_log),
            "boosts": dict(self.boosts),
            "boiler_command": boiler_cmd,
            "boiler_control_mode": self.boiler_control_mode,
            "boiler_log": list(self.plan_log.boiler_log),
            "boiler_setmode_topic": self.boiler_setmode_topic,
            "learning_blocked_by": learning_blocked,
            "learning_paused_until_ts": self._last_target_change_ts + SETPOINT_SETTLE_S if settling else None,
            "setpoint_changed_in": list(self._last_target_change_rooms) if settling else [],
            "learning_reset": self.last_learning_reset,
            "language": self.hass.config.language,
            "room_names": room_names,
            # the decision reason as the sensor shows it: changed only when what it says changes
            "reason_state": reason_state,
            "reason_texts": reason_texts,
            "room_commands": room_commands,
            "valve_plans": valve_plans,
            "valves_by_flow": valves_by_flow,
            "flow_adjust": {k: t.adjust_pct for k, t in sorted(self.flow_throttle.items()) if t.adjust_pct},
            "echoes_ignored": dict(self.echoes_ignored),
            "room_control_mode": self.room_control_mode,
            "season": self.season,
            "season_since_ts": self.season_since_ts,
            "season_choice": self.season_choice,
            "season_reason": self.season_reason,
            "cool_overrides": {k: {"target": o.target, "until_ts": o.until_ts} for k, o in self.cool_overrides.items()},
        }

    def _valves_go_off(self, cfg: RoomConfig) -> bool:
        """Every valve of the room offers the mode "off" (one that does not say counts as offering it)."""
        for valve in cfg.valve_entities:
            state = self.hass.states.get(valve)
            modes = state.attributes.get("hvac_modes") if state is not None else None
            if isinstance(modes, (list, tuple)) and modes and "off" not in modes:
                return False
        return True

    def _plan_valves(
        self, snapshot: HeatingSnapshot, room_commands: Mapping[str, RoomCommand], targets: Mapping[str, float],
        wanting: frozenset[str] | set[str] = frozenset(),
        windows_off: frozenset[str] | set[str] = frozenset(),
        windows_open: frozenset[str] | set[str] = frozenset(),
        joined: Mapping[str, float] | None = None,
        by_flow: Mapping[str, tuple[float, float]] | None = None,
    ) -> dict[str, valve_plan.ValvePlan]:
        """What the valves of the rooms driven directly get besides the first one's setpoint (engines/valve_plan.py).

        `joined`: the rooms heating along without a call of their own, with what they heat to (heat_call.heats_along_to);
        their valves open in part where they can, by how little the room lacks of it. `by_flow`: the calling rooms that
        need less flow than is sent, with the flow each would ask for itself and the flow sent: in part as well, by the
        share of the radiator's output the room needs (valve_plan.flow_share)."""
        joined, by_flow = joined or {}, by_flow or {}
        plans: dict[str, valve_plan.ValvePlan] = {}
        corrected, self._valve_corrected = self._valve_corrected, {}
        self._valve_memory_next = {}
        now_ts = snapshot.now.timestamp()
        for cfg in self.builder.rooms:
            if not cfg.direct:
                continue
            room_c, fresh = self.builder.valve_room_reading(cfg.temperature_sensor, snapshot.now)
            room_cmd = room_commands.get(cfg.key)
            setpoint = None if room_cmd is None or room_cmd.plan not in ("set", "hold") else room_cmd.target
            if room_cmd is not None and room_cmd.reason == "valve_exercise":
                # the first valve's exercise holds the room's ends: the further ones keep the target (final review #5)
                setpoint = targets.get(cfg.key, setpoint)
            # without a fresh room reading the valve is handed to its own control: fully open, its setpoint limits it
            # (review 2026-11-15: left at 3 % a room whose sensor died was never heated again)
            opening = 100.0 if cfg.valve_opening else None
            lacks = None
            if cfg.key in joined and not cfg.valve_opening and fresh and room_c is not None:
                lacks = round(joined[cfg.key] - room_c, 2)
            share = None
            if cfg.key in by_flow and not cfg.valve_opening and fresh and room_c is not None:
                share = valve_plan.flow_share(*by_flow[cfg.key], room_c)
                if share is not None:
                    share = flow_throttle.adjusted(share, self.flow_throttle.get(cfg.key))
            if cfg.valve_opening and fresh and room_c is not None and cfg.key in targets:
                opening = valve_tpi.opening(
                    targets[cfg.key], room_c, snapshot.outdoor_temp.value_or_none, cfg.key in wanting
                )
            for index, valve in enumerate(cfg.valve_entities):
                if (driver := valve_driver(self.hass, valve)) is not None:
                    # Better Thermostat switched on again after the form: two controllers at one valve (review 2026-11-15)
                    plans[valve] = valve_plan.ValvePlan(valve, "driven_elsewhere", f"driven_by:{driver}")
                    continue
                view = replace(valve_view(self.hass, valve), force=cfg.valve_force)
                mem = corrected.get(valve) or self.valve_ctrl_memory.get(valve, valve_plan.ValveMemory())
                if index and cfg.key not in windows_open and setpoint is not None:
                    # not while the window is open, nor for a room left alone (review 2026-11-15)
                    step, mem = self._exercise_step(valve, view, mem, snapshot.rooms.get(cfg.key), snapshot.now)
                elif index:
                    step = None
                else:
                    step = self._valve_steps.get(valve)
                plans[valve], self._valve_memory_next[valve] = valve_plan.plan(
                    view, mem, room_c, fresh, now_ts, setpoint if index else None,
                    target=targets.get(cfg.key) if index else None, opening=opening, exercise=step,
                    setpoint_limits=view.setpoint_limits, window_off=cfg.key in windows_off,
                    room_sensor=bool(cfg.temperature_sensor), window_open=cfg.key in windows_open, join_deficit_k=lacks,
                    flow_share=share,
                )
        return plans

    def _opening_along(self, room: str) -> float:
        """How far the valves of a room heating along open (valve_plan.join_opening), 100 where nothing limits them."""
        cfg = next((r for r in self.builder.rooms if r.key == room), None)
        limits = [
            mem.opening_pct for v in (cfg.valve_entities if cfg is not None and cfg.direct else ())
            if (mem := self._valve_memory_next.get(v)) is not None and mem.opening_ts is not None
            and mem.opening_pct is not None
        ]
        return min(limits) if limits else 100.0

    def _valve_openings(self) -> dict[str, float]:
        """How far each room's valves with an opening limit (Sonoff TRVZB/TRVZBT) may open, as they show it: the valves
        driven directly, those behind a Better or Versatile Thermostat, or the room's thermostat itself; the least of
        several. Rooms without such a valve are left out."""
        out: dict[str, float] = {}
        for cfg in self.builder.rooms:
            if cfg.direct:
                valves: tuple[str, ...] = tuple(cfg.valve_entities)
            elif cfg.climate_entity and self.builder.wraps_thermostats(cfg.climate_entity):
                valves = tuple(self.builder.valves_behind(cfg.climate_entity))
            else:
                valves = (cfg.climate_entity,) if cfg.climate_entity else ()
            shown = [
                view.opening_shown for v in valves if v.startswith("climate.")
                and (view := valve_view(self.hass, v)).caps.opening and view.quirks.opening_is_limit
                and view.opening_shown is not None
            ]
            if shown:
                out[cfg.key] = min(shown)
        return out

    def disabled_valve_entities(self, room: RoomConfig) -> tuple[str, ...]:
        """The sensor selections and inputs for the room temperature of the room's valves driven directly that are
        switched off in Home Assistant (issues.py; seen 2026-11-15)."""
        if not room.direct:
            return ()
        wanted = ("sensor_select", "sensor_switch", "external_temperature")
        return tuple(
            entity for valve in room.valve_entities
            for role, entity in valve_view(self.hass, valve).caps.disabled_roles if role in wanted
        )

    def idle_open_valves(self, room: RoomConfig) -> tuple[tuple[str, float], ...]:
        """The room's valves driven directly that a person set not to shut fully at rest, with how far they stay open
        in percent (issues.py; engines/valve_plan.py `_shut_at_rest`)."""
        if not room.direct:
            return ()
        found = []
        for valve in room.valve_entities:
            if not self.valve_ctrl_memory.get(valve, valve_plan.ValveMemory()).closing_by_hand:
                continue
            view = valve_view(self.hass, valve)
            left = valve_caps.idle_open_pct(view.caps, view.closing_shown)
            if left is not None and left >= 0.5:
                found.append((valve, left))
        return tuple(found)

    def coarse_valves(self, room: RoomConfig) -> tuple[tuple[str, float], ...]:
        """The valves behind the room's Better or Versatile Thermostat that open only more than 0.5 K below their
        setpoint, with that threshold (issues.py; seen 2026-11-15). Valves Thriftherm drives itself allow for it."""
        if room.direct or not room.climate_entity or not self.builder.wraps_thermostats(room.climate_entity):
            return ()
        found = []
        for valve in self.builder.valves_behind(room.climate_entity):
            if valve.startswith("climate.") and valve != room.climate_entity:
                k = valve_view(self.hass, valve).hysteresis_k
                if k > COARSE_THRESHOLD_K:
                    found.append((valve, k))
        return tuple(found)

    def _valve_exercise(self, cfg: RoomConfig, state: RoomState, now: datetime) -> str | None:
        """The step of the valve exercise for the room's first valve (engines/valve_plan.py `exercise`), None if none."""
        valve = cfg.valve_entities[0]
        if valve_driver(self.hass, valve) is not None:
            return None
        mem = self._valve_corrected.get(valve) or self.valve_ctrl_memory.get(valve, valve_plan.ValveMemory())
        step, self._valve_corrected[valve] = self._exercise_step(valve, valve_view(self.hass, valve), mem, state, now)
        self._valve_steps[valve] = step
        return step

    def _while_exercised(self, state: RoomState) -> RoomState:
        """A room driven directly whose valve is in its exercise: it cannot be open for the room (review item 4)."""
        cfg = state.config
        if not cfg.direct or state.valve_unable is not None:
            return state
        moving = any(self.valve_ctrl_memory.get(v, valve_plan.ValveMemory()).exercise_step for v in cfg.valve_entities)
        return replace(state, valve_unable="exercise") if moving else state

    def _exercise_step(
        self, valve: str, view: valve_plan.ValveView, mem: valve_plan.ValveMemory, state: RoomState | None,
        now: datetime,
    ) -> tuple[str | None, valve_plan.ValveMemory]:
        """One step of a valve's exercise. A new one begins (review 2026-11-15) in the day, not during an override or a
        quick heat-up, not while the valve's writes wait for a retry, and for one valve a cycle: rooms due together
        move one after the other."""
        now_ts = now.timestamp()
        quiet = state is not None and state.override is None and (state.boost_until_ts or 0.0) <= now_ts
        quiet = quiet and state is not None and state.config.key not in self._no_exercise
        retry = self._valve_retry.get(valve, (0, 0.0))[1] > now_ts
        may_start = _exercise_hours(now) and quiet and not retry and not self._exercise_begun
        step, after = valve_plan.exercise(view, mem, now_ts, may_start)
        if after.exercise_step == 1 and mem.exercise_step == 0:
            self._exercise_begun = True
        return step, after

    def _valve_correction(self, cfg: RoomConfig, target: float, now: datetime) -> float:
        """Way c for the room's first valve (engines/valve_plan.py `setpoint_correction`), its memory held for the plan."""
        valve = cfg.valve_entities[0]
        if valve_driver(self.hass, valve) is not None:
            return 0.0
        room_c, fresh = self.builder.valve_room_reading(cfg.temperature_sensor, now)
        mem = self.valve_ctrl_memory.get(valve, valve_plan.ValveMemory())
        correction, self._valve_corrected[valve] = valve_plan.setpoint_correction(
            replace(valve_view(self.hass, valve), force=cfg.valve_force), mem, room_c, fresh, target, now.timestamp()
        )
        return correction

    async def _async_send_valves(self, plans: Mapping[str, valve_plan.ValvePlan], cycle_ts: float) -> None:
        """Carry out the valve plans; what was sent goes into the memory, what was not stays planned anew.

        A write the valve does not show is planned again next cycle. A call over MQTT never fails, so the backoff below
        never held: a valve fallen back on its own sensor or out of reach got the same value every minute (final review
        2026-11-15 #2). The same value goes out once more at once, then after 5, 10, 20 ... minutes, an hour at most;
        once the plan no longer asks for it, the next asking starts afresh."""
        wanted = {(w.entity_id, str(w.value)) for plan in plans.values() for w in plan.writes}
        self._valve_unanswered = {k: v for k, v in self._valve_unanswered.items() if k in wanted}
        for valve, plan in plans.items():
            if self.room_control_mode != CTRL_ACTIVE:
                return  # active room control was left while this cycle sent: the rest is not ours to write any more
            nxt = self._valve_memory_next.get(valve)
            if nxt is None:
                continue
            failures, retry_ts = self._valve_retry.get(valve, (0, 0.0))
            waiting = bool(plan.writes) and cycle_ts < retry_ts
            sent = not waiting
            went: list[valve_plan.Write] = []
            for write in () if waiting else plan.writes:
                if valve not in self._valve_memory_next:
                    break  # handed back while this cycle sent (a stop): nothing more is written to it
                # a temperature goes out in °C only (see _writes_held), the selection in any unit
                temperature = write.value if write.domain in ("number", "climate") else None
                asked = self._asked_meanwhile(write.entity_id, cycle_ts, setpoint_only=write.domain == "climate")
                if self._writes_held(temperature) or asked:
                    sent = False
                    break
                key = (write.entity_id, str(write.value))
                times, last_ts = self._valve_unanswered.get(key, (0, 0.0))
                if times and cycle_ts - last_ts < valve_plan.unanswered_wait_s(times):
                    sent = False
                    break
                self._valve_unanswered[key] = (times + 1, cycle_ts)
                if not await executors.async_write_valve(self.hass, valve, write, self._own_context()):
                    # stop at the first failure: the selection after a value that did not arrive put a valve on 0 °C
                    # (review 2026-11-15)
                    wait = min(60.0 * 2 ** min(failures + 1, 6), 3600.0)
                    self._valve_retry[valve] = (failures + 1, cycle_ts + wait)
                    sent = False
                    break
                went.append(write)
            else:
                if not waiting:
                    self._valve_retry.pop(valve, None)
            if valve not in self._valve_memory_next:
                continue  # handed back while its writes went out (a stop): the memory kept with that stands
            if not sent:
                nxt = _memory_after_part(self.valve_ctrl_memory.get(valve, valve_plan.ValveMemory()), nxt, went)
            if nxt != self.valve_ctrl_memory.get(valve):
                self._store_dirty = True
            self.valve_ctrl_memory[valve] = nxt

    def _room_memory(self, key: str, thermostat: str | None) -> RoomCtrlMemory:
        """What was sent to the room's thermostat; nothing where it was another one (review 2026-11-13: the memory stayed
        when the room got another thermostat in the form, and its value was weighed against the new one's)."""
        mem = self.room_ctrl_memory.get(key)
        if mem is None or (mem.thermostat is not None and mem.thermostat != thermostat):
            self.room_ctrl_memory.pop(key, None)
            return RoomCtrlMemory()
        return mem

    def _just_switched_on(self, cfg: RoomConfig, now_ts: float) -> bool:
        """The room's first valve driven directly was switched on again by Thriftherm after the window a moment ago."""
        if not cfg.direct or not cfg.valve_entities:
            return False
        mem = self.valve_ctrl_memory.get(cfg.valve_entities[0])
        on_ts = mem.switched_on_ts if mem is not None else None
        return on_ts is not None and 0.0 <= now_ts - on_ts <= valve_plan.SWITCHED_ON_GRACE_S

    def _adopt_manual_thermostat_changes(self, snapshot: HeatingSnapshot, now_ts: float) -> HeatingSnapshot:
        """Turn a manual change on a room thermostat into an override (active room control only)."""
        if self.room_control_mode != CTRL_ACTIVE:
            self._knob_turns.clear()
            return snapshot
        changed = {}
        for key, state in snapshot.rooms.items():
            turn = self._knob_turns.get(key)
            passed_on = (
                turn is not None
                and state.thermostat_change is not None
                and state.thermostat_change.setpoint
                and state.thermostat_change.ts >= turn[0] - 1.0
            )
            if turn is not None and (passed_on or now_ts - turn[0] >= room_control.KNOB_WAIT_S):
                del self._knob_turns[key]  # passed on: the thermostat's own target tells, by the rules below
            if turn is not None and not passed_on and key not in self._knob_turns:
                usable = state.trv_target_temp is not None and state.trv_hvac_mode not in (None, "off")
                # A knob turned at the valve itself, and the room thermostat kept its target: so
                # much warmer or colder than it has now. It gets the new target from us, as any override.
                limits = (state.thermostat_min_temp, state.thermostat_max_temp)
                value = room_control.thermostat_setpoint(state.trv_target_temp + turn[1], *limits) if usable else None
                if value is not None and abs(value - state.trv_target_temp) > room_control.TOLERANCE_K:
                    # the room's wish: without the lead the thermostat had from us
                    value = room_control.without_extra(value, self.room_ctrl_memory.get(key, RoomCtrlMemory()))
                    minutes = self._override_default_min
                    override = Override(value, now_ts + minutes * 60.0, now_ts, hand.DEVICE)
                    self.overrides[key] = override
                    changed[key] = replace(state, override=override)
                    self._store_dirty = True
                    _LOGGER.info(
                        "thriftherm room %s: knob turned by %+.1f K -> override %.1f °C for %d min", key, turn[1], value, minutes
                    )
                    continue
            cfg = next((r for r in self.builder.rooms if r.key == key), None)
            if key not in self.room_ctrl_memory or cfg is None:
                continue
            mem = self._room_memory(key, cfg.climate_entity)
            if mem.last_sent_target is None:
                continue
            # Switched off (by us for a window, or by a person) a valve shows its own frost setpoint: no wish for the
            # room. A TRVZB reports it as a new state of its own, with no context of ours (27.11.2026: the window's off
            # read as a turn to 5 °C, the room held 7 °C for two hours after the window). A mode alone is no hand either.
            if state.trv_hvac_mode == "off":
                continue
            # The thermostat's answer to our own setpoint is nobody's hand, whatever value it shows.
            # A late echo of its valve is no answer: our setpoint is what makes Better Thermostat
            # rewrite the valve, so a stale reply it adopts within seconds still carries our context.
            answer = room_control.own_answer(state.trv_target_temp, mem, state.thermostat_change)
            if answer and not self._is_echo(key, state.trv_target_temp, now_ts):
                if mem.answered_with != state.trv_target_temp:
                    self.room_ctrl_memory[key] = replace(mem, answered_with=state.trv_target_temp, confirmed=True)
                    self._store_dirty = True
                continue
            # Asked for in Home Assistant by a person or an automation: a change by hand for certain.
            # Anything else is one unless the thermostat explains it itself (a rule of its own, an echo).
            asked = hand.deliberate_since(state.thermostat_change, mem.last_sent_ts, setpoint_only=True)
            if asked is None and state.thermostat_own_target:
                continue
            if asked is None and self._just_switched_on(cfg, now_ts):
                if self.echoes_ignored.get(key, (0.0, None))[1] != state.trv_target_temp:
                    _LOGGER.info(
                        "thriftherm room %s: valve shows %.1f °C once switched on after the window -> no hand",
                        key, state.trv_target_temp,
                    )
                self.echoes_ignored[key] = (now_ts, state.trv_target_temp)
                continue
            # A setpoint nobody was seen changing is no hand. Better Thermostat, restarted before it was back, returns
            # with its valves' setpoints (2026-11-02), and a change of mode alone says nothing about the setpoint.
            if asked is None and (state.thermostat_change is None or not state.thermostat_change.setpoint):
                continue
            value = room_control.manual_change(
                self.room_control_mode, state.trv_target_temp, mem, asked is not None, now_ts=now_ts
            )
            if value is None:
                continue
            if asked is None and self._is_echo(key, value, now_ts):
                # not a hand on the knob: keep the plan, room control sends our setpoint again
                if self.echoes_ignored.get(key, (0.0, None))[1] != value:
                    _LOGGER.info("thriftherm room %s: thermostat jumped to %.1f °C, a late radio echo -> ignored", key, value)
                self.echoes_ignored[key] = (now_ts, value)
                continue
            minutes = self._override_default_min
            # A turn of the knob at a thermostat that had the lead from us is a wish for the room: 22 turned to from
            # 21.5 is 21.5 for the room, and its thermostat shows 22 for as long as the boiler goes on running for it.
            # A value a person or an automation asks for is meant as it is (review 2026-11-13).
            wish = value if asked is not None else room_control.without_extra(value, mem)
            override = Override(wish, now_ts + minutes * 60.0, now_ts, asked or hand.DEVICE)
            self.overrides[key] = override
            # the extra of a turn holds the correction of way c as it did (review 2026-11-15): lost, it read as a lead
            self.room_ctrl_memory[key] = RoomCtrlMemory(
                last_sent_target=value, last_sent_ts=now_ts, confirmed=True, sent_extra_k=round(value - wish, 2),
                thermostat=mem.thermostat, sent_correction_k=mem.sent_correction_k if asked is None else 0.0,
            )
            changed[key] = replace(state, override=override)
            self._store_dirty = True
            _LOGGER.info(
                "thriftherm room %s: thermostat set to %.1f °C by hand (%s) -> override for %d min",
                key, value, override.by, minutes,
            )
        if not changed:
            return snapshot
        return replace(snapshot, rooms={**snapshot.rooms, **changed})
