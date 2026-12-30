"""DrayTek Vigor with DrayOS 4.x: DSL line values of the modem (tested on a Vigor 165)."""

from __future__ import annotations

from collections.abc import Mapping
import re
import ssl
from typing import Any

import aiohttp
from homeassistant.config_entries import SOURCE_IGNORE
from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_SSL,
    CONF_USERNAME,
    CONF_VERIFY_SSL,
    Platform,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.device_registry import format_mac

from .api import VigorClient
from .const import DEFAULT_SSL, DOMAIN
from .coordinator import VigorConfigEntry, VigorCoordinator, history_store
from .entity import device_info
from .protocol import SystemStatus

PLATFORMS = [Platform.BINARY_SENSOR, Platform.BUTTON, Platform.SENSOR]
MAC = re.compile(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}")


def _ssl_context(verify: bool) -> ssl.SSLContext:
    """TLS context for the modem; blocking (loads the CA store), run it in an executor.

    DrayOS 4.x only speaks TLS with legacy renegotiation, which OpenSSL 3
    refuses unless the client allows it; without OP_LEGACY_SERVER_CONNECT the
    handshake fails with UNSAFE_LEGACY_RENEGOTIATION_DISABLED. The modem's own
    certificate is self-signed, so verification is only on when asked for.
    Home Assistant's shared contexts are not touched.
    """
    context = ssl.create_default_context()
    if not verify:
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    context.options |= ssl.OP_LEGACY_SERVER_CONNECT
    return context


async def async_create_client(
    hass: HomeAssistant, data: Mapping[str, Any], auto_cleanup: bool = True
) -> VigorClient:
    # Own session: the modem's cookie must not leak into HA's shared jar, and
    # unsafe=True is needed to keep cookies set by an IP address. HA owns the
    # session: during entry setup it is detached on unload (auto_cleanup); the
    # config flow passes auto_cleanup=False and detaches it via async_close.
    context = None
    if data.get(CONF_SSL, DEFAULT_SSL):
        context = await hass.async_add_executor_job(
            _ssl_context, data.get(CONF_VERIFY_SSL, False)
        )
    session = async_create_clientsession(
        hass, auto_cleanup=auto_cleanup, cookie_jar=aiohttp.CookieJar(unsafe=True)
    )
    return VigorClient(
        session,
        normalize_host(data[CONF_HOST]),
        data[CONF_USERNAME],
        data[CONF_PASSWORD],
        ssl_context=context,
    )


def normalize_host(host: str) -> str:
    """'  HTTP://Vigor.local/ ' -> 'vigor.local'."""
    host = host.strip().lower()
    for prefix in ("http://", "https://"):
        host = host.removeprefix(prefix)
    return host.rstrip("/")


def entry_title(host: str) -> str:
    return f"Vigor {host}"


def is_mac(value: str | None) -> bool:
    """True for a unique ID set from the MAC; entries set up without the dashboard use the host."""
    return value is not None and MAC.fullmatch(value) is not None


def modem_mac(system: SystemStatus | None) -> str | None:
    """The modem's LAN MAC as Home Assistant writes it, None without the dashboard."""
    if system is None or not system.mac:
        return None
    mac = format_mac(system.mac)
    return mac if is_mac(mac) else None


async def async_remove_ignored(hass: HomeAssistant, unique_id: str) -> None:
    """Drop an ignored discovery with this unique ID: an entry is about to take it.

    An entry keyed by host does not stop discovery of its own modem, for
    example when it moved to another address; the user may have ignored that.
    """
    other = hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, unique_id)
    if other is not None and other.source == SOURCE_IGNORE:
        await hass.config_entries.async_remove(other.entry_id)


def duplicate_modem_issue_id(mac: str) -> str:
    return f"duplicate_modem_{mac}"


async def _async_unique_id_to_mac(
    hass: HomeAssistant, entry: VigorConfigEntry, mac: str | None
) -> None:
    """Key an entry set up without the dashboard by the modem's MAC instead of its host.

    The dashboard is best effort, so an entry may have been created with its
    host as unique ID. Entity unique IDs and the device use the entry ID and
    do not change.
    """
    if mac is None or is_mac(entry.unique_id):
        return
    await async_remove_ignored(hass, mac)
    if (
        other := hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, mac)
    ) is not None:
        issue_id = duplicate_modem_issue_id(mac)
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="duplicate_modem",
            translation_placeholders={"entry": entry.title, "other": other.title},
        )
        # Deleting or disabling this entry solves it; a reload checks again.
        entry.async_on_unload(lambda: ir.async_delete_issue(hass, DOMAIN, issue_id))
        return
    hass.config_entries.async_update_entry(entry, unique_id=mac)


async def async_setup_entry(hass: HomeAssistant, entry: VigorConfigEntry) -> bool:
    client = await async_create_client(hass, entry.data)
    coordinator = VigorCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    mac = modem_mac(coordinator.data.system)
    await _async_unique_id_to_mac(hass, entry, mac)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    @callback
    def follow_dashboard() -> None:
        """Take over a new firmware version, and what the first poll did not get."""
        nonlocal mac
        dr.async_get(hass).async_get_or_create(
            config_entry_id=entry.entry_id, **device_info(coordinator)
        )
        if mac is None and (mac := modem_mac(coordinator.data.system)) is not None:
            entry.async_create_task(hass, _async_unique_id_to_mac(hass, entry, mac))

    entry.async_on_unload(coordinator.async_add_listener(follow_dashboard))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: VigorConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: VigorConfigEntry) -> None:
    await history_store(hass, entry.entry_id).async_remove()
    if entry.unique_id is not None and is_mac(entry.unique_id):
        # The other entry of the same modem is the only one now.
        ir.async_delete_issue(hass, DOMAIN, duplicate_modem_issue_id(entry.unique_id))
