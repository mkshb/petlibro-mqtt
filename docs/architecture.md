# Architecture and decisions

Status: phases 1 to 3 and 5 implemented (entities, commands, settings, cloud
relay, camera). Phase 4 (account) postponed.
The decisions were made on 2026-12-13.

## Goal

A Home Assistant integration for PETLIBRO devices (Luma litter box first) that
receives state **locally over MQTT within about 1 s** and controls the device
locally. The **Petlibro cloud keeps working**: app (including its live view),
firmware updates and features we do not know yet. The camera in Home Assistant
is local too. The integration is meant to be
published (HACS), so setup has to be manageable for other users.

## Why a separate integration

| Option | Why not |
|---|---|
| Add Luma to `smcneece/petlibro-local` | A different approach: it replaces the cloud for feeders and fountains as an app (add-on) or container with its own interface and scheduler. This project wanted a native Home Assistant integration in which the cloud can stay. The two complement each other; the Luma findings from here are shared with petlibro-local (issue #20). |
| Add a local path to `jjjonesjr33/petlibro` | That integration is cloud-only. A local MQTT path with network and broker requirements is a major change in the opposite direction and a support burden for the maintainers. |
| **Own integration (`petlibro_mqtt`)** | Local first (`iot_class: local_push`), cloud only as an optional extra. |

The cloud integration can still run next to this one for cloud-only data such
as visit history.

## Data flow

```
                 tcp/1883 (DNAT or DNS override, 8883 blocked)
   Luma ───────────────────────────────▶ local Mosquitto (HA's broker)
                                             ▲            │
                         HA MQTT integration │            │ dl/PLLB001/<SN>/device/#
                                             │            ▼
                                     ┌──────────────────────────┐
                                     │ petlibro_mqtt            │
                                     │  · entities (state)      │
                                     │  · commands              │
                                     │  · cloud relay (opt-out) │──TLS 8883──▶ Petlibro cloud
                                     └──────────────────────────┘   (as the device)
```

### The integration is the cloud bridge

Instead of a Mosquitto bridge (needs `.conf` files, topic maps and stunnel for
the pinned certificate), the integration relays between the local broker and
the cloud itself:

- It connects to the cloud **as the device** (device username/password,
  `clientId` = serial, `cleansession false`, keepalive 100 s).
- Uplink `dl/<model>/<SN>/device/+/post`: local → cloud.
- Downlink `.../device/{service,event,ntp,config,system}/sub` and
  `dl/<model>/device/broadcast/sub`: cloud → local.
- **`device/ota/sub` is never relayed** (and the relay unsubscribes it from
  the shared session). A firmware update could remove the plain-1883 fallback
  and end local operation. There is no option to relay it; for a wanted
  update the device connects to the cloud directly for a while (network
  guide, "Firmware updates").
- TLS, checked against a pinned public key (base64 SHA-256 of the leaf
  certificate's SubjectPublicKeyInfo) plus the host name in the certificate,
  before the login is sent. SNI `mqtt.us.petlibro.com`. A key pin survives a
  certificate renewal that keeps the key; otherwise the new pin goes into the
  advanced options. Validity dates are not checked.
- Addresses: the public addresses DNS returns for `mqtt.us.petlibro.com`, then
  the shipped anycast addresses. Private or local DNS answers are ignored, so a
  local DNS override that points the host at HA does not make the integration
  connect to itself. Host name and pins can be changed in the advanced options.
- Uplink messages are dropped, not queued, while the cloud is not connected.
- The client is paho with one private method replaced (`_create_socket`):
  paho has no hook to check the server's key before CONNECT (with the
  device's login) is sent. Home Assistant pins paho (2.1.0 at the time of
  writing); a paho update has to be checked against this. The cloud's SUBACK
  is checked (refused topics are logged and shown in the diagnostics), at
  most 200 messages wait for the cloud's acks, and nothing paho's thread
  delivers after an unload is acted on. Reconnects use paho's doubling
  delay (1 s up to the maximum), without jitter: there is one connection per
  device, and a second client on the same serial is detected (repair issue
  after three short connections). The cloud host and pins can be changed in
  the advanced options if PETLIBRO moves them.
- Actions from the cloud (`DEVICE_EXECUTE_SERVICE`, on any channel including
  the model broadcast) are checked against their send time `ts` before they
  reach the device: the cloud keeps them in the persistent session while the
  relay is off and delivers them later. A start (clean, empty, level, or an
  unknown action) passes only with a valid `ts` at most 120 s old and at most
  30 s ahead of Home Assistant's clock; without one its age is unknown and it
  is dropped. A stop is dropped only when it is known to be older than 120 s.
  Drops are logged and counted (diagnostics: `stale_action_count`). The app's
  actions came 0.05 s after their `ts` in the captures. Settings pass even
  when late.
- Repairs: a refused login (wrong device credentials) stops the relay until the
  options are saved again; a key mismatch keeps retrying. Both raise a repair
  issue. A diagnostic sensor shows the relay status.
- Only one connection per serial is possible at the cloud. Any other bridge
  using that serial must be stopped first.
- Trade-off: while HA restarts the device looks offline in the app. The device
  keeps working.
- The relay can be switched off for users who want no cloud at all. Then the
  integration answers the device's time request (`NTP`) itself, with Home
  Assistant's time zone; without that answer the device drops its connection
  every 30 s (see `protocol.md`). Nobody answers `SERVER_CONFIG_GET` and the
  rest, and the pet list never arrives. Clock and sleep mode keep working
  (tested 2026-12-14); the camera in the app does not. The relay sensor shows
  "off".
- With the relay on, the cloud answers the time request as long as the relay
  is connected. If it is not (cloud or internet down, login refused,
  certificate mismatch, still connecting), the integration answers at once;
  if it is connected but the cloud's answer (0.1-0.3 s in the captures) has
  not come after 5 s, the integration answers then. Each request gets one
  answer, matched by msgId (`protocol/ntp.py` `TimeAnswers`): a late answer
  of the cloud is not passed on. So a cloud outage does not cost the local
  connection.
- The relay unsubscribes wildcard filters the device may have left in the
  shared persistent session (`dl/<model>/<SN>/device/+/sub`, `…/device/#`,
  `…/#`). Otherwise the cloud delivers matching messages twice, and
  `device/ota/sub` too.

## Layers

```
custom_components/petlibro_mqtt/
  manifest.json        dependencies: ["mqtt"], iot_class local_push,
                       "mqtt": ["dl/+/+/device/heart/post"] for discovery
                       (heartbeat every 90 s, so few discovery flows)
  __init__.py          setup/unload, one entry per device
  config_flow.py       MQTT discovery + manual (model, serial), options
  coordinator.py       subscribes dl/<model>/<SN>/device/+/post, keeps the
                       state, saves it (Store) so values survive a restart,
                       online = the broker is connected and a message came
                       within the last 5 min, since this start (the saved
                       state alone is not live); answers
                       the device's time request when the cloud does not
  relay.py             optional cloud relay: local broker <-> cloud, status,
                       repair issues
  login_capture.py     reads a device's MQTT login (config flow)
  camera.py            camera entity: live view and still picture via kalay/
  recorder.py          records visits (presence → camera session, lead-in,
                       MPEG-TS → MP4), retention; recordings.py: files on
                       disk; media.py: JPEG and MP4 with PyAV
  recordings_api.py    WebSocket list/delete/assign/clean-up and signed file view for cards
  media_source.py      recordings in the media browser
  recording_entities.py recording, last recording, record button
  card.py, frontend/   the Luma and visits cards, served by the integration
  kalay/               camera LAN client (Kalay/TUTK, Python port of the
                       go2rtc petlibro:// source), no HA imports: client,
                       assembler, MPEG-TS muxer, local live view server
  hub.py               shared by all entries: loaded devices, broadcast dedup
  pet_entities.py      the Pets entry: one HA device per pet, across devices
  cloud_mqtt.py        cloud MQTT client (paho, key pinning, addresses), no
                       HA imports
  descriptions.py      entity description classes, ModelDefinition
  entity.py, sensor.py, binary_sensor.py, switch.py, select.py, number.py,
  button.py, time.py   entity platforms, driven by model descriptions
  diagnostics.py       redacted (serial, credentials, tokens, UID, SSID)
  protocol/            pure Python, no HA imports, unit-tested
    messages.py        topics, payload parsing, dedup (topic + payload)
    state.py           merges pushes, derives activity, end of operations
    ntp.py             answer to the time request (time zone, DST)
  models/
    pllb001.py         Luma: entity descriptions, writable fields, actions
  cloud/               optional Petlibro account (later)
  translations/        en, de
```

New models are new files under `models/`. The protocol layer is shared.

## Setup for users (target)

The network part is described for users in `network-setup.md`.

1. **Network, once (unavoidable).** Redirect the device's `tcp/1883` to the
   HA broker, with source DNAT (most reliable, since the device has
   hard-coded DNS servers) or a DNS override. Block `tcp/8883` for the device
   so it falls back to 1883. Do **not** block the device's internet access
   entirely: the app's live view and the picture and log uploads need it.
   Home Assistant's camera does not: it needs UDP 32761 from Home Assistant to
   the device.
2. **Device login on the broker.** On HAOS with the Mosquitto add-on, the
   integration adds it through the Supervisor (like Z-Wave JS/Matter manage
   their add-ons). With your own broker, add it by hand.
3. **Device credentials**, one of:
   - captured in the config flow (`login_capture.py`): the router points the
     device at Home Assistant for a moment, the integration reads the CONNECT
     (and the model from the SUBSCRIBE) on its own port and hangs up,
   - from the cloud, if the API provides them (`DeviceMqttConfig` exists in the
     app; still to be checked),
   - entered by hand in the cloud relay options.
4. Add the integration. The device is discovered from its MQTT topic.

Best case on HAOS: router rule, install, enter a Petlibro (second) account, done.

## Several devices

Everything is laid out for several devices, also of the same model (two
Lumas, two fountains):

- One config entry per device (unique ID = serial number). Subscriptions,
  commands, saved state, repair issues and diagnostics are per entry.
- MQTT QoS: Home Assistant subscribes to the device's topics with QoS 1, so a
  short hiccup between Home Assistant and the broker loses no event (visits,
  replies); the duplicates that QoS 1 can bring are dropped by the
  deduplicator (topic plus whole payload). Everything Home Assistant sends
  to the device (commands, state requests, time answers, relayed cloud
  messages) goes with QoS 0: paho keeps QoS 1 messages it could not deliver
  and sends them after a reconnect, so a command that was reported as
  failed could otherwise run minutes later. The device's reply on
  `service/post` is the acknowledgement; it must match the command's msgId
  and command name. Without a broker connection nothing is sent.
- Availability: entities with live values are unavailable while the device
  is offline, also right after a restart until the device was heard (it
  answers the state request within a second) and at once when the MQTT
  broker connection drops. Values that stay true offline (last cleaning,
  filter date, last visit, its duration, weight and grams, the pet list) keep
  showing the saved value. After the broker comes back the state is
  requested at once.
- Start actions (clean, level, empty) are checked in the coordinator, so the
  check holds for buttons, cards and automations alike: the state must be
  live (online and heard from since this start, not only the saved state),
  no operation running, no cat inside (`weightPottyPetState`; unknown does
  not block, it is pushed only on change), and the waste bin in place (the
  device refuses every start without it). One start at a time (`command_pending`). The button
  platform has no queue (`PARALLEL_UPDATES = 0`), so a cancel never waits
  behind a start; without a live state a cancel tries every `STOP_*`. These
  checks come on top of the device's own.
- Entity unique IDs contain the serial number. The first device of a model is
  named after the model ("Luma"); every further one gets the end of its
  serial number ("Luma 7F47"), so entity IDs stay readable.
- Cloud relay: one cloud connection per device, with the device's login
  (devices of one model on one account share it, as they do with the cloud).
  The cloud's broadcast to all devices of a model (`dl/<model>/device/broadcast/sub`)
  arrives at every relay; the hub (`hub.py`) passes it to the local broker
  only once.
- The hub (`hass.data[DOMAIN]`) knows every loaded device coordinator. It is
  what the Pets entry reads.

## Pets

**Source.** The cloud sends the pets bound to a device with
`PET_PROFILE_SERVICE` (id, name, re-identification features; see
`protocol.md`). The device entry reads it on `service/sub` and saves it. No
Petlibro account is needed, but a cloud connection is: the list only comes
from the cloud, so without the cloud relay (or another bridge) there are no
pets. Weight, birthday, breed and photo stay in the cloud. The Luma has a
diagnostic "Pets" sensor (number of bound pets).

**The Pets entry.** Since Home Assistant 2026.10 a device belongs to exactly
one config entry. A cat that uses two litter boxes and a fountain must still
be one device, so the pet devices belong to a separate config entry
(`unique_id` `pets`, `data.entry_type` `pets`). When the first device reports
a pet, a discovery flow offers it; the user confirms once. To not have it,
ignore the discovery: a deleted Pets entry is offered again.
`pet_entities.py`:

- one device per pet, identifier `pet_<id>`, named like the pet in the app
  (renames in the app are followed);
- per device that knows the pet: that device's pet sensors (the model's
  `pet_sensors`), named after the device, e.g. "Cat A Last visit (Luma)"
  (follows renames of the device in Home Assistant);
- across devices: summaries, e.g. "Cat A Visits today" (sum over all
  litter boxes) and "Cat A Last visit" (latest of them).

A pet unbound from one device loses that device's sensors; a pet no device
knows loses its device. Removing waits until every enabled device entry is
loaded and has sent its list, so a device that starts late does not cost its
pets their history. A deleted device entry takes its sensors along.

Luma sensors per pet: last visit, visits today, urinations and defecations
today, last visit duration, weight, grams left at the last visit,
recognition features. The visits come from `PET_POTTY_EVENT` (the device's
own recognition, sent when the cat left); the rest is tied to the visit by
time (`protocol/visits.py`): the weight is the median of the scale's values
during the visit (the AI's `obsWeight` only as a fallback), findings are the
AI's result types, the grams left the tare after minus before. Data that
arrives up to 60 s after the event still counts. The camera's matches
(`petId` in `AI_DETECTION_EVENTS`) are not a verdict: a recording keeps them
apart as `camera_pets`. A cat on the scale for 5 s or more while the device
is idle, without `PET_POTTY_EVENT`, is an unassigned visit (Luma sensor
*Unassigned visits today*); an event that still comes takes it back. The
user can give a visit to a pet in the visits card (`recordings/assign`): the
clip's JSON keeps the answer (`assigned`, the device's verdict apart as
`device_pets`), and `DeviceState.assign_visit` moves what was counted in the
clip's time; a verdict that comes later for that time is ignored. Kept in
the device entry's saved state; "today" is Home Assistant's local day and starts again at
midnight.

## Optional Petlibro account

Only for things MQTT does not carry: the device name from the app, pet
details (weight, photo), maybe the device MQTT credentials. The camera needs
no account: the Luma accepts a LAN session with the UID it sends itself, no
`authKey` (see `camera.md`).

- Petlibro allows **one session per account**: logging in with the main
  account kicks out the app or another integration. Devices can be shared with
  **up to 5 accounts**, so the docs recommend a second account.

## Camera

See `camera.md`. Implemented in phase 5: own LAN client (`kalay/`), UDP 32761
from Home Assistant to the device, no cloud call and no vendor libraries in the
repo.

## Phases

1. Skeleton, protocol layer and tests (sanitized fixture), read-only entities
   from `ATTR_PUSH_EVENT` / `DEVICE_EXECUTE_EVENT`.
2. Commands (`DEVICE_EXECUTE_SERVICE`, `ATTR_SET_SERVICE`). Needs a broker user
   with write access to `dl/<model>/<SN>/device/service/sub`. To verify: the
   cloud ignores replies to commands it did not send.
3. Cloud relay in the integration (replaces any Mosquitto bridge). Options:
   relay on/off, device user name and password (entered by hand for now).
4. Optional Petlibro account (device name, pet details, credentials).
   Postponed: pet names come over MQTT, the camera needs no account.
5. Camera live view (TUTK, LAN): own Python client (`kalay/`), still picture
   and live view, see `camera.md`.

## Publishing rules

- Never commit raw captures (`local/` is git-ignored). Use
  `tools/sanitize_capture.py` for fixtures.
- No TUTK/vendor binaries, no product images (no rights).
- README states clearly: unofficial, not affiliated with PETLIBRO.

## Tasks, threads and failures

What runs where, and what happens when something fails:

| Part | Runs as | Stops with |
|---|---|---|
| Coordinator (state, commands, time answers) | callbacks of Home Assistant's MQTT integration; timers for online check, midnight, time fallback | unload: unsubscribed, timers and pending commands cancelled, state saved |
| Cloud relay | paho network thread; hands everything to the event loop | unload: thread stopped, later callbacks ignored |
| Camera session | asyncio task (Kalay over UDP), one per device, shared by live view, pictures and recorder | 10 s after the last user, or unload |
| Recorder | callbacks on the camera's frames; a writer task per clip; file work in the executor | unload: the running clip is finished, its files written |
| Login capture | asyncio TCP server during the config flow | when a login came, after 10 minutes, or when the flow ends |

| Failure | Effect |
|---|---|
| Internet or PETLIBRO cloud down, relay on | Local control and state go on; the integration answers the device's time request itself; the app shows the device offline. |
| MQTT broker down | Entities with live values unavailable at once, commands refused; after the broker is back the state is requested at once. |
| Device off or out of Wi-Fi | Offline after 5 minutes, repair issue after 15. |
| Camera unreachable | Picture and live view fail; the last picture stands in for up to 10 minutes; visits are still counted (MQTT). |
| Recording folder full, slow or away | No new clips below 512 MB free; a clip ends early if the storage falls behind; repair issues; the rest goes on. |

**Local-first, not fully offline.** Everything the integration does works
without the internet. The device itself still wants the PETLIBRO cloud for
some things that are not the integration's: the app, its own firmware
updates, uploading its logs. With the relay off and the device blocked from
the internet these stop; clock, sleep mode and cleaning keep working
(tested 2026-12-14), and the camera in Home Assistant works without the
internet (tested over 30 minutes).

