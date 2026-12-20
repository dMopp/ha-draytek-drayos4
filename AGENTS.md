# AGENTS.md

Home Assistant custom integration (HACS) for DrayTek Vigor DSL modems with
DrayOS firmware 4.x, so far tested only on a Vigor 165. Fork of skornehl/ha-draytek-vigor, which covers
the Vigor 167 with its Linux firmware 5.x; see NOTICE.

## Rules

- **Branches and commits:** Conventional Commits, branch `<type>/<slug>`,
  every change is a pull request.
- **No agent lines:** no `Co-Authored-By`, "Generated with" or session link
  in commits, pull request descriptions or comments. The note in the README
  says it once for the whole project.
- **Language:** English in code, comments, docs, commits and pull requests;
  other languages only in the translation files.
- **Data:** tests, fixtures, examples and docs use invented values only.
  Never real MAC addresses, IP addresses, serial numbers or line values.
- **Before pushing:** run the checks CI runs (see below).
- Follow the Home Assistant core rules (`AGENTS.md` and the integration
  quality scale of home-assistant/core), although they formally apply to
  core only.

## This repository

- Releases: tag `vX.Y.Z` with the same version in `manifest.json`.
  `.github/workflows/release.yml` attaches `draytek_drayos4.zip` (the
  integration directory, files in the ZIP root); `hacs.json` sets
  `zip_release`.
- `custom_components/draytek_drayos4/protocol.py` holds the form encoding and
  the HTML parsers and must not import Home Assistant or aiohttp, so
  `tests/test_protocol.py` runs without them. Every parser change needs a
  test against a fixture.
- `tests/ha/` runs the client against a fake modem, plus config flow, setup
  and coordinator inside Home Assistant. CI runs it against the oldest
  supported Home Assistant (the minimum in `hacs.json`) and a current one.
- CI fails below 95 % coverage; `mypy` (strict) runs against the oldest
  supported Home Assistant.
- `strings.json`, `translations/en.json` and `translations/de.json` stay
  key-identical; `en.json` is a copy of `strings.json`.

## How the Vigor 165 web UI works

Found on a Vigor 165 with firmware 4.2.7_MDM2 (2026-12-20). The fixtures in
`tests/fixtures/*_fw4_2_7.html` are those pages with invented values.

- **Login:** POST `/cgi-bin/wlogin.cgi` with `aa` and `ab` (user and password,
  base64) and `sFormAuthStr`, a token the client makes up. Success is a 302 to
  `/` with the cookie `SESSION_ID_VIGOR`; a wrong login is a 302 to
  `/weblogin.htm` without a cookie. The token the client sent stays the
  session's form token for every later request.
- **Pages:** GET `/cgi-bin/V2X00.cgi?sFormAuthStr=…&fid=N` answers 302 to the
  page under `/doc/`. That page only renders after this redirect; fetched
  directly it is an unfilled template. `fid` 2356 is DSL status, 168 the
  physical connection (system and DSL uptime), 2201 the reboot page. The
  dashboard (model, firmware, MAC, uptime, `lanportStatus`) has its own
  redirect, `/cgi-bin/cgidashboard.cgi?fid=1`; `V2X00.cgi` with fid 1 opens the
  NAT page. Uptimes are `h:m:s`, minutes and seconds not always padded.
- **Logout:** GET `/cgi-bin/wlogout.cgi?sFormAuthStr=…`. A poll (login and logout)
  ended a browser session on the same modem in a test.
- **Polling:** the DSL status redirect takes about 12 s, so the coordinator
  polls every 5 minutes with a 60 s request timeout, logs in and out on each poll, and reads the dashboard only on the
  first and every 12th poll. There is no CPU, memory or port speed value.
- **DSL page:** HTML tables. Some cells are filled by script
  (`if('3'==3)document.write(...)`); the parser takes the literal. Near end
  values are downstream, far end upstream. `RFEC`, `NFEC` and `LYSMB` are
  framing parameters, not error counters.
- **HTTPS:** the modem needs legacy TLS renegotiation. `async_create_client`
  builds its own `SSLContext` with `OP_LEGACY_SERVER_CONNECT` in an executor;
  never change Home Assistant's shared contexts. The certificate is
  self-signed, so verification is off by default.
- The aiohttp session needs `CookieJar(unsafe=True)`: the modem is addressed by
  IP and aiohttp drops cookies from IP hosts otherwise.
- **Reboot:** POST `/cgi-bin/reboot.cgi` with the fields of the reboot page.
  `sReboot` must always be `Current`; the same form resets to factory
  defaults with `Default`. The schedule fields `nSch1`..`nSch4` are sent back
  unchanged. Not yet tested on a real modem.
- The config entry's unique ID is the modem's LAN MAC (`format_mac`) from the
  dashboard, the host only when the dashboard could not be read. Entity unique
  IDs and the device identifier use the entry ID and never change.
- DHCP discovery matches DrayTek's OUIs (`001DAA`, `00507F`, `1449BC`). It
  moves an entry to a new address only when the entry was set up by IP and the
  modem no longer answers at the old one.
