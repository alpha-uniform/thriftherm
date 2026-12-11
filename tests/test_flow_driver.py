"""Which room drives the flow, and by how much its line lies above the others' (engines/flow_driver.py, plan Abgleich §3.2)."""

from __future__ import annotations

import pytest

from custom_components.thriftherm.engines import flow_driver as fd

DAY = 86_400.0
TODAY = 100 * DAY
LINES = {"a": 6.0, "b": 2.0, "c": 1.0, "d": 3.0}  # a drives; the others' median is 2.0


def _days(n: int, hours: float = 10.0, full: bool | None = True, lines=LINES, set_by="a", until=TODAY):
    days: tuple = ()
    for i in range(n):
        day = until - (n - 1 - i) * DAY
        days = fd.book(days, day, hours, set_by, lines, full)
    return days


def test_the_room_that_sets_the_flow_is_shown_with_its_share_and_how_far_it_lies_above_the_median():
    shown = fd.shown(_days(7), TODAY)
    assert shown == {"room": "a", "hours": 70.0, "hours_share": 1.0, "above_median_k": 4.0, "valve_full_share": 1.0}


def test_only_the_last_seven_days_are_shown_and_another_room_can_take_over():
    days = _days(10, set_by="b", lines={"a": 1.0, "b": 5.0, "c": 1.0}, until=TODAY - 7 * DAY)
    days = fd.book(days, TODAY, 2.0, "a", LINES, None)
    shown = fd.shown(days, TODAY)
    assert shown["room"] == "a" and shown["hours"] == 2.0 and shown["valve_full_share"] is None


def test_nothing_is_booked_without_two_other_rooms_to_compare_with():
    assert fd.book((), TODAY, 1.0, "a", {"a": 5.0, "b": 1.0}, True) == ()
    assert fd.book((), TODAY, 1.0, None, LINES, True) == ()
    assert fd.shown((), TODAY) is None


def test_the_share_counts_the_hours_another_room_set_the_flow():
    days = fd.book((), TODAY, 3.0, "a", LINES, True)
    days = fd.book(days, TODAY, 1.0, "b", {"a": 1.0, "b": 4.0, "c": 1.0}, True)
    assert fd.shown(days, TODAY)["hours_share"] == 0.75


def test_a_clear_case_needs_three_weeks_a_valve_fully_open_and_four_kelvin():
    assert fd.clear_case(_days(21), TODAY) is not None
    assert fd.clear_case(_days(14), TODAY) is None  # two weeks are not weeks enough
    assert fd.clear_case(_days(21, full=None), TODAY) is None  # a room thermostat: the valve is not known
    assert fd.clear_case(_days(21, lines={**LINES, "a": 5.5}), TODAY) is None  # 3.5 K above the median


def test_a_valve_open_in_part_for_more_than_a_tenth_of_its_calls_is_no_clear_case():
    days = _days(21)
    days = fd.book(days, TODAY, 30.0, "a", LINES, False)  # 210 h full, 30 h in part: 87.5 %
    assert fd.clear_case(days, TODAY) is None


def test_no_more_days_are_kept_than_a_clear_case_reads():
    assert len(_days(40)) == fd.DAYS_KEPT


@pytest.mark.parametrize("stored", [None, "x", [{"day_ts": "x"}], [{"day_ts": 1.0, "compared_h": -1.0}],
                                    [{"day_ts": 1.0, "compared_h": 1.0, "rooms": {"a": [1, 2]}}]])
def test_a_damaged_store_is_dropped(stored):
    assert fd.from_storage(stored) == ()


def test_what_is_stored_comes_back():
    days = _days(3)
    assert fd.from_storage(fd.to_storage(days)) == days


# ------------------------------------------------------------------ review 27.11. (Fable)
def test_a_driver_below_the_median_survives_a_restart():
    """A room with a low line heating up from its setback sets the flow by its boost: K·h can go below zero."""
    days = fd.book((), TODAY, 2.0, "c", LINES, None)
    assert days[0].rooms["c"][1] < 0
    assert fd.from_storage(fd.to_storage(days)) == days


def test_a_clear_case_reads_only_the_last_three_weeks_not_days_of_long_ago():
    spring = _days(18, until=TODAY - 200 * DAY)  # a driver in spring, then a summer with nothing booked
    now = fd.book(spring, TODAY, 5.0, "b", {"a": 1.0, "b": 4.0, "c": 1.0}, True)
    assert fd.clear_case(now, TODAY) is None
    assert fd.shown(now, TODAY)["room"] == "b"


def test_the_days_shown_and_read_hold_across_a_change_to_summer_time():
    """Local midnights lie 23 hours apart once a year: still seven days shown, not eight."""
    days = ()
    day = TODAY - 7 * DAY + 3600  # the eighth day back, an hour nearer by the short night
    days = fd.book(days, day, 10.0, "a", LINES, True)
    days = fd.book(days, TODAY, 1.0, "b", {"a": 1.0, "b": 4.0, "c": 1.0}, True)
    assert fd.shown(days, TODAY)["room"] == "b"
