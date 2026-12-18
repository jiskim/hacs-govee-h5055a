"""Decode the MEATER 2 Plus probe (Apption Labs).

The probe gives nothing useful in its advertisement: temperatures come over a
GATT connection, and it takes one connection at a time (the MEATER app loses
the probe while we hold it).

Two characteristics in the probe's service (c9e2746c-...):

    temperature  7edda774-045e-4bbf-909b-45d1991a2876
        12 bytes, notified about once a second and readable: six signed int16
        little-endian, 1/32 degC each. Sensor 1 is the tip, sensors 2-5 run up
        the shaft, sensor 6 is the ambient sensor in the ceramic handle.
    battery      2adb4877-68d8-4884-bd3c-d83853bf27b8
        5 bytes; byte 0 is the charge in % (briefly reads 101 after a read).
        Both read as empty / all zeros for a moment after connecting.

The original MEATER / MEATER+ use the same characteristics with a 6-byte
temperature payload and a different encoding; they are not decoded here.

What the MEATER app (5.1.0) shows about the kit:

    Apption Labs manufacturer data is [device type][8-byte serial, LE]; it
    carries no battery. The device we connect to is type 0x70,
    SECOND_GENERATION_PLUS (it names itself "MEATER+"): a relay that holds the
    probe's own radio ("MEATER2", type 0x10, service dcbb67ca-...) and serves
    its temperatures. The app never connects to the bare probe radio either.

    On the same link the app also reads:
    Plus battery   22db81c4-...  1 byte % (or 3 bytes, % first); >100 = invalid
    probe state    e03c6ccc-...  byte 0: whether the probe is linked to the Plus
    probe RSSI     370aabe7-...  1 signed byte in dBm, 127 = none
    chip temp.     bb9b2404-...  int16 LE, 1/32 degC

Layout from the community decode in Emkraan/homeassistant-meater and
yyrliu/meater-pro-display, the rest from reading the MEATER app's Bluetooth
code; no code copied.
"""

from __future__ import annotations

import struct

TEMPERATURE_LEN = 12
SENSORS = 6
INTERNAL_SENSORS = range(1, 6)  # 1 = tip .. 5 = last one before the handle
AMBIENT_SENSOR = 6


def parse_temperatures(data: bytes) -> dict[str, float] | None:
    """Return sensor_1 .. sensor_6, internal and ambient in degC, or None if not 2 Plus."""
    if len(data) != TEMPERATURE_LEN:
        return None
    values = {
        f"sensor_{n}": round(raw / 32, 2)
        for n, raw in enumerate(struct.unpack("<6h", data), start=1)
    }
    # The meat's temperature is its coldest point: shaft sensors left outside
    # the meat read hotter, so the minimum is what the MEATER app calls internal.
    values["internal"] = min(values[f"sensor_{n}"] for n in INTERNAL_SENSORS)
    values["ambient"] = values[f"sensor_{AMBIENT_SENSOR}"]
    return values


def parse_battery(data: bytes) -> int | None:
    """Charge in %, or None while the probe has not filled it in yet (all zeros)."""
    if not any(data):
        return None
    return min(100, data[0])


def parse_plus_battery(data: bytes) -> int | None:
    """The Plus's own battery in %, or None."""
    if len(data) not in (1, 3) or data[0] > 100:
        return None
    return data[0]


# Probe link states, as the app numbers them; 16 and up are firmware updates.
PROBE_STATES = {
    0: "connected",
    1: "disconnected",
    2: "not_paired",
    3: "fetching_cook_setup",
    4: "clearing_history",
    7: "battery_shutdown",
    8: "in_charger",
    9: "upside_down",
    10: "no_probe_sleep",
    11: "no_cook_sleep",
}
PROBE_STATE_UPDATING = "firmware_update"
# The base has no live readings from the probe in these: what it serves is the
# last thing it heard, frozen.
PROBE_STATES_LOST = frozenset(
    {"disconnected", "not_paired", "battery_shutdown", "no_probe_sleep", "no_cook_sleep"}
)
PROBE_STATE_OPTIONS = [*PROBE_STATES.values(), PROBE_STATE_UPDATING]


def parse_probe_state(data: bytes) -> str | None:
    """How the probe is linked to the Plus, or None if unknown."""
    if not data:
        return None
    if data[0] >= 16:
        return PROBE_STATE_UPDATING
    return PROBE_STATES.get(data[0])


def parse_probe_rssi(data: bytes) -> int | None:
    """The probe's signal at the Plus in dBm, or None when it has none."""
    if len(data) != 1:
        return None
    value = struct.unpack("b", data)[0]
    return None if value == 127 else value


def parse_chip_temperature(data: bytes) -> float | None:
    """The Plus's chip temperature in degC, or None."""
    if len(data) < 2:
        return None
    return round(struct.unpack_from("<h", data)[0] / 32, 2)
