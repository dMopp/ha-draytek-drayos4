"""Polls the DSL status page and the dashboard."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey

from .api import InvalidAuth, VigorClient, VigorError
from .const import (
    DOMAIN,
    LOGIN_REJECTIONS_BEFORE_REAUTH,
    SCAN_INTERVAL_SECONDS,
    SYNC_STATUS,
)
from .protocol import DslStatus, SystemStatus

_LOGGER = logging.getLogger(__name__)

type VigorConfigEntry = ConfigEntry[VigorCoordinator]

# Rejected logins in a row, per config entry. Kept outside the coordinator: a
# failing first refresh retries the whole setup with a new coordinator, and a
# counter on the coordinator would restart at zero every time, so a password
# changed while Home Assistant was down never led to reauth.
LOGIN_REJECTIONS: HassKey[dict[str, int]] = HassKey(f"{DOMAIN}_login_rejections")

STORAGE_VERSION = 1

# Boot and sync times are "now - uptime", which differs by the request time on
# every poll. A bigger move than this is a real reboot or resync.
SINCE_TOLERANCE = timedelta(seconds=90)
# The clocks of the modem and Home Assistant drift apart over weeks; follow
# that before it adds up to SINCE_TOLERANCE.
SINCE_DRIFT = timedelta(seconds=30)


@dataclass
class VigorData:
    dsl: DslStatus
    system: SystemStatus | None = None
    booted_at: datetime | None = None
    line_up_since: datetime | None = None
    resyncs: int = 0

    @property
    def synced(self) -> bool | None:
        status = self.dsl.status
        return None if status is None else SYNC_STATUS in status.upper()


@dataclass
class Since:
    """A boot or sync time: the value shown, and the last one compared against."""

    shown: datetime
    measured: datetime


def history_store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    return Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}")


def _load_since(value: list[str] | None) -> Since | None:
    return Since(*map(datetime.fromisoformat, value)) if value else None


def _dump_since(since: Since | None) -> list[str] | None:
    return [since.shown.isoformat(), since.measured.isoformat()] if since else None


def _follow(seconds: int, last: Since | None) -> Since:
    """The boot or sync time after a poll; last itself when nothing happened."""
    measured = (dt_util.utcnow() - timedelta(seconds=seconds)).replace(microsecond=0)
    if last is None or abs(measured - last.measured) >= SINCE_TOLERANCE:
        return Since(measured, measured)
    if abs(measured - last.measured) >= SINCE_DRIFT:
        return Since(last.shown, measured)
    return last


class VigorCoordinator(DataUpdateCoordinator[VigorData]):
    config_entry: VigorConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: VigorConfigEntry, client: VigorClient
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=SCAN_INTERVAL_SECONDS),
        )
        self.client = client
        self._rejections = hass.data.setdefault(LOGIN_REJECTIONS, {})
        self._store = history_store(hass, entry.entry_id)
        self._booted: Since | None = None
        self._line_up: Since | None = None
        self._resyncs = 0

    async def _async_setup(self) -> None:
        """Load the times and the count from before the restart."""
        if (stored := await self._store.async_load()) is None:
            return
        self._booted = _load_since(stored["booted"])
        self._line_up = _load_since(stored["line_up"])
        self._resyncs = stored["resyncs"]

    async def _async_update_data(self) -> VigorData:
        entry_id = self.config_entry.entry_id
        try:
            dsl, system = await self.client.async_get_status()
        except InvalidAuth as err:
            # A rejected login can also mean "too many sessions" or a temporary
            # lockout, so only ask for a new password when it keeps happening.
            rejections = self._rejections.get(entry_id, 0) + 1
            error = {"error": str(err)}
            if rejections >= LOGIN_REJECTIONS_BEFORE_REAUTH:
                # Start over once the reauth flow has reloaded the entry.
                self._rejections.pop(entry_id, None)
                raise ConfigEntryAuthFailed(
                    translation_domain=DOMAIN,
                    translation_key="login_rejected",
                    translation_placeholders=error,
                ) from err
            self._rejections[entry_id] = rejections
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="login_rejected",
                translation_placeholders=error,
            ) from err
        except VigorError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="update_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        self._rejections.pop(entry_id, None)

        data = VigorData(dsl=dsl, system=system)
        if system is not None:
            await self._async_follow_times(data, system)
        data.resyncs = self._resyncs
        return data

    async def _async_follow_times(self, data: VigorData, system: SystemStatus) -> None:
        """Set the boot and sync times and count a resync, also one between two polls."""
        before = (self._booted, self._line_up)
        if system.uptime is not None:
            self._booted = _follow(system.uptime, self._booted)
            data.booted_at = self._booted.shown
        if data.synced and system.line_uptime is not None:
            last = self._line_up
            self._line_up = _follow(system.line_uptime, last)
            data.line_up_since = self._line_up.shown
            # Only forward: a corrected clock can also move the time back.
            if (
                last is not None
                and self._line_up.shown != last.shown
                and self._line_up.measured > last.measured
            ):
                self._resyncs += 1
        if (self._booted, self._line_up) != before:
            await self._store.async_save(
                {
                    "booted": _dump_since(self._booted),
                    "line_up": _dump_since(self._line_up),
                    "resyncs": self._resyncs,
                }
            )
