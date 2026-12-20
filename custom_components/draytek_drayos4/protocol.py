"""Web UI of a DrayTek Vigor with DrayOS 4.x: requests and HTML parsing.

Pure functions only - no Home Assistant, no aiohttp - so tests/test_protocol.py
runs without either. Found against a Vigor 165, firmware 4.2.7_MDM2, on
2026-12-20 (tests/fixtures/*_fw4_2_7.html):

* Login: POST form to /cgi-bin/wlogin.cgi with aa = base64(user),
  ab = base64(password) and sFormAuthStr, a random string the client picks.
  The modem answers 302 to "/" with the cookie SESSION_ID_VIGOR, or 302 to
  /weblogin.htm on a wrong login.
* That string is the session's form token: every page and form wants it as
  sFormAuthStr, and a request without a valid session is sent to
  /weblogin.htm.
* Pages are opened through /cgi-bin/V2X00.cgi?sFormAuthStr=...&fid=N, which
  answers 302 to the page itself (/doc/...). Requesting the page directly
  skips the server-side template step and returns garbage.
* Logout: GET /cgi-bin/wlogout.cgi?sFormAuthStr=...
* Values sit in HTML tables, some only as literals in inline scripts
  (if('3'==3)document.write("VDSL2")). Pages are latin-1.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
import html
import re
import secrets
from typing import Any

LOGIN_PATH = "/cgi-bin/wlogin.cgi"
LOGOUT_PATH = "/cgi-bin/wlogout.cgi"
PAGE_PATH = "/cgi-bin/V2X00.cgi"
# The dashboard has its own redirect; V2X00.cgi with its fid opens the NAT page.
DASHBOARD_PATH = "/cgi-bin/cgidashboard.cgi"
REBOOT_PATH = "/cgi-bin/reboot.cgi"
LOGIN_PAGE = "weblogin"
TOKEN_FIELD = "sFormAuthStr"  # noqa: S105 - form field name, not a secret
ENCODING = "latin-1"

FID_DASHBOARD = "1"
FID_PHYSICAL = "168"
FID_REBOOT = "2201"
FID_DSL = "2356"

# The alphabet and length the web UI uses for its own token.
_TOKEN_CHARS = "ABCDEFGHJKMNPQRSTWXYZabcdefhijkmnprstwxyz2345678"  # noqa: S105 - alphabet of the form token, not a secret
TOKEN_LENGTH = 15

# Never anything else: the same form reboots into factory defaults with
# sReboot=Default.
REBOOT_CURRENT = "Current"
REBOOT_SCHEDULES = 4


class ProtocolError(Exception):
    """A page could not be parsed."""


def new_token() -> str:
    return "".join(secrets.choice(_TOKEN_CHARS) for _ in range(TOKEN_LENGTH))


def _b64(value: str) -> str:
    return base64.b64encode(value.encode()).decode()


def login_form(username: str, password: str, token: str) -> dict[str, str]:
    return {"aa": _b64(username), "ab": _b64(password), TOKEN_FIELD: token}


def page_request(fid: str, token: str) -> tuple[str, dict[str, str]]:
    """Path and query that open a page through its menu redirect."""
    path = DASHBOARD_PATH if fid == FID_DASHBOARD else PAGE_PATH
    return path, {TOKEN_FIELD: token, "fid": fid}


def is_login_redirect(location: str) -> bool:
    return LOGIN_PAGE in location


def reboot_form(page: str, token: str) -> dict[str, str]:
    """What the web UI posts for "Reboot Now" with the current configuration.

    The form also carries the auto-reboot schedule (nSch1..4); they are sent
    back as the page has them, so the reboot does not clear the schedule.
    """
    schedule = re.search(r"var aryTimeSch=\[([^\]]*)\]", page)
    if schedule is None:
        raise ProtocolError("reboot page has no schedule")
    values = re.findall(r"'(\d+)'", schedule.group(1))
    if len(values) != REBOOT_SCHEDULES:
        raise ProtocolError("reboot schedule has an unexpected length")
    form = {"sReboot": REBOOT_CURRENT, "submitbnt": "Reboot Now"}
    form |= {f"nSch{idx}": value for idx, value in enumerate(values, start=1)}
    form |= {"fid": "0", "webchange": "0", TOKEN_FIELD: token}
    return form


@dataclass
class DslStatus:
    status: str | None = None
    mode: str | None = None
    profile: str | None = None
    dsl_version: str | None = None
    # Pairs of downstream and upstream values; rates in kbit/s, margins in dB.
    stream: dict[str, tuple[Any, Any]] = field(default_factory=dict)
    # (near end, far end); counters, seconds, dB or bool for ON/OFF
    end: dict[str, tuple[Any, Any]] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class SystemStatus:
    model: str | None = None
    firmware: str | None = None
    mac: str | None = None
    uptime: int | None = None  # seconds since boot
    line_uptime: int | None = None  # seconds since the last DSL sync
    # LAN port name ("LAN1") -> link up
    ports: dict[str, bool] = field(default_factory=dict)


_SCRIPT = re.compile(r"<script[^>]*>(.*?)</script[^>]*>", re.DOTALL | re.IGNORECASE)
_SCRIPT_LITERAL = re.compile(r"if\('([^']*)'==")
_TAG = re.compile(r"<[^>]+>")
# Innermost rows only: an outer row that encloses a table is skipped.
_ROW = re.compile(r"<tr[^>]*>((?:(?!<tr).)*?)</tr>", re.DOTALL | re.IGNORECASE)
_CELL = re.compile(r"<td[^>]*>(.*?)</td>", re.DOTALL | re.IGNORECASE)
_TYPES = {"1": "ADSL2/2+", "3": "VDSL2"}
_OPTION = {"ON": True, "OFF": False, "1": True, "0": False}
_UNITS = {"Kbps", "dB", "s", ""}
# Labels of the line statistics whose cells are not plain numbers.
_TEXT_ROWS = {"Path Mode"}
_OPTION_ROWS = {"Trellis", "Bitswap"}
_SKIP_ROWS = {"Actual PSD"}  # the modem prints it garbled ("5. 4", "-3.-4")


def _script_literal(match: re.Match[str]) -> str:
    literal = _SCRIPT_LITERAL.search(match.group(1))
    return literal.group(1) if literal else ""


def _clean(cell: str) -> str:
    """Cell text; an inline script stands for the literal it tests."""
    text = _SCRIPT.sub(_script_literal, cell)
    text = html.unescape(_TAG.sub("", text)).replace("\xa0", " ")
    return " ".join(text.split())


def _rows(page: str) -> list[list[str]]:
    rows = []
    for row in _ROW.findall(page):
        cells = [_clean(cell) for cell in _CELL.findall(row)]
        if any(cells):
            rows.append(cells)
    return rows


def _number(value: str) -> int | float | None:
    try:
        number = float(value)
    except ValueError:
        return None
    return int(number) if number.is_integer() else number


def _pair(cells: list[str]) -> tuple[str, str] | None:
    values = [cell for cell in cells if cell not in _UNITS]
    return (values[0], values[1]) if len(values) == 2 else None


def parse_dsl_status(page: str) -> DslStatus:
    """Diagnostics >> DSL Status (fid 2356)."""
    info: dict[str, str] = {}
    stream: dict[str, tuple[Any, Any]] = {}
    end: dict[str, tuple[Any, Any]] = {}
    section: dict[str, tuple[Any, Any]] | None = None
    prefix = ""  # the ATU-C block repeats the ATU-R labels
    for cells in _rows(page):
        # Rows start with empty indent cells; header rows have nothing else
        # before their column names.
        row = cells
        while not row[0]:
            row = row[1:]
        label, rest = row[0], row[1:]
        if label == "ATU-C Information":
            prefix = "ATU-C "
            continue
        if label.endswith(":") and rest:
            info.setdefault(prefix + label[:-1], rest[0])
            continue
        if label.startswith("Downstream"):
            section = stream
            continue
        if label.startswith("Near End"):
            section = end
            continue
        if section is None or label in _SKIP_ROWS or (pair := _pair(rest)) is None:
            continue
        if label in _TEXT_ROWS:
            section[label] = pair
        elif label in _OPTION_ROWS:
            section[label] = (_OPTION.get(pair[0]), _OPTION.get(pair[1]))
        else:
            section[label] = (_number(pair[0]), _number(pair[1]))

    if not info.get("Line State"):
        raise ProtocolError("DSL status page has no line state")
    return DslStatus(
        status=info["Line State"],
        mode=_TYPES.get(info.get("Type", "")),
        profile=info.get("Running Mode") or None,
        dsl_version=info.get("Firmware") or None,
        stream=stream,
        end=end,
        raw=info,
    )


# The modem does not always pad minutes and seconds, e.g. "15:31:4".
_HMS = re.compile(r"(?:(\d+)\s*d[a-z]*\s*)?(\d+):(\d{1,2}):(\d{1,2})", re.IGNORECASE)


def parse_duration(value: str | None) -> int | None:
    """'15:13:20' -> 54800 seconds, '2d 01:00:00' -> 176400; anything else -> None."""
    if value is None or (match := _HMS.fullmatch(value.strip())) is None:
        return None
    days, hours, minutes, seconds = (int(part or 0) for part in match.groups())
    return ((days * 24 + hours) * 60 + minutes) * 60 + seconds


_SYSTEM_UPTIME = re.compile(r"System Uptime:(?:&nbsp;|\s)*([^<]+)<")
_LINE_UPTIME = re.compile(r'class="?sDslSync"?>\s*<font[^>]*>([^<]*)</font>')


def parse_physical_connection(page: str) -> tuple[int | None, int | None]:
    """Online Status >> Physical Connection (fid 168): system and DSL uptime in seconds."""
    system = _SYSTEM_UPTIME.search(page)
    if system is None:
        raise ProtocolError("physical connection page has no system uptime")
    line = _LINE_UPTIME.search(page)
    return parse_duration(system.group(1)), parse_duration(
        line.group(1) if line else None
    )


_MODEL = re.compile(
    r"if\('(\d+)'=='0'\)document\.write\(TR\(\"([^\"]+)\"\)\);else document\.write\(TR\(\"([^\"]+)\"\)\)"
)


def _labelled(page: str, label: str) -> str | None:
    match = re.search(
        re.escape(label) + r"(?:\"\))?\+?'?</td><td[^>]*>(?:&nbsp;)*([^<]*)<", page
    )
    if match is None:
        return None
    return html.unescape(match.group(1)).strip() or None


def parse_dashboard(page: str) -> SystemStatus:
    """Dashboard (fid 1): model, firmware, LAN MAC and LAN port links.

    Its uptime is left out: the physical connection page has it on every poll.
    """
    model = None
    if (match := _MODEL.search(page)) is not None:
        model = match.group(2) if match.group(1) == "0" else match.group(3)
    firmware = _labelled(page, "Firmware Version")
    if model is None and firmware is None:
        raise ProtocolError("dashboard has neither model nor firmware")
    ports: dict[str, bool] = {}
    if (status := re.search(r"var lanportStatus=\[([^\]]*)\]", page)) is not None:
        for idx, link in enumerate(re.findall(r"\d+", status.group(1)), start=1):
            ports[f"LAN{idx}"] = link != "0"
    return SystemStatus(
        model=model,
        firmware=firmware,
        mac=_labelled(page, 'TR("LAN MAC Address'),
        ports=ports,
    )
