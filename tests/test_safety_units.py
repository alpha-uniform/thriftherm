"""The safety check of further heat pump units: listed, and never degrading while there is another heat source."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime

from custom_components.thriftherm.const import SYSTEM_NONE
from custom_components.thriftherm.engines import room as room_engine
from custom_components.thriftherm.engines import safety

from .conftest import PARAMS, PRICES, heat_pump_state, snapshot

NOW = datetime(2026, 1, 12, 18, 0)


def _results(snap):
    return {k: room_engine.evaluate_room(s, NOW, "auto", PARAMS) for k, s in snap.rooms.items()}


def _with(snap, **further):
    return replace(snap, further_heat_pumps=further)


def test_a_further_unit_that_is_unavailable_is_listed_by_its_key(two_rooms) -> None:
    snap = _with(snapshot(two_rooms), **{"2": heat_pump_state(available=False, error_code=None)})
    res = safety.evaluate(snap, _results(snap))
    assert "midea_unit_unavailable:2" in res.issues
    assert "midea_unavailable" not in res.issues  # the first unit is there


def test_a_further_unit_with_an_error_code_is_listed_with_the_code(two_rooms) -> None:
    snap = _with(snapshot(two_rooms), **{"3": heat_pump_state(error_code=17)})
    res = safety.evaluate(snap, _results(snap))
    assert "midea_unit_error_code:3:17" in res.issues


def test_a_further_unit_in_order_adds_nothing(two_rooms) -> None:
    snap = _with(snapshot(two_rooms), **{"2": heat_pump_state()})
    assert safety.evaluate(snap, _results(snap)).issues == ()


def test_a_further_unit_never_degrades_the_state_beside_the_boiler(two_rooms) -> None:
    snap = _with(snapshot(two_rooms), **{"2": heat_pump_state(available=False, error_code=None)})
    assert safety.evaluate(snap, _results(snap)).state == "ok"


def test_without_a_boiler_every_unit_s_fault_degrades_the_state(two_rooms) -> None:
    """The units serve their own rooms: another one that runs heats none of this one's (as the first one's fault does)."""
    prices = replace(PRICES, system_type=SYSTEM_NONE)
    base = replace(snapshot(two_rooms), prices=prices)
    second_gone = _with(base, **{"2": heat_pump_state(available=False, error_code=None)})
    res = safety.evaluate(second_gone, _results(second_gone))
    assert "midea_unit_unavailable:2" in res.issues and res.state == "degraded"


def test_a_dropout_of_a_further_unit_of_up_to_ten_seconds_is_not_listed_while_a_start_runs(two_rooms) -> None:
    gone = heat_pump_state(available=False, error_code=None)
    snap = _with(snapshot(two_rooms), **{"2": gone})
    # a dropout of its bridge: no issue
    brief = safety.evaluate(snap, _results(snap), arrived=frozenset({"outdoor", "boiler_flow", "heat_pump:2"}),
                            further_gone_s={"2": 5.0})
    assert "midea_unit_unavailable:2" not in brief.issues
    long = safety.evaluate(snap, _results(snap), arrived=frozenset({"outdoor", "boiler_flow", "heat_pump:2"}),
                           further_gone_s={"2": 120.0})
    assert "midea_unit_unavailable:2" in long.issues
    # not arrived since the start: not listed either
    starting = safety.evaluate(snap, _results(snap), arrived=frozenset({"outdoor", "boiler_flow"}))
    assert "midea_unit_unavailable:2" not in starting.issues


def test_the_arrivals_know_each_further_unit(two_rooms) -> None:
    snap = _with(snapshot(two_rooms), **{"2": heat_pump_state(), "3": heat_pump_state(available=False, error_code=None)})
    found = safety.arrivals(snap, _results(snap))
    assert "heat_pump:2" in found and "heat_pump:3" not in found
