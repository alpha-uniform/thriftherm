"""The shortfall option "air conditioner pushes first": the setpoint follows the room, and the boiler helps later.

A split unit measures the warm air at its own coil or ceiling, so it stops itself while the room is still cold: seen
in use on a multi-split, own reading 21.5 °C with the room at 18.4 and its target 20, stopped after five minutes. The
distance between the two readings is no constant either (1-2 degrees at rest, 4-5 after twenty minutes of heating), so no
fixed correction hits it.

One rule for every unit: the setpoint is the reading the unit shows plus what the room lacks by its own sensor, plus a slow
push (a PI term as in Versatile Thermostat, gentle). Reading and setpoint move together, so the unit runs on while the room
is short, and slows down as the room gets there. A unit that stops itself all the same is set a little further above.

What differs between units and their rooms is only how hard it pushes (`LEVELS`): how far above its reading the setpoint is
held, at least and at most. A strong unit in a small room needs little. One whose reading is taken away from its own
thermostat (an infrared bridge in the air stream) needs more: 90 runs of one in autumn and winter lasted 40 minutes in the
middle with the setpoint 1.5 to 4 above, 4 minutes nearer and 8 further.

Pure logic, no Home Assistant import. One step every `STEP_S`.
"""

from __future__ import annotations

from .room import PACE_MIN_SPAN_S, TREND_WINDOW_S, trend_k_per_h

STEP_S = 600.0
KP = 0.3
KI = 0.05  # per step
PUSH_MAX_K = 2.0
# How hard it pushes: the setpoint above the reading, at least until the room is warm and at most.
LEVELS = {"soft": (0.5, 1.0), "normal": (0.5, 2.0), "medium": (1.0, 2.5), "strong": (1.5, 3.0), "very_strong": (3.0, 3.5)}
START_ABOVE_K = 1.0  # standing with a room short: at least this far above its reading it starts
STOPPED_MORE_K = 0.5  # further above after each stop of its own in this run, up to ...
ABOVE_MAX_K = 4.0  # ... this: further up a unit runs at full power and stops as well (seen in use), so it comes down
WARM_K = 0.5  # a room this far above its target is warm, and the unit rests (heat_pump_control.REST_ABOVE_K)
NEARLY_K = 0.3  # stopped by itself with the room no further below its target than this: it rests, too
NEARLY_S = 45.0  # ... seen at the next look, a minute later: its own pause may last three only (seen in a test)
SHORT_K = 0.2  # a room this far below its target is short (heat_pump_control.LAG_BELOW_K)
IDLE_W = 100.0  # the outdoor unit draws less: no compressor runs (a resting split draws 5-30 W, its least speed 200 W and more)
METER_GONE_S = 300.0  # no reading of the meter for this long: as with no meter; until then its last one holds
IDLE_S = 600.0  # drawing so little this long: it stopped itself
STOPPED_S = 120.0  # ... after it ran in this very run: known this soon
CHANGE_MIN_K = 0.75  # nearer to the setpoint it has nothing is sent: a unit in whole degrees would flip between two, a beep each
START_BELOW_K = 0.5  # a unit at rest or off starts once a room is this far below its target: fewer, longer runs
NEAR_K = 0.75  # the setpoint has come this much nearer than it is held, or its reading has reached it: set anew ...
RISE_S = 180.0  # ... this soon, before it stops itself
CUT_RUN_S = 600.0  # a warm room ends the minimum run from here on ...
TOO_WARM_K = 0.7  # ... once it is this far above its target (seen in use: it still climbs 0.4 after the stop)
# Where the compressor runs on for another unit anyway, a unit rests this far above the target and after this time already.
SHARED_REST_K, SHARED_RUN_S = 0.2, 300.0
RADIATOR_BELOW_K = 2.0  # the radiators of a room its unit heats stay this far below its target
HELP_AFTER_S = 1800.0  # a room lagging this long although it is pushed: the boiler helps
JUDGED_FROM_S = 1200.0  # how fast a room rises in a run is told from two readings in it, at least this far apart
SILENT_WAIT_S = 3600.0  # ... and without one after this: a sensor may speak every half hour only, or from 0.3 degrees on
FAR_BELOW_K = 1.0  # so does a room this far below its target ...
FAR_WAIT_S = 3600.0  # ... that needs longer than this at the pace it rises now (seen in use: 2 degrees short for hours)


def rise_since(history: tuple[tuple[float, float], ...], since_ts: float | None, now_ts: float) -> float | None:
    """How fast a room rises since its unit's run began, in K/h; None: not to be told yet.

    Its own trend reaches back 90 minutes: a room that had cooled down on its setback was "still falling" half an hour into
    a run that warmed it, and the boiler came although the unit managed (seen in use)."""
    if since_ts is None or now_ts - since_ts < PACE_MIN_SPAN_S:
        return None
    begin = max(since_ts, now_ts - TREND_WINDOW_S)
    points = [(ts, value) for ts, value in history if ts >= begin]
    told = [new for old, new in zip(points, points[1:], strict=False) if new[1] != old[1]]  # what its sensor said since then
    if told and told[-1][0] - told[0][0] >= JUDGED_FROM_S:
        # Up to its newest reading: standing still between two of them says nothing. The value the run began with may be half an
        # hour old and the room colder by then (seen in a test): from the first one said in the run, if that is more.
        newest = told[-1]
        return max((newest[1] - value) / (newest[0] - ts) * 3600.0 for ts, value in (points[0], told[0]))
    if now_ts - since_ts < SILENT_WAIT_S:
        return None
    return trend_k_per_h(history, now_ts, now_ts - begin, PACE_MIN_SPAN_S)


def from_reading(
    short_k: float, own: float, summed: float, standing: bool, level: str = "normal", more_k: float = 0.0
) -> tuple[float, float]:
    """The setpoint from the reading the unit shows and the push summed up so far; `short_k`: target minus room, `level`: how
    hard it pushes, `more_k`: what the stops of its own in this run have added."""
    least, most = LEVELS.get(level, LEVELS["normal"])
    if not standing:  # held while the unit stands: what the room lacks then is not the push's to make up
        summed = max(min(summed + KI * short_k, PUSH_MAX_K), -PUSH_MAX_K)
    if short_k <= -SHORT_K:
        summed = min(summed, 0.0)  # too warm: nothing is left of the push
    push = max(min(KP * short_k + summed, PUSH_MAX_K), -PUSH_MAX_K)
    if standing and short_k >= SHORT_K:
        least = max(least, START_ABOVE_K)
    return own + min(max(min(short_k + push, most), least) + more_k, ABOVE_MAX_K), summed


def too_near(setpoint: float, own: float, level: str, more_k: float) -> bool:
    """Whether its reading has come so near to the setpoint that the unit soon stops itself."""
    least = LEVELS.get(level, LEVELS["normal"])[0]
    return round(setpoint - own, 2) <= max(least + more_k - NEAR_K, 0.0)
