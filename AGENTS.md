# AGENTS.md

Home Assistant custom integration (HACS) for the DrayTek Vigor 167 DSL modem.

- Conventional Commits, branches `<type>/<slug>`, never push to `main`;
  always a pull request. Author `Sebastian Kornehl <sebastian@kornehl.org>`.
  No `Co-Authored-By` trailer or other AI-agent reference in commit messages;
  a PR description may name the tool, but never links a session.
  English in code and docs.
- Releases: tag `vX.Y.Z` with the same version in `manifest.json`. On
  publish, `.github/workflows/release.yml` attaches `draytek_vigor.zip` (the
  integration directory, files in the ZIP root); `hacs.json` sets
  `zip_release`, so HACS and the Marketplace install from it and count its
  downloads. A tag that does not match the manifest gets no ZIP. It also puts
  the README's Buy Me a Coffee badge at the end of the release notes.
- `custom_components/draytek_vigor/protocol.py` holds encoding and parsing and
  must not import Home Assistant or aiohttp, so `tests/test_protocol.py` runs
  without them. Every parser change needs a test.
- `tests/ha/` runs the config flow, setup and coordinator inside Home
  Assistant and needs `pytest-homeassistant-custom-component`. CI runs it
  against the oldest supported Home Assistant (the minimum in `hacs.json`) and
  a current one; keep both in `.github/workflows/validate.yml` up to date. The login rejection count lives in
  `hass.data`, not on the coordinator: setup retries build a new coordinator.
- DSL field names come from SuperQ/draytek_exporter (see NOTICE) and match
  real Vigor 167 responses: `tests/fixtures/dsl_status_idle_fw5.json` (no line)
  and `dsl_status_showtime_fw5.json` (VDSL2 17a, 2026-11-11). `RFEC`, `NFEC`
  and `LYSMB` are framing parameters (R, N, L), not error counters - the
  exporter reads RFEC as a counter, do not.
- `0DASHBOARD` (`tests/fixtures/dashboard_fw5_2_9.json`) gives model, firmware,
  MAC, uptime in seconds, line uptime as text, CPU/memory and the port LEDs
  (`Action` 0 off, 1 green = 1G/VDSL, 2 orange = 10/100M/ADSL, from the web
  UI's `setLedStatus`). In bridge mode the WAN pids answer `rid 2010_*`, and
  the LAN byte counters (`br0`) only count traffic to the modem itself - do
  not offer them as internet traffic. Fixtures get the MAC replaced and `td`
  zeroed.
- HTTPS works with the modem's self-signed (and expired) certificate when
  verification is off; entries without `ssl` in their data use HTTP.
- The aiohttp session needs `CookieJar(unsafe=True)`: the modem is addressed by
  IP and aiohttp drops cookies from IP hosts otherwise.
- Await the logout in `async_unload_entry` (and on a failed first refresh);
  never hand it to `entry.async_on_unload`: HA only starts that coroutine and
  detaches the session right after, so the request dies half-way.
- `strings.json`, `translations/en.json` and `translations/de.json` stay
  key-identical; `en.json` is a copy of `strings.json`.
- The config entry's unique ID is the modem's LAN MAC (`format_mac`) from the
  dashboard, the host only when a firmware has no dashboard. Entries from
  1.0.x are keyed by host and switch to the MAC after their first successful
  poll (`__init__._async_unique_id_to_mac`), not in `async_migrate_entry`: that
  would need the modem and fail the entry while it is offline. Entity unique
  IDs and the device identifier use the entry ID and never change.
- DHCP discovery matches DrayTek's OUIs (`001DAA`, `00507F`, `1449BC`, from
  the IEEE registry) and `registered_devices`. It moves an entry to a new
  address only when the entry was set up by IP and the modem no longer
  answers at the old one (else the login could follow a forged DHCP packet);
  a host name stays.
- `custom_components/draytek_vigor/quality_scale.yaml` tracks the Home
  Assistant quality scale; update it with every change to a rule's status.
  CI fails below 95 % coverage, and `mypy` (strict, `pyproject.toml`) runs
  against the oldest supported Home Assistant, which still types voluptuous.
- Writes need the CSRF token from the `x-csrf-token` response header (sent
  back as header and `_token`); a random token only works for reads. Logout
  (`event`/553) and reboot (`0REBOOT`/555, answer `0006@1POP_REBOOTING`) were
  tested on a Vigor 167 on 2026-10-30. Never let the reboot payload carry
  anything but `Reboot_With: Current Configuration` - the same form can
  reset to factory defaults.
