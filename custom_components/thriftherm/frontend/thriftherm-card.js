/*
 * Thriftherm card for Home Assistant dashboards.
 *
 * Served by the Thriftherm integration and loaded on every dashboard; add it as
 * "custom:thriftherm-card". It finds the rooms itself from Thriftherm's entities and
 * shows the moment: which heat source runs and why, what needs attention, one row per
 * room, the operating mode. It only shows and presses what Thriftherm already offers.
 *
 * One file, no build step, nothing loaded from the network. The wording comes from the
 * integration (texts.py) over the websocket; codes Home Assistant translates itself are
 * taken from Home Assistant. Icons: Material Design Icons (Pictogrammers, Apache 2.0).
 */

const ICONS = {
  fire: "M17.66 11.2C17.43 10.9 17.15 10.64 16.89 10.38C16.22 9.78 15.46 9.35 14.82 8.72C13.33 7.26 13 4.85 13.95 3C13 3.23 12.17 3.75 11.46 4.32C8.87 6.4 7.85 10.07 9.07 13.22C9.11 13.32 9.15 13.42 9.15 13.55C9.15 13.77 9 13.97 8.8 14.05C8.57 14.15 8.33 14.09 8.14 13.93C8.08 13.88 8.04 13.83 8 13.76C6.87 12.33 6.69 10.28 7.45 8.64C5.78 10 4.87 12.3 5 14.47C5.06 14.97 5.12 15.47 5.29 15.97C5.43 16.57 5.7 17.17 6 17.7C7.08 19.43 8.95 20.67 10.96 20.92C13.1 21.19 15.39 20.8 17.03 19.32C18.86 17.66 19.5 15 18.56 12.72L18.43 12.46C18.22 12 17.66 11.2 17.66 11.2M14.5 17.5C14.22 17.74 13.76 18 13.4 18.1C12.28 18.5 11.16 17.94 10.5 17.28C11.69 17 12.4 16.12 12.61 15.23C12.78 14.43 12.46 13.77 12.33 13C12.21 12.26 12.23 11.63 12.5 10.94C12.69 11.32 12.89 11.7 13.13 12C13.9 13 15.11 13.44 15.37 14.8C15.41 14.94 15.43 15.08 15.43 15.23C15.46 16.05 15.1 16.95 14.5 17.5H14.5Z",
  heatPump: "M19 3H5C3.9 3 3 3.9 3 5V19C3 20.1 3.9 21 5 21H19C20.1 21 21 20.1 21 19V5C21 3.9 20.1 3 19 3M12.75 7.08C13.57 7.2 14.32 7.5 14.95 8L12.75 10.19V7.08M11.25 7.08V10.19L9.05 8C9.68 7.5 10.43 7.2 11.25 7.08M8 9.05L10.19 11.25H7.08C7.2 10.43 7.5 9.68 8 9.05M7.08 12.75H10.19L8 14.95C7.5 14.32 7.2 13.57 7.08 12.75M11.25 16.92C10.43 16.8 9.68 16.5 9.05 16L11.25 13.81V16.92M12 13C11.45 13 11 12.55 11 12S11.45 11 12 11 13 11.45 13 12 12.55 13 12 13M12.75 16.92V13.81L14.95 16C14.32 16.5 13.57 16.8 12.75 16.92M16 14.95L13.81 12.75H16.92C16.8 13.57 16.5 14.32 16 14.95M13.81 11.25L16 9.05C16.5 9.69 16.8 10.44 16.92 11.25H13.81Z",
  boiler: "M8 2C6.89 2 6 2.89 6 4V16C6 17.11 6.89 18 8 18H9V20H6V22H9C10.11 22 11 21.11 11 20V18H13V20C13 21.11 13.89 22 15 22H18V20H15V18H16C17.11 18 18 17.11 18 16V4C18 2.89 17.11 2 16 2H8M12 4.97A2 2 0 0 1 14 6.97A2 2 0 0 1 12 8.97A2 2 0 0 1 10 6.97A2 2 0 0 1 12 4.97M10 14.5H14V16H10V14.5Z",
  hand: "M13 24C9.74 24 6.81 22 5.6 19L2.57 11.37C2.26 10.58 3 9.79 3.81 10.05L4.6 10.31C5.16 10.5 5.62 10.92 5.84 11.47L7.25 15H8V3.25C8 2.56 8.56 2 9.25 2S10.5 2.56 10.5 3.25V12H11.5V1.25C11.5 .56 12.06 0 12.75 0S14 .56 14 1.25V12H15V2.75C15 2.06 15.56 1.5 16.25 1.5C16.94 1.5 17.5 2.06 17.5 2.75V12H18.5V5.75C18.5 5.06 19.06 4.5 19.75 4.5S21 5.06 21 5.75V16C21 20.42 17.42 24 13 24Z",
  window: "M21 20V2H3V20H1V23H23V20M19 4V11H17V4M5 4H7V11H5M5 20V13H7V20M9 20V4H15V20M17 20V13H19V20Z",
  shield: "M12,1L3,5V11C3,16.55 6.84,21.74 12,23C17.16,21.74 21,16.55 21,11V5M11,7H13V13H11M11,15H13V17H11",
  lock: "M12,17A2,2 0 0,0 14,15C14,13.89 13.1,13 12,13A2,2 0 0,0 10,15A2,2 0 0,0 12,17M18,8A2,2 0 0,1 20,10V20A2,2 0 0,1 18,22H6A2,2 0 0,1 4,20V10C4,8.89 4.9,8 6,8H7V6A5,5 0 0,1 12,1A5,5 0 0,1 17,6V8H18M12,3A3,3 0 0,0 9,6V8H15V6A3,3 0 0,0 12,3Z",
  chevron: "M7.41,8.58L12,13.17L16.59,8.58L18,10L12,16L6,10L7.41,8.58Z",
  minus: "M19,13H5V11H19V13Z",
  plus: "M19,13H13V19H11V13H5V11H11V5H13V11H19V13Z",
  restore: "M13,3A9,9 0 0,0 4,12H1L4.89,15.89L4.96,16.03L9,12H6A7,7 0 0,1 13,5A7,7 0 0,1 20,12A7,7 0 0,1 13,19C11.07,19 9.32,18.21 8.06,16.94L6.64,18.36C8.27,20 10.5,21 13,21A9,9 0 0,0 22,12A9,9 0 0,0 13,3Z",
  alert: "M11,15H13V17H11V15M11,7H13V13H11V7M12,2C6.47,2 2,6.5 2,12A10,10 0 0,0 12,22A10,10 0 0,0 22,12A10,10 0 0,0 12,2M12,20A8,8 0 0,1 4,12A8,8 0 0,1 12,4A8,8 0 0,1 20,12A8,8 0 0,1 12,20Z",
  info: "M11,9H13V7H11M12,20C7.59,20 4,16.41 4,12C4,7.59 7.59,4 12,4C16.41,4 20,7.59 20,12C20,16.41 16.41,20 12,20M12,2A10,10 0 0,0 2,12A10,10 0 0,0 12,22A10,10 0 0,0 22,12A10,10 0 0,0 12,2M11,17H13V11H11V17Z",
  up: "M13,20H11V8L5.5,13.5L4.08,12.08L12,4.16L19.92,12.08L18.5,13.5L13,8V20Z",
  down: "M11,4H13V16L18.5,10.5L19.92,11.92L12,19.84L4.08,11.92L5.5,10.5L11,16V4Z",
  calendar: "M19,19H5V8H19M16,1V3H8V1H6V3H5C3.89,3 3,3.89 3,5V19A2,2 0 0,0 5,21H19A2,2 0 0,0 21,19V5C21,3.89 20.1,3 19,3H18V1M17,12H12V17H17V12Z",
  fan: "M12,11A1,1 0 0,0 11,12A1,1 0 0,0 12,13A1,1 0 0,0 13,12A1,1 0 0,0 12,11M12.5,2C17,2 17.11,5.57 14.75,6.75C13.76,7.24 13.32,8.29 13.13,9.22C13.61,9.42 14.03,9.73 14.35,10.13C18.05,8.13 22.03,8.92 22.03,12.5C22.03,17 18.46,17.1 17.28,14.73C16.78,13.74 15.72,13.3 14.79,13.11C14.59,13.59 14.28,14 13.88,14.34C15.87,18.03 15.08,22 11.5,22C7,22 6.91,18.42 9.27,17.24C10.25,16.75 10.69,15.71 10.89,14.79C10.4,14.59 9.97,14.27 9.65,13.87C5.96,15.85 2,15.07 2,11.5C2,7 5.56,6.89 6.74,9.26C7.24,10.25 8.29,10.68 9.22,10.87C9.41,10.39 9.73,9.97 10.14,9.65C8.15,5.96 8.94,2 12.5,2Z",
};

const DOMAIN = "thriftherm";
// what the integration names a room's entities and the system's (translation keys)
const GAP_FULL_K = 2; // the gap to the target a room bar is full at, as the heat demand is by default
// a further air conditioner (an indoor unit after the first): one command entity each, collected apart from the system's
const UNIT_KEY = "heat_pump_unit_command";
const UNIT_KEYS = [UNIT_KEY, "heat_pump_unit_blocked", "heat_pump_unit_cop", "heat_pump_unit_thermal_power",
  "heat_pump_unit_electrical_power", "heat_pump_unit_measured_cop", "heat_pump_unit_run_state",
  "heat_pump_unit_defrost_suspected", "heat_pump_unit_heating_available"];
const ROOM_KEYS = ["room_target", "room_demand", "room_window_open", "room_heating_allowed", "room_boost",
  "room_drying", "room_drying_mode", "room_comfort_temp", "room_setback_temp", "room_thermostat_plan", "room_trend"];
// what a tapped room can offer; the card's option hidden_controls leaves any of them out
const CONTROLS = ["info", "now", "comfort", "setback", "quick_heat_up", "dry_now", "schedule"];
const OVERRIDE_MIN = 5; // the range of the set_override action
const OVERRIDE_MAX = 30;
// a first air conditioner's safety issues, worded with its name beside further ones
const FIRST_UNIT_ISSUES = ["midea_unavailable", "midea_error_code", "midea_power_sensor_invalid"];
// safety issues the control goes on with unharmed: alone they are shown as a hint, not as an alarm
const SOFT_SAFETY_ISSUES = ["room_using_trv_fallback"];
// decision reasons that only describe normal operation; the others are worth a line
const ORDINARY_REASONS = new Set(["hot_water_priority", "mode_off", "mode_boiler_only", "mode_heat_pump_only",
  "cop_above_break_even", "heat_pump_cheaper", "cop_below_break_even", "room_below_target", "mode_away", "no_demand",
  "heat_pump_runs_through", "heat_pump_gas_cheaper", "heat_pump_plan_only", "off_long_pause",
  "heat_pump_cannot_heat"]);
// only for a card that cannot reach the integration at all
const RETRY_MS = 30000; // after a failed request for the wording or the reasons
const FALLBACK = {
  de: "Thriftherm ist nicht eingerichtet, oder seine Entitäten sind deaktiviert.",
  en: "Thriftherm is not set up, or its entities are disabled.",
};
// its entities there but its wording not to be had, a few tries in a row: Thriftherm did not load (review 2026-11-08)
const NOT_LOADED = {
  de: "Thriftherm ist nicht geladen. Warum, steht unter Einstellungen › System › Protokolle.",
  en: "Thriftherm is not loaded. Settings › System › Logs says why.",
};
const NOT_LOADED_AFTER = 3; // failed requests for the wording, about a minute: a restart is over by then
const viewerLanguage = (hass) => (hass.language?.toLowerCase().startsWith("de") ? "de" : "en");

const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const icon = (name, cls = "") => `<svg class="icon ${cls}" viewBox="0 0 24 24" aria-hidden="true"><path d="${ICONS[name]}"/></svg>`;
const fill = (template, values) => String(template ?? "").replace(/\{(\w+)\}/g, (_, key) => values[key] ?? "");
const sentence = (text) => (text ? text.charAt(0).toUpperCase() + text.slice(1) : "");
const list = (value) => (Array.isArray(value) ? value : []); // an attribute that should be a list, whatever came
const num = (value) => (value === null || value === undefined || value === "" || Number.isNaN(Number(value)) ? null : Number(value));

const formatters = new Map();
function formatter(Kind, locale, options) {
  const key = `${Kind.name}|${locale}|${JSON.stringify(options)}`;
  if (!formatters.has(key)) formatters.set(key, new Kind(locale, options));
  return formatters.get(key);
}

// ------------------------------------------------------------------ wording from the integration
const textCache = new Map();
function loadTexts(hass) {
  const language = hass.language || "en";
  if (!textCache.has(language)) {
    const promise = hass.callWS({ type: `${DOMAIN}/card_texts`, language }).catch((err) => {
      textCache.delete(language); // try again with the next update
      throw err;
    });
    textCache.set(language, promise);
  }
  return textCache.get(language);
}

// ------------------------------------------------------------------ finding Thriftherm's entities
// the room in a device name: "Thriftherm Wohnzimmer" (before 0.7.4) and "Wohnzimmer" give the room, "Thriftherm" none
const roomPart = (name) => (name || "").trim().replace(/^Thriftherm(\s+|$)/i, "").trim();

function discover(hass) {
  const system = {};
  const rooms = [];
  const units = [];
  const unitBlocked = new Map(); // device -> its "blocked for heating"
  const byDevice = new Map();
  for (const entry of Object.values(hass.entities || {})) {
    if (entry.platform !== DOMAIN || !entry.translation_key) continue;
    if (UNIT_KEYS.includes(entry.translation_key)) {
      // every further unit has its own: they must not take each other's place under one key of the system
      if (entry.translation_key === UNIT_KEY) units.push({ entity: entry.entity_id, device: entry.device_id });
      else if (entry.translation_key === "heat_pump_unit_blocked") unitBlocked.set(entry.device_id, entry.entity_id);
    } else if (ROOM_KEYS.includes(entry.translation_key)) {
      if (!entry.device_id) continue;
      if (!byDevice.has(entry.device_id)) byDevice.set(entry.device_id, {});
      byDevice.get(entry.device_id)[entry.translation_key] = entry.entity_id;
    } else if (!entry.translation_key.startsWith("room_") || entry.translation_key === "room_control") {
      system[entry.translation_key] = entry.entity_id;
    }
  }
  for (const unit of units) unit.blocked = unitBlocked.get(unit.device);
  const waiting = [];
  for (const [deviceId, ids] of byDevice) {
    // its target disabled (left out of the registry list): no room to draw, and nothing to wait for (review 2026-11-08)
    if (!ids.room_target) continue;
    const target = hass.states[ids.room_target];
    // restored after a restart, before Thriftherm runs: no room key yet, look again once the target changes
    if (!target || !target.attributes.room_key) {
      waiting.push(ids.room_target);
      continue;
    }
    const device = hass.devices?.[deviceId];
    // Since Home Assistant 2026.11 a room device is a child of "Thriftherm" named after its room. A user who
    // renames it to just "Thriftherm" gets the room from the device's area, else from the name Thriftherm gave it.
    const key = target.attributes.room_key;
    const name =
      roomPart(device?.name_by_user) || hass.areas?.[device?.area_id]?.name || roomPart(device?.name) || key;
    const entities = {};
    for (const k of ROOM_KEYS) if (ids[k]) entities[k.replace(/^room_/, "")] = ids[k];
    rooms.push({ key, name, ids: entities });
  }
  return { system, rooms, units, waiting };
}

function orderedRooms(rooms, config) {
  const order = config.room_order || [];
  const position = (room) => {
    const index = order.indexOf(room.key);
    return index === -1 ? order.length + rooms.indexOf(room) : index;
  };
  return [...rooms].sort((a, b) => position(a) - position(b));
}

// ------------------------------------------------------------------ the card
class ThrifthermCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._config = {};
    this._open = new Set(); // rooms tapped open
    this._compare = false; // the comparison of the heat sources tapped open
    this._pending = {}; // numbers stepped but not yet confirmed by Home Assistant
    this._pendingSeen = {}; // the state each one was stepped from
    this._overrideRooms = {}; // a stepped room target: its entity -> the room, sent as a change by hand
    this._signature = "";
    this.shadowRoot.addEventListener("click", (ev) => this._onClick(ev));
    this.shadowRoot.addEventListener("change", (ev) => this._onChange(ev));
    this.shadowRoot.addEventListener("focusout", (ev) => this._onLeave(ev));
  }

  static getConfigElement() {
    return document.createElement("thriftherm-card-editor");
  }

  static getStubConfig() {
    return {};
  }

  setConfig(config) {
    this._config = { ...(config || {}) };
    this._signature = "";
    this._render();
  }

  set hass(hass) {
    this._hass = hass;
    if (!this._texts && !this._loading && !(this._failedAt > Date.now() - RETRY_MS)) {
      this._loading = true;
      loadTexts(hass)
        .then((t) => { this._texts = t; this._failedAt = 0; this._failures = 0; })
        .catch(() => { this._failedAt = Date.now(); this._failures = (this._failures || 0) + 1; })
        .finally(() => { this._loading = false; this._signature = ""; this._render(); });
    }
    if (this._texts && this._texts.language !== viewerLanguage(hass)) {
      this._texts = null; // the person switched the language
      this.hass = hass;
      return;
    }
    this._render();
  }

  getCardSize() {
    return 3 + (this._model?.rooms.length || 3);
  }

  getGridOptions() {
    return { columns: 12, min_columns: 6 };
  }

  // ---------------------------------------------------------------- helpers bound to hass
  // an entity Home Assistant cannot reach counts as missing: the card never shows "unavailable"
  _s(entityId) {
    const s = entityId ? this._hass.states[entityId] : undefined;
    return s && s.state !== "unavailable" ? s : undefined;
  }

  _sys(key) {
    return this._s(this._model.system[key]);
  }

  // the further air conditioners that have a state: their key, name and command, in the order of their keys
  _units() {
    return this._model.units.map((u) => {
      const command = this._s(u.entity);
      if (!command) return null;
      const key = String(command.attributes.unit_key ?? "");
      const device = this._hass.devices?.[u.device];
      const name = (device?.name_by_user || "").trim() || command.attributes.unit_name || device?.name || key;
      return { key, name, command, blocked: u.blocked };
    }).filter(Boolean).sort((a, b) => a.key.localeCompare(b.key, undefined, { numeric: true }));
  }

  _unitName(key) {
    return this._units().find((u) => u.key === key)?.name || key;
  }

  // the first heat pump's command and the further ones'
  _commands() {
    return [this._sys("midea_command"), ...this._units().map((u) => u.command)].filter(Boolean);
  }

  _t(key, values) {
    return fill(this._texts.card[key] ?? key, values || {});
  }

  _label(code) {
    if (code === null || code === undefined) return "";
    return this._texts.labels[code] || String(code).replace(/_/g, " ");
  }

  _state(stateObj) {
    return stateObj && stateObj.state !== "unknown" ? this._hass.formatEntityState(stateObj) : "";
  }

  _attr(stateObj, attribute) {
    const value = stateObj?.attributes?.[attribute];
    if (value === null || value === undefined || value === "") return "";
    const text = this._hass.formatEntityAttributeValue(stateObj, attribute);
    return text === value ? this._label(value) : text; // a code Home Assistant has no translation for
  }

  _locale() {
    const locale = this._hass.locale || {};
    switch (locale.number_format) {
      case "decimal_comma": return "de";
      case "comma_decimal": return "en-US";
      case "space_comma": return "fr";
      case "system": return undefined;
      default: return locale.language || this._hass.language;
    }
  }

  _num(value, digits = 1) {
    return formatter(Intl.NumberFormat, this._locale(), { minimumFractionDigits: digits, maximumFractionDigits: digits }).format(value);
  }

  _temp(value) {
    return value === null ? "" : `${this._num(value, 1)} °C`;
  }

  _timeZone() {
    return this._hass.locale?.time_zone === "server" ? this._hass.config?.time_zone : undefined;
  }

  _time(tsSeconds) {
    const date = new Date(tsSeconds * 1000);
    const lang = this._hass.locale?.language || this._hass.language;
    const timeZone = this._timeZone();
    const day = formatter(Intl.DateTimeFormat, "en-CA", { timeZone, year: "numeric", month: "2-digit", day: "2-digit" });
    const options = { hour: "2-digit", minute: "2-digit", timeZone };
    if (day.format(date) !== day.format(new Date())) options.weekday = "short";
    return formatter(Intl.DateTimeFormat, lang, options).format(date);
  }

  // ---------------------------------------------------------------- rendering
  _render() {
    if (!this._hass) return;
    if (this._failedAt && !this._texts) {
      // with Thriftherm's entities there, a failed request is mostly passing (a restart): wait for the next tries,
      // then say so instead of an empty gap on the dashboard
      const installed = Object.values(this._hass.entities || {}).some((e) => e.platform === DOMAIN);
      if (!installed) this._paint(`<div class="empty">${esc(FALLBACK[viewerLanguage(this._hass)])}</div>`);
      else if (this._failures >= NOT_LOADED_AFTER) this._paint(`<div class="empty">${esc(NOT_LOADED[viewerLanguage(this._hass)])}</div>`);
      return;
    }
    if (!this._texts) return;
    // a room waited for is looked for again when its target changes, not with every update: each look goes over
    // every entity of the installation (review 2026-11-08)
    const changed = this._model?.waiting.some((id, i) => this._hass.states[id] !== this._waitingStates[i]);
    // the areas too: a room device called just "Thriftherm" takes its name from its area
    const registries = this._entities !== this._hass.entities || this._devices !== this._hass.devices || this._areas !== this._hass.areas;
    if (registries || !this._model || changed) {
      this._entities = this._hass.entities;
      this._devices = this._hass.devices;
      this._areas = this._hass.areas;
      this._model = discover(this._hass);
      this._waitingStates = this._model.waiting.map((id) => this._hass.states[id]);
      const ids = this._watchedSystem();
      // a room's trend changes nearly every minute and shows in its info line only: watched below while the room is open
      for (const room of this._watchedRooms()) ids.push(...Object.entries(room.ids).filter(([k]) => k !== "trend").map(([, id]) => id));
      this._watched = ids;
    }
    // a stepped number is shown as stepped until Home Assistant reports it (or reports something else); not before it
    // has gone out: the 60 s cycle writes a room target anew within the 600 ms after a tap (review 2026-11-08)
    for (const [id, v] of Object.entries(this._pending)) {
      const s = this._hass.states[id];
      const sent = id in this._pendingSeen;
      if (!s || (sent && (num(s.state) === v || this._pendingSeen[id] !== s.last_updated))) {
        this._dropPending(id);
      }
    }
    const sources = this._watchedRooms().map((r) => this._hass.states[r.ids.target]?.attributes.temperature_entity).filter(Boolean);
    sources.push(...this._watchedRooms().filter((r) => this._open.has(r.key) && r.ids.trend).map((r) => r.ids.trend));
    const signature = [
      JSON.stringify(this._config), [...this._open].join(","), this._compare, JSON.stringify(this._pending),
      this._hass.language, ...[...this._watched, ...sources].map((id) => { const s = this._hass.states[id]; return s ? s.last_updated + s.state : "-"; }),
    ].join("|");
    if (signature === this._signature) return;
    if (this._editing()) {
      // the field keeps its block, the rest follows: a dropdown closed with Escape keeps the focus and fires no
      // change, and the rooms and a frost warning waited for a tap elsewhere (review 2026-11-08)
      const live = this.shadowRoot.querySelector?.(".live");
      if (live) live.innerHTML = this._liveBlocks();
      this._signature = signature;
      this._deferred = true; // the field's block is repainted when the field is left
      return;
    }
    this._signature = signature;

    const m = this._model;
    if (!m.rooms.length && !Object.keys(m.system).length) {
      this._paint(`<div class="empty">${esc(this._t("not_found"))}</div>`);
      return;
    }
    this._paint(this._paintAll());
  }

  _paintAll() {
    return `<div class="live">${this._liveBlocks()}</div>${this._modeBlock()}`;
  }

  // all but the operating mode: what is repainted while its dropdown or the return field is in use
  _liveBlocks() {
    const title = this._config.title ? `<div class="title">${esc(this._config.title)}</div>` : "";
    return title + this._sourceBlock() + this._warnings() + this._roomsBlock();
  }

  // the entities whose changes repaint the card
  _watchedSystem() {
    return [...Object.values(this._model.system), ...this._model.units.flatMap((u) => [u.entity, u.blocked])].filter(Boolean);
  }

  _watchedRooms() {
    return this._model.rooms;
  }

  // a dropdown or field in use: repainting would close it or drop what is being typed
  _editing() {
    const active = this.shadowRoot.activeElement;
    return !!active && (active.tagName === "SELECT" || active.tagName === "INPUT");
  }

  _paint(body) {
    this.shadowRoot.innerHTML = `<style>${STYLE}</style><ha-card><div class="card">${body}</div></ha-card>`;
  }

  // the season in force: the select's state is the choice, automatic (§20.2) tells the season in its attribute
  _coolingSeason() {
    const season = this._sys("season");
    return (season?.attributes?.season ?? season?.state) === "cooling";
  }

  // the season row: the choice, and with automatic the season it chose and why (docs/PHASE12_COOLING.md §20.2)
  _seasonRow() {
    const season = this._sys("season");
    if (!season) return "";
    const fmt = (o) => this._hass.formatEntityState(season, o);
    const options = (season.attributes.options || []).map((o) =>
      `<option value="${esc(o)}"${o === season.state ? " selected" : ""}>${esc(fmt(o))}</option>`).join("");
    let auto = "";
    if (season.state === "auto" && season.attributes.season) {
      const why = season.attributes.reason ? ` · ${this._label(season.attributes.reason)}` : "";
      auto = `<span class="season-auto">${esc(`${fmt("auto")}: ${fmt(season.attributes.season)}${why}`)}</span>`;
    }
    return `<label class="mode-row"><span>${esc(this._t("season"))}</span>
        <select data-action="mode" data-entity="${esc(season.entity_id)}">${options}</select></label>${auto}`;
  }

  // 1. heat source in a sentence, the comparison on a tap
  _sourceBlock() {
    const hp = this._sys("midea_command");
    const boiler = this._sys("boiler_command");
    if (!hp && !boiler) return ""; // neither a heat pump nor a boiler to tell about
    const hpHeats = this._commands().some((c) => c.state === "heat");
    const boilerHeats = boiler?.state === "heat";
    if (this._coolingSeason()) {
      // the cooling season (docs/PHASE12_COOLING.md): what the air conditioner does and why; costs say nothing here
      const cools = hp?.state === "cool";
      const why = this._label(this._attr(hp, "reason"));
      return `
      <div class="source">
        ${icon("heatPump", cools ? "hp" : "muted")}
        <span class="source-text"><span class="headline">${esc(this._t(cools ? "heat_pump_cools" : "cooling_rests"))}</span>${why ? `<span class="sub">${esc(why)}</span>` : ""}</span>
      </div>`;
    }
    // under „observe only“ the boiler's command is a plan: nothing went to the boiler, whatever it does itself
    const boilerPlanned = boilerHeats && boiler.attributes.commands_sent === false;
    let line;
    if (hpHeats && boilerHeats && !boilerPlanned) line = this._t("both_heat");
    else if (hpHeats) line = this._t("heat_pump_heats");
    else if (boilerPlanned) line = this._t("boiler_would_heat");
    else if (boilerHeats) line = this._t("boiler_heats");
    else line = this._t("nothing_heats");

    let sub = "";
    // the price of the one that heats: with several outdoor units they differ, and the first may rest
    const firstName = hp?.attributes.unit_name;
    const heating = hp && hp.state !== "heat" ? this._units().find((u) => u.command.state === "heat") : undefined;
    const costOf = heating ? heating.name : firstName;
    const hpCost = num(heating ? heating.command.attributes.heat_cost_eur_kwh : this._sys("midea_cost_per_kwh_thermal")?.state);
    const centralCost = num(this._sys("gas_cost_per_kwh_thermal")?.state);
    if (hp && hpCost !== null && centralCost !== null) {
      sub = this._t("cost_line", {
        heat_pump: this._num(hpCost * 100), central: this._num(centralCost * 100),
        central_name: this._t(boiler ? "gas" : "district"),
      });
    } else if (hp && hpCost !== null) {
      sub = this._t("cost_per_kwh", { value: this._num(hpCost * 100) });
    } else if (!hp && boiler) {
      sub = sentence(this._attr(boiler, "reason")); // without a heat pump: why the boiler does what it does
    }
    if (hp && sub && costOf) sub = `${costOf}: ${sub}`;
    const sourceIcon = hpHeats ? icon("heatPump", "hp") : boilerHeats && !boilerPlanned ? icon("fire", "flame") : icon(hp ? "heatPump" : "boiler", "muted");
    return `
      <button class="source" data-action="compare" aria-expanded="${this._compare}">
        ${sourceIcon}
        <span class="source-text"><span class="headline">${esc(line)}</span>${sub ? `<span class="sub">${esc(sub)}</span>` : ""}</span>
        ${icon("chevron", `chevron${this._compare ? " open" : ""}`)}
      </button>
      ${this._compare ? this._comparison() : ""}`;
  }

  _comparison() {
    const hp = this._sys("midea_command");
    const boiler = this._sys("boiler_command");
    const columns = [];
    if (boiler) {
      const flow = num(this._sys("boiler_flow_setpoint")?.state);
      const cost = num(this._sys("gas_cost_per_kwh_thermal")?.state);
      const blockers = (boiler.attributes.blockers || []).map((b) => this._label(b));
      columns.push(this._column("boiler", this._t("boiler"), boiler, [
        flow !== null ? this._t("flow_setpoint", { value: this._temp(flow) }) : "",
        cost !== null ? this._t("cost_per_kwh", { value: this._num(cost * 100) }) : "",
        this._flowDriver(),
      ], blockers.length ? this._t("blocked", { reason: blockers.join(", ") }) : ""));
    }
    if (hp) {
      const used = num(hp.attributes.decision_cop);
      const measured = num(this._sys("midea_cop")?.state);
      const cost = num(this._sys("midea_cost_per_kwh_thermal")?.state);
      let cop = used !== null ? this._t("cop_used", { value: this._num(used, 2) }) : "";
      if (measured !== null) cop += `${cop ? ", " : ""}${this._t("cop_measured", { value: this._num(measured, 2) })}`;
      const blocked = this._sys("midea_blocked");
      const blockers = (hp.attributes.blockers || []).map((b) => this._label(b));
      let lock = "";
      if (blocked?.state === "on") lock = this._t("blocked", { reason: this._attr(blocked, "reason") });
      else if (blockers.length) lock = this._t("blocked", { reason: blockers.join(", ") });
      // beside further air conditioners these are the first one's figures: named so
      columns.push(this._column("heatPump", hp.attributes.unit_name || this._t("heat_pump"), hp, [
        cop, cost !== null ? this._t("cost_per_kwh", { value: this._num(cost * 100) }) : "",
      ], lock));
    }
    if (!boiler && hp) {
      const cost = num(this._sys("gas_cost_per_kwh_thermal")?.state);
      if (cost !== null) {
        columns.push(`<div class="col"><div class="col-head">${icon("boiler")}<span>${esc(this._t("district_heating"))}</span></div>
          <div class="fact">${esc(this._t("cost_per_kwh", { value: this._num(cost * 100) }))}</div></div>`);
      }
    }
    const footer = [];
    const breakEven = num(this._sys("break_even_cop")?.state);
    if (hp && breakEven !== null) footer.push(this._t("break_even", { value: this._num(breakEven, 2) }));
    const learning = this._sys("learning_state");
    if (boiler && learning) footer.push(this._t("learning", { state: this._learning(learning) }));
    const unitLines = this._units().map((u) => {
      const reason = this._attr(u.command, "reason");
      let text = this._t(reason ? "unit_line" : "unit_line_plain", { name: u.name, state: this._state(u.command), reason });
      const cop = num(u.command.attributes.decision_cop);
      if (cop !== null) text += ` · ${this._t("cop_used", { value: this._num(cop, 2) })}`;
      return `<div class="unit-line">${esc(text)}</div>`;
    });
    return `<div class="compare">
      <div class="compare-title">${esc(this._t("compare_title"))}</div>
      <div class="cols">${columns.join("")}</div>
      ${unitLines.length ? `<div class="unit-lines">${unitLines.join("")}</div>` : ""}
      ${footer.length ? `<div class="compare-foot">${footer.map(esc).join(" · ")}</div>` : ""}
    </div>`;
  }

  // The room that set the flow in most of the last seven days, with its line clearly above the others' (plan Abgleich
  // §3.2): everybody gets a higher flow for it. Shown, no warning: a tenant often cannot touch a lockshield.
  _flowDriver() {
    const driver = this._sys("learning_state")?.attributes.flow_driver;
    if (!driver || driver.hours_share < 0.5 || driver.above_median_k < 1.0) return "";
    return this._t("flow_driver", { room: driver.room, value: this._num(driver.above_median_k, 1) });
  }

  _column(iconName, name, command, facts, lock) {
    // "blocked" says nothing the lock line below does not say better
    const why = lock && command.attributes.reason === "blocked" ? "" : this._attr(command, "reason");
    return `<div class="col">
      <div class="col-head">${icon(iconName)}<span>${esc(name)}</span></div>
      <div class="does">${esc(this._state(command))}</div>
      ${why ? `<div class="why">${esc(why)}</div>` : ""}
      ${facts.filter(Boolean).map((f) => `<div class="fact">${esc(f)}</div>`).join("")}
      ${lock ? `<div class="lock">${icon("lock")}<span>${esc(lock)}</span></div>` : ""}
    </div>`;
  }

  _learning(learning) {
    const state = this._state(learning);
    // "waiting for a heating run" says by itself that the boiler is not heating right now
    const codes = list(learning.attributes.paused_because).map(String).filter((c) => c !== "no_heating_run");
    if (!codes.length) return state;
    const clauses = this._texts.paused_because;
    const why = [...new Set(codes.map((c) => (c.startsWith("safety_") ? clauses.safety : clauses[c] || this._label(c))))];
    // held back by something else than the missing heating run, it is paused, whatever the boiler does
    const paused = learning.state === "paused" ? this._t("learning_paused") : state;
    return this._t("because", { state: paused, why: why.join(this._t("and")) });
  }

  // 2. warnings, only when there are some
  _warnings() {
    const out = [];
    const names = Object.fromEntries(this._model.rooms.map((r) => [r.key, r.name]));
    const roomName = (key) => names[key] || key;
    const covered = new Set(["room_window_open"]);

    const safety = this._sys("safety_state");
    // beside further air conditioners the first one is named too (its command's unit_name), with the unit wording
    const firstName = this._sys("midea_command")?.attributes.unit_name;
    const issueText = (issue) => {
      // "code:detail" has wording of its own where the detail says more (a power sensor in another unit)
      const [code, detail, ...rest] = String(issue).split(":");
      if (firstName && FIRST_UNIT_ISSUES.includes(code)) {
        // "wrong_unit:<unit>" has wording of its own, naming what the sensor reports in
        const wrong = detail === "wrong_unit";
        const named = code.replace("midea_", "midea_unit_").replace("sensor_invalid", wrong ? "sensor_wrong_unit" : "sensor_invalid");
        return fill(this._texts.safety_issues[named] || "", { unit: firstName, code: wrong ? rest.join(":") : detail });
      }
      const template = this._texts.safety_issues[`${code}:${detail}`] || this._texts.safety_issues[code];
      // a further air conditioner is named by its key: "midea_unit_unavailable:<key>", "midea_unit_error_code:<key>:<code>"
      if (template && code.startsWith("midea_unit_")) return fill(template, { unit: this._unitName(detail), code: rest.join(":") });
      return template ? fill(template, { room: roomName(detail), code: detail, unit: rest.join(":") }) : "";
    };
    const safetyKnown = safety && safety.state !== "unavailable" && safety.state !== "unknown";
    if (safetyKnown && safety.state === "ok") {
      // another source heats, so a further unit's trouble degrades nothing: it is a hint all the same
      // the first one's too, beside further ones; that a unit is not reachable its block warning says, whichever it is
      const hint = (i) => (String(i).startsWith("midea_unit_") && !String(i).startsWith("midea_unit_unavailable:"))
        || (firstName && FIRST_UNIT_ISSUES.includes(String(i).split(":")[0]) && i !== "midea_unavailable");
      const trouble = [...new Set((safety.attributes.issues || []).filter(hint).map(issueText).filter(Boolean))];
      if (trouble.length) out.push(this._warning("warning", "alert", trouble.join(", ")));
    }
    if (safetyKnown && safety.state !== "ok") {
      const issues = [...new Set((safety.attributes.issues || []).map(issueText).filter(Boolean))];
      const frost = (safety.attributes.frost_rooms || []).map(roomName);
      const parts = [...issues];
      if (frost.length) parts.push(this._t("frost", { rooms: frost.join(", ") }));
      // a room measured by its thermostat is still controlled: a hint, unless anything else stands beside it
      const all = safety.attributes.issues || [];
      const soft = safety.state === "degraded" && !frost.length && all.length > 0
        && all.every((i) => SOFT_SAFETY_ISSUES.includes(String(i).split(":")[0]));
      const text = `${this._t("safety")}${parts.length ? `: ${parts.join(", ")}` : ""}`;
      out.push(this._warning(soft ? "warning" : "error", "shield", text));
      covered.add("safety_fallback").add("frost_protection");
    }

    const blocked = this._sys("midea_blocked");
    // in boiler only and off the heat pump does not heat: what keeps it from heating is no warning there;
    // switched to a mode that uses it, the warning is back with the new mode
    const heatPumpUnused = ["boiler_only", "off"].includes(this._sys("mode")?.state);
    // each blocked air conditioner has a line of its own, by its name beside further ones
    const locked = [[firstName, blocked], ...this._units().map((u) => [u.name, this._s(u.blocked)])]
      .filter(([, entity]) => entity?.state === "on");
    if (locked.length || heatPumpUnused) {
      for (const [name, entity] of heatPumpUnused ? [] : locked) {
        const reason = this._attr(entity, "reason");
        const text = name ? this._t("unit_blocked", { name, reason }) : this._t("heat_pump_blocked", { reason });
        out.push(this._warning("warning", "lock", text));
      }
      // its reason names the block already: icing, not ready to heat (off, out of reach, another mode), too cold
      // outside; and that heat pump rooms wait for it says the block once more
      covered.add("heat_pump_blocked").add("heat_pump_unavailable").add("heat_pump_outdoor_too_cold").add("heat_pump_rooms_blocked");
    }

    const hidden = new Set(this._config.hidden_rooms || []); // a room hidden on purpose does not nag about its window
    for (const room of this._model.rooms) {
      if (!hidden.has(room.key) && this._s(room.ids.window_open)?.state === "on" && this._s(room.ids.heating_allowed)?.state === "off") {
        out.push(this._warning("info", "window", fill(this._texts.templates.room_window_open, { room: room.name })));
      }
    }

    const override = this._sys("override_active");
    const hand = [];
    if (override?.state === "on") {
      for (const [key, value] of Object.entries(override.attributes.overrides || {})) {
        const until = num(value?.until_ts);
        hand.push(until !== null ? `${roomName(key)} ${this._t("until", { time: this._time(until) })}` : roomName(key));
      }
    }
    const byHand = (c) => c && (c.attributes.reason === "manual_takeover" || c.attributes.manual_by);
    // beside further air conditioners each one changed by hand is named
    const units = this._units();
    const handled = [[firstName, this._sys("midea_command")], ...units.map((u) => [u.name, u.command])]
      .filter(([, command]) => byHand(command));
    const hpByHand = handled.length > 0;
    if (hand.length || hpByHand) {
      const names = units.length ? handled.map(([name]) => name).filter(Boolean).join(", ") : "";
      const unitText = names ? this._t("units_by_hand", { names }) : this._t("heat_pump_by_hand");
      const text = [hand.length ? this._t("override", { rooms: hand.join(", ") }) : "", hpByHand ? unitText : ""]
        .filter(Boolean).join(". ");
      const button = this._model.system.resume_automatic
        ? `<button class="btn" data-action="resume">${icon("restore")}<span>${esc(this._t("back_to_automatic"))}</span></button>` : "";
      out.push(this._warning("warning", "hand", text, button));
    }

    const decision = this._sys("decision_reason");
    const codes = list(decision?.attributes.reason_codes);
    if (codes.some((code) => !ORDINARY_REASONS.has(code) && !covered.has(code))) {
      const reasons = this._reasons(decision);
      reasons.codes.forEach((code, i) => {
        if (!ORDINARY_REASONS.has(code) && !covered.has(code) && reasons.texts[i]) {
          out.push(this._warning("warning", "alert", sentence(reasons.texts[i])));
        }
      });
    }
    return out.length ? `<div class="warnings">${out.join("")}</div>` : "";
  }

  // the attribute holds the reasons in the server's language; the card asks for the viewer's
  _reasons(decision) {
    const stamp = `${decision.last_updated}|${this._hass.language}`;
    if (this._reasonCache?.stamp === stamp) return this._reasonCache;
    if (this._reasonAsked !== stamp) {
      this._reasonAsked = stamp;
      this._hass.callWS({ type: `${DOMAIN}/decision_reasons`, language: this._hass.language })
        .then((r) => { this._reasonCache = { stamp, codes: r.codes, texts: r.texts }; this._signature = ""; this._render(); })
        .catch(() => {
          // cut off (a reconnect) or refused: asked again after a while, not only once the reason changes (review 2026-11-08)
          setTimeout(() => {
            if (this._reasonAsked !== stamp) return;
            this._reasonAsked = undefined;
            this._signature = "";
            this._render();
          }, RETRY_MS);
        });
    }
    // the reasons before until the answer is there: a warning that stays does not blink (review 2026-11-08),
    // and one the decision no longer has is gone at once, whether the answer is late or failed (second review 2026-11-08)
    const live = new Set(decision.attributes.reason_codes || []);
    const old = this._reasonCache || { codes: [], texts: [] };
    const kept = old.codes.map((code, i) => [code, old.texts[i]]).filter(([code]) => live.has(code));
    return { codes: kept.map(([code]) => code), texts: kept.map(([, text]) => text) };
  }

  _warning(kind, iconName, text, extra = "") {
    return `<div class="warn ${kind}">${icon(iconName)}<span class="warn-text">${esc(text)}</span>${extra}</div>`;
  }

  // 3. one row per room
  _roomsBlock() {
    const hidden = new Set(this._config.hidden_rooms || []);
    const rooms = orderedRooms(this._model.rooms, this._config).filter((r) => !hidden.has(r.key));
    if (!rooms.length) return "";
    return `<div class="rooms">${rooms.map((r) => this._safeRoom(r)).join("")}</div>`;
  }

  // a room that cannot be shown leaves the others on the card (2026-11-15: one room showed the card as a configuration
  // error as a whole); what went wrong goes to the browser's console
  _safeRoom(room) {
    try {
      return this._room(room);
    } catch (err) {
      console.error(`thriftherm-card: room ${room.key} could not be shown`, err);
      return this._roomOff(room);
    }
  }

  // the room by its name alone, greyed: it is there, but nothing can be said or set
  _roomOff(room) {
    return `<div class="room off"><div class="room-head"><span class="room-name"><span class="name">${esc(room.name)}</span></span></div></div>`;
  }

  _room(room) {
    const target = this._s(room.ids.target);
    // unavailable for a moment (a reload, a restart): the row stays where it is instead of vanishing (audit 2026-12)
    if (!target) return this._hass.states[room.ids.target] ? this._roomOff(room) : "";
    const a = target.attributes;
    const current = this._measured(a.temperature_entity);
    // in the cooling season a served room shows its cooling target; its heating target is the frost limit then
    const cooling = this._coolingSeason() && a.cool_reason !== undefined;
    const setpoint = cooling ? num(a.cool_target) : num(target.state);
    const windowOpen = this._s(room.ids.window_open)?.state === "on";
    const allowed = this._s(room.ids.heating_allowed)?.state !== "off";
    const demandState = this._s(room.ids.demand);
    const byHand = a.reason === "override" || !!a.override_by;
    const boilerCommand = this._sys("boiler_command");
    // a flame only where the boiler was really told to heat, not under „observe only“
    const boilerHeats = boilerCommand?.state === "heat" && boilerCommand.attributes.commands_sent !== false
      && demandState?.attributes.boiler_call === "calling";
    const hpServes = this._commands().some((c) => c.state === "heat" && (c.attributes.served_rooms || []).includes(room.key));

    const badges = [
      boilerHeats ? icon("fire", "flame") : "",
      hpServes ? icon("heatPump", "hp") : "",
      byHand ? icon("hand", "hand") : "",
      windowOpen ? icon("window", "window") : "",
    ].join("");

    let reason;
    if (cooling) reason = windowOpen ? this._t("window_open") : this._label(a.cool_reason);
    else if (windowOpen) reason = this._t("window_open");
    else if (byHand) {
      const until = num(a.override_until_ts);
      reason = until !== null ? `${this._t("by_hand")}, ${this._t("until", { time: this._time(until) })}` : this._t("by_hand");
    } else if (a.quick_heat_up) reason = this._t("quick_heat_up");
    else if (!allowed && (demandState?.attributes.issues || []).includes("thermostat_silent")) reason = this._t("thermostat_silent");
    else if (!allowed && this._s(room.ids.thermostat_plan)?.attributes.reason === "thermostat_off") reason = this._label("thermostat_off");
    else if (demandState?.attributes.boiler_call === "stalled" && num(demandState.attributes.calls_again_below) !== null) {
      // reached within a few tenths and hardly rising any more: the boiler stays off until the room cools
      reason = this._t("stalled", { temp: this._temp(num(demandState.attributes.calls_again_below)) });
    } else reason = this._attr(target, "reason");
    // how far its valves may open, where a valve has an opening limit and it is below fully open (0.8.2)
    const opening = num(demandState?.attributes.valve_opening_pct);
    if (!cooling && !windowOpen && opening !== null && opening < 100) {
      reason = `${reason} · ${this._t("valve_opening", { value: this._num(opening, 0) })}`;
    }
    // it may heat up slowly and gets no more flow than the other rooms ask for (plan Abgleich §6a): say why it is slow
    if (!cooling && !windowOpen && demandState?.attributes.heats_slowly) reason = `${reason} · ${this._t("heats_slowly")}`;

    const open = this._open.has(room.key);
    // the gap to the target in °C, full at 2 degrees (0.8.2): the heat demand in percent read like a valve or an output
    const gap = current !== null && setpoint !== null && !cooling ? Math.round((setpoint - current) * 10) / 10 : null;
    const bar = allowed && gap !== null && gap > 0
      ? `<div class="bar" role="img" aria-label="${esc(this._t("below_target", { value: this._temp(gap) }))}"><div style="width:${Math.min(100, Math.max(4, gap / GAP_FULL_K * 100))}%"></div></div>` : "";
    const head = `<span class="room-name"><span class="name">${esc(room.name)}</span><span class="badges">${badges}</span></span>
        <span class="temps">${current !== null ? `<span class="current">${esc(this._num(current))}°</span>` : ""}${setpoint !== null ? `<span class="target">→ ${esc(this._num(setpoint))}°</span>` : ""}</span>
        <span class="reason">${esc(reason)}</span>
        ${bar}`;
    // the room card shows the room always open: its head is no button to tap, and with `header: false`
    // none at all, for a room page whose own card shows temperature and target already
    const headBlock = this._single
      ? (this._config.header === false ? "" : `<div class="room-head">${head}</div>`)
      : `<button class="room-head" data-action="room" data-room="${esc(room.key)}" aria-expanded="${open}">${head}</button>`;
    return `<div class="room${allowed ? "" : " off"}${open ? " open" : ""}">
      ${headBlock}
      ${open ? this._roomDetail(room, byHand) : ""}
    </div>`;
  }

  // what the schedule does next and where the room is heading: on a room page also without the head.
  // The trend comes from the room's trend sensor, which is off until it is switched on.
  _infoLine(room, target) {
    const out = [];
    const at = num(target?.attributes.next_change_ts);
    const to = num(target?.attributes.next_target);
    if (at !== null && to !== null) out.push(this._t("next_change", { time: this._time(at), temp: this._temp(to) }));
    const trend = num(this._s(room.ids.trend)?.state);
    if (trend !== null && Math.abs(trend) < 0.05) out.push(this._t("trend_steady"));
    else if (trend !== null) out.push(this._t(trend > 0 ? "trend_rising" : "trend_falling", { value: this._num(Math.abs(trend), 1) }));
    return out.join(" · ");
  }

  // the room's balancing hint from what was learned (plan Abgleich §4), with the note that other heat bends it; none
  // where it fits or too little is known yet
  _balanceHint(room) {
    const hints = this._sys("learning_state")?.attributes.balance_hints;
    const row = (hints?.rooms || []).find((r) => r.room_key === room.key);
    if (!row || ["fits", "too_few_data"].includes(row.tip)) return "";
    return `${this._t(`balance_${row.tip}`)} ${this._t("balance_note")}`;
  }

  // the room temperature where Thriftherm reads it: the room sensor, or the valve standing in for it
  _measured(entityId) {
    const s = this._s(entityId);
    if (!s) return null;
    return entityId.startsWith("climate.") ? num(s.attributes.current_temperature) : num(s.state);
  }

  _roomDetail(room, byHand) {
    const parts = [];
    const shown = (control) => !(this._config.hidden_controls || []).includes(control);
    // the target right now, changed by hand: Thriftherm keeps it for the usual time of a change by hand
    const target = this._s(room.ids.target);
    const info = shown("info") ? this._infoLine(room, target) : "";
    if (info) parts.push(`<div class="room-info">${esc(info)}</div>`);
    const hint = shown("info") ? this._balanceHint(room) : "";
    if (hint) parts.push(`<div class="room-info">${esc(hint)}</div>`);
    if (shown("now") && target && num(target.state) !== null) {
      const value = this._pending[target.entity_id] ?? num(target.state);
      parts.push(`<div class="stepper">
        <span class="step-label">${esc(this._t("now"))}</span>
        <button class="round" data-action="override" data-entity="${esc(target.entity_id)}" data-room="${esc(room.key)}" data-delta="-1" aria-label="${esc(this._t("now"))} −">${icon("minus")}</button>
        <span class="step-value">${esc(this._temp(value))}</span>
        <button class="round" data-action="override" data-entity="${esc(target.entity_id)}" data-room="${esc(room.key)}" data-delta="1" aria-label="${esc(this._t("now"))} +">${icon("plus")}</button>
      </div>`);
    }
    for (const kind of ["comfort_temp", "setback_temp"]) {
      if (!shown(kind === "comfort_temp" ? "comfort" : "setback")) continue;
      const s = this._s(room.ids[kind]);
      if (!s || num(s.state) === null) continue;
      const value = this._pending[s.entity_id] ?? num(s.state);
      const label = esc(this._t(kind === "comfort_temp" ? "comfort" : "setback"));
      parts.push(`<div class="stepper">
        <span class="step-label">${label}</span>
        <button class="round" data-action="step" data-entity="${esc(s.entity_id)}" data-delta="-1" aria-label="${label} −">${icon("minus")}</button>
        <span class="step-value">${esc(this._temp(value))}</span>
        <button class="round" data-action="step" data-entity="${esc(s.entity_id)}" data-delta="1" aria-label="${label} +">${icon("plus")}</button>
      </div>`);
    }
    const buttons = [];
    if (shown("quick_heat_up") && room.ids.boost && this._s(room.ids.boost)) {
      buttons.push(`<button class="btn" data-action="press" data-entity="${esc(room.ids.boost)}">${icon("fire")}<span>${esc(this._t("quick_heat_up"))}</span></button>`);
    }
    if (shown("dry_now") && room.ids.drying && this._s(room.ids.drying)) {
      buttons.push(`<button class="btn" data-action="press" data-entity="${esc(room.ids.drying)}">${icon("fan")}<span>${esc(this._t("dry_now"))}</span></button>`);
    }
    const schedule = target?.attributes.schedule_entity;
    if (shown("schedule") && schedule && this._s(schedule)) {
      buttons.push(`<button class="btn" data-action="more-info" data-entity="${esc(schedule)}">${icon("calendar")}<span>${esc(this._t("schedule"))}</span></button>`);
    }
    // what "back to automatic" ends for the room: a change by hand, a quick heat-up, a drying started with the button
    const quick = target?.attributes.quick_heat_up === true;
    const driedByHand = this._s(room.ids.drying_mode)?.attributes.by_hand === true;
    if (byHand || quick || driedByHand) {
      buttons.push(`<button class="btn" data-action="room-resume" data-room="${esc(room.key)}">${icon("restore")}<span>${esc(this._t("back_to_automatic"))}</span></button>`);
    }
    if (buttons.length) parts.push(`<div class="buttons">${buttons.join("")}</div>`);
    return `<div class="detail">${parts.join("")}</div>`;
  }

  // 4. operating mode
  _modeBlock() {
    const mode = this._sys("mode");
    if (!mode) return "";
    const options = (mode.attributes.options || []).map((o) =>
      `<option value="${esc(o)}"${o === mode.state ? " selected" : ""}>${esc(this._hass.formatEntityState(mode, o))}</option>`).join("");
    let away = "";
    const ret = this._sys("away_return");
    if (mode.state === "away" && ret) {
      away = `<label class="mode-row"><span>${esc(this._t("return"))}</span>
        <input type="datetime-local" data-action="return" data-entity="${esc(ret.entity_id)}" data-sent="${esc(this._localInput(ret.state))}" value="${esc(this._localInput(ret.state))}"></label>`;
    }
    return `<div class="mode">
      <label class="mode-row"><span>${esc(this._t("operating_mode"))}</span>
        <select data-action="mode" data-entity="${esc(mode.entity_id)}">${options}</select></label>
      ${away}
      ${this._seasonRow()}
    </div>`;
  }

  // the planned return as the date field shows it: in Home Assistant's time zone, which set_value assumes
  _localInput(iso) {
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return "";
    const parts = Object.fromEntries(formatter(Intl.DateTimeFormat, "en-CA", {
      timeZone: this._hass.config?.time_zone, year: "numeric", month: "2-digit", day: "2-digit",
      hour: "2-digit", minute: "2-digit", hourCycle: "h23",
    }).formatToParts(date).map((p) => [p.type, p.value]));
    return `${parts.year}-${parts.month}-${parts.day}T${parts.hour}:${parts.minute}`;
  }

  // ---------------------------------------------------------------- actions
  _onClick(ev) {
    const el = ev.target.closest("[data-action]");
    if (!el || !this._hass) return;
    const action = el.dataset.action;
    if (action === "compare") {
      this._compare = !this._compare;
    } else if (action === "room") {
      const key = el.dataset.room;
      if (this._open.has(key)) this._open.delete(key); else this._open.add(key);
    } else if (action === "resume") {
      this._hass.callService("button", "press", {}, { entity_id: this._model.system.resume_automatic });
    } else if (action === "room-resume") {
      this._hass.callService(DOMAIN, "clear_override", { room: el.dataset.room });
    } else if (action === "press") {
      this._hass.callService("button", "press", {}, { entity_id: el.dataset.entity });
    } else if (action === "step") {
      this._step(el.dataset.entity, Number(el.dataset.delta));
    } else if (action === "override") {
      this._overrideRooms[el.dataset.entity] = el.dataset.room;
      this._step(el.dataset.entity, Number(el.dataset.delta));
    } else if (action === "more-info") {
      this.dispatchEvent(new CustomEvent("hass-more-info", { detail: { entityId: el.dataset.entity }, bubbles: true, composed: true }));
      return;
    } else {
      return;
    }
    this._render();
  }

  _step(entityId, direction) {
    const s = this._s(entityId);
    if (!s) return;
    const room = this._overrideRooms[entityId];
    const step = num(s.attributes.step) || 0.5;
    const min = num(s.attributes.min) ?? (room ? OVERRIDE_MIN : -Infinity);
    const max = num(s.attributes.max) ?? (room ? OVERRIDE_MAX : Infinity);
    const base = this._pending[entityId] ?? num(s.state);
    const value = Math.min(max, Math.max(min, Math.round((base + direction * step) / step) * step));
    if (value === base) return;
    this._pending[entityId] = value;
    delete this._pendingSeen[entityId]; // not sent yet
    clearTimeout(this._stepTimer);
    // a few taps in a row send one value
    this._stepTimer = setTimeout(() => {
      for (const [id, v] of Object.entries(this._pending)) {
        if (id in this._pendingSeen) continue; // gone out already, waiting for its answer
        this._pendingSeen[id] = this._hass.states[id]?.last_updated; // the state it was sent from
        const room = this._overrideRooms[id];
        const sent = room ? this._hass.callService(DOMAIN, "set_override", { room, temperature: v })
          : this._hass.callService("number", "set_value", { value: v }, { entity_id: id });
        // refused (a setback above comfort): the entity keeps its value and its time, so _render would never drop it
        sent.catch(() => {
          if (this._pending[id] !== v) return; // stepped on since: the newer value is still to go out
          this._dropPending(id);
          this._render();
        });
      }
    }, 600);
  }

  _dropPending(id) {
    delete this._pending[id];
    delete this._pendingSeen[id];
    delete this._overrideRooms[id];
  }

  _onChange(ev) {
    const el = ev.target;
    if (!this._hass || el.dataset?.action !== "mode") return;
    this._hass.callService("select", "select_option", { option: el.value }, { entity_id: el.dataset.entity });
    el.blur(); // the choice is made: let the card follow the new mode
  }

  // the return goes out once, when the field is left: "change" fires after every part of the date typed
  _onLeave(ev) {
    const el = ev.target;
    if (this._hass && el.dataset?.action === "return" && el.value && el.value !== el.dataset.sent) {
      const before = el.dataset.sent;
      el.dataset.sent = el.value;
      const when = `${el.value.replace("T", " ")}:00`;
      // This field always carries a time of day. The entity reads midnight as "only the date was picked" (as Home
      // Assistant's own date field sends it) and makes it a provisional 23:59: a return at midnight is asked for as
      // the action, which takes it as it is.
      if (el.value.endsWith("T00:00")) {
        // refused (midnight of today is past): not on record as sent, so the same value can be set again, and the
        // field shows what is planned
        Promise.resolve(this._hass.callService("thriftherm", "set_away", { return_time: when })).catch(() => {
          if (el.dataset.sent === el.value) el.dataset.sent = before;
          this._signature = "";
          this._render();
        });
      }
      else this._hass.callService("datetime", "set_value", { datetime: when }, { entity_id: el.dataset.entity });
    }
    if (this._deferred) {
      this._deferred = false;
      this._signature = ""; // the rest is painted already, the field's block not
      setTimeout(() => this._render(), 0); // after the focus has moved on
    }
  }
}

// ------------------------------------------------------------------ visual editor: title, rooms shown, their order
class ThrifthermCardEditor extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._config = {};
    this.shadowRoot.addEventListener("click", (ev) => this._onClick(ev));
    this.shadowRoot.addEventListener("change", (ev) => this._onChange(ev));
  }

  setConfig(config) {
    this._config = { ...(config || {}) };
    this._render();
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    // as the card: one request at a time, after a failure again only after a while (review 2026-11-08)
    if (!this._texts && !this._loading && !(this._failedAt > Date.now() - RETRY_MS)) {
      this._loading = true;
      loadTexts(hass)
        .then((t) => { this._texts = t; this._failedAt = 0; })
        .catch(() => { this._failedAt = Date.now(); })
        .finally(() => { this._loading = false; this._render(); });
    }
    if (first) this._render();
  }

  _rooms() {
    return this._hass ? orderedRooms(discover(this._hass).rooms, this._config) : [];
  }

  // no wording yet; when it cannot be had, a line that says so instead of an empty editor
  _waiting() {
    if (this._texts) return false;
    if (this._hass && this._failedAt) {
      this.shadowRoot.innerHTML = `<style>${EDITOR_STYLE}</style><div class="field">${esc(NOT_LOADED[viewerLanguage(this._hass)])}</div>`;
    }
    return true;
  }

  _render() {
    if (!this._hass || this._waiting()) return;
    const t = (key) => this._texts.card[key] ?? key;
    const hidden = new Set(this._config.hidden_rooms || []);
    const rooms = this._rooms();
    const rows = rooms.map((r, i) => `<div class="row">
      <label><input type="checkbox" data-action="show" data-room="${esc(r.key)}"${hidden.has(r.key) ? "" : " checked"}> ${esc(r.name)}</label>
      <span class="spacer"></span>
      <button data-action="move" data-room="${esc(r.key)}" data-delta="-1" title="${esc(t("editor_up"))}" ${i === 0 ? "disabled" : ""}>${icon("up")}</button>
      <button data-action="move" data-room="${esc(r.key)}" data-delta="1" title="${esc(t("editor_down"))}" ${i === rooms.length - 1 ? "disabled" : ""}>${icon("down")}</button>
    </div>`).join("");
    this.shadowRoot.innerHTML = `<style>${EDITOR_STYLE}</style>
      ${this._titleField(t)}
      <div class="field"><span>${esc(t("editor_rooms"))}</span>${rows}</div>
      ${this._controlsField(t, "editor_controls")}`;
  }

  _titleField(t) {
    return `<label class="field"><span>${esc(t("editor_title"))}</span><input type="text" data-action="title" value="${esc(this._config.title || "")}"></label>`;
  }

  // what a tapped room (or the room card) shows: one checkbox per control
  _controlsField(t, labelKey) {
    const hidden = new Set(this._config.hidden_controls || []);
    const rows = CONTROLS.map((c) => `<div class="row">
      <label><input type="checkbox" data-action="control" data-control="${esc(c)}"${hidden.has(c) ? "" : " checked"}> ${esc(t(c))}</label>
    </div>`).join("");
    return `<div class="field"><span>${esc(t(labelKey))}</span>${rows}</div>`;
  }

  _emit(config) {
    this._config = config;
    this.dispatchEvent(new CustomEvent("config-changed", { detail: { config }, bubbles: true, composed: true }));
    this._render();
  }

  _onClick(ev) {
    const el = ev.target.closest("button[data-action=move]");
    if (!el) return;
    const keys = this._rooms().map((r) => r.key);
    const from = keys.indexOf(el.dataset.room);
    const to = from + Number(el.dataset.delta);
    if (from < 0 || to < 0 || to >= keys.length) return;
    [keys[from], keys[to]] = [keys[to], keys[from]];
    this._emit({ ...this._config, room_order: keys });
  }

  _onChange(ev) {
    const el = ev.target;
    if (el.dataset.action === "title") {
      const config = { ...this._config, title: el.value };
      if (!el.value) delete config.title;
      this._emit(config);
    } else if (el.dataset.action === "show") {
      const hidden = new Set(this._config.hidden_rooms || []);
      if (el.checked) hidden.delete(el.dataset.room); else hidden.add(el.dataset.room);
      const config = { ...this._config, hidden_rooms: [...hidden] };
      if (!hidden.size) delete config.hidden_rooms;
      this._emit(config);
    } else if (el.dataset.action === "control") {
      const hidden = new Set(this._config.hidden_controls || []);
      if (el.checked) hidden.delete(el.dataset.control); else hidden.add(el.dataset.control);
      const config = { ...this._config, hidden_controls: CONTROLS.filter((c) => hidden.has(c)) };
      if (!hidden.size) delete config.hidden_controls;
      this._emit(config);
    }
  }
}

const STYLE = `
  :host { display: block; }
  ha-card { overflow: hidden; }
  .card { padding: 12px 16px 16px; color: var(--primary-text-color); font-family: var(--paper-font-body1_-_font-family, inherit); }
  .title { font-size: 1.3rem; font-weight: 500; padding: 4px 0 8px; }
  .empty { color: var(--secondary-text-color); padding: 8px 0; }
  button { font: inherit; color: inherit; }
  .icon { width: 20px; height: 20px; flex: none; fill: currentColor; }
  .flame { color: var(--state-climate-heat-color, #ff8100); }
  .hp { color: var(--state-climate-heat_cool-color, var(--primary-color)); }
  .muted { color: var(--secondary-text-color); }
  .hand { color: var(--warning-color, #ffa600); }
  .window { color: var(--info-color, #039be5); }

  .source { display: flex; align-items: center; gap: 12px; width: 100%; padding: 8px 0; background: none; border: 0; text-align: start; cursor: pointer; }
  .source > .icon { width: 28px; height: 28px; }
  .source-text { display: flex; flex-direction: column; flex: 1; min-width: 0; }
  .headline { font-size: 1.15rem; font-weight: 500; }
  .sub { color: var(--secondary-text-color); font-size: 0.9rem; }
  .chevron { color: var(--secondary-text-color); transition: transform 0.2s; }
  .chevron.open { transform: rotate(180deg); }

  .compare { margin: 4px 0 8px; padding: 12px; border-radius: 12px; background: var(--secondary-background-color, rgba(127,127,127,0.08)); }
  .compare-title { font-weight: 500; margin-bottom: 8px; }
  .cols { display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 12px; }
  .col { display: flex; flex-direction: column; gap: 2px; font-size: 0.9rem; min-width: 0; }
  .col-head { display: flex; align-items: center; gap: 6px; font-weight: 500; font-size: 1rem; }
  .does { font-weight: 500; }
  .why, .fact { color: var(--secondary-text-color); }
  .lock { display: flex; gap: 4px; align-items: flex-start; color: var(--warning-color, #ffa600); }
  .lock .icon { width: 16px; height: 16px; margin-top: 2px; }
  .unit-lines { margin-top: 10px; font-size: 0.9rem; color: var(--secondary-text-color); }
  .compare-foot { margin-top: 10px; font-size: 0.85rem; color: var(--secondary-text-color); }

  .warnings { display: flex; flex-direction: column; gap: 6px; margin: 4px 0 8px; }
  .warn { --c: var(--warning-color, #ffa600); display: flex; align-items: center; flex-wrap: wrap; gap: 8px; padding: 8px 12px;
    border-radius: 10px; border-inline-start: 4px solid var(--c); background: color-mix(in srgb, var(--c) 14%, transparent); }
  .warn > .icon { color: var(--c); }
  .warn.error { --c: var(--error-color, #db4437); }
  .warn.info { --c: var(--info-color, #039be5); }
  .warn-text { flex: 1 1 180px; min-width: 0; }

  .rooms { border-top: 1px solid var(--divider-color); margin-top: 4px; }
  .room { border-bottom: 1px solid var(--divider-color); }
  .room.off .room-head { opacity: 0.55; }
  .room-head { display: grid; grid-template-columns: 1fr auto; grid-template-areas: "name temps" "reason reason" "bar bar";
    align-items: baseline; column-gap: 12px; width: 100%; padding: 10px 0; background: none; border: 0; text-align: start; cursor: pointer; }
  .room-name { grid-area: name; display: flex; align-items: center; gap: 6px; min-width: 0; }
  .name { font-weight: 500; font-size: 1.05rem; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .badges { display: inline-flex; gap: 2px; }
  .badges .icon { width: 18px; height: 18px; }
  .temps { grid-area: temps; white-space: nowrap; }
  .current { font-size: 1.6rem; font-weight: 400; }
  .target { color: var(--secondary-text-color); margin-inline-start: 6px; }
  .reason { grid-area: reason; color: var(--secondary-text-color); font-size: 0.9rem; }
  .bar { grid-area: bar; height: 4px; border-radius: 2px; margin-top: 6px; background: var(--divider-color); overflow: hidden; }
  .bar > div { height: 100%; background: var(--state-climate-heat-color, #ff8100); border-radius: 2px; }

  .detail { display: flex; flex-direction: column; gap: 10px; padding: 0 0 12px; }
  .room-info { color: var(--secondary-text-color); font-size: 0.9rem; }
  .stepper { display: flex; align-items: center; gap: 8px; }
  .step-label { flex: 1; }
  .step-value { min-width: 72px; text-align: center; font-weight: 500; }
  .round { width: 44px; height: 44px; border-radius: 50%; border: 1px solid var(--divider-color); background: none; cursor: pointer;
    display: inline-flex; align-items: center; justify-content: center; color: var(--primary-color); }
  .buttons { display: flex; flex-wrap: wrap; gap: 8px; }
  .btn { display: inline-flex; align-items: center; gap: 6px; padding: 6px 14px; border-radius: 18px; border: 1px solid var(--divider-color);
    background: var(--ha-card-background, var(--card-background-color, transparent)); color: var(--primary-color); cursor: pointer; font-size: 0.9rem; }
  .btn .icon { width: 18px; height: 18px; }

  .mode { display: flex; flex-direction: column; gap: 8px; padding-top: 12px; }
  .mode-row { display: flex; align-items: center; gap: 12px; }
  .mode-row > span { flex: 1; }
  .season-auto { display: block; color: var(--secondary-text-color); font-size: 0.9rem; }
  select, input { font: inherit; color: var(--primary-text-color); background: var(--ha-card-background, var(--card-background-color, transparent));
    border: 1px solid var(--divider-color); border-radius: 8px; padding: 6px 8px; max-width: 60%; }
  button:focus-visible, select:focus-visible, input:focus-visible { outline: 2px solid var(--primary-color); outline-offset: 2px; }
  .rooms.single { border: 0; margin: 0; }
  .rooms.single .room { border: 0; }
  .rooms.single .room-head { cursor: default; }
`;

const EDITOR_STYLE = `
  :host { display: block; color: var(--primary-text-color); }
  .field { display: flex; flex-direction: column; gap: 6px; margin-bottom: 16px; }
  .field > span { font-weight: 500; }
  select, input[type=text] { font: inherit; padding: 8px; border-radius: 6px; border: 1px solid var(--divider-color); color: inherit; background: transparent; }
  .row { display: flex; align-items: center; gap: 6px; padding: 4px 0; border-bottom: 1px solid var(--divider-color); }
  .spacer { flex: 1; }
  button { background: none; border: 0; cursor: pointer; color: var(--primary-color); padding: 4px; }
  button[disabled] { color: var(--disabled-text-color, #bdbdbd); cursor: default; }
  .icon { width: 20px; height: 20px; fill: currentColor; }
`;

// ------------------------------------------------------------------ one room, for a room's own page
class ThrifthermRoomCard extends ThrifthermCard {
  constructor() {
    super();
    this._single = true;
  }

  static getConfigElement() {
    return document.createElement("thriftherm-room-card-editor");
  }

  static getStubConfig(hass) {
    const first = hass ? orderedRooms(discover(hass).rooms, {})[0] : undefined;
    return first ? { room: first.key } : {};
  }

  getCardSize() {
    return 4;
  }

  getGridOptions() {
    return { columns: 6, min_columns: 4 };
  }

  _render() {
    if (this._config.room) this._open = new Set([this._config.room]); // always open: the room's controls are the point
    super._render();
  }

  _watchedSystem() {
    // the room row's badges: does the boiler or the heat pump heat it
    return [this._model.system.boiler_command, this._model.system.midea_command, ...this._model.units.map((u) => u.entity)].filter(Boolean);
  }

  _watchedRooms() {
    return this._model.rooms.filter((r) => r.key === this._config.room);
  }

  _paintAll() {
    if (!this._config.room) return `<div class="empty">${esc(this._t("room_choose"))}</div>`;
    const room = this._model.rooms.find((r) => r.key === this._config.room);
    if (!room) return `<div class="empty">${esc(this._t("room_not_found", { room: this._config.room }))}</div>`;
    const title = this._config.title ? `<div class="title">${esc(this._config.title)}</div>` : "";
    return `${title}<div class="rooms single">${this._safeRoom(room)}</div>`;
  }
}

class ThrifthermRoomCardEditor extends ThrifthermCardEditor {
  _render() {
    if (!this._hass || this._waiting()) return;
    const t = (key) => this._texts.card[key] ?? key;
    const rooms = this._rooms();
    const options = rooms.map((r) =>
      `<option value="${esc(r.key)}"${r.key === this._config.room ? " selected" : ""}>${esc(r.name)}</option>`).join("");
    // no room yet, or one that is gone: an empty choice first, so that picking any room is a change
    const known = rooms.some((r) => r.key === this._config.room);
    this.shadowRoot.innerHTML = `<style>${EDITOR_STYLE}</style>
      <label class="field"><span>${esc(t("editor_room"))}</span><select data-action="room">${known ? "" : "<option selected></option>"}${options}</select></label>
      ${this._titleField(t)}
      <div class="field"><div class="row"><label><input type="checkbox" data-action="header"${this._config.header === false ? "" : " checked"}> ${esc(t("editor_header"))}</label></div></div>
      ${this._controlsField(t, "editor_controls_room")}`;
  }

  _onChange(ev) {
    const el = ev.target;
    if (el.dataset.action === "room") this._emit({ ...this._config, room: el.value });
    else if (el.dataset.action === "header") {
      const config = { ...this._config, header: false };
      if (el.checked) delete config.header;
      this._emit(config);
    } else super._onChange(ev);
  }
}

if (!customElements.get("thriftherm-card")) customElements.define("thriftherm-card", ThrifthermCard);
if (!customElements.get("thriftherm-card-editor")) customElements.define("thriftherm-card-editor", ThrifthermCardEditor);
if (!customElements.get("thriftherm-room-card")) customElements.define("thriftherm-room-card", ThrifthermRoomCard);
if (!customElements.get("thriftherm-room-card-editor")) customElements.define("thriftherm-room-card-editor", ThrifthermRoomCardEditor);

window.customCards = window.customCards || [];
if (!window.customCards.some((c) => c.type === "thriftherm-room-card")) {
  window.customCards.push({
    type: "thriftherm-room-card",
    name: "Thriftherm room",
    description: "One room: temperature, target and reason, change it by hand, quick heat-up, drying, schedule. / Ein Raum: Temperatur, Soll und Grund, von Hand ändern, Schnell aufheizen, Trocknen, Zeitplan.",
    preview: true,
    documentationURL: "https://github.com/alpha-uniform/thriftherm",
  });
}
if (!window.customCards.some((c) => c.type === "thriftherm-card")) {
  window.customCards.push({
    type: "thriftherm-card",
    name: "Thriftherm",
    description: "Heating at a glance: heat source, rooms, operating mode. / Heizung auf einen Blick: Wärmequelle, Räume, Betriebsmodus.",
    preview: true,
    documentationURL: "https://github.com/alpha-uniform/thriftherm",
  });
}
