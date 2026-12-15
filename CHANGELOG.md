# Changelog

## 0.1.0b1 (beta)

First public beta. Device: PETLIBRO Luma smart litter box (PLLB001). See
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
