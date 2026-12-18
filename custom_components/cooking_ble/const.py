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

# MEATER 2 Plus: one persistent GATT connection (see meater_coordinator.py).
# Apption Labs manufacturer data is [device type][8-byte serial, LE] - no battery.
MEATER_MANUFACTURER_ID = 0x037B
MEATER_TYPE_PLUS = 0x70  # SECOND_GENERATION_PLUS: the relay we connect to
MEATER_SERVICE_UUID = "c9e2746c-59f1-4e54-a0dd-e1e54555cf8b"
MEATER_LOCAL_NAME = "meater2"
# The bare second-generation probe radio (type 0x10): it only talks to the Plus.
MEATER_V2_PROBE_NAME = "MEATER2"
MEATER_V2_PROBE_SERVICE_UUID = "dcbb67ca-64fb-41a3-99d1-5d9fd8cf33ca"
MEATER_ORIGINAL_SERVICE_UUID = "a75cc7fc-c956-488f-ac2a-2dbc08b63a04"
MEATER_CHAR_TEMPERATURE = "7edda774-045e-4bbf-909b-45d1991a2876"
MEATER_CHAR_BATTERY = "2adb4877-68d8-4884-bd3c-d83853bf27b8"
MEATER_CHAR_PLUS_BATTERY = "22db81c4-d125-4e8f-99a4-3609e4c9a017"
MEATER_CHAR_PROBE_STATE = "e03c6ccc-2aa7-40a4-8a66-c98b599b737a"
MEATER_CHAR_PROBE_RSSI = "370aabe7-4837-4bee-aadc-cd1836dbce53"
MEATER_CHAR_CHIP_TEMPERATURE = "bb9b2404-fcfb-4b73-8acd-b1b08da3749d"
# Left in entry.data by v1.3.x, removed on setup.
CONF_MEATER_CHARGER = "charger_address"
# Read this often to keep the link busy: the base drops an idle one in ~12 s.
MEATER_KEEPALIVE_INTERVAL = timedelta(seconds=5)
# Keep showing the last values this long after a drop while reconnecting.
MEATER_GRACE = timedelta(seconds=90)
# Cook estimates (meater_estimate.py): options, and how often they are redone.
CONF_TARGET_ENTITY = "target_entity"
CONF_REST_GAIN = "rest_gain"
DEFAULT_REST_GAIN = 1.0
MEATER_ESTIMATE_EVERY = 60  # s

# "Last seen" moves at most this often while the device is live (each change is
# a logbook line; Connectivity already says it is live). When the device goes
# away the exact time of its last reading is written at once.
LAST_SEEN_STEP = timedelta(hours=1)
# Same reason for the H5055A's signal strength, which changes on nearly every packet.
SIGNAL_STEP = timedelta(minutes=1)
