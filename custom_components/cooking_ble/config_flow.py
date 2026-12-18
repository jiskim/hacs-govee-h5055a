"""Config flow for the Cooking BLE integration."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
    async_discovered_service_info,
)
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
)

from .const import (
    ANOVA_LOCAL_NAME,
    ANOVA_SERVICE_UUID,
    CONF_MODEL,
    CONF_REST_GAIN,
    CONF_TARGET_ENTITY,
    DEFAULT_REST_GAIN,
    DOMAIN,
    H5055A_MANUFACTURER_ID,
    H5055A_SERVICE_UUID,
    MEATER_LOCAL_NAME,
    MEATER_MANUFACTURER_ID,
    MEATER_ORIGINAL_SERVICE_UUID,
    MEATER_SERVICE_UUID,
    MEATER_TYPE_PLUS,
    MEATER_V2_PROBE_NAME,
    MEATER_V2_PROBE_SERVICE_UUID,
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
    """The MEATER 2 Plus relay we connect to; not the bare probe radio, not an original MEATER.

    Through a proxy often only the Apption Labs manufacturer data arrives (the
    name and service UUID ride in the scan response). Its first byte is the
    device type, as the MEATER app reads it: 0x70 is the 2 Plus. The bare
    second-generation probe radio ("MEATER2", type 0x10) only talks to the Plus.
    """
    uuids = set(info.service_uuids)
    if (
        info.name == MEATER_V2_PROBE_NAME
        or MEATER_V2_PROBE_SERVICE_UUID in uuids
        or MEATER_ORIGINAL_SERVICE_UUID in uuids
    ):
        return False
    if (adv := info.manufacturer_data.get(MEATER_MANUFACTURER_ID)) is not None:
        return len(adv) > 0 and adv[0] == MEATER_TYPE_PLUS
    return MEATER_SERVICE_UUID in uuids or info.name == MEATER_LOCAL_NAME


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

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return MeaterOptionsFlow()

    @classmethod
    @callback
    def async_supports_options_flow(cls, config_entry: ConfigEntry) -> bool:
        return config_entry.data.get(CONF_MODEL) == MODEL_MEATER

    def __init__(self) -> None:
        self._model: str | None = None
        self._discovered: dict[str, str] = {}
        self._models: dict[str, str] = {}

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        """Handle a device found by the bluetooth integration."""
        await self.async_set_unique_id(discovery_info.address)
        self._abort_if_unique_id_configured()
        if (model := _model(discovery_info)) is None:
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
            if info.address in current or (model := _model(info)) is None:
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


class MeaterOptionsFlow(OptionsFlow):
    """Cook estimates: where the target temperature comes from, and the rest gain."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        options = self.config_entry.options
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        CONF_TARGET_ENTITY,
                        description={"suggested_value": options.get(CONF_TARGET_ENTITY)},
                    ): EntitySelector(
                        EntitySelectorConfig(domain=["input_number", "number", "sensor"])
                    ),
                    vol.Required(
                        CONF_REST_GAIN,
                        default=options.get(CONF_REST_GAIN, DEFAULT_REST_GAIN),
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=0, max=3, step=0.05, mode=NumberSelectorMode.BOX
                        )
                    ),
                }
            ),
        )
