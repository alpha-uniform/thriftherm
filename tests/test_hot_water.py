"""Hot water: the schedule, the everyday cylinder temperature and the legionella run (engines/hot_water.py)."""

from dataclasses import replace
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.thriftherm.engines import boiler_learning as learning
from custom_components.thriftherm.engines import hot_water as hw
from custom_components.thriftherm.engines.boiler_control import decide, payload
from custom_components.thriftherm.engines.boiler_memory import BoilerMemory

from .conftest import PARAMS
from .test_boiler_control import NOW, inp, rr

BERLIN = ZoneInfo("Europe/Berlin")
AT = time(4, 0)
DAY = 86400.0
DUE = 1_000_000.0


def at(*args) -> datetime:
    return datetime(*args, tzinfo=BERLIN)


def ts(*args) -> float:
    return at(*args).timestamp()


def test_off_is_never_due():
    assert hw.last_due(at(2026, 12, 27, 12, 0), "off", AT) is None


@pytest.mark.parametrize(
    "now,due",
    [
        (at(2026, 12, 27, 3, 59), at(2026, 12, 26, 4, 0)),
        (at(2026, 12, 27, 4, 0), at(2026, 12, 27, 4, 0)),
        (at(2026, 12, 27, 4, 1), at(2026, 12, 27, 4, 0)),
    ],
)
def test_daily_due(now, due):
    assert hw.last_due(now, "daily", AT) == due.timestamp()


def test_weekly_due_wraps_around_the_week():
    # 2026-12-21 is a Monday
    assert hw.last_due(at(2026, 12, 27, 12, 0), "mon", AT) == ts(2026, 12, 21, 4, 0)
    assert hw.last_due(at(2026, 12, 21, 3, 0), "mon", AT) == ts(2026, 12, 14, 4, 0)
    assert hw.last_due(at(2026, 12, 21, 4, 0), "mon", AT) == ts(2026, 12, 21, 4, 0)
    assert hw.last_due(at(2026, 12, 27, 12, 0), "sun", AT) == ts(2026, 12, 27, 4, 0)


@pytest.mark.parametrize("day", [datetime(2026, 3, 29), datetime(2026, 10, 25)])
def test_due_keeps_the_wall_clock_in_the_weeks_of_a_time_change(day):
    now = day.replace(hour=12, tzinfo=BERLIN)
    assert hw.last_due(now, "daily", AT) == day.replace(hour=4, tzinfo=BERLIN).timestamp()
    week_before = (day - timedelta(days=7)).replace(hour=4, tzinfo=BERLIN)
    assert hw.last_due(day.replace(hour=1, tzinfo=BERLIN), "sun", AT) == week_before.timestamp()


def run(mem, now, cyl=None, due=DUE, active=True, plan="daily 04:00:00"):
    return hw.step(mem, now, due, active, cyl, plan)


def go(mem, until, cyl=None, due=DUE, since=None):
    """A cycle a minute up to `until`, the last one right there."""
    now = mem.seen_ts if since is None else since
    while now + 60 < until:
        now += 60
        mem = run(mem, now, cyl, due=due)
    return run(mem, until, cyl, due=due)


def started(cyl=None, now=DUE + DAY):
    """Switched on a day before, then the next run begins."""
    mem = run(hw.HotWaterMemory(), DUE, due=DUE)
    return run(mem, now, cyl, due=now)


def test_switching_it_on_starts_no_run():
    mem = run(hw.HotWaterMemory(), DUE + 10.0, 40.0)
    assert not hw.running(mem) and mem.served_due_ts == DUE
    assert not hw.running(run(mem, DUE + 20.0, 40.0))


def test_another_day_or_time_starts_no_run_at_once():
    """Hot water at a time nobody expects: moved from Tuesday to Monday on a Tuesday, the run was due "yesterday"."""
    mem = run(hw.HotWaterMemory(), DUE)
    mem = run(mem, DUE + DAY + 60, 45.0, due=DUE + DAY, plan="mon 04:00:00")
    assert not hw.running(mem) and mem.served_due_ts == DUE + DAY
    assert hw.running(run(mem, DUE + 8 * DAY, 45.0, due=DUE + 8 * DAY, plan="mon 04:00:00"))


def test_a_due_time_from_a_clock_that_ran_ahead_does_not_stop_the_runs():
    """Started without the network, the clock stood years ahead: the runs up to then would all have been "served"."""
    mem = replace(run(hw.HotWaterMemory(), DUE), served_due_ts=DUE + 3650 * DAY)
    mem = run(mem, DUE + DAY + 60, 45.0, due=DUE + DAY)
    assert not hw.running(mem) and mem.served_due_ts == DUE + DAY
    assert hw.running(run(mem, DUE + 2 * DAY, 45.0, due=DUE + 2 * DAY))


def test_the_run_ends_after_an_hour_hot():
    mem = started(45.0)
    t0 = mem.started_ts
    mem = go(mem, t0 + 540, 45.0, due=t0)
    mem = go(mem, t0 + 600, 61.0, due=t0)
    mem = go(mem, t0 + 600 + 3599, 62.0, due=t0)
    assert hw.running(mem)
    mem = run(mem, t0 + 600 + 3600, 60.0, due=t0)
    assert not hw.running(mem)
    assert (mem.last_result, mem.last_peak_c, mem.last_start_ts) == (hw.RESULT_HOT, 62.0, t0)
    assert (mem.started_ts, mem.hot_since_ts, mem.peak_c, mem.seen_ts) == (None, None, None, None)
    assert not hw.running(run(mem, t0 + 4300, 40.0, due=t0))  # once per due time


def test_a_reading_from_before_the_run_does_not_count():
    """ebusd may show a value read hours ago, a cylinder hot from the sun at noon: only what is read in the run counts."""
    mem = started(63.0)
    t0 = mem.started_ts
    mem = go(mem, t0 + hw.LEGIONELLA_SETTLE_S - 1, 63.0, due=t0)
    assert mem.peak_c is None and mem.hot_since_ts is None
    mem = go(mem, t0 + 7200, 45.0, due=t0)
    assert (mem.last_result, mem.last_peak_c) == (hw.RESULT_TOO_COLD, 45.0)


def test_it_ends_after_two_hours_at_the_latest():
    mem = started(45.0)
    t0 = mem.started_ts
    mem = go(mem, t0 + 7199, 45.0, due=t0)
    assert hw.running(mem)
    mem = run(mem, t0 + 7200, 45.0, due=t0)
    assert not hw.running(mem) and mem.last_result == hw.RESULT_TOO_COLD and mem.last_peak_c == 45.0


def test_hot_but_not_for_an_hour_counts_as_hot():
    mem = started(45.0)
    t0 = mem.started_ts
    mem = go(go(mem, t0 + 7000, 45.0, due=t0), t0 + 7200, 63.0, due=t0)
    assert mem.last_result == hw.RESULT_HOT


@pytest.mark.parametrize("dip", [59.9, None])
def test_a_dip_or_a_dropout_starts_the_hour_again(dip):
    mem = started(61.0)
    t0 = mem.started_ts
    mem = go(mem, t0 + 1740, 61.0, due=t0)
    assert mem.hot_since_ts is not None
    mem = run(mem, t0 + 1800, dip, due=t0)
    assert mem.hot_since_ts is None and mem.peak_c == 61.0
    mem = go(mem, t0 + 1860, 61.0, due=t0)
    mem = go(mem, t0 + 1860 + 3599, 61.0, due=t0)
    assert hw.running(mem)
    assert not hw.running(run(mem, t0 + 1860 + 3600, 61.0, due=t0))


@pytest.mark.parametrize("cyl", [45.0, 61.0, None])
def test_a_run_nobody_watched_begins_again(cyl):
    """Home Assistant down, nothing sent or only observing in the middle of it: whether it heated, nobody saw."""
    mem = started(cyl)
    t0 = mem.started_ts
    mem = go(mem, t0 + 1800, cyl, due=t0)
    mem = run(mem, t0 + 9000, cyl, due=t0)
    assert hw.running(mem) and mem.started_ts == t0 + 9000
    assert mem.hot_since_ts is None and mem.peak_c is None
    assert hw.running(go(mem, t0 + 9000 + 3000, cyl, due=t0))


def test_without_a_sensor_two_hours_unmeasured_and_no_retry():
    mem = started()
    t0 = mem.started_ts
    mem = go(mem, t0 + 7200, due=t0)
    assert not hw.running(mem) and mem.last_result == hw.RESULT_UNMEASURED and mem.last_peak_c is None
    assert not hw.running(run(mem, t0 + 3 * DAY, due=t0))


MONDAY = at(2026, 12, 14, 18, 30)


def test_too_cold_is_tried_again_every_day_at_the_chosen_time_until_hot():
    """Not at the time of the last run: one made up at 18:30 brought hot water every evening (review 27.12.2026)."""
    mem = hw.HotWaterMemory(served_due_ts=ts(2026, 12, 7, 4), plan="daily 04:00:00")
    due = lambda now: hw.due(mem, now, "mon", AT)  # noqa: E731
    assert due(MONDAY) == ts(2026, 12, 14, 4)
    t0 = MONDAY.timestamp()
    mem = run(mem, t0, 45.0, due=due(MONDAY))
    mem = go(mem, t0 + 7200, 45.0, due=due(MONDAY))
    assert mem.last_result == hw.RESULT_TOO_COLD
    early, retry = at(2026, 12, 15, 3, 59), at(2026, 12, 15, 4, 0)
    assert not hw.running(run(mem, early.timestamp(), 45.0, due=due(early)))
    mem = run(mem, retry.timestamp(), 45.0, due=due(retry))
    assert hw.running(mem)
    mem = go(mem, retry.timestamp() + 7200, 61.0, due=due(retry))
    assert mem.last_result == hw.RESULT_HOT
    wednesday = at(2026, 12, 16, 12, 0)
    assert due(wednesday) == ts(2026, 12, 14, 4)
    assert not hw.running(run(mem, wednesday.timestamp(), 45.0, due=due(wednesday)))
    monday = at(2026, 12, 21, 4, 0)
    assert hw.running(run(mem, monday.timestamp(), 45.0, due=due(monday)))


def test_another_time_starts_no_retry_at_once_either():
    mem = hw.HotWaterMemory(served_due_ts=DUE, plan="daily 04:00:00", last_start_ts=DUE, last_result=hw.RESULT_TOO_COLD)
    mem = run(mem, DUE + DAY + 60, 45.0, due=DUE + DAY, plan="daily 22:00:00")
    assert not hw.running(run(mem, DUE + DAY + 120, 45.0, due=DUE + DAY, plan="daily 22:00:00"))


def test_a_retry_without_a_reading_leaves_it_too_cold():
    """It has not been hot since: the daily retry and the notice stay."""
    mem = replace(started(), last_result=hw.RESULT_TOO_COLD, last_peak_c=52.0)
    t0 = mem.started_ts
    mem = go(mem, t0 + 7200, due=t0)
    assert (mem.last_result, mem.last_peak_c, mem.last_start_ts) == (hw.RESULT_TOO_COLD, 52.0, t0)


def test_not_active_freezes_and_the_missed_run_is_made_up():
    mem = run(hw.HotWaterMemory(), DUE)
    frozen = run(mem, DUE + DAY + 5, 40.0, due=DUE + DAY, active=False)
    assert frozen == mem
    assert hw.running(run(frozen, DUE + 2 * DAY, 40.0, due=DUE + DAY))
    running_now = started(45.0)
    assert run(running_now, running_now.started_ts + 9000, 45.0, active=False) == running_now


def test_off_clears_everything():
    mem = replace(started(45.0), last_result=hw.RESULT_TOO_COLD)
    assert run(mem, DUE + 2 * DAY, 45.0, due=None) == hw.HotWaterMemory()
    assert run(mem, DUE + 2 * DAY, 45.0, due=None, active=False) == hw.HotWaterMemory()


def test_a_clock_set_back_does_not_stretch_the_run():
    mem = started(45.0)
    t0 = mem.started_ts
    mem = run(mem, t0 - 3600, 45.0, due=t0)
    assert mem.started_ts == t0 - 3600


def test_storage_round_trip_and_junk():
    mem = replace(started(61.0), last_start_ts=1.0, last_peak_c=50.0, last_result=hw.RESULT_TOO_COLD)
    # when it was last watched is not stored: after a restart a run in progress begins again
    assert hw.HotWaterMemory.from_storage(mem.to_storage()) == replace(mem, seen_ts=None)
    for junk in (None, 5, "x", [], {}):
        assert hw.HotWaterMemory.from_storage(junk) == hw.HotWaterMemory()
    junk = {"served_due_ts": "a", "started_ts": float("nan"), "peak_c": float("inf"), "last_result": "boiling"}
    assert hw.HotWaterMemory.from_storage(junk) == hw.HotWaterMemory()


@pytest.mark.parametrize(
    "running,has_schedule,schedule_on,standby,expected",
    [
        (True, True, False, False, (False, None, "legionella_run")),
        (False, True, False, True, (True, 50.0, "schedule_off")),
        (False, True, True, False, (False, 50.0, "schedule_on")),
        (False, True, None, False, (False, 50.0, "allowed")),
        (False, False, None, False, (True, 50.0, "standby_off")),
        (False, False, None, True, (False, 50.0, "allowed")),
    ],
)
def test_plan(running, has_schedule, schedule_on, standby, expected):
    assert hw.plan(running, schedule_on, standby, 50.0, has_schedule=has_schedule) == expected


# ------------------------------------------------------------------ in the boiler control
SCHEDULED = replace(PARAMS, boiler_hot_water_schedule=True, boiler_hot_water_temp=50.0, boiler_legionella_day="daily")


def cycle(mem=None, *, params=SCHEDULED, mode="active", schedule_on=True, due=NOW - 100.0, cyl=45.0, now=NOW, **kw):
    given = inp([rr()], mode=mode, params=params, now=now, **kw)
    given = replace(given, hot_water_due_ts=due, hot_water_schedule_on=schedule_on, cylinder_c=cyl)
    return decide(given, mem if mem is not None else BoilerMemory())


def waiting(**kw) -> BoilerMemory:
    """A run is due: the last one served lies before the due time."""
    return BoilerMemory(hot_water=hw.HotWaterMemory(served_due_ts=NOW - DAY, plan="daily 04:00:00"), **kw)


def fields(cmd):
    """(hwctempdesired, disablehwcload) of the SetMode sent."""
    parts = cmd.payload.split(";")
    return parts[2], parts[6]


def test_without_an_option_the_payload_is_as_before():
    cmd, mem = decide(inp([rr()], mode="active"), BoilerMemory())
    assert cmd.payload == "auto;44.0;-;-;0;0;0;0;0;0"
    assert mem.hot_water == hw.HotWaterMemory() and cmd.hot_water_plan == "allowed"
    assert payload(44.0, False) == "auto;44.0;-;-;0;0;0;0;0;0"
    assert payload(44.0, False, True, 50.0) == "auto;44.0;50.0;-;0;0;1;0;0;0"


@pytest.mark.parametrize(
    "schedule_on,load,state", [(True, "0", "schedule_on"), (False, "1", "schedule_off"), (None, "0", "allowed")]
)
def test_the_schedule_and_the_everyday_temperature(schedule_on, load, state):
    cmd, _ = cycle(schedule_on=schedule_on)
    assert fields(cmd) == ("50.0", load) and cmd.hot_water_plan == state
    assert cmd.payload.split(";")[5] == "0"  # tapping is never disabled


def test_the_schedule_decides_instead_of_the_switch():
    assert fields(cycle(params=replace(SCHEDULED, boiler_hot_water_standby=False))[0])[1] == "0"


def test_a_run_overrides_schedule_switch_and_temperature():
    params = replace(SCHEDULED, boiler_hot_water_standby=False)
    cmd, mem = cycle(waiting(), params=params, schedule_on=False)
    assert fields(cmd) == ("-", "0") and cmd.hot_water_plan == "legionella_run"
    assert hw.running(mem.hot_water)


def test_a_run_works_in_summer_mode():
    cmd, _ = cycle(waiting(), schedule_on=False, op="off", advice="none")
    assert cmd.reason == "summer_mode" and fields(cmd) == ("-", "0")


def test_observe_only_does_not_step_the_run():
    mem = waiting()
    cmd, after = cycle(mem, mode="shadow", schedule_on=False)
    assert after.hot_water == mem.hot_water and cmd.hot_water_plan == "schedule_off"


@pytest.mark.parametrize("kw", [{"available": False}, {"safety": "fallback"}, {"mode": "off"}])
def test_hands_off_and_off_step_nothing(kw):
    mem = waiting()
    cmd, after = cycle(mem, **kw)
    assert after.hot_water == mem.hot_water and cmd.hot_water_plan is None


def test_the_command_carries_the_last_run_only_with_a_day_chosen():
    done = hw.HotWaterMemory(served_due_ts=NOW, last_start_ts=NOW - 8000, last_peak_c=55.0, last_result="too_cold")
    cmd, _ = cycle(BoilerMemory(hot_water=done))
    assert cmd.legionella_chosen
    assert (cmd.legionella_last_run_ts, cmd.legionella_last_peak_c, cmd.legionella_last_result) == (NOW - 8000, 55.0, "too_cold")
    off, mem = cycle(BoilerMemory(hot_water=done), params=PARAMS, due=None)
    assert not off.legionella_chosen and off.legionella_last_result is None and mem.hot_water == hw.HotWaterMemory()


def test_a_boiler_through_entities_is_told_nothing_about_hot_water():
    given = replace(inp([rr()], mode="active", params=replace(SCHEDULED, boiler_hot_water_standby=False)), hot_water_ours=False)
    cmd, mem = decide(given, BoilerMemory())
    assert cmd.hot_water_plan is None and cmd.payload.split(";")[2] == "-" and mem.hot_water == hw.HotWaterMemory()


def test_the_memory_is_stored_and_a_reset_of_the_learning_keeps_it():
    mem = waiting()
    mem = replace(mem, hot_water=replace(mem.hot_water, started_ts=NOW, peak_c=61.0))
    assert BoilerMemory.from_storage(mem.to_storage()).hot_water == mem.hot_water
    assert BoilerMemory.from_storage({"offset_k": 1.0}).hot_water == hw.HotWaterMemory()
    assert learning.reset(mem).hot_water == mem.hot_water
    assert learning.reset(mem, ["wohnzimmer"]).hot_water == mem.hot_water
