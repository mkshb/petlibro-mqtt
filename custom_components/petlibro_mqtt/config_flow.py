"""Config flow: MQTT discovery, manual entry, or capture of the device login."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from pathlib import Path
import re
from typing import Any
import uuid

import voluptuous as vol

from homeassistant.components import mqtt
from homeassistant.components.network import async_get_source_ip
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.core import callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.helpers.service_info.mqtt import MqttServiceInfo

from .cloud_mqtt import CLOUD_HOST
from .const import (
    CONF_ADVANCED,
    CONF_CAMERA_HOST,
    CONF_CLOUD_HOST,
    CONF_CLOUD_KEY_PINS,
    CONF_CLOUD_RELAY,
    CONF_DEVICE_PASSWORD,
    CONF_DEVICE_USERNAME,
    CONF_ENTRY_TYPE,
    CONF_MODEL,
    CONF_RECORD_ALL,
    CONF_RECORD_VISITS,
    CONF_RECORDING,
    CONF_RECORDING_FOLDER,
    CONF_RECORDING_KEEP_DAYS,
    CONF_RECORDING_MAX_GB,
    CONF_SERIAL,
    DEFAULT_KEEP_DAYS,
    DOMAIN,
    ENTRY_TYPE_PETS,
    NETWORK_GUIDE_URL,
)
from .login_capture import CAPTURE_PORT, CapturedLogin, capture_login
from .models import MODELS
from .protocol import Direction, Topic
from .recordings import default_root

SERIAL_RE = re.compile(r"^[A-Za-z0-9]{8,40}$")
CONF_CAPTURE_PORT = "port"


class PetlibroMqttConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add one PETLIBRO device."""

    VERSION = 1

    _model: str
    _serial: str
    _capture_port: int = CAPTURE_PORT
    _capture_task: asyncio.Task[CapturedLogin] | None = None
    _login: CapturedLogin | None = None

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> PetlibroOptionsFlow:
        """Options: cloud relay."""
        return PetlibroOptionsFlow()

    @classmethod
    @callback
    def async_supports_options_flow(cls, config_entry: ConfigEntry) -> bool:
        """Only device entries have options."""
        return config_entry.data.get(CONF_ENTRY_TYPE) != ENTRY_TYPE_PETS

    async def async_step_integration_discovery(
        self, discovery_info: dict[str, Any]
    ) -> ConfigFlowResult:
        """A device knows pets: offer the Pets entry (one per instance)."""
        if discovery_info.get(CONF_ENTRY_TYPE) != ENTRY_TYPE_PETS:
            return self.async_abort(reason="invalid_discovery_info")
        await self.async_set_unique_id(ENTRY_TYPE_PETS)
        self._abort_if_unique_id_configured()
        return await self.async_step_pets()

    async def async_step_pets(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm the Pets entry."""
        if user_input is not None:
            title = (
                "Haustiere" if self.hass.config.language.startswith("de") else "Pets"
            )
            return self.async_create_entry(
                title=title, data={CONF_ENTRY_TYPE: ENTRY_TYPE_PETS}
            )
        self._set_confirm_only()
        return self.async_show_form(step_id="pets")

    async def async_step_mqtt(
        self, discovery_info: MqttServiceInfo
    ) -> ConfigFlowResult:
        """A device published its heartbeat or asked for the time.

        The time request (`ntp/post`) comes right after every connect. A
        Luma that gets no answer hangs up after 30 s and never sends a
        heartbeat, so without the cloud it is found only by that request.
        """
        topic = Topic.parse(discovery_info.topic)
        if topic is None or topic.direction is not Direction.DEVICE:
            return self.async_abort(reason="invalid_discovery_info")
        if topic.model not in MODELS:
            return self.async_abort(reason="not_supported")
        if not SERIAL_RE.match(topic.serial):
            return self.async_abort(reason="invalid_discovery_info")
        await self.async_set_unique_id(topic.serial)
        self._abort_if_unique_id_configured()
        self._model = topic.model
        self._serial = topic.serial
        self.context["title_placeholders"] = {"name": self._title()}
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm a discovered device."""
        if user_input is not None:
            return self._create_entry()
        self._set_confirm_only()
        return self.async_show_form(
            step_id="confirm",
            description_placeholders={
                "name": self._title(),
                "model": self._model,
                "serial": self._serial,
            },
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose: enter the device by hand, or capture its login first."""
        if not await mqtt.async_wait_for_mqtt_client(self.hass):
            return self.async_abort(reason="mqtt_not_available")
        return self.async_show_menu(
            step_id="user",
            menu_options=["manual", "capture"],
            description_placeholders={"guide_url": NETWORK_GUIDE_URL},
        )

    async def async_step_manual(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Enter model and serial number by hand."""
        errors: dict[str, str] = {}
        if user_input is not None:
            serial = user_input[CONF_SERIAL].strip().upper()
            if not SERIAL_RE.match(serial):
                errors[CONF_SERIAL] = "invalid_serial"
            else:
                await self.async_set_unique_id(serial)
                self._abort_if_unique_id_configured()
                self._model = user_input[CONF_MODEL]
                self._serial = serial
                return self._create_entry()
        schema = vol.Schema(
            {
                vol.Required(CONF_MODEL): SelectSelector(
                    SelectSelectorConfig(
                        options=[
                            SelectOptionDict(value=code, label=f"{model.name} ({code})")
                            for code, model in MODELS.items()
                        ]
                    )
                ),
                vol.Required(CONF_SERIAL): str,
            }
        )
        return self.async_show_form(
            step_id="manual",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            description_placeholders={"guide_url": NETWORK_GUIDE_URL},
            errors=errors,
        )

    async def async_step_capture(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Explain the capture and choose the port to listen on."""
        if user_input is not None:
            self._capture_port = int(user_input[CONF_CAPTURE_PORT])
            return await self.async_step_capture_wait()
        schema = vol.Schema(
            {
                vol.Required(CONF_CAPTURE_PORT, default=CAPTURE_PORT): vol.All(
                    vol.Coerce(int), vol.Range(min=1024, max=65535)
                )
            }
        )
        return self.async_show_form(
            step_id="capture",
            data_schema=schema,
            description_placeholders={
                "ip": await async_get_source_ip(self.hass),
                "guide_url": NETWORK_GUIDE_URL,
            },
        )

    async def async_step_capture_wait(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Listen until the device logs in (at most ten minutes)."""
        if self._capture_task is None:
            self._capture_task = self.hass.async_create_task(
                capture_login(
                    self._capture_port,
                    accept=lambda packet: bool(SERIAL_RE.match(packet.client_id)),
                ),
                f"{DOMAIN} login capture",
                # Not eager: the progress step must be shown before the task
                # can finish, or the port form's input reaches the next step.
                eager_start=False,
            )
        if not self._capture_task.done():
            return self.async_show_progress(
                step_id="capture_wait",
                progress_action="capture",
                progress_task=self._capture_task,
                description_placeholders={
                    "ip": await async_get_source_ip(self.hass),
                    "port": str(self._capture_port),
                },
            )
        task, self._capture_task = self._capture_task, None
        try:
            self._login = task.result()
        except TimeoutError:
            return self.async_show_progress_done(next_step_id="capture_timeout")
        except OSError:
            return self.async_show_progress_done(next_step_id="capture_port_error")
        return self.async_show_progress_done(next_step_id="capture_done")

    async def async_step_capture_timeout(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Nothing logged in."""
        return self.async_abort(reason="capture_timeout")

    async def async_step_capture_port_error(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The port could not be opened."""
        return self.async_abort(
            reason="capture_port_error",
            description_placeholders={"port": str(self._capture_port)},
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """The cloud refused the device login the relay uses."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the device's login again; save it in the options."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            user_input = _strip(user_input)
            if user_input.get(CONF_DEVICE_USERNAME) and user_input.get(
                CONF_DEVICE_PASSWORD
            ):
                return self.async_update_reload_and_abort(
                    entry, options={**entry.options, **user_input}
                )
            errors["base"] = "credentials_required"
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_DEVICE_USERNAME,
                        default=entry.options.get(CONF_DEVICE_USERNAME, ""),
                    ): str,
                    vol.Required(CONF_DEVICE_PASSWORD): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.PASSWORD)
                    ),
                }
            ),
            description_placeholders={"name": entry.title},
            errors=errors,
        )

    async def async_step_capture_done(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the login; save it with the device."""
        login = self._login
        assert login is not None
        if login.model is not None and login.model not in MODELS:
            return self.async_abort(
                reason="not_supported", description_placeholders={"model": login.model}
            )
        if user_input is not None:
            camera_host = _strip(user_input).get(CONF_CAMERA_HOST)
            return await self._async_save_login(login, camera_host or None)
        model = MODELS[login.model] if login.model else next(iter(MODELS.values()))
        if model.has_camera:
            # Suggested, not saved unless submitted: behind a masquerade or a
            # container's port forward the sender is not the device.
            schema = vol.Schema(
                {
                    vol.Optional(
                        CONF_CAMERA_HOST,
                        description={"suggested_value": login.address},
                    ): str
                }
            )
        else:
            self._set_confirm_only()
            schema = vol.Schema({})
        return self.async_show_form(
            step_id="capture_done",
            data_schema=schema,
            description_placeholders={
                "serial": login.serial,
                "model": login.model or "?",
                "username": login.username,
                "password": login.password,
            },
        )

    async def _async_save_login(
        self, login: CapturedLogin, camera_host: str | None = None
    ) -> ConfigFlowResult:
        credentials: dict[str, Any] = {
            CONF_DEVICE_USERNAME: login.username,
            CONF_DEVICE_PASSWORD: login.password,
        }
        if camera_host:
            credentials[CONF_CAMERA_HOST] = camera_host
        await self.async_set_unique_id(login.serial)
        if entry := self._async_current_entry_for_unique_id():
            return self.async_update_reload_and_abort(
                entry,
                options={**entry.options, **credentials},
                reason="login_saved",
            )
        if login.model is None:
            # The device did not subscribe in time; only the Luma exists yet.
            self._model = next(iter(MODELS))
        else:
            self._model = login.model
        self._serial = login.serial
        return self.async_create_entry(
            title=self._title(),
            data={CONF_MODEL: self._model, CONF_SERIAL: self._serial},
            options={CONF_CLOUD_RELAY: False, **credentials},
        )

    def _async_current_entry_for_unique_id(self) -> ConfigEntry | None:
        for entry in self._async_current_entries(include_ignore=False):
            if entry.unique_id == self.unique_id:
                return entry
        return None

    @callback
    def async_remove(self) -> None:
        """Stop listening when the flow is closed."""
        if self._capture_task is not None:
            self._capture_task.cancel()

    def _title(self) -> str:
        return f"{MODELS[self._model].default_name} {self._serial[-4:]}"

    def _create_entry(self) -> ConfigFlowResult:
        return self.async_create_entry(
            title=self._title(),
            data={CONF_MODEL: self._model, CONF_SERIAL: self._serial},
        )


def _writable(folder: str) -> bool:
    """True if the folder exists or can be made, and takes a file (executor).

    A network share that is not mounted, or one mounted read-only, fails
    here instead of at the first visit.
    """
    path = Path(folder)
    probe = path / f".petlibro_mqtt_write_test_{uuid.uuid4().hex}"
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe.write_bytes(b"")
        probe.unlink()
    except OSError:
        return False
    return True


class PetlibroOptionsFlow(OptionsFlowWithReload):
    """Cloud relay, device credentials, camera address, recording."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Edit the options. The entry reloads afterwards."""
        errors: dict[str, str] = {}
        if user_input is not None:
            user_input = _strip(user_input)
            folder = user_input.get(CONF_RECORDING, {}).get(CONF_RECORDING_FOLDER)
            if user_input.get(CONF_CLOUD_RELAY) and not (
                user_input.get(CONF_DEVICE_USERNAME)
                and user_input.get(CONF_DEVICE_PASSWORD)
            ):
                errors["base"] = "credentials_required"
            elif folder and not (
                folder.startswith("/") and self.hass.config.is_allowed_path(folder)
            ):
                errors["base"] = "folder_not_allowed"
            elif folder and not await self.hass.async_add_executor_job(
                _writable, folder
            ):
                errors["base"] = "folder_not_writable"
            else:
                return self.async_create_entry(data=user_input)
        fields: dict[Any, Any] = {
            vol.Required(CONF_CLOUD_RELAY, default=False): bool,
            vol.Optional(CONF_DEVICE_USERNAME): str,
            vol.Optional(CONF_DEVICE_PASSWORD): TextSelector(
                TextSelectorConfig(type=TextSelectorType.PASSWORD)
            ),
        }
        if MODELS[self.config_entry.data[CONF_MODEL]].has_camera:
            fields[vol.Optional(CONF_CAMERA_HOST)] = str
            fields[vol.Required(CONF_RECORDING)] = section(
                vol.Schema(
                    {
                        vol.Required(CONF_RECORD_VISITS, default=False): (
                            BooleanSelector()
                        ),
                        vol.Required(CONF_RECORD_ALL, default=False): (
                            BooleanSelector()
                        ),
                        vol.Optional(CONF_RECORDING_FOLDER): str,
                        vol.Required(
                            CONF_RECORDING_KEEP_DAYS, default=DEFAULT_KEEP_DAYS
                        ): NumberSelector(
                            NumberSelectorConfig(
                                min=1,
                                max=365,
                                step=1,
                                mode=NumberSelectorMode.BOX,
                                unit_of_measurement="d",
                            )
                        ),
                        vol.Required(CONF_RECORDING_MAX_GB, default=0): (
                            NumberSelector(
                                NumberSelectorConfig(
                                    min=0,
                                    max=10000,
                                    step=0.5,
                                    mode=NumberSelectorMode.BOX,
                                    unit_of_measurement="GB",
                                )
                            )
                        ),
                    }
                ),
                {"collapsed": False},
            )
        schema = vol.Schema(
            {
                **fields,
                vol.Required(CONF_ADVANCED): section(
                    vol.Schema(
                        {
                            vol.Optional(CONF_CLOUD_HOST): str,
                            vol.Optional(CONF_CLOUD_KEY_PINS): str,
                        }
                    ),
                    {"collapsed": True},
                ),
            }
        )
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                schema, user_input or self.config_entry.options
            ),
            description_placeholders={
                "default_host": CLOUD_HOST,
                "default_folder": str(default_root(self.hass)),
            },
            errors=errors,
        )


def _strip(user_input: dict[str, Any]) -> dict[str, Any]:
    """Trim text fields and drop empty ones."""
    result: dict[str, Any] = {}
    for key, value in user_input.items():
        if isinstance(value, dict):
            result[key] = _strip(value)
        elif isinstance(value, str):
            if value.strip():
                result[key] = value.strip()
        else:
            result[key] = value
    return result
