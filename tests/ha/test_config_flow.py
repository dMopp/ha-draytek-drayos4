"""Config flow: user step, DHCP discovery, reauth and reconfigure."""

from __future__ import annotations

import ssl
from unittest.mock import AsyncMock

from homeassistant.config_entries import (
    SOURCE_DHCP,
    SOURCE_IGNORE,
    SOURCE_USER,
    ConfigEntryState,
    ConfigFlowResult,
)
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.selector import TextSelector, TextSelectorType
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.draytek_drayos4 import async_create_client
from custom_components.draytek_drayos4.api import CannotConnect, InvalidAuth
from custom_components.draytek_drayos4.const import (
    DOMAIN,
    LOGIN_REJECTIONS_BEFORE_REAUTH,
)

from .conftest import ENTRY_DATA, HOST, MAC

OTHER_MAC = "00:1d:aa:00:00:02"
NEW_HOST = "192.168.1.3"
ERRORS = pytest.mark.parametrize(
    ("error", "key"),
    [
        (InvalidAuth("rid 0001"), "invalid_auth"),
        (CannotConnect("timeout"), "cannot_connect"),
        (RuntimeError, "unknown"),
    ],
)
LOGIN = {"username": "admin", "password": "secret"}


def dhcp(ip: str = NEW_HOST, mac: str = MAC) -> DhcpServiceInfo:
    """Discovery as Home Assistant's DHCP watcher hands it over."""
    return DhcpServiceInfo(ip=ip, hostname="", macaddress=mac.replace(":", ""))


async def _unload_after_reload(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Older Home Assistant (2025.6) loads a not-loaded entry when a reauth or
    reconfigure flow finishes; unload it so no poll timer outlives the test."""
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


def _assert_password_masked(result: ConfigFlowResult) -> None:
    """The form's password is a password field, not plain text."""
    assert result["type"] is FlowResultType.FORM
    selector = result["data_schema"].schema["password"]
    assert isinstance(selector, TextSelector)
    assert selector.config["type"] == TextSelectorType.PASSWORD


async def test_password_fields_are_masked(
    hass: HomeAssistant, mock_status: AsyncMock
) -> None:
    """Every form that asks for the password hides it."""
    _assert_password_masked(
        await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
    )
    _assert_password_masked(
        await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_DHCP}, data=dhcp()
        )
    )
    entry = MockConfigEntry(domain=DOMAIN, unique_id=MAC, data=ENTRY_DATA)
    entry.add_to_hass(hass)
    _assert_password_masked(await entry.start_reauth_flow(hass))


# User step


async def test_user_flow_normalises_host(
    hass: HomeAssistant, mock_status: AsyncMock
) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": f" HTTP://{HOST}/ ", **LOGIN}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == f"Vigor {HOST}"
    # HTTPS without certificate check is the default: the modem's certificate is self-signed.
    assert result["data"] == ENTRY_DATA
    assert result["result"].unique_id == MAC


async def test_user_flow_without_dashboard_uses_host(
    hass: HomeAssistant, mock_status: AsyncMock, dashboard
) -> None:
    """A firmware without the dashboard has no MAC to offer; the host stands in."""
    dashboard["system"] = None
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": HOST, **LOGIN}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == HOST


@ERRORS
async def test_user_flow_errors_recover(
    hass: HomeAssistant, mock_status: AsyncMock, error, key
) -> None:
    mock_status.side_effect = error
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    user_input = {"host": HOST, **LOGIN}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": key}

    mock_status.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == MAC


async def test_user_flow_already_configured(
    hass: HomeAssistant, mock_status: AsyncMock, config_entry
) -> None:
    config_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": HOST, "username": "admin", "password": "other"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    mock_status.assert_not_called()


async def test_user_flow_same_modem_by_host_name(
    hass: HomeAssistant, mock_status: AsyncMock, config_entry
) -> None:
    """The same modem under a host name is still the same MAC."""
    config_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": "vigor.lan", **LOGIN}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_user_flow_replaces_ignored_discovery(
    hass: HomeAssistant, mock_status: AsyncMock
) -> None:
    MockConfigEntry(
        domain=DOMAIN, unique_id=MAC, source=SOURCE_IGNORE, data={}
    ).add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": HOST, **LOGIN}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert [entry.source for entry in hass.config_entries.async_entries(DOMAIN)] == [
        SOURCE_USER
    ]


# DHCP discovery


async def test_dhcp_discovers_a_new_modem(
    hass: HomeAssistant, mock_status: AsyncMock
) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=dhcp()
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "discovery_confirm"
    assert result["description_placeholders"] == {"host": NEW_HOST}
    [flow] = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert flow["context"]["title_placeholders"] == {"host": NEW_HOST}
    mock_status.assert_not_called()

    result = await hass.config_entries.flow.async_configure(result["flow_id"], LOGIN)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == f"Vigor {NEW_HOST}"
    assert result["data"] == {**ENTRY_DATA, "host": NEW_HOST}
    assert result["result"].unique_id == MAC


@ERRORS
async def test_dhcp_errors_recover(
    hass: HomeAssistant, mock_status: AsyncMock, error, key
) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=dhcp()
    )
    mock_status.side_effect = error
    result = await hass.config_entries.flow.async_configure(result["flow_id"], LOGIN)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": key}

    mock_status.side_effect = None
    result = await hass.config_entries.flow.async_configure(result["flow_id"], LOGIN)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == MAC


async def test_dhcp_keys_by_the_dashboard_mac(
    hass: HomeAssistant, mock_status: AsyncMock
) -> None:
    """Should DHCP see another MAC than the dashboard reports, the dashboard wins."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=dhcp(mac=OTHER_MAC)
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], LOGIN)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == MAC


async def test_dhcp_dashboard_mac_already_configured(
    hass: HomeAssistant, mock_status: AsyncMock, config_entry
) -> None:
    config_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=dhcp(mac=OTHER_MAC)
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], LOGIN)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_dhcp_moves_a_known_modem_to_its_new_address(
    hass: HomeAssistant, mock_status: AsyncMock, answers: AsyncMock, config_entry
) -> None:
    """The modem moved right after a good poll: the DHCP packet comes first."""
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.runtime_data.last_update_success

    answers.return_value = False
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=dhcp()
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    await hass.async_block_till_done()
    assert config_entry.data == {**ENTRY_DATA, "host": NEW_HOST}
    assert config_entry.title == f"Vigor {NEW_HOST}"
    assert (
        config_entry.state is ConfigEntryState.LOADED
    )  # reloaded with the new address


async def test_dhcp_moves_an_entry_that_could_not_be_set_up(
    hass: HomeAssistant, mock_status: AsyncMock, answers: AsyncMock, config_entry
) -> None:
    """The modem moved while Home Assistant was down."""
    mock_status.side_effect = CannotConnect("timeout")
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.SETUP_RETRY

    answers.return_value = False
    mock_status.side_effect = None
    await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=dhcp()
    )
    await hass.async_block_till_done()
    assert config_entry.data["host"] == NEW_HOST
    assert config_entry.state is ConfigEntryState.LOADED


@pytest.mark.parametrize(
    ("error", "attempts", "state"),
    [
        pytest.param(None, 1, ConfigEntryState.LOADED, id="loaded"),
        pytest.param(
            CannotConnect("login answered HTTP 503"),
            1,
            ConfigEntryState.SETUP_RETRY,
            id="busy",
        ),
        pytest.param(
            InvalidAuth("login rejected"),
            LOGIN_REJECTIONS_BEFORE_REAUTH,
            ConfigEntryState.SETUP_ERROR,
            id="login rejected",
        ),
    ],
)
async def test_dhcp_does_not_move_a_modem_that_still_answers(
    hass: HomeAssistant,
    mock_status: AsyncMock,
    answers: AsyncMock,
    config_entry,
    error: Exception | None,
    attempts: int,
    state: ConfigEntryState,
) -> None:
    """Another address for the MAC while the old one works: a second interface
    or a forged DHCP packet. The login must not go there."""
    mock_status.side_effect = error
    config_entry.add_to_hass(hass)
    for _ in range(attempts):
        await hass.config_entries.async_reload(config_entry.entry_id)
        await hass.async_block_till_done()
    assert config_entry.state is state

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=dhcp()
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    answers.assert_awaited_once()
    assert config_entry.data["host"] == HOST
    assert config_entry.title == f"Vigor {HOST}"


async def test_dhcp_no_entry_twice_when_an_old_entry_takes_the_mac(
    hass: HomeAssistant, mock_status: AsyncMock, legacy_entry
) -> None:
    """An entry keyed by host switches to the MAC while the discovery form is open."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=dhcp()
    )
    legacy_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(legacy_entry, unique_id=MAC)

    result = await hass.config_entries.flow.async_configure(result["flow_id"], LOGIN)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert hass.config_entries.async_entries(DOMAIN) == [legacy_entry]


async def test_dhcp_keeps_a_title_set_by_the_user(
    hass: HomeAssistant, mock_status: AsyncMock, answers: AsyncMock, config_entry
) -> None:
    answers.return_value = False
    config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(config_entry, title="Basement")
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=dhcp()
    )
    assert result["reason"] == "already_configured"
    assert config_entry.data["host"] == NEW_HOST
    assert config_entry.title == "Basement"


@pytest.mark.parametrize("host", [NEW_HOST, "vigor.lan"])
async def test_dhcp_leaves_the_address_alone(
    hass: HomeAssistant, mock_status: AsyncMock, config_entry, host: str
) -> None:
    """Same address, or a host name that keeps resolving: nothing to update."""
    config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        config_entry, data={**ENTRY_DATA, "host": host}
    )
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=dhcp()
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert config_entry.data["host"] == host
    assert config_entry.title == f"Vigor {HOST}"


async def test_dhcp_finds_an_entry_keyed_by_host(
    hass: HomeAssistant, mock_status: AsyncMock, legacy_entry
) -> None:
    """Until its next start, an entry from 1.0.x only matches by address."""
    legacy_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=dhcp(ip=HOST)
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_dhcp_ignored(hass: HomeAssistant, mock_status: AsyncMock) -> None:
    MockConfigEntry(
        domain=DOMAIN, unique_id=MAC, source=SOURCE_IGNORE, data={}
    ).add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=dhcp()
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


# Reauth


async def test_reauth_updates_password(
    hass: HomeAssistant, mock_status: AsyncMock, config_entry
) -> None:
    config_entry.add_to_hass(hass)
    result = await config_entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"username": "admin", "password": "new"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert config_entry.data == {**ENTRY_DATA, "password": "new"}
    assert config_entry.unique_id == MAC
    await _unload_after_reload(hass, config_entry)


@ERRORS
async def test_reauth_errors_recover(
    hass: HomeAssistant, mock_status: AsyncMock, config_entry, error, key
) -> None:
    config_entry.add_to_hass(hass)
    result = await config_entry.start_reauth_flow(hass)

    mock_status.side_effect = error
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"username": "admin", "password": "still-wrong"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": key}

    mock_status.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"username": "admin", "password": "new"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert config_entry.data["password"] == "new"
    await _unload_after_reload(hass, config_entry)


# Reconfigure


async def test_reconfigure_moves_to_a_new_address(
    hass: HomeAssistant, mock_status: AsyncMock, config_entry
) -> None:
    config_entry.add_to_hass(hass)
    result = await config_entry.start_reconfigure_flow(hass)
    assert result["step_id"] == "reconfigure"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": NEW_HOST, "ssl": True, "verify_ssl": False}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert config_entry.unique_id == MAC
    assert config_entry.title == f"Vigor {NEW_HOST}"
    assert config_entry.data == {**ENTRY_DATA, "host": NEW_HOST}
    await _unload_after_reload(hass, config_entry)


async def test_reconfigure_host_entry_switches_to_https(
    hass: HomeAssistant, mock_status: AsyncMock
) -> None:
    """An HTTP entry keyed by host moves to HTTPS and a new address, and to the MAC as unique ID."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=HOST,
        title=f"Vigor {HOST}",
        data={**ENTRY_DATA, "ssl": False},
    )
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    defaults = {str(key): key.default() for key in result["data_schema"].schema}
    assert defaults == {"host": HOST, "ssl": False, "verify_ssl": False}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": NEW_HOST, "ssl": True, "verify_ssl": False}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.unique_id == MAC
    assert entry.title == f"Vigor {NEW_HOST}"
    assert entry.data == {**ENTRY_DATA, "host": NEW_HOST}
    await _unload_after_reload(hass, entry)


@pytest.mark.parametrize(
    ("unique_id", "host", "expected"),
    [(MAC, NEW_HOST, MAC), (HOST, NEW_HOST, NEW_HOST), (HOST, HOST, HOST)],
)
async def test_reconfigure_without_dashboard(
    hass: HomeAssistant,
    mock_status: AsyncMock,
    dashboard,
    unique_id: str,
    host: str,
    expected: str,
) -> None:
    """No MAC to check: a MAC entry keeps it, an entry keyed by host follows the host."""
    dashboard["system"] = None
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=unique_id, data=dict(ENTRY_DATA), title=f"Vigor {HOST}"
    )
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": host, "ssl": True, "verify_ssl": False}
    )
    assert result["reason"] == "reconfigure_successful"
    assert entry.unique_id == expected
    assert entry.data["host"] == host
    await _unload_after_reload(hass, entry)


@ERRORS
async def test_reconfigure_errors_recover(
    hass: HomeAssistant, mock_status: AsyncMock, config_entry, error, key
) -> None:
    config_entry.add_to_hass(hass)
    result = await config_entry.start_reconfigure_flow(hass)
    user_input = {"host": NEW_HOST, "ssl": True, "verify_ssl": False}

    mock_status.side_effect = error
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": key}
    # The form keeps what the user typed.
    assert {str(k): k.default() for k in result["data_schema"].schema}[
        "host"
    ] == NEW_HOST

    mock_status.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert config_entry.data["host"] == NEW_HOST
    await _unload_after_reload(hass, config_entry)


async def test_reconfigure_rejects_another_modem(
    hass: HomeAssistant, mock_status: AsyncMock
) -> None:
    """The new address answers with another MAC: that is a new device, not this entry."""
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=OTHER_MAC, data=dict(ENTRY_DATA), title=f"Vigor {HOST}"
    )
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": NEW_HOST, "ssl": True, "verify_ssl": False}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_device"
    assert entry.data["host"] == HOST


async def test_reconfigure_rejects_other_entrys_host(
    hass: HomeAssistant, mock_status: AsyncMock, config_entry
) -> None:
    config_entry.add_to_hass(hass)
    other = MockConfigEntry(
        domain=DOMAIN, unique_id=OTHER_MAC, data={**config_entry.data, "host": NEW_HOST}
    )
    other.add_to_hass(hass)
    result = await other.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": HOST, "ssl": True, "verify_ssl": False}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    mock_status.assert_not_called()


async def test_reconfigure_rejects_other_entrys_modem(
    hass: HomeAssistant, mock_status: AsyncMock, config_entry
) -> None:
    """An entry keyed by host cannot take the MAC another entry already has."""
    config_entry.add_to_hass(hass)
    legacy = MockConfigEntry(
        domain=DOMAIN, unique_id=NEW_HOST, data={**ENTRY_DATA, "host": NEW_HOST}
    )
    legacy.add_to_hass(hass)
    result = await legacy.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": "vigor.lan", "ssl": True, "verify_ssl": False}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert legacy.unique_id == NEW_HOST


async def test_reconfigure_legacy_entry_replaces_an_ignored_discovery(
    hass: HomeAssistant, mock_status: AsyncMock, legacy_entry
) -> None:
    """The modem moved, its discovery was ignored, then the old entry is pointed there."""
    MockConfigEntry(
        domain=DOMAIN, unique_id=MAC, source=SOURCE_IGNORE, data={}
    ).add_to_hass(hass)
    legacy_entry.add_to_hass(hass)
    result = await legacy_entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": NEW_HOST, "ssl": True, "verify_ssl": False}
    )
    assert result["reason"] == "reconfigure_successful"
    assert legacy_entry.unique_id == MAC
    assert hass.config_entries.async_entries(DOMAIN, include_ignore=True) == [
        legacy_entry
    ]
    await _unload_after_reload(hass, legacy_entry)


@pytest.mark.parametrize(
    ("data", "scheme", "verify"),
    [
        pytest.param({"ssl": True, "verify_ssl": False}, "https", False, id="https"),
        pytest.param(
            {"ssl": True, "verify_ssl": True}, "https", True, id="https verified"
        ),
        pytest.param({}, "https", False, id="default"),
        pytest.param({"ssl": False}, "http", None, id="http"),
    ],
)
async def test_client_follows_ssl(
    hass: HomeAssistant, data: dict, scheme: str, verify: bool | None
) -> None:
    client = await async_create_client(
        hass,
        {"host": HOST, "username": "a", "password": "b", **data},
        auto_cleanup=False,
    )
    assert client._base == f"{scheme}://{HOST}"
    if verify is None:
        assert client._ssl is False
    else:
        context = client._ssl
        assert isinstance(context, ssl.SSLContext)
        # DrayOS 4.x needs legacy renegotiation; HA's shared contexts refuse it.
        assert context.options & ssl.OP_LEGACY_SERVER_CONNECT
        assert context.check_hostname is verify
        assert (context.verify_mode == ssl.CERT_REQUIRED) is verify
    await client.async_close()
