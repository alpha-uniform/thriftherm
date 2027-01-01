"""User-facing wording in German and English.

Home Assistant translates entity names, states and dialogs from the JSON files
in `translations/`. Two things it cannot translate on its own are composed
here: the decision reason, which is built from live values, and the labels for
codes that appear in attributes (the JSON files are generated from this module
by `scripts/build_translations.py` and kept in sync by a test).

Rule: a German Home Assistant gets German, every other language English.
No Home Assistant imports.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from .models import Reason

LANGUAGES = ("en", "de")


def language_for(ha_language: str | None) -> str:
    return "de" if (ha_language or "").lower().startswith("de") else "en"


# ---------------------------------------------------------------- code labels
# Every code the engines put into an attribute or a reason, with its wording.
LABELS: dict[str, dict[str, str]] = {
    "en": {
        # cooling (docs/PHASE12_COOLING.md)
        "cooling_season": "Cooling season: heating frost protection only",
        "cooling": "Air conditioner cooling",
        "cool_lift": "Room too warm: air conditioner turned up",
        "cool_too_warm_quiet": "Room too warm, quiet chosen",
        "rooms_cool_compressor_rests": "Rooms cool enough, compressor resting",
        "season_switch_pause": "Pause between heating and cooling",
        "season_ended": "Season changed: run ended",
        "cool_window_open_unit_room": "Window open where the unit stands",
        "cool_floor_reached": "A room is at the cooling floor",
        "cool_no_room": "No room wants cooling",
        "cool_schedule_comfort": "Cooling schedule: comfort",
        "cool_schedule_outside": "Cooling schedule: outside",
        "cool_away": "Away: away cooling",
        "cool_precool": "Pre-cooling",
        "cool_override": "Cooling target by hand",
        "cool_cheap_power": "Power is cheap: cooling deeper",
        "season_rooms_warm_up": "Rooms warm up without heating or cooling",
        "season_rooms_cool_down": "Rooms cool down without heating or cooling",
        "season_outdoor_mean": "Outdoor daily mean (too few rooms tell)",
        "season_frost": "Frost in a room: back to heating",
        "season_no_evidence": "Not enough to go by: the season stays",
        "cool_off": "Not cooled (operating mode, or switched off for this room)",
        "heating_by_hand_in_cooling": "Heated at the thermostat: room not cooled",
        "manual_mode_dry": "Dry mode by hand",
        "frost_in_cooling_season": "Room reports frost in the cooling season",
        # control modes
        "off": "Off", "shadow": "Observe only", "active": "Active",
        # where a target temperature comes from
        "override": "Manual override", "mode_off_frost_protection": "Off (frost protection only)",
        "mode_away": "Away", "away_preheat": "Pre-heating for your return", "away_humidity_guard": "Away, raised against damp",
        "schedule_comfort": "Schedule: comfort", "schedule_setback": "Schedule: setback", "schedule_preheat": "Pre-heating for the schedule",
        "bathroom_drying": "Drying the bathroom",
        "joined_boiler_run": "Heating along while the boiler runs",
        "joined_preheat": "Pre-heating early while the boiler runs",
        "joined_setback": "Heating along up to its setback while the boiler runs",
        "heat_pump_cooling": "Heat pump cooling: radiator at setback",
        # whether a room calls the boiler
        "calling": "Calls for heat", "idle": "Warm enough", "stalled": "Close to target, barely rising: counts as reached",
        "comfort_ending": "Comfort ends soon: no new heat", "not_allowed": "Heating not allowed",
        "thermostat_idle": "The thermostat does not heat: no boiler call",
        # drying mode
        "drying_active": "Drying", "drying_started_humidity_load": "Started: humidity after a shower",
        "drying_waiting_for_the_shower_to_end": "Waiting: the humidity is still rising (shower running)",
        "drying_ended_humidity_normal": "Ended: humidity back to normal", "drying_ended_timeout": "Ended: time limit",
        "drying_waiting_for_open_window": "Waiting: open the window, the moisture needs a way out", "drying_waiting_for_the_heat_pump": "Waiting: heat pump not available",
        # boiler
        "room_demand": "Rooms need heat", "no_room_needs_boiler": "No room needs the boiler", "frost_protection": "Frost protection",
        "summer_mode": "Off (frost protection only)",
        "safety_fallback": "Safety fallback", "boiler_data_unavailable": "Boiler data unavailable",
        "waiting_for_room_data": "Waiting for room data",
        "hands_off": "No setpoint sent", "control_off": "Control off", "not_configured": "Not configured",
        "min_state_time": "Minimum time in state", "ramp_limit": "Rising slowly (ramp limit)",
        "lockout_hold": "Boiler in its lockout: the rise waits",
        "spread_small": "Flow/return spread small", "spread_large": "Flow/return spread large",
        "short_cycling": "Boiler cycles",
        "short_cycling_at_flow_min": "Boiler cycles, but the flow is already at its minimum",
        "rooms_lagging_at_flow_min": (
            "A room does not get there, but the flow stands at its minimum: raise the minimum if this lasts"
        ),
        "boiler_limit": (
            "The boiler cycles on its least power far below the flow sent: more is sent, the heating curve is not lifted"
        ),
        "correction_limit": "Heating curve correction at its limit (level or slope, ±10 degrees each)",
        "flow_no_help": (
            "More flow did not help this room (radiator, valve or short burner runs): step taken back, none for a day"
        ),
        "flow_less_trial": "More flow did not help this room: trying less",
        "flow_less_hurt": "Less flow left this room worse off: step taken back, none down for a day",
        "brisk_calls": "Rooms got to their targets briskly: the heating curve comes down a step",
        "probe": "The room held its target for a day: trying a little less flow",
        "probe_hold_slope": "Where the room still held in two weathers sets the slope of its heating curve",
        "balancing_run": "Balancing run",
        "rooms_lagging_at_flow_max": "A room does not get there although the flow stands at its maximum: its radiator is too small for it, or something holds it back",
        "rooms_slow": "Rooms heating up slowly",
        "rooms_lagging": "Boiler cycles and a room does not reach its target",
        "blocked_few_rooms": "No: too few rooms call for heat",
        "single": "One room", "few": "A few rooms", "majority": "Most rooms", "rooms_satisfied": "Rooms warm without demand",
        "learning": "Learning", "refining": "Refining", "paused": "Waiting for a heating run",
        # heat pump
        "cheaper_than_gas": "Cheaper than central heating", "gas_cheaper": "Central heating cheaper", "learning_run": "Learning run",
        "quick_heat_up": "Quick heat-up", "mode_midea_only": "Mode: heat pump only",
        "frost_reserve": "Frost protection: central heating not enough", "mode_boiler_only": "Mode: boiler only",
        "manual_takeover": "Changed by hand", "midea_unavailable": "Heat pump unavailable", "target_reached": "Target reached",
        "rooms_warm_compressor_rests": "Rooms warm: the compressor rests",
        "off_long_pause": "Long pause: off instead of resting",
        "cannot_heat": "Cannot heat",
        "holding_at_minimum": "Held at its least power: setpoint a degree below its own reading",
        "resumed_at_minimum": "A room at its target: heats again at its least power",
        "relatched_unit_stopped": "The unit stopped by itself while a room is short: setpoint set anew",
        "woken_unit_stands": "The unit stands on while a room is short: setpoint set where it starts",
        "boiler_fault_hold": "Boiler fault: no new release for now",
        "relatched_reading_fell": "Its own reading fell: setpoint lower, back to its least power",
        "relatched_reading_rose": "Its own reading rose towards where it stops itself: setpoint higher, so it does not stop itself",
        "rest_not_reached": "The lowest setpoint does not stop the compressor: switched off",
        "boiler_adds_peak": "A room lags: the boiler adds the rest, the heat pump stays at its least power",
        "heat_pump_only_lift": "A room lags and no boiler can help: setpoint half a degree higher",
        "pushed_for_the_room": "The room is short of its target or past it: the setpoint follows",
        "no_demand": "No demand", "blocked": "Blocked", "intake_temperature_unknown": "Intake temperature unknown",
        "comfort_time_over": "No served room is to be heated (away, off or window open)",
        "outdoor_temperature_unknown": "Outdoor temperature unknown", "outdoor_too_cold": "Too cold outside",
        "min_run_time": "Minimum run time",
        "room_data": "Room sensors",
        "room_data_missing": "No served room reports a temperature: the heat pump rests or is switched off",
        "not_carried_out": "The unit did not carry the command out, sent again",
        "unit_settling": "Waiting for the unit to follow",
        "fan_run_on": "Fan runs on before switching off", "min_off_time": "Minimum off time", "rate_limit": "Waiting between commands",
        "none": "None", "start": "Start", "stop": "Stop", "adjust": "Adjust",
        "unavailable": "Unavailable", "cooling_user": "Cooling (user)", "fan_only": "Fan only", "auto": "Auto",
        "heating_idle": "Heating idle", "heating_warming_up": "Heating warming up", "heating_stable": "Heating", "defrosting": "Defrosting",
        # COP basis and power source
        "measured": "Measured", "learned": "Learned", "legacy": "Old table",
        "prior": "Starting curve", "prior_calibrated": "Starting curve (calibrated)",
        "profile": "Measured on the same model",
        "plug": "Smart plug", "midea_internal": "Heat pump's own value", "nominal_circulation_estimate": "Estimate from nominal circulation (±30 %)",
        "last_known": "Last known value (held up to 6 h)",
        "gas_meter": "Gas meter, by what the boiler was doing", "boiler_counters": "The boiler's own counters (estimate)",
        # icing
        "persistent": "Icing", "cycle": "Defrost cycle", "frequent_defrost_cycles": "Frequent defrost cycles",
        "icing_lockout_active": "Icing lockout active", "outdoor_coil_iced": "Outdoor coil iced",
        "sustained_inefficiency": "Heat too expensive (COP below break-even)",
        # thermostats
        "in_sync": "In sync", "waiting_for_thermostat": "Waiting for the thermostat",
        "person": "Somebody in Home Assistant", "automation": "An automation or a script", "device": "At the device",
        "action": "A Thriftherm action",
        "thermostat_own_rule": "The thermostat applies a rule of its own", "no_thermostat": "No thermostat",
        "thermostat_off": "Thermostat off", "thermostat_unavailable": "Thermostat unavailable",
        "window_open_frost": "Window open: valve at the frost limit",
        "window_open_off": "Window open: valve off",
        "valve_exercise": "Valve being moved so it does not stick",
        # COP gates
        "airflow_curve_not_calibrated": "airflow not calibrated", "warming_up": "warming up", "electrical_power_missing": "no power reading",
        "electrical_power_below_minimum": "power too low", "delta_t_below_minimum": "temperature rise too small",
        "outlet_temp_not_settled": "outlet not settled", "outlet_temp_silent": "outlet silent since the start", "fan_rpm_outside_curve": "fan speed outside the curve",
        "outlet_temp_invalid:stale": "outlet sensor silent too long",
        "intake_temp_invalid:stale": "intake sensor silent too long",
        "raw_cop_out_of_range": "COP implausible", "exceeds_carnot_limit": "above the physical limit",
        "setpoint_recently_changed": "setpoint changed recently", "boiler_control_not_active": "boiler control not active",
        "hot_water_recent": "hot water recently", "no_heating_run": "boiler not heating right now",
        "rooms_heating_up": "a room heats up on an extra",
    },
    "de": {
        "off": "Aus", "shadow": "Nur beobachten", "active": "Aktiv",
        # cooling (docs/PHASE12_COOLING.md)
        "cooling_season": "Kühlzeit: Heizung nur Frostschutz",
        "cooling": "Klimagerät kühlt",
        "cool_lift": "Raum zu warm: Klimagerät dreht höher",
        "cool_too_warm_quiet": "Raum zu warm, leise gewählt",
        "rooms_cool_compressor_rests": "Räume kühl genug, Verdichter ruht",
        "season_switch_pause": "Umschaltpause Heizen/Kühlen",
        "season_ended": "Jahreszeit gewechselt: Lauf beendet",
        "cool_window_open_unit_room": "Fenster im Aufstellraum offen",
        "cool_floor_reached": "Ein Raum ist an der Kühl-Untergrenze",
        "cool_no_room": "Kein Raum will Kühle",
        "cool_schedule_comfort": "Kühlplan: Komfort",
        "cool_schedule_outside": "Kühlplan: außerhalb",
        "cool_away": "Abwesend: Kühlen abwesend",
        "cool_precool": "Vorkühlen",
        "cool_override": "Kühlziel von Hand",
        "cool_cheap_power": "Strom ist günstig: tiefer gekühlt",
        "season_rooms_warm_up": "Räume erwärmen sich ohne Betrieb",
        "season_rooms_cool_down": "Räume kühlen ohne Betrieb ab",
        "season_outdoor_mean": "Tagesmittel draußen (zu wenige Räume zeigen etwas)",
        "season_frost": "Frost in einem Raum: zurück ins Heizen",
        "season_no_evidence": "Zu wenig Anhaltspunkte: Jahreszeit bleibt",
        "cool_off": "Wird nicht gekühlt (Betriebsmodus, oder für diesen Raum aus)",
        "heating_by_hand_in_cooling": "Am Thermostat geheizt: Raum wird nicht gekühlt",
        "manual_mode_dry": "Entfeuchten von Hand",
        "frost_in_cooling_season": "Raum meldet Frost in der Kühlzeit",
        "override": "Übersteuerung von Hand", "mode_off_frost_protection": "Aus (nur Frostschutz)",
        "mode_away": "Abwesend", "away_preheat": "Vorheizen zur Rückkehr", "away_humidity_guard": "Abwesend, gegen Feuchte angehoben",
        "schedule_comfort": "Zeitplan: Komfort", "schedule_setback": "Zeitplan: Absenkung", "schedule_preheat": "Vorheizen für den Zeitplan",
        "bathroom_drying": "Bad trocknen",
        "joined_boiler_run": "Heizt mit, solange die Therme läuft",
        "joined_preheat": "Heizt früher vor, solange die Therme läuft",
        "joined_setback": "Heizt bis zur Absenkung mit, solange die Therme läuft",
        "heat_pump_cooling": "Wärmepumpe kühlt: Heizkörper auf Absenkung",
        "calling": "Fordert Wärme an", "idle": "Warm genug",
        "stalled": "Knapp unter Soll, steigt kaum: gilt als erreicht",
        "comfort_ending": "Komfortzeit endet bald: keine neue Wärme", "not_allowed": "Heizen nicht erlaubt",
        "thermostat_idle": "Thermostat heizt nicht: kein Ruf an die Therme",
        "drying_active": "Trocknet", "drying_started_humidity_load": "Gestartet: Feuchte nach dem Duschen",
        "drying_waiting_for_the_shower_to_end": "Wartet: die Feuchte steigt noch (es wird geduscht)",
        "drying_ended_humidity_normal": "Beendet: Feuchte wieder normal", "drying_ended_timeout": "Beendet: Zeitlimit",
        "drying_waiting_for_open_window": "Wartet: Fenster öffnen, die Feuchte braucht einen Weg nach draußen", "drying_waiting_for_the_heat_pump": "Wartet: Wärmepumpe nicht verfügbar",
        "room_demand": "Räume brauchen Wärme", "no_room_needs_boiler": "Kein Raum braucht die Therme", "frost_protection": "Frostschutz",
        "summer_mode": "Aus (nur Frostschutz)",
        "safety_fallback": "Sicherheits-Fallback", "boiler_data_unavailable": "Thermendaten fehlen",
        "waiting_for_room_data": "Warte auf Raumdaten",
        "hands_off": "Keine Vorgabe", "control_off": "Steuerung aus", "not_configured": "Nicht eingerichtet",
        "min_state_time": "Mindestzeit im Zustand", "ramp_limit": "Steigt langsam (Anstiegsbegrenzung)",
        "lockout_hold": "Therme in Sperrzeit: Anstieg wartet",
        "spread_small": "Spreizung klein", "spread_large": "Spreizung groß",
        "short_cycling": "Therme taktet",
        "short_cycling_at_flow_min": "Therme taktet, der Vorlauf steht aber schon am Minimum",
        "rooms_lagging_at_flow_min": "Ein Raum kommt nicht hin, der Vorlauf steht aber am Minimum: bei Dauer das Minimum anheben",
        "boiler_limit": (
            "Die Therme taktet auf kleinster Leistung weit unter dem gesendeten Vorlauf: Es wird mehr geschickt, "
            "die Heizkurve nicht angehoben"
        ),
        "correction_limit": "Heizkurven-Korrektur an ihrer Grenze (Höhe oder Steigung, je ±10 Grad)",
        "flow_no_help": (
            "Mehr Vorlauf hat diesem Raum nicht geholfen (Heizkörper, Ventil oder kurze Brennerläufe): "
            "Schritt zurückgenommen, einen Tag lang kein weiterer"
        ),
        "flow_less_trial": "Mehr Vorlauf hat diesem Raum nicht geholfen: Versuch mit weniger",
        "flow_less_hurt": "Weniger Vorlauf hat diesem Raum geschadet: Schritt zurückgenommen, einen Tag lang keiner nach unten",
        "brisk_calls": "Räume kamen zügig ans Ziel: die Heizkurve geht einen Schritt herunter",
        "probe": "Der Raum hat sein Ziel einen Tag lang gehalten: etwas weniger Vorlauf wird versucht",
        "probe_hold_slope": "Wo der Raum bei zwei Wetterlagen gerade noch hielt, bestimmt die Steigung seiner Heizkurve",
        "balancing_run": "Abgleich-Lauf",
        "rooms_lagging_at_flow_max": "Ein Raum kommt nicht hin, obwohl der Vorlauf am Höchstwert steht: sein Heizkörper ist zu klein oder etwas bremst ihn",
        "rooms_slow": "Räume heizen langsam auf",
        "rooms_lagging": "Therme taktet und ein Raum erreicht sein Soll nicht",
        "blocked_few_rooms": "Nein: zu wenige Räume fordern Wärme an",
        "single": "Ein Raum", "few": "Wenige Räume", "majority": "Die meisten Räume", "rooms_satisfied": "Räume warm ohne Bedarf",
        "learning": "Einlernen", "refining": "Verfeinern", "paused": "Wartet auf Heizlauf",
        "cheaper_than_gas": "Günstiger als die Heizung", "gas_cheaper": "Heizung günstiger", "learning_run": "Lernlauf",
        "quick_heat_up": "Schnell aufheizen", "mode_midea_only": "Modus: nur Wärmepumpe",
        "frost_reserve": "Frostschutz: Zentralheizung reicht nicht", "mode_boiler_only": "Modus: nur Therme",
        "manual_takeover": "Von Hand geändert", "midea_unavailable": "Wärmepumpe nicht verfügbar", "target_reached": "Ziel erreicht",
        "rooms_warm_compressor_rests": "Räume warm: Verdichter ruht",
        "off_long_pause": "Lange Pause: aus statt ruhen",
        "cannot_heat": "Kann nicht heizen",
        "holding_at_minimum": "Kleinste Leistung: Sollwert ein Grad unter der eigenen Messung",
        "resumed_at_minimum": "Ein Raum ist am Soll: heizt wieder mit kleinster Leistung",
        "relatched_unit_stopped": "Gerät hat selbst abgeschaltet, ein Raum ist zu kühl: Sollwert neu gesetzt",
        "woken_unit_stands": "Gerät steht weiter, ein Raum ist zu kühl: Sollwert dorthin, wo es anläuft",
        "boiler_fault_hold": "Störung der Therme: vorerst keine neue Freigabe",
        "relatched_reading_fell": "Eigene Messung gefallen: Sollwert tiefer, zurück zur kleinsten Leistung",
        "relatched_reading_rose": "Eigene Messung nah an der Selbstabschaltung: Sollwert höher, damit es nicht selbst abschaltet",
        "rest_not_reached": "Kleinster Sollwert stoppt den Verdichter nicht: ausgeschaltet",
        "boiler_adds_peak": "Ein Raum kommt nicht hinterher: die Therme hilft, die Wärmepumpe bleibt bei kleinster Leistung",
        "heat_pump_only_lift": "Ein Raum kommt nicht hinterher, keine Therme hilft: Sollwert ein halbes Grad höher",
        "pushed_for_the_room": "Der Raum liegt unter oder über seinem Soll: der Sollwert folgt",
        "no_demand": "Kein Bedarf", "blocked": "Gesperrt", "intake_temperature_unknown": "Ansaugtemperatur unbekannt",
        "comfort_time_over": "Kein versorgter Raum soll geheizt werden (abwesend, aus oder Fenster offen)",
        "outdoor_temperature_unknown": "Außentemperatur unbekannt", "outdoor_too_cold": "Draußen zu kalt",
        "min_run_time": "Mindestlaufzeit",
        "room_data": "Raumsensoren",
        "room_data_missing": "Kein versorgter Raum meldet eine Temperatur: die Wärmepumpe ruht oder wird ausgeschaltet",
        "not_carried_out": "Gerät hat den Befehl nicht ausgeführt, wird wiederholt",
        "unit_settling": "Wartet, bis das Gerät folgt",
        "fan_run_on": "Lüfter läuft vor dem Ausschalten nach", "min_off_time": "Mindeststillstand", "rate_limit": "Wartezeit zwischen Befehlen",
        "none": "Keine", "start": "Start", "stop": "Stopp", "adjust": "Anpassen",
        "unavailable": "Nicht verfügbar", "cooling_user": "Kühlen (Nutzer)", "fan_only": "Nur Lüfter", "auto": "Auto",
        "heating_idle": "Heizen bereit", "heating_warming_up": "Heizen (Warmlauf)", "heating_stable": "Heizen", "defrosting": "Abtauen",
        "measured": "Gemessen", "learned": "Gelernt", "legacy": "Alte Tabelle", "prior": "Startkurve", "prior_calibrated": "Startkurve (kalibriert)",
        "profile": "Gemessen am gleichen Modell",
        "plug": "Zwischenstecker", "midea_internal": "Eigener Wert der Wärmepumpe", "nominal_circulation_estimate": "Schätzung aus Nenn-Umlaufmenge (±30 %)",
        "last_known": "Letzter bekannter Wert (bis 6 h gehalten)",
        "gas_meter": "Gaszähler, nach dem Betrieb der Therme", "boiler_counters": "Eigene Zähler der Therme (Schätzung)",
        "persistent": "Vereisung", "cycle": "Abtauzyklus", "frequent_defrost_cycles": "Häufige Abtauzyklen",
        "icing_lockout_active": "Vereisungssperre aktiv", "outdoor_coil_iced": "Außenregister vereist",
        "sustained_inefficiency": "Wärme zu teuer (COP unter Break-even)",
        "in_sync": "Stimmt überein", "waiting_for_thermostat": "Wartet auf das Thermostat",
        "person": "Jemand in Home Assistant", "automation": "Eine Automation oder ein Skript", "device": "Am Gerät",
        "action": "Eine Aktion von Thriftherm",
        "thermostat_own_rule": "Das Thermostat wendet eine eigene Regel an", "no_thermostat": "Kein Thermostat",
        "thermostat_off": "Thermostat aus", "thermostat_unavailable": "Thermostat nicht verfügbar",
        "window_open_frost": "Fenster offen: Ventil auf Frostgrenze",
        "window_open_off": "Fenster offen: Ventil aus",
        "valve_exercise": "Ventil wird bewegt, damit es nicht festsitzt",
        "airflow_curve_not_calibrated": "Luftmenge nicht kalibriert", "warming_up": "Warmlauf", "electrical_power_missing": "keine Leistungsmessung",
        "electrical_power_below_minimum": "Leistung zu gering", "delta_t_below_minimum": "Temperaturhub zu klein",
        "outlet_temp_not_settled": "Ausblas nicht eingeschwungen", "outlet_temp_silent": "Ausblas seit dem Start ohne Meldung", "fan_rpm_outside_curve": "Lüfterdrehzahl außerhalb der Kennlinie",
        "outlet_temp_invalid:stale": "Ausblasfühler zu lange still",
        "intake_temp_invalid:stale": "Ansaugfühler zu lange still",
        "raw_cop_out_of_range": "COP unplausibel", "exceeds_carnot_limit": "über der physikalischen Grenze",
        "setpoint_recently_changed": "Sollwert kürzlich geändert", "boiler_control_not_active": "Thermensteuerung nicht aktiv",
        "hot_water_recent": "Warmwasser kürzlich", "no_heating_run": "Therme heizt gerade nicht",
        "rooms_heating_up": "ein Raum heizt mit Zuschlag auf",
    },
}

# the code families shown for each attribute that carries a code
CONTROL_MODES = ("off", "shadow", "active")
LEARNING_PHASES = ("learning", "refining", "paused")
ACTIONS = ("none", "start", "stop", "adjust")
DEFROST_KINDS = ("none", "persistent", "cycle")
COP_BASES = ("measured", "learned", "legacy", "prior", "prior_calibrated", "profile")
POWER_SOURCES = ("plug", "midea_internal")
OUTDOOR_SOURCES = ("last_known",)  # otherwise the entity the value comes from
CALL_STATES = ("calling", "idle", "stalled", "comfort_ending", "not_allowed", "thermostat_idle")
LOAD_CLASSES = ("single", "few", "majority")
CHANGED_BY = ("person", "automation", "device", "action")  # who changed something by hand (engines/hand.py)
SPREAD_RULES = ("active", "blocked_few_rooms")
GAS_SPLIT_SOURCES = ("gas_meter", "boiler_counters")  # engines/gas_split.py
_NOT_REASONS = (
    CONTROL_MODES + ACTIONS + COP_BASES + POWER_SOURCES + OUTDOOR_SOURCES + CALL_STATES + LOAD_CLASSES + SPREAD_RULES
    + CHANGED_BY + GAS_SPLIT_SOURCES
    + ("persistent", "cycle")
)
# A gate past its limit (`outlet_temp_invalid:stale`) has a label for the wording but is no state of an attribute: a
# colon in a translation key fails hassfest.
REASON_CODES = tuple(k for k in LABELS["en"] if k not in _NOT_REASONS and ":" not in k)


def label(code: str | None, lang: str) -> str:
    if code is None:
        return "–"
    return LABELS[lang].get(code) or code.replace("_", " ")


# The gates of a COP that have no label of their own. Not in LABELS: they are no states of an attribute either, and the
# part after a colon (`insufficient_samples:3/12`) only says more about the same thing.
_GATE_LABELS = {
    "en": {
        "not_heating": "not heating right now", "insufficient_samples": "too few readings yet",
        "defrost_cycle": "probably defrosting", "defrost_persistent": "probably icing", "lift": "running above its least power",
        "intake_temp_invalid": "no valid reading from the intake sensor", "intake_rh_invalid": "no valid intake humidity",
        "outlet_temp_invalid": "no valid reading from the outlet sensor",
    },
    "de": {
        "not_heating": "heizt gerade nicht", "insufficient_samples": "noch zu wenige Messwerte",
        "defrost_cycle": "Abtauen vermutet", "defrost_persistent": "Vereisung vermutet", "lift": "läuft über der kleinsten Leistung",
        "intake_temp_invalid": "Ansaugfühler ohne gültigen Wert", "intake_rh_invalid": "Ansaugfeuchte ohne gültigen Wert",
        "outlet_temp_invalid": "Ausblasfühler ohne gültigen Wert",
    },
}


def gate_label(code: str, lang: str) -> str:
    return LABELS[lang].get(code) or _GATE_LABELS[lang].get(code.partition(":")[0]) or label(code, lang)


# ---------------------------------------------------------------- decision reasons
TEMPLATES: dict[str, dict[str, str]] = {
    "en": {
        "heat_pump_blocked": "heat pump blocked: {reason}",
        "safety_fallback": "safety fallback: room temperatures unavailable",
        "frost_protection": "frost protection active: {rooms}",
        "heat_pump_unavailable": "heat pump not ready to heat ({state})",
        "heat_pump_outdoor_too_cold": "heat pump blocked: outdoor {outdoor_c} °C below {limit_c} °C",
        "hot_water_priority": "boiler is making hot water (it keeps priority)",
        "mode_off": "off: frost protection only",
        "mode_boiler_only": "mode boiler only",
        "mode_heat_pump_only": "mode heat pump only",
        "cop_above_break_even": "{cop_label} {cop} > break-even {break_even}",
        "heat_pump_cheaper": "heat pump heat {heat_pump_eur} €/kWh vs central heating {central_eur} €/kWh{saving}",
        "cop_below_break_even": "{cop_label} {cop} < break-even {break_even}: central heating cheaper",
        "cop_unknown": "COP unknown ({gates}): central heating for now",
        "heat_pump_rooms_blocked": "heat pump rooms need heat but the heat pump is blocked",
        "room_below_target": "{room} {temp_c} °C, target {target_c} °C",
        "room_window_open": "{room}: window open, heating paused",
        "mode_away": "away: reduced targets",
        "boiler_data_unavailable": "boiler data unavailable (ebusd), boiler state unknown",
        "no_demand": "no room needs heat",
        "heat_pump_runs_through": "heat pump runs through, setpoint {target_c} °C",
        "heat_pump_gas_cheaper": "central heating cheaper, the heat pump pauses",
        "heat_pump_plan_only": "heat pump only plans, the boiler heats",
        "off_long_pause": "Long pause: off instead of resting (about {hours} h)",
        "heat_pump_cannot_heat": "the air conditioner cannot heat",
    },
    "de": {
        "heat_pump_blocked": "Wärmepumpe gesperrt: {reason}",
        "safety_fallback": "Sicherheits-Fallback: keine Raumtemperaturen",
        "frost_protection": "Frostschutz aktiv: {rooms}",
        "heat_pump_unavailable": "Wärmepumpe nicht heizbereit ({state})",
        "heat_pump_outdoor_too_cold": "Wärmepumpe gesperrt: außen {outdoor_c} °C unter {limit_c} °C",
        "hot_water_priority": "Therme bereitet Warmwasser (hat Vorrang)",
        "mode_off": "Aus: nur Frostschutz",
        "mode_boiler_only": "Modus nur Therme",
        "mode_heat_pump_only": "Modus nur Wärmepumpe",
        "cop_above_break_even": "{cop_label} {cop} > Break-even {break_even}",
        "heat_pump_cheaper": "Wärme aus der Wärmepumpe {heat_pump_eur} €/kWh statt Heizung {central_eur} €/kWh{saving}",
        "cop_below_break_even": "{cop_label} {cop} < Break-even {break_even}: Heizung günstiger",
        "cop_unknown": "COP unbekannt ({gates}): vorerst Heizung",
        "heat_pump_rooms_blocked": "Wärmepumpen-Räume brauchen Wärme, Wärmepumpe gesperrt",
        "room_below_target": "{room} {temp_c} °C, Soll {target_c} °C",
        "room_window_open": "{room}: Fenster offen, Heizen pausiert",
        "mode_away": "Abwesend: abgesenkte Sollwerte",
        "boiler_data_unavailable": "Thermendaten fehlen (ebusd), Zustand der Therme unbekannt",
        "no_demand": "Kein Raum braucht Wärme",
        "heat_pump_runs_through": "Wärmepumpe läuft durch, Sollwert {target_c} °C",
        "heat_pump_gas_cheaper": "Heizung günstiger, die Wärmepumpe pausiert",
        "heat_pump_plan_only": "Wärmepumpe plant nur, es heizt die Therme",
        "off_long_pause": "Lange Pause: aus statt ruhen (etwa {hours} h)",
        "heat_pump_cannot_heat": "Klimagerät kann nicht heizen",
    },
}
_COP_LABEL = {
    "en": {"measured": "COP", "learned": "expected COP (learned)", "legacy": "expected COP (old table)", "profile": "expected COP (measured on the same model)"},
    "de": {"measured": "COP", "learned": "erwarteter COP (gelernt)", "legacy": "erwarteter COP (alte Tabelle)", "profile": "erwarteter COP (gemessen am gleichen Modell)"},
}
_COP_LABEL_PRIOR = {"en": "expected COP (starting curve)", "de": "erwarteter COP (Startkurve)"}
# As fine as they mean something: in the second and third decimal the COP and the €/kWh moved every
# minute, and the decision reason changed 1941 times in 7 days with 1297 texts (2026-11-08).
_DIGITS = {"cop": 1, "break_even": 1, "heat_pump_eur": 2, "central_eur": 2, "hours": 0}
STATE_MAX = 255  # what Home Assistant keeps of a state


def _number(value: Any, digits: int, lang: str) -> str:
    if value is None:
        return "–"
    text = f"{float(value):.{digits}f}"
    return text.replace(".", ",") if lang == "de" else text


def render_reason(item: Reason, lang: str, room_names: Mapping[str, str]) -> str:
    lang = lang if lang in LANGUAGES else "en"
    template = TEMPLATES[lang].get(item.code)
    if template is None:
        return item.code.replace("_", " ")
    values: dict[str, str] = {}
    digits = dict(_DIGITS)
    params = dict(item.params)
    cop, break_even = params.get("cop"), params.get("break_even")
    if isinstance(cop, (int, float)) and isinstance(break_even, (int, float)):
        # "3,0 > Break-even 3,0" near break-even (second review 2026-11-08): as many decimals as tell them apart
        while digits["cop"] < 3 and _number(cop, digits["cop"], lang) == _number(break_even, digits["cop"], lang):
            digits["cop"] = digits["break_even"] = digits["cop"] + 1
    for key, value in item.params:
        if key == "room":
            values[key] = room_names.get(value, value)
        elif key == "rooms":
            values[key] = ", ".join(room_names.get(r, r) for r in value)
        elif key == "gates":
            values[key] = ", ".join(gate_label(g, lang) for g in value)
        elif key in ("reason", "state"):
            values[key] = label(value, lang)
        elif key == "basis":
            values["cop_label"] = _COP_LABEL[lang].get(value, _COP_LABEL_PRIOR[lang])
        elif key == "saving_pct":
            values["saving"] = "" if value is None else f" ({float(value):+.0f} %)"
        elif key == "unit":  # the heat pump unit a reason is about, with several (advisor.merge)
            values[key] = str(value)
        else:
            values[key] = _number(value, digits.get(key, 1), lang)
    try:
        text = template.format(**values)
    except (KeyError, ValueError):
        return item.code.replace("_", " ")
    unit = values.get("unit")
    # with several heat pumps a reason about one of them says which, unless its own text names it already
    return text if unit is None or "{unit}" in template else f"{unit}: {text}"


def render_reasons(reasons: Iterable[Reason], ha_language: str | None, room_names: Mapping[str, str]) -> list[str]:
    lang = language_for(ha_language)
    return [render_reason(r, lang, room_names) for r in reasons]


def fit_state(parts: list[str], limit: int = STATE_MAX) -> str:
    """The reasons as one state of at most `limit` characters: as many whole ones as fit, then " | …".

    Cut at 252 characters, the last reason ended in the middle of a word; the attribute holds them all.
    """
    text = " | ".join(parts)
    if len(text) <= limit:
        return text or "no data"
    more = " | …"
    kept: list[str] = []
    for part in parts:
        if len(" | ".join([*kept, part])) + len(more) > limit:
            break
        kept.append(part)
    if not kept:
        return parts[0][: limit - 1] + "…"  # one reason longer than a whole state
    return " | ".join(kept) + more


# ---------------------------------------------------------------- setup
# The boiler step says what the search for ebusd entities found. Home Assistant
# inserts a description placeholder as it is, so the sentence is composed here.
DETECTION: dict[str, dict[str, str]] = {
    "en": {
        "found": "Found: {name} ({circuit}), {found} of {total} values — please check.",
        "none": "No ebusd boiler found — select the entities yourself.",
    },
    "de": {
        "found": "Gefunden: {name} ({circuit}), {found} von {total} Werten – bitte prüfen.",
        "none": "Keine Therme über ebusd gefunden – bitte wähle die Entitäten selbst aus.",
    },
}


def detection_summary(name: str | None, circuit: str | None, found: int, total: int, ha_language: str | None) -> str:
    """One sentence on the boiler found; `name` None means none was found."""
    wording = DETECTION[language_for(ha_language)]
    if name is None:
        return wording["none"]
    return wording["found"].format(name=name, circuit=circuit, found=found, total=total)


# The forms for the air conditioners name the outdoor units by words only the code knows, and say of a unit what its
# entity tells.
HEAT_PUMP_FORM: dict[str, dict[str, str]] = {
    "en": {
        "first_group": "Outdoor unit of {name}", "group": "Outdoor unit: {name}",
        "cannot_heat": "\n\nThis unit cannot heat. Thriftherm will use it once cooling is available.",
        "cannot_heat_setup": "\n\nThe air conditioner cannot heat. Thriftherm will use it once cooling is available.",
        "assigned": "Each room is assigned to its indoor unit in the room form, under the heading for the air conditioner.",
    },
    "de": {
        "first_group": "Außengerät von {name}", "group": "Außengerät: {name}",
        "cannot_heat": "\n\nDieses Gerät kann nicht heizen. Thriftherm nutzt es erst mit der Kühlfunktion.",
        "cannot_heat_setup": "\n\nDas Klimagerät kann nicht heizen. Thriftherm nutzt es erst mit der Kühlfunktion.",
        "assigned": "Welcher Raum zu welchem Innengerät gehört, stellst du im Raumformular unter der Überschrift zum Klimagerät ein.",
    },
}


def heat_pump_form_label(kind: str, ha_language: str | None, name: str = "") -> str:
    """A text of the air conditioners' forms: `first_group` (named after the first indoor unit) or `group` for an
    outdoor unit, `cannot_heat` for the line under an indoor unit that cannot (`cannot_heat_setup` in the setup),
    `assigned` for where rooms get their unit."""
    return HEAT_PUMP_FORM[language_for(ha_language)][kind].format(name=name)


# ---------------------------------------------------------------- dashboard card
# The card (frontend/thriftherm-card.js) asks for these over the websocket, so its wording
# lives here with everything else. Codes Home Assistant translates itself (states, the reason
# attributes) the card takes from Home Assistant; these are its own words and the lists it shows.
CARD: dict[str, dict[str, str]] = {
    "en": {
        "heat_pump_heats": "Heat pump is heating", "heat_pump_cools": "Air conditioner is cooling",
        "cooling_rests": "Cooling season: air conditioner resting", "boiler_heats": "Boiler is heating", "boiler_would_heat": "Boiler would heat (observing only)",
        "both_heat": "Heat pump and boiler are heating", "nothing_heats": "Nothing is heating",
        "cost_line": "{heat_pump} ct per kWh of heat, {central_name} {central} ct",
        "gas": "gas", "district": "district heating",
        "compare_title": "Heat sources compared",
        "heat_pump": "Heat pump", "boiler": "Boiler", "district_heating": "District heating",
        "flow_setpoint": "Flow setpoint {value}", "flow_driver": "{room} drives the flow (+{value} K over the others)",
        "balance_radiator_weak": "Balancing: the radiator manages this room only just. Bleed it, check that lockshield and presetting are open (ask the landlord in a rented flat), recalibrate the valve, uncover the radiator; if nothing helps, it is small for the room.",
        "balance_loses_heat": "Balancing: this room loses much heat. A window, an outer wall, a door open to a cooler room?",
        "balance_needs_little": "Balancing: this room needs far less than the others; its valve's presetting can be throttled.",
        "balance_needs_little_direct": "Balancing: this room needs far less than the others; Thriftherm throttles its valves already.",
        "balance_note": "Other heat (heat pump, sun, appliances, people, open doors) bends these values.",
        "heats_slowly": "heats slowly (option)",
        "balance_too_small_at_max": "Balancing: the room is often behind its target although it gets the highest flow there is: its radiator is too small for it (or air, a closed lockshield, a cover).",
        "balance_lags_often": "Balancing: the room is often behind its target, yet its heating curve hardly rose: its learning is often paused (hot water, the heat pump helping). Worth a look in the diagnostics.", "cop_used": "COP {value}", "cop_measured": "measured {value}",
        "cost_per_kwh": "{value} ct per kWh of heat", "break_even": "Pays off from COP {value}",
        "learning": "Learning the heating curve: {state}", "because": "{state}, because {why}", "and": " and ",
        "learning_paused": "Paused",
        "blocked": "Blocked: {reason}",
        "safety": "Safety restricted", "frost": "Frost protection in {rooms}",
        "heat_pump_blocked": "Heat pump blocked: {reason}", "heat_pump_by_hand": "Heat pump changed by hand",
        "units_by_hand": "{names}: changed by hand",
        "unit_blocked": "{name} blocked: {reason}",
        # one line per further air conditioner in the comparison: its name, what it does, and why
        "unit_line": "{name}: {state} ({reason})", "unit_line_plain": "{name}: {state}",
        "override": "Changed by hand: {rooms}",
        "back_to_automatic": "Back to automatic",
        "until": "until {time}", "window_open": "Window open", "by_hand": "Changed by hand",
        "thermostat_silent": "Thermostat does not report",
        "comfort": "Comfort", "setback": "Setback", "quick_heat_up": "Quick heat-up",
        "now": "Now", "dry_now": "Dry now", "schedule": "Schedule",
        "operating_mode": "Operating mode", "return": "Return", "season": "Season",
        "not_found": "Thriftherm is not set up, or its entities are disabled.",
        "editor_title": "Title", "editor_rooms": "Rooms", "editor_up": "Up", "editor_down": "Down",
        "editor_controls": "When a room is tapped, show",
        "editor_room": "Room", "editor_controls_room": "Show",
        "editor_header": "Head: temperature, target and reason",
        "info": "Next change and trend", "next_change": "From {time}: {temp}",
        "trend_rising": "rising {value} °C/h", "trend_falling": "falling {value} °C/h", "trend_steady": "steady",
        "stalled": "Counts as reached, heats again below {temp}",
        "valve_opening": "Valve {value} % open",
        "below_target": "{value} below target",
        "room_not_found": "No Thriftherm room \"{room}\". Choose one in the editor.",
        "room_choose": "Choose a room in the editor.",
    },
    "de": {
        "heat_pump_heats": "Wärmepumpe heizt", "heat_pump_cools": "Klimagerät kühlt",
        "cooling_rests": "Kühlzeit: Klimagerät ruht", "boiler_heats": "Therme heizt", "boiler_would_heat": "Therme würde heizen (nur beobachten)",
        "both_heat": "Wärmepumpe und Therme heizen", "nothing_heats": "Gerade heizt nichts",
        "cost_line": "{heat_pump} ct je kWh Wärme, {central_name} {central} ct",
        "gas": "Gas", "district": "Fernwärme",
        "compare_title": "Wärmequellen im Vergleich",
        "heat_pump": "Wärmepumpe", "boiler": "Therme", "district_heating": "Fernwärme",
        "flow_setpoint": "Vorlauf-Soll {value}", "flow_driver": "{room} treibt den Vorlauf (+{value} K über den anderen)",
        "balance_radiator_weak": "Abgleich: Der Heizkörper schafft den Raum nur knapp. Entlüften, Rücklaufverschraubung und Voreinstellung offen (in der Mietwohnung den Vermieter fragen), Ventil neu kalibrieren, Heizkörper frei; hilft nichts, ist er für den Raum klein.",
        "balance_loses_heat": "Abgleich: Der Raum verliert viel Wärme. Fenster, Außenwand, Tür zu einem kühleren Raum offen?",
        "balance_needs_little": "Abgleich: Der Raum braucht viel weniger als die anderen; die Voreinstellung seines Ventils lässt sich drosseln.",
        "balance_needs_little_direct": "Abgleich: Der Raum braucht viel weniger als die anderen; Thriftherm drosselt seine Ventile schon.",
        "balance_note": "Andere Wärme (Wärmepumpe, Sonne, Geräte, Personen, offene Türen) verfälscht die Werte.",
        "heats_slowly": "heizt langsam (Option)",
        "balance_too_small_at_max": "Abgleich: Der Raum hängt oft unter seinem Ziel, obwohl er den höchsten Vorlauf bekommt: sein Heizkörper ist für ihn zu klein (oder Luft, Verschraubung zu, verdeckt).",
        "balance_lags_often": "Abgleich: Der Raum hängt oft unter seinem Ziel, seine Heizkurve ist aber kaum gestiegen: sein Lernen pausiert oft (Warmwasser, Wärmepumpe hilft mit). Ein Blick in die Diagnose lohnt sich.", "cop_used": "COP {value}", "cop_measured": "gemessen {value}",
        "cost_per_kwh": "{value} ct je kWh Wärme", "break_even": "Lohnt sich ab COP {value}",
        "learning": "Heizkurve lernen: {state}", "because": "{state}, weil {why}", "and": " und ",
        "learning_paused": "Pausiert",
        "blocked": "Gesperrt: {reason}",
        "safety": "Sicherheit eingeschränkt", "frost": "Frostschutz in {rooms}",
        "heat_pump_blocked": "Wärmepumpe gesperrt: {reason}", "heat_pump_by_hand": "Wärmepumpe von Hand geändert",
        "units_by_hand": "{names}: von Hand geändert",
        "unit_blocked": "{name} gesperrt: {reason}",
        "unit_line": "{name}: {state} ({reason})", "unit_line_plain": "{name}: {state}",
        "override": "Von Hand geändert: {rooms}",
        "back_to_automatic": "Zurück zur Automatik",
        "until": "bis {time}", "window_open": "Fenster offen", "by_hand": "Von Hand geändert",
        "thermostat_silent": "Thermostat meldet sich nicht",
        "comfort": "Komfort", "setback": "Absenkung", "quick_heat_up": "Schnell aufheizen",
        "now": "Jetzt", "dry_now": "Jetzt trocknen", "schedule": "Zeitplan",
        "operating_mode": "Betriebsmodus", "return": "Rückkehr", "season": "Jahreszeit",
        "not_found": "Thriftherm ist nicht eingerichtet, oder seine Entitäten sind deaktiviert.",
        "editor_title": "Titel", "editor_rooms": "Räume", "editor_up": "Nach oben", "editor_down": "Nach unten",
        "editor_controls": "Beim Antippen eines Raums zeigen",
        "editor_room": "Raum", "editor_controls_room": "Zeigen",
        "editor_header": "Kopfzeile: Temperatur, Soll und Grund",
        "info": "Nächster Wechsel und Trend", "next_change": "Ab {time}: {temp}",
        "trend_rising": "steigt {value} °C/h", "trend_falling": "fällt {value} °C/h", "trend_steady": "gleichbleibend",
        "stalled": "Gilt als erreicht, heizt wieder unter {temp}",
        "valve_opening": "Ventil {value} % offen",
        "below_target": "{value} unter Soll",
        "room_not_found": "Kein Thriftherm-Raum „{room}“. Im Editor einen wählen.",
        "room_choose": "Im Editor einen Raum wählen.",
    },
}

# why the learning of the heating curve pauses (sensor learning_state, attribute paused_because),
# as the end of a sentence "paused, because …"; every safety_* code reads as "safety"
PAUSED_BECAUSE: dict[str, dict[str, str]] = {
    "en": {
        "boiler_fault": "the boiler shows signs of a fault",
        "no_heating_run": "the boiler is not heating right now", "rooms_heating_up": "a room heats up with an extra",
        "setpoint_recently_changed": "a setpoint was just changed", "quick_heat_up": "a room is in quick heat-up",
        "drying_mode": "the bathroom is drying", "balancing_run": "a balancing run is under way", "boiler_control_not_active": "boiler control is not active",
        "hot_water_recent": "hot water just ran", "safety": "safety is restricted",
        "cooling_season": "it is the cooling season", "outdoor_temperature_unknown": "the outdoor temperature is not known",
    },
    "de": {
        "boiler_fault": "die Therme zeigt Anzeichen einer Störung",
        "no_heating_run": "die Therme gerade nicht heizt", "rooms_heating_up": "ein Raum mit Zuschlag aufheizt",
        "setpoint_recently_changed": "ein Sollwert gerade geändert wurde", "quick_heat_up": "ein Raum schnell aufheizt",
        "drying_mode": "das Bad getrocknet wird", "balancing_run": "ein Abgleich-Lauf läuft", "boiler_control_not_active": "die Thermensteuerung nicht aktiv ist",
        "hot_water_recent": "gerade Warmwasser lief", "safety": "die Sicherheit eingeschränkt ist",
        "cooling_season": "Kühlzeit ist", "outdoor_temperature_unknown": "die Außentemperatur nicht bekannt ist",
    },
}

# what restricts the safety (sensor safety_state, attribute issues: "code" or "code:detail");
# {room} is the room the detail names, {code} an error code of the unit; "code:detail" has wording of its
# own where the detail says more, {unit} the unit a power sensor reports in; of a further air conditioner
# ("midea_unit_...:<key>") {unit} is its name, which only the card knows (it reads it off the unit's entities)
SAFETY_ISSUES: dict[str, dict[str, str]] = {
    "en": {
        "no_rooms_configured": "No room set up", "all_room_temperatures_missing": "No room temperatures",
        "room_temperature_missing": "{room}: temperature missing", "window_state_unknown": "{room}: window state unknown",
        "room_using_trv_fallback": "{room}: uses the thermostat's own temperature",
        "room_thermostat_silent": "{room}: thermostat does not report",
        "outdoor_temperature_missing": "Outdoor temperature missing", "ebusd_signal_lost": "No connection to the boiler (eBUS)",
        "boiler_flow_temp_invalid": "Boiler flow temperature missing", "boiler_overheated": "Boiler flow above 100 °C: have the boiler checked", "midea_unavailable": "Heat pump not reachable",
        "midea_error_code": "Heat pump reports error {code}", "midea_power_sensor_invalid": "Heat pump power reading missing",
        "midea_unit_unavailable": "{unit} not reachable", "midea_unit_error_code": "{unit} reports error {code}",
        "midea_unit_power_sensor_invalid": "{unit}: power reading missing",
        "midea_unit_power_sensor_wrong_unit": "{unit}: power sensor reports in {code}, not in W or kW",
        "midea_power_sensor_invalid:wrong_unit": "Heat pump power sensor reports in {unit}, not in W or kW",
        "temperature_unit_not_celsius": "Home Assistant does not show temperatures in °C",
    },
    "de": {
        "no_rooms_configured": "Kein Raum eingerichtet", "all_room_temperatures_missing": "Keine Raumtemperaturen",
        "room_temperature_missing": "{room}: Temperatur fehlt", "window_state_unknown": "{room}: Fensterzustand unbekannt",
        "room_using_trv_fallback": "{room}: nutzt die Temperatur am Thermostat",
        "room_thermostat_silent": "{room}: Thermostat meldet sich nicht",
        "outdoor_temperature_missing": "Außentemperatur fehlt", "ebusd_signal_lost": "Keine Verbindung zur Therme (eBUS)",
        "boiler_flow_temp_invalid": "Vorlauftemperatur der Therme fehlt", "boiler_overheated": "Vorlauf der Therme über 100 °C: bitte prüfen lassen", "midea_unavailable": "Wärmepumpe nicht erreichbar",
        "midea_error_code": "Wärmepumpe meldet Fehler {code}", "midea_power_sensor_invalid": "Strommessung der Wärmepumpe fehlt",
        "midea_unit_unavailable": "{unit} nicht erreichbar", "midea_unit_error_code": "{unit} meldet Fehler {code}",
        "midea_unit_power_sensor_invalid": "{unit}: Strommessung fehlt",
        "midea_unit_power_sensor_wrong_unit": "{unit}: Strommessung meldet in {code}, nicht in W oder kW",
        "midea_power_sensor_invalid:wrong_unit": "Strommessung der Wärmepumpe meldet in {unit}, nicht in W oder kW",
        "temperature_unit_not_celsius": "Home Assistant zeigt Temperaturen nicht in °C",
    },
}


def card_texts(ha_language: str | None) -> dict[str, Any]:
    """Everything the dashboard card words itself, in the language of the person looking at it."""
    lang = language_for(ha_language)
    return {
        "language": lang,
        "card": CARD[lang],
        "labels": LABELS[lang],
        "templates": TEMPLATES[lang],
        "paused_because": PAUSED_BECAUSE[lang],
        "safety_issues": SAFETY_ISSUES[lang],
    }
