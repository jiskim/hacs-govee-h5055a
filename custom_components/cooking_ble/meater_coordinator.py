"""Hold a connection to a MEATER 2 Plus base (its charger).

We never talk to the probe itself. The base is the kit's "Plus" relay (device
type 0x70, "MEATER+"): it keeps its own link to the probe and serves the
probe's temperatures and battery, plus its own battery, the probe's link state
and signal, and its chip temperature. It runs on the charger's AAA cell.

Unlike the Anova, the base is not polled with short connections: it drops an
idle link within seconds. So we connect once, subscribe to the temperature
notifications, and read the temperature every KEEPALIVE_INTERVAL to keep the
link busy (notifications alone did not hold it in the reference integration).
A failed read or a disconnect drops the client; the next tick reconnects as
soon as a connectable adapter or proxy hears the base again.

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
    MEATER_CHAR_BATTERY,
    MEATER_CHAR_CHIP_TEMPERATURE,
    MEATER_CHAR_PLUS_BATTERY,
    MEATER_CHAR_PROBE_RSSI,
    MEATER_CHAR_PROBE_STATE,
    MEATER_CHAR_TEMPERATURE,
    MEATER_GRACE,
    MEATER_KEEPALIVE_INTERVAL,
)
from .meater import (
    parse_battery,
    parse_chip_temperature,
    parse_plus_battery,
    parse_probe_rssi,
    parse_probe_state,
    parse_temperatures,
)

_LOGGER = logging.getLogger(__name__)

READ_TIMEOUT = 5
BATTERY_EVERY = 12  # keepalive ticks between battery reads (about a minute)
ERRORS = (BleakError, BleakNotFoundError, TimeoutError, EOFError)
# Read on the same link, as the MEATER app does: uuid -> (value key, decoder).
EXTRAS = {
    MEATER_CHAR_PLUS_BATTERY: ("charger_battery", parse_plus_battery),
    MEATER_CHAR_PROBE_STATE: ("probe_state", parse_probe_state),
    MEATER_CHAR_PROBE_RSSI: ("probe_rssi", parse_probe_rssi),
    MEATER_CHAR_CHIP_TEMPERATURE: ("chip_temperature", parse_chip_temperature),
}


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
        if CONF_MEATER_CHARGER in entry.data:
            # v1.3.x guessed a charger from advertisements; that decode was wrong.
            hass.config_entries.async_update_entry(
                entry,
                data={k: v for k, v in entry.data.items() if k != CONF_MEATER_CHARGER},
            )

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
            # A connected base stops advertising: this is the RSSI from before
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
            # the base answers with zeros.
            if self._tick % BATTERY_EVERY == 0 or self.data.values.get("battery") is None:
                await self._read_battery()
            if self._tick % BATTERY_EVERY == 0:
                await self._read_extras()
        except ERRORS as err:
            await self._drop()
            if self.fresh:
                # Inside the grace: keep the last values, try again next tick.
                _LOGGER.debug("MEATER %s: %s; retrying", self.address, err)
                return self.data
            raise UpdateFailed(f"base not reachable: {err}") from err
        return self.data

    async def _connect(self) -> None:
        device = bluetooth.async_ble_device_from_address(
            self.hass, self.address, connectable=True
        )
        if device is None:
            raise BleakNotFoundError(
                "base not advertising to any connectable adapter or proxy "
                "(out of range, battery out, or held by the MEATER app)"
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
            # Free the base's only connection slot, or every retry fails.
            with contextlib.suppress(*ERRORS):
                await client.disconnect()
            raise
        self._client = client
        self._tick = 0
        _LOGGER.info("Connected to MEATER %s", self.address)
        with contextlib.suppress(*ERRORS):
            await client.start_notify(MEATER_CHAR_BATTERY, self._on_battery)
        for uuid in EXTRAS:
            with contextlib.suppress(*ERRORS):
                await client.start_notify(uuid, self._on_extra)
        await self._read_battery()
        await self._read_extras()

    async def _read_extras(self) -> None:
        """The Plus's battery, probe link, probe signal and chip temperature; all optional."""
        if self._client is None:
            return
        changed = False
        for uuid in EXTRAS:
            with contextlib.suppress(*ERRORS):
                data = await asyncio.wait_for(
                    self._client.read_gatt_char(uuid), READ_TIMEOUT
                )
                changed |= self._handle_extra(uuid, bytes(data))
        if changed:
            self.async_update_listeners()

    def _on_extra(self, sender: object, data: bytearray) -> None:
        uuid = str(getattr(sender, "uuid", sender)).lower()
        if uuid in EXTRAS and self._handle_extra(uuid, bytes(data)):
            self.async_update_listeners()

    def _handle_extra(self, uuid: str, raw: bytes) -> bool:
        key, parse = EXTRAS[uuid]
        _LOGGER.debug("MEATER %s %s %s", self.address, key, raw.hex())
        value = parse(raw)
        values = self.data.values
        if key == "charger_battery":
            values["raw_charger_battery"] = raw.hex()
            if value is None:
                return False  # keep the last good one
        if values.get(key) == value:
            return False
        values[key] = value
        return True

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

    async def async_shutdown(self) -> None:
        """Release the base so the MEATER app can have it."""
        await super().async_shutdown()
        await self._drop()

