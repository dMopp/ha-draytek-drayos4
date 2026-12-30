# DrayTek Vigor (DrayOS 4) for Home Assistant

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Home Assistant 2025.6+](https://img.shields.io/badge/Home%20Assistant-2025.6%2B-18BCF2?logo=homeassistant&logoColor=white)](https://www.home-assistant.io)
[![Release](https://img.shields.io/github/v/release/dMopp/ha-draytek-drayos4)](https://github.com/dMopp/ha-draytek-drayos4/releases)
[![Validate](https://github.com/dMopp/ha-draytek-drayos4/actions/workflows/validate.yaml/badge.svg)](https://github.com/dMopp/ha-draytek-drayos4/actions/workflows/validate.yaml)
[![Tests](https://github.com/dMopp/ha-draytek-drayos4/actions/workflows/test.yaml/badge.svg)](https://github.com/dMopp/ha-draytek-drayos4/actions/workflows/test.yaml)
[![Quality Scale: Gold (self-assessed)](https://img.shields.io/badge/Quality%20Scale-Gold%20%28self--assessed%29-D4AF37)](custom_components/draytek_drayos4/quality_scale.yaml)

Unofficial Home Assistant integration for **DrayTek Vigor DSL modems with DrayOS firmware 4.x**, tested on a **Vigor 165**. It shows the DSL line in Home Assistant: sync, rates, SNR margin, attenuation, error counters and every other value of the modem's DSL status page, plus uptimes and LAN port links, and a button to reboot the modem.

No SNMP, no YAML, nothing to install on the modem: add the integration in the UI with host, user and password, and it reads the modem's web UI. How that works is described in [docs/API.md](docs/API.md).

This is a fork of [skornehl/ha-draytek-vigor](https://github.com/skornehl/ha-draytek-vigor), which covers the **Vigor 167** with its Linux firmware 5.x. For a Vigor 167, use that one.

> Not affiliated with or endorsed by DrayTek Corp. DrayTek and Vigor are trademarks of their owner. The modem's web UI is undocumented and may change with any firmware.

## Features

| Platform | Entities |
| --- | --- |
| Binary sensor | DSL sync, LAN1 and LAN2 link |
| Sensor | Line status, sync rate and attainable rate (down/up, in Mbit/s), SNR margin (down/up), attenuation (near/far end), CRC, ES, SES and UAS (near/far end), DSL connected since, DSL resyncs, last restart, mode, profile, DSL firmware |
| Button | Reboot modem (with the current configuration, never factory defaults) |

These further values of the DSL status page exist too, but start **disabled**; enable the ones you want under the device's entities:

- FEC seconds, loss of signal seconds, HEC errors, RS corrections, and the loss of signal, frame, power, no cell delineation and loss of cell delineation counters (near/far end)
- Path mode and interleave depth (down/up), trellis and bitswap (near/far end)
- Retransmission and the framing parameters NFEC, RFEC and LYSMB (near/far end); these are line settings, not error counters
- Power management mode, modem vendor ID and DSLAM vendor ID (the DSLAM's shows its chipset, e.g. `[BDCM]`)

Near end is the downstream side, far end the upstream side. The counters restart at 0 with every resync; their `total_increasing` state class keeps long-term statistics intact.

*DSL resyncs* counts from when it was added and survives restarts. It goes up when the modem's DSL uptime started over, so it also counts a short loss that no poll saw. Several resyncs between two polls count as one, and one within 90 seconds of the last is not counted. If the clock of Home Assistant jumps forward by 90 seconds or more, that counts as a resync too.

All texts are in English and German.

### Example

Get a notification when the DSL line has been down, or the modem has not answered, for two minutes:

```yaml
triggers:
  - trigger: state
    entity_id: binary_sensor.draytek_vigor_dsl_sync
    to:
      - "off"
      - unavailable
    for: "00:02:00"
actions:
  - action: notify.notify
    data:
      message: "DSL line is down."
```

Other uses: chart SNR margin and CRC errors over time to spot a degrading line, or reboot the modem from an automation after a long sync loss.

## Supported devices

| Model | Firmware | Status |
| --- | --- | --- |
| Vigor 165 | 4.2.7_MDM2 | Tested on a synced VDSL2 17a line over HTTPS |
| Vigor 166 and other DrayOS 4 modems | 4.x | Untested; may work if the web UI has the same pages |
| Vigor 167 | 5.x (Linux) | Not supported; use [ha-draytek-vigor](https://github.com/skornehl/ha-draytek-vigor) |

## Installation

### HACS

[![Open your Home Assistant instance and open this repository in HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=dMopp&repository=ha-draytek-drayos4&category=integration)

1. Click the button above, or in HACS → ⋮ → *Custom repositories* add `https://github.com/dMopp/ha-draytek-drayos4` as an *Integration*.
2. Install **DrayTek Vigor (DrayOS 4)** and restart Home Assistant.
3. *Settings → Devices & services → Add integration → DrayTek Vigor (DrayOS 4)*.

### Manual

Copy `custom_components/draytek_drayos4` into your `config/custom_components` folder and restart Home Assistant.

### Setup

| Field | Meaning |
| --- | --- |
| Host | IP address or host name of the modem, e.g. `192.168.1.1`. In bridge mode the modem keeps its own LAN address; your router may need a route or an interface in that network. |
| Username, password | A web user of the modem, usually `admin`. The reboot button needs a user that may reboot. |
| Use HTTPS | On by default. Turn off only if HTTPS management is off on the modem. |
| Verify the certificate | Leave off: the modem's certificate is self-signed. |

**Be patient:** DrayOS takes about 12 seconds to build its DSL status page, so adding the integration, reconfiguring it and every reload take about 15 seconds. During a reload the entities show *unavailable* until the first poll is done.

A modem on the same network is also discovered by DHCP. An entry set up by IP address follows the modem to a new address on its own when Home Assistant sees it there by DHCP and nothing answers at the old one. In any other case, set the new address under the integration's ⋮ → *Reconfigure*.

## Polling

The modem is polled **every 5 minutes**; a poll takes about 15 seconds. Each poll logs in, reads the DSL status and the uptimes, and logs out again. Model, firmware, MAC and the LAN ports are read on the first poll and then on every 12th poll (about once an hour). Following the Home Assistant integration rules the interval is not an option of the integration: Home Assistant has its own built-in way to set any interval, and it works the same for every polling integration.

To poll less often (or at times of your choice), which also means being logged out of the web UI less often:

1. *Settings → Devices & services → DrayTek Vigor (DrayOS 4)* → ⋮ of the entry → *System options*, and turn off *Enable polling for updates*.
2. Create an automation with a *Time pattern* trigger, e.g. minutes `/15` for every 15 minutes, and the action *Update entity* (`homeassistant.update_entity`) on any one entity of the modem. One call refreshes all entities of the entry.

For an extra update in between, call the same action by hand or from any other automation.

### Working in the modem's web UI

**Every poll throws you out of the modem's web UI**: the modem allows one web session, so while you work there you are logged out every 5 minutes. Pause the polling first:

1. *Settings → Devices & services → DrayTek Vigor (DrayOS 4)* → ⋮ of the entry → *System options*.
2. Turn off *Enable polling for updates*. Home Assistant reloads the integration once; after that it leaves the modem alone and the entities keep their last values.
3. Turn it on again when you are done.

## Known limitations

- The **reboot button has not been tried on a real modem yet.**
- DrayOS 4 reports no CPU load, memory use or port speed, so there are no such entities.
- *Actual PSD* of the DSL status page is left out: DrayOS prints it garbled.
- The HTTPS connection uses legacy TLS renegotiation, which the modem needs. The integration allows it for this connection alone.

## Troubleshooting

- **Cannot connect:** check the address, and that the modem's management settings allow HTTP or HTTPS from Home Assistant's network.
- **Login rejected:** after three rejected logins in a row Home Assistant asks for the password again (a notice appears under *Settings → Devices & services*).
- **The same modem is set up twice:** a notice under *Settings → System → Repairs* names both entries; delete one of them.
- **Details of an error:** turn on *Enable debug logging* in the ⋮ menu of the integration; the log then says what the modem answered.
- **Diagnostics:** the integration's diagnostics download contains the last parsed values, with user, password and MAC address redacted. Attach it to an issue.

## Removing

Remove the integration under *Settings → Devices & services*, then remove it in HACS. Nothing stays on the modem.

## Credits

Fork of [ha-draytek-vigor](https://github.com/skornehl/ha-draytek-vigor) by Sebastian Kornehl (MIT), see [NOTICE](NOTICE). The Home Assistant side comes from there; the modem client was rewritten for DrayOS 4.

Written with the help of an AI assistant.

## License

MIT
