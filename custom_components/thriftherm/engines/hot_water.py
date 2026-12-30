"""Hot water: the schedule, the everyday cylinder temperature and the legionella run.

Pure logic, no Home Assistant import. What comes out goes into SetMode (engines/boiler_control.py).

The legionella run goes by the rule of Vaillant's VRC 700 (installation manual 0020262573, section 7.9.7): it ends
once the cylinder has had 60 °C for an hour, after two hours at the latest; without a sensor after two hours.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from datetime import datetime, time, timedelta
from math import isfinite

from .common import as_dict, as_float

LEGIONELLA_C = 60.0
LEGIONELLA_HOLD_S = 3600.0
LEGIONELLA_MAX_S = 7200.0
# ebusd shows a value until it reads another: one from before the run says nothing about it. The cylinder is read once a
# minute from its start on (coordinator), so what stands there after this long is from within the run.
LEGIONELLA_SETTLE_S = 300.0
LEGIONELLA_GAP_S = 600.0  # a run not watched for longer begins again: whether it heated meanwhile, nobody saw
RESULT_HOT = "hot"
RESULT_TOO_COLD = "too_cold"
RESULT_UNMEASURED = "unmeasured"
_RESULTS = (RESULT_HOT, RESULT_TOO_COLD, RESULT_UNMEASURED)
_WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


@dataclass(frozen=True)
class HotWaterMemory:
    served_due_ts: float | None = None  # the latest due time a run was started for (or that needed none)
    started_ts: float | None = None  # the run in progress
    hot_since_ts: float | None = None  # at LEGIONELLA_C without a break since then
    peak_c: float | None = None
    seen_ts: float | None = None  # the last cycle of the run in progress; not stored
    plan: str | None = None  # the day and time `served_due_ts` belongs to
    last_start_ts: float | None = None  # the last run that ended
    last_peak_c: float | None = None
    last_result: str | None = None

    def to_storage(self) -> dict:
        return {key: value for key, value in asdict(self).items() if key != "seen_ts"}

    @classmethod
    def from_storage(cls, data: object) -> HotWaterMemory:
        data = as_dict(data)
        values = {}
        for key in ("served_due_ts", "started_ts", "hot_since_ts", "peak_c", "last_start_ts", "last_peak_c"):
            number = as_float(data.get(key))
            values[key] = number if number is not None and isfinite(number) else None
        result, plan = data.get("last_result"), data.get("plan")
        return cls(
            **values, plan=plan if isinstance(plan, str) else None, last_result=result if result in _RESULTS else None
        )


def last_due(now: datetime, day: str, at: time) -> float | None:
    """The latest occurrence up to `now` (tz-aware, local wall clock); None with the run switched off."""
    if day != "daily" and day not in _WEEKDAYS:
        return None
    for back in range(8):
        date = now.date() - timedelta(days=back)
        if day != "daily" and _WEEKDAYS[date.weekday()] != day:
            continue
        due = datetime.combine(date, at, tzinfo=now.tzinfo).timestamp()
        if due <= now.timestamp():
            return due
    return None


def due(mem: HotWaterMemory, now: datetime, day: str, at: time) -> float | None:
    """The latest run due: on the chosen day, or after one that stayed too cold every day, at the chosen time still."""
    if day in _WEEKDAYS and mem.last_result == RESULT_TOO_COLD:
        day = "daily"
    return last_due(now, day, at)


def running(mem: HotWaterMemory) -> bool:
    return mem.started_ts is not None


def step(
    mem: HotWaterMemory, now: float, due_ts: float | None, active: bool, cylinder_c: float | None, plan: str
) -> HotWaterMemory:
    """One cycle of the legionella run; `plan` names the day and time chosen."""
    if due_ts is None:
        return HotWaterMemory()  # switched off: an old "too cold" goes too
    if not active:
        return mem  # nothing is sent: the missed run is made up once active
    if mem.started_ts is None:
        if mem.served_due_ts is None or mem.plan != plan or mem.served_due_ts > now:
            # Switching it on or choosing another day starts none at once: hot water at a time nobody expects it. Nor
            # is one served in the future, by a clock that ran ahead: no run would come until then.
            return replace(mem, served_due_ts=due_ts, plan=plan)
        if due_ts <= mem.served_due_ts:
            return mem
        mem = _begin(replace(mem, served_due_ts=due_ts), now)
    elif mem.seen_ts is None or abs(now - mem.seen_ts) > LEGIONELLA_GAP_S:
        mem = _begin(mem, now)  # a restart, nothing sent or only observed meanwhile
    return _follow(mem, now, cylinder_c)


def _begin(mem: HotWaterMemory, now: float) -> HotWaterMemory:
    return replace(mem, started_ts=now, hot_since_ts=None, peak_c=None)


def _follow(mem: HotWaterMemory, now: float, cylinder_c: float | None) -> HotWaterMemory:
    """The run in progress, with this cycle's reading."""
    started = min(mem.started_ts, now)  # a start in the future: the clock was set back
    peak = mem.peak_c
    hot_since = None
    if cylinder_c is not None and now - started >= LEGIONELLA_SETTLE_S:
        peak = cylinder_c if peak is None else max(peak, cylinder_c)
        if cylinder_c >= LEGIONELLA_C:
            hot_since = now if mem.hot_since_ts is None else min(mem.hot_since_ts, now)
    held = hot_since is not None and now - hot_since >= LEGIONELLA_HOLD_S
    if not held and now - started < LEGIONELLA_MAX_S:
        return replace(mem, started_ts=started, hot_since_ts=hot_since, peak_c=peak, seen_ts=now)
    if peak is None and mem.last_result == RESULT_TOO_COLD:
        # a retry nobody could measure: it has not been hot since, so the retries and the notice stay
        return replace(mem, started_ts=None, hot_since_ts=None, seen_ts=None, last_start_ts=started)
    result = RESULT_UNMEASURED if peak is None else RESULT_HOT if peak >= LEGIONELLA_C else RESULT_TOO_COLD
    return replace(
        mem, started_ts=None, hot_since_ts=None, peak_c=None, seen_ts=None,
        last_start_ts=started, last_peak_c=peak, last_result=result,
    )


def plan(
    running: bool, schedule_on: bool | None, standby: bool, everyday_c: float | None, *, has_schedule: bool
) -> tuple[bool, float | None, str]:
    """(disable the hot water load, the temperature to send or None for the knob, the state shown).

    With a schedule (`has_schedule`) it decides instead of the "keep hot water ready" switch; a helper that
    cannot be read (`schedule_on` None) allows.
    """
    if running:
        return False, None, "legionella_run"
    if has_schedule:
        if schedule_on is None:
            return False, everyday_c, "allowed"
        return (False, everyday_c, "schedule_on") if schedule_on else (True, everyday_c, "schedule_off")
    return (False, everyday_c, "allowed") if standby else (True, everyday_c, "standby_off")
