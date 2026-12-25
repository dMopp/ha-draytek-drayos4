"""DSL sync and LAN port links as connectivity sensors."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import VigorConfigEntry, VigorCoordinator
from .entity import VigorEntity

# The coordinator does the polling; entities only read its data.
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: VigorConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    entities: list[BinarySensorEntity] = [VigorSyncSensor(coordinator, "dsl_sync")]
    entities += [
        VigorLineOptionSensor(coordinator, key, row, idx)
        for key, row in (("trellis", "Trellis"), ("bitswap", "Bitswap"))
        for idx, side in enumerate(("near", "far"))
    ]
    async_add_entities(entities)
    known: set[str] = set()

    @callback
    def add_ports() -> None:
        """Add the LAN ports once the dashboard, which may fail at first, has them."""
        system = coordinator.data.system
        if system is not None and (new := system.ports.keys() - known):
            known.update(new)
            async_add_entities(VigorPortLinkSensor(coordinator, p) for p in sorted(new))

    add_ports()
    entry.async_on_unload(coordinator.async_add_listener(add_ports))


class VigorSyncSensor(VigorEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY

    @property
    def is_on(self) -> bool | None:
        return self.coordinator.data.synced


class VigorLineOptionSensor(VigorEntity, BinarySensorEntity):
    """Trellis coding or bit swapping on one end of the line."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False

    def __init__(
        self, coordinator: VigorCoordinator, key: str, row: str, idx: int
    ) -> None:
        side = ("near", "far")[idx]
        super().__init__(coordinator, f"{key}_{side}")
        self._row = row
        self._idx = idx

    @property
    def is_on(self) -> bool | None:
        value: bool | None = (
            self.coordinator.data.dsl.end.get(self._row) or (None, None)
        )[self._idx]
        return value


class VigorPortLinkSensor(VigorEntity, BinarySensorEntity):
    """Link on a LAN port, from the port LEDs on the dashboard."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY

    def __init__(self, coordinator: VigorCoordinator, port: str) -> None:
        super().__init__(
            coordinator, f"{port.lower()}_link", "lan_link", {"port": port}
        )
        self._port = port

    @property
    def is_on(self) -> bool | None:
        system = self.coordinator.data.system
        return None if system is None else system.ports.get(self._port)
