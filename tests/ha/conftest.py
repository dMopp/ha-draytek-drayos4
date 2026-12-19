"""Fixtures for the Home Assistant tests (need pytest-homeassistant-custom-component).

tests/test_protocol.py does not use them and still runs with plain pytest.
"""
from __future__ import annotations

from collections.abc import Generator
from unittest.mock import AsyncMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.draytek_vigor165.const import DOMAIN
from custom_components.draytek_vigor165.protocol import PORT_DOWN, PORT_UP, DslStatus, SystemStatus

HOST = "192.168.1.2"
# Placeholder with a DrayTek prefix, as in the fixtures; format_mac() spelling.
MAC = "00:1d:aa:00:00:01"
ENTRY_DATA = {"host": HOST, "ssl": True, "verify_ssl": False, "username": "admin", "password": "secret"}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


def synced_status() -> DslStatus:
    return DslStatus(
        status="SHOWTIME",
        mode="VDSL2",
        profile="17a",
        dsl_version="5.12.31.0_B_A60901",
        stream={
            "Actual Rate": (113742, 46719),
            "Attainable Rate": (124643, 48103),
            "SNR Margin": (2.9, 7.3),
            "Interleave Depth": (8, 1),
        },
        end={"Attenuation": (11.3, 2.1), "CRC": (175, 0), "LOS Failure": (0, 0)},
    )


def system_status() -> SystemStatus:
    return SystemStatus(
        model="Vigor165",
        firmware="4.2.7_MDM2",
        mac="00:1D:AA:00:00:01",
        uptime=1005454,
        line_uptime=1005303,
        ports={"LAN1": PORT_UP, "LAN2": PORT_DOWN},
    )


@pytest.fixture
def dashboard() -> dict[str, SystemStatus | None]:
    """What the coordinator's dashboard request returns; set ["system"] = None for none."""
    return {"system": system_status()}


@pytest.fixture
def mock_status(dashboard) -> Generator[AsyncMock]:
    """Patch the modem call of the config flow and the coordinator.

    Set side_effect on the returned mock to make the call fail.
    """
    dsl = AsyncMock(return_value=synced_status())

    async def get_status(_client) -> tuple[DslStatus, SystemStatus | None]:
        return await dsl(), dashboard["system"]

    with patch("custom_components.draytek_vigor165.api.VigorClient.async_get_status", new=get_status):
        yield dsl


@pytest.fixture
def config_entry() -> MockConfigEntry:
    return MockConfigEntry(domain=DOMAIN, unique_id=MAC, data=dict(ENTRY_DATA), title=f"Vigor {HOST}")


@pytest.fixture
def legacy_entry() -> MockConfigEntry:
    """An entry set up without the dashboard: keyed by host."""
    return MockConfigEntry(domain=DOMAIN, unique_id=HOST, data=dict(ENTRY_DATA), title=f"Vigor {HOST}")
