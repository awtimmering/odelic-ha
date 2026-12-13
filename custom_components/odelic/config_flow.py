"""Config flow and options flow for the Odelic BLE Mesh integration."""

from __future__ import annotations

import secrets
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback

from .const import (
    CONF_ADAPTER,
    CONF_CENTRAL_ADDRESS,
    CONF_CLIENT_ID,
    CONF_CREATE_GROUPS,
    CONF_CREATE_INDIVIDUAL_LIGHTS,
    CONF_HOME_ID,
    CONF_PASSWORD,
    CONF_POLL_INTERVAL,
    CONF_TRANSPORT,
    DEFAULT_ADAPTER,
    DEFAULT_CREATE_GROUPS,
    DEFAULT_CREATE_INDIVIDUAL_LIGHTS,
    DEFAULT_POLL_INTERVAL,
    DEFAULT_TRANSPORT,
    DOMAIN,
    TRANSPORT_BLUEZ,
    TRANSPORT_CENTRAL,
)


def validate_user_input(user_input: dict[str, Any]) -> dict[str, str]:
    """Validate Odelic config flow input and return field -> error key mapping."""
    errors: dict[str, str] = {}

    home_id = user_input.get(CONF_HOME_ID)
    if not isinstance(home_id, int) or isinstance(home_id, bool) or not (0 <= home_id <= 999999):
        errors[CONF_HOME_ID] = "invalid_home_id"

    password = str(user_input.get(CONF_PASSWORD, ""))
    if len(password) != 4 or not password.isascii():
        errors[CONF_PASSWORD] = "invalid_password"

    transport = user_input.get(CONF_TRANSPORT, DEFAULT_TRANSPORT)
    central_addr = str(user_input.get(CONF_CENTRAL_ADDRESS, "")).strip()
    if transport == TRANSPORT_CENTRAL and not central_addr:
        errors[CONF_CENTRAL_ADDRESS] = "central_address_required"

    return errors


class OdelicConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Odelic BLE Mesh."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Handle the initial configuration step."""
        errors: dict[str, str] = {}

        if user_input is not None:
            errors = validate_user_input(user_input)
            if not errors:
                home_id = int(user_input[CONF_HOME_ID])
                await self.async_set_unique_id(f"odelic_{home_id}")
                self._abort_if_unique_id_configured()

                data = {
                    CONF_HOME_ID: home_id,
                    CONF_PASSWORD: str(user_input[CONF_PASSWORD]),
                    CONF_ADAPTER: str(user_input.get(CONF_ADAPTER, DEFAULT_ADAPTER)).strip()
                    or DEFAULT_ADAPTER,
                    CONF_TRANSPORT: str(user_input.get(CONF_TRANSPORT, DEFAULT_TRANSPORT)),
                    CONF_CENTRAL_ADDRESS: str(user_input.get(CONF_CENTRAL_ADDRESS, "")).strip(),
                    CONF_CLIENT_ID: secrets.token_bytes(6).hex(),
                }
                options = {
                    CONF_POLL_INTERVAL: int(
                        user_input.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL)
                    ),
                    CONF_CREATE_GROUPS: DEFAULT_CREATE_GROUPS,
                    CONF_CREATE_INDIVIDUAL_LIGHTS: DEFAULT_CREATE_INDIVIDUAL_LIGHTS,
                }
                return self.async_create_entry(
                    title=f"Odelic Mesh ({home_id})",
                    data=data,
                    options=options,
                )

        defaults = user_input or {}
        home_id_field = (
            vol.Required(CONF_HOME_ID, default=defaults[CONF_HOME_ID])
            if CONF_HOME_ID in defaults
            else vol.Required(CONF_HOME_ID)
        )
        schema = vol.Schema(
            {
                home_id_field: vol.All(vol.Coerce(int), vol.Range(min=0, max=999999)),
                vol.Required(CONF_PASSWORD, default=defaults.get(CONF_PASSWORD, "")): str,
                vol.Optional(
                    CONF_ADAPTER, default=defaults.get(CONF_ADAPTER, DEFAULT_ADAPTER)
                ): str,
                vol.Optional(
                    CONF_TRANSPORT, default=defaults.get(CONF_TRANSPORT, DEFAULT_TRANSPORT)
                ): vol.In(
                    {
                        TRANSPORT_BLUEZ: "BlueZ Peripheral (Linux / Raspberry Pi)",
                        TRANSPORT_CENTRAL: "Bleak Central (Connectable Light / Dongle)",
                    }
                ),
                vol.Optional(
                    CONF_CENTRAL_ADDRESS, default=defaults.get(CONF_CENTRAL_ADDRESS, "")
                ): str,
                vol.Optional(
                    CONF_POLL_INTERVAL,
                    default=defaults.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL),
                ): vol.All(vol.Coerce(int), vol.Range(min=5, max=300)),
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OdelicOptionsFlow:
        """Return the options flow handler."""
        return OdelicOptionsFlow()


class OdelicOptionsFlow(OptionsFlow):
    """Handle options for an existing Odelic BLE Mesh config entry."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Manage Odelic options."""
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        opts = self.config_entry.options
        data = self.config_entry.data
        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_ADAPTER,
                    default=opts.get(CONF_ADAPTER, data.get(CONF_ADAPTER, DEFAULT_ADAPTER)),
                ): str,
                vol.Optional(
                    CONF_POLL_INTERVAL,
                    default=opts.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL),
                ): vol.All(vol.Coerce(int), vol.Range(min=5, max=300)),
                vol.Optional(
                    CONF_CREATE_GROUPS,
                    default=opts.get(CONF_CREATE_GROUPS, DEFAULT_CREATE_GROUPS),
                ): bool,
                vol.Optional(
                    CONF_CREATE_INDIVIDUAL_LIGHTS,
                    default=opts.get(
                        CONF_CREATE_INDIVIDUAL_LIGHTS, DEFAULT_CREATE_INDIVIDUAL_LIGHTS
                    ),
                ): bool,
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
