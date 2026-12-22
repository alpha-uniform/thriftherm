"""The record of heat pump commands with several units: each command finds its own entry again."""

from __future__ import annotations

import pytest

from custom_components.thriftherm.models import HeatPumpCommand
from custom_components.thriftherm.plan_log import PlanLog


def _command(action: str = "start", target: float = 21.0, reason: str = "x") -> HeatPumpCommand:
    return HeatPumpCommand(
        plan="heat", action=action, hvac_mode="heat", target_temp=target, fan_mode="auto", load="eco", reason=reason
    )


def test_the_entry_of_the_first_unit_looks_as_before() -> None:
    log = PlanLog()
    assert log.heat_pump(_command(), 100.0, True) is True
    assert log.command_log[-1] == {
        "ts": 100, "action": "start", "target": 21.0, "fan": "auto", "load": "eco", "reason": "x", "sent": True,
    }


def test_the_entry_of_a_further_unit_carries_its_key() -> None:
    log = PlanLog()
    assert log.heat_pump(_command(), 100.0, True, unit="2") is True
    assert log.command_log[-1]["unit"] == "2"
    log.heat_pump(_command(target=19.0), 101.0, True)
    assert "unit" not in log.command_log[-1]  # the first unit's entry has none


def test_not_sent_hits_the_entry_of_its_own_unit_when_another_was_recorded_after_it() -> None:
    log = PlanLog()
    log.heat_pump(_command(target=21.0), 100.0, True)
    log.heat_pump(_command(target=19.0), 100.0, True, unit="2")
    log.heat_pump(_command(target=18.0), 100.0, True, unit="3")
    log.not_sent("2")
    sent = {entry.get("unit"): entry["sent"] for entry in log.command_log}
    assert sent == {None: True, "2": False, "3": True}
    log.not_sent()  # the first unit
    assert {entry.get("unit"): entry["sent"] for entry in log.command_log} == {None: False, "2": False, "3": True}


def test_went_out_updates_the_entry_of_a_repeat_of_its_own_unit() -> None:
    log = PlanLog()
    log.heat_pump(_command(), 100.0, True, unit="2")
    log.not_sent("2")
    log.heat_pump(_command(), 160.0, True)  # the first unit's, in between
    assert log.heat_pump(_command(), 160.0, True, unit="2") is False  # the same command, due again: on record once
    log.went_out(170.0, "2")
    entry = next(e for e in log.command_log if e.get("unit") == "2")
    assert entry["sent"] is True and entry["ts"] == 170
    assert [e for e in log.command_log if e.get("unit") == "2"] == [entry]
    assert next(e for e in log.command_log if "unit" not in e)["ts"] == 160  # the other entry is left as it was


def test_nothing_sent_takes_only_the_entry_of_its_own_unit_off() -> None:
    log = PlanLog()
    log.heat_pump(_command(target=21.0), 100.0, True)
    log.heat_pump(_command(target=19.0), 100.0, True, unit="2")
    log.heat_pump(_command(action="adjust", target=18.0), 100.0, True, unit="3")
    log.nothing_sent("2")
    assert [e.get("unit") for e in log.command_log] == [None, "3"]
    log.nothing_sent("2")  # nothing recorded for it now: nothing goes
    assert [e.get("unit") for e in log.command_log] == [None, "3"]


@pytest.mark.parametrize("unit", [None, "2"])
def test_a_command_that_was_not_recorded_is_not_taken_off_by_its_nothing_sent(unit) -> None:
    log = PlanLog()
    log.heat_pump(_command(), 100.0, False, unit=unit)
    log.not_sent(unit)
    assert log.heat_pump(_command(), 160.0, True, unit=unit) is False  # a repeat of one that did not go out
    log.nothing_sent(unit)  # recorded False: its entry stays
    assert len(log.command_log) == 1


def test_a_repeat_is_judged_against_the_last_entry_of_its_unit() -> None:
    log = PlanLog()
    log.heat_pump(_command(target=19.0), 100.0, True, unit="2")
    log.not_sent("2")
    log.heat_pump(_command(target=21.0), 100.0, True)  # the first unit, with another command
    # the same command again for the second unit: a repeat though the last entry of the log is another unit's
    assert log.heat_pump(_command(target=19.0), 160.0, True, unit="2") is False
    assert len([e for e in log.command_log if e.get("unit") == "2"]) == 1
