"""Home Assistant service calls that carry out a plan.

Nothing here decides anything: the engines plan, the coordinator decides whether a
plan is sent, and these helpers only perform the call and log a failure without
letting it break the update cycle.
"""

from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Callable
from typing import Any

from homeassistant.core import CALLBACK_TYPE, Context, HomeAssistant, callback

from .engines.valve_plan import Write
from .models import HeatPumpCommand, RoomCommand

_LOGGER = logging.getLogger(__name__)

CALL_TIMEOUT_S = 30.0  # a unit that does not answer must not hold up the rest of the cycle
# How long a unit gets to show what one call asked of it before the next call follows, see async_execute_heat_pump
SHOWN_WAIT_S = 10.0
SHOWN_POLL_S = 0.25


async def _call(
    hass: HomeAssistant, domain: str, service: str, data: dict[str, Any], what: str, level: int = logging.WARNING,
    context: Context | None = None,
) -> bool:
    """Perform one service call; False when it failed or timed out, which is logged, never raised.

    The services belong to other integrations (Better Thermostat, Midea AC LAN, MQTT), so
    any exception is caught on purpose: one failed room or unit must not keep the other
    commands, the store and the repairs of this cycle from happening.
    """
    try:
        async with asyncio.timeout(CALL_TIMEOUT_S):
            await hass.services.async_call(domain, service, data, blocking=True, context=context)
    except Exception as err:  # foreign code, see above
        _LOGGER.log(level, "thriftherm %s failed: %s", what, str(err) or type(err).__name__)  # a timeout has no text
        return False
    return True


async def async_set_thermostat(
    hass: HomeAssistant, climate_entity: str, room_cmd: RoomCommand, context: Context | None = None
) -> None:
    """Write a room setpoint to its thermostat. `context` marks the change it causes as ours.

    A call that failed stays on record as sent and is repeated after five minutes, as any setpoint not answered
    (engines/room_control.py): it may have arrived all the same (a timeout, a lost answer), and taken as not sent,
    the thermostat showing it read as a change by hand (review 2026-11-13).
    """
    data = {"entity_id": climate_entity, "temperature": room_cmd.target}
    what = f"room {room_cmd.room}: setpoint {room_cmd.target:.1f}"
    if await _call(hass, "climate", "set_temperature", data, what, context=context):
        _LOGGER.info("thriftherm room %s: thermostat set to %.1f °C (%s)", room_cmd.room, room_cmd.target, room_cmd.reason)


async def async_write_valve(hass: HomeAssistant, valve: str, write: Write, context: Context | None = None) -> bool:
    """One write of a valve plan (engines/valve_plan.py): its room temperature, sensor selection, offset or setpoint."""
    what = f"valve {valve}: {write.entity_id} {write.value}"
    if await _call(hass, write.domain, write.service, write.data(), what, context=context):
        _LOGGER.debug("thriftherm %s", what)
        return True
    return False


async def async_send_setmode(hass: HomeAssistant, topic: str, text: str, level: int = logging.WARNING) -> bool:
    """Publish a SetMode telegram to ebusd. Never retained: a stale retained telegram would outlive us.

    False when the publish failed: the telegram then counts as not sent. `level`: what a failure is logged at.
    """
    data = {"topic": topic, "payload": text, "qos": 0, "retain": False}
    if await _call(hass, "mqtt", "publish", data, "boiler SetMode", level):
        _LOGGER.debug("thriftherm boiler SetMode sent: %s", text)
        return True
    return False


def _number_value(state, flow_c: float) -> float:
    """The flow as the number entity takes it: in its unit, within its limits, on its step."""
    attrs = state.attributes
    value = flow_c
    if attrs.get("unit_of_measurement") == "°F":
        # Home Assistant switched to US customary shows a temperature number in °F: the hand-back's
        # 60 °C would have gone out as 60 °F, a boiler that barely heats (review 2026-11-08)
        value = flow_c * 9.0 / 5.0 + 32.0
    try:
        step = float(attrs.get("step") or 0.0)
        if step > 0:
            value = math.floor(value / step + 0.5) * step  # halves up, not to the even neighbour
        value = min(max(value, float(attrs.get("min", value))), float(attrs.get("max", value)))
    except (TypeError, ValueError):
        pass
    return round(value, 2)


async def async_send_boiler_entities(
    hass: HomeAssistant,
    setpoint_entity: str,
    enable_entity: str,
    flow_c: float | None,
    heating_on: bool | None,
    level: int = logging.WARNING,
    repeat: bool = False,
) -> bool:
    """Command a boiler through a number (flow setpoint) and a switch (central heating on).

    Nothing is written that the entity already has: many gateways store what they are sent.
    Releasing the heating sends the setpoint first, blocking it the switch first, so the boiler
    never heats to a setpoint that is about to change. `heating_on` None leaves the switch as
    it is, `flow_c` None the number, which may be away then. False when an entity is missing or
    a call failed: the command then counts as not carried out and is tried again; `level` is
    what that is logged at.

    `repeat`: the flow goes out although the number shows it, for a boiler that drops a flow it is
    not sent again (EMS-ESP, issue #16), and once more after the switch: a release sets the boiler's
    own maximum there.
    """
    number, switch = hass.states.get(setpoint_entity), hass.states.get(enable_entity)
    needed = (switch,) if flow_c is None else (number, switch)
    if any(state is None or state.state == "unavailable" for state in needed):
        _LOGGER.log(level, "thriftherm boiler command not sent: %s or %s is not available", setpoint_entity, enable_entity)
        return False
    calls: list[tuple[str, str, dict[str, Any]]] = []
    if flow_c is not None:
        value = _number_value(number, flow_c)
        try:
            has_value = abs(float(number.state) - value) < 0.01
        except (TypeError, ValueError):
            has_value = False
        if repeat or not has_value:
            calls.append((setpoint_entity.split(".", 1)[0], "set_value", {"entity_id": setpoint_entity, "value": value}))
    if heating_on is not None and switch.state != ("on" if heating_on else "off"):
        calls.append(("homeassistant", "turn_on" if heating_on else "turn_off", {"entity_id": enable_entity}))
    if heating_on is False:
        calls.reverse()
    elif repeat and len(calls) > 1:
        calls.append(calls[0])
    for domain, service, data in calls:
        if not await _call(hass, domain, service, data, f"boiler command {service} {data}", level):
            return False
    if calls:
        _LOGGER.debug("thriftherm boiler command sent: flow %s °C, heating %s", flow_c, "on" if heating_on else "off")
    return True


async def async_request_ebus_read(hass: HomeAssistant, topic: str, payload: str = "") -> bool:
    """Ask ebusd for a read: empty payload reads now, "?1" raises the poll priority.

    Reads only – nothing is written to the boiler. False when MQTT is not ready yet.
    """
    data = {"topic": topic, "payload": payload, "qos": 0, "retain": False}
    return await _call(hass, "mqtt", "publish", data, f"ebusd read request {topic}", logging.DEBUG)


async def async_write_ebus(hass: HomeAssistant, topic: str, payload: str) -> bool:
    """Publish one write to ebusd, never retained. Whether the boiler took it, only a read afterwards tells."""
    data = {"topic": topic, "payload": payload, "qos": 0, "retain": False}
    return await _call(hass, "mqtt", "publish", data, f"ebusd write {topic}")


async def async_subscribe_ebus(hass: HomeAssistant, topic: str, heard: Callable[[str, bool], None]) -> CALLBACK_TYPE | None:
    """Listen to what ebusd publishes on a topic: heard(payload, retained). None while MQTT is not ready."""
    if "mqtt" not in hass.config.components:
        return None
    from homeassistant.components import mqtt  # loaded already, so nothing is imported for those without MQTT

    @callback
    def _message(msg: Any) -> None:
        heard(str(msg.payload), bool(msg.retain))

    try:
        return await mqtt.async_subscribe(hass, topic, _message)
    except Exception as err:  # foreign code, see _call: it must not fail the cycle
        _LOGGER.debug("thriftherm cannot listen to %s yet: %s", topic, err)
        return None


async def _shown(hass: HomeAssistant, entity_id: str, asked: dict[str, Any]) -> None:
    """Wait until the unit shows the mode or fan stage just asked of it, SHOWN_WAIT_S at most.

    A unit that never shows it (it reports late, or not at all) is not waited for any longer:
    the next call goes out as before, and the control asks again for what did not arrive.
    """
    waited = 0.0
    while waited < SHOWN_WAIT_S:
        state = hass.states.get(entity_id)
        if state is None:
            return
        if "hvac_mode" in asked and state.state == asked["hvac_mode"]:
            return
        if "fan_mode" in asked and state.attributes.get("fan_mode") in (asked["fan_mode"], None):
            return
        await asyncio.sleep(SHOWN_POLL_S)
        waited += SHOWN_POLL_S


async def async_execute_heat_pump(
    hass: HomeAssistant, entity_id: str, command: HeatPumpCommand, context: Context | None = None
) -> int | None:
    """Send a heat pump command as climate service calls; stop at the first failure.

    How many calls went out, 0 when the unit had all of it already. None when a call failed:
    the command then counts as not carried out.
    """
    calls: list[tuple[str, dict[str, Any]]] = []
    state = hass.states.get(entity_id)
    has = state.attributes if state is not None else {}
    # Home Assistant refuses a mode a unit does not offer, and a refused call ends the command:
    # a unit without "fan_only" was never switched off, one without "auto" never got its setpoint.
    offered_modes, offered_fans = has.get("hvac_modes") or (), has.get("fan_modes") or ()
    if command.action == "stop":
        # "fan_only" first when the fan is to run on; the "off" follows as a stop of its own
        mode = command.hvac_mode or "off"
        calls.append(("set_hvac_mode", {"hvac_mode": mode if not offered_modes or mode in offered_modes else "off"}))
    else:
        # Seen 2026-10-11 with a Midea over LAN: the setpoint went out, the fan mode right after
        # it, and the unit kept its old setpoint - the second call carried the state from before
        # the first. With the setpoint last it was the fan stage that got lost (2026-10-13, a
        # drying asked for "full" and 22 °C, the unit stayed on "auto"). So nothing is sent that
        # the unit already has, and a call waits until the unit shows what the call before asked.
        if command.action == "start":
            calls.append(("set_hvac_mode", {"hvac_mode": command.hvac_mode or "heat"}))  # heat, or cool in the cooling season
        # A unit without fan stages shows neither a list of them nor a current one, and Home Assistant
        # refuses it any fan stage: every start carries one, and the refusal ended it before its setpoint.
        fan_known = command.fan_mode in offered_fans if offered_fans else "fan_mode" in has
        if command.fan_mode and fan_known and has.get("fan_mode") != command.fan_mode:
            calls.append(("set_fan_mode", {"fan_mode": command.fan_mode}))
        if command.target_temp is not None and (command.action == "start" or has.get("temperature") != command.target_temp):
            calls.append(("set_temperature", {"temperature": command.target_temp}))
    for number, (service, data) in enumerate(calls):
        what = f"heat pump command {service} {data}"
        if not await _call(hass, "climate", service, {"entity_id": entity_id, **data}, what, context=context):
            return None
        if number < len(calls) - 1:
            await _shown(hass, entity_id, data)
    if calls:
        _LOGGER.info("thriftherm heat pump command sent: %s", ", ".join(f"{s} {d}" for s, d in calls))
    return len(calls)
