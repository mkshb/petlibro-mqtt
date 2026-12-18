# PETLIBRO Dockstream 2 Cordless (PLWF116) MQTT protocol

Observed on one fountain (hardware 1.0.0) on firmware 0.3.29 and, after the
app's update, 0.3.62. A capture proxy sat between the fountain and the
PETLIBRO cloud and forwarded everything, so the app kept working. Sanitized
copies: `tests/fixtures/plwf116_capture.jsonl` (0.3.29: every setting in the
app, filter reset, container lifted, taken off the dock, water taken out) and
`tests/fixtures/plwf116_update.jsonl` (the update, 0.3.62, scale
calibration).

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
  `restartReason` `other:0x80000`.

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
| `filterNextReplacementTimestamp` | Filter due date (ms). |
| `waterStopSwitch` | 1 (or true) stops the pump. |
| `useWaterType` | Pump mode: 0 continuous flow, 2 pet-sensing flow (the app's names). smcneece saw 1 (intermittent) on other fountains; the app offered only 0 and 2 here. |
| `sensingWaterDuration` | 45 here; with pet-sensing flow presumably how long the pump runs after a detection (unconfirmed). |
| `radarGain`, `radarSensingThreshold` | 5 and 45; not changed in the app. |
| `lowWater` | Warning threshold in grams (1100, then 1032 after a change in the app), compared with `weight` (container included: about 1880 g full). The app sets it from 0 to 3000 g and shows three ranges: above it "all good", from its "almost empty" threshold (650 g there) up to it "low water", below that "almost empty". The fountain keeps the value across restarts, although the cloud sends `lowWater` 1100 in `DEVICE_CONFIG_SYNC` on every connect. The "almost empty" threshold never reached the fountain in the captures. The integration's "water low" sensor uses `lowWater`. |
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
- `weightPercent` stayed at 60 with water in it (another owner saw 70): not a
  fill level.
- `radarDetected` was true for 2 s while a hand was in front of it for about
  10 s.
- There is no drink or weight event. Taking 39 g out with a cup: the weight
  rose while pressing on it, then settled about 5 s later.
- The first batch after a restart can hold older samples kept from before.

## Commands (cloud → device, `service/sub`)

All `ATTR_SET_SERVICE`, answered with `code` 0 and an `ATTR_PUSH_EVENT`. The
app sends related fields along:

- Light on/off: `lightSwitch`, `lightAgingType`, both window ends (local and
  UTC) and `filterLedSwitch`.
- Light window: both ends local and UTC, `lightingTimes`, `lightAgingType`.
- Pump mode: `useWaterType` with `useWaterInterval` (15), `useWaterDuration`
  (15) and `sensingWaterDuration` (45).
- Pump: `waterStopSwitch` true/false.
- Low-water threshold: `lowWater` with the light window.
- Filter reset: `filterNextReplacementTimestamp` with a date the app
  computes; the fountain does not count by itself. The interval (1 to 60
  days in the app) stays in the cloud. Reset on 16 Dec at 19:05 local time
  gave 27 Dec 00:00 local time, which fits the midnight after the last day
  with 10 days. The integration computes it that way. The app sent the
  light window along; the integration sends the date alone, as it does for
  other settings that the fountain accepted alone.
- Cleaning reminder reset and notifications: nothing reaches the fountain.

Scale calibration (0.3.62): with the container lifted the app sends
`WEIGHT_CLR_SERVICE` with `threshold` 550. The fountain answers three times
with the same `msgId`: `code` 0, `code` 3001, then `code` 3003 with `msg`
`zero_standar_bcd:<number>`.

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
