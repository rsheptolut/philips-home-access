"""Event platform: each lock/unlock in the access log, and who did it."""
from __future__ import annotations

from datetime import datetime

from homeassistant.components.event import EventEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import ACCESS_EVENT_MAX_AGE, DOMAIN
from .coordinator import PhilipsCoordinator
from .entity import PhilipsAccessLogEntity
from .homeaccess import AccessRecord


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: PhilipsCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(PhilipsAccessEvent(coordinator, esn)
                       for esn in coordinator.lock_esns())


class PhilipsAccessEvent(PhilipsAccessLogEntity, EventEntity):
    _attr_name = "Access"
    _attr_event_types = ["unlocked", "locked"]

    def __init__(self, coordinator: PhilipsCoordinator, esn: str) -> None:
        super().__init__(coordinator, esn)
        self._attr_unique_id = f"{esn}_access"
        # `order` of the newest record dealt with
        self._mark: tuple[int, int, str] | None = None

    async def async_added_to_hass(self) -> None:
        # HA restores the last event with its attributes: that is the mark, so
        # a restart doesn't raise it again.
        last = self.state_attributes
        try:
            self._mark = (_epoch(last["recorded"]), _epoch(last["time"]),
                          last["record_id"])
        except (KeyError, TypeError, ValueError):
            pass   # none yet, or not one of ours
        await super().async_added_to_hass()

    @callback
    def _handle_coordinator_update(self) -> None:
        self._raise_new()
        super()._handle_coordinator_update()

    @callback
    def _raise_new(self) -> None:
        records = self._log.records if self._log else None
        if records is None:
            return
        if self._mark is None:
            # first read ever: history, not news
            self._mark = records[-1].order if records else (0, 0, "")
            return
        oldest = (dt_util.utcnow() - ACCESS_EVENT_MAX_AGE).timestamp()
        for r in records:
            if r.order <= self._mark:
                continue
            self._mark = r.order
            if r.recorded >= oldest:
                self._trigger_event(r.action, _attributes(r))
                self.async_write_ha_state()


def _epoch(iso: str) -> int:
    return int(datetime.fromisoformat(iso).timestamp())


def _iso(epoch: int) -> str:
    return dt_util.utc_from_timestamp(epoch).isoformat()


def _attributes(r: AccessRecord) -> dict:
    return {"name": r.name, "method": r.method, "slot": r.slot,
            "time": _iso(r.time), "recorded": _iso(r.recorded), "record_id": r.id}
