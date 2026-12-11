"""The balancing run (plan Abgleich §6): a thermal balance by hand, done by Thriftherm in one night.

Pure logic, no Home Assistant import. Started by the user (button or action), it waits for the night (and, if asked, for
one before a free day), sets every room taking part to its comfort target as an override of the schedules, and once they
hold it for half an hour narrows the flow down by halves: the upper bound is the flow that holds, the lower the
boiler's minimum, each stage of 90 minutes tests the middle. After four stages, the least flow that held is known to a
sixteenth of the range; the flow goes two degrees above it until the rooms are back at their targets, and the schedules
apply again. The result sets the level of the critical room's line (half a degree above what held, on trial) and caps
the others' at it (`apply_result`); its band gets the probe's half-degree steps (boiler_learning.probe).

Anything that disturbs the run ends it at once: a window, hot water, a target changed, frost, a room more than a degree
below its target, a boiler fault, the control not active, the weather moving more than three degrees, the end time,
the stop button. A run ended so takes nothing, unless a stage had already found where a room no longer held.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field, replace

from ..models import RoomResult
from . import boiler_load as load
from .boiler_memory import ADJUSTMENTS_STORED, CORRECTION_LIMIT_K, BoilerMemory, cold_weight, correction

IDLE = "idle"
WAITING = "waiting"
PREPARING = "preparing"
STEPPING = "stepping"
RECOVERING = "recovering"
ACTIVE = (PREPARING, STEPPING, RECOVERING)
PHASES = (IDLE, WAITING, *ACTIVE)

TARGET_REASON = "balancing_run"  # the rooms' target reason while it runs (engines/room.py)
NIGHT_FROM_H = 22.0  # a run begins at night, when sun and people disturb least ...
NIGHT_UNTIL_H = 3.0  # ... or at once if pressed after this but before this
STAGES = 4
STAGE_S = 90 * 60.0  # the trend's window (boiler_load.TREND_WINDOW_S)
SETTLE_K = 0.2  # every room this close to its comfort ...
SETTLE_S = 30 * 60.0  # ... this long: the first stage begins
SETTLE_MAX_S = 2 * 3600.0  # not settled by then: the run ends, unless every room short of it still warms up ...
PREPARE_MAX_S = 6 * 3600.0  # ... and this long at most (rooms cold after an absence; decided 04.12.2026)
RISING_K_H = 0.05  # a room short of its comfort that rises at least this fast still warms up
HELD_BELOW_K = 0.5  # a room held a stage that ends at most this far below its target ...
HELD_FALL_K_H = -0.1  # ... and falls no faster than this
TOO_COLD_K = 1.0  # a room this far below its target ends the run
RECOVER_K = 2.0  # what goes above the flow that held, to get the rooms back
RECOVER_MAX_S = 2 * 3600.0
WEATHER_K = 3.0
MIN_RANGE_K = 2.0  # less between the flow sent and the minimum: nothing to narrow down
NARROW_ENOUGH_K = 1.0
RESULT_RESERVE_K = 0.5  # the line is set this far above what held
MIN_ROOMS = 2
LOG_KEPT = 3
HOT_WATER_S = 600.0  # hot water seen within this: the run ends (the boiler's flow is not the rooms')
# a run without an end asked for: what preparation, stages and recovery may take at most, and a margin
AFTER_PREPARING_S = STAGES * STAGE_S + RECOVER_MAX_S + 1800.0  # once the stages begin, they get their full time
LONGEST_S = PREPARE_MAX_S + AFTER_PREPARING_S
WAIT_MAX_S = 8 * 86_400.0  # a week and a day without a night it may run in: it gives up


@dataclass(frozen=True)
class Inputs:
    now_ts: float
    local_hour: float  # 0-24, local time
    free_night: bool  # the night now or the coming one is followed by a free day
    rooms: tuple[RoomResult, ...]
    comfort: Mapping[str, float]  # each room's comfort target
    outdoor_c: float | None
    hot_water: bool
    frost: bool
    boiler_ok: bool  # its data come and it reports no fault
    control_active: bool  # the boiler control is active
    heating_season: bool
    normal_flow_c: float | None  # what the control would send now: the curve and the highest line
    flow_min_c: float
    flow_max_c: float
    away: bool = False  # the operating mode is away: no night of comfort for an empty home
    load_class: str | None = None  # the load class in use (boiler_load): the result belongs to its lines
    boiler_blocked_by_mode: bool = False  # the operating mode keeps the boiler blocked (heat pump only)


@dataclass(frozen=True)
class Out:
    flow_c: float | None = None  # the flow to send instead of the control's; None: the control's own
    targets: Mapping[str, float] = field(default_factory=dict)  # each room's target, over its schedule
    learning_paused: bool = False
    valves_limited: bool = True  # False: no valve opens in part by another room's flow, as "all valves open" by hand
    result: dict | None = None  # the limit found, once the run ends with one


@dataclass(frozen=True)
class Run:
    phase: str = IDLE
    rooms: tuple[str, ...] = ()
    until_ts: float | None = None
    until_asked: bool = False  # the end was asked for: it holds; else the run takes as long as it needs
    free_day_only: bool = False
    load_class: str | None = None  # the class the stages measured in
    phase_since_ts: float | None = None
    settled_since_ts: float | None = None
    reached: tuple[str, ...] = ()  # rooms at their comfort once while preparing: their thermostat swings them about it
    start_outdoor_c: float | None = None
    hi_c: float | None = None  # the least flow known to hold
    lo_c: float | None = None  # the most known not to (or the minimum)
    test_c: float | None = None
    stage: int = 0
    failed: bool = False  # a stage found a room that no longer held
    critical: str | None = None
    reason: str | None = None  # why it ended, or why it could not begin
    log: tuple[dict, ...] = ()  # the last runs: when, why they ended, what was found

    def to_storage(self) -> dict:
        # A run under way is not kept: a restart ends it, and says so in the log. One waiting for its night is kept.
        out: dict = {"log": [dict(entry) for entry in self.log]}
        if self.phase == WAITING:
            out["waiting"] = {
                "rooms": list(self.rooms), "free_day_only": self.free_day_only, "since_ts": self.phase_since_ts,
                "until_ts": self.until_ts if self.until_asked else None,
            }
        elif self.phase in ACTIVE:
            out["under_way"] = True
        return out

    @classmethod
    def from_storage(cls, data: object, now_ts: float | None = None) -> Run:
        if not isinstance(data, dict) or not isinstance(data.get("log"), list):
            return cls()
        log = tuple(dict(e) for e in data["log"][-LOG_KEPT:] if isinstance(e, dict) and isinstance(e.get("reason"), str))
        if data.get("under_way") is True:
            entry = {"ts": now_ts, "reason": "restart", "stages": 0}
            return cls(reason="restart", log=(*log, entry)[-LOG_KEPT:])
        waiting = data.get("waiting")
        if isinstance(waiting, dict) and isinstance(waiting.get("rooms"), list):
            since = waiting.get("since_ts")
            until = waiting.get("until_ts")
            return cls(
                phase=WAITING, rooms=tuple(str(r) for r in waiting["rooms"]), free_day_only=waiting.get("free_day_only") is True,
                phase_since_ts=float(since) if isinstance(since, (int, float)) else now_ts,
                until_ts=float(until) if isinstance(until, (int, float)) else None, until_asked=isinstance(until, (int, float)),
                log=log,
            )
        return cls(log=log)


def _refused(inp: Inputs, rooms: tuple[str, ...]) -> str | None:
    if not inp.control_active:
        return "boiler_control_not_active"
    if inp.boiler_blocked_by_mode:
        return "mode_heat_pump_only"  # the run's fixed flow would release a boiler the mode keeps blocked
    if not inp.heating_season:
        return "not_heating_season"
    if inp.away:
        return "away"
    if inp.outdoor_c is None:
        return "outdoor_unknown"
    if not inp.boiler_ok:
        return "boiler_fault"
    if len(rooms) < MIN_ROOMS:
        return "too_few_rooms"
    if any(r.window_open for r in inp.rooms if r.key in rooms):
        return "window_open"
    if any(r.temperature is None for r in inp.rooms if r.key in rooms):
        return "temperature_missing"  # nothing to judge the room by
    if inp.normal_flow_c is None or inp.normal_flow_c - inp.flow_min_c < MIN_RANGE_K:
        return "flow_at_minimum"
    return None


def start(
    run: Run, inp: Inputs, rooms: tuple[str, ...], until_ts: float | None, free_day_only: bool, at_once: bool = False,
) -> Run:
    """Begin, or wait for the night; with a reason and nothing begun where it cannot run. `until_ts` is the end asked
    for (it holds), None for as long as it needs (LONGEST_S at most). `at_once` begins now, night or not: the user
    judges that the evening is dark and quiet enough."""
    refused = _refused(inp, rooms)
    if refused is not None:
        return replace(Run(log=run.log), reason=refused)
    asked = until_ts is not None and until_ts > inp.now_ts
    waiting = Run(
        phase=WAITING, rooms=tuple(rooms), until_ts=until_ts if asked else None, until_asked=asked,
        free_day_only=free_day_only, phase_since_ts=inp.now_ts, log=run.log,
    )
    return _begin(waiting, inp) if at_once else _begin_if_night(waiting, inp)


def _night(inp: Inputs) -> bool:
    return inp.local_hour >= NIGHT_FROM_H or inp.local_hour < NIGHT_UNTIL_H


def _begin_if_night(run: Run, inp: Inputs) -> Run:
    if not _night(inp) or (run.free_day_only and not inp.free_night) or inp.away:
        return run
    if _refused(inp, run.rooms) is not None:
        return run  # waits for a night it can run in
    return _begin(run, inp)


def _begin(run: Run, inp: Inputs) -> Run:
    # the end asked for holds; without one the run takes as long as it needs (decided 01.12.2026), its rooms keeping their
    # comfort over the setback meanwhile: the longest its own phases may take, which they end before
    until = run.until_ts if run.until_asked and run.until_ts is not None else inp.now_ts + LONGEST_S
    return replace(
        run, phase=PREPARING, phase_since_ts=inp.now_ts, settled_since_ts=None, reached=(), start_outdoor_c=inp.outdoor_c,
        until_ts=until,
    )


def _preparing_too_long(elapsed: float, rooms, inp: Inputs, reached: tuple[str, ...] = ()) -> bool:
    if elapsed >= PREPARE_MAX_S:
        return True
    if elapsed < SETTLE_MAX_S:
        return False
    # past the usual time only while every room short of its comfort still warms up
    return any(
        not _settled(r, inp, reached) and (r.trend_k_per_h is None or r.trend_k_per_h < RISING_K_H) for r in rooms
    )


def stop(run: Run, now_ts: float) -> Run:
    """The stop button: whatever runs ends; nothing is taken."""
    if run.phase == IDLE:
        return run
    return _end(run, now_ts, "stopped", take=False)


def end(run: Run, now_ts: float, reason: str) -> Run:
    """Ended from outside the cycle (a change by hand): nothing is taken."""
    return run if run.phase == IDLE else _end(run, now_ts, reason, take=False)


def _end(run: Run, now_ts: float, reason: str, take: bool) -> Run:
    result = _result(run, now_ts) if take else None
    entry = {"ts": now_ts, "reason": reason, "stages": run.stage, **({"result": result} if result else {})}
    return Run(reason=reason, log=(*run.log, entry)[-LOG_KEPT:])


def _result(run: Run, now_ts: float) -> dict | None:
    if not run.failed or run.hi_c is None:
        return None
    return {
        "flow_c": run.hi_c, "critical": run.critical, "outdoor_c": run.start_outdoor_c, "stages": run.stage, "ts": now_ts,
        "class": run.load_class,
    }


def _taking_part(run: Run, inp: Inputs) -> list[RoomResult]:
    return [r for r in inp.rooms if r.key in run.rooms]


def _disturbed(run: Run, inp: Inputs) -> str | None:
    rooms = _taking_part(run, inp)
    if not inp.control_active:
        return "boiler_control_not_active"
    if inp.boiler_blocked_by_mode:
        return "mode_heat_pump_only"
    if not inp.boiler_ok:
        return "boiler_fault"
    if inp.frost:
        return "frost"
    if inp.hot_water:
        return "hot_water"
    if any(r.window_open for r in rooms):
        return "window_open"
    if any(r.temperature is None for r in rooms):
        return "temperature_missing"  # it would count as at its target, and as held (audit 2026-12)
    if any(r.target_reason != TARGET_REASON for r in rooms):
        return "target_changed"  # a change by hand, or "back to automatic"
    if inp.outdoor_c is None or run.start_outdoor_c is None or abs(inp.outdoor_c - run.start_outdoor_c) > WEATHER_K:
        return "weather_changed"
    if run.phase != PREPARING and any(_below(r, inp) > TOO_COLD_K for r in rooms):
        return "too_cold"
    return None


def _below(r: RoomResult, inp: Inputs) -> float:
    target = inp.comfort.get(r.key, r.target)
    return 0.0 if r.temperature is None else round(target - r.temperature, 2)


def _settled(r: RoomResult, inp: Inputs, reached: tuple[str, ...] = ()) -> bool:
    """At its comfort (above is settled too), or close to it and no longer falling: holding, as a balance by hand asks.
    Night of 2026-11-30: the bath climbed 0.3 K an hour and never came within SETTLE_K; the run ended without a stage.
    A room that got to its comfort once holds within HELD_BELOW_K, falling or not: its thermostat swings it about the
    target (evening of 2026-12-05: the living room 19.6 to 20.4 around its 20; never all settled at once)."""
    below = _below(r, inp)
    if below <= SETTLE_K:
        return True
    if r.key in reached:
        return below <= HELD_BELOW_K
    return below <= HELD_BELOW_K and r.trend_k_per_h is not None and r.trend_k_per_h >= 0.0


def _out(run: Run, inp: Inputs, result: dict | None = None) -> Out:
    if run.phase not in ACTIVE:
        return Out(result=result)
    flow = None
    if run.phase == STEPPING:
        flow = run.test_c
    elif run.phase == RECOVERING:
        flow = min((run.hi_c or inp.flow_min_c) + RECOVER_K, inp.flow_max_c)
    targets = {k: inp.comfort[k] for k in run.rooms if k in inp.comfort}
    return Out(flow_c=flow, targets=targets, learning_paused=True, valves_limited=False)


def targets(run: Run, inp: Inputs) -> dict[str, float]:
    """The targets the rooms taking part get over their schedules while the run is under way."""
    return dict(_out(run, inp).targets)


def _middle(hi: float, lo: float) -> float:
    return math.ceil((hi + lo) / 2.0 * 2.0) / 2.0  # to the half degree, the warmer side


def step(run: Run, inp: Inputs) -> tuple[Run, Out]:
    """One cycle: the run as it goes on, and what it asks of the control now."""
    now = inp.now_ts
    if run.phase == IDLE:
        return run, Out()
    if run.phase == WAITING:
        if now - (run.phase_since_ts or now) > WAIT_MAX_S:
            return _end(run, now, "no_night", take=False), Out()
        run = _begin_if_night(run, inp)
        # waiting, or begun just now: the rooms get the run's targets with the next cycle, judged from then on
        return run, _out(run, inp)
    if run.until_ts is not None and now >= run.until_ts:
        ended = _end(run, now, "time_up", take=True)
        return ended, _out(ended, inp, _result(run, now))
    if (why := _disturbed(run, inp)) is not None:
        ended = _end(run, now, why, take=True)
        return ended, _out(ended, inp, _result(run, now))
    rooms = _taking_part(run, inp)
    if run.phase == PREPARING:
        reached = (*run.reached, *(r.key for r in rooms if _below(r, inp) <= SETTLE_K and r.key not in run.reached))
        run = replace(run, reached=reached)
        settled = all(_settled(r, inp, reached) for r in rooms)
        since = (run.settled_since_ts or now) if settled else None
        if since is not None and now - since >= SETTLE_S:
            hi, lo = inp.normal_flow_c, inp.flow_min_c
            if hi is None or hi - lo < MIN_RANGE_K:
                ended = _end(run, now, "flow_at_minimum", take=False)
                return ended, _out(ended, inp)
            until = run.until_ts if run.until_asked else now + AFTER_PREPARING_S
            run = replace(
                run, phase=STEPPING, phase_since_ts=now, hi_c=hi, lo_c=lo, test_c=_middle(hi, lo), stage=0,
                load_class=inp.load_class, until_ts=until,
            )
        elif _preparing_too_long(now - (run.phase_since_ts or now), rooms, inp, reached):
            ended = _end(run, now, "not_settled", take=False)
            return ended, _out(ended, inp)
        else:
            run = replace(run, settled_since_ts=since)
        return run, _out(run, inp)
    if run.phase == STEPPING:
        if now - (run.phase_since_ts or now) < STAGE_S:
            return run, _out(run, inp)
        failing = [r for r in rooms if not _held(r, inp)]
        if failing:
            worst = max(failing, key=lambda r: (_below(r, inp), r.key))
            run = replace(run, lo_c=run.test_c, failed=True, critical=worst.key)
        else:
            run = replace(run, hi_c=run.test_c)
        run = replace(run, stage=run.stage + 1, phase_since_ts=now)
        if run.stage >= STAGES or run.hi_c - run.lo_c < NARROW_ENOUGH_K:
            run = replace(run, phase=RECOVERING)
        else:
            run = replace(run, test_c=_middle(run.hi_c, run.lo_c))
        return run, _out(run, inp)
    # recovering: back at their targets, or out of time, the run is done
    back = all(_below(r, inp) <= SETTLE_K for r in rooms)
    if back or now - (run.phase_since_ts or now) >= RECOVER_MAX_S:
        result = _result(run, now)
        if result is None:
            # every stage held down to the minimum: what held is the limit, found by no room
            result = {
                "flow_c": run.hi_c, "critical": None, "outdoor_c": run.start_outdoor_c, "stages": run.stage, "ts": now,
                "class": run.load_class,
            }
        entry = {"ts": now, "reason": "done", "stages": run.stage, "result": result}
        ended = Run(reason="done", log=(*run.log, entry)[-LOG_KEPT:])
        return ended, Out(result=result)
    return run, _out(run, inp)


def _held(r: RoomResult, inp: Inputs) -> bool:
    """At or above its target it held, falling or not (a thermostat that shut); below, within HELD_BELOW_K and not
    falling faster than HELD_FALL_K_H."""
    below = _below(r, inp)
    if below <= 0.0:
        return True
    trend = r.trend_k_per_h
    return below <= HELD_BELOW_K and (trend is None or trend >= HELD_FALL_K_H)


def _within_limit(level: float) -> float:
    """Each part of a correction stays within ±CORRECTION_LIMIT_K, as `boiler_learning.apply` keeps it."""
    return round(min(max(level, -CORRECTION_LIMIT_K), CORRECTION_LIMIT_K), 3)


def apply_result(mem: BoilerMemory, result: dict, curve_c: float, cls: str, setter: str | None = None) -> BoilerMemory:
    """Take what the run found into the lines of a load class: the level of the critical room's line (or the one that
    set the flow, `setter`, where every stage held) to what held plus RESULT_RESERVE_K, on trial, with its holding point;
    every other line of the class no higher than it."""
    room = result.get("critical") or setter
    cls = result.get("class") or cls  # the lines of the class the stages measured in
    outdoor, now = result.get("outdoor_c"), result.get("ts")
    if room is None or outdoor is None or now is None:
        return mem
    cell = load.room_cell(cls, room)
    line = load.line_of(mem.lines, cell, mem.offset_k, mem.slope_k)
    held = round(result["flow_c"] - curve_c, 2)
    wanted = held + RESULT_RESERVE_K
    now_corr = correction(mem, outdoor, cell)
    band = load.outdoor_band(outdoor)
    level = _within_limit(line.level_k + (wanted - now_corr))
    holds = tuple(h for h in line.holds if h[0] != band)
    tried = replace(
        load.stepped(line, level, line.slope_k, round(wanted - now_corr, 3), now),
        trial=(None, line.level_k, line.slope_k), probe_trial=True,
        holds=(*holds, (band, outdoor, held, now)) if band is not None else line.holds,
    )
    lines = {**mem.lines, cell: tried}
    w = cold_weight(outdoor)
    for key, other in mem.lines.items():
        if key == cell or load.class_of(key) != cls:
            continue
        own = other.level_k + other.slope_k * w
        if own > wanted + 1e-9:
            lines[key] = replace(other, level_k=_within_limit(other.level_k - (own - wanted)))
    return replace(
        mem, lines=lines, last_adjust_reason="balancing_run",
        adjustments=(*mem.adjustments[-(ADJUSTMENTS_STORED - 1):], now),
        adjustment_steps=(*mem.adjustment_steps[-(ADJUSTMENTS_STORED - 1):], round(wanted - now_corr, 3)),
    )
