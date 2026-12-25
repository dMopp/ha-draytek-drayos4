"""VigorClient against a fake Vigor 165 on localhost.

The fake speaks the web UI as protocol.py describes it: a form login that
sets SESSION_ID_VIGOR, pages behind V2X00.cgi redirects that only render
after that redirect, and a logout. Pages are the redacted captures in
tests/fixtures/. The client comes from async_create_client, so the cookie jar
is the one the integration uses.
"""

from __future__ import annotations

import base64
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any
from unittest.mock import Mock, patch

from aiohttp import ClientConnectorError, ClientConnectorSSLError, web
from aiohttp.test_utils import TestServer
from homeassistant.core import HomeAssistant
import pytest

from custom_components.draytek_drayos4 import async_create_client
from custom_components.draytek_drayos4.api import (
    DASHBOARD_EVERY,
    CannotConnect,
    InvalidAuth,
    VigorClient,
)
from custom_components.draytek_drayos4.protocol import REBOOT_PATH

FIXTURES = Path(__file__).parents[1] / "fixtures"
COOKIE = "SESSION_ID_VIGOR"
PAGES = {
    "1": ("/doc/dashboard.htm", "dashboard_fw4_2_7.html"),
    "168": ("/doc/online1.sht", "physical_connection_fw4_2_7.html"),
    "2201": ("/doc/rebootsys.sht", "reboot_fw4_2_7.html"),
    "2356": ("/doc/dslstatus.sht", "dsl_status_showtime_fw4_2_7.html"),
}
# What the modem serves for a page opened without its V2X00.cgi redirect.
UNRENDERED = "<html><td>Line State:</td><td>Welcome Message</td></html>"


class FakeModem:
    def __init__(self) -> None:
        self.requests: list[str] = []
        self.sessions: dict[str, str] = {}  # cookie -> form token
        self.rendered: dict[str, str] = {}  # cookie -> fid of the last redirect
        self.logins = 0
        self.login_status = 302
        self.reboots: list[dict[str, str]] = []
        self.reboot_response: web.StreamResponse | None = None
        self.drop_reboot = False
        self.drop_root = False
        self.broken: set[str] = set()  # fids answered with an unusable page
        self.expire_on: str | None = None  # fid at which the session is dropped
        self.page_status = 200
        self.drop_logout = False

    def app(self) -> web.Application:
        app = web.Application()
        app.router.add_post("/cgi-bin/wlogin.cgi", self._login)
        app.router.add_get("/cgi-bin/wlogout.cgi", self._logout)
        app.router.add_get("/cgi-bin/V2X00.cgi", self._menu)
        app.router.add_get("/cgi-bin/cgidashboard.cgi", self._menu)
        app.router.add_get("/", self._root)
        app.router.add_get("/doc/MNatOp.htm", self._doc)
        app.router.add_post("/cgi-bin/reboot.cgi", self._reboot)
        for path, _fixture in PAGES.values():
            app.router.add_get(path, self._doc)
        return app

    def _session(self, request: web.Request, token: str | None = None) -> str | None:
        cookie = request.cookies.get(COOKIE)
        if cookie not in self.sessions:
            return None
        if token is not None and self.sessions[cookie] != token:
            return None
        return cookie

    @staticmethod
    def _redirect(location: str) -> web.Response:
        return web.Response(status=302, headers={"Location": location}, text="moved")

    async def _root(self, request: web.Request) -> web.StreamResponse:
        self.requests.append("root")
        if self.drop_root and request.transport is not None:
            request.transport.close()
        return self._redirect("/weblogin.htm")

    async def _login(self, request: web.Request) -> web.StreamResponse:
        self.requests.append("login")
        form = await request.post()
        if self.login_status != 302:
            return web.Response(status=self.login_status, text="busy")
        user = base64.b64decode(str(form["aa"])).decode()
        password = base64.b64decode(str(form["ab"])).decode()
        if (user, password) != ("admin", "secret"):
            return self._redirect("/weblogin.htm")
        self.logins += 1
        cookie = f"s{self.logins}"
        self.sessions[cookie] = str(form["sFormAuthStr"])
        response = self._redirect("/")
        response.set_cookie(COOKIE, cookie)
        return response

    async def _logout(self, request: web.Request) -> web.StreamResponse:
        self.requests.append("logout")
        if self.drop_logout and request.transport is not None:
            request.transport.close()
        if (
            cookie := self._session(request, request.query.get("sFormAuthStr"))
        ) is not None:
            del self.sessions[cookie]
        return self._redirect("/weblogin.htm")

    async def _menu(self, request: web.Request) -> web.StreamResponse:
        fid = request.query["fid"]
        dashboard = request.path == "/cgi-bin/cgidashboard.cgi"
        self.requests.append("dashboard" if dashboard else f"page {fid}")
        if fid == self.expire_on:
            self.sessions.clear()
        cookie = self._session(request, request.query.get("sFormAuthStr"))
        if cookie is None:
            return self._redirect("/weblogin.htm")
        if (fid == "1") != dashboard:
            # Like the modem: V2X00.cgi with fid 1 opens the NAT page.
            return self._redirect("/doc/MNatOp.htm")
        self.rendered[cookie] = fid
        return self._redirect(PAGES[fid][0])

    async def _doc(self, request: web.Request) -> web.StreamResponse:
        cookie = self._session(request)
        if cookie is None:
            return self._redirect("/weblogin.htm")
        fid = self.rendered.pop(cookie, None)
        if (
            fid is None
            or fid not in PAGES
            or PAGES[fid][0] != request.path
            or fid in self.broken
        ):
            return web.Response(text=UNRENDERED, content_type="text/html")
        page = (FIXTURES / PAGES[fid][1]).read_text(encoding="latin-1")
        return web.Response(
            status=self.page_status,
            body=page.encode("latin-1"),
            content_type="text/html",
            charset="iso-8859-1",
        )

    async def _reboot(self, request: web.Request) -> web.StreamResponse:
        self.requests.append("reboot")
        form = await request.post()
        if self._session(request, str(form.get("sFormAuthStr"))) is None:
            return self._redirect("/weblogin.htm")
        self.reboots.append({key: str(value) for key, value in form.items()})
        if self.drop_reboot and request.transport is not None:
            request.transport.close()
        if self.reboot_response is not None:
            return self.reboot_response
        return web.Response(text="<html>rebooting</html>", content_type="text/html")


@pytest.fixture(autouse=True)
def allow_sockets(socket_enabled: None) -> None:
    """The fake modem listens on 127.0.0.1, which needs real sockets."""


@pytest.fixture
async def modem() -> AsyncGenerator[tuple[FakeModem, TestServer]]:
    fake = FakeModem()
    server = TestServer(fake.app(), host="127.0.0.1")
    await server.start_server()
    yield fake, server
    await server.close()


async def _client(
    hass: HomeAssistant, server: TestServer, password: str = "secret"
) -> VigorClient:
    data: dict[str, Any] = {
        "host": f"127.0.0.1:{server.port}",
        "ssl": False,
        "username": "admin",
        "password": password,
    }
    return await async_create_client(hass, data, auto_cleanup=False)


async def test_status(hass: HomeAssistant, modem: tuple[FakeModem, TestServer]) -> None:
    fake, server = modem
    client = await _client(hass, server)
    dsl, system = await client.async_get_status()
    await client.async_close()

    assert dsl.status == "SHOWTIME"
    assert dsl.stream["Actual Rate"] == (100004, 40008)
    assert system is not None
    assert (system.model, system.firmware, system.mac) == (
        "Vigor165",
        "4.2.7_MDM2",
        "00-1D-AA-00-00-01",
    )
    # The uptimes come from the physical connection page of this poll.
    assert (system.uptime, system.line_uptime) == (54923, 54800)
    assert system.ports == {"LAN1": True, "LAN2": False}
    assert fake.requests == ["login", "page 2356", "dashboard", "page 168", "logout"]
    assert fake.sessions == {}


async def test_dashboard_only_every_few_polls(
    hass: HomeAssistant, modem: tuple[FakeModem, TestServer]
) -> None:
    fake, server = modem
    client = await _client(hass, server)
    for _ in range(DASHBOARD_EVERY + 1):
        _dsl, system = await client.async_get_status()
        assert system is not None
        assert system.model == "Vigor165"
    await client.async_close()
    assert fake.requests.count("dashboard") == 2
    assert fake.requests.count("page 2356") == DASHBOARD_EVERY + 1
    assert fake.logins == DASHBOARD_EVERY + 1
    assert fake.sessions == {}


async def test_wrong_password(
    hass: HomeAssistant, modem: tuple[FakeModem, TestServer]
) -> None:
    fake, server = modem
    client = await _client(hass, server, password="wrong")
    with pytest.raises(InvalidAuth):
        await client.async_get_status()
    await client.async_close()
    assert fake.requests == ["login"]


async def test_login_not_redirected(
    hass: HomeAssistant, modem: tuple[FakeModem, TestServer]
) -> None:
    fake, server = modem
    fake.login_status = 503
    client = await _client(hass, server)
    with pytest.raises(CannotConnect, match="HTTP 503"):
        await client.async_get_status()
    await client.async_close()


async def test_session_lost_during_poll(
    hass: HomeAssistant, modem: tuple[FakeModem, TestServer]
) -> None:
    fake, server = modem
    fake.expire_on = "2356"
    client = await _client(hass, server)
    with pytest.raises(CannotConnect, match="weblogin"):
        await client.async_get_status()
    await client.async_close()
    assert fake.requests[-1] == "logout"


async def test_unrendered_dsl_page(
    hass: HomeAssistant, modem: tuple[FakeModem, TestServer]
) -> None:
    fake, server = modem
    fake.broken.add("2356")
    client = await _client(hass, server)
    with pytest.raises(CannotConnect, match="page 2356"):
        await client.async_get_status()
    await client.async_close()
    assert fake.sessions == {}


async def test_page_error(
    hass: HomeAssistant, modem: tuple[FakeModem, TestServer]
) -> None:
    fake, server = modem
    fake.page_status = 500
    client = await _client(hass, server)
    with pytest.raises(CannotConnect, match="page 2356 answered HTTP 500"):
        await client.async_get_status()
    await client.async_close()
    assert fake.requests[-1] == "logout"


async def test_failed_logout_keeps_the_values(
    hass: HomeAssistant, modem: tuple[FakeModem, TestServer]
) -> None:
    fake, server = modem
    fake.drop_logout = True
    client = await _client(hass, server)
    dsl, _system = await client.async_get_status()
    await client.async_close()
    assert dsl.status == "SHOWTIME"


async def test_without_dashboard(
    hass: HomeAssistant, modem: tuple[FakeModem, TestServer]
) -> None:
    fake, server = modem
    fake.broken.add("1")
    client = await _client(hass, server)
    dsl, system = await client.async_get_status()
    await client.async_close()
    assert dsl.status == "SHOWTIME"
    assert system is not None
    assert system.model is None
    assert (system.uptime, system.line_uptime) == (54923, 54800)


async def test_without_physical_connection(
    hass: HomeAssistant, modem: tuple[FakeModem, TestServer]
) -> None:
    fake, server = modem
    fake.broken.add("168")
    client = await _client(hass, server)
    _dsl, system = await client.async_get_status()
    await client.async_close()
    assert system is not None
    assert system.model == "Vigor165"
    # Unknown rather than an hour-old value from the dashboard.
    assert (system.uptime, system.line_uptime) == (None, None)


async def test_failed_dashboard_waits_for_its_turn(
    hass: HomeAssistant, modem: tuple[FakeModem, TestServer]
) -> None:
    fake, server = modem
    fake.broken.add("1")
    client = await _client(hass, server)
    for _ in range(DASHBOARD_EVERY + 1):
        await client.async_get_status()
    await client.async_close()
    assert fake.requests.count("dashboard") == 2


async def test_reboot_reads_the_dashboard_again(
    hass: HomeAssistant, modem: tuple[FakeModem, TestServer]
) -> None:
    fake, server = modem
    client = await _client(hass, server)
    await client.async_get_status()
    await client.async_reboot()
    await client.async_get_status()
    await client.async_close()
    assert fake.requests.count("dashboard") == 2


async def test_without_dashboard_and_physical_connection(
    hass: HomeAssistant, modem: tuple[FakeModem, TestServer]
) -> None:
    fake, server = modem
    fake.broken |= {"1", "168"}
    client = await _client(hass, server)
    dsl, system = await client.async_get_status()
    await client.async_close()
    assert dsl.status == "SHOWTIME"
    assert system is None


async def test_unreachable(
    hass: HomeAssistant, modem: tuple[FakeModem, TestServer]
) -> None:
    _fake, server = modem
    client = await _client(hass, server)
    await server.close()
    with pytest.raises(CannotConnect):
        await client.async_get_status()
    await client.async_close()


async def test_answers(
    hass: HomeAssistant, modem: tuple[FakeModem, TestServer]
) -> None:
    fake, server = modem
    client = await _client(hass, server, password="wrong")
    assert await client.async_answers()
    await server.close()
    assert not await client.async_answers()
    await client.async_close()
    # It never logs in.
    assert fake.requests == ["root"]


async def test_dropped_connection_is_an_answer(
    hass: HomeAssistant, modem: tuple[FakeModem, TestServer]
) -> None:
    fake, server = modem
    fake.drop_root = True
    client = await _client(hass, server)
    assert await client.async_answers()
    await client.async_close()


@pytest.mark.parametrize(
    ("error", "answers"),
    [
        pytest.param(
            ClientConnectorSSLError(Mock(), OSError("handshake")), True, id="tls"
        ),
        pytest.param(
            ClientConnectorError(Mock(), OSError("no route")), False, id="unreachable"
        ),
        pytest.param(TimeoutError(), False, id="timeout"),
    ],
)
async def test_answers_by_error(
    hass: HomeAssistant,
    modem: tuple[FakeModem, TestServer],
    error: Exception,
    answers: bool,
) -> None:
    _fake, server = modem
    client = await _client(hass, server)
    with patch.object(client._session, "request", side_effect=error):
        assert await client.async_answers() is answers
    await client.async_close()


async def test_reboot(hass: HomeAssistant, modem: tuple[FakeModem, TestServer]) -> None:
    fake, server = modem
    client = await _client(hass, server)
    await client.async_reboot()
    await client.async_close()
    [form] = fake.reboots
    assert form["sReboot"] == "Current"
    assert [form[f"nSch{idx}"] for idx in range(1, 5)] == ["0", "0", "0", "0"]
    assert fake.requests == ["login", "page 2201", "reboot"]


async def test_reboot_rejected(
    hass: HomeAssistant, modem: tuple[FakeModem, TestServer]
) -> None:
    fake, server = modem
    fake.reboot_response = web.Response(status=500, text="no")
    client = await _client(hass, server)
    with pytest.raises(CannotConnect, match="reboot not accepted"):
        await client.async_reboot()
    await client.async_close()
    assert fake.requests[-1] == "logout"


async def test_reboot_connection_dropped(
    hass: HomeAssistant, modem: tuple[FakeModem, TestServer]
) -> None:
    """A modem that goes down before it answers has most likely taken the request."""
    fake, server = modem
    fake.drop_reboot = True
    client = await _client(hass, server)
    await client.async_reboot()
    await client.async_close()
    assert len(fake.reboots) == 1


async def test_reboot_not_sent(
    hass: HomeAssistant, modem: tuple[FakeModem, TestServer]
) -> None:
    """No connection for the reboot request: the modem never got it."""
    fake, server = modem
    client = await _client(hass, server)
    refused = ClientConnectorError(Mock(), ConnectionRefusedError())
    request = client._session.request

    def refuse_reboot(method: str, url: str, **kwargs: Any) -> Any:
        if url.endswith(REBOOT_PATH):
            raise refused
        return request(method, url, **kwargs)

    with (
        patch.object(client._session, "request", refuse_reboot),
        pytest.raises(CannotConnect),
    ):
        await client.async_reboot()
    await client.async_close()
    assert fake.reboots == []


async def test_reboot_page_unusable(
    hass: HomeAssistant, modem: tuple[FakeModem, TestServer]
) -> None:
    fake, server = modem
    fake.broken.add("2201")
    client = await _client(hass, server)
    with pytest.raises(CannotConnect, match="reboot page"):
        await client.async_reboot()
    await client.async_close()
    assert fake.reboots == []
    assert fake.requests[-1] == "logout"
