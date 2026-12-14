"""Prices from sensors: a dynamic or monthly index tariff instead of a typed price."""

from __future__ import annotations

from datetime import datetime

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.thriftherm.adapters.inputs import SnapshotBuilder
from custom_components.thriftherm.config_schema import PRICE_KEYS, merge_prices
from custom_components.thriftherm.const import (
    CONF_ELECTRICITY_PRICE,
    CONF_ELECTRICITY_PRICE_ENTITY,
    CONF_GAS_PRICE,
    CONF_GAS_PRICE_ENTITY,
)
from custom_components.thriftherm.engines import economics

from .test_integration import _entry_data, _set_states

START = datetime(2026, 1, 15, 12, 0, tzinfo=dt_util.UTC)


def _builder(hass: HomeAssistant, **extra) -> SnapshotBuilder:
    data = _entry_data()
    data[CONF_ELECTRICITY_PRICE] = 0.30
    data[CONF_GAS_PRICE] = 0.10
    return SnapshotBuilder(hass, {**data, **extra})


def _prices(builder: SnapshotBuilder):
    return builder.build("auto", overrides={}, drying_states={}, away_return_ts=None, boosts={}, room_temps={}).prices


async def test_without_sensors_the_typed_prices_apply(hass: HomeAssistant, freezer) -> None:
    freezer.move_to(START)
    _set_states(hass)
    prices = _prices(_builder(hass))
    assert (prices.electricity_eur_kwh, prices.gas_eur_kwh) == (0.30, 0.10)
    assert (prices.electricity_from, prices.gas_from) == (None, None)


@pytest.mark.parametrize(
    ("state", "unit", "expected"),
    [
        ("0.21", "€/kWh", 0.21),
        ("0.21", "EUR/kWh", 0.21),
        ("21", "ct/kWh", 0.21),
        ("210", "€/MWh", 0.21),
        ("0.21", None, 0.21),
        ("-0.05", "€/kWh", -0.05),  # a dynamic tariff below zero: the heat pump pays at any COP
    ],
)
async def test_a_price_sensor_replaces_the_typed_price(hass: HomeAssistant, freezer, state, unit, expected) -> None:
    freezer.move_to(START)
    _set_states(hass)
    attrs = {"unit_of_measurement": unit} if unit else {}
    hass.states.async_set("sensor.power_price", state, attrs)
    prices = _prices(_builder(hass, **{CONF_ELECTRICITY_PRICE_ENTITY: "sensor.power_price"}))
    assert prices.electricity_eur_kwh == pytest.approx(expected)
    assert prices.electricity_from == "sensor.power_price"
    assert prices.gas_eur_kwh == 0.10


@pytest.mark.parametrize(
    ("state", "unit"),
    [
        ("unavailable", "€/kWh"),
        ("unknown", "€/kWh"),
        ("abc", "€/kWh"),
        ("nan", "€/kWh"),
        ("0.21", "kWh"),  # not a price
        ("25", "€/kWh"),  # a cent value in the euro unit: out of any sane range
    ],
)
async def test_an_unusable_sensor_leaves_the_typed_price(hass: HomeAssistant, freezer, state, unit) -> None:
    freezer.move_to(START)
    _set_states(hass)
    hass.states.async_set("sensor.power_price", state, {"unit_of_measurement": unit})
    prices = _prices(_builder(hass, **{CONF_ELECTRICITY_PRICE_ENTITY: "sensor.power_price"}))
    assert prices.electricity_eur_kwh == 0.30
    assert prices.electricity_from is None


async def test_a_missing_sensor_leaves_the_typed_price(hass: HomeAssistant, freezer) -> None:
    freezer.move_to(START)
    _set_states(hass)
    prices = _prices(_builder(hass, **{CONF_GAS_PRICE_ENTITY: "sensor.gone"}))
    assert prices.gas_eur_kwh == 0.10
    assert prices.gas_from is None


async def test_gas_sensor_never_reads_zero_or_below(hass: HomeAssistant, freezer) -> None:
    freezer.move_to(START)
    _set_states(hass)
    hass.states.async_set("sensor.gas_price", "0", {"unit_of_measurement": "€/kWh"})
    prices = _prices(_builder(hass, **{CONF_GAS_PRICE_ENTITY: "sensor.gas_price"}))
    assert prices.gas_eur_kwh == 0.10


async def test_a_price_held_for_a_month_still_counts(hass: HomeAssistant, freezer) -> None:
    """A monthly index changes once a month: no age limit on a price."""
    freezer.move_to(START)
    _set_states(hass)
    hass.states.async_set("sensor.gas_price", "0.085", {"unit_of_measurement": "€/kWh"})
    builder = _builder(hass, **{CONF_GAS_PRICE_ENTITY: "sensor.gas_price"})
    freezer.move_to(datetime(2026, 2, 14, 12, 0, tzinfo=dt_util.UTC))
    _set_states(hass)
    hass.states.async_set("sensor.gas_price", "0.085", {"unit_of_measurement": "€/kWh"})
    assert _prices(builder).gas_eur_kwh == 0.085


async def test_the_live_price_moves_the_break_even(hass: HomeAssistant, freezer) -> None:
    """Sun at the injection price makes the heat pump pay where the grid price does not."""
    freezer.move_to(START)
    _set_states(hass)
    hass.states.async_set("sensor.power_price", "0.40", {"unit_of_measurement": "€/kWh"})
    builder = _builder(hass, **{CONF_ELECTRICITY_PRICE_ENTITY: "sensor.power_price"})
    evening = economics.break_even_cop(_prices(builder))
    hass.states.async_set("sensor.power_price", "0.20", {"unit_of_measurement": "€/kWh"})
    noon = economics.break_even_cop(_prices(builder))
    assert noon == pytest.approx(evening / 2)


def test_clearing_a_price_sensor_removes_it() -> None:
    stored = {CONF_ELECTRICITY_PRICE: 0.3, CONF_ELECTRICITY_PRICE_ENTITY: "sensor.a", CONF_GAS_PRICE_ENTITY: "sensor.b"}
    merge_prices(stored, PRICE_KEYS, {CONF_ELECTRICITY_PRICE: 0.31, CONF_GAS_PRICE: 0.1})
    assert stored[CONF_ELECTRICITY_PRICE_ENTITY] is None
    assert stored[CONF_GAS_PRICE_ENTITY] is None


def test_a_gas_sensor_the_form_did_not_show_is_kept() -> None:
    """The district heating form shows no gas price: its gas sensor must survive a switch back to gas."""
    stored = {CONF_GAS_PRICE_ENTITY: "sensor.b"}
    merge_prices(stored, PRICE_KEYS, {CONF_ELECTRICITY_PRICE: 0.31})
    assert stored[CONF_GAS_PRICE_ENTITY] == "sensor.b"
