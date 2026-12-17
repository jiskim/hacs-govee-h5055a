"""Hold a connection to a MEATER 2 Plus probe.

Unlike the Anova, the probe is not polled with short connections: it drops an
idle link within seconds, and after a drop it can stop advertising
connectably until it goes back in its charger. So we connect once, subscribe
to the temperature notifications, and read the temperature every
KEEPALIVE_INTERVAL to keep the link busy (notifications alone did not hold it
in the reference integration). A failed read or a disconnect drops the client;
the next tick reconnects as soon as a connectable adapter or proxy hears the
probe again.

The refresh timer is the keepalive. Notifications update the entities with
async_update_listeners, not async_set_updated_data, which would push the next
refresh back on every notification and starve the keepalive.
"""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import dataclass, field
from datetime import datetime
import logging

from bleak.exc import BleakError
from bleak_retry_connector import (
    BleakClientWithServiceCache,
    BleakNotFoundError,
    establish_connection,
)

from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    CONF_MEATER_CHARGER,
    DOMAIN,
    MEATER_CHARGER_NAME,
    MEATER_CHARGER_SERVICE_UUID,
    MEATER_CHAR_BATTERY,
    MEATER_CHAR_TEMPERATURE,
    MEATER_GRACE,
    MEATER_KEEPALIVE_INTERVAL,
    MEATER_MANUFACTURER_ID,
)
from .meater import parse_battery, parse_charger_battery, parse_temperatures

_LOGGER = logging.getLogger(__name__)

READ_TIMEOUT = 5
BATTERY_EVERY = 12  # keepalive ticks between battery reads (about a minute)
ERRORS = (BleakError, BleakNotFoundError, TimeoutError, EOFError)


@dataclass
class MeaterState:
    """Latest decoded values; kept across reconnects."""

    values: dict[str, float | int | str | None] = field(default_factory=dict)


class MeaterCoordinator(DataUpdateCoordinator[MeaterState]):
    """Connects, keeps the link alive, and reconnects after a drop."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} meater {entry.unique_id}",
            update_interval=MEATER_KEEPALIVE_INTERVAL,
        )
        self.address: str = entry.unique_id
        self.data = MeaterState()
        self.last_seen: datetime | None = None
        self.rssi: int | None = None
        self._client: BleakClientWithServiceCache | None = None
        self._tick = 0
        self._warned_payload = False
        # The probe's charger, heard passively; adopted the first time it advertises.
        self.charger_address: str | None = entry.data.get(CONF_MEATER_CHARGER)
        self.charger_values: dict[str, int | str | None] = {}
        self.charger_available = False

    @property
    def connected(self) -> bool:
        return self._client is not None and self._client.is_connected

    @property
    def fresh(self) -> bool:
        """Data is recent enough to show: connected, or dropped less than MEATER_GRACE ago.

        The grace keeps a short drop and reconnect from flapping every entity.
        """
        if self.connected:
            return True
        return (
            self.last_seen is not None
            and dt_util.utcnow() - self.last_seen < MEATER_GRACE
        )

    async def _async_update_data(self) -> MeaterState:
        if info := bluetooth.async_last_service_info(
            self.hass, self.address, connectable=False
        ):
            # A connected probe stops advertising: this is the RSSI from before
            # the connection, or from a proxy that still hears it.
            self.rssi = info.rssi
        try:
            if not self.connected:
                await self._connect()
            assert self._client is not None
            self._tick += 1
            self._handle_temperature(
                await asyncio.wait_for(
                    self._client.read_gatt_char(MEATER_CHAR_TEMPERATURE), READ_TIMEOUT
                )
            )
            # Until the first real value, every tick: right after connecting
            # the probe answers with zeros.
            if self._tick % BATTERY_EVERY == 0 or self.data.values.get("battery") is None:
                await self._read_battery()
        except ERRORS as err:
            await self._drop()
            if self.fresh:
                # Inside the grace: keep the last values, try again next tick.
                _LOGGER.debug("MEATER %s: %s; retrying", self.address, err)
                return self.data
            raise UpdateFailed(f"probe not reachable: {err}") from err
        return self.data

    async def _connect(self) -> None:
        device = bluetooth.async_ble_device_from_address(
            self.hass, self.address, connectable=True
        )
        if device is None:
            raise BleakNotFoundError(
                "not advertising to any connectable adapter or proxy "
                "(in its charger, out of range, or held by the MEATER app)"
            )
        client = await establish_connection(
            BleakClientWithServiceCache,
            device,
            f"MEATER {self.address}",
            disconnected_callback=self._on_disconnect,
            max_attempts=2,
            ble_device_callback=lambda: bluetooth.async_ble_device_from_address(
                self.hass, self.address, connectable=True
            )
            or device,
        )
        try:
            await client.start_notify(MEATER_CHAR_TEMPERATURE, self._on_temperature)
        except ERRORS:
            # Free the probe's only connection slot, or every retry fails.
            with contextlib.suppress(*ERRORS):
                await client.disconnect()
            raise
        self._client = client
        self._tick = 0
        _LOGGER.info("Connected to MEATER %s", self.address)
        with contextlib.suppress(*ERRORS):
            await client.start_notify(MEATER_CHAR_BATTERY, self._on_battery)
        await self._read_battery()

    async def _read_battery(self) -> None:
        """Battery is optional: a failure here must not drop a working link."""
        if self._client is None:
            return
        with contextlib.suppress(*ERRORS):
            self._handle_battery(
                await asyncio.wait_for(
                    self._client.read_gatt_char(MEATER_CHAR_BATTERY), READ_TIMEOUT
                )
            )

    def _on_battery(self, _sender: object, data: bytearray) -> None:
        if self._handle_battery(data):
            self.async_update_listeners()

    def _handle_battery(self, data: bytes | bytearray) -> bool:
        raw = bytes(data)
        _LOGGER.debug("MEATER %s battery %s", self.address, raw.hex())
        if (battery := parse_battery(raw)) is None:
            return False  # not filled in yet: keep the last good value
        self.data.values["battery"] = battery
        self.data.values["raw_battery"] = raw.hex()
        return True

    def _on_temperature(self, _sender: object, data: bytearray) -> None:
        if self._handle_temperature(data):
            self.async_update_listeners()

    def _handle_temperature(self, data: bytes | bytearray) -> bool:
        raw = bytes(data)
        if (values := parse_temperatures(raw)) is None:
            # Empty right after connecting; anything else is a format we don't know.
            if raw and not self._warned_payload:
                self._warned_payload = True
                _LOGGER.warning(
                    "MEATER %s sent a %d-byte temperature payload (%s); only the "
                    "12-byte MEATER 2 Plus format is decoded",
                    self.address,
                    len(raw),
                    raw.hex(),
                )
            return False
        self.data.values.update(values)
        self.data.values["raw"] = raw.hex()
        self.last_seen = dt_util.utcnow()
        return True

    @callback
    def _on_disconnect(self, client: BleakClientWithServiceCache) -> None:
        if client is not self._client:
            return
        _LOGGER.info("MEATER %s disconnected", self.address)
        self._client = None
        self.async_update_listeners()

    async def _drop(self) -> None:
        client, self._client = self._client, None
        if client is not None:
            with contextlib.suppress(*ERRORS):
                await client.disconnect()

    @callback
    def async_start_charger_listener(self) -> None:
        """Listen to every Apption Labs advertisement for the charger.

        Its battery only rides in the advertisement: it refuses connections.
        """
        entry = self.config_entry
        assert entry is not None

        @callback
        def _on_advertisement(
            info: bluetooth.BluetoothServiceInfoBleak, _change: bluetooth.BluetoothChange
        ) -> None:
            if info.address != self.charger_address:
                if self.charger_address is not None or not self._looks_like_charger(info):
                    return
                self._adopt_charger(info.address)
            raw = info.manufacturer_data.get(MEATER_MANUFACTURER_ID)
            if raw is None:
                return
            changed = not self.charger_available or self.charger_values.get("raw") != raw.hex()
            self.charger_available = True
            self.charger_values = {
                "battery": parse_charger_battery(raw),
                "raw": raw.hex(),
            }
            if changed:
                self.async_update_listeners()

        entry.async_on_unload(
            bluetooth.async_register_callback(
                self.hass,
                _on_advertisement,
                bluetooth.BluetoothCallbackMatcher(
                    manufacturer_id=MEATER_MANUFACTURER_ID, connectable=False
                ),
                bluetooth.BluetoothScanningMode.PASSIVE,
            )
        )
        if self.charger_address:
            self._track_charger_unavailable()
        else:
            # Heard before setup (its name and service are merged in by now).
            seen = [
                info
                for info in bluetooth.async_discovered_service_info(self.hass, connectable=False)
                if self._looks_like_charger(info)
            ]
            # Prefer one that names itself; otherwise any other Apption device.
            seen.sort(key=lambda info: info.name != MEATER_CHARGER_NAME)
            if seen:
                _on_advertisement(seen[0], bluetooth.BluetoothChange.ADVERTISEMENT)

    def _looks_like_charger(self, info: bluetooth.BluetoothServiceInfoBleak) -> bool:
        """The charger names itself in a scan response that proxies often drop.

        Without it, it is any other Apption Labs device that is not a probe
        set up here (a neighbour's MEATER would also match; unlikely).
        """
        if info.name == MEATER_CHARGER_NAME or MEATER_CHARGER_SERVICE_UUID in info.service_uuids:
            return True
        if MEATER_MANUFACTURER_ID not in info.manufacturer_data:
            return False
        probes = {
            e.unique_id for e in self.hass.config_entries.async_entries(DOMAIN)
        }
        return info.address != self.address and info.address not in probes

    @callback
    def _adopt_charger(self, address: str) -> None:
        entry = self.config_entry
        assert entry is not None
        _LOGGER.info("MEATER %s: using charger %s", self.address, address)
        self.charger_address = address
        self.hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_MEATER_CHARGER: address}
        )
        self._track_charger_unavailable()

    @callback
    def _track_charger_unavailable(self) -> None:
        entry = self.config_entry
        assert entry is not None and self.charger_address is not None

        @callback
        def _gone(_info: bluetooth.BluetoothServiceInfoBleak) -> None:
            self.charger_available = False
            self.async_update_listeners()

        entry.async_on_unload(
            bluetooth.async_track_unavailable(
                self.hass, _gone, self.charger_address, connectable=False
            )
        )

    async def async_shutdown(self) -> None:
        """Release the probe so the MEATER app can have it."""
        await super().async_shutdown()
        await self._drop()

