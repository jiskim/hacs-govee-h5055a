"""Config flow for the Cooking BLE integration."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
    async_discovered_service_info,
)
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_ADDRESS

from .const import (
    ANOVA_LOCAL_NAME,
    ANOVA_SERVICE_UUID,
    CONF_MEATER_CHARGER,
    CONF_MODEL,
    DOMAIN,
    H5055A_MANUFACTURER_ID,
    H5055A_SERVICE_UUID,
    MEATER_CHARGER_NAME,
    MEATER_CHARGER_SERVICE_UUID,
    MEATER_LOCAL_NAME,
    MEATER_MANUFACTURER_ID,
    MEATER_ORIGINAL_SERVICE_UUID,
    MEATER_SERVICE_UUID,
    MODEL_ANOVA,
    MODEL_H5055A,
    MODEL_MEATER,
)
from .h5055a import parse


def _model(info: BluetoothServiceInfoBleak) -> str | None:
    """Which supported device this is, if any."""
    payload = info.manufacturer_data.get(H5055A_MANUFACTURER_ID)
    if (
        H5055A_SERVICE_UUID in info.service_uuids
        and payload is not None
        and parse(payload) is not None
    ):
        return MODEL_H5055A
    if info.name == ANOVA_LOCAL_NAME and ANOVA_SERVICE_UUID in info.service_uuids:
        return MODEL_ANOVA
    if _is_meater_probe(info):
        return MODEL_MEATER
    return None


def _is_meater_probe(info: BluetoothServiceInfoBleak) -> bool:
    """A MEATER 2 Plus probe, not its charger and not an original MEATER.

    Through a proxy the probe often shows only the Apption Labs manufacturer
    data: its name and service UUID ride in the scan response, which arrives
    late or not at all. The charger looks the same until its name or service
    arrives; the flow sorts that out with _probably_charger.
    """
    uuids = set(info.service_uuids)
    if (
        info.name == MEATER_CHARGER_NAME
        or MEATER_CHARGER_SERVICE_UUID in uuids
        or MEATER_ORIGINAL_SERVICE_UUID in uuids
    ):
        return False
    return (
        MEATER_SERVICE_UUID in uuids
        or info.name == MEATER_LOCAL_NAME
        or MEATER_MANUFACTURER_ID in info.manufacturer_data
    )


def _names_itself_probe(info: BluetoothServiceInfoBleak) -> bool:
    """The probe's own name ("meater2", or "MEATER+" as habluetooth saw it) or service."""
    return MEATER_SERVICE_UUID in info.service_uuids or (
        info.name.lower().startswith("meater") and info.name != MEATER_CHARGER_NAME
    )


TITLES = {
    MODEL_H5055A: "Govee H5055A",
    MODEL_ANOVA: "Anova",
    MODEL_MEATER: "MEATER 2 Plus",
}


def _title(model: str, address: str) -> str:
    return f"{TITLES[model]} {address[-5:].replace(':', '')}"


class CookingConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow."""

    VERSION = 1

    def __init__(self) -> None:
        self._model: str | None = None
        self._discovered: dict[str, str] = {}
        self._models: dict[str, str] = {}

    def _probably_charger(self, model: str, info: BluetoothServiceInfoBleak) -> bool:
        """A nameless Apption device is the charger once a probe is set up.

        On 2026-12-17 the charger, advertising without its name, was offered
        and added as a second probe. One probe per kit: if a MEATER probe is
        configured, or this address is already some probe's charger, only a
        device that names itself a probe counts as one.
        """
        if model != MODEL_MEATER or _names_itself_probe(info):
            return False
        entries = self._async_current_entries(include_ignore=False)
        return any(
            e.data.get(CONF_MODEL) == MODEL_MEATER
            and e.unique_id != info.address
            for e in entries
        ) or any(e.data.get(CONF_MEATER_CHARGER) == info.address for e in entries)

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        """Handle a device found by the bluetooth integration."""
        await self.async_set_unique_id(discovery_info.address)
        self._abort_if_unique_id_configured()
        if (model := _model(discovery_info)) is None or self._probably_charger(
            model, discovery_info
        ):
            return self.async_abort(reason="not_supported")
        self._model = model
        self.context["title_placeholders"] = {
            "name": _title(model, discovery_info.address)
        }
        return await self.async_step_bluetooth_confirm()

    async def async_step_bluetooth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm a discovered device."""
        assert self._model is not None and self.unique_id is not None
        title = _title(self._model, self.unique_id)
        if user_input is not None:
            return self.async_create_entry(title=title, data={CONF_MODEL: self._model})
        self._set_confirm_only()
        return self.async_show_form(
            step_id="bluetooth_confirm", description_placeholders={"name": title}
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick a device from the ones currently advertising."""
        if user_input is not None:
            address = user_input[CONF_ADDRESS]
            await self.async_set_unique_id(address, raise_on_progress=False)
            self._abort_if_unique_id_configured()
            return self.async_create_entry(
                title=self._discovered[address],
                data={CONF_MODEL: self._models[address]},
            )

        current = self._async_current_ids(include_ignore=False)
        for info in async_discovered_service_info(self.hass, connectable=False):
            if (
                info.address in current
                or (model := _model(info)) is None
                or self._probably_charger(model, info)
            ):
                continue
            self._discovered[info.address] = _title(model, info.address)
            self._models[info.address] = model
        if not self._discovered:
            return self.async_abort(reason="no_devices_found")
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {vol.Required(CONF_ADDRESS): vol.In(self._discovered)}
            ),
        )
