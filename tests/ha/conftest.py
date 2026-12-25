"""Fixtures for the Home Assistant tests (need pytest-homeassistant-custom-component).

tests/test_protocol.py does not use them and still runs with plain pytest.
"""

from __future__ import annotations

from collections.abc import Generator
from unittest.mock import AsyncMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.draytek_drayos4.const import DOMAIN
from custom_components.draytek_drayos4.protocol import DslStatus, SystemStatus

HOST = "192.168.1.2"
# Placeholder with a DrayTek prefix, as in the fixtures; format_mac() spelling.
MAC = "00:1d:aa:00:00:01"
ENTRY_DATA = {
    "host": HOST,
    "ssl": True,
    "verify_ssl": False,
    "username": "admin",
    "password": "secret",
}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    return


def synced_status() -> DslStatus:
    return DslStatus(
        status="SHOWTIME",
        mode="VDSL2",
        profile="17a",
        dsl_version="08-0B-02-08-01-07",
        stream={
            "Actual Rate": (113742, 46719),
            "Attainable Rate": (124643, 48103),
            "Path Mode": ("Interleave", "Fast"),
            "Interleave Depth": (8, 1),
        },
        end={
            "Trellis": (True, False),
            "SNR Margin": (2.9, 7.3),
            "Attenuation": (11.3, 2.1),
            "CRC": (175, 0),
            "RS Corrections": (12, 3),
            "LOS Failure": (0, 0),
            "NFEC": (32, 32),
        },
        raw={
            "Power Mngt Mode": "DSL_G997_PMS_L0",
            "Vendor ID": "00000000 00000000",
            "ATU-C Vendor ID": "00000000 00000000 [XXXX]",
        },
    )


def system_status() -> SystemStatus:
    return SystemStatus(
        model="Vigor165",
        firmware="4.2.7_MDM2",
        mac="00:1D:AA:00:00:01",
        uptime=1005454,
        line_uptime=1005303,
        ports={"LAN1": True, "LAN2": False},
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

    with patch(
        "custom_components.draytek_drayos4.api.VigorClient.async_get_status",
        new=get_status,
    ):
        yield dsl


@pytest.fixture
def answers() -> Generator[AsyncMock]:
    """Whether something still answers at the entry's address."""
    with patch(
        "custom_components.draytek_drayos4.api.VigorClient.async_answers",
        return_value=True,
    ) as mock:
        yield mock


@pytest.fixture
def config_entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN, unique_id=MAC, data=dict(ENTRY_DATA), title=f"Vigor {HOST}"
    )


@pytest.fixture
def legacy_entry() -> MockConfigEntry:
    """An entry set up without the dashboard: keyed by host."""
    return MockConfigEntry(
        domain=DOMAIN, unique_id=HOST, data=dict(ENTRY_DATA), title=f"Vigor {HOST}"
    )
