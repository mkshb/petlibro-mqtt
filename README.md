# PETLIBRO MQTT (local) for Home Assistant

Unofficial. Not affiliated with or endorsed by PETLIBRO.

> **Beta.** In daily use with two cats, two Lumas and a fountain in one home;
> see [Known limitations](#known-limitations). Reports of what works and what
> doesn't are very welcome.

> [!WARNING]
> **Cleaning while nobody is watching.** A cleaning started from Home
> Assistant or an automation may run while you are away. There is one report
> of a Luma that kept cleaning even though something was blocking the drum
> (not confirmed, possibly a single unit). The integration only knows what the
> device reports; it cannot see a toy or anything else in the drum.

A Home Assistant integration for PETLIBRO devices that works over **your own
MQTT broker** instead of the PETLIBRO cloud. State changes arrive within about
a second, commands work without the cloud, and the camera picture comes
straight from the device on your network. If you like, a built-in relay keeps
the PETLIBRO app working at the same time.

Supported devices:

- **PETLIBRO Luma smart litter box (PLLB001)**
- **PETLIBRO Dockstream 2 Cordless fountain (PLWF116)**, early: see
  [Known limitations](#known-limitations)

Other models use the same protocol and can be added (see
[Contributing](#contributing)).

## Features

For the Luma:

- **State**: activity (idle, cleaning, emptying, …), cat inside / nearby,
  door, waste bin full or missing, low litter, faults, last cleaning, filter
  replacement, Wi-Fi signal.
- **Commands**: clean, level litter, empty all litter, cancel the current
  operation. A start is refused while the device's current state is not
  known (offline, or not heard from since Home Assistant started), while an
  operation runs, while a cat is inside, and while the waste bin is out (the
  device then refuses leveling too). The device's own safety checks stay as
  they are.
  Cancel is always tried.
- **Settings**: automatic cleaning and its delay, cleaning mode, sleep mode
  and its hours, odor control (mode, fan speed, schedule, timed shut-off),
  indicator lights, sound and volume, child lock, camera settings, pet
  recognition sensitivity.
- **Camera**: live view and still pictures straight from the device (no
  account, no vendor library, no extra program).
- **Recording visits (optional)**: a video of every visit, kept on your own
  disk or NAS for as many days as you like, in the media browser and in a
  visits card. No cloud, no subscription.
- **Pets**: pets bound to the device in the app become their own devices,
  with visits today, last visit, its duration and the weight, from the
  device's own recognition. Visits the device gives to no cat are counted
  apart.

For the Dockstream 2 Cordless:

- **State**: water in the container and the fountain's water level (ok,
  low, or too low with the pump stopped, as its light shows), water used
  today, weight on the scale, water container removed, battery level and state, power supply
  (dock or battery), when the radar last saw a pet, filter replacement,
  Wi-Fi signal, last restart and why (taken off the dock restarts it).
- **Drinking**: drunk today, number of drinks today, the last drink with its
  amount, and what evaporated today. How many days the pump keeps running at
  the rate of the last three full days, before the water gets too low.
- **Settings**: pump on/off, pump mode (continuous or pet-sensing flow),
  light, light hours and window, filter reminder light, low-water threshold.
- **Scale calibration**, as in the app: with the water container lifted.
- **Filter**: when the filter is due, a reset after a filter change and
  the interval (1 to 60 days, kept in Home Assistant; set it to the app's
  value). A reset in the app reaches Home Assistant; a reset in Home
  Assistant reaches the fountain, but the app keeps its own date, because
  the cloud does not take the date from the fountain.
- **Repairs**: once the filter is due, Home Assistant shows a repair
  notice; confirming it resets the filter, like the reset button.
- Not included: the app's cleaning reminder. It lives in the cloud only and
  never reaches the fountain, so Home Assistant cannot see it.

For all devices:

- **Cloud relay (optional)**: keeps the app, notifications and cloud features
  working while the device talks only to your broker.
- Several devices, also of the same model. Repair issues when a device goes
  silent or the relay has a problem. Diagnostics with private data removed.

## Requirements

- Home Assistant 2026.10 or newer with the **MQTT** integration set up (for
  example with the Mosquitto broker add-on).
- A router that can **block one port and redirect another** for the device.
  The device is hard-wired to talk to the PETLIBRO cloud; two router rules
  make it talk to your broker instead. Step-by-step recipes for UniFi,
  OpenWrt, OPNsense/pfSense, MikroTik and plain iptables:
  **[network setup guide](docs/network-setup.md)**.
- The device's own MQTT login added to your broker. The integration can read
  it for you (see below).

## Installation

**HACS** (recommended): HACS → three dots → *Custom repositories* → add
`https://github.com/mkshb/petlibro-mqtt` as type *Integration*, then install
*PETLIBRO MQTT (local)* and restart Home Assistant.

**Manually**: download `petlibro_mqtt.zip` from the
[latest release](https://github.com/mkshb/petlibro-mqtt/releases/latest),
unpack it into `custom_components/petlibro_mqtt` in your configuration
folder and restart. Or copy `custom_components/petlibro_mqtt` from the
repository.

## Setup

**The network part in 90 seconds** (video, no sound):

https://github.com/user-attachments/assets/e8e56f83-89ca-4153-a046-c6c59aaee765

1. Set up the router rules ([network setup guide](docs/network-setup.md)).
2. Get the device's MQTT login: Settings → Devices & services → Add
   integration → *PETLIBRO MQTT (local)* → **Capture the device's login**.
   Home Assistant listens for a moment; point the redirect at it, the device
   logs in, and the dialog shows user name and password. For a Luma it also
   suggests the camera address: the address the device connected from.
3. Add that login to your broker (Mosquitto add-on: *Configuration* →
   *Logins*) and point the redirect back at the broker.
4. The device shows up as discovered within seconds. Alternatively
   add it by model and serial number.

### Options

Settings → Devices & services → PETLIBRO MQTT → the device → *Configure*:

| Option | Meaning |
|---|---|
| Relay to the PETLIBRO cloud | Keeps the app working. Needs the device login. Off: the app shows the device as offline. |
| Device user name / password | The device's MQTT login (filled in by the capture). |
| Device address (camera) | The device's IP address, for the camera. Without it a repair notice asks for it. |
| Recording visits | On/off, only visits or everything the camera sees, folder, how many days to keep, size limit (see [Recording visits](#recording-visits)). |
| Advanced | Cloud host and certificate key pins; leave empty. |

## With or without the cloud

- **Relay on**: Home Assistant and the app both work. App commands are passed
  on; firmware updates are not (they could end local operation). App actions
  that arrive late because the relay was off are dropped.
- **Relay off**: everything in Home Assistant keeps working, including the
  clock, sleep mode and the camera in Home Assistant (tested for 30 minutes).
  The app shows the device as offline, its camera view stops, and the pet
  list is not updated.

## Camera

Set the device's IP address in the options. The camera works once the
device has restarted after installing the integration (it reports its camera
ID only when it starts). The live view runs only while someone watches it.

## Recording visits

Turn on *Record visits* in the device's options. The integration then
records a video of every visit, straight from the camera on your network:

- A video starts when a cat is inside and ends ten seconds after it left.
  When something comes near the device first, the camera starts early, so
  the video includes up to ten seconds before the cat stepped in.
- **Only visits are kept**: the cat was on the scale for at least 3 seconds,
  or the device gave the visit to a pet. The camera also sees cats that walk
  past or look in; those videos are dropped when they end. *Keep everything
  the camera sees* keeps them too, for example for kittens too light for the
  scale (below about 0.5 kg).
- Per visit: an MP4 (the camera's own H.264, not re-encoded, about 10 MB a
  minute), a thumbnail, a picture of the drum after the cat left (and one
  before it, when there was enough lead-in), a portrait of the cat (cut out
  where the device's AI saw it) and a small JSON file (start,
  duration, cat, weight, detections such as urine or soft stool, and the
  grams left). The cat is the one the device gave the visit to, or the one
  you chose in the visits card; a cat only the camera matched is kept apart
  (`camera_pets`).
- **Folder**: empty means `petlibro` in Home Assistant's media folder
  (`/media/petlibro` on Home Assistant OS). For a NAS, add it under
  Settings → System → Storage → *Add network storage* (it is mounted below
  `/media`) and enter that folder. Other folders must be in
  `allowlist_external_dirs`.
- **Keep for** (default 30 days) and **at most** (GB, 0 = no limit): older
  videos are deleted every night, the oldest first above the size limit.
  Only files the integration wrote are deleted; anything else you put into
  the folder stays.
- **Full or slow storage**: with less than 512 MB free in the folder no new
  video starts, and a repair notice says so (it goes away by itself when
  there is room again). If the storage falls behind (a hanging NAS), a video
  ends early with what was written instead of filling the memory; if
  writing fails, a repair notice stays until the next video was saved.
- **Media browser** → *PETLIBRO* → device → day → visit.
- **Who sees the videos**: in the visits and pet cards, users who may read
  the device's camera entity (administrators always; others depending on
  Home Assistant's user permissions). Only administrators can delete. The
  links the cards get are signed for 12 hours and stop working when the
  user logs out. The media browser does not check entity permissions (Home
  Assistant gives it no user), so every user who can open it sees the
  videos there.
- Entities: *Recording* (on while recording), *Last recording* (when, with
  detections and pets as attributes) and the button *Record video* (30
  seconds, also with recording off: handy to try it out).

Cats that only walk past or look in start a recording too; the videos
without a visit can be deleted in the visits card.

## Dashboard card

The integration brings its own cards for the Luma, its pets and visits, and
the Dockstream 2 Cordless fountain: no extra download and no dashboard
resource needed.

<p>
  <img src="docs/images/card.png" alt="The Luma card in the light theme: camera picture, state, tiles, actions and settings" width="340">
  <img src="docs/images/card-dark.png" alt="The Luma card in the dark theme" width="340">
</p>

**Add it in the dashboard:** edit a dashboard → *Add card* → search for
*PETLIBRO Luma (MQTT)* → choose the Luma under *Device* (with only one Luma
it is already selected) → *Save*.

<img src="docs/images/card-editor.png" alt="The card's editor with the device selection" width="400">

| Option | Meaning |
|---|---|
| Device | Which Luma. Optional with only one. |
| Name | Shown instead of the device name. |
| Picture URL | A picture of your choice instead of the camera picture. |

**Or in YAML:**

```yaml
type: custom:petlibro-mqtt-luma-card
device_id: <the Luma's device ID>   # optional with only one Luma
name: Litter box                    # optional
image: /local/luma.jpg              # optional
```

The card shows the camera picture (refreshed every minute; *Live* plays the
live view in the card and stops after five minutes), the state, problems,
litter, waste bin and filter, the actions, and the settings in tabs. The
moon opens the sleep mode settings. *REC* shows while a visit is recorded.
Labels follow the language of your user profile.

### Pet card

<p>
  <img src="docs/images/pet-card.png" alt="The pet card in the light theme: photo, today's visits, urinations and defecations, weight, visits over 7 days and weight over 30 days" width="340">
  <img src="docs/images/pet-card-dark.png" alt="The pet card of a second cat in the dark theme" width="340">
</p>

*Add card* → *PETLIBRO pet (MQTT)* → choose the pet. One card per pet:
picture, last visit, today's visits, urinations and defecations, weight
(with a trend arrow against the last 7 days) and grams left at the last
visit, visits per day over the last 7 days and the weight over 30
days (from Home Assistant's long-term statistics, so they fill over time),
and the last recorded visit to play. It counts only the visits the device
gave to this pet, as the app does.

The picture: an entity of your choice (for example the avatar `image.…`
of the PETLIBRO cloud integration), else a picture from *Media* (pick or
upload it in the card's editor), else a URL, else the cat cut out of its
last recorded visit (where the device's AI saw it), else an icon.

```yaml
type: custom:petlibro-mqtt-pet-card
device_id: <the pet's device ID>
name: Luna                             # optional: instead of the pet's name
media:                                 # optional: a picture from Media
  media_content_id: media-source://media_source/local/einstein.jpg
  media_content_type: image/jpeg
image_entity: image.einstein_avatar   # optional
image: /local/einstein.jpg            # optional
```

### Visits card

<p>
  <img src="docs/images/visits-card.jpg" alt="The visits card in the light theme: today's visits with the day switcher, filters by cat, the cat, the findings and the duration of each visit, and one visit with the camera's guess" width="340">
  <img src="docs/images/visits-card-dark.jpg" alt="The visits card in the dark theme" width="340">
</p>
<p>
  <img src="docs/images/visits-player.jpg" alt="A visit played in the card, with the cat, weight, findings, grams left and the drum after the visit" width="340">
  <img src="docs/images/visits-player-dark.jpg" alt="The same in the dark theme" width="340">
</p>

<sub>Screenshots with sample values and blurred camera pictures.</sub>

*Add card* → *PETLIBRO visits (MQTT)*. Shows the recorded visits of all
devices (or the one chosen under *Device*) one day at a time, so the card
stays small with many visits: the newest day with visits first (it follows
when a new day starts), ‹ › or the day list for the others (each with its
number of visits). Filters by detection and cat (and by device with more
than one); more than 12 visits on a day behind *Show more*. Tap a visit
to play it in the card, with the cat, weight, findings, grams left and the
pictures of the drum before and after; newer/older, download, and delete
(administrators only). A visit the device gave to no cat shows the cat the
camera matched as a guess, e.g. *Mia?* (in italics, not in the cat filter).

**Who was it?** Administrators can choose the cat below the video, for a
visit the device gave to no cat or to the wrong one. The visit then counts
for that cat in its sensors (today's counts only for a visit of today) and no
longer as unassigned; *Not assigned* takes it back. Your choice stays, also
if the device's verdict comes later. It is kept in Home Assistant: the
PETLIBRO app does not learn about it, and what you assign in the app does not
reach Home Assistant (nothing about it comes over MQTT).

**Delete videos without a visit** (administrators, below the visits): lists
the videos of the chosen device, or of all, in which nothing points to a
visit: no weight, less than 3 seconds on the scale, no pet, no urine or
stool. Nothing is deleted until you confirm; tap a video to check it, and
give it to a pet to keep it. Videos recorded by hand or cut off by a restart
are never listed. Videos from before 0.1.0b6 do not say how long the cat was
on the scale, so a short visit without a weight can be among them. The
counts of your pets do not change.

```yaml
type: custom:petlibro-mqtt-visits-card
device_id: <device ID>   # optional: only this device
title: Litter box         # optional
```

### Fountain card

<p>
  <img src="docs/images/fountain-card.png" alt="The fountain card in the light theme: pump state, water, battery and filter, pump and light switches, pump mode, light hours, low-water threshold, filter settings and the scale calibration" width="340">
  <img src="docs/images/fountain-card-dark.png" alt="The fountain card in the dark theme, on battery, with low water" width="340">
</p>

<sub>Screenshots with sample values.</sub>

*Add card* → *PETLIBRO fountain (MQTT)* → choose the fountain (with only
one it is already selected). On top the state (water flowing, pump off,
water container removed, offline) and *On battery* while the fountain is off
its dock, or *Too little water, pump off*; then when the radar last saw a
pet, the water, battery and filter; pump and light as switches (filled
while on); below the pump mode, the light hours with start and end, the
low-water threshold, the filter reminder light, the filter interval with
its reset in one row, and the scale calibration (usable while the container
is off the scale).

The water tile shows grams of water without the container, as the fountain
counts them, and turns into a warning with *low* or *too low* like the
fountain's light. Tap a tile or the state for the entity's details and
history.

**Water use** shows the last 7 or 30 days, divided into drunk and evaporated,
and at what time of day the cats drink. Tap a bar for its values. The days
come from Home Assistant's long-term statistics. Days from before 0.1.0b8 are
shown undivided, as *Other use*, and so is water lost while the fountain was
filled or cleaned.

| Option | Meaning |
|---|---|
| Device | Which fountain. Optional with only one. |
| Name | Shown instead of the device name. |
| Picture URL | A picture of your choice on top (16:9) instead of the blue band. |

```yaml
type: custom:petlibro-mqtt-fountain-card
device_id: <the fountain's device ID>   # optional with only one fountain
name: Fountain                          # optional
image: /local/fountain.jpg              # optional
```

## Pets

Pets bound to the device in the PETLIBRO app get their own devices under a
*Pets* entry (the list comes from the cloud, so the relay must have been on
once). Choose reference photos for each pet in the app: the device then
tries to recognise the cats itself and reports which one it was after a
visit. Do not rely on it alone: with one or two photos per cat it named the
cat in only 2 of the first 11 real visits. You can choose the cat for the
others in the visits card.

Per pet and device: *Last visit*, *Visits today* (from midnight, local
time), *Urinations today* and *Defecations today* (from the device's own
detections), *Last visit duration*, *Weight* (the scale during the visit),
*Left at last visit* (grams: the tare after minus before the visit;
experimental, the tare drifts by a few grams) and the number of reference
features. Over all devices: *Last visit*, *Visits today*, *Urinations
today* and *Defecations today*. Recorded videos are named after the cat
too.

Visits the device gives to no pet (the app shows them as *Pet activity*)
do not count for any cat. The Luma's *Unassigned visits today* counts them:
a cat on the scale for at least 5 seconds while the Luma was idle, with no
verdict from the device. If the camera matched a cat in such a visit, the
visits card shows it as a guess, e.g. *Mia?*, and you can choose the cat
there.

## Automation examples

Entity IDs as created in English; yours may differ (Settings → Entities).

Notify when the waste bin is full:

```yaml
triggers:
  - trigger: state
    entity_id: binary_sensor.luma_waste_bin_full
    to: "on"
actions:
  - action: notify.notify
    data:
      message: The Luma's waste bin is full.
```

Clean after the cat left, but not at night (the device's own automatic
cleaning does this too; use one or the other). It runs while you may be away,
see the warning at the top:

```yaml
triggers:
  - trigger: state
    entity_id: binary_sensor.luma_cat_inside
    to: "off"
    for: "00:05:00"
conditions:
  - condition: time
    after: "07:00:00"
    before: "22:00:00"
actions:
  - action: button.press
    target:
      entity_id: button.luma_clean
```

A start is refused (the automation's trace shows why) while
a cat is inside, the waste bin is out or another operation runs, so the
automation cannot start the drum in those cases.

Tell when the device stops reporting (offline for 30 minutes):

```yaml
triggers:
  - trigger: state
    entity_id: binary_sensor.luma_connectivity
    to: "off"
    for: "00:30:00"
actions:
  - action: notify.notify
    data:
      message: The Luma has not reported for 30 minutes.
```

## Privacy

- Everything stays in Home Assistant: the device's state in Home
  Assistant's storage, the videos in the recording folder you choose.
  Nothing is sent anywhere by the integration, except with the cloud relay
  on: then the device's own messages go to the PETLIBRO cloud, as they
  would without Home Assistant.
- The device's login (it is also its cloud login) is stored in the config
  entry, like other integrations' credentials.
- Diagnostics leave out the login, serial number, camera address and ID,
  Wi-Fi name, recording folder, pet names and any free text of the device
  state.
- The videos show what the camera in the drum sees. Who can watch them in
  Home Assistant: see [Recording visits](#recording-visits).

## Known limitations

- **Few real visits so far.** Recording, weight and the grams left worked in
  the first 11 visits of real cats, all in one Luma.
- **Urinations and defecations today can be too low.** They count what the
  device reports: of 5 visits that left 20 g or more, only 2 came with a
  finding. Why is still open.
- *Left at last visit* (grams) is experimental: the scale's tare drifts by a
  few grams. In real visits it was -4 to +8 g when little or nothing was
  left, and 20 to 34 g otherwise.
- The device names no cat for most visits, sometimes even when its camera
  matched the cat; the app lists them as *Pet
  activity*. Nothing about them comes over MQTT, so *Unassigned visits
  today* is the integration's own reckoning: a cat on the scale for at
  least 5 seconds while the Luma was idle, without the device's verdict.
- Tested with Luma firmware 1.0.21 and Home Assistant Container, not yet
  on Home Assistant OS.
- The Dockstream 2 Cordless was tested on one fountain on firmware 0.3.29
  and 0.3.62, with captures of the app and with the integration itself.
  The fountain sends no drink event and cannot tell cats apart. What
  the scale loses with nobody there counts as evaporated, the rest as drunk;
  a visit that takes at least 3 g is a drink. Up to 100 g taken out by hand
  counts as a drink. The amounts are estimates. On battery the fountain reports the scale
  only after the radar saw something. With the cloud relay on, change the fountain's light hours in
  the app: on every connect the cloud sends the app's light window to the
  fountain again.
- The network guide was checked on UniFi only. The other router recipes
  follow the vendors' documentation.

## Troubleshooting

See [Checking it](docs/network-setup.md#checking-it) and
[Common problems](docs/network-setup.md#common-problems) in the network guide.
Diagnostics (device page → *Download diagnostics*) leave out serial numbers,
logins, addresses and tokens.

## Removal and going back to the cloud

1. Settings → Devices & services → *PETLIBRO MQTT (local)*: delete each
   device entry and the *Pets* entry. Remove the cards from your dashboards.
2. Remove the device's two router rules (block of 8883, redirect of 1883)
   and power the device off and on: it connects to the PETLIBRO cloud
   directly again, and the app works as before.
3. On your broker, remove the device's login (and its ACL block).
4. Recorded videos stay in the recording folder (`/media/petlibro` by
   default); delete the folder if you do not want them.
5. Remove the integration in HACS and restart Home Assistant.

Nothing is changed on the device itself; its settings stay as they were.

## Quality

An internal self-assessment against Home Assistant's Integration Quality
Scale (not an official rating) is in
[docs/quality-scale.md](docs/quality-scale.md).

## How it works

The device talks MQTT 3.1.1 to its broker on topics
`dl/<model>/<serial>/device/<channel>/{post|sub}`. The integration listens
on your broker, keeps the state and sends commands like the cloud does. The
relay logs in to the PETLIBRO cloud as the device and forwards both
directions. Details: [architecture](docs/architecture.md),
[protocol](docs/protocol.md), [camera](docs/camera.md).

## Related projects

- **[petlibro-local](https://github.com/smcneece/petlibro-local)** by
  smcneece runs PETLIBRO feeders and fountains without the cloud: an app
  (add-on) or container with its own interface and scheduler that also
  brings the devices into Home Assistant. If you have a feeder or a
  fountain, that's the place to go. Its notes on the feeders' and fountains'
  MQTT protocol helped a lot in understanding the Luma, and what was found
  here about the Luma is shared there
  ([petlibro-local#20](https://github.com/smcneece/petlibro-local/issues/20)).
- **[PETLIBRO cloud integration](https://github.com/jjjonesjr33/petlibro)**
  by jjjonesjr33 talks to the PETLIBRO cloud and supports many models. It
  can run next to this integration, for example for the visit history per
  pet that only the cloud keeps.

## Contributing

New models need a capture of their MQTT traffic: `tools/local_capture.py`
records everything on your broker, `tools/sanitize_capture.py` removes
private data. Open an issue with the sanitized capture.

Development:

```
python3 -m venv .venv
.venv/bin/pip install pytest-homeassistant-custom-component PyTurboJPEG ruff amqtt
.venv/bin/pytest
.venv/bin/ruff check .
```

`tests/e2e/` runs each device end to end: Home Assistant's real MQTT
integration against a local broker (`amqtt`, skipped if it is missing), a
fake device that plays the captures and answers commands like the device,
and for the relay a fake cloud with TLS and a pinned key.

The dashboard cards are written in TypeScript in `frontend-src/` and built
into `custom_components/petlibro_mqtt/frontend/` (one readable file per
card, no runtime dependencies). The built files are committed, so HACS
installs need no build. After changing a card (Node.js 20 or later):

```
cd frontend-src
npm ci
npm run check   # type check
npm run build   # writes the cards into the integration
npm test        # the built cards in jsdom
```

Commit the built files with the source: CI rebuilds them and fails if they
differ.

Releasing: set the version in `manifest.json`, tag `vX.Y.Z` (or
`vX.Y.ZbN`) on `main` and publish a GitHub release. The `Release` workflow
builds `petlibro_mqtt.zip` from the tag (with the tag's version in its
manifest), checks that only the integration is in it and attaches it; HACS
installs from that zip. Betas are published as normal releases, not as
pre-releases, as long as there is no stable release: with only pre-releases
HACS would install the latest commit for users without "Show beta
versions". CI uploads a coverage report (statements and branches) as an
artifact and also runs the tests against the newest Home Assistant the test
package supports (not blocking); Dependabot keeps the GitHub actions and
the card build tools current.

| Path | Content |
|---|---|
| `custom_components/petlibro_mqtt/` | the integration (`protocol/` and `kalay/` have no Home Assistant imports); `frontend/` holds the built cards |
| `frontend-src/` | TypeScript source and tests of the dashboard cards |
| `docs/` | network setup, architecture, protocol, camera, cloud API notes, ideas |
| `docs/examples/` | one sanitized example per message type |
| `tests/` | pytest suite with sanitized captures in `tests/fixtures/`; `e2e/`: end-to-end tests over a real broker |
| `tools/` | capture and analysis helpers; `explainer/`: source and render script of the video |

## License

MIT, see [LICENSE](LICENSE). The camera client in
`custom_components/petlibro_mqtt/kalay/` is a Python port of parts of
[go2rtc](https://github.com/AlexxIT/go2rtc) and its fork
[tannerln7/go2rtc](https://github.com/tannerln7/go2rtc), both MIT
([notices](custom_components/petlibro_mqtt/kalay/LICENSE-go2rtc.txt)).

PETLIBRO is a trademark of its owner. This project is not affiliated with it.
