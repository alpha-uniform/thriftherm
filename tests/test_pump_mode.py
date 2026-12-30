"""The names of the boiler's pump mode (d.18) as ebusd publishes it."""

import pytest

from custom_components.thriftherm.engines import pump_mode


@pytest.mark.parametrize(
    ("payload", "mode"),
    [
        ("post_run", "post_run"),
        ("post run", "post_run"),
        ("value=post_run [Pumpenbetriebsart für den Heizbetrieb]", "post_run"),
        ("post_run [x]", "post_run"),
        ("post run [a=b]", "post_run"),
        ("value=post_run", "post_run"),
        ('{"value": {"value": "post_run"}}', "post_run"),
        ('{"0": "post_run"}', "post_run"),
        ("0", "post_run"),
        ("permanent", "permanent"),
        ("comfort", "permanent"),
        ("1", "permanent"),
        ("winter", "winter"),
        ("eco", "eco"),
        ("7", "7"),
        ('{"value": {"value": 7}}', "7"),
    ],
)
def test_every_format_of_ebusd_is_understood(payload: str, mode: str) -> None:
    assert pump_mode.parse(payload) == mode


@pytest.mark.parametrize(
    "payload",
    ["", "-", "{", "{}", '{"value": {"value": null}}', '{"a": 1, "b": 2}', "sometimes", '{"value": {"value": true}}'],
)
def test_no_value_is_none(payload: str) -> None:
    assert pump_mode.parse(payload) is None


def test_only_two_modes_are_offered() -> None:
    assert pump_mode.OFFERED == ("post_run", "permanent")
    assert [pump_mode.shown_number(mode) for mode in ("post_run", "permanent", "winter", "eco", "7")] == ["0", "1", "2", "3", "7"]
