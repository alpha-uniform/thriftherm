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


def test_heating_along_as_the_valve_is_taken_over_the_limit_counts_from_fully_open():
    """Not from the 30 % still shown: they became the most the valve ever got. The limit follows once the valve shows
    it is fully open (14.12.2026: both in one cycle and both lost, the 30 % were the top after all)."""
    v = view(opening_shown=30.0, closing_shown=70.0)
    plan, mem = vp.plan(v, ValveMemory(), room_c=20.9, room_fresh=True, now_ts=NOW, join_deficit_k=0.2)
    assert [w.value for w in plan.writes if w.entity_id == OPENING] == [100.0]
    v = view(opening_shown=100.0, closing_shown=100.0)
    plan, mem = vp.plan(v, mem, room_c=20.9, room_fresh=True, now_ts=NOW + MIN, join_deficit_k=0.2)
    assert [w.value for w in plan.writes if w.entity_id == OPENING] == [50.0]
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



# --- Thriftherm back at a valve it handed back (reported 14.12.2026) --------------------------------------------------
# Home Assistant stopping, Thriftherm gives a valve back what it had (`hand_back`) and keeps its memory. Started again,
# the valve shows those values: taken for a person's, the valve did not shut at rest any more ("Ventil schließt nicht
# ganz"), and one restarted while limited never opened further than the opening it was left with.


def _run(shown: dict, mem: ValveMemory, at: float, **kw):
    """One cycle; `shown` is moved on by what was written, as a valve answering at once."""
    plan, mem = vp.plan(view(**shown), mem, room_c=kw.pop("room_c", 21.0), room_fresh=True, now_ts=at, **kw)
    sent = {w.entity_id: w.value for w in plan.writes}
    for entity, key in ((OPENING, "opening_shown"), (CLOSING, "closing_shown")):
        if entity in sent:
            shown[key] = sent[entity]
    return sent, mem


def _stop(shown: dict, mem: ValveMemory, arrived: tuple[str, ...] = (OPENING, CLOSING)) -> ValveMemory:
    """Thriftherm goes as the coordinator does it: the hand-back goes out, of which `arrived` reaches the valve, and
    the memory is kept as handed back, through the store."""
    writes = vp.hand_back(view(**shown), mem)
    for w in writes:
        if w.entity_id in arrived:
            shown["opening_shown" if w.entity_id == OPENING else "closing_shown"] = w.value
    return ValveMemory.from_storage(vp.handed_back(mem, writes).to_storage())


def _taken_over(opening: float = 100.0, closing: float = 70.0) -> tuple[dict, ValveMemory]:
    shown = {"opening_shown": opening, "closing_shown": closing}
    _, mem = _run(shown, ValveMemory(), NOW)
    _, mem = _run(shown, mem, NOW + MIN)
    assert shown == {"opening_shown": 100.0, "closing_shown": 100.0}
    return shown, mem


def _limited(shown: dict, mem: ValveMemory) -> ValveMemory:
    sent, mem = _run(shown, mem, NOW + 2 * MIN, room_c=20.9, join_deficit_k=0.05)
    assert sent == {OPENING: 20.0}
    return mem


def _given_back(shown: dict, mem: ValveMemory) -> dict:
    return {w.entity_id: w.value for w in vp.hand_back(view(**shown), mem)}


def test_what_was_given_back_at_a_restart_is_shut_again_and_no_persons():
    shown, mem = _taken_over()
    mem = _stop(shown, mem)
    assert shown["closing_shown"] == 70.0
    sent, mem = _run(shown, mem, NOW + 10 * MIN)
    assert sent == {CLOSING: 100.0} and not mem.closing_by_hand and not mem.given_back
    for minute in (11, 12, 60):
        sent, mem = _run(shown, mem, NOW + minute * MIN)
        assert sent == {} and not mem.closing_by_hand
    assert _given_back(shown, mem) == {CLOSING: 70.0}  # and at the next stop it goes back again


def test_shutting_again_after_a_restart_goes_out_once_more_where_it_did_not_arrive_but_not_every_minute():
    shown, mem = _taken_over()
    mem = _stop(shown, mem)
    deaf = dict(shown)
    sent, mem = _run(dict(deaf), mem, NOW + 10 * MIN)
    assert sent == {CLOSING: 100.0}
    sent, mem = _run(dict(deaf), mem, NOW + 11 * MIN)
    assert sent == {} and not mem.closing_by_hand
    sent, mem = _run(dict(deaf), mem, NOW + 16 * MIN)
    assert sent == {CLOSING: 100.0}


def test_the_position_at_rest_of_the_newer_names_is_shut_again_after_a_restart():
    """A TRVZBT: its position at rest shuts at 0, its opening has another name."""
    caps = replace(_caps("idle_valve_position"), opening="number.ventil_heating_valve_position")
    mem = ValveMemory()
    _, mem = vp.plan(view(caps=caps, opening_shown=100.0, closing_shown=37.0), mem, room_c=21.0, room_fresh=True, now_ts=NOW)
    at_rest = view(caps=caps, opening_shown=100.0, closing_shown=0.0)
    _, mem = vp.plan(at_rest, mem, room_c=21.0, room_fresh=True, now_ts=NOW + MIN)
    writes = vp.hand_back(at_rest, mem)
    assert {w.entity_id: w.value for w in writes} == {caps.closing: 37.0}
    mem = ValveMemory.from_storage(vp.handed_back(mem, writes).to_storage())
    plan, mem = vp.plan(replace(at_rest, closing_shown=37.0), mem, room_c=21.0, room_fresh=True, now_ts=NOW + 10 * MIN)
    assert {w.entity_id: w.value for w in plan.writes} == {caps.closing: 0.0} and not mem.closing_by_hand


def test_a_pair_given_back_at_a_restart_is_taken_over_again():
    shown, mem = _taken_over(30.0, 70.0)
    mem = _stop(shown, mem)
    assert shown == {"opening_shown": 30.0, "closing_shown": 70.0}
    sent, mem = _run(shown, mem, NOW + 10 * MIN)
    assert sent == {CLOSING: 100.0, OPENING: 100.0} and not mem.closing_by_hand
    sent, mem = _run(shown, mem, NOW + 11 * MIN)
    assert sent == {} and mem.opening_reset_ts is None
    assert _given_back(shown, mem) == {OPENING: 30.0, CLOSING: 70.0}


@pytest.mark.parametrize("arrived", [(OPENING, CLOSING), (OPENING,)])
@pytest.mark.parametrize("away_min", [1, 30])
def test_a_restart_while_the_valve_is_limited_does_not_leave_it_at_the_opening_given_back(arrived, away_min):
    """Stopped while heating along, the valve got back the 30 % it was left with; started again, that was taken for a
    person's top and the valve never opened further than 30 % again."""
    shown, mem = _taken_over(30.0, 70.0)
    mem = _limited(shown, mem)
    mem = _stop(shown, mem, arrived)
    assert shown["opening_shown"] == 30.0
    at = NOW + (2 + away_min) * MIN
    for minute in range(7):  # still heating along: shut at rest again and back at its limit, 5 minutes on at the latest
        _, mem = _run(shown, mem, at + minute * MIN, room_c=20.9, join_deficit_k=0.05)
    assert shown == {"opening_shown": 20.0, "closing_shown": 100.0}
    assert mem.opening_before == 100.0 and not mem.closing_by_hand
    for minute in range(3):  # heating along is over: fully open, not the 30 % given back
        _, mem = _run(shown, mem, at + (30 + minute) * MIN)
    assert shown == {"opening_shown": 100.0, "closing_shown": 100.0}
    assert _given_back(shown, mem) == {OPENING: 30.0, CLOSING: 70.0}


def test_a_restart_right_after_heating_along_ended_opens_the_valve_fully():
    shown, mem = _taken_over(30.0, 70.0)
    mem = _limited(shown, mem)
    mem = _stop(shown, mem)
    sent, mem = _run(shown, mem, NOW + 3 * MIN)  # no heating along any more
    assert shown == {"opening_shown": 100.0, "closing_shown": 100.0}


def test_an_opening_given_back_alone_at_a_stop_is_opened_fully_again():
    """The stop cut off before the position at rest went back: the valve shuts, and shows the opening it was left with."""
    shown, mem = _taken_over(30.0, 70.0)
    mem = _stop(shown, mem, (OPENING,))
    assert shown == {"opening_shown": 30.0, "closing_shown": 100.0}
    sent, mem = _run(shown, mem, NOW + 30 * MIN)
    assert sent == {OPENING: 100.0}
    sent, mem = _run(shown, mem, NOW + 31 * MIN)
    assert sent == {} and mem.opening_reset_ts is None
    assert _given_back(shown, mem) == {OPENING: 30.0, CLOSING: 70.0}


def test_the_controllers_own_opening_goes_out_anew_after_a_restart():
    """Way d: the controller's opening was on the valve, the stop put it to what it had. Not compared with what the
    valve shows, the controller's 100 % never went out again (found reviewing the report)."""
    shown = {"opening_shown": 30.0, "closing_shown": 70.0}
    _, mem = _run(shown, ValveMemory(), NOW, opening=100.0)
    _, mem = _run(shown, mem, NOW + MIN, opening=100.0)
    assert shown == {"opening_shown": 100.0, "closing_shown": 100.0}
    mem = _stop(shown, mem)
    assert shown == {"opening_shown": 30.0, "closing_shown": 70.0}
    _, mem = _run(shown, mem, NOW + 10 * MIN, opening=100.0)
    assert shown == {"opening_shown": 100.0, "closing_shown": 100.0}
    assert _given_back(shown, mem) == {OPENING: 30.0, CLOSING: 70.0}


def test_the_value_it_had_set_by_a_person_while_thriftherm_runs_stays():
    """The very value from before Thriftherm is what a person is likeliest to set: theirs, without a hand-back between."""
    shown, mem = _taken_over(30.0, 70.0)
    shown.update(closing_shown=70.0)
    for minute in (10, 11, 12):
        sent, mem = _run(shown, mem, NOW + minute * MIN)
        assert sent == {} and mem.closing_by_hand
    shown.update(opening_shown=30.0)
    for minute in (20, 21, 30):
        sent, mem = _run(shown, mem, NOW + minute * MIN)
        assert sent == {} and shown == {"opening_shown": 30.0, "closing_shown": 70.0}


def test_a_persons_position_at_rest_outlasts_a_restart():
    shown, mem = _taken_over()
    shown.update(closing_shown=70.0)  # by hand, the value it had
    _, mem = _run(shown, mem, NOW + 10 * MIN)
    assert mem.closing_by_hand
    mem = _stop(shown, mem)  # nothing goes back: it is the person's
    sent, mem = _run(shown, mem, NOW + 20 * MIN)
    assert sent == {} and mem.closing_by_hand and shown["closing_shown"] == 70.0


def test_a_persons_top_equal_to_the_opening_left_outlasts_a_restart():
    """Nothing went back for the opening (it was not fully open): what it shows after the start is the person's still."""
    shown, mem = _taken_over(30.0, 70.0)
    shown.update(opening_shown=30.0)  # by hand, the very opening it was left with
    _, mem = _run(shown, mem, NOW + 10 * MIN)
    mem = _stop(shown, mem)
    assert shown == {"opening_shown": 30.0, "closing_shown": 70.0}
    sent, mem = _run(shown, mem, NOW + 20 * MIN)
    assert sent == {CLOSING: 100.0} and shown["opening_shown"] == 30.0
    sent, mem = _run(shown, mem, NOW + 21 * MIN)
    assert sent == {} and shown["opening_shown"] == 30.0


def test_a_position_at_rest_set_by_hand_in_the_last_minute_before_a_stop_is_the_persons():
    """Set to the value it had, and Home Assistant stopped before a cycle saw it: nothing went back for it."""
    shown, mem = _taken_over()
    shown.update(closing_shown=70.0)
    mem = _stop(shown, mem)
    sent, mem = _run(shown, mem, NOW + 10 * MIN)
    assert sent == {} and mem.closing_by_hand


def test_a_second_hand_back_that_writes_nothing_keeps_what_the_first_wrote():
    shown, mem = _taken_over()
    writes = vp.hand_back(view(**shown), mem)
    mem = vp.handed_back(mem, writes)
    mem = vp.handed_back(mem, ())
    assert mem.given_back == (CLOSING,)


def test_a_value_set_while_thriftherm_was_away_is_the_persons():
    shown, mem = _taken_over(30.0, 70.0)
    mem = _stop(shown, mem)
    shown.update(opening_shown=60.0, closing_shown=80.0)  # set by hand before the start
    for minute in (30, 31, 40):
        sent, mem = _run(shown, mem, NOW + minute * MIN)
        assert sent == {} and shown == {"opening_shown": 60.0, "closing_shown": 80.0}
    assert mem.closing_by_hand


def test_a_persons_top_set_after_the_take_over_is_no_pair_after_a_restart():
    """Taken over at 100/60, no pair. The person's top of 40 %, set later, happens to equal the 40 % the valve stood
    open at rest: after a restart it is not taken for a pair and opened fully."""
    shown, mem = _taken_over(100.0, 60.0)
    shown.update(opening_shown=40.0)
    _, mem = _run(shown, mem, NOW + 10 * MIN)
    mem = _stop(shown, mem)
    assert shown == {"opening_shown": 40.0, "closing_shown": 60.0}
    sent, mem = _run(shown, mem, NOW + 20 * MIN)
    assert sent == {CLOSING: 100.0} and shown["opening_shown"] == 40.0


def test_a_persons_top_goes_back_when_thriftherm_goes_while_it_limits_the_valve():
    """Not the opening the valve was left with: the person set another since."""
    shown, mem = _taken_over(30.0, 70.0)
    shown.update(opening_shown=60.0)
    _, mem = _run(shown, mem, NOW + 10 * MIN)
    sent, mem = _run(shown, mem, NOW + 11 * MIN, room_c=20.9, join_deficit_k=0.05)
    assert sent == {OPENING: 20.0}
    assert _given_back(shown, mem) == {OPENING: 60.0, CLOSING: 70.0}


def test_a_revert_without_a_hand_back_is_not_taken_over_again_and_again():
    """Something putting the position at rest back to what it had (an automation, the valve itself): a person's, once."""
    shown, mem = _taken_over()
    mem = _stop(shown, mem)
    _, mem = _run(shown, mem, NOW + 10 * MIN)
    _, mem = _run(shown, mem, NOW + 11 * MIN)  # seen shut
    writes = 0
    for minute in range(12, 200):
        shown.update(closing_shown=70.0 if minute % 2 else 100.0)
        sent, mem = _run(shown, mem, NOW + minute * MIN)
        writes += len(sent)
    assert writes == 0


def test_a_memory_of_an_older_version_counts_as_handed_back():
    """Up to 0.9.3 the hand-back at the stop for the update left no trace, and the value was taken for a person's
    afterwards: that memory is put right once. A value that is not the one given back stays the person's."""
    older = {"closing_ts": NOW - 60 * MIN, "closing_before": 70.0, "closing_seen": True, "closing_by_hand": True}
    shown = {"opening_shown": 100.0, "closing_shown": 70.0}
    sent, mem = _run(shown, ValveMemory.from_storage(dict(older)), NOW)
    assert sent == {CLOSING: 100.0} and not mem.closing_by_hand
    assert "given_back" in mem.to_storage() and ValveMemory.from_storage(mem.to_storage()) == mem
    shown = {"opening_shown": 100.0, "closing_shown": 85.0}
    sent, mem = _run(shown, ValveMemory.from_storage(dict(older)), NOW)
    assert sent == {} and mem.closing_by_hand


# --- second review of the same day: what a lost write or a late answer made of it ------------------------------------


def _deaf(shown: dict, mem: ValveMemory, at: float, **kw):
    """One cycle the valve hears nothing of."""
    return _run(dict(shown), mem, at, **kw)


def test_opening_fully_again_after_a_restart_goes_out_once_more_where_it_did_not_arrive():
    """Its own resend was called off in the same cycle: one lost write and the valve stayed at the opening left."""
    shown, mem = _taken_over(30.0, 70.0)
    mem = _stop(shown, mem)
    sent, mem = _deaf(shown, mem, NOW + 10 * MIN)
    assert sent == {CLOSING: 100.0, OPENING: 100.0} and mem.opening_reset_ts is not None
    sent, mem = _deaf(shown, mem, NOW + 11 * MIN)
    assert sent == {}
    sent, mem = _run(shown, mem, NOW + 16 * MIN)
    assert sent == {CLOSING: 100.0, OPENING: 100.0}
    sent, mem = _run(shown, mem, NOW + 17 * MIN)
    assert sent == {} and shown == {"opening_shown": 100.0, "closing_shown": 100.0} and not mem.closing_by_hand


@pytest.mark.parametrize("still_heating_along", [True, False])
def test_a_write_lost_after_a_restart_while_limited_does_not_make_the_opening_given_back_the_top(still_heating_along):
    kw = {"room_c": 20.9, "join_deficit_k": 0.05} if still_heating_along else {}
    shown, mem = _taken_over(30.0, 70.0)
    mem = _limited(shown, mem)
    mem = _stop(shown, mem)
    at = NOW + 10 * MIN
    for minute in range(7):  # the valve hears nothing for seven minutes
        _, mem = _deaf(shown, mem, at + minute * MIN, **kw)
    assert shown == {"opening_shown": 30.0, "closing_shown": 70.0}
    for minute in range(7, 20):
        _, mem = _run(shown, mem, at + minute * MIN, **kw)
    assert shown == {"opening_shown": 20.0 if still_heating_along else 100.0, "closing_shown": 100.0}
    for minute in range(40, 43):
        _, mem = _run(shown, mem, at + minute * MIN)
    assert shown == {"opening_shown": 100.0, "closing_shown": 100.0}


def test_a_limit_waits_for_the_opening_reset_to_arrive():
    """Both in one cycle and both lost, the opening left was taken for a person's top five minutes later."""
    shown = {"opening_shown": 30.0, "closing_shown": 70.0}
    kw = {"room_c": 20.9, "join_deficit_k": 0.05}
    mem = ValveMemory()
    for minute in range(7):
        _, mem = _deaf(shown, mem, NOW + minute * MIN, **kw)
    assert mem.opening_ts is None and mem.opening_reset_ts is not None
    for minute in range(7, 14):
        _, mem = _run(shown, mem, NOW + minute * MIN, **kw)
    assert shown == {"opening_shown": 20.0, "closing_shown": 100.0} and mem.opening_before == 100.0


def test_a_hand_back_answered_only_after_thriftherm_is_back_is_still_no_persons():
    """The room control left and taken back at once: the first cycle sees the valve as it was, the answer comes after."""
    shown, mem = _taken_over(30.0, 70.0)
    late = dict(shown)
    mem = _stop(late, mem)  # went out, not shown yet
    sent, mem = _run(shown, mem, NOW + 3 * MIN)
    assert sent == {} and mem.given_back
    shown.update(late)
    assert shown == {"opening_shown": 30.0, "closing_shown": 70.0}
    sent, mem = _run(shown, mem, NOW + 4 * MIN)
    assert sent == {CLOSING: 100.0, OPENING: 100.0} and not mem.closing_by_hand and not mem.given_back
    sent, mem = _run(shown, mem, NOW + 5 * MIN)
    assert sent == {}


def test_a_hand_back_is_waited_for_five_minutes_and_no_longer():
    """After that the value it had, set by a person, is theirs again: the mark does not stay for good."""
    shown, mem = _taken_over()
    lost = dict(shown)
    mem = _stop(lost, mem)  # never reached the valve
    for minute in (3, 4, 5, 6, 7, 8):
        sent, mem = _run(shown, mem, NOW + minute * MIN)
        assert sent == {}
    assert not mem.given_back
    shown.update(closing_shown=70.0)
    sent, mem = _run(shown, mem, NOW + 9 * MIN)
    assert sent == {} and mem.closing_by_hand


def test_the_wait_for_a_hand_back_starts_only_once_the_valve_runs_again():
    shown, mem = _taken_over()
    mem = _stop(shown, mem)
    off = view(mode="off", **shown)
    for minute in (10, 20, 30):
        _, mem = vp.plan(off, mem, room_c=21.0, room_fresh=True, now_ts=NOW + minute * MIN)
    assert mem.given_back and mem.given_back_ts is None
    sent, mem = _run(shown, mem, NOW + 31 * MIN)
    assert sent == {CLOSING: 100.0}


def test_a_position_at_rest_not_known_yet_keeps_the_hand_back_in_mind():
    shown, mem = _taken_over()
    mem = _stop(shown, mem)
    sent, mem = _run({"opening_shown": 100.0, "closing_shown": None}, mem, NOW + 10 * MIN)
    assert sent == {} and mem.given_back
    sent, mem = _run(shown, mem, NOW + 11 * MIN)
    assert sent == {CLOSING: 100.0} and not mem.closing_by_hand


def test_a_window_open_at_the_start_does_not_take_the_opening_given_back_for_a_persons():
    shown, mem = _taken_over(30.0, 70.0)
    mem = _limited(shown, mem)
    mem = _stop(shown, mem)
    for minute in (10, 11):
        plan, mem = vp.plan(view(**shown), mem, room_c=21.0, room_fresh=True, now_ts=NOW + minute * MIN, window_off=True)
        assert OPENING not in {w.entity_id for w in plan.writes} and mem.given_back
    for minute in range(20, 24):
        _, mem = _run(shown, mem, NOW + minute * MIN)
    assert shown == {"opening_shown": 100.0, "closing_shown": 100.0}


def test_a_memory_of_an_older_version_that_took_the_opening_left_for_the_top_opens_fully_again():
    """Updated while the valve was limited: 0.9.3 had made the 30 % it was left with the most it gets."""
    shown, mem = _taken_over(30.0, 70.0)
    mem = _limited(shown, mem)
    older = {k: v for k, v in replace(mem, opening_before=30.0).to_storage().items() if k not in ("given_back", "given_back_ts")}
    shown.update(opening_shown=30.0, closing_shown=70.0)  # as 0.9.3 handed it back for the update
    mem = ValveMemory.from_storage(older)
    for minute in range(10, 14):
        _, mem = _run(shown, mem, NOW + minute * MIN)
    assert shown == {"opening_shown": 100.0, "closing_shown": 100.0}


def test_a_hand_back_still_waited_for_outlasts_a_second_one_that_writes_nothing():
    """Third review: back for one cycle that only waited, then gone again. The second hand-back found the valve as the
    first had left it, wrote nothing, and the mark was gone: by hand for good."""
    shown, mem = _taken_over(30.0, 70.0)
    late = dict(shown)
    mem = _stop(late, mem)
    sent, mem = _run(shown, mem, NOW + 3 * MIN)  # the answer not shown yet
    assert sent == {} and mem.given_back_ts is not None
    shown.update(late)
    mem = _stop(shown, mem)  # nothing to write
    assert set(mem.given_back) == {OPENING, CLOSING} and mem.given_back_ts is None
    sent, mem = _run(shown, mem, NOW + 30 * MIN)
    assert sent == {CLOSING: 100.0, OPENING: 100.0} and not mem.closing_by_hand


def test_a_limit_of_thriftherms_equal_to_the_opening_left_is_not_taken_for_the_hand_back():
    """Set while the hand-back was still waited for: it is Thriftherm's own, not opened fully and limited once more."""
    shown, mem = _taken_over(30.0, 70.0)
    lost = dict(shown)
    mem = _stop(lost, mem)  # the hand-back never reached the valve
    kw = {"room_c": 20.9, "join_deficit_k": 0.1}
    sent, mem = _run(shown, mem, NOW + 3 * MIN, **kw)
    assert sent == {OPENING: 30.0} and mem.given_back
    for minute in (4, 5, 6):
        sent, mem = _run(shown, mem, NOW + minute * MIN, **kw)
        assert sent == {}


def test_the_controllers_opening_after_a_restart_goes_out_once():
    """Way d with a pair: not fully open first and then the controller's, the same value twice in one plan."""
    shown = {"opening_shown": 30.0, "closing_shown": 70.0}
    _, mem = _run(shown, ValveMemory(), NOW, opening=100.0)
    _, mem = _run(shown, mem, NOW + MIN, opening=100.0)
    mem = _stop(shown, mem)
    plan, mem = vp.plan(view(**shown), mem, room_c=21.0, room_fresh=True, now_ts=NOW + 10 * MIN, opening=100.0)
    assert [(w.entity_id, w.value) for w in plan.writes] == [(CLOSING, 100.0), (OPENING, 100.0)]


# --- a valve left fully closed (issue #18): opening 0 and closing 100 are a pair as well ------------------------------


@pytest.mark.parametrize(("opening", "closing"), [(30.0, 70.0), (1.0, 99.0), (0.0, 100.0)])
def test_a_pair_is_opened_fully_however_far_it_was_left_closed(opening, closing):
    shown = {"opening_shown": opening, "closing_shown": closing}
    _, mem = _run(shown, ValveMemory(), NOW)
    assert shown == {"opening_shown": 100.0, "closing_shown": 100.0}
    assert mem.opening_left == opening and mem.opening_before is None and mem.pair_checked
    sent, mem = _run(shown, mem, NOW + MIN)
    assert sent == {} and ValveMemory.from_storage(mem.to_storage()) == mem


def test_a_trvzbt_left_fully_closed_is_opened():
    """Its position at rest 0 (shut) with an opening of 0."""
    caps = replace(_caps("idle_valve_position"), opening="number.ventil_heating_valve_position")
    sent, mem = _plan(view(caps=caps, opening_shown=0.0, closing_shown=0.0), ValveMemory())
    assert sent == {caps.opening: 100.0} and mem.opening_left == 0.0


def test_a_valve_left_fully_closed_is_opened_once_and_the_write_goes_out_again_if_lost():
    left = view(opening_shown=0.0, closing_shown=100.0)
    sent, mem = _plan(left, ValveMemory())
    assert sent == {OPENING: 100.0}
    sent, mem = _plan(left, mem, NOW + MIN)
    assert sent == {}
    sent, mem = _plan(left, mem, NOW + 6 * MIN)
    assert sent == {OPENING: 100.0}


def test_only_a_known_valve_left_fully_closed_is_opened():
    sent, mem = _plan(view(quirks=valve_caps.ValveQuirks(), opening_shown=0.0, closing_shown=100.0), ValveMemory())
    assert sent == {} and not mem.pair_checked


def test_an_opening_not_known_yet_is_looked_at_once_it_is():
    sent, mem = _plan(view(opening_shown=None, closing_shown=100.0), ValveMemory())
    assert sent == {} and not mem.pair_checked
    sent, mem = _plan(view(opening_shown=0.0, closing_shown=100.0), mem, NOW + MIN)
    assert sent == {OPENING: 100.0}


@pytest.mark.parametrize("opening", [100.0, 60.0])
def test_a_zero_set_after_the_valve_was_looked_at_is_the_persons(opening):
    shown = {"opening_shown": opening, "closing_shown": 100.0}
    sent, mem = _run(shown, ValveMemory(), NOW)
    assert sent == {} and mem.pair_checked
    shown.update(opening_shown=0.0)
    mem = ValveMemory.from_storage(mem.to_storage())
    sent, mem = _run(shown, mem, NOW + 10 * MIN)
    assert sent == {} and shown["opening_shown"] == 0.0


def test_a_zero_set_after_a_valve_was_taken_over_not_shutting_is_the_persons():
    shown, mem = _taken_over()
    shown.update(opening_shown=0.0)
    sent, mem = _run(shown, mem, NOW + 10 * MIN)
    assert sent == {} and shown["opening_shown"] == 0.0


# what 0.9.7 had stored for a valve left at 0 / 100: seen shut, the opening never looked at
STUCK = {"closing_ts": NOW - 60 * MIN, "closing_seen": True, "given_back": []}


def test_a_memory_of_before_opens_a_valve_left_fully_closed_once():
    shown = {"opening_shown": 0.0, "closing_shown": 100.0}
    sent, mem = _run(shown, ValveMemory.from_storage(dict(STUCK)), NOW)
    assert sent == {OPENING: 100.0} and mem.opening_left == 0.0 and mem.pair_checked
    sent, mem = _run(shown, mem, NOW + MIN)
    assert sent == {}
    shown.update(opening_shown=0.0)  # by hand
    mem = ValveMemory.from_storage(mem.to_storage())
    sent, mem = _run(shown, mem, NOW + 10 * MIN)
    assert sent == {} and shown["opening_shown"] == 0.0


def test_a_memory_of_before_whose_opening_was_reset_already_leaves_a_zero_alone():
    shown = {"opening_shown": 0.0, "closing_shown": 100.0}
    sent, _ = _run(shown, ValveMemory.from_storage({**STUCK, "opening_left": 30.0}), NOW)
    assert sent == {}


def test_going_thriftherm_gives_a_valve_its_zero_back_and_opens_it_again_after():
    shown = {"opening_shown": 0.0, "closing_shown": 100.0}
    _, mem = _run(shown, ValveMemory(), NOW)
    _, mem = _run(shown, mem, NOW + MIN)
    assert _given_back(shown, mem) == {OPENING: 0.0}
    mem = _stop(shown, mem)
    assert shown == {"opening_shown": 0.0, "closing_shown": 100.0}
    sent, mem = _run(shown, mem, NOW + 10 * MIN)
    assert sent == {OPENING: 100.0}


def test_a_memory_of_before_that_set_the_closing_itself_leaves_a_zero_alone():
    """0.9.7 looked for the pair when it set the closing: a 0 on the valve since is a person's."""
    shown = {"opening_shown": 0.0, "closing_shown": 100.0}
    older = {**STUCK, "closing_before": 70.0}
    sent, mem = _run(shown, ValveMemory.from_storage(older), NOW)
    assert sent == {} and shown["opening_shown"] == 0.0 and mem.opening_left is None


def test_a_reset_lost_is_still_pending_after_the_opening_was_unknown():
    left = view(opening_shown=0.0, closing_shown=100.0)
    sent, mem = _plan(left, ValveMemory())
    assert sent == {OPENING: 100.0}  # lost
    sent, mem = _plan(view(opening_shown=None, closing_shown=100.0), mem, NOW + 6 * MIN)
    assert sent == {} and mem.opening_reset_ts == NOW
    sent, mem = _plan(left, ValveMemory.from_storage(mem.to_storage()), NOW + 7 * MIN)
    assert sent == {OPENING: 100.0}
