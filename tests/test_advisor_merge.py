"""The advices of several heat pump units, merged into one (docs/PHASE14_HEAT_PUMP_GROUPS.md, step 3)."""

from __future__ import annotations

from custom_components.thriftherm.const import SOURCE_BOILER, SOURCE_BOTH, SOURCE_HEAT_PUMP, SOURCE_NONE
from custom_components.thriftherm.engines import advisor
from custom_components.thriftherm.models import Advice, reason


def _advice(source: str, *reasons, blocked: dict | None = None) -> Advice:
    return Advice(source=source, reasons=tuple(reasons), blocked=blocked or {})


def test_one_advice_is_returned_as_it_is() -> None:
    one = _advice(SOURCE_HEAT_PUMP, reason("cop_above_break_even", basis="prior", cop=3.3, break_even=2.9))
    assert advisor.merge([(None, None, one)]) is one
    assert advisor.merge([("Living", "Living", one)]) is one  # the name is for several only


def test_without_an_advice_nothing_is_wanted() -> None:
    assert advisor.merge([]).source == SOURCE_NONE


def test_the_heat_pump_and_the_boiler_part_are_any_of_the_units() -> None:
    cases = [
        ((SOURCE_HEAT_PUMP, SOURCE_BOILER), SOURCE_BOTH),
        ((SOURCE_BOILER, SOURCE_BOILER), SOURCE_BOILER),
        ((SOURCE_HEAT_PUMP, SOURCE_HEAT_PUMP), SOURCE_HEAT_PUMP),
        ((SOURCE_NONE, SOURCE_HEAT_PUMP), SOURCE_HEAT_PUMP),
        ((SOURCE_NONE, SOURCE_NONE), SOURCE_NONE),
        ((SOURCE_BOTH, SOURCE_NONE), SOURCE_BOTH),
        ((SOURCE_BOTH, SOURCE_BOILER), SOURCE_BOTH),
        ((SOURCE_BOTH, SOURCE_HEAT_PUMP), SOURCE_BOTH),
        ((SOURCE_NONE, SOURCE_BOILER), SOURCE_BOILER),
    ]
    for sources, merged in cases:
        advices = [("A", "A", _advice(sources[0])), ("B", "B", _advice(sources[1]))]
        assert advisor.merge(advices).source == merged, sources
        assert advisor.merge_sources(sources) == merged, sources
    assert advisor.merge_sources([SOURCE_HEAT_PUMP, SOURCE_NONE, SOURCE_BOILER]) == SOURCE_BOTH


def test_the_same_reason_is_said_once_in_the_order_it_first_came() -> None:
    cold = reason("room_below_target", room="bath", temp_c=18.0, target_c=21.0)
    frost = reason("frost_protection", rooms=("bath",))
    other = reason("room_below_target", room="bed", temp_c=17.0, target_c=19.0)
    merged = advisor.merge([
        ("A", "A", _advice(SOURCE_BOILER, frost, cold)),
        ("B", "B", _advice(SOURCE_BOILER, cold, other, frost)),
    ])
    assert merged.reasons == (frost, cold, other)


def test_a_reason_about_the_heat_pump_alone_names_the_unit_and_a_reason_about_a_room_does_not() -> None:
    cheaper = reason("cop_above_break_even", basis="prior", cop=3.3, break_even=2.9)
    dearer = reason("cop_below_break_even", basis="prior", cop=2.0, break_even=2.9)
    room = reason("room_below_target", room="bath", temp_c=18.0, target_c=21.0)
    merged = advisor.merge([
        ("Living", "Living", _advice(SOURCE_HEAT_PUMP, cheaper, room)),
        ("Bedroom", "Bedroom", _advice(SOURCE_BOILER, dearer, room)),
    ])
    assert [(r.code, dict(r.params).get("unit")) for r in merged.reasons] == [
        ("cop_above_break_even", "Living"), ("room_below_target", None), ("cop_below_break_even", "Bedroom"),
    ]
    # the other values stay
    assert dict(merged.reasons[0].params)["cop"] == 3.3


def test_two_units_that_say_the_same_about_themselves_are_two_reasons() -> None:
    blocked = reason("heat_pump_blocked", reason="defrost")
    merged = advisor.merge([("A", "G", _advice(SOURCE_NONE, blocked)), ("B", "G", _advice(SOURCE_NONE, blocked))])
    assert [dict(r.params)["unit"] for r in merged.reasons if r.code == "heat_pump_blocked"] == ["A", "B"]


def test_what_the_economics_of_a_group_say_is_said_once_for_the_group_by_its_name() -> None:
    """Three indoor units on one outdoor unit shared one decision: it was said three times, each with another unit."""
    cheaper = reason("cop_above_break_even", basis="prior", cop=3.3, break_even=2.9)
    cold = reason("heat_pump_outdoor_too_cold", outdoor_c=-12.0, limit_c=-10.0)
    own = reason("heat_pump_runs_through", target_c=17.0)
    merged = advisor.merge([
        ("Living", "Outdoor 1", _advice(SOURCE_HEAT_PUMP, cheaper, cold, own)),
        ("Veranda", "Outdoor 1", _advice(SOURCE_HEAT_PUMP, cheaper, cold, own)),
        ("Landing", "Outdoor 1", _advice(SOURCE_HEAT_PUMP, cheaper, cold)),
    ])
    assert [(r.code, dict(r.params)["unit"]) for r in merged.reasons] == [
        ("cop_above_break_even", "Outdoor 1"), ("heat_pump_outdoor_too_cold", "Outdoor 1"),
        ("heat_pump_runs_through", "Living"), ("heat_pump_runs_through", "Veranda"),
    ]


def test_the_economics_of_two_groups_are_two_reasons_each_by_its_group() -> None:
    cheaper = reason("cop_above_break_even", basis="prior", cop=3.3, break_even=2.9)
    gas = reason("heat_pump_gas_cheaper")
    merged = advisor.merge([
        ("Living", "Outdoor 1", _advice(SOURCE_HEAT_PUMP, cheaper)), ("Office", "Office", _advice(SOURCE_NONE, gas)),
    ])
    assert [(r.code, dict(r.params)["unit"]) for r in merged.reasons] == [
        ("cop_above_break_even", "Outdoor 1"), ("heat_pump_gas_cheaper", "Office"),
    ]
    for code in ("heat_pump_cheaper", "cop_below_break_even", "cop_unknown"):
        both = advisor.merge([("A", "G", _advice(SOURCE_NONE, reason(code))), ("B", "G", _advice(SOURCE_NONE, reason(code)))])
        assert [dict(r.params)["unit"] for r in both.reasons] == ["G"], code


def test_no_demand_is_said_only_while_the_merged_source_is_none() -> None:
    none = reason("no_demand")
    cheaper = reason("cop_above_break_even", basis="prior", cop=3.3, break_even=2.9)
    heating = advisor.merge([("A", "A", _advice(SOURCE_HEAT_PUMP, cheaper)), ("B", "B", _advice(SOURCE_NONE, none))])
    assert "no_demand" not in [r.code for r in heating.reasons]
    resting = advisor.merge([("A", "A", _advice(SOURCE_NONE, none)), ("B", "B", _advice(SOURCE_NONE, none))])
    assert [r.code for r in resting.reasons] == ["no_demand"]  # once


def test_the_blocked_reasons_are_the_first_units() -> None:
    merged = advisor.merge([
        ("A", "A", _advice(SOURCE_BOILER, blocked={"midea": "outdoor_too_cold"})),
        ("B", "B", _advice(SOURCE_BOILER, blocked={"midea": "mode_boiler_only"})),
    ])
    assert merged.blocked == {"midea": "outdoor_too_cold"}


def test_the_boiler_source_of_a_unit_that_does_not_deliver_brings_the_boiler_in_beside_the_other() -> None:
    delivering = advisor.boiler_source(SOURCE_HEAT_PUMP, "heat", "active", "active", True)
    failing = advisor.boiler_source(SOURCE_HEAT_PUMP, "hands_off", "active", "active", True)
    assert (delivering, failing) == (SOURCE_HEAT_PUMP, SOURCE_BOILER)
    assert advisor.merge_sources([delivering, failing]) == SOURCE_BOTH
