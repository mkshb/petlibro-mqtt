"""Constants for the PETLIBRO MQTT integration."""

from datetime import timedelta
from typing import Final

DOMAIN: Final = "petlibro_mqtt"
MANUFACTURER: Final = "PETLIBRO"

CONF_MODEL: Final = "model"
CONF_SERIAL: Final = "serial"

# The device sends a heartbeat every 90 s. Three missed heartbeats and a bit
# of slack mean it is offline.
OFFLINE_AFTER: Final = timedelta(seconds=300)
ONLINE_CHECK_INTERVAL: Final = timedelta(seconds=30)

STORAGE_VERSION: Final = 1
STORAGE_SAVE_DELAY: Final = 60  # seconds

# How long to wait for the device's answer to a command. The Luma answers
# within about 0.1 s.
COMMAND_TIMEOUT: Final = 10  # seconds
# Do not ask for the full state more often than this.
STATE_REQUEST_MIN_INTERVAL: Final = timedelta(seconds=30)

# Options: cloud relay. The device credentials are the ones the device uses
# for the cloud broker; the relay logs in with them as the device.
CONF_CLOUD_RELAY: Final = "cloud_relay"
CONF_DEVICE_USERNAME: Final = "device_username"
CONF_DEVICE_PASSWORD: Final = "device_password"
CONF_ADVANCED: Final = "advanced"
CONF_CLOUD_HOST: Final = "cloud_host"
CONF_CLOUD_KEY_PINS: Final = "cloud_key_pins"
# IP address of the device for its camera (the MQTT side never sees it).
CONF_CAMERA_HOST: Final = "camera_host"

# Channels the cloud sends to the device. device/ota/sub is left out on
# purpose: a firmware update could remove the plain-MQTT fallback on port 1883
# and end local operation.
DOWNLINK_CHANNELS: Final = ("service", "event", "ntp", "config", "system")
BLOCKED_DOWNLINK_CHANNELS: Final = ("ota",)
# Actions from the cloud (clean, empty, ...) older than this are dropped: the
# cloud delivers what it kept while the relay was off, possibly hours late.
# Settings still pass, so the device matches what the app shows.
STALE_ACTION_AGE: Final = timedelta(seconds=120)
# How far an action's send time may be ahead of Home Assistant's clock.
ACTION_CLOCK_SKEW: Final = timedelta(seconds=30)

NETWORK_GUIDE_URL: Final = (
    "https://github.com/mkshb/petlibro-mqtt/blob/main/docs/network-setup.md"
)
# A configured device that sends nothing for this long gets a repair issue
# pointing at the network setup. Short outages (Wi-Fi, restart) stay quiet.
SILENT_AFTER: Final = timedelta(minutes=15)

# The "Pets" config entry: one per Home Assistant instance, owns one device
# per pet. Device entries have CONF_MODEL/CONF_SERIAL instead.
CONF_ENTRY_TYPE: Final = "entry_type"
ENTRY_TYPE_PETS: Final = "pets"

# Options: recording visits (section "recording").
CONF_RECORDING: Final = "recording"
CONF_RECORD_VISITS: Final = "record_visits"
CONF_RECORD_ALL: Final = "record_all"
CONF_RECORDING_FOLDER: Final = "folder"
CONF_RECORDING_KEEP_DAYS: Final = "keep_days"
CONF_RECORDING_MAX_GB: Final = "max_gb"
DEFAULT_KEEP_DAYS: Final = 30
# Below the first media folder of Home Assistant when no folder is set.
DEFAULT_RECORDING_SUBFOLDER: Final = "petlibro"
