"""Preview "switch off instead of resting when the pause will be long" (#17).

Resting at the lowest setpoint costs a little more than off, a start from off more than a start from rest. So a short
pause is rested through and a long one is cheaper off. The pause is looked ahead: how long until the first served room
calls again, by its cool-down or by its schedule. What a rest draws and what a start costs more is learned from the meter
of the outdoor unit where there is one.

Pure logic, no Home Assistant import.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from statistics import median

from ..const import MODE_AWAY, MODE_OFF
from ..models import Parameters, RoomResult, RoomState
from .common import as_dict, as_floats
from .room import comfort_end, lead_max_s, next_comfort_start, scheduled_target

REST_DRAW_DEFAULT_W = 10.0  # what a resting unit draws more than one switched off
START_COST_DEFAULT_WH = 80.0  # what a start from off takes more than one from rest: 60-105 Wh on a small split
START_COST_MIN_WH = 10.0
START_MARGIN = 1.2  # off only where the rest would cost this much more than a start
PAUSE_MAX_H = 48.0  # further ahead nothing is told apart

REST_SAMPLES, REST_USABLE = 60, 30  # minute samples of each level
SAMPLE_EVERY_S = 55.0
STEADY_S = 600.0  # a level counts this long after the units got into their state
WINDOW_S = 20 * 60.0  # a start and a resume are compared by their energy over this long
WINDOWS_KEPT, WINDOWS_USABLE = 5, 3
GAP_S = 300.0  # no sample for longer: what happened meanwhile is not known
# The meter shows a compressor run by this much. A unit switched on draws less until its compressor has run once (#17:
# about 10 W before, 21 to 35 W in every pause after), and the pauses after a run are the ones a rest is weighed for.
RUN_SEEN_W = 100.0

RESTING, OFF, RUNNING, OTHER = "resting", "off", "running", "other"  # what an indoor unit does, as the meter is read by


@dataclass(frozen=True)
class Rise:
    """A time from now at which a room is to be at a higher target."""

    in_s: float
    target: float


@dataclass(frozen=True)
class RoomOutlook:
    temperature: float | None
    resume_at: float  # at this temperature the unit heats again for the room
    cool_k: float | None  # learned cool-down coefficient (1/h, engines/learning.CoolRateStats)
    outdoor: float | None
    rises: tuple[Rise, ...] = ()
    heat_rate_k_h: float = 0.5  # the pace a preheat is planned with
    margin_s: float = 0.0
    lead_max_s: float | None = None  # the longest preheat


def _hours(room: RoomOutlook) -> float | None:
    """Hours until the room calls: it has cooled down, or a preheat begins."""
    temp = room.temperature
    if temp is None or room.cool_k is None or room.outdoor is None:
        return None
    if temp <= room.resume_at:
        return 0.0
    cooling = max(room.cool_k * (temp - room.outdoor), 0.0)
    hours = PAUSE_MAX_H if cooling <= 0 else (temp - room.resume_at) / cooling
    for rise in room.rises:
        hours = min(hours, _preheat_in_h(room, rise, temp, cooling))
    return min(hours, PAUSE_MAX_H)


def _preheat_in_h(room: RoomOutlook, rise: Rise, temp: float, cooling: float) -> float:
    """Hours until heating for `rise` must begin, the room cooling until then: the later it begins, the longer the way up."""
    until = (rise.in_s - room.margin_s) / 3600.0
    rate = max(room.heat_rate_k_h, 0.01)
    begin = until
    if temp - cooling * until < rise.target:
        begin = (until - (rise.target - temp) / rate) / (1.0 + cooling / rate)
        if temp - cooling * begin < room.resume_at:  # it does not cool below where it is heated again
            begin = until - max(rise.target - room.resume_at, 0.0) / rate
    if room.lead_max_s is not None:
        begin = max(begin, (rise.in_s - room.lead_max_s) / 3600.0)
    return max(begin, 0.0)


def outlook(
    res: RoomResult, state: RoomState, now: datetime, mode: str, away_return_ts: float | None, params: Parameters,
    resume_k: float, cool_k: float | None, outdoor: float | None,
) -> RoomOutlook | None:
    """What a served room's forecast goes by; None for one with an open window: it says nothing about the pause."""
    if not res.heat_pump_allowed:
        return None
    cfg, schedule, now_ts = state.config, state.schedule, now.timestamp()
    rises: list[Rise] = []
    if mode == MODE_AWAY:
        if away_return_ts is not None:
            rises.append(Rise(away_return_ts - now_ts, cfg.comfort_temp))
    elif mode != MODE_OFF:
        start = next_comfort_start(cfg, now, schedule)
        if schedule is None and scheduled_target(cfg, now)[1] == "schedule_comfort":
            # windows that follow each other are one block: nothing rises before it has ended, never in comfort for good
            end = comfort_end(cfg, now)
            start = None if end is None else next_comfort_start(cfg, end)
        if start is not None:
            named = None if schedule is None else state.schedule_next_temp
            rises.append(Rise(start.timestamp() - now_ts, cfg.comfort_temp if named is None else named))
        # a block of a schedule helper that only raises the temperature, and the schedule taking over from a change by hand
        if res.next_change_ts is not None and res.next_target is not None and res.next_target > res.target:
            rises.append(Rise(res.next_change_ts - now_ts, res.next_target))
        if res.override_until_ts is not None:
            rises.append(Rise(res.override_until_ts - now_ts, cfg.comfort_temp))
    return RoomOutlook(
        temperature=res.temperature, resume_at=res.target + resume_k, cool_k=cool_k, outdoor=outdoor, rises=tuple(rises),
        heat_rate_k_h=res.heat_rate_k_h or params.default_heat_rate_heat_pump_k_h, margin_s=params.preheat_margin_s,
        lead_max_s=lead_max_s(state),
    )


def pause_h(rooms: Iterable[RoomOutlook | None]) -> float | None:
    """Hours until the first of the rooms calls again; None where one of them has no forecast, or there is none."""
    hours = [None if room is None else _hours(room) for room in rooms]
    if not hours or any(h is None for h in hours):
        return None
    return min(hours)


@dataclass(frozen=True)
class RestOrOff:
    """What a resting unit is judged by."""

    pause_h: float | None
    rest_draw_w: float
    rest_basis: str  # manual, learned, default
    start_cost_wh: float
    start_basis: str  # learned, default

    @property
    def verdict(self) -> str:
        if self.pause_h is None:
            return "no_forecast"
        return "off" if self.rest_draw_w * self.pause_h > self.start_cost_wh * START_MARGIN else "rest"

    def shown(self) -> dict:
        return {
            "pause_h": None if self.pause_h is None else round(self.pause_h, 1),
            "rest_draw_w": round(self.rest_draw_w, 1),
            "rest_basis": self.rest_basis,
            "start_cost_wh": round(self.start_cost_wh),
            "start_basis": self.start_basis,
            "verdict": self.verdict,
        }


@dataclass
class _Window:
    kind: str  # "start" from off, "resume" from rest
    unit: str
    begin_ts: float
    wh: float = 0.0


class GroupMeter:
    """What the meter of one outdoor unit has shown: its draw while all rest (after a compressor run) or all are off, and
    the energy of the first twenty minutes of a start and of a resume with one indoor unit running."""

    def __init__(self, meter: str | None) -> None:
        self.meter = meter
        self.rest: deque[float] = deque(maxlen=REST_SAMPLES)
        self.off: deque[float] = deque(maxlen=REST_SAMPLES)
        self.start: deque[float] = deque(maxlen=WINDOWS_KEPT)
        self.resume: deque[float] = deque(maxlen=WINDOWS_KEPT)
        # not stored: the last cycle, since when the units are as they are, the window under way
        self._ts: float | None = None
        self._watts: float | None = None
        self._modes: dict[str, str] = {}
        self._since: float = 0.0
        self._ran = False  # the compressor has run since the units were last all off, as far as was seen
        self._sampled_ts: float | None = None
        self._window: _Window | None = None

    def observe(
        self, ts: float, watts: float | None, modes: Mapping[str, str], defrost: bool = False, compressor: bool = False
    ) -> None:
        """One cycle: the meter (None: no valid reading) and what each indoor unit of the outdoor unit does."""
        modes = dict(modes)
        last_ts, last_watts, before = self._ts, self._watts, self._modes
        blind = watts is None or defrost or (last_ts is not None and ts - last_ts > GAP_S)
        self._ts, self._watts, self._modes = ts, None if defrost else watts, modes
        if blind or modes != before or compressor:
            self._since = ts
        if blind:
            self._window = None
        states = set(modes.values())
        if states <= {OFF} or (last_ts is not None and ts - last_ts > GAP_S):
            self._ran = False
        elif compressor or (watts is not None and not defrost and watts >= RUN_SEEN_W):
            self._ran = True
        if watts is None or defrost:
            return
        self._follow_window(ts, last_ts, last_watts, before, modes)
        level = self.rest if states == {RESTING} and self._ran else self.off if states == {OFF} else None
        if level is None or ts - self._since < STEADY_S:
            return
        if self._sampled_ts is None or ts - self._sampled_ts >= SAMPLE_EVERY_S:
            level.append(round(watts, 1))
            self._sampled_ts = ts

    def _follow_window(
        self, ts: float, last_ts: float | None, last_watts: float | None, before: Mapping[str, str], modes: Mapping[str, str]
    ) -> None:
        running = [key for key, mode in modes.items() if mode == RUNNING]
        alone = len(running) == 1 and all(mode in (OFF, RESTING, RUNNING) for mode in modes.values())
        window = self._window
        if window is not None:
            if last_ts is not None and last_watts is not None:
                end = window.begin_ts + WINDOW_S
                window.wh += last_watts * max(min(ts, end) - last_ts, 0.0) / 3600.0
            if ts >= window.begin_ts + WINDOW_S:
                (self.start if window.kind == "start" else self.resume).append(round(window.wh, 1))
                self._window = None
            elif not alone or running != [window.unit]:
                self._window = None
            return
        if not alone:
            return
        # A start from off only where the whole outdoor unit was off: beside a resting unit it was not.
        if before and set(before.values()) == {OFF}:
            self._window = _Window("start", running[0], ts)
        elif before.get(running[0]) == RESTING:
            self._window = _Window("resume", running[0], ts)

    def rest_extra_w(self, units: int) -> float | None:
        """What one resting unit draws more than off; None until both levels have enough samples."""
        if len(self.rest) < REST_USABLE or len(self.off) < REST_USABLE:
            return None
        return max(median(self.rest) - median(self.off), 0.0) / max(units, 1)

    def start_cost_wh(self) -> float | None:
        if len(self.start) < WINDOWS_USABLE or len(self.resume) < WINDOWS_USABLE:
            return None
        return max(median(self.start) - median(self.resume), START_COST_MIN_WH)

    def learned(self) -> bool:
        return bool(self.rest or self.off or self.start or self.resume)

    def shown(self, units: int) -> dict:
        extra, cost = self.rest_extra_w(units), self.start_cost_wh()
        return {
            "rest_w": median(self.rest) if self.rest else None,
            "off_w": median(self.off) if self.off else None,
            "rest_samples": len(self.rest),
            "off_samples": len(self.off),
            "rest_draw_w_per_unit": None if extra is None else round(extra, 1),
            "start_wh": list(self.start),
            "resume_wh": list(self.resume),
            "start_cost_wh": None if cost is None else round(cost),
        }

    def to_storage(self) -> dict:
        return {
            "meter": self.meter, "rest": list(self.rest), "off": list(self.off), "start": list(self.start),
            "resume": list(self.resume), "rest_after_run": True,
        }

    @classmethod
    def from_storage(cls, data: object, meter: str | None) -> GroupMeter:
        """What was stored for this meter; another meter measures something else."""
        out = cls(meter)
        raw = as_dict(data)
        if raw.get("meter") != meter:
            return out
        for name in ("rest", "off", "start", "resume"):
            if name == "rest" and raw.get("rest_after_run") is not True:
                continue  # stored up to 0.10.0: rests before and after a compressor run in one, not to be told apart
            getattr(out, name).extend(v for v in as_floats(raw.get(name)) if v >= 0)
        return out


def rest_draw(manual: float | None, meter: GroupMeter | None, units: int) -> tuple[float, str]:
    """What a resting unit draws more than off: as entered, else as learned, else the default."""
    if manual is not None:
        return manual, "manual"
    learned = None if meter is None else meter.rest_extra_w(units)
    return (learned, "learned") if learned is not None else (REST_DRAW_DEFAULT_W, "default")


def start_cost(meter: GroupMeter | None) -> tuple[float, str]:
    learned = None if meter is None else meter.start_cost_wh()
    return (learned, "learned") if learned is not None else (START_COST_DEFAULT_WH, "default")
