# Integration Quality Scale: self-assessment

**Internal self-assessment, not an official Home Assistant rating.** Custom
integrations are not rated by Home Assistant. This page checks the
integration against the rules of the Integration Quality Scale as the
maintainers understand them (rule names as in Home Assistant's developer
documentation), so gaps are visible.

Legend: ✅ met · 🟡 partly met · ❌ not met · ➖ not applicable

## Bronze

| Rule | | Notes |
|---|---|---|
| action-setup | ➖ | No service actions. |
| appropriate-polling | ✅ | Local push over MQTT; no polling (a state request after start, reconnect and when the device returns). |
| brands | 🟡 | Own icon in `brand/`; not in the `home-assistant/brands` repository (HACS check `brands` is skipped). |
| common-modules | ✅ | `coordinator.py`, `entity.py`, `descriptions.py`. |
| config-flow | ✅ | MQTT discovery, manual entry, login capture; options flow. |
| config-flow-test-coverage | ✅ | 92 % of `config_flow.py` (tests/test_config_flow.py, tests/test_login_capture.py). |
| dependency-transparency | ✅ | No own requirements; PyAV, NumPy, PyTurboJPEG come with the `stream` and `camera` integrations (manifest dependency `stream`). |
| docs-actions | ➖ | No service actions. |
| docs-high-level-description | ✅ | README. |
| docs-installation-instructions | ✅ | README, network guide, video. |
| docs-removal-instructions | ✅ | README "Removal and going back to the cloud". |
| entity-event-setup | ✅ | Coordinator listeners set up in `async_added_to_hass`, removed on unload. |
| entity-unique-id | ✅ | Serial number (devices) and pet ID (pets) based. |
| has-entity-name | ✅ | |
| runtime-data | ✅ | `entry.runtime_data` (`PetlibroConfigEntry`). |
| test-before-configure | 🟡 | Discovery and login capture see the device; manual entry does not test the connection (the device may be offline on purpose). |
| test-before-setup | 🟡 | Setup needs the MQTT integration (dependency); the device itself may be offline, entities then show unavailable. |
| unique-config-entry | ✅ | Unique ID = serial number; one Pets entry. |

## Silver

| Rule | | Notes |
|---|---|---|
| action-exceptions | ✅ | Commands raise translated `HomeAssistantError`s (no reply, refused, start checks, broker down). |
| config-entry-unloading | ✅ | Coordinator, relay, camera session and recorder stop on unload (tested). |
| docs-configuration-parameters | ✅ | README "Options". |
| docs-installation-parameters | ✅ | README "Setup". |
| entity-unavailable | ✅ | Unavailable while the device is offline or the broker is down; values that stay true offline are kept (`available_offline`). |
| integration-owner | ✅ | `codeowners` in the manifest. |
| log-when-unavailable | ✅ | Info log when the device goes offline and when the broker connection drops; debug when it is back. |
| parallel-updates | ✅ | Set per platform (`0` for read-only platforms and buttons, `1` for settings). |
| reauthentication-flow | ❌ | A refused cloud login raises a repair issue; new device credentials are entered in the options, not in a reauth flow. |
| test-coverage | ✅ | Over 90 % statement coverage (see CI artifact). |

## Gold

| Rule | | Notes |
|---|---|---|
| devices | ✅ | One device per litter box, one per pet. |
| diagnostics | ✅ | Allowlist-based redaction. |
| discovery | ✅ | MQTT discovery from the device's heartbeat. |
| discovery-update-info | ➖ | Devices are found by serial number; there is no address to update. |
| docs-data-update | ✅ | Architecture doc: push, state requests, QoS. |
| docs-examples | 🟡 | Dashboard card examples; few automation examples. |
| docs-known-limitations | ✅ | README "Known limitations". |
| docs-supported-devices | ✅ | Luma (PLLB001). |
| docs-supported-functions | ✅ | README "Features". |
| docs-troubleshooting | ✅ | README and network guide "Common problems". |
| docs-use-cases | 🟡 | Implicit in the README. |
| dynamic-devices | ✅ | Pets appear and disappear with the device's pet list. |
| entity-category | ✅ | Settings are `config`, diagnostics `diagnostic`. |
| entity-device-class | ✅ | Where one fits (timestamp, weight, duration, signal strength, enum). |
| entity-disabled-by-default | ❌ | All entities are enabled by default. |
| entity-translations | ✅ | English and German. |
| exception-translations | ✅ | All raised errors are translated. |
| icon-translations | ❌ | No `icons.json`; default icons per device class. |
| reconfiguration-flow | ❌ | The options flow covers camera address, relay and recording; serial and model cannot change. |
| repair-issues | ✅ | Silent device, relay login, certificate, session conflict, recording storage. |
| stale-devices | ✅ | Pets no device knows are removed; devices can be removed by the user. |

## Platinum

| Rule | | Notes |
|---|---|---|
| async-dependency | 🟡 | The cloud relay uses paho in its own thread (Home Assistant's MQTT integration does the same); the camera client is asyncio. |
| inject-websession | ➖ | No HTTP client. |
| strict-typing | ❌ | Fully annotated in most modules, but no mypy run in CI yet. |

## Open measures

1. Reauthentication flow for a refused cloud login.
2. `icons.json` for the entities without a device class.
3. Disable rarely needed diagnostic entities by default (only affects new
   installations; existing entities keep their state).
4. Strict typing with mypy, module by module, starting with `protocol/`.
5. Automation examples in the README.
