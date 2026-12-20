"""Constants for DrayTek Vigor modems with DrayOS 4."""

from __future__ import annotations

DOMAIN = "draytek_drayos4"
DEFAULT_HOST = "192.168.1.1"
DEFAULT_USERNAME = "admin"
# The modem answers HTTPS with its own self-signed certificate.
DEFAULT_SSL = True
DEFAULT_VERIFY_SSL = False
# Every poll is a login and several large pages the modem renders slowly.
SCAN_INTERVAL_SECONDS = 300
LOGIN_REJECTIONS_BEFORE_REAUTH = 3
# Line status the modem reports once trained; anything else means no sync.
SYNC_STATUS = "SHOWTIME"
