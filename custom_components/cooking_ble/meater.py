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

The charger advertises on its own as "MEATER2" (service dcbb67ca-...) and has
no temperatures: it is never a connection target (it refuses with ATT 0x0e).
It runs on a battery. Its Apption Labs manufacturer data is 9 bytes that stay
the same for hours: 8 that look like an id, then 0x64 = 100. That last byte
is taken as its battery % - UNVERIFIED until we see it move. The probe's own
advertisement has the same shape but ends in 0x9a at 100 %, so on the probe
the last byte is not the battery.

Layout from the community decode in Emkraan/homeassistant-meater and
yyrliu/meater-pro-display; no code copied.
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


CHARGER_ADV_LEN = 9


def parse_charger_battery(data: bytes) -> int | None:
    """Charger battery % from its manufacturer data (unverified), or None."""
    if len(data) != CHARGER_ADV_LEN or data[-1] > 100:
        return None
    return data[-1]
