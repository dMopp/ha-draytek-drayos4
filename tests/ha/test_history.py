"""Boot and sync times, the resync counter, and what the first poll did not get."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock

from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.draytek_drayos4.const import DOMAIN
from custom_components.draytek_drayos4.protocol import SystemStatus

from .conftest import MAC, system_status

BOOTED = "sensor.draytek_vigor_last_restart"
LINE_UP = "sensor.draytek_vigor_dsl_connected_since"
RESYNCS = "sensor.draytek_vigor_dsl_resyncs"
LAN1 = "binary_sensor.draytek_vigor_lan1_link"
START = datetime(2026, 1, 10, 12, 0, tzinfo=dt_util.UTC)
BOOT_TIME = START - timedelta(days=3)
SYNC_TIME = BOOT_TIME + timedelta(minutes=2)

pytestmark = pytest.mark.usefixtures("mock_status")


@pytest.fixture(autouse=True)
def start_time(freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to(START)


def _modem(dashboard: dict[str, Any], **changes: Any) -> None:
    """The modem's answer: up since BOOT_TIME and SYNC_TIME unless changed."""
    now = dt_util.utcnow()
    values = {
        "uptime": int((now - BOOT_TIME).total_seconds()),
        "line_uptime": int((now - SYNC_TIME).total_seconds()),
        **changes,
    }
    status = system_status()
    for key, value in values.items():
        setattr(status, key, value)
    dashboard["system"] = status


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED


async def _poll(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()


def _time(hass: HomeAssistant, entity_id: str) -> datetime | None:
    return dt_util.parse_datetime(hass.states.get(entity_id).state)


async def test_times_survive_a_restart(
    hass: HomeAssistant,
    dashboard: dict[str, SystemStatus | None],
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A few seconds of difference in the request time are not a reboot."""
    _modem(dashboard)
    await _setup(hass, config_entry)

    freezer.tick(3600)
    _modem(dashboard)
    dashboard["system"].uptime -= 5
    dashboard["system"].line_uptime -= 5
    await hass.config_entries.async_reload(config_entry.entry_id)
    await hass.async_block_till_done()
    assert _time(hass, BOOTED) == BOOT_TIME
    assert _time(hass, LINE_UP) == SYNC_TIME
    assert hass.states.get(RESYNCS).state == "0"


async def test_times_survive_a_poll_without_uptime(
    hass: HomeAssistant,
    dashboard: dict[str, SystemStatus | None],
    config_entry: MockConfigEntry,
) -> None:
    _modem(dashboard)
    await _setup(hass, config_entry)

    _modem(dashboard, uptime=None, line_uptime=None)
    await _poll(hass, config_entry)
    assert hass.states.get(BOOTED).state == "unknown"
    assert hass.states.get(LINE_UP).state == "unknown"

    _modem(dashboard)
    dashboard["system"].uptime -= 20
    dashboard["system"].line_uptime -= 20
    await _poll(hass, config_entry)
    assert _time(hass, BOOTED) == BOOT_TIME
    assert _time(hass, LINE_UP) == SYNC_TIME
    assert hass.states.get(RESYNCS).state == "0"


@pytest.mark.parametrize("restart", [False, True], ids=["polling", "restarted"])
async def test_resync_between_two_polls(
    hass: HomeAssistant,
    dashboard: dict[str, SystemStatus | None],
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    restart: bool,
) -> None:
    """The line was up on both polls; only the sync time tells."""
    _modem(dashboard)
    await _setup(hass, config_entry)

    freezer.tick(300)
    _modem(dashboard, line_uptime=60)
    refresh = {
        False: config_entry.runtime_data.async_refresh,
        True: lambda: hass.config_entries.async_reload(config_entry.entry_id),
    }[restart]
    await refresh()
    await hass.async_block_till_done()
    assert hass.states.get(RESYNCS).state == "1"
    assert _time(hass, LINE_UP) == dt_util.utcnow() - timedelta(seconds=60)
    assert _time(hass, BOOTED) == BOOT_TIME

    freezer.tick(300)
    _modem(dashboard, line_uptime=360)
    await _poll(hass, config_entry)
    assert hass.states.get(RESYNCS).state == "1"


async def test_no_sync_keeps_the_count(
    hass: HomeAssistant,
    mock_status: AsyncMock,
    dashboard: dict[str, SystemStatus | None],
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A loss of sync seen by a poll counts once, when the line is back."""
    _modem(dashboard)
    await _setup(hass, config_entry)

    mock_status.return_value.status = "TRAINING"
    _modem(dashboard, line_uptime=0)
    await _poll(hass, config_entry)
    assert hass.states.get(LINE_UP).state == "unknown"
    assert hass.states.get(RESYNCS).state == "0"

    freezer.tick(300)
    mock_status.return_value.status = "SHOWTIME"
    _modem(dashboard, line_uptime=100)
    await _poll(hass, config_entry)
    assert hass.states.get(RESYNCS).state == "1"


async def test_modem_reboot(
    hass: HomeAssistant,
    dashboard: dict[str, SystemStatus | None],
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    _modem(dashboard)
    await _setup(hass, config_entry)
    freezer.tick(300)
    _modem(dashboard, uptime=200, line_uptime=80)
    await _poll(hass, config_entry)
    assert _time(hass, BOOTED) == dt_util.utcnow() - timedelta(seconds=200)
    assert hass.states.get(RESYNCS).state == "1"


async def test_clock_set_back_is_no_resync(
    hass: HomeAssistant,
    dashboard: dict[str, SystemStatus | None],
    config_entry: MockConfigEntry,
) -> None:
    _modem(dashboard)
    await _setup(hass, config_entry)
    dashboard["system"].line_uptime += 600
    await _poll(hass, config_entry)
    assert _time(hass, LINE_UP) == SYNC_TIME - timedelta(seconds=600)
    assert hass.states.get(RESYNCS).state == "0"


async def test_clock_drift_is_no_resync(
    hass: HomeAssistant,
    dashboard: dict[str, SystemStatus | None],
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The modem's clock runs slow: 10 s per poll here, some weeks in real life."""
    _modem(dashboard)
    await _setup(hass, config_entry)
    for poll in range(1, 21):
        freezer.tick(300)
        _modem(dashboard)
        dashboard["system"].uptime -= 10 * poll
        dashboard["system"].line_uptime -= 10 * poll
        await _poll(hass, config_entry)
    assert _time(hass, BOOTED) == BOOT_TIME
    assert _time(hass, LINE_UP) == SYNC_TIME
    assert hass.states.get(RESYNCS).state == "0"


async def test_clock_set_back_after_drift_is_no_resync(
    hass: HomeAssistant,
    dashboard: dict[str, SystemStatus | None],
    config_entry: MockConfigEntry,
) -> None:
    """Set back by less than the drift, the time is still later than the one shown."""
    _modem(dashboard)
    await _setup(hass, config_entry)
    for _ in range(4):
        dashboard["system"].line_uptime -= 50
        await _poll(hass, config_entry)
    dashboard["system"].line_uptime += 100
    await _poll(hass, config_entry)
    assert hass.states.get(RESYNCS).state == "0"


async def test_stored_only_on_a_change(
    hass: HomeAssistant,
    dashboard: dict[str, SystemStatus | None],
    config_entry: MockConfigEntry,
    hass_storage: dict[str, Any],
) -> None:
    key = f"{DOMAIN}.{config_entry.entry_id}"
    _modem(dashboard)
    await _setup(hass, config_entry)
    assert hass_storage.pop(key)["data"]["resyncs"] == 0
    await _poll(hass, config_entry)
    assert key not in hass_storage


async def test_storage_removed_with_the_entry(
    hass: HomeAssistant,
    dashboard: dict[str, SystemStatus | None],
    config_entry: MockConfigEntry,
    hass_storage: dict[str, Any],
) -> None:
    key = f"{DOMAIN}.{config_entry.entry_id}"
    _modem(dashboard)
    await _setup(hass, config_entry)
    assert key in hass_storage
    await hass.config_entries.async_remove(config_entry.entry_id)
    await hass.async_block_till_done()
    assert key not in hass_storage


async def test_pages_missing_on_the_first_poll(
    hass: HomeAssistant,
    dashboard: dict[str, SystemStatus | None],
    legacy_entry: MockConfigEntry,
) -> None:
    """Entities, device details and the unique ID follow once a poll has them."""
    dashboard["system"] = None
    await _setup(hass, legacy_entry)
    assert hass.states.get(LAN1) is None
    assert hass.states.get(BOOTED) is None

    for _ in range(2):  # the second poll must not add them again
        _modem(dashboard)
        await _poll(hass, legacy_entry)
    assert hass.states.get(LAN1).state == "on"
    assert _time(hass, BOOTED) == BOOT_TIME
    [device] = dr.async_entries_for_config_entry(
        dr.async_get(hass), legacy_entry.entry_id
    )
    assert (device.model, device.sw_version) == ("Vigor165", "4.2.7_MDM2")
    assert (dr.CONNECTION_NETWORK_MAC, MAC) in device.connections
    assert legacy_entry.unique_id == MAC


async def test_firmware_update_shows_on_the_device(
    hass: HomeAssistant,
    dashboard: dict[str, SystemStatus | None],
    config_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _modem(dashboard)
    await _setup(hass, config_entry)
    for firmware in ("4.2.8", None):  # a dashboard that fails later clears nothing
        _modem(dashboard, firmware=firmware)
        await _poll(hass, config_entry)
        [device] = dr.async_entries_for_config_entry(
            dr.async_get(hass), config_entry.entry_id
        )
        assert device.sw_version == "4.2.8"
    assert "DeviceInfo" not in caplog.text  # deprecated access, from 2026.12 on
