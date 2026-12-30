"""Setup, entities, reauth after repeated login rejections, diagnostics."""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock, patch

from homeassistant.config_entries import SOURCE_IGNORE, SOURCE_REAUTH, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import (
    device_registry as dr,
    entity_registry as er,
    issue_registry as ir,
)
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.draytek_drayos4.api import CannotConnect, InvalidAuth
from custom_components.draytek_drayos4.const import (
    DOMAIN,
    LOGIN_REJECTIONS_BEFORE_REAUTH,
)
from custom_components.draytek_drayos4.diagnostics import (
    async_get_config_entry_diagnostics,
)

from .conftest import ENTRY_DATA, HOST, MAC, system_status


async def test_setup_creates_entities(
    hass: HomeAssistant, mock_status: AsyncMock, config_entry
) -> None:
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.LOADED

    assert hass.states.get("binary_sensor.draytek_vigor_dsl_sync").state == "on"
    assert hass.states.get("sensor.draytek_vigor_line_status").state == "SHOWTIME"
    rate = hass.states.get("sensor.draytek_vigor_sync_rate_downstream")
    assert rate.attributes["unit_of_measurement"] == "Mbit/s"
    assert float(rate.state) == 113.742
    assert hass.states.get("sensor.draytek_vigor_snr_margin_downstream").state == "2.9"
    assert hass.states.get("button.draytek_vigor_reboot_modem") is not None

    # The main counters start enabled, the other values of the DSL page disabled.
    assert hass.states.get("sensor.draytek_vigor_crc_near_end").state == "175"
    assert hass.states.get("sensor.draytek_vigor_uas_far_end") is not None
    registry = er.async_get(hass)
    disabled = {
        entry.entity_id
        for entry in er.async_entries_for_config_entry(registry, config_entry.entry_id)
        if entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    }
    assert {
        "sensor.draytek_vigor_rs_corrections_far_end",
        "sensor.draytek_vigor_loss_of_signal_near_end",
        "sensor.draytek_vigor_interleave_depth_downstream",
        "sensor.draytek_vigor_path_mode_downstream",
        "sensor.draytek_vigor_nfec_near_end",
        "sensor.draytek_vigor_power_management_mode",
        "sensor.draytek_vigor_dslam_vendor_id",
        "binary_sensor.draytek_vigor_trellis_near_end",
    } <= disabled
    assert not {
        entity_id
        for entity_id in disabled
        if "_crc_" in entity_id or "_uas_" in entity_id
    }

    assert await hass.config_entries.async_unload(config_entry.entry_id)
    assert config_entry.state is ConfigEntryState.NOT_LOADED


async def test_dashboard_entities(
    hass: HomeAssistant, mock_status: AsyncMock, config_entry
) -> None:
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    now = dt_util.utcnow()

    booted = dt_util.parse_datetime(
        hass.states.get("sensor.draytek_vigor_last_restart").state
    )
    assert abs((now - booted).total_seconds() - 1005454) < 5
    synced = dt_util.parse_datetime(
        hass.states.get("sensor.draytek_vigor_dsl_connected_since").state
    )
    assert abs((now - synced).total_seconds() - 1005303) < 5
    assert hass.states.get("binary_sensor.draytek_vigor_lan1_link").state == "on"
    assert hass.states.get("binary_sensor.draytek_vigor_lan2_link").state == "off"

    # async_get_device is deprecated from 2026.10 on; this lookup works on all
    # supported versions.
    [device] = dr.async_entries_for_config_entry(
        dr.async_get(hass), config_entry.entry_id
    )
    assert (DOMAIN, config_entry.entry_id) in device.identifiers
    assert (device.model, device.sw_version) == ("Vigor165", "4.2.7_MDM2")
    assert (dr.CONNECTION_NETWORK_MAC, "00:1d:aa:00:00:01") in device.connections
    assert device.configuration_url == "https://192.168.1.2"

    # The next poll moves "now - uptime" by a few seconds; the timestamp stays.
    await config_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert (
        dt_util.parse_datetime(
            hass.states.get("sensor.draytek_vigor_last_restart").state
        )
        == booted
    )


async def test_without_dashboard(
    hass: HomeAssistant, mock_status: AsyncMock, dashboard, config_entry
) -> None:
    """Firmware without the dashboard: the line values still work."""
    dashboard["system"] = None
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.LOADED
    assert hass.states.get("binary_sensor.draytek_vigor_dsl_sync").state == "on"
    assert hass.states.get("sensor.draytek_vigor_last_restart") is None
    assert hass.states.get("binary_sensor.draytek_vigor_lan1_link") is None


async def test_partial_dashboard_is_unknown(
    hass: HomeAssistant, mock_status: AsyncMock, dashboard, config_entry
) -> None:
    """A port missing from the dashboard or a missing uptime is unknown, not unavailable."""
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    status = system_status()
    status.uptime = None
    status.ports = {"LAN2": True}
    dashboard["system"] = status
    await config_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.draytek_vigor_lan1_link").state == "unknown"
    assert hass.states.get("binary_sensor.draytek_vigor_lan2_link").state == "on"
    assert hass.states.get("sensor.draytek_vigor_last_restart").state == "unknown"

    # The dashboard gone on a later poll: its entities are unknown, the line still reports.
    dashboard["system"] = None
    await config_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.draytek_vigor_lan2_link").state == "unknown"
    assert hass.states.get("binary_sensor.draytek_vigor_dsl_sync").state == "on"


@pytest.mark.parametrize(
    ("error", "key"),
    [
        (CannotConnect("timeout"), "update_failed"),
        (InvalidAuth("rid 0001"), "login_rejected"),
    ],
)
async def test_poll_errors_are_translated(
    hass: HomeAssistant,
    mock_status: AsyncMock,
    config_entry,
    error,
    key,
) -> None:
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    coordinator = config_entry.runtime_data

    mock_status.side_effect = error
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert isinstance(coordinator.last_exception, UpdateFailed)
    assert coordinator.last_exception.translation_domain == DOMAIN
    assert coordinator.last_exception.translation_key == key
    assert coordinator.last_exception.translation_placeholders is None
    assert hass.states.get("sensor.draytek_vigor_line_status").state == "unavailable"


async def test_poll_error_details_are_in_the_debug_log(
    hass: HomeAssistant,
    mock_status: AsyncMock,
    config_entry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    mock_status.side_effect = CannotConnect("page 2356 answered HTTP 500")
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert "Poll failed: page 2356 answered HTTP 500" in caplog.text


async def test_repeated_rejections_ask_for_a_password(
    hass: HomeAssistant, mock_status: AsyncMock, config_entry
) -> None:
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    coordinator = config_entry.runtime_data

    mock_status.side_effect = InvalidAuth("rid 0001")
    for _ in range(LOGIN_REJECTIONS_BEFORE_REAUTH):
        await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert isinstance(coordinator.last_exception, ConfigEntryAuthFailed)
    assert coordinator.last_exception.translation_key == "login_rejected"
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]


async def test_rejected_logins_at_startup_lead_to_reauth(
    hass: HomeAssistant, mock_status: AsyncMock, config_entry
) -> None:
    """Every setup retry builds a new coordinator; the rejections must still add up."""
    mock_status.side_effect = InvalidAuth("rid 0001")
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.SETUP_RETRY

    for _ in range(LOGIN_REJECTIONS_BEFORE_REAUTH - 1):
        await hass.config_entries.async_reload(config_entry.entry_id)
        await hass.async_block_till_done()

    assert config_entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress_by_handler(config_entry.domain)
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]


async def test_one_rejection_does_not_ask_for_a_password(
    hass: HomeAssistant, mock_status: AsyncMock, config_entry
) -> None:
    mock_status.side_effect = InvalidAuth("too many sessions")
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.SETUP_RETRY

    mock_status.side_effect = None
    await hass.config_entries.async_reload(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.LOADED
    assert not hass.config_entries.flow.async_progress_by_handler(config_entry.domain)


async def test_diagnostics_redact_login(
    hass: HomeAssistant, mock_status: AsyncMock, config_entry
) -> None:
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    diag = await async_get_config_entry_diagnostics(hass, config_entry)
    assert diag["entry"]["password"] == "**REDACTED**"
    assert diag["entry"]["username"] == "**REDACTED**"
    assert diag["status"]["dsl"]["status"] == "SHOWTIME"
    assert diag["status"]["system"]["mac"] == "**REDACTED**"


@pytest.mark.parametrize(
    ("error", "key", "message"),
    [
        (
            CannotConnect("reboot not accepted (HTTP 500)"),
            "reboot_failed",
            "The modem could not be reached or did not accept the reboot",
        ),
        (
            InvalidAuth("login rejected"),
            "login_rejected",
            "The modem rejected the login",
        ),
    ],
)
async def test_reboot_failure_is_translated(
    hass: HomeAssistant,
    mock_status: AsyncMock,
    config_entry,
    error: Exception,
    key: str,
    message: str,
) -> None:
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    with (
        patch(
            "custom_components.draytek_drayos4.api.VigorClient.async_reboot",
            new=AsyncMock(side_effect=error),
        ),
        pytest.raises(HomeAssistantError) as err,
    ):
        await hass.services.async_call(
            "button",
            "press",
            {"entity_id": "button.draytek_vigor_reboot_modem"},
            blocking=True,
        )
    assert err.value.translation_domain == DOMAIN
    assert err.value.translation_key == key
    assert str(err.value) == message


# Entries set up without the dashboard are keyed by host; the first poll
# with the dashboard switches them to the modem's MAC.


async def test_legacy_entry_moves_to_the_mac(
    hass: HomeAssistant, mock_status: AsyncMock, legacy_entry
) -> None:
    legacy_entry.add_to_hass(hass)
    registry = er.async_get(hass)
    old = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"{legacy_entry.entry_id}_line_status",
        config_entry=legacy_entry,
        suggested_object_id="draytek_vigor_line_status",
    )

    await hass.config_entries.async_setup(legacy_entry.entry_id)
    await hass.async_block_till_done()
    assert legacy_entry.state is ConfigEntryState.LOADED
    assert legacy_entry.unique_id == MAC
    assert legacy_entry.data == ENTRY_DATA
    # Entities and the device hang on the entry ID: same entity, same history.
    assert (
        registry.async_get(old.entity_id).unique_id
        == f"{legacy_entry.entry_id}_line_status"
    )
    assert hass.states.get(old.entity_id).state == "SHOWTIME"
    [device] = dr.async_entries_for_config_entry(
        dr.async_get(hass), legacy_entry.entry_id
    )
    assert device.identifiers == {(DOMAIN, legacy_entry.entry_id)}

    await hass.config_entries.async_reload(legacy_entry.entry_id)
    await hass.async_block_till_done()
    assert legacy_entry.unique_id == MAC


async def test_legacy_entry_waits_for_the_modem(
    hass: HomeAssistant, mock_status: AsyncMock, legacy_entry
) -> None:
    """Offline at startup: the entry keeps its host and retries; no migration error."""
    mock_status.side_effect = CannotConnect("timeout")
    legacy_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(legacy_entry.entry_id)
    await hass.async_block_till_done()
    assert legacy_entry.state is ConfigEntryState.SETUP_RETRY
    assert legacy_entry.unique_id == HOST

    mock_status.side_effect = None
    await hass.config_entries.async_reload(legacy_entry.entry_id)
    await hass.async_block_till_done()
    assert legacy_entry.state is ConfigEntryState.LOADED
    assert legacy_entry.unique_id == MAC


async def test_legacy_entry_replaces_an_ignored_discovery(
    hass: HomeAssistant, mock_status: AsyncMock, legacy_entry
) -> None:
    """The user ignored a discovery of their own modem (say, at a new address)."""
    ignored = MockConfigEntry(
        domain=DOMAIN, unique_id=MAC, source=SOURCE_IGNORE, data={}
    )
    ignored.add_to_hass(hass)
    legacy_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(legacy_entry.entry_id)
    await hass.async_block_till_done()
    assert legacy_entry.unique_id == MAC
    assert hass.config_entries.async_entries(DOMAIN, include_ignore=True) == [
        legacy_entry
    ]


async def test_legacy_entry_without_dashboard_keeps_its_host(
    hass: HomeAssistant, mock_status: AsyncMock, dashboard, legacy_entry
) -> None:
    dashboard["system"] = None
    legacy_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(legacy_entry.entry_id)
    await hass.async_block_till_done()
    assert legacy_entry.state is ConfigEntryState.LOADED
    assert legacy_entry.unique_id == HOST


@pytest.mark.parametrize("removed", ["first", "twin"])
async def test_same_modem_twice_raises_a_repair_issue(
    hass: HomeAssistant,
    mock_status: AsyncMock,
    config_entry,
    removed: str,
) -> None:
    """Set up by IP and by host name: both stay, until the user deletes either one."""
    config_entry.add_to_hass(hass)
    twin = MockConfigEntry(
        domain=DOMAIN,
        unique_id="vigor.lan",
        data={**ENTRY_DATA, "host": "vigor.lan"},
        title="Vigor vigor.lan",
    )
    twin.add_to_hass(hass)
    await hass.config_entries.async_setup(twin.entry_id)
    await hass.async_block_till_done()
    assert twin.state is ConfigEntryState.LOADED
    assert config_entry.state is ConfigEntryState.LOADED
    assert (config_entry.unique_id, twin.unique_id) == (MAC, "vigor.lan")

    issues = ir.async_get(hass)
    issue_id = f"duplicate_modem_{MAC}"
    issue = issues.async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    assert issue.translation_key == "duplicate_modem"
    assert issue.translation_placeholders == {
        "entry": "Vigor vigor.lan",
        "other": f"Vigor {HOST}",
    }

    # Still the same modem after a reload of either entry.
    for entry in (twin, config_entry):
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert issues.async_get_issue(DOMAIN, issue_id) is not None

    gone = {"first": config_entry, "twin": twin}[removed]
    await hass.config_entries.async_remove(gone.entry_id)
    await hass.async_block_till_done()
    assert issues.async_get_issue(DOMAIN, issue_id) is None


@pytest.mark.parametrize(
    ("entity_id", "key", "state"),
    [
        ("binary_sensor.draytek_vigor_trellis_near_end", "trellis_near", "on"),
        ("binary_sensor.draytek_vigor_trellis_far_end", "trellis_far", "off"),
        ("binary_sensor.draytek_vigor_bitswap_near_end", "bitswap_near", "unknown"),
        ("sensor.draytek_vigor_rs_corrections_far_end", "rs_corrections_far", "3"),
        ("sensor.draytek_vigor_path_mode_downstream", "path_mode_down", "Interleave"),
        ("sensor.draytek_vigor_power_management_mode", "power_mode", "DSL_G997_PMS_L0"),
    ],
)
async def test_disabled_line_value_once_enabled(
    hass: HomeAssistant,
    mock_status: AsyncMock,
    config_entry,
    entity_id: str,
    key: str,
    state: str,
) -> None:
    config_entry.add_to_hass(hass)
    domain, object_id = entity_id.split(".")
    er.async_get(hass).async_get_or_create(
        domain,
        DOMAIN,
        f"{config_entry.entry_id}_{key}",
        config_entry=config_entry,
        suggested_object_id=object_id,
    )
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == state
