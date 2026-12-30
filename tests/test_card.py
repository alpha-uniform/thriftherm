"""The dashboard card: served by the integration, loaded with its version, worded from texts.py."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.thriftherm import card, texts
from custom_components.thriftherm.const import CONF_ROOMS

from .test_integration import _entry_data, _set_states, _setup
from .test_thermostat_silent import _register_bt_and_valve

COMPONENT = Path(__file__).resolve().parent.parent / "custom_components" / "thriftherm"
VERSION = json.loads((COMPONENT / "manifest.json").read_text())["version"]


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


async def test_the_card_is_served(hass: HomeAssistant, hass_client) -> None:
    assert await async_setup_component(hass, "http", {})
    await _setup(hass)

    response = await (await hass_client()).get(card.CARD_URL)

    assert response.status == 200
    body = await response.text()
    assert 'customElements.define("thriftherm-card"' in body
    assert body == card.CARD_FILE.read_text()


async def test_dashboards_load_the_card_with_the_version_in_its_address(hass: HomeAssistant) -> None:
    assert await async_setup_component(hass, "http", {})
    hass.config.components.add("frontend")  # its own setup needs the frontend package, which tests lack
    with patch("homeassistant.components.frontend.add_extra_js_url") as add_js:
        await _setup(hass)

    add_js.assert_called_once_with(hass, f"/thriftherm/thriftherm-card.js?v={VERSION}-{card.card_digest()}")


async def test_without_a_web_server_the_integration_still_starts(hass: HomeAssistant) -> None:
    with patch("homeassistant.components.frontend.add_extra_js_url") as add_js:
        await _setup(hass)

    add_js.assert_not_called()
    assert hass.states.get("sensor.thriftherm_badezimmer_target_temperature") is not None


async def test_the_card_gets_its_wording_in_the_language_of_the_viewer(hass: HomeAssistant, hass_ws_client) -> None:
    await _setup(hass)
    client = await hass_ws_client(hass)

    await client.send_json({"id": 1, "type": "thriftherm/card_texts", "language": "de-CH"})
    german = await client.receive_json()
    await client.send_json({"id": 2, "type": "thriftherm/card_texts", "language": "fr"})
    english = await client.receive_json()

    assert german["success"] and german["result"]["card"]["comfort"] == "Komfort"
    assert german["result"]["paused_because"]["no_heating_run"] == "die Therme gerade nicht heizt"
    assert english["result"]["language"] == "en" and english["result"]["card"]["comfort"] == "Comfort"


async def test_a_room_tells_where_its_temperature_comes_from_and_its_key(hass: HomeAssistant) -> None:
    await _setup(hass)

    bath = hass.states.get("sensor.thriftherm_badezimmer_target_temperature")
    living = hass.states.get("sensor.thriftherm_wohnzimmer_target_temperature")

    assert bath.attributes["temperature_entity"] == "sensor.bath_temp"
    assert bath.attributes["room_key"] == "badezimmer"
    assert living.attributes["temperature_entity"] == "sensor.living_temp"
    assert "current_temperature" not in bath.attributes  # read at its source, not copied into every row


async def _refresh(hass: HomeAssistant) -> None:
    await hass.config_entries.async_entries("thriftherm")[0].runtime_data.async_refresh()
    await hass.async_block_till_done()


async def test_the_temperature_entity_moves_to_the_valve_while_it_stands_in(hass: HomeAssistant) -> None:
    _register_bt_and_valve(hass)
    data = _entry_data()
    data[CONF_ROOMS][0]["climate_entity"] = "climate.bath_bt"
    _set_states(hass)
    # Better Thermostat keeps showing the dead room sensor; the valve behind it measures the room
    hass.states.async_set("climate.bath_bt", "heat", {"temperature": 21.0, "current_temperature": 18.5})
    hass.states.async_set("climate.bath_trv", "heat", {"temperature": 21.0, "current_temperature": 20.0})
    entry = MockConfigEntry(domain="thriftherm", data=data, unique_id="thriftherm", title="Thriftherm")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    target = "sensor.thriftherm_badezimmer_target_temperature"
    assert hass.states.get(target).attributes["temperature_entity"] == "sensor.bath_temp"

    hass.states.async_set("sensor.bath_temp", "unavailable")
    await _refresh(hass)
    assert hass.states.get(target).attributes["temperature_entity"] == "climate.bath_trv"

    hass.states.async_set("sensor.bath_temp", "19.0")
    await _refresh(hass)
    assert hass.states.get(target).attributes["temperature_entity"] == "sensor.bath_temp"


async def test_a_room_without_a_temperature_names_no_source(hass: HomeAssistant) -> None:
    await _setup(hass)
    hass.states.async_set("sensor.living_temp", "unavailable")
    await _refresh(hass)

    living = hass.states.get("sensor.thriftherm_wohnzimmer_target_temperature")
    assert living.attributes["temperature_entity"] is None


def test_card_wording_exists_in_both_languages() -> None:
    assert texts.CARD["en"].keys() == texts.CARD["de"].keys()
    assert texts.PAUSED_BECAUSE["en"].keys() == texts.PAUSED_BECAUSE["de"].keys()
    assert texts.SAFETY_ISSUES["en"].keys() == texts.SAFETY_ISSUES["de"].keys()


def test_every_word_the_card_asks_for_exists() -> None:
    source = card.CARD_FILE.read_text()
    # every quoted key in the first argument of this._t(...), also where an expression picks it
    # (a string compared with === is a value, not a key)
    asked = {key for arg in re.findall(r"this\._t\(([^,)]*)", source) for key in re.findall(r'(?<!== )"([a-z_]+)"', arg)}
    asked |= {"editor_title", "editor_rooms", "editor_up", "editor_down"}  # read through a local t() in the editor
    assert {"gas", "district", "heat_pump_heats", "comfort"} <= asked
    assert asked <= texts.CARD["en"].keys()
    assert "type: `${DOMAIN}/card_texts`" in source and card.WS_TEXTS == "thriftherm/card_texts"
    assert "type: `${DOMAIN}/decision_reasons`" in source and card.WS_REASONS == "thriftherm/decision_reasons"


async def test_the_card_gets_the_decision_reasons_in_the_language_of_the_viewer(hass: HomeAssistant, hass_ws_client) -> None:
    hass.config.language = "en"
    await _setup(hass)
    client = await hass_ws_client(hass)

    await client.send_json({"id": 1, "type": "thriftherm/decision_reasons", "language": "de"})
    german = (await client.receive_json())["result"]
    sensor = hass.states.get("sensor.thriftherm_decision_reason")

    assert german["codes"] == sensor.attributes["reason_codes"]
    assert "heat_pump_unavailable" in german["codes"]
    index = german["codes"].index("heat_pump_unavailable")
    assert german["texts"][index].startswith("Wärmepumpe nicht heizbereit")
    assert sensor.attributes["reasons"][index].startswith("heat pump not ready")


def test_every_safety_issue_has_wording() -> None:
    source = (COMPONENT / "engines" / "safety.py").read_text()
    codes = set(re.findall(r'issues\.append\(f?"([a-z_]+)', source))
    assert codes and codes <= texts.SAFETY_ISSUES["en"].keys()


def test_a_safety_issue_with_wording_of_its_own_for_its_detail_is_shown_with_it() -> None:
    # review 2026-11-08 (#R15): a power sensor refused for its unit read "power reading missing"
    source = card.CARD_FILE.read_text()
    assert "safety_issues[`${code}:${detail}`] || this._texts.safety_issues[code]" in source
    assert "unit: rest.join(\":\")" in source


def test_every_reason_the_learning_pauses_for_has_wording() -> None:
    source = (COMPONENT / "coordinator.py").read_text() + (COMPONENT / "sensor.py").read_text()
    codes = set(re.findall(r'learning_blocked\.append\("([a-z_]+)"\)', source)) | {"no_heating_run", "rooms_heating_up"}
    assert codes and codes <= texts.PAUSED_BECAUSE["en"].keys()


async def test_a_room_names_its_schedule_helper(hass: HomeAssistant) -> None:
    data = _entry_data()
    data[CONF_ROOMS][0]["schedule_entity"] = "schedule.bath"
    _set_states(hass)
    entry = MockConfigEntry(domain="thriftherm", data=data, unique_id="thriftherm", title="Thriftherm")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    bath = hass.states.get("sensor.thriftherm_badezimmer_target_temperature")
    living = hass.states.get("sensor.thriftherm_wohnzimmer_target_temperature")
    assert bath.attributes["schedule_entity"] == "schedule.bath"
    assert living.attributes["schedule_entity"] is None


def test_a_stalled_room_names_the_temperature_it_calls_again_at() -> None:
    from dataclasses import replace

    from custom_components.thriftherm.engines import heat_call
    from custom_components.thriftherm.sensor import ROOM_SENSORS

    from .test_heat_call import rr

    demand = next(d for d in ROOM_SENSORS if d.key == "demand")
    stalled = replace(rr(temp=20.8, target=21.0), boiler_call=heat_call.CALL_STALLED, stalled_target=21.0)
    assert demand.attr_fn(stalled)["calls_again_below"] == round(21.0 - heat_call.STALL_RELEASE_K, 1)
    assert demand.attr_fn(replace(stalled, boiler_call=heat_call.CALL_CALLING))["calls_again_below"] is None


def test_a_drying_started_by_hand_says_so_and_back_to_automatic_ends_it() -> None:
    """The cards offer "back to automatic" for it: the action ends a drying asked for with the button, not one after a shower."""
    from dataclasses import replace

    from custom_components.thriftherm.binary_sensor import ROOM_BINARY
    from custom_components.thriftherm.models import DryingState

    from .test_heat_call import rr

    drying = next(d for d in ROOM_BINARY if d.key == "drying_mode")
    by_button = replace(rr(temp=20.8, target=22.0), drying=DryingState(True, 0.0, None, manual=True))
    assert drying.attr_fn(by_button)["by_hand"] is True
    assert drying.attr_fn(replace(by_button, drying=DryingState(True, 0.0, None)))["by_hand"] is False
    card_js = card.CARD_FILE.read_text()
    assert '"room_drying_mode"' in card_js and "attributes.by_hand === true" in card_js


async def test_a_heat_pump_the_mode_does_not_use_is_no_problem_until_a_mode_uses_it(hass: HomeAssistant) -> None:
    """Unplugged in "boiler only" (2026-10-21) its problem sensor stayed on; "off" uses no heat pump either.

    Switched to a mode that uses it, the sensor is on again with the same switch, no cycle later.
    The reason stays all along: it says what keeps the heat pump from heating, only the problem follows the mode."""
    await _setup(hass)
    hass.states.async_set("climate.midea", "unavailable")  # the unit unplugged
    seen = []
    for mode in ("boiler_only", "off", "auto", "midea_only"):
        await hass.services.async_call(
            "select", "select_option", {"entity_id": "select.thriftherm_operating_mode", "option": mode}, blocking=True
        )
        blocked = hass.states.get("binary_sensor.thriftherm_heat_pump_blocked_for_heating")
        seen.append((mode, blocked.state, blocked.attributes["reason"]))

    assert seen == [
        ("boiler_only", "off", "unavailable"),
        ("off", "off", "unavailable"),
        ("auto", "on", "unavailable"),
        ("midea_only", "on", "unavailable"),
    ]


# Issue #1 (2026-10-18): loaded with `add_extra_js_url` only, the card was missing now and then in Firefox
# and the companion app ("Custom element not found"); a dashboard resource for it, added by hand, cured it.


async def _with_dashboards(hass: HomeAssistant, lovelace: dict | None = None) -> None:
    assert await async_setup_component(hass, "http", {})
    assert await async_setup_component(hass, "lovelace", {"lovelace": lovelace or {}})
    hass.config.components.add("frontend")  # its own setup needs the frontend package, which tests lack


def _card_resources(hass: HomeAssistant) -> list[dict]:
    return [r for r in hass.data["lovelace"].resources.async_items() if r["url"].split("?")[0] == card.CARD_URL]


async def test_the_card_is_a_dashboard_resource_with_the_version_in_its_address(hass: HomeAssistant) -> None:
    await _with_dashboards(hass)
    with patch("homeassistant.components.frontend.add_extra_js_url") as add_js:
        await _setup(hass)

    assert [(r["type"], r["url"]) for r in _card_resources(hass)] == [("module", card.card_url(VERSION, card.card_digest()))]
    add_js.assert_not_called()  # loaded once: as a resource, not a second time on every page


async def test_a_resource_for_the_card_added_by_hand_is_brought_to_the_current_address(hass: HomeAssistant) -> None:
    await _with_dashboards(hass)
    await hass.data["lovelace"].resources.async_create_item({"res_type": "module", "url": card.CARD_URL})
    with patch("homeassistant.components.frontend.add_extra_js_url"):
        await _setup(hass)

    assert [r["url"] for r in _card_resources(hass)] == [card.card_url(VERSION, card.card_digest())]  # no second one


async def test_with_resources_in_yaml_the_card_is_loaded_on_every_page_as_before(hass: HomeAssistant) -> None:
    await _with_dashboards(hass, {"resource_mode": "yaml", "resources": []})
    with patch("homeassistant.components.frontend.add_extra_js_url") as add_js:
        await _setup(hass)

    add_js.assert_called_once_with(hass, card.card_url(VERSION, card.card_digest()))


async def test_removing_thriftherm_removes_its_dashboard_resource(hass: HomeAssistant) -> None:
    await _with_dashboards(hass)
    await hass.data["lovelace"].resources.async_create_item({"res_type": "module", "url": "/local/other-card.js"})
    with patch("homeassistant.components.frontend.add_extra_js_url"):
        entry = await _setup(hass)
    assert _card_resources(hass)

    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()

    assert _card_resources(hass) == []
    assert [r["url"] for r in hass.data["lovelace"].resources.async_items()] == ["/local/other-card.js"]


async def test_thriftherm_added_again_after_its_removal_is_a_dashboard_resource_again(hass: HomeAssistant) -> None:
    await _with_dashboards(hass)
    with patch("homeassistant.components.frontend.add_extra_js_url"):
        entry = await _setup(hass)
    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert _card_resources(hass) == []

    # added again in the same run: Home Assistant does not set up the component a second time, only the entry
    again = MockConfigEntry(domain="thriftherm", data=_entry_data(), unique_id="thriftherm", title="Thriftherm")
    again.add_to_hass(hass)
    with patch("homeassistant.components.frontend.add_extra_js_url") as add_js:
        assert await hass.config_entries.async_setup(again.entry_id)
        await hass.async_block_till_done()

    assert [r["url"] for r in _card_resources(hass)] == [card.card_url(VERSION, card.card_digest())]
    add_js.assert_not_called()


async def test_a_failing_resource_store_leaves_the_card_on_every_page(hass: HomeAssistant) -> None:
    await _with_dashboards(hass)
    broken = patch.object(hass.data["lovelace"].resources, "async_create_item", side_effect=RuntimeError("store"))
    with broken, patch("homeassistant.components.frontend.add_extra_js_url") as add_js:
        await _setup(hass)

    add_js.assert_called_once_with(hass, card.card_url(VERSION, card.card_digest()))
    assert hass.states.get("sensor.thriftherm_badezimmer_target_temperature") is not None  # started all the same


# The card itself, run in node: a browser and a Home Assistant just large enough for it, then the file as it is served.

_DOM = """
process.on("unhandledRejection", () => {});
const defined = new Map();
globalThis.HTMLElement = class {
  attachShadow() { this.shadowRoot = { innerHTML: "", activeElement: null, addEventListener() {} }; return this.shadowRoot; }
  dispatchEvent() { return true; }
};
globalThis.customElements = { get: (n) => defined.get(n), define: (n, c) => defined.set(n, c) };
globalThis.document = { createElement: (n) => new (defined.get(n))() };
globalThis.window = globalThis;
globalThis.CustomEvent = class { constructor(type, init) { Object.assign(this, { type }, init); } };
"""
_HASS = """
const tick = (ms = 0) => new Promise((r) => setTimeout(r, ms));
const calls = [];
function makeHass(refuse = () => false) {
  const entities = {}, states = {};
  const add = (entity_id, tk, device_id, state, attributes = {}) => {
    entities[entity_id] = { entity_id, platform: "thriftherm", translation_key: tk, device_id };
    states[entity_id] = { entity_id, state, attributes, last_updated: "t0" };
  };
  for (const key of ["badezimmer", "wohnzimmer"]) {
    add(`sensor.thriftherm_${key}_target_temperature`, "room_target", key, "21.0",
      { room_key: key, temperature_entity: `sensor.${key}_temp`, reason: "schedule_comfort" });
    add(`binary_sensor.thriftherm_${key}_window_open`, "room_window_open", key, "off");
    add(`binary_sensor.thriftherm_${key}_heating_allowed`, "room_heating_allowed", key, "on");
    add(`number.thriftherm_${key}_comfort_temperature`, "room_comfort_temp", key, "18.5", { min: 10, max: 28, step: 0.5 });
    add(`number.thriftherm_${key}_setback_temperature`, "room_setback_temp", key, "18.5", { min: 5, max: 25, step: 0.5 });
    states[`sensor.${key}_temp`] = { entity_id: `sensor.${key}_temp`, state: "18.0", attributes: {}, last_updated: "t0" };
  }
  return {
    language: "en", locale: { language: "en", number_format: "language" }, config: { time_zone: "Europe/Berlin" },
    entities, states, devices: { badezimmer: { name: "Thriftherm Badezimmer" }, wohnzimmer: { name: "Thriftherm Wohnzimmer" } },
    callWS: async (msg) => (msg.type.endsWith("card_texts") ? TEXTS : { codes: [], texts: [] }),
    callService: (...a) => { calls.push(a); return refuse(a) ? Promise.reject(new Error("refused")) : Promise.resolve(); },
    formatEntityState: (s, v) => v ?? s.state,
    formatEntityAttributeValue: (s, a) => s.attributes[a],
  };
}
async function shown(card, hass) { card.hass = hass; await tick(20); card.hass = { ...hass }; await tick(20); }
"""


def _run_card(script: str) -> dict:
    """The card file run in node after a minimal browser and Home Assistant; the script prints one JSON line."""
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    prelude = _DOM + f"const TEXTS = {json.dumps(texts.card_texts('en'))};\n" + _HASS
    code = prelude + card.CARD_FILE.read_text() + "\n(async () => {\n" + script + "\n})();"
    done = subprocess.run(["node", "--input-type=module", "-e", code], capture_output=True, text=True, timeout=30, check=True)
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_a_setback_home_assistant_refused_is_not_shown_as_set() -> None:
    """Thriftherm refuses a setback above comfort: the number keeps its state and its time, the card its old value."""
    result = _run_card("""
      const room = new (customElements.get("thriftherm-room-card"))();
      room.setConfig({ room: "wohnzimmer" });
      const hass = makeHass((a) => a[0] === "number");
      await shown(room, hass);
      room._step("number.thriftherm_wohnzimmer_setback_temperature", 1);
      await tick(700);
      room.hass = { ...hass, states: { ...hass.states } };
      const steppers = [...room.shadowRoot.innerHTML.matchAll(/step-label">([^<]*)<[\\s\\S]*?step-value">([^<]*)</g)];
      console.log(JSON.stringify({ sent: calls.length, setback: steppers.find((m) => m[1] === "Setback")[2] }));
    """)

    assert result["sent"] == 1
    assert result["setback"].startswith("18.5")


def test_a_heat_pump_that_cannot_heat_is_one_warning_not_two() -> None:
    """In fan only, switched off or out of reach the heat pump is blocked: the lock line says so, the reason not again."""
    from custom_components.thriftherm.models import reason

    unavailable = [reason("heat_pump_unavailable", state="fan_only"), reason("no_demand")]
    decision = {"codes": [r.code for r in unavailable], "texts": texts.render_reasons(unavailable, "en", {})}
    codes = json.dumps(decision["codes"])
    result = _run_card(f"""
      const main = new (customElements.get("thriftherm-card"))();
      main.setConfig({{}});
      const hass = makeHass();
      const system = (entity_id, tk, state, attributes) => {{
        hass.entities[entity_id] = {{ entity_id, platform: "thriftherm", translation_key: tk }};
        hass.states[entity_id] = {{ entity_id, state, attributes, last_updated: "t0" }};
      }};
      system("binary_sensor.thriftherm_heat_pump_blocked_for_heating", "midea_blocked", "on", {{ reason: "fan_only" }});
      system("sensor.thriftherm_decision_reason", "decision_reason", "no demand", {{ reason_codes: {codes} }});
      const ask = hass.callWS;
      hass.callWS = async (msg) => (msg.type.endsWith("decision_reasons") ? {json.dumps(decision)} : ask(msg));
      await shown(main, hass);
      main.hass = {{ ...hass, states: {{ ...hass.states }} }};
      const warnings = [...main.shadowRoot.innerHTML.matchAll(/warn-text">([^<]*)</g)].map((m) => m[1]);
      console.log(JSON.stringify({{ warnings }}));
    """)

    assert result["warnings"] == ["Heat pump blocked: Fan only"]


def _safety_warning(state: str, issues: list, frost_rooms: tuple = ()) -> dict:
    """The kind and the text of the card's safety line."""
    attributes = json.dumps({"issues": issues, "frost_rooms": list(frost_rooms)})
    return _run_card(f"""
      const main = new (customElements.get("thriftherm-card"))();
      main.setConfig({{}});
      const hass = makeHass();
      hass.entities["sensor.thriftherm_safety_state"] = {{
        entity_id: "sensor.thriftherm_safety_state", platform: "thriftherm", translation_key: "safety_state" }};
      hass.states["sensor.thriftherm_safety_state"] = {{
        entity_id: "sensor.thriftherm_safety_state", state: "{state}", attributes: {attributes}, last_updated: "t0" }};
      await shown(main, hass);
      const found = [...main.shadowRoot.innerHTML.matchAll(/class="warn (\\w+)">[\\s\\S]*?warn-text">([^<]*)</g)];
      console.log(JSON.stringify({{ lines: found.map((m) => [m[1], m[2]]) }}));
    """)


def test_a_room_measured_by_its_thermostat_is_a_hint_and_no_alarm() -> None:
    """The room is still controlled, by the thermostat's own temperature: said in the colour of a hint. Anything more
    (another fault beside it, hands off, frost) keeps the alarm."""
    soft = ["room_using_trv_fallback:wohnzimmer", "room_using_trv_fallback:badezimmer"]
    lines = _safety_warning("degraded", soft)["lines"]
    assert [kind for kind, _ in lines] == ["warning"] and "Wohnzimmer" in lines[0][1] and "Badezimmer" in lines[0][1]
    assert [k for k, _ in _safety_warning("degraded", [*soft, "ebusd_signal_lost"])["lines"]] == ["error"]
    assert [k for k, _ in _safety_warning("degraded", soft, ("wohnzimmer",))["lines"]] == ["error"]
    assert [k for k, _ in _safety_warning("fallback", soft)["lines"]] == ["error"]
    assert [k for k, _ in _safety_warning("degraded", ["room_temperature_missing:wohnzimmer"])["lines"]] == ["error"]


def _decision(*items) -> dict:
    return {"codes": [r.code for r in items], "texts": texts.render_reasons(items, "en", {})}


def _warnings_through(stages: list) -> list[list[str]]:
    """The card's warnings at each (operating mode, heat pump blocked, decision) in turn."""
    result = _run_card(f"""
      const main = new (customElements.get("thriftherm-card"))();
      main.setConfig({{}});
      const hass = makeHass();
      let decision, stamp;
      const system = (entity_id, tk, state, attributes) => {{
        hass.entities[entity_id] = {{ entity_id, platform: "thriftherm", translation_key: tk }};
        hass.states[entity_id] = {{ entity_id, state, attributes, last_updated: stamp }};
      }};
      const ask = hass.callWS;
      hass.callWS = async (msg) => (msg.type.endsWith("decision_reasons") ? decision : ask(msg));
      const seen = [];
      for (const [i, [mode, blocked, d]] of {json.dumps(stages)}.entries()) {{
        [decision, stamp] = [d, `t${{i}}`];
        system("select.thriftherm_operating_mode", "mode", mode, {{ options: ["auto", "boiler_only", "midea_only", "off"] }});
        system("binary_sensor.thriftherm_heat_pump_blocked_for_heating", "midea_blocked", blocked, {{ reason: "unavailable" }});
        system("sensor.thriftherm_decision_reason", "decision_reason", "-", {{ reason_codes: d.codes }});
        await shown(main, hass);
        main.hass = {{ ...hass, states: {{ ...hass.states }} }};
        seen.push([...main.shadowRoot.innerHTML.matchAll(/warn-text">([^<]*)</g)].map((m) => m[1]));
      }}
      console.log(JSON.stringify({{ seen }}));
    """)
    return result["seen"]


def test_a_heat_pump_the_mode_does_not_use_is_no_warning_until_a_mode_uses_it() -> None:
    """Unplugged since 2026-10-21 in "boiler only", the card warned about the heat pump all along.

    In boiler only and off nothing that keeps the heat pump from heating is a warning: not its block,
    not the reason behind it. Switched to a mode that uses it, the warning is there with the new mode."""
    from custom_components.thriftherm.models import reason

    unreachable = reason("heat_pump_unavailable", state="unavailable")
    stages = [
        ("boiler_only", "on", _decision(unreachable, reason("mode_boiler_only"))),  # the sensor as it was, or a moment old
        ("boiler_only", "off", _decision(unreachable, reason("mode_boiler_only"))),
        ("off", "off", _decision(unreachable, reason("mode_off"))),
        ("auto", "on", _decision(unreachable, reason("no_demand"))),
    ]
    assert _warnings_through(stages) == [[], [], [], ["Heat pump blocked: Unavailable"]]


def test_heat_pump_rooms_waiting_for_a_blocked_heat_pump_are_said_by_the_block_alone() -> None:
    """Review 2026-10-23: in auto with the unit unplugged, the block and "heat pump rooms need heat" were two lines,
    and in off with a room below frost protection the second line stayed although the heat pump does not heat there."""
    from custom_components.thriftherm.models import reason

    unreachable = reason("heat_pump_unavailable", state="unavailable")
    stages = [
        ("auto", "on", _decision(unreachable, reason("heat_pump_rooms_blocked"))),
        ("off", "off", _decision(unreachable, reason("heat_pump_rooms_blocked"))),
    ]
    assert _warnings_through(stages) == [["Heat pump blocked: Unavailable"], []]


_MODE = """
      hass.entities["select.thriftherm_operating_mode"] = { entity_id: "select.thriftherm_operating_mode", platform: "thriftherm", translation_key: "mode" };
      hass.states["select.thriftherm_operating_mode"] = { entity_id: "select.thriftherm_operating_mode", state: "auto",
        attributes: { options: ["auto", "off"] }, last_updated: "t0" };
"""


def test_a_dropdown_left_open_does_not_hold_back_the_rest_of_the_card() -> None:
    """Review 2026-11-08: the mode dropdown closed with Escape keeps the focus and fires no change. The card waited
    for the focus to leave, with room temperatures, the heat source and a frost warning frozen until someone tapped."""
    result = _run_card("""
      const main = new (customElements.get("thriftherm-card"))();
      main.setConfig({});
      const hass = makeHass();
    """ + _MODE + """
      await shown(main, hass);
      const live = { innerHTML: "" };
      main.shadowRoot.querySelector = (selector) => (selector === ".live" ? live : null);
      main.shadowRoot.activeElement = { tagName: "SELECT" };
      const before = main.shadowRoot.innerHTML;
      const warmer = { entity_id: "sensor.wohnzimmer_temp", state: "19.5", attributes: {}, last_updated: "t1" };
      main.hass = { ...hass, states: { ...hass.states, "sensor.wohnzimmer_temp": warmer } };
      const kept = main.shadowRoot.innerHTML === before;
      main.shadowRoot.activeElement = null;
      main._onLeave({ target: { dataset: { action: "mode" } } });
      await tick(5);
      console.log(JSON.stringify({ live: live.innerHTML.includes("19.5"), kept, after: main.shadowRoot.innerHTML.includes("19.5") }));
    """)

    assert result == {"live": True, "kept": True, "after": True}


def test_a_stepped_value_goes_out_although_the_room_changed_before_it_was_sent() -> None:
    """Review 2026-11-08: the 60 s cycle wrote the room target again (a new preheat start) within the 600 ms
    after a tap; the card took that for the answer and dropped the value before it was ever sent."""
    result = _run_card("""
      const room = new (customElements.get("thriftherm-room-card"))();
      room.setConfig({ room: "wohnzimmer" });
      const hass = makeHass();
      await shown(room, hass);
      const target = "sensor.thriftherm_wohnzimmer_target_temperature";
      room._overrideRooms[target] = "wohnzimmer";
      room._step(target, 1);
      room.hass = { ...hass, states: { ...hass.states, [target]: { ...hass.states[target], last_updated: "t1" } } };
      await tick(700);
      console.log(JSON.stringify({ calls }));
    """)

    assert result["calls"] == [["thriftherm", "set_override", {"room": "wohnzimmer", "temperature": 21.5}]]


def _reason_warnings(script: str) -> dict:
    """The main card with a heat pump out of reach as the decision's reason, answered as the script says."""
    from custom_components.thriftherm.models import reason

    decision = _decision(reason("heat_pump_unavailable", state="unavailable"))
    return _run_card(f"""
      const realTimeout = globalThis.setTimeout; // the 30 s before a request is made again, shortened
      globalThis.setTimeout = (fn, ms, ...a) => realTimeout(fn, ms >= 30000 ? 30 : ms, ...a);
      const main = new (customElements.get("thriftherm-card"))();
      main.setConfig({{}});
      const hass = makeHass();
      const decision = {json.dumps(decision)};
      const stamped = (stamp) => {{
        hass.entities["sensor.thriftherm_decision_reason"] = {{ entity_id: "sensor.thriftherm_decision_reason",
          platform: "thriftherm", translation_key: "decision_reason" }};
        hass.states["sensor.thriftherm_decision_reason"] = {{ entity_id: "sensor.thriftherm_decision_reason", state: "-",
          attributes: {{ reason_codes: decision.codes }}, last_updated: stamp }};
      }};
      let answer = async () => decision;
      const ask = hass.callWS;
      hass.callWS = (msg) => (msg.type.endsWith("decision_reasons") ? answer(msg) : ask(msg));
      const warnings = () => [...main.shadowRoot.innerHTML.matchAll(/warn-text">([^<]*)</g)].map((m) => m[1]);
      {script}
    """)


def test_a_reason_warning_stays_while_the_next_decision_is_asked_for() -> None:
    """Review 2026-11-08: every new decision emptied the reason warnings until the answer came, so they blinked."""
    result = _reason_warnings("""
      stamped("t0");
      await shown(main, hass);
      const before = warnings();
      let release;
      answer = () => new Promise((r) => { release = () => r(decision); });
      stamped("t1");
      main.hass = { ...hass, states: { ...hass.states } };
      const during = warnings();
      release();
      await tick(5);
      console.log(JSON.stringify({ before, during, after: warnings() }));
    """)

    assert result["before"] and result["during"] == result["before"] and result["after"] == result["before"]


def test_a_reason_warning_the_new_decision_no_longer_has_is_not_shown_while_it_is_asked_for() -> None:
    """Second review 2026-11-08 (#R19): until the answer came, or after a request that failed, the card showed the
    warnings of the decision before, also one the decision now had no more."""
    result = _reason_warnings("""
      stamped("t0");
      await shown(main, hass);
      const before = warnings();
      answer = () => new Promise(() => {});  // asked, and not answered yet
      stamped("t1");
      hass.states["sensor.thriftherm_decision_reason"].attributes = { reason_codes: ["boiler_data_unavailable"] };
      main.hass = { ...hass, states: { ...hass.states } };
      const pending = warnings();
      answer = async () => { throw new Error("connection lost"); };
      stamped("t2");
      hass.states["sensor.thriftherm_decision_reason"].attributes = { reason_codes: ["boiler_data_unavailable"] };
      main.hass = { ...hass, states: { ...hass.states } };
      await tick(5);
      console.log(JSON.stringify({ before, pending, failed: warnings() }));
      process.exit(0);
    """)

    assert len(result["before"]) == 1
    assert result["pending"] == [] and result["failed"] == []


def test_a_reason_request_that_failed_is_made_again() -> None:
    """Review 2026-11-08: a request cut off by a reconnect was not made again until the reason changed, hours later."""
    result = _reason_warnings("""
      answer = async () => { throw new Error("connection lost"); };
      stamped("t0");
      await shown(main, hass);
      const failed = warnings();
      answer = async () => decision;
      await tick(80);
      console.log(JSON.stringify({ failed, later: warnings() }));
      process.exit(0);
    """)

    assert result["failed"] == [] and len(result["later"]) == 1


def test_the_editor_asks_for_its_wording_once_per_half_minute_and_says_why_it_is_empty() -> None:
    """Review 2026-11-08: with Thriftherm not loaded the editor sent a request with every update and showed nothing."""
    result = _run_card("""
      const editor = document.createElement("thriftherm-card-editor");
      editor.setConfig({});
      const hass = makeHass();
      let asked = 0;
      hass.callWS = async () => { asked += 1; throw new Error("unknown command"); };
      for (let i = 0; i < 10; i++) { editor.hass = { ...hass }; await tick(2); }
      console.log(JSON.stringify({ asked, shown: editor.shadowRoot.innerHTML }));
    """)

    assert result["asked"] == 1
    assert "Thriftherm is not loaded" in result["shown"]


def test_a_card_whose_integration_is_not_loaded_says_so_after_a_few_tries() -> None:
    """Review 2026-11-08: with Thriftherm's entities there but its websocket command gone (an import failure after
    an update, the wall tablet left open), the card painted nothing at all: an empty gap on the dashboard."""
    result = _run_card("""
      let now = Date.now();
      Date.now = () => now;
      const main = new (customElements.get("thriftherm-card"))();
      main.setConfig({});
      const hass = makeHass();
      const ask = hass.callWS;
      hass.callWS = async () => { throw new Error("unknown command"); };
      const seen = [];
      for (let i = 0; i < 3; i++) {
        main.hass = { ...hass };
        await tick(5);
        seen.push(main.shadowRoot.innerHTML.includes("Thriftherm is not loaded"));
        now += 31000;
      }
      hass.callWS = ask;
      await shown(main, hass);
      const back = main.shadowRoot.innerHTML;
      console.log(JSON.stringify({ seen, back: back.includes("Wohnzimmer") && !back.includes("not loaded") }));
    """)

    assert result == {"seen": [False, False, True], "back": True}


_COUNTED = """
      // reads of one registry entry: each look over all entities reads it once
      let reads = 0;
      const counted = {};
      for (const [id, e] of Object.entries(hass.entities)) {
        Object.defineProperty(counted, id, { enumerable: true,
          get() { if (id.endsWith("wohnzimmer_window_open")) reads += 1; return e; } });
      }
      hass.entities = counted;
"""


def test_a_room_with_its_target_disabled_is_left_out_without_looking_again_and_again() -> None:
    """Review 2026-11-08: a disabled room target made the card look over every entity with every update."""
    result = _run_card("""
      const main = new (customElements.get("thriftherm-card"))();
      main.setConfig({});
      const hass = makeHass();
      delete hass.entities["sensor.thriftherm_badezimmer_target_temperature"]; // disabled: not listed for display
    """ + _COUNTED + """
      await shown(main, hass);
      const settled = reads;
      for (let i = 0; i < 5; i++) main.hass = { ...hass, states: { ...hass.states } };
      console.log(JSON.stringify({ more: reads - settled, rooms: main._model.rooms.map((r) => r.key) }));
    """)

    assert result == {"more": 0, "rooms": ["wohnzimmer"]}


def test_a_room_restored_after_a_restart_is_looked_for_again_when_its_target_changes() -> None:
    """Before Thriftherm runs after a restart the room target has no room key yet: the card looks again once it changes."""
    result = _run_card("""
      const main = new (customElements.get("thriftherm-card"))();
      main.setConfig({});
      const hass = makeHass();
      const target = "sensor.thriftherm_badezimmer_target_temperature";
      const ready = hass.states[target];
      hass.states[target] = { entity_id: target, state: "unavailable", attributes: { restored: true }, last_updated: "t0" };
    """ + _COUNTED + """
      await shown(main, hass);
      const settled = reads;
      for (let i = 0; i < 5; i++) main.hass = { ...hass, states: { ...hass.states } };
      const waiting = reads - settled;
      const roomsBefore = main._model.rooms.map((r) => r.key);
      main.hass = { ...hass, states: { ...hass.states, [target]: { ...ready, last_updated: "t1" } } };
      console.log(JSON.stringify({ waiting, roomsBefore, rooms: main._model.rooms.map((r) => r.key).sort() }));
    """)

    assert result == {"waiting": 0, "roomsBefore": ["wohnzimmer"], "rooms": ["badezimmer", "wohnzimmer"]}


def test_the_room_name_follows_the_naming_of_home_assistant_2026_11() -> None:
    """Since 2026.11 a room device is named once, for what it is: the card must not show "Thriftherm" as the room.

    A room device is a child of the hub and carries the room name alone; a user who renames it to "Thriftherm"
    after the new convention gets the room from its area, else from the name Thriftherm gave it.
    """
    result = _run_card("""
      const names = (devices, areas = {}) => discover({ ...makeHass(), devices, areas }).rooms.map((r) => r.name).sort();
      console.log(JSON.stringify({
        child: names({ badezimmer: { name: "Badezimmer" }, wohnzimmer: { name: "Wohnzimmer" } }),
        legacy: names({ badezimmer: { name: "Thriftherm Badezimmer" }, wohnzimmer: { name: "Thriftherm Wohnzimmer" } }),
        by_area: names({ badezimmer: { name: "Badezimmer", name_by_user: "Thriftherm", area_id: "bad" },
                         wohnzimmer: { name: "Wohnzimmer", name_by_user: "Thriftherm" } }, { bad: { name: "Bad oben" } }),
        own: names({ badezimmer: { name: "Badezimmer", name_by_user: "Duschbad" }, wohnzimmer: { name: "Wohnzimmer", name_by_user: "  " } }),
      }));
    """)

    assert result["child"] == ["Badezimmer", "Wohnzimmer"]
    assert result["legacy"] == ["Badezimmer", "Wohnzimmer"]
    assert result["by_area"] == ["Bad oben", "Wohnzimmer"]
    assert result["own"] == ["Duschbad", "Wohnzimmer"]


def test_a_renamed_area_reaches_a_room_that_takes_its_name_from_the_area() -> None:
    """A room device called just "Thriftherm" is named after its area: renaming the area must show without a reload."""
    result = _run_card("""
      const main = new (customElements.get("thriftherm-card"))();
      main.setConfig({});
      const base = makeHass();
      const devices = { ...base.devices, badezimmer: { name: "Badezimmer", name_by_user: "Thriftherm", area_id: "bad" } };
      await shown(main, { ...base, devices, areas: { bad: { name: "Bad" } } });
      main.hass = { ...base, devices, areas: { bad: { name: "Duschbad" } } };
      await tick(20);
      console.log(JSON.stringify({ names: main._model.rooms.map((r) => r.name).sort() }));
    """)

    assert result["names"] == ["Duschbad", "Wohnzimmer"]


def test_a_cooling_heat_pump_says_so_with_its_reason_and_no_cost() -> None:
    """In the cooling season the source line tells what the air conditioner does (docs/PHASE12_COOLING.md §10.4)."""
    result = _run_card("""
      const main = new (customElements.get("thriftherm-card"))();
      main.setConfig({});
      const hass = makeHass();
      const system = (entity_id, tk, state, attributes) => {
        hass.entities[entity_id] = { entity_id, platform: "thriftherm", translation_key: tk };
        hass.states[entity_id] = { entity_id, state, attributes, last_updated: "t0" };
      };
      system("sensor.thriftherm_heat_pump_command", "midea_command", "cool", { reason: "cool_lift" });
      system("sensor.thriftherm_heat_cost_per_kwh_heat_pump", "midea_cost_per_kwh_thermal", "0.09", {});
      system("select.thriftherm_season", "season", "cooling", {});
      await shown(main, hass);
      const html = main.shadowRoot.innerHTML;
      const headline = (html.match(/class="headline">([^<]*)</) || [])[1];
      const sub = (html.match(/class="sub">([^<]*)</) || [])[1];
      console.log(JSON.stringify({ headline, sub }));
    """)

    assert result["headline"] == texts.CARD["en"]["heat_pump_cools"]
    assert result["sub"] == texts.label("cool_lift", "en")


def test_a_room_shows_its_cooling_target_in_the_cooling_season() -> None:
    """Its heating target is the frost limit then, which would read as if the room were to be cooled to 7 °C."""
    result = _run_card("""
      const main = new (customElements.get("thriftherm-card"))();
      main.setConfig({});
      const hass = makeHass();
      const season = "select.thriftherm_season";
      hass.entities[season] = { entity_id: season, platform: "thriftherm", translation_key: "season" };
      hass.states[season] = { entity_id: season, state: "cooling", attributes: {}, last_updated: "t0" };
      const target = hass.states["sensor.thriftherm_badezimmer_target_temperature"];
      target.state = "7.0";
      Object.assign(target.attributes, { reason: "cooling_season", cool_target: 25.0, cool_reason: "cool_schedule_comfort" });
      await shown(main, hass);
      const html = main.shadowRoot.innerHTML;
      const targets = [...html.matchAll(/class="target">→ ([^<]*)</g)].map((m) => m[1]);
      const reasons = [...html.matchAll(/class="reason">([^<]*)</g)].map((m) => m[1]);
      console.log(JSON.stringify({ targets, reasons }));
    """)

    assert result["targets"][0].startswith("25")
    assert result["reasons"][0] == texts.label("cool_schedule_comfort", "en")


def test_the_learning_line_does_not_say_twice_that_no_heating_run_is_under_way() -> None:
    """The state is named "waiting for a heating run" since 2026-11-13; "… because the boiler is not heating right
    now" behind it said the same again. Any other reason is still named."""
    result = _run_card("""
      const main = new (customElements.get("thriftherm-card"))();
      main.setConfig({});
      const hass = makeHass();
      await shown(main, hass);
      const learning = (codes) => main._learning({ entity_id: "sensor.thriftherm_learning_state", state: "paused",
                                                   attributes: { paused_because: codes } });
      console.log(JSON.stringify({ waiting: learning(["no_heating_run"]), drying: learning(["drying_mode"]) }));
    """)

    assert "because" not in result["waiting"] and result["waiting"]
    # held back by something else, a heating run or not, it is paused, and says by what
    assert result["drying"] == f"{texts.CARD['en']['learning_paused']}, because {texts.PAUSED_BECAUSE['en']['drying_mode']}"


def test_the_learning_state_is_named_waiting_for_a_heating_run() -> None:
    """The sensor's own state, in the strings and both translations: the card and Home Assistant show these."""
    component = Path(texts.__file__).parent
    for name, wording in (("strings.json", "Waiting for a heating run"), ("translations/en.json", "Waiting for a heating run"),
                          ("translations/de.json", "Wartet auf Heizlauf")):
        states = json.loads((component / name).read_text(encoding="utf-8"))["entity"]["sensor"]["learning_state"]["state"]
        assert states["paused"] == wording, name


def test_a_return_at_midnight_set_in_the_card_goes_out_as_a_real_return() -> None:
    """Review 2026-11-13 (B14): the card's field always sends a date and a time, but a time of 00:00 went to the date
    field's entity, which reads midnight as "only the date was picked": the return became 23:59 that day, provisional,
    with no pre-heating. Midnight goes out as the action with a return time; every other time as before."""
    result = _run_card("""
      const main = new (customElements.get("thriftherm-card"))();
      main.setConfig({});
      const hass = makeHass();
      await shown(main, hass);
      const field = (value) => ({ dataset: { action: "return", entity: "datetime.thriftherm_planned_return", sent: "" }, value });
      calls.length = 0;
      main._onLeave({ target: field("2026-12-24T00:00") });
      main._onLeave({ target: field("2026-12-24T17:30") });
      console.log(JSON.stringify({ calls }));
    """)

    midnight, evening = result["calls"]
    assert midnight[:3] == ["thriftherm", "set_away", {"return_time": "2026-12-24 00:00:00"}]
    field = {"entity_id": "datetime.thriftherm_planned_return"}
    assert evening == ["datetime", "set_value", {"datetime": "2026-12-24 17:30:00"}, field]


def test_a_return_at_midnight_that_is_refused_can_be_set_again() -> None:
    """Midnight of today is past and refused. The field kept the refused value as sent, went on showing it, and the
    same value did not go out again: it is put back to what it had, and painted anew."""
    result = _run_card("""
      const main = new (customElements.get("thriftherm-card"))();
      main.setConfig({});
      const hass = makeHass((a) => a[1] === "set_away");
      await shown(main, hass);
      const dataset = { action: "return", entity: "datetime.thriftherm_planned_return", sent: "" };
      const field = { dataset, value: "2026-11-13T00:00" };
      calls.length = 0;
      main._onLeave({ target: field });
      await tick(20);
      main._onLeave({ target: field });
      await tick(20);
      console.log(JSON.stringify({ sent: field.dataset.sent, tries: calls.length }));
    """)

    assert result == {"sent": "", "tries": 2}


def test_the_automatic_season_cools_on_the_card_and_says_why() -> None:
    """Stage 2 (docs/PHASE12_COOLING.md §20.2): the select's state is the choice, its attribute `season` the season in
    force. The card goes by the season in force, and shows the automatic's choice with its reason."""
    result = _run_card("""
      const main = new (customElements.get("thriftherm-card"))();
      main.setConfig({});
      const hass = makeHass();
      const system = (entity_id, tk, state, attributes) => {
        hass.entities[entity_id] = { entity_id, platform: "thriftherm", translation_key: tk };
        hass.states[entity_id] = { entity_id, state, attributes, last_updated: "t0" };
      };
      system("sensor.thriftherm_heat_pump_command", "midea_command", "cool", { reason: "cool_lift" });
      system("select.thriftherm_mode", "mode", "auto", { options: ["auto", "off"] });  // the season shows under it
      system("select.thriftherm_season", "season", "auto",
             { season: "cooling", reason: "season_rooms_warm_up", options: ["heating", "cooling", "auto"] });
      await shown(main, hass);
      const html = main.shadowRoot.innerHTML;
      const headline = (html.match(/class="headline">([^<]*)</) || [])[1];
      const season = (html.match(/class="season-auto">([^<]*)</) || [])[1];
      const chosen = (html.match(/data-entity="select.thriftherm_season">[\\s\\S]*?<option value="([a-z]*)" selected/) || [])[1];
      console.log(JSON.stringify({ headline, season, chosen }));
    """)

    assert result["headline"] == texts.CARD["en"]["heat_pump_cools"]
    assert result["season"] == f"auto: cooling · {texts.label('season_rooms_warm_up', 'en')}"
    assert result["chosen"] == "auto"


def test_a_room_that_cannot_be_shown_does_not_take_the_card_down() -> None:
    """Asked 2026-11-15: one room failing showed only Home Assistant's configuration error for the whole card."""
    result = _run_card("""
      const main = new (customElements.get("thriftherm-card"))();
      main.setConfig({});
      const hass = makeHass();
      const format = hass.formatEntityAttributeValue;
      hass.formatEntityAttributeValue = (s, a) => {
        if (s.entity_id.includes("badezimmer")) throw new TypeError("broken room");
        return format(s, a);
      };
      hass.states["sensor.thriftherm_decision_reason"] = { entity_id: "sensor.thriftherm_decision_reason", state: "-",
        attributes: { reason_codes: "not a list" }, last_updated: "t0" };
      hass.entities["sensor.thriftherm_decision_reason"] = { entity_id: "sensor.thriftherm_decision_reason",
        platform: "thriftherm", translation_key: "decision_reason" };
      let error = null;
      try { await shown(main, hass); } catch (e) { error = String(e); }
      const html = main.shadowRoot.innerHTML;
      console.log(JSON.stringify({ error, living: html.includes("Wohnzimmer") }));
    """)

    assert result == {"error": None, "living": True}


def test_a_stalled_room_reads_right_while_it_cools_towards_its_next_call() -> None:
    """A stalled room stays so until it falls half a degree under its target: falling, „nearly there“ read oddly."""
    result = _run_card("""
      const main = new (customElements.get("thriftherm-card"))();
      main.setConfig({});
      const hass = makeHass();
      const demand = "sensor.thriftherm_badezimmer_heat_demand";
      hass.entities[demand] = { entity_id: demand, platform: "thriftherm", translation_key: "room_demand", device_id: "badezimmer" };
      hass.states[demand] = { entity_id: demand, state: "0", attributes: { boiler_call: "stalled", calls_again_below: 20.5 }, last_updated: "t0" };
      await shown(main, hass);
      const reasons = [...main.shadowRoot.innerHTML.matchAll(/class="reason">([^<]*)</g)].map((m) => m[1]);
      console.log(JSON.stringify({ reasons }));
    """)

    assert result["reasons"][0].replace("\xa0", " ") == texts.CARD["en"]["stalled"].replace("{temp}", "20.5 °C")
    for lang in ("en", "de"):
        assert texts.CARD[lang]["stalled"] != {"en": "Nearly there, heats again below {temp}",
                                               "de": "Fast erreicht, heizt wieder unter {temp}"}[lang]


def _source_line(control: str, commands_sent: bool) -> dict:
    return _run_card(f"""
      const main = new (customElements.get("thriftherm-card"))();
      main.setConfig({{}});
      const hass = makeHass();
      const cmd = "sensor.thriftherm_boiler_command";
      hass.entities[cmd] = {{ entity_id: cmd, platform: "thriftherm", translation_key: "boiler_command" }};
      hass.states[cmd] = {{ entity_id: cmd, state: "heat", last_updated: "t0",
        attributes: {{ control_mode: "{control}", commands_sent: {str(commands_sent).lower()} }} }};
      const demand = "sensor.thriftherm_badezimmer_heat_demand";
      hass.entities[demand] = {{ entity_id: demand, platform: "thriftherm", translation_key: "room_demand", device_id: "badezimmer" }};
      hass.states[demand] = {{ entity_id: demand, state: "60", attributes: {{ boiler_call: "calling" }}, last_updated: "t0" }};
      await shown(main, hass);
      const html = main.shadowRoot.innerHTML;
      const headline = (html.match(/class="headline">([^<]*)</) || [])[1];
      console.log(JSON.stringify({{ headline, flame: html.includes('icon flame') }}));
    """)


def test_a_boiler_thriftherm_only_observes_is_not_said_to_heat() -> None:
    """Under „observe only“ the command is a plan: the card says the boiler would heat, not that it does."""
    observed = _source_line("shadow", False)
    active = _source_line("active", True)

    assert active["headline"] == texts.CARD["en"]["boiler_heats"]
    assert observed["headline"] == texts.CARD["en"]["boiler_would_heat"]
    assert active["flame"] and not observed["flame"]


# ------------------------------------------------------------------ 0.8.2: how far a valve may open
def test_the_heat_demand_names_how_far_the_rooms_valves_may_open() -> None:
    """A valve with an opening limit (Sonoff TRVZB/TRVZBT) shows it in percent: the card reads it here."""
    from dataclasses import replace

    from custom_components.thriftherm.sensor import ROOM_SENSORS

    from .test_heat_call import rr

    demand = next(d for d in ROOM_SENSORS if d.key == "demand")
    assert demand.attr_fn(replace(rr(temp=20.8, target=21.0), valve_opening_pct=60.0))["valve_opening_pct"] == 60.0
    assert demand.attr_fn(rr(temp=20.8, target=21.0))["valve_opening_pct"] is None


def _valve_reason(attributes: str) -> str:
    result = _run_card(f"""
      const main = new (customElements.get("thriftherm-card"))();
      main.setConfig({{}});
      const hass = makeHass();
      const demand = "sensor.thriftherm_badezimmer_heat_demand";
      hass.entities[demand] = {{ entity_id: demand, platform: "thriftherm", translation_key: "room_demand", device_id: "badezimmer" }};
      hass.states[demand] = {{ entity_id: demand, state: "40", attributes: {attributes}, last_updated: "t0" }};
      await shown(main, hass);
      const reasons = [...main.shadowRoot.innerHTML.matchAll(/class="reason">([^<]*)</g)].map((m) => m[1]);
      console.log(JSON.stringify({{ reasons }}));
    """)
    return result["reasons"][0].replace("\xa0", " ")


def test_the_card_shows_how_far_a_valve_may_open_only_below_fully() -> None:
    limited = _valve_reason('{ boiler_call: "calling", valve_opening_pct: 60 }')
    assert limited.endswith(" · " + texts.CARD["en"]["valve_opening"].replace("{value}", "60"))
    assert " · " not in _valve_reason('{ boiler_call: "calling", valve_opening_pct: 100 }')
    assert " · " not in _valve_reason('{ boiler_call: "calling" }')
    assert texts.CARD["de"]["valve_opening"] == "Ventil {value} % offen"  # plain words, as people say it
    assert texts.CARD["en"]["valve_opening"] == "Valve {value} % open"


# ------------------------------------------------------------------ 0.8.2: the gap to the target instead of a percentage
async def test_the_gap_to_the_target_is_on_by_default_and_the_percentage_is_a_diagnostic(hass: HomeAssistant) -> None:
    """The heat demand in percent read like a valve or an output; it is an estimated gap to the target. The gap in °C
    is what a person reads, on for every room, also where an earlier version left it off; one switched off stays so."""
    from homeassistant.const import EntityCategory
    from homeassistant.helpers import entity_registry as er

    entry = await _setup(hass)
    registry = er.async_get(hass)
    gap = "sensor.thriftherm_badezimmer_deviation_from_target"
    assert registry.async_get(gap).disabled_by is None and hass.states.get(gap) is not None
    assert registry.async_get("sensor.thriftherm_badezimmer_heat_demand").entity_category == EntityCategory.DIAGNOSTIC

    registry.async_update_entity(gap, disabled_by=er.RegistryEntryDisabler.INTEGRATION)  # as 0.8.1 created it
    registry.async_update_entity("sensor.thriftherm_wohnzimmer_deviation_from_target",
                                 disabled_by=er.RegistryEntryDisabler.USER)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert registry.async_get(gap).disabled_by is None
    assert registry.async_get("sensor.thriftherm_wohnzimmer_deviation_from_target").disabled_by == er.RegistryEntryDisabler.USER


def test_the_percentage_is_named_as_the_estimate_it_is() -> None:
    names = {lang: json.loads((COMPONENT / "translations" / f"{lang}.json").read_text())["entity"]["sensor"]
             for lang in ("de", "en")}
    assert names["de"]["room_demand"]["name"] == "Heizbedarf (interne Schätzung)"
    assert names["en"]["room_demand"]["name"] == "Heat demand (internal estimate)"


def _bar(current: str, target: str) -> dict:
    return _run_card(f"""
      const main = new (customElements.get("thriftherm-card"))();
      main.setConfig({{}});
      const hass = makeHass();
      const t = "sensor.thriftherm_badezimmer_target_temperature";
      hass.states[t] = {{ ...hass.states[t], state: "{target}" }};
      const temp = hass.states[t].attributes.temperature_entity;
      hass.states[temp] = {{ ...(hass.states[temp] || {{ entity_id: temp, attributes: {{}} }}), state: "{current}" }};
      if (temp.startsWith("climate.")) hass.states[temp].attributes = {{ ...hass.states[temp].attributes, current_temperature: {current} }};
      const demand = "sensor.thriftherm_badezimmer_heat_demand";
      hass.entities[demand] = {{ entity_id: demand, platform: "thriftherm", translation_key: "room_demand", device_id: "badezimmer" }};
      hass.states[demand] = {{ entity_id: demand, state: "90", attributes: {{ boiler_call: "calling" }}, last_updated: "t0" }};
      hass.states["sensor.wohnzimmer_temp"].state = "21.5";  // the other room at its target: no bar of its own
      await shown(main, hass);
      const html = main.shadowRoot.innerHTML;
      const m = html.match(/class="bar"[^>]*aria-label="([^"]*)"[^>]*><div style="width:([0-9.]+)%/);
      console.log(JSON.stringify({{ label: m ? m[1] : null, width: m ? Number(m[2]) : null }}));
    """)


def test_the_bar_shows_the_gap_to_the_target_in_degrees_not_the_percentage() -> None:
    below = _bar("20.4", "21")
    assert below["width"] == 30.0  # 0.6 of 2 degrees, whatever the percentage says
    assert below["label"].replace("\xa0", " ") == texts.CARD["en"]["below_target"].replace("{value}", "0.6 °C")
    assert _bar("21.2", "21")["width"] is None  # at or above its target: no bar
    assert _bar("17", "21")["width"] == 100.0
    assert texts.CARD["de"]["below_target"] == "{value} unter Soll"


def _boiler_facts(driver) -> list[str]:
    result = _run_card(f"""
      const main = new (customElements.get("thriftherm-card"))();
      main.setConfig({{}});
      const hass = makeHass();
      const system = (entity_id, tk, state, attributes) => {{
        hass.entities[entity_id] = {{ entity_id, platform: "thriftherm", translation_key: tk }};
        hass.states[entity_id] = {{ entity_id, state, attributes, last_updated: "t0" }};
      }};
      system("sensor.thriftherm_boiler_command", "boiler_command", "heat", {{ blockers: [], commands_sent: true }});
      system("sensor.thriftherm_learning_state", "learning_state", "learning", {{ flow_driver: {json.dumps(driver)} }});
      await shown(main, hass);
      main._compare = true;  // the comparison of the heat sources tapped open
      main.hass = {{ ...hass, states: {{ ...hass.states }} }};
      console.log(JSON.stringify({{ facts: [...main.shadowRoot.innerHTML.matchAll(/class="fact">([^<]*)</g)].map((m) => m[1]) }}));
    """)
    return result["facts"]


def test_the_boiler_column_says_which_room_drives_the_flow_and_by_how_much():
    """Plan Abgleich §3.2: shown by default, a repair issue only in a clear case."""
    driver = {"room": "Bad", "hours": 50.0, "hours_share": 0.8, "above_median_k": 4.1, "valve_full_share": 1.0}
    assert "Bad drives the flow (+4.1 K over the others)" in _boiler_facts(driver)
    # a room that sets the flow now and then, or hardly above the others, is no bottleneck worth a line
    assert not any("drives the flow" in f for f in _boiler_facts({**driver, "above_median_k": 0.6}))
    assert not any("drives the flow" in f for f in _boiler_facts({**driver, "hours_share": 0.3}))
    assert not any("drives the flow" in f for f in _boiler_facts(None))


def test_an_open_room_shows_its_balancing_hint_with_the_note_on_other_heat():
    """Plan Abgleich §4.5: on the room's own page, with the reason; nothing where it fits or too little is known."""
    hints = {"note": "other_heat_sources", "rooms": [
        {"room": "Bad", "room_key": "badezimmer", "tip": "radiator_weak"},
        {"room": "Wohnen", "room_key": "wohnzimmer", "tip": "fits"},
    ]}
    result = _run_card(f"""
      const room = new (customElements.get("thriftherm-room-card"))();
      const seen = {{}};
      for (const key of ["badezimmer", "wohnzimmer"]) {{
        room.setConfig({{ room: key }});
        const hass = makeHass();
        hass.entities["sensor.thriftherm_learning_state"] = {{ entity_id: "sensor.thriftherm_learning_state", platform: "thriftherm", translation_key: "learning_state" }};
        hass.states["sensor.thriftherm_learning_state"] = {{ entity_id: "sensor.thriftherm_learning_state", state: "learning", attributes: {{ balance_hints: {json.dumps(hints)} }}, last_updated: "t0" }};
        await shown(room, hass);
        seen[key] = [...room.shadowRoot.innerHTML.matchAll(/room-info">([^<]*)</g)].map((m) => m[1]);
      }}
      console.log(JSON.stringify(seen));
    """)
    assert any(line.startswith("Balancing: the radiator manages this room only just") for line in result["badezimmer"])
    assert any("Other heat" in line for line in result["badezimmer"])
    assert not any(line.startswith("Balancing") for line in result["wohnzimmer"])


def test_a_room_held_to_the_others_flow_says_that_it_heats_slowly_by_its_option() -> None:
    """Plan Abgleich §6a: a limit always shows its reason."""
    result = _run_card("""
      const main = new (customElements.get("thriftherm-card"))();
      main.setConfig({});
      const hass = makeHass();
      const demand = "sensor.thriftherm_badezimmer_heat_demand";
      hass.entities[demand] = { entity_id: demand, platform: "thriftherm", translation_key: "room_demand", device_id: "badezimmer" };
      hass.states[demand] = { entity_id: demand, state: "40", attributes: { boiler_call: "calling", heats_slowly: true }, last_updated: "t0" };
      await shown(main, hass);
      const reasons = [...main.shadowRoot.innerHTML.matchAll(/class="reason">([^<]*)</g)].map((m) => m[1]);
      console.log(JSON.stringify({ reasons }));
    """)
    assert result["reasons"][0].endswith(" · heats slowly (option)")


def test_a_room_whose_target_went_unavailable_stays_on_the_card_by_its_name() -> None:
    """Audit 2026-12: during a reload the room's row vanished without a word and the list jumped."""
    result = _run_card("""
      const main = new (customElements.get("thriftherm-card"))();
      main.setConfig({});
      const hass = makeHass();
      await shown(main, hass);
      const target = "sensor.thriftherm_badezimmer_target_temperature";
      const gone = { ...hass, states: { ...hass.states, [target]: { entity_id: target, state: "unavailable", attributes: {}, last_updated: "t1" } } };
      await shown(main, gone);
      const html = main.shadowRoot.innerHTML;
      console.log(JSON.stringify({ off: /class="room off"[^]*?Badezimmer/.test(html), living: html.includes("Wohnzimmer") }));
    """)

    assert result == {"off": True, "living": True}


def test_the_step_buttons_say_what_they_change() -> None:
    """Audit 2026-12: a screen reader read only "minus" and "plus", for three rows alike."""
    result = _run_card("""
      const room = new (customElements.get("thriftherm-room-card"))();
      room.setConfig({ room: "badezimmer" });
      await shown(room, makeHass());
      const labels = [...room.shadowRoot.innerHTML.matchAll(/aria-label="([^"]*)"/g)].map((m) => m[1]);
      console.log(JSON.stringify({ labels }));
    """)

    for row in ("now", "comfort", "setback"):
        word = texts.card_texts("en")["card"][row]
        assert f"{word} −" in result["labels"] and f"{word} +" in result["labels"]
