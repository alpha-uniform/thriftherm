"""Room control: hand the room targets to the room thermostats.

Pure logic, no Home Assistant import. The room thermostat (Better Thermostat,
Versatile Thermostat or a plain climate entity) keeps doing the local work
(external room sensor, window contacts, valve calibration); this module only
decides which setpoint each room thermostat should have.

Principles
* Only the target temperature is written. The thermostat's mode stays with
  the user and the room thermostat: a thermostat that is "off" (summer) is
  left alone.
* A setpoint is sent when it differs from the thermostat by more than
  rounding, at most once a minute; an unconfirmed setpoint is retried after
  five minutes. It stays within what the thermostat accepts.
* A manual change on the thermostat (after our value had been confirmed)
  becomes a temporary override in the integration instead of being fought.
  A change asked for in Home Assistant by a person or an automation is
  deliberate and becomes one at once, confirmed or not.
* A target the thermostat applies by itself (Versatile Thermostat with an open
  window, shedding load or in safety mode) is neither a manual change nor
  written against: the thermostat restores the requested target afterwards.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from ..const import (
    CTRL_ACTIVE,
    CTRL_OFF,
    ROOM_LEAD_MAX_K,
    ROOM_PLAN_DISABLED,
    ROOM_PLAN_HANDS_OFF,
    ROOM_PLAN_HOLD,
    ROOM_PLAN_SET,
)
from . import hand
from .common import as_float, round_half
from .valve_control import CORRECTION_MAX_K, CORRECTION_MIN_K
from ..models import RoomCommand, RoomResult, SettingChange

TOLERANCE_K = 0.25
# A setpoint of ours given up before the thermostat answered it (a run stopped and started again, a target back within
# seconds): its answer may still come this long after, and is no turn by hand (night of 2026-12-01)
LATE_ANSWER_S = 120.0
ANSWER_WITHIN_K = 1.0  # a thermostat's own rendering of a setpoint lies this close to it (its step, its limit by a step)
MIN_RESEND_S = 60.0
RETRY_UNCONFIRMED_S = 300.0
SETPOINT_MIN = 5.0
SETPOINT_MAX = 30.0


@dataclass(frozen=True)
class RoomCtrlMemory:
    last_sent_target: float | None = None
    last_sent_ts: float | None = None
    confirmed: bool = False  # the thermostat reported our last value back
    thermostat_before_send: float | None = None  # what the thermostat showed when we sent
    # What the thermostat showed in answer to our setpoint when that was something else: its own
    # step or limit (21.5 sent, 22 shown). It counts as our setpoint until the next one is sent.
    answered_with: float | None = None
    # When the thermostat was first sent a setpoint it has not answered since: retries and a new
    # target keep it. A thermostat that does not answer for long is silent (room.THERMOSTAT_UNANSWERED_S).
    pending_since_ts: float | None = None
    # How far the last setpoint sent lay above the room's own (the lead, docs/PHASE13_VALVES.md §6). A turn by hand is
    # a wish for the room: the override it becomes is what the thermostat shows less this (`without_extra`).
    sent_extra_k: float = 0.0
    # the extra of the setpoint before the last one: while ours is unconfirmed the thermostat still shows that one, and a
    # turn of its knob is relative to it (review 2026-11-13)
    extra_before_send: float = 0.0
    thermostat: str | None = None  # whose memory this is (the room's climate entity when it was written)
    # The part of `sent_extra_k` that is the correction of a valve driven directly (way c, docs/PHASE13_VALVES.md §3.1):
    # the lead is the rest. A turn by hand is taken without either.
    sent_correction_k: float = 0.0
    # Our setpoint before the last, sent and given up before the thermostat answered it (LATE_ANSWER_S)
    withdrawn_target: float | None = None

    def to_storage(self) -> dict:
        # Kept over a restart so the rate limit still holds. A setpoint that differs after a restart
        # is no manual change by itself: the coordinator asks for a change it saw.
        return {
            "last_sent_target": self.last_sent_target,
            "last_sent_ts": self.last_sent_ts,
            "confirmed": self.confirmed,
            "thermostat_before_send": self.thermostat_before_send,
            "answered_with": self.answered_with,
            "pending_since_ts": self.pending_since_ts,
            "sent_extra_k": self.sent_extra_k,
            "extra_before_send": self.extra_before_send,
            "thermostat": self.thermostat,
            "sent_correction_k": self.sent_correction_k,
            "withdrawn_target": self.withdrawn_target,
        }

    @classmethod
    def from_storage(cls, data: dict | None) -> RoomCtrlMemory:
        if not isinstance(data, dict):
            return cls()
        return cls(
            last_sent_target=as_float(data.get("last_sent_target")),
            last_sent_ts=as_float(data.get("last_sent_ts")),
            confirmed=bool(data.get("confirmed")),
            thermostat_before_send=as_float(data.get("thermostat_before_send")),
            answered_with=as_float(data.get("answered_with")),
            pending_since_ts=as_float(data.get("pending_since_ts")),
            sent_extra_k=_extra(as_float(data.get("sent_extra_k"))),
            extra_before_send=_extra(as_float(data.get("extra_before_send"))),
            thermostat=data.get("thermostat") if isinstance(data.get("thermostat"), str) else None,
            sent_correction_k=_correction(as_float(data.get("sent_correction_k"))),
            withdrawn_target=as_float(data.get("withdrawn_target")),
        )


def _withdrawn(mem: RoomCtrlMemory, desired: float) -> float | None:
    """The setpoint of ours that a new one replaces before the thermostat answered it."""
    if mem.last_sent_target is not None and not mem.confirmed and abs(mem.last_sent_target - desired) > TOLERANCE_K:
        return mem.last_sent_target
    return mem.withdrawn_target if mem.last_sent_target == desired else None


def _correction(value: float | None) -> float:
    """A stored correction of way c, none where it cannot be one."""
    return value if value is not None and CORRECTION_MIN_K <= value <= CORRECTION_MAX_K else 0.0


def _extra(value: float | None) -> float:
    """A stored extra, none where it cannot be one: the lead (at most ROOM_LEAD_MAX_K) or JOIN_K heating along, and the
    correction of way c."""
    # the lead, heating along, a valve's hysteresis (at most 3 K, coordinator) and the correction of way c
    ok = value is not None and CORRECTION_MIN_K <= value <= ROOM_LEAD_MAX_K + 0.5 + 3.0 + CORRECTION_MAX_K
    return value if ok else 0.0


def without_extra(value: float, mem: RoomCtrlMemory) -> float:
    """What a setpoint turned to by hand asks of the room: the value less the lead the thermostat had from us.

    Until it confirmed our last setpoint it still shows the one before, with the extra that had.
    """
    return round_half(value - (mem.sent_extra_k if mem.confirmed else mem.extra_before_send))


def pending_since(mem: RoomCtrlMemory, wrapped: bool = False) -> float | None:
    """Since when the thermostat has not answered a setpoint sent to it, None if it answered the last one.

    `wrapped`: the room thermostat drives valves of its own (Better Thermostat). It takes a setpoint at
    once, whether its valve is there or not (review 2026-11-08): its answer says nothing, the setpoint
    stays unanswered until the valve was heard after it (`valve_heard`).
    """
    if mem.last_sent_target is None:
        return None
    if not wrapped and (mem.confirmed or mem.answered_with is not None):
        return None
    return mem.pending_since_ts


def valve_heard(mem: RoomCtrlMemory, silent_s: float | None, now_ts: float) -> RoomCtrlMemory:
    """The memory with the setpoint answered if the valve behind the room thermostat reported after it was sent.

    `silent_s` is how long the valve has not reported. A report after the send is an answer, whatever it
    says: Better Thermostat passes a new target on, and the valve reports what it got.
    """
    pending = mem.pending_since_ts
    if pending is None or silent_s is None or silent_s >= now_ts - pending:
        return mem
    return replace(mem, pending_since_ts=None)


def _renders(desired: float, shown: float, step: float | None) -> bool:
    """True when a thermostat showing `shown` cannot hold `desired` and shows the nearest it can.

    `step` is the thermostat's own (its target_temp_step). One that does not name it is taken as able
    to hold half degrees, the setpoint's own step, unless it shows a whole degree half a degree off.
    """
    if step is not None and step > 0.0:
        held = abs(desired / step - round(desired / step)) < 0.01
        return not held and abs(shown - desired) < step
    return abs(desired - round(desired)) > 0.01 and abs(shown - round(shown)) < 0.01 and abs(shown - desired) <= 0.5 + 0.01


def thermostat_setpoint(target: float, min_temp: float | None = None, max_temp: float | None = None) -> float:
    """The setpoint a room thermostat gets for a target: in 0.5 °C steps, within what it accepts.

    `min_temp` and `max_temp` are the thermostat's own limits; where it names none, those of
    Better Thermostat apply (5 and 30 °C). Home Assistant rejects a setpoint outside of them:
    the frost target of 7 °C for a thermostat that starts at 8 was sent, and rejected, every
    five minutes for good.
    """
    low = SETPOINT_MIN if min_temp is None else min_temp
    high = SETPOINT_MAX if max_temp is None else max_temp
    if low > high:  # limits that make no sense are none
        low, high = SETPOINT_MIN, SETPOINT_MAX
    return min(max(round_half(target), low), high)


# Better Thermostat, calibrating by target temperature, rewrites the valve setpoint every few
# seconds. Over Zigbee a reply can arrive after the next write; Better Thermostat then takes
# the stale value for a turn of the knob and adopts it as its own target (measured
# 2026-09-27 07:01: valve 16 -> 16.5 -> 16 within ten seconds, Better Thermostat 17 -> 16).
ECHO_WINDOW_S = 60.0


def is_echo(value: float, valve_history: tuple[tuple[float, float], ...], changed_ts: float) -> bool:
    """True when `value` is a late radio echo, not a turn of the knob.

    `valve_history` holds (timestamp, setpoint) of the valve behind the thermostat,
    `changed_ts` is when the room thermostat jumped to `value`. An echo is a value the
    valve showed within the minute before, left for another one, and showed again:
    16 -> 16.5 -> 16. A turn of the knob brings a value that was not there before:
    17 -> 16.5 -> 16. Turning the knob to a value and back within a minute looks like
    an echo too and is not taken over; turning it again does.
    """
    sequence: list[float] = []
    for ts, setpoint in valve_history:
        if changed_ts - ECHO_WINDOW_S <= ts <= changed_ts + 1.0 and (not sequence or sequence[-1] != setpoint):
            sequence.append(setpoint)
    return sum(1 for setpoint in sequence if abs(setpoint - value) < 0.05) >= 2


KNOB_STEP_K = 0.5  # the smallest turn of a knob
KNOB_MAX_K = 15.0  # more than this is no turn of a knob
# A room thermostat that judges a turn does so within a second: it takes it over as its own
# target, or it sets its valve back (Better Thermostat with its child lock on). Only when it has
# done neither by then is the turn taken from the valve.
KNOB_WAIT_S = 5.0


def knob_turn(
    old: float,
    new: float,
    history_before: tuple[tuple[float, float], ...],
    changed_ts: float,
    asked: tuple[float, ...] = (),
) -> float | None:
    """By how much somebody turned the knob of a valve behind a room thermostat, None if it was no turn.

    A room thermostat such as Better Thermostat writes its own setpoint to the valve and does
    not always pass a turn of the knob on. Where it sets the valve back (seen 2026-10-12: the
    valve went from 16 to 14.5 °C, and 0.9 s later Better Thermostat had set it back to 16),
    the turn is left to the thermostat. A turn the room thermostat neither takes over nor sets
    back within KNOB_WAIT_S is taken from the valve. The caller has made sure that no service
    call stands behind the change; what is left to rule out here:

    * the valve's late answer to a command: `asked` are the setpoints commands asked of it
      within the last minute,
    * a late radio echo: a value the valve showed within the minute before (see `is_echo`).

    The turn is a difference, not a temperature: the valve shows the thermostat's corrected
    setpoint, not the room's target. Three clicks down are 1.5 K less for the room.
    """
    delta = new - old
    if not KNOB_STEP_K - 0.05 <= abs(delta) <= KNOB_MAX_K:
        return None
    if any(abs(new - value) <= TOLERANCE_K for value in asked):
        return None
    if any(changed_ts - ECHO_WINDOW_S <= ts < changed_ts and abs(setpoint - new) < 0.05 for ts, setpoint in history_before):
        return None
    return round(delta * 2.0) / 2.0


def manual_change(
    control_mode: str, thermostat_target: float | None, mem: RoomCtrlMemory, deliberate: bool = False,
    now_ts: float | None = None,
) -> float | None:
    """A confirmed setpoint that changed on the thermostat itself: someone turned it by hand.

    Checked before the room targets are computed, so the resulting override is
    applied in the same cycle. Unconfirmed values (just sent, echo pending) never count.

    `deliberate`: Home Assistant says a person or an automation asked for the value after
    our last command (engines/hand.py). That needs no confirmation and no waiting.
    """
    if control_mode != CTRL_ACTIVE or thermostat_target is None or mem.last_sent_target is None:
        return None
    if abs(thermostat_target - mem.last_sent_target) <= TOLERANCE_K:
        return None
    if deliberate:
        return thermostat_target
    late = now_ts is None or mem.last_sent_ts is None or now_ts - mem.last_sent_ts <= LATE_ANSWER_S
    if mem.withdrawn_target is not None and abs(thermostat_target - mem.withdrawn_target) <= TOLERANCE_K and late:
        return None  # the late answer to a setpoint of ours given up a moment ago
    if mem.answered_with is not None and abs(thermostat_target - mem.answered_with) <= TOLERANCE_K:
        return None  # still its own rendering of what we sent
    if mem.confirmed:
        return thermostat_target
    # Not yet echoed: the old value or a late echo is not a user change, but a value
    # that is neither what we sent nor what the thermostat showed before must be one.
    before = mem.thermostat_before_send
    if before is not None and abs(thermostat_target - before) > TOLERANCE_K:
        return thermostat_target
    return None


def own_answer(thermostat_target: float | None, mem: RoomCtrlMemory, change: SettingChange | None) -> bool:
    """True when the thermostat answered our own setpoint with its own rendering of it.

    Home Assistant marks the change as ours (engines/hand.py): no hand turned anything. A
    thermostat in whole degrees shows 22 for a 21.5 sent; that is our setpoint as it can hold it.

    Only a value next to what was sent counts. Home Assistant keeps our context on the entity
    for a few seconds, so a knob turned to 24 right after our 22 is marked as ours too, and so
    is a thermostat falling back to what it had: neither is a rendering, and the rules for a
    change at the device and for an unconfirmed setpoint go on applying to them.
    """
    if change is None or change.origin != hand.OURS or not change.setpoint:
        return False
    if thermostat_target is None or mem.last_sent_target is None or mem.last_sent_ts is None:
        return False
    if change.ts < mem.last_sent_ts:  # the answer to an earlier setpoint
        return False
    off_by = abs(thermostat_target - mem.last_sent_target)
    fell_back = mem.thermostat_before_send is not None and abs(thermostat_target - mem.thermostat_before_send) <= TOLERANCE_K
    return TOLERANCE_K < off_by <= ANSWER_WITHIN_K and not fell_back


def decide(
    room: str,
    control_mode: str,
    result: RoomResult,
    has_thermostat: bool,
    hvac_mode: str | None,
    thermostat_target: float | None,
    now_ts: float,
    mem: RoomCtrlMemory,
    own_target: bool = False,
    min_temp: float | None = None,
    max_temp: float | None = None,
    step: float | None = None,
    wrapped: bool = False,
    held_by_hand: bool = False,
    lead_k: float = 0.0,
    own_c: float | None = None,
    hold_c: float | None = None,
    correction_k: float = 0.0,
    hold_reason: str = "window_open_frost",
) -> tuple[RoomCommand, RoomCtrlMemory]:
    """The setpoint plan for one room thermostat and what to remember of it.

    `min_temp` and `max_temp` are the limits the thermostat names (see `thermostat_setpoint`).
    The limited setpoint is what is sent and remembered: the thermostat showing it is in sync,
    and nobody's hand. `step` is the thermostat's own step (see `_renders`), `wrapped` whether
    it drives valves of its own (see `pending_since`), `lead_k` how far above the room's target the thermostat is
    asked for (heat_call.lead_k), within its limits, and `own_c` the room's own target where `result` heats along
    above it: what the thermostat gets above that is the extra a turn of the knob is relative to. `hold_c` is what a
    valve driven directly holds instead while its room's window is open (docs/PHASE13_VALVES.md §5.1): the frost limit,
    without a lead, or an end of its range while it is moved (`hold_reason` "valve_exercise", §5.6). `correction_k` is
    the correction of a valve driven directly on way c (engines/valve_plan.py `setpoint_correction`), on top of target
    and lead.
    """

    extra = 0.0  # the lead in the setpoint, once there is one
    correction = 0.0  # the part of it that is the correction of way c: not shown as lead (review 2026-11-15)

    def cmd(plan: str, reason: str, target: float | None = None, send: bool = False) -> RoomCommand:
        return RoomCommand(room, plan, target, send, reason, thermostat_target, lead_k=max(round(extra - correction, 2), 0.0))

    if control_mode == CTRL_OFF:
        return cmd(ROOM_PLAN_DISABLED, "control_off"), mem
    if not has_thermostat:
        return cmd(ROOM_PLAN_HANDS_OFF, "no_thermostat"), mem
    if hvac_mode is None:
        return cmd(ROOM_PLAN_HANDS_OFF, "thermostat_unavailable"), mem
    if hvac_mode == "off":
        return cmd(ROOM_PLAN_HANDS_OFF, "thermostat_off"), mem
    if held_by_hand:
        # Turned up by hand in the cooling season (docs/PHASE12_COOLING.md §3.6): whoever did wants heat in this room.
        # Not fought for the time in hand; the room is not cooled meanwhile, and a gas boiler stays blocked.
        return cmd(ROOM_PLAN_HANDS_OFF, "heating_by_hand_in_cooling"), mem

    target_reason = result.target_reason
    if hold_c is not None:
        result, lead_k, own_c, target_reason = replace(result, target=hold_c), 0.0, None, hold_reason
        correction_k = 0.0
    plain = thermostat_setpoint(result.target, min_temp, max_temp)
    active = control_mode == CTRL_ACTIVE
    if own_target:
        # The thermostat holds a target of its own (Versatile Thermostat: window open, load
        # shedding, safety) and returns to the requested one by itself. Writing against it
        # would be answered with the same target again.
        return cmd(ROOM_PLAN_HOLD, "thermostat_own_rule", plain), mem
    desired = plain
    if lead_k > 0.0:
        base = plain
        if step is not None and step > KNOB_STEP_K:
            # A thermostat in whole degrees holds no half degree of lead: it would round it to a whole one or to none.
            # It gets the lead in its own steps, on its own grid (review 2026-11-13).
            lead_k = int(lead_k / step + 1e-6) * step
            base = round(plain / step) * step
        # on the setpoint as sent, not on the target: a target off the half degrees rounded with the lead gave 1 K or none
        desired = thermostat_setpoint(base + lead_k, min_temp, max_temp) if lead_k > 0.0 else plain
    own_plain = plain if own_c is None else thermostat_setpoint(own_c, min_temp, max_temp)
    if step is not None and step > KNOB_STEP_K:
        own_plain = round(own_plain / step) * step  # what the thermostat shows for the room's own target
    extra = max(round(desired - own_plain, 2), 0.0)
    if own_c is not None and result.target < own_c:
        extra = round(desired - own_plain, 2)  # kept below for its unit: a turn of the knob is relative to that as well
    if correction_k:
        corrected = thermostat_setpoint(desired + correction_k, min_temp, max_temp)
        correction = round(corrected - desired, 2)  # what of it the thermostat's limits leave
        desired, extra = corrected, round(extra + correction, 2)

    if active and thermostat_target is not None and mem.last_sent_target is not None and not mem.confirmed:
        if abs(thermostat_target - mem.last_sent_target) <= TOLERANCE_K:
            mem = replace(mem, confirmed=True)

    if thermostat_target is not None and abs(thermostat_target - desired) <= TOLERANCE_K:
        if active and (
            mem.last_sent_target != desired or mem.sent_extra_k != extra or mem.sent_correction_k != correction
        ):
            mem = replace(
                mem, last_sent_target=desired, confirmed=True, sent_extra_k=extra, sent_correction_k=correction,
                withdrawn_target=_withdrawn(mem, desired),
            )
        return cmd(ROOM_PLAN_HOLD, "in_sync", desired), mem
    if (
        active
        and thermostat_target is not None
        and mem.answered_with is not None
        and mem.last_sent_target == desired
        and abs(thermostat_target - mem.answered_with) <= TOLERANCE_K
    ):
        if mem.sent_extra_k != extra or mem.sent_correction_k != correction:
            mem = replace(mem, sent_extra_k=extra, sent_correction_k=correction)
        return cmd(ROOM_PLAN_HOLD, "in_sync", desired), mem  # the thermostat's own rendering of what we sent

    if active and mem.last_sent_target == desired and mem.last_sent_ts is not None:
        wait = RETRY_UNCONFIRMED_S if not mem.confirmed else MIN_RESEND_S
        if now_ts - mem.last_sent_ts < wait:
            return cmd(ROOM_PLAN_HOLD, "waiting_for_thermostat", desired), mem
    if active and mem.last_sent_ts is not None and now_ts - mem.last_sent_ts < MIN_RESEND_S:
        return cmd(ROOM_PLAN_HOLD, "rate_limit", desired), mem

    if active:
        # A thermostat in whole degrees at 22 that is sent 21.5 rounds it to the 22 it already
        # shows: no state changes, so no answer comes, and 21.5 went out every five minutes for good
        # (review 2026-11-08). When the same setpoint is sent again and the thermostat still shows
        # what it did, one step from it, that is taken as its rendering: one retry against a lost
        # command, then no more. Only where it cannot hold the setpoint: one in half degrees at 21
        # that lost 22 twice was held a degree low for good (review 2026-11-08).
        rendered = (
            mem.last_sent_target == desired
            and not mem.confirmed
            and thermostat_target is not None
            and mem.thermostat_before_send is not None
            and abs(thermostat_target - mem.thermostat_before_send) <= TOLERANCE_K
            and _renders(desired, thermostat_target, step)
        )
        pending = pending_since(mem, wrapped)
        mem = RoomCtrlMemory(
            last_sent_target=desired,
            last_sent_ts=now_ts,
            confirmed=False,
            thermostat_before_send=thermostat_target,
            answered_with=thermostat_target if rendered else None,
            pending_since_ts=now_ts if pending is None else pending,
            sent_extra_k=extra,
            extra_before_send=mem.sent_extra_k,
            thermostat=mem.thermostat,
            sent_correction_k=correction,
            withdrawn_target=_withdrawn(mem, desired),
        )
    return cmd(ROOM_PLAN_SET, target_reason, desired, send=True), mem
