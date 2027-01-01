"""Advisory heat-source selection.

Produces the heat-source recommendation the controllers act on, together
with human-readable reasons. Hysteresis, minimum run times and probing runs
are handled by the controllers; the advisory keeps the priority
order Safety → Frost → Device protection → DHW → Mode → Comfort → Economics.
"""

from __future__ import annotations

from collections.abc import Sequence

from ..const import (
    CTRL_ACTIVE,
    HEAT_PUMP_PLAN_HEAT,
    MODE_AWAY,
    MODE_BOILER_ONLY,
    MODE_HEAT_PUMP_ONLY,
    MODE_OFF,
    SAFETY_FALLBACK,
    SOURCE_BOILER,
    SOURCE_BOTH,
    SOURCE_HEAT_PUMP,
    SOURCE_NONE,
    SYSTEM_NONE,
)
from ..models import (
    Advice,
    BoilerResult,
    CopResult,
    EconomicsResult,
    HeatingSnapshot,
    HeatPumpResult,
    RoomResult,
    Reason,
    SafetyResult,
    reason,
)

DEMAND_THRESHOLD = 0.05

# What a unit says in place of its own "no demand" (coordinator): it runs through, or pauses. Beside one of these an
# idle unit's "no room needs heat" would contradict it.
INSTEAD_OF_NO_DEMAND = frozenset({"heat_pump_runs_through", "heat_pump_gas_cheaper", "off_long_pause"})

# Reasons that concern a heat pump unit and no room: with several units they name what they are about. The mode "heat
# pump only" is the whole installation's, and its text stays as it is.
# Those of the unit itself name the unit ...
UNIT_REASONS = frozenset({
    "heat_pump_blocked", "heat_pump_unavailable", "heat_pump_plan_only", "heat_pump_rooms_blocked", "heat_pump_runs_through",
    "off_long_pause", "heat_pump_cannot_heat",
})
# ... those of its group's economics and least outdoor temperature (one decision for the outdoor unit) name the group, so
# that the units of a group say them once.
GROUP_REASONS = frozenset({
    "heat_pump_outdoor_too_cold", "cop_above_break_even", "heat_pump_cheaper", "cop_below_break_even", "cop_unknown",
    "heat_pump_gas_cheaper",
})


def boiler_source(
    advice_source: str,
    heat_pump_plan: str | None,
    heat_pump_control: str,
    boiler_control: str,
    heat_pump_delivers: bool = True,
    starts_soon: bool = False,
) -> str:
    """The source the boiler should act on.

    The advice is purely economic. If it names the heat pump but the heat pump
    is not going to heat — its plan is off, hands off or waiting, it does not get a
    served room warm, or it may only plan while the boiler really acts — blocking the boiler would leave the rooms
    with no heat from either source. Cost must never override comfort, so the
    boiler takes over in that case. One that is off and starts by itself once a room is a
    little colder (`starts_soon`) is going to heat.
    """
    if advice_source != SOURCE_HEAT_PUMP:
        return advice_source
    acts = heat_pump_control == CTRL_ACTIVE or boiler_control != CTRL_ACTIVE
    delivers = heat_pump_delivers and (heat_pump_plan == HEAT_PUMP_PLAN_HEAT or starts_soon) and acts
    return SOURCE_HEAT_PUMP if delivers else SOURCE_BOILER


def merge_sources(sources: Sequence[str]) -> str:
    """The one source of several: the boiler part is any source that names the boiler, the heat pump part any that names a
    heat pump."""
    boiler = any(source in (SOURCE_BOILER, SOURCE_BOTH) for source in sources)
    heat_pump = any(source in (SOURCE_HEAT_PUMP, SOURCE_BOTH) for source in sources)
    if boiler and heat_pump:
        return SOURCE_BOTH
    return SOURCE_BOILER if boiler else SOURCE_HEAT_PUMP if heat_pump else SOURCE_NONE


def merge(advices: Sequence[tuple[str | None, str | None, Advice]]) -> Advice:
    """The advices of the heat pump units (each given with its name and its group's name) as one.

    One advice comes back as it is. Several: the sources are merged (`merge_sources`), the same reason is said once in the
    order it first came, a reason about a unit and no room names the unit (the group's economics the group, so that its
    units say them once), and "no demand" is said only while nobody wants anything and no unit
    says in its place that it runs through or pauses. What is blocked is the first unit's.
    """
    if len(advices) == 1:
        return advices[0][2]
    if not advices:
        return Advice(source=SOURCE_NONE, reasons=())
    source = merge_sources([advice.source for _, _, advice in advices])
    quiet = source != SOURCE_NONE or any(
        item.code in INSTEAD_OF_NO_DEMAND for _, _, advice in advices for item in advice.reasons
    )
    reasons: list[Reason] = []
    for unit_name, group_name, advice in advices:
        for item in advice.reasons:
            if item.code == "no_demand" and quiet:
                continue
            name = group_name if item.code in GROUP_REASONS else unit_name if item.code in UNIT_REASONS else None
            if name is not None:
                item = Reason(item.code, (*item.params, ("unit", name)))
            if item not in reasons:
                reasons.append(item)
    return Advice(source=source, reasons=tuple(reasons), blocked=dict(advices[0][2].blocked))


def advise(
    snapshot: HeatingSnapshot,
    rooms: dict[str, RoomResult],
    econ: EconomicsResult,
    cop: CopResult,
    heat_pump: HeatPumpResult,
    boiler: BoilerResult,
    safety: SafetyResult,
    heat_pump_block_reason: str | None = None,
    decision_cop: float | None = None,
    decision_cop_basis: str | None = None,
    *,
    boiler_calls: frozenset[str],
    heat_pump_acts: bool = True,
) -> Advice:
    """`decision_cop` is the COP the economics used: measured while the heat pump runs,
    otherwise the learned or prior estimate (`decision_cop_basis`).

    `boiler_calls` are the rooms that call the boiler (engines/heat_call.py, with
    hysteresis).
    `heat_pump_acts` is False while the heat pump only plans and the boiler really
    heats: the cost comparison is then not shown as if it decided anything."""
    reasons: list[Reason] = []
    blocked: dict[str, str] = {}
    mode = snapshot.mode
    # a unit that cannot heat is not blocked and compared with nothing: none of what follows about a unit is said of it
    can_heat = snapshot.heat_pump.can_heat
    if heat_pump_block_reason and snapshot.heat_pump.configured and can_heat:
        blocked["midea"] = heat_pump_block_reason
        reasons.append(reason("heat_pump_blocked", reason=heat_pump_block_reason))

    heat_pump_rooms = {k: r for k, r in rooms.items() if snapshot.rooms[k].config.heated_by_heat_pump}
    boiler_only_rooms = {k: r for k, r in rooms.items() if k not in heat_pump_rooms}
    # only radiators that may open can take the boiler's heat (window shut, thermostat not off)
    boiler_only_radiator = {k: r for k, r in boiler_only_rooms.items() if r.heating_allowed}

    def calls(r: RoomResult) -> bool:
        return r.key in boiler_calls

    def any_calls(group: dict[str, RoomResult]) -> bool:
        return any(calls(r) for r in group.values())

    def heat_pump_calls(r: RoomResult) -> bool:
        # Heat pump rooms follow the same calls: when the heat pump cannot deliver, the boiler
        # takes over, and a room 0.1 K below target must not start it (measured 2026-09-26).
        # Drying heats through the heat pump even with the radiator shut by an open window.
        return calls(r) or (r.drying.active and (r.demand or 0.0) > DEMAND_THRESHOLD)

    # radiator demand of Midea rooms (excludes rooms only drying via Midea with the window open)
    heat_pump_rooms_radiator = {k: r for k, r in heat_pump_rooms.items() if r.heating_allowed}
    cop_used = decision_cop if decision_cop is not None else cop.value
    cop_basis = "measured" if decision_cop is None or decision_cop_basis is None else decision_cop_basis

    def room_line(r: RoomResult) -> Reason:
        return reason("room_below_target", room=r.key, temp_c=r.temperature, target_c=r.target)

    # 1. Safety fallback
    if safety.state == SAFETY_FALLBACK:
        reasons.append(reason("safety_fallback"))
        src = SOURCE_BOILER if boiler.available else SOURCE_NONE
        return Advice(source=src, reasons=tuple(reasons), blocked={"midea": "safety_fallback"} if can_heat else {})

    # 2. Frost protection overrides mode off
    if safety.frost_rooms:
        reasons.append(reason("frost_protection", rooms=tuple(safety.frost_rooms)))

    # 3. Device protection / user modes on the Midea (only when the add-on is used)
    has_heat_pump = snapshot.heat_pump.configured
    if not has_heat_pump:
        blocked["midea"] = "not_configured"
    elif can_heat and not heat_pump.heating_available:
        blocked["midea"] = heat_pump.run_state
        reasons.append(reason("heat_pump_unavailable", state=heat_pump.run_state))
    out_t = snapshot.outdoor_temp.value_or_none
    if has_heat_pump and can_heat and out_t is not None and out_t < snapshot.params.heat_pump_min_outdoor_temp:
        blocked["midea"] = "outdoor_too_cold"
        reasons.append(reason("heat_pump_outdoor_too_cold", outdoor_c=out_t, limit_c=snapshot.params.heat_pump_min_outdoor_temp))

    # 4. DHW
    if boiler.hwc_active:
        reasons.append(reason("hot_water_priority"))

    # 5. Modes
    if mode == MODE_OFF and not safety.frost_rooms:
        reasons.append(reason("mode_off"))
        return Advice(source=SOURCE_NONE, reasons=tuple(reasons), blocked=blocked)

    # said where nothing else could heat its rooms; beside a central heat source the command says it
    if not can_heat and (snapshot.prices.system_type == SYSTEM_NONE or mode == MODE_HEAT_PUMP_ONLY):
        reasons.append(reason("heat_pump_cannot_heat"))

    heat_pump_demand = any(heat_pump_calls(r) for r in heat_pump_rooms.values())
    any_frost = bool(safety.frost_rooms)

    if mode == MODE_BOILER_ONLY:
        if can_heat:
            blocked.setdefault("midea", "mode_boiler_only")
        need = any_calls(heat_pump_rooms_radiator) or any_calls(boiler_only_radiator) or any_frost
        reasons.append(reason("mode_boiler_only"))
        return Advice(source=SOURCE_BOILER if need else SOURCE_NONE, reasons=tuple(reasons), blocked=blocked)

    heat_pump_wanted = False
    if heat_pump_demand and "midea" not in blocked:
        if mode == MODE_HEAT_PUMP_ONLY:
            heat_pump_wanted = True
            reasons.append(reason("mode_heat_pump_only"))
        elif econ.cheaper_source == SOURCE_HEAT_PUMP and not heat_pump_acts:
            heat_pump_wanted = True
            reasons.append(reason("heat_pump_plan_only"))
        elif econ.cheaper_source == SOURCE_HEAT_PUMP:
            heat_pump_wanted = True
            reasons.append(reason("cop_above_break_even", basis=cop_basis, cop=cop_used, break_even=econ.break_even_cop))
            reasons.append(
                reason(
                    "heat_pump_cheaper",
                    heat_pump_eur=econ.heat_pump_cost_per_kwh_thermal,
                    central_eur=econ.gas_cost_per_kwh_thermal,
                    saving_pct=econ.saving_pct,
                )
            )
        elif econ.cheaper_source == SOURCE_BOILER:
            reasons.append(reason("cop_below_break_even", basis=cop_basis, cop=cop_used, break_even=econ.break_even_cop))
        else:
            reasons.append(reason("cop_unknown", gates=tuple(cop.gate_reasons[:3])))
    elif heat_pump_demand and has_heat_pump:
        reasons.append(reason("heat_pump_rooms_blocked"))

    for r in heat_pump_rooms.values():
        if heat_pump_calls(r):
            reasons.append(room_line(r))
        elif r.window_open:
            reasons.append(reason("room_window_open", room=r.key))

    boiler_wanted = any_calls(boiler_only_radiator) or any_frost
    if mode == MODE_HEAT_PUMP_ONLY:
        boiler_wanted = any_frost
    if any_calls(heat_pump_rooms_radiator) and not heat_pump_wanted and mode != MODE_HEAT_PUMP_ONLY:
        boiler_wanted = True
    for r in boiler_only_rooms.values():
        if r.heating_allowed and calls(r):
            reasons.append(room_line(r))
        elif r.window_open:
            reasons.append(reason("room_window_open", room=r.key))

    if mode == MODE_AWAY:
        reasons.append(reason("mode_away"))

    if boiler_wanted and not boiler.available:
        reasons.append(reason("boiler_data_unavailable"))

    if heat_pump_wanted and boiler_wanted:
        src = SOURCE_BOTH
    elif heat_pump_wanted:
        src = SOURCE_HEAT_PUMP
    elif boiler_wanted:
        src = SOURCE_BOILER
    else:
        src = SOURCE_NONE
        reasons.append(reason("no_demand"))

    return Advice(source=src, reasons=tuple(reasons), blocked=blocked)
