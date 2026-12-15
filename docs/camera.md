# Camera (live view): findings

Status: live view and still pictures in Home Assistant, from the
integration's own Python client (stages 1 and 2, 2026-12-14). Audio: open.

## In the integration (stage 2: live view)

- `kalay/assembler.py` hands fragments on in AV order (a lost position is
  skipped once newer data is 8 positions ahead or nothing new came for
  500 ms) and assembles key frames and P-frames separately. A P-frame with a
  gap is dropped together with the following ones until the next key frame;
  a key frame with a gap is still used.
- `kalay/mpegts.py` wraps the access units into MPEG-TS (PAT/PMT before key
  frames, PTS from the camera's millisecond clock), no re-encoding.
- `kalay/stream.py` serves that on `http://127.0.0.1:<port>/<token>.ts`. The
  camera entity's `stream_source` points there, so Home Assistant's stream
  integration (HLS) or its go2rtc (WebRTC) reads it. The camera session
  starts with the first viewer and ends 10 s after the last one; a camera
  that stops sending is reconnected (1 s, doubling up to 30 s).
- The still picture reuses a key frame of a running live view.
- The scrambling runs with numpy (shipped with Home Assistant's stream
  integration): 42 µs per video packet instead of 1 ms in pure Python, below
  1 % of a core at the Luma's 200 packets per second. Without numpy the pure
  Python path is used.
- Tested against the Luma: 30 s, 700 frames at 25 fps, one key frame per
  second, 1920x1080, about 1.35 Mbit/s, no frame lost or skipped; over the
  local HTTP endpoint first bytes after 2.4 s.

## In the integration (stage 1: still picture)

`kalay/` is a Python port of the `petlibro://` transport below (crypto from
go2rtc's `pkg/tutk`, session logic from the fork's `pkg/petlibro`, both MIT;
notices in `kalay/LICENSE-go2rtc.txt`). No go2rtc, no extra program.

- `camera.py` adds a camera entity for models with a camera. Each picture is
  one short session: handshake, AV login, receive reset, IOCtrls up to
  IPCAM_START, receive reports every 100 ms, then the first complete key
  frame (SPS, PPS, IDR) and IPCAM_STOP. PyAV (shipped with Home Assistant)
  decodes it to JPEG. A picture is reused for 30 s.
- Needs the device's IP address (option "Device address (camera)") and the
  camera UID, which the device sends in `DEVICE_START_EVENT` at boot; the
  integration stores it.
- Tested against the Luma: key frame after 1.9 s, 114 KB, 1920x1080, clean
  picture. Tests: captured camera packets from the fork (crypto, envelopes)
  and a simulated camera on localhost (login, reset, out-of-order and lost
  fragments with a NACK and retransmission).

## Local live view (works)

The clean-room `petlibro://` source in the go2rtc fork
[`tannerln7/go2rtc`](https://github.com/tannerln7/go2rtc) (MIT, branch
`petlibro`, written for the PLAF203 camera feeder) also works with the Luma:

- `petlibro://<device IP>?uid=<20-character UID>&quality=hd`, UDP 32761, LAN
  only. No PETLIBRO account, no vendor SDK, no cloud call.
- The UID is the one the device sends in `DEVICE_START_EVENT.uuid`.
- Tested with release `v1.9.15-petlibro.1` (amd64) against Luma firmware
  1.0.21: handshake in about 2 s, H.264 High profile 1920x1080 at 25 fps,
  no lost packets over 12 s; the picture shows the drum entrance with the
  date/time overlay (night vision). The fork skips the DTLS step the app's SDK
  offers; the Luma does not require it either.
- It worked while the cloud relay was on and the app showed the device online.
  The integration's own client (above) uses the same LAN path.

The PETLIBRO cloud integration (`jjjonesjr33/petlibro`) already uses this fork
for the feeder: it downloads a pinned binary, runs it on 127.0.0.1 and gives
Home Assistant the RTSP URL.

## How the app does it

- Transport is **ThroughTek Kalay (TUTK)** P2P, not MQTT. The app (1.9.80)
  bundles `libIOTCAPIsT.so`, `libAVAPIsT.so`, `libNebulaAPIsT.so`,
  `libRDTAPIsT.so`, `libP2PTunnelAPIsT.so`, `libTUTKGlobalAPIsT.so` and
  `libtutk_media.so`.
- After boot the cloud sends `P2P_SERVICE {"p2pType":"TUTK"}`, and the device
  reports `tutkP2pRegion: REGION_US`.
- **TUTK UID**: the device sends it itself in `DEVICE_START_EVENT.uuid`
  (20 characters).
- The app gets connection data over HTTP: `/device/device/getP2pInfo`,
  `/member/third/tutk/info`. App strings: `TutkConfig{uid…}`, `authKey`,
  `sdkKey`, `tuTkPrivateKey`, `get_binding_server(udid:…)` (Nebula),
  `tutkLanSuccessfulSessions` (LAN sessions are a separate case).
- There is also a WebRTC/MQTT signalling path in the app
  (`/cloud-p2p-signalling/api/v1/signal/session`,
  `dl/member/<memberId>/p2p/signal/direct`, `flutter_webrtc`). The Luma uses
  TUTK.

## Without the cloud?

- The **app** live view needs the cloud (login, device list, `getP2pInfo`,
  online state). With the relay off it kept working until the app reported
  the device as disconnected (about 10 minutes), then it stopped (tested
  2026-12-14).
- The **integration's camera** makes no cloud call. It connects directly by
  IP (UDP 32761, Home Assistant to the device), with the UID from
  `DEVICE_START_EVENT`. The earlier open questions are answered by the working
  client:
  - no `authKey`, no Nebula binding server: the Luma accepts the LAN session
    without them;
  - no "camera open" command over MQTT before streaming;
  - no UDP broadcast: connecting by IP works across VLANs and from a pod
    network, as long as Home Assistant may reach UDP 32761 on the device.
- Tested with the relay off (2026-12-15, 30 minutes): still pictures and the
  live view kept working, also after the app had reported the device as
  disconnected (after 11 minutes; the app's live view stopped then). A new
  camera session 19 minutes after that started as usual (first segment after
  about 9 s).

## Next steps

1. Audio.
2. Recording visits: built (`recorder.py`, see `ideas.md`); to check with
   real visits.

The vendor SDK stays out: it is licensed, never commit or redistribute it.
