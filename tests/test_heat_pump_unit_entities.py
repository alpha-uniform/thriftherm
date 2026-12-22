"""Further air conditioners as entities, devices, wording and diagnostics (docs/PHASE14_HEAT_PUMP_GROUPS.md, step 4, part E)."""

from __future__ import annotations

import json
import time

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components.thriftherm import texts
from custom_components.thriftherm.diagnostics import async_get_config_entry_diagnostics
from custom_components.thriftherm.models import Reason

from .test_heat_pump_cycle import DEAR, UNIT, _plant, _unit

LAYOUT = {
    "units": [_unit("2", name="Bedroom"), _unit("3", group="2", name="Kitchen")],
    "groups": [DEAR],
}
ROOMS = {"bath": (18.5, "1"), "bed": (17.0, "2"), "kitchen": (17.0, "3"), "living": (21.5, None)}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


async def _two_further(hass: HomeAssistant):
    return await _plant(hass, ROOMS, **LAYOUT)


# ---------------------------------------------------------------------------------------- entities and devices


async def test_each_further_unit_has_a_device_and_nine_entities_and_the_first_has_none_of_them(hass: HomeAssistant) -> None:
    plant = await _two_further(hass)
    await plant.coordinator.async_refresh()
    await hass.async_block_till_done()
    entry_id = plant.entry.entry_id
    registry = er.async_get(hass)

    for key in ("2", "3"):
        for kind, domain in (
            ("command", "sensor"), ("blocked", "binary_sensor"), ("cop", "sensor"), ("thermal_power", "sensor"),
            ("electrical_power", "sensor"), ("measured_cop", "sensor"), ("run_state", "sensor"),
            ("defrost_suspected", "binary_sensor"), ("heating_available", "binary_sensor"),
        ):
            object_id = {"defrost_suspected": "defrost_or_icing_suspected", "heating_available": "available_for_heating"}
            entity_id = f"{domain}.thriftherm_heat_pump_{key}_{object_id.get(kind, kind)}"
            item = registry.async_get(entity_id)
            assert item is not None, entity_id
            assert item.unique_id == f"{entry_id}_heat_pump_{key}_{kind}"
            assert item.translation_key == f"heat_pump_unit_{kind}"
    assert registry.async_get("sensor.thriftherm_heat_pump_1_command") is None  # the first unit keeps its own entities
    assert registry.async_get("sensor.thriftherm_heat_pump_command") is not None

    devices = dr.async_get(hass)
    hub = devices.async_get_device_by_identifier(("thriftherm", entry_id), entry_id)
    second = devices.async_get_child_device_by_identifier(("thriftherm", f"{entry_id}_heat_pump_2"), entry_id)
    assert second is not None and second.name == "Bedroom" and second.parent_device_id == hub.id
    assert devices.async_get_child_device_by_identifier(("thriftherm", f"{entry_id}_heat_pump_3"), entry_id).name == "Kitchen"
    assert registry.async_get("sensor.thriftherm_heat_pump_2_command").device_id == second.id


async def test_no_object_id_of_a_further_unit_names_a_brand(hass: HomeAssistant) -> None:
    plant = await _two_further(hass)
    registry = er.async_get(hass)
    items = er.async_entries_for_config_entry(registry, plant.entry.entry_id)
    ids = [e.entity_id for e in items if "_heat_pump_2_" in e.entity_id]
    assert len(ids) == 9 and not any("midea" in i for i in ids)


async def test_the_command_of_a_unit_tells_what_it_does_and_which_rooms_it_serves(hass: HomeAssistant) -> None:
    plant = await _two_further(hass)
    await plant.coordinator.async_refresh()
    await hass.async_block_till_done()
    data = plant.coordinator.data["further_units"]["2"]

    state = hass.states.get("sensor.thriftherm_heat_pump_2_command")
    assert state.state == data["command"].plan
    attrs = state.attributes
    assert attrs["unit_key"] == "2" and attrs["unit_name"] == "Bedroom"
    assert attrs["group"] == "1" and attrs["group_name"] == data["group_name"]
    assert attrs["rooms"] == ["bed"] and attrs["served_rooms"] == ["bed"]
    assert attrs["reason"] == data["command"].reason and attrs["action"] == data["command"].action
    assert attrs["resting"] is data["resting"] and "latched_setpoint_c" in attrs and "blockers" in attrs
    assert attrs["control_mode"] == plant.coordinator.data["control_mode"]
    third = hass.states.get("sensor.thriftherm_heat_pump_3_command").attributes
    assert third["group"] == "2" and third["group_name"] == "Dear" and third["rooms"] == ["kitchen"]


async def test_the_block_of_a_unit_is_on_with_its_reason_and_off_without(hass: HomeAssistant) -> None:
    plant = await _two_further(hass)
    coordinator = plant.coordinator
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.thriftherm_heat_pump_2_blocked").state == "off"

    coordinator.heat_pump_units[0].tracker.block_until = time.time() + 3600
    coordinator.heat_pump_units[0].tracker.block_reason = "icing_lockout_active"
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    blocked = hass.states.get("binary_sensor.thriftherm_heat_pump_2_blocked")
    assert blocked.state == "on" and blocked.attributes["reason"] == "icing_lockout_active"
    assert hass.states.get("binary_sensor.thriftherm_heat_pump_3_blocked").state == "off"  # another group


async def test_the_block_of_a_unit_is_off_in_a_mode_that_does_not_use_the_heat_pump(hass: HomeAssistant) -> None:
    plant = await _two_further(hass)
    coordinator = plant.coordinator
    coordinator.set_mode("boiler_only")
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    for key in ("2", "3"):
        blocked = hass.states.get(f"binary_sensor.thriftherm_heat_pump_{key}_blocked")
        assert blocked.state == "off" and blocked.attributes["reason"] is None
    assert hass.states.get("binary_sensor.thriftherm_heat_pump_blocked_for_heating").state == "off"


async def test_the_cop_of_a_unit_is_the_one_its_group_decides_by(hass: HomeAssistant) -> None:
    plant = await _two_further(hass)
    await plant.coordinator.async_refresh()
    await hass.async_block_till_done()
    data = plant.coordinator.data["further_units"]

    for key in ("2", "3"):
        state = hass.states.get(f"sensor.thriftherm_heat_pump_{key}_cop")
        assert data[key]["decision_cop"] is not None
        assert float(state.state) == pytest.approx(data[key]["decision_cop"], abs=0.01)
        assert state.attributes["basis"] == data[key]["decision_cop_basis"]
    # the first group's unit goes by the first group's COP, the dear group's curve is lower
    first = plant.coordinator.data["decision_cop"]
    assert float(hass.states.get("sensor.thriftherm_heat_pump_2_cop").state) == pytest.approx(first, abs=0.01)
    assert float(hass.states.get("sensor.thriftherm_heat_pump_3_cop").state) < plant.coordinator.data["decision_cop"]


async def test_a_unit_without_data_this_cycle_is_unknown_not_an_error(hass: HomeAssistant) -> None:
    plant = await _two_further(hass)
    await plant.coordinator.async_refresh()
    coordinator = plant.coordinator
    coordinator.data = {**coordinator.data, "further_units": {}}
    coordinator.async_update_listeners()
    await hass.async_block_till_done()

    assert hass.states.get("sensor.thriftherm_heat_pump_2_command").state == "unknown"
    assert hass.states.get("binary_sensor.thriftherm_heat_pump_2_blocked").state == "unknown"
    assert hass.states.get("sensor.thriftherm_heat_pump_2_cop").state == "unknown"


async def test_with_one_heat_pump_there_are_no_unit_entities_or_devices(hass: HomeAssistant) -> None:
    plant = await _plant(hass, {"bath": (18.5, "1"), "living": (21.5, None)})
    registry = er.async_get(hass)
    items = er.async_entries_for_config_entry(registry, plant.entry.entry_id)
    assert not [e for e in items if "heat_pump_unit" in (e.translation_key or "")]
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), plant.entry.entry_id)
    identifiers = {i for d in devices for _, i in d.identifiers}
    assert not any("_heat_pump_" in i for i in identifiers)


async def test_a_removed_unit_takes_its_device_and_entities_with_it(hass: HomeAssistant) -> None:
    from custom_components.thriftherm import _device_still_provided, async_remove_config_entry_device

    plant = await _two_further(hass)
    entry = plant.entry
    devices = dr.async_get(hass)
    second = devices.async_get_child_device_by_identifier(("thriftherm", f"{entry.entry_id}_heat_pump_2"), entry.entry_id)

    assert _device_still_provided(entry, second, set(), {"2", "3"})
    assert not await async_remove_config_entry_device(hass, entry, second)  # configured: kept
    assert not _device_still_provided(entry, second, set(), {"3"})

    await hass.config_entries.async_unload(entry.entry_id)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "heat_pump_units": [u for u in entry.options["heat_pump_units"] if u["key"] != "2"]}
    )
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert devices.async_get_child_device_by_identifier(("thriftherm", f"{entry.entry_id}_heat_pump_2"), entry.entry_id) is None
    third = devices.async_get_child_device_by_identifier(("thriftherm", f"{entry.entry_id}_heat_pump_3"), entry.entry_id)
    assert third is not None
    assert er.async_get(hass).async_get("sensor.thriftherm_heat_pump_2_command") is None
    assert er.async_get(hass).async_get("sensor.thriftherm_heat_pump_3_command") is not None


# ---------------------------------------------------------------------------------------- wording


def test_the_safety_issues_of_a_unit_have_wording_in_both_languages() -> None:
    en, de = texts.SAFETY_ISSUES["en"], texts.SAFETY_ISSUES["de"]
    assert en["midea_unit_unavailable"] == "{unit} not reachable" and de["midea_unit_unavailable"] == "{unit} nicht erreichbar"
    assert en["midea_unit_error_code"] == "{unit} reports error {code}"
    assert de["midea_unit_error_code"] == "{unit} meldet Fehler {code}"
    assert en.keys() == de.keys()


def test_a_reason_about_a_unit_gets_its_name_in_front_and_one_without_stays_as_it_was() -> None:
    plain = texts.render_reason(Reason("heat_pump_unavailable", (("state", "off"),)), "en", {})
    named = texts.render_reason(Reason("heat_pump_unavailable", (("state", "off"), ("unit", "Bedroom"))), "en", {})
    assert named == f"Bedroom: {plain}"
    german = texts.render_reason(Reason("no_demand", (("unit", "Küche"),)), "de", {})
    assert german.startswith("Küche: ")
    assert texts.render_reason(Reason("no_demand", ()), "de", {}) == german.removeprefix("Küche: ")


def test_the_card_asks_for_the_wording_of_a_unit_line_in_both_languages() -> None:
    for lang in ("en", "de"):
        assert "{name}" in texts.CARD[lang]["unit_line"] and "{reason}" in texts.CARD[lang]["unit_line"]
        assert "{name}" in texts.CARD[lang]["unit_line_plain"] and "{reason}" not in texts.CARD[lang]["unit_line_plain"]
    assert texts.CARD["en"].keys() == texts.CARD["de"].keys()


# ---------------------------------------------------------------------------------------- the first unit's name


async def test_the_first_unit_and_its_group_are_called_by_the_friendly_name_of_its_climate_entity(hass: HomeAssistant) -> None:
    plant = await _plant(hass, ROOMS, states={"1": {**UNIT, "friendly_name": "Living room AC"}}, **LAYOUT)
    await plant.coordinator.async_refresh()
    await hass.async_block_till_done()
    data = plant.coordinator.data

    named = {dict(r.params)["unit"] for r in data["advice"].reasons if "unit" in dict(r.params)}
    assert "Living room AC" in named and "climate.midea" not in named
    assert data["further_units"]["2"]["group_name"] == "Living room AC"  # the first group has no entity of its own
    assert data["further_units"]["3"]["group_name"] == "Dear"
    assert hass.states.get("sensor.thriftherm_heat_pump_2_command").attributes["group_name"] == "Living room AC"
    assert hass.states.get("sensor.thriftherm_heat_pump_command").attributes["unit_name"] == "Living room AC"
    report = json.loads(json.dumps(await async_get_config_entry_diagnostics(hass, plant.entry), default=str))
    layout = report["heat_pump_layout"]
    assert layout["groups"][0]["name"] == "Living room AC" and layout["groups"][1]["name"] == "Dear"
    assert layout["units"][0]["name"] == "Living room AC" and layout["units"][1]["name"] == "Bedroom"


async def test_the_first_unit_is_called_by_its_entity_without_a_state_and_follows_a_new_name(hass: HomeAssistant) -> None:
    plant = await _two_further(hass)
    hass.states.async_remove("climate.midea")
    await plant.coordinator.async_refresh()
    assert plant.coordinator.data["further_units"]["2"]["group_name"] == "climate.midea"
    assert hass.states.get("sensor.thriftherm_heat_pump_command").attributes["unit_name"] == "climate.midea"
    hass.states.async_set("climate.midea", "off", {**UNIT, "friendly_name": "Hall"})
    await plant.coordinator.async_refresh()
    assert plant.coordinator.data["midea_unit_name"] == "Hall"


async def test_with_one_unit_nothing_is_named(hass: HomeAssistant) -> None:
    named = {"1": {**UNIT, "friendly_name": "Living room AC"}}
    plant = await _plant(hass, {"bath": (18.5, "1"), "living": (21.5, None)}, states=named)
    await plant.coordinator.async_refresh()
    await hass.async_block_till_done()
    assert "unit_name" not in hass.states.get("sensor.thriftherm_heat_pump_command").attributes
    assert plant.coordinator.data["midea_unit_name"] is None
    assert plant.coordinator.heat_pump_units[0].display_name is None
    assert all("unit" not in dict(r.params) for r in plant.coordinator.data["advice"].reasons)


# ---------------------------------------------------------------------------------------- diagnostics


async def test_diagnostics_list_the_further_units_and_the_layout(hass: HomeAssistant) -> None:
    plant = await _two_further(hass)
    await plant.coordinator.async_refresh()
    report = json.loads(json.dumps(await async_get_config_entry_diagnostics(hass, plant.entry), default=str))

    further = report["further_units"]
    assert set(further) == {"2", "3"}
    assert set(further["2"]) == {
        "name", "group", "rooms", "command", "econ", "blocked", "resting", "decision_cop", "decision_cop_basis", "measured",
        "gate_reasons", "run_state", "heating_available", "defrost",
    }
    assert further["2"]["name"] == "Bedroom" and further["2"]["group"] == "1" and further["3"]["group"] == "2"
    layout = report["heat_pump_layout"]
    assert [g["key"] for g in layout["groups"]] == ["1", "2"]
    assert layout["groups"][1] == {
        "key": "2", "name": "Dear", "cop_profile": layout["groups"][1]["cop_profile"], "cop_correction_pct": -40.0,
        "min_outdoor_temp": layout["groups"][1]["min_outdoor_temp"],
    }
    assert [(u["key"], u["name"], u["group"], u["climate"]) for u in layout["units"]] == [
        ("1", "midea", "1", "climate.midea"),  # no friendly name: what Home Assistant makes of the entity
        ("2", "Bedroom", "1", "climate.second"),
        ("3", "Kitchen", "2", "climate.third"),
    ]


async def test_diagnostics_say_nothing_of_further_units_with_one_heat_pump(hass: HomeAssistant) -> None:
    plant = await _plant(hass, {"bath": (18.5, "1"), "living": (21.5, None)})
    await plant.coordinator.async_refresh()
    report = await async_get_config_entry_diagnostics(hass, plant.entry)
    assert "further_units" not in report and "heat_pump_layout" not in report


# ---------------------------------------------------------------------------------------- the card (run in node)

from .test_card import _run_card  # noqa: E402

_UNITS = """
      const system = (entity_id, tk, state, attributes, device_id) => {
        hass.entities[entity_id] = { entity_id, platform: "thriftherm", translation_key: tk, device_id };
        hass.states[entity_id] = { entity_id, state, attributes, last_updated: "t0" };
      };
      system("sensor.thriftherm_heat_pump_command", "midea_command", "heat", { reason: "room_below_target" });
      system("sensor.thriftherm_heat_pump_2_command", "heat_pump_unit_command", "off",
        { unit_key: "2", unit_name: "Bedroom", reason: "no_demand" }, "u2");
      system("sensor.thriftherm_heat_pump_3_command", "heat_pump_unit_command", "heat",
        { unit_key: "3", unit_name: "Kitchen", reason: "room_below_target" }, "u3");
      system("binary_sensor.thriftherm_heat_pump_2_blocked", "heat_pump_unit_blocked", "off", {}, "u2");
      system("sensor.thriftherm_heat_pump_3_cop", "heat_pump_unit_cop", "3.1", {}, "u3");
      hass.devices.u2 = { name: "Bedroom" };
      hass.devices.u3 = { name: "Kitchen" };
"""


def test_the_card_collects_every_unit_and_leaves_them_out_of_the_system_entities() -> None:
    result = _run_card("""
      const main = new (customElements.get("thriftherm-card"))();
      main.setConfig({});
      const hass = makeHass();
    """ + _UNITS + """
      await shown(main, hass);
      const model = main._model;
      console.log(JSON.stringify({
        units: main._units().map((u) => u.key),
        system_command: model.system.midea_command,
        leaked: Object.keys(model.system).filter((k) => k.startsWith("heat_pump_unit")),
      }));
    """)

    assert result == {"units": ["2", "3"], "system_command": "sensor.thriftherm_heat_pump_command", "leaked": []}


def test_the_comparison_has_one_line_per_further_unit_with_its_state_and_reason() -> None:
    result = _run_card("""
      const main = new (customElements.get("thriftherm-card"))();
      main.setConfig({});
      const hass = makeHass();
    """ + _UNITS + """
      main._compare = true;
      await shown(main, hass);
      const html = main.shadowRoot.innerHTML;
      console.log(JSON.stringify({ lines: [...html.matchAll(/unit-line">([^<]*)</g)].map((m) => m[1]) }));
    """)

    assert result["lines"] == [
        f"Bedroom: off ({texts.label('no_demand', 'en')})", f"Kitchen: heat ({texts.label('room_below_target', 'en')})",
    ]


def test_a_unit_that_heats_makes_the_source_line_say_the_heat_pump_heats() -> None:
    result = _run_card("""
      const main = new (customElements.get("thriftherm-card"))();
      main.setConfig({});
      const hass = makeHass();
    """ + _UNITS + """
      const first = "sensor.thriftherm_heat_pump_command";
      hass.states[first] = { ...hass.states[first], state: "off" };
      await shown(main, hass);
      const html = main.shadowRoot.innerHTML;
      console.log(JSON.stringify({ headline: (html.match(/class="headline">([^<]*)</) || [])[1] }));
    """)

    from custom_components.thriftherm import texts as card_texts

    assert result["headline"] == card_texts.CARD["en"]["heat_pump_heats"]


def test_the_safety_lines_of_a_unit_name_the_unit() -> None:
    result = _run_card("""
      const main = new (customElements.get("thriftherm-card"))();
      main.setConfig({});
      const hass = makeHass();
    """ + _UNITS + """
      system("sensor.thriftherm_safety_state", "safety_state", "degraded",
        { issues: ["midea_unit_unavailable:2", "midea_unit_error_code:3:E5", "midea_unit_unavailable:9"], frost_rooms: [] });
      await shown(main, hass);
      const warnings = [...main.shadowRoot.innerHTML.matchAll(/warn-text">([^<]*)</g)].map((m) => m[1]);
      console.log(JSON.stringify({ warnings }));
    """)

    assert len(result["warnings"]) == 1
    assert "Bedroom not reachable" in result["warnings"][0]
    assert "Kitchen reports error E5" in result["warnings"][0]
    assert "9 not reachable" in result["warnings"][0]  # no entity names it: its key


def test_a_renamed_unit_device_is_the_name_the_card_uses() -> None:
    result = _run_card("""
      const main = new (customElements.get("thriftherm-card"))();
      main.setConfig({});
      const hass = makeHass();
    """ + _UNITS + """
      hass.devices.u2 = { name: "Bedroom", name_by_user: "Guest room" };
      main._compare = true;
      await shown(main, hass);
      console.log(JSON.stringify({ lines: [...main.shadowRoot.innerHTML.matchAll(/unit-line">([^<]*)</g)].map((m) => m[1]) }));
    """)

    assert result["lines"][0].startswith("Guest room: ")


def test_without_further_units_the_card_has_no_unit_lines() -> None:
    result = _run_card("""
      const main = new (customElements.get("thriftherm-card"))();
      main.setConfig({});
      const hass = makeHass();
      const id = "sensor.thriftherm_heat_pump_command";
      hass.entities[id] = { entity_id: id, platform: "thriftherm", translation_key: "midea_command" };
      hass.states[id] = { entity_id: id, state: "heat", attributes: { reason: "room_below_target" }, last_updated: "t0" };
      main._compare = true;
      await shown(main, hass);
      const html = main.shadowRoot.innerHTML;
      console.log(JSON.stringify({ lines: html.includes('class="unit-line"'), units: main._model.units.length }));
    """)

    assert result == {"lines": False, "units": 0}


def test_a_room_served_by_a_further_unit_that_heats_shows_the_heat_pump_badge() -> None:
    result = _run_card("""
      const main = new (customElements.get("thriftherm-card"))();
      main.setConfig({});
      const hass = makeHass();
    """ + _UNITS + """
      hass.states["sensor.thriftherm_heat_pump_3_command"].attributes.served_rooms = ["wohnzimmer"];
      await shown(main, hass);
      const html = main.shadowRoot.innerHTML;
      const rooms = html.split('class="room-name"').slice(1);
      console.log(JSON.stringify({ badges: rooms.map((r) => r.includes('class="icon hp"')) }));
    """)

    assert sorted(result["badges"]) == [False, True]


# ---------------------------------------------------------------------------------------- trouble of a unit while safety is ok

_FIRST_NAMED = """
      hass.states["sensor.thriftherm_heat_pump_command"].attributes.unit_name = "Living room AC";
"""


def _warnings_with(lang: str, safety_state: str, issues: list[str], named: bool = True) -> list[str]:
    result = _run_card(f"""
      const main = new (customElements.get("thriftherm-card"))();
      main.setConfig({{}});
      const hass = makeHass();
      hass.language = "{lang}";
      const german = {json.dumps(texts.card_texts(lang))};
      hass.callWS = async (msg) => (msg.type.endsWith("card_texts") ? german : {{ codes: [], texts: [] }});
    """ + _UNITS + (_FIRST_NAMED if named else "") + f"""
      system("sensor.thriftherm_safety_state", "safety_state", "{safety_state}",
        {{ issues: {json.dumps(issues)}, frost_rooms: [] }});
      await shown(main, hass);
      const html = main.shadowRoot.innerHTML;
      console.log(JSON.stringify({{ warnings: [...html.matchAll(/warn-text">([^<]*)</g)].map((m) => m[1]) }}));
    """)
    return result["warnings"]


def test_a_further_units_trouble_is_a_hint_on_the_card_while_safety_is_ok() -> None:
    warnings = _warnings_with("en", "ok", ["midea_unit_unavailable:2", "midea_unit_error_code:3:E5", "boiler_overheated"])
    assert warnings == ["Kitchen reports error E5"]
    assert _warnings_with("en", "ok", []) == []
    assert _warnings_with("en", "ok", ["midea_unavailable"]) == []  # the first unit's alone: as with one unit


def test_a_further_units_trouble_is_said_once_in_the_safety_line_when_safety_is_not_ok() -> None:
    warnings = _warnings_with("en", "degraded", ["midea_unit_unavailable:2"])
    assert len(warnings) == 1 and "Bedroom not reachable" in warnings[0]


def test_the_first_units_trouble_names_it_beside_further_units_and_not_alone() -> None:
    warnings = _warnings_with("en", "degraded", ["midea_unavailable", "midea_error_code:E7"])
    assert len(warnings) == 1
    assert "Living room AC not reachable" in warnings[0] and "Living room AC reports error E7" in warnings[0]
    alone = _warnings_with("en", "degraded", ["midea_unavailable", "midea_error_code:E7"], named=False)
    assert "Heat pump not reachable" in alone[0] and "Heat pump reports error E7" in alone[0]


def test_the_hint_and_the_first_units_name_are_there_in_german_too() -> None:
    assert _warnings_with("de", "ok", ["midea_unit_error_code:2:E5"]) == ["Bedroom meldet Fehler E5"]
    warnings = _warnings_with("de", "degraded", ["midea_unavailable"])
    assert "Living room AC nicht erreichbar" in warnings[0]


async def test_a_further_unit_shows_its_run_state_defrost_and_availability(hass: HomeAssistant) -> None:
    plant = await _two_further(hass)
    await plant.coordinator.async_refresh()
    await hass.async_block_till_done()
    unit = plant.coordinator.data["further_units"]["2"]

    run_state = hass.states.get("sensor.thriftherm_heat_pump_2_run_state")
    assert run_state.state == unit["result"].run_state and run_state.attributes["issues"] == list(unit["result"].issues)
    defrost = hass.states.get("binary_sensor.thriftherm_heat_pump_2_defrost_or_icing_suspected")
    assert defrost.state == "off" and defrost.attributes["kind"] == "none" and "cycles_last_90min" in defrost.attributes
    available = hass.states.get("binary_sensor.thriftherm_heat_pump_2_available_for_heating")
    assert available.state == ("on" if unit["result"].heating_available else "off")


@pytest.mark.parametrize("mode", ["auto", "boiler_only"])
@pytest.mark.parametrize("away", ["first", "second"])
def test_an_unit_out_of_reach_is_warned_about_alike_whichever_it_is(mode: str, away: str) -> None:
    first = away == "first"
    issues = ["midea_unavailable" if first else "midea_unit_unavailable:2"]
    blocked, key, device = (
        ("binary_sensor.thriftherm_heat_pump_blocked_for_heating", "midea_blocked", "undefined") if first
        else ("binary_sensor.thriftherm_heat_pump_2_blocked", "heat_pump_unit_blocked", '"u2"')
    )
    state = "off" if mode == "boiler_only" else "on"
    result = _run_card("""
      const main = new (customElements.get("thriftherm-card"))();
      main.setConfig({});
      const hass = makeHass();
    """ + _UNITS + _FIRST_NAMED + f"""
      system("sensor.thriftherm_mode", "mode", "{mode}", {{}});
      system("sensor.thriftherm_safety_state", "safety_state", "ok", {{ issues: {json.dumps(issues)}, frost_rooms: [] }});
      system("{blocked}", "{key}", "{state}", {{ reason: "unavailable" }}, {device});
      await shown(main, hass);
      const html = main.shadowRoot.innerHTML;
      console.log(JSON.stringify({{ warnings: [...html.matchAll(/warn-text">([^<]*)</g)].map((m) => m[1]) }}));
    """)

    name = "Living room AC" if first else "Bedroom"
    assert len(result["warnings"]) == (0 if mode == "boiler_only" else 1), result["warnings"]
    assert mode == "boiler_only" or result["warnings"][0].startswith(f"{name} blocked")


@pytest.mark.parametrize(("lang", "expected"), [("en", "{}: changed by hand"), ("de", "{}: von Hand geändert")])
def test_a_change_by_hand_names_the_units_it_happened_to(lang: str, expected: str) -> None:
    def warnings(script: str) -> list[str]:
        return _run_card(f"""
          const main = new (customElements.get("thriftherm-card"))();
          main.setConfig({{}});
          const hass = makeHass();
          hass.language = "{lang}";
          const wording = {json.dumps(texts.card_texts(lang))};
          hass.callWS = async (msg) => (msg.type.endsWith("card_texts") ? wording : {{ codes: [], texts: [] }});
        """ + _UNITS + _FIRST_NAMED + script + """
          await shown(main, hass);
          const html = main.shadowRoot.innerHTML;
          console.log(JSON.stringify({ warnings: [...html.matchAll(/warn-text">([^<]*)</g)].map((m) => m[1]) }));
        """)["warnings"]

    second = warnings('hass.states["sensor.thriftherm_heat_pump_2_command"].attributes.reason = "manual_takeover";')
    assert second == [expected.format("Bedroom")]
    both = warnings("""
      hass.states["sensor.thriftherm_heat_pump_command"].attributes.manual_by = "x";
      hass.states["sensor.thriftherm_heat_pump_3_command"].attributes.reason = "manual_takeover";
    """)
    assert both == [expected.format("Living room AC, Kitchen")]
