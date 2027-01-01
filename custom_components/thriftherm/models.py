"""Pure data model for Thriftherm.

Nothing in this module imports Home Assistant. All engines operate on these
immutable structures so that the control logic can be unit-tested without a
running Home Assistant instance.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, time
from typing import Any, Literal

Source = Literal["boiler", "midea", "both", "none", "unknown"]
SafetyState = Literal["ok", "degraded", "fallback"]


@dataclass(frozen=True)
class SensorReading:
    """A validated numeric reading from a Home Assistant entity."""

    entity_id: str | None
    value: float | None
    age_s: float | None = None
    valid: bool = False
    reason: str | None = None
    unit: str | None = None  # the unit it came in, where that is why it is no reading ("wrong_unit")
    # how long ago its device was last heard, this sensor or another of it (a room temperature): an unchanged value
    # of a device alive is a room standing still, not a silent sensor (19.11.2026)
    heard_s: float | None = None

    @staticmethod
    def missing(entity_id: str | None = None, reason: str = "not_configured") -> SensorReading:
        return SensorReading(entity_id=entity_id, value=None, age_s=None, valid=False, reason=reason)

    @property
    def value_or_none(self) -> float | None:
        return self.value if self.valid else None


_LAST_MINUTE = time(23, 59)


@dataclass(frozen=True)
class TimeWindow:
    start: time
    end: time

    @property
    def across_midnight(self) -> bool:
        """Runs on past midnight: "22:00-02:00", and one that ends where it starts.

        "00:00-00:00" or "06:00-06:00" is a natural way to write a whole day: it runs to the same time
        the next day. Read as empty, it never ran, yet its start still came up as the next comfort start,
        and the room pre-heated for it every day. "23:59-23:59" stays the last minute of the day.
        """
        return self.start > self.end or (self.start == self.end and self.end != _LAST_MINUTE)

    def contains(self, t: time) -> bool:
        if self.end == _LAST_MINUTE:
            # "to 23:59" is how the form says "to the end of the day": the last minute belongs to it
            return t >= self.start
        if not self.across_midnight:
            return self.start <= t < self.end
        # window across midnight
        return t >= self.start or t < self.end


# a block of a schedule helper: start, end (time.max: to midnight), the temperature it names
Block = tuple[time, time, float | None]
Week = tuple[tuple[Block, ...], ...]  # Monday to Sunday


@dataclass(frozen=True)
class ScheduleState:
    """State of a Home Assistant schedule helper assigned to a room."""

    active: bool
    temperature: float | None = None  # optional per-block temperature
    next_start: datetime | None = None  # start of the next comfort block
    next_end: datetime | None = None  # end of the running comfort block
    # where the target changes next, and the target from then on: a block that follows at the same
    # temperature is no change, one at another temperature is (comfort_end runs on across a warmer one)
    next_change: datetime | None = None
    next_change_target: float | None = None
    # the helper's blocks, Monday to Sunday (engines/schedule_week.py); None for a helper that does not tell them
    week: Week | None = None


@dataclass(frozen=True)
class HeatPumpGroupConfig:
    """One outdoor unit as configured: the COP it is estimated by and the least outdoor temperature it heats at."""

    key: str
    name: str
    cop_profile: str
    cop_correction_pct: float
    min_outdoor_temp: float
    power_sensor: str | None = None  # its meter; the first group's is `midea_power`


@dataclass(frozen=True)
class HeatPumpUnitConfig:
    """One indoor unit as configured: a climate entity in a group."""

    key: str
    name: str
    climate: str
    group: str
    # of a further unit, from its row; the first one's are the flat midea_* keys (adapters/inputs, Parameters)
    intake_temp: str | None = None
    intake_rh: str | None = None
    outlet_temp: str | None = None
    airflow_curve: tuple[tuple[float, float], ...] = ()
    duct_factor: float = 1.0
    room: str | None = None  # the room it stands in
    push_level: str = "normal"  # how hard it pushes for its rooms (engines/push.py)


@dataclass(frozen=True)
class RoomConfig:
    key: str
    name: str
    priority: int
    temperature_sensor: str | None
    humidity_sensor: str | None = None
    window_sensors: tuple[str, ...] = ()
    climate_entity: str | None = None
    served_by_heat_pump: bool = False
    heat_pump_unit: str | None = None  # the key of the unit that serves it (adapters/config.heat_pump_layout); None: none does
    internal_gain_sensors: tuple[str, ...] = ()
    comfort_temp: float = 20.0
    setback_temp: float = 17.0
    schedule_weekday: tuple[TimeWindow, ...] = ()
    schedule_weekend: tuple[TimeWindow, ...] = ()
    bathroom_drying: bool = False
    drying_automatic: bool = True  # False: a drying starts with the button only, not by the humidity after a shower
    schedule_entity: str | None = None  # weekly schedule helper, replaces the text windows
    preheat_max_s: float | None = None  # longest preheat; set, the room also calls up to the end of its block
    second_schedule_entity: str | None = None  # a second weekly schedule helper, chosen with select.schedule
    cooling_schedule_entity: str | None = None  # weekly schedule helper of its cooling comfort (docs/PHASE12_COOLING.md)
    lead_k: float = 0.5  # asked of its thermostat above the target while the boiler runs for it (heat_call.lead_k)
    slow_heat_up: bool = False  # it may heat up slowly: it never drives the flow above the other rooms' (plan Abgleich §6a)
    # Its radiator valves, driven directly (docs/PHASE13_VALVES.md): the first one is also `climate_entity`, so setpoint,
    # hand, reappearance, silence and lead work as for a room thermostat; Thriftherm writes the others the same setpoint
    # and gives each the room temperature or an offset as it can take it (engines/valve_plan.py).
    valve_entities: tuple[str, ...] = ()
    valve_opening: bool = False  # its valves on Thriftherm's own controller (way d, engines/valve_tpi.py)
    valve_force: str | None = None  # a way forced for a test: "offset" or "setpoint" (ValveView.force); None: the best
    unit_cannot_heat: bool = False  # its indoor unit offers no "heat" this cycle: heated as if the unit were not there

    @property
    def direct(self) -> bool:
        """Whether the room's valves are driven directly, without a room thermostat in between."""
        return bool(self.valve_entities)

    @property
    def heated_by_heat_pump(self) -> bool:
        """An indoor unit heats it. `served_by_heat_pump` alone says which unit it has, also for cooling."""
        return self.served_by_heat_pump and not self.unit_cannot_heat


# "Off" on a room climate holds until it is switched on again (decided 19.11.: it ended after the override time unseen):
# an override with this end, 2100-01-01, shown with none. The frost limit still guards the room.
ROOM_OFF_UNTIL_TS = 4102444800.0


@dataclass(frozen=True)
class Override:
    target: float
    until_ts: float  # ROOM_OFF_UNTIL_TS: switched off on the room climate, until switched on again
    set_at_ts: float
    by: str | None = None  # who asked for it (engines/hand.py), None for one stored before that was kept


@dataclass(frozen=True)
class SettingChange:
    """The last time a commanded setting of a device changed (its mode or its setpoint), and who did it."""

    ts: float
    origin: str  # engines/hand.py: ours | person | automation | device
    setpoint: bool = True  # the setpoint changed
    mode: bool = False  # the mode changed


@dataclass(frozen=True)
class DryingState:
    active: bool = False
    started_ts: float | None = None
    baseline_abs_humidity: float | None = None
    ended_ts: float | None = None  # when the time limit or a window open without effect ended the last drying
    manual: bool = False  # started with the button: runs to the time limit, whatever the humidity
    # The humidity load of a shower was noticed then, and the drying waits for the shower to end:
    # for the humidity to stop climbing (its highest value so far, and when that was read).
    wet_since_ts: float | None = None
    peak_abs_humidity: float | None = None
    peak_ts: float | None = None


@dataclass(frozen=True)
class RoomState:
    config: RoomConfig
    temperature: SensorReading
    humidity: SensorReading
    window_readings: tuple[tuple[str, str | None, float | None], ...]  # (entity_id, state, open_since_s)
    trv_local_temp: float | None
    trv_target_temp: float | None
    internal_gain_w: float | None
    temperature_history: tuple[tuple[float, float], ...]  # (timestamp_s, temp)
    abs_humidity_history: tuple[tuple[float, float], ...] = ()  # (timestamp_s, g/m³), up to 3 h
    override: Override | None = None
    drying: DryingState = DryingState()
    heat_rate_k_h: float | None = None  # learned heat-up rate for preheat planning, of the source below
    # the heat pump is expected to preheat the room, not the boiler; None: the room's own heat source
    preheat_by_heat_pump: bool | None = None
    boost_until_ts: float | None = None  # "quick heat-up" requested until
    trv_hvac_mode: str | None = None  # state of the room thermostat, None if unavailable
    # the room thermostat says it heats now (its valve open), or that it does not; None if it does not say
    thermostat_heating: bool | None = None
    # the thermostat applies a target of its own right now (Versatile Thermostat: window, load shedding, safety)
    thermostat_own_target: bool = False
    thermostat_change: SettingChange | None = None  # the last change of the thermostat's mode or target
    thermostat_silent_s: float | None = None  # how long the valve device behind it has not reported
    # why a valve driven directly cannot be open now: "exercise" (being moved), "battery" (flat); None: it can
    valve_unable: str | None = None
    thermostat_gone_s: float | None = None  # how long every entity of that valve has been unavailable, None if not
    # since when the room thermostat has not answered a setpoint sent to it (room control), None if it has
    thermostat_pending_since_ts: float | None = None
    # the room thermostat drives thermostats of its own (Better Thermostat): its answer is not its valve's
    thermostat_wrapped: bool = False
    thermostat_step: float | None = None  # the steps its setpoint goes in (its target_temp_step), None if it does not say
    schedule: ScheduleState | None = None  # None: no schedule helper configured or it is unavailable
    preheat_latch_ts: float | None = None  # comfort start (or away return) preheating already began for
    # the setpoints the room thermostat accepts (its min_temp and max_temp), None if it does not say
    thermostat_min_temp: float | None = None
    thermostat_max_temp: float | None = None
    schedule_next_temp: float | None = None  # the temperature the schedule helper's coming block names, None if none
    trv_local_entity: str | None = None  # the valve trv_local_temp comes from, None when several are averaged


@dataclass(frozen=True)
class HeatPumpState:
    available: bool
    hvac_mode: str | None
    target_temp: float | None
    indoor_temp: float | None
    outdoor_temp: float | None
    indoor_coil_temp: float | None
    outdoor_coil_temp: float | None
    compressor_hz: float | None
    fan_rpm: float | None
    realtime_power_w: float | None
    error_code: int | None
    plug_power: SensorReading
    intake_temp: SensorReading
    intake_rh: SensorReading
    outlet_temp: SensorReading
    compressor_running_s: float | None  # seconds since compressor started, None if not running
    outlet_temp_history: tuple[tuple[float, float], ...] = ()  # (timestamp_s, °C), recent
    history: tuple["HeatPumpSample", ...] = ()  # recent samples for defrost detection
    configured: bool = True  # False: the heat pump add-on is not used
    setting_change: SettingChange | None = None  # the last change of the unit's mode or setpoint
    fan_mode: str | None = None  # the fan stage the unit shows
    fan_modes: tuple[str, ...] = ()  # the fan stages it offers
    settings_watched_since_ts: float | None = None  # every such change since then is known
    target_temp_step: float | None = None  # the step of its setpoint, where the unit names one
    hvac_modes: tuple[str, ...] = ()  # the modes it offers; empty: not known
    group_compressor_hz: float | None = None  # as the climate entity shows it, also where the outdoor unit has others
    can_heat: bool = True  # False: the modes it offers, or offered last, lack "heat"


@dataclass(frozen=True)
class HeatPumpSample:
    """Compact per-cycle record of the heat pump, kept for ~30 min."""

    ts: float
    compressor_hz: float | None
    power_w: float | None
    outdoor_coil_temp: float | None
    indoor_coil_temp: float | None
    intake_temp: float | None
    outlet_temp: float | None


@dataclass(frozen=True)
class BoilerState:
    signal_ok: bool | None
    flow_temp: SensorReading
    return_temp: SensorReading
    pump_state: str | None
    hwc_mode: str | None
    gas_volume_m3: SensorReading
    gas_flow_m3h: SensorReading
    circulation_l_h: float
    pump_running: bool | None = None  # the heating pump itself (ebusd WP), None if not configured
    state_number: int | None = None  # boiler status S.xx (ebusd Statenumber)
    flame: bool | None = None  # the boiler's own "burner on" (e.g. OpenTherm), None if not configured
    # the boiler's own sums of burner output (Vaillant PrEnergySum*), name -> reading; engines/gas_split.py
    energy_sums_heating: tuple[tuple[str, float], ...] = ()
    energy_sums_hot_water: tuple[tuple[str, float], ...] = ()
    cylinder_temp: SensorReading = field(default_factory=SensorReading.missing)
    hot_water_schedule_on: bool | None = None  # the hot water schedule helper; None without one or while unreadable


@dataclass(frozen=True)
class Prices:
    electricity_eur_kwh: float
    gas_eur_kwh: float
    boiler_efficiency: float
    gas_calorific_kwh_m3: float
    gas_z_factor: float
    system_type: str = "gas"
    heat_eur_kwh: float = 0.12
    heat_consumption_share_pct: float = 70.0
    heat_ownership_share_pct: float = 0.0
    # the boiler pump's electricity per kWh of boiler heat, learned while its power is set (`pump_share`)
    boiler_pump_kwh_per_kwh: float = 0.0
    # the return the efficiency goes by (engines/boiler_efficiency.py); None: the typed efficiency holds
    boiler_return_c: float | None = None
    # where each price came from: the entity that gave it, or None for the typed value
    electricity_from: str | None = None
    gas_from: str | None = None


@dataclass(frozen=True)
class Parameters:
    sensor_max_age_s: float = 43200.0
    # room sensors report only on a change: their temperature holds up to `sensor_max_age_s`, not six hours
    room_sensors_on_change: bool = False
    window_grace_s: float = 90.0
    call_on_k: float = 0.3  # a room calls for the boiler this far below its target (heat_call.CALL_ON_K)
    call_off_k: float = 0.1  # and stops once less than this below it; negative: above it (heat_call.CALL_OFF_K)
    window_valve_off: bool = True  # a valve driven directly is off while its window is open, else at the frost limit
    frost_temp: float = 7.0
    away_temp: float = 15.0
    demand_full_delta_k: float = 2.0
    trend_weight_h: float = 0.5
    gain_threshold_w: float = 150.0
    gain_factor_per_w: float = 0.001
    break_even_margin_on: float = 0.10
    break_even_margin_off: float = 0.05
    heat_pump_min_outdoor_temp: float = -10.0
    cop_warmup_s: float = 600.0
    cop_min_power_w: float = 150.0
    cop_min_delta_t_k: float = 3.0
    cop_outlet_max_age_s: float = 3600.0
    cop_intake_max_age_s: float = 10800.0
    cop_min_samples: int = 12
    cop_ema_tau_s: float = 300.0  # this and the two limits below are fixed: no form asks for them
    cop_min_raw: float = 0.5
    cop_max_raw: float = 7.0
    airflow_curve: tuple[tuple[float, float], ...] = ()  # (rpm, m3/h)
    duct_factor: float = 1.0  # real airflow / free-blowing airflow (hoses attached)
    heat_pump_cop_profile: str = "none"  # a COP map measured on the same model (engines/cop_profiles.py)
    heat_pump_cop_correction_pct: float = 0.0  # shifts the estimated COP (prior, shipped map), not measured values
    cop_settle_max_k_per_min: float = 0.5  # outlet sensor must have settled
    icing_block_min: float = 120.0
    defrost_coil_rise_k: float = 5.0
    defrost_max_cycles_90min: int = 3
    icing_coil_depression_k: float = 8.0
    drying_target_temp: float = 22.0
    drying_abs_humidity_rise_g_m3: float = 2.5
    drying_max_s: float = 3600.0
    away_dewpoint_margin_k: float = 3.0
    preheat_margin_s: float = 1200.0
    default_heat_rate_radiator_k_h: float = 0.8
    default_heat_rate_heat_pump_k_h: float = 0.5  # at its minimum; 1.2 held only well above it
    heat_pump_min_run_s: float = 1200.0
    heat_pump_min_off_s: float = 600.0
    manual_hold_s: float = 7200.0  # how long a change by hand is respected, on a thermostat and on the heat pump alike
    heat_pump_fan_run_on_s: float = 900.0  # fan only for this long before the unit is switched off; 0: off at once
    heat_pump_learning_runs: bool = True
    heat_pump_off_by_forecast: bool = False  # preview: off instead of a rest when the pause will be long
    heat_pump_rest_draw_w: float | None = None  # what a rest draws more than off, as entered; None: learned or default
    heat_pump_fan_stage: str = "auto"  # the fan stage in normal operation (const.FAN_STAGE_CHOICES)
    boiler_curve_flow_cold: float = 55.0  # flow temperature at -10 °C outdoor
    boiler_curve_flow_warm: float = 30.0  # flow temperature at +15 °C outdoor
    boiler_flow_min: float = 30.0
    boiler_flow_max: float = 60.0
    # a condensing boiler: the flow sent above the curve at its own limit stops lower (engines/boiler_limit.py)
    boiler_condensing: bool = True
    boiler_hot_water_standby: bool = True  # False: SetMode disables the keep-warm / cylinder load
    boiler_hot_water_schedule: bool = False  # a schedule helper decides instead of the switch above
    boiler_hot_water_temp: float | None = None  # everyday cylinder temperature; None: the boiler's knob
    boiler_legionella_day: str = "off"  # const.LEGIONELLA_DAYS
    boiler_legionella_time: time = time(4, 0)
    boiler_makes_hot_water: bool = True  # False: a boiler for heating only, no run is ever taken for hot water
    boiler_heat_up_rate_k_h: float = 0.0  # how fast a room is to heat up (engines/heat_up.py); 0: off
    boiler_spread_min_room_share: float = 0.5  # the spread judges the curve only while this share of the rooms calls


@dataclass(frozen=True)
class HeatingSnapshot:
    now: datetime
    mode: str
    rooms: dict[str, RoomState]
    heat_pump: HeatPumpState
    boiler: BoilerState
    outdoor_temp: SensorReading
    outdoor_temp_source: str | None
    outdoor_rh: SensorReading
    prices: Prices
    params: Parameters
    away_return_ts: float | None = None
    # the further indoor units (docs/PHASE14_HEAT_PUMP_GROUPS.md), by key; `heat_pump` is the first. Empty with one unit.
    further_heat_pumps: Mapping[str, HeatPumpState] = field(default_factory=dict)
    # the meters of the further outdoor units that have one, by group key; the first group's is `heat_pump.plug_power`
    group_power: Mapping[str, SensorReading] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Engine results
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class EndedCall:
    """A room's call for the boiler that has ended (engines/heat_call.py): when, and from where to where the room went.

    `spoiled` says why it tells nothing about the flow; None: a holding call, begun three tenths below a target
    that stood and ended at it, with nothing else moving the room.
    """

    start_ts: float
    end_ts: float
    start_c: float
    end_c: float
    spoiled: str | None = None

    @property
    def pace_k_per_h(self) -> float | None:
        """How fast the room rose over the call."""
        duration = self.end_ts - self.start_ts
        return None if duration <= 0 else (self.end_c - self.start_c) / duration * 3600.0


@dataclass(frozen=True)
class RoomResult:
    key: str
    target: float
    target_reason: str
    temperature: float | None
    deviation_k: float | None
    demand: float | None  # 0..1
    trend_k_per_h: float | None
    dew_point_c: float | None
    abs_humidity_g_m3: float | None
    window_open: bool | None
    window_unknown: bool
    heating_allowed: bool
    internal_gain_w: float | None
    issues: tuple[str, ...] = ()
    override_until_ts: float | None = None
    override_by: str | None = None  # who asked for the override in force (engines/hand.py)
    drying: DryingState = DryingState()
    drying_reason: str | None = None
    preheat_start_ts: float | None = None
    heat_pump_allowed: bool = True  # Midea may heat (window closed, or drying mode via Midea)
    boost_active: bool = False
    preheat_for_ts: float | None = None  # comfort start / away return this room is preheating for
    # when this preheat really began; `preheat_start_ts` is recomputed every cycle and moves towards now while it climbs
    preheat_began_ts: float | None = None
    # how fast it has risen since then, over the trend window but never before it began (engines/room.preheat_began)
    preheat_pace_k_per_h: float | None = None
    comfort_end_ts: float | None = None  # end of the running comfort window (schedule only)
    short_preheat: bool = False  # its preheat is limited (RoomConfig.preheat_max_s)
    boiler_call: str | None = None  # engines/heat_call.py: calling, idle, stalled, comfort_ending, not_allowed
    # the room's own target its stall was accepted at: heating along raises `target`, the stall is still held against this
    stalled_target: float | None = None
    thermostat_heating: bool | None = None  # see RoomState
    valve_unable: str | None = None  # see RoomState
    # how long ago its valve was last open in part because another room set a higher flow (valve_plan.flow_share), 0
    # while it is; None: not since the start. Its slow rise then is no sign of the flow (engines/boiler_load.counts)
    valve_limited_s: float | None = None
    # how far its valves may open, as the valves with an opening limit show it (Sonoff TRVZB/TRVZBT; the least of
    # several); None without one. Thriftherm's own limit while heating along or by the flow, else the person's
    valve_opening_pct: float | None = None
    # it may heat up slowly (plan Abgleich §6a): it never drives the flow above the other rooms', and heats longer instead;
    # `flow_capped`: it was held to the others' flow in the last cycle, so its slow rise says nothing about its line
    slow_heat_up: bool = False
    flow_capped: bool = False
    # where `temperature` comes from: the room sensor, or the valve standing in for it (None: no
    # value, or the average of several valves)
    temperature_entity: str | None = None
    schedule_entity: str | None = None  # the room's weekly schedule helper, for a dashboard to open
    next_change_ts: float | None = None  # when the schedule switches next (engines/room.py next_schedule_change)
    next_target: float | None = None  # ... and the target it switches to
    # for how long `target` has stood as it is (None: not known): the trend looks back 90 minutes, and what it
    # saw before the target moved says nothing about the way to it (engines/boiler_load.counts)
    target_steady_s: float | None = None
    # how long ago the room sensor's device was last heard (None: not known, or the valve stands in): one that reports
    # on a change of a degree only reads flat for hours, which is silence and no trend (engines/boiler_load.counts);
    # an unchanged value of a device alive is a room standing still (19.11.2026)
    temperature_age_s: float | None = None
    last_call: EndedCall | None = None  # the room's last call for the boiler that ended (engines/heat_call.py)
    calling_s: float | None = None  # for how long its call for the boiler has run; None: none runs
    # heating up to a raised target it has not reached yet (engines/boiler_load.heating_up), and the pace a heat-up is
    # planned with (engines/room._default_rate): the heating curve learns from holding, not from heating up (16.11.)
    heating_up: bool = False
    heat_rate_k_h: float | None = None
    # cooling (docs/PHASE12_COOLING.md): the room's cooling target, None while it is not to be cooled, and why
    cool_target: float | None = None
    cool_target_reason: str | None = None
    cooling_allowed: bool = False  # it counts for the air conditioner: a cooling target, a reading, the window shut


@dataclass(frozen=True)
class BoilerResult:
    available: bool
    hc_active: bool | None
    hwc_active: bool | None
    delta_t_k: float | None
    thermal_power_estimate_w: float | None
    gas_power_w: float | None
    gas_energy_kwh: float | None
    issues: tuple[str, ...] = ()
    pump_running: bool | None = None
    state_number: int | None = None


@dataclass(frozen=True)
class HeatPumpResult:
    run_state: str
    electrical_power_w: float | None
    electrical_power_source: str | None
    heating_available: bool
    issues: tuple[str, ...] = ()


@dataclass(frozen=True)
class CopResult:
    value: float | None
    raw: float | None
    thermal_power_w: float | None
    electrical_power_w: float | None
    airflow_m3h: float | None
    samples: int
    gate_reasons: tuple[str, ...] = ()
    cycle_cop: float | None = None  # heat over electricity of the last whole on/off cycle, while it is fresh


@dataclass(frozen=True)
class DefrostResult:
    suspected: bool
    kind: str  # none | cycle | persistent
    indicators: tuple[str, ...]
    cycles_last_90min: int
    block_reason: str | None  # set when the Midea should be locked out for heating
    block_until_ts: float | None


@dataclass(frozen=True)
class EconomicsResult:
    gas_cost_per_kwh_thermal: float | None  # None, like the break-even, when the prices cannot be used
    heat_pump_cost_per_kwh_thermal: float | None
    break_even_cop: float | None
    cheaper_source: str
    saving_pct: float | None
    pending_source: str | None = None  # where a price from a sensor points, not yet held long enough
    pending_since_ts: float | None = None


@dataclass(frozen=True)
class SafetyResult:
    state: SafetyState
    issues: tuple[str, ...]
    frost_rooms: tuple[str, ...]


@dataclass(frozen=True)
class HeatPumpCommand:
    """What the Midea controller wants (Phase 7). In shadow mode it is only published."""

    plan: str  # heat | off | hands_off | disabled
    action: str  # none | start | stop | adjust
    hvac_mode: str | None
    target_temp: float | None
    fan_mode: str | None
    load: str | None  # eco | boost | learning
    reason: str
    blockers: tuple[str, ...] = ()
    waiting: str | None = None  # min_run_time / min_off_time / rate_limit
    delivers: bool = True  # False while a served room lags and the boiler adds the peak (the unit stays at its least speed)
    manual_until_ts: float | None = None  # a change by hand is respected until then
    manual_by: str | None = None  # and who made it (engines/hand.py)
    not_carried_out: int = 0  # commands in a row the unit did not carry out, though nobody touched it
    starts_soon: bool = False  # off, but it is what heats its rooms: it starts once one is far enough below its target


@dataclass(frozen=True)
class BoilerCommand:
    """Plan for the boiler: a SetMode telegram over ebusd, or flow and heating for its entities. Sent only in active mode."""

    plan: str  # heat | block | hands_off | disabled
    send: bool  # a SetMode telegram is due this cycle
    payload: str | None
    flow_setpoint: float | None
    disable_hc: bool
    reason: str
    curve_flow: float | None = None
    # while the heating is blocked: the flow the next heating run begins with, the curve and what was learned
    next_flow: float | None = None
    offset_k: float = 0.0  # what the learning adds at the current outdoor temperature
    offset_level_k: float = 0.0  # its level part, added at every outdoor temperature
    offset_slope_k: float = 0.0  # its slope part, added in full at -10 °C
    blockers: tuple[str, ...] = ()
    waiting: str | None = None
    spread_k: float | None = None  # smoothed flow/return spread while the boiler heats
    learning_phase: str = "paused"  # learning | refining | paused
    adjustments_last_day: int = 0
    moved_last_day_k: float = 0.0  # by how much those steps moved the curve, both directions added up
    # sent above the curve as the boiler cycles at its own limit (engines/boiler_limit.py), and its mean flow
    limit_comp_k: float = 0.0
    flow_mean_c: float | None = None
    limit_learned: dict[str, float] | None = None  # what it begins with, per room's line and outdoor band
    last_adjust_reason: str | None = None
    hot_water: bool = False  # hot water recognised within the last minutes
    hot_water_seen_ts: float | None = None
    # what is sent about hot water (engines/hot_water.plan); None while nothing is sent
    hot_water_plan: str | None = None
    legionella_chosen: bool = False  # a day for the legionella run is chosen
    legionella_last_run_ts: float | None = None
    legionella_last_peak_c: float | None = None
    legionella_last_result: str | None = None
    warm_start: bool = False  # the boiler's warm start burns or just burnt (its heating blocked): hot water gas
    held_back: str | None = None  # a learning step that is due but cannot be taken, e.g. at the flow minimum
    burner_share: float = 0.0  # share of the last hour the burner ran for the heating (0..1)
    burner_starts_last_hour: int = 0
    starts_today: int = 0  # the heating burner's starts since local midnight
    starts_source: str | None = None  # what they are counted from (boiler_learning.burner_source)
    burner_heating: bool = False  # the burner runs for the heating now, by the same sign the starts are counted from
    short_runs_may_be_missed: bool = True  # a burn under a minute may fall between two readings
    calling_rooms: int = 0  # rooms that really ask the boiler for heat (not the ones heating along)
    rooms_total: int = 0  # rooms whose radiator could take heat right now
    spread_rule: str | None = None  # active | blocked_few_rooms, None while the heating is not released
    load_class: str | None = None  # how many rooms call: single | few | majority, None while no room calls
    flow_set_by: str | None = None  # the room whose line sets the flow
    # the flow each room that wants heat would ask for by itself (curve, its line, its boosts), while the boiler heats
    room_flows: dict[str, float] | None = None
    # the flow those rooms measure theirs against: what is sent, less what is sent for the boiler's own limit
    flow_for_rooms: float | None = None
    # the calling rooms that need less than that and rise as planned: their valves may open in part (valve_plan.flow_share)
    throttle_rooms: tuple[str, ...] = ()
    # ... and those that need less as well but fell behind, their valves fully open for it (engines/flow_throttle.py)
    throttle_behind: tuple[str, ...] = ()
    heat_up_k: dict | None = None  # each room's heat-up extra: in force now, or where its next heat-up starts
    heating_up: tuple[str, ...] = ()  # the rooms whose heat-up adds to the flow now
    curve_by_load: dict | None = None  # the line of each load class: correction now, level, slope, found, hours
    # the room that drove the flow in the last seven days, and the one of three weeks if it is a clear bottleneck
    # (engines/flow_driver.py)
    flow_driver: dict | None = None
    flow_driver_clear: dict | None = None
    slow_capped: tuple[str, ...] = ()  # rooms that may heat up slowly, held to the other rooms' flow now


@dataclass(frozen=True)
class RoomCommand:
    """Setpoint plan for a room thermostat."""

    room: str
    plan: str  # set | hold | hands_off | disabled
    target: float | None
    send: bool
    reason: str
    thermostat_target: float | None = None  # what the thermostat currently has
    lead_k: float = 0.0  # how far `target` lies above the room's own target (heat_call.lead_k)


@dataclass(frozen=True)
class Reason:
    """One reason of a decision: a code plus the values its text needs.

    The text itself is rendered per language in `texts.py`, so the engines stay
    free of wording and Home Assistant can show German or English.
    """

    code: str
    params: tuple[tuple[str, Any], ...] = ()

    def param(self, key: str, default: Any = None) -> Any:
        return dict(self.params).get(key, default)


def reason(code: str, **params: Any) -> Reason:
    return Reason(code, tuple(params.items()))


@dataclass(frozen=True)
class Advice:
    source: Source
    reasons: tuple[Reason, ...]
    blocked: dict[str, str] = field(default_factory=dict)
