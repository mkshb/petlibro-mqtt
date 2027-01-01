# PETLIBRO Dockstream 2 Cordless (PLWF116) MQTT protocol

Observed on one fountain (hardware 1.0.0) on firmware 0.3.29 and, after the
app's update, 0.3.62. A capture proxy sat between the fountain and the
PETLIBRO cloud and forwarded everything, so the app kept working. Sanitized
copies: `tests/fixtures/plwf116_capture.jsonl` (0.3.29: every setting in the
app, filter reset, container lifted, taken off the dock, water taken out),
`tests/fixtures/plwf116_update.jsonl` (the update, 0.3.62, scale
calibration) and `tests/fixtures/plwf116_water.jsonl` (0.3.62 behind the
integration's relay: the water level tests below).

Most of the framing is the same as on the Luma, see [protocol.md](protocol.md):
topics `dl/PLWF116/<serial>/device/<channel>/<post|sub>`, `cmd`, `msgId`,
`ts`, replies with the command's `msgId` and `code` 0, `NTP` and `HEARTBEAT`.
Serials start with `WF04`. smcneece/petlibro-local documents the other
PETLIBRO fountains (PLWF105, PLWF106, PLWF305) in its `docs/mqtt-protocol.md`;
what is written there matched this fountain except where noted below.

## Transport

- Plain MQTT on port 1883 to `mqtt.us.petlibro.com`, on both firmware
  versions. Unlike the Luma it does not try TLS on 8883 first: with 8883
  blocked, no attempt was ever refused.
- The client ID is the serial number. Login as on the Luma (username and
  password per device).
- On connect the cloud sends `DEVICE_CONFIG_SYNC` (`mqttAddr`, `httpsAddr`,
  `lowWater` 1100, `lackWater` 850) and an `ATTR_SET_SERVICE` with
  `maxWeightLength` 720, `fluctuatingPrecision` 3, `fluctuatingBalanceLength`
  30 and `fluctuatingTolerateCount` 0. Firmware 0.3.62 answers
  `DEVICE_CONFIG_SYNC` with `code` 0; 0.3.29 did not answer it.
- `HEARTBEAT` every 90 s (`count`, `rssi`, `wifiType`), on battery too.
- After a restart the cloud also sends `NTP_SYNC` (the time zone fields of the
  `NTP` answer) on its own.

## Power

- On the dock: `powerType` 3, `batteryState` `CHARGED` or `CHARGING`. Off the
  dock: `powerType` 2, `batteryState` `USING`. `electricQuantity` is the
  battery level in percent.
- Taking it off the dock **restarts** it: `DEVICE_START_EVENT` with
  `restartReason` `powerCycle` (0.3.29) or `powerCycle:0x80000` (0.3.62).
  Scale samples it had not sent yet are lost.
- Firmware 0.3.62 sends two `DEVICE_START_EVENT`s per boot, the second with
  `restartReason` `other:0x80000`, within a second and before the first
  `HEARTBEAT`. The first one's own `ts` can be minutes early (109 and 161 s
  seen), before the clock is set. The integration takes the first reason of
  a boot and the time the event arrived.
- After connecting it sends `DEVICE_LOG_REPORT_EVENT` with what went wrong
  while it was away: `logs` of `{"type": "NET_CONNECT_ERR", "content":
  {"type": "WIFI_CONNECT_ERR", "reason": 11}, "time": <ms>}` (also
  `MQTT_WAIT_WIFI_ERR`, `WIFI_EVENT`; 29 entries after the first connect,
  an empty list later). The integration keeps the newest 20 for its
  diagnostics.

## State

`ATTR_PUSH_EVENT` (event/post). The first push after a start carries every
field below; later pushes carry the settings and what changed. There is no
Luma-style full snapshot of 50+ fields.

`ATTR_GET_SERVICE` (service/sub) is answered on **event/post** with
`cmd` `ATTR_GET_SERVICE`, the request's `msgId`, `code` 0 and the same fields
as the first push (firmware 0.3.62). The Luma answers with an
`ATTR_PUSH_EVENT` instead. If such an answer to a request the cloud did not
send reaches the cloud, the cloud sends the request back to the fountain,
which answers again (up to four times per request). The relay therefore keeps
the answers to Home Assistant's own state requests local.

| Field | Meaning |
|-------|---------|
| `powerType`, `batteryState`, `electricQuantity` | See Power. |
| `wifiSsid` | Only in the first push after a start. |
| `enableLight`, `lightSwitch` | Light on (bool). |
| `lightAgingType` | 1 always, 2 within the window. |
| `lightingStartTimeUtc`, `lightingEndTimeUtc`, `lightingTimes` | The window, pushed while `lightAgingType` is 2. `lightingTimes` is its length in minutes (720 for 08:00-20:00). |
| `filterLedSwitch` | Filter reminder light, 0/1 (the app sends a bool). |
| `filterNextReplacementTimestamp` | 3 days before the filter is due (ms), see Filter. |
| `waterStopSwitch` | 1 (or true) stops the pump. |
| `useWaterType` | Pump mode: 0 continuous flow, 2 pet-sensing flow (the app's names). smcneece saw 1 (intermittent) on other fountains; the app offered only 0 and 2 here. |
| `sensingWaterDuration` | 45 here; with pet-sensing flow presumably how long the pump runs after a detection (unconfirmed). |
| `radarGain`, `radarSensingThreshold` | 5 and 45; not changed in the app. |
| `lowWater` | Low-water threshold in grams of water (1100, then 1032 after a change in the app), see Water level. The app sets it from 0 to 3000 g. The fountain keeps the value across restarts, although the cloud sends `lowWater` 1100 in `DEVICE_CONFIG_SYNC` on every connect. |
| `coolingEnable`, `MaxContinuousDuration`, `coolingIntervalTime` | New in 0.3.62: 1, 300, 60. Looks like pump protection; the app shows no option for it. |

### Scale and radar: `WATER_CAP_EVENT` (event/post)

```json
{"cmd": "WATER_CAP_EVENT", "batchIndex": 0, "totalBatches": 2,
 "content": [{"weightPercent": 60, "weight": 1881,
              "radarDetected": false, "ts": 1797444015000}, ...]}
```

- One sample a second. On the dock about every 48 s: 45 samples, then a
  second batch with the rest. On battery only after the radar saw something:
  45 samples from then on; nothing for minutes otherwise.
- `weight` is grams on the scale with the container. Lifted: `weight` 0 and
  `weightPercent` 10. Firmware 0.3.62 sends that at once as a batch of one.
- `weightPercent` is a coarse level of `weight` in steps of 10 out of
  3000 g, changing a little late: 20 at 635 g (the empty container), 40 at
  1108-1352 g, 50 at 1440-1652 g, 60 at 1821-2097 g, 70 at 2130-2445 g,
  80 at 2627-2754 g, 90 at 2986-3110 g. It stays put while the weight barely
  moves, which is why it looked fixed at first.
- When `weightPercent` changes, and when the water level turns too low (see
  below), the fountain sends one sample at once, outside the 45 s rhythm.
- After the container was touched, lifted or filled, the fountain sends no
  samples for up to about 1.5 minutes, until the scale is steady.
- `radarDetected` was true for 2 s while a hand was in front of it for about
  10 s.
- There is no drink or weight event. Taking 39 g out with a cup: the weight
  rose while pressing on it, then settled about 5 s later.
- The integration counts water used from the samples: every drop of 3 to
  100 g between two steady readings (5 samples within 2 g). A rise is a
  refill, under 300 g the container is off (lifted, the scale read 0 and
  once 1), a larger drop at once was taken out by hand. Evaporation counts
  too. How long the water lasts is counted down to `lackWater`, where the
  pump stops, with the average of the last 3 full days, not the first,
  partial one.
- With nobody at the fountain the scale is steady within 1 g, also while the
  pump runs. A drink is therefore the steady weight before the radar saw
  something (at most 5 minutes old) minus the steady weight 30 s after it
  last did, from 3 to 100 g. Two within 2 minutes are one. In a home with
  two cats the scale lost about 1.3 g an hour with nobody there
  (evaporation), and about every fourth radar visit took 3 g or more.
- Many visits take only 1 or 2 g. They are no drinks of their own, but
  together 30 to 50 g a day. So evaporated is only what the scale lost
  between visits; the rest of the water used counts as drunk.
- The first batch after a restart can hold older samples kept from before.

## Water level

The fountain decides by itself whether there is enough water, and shows it
with its light: off when all is well, yellow when the water is low (the pump
runs), red when it is too low (the pump stops). It sends nothing about it.
Measured on 0.3.62 by taking water out and pouring it in step by step while
watching the light (`plwf116_water.jsonl`):

| Light | Pump | Scale (`weight`) | Water (`weight` − 628 g) |
|-------|------|------------------|--------------------------|
| off | runs | 1662 g and more | from `lowWater` (1032 g) |
| yellow | runs | 1481-1651 g | from `lackWater` (850 g) |
| red | stops | 1474 g and less | below `lackWater` |

- The boundaries were between 1651 and 1662 g and between 1474 and 1481 g on
  the scale. With `lowWater` 1032 and `lackWater` 850 both fit a container
  of 625-630 g. The empty container (wet filter) weighed 635-637 g.
- Raising `lowWater` to 1200 at 1662 g turned the light yellow at once; back
  at 1032 it went off.
- No hysteresis: the pump stopped below 1481 g and ran again at 1481 and
  1502 g.
- When the light turns red the fountain sends one scale sample at once. While
  it is red the 45 s batches stop.
- `lackWater` (850) comes only in the cloud's `DEVICE_CONFIG_SYNC` on
  connect. The app shows a third range "almost empty" below 650 g; that
  value never reaches the fountain and does not stop the pump.
- The app computes its own state, and differently: with 700 g of water
  (1337 g on the scale) it already showed "not enough water" while the
  fountain was yellow and pumping. Its "2 days left" is the cloud's
  estimate; nothing of it reaches the fountain.

## Filter

The app keeps the filter in the cloud: the day of the last reset and the
interval ("cycle", 1 to 60 days). It counts the filter as due at midnight,
the interval after the reset day ("14 days left" right after a reset with
14 days). The fountain gets only one date, `filterNextReplacementTimestamp`:
midnight (local time) of the reset day plus the interval minus 3 days.
Every date the app sent:

| Reset | Interval | Sent to the fountain | Due in the app |
|-------|----------|----------------------|----------------|
| 16 Dec | 14 days | 27 Dec 00:00 | 30 Dec |
| 18 Dec | 14 days | 29 Dec 00:00 | 1 Jan |
| 18 Dec | 16 days | 31 Dec 00:00 | 3 Jan |
| 18 Dec | 20 days | 4 Jan 00:00 | 7 Jan |

- The date is when the fountain's filter reminder light comes on (if
  `filterLedSwitch` is on), 3 days before the filter is due. Tested: a date
  already past turned the light on at once. The app does not see it.
- The app sends the date whenever it changes: after a reset on another day,
  and after the interval changed (with the light window along). A reset on
  the same day with the same interval sends nothing.
- The cloud does not take the date from the fountain: neither the push after
  a reset from Home Assistant nor the full state on a restart changes what
  the app shows. On connect and on restart the cloud does not send its date
  either. App and fountain can therefore differ.
- The integration sends a reset the same way (the date alone) and shows the
  fountain's date plus 3 days as when the filter is due.

## Commands (cloud → device, `service/sub`)

All `ATTR_SET_SERVICE`, answered with `code` 0 and an `ATTR_PUSH_EVENT`. The
app sends related fields along, and after saving most settings a second
`ATTR_SET_SERVICE` with only the light window (both ends local and UTC).
After a pump mode change that second one carries `radarGain` 5 and
`radarSensingThreshold` 45 as well; the app has no option for them and
never sent other values. The integration sends neither; the fountain takes
each setting alone.

- Light on/off: `lightSwitch`, `lightAgingType`, both window ends (local and
  UTC) and `filterLedSwitch`.
- Light window: both ends local and UTC, `lightingTimes`, `lightAgingType`.
  With the integration's cloud relay, the cloud sends its stored light
  window to the fountain on every connect, so a window changed in Home
  Assistant while the app had another one goes back to the app's after the
  relay reconnects. Change the light hours in the app when the relay is on.
- Pump mode: `useWaterType` with `useWaterInterval` (15), `useWaterDuration`
  (15) and `sensingWaterDuration` (45).
- Pump: `waterStopSwitch` true/false.
- Low-water threshold: `lowWater`, with the light window on 0.3.29, alone on
  0.3.62. The app's slider sends values while it is dragged (1035 before
  1032), and once an `ATTR_SET_SERVICE` without fields.
- Filter reset and filter interval: `filterNextReplacementTimestamp`, see
  Filter.
- Cleaning reminder and notifications: nothing reaches the fountain. The
  app sets the cleaning interval like the filter's (1 to 60 days), but keeps
  it and the due date in the cloud (checked three times: interval changed,
  reset). The integration therefore does not offer a cleaning reminder.

Scale calibration (0.3.62, also the integration's button): with the
container lifted the app sends
`WEIGHT_CLR_SERVICE` with `threshold` 550. The fountain answers three times
with the same `msgId`: `code` 0, `code` 3001, then `code` 3003 with `msg`
`zero_standar_bcd:<number>` (8759992, two days later 8760426). The scale
moved by 2-4 g. It works the same through the integration's relay.

## Firmware update (`ota/sub`, `ota/post`)

```json
{"cmd": "OTA_UPGRADE", "url": "https://oss.us.petlibro.com/.../PLWF116_OTA_000362.bin",
 "upgradeType": 1, "targetSoftwareVersion": "0.3.62",
 "md5": "...", "sha256": "...", "signatureType": 1}
```

The fountain answers `OTA_UPGRADE` with `code` 0, downloads the file over
HTTPS, sends `OTA_PROGRESS` (`progress` 4 to 100, about 45 s), then
`OTA_INFORM` with `state` 1, and restarts about 25 s later. The integration's
cloud relay does not pass `ota/sub` on (see architecture.md).
