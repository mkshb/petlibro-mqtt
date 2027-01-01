# Changelog

## 0.1.0b8 (beta)

### Added

- **Drinking at the fountain** (Dockstream 2 Cordless): drunk today, drinks
  today, the last drink with its amount, and what evaporated today.
  Evaporated is what the scale lost with nobody at the fountain, the rest was
  drunk. A visit that takes 3 g or more is a drink.
- **Water use in the fountain card**: the last 7 or 30 days, divided into
  drunk and evaporated, and the time of day the cats drink.

### Changed

- *Water lasts* counts down to where the fountain stops its pump, no longer
  to an empty container, and uses the average of the last 3 full days
  instead of 7. It shows fewer days than before.

### Fixed

- A cat that was only partly on the scale no longer gets a weight of a few
  hundred grams: less than 500 g is not taken as the weight of a pet.

## 0.1.0b7 (beta)

### Added

- **Delete videos without a visit**: in the visits card, for administrators.
  It lists the videos in which nothing points to a visit (no weight, less
  than 3 seconds on the scale, no pet, no urine or stool), to look at before
  you delete them. Videos recorded by hand or cut off by a restart are never
  among them. The counts of your pets do not change.

## 0.1.0b6 (beta)

### Added

- **Say which cat it was**: open a visit in the visits card and choose the
  pet (administrators). The visit then counts for that pet: last visit,
  visits, urinations and defecations today, duration and weight. Also
  corrects a wrong verdict of the device, or takes one back. Kept in Home
  Assistant only; the PETLIBRO app does not learn about it.

### Changed

- **Only real visits are recorded.** The camera also sees cats that walk past
  or look in, and every one of them left a video. Now a video is kept only if
  the cat was on the scale for at least 3 seconds, the device gave the visit
  to a pet, or you pressed *Record video*. The new option *Keep everything
  the camera sees* brings back the old behaviour, for example for kittens too
  light for the scale. Videos recorded before stay until their time is up.

## 0.1.0b5 (beta)

### Fixed

- A Luma that talks only to your broker is now discovered. Discovery
  waited for its heartbeat, but a Luma that gets no answer hangs up after
  30 seconds and never sends one. Discovery now also takes the time request
  every device sends right after connecting.

## 0.1.0b4 (beta)

### Added

- **PETLIBRO Dockstream 2 Cordless (PLWF116)**, tested on firmware 0.3.29
  and 0.3.62:
  - water in the container and the water level as the fountain counts it
    (ok, low, or too low with the pump stopped, as its light shows), water
    low, water used today and how many days the water lasts, weight on the
    scale, water container removed;
  - battery level and state, power supply (dock or battery), when the radar
    last saw a pet, last restart and why, Wi-Fi signal;
  - pump on/off and mode, light, light hours and window, filter reminder
    light, low-water threshold;
  - filter: when it is due (as the app counts), reset with the interval
    kept in Home Assistant, and a repair notice once it is due that resets
    it from the notice;
  - scale calibration, with the water container lifted;
  - the network errors the fountain reports, in the diagnostics;
  - a dashboard card for the fountain.
- A Luma without a camera address gets a repair notice that asks for it;
  the address entered there is saved in the options. The login capture
  suggests the address the device connected from.
- End-to-end tests for both devices: Home Assistant's real MQTT integration
  against a local broker, a fake device that plays the captures and a fake
  cloud with TLS for the relay (`tests/e2e`, needs `amqtt`).

### Documentation

- `docs/protocol-fountain.md`: the fountain's protocol, its water level
  rule, how the app counts the filter, what never reaches the fountain
  (cleaning reminder, notifications).

- README: automation examples, privacy, removal and going back to the
  cloud, who sees the videos, the release steps. Architecture: QoS,
  availability, start checks, time answers, tasks and threads, failure
  behaviour, local-first versus offline. Network guide: broker ACLs and
  firmware updates. A quality scale self-assessment.

### Improved

- Live view, camera picture and recordings start about one second sooner:
  the camera connection no longer waits a full second for an answer to its
  LAN search, which the camera never sends. Measured on a PLLB001: first
  key frame after about 1 s instead of 2 s.
- Faster with large video archives, above all on a NAS: the folder size is
  counted at most every 5 minutes (and after every change) instead of on
  every list request, and the pet card's request reads only as many days
  as it needs. Measured with 600 clips: 48 ms to 0 ms and 94 ms to 15 ms
  on a local disk.
- When the PETLIBRO cloud refuses the device login the relay uses, Home
  Assistant now asks for the new login (reauthentication) besides the
  repair notice.
- The options check that the recording folder can be written (a network
  share that is not mounted or read-only is refused right away).

### Security

- The recordings list and the video and picture files are only given to
  users who may read the device's camera entity (administrators always).
- Diagnostics keep only numbers, true/false and text shaped like an enum,
  a time, a version or a list of numbers from the device state; any other
  text (a name, an address, a token, a field not known yet) is redacted.
  The recording folder and the broker's host name are redacted too, and pet
  IDs are replaced by numbers.
- The login capture takes at most four connections at once.
- `tools/sanitize_capture.py` finds secret keys in any case and spelling
  (`httpToken`, `Password`, `macAddress`, ...), secret values under any key
  (JWTs, AWS key IDs and signatures, e-mail addresses, MAC addresses) and
  gives pet names stand-ins.
- Network guide: broker access rights are now bound to the device's login
  instead of its client id. The former `pattern readwrite dl/+/%c/#` held for
  every broker user, and any user could pick a device's serial number as its
  client id. New: one `user` block per device login (devices of one model
  on one account share it, so it lists each of their serial numbers) with
  the same range of topics as before, Home Assistant's rights, the setup for the Mosquitto add-on, and
  what ACLs do not protect (unencrypted local MQTT, the device login is also
  its cloud login).

### Fixed

- The grams a visit left are unknown instead of absurd when the device
  takes something else as its new empty drum: a toy that lay still was
  tared in, and the visit was shown with 2.56 kg. Values outside -50 to
  500 g are no longer used.
- Luma card: a failed action showed two messages, Home Assistant's in your
  language and the card's own in English. Only Home Assistant's is left. A
  refused command reads "The device refused LEVELING (code 2056)." instead
  of naming the MQTT command and an empty text.
- Pet card: the values of each litter box (weight, grams, "on ...") are
  matched by the device, not by names. Renamed devices or entities, or two
  litter boxes with the same name, mixed them up; the card now also shows
  the name you gave the device. The per-device pet sensors carry the
  attribute `source_device_id` for this.
- Cloud relay: subscriptions the cloud refuses are reported (log, last
  error, diagnostics) instead of a relay that looks connected but receives
  nothing; device messages waiting for the cloud are limited to 200; and
  nothing paho's thread still hands over after an unload (a status, a
  message) creates repair issues or sends to the device.
- Camera: when no new picture can be had, the last one stands in for at
  most 10 minutes instead of for ever; while a session runs (live view or a
  recording) the picture comes from it instead of a second session to the
  camera. The integration now depends on Home Assistant's stream
  integration, which brings PyAV and NumPy in the versions Home Assistant
  pins; before, setups without `default_config` could lack them.
- Recordings: an MP4 is written under a temporary name and renamed when
  complete, and the JSON files are written atomically, so a crash or a full
  disk leaves no broken clip; additions to a clip's JSON no longer get lost
  when two come at once. Retention deletes only the integration's own files
  (it removed whole day folders). Files are served only if they are regular
  files inside the device's folder, not symlinks. Two devices of the same
  model whose serial numbers end alike get separate folders.
- Long-term statistics of the daily counts (visits, urinations,
  defecations, unassigned visits today): they can go down within a day
  (late findings correct them, a visit is taken back), which state class
  `total_increasing` reads as a new cycle, adding the value again. They are
  now state class `total` with the start of the local day as `last_reset`.
  Existing statistics are kept; past days may still hold such extra counts.
- A recording no longer takes the cat of an earlier visit: when the
  device's verdict on the previous visit comes while the next one is
  recorded (the cat came back quickly, or late messages after a reconnect),
  it goes to the clip it belongs to, not to the running one.
- Commands could run minutes after they were reported as failed: with
  QoS 1, MQTT keeps what it could not deliver and sends it after the
  broker connection is back. Commands (and relayed cloud messages) now go
  with QoS 0, the device's reply being the acknowledgement, and are not
  sent at all without a broker connection. The device's messages are
  subscribed with QoS 1. A reply counts only if it answers the same command.
- Messages with unexpected types (a number where a list belongs, a list as
  an action, NaN or infinite numbers), payloads over 256 KB or nested too
  deep no longer raise in the MQTT callback; they are ignored, or the odd
  field is. A message the state cannot take is logged at most once an hour
  per command, without its content, and the device stays online.
- A stop that the device refused or did not answer no longer makes the
  regular end of the operation look stopped (the last cleaning was not
  updated then). A stop request belongs to the running operation and is
  dropped when a new one starts.
- The device is offline at once when the connection to the MQTT broker
  drops, and after a restart only once it was heard from again: saved values
  no longer look live. Values that stay true while offline (last cleaning,
  filter date, last visit, its duration, weight and grams, the pet list) stay
  available with their saved value. After the broker comes back the state is
  requested at once.
- Recording visits can no longer fill Home Assistant's memory: video
  waiting to be written is limited to 32 MB (a hanging NAS ends the clip
  early with what was written), the lead-in to 16 MB, and clips are
  finished one at a time. No new clip starts with less than 512 MB free;
  repair notices for low space and for write errors.
- Cloud relay: an action from the cloud that starts the drum is passed on
  only with a valid send time at most 120 s old and at most 30 s ahead; one
  without a send time, or far ahead, is dropped instead of run. This now
  also holds for actions on the model broadcast. Stops are dropped only when
  known to be old. The network guide describes how to install a wanted
  firmware update, which the relay never passes on.
- Messages the Luma queued while disconnected and sends after newer ones
  (seen after a reconnect) no longer turn back newer values: every field
  keeps the device time of its value. A boot or a corrected clock starts
  over. A late visit is still counted, once, for its own day. Retained
  messages on the broker no longer make the device look online and are not
  passed to the cloud.
- Clean, level and empty are refused, with a clear message, while the
  device's current state is not known (offline, or only the saved state
  after a restart), while an operation runs, while a cat is inside, and
  while the waste bin is out. This holds for buttons, cards
  and automations. One start at a time; cancel no longer waits behind a
  start that waits for the device, and without a current state it tries
  every stop. The Luma card shows unknown litter and waste bin states as
  unknown instead of OK, says why a start is disabled, and allows one press
  at a time.
- With the cloud relay on, the integration now answers the device's time
  request itself when the cloud cannot (cloud or internet down, login
  refused, certificate mismatch, still connecting) or has not answered after
  5 seconds. Before, a cloud outage made the Luma drop its local connection
  every 30 seconds. Each request gets one answer: a late answer of the cloud
  is not passed on.

## 0.1.0b3 (beta)

- Every release has the integration as `petlibro_mqtt.zip` attached, and
  HACS installs from it (`zip_release`). That way GitHub counts the
  downloads.

## 0.1.0b2 (beta)

- Dashboard card for the Luma, shipped with the integration (no extra
  download, no dashboard resource): camera picture with a live view on tap,
  state, problems, litter, waste bin and filter, the actions, and all
  settings in tabs.
- Recording visits (optional): a video of every visit from the local
  camera, with up to ten seconds before the cat stepped in, kept in a folder
  of your choice (also a NAS) for a number of days or up to a size. In the
  media browser and in a new visits card (thumbnails by day, filters, player).
  Entities: recording, last recording, and a button to record a clip.
- Pets: last visit, visits today, last visit duration and weight per pet,
  from the device's own recognition (PET_POTTY_EVENT) and the AI's weight
  during the visit; visits today also summed over all devices.
- What the cat left: urinations and defecations today per pet, from the
  device's own detections (`urination`, `soft_stool`, ...), and the grams
  left at the last visit (tare after minus before, experimental). Videos
  get a picture of the drum after the visit (and before it with enough
  lead-in); the visits card shows them with the findings.
- The Luma card shows *REC* while recording, and its notices sit on the
  picture so the card keeps its height.
- Unloading a device no longer waits about 35 seconds while the live view
  is open.
- Pet card: one card per pet with picture, today's visits, urinations and
  defecations, weight with trend and grams left, visits over 7
  days, weight over 30 days and the last visit to play. The picture comes
  from an entity, Media, a URL, or the cat cut out of its last recorded
  visit.
- Visits the device gives to no pet (a short visit, for example) no longer
  carry the cat the camera matched: the visits card shows it as a guess
  (*Mia?*), and it counts for no pet, as in the app. New Luma sensor
  *Unassigned visits today*.
- The visits card shows one day at a time (‹ › and a day list with the
  number of visits) and loads only that day, so it stays small and quick
  with many visits. The pet card asks only for its pet's recordings.
- The cards are written in TypeScript now (`frontend-src/`), with type
  checks and tests in CI; the shipped files are built from it and stay
  readable. The visits card no longer adds its click handlers again when
  its configuration changes (*Show more* jumped twice after an edit).
- A 90-second explainer video of the network setup, linked from the README
  and the network guide (source and render script in `tools/explainer/`).
- Odor control: the switch for keeping the odor control running after
  cleaning is named so (it was "after use"), and its duration (1 to 5
  minutes) is a new setting.

## 0.1.0b1 (beta)

First beta. Device: PETLIBRO Luma smart litter box (PLLB001). See
[Known limitations](README.md#known-limitations) for what is not confirmed
yet.

- Local push over your own MQTT broker: state, faults and settings of the
  Luma in Home Assistant within about a second; commands (clean, empty,
  level, stop) and settings (sleep mode, odor control, cleaning, lights,
  sound, child lock and more).
- Discovery from the device's heartbeat, or manual setup by serial number,
  or by capturing the device's MQTT login in the config flow.
- Optional cloud relay: keeps the PETLIBRO app and cloud working while the
  device talks only to your broker. Pinned cloud key, firmware updates not
  relayed, late app actions dropped.
- Without the relay the integration answers the device's time request, so it
  stays connected.
- Camera: live view and still pictures straight from the device on your LAN
  (no account, no vendor library, no extra program).
- Pets bound in the app become their own devices (from the cloud's pet list).
- Several devices, also of the same model.
- Repair issues for a silent device and for cloud relay problems;
  diagnostics with private data redacted.
