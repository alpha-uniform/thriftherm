"""The balancing run (plan Abgleich §6): one night, the flow narrowed down by halves to the least the rooms hold."""

from __future__ import annotations

from dataclasses import replace

import pytest

from custom_components.thriftherm.engines import balancing_run as br
from custom_components.thriftherm.engines import boiler_load as load
from custom_components.thriftherm.engines.boiler_load import LoadLine
from custom_components.thriftherm.engines.boiler_memory import BoilerMemory, correction

from .conftest import room_result

NOW = 80_000_000.0
MIN = 60.0
COMFORT = {"bad": 21.0, "wohnen": 20.0, "kueche": 20.0}


def _rooms(temps=None, *, reason="balancing_run", trend=0.0, window=()):
    temps = temps or {k: v for k, v in COMFORT.items()}
    return tuple(
        room_result(k, COMFORT[k], t, target_reason=reason, trend_k_per_h=trend, window_open=k in window)
        for k, t in temps.items()
    )


def _inp(now=NOW, *, rooms=None, hour=22.5, outdoor=2.0, normal=50.0, **kw):
    base = dict(now_ts=now, local_hour=hour, free_night=True, rooms=rooms if rooms is not None else _rooms(),
                comfort=COMFORT, outdoor_c=outdoor, hot_water=False, frost=False, boiler_ok=True, control_active=True,
                heating_season=True, normal_flow_c=normal, flow_min_c=30.0, flow_max_c=70.0, away=False, load_class=None)
    return br.Inputs(**{**base, **kw})


def _started(**kw):
    return br.start(br.Run(), _inp(**kw), tuple(COMFORT), NOW + 9 * 3600, free_day_only=False)


@pytest.mark.parametrize(("change", "reason"), [
    ({"control_active": False}, "boiler_control_not_active"),
    ({"heating_season": False}, "not_heating_season"),
    ({"outdoor_c": None}, "outdoor_unknown"),
    ({"rooms": _rooms(window=("bad",))}, "window_open"),
    ({"boiler_ok": False}, "boiler_fault"),
    ({"normal_flow_c": 31.0}, "flow_at_minimum"),
    ({"rooms": _rooms({"bad": None, "wohnen": 20.0, "kueche": 20.0})}, "temperature_missing"),  # audit 2026-12
    ({"boiler_blocked_by_mode": True}, "mode_heat_pump_only"),
])
def test_a_start_that_cannot_run_says_why(change, reason):
    run = _started(**change)
    assert (run.phase, run.reason) == (br.IDLE, reason)


def test_too_few_rooms_cannot_run():
    run = br.start(br.Run(), _inp(), ("bad",), NOW + 9 * 3600, free_day_only=False)
    assert (run.phase, run.reason) == (br.IDLE, "too_few_rooms")


def test_pressed_by_day_it_waits_for_the_night_and_optionally_for_one_before_a_free_day():
    run = _started(hour=15.0)
    assert run.phase == br.WAITING
    run, out = br.step(run, _inp(NOW + 3600, hour=16.0))
    assert run.phase == br.WAITING and out.flow_c is None and out.targets == {}
    run, out = br.step(run, _inp(NOW + 7 * 3600, hour=22.0))
    assert run.phase == br.PREPARING and out.targets == COMFORT and out.learning_paused
    picky = br.start(br.Run(), _inp(hour=22.5, free_night=False), tuple(COMFORT), NOW + 9 * 3600, free_day_only=True)
    assert picky.phase == br.WAITING  # tonight is followed by a working day
    picky, _ = br.step(picky, _inp(NOW + 86_400, hour=22.5, free_night=True))
    assert picky.phase == br.PREPARING


def _settled(run=None, now=NOW):
    run = run or _started()
    run, _ = br.step(run, _inp(now))
    run, out = br.step(run, _inp(now + 31 * MIN))
    return run, out, now + 31 * MIN


def test_once_the_rooms_hold_their_comfort_half_an_hour_the_first_stage_tests_the_middle():
    run, out, _ = _settled()
    assert run.phase == br.STEPPING and (run.hi_c, run.lo_c) == (50.0, 30.0)
    assert out.flow_c == 40.0 and out.targets == COMFORT and not out.valves_limited


def test_rooms_not_settling_within_two_hours_end_the_run():
    run = _started()
    cold = _rooms({"bad": 19.0, "wohnen": 20.0, "kueche": 20.0})
    run, _ = br.step(run, _inp(NOW, rooms=cold))
    run, out = br.step(run, _inp(NOW + 121 * MIN, rooms=cold))
    assert (run.phase, run.reason) == (br.IDLE, "not_settled") and out.targets == {} and out.result is None


def _stage(run, now, temps=None, trend=0.0):
    rooms = _rooms(temps, trend=trend)
    run, _ = br.step(run, _inp(now + 45 * MIN, rooms=rooms))
    return br.step(run, _inp(now + 91 * MIN, rooms=rooms)), now + 91 * MIN


def test_four_stages_narrow_the_flow_by_halves_and_the_room_that_failed_is_the_critical_one():
    run, _, now = _settled()
    (run, out), now = _stage(run, now)  # 40 held: the upper bound comes down
    assert (run.hi_c, run.lo_c, out.flow_c) == (40.0, 30.0, 35.0)
    (run, out), now = _stage(run, now, {"bad": 20.4, "wohnen": 20.0, "kueche": 20.0}, trend=-0.3)  # 35: the bath fails
    assert (run.hi_c, run.lo_c, run.critical) == (40.0, 35.0, "bad") and out.flow_c == 37.5
    (run, out), now = _stage(run, now)  # 37.5 held
    assert (run.hi_c, run.lo_c, out.flow_c) == (37.5, 35.0, 36.5)
    (run, out), now = _stage(run, now)  # 36.5 held: four stages, done narrowing
    assert run.phase == br.RECOVERING and out.flow_c == 38.5  # what held, and two degrees more to get back
    run, out = br.step(run, _inp(now + 10 * MIN))
    assert run.phase == br.IDLE and run.reason == "done" and out.targets == {}
    assert out.result == {"flow_c": 36.5, "critical": "bad", "outdoor_c": 2.0, "stages": 4, "ts": now + 10 * MIN, "class": None}
    assert run.log[-1]["result"] == out.result


@pytest.mark.parametrize(("change", "reason"), [
    ({"rooms": _rooms(window=("wohnen",))}, "window_open"),
    ({"hot_water": True}, "hot_water"),
    ({"rooms": _rooms(reason="override")}, "target_changed"),
    ({"frost": True}, "frost"),
    ({"rooms": _rooms({"bad": 19.9, "wohnen": 20.0, "kueche": 20.0})}, "too_cold"),
    ({"boiler_ok": False}, "boiler_fault"),
    ({"control_active": False}, "boiler_control_not_active"),
    ({"outdoor_c": 5.5}, "weather_changed"),
    # audit 2026-12: a room nothing measures counted as at its target, and a stage with it lowered what "held"
    ({"rooms": _rooms({"bad": None, "wohnen": 20.0, "kueche": 20.0})}, "temperature_missing"),
    ({"boiler_blocked_by_mode": True}, "mode_heat_pump_only"),
])
def test_anything_that_disturbs_the_run_ends_it_at_once_and_nothing_is_taken(change, reason):
    run, _, now = _settled()
    run, out = br.step(run, _inp(now + 10 * MIN, **change))
    assert (run.phase, run.reason) == (br.IDLE, reason)
    assert out.targets == {} and out.flow_c is None and out.result is None and not out.learning_paused


def test_a_limit_found_before_a_disturbance_is_taken():
    run, _, now = _settled()
    (run, _), now = _stage(run, now, {"bad": 20.4, "wohnen": 20.0, "kueche": 20.0}, trend=-0.3)  # 40 fails
    run, out = br.step(run, _inp(now + 5 * MIN, hot_water=True))
    assert run.reason == "hot_water" and out.result["flow_c"] == 50.0 and out.result["critical"] == "bad"


def test_the_end_time_and_the_stop_button_end_it():
    run, _, now = _settled()
    run, out = br.step(run, _inp(NOW + 9 * 3600 + 1))
    assert (run.phase, run.reason, out.result) == (br.IDLE, "time_up", None)
    run, _, _ = _settled()
    assert br.stop(run, NOW).reason == "stopped" and br.stop(run, NOW).phase == br.IDLE
    assert br.stop(br.Run(), NOW) == br.Run()  # nothing running: nothing to stop


def test_only_the_last_three_runs_are_kept_and_they_survive_a_restart():
    run = br.Run(log=tuple({"ts": float(i), "reason": "done"} for i in range(5)))
    run = br.stop(replace(run, phase=br.STEPPING, rooms=tuple(COMFORT)), NOW)
    assert len(run.log) == br.LOG_KEPT and run.log[-1]["reason"] == "stopped"
    back = br.Run.from_storage(run.to_storage())
    assert back.log == run.log and back.phase == br.IDLE  # a run under way is not kept: a restart ends it
    assert br.Run.from_storage({"log": "x"}) == br.Run()


# ------------------------------------------------------------------ what the result does to the lines (§6.4)
def test_the_result_sets_the_level_of_the_critical_room_on_trial_and_caps_the_others():
    cls = load.CLASS_MAJORITY
    lines = {f"{cls}:bad": LoadLine(level_k=6.0, slope_k=1.0, hours=10.0), f"{cls}:wohnen": LoadLine(level_k=9.0, hours=10.0),
             f"{cls}:kueche": LoadLine(level_k=1.0, hours=10.0)}
    mem = replace(BoilerMemory(), lines=lines)
    curve = 45.0
    result = {"flow_c": 49.0, "critical": "bad", "outdoor_c": 2.0, "stages": 4, "ts": NOW}
    after = br.apply_result(mem, result, curve, cls)
    bad = after.lines[f"{cls}:bad"]
    assert correction(after, 2.0, f"{cls}:bad") == pytest.approx(49.0 - 45.0 + br.RESULT_RESERVE_K)
    assert bad.slope_k == 1.0 and bad.trial == (None, 6.0, 1.0) and bad.probe_trial
    assert bad.holds == ((0, 2.0, 4.0, NOW),) and bad.probe_fine == ()
    assert correction(after, 2.0, f"{cls}:wohnen") == pytest.approx(4.5)  # was 9: capped at the critical room's
    assert after.lines[f"{cls}:kueche"].level_k == 1.0  # below it: as it was
    assert after.last_adjust_reason == "balancing_run"


def test_a_run_that_waited_begins_in_a_free_night_and_gives_up_after_a_week():
    picky = br.start(br.Run(), _inp(hour=12.0), tuple(COMFORT), None, free_day_only=True)
    later = NOW + 3 * 86_400
    run, _ = br.step(picky, _inp(later, hour=22.5))
    assert run.phase == br.PREPARING and run.until_ts == pytest.approx(later + br.LONGEST_S)
    never, _ = br.step(picky, _inp(NOW + br.WAIT_MAX_S + 60, hour=22.5, free_night=False))
    assert (never.phase, never.reason) == (br.IDLE, "no_night")


def test_a_change_by_hand_ends_it_from_outside_the_cycle_and_takes_nothing():
    run, _, _ = _settled()
    ended = br.end(run, NOW, "target_changed")
    assert (ended.phase, ended.reason) == (br.IDLE, "target_changed") and "result" not in ended.log[-1]


# ------------------------------------------------------------------ review 27.11. (Fable)
def test_a_room_above_its_target_holds_even_while_it_falls_back_to_it():
    """A thermostat that shut above the target lets the room fall: that is no flow too low."""
    run, _, now = _settled()
    warm = {"bad": 21.1, "wohnen": 20.0, "kueche": 20.0}
    (run, _), _ = _stage(run, now, warm, trend=-0.15)
    assert run.hi_c == 40.0 and not run.failed


def test_rooms_above_their_comfort_count_as_settled():
    run = _started()
    warm = _rooms({"bad": 21.6, "wohnen": 20.0, "kueche": 20.0})
    run, _ = br.step(run, _inp(NOW, rooms=warm))
    run, _ = br.step(run, _inp(NOW + 31 * MIN, rooms=warm))
    assert run.phase == br.STEPPING


def test_an_end_asked_for_holds_and_without_one_the_run_takes_as_long_as_it_needs():
    """Decided 01.12.2026: a run without an end asked for runs until it is done, into the morning if need be; its rooms
    keep their comfort over the setback meanwhile. Its own phases bound it (preparation, four stages, recovery)."""
    run = br.start(br.Run(), _inp(hour=23.5), tuple(COMFORT), NOW + 5.5 * 3600, free_day_only=False)
    assert run.until_ts == NOW + 5.5 * 3600  # 05:00 asked for: 05:00, not nine hours on
    waited = br.start(br.Run(), _inp(hour=12.0), tuple(COMFORT), None, free_day_only=False)
    begun, _ = br.step(waited, _inp(NOW + 10 * 3600, hour=22.0))
    assert begun.phase == br.PREPARING and begun.until_ts == pytest.approx(NOW + 10 * 3600 + br.LONGEST_S)
    assert br.LONGEST_S > br.SETTLE_MAX_S + br.STAGES * br.STAGE_S + br.RECOVER_MAX_S  # its phases end it first
    stepping, _, now = _settled(br.start(br.Run(), _inp(hour=2.5), tuple(COMFORT), None, free_day_only=False))
    later, _ = br.step(stepping, _inp(now + 89 * MIN, hour=7.5))
    assert later.phase == br.STEPPING  # past seven, the stage goes on


def test_away_holds_a_run_back():
    assert br.start(br.Run(), _inp(away=True), tuple(COMFORT), None, free_day_only=False).reason == "away"
    waiting = br.start(br.Run(), _inp(hour=12.0), tuple(COMFORT), None, free_day_only=False)
    still, _ = br.step(waiting, _inp(NOW + 10 * 3600, hour=22.5, away=True))
    assert still.phase == br.WAITING


def test_a_waiting_run_survives_a_restart_and_one_under_way_is_logged_as_ended_by_it():
    waiting = br.start(br.Run(), _inp(hour=12.0), tuple(COMFORT), None, free_day_only=True)
    back = br.Run.from_storage(waiting.to_storage())
    assert (back.phase, back.rooms, back.free_day_only) == (br.WAITING, tuple(COMFORT), True)
    run, _, _ = _settled()
    restarted = br.Run.from_storage(run.to_storage())
    assert restarted.phase == br.IDLE and restarted.log[-1]["reason"] == "restart"


def test_the_result_stays_within_the_limit_of_a_correction_and_keeps_the_class_it_was_measured_in():
    cls = load.CLASS_FEW
    lines = {f"{cls}:bad": LoadLine(level_k=2.0, hours=10.0), f"{cls}:wohnen": LoadLine(level_k=3.0, hours=10.0)}
    result = {"flow_c": 31.5, "critical": None, "outdoor_c": -5.0, "stages": 4, "ts": NOW, "class": cls}
    after = br.apply_result(replace(BoilerMemory(), lines=lines), result, 50.0, load.CLASS_MAJORITY, setter="bad")
    assert after.lines[f"{cls}:bad"].level_k == -10.0 and after.lines[f"{cls}:wohnen"].level_k == -10.0
    assert f"{load.CLASS_MAJORITY}:bad" not in after.lines


def test_a_result_taken_back_is_a_first_take_back_not_a_second():
    """Its band is no probe's: a run's limit taken back gives half-degree steps there, not a week's wait."""
    cls = load.CLASS_MAJORITY
    mem = replace(BoilerMemory(), lines={f"{cls}:bad": LoadLine(level_k=6.0, hours=10.0)})
    result = {"flow_c": 49.0, "critical": "bad", "outdoor_c": 2.0, "stages": 4, "ts": NOW}
    assert br.apply_result(mem, result, 45.0, cls).lines[f"{cls}:bad"].probe_fine == ()


def test_the_stepping_records_the_load_class_it_measures_in():
    run = _started()
    run, _ = br.step(run, _inp(NOW, load_class="few"))
    run, _ = br.step(run, _inp(NOW + 31 * MIN, load_class="few"))
    assert run.phase == br.STEPPING and run.load_class == "few"


@pytest.mark.parametrize(("trend", "settles"), [(0.2, True), (0.0, True), (-0.2, False), (None, False)])
def test_a_room_short_of_its_comfort_that_no_longer_falls_counts_as_settled(trend, settles):
    """Night of 2026-11-30: the bath climbed 0.3 K an hour, from 0.7 to 0.3 below its comfort, and never came within
    0.2 K: two hours later the run ended without a stage. Holding, as by hand (all valves open, the flow lowered until
    the room no longer holds), is a room that does not fall, close to its target."""
    run = _started()
    rooms = _rooms({"bad": 20.6, "wohnen": 20.0, "kueche": 20.0})
    short = tuple(replace(r, trend_k_per_h=trend) if r.key == "bad" else r for r in rooms)
    run, _ = br.step(run, _inp(NOW, rooms=short))
    run, _ = br.step(run, _inp(NOW + 31 * MIN, rooms=short))
    assert (run.phase == br.STEPPING) is settles


def test_started_at_once_it_begins_without_waiting_for_the_night():
    run = br.start(br.Run(), _inp(hour=19.5), tuple(COMFORT), None, free_day_only=False, at_once=True)
    assert run.phase == br.PREPARING and run.until_ts == NOW + br.LONGEST_S
    refused = br.start(br.Run(), _inp(hour=19.5, away=True), tuple(COMFORT), None, free_day_only=False, at_once=True)
    assert refused.reason == "away"


def test_rooms_still_warming_up_from_cold_may_prepare_longer_and_the_stages_keep_their_time():
    run = br.start(br.Run(), _inp(hour=19.5), tuple(COMFORT), None, free_day_only=False, at_once=True)
    cold = _rooms({"bad": 19.0, "wohnen": 19.0, "kueche": 19.0}, trend=0.3)
    run, _ = br.step(run, _inp(NOW, rooms=cold))
    run, _ = br.step(run, _inp(NOW + 3 * 3600, rooms=cold))
    assert run.phase == br.PREPARING  # still rising: no reason to give up
    stuck = _rooms({"bad": 19.0, "wohnen": 20.0, "kueche": 20.0}, trend=0.0)
    gave_up, _ = br.step(run, _inp(NOW + 3 * 3600 + 60, rooms=stuck))
    assert (gave_up.phase, gave_up.reason) == (br.IDLE, "not_settled")
    t = NOW + 4 * 3600
    run, _ = br.step(run, _inp(t))
    run, _ = br.step(run, _inp(t + 31 * MIN))
    assert run.phase == br.STEPPING and run.until_ts >= t + 31 * MIN + br.STAGES * br.STAGE_S + br.RECOVER_MAX_S
    late, _ = br.step(br.start(br.Run(), _inp(hour=19.5), tuple(COMFORT), None, False, at_once=True),
                      _inp(NOW + br.PREPARE_MAX_S, rooms=cold))
    assert (late.phase, late.reason) == (br.IDLE, "not_settled")  # rising or not, six hours are enough


def test_a_room_that_reached_its_comfort_and_swings_just_below_it_with_its_thermostat_holds():
    swing = dict(COMFORT)
    run = _started()
    run, _ = br.step(run, _inp(NOW))  # every room at its comfort once
    low = {k: (v - 0.4 if k == "wohnen" else v) for k, v in swing.items()}
    run, _ = br.step(run, _inp(NOW + 10 * MIN, rooms=_rooms(low, trend=-0.03)))
    run, _ = br.step(run, _inp(NOW + 31 * MIN, rooms=_rooms(low, trend=-0.03)))
    assert run.phase == br.STEPPING  # evening of 2026-12-05: the living room swung 19.6 to 20.4 around its 20
    never = br.start(br.Run(), _inp(hour=22.5, rooms=_rooms(low, trend=-0.03)), tuple(COMFORT), None, False)
    never, _ = br.step(never, _inp(NOW + 31 * MIN, rooms=_rooms(low, trend=-0.03)))
    assert never.phase == br.PREPARING  # one that never got there and falls does not
