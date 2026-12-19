"""The efficiency of a condensing boiler by its return temperature (issue #14).

Below the dew point of the flue gas a condensing boiler wins back the heat of its water vapour, the more
the cooler the return. One fixed efficiency makes its heat look too dear on mild days with a low flow and
too cheap in frost. Without a heat meter the real efficiency cannot be measured, so this is a curve, not a
learning: the typed efficiency holds at REFERENCE_RETURN_C, and the curve moves it up and down from there.

The return that counts is the one the boiler has, or would have, while it burns. While the heat pump heats
the radiators the return is as cold as the rooms, and read as it stands the boiler would look best exactly
when it is off. So what is learned is where the return lies between a room's 20 °C and the planned flow
while the burner runs; the planned flow of now then gives the return to expect.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Any

REFERENCE_RETURN_C = 45.0  # where the typed efficiency holds
DEW_POINT_C = 52.0  # above it nothing condenses: the bend in the curve
# (return °C, efficiency on Hs against that at the reference). The line for mains gas of the boilers in British homes
# (BRE, CONSP:02, 2016, figure 2), a reckoned curve fitted to laboratory tests, read off the chart. Bench tests of
# Brookhaven National Laboratory (slide 13) lie close to it between 37 and 66 °C.
# https://files.bregroup.com/bre-co-uk-file-library-copy/filelibrary/SAP/2016/CONSP-02---Seasonal-efficiency-of-condensing-boilers---V1.1.pdf
# https://www.energy.gov/sites/default/files/2013/12/f6/condensing_boilers.pdf
CURVE = ((25.0, 0.060), (30.0, 0.049), (35.0, 0.036), (40.0, 0.020), (45.0, 0.0), (50.0, -0.026), (52.0, -0.038),
         (55.0, -0.041), (60.0, -0.044), (70.0, -0.050), (75.0, -0.053))
COOLEST_RETURN_C = CURVE[0][0]
MAX_EFFICIENCY = 0.98  # of Hs: nothing sold gives more

ROOM_C = 20.0
MIN_FLOW_C = 25.0  # a flow closer to the rooms says nothing
RATIO_FADE_S = 12 * 3600.0  # time constant, in seconds of burning
MIN_BURNT_S = 3600.0  # the least burning the return is expected from
FLOW_FADE_S = 2 * 3600.0  # boosts of minutes must not move the comparison of the sources
FLOW_HOLDS_S = 2 * 3600.0  # so long without a planned flow (boiler control off), and no return is expected
MAX_RETURN_C = 90.0  # a warmer reading is none of a heating
MAX_GAP_S = 600.0  # a longer gap between two cycles (restart, outage) counts as no burning


@dataclass(frozen=True)
class BoilerReturn:
    ratio: float | None = None  # (return - room) / (planned flow - room) while the burner runs
    burnt_s: float = 0.0  # how long that was watched
    flow_c: float | None = None  # the planned flow, smoothed
    ts: float | None = None  # when a flow was planned last

    def to_storage(self) -> dict[str, Any]:
        return {"ratio": self.ratio, "burnt_s": self.burnt_s, "flow_c": self.flow_c, "ts": self.ts}

    @classmethod
    def from_storage(cls, raw: Any) -> BoilerReturn:
        if not isinstance(raw, dict):
            return cls()
        values = [raw.get("ratio"), raw.get("burnt_s"), raw.get("flow_c"), raw.get("ts")]
        if not all(_number(v) for v in values) or not 0.0 <= values[0] <= 1.0 or values[1] < 0.0:
            return cls()
        return cls(*(float(v) for v in values))


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def track(seen: BoilerReturn, now_ts: float, flow_c: float | None, return_c: float | None, burning: bool) -> BoilerReturn:
    """One cycle: the flow planned now (also while the heating is blocked), the return read, the burner for the heating."""
    gap = 0.0 if seen.ts is None else max(now_ts - seen.ts, 0.0)
    if not _number(flow_c) or flow_c < MIN_FLOW_C:
        return seen
    if seen.flow_c is None or gap > FLOW_HOLDS_S:
        smooth = flow_c
    else:
        smooth = flow_c + (seen.flow_c - flow_c) * math.exp(-gap / FLOW_FADE_S)
    seen = replace(seen, flow_c=smooth, ts=now_ts)
    if not burning or not 0.0 < gap <= MAX_GAP_S or not _number(return_c) or not ROOM_C <= return_c <= MAX_RETURN_C:
        return seen
    # a boiler at its smallest output overshoots a low flow: those minutes count as the flow itself, left out they
    # would make the return look cooler than it is
    ratio = min((return_c - ROOM_C) / (flow_c - ROOM_C), 1.0)
    burnt = seen.burnt_s + gap
    # the plain mean at first, so that the very first minutes of a cold circuit do not count for more than the rest
    weight = max(gap / burnt, 1.0 - math.exp(-gap / RATIO_FADE_S))
    old = ratio if seen.ratio is None else seen.ratio
    return replace(seen, ratio=old + (ratio - old) * weight, burnt_s=burnt)


def expected_return(seen: BoilerReturn, now_ts: float | None = None) -> float | None:
    """The return the boiler has, or would have, at the flow planned now; None before enough burning was watched, and
    with no flow planned for long."""
    if seen.ratio is None or seen.flow_c is None or seen.burnt_s < MIN_BURNT_S:
        return None
    if now_ts is not None and seen.ts is not None and now_ts - seen.ts > FLOW_HOLDS_S:
        return None
    return ROOM_C + seen.ratio * (seen.flow_c - ROOM_C)


def _above_reference(return_c: float) -> float:
    """What the curve adds to the efficiency at the reference return; negative for a warmer one, flat beyond its ends."""
    at = min(max(return_c, CURVE[0][0]), CURVE[-1][0])
    for (t0, e0), (t1, e1) in zip(CURVE, CURVE[1:], strict=False):
        if at <= t1:
            return e0 + (e1 - e0) * (at - t0) / (t1 - t0)
    return CURVE[-1][1]


def efficiency(typed: float, return_c: float | None) -> float:
    """The efficiency (Hs) at that return, `typed` without one; never raised above MAX_EFFICIENCY."""
    if return_c is None:
        return typed
    moved = typed + _above_reference(return_c)
    return moved if moved <= typed else max(min(moved, MAX_EFFICIENCY), typed)
