"""Connectivity: whether each device is currently reachable."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import CookingConfigEntry, H5055AData
from .anova_entity import AnovaEntity
from .const import CONF_MODEL, MODEL_ANOVA, MODEL_MEATER, SIGNAL_UPDATE
from .meater_entity import MeaterEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CookingConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the connectivity sensor."""
    if entry.data.get(CONF_MODEL) == MODEL_ANOVA:
        async_add_entities([AnovaConnected(entry.runtime_data, "connected")])
    elif entry.data.get(CONF_MODEL) == MODEL_MEATER:
        async_add_entities([MeaterConnected(entry.runtime_data, "connected")])
    else:
        async_add_entities([H5055AConnected(entry.runtime_data)])


class H5055AConnected(BinarySensorEntity):
    """On while the thermometer's advertisements are being heard."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, data: H5055AData) -> None:
        self._data = data
        self._attr_unique_id = f"{data.address}-connected"
        self._attr_device_info = data.device_info

    @property
    def is_on(self) -> bool:
        return self._data.available

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                SIGNAL_UPDATE.format(self._data.address),
                self._handle_update,
            )
        )

    @callback
    def _handle_update(self) -> None:
        self.async_write_ha_state()


class AnovaConnected(AnovaEntity, BinarySensorEntity):
    """On while the last poll reached the cooker."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def available(self) -> bool:
        # Reports the outage itself, so it never goes unavailable.
        return True

    @property
    def is_on(self) -> bool:
        return self.coordinator.last_update_success and self.coordinator.data is not None


class MeaterConnected(MeaterEntity, BinarySensorEntity):
    """On while Home Assistant holds the connection to the probe."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def available(self) -> bool:
        return True

    @property
    def is_on(self) -> bool:
        return self.coordinator.connected
