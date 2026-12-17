"""Constants for the Cooking BLE integration."""

from datetime import timedelta

DOMAIN = "cooking_ble"

CONF_MODEL = "model"
MODEL_H5055A = "h5055a"
MODEL_ANOVA = "anova"
MODEL_MEATER = "meater2"

# Govee H5055A: passive advertisements.
H5055A_MANUFACTURER_ID = 0x0930
H5055A_SERVICE_UUID = "00005550-0000-1000-8000-00805f9b34fb"
SIGNAL_UPDATE = f"{DOMAIN}_update_{{}}"

# Anova Precision Cooker (classic Bluetooth model): polled over GATT.
ANOVA_LOCAL_NAME = "Anova"
ANOVA_SERVICE_UUID = "0000ffe0-0000-1000-8000-00805f9b34fb"
UPDATE_INTERVAL = timedelta(seconds=30)

# MEATER 2 Plus probe: one persistent GATT connection (see meater_coordinator.py).
MEATER_MANUFACTURER_ID = 0x037B  # Apption Labs; the charger uses it too
MEATER_SERVICE_UUID = "c9e2746c-59f1-4e54-a0dd-e1e54555cf8b"
MEATER_LOCAL_NAME = "meater2"  # the probe; the charger is "MEATER2"
MEATER_CHARGER_NAME = "MEATER2"
MEATER_CHARGER_SERVICE_UUID = "dcbb67ca-64fb-41a3-99d1-5d9fd8cf33ca"
CONF_MEATER_CHARGER = "charger_address"
MEATER_ORIGINAL_SERVICE_UUID = "a75cc7fc-c956-488f-ac2a-2dbc08b63a04"
MEATER_CHAR_TEMPERATURE = "7edda774-045e-4bbf-909b-45d1991a2876"
MEATER_CHAR_BATTERY = "2adb4877-68d8-4884-bd3c-d83853bf27b8"
# Read this often to keep the link busy: the probe drops an idle one in ~12 s.
MEATER_KEEPALIVE_INTERVAL = timedelta(seconds=5)
# Keep showing the last values this long after a drop while reconnecting.
MEATER_GRACE = timedelta(seconds=90)

# "Last seen" only moves in steps this big: the H5055A advertises every few
# seconds, and each new timestamp would be another row in the recorder.
LAST_SEEN_STEP = timedelta(minutes=1)
# Same reason for the H5055A's signal strength, which changes on nearly every packet.
SIGNAL_STEP = timedelta(minutes=1)
