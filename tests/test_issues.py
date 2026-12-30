"""Repair issues must not fire on a restart's first, not-yet-populated evaluation."""

from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from custom_components.thriftherm import issues
from custom_components.thriftherm.const import DOMAIN


class _States:
    def get(self, entity_id):
        return None


def _coordinator(available: bool):
    return SimpleNamespace(
        data={"boiler": SimpleNamespace(available=available)},
        builder=SimpleNamespace(rooms=(), params=SimpleNamespace(airflow_curve=((1, 1), (2, 2)), duct_factor=0.75)),
        has_heat_pump=False,
        has_boiler=True,
        issue_since={},
        config={},
    )


def test_boiler_data_gap_after_restart_is_not_a_repair(monkeypatch):
    hass = SimpleNamespace(states=_States())
    coord = _coordinator(available=False)
    clock = [1_000_000.0]
    monkeypatch.setattr(issues.time, "time", lambda: clock[0])

    assert "boiler_data_unavailable" not in issues.detect(hass, coord)  # just restarted
    clock[0] += issues.BOILER_UNAVAILABLE_GRACE_S - 1
    assert "boiler_data_unavailable" not in issues.detect(hass, coord)
    clock[0] += 2
    assert "boiler_data_unavailable" in issues.detect(hass, coord)  # a real, lasting gap

    coord.data["boiler"].available = True
    assert "boiler_data_unavailable" not in issues.detect(hass, coord)
    coord.data["boiler"].available = False
    assert "boiler_data_unavailable" not in issues.detect(hass, coord)  # the grace starts over


def test_the_result_of_the_cycle_that_just_ran_is_what_counts(monkeypatch):
    """The coordinator publishes its result only after the repairs are synced."""
    hass = SimpleNamespace(states=_States())
    coord = _coordinator(available=True)  # what the last cycle saw
    clock = [1_000_000.0]
    monkeypatch.setattr(issues.time, "time", lambda: clock[0])
    fresh = {"boiler": SimpleNamespace(available=False)}
    pending: set[str] = set()
    assert issues.detect(hass, coord, fresh, pending) == {} and pending == {"boiler_data_unavailable"}  # undecided
    clock[0] += issues.BOILER_UNAVAILABLE_GRACE_S + 1
    pending.clear()
    assert "boiler_data_unavailable" in issues.detect(hass, coord, fresh, pending) and not pending


def test_a_pump_mode_not_read_yet_leaves_an_ignored_notice_alone():
    hass = SimpleNamespace(states=_States())
    coord = _coordinator(available=True)
    coord.boiler_control_mode, coord.has_pump_mode, coord.pump_mode = "active", True, None
    pending: set[str] = set()
    found = issues.detect(hass, coord, None, pending)
    assert "pump_mode_post_run" not in found and "pump_mode_post_run" in pending


def _heat_pump_rooms(installed_in: str | None, duct_factor: float):
    return _units_coordinator({"1": ("1", installed_in, duct_factor, True)}, {"wohnzimmer": "1"})


def test_no_repair_about_ducts_before_the_units_room_is_known():
    """The setup asks for the heat pump before any room exists: a fresh installation has no room for it yet."""
    hass = SimpleNamespace(states=_States())
    assert "heat_stays_in_the_room" not in issues.detect(hass, _heat_pump_rooms(None, 1.0))
    assert "heat_stays_in_the_room" in issues.detect(hass, _heat_pump_rooms("badezimmer", 1.0))  # stands elsewhere, no ducts
    assert "heat_stays_in_the_room" not in issues.detect(hass, _heat_pump_rooms("wohnzimmer", 1.0))
    assert "heat_stays_in_the_room" not in issues.detect(hass, _heat_pump_rooms("badezimmer", 0.9))  # ducts fitted


def _units_coordinator(units, rooms: dict[str, str], outside=()):
    """units: key -> (group, room it stands in, duct factor, airflow curve); rooms: key -> the unit that serves it."""
    curve = ((1, 1), (2, 2))
    coord = _coordinator(available=True)
    first_room, first_duct, first_curve = units["1"][1:]
    coord.builder = SimpleNamespace(
        rooms=tuple(
            SimpleNamespace(key=key, name=key.title(), served_by_heat_pump=True, heat_pump_unit=unit, schedule_entity=None,
                            schedule_weekday="06:00-22:00", schedule_weekend="08:00-23:00")
            for key, unit in rooms.items()
        ),
        params=SimpleNamespace(airflow_curve=curve if first_curve else (), duct_factor=first_duct),
    )
    coord.has_heat_pump = True
    coord.config = {"midea_room": first_room}
    groups = {}
    coord.heat_pump_units = [
        SimpleNamespace(
            key=key, display_name="Living" if key == "1" and len(units) > 1 else None,
            group=groups.setdefault(group, SimpleNamespace(key=group)),
            cfg=SimpleNamespace(
                name=f"Unit {key}", room=None if key == "1" else room, duct_factor=1.0 if key == "1" else duct,
                airflow_curve=() if key == "1" or not has_curve else curve,
            ),
        )
        for key, (group, room, duct, has_curve) in units.items()
    ]
    return coord


def test_heat_stays_in_the_room_is_told_for_every_unit_by_its_name():
    hass = SimpleNamespace(states=_States())
    coord = _units_coordinator(
        {"1": ("1", "a", 1.0, True), "2": ("2", "c", 1.0, True)}, {"a": "1", "b": "1", "c": "2", "d": "2"},
    )
    found = issues.detect(hass, coord)
    assert found["heat_stays_in_the_room"] == {
        "translation_key": "heat_stays_in_the_room_unit", "unit": "Living", "rooms": "B",
    }
    assert found["heat_stays_in_the_room_2"] == {
        "translation_key": "heat_stays_in_the_room_unit", "unit": "Unit 2", "rooms": "D",
    }
    ducted = _units_coordinator({"1": ("1", "a", 1.0, True), "2": ("2", "c", 0.8, True)}, {"a": "1", "d": "2"})
    assert not [i for i in issues.detect(hass, ducted) if i.startswith("heat_stays")]
    unknown = _units_coordinator({"1": ("1", "a", 1.0, True), "2": ("2", None, 1.0, True)}, {"a": "1", "d": "2"})
    assert not [i for i in issues.detect(hass, unknown) if i.startswith("heat_stays")]


def test_a_room_of_a_unit_that_is_gone_is_the_first_unit_s():
    hass = SimpleNamespace(states=_States())
    coord = _units_coordinator({"1": ("1", "a", 1.0, True)}, {"a": "1", "b": "9"})
    assert issues.detect(hass, coord)["heat_stays_in_the_room"] == {"translation_key": "heat_stays_in_the_room", "rooms": "B"}


def test_the_airflow_of_every_unit_alone_on_its_outdoor_unit_is_asked_for():
    hass = SimpleNamespace(states=_States())
    one = _units_coordinator({"1": ("1", "a", 1.0, False)}, {"a": "1"})
    assert issues.detect(hass, one)["airflow_not_calibrated"] == {"translation_key": "airflow_not_calibrated"}
    both = _units_coordinator({"1": ("1", "a", 1.0, False), "2": ("2", "c", 1.0, False)}, {"a": "1"})
    found = issues.detect(hass, both)
    assert found["airflow_not_calibrated"] == {"translation_key": "airflow_not_calibrated_unit", "unit": "Living"}
    assert found["airflow_not_calibrated_2"] == {"translation_key": "airflow_not_calibrated_unit", "unit": "Unit 2"}
    second = _units_coordinator({"1": ("1", "a", 1.0, True), "2": ("2", "c", 1.0, False)}, {"a": "1"})
    assert [i for i in issues.detect(hass, second) if i.startswith("airflow")] == ["airflow_not_calibrated_2"]
    # a multi-split's COP is never measured (docs/PHASE14_HEAT_PUMP_GROUPS.md): no curve to ask for
    split = _units_coordinator({"1": ("1", "a", 1.0, False), "2": ("1", "c", 1.0, False)}, {"a": "1"})
    assert not [i for i in issues.detect(hass, split) if i.startswith("airflow")]


def test_every_unit_away_where_nothing_else_heats_is_a_repair_by_its_name(monkeypatch):
    clock = [1_000_000.0]
    monkeypatch.setattr(issues.time, "time", lambda: clock[0])
    hass = SimpleNamespace(states=_States())
    coord = _units_coordinator({"1": ("1", "a", 0.8, True), "2": ("2", "c", 0.8, True)}, {"a": "1", "c": "2"})
    coord.has_heat_source = False
    safety = SimpleNamespace(frost_rooms=(), issues=("midea_unavailable", "midea_unit_unavailable:2"))
    issues.detect(hass, coord, {"safety": safety})
    clock[0] += issues.SENSOR_MISSING_GRACE_S + 1
    found = issues.detect(hass, coord, {"safety": safety})
    assert found["heat_pump_unavailable_only_source"] == {
        "translation_key": "heat_pump_unit_unavailable_only_source", "unit": "Living",
    }
    assert found["heat_pump_unavailable_only_source_2"] == {
        "translation_key": "heat_pump_unit_unavailable_only_source", "unit": "Unit 2",
    }
    coord.has_heat_source = True
    assert not [i for i in issues.detect(hass, coord, {"safety": safety}) if i.startswith("heat_pump_unavailable")]


def test_a_curve_of_one_point_is_no_calibration():
    hass = SimpleNamespace(states=_States())
    coord = _heat_pump_rooms("wohnzimmer", 0.9)
    coord.builder.params.airflow_curve = ((600.0, 450.0),)
    assert "airflow_not_calibrated" in issues.detect(hass, coord)


async def test_an_ignored_repair_survives_the_first_cycle_after_a_restart(hass: HomeAssistant, monkeypatch) -> None:
    clock = [1_000_000.0]
    monkeypatch.setattr(issues.time, "time", lambda: clock[0])
    issue_id = "thriftherm_boiler_data_unavailable"
    registry = ir.async_get(hass)
    coord = _coordinator(available=False)
    await issues.async_sync(hass, coord)
    assert registry.async_get_issue(DOMAIN, issue_id) is None  # inside the grace time
    clock[0] += issues.BOILER_UNAVAILABLE_GRACE_S + 1
    await issues.async_sync(hass, coord)
    ir.async_ignore_issue(hass, DOMAIN, issue_id, True)
    assert registry.async_get_issue(DOMAIN, issue_id).dismissed_version is not None

    restarted = _coordinator(available=False)  # its clock for the condition starts over
    await issues.async_sync(hass, restarted)
    assert registry.async_get_issue(DOMAIN, issue_id).dismissed_version is not None  # undecided: left as it is

    restarted.data["boiler"].available = True
    await issues.async_sync(hass, restarted)
    assert registry.async_get_issue(DOMAIN, issue_id) is None  # decided: the boiler is back



def test_frost_in_the_cooling_season_is_a_repair():
    """The heat pump never heats in the cooling season (docs/PHASE12_COOLING.md §8): frost there needs a person."""
    hass = SimpleNamespace(states=_States())
    coord = _heat_pump_rooms("wohnzimmer", 0.9)
    coord.cooling_season = True
    coord.data = {"boiler": SimpleNamespace(available=True), "safety": SimpleNamespace(issues=(), frost_rooms=("wohnzimmer",))}
    found = issues.detect(hass, coord)
    assert found["frost_in_cooling_season"] == {"translation_key": "frost_in_cooling_season", "rooms": "Wohnzimmer"}
    coord.cooling_season = False
    assert "frost_in_cooling_season" not in issues.detect(hass, coord)


def test_a_missing_cooling_schedule_is_a_repair(monkeypatch):
    clock = [1_000_000.0]
    monkeypatch.setattr(issues.time, "time", lambda: clock[0])
    hass = SimpleNamespace(states=_States())
    coord = _heat_pump_rooms("wohnzimmer", 0.9)
    coord.builder.rooms[0].cooling_schedule_entity = "schedule.kuehlplan"
    coord.cooling_allowed = False
    issues.detect(hass, coord)
    clock[0] += issues.SCHEDULE_MISSING_GRACE_S + 1
    assert "cooling_schedule_missing_wohnzimmer" not in issues.detect(hass, coord)  # cooling not allowed: nothing to miss
    coord.cooling_allowed = True
    issues.detect(hass, coord)
    clock[0] += issues.SCHEDULE_MISSING_GRACE_S + 1
    found = issues.detect(hass, coord)
    assert found["cooling_schedule_missing_wohnzimmer"]["entity_id"] == "schedule.kuehlplan"


def test_two_rooms_whose_entities_collide_are_a_repair():
    """Review 2026-11-13 (K13): the cooling comfort of "Bad" and the heating comfort of "Bad cool" get one unique id,
    and Home Assistant drops one of the two entities. The form refuses such a name since; rooms that have it already
    are told, where the other room exists. A room named so on its own collides with nothing and is left alone."""
    hass = SimpleNamespace(states=_States())
    coord = _coordinator(available=True)

    def room(key: str, name: str):
        plan = {"schedule_entity": None, "schedule_weekday": "06:00-22:00", "schedule_weekend": ""}
        return SimpleNamespace(key=key, name=name, cooling_schedule_entity=None, served_by_heat_pump=key == "bad", **plan)

    coord.builder.rooms = (
        room("bad", "Bad"), room("bad_cool", "Bad cool"), room("keller_cool", "Keller cool"),
        room("flur", "Flur"), room("flur_cool", "Flur cool"),
    )
    # Only where it really happens: the other room has cooling numbers once cooling is allowed and the heat pump
    # serves it. Told without that, the repair asked to delete a room, and what it had learned, for nothing.
    coord.cooling_allowed = False
    assert not [key for key in issues.detect(hass, coord) if key.startswith("room_names_collide")]
    coord.cooling_allowed = True
    found = issues.detect(hass, coord)
    assert found["room_names_collide_bad_cool"] == {"translation_key": "room_names_collide", "room": "Bad cool", "other": "Bad"}
    assert "room_names_collide_keller_cool" not in found and "room_names_collide_flur_cool" not in found


# ------------------------------------------------------------------ a coarse threshold at a valve behind BT (2026-11-15)
def _behind_bt(coarse):
    rooms = (
        SimpleNamespace(key="bad", name="Bad", served_by_heat_pump=False, schedule_entity="schedule.bad",
                        schedule_weekday="", schedule_weekend="", cooling_schedule_entity=None),
    )
    coord = _coordinator(available=True)
    coord.builder = SimpleNamespace(rooms=rooms, params=SimpleNamespace(airflow_curve=((1, 1), (2, 2)), duct_factor=0.75))
    coord.has_heat_pump = False
    coord.coarse_valves = lambda room: coarse
    return coord


def test_a_valve_behind_better_thermostat_with_a_coarse_threshold_gets_a_hint():
    """A TRVZB at −1 opens 1 K below its setpoint only: the room stays below its target (seen 2026-11-15)."""
    hass = SimpleNamespace(states=_States())
    found = issues.detect(hass, _behind_bt((("climate.heizkorper_badezimmer", 1.0),)))
    assert found["valve_threshold_bad"] == {
        "translation_key": "valve_threshold_coarse", "room": "Bad", "valves": "climate.heizkorper_badezimmer",
        "threshold": "1.0",
    }
    assert "valve_threshold_bad" not in issues.detect(hass, _behind_bt(()))  # set finer: gone by itself


def test_a_valve_driven_directly_with_its_room_temperature_entities_switched_off_gets_a_hint():
    """Seen 2026-11-15: three TRVZBT had their sensor selection disabled in HA, nobody knew why."""
    hass = SimpleNamespace(states=_States())
    coord = _behind_bt(())
    coord.disabled_valve_entities = lambda room: ("select.heizkorper_bad_temperature_sensor_select",)
    found = issues.detect(hass, coord)
    assert found["valve_entities_disabled_bad"] == {
        "translation_key": "valve_entities_disabled", "room": "Bad",
        "entities": "select.heizkorper_bad_temperature_sensor_select",
    }
    coord.disabled_valve_entities = lambda room: ()
    assert "valve_entities_disabled_bad" not in issues.detect(hass, coord)


# ------------------------------------------------------------------ a clear bottleneck (plan Abgleich §3.2)
def test_only_a_clear_bottleneck_gets_a_repair_issue_and_it_goes_by_itself():
    """Shown by default; an issue only for three weeks of a valve fully open and a line far above the others'."""
    hass = SimpleNamespace(states=_States())
    coord = _behind_bt(())
    clear = {"room": "bad", "hours": 120.0, "hours_share": 0.8, "above_median_k": 4.6, "valve_full_share": 0.97}
    coord.data["boiler_command"] = SimpleNamespace(flow_driver_clear=clear)
    assert issues.detect(hass, coord)["flow_driver_clear_bad"] == {
        "translation_key": "flow_driver_clear", "room": "Bad", "above": "4.6", "share": "80",
    }
    coord.data["boiler_command"] = SimpleNamespace(flow_driver_clear=None)
    assert not any(key.startswith("flow_driver") for key in issues.detect(hass, coord))


def test_a_status_number_that_never_comes_is_a_repair(monkeypatch):
    """Mail 30.11.2026: the field Statenumber was set, but ebusd sent no value; *Boiler state* stayed unknown, and
    the burner and hot water went by the coarse Status01 without anybody knowing."""
    hass = SimpleNamespace(states=_States())
    coord = _coordinator(available=True)
    coord.config = {"boiler_state_number": "sensor.ebusd_bai_statenumber"}
    coord.boiler_entities = None
    coord.data["boiler"].state_number = None
    clock = [1_000_000.0]
    monkeypatch.setattr(issues.time, "time", lambda: clock[0])

    assert "boiler_state_number_silent" not in issues.detect(hass, coord)  # ebusd may not have polled it yet
    clock[0] += issues.STATE_NUMBER_SILENT_GRACE_S + 1
    found = issues.detect(hass, coord)
    assert found["boiler_state_number_silent"] == {
        "translation_key": "boiler_state_number_silent", "entity_id": "sensor.ebusd_bai_statenumber",
    }

    coord.data["boiler"].state_number = 8
    assert "boiler_state_number_silent" not in issues.detect(hass, coord)


def test_no_status_number_hint_without_the_field_or_without_boiler_data(monkeypatch):
    hass = SimpleNamespace(states=_States())
    clock = [1_000_000.0]
    monkeypatch.setattr(issues.time, "time", lambda: clock[0])
    unset = _coordinator(available=True)  # the field left empty: nothing expected
    unset.data["boiler"].state_number = None
    gone = _coordinator(available=False)  # no boiler data at all: that has its own repair
    gone.config = {"boiler_state_number": "sensor.ebusd_bai_statenumber"}
    gone.data["boiler"].state_number = None
    for coord in (unset, gone):
        issues.detect(hass, coord)
        clock[0] += issues.STATE_NUMBER_SILENT_GRACE_S + 1
        assert "boiler_state_number_silent" not in issues.detect(hass, coord)


# ------------------------------------------------------------------ audit 2026-12: outages nobody was told about
def _with_safety(*safety_issues, **coord):
    made = _behind_bt(())
    made.data["safety"] = SimpleNamespace(issues=tuple(safety_issues), frost_rooms=())
    for key, value in coord.items():
        setattr(made, key, value)
    made.heat_pump_units = _units_coordinator({"1": ("1", None, 0.75, True)}, {}).heat_pump_units
    return made


def test_a_room_without_a_temperature_for_half_an_hour_is_a_repair(monkeypatch):
    """The room called for nothing and stayed cold; it was only an attribute of the safety sensor."""
    hass = SimpleNamespace(states=_States())
    coord = _with_safety("room_temperature_missing:bad")
    clock = [1_000_000.0]
    monkeypatch.setattr(issues.time, "time", lambda: clock[0])
    assert "room_temperature_missing_bad" not in issues.detect(hass, coord)  # a sensor may be late
    clock[0] += issues.SENSOR_MISSING_GRACE_S + 1
    assert issues.detect(hass, coord)["room_temperature_missing_bad"] == {
        "translation_key": "room_temperature_missing", "room": "Bad",
    }
    coord.data["safety"] = SimpleNamespace(issues=(), frost_rooms=())
    assert "room_temperature_missing_bad" not in issues.detect(hass, coord)


def test_an_outdoor_temperature_missing_for_half_an_hour_is_a_repair(monkeypatch):
    hass = SimpleNamespace(states=_States())
    coord = _with_safety("outdoor_temperature_missing:unavailable")
    clock = [1_000_000.0]
    monkeypatch.setattr(issues.time, "time", lambda: clock[0])
    assert "outdoor_temperature_missing" not in issues.detect(hass, coord)
    clock[0] += issues.SENSOR_MISSING_GRACE_S + 1
    assert issues.detect(hass, coord)["outdoor_temperature_missing"] == {"translation_key": "outdoor_temperature_missing"}
    chosen_none = _with_safety("outdoor_temperature_missing:not_configured")
    issues.detect(hass, chosen_none)
    clock[0] += issues.SENSOR_MISSING_GRACE_S + 1
    assert "outdoor_temperature_missing" not in issues.detect(hass, chosen_none)  # no sensor chosen: the setup, no outage


@pytest.mark.parametrize(("mode", "has_heat_source", "repair"), [
    ("midea_only", True, True),  # the mode leaves the boiler blocked
    ("auto", False, True),  # there is nothing else
    ("auto", True, False),  # the boiler heats: the card says the unit is away, no repair
    ("off", False, False),  # nothing is to heat
])
def test_a_heat_pump_that_is_away_where_nothing_else_heats_is_a_repair(monkeypatch, mode, has_heat_source, repair):
    hass = SimpleNamespace(states=_States())
    coord = _with_safety("midea_unavailable", has_heat_pump=True, mode=mode, has_heat_source=has_heat_source)
    clock = [1_000_000.0]
    monkeypatch.setattr(issues.time, "time", lambda: clock[0])
    assert "heat_pump_unavailable_only_source" not in issues.detect(hass, coord)
    clock[0] += issues.SENSOR_MISSING_GRACE_S + 1
    assert ("heat_pump_unavailable_only_source" in issues.detect(hass, coord)) is repair


def test_every_issue_raised_has_its_wording_in_both_languages():
    import json
    import re
    from pathlib import Path

    component = Path(issues.__file__).parent
    keys = set(re.findall(r'"translation_key": "([a-z_]+)"', (component / "issues.py").read_text()))
    keys |= set(re.findall(r'translation_key="([a-z_]+)"', (component / "issues.py").read_text()))
    assert {"room_temperature_missing", "outdoor_temperature_missing", "heat_pump_unavailable_only_source",
            "evaluation_failing"} <= keys
    for name in ("strings.json", "translations/en.json", "translations/de.json"):
        worded = json.loads((component / name).read_text(encoding="utf-8"))["issues"]
        assert keys <= set(worded), (name, keys - set(worded))


def test_a_missing_on_second_schedule_is_a_repair(monkeypatch):
    """Deleted or renamed, the room would keep its usual schedule on the second without a word."""
    clock = [1_000_000.0]
    monkeypatch.setattr(issues.time, "time", lambda: clock[0])
    hass = SimpleNamespace(states=_States())
    coord = _heat_pump_rooms("wohnzimmer", 0.9)
    coord.builder.rooms[0].second_schedule_entity = "schedule.zweiter"
    issues.detect(hass, coord)
    clock[0] += issues.SCHEDULE_MISSING_GRACE_S + 1
    found = issues.detect(hass, coord)
    assert found["second_schedule_missing_wohnzimmer"] == {
        "translation_key": "schedule_missing", "room": "Wohnzimmer", "entity_id": "schedule.zweiter",
    }
