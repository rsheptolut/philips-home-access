"""One lock's access log: when to read it, and what it last said."""
from __future__ import annotations

import logging

from .const import (
    ACCESS_LOG_INTERVAL,
    ACCESS_LOG_MAX_BACKOFF,
    ACCESS_LOG_MAX_PAGES,
    ACCESS_LOG_TRIES,
)
from .homeaccess import (
    AccessRecord,
    AuthError,
    HomeAccess,
    HomeAccessConnectionError,
)

_LOGGER = logging.getLogger(__name__)


class AccessLog:
    """Reads a lock's log sparingly, riding on the coordinator's poll.

    device/list's openStatusTime is the time of the newest lock/unlock row, so
    each poll already says whether there is anything new to read. A lock that
    doesn't report it is read every ACCESS_LOG_INTERVAL.
    """

    def __init__(self, client: HomeAccess, esn: str) -> None:
        self._client = client
        self._esn = esn
        self.watchers = 0
        self.records: list[AccessRecord] | None = None   # last read, oldest first
        self.last_unlock: AccessRecord | None = None
        self._seen: set[str] = set()       # row ids of the last read
        self._read_at = 0.0                # time.monotonic() of the last try
        self._failures = 0
        self._bolt_time: int | None = None
        self._tries = 0                    # reads made for that bolt time

    def _due(self, bolt_time: int | None, now: float) -> bool:
        interval = ACCESS_LOG_INTERVAL.total_seconds()
        if self._failures:
            interval = min(interval * 2 ** (self._failures - 1),
                           ACCESS_LOG_MAX_BACKOFF.total_seconds())
        elif self.records is None:
            return True
        elif (bolt_time is not None and self._tries < ACCESS_LOG_TRIES
              and not any(r.time == bolt_time for r in self.records)):
            # The bolt moved. The row can trail the poll by a second or two, so
            # look again on the next polls, but not for ever.
            return True
        return now - self._read_at >= interval

    async def async_update(self, bolt_time: int | None, now: float) -> None:
        """Read the log if it is due. Raises AuthError only for a refused login;
        any other failure backs off and leaves the last records in place."""
        if bolt_time != self._bolt_time:
            self._bolt_time, self._tries = bolt_time, 0
        if not self._due(bolt_time, now):
            return
        self._read_at = now
        self._tries += 1
        try:
            rows = await self._read()
        except AuthError as e:
            if e.code is not None:   # refused, rather than no token to hand
                raise
            self._failed(e)
        except (HomeAccessConnectionError, TimeoutError) as e:
            self._failed(e)
        else:
            self._failures = 0
            self._seen = {str(r.get("id")) for r in rows if isinstance(r, dict)}
            records = [r for r in map(AccessRecord.from_row, rows) if r]
            self.records = sorted(records, key=lambda r: r.order)
            for r in self.records:
                if r.action == "unlocked" and (
                        self.last_unlock is None or r.order > self.last_unlock.order):
                    self.last_unlock = r

    def _failed(self, err: Exception) -> None:
        log = _LOGGER.debug if self._failures else _LOGGER.warning
        log("Could not read the access log of %s (its datacenter may not have "
            "one): %s", self._esn, err)
        self._failures += 1

    async def _read(self) -> list:
        """Page 0, and further pages back to what the last read saw."""
        rows: list = []
        for page in range(ACCESS_LOG_MAX_PAGES if self._seen else 1):
            got = await self._client.async_access_log(self._esn, page)
            rows += got
            if not got or any(isinstance(r, dict) and str(r.get("id")) in self._seen
                              for r in got):
                break
        return rows
