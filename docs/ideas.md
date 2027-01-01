# Ideas and open points

A loose collection of ideas and open points for the integration. Not a plan:
items move into `architecture.md` (phases) once they are decided.

## Help with the network setup

Done (2026-12-14):

- Guide `network-setup.md`: goal, why DNS alone is not enough, recipes for
  UniFi, OpenWrt, OPNsense/pfSense, MikroTik, iptables, FRITZ!Box limits,
  device login, checks, common problems.
- The manual setup step links to the guide.
- Repair issue when a configured device sends nothing for 15 minutes.
- Repair issue when the cloud keeps dropping the relay (another connection
  uses the serial: 8883 open or another bridge).
- Diagnostics: last message per channel, broker host and port.

Open:

- **Device login on the broker** (after publishing; needs a Home Assistant OS
  test instance). Today the user adds the device's login to the Mosquitto
  add-on by hand (`logins:`, see `network-setup.md`). The integration could do
  it through the Supervisor API, like Z-Wave JS and Matter manage their
  add-ons (`AddonManager`):
  - only with a Supervisor and when Home Assistant's broker is the Mosquitto
    add-on;
  - only with credentials the integration already has (cloud relay options,
    filled by the login capture);
  - as a repair issue the user confirms; adds that one login, leaves the
    others alone, restarts the add-on (all MQTT clients reconnect).
  Not relevant for setups without a Supervisor (container installs, own
  broker): there the login and ACL are added to the broker's own config.
- **Device login from the cloud API** instead of capturing it (phase 4,
  `DeviceMqttConfig` in the app). Capturing in the integration is done
  (2026-12-14, config flow "Capture the device's login").
- **Router recipes** other than UniFi are untested; collect user feedback.

## Cloud relay

- **Without the cloud** (tested 2026-12-14, see `protocol.md`): clock and
  sleep mode keep working; without an answer to `NTP` the device reconnects
  every 30 s, so the integration now answers it. Open:
  - clean schedules (`cleanPlan`) without the cloud: not tested yet;
  - a device with no internet at all (also no TUTK, HTTPS, NTP servers);
  - whether unanswered `SERVER_CONFIG_GET` or missing acknowledgements of
    events matter over days.
- **Allow firmware updates.** An option that relays `device/ota/sub` for a
  while, for a wanted update.
- **Device credentials from the cloud API** (phase 4) instead of entering them
  by hand.

## Camera

- Done: still pictures and live view from the integration's own Python
  client (see `camera.md`).
- Done: behaviour without the cloud (2026-12-15, see `camera.md`).
- Open: audio (AAC on channel 3), several viewers at once (app and HA), long
  viewing sessions, finding the device's IP without an option (device
  tracker by MAC, LAN search by UID).

## Recording visits

PETLIBRO sells an "AI video plan" that keeps a video of every visit in the
cloud for 7 or 30 days. The integration has the live view locally, so it can
do the same without the cloud. Decided 2026-12-15: in the integration (not
an automation), already in the beta. Built 2026-12-15 (0.1.0b2), tested on
a clip from the button; real visits still to come.

- **Recording**: starts when a cat is inside, ends a few seconds after it
  left. Lead-in: "cat nearby" (proximity) opens the camera session, the last
  10 seconds are kept in memory (about 2 MB); without it the first 2 to 9
  seconds of a visit would be missing (session start). No session that
  stays open all the time.
- **Per visit**: an MP4 (remuxed from the live view, no re-encoding), a
  thumbnail from a key frame, a JSON file with start, duration, weight and
  detections.
- **Storage**: a folder option, default `/media/petlibro`. External storage
  comes from Home Assistant itself (Settings → System → Storage → network
  storage, mounted under `/media/<name>`). Keep 7 or 30 days or a chosen
  number, optionally at most so many GB; cleaned up daily and at start.
- **In Home Assistant**: media browser (device, day, visit), a sensor for the
  last recording, a "Visits" card: thumbnails, time, cat, weight, filter by
  day and cat, plays in the card. The Luma card links to the last visit.
- **To check with the cats** (they arrive about 2026-12-29): how early "cat
  nearby" and "cat inside" come compared with entering; whether the device
  copes with many short camera sessions (people walking past); whether the
  app's live view works while Home Assistant records; whether the weight in
  `DEVICE_WEIGHT_EVENT` is the cat's (grams?) so the card can show it; which
  field names the cat (found with the stuffed toy: `PET_POTTY_EVENT.petId`,
  see `protocol.md`; the recorder takes it, also after the clip ended); how
  the device records its own cloud videos (MQTT capture with the video plan
  on).
- **Test with a stuffed toy** (2026-12-15): "cat nearby" came 2 s before
  "cat inside"; the video started 1.3 s before and shows the toy being put
  in, ends 10 s after the drum was empty (28.6 s in all).
- Later: the Luma card links to the last visit; audio.

## Analysing what the cat left

PETLIBRO's subscription analyses the waste in the cloud (findings in the
app: soft, watery or bloody stool, blood in urine, worms, vomiting).

1. **Built (2026-12-15)**: urinations and defecations per pet and day from
   the device's own detections; grams left per visit from the tare
   difference; a picture of the drum after the visit (and before it with
   at least 2 s lead-in) with every video. With real cats the tare
   difference is usable (-4 to +8 g without, 20 to 34 g with something
   left), but the device reported a finding in only 2 of 5 such visits. To
   find out: does it send none, or does it come after we stop looking?
2. **Optional AI** through Home Assistant's AI Task: the "after" picture,
   cropped to the drum, to a model of the user's choice (local, e.g.
   Ollama, or a cloud service) with a fixed schema (stool yes/no, count,
   consistency, colour, urine clump size, anomalies). Result in the clip's
   JSON, the card and pet sensors; an event on anomalies. Not a diagnosis;
   night vision is black and white, so no colour at night.
3. **Trends per pet**: frequency, amounts and findings against the cat's
   own normal; a statistics card.

## Pets

- Pet devices exist in the Pets entry (see "Pets" in `architecture.md`).
  Done (2026-12-15): last visit, visits today, last visit duration and
  weight from `PET_POTTY_EVENT` and the AI's `obsWeight` during the visit.
  With real cats `PET_POTTY_EVENT` came in only 2 of 11 visits. To check:
  do more reference photos help? `petWeightMean` (the
  device's learned weight) once it is filled; an event entity per visit for
  automations; a statistics card.
- **Recognition without the cloud?** The device computes embeddings and
  matching scores itself (see "Cat visits" in `protocol.md`); the cloud only
  supplies the reference embeddings. To check once the cats are there:
  1. With reference photos chosen in the app: which event names the cat
     (a pet id in `AI_DETECTION_EVENTS` or elsewhere)? If the device names it,
     visits per cat need no cloud.
  2. Relay off afterwards: does the device still recognise them (it keeps
     the last `PET_PROFILE_SERVICE`?)
  3. If so: the integration could keep reference embeddings itself (from
     `AI_DETECTION_EVENTS`, chosen in Home Assistant) and send
     `PET_PROFILE_SERVICE` locally. Feasible: the cloud only echoes the
     device's own embedding (2026-12-15, see `protocol.md`). Idea: keep the
     embedding with each recorded visit; "this is Einstein" in the visits
     card sends it. Open: does the device keep profiles across a power
     cycle; cloud and integration both sending profiles while the relay is
     on; pet IDs for pets the cloud does not know.
- Does the cloud send `PET_PROFILE_SERVICE` after a power cycle? (Not on a
  reconnect, checked 2026-12-14.)
