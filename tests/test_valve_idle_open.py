"""A valve that does not shut when its room is warm (reported 30.11.2026).

Better Thermostat writes a TRVZB's opening and closing degree as a pair, closing = 100 − opening (on the TRVZBT the
position at rest = the opening), and leaves them as they were when it goes. Driven directly afterwards, the valve shut
at its target only to that degree: it kept passing heat while another room made the boiler run, and the room overshot.
Thriftherm sets the position at rest to shut where it takes a valve over, remembers what it had and gives it back when
it goes. A value set afterwards is a person's: it stays, and a repair says so.
"""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from custom_components.thriftherm import issues
from custom_components.thriftherm.engines import valve_caps
from custom_components.thriftherm.engines import valve_plan as vp
from custom_components.thriftherm.engines.valve_caps import Entity, ValveCaps, caps_of, quirks_of
from custom_components.thriftherm.engines.valve_plan import ValveMemory, ValveView

NOW = 2_000_000.0
MIN = 60.0
SONOFF = quirks_of("SONOFF", "TRVZB")
CLOSING = "number.ventil_valve_closing_degree"
CAPS = ValveCaps(climate="climate.ventil", opening="number.ventil_valve_opening_degree", closing=CLOSING)


def _caps(key: str) -> ValveCaps:
    return caps_of((
        Entity("climate.ventil", "climate", "thermostat"),
        Entity(f"number.ventil_{key}", "number", key, "%"),
    ))


@pytest.mark.parametrize(("key", "shown", "left_open"), [
    ("valve_closing_degree", 100.0, 0.0),  # Zigbee2MQTT: a closing degree of 100 % is shut
    ("valve_closing_degree", 70.0, 30.0),  # left at 100 − 30: 30 % open while "shut"
    ("idle_valve_position", 0.0, 0.0),  # the position at rest: 0 is shut
    ("idle_valve_position", 30.0, 30.0),
])
def test_how_far_a_valve_stays_open_at_rest(key, shown, left_open):
    caps = _caps(key)
    assert caps.closing == f"number.ventil_{key}"
    assert valve_caps.idle_open_pct(caps, shown) == pytest.approx(left_open)
    assert valve_caps.idle_open_pct(caps, caps.closing_shut_pct) == 0.0


def test_without_a_closing_entity_nothing_is_known():
    assert valve_caps.idle_open_pct(ValveCaps(climate="climate.ventil"), None) is None
    assert valve_caps.idle_open_pct(CAPS, None) is None


def view(**kw) -> ValveView:
    base = {"caps": CAPS, "quirks": SONOFF, "shown_c": 21.0, "target_shown": 21.0, "opening_shown": 100.0,
            "closing_shown": 70.0}
    return ValveView(**{**base, **kw})


def _plan(v: ValveView, mem: ValveMemory, at: float = NOW):
    plan, mem = vp.plan(v, mem, room_c=21.0, room_fresh=True, now_ts=at)
    return {w.entity_id: w.value for w in plan.writes}, mem


def test_a_valve_taken_over_not_shutting_is_set_to_shut_and_what_it_had_is_remembered():
    sent, mem = _plan(view(), ValveMemory())
    assert sent[CLOSING] == 100.0
    assert mem.closing_before == 70.0 and mem.closing_ts == NOW
    sent, mem = _plan(view(closing_shown=100.0), mem, NOW + MIN)  # it answers: nothing more
    assert CLOSING not in sent
    assert ValveMemory.from_storage(mem.to_storage()) == mem


def test_the_position_at_rest_of_the_newer_names_is_set_to_zero():
    caps = replace(_caps("idle_valve_position"), opening="number.ventil_heating_valve_position")
    sent, _ = _plan(view(caps=caps, closing_shown=30.0), ValveMemory())
    assert sent[caps.closing] == 0.0


def test_a_write_that_did_not_arrive_goes_out_again_but_not_every_minute():
    _, mem = _plan(view(), ValveMemory())
    sent, mem = _plan(view(), mem, NOW + MIN)
    assert CLOSING not in sent
    sent, mem = _plan(view(), mem, NOW + 6 * MIN)
    assert sent[CLOSING] == 100.0


def test_a_valve_that_shuts_is_left_alone_and_a_value_set_afterwards_is_the_persons():
    sent, mem = _plan(view(closing_shown=100.0), ValveMemory())
    assert CLOSING not in sent
    sent, mem = _plan(view(closing_shown=90.0), mem, NOW + 60 * MIN)  # set at the valve or in Zigbee2MQTT
    assert CLOSING not in sent and mem.closing_by_hand
    assert ValveMemory.from_storage(mem.to_storage()).closing_by_hand  # the person's over a restart as well
    sent, mem = _plan(view(closing_shown=100.0), mem, NOW + 120 * MIN)  # shut again: forgotten
    assert not mem.closing_by_hand


def test_a_value_set_after_thriftherm_shut_it_stays():
    _, mem = _plan(view(), ValveMemory())
    _, mem = _plan(view(closing_shown=100.0), mem, NOW + MIN)
    sent, mem = _plan(view(closing_shown=80.0), mem, NOW + 30 * MIN)
    assert CLOSING not in sent and mem.closing_by_hand
    sent, _ = _plan(view(closing_shown=80.0), mem, NOW + 90 * MIN)
    assert CLOSING not in sent


def test_only_a_valve_whose_numbers_are_known_is_written():
    """A closing number of another make may mean something else: read, never written."""
    sent, mem = _plan(view(quirks=valve_caps.ValveQuirks()), ValveMemory())
    assert CLOSING not in sent and mem.closing_ts is None


def test_going_thriftherm_gives_back_what_the_valve_had():
    _, mem = _plan(view(), ValveMemory())
    back = {w.entity_id: w.value for w in vp.hand_back(view(closing_shown=100.0), mem)}
    assert back[CLOSING] == 70.0
    _, by_hand = _plan(view(closing_shown=100.0), ValveMemory())
    assert CLOSING not in {w.entity_id for w in vp.hand_back(view(closing_shown=100.0), by_hand)}  # never set by us


def _coordinator(idle_open):
    rooms = (SimpleNamespace(key="wohnzimmer", name="Wohnzimmer", served_by_heat_pump=False,
                             schedule_entity="schedule.wz", schedule_weekday="", schedule_weekend="",
                             cooling_schedule_entity=None),)
    return SimpleNamespace(
        data={"boiler": SimpleNamespace(available=True)},
        builder=SimpleNamespace(rooms=rooms, params=SimpleNamespace(airflow_curve=((1, 1), (2, 2)), duct_factor=0.75)),
        has_heat_pump=False, has_boiler=True, issue_since={}, config={},
        idle_open_valves=lambda room: idle_open,
    )


def test_a_valve_a_person_set_not_to_shut_gets_a_hint():
    hass = SimpleNamespace(states=SimpleNamespace(get=lambda _e: None))
    found = issues.detect(hass, _coordinator((("climate.links", 30.0), ("climate.rechts", 20.0))))
    assert found["valve_idle_open_wohnzimmer"] == {
        "translation_key": "valve_idle_open", "room": "Wohnzimmer",
        "valves": "climate.links, climate.rechts", "open": "30",
    }
    assert "valve_idle_open_wohnzimmer" not in issues.detect(hass, _coordinator(()))  # set to shut: gone by itself


# ------------------------------------------------------------------ the opening left with it (4.12.2026)
OPENING = CAPS.opening


def test_an_opening_left_as_a_pair_with_the_position_at_rest_is_opened_fully_as_well():
    """The integration before wrote both numbers as one position (closing = 100 − opening): the opening left is no
    limit a person chose, and as the most the valve ever got it kept a room at half its radiator."""
    sent, mem = _plan(view(opening_shown=30.0, closing_shown=70.0), ValveMemory())
    assert sent[CLOSING] == 100.0 and sent[OPENING] == 100.0
    assert mem.opening_left == 30.0 and mem.opening_before is None  # no top of a person
    assert ValveMemory.from_storage(mem.to_storage()) == mem
    sent, mem = _plan(view(opening_shown=100.0, closing_shown=100.0), mem, NOW + MIN)
    assert sent == {}


def test_the_position_at_rest_of_the_newer_names_equal_to_the_opening_is_a_pair_too():
    caps = replace(_caps("idle_valve_position"), opening="number.ventil_heating_valve_position")
    sent, mem = _plan(view(caps=caps, opening_shown=40.0, closing_shown=40.0), ValveMemory())
    assert sent == {caps.closing: 0.0, caps.opening: 100.0} and mem.opening_left == 40.0


@pytest.mark.parametrize(("opening", "closing"), [
    (60.0, 100.0),  # it shuts: the 60 % are a person's limit for a large radiator
    (60.0, 70.0),  # no pair: each number set by itself
    (100.0, 70.0),
])
def test_an_opening_below_full_that_is_no_pair_stays_the_persons(opening, closing):
    sent, mem = _plan(view(opening_shown=opening, closing_shown=closing), ValveMemory())
    assert OPENING not in sent and mem.opening_left is None


def test_heating_along_in_the_cycle_of_the_reset_the_limit_counts_from_fully_open():
    """Not from the 30 % still shown: they became the most the valve ever got."""
    v = view(opening_shown=30.0, closing_shown=70.0)
    plan, mem = vp.plan(v, ValveMemory(), room_c=20.9, room_fresh=True, now_ts=NOW, join_deficit_k=0.2)
    assert [w.value for w in plan.writes if w.entity_id == OPENING] == [100.0, 50.0]
    assert mem.opening_before == 100.0


def test_an_opening_reset_that_did_not_arrive_goes_out_again_and_is_no_persons_top_meanwhile():
    _, mem = _plan(view(opening_shown=30.0, closing_shown=70.0), ValveMemory())
    still = view(opening_shown=30.0, closing_shown=100.0)
    sent, mem = _plan(still, mem, NOW + MIN)
    assert OPENING not in sent
    sent, mem = _plan(still, mem, NOW + 6 * MIN)
    assert sent[OPENING] == 100.0
    sent, mem = _plan(view(opening_shown=60.0, closing_shown=100.0), mem, NOW + 7 * MIN)  # a person's now: theirs
    assert OPENING not in sent and mem.opening_reset_ts is None
    sent, _ = _plan(view(opening_shown=60.0, closing_shown=100.0), mem, NOW + 60 * MIN)
    assert OPENING not in sent


def test_going_thriftherm_gives_the_opening_left_back_but_not_over_a_persons():
    _, mem = _plan(view(opening_shown=30.0, closing_shown=70.0), ValveMemory())
    _, mem = _plan(view(opening_shown=100.0, closing_shown=100.0), mem, NOW + MIN)
    back = {w.entity_id: w.value for w in vp.hand_back(view(opening_shown=100.0, closing_shown=100.0), mem)}
    assert back == {OPENING: 30.0, CLOSING: 70.0}
    theirs = view(opening_shown=60.0, closing_shown=100.0)
    _, mem = _plan(theirs, mem, NOW + 10 * MIN)
    assert OPENING not in {w.entity_id for w in vp.hand_back(theirs, mem)}


def test_a_pair_taken_for_a_persons_top_before_is_found_while_thriftherm_limits_the_valve():
    """An installation driving the valve already: the opening left was remembered as the person's top, and the valve
    shows a limit of Thriftherm's below it. The top becomes fully open, what it was left with goes back at the end."""
    mem = ValveMemory(opening_pct=20.0, opening_ts=NOW - 5 * MIN, opening_before=50.0, opening_prev=50.0)
    limited = view(opening_shown=20.0, closing_shown=50.0)
    plan, mem = vp.plan(limited, mem, room_c=20.9, room_fresh=True, now_ts=NOW, join_deficit_k=0.05)
    assert {w.entity_id: w.value for w in plan.writes} == {CLOSING: 100.0}
    assert (mem.opening_left, mem.opening_before, mem.opening_reset_ts) == (50.0, 100.0, None)
    sent, mem = _plan(view(opening_shown=20.0, closing_shown=100.0), mem, NOW + 20 * MIN)  # no more heating along
    assert sent == {OPENING: 100.0}
    back = {w.entity_id: w.value for w in vp.hand_back(view(opening_shown=100.0, closing_shown=100.0), mem)}
    assert back == {OPENING: 50.0, CLOSING: 50.0}
