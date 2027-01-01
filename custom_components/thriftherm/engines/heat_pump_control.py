"""Midea controller (Phase 7): decides heat on/off, setpoint and fan for the Midea.

Pure logic, no Home Assistant import. The same decision runs in shadow mode
(published and logged only) and in active mode (sent to the climate entity),
so a shadow period shows exactly what active control would have done.

Principles
* Hands off whenever the user runs the Midea manually (cool, dry, fan only,
  auto) or changed our settings: cooling never collides with heating. Who
  changed a setting comes from Home Assistant (engines/hand.py): a person or an
  automation counts at once, a change at the unit itself once the unit has had
  time to settle. A unit that merely differs from what was sent, with nobody
  having touched it, did not carry the command out and gets it again. A change
  by hand is respected for as long as one on a room thermostat.
* Blockers (safety fallback, mode, outdoor limit, icing lockout, error code)
  stop a run immediately. Comfort-driven stops respect the minimum run time,
  restarts the minimum off time.
* A unit is never switched from heating straight to off: it first runs its fan
  alone for a quarter of an hour (parameter), which blows the heat left in the
  coil into the rooms, and is switched off after that. Out of a long rest, its
  fan running all along, it is switched off at once.
* Hold at minimum, the rooms decide the rest (2026-10-30). The Midea regulates on
  its own reading where it stands, not on the served rooms, so its setpoint does
  one job only: it holds the compressor at its least speed. Set a degree below its
  own reading (`AIM_K`), a PortaSplit ran the night of 2026-10-29/30 at 24 Hz,
  about 340 W and a COP of 3.4-3.6, and the rooms drifted slowly instead of rising;
  a degree above it, its own controller climbed to 600-690 W and the rooms rose a
  degree an hour. The setpoint is set once per phase (a start, a resume, a
  takeover, the end of a quick heat-up) and then held: a room target that changes
  sends nothing, and while no room is short a reading that rises never raises it
  (that chase cost 20 beeps that night). It is set anew only where the unit stopped
  itself while a room is short, its reading fell well below the setpoint (`CAP_K`),
  or, while a room is short, rose to where it would stop itself (2026-11-02).
* The coldest served room decides run or rest. Half a degree above its target
  the unit rests at the lowest setpoint, in heat mode: from there it restarts
  softly, where every start from off or fan only boosted to 60-79 Hz. At its
  target the unit heats again. A unit in a room too cold to rest by setpoint is
  stopped instead, and one the lowest setpoint does not stop as well. Gas cheaper
  while a room is still wanted warm, it rests alike, as it will be wanted again
  soon (2026-11-02), and is switched off once gas stayed cheaper for an hour.
* More power comes only from a quick heat-up (30 °C and the fan high), a little
  more from a drying (see below). A served room that lags lets the boiler add the
  peak (`delivers`), and the unit stays at its least speed: above it the extra
  heat costs more than the boiler's. Only without a boiler, or in the mode "heat
  pump only", is the unit set higher, half a degree at a time.
* A quick heat-up and the drying of a room turn the fan up, the drying to the
  strongest stage the unit has, never down from a stronger one. Once neither
  applies any more the fan gets back the stage it was turned up from, as long as
  it still shows the one it was turned up to; a stage somebody chose meanwhile is
  left alone. Apart from that only a start and a newly chosen stage of normal operation
  set the fan: a stage chosen by hand stays.
  Stages are sent as the unit spells them ("Auto" for "auto"). A drying never rests:
  its setpoint goes `DRYING_LEAD_K` above the unit's own standing reading at once (running, less
  `READING_JUMP_K`), also with the compressor standing, and is held for the drying, set anew only where the unit stops
  itself. At its end the unit goes straight back to its least speed (2026-11-02). Fallen out at
  its ceiling it heats again only `DRYING_CEILING_HYSTERESIS_K` below it, out of a rest after the
  minimum pause.
* In normal operation the fan has the stage chosen in the options ("auto" unless
  chosen otherwise): a start sets it, a turn up gives it back, and a unit still on
  the stage it was given before gets the one chosen now, once. One chosen by hand stays.
* Economics come from the advisor (measured COP, else learned/prior estimate).
  Rarely visited outdoor-temperature bins get short learning runs when the
  estimate is close to break-even, so the COP map can learn cold conditions.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, replace

from ..const import (
    CTRL_ACTIVE,
    CTRL_OFF,
    HEAT_PUMP_FAN_ONLY,
    HEAT_PUMP_PLAN_DISABLED,
    HEAT_PUMP_PLAN_HANDS_OFF,
    HEAT_PUMP_PLAN_HEAT,
    HEAT_PUMP_PLAN_OFF,
    HEAT_PUMP_UNAVAILABLE,
    MODE_BOILER_ONLY,
    MODE_HEAT_PUMP_ONLY,
    MODE_OFF,
    SAFETY_FALLBACK,
    SOURCE_BOTH,
    SOURCE_HEAT_PUMP,
)
from . import hand, push
from .common import as_dict, as_float, round_half
from .defrost import ECONOMIC_LOCKOUT
from .heat_pump import USER_STATES
from .rest_or_off import RestOrOff
from .safety import HEAT_PUMP_DROPOUT_S
from ..models import HeatPumpCommand, HeatPumpState, Parameters, RoomResult

# Split heat pumps typically refuse heating setpoints below 17 °C and report the
# clamped value back, which would look like a user change and hand the unit over for the
# time a change by hand is respected (Parameters.manual_hold_s).
SETPOINT_MIN = 17.0
SETPOINT_MAX = 30.0
SETPOINT_STEP = 0.5  # what is sent unless the unit names a coarser step of its own
ADJUST_MIN_INTERVAL_S = 600.0
ADJUST_MIN_STEP_K = 0.5
RATE_TOO_SLOW_K_H = 0.3
CYCLES_S = 300.0  # a few cycles: what is judged at a time is seen by then
LEARNING_MIN_RATIO = 0.85  # estimate must be at least 85 % of break-even
DRYING_MAX_OVERSHOOT_K = 1.5  # drying keeps asking for heat, but not without a ceiling
# Fallen out at its ceiling, a drying heats again only this far below it (review 2026-11-02: 23.6 / 23.4 °C for a
# target of 22 set the unit to 21, 25, 21, 25 ... every minute, each at once).
DRYING_CEILING_HYSTERESIS_K = 0.5
# During a drying the setpoint is this far above its own reading, held for the drying. Seen 2026-10-30 16:54: "Dry now" left
# the setpoint at 20.5 with the compressor standing, nothing was sent; set to 22 by hand it ran at about 30 Hz and 350-430 W.
DRYING_LEAD_K = 3.0
LEARNING_REPEAT_S = 24 * 3600.0
LEARNING_RUN_S = 3600.0
MANUAL_DETECT_GRACE_S = 120.0  # a unit may take this long to show what it was sent
# After a restart the room sensors report a minute or two late, and a running unit is not stopped
# for rooms that are merely not known yet. Ten minutes is ample for that. A sensor that is still
# silent then has failed, and its room must not hold the unit on for good.
ROOM_DATA_GRACE_S = 600.0
NOT_CARRIED_OUT = "not_carried_out"  # the unit differs from our command, and nobody touched it
SETTLING = "unit_settling"  # it differs, and it is too early to say why
RETRY_MAX_S = 3600.0  # a command the unit keeps ignoring is repeated ever more rarely, up to this
FAN_ECO = "auto"
# The fan stage of normal operation is an option (Parameters.heat_pump_fan_stage, 2026-10-30). Measured 2026-10-13,
# "full" gave about 7 % more heat than "auto" at the same power, and "auto" turns slower than "silent" at low load;
# more air also carries more of the heat through the hoses into the served rooms. It is louder, so "auto" stays
# the default. "full" is the strongest stage the unit has (FAN_STRONGEST), and a stage it does not offer is "auto".
FAN_BOOST = "high"
# Drying a room wants the most air a unit can move: it carries the damp out and dries the walls,
# whether the unit heats at the moment or not. Left on "auto", a unit that has reached its
# setpoint turns its fan down to the least. Makers name the top stage differently; the first of
# these a unit offers is taken.
FAN_STRONGEST = ("full", "turbo", "max", "strong", "high")
# targets that mean "nobody wants this room warm": the unit is not run for them. The night setback
# is not among them: the rooms then decide at the setback temperature.
HEAT_PUMP_COOLING_REASON = "heat_pump_cooling"
CANNOT_HEAT = "cannot_heat"  # its modes lack "heat"
RESTING_REASONS = ("mode_away", "away_humidity_guard", "mode_off_frost_protection", "cooling_season", HEAT_PUMP_COOLING_REASON)

# ---- hold at minimum (measured on a PortaSplit 2026-10-20 to 2026-10-30, 148 compressor events) ----
# Setpoint minus its own reading while the compressor runs. From -1.5 to -0.5 it held 24 Hz and 342 W;
# -1.0 ran 620 minutes without a stop, -1.5 stopped after about 4 minutes (it stops at about -1.75).
# A constant, not learned (2026-10-30): two short stops of its own in a row raised it by half a degree,
# meant for units with less hysteresis. On the owner's PortaSplit those stops come from the office warming
# (a PC of up to 460 W), so it would have learned -0.5 for good, and every start would boost to 60-79 Hz.
AIM_K = -1.0
# Its own reading rises this much once the compressor runs (median 1.42 of 48 restarts), and falls as
# much within 4-5 minutes of a stop: the reading sits in the still air at the coil.
READING_JUMP_K = 1.5
# A start or a resume is set the aim plus this jump above its standing reading: half a degree with AIM_K.
# A degree and more above it, a start boosted to 60-79 Hz within 1-3 minutes.
# Setpoint minus its own reading while it runs, at most (0 and +0.5 gave 28 Hz; +1.0 gave 48 Hz and 624 W),
# ... and while a room lags with no boiler to help.
CAP_K = 0.5
CAP_LIFT_K = 1.5
CAP_HOLD_S = 600.0  # above the cap this long with the compressor running: set anew from its reading
# It stops itself at about 1.75 above its setpoint (in half degrees: at +2.0 within 0-6 minutes, at +1.5 after 44 minutes
# or not at all). Seen 2026-10-31 03:09-03:55: five stops of its own in 46 minutes at setpoint 19 while the office warmed,
# 2026-11-01 19:30 one after 41 minutes at +1.5. While a room is short, its reading this long `READING_JUMP_K` above the
# setpoint, or `UNIT_HYSTERESIS_K` above at once, sets it anew a degree below its reading: one beep, no stop.
READING_HIGH_S = 300.0
REST_ABOVE_K = 0.5  # the coldest served room this far above its target: the unit rests
RESUME_AT_K = 0.0  # ... and at its target it heats again
# A rest by setpoint needs its own reading this far above the lowest setpoint: it stops at about
# 1.75-2 degrees above its setpoint. In a colder room it is stopped by mode instead.
UNIT_HYSTERESIS_K = 2.0
REST_FAILSAFE_S = 900.0  # its compressor still runs this long after the lowest setpoint went out: stopped by mode
# Gas cheaper while a room still wants heat: the unit rests at the lowest setpoint in heat mode, as for warm rooms, and is
# switched off only once gas stayed cheaper this long. Seen 2026-10-31 04:35-06:45: each stop for "gas cheaper" ended in a
# start from fan only or off at 67-74 Hz and 1.0-1.1 kW, four in two hours, with the bathroom at 19.9/20 each time. Resting
# costs 9 W more than off: a hard start (60-105 Wh) is worth 7-12 hours of it. An hour was as long as the last cycle's COP
# counted then, which flipped the economics with the mode: in heat its 2.3-2.7, in off the learned 3.0-4.0. Since
# 2026-11-02 that COP decides nothing (heat_pump_tracking.HeatPumpTracker.cop).
ECON_REST_MAX_S = 3600.0
STAND_S = 300.0  # its compressor at 0 Hz this long: the unit stopped itself (its shortest restart came after 5.4 min)
# A room `LAG_BELOW_K` short and its compressor still standing this long after the last setpoint: set `CAP_LIFT_K` above its reading.
# After a longer rest half a degree and a degree above it do not start it: four hours in the night of 2026-11-02/03, 26 and 21 minutes
# on 2026-11-04. A degree and a half did within 30 seconds, at 28 Hz that day and at 62 and 67 Hz on 2026-11-03: a start that may be
# harder for a minute or three, against a room left short.
WAKE_S = 300.0
WAKE_HELPED_S = 1800.0  # ... while the boiler carries the room there is no hurry for a start that may be hard
# Its reading falls with its speed for a while after a higher speed, and the setpoint taken from it is left too high, within the cap.
# 2026-11-04: from 22 at 50 Hz to 21 in 11 minutes and 20.5 in 36, 28 to 36 Hz for hours. Set once more this long after the way down,
# with its compressor running this long: right after a start its reading does not show the jump yet. A wake has the same end.
SETTLE_S = 900.0
SETTLE_DOWN_K = 1.0  # ... and set lower only where that is a degree and more: the setpoint at or above its reading
# A defrost stops the compressor and its own reading falls to 15.5-17.5 °C: nothing is set anew
# during it and for this long after it.
DEFROST_HOLD_S = 900.0
# Off for this long its own reading stands still (1.9 degrees above the intake sensor, seen
# 2026-10-28): a start is measured from the intake sensor then.
STALE_OFF_S = 1800.0
PREHEAT_JUDGE_S = 1800.0  # a preheat is judged for "behind" only after this long: a trend needs time
BEHIND_MARGIN_K = 0.1  # projected to its comfort start this far below its target: behind
BOOST_C = 30.0  # quick heat-up
LATCH_ABOVE_TARGET_MAX_K = 3.0  # a setpoint held never more than this above the warmest wanted target (a stuck reading)
# A served room this far below its target that barely rises (RATE_TOO_SLOW_K_H) for this long lags.
# Tuned in the simulation of 2026-10-20 to 2026-10-30: at 0.3 K and 20 minutes the rooms missed their
# comfort target by 0.3 K and more for 249 minutes in ten days, at 0.2 K and 10 minutes for none.
LAG_BELOW_K = 0.2
LAG_S = 600.0
# "Warm up slower" with a boiler: it helps a served room only this far below its target (comfort, setback or away),
# or a preheat projected this far short of its comfort start, and then until the room is there. Simulated
# 2026-10-30 on 10 recorded days of the owner's flat (comfort 21, setback 20): plain "slower" left the rooms
# 0.3-0.6 degrees below target on average and up to 1.7 in frost; with this floor they sat 0.13-0.18 below,
# at 2.07 instead of 2.14 EUR a day for "boiler helps", with 2-4 boiler runs of about 40 minutes a day instead of
# 5-9 of about 15. Ending the help at the floor less a band instead gave many 10-minute boiler runs, a floor of
# 1.0 or more never helped in mild weather, and setback rooms mattered only in frost (about 0.02 EUR a day).
# A preheating room counts by its projection only: a degree below as it begins, the floor would help every preheat.
SLOWER_FLOOR_K = 0.5
# A start from off boosts to 60-79 Hz within 1-3 minutes (seen 2026-10-20 to 30): its heat-up rates count
# from this long after the compressor started, at the least speed a preheat plans with.
SETTLED_RUN_S = 600.0
# With a central heat source a served room on the frost list this long without a break is heated by the unit as without
# one: district heating Thriftherm does not control may be off for the summer, a boiler may fail or stand on its own knob.
FROST_RESERVE_S = 1800.0
# After a change of season a start waits the minimum pause or the fan run-on, whichever is longer, and this
# (docs/PHASE12_COOLING.md §2.5; engines/heat_pump_cooling.py the other way round).
SEASON_SWITCH_PAUSE_EXTRA_S = 600.0

# restored as they are, anything that is not a number becomes None
_STORED_FLOATS = (
    "manual_until_ts", "running_since_ts", "stopped_since_ts", "last_command_ts", "last_target",
    "learning_until_ts", "fan_until_ts", "lagging_since_ts", "phase_since_ts", "push_k", "works_since_ts",
)


@dataclass(frozen=True)
class ControlMemory:
    """Controller state carried between cycles (persisted by the coordinator)."""

    running_since_ts: float | None = None
    stopped_since_ts: float | None = None
    last_command_ts: float | None = None
    last_hvac_mode: str | None = None
    last_target: float | None = None  # the setpoint sent last; while it runs the one held (latched)
    learning_until_ts: float | None = None
    learning_bins: tuple[tuple[int, float], ...] = ()  # (outdoor bin, last learning run ts)
    manual_until_ts: float | None = None
    manual_by: str | None = None  # who made the change by hand that is respected until then (engines/hand.py)
    # what protected the unit when that change was made (`_kind`): chosen over it, it does not stop the unit in that time
    manual_over: tuple[str, ...] = ()
    not_carried_out: int = 0  # commands in a row the unit did not carry out though nobody touched it; not stored
    fan_until_ts: float | None = None  # the unit runs its fan on until then, then it is switched off
    # the fan stage a drying or a quick heat-up turned the fan up from, to put back afterwards; None: not turned up
    fan_turned_up_from: str | None = None
    # ... and the stage it was turned up to: put back only while the unit still shows that one
    fan_turned_up_to: str | None = None
    # since when a served room lags, and whether the boiler adds the peak for it (`delivers` is False then)
    lagging_since_ts: float | None = None
    boiler_helps: bool = False
    resting: bool = False  # the unit rests at the lowest setpoint, in heat mode
    # not stored: it was switched off instead of resting through a long pause (preview), and says so until it starts again
    off_for_pause: bool = False
    # without a boiler to help: the setpoint was set higher for a lagging room, and stays so until every room is there
    lifted: bool = False
    phase_since_ts: float | None = None  # start of the current run or rest; None: not set since it was taken over
    # the fan stage of normal operation the unit was given last; None: "auto", what every start set before the option
    fan_normal: str | None = None
    drying_held: bool = False  # the setpoint is a drying's (`DRYING_LEAD_K` above its reading), not the least speed's
    # not stored: when its last stop of its own was answered (a setpoint sent or not), since when its reading
    # is below the setpoint by more than the cap, and until when a defrost holds the setpoint
    stop_noted_ts: float | None = None
    above_cap_since_ts: float | None = None
    defrost_until_ts: float | None = None
    econ_rest_since_ts: float | None = None  # not stored: since when it rests for gas cheaper while a room wants heat
    reading_high_since_ts: float | None = None  # not stored: since when its reading is `READING_JUMP_K` above the setpoint
    came_down_ts: float | None = None  # not stored: when a higher speed ended, to set the setpoint once more after `SETTLE_S`
    # since when each served room has been on the frost list without a break: (room, ts), for the frost reserve
    frost_since: tuple[tuple[str, float], ...] = ()
    # cooling (engines/heat_pump_cooling.py): set lower for a room that stays too warm; resting for a room below the floor
    cool_lifted: bool = False
    cool_floor_hold: bool = False
    cool_warm_since_ts: float | None = None  # not stored: since when a served room stays too warm
    cool_blind_since_ts: float | None = None  # not stored: since when no room counts for a missing reading alone
    # "air conditioner pushes first" (engines/push.py): the push summed up, when it was stepped last (not stored), and since
    # when the outdoor unit draws next to nothing (not stored)
    push_k: float | None = None
    push_step_ts: float | None = None
    idle_since_ts: float | None = None
    stopped_ts: float | None = None  # not stored: when it last went from working to idle
    meter_gone_ts: float | None = None  # not stored: since when the meter of the outdoor unit gives no reading
    push_more_k: float = 0.0  # not stored: what stops of its own in this run have added
    works_since_ts: float | None = None  # since when the outdoor unit draws what a compressor does: stored, or a reload in a
    # run began its minimum run anew (seen in use: a warm room heated on, 1.2 degrees above its target)

    def to_storage(self) -> dict:
        # The run state is persisted too: after a restart mid-run the controller must
        # still know it started the unit, or no blocker and no "target reached" stops it.
        return {
            "learning_bins": [list(x) for x in self.learning_bins],
            "manual_until_ts": self.manual_until_ts,
            "manual_by": self.manual_by,
            "manual_over": list(self.manual_over),
            "running_since_ts": self.running_since_ts,
            "stopped_since_ts": self.stopped_since_ts,
            "last_command_ts": self.last_command_ts,
            "last_hvac_mode": self.last_hvac_mode,
            "last_target": self.last_target,
            "learning_until_ts": self.learning_until_ts,
            "fan_until_ts": self.fan_until_ts,
            "fan_turned_up_from": self.fan_turned_up_from,
            "fan_turned_up_to": self.fan_turned_up_to,
            "lagging_since_ts": self.lagging_since_ts,
            "boiler_helps": self.boiler_helps,
            "resting": self.resting,
            "lifted": self.lifted,
            "phase_since_ts": self.phase_since_ts,
            "fan_normal": self.fan_normal,
            "drying_held": self.drying_held,
            "frost_since": dict(self.frost_since),
            "cool_lifted": self.cool_lifted,
            "cool_floor_hold": self.cool_floor_hold,
            "push_k": self.push_k,
            "works_since_ts": self.works_since_ts,
        }

    @classmethod
    def from_storage(cls, data: dict | None) -> ControlMemory:
        data = as_dict(data)
        stored_bins = data.get("learning_bins")
        bins: list[tuple[int, float]] = []
        for item in stored_bins if isinstance(stored_bins, (list, tuple)) else ():
            try:
                bins.append((int(item[0]), float(item[1])))
            except (TypeError, ValueError, LookupError, OverflowError):  # a mapping, a short list, "inf": dropped
                continue
        mode = data.get("last_hvac_mode")
        by = data.get("manual_by")
        over = data.get("manual_over")
        fan, fan_to, normal = data.get("fan_turned_up_from"), data.get("fan_turned_up_to"), data.get("fan_normal")
        stored_frost = data.get("frost_since")
        frost_since = tuple(
            (key, ts) for key, ts in ((k, as_float(v)) for k, v in as_dict(stored_frost).items()) if isinstance(key, str) and ts is not None
        )
        return cls(
            learning_bins=tuple(bins),
            fan_turned_up_from=fan if isinstance(fan, str) else None,
            fan_turned_up_to=fan_to if isinstance(fan_to, str) else None,
            fan_normal=normal if isinstance(normal, str) else None,
            last_hvac_mode=mode if isinstance(mode, str) else None,
            manual_by=by if by in hand.SHOWN else None,
            manual_over=tuple(k for k in over if isinstance(k, str)) if isinstance(over, (list, tuple)) else (),
            boiler_helps=data.get("boiler_helps") is True,
            resting=data.get("resting") is True,
            lifted=data.get("lifted") is True,
            drying_held=data.get("drying_held") is True,
            frost_since=frost_since,
            cool_lifted=data.get("cool_lifted") is True,
            cool_floor_hold=data.get("cool_floor_hold") is True,
            **{key: as_float(data.get(key)) for key in _STORED_FLOATS},
        )

    def fresh_run_state(self) -> ControlMemory:
        """Keep what was learned, forget what a previous (possibly simulated) run left behind.

        A fan run-on stays on record. Forgotten in the middle of it (the control switched to
        planning and back), the unit's fan only was taken for somebody ventilating and left on
        for good. Whether the unit really is in it shows in the next cycle: one that is not is
        left as it is found.
        """
        run_on = self.fan_until_ts is not None
        return ControlMemory(
            learning_bins=self.learning_bins,
            fan_until_ts=self.fan_until_ts, stopped_since_ts=self.stopped_since_ts if run_on else None,
            frost_since=self.frost_since,  # what the rooms did, not what a run left behind
        )


@dataclass(frozen=True)
class ControlInputs:
    now_ts: float
    control_mode: str
    op_mode: str
    heat_pump: HeatPumpState
    run_state: str
    rooms: tuple[RoomResult, ...]  # rooms served by the Midea
    advice_source: str
    blocked_reason: str | None  # advisor/defrost block (not the user-mode ones)
    safety_state: str
    outdoor_c: float | None
    expected_cop: float | None
    break_even_cop: float | None  # None when the prices cannot be used
    outdoor_bin: int | None
    bin_learned: bool
    params: Parameters
    cheaper: bool = False  # the heat pump is the cheaper source right now, whether or not a room calls
    started_ts: float | None = None  # when the control itself began (Home Assistant started, the entry was loaded)
    defrosting: bool = False  # a defrost is suspected right now (engines/defrost.py)
    # False without a boiler, in the mode "heat pump only", and where the option for a shortfall is "heat pump runs higher"
    # or "heat pump alone"
    boiler_can_help: bool = True
    may_lift: bool = True  # without the boiler's help the unit is set higher for a lagging room; False: "warm up slower", "heat pump alone"
    # "warm up slower" with a boiler: it helps only from SLOWER_FLOOR_K below a target, not for a room that merely lags
    help_at_floor: bool = False
    boiler_held: bool = False  # signs of a boiler fault hold back a new release: the unit heats whatever is cheaper
    # Without a central heat source (system type "none") the unit is the only heat Thriftherm controls: it holds the away
    # and the frost protection temperature, and heats the rooms below the frost limit (engines/safety.py) in every mode.
    has_heat_source: bool = True
    frost_rooms: tuple[str, ...] = ()
    heat_pump_gone_s: float | None = None  # how long the unit has been away; None: not away, or not known how long
    # The safety fallback comes only from room temperatures that have not arrived since the start: no blocker then
    safety_pending: bool = False
    # when the season was switched back to heating (docs/PHASE12_COOLING.md §2.5); None: no cooling, nothing to wait for
    season_since_ts: float | None = None
    # preview "switch off instead of resting when the pause will be long" (engines/rest_or_off.py); None: not switched on
    rest_or_off: RestOrOff | None = None
    # "air conditioner pushes first": the setpoint follows the room, and the boiler helps only a room lagging on (engines/push.py)
    push: bool = False
    rises: Mapping[str, float | None] | None = None  # how fast each room rises since the run began (push.rise_since); None: the trend
    push_level: str = "normal"  # how hard it pushes, a choice per unit (push.LEVELS)
    group_power_w: float | None = None  # what its outdoor unit draws, by its meter; None: not known
    compressor_shared: bool = False  # another unit of its outdoor unit heats too: the compressor runs on without this one


def to_step(value: float, step: float | None) -> float:
    """A setpoint the unit takes as it is: in half degrees, or in the unit's own step where that is coarser.

    A unit that takes whole degrees shows 22 °C for the 21.5 °C it was sent, which reads as a command
    it did not carry out, again and again. Halves go up, as such a unit rounds them itself.
    """
    if step is None or step <= SETPOINT_STEP:
        return round_half(value)
    return math.floor(value / step + 0.5) * step


def _intake(heat_pump: HeatPumpState) -> float | None:
    return heat_pump.intake_temp.value_or_none if heat_pump.intake_temp.valid else heat_pump.indoor_temp


def ref_reading(unit: HeatPumpState, mem: ControlMemory, now: float) -> float | None:
    """The reading a setpoint is measured from: its own, or the intake sensor where its own stands still.

    Off for half an hour and more its own reading no longer moves (seen 2026-10-28: 1.9 degrees above the
    intake sensor beside it). Without the intake sensor its own reading counts after all, and the other way round.
    """
    off_long = unit.hvac_mode not in ("heat", "fan_only") and (
        mem.stopped_since_ts is None or now - mem.stopped_since_ts >= STALE_OFF_S
    )
    if off_long or unit.indoor_temp is None:
        return _intake(unit)
    return unit.indoor_temp


def runs(unit: HeatPumpState) -> bool:
    """Its compressor runs. Not known (no frequency shown) counts as not running."""
    return unit.compressor_hz is not None and unit.compressor_hz > 0


def may_run(unit: HeatPumpState) -> bool:
    """Its compressor runs, or may: a unit in heat mode that shows no frequency (any climate entity without Midea's).

    Such a unit is held as a running one (review 2026-10-30): taken for standing, it was left at the setpoint of a
    start, half a degree above its running reading, and after a quick heat-up far above it, its fall never set anew.
    Whether it stopped itself it cannot tell: its own thermostat restarts it.
    """
    return runs(unit) or (unit.compressor_hz is None and unit.hvac_mode == "heat")


def compressor_heats(unit: HeatPumpState, mem: ControlMemory, active: bool) -> bool:
    """Its compressor heats its rooms, as far as can be told: what its rooms' heat-up and cool-down learning asks.

    A unit that shows no frequency counts as heating in heat mode, except in a rest of ours at the lowest
    setpoint (review 2026-10-30: held at its least speed it is in heat mode nearly all season, and its rooms
    never learned how fast they cool). A rest only planned sets nothing, so its own thermostat decides then.
    """
    if unit.hvac_mode != "heat":
        return False
    if unit.compressor_hz is not None:
        return unit.compressor_hz > 0
    return not (active and mem.resting)


def stood_s(unit: HeatPumpState, now: float) -> float | None:
    """How long its compressor has stood: 0 while it runs, None where the unit shows no frequency.

    From the samples of the last half hour; a compressor that stood all along stood at least that long.
    """
    if unit.compressor_hz is None:
        return None
    if unit.compressor_hz > 0:
        return 0.0
    last_ran = max((s.ts for s in unit.history if s.compressor_hz is not None and s.compressor_hz > 0), default=None)
    stood = [s.ts for s in unit.history if last_ran is None or s.ts > last_ran]
    return max(now - min(stood, default=now), 0.0)


def ran_s(unit: HeatPumpState, mem: ControlMemory, now: float) -> float | None:
    """How long its compressor has run: 0 while it stands. From the samples of the last half hour; a compressor that
    ran all along ran at least that long. Where the unit shows no frequency, the run or rest of ours under way, None
    where none was set (docs/PHASE12_COOLING.md §20.3)."""
    if unit.compressor_hz is None:
        return None if mem.phase_since_ts is None else max(now - mem.phase_since_ts, 0.0)
    if unit.compressor_hz <= 0:
        return 0.0
    last_stood = max((s.ts for s in unit.history if s.compressor_hz is not None and s.compressor_hz <= 0), default=None)
    ran = [s.ts for s in unit.history if s.compressor_hz and s.compressor_hz > 0 and (last_stood is None or s.ts > last_stood)]
    return max(now - min(ran, default=now), 0.0)


def stopped_ts(unit: HeatPumpState) -> float | None:
    """When its compressor stopped, as far as its samples show it: None where none shows it running.

    Its age in `stood_s` then moves along with the samples, and after a restart begins with them: that is no new stop.
    """
    last_ran = max((s.ts for s in unit.history if s.compressor_hz is not None and s.compressor_hz > 0), default=None)
    if last_ran is None:
        return None
    return min((s.ts for s in unit.history if s.ts > last_ran), default=None)


def _held(value: float | None, unit: HeatPumpState, rooms: tuple[RoomResult, ...], lead: float = 0.0) -> float | None:
    """A setpoint to hold, in the unit's step: above the lowest one (that is the rest), below a quick heat-up's,
    and never far above the warmest wanted target (a reading stuck high), by `lead` more for one set above its reading."""
    if value is None:
        return None
    step = max(SETPOINT_STEP, unit.target_temp_step or 0.0)
    top = BOOST_C - step
    targets = [r.target for r in wanted_rooms(rooms)]
    if targets:
        top = min(top, max(targets) + LATCH_ABOVE_TARGET_MAX_K + lead)
    # ... and never below the lowest one for that: with every wanted target under 14 °C the cap went under what a unit
    # takes, and "heat, 15 °C" was refused after its mode had gone out (review 2026-11-13)
    return to_step(max(min(max(value, SETPOINT_MIN + step), top), SETPOINT_MIN), unit.target_temp_step)


def latch_running(own: float | None, unit: HeatPumpState, rooms: tuple[RoomResult, ...]) -> float | None:
    """The setpoint of a unit whose compressor runs: its own reading plus the aim, a degree below it."""
    return _held(None if own is None else own + AIM_K, unit, rooms)


def latch_start(reading: float | None, unit: HeatPumpState, rooms: tuple[RoomResult, ...]) -> float | None:
    """The setpoint of a unit whose compressor stands: half a degree above its reading.

    Once it runs its reading jumps by about 1.5 degrees, and the setpoint then sits about a degree below
    it, where `latch_running` would set it. Set further above, a start boosts to 60-79 Hz.
    """
    return _held(None if reading is None else reading + AIM_K + READING_JUMP_K, unit, rooms)


def latch_now(
    unit: HeatPumpState, mem: ControlMemory, now: float, rooms: tuple[RoomResult, ...], frozen: bool = False
) -> float | None:
    """The setpoint a phase is set to once (a takeover, the end of a quick heat-up or a drying): the least speed.

    Running or maybe, from its own reading, standing from the reading a start is measured from. Without a reading of
    its own the intake sensor counts, and during a defrost and its hold it does as well, set where a start is: its own
    reading falls to 15.5-17.5 °C then (review 2026-11-08: 17.5 °C after a quick heat-up, and it stopped itself).
    """
    intake = unit.intake_temp.value_or_none if unit.intake_temp.valid else None
    if frozen and intake is not None:
        return latch_start(intake, unit, rooms)
    if may_run(unit) and unit.indoor_temp is not None:
        return latch_running(unit.indoor_temp, unit, rooms)
    reading = ref_reading(unit, mem, now)
    return (latch_running if may_run(unit) else latch_start)(reading, unit, rooms)


def drying_setpoint(reading: float | None, unit: HeatPumpState, rooms: tuple[RoomResult, ...]) -> float | None:
    """The setpoint of a drying: `DRYING_LEAD_K` above its reading, a little stronger than its least speed.

    Running, its reading shows `READING_JUMP_K` more than standing: measured without it, a drying is as strong either way.
    """
    if reading is None:
        return None
    return _held(reading - (READING_JUMP_K if runs(unit) else 0.0) + DRYING_LEAD_K, unit, rooms, lead=DRYING_LEAD_K)


def latched_setpoint(mem: ControlMemory) -> float | None:
    """The setpoint the unit is held at while it runs; None while it rests, heats up quickly, dries or is not ours."""
    if mem.running_since_ts is None or mem.resting or mem.drying_held or mem.last_target is None or mem.last_target >= BOOST_C:
        return None
    return mem.last_target


def stands_idle(inp: ControlInputs, mem: ControlMemory) -> bool:
    """Its compressor stood through the last ten minutes, by its frequency or by the meter of its outdoor unit."""
    stood = stood_s(inp.heat_pump, inp.now_ts)
    if stood is not None:
        return stood >= STAND_S
    if mem.idle_since_ts is not None and mem.phase_since_ts is not None and mem.idle_since_ts > mem.phase_since_ts:
        return inp.now_ts - mem.idle_since_ts >= push.STOPPED_S
    begun = max((ts for ts in (mem.idle_since_ts, mem.phase_since_ts) if ts is not None), default=None)
    return mem.idle_since_ts is not None and begun is not None and inp.now_ts - begun >= push.IDLE_S


def min_run_over(inp: ControlInputs, mem: ControlMemory, since: float | None, warmest_k: float | None = None) -> bool:
    """Whether the run begun at `since` has had its minimum run. Pushed first it counts from the moment the compressor
    really started, by the meter of its outdoor unit, up to eleven minutes after the command (seen in use).

    `warmest_k`: how far its rooms, warm already, are above their targets. Pushed first they end it after ten minutes
    once they get far too warm, and after five where the compressor runs on for another unit: no start is saved then."""
    begun = since if since is not None else inp.now_ts
    if inp.push and (mem.works_since_ts is not None or mem.idle_since_ts is not None):
        if mem.works_since_ts is None:
            return stands_idle(inp, mem) or inp.now_ts - begun >= inp.params.heat_pump_min_run_s
        begun = max(begun, mem.works_since_ts)
    if inp.push and warmest_k is not None and (inp.compressor_shared or warmest_k >= push.TOO_WARM_K):
        cut = push.SHARED_RUN_S if inp.compressor_shared else push.CUT_RUN_S
        return inp.now_ts - begun >= min(cut, inp.params.heat_pump_min_run_s)
    return inp.now_ts - begun >= inp.params.heat_pump_min_run_s


def reading_risen(inp: ControlInputs, mem: ControlMemory) -> bool:
    """Whether its own reading has come so near to the setpoint that it soon stops itself."""
    own = inp.heat_pump.indoor_temp
    if own is None or mem.last_target is None:
        return False
    return push.too_near(mem.last_target, own, inp.push_level, mem.push_more_k)


def stands_since_it_ran(mem: ControlMemory, now: float) -> bool:
    """Whether the compressor ran in this very run and stood at the last look already, by the meter of its outdoor unit."""
    begun = mem.phase_since_ts if mem.phase_since_ts is not None else mem.running_since_ts
    if mem.idle_since_ts is None or mem.works_since_ts is not None or mem.stopped_ts is None or begun is None:
        return False
    return mem.stopped_ts > begun and now - mem.stopped_ts >= push.NEARLY_S


def stopped_since_step(mem: ControlMemory) -> bool:
    """Whether the unit stopped itself since the last step, by the meter of its outdoor unit. It counts although it works
    again: its pauses last a minute to four (seen in a test: 18 starts in three hours, each too short to be seen)."""
    last = max((ts for ts in (mem.push_step_ts, mem.last_command_ts) if ts is not None), default=0.0)
    return mem.stopped_ts is not None and mem.stopped_ts > last


def pushed_setpoint(inp: ControlInputs, mem: ControlMemory, starting: bool = False) -> tuple[float | None, float | None]:
    """The setpoint of "air conditioner pushes first" and the push behind it: one step of engines/push.py for the room
    furthest below its target. None without a room or without the unit's reading."""
    unit = inp.heat_pump
    known = [r for r in wanted_rooms(inp.rooms, not inp.has_heat_source) if r.temperature is not None]
    own = ref_reading(unit, mem, inp.now_ts) if starting else unit.indoor_temp
    if not known or own is None:
        return None, mem.push_k
    short = max(round(r.target - r.temperature, 3) for r in known)
    standing = starting or stands_idle(inp, mem)
    value, summed = push.from_reading(
        short, own, mem.push_k or 0.0, standing or reading_risen(inp, mem), inp.push_level, 0.0 if starting else mem.push_more_k
    )
    step = max(SETPOINT_STEP, unit.target_temp_step or 0.0)
    held = None if starting else mem.last_target
    if held is not None and SETPOINT_MIN + step < held <= own + push.ABOVE_MAX_K:
        value = max(value, held)  # not lowered in a run, unless its reading fell far below
    value = max(min(value, BOOST_C - step), SETPOINT_MIN + step)
    if held is not None and not standing and abs(value - held) < push.CHANGE_MIN_K:
        return held, summed
    return to_step(value, unit.target_temp_step), summed


def floor_setpoint(unit: HeatPumpState) -> float:
    """The lowest setpoint, where the unit rests."""
    return to_step(SETPOINT_MIN, unit.target_temp_step)


def floor_rests(unit: HeatPumpState, now: float) -> bool:
    """The lowest setpoint stops its compressor: its reading as it would run at least its hysteresis above it.

    A compressor that stood a while reads 1.5 degrees lower than it would run: judged as it would run. In a colder
    room it would run on at the floor, and it is stopped by mode instead.
    """
    if unit.indoor_temp is None:
        return False
    standing = (stood_s(unit, now) or 0.0) >= STAND_S
    return unit.indoor_temp + (READING_JUMP_K if standing else 0.0) >= SETPOINT_MIN + UNIT_HYSTERESIS_K


def rest_failed(unit: HeatPumpState, phase_start: float | None, now: float, frozen: bool) -> bool:
    """Its compressor runs on although the lowest setpoint went out a while ago. A defrost is no evidence:
    its compressor starts again afterwards by design."""
    ran_through = unit.compressor_running_s is None or unit.compressor_running_s >= REST_FAILSAFE_S
    return runs(unit) and not frozen and now - (phase_start or now) >= REST_FAILSAFE_S and ran_through


def preheat_short_k(room: RoomResult, now: float) -> float | None:
    """How far below its target a preheating room will be at its comfort start at the pace it rises now; None: not known.

    Judged half an hour after the preheat began, not after its planned start: that is recomputed every
    cycle and moves towards now while the room climbs (review 2026-10-30: at 0.4 K/h judged after 127 minutes).
    Its pace is the one since it began: the room's 90-minute trend read 0.12 K/h then for a preheat climbing
    the planned 0.5 K/h. An unknown pace, as for half an hour after a restart, is no evidence.
    """
    began = room.preheat_began_ts if room.preheat_began_ts is not None else room.preheat_start_ts
    if room.preheat_for_ts is None or began is None or room.temperature is None or room.preheat_pace_k_per_h is None:
        return None
    if now - began < PREHEAT_JUDGE_S:
        return None
    pace = max(room.preheat_pace_k_per_h, 0.0)
    projected = room.temperature + pace * max(room.preheat_for_ts - now, 0.0) / 3600.0
    return room.target - projected


def behind(room: RoomResult, now: float) -> bool:
    """A room preheating for its comfort start that will not be there by then at the pace it rises now."""
    short = preheat_short_k(room, now)
    return short is not None and short > BEHIND_MARGIN_K


def below_floor(room: RoomResult, now: float) -> bool:
    """"Warm up slower": a room at least SLOWER_FLOOR_K below its target, or a preheat projected that far short of
    its comfort start, lets the boiler help. A room being dried says nothing, as for `lags`."""
    if room.temperature is None or room.drying.active:
        return False
    if room.preheat_for_ts is not None:
        short = preheat_short_k(room, now)
        return short is not None and round(short, 3) >= SLOWER_FLOOR_K
    return round(room.target - room.temperature, 3) >= SLOWER_FLOOR_K


def lags(room: RoomResult, now: float, rises: Mapping[str, float | None] | None = None) -> bool:
    """Below its target and barely rising. An unknown trend is no evidence, and a room being dried says
    nothing: its window may be open, and its target is raised.

    A preheating room is judged as for `behind`: by its pace since it began, and half an hour in at the earliest
    (review 2026-10-30: its 90-minute trend still held the flat setback time, every preheat lagged after ten
    minutes, and the boiler helped one that rose fast enough). `rises`: how fast each room rises since the run began, for a
    unit that pushes first (push.rise_since).
    """
    rising = _rising(room, rises)
    if room.preheat_for_ts is not None:
        began = room.preheat_began_ts if room.preheat_began_ts is not None else room.preheat_start_ts
        if began is None or now - began < PREHEAT_JUDGE_S:
            return False
        rising = room.preheat_pace_k_per_h
    if room.temperature is None or rising is None or room.drying.active:
        return False
    return round(room.target - room.temperature, 3) >= LAG_BELOW_K and rising < RATE_TOO_SLOW_K_H


def _rising(room: RoomResult, rises: Mapping[str, float | None] | None) -> float | None:
    return room.trend_k_per_h if rises is None else rises.get(room.key)


def far_below(room: RoomResult, now: float, rises: Mapping[str, float | None] | None = None) -> bool:
    """"Air conditioner pushes first": far below its target and not there within the hour, although it rises.

    A preheat is judged by its comfort start instead (`behind`); an unknown trend and a drying say nothing, as for `lags`."""
    rising = _rising(room, rises)
    if room.temperature is None or rising is None or room.drying.active or room.preheat_for_ts is not None:
        return False
    short = round(room.target - room.temperature, 3)
    return short >= push.FAR_BELOW_K and rising * push.FAR_WAIT_S / 3600.0 < short


def heats_at_minimum(
    command: HeatPumpCommand, mem: ControlMemory, unit: HeatPumpState, rooms: tuple[RoomResult, ...], now_ts: float | None = None
) -> bool:
    """The unit heats its rooms at the least speed it is held at: what its heat-up rates are learned from.

    Not during a quick heat-up (30 °C, 650-930 W) or a drying (the strongest fan, three degrees above its reading),
    not in a rest, and not
    in the first minutes of a run, while a start may still boost. A unit that shows no frequency counts
    from the start of its run phase (review 2026-10-30: it never learned a rate of its own).
    """
    if unit.compressor_hz is None:
        settled = may_run(unit) and now_ts is not None and mem.phase_since_ts is not None
        settled = settled and now_ts - mem.phase_since_ts >= SETTLED_RUN_S
    else:
        settled = runs(unit) and unit.compressor_running_s is not None and unit.compressor_running_s >= SETTLED_RUN_S
    # Nor in a lift, or with the setpoint further above its own reading than the cap (review 2026-10-30): lifted runs
    # at 600-1000 W were learned as its least speed, the preheat planned too late, and the lift came back.
    setpoint = command.target_temp if command.target_temp is not None else mem.last_target
    above = setpoint is not None and unit.indoor_temp is not None and setpoint - unit.indoor_temp > CAP_K
    return (
        command.plan == HEAT_PUMP_PLAN_HEAT
        and command.load != "boost"
        and not mem.resting
        and not mem.lifted
        and not above
        and settled
        and not any(r.drying.active for r in rooms)
    )


def why_above_minimum(unit: HeatPumpState, rooms: tuple[RoomResult, ...], mem: ControlMemory | None = None) -> str | None:
    """What runs the unit above the least speed it is held at: a quick heat-up (30 °C, 650-930 W, also while
    it is held at 30 to its minimum run), a drying (the strongest fan, three degrees above its reading) or a lift
    (600-1000 W). None: nothing does.

    Asked before the control decides, so from the rooms, the unit's own setpoint and the memory of the last
    decision, not from the command.
    """
    held_at_boost = unit.target_temp is not None and unit.target_temp >= BOOST_C
    if held_at_boost or any(r.heat_pump_allowed and r.boost_active for r in rooms):
        return "quick_heat_up"
    if any(r.heat_pump_allowed and r.drying.active for r in rooms) or (mem is not None and mem.drying_held):
        return "bathroom_drying"  # also its setpoint held on after the drying, through a defrost
    # Release check 2026-10-30: kept out of the heat-up rates (heats_at_minimum), a lift still entered the COP map.
    # Not judged by the gap to its own reading: that falls 1.5 for minutes after a stop, and a run at its least speed
    # that re-latched then sat a degree above it; dropped, the whole cycle's COP was lost.
    return "lift" if mem is not None and mem.lifted else None


def wanted_rooms(rooms: tuple[RoomResult, ...], alone: bool = False) -> list[RoomResult]:
    """Served rooms somebody wants warm and the unit may heat (window shut).

    `alone`: there is no central heat source. Away, in summer mode and against damp the unit then holds the target
    the boiler would hold elsewhere (review 2026-11-08: switched off for good, the rooms went down to the frost).
    """
    resting = (HEAT_PUMP_COOLING_REASON,) if alone else RESTING_REASONS
    return [r for r in rooms if r.heat_pump_allowed and r.target_reason not in resting]


def strongest_fan(offered: tuple[str, ...]) -> str | None:
    """The top fan stage of a unit, as the unit spells it. None when it offers none that is known."""
    by_name = {stage.lower(): stage for stage in offered}
    return next((by_name[name] for name in FAN_STRONGEST if name in by_name), None)


def spelled(offered: tuple[str, ...], stage: str) -> str:
    """A fan stage as the unit spells it ("Auto" for "auto"), as it is where the unit offers none like it.

    A unit that names its stages "Auto" ... "Turbo" was never given "auto" back after a drying:
    a stage the unit does not offer is not sent (review 2026-10-14).
    """
    return next((name for name in offered if name.lower() == stage), stage)


def normal_fan(offered: tuple[str, ...], stage: str) -> str:
    """The fan stage of normal operation as the unit spells it: "full" its strongest, one it does not offer "auto"."""
    if not offered:
        return stage  # not known what it offers: as chosen, and the executor sends only what it may
    by_name = {name.lower(): name for name in offered}
    found = strongest_fan(offered) if stage == "full" else by_name.get(stage)
    return found or spelled(offered, FAN_ECO)


def _air(stage: str | None) -> int:
    """How much air a fan stage moves, as far as its name tells: 2 a top stage, 1 "high", 0 any other."""
    name = (stage or "").lower()
    if name == FAN_BOOST:
        return 1
    return 2 if name in FAN_STRONGEST else 0


def fan_plan(
    unit: HeatPumpState, up: str | None, before: str | None, to: str | None, normal: str = FAN_ECO
) -> tuple[str | None, bool, str | None, str | None]:
    """The fan stage the unit is to have, whether to ask for it, and the stages to put back later and turned up to.

    `up` is the stage a quick heat-up or a drying turns the fan up to (None: neither applies),
    `before` the stage it was turned up from and `to` the one it was turned up to (None: it is not
    turned up), `normal` the stage of normal operation, what a unit that shows none gets back. A unit
    that shows no fan stage is asked once, for the turn up and for the turn back.
    Neither turned up nor to be put back, the fan is not ours to set (None): seen 2026-10-13, "full"
    chosen by hand stayed for 45 minutes, until the next setpoint of ours took "auto" along and put
    the fan back. A fan is never "turned up" to less air than it moves already, and it is put back
    only while it still shows the stage it was turned up to (review 2026-10-14: "full" chosen by
    hand went down to "high" with a quick heat-up, and a stage chosen during a quick heat-up or a
    drying was taken for ours at its end and "auto" sent).
    """
    shown = unit.fan_mode
    if up is not None:
        if before is not None and shown in (None, before, to, up):
            # turned up already, and not touched since: ours, not shown, or not carried out (asked again)
            if shown == to != up and _air(to) > _air(up):
                return to, False, before, to  # a drying's top stage stays through a quick heat-up
            return up, shown is not None and shown != up, before, up
        # not turned up yet, or somebody chose another stage meanwhile
        if _air(shown) > _air(up):
            return None, False, None, None  # it moves more air already: left as it is, nothing to put back
        return up, shown != up, shown or normal, up  # whoever had set that stage gets it back
    if before is None:
        return None, False, None, None
    if shown is None:
        return before, True, before, to
    if shown == before:
        return before, False, None, None  # back already: nothing left to put back
    if shown == to:
        return before, True, before, to
    return None, False, None, None  # somebody chose another stage meanwhile: it stays


def differs(inp: ControlInputs, mem: ControlMemory) -> bool:
    """The unit shows another mode or setpoint than our last command asked for."""
    if mem.last_hvac_mode is None:
        return False
    unit = inp.heat_pump
    if (unit.hvac_mode or "off") != mem.last_hvac_mode:
        return True
    if mem.last_hvac_mode not in ("heat", "cool") or mem.last_target is None or unit.target_temp is None:
        return False
    # half a step of the unit is its rounding of what was sent (21.5 °C sent before its step was known, 22 °C shown)
    off = abs(unit.target_temp - mem.last_target)
    return off >= SETPOINT_STEP and off > (unit.target_temp_step or 0.0) / 2.0


def changed_by(inp: ControlInputs, mem: ControlMemory) -> str | None:
    """Who set the unit differently from our last command.

    An origin of engines/hand.py for a change by hand, NOT_CARRIED_OUT when the unit differs
    and nobody touched it, SETTLING while it is too early to say, None when the unit is as we
    left it.
    """
    if mem.last_command_ts is None or not differs(inp, mem):
        return None
    unit = inp.heat_pump
    asked = hand.deliberate_since(unit.setting_change, mem.last_command_ts)
    if asked is not None:
        return asked  # somebody asked for it in Home Assistant: no waiting
    if abs(inp.now_ts - mem.last_command_ts) <= MANUAL_DETECT_GRACE_S:
        return SETTLING
    change = unit.setting_change
    if change is not None and change.ts > mem.last_command_ts:
        # the unit answering our own command with something else has not carried it out
        return NOT_CARRIED_OUT if change.origin == hand.OURS else hand.DEVICE
    watched = unit.settings_watched_since_ts
    if watched is not None and watched <= mem.last_command_ts + MANUAL_DETECT_GRACE_S:
        # Every change since our command is known, and there was none. A restart right after the
        # command counts the same: the unit had not had its time to follow, and nobody that of a hand.
        return NOT_CARRIED_OUT
    return hand.DEVICE  # not seen (a restart in between): as before, somebody at the unit


def retry_due(mem: ControlMemory, now_ts: float) -> bool:
    """A command the unit did not carry out is repeated after 2, 4, 8 ... minutes, at most hourly."""
    wait = min(MANUAL_DETECT_GRACE_S * 2 ** min(mem.not_carried_out, 8), RETRY_MAX_S)
    return mem.last_command_ts is None or now_ts - mem.last_command_ts >= wait


# Blockers that are a choice of the user or of the price, not a protection: they leave a unit run by hand alone.
COMFORT_BLOCKERS = (f"mode_{MODE_OFF}", f"mode_{MODE_BOILER_ONLY}", "outdoor_temperature_unknown", ECONOMIC_LOCKOUT)


def _below_limit(p: Parameters) -> str:
    """The blocker of an outdoor temperature below the limit of the options."""
    return f"outdoor_below_{p.heat_pump_min_outdoor_temp:g}C"


def _blockers(inp: ControlInputs) -> list[str]:
    p = inp.params
    out: list[str] = []
    # After a restart the unit's entity may load before the room sensors, every room unknown for a cycle or two: a fallback
    # from that alone leaves the unit as it is, a run of ours waiting for the rooms (`waiting_for_room_data`) and a change by
    # hand respected (review 2026-11-08: the hold was ended and the unit stopped, and every such restart cost a hard start).
    pending = inp.safety_pending and inp.started_ts is not None and inp.now_ts - inp.started_ts < ROOM_DATA_GRACE_S
    if inp.safety_state == SAFETY_FALLBACK and not pending:
        out.append("safety_fallback")
    if inp.op_mode in (MODE_OFF, MODE_BOILER_ONLY):
        out.append(f"mode_{inp.op_mode}")
    outdoor = inp.outdoor_c if inp.outdoor_c is not None else inp.heat_pump.outdoor_temp
    if outdoor is None:
        out.append("outdoor_temperature_unknown")
    elif outdoor < p.heat_pump_min_outdoor_temp:
        out.append(_below_limit(p))
    named = inp.blocked_reason
    if named and named not in out and not (pending and named == "safety_fallback"):  # the advisor names the fallback as well
        out.append(named)
    if inp.heat_pump.error_code not in (None, 0):
        out.append(f"error_code_{inp.heat_pump.error_code}")
    return out


def _protecting(inp: ControlInputs) -> list[str]:
    """The blockers that protect the unit or the home: the ones a change by hand to heat does not override."""
    return [b for b in _blockers(inp) if b not in COMFORT_BLOCKERS]


def _kind(blocker: str) -> str:
    """A blocker as one matter: a lockout begins with its cause and goes on as "icing_lockout_active", and an error
    code may change its number."""
    if blocker in ("outdoor_coil_iced", "frequent_defrost_cycles", "icing_lockout_active"):
        return "icing_lockout"
    return "error_code" if blocker.startswith("error_code_") else blocker


def heats_again(inp: ControlInputs) -> bool:
    """Pushed first, whether a unit in its fan run-on goes on heating its rooms once its pause is over. The boiler is not
    lit for those few minutes (seen in a test: five minutes of it, then the unit started)."""
    worth = inp.cheaper or inp.op_mode == MODE_HEAT_PUMP_ONLY
    return inp.push and worth and not _blockers(inp) and bool(wanted_rooms(inp.rooms, not inp.has_heat_source))


def season_pause_s(params: Parameters) -> float:
    """How long after a change of season no run of the new one starts (docs/PHASE12_COOLING.md §2.5)."""
    return max(params.heat_pump_min_off_s, params.heat_pump_fan_run_on_s) + SEASON_SWITCH_PAUSE_EXTRA_S


def fan_run_on(unit: HeatPumpState, mem: ControlMemory, now: float, active: bool) -> tuple[str | None, ControlMemory]:
    """The fan run-on after a stop of ours, heating and cooling alike: "stop" (switch it off now), "wait" (it runs on),
    or None (no run-on, or it is over and whose change ended it is judged by the caller)."""
    if mem.fan_until_ts is None:
        return None, mem
    shown = unit.hvac_mode or "off"
    ours = not active or shown == "fan_only"
    settling = mem.last_command_ts is not None and now - mem.last_command_ts <= MANUAL_DETECT_GRACE_S
    asked = hand.deliberate_since(unit.setting_change, mem.last_command_ts) is not None
    if not ours and shown == "off" and (asked or not settling):
        # switched off at the unit or in Home Assistant: where the run-on was heading anyway.
        # Not while the unit may still be on its way into fan only and shows "off" in passing.
        # A run-on carried over from before the control was switched (no command on record)
        # leaves nothing behind: a unit started by hand later is then found and taken over.
        return None, replace(mem, fan_until_ts=None, last_hvac_mode="off" if mem.last_command_ts is not None else None)
    if not ours and (asked or not settling):
        # another mode than ours: the run-on is over, and whose change it was is judged below
        return None, replace(mem, fan_until_ts=None)
    if now >= mem.fan_until_ts and (active or shown != "fan_only"):
        return "stop", replace(mem, fan_until_ts=None, last_command_ts=now, last_hvac_mode="off")
    # Also past its end while the control only plans and the unit really is in fan only:
    # the "off" cannot go out now, and it is still owed once the control is active again.
    return "wait", mem


def decide(inp: ControlInputs, mem: ControlMemory) -> tuple[HeatPumpCommand, ControlMemory]:
    """The command for this cycle and the memory after it; the command also shows what the memory holds."""
    # Counted in every cycle, whatever is decided below: a room that leaves the frost list starts its half hour anew.
    # One whose temperature is not known is not on the list but has not left it either: after a restart the room
    # sensors come a cycle or two late, and the half hour goes on (review 2026-11-09).
    since = dict(mem.frost_since)
    frost_since = tuple(
        (r.key, since.get(r.key, inp.now_ts))
        for r in inp.rooms
        if r.key in inp.frost_rooms or (r.temperature is None and r.key in since)
    )
    if frost_since != mem.frost_since:
        mem = replace(mem, frost_since=frost_since)
    command, new = _decide(inp, mem)
    # switched off instead of resting (preview): a hand on the unit, or the control let go, ends what was said of it. Fan
    # only left over after our own stop is no hand.
    left_over = inp.run_state == HEAT_PUMP_FAN_ONLY and mem.last_hvac_mode == "off"
    by_hand = command.reason == "manual_takeover" or (command.reason.startswith("manual_mode_") and not left_over)
    if new.off_for_pause and (by_hand or command.plan == HEAT_PUMP_PLAN_DISABLED):
        new = replace(new, off_for_pause=False)
    if (new.running_since_ts is None or new.resting) and (new.boiler_helps or new.lagging_since_ts is not None or new.lifted):
        # A run that is not ours any more judges nothing (review 2026-10-30): out of reach, in a mode chosen by hand or
        # found off, a help kept on record let every heat pump room call the boiler from two tenths below.
        new = replace(new, boiler_helps=False, lagging_since_ts=None, lifted=False)
    held = new.manual_until_ts is not None and new.manual_until_ts > inp.now_ts
    return replace(
        command,
        manual_until_ts=new.manual_until_ts if held else None,
        manual_by=new.manual_by if held else None,
        not_carried_out=new.not_carried_out,
        # in every mode: a served room lags and the boiler adds the peak, the unit staying at its least speed
        delivers=not new.boiler_helps,
    ), new


def _metered(mem: ControlMemory, watts: float | None, now: float) -> ControlMemory:
    """The memory with what the meter of the outdoor unit says now: whether its compressor works, and since when.

    No reading is no stop: a meter that dropped out for a minute and a half sent a running unit to rest (seen in use).
    Gone for longer it is as with no meter."""
    if watts is None:
        if mem.works_since_ts is None and mem.idle_since_ts is None:
            return mem
        if mem.meter_gone_ts is None:
            return replace(mem, meter_gone_ts=now)
        if now - mem.meter_gone_ts < push.METER_GONE_S:
            return mem
        return replace(mem, works_since_ts=None, idle_since_ts=None, stopped_ts=None, meter_gone_ts=None)
    if mem.meter_gone_ts is not None:
        mem = replace(mem, meter_gone_ts=None)
    if watts < push.IDLE_W:
        if mem.works_since_ts is not None:
            mem = replace(mem, stopped_ts=now, works_since_ts=None)
        return mem if mem.idle_since_ts is not None else replace(mem, idle_since_ts=now)
    if mem.works_since_ts is not None and mem.idle_since_ts is None:
        return mem
    return replace(mem, works_since_ts=mem.works_since_ts if mem.works_since_ts is not None else now, idle_since_ts=None)


def _decide(inp: ControlInputs, mem: ControlMemory) -> tuple[HeatPumpCommand, ControlMemory]:
    p = inp.params
    now = inp.now_ts
    unit = inp.heat_pump
    active = inp.control_mode == CTRL_ACTIVE

    def cmd(
        plan: str, action: str, reason: str, *, target=None, fan=None, load=None, blockers=(), waiting=None, stop_to="off"
    ) -> HeatPumpCommand:
        return HeatPumpCommand(
            plan=plan,
            action=action,
            hvac_mode="heat" if plan == HEAT_PUMP_PLAN_HEAT else (stop_to if action == "stop" else None),
            target_temp=target,
            fan_mode=fan,
            load=load,
            reason=reason,
            blockers=tuple(blockers),
            waiting=waiting,
        )

    if inp.push:
        mem = _metered(mem, inp.group_power_w, now)

    if inp.control_mode == CTRL_OFF:
        return cmd(HEAT_PUMP_PLAN_DISABLED, "none", "control_off"), replace(mem, running_since_ts=None)

    # A unit that cannot heat gets no heating of any kind, and what somebody runs on it is theirs. Only what we left on it
    # is ended first: a cooling run of the cooling season, its fan run-on, a heating run from before it stopped offering heat.
    ours_heating = mem.running_since_ts is not None and mem.last_hvac_mode == "heat" and unit.hvac_mode == "heat"

    def cannot_heat() -> tuple[HeatPumpCommand, ControlMemory]:
        # our one stop, while the unit still heats: kept on record, and sent again as long as nobody touched the unit
        if active and mem.last_hvac_mode == "off" and unit.hvac_mode == "heat":
            by = changed_by(inp, mem)
            if by == NOT_CARRIED_OUT and retry_due(mem, now):
                again = replace(mem, last_command_ts=now, not_carried_out=mem.not_carried_out + 1)
                return cmd(HEAT_PUMP_PLAN_OFF, "stop", NOT_CARRIED_OUT), again
            if by in (SETTLING, NOT_CARRIED_OUT):
                return cmd(HEAT_PUMP_PLAN_OFF, "none", CANNOT_HEAT), mem
        return cmd(HEAT_PUMP_PLAN_OFF, "none", CANNOT_HEAT), mem.fresh_run_state()

    if not unit.can_heat and mem.fan_until_ts is None and mem.last_hvac_mode != "cool" and not ours_heating:
        return cannot_heat()

    # ---- hands off -------------------------------------------------------------
    if inp.run_state == HEAT_PUMP_UNAVAILABLE:
        # Right after a start the unit's entity may not be loaded yet, and its run is not forgotten for
        # that. Seen 2026-10-13 after three restarts: the next cycle took the running unit over as a run
        # of its own, planned what it had already, and set it anew. Nor for a dropout of its bridge, as the
        # safety bridges it (review 2026-11-08: the run was taken over anew and set the moment it was back).
        starting = inp.started_ts is not None and now - inp.started_ts < ROOM_DATA_GRACE_S
        dropout = inp.heat_pump_gone_s is not None and inp.heat_pump_gone_s <= HEAT_PUMP_DROPOUT_S
        kept = mem if starting or dropout else replace(mem, running_since_ts=None)
        return cmd(HEAT_PUMP_PLAN_HANDS_OFF, "none", "midea_unavailable"), kept
    # ---- the fan runs on after a stop of ours, then the unit is switched off --------------
    step, mem = fan_run_on(unit, mem, now, active)
    if step == "stop":
        return replace(cmd(HEAT_PUMP_PLAN_OFF, "stop", "fan_run_on"), starts_soon=heats_again(inp)), mem
    if step == "wait":
        return replace(cmd(HEAT_PUMP_PLAN_OFF, "none", "fan_run_on", waiting="fan_run_on"), starts_soon=heats_again(inp)), mem

    def stop(reason: str, blockers=(), run_on: bool = True) -> tuple[HeatPumpCommand, ControlMemory]:
        new = replace(
            mem, running_since_ts=None, stopped_since_ts=now, last_command_ts=now, learning_until_ts=None,
            last_hvac_mode="off", fan_until_ts=None,
            fan_turned_up_from=None, fan_turned_up_to=None,  # the next start sets the fan anyway
            lagging_since_ts=None, boiler_helps=False,  # a run that ended judges nothing any more
            resting=False, lifted=False, phase_since_ts=None, above_cap_since_ts=None, reading_high_since_ts=None,
            econ_rest_since_ts=None, drying_held=False, off_for_pause=reason == "off_long_pause",
        )
        just_sent = mem.last_command_ts is not None and now - mem.last_command_ts <= MANUAL_DETECT_GRACE_S
        if active and (unit.hvac_mode or "off") == "off" and not just_sent:
            # Somebody switched it off meanwhile, or a start was not carried out: there is nothing to
            # stop. A "fan only" sent now starts the fan of a unit that stands still and runs it for a
            # quarter of an hour. (Right after a command of ours the unit may only not show it yet.)
            return cmd(HEAT_PUMP_PLAN_OFF, "none", reason, blockers=blockers), new
        # the fan runs on where the unit has a mode for it; one without would refuse the stop every cycle
        if run_on and p.heat_pump_fan_run_on_s > 0 and (not unit.hvac_modes or "fan_only" in unit.hvac_modes):
            new = replace(new, last_hvac_mode="fan_only", fan_until_ts=now + p.heat_pump_fan_run_on_s)
        return cmd(HEAT_PUMP_PLAN_OFF, "stop", reason, blockers=blockers, stop_to=new.last_hvac_mode), new

    if mem.last_hvac_mode == "cool":
        # A cooling run of ours from the cooling season (engines/heat_pump_cooling.py), also across a restart: ended, with
        # its fan run-on, never taken for a hand. Found in another mode it is forgotten, and that mode is judged below.
        if (unit.hvac_mode or "off") == "cool":
            return stop("season_ended")
        mem = replace(mem, last_hvac_mode=None, running_since_ts=None, resting=False, phase_since_ts=None)
    if not unit.can_heat:
        return stop(CANNOT_HEAT, run_on=False) if ours_heating else cannot_heat()
    if active and mem.manual_until_ts is not None:
        # A further change during the time in hand renews it, as on a room thermostat; one after
        # its end is a new matter. Its end leaves nothing behind, whatever mode the unit is in.
        change = unit.setting_change
        during = change is not None and change.origin != hand.OURS and change.ts <= mem.manual_until_ts
        if during and change.ts + p.manual_hold_s > mem.manual_until_ts + 1.0:
            by = change.origin if change.origin in hand.DELIBERATE else (mem.manual_by or hand.DEVICE)
            over = tuple(dict.fromkeys((*mem.manual_over, *(_kind(b) for b in _protecting(inp)))))
            mem = replace(mem, manual_until_ts=change.ts + p.manual_hold_s, manual_by=by, manual_over=over)
        if mem.manual_until_ts is not None and mem.manual_until_ts <= now:
            mem = replace(mem, manual_until_ts=None, manual_by=None, manual_over=())
    if inp.run_state in USER_STATES:
        # The "off" after our own run-on that the unit did not take leaves it in fan only: that is
        # not somebody ventilating, and without a second "off" it would stay there for good.
        ours_left_over = active and inp.run_state == HEAT_PUMP_FAN_ONLY and mem.last_hvac_mode == "off"
        if ours_left_over and changed_by(inp, mem) == NOT_CARRIED_OUT and retry_due(mem, now):
            again = replace(mem, last_command_ts=now, not_carried_out=mem.not_carried_out + 1)
            return cmd(HEAT_PUMP_PLAN_OFF, "stop", NOT_CARRIED_OUT), again
        return cmd(HEAT_PUMP_PLAN_HANDS_OFF, "none", f"manual_mode_{unit.hvac_mode}"), replace(mem, running_since_ts=None)

    settling = False
    if active:
        if mem.manual_until_ts is not None:
            # What protects the unit or the home ends a change by hand to heat at once (review 2026-11-08: a nudged
            # setpoint held it heating through an icing lockout, an error code and frost outside). A mode or dear heat
            # does not: heat chosen by hand is newer than either. Nor does what protected it already when the change
            # was made (review 2026-11-08: switched on by hand during a lockout, it was stopped again every cycle): that
            # is the user's choice, named in the blockers. Only what begins in the time in hand stops it, once.
            protecting = _protecting(inp)
            kinds = {_kind(b) for b in protecting}
            over = tuple(k for k in mem.manual_over if k in kinds)  # one that ended and comes back is new
            if over != mem.manual_over:
                mem = replace(mem, manual_over=over)
            if unit.hvac_mode == "heat" and any(k not in over for k in kinds):
                mem = replace(mem, manual_until_ts=None, manual_by=None, manual_over=())
                return stop("blocked", protecting)
            return cmd(HEAT_PUMP_PLAN_HANDS_OFF, "none", "manual_takeover", blockers=protecting), mem
        by = changed_by(inp, mem)
        if by == SETTLING:
            settling = True
        elif by == NOT_CARRIED_OUT:
            # Nobody touched the unit, it just does not show what was sent (seen 2026-10-11: 18 °C
            # sent, the unit stayed at 23 °C). That is no hand. The command is repeated, ever more
            # rarely while the unit keeps ignoring it; in between the plan goes on as if it had followed.
            if retry_due(mem, now):
                mem = replace(mem, not_carried_out=mem.not_carried_out + 1)
                if mem.last_hvac_mode != "heat" and unit.hvac_mode == "heat":
                    return stop(NOT_CARRIED_OUT)  # it was to stop and still heats: stop it again
                # it was to heat: forget the command, and the plan below sends what is due
                heating = unit.hvac_mode == "heat"
                mem = replace(
                    mem, last_hvac_mode=None, last_target=None, last_command_ts=None,
                    running_since_ts=mem.running_since_ts if heating else None,
                )
        elif by is not None:
            off_now = unit.hvac_mode != "heat"
            new = replace(
                mem, manual_until_ts=now + p.manual_hold_s, manual_by=by, running_since_ts=None, last_hvac_mode=None,
                manual_over=tuple(dict.fromkeys(_kind(b) for b in _protecting(inp))),
                fan_until_ts=None, not_carried_out=0, lagging_since_ts=None, boiler_helps=False,
                resting=False, lifted=False, phase_since_ts=None, above_cap_since_ts=None, reading_high_since_ts=None,
                econ_rest_since_ts=None, drying_held=False,
                # switched off by hand: the minimum pause counts from now once the unit is ours again
                stopped_since_ts=now if off_now else mem.stopped_since_ts,
            )
            return cmd(HEAT_PUMP_PLAN_HANDS_OFF, "none", "manual_takeover"), new
        elif mem.not_carried_out:
            # the unit shows what was sent again, or nothing of ours is on record any more
            mem = replace(mem, not_carried_out=0)
        # A unit found heating without a run of ours on record is taken over as a run that starts
        # now: the control just switched to active, the hands-off time after a change by hand is
        # over, or the unit was out of reach or in another mode for a while and is back as we left
        # it (a different setpoint was judged above: that is a change by hand). Without this nothing
        # would ever stop it: no target reached, no mode "off", no icing lockout. The setpoint it shows
        # counts as the last one sent, and ours goes out in this cycle only where it differs (seen
        # 2026-10-13: an "adjust" to what it had already, on record as sent). A stop for want of
        # demand waits for the full minimum run. Its setpoint is set once, where it differs from the hold.
        if mem.last_hvac_mode in (None, "heat") and mem.running_since_ts is None and unit.hvac_mode == "heat" and not settling:
            mem = replace(
                mem, running_since_ts=now, stopped_since_ts=None, last_command_ts=None,
                last_hvac_mode="heat", last_target=unit.target_temp, lagging_since_ts=None, boiler_helps=False,
                resting=False, lifted=False, phase_since_ts=None, above_cap_since_ts=None, reading_high_since_ts=None,
                econ_rest_since_ts=None, drying_held=False, off_for_pause=False,
            )

    running = mem.running_since_ts is not None

    # ---- blockers stop immediately ---------------------------------------------------
    # Without a central heat source a room below the frost limit is heated by the unit whatever the mode, and whatever
    # its window, as the boiler does elsewhere; what protects the unit itself still blocks it. Nor do an outdoor temperature
    # that is not known and one below the limit of the options (review 2026-11-08: a room at 4 °C stayed cold): outside its
    # range the unit protects itself and stops or heats less, and frost in a room weighs more than a weak or dear run. An
    # icing lockout, an error code and the safety fallback still block it.
    # With a central heat source the unit is its reserve: a room on the frost list for `FROST_RESERVE_S` without a break is
    # heated as without one, until the safety lets it go. District heating Thriftherm does not control may be off for the
    # summer, a boiler may fail, be left to observe only or stand on its own knob, and the room would go on into the frost.
    alone = not inp.has_heat_source
    since = dict(mem.frost_since)
    frost = [
        r for r in inp.rooms
        if r.key in inp.frost_rooms and (alone or now - since.get(r.key, now) >= FROST_RESERVE_S)
    ]
    blockers = _blockers(inp)
    if frost:
        blockers = [b for b in blockers if b not in COMFORT_BLOCKERS and b != _below_limit(p)]
    if blockers:
        if running:
            return stop("blocked", blockers)
        return cmd(HEAT_PUMP_PLAN_OFF, "none", "blocked", blockers=blockers), mem

    # ---- no command while the unit differs and it is too early to say why -------------------
    # A command sent now would move "our last command" past the change that is still to be judged:
    # a unit switched off at its remote and then sent a new setpoint looked as if it had not started.
    if settling:
        plan = HEAT_PUMP_PLAN_HEAT if running else HEAT_PUMP_PLAN_OFF
        return cmd(plan, "none", SETTLING, target=mem.last_target if running else None, waiting=SETTLING), mem

    # ---- no decision on missing data ---------------------------------------------------
    # Right after a restart the room sensors have not reported yet. "No room is cold" would be
    # read from that and a running unit stopped, although nothing has changed in the home.
    # The unit keeps what it has until the rooms are known again; the blockers above still stop it.
    # Only for the first minutes of watching, though: after that a room without a temperature
    # simply does not count, or one dead sensor would keep the unit on for good.
    # The watch on the unit is carried across a restart, so its age alone says nothing about one:
    # seen 2026-10-13, the first cycle after a restart found the bathroom without a temperature,
    # took the night setback of the other room for the target and set the unit from 21 to 18.5 °C.
    watching_since = unit.settings_watched_since_ts if unit.settings_watched_since_ts is not None else mem.last_command_ts
    begun = max((ts for ts in (watching_since, inp.started_ts) if ts is not None), default=None)
    just_begun = begun is not None and now - begun < ROOM_DATA_GRACE_S
    if running and just_begun and any(r.heat_pump_allowed and r.temperature is None for r in inp.rooms):
        return cmd(HEAT_PUMP_PLAN_HEAT, "none", "waiting_for_room_data", target=mem.last_target, waiting="room_data"), mem

    # ---- demand of the served rooms -----------------------------------------------------
    allowed = [r for r in inp.rooms if r.heat_pump_allowed and r.temperature is not None]
    wanted = wanted_rooms(inp.rooms, alone)  # with or without a temperature: somebody wants them warm
    known = [r for r in wanted if r.temperature is not None]
    # The coldest served room, measured against its own target, decides run or rest alone. Rounded:
    # 20.8 °C read for 21 °C is 0.2 degrees short, not 0.19999.
    gap = min((round(r.temperature - r.target, 3) for r in known), default=None)
    # Drying deliberately keeps demanding heat even once the target is met —
    # warm air carries the moisture out. It still needs a ceiling, or the
    # bathroom would be driven up for the full hour the mode may last. A drying held is one until its ceiling,
    # one that fell out at it (or was never held) heats again only half a degree below it.
    ceiling = DRYING_MAX_OVERSHOOT_K - (0.0 if mem.drying_held else DRYING_CEILING_HYSTERESIS_K)
    drying = [r for r in allowed if r.drying.active and r.temperature < r.target + ceiling]
    boost = [r for r in allowed if r.boost_active and r.temperature < r.target]
    # A room in frost protection wants heat until the safety lets it go, a degree above the frost limit.
    # Pushed first, a unit at rest or off waits until a room is half a degree short; a running one goes on as ever.
    waits = inp.push and (mem.resting or not running)
    resume_at = -push.START_BELOW_K if waits else RESUME_AT_K
    need = bool(boost or drying or frost) or (gap is not None and gap <= resume_at)
    # Pushed first, a unit rests sooner where the compressor runs on for another one: that costs no start, and a strong unit
    # in a quick room climbs on for a while (seen in use: from 19.9 to 21.7 °C in 16 minutes, the target 20.5).
    rest_above = push.SHARED_REST_K if inp.push and inp.compressor_shared else REST_ABOVE_K
    warm = not boost and not drying and not frost and gap is not None and gap >= rest_above
    awake = bool(wanted or drying or boost or frost)

    # Worth running: its heat is the cheaper one, or it is the source recommended, or the only one
    # allowed. The recommendation alone was not enough: it names a source only while a room calls
    # the boiler (from 0.3 K below its target to 0.1 K below). A unit switched on and off by the
    # rooms was stopped as "gas cheaper" the moment the call ended, and never started for a room
    # whose radiator thermostat is switched off.
    recommended = inp.advice_source in (SOURCE_HEAT_PUMP, SOURCE_BOTH)
    economic = inp.cheaper or recommended or inp.op_mode == MODE_HEAT_PUMP_ONLY or inp.boiler_held
    learning_active = mem.learning_until_ts is not None and mem.learning_until_ts > now
    learning_new = False
    if (
        not economic
        and not learning_active
        and p.heat_pump_learning_runs
        and inp.outdoor_bin is not None
        and not inp.bin_learned
        and inp.expected_cop is not None
        and inp.break_even_cop is not None
        and inp.expected_cop >= LEARNING_MIN_RATIO * inp.break_even_cop
        and need
    ):
        last = dict(mem.learning_bins).get(inp.outdoor_bin)
        learning_new = last is None or now - last >= LEARNING_REPEAT_S
    # A learning run begins with a start, which puts its bin and its end on record. A unit that
    # runs already begins none: once the weather moved into the next bin, "new" every cycle and
    # never on record, the run went on without an end.
    learning = learning_active or (learning_new and not running)

    if boost:
        reason, load = "quick_heat_up", "boost"
    elif drying:
        reason, load = "bathroom_drying", "eco"
    elif frost:
        reason, load = ("frost_protection" if alone else "frost_reserve"), "eco"
    elif inp.op_mode == MODE_HEAT_PUMP_ONLY:
        reason, load = "mode_midea_only", "eco"
    elif economic and not inp.cheaper and not recommended and inp.boiler_held:
        reason, load = "boiler_fault_hold", "eco"
    elif economic:
        reason, load = "cheaper_than_gas", "eco"
    elif learning:
        reason, load = "learning_run", "learning"
    else:
        reason, load = "gas_cheaper", None

    permitted = bool(boost or drying or frost or economic or learning)
    if permitted and mem.econ_rest_since_ts is not None:
        mem = replace(mem, econ_rest_since_ts=None)  # worth it again: a rest goes on for the rooms alone
    if inp.defrosting:
        mem = replace(mem, defrost_until_ts=now + DEFROST_HOLD_S)
    frozen = inp.defrosting or (mem.defrost_until_ts is not None and mem.defrost_until_ts > now)

    # A room that is being dried gets the strongest fan, also above its ceiling for the heat and
    # while the unit idles at its setpoint: moved air dries without heat too.
    dries = any(r.heat_pump_allowed and r.drying.active for r in inp.rooms)
    drying_fan = strongest_fan(unit.fan_modes) if dries else None
    normal, boost_fan = normal_fan(unit.fan_modes, p.heat_pump_fan_stage), spelled(unit.fan_modes, FAN_BOOST)

    def fan_up(load: str | None) -> str | None:
        """The stage the fan is turned up to: a quick heat-up has its own, also during a drying. None: not turned up."""
        return boost_fan if load == "boost" else drying_fan

    def goes_out(mem: ControlMemory, target: float | None) -> bool:
        """A setpoint differs from the one sent last, and it is not too soon after that for it."""
        if target is None or (mem.last_target is not None and abs(target - mem.last_target) < ADJUST_MIN_STEP_K):
            return False
        return mem.last_command_ts is None or now - mem.last_command_ts >= ADJUST_MIN_INTERVAL_S

    def keep_heating(
        mem: ControlMemory, reason: str, load: str | None, target: float | None, waiting: str | None = None, at_once: bool = False
    ):
        """A unit that goes on heating is sent what it does not have yet: the setpoint, the fan stage.

        At once: the first turn of the fan (with a setpoint that is due as well, however recent the last
        command), and a setpoint marked so (a quick heat-up, the way down from it, a rest, a resume, a
        hold set once). Everything else keeps the pace of an adjustment, a repeat for a unit that did not
        follow included.
        """
        up = fan_up(load)
        first = up is not None and mem.fan_turned_up_from is None
        given = mem.fan_normal or spelled(unit.fan_modes, FAN_ECO)
        before = mem.fan_turned_up_from
        if up is None and before is not None and before == given != normal and unit.fan_mode != before:
            before = normal  # turned up from the normal stage of before: it gets back the one chosen now
        fan, turn, before, to = fan_plan(unit, up, before, mem.fan_turned_up_to, normal)
        offered = not unit.fan_modes or normal in unit.fan_modes
        if up is None and before is None and not turn and unit.fan_mode == given != normal and offered:
            # Still on the normal stage it was given, another one chosen since: it gets that, once. A stage chosen
            # by hand differs from the one given and stays; a unit that does not follow is not asked again.
            fan, turn = normal, True
        if (before, to) != (mem.fan_turned_up_from, mem.fan_turned_up_to):
            mem = replace(mem, fan_turned_up_from=before, fan_turned_up_to=to)
        # Given is what normal operation set or found (review 2026-10-30): a turn up to the stage chosen since was taken
        # for it, and the old stage put back after the drying stayed for good; a fan found on the chosen stage after
        # a drying, nothing sent, kept the old one on record, and the next choice was taken for one by hand.
        if up is None and before is None and unit.fan_mode == normal != mem.fan_normal:
            mem = replace(mem, fan_normal=normal)
        retarget = target is not None and (mem.last_target is None or abs(target - mem.last_target) >= ADJUST_MIN_STEP_K)
        recently = mem.last_command_ts is not None and now - mem.last_command_ts < ADJUST_MIN_INTERVAL_S
        if not (retarget or turn) or (recently and not ((first and turn) or (retarget and at_once))):
            waiting = waiting or ("rate_limit" if retarget else None)
            if mem.last_command_ts is None and not (retarget or turn):
                # taken over with what it is to have: as if sent now, so that a change after it is judged
                mem = replace(mem, last_command_ts=now)
            return cmd(HEAT_PUMP_PLAN_HEAT, "none", reason, target=mem.last_target, fan=fan, load=load, waiting=waiting), mem
        new = replace(mem, last_command_ts=now, last_target=target if retarget else mem.last_target, last_hvac_mode="heat")
        if up is None and turn and fan == normal:
            new = replace(new, fan_normal=normal)
        if up is None and unit.fan_mode is None:
            new = replace(new, fan_turned_up_from=None, fan_turned_up_to=None)  # asked once, see fan_plan
        return cmd(HEAT_PUMP_PLAN_HEAT, "adjust", reason, target=new.last_target, fan=fan, load=load, waiting=waiting), new

    if not running:
        if not (permitted and need):
            paused = mem.off_for_pause and inp.rest_or_off is not None and inp.rest_or_off.pause_h is not None
            idle = "off_long_pause" if paused else "no_demand"
            command = cmd(HEAT_PUMP_PLAN_OFF, "none", reason if need else idle)
            # Pushed first it starts later than its room calls the boiler. Left to the boiler in between, the room never
            # fell that far, and the unit never ran though its heat was the cheaper one (seen in use).
            return replace(command, starts_soon=inp.push and permitted and awake), mem
        if mem.stopped_since_ts is not None and now - mem.stopped_since_ts < p.heat_pump_min_off_s:
            return replace(cmd(HEAT_PUMP_PLAN_OFF, "none", reason, waiting="min_off_time"), starts_soon=inp.push), mem
        if inp.season_since_ts is not None and now - inp.season_since_ts < season_pause_s(p):
            # back from cooling: the coil's cold leaves first, and a compressor does not turn round under load
            return cmd(HEAT_PUMP_PLAN_OFF, "none", reason, waiting="season_switch_pause"), mem
        up = fan_up(load)
        if load == "boost":
            target = BOOST_C
        elif drying:
            target = drying_setpoint(ref_reading(unit, mem, now), unit, inp.rooms)
        elif inp.push:
            target = pushed_setpoint(inp, mem, starting=True)[0]
        else:
            target = latch_start(ref_reading(unit, mem, now), unit, inp.rooms)
        if target is None:
            return cmd(HEAT_PUMP_PLAN_OFF, "none", "intake_temperature_unknown"), mem
        bins = mem.learning_bins
        learning_until = mem.learning_until_ts
        if learning_new and inp.outdoor_bin is not None:
            learning_until = now + LEARNING_RUN_S
            # a learning run only counts once it really ran; a planned one must not use up the bin
            if active:
                bins = tuple((b, t) for b, t in bins if b != inp.outdoor_bin) + ((inp.outdoor_bin, now),)
        # A start sets the fan anyway, to the stage of normal operation: that is what it gets back. A unit
        # that offers no such stage is never sent it and keeps the one it shows, so that one is put back:
        # asked for "auto" instead, it stayed on its top stage for the rest of the run.
        back = normal if not unit.fan_modes or normal in unit.fan_modes else unit.fan_mode or normal
        new = replace(
            mem,
            running_since_ts=now,
            stopped_since_ts=None,
            last_command_ts=now,
            last_hvac_mode="heat",
            last_target=target,
            learning_bins=bins,
            learning_until_ts=learning_until,
            fan_turned_up_from=back if up else None,
            fan_turned_up_to=up,
            lagging_since_ts=None,
            boiler_helps=False,
            resting=False,
            off_for_pause=False,
            lifted=False,
            phase_since_ts=now,
            above_cap_since_ts=None, reading_high_since_ts=None,
            fan_normal=normal,
            push_more_k=0.0,
            drying_held=bool(drying) and load != "boost",
        )
        return cmd(HEAT_PUMP_PLAN_HEAT, "start", reason, target=target, fan=up or normal, load=load), new

    # ---- running: not worth it any more, or nobody wants the served rooms warm --------------
    if not (permitted and awake):
        if not awake:
            reason, load = "comfort_time_over", "eco"
        elif not permitted:
            load = "eco"
        # Out of a long rest its fan has run all along: a run-on blows nothing warm into the rooms. A run
        # resumed out of a rest has its minimum run from the resume (review 2026-10-30: stopped two minutes in).
        rested = mem.resting and (stood_s(unit, now) or 0.0) >= p.heat_pump_fan_run_on_s
        if awake and mem.resting:
            # Gas cheaper while a room still wants heat: it rests on in heat mode, from where it restarts softly once
            # the heat pump is worth it again (the rest below). Off only once gas stayed cheaper for an hour.
            since = mem.econ_rest_since_ts if mem.econ_rest_since_ts is not None else now
            if now - since >= ECON_REST_MAX_S:
                return stop(reason, run_on=not rested)
            if rest_failed(unit, mem.phase_since_ts or mem.running_since_ts, now, frozen):
                return stop("rest_not_reached")
            if since != mem.econ_rest_since_ts:
                mem = replace(mem, econ_rest_since_ts=since)
            return keep_heating(mem, reason, load, floor_setpoint(unit))
        ran_since = mem.running_since_ts if mem.resting else (mem.phase_since_ts or mem.running_since_ts)
        if not rested and not min_run_over(inp, mem, ran_since):
            # Finish the minimum run at the setpoint it has, unless that is the full power of a quick
            # heat-up: left at 30 °C, the unit would drive the rooms on for the rest of the minimum run.
            # The same for a drying's setpoint, three degrees above its reading.
            boosted = mem.drying_held or (mem.last_target is not None and mem.last_target >= BOOST_C)
            # Without any reading the floor, rather than 30 °C held on (review 2026-11-08).
            own_latch = (latch_now(unit, mem, now, inp.rooms, frozen) or floor_setpoint(unit)) if boosted else mem.last_target
            if mem.drying_held:
                mem = replace(mem, drying_held=False)
            return keep_heating(mem, reason, load, own_latch, waiting="min_run_time", at_once=boosted)
        # Gas cheaper while a room still wants heat: it will be wanted again soon. A start from fan only or off boosts to
        # 67-74 Hz and 1.0-1.1 kW (seen 2026-10-31), one in heat mode starts softly at 25 Hz: it rests at the floor.
        # Nobody wanting the rooms warm (away, mode off, frost protection), it is switched off: a rest of a day costs more.
        heating = not active or unit.hvac_mode == "heat"
        if awake and heating and frozen:
            # During a defrost and its hold its own reading falls to 15.5-17.5 °C, and the floor seemed not to rest it
            # (review 2026-11-02): it was stopped by mode. The setpoint is held, and rest or stop decided after it.
            return keep_heating(mem, reason, load, mem.last_target)
        if awake and heating and floor_rests(unit, now):
            rest = replace(
                mem, resting=True, phase_since_ts=now, above_cap_since_ts=None, reading_high_since_ts=None,
                econ_rest_since_ts=now, learning_until_ts=None, drying_held=False,
            )
            return keep_heating(rest, reason, load, floor_setpoint(unit), at_once=True)
        return stop(reason, run_on=not rested)

    # ---- a quick heat-up: full power, at once, also out of a rest ---------------------------
    if boost:
        if mem.resting or mem.drying_held:
            mem = replace(mem, resting=False, phase_since_ts=now if mem.resting else mem.phase_since_ts, drying_held=False)
        return keep_heating(mem, reason, load, BOOST_C, at_once=True)

    # ---- resting at the lowest setpoint, in heat mode -----------------------------------------
    phase_start = mem.phase_since_ts if mem.phase_since_ts is not None else mem.running_since_ts
    if mem.resting and not drying:
        floor = floor_setpoint(unit)
        if need:
            if now - (phase_start or now) < p.heat_pump_min_off_s:
                return keep_heating(mem, reason, load, floor, waiting="min_off_time")
            # half a degree above its reading: it restarts softly, and runs a degree below it once its reading jumped;
            # a compressor the floor has not stopped yet is held at once
            if runs(unit):
                target = latch_running(unit.indoor_temp, unit, inp.rooms)
            elif inp.push:
                target = pushed_setpoint(inp, mem, starting=True)[0]
            else:
                target = latch_start(ref_reading(unit, mem, now), unit, inp.rooms)
            resumed = replace(mem, resting=False, phase_since_ts=now, push_more_k=0.0, above_cap_since_ts=None, reading_high_since_ts=None)
            return keep_heating(resumed, "resumed_at_minimum", load, target, at_once=True)
        # Preview: a pause so long that resting through it costs more than the start after it (looked ahead, every cycle).
        long_pause = inp.rest_or_off is not None and inp.rest_or_off.verdict == "off"
        if long_pause and active and not frozen and not dries:
            return stop("off_long_pause", run_on=(stood_s(unit, now) or 0.0) < p.heat_pump_fan_run_on_s)
        # A unit the lowest setpoint does not stop runs on at whatever speed it likes: stopped by mode.
        if rest_failed(unit, phase_start, now, frozen):
            return stop("rest_not_reached")
        return keep_heating(mem, "rooms_warm_compressor_rests" if gap is not None else "room_data_missing", load, floor)

    # ---- running at its least speed ------------------------------------------------------------
    own = unit.indoor_temp
    # The boiler helps only rooms whose radiator may heat (2026-10-30): one whose thermostat is switched off by hand
    # or silent takes no boiler heat, and kept the help on, the unit saying the boiler takes the peak, until every
    # room was at its target. The unit itself, set higher where no boiler helps, heats every room it serves.
    judged = [r for r in known if r.heating_allowed] if inp.boiler_can_help else known
    at_targets = bool(known) and all(r.temperature >= r.target for r in judged)
    # Only a real run tells whether the rooms lag; a planned one heats nothing.
    lagging = active and any(lags(r, now, inp.rises) for r in judged)
    late = active and any(behind(r, now) for r in judged)
    lagging_since = (mem.lagging_since_ts if mem.lagging_since_ts is not None else now) if lagging else None
    if inp.push:
        # pushed first: the boiler comes for a room still behind half an hour later, a preheat running late alike
        behind_now = lagging or late or (active and any(far_below(r, now, inp.rises) for r in judged))
        # what is judged since the run began is first known half an hour in: it lagged from the beginning then
        first = inp.rises is not None and not late and phase_start is not None and now - phase_start <= push.SILENT_WAIT_S + CYCLES_S
        lagging_since = (mem.lagging_since_ts if mem.lagging_since_ts is not None else phase_start if first else now) if behind_now else None
        lag_due = lagging_since is not None and now - lagging_since >= push.HELP_AFTER_S
    else:
        lag_due = late or (lagging_since is not None and now - lagging_since >= LAG_S)
    # "Warm up slower" lets the boiler help only at its comfort floor, and then, as "boiler helps", until every room is there.
    due = active and any(below_floor(r, now) for r in judged) if inp.help_at_floor else lag_due
    helps = (mem.boiler_helps or due) and inp.boiler_can_help
    was_lifted, lifted = mem.lifted, mem.lifted and (inp.push or (not inp.boiler_can_help and inp.may_lift))
    if at_targets:
        # the boiler helps until every room is there, not only while one lags; a lift alike
        helps, lagging_since, lifted = False, None, inp.push and mem.lifted
    if (lagging_since, helps, lifted) != (mem.lagging_since_ts, mem.boiler_helps, mem.lifted):
        mem = replace(mem, lagging_since_ts=lagging_since, boiler_helps=helps, lifted=lifted)
    # Without a boiler to help, a lagging room may have the unit set higher, up to `CAP_LIFT_K`, and a lift stays
    # until every room is there. A room merely short, as after each resume, leaves the cap at its least speed
    # (review 2026-10-30: up to 1.5 degrees above its reading, 48-67 Hz, with no room lagging). A preheat that is
    # behind lifts as well, however fast it climbs: it lets the boiler help, too. "Warm up slower" lifts never.
    lifting = not inp.boiler_can_help and inp.may_lift and (lagging_since is not None or late or lifted)
    cap = CAP_LIFT_K if lifting else CAP_K

    # ---- a drying: a little stronger, set at once, also out of a rest, and held ---------------------------
    if drying:
        if frozen:
            return keep_heating(mem, reason, load, mem.last_target)  # its reading says nothing: the fan goes up only
        # A rest at its ceiling during the drying ends after the minimum pause, as any rest.
        ceiling_rest = mem.resting and any(
            r.drying.started_ts is not None and phase_start is not None and phase_start > r.drying.started_ts for r in drying
        )
        if ceiling_rest and now - phase_start < p.heat_pump_min_off_s:
            return keep_heating(mem, reason, load, floor_setpoint(unit), waiting="min_off_time")
        # A setpoint the unit did not carry out was forgotten for the repeat (review 2026-11-02: never sent again).
        if not mem.drying_held or mem.resting or mem.last_target is None:
            target = drying_setpoint(ref_reading(unit, mem, now), unit, inp.rooms)
            dry = replace(
                mem, drying_held=True, resting=False, phase_since_ts=now if mem.resting else phase_start,
                above_cap_since_ts=None, reading_high_since_ts=None, econ_rest_since_ts=None,
            )
            return keep_heating(dry, reason, load, target, at_once=True)
        # Set anew only where it stopped itself during the drying, once per stop, at the pace of an adjustment.
        stood = stood_s(unit, now)
        if stood is not None and stood >= STAND_S:
            answered = max((ts for ts in (mem.last_command_ts, mem.stop_noted_ts) if ts is not None), default=None)
            stopped_at = stopped_ts(unit)  # not `stop`: that is the function that stops the unit
            if answered is None or (stopped_at is not None and stopped_at > answered):
                target = drying_setpoint(own, unit, inp.rooms)
                again = replace(mem, stop_noted_ts=now)
                if goes_out(again, target):
                    return keep_heating(again, reason, load, target)
                if target is None or (mem.last_target is not None and abs(target - mem.last_target) < ADJUST_MIN_STEP_K):
                    mem = again
        return keep_heating(mem, reason, load, mem.last_target)

    # No served room known any more, past the grace period for the sensors after a restart: as for warm rooms, or a dead
    # sensor held it at its least speed for good (review 2026-11-08).
    blind = gap is None and bool(wanted)
    if (warm or blind) and min_run_over(inp, mem, phase_start, gap if warm else None) and not learning_active:
        done = "target_reached" if warm else "room_data_missing"
        # A unit found off (switched off at the unit, a start it did not carry out) is not switched on to rest.
        heating = not active or unit.hvac_mode == "heat"
        if heating and frozen:
            return keep_heating(mem, done, load, mem.last_target)  # decided after the defrost, as above
        if heating and floor_rests(unit, now):
            rest = replace(
                mem, resting=True, phase_since_ts=now, above_cap_since_ts=None, reading_high_since_ts=None, drying_held=False
            )
            return keep_heating(rest, "rooms_warm_compressor_rests" if warm else done, load, floor_setpoint(unit), at_once=True)
        # In a cold room the lowest setpoint is too close to its reading to stop it: stopped by mode.
        return stop(done)
    # Pushed first, a unit that stopped itself with its rooms all but there is not driven on for the last bit: its reading
    # is as high as it goes then, and each further run is a short one (seen in a test: 44 minutes, then 14 and 12).
    nearly = gap is not None and gap >= -push.NEARLY_K and stands_since_it_ran(mem, now) and not learning_active and not dries
    if inp.push and nearly and active and not frozen and unit.hvac_mode == "heat" and floor_rests(unit, now):
        rest = replace(mem, resting=True, phase_since_ts=now, above_cap_since_ts=None, reading_high_since_ts=None)
        return keep_heating(rest, "rooms_warm_compressor_rests", load, floor_setpoint(unit), at_once=True)
    waiting = "min_run_time" if (warm or blind) and not learning_active else None
    hold_reason = "target_reached" if warm else ("boiler_adds_peak" if mem.boiler_helps else reason)
    boosted = mem.last_target is not None and mem.last_target >= BOOST_C

    # During a defrost and a quarter of an hour after it the readings say nothing: the setpoint is held.
    if frozen and not boosted:
        if mem.above_cap_since_ts is not None or mem.reading_high_since_ts is not None:
            mem = replace(mem, above_cap_since_ts=None, reading_high_since_ts=None)
        return keep_heating(mem, hold_reason, load, mem.last_target, waiting=waiting)

    # The end of a drying: straight back to its least speed.
    if mem.drying_held:
        target = latch_now(unit, mem, now, inp.rooms)
        down = replace(
            mem, drying_held=False, above_cap_since_ts=None, reading_high_since_ts=None, came_down_ts=now if runs(unit) else None
        )
        return keep_heating(down, "holding_at_minimum", load, target, waiting=waiting, at_once=True)

    # Set once: a unit taken over, the first cycle after an update, the end of a quick heat-up.
    if mem.last_target is None or mem.phase_since_ts is None or boosted:
        floor = floor_setpoint(unit)
        if not need and not boosted and mem.last_target is not None and mem.last_target <= floor:
            # Found at the floor with no room short: a rest that a moment out of reach or the update from 0.6.8
            # left off the record (review 2026-10-30: it was resumed for no room, two beeps and a run).
            rest = replace(mem, resting=True, phase_since_ts=now, above_cap_since_ts=None, reading_high_since_ts=None)
            return keep_heating(rest, "rooms_warm_compressor_rests", load, floor)
        target = latch_now(unit, mem, now, inp.rooms, frozen)
        if inp.push and not warm and not frozen:
            # Its least speed is a degree below its reading: a unit that shows no frequency does not heat there. Seen
            # Seen in use: a start its cloud lost was taken over at 19.5 with the room 0.6 short, ten minutes long.
            target = pushed_setpoint(inp, mem, starting=True)[0] or target
        if target is None and boosted:
            target = floor_setpoint(unit)  # no reading at all: the floor, rather than 30 °C held on (review 2026-11-08)
        latched = replace(
            mem, phase_since_ts=phase_start, above_cap_since_ts=None, reading_high_since_ts=None,
            # set once more from its own reading after a while, also where a defrost had it set from the intake sensor
            came_down_ts=now if boosted and (runs(unit) or frozen) else None,
        )
        return keep_heating(latched, "holding_at_minimum", load, target, waiting=waiting, at_once=True)

    # "Air conditioner pushes first": the setpoint follows the room, a step every ten minutes, and nothing below sets it.
    if inp.push:
        return _push(inp, mem, keep_heating, "target_reached" if warm else reason, load, waiting)

    # A lift that ended sets the unit back to its least speed at once (review 2026-10-30): left up to half a degree
    # above its reading, within the cap, it ran on at 52 Hz and about 730 W for two hours with every room warm.
    if was_lifted and not lifted and may_run(unit):
        target = latch_running(own, unit, inp.rooms)
        if target is not None and mem.last_target - target >= ADJUST_MIN_STEP_K:
            down = replace(mem, above_cap_since_ts=None, reading_high_since_ts=None, came_down_ts=now if runs(unit) else None)
            return keep_heating(down, "holding_at_minimum", load, target, waiting=waiting, at_once=True)

    # It stopped itself although a room is short: the office warmed (a PC of up to 460 W), or the unit
    # stops closer to its setpoint than a PortaSplit. Set anew it keeps working for the other rooms. A stop
    # not answered yet is answered once: with a setpoint, or, where that would be the one it has, by its own
    # thermostat; its reading falling on while it stands is no new stop to be set lower for.
    stood = stood_s(unit, now)
    if need and stood is not None and stood >= STAND_S:
        stopped_at = stopped_ts(unit)
        answered = max((ts for ts in (mem.last_command_ts, mem.stop_noted_ts) if ts is not None), default=None)
        if answered is None or (stopped_at is not None and stopped_at > answered):
            target = latch_start(own, unit, inp.rooms)
            again = replace(mem, stop_noted_ts=now, above_cap_since_ts=None, reading_high_since_ts=None)
            if goes_out(again, target):
                return keep_heating(again, "relatched_unit_stopped", load, target, waiting=waiting)
            if target is None or (mem.last_target is not None and abs(target - mem.last_target) < ADJUST_MIN_STEP_K):
                mem = again  # nothing to send: noted, and its own thermostat restarts it
        # It does not restart: set where it starts, five minutes after its last setpoint or a stop left to its own thermostat.
        # A stop not answered yet comes first. Once it runs its reading jumps to about the setpoint, where it holds about 28 Hz,
        # and rises away from it to where it is set a degree below (`relatched_reading_rose`). A unit found off takes no
        # setpoint for a start: the tries to start it go on instead.
        told = mem.last_target
        answered = max((ts for ts in (mem.last_command_ts, mem.stop_noted_ts) if ts is not None), default=None)
        wait = WAKE_HELPED_S if helps else WAKE_S
        settled_since = answered is not None and (stopped_at is None or stopped_at <= answered) and now - answered >= wait
        paused = stopped_at is None or now - stopped_at >= p.heat_pump_min_off_s
        # A planned run heats nothing and is not woken. "Warm up slower" chose the slow way: only from its comfort floor.
        short_by = SLOWER_FLOOR_K if inp.help_at_floor else LAG_BELOW_K
        short_now = gap is not None and gap <= -short_by and active and unit.hvac_mode == "heat"
        if short_now and settled_since and paused and own is not None and told is not None:
            target = _held(own + CAP_LIFT_K, unit, inp.rooms)
            if target is not None and target - told >= ADJUST_MIN_STEP_K:
                woken = replace(mem, stop_noted_ts=now, came_down_ts=now)
                return keep_heating(woken, "woken_unit_stands", load, target, waiting=waiting, at_once=True)

    # Its reading fell well below the setpoint while it runs (the office cooled, a door open): its own
    # controller would climb past the least speed. Set anew from its reading after a while.
    if may_run(unit) and own is not None and mem.last_target is not None and mem.last_target - own > cap:
        since = mem.above_cap_since_ts if mem.above_cap_since_ts is not None else now
        if now - since >= CAP_HOLD_S:
            target = latch_running(own, unit, inp.rooms) if not lifting else _held(own + cap, unit, inp.rooms)
            if goes_out(mem, target):
                down = replace(mem, above_cap_since_ts=None, reading_high_since_ts=None)
                return keep_heating(down, "relatched_reading_fell", load, target, waiting=waiting)
        if since != mem.above_cap_since_ts:
            mem = replace(mem, above_cap_since_ts=since)
    elif mem.above_cap_since_ts is not None:
        mem = replace(mem, above_cap_since_ts=None)

    # Some time after a higher speed its reading has come down with it: once more, and only down. Only where a frequency
    # shows it: without one the reading is the room's, and nothing would raise a setpoint set below it again. Only by a
    # degree and more, with the setpoint at or above its reading: half a degree below it holds the least speed as well
    # (-1.5 to -0.5: 24 Hz), and its reading moves in half degrees as the office warms and cools. One sample half a degree
    # lower set back a setpoint its rising reading had just raised, 20.5 and 20 by turns, all through a run (review 2026-11-08).
    settled_run = runs(unit) and unit.compressor_running_s is not None and unit.compressor_running_s >= SETTLE_S
    if mem.came_down_ts is not None and now - mem.came_down_ts >= SETTLE_S and settled_run:
        mem = replace(mem, came_down_ts=None)
        if not lifting:
            target = latch_running(own, unit, inp.rooms)
            if target is not None and mem.last_target is not None and mem.last_target - target >= SETTLE_DOWN_K:
                down = replace(mem, above_cap_since_ts=None, reading_high_since_ts=None)
                return keep_heating(down, "holding_at_minimum", load, target, waiting=waiting, at_once=True)

    # Its reading rose towards where it stops itself (the office warmed): set a degree below it, where it holds its least
    # speed. Also while no room is short and it runs through (2026-11-08 14:10-14:43: at setpoint 20 and its own 22 °C it
    # stopped itself three times, stood 7-9 minutes each, and every start from a stop is a hard one). Only from
    # `READING_JUMP_K` above: the chase of every half degree cost 20 beeps in a night (2026-10-29/30). The rooms rest it.
    follows = not dries and not lifting
    high = None if own is None or mem.last_target is None else own - mem.last_target
    if follows and runs(unit) and high is not None and high >= READING_JUMP_K:
        since = mem.reading_high_since_ts if mem.reading_high_since_ts is not None else now
        if high >= UNIT_HYSTERESIS_K or now - since >= READING_HIGH_S:
            target = latch_running(own, unit, inp.rooms)
            if goes_out(mem, target):
                up = replace(mem, reading_high_since_ts=None, came_down_ts=now)
                return keep_heating(up, "relatched_reading_rose", load, target, waiting=waiting)
        if since != mem.reading_high_since_ts:
            mem = replace(mem, reading_high_since_ts=since)
    elif mem.reading_high_since_ts is not None:
        mem = replace(mem, reading_high_since_ts=None)

    # Without a boiler a lagging room has the unit set half a degree higher every `LAG_S`, up to the lift cap.
    if lifting and lag_due and own is not None and mem.last_target is not None and mem.last_target - own < CAP_LIFT_K:
        step = max(SETPOINT_STEP, unit.target_temp_step or 0.0)
        target = _held(min(mem.last_target + step, own + CAP_LIFT_K), unit, inp.rooms)
        if goes_out(mem, target):
            lift = replace(mem, lagging_since_ts=now, lifted=True)
            return keep_heating(lift, "heat_pump_only_lift", load, target, waiting=waiting)

    # the normal case: the setpoint held, nothing sent
    return keep_heating(mem, hold_reason, load, mem.last_target, waiting=waiting)


def _push(
    inp: ControlInputs, mem: ControlMemory, keep_heating, reason: str, load: str | None, waiting: str | None
) -> tuple[HeatPumpCommand, ControlMemory]:
    """One cycle of "air conditioner pushes first" for a running unit: a step where one is due, else the setpoint held."""
    now, unit = inp.now_ts, inp.heat_pump
    last = max((ts for ts in (mem.push_step_ts, mem.last_command_ts) if ts is not None), default=None)
    # its own reading reached the setpoint: it is about to stop itself, minutes after its start
    risen = reading_risen(inp, mem)
    stopped = stopped_since_step(mem)
    if last is not None and now - last < (push.RISE_S if (risen or stopped) and reason != "target_reached" else push.STEP_S):
        return keep_heating(mem, reason, load, mem.last_target, waiting=waiting)
    if stopped and unit.indoor_temp is not None:
        mem = replace(mem, push_more_k=min(mem.push_more_k + push.STOPPED_MORE_K, push.ABOVE_MAX_K))
    target, summed = pushed_setpoint(inp, mem)
    above = unit.indoor_temp is not None and target is not None and target - unit.indoor_temp > CAP_K
    # above its least speed: neither its heat-up rate nor its COP is learned from such a run, as in a lift
    mem = replace(mem, push_k=summed, push_step_ts=now, lifted=above)
    if target is None or mem.last_target is None or abs(target - mem.last_target) < ADJUST_MIN_STEP_K:
        return keep_heating(mem, reason, load, mem.last_target, waiting=waiting)
    return keep_heating(mem, "pushed_for_the_room", load, target, waiting=waiting, at_once=risen or stopped)
