# Cooking BLE

Home Assistant integration for Bluetooth cooking gear that the built-in
integrations get wrong or don't support:

- **Govee H5055A** BBQ thermometer. `govee_ble` decodes it as an H5055, whose
  packet layout is different, and reports nonsense. This integration listens
  passively to its advertisements from every Bluetooth adapter and ESPHome proxy.
- **Anova Precision Cooker, classic Bluetooth model** (advertises as `Anova`,
  service `FFE0`). Not the Wi-Fi models (use the core `anova` integration) and
  not the Nano. The cooker accepts one connection at a time, so this connects
  every 30 s, reads, and disconnects, leaving gaps for the Anova app.
- **MEATER 2 Plus**. Home Assistant connects to the **base** (the charger),
  never to the probe: the base is the kit's "Plus" relay (Apption device type
  `0x70`, it calls itself `MEATER+`). It keeps its own link to the probe and
  serves the probe's temperatures and battery, plus its own AAA battery, the
  probe's link state and signal. The bare probe radio (`MEATER2`, type
  `0x10`) only talks to the base and is never offered. The connection is held
  open (the base drops idle links), so **the MEATER app cannot see the kit
  while this is connected**: disable the config entry to hand it back.
  Place the base between the grill and a Bluetooth proxy: the base must
  reach a proxy, the probe only the base.

## Install (HACS)

HACS → ⋮ → Custom repositories → add this repo as type *Integration*,
install **Cooking BLE**, restart Home Assistant. Devices are discovered
automatically, or add them under Settings → Devices & services.
A MEATER base is often listed by address only through a proxy (its name
rides in a scan response that proxies drop).

Ignore the H5055A in `govee_ble` so its broken entities go away.

## Entities

| Device | Entity | Notes |
|---|---|---|
| H5055A | Probe 1 – 6 | °C, unavailable when the probe is unplugged |
| H5055A | Battery | diagnostic |
| H5055A | Connectivity | diagnostic, on while its advertisements are heard |
| H5055A | Last seen | diagnostic, time of the last packet (1-minute steps, kept across restarts) |
| H5055A | Signal strength | diagnostic, dBm, updated at most once a minute |
| H5055A | Raw packet | diagnostic, disabled by default |
| Anova | Water temperature | in the cooker's display unit |
| Anova | Target temperature | settable |
| Anova | Running | switch: start / stop |
| Anova | Connectivity | diagnostic, on while polls reach the cooker |
| Anova | Signal strength | diagnostic, dBm at the last poll |
| Anova | Last seen | diagnostic, time it last answered (1-minute steps, kept across restarts) |
| MEATER | Internal | °F by default, coldest of the five in-meat sensors (what the app shows) |
| MEATER | Ambient | handle sensor |
| MEATER | Sensor 1 – 5 | disabled by default; 1 is the tip |
| MEATER | Battery | diagnostic, the probe's |
| MEATER | Connectivity | diagnostic, on while Home Assistant holds the connection to the base |
| MEATER | Last seen | diagnostic, time of the last reading (1-minute steps, kept across restarts) |
| MEATER | Base signal | diagnostic, base to Home Assistant, from its last advertisement (it stops advertising while connected) |
| MEATER | Raw packet / Raw battery | diagnostic, disabled by default |
| MEATER | Charger battery | diagnostic, the base's AAA as its firmware reports it (same as the MEATER app; a fresh alkaline reads 85 %). Raw charger battery: disabled |
| MEATER | Probe link | diagnostic: connected, in charger, asleep, upside down, firmware update… |
| MEATER | Probe signal | diagnostic, the probe's signal at the base |
| MEATER | Chip temperature | diagnostic, inside the base, disabled by default |

Entities keep their last value for 90 s after a drop while it reconnects.

See `h5055a.py`, `anova_client.py` and `meater.py` for the protocols.

## Credits

The H5055A packet layout was worked out from this thermometer's own
advertisements; the original H5055 decoder in
[govee-ble](https://github.com/Bluetooth-Devices/govee-ble) was the starting
point for comparison.

The Anova protocol (service `FFE0`, characteristic `FFE1`, ASCII commands such
as `read temp` / `set temp` / `start` / `stop` terminated by `\r`) comes from
community reverse engineering — no code was copied, but these documented it:

- [neilpa/circulate](https://github.com/neilpa/circulate) — reverse-engineered
  iOS library for the Anova over Bluetooth (MIT), the original protocol reference.
- [erikcw/pycirculate](https://github.com/erikcw/pycirculate) — Python/BlueZ
  wrapper built on circulate's command set.

The "flush the line after connecting" workaround in `anova_client.py` is our
own: it fixes "Invalid Command" answers after quick reconnects.

The MEATER 2 Plus layout (12-byte temperature notification, six signed
little-endian int16 in 1/32 °C; battery % in byte 0 of its characteristic) and
the keepalive need come from
[Emkraan/homeassistant-meater](https://github.com/Emkraan/homeassistant-meater)
and [yyrliu/meater-pro-display](https://github.com/yyrliu/meater-pro-display) —
no code copied.
