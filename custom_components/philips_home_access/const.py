"""Constants for the Philips Home Access integration."""
from __future__ import annotations

from datetime import timedelta

from homeassistant.const import Platform

DOMAIN = "philips_home_access"
PLATFORMS = [Platform.LOCK, Platform.BINARY_SENSOR, Platform.SENSOR,
             Platform.EVENT]

# Config entry data keys
CONF_AREACODE = "areacode"
DEFAULT_AREACODE = "61"

# Options: esns of locks shown as state only (a read-only lock sensor instead
# of a lock entity) -- for locks the cloud won't lock/unlock remotely.
CONF_STATE_ONLY = "state_only"

# Poll intervals. Where a lock's datacenter has a realtime WebSocket, that's the
# primary update path and the poll is just a slow safety-net (also resynced on
# every WS reconnect). Datacenters without realtime (MQTT-only, not implemented)
# are poll-only, so they poll fast.
SLOW_POLL_INTERVAL = timedelta(minutes=15)
FAST_POLL_INTERVAL = timedelta(seconds=60)

# After a command to a lock no WebSocket covers, poll at these delays (s) to
# confirm it: the bolt takes a few seconds and device/list's openStatus lags.
FOLLOW_UP_REFRESHES = (5, 15)

# Access log. Read only while one of its (opt-in) entities is enabled, and then
# only when a poll shows the bolt moved, or this long after the last read.
ACCESS_LOG_INTERVAL = timedelta(minutes=15)
ACCESS_LOG_MAX_BACKOFF = timedelta(hours=6)   # failures double the interval
ACCESS_LOG_TRIES = 3   # polls to wait for the row of a move the poll has shown
ACCESS_LOG_MAX_PAGES = 5   # most to read when catching up
# A row that surfaces later than this (after a restart, say) raises no event.
ACCESS_EVENT_MAX_AGE = timedelta(minutes=15)
