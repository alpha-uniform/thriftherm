import pytest

from custom_components.thriftherm.engines import economics as eco
from custom_components.thriftherm.models import Prices

from .conftest import PRICES


def test_break_even_formula():
    # 0.306 * 0.84 / 0.0889 = 2.891
    assert eco.break_even_cop(PRICES) == pytest.approx(2.891, abs=0.005)
    p88 = Prices(0.306, 0.0889, 0.88, 11.45, 0.9381)
    assert eco.break_even_cop(p88) == pytest.approx(3.03, abs=0.01)


def test_cost_symmetry_at_break_even():
    be = eco.break_even_cop(PRICES)
    assert eco.heat_pump_cost_per_kwh_thermal(PRICES, be) == pytest.approx(eco.heat_cost_per_kwh_thermal(PRICES))


def test_gas_energy_conversion():
    assert eco.gas_energy_kwh(1.0, 0.9381, 11.45) == pytest.approx(10.741, abs=0.001)
    assert eco.gas_power_w(1.2, 0.9381, 11.45) == pytest.approx(12889, rel=0.001)


def test_cheaper_source_hysteresis():
    be = 3.0
    # from boiler, need +10 %
    assert eco.cheaper_source(3.2, be, 0.10, 0.05, current="boiler") == "boiler"
    assert eco.cheaper_source(3.31, be, 0.10, 0.05, current="boiler") == "midea"
    # from midea, only fall back below -5 %
    assert eco.cheaper_source(2.9, be, 0.10, 0.05, current="midea") == "midea"
    assert eco.cheaper_source(2.84, be, 0.10, 0.05, current="midea") == "boiler"
    assert eco.cheaper_source(None, be, 0.10, 0.05, current="midea") == "unknown"
    assert eco.cheaper_source(0.0, be, 0.10, 0.05) == "unknown"


def test_evaluate_reports_saving():
    res = eco.evaluate(PRICES, 3.5, 0.10, 0.05, None)
    assert res.cheaper_source == "midea"
    assert res.saving_pct is not None and res.saving_pct > 0
    res2 = eco.evaluate(PRICES, None, 0.10, 0.05, None)
    assert res2.cheaper_source == "unknown"
    assert res2.heat_pump_cost_per_kwh_thermal is None
    assert res2.saving_pct is None


def test_invalid_prices_raise():
    with pytest.raises(ValueError):
        eco.break_even_cop(Prices(0.3, 0.0, 0.84, 11.0, 0.94))
    with pytest.raises(ValueError):
        eco.heat_cost_per_kwh_thermal(Prices(0.3, 0.09, 0.0, 11.0, 0.94))


def test_a_gas_price_of_0_without_a_central_source_is_no_division_by_zero():
    """A gas price of 0 left over from an earlier setup must not crash the heat-pump-only comparison."""
    none = Prices(0.3, 0.0, 0.84, 11.0, 0.94, system_type="none")
    res = eco.evaluate(none, 3.0, 0.10, 0.05, None)
    assert res.cheaper_source == "midea"
    assert res.gas_cost_per_kwh_thermal == 0.0
    assert res.saving_pct is None


def test_the_boiler_pump_electricity_is_part_of_the_price_of_boiler_heat():
    """Measured 2026-10-17 to 26: a pump in permanent mode, 33 W, used 0.5 kWh a day for 16 kWh of heat; the heat pump
    saved it on its days, and the comparison did not know it."""
    from dataclasses import replace

    with_pump = replace(PRICES, boiler_pump_kwh_per_kwh=0.03)
    gas_only = eco.heat_cost_per_kwh_thermal(PRICES)
    assert eco.heat_cost_per_kwh_thermal(with_pump) == pytest.approx(gas_only + 0.03 * PRICES.electricity_eur_kwh)
    assert eco.break_even_cop(with_pump) < eco.break_even_cop(PRICES)
    district = replace(PRICES, system_type="district", boiler_pump_kwh_per_kwh=0.03)
    no_pump = replace(district, boiler_pump_kwh_per_kwh=0.0)
    assert eco.heat_cost_per_kwh_thermal(district) == eco.heat_cost_per_kwh_thermal(no_pump)


# ------------------------------------------------------------------ a hold against a spot price (review 14.12.2026)
def test_a_price_from_a_sensor_switches_the_source_only_once_it_held_half_an_hour():
    """A spot price that moves every quarter hour around the break-even made the source flip each time."""
    from custom_components.thriftherm.engines.economics import PRICE_HOLD_S, SourceHold, hold_source

    t0 = 1_000_000.0
    # a quarter hour of boiler, then back: nothing switches
    held, hold = hold_source("boiler", "midea", SourceHold(), t0, live=True)
    assert held == "midea" and hold == SourceHold("boiler", t0)
    held, hold = hold_source("boiler", "midea", hold, t0 + 900, live=True)
    assert held == "midea"
    held, hold = hold_source("midea", "midea", hold, t0 + 1000, live=True)
    assert held == "midea" and hold == SourceHold()
    # a lasting change switches after the hold, once
    held, hold = hold_source("boiler", "midea", hold, t0 + 2000, live=True)
    held, hold = hold_source("boiler", "midea", hold, t0 + 2000 + PRICE_HOLD_S - 1, live=True)
    assert held == "midea"
    held, hold = hold_source("boiler", "midea", hold, t0 + 2000 + PRICE_HOLD_S, live=True)
    assert held == "boiler" and hold == SourceHold()


def test_without_a_price_sensor_or_a_first_answer_the_source_is_taken_at_once():
    from custom_components.thriftherm.engines.economics import SourceHold, hold_source

    assert hold_source("boiler", "midea", SourceHold(), 0.0, live=False) == ("boiler", SourceHold())
    assert hold_source("boiler", None, SourceHold(), 0.0, live=True) == ("boiler", SourceHold())  # first cycle
    assert hold_source("unknown", "midea", SourceHold("boiler", 0.0), 9.0, live=True) == ("unknown", SourceHold())
