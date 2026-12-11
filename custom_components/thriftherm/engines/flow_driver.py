"""Which room drives the flow, and by how much its line lies above the other rooms' (plan Abgleich §3.2).

Pure logic, no Home Assistant import. The room that needs the most sets the flow (engines/boiler_control._need). One that
does so day after day with a line well above the others' is a bottleneck: a small radiator, air in it, a valve or
lockshield that is not open, a sensor close to the radiator. Everybody pays for it with a higher flow. Shown by default;
a repair issue only in a clear case (`clear_case`), since a tenant often cannot touch a lockshield and an issue that
stays for good only annoys (decided 27.11.2026).

Booked are only the hours with at least two other rooms to compare with: what lies "above the others" needs others.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from statistics import median

DAY_S = 86_400.0
SHOWN_DAYS = 7
DAYS_KEPT = 21  # three weeks: what a clear case reads
MIN_OTHERS = 2

# a clear case: three weeks, the room set the flow in most of the hours compared, its line well above the others', and
# its valve, driven directly, fully open in nearly all of its calls; Thriftherm has nothing left to give it
CLEAR_MIN_HOURS = 60.0
CLEAR_SHARE = 0.7
CLEAR_ABOVE_K = 4.0
CLEAR_FULL_SHARE = 0.9


@dataclass(frozen=True)
class Day:
    day_ts: float
    compared_h: float = 0.0  # hours with a room setting the flow and two others to compare it with
    # per room: hours it set the flow, those hours times how far its line lay above the others' median (K·h), and of
    # them the hours its valve (driven directly) was known, and was fully open
    rooms: Mapping[str, tuple[float, float, float, float]] = field(default_factory=dict)


def book(
    days: tuple[Day, ...], day_ts: float, hours: float, set_by: str | None, lines: Mapping[str, float],
    full_open: bool | None,
) -> tuple[Day, ...]:
    """Book `hours` to the room that set the flow; `lines` are the lines of the rooms that want heat (K above the curve),
    `full_open` whether its valve driven directly was fully open (None: not known, a room thermostat)."""
    if set_by is None or set_by not in lines or len(lines) < MIN_OTHERS + 1 or hours <= 0.0:
        return days
    above = lines[set_by] - median(v for k, v in lines.items() if k != set_by)
    last = days[-1] if days and days[-1].day_ts == day_ts else Day(day_ts)
    set_h, above_kh, known_h, full_h = last.rooms.get(set_by, (0.0, 0.0, 0.0, 0.0))
    known = full_open is not None
    row = (set_h + hours, above_kh + hours * above, known_h + (hours if known else 0.0), full_h + (hours if full_open else 0.0))
    day = Day(day_ts, last.compared_h + hours, {**last.rooms, set_by: row})
    kept = days[:-1] if days and days[-1].day_ts == day_ts else days
    return (*kept, day)[-DAYS_KEPT:]


def _sums(days: tuple[Day, ...]) -> tuple[float, dict[str, list[float]]]:
    compared, rooms = 0.0, {}
    for day in days:
        compared += day.compared_h
        for room, row in day.rooms.items():
            rooms[room] = [a + b for a, b in zip(rooms.get(room, [0.0] * 4), row, strict=True)]
    return compared, rooms


def _driver(days: tuple[Day, ...]) -> dict | None:
    compared, rooms = _sums(days)
    if compared <= 0.0 or not rooms:
        return None
    room, (set_h, above_kh, known_h, full_h) = max(rooms.items(), key=lambda item: (item[1][0], item[0]))
    return {
        "room": room,
        "hours": round(set_h, 1),
        "hours_share": round(set_h / compared, 2),
        "above_median_k": round(above_kh / set_h, 1),
        "valve_full_share": round(full_h / known_h, 2) if known_h > 0.0 else None,
    }


def shown(days: tuple[Day, ...], today_ts: float) -> dict | None:
    """The room that set the flow most in the last seven days, with its share of the hours compared, how far its line lay
    above the other rooms' median, and how often its valve was fully open then; None: nothing compared."""
    return _driver(_within(days, today_ts, SHOWN_DAYS))


def _within(days: tuple[Day, ...], today_ts: float, count: int) -> tuple[Day, ...]:
    """The days of the last `count` local days: midnights lie 23 or 25 hours apart where the clock changes, so a day
    counts by half a day's margin, not to the second."""
    return tuple(d for d in days if today_ts - d.day_ts < (count - 0.5) * DAY_S)


def clear_case(days: tuple[Day, ...], today_ts: float) -> dict | None:
    """The driver of three weeks if it is a clear bottleneck (see the constants), else None."""
    # only the last three weeks, and booked from their start: days of long ago stay kept while nothing is booked (a
    # summer), and a spring's driver is no bottleneck of the winter (review 27.11.)
    recent = _within(days, today_ts, DAYS_KEPT)
    if not recent or today_ts - recent[0].day_ts < (DAYS_KEPT - 1.5) * DAY_S:
        return None
    found = _driver(recent)
    if found is None or found["valve_full_share"] is None:
        return None
    clear = (
        found["hours"] >= CLEAR_MIN_HOURS and found["hours_share"] >= CLEAR_SHARE
        and found["above_median_k"] >= CLEAR_ABOVE_K and found["valve_full_share"] >= CLEAR_FULL_SHARE
    )
    return found if clear else None


def to_storage(days: tuple[Day, ...]) -> list[dict]:
    return [{"day_ts": d.day_ts, "compared_h": d.compared_h, "rooms": {k: list(v) for k, v in d.rooms.items()}} for d in days]


def _number(value: object, signed: bool = False) -> float | None:
    ok = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    return float(value) if ok and (signed or value >= 0.0) else None


def from_storage(data: object) -> tuple[Day, ...]:
    """What was stored, or nothing where any of it is damaged: three weeks of display are no loss worth a guess."""
    if not isinstance(data, list):
        return ()
    days = []
    for raw in data[-DAYS_KEPT:]:
        if not isinstance(raw, dict) or not isinstance(raw.get("rooms", {}), dict):
            return ()
        day_ts, compared = _number(raw.get("day_ts")), _number(raw.get("compared_h"))
        if day_ts is None or compared is None:
            return ()
        rooms = {}
        for room, row in raw.get("rooms", {}).items():
            # the K·h above the others' median may be below zero: a room set the flow by its boosts, not its line
            values = [_number(v, signed=i == 1) for i, v in enumerate(row)] if isinstance(row, list) and len(row) == 4 else [None]
            if not isinstance(room, str) or None in values:
                return ()
            rooms[room] = tuple(values)
        days.append(Day(day_ts, compared, rooms))
    return tuple(days)
