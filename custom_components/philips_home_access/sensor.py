"""Sensor platform: battery level, and who last unlocked."""
from __future__ import annotations

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import PhilipsCoordinator
from .entity import PhilipsAccessLogEntity, PhilipsLockEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: PhilipsCoordinator = hass.data[DOMAIN][entry.entry_id]
    # Every tracked esn, accessories included: the door sensor runs on its own
    # battery, separate from the lock's, and both are worth surfacing.
    # (A gateway has no battery and is never tracked.)
    async_add_entities(PhilipsBatterySensor(coordinator, esn)
                       for esn in coordinator.data)
    async_add_entities(PhilipsLastUnlockedBySensor(coordinator, esn)
                       for esn in coordinator.lock_esns())


class PhilipsBatterySensor(PhilipsLockEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_name = "Battery"

    def __init__(self, coordinator: PhilipsCoordinator, esn: str) -> None:
        super().__init__(coordinator, esn)
        self._attr_unique_id = f"{esn}_battery"

    @property
    def native_value(self) -> int | None:
        st = self._lock_state
        return st.battery if st else None


class PhilipsLastUnlockedBySensor(PhilipsAccessLogEntity, SensorEntity):
    _attr_name = "Last unlocked by"

    def __init__(self, coordinator: PhilipsCoordinator, esn: str) -> None:
        super().__init__(coordinator, esn)
        self._attr_unique_id = f"{esn}_last_unlocked_by"

    @property
    def native_value(self) -> str | None:
        r = self._log.last_unlock if self._log else None
        return (r.name or r.method) if r else None

    @property
    def extra_state_attributes(self) -> dict | None:
        r = self._log.last_unlock if self._log else None
        if r is None:
            return None
        return {"method": r.method, "slot": r.slot,
                "time": dt_util.utc_from_timestamp(r.time).isoformat()}
