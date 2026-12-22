"""Plan and command history, and log lines only when something changes.

Kept apart from the coordinator: it holds its own "last seen" state so a plan
that repeats every minute is logged once, not sixty times an hour.
"""

from __future__ import annotations

import logging
import time
from collections import deque
from collections.abc import Mapping
from typing import Any

from . import texts
from .models import Advice, BoilerCommand, DefrostResult, HeatPumpCommand, Reason, SafetyResult

_LOGGER = logging.getLogger(__name__)

HISTORY_LENGTH = 20
STARTUP_GRACE_S = 180.0  # right after start most source entities are not loaded yet
# The decision reason keeps its text while it says the same; its numbers catch up this often at most.
REASON_REFRESH_S = 3600.0
# The numbers measured anew every cycle. A setpoint, a room target or a limit is decided, and part of what the reasons
# say: dropped with the rest, a new setpoint stood in the text as the old one for up to an hour (second review 2026-11-08).
_LIVE = frozenset({"temp_c", "outdoor_c", "cop", "break_even", "heat_pump_eur", "central_eur", "saving_pct"})


def _meaning(reasons: tuple[Reason, ...]) -> tuple:
    """What the reasons say without their live numbers: codes, rooms, states, targets, the basis of a COP."""
    return tuple((item.code, tuple((key, value) for key, value in item.params if key not in _LIVE)) for item in reasons)


class PlanLog:
    def __init__(self) -> None:
        self.command_log: deque[dict[str, Any]] = deque(maxlen=HISTORY_LENGTH)
        self.boiler_log: deque[dict[str, Any]] = deque(maxlen=HISTORY_LENGTH)
        # the last plan and whether the last command was put on record, by unit (None: the first one)
        self._plans: dict[str | None, tuple[str, str]] = {}
        self._recorded: dict[str | None, bool] = {}
        self._last_boiler_plan: tuple[str, str] | None = None
        self._last_source: str | None = None
        self._last_safety: str | None = None
        self._last_defrost_kinds: dict[str | None, str] = {}  # by unit, as the plans
        self._started_ts = time.time()
        # the decision reason as shown: (meaning, when its text was made, state, texts)
        self._shown_reasons: tuple[tuple, float, str, list[str]] | None = None

    def reasons(
        self, advice: Advice, ha_language: str | None, room_names: Mapping[str, str], now_ts: float
    ) -> tuple[str, list[str]]:
        """The decision reason's state and its texts, changed only when what they say changes.

        Every cycle's COP and €/kWh made a new state (1941 in 7 days, 2026-11-08), each a row in the
        recorder. While the reasons say the same, the text stays; its numbers are brought up to date
        once an hour at most. The state is cut at a whole reason, the texts hold them all.
        """
        meaning = (_meaning(advice.reasons), texts.language_for(ha_language), tuple(sorted(room_names.items())))
        shown = self._shown_reasons
        if shown is not None and shown[0] == meaning and now_ts - shown[1] < REASON_REFRESH_S:
            return shown[2], shown[3]
        rendered = texts.render_reasons(advice.reasons, ha_language, room_names)
        if shown is not None and shown[0] == meaning and rendered == shown[3]:
            return shown[2], shown[3]  # the hour is up, nothing new: the next change is due at once
        self._shown_reasons = (meaning, now_ts, texts.fit_state(rendered), rendered)
        return self._shown_reasons[2], rendered

    def boiler(self, command: BoilerCommand, now_ts: float, active: bool) -> None:
        plan = (command.plan, command.payload or "")
        if plan == self._last_boiler_plan:
            return
        self.boiler_log.append({"ts": round(now_ts), "plan": command.plan, "payload": command.payload, "reason": command.reason, "sent": active and command.send})
        _LOGGER.info("thriftherm boiler %s: %s %s (%s)", "command" if active else "plan (not sent)", command.plan, command.payload, command.reason)
        self._last_boiler_plan = plan

    def _entry_of(self, unit: str | None) -> dict[str, Any] | None:
        """The last entry on record of a unit: the first unit's carry no key, a further unit's carry "unit"."""
        return next((entry for entry in reversed(self.command_log) if entry.get("unit") == unit), None)

    def heat_pump(self, command: HeatPumpCommand, now_ts: float, active: bool, unit: str | None = None) -> bool:
        """Record a heat pump command of the first unit, or of the further unit `unit`. True when one was recorded.

        The history itself is not stored: it starts empty after a restart. The entries of the units share one list;
        each is found again by its own key, so that several commands under way do not take each other's entries.
        """
        plan = (command.plan, command.reason)
        recorded = False
        entry = {"action": command.action, "target": command.target_temp, "fan": command.fan_mode,
                 "load": command.load, "reason": command.reason}
        last = self._entry_of(unit)
        # the same command, due again because it did not go out: on record once, not once a cycle
        repeat = last is not None and last["sent"] is False and all(last[key] == value for key, value in entry.items())
        label = "heat pump" if unit is None else f"heat pump {unit}"
        if command.action != "none" and repeat:
            pass
        elif command.action != "none":
            self.command_log.append({"ts": round(now_ts), **entry, **({} if unit is None else {"unit": unit}), "sent": active})
            recorded = True
            _LOGGER.info(
                "thriftherm %s %s: %s target=%s fan=%s load=%s (%s)",
                label, "command" if active else "plan (not sent)", command.action, command.target_temp, command.fan_mode, command.load, command.reason,
            )
        elif plan != self._plans.get(unit):
            _LOGGER.debug("thriftherm %s plan: %s (%s) blockers=%s", label, command.plan, command.reason, command.blockers)
        self._plans[unit] = plan
        self._recorded[unit] = recorded
        return recorded

    def not_sent(self, unit: str | None = None) -> None:
        """The heat pump command recorded last for the unit did not go out after all (the call failed, or somebody asked
        meanwhile)."""
        if (entry := self._entry_of(unit)) is not None:
            entry["sent"] = False

    def went_out(self, now_ts: float, unit: str | None = None) -> None:
        """The heat pump command on record last for the unit did go out.

        A repeat of a command that had not gone out is not recorded again, so its entry still says
        not sent, with the time of the earlier try: it now says sent, at the time it went out.
        """
        if not self._recorded.get(unit, False) and (entry := self._entry_of(unit)) is not None:
            entry.update(ts=round(now_ts), sent=True)

    def nothing_sent(self, unit: str | None = None) -> None:
        """The heat pump command just recorded for the unit needed no call: the unit had all of it already.

        It comes off the record, which lists what went out. Seen 2026-10-13: after each of three
        restarts an "adjust" stood there as sent, with exactly the values the unit had, and no call.
        """
        if self._recorded.get(unit, False) and (entry := self._entry_of(unit)) is not None:
            kept = [other for other in self.command_log if other is not entry]
            self.command_log.clear()
            self.command_log.extend(kept)
            self._recorded[unit] = False
        _LOGGER.info("thriftherm heat pump%s: nothing sent, the unit has all of it already", "" if unit is None else f" {unit}")

    def changes(self, advice: Advice, safety_res: SafetyResult) -> None:
        if advice.source != self._last_source:
            _LOGGER.info("thriftherm advice: %s -> %s | %s", self._last_source, advice.source, "; ".join(texts.render_reasons(advice.reasons, "en", {})))
            self._last_source = advice.source
        if safety_res.state != self._last_safety:
            starting = time.time() - self._started_ts < STARTUP_GRACE_S
            (_LOGGER.debug if starting else _LOGGER.warning)(
                "thriftherm safety state %s -> %s: %s", self._last_safety, safety_res.state, ", ".join(safety_res.issues)
            )
            self._last_safety = safety_res.state

    def defrost(self, result: DefrostResult, unit: str | None = None, name: str | None = None) -> None:
        """A change of what the defrost detector sees on a unit; `name` only where there is more than one."""
        last = self._last_defrost_kinds.get(unit, "none")
        if result.kind == last:
            return
        level = _LOGGER.warning if result.kind == "persistent" else _LOGGER.info
        level(
            "thriftherm defrost%s: %s -> %s (%s) cycles/90min=%d block=%s",
            "" if name is None else f" ({name})", last, result.kind, ", ".join(result.indicators) or "-",
            result.cycles_last_90min, result.block_reason,
        )
        self._last_defrost_kinds[unit] = result.kind
