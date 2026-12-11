"""Balancing hints from what was learned (plan Abgleich §4): a ranking of the rooms' radiators and a careful hint each.

Pure logic, no Home Assistant import; shown only, the control does not use it.

The measure is a radiator's reserve (learning.HeatRateStats.reserve_k): its heating power over the room's cool-down
coefficient, the gap to outdoors it holds, in which the room's size cancels out, taken to one flow. Without a cool-down
learned, the heat-up rate over the gradient it was measured at stands in, marked rough. Only heat-ups by the boiler
count; a room the heat pump also heats says so. Other heat (the heat pump, the sun, appliances, people, doors open
between rooms) bends the values: a hint is a reason to look, not a finding.
"""

from __future__ import annotations

from dataclasses import dataclass
from statistics import median

MIN_EPISODES = 5  # heat-ups by the boiler, and cool-downs, before a room is judged
MIN_RATED = 3  # rooms judged before they are ranked: two say too little against each other
WEAK_SHARE = 0.75  # a reserve this far below the others' median is a weak radiator ...
WEAK_LINE_K = 3.0  # ... where its line lies this far above the others' (or no line is known), as the plan says
LITTLE_SHARE = 2.0  # a reserve twice the others' median: the room needs far less
LOSES_SHARE = 1.5  # a cool-down coefficient this far above the others': the room loses much heat
LAGS_SHARE = 0.3  # behind its target in this share of its heating hours (boiler_load.LoadLine.lag_share) ...
LAGS_LINE_K = 1.0  # ... with its line less than this above the others': its learning is held back (hot water, the heat
# pump helping, the flow at its maximum), and a lower flow would hurt it first


@dataclass(frozen=True)
class RoomFacts:
    key: str
    episodes: int  # heat-ups by the boiler learned
    reserve_k: tuple[float, bool] | None  # learning.HeatRateStats.reserve_k: the reserve, and whether every flow was known
    rough: float | None  # learning.HeatRateStats.rough_k_h_per_k
    cool_k: float | None  # the cool-down coefficient (1/h)
    cool_episodes: int
    line_k: float | None  # the room's line now: what it adds to the curve (K)
    direct: bool  # its valves are driven directly
    valve_full_share: float | None = None
    heat_pump: bool = False  # the heat pump heats it as well
    lag_share: float | None = None  # the share of its line's heating hours it was behind its target
    at_max: bool = False  # the flow it asks for is at the boiler's maximum now


def _reserve(room: RoomFacts) -> tuple[str, float] | None:
    if room.episodes < MIN_EPISODES or room.reserve_k is None or room.cool_episodes < MIN_EPISODES:
        return None
    value, flows_known = room.reserve_k
    return ("reserve_k" if flows_known else "reserve_k_flow_unknown", value)


def _rough(room: RoomFacts) -> tuple[str, float] | None:
    return None if room.episodes < MIN_EPISODES or room.rough is None else ("rate_per_k_rough", room.rough)


def _others(values: dict[str, float], key: str) -> float | None:
    rest = [v for k, v in values.items() if k != key]
    return median(rest) if rest else None


def _tip(room: RoomFacts, value: float, values: dict[str, float], lines: dict[str, float], cools: dict[str, float]) -> str:
    others = _others(values, room.key)
    line = lines.get(room.key)
    line_others = _others(lines, room.key) if len(lines) >= MIN_RATED else None
    above = None if line is None or line_others is None else line - line_others
    if others and value <= WEAK_SHARE * others and (above is None or above >= WEAK_LINE_K):
        return "radiator_weak"
    cool_others = _others(cools, room.key)
    if room.cool_k is not None and cool_others and room.cool_k >= LOSES_SHARE * cool_others:
        return "loses_heat"
    if others and value >= LITTLE_SHARE * others:
        return "needs_little_direct" if room.direct else "needs_little"
    return "fits"


def hints(rooms: list[RoomFacts]) -> dict:
    """The rooms weakest first, each with its measure, how far its line lies above the others' median and a hint; rooms
    not judged yet say how many heat-ups there are. Below MIN_RATED rooms judged by one measure there is no ranking."""
    # one measure for all that are ranked: the reserve where enough rooms have it, else the rough quotient, which every
    # room with its heat-ups has (review 27.11.: two rooms with a reserve stood as "too few data" among four without)
    reserves = {r.key: m for r in rooms if (m := _reserve(r)) is not None}
    roughs = {r.key: m for r in rooms if (m := _rough(r)) is not None}
    rated = reserves if len(reserves) >= MIN_RATED or len(reserves) >= len(roughs) else roughs
    ranked = len(rated) >= MIN_RATED
    values = {k: m[1] for k, m in rated.items()}
    lines = {r.key: r.line_k for r in rooms if r.line_k is not None}
    cools = {r.key: r.cool_k for r in rooms if r.cool_k is not None and r.cool_episodes >= MIN_EPISODES}
    rows = []
    for room in rooms:
        lags = room.lag_share is not None and room.lag_share >= LAGS_SHARE
        others = _others(lines, room.key) if len(lines) >= MIN_RATED else None
        low_line = room.line_k is not None and others is not None and room.line_k - others < LAGS_LINE_K
        if lags and room.at_max:
            # behind often although it gets the most flow there is: no hint of the rest is the point (27.11.)
            row = {"room": room.key, "tip": "too_small_at_max", "episodes": room.episodes}
        elif lags and low_line:
            row = {"room": room.key, "tip": "lags_often", "episodes": room.episodes}
        elif room.key not in rated:
            row = {"room": room.key, "tip": "too_few_data", "episodes": room.episodes, "needed": MIN_EPISODES}
            if room.episodes >= MIN_EPISODES:
                row["missing"] = "cool_downs"  # its heat-ups are enough; the reserve needs its cool-downs too
        else:
            kind, value = rated[room.key]
            others = _others(lines, room.key) if len(lines) >= MIN_RATED else None
            row = {
                "room": room.key, "measure": kind, "value": value, "episodes": room.episodes,
                "line_above_k": None if room.line_k is None or others is None else round(room.line_k - others, 1),
                "tip": _tip(room, value, values, lines, cools) if ranked else "fits",
            }
        if room.lag_share is not None:
            row["lag_share"] = round(room.lag_share, 2)
        if room.heat_pump:
            row["heat_pump_too"] = True
        rows.append(row)
    for row in rows:
        if row["room"] in rated and "measure" not in row:
            kind, value = rated[row["room"]]
            row.update(measure=kind, value=value)
    if ranked:
        order = sorted(values, key=lambda k: (values[k], k))
        for row in rows:
            if row["room"] in values:
                row["rank"] = order.index(row["room"]) + 1
        rows.sort(key=lambda row: (row.get("rank") is None, row.get("rank") or 0, row["room"]))
    return {"rooms": rows, "note": "other_heat_sources"}
