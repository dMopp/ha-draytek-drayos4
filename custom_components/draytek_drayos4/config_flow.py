"""Config flow: host, HTTPS and web login; DHCP discovery, reauth and reconfigure.

The unique ID is the modem's LAN MAC from the dashboard, so the same modem
cannot be added twice under an IP address and a host name, and discovery finds
the entry when the modem moves to another address. A firmware without the
dashboard falls back to the host.
"""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

from homeassistant.config_entries import (
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
)
from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_SSL,
    CONF_USERNAME,
    CONF_VERIFY_SSL,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import format_mac
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from homeassistant.util.network import is_ip_address
import voluptuous as vol

from . import (
    async_create_client,
    async_remove_ignored,
    entry_title,
    is_mac,
    modem_mac,
    normalize_host,
)
from .api import CannotConnect, InvalidAuth
from .const import (
    DEFAULT_HOST,
    DEFAULT_SSL,
    DEFAULT_USERNAME,
    DEFAULT_VERIFY_SSL,
    DOMAIN,
)
from .coordinator import VigorConfigEntry

_LOGGER = logging.getLogger(__name__)

_PASSWORD_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


def _https_schema(defaults: Mapping[str, Any]) -> dict[vol.Marker, Any]:
    return {
        vol.Required(CONF_SSL, default=defaults.get(CONF_SSL, DEFAULT_SSL)): bool,
        vol.Required(
            CONF_VERIFY_SSL, default=defaults.get(CONF_VERIFY_SSL, DEFAULT_VERIFY_SSL)
        ): bool,
    }


def _connection_schema(defaults: Mapping[str, Any]) -> dict[vol.Marker, Any]:
    return {
        vol.Required(CONF_HOST, default=defaults.get(CONF_HOST, DEFAULT_HOST)): str,
        **_https_schema(defaults),
    }


def _login_schema(defaults: Mapping[str, Any]) -> dict[vol.Marker, Any]:
    return {
        vol.Required(
            CONF_USERNAME, default=defaults.get(CONF_USERNAME, DEFAULT_USERNAME)
        ): str,
        vol.Required(CONF_PASSWORD): _PASSWORD_SELECTOR,
    }


async def _async_follows_new_address(
    hass: HomeAssistant, entry: VigorConfigEntry, host: str
) -> bool:
    """Whether discovery may move the entry to host.

    Only an entry set up with an IP address follows; a host name keeps
    resolving on its own and stays as the user entered it. While anything
    answers at the old address, even with an error or a rejected login, the
    modem has not moved: another address for its MAC is a second interface or
    a forged DHCP packet, and following it would send the login there.
    """
    current = entry.data.get(CONF_HOST)
    if not (isinstance(current, str) and current != host and is_ip_address(current)):
        return False
    if entry.state is ConfigEntryState.LOADED:
        # The coordinator's client waits for a running poll.
        return not await entry.runtime_data.client.async_answers()
    client = await async_create_client(hass, entry.data, auto_cleanup=False)
    try:
        return not await client.async_answers()
    finally:
        await client.async_close()


class VigorConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    _host: str

    async def _validate(
        self, data: Mapping[str, Any]
    ) -> tuple[dict[str, str], str | None]:
        """Log in and read the status; return the form errors and the modem's MAC.

        The MAC is None when the firmware has no dashboard.
        """
        client = await async_create_client(self.hass, data, auto_cleanup=False)
        try:
            _dsl, system = await client.async_get_status()
        except InvalidAuth:
            return {"base": "invalid_auth"}, None
        except CannotConnect as err:
            _LOGGER.debug("Cannot connect: %s", err)
            return {"base": "cannot_connect"}, None
        except Exception:
            _LOGGER.exception("Unexpected error while validating the modem")
            return {"base": "unknown"}, None
        finally:
            await client.async_close()
        return {}, modem_mac(system)

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            host = normalize_host(user_input[CONF_HOST])
            user_input = {**user_input, CONF_HOST: host}
            self._async_abort_entries_match({CONF_HOST: host})
            errors, mac = await self._validate(user_input)
            if not errors:
                await self.async_set_unique_id(mac or host, raise_on_progress=False)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title=entry_title(host), data=user_input)

        defaults = user_input or {}
        schema = vol.Schema({**_connection_schema(defaults), **_login_schema(defaults)})
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_dhcp(
        self, discovery_info: DhcpServiceInfo
    ) -> ConfigFlowResult:
        """A device with a DrayTek MAC prefix, or a configured modem at a new address."""
        host = discovery_info.ip
        mac = format_mac(discovery_info.macaddress)
        await self.async_set_unique_id(mac)
        entry = self.hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, mac)
        if entry is not None and await _async_follows_new_address(
            self.hass, entry, host
        ):
            if entry.title == entry_title(entry.data[CONF_HOST]):
                self.hass.config_entries.async_update_entry(
                    entry, title=entry_title(host)
                )
            self._abort_if_unique_id_configured(updates={CONF_HOST: host})
        self._abort_if_unique_id_configured()
        # Entries keyed by host (no dashboard at setup) only match by address.
        self._async_abort_entries_match({CONF_HOST: host})
        self._host = host
        self.context["title_placeholders"] = {"host": host}
        return await self.async_step_discovery_confirm()

    async def async_step_discovery_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the login of a discovered modem; the address comes from discovery."""
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {CONF_HOST: self._host, **user_input}
            errors, mac = await self._validate(data)
            if not errors:
                # Manual setup and the device registry use the dashboard's MAC.
                if mac is not None and mac != self.unique_id:
                    await self.async_set_unique_id(mac, raise_on_progress=False)
                # An old entry may have taken the MAC while the form was open.
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title=entry_title(self._host), data=data)

        defaults = user_input or {}
        schema = vol.Schema({**_https_schema(defaults), **_login_schema(defaults)})
        return self.async_show_form(
            step_id="discovery_confirm",
            data_schema=schema,
            errors=errors,
            description_placeholders={"host": self._host},
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {**entry.data, **user_input}
            errors, _mac = await self._validate(data)
            if not errors:
                return self.async_update_reload_and_abort(entry, data=data)
        schema = vol.Schema(
            {
                vol.Required(CONF_USERNAME, default=entry.data[CONF_USERNAME]): str,
                vol.Required(CONF_PASSWORD): _PASSWORD_SELECTOR,
            }
        )
        return self.async_show_form(
            step_id="reauth_confirm", data_schema=schema, errors=errors
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change host or HTTPS without losing the entities; the login stays."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            host = normalize_host(user_input[CONF_HOST])
            if any(
                other.entry_id != entry.entry_id and other.data.get(CONF_HOST) == host
                for other in self._async_current_entries(include_ignore=False)
            ):
                return self.async_abort(reason="already_configured")
            data = {**entry.data, **user_input, CONF_HOST: host}
            errors, mac = await self._validate(data)
            if not errors:
                if is_mac(entry.unique_id):
                    # Keyed by MAC: the new address must lead to the same modem.
                    if mac is not None:
                        await self.async_set_unique_id(mac, raise_on_progress=False)
                        self._abort_if_unique_id_mismatch(reason="wrong_device")
                    unique_id = entry.unique_id
                else:
                    # Keyed by host (no dashboard at setup): move to the MAC now.
                    unique_id = mac or host
                    if unique_id != entry.unique_id:
                        await self.async_set_unique_id(
                            unique_id, raise_on_progress=False
                        )
                        await async_remove_ignored(self.hass, unique_id)
                        self._abort_if_unique_id_configured()
                return self.async_update_reload_and_abort(
                    entry, unique_id=unique_id, title=entry_title(host), data=data
                )
        schema = vol.Schema(_connection_schema(user_input or entry.data))
        return self.async_show_form(
            step_id="reconfigure", data_schema=schema, errors=errors
        )
