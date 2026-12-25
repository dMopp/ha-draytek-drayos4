"""Async client for the DrayOS 4.x web UI of a DrayTek Vigor."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from http import HTTPStatus
import logging
import ssl

import aiohttp

from .protocol import (
    ENCODING,
    FID_DASHBOARD,
    FID_DSL,
    FID_PHYSICAL,
    FID_REBOOT,
    LOGIN_PATH,
    LOGOUT_PATH,
    REBOOT_PATH,
    TOKEN_FIELD,
    DslStatus,
    ProtocolError,
    SystemStatus,
    is_login_redirect,
    login_form,
    new_token,
    page_request,
    parse_dashboard,
    parse_dsl_status,
    parse_physical_connection,
    reboot_form,
)

_LOGGER = logging.getLogger(__name__)
# The modem takes about 12 s to answer the DSL status redirect.
TIMEOUT = aiohttp.ClientTimeout(total=60)
# Logout is best effort; never hold up a poll or unload for long.
LOGOUT_TIMEOUT = aiohttp.ClientTimeout(total=5)
# The dashboard is large and only gives model, firmware, MAC and the LAN port
# links; it is read on the first poll and then on every this many polls.
DASHBOARD_EVERY = 12


class VigorError(Exception):
    """Base error."""


class CannotConnect(VigorError):
    """Modem not reachable, or it answered something unexpected."""


class InvalidAuth(VigorError):
    """Login rejected."""


class VigorClient:
    """Reads the modem's web pages; each poll is one login, a few pages and a logout.

    A web session on DrayOS times out after a few minutes of no use, which
    is shorter than the poll interval, and the modem allows only one at a
    time, so no session is kept between polls.
    """

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str,
        username: str,
        password: str,
        ssl_context: ssl.SSLContext | None = None,
    ) -> None:
        self._session = session
        self._base = f"{'https' if ssl_context else 'http'}://{host}"
        # None for plain HTTP; aiohttp's own default would be the verifying context.
        self._ssl: ssl.SSLContext | bool = ssl_context or False
        self._username = username
        self._password = password
        self._token = ""
        self._lock = asyncio.Lock()
        self._dashboard: SystemStatus | None = None
        self._polls = 0

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
        data: dict[str, str] | None = None,
        timeout: aiohttp.ClientTimeout = TIMEOUT,  # noqa: ASYNC109 - passed on to aiohttp
    ) -> tuple[int, str, str]:
        """Status, Location header and body; redirects are not followed."""
        try:
            async with self._session.request(
                method,
                self._base + path,
                params=params,
                data=data,
                ssl=self._ssl,
                timeout=timeout,
                allow_redirects=False,
            ) as resp:
                body = await resp.text(encoding=ENCODING)
                return resp.status, resp.headers.get("Location", ""), body
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise CannotConnect(f"{self._base}{path}: {err}") from err

    async def _login(self) -> None:
        token = new_token()
        status, location, _body = await self._request(
            "POST", LOGIN_PATH, data=login_form(self._username, self._password, token)
        )
        if status != HTTPStatus.FOUND:
            raise CannotConnect(f"login answered HTTP {status}")
        if is_login_redirect(location):
            # The modem does not say why (wrong login, too many sessions).
            raise InvalidAuth("login rejected")
        self._token = token

    async def _logout(self) -> None:
        if not self._token:
            return
        try:
            await self._request(
                "GET",
                LOGOUT_PATH,
                params={TOKEN_FIELD: self._token},
                timeout=LOGOUT_TIMEOUT,
            )
        except CannotConnect as err:
            _LOGGER.debug("Logout failed: %s", err)
        self._forget_session()

    def _forget_session(self) -> None:
        self._token = ""
        self._session.cookie_jar.clear()

    @asynccontextmanager
    async def _logged_in(self) -> AsyncIterator[None]:
        async with self._lock:
            await self._login()
            try:
                yield
            finally:
                await self._logout()

    async def _page(self, fid: str) -> str:
        """A page through the menu's redirect, so the modem fills in its template."""
        path, query = page_request(fid, self._token)
        status, location, _body = await self._request("GET", path, params=query)
        if status != HTTPStatus.FOUND or not location or is_login_redirect(location):
            raise CannotConnect(
                f"page {fid} answered HTTP {status} ({location or 'no redirect'})"
            )
        status, location, body = await self._request(
            "GET", location if location.startswith("/") else f"/{location}"
        )
        if status != HTTPStatus.OK:
            raise CannotConnect(f"page {fid} answered HTTP {status} ({location})")
        return body

    async def _parsed[T](self, fid: str, parse: Callable[[str], T]) -> T:
        page = await self._page(fid)
        try:
            return parse(page)
        except ProtocolError as err:
            raise CannotConnect(f"page {fid}: {err}") from err

    async def _status_unlocked(self) -> tuple[DslStatus, SystemStatus | None]:
        dsl = await self._parsed(FID_DSL, parse_dsl_status)
        if self._polls % DASHBOARD_EVERY == 0:
            # Best effort: the line values must not fail with the dashboard.
            # A failed read is retried at the next turn, not on every poll.
            try:
                self._dashboard = await self._parsed(FID_DASHBOARD, parse_dashboard)
            except CannotConnect as err:
                _LOGGER.debug("Dashboard failed: %s", err)
        self._polls += 1
        uptime = line_uptime = None
        try:
            uptime, line_uptime = await self._parsed(
                FID_PHYSICAL, parse_physical_connection
            )
        except CannotConnect as err:
            _LOGGER.debug("Physical connection page failed: %s", err)
        if self._dashboard is None and uptime is None:
            return dsl, None
        system = self._dashboard or SystemStatus()
        return dsl, replace(system, uptime=uptime, line_uptime=line_uptime)

    async def async_get_status(self) -> tuple[DslStatus, SystemStatus | None]:
        """DSL status, uptimes and (every few polls) the dashboard, in one session."""
        async with self._logged_in():
            return await self._status_unlocked()

    async def async_answers(self) -> bool:
        """Whether anything is still at the modem's address; sends no login."""
        async with self._lock:
            try:
                await self._request("GET", "/")
            except CannotConnect as err:
                # A dropped connection or a failed TLS handshake is an answer too.
                return isinstance(err.__cause__, aiohttp.ClientSSLError) or (
                    not isinstance(
                        err.__cause__, aiohttp.ClientConnectorError | TimeoutError
                    )
                )
        return True

    async def async_reboot(self) -> None:
        """Reboot the modem with its current configuration (about 1-2 min offline).

        DSL drops and resyncs; in bridge mode the router behind it dials in
        again on its own.
        """
        async with self._logged_in():
            page = await self._page(FID_REBOOT)
            try:
                form = reboot_form(page, self._token)
            except ProtocolError as err:
                raise CannotConnect(f"reboot page: {err}") from err
            try:
                status, location, _body = await self._request(
                    "POST", REBOOT_PATH, data=form
                )
            except CannotConnect as err:
                if isinstance(err.__cause__, aiohttp.ClientConnectorError):
                    raise  # no connection, so the request never went out
                # The request went out; a modem that drops the connection while
                # going down has most likely accepted it.
                _LOGGER.warning(
                    "No clean answer to the reboot request, assuming it was accepted: %s",
                    err,
                )
            else:
                if status >= HTTPStatus.BAD_REQUEST or is_login_redirect(location):
                    raise CannotConnect(
                        f"reboot not accepted (HTTP {status} {location})"
                    )
            # The session is gone with the reboot: forget it, so no logout is sent.
            self._forget_session()
            self._dashboard = None
            self._polls = 0

    async def async_close(self) -> None:
        """Release a session created with auto_cleanup=False."""
        self._session.detach()
