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

## Pets

- Pet devices exist in the Pets entry (see "Pets" in `architecture.md`). Fill last visit,
  visits today and weight once real visits have been captured: how does the
  Luma report which cat it was (`AI_DETECTION_EVENTS` with pets?), and is
  the cat's weight in `DEVICE_WEIGHT_EVENT`?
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
     `PET_PROFILE_SERVICE` locally.
- Does the cloud send `PET_PROFILE_SERVICE` after a power cycle? (Not on a
  reconnect, checked 2026-12-14.)
