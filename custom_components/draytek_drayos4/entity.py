"""Shared base entity."""

from __future__ import annotations

from typing import Any

from homeassistant.const import CONF_HOST, CONF_SSL
from homeassistant.helpers.device_registry import (
    CONNECTION_NETWORK_MAC,
    DeviceInfo,
    format_mac,
)
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import VigorCoordinator


def device_info(coordinator: VigorCoordinator) -> dict[str, Any]:
    """The modem; values the dashboard did not give are left out, not cleared.

    A plain dict: from Home Assistant 2026.12 on, DeviceInfo is a dataclass that
    warns when it is filled by key or unpacked.
    """
    entry = coordinator.config_entry
    scheme = "https" if entry.data.get(CONF_SSL) else "http"
    info: dict[str, Any] = {
        "identifiers": {(DOMAIN, entry.entry_id)},
        "manufacturer": "DrayTek",
        "name": "DrayTek Vigor",
        "configuration_url": f"{scheme}://{entry.data[CONF_HOST]}",
    }
    if (system := coordinator.data.system) is None:
        return info
    if system.model:
        info["model"] = system.model
    if system.firmware:
        info["sw_version"] = system.firmware
    if system.mac:
        # Lets Home Assistant match the modem with e.g. a network integration.
        info["connections"] = {(CONNECTION_NETWORK_MAC, format_mac(system.mac))}
    return info


class VigorEntity(CoordinatorEntity[VigorCoordinator]):
    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: VigorCoordinator,
        key: str,
        translation_key: str | None = None,
        placeholders: dict[str, str] | None = None,
    ) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_translation_key = translation_key or key
        if placeholders:
            self._attr_translation_placeholders = placeholders
        # Before 2026.12 DeviceInfo is a TypedDict, which mypy cannot unpack into.
        self._attr_device_info = DeviceInfo(**device_info(coordinator))  # type: ignore[typeddict-item]
