"""DSL line and system sensors."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfDataRate, UnitOfTime
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.typing import StateType

from .coordinator import VigorConfigEntry, VigorCoordinator, VigorData
from .entity import VigorEntity

# The coordinator does the polling; entities only read its data.
PARALLEL_UPDATES = 0

DB = "dB"
type Value = StateType | datetime
# Stream rows hold (downstream, upstream), end rows (near end, far end).
# The near end is the modem, which measures the downstream.
DOWN, UP, NEAR, FAR = 0, 1, 0, 1
# The usual line quality counters; the other values of the DSL page exist
# but start disabled.
MAIN_COUNTERS = {"crc", "es", "ses", "uas"}


@dataclass(frozen=True, kw_only=True)
class VigorSensorDescription(SensorEntityDescription):
    value: Callable[[VigorData], Value]


def _stream(row: str, idx: int) -> Callable[[VigorData], Value]:
    return lambda d: (d.dsl.stream.get(row) or (None, None))[idx]


def _end(row: str, idx: int) -> Callable[[VigorData], Value]:
    return lambda d: (d.dsl.end.get(row) or (None, None))[idx]


def _raw(label: str) -> Callable[[VigorData], Value]:
    return lambda d: d.dsl.raw.get(label) or None


def _rate(key: str, row: str, idx: int) -> VigorSensorDescription:
    return VigorSensorDescription(
        key=key,
        value=_stream(row, idx),
        native_unit_of_measurement=UnitOfDataRate.KILOBITS_PER_SECOND,
        suggested_unit_of_measurement=UnitOfDataRate.MEGABITS_PER_SECOND,
        suggested_display_precision=1,
        device_class=SensorDeviceClass.DATA_RATE,
        state_class=SensorStateClass.MEASUREMENT,
    )


def _db(key: str, value: Callable[[VigorData], Value]) -> VigorSensorDescription:
    return VigorSensorDescription(
        key=key,
        value=value,
        native_unit_of_measurement=DB,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
    )


def _counter(key: str, row: str, idx: int, seconds: bool) -> VigorSensorDescription:
    # Counters restart at 0 with every resync; total_increasing handles that.
    return VigorSensorDescription(
        key=key,
        value=_end(row, idx),
        native_unit_of_measurement=UnitOfTime.SECONDS if seconds else None,
        device_class=SensorDeviceClass.DURATION if seconds else None,
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=key.split("_", maxsplit=1)[0] in MAIN_COUNTERS,
    )


SENSORS: tuple[VigorSensorDescription, ...] = (
    VigorSensorDescription(key="line_status", value=lambda d: d.dsl.status),
    VigorSensorDescription(
        key="mode",
        value=lambda d: d.dsl.mode,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    VigorSensorDescription(
        key="profile",
        value=lambda d: d.dsl.profile,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    VigorSensorDescription(
        key="dsl_version",
        value=lambda d: d.dsl.dsl_version,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    *(
        VigorSensorDescription(
            key=key,
            value=_raw(label),
            entity_category=EntityCategory.DIAGNOSTIC,
            entity_registry_enabled_default=False,
        )
        for key, label in (
            ("power_mode", "Power Mngt Mode"),
            ("modem_vendor", "Vendor ID"),
            ("dslam_vendor", "ATU-C Vendor ID"),
        )
    ),
    *(
        VigorSensorDescription(
            key=f"path_mode_{side}",
            value=_stream("Path Mode", idx),
            entity_category=EntityCategory.DIAGNOSTIC,
            entity_registry_enabled_default=False,
        )
        for side, idx in (("down", DOWN), ("up", UP))
    ),
    _rate("rate_down", "Actual Rate", DOWN),
    _rate("rate_up", "Actual Rate", UP),
    _rate("attainable_down", "Attainable Rate", DOWN),
    _rate("attainable_up", "Attainable Rate", UP),
    _db("snr_down", _end("SNR Margin", NEAR)),
    _db("snr_up", _end("SNR Margin", FAR)),
    _db("attenuation_near", _end("Attenuation", NEAR)),
    _db("attenuation_far", _end("Attenuation", FAR)),
    *(
        VigorSensorDescription(
            key=f"interleave_{side}",
            value=_stream("Interleave Depth", idx),
            state_class=SensorStateClass.MEASUREMENT,
            entity_category=EntityCategory.DIAGNOSTIC,
            entity_registry_enabled_default=False,
        )
        for side, idx in (("down", DOWN), ("up", UP))
    ),
    # Framing parameters (R, N, L) and retransmission: settings of the line,
    # not counters.
    *(
        VigorSensorDescription(
            key=f"{key}_{side}",
            value=_end(row, idx),
            state_class=SensorStateClass.MEASUREMENT,
            entity_category=EntityCategory.DIAGNOSTIC,
            entity_registry_enabled_default=False,
        )
        for key, row in (
            ("retx", "ReTx"),
            ("nfec", "NFEC"),
            ("rfec", "RFEC"),
            ("lysmb", "LYSMB"),
        )
        for side, idx in (("near", NEAR), ("far", FAR))
    ),
    *(
        _counter(f"{key}_{side}", name, idx, seconds)
        for key, name, seconds in (
            ("crc", "CRC", False),
            ("fecs", "FECS", True),
            ("es", "ES", True),
            ("ses", "SES", True),
            ("loss", "LOSS", True),
            ("uas", "UAS", True),
            ("hec", "HEC Errors", False),
            ("rs_corrections", "RS Corrections", False),
            ("los", "LOS Failure", False),
            ("lof", "LOF Failure", False),
            ("lpr", "LPR Failure", False),
            ("ncd", "NCD Failure", False),
            ("lcd", "LCD Failure", False),
        )
        for side, idx in (("near", NEAR), ("far", FAR))
    ),
)

# From the dashboard and the physical connection page; set up once a poll got
# one of them.
SYSTEM_SENSORS: tuple[VigorSensorDescription, ...] = (
    VigorSensorDescription(
        key="line_up_since",
        value=lambda d: d.line_up_since,
        device_class=SensorDeviceClass.TIMESTAMP,
    ),
    VigorSensorDescription(
        key="last_restart",
        value=lambda d: d.booted_at,
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    VigorSensorDescription(
        key="resyncs",
        value=lambda d: d.resyncs,
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: VigorConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(VigorSensor(coordinator, d) for d in SENSORS)
    added = False

    @callback
    def add_system_sensors() -> None:
        nonlocal added
        if not added and coordinator.data.system is not None:
            added = True
            async_add_entities(VigorSensor(coordinator, d) for d in SYSTEM_SENSORS)

    add_system_sensors()
    entry.async_on_unload(coordinator.async_add_listener(add_system_sensors))


class VigorSensor(VigorEntity, SensorEntity):
    entity_description: VigorSensorDescription

    def __init__(
        self, coordinator: VigorCoordinator, description: VigorSensorDescription
    ) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> Value:
        return self.entity_description.value(self.coordinator.data)
