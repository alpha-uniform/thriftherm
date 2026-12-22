"""The heat pumps as configured: groups (outdoor units) and units (indoor units), docs/PHASE14_HEAT_PUMP_GROUPS.md."""

from __future__ import annotations

from dataclasses import FrozenInstanceError, replace

import pytest

from custom_components.thriftherm.adapters.config import (
    group_parameters,
    heat_pump_layout,
    parameters_from_config,
    room_configs_from_config,
)
from custom_components.thriftherm.config_schema import CONFIG_KEYS
from custom_components.thriftherm.const import (
    CONF_HEAT_PUMP_CLIMATE,
    CONF_HEAT_PUMP_COP_CORRECTION,
    CONF_HEAT_PUMP_COP_PROFILE,
    CONF_HEAT_PUMP_GROUPS,
    CONF_HEAT_PUMP_MIN_OUTDOOR_TEMP,
    CONF_HEAT_PUMP_UNITS,
    CONF_ROOM_HEAT_PUMP,
    CONF_ROOM_HEAT_PUMP_UNIT,
)
from custom_components.thriftherm.models import HeatPumpGroupConfig, HeatPumpUnitConfig

BASE = {CONF_HEAT_PUMP_CLIMATE: "climate.one", CONF_HEAT_PUMP_MIN_OUTDOOR_TEMP: -12.0, CONF_HEAT_PUMP_COP_CORRECTION: 5}


def _unit(key="2", climate="climate.two", group="1", name="Two") -> dict:
    return {"key": key, "name": name, "climate": climate, "group": group}


def test_the_new_keys_are_kept_when_the_options_are_saved() -> None:
    assert {CONF_HEAT_PUMP_UNITS, CONF_HEAT_PUMP_GROUPS, CONF_ROOM_HEAT_PUMP_UNIT} <= CONFIG_KEYS
    assert (CONF_HEAT_PUMP_UNITS, CONF_HEAT_PUMP_GROUPS, CONF_ROOM_HEAT_PUMP_UNIT) == (
        "heat_pump_units", "heat_pump_groups", "heat_pump_unit",
    )


def test_without_a_heat_pump_there_is_no_group_and_no_unit() -> None:
    assert heat_pump_layout({}) == ((), ())
    # further ones count only while the first is configured
    assert heat_pump_layout({CONF_HEAT_PUMP_UNITS: [_unit()], CONF_HEAT_PUMP_GROUPS: [{"key": "2"}]}) == ((), ())


def test_the_first_group_and_unit_come_from_the_flat_keys() -> None:
    groups, units = heat_pump_layout({**BASE, CONF_HEAT_PUMP_COP_PROFILE: "midea_portasplit"})
    assert groups == (HeatPumpGroupConfig("1", "1", "midea_portasplit", 5.0, -12.0),)
    assert units == (HeatPumpUnitConfig("1", "climate.one", "climate.one", "1"),)
    with pytest.raises(FrozenInstanceError):
        groups[0].key = "x"  # type: ignore[misc]


def test_the_first_group_has_the_defaults_where_nothing_is_set() -> None:
    groups, _ = heat_pump_layout({CONF_HEAT_PUMP_CLIMATE: "climate.one"})
    assert (groups[0].cop_profile, groups[0].cop_correction_pct, groups[0].min_outdoor_temp) == ("none", 0.0, -10.0)


def test_further_units_and_groups_follow_the_first_in_their_order() -> None:
    config = {
        **BASE,
        CONF_HEAT_PUMP_GROUPS: [
            {"key": "3", "name": "Garage", "heat_pump_cop_profile": "x", "heat_pump_cop_correction_pct": -10,
             "midea_min_outdoor_temp": -15},
            {"key": "2"},
        ],
        CONF_HEAT_PUMP_UNITS: [
            _unit("2", "climate.two", "3"), _unit("5", "climate.five", "2", name=""), _unit("4", "climate.four"),
        ],
    }
    groups, units = heat_pump_layout(config)
    assert [g.key for g in groups] == ["1", "3", "2"]
    assert [(u.key, u.climate, u.group) for u in units] == [
        ("1", "climate.one", "1"), ("2", "climate.two", "3"), ("5", "climate.five", "2"), ("4", "climate.four", "1"),
    ]
    garage = groups[1]
    assert (garage.name, garage.cop_profile, garage.cop_correction_pct, garage.min_outdoor_temp) == ("Garage", "x", -10.0, -15.0)
    # a missing value: the default for profile and correction, the first group's for the least outdoor temperature
    bare = groups[2]
    assert (bare.name, bare.cop_profile, bare.cop_correction_pct, bare.min_outdoor_temp) == ("2", "none", 0.0, -12.0)
    assert units[1].name == "Two" and units[2].name == "climate.five"  # no name: the entity


def test_a_unit_without_a_group_belongs_to_the_first() -> None:
    row = {"key": "2", "climate": "climate.two"}
    _, units = heat_pump_layout({**BASE, CONF_HEAT_PUMP_UNITS: [row]})
    assert units[1].group == "1"


@pytest.mark.parametrize(
    ("rows", "kept"),
    [
        ([{"name": "no key", "climate": "climate.two"}], [("1", "climate.one")]),
        ([{"key": "2", "name": "no climate"}], [("1", "climate.one")]),
        ([{"key": "2", "climate": ""}], [("1", "climate.one")]),
        ([{"key": "1", "climate": "climate.two"}], [("1", "climate.one")]),  # the first one's key
        ([_unit("2", "climate.two"), _unit("2", "climate.three")], [("1", "climate.one"), ("2", "climate.two")]),  # key twice
        ([_unit("2", "climate.two", group="9")], [("1", "climate.one")]),  # a group that is not there
        ([_unit("2", "climate.one")], [("1", "climate.one")]),  # the first one's climate
        ([_unit("2", "climate.two"), _unit("3", "climate.two")], [("1", "climate.one"), ("2", "climate.two")]),  # twice
        (["x", None, 7, ["key"]], [("1", "climate.one")]),
        ([{"key": " ", "climate": "climate.two"}], [("1", "climate.one")]),
        ("not a list", [("1", "climate.one")]),
    ],
)
def test_a_malformed_unit_row_is_skipped_and_never_raises(rows, kept) -> None:
    _, units = heat_pump_layout({**BASE, CONF_HEAT_PUMP_UNITS: rows})
    assert [(u.key, u.climate) for u in units] == kept


@pytest.mark.parametrize(
    "rows",
    [[{"name": "no key"}], [{"key": "1"}], [{"key": "2"}, {"key": "2", "name": "twice"}], ["x", None], [{"key": ""}]],
)
def test_a_malformed_group_row_is_skipped_and_never_raises(rows) -> None:
    groups, _ = heat_pump_layout({**BASE, CONF_HEAT_PUMP_GROUPS: rows})
    assert groups[0].key == "1" and len({g.key for g in groups}) == len(groups)
    assert {g.key for g in groups} <= {"1", "2"}


def test_a_group_row_with_unreadable_numbers_has_the_defaults() -> None:
    group = {"key": "2", "heat_pump_cop_correction_pct": "x", "midea_min_outdoor_temp": "cold"}
    config = {**BASE, CONF_HEAT_PUMP_GROUPS: [group]}
    groups, _ = heat_pump_layout(config)
    assert (groups[1].cop_correction_pct, groups[1].min_outdoor_temp) == (0.0, -12.0)


def test_keys_given_as_numbers_count_as_text() -> None:
    unit = {"key": 3, "climate": "climate.three", "group": 2}
    config = {**BASE, CONF_HEAT_PUMP_GROUPS: [{"key": 2}], CONF_HEAT_PUMP_UNITS: [unit]}
    groups, units = heat_pump_layout(config)
    assert [g.key for g in groups] == ["1", "2"] and [(u.key, u.group) for u in units] == [("1", "1"), ("3", "2")]


def test_the_parameters_of_the_first_group_are_the_very_same_object() -> None:
    config = {**BASE, CONF_HEAT_PUMP_GROUPS: [{"key": "2", "heat_pump_cop_profile": "x", "heat_pump_cop_correction_pct": 12}]}
    params = parameters_from_config(config)
    groups, _ = heat_pump_layout(config)
    assert group_parameters(params, groups[0]) is params
    second = group_parameters(params, groups[1])
    shifted = replace(params, heat_pump_cop_profile="x", heat_pump_cop_correction_pct=12.0, heat_pump_min_outdoor_temp=-12.0)
    assert second == shifted
    assert second is not params and params.heat_pump_cop_correction_pct == 5.0  # the first is left alone


def _rooms(**units) -> list[dict]:
    rows = []
    for key, unit in units.items():
        row = {"key": key, "name": key, "priority": 1, CONF_ROOM_HEAT_PUMP: True}
        if unit is not False:
            row[CONF_ROOM_HEAT_PUMP_UNIT] = unit
        rows.append(row)
    return rows


def test_a_room_names_the_unit_that_serves_it() -> None:
    rooms = room_configs_from_config(_rooms(a=False, b="1", c="2", d=None, e=""), unit_keys={"1", "2"})
    assert {r.key: (r.served_by_heat_pump, r.heat_pump_unit) for r in rooms} == {
        "a": (True, "1"), "b": (True, "1"), "c": (True, "2"), "d": (True, "1"), "e": (True, "1"),
    }


def test_a_room_that_names_a_unit_that_is_not_there_is_served_by_none() -> None:
    rooms = room_configs_from_config(_rooms(a="1", b="7"), unit_keys={"1"})
    assert {r.key: (r.served_by_heat_pump, r.heat_pump_unit) for r in rooms} == {"a": (True, "1"), "b": (False, None)}


def test_no_unit_at_all_serves_no_room() -> None:
    rooms = room_configs_from_config(_rooms(a=False), unit_keys=set())
    assert (rooms[0].served_by_heat_pump, rooms[0].heat_pump_unit) == (False, None)


def test_a_room_that_is_not_served_has_no_unit() -> None:
    row = {"key": "a", "name": "a", "priority": 1, CONF_ROOM_HEAT_PUMP_UNIT: "2"}
    (room,) = room_configs_from_config([row], unit_keys={"1", "2"})
    assert (room.served_by_heat_pump, room.heat_pump_unit) == (False, None)


def test_without_the_list_of_units_a_room_is_read_as_before() -> None:
    (room,) = room_configs_from_config(_rooms(a="2"))
    assert (room.served_by_heat_pump, room.heat_pump_unit) == (True, "2")
