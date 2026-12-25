"""protocol.py against pages of a Vigor 165 (firmware 4.2.7_MDM2) - no Home Assistant needed.

The fixtures are real pages with invented line values, MAC and addresses.
"""

from __future__ import annotations

import base64
from pathlib import Path
import re

import pytest

from custom_components.draytek_drayos4.protocol import (
    REBOOT_CURRENT,
    TOKEN_FIELD,
    TOKEN_LENGTH,
    ProtocolError,
    _clean,
    is_login_redirect,
    login_form,
    new_token,
    page_request,
    parse_dashboard,
    parse_dsl_status,
    parse_duration,
    parse_physical_connection,
    reboot_form,
)

FIXTURES = Path(__file__).parent / "fixtures"


def _page(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="latin-1")


DSL = _page("dsl_status_showtime_fw4_2_7.html")
PHYSICAL = _page("physical_connection_fw4_2_7.html")
DASHBOARD = _page("dashboard_fw4_2_7.html")
REBOOT = _page("reboot_fw4_2_7.html")


@pytest.mark.parametrize("page", [DSL, PHYSICAL, DASHBOARD, REBOOT])
def test_fixtures_hide_the_mac(page: str) -> None:
    """The modem also prints pieces of its MAC as 32-bit numbers in aryBwType."""
    numbers = re.findall(r'"(\d{9,10})"', page)
    text = b"".join(int(number).to_bytes(4) for number in numbers).decode()
    assert "00-1D-AA-00-00-01".startswith(text)


def test_login_form_encodes_credentials() -> None:
    form = login_form("admin", "pä:ss", "TOKEN")
    assert base64.b64decode(form["aa"]) == b"admin"
    assert base64.b64decode(form["ab"]).decode() == "pä:ss"
    assert form[TOKEN_FIELD] == "TOKEN"


def test_new_token() -> None:
    token = new_token()
    assert len(token) == TOKEN_LENGTH
    assert token.isalnum()
    assert token != new_token()


@pytest.mark.parametrize(
    ("fid", "path"),
    [("2356", "/cgi-bin/V2X00.cgi"), ("1", "/cgi-bin/cgidashboard.cgi")],
)
def test_page_request(fid: str, path: str) -> None:
    assert page_request(fid, "T") == (path, {TOKEN_FIELD: "T", "fid": fid})


@pytest.mark.parametrize(
    ("location", "expected"),
    [("/weblogin.htm", True), ("/", False), ("/doc/dslstatus.sht", False)],
)
def test_is_login_redirect(location: str, expected: bool) -> None:
    assert is_login_redirect(location) is expected


def test_dsl_status_info() -> None:
    status = parse_dsl_status(DSL)
    assert status.status == "SHOWTIME"
    assert status.mode == "VDSL2"
    assert status.profile == "17A"
    assert status.dsl_version == "08-0B-02-08-01-07"
    # ATU-C repeats "Vendor ID"; the ATU-R value is kept.
    assert status.raw["Vendor ID"] == "00000000 00000000"
    assert status.raw["ATU-C Vendor ID"].endswith("[XXXX]")
    assert status.raw["Power Mngt Mode"] == "DSL_G997_PMS_L0"


def test_dsl_status_stream() -> None:
    stream = parse_dsl_status(DSL).stream
    assert stream["Actual Rate"] == (100004, 40008)
    assert stream["Attainable Rate"] == (116512, 46720)
    assert stream["Interleave Depth"] == (1, 1)
    assert stream["Path Mode"] == ("Fast", "Fast")
    assert "Actual PSD" not in stream


def test_dsl_status_snr_margin_per_end() -> None:
    status = parse_dsl_status(DSL)
    assert status.end["SNR Margin"] == (9, 12)
    assert "SNR Margin" not in status.stream


def test_dsl_status_end() -> None:
    end = parse_dsl_status(DSL).end
    assert end["Attenuation"] == (8, 5)
    assert end["CRC"] == (3, 41)
    assert end["ES"] == (2, 17)
    assert end["SES"] == (1, 6)
    assert end["UAS"] == (77, 430)
    assert end["LOS Failure"] == (0, 0)
    assert end["Trellis"] == (True, True)
    assert end["Bitswap"] == (True, True)
    assert end["ReTx"] == (1, 1)


def test_dsl_status_not_synced() -> None:
    page = DSL.replace("<td>SHOWTIME</td>", "<td>READY</td>").replace(
        "if('3'==3)", "if(''==3)"
    )
    status = parse_dsl_status(page)
    assert status.status == "READY"
    assert status.mode is None


@pytest.mark.parametrize(
    "page",
    [
        pytest.param("", id="empty"),
        pytest.param("<html>Welcome Message</html>", id="template not filled"),
        pytest.param(DSL.replace("<td>SHOWTIME</td>", "<td></td>"), id="no line state"),
    ],
)
def test_dsl_status_garbage(page: str) -> None:
    with pytest.raises(ProtocolError):
        parse_dsl_status(page)


@pytest.mark.parametrize(
    "end_tag", ["</script>", "</script >", "</SCRIPT\n>", "</script\t\n bar>"]
)
def test_clean_takes_the_script_literal(end_tag: str) -> None:
    cell = f"<script>if('3'==3)document.write(\"VDSL2\"){end_tag} kbps"
    assert _clean(cell) == "3 kbps"


def test_dsl_status_odd_cells() -> None:
    page = DSL.replace("<font color=green>3</font>", "<font color=green>n/a</font>", 1)
    assert parse_dsl_status(page).end["CRC"] == (None, 41)


@pytest.mark.parametrize(
    ("value", "seconds"),
    [
        ("15:13:20", 54800),
        ("0:00:05", 5),
        ("15:31:4", 55864),
        ("15:3:04", 54184),
        ("2d 01:00:00", 176400),
        ("3 days 00:00:01", 259201),
        (" 15:13:20 ", 54800),
        ("---", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_duration(value: str | None, seconds: int | None) -> None:
    assert parse_duration(value) == seconds


def test_physical_connection() -> None:
    assert parse_physical_connection(PHYSICAL) == (54923, 54800)


def test_physical_connection_without_dsl_uptime() -> None:
    page = PHYSICAL.replace('class="sDslSync"', 'class="x"')
    assert parse_physical_connection(page) == (54923, None)


def test_physical_connection_garbage() -> None:
    with pytest.raises(ProtocolError):
        parse_physical_connection("<html></html>")


def test_dashboard() -> None:
    system = parse_dashboard(DASHBOARD)
    assert system.model == "Vigor165"
    assert system.firmware == "4.2.7_MDM2"
    assert system.mac == "00-1D-AA-00-00-01"
    # The uptime comes from the physical connection page.
    assert (system.uptime, system.line_uptime) == (None, None)
    assert system.ports == {"LAN1": True, "LAN2": False}


def test_dashboard_vigor166() -> None:
    page = DASHBOARD.replace(
        "if('0'=='0')document.write(TR(\"Vigor165\"))",
        "if('1'=='0')document.write(TR(\"Vigor165\"))",
    )
    assert parse_dashboard(page).model == "Vigor166"


def test_dashboard_without_ports() -> None:
    page = DASHBOARD.replace("var lanportStatus=[1,0]", "var other=[1,0]")
    assert parse_dashboard(page).ports == {}


def test_dashboard_garbage() -> None:
    with pytest.raises(ProtocolError):
        parse_dashboard("<html></html>")


def test_reboot_form_keeps_configuration_and_schedule() -> None:
    form = reboot_form(REBOOT, "TOKEN")
    assert form == {
        "sReboot": REBOOT_CURRENT,
        "submitbnt": "Reboot Now",
        "nSch1": "0",
        "nSch2": "0",
        "nSch3": "0",
        "nSch4": "0",
        "fid": "0",
        "webchange": "0",
        TOKEN_FIELD: "TOKEN",
    }


def test_reboot_form_never_factory_defaults() -> None:
    # The page offers both; the form must only ever carry the current configuration.
    assert "value=Default" in REBOOT
    assert reboot_form(REBOOT, "T")["sReboot"] == "Current"


@pytest.mark.parametrize(
    "page",
    [
        pytest.param("<html></html>", id="no schedule"),
        pytest.param("var aryTimeSch=['0', '0']", id="short schedule"),
    ],
)
def test_reboot_form_garbage(page: str) -> None:
    with pytest.raises(ProtocolError):
        reboot_form(page, "T")
