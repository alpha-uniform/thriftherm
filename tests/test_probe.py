"""The probe in the running learning (plan Abgleich §5.2): a quiet line comes down until the room no longer holds."""

from __future__ import annotations

from dataclasses import replace

import pytest

from custom_components.thriftherm.engines import boiler_learning as learning
from custom_components.thriftherm.engines import boiler_load as load
from custom_components.thriftherm.engines.boiler_load import LoadLine
from custom_components.thriftherm.engines.boiler_memory import BoilerInputs, BoilerMemory, correction

from .conftest import PARAMS, room_result

NOW = 50_000_000.0
DAY = 86_400.0
CELL = "single:badezimmer"


def _inp(rooms=None, *, outdoor=5.0, now=NOW, learning_allowed=True):
    rooms = rooms if rooms is not None else [room_result("badezimmer", 21.0, 21.0, demand=0.0, boiler_call="idle")]
    return BoilerInputs(now, "active", "auto", "ok", True, tuple(rooms), (), "boiler", outdoor, PARAMS,
                        learning_allowed=learning_allowed)


def _quiet(line=None, *, since=NOW - DAY - 60, band=5, **mem):
    line = line or LoadLine(level_k=4.0, slope_k=1.0, hours=30.0)
    line = replace(line, quiet_since_ts=since, quiet_lag_h=line.lag_hours, quiet_band=band,
                   quiet_hours=line.hours - learning.PROBE_QUIET_HOURS)
    return replace(BoilerMemory(), lines={CELL: line}, class_in_use="single", cell_rooms=("badezimmer",),
                   state="heat", state_since_ts=NOW - 2 * DAY, last_flow=50.0, **mem)


def test_a_line_quiet_for_a_day_comes_down_one_kelvin_in_its_level_only_on_trial():
    mem = learning.probe(_inp(), _quiet(), CELL)
    line = mem.lines[CELL]
    assert (line.level_k, line.slope_k) == (3.0, 1.0)  # the slope stays: one outdoor temperature says nothing of it
    assert line.trial == (None, 4.0, 1.0) and line.probe_trial
    assert mem.last_adjust_reason == "probe" and mem.adjustment_steps == (-1.0,)


@pytest.mark.parametrize("change", [
    {"since": NOW - DAY + 600},  # not a day yet
    {"line": LoadLine(level_k=4.0, hours=30.0, trial=(None, 5.0, 0.0), last_step_ts=NOW - 7200)},  # a trial runs
    {"line": LoadLine(level_k=4.0, hours=30.0, no_less_ts=NOW - 3600)},  # less hurt within the day
    {"band": 0},  # another outdoor band than now: the quiet was another weather's
])
def test_no_probe_without_a_quiet_day_in_this_weather(change):
    mem = _quiet(**change)
    assert learning.probe(_inp(), mem, CELL) is mem


def test_no_probe_while_a_room_lags_at_the_boilers_limit_or_while_learning_waits():
    lag = room_result("badezimmer", 21.0, 20.5, demand=0.3, boiler_call="calling", trend_k_per_h=0.0, calling_s=7200.0,
                      target_steady_s=20000.0)
    mem = _quiet()
    assert learning.probe(_inp([lag]), mem, CELL) is mem
    assert learning.probe(_inp(), mem, CELL, limited=True) is mem
    assert learning.probe(_inp(learning_allowed=False), mem, CELL) is mem
    assert learning.probe(_inp(), mem, None) is mem and learning.probe(_inp(), mem, "single") is mem


def test_no_probe_where_the_flow_is_at_its_minimum_already():
    low = LoadLine(level_k=-10.0, hours=30.0)
    mem = _quiet(low)
    assert learning.probe(_inp(outdoor=14.0), mem, CELL).adjustments == ()


def test_after_a_probe_was_taken_back_the_steps_are_half_a_kelvin_and_wait_two_days():
    line = LoadLine(level_k=4.0, hours=30.0, probe_fine=(5,))
    assert learning.probe(_inp(), _quiet(line), CELL).lines[CELL].level_k == 4.0  # one day is not enough
    mem = learning.probe(_inp(), _quiet(line, since=NOW - 2 * DAY - 60), CELL)
    assert mem.lines[CELL].level_k == 3.5
    # another band has its own: a whole kelvin there
    other = learning.probe(_inp(outdoor=-3.0), _quiet(line, band=-5), CELL)
    assert other.lines[CELL].level_k + other.lines[CELL].slope_k * 0 == pytest.approx(3.0)


def test_the_quiet_starts_over_with_a_lag_a_step_or_another_band():
    mem = _quiet()
    lagged = replace(mem, lines={CELL: replace(mem.lines[CELL], lag_hours=0.5)})
    assert learning.follow_quiet(_inp(), lagged, CELL).lines[CELL].quiet_since_ts == NOW
    stepped = replace(mem, lines={CELL: replace(mem.lines[CELL], last_step_ts=NOW - 600)})
    assert learning.follow_quiet(_inp(), stepped, CELL).lines[CELL].quiet_since_ts == NOW
    colder = learning.follow_quiet(_inp(outdoor=-1.0), mem, CELL).lines[CELL]
    assert (colder.quiet_since_ts, colder.quiet_band) == (NOW, -5)
    same = learning.follow_quiet(_inp(), mem, CELL)
    assert same.lines[CELL].quiet_since_ts == NOW - DAY - 60


def _taken_back(outdoor=5.0, line=None):
    """A probe on trial, and the room lagging after it: the review takes it back."""
    mem = learning.probe(_inp(outdoor=outdoor), _quiet(line, band=load.outdoor_band(outdoor)), CELL)
    later = NOW + learning.ADJUST_COOLDOWN_UP_S + 60
    lag = room_result("badezimmer", 21.0, 20.5, demand=0.3, boiler_call="calling", trend_k_per_h=0.0, calling_s=7200.0,
                      target_steady_s=20000.0)
    burnt = replace(mem, burns=((later - 900, later - 840),))
    return learning.review_trials(_inp([lag], outdoor=outdoor, now=later), burnt, CELL)


def test_a_probe_taken_back_marks_its_band_and_keeps_where_the_room_still_held():
    mem = _taken_back()
    line = mem.lines[CELL]
    assert (line.level_k, line.slope_k, line.trial, line.probe_trial) == (4.0, 1.0, None, False)
    assert mem.last_adjust_reason == "flow_less_hurt" and line.probe_fine == (5,)
    # its band, the outdoor temperature it held at, the correction there, and when
    assert line.holds == ((5, 5.0, round(4.0 + 1.0 * 0.4, 2), NOW + learning.ADJUST_COOLDOWN_UP_S + 60),)


def test_two_holding_points_ten_kelvin_apart_set_the_slope():
    """Abgleich §2: the slope only from two outdoor bands; the line then goes through both points."""
    cold = 0.4  # cold_weight(5.0): +15 °C is 0, -10 °C is 1
    line = LoadLine(level_k=4.0, slope_k=1.0, hours=30.0, holds=((-5, -5.0, 7.0, NOW - 5 * DAY),))
    mem = _taken_back(line=line)
    after = mem.lines[CELL]
    w_cold = (15.0 - (-5.0)) / 25.0
    w_here = cold
    here = round(4.0 + 1.0 * cold, 2)
    assert after.slope_k == pytest.approx((7.0 - here) / (w_cold - w_here), abs=0.01)
    assert after.level_k + after.slope_k * w_here == pytest.approx(here, abs=0.01)
    assert mem.last_adjust_reason == "probe_hold_slope"


def test_old_or_close_holding_points_do_not_set_the_slope():
    near = LoadLine(level_k=4.0, slope_k=1.0, hours=30.0, holds=((0, 0.0, 6.0, NOW - DAY),))  # 5 K apart only
    assert _taken_back(line=near).lines[CELL].slope_k == 1.0
    old = LoadLine(level_k=4.0, slope_k=1.0, hours=30.0, holds=((-5, -5.0, 7.0, NOW - 61 * DAY),))
    assert _taken_back(line=old).lines[CELL].slope_k == 1.0


def test_the_probe_fields_survive_a_restart():
    line = LoadLine(level_k=3.0, hours=5.0, probe_trial=True, trial=(None, 4.0, 0.0), quiet_since_ts=NOW, quiet_lag_h=0.5,
                    quiet_band=5, probe_fine=(0, 5), probe_settled=(5,), holds=((5, 6.0, 3.5, NOW),))
    assert LoadLine.from_storage(line.to_storage()) == line
    assert LoadLine.from_storage({"level_k": 1.0, "holds": [[5, 6.0, "x", 1.0]], "probe_fine": ["a"]}).holds == ()


def test_the_probe_runs_in_the_learning_and_the_boiler_control_tracks_the_quiet():
    """The cycle: `learn` follows the quiet of the line that sets the flow and probes it."""
    mem = replace(_quiet(), learning_since_ts=NOW - 7200)
    after = learning.learn(_inp(), mem, [], False, CELL)
    assert after.lines[CELL].level_k == 3.0 and after.last_adjust_reason == "probe"
    assert correction(after, 5.0, CELL) == pytest.approx(3.0 + 1.0 * 0.4)


def test_a_line_far_too_high_comes_down_to_what_holds_within_ten_days_and_stays_there():
    """A closed loop of the learning alone: the room holds where the correction is 2 K or more, below it it lags. Started
    at 8 K, the probe takes a kelvin a quiet day, is taken back once the room lags, and then swings in half kelvins."""
    need = 2.0
    mem = replace(_quiet(LoadLine(level_k=8.0, slope_k=0.0, hours=30.0), since=NOW), learning_since_ts=NOW - 7200)
    holding = room_result("badezimmer", 21.0, 21.0, demand=0.0, boiler_call="idle")
    lagging = room_result("badezimmer", 21.0, 20.5, demand=0.3, boiler_call="calling", trend_k_per_h=0.0,
                          calling_s=7200.0, target_steady_s=20000.0)
    seen, now = [], NOW
    for _ in range(12 * 288):  # twelve days, a cycle every five minutes
        now += 300.0
        corr = correction(mem, 5.0, CELL)
        room = holding if corr >= need - 1e-9 else lagging
        booked = replace(mem.lines[CELL], hours=mem.lines[CELL].hours + 300.0 / 3600.0)  # it sets the flow all along
        mem = replace(mem, burns=((now - 900, now - 840),), lines={**mem.lines, CELL: booked})
        mem = learning.learn(_inp([room], now=now), mem, [], False, CELL)
        seen.append((now, correction(mem, 5.0, CELL)))
    reached = next(t for t, c in seen if c <= need + 0.5 + 1e-9)
    assert reached - NOW <= 10 * DAY
    after = [c for t, c in seen if t >= reached]
    assert min(after) >= need - 1.0 - 1e-9  # a probe below what holds lasts until it is taken back, never two
    assert need - 1e-9 <= seen[-1][1] <= need + 0.5 + 1e-9
    assert mem.lines[CELL].probe_fine == (5,) and mem.lines[CELL].probe_settled == (5,)
    # once a half-kelvin probe was taken back too, the next waits a week: the room hangs below its target seldom
    dips = [t for (t, c), (_, before) in zip(seen[1:], seen, strict=False) if c < before - 1e-9 and c < need - 1e-9]
    assert len(dips) == 2 and dips[-1] - dips[0] <= 3 * DAY


# ------------------------------------------------------------------ another room lagging (Abgleich §5.2, 27.11.)
OTHER = "single:kueche"


def test_another_room_lagging_ends_the_quiet_of_the_line_that_sets_the_flow():
    """A lower flow hurts the room that already falls behind most, not always the one that sets it."""
    mem = _quiet()
    mem = replace(mem, lines={**mem.lines, OTHER: LoadLine(hours=20.0, lag_hours=2.0)})
    mem = learning.follow_quiet(_inp(), mem, CELL)  # the class's lag hours are taken in once
    again = learning.follow_quiet(_inp(), mem, CELL)
    assert again.lines[CELL].quiet_since_ts == mem.lines[CELL].quiet_since_ts
    lagged = replace(again, lines={**again.lines, OTHER: replace(again.lines[OTHER], lag_hours=2.5)})
    assert learning.follow_quiet(_inp(now=NOW + 60), lagged, CELL).lines[CELL].quiet_since_ts == NOW + 60


def test_a_probe_is_taken_back_when_another_room_lags_after_it():
    mem = learning.probe(_inp(), _quiet(), CELL)
    later = NOW + learning.ADJUST_COOLDOWN_UP_S + 60
    kitchen = room_result("kueche", 21.0, 20.5, demand=0.3, boiler_call="calling", trend_k_per_h=0.0, calling_s=7200.0,
                          target_steady_s=20000.0)
    back = learning.review_trials(_inp([kitchen], now=later), replace(mem, burns=((later - 900, later - 840),)), CELL)
    assert back.lines[CELL].level_k == 4.0 and back.last_adjust_reason == "flow_less_hurt"


def test_a_room_lagging_with_the_flow_at_its_maximum_is_told_so():
    """A step up there is swallowed (`apply`): the room does not get there even with the most flow there is."""
    lag = room_result("badezimmer", 21.0, 20.5, demand=0.3, boiler_call="calling", trend_k_per_h=0.0, calling_s=7200.0,
                      target_steady_s=20000.0)
    on = _inp([lag])
    assert learning.held_back(on, _quiet(), CELL, asked=PARAMS.boiler_flow_max + 3.0) == "rooms_lagging_at_flow_max"
    assert learning.held_back(on, _quiet(), CELL, asked=PARAMS.boiler_flow_max - 5.0) != "rooms_lagging_at_flow_max"
    assert learning.held_back(_inp(), _quiet(), CELL, asked=PARAMS.boiler_flow_max + 3.0) is None  # nobody lags


# ------------------------------------------------------------------ review 27.11. (Fable)
def test_a_slope_cut_at_its_limit_keeps_the_line_through_where_the_room_just_held():
    line = LoadLine(level_k=5.6, slope_k=1.0, hours=30.0, holds=((15, 15.0, -1.0, NOW - 5 * DAY),))
    mem = _taken_back(outdoor=2.0, line=line)
    after = mem.lines[CELL]
    held = round(5.6 + 1.0 * (13.0 / 25.0), 2)
    assert after.slope_k == 10.0
    assert after.level_k + after.slope_k * (13.0 / 25.0) == pytest.approx(held, abs=0.01)


def test_a_quiet_day_needs_hours_of_operation_not_only_of_the_clock():
    """A line that sets the flow half an hour a day was lowered a kelvin each day."""
    line = LoadLine(level_k=4.0, hours=30.2)
    mem = replace(_quiet(line), lines={CELL: replace(_quiet(line).lines[CELL], quiet_hours=30.0)})
    assert learning.probe(_inp(), mem, CELL) is mem
    enough = replace(mem, lines={CELL: replace(mem.lines[CELL], hours=30.0 + learning.PROBE_QUIET_HOURS)})
    assert learning.probe(_inp(), enough, CELL).last_adjust_reason == "probe"


@pytest.mark.parametrize("room", [
    room_result("badezimmer", 21.0, 19.5, demand=0.6, boiler_call="calling", heating_up=True),  # a heat-up, even unboosted
    room_result("badezimmer", 21.0, 21.0, demand=0.0, boiler_call="idle", window_open=True),
    room_result("badezimmer", 23.0, 21.0, demand=0.6, boiler_call="calling", target_reason="override"),
])
def test_no_probe_while_a_room_heats_up_has_its_window_open_or_was_changed_by_hand(room):
    mem = _quiet()
    assert learning.probe(_inp([room]), mem, CELL) is mem


def test_no_probe_within_the_hour_after_hot_water():
    mem = replace(_quiet(), hot_water_seen_ts=NOW - 1800)
    assert learning.probe(_inp(), mem, CELL) is mem


def test_a_probe_on_trial_is_not_overwritten_by_another_step_down():
    """A step for brisk calls or the spread within the trial left the probe's kelvin unjudged."""
    mem = learning.probe(_inp(), _quiet(), CELL)
    later = NOW + learning.ADJUST_COOLDOWN_DOWN_S + 60
    after = learning.apply(_inp(now=later), mem, -1, "spread_small", CELL, CELL)
    assert after is mem or after.lines[CELL] == mem.lines[CELL]
