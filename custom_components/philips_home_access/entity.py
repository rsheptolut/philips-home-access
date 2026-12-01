"""Shared base entity (device grouping + availability)."""
from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .access_log import AccessLog
from .const import DOMAIN
from .coordinator import PhilipsCoordinator
from .homeaccess import Lock, LockState


def device_info_for(esn: str, lock: Lock | None) -> DeviceInfo:
    """The HA device for one esn (lock, accessory or gateway).

    Parent links (accessory -> lock, lock -> gateway) are not set here:
    DeviceInfo's via_device is deprecated, so __init__ links devices by id.
    """
    raw = lock.raw if lock else {}
    return DeviceInfo(
        identifiers={(DOMAIN, esn)},
        name=lock.nickname if lock and lock.nickname else esn,
        manufacturer="Philips",
        model=raw.get("productModel"),
        sw_version=(raw.get("lockSoftwareVersion") or raw.get("gatewayVersion")
                    or raw.get("wifiVersion")),
        serial_number=esn,
    )


class PhilipsLockEntity(CoordinatorEntity[PhilipsCoordinator]):
    """Base for all entities of one lock (device = the lock, keyed by esn)."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: PhilipsCoordinator, esn: str) -> None:
        super().__init__(coordinator)
        self._esn = esn

    @property
    def _lock_state(self) -> LockState | None:
        return self.coordinator.data.get(self._esn)

    @property
    def available(self) -> bool:
        st = self._lock_state
        return super().available and st is not None and st.online

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for(self._esn, self.coordinator.locks.get(self._esn))


class PhilipsAccessLogEntity(PhilipsLockEntity):
    """Base for entities fed by the lock's access log.

    Off by default. The log needs a live token where the poll may not, so
    reading it can re-login and sign out a phone app on the same account; and
    it records people's comings and goings. The log is read only while one of
    these is enabled.
    """

    _attr_entity_registry_enabled_default = False

    @property
    def _log(self) -> AccessLog | None:
        return self.coordinator.access_logs.get(self._esn)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.coordinator.watch_access_log(self._esn))
        # Read it soon, rather than at the next poll (up to 15 min away) -- but
        # not before this entity's first state is written: an event must be a
        # change from that, or it is mistaken for the entity appearing.
        self.coordinator.config_entry.async_create_background_task(
            self.hass, self.coordinator.async_request_refresh(),
            name=f"{DOMAIN}_access_log", eager_start=False)
