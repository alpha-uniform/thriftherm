"""Boiler controller: flow temperature and heating release via ebusd SetMode.

Pure logic, no Home Assistant import. Like the Midea controller it runs in
shadow mode (plan published and logged) or active mode (SetMode sent).

Principles
* SetMode is the only operational lever of the atmoTEC without a controller.
  It has to be repeated; without it the boiler returns to its front knob after
  9-16 minutes (measured). We resend every 2 minutes, so a lost telegram is
  harmless and a dead Home Assistant falls back to the knob.
* Hands off (nothing sent) when the boiler data is not trustworthy or the
  safety state is "fallback": the boiler then runs on its knob.
* Heating is released only when a room needs the boiler (advisor: boiler or
  both, or frost protection). Otherwise heating is blocked with disablehc, so
  the boiler stops keeping the circuit hot. Hot water is left to the boiler unless
  asked otherwise: both hot water temperatures are sent as "-" (no value) and tapping
  is never disabled. Only "Keep hot water ready" switched off or a hot water schedule
  set disablehwcload, which stops what the boiler heats without a tap open; an
  everyday cylinder temperature is sent as hwctempdesired; and a legionella run lifts
  both (engines/hot_water.py).
* Flow temperature = heating curve (two points, -10 °C and +15 °C outdoor)
  + what the room that needs the most asks for: its learned line, and while it
  calls the demand boost and its heat-up extra (`heat_up`); limited to the
  configured range and ramped up by at most 5 °C per 10 minutes, never more
  than one step above the flow last sent; a rise waits while the boiler runs its
  pump on or waits out its burner lockout after a heating run (S.5-S.8), at most
  30 minutes, except for frost and a quick heat-up.

The learning of the curve lives in `boiler_learning`, what is remembered in `boiler_memory`.
"""

from __future__ import annotations

from dataclasses import replace

from ..const import (
    BOILER_PLAN_BLOCK,
    BOILER_PLAN_DISABLED,
    BOILER_PLAN_HANDS_OFF,
    BOILER_PLAN_HEAT,
    BOILER_REPORTS_FAULT,
    BOILER_REPORTS_HEATING,
    BOILER_REPORTS_HEATING_AFTER,
    BOILER_REPORTS_HOT_WATER,
    CTRL_ACTIVE,
    CTRL_OFF,
    MODE_HEAT_PUMP_ONLY,
    MODE_OFF,
    SAFETY_FALLBACK,
    SOURCE_BOILER,
    SOURCE_BOTH,
)
from ..models import BoilerCommand, RoomResult
from . import boiler_learning as learning
from . import boiler_limit, flow_driver, heat_up, hot_water
from . import boiler_load as load
from .boiler_learning import BURNING_GAS_W
from .heat_call import CALL_CALLING
from .boiler_memory import BoilerInputs, BoilerMemory, cold_weight, correction, curve_flow
from .common import round_half
from .gas_split import HOT_WATER_SIGN_S

RESEND_INTERVAL_S = 120.0  # boiler falls back to its knob after 9-16 min without SetMode (measured)
MIN_STATE_S = 300.0  # no heat/block toggling faster than this (frost excepted)
RAMP_UP_K = 5.0
RAMP_WINDOW_S = 600.0
# A rise waits while the boiler runs its pump on or waits out its burner lockout after a heating run
# (S.5-S.8), but no longer than this: S.7 took 4.6 minutes (measured 2026-10-22) and d.02 allows a
# lockout of 20 minutes at most, so a status that says lockout for longer is stale.
LOCKOUT_HOLD_MAX_S = 1800.0
DEMAND_BOOST_K = 8.0  # added at 100 % room demand
# A quick heat-up asks for this much above its room's line, whatever its demand (asked in the forum 2026-12-01: with the
# curve's flow the room warmed no faster). It pauses all learning (coordinator) and judges no heat-up extra.
QUICK_HEAT_UP_K = 15.0

# Hot water on a combi boiler heats the primary exchanger, and the circuit sensors
# see it: return above flow, flow far above anything the heating curve asks for.
# ebusd does not reliably report the hot-water state (measured 2026-09-12: pump
# state stayed "off" through a shower), so it is recognised from the temperatures
# themselves and the circuit is given time to cool back before spread is trusted.
HOT_WATER_REVERSE_SPREAD_K = 1.0
HOT_WATER_ABOVE_FLOW_MAX_K = 2.0
# The hold-off is about the circuit's temperatures: `decide` counts no heating run in it, so no spread
# is collected and no run is reviewed (what such a review says by the rooms' progress waits with it).
# The cycling rule and the hours booked to a load class rest on the rooms alone and do not wait for it:
# they stop only with `learning_allowed`.
HOT_WATER_HOLDOFF_S = 3600.0
# ebusd polls flow and return only every few minutes, so the temperature rules above
# notice a shower late. Two signals are faster:
HOT_WATER_GAS_W = BURNING_GAS_W  # gas burning although space heating was blocked: only hot water is left
# A block counts only once it has been sent without a gap for this long. After an eBUS
# outage the boiler is back on its front knob and may fire for space heating while the
# first block is still on its way (measured 2026-09-19 00:59: adapter gone for 12 min,
# burner ran 20 s in S.4 and was taken for hot water).
BLOCK_IN_FORCE_S = 120.0
# A warm start's gas: the meter reports a burn's step a little after it, as with hot water.
WARM_START_GAS_S = HOT_WATER_SIGN_S
# After a warm start the exchanger stays hot while the circuit is cold (2026-10-16: flow 67 °C at
# 10:32, still 52 °C at 10:42, 46 °C at 10:50): the flow is no sign of hot water in that time.
WARM_START_COOL_S = 1200.0
HOT_WATER_ABOVE_SETPOINT_K = 15.0  # flow far above the heating flow we sent (burner overshoot stays below)
# ... measured against the flow sent before a drop for this long: the circuit is still as hot as before (review 27.11., #7:
# the balancing run lowered the flow by half its range at once)
HOT_WATER_DROP_S = 900.0
HOT_WATER_SHOWN_S = 600.0  # how long "hot water active" stays on after the last sign, given the polling lag
# With a status code the boiler says hot water itself for as long as it lasts, so there is no gap
# between signs to bridge: two minutes cover a status read that fails or comes late.
HOT_WATER_SHOWN_WITH_STATUS_S = 120.0
# A guess (gas under a block, temperatures) is taken back when the boiler's status code then says
# "after heating" (S.5-S.8): after hot water it shows S.15-S.17. Measured 2026-09-28 00:44: the block
# had been sent for two minutes, but ebusd, restarted after an address change, could not write yet;
# the boiler fired once more by its knob and went to S.7.
HOT_WATER_RETRACT_S = 300.0


def payload(flow: float, disable_hc: bool, disable_hwc_load: bool = False, hwc_temp: float | None = None) -> str:
    # hcmode;flowtempdesired;hwctempdesired;hwcflowtempdesired;disablehc;disablehwctapping;
    # disablehwcload;remoteControlHcPump;releaseBackup;releaseCooling
    # disablehwcload stops what the boiler heats without a tap open: the keep-warm of a combi
    # boiler (reported 2026-10-10: one burner start an hour all night) or the loading of a cylinder.
    # Hot water gets "-" (no value) unless an everyday cylinder temperature is set: tested
    # 13.09.2026, the boiler then takes the heating setpoint and hot water follows the knob.
    hwc = "-" if hwc_temp is None else f"{hwc_temp:.1f}"
    return f"auto;{flow:.1f};{hwc};-;{1 if disable_hc else 0};0;{1 if disable_hwc_load else 0};0;0;0"


def _gas_burns(gas_w: float | None) -> bool:
    return gas_w is not None and gas_w > HOT_WATER_GAS_W


def _in_overrun(reported_mode: str | None, gas_w: float | None) -> bool:
    """The boiler says it runs its pump on or waits out its burner lockout after a heating run, and no gas burns.

    With gas burning the code lags behind a new start; without a gas meter the code alone decides.
    """
    return reported_mode == BOILER_REPORTS_HEATING_AFTER and not _gas_burns(gas_w)


def hot_water_suspected(
    flow_c: float | None,
    return_c: float | None,
    flow_max_c: float,
    *,
    gas_w: float | None = None,
    heating_blocked: bool = False,
    heating_flow_c: float | None = None,
    reported_mode: str | None = None,
    status_known: bool = False,
    exchanger_kept_warm: bool = False,
    hot_water_sign: bool | None = None,
) -> bool:
    """True when the boiler can only be making hot water.

    `heating_blocked` and `heating_flow_c` describe what was really sent to the
    boiler (active control); in plan-only mode the knob rules and neither applies.
    The boiler's own status code, where it is known, outranks every guess. So does a hot water sensor
    (`hot_water_sign`), next to it: off, only gas burnt while the heating is blocked still says otherwise (issue #15).

    A flow above the configured maximum is only a sign while the heating is blocked. With a flow sent the
    burner overshoots above it like above any setpoint, so the overshoot rule decides (#7, 27.11.2026: 55 °C
    sent, the maximum 55 °C, every cycling run peaked at 57-60 °C and read as hot water). A boiler on its own knob
    (plan-only, hands off) heats as hot as the knob says: with the knob at 66 °C and a
    maximum of 60 °C every heating run read as hot water, its burns were left out and all
    its gas was counted as hot water (review 2026-10-13).
    """
    if reported_mode == BOILER_REPORTS_HOT_WATER:
        return True
    if reported_mode in (BOILER_REPORTS_HEATING, BOILER_REPORTS_FAULT):
        return False
    burning = _gas_burns(gas_w)
    if _in_overrun(reported_mode, gas_w):
        return False
    if hot_water_sign or (heating_blocked and burning):
        return True
    if hot_water_sign is False:
        return False
    if flow_c is None or exchanger_kept_warm:
        # after a warm start the exchanger stays hot for a quarter of an hour with the circuit cold
        return False
    # A hot flow is a sign of hot water being made, so not without a flame where a gas meter
    # tells: after a tap the exchanger stays hot with the pump standing. Seen 2026-10-13: a
    # shower ended at 03:00, the flow stood above 57 °C until 03:05 (maximum 55 °C), and hot
    # water was shown until 03:15.
    flame_possible = gas_w is None or burning
    # Only while the heating is blocked: on its own knob a boiler heats as hot as the knob says, with or without
    # a status code (#7, 26.11.2026: after each heating run on the knob, standby with the flow still hot read as hot
    # water), and above a sent flow it overshoots (#7, 27.11.2026)
    if flame_possible and flow_c > flow_max_c + HOT_WATER_ABOVE_FLOW_MAX_K and heating_blocked:
        return True
    if flame_possible and heating_flow_c is not None and flow_c > heating_flow_c + HOT_WATER_ABOVE_SETPOINT_K:
        return True
    if status_known:
        # Return above flow is also what the circuit shows after every heating run while the
        # pump keeps running (S.7): the exchanger cools first. With a status code at hand the
        # boiler says hot water itself, so this rule only stands in for boilers without one.
        return False
    return return_c is not None and return_c - flow_c > HOT_WATER_REVERSE_SPREAD_K


def _flow_measured_against(mem: BoilerMemory, now: float) -> float | None:
    """The flow sent, or the one before a drop within HOT_WATER_DROP_S if that was higher."""
    if mem.last_flow is None:
        return None
    if mem.flow_drop_from is not None and mem.flow_drop_ts is not None and now - mem.flow_drop_ts < HOT_WATER_DROP_S:
        return max(mem.last_flow, mem.flow_drop_from)
    return mem.last_flow


def _heating_after_all(inp: BoilerInputs, mem: BoilerMemory, now: float) -> bool:
    """A recent hot water guess that the boiler's status code now contradicts."""
    seen = mem.hot_water_seen_ts
    if not mem.hot_water_guessed or seen is None or now - seen > HOT_WATER_RETRACT_S:
        return False
    return inp.reported_mode == BOILER_REPORTS_HEATING or _in_overrun(inp.reported_mode, inp.gas_power_w)


def decide(inp: BoilerInputs, mem: BoilerMemory) -> tuple[BoilerCommand, BoilerMemory]:
    """Plan the boiler command, keeping hot-water episodes out of the learning."""
    now = inp.now_ts
    sent = inp.control_mode == CTRL_ACTIVE and mem.last_send_ts is not None
    block_in_force = (
        sent
        and mem.state == BOILER_PLAN_BLOCK
        and inp.boiler_available
        and mem.block_since_ts is not None
        and now - mem.block_since_ts >= BLOCK_IN_FORCE_S
    )
    hot_water_now = False
    # With the heating blocked for a while the boiler cannot heat the circuit: a burn it reports as
    # heating is its warm start, which keeps the hot water exchanger warm (seen 2026-10-16 10:31: one
    # minute at S.4, heating pump off, flow 21 -> 67 °C). It is no heating burn, and its gas is hot
    # water; the learning does not wait for it as after a tap, the circuit itself stayed cold.
    # The heating pump tells it apart from a boiler that heats on its own knob because the block
    # did not reach it: a warm start burns with the pump off (it runs only afterwards), heating with
    # it on. Without a pump sign nothing counts as a warm start.
    # A boiler for heating only has no hot water exchanger to keep warm (review 14.12.2026).
    makes_hot_water = inp.params.boiler_makes_hot_water
    warm_start = (
        makes_hot_water and block_in_force and inp.reported_mode == BOILER_REPORTS_HEATING and inp.heating_pump_on is False
    )
    if warm_start:
        mem = replace(mem, warm_start_ts=now)
    since_warm = None if mem.warm_start_ts is None else now - mem.warm_start_ts
    # its gas, also the meter's late step; only while the block stands, a heating run after it is heating
    warm = block_in_force and since_warm is not None and since_warm < WARM_START_GAS_S
    # Where the boiler makes no hot water the guesses are off; what its own status code says still counts
    # (review 14.12.2026: a cylinder taken for "hot water from elsewhere").
    if (makes_hot_water or inp.reported_mode == BOILER_REPORTS_HOT_WATER) and hot_water_suspected(
        inp.flow_c,
        inp.return_c,
        inp.params.boiler_flow_max,
        gas_w=inp.gas_power_w,
        heating_blocked=block_in_force,
        heating_flow_c=_flow_measured_against(mem, now) if sent and mem.state == BOILER_PLAN_HEAT else None,
        reported_mode=inp.reported_mode,
        status_known=inp.status_known,
        exchanger_kept_warm=block_in_force and since_warm is not None and since_warm < WARM_START_COOL_S,
        hot_water_sign=inp.hot_water_sign,
    ):
        # discard whatever this run had collected: those samples already carry the shower
        guessed = inp.reported_mode != BOILER_REPORTS_HOT_WATER and not inp.hot_water_sign
        before = (mem.hot_water_before_guess_ts if mem.hot_water_guessed else mem.hot_water_seen_ts) if guessed else None
        mem = learning.forget_run(mem)
        mem = replace(mem, hot_water_seen_ts=now, hot_water_guessed=guessed, hot_water_before_guess_ts=before)
        hot_water_now = True
    elif _heating_after_all(inp, mem, now) or (not makes_hot_water and mem.hot_water_guessed):
        # a guess from before the switch to heating only is taken back as well (review 14.12.2026)
        # the boiler says it heated: the guess was wrong, the hot water hold-off is taken back
        mem = replace(
            mem, hot_water_seen_ts=mem.hot_water_before_guess_ts, hot_water_guessed=False, hot_water_before_guess_ts=None
        )
    # One burner sign for everything, hot water never in it: the burn itself is counted (cycling,
    # burner share), and it is a heating run to learn from unless the circuit is still cooling
    # back from hot water.
    burning = learning.flame(inp) and not hot_water_now and not warm
    cooling_back = mem.hot_water_seen_ts is not None and now - mem.hot_water_seen_ts < HOT_WATER_HOLDOFF_S
    if hot_water_now:
        # the burn in progress was the start of this hot water: it is dropped, not kept as a short heating burn
        mem = learning.drop_burn_in_progress(mem)
    # Where the boiler does not say itself what it burns for, a tap in the hour after hot water is
    # likely more hot water that the temperatures missed: those burns are left out as well.
    told = inp.status_known or inp.hot_water_sign is not None
    counted = burning and (told or not cooling_back)
    mem = learning.track_burns(mem, counted, now, inp.day_start_ts, readable=inp.boiler_available)
    cmd, mem = _decide(inp, mem, burning and not cooling_back, burning)
    share, starts = learning.burner_share(mem, now)
    source = learning.burner_source(inp)
    cmd = replace(
        cmd, burner_share=share, burner_starts_last_hour=starts, starts_today=mem.starts_today, starts_source=source,
        burner_heating=counted,
        # read once a cycle (and ebusd as often as it polls), a burn shorter than a minute can fall between two readings;
        # a gas meter's flow lasts longer than the flame (14.11.2026: 95 starts by the meter, 75 by ebusd's flag)
        short_runs_may_be_missed=source != learning.BURNER_SOURCE_GAS,
    )
    shown_for = HOT_WATER_SHOWN_WITH_STATUS_S if told else HOT_WATER_SHOWN_S
    recent = mem.hot_water_seen_ts is not None and now - mem.hot_water_seen_ts < shown_for
    return replace(cmd, hot_water=recent, hot_water_seen_ts=mem.hot_water_seen_ts, warm_start=warm), mem


NO_CLASS = {"class_in_use": None, "class_candidate": None, "class_candidate_since_ts": None, "cell_rooms": (), "outvoted": ()}


def _boosts(mem: BoilerMemory, calling: list) -> dict[str, float]:
    """What each calling room asks for on top of its line: the demand boost and its heat-up extra; none for a room that
    may heat up slowly (plan Abgleich §6a), here as well, or the learning reckoned with boosts it never got."""
    return {
        r.key: QUICK_HEAT_UP_K if r.boost_active
        else 0.0 if r.slow_heat_up else DEMAND_BOOST_K * (r.demand or 0.0) + heat_up.extra_k(mem.heat_up, r)
        for r in calling
    }


def _needs(inp: BoilerInputs, mem: BoilerMemory, boosts: dict[str, float], cell: str | None) -> dict[str, float]:
    """What each room that wants heat needs added to the curve: its own line and, while it calls, its boosts.

    A room that may heat up slowly (plan Abgleich §6a) gets no boosts, and while other rooms want heat no more than the
    most of theirs: it heats longer instead of driving the flow for all (`_slow_capped`)."""
    base = correction(mem, inp.outdoor_c, cell)
    lines = {}
    for r in load.wanting_rooms(inp.rooms):
        lines[r.key] = base if cell is None else correction(mem, inp.outdoor_c, load.room_cell(load.class_of(cell), r.key))
    slow = _slow_rooms(inp)
    needs = {k: line + (0.0 if k in slow else boosts.get(k, 0.0)) for k, line in lines.items()}
    # held only to rooms that call: one the stall rule gave up on wants heat but calls for none (review 27.11.)
    calling = {r.key for r in load.calling_rooms(inp.rooms)}
    fast = [k for k in needs if k not in slow and k in calling]
    if fast:
        most = max(needs[k] for k in fast)
        needs = {k: min(n, most) if k in slow else n for k, n in needs.items()}
    return needs


def _slow_rooms(inp: BoilerInputs) -> set[str]:
    return {r.key for r in load.wanting_rooms(inp.rooms) if r.slow_heat_up and not r.boost_active}


def _slow_capped(inp: BoilerInputs, mem: BoilerMemory, boosts: dict[str, float], cell: str | None) -> tuple[str, ...]:
    """The rooms that may heat up slowly whose own line lies above what the other rooms ask for now."""
    slow = _slow_rooms(inp)
    if not slow or cell is None:
        return ()
    needs = _needs(inp, mem, boosts, cell)
    own = {k: correction(mem, inp.outdoor_c, load.room_cell(load.class_of(cell), k)) for k in slow if k in needs}
    return tuple(sorted(k for k, line in own.items() if line > needs[k] + 1e-9))


CAP_HOLD_S = load.LAG_MIN_CALL_S  # a cap counts this long after it ended: the trend still holds the capped time


def capped_rooms(
    rooms: tuple[RoomResult, ...], capped: tuple[str, ...], since: dict[str, float] | None = None, now_ts: float | None = None
) -> tuple[RoomResult, ...]:
    """The rooms with those held to the others' flow marked, now or within CAP_HOLD_S: their slow rise is no evidence
    about the flow (as for a valve open in part, boiler_load.valve_limited)."""
    held = set(capped)
    if since and now_ts is not None:
        held |= {k for k, ts in since.items() if now_ts - ts < CAP_HOLD_S}
    if not held and not any(r.flow_capped for r in rooms):
        return rooms
    return tuple(replace(r, flow_capped=r.key in held) for r in rooms)


def _need(inp: BoilerInputs, mem: BoilerMemory, boosts: dict[str, float], cell: str | None) -> tuple[float, str | None]:
    """What is added to the curve, and the room that asks for it.

    Each room that wants heat needs its own line; while it calls, its boosts come on top. The room
    that needs the most sets the flow, the others' valves take less. Without a room asking, the line
    in use (`cell`) holds.
    """
    best, set_by = correction(mem, inp.outdoor_c, cell), load.room_of(cell)
    needs = _needs(inp, mem, boosts, cell)
    calling = {r.key for r in load.calling_rooms(inp.rooms)}
    slow = _slow_rooms(inp)
    slow = slow if any(k not in slow and k in calling for k in needs) else set()  # no other room calls: as any room
    for room, need in needs.items():
        if room not in slow and need > best + 1e-9:
            best, set_by = need, room
    return best, set_by


THROTTLE_BELOW_K = 0.5  # a room this far below its target gets its valve fully open, whatever the flow
THROTTLE_SLOW_AFTER_S = 900.0  # ... as does one calling this long and rising more slowly than a call is to (LAG_RATE_K_H)


def _throttle_rooms(
    calling: list, set_by: str | None, needs: dict[str, float], need: float
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The calling rooms whose valves may open in part (engines/valve_plan.flow_share): another room sets the flow, they
    need less, and they get there; and those of them that fell behind. Fully open stays the room that sets the flow and
    every room that falls behind: half a degree below its target, calling for a quarter of an hour and hardly rising,
    behind the pace its heat-up is planned with; as does one in a quick heat-up or drying, or with a valve that cannot
    open. The quarter of an hour lies well before the curve takes a room for one that does not get there
    (LAG_MIN_CALL_S): a throttled valve is open again by then."""
    may, behind = [], []
    for r in calling:
        if r.key == set_by or r.key not in needs or needs[r.key] >= need - 1e-9:
            continue
        if r.boiler_call != CALL_CALLING or r.boost_active or r.drying.active or r.valve_unable is not None:
            continue
        if r.thermostat_heating is False:
            continue
        slow = r.trend_k_per_h is not None and r.trend_k_per_h < load.LAG_RATE_K_H
        fell_behind = (
            round(r.target - r.temperature, 2) >= THROTTLE_BELOW_K
            or (slow and r.calling_s is not None and r.calling_s >= THROTTLE_SLOW_AFTER_S)
            or ((r.heating_up or r.preheat_for_ts is not None) and not load.on_heat_up_plan(r))
        )
        (behind if fell_behind else may).append(r.key)
    return tuple(sorted(may)), tuple(sorted(behind))


def _book_operation(inp: BoilerInputs, mem: BoilerMemory, cell: str | None) -> BoilerMemory:
    """Book the time since the last cycle to the lines in use, with whether a called room lags."""
    now = inp.now_ts
    gap = 0.0 if mem.lines_seen_ts is None else now - mem.lines_seen_ts
    if not inp.learning_allowed or not 0.0 < gap <= load.MAX_GAP_S:
        return replace(mem, lines_seen_ts=now if inp.learning_allowed else None)
    given_time = learning.given_time(mem, now)
    behind = {r.key for r in load.lagging_rooms(inp.rooms, load.lag_deficit_k(inp.params.call_on_k))} if given_time else set()
    hours = gap / 3600.0
    # Each room that wants heat books the time to its own line, with whether it got there. While no room has called
    # since the release there is no line to book to.
    lines = mem.lines
    for r in load.wanting_rooms(inp.rooms) if cell is not None else ():
        if load.valve_limited(r):
            continue  # behind a valve open in part its hours say nothing about its line, either way
        own = load.room_cell(load.class_of(cell), r.key)
        lines = load.observe(lines, own, hours, r.key in behind, mem.offset_k, mem.slope_k)
    return replace(mem, lines=lines, lines_seen_ts=now)


def _day(inp: BoilerInputs) -> float:
    """The day a cycle is booked to: local midnight where the coordinator hands it over, else the UTC day."""
    if inp.day_start_ts is not None:
        return inp.day_start_ts
    return inp.now_ts - inp.now_ts % flow_driver.DAY_S


def _book_driver(inp: BoilerInputs, mem: BoilerMemory, set_by: str | None, lines: dict[str, float]) -> BoilerMemory:
    """Book the time since the last cycle to the room that set the flow, with how far its line lay above the others'
    (engines/flow_driver.py); its valve counts as fully open where the valves show an opening limit of 100 %."""
    now = inp.now_ts
    gap = 0.0 if mem.drivers_ts is None else now - mem.drivers_ts
    if not 0.0 < gap <= load.MAX_GAP_S:
        return replace(mem, drivers_ts=now)
    room = next((r for r in inp.rooms if r.key == set_by), None)
    opening = None if room is None else room.valve_opening_pct
    full = None if opening is None or room.boiler_call != CALL_CALLING else opening >= 99.0
    drivers = flow_driver.book(mem.drivers, _day(inp), gap / 3600.0, set_by, lines, full)
    return replace(mem, drivers=drivers, drivers_ts=now)


def _decide(inp: BoilerInputs, mem: BoilerMemory, heating_run: bool, burning: bool) -> tuple[BoilerCommand, BoilerMemory]:
    # the rooms held to the others' flow in the last cycle: their rise says nothing about their line (plan Abgleich §6a)
    inp = replace(inp, rooms=capped_rooms(inp.rooms, mem.slow_capped, mem.slow_capped_ts, inp.now_ts))
    # a room that may heat up slowly has no heat-up of its own: no extra, and no pause of the learning for it
    paced = tuple(r for r in inp.rooms if not r.slow_heat_up)
    p = inp.params
    now = inp.now_ts
    at_limit = False  # the boiler at its own limit (engines/boiler_limit.py), judged below once the plan is known
    # the calls that ended, judged by the class, the rooms and the plan of the cycle before, in which they still ran
    mem = learning.count_calls(inp, mem)
    # only rooms that call count: one hanging below target (stalled), at the end of its comfort
    # period or merely heating along does not ask the boiler for anything
    heating_rooms = load.calling_rooms(inp.rooms)
    able = len(load.able_rooms(inp.rooms))  # rooms whose radiator could take heat now: the total they are measured against
    share = p.boiler_spread_min_room_share
    seen = load.load_class(len(heating_rooms), able, share)
    in_use, candidate, candidate_since = load.settled_class(
        mem.class_in_use, mem.class_candidate, mem.class_candidate_since_ts, seen, now
    )
    mem = replace(mem, class_in_use=in_use, class_candidate=candidate, class_candidate_since_ts=candidate_since)
    cold = cold_weight(inp.outdoor_c)
    # The line that is used and learned: within the load class each room has a line of its own, and
    # of the rooms that call the one that needs the most sets the flow. None: no room has called since the release,
    # and the common correction holds.
    cell = in_use
    if cell is not None:
        wanting = load.wanting_rooms(inp.rooms)
        if heating_rooms and wanting:
            # a room that may heat up slowly sets no line while another room wants heat (plan Abgleich §6a)
            fast = [r for r in wanting if not r.slow_heat_up] or wanting
            mem = replace(mem, cell_rooms=tuple(sorted(r.key for r in fast)))
        cell = load.deciding_cell(mem.lines, cell, mem.cell_rooms, mem.offset_k, mem.slope_k, cold)

    def command(plan: str, send: bool, text: str | None, flow: float | None, disable: bool, reason: str, *, curve=None, blockers=(), waiting=None, next_flow=None) -> BoilerCommand:
        # what is shown is the line in use: that of the room that sets the flow, or the common correction
        if flow_cell:
            shown = load.line_of(mem.lines, flow_cell, mem.offset_k, mem.slope_k)
        else:
            shown = load.LoadLine(mem.offset_k, mem.slope_k)
        return BoilerCommand(
            plan=plan,
            send=send,
            payload=text,
            flow_setpoint=flow,
            disable_hc=disable,
            reason=reason,
            curve_flow=curve,
            next_flow=next_flow,
            offset_k=round(correction(mem, inp.outdoor_c, flow_cell), 2),
            offset_level_k=round(shown.level_k, 2),
            offset_slope_k=round(shown.slope_k, 2),
            blockers=tuple(blockers),
            waiting=waiting,
            spread_k=None if mem.spread_ema is None else round(mem.spread_ema, 1),
            learning_phase=learning.shown_phase(taught, mem, heating_run),
            adjustments_last_day=learning.adjustments_last_day(mem, now),
            moved_last_day_k=round(learning.moved_last_day(mem, now), 2),
            limit_comp_k=mem.comp_k,
            limit_learned=boiler_limit.summary(mem.comp_lines),
            flow_mean_c=mem.flow_mean_c,
            last_adjust_reason=mem.last_adjust_reason,
            held_back=learning.held_back(inp, mem, flow_cell, asked, limited=at_limit),
            calling_rooms=len(heating_rooms),
            rooms_total=able,
            spread_rule=load.spread_rule(len(heating_rooms), able, share) if plan == BOILER_PLAN_HEAT else None,
            load_class=in_use,
            flow_set_by=set_by,
            room_flows=room_flows,
            flow_for_rooms=flow_for_rooms,
            throttle_rooms=throttle_rooms,
            throttle_behind=throttle_behind,
            curve_by_load=load.summary(mem.lines, cold, mem.offset_k, mem.slope_k),
            flow_driver=flow_driver.shown(mem.drivers, _day(inp)),
            flow_driver_clear=flow_driver.clear_case(mem.drivers, _day(inp)),
            slow_capped=slow_capped,
            heat_up_k=(
                {room: round(s.extra_k, 1) for room, s in mem.heat_up.items() if s.extra_k > 0.0} or None
                if p.boiler_heat_up_rate_k_h > 0.0
                else None
            ),
            heating_up=heating_up,
            hot_water_plan=hot_water_plan,
            legionella_chosen=inp.hot_water_ours and p.boiler_legionella_day != "off",
            legionella_last_run_ts=mem.hot_water.last_start_ts,
            legionella_last_peak_c=mem.hot_water.last_peak_c,
            legionella_last_result=mem.hot_water.last_result,
        )

    # what the learning is given: while a room heats up on an extra, the flow is not the curve's
    taught = inp
    # shown only while the boiler heats: the room that sets the flow, and the rooms heating up on an extra
    set_by: str | None = None
    heating_up: tuple[str, ...] = ()
    asked: float | None = None  # the flow the rooms ask for, before the limits
    # what each room would ask for itself, what they measure it against, and who may take less (0.8.2)
    room_flows: dict[str, float] | None = None
    flow_for_rooms: float | None = None
    throttle_rooms: tuple[str, ...] = ()
    throttle_behind: tuple[str, ...] = ()
    slow_capped: tuple[str, ...] = ()
    flow_cell = cell  # the line of the room that sets the flow: the one the learning moves
    hot_water_plan: str | None = None

    def not_ours(mem: BoilerMemory) -> BoilerMemory:
        # a heat-up's rise in this time says nothing about the flow: it is measured afresh
        return replace(mem, heat_up=heat_up.follow(mem.heat_up, paced, p.boiler_heat_up_rate_k_h, now, False, False))

    if inp.control_mode == CTRL_OFF:
        # Nothing is sent, so the boiler goes back to its knob as after an outage: a block sent once the
        # control is active again counts from then on, not from the block before the switch-off; so does a lockout.
        mem = replace(mem, block_since_ts=None, lockout_since_ts=None)
        return command(BOILER_PLAN_DISABLED, False, None, None, False, "control_off"), not_ours(mem)

    mem = learning.follow_heating_run(mem, heating_run, now)
    blockers: list[str] = []
    if not inp.boiler_available:
        blockers.append("boiler_data_unavailable")
    if inp.safety_state == SAFETY_FALLBACK:
        blockers.append("safety_fallback")
    if inp.room_data_pending:
        blockers.append("waiting_for_room_data")
    if blockers:
        # send nothing: the boiler returns to its front knob after ~10 min
        cmd = command(BOILER_PLAN_HANDS_OFF, False, None, None, False, "hands_off", blockers=blockers)
        # a lockout seen before the gap is no measure of one after it (review 2026-10-22)
        mem = not_ours(replace(mem, block_since_ts=None, lockout_since_ts=None, **NO_CLASS))
        if blockers != ["waiting_for_room_data"]:
            return cmd, replace(mem, state=None, state_since_ts=None)
        # Waiting for the rooms right after a start is no outage: the boiler still does what was sent
        # before the restart. The plan in force and its age are kept, or the one cycle of waiting wipes
        # what was stored for exactly this and the boiler goes from block to heat inside the minimum
        # state time (review 2026-10-13; a room sensor came back 38 s after a restart on 2026-09-18).
        return cmd, mem

    frost = bool(inp.frost_rooms)
    # In heat pump only mode the user asked for no gas: only frost releases the boiler. The advice reaches
    # it as "boiler" there too while the unit is held by hand, waits or cannot deliver (advisor.boiler_source).
    comfort = inp.op_mode not in (MODE_OFF, MODE_HEAT_PUMP_ONLY) and inp.advice_source in (SOURCE_BOILER, SOURCE_BOTH)
    forced = inp.forced_flow_c is not None and inp.op_mode != MODE_OFF
    need = frost or comfort or forced
    reason = "frost_protection" if frost and inp.advice_source not in (SOURCE_BOILER, SOURCE_BOTH) else ("room_demand" if need else "no_room_needs_boiler")
    if inp.op_mode == MODE_OFF and not frost:
        reason = "summer_mode"

    waiting = None
    # the state held against toggling is the plan itself: heat or block
    wanted_state = BOILER_PLAN_HEAT if need else BOILER_PLAN_BLOCK
    if inp.no_new_release and need and mem.state != BOILER_PLAN_HEAT and not frost:
        # Only no new release (issue #5): a release in force stays, a block cannot stop what is under way.
        wanted_state, waiting, reason = BOILER_PLAN_BLOCK, "boiler_fault_hold", "boiler_fault_hold"
    if mem.state is not None and wanted_state != mem.state and not frost:
        if mem.state_since_ts is not None and now - mem.state_since_ts < MIN_STATE_S:
            wanted_state, waiting = mem.state, "min_state_time"
    if wanted_state != mem.state:
        mem = replace(mem, state=wanted_state, state_since_ts=now, last_review_ts=None, samples=0)
    # the boiler's own limit (engines/boiler_limit.py): the flow measured, averaged while it heats; blocked, what was
    # sent above the curve comes down a step at a time
    if wanted_state == BOILER_PLAN_HEAT and inp.control_mode == CTRL_ACTIVE:
        mean, mean_ts = boiler_limit.follow_mean(mem.flow_mean_c, mem.flow_mean_ts, inp.flow_c, now)
        mem = replace(mem, flow_mean_c=mean, flow_mean_ts=mean_ts)
    else:
        mem = replace(mem, flow_mean_c=None, flow_mean_ts=None)
    if wanted_state != BOILER_PLAN_HEAT:
        mem = boiler_limit.end(mem, now)  # the phase goes to what was learned, nothing more is sent
    at_limit = inp.control_mode == CTRL_ACTIVE and boiler_limit.limited(mem, now)

    # the curve as it is: the limits apply to the flow that is sent, not to a part of it
    curve = round(curve_flow(inp.outdoor_c, p, limited=False), 1)
    judging = inp.control_mode == CTRL_ACTIVE and wanted_state == BOILER_PLAN_HEAT and not frost
    # The heat-up's own rule: the rooms' rise, judged on any heating burn. The hour after hot water
    # holds back the spread, not this (see HOT_WATER_HOLDOFF_S).
    mem = replace(
        # a quick heat-up raises the flow for all: no room's rise in it says anything about its own extra
        mem, heat_up=heat_up.follow(
            mem.heat_up, paced, p.boiler_heat_up_rate_k_h, now, burning,
            judging and not any(r.boost_active for r in paced), mem.flow_held,
        )
    )
    if wanted_state == BOILER_PLAN_HEAT:
        heating_up = tuple(heat_up.in_force(mem.heat_up, paced))
        if heating_up or any(r.short_preheat for r in load.wanting_rooms(inp.rooms)):
            # a boiler cycling on the higher flow would teach the curve to go down, and a room cold at the start of
            # its block by choice, or brisk in it, says nothing about the flow in either direction (issue #6)
            taught = replace(inp, learning_allowed=False)
        boosts = _boosts(mem, heating_rooms)
        # The learning moves the line of the room that sets the flow: a step on another's would not
        # move the flow at all (review 2026-10-14: three steps up left it where it was for two hours).
        _, set_by = _need(inp, mem, boosts, cell)
        if cell is not None and set_by is not None:
            flow_cell = load.room_cell(load.class_of(cell), set_by)
        mem = _book_operation(taught, mem, cell)
        mem = learning.learn(taught, mem, heating_rooms, heating_run, flow_cell, boosts, limited=at_limit)
        if cell is not None:
            cell = load.deciding_cell(mem.lines, load.class_of(cell), mem.cell_rooms, mem.offset_k, mem.slope_k, cold)
        need, set_by = _need(inp, mem, boosts, cell)
        if cell is not None and set_by is not None:
            flow_cell = load.room_cell(load.class_of(cell), set_by)
        others = {r.key for r in heating_rooms if r.key != set_by}
        if others - set(mem.outvoted):
            mem = replace(mem, outvoted=tuple(sorted({*mem.outvoted, *others})))
        # at its own limit, more is sent than the curve asks while a room is short of its plan, beginning with what
        # the rooms rose reliably with before (engines/boiler_limit.py)
        mem = boiler_limit.begin(
            mem, boiler_limit.key(flow_cell, inp.outdoor_c), now, start_learned=comfort, outdoor_c=inp.outdoor_c
        )
        most = boiler_limit.most_c(p)
        lag_k = load.lag_deficit_k(p.call_on_k)
        short, ample = boiler_limit.verdict(inp.rooms, lag_k)
        # A flow that is not the curve's teaches the limit nothing: the balancing run's, and the one raised for a quick
        # heat-up, also for the rooms judged beside the one heated up (audit 2026-12: 6 K went down to 1 in three hours
        # and a phase was recorded, with the flow at its cap throughout).
        quick = any(r.boost_active for r in heating_rooms)
        curve_flow_sent = inp.forced_flow_c is None and not quick
        if inp.control_mode == CTRL_ACTIVE:
            judged = bool(boiler_limit.judged_rooms(inp.rooms, lag_k))
            if curve_flow_sent:
                mem = boiler_limit.observe(mem, at_limit, short, ample, now, judged=judged)
        if curve_flow_sent:
            mem = boiler_limit.compensate(mem, at_limit, short, ample, now, most - (curve + need + mem.comp_k))
        flow = asked = curve + need + min(mem.comp_k, max(most - (curve + need), 0.0))
        if inp.forced_flow_c is not None:
            flow = inp.forced_flow_c  # the balancing run tests this flow, nothing on top (plan Abgleich §6)
        if frost:
            flow = max(flow, 40.0)
        # more would not reach the radiators: at the maximum, or swallowed by the minimum
        held = not p.boiler_flow_min <= curve + need < p.boiler_flow_max
        flow = round_half(min(max(flow, p.boiler_flow_min), p.boiler_flow_max))
        # Seen 2026-10-22: a rise sent while the boiler ran its pump on (S.7) or waited out its burner
        # lockout (S.8) lit the burner early (06:38: 4 K more, a pause of 4.8 instead of 12 minutes), and
        # every such cut is one start more. So it waits until the boiler leaves those states, though not
        # for frost or a quick heat-up the user asked for. To the ramp below the held flow is a steady
        # one: the window of the rise starts when the rise is sent, or 8 K clicked in the lockout would go
        # out at once after it. Nor is it a flow held for the heat-up: it waits one lockout at most, and a
        # heat-up whose every review saw one would never be given more.
        in_overrun = _in_overrun(inp.reported_mode, inp.gas_power_w)
        lockout_since = (now if mem.lockout_since_ts is None else mem.lockout_since_ts) if in_overrun else None
        mem = replace(mem, lockout_since_ts=lockout_since)
        holding = lockout_since is not None and now - lockout_since < LOCKOUT_HOLD_MAX_S and not (frost or quick)
        # The flow sent last, but no lower than the minimum: one raised in the options since would otherwise be
        # undercut for a few ramp windows, 35 °C sent with a minimum of 45 (review 2026-11-08).
        last_flow = None if mem.last_flow is None else max(mem.last_flow, p.boiler_flow_min)
        if holding and last_flow is not None and flow > last_flow:
            flow = last_flow
            waiting = waiting or "lockout_hold"
        if frost:
            # frost protection goes straight to its floor; a ramp would only delay it
            mem = replace(mem, ramp_from=None, ramp_since_ts=None)
        elif last_flow is not None and flow > last_flow:
            # at most RAMP_UP_K per window, counted from where the rise began: the window
            # must not restart with every cycle, or 5 K per 10 min becomes 5 K per minute
            base = max(mem.ramp_from, p.boiler_flow_min) if mem.ramp_from is not None else last_flow
            since = mem.ramp_since_ts if mem.ramp_since_ts is not None else now
            since = min(since, now)  # a clock set back: a start in the future counted windows below zero (audit 2026-12)
            limit = base + RAMP_UP_K * (1 + int((now - since) // RAMP_WINDOW_S))
            if limit > last_flow + RAMP_UP_K:
                # Windows passed while nothing was sent (hands-off, control off, Home Assistant down): they would
                # let the whole rise out at once, 35 -> 60 °C in one cycle after three hours of hands-off (review
                # 2026-10-22), or one step a cycle if only capped. The rise starts a window of its own instead.
                base, since, limit = last_flow, now, last_flow + RAMP_UP_K
            if flow > limit:
                flow = limit
                waiting = waiting or "ramp_limit"
                held = True
            mem = replace(mem, ramp_from=base, ramp_since_ts=since)
        elif (
            mem.ramp_from is None
            or flow <= mem.ramp_from
            or (mem.ramp_since_ts is not None and now - mem.ramp_since_ts >= RAMP_WINDOW_S)
        ):
            # A dip within the first window keeps the rise where it began. Measured 2026-10-02:
            # the bathroom target was clicked up and down for 25 s, every dip restarted the ramp,
            # and the flow went from 45 to 53 °C in 21 seconds.
            mem = replace(mem, ramp_from=None, ramp_since_ts=None)
        # whatever the hold and the ramp made of it: nothing outside the limits of the options goes to the boiler
        flow = min(max(flow, p.boiler_flow_min), p.boiler_flow_max)
        disable = False
        needs = _needs(inp, mem, boosts, cell)
        room_flows = {room: round(curve + n, 1) for room, n in needs.items()}
        slow_capped = _slow_capped(inp, mem, boosts, cell)
        mem = _book_driver(inp, mem, set_by, {k: n - boosts.get(k, 0.0) for k, n in needs.items()})
        # what is sent on top for the boiler's own limit is no heat the radiators get more of: it cycles, its mean flow
        # is no higher. Held back by the ramp or the maximum, the flow sent is what there is.
        flow_for_rooms = min(flow, max(round_half(curve + need), p.boiler_flow_min))
        if not frost and not inp.free_valves:
            throttle_rooms, throttle_behind = _throttle_rooms(heating_rooms, set_by, needs, need)
    else:
        flow = p.boiler_flow_min
        disable = True
        held = False
        # blocked time is no operation of any class, and none is in use
        mem = replace(mem, lines_seen_ts=None, drivers_ts=None, **NO_CLASS)
        # the next heating run ramps from its own start, not from a rise that ended with this block, and
        # counts a lockout it begins in from its first cycle
        mem = replace(mem, ramp_from=None, ramp_since_ts=None, lockout_since_ts=None)

    recent_caps = {k: ts for k, ts in mem.slow_capped_ts.items() if now - ts < CAP_HOLD_S}
    mem = replace(mem, slow_capped=slow_capped, slow_capped_ts={**recent_caps, **dict.fromkeys(slow_capped, now)})
    if mem.last_flow is not None and flow < mem.last_flow:
        # a drop: the hot water rule measures against the flow before it for a while (`_flow_measured_against`)
        mem = replace(mem, flow_drop_from=_flow_measured_against(mem, now), flow_drop_ts=now)
    if mem.last_flow is None or flow != mem.last_flow:
        mem = replace(mem, last_flow=flow)
    mem = replace(mem, flow_held=not disable and held)
    disable_load, hwc_temp = not p.boiler_hot_water_standby, None
    if inp.hot_water_ours:
        active = inp.control_mode == CTRL_ACTIVE
        chosen = f"{p.boiler_legionella_day} {p.boiler_legionella_time}"
        mem = replace(
            mem, hot_water=hot_water.step(mem.hot_water, now, inp.hot_water_due_ts, active, inp.cylinder_c, chosen)
        )
        # observing, a run under way is frozen and nothing of it is planned
        disable_load, hwc_temp, hot_water_plan = hot_water.plan(
            active and hot_water.running(mem.hot_water), inp.hot_water_schedule_on, p.boiler_hot_water_standby,
            p.boiler_hot_water_temp, has_schedule=p.boiler_hot_water_schedule,
        )
    else:
        mem = replace(mem, hot_water=hot_water.HotWaterMemory())
    text = payload(flow, disable, disable_load, hwc_temp)
    due = text != mem.last_payload or mem.last_send_ts is None or now - mem.last_send_ts >= RESEND_INTERVAL_S
    if due:
        mem = replace(mem, last_send_ts=now, last_payload=text)
    if not disable or inp.control_mode != CTRL_ACTIVE:
        mem = replace(mem, block_since_ts=None)
    elif mem.block_since_ts is None:
        mem = replace(mem, block_since_ts=now)
    # blocked, nothing is sent: the sensor shows the flow the next run begins with, from the common line (mail 30.11.2026)
    next_flow = (
        round_half(min(max(curve + correction(mem, inp.outdoor_c, None), p.boiler_flow_min), p.boiler_flow_max))
        if disable
        else None
    )
    return command(
        wanted_state, due, text, None if disable else flow, disable, reason, curve=curve, waiting=waiting, next_flow=next_flow
    ), mem
