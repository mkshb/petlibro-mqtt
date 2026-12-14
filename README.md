# PETLIBRO MQTT (local) for Home Assistant

Unofficial. Not affiliated with or endorsed by PETLIBRO.

A Home Assistant integration for PETLIBRO devices that works over **your own
MQTT broker** instead of the PETLIBRO cloud. State changes arrive within about
a second, commands work without the cloud, and the camera picture comes
straight from the device on your network. If you like, a built-in relay keeps
the PETLIBRO app working at the same time.

Supported device: **PETLIBRO Luma smart litter box (PLLB001)**. Other models
use the same protocol and can be added (see [Contributing](#contributing)).

## Features

- **State**: activity (idle, cleaning, emptying, …), cat inside / nearby,
  door, waste bin full or missing, low litter, faults, last cleaning, filter
  replacement, Wi-Fi signal.
- **Commands**: clean, level litter, empty all litter, cancel the current
  operation.
- **Settings**: automatic cleaning and its delay, cleaning mode, sleep mode
  and its hours, odor control (mode, fan speed, schedule, timed shut-off),
  indicator lights, sound and volume, child lock, camera settings, pet
  recognition sensitivity.
- **Camera**: live view and still pictures straight from the device (no
  account, no vendor library, no extra program).
- **Pets**: pets bound to the device in the app become their own devices.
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

**Manually**: copy `custom_components/petlibro_mqtt` into the
`custom_components` folder of your configuration and restart.

## Setup

1. Set up the router rules ([network setup guide](docs/network-setup.md)).
2. Get the device's MQTT login: Settings → Devices & services → Add
   integration → *PETLIBRO MQTT (local)* → **Capture the device's login**.
   Home Assistant listens for a moment; point the redirect at it, the device
   logs in, and the dialog shows user name and password.
3. Add that login to your broker (Mosquitto add-on: *Configuration* →
   *Logins*) and point the redirect back at the broker.
4. The device shows up as discovered within about 90 seconds. Alternatively
   add it by model and serial number.

### Options

Settings → Devices & services → PETLIBRO MQTT → the device → *Configure*:

| Option | Meaning |
|---|---|
| Relay to the PETLIBRO cloud | Keeps the app working. Needs the device login. Off: the app shows the device as offline. |
| Device user name / password | The device's MQTT login (filled in by the capture). |
| Device address (camera) | The device's IP address, for the camera. |
| Advanced | Cloud host and certificate key pins; leave empty. |

## With or without the cloud

- **Relay on**: Home Assistant and the app both work. App commands are passed
  on; firmware updates are not (they could end local operation). App actions
  that arrive late because the relay was off are dropped.
- **Relay off**: everything in Home Assistant keeps working, including the
  clock, sleep mode and the camera in Home Assistant. The app shows the device
  as offline, its camera view stops, and the pet list is not updated.

## Camera

Set the device's IP address in the options. The camera works once the
device has restarted after installing the integration (it reports its camera
ID only when it starts). The live view runs only while someone watches it.

## Pets

Pets bound to the device in the PETLIBRO app get their own devices under a
*Pets* entry (the list comes from the cloud, so the relay must have been on
once). Visit and weight sensors per pet are placeholders for now; recognition
results are being worked on (see [docs/ideas.md](docs/ideas.md)).

## Troubleshooting

See [Checking it](docs/network-setup.md#checking-it) and
[Common problems](docs/network-setup.md#common-problems) in the network guide.
Diagnostics (device page → *Download diagnostics*) leave out serial numbers,
logins, addresses and tokens.

## How it works

The device talks MQTT 3.1.1 to its broker on topics
`dl/<model>/<serial>/device/<channel>/{post|sub}`. The integration listens
on your broker, keeps the state and sends commands like the cloud does. The
relay logs in to the PETLIBRO cloud as the device and forwards both
directions. Details: [architecture](docs/architecture.md),
[protocol](docs/protocol.md), [camera](docs/camera.md).

## Contributing

New models need a capture of their MQTT traffic: `tools/local_capture.py`
records everything on your broker, `tools/sanitize_capture.py` removes
private data. Open an issue with the sanitized capture.

Development:

```
python3 -m venv .venv
.venv/bin/pip install pytest-homeassistant-custom-component PyTurboJPEG ruff
.venv/bin/pytest
.venv/bin/ruff check .
```

| Path | Content |
|---|---|
| `custom_components/petlibro_mqtt/` | the integration (`protocol/` and `kalay/` have no Home Assistant imports) |
| `docs/` | network setup, architecture, protocol, camera, cloud API notes, ideas |
| `docs/examples/` | one sanitized example per message type |
| `tests/` | pytest suite with sanitized captures in `tests/fixtures/` |
| `tools/` | capture and analysis helpers |

## License

MIT, see [LICENSE](LICENSE). The camera client in
`custom_components/petlibro_mqtt/kalay/` is a Python port of parts of
[go2rtc](https://github.com/AlexxIT/go2rtc) and its fork
[tannerln7/go2rtc](https://github.com/tannerln7/go2rtc), both MIT
([notices](custom_components/petlibro_mqtt/kalay/LICENSE-go2rtc.txt)).

PETLIBRO is a trademark of its owner. This project is not affiliated with it.
