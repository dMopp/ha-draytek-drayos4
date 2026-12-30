# Changelog

All notable changes to this integration. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), versions follow
[Semantic Versioning](https://semver.org/). Each version's section is also its
release note.

## [Unreleased]

## [0.3.2] - 2026-12-30

### Changed
- When the same modem is set up twice, Home Assistant now says so under *Settings → System → Repairs*, with the steps to solve it. Before, that was only a line in the log.

## [0.3.1] - 2026-12-29

### Fixed
- The password is a real password field in the setup and re-login forms.
- No more deprecation warnings about `DeviceInfo` in the log on Home Assistant 2026.12.

## [0.3.0] - 2026-12-25

### Added
- DSL resyncs: a counter that also notices a resync between two polls, and one while Home Assistant was not running.

### Changed
- Error messages are fully translated; what the modem answered is in the debug log.
- README: the automatic move to a new address, and an example that also notices a modem without power.
- The release ZIP contains LICENSE and NOTICE.

### Fixed
- DHCP discovery moves an entry to a new address only when nothing answers at the old one any more. Before, a rejected login or a busy modem was enough, and the login was then sent to the new address.
- The reboot button reports an error when the connection for the reboot request itself fails, instead of assuming the reboot was accepted.
- "Last restart" and "DSL connected since" no longer move by a few seconds when Home Assistant restarts or a poll misses the uptime. After the update they may move one last time.
- LAN port links, uptimes, model and firmware appear on their own when the modem did not deliver them on the first poll. Before, that took a reload.
- A new modem firmware version shows on the device page without a reload.

## [0.2.2] - 2026-12-21

### Added
- README: how to poll the modem less often with Home Assistant's own polling switch and an automation.

### Changed
- The test workflow installs Home Assistant's own dependency versions, so new releases of its libraries no longer break the tests.

### Fixed
- Inline scripts on the modem's pages are also recognised when their end tag contains whitespace or attributes (`</script >`). Found by CodeQL; the tested firmware does not write such tags.

## [0.2.1] - 2026-12-20

### Changed
- README restructured; the description of the modem's web UI moved to [docs/API.md](docs/API.md).
- Releases are made by a workflow that takes the release note from this file.

## [0.2.0] - 2026-12-20

### Added
- Every value of the DSL status page is an entity: power management mode, modem and DSLAM vendor ID, path mode, trellis, bitswap, retransmission, NFEC, RFEC, LYSMB, and the FEC seconds, loss of signal seconds, RS corrections and no cell delineation counters.

### Changed
- CRC, ES, SES and UAS are enabled by default; the other additional values start disabled. Existing installs: enable them once under the device.

### Fixed
- Home Assistant no longer warns that the device info is changed after it was created (would have stopped working in 2027.12).

## [0.1.0] - 2026-12-20

### Added
- First release for DrayTek Vigor modems with DrayOS 4.x, tested on a Vigor 165 (firmware 4.2.7_MDM2, VDSL2 17a).
- DSL sync, line status, sync and attainable rates, SNR margin, attenuation and line error counters.
- Uptime, DSL connection time and LAN port links.
- Polls every 5 minutes, because the modem builds its DSL status page slowly.
- Reboot button with the current configuration (not yet tested on a real modem).

[Unreleased]: https://github.com/dMopp/ha-draytek-drayos4/compare/v0.3.2...HEAD
[0.3.2]: https://github.com/dMopp/ha-draytek-drayos4/compare/v0.3.1...v0.3.2
[0.3.1]: https://github.com/dMopp/ha-draytek-drayos4/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/dMopp/ha-draytek-drayos4/compare/v0.2.2...v0.3.0
[0.2.2]: https://github.com/dMopp/ha-draytek-drayos4/compare/v0.2.1...v0.2.2
[0.2.1]: https://github.com/dMopp/ha-draytek-drayos4/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/dMopp/ha-draytek-drayos4/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/dMopp/ha-draytek-drayos4/releases/tag/v0.1.0
