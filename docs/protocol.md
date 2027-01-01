# PETLIBRO Luma (PLLB001) MQTT protocol

Everything here was observed on firmware 1.0.21 (hardware 0.9) by putting a
local Mosquitto between the Luma and the Petlibro cloud. That broker bridged
to the cloud, and every message was recorded. A sanitized copy of that capture
is in `tests/fixtures/luma_capture.jsonl`. One example of each message type is
in `docs/examples/`.

The Dockstream 2 Cordless fountain (PLWF116) is described in
[protocol-fountain.md](protocol-fountain.md).

## Transport

- Cloud broker: `mqtt.us.petlibro.com` (EMQX behind AWS Global Accelerator,
  12 static anycast IPv4 addresses).
- The device prefers TLS on **8883**. If 8883 is blocked it **falls back to
  plain MQTT on 1883**. That fallback is what makes a local broker possible.
  It corrects petlibro-local issue #20, which reported that no fallback was
  observed.
- TLS: the server presents only its leaf certificate (`CN=PetLibro`,
  `serialNumber=prod-emqx`, issuer `CN=PetlibroCA`, SAN `mqtt.us.petlibro.com`,
  expires 2028-05-30). The CA is not public and is not sent. To verify, pin the
  leaf certificate (with OpenSSL partial-chain verification, or stunnel
  `verifyPeer`). Mosquitto's native bridge TLS cannot do this.
- DNS: the device uses hard-coded public resolvers (`8.8.8.8`,
  `114.114.114.114`, `1.1.1.1`) plus the DHCP resolver (see
  `DIAG_LOG_REPORT_EVENT`). A router-level DNS override therefore needs those
  resolvers intercepted too. A **source-based DNAT** of the Luma's
  `tcp/1883` to the local broker is more reliable.
- Login: MQTT 3.1.1, `clientId` = serial number, plus a device username and a
  32-character password. Both are baked in or provisioned at pairing and are not
  shown in the app. The cloud ACL for these credentials only allows the
  device's own `dl/PLLB001/<SN>/device/...` topics.
- Keepalive 100 s, persistent session (`cleansession false`).

## Topics

```
dl/<model>/<serial>/device/<channel>/post   device → cloud
dl/<model>/<serial>/device/<channel>/sub    cloud → device
dl/<model>/device/broadcast/sub             cloud → all devices of a model
```

`<model>` is `PLLB001` for the Luma. Channels:

| channel   | `post` (device → cloud)                          | `sub` (cloud → device)                         |
|-----------|--------------------------------------------------|------------------------------------------------|
| `event`   | state pushes, operation progress, visits, AI     | acknowledgements, tokens, benefits             |
| `service` | replies to commands (`code: 0` = OK)             | commands: get/set attributes, run actions      |
| `config`  | `SERVER_CONFIG_GET` request                      | server-side tuning parameters                  |
| `ntp`     | time request                                     | time + time zone + DST transitions             |
| `heart`   | `HEARTBEAT` (rssi, wifiType, count)              | –                                              |
| `system`  | –                                                | not seen yet                                   |
| `ota`     | –                                                | firmware updates (deliberately not bridged)    |

Every payload is JSON with `cmd`, `ts` (ms), `msgId` and usually `seq`.
A reply reuses the `msgId` of the request. Device-originated msgIds are
`<serial><ts>`. **A msgId is not unique**: the device reuses it for different
messages sent in the same millisecond (for example an `ATTR_PUSH_EVENT` and a
`DEVICE_BENEFITS_EVENT`). Reconnects can deliver the same message twice, so
deduplicate on topic plus the whole payload, not on the msgId.

**Late messages after a reconnect.** `seq` counts up in the order the device
sends (it starts again at 0 after a boot), `ts` is when a message was made.
After a reconnect on 2026-12-14 the device first sent new messages and then
the ones it had queued while disconnected: full `ATTR_PUSH_EVENT`s with `ts`
7 s older than the snapshot before them (`seq` 5537-5540 after 5536). So the
integration keeps the device time of every field and takes a value only if
it is not older than the field's (`protocol/state.py`); a late snapshot does
not remove fields either. `DEVICE_START_EVENT` (a boot) and a step back of
more than a day (a corrected clock) start the times over. Visits are counted
once by their `startTime`, also when they come late; a late visit counts for
its own day and does not become the "last visit". A message the broker marks
as retained is never live (MQTT sets the flag only for stored messages handed
to a new subscription) and is ignored; the device was not seen to retain
anything.

**Duplicate delivery through the shared session.** A bridge or relay logs in
with the device's client id and a persistent session, so it shares the session
the device used when it was connected to the cloud directly. That session kept
a wildcard subscription of the device. With the bridge's exact subscriptions
on top, the cloud delivered every cloud → device message once per matching
filter: acknowledgements, upload URLs, pet lists and also app commands
(`ATTR_SET_SERVICE`) reached the device twice, and the device executed and
answered them twice. Unsubscribing `dl/<model>/<SN>/device/+/sub`,
`…/device/#` and `…/#` on connect ended it (2026-12-14: before 152 of 304
acknowledgements doubled, afterwards none). Messages the cloud had queued for
the old session during a reconnect can still arrive twice once, right after
connecting. The same wildcard would also carry `device/ota/sub`.

**Late delivery after an offline period.** The persistent session also keeps
app commands while nobody is connected for the device, and delivers them on
the next connect: on 2026-12-14 an `ATTR_SET_SERVICE` from the app arrived
1482 s late, after the relay had been off, and switched on odor control.
The relay therefore drops actions (`DEVICE_EXECUTE_SERVICE`) whose `ts` is
more than 120 s old. Settings still pass, so the device matches the app.

## State

### `ATTR_PUSH_EVENT` (event/post)

At start-up and on request (`ATTR_GET_SERVICE`) the device pushes its full
attribute set, about 123 fields. After that it pushes **only the changed
fields**, within about 1 s of the change. The cloud acknowledges each push on
`event/sub` with `{cmd, msgId, code: 0}`.

The field names match the cloud HTTP API. Important fields:

| Field | Values / meaning |
|---|---|
| `deviceAction` | current operation: `CLEAN`, `LEVELING`, `EMPTY`, … (absent/idle otherwise) |
| `deviceExecState` | `NORMAL` (idle), `EXEC`, `PAUSED`, `ENDING` |
| `devicePausedWorking`, `devicePausedReasonList` | paused + reason codes (e.g. `[5]`, `[9]`, `[5, 9]`) |
| `doorState` | `OPEN` / `CLOSE` |
| `rubbishFullState`, `rubbishInplaceState` | waste bin full / inserted |
| `weightPottyPetState`, `weightPetState`, `aiPetState`, `petCloseState` | cat present (scale, AI, proximity) |
| `idenPetExistWeight`, `idenPetLeaveWeight`, `idenPetExistWeightNight` | presence thresholds (g) |
| `cleanModeEnable`, `cleanMode` (`AUTO`/`PLAN`), `autoDelaySec`, `avoidRepeatClean`, `avoidRepeatCleanTime` | automatic cleaning |
| `enableAdsorption` | waste cover assist |
| `deodorizationModeSwitch`, `deodorizationMode` (`SMART`/`PERIOD`), `actDeodorizationMode` (`SMART`/`PERIOD`/`MANUAL`, the trigger currently acting), `deodorizationStateOn`, `deodorizationWindSpeed` (`LOW`/`HIGH`), `deodorizationStart/EndTimeUtc`, `deodorizationTimerOffSwitch/Interval` (timed shut-off of the manual odor control), `afterDeodorizationSwitch` + `durationAfterDeodorization` (keep running after cleaning, 1 to 5 minutes in the app), `manualDeodorizationSwitch`, `manualDeodorizationWindSpeed`, `timedDeodorizationStart/EndTime` | odor control |
| `lightSwitch`, `lightAgingType`, `soundSwitch`, `soundAgingType`, `volume` (0–100) | panel lights, sound |
| `disableHardwareButton` | child lock |
| `enableSleepMode`, `sleepModeType` (1/2), `sleepStart/EndTimeUtc`, `enableAutoCleanInSleepMode`, `enableDeodorizationInSleepMode` | sleep mode |
| `cameraSwitch`, `enableCamera`, `cameraAgingType` (1 = all day, 2 = custom), `cameraStart/EndTimeUtc`, `nightVisionMode` (`AUTO_BLACK_WHITE`/`AUTO_FULL_COLOR`), `enableFillLight`, `enableAudioRecording`, `resolution`, `petDetectionSwitch`, `petAlgo{detThreshold, reidThreshold, …}`, `cloudVideoRecordSwitch` | camera, AI |
| `filterNextReplacementTimestamp`, `filterReplacementUseTime`, `filterReplacementAlertDay` | filter |
| `weightSensorError`, `weightAbnormal`, `doorMotorStuck`, `cleaningInterrupted`, `cleanPointMissing`, `originPointMissing` | faults |
| `executing`, `unexecuted`, `execTime`, `scheduledCleanSkippedReason` | counters / last run |
| `wifiSsid` | network name |

The remaining fields are motor/sensor calibration (`drum*`, `adc*`, `pwm*`,
`weightCoefficient*`, …) and are not useful as entities. See
`docs/examples/device_to_cloud__ATTR_PUSH_EVENT.json` for the full set.

Note: `*TimeUtc` is UTC. The local time fields (`cameraStartTime` and
similar) are only sent in `ATTR_SET_SERVICE`.

### `DEVICE_EXECUTE_EVENT` (event/post): operation progress

```json
{"cmd":"DEVICE_EXECUTE_EVENT","type":"MANUAL","planId":0,"action":"CLEAN",
 "actionId":1797191778823,"execStep":"EXECUTE_END","deviceExecState":"EXEC",
 "deviceAction":"CLEAN","execTime":1797191915954}
```

`execStep`: `EXECUTE_START`, `EXECUTE_SUSPEND`, `EXECUTE_RESUME`,
`EXECUTE_PROGRESS_REVERSE` (the drum turns back), `EXECUTE_END`. Also seen:
`cleanStopType`, `errorCode`. `type` is `MANUAL` or plan/auto. The cloud
acknowledges on `service/sub`.

The device pauses itself for a moment during normal operation. Seen in two
manual cleans:

- right after every `EXECUTE_START`: `EXECUTE_SUSPEND` with `errorCode: 8192`,
  `EXECUTE_RESUME` about 150 ms later;
- after `LOCKED_ROTOR_DETAIL_EVENT` (event/post: `type: "UP"`, `stepNum`,
  `weight`, `adcVal`, `minThreshold`, `maxThreshold`, the drum motor current
  check): `EXECUTE_SUSPEND` with `errorCode: 256`, `EXECUTE_RESUME` about
  110 ms later.

`deviceExecState` and `deviceAction` are never pushed incrementally, only in
full snapshots (and `deviceAction` is absent there when idle). `EXECUTE_END` is
not always sent either: in the capture only one of two cleans and none of the
empties ended with it. During CLEAN and EMPTY the device pushes `cleanUpPoint`
1…12 as progress and **`cleanUpPoint: 0` when the operation is over**. So an
operation ends with `EXECUTE_END` or `cleanUpPoint: 0`, whichever comes first.

After a `STOP_<action>` the device ends the operation (`cleanUpPoint: 0`,
then `EXECUTE_END` with `action: STOP_<action>` and `deviceExecState: ENDING`)
and about 0.4 s later starts a return-to-home phase: `EXECUTE_START`,
`EXECUTE_SUSPEND`/`EXECUTE_RESUME`, all with `action: STOP_<action>` and
`deviceExecState: ENDING`, ending 20 s later with `cleanUpPoint: 0` and another
`EXECUTE_END STOP_<action>`. Only the `EXECUTE_END STOP_…` tells that the first
end was a stop; it comes 25–130 ms after `cleanUpPoint: 0`. A stopped `CLEAN`
is not a finished clean.

Some fields arrive **only** incrementally and are missing from full snapshots:
`devicePausedWorking`, `devicePausedReasonList`, `deodorizationStateOn`,
`actDeodorizationMode`, `weightPottyPetState`, `cleaningInterrupted`,
`doorMotorStuck`, `executing`, `unexecuted`. A snapshot must therefore be merged
into the state, not replace it.

### Cat visits

- `DEVICE_WEIGHT_EVENT` (event/post): weight series of a visit
  (`content: [{weight}, …]`, `tareValue`, `execTime`).
- `AI_DETECTION_EVENTS` (event/post): camera detections (`results[]` with
  `type`, for example `urination`, plus `detScore`, `reidScore`, `coordinate`,
  `fullId` image name), and `lowLitterStatus` / `lowLitterProbability`. The cloud
  answers on `service/sub`, with `code 1001 "pets is empty"` when no pet
  profile matches. The device decides which cat it was and says so in
  `PET_POTTY_EVENT` (see below).

  Evidence that detection and recognition run on the device (2026-12-14,
  detections without cats, no reference photos yet):
  - the event names the models: `detModelVersion` (v5.4.1, detection) and
    `recModelVersion` (v3.5.0, re-identification);
  - each result carries a 512-value `embedding` computed by the device, a
    box (`coordinate`, pixels of the 1920x1080 picture), `detScore`, and the
    matching scores `reidScore`, `visualScore`, `weightScore`, `fusedScore`
    (all 0 so far), plus weight statistics `obsWeight`, `obsWeightVar`,
    `petWeightMean`, `petWeightVar`, `petWeightSamples`;
  - low litter is also recognised in the picture (`lowLitterToggle`,
    `lowLitterStatus`, `lowLitterProbability`, without `results`);
  - the cloud sends reference embeddings to the device (`PET_PROFILE_SERVICE`,
    below), which only makes sense if the device compares them itself.
  Images (`id`, `fullId`) go to the cloud storage; that needs the cloud.

  The app's "AI assistant" switch is not a device setting: toggling it off
  and on (2026-12-15, relay connected) sent no message to or from the
  device. It only affects what the cloud does with data it already gets;
  detection on the device is not changed by it.
- `DEVICE_WEIGHT_EVENT` also comes every ~18 s while idle, with a flat series
  around the tare value (seen 2026-12-14).
- Test with a 552 g stuffed toy registered as a pet in the app, no reference
  photos yet (2026-12-15):
  - `petCloseState` came first, `aiPetState` (the AI sees a cat in the drum)
    3 s later and stayed on until the toy was taken out. `weightPottyPetState`
    stayed off: 552 g is below the scale's threshold (a heavier push by hand
    turned it on in an earlier test).
  - `AI_DETECTION_EVENTS` every 8 s while it was inside, `type: "cat"`,
    `detScore` 84 to 94, `obsWeight` 552.3 (grams: scale 588 minus
    `tareValue` 36.2), `reidScore` and `fusedScore` 0, no pet ID. The cloud
    answered `code 0` (earlier, without the pet, `1001 "pets is empty"`).
  - `devicePausedReasonList` names why auto clean waits: 9 while something
    is near, 12 while a cat is inside, 15 from the cat on the scale (meaning
    not fully known), 5 while the waste bin is out.
  - `tareValue` is a float; the weights in `content` are whole grams
    including the tare.
  - No `PET_PROFILE_SERVICE` came in the 90 s after the visit.
- The same toy after choosing one reference photo in the app (2026-12-15):
  - The cloud sent `PET_PROFILE_SERVICE` with the new pet and one embedding
    (the others still without); the device answered with an empty list.
  - In the next visit the device matched locally: `reidScore` 59 to 74,
    `visualScore` 0.59 to 0.75 (`weightScore` and `fusedScore` still 0, no
    pet weight known yet), no pet ID in `AI_DETECTION_EVENTS`.
  - **`PET_POTTY_EVENT`** (event/post), new: the device's verdict on a visit,
    sent when the cat left: `startTime` (ms), `duration` (s), `petId` (the
    pet the device recognised), `petImgId` (image name), `videoState`
    (6 here, no video plan). Followed by `TRACK_POINT_EVENT
    {"pet_potty": <image>}`.
  - So recognition runs on the device with the embeddings the cloud sent;
    which cat it was comes over MQTT.
  - `AI_DETECTION_EVENTS` result types seen so far: `cat`, `urination`,
    `soft_stool` (the device rates the stool itself; the name is not in the
    app). The app knows more findings from the cloud's analysis (bloody pee
    or poop, watery poop, worms, vomiting); whether the device reports any
    of them is open. A result can come in the same millisecond as
    `PET_POTTY_EVENT`.
  - `tareValue` rises after a visit by what was left in the drum (before
    the cleaning minutes later); with the toy it moved by -13 to +6 g, so
    a few grams are noise.
  - The cloud only stores the reference: the embedding it sent is identical,
    value for value, to the one the device reported itself in
    `AI_DETECTION_EVENTS` for the image chosen in the app.
  - `reidScore` is the cosine similarity between the embedding of the
    current detection and the reference, times 100 (0.748 → 74, 0.691 → 69,
    0.622 → 62); `visualScore` is the same value unscaled.
- Visits without a verdict (2026-12-16, same toy):
  - A 9 s visit (`weightPottyPetState` on 9 s): the camera matched the pet
    (`AI_DETECTION_EVENTS` with `petId`, `reidScore` 80), yet the device
    sent neither `PET_POTTY_EVENT` nor `TRACK_POINT_EVENT`. The app lists
    the visit as "Pet activity", without a cat. Probably from the cloud's
    video analysis; nothing about it comes over MQTT.
  - A 24 s visit right after it got `PET_POTTY_EVENT` with the pet as usual.
  - So `petId` in `AI_DETECTION_EVENTS` is the camera's match, not the
    verdict: only `PET_POTTY_EVENT` counts for a pet.
  - `PET_POTTY_EVENT` came at the latest together with
    `weightPottyPetState: false`, once 8 s before it (all 8 visits with an
    event in the captures). `weightPottyPetState` also turns on for 1 to
    3 s without a cat (a paw, the drum returning after a clean).

- Real cats (December 2026, two cats of 1.4 to 1.8 kg with one and two
  reference photos):
  - Of 11 visits only 2 got a `PET_POTTY_EVENT`; the cat of the other 9 was
    chosen by hand. They took 8 to 130 s, so length alone does not explain it.
  - The tare moved by -4 to +8 g in visits that left little or nothing and by
    20 to 34 g in five others. Only 2 of those five came with a finding in
    `AI_DETECTION_EVENTS`.
  - A visit of 12 s was recorded with 258 g, for a cat of 1.8 kg: probably
    it was never on the scale as a whole. Less than 500 g is not taken as the
    weight of a pet.

### Pet profiles

`PET_PROFILE_SERVICE` (service/sub, cloud → device) carries the pets bound to
the device, as a full list each time:

```json
{"cmd": "PET_PROFILE_SERVICE", "pets": [
  {"id": 1000001, "name": "Cat A", "embeddings": []},
  {"id": 1000002, "name": "Cat B", "embeddings": []}], "code": 0}
```

The device answers `{"cmd": "PET_PROFILE_SERVICE", "code": 0}` on
service/post. Sent when a pet is bound to the device in the app (one message
per change, with the whole list). Changing a pet's weight in the app sends
nothing to the device. `embeddings` stays empty without reference photos;
presumably it holds the re-identification features. It is **not** sent when
the device reconnects (2026-12-14: reconnect with `DEVICE_START_EVENT`,
`NTP`, `DEVICE_CONFIG_SYNC`, `P2P_SERVICE`, but no pet list), so a client has
to keep the last list. A full power cycle has not been checked.
- `LOW_LITTER_STATE` (event/post): low litter detection (`currentState`,
  `threshold`, `windowProbs`).

### Other device events

`DEVICE_START_EVENT` (boot: `pid`, `mac`, `uuid` = **TUTK UID**,
`hardwareVersion`, `softwareVersion`, `tutkP2pRegion`), `HEARTBEAT`,
`DEVICE_BENEFITS_EVENT`, `DEVICE_HTTP_TOKEN_EVENT`, `DEVICE_FILE_UPLOAD_EVENT`,
`DIAG_LOG_REPORT_EVENT`, `TRACK_POINT_EVENT`. These are telemetry and cloud
storage. Ignore them, except for the firmware version and the TUTK UID.

## Commands (cloud → device, `service/sub`)

The device replies on `service/post` with `{cmd, msgId, code: 0}`. The changed
state follows as `ATTR_PUSH_EVENT`. A reply can come twice: one manual `CLEAN`
was answered with `code: 0` and, 175 ms later, with `code: 2058`, together
with the device's short pause at the start of the clean. Use the first reply.
`ATTR_GET_SERVICE` gets no reply on `service/post`; the answer is the full
`ATTR_PUSH_EVENT` with the request's `msgId` (about 30 ms later).

### Actions: `DEVICE_EXECUTE_SERVICE`

```json
{"cmd":"DEVICE_EXECUTE_SERVICE","action":"CLEAN","ts":1797192072433,"msgId":"<uuid>"}
```

Seen: `CLEAN`, `LEVELING`, `STOP_LEVELING`, `EMPTY`. The app defines
`OPEN_DOOR`, `CLOSE_DOOR`, and `STOP_`/`SUSPEND_`/`RESTART_` for `CLEAN`,
`EMPTY` and `LEVELING`. There is no plain `STOP` and no `VACUUM`. `PURIFY` is
refused.

With the waste bin out (`rubbishInplaceState: false`) the device refuses
every start, `LEVELING` too, with `code: 2056` (no `msg`). While the bin was
out `devicePausedReasonList` held 5 (bin out) and 15, which came with
`weightPottyPetState: true` and stayed after the visit; both went away
together when the bin was put back, and the next `LEVELING` was taken.

### Settings: `ATTR_SET_SERVICE`

```json
{"cmd":"ATTR_SET_SERVICE","avoidRepeatClean":true,"ts":…,"msgId":"<uuid>"}
```

The app always sends a bundle: camera/odor/light time windows plus the field
that changed. **A single field works** (tested on 2026-12-13 with `lightSwitch`,
`soundSwitch`, `disableHardwareButton`, `volume`, `autoDelaySec`,
`deodorizationWindSpeed`, `petAlgo.reidThreshold` as `{"petAlgo":
{"reidThreshold": 0.55}}` and `manualDeodorizationSwitch`): `code: 0` after
50–400 ms, and a following `ATTR_GET_SERVICE` returned the new value; nested
`petAlgo` values are merged, not replaced. Only some changes are pushed on
their own (`enableLight`, `enableSound`, `disableHardwareButton`, the odor
control run state); read the full state back to confirm the rest. Time
windows are sent as local + UTC pairs (`cameraStartTime` + `cameraStartTimeUtc`).
The camera night vision is `nightVision: "AUTOMATIC"` in commands, but
`nightVisionMode` in state.

Fields seen in `ATTR_SET_SERVICE`:

```
afterDeodorizationSwitch, autoDelaySec, avoidRepeatClean,
cameraAgingType, cameraStartTime(+Utc), cameraEndTime(+Utc), cameraSwitch,
cleanMode, cleanModeEnable,
cloudVideoRecordAgingType, cloudVideoRecordMode, cloudVideoRecordSwitch,
deodorizationMode, deodorizationModeSwitch, deodorizationWindSpeed,
deodorizationStartTime(+Utc), deodorizationEndTime(+Utc), durationAfterDeodorization,
disableHardwareButton, enableAdsorption, enableAudioRecording,
enableAutoCleanInSleepMode, enableDeodorizationInSleepMode, enableFillLight,
enableMotionTracking, enableReverseCamera, enableSleepAutoVacuum,
enableSleepLight, enableSleepMode, enableSleepSound, filterLedSwitch,
idenPetExistWeight, lightAgingType, lightSwitch,
lightingStartTime(+Utc), lightingEndTime(+Utc), manualDeodorizationSwitch,
nightVision, nightVisionFullColorEnhance, nightVisionMode,
petAlgo{reidThreshold, detThreshold, …}, petDetectionSwitch,
sleepModeType, sleepStartTime(+Utc), sleepEndTime(+Utc),
soundAgingType, soundDetectionAgingType, soundDetectionSwitch, soundSwitch,
videoWatermarkSwitch, volume
```

Pet recognition sensitivity: `petAlgo.reidThreshold` 0.75 / 0.65 / 0.55
(lowest / middle / highest).

Time windows: `sleepModeType` and `cameraAgingType` are 1 = all day,
2 = custom hours. Switching sleep mode to all day takes effect at once (the
device pushed `enableLight`/`enableSound: false` right away). Times are
`"HH:MM"`; the state carries only the `…TimeUtc` field, commands carry the local
and the UTC value, converted with the UTC offset of the day the setting is made.
Sending only the changed pair (`sleepEndTime` + `sleepEndTimeUtc`) works.

Settings changed in the app reach the device as `ATTR_SET_SERVICE` bundles on
`service/sub` (through a local bridge they are visible on the local broker).
The device pushes only some of the changes back, so a local client that wants
to follow the app has to read `service/sub` and apply a bundle once the device
answers its `msgId` with `code: 0`. The device answered each app bundle twice
(both `code: 0`) because it received each bundle twice, see "Duplicate
delivery through the shared session".

### Other commands

- `ATTR_GET_SERVICE {}`: the cloud polls with it every 15–30 s. The device
  answers with the full `ATTR_PUSH_EVENT` on `event/post`, reusing the
  request's `msgId`. In the capture only 4 of 17 requests got an answer we could
  see. A local client can use it to fetch the full state on start-up.
- `DEVICE_CLEAN_SETTING_SERVICE {cleanPlan: […]}`: clean schedules.
- `DEVICE_CONFIG_SYNC {mqttAddr:[{host,port}], httpsAddr, tutkP2pRegion}`: sent
  after boot.
- `P2P_SERVICE {p2pType: "TUTK"}`: sent after boot (camera transport).

## Responses the cloud gives (needed only without the cloud)

After boot the device sends `NTP`, `SERVER_CONFIG_GET`, `DEVICE_START_EVENT`
and others, and expects answers. Without a cloud connection a local service
has to answer them.

Tested on 2026-12-14 with nobody answering (power cycle, relay off):

- After every connect the device sends `NTP` (plus `DIAG_LOG_REPORT_EVENT`)
  and waits. Without any message from the server it disconnects after about
  30 s and connects again (every 35 to 45 s); its connection LED blinks red.
  `DEVICE_HTTP_TOKEN_EVENT` repeats every minute.
- The first message to the device ends this: after a command it stayed
  connected and sent `DEVICE_START_EVENT` and `SERVER_CONFIG_GET`.
- Its clock is right from the start (`ts` within 0.6 s) and the sleep window
  (kept in UTC) starts and ends on time: the clock does not come from the
  `NTP` answer.
- The app reports the device as disconnected after about 10 minutes. The
  camera worked in the app until then, afterwards not any more.
- The device uploads its logs every 5 minutes to an upload URL the cloud sends
  (`DEVICE_FILE_UPLOAD_EVENT`, S3), most of its internet traffic (about
  150 KB per 5 minutes). Without the cloud there is no URL: it asks every
  minute and uploads nothing. Some internet traffic remains (a few KB per
  minute, probably TUTK and the like; the router logs no destinations for
  allowed traffic).

So without the relay, and with the relay when the cloud cannot answer, the
integration answers `NTP` (`protocol/ntp.py`): same fields as the cloud,
`msgId` of the request, time zone offset and the next two
DST transitions of Home Assistant's time zone. The cloud's answer carries
the request's `msgId` too and came 0.1-0.3 s after the request in the
captures. With the old Mosquitto bridge every answer came twice and the
device stayed connected; the integration still sends only one. The other
requests stay
unanswered; nothing was seen to depend on them. Templates are in `docs/examples/cloud_to_device__*.json`
(`NTP` with time zone and DST transitions, `SERVER_CONFIG_GET` with tuning
parameters, `DEVICE_CONFIG_SYNC`, `P2P_SERVICE`, acknowledgements with
`code: 0`).
