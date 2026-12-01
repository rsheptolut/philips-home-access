"""The access log inside Home Assistant (skipped where HA isn't installed).

    pip install pytest-homeassistant-custom-component
"""
import time as time_mod
from datetime import timedelta
from unittest.mock import patch

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant.core import State
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    mock_restore_cache_with_extra_data,
)

from custom_components.philips_home_access import access_log as access_log_mod
from custom_components.philips_home_access.access_log import AccessLog
from custom_components.philips_home_access.const import DOMAIN
from custom_components.philips_home_access.homeaccess import (
    AuthError,
    HomeAccess,
    HomeAccessResponseError,
    Lock,
)

ESN = "AB1234567890"
NOW = int(time_mod.time())


def _row(n, kind=1, at=None, **kw):
    at = NOW - 100 + n if at is None else at
    row = {"id": f"r{n}", "time": at, "type": kind, "createTime": (at + 1) * 1000}
    if kind == 1:
        row |= {"pwdType": 4, "pwdNum": 1, "pwdNickname": "Robin"}
    return {**row, **kw}


class _Cloud:
    """Stands in for the library: a log of rows, newest first, ten a page."""

    def __init__(self, *rows):
        self.rows = list(rows)
        self.reads = []
        self.error = None
        self.bolt_time = None

    async def async_access_log(self, esn, page=0):
        self.reads.append(page)
        if self.error:
            raise self.error
        newest = sorted(self.rows, key=lambda r: -r["createTime"])
        return newest[page * 10:page * 10 + 10]

    async def async_discover(self):
        rec = {"wifiSN": ESN, "lockNickname": "Front", "openStatus": 1, "power": 80}
        if self.bolt_time:
            rec["openStatusTime"] = self.bolt_time
        return [Lock.from_device_record(rec, "PhilipsSingapore")]

    @property
    def patched(self):
        return patch.multiple(
            HomeAccess,
            async_discover=lambda _s: self.async_discover(),
            async_locks=lambda _s: self.async_discover(),
            async_access_log=lambda _s, e, page=0: self.async_access_log(e, page),
            gateway_of=lambda _s, _l: None)


# -- when it is read --------------------------------------------------------
async def test_nothing_is_read_again_until_the_bolt_moves():
    cloud = _Cloud(_row(1))
    log = AccessLog(cloud, ESN)
    for t in range(0, 600, 60):
        await log.async_update(_row(1)["time"], t)
    assert len(cloud.reads) == 1
    cloud.rows.append(_row(2))
    await log.async_update(_row(2)["time"], 600)
    assert len(cloud.reads) == 2


async def test_a_late_row_is_waited_for_but_not_for_ever():
    cloud = _Cloud(_row(1))
    log = AccessLog(cloud, ESN)
    for t in range(0, 600, 60):
        await log.async_update(NOW + 50, t)     # its row never comes
    assert len(cloud.reads) == access_log_mod.ACCESS_LOG_TRIES


async def test_without_a_bolt_time_it_is_read_on_the_interval():
    cloud = _Cloud(_row(1))
    log = AccessLog(cloud, ESN)
    for t in range(0, 3600, 60):
        await log.async_update(None, t)
    assert len(cloud.reads) == 4


async def test_failures_back_off_and_keep_what_was_read(caplog):
    cloud = _Cloud(_row(1))
    log = AccessLog(cloud, ESN)
    await log.async_update(None, 0)
    cloud.error = HomeAccessResponseError("HTTP 404")
    for t in range(60, 86400, 60):
        await log.async_update(t, t)     # a busy bolt must not defeat the backoff
    assert len(cloud.reads) <= 10
    assert [r.id for r in log.records] == ["r1"]
    assert sum(r.levelname == "WARNING" for r in caplog.records) == 1
    cloud.error = None
    await log.async_update(None, 200000)
    await log.async_update(None, 200060)
    assert len(cloud.reads) <= 11, "back to the normal interval"


async def test_a_refused_login_is_passed_on_but_a_missing_token_is_not():
    cloud = _Cloud()
    cloud.error = AuthError("no token")
    await AccessLog(cloud, ESN).async_update(None, 0)
    cloud.error = AuthError("wrong password", code=1001)
    with pytest.raises(AuthError):
        await AccessLog(cloud, ESN).async_update(None, 0)


async def test_catching_up_reads_back_to_the_last_row_seen():
    cloud = _Cloud(_row(1))
    log = AccessLog(cloud, ESN)
    await log.async_update(None, 0)
    cloud.rows += [_row(n) for n in range(2, 25)]
    await log.async_update(None, 1000)
    assert cloud.reads == [0, 0, 1, 2]
    assert [r.id for r in log.records] == [f"r{n}" for n in range(1, 25)]
    cloud.rows = [_row(n) for n in range(100, 400)]
    cloud.reads.clear()
    await log.async_update(None, 2000)
    assert len(cloud.reads) == access_log_mod.ACCESS_LOG_MAX_PAGES


# -- the entities -----------------------------------------------------------
@pytest.fixture(autouse=True)
def _enable(request):
    if "hass" in request.fixturenames:
        request.getfixturevalue("enable_custom_integrations")


async def _setup(hass, cloud, enabled=True):
    entry = MockConfigEntry(domain=DOMAIN, unique_id="U1",
                            data={"email": "a@b.com", "password": "pw"})
    entry.add_to_hass(hass)
    if enabled:
        reg = er.async_get(hass)
        for platform, key in (("event", "access"), ("sensor", "last_unlocked_by")):
            reg.async_get_or_create(platform, DOMAIN, f"{ESN}_{key}",
                                    suggested_object_id=f"front_{key}",
                                    config_entry=entry, disabled_by=None)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    return entry


async def _poll(hass, entry):
    await hass.data[DOMAIN][entry.entry_id].async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)


def _collect(hass):
    fired = []
    hass.bus.async_listen("state_changed", lambda e: fired.append(
        e.data["new_state"].attributes.get("record_id"))
        if e.data["entity_id"] == "event.front_access" and e.data["new_state"]
        and e.data["old_state"]
        and e.data["old_state"].attributes.get("record_id")
        != e.data["new_state"].attributes.get("record_id") else None)
    return fired


async def test_off_by_default_and_then_never_read(hass):
    cloud = _Cloud(_row(1))
    with cloud.patched:
        entry = await _setup(hass, cloud, enabled=False)
        await _poll(hass, entry)
    assert cloud.reads == []
    ent = er.async_get(hass).async_get_entity_id("event", DOMAIN, f"{ESN}_access")
    assert er.async_get(hass).async_get(ent).disabled_by == "integration"


async def test_history_is_not_news_but_the_sensor_shows_it(hass):
    cloud = _Cloud(_row(1), _row(2, kind=2))
    fired = _collect(hass)
    with cloud.patched:
        await _setup(hass, cloud)
    assert fired == []
    st = hass.states.get("sensor.front_last_unlocked_by")
    assert st.state == "Robin" and st.attributes["method"] == "fingerprint"


async def test_each_new_row_fires_once_in_order(hass):
    cloud = _Cloud(_row(1))
    fired = _collect(hass)
    with cloud.patched:
        entry = await _setup(hass, cloud)
        cloud.rows += [_row(3, kind=2), _row(2)]
        cloud.bolt_time = _row(3)["time"]
        await _poll(hass, entry)
        await _poll(hass, entry)
    assert fired == ["r2", "r3"]
    st = hass.states.get("event.front_access")
    assert st.attributes["event_type"] == "locked"


def _restored(n):
    at = _row(n)["time"]
    iso = dt_util.utc_from_timestamp(at).isoformat()
    attrs = {"name": "Robin", "time": iso, "record_id": f"r{n}",
             "recorded": dt_util.utc_from_timestamp(at + 1).isoformat()}
    return (State("event.front_access", iso),
            {"last_event_type": "unlocked", "last_event_attributes": attrs})


async def test_a_restart_repeats_nothing_and_misses_nothing_recent(hass):
    mock_restore_cache_with_extra_data(hass, [_restored(2)])
    cloud = _Cloud(_row(1), _row(2), _row(3))
    fired = _collect(hass)
    with cloud.patched:
        await _setup(hass, cloud)
    assert fired == ["r3"]


async def test_old_rows_found_after_a_long_outage_raise_nothing(hass):
    mock_restore_cache_with_extra_data(hass, [_restored(-90000)])
    cloud = _Cloud(_row(1, at=NOW - 80000), _row(2, at=NOW - 70000))
    fired = _collect(hass)
    with cloud.patched:
        await _setup(hass, cloud)
    assert fired == []


async def test_an_empty_log(hass):
    cloud = _Cloud()
    fired = _collect(hass)
    with cloud.patched:
        entry = await _setup(hass, cloud)
        assert hass.states.get("sensor.front_last_unlocked_by").state == "unknown"
        cloud.rows.append(_row(1))
        cloud.bolt_time = _row(1)["time"]
        await _poll(hass, entry)
    assert fired == ["r1"]


async def test_a_datacenter_without_a_log_leaves_the_rest_working(hass):
    cloud = _Cloud()
    cloud.error = HomeAccessResponseError("HTTP 404")
    with cloud.patched:
        entry = await _setup(hass, cloud)
        await _poll(hass, entry)
    assert len(cloud.reads) == 1
    assert hass.states.get("lock.front").state == "locked"
    assert hass.states.get("event.front_access").state == "unknown"


async def test_unload_stops_reading(hass):
    cloud = _Cloud(_row(1))
    with cloud.patched:
        entry = await _setup(hass, cloud)
        coordinator = hass.data[DOMAIN][entry.entry_id]
        assert coordinator.access_logs[ESN].watchers == 2
        assert await hass.config_entries.async_unload(entry.entry_id)
        assert coordinator.access_logs == {}
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(hours=1))
        await hass.async_block_till_done()
    assert len(cloud.reads) == 1
