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
| H5055A | Last seen | diagnostic, time of the last packet (exact when the device drops out, at most hourly while it is live; kept across restarts) |
| H5055A | Signal strength | diagnostic, dBm, updated at most once a minute |
| H5055A | Raw packet | diagnostic, disabled by default |
| Anova | Water temperature | in the cooker's display unit |
| Anova | Target temperature | settable |
| Anova | Running | switch: start / stop |
| Anova | Connectivity | diagnostic, on while polls reach the cooker |
| Anova | Signal strength | diagnostic, dBm at the last poll |
| Anova | Last seen | diagnostic, time it last answered (exact when the device drops out, at most hourly while it is live; kept across restarts) |
| MEATER | Internal | °F by default, coldest of the five in-meat sensors (what the app shows) |
| MEATER | Ambient | handle sensor |
| MEATER | Sensor 1 – 5 | disabled by default; 1 is the tip |
| MEATER | Battery | diagnostic, the probe's |
| MEATER | Connectivity | diagnostic, on while Home Assistant holds the connection to the base |
| MEATER | Last seen | diagnostic, time of the last reading (exact when the device drops out, at most hourly while it is live; kept across restarts) |
| MEATER | Base signal | diagnostic, base to Home Assistant, from its last advertisement (it stops advertising while connected) |
| MEATER | Raw packet / Raw battery | diagnostic, disabled by default |
| MEATER | Charger battery | diagnostic, the base's AAA as its firmware reports it (same as the MEATER app; a fresh alkaline reads 85 %). Raw charger battery: disabled |
| MEATER | Probe link | diagnostic: connected, in charger, asleep, upside down, firmware update… |
| MEATER | Probe signal | diagnostic, the probe's signal at the base |
| MEATER | Chip temperature | diagnostic, inside the base, disabled by default |
| MEATER | Estimated finish | when the core reaches the target (needs the target option) |
| MEATER | Pull at | when to take it out so the rest carries the core to the target |
| MEATER | Predicted rest peak | where the core would end up if pulled now |
| MEATER | Cook phase | idle, warming up, heating, stall, ready to pull, done, resting, rest done; attributes carry the fitted heating rate, the MEATER app's own carryover and rest length for comparison, and the last measured rest |

Entities keep their last value for 90 s after a drop while it reconnects.

When the base loses the probe (Probe link disconnected, not paired, battery
shutdown or asleep), the base keeps serving the last values it heard. Internal,
Ambient, Sensor 1 – 5, Battery, Probe signal and the estimates go unknown
instead, so a dropped probe is not mistaken for a stalled cook. Last seen shows
the time of the last real reading. The estimator keeps its history and resumes
when the probe comes back.

### MEATER cook estimates

Options (Configure on the MEATER entry): the entity holding the target core
temperature, and the rest gain. Every minute the last 30 min of readings are
fitted to Newton heating (rate proportional to the gap between the handle's air
reading and the core, the coldest sensor), using the integral form, so there is
no noisy derivative, and air swings are taken into account. That gives the
estimated finish. The predicted rest peak is core + gain × (mean of the in-meat
sensors − core): after the pull the layers even out. A stall shows when the
core's heating rate falls under half its best for the cook between 140 and
180 °F. Its end can't be foreseen, so the times go unknown until it breaks.
After every rest the Cook phase attributes give the rise that was predicted, the
rise that really happened, and the gain that would have been right. Use those to
tune the option. Once the cook is ready to pull, the handle air losing a
quarter of its gap to the core for 2 minutes counts as the pull (the MEATER
app's rule; a door opening is shorter). Rest done is when the centre has fallen
0.5 °C below its rest peak for 2 minutes. Next to ours, the MEATER app's own
carryover and rest length are worked out and measured against each rest too,
so after a few cooks the two methods can be compared. The history is kept in memory: after a restart the estimates
need 10 minutes of readings. See `meater_estimate.py`.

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
