"""Room engine: target temperature, deviation, demand, trend, window logic,
overrides, away mode with return preheat, bathroom drying mode.

Target precedence (highest first):
    manual override → mode off (frost) → mode away (with preheat / humidity
    guard) → schedule (with preheat so the comfort temperature is reached when
    the comfort window starts). "Quick heat-up" raises the result to at least
    the comfort temperature. The bathroom drying mode raises the target and lets
    the Midea keep heating while the window is open; it only runs when the
    Midea can heat, otherwise the radiator follows the normal window logic.
    While the Midea cools, the rooms it serves stay at setback at most and take
    no heat at all.
"""

from __future__ import annotations

from dataclasses import replace
from statistics import median

from datetime import date, datetime, time, timedelta

from ..const import MODE_AWAY, MODE_OFF
from ..models import (
    ROOM_OFF_UNTIL_TS,
    DryingState,
    Parameters,
    RoomConfig,
    RoomResult,
    RoomState,
    ScheduleState,
    TimeWindow,
)
from . import psychrometrics as psy
from .heat_call import COMFORT_END_GUARD_S
from .safety import FROST_HYSTERESIS_K
from .schedule_week import level_at, next_block_start

_LAST_MINUTE = time(23, 59)  # how the form says "to the end of the day" (models.TimeWindow)
WINDOW_OPEN_STATES = ("on", "open", "true")
WINDOW_CLOSED_STATES = ("off", "closed", "false")

DRYING_BASELINE_WINDOW_S = 3 * 3600.0
DRYING_RH_TRIGGER_PCT = 70.0
DRYING_RH_RISE_WINDOW_S = 20 * 60.0
DRYING_END_DEWPOINT_MARGIN_K = 4.0
DRYING_END_ABS_MARGIN_G_M3 = 1.0
# The humidity climbs for as long as the shower runs. Drying means the strongest fan and more
# heat: after the shower, not on wet skin. So the load only gives notice, and the drying starts
# once the climb is over: no new highest value for three minutes, or after twenty at the latest.
DRYING_AFTER_PEAK_S = 180.0
DRYING_PEAK_STEP_G_M3 = 0.2  # less than this above the highest value is no climb, the sensors flicker
DRYING_WAIT_MAX_S = 20 * 60.0
SCHEDULE_PREHEAT_HORIZON_S = 12 * 3600.0
# The heat pump preheats at its least speed, about half a degree an hour: from 5 degrees below, ten hours
# ahead. It starts at most four hours ahead, and the boiler adds the peak once a preheat runs late
# (heat_pump_control.behind). In the simulation of 2026-10-20 to 30 that missed no comfort minute.
# The same where no boiler adds that peak (the option "heat pump runs higher", the mode "heat pump only", no central
# heat source), and with "warm up slower", where it helps only half a degree short (2026-10-30: since then the boiler
# helps there too, at that floor or for a preheat projected that far short). Planned up to 12 hours ahead there,
# the simulation of 2026-10-30 preheated from 23:00 for 05:15 with a setback of 19: the rooms stood at 20.2-20.4
# at its least speed all night, never got to 21, and the setback was gone. Four hours cost 0.07-0.30 EUR a day
# less, at a few more minutes below target.
PREHEAT_LEAD_MAX_S = 4 * 3600.0
# A heat-up is never planned slower than this (review 2026-11-18): the bathroom learned 0.1 K/h at a cycling boiler,
# and planned with that, every rise from 0.1 an hour was on plan while it heated up, so the curve never learned. The
# rate below which a holding room lags (boiler_load.LAG_RATE_K_H).
PLAN_RATE_MIN_K_H = 0.2
# With the boiler as well (17.11.): the bathroom learned 0.1 K/h from a night it stood still at a cycling boiler, and
# would have preheated ten hours for one degree. A longer preheat brings a cycling boiler no more heat, it costs gas.
# A longest preheat the room is given counts beyond it with the boiler; with the heat pump never more than this.
PREHEAT_LEAD_MAX_HEAT_PUMP_S = PREHEAT_LEAD_MAX_S
TREND_WINDOW_S = 5400.0  # trend_k_per_h
# A preheat's pace needs readings over this long since it began: half an hour less a few samples, when
# heat_pump_control.behind first judges it.
PACE_MIN_SPAN_S = 1500.0
# A valve that is silent takes no commands either: its room must not call the boiler (GUIDE, "Silent thermostats").
# Silent is a valve that did not answer a setpoint sent to it, or one its integration calls
# unavailable. Time without a report alone says little: Zigbee2MQTT and ZHA leave no trace in Home
# Assistant while a valve reports what it had. One hour took healthy valves for lost (2026-10-10),
# two and a half hours did so 18 times in a week in all five rooms, 8 minutes to 2.2 hours beyond
# it (2026-11-01 to 11-08), and kept the bathroom from heating for 7.9 hours. Only a much longer
# silence counts by itself.
THERMOSTAT_SILENT_S = 6 * 3600.0
# A setpoint not answered in this time, with nothing heard from the valve since it was sent: Better
# Thermostat or the valve answers within seconds, retries go out every five minutes.
THERMOSTAT_UNANSWERED_S = 1800.0
# Every entity of the valve unavailable or unknown for this long: a broker reconnect takes 45 s, a
# restart of Zigbee2MQTT a few minutes, and a valve that dropped out keeps its last setpoint meanwhile.
THERMOSTAT_GONE_S = 1800.0


def parse_schedule(text: str | None) -> tuple[TimeWindow, ...]:
    """Parse '05:15-07:30,17:30-22:00' into time windows. Empty -> no windows."""
    if not text or not text.strip():
        return ()
    windows: list[TimeWindow] = []
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            start_s, end_s = part.split("-")
            sh, sm = (int(v) for v in start_s.strip().split(":"))
            eh, em = (int(v) for v in end_s.strip().split(":"))
            windows.append(TimeWindow(time(sh, sm), time(eh, em)))
        except (ValueError, TypeError) as err:
            raise ValueError(f"invalid schedule segment '{part}'") from err
    return tuple(windows)


def scheduled_target(cfg: RoomConfig, at: datetime, schedule: ScheduleState | None = None) -> tuple[float, str]:
    """Target from the schedule helper if one is assigned, else from the comfort windows."""
    if schedule is not None:
        if schedule.active:
            return (schedule.temperature if schedule.temperature is not None else cfg.comfort_temp), "schedule_comfort"
        return cfg.setback_temp, "schedule_setback"
    if _window_at(cfg, at) is not None:
        return cfg.comfort_temp, "schedule_comfort"
    return cfg.setback_temp, "schedule_setback"


def _windows_on(cfg: RoomConfig, day: date) -> tuple[TimeWindow, ...]:
    return cfg.schedule_weekend if day.weekday() >= 5 else cfg.schedule_weekday


def _window_at(cfg: RoomConfig, at: datetime) -> tuple[TimeWindow, date] | None:
    """The comfort window running at `at` and the day it began on, None outside of one.

    The hours after midnight of a window across midnight belong to the day it began on:
    Friday's "22:00-02:00" still runs on Saturday at 00:30, whatever the weekend's windows say,
    and Sunday's windows decide over Monday at 00:30.
    """
    clock = at.time()
    for w in _windows_on(cfg, at.date()):
        if (clock >= w.start) if w.across_midnight else w.contains(clock):
            return w, at.date()
    yesterday = at.date() - timedelta(days=1)
    for w in _windows_on(cfg, yesterday):
        if w.across_midnight and clock < w.end:
            return w, yesterday
    return None


def next_comfort_start(cfg: RoomConfig, now: datetime, schedule: ScheduleState | None = None) -> datetime | None:
    """Start of the next comfort block (schedule helper) or comfort window.

    A window begins on its own day only: the hours after midnight of a window across midnight
    are no start, they continue the evening before (see `_window_at`).
    """
    if schedule is not None:
        return None if schedule.active else schedule.next_start
    for ahead in range(3):
        day = (now + timedelta(days=ahead)).date()
        for w in sorted(_windows_on(cfg, day), key=lambda w: w.start):
            start = datetime.combine(day, w.start, tzinfo=now.tzinfo)
            if start > now:
                return start
    return None


def comfort_end(cfg: RoomConfig, now: datetime, schedule: ScheduleState | None = None) -> datetime | None:
    """End of the comfort block or window running now, None outside of one."""
    if schedule is not None:
        return schedule.next_end if schedule.active else None

    at, end = now, None
    for _ in range(8):  # windows that follow each other (e.g. "00:00-23:59" every day) are one
        running = _window_at(cfg, at)
        if running is None:
            return end
        w, began = running
        if w.end == _LAST_MINUTE:
            # "to 23:59" is to the end of the day. Taken as 23:59 plus a day whenever it had passed,
            # the end lay a day ahead during that last minute: the room called the boiler for one
            # cycle every night at 23:59.
            end = datetime.combine(began + timedelta(days=1), time(), tzinfo=at.tzinfo)
        else:
            end = datetime.combine(began + timedelta(days=1 if w.across_midnight else 0), w.end, tzinfo=at.tzinfo)
        at = end + timedelta(minutes=1)
    return None  # comfort all week


def _preheats_with_heat_pump(state: RoomState) -> bool:
    return state.config.served_by_heat_pump if state.preheat_by_heat_pump is None else state.preheat_by_heat_pump


def _default_rate(state: RoomState, params: Parameters) -> float:
    rate = state.heat_rate_k_h or (
        params.default_heat_rate_heat_pump_k_h if _preheats_with_heat_pump(state) else params.default_heat_rate_radiator_k_h
    )
    return max(rate, PLAN_RATE_MIN_K_H)


def _lead_max_s(state: RoomState, away: bool = False) -> float | None:
    """The longest preheat: the room's own, else four hours, the boiler's not for a return from away (decided 19.11.:
    the four hours are for a schedule's preheat at a boiler holding, a return from days away is a heat-up)."""
    limit = state.config.preheat_max_s
    if not _preheats_with_heat_pump(state):
        return limit if limit is not None or away else PREHEAT_LEAD_MAX_S
    return PREHEAT_LEAD_MAX_HEAT_PUMP_S if limit is None else min(limit, PREHEAT_LEAD_MAX_HEAT_PUMP_S)


def _latched(state: RoomState, for_ts: float) -> bool:
    """Preheating already began for this comfort start and must not be undone.

    The start time is recomputed from the current temperature every cycle, so a
    0.1 K sensor tick moves it by minutes. Without a latch the target flipped
    between comfort and setback each minute (measured: 21/17/21/17 at 14:10-14:16).
    """
    return state.preheat_latch_ts is not None and abs(state.preheat_latch_ts - for_ts) < 1.0


def preheat_began(
    rooms: dict[str, RoomResult],
    latch: dict[str, float],
    began: dict[str, float],
    now_ts: float,
    history: dict[str, tuple[tuple[float, float], ...]] | None = None,
) -> tuple[dict[str, RoomResult], dict[str, float]]:
    """The rooms with the time their preheat really began and their pace since, and that time per preheating room.

    `latch` holds the comfort start each room was preheating for in the last cycle, `began` when that
    preheat began. The planned start moves towards now while a room climbs (it is recomputed from the
    temperature every cycle), so a preheat judged from it after half an hour was judged two hours late
    at 0.4 K/h (review 2026-10-30). A new comfort start is a new preheat.

    Its pace is the trend over the readings since it began. The room's own trend reaches back 90 minutes:
    half an hour into a preheat climbing the planned 0.5 K/h it still held an hour of the flat time before
    and read 0.12 K/h (review 2026-10-30). With less than PACE_MIN_SPAN_S of readings since it began, as
    after a restart that kept the time it began but not the readings, its pace is unknown.
    """
    out_rooms, out = dict(rooms), {}
    for key, res in rooms.items():
        if res.preheat_for_ts is None:
            continue
        same = key in began and key in latch and abs(latch[key] - res.preheat_for_ts) < 1.0
        out[key] = began[key] if same else now_ts
        window = min(TREND_WINDOW_S, now_ts - out[key])
        samples = (history or {}).get(key, ())
        pace = trend_k_per_h(samples, now_ts, window, PACE_MIN_SPAN_S) if window >= PACE_MIN_SPAN_S else None
        out_rooms[key] = replace(
            res, preheat_began_ts=out[key], preheat_pace_k_per_h=None if pace is None else round(pace, 3)
        )
    return out_rooms, out


def preheat_start(
    return_ts: float,
    target_at_return: float,
    current_temp: float | None,
    heat_rate_k_h: float,
    margin_s: float,
    lead_max_s: float | None = None,
) -> float:
    """Timestamp at which heating must start to reach the target at return time, at most `lead_max_s` before it."""
    lead = margin_s
    if current_temp is not None and heat_rate_k_h > 0:
        lead += max(target_at_return - current_temp, 0.0) / heat_rate_k_h * 3600.0
    return return_ts - (lead if lead_max_s is None else min(lead, lead_max_s))


def _target_at_return(state: RoomState, return_dt: datetime) -> float:
    """The target the schedule gives at the return from away, which the preheat aims at.

    Seen 2026-11-01: back at 22:00, when the weekend comfort ended. Comfort was assumed at the return, the
    rooms preheated from 18:00 for a comfort that was over when they were reached (13 burner starts, 6.7 kWh
    gas). As the heat call does (heat_call.COMFORT_END_GUARD_S), a return in the last half hour of a comfort
    block aims at what follows it, not at comfort for those few minutes; with exactly half an hour left it is
    still comfort, as there. In real time, as there (review 2026-11-02: across the clock change the clock was an
    hour off).
    """
    cfg, schedule = state.config, state.schedule

    def within_guard(at: datetime) -> bool:
        # a room with a limited preheat calls up to the end of its block (heat_call.update)
        return cfg.preheat_max_s is None and at.timestamp() - return_dt.timestamp() < COMFORT_END_GUARD_S

    if schedule is None:
        target, reason = scheduled_target(cfg, return_dt)
        end = comfort_end(cfg, return_dt) if reason == "schedule_comfort" else None
        if end is not None and within_guard(end):
            return cfg.setback_temp  # windows that follow each other are one (comfort_end): the setback follows
        return target
    if schedule.week is not None:
        # Review 2026-11-02: from the next change alone, a block 17:00-22:00 still preheated for a return at
        # 22:00, and blocks 09:00-12:00 and 14:00-22:00 aimed at the setback at 10:00 for a return at 18:00.
        # A radiator room preheats up to eight hours ahead and more: any number of changes fit in between.
        level, change = level_at(schedule.week, return_dt, cfg.comfort_temp, cfg.setback_temp)
        if change is not None and within_guard(change[0]):
            return change[1]
        return level
    # A helper that does not tell its blocks tells only its next change: at most one is assumed before the return.
    if schedule.active:
        change = schedule.next_change or schedule.next_end
        if change is not None and within_guard(change):
            after = schedule.next_change_target if schedule.next_change is not None else None
            return cfg.setback_temp if after is None else after
        return cfg.comfort_temp if schedule.temperature is None else schedule.temperature
    if schedule.next_start is not None and schedule.next_start <= return_dt:
        return cfg.comfort_temp if state.schedule_next_temp is None else state.schedule_next_temp
    return cfg.setback_temp


def _comfort_after_return(state: RoomState, return_dt: datetime) -> tuple[datetime, float] | None:
    """The next comfort start after the return from away and the target it brings; None where none is known."""
    cfg, schedule = state.config, state.schedule
    if schedule is None:
        start = next_comfort_start(cfg, return_dt)
        return None if start is None else (start, cfg.comfort_temp)
    if schedule.week is not None:
        return next_block_start(schedule.week, return_dt, cfg.comfort_temp)
    if not schedule.active and schedule.next_start is not None and schedule.next_start > return_dt:
        return schedule.next_start, cfg.comfort_temp if state.schedule_next_temp is None else state.schedule_next_temp
    return None


def away_aim(
    state: RoomState, return_ts: float, now: datetime, temperature: float | None, params: Parameters
) -> tuple[float, float, float]:
    """What a room preheats to before the return from away: (target, preheat start, the time it is to be reached).

    The target the schedule gives at the return, never below the away temperature. Review 2026-11-02: back at 16:45
    for a block from 17:00, that was the setback, the preheat for 17:00 began only at the return, and a radiator room
    reached comfort at 21:41. Where the return finds no comfort and the preheat for the next comfort start must begin
    before the return (or began already), that start is aimed at, as without away: within its horizon of 12 hours.
    """
    # from the timestamp, not by adding seconds to the clock: across a clock change that is an hour off
    return_dt = datetime.fromtimestamp(return_ts, now.tzinfo)
    at_return = _target_at_return(state, return_dt)
    # never lower than away before the return: a setback below the away temperature waits for the return
    target = max(at_return, params.away_temp)
    rate, margin, lead_max = _default_rate(state, params), params.preheat_margin_s, _lead_max_s(state, away=True)
    ahead = _comfort_after_return(state, return_dt) if at_return <= state.config.setback_temp else None
    if ahead is not None and ahead[1] > target and ahead[0].timestamp() - return_ts <= SCHEDULE_PREHEAT_HORIZON_S:
        start_ts = ahead[0].timestamp()
        begins = preheat_start(start_ts, ahead[1], temperature, rate, margin, lead_max)
        if begins <= return_ts or _latched(state, start_ts):
            return ahead[1], begins, start_ts
    return target, preheat_start(return_ts, target, temperature, rate, margin, lead_max), return_ts


def target_temperature(
    state: RoomState,
    now: datetime,
    mode: str,
    params: Parameters,
    temperature: float | None,
    dew_point: float | None,
    away_return_ts: float | None,
) -> tuple[float, str, float | None]:
    """Return (target, reason, preheat_start_ts)."""
    cfg = state.config
    now_ts = now.timestamp()

    if state.override is not None and state.override.until_ts > now_ts:
        # the balancing run's comfort over the schedule (engines/balancing_run.py) is no change by hand
        reason = "balancing_run" if state.override.by == "balancing_run" else "override"
        return state.override.target, reason, None

    if mode == MODE_OFF:
        return params.frost_temp, "mode_off_frost_protection", None

    if mode == MODE_AWAY:
        target, reason = params.away_temp, "mode_away"
        preheat_ts = None
        if away_return_ts is not None and away_return_ts > now_ts:
            target_at_return, preheat_ts, for_ts = away_aim(state, away_return_ts, now, temperature, params)
            if now_ts >= preheat_ts or _latched(state, for_ts):
                return target_at_return, "away_preheat", preheat_ts
        if temperature is not None and dew_point is not None and temperature - dew_point < params.away_dewpoint_margin_k:
            # One degree above the room, but never above its comfort temperature: a humidity sensor
            # stuck near 100 % would otherwise pull the target up with the room, degree by degree.
            return max(target, min(temperature + 1.0, cfg.comfort_temp)), "away_humidity_guard", preheat_ts
        return target, reason, preheat_ts

    target, reason = scheduled_target(cfg, now, state.schedule)
    if reason == "schedule_setback":
        # start early and slowly instead of late and fast: reach comfort at the window start
        start = next_comfort_start(cfg, now, state.schedule)
        if start is not None and start.timestamp() - now_ts <= SCHEDULE_PREHEAT_HORIZON_S:
            ahead = cfg.comfort_temp
            if state.schedule_next_temp is not None:
                # the coming block of a schedule helper names its own temperature
                ahead = max(state.schedule_next_temp, target)
            if temperature is None:
                # No reading, as in the first minute after a restart: a preheating that began goes on
                # (it fell back to the setback for that minute, and the heat pump was set down with it),
                # none begins.
                if _latched(state, start.timestamp()):
                    return ahead, "schedule_preheat", None
                return target, reason, None
            rate = _default_rate(state, params)
            preheat_ts = preheat_start(start.timestamp(), ahead, temperature, rate, params.preheat_margin_s, _lead_max_s(state))
            if now_ts >= preheat_ts or _latched(state, start.timestamp()):
                return ahead, "schedule_preheat", preheat_ts
            return target, reason, preheat_ts
    return target, reason, None


def trend_k_per_h(
    history: tuple[tuple[float, float], ...],
    now_ts: float,
    window_s: float = TREND_WINDOW_S,
    min_span_s: float = 1800.0,
) -> float | None:
    """Least-squares slope of temperature over the recent window, in K/h.

    The window has to be long compared to the sensor's resolution. A typical
    Zigbee sensor reports in 0.1 K steps and only on change, so over a short
    window every sample carries the same value and the slope comes out as
    exactly zero — until one step enters the window, produces a spike, and
    leaves again. That sawtooth is quantisation, not temperature, and it would
    make the predicted demand jump from minute to minute.

    Ninety minutes resolves a drift of 0.2 K/h through a 0.1 K grid: the step
    spans a small fraction of the window instead of dominating it. A flat window
    still yields 0.0, which is then the honest answer.
    """
    pts = [(ts, t) for ts, t in history if now_ts - ts <= window_s]
    if len(pts) < 3:
        return None
    span = pts[-1][0] - pts[0][0]
    if span < min_span_s:
        return None
    n = len(pts)
    mean_x = sum(p[0] for p in pts) / n
    mean_y = sum(p[1] for p in pts) / n
    sxx = sum((p[0] - mean_x) ** 2 for p in pts)
    if sxx == 0:
        return None
    sxy = sum((p[0] - mean_x) * (p[1] - mean_y) for p in pts)
    return sxy / sxx * 3600.0


def window_status(
    readings: tuple[tuple[str, str | None, float | None], ...],
    grace_s: float,
) -> tuple[bool | None, bool, float | None]:
    """Consolidate window contacts.

    Returns (open, unknown, open_since_s). `open` is True once any contact has
    been open for at least `grace_s`; None when no contact delivers a state.
    `unknown` is True when any contact delivers none: a window with a dead contact
    may stand open unseen, even while the others report.
    """
    if not readings:
        return None, False, None
    known = 0
    longest_open: float | None = None
    for _entity, state, open_since in readings:
        s = "" if state is None else state.lower()
        if s in WINDOW_OPEN_STATES:
            known += 1
            if open_since is None or open_since >= grace_s:
                longest_open = max(longest_open or 0.0, open_since or grace_s)
        elif s in WINDOW_CLOSED_STATES:
            known += 1
    unknown = known < len(readings)
    if not known:
        return None, True, None
    if longest_open is not None:
        return True, unknown, longest_open
    return False, unknown, None


def demand(
    target: float,
    temperature: float | None,
    trend: float | None,
    internal_gain_w: float | None,
    params: Parameters,
) -> float | None:
    if temperature is None:
        return None
    predicted = temperature + (trend or 0.0) * params.trend_weight_h
    raw = (target - predicted) / params.demand_full_delta_k
    if internal_gain_w is not None and internal_gain_w > params.gain_threshold_w:
        raw -= (internal_gain_w - params.gain_threshold_w) * params.gain_factor_per_w
    return min(max(raw, 0.0), 1.0)


# ---------------------------------------------------------------------------
# Bathroom drying mode
# ---------------------------------------------------------------------------
def humidity_baseline(history: tuple[tuple[float, float], ...], now_ts: float) -> float | None:
    """Median absolute humidity over the last 3 h, excluding the last 20 min."""
    pts = [v for ts, v in history if DRYING_RH_RISE_WINDOW_S <= now_ts - ts <= DRYING_BASELINE_WINDOW_S]
    if len(pts) < 3:
        return None
    return median(pts)





def evaluate_drying(
    state: RoomState,
    now_ts: float,
    temperature: float | None,
    rh: float | None,
    dew_point: float | None,
    abs_humidity: float | None,
    window_open_since_s: float | None,
    params: Parameters,
    heat_pump_heat_possible: bool = True,
) -> tuple[DryingState, str | None]:
    """Return the new drying state and a reason string.

    Drying is done with Midea air only. When the Midea cannot heat (manual
    mode, lockout, too cold outside) the mode does not start, and one under
    way waits without effect, so the radiator follows the normal window logic.
    """
    cfg = state.config
    prev = state.drying
    if not cfg.bathroom_drying or not cfg.served_by_heat_pump:
        return DryingState(), None
    under_way = prev.started_ts is not None  # drying, or waiting for the heat pump with its start time kept
    if under_way and now_ts - prev.started_ts > params.drying_max_s:
        # One started by hand leaves no guard time: it says nothing about the air a shower brings later.
        return DryingState(ended_ts=prev.ended_ts if prev.manual else now_ts), "drying_ended_timeout"
    if not heat_pump_heat_possible:
        if under_way:
            # Not ended: seen 2026-10-13, the unit was not there yet in the first cycle after a restart,
            # and a drying asked for with the button was gone. It goes on when the heat pump is back,
            # with the time it has left.
            return replace(prev, active=False), "drying_waiting_for_the_heat_pump"
        # Whatever interrupts here or below, the guard time of the last drying stays: dropped for one
        # cycle (heat pump unavailable, a reading missing), the same air started another hour.
        return DryingState(ended_ts=prev.ended_ts), None
    if under_way and not prev.active:
        prev = replace(prev, active=True)  # the heat pump is back
    running = under_way
    if running and prev.manual:
        return prev, "drying_active"  # asked for: it runs its time, whatever the humidity and the window
    if not cfg.drying_automatic:
        # Only with the button: no shower starts a drying, and one that was started by a shower
        # before the automatic was switched off ends here. The guard time of the last one stays.
        return DryingState(ended_ts=prev.ended_ts), None
    # With a window contact the drying blows warm air only while the window is open: shut, the moisture has
    # nowhere to go, and the bathroom is dried with the window wide open (the owner, 2026-10-29). Without a
    # contact nobody can tell, and the warm air runs as before.
    ventilated = not cfg.window_sensors or window_open_since_s is not None
    if temperature is None or rh is None or abs_humidity is None:
        # A missing reading says nothing about the air. A running drying goes on with its start
        # time: ended and started anew with the next reading, its time limit never applied. The window
        # rule holds meanwhile (review 2026-10-30: such a cycle blew warm air into the shut bathroom).
        if not running:
            return DryingState(ended_ts=prev.ended_ts), None
        if not ventilated:
            return replace(prev, active=False), "drying_waiting_for_open_window"
        return prev, "drying_active"

    baseline = humidity_baseline(state.abs_humidity_history, now_ts)

    if running:
        base = prev.baseline_abs_humidity if prev.baseline_abs_humidity is not None else baseline
        dew_margin_ok = dew_point is not None and temperature - dew_point >= DRYING_END_DEWPOINT_MARGIN_K
        abs_ok = base is None or abs_humidity <= base + DRYING_END_ABS_MARGIN_G_M3
        if dew_margin_ok and abs_ok:
            return DryingState(), "drying_ended_humidity_normal"
        if not ventilated:
            # under way, its time running, waiting for the window
            return replace(prev, active=False), "drying_waiting_for_open_window"
        return replace(prev, active=True), "drying_active"

    if prev.ended_ts is not None and now_ts - prev.ended_ts < DRYING_BASELINE_WINDOW_S:
        # the baseline still holds the air from before the shower: the same humidity would
        # start the drying again a minute after its time limit (measured 2026-09-25)
        return DryingState(ended_ts=prev.ended_ts), None
    # not active: check triggers
    if baseline is None and prev.wet_since_ts is not None:
        # The humidity history lives in memory only and starts empty after a restart, while the store
        # keeps the wait for a shower: it measures the rise against the air it kept from before it.
        baseline = prev.baseline_abs_humidity
    rise_abs = None if baseline is None else abs_humidity - baseline
    trig_abs = rise_abs is not None and rise_abs > params.drying_abs_humidity_rise_g_m3
    # second trigger: air that is damp already (above 70 % relative humidity) needs a smaller rise
    # over the baseline, 60 % of the configured one
    trig_rh = rh > DRYING_RH_TRIGGER_PCT and rise_abs is not None and rise_abs > params.drying_abs_humidity_rise_g_m3 * 0.6
    if not (trig_abs or trig_rh):
        return DryingState(), None  # also when a load had been noticed: the air cleared by itself
    wet_since = prev.wet_since_ts if prev.wet_since_ts is not None else now_ts
    before = baseline if prev.wet_since_ts is None else prev.baseline_abs_humidity  # the air from before the shower
    climbing = prev.peak_abs_humidity is None or abs_humidity > prev.peak_abs_humidity + DRYING_PEAK_STEP_G_M3
    peak, peak_ts = (abs_humidity, now_ts) if climbing or prev.peak_ts is None else (prev.peak_abs_humidity, prev.peak_ts)
    if now_ts - peak_ts >= DRYING_AFTER_PEAK_S or now_ts - wet_since >= DRYING_WAIT_MAX_S:
        if not ventilated:
            return DryingState(False, now_ts, before), "drying_waiting_for_open_window"
        return DryingState(True, now_ts, before), "drying_started_humidity_load"
    waiting = DryingState(baseline_abs_humidity=before, wet_since_ts=wet_since, peak_abs_humidity=peak, peak_ts=peak_ts)
    return waiting, "drying_waiting_for_the_shower_to_end"


# ---------------------------------------------------------------------------
def next_schedule_change(state: RoomState, now: datetime, mode: str) -> tuple[float | None, float | None]:
    """When the schedule switches next, and the target it switches to: for a dashboard to show.

    The comfort windows: the end of the one running now (to the setback), else the start of the next
    (to the comfort). A schedule helper: the change its blocks make next (adapters/inputs.py). What the
    schedule does, whatever a change by hand or a quick heat-up does meanwhile; nothing in the modes
    that leave the schedule aside.
    """
    if mode in (MODE_AWAY, MODE_OFF):
        return None, None
    cfg = state.config
    if state.schedule is not None:
        # a schedule helper: its own next change, which also sees a block at another temperature
        change, target = state.schedule.next_change, state.schedule.next_change_target
        return (None, None) if change is None or target is None else (change.timestamp(), target)
    _, reason = scheduled_target(cfg, now)
    if reason == "schedule_comfort":
        end = comfort_end(cfg, now)
        return (None, None) if end is None else (end.timestamp(), cfg.setback_temp)
    start = next_comfort_start(cfg, now)
    return (None, None) if start is None else (start.timestamp(), cfg.comfort_temp)


def thermostat_is_silent(state: RoomState, now_ts: float) -> bool:
    """The valve behind the room thermostat takes no commands: unavailable, deaf to a setpoint, or quiet for long."""
    silent_s = state.thermostat_silent_s
    if state.thermostat_gone_s is not None and state.thermostat_gone_s > THERMOSTAT_GONE_S:
        return True
    pending = state.thermostat_pending_since_ts
    if pending is not None and silent_s is not None:
        waited = now_ts - pending
        # not heard since the setpoint went out: a report after it is an answer, whatever it says
        if waited > THERMOSTAT_UNANSWERED_S and silent_s >= waited:
            return True
    return silent_s is not None and silent_s > THERMOSTAT_SILENT_S


# A room on the frost list is heated to this far above where it leaves the list: aimed at that point itself, a valve
# that shuts a tenth early (its own reading at the radiator) held the room just below it, and the boiler released.
FROST_TARGET_ABOVE_K = 0.5


def evaluate_room(
    state: RoomState,
    now: datetime,
    mode: str,
    params: Parameters,
    away_return_ts: float | None = None,
    heat_pump_heat_possible: bool = True,
    heat_pump_cooling: bool = False,
    cooling_season: bool = False,
    frost: bool = False,
) -> RoomResult:
    """`frost`: the room was on the frost list in the last cycle (engines/safety.py)."""
    cfg = state.config
    if cooling_season:
        # The heating side holds the frost protection only (docs/PHASE12_COOLING.md §2.3): no override, no quick heat-up,
        # whatever asks for heat, or a radiator would heat while the air conditioner cools.
        mode = MODE_OFF
        state = replace(state, override=None, boost_until_ts=None)
    issues: list[str] = []
    now_ts = now.timestamp()

    temp = state.temperature.value_or_none
    temp_entity = state.temperature.entity_id if temp is not None else None
    if temp is None and state.trv_local_temp is not None:
        temp = state.trv_local_temp
        temp_entity = state.trv_local_entity
        issues.append(f"using_trv_local_temperature:{state.temperature.reason}")
    if temp is None:
        issues.append(f"temperature_invalid:{state.temperature.reason}")

    dew_point = None
    abs_hum = None
    rh = state.humidity.value_or_none
    # Relative humidity belongs to the temperature it was measured at. The valve's reading stands
    # in for a failed room sensor, but it sits at the radiator: paired with the room's humidity
    # the absolute humidity jumps, and a drying starts.
    own_temp = state.temperature.value_or_none
    if own_temp is not None and rh is not None:
        dew_point = psy.dew_point_c(own_temp, rh)
        abs_hum = psy.absolute_humidity_g_m3(own_temp, rh)

    target, target_reason, preheat_ts = target_temperature(state, now, mode, params, temp, dew_point, away_return_ts)
    if cooling_season:
        target_reason = "cooling_season"
    preheat_for_ts: float | None = None
    if target_reason == "schedule_preheat":
        start = next_comfort_start(cfg, now, state.schedule)
        preheat_for_ts = None if start is None else start.timestamp()
    elif target_reason == "away_preheat" and away_return_ts is not None:
        preheat_for_ts = away_aim(state, away_return_ts, now, temp, params)[2]  # the return, or a comfort start after it
    boost_active = state.boost_until_ts is not None and state.boost_until_ts > now_ts
    if boost_active and target < cfg.comfort_temp:
        target, target_reason = cfg.comfort_temp, "boost"
    elif boost_active:
        target_reason = f"{target_reason}+boost"

    window_open, window_unknown, open_since = window_status(state.window_readings, params.window_grace_s)
    if window_unknown:
        issues.append("window_contacts_unavailable")

    drying, drying_reason = evaluate_drying(state, now_ts, temp, rh, dew_point, abs_hum, open_since, params, heat_pump_heat_possible)
    if drying.active:
        target = max(target, params.drying_target_temp)
        target_reason = "bathroom_drying"

    # Cooling never collides with heating: while the heat pump cools, the rooms it serves keep
    # their radiator at setback and call no boiler heat. Frost protection goes by temperature
    # (engines/safety.py) and still applies.
    cooled = heat_pump_cooling and cfg.served_by_heat_pump
    if cooled:
        # in the cooling season the radiator is at the frost limit, not at setback, and the reason says so
        target, target_reason = min(target, cfg.setback_temp), "cooling_season" if cooling_season else "heat_pump_cooling"
    # Never a target below the frost limit, whatever asks for one (a setback, an away temperature or an override set
    # below it), and a room on the frost list is heated to where it leaves the list. Given the limit only, its valve
    # shut at the limit, the room never left the list, and the boiler stayed released for it against a shut valve
    # (review 2026-11-13).
    target = max(target, params.frost_temp + (FROST_HYSTERESIS_K + FROST_TARGET_ABOVE_K if frost else 0.0))

    # radiator / Better Thermostat: never with an open window, and not while the thermostat
    # is switched off by hand - its valve is shut, so the boiler would only heat the pipes.
    # Midea: independent of the valve, also while drying.
    thermostat_off = state.trv_hvac_mode == "off"
    thermostat_silent = thermostat_is_silent(state, now_ts)
    if thermostat_silent:
        issues.append("thermostat_silent")
    heating_allowed = not bool(window_open) and not thermostat_off and not thermostat_silent and not cooled
    heat_pump_allowed = not bool(window_open) or drying.active

    trend = trend_k_per_h(state.temperature_history, now_ts)
    deviation = None if temp is None else round(temp - target, 2)
    dem = demand(target, temp, trend, state.internal_gain_w, params)
    if (not heat_pump_allowed or cooled) and dem is not None:
        dem = 0.0

    held = state.override
    override_until = held.until_ts if held is not None and now_ts < held.until_ts < ROOM_OFF_UNTIL_TS else None
    end = comfort_end(cfg, now, state.schedule) if target_reason == "schedule_comfort" else None
    next_ts, next_target = next_schedule_change(state, now, mode)

    return RoomResult(
        key=cfg.key,
        target=target,
        target_reason=target_reason,
        temperature=temp,
        deviation_k=deviation,
        demand=dem,
        trend_k_per_h=None if trend is None else round(trend, 3),
        dew_point_c=None if dew_point is None else round(dew_point, 2),
        abs_humidity_g_m3=None if abs_hum is None else round(abs_hum, 2),
        window_open=window_open,
        window_unknown=window_unknown,
        heating_allowed=heating_allowed,
        internal_gain_w=state.internal_gain_w,
        issues=tuple(issues),
        override_until_ts=override_until,
        override_by=state.override.by if override_until is not None and state.override is not None else None,
        drying=drying,
        drying_reason=drying_reason,
        preheat_start_ts=preheat_ts,
        heat_pump_allowed=heat_pump_allowed,
        boost_active=boost_active,
        preheat_for_ts=preheat_for_ts,
        comfort_end_ts=None if end is None else end.timestamp(),
        short_preheat=cfg.preheat_max_s is not None,
        slow_heat_up=cfg.slow_heat_up,
        thermostat_heating=state.thermostat_heating,
        valve_unable=state.valve_unable,
        temperature_entity=temp_entity,
        temperature_age_s=(
            None if state.temperature.value_or_none is None
            else state.temperature.age_s if state.temperature.heard_s is None else state.temperature.heard_s
        ),
        schedule_entity=cfg.schedule_entity,
        next_change_ts=next_ts,
        next_target=next_target,
        heat_rate_k_h=_default_rate(state, params),  # the pace a heat-up is planned with (boiler_load.on_heat_up_plan)
    )
