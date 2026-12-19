"""The efficiency of a condensing boiler by its return temperature (issue #14)."""

from __future__ import annotations

import pytest

from custom_components.thriftherm.engines import boiler_efficiency as be
from custom_components.thriftherm.engines.boiler_efficiency import BoilerReturn

T0 = 1_800_000_000.0


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


def _burnt(flow: float, ret: float, minutes: int = 180, start: BoilerReturn | None = None, t0: float = T0) -> BoilerReturn:
    seen = start or BoilerReturn()
    for i in range(minutes + 1):
        seen = be.track(seen, t0 + i * 60, flow, ret, burning=True)
    return seen


def test_the_typed_efficiency_holds_at_the_reference_return_and_rises_with_a_cooler_one() -> None:
    assert be.efficiency(0.84, be.REFERENCE_RETURN_C) == pytest.approx(0.84)
    at = [be.efficiency(0.84, t) for t in (25, 30, 35, 40, 45, 50, 55, 60, 70)]
    assert at == sorted(at, reverse=True)
    assert 0.02 < at[1] - 0.84 < 0.10  # 30 °C


# (return °C, efficiency in % of Hs): the line for mains gas in figure 2 of BRE CONSP:02 (2016), boilers in British homes
BRE_GAS = ((25, 97.95), (30, 96.9), (35, 95.6), (40, 94.0), (45, 92.0), (50, 89.4), (52, 88.2), (55, 87.9), (74, 86.7))


def test_the_curve_is_that_of_the_boilers_in_british_homes() -> None:
    for return_c, percent in BRE_GAS:
        assert be.efficiency(0.84, return_c) - 0.84 == pytest.approx((percent - 92.0) / 100, abs=0.003), return_c


def test_the_curve_is_steep_while_the_flue_gas_condenses_and_nearly_flat_above_its_dew_point() -> None:
    condensing = be.efficiency(0.84, 40) - be.efficiency(0.84, 50)
    dry = be.efficiency(0.84, be.DEW_POINT_C + 2) - be.efficiency(0.84, be.DEW_POINT_C + 12)
    assert condensing > 3 * dry >= 0


def test_the_efficiency_never_leaves_the_bounds() -> None:
    assert be.efficiency(0.98, 20) <= be.MAX_EFFICIENCY
    assert be.efficiency(1.05, 20) == 1.05  # typed above the bound: left as typed
    assert be.efficiency(0.84, -40) == be.efficiency(0.84, be.COOLEST_RETURN_C)
    assert be.efficiency(0.84, None) == 0.84


def test_the_return_is_expected_from_the_planned_flow_by_what_was_seen_while_the_burner_ran() -> None:
    seen = _burnt(50.0, 40.0)
    assert be.expected_return(seen) == pytest.approx(40.0, abs=0.2)
    # a milder day: a lower flow, and a return that lies less far below it
    mild = seen
    for i in range(6 * 60):
        mild = be.track(mild, T0 + 181 * 60 + i * 60, 35.0, None, burning=False)
    assert be.expected_return(mild) == pytest.approx(30.0, abs=0.5)


def test_a_return_gone_cold_while_the_heat_pump_heats_says_nothing_about_the_boiler() -> None:
    seen = _burnt(50.0, 40.0)
    for i in range(12 * 60):
        seen = be.track(seen, T0 + 181 * 60 + i * 60, 50.0, 21.0, burning=False)
    assert be.expected_return(seen) == pytest.approx(40.0, abs=0.2)


def test_without_an_hour_of_burning_there_is_no_expected_return() -> None:
    assert be.expected_return(BoilerReturn()) is None
    assert be.expected_return(_burnt(50.0, 40.0, minutes=30)) is None
    assert be.expected_return(_burnt(50.0, 40.0, minutes=90)) is not None


def test_readings_that_cannot_be_are_left_out() -> None:
    seen = _burnt(50.0, 40.0)
    for flow, ret in ((50.0, 120.0), (50.0, None), (None, 40.0), (22.0, 21.0), (50.0, float("nan"))):
        assert be.track(seen, T0 + 181 * 60, flow, ret, burning=True).ratio == seen.ratio
    # a gap of hours between two cycles is not counted as burning
    assert be.track(seen, T0 + 10 * 3600, 50.0, 45.0, burning=True).burnt_s == seen.burnt_s


def test_a_return_above_the_planned_flow_counts_as_the_flow_itself() -> None:
    """A boiler at its smallest output overshoots a low flow; left out, only its cooler minutes would be learned."""
    seen = BoilerReturn()
    for i in range(241):
        seen = be.track(seen, T0 + i * 60, 35.0, (25.0, 33.0, 38.0, 41.0)[i % 4], burning=True)
    assert be.expected_return(seen) == pytest.approx((25 + 33 + 35 + 35) / 4, abs=0.3)
    assert be.expected_return(_burnt(35.0, 60.0)) == pytest.approx(35.0)


def test_without_a_planned_flow_for_hours_no_return_is_expected() -> None:
    seen = _burnt(50.0, 40.0)
    end = T0 + 180 * 60
    for i in range(1, 60):
        seen = be.track(seen, end + i * 60, None, 21.0, burning=False)
    assert be.expected_return(seen, end + 3600) == pytest.approx(40.0, abs=0.2)
    for i in range(60, 240):
        seen = be.track(seen, end + i * 60, None, 21.0, burning=False)
    assert be.expected_return(seen, end + 4 * 3600) is None
    # a flow planned again: the ratio learned still holds, with the new flow and not the one of hours ago
    seen = be.track(seen, end + 24 * 3600, 35.0, None, burning=False)
    assert be.expected_return(seen, end + 24 * 3600) == pytest.approx(30.0, abs=0.2)


def test_it_survives_the_store_and_a_broken_store_starts_anew() -> None:
    seen = _burnt(50.0, 40.0)
    assert BoilerReturn.from_storage(seen.to_storage()) == seen
    for raw in (None, [], {"ratio": "x"}, {"ratio": 5, "burnt_s": 9000}, {"ratio": True, "burnt_s": 1}):
        assert BoilerReturn.from_storage(raw) == BoilerReturn()


def _seen(flow: float = 40.0, ret: float = 30.0) -> BoilerReturn:
    import time

    return _burnt(flow, ret, t0=time.time() - 181 * 60)


async def _cost(hass, options: dict, seen: BoilerReturn | None) -> tuple[float, object]:
    from .test_integration import _setup

    entry = await _setup(hass, options=options)
    coordinator = entry.runtime_data
    if seen is not None:
        coordinator.boiler_return = seen
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    return float(hass.states.get("sensor.thriftherm_heat_cost_per_kwh_boiler").state), entry


async def test_the_option_lowers_the_boiler_heat_price_with_a_cool_return_and_the_break_even_says_so(hass) -> None:
    plain, entry = await _cost(hass, {}, _seen())
    assert await hass.config_entries.async_remove(entry.entry_id)
    cost, entry = await _cost(hass, {"boiler_efficiency_by_return": True}, _seen())
    assert cost < plain * 0.99
    attributes = hass.states.get("sensor.thriftherm_break_even_cop").attributes
    assert attributes["boiler_efficiency"] > 0.84 and attributes["boiler_return_expected"] < be.REFERENCE_RETURN_C

    coordinator = entry.runtime_data
    await coordinator.async_save_store(force=True)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.boiler_return.burnt_s > 3600  # kept through a restart


@pytest.mark.parametrize("options", [{"boiler_efficiency_by_return": True, "boiler_condensing": False}, {}])
async def test_a_boiler_that_does_not_condense_and_the_option_off_keep_the_typed_efficiency(hass, options) -> None:
    await _cost(hass, options, _seen())
    attributes = hass.states.get("sensor.thriftherm_break_even_cop").attributes
    assert attributes["boiler_efficiency"] == 0.84 and attributes["boiler_return_expected"] is None


async def test_without_enough_burning_the_typed_efficiency_holds(hass) -> None:
    await _cost(hass, {"boiler_efficiency_by_return": True}, None)
    assert hass.states.get("sensor.thriftherm_break_even_cop").attributes["boiler_efficiency"] == 0.84


async def test_the_return_is_watched_while_the_burner_heats_and_not_while_the_heating_is_blocked(hass, freezer) -> None:
    from .test_integration import _setup

    coordinator = (await _setup(hass)).runtime_data
    for _ in range(5):
        freezer.tick(60)
        await coordinator.async_refresh()
    assert coordinator.data["boiler_command"].burner_heating
    watched = coordinator.boiler_return
    assert watched.burnt_s == pytest.approx(300, abs=70) and 0.0 < watched.ratio < 1.0
    hass.states.async_set("sensor.gas_flow", "0")
    hass.states.async_set("sensor.return", "21.0", {"unit_of_measurement": "°C"})
    for _ in range(5):
        freezer.tick(60)
        await coordinator.async_refresh()
    assert coordinator.boiler_return.ratio == watched.ratio
