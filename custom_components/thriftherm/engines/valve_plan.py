"""What Thriftherm writes to a valve it drives directly, besides the room's setpoint (docs/PHASE13_VALVES.md §3, §10).

Pure logic, no Home Assistant import. The setpoint of a room's first valve goes the way of a room thermostat's
(engines/room_control.py: hand, reappearance, lead); this plans the rest for each valve:
* way a, the room temperature into the valve's input, with the sensor selection on it (valve_control.external_due);
* way b, the calibration offset, for a valve without an input (valve_control.offset_for);
* the setpoint of a room's further valves, the same as the first one's.

What is set at the valve itself is the truth (§5.2): its child lock, its own window detection, its schedule and its mode
are never written. The sensor selection is, unless a person chose the valve's own sensor. Written for Thriftherm; no code
of Better Thermostat (AGPL-3.0) is in here.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass, replace

from . import valve_control, valve_tpi
from .valve_caps import WAY_EXTERNAL, WAY_OFFSET, WAY_SETPOINT, ValveCaps, ValveQuirks, idle_open_pct
from .valve_control import Correction

# A valve showing an external value of about 0 lost it (a new start, 2026-11-13): written again at once. Not any other
# difference: a valve rounding to a step of its own was written every minute (review 2026-11-15)
LOST_BELOW_C = 0.05
# Switched on again after the window, a valve may show a setpoint of its own (forum 28.11.2026: a TRV602Z showed 35 °C, its
# fully open): for this long a setpoint nobody asked for in Home Assistant is its answer, no turn of the knob
SWITCHED_ON_GRACE_S = 180.0
SETPOINT_RESEND_S = 300.0  # a further valve not showing the room's setpoint gets the same one again after this
# Switched on again after the window, a valve still showing off gets the command again after SETPOINT_RESEND_S, this
# often in all: a command lost on the way must not leave it off for good, and a person's off right after the window is
# not overruled for good either (audit 2026-12)
BACK_ON_TRIES = 3
# What the TRVZB shows once it went back to its own sensor by itself (Phase B 2026-11-14): no choice of a person, it
# takes the room again 2 s after the next value
FELL_BACK = "remote_source_offline"

WAY_OWN_SENSOR = "own_sensor"  # the room reading is stale: the valve goes by its own sensor and the room's target
WAY_SETPOINT_ONLY = "setpoint"  # the valve takes a setpoint only (the correction of way c is not wired yet)
WAY_UNAVAILABLE = "unavailable"
WAY_OPENING = "opening"  # way d: Thriftherm's own controller sets the opening (engines/valve_tpi.py, a preview)
WAY_OFF = "off"  # switched off at the valve: the mode is the person's (§5.2)
WAY_WINDOW_OFF = "window_off"  # switched off by Thriftherm while the window is open (§5.1)


@dataclass(frozen=True)
class ValveView:
    """A valve as the adapter reads it."""

    caps: ValveCaps
    quirks: ValveQuirks = ValveQuirks()
    available: bool = True
    selection: str | None = None  # the state of its sensor selection (a select), or "on"/"off" of its sensor switch
    selection_by_person: bool = False  # a person set the selection last
    external_shown: float | None = None
    offset_shown: float | None = None
    offset_limits: tuple[float, float, float] = (-5.0, 5.0, 0.5)  # low, high, step of its offset
    shown_c: float | None = None  # the temperature its climate entity shows
    target_shown: float | None = None
    mode: str | None = None  # its hvac mode
    setpoint_step: float = 0.5  # the steps its setpoint goes in
    opening_shown: float | None = None  # the opening its opening entity has (way d)
    closing_shown: float | None = None  # what its closing entity has: how far it shuts at rest (`_shut_at_rest`)
    hvac_action: str | None = None  # what its climate entity says it does
    setpoint_limits: tuple[float, float] = (5.0, 30.0)  # the lowest and highest setpoint it takes
    hysteresis_k: float = 0.0  # it opens only this far below its setpoint (TRVZB temperature_accuracy), as a positive K
    force: str | None = None  # a way forced for a test (review 2026-11-15 item 6): "offset" or "setpoint"; None: the best


@dataclass(frozen=True)
class ValveMemory:
    external_c: float | None = None  # the room temperature last written to it
    external_ts: float | None = None
    correction: Correction = Correction()  # the damped difference of its own reading to the room's (way b)
    selection_before: str | None = None  # its sensor selection and its offset when Thriftherm first saw it (§7)
    offset_before: float | None = None
    setpoint_ts: float | None = None  # when a further valve was last sent the room's setpoint
    setpoint_c: float | None = None  # and which
    # a person chose the valve's own sensor; kept, as the person's context is gone after a restart (review 2026-11-15)
    selection_by_hand: bool = False
    opening_pct: float | None = None  # the opening last written (way d)
    opening_ts: float | None = None
    opening_before: float | None = None  # what it had when Thriftherm first set it (§7)
    # the opening we had set before the last write: shown still, that write did not arrive, it is no person's value
    opening_prev: float | None = None
    opened_ts: float | None = None  # when it was last seen open, or moved (§5.6)
    exercise_step: int = 0  # 1 to 4 while it is moved: open, shut, open, shut
    exercise_ts: float | None = None
    off_by_window: bool = False  # Thriftherm switched it off for an open window: switched on again once it is shut
    offset_forced: bool = False  # it got an offset while a test forced way b: back on way a it gets its offset of before
    # the mode it had when the window switched it off, given back once the window is shut (forum 28.11.2026: a TRV602Z
    # switched on with heat went fully open, 35 °C); None: heat
    mode_before_window: str | None = None
    switched_on_ts: float | None = None  # when Thriftherm last switched it on again after the window
    back_on_tries: int = 0  # how often that was sent since the window shut, while the valve still shows off
    closing_ts: float | None = None  # when its position at rest was last set to shut, or first seen shut
    closing_before: float | None = None  # what its closing number had when Thriftherm set it to shut (§7)
    closing_seen: bool = False  # it showed shut since: another value now is a person's
    closing_by_hand: bool = False  # a person set it not to shut fully: theirs, kept (a repair says so)
    # the opening it was left with as a pair with its position at rest, opened fully with it (`_shut_at_rest`, §7)
    opening_left: float | None = None
    opening_reset_ts: float | None = None  # when that was last sent, until the valve shows it
    # whether it was looked for such a pair; only once, an opening of 0 set later is a person's (issue #18)
    pair_checked: bool = False
    # the entities `hand_back` wrote as Thriftherm went, until it is back: what they show of that is no person's
    # (`_back_again`); GIVEN_BACK_ALL for a memory of a version that did not record them
    given_back: tuple[str, ...] = ()
    given_back_ts: float | None = None  # when Thriftherm was back at the valve; they are waited for from then

    def mode_back(self) -> str:
        """The mode it goes back to after the window."""
        return self.mode_before_window or "heat"

    def to_storage(self) -> dict:
        return {"external_c": self.external_c, "external_ts": self.external_ts,
                "correction": self.correction.to_storage(), "selection_before": self.selection_before,
                "offset_before": self.offset_before, "setpoint_ts": self.setpoint_ts, "setpoint_c": self.setpoint_c,
                "selection_by_hand": self.selection_by_hand, "opening_pct": self.opening_pct,
                "opening_ts": self.opening_ts, "opening_before": self.opening_before, "opening_prev": self.opening_prev,
                "opened_ts": self.opened_ts,
                "exercise_step": self.exercise_step, "exercise_ts": self.exercise_ts,
                "off_by_window": self.off_by_window, "offset_forced": self.offset_forced,
                "mode_before_window": self.mode_before_window, "switched_on_ts": self.switched_on_ts,
                "back_on_tries": self.back_on_tries,
                "closing_ts": self.closing_ts, "closing_before": self.closing_before,
                "closing_seen": self.closing_seen, "closing_by_hand": self.closing_by_hand,
                "opening_left": self.opening_left, "opening_reset_ts": self.opening_reset_ts,
                "pair_checked": self.pair_checked,
                "given_back": list(self.given_back), "given_back_ts": self.given_back_ts}

    @classmethod
    def from_storage(cls, data: object) -> ValveMemory:
        if not isinstance(data, dict):
            return cls()

        def number(key: str) -> float | None:
            value = data.get(key)
            ok = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
            return float(value) if ok else None

        selection = data.get("selection_before")
        # A memory of a version before 0.9.4 has no `given_back`: that version handed the valve back as Home Assistant
        # stopped for the update, and took what the valve showed afterwards for a person's. As handed back in all, and
        # a position at rest "by hand" is told anew (`_shut_at_rest` finds a person's again in the same cycle).
        older = "given_back" not in data
        given = data.get("given_back")
        given = tuple(e for e in given if isinstance(e, str)) if isinstance(given, list) else ()
        # ... and, restarted while it limited a valve, took the opening the valve was left with for a person's top:
        # fully open is the top again, as `_shut_at_rest` had set it
        top, was_left = number("opening_before"), number("opening_left")
        if older and top is not None and was_left is not None and abs(top - was_left) < 0.5:
            top = 100.0
        return cls(
            external_c=number("external_c"),
            external_ts=number("external_ts"),
            correction=Correction.from_storage(data.get("correction")),
            selection_before=selection if isinstance(selection, str) else None,
            offset_before=number("offset_before"),
            setpoint_ts=number("setpoint_ts"),
            setpoint_c=number("setpoint_c"),
            selection_by_hand=data.get("selection_by_hand") is True,
            opening_pct=number("opening_pct"),
            opening_ts=number("opening_ts"),
            opening_before=top,
            opening_prev=number("opening_prev"),
            opened_ts=number("opened_ts"),
            exercise_step=step if isinstance(step := data.get("exercise_step"), int) and 0 <= step <= 4 else 0,
            exercise_ts=number("exercise_ts"),
            off_by_window=data.get("off_by_window") is True,
            offset_forced=data.get("offset_forced") is True,
            mode_before_window=mode if isinstance(mode := data.get("mode_before_window"), str) else None,
            switched_on_ts=number("switched_on_ts"),
            back_on_tries=tries if isinstance(tries := data.get("back_on_tries"), int) and 0 <= tries <= BACK_ON_TRIES else 0,
            closing_ts=number("closing_ts"),
            closing_before=number("closing_before"),
            closing_seen=data.get("closing_seen") is True,
            closing_by_hand=data.get("closing_by_hand") is True and not older,
            opening_left=number("opening_left"),
            opening_reset_ts=number("opening_reset_ts"),
            pair_checked=data.get("pair_checked") is True,
            given_back=(GIVEN_BACK_ALL,) if older else given,
            given_back_ts=number("given_back_ts"),
        )


@dataclass(frozen=True)
class Write:
    entity_id: str
    domain: str
    service: str
    value: float | str
    # the memory fields this write stands for: sent, they are kept even where a later write of the same plan was not
    # (review 2026-11-18: the opening sent, the setpoint held back, and the whole memory went back to before)
    memo: tuple[str, ...] = ()

    def data(self) -> dict:
        if self.service == "set_hvac_mode":
            return {"entity_id": self.entity_id, "hvac_mode": self.value}
        if self.domain == "climate":
            return {"entity_id": self.entity_id, "temperature": self.value}
        if self.domain == "select":
            return {"entity_id": self.entity_id, "option": self.value}
        if self.domain == "switch":
            return {"entity_id": self.entity_id}
        return {"entity_id": self.entity_id, "value": self.value}


@dataclass(frozen=True)
class ValvePlan:
    valve: str
    way: str
    reason: str
    writes: tuple[Write, ...] = ()


def _select(caps: ValveCaps, view: ValveView, remote: bool) -> Write | None:
    """The write that puts the valve on the room's temperature (`remote`) or on its own sensor, None if it is there."""
    if caps.sensor_select:
        option = caps.remote_option if remote else caps.local_option
        if option is None or view.selection == option or (remote and view.selection == FELL_BACK):
            return None
        return Write(caps.sensor_select, "select", "select_option", option)
    if caps.sensor_switch:
        if view.selection is None or view.selection == ("on" if remote else "off"):  # nothing shown: nothing known
            return None
        return Write(caps.sensor_switch, "switch", "turn_on" if remote else "turn_off", "on" if remote else "off")
    return None


def _offset(
    view: ValveView, mem: ValveMemory, room_c: float | None, fresh: bool, now_ts: float
) -> tuple[Write | None, ValveMemory]:
    caps, sign = view.caps, -1.0 if view.quirks.offset_inverted else 1.0
    if caps.offset is None or view.offset_shown is None or not fresh or room_c is None or view.shown_c is None:
        return None, mem  # left as it stands (§3.1: it errs by what the difference drifts)
    own = valve_control.own_reading(view.shown_c, sign * view.offset_shown)
    c = valve_control.learn(mem.correction, own, room_c, now_ts)
    low, high, step = view.offset_limits
    offset, c = valve_control.offset_for(c, now_ts, step, low, high, inverted=view.quirks.offset_inverted)
    mem = replace(mem, correction=c)
    if abs(offset - view.offset_shown) < max(step, 0.1) / 2.0:
        return None, mem
    return Write(caps.offset, "number", "set_value", offset), mem


def hand_back(
    view: ValveView, mem: ValveMemory, target: float | None = None, ours_c: float | None = None
) -> tuple[Write, ...]:
    """What a valve driven directly gets back when Thriftherm goes (concept §7): its own sensor (way a), the offset it had
    before (way b), fully open where Thriftherm set its opening (way d), the position at rest it had where Thriftherm
    set it to shut (`_shut_at_rest`). Thriftherm's own states go as well (review
    2026-11-15, second round): switched on again where only the window had it off, and the room's `target` where it
    holds a setpoint of Thriftherm's own (`ours_c`, the last one sent: a margin, a correction, the frost limit) or the end
    of an exercise. A setpoint or an off of a person stays, the child lock is never touched. An unavailable valve gets
    nothing: it falls back by itself (TRVZB after 2 hours)."""
    if not view.available:
        return ()
    caps, writes = view.caps, []
    if mem.off_by_window and view.mode == "off":
        writes.append(Write(caps.climate, "climate", "set_hvac_mode", mem.mode_back()))
    shown = view.target_shown
    ours = mem.exercise_step or (ours_c is not None and shown is not None and abs(shown - ours_c) < 0.05)
    if target is not None and shown is not None and abs(shown - target) >= 0.05 and ours:
        writes.append(Write(caps.climate, "climate", "set_temperature", target))
    if (sensor := _select(caps, view, remote=False)) is not None:
        writes.append(sensor)
    if caps.offset and mem.offset_before is not None and view.offset_shown is not None and (
        abs(view.offset_shown - mem.offset_before) >= 0.05
    ):
        writes.append(Write(caps.offset, "number", "set_value", mem.offset_before))
    opened = view.opening_shown
    given = _opening_given_back(mem, opened) if caps.opening and opened is not None else None
    if given is not None and abs(opened - given) >= 0.5:
        writes.append(Write(caps.opening, "number", "set_value", given))
    left = idle_open_pct(caps, view.closing_shown)
    if mem.closing_before is not None and not mem.closing_by_hand and left is not None and left < 0.5 and (
        abs(mem.closing_before - view.closing_shown) >= 0.5
    ):
        writes.append(Write(caps.closing, "number", "set_value", mem.closing_before))
    return tuple(writes)


GIVEN_BACK_ALL = "*"


def handed_back(mem: ValveMemory, writes: Iterable[Write]) -> ValveMemory:
    """The memory of a valve the `writes` of `hand_back` went out for, kept for Thriftherm's return (`_back_again`);
    whether they arrived shows at the valve then. Added to what an earlier hand-back wrote and Thriftherm still waits
    for: a second one finds the valve as the first left it and writes nothing (third review 14.12.2026: back for one
    cycle between the two, the mark was gone)."""
    return replace(mem, given_back=tuple(sorted({*mem.given_back, *(w.entity_id for w in writes)})), given_back_ts=None)


def _was_given_back(given: tuple[str, ...], entity_id: str | None) -> bool:
    return entity_id is not None and (entity_id in given or GIVEN_BACK_ALL in given)


def _opening_given_back(mem: ValveMemory, opened: float | None = None) -> float | None:
    """The opening `hand_back` gives a valve, None for none. While an opening of Thriftherm's is on it: the person's top,
    or what it was left with where the top is fully open only because `_shut_at_rest` opened it. Else what it was left
    with, where it is still fully open (`opened`; not given: as if it were): another value is a person's and stays."""
    if mem.opening_ts is not None:
        top = _opening_back(mem)
        return mem.opening_left if mem.opening_left is not None and top >= 99.5 else top
    if mem.opening_left is not None and (opened is None or abs(opened - 100.0) < 0.5):
        return mem.opening_left
    return None


def _opening_back(mem: ValveMemory) -> float:
    """What an opening Thriftherm set goes back to: what the valve had before, the person's, or fully open."""
    return mem.opening_before if mem.opening_before is not None else 100.0


# Heating along (heat_call.join), a valve with an opening limit (TRVZB, TRVZBT: valve_opening_degree, shown as
# heating_valve_position) opens in part, by how little the room lacks of its own target (decided 16.11., "anteilig wie
# bei BT"): it takes the heat over the whole burner run instead of reaching its target at once and shutting. Stepless
# since 0.8.2 (decided 25.11., before: the two stages 30 and 60 %): in steps of ten points from 20 % to fully open, ten
# points for every 0.05 K the room lacks, 30 % at 0.1 K; from 0.45 K the valve is open as the person set it, as for a
# room that calls. The 20 % lie well above the TRVZB's 3 % below which it loses its calibration.
OPENING_STEP_PCT = 10.0
OPENING_LEAST_PCT = 20.0
JOIN_BASE_PCT = 10.0  # the opening of a room heating along: this ...
JOIN_PCT_PER_K = 200.0  # ... and this for each K it lacks
# As the own controller writes (valve_tpi.due): a smaller opening only once it lies this far below the one in force ...
OPENING_DOWN_PCT = valve_tpi.MIN_CHANGE_PCT
OPENING_HOLD_S = 600.0  # ... and this long after the last change; a larger one at once (the room falls behind)
OPENING_ANSWER_S = 300.0  # a valve showing another opening this long after ours: a person set it
OPENING_MEMO = ("opening_pct", "opening_ts", "opening_before", "opening_prev")


def _stepless(raw_pct: float, held_pct: float | None, held_ts: float | None, now_ts: float) -> float | None:
    """The opening limit for `raw_pct`, in steps of OPENING_STEP_PCT and OPENING_LEAST_PCT at least; None for open as the
    person set it.

    `held_pct` is the limit in force since `held_ts` (None: none yet). Either way `raw_pct` has to lie OPENING_DOWN_PCT
    off it (a need on the rounding edge flapped between two steps, live 25.11.2026); a larger one then comes at once, a
    smaller one not within OPENING_HOLD_S of the last change."""
    wanted = math.floor(raw_pct / OPENING_STEP_PCT + 0.5 + 1e-9) * OPENING_STEP_PCT
    wanted = min(max(wanted, OPENING_LEAST_PCT), 100.0)
    if held_pct is None:
        return None if wanted >= 100.0 else wanted
    if abs(raw_pct - held_pct) < OPENING_DOWN_PCT - 1e-6:
        return held_pct
    if wanted > held_pct:
        return None if wanted >= 100.0 else wanted
    if held_ts is not None and now_ts - held_ts < OPENING_HOLD_S:
        return held_pct
    return wanted


def join_opening(deficit_k: float, held_pct: float | None, held_ts: float | None, now_ts: float) -> float | None:
    """The opening limit for a room heating along `deficit_k` below its own target, None for open as the person set it
    (`_stepless`: larger at once, smaller ten points and ten minutes on)."""
    return _stepless(JOIN_BASE_PCT + JOIN_PCT_PER_K * deficit_k, held_pct, held_ts, now_ts)


# A room that calls but does not set the flow (0.8.2): the flow is another room's, a small radiator's, and higher than
# this room needs. Fully open its radiator gives off more than the room needs: it overshoots, shuts, and the boiler,
# which cannot go below its least output, cycles. The share of the radiator's output the room needs follows the
# radiator's law, (flow - room) ** 1.3, and is the opening its valve gets, stepless as for heating along. An opening is
# no share of the output (a valve half open passes more than half): whether the share as the opening throttles
# enough is measured (docs/auswertungen/2026-11-25-anteilige-oeffnung-messplan.md).
RADIATOR_EXPONENT = 1.3


def flow_share(own_flow_c: float, sent_flow_c: float, room_c: float) -> float | None:
    """The share of its radiator's output a room needs that would itself ask for `own_flow_c` while `sent_flow_c` is
    sent, 0 to 1; None where there is nothing to spare (it needs all that is sent, or the flow is no warmer than it)."""
    if sent_flow_c <= room_c + 1.0 or own_flow_c >= sent_flow_c - 1e-9:
        return None
    return (max(own_flow_c - room_c, 0.0) / (sent_flow_c - room_c)) ** RADIATOR_EXPONENT


# Only a room needing this much of its radiator or less is throttled (live 25.11.2026): a valve passes hardly less at
# 90 % than open, and a surplus of a few percent brings no room past its target (a towel radiator 1.5 degrees under
# another room's flow went to 90 % for nothing). Once throttled it opens fully again a step above it.
FLOW_MOST_PCT = 80.0


def flow_opening(share: float, held_pct: float | None, held_ts: float | None, now_ts: float) -> float | None:
    """The opening limit for a room needing `share` of its radiator's output (`flow_share`), None for open as the person
    set it; the steps and the calm of `join_opening`, at FLOW_MOST_PCT at most."""
    raw = 100.0 * share
    if held_pct is None and raw > FLOW_MOST_PCT + 1e-6:
        return None
    limit = _stepless(raw, held_pct, held_ts, now_ts)
    return None if limit is None or limit > FLOW_MOST_PCT else limit


def _opening_limit(
    view: ValveView, mem: ValveMemory, deficit_k: float | None, now_ts: float, share: float | None = None
) -> tuple[list[Write], ValveMemory]:
    """The opening limit of a room heating along `deficit_k` below its target (`join_opening`) or calling and needing
    `share` of what the flow gives (`flow_opening`), or the opening given back once neither holds.

    The value the valve had is the person's and the most it gets (a person's 60 % stays the top); it is remembered with
    the valve (persisted) and given back when the room calls, stops heating along, its window opens, the valve is
    exercised or Thriftherm goes (`hand_back`)."""
    caps = view.caps
    if not caps.opening or not view.quirks.opening_is_limit:
        return [], mem  # a position, not a limit (review 2026-11-18): the valve's own control keeps it
    shown = view.opening_shown
    ours = mem.opening_ts is not None
    if not ours and mem.opening_reset_ts is not None:
        # The valve does not show yet that it was opened fully (`_opening_reset`): no limit before it does. Both in
        # one cycle and both lost, the opening it was left with was taken for a person's top (review 14.12.2026).
        return [], mem
    again = False  # our last write did not arrive: it goes out once more
    if ours and shown is not None and mem.opening_pct is not None and abs(shown - mem.opening_pct) >= 0.5 and (
        now_ts - mem.opening_ts >= OPENING_ANSWER_S
    ):
        if mem.opening_prev is not None and abs(shown - mem.opening_prev) < 0.5:
            # still what we had set before (review 2026-11-18): the write was lost, no person's value
            again = True
        else:
            # not what we set, long after: a person's, the new top
            mem = replace(mem, opening_before=shown, opening_pct=shown, opening_prev=None)
    held = (mem.opening_pct, mem.opening_ts) if ours else (None, None)
    limit = None
    if shown is not None and deficit_k is not None:
        limit = join_opening(deficit_k, *held, now_ts)
    elif shown is not None and share is not None:
        limit = flow_opening(share, *held, now_ts)
    top = mem.opening_before if ours and mem.opening_before is not None else shown
    if limit is not None and top is not None:
        value = max(min(limit, top), view.quirks.min_opening_pct)
        if value < top - 0.5:
            if ours and mem.opening_pct == value:
                if not again:
                    return [], mem
                return [Write(caps.opening, "number", "set_value", value, OPENING_MEMO)], replace(mem, opening_ts=now_ts)
            prev = mem.opening_pct if ours else shown
            mem = replace(mem, opening_before=top, opening_pct=value, opening_ts=now_ts, opening_prev=prev)
            return [Write(caps.opening, "number", "set_value", value, OPENING_MEMO)], mem
    if not ours:
        return [], mem
    back = _opening_back(mem)
    if shown is not None and abs(shown - back) < 0.5:
        # it shows what it had: forgotten only now (review 2026-11-18: a give-back lost left it at 30 % for good)
        return [], replace(mem, opening_pct=None, opening_ts=None, opening_before=None, opening_prev=None)
    if mem.opening_pct == back and not again:
        return [], mem  # given back, waiting for its answer
    prev = mem.opening_prev if mem.opening_pct == back else mem.opening_pct
    write = Write(caps.opening, "number", "set_value", back, OPENING_MEMO)
    return [write], replace(mem, opening_pct=back, opening_ts=now_ts, opening_prev=prev)


CLOSING_MEMO = ("closing_ts", "closing_before", "closing_seen", "closing_by_hand", "opening_left", "opening_reset_ts",
                "pair_checked")
CLOSING_RESEND_S = 300.0  # a position at rest the valve did not take goes out again after this


def _shut_at_rest(view: ValveView, mem: ValveMemory, now_ts: float) -> tuple[list[Write], ValveMemory]:
    """The valve's position at rest set to shut where Thriftherm takes it over (reported 30.11.2026).

    A TRVZB shuts at its target only as far as its closing number says. An integration that drove it before and wrote
    that number with every opening leaves it wherever it was: the valve kept passing heat and its room overshot
    whenever another one made the boiler run. Set once, what it had remembered (`hand_back` gives it back). A value
    it shows after it was shut is a person's and stays (issues.py says so). Only for a valve whose numbers are known
    (`opening_is_limit`): another make's may mean something else."""
    left = idle_open_pct(view.caps, view.closing_shown)
    if left is None:
        return [], mem
    if left < 0.5:
        first = mem.closing_ts is None
        if first or not mem.closing_seen or mem.closing_by_hand:
            ts = now_ts if first else mem.closing_ts
            mem = replace(mem, closing_ts=ts, closing_seen=True, closing_by_hand=False)
        return _left_shut(view, mem, left, first, now_ts)
    if mem.closing_by_hand:
        return [], mem
    write = Write(view.caps.closing, "number", "set_value", view.caps.closing_shut_pct, CLOSING_MEMO)
    if mem.closing_ts is None:
        if not view.quirks.opening_is_limit:
            return [], mem
        mem = replace(mem, closing_ts=now_ts, closing_before=view.closing_shown, closing_seen=False)
        ours = mem.opening_ts is not None and mem.opening_before is not None
        mem = replace(mem, pair_checked=True)  # looked for here, and only here
        if _left_as_a_pair(view.caps, mem.opening_before if ours else view.opening_shown, left):
            if ours:
                # taken for the person's top when Thriftherm first limited the valve: the top is fully open now
                return [write], replace(mem, opening_left=mem.opening_before, opening_before=100.0)
            full = Write(view.caps.opening, "number", "set_value", 100.0, CLOSING_MEMO)
            return [write, full], replace(mem, opening_left=view.opening_shown, opening_reset_ts=now_ts)
        return [write], mem
    if mem.closing_seen or mem.closing_before is None or abs(view.closing_shown - mem.closing_before) >= 0.5:
        return [], replace(mem, closing_by_hand=True)
    if now_ts - mem.closing_ts < CLOSING_RESEND_S:
        return [], mem
    return [write], replace(mem, closing_ts=now_ts)  # still what it had: our write did not arrive


def _left_shut(
    view: ValveView, mem: ValveMemory, left: float, first: bool, now_ts: float
) -> tuple[list[Write], ValveMemory]:
    """A valve that shuts, looked for an opening left as a pair with that once: fully closed, 0 / 100, is a pair as well,
    and the valve never opened (issue #18). `first`: seen for the first time. A memory of a version that did not look
    (up to 0.9.7) is looked at once too, while no opening of Thriftherm's is on the valve; not one that had set the
    closing itself (`closing_before`), which looked for the pair then."""
    if mem.pair_checked or mem.closing_before is not None or not view.quirks.opening_is_limit:
        return [], mem
    if mem.opening_ts is not None:
        if not first or mem.opening_before is None:
            return [], mem  # looked at once the opening is off it
        mem = replace(mem, pair_checked=True)
        if _left_as_a_pair(view.caps, mem.opening_before, left):
            mem = replace(mem, opening_left=mem.opening_before, opening_before=100.0)
        return [], mem
    if view.opening_shown is None:
        return [], mem  # not known yet
    mem = replace(mem, pair_checked=True)
    if mem.opening_left is not None or not _left_as_a_pair(view.caps, view.opening_shown, left):
        return [], mem  # opened before, or a person's limit
    full = Write(view.caps.opening, "number", "set_value", 100.0, CLOSING_MEMO)
    return [full], replace(mem, opening_left=view.opening_shown, opening_reset_ts=now_ts)


def _back_again(
    view: ValveView, mem: ValveMemory, now_ts: float, own_controller: bool
) -> tuple[list[Write], ValveMemory]:
    """Thriftherm back at a valve it handed back (`mem.given_back`): Home Assistant was restarted, the entry switched on
    again, the room control back on active. Where the valve shows what `hand_back` wrote, that is Thriftherm's own, no
    person's, and is taken over again, once (reported 14.12.2026: after every restart the position at rest of the
    integration before was back, taken for a person's, and the valve did not shut; restarted while limited, the opening
    it was left with became the most it ever got). Any other value is a person's, as is that same value where
    `hand_back` did not write it.

    A value not known yet, or still the one Thriftherm had set, is waited for OPENING_ANSWER_S from the first cycle
    the valve runs again: the hand-back may be on its way (the room control left and taken back at once). No longer:
    one that never arrived must not make the value the valve had, set by a person months later, Thriftherm's own."""
    if not mem.given_back:
        return [], mem
    since = mem.given_back_ts if mem.given_back_ts is not None else now_ts
    if now_ts - since >= OPENING_ANSWER_S:
        return [], replace(mem, given_back=(), given_back_ts=since)
    caps, given_back = view.caps, mem.given_back
    writes: list[Write] = []
    waiting: list[str] = []
    if _was_given_back(given_back, caps.closing):
        left = idle_open_pct(caps, view.closing_shown)
        if left is None or left < 0.5:
            waiting.append(caps.closing)
        elif mem.closing_seen and not mem.closing_by_hand and mem.closing_before is not None and (
            abs(view.closing_shown - mem.closing_before) < 0.5
        ):
            # shut again, without looking for a pair anew: `_shut_at_rest` sends it once more if it does not arrive
            writes.append(Write(caps.closing, "number", "set_value", caps.closing_shut_pct, CLOSING_MEMO))
            mem = replace(mem, closing_ts=now_ts, closing_seen=False)
    shown, given = view.opening_shown, _opening_given_back(mem)
    if _was_given_back(given_back, caps.opening) and given is not None:
        ours = mem.opening_ts is not None
        set_by_us = mem.opening_pct if ours else 100.0
        if shown is not None and set_by_us is not None and abs(shown - given) < 0.5 and abs(shown - set_by_us) < 0.5:
            pass  # what Thriftherm set is what it was given back: nothing to take over again
        elif shown is not None and abs(shown - given) < 0.5:
            # It shows what it was given back, so Thriftherm's opening is off it: forgotten, and limited or driven
            # afresh from there. Not kept as a write that was lost: the next one lost made the value a person's top.
            left_open = mem.opening_left is not None and abs(given - mem.opening_left) < 0.5 and (
                not ours or _opening_back(mem) >= 99.5
            )
            mem = replace(mem, opening_pct=None, opening_ts=None, opening_before=None, opening_prev=None)
            if left_open and not own_controller:  # the controller's own opening goes out in this cycle anyway (way d)
                # opened fully with its position at rest (`_shut_at_rest`), and so again: `_opening_reset` takes the
                # opening still shown for fully open and sends this once more if it does not arrive
                writes.append(Write(caps.opening, "number", "set_value", 100.0, CLOSING_MEMO))
                mem = replace(mem, opening_reset_ts=now_ts)
        elif shown is None or (set_by_us is not None and abs(shown - set_by_us) < 0.5):
            waiting.append(caps.opening)
    return writes, replace(mem, given_back=tuple(waiting), given_back_ts=since)


def _left_as_a_pair(caps: ValveCaps, opening: float | None, left_open_pct: float) -> bool:
    """The valve's opening and its position at rest were written as one position (4.12.2026): it stays as far open at
    rest as it opens at most, below fully. An integration driving the valve by its position leaves it so (a TRVZB's
    closing degree = 100 − its opening, a TRVZBT's position at rest = its opening). An opening below full of a valve
    that shuts, or beside another position at rest, is a person's limit."""
    if not caps.opening or caps.opening == caps.closing or opening is None or opening >= 99.5:
        return False
    return abs(opening - left_open_pct) < 1.0


def _opening_reset(view: ValveView, mem: ValveMemory, now_ts: float) -> tuple[list[Write], ValveView, ValveMemory]:
    """While the valve still shows the opening it was left with (`_shut_at_rest` opened it fully): the view as fully
    open, so the opening left is no person's top for a limit, and the write once more after CLOSING_RESEND_S. Over
    once it shows anything else (it arrived, or a person set theirs) or Thriftherm set a limit since. An opening not
    known is no answer: the reset stays pending."""
    if mem.opening_reset_ts is None:
        return [], view, mem
    shown = view.opening_shown
    if mem.opening_ts is not None or mem.opening_left is None:
        return [], view, replace(mem, opening_reset_ts=None)
    if shown is None:
        return [], view, mem
    if abs(shown - mem.opening_left) >= 0.5:
        return [], view, replace(mem, opening_reset_ts=None)
    view = replace(view, opening_shown=100.0)
    if now_ts - mem.opening_reset_ts < CLOSING_RESEND_S:
        return [], view, mem
    full = Write(view.caps.opening, "number", "set_value", 100.0, CLOSING_MEMO)
    return [full], view, replace(mem, opening_reset_ts=now_ts)


UNANSWERED_FIRST_S = 300.0  # a value a valve did not take goes out again at once, then after this ...
UNANSWERED_MAX_S = 3600.0  # ... doubling up to this


def unanswered_wait_s(times: int) -> float:
    """How long the same write waits after it went out `times` times without the valve showing it."""
    if times <= 1:
        return 0.0
    return min(UNANSWERED_FIRST_S * 2 ** (times - 2), UNANSWERED_MAX_S)


END_MARGIN_K = 0.2  # a direct valve stays open this far past where the room's call ends


def direct_on_top(wants_heat: bool, hysteresis_k: float, end_above_k: float, step: float = 0.0) -> float:
    """What a valve driven directly gets above the room's target (review 2026-11-15 §3.4, one rule for three numbers).

    While the room wants heat (it calls, or heats along) the valve's setpoint stands safely above where it shuts: its own
    threshold, and where the call ends (`end_above_k` above the target, negative below) + END_MARGIN_K, the larger.
    Otherwise the target. An end above the target with a smaller threshold shut the valve before the call ended, and the
    boiler heated against it (§3.8). The lead of a room thermostat is no number of its own here.
    """
    if not wants_heat:
        return 0.0
    on_top = max(hysteresis_k, end_above_k + END_MARGIN_K, 0.0)
    if step > 0.0:
        on_top = math.ceil(on_top / step - 1e-6) * step  # rounded down, the margin would be lost in the valve's step
    return round(on_top, 2)


def on_top_while_calling(lead_k: float, hysteresis_k: float) -> float:
    """What a calling room's valve gets above the target: the larger of the lead and its own threshold, not the sum.

    A valve opens `hysteresis_k` below its setpoint: at target + max it opens at the target or above, so at every call
    (the call begins 0.3 K below), and the lead alone does that once it is at least the threshold. The sum (decided
    2026-11-15: "doppelt gemoppelt") let a room heating along overshoot by nearly 1 K.
    """
    return max(lead_k, hysteresis_k)


EXERCISE_STEPS = ("open", "shut", "open", "shut")
# each step held at least this long: past the minute a setpoint is held before the next (room_control.MIN_RESEND_S), or a
# step could go by unsent (review 2026-11-15)
EXERCISE_STEP_S = 90.0
OPENED_NOTED_S = 3600.0  # an open valve is noted anew at most this often: the store is not written every cycle


def exercise(
    view: ValveView, mem: ValveMemory, now_ts: float, may_start: bool = True
) -> tuple[str | None, ValveMemory]:
    """The valve exercise (§5.6): a valve that did not open for `quirks.exercise_s` is opened and shut twice.

    Returns the step to hold now ("open", "shut") or None. Each step lasts at least EXERCISE_STEP_S (a cycle). One that
    is due begins only while `may_start` (its motor is heard: in the day); one begun runs to its end.
    """
    if not view.available or view.mode == "off":
        return None, mem
    if mem.exercise_step:
        if mem.exercise_ts is not None and now_ts - mem.exercise_ts < EXERCISE_STEP_S:
            return EXERCISE_STEPS[mem.exercise_step - 1], mem
        if mem.exercise_step >= len(EXERCISE_STEPS):
            return None, replace(mem, exercise_step=0, exercise_ts=None)
        step = mem.exercise_step + 1
        mem = replace(mem, exercise_step=step, exercise_ts=now_ts)
        if step == len(EXERCISE_STEPS):
            mem = replace(mem, opened_ts=now_ts)
        return EXERCISE_STEPS[step - 1], mem
    # the opening entity of a TRVZB is its limit (100 % from the factory): open only where Thriftherm set it (way d)
    ours_open = mem.opening_ts is not None and (mem.opening_pct or 0.0) > view.quirks.min_opening_pct
    opened = view.hvac_action == "heating" or ours_open or (
        view.quirks.unreliable_hvac_action and view.target_shown is not None and view.shown_c is not None
        and view.target_shown >= view.shown_c + 0.5
    )
    if mem.opened_ts is None or (opened and now_ts - mem.opened_ts >= OPENED_NOTED_S):
        return None, replace(mem, opened_ts=now_ts)
    if opened:
        return None, mem
    if now_ts - mem.opened_ts < view.quirks.exercise_s or not may_start:
        return None, mem
    return EXERCISE_STEPS[0], replace(mem, exercise_step=1, exercise_ts=now_ts)


def _own_by_hand(view: ValveView, mem: ValveMemory) -> bool:
    own = view.selection is not None and view.selection in (view.caps.local_option, "off")
    return own and (view.selection_by_person or mem.selection_by_hand)


def _ways(view: ValveView) -> tuple[str, ...]:
    """The valve's ways (ValveCaps.ways), less the better ones while a test forces a worse one it has (item 6)."""
    ways = view.caps.ways()
    if view.force == WAY_OFFSET and WAY_OFFSET in ways:
        return tuple(w for w in ways if w != WAY_EXTERNAL)
    if view.force == WAY_SETPOINT and WAY_SETPOINT in ways:
        return (WAY_SETPOINT,)
    return ways


def _way_c(view: ValveView, mem: ValveMemory) -> bool:
    """The valve takes a setpoint only: neither the room's temperature (or a person chose its own sensor) nor an offset."""
    ways = _ways(view)
    if not view.caps.measures or WAY_OFFSET in ways:
        return False
    return WAY_EXTERNAL not in ways or _own_by_hand(view, mem)


def setpoint_correction(
    view: ValveView, mem: ValveMemory, room_c: float | None, room_fresh: bool, target: float, now_ts: float
) -> tuple[float, ValveMemory]:
    """Way c (§3.1): how far the valve's setpoint lies off the room's `target`, its own reading less the room's, damped.

    The fallback for every valve that shows a current temperature and takes neither the room's temperature nor an
    offset. 0 without a fresh room reading: the valve goes by its own sensor and the room's target.
    """
    if not view.available or not _way_c(view, mem) or not room_fresh or room_c is None or view.shown_c is None:
        return 0.0, mem
    c = valve_control.learn(mem.correction, view.shown_c, room_c, now_ts)
    setpoint, c = valve_control.corrected_setpoint(c, target, room_c, now_ts, view.setpoint_step)
    return round(setpoint - target, 2), replace(mem, correction=c)


def plan(
    view: ValveView,
    mem: ValveMemory,
    room_c: float | None,
    room_fresh: bool,
    now_ts: float,
    setpoint: float | None = None,
    target: float | None = None,
    opening: float | None = None,
    exercise: str | None = None,
    setpoint_limits: tuple[float, float] = (5.0, 30.0),
    window_off: bool = False,
    room_sensor: bool = True,
    window_open: bool = False,
    join_deficit_k: float | None = None,
    flow_share: float | None = None,
) -> tuple[ValvePlan, ValveMemory]:
    """What to write to one valve now and what to remember of it.

    `room_c` is the room's temperature and `room_fresh` whether it may go to a valve (valve_control.external_fresh).
    `setpoint` is the room's setpoint for a further valve of the room, None for the first one, whose setpoint is sent as a
    room thermostat's; `target` is the room's own target, from which a further valve on way c gets its correction.
    `opening` is the opening Thriftherm's own controller asks for in a room set to it (way d), None otherwise. Only the
    opening is written, never the position the valve takes once its own sensor reaches the target: that is the net.
    `exercise` is a step of the valve exercise ("open", "shut"): a further valve gets the end of `setpoint_limits`, one on
    the own controller the full opening or none. `window_off`: the room's window is open past its delay and the valves
    are to be off (§5.1, the default since 2026-11-15); switched on again once it is shut. An off of a person stays.
    `join_deficit_k`: the room heats along (heat_call.join) this far below its own target, None otherwise: a valve with
    an opening limit opens in part (`_opening_limit`), on every other way only. `flow_share`: the room calls, another
    room sets the flow, and this one needs that share of its radiator's output (`flow_share`), None otherwise: the same
    limit, by the share.
    """
    caps = view.caps
    if not view.available:
        # A person's choice outlasts a radio gap or a restart of Home Assistant (final review #8): only a new start of
        # the valve, which shows its input at 0, takes it (below).
        return ValvePlan(caps.climate, WAY_UNAVAILABLE, "valve_unavailable"), mem
    if mem.selection_by_hand and view.external_shown is not None and abs(view.external_shown) < LOST_BELOW_C:
        # back from a new start (a change of batteries) it shows its own sensor without anyone having chosen it
        mem = replace(mem, selection_by_hand=False)
    if window_off:
        # an opening in part goes back as well: open as it was once the window is shut
        # not while a hand-back is still to be told from a person's value (`_back_again`): it gave the opening back
        back, mem = _opening_limit(view, mem, None, now_ts) if opening is None and not mem.given_back else ([], mem)
        if view.mode == "off":
            return ValvePlan(caps.climate, WAY_WINDOW_OFF, "window_open_off", tuple(back)), replace(mem, back_on_tries=0)
        off = Write(caps.climate, "climate", "set_hvac_mode", "off")
        before = view.mode if view.mode and view.mode != "heat" else None
        mem = replace(mem, off_by_window=True, mode_before_window=before, back_on_tries=0)
        return ValvePlan(caps.climate, WAY_WINDOW_OFF, "window_open_off", (off, *back)), mem
    back_on: list[Write] = []
    if mem.off_by_window:
        # The off of the window is forgotten only once the valve shows it is on again: forgotten with the command, a
        # command that did not arrive left it off for good, taken for a person's off (audit 2026-12).
        first = mem.back_on_tries == 0
        due = first or mem.switched_on_ts is None or now_ts - mem.switched_on_ts >= SETPOINT_RESEND_S
        if view.mode != "off" or (due and mem.back_on_tries >= BACK_ON_TRIES):
            mem = replace(mem, off_by_window=False, mode_before_window=None, back_on_tries=0)
        else:
            if due:
                # the try counts once it went out, whatever becomes of the plan's other writes (`Write.memo`)
                memo = ("switched_on_ts", "back_on_tries")
                back_on.append(Write(caps.climate, "climate", "set_hvac_mode", mem.mode_back(), memo))
                mem = replace(mem, switched_on_ts=now_ts, back_on_tries=mem.back_on_tries + 1)
            view = replace(view, mode=mem.mode_back())
    if view.mode == "off":
        return ValvePlan(caps.climate, WAY_OFF, "valve_off"), mem
    if mem.selection_before is None and view.selection is not None and view.selection != FELL_BACK:
        mem = replace(mem, selection_before=view.selection)
    if mem.offset_before is None and view.offset_shown is not None:
        mem = replace(mem, offset_before=view.offset_shown)

    out: list[Write] = back_on
    again, mem = _back_again(view, mem, now_ts, opening is not None)
    shut, mem = _shut_at_rest(view, mem, now_ts)
    full, view, mem = _opening_reset(view, mem, now_ts)
    out.extend((*again, *shut, *full))
    ways = _ways(view)
    if WAY_EXTERNAL in caps.ways() and WAY_EXTERNAL not in ways:
        # forced off the room's temperature for a test: on its own sensor, or it held the last value it got
        on_room = view.selection is not None and view.selection in (caps.remote_option, "on", FELL_BACK)
        if on_room and (switch := _select(caps, view, remote=False)):
            out.append(switch)
    own = view.selection is not None and view.selection in (caps.local_option, "off")
    own_by_hand = _own_by_hand(view, mem)
    if own_by_hand != mem.selection_by_hand and (own_by_hand or not own):
        mem = replace(mem, selection_by_hand=own_by_hand)
    if WAY_EXTERNAL in ways and not own_by_hand:
        if mem.offset_forced and caps.offset and mem.offset_before is not None and view.offset_shown is not None:
            # back from a forced offset (item 6): the offset it had, once; one a person sets afterwards is theirs
            if abs(view.offset_shown - mem.offset_before) >= 0.05:
                out.append(Write(caps.offset, "number", "set_value", mem.offset_before))
            mem = replace(mem, offset_forced=False, correction=replace(mem.correction, applied_k=None, applied_ts=None))
        if room_fresh and room_c is not None:
            way, reason = WAY_EXTERNAL, "room_temperature_to_valve"
            value = valve_control.external_due(mem.external_c, mem.external_ts, room_c, now_ts)
            lost = (
                mem.external_c is not None and abs(mem.external_c) >= LOST_BELOW_C
                and view.external_shown is not None and abs(view.external_shown) < LOST_BELOW_C
            )
            # back on its own sensor by itself (FELL_BACK): it takes the room again on the next value (Phase B)
            if value is None and (lost or view.selection == FELL_BACK):
                value = round(room_c, 1)
            if value is not None:
                out.append(Write(caps.external_temperature, "number", "set_value", value, ("external_c", "external_ts")))
                mem = replace(mem, external_c=value, external_ts=now_ts)
            if (switch := _select(caps, view, remote=True)) is not None:
                out.append(switch)
        else:
            # no dead value for the valve to hold (§3.3): it goes by its own sensor until the room reports again
            way, reason = WAY_OWN_SENSOR, "room_reading_stale" if room_sensor else "no_room_sensor"
            on_room = view.selection is not None and view.selection in (caps.remote_option, "on")
            if on_room and (switch := _select(caps, view, remote=False)):
                out.append(switch)
    elif WAY_OFFSET in ways:
        way, reason = WAY_OFFSET, "own_sensor_by_hand" if own_by_hand else "offset_to_room"
        write, mem = _offset(view, mem, room_c, room_fresh, now_ts)
        if write is not None:
            out.append(write)
            if view.force == WAY_OFFSET and WAY_EXTERNAL in caps.ways():
                mem = replace(mem, offset_forced=True)
    else:
        way, reason = WAY_SETPOINT_ONLY, "own_sensor_by_hand" if own_by_hand else "setpoint_only"

    # not learned while the window is open: cold air at the room sensor (as for the first valve; final review #7)
    if exercise is None and setpoint is not None and target is not None and _way_c(view, mem) and not window_open:
        correction, mem = setpoint_correction(view, mem, room_c, room_fresh, target, now_ts)
        setpoint = round(setpoint + correction, 2)
    own_controller = opening is not None  # way d: its opening is the controller's, not a limit of heating along
    if exercise is not None and opening is not None and caps.opening:
        end = 100.0 if exercise == "open" else max(0.0, view.quirks.min_opening_pct)
        value = None if end == mem.opening_pct else end
        if value is not None:
            out.append(Write(caps.opening, "number", "set_value", value))
            mem = replace(mem, opening_pct=value, opening_ts=now_ts)
        opening = None  # the exercise in place of the controller
        way, reason = WAY_OPENING, "valve_exercise"
    if exercise is not None and setpoint is not None:
        setpoint = setpoint_limits[1] if exercise == "open" else setpoint_limits[0]
    if not own_controller:
        # Heating along, in part; else back to what it had. Also no more on way d (a room stored with it, saved as
        # Automatic): open as before, its own control is the net (review 2026-11-15, second round #3: left at 3 % the
        # room hardly heated). An exercise gets it open as it was, as does a room that calls.
        limited = exercise is None and not window_open
        limit_writes, mem = _opening_limit(
            view, mem, join_deficit_k if limited else None, now_ts, flow_share if limited else None
        )
        out.extend(limit_writes)
    if opening is not None and caps.opening:
        value = valve_tpi.due(opening, mem.opening_pct, mem.opening_ts, now_ts, view.quirks.min_opening_pct)
        if mem.opening_before is None and view.opening_shown is not None:
            mem = replace(mem, opening_before=view.opening_shown)
        way, reason = WAY_OPENING, "own_controller"
        if value is not None:
            out.append(Write(caps.opening, "number", "set_value", value))
            mem = replace(mem, opening_pct=value, opening_ts=now_ts)
    if setpoint is not None:
        # within its range and in its steps (final review #5): refused out of range, the plan waited; in other steps the
        # value never shown was sent anew every few minutes
        low, high = view.setpoint_limits
        setpoint = min(max(setpoint, low), high)
        if view.setpoint_step > 0:
            setpoint = round(round(setpoint / view.setpoint_step) * view.setpoint_step, 2)
    differs = setpoint is not None and (view.target_shown is None or abs(view.target_shown - setpoint) > 0.05)
    # a new setpoint at once (review 2026-11-15: a window open two minutes after a change), the same one again later
    new = setpoint != mem.setpoint_c
    if differs and (new or mem.setpoint_ts is None or now_ts - mem.setpoint_ts >= SETPOINT_RESEND_S):
        out.append(Write(caps.climate, "climate", "set_temperature", setpoint))
        mem = replace(mem, setpoint_ts=now_ts, setpoint_c=setpoint)
    return ValvePlan(caps.climate, way, reason, tuple(out)), mem
