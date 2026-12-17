"""Shared entity for the MEATER 2 Plus (we connect to its base)."""

from __future__ import annotations

from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .meater_coordinator import MeaterCoordinator


class MeaterEntity(CoordinatorEntity[MeaterCoordinator]):
    """Shared device info; available while the data is fresh."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: MeaterCoordinator, key: str) -> None:
        super().__init__(coordinator)
        address = coordinator.address
        self._attr_unique_id = f"{address}-{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, address)},
            connections={(CONNECTION_BLUETOOTH, address)},
            manufacturer="Apption Labs",
            model="MEATER 2 Plus",
            name=f"MEATER 2 Plus {address[-5:].replace(':', '')}",
        )

    @property
    def available(self) -> bool:
        # Not last_update_success: a drop inside the grace keeps the last values.
        return self.coordinator.fresh
