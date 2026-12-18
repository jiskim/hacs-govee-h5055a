"""Sensors: Govee H5055A probes, the Anova water temperature, the MEATER 2 Plus."""

from __future__ import annotations

from datetime import datetime
import time
from typing import Any

from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    EntityCategory,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util.unit_conversion import TemperatureConverter

from . import CookingConfigEntry, H5055AData
from .anova_entity import AnovaEntity
from .const import (
    CONF_MODEL,
    CONF_REST_GAIN,
    DEFAULT_REST_GAIN,
    LAST_SEEN_STEP,
    MODEL_ANOVA,
    MODEL_MEATER,
    SIGNAL_STEP,
    SIGNAL_UPDATE,
)
from .meater_coordinator import MeaterCoordinator
from .meater import PROBE_STATE_OPTIONS
from .meater_entity import MeaterEntity
from .meater_estimate import PHASES


def _probe(n: int) -> SensorEntityDescription:
    return SensorEntityDescription(
        key=f"probe_{n}",
        translation_key="probe",
        translation_placeholders={"probe": str(n)},
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=1,
    )


DESCRIPTIONS = (
    *(_probe(n) for n in range(1, 7)),
    SensorEntityDescription(
        key="battery",
        device_class=SensorDeviceClass.BATTERY,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    SensorEntityDescription(
        key="raw",
        translation_key="raw",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
    ),
)


def _meater_temperature(
    key: str, enabled: bool = True, **kwargs: object
) -> SensorEntityDescription:
    # Cooking temperatures: degF by default, the user's convention.
    return SensorEntityDescription(
        key=key,
        translation_key=kwargs.pop("translation_key", key),
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_unit_of_measurement=UnitOfTemperature.FAHRENHEIT,
        suggested_display_precision=1,
        entity_registry_enabled_default=enabled,
        **kwargs,
    )


MEATER_DESCRIPTIONS = (
    _meater_temperature("internal"),
    _meater_temperature("ambient"),
    # Sensor 1 is the tip; the others run up the shaft. Internal is their minimum.
    *(
        _meater_temperature(
            f"sensor_{n}",
            enabled=False,
            translation_key="sensor",
            translation_placeholders={"sensor": str(n)},
        )
        for n in range(1, 6)
    ),
    SensorEntityDescription(
        key="battery",
        device_class=SensorDeviceClass.BATTERY,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    SensorEntityDescription(
        key="raw",
        translation_key="raw",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
    ),
    SensorEntityDescription(
        key="raw_battery",
        translation_key="raw_battery",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
    ),
    # Read from the Plus on the same link, as the MEATER app does (see meater.py).
    SensorEntityDescription(
        key="charger_battery",
        translation_key="charger_battery",
        device_class=SensorDeviceClass.BATTERY,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    SensorEntityDescription(
        key="raw_charger_battery",
        translation_key="raw_charger_battery",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
    ),
    SensorEntityDescription(
        key="probe_state",
        translation_key="probe_state",
        device_class=SensorDeviceClass.ENUM,
        options=PROBE_STATE_OPTIONS,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    SensorEntityDescription(
        key="probe_rssi",
        translation_key="probe_rssi",
        device_class=SensorDeviceClass.SIGNAL_STRENGTH,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    SensorEntityDescription(
        key="chip_temperature",
        translation_key="chip_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=1,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
    ),
)


# Cook estimates (meater_estimate.py), redone every minute.
MEATER_ESTIMATE_DESCRIPTIONS = (
    SensorEntityDescription(
        key="estimated_finish",
        translation_key="estimated_finish",
        device_class=SensorDeviceClass.TIMESTAMP,
    ),
    SensorEntityDescription(
        key="pull_at",
        translation_key="pull_at",
        device_class=SensorDeviceClass.TIMESTAMP,
    ),
    _meater_temperature("rest_peak"),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CookingConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors."""
    if entry.data.get(CONF_MODEL) == MODEL_ANOVA:
        coordinator = entry.runtime_data
        async_add_entities(
            [
                AnovaWaterTemperature(coordinator, "water_temperature"),
                AnovaLastSeen(coordinator, "last_seen"),
                AnovaSignalStrength(coordinator, "signal_strength"),
            ]
        )
        return
    if entry.data.get(CONF_MODEL) == MODEL_MEATER:
        coordinator = entry.runtime_data
        async_add_entities(
            [
                *(MeaterSensor(coordinator, d) for d in MEATER_DESCRIPTIONS),
                *(MeaterEstimateSensor(coordinator, d) for d in MEATER_ESTIMATE_DESCRIPTIONS),
                MeaterCookPhase(coordinator),
                MeaterLastSeen(coordinator, "last_seen"),
                MeaterSignalStrength(coordinator, "signal_strength"),
            ]
        )
        return
    async_add_entities(
        [
            *(H5055ASensor(entry.runtime_data, d) for d in DESCRIPTIONS),
            H5055ALastSeen(entry.runtime_data),
            H5055ASignalStrength(entry.runtime_data),
        ]
    )


class H5055ASensor(SensorEntity):
    """One value decoded from the thermometer's advertisements."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, data: H5055AData, description: SensorEntityDescription) -> None:
        self.entity_description = description
        self._data = data
        self._attr_unique_id = f"{data.address}-{description.key}"
        self._attr_device_info = data.device_info

    @property
    def available(self) -> bool:
        # An unplugged probe decodes to None and shows as unavailable.
        return (
            self._data.available
            and self._data.values.get(self.entity_description.key) is not None
        )

    @property
    def native_value(self) -> float | int | str | None:
        return self._data.values.get(self.entity_description.key)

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


class AnovaWaterTemperature(AnovaEntity, SensorEntity):
    """Current water temperature of the Anova."""

    _attr_translation_key = "water_temperature"
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 1

    @property
    def native_unit_of_measurement(self) -> str:
        return self._unit

    @property
    def native_value(self) -> float | None:
        return self.coordinator.data.current if self.coordinator.data else None


class LastSeenSensor(RestoreSensor):
    """When the device was last heard from, kept across restarts.

    Stays available while the device is gone: that is when it matters.
    """

    _attr_translation_key = "last_seen"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_native_value: datetime | None = None

    @property
    def available(self) -> bool:
        return True

    def _seen_at(self) -> datetime | None:
        raise NotImplementedError

    def _live(self) -> bool:
        """Whether the device is being heard right now."""
        raise NotImplementedError

    def _advance(self) -> bool:
        """Take the newest time: at once when the device is gone, else hourly."""
        seen = self._seen_at()
        if seen is None:
            return False
        current = self._attr_native_value
        if current is not None and (
            seen <= current or (self._live() and seen - current < LAST_SEEN_STEP)
        ):
            return False
        self._attr_native_value = seen
        return True

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (last := await self.async_get_last_sensor_data()) and isinstance(
            last.native_value, datetime
        ):
            self._attr_native_value = last.native_value
        self._advance()


class H5055ALastSeen(LastSeenSensor):
    """Time of the thermometer's last decoded advertisement."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, data: H5055AData) -> None:
        self._data = data
        self._attr_unique_id = f"{data.address}-last_seen"
        self._attr_device_info = data.device_info

    def _seen_at(self) -> datetime | None:
        return self._data.last_seen

    def _live(self) -> bool:
        return self._data.available

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                SIGNAL_UPDATE.format(self._data.address),
                self._handle_update,
            )
        )

    @callback
    def _handle_update(self) -> None:
        if self._advance():
            self.async_write_ha_state()


class AnovaLastSeen(AnovaEntity, LastSeenSensor):
    """Time the cooker last answered a poll or a command."""

    @property
    def available(self) -> bool:
        # CoordinatorEntity comes first in the MRO and would hide a failed poll.
        return True

    def _seen_at(self) -> datetime | None:
        return self.coordinator.last_seen

    def _live(self) -> bool:
        return self.coordinator.last_update_success

    @callback
    def _handle_coordinator_update(self) -> None:
        if self._advance():
            self.async_write_ha_state()


class SignalStrengthSensor(SensorEntity):
    """RSSI of the best adapter or proxy hearing the device."""

    _attr_device_class = SensorDeviceClass.SIGNAL_STRENGTH
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = SIGNAL_STRENGTH_DECIBELS_MILLIWATT
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def icon(self) -> str:
        # Wi-Fi style bars, BLE thresholds: -60 excellent ... below -90 almost gone.
        rssi = self.native_value
        if not isinstance(rssi, (int, float)):
            return "mdi:wifi-strength-off-outline"
        for floor, bars in ((-60, "4"), (-70, "3"), (-80, "2"), (-90, "1")):
            if rssi >= floor:
                return f"mdi:wifi-strength-{bars}"
        return "mdi:wifi-strength-outline"


class H5055ASignalStrength(SignalStrengthSensor):
    """Signal strength of the thermometer's advertisements, at most once per SIGNAL_STEP."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, data: H5055AData) -> None:
        self._data = data
        self._attr_unique_id = f"{data.address}-signal_strength"
        self._attr_device_info = data.device_info
        self._written_at = 0.0
        self._written_available = False

    @property
    def available(self) -> bool:
        return self._data.available and self._data.rssi is not None

    async def async_added_to_hass(self) -> None:
        self._attr_native_value = self._data.rssi
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                SIGNAL_UPDATE.format(self._data.address),
                self._handle_update,
            )
        )

    @callback
    def _handle_update(self) -> None:
        now = time.monotonic()
        if (
            self.available == self._written_available
            and now - self._written_at < SIGNAL_STEP.total_seconds()
        ):
            return
        self._attr_native_value = self._data.rssi
        self._written_at = now
        self._written_available = self.available
        self.async_write_ha_state()


class AnovaSignalStrength(AnovaEntity, SignalStrengthSensor):
    """Signal strength of the cooker at the last successful poll."""

    @property
    def native_value(self) -> int | None:
        return self.coordinator.rssi


# Values that come from the probe itself: unknown while the base has lost it,
# rather than the last value it heard.
MEATER_PROBE_KEYS = frozenset(
    {"internal", "ambient", *(f"sensor_{n}" for n in range(1, 6)), "battery", "probe_rssi"}
)


class MeaterSensor(MeaterEntity, SensorEntity):
    """One value decoded from the probe."""

    def __init__(
        self, coordinator: MeaterCoordinator, description: SensorEntityDescription
    ) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def _probe_value(self) -> bool:
        return self.entity_description.key in MEATER_PROBE_KEYS

    @property
    def available(self) -> bool:
        if self._probe_value and self.coordinator.probe_lost:
            return super().available  # unknown, so a dropped probe shows
        return super().available and self.native_value is not None

    @property
    def native_value(self) -> float | int | str | None:
        if self._probe_value and self.coordinator.probe_lost:
            return None
        return self.coordinator.data.values.get(self.entity_description.key)


class MeaterLastSeen(MeaterEntity, LastSeenSensor):
    """Time of the probe's last temperature reading."""

    @property
    def available(self) -> bool:
        return True

    def _seen_at(self) -> datetime | None:
        return self.coordinator.last_seen

    def _live(self) -> bool:
        # A lost probe shows its last reading's time at once, like a lost base.
        return self.coordinator.fresh and not self.coordinator.probe_lost

    @callback
    def _handle_coordinator_update(self) -> None:
        if self._advance():
            self.async_write_ha_state()


class MeaterSignalStrength(MeaterEntity, SignalStrengthSensor):
    """Base to Home Assistant, from the base's last advertisement (it stops while connected)."""

    _attr_translation_key = "base_signal"

    @property
    def native_value(self) -> int | None:
        return self.coordinator.rssi


class MeaterEstimateSensor(MeaterSensor):
    """A cook estimate: unknown (not unavailable) when there is nothing to estimate.

    Also unknown while the probe is lost: the estimate stops at the last reading.
    """

    @property
    def available(self) -> bool:
        return self.coordinator.fresh

    @property
    def native_value(self) -> float | int | str | None:
        if self.coordinator.probe_lost:
            return None
        return self.coordinator.data.values.get(self.entity_description.key)


def _f(celsius: float | None, delta: bool = False) -> float | None:
    """degC to degF for the attributes (cooking temperatures are read in F)."""
    if celsius is None:
        return None
    if delta:
        return round(celsius * 9 / 5, 1)
    return round(
        TemperatureConverter.convert(
            celsius, UnitOfTemperature.CELSIUS, UnitOfTemperature.FAHRENHEIT
        ),
        1,
    )


class MeaterCookPhase(MeaterEstimateSensor):
    """What the cook is doing, plus the numbers behind the estimates."""

    def __init__(self, coordinator: MeaterCoordinator) -> None:
        super().__init__(
            coordinator,
            SensorEntityDescription(
                key="cook_phase",
                translation_key="cook_phase",
                device_class=SensorDeviceClass.ENUM,
                options=PHASES,
            ),
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        est = self.coordinator.estimate
        if est is None:
            return None
        attrs: dict[str, Any] = {
            # Newton k of the core: the fraction of its gap to the air it closes per hour.
            "heating_rate": None if est.k_core is None else round(est.k_core, 3),
            "best_heating_rate": None if est.k_peak is None else round(est.k_peak, 3),
            "air_f": _f(est.air),
            "sensors_in_meat": est.in_meat,
            # The MEATER app's own rule (core only), for comparison with ours.
            "meater_style_rest_peak_f": _f(est.meater_rest_peak),
            "meater_style_rest_minutes": None
            if est.meater_rest_minutes is None
            else round(est.meater_rest_minutes),
            "rest_gain": self.coordinator.config_entry.options.get(
                CONF_REST_GAIN, DEFAULT_REST_GAIN
            ),
        }
        if rest := est.last_rest:
            attrs |= {
                "last_rest_pulled_f": _f(rest["pulled_core"]),
                "last_rest_peak_f": _f(rest["peak_core"]),
                "last_rest_predicted_rise_f": _f(rest["predicted_rise"], delta=True),
                "last_rest_actual_rise_f": _f(rest["actual_rise"], delta=True),
                "last_rest_measured_gain": rest.get("measured_gain"),
                "last_rest_meater_style_predicted_rise_f": _f(
                    rest["meater_predicted_rise"], delta=True
                ),
                "last_rest_minutes_to_peak": rest["actual_rest_minutes"],
                "last_rest_meater_style_predicted_minutes": rest.get(
                    "meater_predicted_rest_minutes"
                ),
            }
        return attrs
