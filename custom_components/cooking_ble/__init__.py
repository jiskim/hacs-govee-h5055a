"""Bluetooth cooking thermometers and cookers.

- Govee H5055A BBQ thermometer: decoded from passive advertisements.
- Anova Precision Cooker (classic Bluetooth model): polled over a connection.
- MEATER 2 Plus: one persistent connection to its base, which relays the probe.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
import time

from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.util import dt as dt_util

from .anova_client import AnovaClient
from .anova_coordinator import AnovaCoordinator
from .const import (
    CONF_MODEL,
    DOMAIN,
    H5055A_MANUFACTURER_ID,
    MODEL_ANOVA,
    MODEL_MEATER,
    SIGNAL_UPDATE,
)
from .h5055a import parse
from .meater_coordinator import MeaterCoordinator

PLATFORMS = {
    MODEL_ANOVA: [
        Platform.BINARY_SENSOR,
        Platform.NUMBER,
        Platform.SENSOR,
        Platform.SWITCH,
    ],
    MODEL_MEATER: [Platform.BINARY_SENSOR, Platform.SENSOR],
}
DEFAULT_PLATFORMS = [Platform.BINARY_SENSOR, Platform.SENSOR]


@dataclass
class H5055AData:
    """Latest decoded values for one thermometer."""

    address: str
    values: dict[str, float | int | str | None] = field(default_factory=dict)
    available: bool = False
    last_seen: datetime | None = None
    rssi: int | None = None

    @property
    def device_info(self) -> DeviceInfo:
        # No bluetooth connection here on purpose: it would merge this device
        # into govee_ble's device for the same address.
        return DeviceInfo(
            identifiers={(DOMAIN, self.address)},
            manufacturer="Govee",
            model="H5055A",
            name=f"Govee H5055A {self.address[-5:].replace(':', '')}",
        )


type CookingConfigEntry = ConfigEntry[H5055AData | AnovaCoordinator | MeaterCoordinator]


def _platforms(entry: ConfigEntry) -> list[Platform]:
    return PLATFORMS.get(entry.data.get(CONF_MODEL), DEFAULT_PLATFORMS)


async def async_setup_entry(hass: HomeAssistant, entry: CookingConfigEntry) -> bool:
    """Set up one device."""
    model = entry.data.get(CONF_MODEL)
    if model == MODEL_ANOVA:
        await _setup_anova(hass, entry)
    elif model == MODEL_MEATER:
        await _setup_meater(hass, entry)
    else:
        _setup_h5055a(hass, entry)
    await hass.config_entries.async_forward_entry_setups(entry, _platforms(entry))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: CookingConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, _platforms(entry))


async def _setup_anova(hass: HomeAssistant, entry: CookingConfigEntry) -> None:
    """Poll the cooker; it may be unplugged, so a failed first read is fine.

    The entities stay unavailable until a poll finds it in range.
    """
    coordinator = AnovaCoordinator(hass, entry, AnovaClient())
    await coordinator.async_refresh()
    entry.runtime_data = coordinator


async def _setup_meater(hass: HomeAssistant, entry: CookingConfigEntry) -> None:
    """Connect to the base; it may be out of range, so a failed first try is fine.

    The coordinator disconnects on unload (async_shutdown), freeing the base
    for the MEATER app.
    """
    coordinator = MeaterCoordinator(hass, entry)
    await coordinator.async_refresh()
    entry.runtime_data = coordinator
    coordinator.track_target()
    # New options apply in place: a reload would drop the link and the cook history.
    entry.async_on_unload(entry.add_update_listener(_meater_options_updated))


async def _meater_options_updated(hass: HomeAssistant, entry: CookingConfigEntry) -> None:
    entry.runtime_data.track_target()


def _setup_h5055a(hass: HomeAssistant, entry: CookingConfigEntry) -> None:
    """Listen for the thermometer's advertisements from every BLE source."""
    address: str = entry.unique_id
    data = entry.runtime_data = H5055AData(address)
    signal = SIGNAL_UPDATE.format(address)

    @callback
    def _process(service_info: bluetooth.BluetoothServiceInfoBleak) -> None:
        payload = service_info.manufacturer_data.get(H5055A_MANUFACTURER_ID)
        if payload is None or (parsed := parse(payload)) is None:
            return
        data.values.update(parsed)
        data.available = True
        data.rssi = service_info.rssi
        # service_info.time is monotonic; the replayed packet at startup can be old.
        data.last_seen = dt_util.utcnow() - timedelta(
            seconds=max(0.0, time.monotonic() - service_info.time)
        )
        async_dispatcher_send(hass, signal)

    @callback
    def _on_advertisement(
        service_info: bluetooth.BluetoothServiceInfoBleak,
        change: bluetooth.BluetoothChange,
    ) -> None:
        _process(service_info)

    @callback
    def _on_unavailable(service_info: bluetooth.BluetoothServiceInfoBleak) -> None:
        data.available = False
        async_dispatcher_send(hass, signal)

    if last := bluetooth.async_last_service_info(hass, address, connectable=False):
        _process(last)

    entry.async_on_unload(
        bluetooth.async_register_callback(
            hass,
            _on_advertisement,
            bluetooth.BluetoothCallbackMatcher(address=address, connectable=False),
            bluetooth.BluetoothScanningMode.PASSIVE,
        )
    )
    entry.async_on_unload(
        bluetooth.async_track_unavailable(
            hass, _on_unavailable, address, connectable=False
        )
    )
