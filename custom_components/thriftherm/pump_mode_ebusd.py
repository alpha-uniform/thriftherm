"""The boiler's pump mode over ebusd: read now and then, written only when the user chooses one.

ebusd publishes a written value on the same topic as a read one. So a write counts only once a read asked for
afterwards shows it, and nothing is written unless the boiler has just answered a read.

That echo comes only when ebusd has carried the write out on the bus; a refused one publishes nothing. So the echo
tells a boiler that stored something else from a write that never reached it, and the read back waits until ebusd
has stopped repeating it.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from . import executors
from .const import DOMAIN
from .engines import pump_mode

_LOGGER = logging.getLogger(__name__)

SUBSCRIBE_SETTLE_S = 30.0  # Home Assistant subscribes a moment later: a read asked at once would answer unheard
READ_EVERY_S = 6 * 3600.0
RETRY_S = 600.0
EARLY_TRIES = 3  # then rarer: a boiler without this value logs an error in ebusd for each read
# While unknown: ebusd may just have been down, and the unavailable select leaves the user no way to ask for a read
UNKNOWN_EVERY_S = 3600.0
STALE_S = 13 * 3600.0  # two reads missed: the value counts as unknown
ANSWER_S = 10.0
READ_TRIES = 2
ECHO_S = 15.0  # how long a write may take until ebusd publishes it
SETTLE_S = 8.0  # ebusd repeats what it has just published up to about 6 s later


class PumpMode:
    """What the boiler reports as its pump mode, and the one way to change it."""

    def __init__(self, hass: HomeAssistant, topic: str, changed: Callable[[], None]) -> None:
        self._hass = hass
        self.topic = topic  # ebusd/<circuit>/HcPumpMode
        self._changed = changed
        self._mode: str | None = None
        self._read_ts = 0.0
        self._asked_ts: float | None = None
        self._unanswered = 0
        self._subscribed_ts = 0.0
        self._unsubscribe: CALLBACK_TYPE | None = None
        self._stopped = False
        self._writing = False
        self._answer: asyncio.Future[str | None] | None = None
        self._asked_until = 0.0  # until then a message is taken as the answer to the read of async_keep_known
        self._echo: tuple[str, asyncio.Future[None]] | None = None  # the mode just written, and ebusd publishing it
        self._lock = asyncio.Lock()

    @property
    def mode(self) -> str | None:
        """The mode the boiler reported last, None when unknown or too old."""
        return self._mode if time.time() - self._read_ts <= STALE_S else None

    @callback
    def stop(self) -> None:
        self._stopped = True
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None

    async def async_keep_known(self, now: float) -> None:
        """Once a cycle: listen, and ask for a read when one is due. Never writes."""
        if self._stopped:
            return
        if self._unsubscribe is None:
            unsubscribe = await executors.async_subscribe_ebus(self._hass, self.topic, self._heard)
            if unsubscribe is not None and self._stopped:
                unsubscribe()  # unloaded meanwhile
            elif unsubscribe is not None:
                self._unsubscribe, self._subscribed_ts = unsubscribe, now
            return
        if self._lock.locked() or now - self._subscribed_ts < SUBSCRIBE_SETTLE_S:
            return
        unknown_s = RETRY_S if self._unanswered < EARLY_TRIES else UNKNOWN_EVERY_S
        wait = unknown_s if self.mode is None else READ_EVERY_S
        if self._asked_ts is not None and now - self._asked_ts < wait:
            return
        # counted before the call: the answer may arrive while it is still out, and clears the count
        before = self._unanswered
        self._unanswered += 1
        self._asked_until = time.time() + ANSWER_S
        if await executors.async_request_ebus_read(self._hass, f"{self.topic}/get"):
            self._asked_ts = now
        else:
            self._unanswered = before  # MQTT not ready: not a boiler that does not answer

    async def async_choose(self, mode: str) -> None:
        """Write a mode the user chose: one write, only after a fresh read, and read back."""
        async with self._lock:
            self._writing = True
            try:
                before = await self._async_read()
                if before is None or self._stopped:
                    raise HomeAssistantError(translation_domain=DOMAIN, translation_key="pump_mode_not_readable")
                self._take(before)
                if before == mode:
                    return
                if mode not in pump_mode.OFFERED:
                    raise ServiceValidationError(translation_domain=DOMAIN, translation_key="pump_mode_not_offered")
                _LOGGER.info("thriftherm: boiler pump mode (d.18) %s -> %s, chosen by the user", before, mode)
                echoed = await self._async_write(mode)
                if echoed:
                    await asyncio.sleep(SETTLE_S)
                after = await self._async_read()
                self._take(after)
            finally:
                self._writing = False
                self._asked_ts, self._unanswered = None, 0  # one more read with the next cycle
        if after is None:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="pump_mode_unconfirmed")
        if after != mode:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="pump_mode_stored_other" if echoed else "pump_mode_not_taken",
                translation_placeholders={"shown": pump_mode.shown_number(after)},
            )

    @callback
    def _heard(self, payload: str, retained: bool) -> None:
        if retained:
            return  # from the broker's store, perhaps weeks old
        mode = pump_mode.parse(payload)
        if self._answer is not None and not self._answer.done():
            self._answer.set_result(mode)
        if self._writing:  # during a write ebusd's echo of it is no reading
            if self._echo is not None and mode == self._echo[0] and not self._echo[1].done():
                self._echo[1].set_result(None)
            return
        asked, self._asked_until = time.time() <= self._asked_until, 0.0
        if not asked and mode != self.mode:
            self._asked_ts = None  # perhaps ebusd's echo of somebody else's write: ask the boiler with the next cycle
        self._take(mode)

    @callback
    def _take(self, mode: str | None) -> None:
        before = self.mode
        self._mode, self._read_ts = mode, time.time()
        if mode is not None:
            self._unanswered = 0
        if mode != before:
            self._changed()

    async def _async_write(self, mode: str) -> bool:
        """Publish the write once; True when ebusd then publishes the written mode, so it carried the write out."""
        echo: asyncio.Future[None] = self._hass.loop.create_future()
        self._echo = (mode, echo)
        try:
            # a failed call may have arrived all the same: the echo and the read decide
            await executors.async_write_ebus(self._hass, f"{self.topic}/set", str(pump_mode.NUMBERS[mode]))
            async with asyncio.timeout(ECHO_S):
                await echo
        except TimeoutError:
            return False
        finally:
            self._echo = None
        return True

    async def _async_read(self) -> str | None:
        """Ask the boiler now; None when it gives no usable answer in time."""
        for _ in range(READ_TRIES):
            self._answer = self._hass.loop.create_future()
            try:
                if await executors.async_request_ebus_read(self._hass, f"{self.topic}/get"):
                    async with asyncio.timeout(ANSWER_S):
                        if (mode := await self._answer) is not None:
                            return mode
            except TimeoutError:
                pass
            finally:
                self._answer = None
        return None
