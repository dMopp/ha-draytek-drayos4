# DrayTek Vigor (DrayOS 4) for Home Assistant

[![Home Assistant 2025.6+](https://img.shields.io/badge/Home%20Assistant-2025.6%2B-18BCF2?style=for-the-badge&logo=homeassistant&logoColor=white)](https://www.home-assistant.io/)
[![Checks](https://img.shields.io/github/actions/workflow/status/dMopp/ha-draytek-drayos4/validate.yml?branch=main&style=for-the-badge&label=checks)](https://github.com/dMopp/ha-draytek-drayos4/actions/workflows/validate.yml)
[![License](https://img.shields.io/github/license/dMopp/ha-draytek-drayos4?style=for-the-badge&color=9333EA)](LICENSE)
![AI assisted](https://img.shields.io/badge/AI-assisted-8B5CF6?style=for-the-badge)

Shows a **DrayTek Vigor DSL modem with DrayOS firmware 4.x** in Home
Assistant, so far tested only on a **Vigor 165**: DSL sync, sync and attainable rates, SNR margin, attenuation, the
line error counters, uptime, DSL connection time and LAN port links, plus a
button to reboot the modem. Set up in the UI with host, user and password; no
SNMP, no YAML.

This is a fork of [skornehl/ha-draytek-vigor](https://github.com/skornehl/ha-draytek-vigor),
which covers the Vigor 167 with its Linux firmware 5.x. Modems like the
Vigor 165 run the older DrayOS and have a different web UI, so the part that talks to the modem
is new; the Home Assistant side comes from the original. For a Vigor 167, use
the original.

> **Status: 0.2.0, running in Home Assistant 2026.12 with a Vigor 165.** The
> modem client was run against a Vigor 165 with firmware 4.2.7_MDM2 on a synced VDSL2 17a
> line over HTTPS: login, logout and every value it reads were checked there,
> and the pages it reads (with invented values) are the test fixtures. **The
> reboot button has not been tried on a real modem yet.** Other DrayOS 4
> modems such as the Vigor 166 may work if their web UI has the same pages, but
> are untested.

## Requirements

- Home Assistant 2025.6 or newer.
- The modem's web UI reachable from Home Assistant, over HTTPS (default) or
  HTTP. In bridge mode the modem keeps its own LAN address, e.g.
  `192.168.1.1`; the router may need a route or an interface in that network.
- A web user of the modem. The reboot button needs one that may reboot.

## Installation

1. In HACS, open the menu, choose **Custom repositories** and add
   `https://github.com/dMopp/ha-draytek-drayos4` as an **Integration**.
2. Install **DrayTek Vigor (DrayOS 4)** and restart Home Assistant.
3. **Settings → Devices & services → Add integration → DrayTek Vigor (DrayOS 4)**,
   then enter host, username and password.

> **Be patient.** DrayOS takes about 12 seconds to build its DSL status page,
> so adding the integration, reconfiguring it and every reload take about
> 15 seconds. During a reload the entities show *unavailable* until the first
> poll is done. This is normal.

Leave **Verify the certificate** off: the modem's certificate is self-signed.
The modem only speaks an old TLS variant (legacy renegotiation), which the
integration allows for this connection alone.

## Entities

Every value of the modem's DSL status page is an entity, except *Actual PSD*,
which DrayOS prints garbled (e.g. `5. 4`). The main values and the CRC, ES,
SES and UAS counters are enabled; the rest start disabled: enable them under
the device's entities if you want them.

| Entity | Notes |
|---|---|
| DSL sync (binary) | Connectivity; on while the line state is `SHOWTIME` |
| Line status | As the modem reports it, `SHOWTIME` while synced |
| Mode, profile, DSL firmware | Diagnostic text, e.g. `VDSL2`, `17A` |
| Power management mode | Diagnostic text, e.g. `DSL_G997_PMS_L0`; disabled by default |
| Modem vendor ID, DSLAM vendor ID | Diagnostic text; the DSLAM's shows its chipset, e.g. `[BDCM]`; disabled by default |
| Sync rate down/up | kbit/s, shown as Mbit/s |
| Attainable rate down/up | kbit/s, shown as Mbit/s |
| SNR margin down/up | dB |
| Attenuation near/far end | dB |
| Path mode, interleave depth down/up | Diagnostic; `Fast` and depth 1 mean fast path; disabled by default |
| Trellis, bitswap near/far end (binary) | Diagnostic; on when the line uses it; disabled by default |
| Retransmission, NFEC, RFEC, LYSMB near/far end | Diagnostic line settings: retransmission (G.INP) and the framing parameters N, R and L. Not error counters; disabled by default |
| CRC, ES, SES, UAS (near/far end) | Diagnostic counters; reset on resync |
| FEC seconds, loss of signal seconds, HEC errors, RS corrections, loss of signal, frame, power, no cell delineation, loss of cell delineation (near/far end) | Diagnostic counters; reset on resync; disabled by default |
| DSL connected since | Timestamp of the last sync |
| Last restart | Diagnostic timestamp of the modem's boot |
| LAN1 link, LAN2 link (binary) | Link of each LAN port; the modem does not report the speed |
| Reboot modem (button) | Reboots with the current configuration (never factory defaults). **Untested**, see Status |

Near end is the downstream side, far end the upstream side. DrayOS 4 shows
no CPU, memory or port speed values, so those entities of the Vigor 167
version are not here.

## Polling

DrayOS builds its DSL status page slowly (about 12 seconds), so the
integration polls only **every 5 minutes**; a poll takes about 15 seconds.
Each poll logs in, reads the DSL status and the physical connection page
(uptimes), and logs out again; the dashboard (model, firmware, MAC, LAN
ports) is read on the first and then every 12th poll, so about once an hour.
Counters use the `total_increasing` state class, so a reset on resync does
not break long-term statistics.

### Working in the modem's web UI

**Every poll throws you out of the modem's web UI**: the integration's login
and logout end your browser session, so while you work there you are logged
out every 5 minutes. Pause the polling first:

1. **Settings → Devices & services → DrayTek Vigor (DrayOS 4)**, then the
   **⋮** menu of the entry → **System options**.
2. Turn off **Enable polling for updates**. Home Assistant reloads the
   integration once (one more login, about 15 seconds); after that it leaves
   the modem alone and the entities keep their last values.
3. When you are done, turn it on again.

## Troubleshooting

- **Cannot reach the modem:** check the address, and that the modem's
  management settings allow HTTP or HTTPS from Home Assistant's network.
  Switch HTTPS off in the integration only if HTTPS management is off on the
  modem.
- **Login rejected:** after three rejected logins in a row Home Assistant asks
  for the password again.
- **The modem has a new address:** use **Reconfigure** on the integration.
- **Diagnostics:** the integration's diagnostics download contains the last
  parsed values, with user, password and MAC redacted.

## Removing the integration

Remove it under **Settings → Devices & services**, then remove the repository
in HACS. Nothing stays on the modem.

## How it talks to the modem

The client uses the modem's web UI: a form login on `/cgi-bin/wlogin.cgi`,
then each page through the menu's redirect (`/cgi-bin/V2X00.cgi?fid=…`), and
the values are parsed from the HTML. [AGENTS.md](AGENTS.md) has the details.

## Development

```bash
pip install pytest-homeassistant-custom-component mypy
pytest tests --cov=custom_components.draytek_drayos4
mypy
```

`tests/test_protocol.py` runs the parsers against the captured pages without
Home Assistant; `tests/ha/` runs the client against a fake modem and the
integration inside Home Assistant.

## Credits

Based on [ha-draytek-vigor](https://github.com/skornehl/ha-draytek-vigor) by
Sebastian Kornehl (MIT), see [NOTICE](NOTICE).
