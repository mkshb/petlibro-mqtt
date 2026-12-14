# Petlibro cloud API: notes relevant to this integration

Source: the `jjjonesjr33/petlibro` integration, the Android app 1.9.80
(`libapp.so`, Dart AOT; decode strings as Latin-1), and API tests against a
test account (2026-12-13).

## Accounts

- Base `https://api.us.petlibro.com`. Login gives an HTTP token.
- **One session per account.** A second login invalidates the first.
- Devices can be shared with **up to 5 accounts**, so a second account is
  recommended for integrations.

## MQTT credentials

- App MQTT (`APP_<memberId>`, TLS 8883): the password is a signature the app
  computes locally (`_signPrefix`). It is not in any HTTP response, so it
  cannot be used.
- Device MQTT (username + password + clientId = serial): the device sends
  them in its CONNECT packet. With them the cloud ACL allows only the device's
  own topics. Impersonating the device from a second connection kicks off the
  real device. That is why the relay design has the device connect locally
  only.
- Hints that the cloud provisions device credentials: the app has
  `DeviceMqttConfig` (`data/model/user/device_mqtt_config.dart`),
  `deviceMqttHosts`/`deviceMqttsHosts`, `getDeviceMqttHostsCheckTls`, and
  pairing steps `add_device.app_send_mqtt_info` / `startSendMqttInfo`. Still to
  be checked whether an endpoint returns username/password for an existing
  device (`/member/app/config`, device list).

## Endpoints of interest

| Endpoint | Use |
|---|---|
| `/member/app/config` | MQTT hosts (`appMqttsHosts`, maybe `deviceMqttHosts`), TLS flag |
| `/device/device/list` | devices, names, product icon |
| `/device/device/getP2pInfo` | TUTK connection data (camera) |
| `/member/third/tutk/info` | TUTK account info |
| `/device/devicePetRelation/*`, pets list | pet names / IDs |

Settings and actions over HTTP (already implemented in `jjjonesjr33/petlibro`
PRs #320–#327) map one-to-one to the MQTT fields in `protocol.md`.
