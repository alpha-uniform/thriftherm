"""The boiler's pump mode (d.18) over ebusd: shown, and written only when the user chooses one."""

from __future__ import annotations

import asyncio
import importlib
from datetime import timedelta
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_mqtt_message, async_fire_time_changed

from custom_components.thriftherm import executors, pump_mode_ebusd
from custom_components.thriftherm.const import DOMAIN

from .test_integration import ENTITY_BOILER, _entity_boiler, _setup

SELECT = "select.thriftherm_boiler_pump_mode_d_18"
CONTROL = "select.thriftherm_boiler_control"
ISSUE = "thriftherm_pump_mode_post_run"
RELEASED = {"boiler_allow_active_control": True}
NAMES = {"0": "post_run", "1": "permanent", "2": "winter", "3": "eco"}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


class FakeEbusd:
    """ebusd's MQTT side: /get answers with a read at the boiler; /set is echoed only when ebusd carried it out,
    whatever the boiler then stored."""

    def __init__(self, value, circuit="bai", access=True, stores=True, stores_as=None):
        self.value, self.access, self.stores = value, access, stores  # value None: the boiler does not answer
        self.stores_as = stores_as or {}  # what the boiler keeps instead of a written number
        self.silent_after_write = False
        self.drop_gets = 0  # reads that get no answer
        self.get_delay = 0.0
        self.echo_again = 0.0  # ebusd repeats what it has just published, this long after
        self.retained = False  # answers come from the broker's store
        self.on_get = None
        self.topic, self.heard, self.published, self.retain_flags = f"ebusd/{circuit}/HcPumpMode", None, [], []

    async def subscribe(self, hass, topic, heard):
        assert topic == self.topic
        self.heard = heard
        return lambda: setattr(self, "heard", None)

    def _say(self, value, retained=False):
        if self.heard:
            self.heard(value, retained)

    async def publish(self, call):
        topic, payload = call.data["topic"], call.data["payload"]
        self.published.append((topic, payload))
        if "HcPumpMode" in topic:
            self.retain_flags.append(call.data["retain"])
        if topic == f"{self.topic}/get":
            self._read()
        if topic == f"{self.topic}/set" and self.access:
            written = NAMES[payload]
            if self.silent_after_write:
                self.value = None
            elif self.stores:
                self.value = self.stores_as.get(payload, written)
            self._say(written)
            if self.echo_again:
                asyncio.get_running_loop().call_later(self.echo_again, self._say, written)

    def _read(self):
        if self.drop_gets:
            self.drop_gets -= 1
        elif self.value is not None:
            if self.get_delay:
                asyncio.get_running_loop().call_later(self.get_delay, self._say, self.value, self.retained)
            else:
                self._say(self.value, self.retained)
        if self.on_get:
            self.on_get()

    @property
    def writes(self):
        return [(t, p) for t, p in self.published if "HcPumpMode/set" in t]

    @property
    def verbs(self):
        return [t.rsplit("/", 1)[1] for t, _ in self.published if "HcPumpMode" in t]


def _fast(monkeypatch) -> None:
    monkeypatch.setattr(pump_mode_ebusd, "SETTLE_S", 0.0)
    monkeypatch.setattr(pump_mode_ebusd, "ANSWER_S", 0.05)
    monkeypatch.setattr(pump_mode_ebusd, "ECHO_S", 0.05)


async def _running(hass: HomeAssistant, monkeypatch, ebusd: FakeEbusd, options: dict | None = None):
    monkeypatch.setattr(executors, "async_subscribe_ebus", ebusd.subscribe)
    monkeypatch.setattr(pump_mode_ebusd, "SUBSCRIBE_SETTLE_S", 0.0)
    _fast(monkeypatch)
    hass.services.async_register("mqtt", "publish", ebusd.publish)
    entry = await _setup(hass, options=options)  # the first cycle subscribes
    await _cycle(hass, entry)  # the second one reads
    return entry


async def _cycle(hass: HomeAssistant, entry) -> None:
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()


async def _choose(hass: HomeAssistant, option: str, entity_id: str = SELECT) -> None:
    await hass.services.async_call("select", "select_option", {"entity_id": entity_id, "option": option}, blocking=True)
    await hass.async_block_till_done()


def _issue(hass: HomeAssistant):
    return ir.async_get(hass).async_get_issue(DOMAIN, ISSUE)


async def test_the_select_shows_what_the_boiler_reports(hass: HomeAssistant, monkeypatch) -> None:
    await _running(hass, monkeypatch, FakeEbusd("post_run"))
    state = hass.states.get(SELECT)
    assert state.state == "post_run" and state.attributes["options"] == ["post_run", "permanent"]
    assert er.async_get(hass).async_get(SELECT).entity_category == "config"


async def test_choosing_writes_the_raw_number_once_and_reads_it_back(hass: HomeAssistant, monkeypatch) -> None:
    ebusd = FakeEbusd("post_run")
    await _running(hass, monkeypatch, ebusd)
    ebusd.published.clear()
    await _choose(hass, "permanent")
    assert ebusd.writes == [("ebusd/bai/HcPumpMode/set", "1")]
    topics = [topic for topic, _ in ebusd.published if "HcPumpMode" in topic]
    at = topics.index("ebusd/bai/HcPumpMode/set")
    assert "ebusd/bai/HcPumpMode/get" in topics[:at] and "ebusd/bai/HcPumpMode/get" in topics[at + 1:]
    assert hass.states.get(SELECT).state == "permanent"


async def test_the_write_goes_to_the_configured_circuit(hass: HomeAssistant, monkeypatch) -> None:
    ebusd = FakeEbusd("post_run", circuit="bai2")
    await _running(hass, monkeypatch, ebusd, options={"boiler_ebus_circuit": "bai2"})
    await _choose(hass, "permanent")
    assert ebusd.writes == [("ebusd/bai2/HcPumpMode/set", "1")]


async def test_no_write_without_a_readable_value(hass: HomeAssistant, monkeypatch) -> None:
    ebusd = FakeEbusd(None)
    entry = await _running(hass, monkeypatch, ebusd)
    assert hass.states.get(SELECT).state == "unavailable"
    with pytest.raises(HomeAssistantError) as err:
        await entry.runtime_data.async_set_pump_mode("permanent")
    assert err.value.translation_key == "pump_mode_not_readable"
    assert ebusd.writes == []


async def test_no_write_when_the_boiler_stops_answering(hass: HomeAssistant, monkeypatch) -> None:
    ebusd = FakeEbusd("post_run")
    await _running(hass, monkeypatch, ebusd)
    ebusd.value = None
    with pytest.raises(HomeAssistantError) as err:
        await _choose(hass, "permanent")
    assert err.value.translation_key == "pump_mode_not_readable"
    assert ebusd.writes == []


async def test_an_echo_is_no_proof(hass: HomeAssistant, monkeypatch) -> None:
    await _running(hass, monkeypatch, FakeEbusd("post_run", stores=False))
    with pytest.raises(HomeAssistantError) as err:
        await _choose(hass, "permanent")
    assert err.value.translation_key == "pump_mode_stored_other"
    assert err.value.translation_placeholders == {"shown": "0"}
    assert hass.states.get(SELECT).state == "post_run"


async def test_without_write_access_the_error_says_so(hass: HomeAssistant, monkeypatch) -> None:
    await _running(hass, monkeypatch, FakeEbusd("post_run", access=False))
    with pytest.raises(HomeAssistantError) as err:
        await _choose(hass, "permanent")
    assert err.value.translation_key == "pump_mode_not_taken"
    assert hass.states.get(SELECT).state == "post_run"


async def test_a_boiler_that_stores_another_value_says_so(hass: HomeAssistant, monkeypatch) -> None:
    ebusd = FakeEbusd("permanent", stores_as={"0": "eco"})
    await _running(hass, monkeypatch, ebusd)
    with pytest.raises(HomeAssistantError) as err:
        await _choose(hass, "post_run")
    assert err.value.translation_key == "pump_mode_stored_other"
    assert err.value.translation_placeholders == {"shown": "3"}
    state = hass.states.get(SELECT)
    assert state.state == "eco" and state.attributes["options"] == ["post_run", "permanent", "eco"]


async def test_stored_as_the_value_before_is_not_a_refused_write(hass: HomeAssistant, monkeypatch) -> None:
    """A boiler on 3 that stores 0 as 3: ebusd did write."""
    await _running(hass, monkeypatch, FakeEbusd("eco", stores_as={"0": "eco"}))
    with pytest.raises(HomeAssistantError) as err:
        await _choose(hass, "post_run")
    assert err.value.translation_key == "pump_mode_stored_other"
    assert err.value.translation_placeholders == {"shown": "3"}


async def test_no_answer_after_the_write_is_reported(hass: HomeAssistant, monkeypatch) -> None:
    ebusd = FakeEbusd("post_run")
    ebusd.silent_after_write = True
    await _running(hass, monkeypatch, ebusd)
    with pytest.raises(HomeAssistantError) as err:
        await _choose(hass, "permanent")
    await hass.async_block_till_done()
    assert err.value.translation_key == "pump_mode_unconfirmed"
    assert hass.states.get(SELECT).state == "unavailable"


async def test_another_value_in_force_is_shown_and_not_offered_again(hass: HomeAssistant, monkeypatch) -> None:
    ebusd = FakeEbusd("winter")
    await _running(hass, monkeypatch, ebusd)
    state = hass.states.get(SELECT)
    assert state.state == "winter" and state.attributes["options"] == ["post_run", "permanent", "winter"]
    await _choose(hass, "winter")
    assert ebusd.writes == []
    await _choose(hass, "permanent")
    assert hass.states.get(SELECT).attributes["options"] == ["post_run", "permanent"]
    with pytest.raises(ServiceValidationError):
        await _choose(hass, "winter")
    assert len(ebusd.writes) == 1


async def test_a_bare_number_is_shown(hass: HomeAssistant, monkeypatch) -> None:
    await _running(hass, monkeypatch, FakeEbusd("7"))
    assert hass.states.get(SELECT).state == "7"


async def test_choosing_the_value_in_force_writes_nothing(hass: HomeAssistant, monkeypatch) -> None:
    ebusd = FakeEbusd("permanent")
    await _running(hass, monkeypatch, ebusd)
    await _choose(hass, "permanent")
    assert ebusd.writes == []


async def test_a_retained_message_is_ignored(hass: HomeAssistant, monkeypatch) -> None:
    ebusd = FakeEbusd("post_run")
    await _running(hass, monkeypatch, ebusd)
    ebusd.heard("permanent", True)
    await hass.async_block_till_done()
    assert hass.states.get(SELECT).state == "post_run"


async def test_nothing_is_written_without_the_user(hass: HomeAssistant, monkeypatch) -> None:
    ebusd = FakeEbusd("post_run")
    entry = await _running(hass, monkeypatch, ebusd, options=RELEASED)
    await _choose(hass, "active", CONTROL)
    for _ in range(3):
        await _cycle(hass, entry)
    await _choose(hass, "away", "select.thriftherm_operating_mode")
    await _cycle(hass, entry)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    await _cycle(hass, entry)
    await _cycle(hass, entry)
    assert hass.states.get(SELECT).state == "post_run"
    assert ebusd.writes == []


async def test_a_boiler_through_entities_has_no_pump_mode(hass: HomeAssistant, monkeypatch) -> None:
    ebusd = FakeEbusd("post_run")
    _entity_boiler(hass)
    await _running(hass, monkeypatch, ebusd, options=ENTITY_BOILER)
    assert er.async_get(hass).async_get(SELECT) is None
    assert not [topic for topic, _ in ebusd.published if "HcPumpMode" in topic]


async def test_the_notice_only_while_active_and_on_post_run(hass: HomeAssistant, monkeypatch) -> None:
    ebusd = FakeEbusd("post_run")
    entry = await _running(hass, monkeypatch, ebusd, options=RELEASED)
    await _choose(hass, "shadow", CONTROL)
    await _cycle(hass, entry)
    assert _issue(hass) is None
    await _choose(hass, "active", CONTROL)
    await _cycle(hass, entry)
    assert _issue(hass) is not None
    await _choose(hass, "permanent")
    await _cycle(hass, entry)
    assert _issue(hass) is None
    for other in ("winter", "eco"):
        ebusd.value = other
        ebusd.heard(other, False)
        await _cycle(hass, entry)
        assert hass.states.get(SELECT).state == other and _issue(hass) is None


async def test_the_select_works_in_observe_only(hass: HomeAssistant, monkeypatch) -> None:
    ebusd = FakeEbusd("post_run")
    await _running(hass, monkeypatch, ebusd)
    assert hass.states.get(CONTROL).state == "shadow"
    await _choose(hass, "permanent")
    assert ebusd.writes == [("ebusd/bai/HcPumpMode/set", "1")]


async def _link(hass: HomeAssistant, monkeypatch, ebusd: FakeEbusd) -> pump_mode_ebusd.PumpMode:
    monkeypatch.setattr(executors, "async_subscribe_ebus", ebusd.subscribe)
    hass.services.async_register("mqtt", "publish", ebusd.publish)
    return pump_mode_ebusd.PumpMode(hass, ebusd.topic, lambda: None)


async def _subscribed(hass: HomeAssistant, monkeypatch, ebusd: FakeEbusd) -> pump_mode_ebusd.PumpMode:
    _fast(monkeypatch)
    link = await _link(hass, monkeypatch, ebusd)
    await link.async_keep_known(1_000_000.0)
    return link


async def test_a_late_echo_is_no_proof(hass: HomeAssistant, monkeypatch) -> None:
    ebusd = FakeEbusd("post_run", stores=False)
    link = await _subscribed(hass, monkeypatch, ebusd)
    ebusd.echo_again, ebusd.get_delay = 0.05, 0.1
    monkeypatch.setattr(pump_mode_ebusd, "SETTLE_S", 0.15)
    monkeypatch.setattr(pump_mode_ebusd, "ANSWER_S", 1.0)
    with pytest.raises(HomeAssistantError) as err:
        await link.async_choose("permanent")
    assert err.value.translation_key == "pump_mode_stored_other"
    assert link.mode == "post_run"


async def test_a_poll_result_during_a_refused_write_is_no_echo(hass: HomeAssistant, monkeypatch) -> None:
    ebusd = FakeEbusd("post_run", access=False)
    link = await _subscribed(hass, monkeypatch, ebusd)
    publish = ebusd.publish

    async def polled_meanwhile(call) -> None:
        await publish(call)
        if call.data["topic"].endswith("/set"):
            ebusd.heard(ebusd.value, False)  # ebusd's own poll, the value as before

    hass.services.async_register("mqtt", "publish", polled_meanwhile)
    with pytest.raises(HomeAssistantError) as err:
        await link.async_choose("permanent")
    assert err.value.translation_key == "pump_mode_not_taken"


async def test_neither_reads_nor_writes_are_retained(hass: HomeAssistant, monkeypatch) -> None:
    ebusd = FakeEbusd("post_run")
    link = await _subscribed(hass, monkeypatch, ebusd)
    await link.async_keep_known(1_000_060.0)
    await link.async_choose("permanent")
    assert ebusd.writes and ebusd.retain_flags == [False] * len(ebusd.published)


async def test_a_retained_message_is_no_read_before_a_write(hass: HomeAssistant, monkeypatch) -> None:
    ebusd = FakeEbusd("post_run")
    link = await _subscribed(hass, monkeypatch, ebusd)
    ebusd.retained = True
    with pytest.raises(HomeAssistantError) as err:
        await link.async_choose("permanent")
    assert err.value.translation_key == "pump_mode_not_readable"
    assert ebusd.writes == []


async def test_a_retained_message_is_no_read_back(hass: HomeAssistant, monkeypatch) -> None:
    ebusd = FakeEbusd("post_run")
    link = await _subscribed(hass, monkeypatch, ebusd)

    def stored_answers_after_the_write() -> None:
        ebusd.retained = True  # from the second read on

    ebusd.on_get = stored_answers_after_the_write
    with pytest.raises(HomeAssistantError) as err:
        await link.async_choose("permanent")
    assert err.value.translation_key == "pump_mode_unconfirmed"


@pytest.mark.parametrize(
    ("second", "verbs"),
    [
        ("permanent", ["get", "set", "get", "get"]),
        ("post_run", ["get", "set", "get", "get", "set", "get"]),
    ],
)
async def test_two_choices_at_once_run_one_after_the_other(hass: HomeAssistant, monkeypatch, second, verbs) -> None:
    ebusd = FakeEbusd("post_run")
    link = await _subscribed(hass, monkeypatch, ebusd)
    ebusd.get_delay = 0.005
    await asyncio.gather(link.async_choose("permanent"), link.async_choose(second))
    assert ebusd.verbs == verbs
    assert ebusd.value == second and link.mode == second


async def test_no_write_once_stopped_during_the_read_before(hass: HomeAssistant, monkeypatch) -> None:
    ebusd = FakeEbusd("post_run")
    link = await _subscribed(hass, monkeypatch, ebusd)
    ebusd.on_get = link.stop  # unloaded just as the answer arrives
    with pytest.raises(HomeAssistantError) as err:
        await link.async_choose("permanent")
    assert err.value.translation_key == "pump_mode_not_readable"
    assert ebusd.writes == []


async def test_a_lost_read_is_asked_again(hass: HomeAssistant, monkeypatch) -> None:
    ebusd = FakeEbusd("post_run")
    link = await _subscribed(hass, monkeypatch, ebusd)
    ebusd.drop_gets = 1
    await link.async_choose("permanent")
    assert ebusd.writes == [("ebusd/bai/HcPumpMode/set", "1")]


async def test_a_value_nobody_asked_for_is_checked(hass: HomeAssistant, monkeypatch) -> None:
    ebusd = FakeEbusd("post_run")
    link = await _subscribed(hass, monkeypatch, ebusd)
    await link.async_keep_known(1_000_060.0)
    ebusd.published.clear()
    ebusd.heard("post_run", False)  # ebusd's poll, the value as known
    await link.async_keep_known(1_000_120.0)
    assert ebusd.published == []
    ebusd.heard("permanent", False)  # perhaps the echo of a write by somebody else
    await link.async_keep_known(1_000_180.0)
    assert ebusd.verbs == ["get"] and link.mode == "post_run"
    await link.async_keep_known(1_000_240.0)
    assert ebusd.verbs == ["get"]


async def test_the_notice_goes_with_the_choice(hass: HomeAssistant, monkeypatch) -> None:
    entry = await _running(hass, monkeypatch, FakeEbusd("post_run"), options=RELEASED)
    await _choose(hass, "active", CONTROL)
    await _cycle(hass, entry)
    assert _issue(hass) is not None
    await _choose(hass, "permanent")
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=11))  # past the refresh debouncer
    await hass.async_block_till_done()
    assert _issue(hass) is None


async def test_an_unconfirmed_write_is_read_again_with_the_next_cycle(hass: HomeAssistant, monkeypatch) -> None:
    ebusd = FakeEbusd("post_run")
    ebusd.silent_after_write = True
    entry = await _running(hass, monkeypatch, ebusd)
    with monkeypatch.context() as patch:
        patch.setattr(entry.runtime_data, "async_request_refresh", AsyncMock())  # the next cycle is the one below
        with pytest.raises(HomeAssistantError):
            await _choose(hass, "permanent")
    await hass.async_block_till_done()
    assert hass.states.get(SELECT).state == "unavailable"
    ebusd.value, ebusd.published = "permanent", []
    await _cycle(hass, entry)
    assert ebusd.verbs == ["get"] and hass.states.get(SELECT).state == "permanent"


@pytest.mark.parametrize(
    ("value", "reads_at"),
    [
        (None, [60, 660, 1260, *range(1260 + 3600, 13 * 3600, 3600)]),
        ("post_run", [60, 60 + 6 * 3600, 60 + 12 * 3600]),
    ],
)
async def test_reads_are_rare(hass: HomeAssistant, monkeypatch, value, reads_at) -> None:
    ebusd = FakeEbusd(value)
    link = await _link(hass, monkeypatch, ebusd)
    start, read = 1_000_000, []
    for offset in range(0, 13 * 3600, 60):
        before = len(ebusd.published)
        await link.async_keep_known(float(start + offset))
        if len(ebusd.published) > before:
            read.append(offset)
    assert read == reads_at


async def test_an_old_value_counts_as_unknown(hass: HomeAssistant, monkeypatch) -> None:
    ebusd = FakeEbusd("post_run")
    link = await _link(hass, monkeypatch, ebusd)
    clock = [1_000_000.0]
    monkeypatch.setattr(pump_mode_ebusd.time, "time", lambda: clock[0])
    await link.async_keep_known(clock[0])
    ebusd.heard("post_run", False)
    clock[0] += pump_mode_ebusd.STALE_S
    assert link.mode == "post_run"
    clock[0] += 1
    assert link.mode is None


async def test_unloading_ends_the_listening(hass: HomeAssistant, monkeypatch) -> None:
    ebusd = FakeEbusd("post_run")
    entry = await _running(hass, monkeypatch, ebusd)
    assert ebusd.heard is not None
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert ebusd.heard is None


async def test_nothing_is_subscribed_without_mqtt(hass: HomeAssistant) -> None:
    assert await executors.async_subscribe_ebus(hass, "ebusd/bai/HcPumpMode", lambda payload, retained: None) is None


def _mqtt_importable() -> bool:
    """MQTT of a Home Assistant newer than the test package does not import with that package's pinned libraries."""
    try:
        importlib.import_module("homeassistant.components.mqtt.config_flow")
    except ImportError:
        return False
    return True


@pytest.mark.skipif(not _mqtt_importable(), reason="MQTT of this Home Assistant does not import with the installed libraries")
async def test_the_subscription_hears_payload_and_retained(hass: HomeAssistant, mqtt_mock, mqtt_client_mock) -> None:
    heard: list[tuple[str, bool]] = []
    topic = "ebusd/bai/HcPumpMode"
    unsubscribe = await executors.async_subscribe_ebus(hass, topic, lambda payload, retained: heard.append((payload, retained)))
    assert unsubscribe is not None
    async_fire_mqtt_message(hass, topic, "post_run")
    async_fire_mqtt_message(hass, topic, "permanent", retain=True)
    await hass.async_block_till_done()
    assert heard == [("post_run", False), ("permanent", True)]
    unsubscribe()
    # the mocked client never closes its socket by itself, which would leave its keep-alive timer behind
    mqtt_client_mock.on_socket_close(mqtt_client_mock, None, Mock(fileno=Mock(return_value=-1)))
