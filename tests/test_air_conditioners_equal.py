"""Every air conditioner is equal unless there is a technical reason, in forms, decisions, safety, card and docs
(docs/PHASE14_HEAT_PUMP_GROUPS.md)."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from pathlib import Path

import pytest
from homeassistant.core import HomeAssistant

from custom_components.thriftherm import config_schema, learning_reset, texts
from custom_components.thriftherm.adapters.config import heat_pump_layout
from custom_components.thriftherm.adapters.inputs import SnapshotBuilder
from custom_components.thriftherm.const import (
    CONF_ROOM_DRYING,
    CONF_ROOM_DRYING_AUTO,
    CONF_ROOM_HEAT_PUMP,
    CONF_ROOM_HEAT_PUMP_UNIT,
    SOURCE_NONE,
    SYSTEM_NONE,
)
from custom_components.thriftherm.diagnostics import async_get_config_entry_diagnostics
from custom_components.thriftherm.engines import advisor, heat_pump_control, safety
from custom_components.thriftherm.engines.learning import COP_BAND_LEARNED_S, CopBand
from custom_components.thriftherm.heat_pumps import HeatPumpUnit
from custom_components.thriftherm.models import Advice, DefrostResult, reason
from custom_components.thriftherm.plan_log import PlanLog

from .conftest import PRICES, heat_pump_state, snapshot
from .test_config_flow import _open
from .test_heat_pump_cycle import DEAR, UNIT, _plant, _unit
from .test_heat_pump_readings import RUNNING, START, _build, _config, _second
from .test_heat_pump_units_form import GROUP_2, LAYOUT, _to_unit_form
from .test_integration import _setup
from .test_safety_units import _results, _with
from .test_snapshot_builder import _set_states

COMPONENT = Path(config_schema.__file__).parent
REPO = COMPONENT.parent.parent
TEXT_FILES = {"en": ["strings.json", "translations/en.json"], "de": ["translations/de.json"]}
ROOMS = {"bath": (18.5, "1"), "bed": (17.0, "2"), "living": (21.5, None)}
METER = "sensor.first_meter"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


def _strings(name: str) -> dict:
    return json.loads((COMPONENT / name).read_text())


# ------------------------------------------------------------------ wording of the forms
@pytest.mark.parametrize(("lang", "name"), [(lang, name) for lang, names in TEXT_FILES.items() for name in names])
def test_the_form_texts_say_what_the_code_does(lang: str, name: str) -> None:
    data = _strings(name)
    reset = data["options"]["step"]["reset_learning"]["description"]
    words = {"en": ("duct factor, installation", "airflow curve", "climate entity", "intake"),
             "de": ("Schlauchfaktor, der Aufstellraum", "Luftmengenkennlinie", "Climate-Entität", "Ansaug")}[lang]
    assert words[0] not in reset
    for word in words[1:]:
        assert word in reset, word

    steps = (data["config"]["step"]["midea"], data["options"]["step"]["heat_pump_group"])
    assert steps[0]["data"]["midea_power"] == steps[1]["data"]["midea_power"]
    for step in steps:
        help_text = step["data_description"]["heat_pump_cop_profile"]
        assert "Without a smart plug and" not in help_text and "Ohne Zwischenstecker und" not in help_text
        assert step["data_description"]["midea_power"]
    midea = data["config"]["step"]["midea"]["description"]
    assert "boiler control only" not in midea and "Thermensteuerung" not in midea
    assert data["options"]["error"]["first_group_in_use"] and data["options"]["error"]["first_unit_groups_left"]


# ------------------------------------------------------------------ deleting
async def test_the_first_outdoor_unit_says_that_it_goes_with_the_first_indoor_unit(hass: HomeAssistant) -> None:
    entry = await _setup(hass, options=LAYOUT)
    result = await _to_unit_form(hass, entry, "group:1", "delete")
    assert result["errors"] == {"choice": "first_group_in_use"}


async def test_the_first_indoor_unit_is_not_deleted_while_a_further_outdoor_unit_is_left(hass: HomeAssistant) -> None:
    entry = await _setup(hass, options={"heat_pump_groups": [GROUP_2]})
    result = await _to_unit_form(hass, entry, "unit:1", "delete")
    assert result["errors"] == {"choice": "first_unit_groups_left"}
    assert entry.runtime_data.config["midea_climate"] == "climate.midea"
    assert (await _open(hass, entry, "air_conditioners"))["step_id"] == "air_conditioners"


async def test_deleting_the_first_indoor_unit_takes_it_from_its_rooms(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    rooms = [
        {**r, CONF_ROOM_HEAT_PUMP: True, CONF_ROOM_DRYING: True, CONF_ROOM_DRYING_AUTO: True, CONF_ROOM_HEAT_PUMP_UNIT: "1"}
        if r["key"] == "badezimmer" else r
        for r in entry.runtime_data.config["rooms"]
    ]
    hass.config_entries.async_update_entry(entry, options={**entry.options, "rooms": rooms, "midea_min_outdoor_temp": -12.0})
    await hass.async_block_till_done()
    result = await _to_unit_form(hass, entry, "unit:1", "delete")
    assert result["type"] == "create_entry", result.get("errors")
    await hass.async_block_till_done()
    for room in entry.options["rooms"]:
        assert not room.get(CONF_ROOM_HEAT_PUMP) and not room.get(CONF_ROOM_DRYING), room["key"]
        assert CONF_ROOM_HEAT_PUMP_UNIT not in room and CONF_ROOM_DRYING_AUTO not in room
    assert entry.options["midea_min_outdoor_temp"] == config_schema.DEFAULT_HEAT_PUMP_MIN_OUTDOOR_TEMP


# ------------------------------------------------------------------ the decision's words
def _advice(source: str, *reasons) -> Advice:
    return Advice(source=source, reasons=tuple(reasons), blocked={})


def test_a_long_pause_names_its_unit() -> None:
    merged = advisor.merge([
        ("Living", "Living", _advice(SOURCE_NONE, reason("off_long_pause", hours=5))),
        ("Bedroom", "Bedroom", _advice(SOURCE_NONE, reason("off_long_pause", hours=7))),
    ])
    said = texts.render_reasons(merged.reasons, "en", {})
    assert said[0].startswith("Living: ") and said[1].startswith("Bedroom: ")


@pytest.mark.parametrize("own", [
    reason("heat_pump_runs_through", target_c=20.0), reason("heat_pump_gas_cheaper"), reason("off_long_pause", hours=5),
])
def test_an_idle_unit_does_not_say_that_no_room_needs_heat_beside_one_that_runs_or_pauses(own) -> None:
    merged = advisor.merge([
        ("A", "A", _advice(SOURCE_NONE, own)), ("B", "B", _advice(SOURCE_NONE, reason("no_demand"))),
    ])
    assert [r.code for r in merged.reasons] == [own.code]


# ------------------------------------------------------------------ learning runs
async def test_no_unit_without_sensors_begins_a_learning_run(hass: HomeAssistant, monkeypatch) -> None:
    seen = []
    decide = heat_pump_control.decide

    def _noted(inputs, memory):
        seen.append(inputs.bin_learned)
        return decide(inputs, memory)

    plant = await _plant(hass, ROOMS, units=[_unit("2", group="2")], groups=[{"key": "2", "name": "Annex"}])
    monkeypatch.setattr(heat_pump_control, "decide", _noted)
    await plant.coordinator.async_refresh()
    assert seen == [True, True]


async def test_the_first_unit_with_its_sensors_still_learns(hass: HomeAssistant, monkeypatch) -> None:
    seen = []
    decide = heat_pump_control.decide

    def _noted(inputs, memory):
        seen.append(inputs.bin_learned)
        return decide(inputs, memory)

    plant = await _plant(hass, {"bath": (18.5, "1")}, options={
        "midea_intake_temp": "sensor.in", "midea_intake_rh": "sensor.rh", "midea_outlet_temp": "sensor.out",
        "midea_airflow_curve": "300:200,900:700",
    })
    monkeypatch.setattr(heat_pump_control, "decide", _noted)
    await plant.coordinator.async_refresh()
    assert seen == [False]


# ------------------------------------------------------------------ a table of the time it had one indoor unit
async def test_a_multi_split_is_not_decided_by_a_table_learned_with_one_unit(hass: HomeAssistant) -> None:
    plant = await _plant(hass, ROOMS, units=[_unit("2")], options={"heat_pump_cop_correction_pct": -40})
    cop_map = plant.coordinator.cop_map
    cop_map.bands[cop_map.bin_of(4.0)] = CopBand(
        heat_wh=5000.0, electricity_wh=1000.0, run_s=COP_BAND_LEARNED_S + 1, last_ts=2_000_000_000.0
    )
    await plant.coordinator.async_refresh()
    data = plant.coordinator.data
    assert data["decision_cop_basis"] != "learned" and data["decision_cop"] < 3.0
    assert data["further_units"]["2"]["decision_cop"] == data["decision_cop"]
    assert cop_map.bands  # kept for when it has one unit again


# ------------------------------------------------------------------ a meter of a multi-split
async def test_the_meter_of_a_multi_split_is_not_the_first_unit_s_own(hass: HomeAssistant, freezer) -> None:
    freezer.move_to(START)
    _set_states(hass)
    hass.states.async_set(METER, "900", {"unit_of_measurement": "W"})
    hass.states.async_set("climate.second", "heat", {**RUNNING, "realtime_power": 600})
    config = {**_config([_second()]), "midea_power": METER}
    snap = _build(SnapshotBuilder(hass, config))
    assert snap.heat_pump.plug_power.entity_id is None
    assert snap.group_power["1"].value == 900.0
    assert snap.further_heat_pumps["2"].plug_power.entity_id is None
    assert safety.arrivals(snap, {}) >= {"heat_pump_power"}

    hass.states.async_set(METER, "unavailable")
    snap = _build(SnapshotBuilder(hass, config))
    issues = safety.evaluate(snap, _results(snap), meter_units={"1": "2"}).issues
    assert [i for i in issues if "power" in i] == ["midea_power_sensor_invalid:unavailable"]


# ------------------------------------------------------------------ safety without a central heat source
def test_without_a_boiler_every_unit_s_fault_degrades_the_state(two_rooms) -> None:
    from dataclasses import replace

    base = replace(snapshot(two_rooms), prices=replace(PRICES, system_type=SYSTEM_NONE))
    for fault in ({"available": False, "error_code": None}, {"error_code": 7}):
        snap = _with(base, **{"2": heat_pump_state(**fault)})
        assert safety.evaluate(snap, _results(snap)).state == "degraded", fault


# ------------------------------------------------------------------ diagnostics and entities
async def test_diagnostics_give_a_further_unit_its_whole_command(hass: HomeAssistant) -> None:
    plant = await _plant(hass, ROOMS, units=[_unit("2", group="2")], groups=[DEAR])
    await plant.coordinator.async_refresh()
    report = json.loads(json.dumps(await async_get_config_entry_diagnostics(hass, plant.entry), default=str))
    second = report["further_units"]["2"]
    assert set(second["command"]) == set(report["plans"]["midea"])
    assert second["rooms"] == ["bed"] and second["econ"]["cheaper_source"] == "boiler"


async def test_a_further_unit_has_the_sensors_of_the_first(hass: HomeAssistant) -> None:
    plant = await _plant(hass, ROOMS, units=[_unit("2")], states={
        "1": {**RUNNING, "realtime_power": 300}, "2": {**RUNNING, "realtime_power": 600},
    })
    await plant.coordinator.async_refresh()
    await hass.async_block_till_done()
    power = hass.states.get("sensor.thriftherm_heat_pump_2_electrical_power")
    assert float(power.state) == 600.0 and power.attributes["source"] == "midea_internal"
    for kind in ("thermal_power", "measured_cop"):
        assert hass.states.get(f"sensor.thriftherm_heat_pump_2_{kind}").state == "unknown"


# ------------------------------------------------------------------ the guides use the words of the forms
OLD_LABELS = {
    "de": (
        "Wenn die Wärmepumpe allein nicht reicht", "*Wärmepumpe dreht höher*", "*Wärmepumpe allein*",
        "Wechsel zur Wärmepumpe", "nur Wärmepumpe und Raumsteuerung", "Wärmepumpe und Bad-Trocknung",
        "Wird von der Wärmepumpe beheizt", "Bad-Trocknung mit der Wärmepumpe", "Wärmepumpen-Optionen",
    ),
    "en": (
        "When the heat pump alone is not enough", "*Heat pump turns up*", "*Heat pump alone*", "Switch to the heat pump",
        "heat pump and room control only", "Heat pump and bathroom drying", "Heated by the heat pump",
        "Bathroom drying with the heat pump", "heat pump options",
    ),
}


@pytest.mark.parametrize("lang", ["de", "en"])
def test_the_docs_quote_no_label_the_forms_no_longer_have(lang: str) -> None:
    found = [
        f"{path.name}: {label}"
        for path in sorted((REPO / lang).glob("*.md")) if not re.match("AENDERUNGEN|CHANGELOG", path.name)
        for label in OLD_LABELS[lang] if label.lower() in path.read_text().lower()
    ]
    assert found == []


# ------------------------------------------------------------------ the card
def _card(state: str, issues: list[str] = (), extra: str = "", decision: list = ()) -> list[str]:
    from .test_card import _run_card
    from .test_heat_pump_unit_entities import _FIRST_NAMED, _UNITS

    answer = {"codes": [r.code for r in decision], "texts": texts.render_reasons(decision, "en", {})}
    return _run_card(f"""
      const main = new (customElements.get("thriftherm-card"))();
      main.setConfig({{}});
      const hass = makeHass();
      const ask = hass.callWS;
      hass.callWS = async (msg) => (msg.type.endsWith("decision_reasons") ? {json.dumps(answer)} : ask(msg));
    """ + _UNITS + _FIRST_NAMED + f"""
      system("sensor.thriftherm_safety_state", "safety_state", "{state}",
        {{ issues: {json.dumps(list(issues))}, frost_rooms: [] }});
      system("sensor.thriftherm_decision_reason", "decision_reason", "x", {{ reason_codes: {json.dumps(answer["codes"])} }});
      {extra}
      main._compare = true;
      await shown(main, hass);
      main.hass = {{ ...hass, states: {{ ...hass.states }} }};
      const html = main.shadowRoot.innerHTML;
      const all = (re) => [...html.matchAll(re)].map((m) => m[1]);
      console.log(JSON.stringify({{
        warnings: all(/warn-text">([^<]*)</g), lines: all(/unit-line">([^<]*)</g),
        heads: all(/col-head">.*?<span>([^<]*)</g), subs: all(/class="sub">([^<]*)</g),
      }}));
    """)


def test_the_card_names_the_first_units_meter_and_error_beside_further_units() -> None:
    both = ["midea_error_code:E5", "midea_unit_error_code:2:E6", "midea_power_sensor_invalid:unavailable",
            "midea_unit_power_sensor_invalid:2:unavailable"]
    for state in ("ok", "degraded"):
        (line,) = _card(state, both)["warnings"]
        for said in ("Living room AC reports error E5", "Living room AC: power reading missing",
          "Bedroom: power reading missing"):
            assert said in line, (state, said, line)
    (line,) = _card("ok", ["midea_power_sensor_invalid:wrong_unit:VA"])["warnings"]
    assert line == "Living room AC: power sensor reports in VA, not in W or kW"


def test_the_card_shows_every_blocked_unit_by_its_name() -> None:
    blocked = """
      system("binary_sensor.thriftherm_heat_pump_blocked_for_heating", "midea_blocked", "on", { reason: "defrost" });
      hass.states["binary_sensor.thriftherm_heat_pump_2_blocked"] = { entity_id: "binary_sensor.thriftherm_heat_pump_2_blocked",
        state: "on", attributes: { reason: "fan_only" }, last_updated: "t0" };
    """
    items = [reason("heat_pump_blocked", reason="defrost", unit="Living room AC"),
             reason("heat_pump_unavailable", state="fan_only", unit="Bedroom")]
    warnings = _card("ok", extra=blocked, decision=items)["warnings"]
    assert len(warnings) == 2
    assert warnings[0].startswith("Living room AC") and warnings[1].startswith("Bedroom") and "Fan only" in warnings[1]


def test_the_card_names_the_columns_cost_and_cop_by_the_unit() -> None:
    extra = """
      const first = "sensor.thriftherm_heat_pump_command";
      hass.states[first] = { ...hass.states[first], state: "off" };
      const third = hass.states["sensor.thriftherm_heat_pump_3_command"];
      third.attributes.decision_cop = 4.2;
      third.attributes.heat_cost_eur_kwh = 0.08;
      system("sensor.thriftherm_heat_pump_cost", "midea_cost_per_kwh_thermal", "0.14", {});
      system("sensor.thriftherm_gas_cost", "gas_cost_per_kwh_thermal", "0.12", {});
    """
    result = _card("ok", extra=extra)
    assert result["heads"][0] == "Living room AC"
    assert any("COP 4.2" in line for line in result["lines"]), result["lines"]
    assert result["subs"][0].startswith("Kitchen: 8"), result["subs"]


# ------------------------------------------------------------------ audit: wording
def test_the_texts_name_the_air_conditioner_in_its_gender_and_both_central_heat_sources() -> None:
    de, en, base = _strings("translations/de.json"), _strings("translations/en.json"), _strings("strings.json")
    for part in ("config", "options"):
        assert "damit es sich lohnt" in de[part]["step"]["prices"]["description"]
    assert de["options"]["step"]["midea_tuning"]["sections"]["switching"]["name"] == "Wann sie laufen"
    for data, district in ((de, "Fernwärme"), (en, "district heating"), (base, "district heating")):
        steps = data["options"]["step"]
        assert district in steps["heat_pump_group"]["description"]
        assert district in steps["heat_pump_unit"]["data_description"]["group"]


def test_the_first_unit_keeps_its_heat_pump_names_and_a_further_one_is_named_by_its_device() -> None:
    # decided for 0.10.0: the first unit's entities keep "Wärmepumpe ..." / "Heat pump ..." (all of them, none renamed);
    # a further unit's sit on its own device, so they carry no device word, like its other entities
    want = {"strings.json": ("Heat pump command", "Command"), "translations/en.json": ("Heat pump command", "Command"),
            "translations/de.json": ("Wärmepumpen-Steuerbefehl", "Steuerbefehl")}
    for name, (first, further) in want.items():
        sensors = _strings(name)["entity"]["sensor"]
        assert (sensors["midea_command"]["name"], sensors["heat_pump_unit_command"]["name"]) == (first, further), name


# ------------------------------------------------------------------ audit: the defrost of every unit is logged
async def test_persistent_icing_of_a_further_unit_is_logged_with_its_name(
    hass: HomeAssistant, caplog, monkeypatch
) -> None:
    plant = await _plant(hass, {"bath": (18.5, "1"), "bed": (17.0, "2")}, units=[_unit("2", group="2", name="Bedroom")],
                         groups=[DEAR])
    iced = DefrostResult(True, "persistent", ("coil",), 4, "icing_suspected", None)
    monkeypatch.setattr(plant.coordinator.heat_pump_units[1].tracker, "defrost", lambda *a, **kw: (iced, False))
    caplog.clear()
    await plant.coordinator.async_refresh()
    await plant.coordinator.async_refresh()

    lines = [r for r in caplog.records if "thriftherm defrost" in r.getMessage()]
    assert [(r.levelname, "none -> persistent" in r.getMessage(), "Bedroom" in r.getMessage()) for r in lines] == [
        ("WARNING", True, True)
    ]


def test_with_one_unit_the_defrost_line_reads_as_before(caplog) -> None:
    log = PlanLog()
    with caplog.at_level("INFO"):
        log.defrost(DefrostResult(True, "persistent", (), 1, "icing_suspected", None))
    assert caplog.messages == ["thriftherm defrost: none -> persistent (-) cycles/90min=1 block=icing_suspected"]


# ------------------------------------------------------------------ audit: the table of a further outdoor unit
def test_a_unit_listed_earlier_that_moves_onto_an_outdoor_unit_keeps_its_table() -> None:
    def basis(group_of_b: str, stored=None) -> dict:
        units = [
            {"key": "2", "name": "B", "climate": "climate.second", "group": group_of_b},
            {"key": "3", "name": "C", "climate": "climate.third", "group": "2", "midea_room": "bed"},
        ]
        return learning_reset.basis(_config(units, [{"key": "2"}]), stored)

    alone = basis("1")
    multi = basis("2", alone)
    assert learning_reset.invalidated_groups(alone, multi) == set()
    assert multi["heat_pump_group:2"] == alone["heat_pump_group:2"]
    assert learning_reset.invalidated_groups(multi, basis("1", multi)) == set()


async def test_the_table_of_a_multi_split_is_not_bound_to_one_of_its_units(hass: HomeAssistant) -> None:
    second = {**_unit("2", group="2"), "midea_airflow_curve": "300:250,900:700"}
    third = {**_unit("3", group="2"), "midea_airflow_curve": "300:100,900:500"}
    plant = await _plant(hass, {"bath": (18.5, "1")}, units=[third], groups=[DEAR])
    coordinator = plant.coordinator
    group = coordinator.heat_pump_groups[1]
    group.cop_map.bands = {0: CopBand(heat_wh=300.0, electricity_wh=100.0, run_s=COP_BAND_LEARNED_S, last_ts=1.0)}
    before = dict(group.cop_map.measured_with or {})
    other = HeatPumpUnit(key="2", group=group, cfg=heat_pump_layout(_config([second], [{"key": "2"}]))[1][1])
    coordinator.heat_pump_units.insert(1, other)

    assert coordinator._bind_cop_map() == set()
    assert group.cop_map.bands and dict(group.cop_map.measured_with or {}) == before


# ------------------------------------------------------------------ audit: the compressor of a multi-split
@pytest.mark.parametrize(("hz", "sampled"), [(30, False), (0, True)])
async def test_the_rest_draw_of_a_multi_split_is_not_learned_while_its_compressor_runs(
    hass: HomeAssistant, freezer, hz, sampled
) -> None:
    plant = await _plant(hass, {"bath": (18.5, "1"), "bed": (17.0, "2")}, units=[_unit("2")],
                         options={"midea_power": METER})
    coordinator = plant.coordinator
    coordinator.set_control_mode("off")  # nothing is sent: the units stay as they are set here
    for entity in ("climate.midea", "climate.second"):
        hass.states.async_set(entity, "heat", {**UNIT, "compressor_frequency": hz})
    hass.states.async_set(METER, "250")
    await coordinator.async_refresh()
    coordinator.set_control_mode("active")
    group = coordinator.heat_pump_groups[0]
    snapshot = coordinator.data["snapshot"]
    snapshot = replace(snapshot, params=replace(snapshot.params, heat_pump_off_by_forecast=True))
    for unit in coordinator.heat_pump_units:
        unit.memory = replace(unit.memory, resting=True, manual_until_ts=None)
    runs = coordinator._unit_runs(snapshot, snapshot.params)
    for run in runs:
        run.defrost = DefrostResult(False, "none", (), 0, None, None)
    for minute in range(30):
        group.meter.meter = METER
        coordinator._observe_meters(snapshot, {}, runs, 1_000_000.0 + 60.0 * minute)

    assert bool(group.meter.rest) is sampled


# ------------------------------------------------------------------ audit: diagnostics of the first unit
async def test_the_diagnostics_tell_of_the_first_unit_what_they_tell_of_a_further_one(hass: HomeAssistant) -> None:
    plant = await _plant(hass, {"bath": (18.5, "1"), "bed": (17.0, "2")}, units=[_unit("2", group="2")], groups=[DEAR])
    await plant.coordinator.async_refresh()
    report = await async_get_config_entry_diagnostics(hass, plant.entry)

    first, second = report["first_unit"], report["further_units"]["2"]
    assert set(second) <= set(first)
    assert first["rooms"] == ["bath"] and first["decision_cop"] is not None and first["econ"] is not None
    for block in (first, second):
        assert {"run_state", "heating_available", "defrost"} <= set(block)
